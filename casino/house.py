'''
The House (casino 2.0, docs/plans/2.0-shared-casino.md): the long-running process that owns what the
people at the casino share, and runs a full casino session for each friend.

- Sessions attach over a local control port (127.0.0.1, token in run/house.json) and keep that
  connection open: it is their presence. The House remembers which session has which profile open, so a
  profile is only ever open (and written) in one place, and tells sessions where everyone is.
- Friends connect to the friends' port (47100; 127.0.0.1 unless "Friends on network" is on) with the
  join code. Each gets their own copy of the casino app (main.py --session) in a pseudo-terminal sized to
  their window: terminal bytes go down, keys and resizes come up (casino/terminal_client.py). That's why
  a friend's screen is the host's screen: it's the same program.
- A dropped friend's session keeps running for RESUME_S; their client reconnects with its resume token.

Wire format on the friends' port: one JSON line each way to say hello, then raw terminal bytes from the
House, and frames from the client: b"k" + 2-byte length + keys, or b"r" + 2-byte length + JSON size.
'''

from __future__ import annotations

import errno
import fcntl
import json
import math
import os
import re
import pty
import secrets
import select
import signal
import socket
import socketserver
import struct
import sys
import termios
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from casino.shared import SharedTable


class _LiveSettings:
    '''game_settings.json, read fresh on every lookup (the host may change it in Settings).'''

    def __init__(self, load: Callable[[], dict]):
        self._load = load

    def get(self, key, default=None):
        return self._load().get(key, default)

    def __getitem__(self, key):
        return self._load()[key]

GUEST_PORT = 47100
CHAT_MAX = 200          # characters in one chat message
CHAT_KEEP = 100         # messages the chat room remembers (the House forgets them when it closes)
CHAT_GAP_S = 0.5        # one message per person this often
JOIN_ALPHABET = "ACDEFGHJKMNPQRTUVWXY34679"     # no look-alikes (0/O, 1/I/L, 2/Z, 5/S, 8/B)
MAX_FAILS, LOCKOUT_S = 5, 300.0
RESUME_S = 120.0            # a dropped friend's session waits this long for them to come back
CLOSE_GRACE_S = 10.0        # closing: sessions get this long to save before they're killed
AUTO_IDLE_S = 3.0           # --auto: exit once nobody has been here for this long
AUTO_FIRST_S = 60.0         # --auto: ...or if nobody arrives at all


def _plain(markup: str) -> str:
    import re
    return re.sub(r"\[/?[a-z0-9 #_]*\]", "", str(markup))


def new_join_code() -> str:
    return "".join(secrets.choice(JOIN_ALPHABET) for _ in range(6))


def show_code(code: str) -> str:
    return f"{code[:3]}-{code[3:]}"


def lan_ip() -> str:
    '''This computer's address on the home network (no traffic is sent).'''
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def set_size(fd: int, cols: int, rows: int) -> None:
    cols, rows = max(20, min(int(cols), 500)), max(8, min(int(rows), 300))
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Presence:
    '''One attached session (the host's own, or a friend's): its control connection is its presence.'''

    def __init__(self, sid: str, role: str, pid: int, send: Callable[[dict], None]):
        self.sid, self.role, self.pid, self.send = sid, role, pid, send
        self.name: Optional[str] = None             # the profile open in this session
        self.where = "arriving"                      # what the lobby's Players panel says
        self.table_id: Optional[str] = None
        self.since = time.time()


class Seat:
    '''A friend's session: the casino app in a pty, and (while connected) their client's socket.'''

    def __init__(self, sid: str, pid: int, fd: int, ip: str):
        self.sid, self.pid, self.fd, self.ip = sid, pid, fd, ip
        self.token = secrets.token_hex(16)
        self.sock: Optional[socket.socket] = None
        self.dropped_at: Optional[float] = None
        self.size = (80, 24)
        self.alive = True
        self.lock = threading.Lock()
        # the latest full frame, to repaint a reconnecting friend's screen: the casino and the games draw
        # with rich's full-screen Live, which repaints everything from the top-left (ESC [H) each time
        self.frame = bytearray()
        self.alt = False                 # in the alternate screen
        self.hidden = False              # cursor hidden

    def note(self, data: bytes) -> None:
        for on, off, attr in ((b"\x1b[?1049h", b"\x1b[?1049l", "alt"), (b"\x1b[?25l", b"\x1b[?25h", "hidden")):
            a, b = data.rfind(on), data.rfind(off)
            if a != b:
                setattr(self, attr, a > b)
        home = data.rfind(b"\x1b[H")
        if home >= 0:
            self.frame = bytearray(data[home:])
        else:
            self.frame += data
            if len(self.frame) > 4 << 20:
                del self.frame[:len(self.frame) - (4 << 20)]

    def replay(self) -> bytes:
        return ((b"\x1b[?1049h" if self.alt else b"") + b"\x1b[0m\x1b[2J\x1b[H" + (b"\x1b[?25l" if self.hidden else b"")
                + bytes(self.frame))

    def send(self, data: bytes) -> None:
        with self.lock:
            self.note(data)
            if self.sock is None:
                return
            try:
                self.sock.sendall(data)
            except OSError:
                pass


class House:
    def __init__(self, root: Path, settings: Callable[[], dict], log: Callable[[str], None] = print,
                 auto: bool = False, tables: Callable[[], list] = None):
        self.root, self.settings, self.log, self.auto = root, settings, log, auto
        self.tables = tables or (lambda: [])         # the open tables (casino.tables.Table), for shared tables
        self.shared: Dict[str, SharedTable] = {}     # table id -> the running shared table
        self.run_dir = root / "run"
        self.token = secrets.token_hex(16)
        self.code = new_join_code()
        self.lock = threading.RLock()
        self.presence: Dict[str, Presence] = {}
        self.chat: List[dict] = []                   # 2.2: the casino's public chat room, newest last
        self._chat_at: Dict[str, float] = {}         # session -> when they last spoke (a little flood guard)
        self.seats: Dict[str, Seat] = {}
        self._fails: Dict[str, list] = {}
        self._control = None
        self._guests = None
        self.guest_addr = None
        self.closing = False
        self.stopped = threading.Event()
        self._last_busy = time.monotonic()
        self._ever_busy = False
        self.started = time.time()

    # ---- lifecycle ----

    def start(self) -> int:
        house = self

        class Control(socketserver.StreamRequestHandler):
            def handle(self):
                house.handle_control(self.rfile, self.wfile)

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._control = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Control)
        self._control.daemon_threads = True
        port = self._control.server_address[1]
        threading.Thread(target=self._control.serve_forever, daemon=True).start()
        self.start_guests()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.start_ai()
        path = self.run_dir / "house.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "port": port, "token": self.token}))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        self.control_port = port
        return port

    def start_guests(self) -> Optional[tuple]:
        '''(Re)open the friends' port per the settings. Returns (address, port) or None.'''
        settings = self.settings()
        host = "0.0.0.0" if settings.get("lan_enabled") else "127.0.0.1"
        port = int(settings.get("lan_port") or GUEST_PORT)
        if self._guests is not None and self.guest_addr == (host, port):
            return self.shown_addr()
        self.stop_guests()
        house = self

        class Guest(socketserver.BaseRequestHandler):
            def handle(self):
                house.handle_guest(self.request, self.client_address[0])

        try:
            srv = socketserver.ThreadingTCPServer((host, port), Guest)
        except OSError as err:
            self.log(f"friends can't join: port {port} is busy ({err})")
            self.guest_addr = None
            return None
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self._guests, self.guest_addr = srv, (host, port)
        return self.shown_addr()

    def start_ai(self) -> None:
        '''Claude players (casino_mcp.py) join through the table server, now in the House so they can sit at
        any shared table, with or without the host.'''
        from casino.profiles import ProfileStore
        from casino.table_server import TableServer
        self.store = ProfileStore(self.root / "profiles")
        self.ai = TableServer(self.store, _LiveSettings(self.settings), tables=self.tables, run_dir=self.run_dir,
                              log=lambda m: self.log(_plain(m)), wake=self._broadcast_who)
        self.ai.host = "the host"
        self.ai.shared_hook = self._seat_ai
        self.ai.chat_hook = lambda label, text: self.post_chat(label, text, ai=True)   # their say() is heard casino-wide
        try:
            self.ai.start()
        except OSError as err:
            self.log(f"AI players can't join: {err}")
            self.ai = None

    def _seat_ai(self, agent, table):
        st = self._ensure_table(table)
        st.house.remote.backend = self.ai                # before the game can see (or dismiss) them
        seat = st.house.add_ai(agent.rp)
        self.log(f"{table.label}: {agent.label} sat down")
        threading.Thread(target=self._broadcast_who, daemon=True).start()   # the seat count changed
        return st.house.remote, (lambda: st.house.ask_leave(seat))

    def stop_guests(self) -> None:
        if self._guests is not None:
            self._guests.shutdown()
            self._guests.server_close()
            self._guests = None

    def shown_addr(self) -> Optional[tuple]:
        if self.guest_addr is None:
            return None
        host, port = self.guest_addr
        return ("127.0.0.1" if host == "127.0.0.1" else lan_ip()), port

    def join_line(self) -> Optional[str]:
        addr = self.shown_addr()
        if addr is None:
            return None
        where = "this computer" if addr[0] == "127.0.0.1" else addr[0]
        port = "" if addr[1] == GUEST_PORT else f":{addr[1]}"
        return f"{where}{port} · code {show_code(self.code)}"

    def serve_forever(self) -> None:
        '''Main thread: reap sessions, drop friends who never came back, and (with --auto) leave when empty.'''
        try:
            while not self.stopped.wait(0.5):
                self._reap()
                now = time.monotonic()
                with self.lock:
                    # people keep the House open; Claude players alone don't (one that's gone quiet would keep
                    # it open for ever, #23): the House closes and their tables stand them up
                    people_at_tables = any(st.house.people for st in self.shared.values())
                    busy = bool(self.presence or self.seats or people_at_tables)
                    gone = [seat for seat in self.seats.values()
                            if seat.sock is None and seat.dropped_at and now - seat.dropped_at > RESUME_S]
                for seat in gone:                                # outside the lock: closing a pty can block
                    self.log(f"{seat.sid}: never came back; closing their session")
                    self._end_seat(seat)
                if busy:
                    self._last_busy, self._ever_busy = now, True
                elif self.auto and now - self._last_busy > (AUTO_IDLE_S if self._ever_busy else AUTO_FIRST_S):
                    self.log("nobody's here: closing")
                    break
        finally:
            self.shutdown()

    def close_all(self) -> None:
        '''"Close the casino for everyone": ask every session to save and go, then stop.'''
        with self.lock:
            self.closing = True
            presences = list(self.presence.values())
            seats = list(self.seats.values())
        for p in presences:
            p.send({"event": "closing"})
        with self.lock:
            tables = list(self.shared.values())
        for st in tables:
            st.house.close()
        for seat in seats:
            self._signal(seat, signal.SIGINT)
        deadline = time.monotonic() + CLOSE_GRACE_S
        while time.monotonic() < deadline:
            self._reap()
            with self.lock:
                if not self.seats and not any(p.role == "guest" for p in self.presence.values()):
                    break
            time.sleep(0.2)
        self.stopped.set()

    def shutdown(self) -> None:
        if getattr(self, "ai", None) is not None:
            self.ai.stop()
        with self.lock:
            seats = list(self.seats.values())
        for seat in seats:
            self._signal(seat, signal.SIGKILL)
            self._reap()
        self.stop_guests()
        if self._control is not None:
            self._control.shutdown()
            self._control.server_close()
        try:
            info = json.loads((self.run_dir / "house.json").read_text())
            if info.get("pid") == os.getpid():
                (self.run_dir / "house.json").unlink()
        except (OSError, ValueError):
            pass

    # ---- the control port: sessions ----

    def handle_control(self, rfile, wfile) -> None:
        wlock = threading.Lock()

        def send(obj: dict) -> None:
            with wlock:
                try:
                    wfile.write((json.dumps(obj) + "\n").encode())
                    wfile.flush()
                except OSError:
                    pass

        me: Optional[Presence] = None
        try:
            for raw in rfile:
                try:
                    req = json.loads(raw)
                    if not isinstance(req, dict) or req.get("token") != self.token:
                        raise PermissionError("bad token")
                    op = req.get("op")
                    if op == "sit" and me is None:      # this connection becomes a seat's stream
                        return self.handle_seat(req, rfile, wfile, send)
                    if op == "attach":
                        me = self._attach(req, send)
                        result = self._info(me)
                    else:
                        result = self.request(op, req.get("args") or {}, me)
                    send({"id": req.get("id"), "ok": True, "result": result})
                except PermissionError as err:
                    send({"id": None, "ok": False, "error": str(err)})
                    return
                except (ValueError, KeyError, TypeError) as err:
                    send({"id": req.get("id") if isinstance(req, dict) else None, "ok": False, "error": str(err)})
        except OSError:
            pass                                   # the session vanished (killed, or its computer slept)
        finally:
            if me is not None:
                with self.lock:
                    if self.presence.get(me.sid) is me:
                        del self.presence[me.sid]
                self._broadcast_who()

    def _attach(self, req: dict, send) -> Presence:
        role = req.get("role") if req.get("role") in ("local", "guest") else "local"
        sid = req.get("session") or f"local-{secrets.token_hex(3)}"
        with self.lock:
            if role == "guest" and sid not in self.seats:
                raise PermissionError("no such session")
            me = Presence(sid, role, int(req.get("pid") or 0), send)
            self.presence[sid] = me
        return me

    def request(self, op: str, args: dict, me: Optional[Presence]) -> dict:
        if op == "ping":
            return {"pid": os.getpid()}
        if me is None:
            raise ValueError("attach first")
        if op == "claim":
            return self._claim(me, str(args.get("name") or ""), takeover=bool(args.get("takeover")))
        if op == "release":
            with self.lock:
                me.name = None
            self._broadcast_who()
            return {}
        if op == "where":
            with self.lock:
                me.where = str(args.get("where") or "")[:60]
                me.table_id = args.get("table_id")
            self._broadcast_who()
            return {}
        if op == "who":
            return {"people": self._who()}
        if op == "info":
            return self._info(me)
        if op == "give":
            return self._give(me, str(args.get("to") or ""), args.get("amount"))
        if op == "chat":
            if not me.name:
                raise ValueError("sign in first")
            now = time.monotonic()
            if now - self._chat_at.get(me.sid, 0.0) < CHAT_GAP_S:
                raise ValueError("slow down a little")
            self._chat_at[me.sid] = now
            self.post_chat(me.name, str(args.get("text") or ""), friend=me.role == "guest")
            return {}
        if me.role != "local":
            raise ValueError("only the host can do that")
        if op == "approve":
            agent = self.ai.agents.get(str(args.get("id"))) if self.ai else None
            if agent is None:
                raise ValueError("no such player")
            self.ai.approve(agent, bool(args.get("yes")))
            self._broadcast_who()
            return {}
        if op == "reload":
            addr = self.start_guests()
            return {"join": self.join_line(), "lan": bool(addr and addr[0] != "127.0.0.1")}
        if op == "close":
            threading.Thread(target=self.close_all, daemon=True).start()
            return {}
        raise ValueError(f"unknown op {op!r}")

    # ---- shared tables (2.0, casino/shared.py) ----

    def handle_seat(self, req: dict, rfile, wfile, send) -> None:
        '''A session sits at a shared table: start the table if it isn't running, then pass the seat's
        screen down and its keys up until it stands. Frames both ways: 1 byte kind + 4-byte length + payload.'''
        sid, table_id = req.get("session"), req.get("table_id")
        with self.lock:
            me = self.presence.get(sid)
        if me is None or not me.name or (req.get("name") or "").lower() != me.name.lower():
            return send({"ok": False, "error": "sign in first"})
        table = next((t for t in self.tables() if t.id == table_id), None)
        if table is None or not table.plugin.shared:
            return send({"ok": False, "error": "that table isn't a shared table"})
        balance = float(req.get("balance") or 0)
        if balance < table.min_bet:
            return send({"ok": False, "error": f"{table.label} needs at least ${table.min_bet:,.2f}"})
        try:
            st = self._ensure_table(table)
        except ValueError as err:
            return send({"ok": False, "error": str(err)})
        send({"ok": True, "table": table.label})
        wlock = threading.Lock()

        def out(kind: str, payload: bytes) -> None:
            with wlock:
                wfile.write(kind.encode() + struct.pack(">I", len(payload)) + payload)
                wfile.flush()

        size = (int(req.get("cols") or 80), int(req.get("rows") or 24))
        seat = st.house.add_person(me.name, balance, size, out, sid=sid, options=req.get("options") or {})
        with self.lock:
            me.where, me.table_id = f"at {table.label}", table_id
        self._broadcast_who()
        try:
            while True:
                head = rfile.read(5)
                if len(head) < 5:
                    break
                kind, n = head[:1], struct.unpack(">I", head[1:])[0]
                if n > 1 << 20:
                    break
                body = rfile.read(n) if n else b""
                if len(body) < n:
                    break
                if kind == b"k":
                    st.house.keys(seat, body)
                elif kind == b"r":
                    size = json.loads(body)
                    st.house.resize(seat, int(size["cols"]), int(size["rows"]))
                elif kind == b"j" and json.loads(body).get("leave"):
                    st.house.ask_leave(seat)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            st.house.ask_leave(seat, gone=True)
            with self.lock:
                if me.table_id == table_id:
                    me.where, me.table_id = "in the lobby", None
            self._broadcast_who()

    def _ensure_table(self, table) -> SharedTable:
        '''The running shared table for `table`, started if nobody's there. ValueError if it's full or closing.'''
        with self.lock:
            if self.closing:
                raise ValueError("the casino is closing")
            st = self.shared.get(table.id)
            if st is not None and (not st.thread.is_alive() or st.house.closing):
                st = None
            if st is not None and len(st.house.seats) >= st.max_seats:
                raise ValueError(f"{table.label} is full")
            if st is None:
                st = SharedTable(table.plugin, table, self.log, self._table_ended,
                                 turn_seconds=float(self.settings().get("turn_seconds") or 60))
                st.house._on_late = self._late_settle
                st.house.on_seats = lambda: threading.Thread(target=self._broadcast_who, daemon=True).start()
                self.shared[table.id] = st
                st.start()
                self.log(f"{table.label}: table opened")
            return st

    def _late_settle(self, seat, net: float, note: str) -> None:
        '''A settle for a seat nobody's listening on (their session vanished mid-round). If they're back in a
        session, it applies the result; if not, the House books it on their profile.'''
        if seat.kind == "ai":
            agent = self.ai.agents.get(seat.id) if self.ai else None
            if agent is not None:
                with self.ai.cond:
                    agent.profile.balance = round(agent.profile.balance + net, 2)
                    self.ai._save(agent)
            return
        with self.lock:
            holder = next((p for p in self.presence.values() if (p.name or "").lower() == seat.name.lower()), None)
        if holder is not None:
            holder.send({"event": "settle", "net": net, "note": note})
            return
        try:
            profile = self.store.load(seat.name)
            if profile is not None:
                profile.balance = max(0.0, round(profile.balance + net, 2))
                self.store.save(profile)
                self.log(f"booked {seat.name}'s {net:+.2f} ({note}) after they left")
        except (OSError, ValueError) as err:
            self.log(f"couldn't book {seat.name}'s {net:+.2f}: {err}")

    def _table_ended(self, st: SharedTable) -> None:
        with self.lock:
            if self.shared.get(st.table.id) is st:
                del self.shared[st.table.id]
        self._broadcast_who()
        self.log(f"{st.table.label}: table closed" + (f" ({st.error})" if st.error else ""))

    def _claim(self, me: Presence, name: str, takeover: bool = False) -> dict:
        key = name.strip().lower()
        if not key:
            raise ValueError("no name")
        with self.lock:
            other = next((p for p in self.presence.values() if p is not me and (p.name or "").lower() == key), None)
            old = self.seats.get(other.sid) if other is not None else None
            mine = self.seats.get(me.sid)
            # their own dropped connection (same computer) still holds the profile: offer to take it over
            stale = (old is not None and old.sock is None and mine is not None and old.ip == mine.ip)
            if other is not None and not (stale and takeover):
                return {"ok": False, "why": f"{other.name} is already playing here", "takeover": stale}
        if other is not None:
            self.log(f"{me.sid}: taking over {other.name}'s dropped session {other.sid}")
            def gone(wait: float, lobby_ok: bool = False) -> bool:
                deadline = time.monotonic() + wait
                while time.monotonic() < deadline:
                    with self.lock:
                        if self.presence.get(other.sid) is not other or other.name is None:
                            return True
                        if lobby_ok and other.where == "in the lobby":
                            return False
                    time.sleep(0.1)
                return False
            # Ctrl-C first: a game cashes out and hands back its balance (or, in the lobby, the session saves and
            # leaves). Then a hang-up, which always saves a friend's visit before going (#7). Only then force it.
            self._signal(old, signal.SIGINT)
            if not gone(4, lobby_ok=True):
                time.sleep(0.3)                                  # let the lobby book what the game returned
                self._signal(old, signal.SIGHUP)
                if not gone(6):
                    self._end_seat(old)
            with self.lock:
                if self.presence.get(other.sid) is other:
                    other.name = None
        with self.lock:
            me.name = name.strip()
            me.where = "in the lobby"
            if me.role == "local" and getattr(self, "ai", None) is not None:
                self.ai.host = me.name
        self._broadcast_who()
        return {"ok": True}

    def _who(self) -> List[dict]:
        with self.lock:
            return [{"session": p.sid, "name": p.name, "where": p.where, "table_id": p.table_id,
                     "friend": p.role == "guest", "online": p.role != "guest" or self._online(p.sid)}
                    for p in self.presence.values() if p.name]

    def _tables_info(self) -> Dict[str, list]:
        """Each running shared table's seats: {table id: [taken, max]} (people and Claude players)."""
        with self.lock:
            running = list(self.shared.values())
        return {st.table.id: [len(st.house.seats), st.max_seats] for st in running
                if st.thread.is_alive() and not st.house.closing}

    def _online(self, sid: str) -> bool:
        seat = self.seats.get(sid)
        return seat is None or seat.sock is not None

    def _info(self, me: Optional[Presence]) -> dict:
        return {"session": me.sid if me else None, "join": self.join_line(), "code": show_code(self.code),
                "people": self._who(), "pid": os.getpid(), "tables": self._tables_info(),
                "chat": list(self.chat), **self._agents()}

    def _agents(self) -> dict:
        '''Claude players, for the Players panel, and the joins waiting for the host's OK.'''
        ai = getattr(self, "ai", None)
        if ai is None:
            return {"agents": [], "pending": []}

        def where(a) -> str:
            table = ai.table_name(a.table_id)
            return {"pending": f"asking to join {table}", "approved": f"waiting at {table}",
                    "seated": f"at {table}"}.get(a.status, "")
        return {"agents": [[a.label, a.profile.balance, where(a)] for a in ai.players()],
                "pending": [{"id": a.id, "label": a.label, "new": a.new, "balance": a.profile.balance,
                             "table": ai.table_name(a.table_id)} for a in ai.pending()]}

    def _give(self, me: Presence, to: str, amount) -> dict:
        """Send money to someone else in the casino. The sender's session has already checked it can afford
        it and takes it off once this says it's delivered; the recipient's session adds it."""
        try:
            amount = round(float(amount), 2)
            if not math.isfinite(amount):
                raise ValueError(amount)
        except (TypeError, ValueError):
            raise ValueError("that isn't an amount")
        if not me.name:
            raise ValueError("sign in first")
        if amount <= 0:
            raise ValueError("send more than $0")
        with self.lock:
            them = [p for p in self.presence.values() if p.name and p.name.lower() == to.lower()]
        if not them or to.lower() == me.name.lower():
            raise ValueError(f"{to} isn't in the casino")
        for p in them:
            p.send({"event": "gift", "from": me.name, "amount": amount})
        self.log(f"{me.name} sent {them[0].name} ${amount:,.2f}")
        return {"to": them[0].name}

    def post_chat(self, who: str, text: str, ai: bool = False, friend: bool = False) -> None:
        """Say something in the public chat room: everyone in the casino hears it, wherever they are."""
        text = " ".join(str(text).split())[:CHAT_MAX]
        if not text:
            return
        msg = {"who": who, "text": text, "time": time.time(), "ai": ai, "friend": friend}
        with self.lock:
            self.chat.append(msg)
            del self.chat[:-CHAT_KEEP]
            presences = list(self.presence.values())
        for p in presences:
            p.send({"event": "chat", **msg})
        if not ai and getattr(self, "ai", None) is not None:
            self.ai.hear(who, text)

    def _broadcast_who(self) -> None:
        msg = {"event": "who", "people": self._who(), "tables": self._tables_info(), **self._agents()}
        with self.lock:
            presences = list(self.presence.values())
        for p in presences:
            p.send(msg)

    # ---- the friends' port ----

    def _locked(self, ip: str) -> bool:
        with self.lock:
            rec = self._fails.get(ip)
            return bool(rec and rec[1] > time.monotonic())

    def _failed(self, ip: str) -> None:
        with self.lock:
            rec = self._fails.setdefault(ip, [0, 0.0])
            rec[0] += 1
            if rec[0] >= MAX_FAILS:
                rec[0], rec[1] = 0, time.monotonic() + LOCKOUT_S
                self.log(f"{ip}: {MAX_FAILS} wrong join codes, locked out for {LOCKOUT_S / 60:.0f} minutes")

    def handle_guest(self, sock: socket.socket, ip: str) -> None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        f = sock.makefile("rb")

        def reply(obj: dict) -> None:
            sock.sendall((json.dumps(obj) + "\n").encode())

        try:
            sock.settimeout(15)
            line = f.readline(4096)
            sock.settimeout(None)
            hello = json.loads(line or b"{}")
            if not isinstance(hello, dict) or hello.get("op") != "hello":
                return reply({"ok": False, "error": "this is a Terminal Casino; run python main.py --join"})
            if self.closing:
                return reply({"ok": False, "error": "the casino is closing"})
            if self._locked(ip):
                return reply({"ok": False, "error": "too many wrong codes; wait 5 minutes"})
            size = (int(hello.get("cols") or 80), int(hello.get("rows") or 24))
            seat = None
            token = hello.get("resume")
            if token:
                with self.lock:
                    seat = next((s for s in self.seats.values() if s.alive and secrets.compare_digest(s.token, token)), None)
                if seat is None:
                    return reply({"ok": False, "error": "that session has ended", "ended": True})
            else:
                code = "".join(ch for ch in str(hello.get("code") or "").upper() if ch.isalnum())
                if not secrets.compare_digest(code, self.code):
                    self._failed(ip)
                    return reply({"ok": False, "error": "that join code isn't right: it's shown in the host's lobby"})
                with self.lock:
                    self._fails.pop(ip, None)
                seat = self._spawn(ip, size, hello)
            reply({"ok": True, "resume": seat.token, "session": seat.sid})
            with seat.lock:
                old, seat.sock, seat.dropped_at = seat.sock, sock, None
                if token:
                    sock.sendall(seat.replay())       # their screen as it is now, before anything new
            if old is not None:
                try:
                    old.close()
                except OSError:
                    pass
            self._resize(seat, size, force=bool(token) and size != seat.size)
            self._broadcast_who()
            self._pump_keys(seat, sock, f)
        except (OSError, ValueError):
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _spawn(self, ip: str, size: tuple, hello: Optional[dict] = None) -> Seat:
        '''A friend's own casino session: main.py --session in a pseudo-terminal, set up to draw for the
        friend's terminal (its TERM, its 24-bit colour support or not, its background colour).'''
        hello = hello or {}
        sid = f"friend-{secrets.token_hex(3)}"
        term = str(hello.get("term") or "xterm-256color")
        term = term if re.fullmatch(r"[A-Za-z0-9._+-]{1,40}", term) else "xterm-256color"
        env = dict(os.environ, TERM=term, CASINO_SESSION=sid, CASINO_FRIEND_IP=ip)
        for name in ("COLUMNS", "LINES", "COLORTERM", "COLORFGBG", "CASINO_TERM_BG"):
            env.pop(name, None)
        if str(hello.get("colorterm") or "") in ("truecolor", "24bit"):
            env["COLORTERM"] = "truecolor"
        if re.fullmatch(r"#[0-9a-fA-F]{6}", str(hello.get("bg") or "")):
            env["CASINO_TERM_BG"] = hello["bg"]
        argv = [sys.executable, str(self.root / "main.py"), "--session", sid]
        pid, fd = pty.fork()
        if pid == 0:                                          # the child: become the friend's casino
            try:
                os.chdir(self.root)
                os.execve(sys.executable, argv, env)
            finally:
                os._exit(127)
        set_size(fd, *size)
        seat = Seat(sid, pid, fd, ip)
        seat.size = size
        with self.lock:
            self.seats[sid] = seat
        self.log(f"{sid}: a friend arrived from {ip} (pid {pid})")
        threading.Thread(target=self._pump_screen, args=(seat,), daemon=True).start()
        return seat

    def _pump_screen(self, seat: Seat) -> None:
        '''The session's terminal output, to the friend's client.'''
        while True:
            try:
                data = os.read(seat.fd, 65536)
            except OSError as err:
                if err.errno == errno.EINTR:
                    continue
                break
            if not data:
                break
            seat.send(data)
        self._end_seat(seat)

    def _pump_keys(self, seat: Seat, sock: socket.socket, f) -> None:
        '''The friend's keys and window size, to their session. Returns when they disconnect.'''
        while seat.alive:
            head = f.read(3)
            if len(head) < 3:
                break
            kind, n = head[:1], struct.unpack(">H", head[1:])[0]
            body = f.read(n) if n else b""
            if len(body) < n:
                break
            if kind == b"k":
                try:
                    os.write(seat.fd, body)
                except OSError:
                    break
            elif kind == b"r":
                try:
                    size = json.loads(body)
                    self._resize(seat, (int(size["cols"]), int(size["rows"])))
                except (ValueError, KeyError, TypeError, OSError):
                    pass
        with seat.lock:
            if seat.sock is sock:
                seat.sock, seat.dropped_at = None, time.monotonic()
        if seat.alive:
            self.log(f"{seat.sid}: connection dropped; keeping their session for {RESUME_S:.0f}s")
            self._broadcast_who()

    def _resize(self, seat: Seat, size: tuple, force: bool = False) -> None:
        if not seat.alive:
            return
        if force:       # a reconnect from a different-sized window: nudge the size so the session redraws
            set_size(seat.fd, size[0] - 1, size[1])
            time.sleep(0.3)
        set_size(seat.fd, *size)
        seat.size = size
        if force:
            self._signal(seat, signal.SIGWINCH)

    def _signal(self, seat: Seat, sig: int) -> None:
        try:
            os.killpg(seat.pid, sig)
        except OSError:
            try:
                os.kill(seat.pid, sig)
            except OSError:
                pass

    def _end_seat(self, seat: Seat) -> None:
        with self.lock:
            if not seat.alive:
                return
            seat.alive = False
            self.seats.pop(seat.sid, None)
            sock, seat.sock = seat.sock, None
        self._signal(seat, signal.SIGHUP)
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
                sock.close()
            except OSError:
                pass
        try:
            os.close(seat.fd)
        except OSError:
            pass
        self.log(f"{seat.sid}: left")
        self._broadcast_who()

    def _reap(self) -> None:
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
            with self.lock:
                seat = next((s for s in self.seats.values() if s.pid == pid), None)
            if seat is not None:
                self._end_seat(seat)


def serve(root: Path, load_settings: Callable[[], dict], auto: bool = False, tables: Callable[[], list] = None) -> int:
    '''python main.py --serve [--auto]: run the House. --auto is how a host's session starts it.'''
    run_dir = root / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    if auto:
        log_file = open(run_dir / "house.log", "a", buffering=1)

        def log(msg: str) -> None:
            log_file.write(time.strftime("%H:%M:%S ") + msg + "\n")
    else:
        def log(msg: str) -> None:
            print(time.strftime("%H:%M:%S ") + msg, flush=True)
    running = running_house(run_dir)
    if running is not None:
        log(f"the casino is already open (pid {running['pid']})")
        return 1
    house = House(root, load_settings, log=log, auto=auto, tables=tables)
    house.start()
    signal.signal(signal.SIGTERM, lambda *_: house.stopped.set())
    if not auto:
        signal.signal(signal.SIGINT, lambda *_: threading.Thread(target=house.close_all, daemon=True).start())
        line = house.join_line()
        print("Terminal Casino is open." + (f" Friends join with: python main.py --join "
                                            f"{line.replace('this computer', '').replace(' · code ', ' ').strip()}"
                                            if line else ""), flush=True)
        print("Ctrl-C closes it for everyone.", flush=True)
    log(f"open (pid {os.getpid()}, friends: {house.join_line()})")
    house.serve_forever()
    log("closed")
    return 0


def running_house(run_dir: Path) -> Optional[dict]:
    '''The House's run/house.json if one is answering, else None.'''
    try:
        info = json.loads((run_dir / "house.json").read_text())
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=1) as s:
            s.sendall((json.dumps({"token": info["token"], "op": "ping"}) + "\n").encode())
            s.settimeout(2)
            reply = s.makefile("rb").readline()
        return info if json.loads(reply or b"{}").get("ok") else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
