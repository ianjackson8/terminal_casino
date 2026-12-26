'''
Compliance checks for game plugins, based on docs/GAME_SPEC.md.

Used two ways:
  - at startup by casino.loader: any error means the plugin is not loaded
  - by developers: `python -m casino.check <game folder or key>` prints a full report

Each Finding is an error (spec MUST broken: the game is blocked), a warning (SHOULD, or a
heuristic that can't be proven), or ok (a check that passed, shown in the dev report).

Author: Ian Jackson
'''

from __future__ import annotations

import ast
import builtins
import contextlib
import importlib.util
import inspect
import io
import json
import math
import re
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

from casino.tables import check_rule_schema

ERROR, WARN, OK = "error", "warn", "ok"

KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
VERSION_TAG_RE = re.compile(r"^v\d+\.\d+\.\d+")

META_FIELDS = {"name", "description", "min_bet", "version", "author", "api", "rules", "multiplayer", "shared", "options",
               "trophies"}
HEAVY_MODULES = {"torch", "tensorflow", "jax", "numpy", "pandas", "scipy", "sklearn", "matplotlib",
                 "cv2", "pygame", "transformers"}
GENERIC_MODULES = {"tui", "ui", "utils", "util", "helpers", "config", "settings", "strategy", "game",
                   "main", "constants", "models", "common", "core", "app", "player", "cards", "deck"}
RESERVED_MODULES = {"casino", "plugins"}
SKIP_DIRS = {"tests", "test", "old", "venv", ".venv", "env", "myenv", "__pycache__", "docs",
             "node_modules", "build", "dist"}
IMPORT_SLOW_S = 0.3
NAME_MAX, DESC_MAX = 24, 60


@dataclass
class Finding:
    level: str      # ERROR / WARN / OK
    rule: str       # spec section, e.g. "§3.1"
    check: str      # short check name
    message: str


@dataclass
class Report:
    key: str
    path: Path
    findings: List[Finding] = field(default_factory=list)
    module: object = None           # the imported plugin module, if the import worked
    modules: Set[str] = field(default_factory=set)   # top-level module names the game provides
    deep: bool = False              # the dev CLI's slower checks (table_sim for shared tables)

    def add(self, level: str, rule: str, check: str, message: str) -> None:
        self.findings.append(Finding(level, rule, check, message))

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.level == ERROR]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.level == WARN]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def meta(self) -> dict:
        meta = getattr(self.module, "PLUGIN_META", None)
        return meta if isinstance(meta, dict) else {}


#== Helpers ==#

def top_level_modules(path: Path) -> Set[str]:
    '''Module names a game would put on sys.path: its top-level .py files and packages.'''
    mods = set()
    for entry in path.iterdir():
        if entry.name.startswith(".") or not entry.name.split(".")[0].isidentifier():
            continue                     # "plugin 2.py" (a Finder or iCloud copy) can't be imported: not a module
        if entry.is_file() and entry.suffix == ".py":
            stem = entry.stem
            if stem == "plugin" or stem.startswith("test_") or stem in ("conftest", "setup"):
                continue
            mods.add(stem)
        elif entry.is_dir() and entry.name not in SKIP_DIRS and (entry / "__init__.py").exists():
            mods.add(entry.name)
    return mods


class _ExitFinder(ast.NodeVisitor):
    '''Finds sys.exit / exit / quit / os._exit / raise SystemExit outside `if __name__ == "__main__":`.'''

    def __init__(self):
        self.hits: List[tuple] = []     # (line, text)
        self._main_guard = 0

    @staticmethod
    def _is_main_guard(node: ast.If) -> bool:
        t = node.test
        return (isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "__name__"
                and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in t.comparators))

    def visit_If(self, node: ast.If) -> None:
        if self._is_main_guard(node):
            self._main_guard += 1
            for child in node.body:
                self.visit(child)
            self._main_guard -= 1
            for child in node.orelse:
                self.visit(child)
        else:
            self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        f = node.func
        name = None
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            if (f.value.id, f.attr) in (("sys", "exit"), ("os", "_exit")):
                name = f"{f.value.id}.{f.attr}()"
        elif isinstance(f, ast.Name) and f.id in ("exit", "quit"):
            name = f"{f.id}()"
        if name and not self._main_guard:
            self.hits.append((node.lineno, name))
        self.generic_visit(node)

    def visit_Raise(self, node: ast.Raise) -> None:
        exc = node.exc
        target = exc.func if isinstance(exc, ast.Call) else exc
        if isinstance(target, ast.Name) and target.id == "SystemExit" and not self._main_guard:
            self.hits.append((node.lineno, "raise SystemExit"))
        self.generic_visit(node)


def _exit_calls(tree: ast.AST) -> List[tuple]:
    finder = _ExitFinder()
    finder.visit(tree)
    return finder.hits


def _git(path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=5)


#== The checks ==#

def _check_structure(r: Report) -> Optional[ast.AST]:
    if not r.path.is_dir():
        r.add(ERROR, "§2", "Folder", f"{r.path} is not a folder")
        return None
    plugin_py = r.path / "plugin.py"
    if not plugin_py.exists():
        r.add(ERROR, "§2", "plugin.py", "no plugin.py at the root of the game folder")
        return None
    r.add(OK, "§2", "plugin.py", "found at the folder root")
    if KEY_RE.match(r.key):
        r.add(OK, "§2", "Plugin key", f"'{r.key}' is lowercase snake_case")
    else:
        suggestion = re.sub(r"[^a-z0-9]+", "_", r.key.lower()).strip("_") or "my_game"
        r.add(ERROR, "§2", "Plugin key", f"'{r.key}' must be lowercase snake_case, e.g. '{suggestion}'")
    try:
        tree = ast.parse(plugin_py.read_text(), filename=str(plugin_py))
    except SyntaxError as err:
        r.add(ERROR, "§3", "Syntax", f"plugin.py line {err.lineno}: {err.msg}")
        return None
    hits = _exit_calls(tree)
    for line, text in hits:
        r.add(ERROR, "§3.2", "No exits", f"plugin.py:{line} calls {text}; return the balance instead")
    if not hits:
        r.add(OK, "§3.2", "No exits", "plugin.py never calls sys.exit / exit / quit")
    return tree


def _check_modules(r: Report, taken: Dict[str, str]) -> None:
    r.modules = top_level_modules(r.path)
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    problems = False
    for mod in sorted(r.modules):
        if mod in RESERVED_MODULES:
            r.add(ERROR, "§4.3", "Module names", f"'{mod}' is reserved by the casino; rename it")
            problems = True
        elif mod in stdlib:
            r.add(ERROR, "§4.3", "Module names", f"'{mod}' shadows the Python standard library; rename it")
            problems = True
        elif mod in taken:
            r.add(ERROR, "§4.3", "Module names", f"'{mod}' is also provided by plugin '{taken[mod]}'; "
                                                 "one of them must rename it")
            problems = True
        elif mod in GENERIC_MODULES:
            r.add(WARN, "§4.3", "Module names", f"'{mod}' is a generic name likely to collide with another "
                                                "game; prefix it or move it into a package")
            problems = True
    if not problems:
        r.add(OK, "§4.3", "Module names", f"{len(r.modules)} module(s), no collisions")


def _check_import(r: Report, module_name: str) -> None:
    spec = importlib.util.spec_from_file_location(module_name, r.path / "plugin.py")
    module = importlib.util.module_from_spec(spec)
    out, err = io.StringIO(), io.StringIO()
    real_input = builtins.input

    def no_input(*_a, **_k):
        raise RuntimeError("input() was called while importing plugin.py")

    before = set(sys.modules)
    sys.modules[module_name] = module
    started = time.perf_counter()
    builtins.input = no_input
    try:
        with redirect_stdout(out), redirect_stderr(err):
            spec.loader.exec_module(module)
    except SystemExit:
        sys.modules.pop(module_name, None)
        r.add(ERROR, "§3.2", "Import", "plugin.py exits at import time (SystemExit)")
        return
    except Exception as exc:
        sys.modules.pop(module_name, None)
        r.add(ERROR, "§4.4", "Import", f"plugin.py failed to import: {type(exc).__name__}: {exc}")
        return
    finally:
        builtins.input = real_input
    elapsed = time.perf_counter() - started
    r.module = module

    printed = out.getvalue() + err.getvalue()
    if printed:
        first = printed.strip().splitlines()[0][:60] if printed.strip() else ""
        r.add(ERROR, "§4.4", "Quiet import", f"plugin.py prints at import time{': ' + repr(first) if first else ''}")
    else:
        r.add(OK, "§4.4", "Quiet import", "no output at import time")

    heavy = sorted({m.split(".")[0] for m in set(sys.modules) - before} & HEAVY_MODULES)
    if heavy:
        r.add(ERROR, "§4.4", "Lazy imports", f"imports {', '.join(heavy)} at module level; move it inside run()")
    elif elapsed > IMPORT_SLOW_S:
        r.add(WARN, "§4.4", "Import time", f"plugin.py took {elapsed:.2f}s to import (aim for under {IMPORT_SLOW_S}s)")
    else:
        r.add(OK, "§4.4", "Import time", f"{elapsed * 1000:.0f} ms, no heavy modules")


def _check_meta(r: Report) -> None:
    meta = getattr(r.module, "PLUGIN_META", None)
    if meta is None:
        r.add(ERROR, "§3.1", "PLUGIN_META", "missing")
        return
    if not isinstance(meta, dict):
        r.add(ERROR, "§3.1", "PLUGIN_META", f"must be a dict, not {type(meta).__name__}")
        return
    before = len(r.errors)

    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        r.add(ERROR, "§3.1", "name", "required, a non-empty string")
    elif len(name) > NAME_MAX:
        r.add(WARN, "§3.1", "name", f"{len(name)} characters; keep it to {NAME_MAX} or fewer")

    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        r.add(ERROR, "§3.1", "description", "required, a non-empty string")
    elif len(desc) > DESC_MAX:
        r.add(WARN, "§3.1", "description", f"{len(desc)} characters; aim for {DESC_MAX} or fewer")

    bet = meta.get("min_bet")
    if isinstance(bet, bool) or not isinstance(bet, (int, float)) or not math.isfinite(bet) or bet < 0:
        r.add(ERROR, "§3.1", "min_bet", f"required, a number >= 0 (got {bet!r})")

    version = meta.get("version")
    if not isinstance(version, str) or not SEMVER_RE.match(version):
        r.add(ERROR, "§2.1", "version", f"required, full semver like \"1.0.0\" (got {version!r})")

    unknown = sorted(set(meta) - META_FIELDS)
    if unknown:
        r.add(WARN, "§3.1", "PLUGIN_META", f"unknown field(s) {', '.join(unknown)}; typo?")
    if len(r.errors) == before:
        r.add(OK, "§3.1", "PLUGIN_META", f"{meta['name']} v{meta['version']}, min bet {meta['min_bet']}")


def accepts_table(run) -> bool:
    '''True if run() takes a `table` keyword (or **kwargs), so the casino can pass table settings.'''
    try:
        params = inspect.signature(run).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "table" and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY) or p.kind == p.VAR_KEYWORD
               for p in params)


def accepts_remote(run) -> bool:
    '''True if run() takes a `remote` keyword (GAME_SPEC §3.6).'''
    try:
        params = inspect.signature(run).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "remote" and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY) or p.kind == p.VAR_KEYWORD
               for p in params)


def check_multiplayer(mp) -> list:
    '''Problems with PLUGIN_META["multiplayer"] (GAME_SPEC §3.6).'''
    if not isinstance(mp, dict):
        return ['must be a dict: {"mode": "seats" | "shared", "max_remote": 1..7}']
    out = []
    if mp.get("mode") not in ("seats", "shared"):
        out.append('"mode" must be "seats" or "shared"')
    n = mp.get("max_remote")
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 7:
        out.append('"max_remote" must be a whole number from 1 to 7')
    unknown = sorted(set(mp) - {"mode", "max_remote"})
    if unknown:
        out.append(f"unknown key(s): {', '.join(unknown)}")
    return out


def _check_multiplayer(r: Report, run) -> None:
    mp = r.meta.get("multiplayer")
    if mp is None:
        return
    problems = check_multiplayer(mp)
    for p in problems:
        r.add(ERROR, "§3.6", "Multiplayer", p)
    if not accepts_remote(run):
        r.add(ERROR, "§3.6", "Multiplayer", "declared, but run() has no `remote` parameter")
    elif not problems:
        r.add(OK, "§3.6", "Multiplayer", f"{mp['mode']} · up to {mp['max_remote']} remote player(s)")


def _check_run(r: Report) -> None:
    run = getattr(r.module, "run", None)
    if not callable(run):
        r.add(ERROR, "§3.2", "run()", "missing; define run(player_name, balance) -> float")
        return
    try:
        inspect.signature(run).bind("Player", 100.0)
    except TypeError:
        r.add(ERROR, "§3.2", "run()", "must accept (player_name, balance) as positional arguments")
        return
    except ValueError:
        r.add(WARN, "§3.2", "run()", "signature couldn't be inspected")
        return
    takes_table = accepts_table(run)
    r.add(OK, "§3.2", "run()", "accepts (player_name, balance" + (", table=…)" if takes_table else ")"))
    _check_multiplayer(r, run)
    _check_options(r, takes_table)
    _check_trophies(r, takes_table)
    _check_render_view(r)
    _check_shared(r)

    schema = r.meta.get("rules")
    if schema is None:
        if takes_table:
            r.add(OK, "§3.5", "Tables", "supports tables (stakes only; no rules declared)")
        else:
            r.add(OK, "§3.5", "Tables", "single table only (run() has no `table` parameter)")
        return
    problems = check_rule_schema(schema)
    for p in problems:
        r.add(ERROR, "§3.5", "Rules", p)
    if not takes_table:
        r.add(ERROR, "§3.5", "Rules", "PLUGIN_META declares rules, but run() has no `table` parameter to receive them")
    elif not problems:
        r.add(OK, "§3.5", "Rules", f"{len(schema)} table rule(s): {', '.join(schema)}")


PREVIEW_SLOW_S = 0.25      # preview_option is called as the Settings cursor moves


def _check_options(r: Report, takes_table: bool) -> None:
    '''PLUGIN_META["options"] and the optional preview_option() (GAME_SPEC §3.7).'''
    schema = r.meta.get("options")
    preview = getattr(r.module, "preview_option", None)
    if schema is None:
        if preview is not None:
            r.add(WARN, "§3.7", "Options", "plugin.py defines preview_option() but PLUGIN_META declares no options")
        return
    problems = check_rule_schema(schema, what="option")
    for p in problems:
        r.add(ERROR, "§3.7", "Options", p)
    if not takes_table:
        r.add(ERROR, "§3.7", "Options", "PLUGIN_META declares options, but run() has no `table` parameter to receive them")
        return
    if problems:
        return
    r.add(OK, "§3.7", "Options", f"{len(schema)} game option(s): {', '.join(schema)}")
    if preview is None:
        return
    if not callable(preview):
        r.add(ERROR, "§3.7", "Preview", "preview_option must be a function (name, value, width)")
        return
    for problem in check_previews(preview, schema):
        r.add(ERROR, "§3.7", "Preview", problem)
        return
    r.add(OK, "§3.7", "Preview", "preview_option renders every value quietly and quickly")


def preview_values(spec: dict) -> list:
    if spec["type"] == "choice":
        return list(spec["choices"])
    if spec["type"] == "bool":
        return [False, True]
    return [spec["default"]]


def check_previews(preview, schema: dict, width: int = 60) -> List[str]:
    '''Call preview_option for every value of every option, the way the Settings page does.'''
    from rich.console import Console
    problems = []
    for name, spec in schema.items():
        for value in preview_values(spec):
            out = io.StringIO()
            start = time.perf_counter()
            try:
                with redirect_stdout(out):
                    renderable = preview(name, value, width)
            except Exception as exc:        # noqa: BLE001 - report anything the game raises
                problems.append(f"preview_option({name!r}, {value!r}) raised {type(exc).__name__}: {exc}")
                continue
            elapsed = time.perf_counter() - start
            if out.getvalue():
                problems.append(f"preview_option({name!r}, {value!r}) printed to stdout")
            if renderable is None:
                continue                    # None: no preview for this option
            console = Console(file=io.StringIO(), width=width, color_system=None, legacy_windows=False)
            try:
                console.print(renderable)
            except Exception as exc:        # noqa: BLE001
                problems.append(f"preview_option({name!r}, {value!r}) returned something rich can't print: {exc}")
                continue
            if elapsed > PREVIEW_SLOW_S:
                problems.append(f"preview_option({name!r}, {value!r}) took {elapsed:.2f}s (keep it under {PREVIEW_SLOW_S}s)")
    return problems


#== §3.9 views for people ==#

GUEST_SIZES = ((80, 17), (140, 33))     # the space the --join client leaves for the table at 80x24 and 140x40
RENDER_SLOW_S = 0.1
SAMPLE_VIEWS = "sample_views.jsonl"


def load_views(path) -> List[dict]:
    '''The records in a views file written by `remote_sim --views` (one JSON object per line).'''
    out = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if line:
            rec = json.loads(line)
            out.append(rec if "view" in rec else {"kind": "view", "view": rec})
    return out


def render_lines(render_view, view: dict, width: int, height: int):
    '''Render one view the way the client does. Returns (lines, seconds, printed text).'''
    from rich.console import Console
    console = Console(width=width, height=height, record=True, color_system="truecolor",
                      force_terminal=True, file=io.StringIO())
    buf = io.StringIO()
    start = time.perf_counter()
    with contextlib.redirect_stdout(buf):
        renderable = render_view(view, width, height)
    took = time.perf_counter() - start
    console.print(renderable)
    lines = console.export_text(styles=False).rstrip("\n").split("\n")
    return lines, took, buf.getvalue()


def check_render(render_view, records: List[dict], sizes=GUEST_SIZES) -> List[str]:
    '''Problems with render_view over these views: raises, prints, too slow, or taller than it was given.'''
    problems = []
    for i, rec in enumerate(records):
        view = rec.get("view")
        where = f"view {i + 1} ({rec.get('kind', 'view')}, phase {view.get('phase') if isinstance(view, dict) else '?'})"
        for w, h in sizes:
            try:
                lines, took, printed = render_lines(render_view, view, w, h)
            except Exception as err:            # noqa: BLE001 - reporting it is the point
                problems.append(f"{where} at {w}x{h}: render_view raised {type(err).__name__}: {err}")
                continue
            if printed:
                problems.append(f"{where} at {w}x{h}: render_view printed to stdout; return a renderable instead")
            if len(lines) > h:
                problems.append(f"{where} at {w}x{h}: {len(lines)} lines tall, but only {h} were given")
            if took > RENDER_SLOW_S:
                problems.append(f"{where} at {w}x{h}: took {took * 1000:.0f} ms (limit {RENDER_SLOW_S * 1000:.0f} ms)")
    return problems


def _check_shared(r: Report) -> None:
    '''2.0 shared tables (§3.10): the declaration, and (deep) a short table_sim with simulated people.'''
    meta, fn = r.meta.get("shared"), getattr(r.module, "run_shared", None)
    rule = "§3.10"
    if meta is None:
        if callable(fn):
            r.add(WARN, rule, "Shared table", "run_shared() is there but PLUGIN_META has no \"shared\", so it's unused")
        return
    if not isinstance(meta, dict) or not isinstance(meta.get("max_seats"), int) or not 1 <= meta["max_seats"] <= 16:
        r.add(ERROR, rule, "Shared table", 'PLUGIN_META["shared"] must be {"max_seats": 1–16}')
        return
    if not callable(fn):
        r.add(ERROR, rule, "Shared table", 'PLUGIN_META["shared"] needs a module-level run_shared(table, house)')
        return
    try:
        params = list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        params = []
    if len(params) < 2:
        r.add(ERROR, rule, "Shared table", "run_shared must take (table, house)")
        return
    if not r.deep:
        r.add(OK, rule, "Shared table", f"run_shared, up to {meta['max_seats']} seats")
        return
    import io
    from casino import table_sim
    out = io.StringIO()
    try:
        ok = table_sim.run(r.module, r.key, None, people=min(3, meta["max_seats"]), sizes=[(80, 24), (140, 40)],
                           seconds=20, script=None, seed=7, out=out,
                           ai=1 if meta["max_seats"] > 3 and r.meta.get("multiplayer") else 0, clock=3)
    except Exception as err:                          # the sim itself fell over: report it, don't crash the check
        r.add(ERROR, rule, "Shared table", f"table_sim couldn't run it: {type(err).__name__}: {err}")
        return
    if ok:
        r.add(OK, rule, "Shared table", f"up to {meta['max_seats']} seats; a 20 s table_sim with joins, a leave, "
                                        "a drop and a resize found no problems")
    else:
        bad = [ln.strip()[2:] for ln in out.getvalue().splitlines() if ln.strip().startswith("✖")]
        r.add(ERROR, rule, "Shared table", "table_sim: " + "; ".join(bad[:3]) +
              f" (run python -m casino.table_sim {r.path} --show to see it)")


def _check_render_view(r: Report) -> None:
    fn = getattr(r.module, "render_view", None)
    if fn is None:
        return
    rule = "§3.9"
    try:
        params = list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        params = []
    if len(params) < 3:
        r.add(ERROR, rule, "render_view", "render_view must take (view, width, height)")
        return
    if not r.meta.get("multiplayer"):
        r.add(WARN, rule, "render_view", "render_view is only used for games that declare multiplayer")
    sample = r.path / SAMPLE_VIEWS
    if not sample.exists():
        r.add(ERROR, rule, "render_view",
              f"no {SAMPLE_VIEWS}: save views with `game_review.py --remote 2 --views {SAMPLE_VIEWS}` and keep "
              "a few of each phase, so the check can draw them")
        return
    try:
        records = load_views(sample)
    except (OSError, ValueError) as err:
        r.add(ERROR, rule, "render_view", f"{SAMPLE_VIEWS} isn't JSON lines: {err}")
        return
    if not records:
        r.add(ERROR, rule, "render_view", f"{SAMPLE_VIEWS} is empty")
        return
    problems = check_render(fn, records)
    for p in problems[:8]:
        r.add(ERROR, rule, "render_view", p)
    if len(problems) > 8:
        r.add(ERROR, rule, "render_view", f"…and {len(problems) - 8} more")
    if not problems:
        r.add(OK, rule, "render_view", f"draws all {len(records)} sample views at 80x17 and 140x33")


#== §3.8 trophies ==#

TROPHY_ID = re.compile(r"^[a-z][a-z0-9_]{1,23}$")
MAX_TROPHIES = 16


def check_trophies(trophies) -> List[str]:
    if not isinstance(trophies, list) or not trophies:
        return ['"trophies" must be a non-empty list of {"id", "name", "desc"}']
    problems, seen = [], set()
    if len(trophies) > MAX_TROPHIES:
        problems.append(f"at most {MAX_TROPHIES} trophies (got {len(trophies)})")
    for i, t in enumerate(trophies):
        if not isinstance(t, dict):
            problems.append(f"trophy {i + 1} isn't a dict")
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or not TROPHY_ID.match(tid):
            problems.append(f"trophy {i + 1}: id {tid!r} must be 2-24 chars of a-z, 0-9 and _, starting with a letter")
        elif tid in seen:
            problems.append(f"trophy id {tid!r} is used twice")
        seen.add(tid)
        name, desc = t.get("name"), t.get("desc")
        if not isinstance(name, str) or not 1 <= len(name) <= 24:
            problems.append(f"trophy {tid!r}: name must be 1-24 characters")
        if not isinstance(desc, str) or not 1 <= len(desc) <= 64:
            problems.append(f"trophy {tid!r}: desc must be 1-64 characters")
        if "secret" in t and not isinstance(t["secret"], bool):
            problems.append(f"trophy {tid!r}: secret must be true or false")
        extra = set(t) - {"id", "name", "desc", "secret"}
        if extra:
            problems.append(f"trophy {tid!r}: unknown keys {sorted(extra)}")
    return problems


def _check_trophies(r: Report, takes_table: bool) -> None:
    if "trophies" not in r.meta:
        return
    problems = check_trophies(r.meta["trophies"])
    for p in problems:
        r.add(ERROR, "§3.8", "Trophies", p)
    if not takes_table:
        r.add(ERROR, "§3.8", "Trophies", "run() needs a `table` parameter to see table['casino']['features'] "
                                            "before returning trophies")
    if not problems:
        r.add(OK, "§3.8", "Trophies", f"{len(r.meta['trophies'])} declared")


def _check_git(r: Report) -> None:
    version = r.meta.get("version")
    if not isinstance(version, str) or not SEMVER_RE.match(version):
        return
    try:
        top = _git(r.path, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.TimeoutExpired):
        r.add(OK, "§2.1", "Git tag", "git not available; tag checks skipped")
        return
    if top.returncode or Path(top.stdout.strip()).resolve() != r.path.resolve():
        r.add(OK, "§2.1", "Git tag", "plain folder (not its own git repo); tag checks skipped")
        return

    want = f"v{version}"
    at_head = _git(r.path, "tag", "--points-at", "HEAD").stdout.split()
    version_tags = [t for t in at_head if VERSION_TAG_RE.match(t)]
    if want in at_head:
        r.add(OK, "§2.1", "Git tag", f"HEAD is tagged {want}")
    elif version_tags:
        r.add(ERROR, "§2.1", "Git tag", f"HEAD is tagged {', '.join(version_tags)} but PLUGIN_META says {version}")
    elif _git(r.path, "rev-parse", "-q", "--verify", f"refs/tags/{want}").returncode == 0:
        r.add(ERROR, "§2.1", "Git tag", f"{want} is a different commit; bump the version, or check out {want}")
    else:
        r.add(WARN, "§2.1", "Git tag", f"this release isn't tagged; run: git tag -a {want} -m \"{r.meta.get('name', r.key)} {version}\"")

    if _git(r.path, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        r.add(WARN, "§2.1", "Clean tree", "uncommitted changes; this build doesn't match a release")


def _check_files(r: Report) -> None:
    for name, rule, why in (("requirements.txt", "§4.5", "list the game's dependencies"),
                            ("CHANGELOG.md", "§2.1", "one entry per version")):
        if (r.path / name).exists():
            r.add(OK, rule, name, "present")
        else:
            r.add(WARN, rule, name, f"missing ({why})")


def _check_source_exits(r: Report) -> None:
    '''Exit calls anywhere else in the game. Only warnings: we can't prove they're reachable from run().'''
    hits = []
    for path in sorted(r.path.rglob("*.py")):
        rel = path.relative_to(r.path)
        if rel.name == "plugin.py" and len(rel.parts) == 1:
            continue
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        try:
            tree = ast.parse(path.read_text(errors="ignore"))
        except SyntaxError:
            continue
        hits += [(rel, line, text) for line, text in _exit_calls(tree)]
        if len(hits) > 20:
            break
    for rel, line, text in hits[:8]:
        r.add(WARN, "§3.2", "Exits in game code", f"{rel}:{line} calls {text}; make sure run() can't reach it")
    if len(hits) > 8:
        r.add(WARN, "§3.2", "Exits in game code", f"… and {len(hits) - 8} more")
    if not hits:
        r.add(OK, "§3.2", "Exits in game code", "no exit calls outside __main__ blocks")


def check_plugin(path: Path, key: Optional[str] = None, taken: Optional[Dict[str, str]] = None,
                 deep: bool = False) -> Report:
    '''
    Run the compliance checks on one game folder.
      key:   the plugin key it will be installed as (default: the folder name)
      taken: module name -> plugin key, for modules already provided by other plugins
      deep:  also run slower, warning-only checks (used by the dev CLI, skipped at startup)
    '''
    path = Path(path)
    r = Report(key=key or path.name, path=path, deep=deep)
    if _check_structure(r) is None:
        return r
    _check_modules(r, taken or {})
    _check_import(r, f"plugins.{r.key}.plugin")
    if r.module is not None:
        _check_meta(r)
        _check_run(r)
        _check_git(r)
    else:
        r.add(WARN, "§3", "Skipped", "PLUGIN_META, run() and git checks need plugin.py to import; fix that first")
    if deep:
        _check_files(r)
        _check_source_exits(r)
    return r
