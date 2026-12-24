'''
The guest client: a friend plays at the host's table from their own terminal.

    python main.py --join                      # the casino on this computer (another terminal)
    python main.py --join 192.168.1.20         # a casino on the home network
    python main.py --join 192.168.1.20 K7P-Q2M # ...with the join code from the host's lobby

It talks to the host casino's guest listener (casino/table_server.py, start_guests): sign in with the
join code, a name and (if the profile has one) a PIN; pick a table (the join code is the invitation, so no
approval); then play.
The table is drawn by the game's own render_view (GAME_SPEC §3.9) when this computer has the same
version of the game as the host, otherwise by a generic view. Nothing here runs game logic.

Author: Ian Jackson
'''

from __future__ import annotations

import importlib.util
import json
import queue
import socket
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Optional

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from casino import __version__
from casino.table_server import GUEST_PORT
from casino.tui import _KeyReader, money

ROOT = Path(__file__).resolve().parent.parent
CLIENT_ROWS = 7              # title 1 + options 3 + log 3: the table gets the rest (GAME_SPEC §3.9)
GOLD, FRIEND, AI = "gold1", "cyan", "magenta"


#== Connection ==#

class Link:
    '''One line-JSON connection to the host. Requests on one Link are one at a time.'''

    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self.player: Optional[str] = None
        self._lock = threading.Lock()
        self._n = 0
        self._connect()

    def _connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=10)
        self.sock.settimeout(45)
        self.file = self.sock.makefile("rwb")

    def call(self, op: str, **args) -> Any:
        with self._lock:
            self._n += 1
            req = {"id": self._n, "op": op, "args": args}
            if self.player:
                req["player"] = self.player
            for attempt in (1, 2):
                try:
                    self.file.write((json.dumps(req) + "\n").encode())
                    self.file.flush()
                    line = self.file.readline()
                    if not line:
                        raise ConnectionError("the casino closed the connection")
                    break
                except (OSError, ConnectionError):
                    if attempt == 2:
                        raise ConnectionError(f"lost the connection to {self.host}")
                    time.sleep(1.0)
                    self._connect()          # reconnect once; the player id keeps the seat
            reply = json.loads(line)
            if not reply.get("ok"):
                raise ValueError(reply.get("error", "the casino said no"))
            return reply.get("result")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


#== Local games (for render_view) ==#

class Games:
    '''This computer's copy of each game, only to draw views. Imported lazily, once.'''

    def __init__(self):
        self._mods: Dict[str, Any] = {}
        self.settings = {}
        try:
            self.settings = json.loads((ROOT / "game_settings.json").read_text())
        except (OSError, ValueError):
            pass

    def module(self, key: str):
        if key in self._mods:
            return self._mods[key]
        mod = None
        path = ROOT / "plugins" / key / "plugin.py"
        if path.exists():
            try:
                sys.path.insert(0, str(path.parent))
                spec = importlib.util.spec_from_file_location(f"plugins.{key}.plugin", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception:                  # noqa: BLE001 - a broken local copy falls back to generic
                mod = None
        self._mods[key] = mod
        return mod

    def version(self, key: str) -> Optional[str]:
        mod = self.module(key)
        return getattr(mod, "PLUGIN_META", {}).get("version") if mod else None

    def options(self, key: str) -> dict:
        '''This guest's own option values for a game (its Settings page), defaults filled in (§3.9).'''
        mod = self.module(key)
        schema = getattr(mod, "PLUGIN_META", {}).get("options") or {} if mod else {}
        saved = (self.settings.get("game_options") or {}).get(key) or {}
        return {name: saved.get(name, spec.get("default")) for name, spec in schema.items()}


#== Generic table view ==#

SKIP = {"you", "examples", "unchanged", "card", "card_help", "phase"}


def _short(v) -> str:
    if isinstance(v, float):
        return money(v) if abs(v) >= 1 or v == 0 else f"{v:g}"
    if isinstance(v, list) and all(not isinstance(x, (dict, list)) for x in v):
        return " ".join(str(x) for x in v) or "—"
    if isinstance(v, dict):
        return ", ".join(f"{k} {_short(x)}" for k, x in list(v.items())[:6])
    return str(v)


def generic_view(view: dict, width: int, height: int):
    '''A readable table from any view: its fields, and lists of seats or players as rows.'''
    parts: List[Any] = []
    phase = view.get("phase", "?")
    parts.append(Text.assemble(("Phase ", "grey62"), (str(phase), f"bold {GOLD}")))
    rows = Table.grid(padding=(0, 2))
    rows.add_column(style="bold cyan", no_wrap=True)
    rows.add_column(overflow="fold")
    tables = []
    for key, value in view.items():
        if key in SKIP:
            continue
        if isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
            tables.append((key, value))
        else:
            rows.add_row(key.replace("_", " "), Text(_short(value)))
    parts.append(rows)
    for key, items in tables:
        cols = []
        for it in items:
            for k in it:
                if k not in cols and len(cols) < 7:
                    cols.append(k)
        t = Table(title=key.replace("_", " "), title_justify="left", title_style="bold cyan",
                  box=box.SIMPLE_HEAD, padding=(0, 1), expand=False)
        for c in cols:
            t.add_column(c.replace("_", " "), overflow="ellipsis", no_wrap=True, max_width=24)
        you = (view.get("you") or {}).get("label")
        for it in items[:10]:
            style = f"bold {FRIEND}" if you and you in (str(it.get("label")), str(it.get("name"))) else None
            t.add_row(*[_short(it.get(c, "")) for c in cols], style=style)
        parts.append(t)
    return Panel(Group(*parts), title="[grey62]generic view[/]", border_style="grey35", height=height)


PICK_FIELDS = ("numbers", "which", "number", "point", "on_number")


def bet_field(bet: dict):
    '''The part of an example bet a guest picks besides the amount (numbers, which dozen…), if any.'''
    return next((k for k in PICK_FIELDS if k in bet), None)


def parse_pick(x: str):
    '''"17" → 17, but "00" stays "00" (American double zero) and words stay words.'''
    return int(x) if x.isdigit() and not (len(x) > 1 and x.startswith("0")) else x


def bet_name(bet: dict) -> str:
    '''A short name for a bet from a betting window's examples, whatever keys the game uses.'''
    kind = next((str(bet[k]) for k in ("on", "kind", "type", "bet", "name") if k in bet), "bet")
    extra = bet.get("numbers") or bet.get("which") or bet.get("number")
    if isinstance(extra, list):
        extra = "-".join(str(x) for x in extra)
    return f"{kind} {extra}" if extra not in (None, "") else kind


#== The client ==#

class Client:
    def __init__(self, host: str, port: int, console: Console):
        self.console = console
        self.host, self.port = host, port
        self.cmd = Link(host, port)
        self.wait_link: Optional[Link] = None
        self.games = Games()
        self.events: queue.Queue = queue.Queue()
        self.log: deque = deque(maxlen=60)
        self.me: dict = {}
        self.hello: dict = {}
        self.tables: List[dict] = []
        self.table: Optional[dict] = None         # the table we joined
        self.status = "lobby"                     # lobby · pending · approved · seated
        self.view: Optional[dict] = None
        self.options: List[dict] = []
        self.deadline = 0.0
        self.betting = False
        self.my_bets: List[dict] = []
        self.bet_page = 0                         # which 9 of the betting window's examples the keys pick
        self.window_examples: List[dict] = []     # kept apart: live updates during the window may not carry them
        self.seq = 0
        self.mode = "normal"                      # normal · chat · amount · bet · confirm_leave
        self.typed = ""
        self.pending_option: Optional[dict] = None
        self.bet_template: Optional[dict] = None
        self.cursor = 0
        self.running = True
        self.notice = ""
        self.renderer_note = ""

    # -- sign in (plain prompts, before the full screen) --

    def sign_in(self, code: Optional[str]) -> None:
        c = self.console
        self.hello = self.cmd.call("hello")
        c.print(f"[bold {GOLD}]Terminal Casino[/] at [bold]{self.host}[/] · host [bold]{self.hello['host']}[/]"
                f" · casino {self.hello['version']}")
        if self.hello["version"] != __version__:
            c.print(f"[yellow]Your casino is {__version__} and the host's is {self.hello['version']}: "
                    "games will be drawn with the generic view.[/]")
        while True:
            if not code:
                code = c.input("[bold]Join code[/] [grey62](in the host's lobby, like K7P-Q2M)[/]: ").strip()
            name = c.input("[bold]Your name[/] [grey62](your profile on the host's casino)[/]: ").strip()
            pin = None
            try:
                self.me = self.cmd.call("sign_in", code=code, name=name)
            except ValueError as err:
                msg = str(err)
                if "has a PIN" in msg:
                    pin = c.input("[bold]PIN[/]: ", password=True).strip()
                    try:
                        self.me = self.cmd.call("sign_in", code=code, name=name, pin=pin)
                    except ValueError as err2:
                        c.print(f"[red]{err2}[/]")
                        continue
                else:
                    c.print(f"[red]{msg}[/]")
                    if "join code" in msg:
                        code = None
                    if "wait" in msg:
                        raise SystemExit(1)
                    continue
            break
        self.cmd.player = self.me["player"]
        word = "Welcome" if self.me["new"] else ("Welcome back" if not self.me.get("resumed") else "Reconnected")
        c.print(f"[green]{word}, {self.me['name']}[/]: {money(self.me['balance'])}.")
        if self.me["new"]:
            pin = c.input("Set a 4-digit PIN so nobody else can use your name? [grey62](Enter to skip)[/]: ",
                          password=True).strip()
            if pin:
                try:
                    self.cmd.call("set_pin", pin=pin)
                    c.print("[green]PIN set.[/]")
                except ValueError as err:
                    c.print(f"[yellow]{err}; no PIN set.[/]")
        if self.me.get("status") in ("pending", "approved", "seated"):
            self.status = self.me["status"]

    # -- the waiting thread: long-polls wait_for_turn on its own connection --

    def _waiter(self) -> None:
        self.wait_link = Link(self.host, self.port)
        self.wait_link.player = self.me["player"]
        while self.running:
            try:
                r = self.wait_link.call("wait_for_turn", timeout=20, seen=self.seq)
            except ValueError as err:
                self.events.put(("error", str(err)))
                time.sleep(1)
                continue
            except (ConnectionError, OSError) as err:
                self.events.put(("lost", str(err)))
                time.sleep(2)
                try:
                    self.wait_link = Link(self.host, self.port)
                    self.wait_link.player = self.me["player"]
                except OSError:
                    pass
                continue
            self.events.put(("wait", r))
            if r.get("status") == "casino_closed":
                return

    def _keys(self, reader: _KeyReader) -> None:
        while self.running:
            try:
                k = reader.read()
            except (KeyboardInterrupt, EOFError):
                k = "ctrl-c"
            self.events.put(("key", k))

    # -- state from the host --

    def on_wait(self, r: dict) -> None:
        for line in r.get("since") or []:
            self.add_log(line)
        if "seq" in r:
            self.seq = max(self.seq, int(r["seq"]))
        st = r.get("status")
        if st == "your_turn":
            self.view, self.options = r["view"], r["options"]
            self.deadline = time.monotonic() + float(r.get("seconds_left", 60))
            self.betting, self.status = False, "seated"
            self.cursor = 0
            self.bell()
        elif st == "betting_open":
            self.view, self.options = r["view"], []
            self.deadline = time.monotonic() + float(r.get("seconds_left", 30))
            if not self.betting:
                self.my_bets = list(r.get("your_bets") or [])
                self.bet_page = 0
                self.bell()
            self.window_examples = list(r["view"].get("examples") or [])
            self.betting, self.status = True, "seated"
        elif st == "watching":
            self.view = r["view"]
            self.status = "seated"
        if st in ("watching", "waiting"):
            if r.get("turn_open") is False and self.options:
                self.options, self.mode = [], ("normal" if self.mode == "amount" else self.mode)
            if r.get("betting_open") is False and self.betting:
                self.betting, self.mode = False, ("normal" if self.mode == "bet" else self.mode)
        elif st == "result":
            net = float(r.get("net", 0))
            colour = "green" if net > 0 else "red" if net < 0 else "grey70"
            self.add_log(f"[{colour}]{r.get('note') or 'Round over'}[/]  ({'+' if net >= 0 else ''}{money(net)})")
            self.me["balance"] = r.get("balance", self.me.get("balance"))
            self.options, self.betting = [], False
        elif st == "refused":
            self.add_log(f"[yellow]{self.hello.get('host')} said not now.[/]")
            self.status, self.table = "lobby", None
            self.refresh_tables()
        elif st == "waiting":
            where = r.get("where", "")
            if "approve" in where:
                self.status = "pending"
            elif where.startswith("waiting for"):
                self.status = "approved"
            elif where.startswith("seated"):
                self.status = "seated"
            elif where.startswith("in the lobby"):
                if self.status == "seated":
                    self.view, self.options, self.betting = None, [], False
                self.status = "lobby" if self.table is None or self.status != "pending" else self.status
            if self.options and time.monotonic() > self.deadline:
                self.options = []
        elif st == "casino_closed":
            self.add_log(f"[red]{self.hello.get('host')} closed the casino.[/]")
            self.running = False

    def add_log(self, line: str) -> None:
        if "[" not in line or "]" not in line:
            line = line.replace("[", "\\[")
        self.log.append(line)

    def bell(self) -> None:
        try:
            sys.__stdout__.write("\a")
            sys.__stdout__.flush()
        except (OSError, ValueError):
            pass

    def refresh_tables(self) -> None:
        try:
            self.tables = self.cmd.call("list_tables")
        except (ValueError, ConnectionError) as err:
            self.notice = str(err)

    # -- keys --

    def on_key(self, k: str) -> None:
        self.notice = ""
        if k == "ctrl-c":
            self.mode = "confirm_quit"
            return
        if self.mode in ("chat", "amount", "bet"):
            return self.typing(k)
        if self.mode == "confirm_quit":
            if k in ("y", "Y"):
                self.quit()
            self.mode = "normal"
            return
        if self.mode == "confirm_leave":
            if k in ("y", "Y"):
                self.do(lambda: self.cmd.call("leave"), "You'll stand up after this round.")
            self.mode = "normal"
            return
        if k in ("t", "T"):
            self.mode, self.typed = "chat", ""
            return
        if self.status == "lobby":
            return self.lobby_key(k)
        if k in ("q", "Q", "esc"):
            if self.status == "seated":
                self.mode = "confirm_leave"
            else:
                self.do(lambda: self.cmd.call("leave"), "You gave up your seat.")
                self.status, self.table = "lobby", None
                self.refresh_tables()
            return
        if self.options:
            return self.option_key(k)
        if self.betting:
            return self.bet_key(k)

    def lobby_key(self, k: str) -> None:
        if k in ("q", "Q", "esc"):
            self.mode = "confirm_quit"
            return
        if k in ("r", "R"):
            self.refresh_tables()
            return
        if k in ("up", "k"):
            self.cursor = max(0, self.cursor - 1)
        elif k in ("down", "j"):
            self.cursor = min(len(self.tables) - 1, self.cursor + 1)
        elif k.isdigit() and 1 <= int(k) <= len(self.tables):
            self.cursor = int(k) - 1
            self.join(self.tables[self.cursor])
        elif k in ("enter", " ") and self.tables:
            self.join(self.tables[self.cursor])

    def join(self, t: dict) -> None:
        try:
            r = self.cmd.call("join", table_id=t["id"])
        except (ValueError, ConnectionError) as err:
            self.notice = str(err)
            return
        self.table, self.status = t, r.get("status", "pending")
        self.view, self.options = None, []
        mine = self.games.version(t.get("game_key", ""))
        mod = self.games.module(t.get("game_key", ""))
        if mod is not None and getattr(mod, "render_view", None) and mine == t.get("game_version"):
            self.renderer_note = ""
        elif mod is not None and getattr(mod, "render_view", None):
            self.renderer_note = f"generic view: you have {t['game']} {mine}, the host has {t.get('game_version')}"
        else:
            self.renderer_note = "generic view"
        self.add_log(f"Joined [bold]{t['label']}[/]. You're dealt in when {self.hello.get('host')} sits down there.")

    def option_key(self, k: str) -> None:
        n = len(self.options)
        pick = None
        if k.isdigit() and 1 <= int(k) <= min(n, 9):
            pick = self.options[int(k) - 1]
        elif k in ("left", "h", "up"):
            self.cursor = (self.cursor - 1) % n
        elif k in ("right", "l", "down", "tab"):
            self.cursor = (self.cursor + 1) % n
        elif k == "enter":
            pick = self.options[self.cursor]
        if pick is None:
            return
        if "min" in pick or "max" in pick:
            self.pending_option, self.mode = pick, "amount"
            lo = pick.get("min")
            self.typed = f"{lo:g}" if isinstance(lo, (int, float)) else ""
            return
        self.act(pick["action"])

    def act(self, action: str, amount: Optional[float] = None) -> None:
        args = {"action": action} if amount is None else {"action": action, "amount": amount}
        try:
            self.cmd.call("act", **args)
            self.options = []
        except (ValueError, ConnectionError) as err:
            self.notice = str(err)

    # betting windows: build bets from the view's examples
    def examples(self) -> List[dict]:
        return list(self.window_examples)

    def bet_key(self, k: str) -> None:
        ex = self.examples()
        page = ex[self.bet_page * 9:self.bet_page * 9 + 9]
        if k.isdigit() and 1 <= int(k) <= len(page):
            self.bet_template = page[int(k) - 1]
            self.mode = "bet"
            amt = self.bet_template.get("amount", (self.table or {}).get("min_bet", 1))
            field = bet_field(self.bet_template)
            pick = self.bet_template.get(field) if field else None
            if isinstance(pick, list):
                pick = " ".join(str(x) for x in pick)
            self.typed = (f"{pick} / " if field else "") + f"{amt:g}"
        elif k in ("left", "right", "tab") and len(ex) > 9:
            pages = (len(ex) + 8) // 9
            self.bet_page = (self.bet_page + (-1 if k == "left" else 1)) % pages
        elif k == "backspace" and self.my_bets:
            self.my_bets.pop()
            self.send_bets(done=False)
        elif k in (" ", "enter"):
            self.send_bets(done=True)

    def send_bets(self, done: bool) -> None:
        try:
            self.cmd.call("place_bets", bets=self.my_bets, done=done)
            if done:
                self.add_log(f"Bets in: {len(self.my_bets)} bet(s), "
                             f"{money(sum(float(b.get('amount', 0)) for b in self.my_bets))}.")
                self.betting = False
        except (ValueError, ConnectionError) as err:
            self.notice = str(err)
            if self.my_bets and not done:
                self.my_bets.pop()

    def typing(self, k: str) -> None:
        if k == "esc":
            self.mode, self.typed = "normal", ""
            return
        if k == "backspace":
            self.typed = self.typed[:-1]
            return
        if k != "enter":
            if len(k) == 1 and k.isprintable() and len(self.typed) < 140:
                self.typed += k
            return
        text, mode = self.typed.strip(), self.mode
        self.mode, self.typed = "normal", ""
        if mode == "chat" and text:
            self.do(lambda: self.cmd.call("say", text=text))
            self.add_log(f"[bold {FRIEND}]{self.me['name']}:[/] {text}")
        elif mode == "amount" and self.pending_option:
            try:
                self.act(self.pending_option["action"], float(text.replace("$", "").replace(",", "")))
            except ValueError:
                self.notice = "type an amount"
        elif mode == "bet" and self.bet_template:
            bet = dict(self.bet_template)
            field = bet_field(bet)
            try:
                if "/" in text and field:
                    picks, _, amt = text.partition("/")
                    values = [parse_pick(x) for x in picks.replace(",", " ").split()]
                    bet[field] = values if isinstance(bet[field], list) else (values[0] if values else bet[field])
                else:
                    amt = text.split("/")[-1]
                bet["amount"] = float(amt.replace("$", "").replace(",", ""))
            except ValueError:
                self.notice = "numbers / amount, like: 17 / 5"
                return
            self.my_bets.append(bet)
            self.send_bets(done=False)

    def do(self, fn, ok: str = "") -> None:
        try:
            fn()
            if ok:
                self.add_log(ok)
        except (ValueError, ConnectionError) as err:
            self.notice = str(err)

    def quit(self) -> None:
        try:
            r = self.cmd.call("bye")
            self.add_log(f"Cashed out with {money(r.get('balance', 0))}.")
        except (ValueError, ConnectionError):
            pass
        self.running = False

    # -- drawing --

    def screen(self):
        w, h = self.console.size
        title = Text.assemble(("Terminal Casino", f"bold {GOLD}"), ("  ·  ", "grey42"),
                              (self.me.get("name", ""), f"bold {FRIEND}"), ("  ", ""),
                              (money(self.me.get("balance", 0)), "green"), ("  ·  ", "grey42"),
                              (f"host {self.hello.get('host', '')}", "grey70"))
        if self.table:
            title.append("  ·  ", "grey42")
            title.append(self.table["label"], "bold")
        title.no_wrap, title.overflow = True, "ellipsis"
        body_h = max(5, h - CLIENT_ROWS)
        body = self.body(w, body_h)
        return Group(title, body, self.bar(w), self.log_panel())

    def body(self, w: int, h: int):
        if self.status == "lobby":
            return self.lobby_panel(h)
        if self.status in ("pending", "approved") or self.view is None:
            text = {"pending": f"Waiting for {self.hello.get('host')} to let you sit down…",
                    "approved": f"You're in. You're dealt in when {self.hello.get('host')} sits down at the table.",
                    "seated": "Seated. You're dealt in from the next round…"}.get(self.status, "")
            return Panel(Text(text, "grey70", justify="center"), height=h, border_style="grey35")
        view = dict(self.view)
        key = (self.table or {}).get("game_key", "")
        you = dict(view.get("you") or {})
        opts = self.games.options(key)
        if opts:
            you["options"] = opts
        view["you"] = you
        mod = self.games.module(key)
        render = getattr(mod, "render_view", None) if mod else None
        if render is not None and not self.renderer_note:
            try:
                return render(view, w, h)
            except Exception as err:            # noqa: BLE001 - fall back, and say why
                self.renderer_note = f"generic view: the game's drawing failed ({type(err).__name__})"
        return generic_view(view, w, h)

    def lobby_panel(self, h: int):
        if not self.tables:
            self.refresh_tables()
        t = Table(box=box.SIMPLE_HEAD, expand=True, padding=(0, 1))
        for col in ("", "Table", "Game", "Limits", "Seats", "Host"):
            t.add_column(col, no_wrap=True, overflow="ellipsis")
        for i, row in enumerate(self.tables):
            mark = "▶" if i == self.cursor else f"{i + 1}" if i < 9 else ""
            style = f"bold {GOLD}" if i == self.cursor else None
            t.add_row(mark, row["label"], row["game"], row["limits"], f"{row['seats_free']}/{row['seats']}",
                      "seated here" if row.get("host_seated") else "", style=style)
        if not self.tables:
            t.add_row("", Text("No table takes remote players right now. R refreshes.", "grey62"), "", "", "", "")
        return Panel(t, title=f"[bold {GOLD}]Tables[/]", border_style="grey42", height=h)

    def bar(self, w: int) -> Panel:
        body = Text()
        title, style = None, "grey35"
        left = max(0, int(self.deadline - time.monotonic()))
        if self.mode == "chat":
            body = Text.assemble(("Say: ", f"bold {FRIEND}"), self.typed, ("▏", "blink"))
        elif self.mode == "amount":
            o = self.pending_option or {}
            body = Text.assemble((f"{o.get('label', 'Amount')}: $", "bold"), self.typed, ("▏", "blink"),
                                 (f"   {money(o.get('min', 0))}–{money(o.get('max', 0))} · ↵ ok · Esc back", "grey62"))
        elif self.mode == "bet":
            body = Text.assemble(("Bet: ", "bold"), self.typed, ("▏", "blink"),
                                 ("   numbers / amount · ↵ add · Esc back", "grey62"))
        elif self.mode == "confirm_leave":
            body = Text("Leave the table after this round?  Y yes · N no", "bold")
        elif self.mode == "confirm_quit":
            body = Text("Cash out and close?  Y yes · N no", "bold")
        elif self.status == "lobby":
            body = Text("↑↓ choose · ↵ or 1–9 join · R refresh · T talk · Q cash out", "grey70")
        elif self.options:
            title, style = f"Your move · {left // 60}:{left % 60:02d}", GOLD
            for i, o in enumerate(self.options[:9]):
                cap = f"bold black on {GOLD}" if i == self.cursor else "bold black on grey70"
                body.append(f" {i + 1} ", cap)
                body.append(f" {o.get('label', o.get('action'))}  ")
            if len(self.options) > 9:
                body.append(f"(+{len(self.options) - 9}: ←→ ↵)", "grey62")
        elif self.betting:
            title, style = f"Place your bets · {left}s", GOLD
            ex = self.examples()
            for i, e in enumerate(ex[self.bet_page * 9:self.bet_page * 9 + 9]):
                body.append(f" {i + 1} ", f"bold black on {GOLD}")
                body.append(f" {bet_name(e)}  ")
            if len(ex) > 9:
                body.append(f"←→ more ({self.bet_page + 1}/{(len(ex) + 8) // 9}) ", "grey62")
            total = sum(float(b.get("amount", 0)) for b in self.my_bets)
            body.append(f"· {len(self.my_bets)} bet(s) {money(total)} · ⌫ undo · Space done", "grey70")
        else:
            body = Text("Watching · T talk · Q leave after this round", "grey62")
        if self.notice:
            body = Text(self.notice, "bold red")
        elif self.renderer_note and self.status == "seated" and not self.options and not self.betting:
            body.append(f"   ({self.renderer_note})", "grey42")
        body.no_wrap, body.overflow = True, "ellipsis"
        return Panel(body, title=title, title_align="left", border_style=style, height=3)

    def log_panel(self) -> Panel:
        lines = list(self.log)[-1:] or ["[grey50]Welcome. T talks to the table.[/]"]
        try:
            text = Text.from_markup(lines[-1])
        except Exception:                       # noqa: BLE001 - odd markup in someone's chat
            text = Text(lines[-1])
        text.no_wrap, text.overflow = True, "ellipsis"
        return Panel(text, border_style="grey35", height=3)

    # -- main loop --

    def run(self) -> None:
        threading.Thread(target=self._waiter, daemon=True).start()
        self.refresh_tables()
        with _KeyReader() as reader, Live(self.screen(), console=self.console, screen=True,
                                          auto_refresh=False, transient=True) as live:
            threading.Thread(target=self._keys, args=(reader,), daemon=True).start()
            last = 0.0
            while self.running:
                try:
                    kind, data = self.events.get(timeout=0.25)
                except queue.Empty:
                    kind, data = "tick", None
                if kind == "key":
                    self.on_key(data)
                elif kind == "wait":
                    self.on_wait(data)
                elif kind == "lost":
                    self.notice = "Connection lost; reconnecting…"
                elif kind == "error":
                    self.notice = data
                now = time.monotonic()
                if (kind != "tick" and now - last > 0.1) or now - last > 0.5:
                    live.update(self.screen(), refresh=True)
                    last = now
        for line in list(self.log)[-5:]:
            self.console.print(line)


def parse_target(args: List[str]):
    '''--join [host[:port]] [CODE] → (host, port, code)'''
    host, port, code = "127.0.0.1", GUEST_PORT, None
    rest = [a for a in args if a]
    if rest and ("." in rest[0] or ":" in rest[0] or rest[0] == "localhost"):
        target = rest.pop(0)
        if ":" in target:
            host, _, p = target.rpartition(":")
            port = int(p)
        else:
            host = target
    if rest:
        code = rest.pop(0)
    return host, port, code


def main(args: List[str]) -> int:
    import faulthandler, signal as _sig, os as _os
    if _os.environ.get("CASINO_GUEST_DEBUG"):
        faulthandler.register(_sig.SIGUSR1, file=open(_os.environ["CASINO_GUEST_DEBUG"], "w"), all_threads=True)
    console = Console()
    host, port, code = parse_target(args)
    try:
        client = Client(host, port, console)
    except OSError as err:
        console.print(f"[red]Can't reach a casino at {host}:{port}[/] ({err}).\n"
                      "Check the address in the host's lobby (Players panel), and that the host turned on "
                      "'Friends on network' in Settings.")
        return 1
    try:
        client.sign_in(code)
        client.run()
    except (KeyboardInterrupt, EOFError):
        try:
            client.cmd.call("bye")
        except (ValueError, ConnectionError, OSError):
            pass
        console.print("\nBye.")
    except ConnectionError as err:
        console.print(f"[red]{err}[/]")
        return 1
    return 0
