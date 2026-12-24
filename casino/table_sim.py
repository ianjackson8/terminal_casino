'''
table_sim: play a shared table (GAME_SPEC §3.10) with simulated people, in one process, and check it.

    python -m casino.table_sim <game folder or key> [--table NAME] [--people 3] [--sizes 80x24,140x40]
                               [--seconds 30] [--keys SCRIPT] [--seed N] [--show] [--snap DIR]

Each simulated person has their own screen (pyte, at their size) and presses keys. Without --keys they
press random keys for --seconds, and along the way one person asks to leave (Ctrl-C), one person's session
vanishes, one more person sits down, and one person's window is resized. Then the casino closes the table.

--keys plays a script instead: comma-separated steps, run in order with a 0.4 s gap by default:
    0:right   person 0 presses →           1:enter / 2:" " / 0:d   (any key name, or one character)
    3:+join   person 3 sits down            1:-leave   person 1 asks to leave (Ctrl-C)
    2:!gone   person 2's session vanishes   0:~100x30  person 0's window becomes 100x30
    wait:2.5  pause 2.5 s                   close      the casino closes the table

Checks: run_shared() returns after "close"; it releases every seat itself (the casino didn't have to);
leaving and vanished seats are released promptly; no settle takes more than a seat has; nobody's
balance goes negative; every person got a screen; the game raised nothing.
'''

from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from casino.remote_sim import SimBackend, _load, _table
from casino.shared import HOLD_MAX_S, LEAVE_GRACE_S, SharedTable

try:
    import pyte
except ImportError:                     # screens need pyte (requirements-dev.txt); the checks don't
    pyte = None

FUZZ_KEYS = ["left", "right", "up", "down", "enter", " ", "enter", " ", "tab", "esc", "backspace",
             "1", "2", "3", "a", "b", "c", "d", "h", "s", "p", "t", "r", "x", "?", "+", "-"]


class Person:
    def __init__(self, index: int, name: str, size, balance: float):
        self.index, self.name, self.size, self.balance0 = index, name, size, balance
        self.seat = None
        self.frames = 0
        self.bytes = 0
        self.messages: List[dict] = []
        self.released: Optional[str] = None
        self.left_at: Optional[float] = None
        self.released_at: Optional[float] = None
        self.balance = balance
        self.held = False                   # the game held this seat at some point after it asked to leave
        self.screen = pyte.Screen(*size) if pyte else None
        if self.screen is not None:
            self.screen.set_mode(pyte.modes.LNM)     # a tty turns \n into \r\n (ONLCR); so does this screen
        self.stream = pyte.ByteStream(self.screen) if pyte else None
        self.lock = threading.Lock()

    def send(self, kind: str, payload: bytes) -> None:
        with self.lock:
            if kind == "o":
                self.frames += 1
                self.bytes += len(payload)
                if self.stream is not None:
                    self.stream.feed(payload)
                return
            msg = json.loads(payload)
            self.messages.append(msg)
            if "balance" in msg:
                self.balance = float(msg["balance"])
            if "release" in msg:
                self.released = msg["release"]
                self.released_at = time.monotonic()

    def resize(self, cols: int, rows: int) -> None:
        with self.lock:
            self.size = (cols, rows)
            if self.screen is not None:
                self.screen.resize(rows, cols)

    def text(self) -> str:
        if self.screen is None:
            return "(install pyte to see screens)"
        with self.lock:
            return "\n".join(line.rstrip() for line in self.screen.display)


class _Plugin:
    def __init__(self, module, key):
        self.module, self.key = module, key
        self.shared = module.PLUGIN_META.get("shared")
        self.run_shared = module.run_shared
        self.name = module.PLUGIN_META.get("name", key)


class _Table:
    def __init__(self, key: str, meta: dict, cfg: Optional[dict]):
        cfg = cfg or {"id": key, "name": "Standard", "min_bet": meta.get("min_bet", 1.0), "max_bet": None, "rules": {}}
        self.id, self.name = cfg["id"], cfg["name"]
        self.min_bet, self.max_bet, self.rules = float(cfg["min_bet"]), cfg.get("max_bet"), cfg.get("rules") or {}
        self.label = f"{meta.get('name', key)} · {self.name}"

    def to_run_arg(self) -> dict:
        return {"id": self.id, "name": self.name, "min_bet": self.min_bet, "max_bet": self.max_bet,
                "rules": dict(self.rules), "label": self.label,
                "casino": {"version": "2.0.0", "spec": "2.0", "features": ["trophies", "shared"]}}


LONG_RUN_S = 300.0      # from this long, a run where Claude players played but never settled is a problem


def run(module, key: str, table_cfg: Optional[dict], people: int, sizes: List[tuple], seconds: float,
        script: Optional[str], seed: Optional[int], balance: float = 500.0, out=sys.stdout,
        snap: Optional[Path] = None, show: bool = False, ai: int = 0, clock: float = 5.0) -> bool:
    rng = random.Random(seed)
    meta = module.PLUGIN_META
    if not meta.get("shared") or not callable(getattr(module, "run_shared", None)):
        print("✖ this game has no PLUGIN_META['shared'] and run_shared(table, house) (GAME_SPEC §3.10)", file=out)
        return False
    max_seats = int(meta["shared"].get("max_seats") or 1)
    log: List[str] = []
    ended = threading.Event()
    table = _Table(key, meta, table_cfg)
    st = SharedTable(_Plugin(module, key), table, log=log.append, on_end=lambda _st: ended.set())
    house = st.house

    def late(seat, net, note):           # a settle after release (a vanished session): the casino books it
        for p in crowd:
            if p.seat is seat:
                with p.lock:
                    p.balance = seat.balance
                    p.messages.append({"settle": net, "note": note, "late": True})
    house._on_late = late
    names = ["Bea", "Cy", "Dee", "Eli", "Fay", "Gus", "Hal", "Ivy"]       # apart from remote_sim's Claude names
    crowd = [Person(i, names[i % len(names)] + ("" if i < len(names) else str(i)), sizes[i % len(sizes)], balance)
             for i in range(max(people + 1, 4))]
    problems: List[str] = []
    t0 = time.monotonic()

    def sit(p: Person) -> None:
        if p.seat is not None and not p.released:
            return
        if len(house.seats) >= max_seats:
            log.append(f"{p.name} can't sit: the table is full ({max_seats})")
            return
        p.released, p.released_at, p.left_at = None, None, None
        p.seat = house.add_person(p.name, p.balance, p.size, p.send, sid=f"sim-{p.index}")

    def step(cmd: str) -> None:
        if cmd == "close":
            house.close()
            return
        who, _, what = cmd.partition(":")
        if who == "wait":
            time.sleep(float(what))
            return
        p = crowd[int(who)]
        if what == "+join":
            sit(p)
        elif p.seat is None or p.released:
            return
        elif what == "-leave":
            p.left_at = time.monotonic()
            house.ask_leave(p.seat)
        elif what == "!gone":
            p.left_at = time.monotonic()
            house.ask_leave(p.seat, gone=True)
        elif what.startswith("~"):
            cols, rows = (int(x) for x in what[1:].split("x"))
            p.resize(cols, rows)
            house.resize(p.seat, cols, rows)
        else:
            key = {"space": " ", '" "': " "}.get(what, what)
            data = {"up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C", "left": b"\x1b[D", "enter": b"\r",
                    "esc": b"\x1b", "tab": b"\t", "backspace": b"\x7f"}.get(key, key.encode())
            house.keys(p.seat, data)

    for p in crowd[:people]:
        sit(p)
    sim = None
    if ai:                          # simulated Claude players answer through §3.6, as in remote_sim
        house.remote.turn_seconds = clock
        sim = SimBackend(house.remote, ai, seed=seed, churn=False,
                         trophies=meta.get("trophies") if isinstance(meta.get("trophies"), list) else None)
        house.remote.backend = sim
        for player in list(house.remote.players) or sim.roster[:ai]:
            house.add_ai(player, already_added=True)
        sim.start()
    st.start()
    try:
        if script:
            for cmd in [c.strip() for c in script.split(",") if c.strip()]:
                if ended.is_set():
                    break
                step(cmd)
                time.sleep(0.4)
        else:
            events = {seconds * 0.3: f"{min(1, people - 1)}:-leave", seconds * 0.45: f"{people}:+join",
                      seconds * 0.55: f"0:~{max(60, sizes[0][0] - 10)}x{max(20, sizes[0][1] - 2)}",
                      seconds * 0.7: f"{max(0, people - 1)}:!gone"}
            while time.monotonic() - t0 < seconds and not ended.is_set():
                now = time.monotonic() - t0
                for at in sorted(list(events)):
                    if now >= at:
                        step(events.pop(at))
                seated = [p for p in crowd if p.seat is not None and not p.released and not p.left_at]
                if seated:
                    p = rng.choice(seated)
                    step(f"{p.index}:{rng.choice(FUZZ_KEYS)}")
                time.sleep(rng.uniform(0.05, 0.35))
        if not ended.is_set():
            house.close()
        if not ended.wait(10):
            problems.append("run_shared() didn't return within 10 s of the table closing")
    except KeyboardInterrupt:
        house.close()
        ended.wait(5)

    if sim is not None:
        sim.stop()

    # ---- checks ----
    if st.error:
        problems.append(f"the game raised {st.error}")
    for line in log:
        if "didn't release" in line:
            problems.append(f"the casino had to release a seat: {line.split(': ', 1)[-1]}")
        if "refused to settle" in line:
            problems.append(line.split(": ", 1)[-1])
    sat = [p for p in crowd if p.seat is not None]
    for p in sat:
        if p.seat.gone and p.seat.released and not p.released:
            p.released, p.released_at = "(session gone)", p.seat.released_at
        if not p.released:
            problems.append(f"{p.name} was never released")
        if p.frames == 0:
            problems.append(f"{p.name} never got a screen")
        if p.balance < -1e-9:
            problems.append(f"{p.name}'s balance went negative: {p.balance:.2f}")
        if p.left_at and p.released_at:
            limit = HOLD_MAX_S if p.seat.held_ever else 2.5 if p.seat.gone else LEAVE_GRACE_S
            if p.released_at - p.left_at > limit:
                problems.append(f"{p.name} waited {p.released_at - p.left_at:.1f}s to be released after leaving")
    if any(row["balance"] < -1e-9 for row in house.ledger):
        problems.append("a settle left a balance below zero")

    print(f"table_sim · {table.label} · {len(sat)} people · {time.monotonic() - t0:.1f}s", file=out)
    for p in sat:
        settles = [m for m in p.messages if "settle" in m]
        awards = [a for m in p.messages for a in (m.get("award") or [])]
        print(f"  {p.name:<4} {p.size[0]}x{p.size[1]}  frames {p.frames:<5} rounds settled {len(settles):<3} "
              f"${p.balance0:,.2f} → ${p.balance:,.2f}  {('trophies ' + ', '.join(awards)) if awards else ''}"
              f"  released: {p.released or 'NO'}", file=out)
    ai_seats = [s for s in house._seats.values() if s.kind == "ai"]
    for s in ai_seats:
        print(f"  {s.label:<12} Claude player  settled {sum(1 for r in house.ledger if r.get('id') == s.id):<3} "
              f"→ ${s.balance:,.2f}", file=out)
    if sim is not None:              # shared tables seat Claude players with "join" events, not seat_changes()
        short = seconds < LONG_RUN_S
        lines = [ln for ln in sim.report().strip().splitlines()
                 if "seat_changes() was never called" not in ln and not ln.strip().endswith("problem(s)")
                 and not (short and "nothing was ever settled" in ln)]
        print("  " + "\n  ".join(lines), file=out)
        for p in sim.problems:
            if "seat_changes() was never called" in p:
                continue
            if "nothing was ever settled" in p and seconds < LONG_RUN_S:
                # long games (a Mahjong hand) needn't finish a round in a short run: say so, don't fail it
                print(f"  ⚠ no Claude player's round finished in {seconds:.0f}s; that's only checked from "
                      f"--seconds {LONG_RUN_S:.0f} up", file=out)
                continue
            problems.append(f"Claude players: {p}")
    for line in log:
        if line.strip():
            print(f"  log: {line.splitlines()[0]}", file=out)
    if snap is not None:
        snap.mkdir(parents=True, exist_ok=True)
    if show or snap is not None:
        for p in sat:
            last = p.text()
            if snap is not None:
                (snap / f"{p.index}-{p.name}-{p.size[0]}x{p.size[1]}.txt").write_text(last + "\n")
            if show:
                print(f"\n--- {p.name}'s last screen ({p.size[0]}x{p.size[1]}) ---\n{last}", file=out)
    if problems:
        for msg in problems:
            print(f"  ✖ {msg}", file=out)
        return False
    print("  ✔ no problems found", file=out)
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game")
    ap.add_argument("--key")
    ap.add_argument("--table")
    ap.add_argument("--people", type=int, default=3)
    ap.add_argument("--sizes", default="80x24,140x40")
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--keys")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--balance", type=float, default=500.0)
    ap.add_argument("--ai", type=int, default=0, help="simulated Claude players (§3.6) as well")
    ap.add_argument("--clock", type=float, default=5.0, help="their turn clock, seconds")
    ap.add_argument("--show", action="store_true", help="print each person's last screen")
    ap.add_argument("--snap", type=Path, help="write each person's last screen to this folder")
    args = ap.parse_args()
    module, key = _load(args.game, args.key)
    sizes = [tuple(int(x) for x in s.split("x")) for s in args.sizes.split(",")]
    ok = run(module, key, _table(key, args.table), args.people, sizes, args.seconds, args.keys, args.seed,
             balance=args.balance, snap=args.snap, show=args.show, ai=args.ai, clock=args.clock)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
