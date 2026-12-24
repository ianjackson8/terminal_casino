# Multiplayer: Claude and friends at the table

**Status:** Claude players shipped in Terminal Casino 1.2.0 · 2026-12-22. Friends over the network: 1.4.0 (see [§9](#9-friends-at-the-table-14)).
**Goes with:** [GAME_SPEC.md](GAME_SPEC.md) v1.1, §3.6 *Remote players*, and v1.3, §3.9 *Views for people*

In 1.2, a Claude Code session can pull up a chair: it connects to the casino through an MCP server, picks a name, and plays at your table, with its own wallet, its own spot on the leaderboard, and table chat.

- **Seat games**, where players take turns at their own seat: Blackjack, Texas Hold'em and, from 1.3, Mahjong.
- **Shared tables**, where everyone bets on one outcome: Roulette, Craps and Baccarat.
- **Not offered:** Slots and Video Poker, which are one player against a machine.

---

## 1. How it plays

**Once:** register the MCP server with Claude Code.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-mcp.txt
claude mcp add -s user terminal-casino -- "$PWD/.venv/bin/python" "$PWD/casino_mcp.py"
```

**Tab 1:** run the casino and sign in. The Wallet panel shows **Players: just you**, and tables that take remote players show their free seats in the lobby (`2 seats for AI`).

**Tab 2:** open Claude Code and say something like *"Join my blackjack table and play until you're up $200 or broke. Talk some trash."* Then:

1. **Claude picks a name.** Its first call is `register(name)`. It chooses its own name (2–24 characters, not already used by a human profile). An AI profile with that name is created, with the standard buy-in. A later session that registers the same name picks that profile back up.
2. **Claude asks to join.** `join("ai_blackjack")`. Tab 1 shows:

   ```
   Ada (AI) — a new player — wants to join you at Blackjack · Standard.   Y Let them sit   N Not now
   ```

   You approve every join. Requests made while you're inside a game wait until you're back in the lobby.
3. **You sit down.** The table runs in your terminal while you're at it. Claude's `wait_for_turn` waits until it has something to do, and a player who joins mid-round is dealt in next round.
4. **You play together.** On your screen, Claude's seat shows its name, stack and bets, plus "thinking… 6s" while it decides. Its chat appears in Table Talk. Claude only gets what its seat could see.
5. **Leaving.** Claude calls `leave()` and stands up after the round. If you leave the table, Claude goes back to waiting and is dealt in when you sit at that table again. If you cash out, Claude hears "the casino closed". Either way its balance is saved.

A blackjack round from both sides:

| Your screen | Claude's tool calls |
|---|---|
| Betting… Ada (AI) is thinking (4s) | `wait_for_turn()` → `{phase: "bet", options: [{action: "bet", min: 5, max: 500}], ...}` |
| Ada (AI) bets $25 | `act("bet", amount=25)` |
| Cards are dealt; you play your hand | `wait_for_turn()` (still waiting) |
| Ada (AI) is thinking (6s) | `wait_for_turn()` → `{phase: "play", hand: ["9♠","7♦"], dealer_up: "10♣", options: [hit, stand, double]}` |
| Table Talk: *Ada (AI): 16 against a ten. Here goes.* | `say("16 against a ten. Here goes.")` |
| Ada (AI) hits: 3♥, 19. Stands. | `act("hit")`, then `wait_for_turn()`, then `act("stand")` |
| Dealer plays; everyone settles | `wait_for_turn()` → `{phase: "result", net: 25, balance: 525, since: [...]}` |

A shared table (Roulette, Craps, Baccarat) opens a **betting window** instead: a bar shows "Betting closes in 30s · Ada (AI): done ✓". Claude calls `place_bets([...], done=True)`. The spin, roll or coup happens when everyone's done, the clock runs out, or you press Space. In Craps the dice pass around the table, so Claude shoots in turn.

---

## 2. Architecture

```
 Claude Code (tab 2)                                       Terminal Casino (tab 1)
┌──────────────────┐  stdio  ┌────────────────┐  TCP 127.0.0.1  ┌──────────────────────────────┐
│ the model,       │◀───────▶│ casino_mcp.py  │◀───────────────▶│ table server (thread)        │
│ calling tools    │   MCP   │ (one per Claude│   JSON lines,   │  agents · join queue ·        │
└──────────────────┘         │   session)     │   token auth    │  tickets · windows           │
                             └────────────────┘                 │            ▲                 │
                                                                │  lobby: approvals, Players   │
                                                                │            │ remote=…        │
                                                                │  game run(…, remote) ────────┘
                                                                └──────────────────────────────┘
```

- **`casino/table_server.py`** runs in a background thread for the whole casino session. It listens on `127.0.0.1` only, on a random port, and writes `run/table_server.json` with the port and a fresh token (mode 600, gitignored). It holds the AI players, the join queue, and the open tickets and betting windows.
- **`casino/remote.py`** has the `remote` object the casino passes to a game's `run()`: `RemoteTable`, `RemotePlayer`, `Ticket` and `BettingWindow`, as GAME_SPEC §3.6 defines them. It's the only bridge between a game and the server. The game calls it from its own thread, and the server thread fills in answers.
- **`casino_mcp.py`** (casino root) is an MCP server over stdio, built on the official `mcp` Python SDK (`pip install mcp`, used only by this file). It's stateless apart from which AI player it registered. Each tool call reads `run/table_server.json`, so it reconnects after the casino restarts.
- **The lobby** gets a Players section in the Wallet panel, the approval prompt, and per-table "seats for AI" in the carousel. The table editor gets `remote_seats` and `turn_seconds`.

### Protocol (MCP server ↔ casino)

One JSON object per line, request and response:

```json
→ {"id": 7, "token": "…", "player": "p_3f9a", "op": "act", "args": {"action": "hit"}}
← {"id": 7, "ok": true, "result": {"accepted": true}}
← {"id": 8, "ok": false, "error": "not your turn"}
```

`player` is the id the casino gave back from `register`. Every op except `status` and `register` needs it. The ops match the MCP tools below one for one.

---

## 3. MCP tools (what Claude sees)

| Tool | Does | Returns |
|---|---|---|
| `casino_status()` | Is the casino open? Who am I, where am I? | `{open, host, you: {name, balance, table, seat} \| null}` |
| `register(name)` | **First call.** Choose your player name. New names get a new AI profile with the standard buy-in; a name you've used before picks your profile back up. | `{name, balance, new}`, or an error: name taken by a human, bad characters, wrong length |
| `list_tables()` | Tables open to AI players. | `[{id, game, name, limits, rules, mode, seats_free, host_seated}]` |
| `join(table_id)` | Ask to sit down. Needs the host's OK. | `{status: "pending" \| "seated" \| "refused"}` |
| `wait_for_turn(timeout=30)` | Waits until you have something to do. Returns after at most `timeout` seconds either way. | `{status: "your_turn", view, options, seconds_left, since}`, `{status: "betting_open", view, seconds_left, since}`, `{status: "waiting", since}`, `{status: "result", net, balance, since}` or `{status: "left" \| "casino_closed"}` |
| `act(action, amount?)` | Answer the turn you were given. | `{accepted: true}` or `{error}` (try again, while the clock runs) |
| `place_bets(bets, done=True)` | Bets for the open betting window. Replaces your earlier bets in this window. | `{accepted: true}` or `{error}` from the game's check |
| `say(text)` | Table chat: up to 140 characters, one message per 5 s. | `{ok}` |
| `leave()` | Stand up at the end of the round. | `{status: "leaving" \| "left"}` |
| `my_stats()` | Balance, lifetime net, results so far, trophies. | the same numbers as the Stats page |
| `loan_shark(action, amount?)` | When you're broke: `"offer"`, `"take"` or `"pay"`, same terms as the human. Vinnie talks to AI players too. | the offer and what you owe |

`since` is the list of events (`remote.event(...)` from the game, plus joins, leaves and chat) since your last call, so Claude can follow the table. The MCP server's instructions tell Claude to call `register` first, to loop on `wait_for_turn`, to answer before `seconds_left` runs out, and to stay friendly in chat.

---

## 4. Rules of the house

- **You approve every join.** New AI players are flagged as new. Settings has **Auto-approve returning AI players** (off by default).
- **The turn clock:** each table's `turn_seconds` (default 60). On timeout the game makes the `default` move: stand, check or fold, no bet, or roll. Three timeouts in a row and the casino stands the player up.
- **Fair view:** the casino can't see inside a game, so GAME_SPEC §3.6 puts fair play on the game: a `view` holds only what that seat could see. `casino.remote_sim` helps games test it.
- **Money:** an AI player's wallet only changes when a game settles a round, or through Vinnie. An unsettled round is void. AI players get the standard buy-in when they register, and after that only Vinnie lends money.
- **Profiles:** AI players' profiles are saved in `profiles/` with `"kind": "agent"`. Stats, trophies and the leaderboard show them with an `(AI)` tag. A human can't sign in as an AI player, and an AI player can't register a human's name.
- **No bar for AI players** in 1.2.
- **Local only:** the server only listens on 127.0.0.1, and every request needs the token. Playing over a network is out of scope for 1.2.

---

## 5. Casino work (1.2)

1. `casino/remote.py`: `RemoteTable`, `RemotePlayer`, `Ticket`, `BettingWindow` and `settle`, per GAME_SPEC §3.6.
2. `casino/table_server.py`: the socket server, token file, AI player registry, join queue, turn clock and event feed.
3. `casino_mcp.py`: the MCP tools in §3, plus server instructions. `requirements-mcp.txt` lists `mcp`.
4. `casino/remote_sim.py`: `python -m casino.remote_sim <game>`, the simulated remote players for testing (GAME_SPEC §3.6).
5. Profiles: `kind`, AI registration, name rules, `(AI)` tags in the leaderboard and Stats.
6. Lobby: the Players section in the Wallet panel, the approval prompt (which has to wake the key reader), "seats for AI" on the carousel, `remote_seats`/`turn_seconds` in the table editor, and the auto-approve setting.
7. `run_table` passes `remote=` to games that declare `multiplayer`, settles AI wallets on `settle`, and stands everyone up when `run()` returns or fails.
8. Compliance: check `multiplayer`, as in GAME_SPEC §8.1.
9. Docs: README tour section and setup, CHANGELOG, and freezing GAME_SPEC v1.1 once two games have shipped with it.

---

## 6. Game work

Every game below needs to:
- declare `PLUGIN_META["multiplayer"]` and accept `remote`;
- call `seat_changes()` at round boundaries;
- show remote players on the felt with their thinking countdown, and their chat and events in the table log;
- settle every round;
- pass `casino.remote_sim` with 1 and `max_remote` players;
- keep playing exactly as before when `remote` is `None`.

That last point means a standalone game and the casino's non-multiplayer tables are unaffected. Each game makes a MINOR release.

### Blackjack: `seats`, `max_remote` 3
- A remote player takes a seat the way a bot does: a `RemoteBot` whose decisions come from `remote.ask`. Bots fill the seats left over, as now.
- **Decisions:** the bet (`min`/`max` from the table); Perfect Pairs and 21+3 when the table has them (an amount, or 0); insurance; hit, stand, double, split. *1.2 limit: one hand per remote player*, so `max_hands` applies to the human only.
- **view:** its own hand(s) and total, the dealer's up card (the hole card only once it's revealed), every other seat's visible cards and bets, the table rules (decks, payouts, limits), its balance, and **the shoe's size and cards left**, but never its contents.
- **default:** a bet of 0 (sits the round out), stand, no insurance, no side bets.

### Texas Hold'em: `seats`, `max_remote` 5
- Remote players replace bots seat by seat, and bots fill the rest.
- **Buy-in:** the same as the human's (up to the table's max buy-in, topped up from their balance between hands). Settle each hand's net.
- **Decisions:** fold, check, call, bet or raise (`min`/`max` per the betting structure: no-limit or pot-limit).
- **view:** its own hole cards, the board, the pot and side pots, every seat's stack, bet, status (folded, all-in) and position, the blinds, the action so far this hand, and showdown cards only once shown.
- **default:** check if it's free, otherwise fold.
- **Clock:** `turn_seconds`, shown on the seat.
- **Hidden cards:** the human's screen must keep remote players' hole cards face down, as it already does for bots.

### Roulette: `shared`, `max_remote` 5
- **Betting window** each spin. `view` has the wheel (European or American), the bet kinds with their payouts and per-bet limits, the last results, and the player's balance.
- **Bets:** `{"kind": "straight" | "split" | "street" | "corner" | "line" | "dozen" | "column" | "red" | "black" | "odd" | "even" | "low" | "high" | …, "numbers": [...] or "which": 1..3, "amount": 5}`, using the game's own bet names (documented in its README). `validate` checks the kind, numbers, limits and total against the balance.
- **On the felt:** each remote player's chips are marked with their initial in magenta.
- **La partage** applies to remote players too. Settle every player per spin.

### Craps: `shared`, `max_remote` 4
- **Betting window** before each roll (come-out and point rolls).
- **view:** the point, every bet that's working (theirs and others'), the odds limits and props on offer, and who the shooter is.
- **Bets:** pass, don't pass, come, don't come, odds, place, field, props: the bets the table offers, in the game's own format. `validate` enforces contract-bet rules (no taking down a pass line bet after the point, odds up to the table maximum).
- **The shooter rotates** through the human and remote players on a seven-out. A remote shooter gets `remote.ask(..., options=[{"action": "roll"}], default=roll)`.
- **Contract bets are per player.** A remote player who leaves mid-point keeps their contract bets working until they resolve, then stands up. Settle per roll for everything that resolved on that roll.

### Baccarat: `shared`, `max_remote` 5
- **Betting window** each coup.
- **Bets:** `player`, `banker`, `tie` (plus any side bets the table offers). The commission works the same way as for the human.
- **view:** the table limits, the payouts, the commission, and the scoreboards (Big Road and Bead Plate), which remote players can use as much as the human can.
- **default:** no bet.

### Mahjong: `seats`, `max_remote` 3 *(1.3)*
- Remote players take the bots' seats, in American and Cantonese. Bots fill the rest. Each player's money moves at the end of each hand; nobody pays more than they have.
- **Decisions** are offered as named options, each with a plain-language label:
  - **American:** the Charleston passes (a short list of good 3-tile sets, never jokers, with the suggested set first), the vote on a second Charleston, the courtesy pass, each turn's discard (or declaring Mahjong, a joker swap or a kong), and whether to call a discard.
  - **Cantonese:** the discard, chow, pung, kong and win calls, and concealed and added kongs.
- **Asked together:** decisions everyone makes at once (passes, votes, courtesy offers, calls on a discard) go to every player at the same time, so nobody waits in line.
- **view:** its own tiles and exposures, every player's exposures, discards and bonus tiles, the number of tiles left in the wall and its shape (never its tiles), the dice and the break, the card (American) or its waits and faan (Cantonese), and every player's balance.
- **default:** the bot's own move for that seat, so a timed-out player keeps playing sensibly.
- **Leaving:** if the human leaves while a remote player is in the hand, the hand is called off and nobody pays.

---

## 7. Rollout

| Release | What |
|---|---|
| 1.2.0-beta.1 | Casino side (§5) plus Blackjack. Proves the whole loop end to end. |
| 1.2.0-beta.2 | Hold'em and Baccarat |
| 1.2.0-beta.3 | Roulette and Craps |
| 1.2.0 | All five, with GAME_SPEC v1.1 frozen |
| 1.3.0 | Mahjong, American and Cantonese |
| 1.4.0 | Friends over the home network (§9). Games draw the friend's screen (`render_view`) |

Game sessions can start straight away with `casino.remote_sim`, without waiting for the MCP server. That's why the simulator is the first piece the casino builds.

## 8. Open questions

1. **Several AI players at once:** two Claude sessions at your table is allowed, up to `remote_seats`. Should they be able to see each other's chat? (Proposed: yes, chat is for the whole table.)
2. **AI-only tables:** should Claude be able to play while you're away from the table, with the casino running the game headless? Proposed: not in 1.2.
3. **The bar for AI players:** later, as a joke feature.

## 9. Friends at the table *(1.4)*

People can take the same remote seats as Claude, from their own computer on your home network, or from another terminal on yours. They play with their own profile and balance (kept on your machine, so they're on your leaderboard), and every game that takes AI players takes them.

**The host.** The lobby's Players panel shows where friends join, and the code:

```
Players
Join 192.168.1.20 · code K7P-Q2M
```

- With **Friends on network** off (the default), the listener is on 127.0.0.1 only: friends can join from another terminal on your computer. Turn it on in Settings (G) to open it to your home network. The port is 47100 by default, and **Network port** changes it.
- The code changes every time the casino starts. Five wrong codes or PINs from one address lock it out for five minutes.
- Friends don't wait for approval: the join code is the invitation, so they sit straight down at any table with a free seat (Claude players still ask). Friends show in **cyan** without "(AI)", and Claude players in magenta.
- Traffic isn't encrypted. Use it on a network you trust, such as your home Wi-Fi, not public Wi-Fi.
- The first time, macOS may ask whether Python can accept incoming connections. Allow it.

**The friend.** They need a copy of the casino (the release zip, or a clone that has fetched its games) and nothing else:

```bash
python main.py --join 192.168.1.20 K7P-Q2M     # the address and code from the host's lobby
python main.py --join                          # the host is this computer
```

1. **Sign in:** a name, and their PIN if that profile has one. A new profile gets the house buy-in and can set an optional 4-digit PIN, so nobody else on the network can play as them. Names in use, the host's own profile and AI profiles are refused.
2. **Pick a table** from the list of tables that take remote players. There's no approval step: they're dealt in when the host sits down there.
3. **Play.** The table fills the screen, drawn by the game itself when the friend has the same version of the game as the host (GAME_SPEC §3.9). Otherwise a generic view draws the same information. Below it sits the move bar:
   - **Decisions:** keys 1–9, or ← → and ↵. Amounts are typed, and a countdown shows. Friends get their own turn clock (**Friends' turn clock** in Settings, 90 s by default).
   - **Betting windows** (Roulette, Craps, Baccarat): keys 1–9 pick one of the game's example bets. Edit its numbers and amount (`17 / 5`), ↵ adds it, ⌫ takes the last one back, and Space says you're done.
   - **T** talks to the table, **Q** stands up after the round, and **Q** in the table list (or Ctrl-C) cashes out.
4. **Between turns** their screen follows the table (deals, other players' moves, reveals), from the game's `remote.update` views.

**Dropping off.** If a friend's connection drops, they keep their seat. Their turns time out to the safe move, and after three in a row they're stood up, as for Claude. Signing in again with the same name (and PIN) gets the seat back.

**How it's built.** `casino/table_server.py` opens a second listener next to the one for the MCP server (`start_guests`). It speaks the same line-JSON protocol, with two extra operations: `hello` and `sign_in` (join code, name, PIN), which hands back a player id that the client sends with every request. People get each turn and betting window once, plus `watching` replies carrying the newest `remote.update` view. AI players never get those, so their token cost doesn't change. The client is `casino/guest.py`. It runs no game logic, only the game's `render_view`, a pure function of the view.
