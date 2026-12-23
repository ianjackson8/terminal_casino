#!/usr/bin/env python3
'''
See what a friend at the --join client would see: draw saved views through a game's render_view
(GAME_SPEC §3.9) inside the client's frame, at the sizes the client gives it.

First save some views by running the game with simulated players:

    python scripts/game_review.py poker --remote 2 --people 1 --views /tmp/poker_views.jsonl \
        --keys "enter:30,q:2,y:3"

then draw them:

    python scripts/guest_view.py poker /tmp/poker_views.jsonl                # every view, 80x24, as text
    python scripts/guest_view.py poker /tmp/poker_views.jsonl --size 140x40 --only ask --last 3
    python scripts/guest_view.py poker /tmp/poker_views.jsonl --svg /tmp/guest/   # SVG screenshots
    python scripts/guest_view.py poker /tmp/poker_views.jsonl --check        # the casino.check render test

The frame is a sketch of the client: a title line on top, then the game's render_view in the space
the client leaves for it (terminal height minus 7), then the options bar and a chat/log line.

Author: Ian Jackson
'''

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rich.console import Console, Group          # noqa: E402
from rich.panel import Panel                     # noqa: E402
from rich.pretty import Pretty                   # noqa: E402
from rich.text import Text                       # noqa: E402

from casino.compliance import GUEST_SIZES, check_render, load_views   # noqa: E402

CLIENT_ROWS = 7          # rows the client keeps for itself: title 1, options 3, chat/log 3


def load_plugin(target: str):
    path = Path(target).expanduser()
    if not path.exists():
        path = ROOT / "plugins" / target
    if not (path / "plugin.py").exists():
        raise SystemExit(f"No plugin.py in {path}")
    sys.path.insert(0, str(path))
    spec = importlib.util.spec_from_file_location(f"plugins.{path.name}.plugin", path / "plugin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def options_bar(rec: dict) -> Panel:
    opts = rec.get("options") or []
    if rec.get("kind") == "window":
        body = Text("Betting is open: B builds a bet · Space done · T talk · Q leave", "grey70")
    elif opts:
        body = Text()
        for i, o in enumerate(opts[:9], 1):
            body.append(f" {i} ", "bold black on gold1")
            body.append(f" {o.get('label', o.get('action'))}  ")
        if len(opts) > 9:
            body.append(f"+{len(opts) - 9} more", "grey62")
    else:
        body = Text("Watching · T talk · Q leave after this round", "grey62")
    title = "Your move · 0:58" if opts else None
    return Panel(body, title=title, title_align="left", border_style="gold1" if opts else "grey35", height=3)


def frame(module, rec: dict, width: int, height: int):
    view = rec.get("view") or {}
    inner_h = height - CLIENT_ROWS
    render = getattr(module, "render_view", None)
    if render is not None:
        table = render(view, width, inner_h)
        how = "render_view"
    else:
        table = Panel(Pretty(view, max_length=8, max_string=40), title="(no render_view: generic view)")
        how = "generic"
    who = rec.get("player") or "everyone"
    title = Text.assemble(("Terminal Casino", "bold gold1"), ("  ·  ", "grey42"),
                          (f"{rec.get('kind', 'view')} for {who}", "bold"), ("  ·  ", "grey42"),
                          (f"{how} {width}x{inner_h}", "grey62"))
    chat = Panel(Text("Ian: good luck all", "grey70"), border_style="grey35", height=3)
    return Group(title, table, options_bar(rec), chat)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", help="a plugin key, or a path to a game folder")
    ap.add_argument("views", help="a JSON-lines file from --views (or the game's sample_views.jsonl)")
    ap.add_argument("--size", default="80x24", help="the guest's terminal, WxH (default 80x24)")
    ap.add_argument("--only", choices=["ask", "update", "window"], help="only this kind of view")
    ap.add_argument("--player", help="only views for this player label")
    ap.add_argument("--last", type=int, help="only the last N views (after filtering)")
    ap.add_argument("--every", type=int, default=1, help="every Nth view (after filtering)")
    ap.add_argument("--svg", help="save each frame as an SVG in this folder instead of printing")
    ap.add_argument("--check", action="store_true", help="run the casino.check render test on these views")
    ap.add_argument("--sample", type=int, metavar="N",
                    help="write N views spread over every phase and kind to sample_views.jsonl in the game folder")
    args = ap.parse_args()

    module = load_plugin(args.game)
    records = load_views(args.views)
    if args.only:
        records = [r for r in records if r.get("kind") == args.only]
    if args.player:
        records = [r for r in records if r.get("player") == args.player]
    records = records[::max(1, args.every)]
    if args.last:
        records = records[-args.last:]
    if not records:
        print("No views match.")
        return 1

    if args.sample:
        groups = {}
        for r in records:
            v = r.get("view") or {}
            stage = next((v[k] for k in ("street", "stage", "round", "step") if isinstance(v.get(k), str)), None)
            groups.setdefault((r.get("kind"), v.get("phase"), stage), []).append(r)
        picked, i = [], 0
        while len(picked) < args.sample and any(groups.values()):
            for key in list(groups):
                if groups[key] and len(picked) < args.sample:
                    g = groups[key]
                    picked.append(g.pop(len(g) // 2 if i == 0 else -1 if i % 2 else 0))
            i += 1
        folder = Path(args.game).expanduser()
        if not folder.exists():
            folder = ROOT / "plugins" / args.game
        out = folder / "sample_views.jsonl"
        out.write_text("".join(json.dumps(r) + "\n" for r in picked))
        print(f"wrote {len(picked)} views ({len(groups)} kind/phase groups) to {out}")
        return 0

    if args.check:
        render = getattr(module, "render_view", None)
        if render is None:
            print("This game has no render_view.")
            return 1
        problems = check_render(render, records)
        for p in problems:
            print(f"  ✖ {p}")
        sizes = " and ".join(f"{w}x{h}" for w, h in GUEST_SIZES)
        print(f"  ✔ all {len(records)} views draw at {sizes}" if not problems else f"  {len(problems)} problem(s)")
        return 1 if problems else 0

    width, height = (int(n) for n in args.size.lower().split("x"))
    out = Path(args.svg) if args.svg else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    for i, rec in enumerate(records, 1):
        console = Console(width=width, height=height, record=bool(out), force_terminal=not out,
                          file=open("/dev/null", "w") if out else None)
        console.print(frame(module, rec, width, height))
        if out:
            name = out / f"{i:03d}_{rec.get('kind', 'view')}.svg"
            console.save_svg(str(name), title=f"{args.game} · {rec.get('kind')} {i}")
        else:
            print("─" * width)
    if out:
        print(f"saved {len(records)} SVGs to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
