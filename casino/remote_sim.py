'''
Play a multiplayer game against simulated remote players, to test GAME_SPEC §3.6 without Claude.

    python -m casino.remote_sim ai_blackjack                      # 2 players, default table
    python -m casino.remote_sim roulette --table American --players 5 --clock 8
    python -m casino.remote_sim ~/code/my_game --key my_game      # a game folder before it's installed

You play your own seat as usual. The simulated players make random legal moves after random delays,
sometimes let the clock run out, chat, and stand up and sit back down between rounds. When you
leave the table you get a report; the exit code is 1 if the game broke the spec.

The review harness runs the same thing: `python scripts/game_review.py <game> --remote 2 --keys ...`.

Author: Ian Jackson
'''

from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import random
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from casino.remote import RemotePlayer, RemoteTable, check_answer

ROOT = Path(__file__).resolve().parent.parent
last_sim: Optional["SimBackend"] = None      # the most recent run, for main() and the harness
NAMES = ["Ada", "Turing", "Hopper", "Lovelace", "Knuth", "Shannon", "Ritchie"]
CHAT = ["Feeling lucky.", "Come on…", "Nice hand.", "Ouch.", "Again!", "The house always wins, huh?",
        "I'll take it.", "Bold move.", "Hmm."]
SUSPECT_KEYS = {"deck", "shoe", "shoe_cards", "remaining_cards", "next_card", "next_cards", "seed",
                "dealer_hole", "dealer_hole_card", "rng", "outcome", "result_next"}
SUSPECT_ALLOWED = {"shoe"}          # a shoe *summary* (size, cards left) is fine; contents are not


class SimBackend:
    '''Plays every simulated seat. Also the spec checker: it records anything the game gets wrong.'''

    def __init__(self, table: RemoteTable, players: int, seed: Optional[int] = None,
                 timeout_rate: float = 0.08, churn: bool = True, people: int = 0,
                 trophies: Optional[list] = None, views_path: Optional[str] = None):
        self.table = table
        self.rng = random.Random(seed)
        self.timeout_rate, self.churn = timeout_rate, churn
        # the first `people` seats are friends at the --join client (kind "person"), the rest AI players
        self.roster = [RemotePlayer(f"sim{i + 1}", NAMES[i % len(NAMES)], 500.0,
                                    kind="person" if i < people else "ai") for i in range(players)]
        self.trophy_ids = None if trophies is None else {t.get("id") for t in trophies if isinstance(t, dict)}
        self.awards: Dict[str, List[str]] = {}
        self._views = open(views_path, "w") if views_path else None
        self._views_lock = threading.Lock()
        self.away: List[RemotePlayer] = []
        self.due: Dict[str, float] = {}           # player id -> when to answer the open ticket / window
        self.skip: set = set()                    # tickets or windows this player will let time out
        self.stats = {"boundaries": 0, "asks": 0, "answers": 0, "timeouts": 0, "windows": 0, "bets": 0,
                      "settles": 0, "events": 0, "chat": 0, "joins": 0, "leaves": 0, "updates": 0, "awards": 0}
        self.settled: Dict[str, float] = {p.id: 0.0 for p in self.roster}
        self.problems: List[str] = []
        self.warnings: List[str] = []
        self._seen_problem: set = set()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._window = None
        for p in self.roster:
            table.add_player(p)

    # -- lifecycle --

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        if self._views:
            self._views.close()
            self._views = None

    def _save_view(self, kind: str, player, view: dict, options=None) -> None:
        '''One JSON line per view, for scripts/guest_view.py and the render_view check (§3.9).'''
        if not self._views:
            return
        if player is not None:      # as the casino sends it: with "you" (GAME_SPEC §3.6)
            view = {**view, "you": {"name": player.name, "label": player.label, "balance": player.balance}}
        rec = {"kind": kind, "player": player.label if player else None,
               "player_kind": player.kind if player else None, "view": view}
        if options is not None:
            rec["options"] = options
        with self._views_lock:
            if self._views:
                self._views.write(json.dumps(rec) + "\n")
                self._views.flush()

    # -- hooks from RemoteTable --

    def on_boundary(self) -> None:
        self.stats["boundaries"] += 1
        if not self.churn or self.stats["boundaries"] < 3:
            return
        for p in self.table.players:
            if self.rng.random() < 0.08:
                self.table.remove_player(p.id)
                self.away.append(p)
        for p in list(self.away):
            if self.rng.random() < 0.3:
                self.away.remove(p)
                self.table.add_player(p)

    def on_seat(self, kind: str, player) -> None:
        if kind in ("join", "leave"):
            self.stats["joins" if kind == "join" else "leaves"] += 1

    def on_ask(self, player, ticket) -> None:
        self.stats["asks"] += 1
        self._check_view(ticket.view, "ask")
        for o in ticket.options:
            if not isinstance(o, dict) or "action" not in o or "label" not in o:
                self._problem(f"option {o!r} needs 'action' and 'label'")
        if check_answer(ticket.default, ticket.options):
            self._problem(f"default {ticket.default!r} isn't one of the options")
        self._save_view("ask", player, ticket.view, ticket.options)
        self._schedule(player.id, id(ticket), ticket.deadline)

    def on_window(self, window) -> None:
        self.stats["windows"] += 1
        self._window = window
        self._check_view(window.view, "betting window")
        seated = self.table.players
        for ex in window.view.get("examples") or []:
            # an example may depend on the player (odds need a line bet), so it only has to suit someone
            errors = [window._validate(p.id, [ex]) for p in seated
                      if _available(window.view, p) >= float(ex.get("amount", 0) or 0)]
            if errors and all(errors):
                self._problem(f"the game's validate refused its own example {ex!r} for every player: {errors[0]}")
        self._save_view("window", None, window.view)
        for p in seated:
            self._schedule(p.id, id(window), window.deadline)

    def on_settle(self, player, net: float, note: str) -> None:
        self.stats["settles"] += 1
        self.settled[player.id] = round(self.settled.get(player.id, 0.0) + net, 2)

    def on_event(self, text: str) -> None:
        self.stats["events"] += 1

    def on_update(self, player, view: dict) -> None:
        self.stats["updates"] += 1
        self._check_view(view, "update")
        if player not in self.table.players:
            self._problem(f"update sent to {player.label}, who isn't seated")
        self._save_view("update", player, view)

    def on_award(self, player, ids: list) -> None:
        self.stats["awards"] += len(ids)
        self.awards.setdefault(player.label, []).extend(ids)
        if self.trophy_ids is not None:
            for tid in ids:
                if tid not in self.trophy_ids:
                    self._problem(f"remote.award gave {tid!r}, which isn't in PLUGIN_META['trophies'] (§3.8)")

    def on_timeout(self, player) -> None:
        self.stats["timeouts"] += 1

    # -- the players --

    def _schedule(self, player_id: str, key: int, deadline: float) -> None:
        if self.rng.random() < self.timeout_rate:
            self.skip.add((player_id, key))
            return
        left = max(0.1, deadline - time.monotonic())
        self.due[player_id] = time.monotonic() + min(left * 0.8, self.rng.uniform(0.2, 2.5))

    def _loop(self) -> None:
        while self._running:
            now = time.monotonic()
            for p in self.table.players:
                if self.rng.random() < 0.002:
                    self.table.say(p.id, self.rng.choice(CHAT))
                    self.stats["chat"] += 1
                if self.due.get(p.id, float("inf")) > now:
                    continue
                ticket = self.table.ticket_for(p.id)
                if ticket is not None and (p.id, id(ticket)) not in self.skip:
                    self.due.pop(p.id, None)
                    self._answer(p, ticket)
                window = self.table.window
                if window is not None and (p.id, id(window)) not in self.skip and not window.ready(p.id):
                    self.due.pop(p.id, None)
                    self._bet(p, window)
            time.sleep(0.05)

    def _answer(self, player, ticket) -> None:
        opt = self.rng.choice(ticket.options)
        answer = {"action": opt["action"]}
        if "min" in opt or "max" in opt:
            lo = float(opt.get("min", 0))
            hi = float(opt.get("max", lo))
            amount = round(self.rng.uniform(lo, max(lo, min(hi, lo * 4 or hi))))
            answer["amount"] = min(hi, max(lo, amount))
        if self.rng.random() < 0.05:                  # now and then, an illegal move first
            ticket.submit({"action": "not_a_move"})
        err = ticket.submit(answer)
        if err:
            self._problem(f"a legal answer {answer!r} was refused: {err}")
        else:
            self.stats["answers"] += 1

    def _bet(self, player, window) -> None:
        examples = window.view.get("examples") or []
        if not examples or self.rng.random() < 0.15:  # sit this one out
            window.submit(player.id, [], done=True)
            return
        bets = []
        for ex in self.rng.sample(examples, k=min(len(examples), self.rng.randint(1, 3))):
            bet = dict(ex)
            if isinstance(bet.get("amount"), (int, float)):
                bet["amount"] = bet["amount"] * self.rng.choice([1, 1, 2, 3])
            bets.append(bet)
        if window.submit(player.id, bets, done=True):          # refused? try each example on its own
            for ex in examples:
                if not window.submit(player.id, [dict(ex)], done=True):
                    break
            else:
                window.submit(player.id, [], done=True)
        self.stats["bets"] += 1

    # -- checks --

    def _check_view(self, view: dict, where: str) -> None:
        for path, key, value in _walk(view):
            k = str(key).lower()
            if k in SUSPECT_KEYS and not (k in SUSPECT_ALLOWED and not isinstance(value, list)):
                self._warn(f"{where} view has '{path}': make sure it isn't hidden information")
            if k in ("hole_cards", "hole") and "[" in path:     # inside a list of seats: someone else's
                self._warn(f"{where} view has '{path}': another seat's hole cards must stay hidden until shown")

    def _problem(self, text: str) -> None:
        if text not in self._seen_problem:
            self._seen_problem.add(text)
            self.problems.append(text)

    def _warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    def report(self) -> str:
        s = self.stats
        lines = ["", "Remote players report",
                 f"  boundaries (seat_changes)     {s['boundaries']}",
                 f"  decisions asked / answered    {s['asks']} / {s['answers']}   timeouts {s['timeouts']}",
                 f"  betting windows / bets        {s['windows']} / {s['bets']}",
                 f"  settles                       {s['settles']}   events {s['events']}   chat {s['chat']}",
                 f"  joins / leaves                {s['joins']} / {s['leaves']}",
                 f"  view updates / trophies       {s['updates']} / {s['awards']}"]
        for p in self.roster:
            lines.append(f"  {p.label:<18} balance {p.balance:>9.2f}   net {self.settled.get(p.id, 0):>+9.2f}"
                         + (f"   ★ {', '.join(self.awards[p.label])}" if self.awards.get(p.label) else ""))
        if s["boundaries"] == 0:
            self.problems.append("seat_changes() was never called, so no remote player was ever seated")
        elif s["asks"] == 0 and s["windows"] == 0:
            self.problems.append("remote players were seated but never asked anything")
        if (s["asks"] or s["windows"]) and s["settles"] == 0:
            self.problems.append("remote players played but nothing was ever settled")
        for w in self.warnings:
            lines.append(f"  ⚠ {w}")
        for p in self.problems:
            lines.append(f"  ✖ {p}")
        lines.append("  ✔ no problems found" if not self.problems else f"  {len(self.problems)} problem(s)")
        return "\n".join(lines)


def _available(view: dict, player) -> float:
    '''Money a player can still bet: view["players"][...]["available"] when the game shows it
    (e.g. Craps, where bets stay working), otherwise their balance.'''
    entries = view.get("players")
    if isinstance(entries, dict):
        entries = list(entries.values())
    for e in entries or []:
        if isinstance(e, dict) and e.get("label") == player.label and isinstance(e.get("available"), (int, float)):
            return float(e["available"])
    return player.balance


def _walk(obj, path: str = ""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            yield p, k, v
            yield from _walk(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


def run_with_sim(plugin, player_name: str, balance: float, table: Optional[dict], players: int = 2,
                 clock: float = 10.0, seed: Optional[int] = None, out=sys.stderr, people: int = 0,
                 views: Optional[str] = None) -> float:
    '''Run a plugin module's run() with simulated remote players; print the report to `out`.'''
    meta = getattr(plugin, "PLUGIN_META", {})
    if not meta.get("multiplayer"):
        raise SystemExit(f"{meta.get('name', 'This game')} doesn't declare PLUGIN_META['multiplayer'] (GAME_SPEC §3.6)")
    if "remote" not in inspect.signature(plugin.run).parameters:
        raise SystemExit("run() has no `remote` parameter (GAME_SPEC §3.6)")
    players = max(1, min(players, int(meta["multiplayer"].get("max_remote", players))))
    remote = RemoteTable(turn_seconds=clock)
    global last_sim
    trophies = meta.get("trophies") if isinstance(meta.get("trophies"), list) else None
    sim = last_sim = SimBackend(remote, players, seed=seed, people=people, trophies=trophies, views_path=views)
    remote.backend = sim
    sim.start()
    result = None
    try:
        kwargs = {"remote": remote}
        if table is not None:
            kwargs["table"] = table
        result = plugin.run(player_name, balance, **kwargs)
    finally:
        remote.close()
        sim.stop()
        print(sim.report(), file=out)
        if isinstance(result, dict):
            tids = result.get("trophies") or []
            bad = [t for t in tids if trophies is not None and t not in sim.trophy_ids]
            print(f"  host trophies: {', '.join(map(str, tids)) or 'none'}"
                  + (f"   ✖ not declared: {', '.join(map(str, bad))}" if bad else ""), file=out)
    return result


def _load(target: str, key: Optional[str]):
    path = Path(target).expanduser()
    if not path.exists():
        path = ROOT / "plugins" / target
    if not (path / "plugin.py").exists():
        raise SystemExit(f"No plugin.py in {path}")
    sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location(f"plugins.{key or path.name}.plugin", path / "plugin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, key or path.name


def _table(key: str, name: Optional[str]) -> Optional[dict]:
    if not name:
        return None
    settings = json.loads((ROOT / "game_settings.json").read_text())
    for t in settings.get("tables") or []:
        if t.get("game") == key and t.get("name", "").lower() == name.lower():
            return {"id": t["id"], "name": t["name"], "min_bet": t["min_bet"], "max_bet": t.get("max_bet"),
                    "rules": t.get("rules") or {}}
    raise SystemExit(f"No table named {name!r} for {key} in game_settings.json")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", help="a plugin key, or a path to a game folder")
    ap.add_argument("--key", help="the plugin key, when the folder name isn't it")
    ap.add_argument("--table", help="table name from game_settings.json")
    ap.add_argument("--players", type=int, default=2, help="simulated remote players (default 2)")
    ap.add_argument("--clock", type=float, default=10.0, help="turn clock in seconds (default 10)")
    ap.add_argument("--balance", type=float, default=500.0, help="your balance")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--people", type=int, default=0, help="how many of the players are people, not AI (§3.9)")
    ap.add_argument("--views", help="save every view the players get to this JSON-lines file (§3.9)")
    args = ap.parse_args()
    plugin, key = _load(args.game, args.key)
    table = _table(key, args.table)
    out = sys.stdout
    try:
        result = run_with_sim(plugin, "You", args.balance, table, args.players, args.clock, args.seed, out=out,
                              people=args.people, views=args.views)
    except KeyboardInterrupt:
        return 130
    print(f"  your balance: {result}", file=out)
    return 1 if last_sim is not None and last_sim.problems else 0


if __name__ == "__main__":
    sys.exit(main())
