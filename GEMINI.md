# OpenSnake

The OpenSnake **server** and the shared **rules package**. Clients (games) live in
their own repos and talk to this server: Crustacean (Rust, the main game) at
`~/projects/snake-game/crustacean`; PySnake (pygame) is archived and retired.
`docs/protocol.md` is the API for client authors: keep it up to date with every
endpoint or message you add or change.

## Layout

- `opensnake/server.py`: aiohttp server and the SQLite `Database` (accounts, points
  ledger, items, market, trades, jackpot, battle pass, dailies, story progress,
  salaries, banking vaults/insurance/loans/risk events/stock market (`bank_holdings`,
  `bank_stock_history`), Studio games/assets/likes/scores, versus rooms,
  battles, the anti-cheat checks). Schema changes are
  `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ... ADD COLUMN` migrations in
  `Database.__init__`: never break an existing database.
- `opensnake/game.py`, `modes.py`, `speedrun.py`: the game rules. Every random choice
  goes through `random.Random(seed)` in a fixed order.
- `opensnake/story.py` (levels, bosses, rewards), `duel.py` (split-board boss duels and
  online battles), `bots.py` (computer snakes), `cosmetics.py` (skins, packs, crates,
  economy constants), `weeks.py`.
- `opensnake/bank.py`: banking economy constants, savings/high-yield interest formulas,
  base SnakeDIC deposit insurance + buyable 7-day vault insurance plans (`silver`,
  `gold`, `platinum`), periodic global vault risk events (`heist`, `dip`, `boom`,
  `calm`), 300–850 FICO-style credit score & loan tiers/rates, and the live
  economy-backed Snake Stock Exchange (`SNKB`, `SKIN`, `EARN`, `GOLD` pricing,
  brokerage fee, share caps).
- `opensnake/studio.py`: Scratch-style snake game declarative block AST schema,
  project asset library (PNG sprites + multi-note custom synth sounds), movement
  modes, painted tiles, projectiles, reusable functions, quest flags, RPG inventory,
  NPCs & branching dialogue, server-side validation, and 7 built-in starter templates
  (including `whispering_woods` RPG and `cyber_blaster`).
- `opensnake/casino.py` & `opensnake/casino_engine.py`: Grand Casino rules, 7-card
  Texas Hold'em & 3-card Showdown evaluators, Blackjack rules, Slots/Roulette/Venom
  Mines/Snake Crash/Serpent Plinko math, bot AI, atomic multi-asset escrow & settlement
  (Wallet SP, Bank Standard Savings, tradeable skins/packs, live bank stock shares),
  and multiplayer card lobbies (`poker`, `blackjack`, `showdown`, pushed live as
  `casino_lobby` over WebSocket).
- `opensnake/web/bank/`, `opensnake/web/studio/`, and `opensnake/web/casino/`: built-in
  browser UIs served directly by the server at `/bank/`, `/studio/`, and `/casino/`
  using OpenSnake account auth (packaged as package data in `pyproject.toml`).
- `tools/export_catalog.py ../snake-game/crustacean/assets`: writes Crustacean's
  `catalog.json` and `golden.json` (includes `economy.bank` and `studio` metadata).
  Run it after changing anything a client reads (skins, crates, story, economy) or
  any rule.
- `tools/calibrate_story.py`: re-tunes story challenge targets with a bot.
- `web-support/`: deployment (`update.sh`, `install-client.sh`, `clients.list`, the
  systemd unit). `web-support/data/` is live data: never commit it.

## Rules that must not break

- **The server never trusts a client's numbers.** Anything that pays is checked:
  speedruns, story levels, single-player rounds and boss duels are replayed from seed
  + inputs; versus and battles run on the server. New rewards follow the same pattern.
- **Crustacean must match the Python rules exactly** (its `src/game.rs`, `pyrandom.rs`,
  `duel.rs`, `bots.rs` are ports). After changing a rule, re-export and run
  Crustacean's `cargo test --release` (the golden tests replay Python-recorded runs and
  duels). Change the Python and the Rust together.
- Earnings limits: one earning account per IP, the daily round cap, the
  "Are you still here?" check (`PLAY_LIMIT` etc. in server.py). Leaderboard "earned"
  points (and anti-macro clawbacks) exclude market, trade, jackpot, salary,
  `bank:`, and `casino:` ledger reasons.
- Ranked, gift (`UNTRADEABLE`) skins can't be sold, traded or put in the jackpot.
- **Banking balance, insurance, stock market & anti-abuse**:
  - Standard Savings earns 3.0%/day compound interest (up to 2,000,000 principal) with
    free withdrawals; the first 50,000 snake points are SnakeDIC insured for free, while
    uninsured balances are exposed to periodic vault risk events (heists/market dips
    every 6h, pushed live as `bank` over WebSocket).
  - High-Yield Vault earns 7.5%/day compound interest (up to 2,000,000 principal), has
    a 48h lockup (10% early withdrawal fee), and starts 100% uninsured against risk
    events.
  - **Buyable Vault Insurance** (`POST /api/bank/insurance/buy`): 7-day policies
    (renewing same tier stacks up to 30 days) that raise the insured Savings cap and
    shield a percentage of High-Yield heist/dip losses: `silver` (3,500 pts · 250k cap ·
    35% HY cover), `gold` (12,000 pts · 1M cap · 65% HY cover), and `platinum`
    (35,000 pts · 5M cap · 90% HY cover).
  - **Snake Stock Exchange** (`GET /api/bank/market`, `POST /api/bank/stocks/buy`,
    `POST /api/bank/stocks/sell`): 4 tickers updated every 5 minutes from live SQLite
    economy metrics (1.5% brokerage fee, 50,000 max shares/stock):
    - `SNKB`: total snake points held in bank vaults.
    - `SKIN`: active skin market `listings`, 24h `market: bought%` sales volume & avg price.
    - `EARN`: 24h server-wide gameplay income (`ledger` excluding market/trade/jackpot/salary/`bank:`).
    - `GOLD`: lower-volatility composite index blending all 3 economy pillars.
  - All bank, insurance, loan, and stock ledger rows use `bank:` reasons so they are
    excluded from leaderboard "earned" points and anti-macro clawbacks.
  - Loans use the 300–850 credit score (payment history, utilization, account standing,
    credit experience) with a 2% origination fee and a 5,000 starter cap on fresh
    accounts (`< 500` earned and 0 repaid loans). Overdue loans accrue daily late fees,
    penalize credit score, block new loans, default after 3 overdue days, and
    automatically garnish 30% of positive gameplay earnings in `Database.add_points`
    until repaid.
- **Game Studio safety**:
  - Studio games are stored as declarative block ASTs + sanitized assets validated by
    `studio.validate_project()` (never arbitrary JS `eval`, capped at 40 scripts, 400
    blocks, 6 nesting levels, 24 PNG sprites ≤48 KB / 128×128, 24 custom synth sounds
    ≤8 notes, 600 initial tiles, 160 objects, 24 NPCs, with bounded runtime step budgets
    per tick).
  - Supports custom movement/physics modes (`snake`, `step`, `free`, `bounce`, `car`,
    `grow_on_eat`, `allow_reverse`, `solid_edges`, `solid_walls`, `start_length >= 1`),
    painted tiles, projectiles, reusable functions (`on_fn`/`call_fn`), quest flags, RPG
    inventory, NPCs (6 AI behaviors, HP, speech bubbles), and branching dialogue with
    portraits & choices.
  - Playing community Studio games tracks plays, likes, remixes (`remixed_from`), and
    per-game high scores, and **never** pays snake points.

## Commands

```sh
.venv/bin/python -m unittest discover -s tests       # all server tests (no pytest here)
.venv/bin/python -m opensnake.server --port 8765 --data <scratch dir>   # a local test server
.venv/bin/python -m opensnake.server --salary NAME POINTS DAYS          # set a salary (0 stops)
```

Crustacean (in its own repo): `cargo build --release` needs
`PATH=$HOME/.cargo/bin:$PATH RUSTFLAGS="-L native=$HOME/.local/lib/opensnake-link"`;
`./web/build-web.sh` builds the web game. Screenshot hooks:
`CRUSTACEAN_CONFIG_DIR=<dir> CRUSTACEAN_SHOT="<screen>:<png>" ./target/release/crustacean`.

## Crustacean integration (separate repo)

Both Banking (`/api/bank/*`) and Scratch-style Game Studio (`/api/studio/*`) are wired
natively into Crustacean (`~/projects/snake-game/crustacean`) in addition to the server's
`/bank/` and `/studio/` web UIs:
- **Bank GUI** (`src/screens_bank.rs`, `src/online.rs`): 5 tabs — **Vaults & Insurance**
  (with active coverage display + Silver/Gold/Platinum policy store), **Stock Market**
  (live server economy strip, clickable ticker sparklines, full price chart with economy
  fair-value line, position/P&L, Buy/Sell terminal), **Loans & Credit**, **Events &
  History**, and **How It Works** guide (Stock Market, Events, and Guide work logged out).
- **Studio IDE & Player** (`src/studio.rs`, `src/screens_studio.rs`, `src/audio.rs`,
  `src/net.rs`, `web/crustacean-net.js`): Play/Community/Editor, built-in 16×16 pixel
  sprite editor + PNG file import (desktop & browser), multi-note synth sound editor with
  live playback, movement/NPC/dialogue/tile/function blocks, and ordinary Crustacean map
  rendering (`pack` theme using `BoardColors`, checkerboard, 3D walls, drawn fruits/portals,
  and smooth interpolated snake using the player's equipped `Skin` + `My Skin` toggle).
- **Grand Casino & Venue Themes** (`src/screens_casino.rs`, `src/ui.rs`, `src/screens_main.rs`):
  Multi-asset wager builder (SP, Savings, tradeable Skins/Packs, live Bank Stocks),
  multiplayer card lobbies (Texas Hold'em Poker, Multiplayer Blackjack, 3-Card Asset
  Showdown with AI bots), Solo Blackjack, Snake Slots, European Roulette, Venom Mines,
  Snake Crash, Serpent Plinko, Stats/Feed, 5-umbrella home menu (`Snake`, `Banking`,
  `Market`, `Casino`, `Studio`) with Settings & Board Packs on the top-left gear,
  automatic "What's New" update popup (`settings.last_seen_version`), and bespoke
  venue themes (`Theme::Casino`, `Theme::Bank`, `Theme::Market`, `Theme::Studio`, `Theme::Snake`).
- Whenever you change exported bank/studio/casino/economy/cosmetic/rule data, re-export
  `tools/export_catalog.py ../snake-game/crustacean/assets`, run `cargo test --release`,
  and rebuild `./web/build-web.sh`.

## Working here

- Commit, push, release and deploy **only when the user says so** ("push it").
- Never commit `bash.sh` (it holds a token) or `bug-reports/`.
- Releases: bump `opensnake/__init__.py` and `pyproject.toml` (and Crustacean's
  `Cargo.toml`), tag `vX.Y.Z` in both repos, `gh release create` for this one
  (Crustacean's CI attaches its builds to its tag).
- Back up the live database before deploying or changing data by hand.
- Commit messages end with the Co-Authored-By line the session asks for.
- Everything is virtual: snake points and items are never bought or cashed out with
  real money.
