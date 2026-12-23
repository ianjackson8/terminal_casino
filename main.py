#!/usr/bin/env python3
"""
Terminal Casino
Author: Ian Jackson
"""

import json
import sys
import time
from pathlib import Path

from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from casino import __version__
from casino.bundle import ensure_games, load_lock, needed
from casino import achievements, bar, loanshark
from casino.carousel import Lobby
from casino.loader import discover_plugins
from casino.pages import intro_page, settings_page, stats_page
from casino.profiles import Profile, ProfileStore
from casino.session import Player
from casino.tables import build_tables, open_tables
from casino.table_server import TableServer
from casino.tui import WAKE, esc, make_ui, money, net_text

ROOT = Path(__file__).parent
SETTINGS_FILE = ROOT / "game_settings.json"
PLUGINS_DIR = ROOT / "plugins"
PROFILES_DIR = ROOT / "profiles"
RUN_DIR = ROOT / "run"
DEFAULTS = {
    "init_balance": 100.0,
    "autosave": True,
    "allow_rebuy": True,        # the loan shark offers a loan when you can't afford any table
    "loan_amount": 500,
    "loan_rounds": 10,          # rounds (table visits) until the loan is due
    "auto_approve_agents": False,   # let returning AI players sit down without asking (docs/MULTIPLAYER.md)
    "enabled_plugins": [],      # optional game order in the lobby; empty = discovery order
    "tables": [],               # extra tables per game (stakes + rules); see docs/GAME_SPEC.md §6
    "disabled_tables": [],      # table ids hidden from the lobby (toggled in Settings)
}


#== Settings ==#

def load_settings() -> dict:
    try:
        with open(SETTINGS_FILE) as f:
            settings = {**DEFAULTS, **json.load(f)}
        # pre-tables configs hid whole games; a game's default table id is its plugin key
        legacy = settings.pop("disabled_plugins", None) or []
        settings["disabled_tables"] = sorted(set(settings.get("disabled_tables") or []) | set(legacy))
        settings.pop("plugin_overrides", None)      # removed in 1.0: table rules replaced it
        return settings
    except FileNotFoundError:
        return dict(DEFAULTS)
    except json.JSONDecodeError as e:
        print(f"Invalid game_settings.json: {e}")
        sys.exit(1)


def save_settings(settings: dict) -> None:
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f, indent=4)
        f.write("\n")


def ordered_plugins(all_plugins: list, settings: dict) -> list:
    '''Installed games, with enabled_plugins (if set) first in that order; new games follow.'''
    order = settings.get("enabled_plugins") or []
    return sorted(all_plugins, key=lambda p: order.index(p.key) if p.key in order else len(order))


def load_tables(all_plugins: list, settings: dict, log=None) -> list:
    '''Every valid table (open or not), grouped by game.'''
    return build_tables(ordered_plugins(all_plugins, settings), settings, log)


#== Profiles ==#

def sign_in(ui, store: ProfileStore, settings: dict) -> Player:
    while True:
        name = ui.ask("[bold]Your name[/] ([grey62]Enter to take a seat[/])").strip()
        if not name:
            ui.error("Name cannot be empty.")
            continue
        if len(name) > 24:
            ui.error("Keep it to 24 characters or fewer.")
            continue
        try:
            profile = store.load(name)
        except ValueError as err:
            moved = store.quarantine(name)
            ui.log(f"[yellow]Couldn't read the saved profile for {esc(name)} — moved it to {esc(moved.name)}.[/]")
            ui.error(str(err))
            profile = None
        if profile is not None and profile.is_agent:
            ui.error(f"{profile.name} is an AI player's profile. Pick another name.")
            continue
        if profile is not None:
            ui.log(f"Welcome back, [bold]{esc(profile.name)}[/]. Your balance is [green]{money(profile.balance)}[/].")
            return Player(profile, returning=True)
        buy_in = float(settings["init_balance"])
        profile = Profile(name=name, balance=buy_in, bought_in=buy_in)
        ui.log(f"Welcome, [bold]{esc(name)}[/]. New profile — you buy in for [green]{money(buy_in)}[/].")
        return Player(profile)


def save_player(ui, store: ProfileStore, player: Player, quiet: bool = False) -> bool:
    try:
        store.save(player.profile)
    except OSError as err:
        ui.error(f"Couldn't save your profile: {err}")
        return False
    player.mark_saved()
    if not quiet:
        ui.log(f"[green]Saved[/] {esc(player.name)}'s profile.")
    ui.refresh()
    return True


#== Lobby ==#

def summary_table(player: Player) -> Table:
    table = Table.grid(padding=(0, 3))
    table.add_column(style="bold cyan", no_wrap=True)
    table.add_column()
    table.add_row("Player", Text(player.name, "bold"))
    table.add_row("Sat down with", money(player.starting_balance))
    table.add_row("Leaving with", Text(money(player.balance), "bold green"))
    table.add_row("This visit", net_text(player.net))
    table.add_row("Lifetime", net_text(player.profile.net))
    if player.profile.loan:
        table.add_row("Owe Vinnie", Text(money(player.profile.debt), "bold red"))
    for game, count in player.games_played.items():
        table.add_row("", Text.assemble((game, "bold"), (f"  ×{count}", "grey62")))
    return table


def run_table(ui, table, player: Player, server: TableServer = None) -> bool:
    '''Hand the terminal to a game at one of its tables, then take it back with the new balance.'''
    plugin = table.plugin
    balance_before = player.balance
    started = time.monotonic()
    remote = server.attach(table) if server is not None else None
    ui.stop()
    error = None
    trophies = []
    try:
        kwargs = {"table": table.to_run_arg()} if plugin.accepts_table else {}
        if remote is not None:
            kwargs["remote"] = remote            # AI players at this table (GAME_SPEC §3.6)
        result = plugin.run(player.name, player.balance, **kwargs)
        balance, trophies = achievements.split_result(result)
        player.balance = max(0.0, balance)
    except (KeyboardInterrupt, EOFError):
        player.balance = balance_before
        error = "interrupted"
    except Exception as err:
        player.balance = balance_before
        error = err
    finally:
        if server is not None:
            server.detach()
        ui.start()

    label = table.label
    if error == "interrupted":
        ui.log(f"[grey62]Left {esc(label)} with Ctrl-C — balance rolled back.[/]")
        return False
    if error is not None:
        ui.log(f"[red]{esc(label)} crashed: {esc(error)}[/]")
        ui.error(f"Error in {label} — balance restored to {money(balance_before)}.")
        return False

    player.record_game(label, balance_before, time.monotonic() - started, game=plugin.name)
    achievements.check_game(ui, player, plugin, table.min_bet, player.balance - balance_before)
    for t in achievements.award_game(player.profile, plugin, trophies, log=ui.log):
        ui.log(f"[bold gold1]★ {esc(plugin.name)} trophy:[/] [bold]{esc(t['name'])}[/] [grey62]— {esc(t['desc'])}[/]")
        player.dirty = True
    delta = player.balance - balance_before
    if delta > 0:
        ui.log(f"[bold]{esc(label)}[/]: won [green]{money(delta)}[/]")
    elif delta < 0:
        ui.log(f"[bold]{esc(label)}[/]: lost [red]{money(-delta)}[/]")
    else:
        ui.log(f"[bold]{esc(label)}[/]: broke even")
    return True


def can_rebuy(player: Player, tables: list, settings: dict) -> bool:
    '''The loan shark only shows up when the player can't afford any open table.'''
    if not settings.get("allow_rebuy", True):
        return False
    cheapest = min((t.min_bet for t in tables), default=1.0)
    return player.balance < max(cheapest, 0.01)


def lobby_options(lobby, rebuy: bool, autosave: bool, in_debt: bool = False) -> list:
    options = []
    if len(lobby.games) > 1:
        options += [(("left", "h"), "left", ""), (("right", "l"), "right", "Game")]
    if len(lobby.game_tables) > 1:
        options += [(("up", "k"), "up", ""), (("down", "j"), "down", "Table")]
    if lobby.games:
        options.append((("enter", " "), "play", "Play"))
        last = min(len(lobby.game_tables), 9)
        options += [(str(i), str(i), None) for i in range(1, last + 1)]       # hidden: table by number
    if rebuy:
        options.append(("r", "rebuy", "Loan shark"))
    if in_debt:
        options.append(("p", "pay", "Pay Vinnie"))
    options += [("b", "bar", "Bar"), ("s", "stats", "Stats"), ("g", "settings", "Settings"), ("?", "help", None)]
    if not autosave:
        options.append(("w", "save", "Save"))
    options.append((("q", "esc"), "quit", "Cash out"))
    return options


def approve_joins(ui, server: TableServer) -> None:
    '''Ask the host about each player (AI or a friend) waiting to sit down.'''
    for agent in server.pending():
        who = "a new player" if agent.new else f"back again with {money(agent.profile.balance)}"
        colour = "magenta" if agent.kind == "ai" else "cyan"
        answer = ui.choose(f"[bold {colour}]{esc(agent.label)}[/] — {who} — wants to join you at "
                           f"[bold]{esc(server.table_name(agent.table_id))}[/].",
                           [("y", "y", "Let them sit"), (("n", "esc"), "n", "Not now")])
        server.approve(agent, answer == "y")
        ui.log(f"[{colour}]{esc(agent.label)}[/] " + ("can sit down with you." if answer == "y" else "was turned away."))


def lobby_loop(ui, all_plugins: list, settings: dict, store: ProfileStore, player: Player,
               server: TableServer = None) -> None:
    lobby = ui.lobby = Lobby(open_tables(load_tables(all_plugins, settings), settings))
    all_games = [p.name for p in all_plugins]
    achieve = lambda **event: achievements.check(ui, player, all_games=all_games, **event)   # noqa: E731

    # arriving: first-timers get the tour, Vinnie waits by the door for anyone who owes him
    if not player.profile.intro_seen:
        intro_page(ui, player, settings)
        player.profile.intro_seen = True
        player.dirty = True
    if player.sobered_up:
        ui.log("[grey62]You slept off last night's drinks. Luck's back to even.[/]")
    loanshark.greet(ui, player)
    achieve(kind="arrive")

    while True:
        tables = lobby.tables
        autosave = bool(settings.get("autosave", True))
        ui.autosave = autosave
        if autosave and player.dirty:
            save_player(ui, store, player, quiet=True)
        rebuy = can_rebuy(player, tables, settings)
        in_debt = player.profile.loan is not None and player.balance > 0
        if server is not None and server.pending():
            approve_joins(ui, server)
            continue
        action = ui.choose("[bold red]Out of chips[/]" if rebuy else "[bold]Lobby[/]",
                           lobby_options(lobby, rebuy, autosave, in_debt),
                           wake=(lambda: bool(server.pending())) if server is not None else None)
        if action == WAKE:
            continue

        if action in ("left", "right"):
            step = -1 if action == "left" else 1
            if lobby.move_game(step):
                ui.slide_lobby(step)
        elif action in ("up", "down"):
            lobby.move_table(-1 if action == "up" else 1)
        elif action == "stats":
            stats_page(ui, player, others=store.all(), plugins=ordered_plugins(all_plugins, settings))
        elif action == "help":
            intro_page(ui, player, settings)
        elif action == "bar":
            bar.visit(ui, player, on_drink=lambda cut_off: achieve(kind="drink", cut_off=cut_off,
                                                                    luck=bar.luck(player.profile)))
        elif action == "settings":
            if settings_page(ui, settings, ordered_plugins(all_plugins, settings), store, current=player.name):
                save_settings(settings)
                lobby.set_tables(open_tables(load_tables(all_plugins, settings, log=log_to(ui)), settings))
                ui.log("[green]Settings saved.[/]")
                if server is not None and (server.guest_addr is None or
                                           (server.guest_addr[0] != "127.0.0.1") != bool(settings.get("lan_enabled")) or
                                           server.guest_addr[1] != int(settings.get("lan_port") or 47100)):
                    announce_guests(ui, server)
        elif action == "save":
            save_player(ui, store, player)
        elif action == "rebuy":
            loanshark.offer_loan(ui, player, settings)
            achieve(kind="borrowed")
        elif action == "pay":
            loanshark.pay(ui, player)
        elif action == "quit":
            if ui.choose("Cash out and leave the casino?", [("y", "y", "Cash out"), ("n", "n", "Stay")]) != "y":
                continue
            if player.dirty and not autosave:
                answer = ui.choose("Save your profile before leaving?",
                                   [("y", "y", "Save"), ("n", "n", "Don't save"), ("esc", "c", "Cancel")], default="y")
                if answer == "c":
                    continue
                if answer == "y" and not save_player(ui, store, player):
                    continue
            loanshark.farewell(ui, player)
            return
        elif action == "play" or action.isdigit():
            if action != "play" and not lobby.pick_table(int(action) - 1):
                continue
            table = lobby.table
            if table is None:
                continue
            if player.balance < table.min_bet:
                ui.error(f"{table.label} needs at least {money(table.min_bet)} — you have {money(player.balance)}.")
                continue
            before = player.balance
            if run_table(ui, table, player, server):
                delta = player.balance - before
                bar.after_round(ui, player, delta)
                achieve(kind="round", delta=delta, before=before, min_bet=table.min_bet)
                loanshark.after_round(ui, player, settings, delta)
                achieve(kind="after_vinnie")


#== Main ==#

def start_table_server(ui, store: ProfileStore, settings: dict, player: Player):
    '''Let AI players join through casino_mcp.py (docs/MULTIPLAYER.md). The casino works without it.'''
    server = TableServer(store, settings, tables=lambda: ui.lobby.tables if ui.lobby is not None else [],
                         run_dir=RUN_DIR, log=ui.log, wake=ui.refresh)
    server.host = player.name
    try:
        server.start()
    except OSError as err:
        ui.log(f"[yellow]AI players can't join this visit: {esc(err)}[/]")
        return None

    def where(agent) -> str:
        table = server.table_name(agent.table_id)
        text = {"pending": "asking to join", "approved": f"waiting at {table}", "seated": f"at {table}"}[agent.status]
        return text if agent.connected else text + " · offline"

    ui.ai_players = lambda: [(a.label, a.profile.balance, where(a)) for a in server.players()]
    ui.guest_line = server.guest_line
    announce_guests(ui, server)
    return server


def announce_guests(ui, server: TableServer) -> None:
    '''(Re)start the listener for friends (--join) and say where it is.'''
    addr = server.start_guests()
    if addr is None:
        return
    if addr[0] == "127.0.0.1":
        ui.log(f"[grey62]Friends can join from another terminal on this computer: "
               f"python main.py --join · code {esc(server.guest_line().split('code ')[1])}. "
               "Turn on 'Friends on network' in Settings (G) for other computers.[/]")
    else:
        ui.log(f"[cyan]Friends can join:[/] python main.py --join {esc(server.guest_line().replace(' · code ', ' '))}")


def log_to(ui):
    colour = {"error": "red", "warn": "yellow", "info": "green"}
    return lambda level, msg: ui.log(f"[{colour.get(level, 'yellow')}]{esc(msg)}[/]")


def main() -> None:
    if any(arg in ("--version", "-V") for arg in sys.argv[1:]):
        print(f"Terminal Casino {__version__}")
        return
    if "--join" in sys.argv[1:]:
        from casino import guest            # a friend's terminal: play at someone else's casino
        args = sys.argv[sys.argv.index("--join") + 1:]
        sys.exit(guest.main(args))
    settings = load_settings()
    store = ProfileStore(PROFILES_DIR)
    ui = make_ui()
    player = server = None
    try:
        ui.start()
        # games travel with the release: install any this version is missing (first launch of a clone)
        if needed(load_lock(), PLUGINS_DIR):
            ui.splash_info = "Installing games…"
            ui.refresh()
            ensure_games(__version__, log=log_to(ui), plugins_dir=PLUGINS_DIR)
        all_plugins = discover_plugins(PLUGINS_DIR, log=log_to(ui))
        n = len(open_tables(load_tables(all_plugins, settings, log=log_to(ui)), settings))
        ui.splash_info = (f"New players buy in for [bold]{money(settings['init_balance'])}[/]  ·  "
                          f"{n} table{'s' if n != 1 else ''} open")
        ui.regulars = store.all()
        player = sign_in(ui, store, settings)
        ui.player = player
        server = start_table_server(ui, store, settings, player)
        lobby_loop(ui, all_plugins, settings, store, player, server)
    except (KeyboardInterrupt, EOFError):
        if player is not None and settings.get("autosave", True) and player.dirty:
            save_player(ui, store, player, quiet=True)
    finally:
        if server is not None:
            server.stop()
        ui.stop()

    if player is not None:
        ui.print_after(Text("\n  Session Summary", "bold gold1"))
        ui.print_after(Padding(summary_table(player), (1, 2)))
        if player.dirty:
            ui.print_after(Text("  Profile not saved — this visit wasn't kept.", "yellow"))
        else:
            ui.print_after(Text("  Profile saved.", "green"))
        ui.print_after(Text(f"\n  Thanks for playing, {player.name}! Come back soon.\n"))


if __name__ == "__main__":
    main()
