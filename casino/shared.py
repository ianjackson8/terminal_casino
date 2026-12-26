'''
Shared tables (casino 2.0, GAME_SPEC §3.10): one game table that several people sit at, each with their
own full screen and keys, plus Claude players through §3.6.

The House runs each shared table in its own thread while anyone is seated. A game opts in with
PLUGIN_META["shared"] and `run_shared(table, house)`; `house` is a SharedHouse:

    while True:
        ev = house.next_event(0.1)          # None after the timeout: animate, run clocks
        if ev is None: ...
        elif ev.kind == "join":   ...        # ev.seat sat down (between rounds is the game's call)
        elif ev.kind == "key":    ...        # ev.seat pressed ev.key ("up", "enter", "b", " " …)
        elif ev.kind == "resize": ...        # ev.seat's console has a new size
        elif ev.kind == "leave":  ...        # ev.seat wants to go (Ctrl-C) or is gone: settle, release
        elif ev.kind == "close":  ...        # the House is closing: settle and release everyone, return

Each person's Seat has a rich Console sized to their terminal; the game draws that seat's whole screen
on it (rich.live.Live(console=seat.console, screen=True) is the usual way). Money: house.settle(seat, net)
after every round; the casino keeps each wallet.

Sessions sit down over the House's control port (op "sit"); see House.handle_seat. The same SharedHouse
works without a House for tests and table_sim: add_person() takes any `send(kind, payload)` callable.
'''

from __future__ import annotations

import json
import queue
import secrets
import threading
import time
import traceback
from typing import Callable, Dict, List, Optional

from rich.console import Console

from casino.keys import decode
from casino.remote import RemotePlayer, RemoteTable

LEAVE_GRACE_S = 15.0        # after a leave request, the game has this long to release the seat...
HOLD_MAX_S = 600.0          # ...unless it holds the seat for a round in play (house.hold), up to this long


class Event:
    __slots__ = ("kind", "seat", "key")

    def __init__(self, kind: str, seat: "Seat" = None, key: str = None):
        self.kind, self.seat, self.key = kind, seat, key

    def __repr__(self) -> str:
        return f"Event({self.kind!r}, {self.seat.name if self.seat else None!r}, {self.key!r})"


class _SeatFile:
    '''What a person's Console writes to: buffered, sent to their session on flush.'''

    def __init__(self, seat: "Seat"):
        self.seat = seat
        self.buf: List[str] = []

    def write(self, text: str) -> int:
        self.buf.append(text)
        return len(text)

    def flush(self) -> None:
        if self.buf:
            data, self.buf = "".join(self.buf), []
            self.seat._send("o", data.encode("utf-8", errors="replace"))

    def isatty(self) -> bool:
        return True

    def fileno(self) -> int:
        raise OSError("a seat's console has no file descriptor")


class Seat:
    '''Someone at a shared table. People have a console; Claude players have a RemotePlayer (§3.6).'''

    def __init__(self, sid: str, name: str, kind: str, balance: float, size=(80, 24), send=None,
                 remote: RemotePlayer = None, options: dict = None):
        self.id, self.name, self.kind = sid, name, kind
        self.options = dict(options or {})      # this person's own game options (§3.7), on top of the table's
        self.balance = float(balance)
        self.size = (int(size[0]), int(size[1]))
        self.leaving = False          # asked to leave (Ctrl-C) or gone: settle and release them
        self.gone = False             # their session vanished: settle what you can, release now
        self.released = False
        self.released_at: Optional[float] = None
        self.held = False             # the game holds the seat: a round in play, released when it ends
        self.held_ever = False
        self.remote = remote
        self._out = send
        self._lock = threading.Lock()
        self._pending = b""
        self.console: Optional[Console] = None
        if kind == "person":
            self.console = Console(file=_SeatFile(self), width=self.size[0], height=self.size[1],
                                   force_terminal=True, color_system="truecolor", legacy_windows=False,
                                   highlight=False, emoji=False)

    @property
    def label(self) -> str:
        return self.remote.label if self.remote is not None else self.name

    @property
    def is_person(self) -> bool:
        return self.kind == "person"

    def _send(self, kind: str, payload: bytes) -> None:
        if self._out is None or self.gone:
            return
        with self._lock:
            try:
                self._out(kind, payload)
            except OSError:
                pass

    def _resize(self, cols: int, rows: int) -> None:
        self.size = (max(20, int(cols)), max(8, int(rows)))
        if self.console is not None:
            self.console.size = self.size

    def __repr__(self) -> str:
        return f"Seat({self.name!r}, {self.kind}, ${self.balance:.2f})"


class SharedHouse:
    '''What run_shared(table, house) gets. Thread-safe: sessions feed it from their own threads.'''

    def __init__(self, table_label: str = "", min_bet: float = 0.0, log: Callable[[str], None] = None,
                 turn_seconds: float = 60, on_settle=None):
        self.label, self.min_bet = table_label, min_bet
        self.log = log or (lambda msg: None)
        self.remote = RemoteTable(turn_seconds=turn_seconds)       # Claude players at this table (§3.6)
        self._events: "queue.Queue[Event]" = queue.Queue()
        self._seats: Dict[str, Seat] = {}
        self._lock = threading.RLock()
        self._chat: List[tuple] = []
        self._closing = False
        self._on_settle = on_settle or (lambda seat, net, note: None)
        self._on_late = lambda seat, net, note: None   # set by the House: book a settle nobody can receive
        self.on_seats = lambda: None                     # set by the House: someone sat down or stood up
        self.ledger: List[dict] = []         # every settle, for checks and table_sim

    # ---- for the game ----

    def next_event(self, timeout: float = 0.1) -> Optional[Event]:
        try:
            return self._events.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return None

    @property
    def seats(self) -> List[Seat]:
        with self._lock:
            return [s for s in self._seats.values() if not s.released]

    @property
    def people(self) -> List[Seat]:
        return [s for s in self.seats if s.is_person]

    @property
    def closing(self) -> bool:
        return self._closing

    def hold(self, seat: Seat, held: bool = True) -> None:
        '''This seat has a round in play: after a leave request, the game will settle and release it when the
        round ends, so the casino doesn't release it after LEAVE_GRACE_S (it waits up to HOLD_MAX_S).'''
        seat.held = bool(held)
        seat.held_ever = seat.held_ever or seat.held

    def settle(self, seat: Seat, net: float, note: str = "") -> None:
        '''One round's result for a seat. The casino refuses to take more than the seat has. Settling a seat
        after releasing it (a vanished session's hand, finished after the dealer plays) still reaches their wallet.'''
        net = round(float(net), 2)
        if net < -seat.balance - 1e-9:
            self.log(f"{self.label}: refused to settle {seat.name} {net:+.2f}: only ${seat.balance:.2f}")
            raise ValueError(f"{seat.name} only has ${seat.balance:.2f}; check the balance before taking a bet")
        seat.balance = round(seat.balance + net, 2)
        self.ledger.append({"seat": seat.name, "id": seat.id, "net": net, "balance": seat.balance, "note": note, "t": time.time()})
        if seat.remote is not None:
            if any(p.id == seat.remote.id for p in self.remote.players):
                self.remote.settle(seat.remote.id, net, note)
            else:
                self._on_late(seat, net, note)
        elif seat.gone or seat.released:
            self._on_late(seat, net, note)        # nobody's listening on this seat: the casino books it
        else:
            seat._send("j", json.dumps({"settle": net, "note": note, "balance": seat.balance}).encode())
        self._on_settle(seat, net, note)

    def award(self, seat: Seat, trophies) -> None:
        ids = [str(t) for t in (trophies if isinstance(trophies, (list, tuple, set)) else [trophies])]
        if seat.remote is not None:
            self.remote.award(seat.remote.id, ids)
        else:
            seat._send("j", json.dumps({"award": ids}).encode())

    def release(self, seat: Seat, reason: str = "") -> None:
        '''The seat stands up: their session goes back to the lobby.'''
        with self._lock:
            if seat.released:
                return
            seat.released, seat.released_at, seat.held = True, time.monotonic(), False
        if seat.remote is not None:
            self.remote.unseat_now(seat.remote.id)
        else:
            if seat.console is not None:
                seat.console.file.flush()
            seat._send("j", json.dumps({"release": reason or "left the table", "balance": seat.balance}).encode())
        self.on_seats()

    def say(self, text: str, seat: Seat = None) -> None:
        with self._lock:
            self._chat.append((seat.label if seat else None, str(text)[:200], time.time()))
            del self._chat[:-50]

    def messages(self) -> List[tuple]:
        '''Table chat, oldest first: (who or None for the table, text, time).'''
        with self._lock:
            return list(self._chat)

    # ---- for the casino ----

    def add_person(self, name: str, balance: float, size, send: Callable[[str, bytes], None],
                   sid: str = None, options: dict = None) -> Seat:
        seat = Seat(sid or secrets.token_hex(4), name, "person", balance, size, send, options=options)
        with self._lock:
            self._seats[seat.id] = seat
        self._events.put(Event("join", seat))
        return seat

    def add_ai(self, player: RemotePlayer, already_added: bool = False) -> Seat:
        self.remote.seat_now(player)                 # ask() works for them straight away
        seat = Seat(player.id, player.name, "ai", player.balance, remote=player)
        with self._lock:
            self._seats[seat.id] = seat
        self._events.put(Event("join", seat))
        return seat

    def keys(self, seat: Seat, data: bytes) -> None:
        keys, seat._pending = decode(seat._pending + data)
        for k in keys:
            self._events.put(Event("key", seat, k))

    def resize(self, seat: Seat, cols: int, rows: int) -> None:
        seat._resize(cols, rows)
        self._events.put(Event("resize", seat))

    def ask_leave(self, seat: Seat, gone: bool = False) -> None:
        if seat.released:
            return
        seat.leaving = True
        seat.gone = seat.gone or gone
        self._events.put(Event("leave", seat))

    def close(self) -> None:
        self._closing = True
        self._events.put(Event("close"))

    def seat_of(self, seat_id: str) -> Optional[Seat]:
        with self._lock:
            seat = self._seats.get(seat_id)
            return seat if seat is not None and not seat.released else None

    def unreleased(self) -> List[Seat]:
        with self._lock:
            return [s for s in self._seats.values() if not s.released]


class SharedTable:
    '''One running shared table in the House: the game's run_shared() in a thread.'''

    def __init__(self, plugin, table, log: Callable[[str], None], on_end: Callable[["SharedTable"], None],
                 turn_seconds: float = 60):
        self.plugin, self.table, self.log, self.on_end = plugin, table, log, on_end
        self.house = SharedHouse(table.label, table.min_bet, log=log, turn_seconds=turn_seconds)
        self.error: Optional[str] = None
        self.thread = threading.Thread(target=self._run, name=f"table-{table.id}", daemon=True)
        self.started = time.time()

    @property
    def max_seats(self) -> int:
        return int((self.plugin.shared or {}).get("max_seats") or 1)

    def start(self) -> None:
        self.thread.start()
        threading.Thread(target=self._watch, daemon=True).start()

    def _run(self) -> None:
        try:
            self.plugin.run_shared(self.table.to_run_arg(), self.house)
        except Exception as err:                     # the game crashed: unsettled rounds are lost
            self.error = f"{type(err).__name__}: {err}"
            self.log(f"{self.table.label} crashed: {self.error}\n{traceback.format_exc()}")
        finally:
            for seat in self.house.unreleased():
                self.house.release(seat, f"{self.table.label} crashed" if self.error else "the table closed")
            self.house.remote.close()
            self.on_end(self)

    def _watch(self) -> None:
        '''Housekeeping: close the table when nobody's left; release seats the game didn't let go of.'''
        asked: Dict[str, float] = {}
        empty_since = None
        while self.thread.is_alive():
            time.sleep(0.25)
            now = time.monotonic()
            seats = self.house.unreleased()
            for seat in seats:
                if seat.leaving:
                    asked.setdefault(seat.id, now)
                    limit = HOLD_MAX_S if seat.held else (2.0 if seat.gone else LEAVE_GRACE_S)
                    if now - asked[seat.id] > limit:
                        self.log(f"{self.table.label}: the game didn't release {seat.name}; releasing them")
                        self.house.release(seat, "left the table")
            if not seats and not self.house.closing:
                empty_since = empty_since or now
                if now - empty_since > 1.0:
                    self.house.close()
            else:
                empty_since = None
            if self.house.closing and now - (empty_since or now) > 30:
                break


def solo(run_shared: Callable, player_name: str, balance: float, table: dict):
    '''Play a shared game alone on this terminal, as a v1 run() (older casinos, no House).
    Returns the balance, or {"balance", "trophies"} when the casino takes trophies (§3.8).'''
    import os
    import select
    import shutil
    import signal
    import sys
    import termios
    import tty

    house = SharedHouse(str(table.get("label") or ""), float(table.get("min_bet") or 0))
    result = {"balance": float(balance), "trophies": []}
    done = threading.Event()
    out = sys.stdout.buffer

    def send(kind: str, payload: bytes) -> None:
        if kind == "o":
            out.write(payload)
            out.flush()
            return
        msg = json.loads(payload)
        if "balance" in msg:
            result["balance"] = float(msg["balance"])
        result["trophies"] += msg.get("award") or []
        if "release" in msg:
            done.set()

    size = shutil.get_terminal_size((80, 24))
    seat = house.add_person(player_name, balance, (size.columns, size.lines), send)
    game = threading.Thread(target=run_shared, args=(table, house), daemon=True)
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    old_winch = signal.signal(signal.SIGWINCH, lambda *_: house.resize(seat, *shutil.get_terminal_size((80, 24))))
    tty.setcbreak(fd, termios.TCSADRAIN)
    game.start()
    asked = False
    try:
        while not done.is_set() and game.is_alive():
            try:
                if select.select([fd], [], [], 0.1)[0]:
                    data = os.read(fd, 1024)
                    if data:
                        house.keys(seat, data)
            except KeyboardInterrupt:
                if asked:
                    break
                asked = True
                house.ask_leave(seat)
    finally:
        house.close()
        game.join(5)
        signal.signal(signal.SIGWINCH, old_winch)
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        out.write(b"\x1b[0m\x1b[?25h\x1b[?1049l")
        out.flush()
    features = (table.get("casino") or {}).get("features") or []
    return result if "trophies" in features else result["balance"]
