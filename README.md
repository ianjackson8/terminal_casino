<p align="center">
  <img alt="Terminal Casino: one wallet, every table, right in your terminal" src="docs/assets/brand/banner.svg" width="100%">
</p>

<p align="center">
  <img alt="Version 2.1.0" src="https://img.shields.io/badge/version-2.1.0-FFD700?style=flat-square&labelColor=0B3D2E">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-0B3D2E?style=flat-square&logo=python&logoColor=FFD700">
  <img alt="Built with Rich" src="https://img.shields.io/badge/built%20with-rich-0B3D2E?style=flat-square">
  <img alt="Games: 8" src="https://img.shields.io/badge/games-8%20%C2%B7%20blackjack%20%C2%B7%20roulette%20%C2%B7%20baccarat%20%C2%B7%20craps%20%C2%B7%20slots%20%C2%B7%20hold'em%20%C2%B7%20video%20poker%20%C2%B7%20mahjong-FFD700?style=flat-square&labelColor=0B3D2E">
  <img alt="Tables: 26" src="https://img.shields.io/badge/tables-26-FFD700?style=flat-square&labelColor=0B3D2E">
  <img alt="Plugin spec v1.2" src="https://img.shields.io/badge/plugin%20spec-v1.2-D72027?style=flat-square">
</p>

<p align="center">
  <a href="#a-tour">Tour</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#games">Games</a> ·
  <a href="#adding-a-game">Add a game</a> ·
  <a href="docs/GAME_SPEC.md">Plugin spec</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

**Terminal Casino** is a casino floor that runs in your terminal. Slide through the games in the lobby, pick a table, play, and walk back out with your winnings. One wallet follows you to every game, and your profile remembers your bankroll, your stats and every hand you've played.

The games aren't built into the casino. Each one is its own project, added as a plugin. The casino owns the lobby, the wallet and the bookkeeping. A game only has to take a balance, play, and hand a balance back. A compliance checker makes sure it plays by the rules before the casino lets it in.

<picture>
  <img alt="The lobby carousel: Blackjack in a big gold-framed card in the middle, Roulette and Baccarat dimmed on either side, with Blackjack's three tables (Standard, High Roller, Single Deck) listed underneath, a wallet panel and the Casino Floor log" src="docs/readme/lobby.svg" width="100%">
</picture>

The lobby is a carousel. The game you're on sits in the middle in a gold frame, with its neighbours dimmed on either side. `←` `→` slides to the next game, `↑` `↓` picks one of its tables, and `↵` sits you down.

## What it does

- **Runs a casino floor, not a menu.** Blackjack, Roulette, Baccarat, Craps, Slots, Texas Hold'em, Video Poker, Mahjong and Coin Pusher, each at one or more tables, like a $5 table, a high-roller room and a single-deck variant. Each table has its own stakes and rules.
- **Keeps one wallet across every game.** Your balance moves from table to table, and the casino records every result.
- **Remembers you.** Type your name and you're back where you left off: balance, lifetime stats, history and trophies, ranked on a leaderboard. It autosaves, or you can save by hand.
- **Lets anyone add a game.** Drop a folder into `plugins/`, run the checker, and it's on the floor. Games stay runnable on their own.
- **Lives entirely in the terminal.** It's full-screen and driven by single keys. Cards slide in and flip, the roulette ball runs the rim and drops into a pocket, and every game shares the same look and controls.

## A tour

### Pull up a chair

<picture>
  <img alt="The welcome screen: chip stacks, dice and a 777 slot reel on green felt, a list of regulars with their balances, and a name prompt" src="docs/readme/welcome.svg" width="100%">
</picture>

Type a name to sit down. Regulars are listed with their balance and when they last played. A returning name, in any capitalisation, picks up their profile. A new name buys in fresh.

### At the table

<picture>
  <img alt="AI Blackjack at the High Roller table: the dealer shows a 9, the player holds A♠ 7♦ for soft 18 with a $200 bet, and the footer offers Hit, Stand, Double, Rules and Leave table" src="docs/readme/blackjack.svg" width="100%">
</picture>

Choosing a table hands the terminal to the game. Here, [AI Blackjack](https://github.com/ianjackson8/ai_blackjack) is playing the High Roller table: 2 decks, no insurance, and bets from $100 to $5,000. That table also deals up to three hands at once, with Perfect Pairs and 21+3 side bets. The casino passed it those settings. Leave the table and you're back in the lobby with your new balance, logged and saved.

### Roulette

<picture>
  <img alt="Roulette at the European table: the ball has landed on 17 black at the front of the wheel, a straight-up bet on 17 wins +$1,075, and the Bets and History panels show each payout and the last seven numbers" src="docs/readme/roulette.svg" width="100%">
</picture>

Move around the layout and drop chips on straight-ups, splits, streets, dozens and colours. Then spin. The ball runs the rim for about three seconds, drops, bounces through a couple of pockets and settles. Nothing is revealed until it lands. Tables can run a European or American wheel, with or without la partage.

### Baccarat

<picture>
  <img alt="Baccarat at a $5–$500 Mini Baccarat table: the Player wins 5 to 2 on a third card, the $100 Player bet pays +$100, the lost $10 Tie bet is a dimmed chip pile, and the Big Road and Bead Plate scoreboards track the shoe" src="docs/readme/baccarat.svg" width="100%">
</picture>

Punto Banco: back the Player, the Banker or a Tie, plus optional pair bets. The cards slide in and flip one by one, with the third-card rules played out for you. Big Road and Bead Plate scoreboards follow the shoe. Tables can change the decks, the Banker's commission and the Tie payout.

### Craps

<picture>
  <img alt="Craps at the Standard table, laid out like a real craps table: the point is 6, a hard eight has just been thrown onto the felt for +$70, the Place 8 and Hard 8 pay, a Come bet with odds sits in the 5 box, the lost Field bet is struck through, and the props panel shows the hardways, one-roll bets and C·E" src="docs/readme/craps.svg" width="100%">
</picture>

You're the shooter at a table laid out like the real thing. Six number boxes each have a LOSE, number and WIN strip. Below them are the Don't Come bar, Come, the Field, the Don't Pass bar and the Pass Line with its odds. A props panel holds the hardways, Seven, Craps, the one-roll bets and C & E. Walk the cursor over the felt and drop chips, then throw. The dice are flung in from the right, hit the back wall, bounce and tumble to a stop, and nothing pays until they land. Contract bets roll out before you leave, so the balance you take back is always exact. Tables set the maximum odds (1x up to 10x), what the Field's 12 pays, and whether props are on offer.

### Slots

<picture>
  <img alt="Slots on the Main Floor: five reels of pixel-art symbols with two Wilds, a $5 spin paying $30 across 8 lines, the matching pays highlighted in the pay table, and the machine log listing each winning line" src="docs/readme/slots.svg" width="100%">
</picture>

<picture>
  <img alt="The Gem Mine machine: a 5×4 grid of pixel-art gems, a $1 spin that cascades four times with the multiplier climbing to ×5 for a BIG WIN of $24.88, each cascade listed in the machine log" src="docs/readme/slots-gem-mine.svg" width="100%">
</picture>

Four machines, each with its own cabinet, art and mechanics. A table picks the machine:

| Machine | How it plays |
|---|---|
| **Diamond Sevens** | Five reels and up to 20 lines, Wilds, and Diamond scatters: 3 or more award 10 free spins at double pay |
| **Gem Mine** | 5×4 reels, 1,024 ways. Wins shatter and the gems cascade down, and each cascade raises the multiplier ×1 → ×2 → ×3 → ×5 |
| **Brass Bell** | A classic 3-reel mechanical with a lever: blanks, mixed bars, lone cherries, and 2× wilds that multiply |
| **Night Sky** | Star wilds walk one reel left on every respin, and stars that meet merge into a 2× (up to ×10) |

A spin only gets a **WIN** badge when you come out ahead: one that pays back less than it cost just says "Paid". A cascade or a respin chain is judged as a whole. Autoplay runs a set number of spins, and any key stops it. Each table sets its machine, its paylines, its payback (92%, 95% or 97%, exact or measured and tested) and whether autoplay is allowed.

### Texas Hold'em

<picture>
  <img alt="Texas Hold'em at the $1/$2 No-Limit table: a six-seat table where four bots have folded, Alex wins a $50 pot with a pair of nines against Ruby's 4♦ 5♦ at showdown, with WIN and LOSE badges by net and a Players panel of stacks and stats" src="docs/readme/poker.svg" width="100%">
</picture>

No-limit or pot-limit Hold'em against up to five bots, on easy, normal or hard. Cards slide in and flip, the bots take a moment to think (any key hurries them), and the showdown is revealed card by card. A table's minimum is its **big blind**, and its maximum is the **max buy-in**. You sit down with up to the max buy-in, the rest of your balance stays in your wallet and tops your stack up between hands, so you never risk more than the buy-in on one hand. Leaving mid-hand folds your cards, and the bots play it out without you. Tables set the seats (2–6), the betting, the rake and how good the bots are.

### Video Poker

<picture>
  <img alt="Video Poker at the Jacks or Better 9/6 table: the paytable on top with the Full House row lit, five cards below, a WIN badge for a full house paying 45 coins, and a session panel" src="docs/readme/video-poker.svg" width="100%">
</picture>

A draw-poker machine: bet 1–5 coins, hold cards with `1`–`5`, then draw. The paytable is always on screen, and the row you hit lights up. Tables pick the game (Jacks or Better, Bonus Poker or Deuces Wild), full or short pay, and whether you can press `H` for the best hold, worked out exactly. The table minimum is the coin. A royal flush on five coins pays the 4,000-coin bonus. Every paytable's return with perfect play is calculated exactly: Jacks or Better 9/6 returns 99.54%, and full-pay Deuces Wild 100.76%.

### Mahjong

<picture>
  <img alt="American Mahjong at the American table: three opponents' boxes with LOSE badges, the MAHJONG reveal of Alex's self-drawn Any Like Numbers hand (L3, x30) for 30 points, Alex's 14 tiles along the bottom with their Chinese characters, and a Closest hands panel and table log on the right" src="docs/readme/mahjong.svg" width="100%">
</picture>

Four-player mahjong against three bots, in two styles. **American** is played with jokers, the Charleston and an original card of 70 hands, the Terminal Casino 2027, written for this game. `C` shows the card with your closest hands at the top and the tiles each one still needs. **Cantonese** (Hong Kong) is played with chows, pungs and kongs, flowers and seasons, and faan scoring with every win counted line by line; `W` shows which discard gets you closest to ready, and which tiles win and for how many faan. Bots pick their hands, call discards and play safe on easy, normal or hard. You pay and collect at the end of each hand, and nobody pays more than they have. Leaving mid-hand makes your hand dead, and the bots finish it without you. Up to three Claude players can take the bots' seats; if you leave while one is in the hand, the hand is called off and nobody pays. Every tile carries its Chinese character. On the Settings page you can switch the tiles between English (5C over 萬), Simplified, Traditional and Cantonese (Hong Kong names: 索, 紅中, 發財), with a preview. The wall is a real square ring around the discards. The dice pick where it breaks, and you draw clockwise from there; kong and flower replacements come off the far end. Tiles slide from the wall to the players and out to the discards as they're played. Tables set the stake (what a 25-point hand pays in American, what a point pays in Cantonese), the minimum and limit faan, who pays for a discard, and how good the bots are.

### One house style

Every game follows the same house style from the [plugin spec](docs/GAME_SPEC.md#5-design-guidelines):
- a gold header showing the table and its limits
- cards that slide in face down and flip
- chip stacks for your bets, and WIN / LOSE badges
- `?` for the rules, `Q` to leave, and a session summary on the way out

It looks right on any terminal. **Appearance** in Settings is *Auto* (it follows your terminal's background),
*Dark* (the casino paints its own dark background) or *Light* (suited to a white terminal: text that would be
too light there is darkened). Colours are converted to what your terminal can show, so 256-colour terminals
like macOS Terminal draw the felt green, not teal. Friends get their own Appearance in their Settings.

### Tables, configured by the house

<picture>
  <img alt="The table editor for the Single Deck table: name, minimum and maximum bet, and the four blackjack rules (decks, double after split, splits per hand, insurance)" src="docs/readme/table-editor.svg" width="100%">
</picture>

Open **Settings** (`G`) to add, duplicate, edit or close tables. Each game declares the rules it accepts, and the editor offers exactly those: on/off switches, lists to pick from, and numbers with limits. Anything you don't change stays at the game's default. The game then enforces the table's limits and rules. Games can also offer their own options, such as the characters on Mahjong's tiles. These are listed under the game with a ⚙, apply at every table, and show a live preview as you change them.

### Friends at the table

Your casino is a real place friends can walk into. Run it as usual; on their computer, in their copy of the casino:

```bash
python main.py --join 192.168.1.20 K7P-Q2M     # the address and code from your lobby
```

They get the same casino you do: the carousel, the Bar, Stats, their own trophies and every game's full screen. They can play anything, whether you're playing or not. At shared tables (Hold'em, Blackjack, Mahjong, Roulette, Craps, Baccarat, Coin Pusher) everyone sits at the same table, each seeing it from their own seat. You can walk over to their table, or they can join yours. The carousel shows who's where. Slots and Video Poker are everyone's own machines.

**Casino chat:** press `` ` `` anywhere, in the lobby or at any table, to open one public chat room on the right of the screen. Type and press Enter to send. Esc stops typing, and `` ` `` again hides the panel. While it's hidden, new messages pop up at the top right for a few seconds. Claude players at the tables are in the room too. **Send money** (`$` in the lobby) gives some of your balance to anyone else in the casino. If they're in the middle of a game, it's added when they get back to the lobby. Gifts don't count as winnings, so nobody's net or leaderboard place moves. Each table in the lobby shows how many seats are taken, like `3/6 ●●●○○○`.

They use their own profile (with an optional PIN), a dropped connection picks up where it left off, and `python main.py --serve` keeps the casino open without a window of your own. Turn on **Friends on network** in Settings for other computers; without it, `--join` works from another terminal on yours. See [docs/MULTIPLAYER.md §9](docs/MULTIPLAYER.md#9-friends-at-the-table-20-the-shared-casino).

### Stats

<picture>
  <img alt="The Stats overview: lifetime numbers, this visit's numbers, and a balance chart that dips and then climbs" src="docs/readme/stats.svg" width="100%">
</picture>

<picture>
  <img alt="The Stats Games tab: Blackjack totals with a row for each table, showing played, wins, losses, win rate, net, best, worst and time" src="docs/readme/stats-games.svg" width="100%">
</picture>

Five tabs: **Overview** (lifetime and this visit, plus a balance chart), **Games** (per table, totalled per game), **History** (every result, newest first), **Trophies** (18 for the casino, plus a set for every game: three the casino awards, Regular, Big Night and In the Black, and the game's own moments, such as a natural at Blackjack, The Hammer at Hold'em or Thirteen Orphans at Mahjong; a few are secret) and **Leaders** (every saved player, ranked by lifetime net). The top five also appear on the welcome screen.

### The loan shark

Run out of chips and there's no rebuy. Press `R` and Vinnie "The Vig" comes over to your table with a cigar and an offer: $500 now, $600 back within 10 rounds (a round is one visit to a table).

- **On time:** he tips his hat from the bar, then gets more pointed as the due date gets close. Press `P` in the lobby to pay him all or part of what you owe.
- **Late:** 10% interest compounds every round you play past the due date, and the threats get darker.
- **Ten rounds late:** his boys take every chip you have and put it toward the debt.
- **Broke again:** he'll lend more on the same due date, up to a limit, then cut you off.
- **He remembers:** pay on time and his next loan costs 15%, then 10%. Get collected and it's 25%, then 30%. He waits by the door when you come back owing him, and shows up when you win big.

What you owe counts against your lifetime net, so the 20% fee and any late interest are real losses. The loan amount and term are in Settings, and the loan shark can be switched off there.

### Claude at the table

A Claude Code session can pull up a chair: it picks its own name, asks to join, and plays at your table with its own wallet, its own line on the leaderboard (tagged **(AI)**), and table chat. You approve every join. Your seat works as usual, and Claude's seat shows its stack, its bets and a "thinking…" countdown. A 60-second turn clock makes the safe move if Claude takes too long.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-mcp.txt
claude mcp add -s user terminal-casino -- "$PWD/.venv/bin/python" "$PWD/casino_mcp.py"
```

Claude Code starts the server with the Python you name here, so point it at one that has `mcp` installed. `-s user` makes it available in every folder. If `/mcp` shows it as failed, its log names the missing package.

Start the casino and sign in. Then, in another terminal, open Claude Code and ask it something like *"Join my blackjack table and play until you're up $200 or broke."* The design, including the tools Claude gets, is in [docs/MULTIPLAYER.md](docs/MULTIPLAYER.md).

The Players section of the Wallet panel shows who's at the casino, and Settings has **Auto-approve AI** for players you've already let in. Six games support AI players (GAME_SPEC §3.6). At Blackjack, Claude takes one of up to three seats beside you and plays its own hand against the dealer. At Texas Hold'em it takes a seat and only ever sees its own cards. At Roulette, Baccarat and Craps it bets in each betting window, and in Craps it shoots when the dice come round. At Mahjong, up to three Claude players take the bots' seats, see only their own tiles, and pass, call and discard alongside you.

### The bar

Press `B` to visit Lou. Each drink adds to your buzz, and your buzz sets your luck:

| Buzz | 1 | 2 | 3–4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| Luck | +1 | +2 | **+3** | +1 | −1 | −3 | −5 |

- **Lucky:** after a winning round there's a 10% chance per point of luck of a hot-streak bonus, 10% of the win (up to $25).
- **Drunk:** after any round there's the same chance of a fumble: you knock over chips or overtip the dealer, 10% of the round (up to $50).
- **It wears off:** buzz drops a step every round you play, and you start each visit sober.
- **Lou keeps it honest:** two drinks between rounds at most, and soda only once you're drunk. Luck never changes a game's odds, only these small casino-side extras, and on average a drink costs more than the luck it buys.

Soda ($2) brings you down a step. Beer is $6, a martini $15, and top-shelf whiskey $30.

### A bouncer for plugins

<picture>
  <img alt="python -m casino.check ai_blackjack: thirteen passing checks and a 'Ready to add' verdict" src="docs/readme/check.svg" width="100%">
</picture>

`python -m casino.check` tests a game against the [plugin spec](docs/GAME_SPEC.md) before it goes in. The casino runs the same checks at startup and won't open a game that fails. It checks:

- the game's metadata and its `run()` signature
- that `plugin.py` imports without printing, prompting or loading heavy libraries
- that it never calls `sys.exit`
- module names that would clash with another game or the standard library
- that its version matches its git tag
- every table configured for it

## How it works

```mermaid
flowchart LR
  you(["🧑 Player"]) --> lobby

  subgraph casino ["Terminal Casino"]
    lobby["Lobby<br/>tables by game"]
    wallet[("Profile<br/>balance · stats · history")]
    settings["Settings<br/>tables · rules · limits"]
    check{{"Compliance<br/>check"}}
    lobby <--> wallet
    settings --> lobby
  end

  subgraph plugins ["plugins/"]
    bj["ai_blackjack<br/>v5.3.1"]
    next["your game"]
  end

  check -. "at startup" .-> bj
  check -. "at startup" .-> next
  lobby == "run(name, balance, table)" ==> bj
  bj == "balance" ==> lobby
```

| Piece | What it does |
|---|---|
| [`main.py`](main.py) | Sign-in, lobby loop, hands the terminal to a game and takes it back |
| [`casino/tui.py`](casino/tui.py) | Full-screen Rich UI: header, felt, wallet, Casino Floor log, key-cap footer |
| [`casino/tables.py`](casino/tables.py) | Tables: build them from config, validate rules and stakes |
| [`casino/profiles.py`](casino/profiles.py) | One JSON profile per player in `profiles/`; per-table stats and history |
| [`casino/pages.py`](casino/pages.py) | The Stats and Settings pages, and the table editor |
| [`casino/compliance.py`](casino/compliance.py) | Checks a game against the spec; used at startup and by `casino.check` |
| [`casino/loader.py`](casino/loader.py) | Finds games in `plugins/` and loads the ones that pass |

**The contract** is two things in a game's `plugin.py`:

```python
PLUGIN_META = {"name": "Blackjack", "description": "Beat the dealer to 21.", "min_bet": 1.0, "version": "5.2.0",
               "rules": {"num_decks": {"type": "int", "label": "Decks", "default": 6, "min": 1, "max": 8}}}

def run(player_name: str, balance: float, table: dict | None = None) -> float:
    ...   # play until the player leaves, then return their balance
```

## Quickstart

**Download and play:** grab `terminal-casino-<version>.zip` from the [latest release](https://github.com/ianjackson8/terminal_casino/releases). It has the casino and every game in one download.

```bash
unzip terminal-casino-*.zip && cd terminal-casino-*/
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt     # the casino itself only needs rich
pip install torch numpy             # for AI Blackjack
python3 main.py
```

**Or clone the repo.** The games aren't stored in git. The first time you run `python3 main.py`, the casino downloads its release's games bundle (about 0.5 MB), checks it against the checksum in `games.lock`, and unpacks it into `plugins/`. You don't need to do anything.

```bash
git clone https://github.com/ianjackson8/terminal_casino.git && cd terminal_casino
pip install -r requirements.txt && python3 main.py
```

### Controls

| Key | Lobby | Everywhere |
|---|---|---|
| `←` `→` / `h` `l` | Slide to the previous / next game | |
| `↑` `↓` / `k` `j` | Pick one of the game's tables | Move |
| `↵` or `1`–`9` | Sit down at the table | Confirm |
| `S` | Stats | |
| `G` | Settings (tables, rules, profiles) | |
| `?` | The welcome page with every key | |
| `B` | The bar | |
| `R` | Visit the loan shark, when you can't afford any table | |
| `P` | Pay the loan shark back, while you owe him | |
| `Q` / `Esc` | Cash out | Back |
| `Ctrl-C` | Cash out (and autosave) | |

### Coin Pusher

A shared coin pusher: everyone at the table drops coins onto the same shelf, so the pile one player builds can pay out for another. Aim the chute with `←`/`→` and drop with `Space` (`A` drops automatically). The bar sweeps back and forth, and whoever's coin started a push collects whatever goes over the front edge. Coins that fall off the sides are the house's. Gold coins and a rare jackpot token drop onto the shelf now and then. Each coin costs the table's bet. The middle chutes, timed to the bar pulling back, return the most: about 92% for any chute at any time, about 94.5% from the middle and about 96% timed well (measured over 2 million drops). On the Settings page the coins can be drawn as coins, dots or plain text.

## Games

| Key | Game | Version | Tables | Source | Extra requirements |
|---|---|---|---|---|---|
| `ai_blackjack` | Blackjack | 5.6.0 | Standard · High Roller · Single Deck · Side Bets | [ai_blackjack](https://github.com/ianjackson8/ai_blackjack) | `pip install torch numpy` |
| `roulette` | Roulette | 1.5.1 | European · American · High Roller · La Partage | bundled with the release | — |
| `baccarat` | Baccarat | 1.4.2 | Main table (Punto Banco) | bundled with the release | — |
| `craps` | Craps | 1.4.1 | Standard · High Roller · 10x Odds | bundled with the release | — |
| `slots` | Slots | 1.2.1 | Main Floor · High Limit · Single Line (Diamond Sevens) · Gem Mine · Brass Bell · Night Sky | bundled with the release | — |
| `poker` | Texas Hold'em | 1.3.2 | $1/$2 No-Limit · $5/$10 Pot-Limit · Heads-Up High Roller | bundled with the release | — |
| `video_poker` | Video Poker | 1.1.0 | Jacks or Better 9/6 · Bonus Poker · Deuces Wild | bundled with the release | — |
| `mahjong` | Mahjong | 1.6.1 | American · High Stakes · Cantonese · Cantonese High Stakes | bundled with the release | — |
| `coin_pusher` | Coin Pusher | 1.1.1 | Arcade · Classic (no jackpot) · High Roller ($10 coins) | bundled with the release | — |

## Adding a game

1. **Build it to the [plugin spec](docs/GAME_SPEC.md).** Add a `plugin.py` with `PLUGIN_META` and `run()`. Optionally declare rules so the casino can run it at several tables.
2. **Check it** from anywhere, before it's in the casino:
   ```bash
   python3 -m casino.check ~/code/my_game
   ```
3. **Add it.** Tag a release in the game's own repo, then lock that version (the repo can be local; it doesn't need to be on GitHub):
   ```bash
   python3 scripts/games.py set my_game v1.0.0 --source ~/code/my_game
   ```
   This records the game in `games.lock` and installs it into `plugins/my_game`. To update a game later, `set` it to a new tag. For your own work in progress, put a checkout in `plugins/my_game` directly; the casino never replaces a folder it didn't install.
4. **Open tables** for it in Settings (`G`), or in `game_settings.json`:
   ```json
   {"id": "bj_high_roller", "game": "ai_blackjack", "name": "High Roller",
    "min_bet": 100, "max_bet": 5000, "rules": {"num_decks": 2, "allow_insurance": false}}
   ```

## Project layout

```
main.py                 entry point: sign-in, lobby, running tables
game_settings.json      casino settings and tables
casino/                 the casino: UI, tables, profiles, pages, loader, compliance check
games.lock              which version of each game this casino version ships with, and the bundle's checksum
plugins/<key>/          one folder per game, installed from games.lock (not stored in git)
profiles/               saved players (gitignored)
docs/GAME_SPEC.md       the plugin spec
docs/readme/            README screenshots, generated by scripts/readme_screens.py
scripts/                readme_screens.py: re-renders those screenshots from the real UI
                        game_review.py: plays a game in an emulated terminal to review it (pip install -r requirements-dev.txt)
                        games.py: lock game versions, sync plugins/, build and publish a release
```

The screenshots above are real renders of the UI, not mock-ups. Regenerate them after a UI change with `python3 scripts/readme_screens.py`.

## Roadmap

The current release is **1.4.0**. See the [changelog](CHANGELOG.md) for what's in it and the game versions it ships with. The [plugin spec](docs/GAME_SPEC.md) is at v1.3: v1.0 is frozen, v1.1 adds optional remote players, v1.2 optional game options and v1.3 optional game trophies and views for people, so a game built to any of them keeps working in every 1.x release.

| | Milestone |
|---|---|
| ✅ | Plugin loader and full-screen lobby |
| ✅ | Profiles, saving, stats and settings |
| ✅ | A loan shark instead of rebuys |
| ✅ | Plugin spec and compliance check, enforced at startup |
| ✅ | AI Blackjack, the first game |
| ✅ | Several tables per game, with stakes and rules set by the house |
| ✅ | Roulette: European and American wheels, la partage, a ball-and-wheel spin |
| ✅ | Baccarat: Punto Banco with Big Road and Bead Plate scoreboards |
| ✅ | Craps: the full layout with odds, place bets and props; you're the shooter |
| ✅ | Slots: four machines (Diamond Sevens, Gem Mine, Brass Bell, Night Sky), with a tested payback per table |
| ✅ | Texas Hold'em: no-limit and pot-limit against bots, side pots, rake, heads-up |
| ✅ | One house style across every game; carousel lobby |
| ✅ | Games ship with each release as one bundle; a clone installs them on first launch |
| ✅ | 1.0: plugin spec frozen; legacy `plugin_overrides` setting removed |
| ✅ | 1.1: the bar, achievements, a leaderboard, a first-time welcome, more from Vinnie |
| ✅ | Video Poker: Jacks or Better, Bonus Poker, Deuces Wild, with exact hold hints |
| ✅ | Blackjack side bets (Perfect Pairs, 21+3) and up to three hands |
| ✅ | 1.2: Claude Code sessions join as AI players through an MCP server, at five games |
| ✅ | 1.3: Mahjong, American with an original card and Cantonese with faan scoring, with AI players |
| ✅ | 1.4: trophies for each game, from the casino and from moments the games report |
| ✅ | 1.4: friends at your table from their own computers on your home network (preview) |
| ✅ | 2.0: a shared casino on your computer: everyone gets the full interface, tables run with or without you, and anyone can hop between them ([plan](docs/plans/2.0-shared-casino.md)) |
| ✅ | 2.2: Coin Pusher, a shared machine everyone drops coins into |
| ⬜ | 2.3: a living casino: background players who come and go with the time of day, and watching a full table until a seat opens |
| ⬜ | 2.4: the prize counter: a claw machine, prizes and trophies to buy, and name styles |
| ⬜ | 2.5: languages: English, German (Deutsch), Chinese (中文, simplified) and Russian (Русский), across the casino and every game |
| ⬜ | More games: keno, three card poker, sic bo… |
| ⬜ | Richer per-game results in Stats |

<p align="center">
  <sub>♠ ♥ ♦ ♣ &nbsp; Play money only. No real money is wagered, won or lost. &nbsp; ♣ ♦ ♥ ♠</sub>
</p>
