'''
Achievements: trophies a profile earns once, checked after anything that moves money.

Each one is a test on the profile plus what just happened (an "event" dict). Unlocking logs a line
on the Casino Floor and shows on the Stats page's Trophies tab and on the leaderboard.

Author: Ian Jackson
'''

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, List


@dataclass(frozen=True)
class Achievement:
    id: str
    name: str
    desc: str
    test: Callable      # (profile, player, event) -> bool
    secret: bool = False


def _games_seen(profile) -> set:
    return {g.game for g in profile.games.values() if g.played}


def _event(kind: str):
    return lambda p, pl, e: e.get("kind") == kind


ALL: List[Achievement] = [
    # the tables
    Achievement("first_round", "Pull Up a Chair", "Play your first table",
                lambda p, pl, e: p.games_played >= 1),
    Achievement("regular", "Regular", "Play 50 tables",
                lambda p, pl, e: p.games_played >= 50),
    Achievement("night_owl", "Night Owl", "Play 25 tables in one visit",
                lambda p, pl, e: pl.total_sessions >= 25),
    Achievement("tourist", "Tourist", "Play 3 different games",
                lambda p, pl, e: len(_games_seen(p)) >= 3),
    Achievement("whole_floor", "Seen It All", "Play every game on the floor",
                lambda p, pl, e: e.get("all_games") and _games_seen(p) >= set(e["all_games"])),
    Achievement("high_roller", "High Roller", "Sit at a table with a $100+ minimum",
                lambda p, pl, e: e.get("kind") == "round" and e.get("min_bet", 0) >= 100),
    # money
    Achievement("big_score", "Big Score", "Win $1,000 at one table",
                lambda p, pl, e: e.get("kind") == "round" and e.get("delta", 0) >= 1000),
    Achievement("double_up", "Double Up", "Leave a table with twice what you sat down with ($50+)",
                lambda p, pl, e: e.get("kind") == "round" and e.get("before", 0) >= 50
                and p.balance >= 2 * e["before"]),
    Achievement("in_the_black", "In the Black", "Reach a lifetime net of +$1,000",
                lambda p, pl, e: p.net >= 1000),
    Achievement("rock_bottom", "Rock Bottom", "Lose every last chip",
                lambda p, pl, e: e.get("kind") == "round" and p.balance <= 0),
    Achievement("comeback", "Comeback Kid", "Hit $2,000 after borrowing from Vinnie",
                lambda p, pl, e: p.loans > 0 and p.balance >= 2000),
    # Vinnie
    Achievement("made_man", "Friend of the Family", "Take a loan from Vinnie", _event("loan")),
    Achievement("good_for_it", "Good for It", "Pay Vinnie back on time",
                lambda p, pl, e: e.get("kind") == "paid_off" and e.get("on_time")),
    Achievement("shaken_down", "Shaken Down", "Get a visit from Vinnie's boys", _event("collected"), secret=True),
    Achievement("in_deep", "In Deep", "Owe Vinnie $2,000",
                lambda p, pl, e: p.debt >= 2000, secret=True),
    # the bar
    Achievement("first_round_bar", "First Round's on Me", "Order a drink at the bar",
                lambda p, pl, e: p.drinks >= 1),
    Achievement("in_the_zone", "In the Zone", "Reach the luckiest buzz",
                lambda p, pl, e: e.get("kind") == "drink" and e.get("luck", 0) >= 3),
    Achievement("cut_off", "Cut Off", "Get cut off by the bartender",
                lambda p, pl, e: e.get("kind") == "drink" and e.get("cut_off"), secret=True),
]
BY_ID = {a.id: a for a in ALL}


def check(ui, player, **event) -> List[Achievement]:
    '''Test every locked achievement against the profile and this event; unlock and announce new ones.'''
    p = player.profile
    new = []
    for a in ALL:
        if a.id in p.achievements:
            continue
        try:
            hit = a.test(p, player, event)
        except (KeyError, TypeError, ValueError):
            hit = False
        if hit:
            p.achievements[a.id] = time.time()
            new.append(a)
    for a in new:
        ui.log(f"[bold gold1]★ Achievement:[/] [bold]{a.name}[/] [grey62]— {a.desc}[/]")
    if new:
        player.dirty = True
    return new


def split_result(result):
    '''A game's run() result: a bare balance, or {"balance": x, "trophies": [...]} (v1.3, GAME_SPEC §3.8).'''
    if isinstance(result, dict):
        trophies = result.get("trophies") or []
        if isinstance(trophies, str):
            trophies = [trophies]
        return float(result["balance"]), [str(t) for t in trophies]
    return float(result), []


def award_game(profile, plugin, ids, log=None) -> list:
    '''Unlock a game's own trophies on a profile, stored as "<game>.<id>". Returns the newly unlocked ones.
    Ids the game didn't declare in PLUGIN_META["trophies"] are ignored (and logged).'''
    declared = {t["id"]: t for t in getattr(plugin, "trophies", None) or [] if isinstance(t, dict) and "id" in t}
    new = []
    for tid in dict.fromkeys(ids):
        t = declared.get(tid)
        if t is None:
            if log:
                log(f"[yellow]{plugin.name} reported a trophy it didn't declare ({tid!r}); ignored[/]")
            continue
        key = f"{plugin.key}.{tid}"
        if key not in profile.achievements:
            profile.achievements[key] = time.time()
            new.append(t)
    return new


#== Trophies for each game (1.4) ==#
# The casino's own, from what it records about every visit (no game changes needed), stored as
# "<game key>:<kind>"; and the game's own (GAME_SPEC §3.8), stored as "<game key>.<id>".

BIG_VISIT_X = 25            # "a big night": win this many times the table minimum in one visit
LIFETIME_UP = 500.0
VISITS = 10

CASINO_KINDS = (
    ("visits", "Regular", f"Play {VISITS} visits of {{game}}"),
    ("big_visit", "Big Night", f"Win {BIG_VISIT_X}x the table minimum in one visit"),
    ("lifetime", "In the Black", f"Reach +${LIFETIME_UP:,.0f} lifetime at {{game}}"),
)


def game_stats(profile, game_name: str) -> tuple:
    '''(visits, lifetime net) at every table of one game.'''
    visits, net = 0, 0.0
    for g in profile.games.values():
        if g.game == game_name:
            visits += g.played
            net += g.net
    return visits, net


def game_trophies(plugin) -> List[dict]:
    '''Every trophy for one game: the casino's own first, then the game's. Each has a stored "key".'''
    out = []
    for kind, name, desc in CASINO_KINDS:
        out.append({"key": f"{plugin.key}:{kind}", "name": name, "desc": desc.format(game=plugin.name),
                    "source": "casino"})
    for t in getattr(plugin, "trophies", None) or []:
        if isinstance(t, dict) and "id" in t:
            out.append({"key": f"{plugin.key}.{t['id']}", "name": t.get("name", t["id"]), "desc": t.get("desc", ""),
                        "secret": bool(t.get("secret")), "source": "game"})
    return out


def check_game(ui, player, plugin, min_bet: float, delta: float) -> list:
    '''After a visit to one of the game's tables: unlock the casino's own trophies for that game.'''
    p = player.profile
    visits, net = game_stats(p, plugin.name)
    hits = {"visits": visits >= VISITS,
            "big_visit": min_bet > 0 and delta >= BIG_VISIT_X * min_bet,
            "lifetime": net >= LIFETIME_UP}
    new = []
    for kind, name, desc in CASINO_KINDS:
        key = f"{plugin.key}:{kind}"
        if hits[kind] and key not in p.achievements:
            p.achievements[key] = time.time()
            new.append(name)
            ui.log(f"[bold gold1]★ {plugin.name} trophy:[/] [bold]{name}[/] [grey62]— {desc.format(game=plugin.name)}[/]")
    if new:
        player.dirty = True
    return new


def total(plugins=()) -> int:
    return len(ALL) + sum(len(game_trophies(pl)) for pl in plugins)


def progress(profile, plugins=()) -> str:
    known = set(BY_ID)
    for pl in plugins:
        known.update(t["key"] for t in game_trophies(pl))
    have = sum(1 for k in profile.achievements if k in known) if plugins else len(profile.achievements)
    return f"{have}/{total(plugins)}"
