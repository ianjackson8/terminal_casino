# Terminal Casino — Game Plugin Spec

**Status:** v2.0 · 2026-12-24, for Terminal Casino 2.0 (adds §3.10, Shared tables; retires §3.9). v1.3 shipped in Terminal Casino 1.4.0 (v1.0 frozen 2026-11-19; v1.1 added §3.6, Remote players; v1.2 added §3.7, Game options; v1.3 adds §3.8, Game trophies, and §3.9, Views for people. All are optional)
**Applies to:** every game installed under `plugins/`

This document defines what a game must do to plug into Terminal Casino, and how it should look and feel once it's in. Sections marked **MUST** are enforced by the casino or will break things if ignored. **SHOULD** items are house style.

**Stability.** v1.0 is frozen. A game that meets it will keep working in every 1.x release of the casino. A later 1.x spec may only add optional things, such as new SHOULDs, optional `PLUGIN_META` keys, or optional `run()` keywords that games can ignore. Anything that would break a compliant game waits for spec 2.0. Ideas under consideration are listed in [§9](#9-ideas-for-later-versions); none of them are part of the contract.

---

## 1. Responsibilities

| The casino owns | The game owns |
|---|---|
| Lobby, game selection, welcome/cash-out screens | All gameplay, rules, and table UI |
| The player's wallet (one balance across all games) | Taking bets out of, and paying them into, the balance it was handed |
| Session stats (games played, net, balance history) | Its own logs, saves, models, and in-game stats |
| Loading plugins and recovering from crashes | Restoring the terminal before handing control back |

A game never reads or writes the casino's wallet directly. The game gets a balance, plays, and returns a balance.

---

## 2. Packaging

Each game is developed in its own git repo. The repo can stay local, so a game doesn't need a GitHub repo of its own. The casino doesn't store game code. Instead, `games.lock` records which tagged version of each game a casino version ships with, and each casino release carries those games as one bundle (§2.2). Installed, a game is a folder under `plugins/`:

```
terminal_casino/
└── plugins/
    └── <key>/              # directory name = plugin key (used in game_settings.json)
        ├── plugin.py       # REQUIRED: the adapter the casino loads
        ├── requirements.txt
        └── ...             # the game's own code, unchanged layout
```

- **MUST:** `plugin.py` sits at the root of the plugin directory.
- **MUST:** the key (directory name) is lowercase `snake_case`, e.g. `ai_blackjack`, `slot_machine`.
- **SHOULD:** the game stays runnable on its own (`python play_blackjack.py`). `plugin.py` is a thin adapter, not a fork of the game.

Add a game, or update one to a new release:

```bash
python scripts/games.py set <key> v1.0.0 --source ~/code/<game repo>   # --source only the first time
```

To try work in progress, put a checkout straight in `plugins/<key>`. The casino never replaces a game folder it didn't install itself.

New games appear in the lobby automatically, at their default table. Tables are added, edited and switched off on the **Settings** page (§3.5, §6). `enabled_plugins` optionally sets the game order.

### 2.1 Versioning

Every game has a version. `PLUGIN_META["version"]` is the **single source of truth**, whether or not the game is in git.

**All games:**

- **MUST:** declare the version in `PLUGIN_META["version"]` as a full [semver](https://semver.org) string, `"MAJOR.MINOR.PATCH"` (e.g. `"5.0.0"`, not `"v5.0"` or `"5.0"`).
- **MUST:** bump it whenever the game's behaviour changes (see the table below). Two different builds of a game must never share a version.
- **SHOULD:** keep a `CHANGELOG.md` in the game folder with one entry per version.

When to bump:

| Bump | When | Examples |
|---|---|---|
| **MAJOR** | The game's integration with the casino breaks, or the house edge / payouts change | `run()` signature changes; 3:2 blackjack becomes 6:5; save format changes incompatibly |
| **MINOR** | New features that don't change the odds or the contract | New bot strategy, new animation, new settings |
| **PATCH** | Bug fixes and polish only | Fix a split edge case, fix a layout glitch at 80×24 |

Each release is tagged in the game's repo:

- **MUST:** tag the commit that sets the version with an annotated tag named `v` + the version. The casino ships tags, never branches or work in progress:

  ```bash
  git tag -a v5.0.0 -m "AI Blackjack 5.0.0"
  git push origin v5.0.0
  ```

- **MUST:** if a tag exists, it matches `PLUGIN_META["version"]`. A `v5.1.0` tag on a commit whose `plugin.py` says `5.0.0` is a bug.
- **MUST NOT:** move or reuse a tag once it's pushed. A fix is a new PATCH release.

Updating a game in the casino: `python scripts/games.py set <key> v5.1.0`. That records the new tag in `games.lock` and reinstalls `plugins/<key>`, keeping the game's `logs/` and `saves/`.

The compliance check (§8.1) enforces this. A missing or invalid `version`, or a git tag that contradicts it, stops the game from loading. The lobby and Settings page show each game's version.

### 2.2 Distribution

| File | What it is |
|---|---|
| `games.lock` | For each game: its name, version, tag and source repo, plus the checksum of the bundle for this casino version |
| `games-<version>.tar.gz` | Every locked game at its tag, attached to the casino's GitHub release. It's reproducible: the same tags always give the same checksum |
| `terminal-casino-<version>.zip` | The casino with every game installed, also attached to the release. Download, unzip, play |
| `plugins/<key>/.bundle.json` | What's installed in a game folder. A folder without one is a local checkout and is never touched |

- **How games arrive:**
  - **Download:** the release zip already contains every game.
  - **Clone:** a `git clone` of the casino has no games. On first launch the casino downloads its version's bundle, checks it against the checksum in `games.lock`, and unpacks it. If the download fails, the casino carries on with what it has and tries again next launch. Setting `TERMINAL_CASINO_NO_DOWNLOAD=1` turns this off.
- **What goes in a bundle:** only the files tracked at the game's tag, minus development-only folders (`tests/`, `.github/`, `old/`, `results/`) and runtime folders (`logs/`, `saves/`, `__pycache__/`). Keep anything a player needs, such as trained models, in tracked files.
- **Releasing the casino:** `python scripts/games.py release` builds the bundle, records its checksum, commits, tags `v<version>`, pushes, and publishes both downloads.

---

## 3. The plugin contract

### 3.1 `PLUGIN_META`

A module-level dict:

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | `str` | yes | Display name in the lobby, logs, and stats. Short, e.g. "Blackjack". |
| `description` | `str` | yes | One line, about 60 characters or fewer, shown under the name. |
| `min_bet` | `float` | yes | Minimum bet at the game's default table. The lobby blocks entry if the balance is below the table's minimum. |
| `version` | `str` | yes | Semver release, `"MAJOR.MINOR.PATCH"`. The source of truth for the game's version; must match its git tag, if it has one (see §2.1). |
| `author` | `str` | no | Credit line. |
| `rules` | `dict` | no | The table rules the game accepts, so the casino can run it at several tables (see §3.5). Requires `run()` to take `table`. |
| `multiplayer` | `dict` | no | *(v1.1)* Remote players the game can seat: `{"mode": "seats" \| "shared", "max_remote": int}` (see §3.6). Requires `run()` to take `remote`. |
| `options` | `dict` | no | *(v1.2)* The game's own display and comfort options, set on the casino's Settings page (see §3.7). Requires `run()` to take `table`. |
| `trophies` | `list` | no | *(v1.3)* The game's own trophies: `[{"id", "name", "desc", "secret"?}]` (see §3.8). Requires `run()` to take `table`. |
| `shared` | `dict` | no | *(v2.0)* A shared table: `{"max_seats": int}`. Requires a module-level `run_shared(table, house)` (see §3.10). |

The loader falls back to the directory name for `name`, `""` for `description`, and `0.0` for `min_bet`. Don't rely on those fallbacks.

### 3.2 `run()`

```python
def run(player_name: str, balance: float, table: dict | None = None, remote=None) -> float: ...
```

`remote` is new in v1.1 and optional (§3.6). The casino only passes it to a game that declares `multiplayer` and whose `run()` has a `remote` parameter.

- **Input:** the player's name and their whole current casino balance. Games that support tables also get `table` (see §3.5). The casino only passes `table` to a `run()` that has a `table` parameter, so two-argument games keep working.
- **Return:** the player's balance when they leave the table, as a `float`. *(v1.3)* Or `{"balance": float, "trophies": [ids]}` when the casino supports it (§3.8).
- *(v1.3)* **`table["casino"]`:** casinos from 1.4 add `{"version": …, "spec": …, "features": […]}` to `table`: 1.4 sent `"1.3"` and `["trophies", "views"]`; 2.0 sends `"2.0"` and `["trophies", "shared"]`. Check `features` before using a v1.3 feature that an older casino wouldn't understand. When `table` or `"casino"` is missing, the casino is older: use none of them.
- **MUST:** return a value `>= 0`. The game must never let the player bet more than they have.
- **MUST:** return only through `return`. Never call `sys.exit()`, `exit()` or `quit()`, or raise `SystemExit`. The casino doesn't catch `SystemExit`, so it would close the whole casino.
- **MUST:** give the player an explicit **leave table** action that ends `run()` and returns the balance.
- **MUST:** be re-entrant. The player can open the same game many times in one session, so don't depend on module-level state left over from a previous call. Reset or rebuild it inside `run()`.

### 3.3 Exits and errors

What the casino does when `run()` ends:

| How `run()` ends | Casino behaviour |
|---|---|
| Returns a number | Wallet set to the returned value; logged as won, lost, or broke even. |
| Raises `KeyboardInterrupt` / `EOFError` | **Balance rolled back** to what it was before the game; nothing recorded. |
| Raises any other `Exception` | Balance rolled back, error shown in the footer and the Casino Floor log. |
| Raises `SystemExit` | Casino exits. **Not allowed** (see 3.2). |

Because Ctrl-C rolls the balance back, any winnings since the game started are lost too. If the game wants Ctrl-C to mean "leave the table", it should catch `KeyboardInterrupt` itself and `return` the current balance.

### 3.4 Money rules

- Balances are dollars as `float`. Bets and payouts may have cents (for example 3:2 blackjack pays $7.50 on a $5 bet).
- **MUST NOT** create money: no rebuys, credit, or free-chip bonuses for the human player inside a game. Topping up the wallet is the casino's job.
- **MUST NOT** load a saved balance for the human player when running as a plugin. If the game has its own save/load, turn it off, or only use it for non-money state, in plugin mode.
- Bots and AI opponents may have their own bankrolls. Only the human player's balance crosses the plugin boundary.
- Single human seat: the casino has one human player. Multi-seat games seat `player_name` and may fill other seats with bots. From v1.1, games that opt in may also seat **remote players** (§3.6); their money follows §3.6's rules, not this section's.

### 3.5 Tables

Like a real casino floor, one game can be offered at several **tables**, e.g. a $5 table, a high-roller table, or a single-deck table with different rules. Tables are **configured by the casino** (§6): the operator creates, duplicates and edits them on the Settings page. A game never defines tables itself. Its job is to **declare which rules it accepts**, then **play by the table it's handed**.

Every game gets one table automatically, its *default table*: the `PLUGIN_META` minimum bet, no maximum, and default rules. A game whose `run()` has no `table` parameter only ever has that one table.

**Declaring rules:** `PLUGIN_META["rules"]` maps each rule name (`snake_case`) to a spec:

| Key | Required | Meaning |
|---|---|---|
| `type` | yes | `"int"`, `"float"`, `"bool"` or `"choice"` |
| `label` | yes | Short name shown in the lobby and Settings, e.g. `"Decks"` |
| `default` | yes | Value used when a table doesn't set this rule. Must itself be valid. |
| `choices` | for `choice` | List of allowed values, e.g. `["3:2", "6:5"]` |
| `min`, `max` | no | Bounds for `int` / `float` |
| `description` | no | One-line hint shown in the table editor |

```python
PLUGIN_META = {
    ...,
    "rules": {
        "num_decks": {"type": "int", "label": "Decks", "default": 6, "min": 1, "max": 8},
        "blackjack_payout": {"type": "choice", "label": "Blackjack pays", "choices": ["3:2", "6:5"], "default": "3:2"},
        "dealer_hits_soft_17": {"type": "bool", "label": "Dealer hits soft 17", "default": False},
    },
}
```

**The `table` argument** the casino passes to `run()`:

```python
{
    "id": "bj_high_roller",       # stable id; don't rely on its format
    "name": "High Roller",        # show it in the game's header
    "min_bet": 100.0,
    "max_bet": 5000.0,            # or None for no maximum
    "rules": {"num_decks": 2, "blackjack_payout": "3:2", "dealer_hits_soft_17": False},
}
```

`rules` always contains **every** declared rule, with defaults filled in, and the values are already validated against the spec.

- **MUST:** enforce `min_bet <= bet <= max_bet` (and, as always, `bet <= balance`). If the player can't cover `min_bet`, end the visit and return the balance.
- **MUST:** apply every value in `rules`. Table rules take precedence over the game's own settings file for the length of the visit.
- **MUST:** honour every rule it declares. Don't declare a rule the game ignores.
- **MUST NOT:** write table settings back to the game's own files.
- **SHOULD:** show the table name and limits on screen, e.g. "High Roller · $100–$5,000" in the header.
- Adding a rule is a MINOR version bump. Removing or renaming one is MAJOR, because tables configured with it will stop opening.

### 3.6 Remote players *(v1.1, optional)*

A **remote player** is a player who isn't at the keyboard: in 1.2, a Claude Code session playing through the casino's MCP server (see [MULTIPLAYER.md](MULTIPLAYER.md)). The casino does the joining, approving, profiles and wallets. The game does what it already does for its human player: deals them in, takes their decisions, and settles their bets. A game that doesn't declare `multiplayer` is unaffected.

**Declaring it:**

```python
PLUGIN_META = {
    ...,
    "multiplayer": {"mode": "seats", "max_remote": 3},
}
```

| Key | Meaning |
|---|---|
| `mode` | `"seats"`: players take turns at their own seat (Blackjack, Hold'em). `"shared"`: everyone bets during a betting window, then one outcome settles every bet (Roulette, Craps, Baccarat). |
| `max_remote` | The most remote players the game can seat at once, 1–7. Each table can lower it (§6, `remote_seats`). |

If how many fit depends on the table (e.g. Hold'em's seat count), `plugin.py` may also define `remote_capacity(table: dict) -> int`, taking the same `table` as `run()`. It must be cheap and side-effect free. The casino uses the smallest of it, `max_remote` and the table's `remote_seats`.

**The `remote` argument** is an object the casino passes to `run()`. Games use it through these methods only, and **MUST NOT** import `casino.*` to get it, since it's duck-typed. When `remote` is `None` (no table seats open, or the game is running standalone), the game plays exactly as before.

*Players.* All amounts are dollars as `float`.

| Member | Meaning |
|---|---|
| `remote.players` | The seated remote players, a list of `RemotePlayer`. |
| `remote.seat_changes(keep=())` | Who has joined or asked to leave since the last call: a list of `{"type": "join" \| "leave" \| "leaving", "player": RemotePlayer}`. **Call it at every round boundary** (before betting), and only seat or unseat players there. Pass `keep` (player ids) for players who can't leave yet because they have bets still working (e.g. Craps contract bets): their leave is reported once as `"leaving"`, they stay seated and can still be settled, and it comes back as `"leave"` from the first call that doesn't keep them. Take no new bets from a leaving player. A player stood up after three timeouts in a row is handled the same way. |
| `remote.leaving(id)` | `True` if that player has asked to leave but is still seated. |
| `remote.turn_seconds` | The table's turn clock, in seconds. |
| `RemotePlayer.id` | Stable id for this visit. |
| `RemotePlayer.name`, `.label` | The player's chosen name, and how to show it (`"Ada (AI)"`). Show `label`. |
| `RemotePlayer.balance` | Their wallet as of the last settle. Read-only: it only changes through `settle`. |

*Decisions,* for anything one player decides (a bet, hit or stand, a raise, rolling the dice):

```python
ticket = remote.ask(player.id, view, options, default)
while not ticket.done():          # keep the screen alive: "Ada (AI) is thinking… 12s"
    redraw(); handle_human_keys(); time.sleep(0.1)
answer = ticket.answer            # e.g. {"action": "hit"} or {"action": "bet", "amount": 25}
```

| Argument / member | Meaning |
|---|---|
| `view` | A JSON-serializable dict of everything **that seat** can see right now, and nothing else (see Fair play). It always has `"phase"` (e.g. `"bet"`, `"play"`, `"shoot"`); everything else is up to the game, and is documented in the game's README. The casino adds `"you": {"name", "label", "balance"}` to every view before a remote player sees it, so the game doesn't need to. |
| `options` | The legal moves: a list of `{"action": str, "label": str}`, plus `"min"`/`"max"` for one that takes an amount. |
| `default` | The move made if the clock runs out or the player disconnects: the safe one (stand, check, fold, no bet, roll). Must be one of `options`. |
| `ticket.done()` | `True` once there's an answer (or the clock ran out). Never blocks. |
| `ticket.answer` | The answer. The casino has already checked it's one of `options` and that any amount is within its `min`/`max`. On a timeout it's `default`. |
| `ticket.timed_out`, `ticket.seconds_left` | For the "thinking" countdown and the table log. |

*Betting windows,* for `shared` games, where everyone bets at once:

```python
window = remote.open_betting(view, seconds, validate)
while not (window.all_ready() or window.seconds_left <= 0 or human_pressed_spin()):
    redraw(); handle_human_keys(); time.sleep(0.1)
bets = window.close()             # {player_id: [bet, ...]}: what each remote player has on the table
```

| Argument / member | Meaning |
|---|---|
| `view` | As above, but one view goes to everyone at the table, so it holds nothing private. Per-player details go in `"players"`: a list with one entry per player, human included, each with at least `"label"`, plus anything that player's bets depend on: `"available"` (what they can still bet, if bets stay working between rounds), their working bets, and bets only they can make (e.g. odds). Remote players find their own entry by matching `you.label`. It **MUST** also have `"examples"`: a few valid single bets at the table minimum, one for each kind of bet any player can make (e.g. `[{"on": "red", "amount": 5}, {"on": "straight", "numbers": [17], "amount": 5}]`). Remote players learn the bet format from these, and `casino.remote_sim` builds its random bets from them, changing only `"amount"`. *(v1.3)* The `--join` client offers them to people as quick picks, nine to a page in the order given, so **put the most common first**. A person edits a pick's `"numbers"` (or `"which"`, `"number"`, `"point"`) and amount; double zero is the string `"00"`. It **SHOULD** list each kind of bet with its payout. |
| `validate(player_id, bets) -> str \| None` | The game's check for a submitted list of bets: return an error message to refuse it, or `None` to accept it. The game decides what a bet looks like (document it in the README), and **MUST** refuse bets the table doesn't allow, ones outside the table limits, and a total over the player's balance. A refused list doesn't replace the player's earlier accepted bets. |
| `window.bets` | Each player's accepted bets so far, so the felt can show them as they arrive. |
| `window.all_ready()` | Every seated remote player has said they're done. |
| `window.close()` | Ends betting and returns the final bets. A player who didn't bet has `[]`. |

*Money.* A remote player's wallet only changes when the game settles a round:

```python
remote.settle(player.id, net, note)   # net: +40.0, -25.0 or 0.0 for this round, e.g. note "Blackjack 21 vs 19"
```

- **MUST:** settle each remote player once at the end of every round they had money in, with their net result for that round. Bets are taken out of `RemotePlayer.balance` only on paper until then.
- **MUST:** never let a remote player risk more than their balance; `settle` raises `ValueError` if a loss is bigger than the balance.
- **MUST NOT:** create money for a remote player: no bonuses or credit, same as the human (§3.4).
- A round that's never settled is **void**: if the game crashes or the human presses Ctrl-C mid-round, remote players' money doesn't move.
- *Hold'em and other stack games:* the stack a remote player sits down with comes out of their balance on paper, like the human's. Settle each hand's net.

*Talking.*

| Member | Meaning |
|---|---|
| `remote.event(text)` | Something every remote player should hear about (`"Dealer reveals 10♦: 20"`, `"Ada (AI) stands on 19"`, `"Seven out"`). They get these with their next turn, so a remote player can follow the table. Send roughly what the game puts in its own table log. |
| `remote.messages()` | Chat from remote players since the last call, `[(player_id, text)]`. Show it in the game's table log, styled as chat. |

**Fair play.**
- **MUST:** `view` only contains what that seat could see at a real table: its own cards, face-up cards, the board, the pot, stacks, bets on the felt. **Never** the shoe or deck order, the dealer's hole card, another player's hole cards, or a result before it's revealed.
- **MUST:** apply the same table limits and rules to remote players as to the human.
- **MUST NOT:** let a remote player's decision decide the human's, or the reverse.

**At the table.**
- **MUST:** show every seated remote player: `label`, their stack or balance, their bets, and "thinking… 12s" while a ticket is open. Use one consistent colour for remote players (magenta, in the house palette).
- **MUST:** keep the human's keys working while waiting on a ticket or a window: at least Esc/Q (leave) and `?`.
- **MUST:** show joins, leaves, timeouts and chat in the table log.
- **SHOULD:** let the human end a betting window early (e.g. `Space` to spin once the human has bet). Remote players who haven't finished keep what they'd placed by then. Once everyone is in, a short last-call (a few seconds) instead of closing at once is fine, so the human can finish placing chips.
- If a window closes with **no bets from anyone**, don't play the round: open the next window. If the human hasn't bet but remote players have, the human may still start the round for the table (and the game may start it on the clock).
- While an overlay is open (rules, a leave confirmation), keep the countdown, chat and remote bets updating, but don't start the round under it. Start it as soon as the overlay closes.
- When the human leaves, `run()` returns as usual. The casino stands the remote players up, and their settled money stays settled. A remote player asking to leave mid-round stays until the round boundary.
- **Leaving with bets still working** (e.g. Craps contract bets): the game plays them out or takes them down by its own rules before standing the player up, and settles the result.

**Testing without Claude.** `python -m casino.remote_sim <game> [--table NAME] [--players 2]` runs the game with simulated remote players. They make random legal moves after random delays, sometimes time out, send chat, and join and leave between rounds. When the visit ends it prints a report, and exits with `1` if it found a problem: a `view` that isn't JSON or has no `"phase"`, a `default` that isn't one of the `options`, a betting window `view` with no `"examples"`, an example the game's own `validate` refuses, a loss bigger than the player's balance, or a key in a `view` that looks like hidden information (`deck`, `shoe_cards`, `next_card`, `hole_cards` for another seat…). Run it before tagging a multiplayer release. `python scripts/game_review.py <game> --remote 2` runs the same simulation in the review harness, so it can be scripted.

---

### 3.7 Game options *(v1.2, optional)*

Tables set the stakes and the rules. **Options** are the player's preferences for how the game looks and feels, such as the characters on mahjong tiles, animations or a colour scheme. They are set once on the casino's Settings page (G in the lobby, listed under the game with a ⚙) and apply at every table of that game.

**Declaring them:** `PLUGIN_META["options"]` uses the same spec as `rules` (§3.5): `type`, `label`, `default`, `choices`, `min`, `max`, `description`.

```python
PLUGIN_META = {
    ...,
    "options": {
        "tile_script": {"type": "choice", "label": "Tile script", "default": "english",
                        "choices": ["english", "simplified", "traditional", "cantonese"],
                        "description": "Characters on the tiles"},
        "animate": {"type": "bool", "label": "Animations", "default": True},
    },
}
```

**Receiving them:** the casino adds `"options"` to the `table` argument, holding **every** declared option with defaults filled in, already validated. Games that declare no options get no `"options"` key, so their `table` argument is unchanged.

```python
{"id": "mahjong", "name": "American", "min_bet": 1.0, "max_bet": None, "rules": {...},
 "options": {"tile_script": "cantonese", "animate": True}}
```

**Previewing them (optional):** a module-level `preview_option(name, value, width)` in `plugin.py` returns a `rich` renderable (or `None` for no preview). The Settings page shows it under the list while that option is selected, and calls it again whenever the value changes.

- **MUST NOT:** let an option change the odds, the money, the rules, or what any other player sees or is told. Anything that does is a table rule.
- **MUST:** apply every value in `options`. When `table` or `"options"` is missing (an older casino, or the game run on its own), use the game's own defaults.
- **MUST NOT:** save the player's choice in the game's own files, or offer a key at the table that changes it. The Settings page is the one place to change it. Keeping the defaults in the game's settings file, for when it runs on its own, is fine.
- **MUST** (if `preview_option` is defined): be quick (well under 0.25 s), print nothing, have no side effects, fit within `width`, and import what it needs lazily (§4.4).
- Options are stored in the casino's `game_settings.json` under `game_options` (§6). A saved value that's no longer valid, for example after the game drops a choice, is ignored with a warning and the default is used.
- Adding an option, or a choice to one, is a MINOR version bump. Removing or renaming one is MINOR too: old saved values fall back to the default.

### 3.8 Game trophies *(v1.3, optional)*

The casino awards its own trophies from what it can see: money, visits, Vinnie, the bar, and from 1.4 a few per game built from play history. It can't see that you hit a natural or won with Thirteen Orphans. **Game trophies** are those moments, declared by the game and reported when they happen.

**Declaring them:**

```python
PLUGIN_META = {
    ...,
    "trophies": [
        {"id": "natural", "name": "Natural", "desc": "Get a blackjack"},
        {"id": "five_card", "name": "Five-Card Charlie", "desc": "Win with five cards"},
        {"id": "split_sweep", "name": "Clean Sweep", "desc": "Win both hands of a split"},
        {"id": "dealer_bust_7", "name": "Bust Machine", "desc": "See the dealer bust 7 hands in a row", "secret": True},
    ],
}
```

| Key | Meaning |
|---|---|
| `id` | Lowercase, `a-z`, `0-9` and `_`, 2–24 characters, starting with a letter. Unique within the game. The casino stores it as `<game key>.<id>`, so it needn't be unique across games. **Never rename or reuse an id**: profiles keep it forever. |
| `name` | 1–24 characters, title case, shown in gold on the Stats page. |
| `desc` | 1–64 characters: how to earn it, said plainly ("Win a showdown with a pocket pair"). |
| `secret` | Optional. `True` hides the name and desc on the Stats page until it's earned. |

At most 16 per game. Aim for 4–8: a couple most players earn in their first few visits, a couple that take real luck or skill, and one or two rare ones. Don't duplicate the casino's own (a big win, a long session).

**Reporting them for the host player:** `run()` may return a dict instead of a bare balance:

```python
return {"balance": balance, "trophies": ["natural", "split_sweep"]}
```

- `trophies` lists the ids earned **during this visit**, in any order. Repeats and already-earned ids are fine: the casino keeps each one once, and only announces new ones.
- **MUST** return the dict only when `"trophies"` is in `table["casino"]["features"]` (§3.2). An older casino expects a number and would treat the dict as a crash. Otherwise return the bare balance as before.
- Ids not in `PLUGIN_META["trophies"]` are ignored, with a warning in the Casino Floor log.
- Ctrl-C and crashes roll the balance back, and the visit's trophies with it.
- **SHOULD** tell the player in the table log when they earn one ("★ Natural"), and may show it more loudly. The casino announces it again on the Casino Floor when they leave.

**Reporting them for remote players:**

```python
if hasattr(remote, "award"):
    remote.award(player.id, ["natural"])     # or a single id
```

- Call it when the moment happens. The casino unlocks it on that player's profile and tells them.
- `remote.award` exists from casino 1.4. Check with `hasattr`, as above.
- The same rules apply: declared ids only, repeats are fine.

**What makes a good trophy:**
- **MUST** come from play the player can see happening, under the table's rules. Never from hidden information they couldn't know about.
- **MUST NOT** pay money or change play. A trophy is a badge, nothing more.
- **MUST NOT** be earnable by AI players or people in ways the host can't, or the reverse.
- **SHOULD** depend on the game, not the stakes, so a $5 table and a $500 table earn it alike.
- Adding a trophy is a MINOR version bump. Changing a desc is a PATCH. Removing one is MINOR: profiles that had it keep it, and it shows as "retired".

### 3.9 Views for people *(v1.3, optional; retired in 2.0)*

> **Retired in casino 2.0.** Friends now get their own full casino session and sit at shared tables (§3.10), so the casino no longer calls `render_view` or `remote.update` for people. Games may drop them at their next release. The section is kept for 1.4.


From casino 1.4, **people** can take remote seats as well as Claude: friends on your home network run `python main.py --join <host> <code>` on their own computer (see [MULTIPLAYER.md](MULTIPLAYER.md)). The casino handles joining, approval, profiles and the network. A game that declares `multiplayer` already works for them unchanged, since they use the same `remote.ask` and betting windows as AI players. Two optional additions make it feel like the real game instead of a form.

**1. `remote.update`: keep their screen live between turns.** An AI player only needs a view when it's asked to decide. A person wants to watch the table: the deal, other players' moves, the dealer drawing.

```python
if hasattr(remote, "update"):
    for p in remote.players:
        remote.update(p.id, view_for(p))    # same view you'd pass to remote.ask
```

- Call it whenever what a seat can see changes in a way worth showing: a card dealt, a move by anyone, a discard, a reveal, a result. **Don't** call it every animation frame: the casino keeps only the newest view per player, and the client redraws a few times a second at most. About one call per visible event is right.
- Same rules as `ask` views: JSON-serializable, has a `"phase"`, and **only what that seat may see** (§3.6, Fair play). Use the same builder for both, so they can't drift apart.
- AI players aren't sent these (they cost tokens and don't change what an AI can do). Calling it for them is fine and costs nothing.
- `RemotePlayer.kind` is `"ai"` or `"person"`, and `RemotePlayer.label` is `"Ada (AI)"` for an AI and just `"Ada"` for a person. Show `label`, as before. Use `kind` only if you really need to treat them differently, for example a longer "thinking…" text.
- `remote.update` exists from casino 1.4. Check with `hasattr`, as above.

**2. `render_view`: draw the table the way your game does.** Without it, the client draws a generic table from the view: cards, tiles, chips, seats and the pot, in the house style, but not your game's look. With it, the client calls your game:

```python
def render_view(view: dict, width: int, height: int):
    """Draw what one seat sees, from its view alone. Returns a rich renderable."""
```

- `view` is any view you send through `ask`, `update` or a betting window, with the casino's `"you"` key added. For games with options (§3.7), the client also adds the **guest's own** option values, from their own Settings page, as `view["you"]["options"]`, with every declared option filled in. Draw with those, not the host's: a guest who reads Cantonese tiles should see Cantonese tiles. When the key is missing, use your defaults.
- `width` × `height` is the space the client gives the table. The client keeps 7 rows for its title, the options bar and chat, so an 80×24 terminal gives **80×17** and 140×40 gives **140×33**. The renderable **MUST** fit within it: use the extra room when there is some, and stay readable at 80×17.
- **Don't** draw the options, the turn clock or chat: the client draws those. Do show whose turn it is, everything on the table, and the seat's own cards or tiles prominently.
- **MUST** be pure: a function of `view`, `width` and `height` only. No module state, no files, no prints, no `input()`, no randomness, no time. Each call stands alone. This is what keeps it fair: it can only show what the view holds.
- **MUST** be quick: under 0.1 s.
- **MUST** import heavy modules lazily (§4.4). The client imports `plugin.py` on the guest's machine just for this.
- The guest's copy of the game draws the host's views. If the versions differ, the client falls back to the generic view and says so. So a game with `render_view` **SHOULD** keep its view keys stable within a minor version: add keys, don't rename or remove them.
- **SHOULD** reuse the game's own drawing code (its tile, card and felt widgets) so the guest's screen looks like the host's. Refactoring the host screen into a function of a view is the usual way to get there.
- **MUST** ship a `sample_views.jsonl` in the plugin folder: views covering every phase, so `casino.check` can draw them (§8.1). Make it like this:

```bash
python scripts/game_review.py <game> --remote 2 --people 1 --views /tmp/views.jsonl --keys "…play a few rounds…"
python scripts/guest_view.py <game> /tmp/views.jsonl --sample 30   # writes <game>/sample_views.jsonl
python scripts/guest_view.py <game> /tmp/views.jsonl --size 80x24  # see the guest's screen (--svg DIR to save)
```

**People at the table.** The rules in §3.6 apply to people unchanged: the same views, options, defaults and settling. People get a longer turn clock than AI players: `remote.turn_seconds` is the AI clock, and the casino applies the people's clock itself, so `ticket.seconds_left` is right for each player. If a person drops off the network mid-turn, their ticket times out to the default like anyone's, and they keep their seat until the next round boundary in case they reconnect.

---

### 3.10 Shared tables *(v2.0, optional)*

From casino 2.0, everyone at the casino (the host, friends on the home network, Claude players) can sit at **the same table**, and the table runs whether or not the host is there. A game opts in with `PLUGIN_META["shared"]` and a second entry point. The House runs it in a thread for as long as anyone is seated.

```python
PLUGIN_META = {..., "shared": {"max_seats": 6}}

def run_shared(table: dict, house) -> None:
    """One shared table, until the house closes it. Never touches stdin or stdout."""
```

Without `shared`, a game is a **personal machine**: each person plays their own copy through `run()`, exactly as in 1.x (Slots and Video Poker work this way).

The reference implementation is [`examples/high_card/plugin.py`](../examples/high_card/plugin.py), about 200 lines. Read it first.

#### The event loop

`run_shared` is one loop over `house.next_event(timeout)`:

| `ev.kind` | Meaning | The game should |
|---|---|---|
| `"join"` | `ev.seat` sat down | Give them a screen (people) and deal them in from the next round. |
| `"key"` | `ev.seat` pressed `ev.key` | Act on it for **that seat only**. |
| `"resize"` | `ev.seat.console` has a new size | Redraw that seat at `ev.seat.size`. |
| `"leave"` | `ev.seat` asked to leave (Ctrl-C), or their session is gone (`ev.seat.gone`) | Settle what's riding and `house.release(seat)`: at once if nothing is live or they're gone, else at the end of the round. |
| `"close"` | The casino is closing the table | Settle and release everyone, then return. |
| `None` | The timeout passed | Run clocks and animations. Call `next_event` at least every 0.1 s. |

Key names are the casino's own: `"up"` `"down"` `"left"` `"right"` `"enter"` `"esc"` `"tab"` `"backspace"`, `" "` for space, and any other character as itself (`"b"`, `"B"`, `"7"`, `"?"`).

#### `house`

| Call | What it does |
|---|---|
| `house.next_event(timeout=0.1)` | The next event, or `None` after `timeout` seconds. |
| `house.seats` / `house.people` | Everyone seated / the people (not Claude players). |
| `house.settle(seat, net, note="")` | One round's result for one seat. **Raises `ValueError`** if `net` would take more than `seat.balance`: check before you take a bet. Settling a seat you've already released still reaches their wallet: release a vanished (`gone`) seat at once, then settle its hand when the round resolves. |
| `house.award(seat, ids)` | Game trophies (§3.8). |
| `house.release(seat, reason="")` | The seat stands up: a person's session goes back to the lobby. |
| `house.hold(seat, held=True)` | This seat has a round in play (a hand the dealer hasn't finished). After a leave request the casino then waits up to 10 minutes, not 15 s, for you to settle and release it. Release clears the hold. |
| `house.remote` | A `RemoteTable` (§3.6) for the Claude players: `ask`, `open_betting`, `event`, `say`, exactly as in 1.x. Claude players also arrive as `"join"` events with `seat.kind == "ai"` and `seat.remote` set. |
| `house.say(text, seat=None)` / `house.messages()` | Table chat. |
| `house.closing` | True once the casino has asked the table to close. |

#### `Seat`

| Field | |
|---|---|
| `seat.id`, `seat.name`, `seat.label` | Stable id; the player's name; how to show them (`"Ada (AI)"` for Claude players). |
| `seat.kind`, `seat.is_person` | `"person"` or `"ai"`. |
| `seat.balance` | Their live balance. `settle` updates it. |
| `seat.console`, `seat.size` | *People:* a `rich.console.Console` sized to their terminal, and `(cols, rows)`. Draw that person's **whole screen** on it, usually with `Live(console=seat.console, screen=True, auto_refresh=False)`, one `Live` per person. |
| `seat.options` | *People:* their own game options (§3.7): the table's options with theirs on top. Use these, not `table["options"]`, for anything drawn on that person's screen (tile script, card style). |
| `seat.leaving`, `seat.gone` | Asked to leave; session vanished. |
| `seat.remote` | *Claude players:* their `RemotePlayer` (§3.6). |

#### Rules

- **MUST** draw each person's screen from their own seat: their cards visible and others' hidden, their bets and chips highlighted, their own cursor, chip size and open menus. Keep per-seat UI state in its own object (High Card's `SeatUI`), apart from the table.
- **MUST** use the same keys and the same screen as the game's `run()`, so a table plays the same alone or together.
- **MUST** let people join and leave between rounds, and handle `"leave"` promptly. The casino releases a seat itself 15 s after a leave request (2 s if gone), and reports it as a failure.
- **MUST** let any seated person start a round (deal, spin, come-out), and start one on its own a set time after the first bet or "ready", so nobody waits on one player.
- **MUST** settle every round with `house.settle`. A crash loses at most the unsettled round.
- **MUST NOT** touch `sys.stdin`, `sys.stdout`, `termios` or signals, or keep table state at module level. Several tables of the same game can run at once, in threads of one process.
- **MUST** fit every seat's screen at 80x24 and 140x40, and redraw within 0.1 s of a key.
- **SHOULD** keep `run()` for solo play and older casinos. `casino.shared.solo(run_shared, name, balance, table)` runs a shared game for one person on the terminal, if you'd rather not keep two front ends.

#### Testing

```bash
python -m casino.table_sim <repo> --people 3 --seconds 30 --show       # random keys, a leave, a drop, a join, a resize
python -m casino.table_sim <repo> --keys "0:right,0:enter,1:enter,1:d,wait:4,2:+join,0:-leave,close" --show
```

Each simulated person has a screen at their own size (80x24 and 140x40 by default). The report lists frames, rounds settled and balances, and fails on a crash, a seat the game didn't release, a refused settle, or a screen nobody got. `--snap DIR` saves each person's last screen.

## 4. Runtime environment

### 4.1 Terminal handover

Before `run()`, the casino stops its full-screen display, leaves the alternate screen, and puts the terminal back into normal (line-buffered, echoing) mode. The game gets a clean terminal.

- **MUST:** put the terminal back the same way before returning, **including on exceptions**: leave the alternate screen, restore `termios` settings, show the cursor, and stop any `rich.live.Live`. Use `try/finally`.
- **MUST:** stop or join any background threads (draw loops, timers) before returning.
- **SHOULD NOT:** print to the terminal after tearing down the game's own UI. Anything printed then is hidden behind the lobby straight away. Put end-of-game summaries inside the game's UI, for example on a "Results" screen before leaving.

### 4.2 Paths

The casino runs from its own root, so the working directory is **not** the game's directory.

- **MUST:** resolve every file path from the plugin's own location:

  ```python
  HERE = Path(__file__).resolve().parent
  settings = json.loads((HERE / "game_settings.json").read_text())
  ```

- **MUST:** write logs, saves, and models inside the plugin directory, never the casino root.

### 4.3 Imports

The casino loads `plugin.py` as the module `plugins.<key>.plugin`. The plugin's own directory is **not** on `sys.path`.

- `from . import mygame` works in `plugin.py`, because `plugins/<key>` resolves as a namespace package.
- A plain `import mygame` fails, and so do absolute imports *between* the game's own modules, e.g. `play_blackjack.py` doing `from tui import ...`.

Recommended approach: put the plugin directory on `sys.path` inside `run()`, then import lazily:

```python
def run(player_name, balance):
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from play_blackjack import ...
```

- **SHOULD:** avoid generic top-level module names (`tui`, `utils`, `strategy`, `config`). `sys.modules` is shared by all games, so two games each with a `tui.py` will collide, and the second one gets the first one's module. Prefix them (`bj_tui.py`) or keep the game inside a package (`blackjack/tui.py`).
- **SHOULD:** never import `casino.*` from a game. Games must stay usable on their own. *(See open question on a shared UI kit.)*

### 4.4 Startup cost

The casino runs every `plugin.py` at launch, before the lobby appears.

- **MUST:** keep `plugin.py`'s top level cheap. It should only define `PLUGIN_META` and `run`. Import heavy dependencies (PyTorch, NumPy, Matplotlib) **inside** `run()`.
- **MUST NOT:** do any I/O, prompts, or printing at import time.

### 4.5 Dependencies

- List them in the game's own `requirements.txt`. Players install them by hand (`pip install -r plugins/<key>/requirements.txt`).
- `rich` is guaranteed to be available because the casino depends on it.
- Pin nothing tighter than needed. All games share one environment.

---

## 5. Design guidelines

Games should feel like rooms in the same building. The reference implementation is `casino/tui.py`, which itself follows AI Blackjack's `tui.py`.

### 5.1 Layout

Full-screen Rich `Live` (`screen=True`), split into:

```
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ ♠ ♥ G A M E   T I T L E ♦ ♣                      Ian   $125   Round 4      ┃  header, size 3
┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛
╭─ Table ──────────────────────────────────────────╮╭─ Side panel ────────────╮
│                                                  ││ scores / log            │  body
│               green felt play area               ││ (42 wide; 46 at ≥150)   │
│                                                  ││                         │
╰──────────────────────────────────────────────────╯╰─────────────────────────╯
╭───────────────────────────────────────────────────────────────────────────────╮
│ Your move    H  Hit   S  Stand   D  Double   L  Leave table                   │  footer, size 4
╰─────────────────────────────────────────────────────────── Ctrl-C quits ──────╯
```

- **Header:** `box.HEAVY`, border `gold1`. Spaced-out title in `bold gold1` between suit symbols on the left. Player name, balance, and game state (round, shoe, spins…) on the right.
- **Body:** play area on felt. The side column appears only at width ≥ 100. Below that, a log strip about 7 rows tall sits under the play area.
- **Footer:** the current prompt plus key-caps. A one-line error flash goes above the prompt.
- **Overlays** (help, stats, settings) replace the play area in a `box.DOUBLE` panel with a `gold1` border, and close on any key.
- **Minimum size:** must stay usable at **80×24**. Switch to compact rendering (smaller art, fewer panels) instead of overflowing.

### 5.2 Palette

| Use | Style |
|---|---|
| Felt background / border | `on #0b3d2e` / `green4` |
| Titles, active seat, cursor `▶`, key-caps | `gold1` (key-caps: `bold black on gold1`) |
| Neutral panel borders | `grey42` (inactive `grey35`–`grey50`) |
| Secondary / hint text | `grey62` (dimmer: `grey50`) |
| Money, wins | `bold green` |
| Losses, errors | `bold red` / `red3` |
| Bots / AI elements | `cyan` |
| Selected row background | `on grey23` |
| Result badges | `bold black on gold1` (jackpot/blackjack), `on green3` (win), `on grey70` (push), `bold white on red3` (lose/bust) |

Chip colours follow casino convention: $1 white/grey, $5 red, $25 green, $100 black, $500 purple, $1K orange.

### 5.3 Text and numbers

- Money: `$1,250` for whole dollars, `$7.50` otherwise. Signed: `+$25` / `-$10`. Copy `money()` / `signed_money()` from `casino/tui.py`.
- Escape player-supplied text with `rich.markup.escape` before putting it in markup.
- Keep the voice short and table-side: "Place your bet", "Dealer stands on 17", "Leave table".

### 5.4 Controls

Single keypress input (cbreak mode); no "type a command and press Enter" except for amounts and names.

| Key | Meaning everywhere |
|---|---|
| `↑` `↓` / `k` `j` | Move cursor |
| `↵` / `Space` | Confirm / default action (show `(↵)` next to the default) |
| `Esc` / `Q` | Back out of a menu; at the table, **leave table** (confirm if a bet is live) |
| `Tab` | Cycle the side panel (scores ↔ log) |
| `?` | Help / rules overlay |
| `1`–`9` | Quick-pick from a numbered list |
| `Ctrl-C` | Hard exit (see §3.3; the casino rolls back) |

Game-specific actions use one memorable letter (`H` hit, `S` stand, `D` double, `P` split…). Always list every live key in the footer.

### 5.5 Feel

- Redraw only when something changes (draw thread plus a dirty flag, capped at about 30 fps). Don't auto-refresh the whole screen at a fixed rate.
- Animations are welcome, and every one **MUST** be skippable with any key. They should also be possible to turn off in the game's settings.
  - **Routine beats** (dealing or turning a card, moving a chip) stay under about 1 s each. The reference is Blackjack's card: it slides in face down (~0.35 s, cubic ease-out), then flips (~0.30 s) to show a blue back turning face up.
  - **A game's signature moment** (a roulette spin, a slot reel) may run up to about 4 s, easing out at the end. Roulette's ball spin is about 3.5 s.
- Settle the money before an animation starts, so Ctrl-C or a skip mid-animation still returns the exact balance.
- Hide information that hasn't been revealed yet: don't show totals or outcomes before the animation that reveals them finishes.
- Fall back to plain `input()` / `print` when stdin or stdout isn't a TTY (tests, pipes).

---

## 6. Game settings

Each game keeps its own `game_settings.json` in its directory for its defaults (decks, payouts, animation…).

The casino's `game_settings.json` holds the casino's settings and its **tables**. It's edited from the Settings page (G in the lobby), or by hand:

```json
{
  "init_balance": 500,
  "autosave": true,
  "allow_rebuy": true,
  "loan_amount": 500,
  "loan_rounds": 10,
  "enabled_plugins": ["ai_blackjack", "slot_machine"],
  "tables": [
    {"id": "ai_blackjack", "game": "ai_blackjack", "name": "Standard", "min_bet": 5, "max_bet": 500, "rules": {}},
    {"id": "bj_high_roller", "game": "ai_blackjack", "name": "High Roller", "min_bet": 100, "max_bet": 5000,
     "rules": {"num_decks": 2}},
    {"id": "bj_single_deck", "game": "ai_blackjack", "name": "Single Deck", "min_bet": 10, "max_bet": 500,
     "rules": {"num_decks": 1, "blackjack_payout": "6:5"}}
  ],
  "disabled_tables": ["bj_single_deck"]
}
```

| Key | Meaning |
|---|---|
| `enabled_plugins` | Optional game order in the lobby. Games not listed follow in folder order. |
| `tables` | Tables per game. `id` is lowercase `snake_case` and unique; `game` is the plugin key; `max_bet` may be `null`; `rules` only lists rules that differ from the game's defaults. A game with no entries here gets its default table. |
| `disabled_tables` | Table ids hidden from the lobby. A game's default table has the plugin key as its id. |
| `game_options` | *(v1.2)* Each game's options (§3.7) by plugin key, e.g. `{"mahjong": {"tile_script": "cantonese"}}`. Only values that differ from the game's defaults are stored. |

- A table whose `id` is the plugin key is that game's original table. Its stats stay under the plain game name, so adding more tables doesn't split the history.
- A table that fails validation isn't opened, and the reason is logged in the Casino Floor. Causes include an unknown rule, a bad value, `max_bet < min_bet`, a duplicate id, or a game that can't take tables. The game's other tables still open.
- Stats are kept per table ("Blackjack · High Roller") and totalled per game on the Stats page.
- *(v1.1)* A table of a multiplayer game (§3.6) may also set `remote_seats` (how many remote players it seats: 0 closes it to them; default and maximum: the game's `max_remote`) and `turn_seconds` (the turn clock: 15–300, default 60). These are the casino's settings, not game rules, so games don't declare them.

Older configs may contain `plugin_overrides`, which tables replaced. It was removed in 1.0, and the casino drops it on load.

---

## 7. Reference `plugin.py`

```python
"""Terminal Casino adapter for Coin Flip."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

PLUGIN_META = {
    "name": "Coin Flip",
    "description": "Call it in the air. Pays even money.",
    "min_bet": 1.0,
    "version": "1.2.0",           # semver; if git-tracked, tag the release v1.2.0 (§2.1)


    "rules": {                    # optional: lets the casino run several tables (§3.5)
        "payout": {"type": "choice", "label": "Pays", "choices": ["1:1", "9:10"], "default": "1:1"},
    },
}


def run(player_name: str, balance: float, table: dict | None = None) -> float:
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from coinflip_game import CoinFlipGame        # lazy import: keeps lobby startup fast

    table = table or {"name": PLUGIN_META["name"], "min_bet": PLUGIN_META["min_bet"], "max_bet": None,
                      "rules": {"payout": "1:1"}}
    game = CoinFlipGame(player=player_name, balance=balance, root=HERE, table=table)
    try:
        return game.play()                          # returns when the player picks "Leave table"
    except KeyboardInterrupt:
        return game.balance                         # treat Ctrl-C as leaving, keep the winnings
    finally:
        game.ui.stop()                              # always give the terminal back clean
```

---

## 8. Compliance

### 8.1 Automated check

Run the compliance check before adding a game, and again before each release:

```bash
python -m casino.check ~/code/my_game                 # a game folder anywhere, before adding it
python -m casino.check ~/code/MyGame --key my_game    # if the folder name isn't the key it'll be installed as
python -m casino.check ai_blackjack                   # an installed game, by key
python -m casino.check                                # every installed game
```

Run it from the casino root. It prints a report for each game and a verdict: **Ready to add**, **Can be added with warnings**, or **Not compliant**. The exit code is `1` if any game has errors, so it can run in CI.

**The casino runs the same checks at startup.** A game with **any error is not loaded**. The reason, and the command to run, appear in the Casino Floor log. Warnings don't block a game, but the log line still points you at the check.

| Check | Level | Spec |
|---|---|---|
| `plugin.py` at the folder root; key is lowercase `snake_case` | error | §2 |
| `plugin.py` parses; never calls `sys.exit` / `exit` / `quit` / `os._exit` / `raise SystemExit` | error | §3.2 |
| `PLUGIN_META` is a dict with `name`, `description`, `min_bet` (number ≥ 0) and semver `version` | error | §3.1, §2.1 |
| `name` > 24 chars, `description` > 60 chars, unknown `PLUGIN_META` fields (typos) | warning | §3.1 |
| `run` exists and accepts `(player_name, balance)` | error | §3.2 |
| `rules` (if declared) is well-formed: types, labels, choices, bounds, valid defaults | error | §3.5 |
| `rules` declared but `run()` has no `table` parameter | error | §3.5 |
| `multiplayer` (if declared) has a valid `mode` and a `max_remote` of 1–7, and `run()` has a `remote` parameter | error | §3.6 |
| `options` (if declared) is a valid schema, like `rules`, and `run()` has a `table` parameter. `preview_option` (if defined) renders every choice and both bool values without raising or printing, in under 0.25 s | error | §3.7 |
| `trophies` (if declared) is a list of 1–16 with valid, unique ids, names ≤ 24 and descs ≤ 64 characters, and `run()` has a `table` parameter | error | §3.8 |
| `render_view` (if defined) takes `(view, width, height)`, and draws every view in `sample_views.jsonl` at 80×17 and 140×33 without raising or printing, within the height, in under 0.1 s | error | §3.9 |
| Each configured table: valid id (unique), name, `min_bet`, `max_bet >= min_bet`, only declared rules with valid values, game accepts tables *(checked at startup, on save, and by the dev check; a bad table is skipped, not the whole game)* | error | §6 |
| `plugin.py` imports without raising, exiting, printing or calling `input()` | error | §4.4 |
| No heavy modules (PyTorch, NumPy, Matplotlib, pandas…) imported at module level | error | §4.4 |
| Import takes longer than 0.3 s | warning | §4.4 |
| Top-level module names don't shadow the standard library, use `casino`/`plugins`, or clash with another installed game | error | §4.3 |
| Generic top-level module names (`tui`, `utils`, `strategy`…) | warning | §4.3 |
| Game repo (checking a repo path): a version tag at HEAD matches `version`; `v<version>` isn't on a different commit | error | §2.1 |
| Game repo (checking a repo path): release isn't tagged; uncommitted changes | warning | §2.1 |
| `requirements.txt` and `CHANGELOG.md` present *(dev check only)* | warning | §4.5, §2.1 |
| Exit calls elsewhere in the game's code, outside `if __name__ == "__main__":` *(dev check only)* | warning | §3.2 |

When two installed games clash on a module name, the game whose folder sorts **later** is the one blocked.

### 8.2 Manual checklist

The automated check can't play the game. Before enabling a game, also confirm:

- [ ] `python -m casino.check <game>` passes with no errors, and any warnings are understood.
- [ ] `version` was bumped from the last version the casino had.
- [ ] If git-tracked: the release tag is pushed to the game's remote.
- [ ] The game opens from the lobby, plays a round, and **Leave table** returns to the lobby with the right balance (check the Stats page records it).
- [ ] Opening the game twice in one session works (no leftover state).
- [ ] Ctrl-C in the middle of a round returns to the lobby with a clean terminal and an intact lobby display.
- [ ] A forced exception inside the game shows the error in the lobby and rolls the balance back.
- [ ] `sys.exit` / `quit` can't be reached from `run()` (follow up any "Exits in game code" warnings).
- [ ] All file reads and writes are relative to the plugin dir; nothing new appears in the casino root.
- [ ] *(Multiplayer games)* `python -m casino.remote_sim <game>` plays 50 rounds cleanly with 1 and with `max_remote` players, including timeouts and players leaving mid-round.
- [ ] *(Multiplayer games)* Every `view` was read once by hand for hidden information.
- [ ] *(Games with options)* Each option, changed on the Settings page, shows in the preview and takes effect at the next table visit.
- [ ] *(Games with trophies)* Each trophy was earned once in play (a debug seed is fine) and shows on the Stats page; remote players get theirs through `remote.award`.
- [ ] *(Games with `render_view`)* The guest's screen was looked at with `scripts/guest_view.py` at 80×24 and 140×40, in every phase, and matches what that seat should see.
- [ ] The balance can never go negative, and no money is created for the human player.
- [ ] Usable at 80×24 and at ≥100 columns with the side panel.
- [ ] If it supports tables: a bet below `min_bet` or above `max_bet` is refused, and every declared rule visibly changes play.
- [ ] Footer lists every live key; `Esc`/`Q` leaves; `?` shows the rules.
- [ ] The game still runs on its own outside the casino.

---

## 9. Ideas for later versions

Not part of the v1.0 contract. Each would arrive as an optional addition in a 1.x spec, or wait for 2.0 if it would break existing games.

1. **Ctrl-C semantics.** Should the casino keep the game's last known balance instead of rolling back? That would need games to report their balance as it changes (e.g. a callback), so rollback is the simpler default for now.
2. **Explicit exit exception.** Provide `casino.GameExit(balance)` so deeply nested game code can leave without threading a return value up? It would conflict with "games don't import `casino.*`", so the alternative is for games to define their own internal exception and catch it in `plugin.py`.
3. **Richer return value.** Return `{"balance": ..., "rounds": ..., "biggest_win": ...}` so the casino's stats screen can show per-game detail? Stay backwards compatible by still accepting a bare float. *Trophies arrived in v1.3 (§3.8); per-game stats beyond those are still an idea.*
4. **Shared UI kit.** Move the house style (`money`, key-caps footer, header, palette, key reader) into a small standalone package both the casino and the games depend on, instead of copy-paste.
5. **Module isolation.** The loader could run each plugin with a scoped `sys.path` and clear its modules from `sys.modules` afterwards, which would remove the collision rule in §4.3.
6. **Plugin API version.** Add `PLUGIN_META["api"] = 1` so the loader can reject or adapt to older plugins once the contract changes.
