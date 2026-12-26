'''
The `remote` object a multiplayer game gets in `run(..., remote=...)`: GAME_SPEC §3.6.

Games only use the public members documented in the spec. Everything else here is the casino's
side: a *backend* (the table server, or the simulator in casino.remote_sim) seats players, answers
tickets and betting windows, and hears about events, settles and chat.

The game calls this from its own thread; the backend answers from another. One lock covers it all.

Author: Ian Jackson
'''

from __future__ import annotations

import json
import threading
import time
from collections import deque
from typing import Callable, Dict, List, Optional

TIMEOUTS_BEFORE_STANDING = 3


class RemotePlayer:
    def __init__(self, id: str, name: str, balance: float, kind: str = "ai"):
        self.id = id
        self.name = name
        self.kind = kind             # "ai" (a Claude session) or "person" (a friend at the --join client)
        self._balance = round(float(balance), 2)
        self.timeouts = 0            # in a row

    @property
    def label(self) -> str:
        return f"{self.name} (AI)" if self.kind == "ai" else self.name

    @property
    def balance(self) -> float:
        return self._balance

    def __repr__(self) -> str:
        return f"RemotePlayer({self.id!r}, {self.name!r}, {self._balance})"


def check_answer(answer: dict, options: List[dict]) -> Optional[str]:
    '''None if `answer` is one of `options` (with an amount inside its min/max), else why not.'''
    if not isinstance(answer, dict) or "action" not in answer:
        return 'answer with {"action": ...}'
    opt = next((o for o in options if o.get("action") == answer["action"]), None)
    if opt is None:
        return f"'{answer['action']}' isn't a legal move now; choose from: {', '.join(o['action'] for o in options)}"
    if "min" in opt or "max" in opt:
        amount = answer.get("amount")
        if not isinstance(amount, (int, float)) or isinstance(amount, bool):
            return f"'{opt['action']}' needs an amount"
        if amount < opt.get("min", float("-inf")) - 1e-9 or amount > opt.get("max", float("inf")) + 1e-9:
            return f"amount must be between {opt.get('min')} and {opt.get('max')}"
    return None


class Ticket:
    '''One decision asked of one remote player. The game polls it; the backend answers it.'''

    def __init__(self, table: "RemoteTable", player: RemotePlayer, view: dict, options: List[dict],
                 default: dict, seconds: float):
        self._table, self.player = table, player
        self.view, self.options, self.default = view, options, default
        self.opened = time.monotonic()
        self.deadline = self.opened + seconds
        self._answer: Optional[dict] = None
        self.timed_out = False
        self.cancelled = False

    @property
    def seconds_left(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def done(self) -> bool:
        with self._table._lock:
            if self._answer is None and not self.cancelled and time.monotonic() >= self.deadline:
                self._answer, self.timed_out = dict(self.default), True
                self._table._timed_out(self.player)
            return self._answer is not None or self.cancelled

    @property
    def answer(self) -> Optional[dict]:
        self.done()
        return self._answer if self._answer is not None else (dict(self.default) if self.cancelled else None)

    def cancel(self) -> None:
        with self._table._lock:
            self.cancelled = True

    # backend side
    def submit(self, answer: dict) -> Optional[str]:
        '''Answer the ticket. Returns an error to send back to the player, or None if accepted.'''
        with self._table._lock:
            if self._answer is not None or self.cancelled:
                return "too late: that turn is over"
            err = check_answer(answer, self.options)
            if err:
                return err
            self._answer = {k: v for k, v in answer.items() if k in ("action", "amount")}
            self.player.timeouts = 0
            return None


class BettingWindow:
    '''Everyone bets at once (shared games). The game polls it; players submit to it.'''

    def __init__(self, table: "RemoteTable", view: dict, seconds: float,
                 validate: Callable[[str, list], Optional[str]]):
        self._table, self.view, self._validate = table, view, validate
        self.deadline = time.monotonic() + seconds
        self._bets: Dict[str, list] = {p.id: [] for p in table.players}
        self._ready: set = set()
        self._seen: set = set()          # players their backend has shown this window to
        self.closed = False

    @property
    def seconds_left(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    @property
    def bets(self) -> Dict[str, list]:
        with self._table._lock:
            return {pid: list(b) for pid, b in self._bets.items()}

    def ready(self, player_id: str) -> bool:
        with self._table._lock:
            return player_id in self._ready

    def seen(self, player_id: str) -> None:
        '''The backend has shown this window to the player. A backend with `tracks_seen` marks it, and a
        player it never reached isn't timed out when the window closes (the table moved on first).'''
        with self._table._lock:
            self._seen.add(player_id)

    def all_ready(self) -> bool:
        with self._table._lock:
            return all(p.id in self._ready for p in self._table.players)

    def close(self) -> Dict[str, list]:
        with self._table._lock:
            early = time.monotonic() < self.deadline - 0.5    # a person ended betting before time was up
            self.closed = True
            for p in self._table.players:
                if p.id not in self._ready and not self._bets.get(p.id):
                    if self._table.leaving(p.id):            # sitting out on the way out isn't a timeout
                        pass
                    elif getattr(self._table.backend, "tracks_seen", False) and p.id not in self._seen:
                        self._table._notify("on_missed", p)  # closed before they were ever told: not their fault
                    elif early:
                        self._table._notify("on_missed", p)  # someone closed it before the clock ran out (#11)
                    else:
                        self._table._timed_out(p)
                else:
                    p.timeouts = 0
            if self._table._window is self:
                self._table._window = None
            return {p.id: list(self._bets.get(p.id, [])) for p in self._table.players}

    # backend side
    def submit(self, player_id: str, bets: list, done: bool = True) -> Optional[str]:
        '''Replace this player's bets. Returns the game's error, or None if accepted.'''
        if not isinstance(bets, list) or not all(isinstance(b, dict) for b in bets):
            return "bets must be a list of objects"
        with self._table._lock:
            if self.closed or time.monotonic() >= self.deadline:
                return "betting is closed"
            if player_id not in self._bets:
                return "you're not seated for this round"
        err = self._validate(player_id, bets)          # the game's check, outside the lock
        if err:
            return err
        with self._table._lock:
            if self.closed:
                return "betting is closed"
            self._bets[player_id] = list(bets)
            if done:
                self._ready.add(player_id)
            return None


class RemoteTable:
    '''What the game sees as `remote`. See GAME_SPEC §3.6 for the public members.'''

    def __init__(self, turn_seconds: float = 60, backend=None):
        self.turn_seconds = float(turn_seconds)
        self.people_seconds = float(turn_seconds)   # the clock for people (kind "person"); the casino sets it
        self.backend = backend                       # gets on_ask / on_window / on_event / on_settle / on_seat
        self._lock = threading.RLock()
        self._players: List[RemotePlayer] = []
        self._changes: deque = deque()
        self._chat: deque = deque()
        self._tickets: Dict[str, Ticket] = {}
        self._window: Optional[BettingWindow] = None
        self._leaving: set = set()                   # reported as "leaving", still seated
        self.closed = False

    # -- the game's side (GAME_SPEC §3.6) --

    @property
    def players(self) -> List[RemotePlayer]:
        with self._lock:
            return list(self._players)

    def seat_changes(self, keep=()) -> List[dict]:
        '''Apply joins and leaves. A leave for a player in `keep` (e.g. their bets are still working) is
        reported once as "leaving" and stays queued: they stay seated until a call without them in `keep`.'''
        self._notify("on_boundary")
        keep = set(keep or ())
        with self._lock:
            out, held = [], deque()
            while self._changes:
                kind, player = self._changes.popleft()
                if kind == "leave" and player.id in keep and player in self._players:
                    held.append((kind, player))
                    if player.id not in self._leaving:
                        self._leaving.add(player.id)
                        out.append({"type": "leaving", "player": player})
                    continue
                if kind == "join" and player not in self._players:
                    self._players.append(player)
                elif kind == "leave" and player in self._players:
                    self._players.remove(player)
                    self._tickets.pop(player.id, None)
                    self._leaving.discard(player.id)
                else:
                    continue
                out.append({"type": kind, "player": player})
            self._changes.extend(held)
        for change in out:
            self._notify("on_seat", change["type"], change["player"])
        return out

    def leaving(self, player_id: str) -> bool:
        '''Has this player asked to leave (or been stood up) but not left yet?'''
        with self._lock:
            return any(k == "leave" and p.id == player_id for k, p in self._changes)

    def ask(self, player_id: str, view: dict, options: List[dict], default: dict) -> Ticket:
        player = self._player(player_id)
        _check_view(view)
        if check_answer(default, options):
            raise ValueError(f"default {default!r} isn't one of the options")
        seconds = max(self.turn_seconds, self.people_seconds) if player.kind == "person" else self.turn_seconds
        ticket = Ticket(self, player, view, options, default, seconds)
        with self._lock:
            self._tickets[player_id] = ticket
        self._notify("on_ask", player, ticket)
        return ticket

    def open_betting(self, view: dict, seconds: float, validate: Callable[[str, list], Optional[str]]) -> BettingWindow:
        _check_view(view)
        if not isinstance(view.get("examples"), list) or not view["examples"]:
            raise ValueError('a betting window view needs "examples": valid single bets (GAME_SPEC §3.6)')
        window = BettingWindow(self, view, seconds, validate)
        with self._lock:
            self._window = window
        self._notify("on_window", window)
        return window

    def settle(self, player_id: str, net: float, note: str = "") -> None:
        player = self._player(player_id)
        net = round(float(net), 2)
        with self._lock:
            if player._balance + net < -0.005:
                raise ValueError(f"{player.label} can't lose {-net:.2f}: their balance is {player._balance:.2f}")
            player._balance = round(player._balance + net, 2)
        self._notify("on_settle", player, net, note)

    def event(self, text: str) -> None:
        self._notify("on_event", str(text))

    def update(self, player_id: str, view: dict) -> None:
        '''What this player can see has changed (v1.3, GAME_SPEC §3.9). Only the newest view counts.'''
        player = self._player(player_id)
        _check_view(view)
        self._notify("on_update", player, view)

    def award(self, player_id: str, trophies) -> None:
        '''This player earned game trophies (v1.3, GAME_SPEC §3.8): ids from PLUGIN_META["trophies"].'''
        player = self._player(player_id)
        if isinstance(trophies, str):
            trophies = [trophies]
        ids = [str(t) for t in trophies or ()]
        if ids:
            self._notify("on_award", player, ids)

    def messages(self) -> List[tuple]:
        with self._lock:
            out = list(self._chat)
            self._chat.clear()
            return out

    # -- the casino's side --

    def add_player(self, player: RemotePlayer) -> None:
        '''Seat a player at the next round boundary (the game sees it in seat_changes).'''
        with self._lock:
            self._changes.append(("join", player))

    def seat_now(self, player: RemotePlayer) -> None:
        '''Seat a player at once (shared tables, §3.10: they arrive as a "join" event, not via seat_changes).'''
        with self._lock:
            self._changes = deque((k, p) for k, p in self._changes if p.id != player.id)
            if player in self._players:
                return
            self._players.append(player)
        self._notify("on_seat", "join", player)

    def unseat_now(self, player_id: str) -> None:
        '''Stand a player up at once (shared tables: the game released their seat).'''
        with self._lock:
            self._changes = deque((k, p) for k, p in self._changes if p.id != player_id)
            player = next((p for p in self._players if p.id == player_id), None)
            if player is None:
                return
            self._players.remove(player)
            self._tickets.pop(player_id, None)
            self._leaving.discard(player_id)
        self._notify("on_seat", "leave", player)

    def remove_player(self, player_id: str) -> None:
        '''Stand a player up at the next round boundary.'''
        with self._lock:
            player = next((p for p in self._players if p.id == player_id), None)
            pending = next((p for k, p in self._changes if k == "join" and p.id == player_id), None)
            if pending is not None:
                self._changes = deque((k, p) for k, p in self._changes if p.id != player_id)
            elif player is not None and not any(k == "leave" and p is player for k, p in self._changes):
                self._changes.append(("leave", player))

    def say(self, player_id: str, text: str) -> None:
        with self._lock:
            self._chat.append((player_id, str(text)[:140]))

    def ticket_for(self, player_id: str) -> Optional[Ticket]:
        with self._lock:
            t = self._tickets.get(player_id)
            return t if t is not None and t._answer is None and not t.cancelled else None

    @property
    def window(self) -> Optional[BettingWindow]:
        with self._lock:
            return self._window if self._window is not None and not self._window.closed else None

    def close(self) -> None:
        '''The game returned (or failed): cancel everything open.'''
        with self._lock:
            self.closed = True
            for t in self._tickets.values():
                t.cancelled = True
            if self._window is not None:
                self._window.closed = True

    # -- helpers --

    def _player(self, player_id: str) -> RemotePlayer:
        with self._lock:
            for p in self._players:
                if p.id == player_id:
                    return p
        raise KeyError(f"no remote player {player_id!r} is seated")

    def _timed_out(self, player: RemotePlayer) -> None:
        player.timeouts += 1
        self._notify("on_timeout", player)
        if player.timeouts >= TIMEOUTS_BEFORE_STANDING:
            self.remove_player(player.id)

    def _notify(self, hook: str, *args) -> None:
        fn = getattr(self.backend, hook, None)
        if fn is not None:
            fn(*args)


def _check_view(view) -> None:
    if not isinstance(view, dict) or "phase" not in view:
        raise ValueError('view must be a dict with a "phase" (GAME_SPEC §3.6)')
    try:
        json.dumps(view)
    except (TypeError, ValueError) as err:
        raise ValueError(f"view must be JSON-serializable: {err}") from err
