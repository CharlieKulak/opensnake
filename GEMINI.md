# OpenSnake

The OpenSnake **server** and the shared **rules package**. Clients (games) live in
their own repos and talk to this server: Crustacean (Rust, the main game) at
`~/projects/snake-game/crustacean`; PySnake (pygame) is archived and retired.
`docs/protocol.md` is the API for client authors: keep it up to date with every
endpoint or message you add or change.

## Layout

- `opensnake/server.py`: aiohttp server and the SQLite `Database` (accounts, points
  ledger, items, market, trades, jackpot, battle pass, dailies, story progress,
  salaries, banking vaults/loans/risk events, Studio games/likes/scores, versus rooms,
  battles, the anti-cheat checks). Schema changes are
  `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE ... ADD COLUMN` migrations in
  `Database.__init__`: never break an existing database.
- `opensnake/game.py`, `modes.py`, `speedrun.py`: the game rules. Every random choice
  goes through `random.Random(seed)` in a fixed order.
- `opensnake/story.py` (levels, bosses, rewards), `duel.py` (split-board boss duels and
  online battles), `bots.py` (computer snakes), `cosmetics.py` (skins, packs, crates,
  economy constants), `weeks.py`.
- `opensnake/bank.py`: banking economy constants, savings/high-yield interest formulas,
  deposit insurance cap, periodic global vault risk events (`heist`, `dip`, `boom`,
  `calm`), 300–850 FICO-style credit score calculation, and loan tiers/rates.
- `opensnake/studio.py`: Scratch-style snake game declarative block AST schema,
  server-side validation (opcodes, block/script/depth limits), and built-in starter
  templates.
- `opensnake/web/bank/` and `opensnake/web/studio/`: built-in browser UIs served
  directly by the server at `/bank/` and `/studio/` using OpenSnake account auth
  (packaged as package data in `pyproject.toml`).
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
  points (and anti-macro clawbacks) exclude market, trade, jackpot, salary, and
  `bank:` ledger reasons.
- Ranked, gift (`UNTRADEABLE`) skins can't be sold, traded or put in the jackpot.
- **Banking balance & anti-abuse**:
  - Standard Savings earns 3.0%/day compound interest with free withdrawals; the first
    50,000 snake points are SnakeDIC insured, while balances above 50,000 are exposed
    to periodic vault risk events (heists/market dips every 6h, pushed live as `bank`
    over WebSocket).
  - High-Yield Vault earns 7.5%/day compound interest, has a 48h lockup (10% early
    withdrawal fee), and is 100% uninsured against risk events.
  - Loans use the 300–850 credit score (payment history, utilization, account standing,
    credit experience) with a 2% origination fee and a 5,000 starter cap on fresh
    accounts (`< 500` earned and 0 repaid loans). Overdue loans accrue daily late fees,
    penalize credit score, block new loans, default after 3 overdue days, and
    automatically garnish 30% of positive gameplay earnings in `Database.add_points`
    until repaid.
- **Game Studio safety**:
  - Studio games are stored as declarative block ASTs validated by
    `studio.validate_project()` (never arbitrary JS `eval`, capped at 30 scripts,
    250 blocks, and 6 nesting levels, with bounded runtime step budgets per tick).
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

## Crustacean follow-up (separate repo)

The banking (`/api/bank/*`, `/bank/`) and Scratch-style Game Studio (`/api/studio/*`,
`/studio/`) systems are implemented on the server with built-in web UIs and exported in
`tools/export_catalog.py`. When working in `~/projects/snake-game/crustacean`:
- Re-export `catalog.json` and `golden.json` into `../snake-game/crustacean/assets`.
- Wire Bank and Studio access/UI into Crustacean and run `cargo test --release`.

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
