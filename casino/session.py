import time
from typing import List

from casino.profiles import Profile


class Player:
    '''
    One sitting at the casino. Wraps the persistent Profile and adds this-session numbers.
    Balance lives on the profile so saving always captures it.
    '''

    def __init__(self, profile: Profile, returning: bool = False):
        self.profile = profile
        self.returning = returning
        self.starting_balance = profile.balance
        self.history: List[float] = [profile.balance]   # balance after each game this session
        self.games_played: dict = {}
        self.starting_debt = profile.debt                # owed to the loan shark when they sat down
        self.drinks_this_round = 0                       # bar orders since the last table visit
        self.vinnie_drink = False                        # Vinnie has sent a drink this visit
        self.sobered_up = profile.buzz > 0               # slept off last visit's drinks
        profile.buzz = 0
        self.started = time.time()
        self.dirty = not returning                       # unsaved changes?
        self.saved_at = None
        profile.sessions += 1

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def balance(self) -> float:
        return self.profile.balance

    @balance.setter
    def balance(self, value: float) -> None:
        self.profile.balance = value

    def record_game(self, label: str, before: float, seconds: float, game: str = "") -> None:
        self.profile.record(label, before, self.balance, seconds, game=game)
        self.games_played[label] = self.games_played.get(label, 0) + 1
        self.history.append(self.balance)
        self.dirty = True

    def money_moved(self) -> None:
        '''Call after the balance changes outside a game (a loan, a repayment, a collection).'''
        self.history.append(self.balance)
        self.dirty = True

    def mark_saved(self) -> None:
        self.dirty = False
        self.saved_at = time.time()

    def gift(self, amount: float) -> None:
        '''Money from another player (positive) or to one (negative). It isn't winnings: it counts like money
        brought in or taken home, so neither player's net (or place on the leaderboard) moves.'''
        amount = round(float(amount), 2)
        self.balance = max(0.0, self.balance + amount)
        self.profile.bought_in = round(self.profile.bought_in + amount, 2)
        self.starting_balance = round(self.starting_balance + amount, 2)
        if amount > 0:
            self.profile.gifts_received = round(self.profile.gifts_received + amount, 2)
        else:
            self.profile.gifts_sent = round(self.profile.gifts_sent - amount, 2)
        self.dirty = True

    @property
    def net(self) -> float:
        '''This session's result: borrowed chips don't count, interest and fees do.'''
        return (self.balance - self.profile.debt) - (self.starting_balance - self.starting_debt)

    @property
    def total_sessions(self) -> int:
        return sum(self.games_played.values())
