'''
High Card: the reference shared table for GAME_SPEC §3.10 (casino 2.0).

Everyone bets, then everyone gets one card against the house's card: higher wins even money, a tie
pushes. It's deliberately small, to show the shape every shared game has:

- one Live per person, drawing that person's whole screen from their own seat
- per-seat UI state (here: the bet each person has dialled in) kept apart from the table state
- one event loop over house.next_event(), with clocks run on the timeouts
- any seated person can deal; the table also deals itself AUTO_DEAL_S after the first "ready"
- every round settled; people join and leave between rounds; Ctrl-C or a dropped session releases cleanly
'''

import random
import time

from rich import box
from rich.align import Align
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

PLUGIN_META = {
    "name": "High Card",
    "description": "Everyone draws against the house. The reference shared table.",
    "min_bet": 1.0,
    "version": "1.0.0",
    "author": "Terminal Casino",
    "rules": {},
    "shared": {"max_seats": 6},
}

RANKS = "23456789TJQKA"
SUITS = "♠♥♦♣"
AUTO_DEAL_S = 10.0
SHOW_S = 3.5


class SeatUI:
    '''What one person has on their screen and in hand: kept per seat, apart from the table.'''

    def __init__(self, seat, min_bet):
        self.seat = seat
        self.bet = min_bet
        self.ready = False
        self.card = None
        self.result = None          # net of the last round, or None if they sat it out
        self.wants_out = False      # pressed Q: stand up after this round
        self.live = None

    def start(self, render):
        if self.seat.console is not None:
            self.live = Live(render(self), console=self.seat.console, screen=True, auto_refresh=False,
                             redirect_stdout=False, redirect_stderr=False)
            self.live.start()

    def stop(self):
        if self.live is not None:
            self.live.stop()
            self.live = None


def card_text(card):
    if card is None:
        return Text("[  ]", "grey50")
    rank, suit = card
    return Text(f"[{'10' if rank == 'T' else rank}{suit}]", "bold red" if suit in "♥♦" else "bold white")


def run_shared(table, house):
    min_bet = float(table.get("min_bet") or PLUGIN_META["min_bet"])
    max_bet = float(table.get("max_bet") or min_bet * 100)
    seats = {}                       # seat id -> SeatUI
    state = {"phase": "bet", "house": None, "first_ready": None, "shown_at": None, "round": 1, "note": ""}

    def render(me):
        width, height = me.seat.size
        t = Table(box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
        t.add_column("Player", no_wrap=True, ratio=2)
        t.add_column("Bet", justify="right", no_wrap=True)
        t.add_column("Card", justify="center", no_wrap=True)
        t.add_column("", no_wrap=True, ratio=1)
        for ui in seats.values():
            you = ui is me
            name = Text(ui.seat.label + (" (you)" if you else ""), "bold cyan" if you else "white")
            bet = Text(f"${ui.bet:,.0f}", "bold" if ui.ready else "grey62")
            status = (Text("ready", "green") if ui.ready and state["phase"] == "bet" else
                      Text(f"{ui.result:+,.0f}", "green" if ui.result > 0 else "red" if ui.result < 0 else "grey62")
                      if ui.result is not None and state["phase"] == "show" else Text(""))
            t.add_row(name, bet, card_text(ui.card), status, style="on grey15" if you else "")
        head = Text.assemble(("House  ", "bold gold1"), card_text(state["house"]))
        if state["phase"] == "bet":
            left = (AUTO_DEAL_S - (time.monotonic() - state["first_ready"])) if state["first_ready"] else None
            prompt = Text("Place your bets" + (f" · dealing in {max(0, left):.0f}s" if left is not None else ""), "bold")
            keys = "←→ bet   ↵ ready   D deal   Q leave"
        else:
            prompt = Text(state["note"], "bold")
            keys = "Q leave after this round" if not me.wants_out else "leaving after this round"
        body = Group(Align.center(head), Text(""), t, Text(""), Align.center(prompt))
        title = f"High Card · ${min_bet:,.0f}–${max_bet:,.0f} · round {state['round']}"
        sub = f"{me.seat.label}  ${me.seat.balance:,.2f}"
        return Group(Panel(body, title=title, subtitle=sub, box=box.ROUNDED, border_style="gold1",
                           height=max(8, height - 3)),
                     Panel(Text(keys, "grey70"), box=box.ROUNDED, border_style="grey42"))

    def redraw():
        for ui in seats.values():
            if ui.live is not None:
                ui.live.update(render(ui), refresh=True)

    def stand(ui, reason="left the table"):
        ui.stop()
        seats.pop(ui.seat.id, None)
        house.release(ui.seat, reason)

    def deal():
        playing = [ui for ui in seats.values() if ui.ready and ui.bet <= ui.seat.balance]
        if not playing:
            return
        deck = [(r, s) for r in RANKS for s in SUITS]
        random.shuffle(deck)
        state["house"] = deck.pop()
        hv = RANKS.index(state["house"][0])
        for ui in seats.values():
            ui.card, ui.result = None, None
        for ui in playing:
            ui.card = deck.pop()
            cv = RANKS.index(ui.card[0])
            ui.result = ui.bet if cv > hv else -ui.bet if cv < hv else 0.0
            house.settle(ui.seat, ui.result, f"round {state['round']}")
        state.update(phase="show", shown_at=time.monotonic(), first_ready=None,
                     note=f"House shows {card_text(state['house']).plain}")

    def next_round():
        state.update(phase="bet", house=None, round=state["round"] + 1)
        for ui in list(seats.values()):
            ui.card, ui.ready = None, False
            ui.bet = min(ui.bet, max(min_bet, ui.seat.balance))
            if ui.wants_out or ui.seat.leaving or ui.seat.balance < min_bet:
                stand(ui, "out of chips" if ui.seat.balance < min_bet else "left the table")

    while True:
        ev = house.next_event(0.1)
        if ev is None:
            if state["phase"] == "bet" and state["first_ready"] and time.monotonic() - state["first_ready"] > AUTO_DEAL_S:
                deal()
            elif state["phase"] == "show" and time.monotonic() - state["shown_at"] > SHOW_S:
                next_round()
            redraw()
            continue
        if ev.kind == "close":
            for ui in list(seats.values()):
                stand(ui, "the table closed")
            return
        ui = seats.get(ev.seat.id) if ev.seat else None
        if ev.kind == "join":
            if ev.seat.kind != "person":
                house.release(ev.seat, "High Card has no seats for Claude players yet")
                continue
            ui = seats[ev.seat.id] = SeatUI(ev.seat, min_bet)
            ui.start(render)
        elif ui is None:
            continue
        elif ev.kind == "leave":
            if state["phase"] == "bet" or ev.seat.gone or ui.result is not None or ui.card is None:
                stand(ui)                              # nothing riding for them right now
            else:
                ui.wants_out = True
        elif ev.kind == "resize":
            pass                                       # the next redraw uses the new size
        elif ev.kind == "key":
            k = ev.key.lower()
            if k == "q":
                if state["phase"] == "bet":
                    stand(ui)
                    continue
                ui.wants_out = True
            elif state["phase"] == "bet" and not ui.ready and k in ("left", "right"):
                step = min_bet if k == "right" else -min_bet
                ui.bet = max(min_bet, min(max_bet, ui.seat.balance, ui.bet + step))
            elif state["phase"] == "bet" and k in ("enter", " "):
                if ui.bet <= ui.seat.balance:
                    ui.ready = not ui.ready
                    if ui.ready and state["first_ready"] is None:
                        state["first_ready"] = time.monotonic()
                    if seats and all(s.ready for s in seats.values()):
                        deal()
            elif state["phase"] == "bet" and k == "d" and any(s.ready for s in seats.values()):
                deal()
        redraw()


def run(player_name, balance, table=None):
    '''Older casinos (and solo play): one person at their own copy of the table.'''
    from casino.shared import solo
    return solo(run_shared, player_name, balance, table or {})
