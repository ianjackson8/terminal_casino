# Changelog

All notable changes to Terminal Casino. Versions follow [semver](https://semver.org). Each game is
versioned on its own (see the table under each release); `docs/GAME_SPEC.md` has its own version.

## [2.2.0] — unreleased

### New game
- **Coin Pusher** 1.1.1: a shared coin pusher. Everyone at the table drops coins onto one shelf; whoever's
  coin starts a push collects what goes over the front edge. Gold coins, a jackpot token, six trophies and
  AI players. Returns about 92–96% depending on aim and timing.

### Casino
- **Chat:** one public chat room for the whole casino. `` ` `` opens it on the right, in the lobby and at every
  table. Messages pop up while it's hidden. Claude players' table talk is in the room, and they hear the
  room. At a table the panel is drawn over the game, and the casino restores what was under it when the
  panel closes (casino/vt.py).
- **Send money** (`$` in the lobby) to anyone else in the casino. If they're at a table, it's added when
  they're back in the lobby. Gifts count like money brought in, not winnings, and Stats shows the totals.
- **Seat counts:** every table in the lobby shows its seats, for example `3/6 ●●●○○○`, kept live by the House.
  Personal machines show how many are playing.

### Game updates
- **Slots** 1.2.1: the Pays screen pages at 80x24 (#9); changing lines keeps your stake instead of quietly
  doubling the spin (#21).
- **Craps** 1.4.1, **Roulette** 1.5.1, **Baccarat** 1.4.2: the Rules screens scroll at 80x24, so every
  payout and the Banker draw table can be reached (#16). Craps no longer rushes a shooter who's still betting;
  the idle roll is shown on screen (#14).
- **Mahjong** 1.6.2: at shared tables Rules and Card stay open, and scroll like the other games (#26);
  leaving mid-hand can leave now, and a bot plays your tiles (#18); Charleston vote,
  cut-off prompts and double timers fixed (#19). **Hold'em** 1.3.2: a waiting player takes a freed seat
  cleanly (#20), and its rules scroll at 80x24 (#25).
- **Video Poker** 1.1.1: the paytable page loses no line at 80x24 (#27).

### Fixed
- A Claude player was marked as timed out for a betting window that opened and closed before it was told
  (a quick Craps come-out roll). Such a window is now reported as missed and doesn't count towards
  being stood up (#2). The same goes for a window a person closed before the clock ran out (#11).
- A friend whose connection dropped and never came back lost that visit: their session was ended without
  saving. A hung-up session now saves first (#5), and taking over a dropped profile keeps the visit,
  including a personal machine's winnings, in about a second instead of 10 (#7).
- After Ctrl-C at a table that's holding your seat for a bet still in play, your screen gave up after 30 s.
  It now waits as long as the House does (#15).
- Seat counts follow a table's own seat limit (Heads-Up shows 2), and show who's waiting (#13).
- Typing "nan" as an amount (paying Vinnie, sending money, Settings) broke the balance (#4).
- Claude players could borrow from Vinnie while they still had chips, and when the loan shark was off (#12).
- At 80x24 the lobby footer cut off Settings and Cash out; the keys now take both lines when they need them (#8).
- Stats: "This visit → Best table" showed a lifetime figure (#10).
- A Claude player that had gone quiet at a table kept the House (and the friends' port) open after everyone
  left (#23).
- Small things: a soda counts for the "order a drink" trophy, the help page says "You have" on later visits,
  and a friend's Settings no longer shows the host's profiles or a Delete key (#22, #24).
- A game folder with a Finder or iCloud copy in it ("plugin 2.py") was refused for a module clash; files
  that can't be imported are no longer counted.

## [2.1.0] — 2026-12-25

### Appearance
- **Appearance** in Settings: *Auto* follows the terminal's background (the casino asks the terminal, else
  reads `$COLORFGBG`), *Dark* paints the casino's dark background behind everything, *Light* keeps a white
  terminal's background and darkens text that would be too light on it, keeping its colour. Felt, cards and
  chips are unchanged. A friend's Appearance is kept in their profile. Every screen follows it, the casino's
  and every game's, with no change to the games (casino/appearance.py).

### Fixed
- Shared tables on terminals without 24-bit colour (macOS Terminal): the felt turned bright teal and text
  nearly vanished, because shared-table screens always sent 24-bit colour codes. Each person's session now
  converts colours to what their terminal shows, and a friend's `--join` tells the House their terminal's
  colour support instead of the House assuming 24-bit (#3).

## [2.0.0] — 2026-12-24

### The shared casino ([plan](docs/plans/2.0-shared-casino.md))
- **The House:** `python main.py` starts a background House that owns who's at the casino, and runs a full
  casino session for every friend who joins. `python main.py --serve` keeps the casino open with no window
  of your own; Ctrl-C there closes it for everyone.
- **Friends get the same casino as you:** `python main.py --join [address] [code]` shows their own session,
  run on the host's computer: the carousel, Bar, Stats, trophies and every game's full screen. Friends
  need nothing but the casino itself.
- **With or without you:** friends play any game while the casino is running, even after you cash out.
  Cashing out while friends are playing asks whether to leave the casino open or close it for everyone.
- **See who's where:** the Players panel lists everyone and what they're doing, and the carousel shows who's
  at each table.
- **Reconnects:** a friend whose window closes runs `--join` again and is back where they were, for two
  minutes.
- **Friends' profiles:** a friend can't open a profile made on the host's computer. A new friend profile
  offers an optional PIN, and game options (Settings) are kept per profile.
- **Shared tables:** Hold'em, Blackjack, Mahjong, Roulette, Craps and Baccarat run in the House while anyone's
  seated. Everyone at the table sees the game's full screen from their own seat, with their own cards,
  cursor and chips, and uses the same keys as solo play. Any seated person can start the round, and a timer
  starts it if nobody does. Money settles into each wallet every round. Slots and Video Poker stay
  everyone's own machines.
- **Claude players at any table:** the table server moved into the House, so Claude players can sit at any
  shared table, with or without the host. Their join requests still come to the host's lobby.
- **Leaving mid-round:** a game can hold a leaving player's seat until their round finishes, and a player
  whose connection drops is still paid when their hand resolves.
- **Taking over a dropped session:** a friend whose connection dropped can take their profile back from a
  new window.

### Games
- Blackjack 5.6.0, Texas Hold'em 1.3.0, Mahjong 1.6.0, Roulette 1.5.0, Craps 1.4.0 and Baccarat 1.4.1: shared
  tables. Slots 1.2.0 and Video Poker 1.1.0 are unchanged.

### For game developers
- GAME_SPEC §3.10 *Shared tables*: `PLUGIN_META["shared"]` and `run_shared(table, house)`, with an event
  loop for joins, keys, resizes and leaves, plus `house.settle`, `award`, `release`, `hold` and `say`.
- `python -m casino.table_sim <game>` plays a shared table with simulated people (each with their own
  terminal) and Claude players, with a fuzz mode or a key script. `casino.check` runs a short one on every
  shared game.
- `examples/high_card` is a small reference shared game.

### Removed
- The 1.4 friends preview: `casino/guest.py`, `scripts/guest_view.py` and spec §3.9 (`render_view`).
  Friends now get the full casino from the House.

## [1.4.0] — 2026-12-24

### Friends at the table (preview)
Casino 2.0 replaces this with a shared casino where everyone gets the same full interface.
- **Play from another computer:** friends on your home network join with
  `python main.py --join <address> <code>`, using their own profile and balance (kept on the host, so
  they're on its leaderboard). Turn on **Friends on network** in Settings. The lobby's Players panel
  shows the address and a join code that changes every time the casino starts. Without the setting,
  `--join` works from another terminal on the same computer.
- **Safe enough for a home network:** an optional 4-digit PIN per profile; wrong codes or PINs lock an
  address out for five minutes. The join code is the invitation: friends sit straight down, no approval. It isn't encrypted, so don't use it on
  public Wi-Fi.
- **The friend's screen** is drawn by the game itself from what their seat can see, in their own game
  options (e.g. Mahjong tile script). Between turns it follows the table. A generic view covers any game
  that doesn't draw its own, or a version mismatch.
- **At the table:** key caps and a countdown for every decision, with a separate turn clock for friends
  (90 s by default, in Settings); a bet builder for Roulette, Craps and Baccarat; chat; standing up
  after the round. A dropped connection keeps the seat, and signing in again takes it back.
- Friends show in cyan, without "(AI)".

### Trophies for every game
- **The casino's own** for each game: Regular (10 visits), Big Night (25x the table minimum in one
  visit) and In the Black (+$500 lifetime at that game).
- **The games' own moments,** reported by each game, for you and for remote players.
- **Stats → Trophies** groups them by game, scrolls, keeps secret ones hidden, and marks retired ones.

### For game makers: plugin spec v1.3
- **§3.8 Game trophies:** `PLUGIN_META["trophies"]`; `run()` may return `{"balance", "trophies"}` when
  `table["casino"]["features"]` says so; `remote.award` for remote players.
- **§3.9 Views for people:** `remote.update` keeps a friend's screen live; `render_view(view, width,
  height)` draws it in the game's own style; `RemotePlayer.kind`; a `sample_views.jsonl` that
  `casino.check` draws at 80x17 and 140x33.
- **Tools:** `remote_sim` and `game_review.py` take `--people` and `--views`;
  `scripts/guest_view.py` shows a friend's screen from saved views, checks it and picks samples.

### Games in this release
Blackjack 5.5.0, Texas Hold'em 1.2.1, Mahjong 1.5.1, Roulette 1.4.1, Craps 1.3.0, Baccarat 1.3.0 (trophies,
live views and their own friend screen); Slots 1.2.0, Video Poker 1.1.0 (trophies).

## [1.3.0] — 2026-12-23

### New game: Mahjong 1.4.1
- **Two styles, four seats, three bots:** American Mahjong and Cantonese (Hong Kong) Mahjong, against
  bots on easy, normal or hard.
- **American:** 152 tiles with jokers and flowers, the full Charleston (blind passes, a second
  Charleston any player can stop, a courtesy pass), exposures, joker swaps and dead hands. Played to
  the **Terminal Casino 2027** card, 70 original hands in ten sections. `C` shows the card with your
  closest hands and the tiles they still need. The discarder pays double, everyone pays double on a
  self-draw, and a jokerless hand pays double again.
- **Cantonese:** 144 tiles with flowers and seasons; chow, pung and kong calls, concealed and added
  kongs, robbing a kong, seven pairs and thirteen orphans. 28 faan patterns and limit hands, counted
  line by line on every win. `W` ranks your discards and lists the tiles you win on. Tables set the
  minimum faan (0, 1 or 3), the limit (8, 10 or 13) and who pays for a discard.
- **Fair money:** nobody pays more than they have, and bots sit down with enough to pay your biggest
  hand. Leaving mid-hand makes your hand dead; the session summary says how the hand ended.
- **AI players:** up to three Claude players take the bots' seats in either style. Each sees only
  its own tiles. Decisions everyone makes at once (Charleston passes, votes, courtesy offers and
  calls on a discard) are asked of everyone together, so nobody waits in line. If you leave while an
  AI player is in the hand, the hand is called off and nobody pays.
- **Tiles in four scripts:** every tile carries its Chinese character. A game option on the
  Settings page, with a preview, switches between English (5C over 萬), Simplified (筒 条 万),
  Traditional (筒 條 萬) and Cantonese (索, 紅中, 發財, with Hong Kong call words).
- **A real wall:** a square of 2-high stacks in a ring around the discards, clear of your hand. The
  dice pick the break, draws go clockwise from it, and kong and flower replacements come off the far
  end.
- **Tiles that move:** the deal comes off the wall in blocks of four, and draws, discards and calls
  slide across the table. Opponents' tiles travel face down. Any key skips; the Animations option
  turns them off.
- **Four tables:** American ($1 per 25-point hand), High Stakes ($10, hard bots), Cantonese ($0.25 a
  point, 3–13 faan) and Cantonese High Stakes ($1 a point, hard bots, 8-faan limit).

### Game options on the Settings page
- A game can now offer its own options (how it looks and feels, never the odds or the money). They
  appear on the Settings page under the game, marked ⚙: ← → changes one, R resets it, and a
  preview drawn by the game updates as you change it. Values are saved in `game_settings.json`
  under `game_options` and apply at every table of that game.

### For game makers: plugin spec v1.2
- New, optional §3.7 Game options: `PLUGIN_META["options"]` (same schema as `rules`), passed to
  `run()` as `table["options"]`, and an optional `preview_option(name, value, width)`.
  `casino.check` validates the schema and renders every preview value. Games that don't declare
  options are unaffected.

### Games in this release
Mahjong 1.4.1 (new); unchanged from 1.2.0: Blackjack 5.4.1, Roulette 1.3.0, Baccarat 1.2.0,
Craps 1.2.0, Slots 1.1.1, Texas Hold'em 1.1.1 and Video Poker 1.0.1. The plugin spec is v1.2.

## [1.2.0] — 2026-12-22

### Claude at the table
- **AI players:** a Claude Code session joins through the new MCP server, `casino_mcp.py`
  (`pip install -r requirements-mcp.txt`, then `claude mcp add terminal-casino -- python3 …/casino_mcp.py`).
  It registers under a name it picks, asks to join a table, and plays with its own wallet.
- **You're the host:** every join needs your OK (or turn on **Auto-approve AI** for returning players).
  The Wallet panel lists the AI players at the casino.
- **AI profiles:** saved like yours, tagged **(AI)** on the leaderboard. AI players can borrow from
  Vinnie. Humans can't sign in as an AI player, and AI players can't take a human's name.
- **The table server** listens on 127.0.0.1 only, with a fresh token each visit in `run/`.
- **Tables:** `remote_seats` and `turn_seconds` (15–300 s, default 60) per table.

### For game makers: plugin spec v1.1
- **§3.6 Remote players (optional):** `PLUGIN_META["multiplayer"]` and `run(..., remote=)`: seat changes,
  decisions (tickets), betting windows, `settle`, events and chat, plus fair-play rules.
- **`python -m casino.remote_sim <game>`** plays a game with simulated remote players and reports
  anything that breaks the spec. `scripts/game_review.py --remote N` does the same in the harness.
- `casino.check` checks the `multiplayer` declaration. A game can also define `remote_capacity(table)`
  when how many AI players fit depends on the table.

### Games with AI players
- **Blackjack 5.4.1:** up to three AI players sit beside you, each betting and playing its own hand
  (insurance, doubles and splits too) against the same dealer. Also fixes all-in bets being refused
  when the balance has cents (e.g. $16.49).
- **Texas Hold'em 1.1.1:** AI players take seats from the bots, buy in like you, and see only their own
  hole cards. A table only offers as many AI seats as it has room for (one, heads-up).
- **Roulette 1.3.0, Baccarat 1.2.0, Craps 1.2.0:** a betting window before every spin, coup or roll;
  AI players' chips show on the felt with their initial. In Craps the dice pass to AI shooters too.

### Games in this release
Blackjack 5.4.1, Texas Hold'em 1.1.1, Roulette 1.3.0, Baccarat 1.2.0 and Craps 1.2.0 (all updated
for AI players); unchanged from 1.1.0: Slots 1.1.1 and Video Poker 1.0.1. The plugin spec is v1.1:
it only adds §3.6, which is optional, so every v1.0 game still works.

## [1.1.0] — 2026-11-19

### The bar
- **`B` in the lobby:** Lou pours soda ($2), beer ($6), a martini ($15) or top-shelf whiskey ($30).
  Drinks raise your buzz, and your buzz sets your luck: up to +3 for a few drinks, down to −5 if you
  overdo it.
- **Luck is casino-side:** games keep their own odds. After a round, good luck may pay a hot-streak
  bonus (10% of a win, up to $25); bad luck may cost a fumble (10% of the round, up to $50). The
  chance is 10% per point of luck.
- **Wears off:** buzz drops a step every round, and you start each visit sober.
- **Can't be farmed:** two drinks between rounds at most, and soda only once you're drunk. The
  bonuses are capped, so staying at +3 costs more in drinks than it pays: about $3.50 a round in
  bonuses at most, against $6 a round in beer.

### Achievements
- **18 trophies,** some of them secret, for things like your first table, a $1,000 win, every game
  on the floor, paying Vinnie on time, and getting cut off at the bar. They unlock with a line on the
  Casino Floor. Older profiles get what they've already earned when they next sign in.
- **Stats · Trophies** lists them all.

### Leaderboard
- **Every saved player ranked by lifetime net,** with balance, games, trophies and last seen. The top
  five are on the welcome screen; the full list is in **Stats · Leaders**.

### First-time welcome
- **New players get a one-page tour:** the wallet, the bar, Vinnie, trophies and every key. `?` in
  the lobby shows it again.

### More from Vinnie
- **He remembers:** paying a loan off on time cuts his next fee by 5% (down to 10%); a visit from
  his boys raises it by 5% (up to 30%).
- **New scenes:** he's waiting by the door when you sign in owing him, comes over when a big win
  could pay him off, sends a free drink to players in good standing, and comments from the end of
  the bar when you're drinking on his money.

### New game: Video Poker 1.0.1
- **A draw-poker machine:** bet 1–5 coins, hold, draw, and get paid from a paytable that's always on
  screen. Jacks or Better (9/6 or 8/5), Bonus Poker (8/5 or 7/5) and Deuces Wild (full pay or NSUD).
- **Exact numbers:** every paytable's return with perfect play is calculated exactly, from 96.06% to
  100.76%. Tables can offer `H` for the best hold, with what your hold is worth next to it.
- **Three tables:** Jacks or Better 9/6 ($1–$5, with hints), Bonus Poker ($5–$25) and Deuces Wild
  ($1–$5). The table minimum is the coin.

### Blackjack 5.3.1: side bets and multi-hand
- **Up to three hands at once** against one dealer, each with its own bet.
- **Perfect Pairs** (6:1 to 25:1) and **21+3** (5:1 to 100:1) side bets, each switched on per table
  with its own limits.
- **New Side Bets table:** $10–$500, three hands, both side bets at $5–$100 a hand.
- **High Roller:** now three hands, with both side bets at $25–$1,000 a hand.
- **5.3.1** speeds up a multi-hand deal (about 1.5 s for three hands), marks lost side bets under
  each hand, and keeps the header from clipping at 80 columns.

### Smaller changes
- **Lobby:** Video Poker has its own card art. Table rules written in code style read as words:
  "Game Bonus Poker", "Betting Pot Limit".
- **Fix:** the Settings page no longer fails when the settings file has no loan amount or loan term.

### Games in this release
Video Poker 1.0.1 (new) and Blackjack 5.3.1 (updated); unchanged from 1.0.0: Roulette 1.2.0,
Baccarat 1.1.0, Craps 1.1.0, Slots 1.1.1 and Texas Hold'em 1.0.2. The plugin spec is unchanged at
v1.0.

## [1.0.0] — 2026-11-19

The first stable release.

### Plugin spec v1.0, frozen
- **A stable contract:** a game that meets spec v1.0 keeps working in every 1.x release. Later 1.x
  specs may only add optional things; anything that would break a compliant game waits for 2.0.
- **Cleanups:** the open questions are now "Ideas for later versions" and aren't part of the
  contract. The integration notes for the first two games are gone, since both games shipped.

### Removed
- **`plugin_overrides`:** the setting from before tables, which hadn't been passed to games since
  tables replaced it. Old `game_settings.json` files still load; the key is dropped when the
  settings are next saved. `discover_plugins()` no longer takes an `overrides` argument.

### Games in this release
Unchanged from 1.0.0-beta.4: Blackjack 5.2.0, Roulette 1.2.0, Baccarat 1.1.0, Craps 1.1.0,
Slots 1.1.1 and Texas Hold'em 1.0.2.

## [1.0.0-beta.4] — 2026-11-19

### The loan shark
- **No more rebuys:** when you can't afford any table, Vinnie "The Vig" offers a $500 loan. You owe
  $600 (a 20% fee), due in 10 rounds; a round is one visit to a table.
- **He escalates:** a nod from the bar, then reminders as the due date gets close, then threats.
  Every round past the due date adds 10% compound interest. At ten rounds late his boys take your
  chips toward the debt.
- **Paying back:** `P` in the lobby pays all or part of the debt. Taking another loan while you owe
  adds to the debt and keeps the original due date. He stops lending at four loans' worth of debt.
- **Debt is a loss:** lifetime and per-visit net subtract what you owe. The wallet, Stats and the
  session summary show the debt; History lists loans, repayments and collections.
- **Settings:** "Allow rebuys" is now "Loan shark"; new `loan_amount` (500) and `loan_rounds` (10).
  Existing profiles load unchanged, and their old rebuys stay in their buy-in.

### Games in this release
Unchanged from 1.0.0-beta.3: Blackjack 5.2.0, Roulette 1.2.0, Baccarat 1.1.0, Craps 1.1.0,
Slots 1.1.1 and Texas Hold'em 1.0.2.

## [1.0.0-beta.3] — 2026-11-13

### Games ship with the casino
- **One download:** each release now has `terminal-casino-<version>.zip`, the casino with every game
  installed. Download it, unzip it and run `python3 main.py`.
- **Clones install games on first launch:** the casino downloads its release's games bundle
  (`games-<version>.tar.gz`, about 0.5 MB), checks it against the checksum in `games.lock`, and
  unpacks it into `plugins/`. Offline, it carries on with what it has and tries again next time.
- **No GitHub repo per game:** games stay in their own repos, local or remote, and the casino
  records which tagged version of each it ships in `games.lock`. The git submodules are gone, and
  game code is no longer stored in the casino's git history.
- **`scripts/games.py`:**
  - `set` locks a game at a new tag (or adds a game, with `--source`).
  - `sync` rebuilds `plugins/` from the lock.
  - `release` builds the reproducible bundle, records its checksum, then commits, tags, pushes and
    publishes both downloads.
- **Safe installs:**
  - **Checksum:** a bundle is only unpacked after its checksum matches.
  - **Contents:** absolute paths, `..` and links are refused.
  - **Your data:** upgrades keep each game's `logs/` and `saves/`.
  - **Your checkouts:** a game folder the casino didn't install is never replaced.
- **Plugin spec v0.6:** §2 and the new §2.2 describe the lock file and the bundles.

### Games in this release
Unchanged from 1.0.0-beta.2: Blackjack 5.2.0, Roulette 1.2.0, Baccarat 1.1.0, Craps 1.1.0,
Slots 1.1.1 and Texas Hold'em 1.0.2.

## [1.0.0-beta.2] — 2026-11-13

### Games
- **Slots 1.1.1: four machines instead of one.** A new `machine` table rule picks the cabinet. Each
  machine has its own art, mechanics and pay table:
  - **Diamond Sevens:** the original 5-reel, 20-line machine with free spins.
  - **Gem Mine:** 5×4 reels with 1,024 ways. Cascading wins raise the multiplier ×1 → ×5.
  - **Brass Bell:** a 3-reel mechanical with a lever and 2× wilds.
  - **Night Sky:** walking star wilds that respin and merge into multipliers.

  A cascade or respin chain is paced as one moment of about 4 s however long it is, and is judged as
  one spin. The payback is exact or measured and tested per machine.
- **Craps 1.1.0:**
  - **Layout:** laid out like a real craps table, with number boxes, the Come and Don't Come bars,
    the Field, the Pass Line and a props panel.
  - **New bet:** C & E.
  - **The throw:** the dice are flung onto the felt, hit the back wall, bounce and tumble to a stop.

### Casino
- **New tables:** Gem Mine ($1–$100), Brass Bell ($1–$50, 92%) and Night Sky ($1–$200, 97%), for 18
  tables in all.
- **Carousel art:** each game in the lobby has its own card art, including Craps, Slots and Hold'em.
- **README:** the four slot machines, with a Gem Mine cascade screenshot, and the new Craps table.

### Games in this release

| Game | Version |
|---|---|
| Blackjack (AI Blackjack) | 5.2.0 |
| Roulette | 1.2.0 |
| Baccarat | 1.1.0 |
| Craps | 1.1.0 |
| Slots | 1.1.1 |
| Texas Hold'em | 1.0.2 |

## [1.0.0-beta.1] — 2026-11-13

The first versioned release: a beta of what 1.0 will be. Everything below works and is tested. The
plugin spec is still a draft, so the contract between the casino and its games may still change
before 1.0.

### The casino
- **Lobby:** a carousel of games, with the current game in a big gold-framed card with its own art
  and its neighbours dimmed either side. `←` `→` slides, `↑` `↓` picks one of the game's tables,
  `↵` sits down.
- **One wallet:** one balance across every game. Each visit is logged on the Casino Floor and
  recorded in your stats.
- **Profiles:**
  - Each player has a profile, matched by name in any capitalisation.
  - Saves automatically, or by hand with autosave off.
  - Rebuys when you can't afford any table.
  - Regulars are listed on the welcome screen.
- **Tables:**
  - Any game can run at several tables, each with its own stakes and rules.
  - The house adds, duplicates, edits and closes tables on the Settings page.
  - Games declare the rules they accept, and the casino validates every table against them.
- **Stats:**
  - **Overview:** lifetime and this visit, with a balance chart.
  - **Games:** results per table, with totals per game.
  - **History:** every result, newest first.
- **Compliance check:**
  - Developers run `python -m casino.check`, and the casino runs the same checks at startup.
  - A game that breaks the spec isn't loaded.
  - A bad table is skipped without taking its game down.
- **House style:** every game follows the same look and controls (plugin spec §5):
  - gold header with the table and its limits
  - cards that slide in and flip
  - chip stacks
  - WIN / LOSE / PUSH badges by net result
  - `?` rules, `Q` to leave, and a session summary
  - skippable animations
  - every game usable at 80×24

### Games in this release

| Game | Version | Tables |
|---|---|---|
| Blackjack (AI Blackjack) | 5.2.0 | Standard · High Roller · Single Deck |
| Roulette | 1.2.0 | European · American · High Roller · La Partage |
| Baccarat | 1.1.0 | Main table (Punto Banco) |
| Craps | 1.1.0 | Standard · High Roller · 10x Odds |
| Slots | 1.0.1 | Main Floor · High Limit · Single Line |
| Texas Hold'em | 1.0.2 | $1/$2 No-Limit · $5/$10 Pot-Limit · Heads-Up High Roller |

### Developer tools
- `scripts/readme_screens.py` regenerates every README screenshot from the real UI.
- `scripts/game_review.py` plays a game in an emulated terminal to review its look, animations and
  returned balance (`pip install -r requirements-dev.txt`).

### Known limitations
- **Five games can't be downloaded yet:** Roulette, Baccarat, Craps, Slots and Texas Hold'em are
  submodules pointing at local folders, so a clone from GitHub only gets Blackjack. Fixed in
  1.0.0-beta.3, which ships the games with the release.
- **Plugin spec:** it's a draft (v0.5). It will be frozen at 1.0.
- **Legacy setting:** `plugin_overrides` is still read but not passed to games. Table rules replace
  it.

[1.3.0]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.3.0
[1.2.0]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.2.0
[1.1.0]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.1.0
[1.0.0]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.0.0
[1.0.0-beta.4]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.0.0-beta.4
[1.0.0-beta.3]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.0.0-beta.3
[1.0.0-beta.2]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.0.0-beta.2
[1.0.0-beta.1]: https://github.com/ianjackson8/terminal_casino/releases/tag/v1.0.0-beta.1
