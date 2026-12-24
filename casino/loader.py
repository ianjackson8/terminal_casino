'''
Plugin discovery. Every game folder under plugins/ is run through the compliance checks
(casino.compliance); a game with any compliance error is not loaded.

Author: Ian Jackson
'''

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from casino.compliance import accepts_remote, accepts_table, check_plugin

# log(level, message) with level "error" (game blocked) or "warn" (loaded, with warnings)
LogFn = Callable[[str, str], None]


@dataclass
class Plugin:
    key: str
    name: str
    description: str
    min_bet: float
    run: Callable
    version: str = ""
    path: Path = None
    warnings: List[str] = field(default_factory=list)
    rules: dict = field(default_factory=dict)      # PLUGIN_META["rules"]: table rules the game accepts
    accepts_table: bool = False                     # run() takes a `table` argument
    multiplayer: Optional[dict] = None              # PLUGIN_META["multiplayer"] (GAME_SPEC §3.6)
    accepts_remote: bool = False                    # run() takes a `remote` argument
    remote_capacity: Optional[Callable] = None      # optional remote_capacity(table) -> int (GAME_SPEC §3.6)
    options: dict = field(default_factory=dict)     # PLUGIN_META["options"]: the game's own options (§3.7)
    preview: Optional[Callable] = None              # optional preview_option(name, value, width) (§3.7)
    trophies: list = field(default_factory=list)    # PLUGIN_META["trophies"]: the game's own trophies (§3.8)
    render_view: Optional[Callable] = None          # optional render_view(view, width, height) (§3.9)
    shared: Optional[dict] = None                   # PLUGIN_META["shared"] (2.0, GAME_SPEC §3.10)
    run_shared: Optional[Callable] = None           # run_shared(table, house): a shared table (§3.10)


@dataclass
class Blocked:
    key: str
    errors: List[str]


def _default_log(level: str, message: str) -> None:
    print(f"  [loader] {message}")


def discover_plugins(plugins_dir: Path, log: LogFn = _default_log, blocked: List[Blocked] = None) -> List[Plugin]:
    '''
    Scan plugins_dir for game folders, check each one, and return the compliant ones in
    folder-name order. Non-compliant games are logged and, if `blocked` is given, appended to it.
    '''
    found: List[Plugin] = []
    taken: Dict[str, str] = {}     # module name -> plugin key, to catch collisions between games

    if not plugins_dir.exists():
        return found
    for subdir in sorted(plugins_dir.iterdir()):
        if not subdir.is_dir() or subdir.name.startswith((".", "_")):
            continue
        key = subdir.name
        report = check_plugin(subdir, key=key, taken=taken)
        if not report.ok:
            errors = [f"{e.check}: {e.message}" for e in report.errors]
            more = f" (+{len(errors) - 1} more)" if len(errors) > 1 else ""
            log("error", f"Blocked '{key}': {errors[0]}{more}. Run: python -m casino.check {key}")
            if blocked is not None:
                blocked.append(Blocked(key, errors))
            continue

        for mod in report.modules:
            taken.setdefault(mod, key)
        meta = report.meta
        warnings = [f"{w.check}: {w.message}" for w in report.warnings]
        if warnings:
            log("warn", f"{meta['name']} v{meta['version']} loaded with {len(warnings)} warning"
                        f"{'s' if len(warnings) != 1 else ''}. Run: python -m casino.check {key}")
        found.append(Plugin(
            key=key,
            name=meta["name"],
            description=meta["description"],
            min_bet=float(meta["min_bet"]),
            run=report.module.run,
            version=meta["version"],
            path=subdir,
            warnings=warnings,
            rules=meta.get("rules") or {},
            accepts_table=accepts_table(report.module.run),
            multiplayer=meta.get("multiplayer"),
            accepts_remote=accepts_remote(report.module.run),
            remote_capacity=getattr(report.module, "remote_capacity", None),
            options=meta.get("options") or {},
            preview=getattr(report.module, "preview_option", None),
            trophies=list(meta.get("trophies") or []),
            render_view=getattr(report.module, "render_view", None),
            shared=meta.get("shared") if callable(getattr(report.module, "run_shared", None)) else None,
            run_shared=getattr(report.module, "run_shared", None) if meta.get("shared") else None,
        ))
    return found
