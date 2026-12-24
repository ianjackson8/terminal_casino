'''
The table server: lets AI players (Claude Code sessions, through casino_mcp.py) join the casino.

It listens on 127.0.0.1 only, on a random port, and writes the port and a fresh token to
run/table_server.json (mode 600) for the MCP server to read. One JSON object per line each way:

    → {"id": 7, "token": "…", "player": "p_3f9a…", "op": "act", "args": {"action": "hit"}}
    ← {"id": 7, "ok": true, "result": {"accepted": true}}

From 1.4 it also has a second listener for **people** (friends at `python main.py --join`), see
`start_guests`: on 127.0.0.1, or on the home network when the host turns that on in Settings. Guests
sign in with the casino's join code (shown in the lobby) instead of the token file, then use the same
operations with their player id.

It also is the *backend* of the `remote` object a game gets (casino/remote.py): it hears about
turns, betting windows, events and settles, and passes them on to each AI player.
See docs/MULTIPLAYER.md.

Author: Ian Jackson
'''

from __future__ import annotations

import json
import os
import re
import secrets
import socketserver
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Dict, List, Optional

from casino.profiles import Profile
from casino.remote import RemotePlayer, RemoteTable
from casino.tables import bet_range, rules_summary
from casino.tui import money
from rich.markup import escape as esc_markup

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._'-]{0,22}[A-Za-z0-9.]$")
WAIT_MAX = 30.0
CHAT_GAP = 5.0


GUEST_PORT = 47100
CODE_ALPHABET = "ACDEFGHJKMNPQRTUVWXY34679"     # no 0/O, 1/I/L, 2/Z, 5/S, 8/B
MAX_FAILS, LOCKOUT_S = 5, 300.0
PEOPLE_SECONDS = 90


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


def show_code(code: str) -> str:
    return f"{code[:3]}-{code[3:]}"


def lan_address() -> str:
    '''This machine's address on the home network (no packets are sent).'''
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Agent:
    def __init__(self, profile: Profile, new: bool, kind: str = "ai"):
        self.id = "p_" + secrets.token_hex(12)          # also the secret the MCP server (or guest client) holds
        self.profile = profile
        self.new = new
        self.kind = kind                                 # "ai" (MCP) or "person" (the --join client)
        self.connected = True                            # people: is their client connected right now
        self.view_seq = 0                                # bumps with every remote.update
        self.conns = 0                                   # people: open client connections
        self.shown: set = set()                          # people: tickets/windows already sent (once each)
        self.table_id: Optional[str] = None
        self.status = "lobby"          # lobby · pending · approved (waiting for the host) · seated
        self.events: deque = deque(maxlen=200)
        self.results: deque = deque(maxlen=50)
        self.refused = False
        self.leaving = False
        self.last_chat = 0.0
        self.rp: Optional[RemotePlayer] = None
        self.latest_view: Optional[dict] = None     # newest remote.update view (§3.9)
        # 2.0: seated at a shared table in the House (§3.10): its RemoteTable, its Table, and how to stand up
        self.remote: Optional[RemoteTable] = None
        self.table_obj = None
        self.leave_hook: Optional[Callable[[], None]] = None

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def label(self) -> str:
        return f"{self.profile.name} (AI)" if self.kind == "ai" else self.profile.name


class TableServer:
    def __init__(self, store, settings: dict, tables: Callable[[], list], run_dir: Path,
                 log: Callable[[str], None] = lambda m: None, wake: Callable[[], None] = lambda: None):
        self.store, self.settings, self.tables, self.run_dir = store, settings, tables, run_dir
        self.log, self.wake = log, wake
        self.host = ""                                   # the human's name
        self.host_table = None                           # the Table the human is sitting at, if any
        self.remote: Optional[RemoteTable] = None
        # 2.0: the House seats AI players at shared tables: shared_hook(agent, table) seats them and returns
        # (RemoteTable, leave function); raises ValueError if the table is full
        self.shared_hook: Optional[Callable] = None
        self.agents: Dict[str, Agent] = {}
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.token = secrets.token_hex(16)
        self.closed = False
        self._server: Optional[socketserver.ThreadingTCPServer] = None
        self._seated_at = 0.0
        self._waiting = 0                                # wait_for_turn calls in progress
        self.code = new_code()                           # what friends type to join (people only)
        self._guests: Optional[socketserver.ThreadingTCPServer] = None
        self.guest_addr: Optional[tuple] = None          # (host, port) the guest listener is on
        self._fails: Dict[str, list] = {}                # ip -> [count, locked_until]

    # == lifecycle ==

    def start(self) -> int:
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                for raw in self.rfile:
                    try:
                        req = json.loads(raw)
                        if not isinstance(req, dict):
                            raise ValueError
                    except ValueError:
                        self._send({"ok": False, "error": "bad request: send one JSON object per line"})
                        continue
                    self._send(server.handle(req))

            def _send(self, obj):
                self.wfile.write((json.dumps(obj) + "\n").encode())
                self.wfile.flush()

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        path = self.run_dir / "table_server.json"
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"port": port, "token": self.token, "pid": os.getpid()}, f)
        os.replace(tmp, path)
        return port

    # == people: the guest listener (1.4) ==

    def start_guests(self) -> Optional[tuple]:
        '''Listen for friends' --join clients: on the home network if the host allows it, else only on this
        machine (a second terminal). Restarts the listener if it was running. Returns (address, port).'''
        self.stop_guests()
        server = self
        lan = bool(self.settings.get("lan_enabled"))
        port = int(self.settings.get("lan_port") or GUEST_PORT)

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                ip = self.client_address[0]
                me = None
                try:
                    for raw in self.rfile:
                        if len(raw) > 65536:
                            break
                        try:
                            req = json.loads(raw)
                            if not isinstance(req, dict):
                                raise ValueError
                        except ValueError:
                            self._send({"ok": False, "error": "bad request"})
                            continue
                        reply = server.handle_guest(req, ip)
                        who = None
                        if reply.get("ok") and isinstance(reply.get("result"), dict) and reply["result"].get("player"):
                            who = reply["result"]["player"]
                        elif reply.get("ok") and req.get("player") in server.agents:
                            who = req.get("player")
                        if who and me is None:
                            me = who
                            server._conn_open(me)
                        self._send(reply)
                except OSError:
                    pass
                finally:
                    if me:
                        server._conn_closed(me)

            def _send(self, obj):
                self.wfile.write((json.dumps(obj) + "\n").encode())
                self.wfile.flush()

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        try:
            self._guests = socketserver.ThreadingTCPServer(("0.0.0.0" if lan else "127.0.0.1", port), Handler)
        except OSError as err:
            self.log(f"[yellow]Friends can't join this visit: port {port} is busy ({err}). "
                     "Change the port in Settings.[/]")
            self._guests = None
            return None
        self._guests.daemon_threads = True
        threading.Thread(target=self._guests.serve_forever, daemon=True).start()
        self.guest_addr = (lan_address() if lan else "127.0.0.1", port)
        return self.guest_addr

    def stop_guests(self) -> None:
        if self._guests is not None:
            self._guests.shutdown()
            self._guests.server_close()
            self._guests = None
            self.guest_addr = None

    def new_join_code(self) -> str:
        with self.lock:
            self.code = new_code()
        return self.code

    def guest_line(self) -> Optional[str]:
        '''For the lobby: where friends join, and the code.'''
        if self.guest_addr is None:
            return None
        host, port = self.guest_addr
        where = host if port == GUEST_PORT else f"{host}:{port}"
        return f"{where} · code {show_code(self.code)}"

    def _conn_open(self, player_id: str) -> None:
        with self.cond:
            a = self.agents.get(player_id)
            if a is not None:
                a.conns += 1

    def _conn_closed(self, player_id: str) -> None:
        with self.cond:
            a = self.agents.get(player_id)
            if a is None:
                return
            a.conns = max(0, a.conns - 1)
            if a.conns == 0:
                self._guest_gone(player_id)

    def _guest_gone(self, player_id: str) -> None:
        with self.cond:
            a = self.agents.get(player_id)
            if a is None or a.kind != "person" or not a.connected:
                return
            a.connected = False
            self.log(f"[cyan]{esc_markup(a.label)}[/] lost their connection"
                     + (" (their seat is kept)." if a.status == "seated" else "."))
            self.cond.notify_all()

    def handle_guest(self, req: dict, ip: str) -> dict:
        '''A request from a --join client. "hello" and "sign_in" need no player; everything else needs a
        signed-in person's player id. The AI token is never accepted here, nor needed.'''
        rid = req.get("id")
        op, args = req.get("op"), req.get("args") or {}
        if not isinstance(args, dict):
            return {"id": rid, "ok": False, "error": "args must be an object"}
        try:
            if op == "hello":
                return {"id": rid, "ok": True, "result": self.op_hello()}
            if op == "sign_in":
                return {"id": rid, "ok": True, "result": self.op_sign_in(ip, **args)}
            agent = self.agents.get(req.get("player") or "")
            if agent is None or agent.kind != "person":
                return {"id": rid, "ok": False, "error": "sign in first"}
            if not agent.connected:
                with self.cond:
                    agent.connected = True
                    self.log(f"[cyan]{esc_markup(agent.label)}[/] is back.")
            if op == "status":
                result = self.op_status(agent.id)
            elif op == "set_pin":
                result = self.op_set_pin(agent, **args)
            elif op == "bye":
                result = self.op_bye(agent)
            elif op in OPS:
                result = getattr(self, f"op_{op}")(agent, **args)
            else:
                return {"id": rid, "ok": False, "error": f"unknown op {op!r}"}
        except TypeError as err:
            return {"id": rid, "ok": False, "error": f"bad arguments for {op}: {err}"}
        except ValueError as err:
            return {"id": rid, "ok": False, "error": str(err)}
        return {"id": rid, "ok": True, "result": result}

    def op_hello(self) -> dict:
        from casino import __version__
        games = {}
        for t in self.tables():
            games[t.plugin.key] = t.plugin.version
        return {"casino": "Terminal Casino", "version": __version__, "host": self.host,
                "games": games, "open": not self.closed}

    def _failed(self, ip: str) -> None:
        with self.lock:
            rec = self._fails.setdefault(ip, [0, 0.0])
            rec[0] += 1
            if rec[0] >= MAX_FAILS:
                rec[0], rec[1] = 0, time.monotonic() + LOCKOUT_S
                self.log(f"[yellow]Too many wrong join codes or PINs from {ip}: locked out for "
                         f"{LOCKOUT_S / 60:.0f} minutes.[/]")

    def op_sign_in(self, ip: str, code: str = "", name: str = "", pin: Optional[str] = None,
                   new_pin: Optional[str] = None) -> dict:
        with self.lock:
            rec = self._fails.get(ip)
            if rec and rec[1] > time.monotonic():
                raise ValueError(f"too many wrong tries; wait {int(rec[1] - time.monotonic()) // 60 + 1} minutes")
        if "".join(str(code).upper().split()).replace("-", "") != self.code:
            self._failed(ip)
            raise ValueError("that join code isn't right: it's shown in the host's lobby, like K7P-Q2M")
        name = " ".join(str(name).split())
        if not NAME_RE.match(name):
            raise ValueError("pick a name of 2–24 characters: letters, digits, spaces and . _ ' - "
                             "(starting with a letter or digit)")
        with self.cond:
            if name.lower() == self.host.lower():
                raise ValueError(f"{name} is the host's profile; sign in as yourself")
            for a in self.agents.values():
                if a.name.lower() == name.lower():
                    if a.kind == "person" and not a.connected:
                        if not a.profile.check_pin(pin):
                            self._failed(ip)
                            raise ValueError("wrong PIN" if pin else f"{a.name} has a PIN; enter it")
                        a.connected = True              # reconnect: same seat, same id
                        a.shown.clear()                 # their new client needs the open turn again
                        self.log(f"[cyan]{esc_markup(a.label)}[/] reconnected.")
                        self.cond.notify_all()
                        return self._signed_in(a, back=True)
                    raise ValueError(f"{a.name} is already playing here; pick another name")
            try:
                profile = self.store.load(name)
            except ValueError:
                raise ValueError(f"the saved profile for {name} can't be read; pick another name")
            new = profile is None
            if profile is not None and profile.is_agent:
                raise ValueError(f"{profile.name} is an AI player's profile; pick another name")
            if profile is not None and not profile.check_pin(pin):
                self._failed(ip)
                raise ValueError("wrong PIN" if pin else f"{profile.name} has a PIN; enter it")
            if new:
                buy_in = float(self.settings.get("init_balance", 500))
                profile = Profile(name=name, balance=buy_in, bought_in=buy_in, intro_seen=True)
            if new_pin is not None:
                profile.set_pin(new_pin)
            profile.sessions += 1
            agent = Agent(profile, new, kind="person")
            self.agents[agent.id] = agent
            self._fails.pop(ip, None)
            self._save(agent)
        self.log(f"[cyan]{esc_markup(agent.label)}[/] {'joined the casino' if new else 'is back'} "
                 f"with {money(profile.balance)}.")
        self.wake()
        return self._signed_in(agent, back=False)

    def _signed_in(self, agent: Agent, back: bool) -> dict:
        return {"player": agent.id, "name": agent.name, "label": agent.label, "balance": agent.profile.balance,
                "new": agent.new, "has_pin": bool(agent.profile.pin), "host": self.host, "resumed": back,
                "status": agent.status, "table": self.table_name(agent.table_id) if agent.table_id else None}

    def op_bye(self, agent: Agent) -> dict:
        '''A friend closes their client: stand up (after the round, if seated) and sign out.'''
        with self.cond:
            seated = agent.status == "seated" and self._r(agent) is not None
            if seated:
                agent.leaving = True
                self._stand(agent)
            self._save(agent)
            if not seated:
                self.agents.pop(agent.id, None)
            else:
                agent.connected = False          # stands up at the round boundary; detach/on_seat tidy up
            self.cond.notify_all()
        self.log(f"[cyan]{esc_markup(agent.label)}[/] cashed out with {money(agent.profile.balance)}.")
        return {"status": "bye", "balance": agent.profile.balance}

    def op_set_pin(self, agent: Agent, pin: Optional[str] = None) -> dict:
        agent.profile.set_pin(pin or None)
        self._save(agent)
        return {"has_pin": bool(agent.profile.pin)}

    def stop(self) -> None:
        self.stop_guests()
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        # give AI players waiting in wait_for_turn a moment to hear "casino_closed" before we exit
        deadline = time.monotonic() + 1.5
        while self._waiting and time.monotonic() < deadline:
            time.sleep(0.05)
        for a in list(self.agents.values()):
            self._save(a)
        try:
            (self.run_dir / "table_server.json").unlink()
        except FileNotFoundError:
            pass
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    # == the lobby's side ==

    def pending(self) -> List[Agent]:
        with self.lock:
            return [a for a in self.agents.values() if a.status == "pending"]

    def approve(self, agent: Agent, yes: bool) -> None:
        with self.cond:
            if agent.status != "pending":
                return
            if yes:
                agent.status = "approved"
                table = next((t for t in self.tables() if t.id == agent.table_id), None)
                if table is not None and self._shared(table):
                    agent.events.append(f"{self.host} let you sit down.")
                    self._seat_shared(agent, table)
                else:
                    agent.events.append(f"{self.host} let you sit down. You're dealt in when they sit at the table.")
                    if self.remote is not None and self.host_table is not None and self.host_table.id == agent.table_id:
                        self._seat(agent)
            else:
                agent.status, agent.table_id, agent.refused = "lobby", None, True
            self.cond.notify_all()

    def players(self) -> List[Agent]:
        '''AI players at the casino, for the Players panel.'''
        with self.lock:
            return [a for a in self.agents.values() if a.status in ("approved", "seated", "pending")]

    def table_name(self, table_id: Optional[str]) -> str:
        t = next((t for t in self.tables() if t.id == table_id), None)
        return t.label if t is not None else "?"

    # == run_table's side ==

    def attach(self, table) -> Optional[RemoteTable]:
        '''The human sits down: a RemoteTable for the game, with every approved AI player for this table.'''
        with self.cond:
            self.host_table = table
            if table.seats_for_ai <= 0 or not table.plugin.accepts_remote:
                return None
            self.remote = RemoteTable(turn_seconds=table.turn_seconds, backend=self)
            self.remote.people_seconds = float(self.settings.get("people_turn_seconds") or PEOPLE_SECONDS)
            self._seated_at = time.time()
            for a in self.agents.values():
                if a.table_id == table.id and a.status == "approved":
                    self._seat(a)
            self.cond.notify_all()
            return self.remote

    def detach(self) -> None:
        '''The human left the table (or the game failed): stand everyone up; money already settled stays.'''
        with self.cond:
            if self.remote is not None:
                self.remote.close()
            for a in self.agents.values():
                if a.status == "seated":
                    a.status = "approved" if not a.leaving else "lobby"
                    if a.leaving:
                        a.table_id, a.leaving = None, False
                    a.rp = None
                    a.latest_view = None
                    a.events.append(f"{self.host} left the table. You'll be dealt in when they sit down again.")
                    self._save(a)
            self.remote, self.host_table = None, None
            self.cond.notify_all()

    def _seat(self, agent: Agent) -> None:
        seated = sum(1 for a in self.agents.values() if a.status == "seated" and a.table_id == agent.table_id)
        if self.host_table is None or seated >= self.host_table.seats_for_ai:
            return
        agent.rp = RemotePlayer(agent.id, agent.name, agent.profile.balance, kind=agent.kind)
        agent.status = "seated"
        self.remote.add_player(agent.rp)
        agent.events.append(f"Seated at {self.host_table.label}. You're dealt in from the next round.")

    # == backend hooks (called by RemoteTable, from the game's thread) ==

    def _agent(self, player) -> Optional[Agent]:
        return self.agents.get(player.id)

    def on_boundary(self) -> None:
        pass

    def on_seat(self, kind: str, player) -> None:
        with self.cond:
            a = self._agent(player)
            if a is None:
                return
            if kind == "leave":
                a.status, a.rp = "lobby", None
                a.table_id, a.leaving = None, False
                a.remote, a.table_obj, a.leave_hook = None, None, None
                a.events.append("You left the table.")
                self.log(f"[{'magenta' if a.kind == 'ai' else 'cyan'}]{esc_markup(a.label)}[/] left the table.")
                self._save(a)
                if a.kind == "person" and not a.connected:
                    self.agents.pop(a.id, None)      # signed out (bye) or gone: free the name
            elif kind == "leaving":
                a.events.append("You'll leave once your bets still working are settled.")
            self.cond.notify_all()

    def on_ask(self, player, ticket) -> None:
        with self.cond:
            self.cond.notify_all()

    def on_window(self, window) -> None:
        with self.cond:
            self.cond.notify_all()

    def on_event(self, text: str) -> None:
        with self.cond:
            for a in self.agents.values():
                if a.status == "seated":
                    a.events.append(text)
            self.cond.notify_all()

    def on_timeout(self, player) -> None:
        with self.cond:
            a = self._agent(player)
            if a is not None:
                a.events.append("You ran out of time; the table made the safe move for you.")
            self.cond.notify_all()

    def on_settle(self, player, net: float, note: str) -> None:
        with self.cond:
            a = self._agent(player)
            if a is None:
                return
            before = a.profile.balance
            a.profile.balance = player.balance
            table = a.table_obj or self.host_table
            if table is not None:
                a.profile.record(table.label, before, player.balance, max(0.0, time.time() - self._seated_at),
                                 game=table.plugin.name)
                self._seated_at = time.time()
            a.results.append({"net": net, "note": note, "balance": player.balance})
            self._save(a)
            self.cond.notify_all()

    def on_update(self, player, view: dict) -> None:
        '''A game's remote.update (§3.9): keep the newest view; people's clients draw it between turns.
        AI players aren't sent these (they cost tokens and change nothing they can do).'''
        with self.cond:
            a = self._agent(player)
            if a is not None and a.kind == "person":
                a.latest_view = view
                a.view_seq += 1
                self.cond.notify_all()

    def on_award(self, player, ids: list) -> None:
        '''A game's remote.award (§3.8): unlock its trophies on that player's profile.'''
        from casino import achievements
        with self.cond:
            a = self._agent(player)
            table = (a.table_obj if a is not None else None) or self.host_table
            if a is None or table is None:
                return
            for t in achievements.award_game(a.profile, table.plugin, ids):
                a.events.append(f"★ Trophy: {t['name']} — {t['desc']}")
            self._save(a)
            self.cond.notify_all()

    # == requests from AI players ==

    def handle(self, req: dict) -> dict:
        rid = req.get("id")
        if req.get("token") != self.token:
            return {"id": rid, "ok": False, "error": "bad token: the casino was restarted, so reconnect"}
        op, args = req.get("op"), req.get("args") or {}
        if not isinstance(args, dict):
            return {"id": rid, "ok": False, "error": "args must be an object"}
        try:
            if op == "status":
                result = self.op_status(req.get("player"))
            elif op == "register":
                result = self.op_register(str(args.get("name", "")))
            else:
                agent = self.agents.get(req.get("player") or "")
                if agent is None:
                    return {"id": rid, "ok": False, "error": "register first: call register(name)"}
                fn = getattr(self, f"op_{op}", None) if op in OPS else None
                if fn is None:
                    return {"id": rid, "ok": False, "error": f"unknown op {op!r}"}
                result = fn(agent, **args)
        except TypeError as err:
            return {"id": rid, "ok": False, "error": f"bad arguments for {op}: {err}"}
        except ValueError as err:
            return {"id": rid, "ok": False, "error": str(err)}
        return {"id": rid, "ok": True, "result": result}

    def op_status(self, player_id: Optional[str]) -> dict:
        a = self.agents.get(player_id or "")
        you = None
        if a is not None:
            you = {"name": a.name, "label": a.label, "balance": a.profile.balance, "status": a.status,
                   "table": self.table_name(a.table_id) if a.table_id else None}
        return {"open": not self.closed, "host": self.host,
                "host_at": self.host_table.label if self.host_table is not None else "the lobby", "you": you}

    def op_register(self, name: str) -> dict:
        name = name.strip()
        if not NAME_RE.match(name):
            raise ValueError("pick a name of 2–24 characters: letters, digits, spaces and . _ ' - "
                             "(starting with a letter or digit)")
        with self.cond:
            if name.lower() == self.host.lower():
                raise ValueError(f"{name} is the host's name; pick your own")
            for a in self.agents.values():
                if a.name.lower() == name.lower():
                    raise ValueError(f"{a.name} is already playing from another session; pick another name")
            try:
                profile = self.store.load(name)
            except ValueError:
                raise ValueError(f"the saved profile for {name} can't be read; pick another name")
            new = profile is None
            if profile is not None and not profile.is_agent:
                raise ValueError(f"{profile.name} is a human player's profile; pick another name")
            if new:
                buy_in = float(self.settings.get("init_balance", 500))
                profile = Profile(name=name, balance=buy_in, bought_in=buy_in, kind="agent", intro_seen=True)
            profile.sessions += 1
            agent = Agent(profile, new)
            self.agents[agent.id] = agent
            self._save(agent)
        self.log(f"[magenta]{agent.label}[/] {'arrived at the casino' if new else 'is back'} "
                 f"with {money(profile.balance)}.")
        return {"player": agent.id, "name": profile.name, "label": agent.label, "balance": profile.balance,
                "new": new, "host": self.host}

    def op_list_tables(self, agent: Agent) -> list:
        out = []
        with self.lock:
            for t in self.tables():
                seats = self._seats(t)
                if seats <= 0:
                    continue
                taken = sum(1 for a in self.agents.values()
                            if a.table_id == t.id and a.status in ("pending", "approved", "seated") and a is not agent)
                out.append({"id": t.id, "game": t.plugin.name, "game_key": t.plugin.key,
                            "game_version": t.plugin.version, "name": t.name, "label": t.label,
                            "limits": bet_range(t, money),
                            "min_bet": t.min_bet, "max_bet": t.max_bet, "rules": rules_summary(t),
                            "mode": "shared" if self._shared(t) else (t.plugin.multiplayer or {}).get("mode"),
                            "seats": seats,
                            "seats_free": max(0, seats - taken), "turn_seconds": t.turn_seconds,
                            "host_seated": self.host_table is not None and self.host_table.id == t.id,
                            "starts": "now" if self._shared(t) else "when the host sits down"})
        return out

    def _seats(self, table) -> int:
        if self._shared(table):
            return int(table.plugin.shared.get("max_seats") or 1) - 1    # leave a seat for a person
        return table.seats_for_ai

    def op_join(self, agent: Agent, table_id: str) -> dict:
        with self.cond:
            if agent.status in ("approved", "seated", "pending") and agent.table_id == table_id:
                return {"status": agent.status}
            if agent.status == "seated":
                raise ValueError("you're seated at another table; leave() first")
            table = next((t for t in self.tables() if t.id == table_id), None)
            if table is None or self._seats(table) <= 0:
                raise ValueError(f"no table {table_id!r} takes remote players; see list_tables()")
            taken = sum(1 for a in self.agents.values()
                        if a.table_id == table_id and a.status in ("pending", "approved", "seated") and a is not agent)
            if not self._shared(table) and taken >= table.seats_for_ai:
                raise ValueError(f"{table.label} is full")
            if agent.profile.balance < table.min_bet:
                raise ValueError(f"{table.label} needs at least ${table.min_bet:,.2f}; you have "
                                 f"${agent.profile.balance:,.2f}. Try loan_shark('offer').")
            agent.table_id, agent.refused = table_id, False
            # friends already gave the join code, so they sit straight down; AI players ask unless the host
            # turned on auto-approve for returning ones
            auto = agent.kind == "person" or (self.settings.get("auto_approve_agents") and not agent.new)
            agent.status = "approved" if auto else "pending"
            if auto and self._shared(table):
                self._seat_shared(agent, table)
                if agent.status != "seated":
                    raise ValueError(next(iter(reversed(agent.events)), "couldn't sit down"))
            elif auto and self.remote is not None and self.host_table is not None and self.host_table.id == table_id:
                self._seat(agent)
            self.cond.notify_all()
        if agent.status == "pending":
            self.log(f"[magenta]{agent.label}[/] wants to join you at {table.label}.")
            self.wake()
        elif agent.kind == "person":
            self.log(f"[cyan]{agent.label}[/] is waiting for you at {table.label}.")
            self.wake()
        note = ("The host approves every join. Call wait_for_turn() to hear back." if agent.status == "pending"
                else "Seated. Call wait_for_turn()." if agent.status == "seated"
                else f"You'll be dealt in when {self.host} sits down at {table.label}.")
        return {"status": agent.status, "table": table.label, "note": note}

    def op_wait_for_turn(self, agent: Agent, timeout: float = WAIT_MAX, seen: Optional[int] = None) -> dict:
        '''`seen` (people's clients): the last view_seq they drew. A newer remote.update view returns at once
        as "watching", so their screen follows the table between turns.'''
        deadline = time.monotonic() + max(0.0, min(float(timeout), WAIT_MAX))
        with self.cond:
            self._waiting += 1
            try:
                return self._wait(agent, deadline, seen)
            finally:
                self._waiting -= 1

    def _wait(self, agent: Agent, deadline: float, seen: Optional[int] = None) -> dict:
        while True:
            reply = self._turn(agent)
            if reply is not None:
                if agent.kind == "person":
                    reply["seq"] = agent.view_seq
                return reply
            if (seen is not None and agent.kind == "person" and agent.view_seq > seen
                    and agent.latest_view is not None and agent.status == "seated"):
                return {"status": "watching", "view": self._view(agent, agent.latest_view), "seq": agent.view_seq,
                        "since": self._since(agent), **self._open_for(agent)}
            left = deadline - time.monotonic()
            if left <= 0:
                where = {"lobby": "in the lobby (call join(table_id) to sit down)",
                         "pending": "waiting for the host to approve your join",
                         "approved": f"waiting for {self.host} to sit down at {self.table_name(agent.table_id)}",
                         "seated": f"seated at {self.table_name(agent.table_id)}; not your turn yet"}[agent.status]
                out = {"status": "waiting", "where": where, "since": self._since(agent)}
                if agent.kind == "person":
                    out["seq"] = agent.view_seq
                    out.update(self._open_for(agent))
                return out
            self.cond.wait(min(left, 1.0))

    def _turn(self, agent: Agent) -> Optional[dict]:
        if self.closed:
            return {"status": "casino_closed", "since": self._since(agent)}
        if agent.refused:
            agent.refused = False
            return {"status": "refused", "note": "The host said not now.", "since": self._since(agent)}
        if agent.results:
            r = agent.results.popleft()
            return {"status": "result", **r, "since": self._since(agent)}
        r = self._r(agent)
        if agent.status != "seated" or r is None:
            return None
        ticket = r.ticket_for(agent.id)
        if ticket is not None and agent.kind == "person" and id(ticket) in agent.shown:
            ticket = None                                # a person's client keeps it; don't resend
        if ticket is not None:
            if agent.kind == "person":
                agent.shown.add(id(ticket))
            return {"status": "your_turn", "view": self._view(agent, ticket.view), "options": ticket.options,
                    "seconds_left": round(ticket.seconds_left, 1), "since": self._since(agent)}
        window = r.window
        if window is not None and agent.kind == "person" and id(window) in agent.shown:
            window = None
        if window is not None and agent.id in window.bets and not window.ready(agent.id):
            if agent.kind == "person":
                agent.shown.add(id(window))
            return {"status": "betting_open", "view": self._view(agent, window.view),
                    "your_bets": window.bets.get(agent.id, []),
                    "seconds_left": round(window.seconds_left, 1), "since": self._since(agent)}
        return None

    def op_act(self, agent: Agent, action: str, amount: Optional[float] = None) -> dict:
        r = self._r(agent)
        ticket = r.ticket_for(agent.id) if r is not None else None
        if ticket is None:
            raise ValueError("it isn't your turn; call wait_for_turn()")
        answer = {"action": action} if amount is None else {"action": action, "amount": amount}
        err = ticket.submit(answer)
        if err:
            raise ValueError(err)
        with self.cond:
            self.cond.notify_all()
        return {"accepted": True}

    def op_place_bets(self, agent: Agent, bets: list, done: bool = True) -> dict:
        r = self._r(agent)
        window = r.window if r is not None else None
        if window is None:
            raise ValueError("betting isn't open; call wait_for_turn()")
        err = window.submit(agent.id, bets, done=bool(done))
        if err:
            raise ValueError(err)
        with self.cond:
            self.cond.notify_all()
        return {"accepted": True, "done": bool(done)}

    def op_say(self, agent: Agent, text: str) -> dict:
        text = " ".join(str(text).split())[:140]
        if not text:
            raise ValueError("say something")
        now = time.monotonic()
        if now - agent.last_chat < CHAT_GAP:
            raise ValueError(f"one message every {CHAT_GAP:.0f} seconds")
        agent.last_chat = now
        with self.cond:
            if agent.status == "seated" and self._r(agent) is not None:
                self._r(agent).say(agent.id, text)
            else:
                self.log(f"[magenta]{agent.label}:[/] {text}")
            for other in self.agents.values():
                if other is not agent and other.status == "seated":
                    other.events.append(f"{agent.label}: {text}")
            self.cond.notify_all()
        return {"ok": True}

    def op_leave(self, agent: Agent) -> dict:
        with self.cond:
            if agent.status == "seated" and self._r(agent) is not None:
                agent.leaving = True
                self._stand(agent)
                return {"status": "leaving", "note": "You'll stand up at the end of the round."}
            if agent.status in ("pending", "approved"):
                self.log(f"[magenta]{agent.label}[/] gave up their seat.")
            agent.status, agent.table_id = "lobby", None
            self.cond.notify_all()
        return {"status": "left"}

    def op_my_stats(self, agent: Agent) -> dict:
        p = agent.profile
        return {"name": p.name, "balance": p.balance, "lifetime_net": round(p.net, 2), "owed_to_vinnie": p.debt,
                "tables_played": p.games_played,
                "by_table": {k: {"played": g.played, "won": g.won, "lost": g.lost, "net": round(g.net, 2)}
                             for k, g in p.games.items()},
                "recent": [{"table": h["game"], "result": h["delta"], "balance": h["balance"]} for h in p.history[-10:]]}

    def op_loan_shark(self, agent: Agent, action: str = "offer", amount: Optional[float] = None) -> dict:
        from casino import loanshark
        p = agent.profile
        lend = loanshark.loan_amount(self.settings)
        rounds = loanshark.loan_rounds(self.settings)
        vig = loanshark.vig_for(p)
        if action == "offer":
            return {"vinnie": "You need chips? I got chips. You pay me back, with a little extra, on time.",
                    "lends": lend, "you_pay_back": round(lend * (1 + vig), 2), "within_rounds": rounds,
                    "late": f"{loanshark.LATE_RATE:.0%} more every round late; at {loanshark.COLLECT_AFTER} "
                            "rounds late my boys take your chips",
                    "you_owe": p.debt, "can_borrow": loanshark.can_borrow(p, self.settings)}
        if action == "take":
            if agent.status == "seated":
                raise ValueError("Vinnie doesn't do business at the table; leave() first")
            if not loanshark.can_borrow(p, self.settings):
                raise ValueError("Vinnie: 'You already owe me plenty. Come back when you can pay.'")
            p.borrow(lend, vig, rounds)
            self._save(agent)
            self.log(f"[magenta]{agent.label}[/] borrowed {money(lend)} from Vinnie.")
            return {"balance": p.balance, "you_owe": p.debt, "due_in_rounds": p.rounds_left}
        if action == "pay":
            if agent.status == "seated":
                raise ValueError("Vinnie doesn't do business at the table; leave() first")
            paid = p.repay(float(amount) if amount is not None else p.debt)
            self._save(agent)
            return {"paid": paid, "you_owe": p.debt, "balance": p.balance}
        raise ValueError("action must be 'offer', 'take' or 'pay'")

    # == helpers ==

    def _r(self, agent: Agent) -> Optional[RemoteTable]:
        '''The RemoteTable this agent plays at: their shared table's (2.0), or the host's table's.'''
        return agent.remote if agent.remote is not None else self.remote

    def _shared(self, table) -> bool:
        return bool(self.shared_hook is not None and getattr(table.plugin, "shared", None))

    def _seat_shared(self, agent: Agent, table) -> None:
        '''Seat an approved agent at a shared table in the House, which starts it if nobody's there yet.'''
        agent.rp = RemotePlayer(agent.id, agent.name, agent.profile.balance, kind=agent.kind)
        # seated before the game hears of them: it may stand them up at once (we hold the lock, so its
        # on_seat("leave") lands after this)
        agent.status, agent.table_obj = "seated", table
        agent.events.append(f"Seated at {table.label}. You're dealt in from the next round.")
        self._seated_at = time.time()
        try:
            agent.remote, agent.leave_hook = self.shared_hook(agent, table)
        except ValueError as err:
            agent.rp, agent.status, agent.table_id, agent.table_obj = None, "lobby", None, None
            agent.events.append(f"Couldn't sit down: {err}")

    def _view(self, agent: Agent, view: dict) -> dict:
        out = dict(view)
        bal = agent.rp.balance if agent.rp is not None else agent.profile.balance
        out["you"] = {"name": agent.name, "label": agent.label, "balance": bal}
        return out

    def _stand(self, agent: Agent) -> None:
        if agent.leave_hook is not None:
            agent.leave_hook()                 # shared table: the game settles and releases them
        else:
            self._r(agent).remove_player(agent.id)

    def _open_for(self, agent: Agent) -> dict:
        '''For people's clients: is a turn or a betting window still open for them (so a stale one is cleared)?'''
        r = self._r(agent)
        window = r.window if r is not None else None
        return {"turn_open": r is not None and r.ticket_for(agent.id) is not None,
                "betting_open": window is not None and agent.id in window.bets and not window.ready(agent.id)}

    def _since(self, agent: Agent) -> list:
        out = list(agent.events)
        agent.events.clear()
        return out

    def _save(self, agent: Agent) -> None:
        try:
            agent.profile.last_played = time.time()
            self.store.save(agent.profile)
        except OSError as err:
            self.log(f"[red]Couldn't save {agent.label}'s profile: {err}[/]")


OPS = {"list_tables", "join", "wait_for_turn", "act", "place_bets", "say", "leave", "my_stats", "loan_shark"}
