#!/usr/bin/env python3
"""
Terminal Casino
Author: Ian Jackson
"""

import json
import math
import os
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from casino import __version__
from casino.bundle import ensure_games, load_lock, needed
from casino import achievements, appearance, bar, chat, loanshark
from casino.carousel import Lobby
from casino.loader import discover_plugins
from casino.pages import intro_page, settings_page, stats_page
from casino.profiles import Profile, ProfileStore
from casino.session import Player
from casino.tables import build_tables, open_tables
from casino.house_client import HouseError, HouseLink, interrupt_self, start_house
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


def load_tables(all_plugins: list, settings: dict, log=None, player=None) -> list:
    '''Every valid table (open or not), grouped by game. A player's own game options (2.0) go on top.'''
    return build_tables(ordered_plugins(all_plugins, settings), with_options(settings, player), log)


def with_options(settings: dict, player) -> dict:
    mine = getattr(getattr(player, "profile", None), "game_options", None) or {}
    if not mine:
        return settings
    merged = {k: dict(v) for k, v in (settings.get("game_options") or {}).items()}
    for key, values in mine.items():
        merged.setdefault(key, {}).update(values)
    return {**settings, "game_options": merged}


#== Profiles ==#

def sign_in(ui, store: ProfileStore, settings: dict, house: HouseLink = None, friend: bool = False) -> Player:
    tries = 0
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
        if friend and profile is not None and not profile.pin and not profile.remote:
            ui.error(f"{profile.name} is a profile from the host's computer. Pick another name.")
            continue
        if friend and profile is not None and profile.pin:
            if not profile.check_pin(ui.ask(f"[bold]PIN[/] for {esc(profile.name)}", secret=True)):
                tries += 1
                if tries >= 3:
                    raise EOFError("too many wrong PINs")
                ui.error("That PIN isn't right.")
                continue
        if house is not None:
            why, can_take = house.claim(profile.name if profile is not None else name)
            if why and can_take and ui.choose(
                    f"{esc(why)} from a connection that dropped. Pick up where you left off?",
                    [("y", "y", "Take over that session"), (("n", "esc"), "n", "Pick another name")]) == "y":
                why, _ = house.claim(profile.name if profile is not None else name, takeover=True)
                if not why and profile is not None:
                    profile = store.load(profile.name) or profile     # as the old session just saved it
            if why:
                ui.error(f"{why}. Pick another name.")
                continue
        if profile is not None:
            ui.log(f"Welcome back, [bold]{esc(profile.name)}[/]. Your balance is [green]{money(profile.balance)}[/].")
            return Player(profile, returning=True)
        buy_in = float(settings["init_balance"])
        profile = Profile(name=name, balance=buy_in, bought_in=buy_in, remote=friend)
        if friend:
            pin = ui.ask("[bold]Set a 4-digit PIN[/] so nobody else can play as you ([grey62]Enter to skip[/])", secret=True)
            while pin and not (len(pin) == 4 and pin.isdigit()):
                ui.error("A PIN is 4 digits.")
                pin = ui.ask("[bold]Set a 4-digit PIN[/] ([grey62]Enter to skip[/])", secret=True)
            profile.set_pin(pin or None)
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


def run_table(ui, table, player: Player, server: TableServer = None, house: HouseLink = None) -> bool:
    '''Hand the terminal to a game at one of its tables, then take it back with the new balance.'''
    plugin = table.plugin
    if house is not None:
        house.where(f"playing {table.label}", table.id)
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
        with chat_over_game(ui, keys=True):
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
        if house is not None:
            house.where("in the lobby")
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


LEAVE_WAIT_S = 630     # after Ctrl-C, wait this long for the House to stand us up: it holds a seat whose round is
                       # still in play for up to casino.shared.HOLD_MAX_S (600 s); a second Ctrl-C walks away (#15)


def run_shared_table(ui, table, player: Player, house: HouseLink) -> bool:
    '''Sit at a shared table (2.0, GAME_SPEC §3.10): the House runs the game; this terminal becomes this
    seat's screen. Each round's result lands in the wallet as it's settled. Ctrl-C asks to leave; a
    second Ctrl-C walks away (an unsettled round is lost).'''
    import select
    import shutil
    import signal
    import termios
    import tty
    plugin = table.plugin
    size = shutil.get_terminal_size((80, 24))
    try:
        options = (table.to_run_arg().get("options") or {})          # the table's, with this player's on top
        link = house.sit(table.id, player.name, player.balance, (size.columns, size.lines), options=options)
    except (HouseError, OSError) as err:
        ui.error(f"Couldn't sit at {table.label}: {err}")
        return False
    balance_before, started = player.balance, time.monotonic()
    trophies, reason, leave_asked = [], None, None
    ui.stop()
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    tty.setcbreak(fd, termios.TCSADRAIN)
    resized = [False]
    old_winch = signal.signal(signal.SIGWINCH, lambda *_: resized.__setitem__(0, True))
    out = sys.stdout.buffer
    over = chat_over_game(ui)
    over.__enter__()
    room = getattr(ui, "chat", None)
    try:
        while reason is None:
            try:
                if resized[0]:
                    resized[0] = False
                    s = shutil.get_terminal_size((80, 24))
                    link.send(b"r", json.dumps({"cols": s.columns, "rows": s.lines}).encode())
                if leave_asked and time.monotonic() - leave_asked > LEAVE_WAIT_S:   # the House never answered
                    reason = "walked away"
                    break
                ready, _, _ = select.select([link.sock, fd], [], [], 0.25)
                if fd in ready:
                    data = os.read(fd, 1024)
                    if data and room is not None:
                        data = room.filter_keys(data)
                    if data:
                        link.send(b"k", data)
                if link.sock in ready:
                    for kind, payload in link.frames():
                        if kind == b"o":
                            out.write(payload)
                            out.flush()
                            continue
                        msg = json.loads(payload)
                        if "balance" in msg:
                            player.balance = max(0.0, float(msg["balance"]))
                            player.dirty = True
                        if msg.get("award"):
                            trophies += msg["award"]
                        if "release" in msg:
                            reason = msg["release"]
                    if link.closed and reason is None:
                        reason = "lost the table"
            except InterruptedError:
                continue
            except KeyboardInterrupt:
                if leave_asked is None:
                    leave_asked = time.monotonic()
                    try:
                        link.send(b"j", b'{"leave": true}')
                    except OSError:
                        reason = "lost the table"
                else:
                    reason = "walked away"
    finally:
        over.__exit__(None, None, None)
        signal.signal(signal.SIGWINCH, old_winch)
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        link.close()
        out.write(b"\x1b[0m\x1b[?25h\x1b[?1049l")      # in case the game left its screen up
        out.flush()
        house.where("in the lobby")
        ui.start()

    player.record_game(table.label, balance_before, time.monotonic() - started, game=plugin.name)
    achievements.check_game(ui, player, plugin, table.min_bet, player.balance - balance_before)
    for t in achievements.award_game(player.profile, plugin, trophies, log=ui.log):
        ui.log(f"[bold gold1]★ {esc(plugin.name)} trophy:[/] [bold]{esc(t['name'])}[/] [grey62]— {esc(t['desc'])}[/]")
        player.dirty = True
    delta = player.balance - balance_before
    verb = f"won [green]{money(delta)}[/]" if delta > 0 else f"lost [red]{money(-delta)}[/]" if delta < 0 else "broke even"
    ui.log(f"[bold]{esc(table.label)}[/]: {verb}" + (f" [grey62]({esc(reason)})[/]" if reason not in (None, "left the table") else ""))
    return True


def can_rebuy(player: Player, tables: list, settings: dict) -> bool:
    '''The loan shark only shows up when the player can't afford any open table.'''
    if not settings.get("allow_rebuy", True):
        return False
    cheapest = min((t.min_bet for t in tables), default=1.0)
    return player.balance < max(cheapest, 0.01)


def lobby_options(lobby, rebuy: bool, autosave: bool, in_debt: bool = False, chat: bool = False,
                  give: bool = False) -> list:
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
    if give:
        options.append(("$", "give", "Send money"))
    if chat:
        options.append(("`", "chat", "Chat"))        # the UI's key reader handles it (casino/chat.py)
    if not autosave:
        options.append(("w", "save", "Save"))
    options.append((("q", "esc"), "quit", "Cash out"))
    return options


def approve_joins(ui, house: HouseLink) -> None:
    '''Ask the host about each Claude player waiting to sit down (friends never wait: the code is the invite).'''
    for agent in list(house.pending):
        who = "a new player" if agent["new"] else f"back again with {money(agent['balance'])}"
        answer = ui.choose(f"[bold magenta]{esc(agent['label'])}[/] — {who} — wants to join "
                           f"[bold]{esc(agent['table'])}[/].",
                           [("y", "y", "Let them sit"), (("n", "esc"), "n", "Not now")])
        house.approve(agent["id"], answer == "y")
        house.pending = [p for p in house.pending if p["id"] != agent["id"]]
        ui.log(f"[magenta]{esc(agent['label'])}[/] " + ("can sit down." if answer == "y" else "was turned away."))


def lobby_loop(ui, all_plugins: list, settings: dict, store: ProfileStore, player: Player,
               server: TableServer = None, house: HouseLink = None, friend: bool = False) -> None:
    lobby = ui.lobby = Lobby(open_tables(load_tables(all_plugins, settings, player=player), settings))
    if house is not None:
        lobby.occupants = lambda table_id: [p["name"] for p in house.others() if p.get("table_id") == table_id]
        lobby.seats = lambda table_id: house.tables.get(table_id)
        lobby.playing = lambda table_id: sum(1 for p in house.people if p.get("table_id") == table_id)
    gifts: list = []                     # (from, amount), added at the next lobby moment (not mid-game)
    if house is not None:
        def got_gift(sender: str, amount: float) -> None:
            gifts.append((sender, amount))
            room = getattr(ui, "chat", None)
            if room is not None:                      # a pop-up even mid-game; the money lands in the lobby
                room.notify({"who": sender, "text": f"sent you {money(amount)} (it's yours in the lobby)",
                             "title": "💸 money", "time": time.time()})
            ui.refresh()
        house.on_gift = got_gift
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
        if house is not None and not friend and house.pending:
            approve_joins(ui, house)
            continue
        while gifts:                                   # money friends sent while we were at a table
            sender, amount = gifts.pop(0)
            player.gift(amount)
            ui.log(f"[bold green]💸 {esc(sender)} sent you {money(amount)}.[/]")
        action = ui.choose("[bold red]Out of chips[/]" if rebuy else "[bold]Lobby[/]",
                           lobby_options(lobby, rebuy, autosave, in_debt, chat=getattr(ui, "chat", None) is not None,
                                         give=house is not None),
                           wake=(lambda: bool(house.pending and not friend) or bool(gifts))
                           if house is not None else None)
        if action == WAKE:
            continue

        if action in ("left", "right"):
            step = -1 if action == "left" else 1
            if lobby.move_game(step):
                ui.slide_lobby(step)
        elif action in ("up", "down"):
            lobby.move_table(-1 if action == "up" else 1)
        elif action == "give":
            send_money(ui, house, player)
        elif action == "stats":
            stats_page(ui, player, others=store.all(), plugins=ordered_plugins(all_plugins, settings))
        elif action == "help":
            intro_page(ui, player, settings)
        elif action == "bar":
            if house is not None:
                house.where("at the bar")
            bar.visit(ui, player, on_drink=lambda cut_off: achieve(kind="drink", cut_off=cut_off,
                                                                    luck=bar.luck(player.profile)))
            if house is not None:
                house.where("in the lobby")
        elif action == "settings" and friend:
            mine = {"game_options": dict(player.profile.game_options), "appearance": player.profile.appearance}
            if settings_page(ui, mine, ordered_plugins(all_plugins, settings), store, current=player.name, friend=True):
                player.profile.game_options = mine.get("game_options") or {}
                player.profile.appearance = mine.get("appearance") or "auto"
                appearance.apply(player.profile.appearance)
                player.dirty = True
                lobby.set_tables(open_tables(load_tables(all_plugins, settings, log=log_to(ui), player=player), settings))
                ui.log("[green]Your game options are saved.[/]")
        elif action == "settings":
            if settings_page(ui, settings, ordered_plugins(all_plugins, settings), store, current=player.name):
                save_settings(settings)
                appearance.apply(settings.get("appearance", "auto"))
                lobby.set_tables(open_tables(load_tables(all_plugins, settings, log=log_to(ui), player=player), settings))
                ui.log("[green]Settings saved.[/]")
                if house is not None:
                    announce_friends(ui, house, reload=True)
        elif action == "save":
            save_player(ui, store, player)
        elif action == "rebuy":
            loanshark.offer_loan(ui, player, settings)
            achieve(kind="borrowed")
        elif action == "pay":
            loanshark.pay(ui, player)
        elif action == "quit":
            others = [p for p in house.others() if p.get("friend")] if house is not None and not friend else []
            if others:
                names = ", ".join(p["name"] for p in others[:3]) + (f" and {len(others) - 3} more" if len(others) > 3 else "")
                answer = ui.choose(f"Cash out? {esc(names)} {'is' if len(others) == 1 else 'are'} still playing.",
                                   [("y", "y", "Cash out (the casino stays open)"),
                                    ("c", "close", "Close the casino for everyone"), ("n", "n", "Stay")])
                if answer == "n":
                    continue
                close_for_all = answer == "close"
            elif ui.choose("Cash out and leave the casino?", [("y", "y", "Cash out"), ("n", "n", "Stay")]) != "y":
                continue
            else:
                close_for_all = False
            if player.dirty and not autosave:
                answer = ui.choose("Save your profile before leaving?",
                                   [("y", "y", "Save"), ("n", "n", "Don't save"), ("esc", "c", "Cancel")], default="y")
                if answer == "c":
                    continue
                if answer == "y" and not save_player(ui, store, player):
                    continue
            loanshark.farewell(ui, player)
            if close_for_all:
                try:
                    house.close_casino()
                except HouseError:
                    pass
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
            shared = table.plugin.shared and house is not None
            if (run_shared_table(ui, table, player, house) if shared else run_table(ui, table, player, server, house)):
                delta = player.balance - before
                bar.after_round(ui, player, delta)
                achieve(kind="round", delta=delta, before=before, min_bet=table.min_bet)
                loanshark.after_round(ui, player, settings, delta)
                achieve(kind="after_vinnie")


#== Main ==#

def show_players(ui, house: HouseLink = None, friend: bool = False) -> None:
    '''The Wallet panel's Players: friends and others at the casino (from the House), then AI players.'''
    def players():
        people = []
        if house is not None:
            for p in house.others():
                where = p.get("where") or ""
                people.append((p["name"], None, where if p.get("online", True) else where + " · offline"))
        return people + ([tuple(a) for a in house.agents] if house is not None else [])
    ui.ai_players = players
    ui.guest_line = (lambda: house.join) if house is not None and not friend else None
    if house is not None:
        house.on_change = ui.refresh


def keep_on_hangup(store: ProfileStore, player: Player, settings: dict, friend: bool) -> None:
    '''The terminal went away (a friend's connection dropped and never came back, so the House ends their
    session; or the host closed the window): save the visit before going, so nothing settled is lost (#5).
    A friend's visit is always kept; the host's follows Autosave.'''
    import signal

    def hung_up(*_):
        if player.dirty and (friend or settings.get("autosave", True)):
            try:
                store.save(player.profile)
            except OSError:
                pass
        os._exit(0)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, hung_up)


def send_money(ui, house: HouseLink, player: Player) -> None:
    '''2.2: give some of your balance to someone else in the casino.'''
    names = sorted({p["name"] for p in house.others() if p.get("name")}, key=str.lower)[:9]
    if not names:
        ui.error("There's nobody else in the casino to send money to.")
        return
    if player.balance <= 0:
        ui.error("You've got nothing to send.")
        return
    options = [(str(i + 1), name, name) for i, name in enumerate(names)] + [(("esc",), "", "Cancel")]
    to = ui.choose("[bold]Send money to[/]", options)
    if not to:
        return
    raw = ui.ask(f"Send {esc(to)} how much? (up to {money(player.balance)})").replace("$", "").replace(",", "").strip()
    try:
        amount = round(float(raw), 2)
        if not math.isfinite(amount):
            raise ValueError(raw)
    except ValueError:
        if raw:
            ui.error("That isn't an amount.")
        return
    if amount <= 0:
        return
    if amount > player.balance:
        ui.error(f"You only have {money(player.balance)}.")
        return
    if ui.choose(f"Send [bold]{money(amount)}[/] to [bold]{esc(to)}[/]?",
                 [("y", True, "Send it"), (("n", "esc"), False, "Cancel")]) is not True:
        return
    why = house.give(to, amount)
    if why:
        ui.error(f"Couldn't send it: {why}")
        return
    player.gift(-amount)
    ui.log(f"[bold]💸 You sent {esc(to)} {money(amount)}.[/]")


def start_chat(ui, house: HouseLink, player: Player) -> None:
    '''2.2: the casino's public chat room. ` opens it, in the lobby (the UI draws it) and at every table (an
    overlay paints it over the game).'''
    room = chat.Chat(player.name, lambda: house.chat, house.say)
    ui.chat = room
    ui.chat_overlay = chat.Overlay(room)

    def heard(msg: dict) -> None:
        room.heard(msg)
        if ui.chat_overlay.active:
            ui.chat_overlay.repaint()
        else:
            ui.refresh()
    house.on_chat = heard
    room.on_change = lambda: ui.chat_overlay.repaint() if ui.chat_overlay.active else ui.refresh()


@contextmanager
def chat_over_game(ui, keys: bool = False):
    '''While a game has the screen: paint the chat over it. `keys`: the game reads the terminal itself
    (personal machines), so put the chat's key filter in front of stdin.'''
    overlay = getattr(ui, "chat_overlay", None)
    if overlay is None or not appearance.set_overlay(overlay):
        yield None
        return
    shim = None
    try:
        cols, rows = shutil.get_terminal_size((80, 24))
        overlay.screen.resize(cols, rows)
        overlay.screen.clear()
        overlay.active = True
        if keys and os.name != "nt":
            try:
                shim = chat.KeyShim(ui.chat).__enter__()
            except OSError:
                shim = None
        yield overlay
    finally:
        if shim is not None:
            shim.__exit__(None, None, None)
        overlay.stop()
        appearance.set_overlay(None)


def announce_friends(ui, house: HouseLink, reload: bool = False) -> None:
    '''Say where friends join (python main.py --join); after a Settings change, reopen the port first.'''
    if reload:
        try:
            house.reload()
        except HouseError as err:
            ui.log(f"[yellow]Couldn't reopen the friends' port: {esc(err)}[/]")
            return
    line = house.join
    if not line:
        ui.log("[yellow]Friends can't join this visit: the friends' port is busy.[/]")
    elif line.startswith("this computer"):
        ui.log(f"[grey62]Friends can join from another terminal on this computer: python main.py --join · "
               f"code {esc(line.split('code ')[1])}. Turn on 'Friends on network' in Settings (G) for other computers.[/]")
    else:
        ui.log(f"[cyan]Friends can join:[/] python main.py --join {esc(line.replace(' · code ', ' '))}")


def house_tables():
    '''For the House: the open tables, read fresh (Settings may change them) over games found once.'''
    plugins = []

    def tables() -> list:
        if not plugins:
            plugins.extend(discover_plugins(PLUGINS_DIR, log=lambda level, msg: None))
        settings = load_settings()
        return open_tables(load_tables(plugins, settings), settings)
    return tables


def log_to(ui):
    colour = {"error": "red", "warn": "yellow", "info": "green"}
    return lambda level, msg: ui.log(f"[{colour.get(level, 'yellow')}]{esc(msg)}[/]")


def main() -> None:
    if any(arg in ("--version", "-V") for arg in sys.argv[1:]):
        print(f"Terminal Casino {__version__}")
        return
    if "--serve" in sys.argv[1:]:             # the House alone: the casino stays open for friends
        from casino.house import serve
        sys.exit(serve(ROOT, load_settings, auto="--auto" in sys.argv[1:], tables=house_tables()))
    if "--join" in sys.argv[1:]:              # a friend's window onto someone else's casino
        from casino import terminal_client
        sys.exit(terminal_client.main(sys.argv[sys.argv.index("--join") + 1:]))
    # a friend's own session, run by the House in a pty (casino/house.py)
    session = sys.argv[sys.argv.index("--session") + 1] if "--session" in sys.argv[1:-1] else None
    friend = session is not None
    settings = load_settings()
    store = ProfileStore(PROFILES_DIR)
    if sys.stdout.isatty():          # colours to suit this terminal (casino/appearance.py), before any screen
        bg = appearance.env_background() if friend else (appearance.query_background() or appearance.env_background())
        screen_out = appearance.install("auto" if friend else settings.get("appearance", "auto"), bg)
        import atexit
        atexit.register(screen_out.restore)
    ui = make_ui()
    player = server = house = None
    try:
        ui.start()
        try:
            house = HouseLink(start_house(ROOT), "guest" if friend else "local", session)
            house.on_closing = interrupt_self
        except (HouseError, OSError) as err:
            if friend:
                raise
            ui.log(f"[yellow]Friends can't join this visit: {esc(err)}[/]")
        # games travel with the release: install any this version is missing (first launch of a clone)
        if not friend and needed(load_lock(), PLUGINS_DIR):
            ui.splash_info = "Installing games…"
            ui.refresh()
            ensure_games(__version__, log=log_to(ui), plugins_dir=PLUGINS_DIR)
        all_plugins = discover_plugins(PLUGINS_DIR, log=log_to(ui))
        n = len(open_tables(load_tables(all_plugins, settings, log=log_to(ui)), settings))
        ui.splash_info = (f"New players buy in for [bold]{money(settings['init_balance'])}[/]  ·  "
                          f"{n} table{'s' if n != 1 else ''} open")
        ui.regulars = store.all()
        show_players(ui, house, friend)
        if house is not None and not friend:
            announce_friends(ui, house)
        player = sign_in(ui, store, settings, house, friend)
        ui.player = player
        keep_on_hangup(store, player, settings, friend)
        if friend:
            appearance.apply(player.profile.appearance)
        if house is not None:      # a hand finished after this player's session dropped: book it now
            house.on_settle = lambda net, note: (setattr(player, "balance", max(0.0, player.balance + net)),
                                                 setattr(player, "dirty", True),
                                                 ui.log(f"[grey62]A round you left settled: {net:+,.2f}[/]"))
            start_chat(ui, house, player)
        lobby_loop(ui, all_plugins, settings, store, player, server, house, friend)
    except (KeyboardInterrupt, EOFError):
        if player is not None and (settings.get("autosave", True) or friend) and player.dirty:
            save_player(ui, store, player, quiet=True)
    finally:
        if server is not None:
            server.stop()
        if house is not None:
            house.close()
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
