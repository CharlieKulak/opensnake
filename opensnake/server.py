"""OpenSnake server: accounts, snake points, world records, versus and the site's web clients.

Run it on the computer that hosts your OpenSnake website:

    opensnake-server --port 8000        (or: python -m opensnake)

Any game that speaks the API below is a client: Crustacean and PySnake are two.
The site serves the web builds in web-support/clients/ (see web-support/README.md).

Everything it stores (accounts, records) lives in its own data folder, so two
websites running their own server have separate logins and leaderboards.

HTTP API (JSON):
    POST /api/register  {username, password}     -> {token, username}
    POST /api/login     {username, password}     -> {token, username}
    POST /api/logout    (Authorization: Bearer)  -> {}
    GET  /api/me        (Authorization: Bearer)  -> your profile, points, rank and items
    POST /api/profile   {bio?, avatar?, skin?}   -> your profile
    POST /api/profile/picture  {png} (base64)    -> your profile, with your own picture as the avatar
    GET  /api/pictures/{name}                    -> {png, version}: a player's own picture
    GET  /api/users?q=                           -> {users: [...]}            (search by name)
    GET  /api/users/{name}                       -> a player's profile
    GET  /api/friends                            -> {friends, incoming, outgoing}
    POST /api/friends/add     {name}             -> send (or accept) a friend request
    POST /api/friends/remove  {name}             -> unfriend, decline or cancel
    POST /api/store/buy       {item}             -> buy a shop skin with snake points
    POST /api/store/open      {crate}            -> open a loot box: {item, new, copies, points}
    GET  /api/market?q=&rarity=&sort=            -> {listings, mine}: skins and packs players are selling
    POST /api/market/list     {item, price}      -> put one copy of an item up for sale
    POST /api/market/cancel   {id}               -> take your listing down (you get the item back)
    POST /api/market/buy      {id}               -> buy a listing
    GET  /api/daily                              -> today's three challenges and your progress
    GET  /api/login-reward                       -> {ready, streak, step, rewards}: today's login reward
    POST /api/login-reward/claim                 -> claim it (points, or a loot box: {item, new, ...})
    GET  /api/trades                             -> {incoming, outgoing, history}
    POST /api/trades  {to, give, give_points, want, want_points} -> offer a trade (items: "skin:id"...)
    POST /api/trades/answer  {id, action}        -> accept, decline (offered to you) or cancel (yours)
    GET  /api/users/{name}/items                 -> {name, items: {item: copies}}: what they could trade
    GET  /api/replay/{category}                  -> {player, time_ms, date, run}: the WR run, to watch
    GET  /api/jackpot                            -> the pot: players (items, value, chance), total, seconds_left, last draw
    POST /api/jackpot/enter   {items}            -> put items in the pot (drawn 45 s after a second player joins)
    POST /api/daily/claim     {id} (0-2 or "bonus") -> claim a finished challenge's snake points
    POST /api/rounds          {fruit}            -> snake points for a finished round
    GET  /api/categories?q=&sort=top|popular|new -> community custom speedrun categories (search, sort)
    POST /api/categories/vote    {id, up}        -> upvote a community category (up: false takes it back)
    POST /api/categories      {def}              -> share a custom category: {id, new, name, creator}
    POST /api/categories/rename  {id, name}      -> rename a category you made
    GET  /api/rankings                           -> the community leaderboard: scores out of 100
    GET  /api/weekly                             -> this week's 10 speedrun categories, with their WRs
    GET  /api/battlepass                         -> this week's pass: your level, XP and the reward track
    POST /api/battlepass/buy                     -> buy this week's pass
    POST /api/battlepass/claim  {level}          -> claim the reward at a level you've reached
    GET  /api/messages                           -> {chats: [{name, last, unread}], unread}
    GET  /api/messages/{name}?before=id          -> {messages: [...]} with a friend (marks them read)
    POST /api/messages        {to, body}         -> send a friend a message (also pushed live as "dm")
    GET  /api/info                               -> {server, version, site}
    GET  /api/clients                            -> {default, clients: [{name, path}]}: the site's web clients
    GET  /api/records                            -> {records: {category: {time_ms, player, date}}}
    GET  /api/leaderboard/{category}             -> {entries: [{player, time_ms, date}]}
    POST /api/runs      (Authorization: Bearer)  run file -> {valid, message, time_ms, rank, wr, pb}
WebSocket /ws: versus rooms (see Room).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import math
import random
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiohttp import WSMsgType, web

from . import __version__
from . import bank
from . import casino
from . import casino_engine
from . import cosmetics as cos
from . import story
from . import studio
from .bots import BOT_NAMES, LEVEL_NAMES, LEVELS
from .bots import choose as bot_choose
from .duel import BOSS, BOT_SLOPPY, YOU, Battle, Duel, replay_duel
from .game import DIRS, MAX_LATE_MOVES, Game, game_to_state
from .modes import BUILTIN_MODE_IDS, VERSUS_MODES, VERSUS_SIZES, speed_ms
from .speedrun import replay_round
from .speedrun import (CATEGORY_BY_ID, CUSTOM_PREFIX, WEEKLY_PREFIX, category_def, category_from_def,
                       find_category, verify, weekly_categories)
from .weeks import previous_week, time_left, week_end, week_id, week_start

REPO = Path(__file__).resolve().parents[1]
WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_DATA = REPO / "web-support" / "data"
# Web clients the site serves: one folder each (with an index.html), served at /<folder>/
DEFAULT_CLIENTS = REPO / "web-support" / "clients"
CLIENT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
PREFERRED_CLIENTS = ["crustacean", "py"]  # the default client (at /), if there and no other is chosen

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{3,20}$")
MIN_PASSWORD = 4
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # no I or O, which look like 1 and 0

MAX_TEAM = 4
DEFAULT_SETTINGS = {"size": "medium", "speed": 0.5, "apples": 3, "goal": 0, "modes": [], "format": "classic"}
MAX_BATTLE = 4  # "battle" format: everyone on their own board, combos send junk (duel.py)
MAX_MATCH_NAME = 32
MAX_LISTED = 50  # public matches returned per search
MAX_BIO = 160
MAX_CATEGORY_NAME = 40
MAX_CATEGORIES_EACH = 50  # community categories one player can make
MAX_MESSAGE = 500
MESSAGE_GAP = 0.3   # seconds between messages from one account (no flooding)
MAX_ROUND_FRUIT = 300  # most fruit one round counts towards daily challenges
ROUND_GAP = 2.0  # seconds between paid single-player rounds (one account can't farm faster)
# One account at a time earns from playing on each network (IP address): another account on
# the same one earns nothing from rounds or matches until the first has been quiet this long.
# (Two browsers, two accounts, one computer: only one of them gets paid.)
IP_EARN_WINDOW = 10 * 60
# "Are you still here?": after this long playing without a break, the game asks. No answer
# within CHECK_SECONDS of it showing (or still playing without it ever being seen) and the
# last PENALTY_HOURS of earnings are taken back, and the player is kicked.
PLAY_LIMIT = 2.5 * 3600
PLAY_BREAK = 15 * 60       # a break this long starts a new session
CHECK_SECONDS = 20
CHECK_GRACE = 6            # (for the answer's trip to the server)
CHECK_UNSEEN = 120         # a check the game never showed, while the account keeps playing
PENALTY_HOURS = 6
ROUND_DAILY_CAP = 150_000  # most snake points single-player rounds pay an account (or a network) in a day
MAX_PICTURE_BYTES = 256 * 1024
MAX_PICTURE_SIDE = 512
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def clean_text(value, limit: int, single_spaced: bool = True) -> str:
    """Text players typed, as shown to others: printable characters only, trimmed to ``limit``.

    ``single_spaced`` also turns runs of spaces into one (names, bios); messages keep theirs."""
    text = "".join(ch for ch in str(value or "") if ch.isprintable())
    if single_spaced:
        text = " ".join(text.split())
    return text.strip()[:limit].strip()


def _parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- storage ----------------------------------------------------------------------

class Database:
    """Accounts, login tokens and speedrun runs in one SQLite file."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            BEGIN;
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                salt BLOB NOT NULL, pw BLOB NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, category TEXT NOT NULL,
                time_ms INTEGER NOT NULL, run TEXT NOT NULL, created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS runs_cat ON runs(category, time_ms);
            CREATE TABLE IF NOT EXISTS inventory (
                user_id INTEGER NOT NULL, item TEXT NOT NULL, created TEXT NOT NULL,
                PRIMARY KEY (user_id, item));
            CREATE TABLE IF NOT EXISTS friends (
                a INTEGER NOT NULL, b INTEGER NOT NULL, accepted INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL,
                PRIMARY KEY (a, b));  -- a asked b
            CREATE TABLE IF NOT EXISTS categories (
                id TEXT PRIMARY KEY, def TEXT NOT NULL, name TEXT NOT NULL, creator INTEGER NOT NULL,
                created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS category_votes (
                category TEXT NOT NULL, user_id INTEGER NOT NULL, created TEXT NOT NULL,
                PRIMARY KEY (category, user_id));
            CREATE TABLE IF NOT EXISTS wr_hold (
                category TEXT PRIMARY KEY, user_id INTEGER NOT NULL, since TEXT NOT NULL, paid INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY, sender INTEGER NOT NULL, recipient INTEGER NOT NULL, body TEXT NOT NULL,
                created TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS messages_pair ON messages(sender, recipient, id);
            CREATE TABLE IF NOT EXISTS week_resets (week TEXT PRIMARY KEY, n INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS battlepass (
                user_id INTEGER NOT NULL, week TEXT NOT NULL, xp INTEGER NOT NULL DEFAULT 0,
                owned INTEGER NOT NULL DEFAULT 0, claimed TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (user_id, week));
            CREATE TABLE IF NOT EXISTS pictures (
                user_id INTEGER PRIMARY KEY, png BLOB NOT NULL, version TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ledger (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, amount INTEGER NOT NULL, reason TEXT NOT NULL,
                created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS listings (
                id INTEGER PRIMARY KEY, seller INTEGER NOT NULL, item TEXT NOT NULL, price INTEGER NOT NULL,
                created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS listings_item ON listings(item, price);
            CREATE TABLE IF NOT EXISTS salaries (
                user_id INTEGER PRIMARY KEY, amount INTEGER NOT NULL, every_days REAL NOT NULL,
                next_pay TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS story (
                user_id INTEGER NOT NULL, stage TEXT NOT NULL, stars INTEGER NOT NULL DEFAULT 0,
                best_ms INTEGER, paid INTEGER NOT NULL DEFAULT 0, done TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (user_id, stage));
            CREATE TABLE IF NOT EXISTS jackpot_rounds (
                id INTEGER PRIMARY KEY, status TEXT NOT NULL DEFAULT 'open', created TEXT NOT NULL,
                ends TEXT NOT NULL DEFAULT '', winner INTEGER, total INTEGER NOT NULL DEFAULT 0,
                done TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS jackpot_entries (
                id INTEGER PRIMARY KEY, round INTEGER NOT NULL, user_id INTEGER NOT NULL, item TEXT NOT NULL,
                value INTEGER NOT NULL, created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS jackpot_entries_round ON jackpot_entries(round);
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY, sender INTEGER NOT NULL, recipient INTEGER NOT NULL,
                give TEXT NOT NULL, give_points INTEGER NOT NULL, want TEXT NOT NULL, want_points INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', created TEXT NOT NULL, done TEXT NOT NULL DEFAULT '');
            CREATE INDEX IF NOT EXISTS trades_open ON trades(status, recipient, sender);
            CREATE TABLE IF NOT EXISTS daily (
                user_id INTEGER NOT NULL, day TEXT NOT NULL, progress TEXT NOT NULL DEFAULT '{}',
                claimed TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (user_id, day));
            CREATE TABLE IF NOT EXISTS bank_accounts (
                user_id INTEGER PRIMARY KEY,
                savings INTEGER NOT NULL DEFAULT 0,
                high_yield INTEGER NOT NULL DEFAULT 0,
                savings_frac REAL NOT NULL DEFAULT 0.0,
                hy_frac REAL NOT NULL DEFAULT 0.0,
                hy_lock_until TEXT NOT NULL DEFAULT '',
                last_interest TEXT NOT NULL,
                history_points INTEGER NOT NULL DEFAULT 0,
                on_time_loans INTEGER NOT NULL DEFAULT 0,
                late_loans INTEGER NOT NULL DEFAULT 0,
                defaults INTEGER NOT NULL DEFAULT 0,
                total_interest_earned INTEGER NOT NULL DEFAULT 0,
                total_risk_lost INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS bank_loans (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                principal INTEGER NOT NULL,
                remaining_principal INTEGER NOT NULL,
                accrued_interest INTEGER NOT NULL DEFAULT 0,
                interest_frac REAL NOT NULL DEFAULT 0.0,
                late_fees INTEGER NOT NULL DEFAULT 0,
                daily_rate REAL NOT NULL,
                term_days INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created TEXT NOT NULL,
                due_at TEXT NOT NULL,
                last_accrued TEXT NOT NULL,
                overdue_days_charged INTEGER NOT NULL DEFAULT 0,
                overdue_penalized INTEGER NOT NULL DEFAULT 0,
                default_penalized INTEGER NOT NULL DEFAULT 0,
                repaid_at TEXT NOT NULL DEFAULT '',
                total_paid INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS bank_loans_user ON bank_loans(user_id, status);
            CREATE TABLE IF NOT EXISTS bank_tx (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                amount INTEGER NOT NULL,
                detail TEXT NOT NULL,
                created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS bank_tx_user ON bank_tx(user_id, id);
            CREATE TABLE IF NOT EXISTS bank_events (
                id INTEGER PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                savings_rate REAL NOT NULL,
                high_yield_rate REAL NOT NULL,
                affected INTEGER NOT NULL DEFAULT 0,
                total_impact INTEGER NOT NULL DEFAULT 0,
                created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS bank_holdings (
                user_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                shares INTEGER NOT NULL DEFAULT 0,
                avg_cost REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (user_id, symbol));
            CREATE TABLE IF NOT EXISTS bank_stock_history (
                id INTEGER PRIMARY KEY,
                symbol TEXT NOT NULL,
                price INTEGER NOT NULL,
                created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS bank_stock_hist_sym ON bank_stock_history(symbol, id);
            CREATE TABLE IF NOT EXISTS studio_games (
                id INTEGER PRIMARY KEY,
                author_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                config TEXT NOT NULL,
                assets TEXT NOT NULL DEFAULT '{}',
                scripts TEXT NOT NULL,
                block_count INTEGER NOT NULL DEFAULT 0,
                published INTEGER NOT NULL DEFAULT 1,
                plays INTEGER NOT NULL DEFAULT 0,
                remixed_from INTEGER,
                created TEXT NOT NULL,
                updated TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS studio_games_pub ON studio_games(published, plays);
            CREATE TABLE IF NOT EXISTS studio_likes (
                game_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                created TEXT NOT NULL,
                PRIMARY KEY (game_id, user_id));
            CREATE TABLE IF NOT EXISTS studio_scores (
                game_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                score INTEGER NOT NULL,
                won INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                updated TEXT NOT NULL,
                PRIMARY KEY (game_id, user_id));
            CREATE INDEX IF NOT EXISTS studio_scores_top ON studio_scores(game_id, score DESC);
            CREATE TABLE IF NOT EXISTS casino_sessions (
                user_id INTEGER NOT NULL,
                game TEXT NOT NULL,
                state_json TEXT NOT NULL,
                updated TEXT NOT NULL,
                PRIMARY KEY (user_id, game));
            CREATE TABLE IF NOT EXISTS casino_history (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                game TEXT NOT NULL,
                stake_value INTEGER NOT NULL,
                payout_value INTEGER NOT NULL,
                profit INTEGER NOT NULL,
                assets_json TEXT NOT NULL DEFAULT '{}',
                detail TEXT NOT NULL DEFAULT '',
                created TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS casino_history_user ON casino_history(user_id, id DESC);
            CREATE TABLE IF NOT EXISTS casino_lobby_escrow (
                id INTEGER PRIMARY KEY,
                lobby_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                bundle_json TEXT NOT NULL,
                settled INTEGER NOT NULL DEFAULT 0,
                created TEXT NOT NULL);
        """)
        # Profile, points and rank columns (added in 2.0): add them to the users table if it's older.
        have = {r[1] for r in self.db.execute("PRAGMA table_info(users)")}
        for column, decl in (("points", "INTEGER NOT NULL DEFAULT 0"), ("bio", "TEXT NOT NULL DEFAULT ''"),
                             ("avatar", "TEXT NOT NULL DEFAULT ''"), ("skin", "TEXT NOT NULL DEFAULT ''"),
                             ("rp", "INTEGER NOT NULL DEFAULT 0"), ("wins", "INTEGER NOT NULL DEFAULT 0"),
                             ("losses", "INTEGER NOT NULL DEFAULT 0"), ("draws", "INTEGER NOT NULL DEFAULT 0"),
                             # daily login rewards (3.2): the last day claimed and the streak of days in a row
                             ("login_day", "TEXT NOT NULL DEFAULT ''"), ("login_streak", "INTEGER NOT NULL DEFAULT 0")):
            if column not in have:
                self.db.execute(f"ALTER TABLE users ADD COLUMN {column} {decl}")
        # The highest rank each player has reached, so rank-up rewards pay once (added in 2.6).
        new_best_rank = "best_rank" not in have
        if new_best_rank:
            self.db.execute("ALTER TABLE users ADD COLUMN best_rank INTEGER NOT NULL DEFAULT 0")
        # The battle pass's old daily XP cap (2.6 development; no longer used).
        have = {r[1] for r in self.db.execute("PRAGMA table_info(battlepass)")}
        for column, decl in (("day", "TEXT NOT NULL DEFAULT ''"), ("day_xp", "INTEGER NOT NULL DEFAULT 0")):
            if column not in have:
                self.db.execute(f"ALTER TABLE battlepass ADD COLUMN {column} {decl}")
        # Copies of items: you can own an item more than once (added in 2.6).
        if "qty" not in {r[1] for r in self.db.execute("PRAGMA table_info(inventory)")}:
            self.db.execute("ALTER TABLE inventory ADD COLUMN qty INTEGER NOT NULL DEFAULT 1")
        # Studio project asset library (PNG sprites + custom synth sounds).
        if "assets" not in {r[1] for r in self.db.execute("PRAGMA table_info(studio_games)")}:
            self.db.execute("ALTER TABLE studio_games ADD COLUMN assets TEXT NOT NULL DEFAULT '{}'")
        # Buyable vault insurance policy columns on bank_accounts.
        have_bank = {r[1] for r in self.db.execute("PRAGMA table_info(bank_accounts)")}
        for column, decl in (("insurance_tier", "TEXT NOT NULL DEFAULT ''"),
                             ("insurance_until", "TEXT NOT NULL DEFAULT ''")):
            if column not in have_bank:
                self.db.execute(f"ALTER TABLE bank_accounts ADD COLUMN {column} {decl}")
        self.db.commit()  # one write for all of it
        if new_best_rank:  # pay the rewards for ranks players had already reached
            for row in self.db.execute("SELECT id FROM users WHERE rp > 0").fetchall():
                self.rank_up(row["id"])
        self.casino = casino_engine.CasinoEngine(self)

    def close(self) -> None:
        self.db.close()

    @staticmethod
    def _hash(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)

    def register(self, name: str, password: str) -> str:
        if not NAME_RE.match(name or ""):
            raise ValueError("Username must be 3-20 letters, numbers, _ or -.")
        if len(password or "") < MIN_PASSWORD:
            raise ValueError(f"Password must be at least {MIN_PASSWORD} characters.")
        salt = secrets.token_bytes(16)
        try:
            cur = self.db.execute("INSERT INTO users (name, salt, pw, created) VALUES (?, ?, ?, ?)",
                                  (name, salt, self._hash(password, salt), now_iso()))
        except sqlite3.IntegrityError:
            raise ValueError("That username is taken.") from None
        self.db.commit()
        return self._new_session(cur.lastrowid)

    def login(self, name: str, password: str) -> tuple[str, str]:
        row = self.db.execute("SELECT id, name, salt, pw FROM users WHERE name = ?", (name or "",)).fetchone()
        if not row or not hmac.compare_digest(row["pw"], self._hash(password or "", row["salt"])):
            raise ValueError("Wrong username or password.")
        return self._new_session(row["id"]), row["name"]

    def _new_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token, user_id, now_iso()))
        self.db.commit()
        return token

    def user_for(self, token: str | None) -> sqlite3.Row | None:
        if not token:
            return None
        return self.db.execute("SELECT users.id, users.name FROM sessions JOIN users ON users.id = sessions.user_id "
                               "WHERE token = ?", (token,)).fetchone()

    def logout(self, token: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE token = ?", (token,))
        self.db.commit()

    def add_run(self, user_id: int, category: str, time_ms: int, run: dict) -> None:
        self.db.execute("INSERT INTO runs (user_id, category, time_ms, run, created) VALUES (?, ?, ?, ?, ?)",
                        (user_id, category, time_ms, json.dumps(run), now_iso()))
        self.db.commit()

    def leaderboard(self, category: str, limit: int = 50) -> list[dict]:
        rows = self.db.execute("""
            SELECT users.name AS player, MIN(runs.time_ms) AS time_ms, runs.created AS date
            FROM runs JOIN users ON users.id = runs.user_id
            WHERE runs.category = ? GROUP BY runs.user_id ORDER BY time_ms, date LIMIT ?""",
                               (category, limit)).fetchall()
        return [dict(r) for r in rows]

    def records(self) -> dict[str, dict]:
        out = {}
        for cat in [r[0] for r in self.db.execute("SELECT DISTINCT category FROM runs")]:
            best = self.leaderboard(cat, 1)
            if best:
                out[cat] = best[0]
        return out

    def best_for(self, user_id: int, category: str) -> int | None:
        row = self.db.execute("SELECT MIN(time_ms) FROM runs WHERE user_id = ? AND category = ?",
                              (user_id, category)).fetchone()
        return row[0]

    # -- snake points

    def add_points(self, user_id: int, amount: int, reason: str) -> int:
        """Change a balance (logged in the ledger) and return the new balance.

        Positive gameplay earnings are automatically partially garnished if the account
        has an overdue or defaulted bank loan."""
        self.db.execute("UPDATE users SET points = MAX(0, points + ?) WHERE id = ?", (amount, user_id))
        self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                        (user_id, amount, reason, now_iso()))
        self.db.commit()
        if amount > 0 and not reason.startswith(("bank:", "casino:", "market:", "trade:", "duplicate", "test")):
            self._garnish_overdue(user_id, amount)
        return self.points(user_id)

    def points(self, user_id: int) -> int:
        row = self.db.execute("SELECT points FROM users WHERE id = ?", (user_id,)).fetchone()
        return row[0] if row else 0

    def settle_wr_holds(self, now: datetime | None = None) -> list[tuple[str, int, int]]:
        """Pay world record holders for every full 3 days they've kept a built-in category's WR.

        Returns what was paid: [(category, user id, points)]."""
        now = now or datetime.now(timezone.utc)
        paid = []
        for cat in CATEGORY_BY_ID:
            best = self.db.execute("SELECT user_id, created FROM runs WHERE category = ? "
                                   "ORDER BY time_ms, created LIMIT 1", (cat,)).fetchone()
            if not best:
                continue
            hold = self.db.execute("SELECT * FROM wr_hold WHERE category = ?", (cat,)).fetchone()
            if not hold or hold["user_id"] != best["user_id"]:  # a new holder: count from when they set it
                self.db.execute("INSERT OR REPLACE INTO wr_hold VALUES (?, ?, ?, 0)",
                                (cat, best["user_id"], best["created"]))
                hold = {"user_id": best["user_id"], "since": best["created"], "paid": 0}
            since = datetime.strptime(hold["since"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            periods = int((now - since).total_seconds() // (cos.WR_HOLD_DAYS * 86400))
            if periods > hold["paid"]:
                amount = (periods - hold["paid"]) * cos.WR_HOLD_REWARD
                self.db.execute("UPDATE wr_hold SET paid = ? WHERE category = ?", (periods, cat))
                self.add_points(hold["user_id"], amount, f"held the {cat} world record")
                paid.append((cat, hold["user_id"], amount))
        self.db.commit()
        return paid

    # -- profiles

    def user_row(self, name: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM users WHERE name = ?", (name or "",)).fetchone()

    def user_by_id(self, user_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    def wrs_held(self, user_id: int) -> int:
        name = self.user_by_id(user_id)["name"].lower()
        return sum(1 for cat, rec in self.records().items() if cat in CATEGORY_BY_ID and rec["player"].lower() == name)

    def profile(self, row: sqlite3.Row, private: bool = False) -> dict:
        """What everyone can see about a player (plus points and items for the player themself)."""
        _i, rank, _c = cos.rank_for(row["rp"])
        out = {"name": row["name"], "bio": row["bio"], "avatar": row["avatar"] or cos.DEFAULT_AVATAR,
               "skin": row["skin"], "rp": row["rp"], "rank": rank, "wins": row["wins"], "losses": row["losses"],
               "draws": row["draws"], "joined": row["created"][:10], "wrs": self.wrs_held(row["id"])}
        if private:
            out["points"] = row["points"]
            out["inventory"] = self.inventory(row["id"])
            out["counts"] = self.counts(row["id"])
            out["best_rank"] = cos.RANKS[row["best_rank"]][1]
        return out

    def set_profile(self, user_id: int, data: dict) -> None:
        if "bio" in data:
            bio = clean_text(data["bio"], MAX_BIO)
            self.db.execute("UPDATE users SET bio = ? WHERE id = ?", (bio, user_id))
        if "avatar" in data:
            icon, color = cos.parse_avatar(data["avatar"])
            self.db.execute("UPDATE users SET avatar = ? WHERE id = ?", (f"{icon}:{color}", user_id))
        if "skin" in data:
            skin = str(data["skin"] or "")
            if skin and f"skin:{skin}" not in self.inventory(user_id):
                raise ValueError("You don't own that skin.")
            self.db.execute("UPDATE users SET skin = ? WHERE id = ?", (skin, user_id))
        self.db.commit()

    def set_picture(self, user_id: int, png: bytes) -> str:
        """Store a player's own profile picture (a small PNG) and make it their avatar."""
        if not png.startswith(PNG_SIGNATURE) or png[12:16] != b"IHDR":
            raise ValueError("The picture must be a PNG image.")
        if len(png) > MAX_PICTURE_BYTES:
            raise ValueError("That picture is too big (256 KB at most).")
        w, h = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
        if not (1 <= w <= MAX_PICTURE_SIDE and 1 <= h <= MAX_PICTURE_SIDE):
            raise ValueError(f"The picture can be at most {MAX_PICTURE_SIDE} x {MAX_PICTURE_SIDE} pixels.")
        version = hashlib.sha1(png).hexdigest()[:10]
        self.db.execute("INSERT OR REPLACE INTO pictures VALUES (?, ?, ?)", (user_id, png, version))
        self.db.execute("UPDATE users SET avatar = ? WHERE id = ?", (f"{cos.CUSTOM_AVATAR}:{version}", user_id))
        self.db.commit()
        return version

    def picture(self, user_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT png, version FROM pictures WHERE user_id = ?", (user_id,)).fetchone()

    def search_users(self, query: str, limit: int = 20) -> list[sqlite3.Row]:
        q = "%" + query.replace("\\", "").replace("%", "").replace("_", "\\_") + "%"
        return self.db.execute("SELECT * FROM users WHERE name LIKE ? ESCAPE '\\' "
                               "ORDER BY LENGTH(name), name LIMIT ?", (q, limit)).fetchall()

    # -- items

    def inventory(self, user_id: int) -> list[str]:
        """Every item a player owns (once each, however many copies)."""
        return [r[0] for r in self.db.execute("SELECT item FROM inventory WHERE user_id = ? ORDER BY created",
                                              (user_id,))]

    def counts(self, user_id: int) -> dict[str, int]:
        """How many copies of each item a player owns."""
        return dict(self.db.execute("SELECT item, qty FROM inventory WHERE user_id = ?", (user_id,)).fetchall())

    def copies(self, user_id: int, item: str) -> int:
        row = self.db.execute("SELECT qty FROM inventory WHERE user_id = ? AND item = ?", (user_id, item)).fetchone()
        return row[0] if row else 0

    def grant(self, user_id: int, item: str, commit: bool = True) -> bool:
        """Give a copy of an item; False if they already had one."""
        new = self.copies(user_id, item) == 0
        self.db.execute("INSERT INTO inventory (user_id, item, created, qty) VALUES (?, ?, ?, 1) "
                        "ON CONFLICT(user_id, item) DO UPDATE SET qty = qty + 1", (user_id, item, now_iso()))
        if commit:
            self.db.commit()
        return new

    def take(self, user_id: int, item: str) -> None:
        """Take one copy of an item away (into a market listing); unequips a skin when the last copy goes."""
        have = self.copies(user_id, item)
        if have <= 0:
            raise ValueError("You don't own that.")
        if have == 1:
            self.db.execute("DELETE FROM inventory WHERE user_id = ? AND item = ?", (user_id, item))
            kind, _, key = item.partition(":")
            if kind == "skin":
                self.db.execute("UPDATE users SET skin = '' WHERE id = ? AND skin = ?", (user_id, key))
        else:
            self.db.execute("UPDATE inventory SET qty = qty - 1 WHERE user_id = ? AND item = ?", (user_id, item))

    def buy(self, user_id: int, item: str) -> int:
        """Buy a shop skin or texture pack; returns the new balance."""
        price = cos.shop_price(item)
        if price is None:
            raise ValueError("That isn't sold in the shop.")
        if item in self.inventory(user_id):
            raise ValueError("You already own that.")
        if self.points(user_id) < price:
            raise ValueError("Not enough snake points.")
        self.grant(user_id, item)
        return self.add_points(user_id, -price, f"bought {item}")

    def open_crate(self, user_id: int, crate_id: str, rng=random, free: bool = False) -> dict:
        """Open a loot box (``free``: a battle pass reward, not bought)."""
        crate = cos.CRATE_BY_ID.get(crate_id)
        if not crate:
            raise ValueError("Unknown loot box.")
        if not free:
            if self.points(user_id) < crate.price:
                raise ValueError("Not enough snake points.")
            self.add_points(user_id, -crate.price, f"opened {crate_id}")
        return self.give_item(user_id, cos.roll(crate, rng))

    def give_item(self, user_id: int, item: str) -> dict:
        """Grant a copy of an item (a duplicate is another copy, to keep or sell on the market)."""
        new = self.grant(user_id, item)
        # ("refund" stays for older games, which show it for duplicates)
        return {"item": item, "new": new, "refund": 0, "copies": self.copies(user_id, item),
                "points": self.points(user_id)}

    # -- the player market

    def market(self, query: str = "", rarity: str = "", sort: str = "cheap", limit: int = 60) -> list[dict]:
        """Listings for sale, searched by item name and filtered by rarity."""
        order = {"cheap": "price, listings.id", "pricey": "price DESC, listings.id",
                 "new": "listings.id DESC"}.get(sort, "price, listings.id")
        rows = self.db.execute(f"SELECT listings.*, users.name AS seller_name FROM listings "
                               f"JOIN users ON users.id = listings.seller ORDER BY {order}").fetchall()
        words = query.lower().split()
        out = []
        for r in rows:
            name = cos.item_name(r["item"])
            if rarity and cos.item_rarity(r["item"]) != rarity:
                continue
            if not all(w in f"{name} {r['seller_name']}".lower() for w in words):
                continue
            out.append(self.listing(r, name))
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def listing(r: sqlite3.Row, name: str | None = None) -> dict:
        return {"id": r["id"], "item": r["item"], "name": name or cos.item_name(r["item"]),
                "rarity": cos.item_rarity(r["item"]), "price": r["price"], "seller": r["seller_name"],
                "created": r["created"]}

    def my_listings(self, user_id: int) -> list[dict]:
        rows = self.db.execute("SELECT listings.*, users.name AS seller_name FROM listings "
                               "JOIN users ON users.id = listings.seller WHERE seller = ? ORDER BY listings.id DESC",
                               (user_id,)).fetchall()
        return [self.listing(r) for r in rows]

    def list_item(self, user_id: int, item: str, price) -> dict:
        """Put one copy of an item up for sale (it's held by the market until it sells or you cancel)."""
        if cos.item_rarity(item) is None:
            raise ValueError("Unknown item.")
        if item in cos.UNTRADEABLE:
            raise ValueError("Ranked and gift skins can't be sold.")
        try:
            price = int(price)
        except (TypeError, ValueError):
            raise ValueError("Enter a price.") from None
        if not cos.MARKET_MIN_PRICE <= price <= cos.MARKET_MAX_PRICE:
            raise ValueError(f"Prices go from {cos.MARKET_MIN_PRICE:,} to {cos.MARKET_MAX_PRICE:,} snake points.")
        if self.db.execute("SELECT COUNT(*) FROM listings WHERE seller = ?", (user_id,)).fetchone()[0] \
                >= cos.MARKET_MAX_LISTINGS:
            raise ValueError(f"You can have {cos.MARKET_MAX_LISTINGS} things for sale at once.")
        with self.db:
            self.take(user_id, item)
            cur = self.db.execute("INSERT INTO listings (seller, item, price, created) VALUES (?, ?, ?, ?)",
                                  (user_id, item, price, now_iso()))
        return {"id": cur.lastrowid, "copies": self.copies(user_id, item)}

    def cancel_listing(self, user_id: int, listing_id) -> str:
        row = self.db.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if not row or row["seller"] != user_id:
            raise ValueError("That isn't one of your listings.")
        with self.db:
            self.db.execute("DELETE FROM listings WHERE id = ?", (listing_id,))
            self.grant(user_id, row["item"], commit=False)
        return row["item"]

    def buy_listing(self, user_id: int, listing_id) -> dict:
        """Buy a listing: the price goes to the seller (less the market fee) and the item to you."""
        row = self.db.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if not row:
            raise ValueError("That's already sold (or was taken off the market).")
        if row["seller"] == user_id:
            raise ValueError("That's your own listing: cancel it to get it back.")
        price, item = row["price"], row["item"]
        if self.points(user_id) < price:
            raise ValueError("Not enough snake points.")
        name = cos.item_name(item)
        fee = cos.market_fee(price)
        with self.db:
            self.db.execute("DELETE FROM listings WHERE id = ?", (listing_id,))
            self.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (price, user_id))
            self.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (price - fee, row["seller"]))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?), "
                            "(?, ?, ?, ?)", (user_id, -price, f"market: bought {item}", now_iso(),
                                             row["seller"], price - fee, f"market: sold {item}", now_iso()))
            self.grant(user_id, item, commit=False)
        return {"item": item, "name": name, "price": price, "seller_id": row["seller"], "fee": fee,
                "points": self.points(user_id), "copies": self.copies(user_id, item)}

    # -- the battle pass

    def current_week(self) -> str:
        """This week's name, with the restart suffix if the site restarted it ("2026-W46r1")."""
        week = week_id()
        row = self.db.execute("SELECT n FROM week_resets WHERE week = ?", (week,)).fetchone()
        return f"{week}r{row['n']}" if row else week

    def restart_week(self) -> str:
        """Start this week over: new weekly speedruns and a fresh battle pass until Monday.

        Everyone's pass levels start again from 0; anyone who'd bought the pass keeps it."""
        old = self.current_week()
        week = week_id()
        self.db.execute("INSERT INTO week_resets VALUES (?, 1) ON CONFLICT(week) DO UPDATE SET n = n + 1", (week,))
        new = self.current_week()
        self.db.execute("INSERT INTO battlepass (user_id, week, xp, owned) SELECT user_id, ?, 0, owned "
                        "FROM battlepass WHERE week = ? AND owned = 1", (new, old))
        self.db.commit()
        return new

    def pass_row(self, user_id: int, week: str | None = None) -> sqlite3.Row:
        """A player's pass for a week, started (with any levels past 100 from last week) if new."""
        week = week or self.current_week()
        row = self.db.execute("SELECT * FROM battlepass WHERE user_id = ? AND week = ?", (user_id, week)).fetchone()
        if row:
            return row
        # A new calendar week carries over levels past 100; a restarted week starts from 0.
        last = None if "r" in week else self.db.execute(
            "SELECT xp FROM battlepass WHERE user_id = ? AND week = ?", (user_id, previous_week(week))).fetchone()
        carry = max(0, last["xp"] - cos.PASS_LEVELS * cos.LEVEL_XP) if last else 0
        self.db.execute("INSERT OR IGNORE INTO battlepass (user_id, week, xp) VALUES (?, ?, ?)", (user_id, week, carry))
        self.db.commit()
        return self.pass_row(user_id, week)

    def add_xp(self, user_id: int, xp: int) -> int:
        """Add battle pass XP; returns what was added."""
        if xp <= 0:
            return 0
        row = self.pass_row(user_id)
        self.db.execute("UPDATE battlepass SET xp = xp + ? WHERE user_id = ? AND week = ?", (xp, user_id, row["week"]))
        self.db.commit()
        return xp

    def buy_pass(self, user_id: int) -> int:
        row = self.pass_row(user_id)
        if row["owned"]:
            raise ValueError("You already have this week's pass.")
        if self.points(user_id) < cos.PASS_PRICE:
            raise ValueError("Not enough snake points.")
        self.db.execute("UPDATE battlepass SET owned = 1 WHERE user_id = ? AND week = ?", (user_id, row["week"]))
        return self.add_points(user_id, -cos.PASS_PRICE, f"battle pass {row['week']}")

    def claim_pass(self, user_id: int, level: int, rng=random) -> dict:
        row = self.pass_row(user_id)
        week = row["week"]
        tier = next((t for t in cos.battle_pass(week) if t["level"] == level), None)
        claimed = json.loads(row["claimed"])
        if not tier:
            raise ValueError("There's no reward at that level.")
        if not row["owned"]:
            raise ValueError("Buy this week's pass to claim its rewards.")
        if cos.pass_level(row["xp"]) < level:
            raise ValueError(f"Reach level {level} first.")
        if level in claimed:
            raise ValueError("You've already claimed that.")
        claimed.append(level)
        self.db.execute("UPDATE battlepass SET claimed = ? WHERE user_id = ? AND week = ?",
                        (json.dumps(claimed), user_id, week))
        self.db.commit()
        if tier["kind"] == "points":
            return {"tier": tier, "points": self.add_points(user_id, tier["amount"], f"battle pass level {level}")}
        if tier["kind"] == "crate":
            return {"tier": tier, **self.open_crate(user_id, tier["crate"], rng, free=True)}
        return {"tier": tier, **self.give_item(user_id, tier["item"])}

    def pass_info(self, user_id: int) -> dict:
        row = self.pass_row(user_id)
        week, xp = row["week"], row["xp"]
        level = cos.pass_level(xp)
        claimed = set(json.loads(row["claimed"]))
        return {"week": week, "ends": week_end(week).strftime("%Y-%m-%dT%H:%M:%SZ"), "left": time_left(week),
                "owned": bool(row["owned"]), "price": cos.PASS_PRICE, "xp": xp, "level": level,
                "level_xp": cos.LEVEL_XP, "into_level": xp - level * cos.LEVEL_XP, "max": cos.PASS_LEVELS,
                "tiers": [{**t, "claimed": t["level"] in claimed, "reached": level >= t["level"]}
                          for t in cos.battle_pass(week)]}

    # -- friends

    def friendship(self, me: int, other: int) -> str:
        """none / friends / outgoing (I asked) / incoming (they asked)."""
        row = self.db.execute("SELECT a, accepted FROM friends WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)",
                              (me, other, other, me)).fetchone()
        if not row:
            return "none"
        if row["accepted"]:
            return "friends"
        return "outgoing" if row["a"] == me else "incoming"

    def add_friend(self, me: int, other: int) -> str:
        if me == other:
            raise ValueError("That's you!")
        state = self.friendship(me, other)
        if state == "incoming":  # they already asked: accept
            self.db.execute("UPDATE friends SET accepted = 1 WHERE a = ? AND b = ?", (other, me))
            state = "friends"
        elif state == "none":
            self.db.execute("INSERT INTO friends VALUES (?, ?, 0, ?)", (me, other, now_iso()))
            state = "outgoing"
        self.db.commit()
        return state

    def remove_friend(self, me: int, other: int) -> None:
        self.db.execute("DELETE FROM friends WHERE (a = ? AND b = ?) OR (a = ? AND b = ?)", (me, other, other, me))
        self.db.commit()

    def friends(self, me: int) -> dict:
        out = {"friends": [], "incoming": [], "outgoing": []}
        rows = self.db.execute("SELECT * FROM friends WHERE a = ? OR b = ?", (me, me)).fetchall()
        for r in rows:
            other = r["b"] if r["a"] == me else r["a"]
            key = "friends" if r["accepted"] else ("outgoing" if r["a"] == me else "incoming")
            out[key].append(other)
        return out

    # -- messages

    def send_message(self, sender: int, recipient: int, body) -> dict:
        if self.friendship(sender, recipient) != "friends":
            raise PermissionError("You can only message your friends.")
        text = clean_text(body, MAX_MESSAGE, single_spaced=False)
        if not text:
            raise ValueError("Type a message.")
        cur = self.db.execute("INSERT INTO messages (sender, recipient, body, created) VALUES (?, ?, ?, ?)",
                              (sender, recipient, text, now_iso()))
        self.db.commit()
        return self.message(cur.lastrowid)

    def message(self, message_id: int) -> dict:
        r = self.db.execute("""SELECT messages.*, s.name AS sender_name, t.name AS recipient_name FROM messages
                               JOIN users s ON s.id = messages.sender JOIN users t ON t.id = messages.recipient
                               WHERE messages.id = ?""", (message_id,)).fetchone()
        return {"id": r["id"], "from": r["sender_name"], "to": r["recipient_name"], "body": r["body"],
                "created": r["created"], "read": bool(r["read"])}

    def conversation(self, me: int, other: int, before: int | None = None, limit: int = 50) -> list[dict]:
        """The latest messages between two players (oldest first), and mark theirs to me as read."""
        rows = self.db.execute("""SELECT id FROM messages WHERE ((sender = ? AND recipient = ?) OR (sender = ? AND
                                  recipient = ?)) AND id < ? ORDER BY id DESC LIMIT ?""",
                               (me, other, other, me, before or 1 << 62, limit)).fetchall()
        self.db.execute("UPDATE messages SET read = 1 WHERE sender = ? AND recipient = ? AND read = 0", (other, me))
        self.db.commit()
        return [self.message(r["id"]) for r in reversed(rows)]

    def chats(self, me: int) -> list[dict]:
        """Everyone you've messaged with: the last message and how many of theirs you haven't read."""
        rows = self.db.execute("""
            SELECT CASE WHEN sender = ? THEN recipient ELSE sender END AS other, MAX(id) AS last,
                   SUM(CASE WHEN recipient = ? AND read = 0 THEN 1 ELSE 0 END) AS unread
            FROM messages WHERE sender = ? OR recipient = ? GROUP BY other ORDER BY last DESC""",
                               (me, me, me, me)).fetchall()
        return [{"user": r["other"], "last": self.message(r["last"]), "unread": r["unread"]} for r in rows]

    # -- versus results

    def record_match(self, user_id: int, result: str, ranked: bool, points: int) -> dict:
        """Points (and, in ranked matches against other people, rank points) for a finished versus match."""
        delta = {"win": cos.RP_WIN, "loss": cos.RP_LOSS, "draw": cos.RP_DRAW}[result] if ranked else 0
        column = {"win": "wins", "loss": "losses", "draw": "draws"}[result]
        if ranked:
            self.db.execute(f"UPDATE users SET rp = MAX(0, rp + ?), {column} = {column} + 1 WHERE id = ?",
                            (delta, user_id))
        self.add_points(user_id, points, f"versus {result}")
        rank_ups = self.rank_up(user_id)
        rp = self.user_by_id(user_id)["rp"]
        return {"points": points, "balance": self.points(user_id), "rp": rp, "rp_change": delta,
                "rank": cos.rank_for(rp)[1], "rank_ups": rank_ups}

    def rank_up(self, user_id: int, rng=random) -> list[dict]:
        """Rewards for every rank reached for the first time: [{"rank", "rewards": [names]}].

        Each rank pays once: dropping down and climbing back up again pays nothing."""
        row = self.user_by_id(user_id)
        index = cos.rank_for(row["rp"])[0]
        best = row["best_rank"]
        if index <= best:
            return []
        self.db.execute("UPDATE users SET best_rank = ? WHERE id = ?", (index, user_id))
        self.db.commit()
        out = []
        for reached in range(best + 1, index + 1):
            name = cos.RANKS[reached][1]
            got = []
            for kind, value in cos.RANK_REWARDS.get(reached, []):
                if kind == "points":
                    self.add_points(user_id, value, f"reached {name}")
                    got.append(f"{value:,} snake points")
                elif kind == "crate":
                    res = self.open_crate(user_id, value, rng, free=True)
                    got.append(f"{cos.CRATE_BY_ID[value].name}: {cos.item_name(res['item'])}")
                else:
                    self.grant(user_id, value)
                    got.append(cos.item_name(value))
            out.append({"rank": name, "rewards": got})
        return out

    # -- daily login rewards

    def login_reward_info(self, user_id: int, day: str | None = None) -> dict:
        """Today's login reward: the day of the streak it would be, what each day gives, and
        whether it's been claimed. Missing a day starts the streak again."""
        day = day or self.today()
        row = self.user_by_id(user_id)
        yesterday = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        claimed = row["login_day"] == day
        if claimed:
            streak = row["login_streak"]
        else:
            streak = row["login_streak"] + 1 if row["login_day"] == yesterday else 1
        step = (streak - 1) % len(cos.LOGIN_REWARDS)
        return {"ready": not claimed, "streak": streak, "step": step,
                "rewards": [cos.login_reward_name(r) for r in cos.LOGIN_REWARDS],
                "milestones": [{"day": d, "reward": cos.login_reward_name(cos.LOGIN_REWARDS[d - 1])}
                               for d in cos.LOGIN_MILESTONES]}

    def claim_login_reward(self, user_id: int, rng=random, day: str | None = None) -> dict:
        day = day or self.today()
        info = self.login_reward_info(user_id, day)
        if not info["ready"]:
            raise ValueError("You've had today's reward: come back tomorrow.")
        self.db.execute("UPDATE users SET login_day = ?, login_streak = ? WHERE id = ?", (day, info["streak"], user_id))
        self.db.commit()
        rewards = cos.LOGIN_REWARDS[info["step"]]
        opened = []
        for kind, value in rewards:
            if kind == "points":
                self.add_points(user_id, value, f"login reward, day {info['streak']}")
            else:
                opened.append({**self.open_crate(user_id, value, rng, free=True), "crate": value})
        out = {"reward": cos.login_reward_name(rewards), "kind": "crate" if opened else "points",
               "opened": opened, **self.login_reward_info(user_id, day), "points": self.points(user_id)}
        if opened:  # (the first loot box's item at the top level too, as before)
            out.update({k: opened[0][k] for k in ("item", "new", "copies", "crate")})
        return out

    # -- salaries: points paid to a player every few days by the site's owner

    def set_salary(self, name: str, amount: int, every_days: float, now: datetime | None = None) -> str:
        """Pay a player `amount` snake points every `every_days` days, starting now (0 stops it).
        Salaries aren't earnings: they don't count on the leaderboard."""
        row = self.user_row(name)
        if not row:
            raise LookupError(f"No player called {name}.")
        if amount <= 0:
            self.db.execute("DELETE FROM salaries WHERE user_id = ?", (row["id"],))
            self.db.commit()
            return f"{row['name']}'s salary stopped."
        now = now or datetime.now(timezone.utc)
        self.db.execute("INSERT INTO salaries (user_id, amount, every_days, next_pay) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(user_id) DO UPDATE SET amount = excluded.amount, every_days = excluded.every_days",
                        (row["id"], int(amount), float(every_days), now.strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.db.commit()
        return f"{row['name']} is paid {int(amount):,} snake points every {every_days:g} days."

    def pay_salaries(self, now: datetime | None = None) -> list[tuple[int, int]]:
        """Pay every salary that's due (each pay day once, even after the server was down)."""
        now = now or datetime.now(timezone.utc)
        paid = []
        for r in self.db.execute("SELECT * FROM salaries").fetchall():
            due = _parse_iso(r["next_pay"])
            if due > now:
                continue
            self.add_points(r["user_id"], r["amount"], "salary")
            nxt = due + timedelta(days=r["every_days"])
            if nxt <= now:  # (down for longer than a pay period: no back pay, the next is a period from now)
                nxt = now + timedelta(days=r["every_days"])
            self.db.execute("UPDATE salaries SET next_pay = ? WHERE user_id = ?",
                            (nxt.strftime("%Y-%m-%dT%H:%M:%SZ"), r["user_id"]))
            self.db.commit()
            paid.append((r["user_id"], r["amount"]))
        return paid

    # -- story mode

    def story_stars(self, user_id: int | None) -> dict[str, int]:
        """stage -> stars (bosses: 1 once beaten)."""
        if user_id is None:
            return {}
        return dict(self.db.execute("SELECT stage, stars FROM story WHERE user_id = ?", (user_id,)).fetchall())

    def story_view(self, user_id: int | None) -> dict:
        """Story mode's chapters with this player's stars, bests and what's unlocked."""
        rows = {} if user_id is None else {r["stage"]: r for r in self.db.execute(
            "SELECT * FROM story WHERE user_id = ?", (user_id,)).fetchall()}
        stars = {k: r["stars"] for k, r in rows.items()}
        out = story.story_def()
        total = 0
        for ch in out["chapters"]:
            for lv in ch["levels"]:
                r = rows.get(lv["id"])
                lv.update({"stars": r["stars"] if r else 0, "best_ms": r["best_ms"] if r else None,
                           "unlocked": story.unlocked(lv["id"], stars)})
                total += lv["stars"]
            stage = f"boss-{ch['num']}"
            ch["boss"].update({"beaten": stars.get(stage, 0) >= 1, "unlocked": story.unlocked(stage, stars),
                               "wins": rows[stage]["paid"] if stage in rows else 0})
        out.update({"stars": total, "max_stars": 3 * len(story.LEVEL_BY_ID),
                    "bosses_beaten": sum(1 for k, v in stars.items() if k.startswith("boss-") and v >= 1)})
        return out

    def story_level_done(self, user_id: int, level, earned: list[bool], elapsed: float) -> dict:
        """Record a finished level (best stars and time) and pay any stars not paid before.
        Stars are paid once each: a later run that earns the same star again pays nothing."""
        row = self.db.execute("SELECT * FROM story WHERE user_id = ? AND stage = ?", (user_id, level.id)).fetchone()
        old_stars = row["stars"] if row else 0
        stars = max(old_stars, sum(earned))
        # (which stars have been paid: a bit each, so the second and third can come in any order)
        paid = row["paid"] if row else 0
        now_bits = sum(1 << k for k, got in enumerate(earned) if got)
        new_bits = now_bits & ~paid
        per_star = story.STAR_POINTS[level.chapter]
        earned_points = per_star * bin(new_bits).count("1")
        best = int(round(elapsed)) if not row or row["best_ms"] is None else min(row["best_ms"], int(round(elapsed)))
        with self.db:
            self.db.execute("INSERT INTO story (user_id, stage, stars, best_ms, paid, done) VALUES (?, ?, ?, ?, ?, ?) "
                            "ON CONFLICT(user_id, stage) DO UPDATE SET stars = excluded.stars, best_ms = excluded.best_ms, "
                            "paid = excluded.paid, done = excluded.done",
                            (user_id, level.id, stars, best, paid | now_bits, now_iso()))
        if earned_points:
            self.add_points(user_id, earned_points, f"story: {level.id}")
            self.add_xp(user_id, earned_points // 10)
        return {"stars": stars, "earned": earned, "new_stars": bin(new_bits).count("1"), "points_earned": earned_points,
                "best_ms": best, "new_best": not row or row["best_ms"] is None or best < row["best_ms"]}

    def story_boss_won(self, user_id: int, boss) -> dict:
        """Record beating a boss. The first win pays its rewards; later ones pay a little."""
        stage = f"boss-{boss.num}"
        row = self.db.execute("SELECT * FROM story WHERE user_id = ? AND stage = ?", (user_id, stage)).fetchone()
        first = not row or row["stars"] < 1
        with self.db:
            self.db.execute("INSERT INTO story (user_id, stage, stars, paid, done) VALUES (?, ?, 1, 1, ?) "
                            "ON CONFLICT(user_id, stage) DO UPDATE SET stars = 1, paid = paid + 1, done = excluded.done",
                            (user_id, stage, now_iso()))
        opened, points = [], 0
        rewards = boss.rewards if first else (("points", story.REMATCH_POINTS[boss.num]),)
        for kind, value in rewards:
            if kind == "points":
                points += value
                self.add_points(user_id, value, f"story: beat {boss.name}")
            elif kind == "crate":
                opened.append({**self.open_crate(user_id, value, free=True), "crate": value})
            else:
                info = self.give_item(user_id, value)
                opened.append({**info, "crate": ""})
        self.add_xp(user_id, 2_000 if first else 200)
        return {"first": first, "points_earned": points, "opened": opened, "points": self.points(user_id),
                "rewards": story.reward_names(rewards)}

    # -- the jackpot

    def jackpot_round(self, now: datetime | None = None) -> sqlite3.Row:
        """The pot taking entries now (a new one once the last is drawn)."""
        row = self.db.execute("SELECT * FROM jackpot_rounds WHERE status = 'open' ORDER BY id LIMIT 1").fetchone()
        if row:
            return row
        now = now or datetime.now(timezone.utc)
        self.db.execute("INSERT INTO jackpot_rounds (created) VALUES (?)", (now.strftime("%Y-%m-%dT%H:%M:%SZ"),))
        self.db.commit()
        return self.jackpot_round()

    def _jackpot_players(self, round_id: int) -> list[dict]:
        """Who's in a pot, in the order they joined: name, avatar, items, value."""
        players: dict[int, dict] = {}
        for e in self.db.execute("SELECT jackpot_entries.*, users.name, users.avatar FROM jackpot_entries JOIN users "
                                 "ON users.id = jackpot_entries.user_id WHERE round = ? ORDER BY jackpot_entries.id",
                                 (round_id,)).fetchall():
            p = players.setdefault(e["user_id"], {"user_id": e["user_id"], "name": e["name"],
                                                  "avatar": e["avatar"] or cos.DEFAULT_AVATAR, "items": [], "value": 0})
            p["items"].append(e["item"])
            p["value"] += e["value"]
        return list(players.values())

    def jackpot_enter(self, user_id: int, items, now: datetime | None = None) -> None:
        """Put items into the pot (they're held until the draw)."""
        now = now or datetime.now(timezone.utc)
        if not isinstance(items, list) or not 1 <= len(items) <= cos.JACKPOT_MAX_ITEMS:
            raise ValueError(f"Put in 1 to {cos.JACKPOT_MAX_ITEMS} skins or packs.")
        items = [str(i) for i in items]
        for it in items:
            if cos.item_rarity(it) is None:
                raise ValueError("Unknown item.")
            if it in cos.UNTRADEABLE:
                raise ValueError("Ranked and gift skins can't go in the jackpot.")
        rnd = self.jackpot_round(now)
        if rnd["ends"] and _parse_iso(rnd["ends"]) <= now:
            raise ValueError("The draw's happening: get in the next one.")
        players = self._jackpot_players(rnd["id"])
        mine = next((p for p in players if p["user_id"] == user_id), None)
        if not mine and len(players) >= cos.JACKPOT_MAX_PLAYERS:
            raise ValueError(f"This pot is full ({cos.JACKPOT_MAX_PLAYERS} players): get in the next one.")
        if mine and len(mine["items"]) + len(items) > cos.JACKPOT_MAX_ITEMS:
            raise ValueError(f"You can put {cos.JACKPOT_MAX_ITEMS} items in one pot.")
        if not self._has(user_id, items, 0):
            raise ValueError("You don't have everything you picked.")
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db:
            for it in items:
                self.take(user_id, it)
                self.db.execute("INSERT INTO jackpot_entries (round, user_id, item, value, created) VALUES (?, ?, ?, ?, ?)",
                                (rnd["id"], user_id, it, cos.item_value(it), stamp))
            joined = len({p["user_id"] for p in players} | {user_id})
            if joined >= 2 and not rnd["ends"]:  # a second player: the countdown starts
                ends = (now + timedelta(seconds=cos.JACKPOT_COUNTDOWN)).strftime("%Y-%m-%dT%H:%M:%SZ")
                self.db.execute("UPDATE jackpot_rounds SET ends = ? WHERE id = ?", (ends, rnd["id"]))

    def jackpot_tick(self, now: datetime | None = None, rng=None) -> dict | None:
        """Draw the pot once its countdown is over (or give a lone player's items back after a day).
        Returns what happened, or None."""
        now = now or datetime.now(timezone.utc)
        rnd = self.db.execute("SELECT * FROM jackpot_rounds WHERE status = 'open' ORDER BY id LIMIT 1").fetchone()
        if not rnd:
            return None
        players = self._jackpot_players(rnd["id"])
        stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        if not rnd["ends"]:
            if len(players) == 1 and now - _parse_iso(rnd["created"]) > timedelta(hours=cos.JACKPOT_LONE_HOURS):
                with self.db:
                    for it in players[0]["items"]:
                        self.grant(players[0]["user_id"], it, commit=False)
                    self.db.execute("UPDATE jackpot_rounds SET status = 'refunded', done = ? WHERE id = ?", (stamp, rnd["id"]))
                return {"round": rnd["id"], "refunded": players[0]["user_id"]}
            return None
        if _parse_iso(rnd["ends"]) > now:
            return None
        total = sum(p["value"] for p in players)
        rng = rng or secrets.SystemRandom()
        ticket = rng.random() * total  # (a bigger share of the pot, a bigger slice of the tickets)
        winner, upto = players[-1], 0
        for p in players:
            upto += p["value"]
            if ticket < upto:
                winner = p
                break
        with self.db:
            for p in players:
                for it in p["items"]:
                    self.grant(winner["user_id"], it, commit=False)
            self.db.execute("UPDATE jackpot_rounds SET status = 'done', winner = ?, total = ?, done = ? WHERE id = ?",
                            (winner["user_id"], total, stamp, rnd["id"]))
        return {"round": rnd["id"], "winner": winner["user_id"], "winner_name": winner["name"], "total": total,
                "players": [p["user_id"] for p in players]}

    def _jackpot_view(self, round_id: int) -> dict:
        players = self._jackpot_players(round_id)
        total = sum(p["value"] for p in players)
        return {"total": total, "players": [
            {"name": p["name"], "avatar": p["avatar"], "items": p["items"], "value": p["value"],
             "chance": round(100 * p["value"] / total, 1) if total else 0} for p in players]}

    def jackpot_state(self, now: datetime | None = None) -> dict:
        """The pot now (who's in, with what, their chances and the countdown), the last draw and
        recent winners."""
        now = now or datetime.now(timezone.utc)
        rnd = self.jackpot_round(now)
        left = max(0, int((_parse_iso(rnd["ends"]) - now).total_seconds() + 0.999)) if rnd["ends"] else None
        out = {"round": rnd["id"], "seconds_left": left, "countdown": cos.JACKPOT_COUNTDOWN,
               **self._jackpot_view(rnd["id"]), "last": None, "history": []}
        done = self.db.execute("SELECT jackpot_rounds.*, users.name AS winner_name FROM jackpot_rounds JOIN users "
                               "ON users.id = jackpot_rounds.winner WHERE status = 'done' ORDER BY id DESC LIMIT 6").fetchall()
        if done:
            out["last"] = {"round": done[0]["id"], "winner": done[0]["winner_name"], **self._jackpot_view(done[0]["id"])}
            out["history"] = [{"round": d["id"], "winner": d["winner_name"], "total": d["total"],
                               "players": len(self._jackpot_players(d["id"]))} for d in done]
        return out

    # -- trading items with other players

    def tradeable_counts(self, user_id: int) -> dict[str, int]:
        """What a player has that they could trade: copies not on the market, ranked skins aside."""
        return {it: n for it, n in self.counts(user_id).items() if n > 0 and it not in cos.UNTRADEABLE}

    @staticmethod
    def _item_list(items) -> list[str]:
        if not isinstance(items, list) or len(items) > cos.TRADE_MAX_ITEMS:
            raise ValueError(f"A trade can have up to {cos.TRADE_MAX_ITEMS} items on each side.")
        items = [str(i) for i in items]
        for it in items:
            if cos.item_rarity(it) is None:
                raise ValueError("Unknown item.")
            if it in cos.UNTRADEABLE:
                raise ValueError("Ranked and gift skins can't be traded.")
        return items

    @staticmethod
    def _points(n) -> int:
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            raise ValueError("Points must be a number.") from None
        if not 0 <= n <= cos.MARKET_MAX_PRICE:
            raise ValueError(f"Points in a trade go from 0 to {cos.MARKET_MAX_PRICE:,}.")
        return n

    def _has(self, user_id: int, items: list[str], points: int) -> bool:
        have = self.counts(user_id)
        need: dict[str, int] = {}
        for it in items:
            need[it] = need.get(it, 0) + 1
        return all(have.get(it, 0) >= n for it, n in need.items()) and self.points(user_id) >= points

    def offer_trade(self, sender: int, recipient_name: str, give, give_points, want, want_points) -> int:
        """Offer a trade: these of mine (and points) for those of theirs (and points)."""
        other = self.user_row(recipient_name)
        if not other:
            raise LookupError("No player with that name.")
        if other["id"] == sender:
            raise ValueError("That's you!")
        give, want = self._item_list(give), self._item_list(want)
        give_points, want_points = self._points(give_points), self._points(want_points)
        if not (give or give_points) or not (want or want_points):
            raise ValueError("Put something on both sides of the trade.")
        if not self._has(sender, give, give_points):
            raise ValueError("You don't have everything you're offering.")
        if not self._has(other["id"], want, want_points):
            raise ValueError(f"{other['name']} doesn't have everything you're asking for.")
        if self.db.execute("SELECT COUNT(*) FROM trades WHERE sender = ? AND status = 'open'",
                           (sender,)).fetchone()[0] >= cos.TRADE_MAX_OPEN:
            raise ValueError(f"You can have {cos.TRADE_MAX_OPEN} trade offers out at once.")
        cur = self.db.execute("INSERT INTO trades (sender, recipient, give, give_points, want, want_points, created) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)", (sender, other["id"], json.dumps(give), give_points,
                                                               json.dumps(want), want_points, now_iso()))
        self.db.commit()
        return cur.lastrowid

    def trade(self, trade_id) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM trades WHERE id = ?", (trade_id,)).fetchone()

    def answer_trade(self, user_id: int, trade_id, action: str) -> sqlite3.Row:
        """Accept or decline a trade offered to you, or cancel one you offered."""
        t = self.trade(trade_id)
        if not t or t["status"] != "open":
            raise LookupError("That trade isn't open any more.")
        if action == "cancel":
            if t["sender"] != user_id:
                raise PermissionError("Only the player who offered it can cancel it.")
        elif t["recipient"] != user_id:
            raise PermissionError("That trade wasn't offered to you.")
        if action == "accept":
            give, want = json.loads(t["give"]), json.loads(t["want"])
            if not self._has(t["sender"], give, t["give_points"]):
                raise ValueError("They don't have everything they offered any more.")
            if not self._has(t["recipient"], want, t["want_points"]):
                raise ValueError("You don't have everything they asked for any more.")
            stamp = now_iso()
            with self.db:  # all or nothing
                for it in give:
                    self.take(t["sender"], it)
                    self.grant(t["recipient"], it, commit=False)
                for it in want:
                    self.take(t["recipient"], it)
                    self.grant(t["sender"], it, commit=False)
                for frm, to, n in ((t["sender"], t["recipient"], t["give_points"]),
                                   (t["recipient"], t["sender"], t["want_points"])):
                    if n:
                        self.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (n, frm))
                        self.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (n, to))
                        self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?), "
                                        "(?, ?, ?, ?)", (frm, -n, f"trade: #{t['id']}", stamp, to, n, f"trade: #{t['id']}", stamp))
                self.db.execute("UPDATE trades SET status = 'accepted', done = ? WHERE id = ?", (stamp, t["id"]))
        else:
            self.db.execute("UPDATE trades SET status = ?, done = ? WHERE id = ?",
                            ("declined" if action == "decline" else "cancelled", now_iso(), t["id"]))
            self.db.commit()
        return self.trade(t["id"])

    def trade_view(self, t: sqlite3.Row) -> dict:
        names = {r["id"]: r["name"] for r in self.db.execute("SELECT id, name FROM users WHERE id IN (?, ?)",
                                                              (t["sender"], t["recipient"]))}
        return {"id": t["id"], "from": names.get(t["sender"]), "to": names.get(t["recipient"]),
                "give": json.loads(t["give"]), "give_points": t["give_points"],
                "want": json.loads(t["want"]), "want_points": t["want_points"],
                "status": t["status"], "created": t["created"], "done": t["done"]}

    def trades_for(self, user_id: int) -> dict:
        rows = self.db.execute("SELECT * FROM trades WHERE (sender = ? OR recipient = ?) AND status = 'open' "
                               "ORDER BY id DESC", (user_id, user_id)).fetchall()
        done = self.db.execute("SELECT * FROM trades WHERE (sender = ? OR recipient = ?) AND status != 'open' "
                               "ORDER BY id DESC LIMIT 10", (user_id, user_id)).fetchall()
        return {"incoming": [self.trade_view(t) for t in rows if t["recipient"] == user_id],
                "outgoing": [self.trade_view(t) for t in rows if t["sender"] == user_id],
                "history": [self.trade_view(t) for t in done]}

    def best_run(self, category: str) -> sqlite3.Row | None:
        """The world record run of a category (its whole run file), with who set it."""
        return self.db.execute("SELECT runs.run, runs.time_ms, runs.created, users.name FROM runs JOIN users "
                               "ON users.id = runs.user_id WHERE runs.category = ? ORDER BY runs.time_ms, "
                               "runs.created LIMIT 1", (category,)).fetchone()

    # -- daily challenges

    @staticmethod
    def today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def daily_row(self, user_id: int, day: str) -> sqlite3.Row:
        self.db.execute("INSERT OR IGNORE INTO daily (user_id, day) VALUES (?, ?)", (user_id, day))
        return self.db.execute("SELECT * FROM daily WHERE user_id = ? AND day = ?", (user_id, day)).fetchone()

    def progress(self, user_id: int, kind: str, amount: int = 1, day: str | None = None) -> None:
        """Count something towards today's challenges (fruit eaten, matches won, ...)."""
        day = day or self.today()
        if amount <= 0 or not any(c["kind"] == kind for c in cos.daily_challenges(day)):
            return
        row = self.daily_row(user_id, day)
        progress = json.loads(row["progress"])
        progress[kind] = progress.get(kind, 0) + amount
        self.db.execute("UPDATE daily SET progress = ? WHERE user_id = ? AND day = ?",
                        (json.dumps(progress), user_id, day))
        self.db.commit()

    def daily_info(self, user_id: int, day: str | None = None) -> dict:
        day = day or self.today()
        row = self.daily_row(user_id, day)
        self.db.commit()
        progress, claimed = json.loads(row["progress"]), set(json.loads(row["claimed"]))
        challenges = [{**c, "progress": min(c["goal"], progress.get(c["kind"], 0)),
                       "done": progress.get(c["kind"], 0) >= c["goal"], "claimed": c["id"] in claimed}
                      for c in cos.daily_challenges(day)]
        tomorrow = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
        left = max(0, int((tomorrow - datetime.now(timezone.utc)).total_seconds()))
        return {"day": day, "challenges": challenges, "bonus": cos.DAILY_BONUS,
                "bonus_ready": all(c["done"] for c in challenges), "bonus_claimed": "bonus" in claimed,
                "left": f"{left // 3600}h {left % 3600 // 60}m"}

    def claim_daily(self, user_id: int, which, day: str | None = None) -> int:
        """Claim a finished challenge's reward (0, 1, 2) or the bonus for all three ("bonus")."""
        day = day or self.today()
        if which != "bonus" and (isinstance(which, bool) or not isinstance(which, int)):
            raise ValueError("Unknown challenge.")
        info = self.daily_info(user_id, day)
        if which == "bonus":
            if not info["bonus_ready"]:
                raise ValueError("Finish all three challenges first.")
            amount, reason = cos.DAILY_BONUS, "daily challenges: all three"
        else:
            ch = next((c for c in info["challenges"] if c["id"] == which), None)
            if not ch:
                raise ValueError("Unknown challenge.")
            if not ch["done"]:
                raise ValueError("Finish the challenge first.")
            amount, reason = ch["reward"], f"daily challenge: {ch['text']}"
        row = self.daily_row(user_id, day)
        claimed = json.loads(row["claimed"])
        if which in claimed:
            raise ValueError("You've already claimed that.")
        claimed.append(which)
        self.db.execute("UPDATE daily SET claimed = ? WHERE user_id = ? AND day = ?", (json.dumps(claimed), user_id, day))
        return self.add_points(user_id, amount, reason)

    # -- the community leaderboard

    def rankings(self) -> list[dict]:
        """Every player with a score above 0, ranked by their score out of 100 (see cosmetics.player_score)."""
        builtin = list(CATEGORY_BY_ID)
        marks = ",".join("?" * len(builtin))
        wrs: dict[str, int] = {}
        for cat, rec in self.records().items():
            if cat in CATEGORY_BY_ID:
                wrs[rec["player"].lower()] = wrs.get(rec["player"].lower(), 0) + 1
        prs = dict(self.db.execute(f"SELECT user_id, COUNT(DISTINCT category) FROM runs WHERE category IN ({marks}) "
                                   "GROUP BY user_id", builtin).fetchall())
        # (selling on the market only moves points between players, so it isn't earning)
        earned = dict(self.db.execute("SELECT user_id, SUM(amount) FROM ledger WHERE amount > 0 "
                                      "AND reason NOT LIKE 'duplicate%' AND reason NOT LIKE 'market:%' AND reason NOT LIKE 'trade:%' "
                                      "AND reason NOT LIKE 'salary%' AND reason NOT LIKE 'bank:%' AND reason NOT LIKE 'casino:%' "
                                      "GROUP BY user_id").fetchall())
        # (skins don't count towards the score; the count is still sent for games from before 2.6)
        skins = dict(self.db.execute("SELECT user_id, COUNT(*) FROM inventory WHERE item LIKE 'skin:%' "
                                     "GROUP BY user_id").fetchall())
        out = []
        for row in self.db.execute("SELECT id, name, avatar, rp FROM users").fetchall():
            stats = {"wrs": wrs.get(row["name"].lower(), 0), "prs": prs.get(row["id"], 0),
                     "earned": earned.get(row["id"], 0) or 0}
            result = cos.player_score(stats["wrs"], stats["prs"], len(builtin), stats["earned"])
            if result["score"] <= 0:
                continue
            out.append({"name": row["name"], "avatar": row["avatar"] or cos.DEFAULT_AVATAR,
                        "rank": cos.rank_for(row["rp"])[1], **stats, "skins": skins.get(row["id"], 0), **result})
        out.sort(key=lambda p: (-p["score"], p["name"].lower()))
        for place, p in enumerate(out, 1):
            p["place"] = place
        return out

    # -- community categories

    def share_category(self, definition: dict, user_id: int) -> tuple[str, bool]:
        """Add a custom category to the community list (the first to share it is its creator).

        Returns (its id, whether it's new: the same rules shared before are the same category)."""
        cat = category_from_def(definition)
        if any(m not in BUILTIN_MODE_IDS for m in cat.modes):
            raise ValueError("Categories using mods can't be shared.")
        if self.db.execute("SELECT 1 FROM categories WHERE id = ?", (cat.id,)).fetchone():
            return cat.id, False
        if self.db.execute("SELECT COUNT(*) FROM categories WHERE creator = ?", (user_id,)).fetchone()[0] \
                >= MAX_CATEGORIES_EACH:
            raise ValueError(f"You've made {MAX_CATEGORIES_EACH} community categories, the most anyone can.")
        clean = category_def(cat)  # (the rules as the category has them)
        clean["name"] = clean_text(clean["name"], MAX_CATEGORY_NAME) or "Custom"
        self.db.execute("INSERT INTO categories VALUES (?, ?, ?, ?, ?)",
                        (cat.id, json.dumps(clean), clean["name"], user_id, now_iso()))
        self.db.commit()
        return cat.id, True

    def rename_category(self, category_id: str, user_id: int, name) -> str:
        """Rename a community category; only the player who made it can."""
        row = self.db.execute("SELECT creator, def FROM categories WHERE id = ?", (category_id,)).fetchone()
        if not row:
            raise LookupError("No such category.")
        if row["creator"] != user_id:
            raise PermissionError("Only the player who made this category can rename it.")
        clean = clean_text(name, MAX_CATEGORY_NAME)
        if not clean:
            raise ValueError("Type a name.")
        definition = {**json.loads(row["def"]), "name": clean}  # (the name isn't part of the id: records stay)
        self.db.execute("UPDATE categories SET name = ?, def = ? WHERE id = ?",
                        (clean, json.dumps(definition), category_id))
        self.db.commit()
        return clean

    def community(self, query: str = "", limit: int = 100, sort: str = "top", me: int | None = None) -> list[dict]:
        """Community categories, searched by name, creator or mode, sorted by upvotes
        ("top"), players ("popular") or newest first ("new")."""
        rows = self.db.execute("""
            SELECT categories.*, users.name AS creator_name,
                   (SELECT COUNT(DISTINCT user_id) FROM runs WHERE runs.category = categories.id) AS players,
                   (SELECT COUNT(*) FROM category_votes v WHERE v.category = categories.id) AS votes,
                   EXISTS (SELECT 1 FROM category_votes v WHERE v.category = categories.id AND v.user_id = ?) AS voted
            FROM categories JOIN users ON users.id = categories.creator""", (me or -1,)).fetchall()
        words = query.lower().split()
        out = []
        for r in rows:
            definition = json.loads(r["def"])
            modes = " ".join(str(m) for m in definition.get("modes", []))
            text = f"{r['name']} {r['creator_name']} {modes}".lower()
            if not all(w in text for w in words):
                continue
            out.append({"id": r["id"], "name": r["name"], "def": definition, "creator": r["creator_name"],
                        "created": r["created"][:10], "players": r["players"], "votes": r["votes"],
                        "voted": bool(r["voted"]), "mine": r["creator"] == me, "_created": r["created"]})
        keys = {"popular": lambda c: (-c["players"], -c["votes"], c["name"].lower()),
                "new": lambda c: (c["_created"],)}
        if sort == "new":
            out.sort(key=keys["new"], reverse=True)
        else:
            out.sort(key=keys.get(sort, lambda c: (-c["votes"], -c["players"], c["name"].lower())))
        out = out[:limit]
        for c in out:
            del c["_created"]
            best = self.leaderboard(c["id"], 1)
            c["wr"] = best[0] if best else None
        return out

    def vote_category(self, category_id: str, user_id: int, up: bool) -> dict:
        """Upvote a community category (or take the upvote back): one vote per player."""
        row = self.db.execute("SELECT creator FROM categories WHERE id = ?", (category_id,)).fetchone()
        if not row:
            raise LookupError("No community category with that id.")
        if row["creator"] == user_id:
            raise ValueError("You can't upvote your own category.")
        if up:
            self.db.execute("INSERT OR IGNORE INTO category_votes VALUES (?, ?, ?)", (category_id, user_id, now_iso()))
        else:
            self.db.execute("DELETE FROM category_votes WHERE category = ? AND user_id = ?", (category_id, user_id))
        self.db.commit()
        votes = self.db.execute("SELECT COUNT(*) FROM category_votes WHERE category = ?", (category_id,)).fetchone()[0]
        return {"id": category_id, "votes": votes, "voted": up}

    # -- banking, credit score, and loans

    @staticmethod
    def _iso(dt: datetime) -> str:
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _bank_row(self, user_id: int, now: datetime) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM bank_accounts WHERE user_id = ?", (user_id,)).fetchone()
        if not row:
            self.db.execute("INSERT OR IGNORE INTO bank_accounts (user_id, last_interest) VALUES (?, ?)",
                            (user_id, self._iso(now)))
            self.db.commit()
            row = self.db.execute("SELECT * FROM bank_accounts WHERE user_id = ?", (user_id,)).fetchone()
        return row

    def _log_bank_tx(self, user_id: int, kind: str, amount: int, detail: str, now_str: str) -> None:
        self.db.execute("INSERT INTO bank_tx (user_id, kind, amount, detail, created) VALUES (?, ?, ?, ?, ?)",
                        (user_id, kind, int(amount), detail, now_str))

    def _settle_bank_interest(self, user_id: int, now: datetime) -> int:
        """Accrue continuous compound interest on Savings and High-Yield vaults up to ``now``."""
        row = self._bank_row(user_id, now)
        last = _parse_iso(row["last_interest"])
        elapsed = (now - last).total_seconds()
        if elapsed <= 0:
            return 0
        now_str = self._iso(now)
        sav, hy = row["savings"], row["high_yield"]
        if sav <= 0 and hy <= 0:
            self.db.execute("UPDATE bank_accounts SET last_interest = ? WHERE user_id = ?", (now_str, user_id))
            self.db.commit()
            return 0
        days = elapsed / 86400.0
        sav_raw = min(sav, bank.MAX_INTEREST_PRINCIPAL) * (math.pow(1.0 + bank.SAVINGS_DAILY_RATE, days) - 1.0)
        hy_raw = min(hy, bank.MAX_INTEREST_PRINCIPAL) * (math.pow(1.0 + bank.HIGH_YIELD_DAILY_RATE, days) - 1.0)
        sav_total = row["savings_frac"] + sav_raw
        hy_total = row["hy_frac"] + hy_raw
        sav_gain = int(math.floor(sav_total))
        hy_gain = int(math.floor(hy_total))
        sav_rem = sav_total - sav_gain
        hy_rem = hy_total - hy_gain
        gained = sav_gain + hy_gain
        self.db.execute(
            "UPDATE bank_accounts SET savings = savings + ?, high_yield = high_yield + ?, "
            "savings_frac = ?, hy_frac = ?, last_interest = ?, total_interest_earned = total_interest_earned + ? "
            "WHERE user_id = ?",
            (sav_gain, hy_gain, sav_rem, hy_rem, now_str, gained, user_id),
        )
        if sav_gain > 0:
            self._log_bank_tx(user_id, "interest", sav_gain, "Savings vault interest accrued", now_str)
        if hy_gain > 0:
            self._log_bank_tx(user_id, "interest", hy_gain, "High-Yield vault interest accrued", now_str)
        self.db.commit()
        return gained

    def _settle_user_loans(self, user_id: int, now: datetime) -> None:
        """Accrue loan interest, mark overdue/defaulted loans, charge late fees, and record credit strikes."""
        rows = self.db.execute(
            "SELECT * FROM bank_loans WHERE user_id = ? AND status IN ('active', 'overdue', 'defaulted') ORDER BY id",
            (user_id,),
        ).fetchall()
        if not rows:
            return
        self._bank_row(user_id, now)
        now_str = self._iso(now)
        changed = False
        for loan in rows:
            last = _parse_iso(loan["last_accrued"])
            elapsed = max(0.0, (now - last).total_seconds())
            accrued_int = loan["accrued_interest"]
            int_frac = loan["interest_frac"]
            if elapsed > 0 and loan["remaining_principal"] > 0:
                days = elapsed / 86400.0
                raw_int = loan["remaining_principal"] * loan["daily_rate"] * days + int_frac
                add_int = int(math.floor(raw_int))
                int_frac = raw_int - add_int
                accrued_int += add_int
                changed = True

            status = loan["status"]
            late_fees = loan["late_fees"]
            overdue_days_charged = loan["overdue_days_charged"]
            overdue_penalized = loan["overdue_penalized"]
            default_penalized = loan["default_penalized"]
            due_at = _parse_iso(loan["due_at"])

            if now > due_at:
                overdue_days = (now - due_at).total_seconds() / 86400.0
                if not overdue_penalized:
                    status = "overdue"
                    overdue_penalized = 1
                    self.db.execute("UPDATE bank_accounts SET history_points = history_points + ? WHERE user_id = ?",
                                    (bank.CREDIT_DELTA_OVERDUE, user_id))
                    self._log_bank_tx(user_id, "fee", 0, f"Loan #{loan['id']} is overdue (credit score penalty)", now_str)
                    changed = True
                target_fee_days = min(bank.MAX_LATE_FEE_DAYS, int(math.floor(overdue_days)) + 1)
                if target_fee_days > overdue_days_charged:
                    for _ in range(target_fee_days - overdue_days_charged):
                        base_owed = loan["remaining_principal"] + accrued_int + late_fees
                        fee = max(10, int(round(base_owed * bank.LATE_FEE_RATE)))
                        late_fees += fee
                        self._log_bank_tx(user_id, "fee", -fee, f"Loan #{loan['id']} late fee", now_str)
                    overdue_days_charged = target_fee_days
                    changed = True
                if overdue_days >= bank.DEFAULT_AFTER_DAYS and not default_penalized:
                    status = "defaulted"
                    default_penalized = 1
                    self.db.execute(
                        "UPDATE bank_accounts SET history_points = history_points + ?, defaults = defaults + 1 "
                        "WHERE user_id = ?",
                        (bank.CREDIT_DELTA_DEFAULT, user_id),
                    )
                    self._log_bank_tx(user_id, "fee", 0, f"Loan #{loan['id']} entered default (major credit penalty)", now_str)
                    changed = True

            if changed or elapsed > 0:
                self.db.execute(
                    "UPDATE bank_loans SET accrued_interest = ?, interest_frac = ?, late_fees = ?, status = ?, "
                    "last_accrued = ?, overdue_days_charged = ?, overdue_penalized = ?, default_penalized = ? "
                    "WHERE id = ?",
                    (accrued_int, int_frac, late_fees, status, now_str, overdue_days_charged,
                     overdue_penalized, default_penalized, loan["id"]),
                )
        if changed:
            self.db.commit()

    def settle_all_loans(self, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        uids = [r[0] for r in self.db.execute(
            "SELECT DISTINCT user_id FROM bank_loans WHERE status IN ('active', 'overdue', 'defaulted')"
        ).fetchall()]
        for uid in uids:
            self._settle_user_loans(uid, now)

    def _apply_loan_payment(self, loan: sqlite3.Row, pay: int, now_str: str) -> tuple[int, bool]:
        """Apply ``pay`` points toward a loan (late fees -> interest -> principal). Returns (applied, closed)."""
        owed = loan["remaining_principal"] + loan["accrued_interest"] + loan["late_fees"]
        applied = min(pay, owed)
        rem = applied
        late_fees = loan["late_fees"]
        accrued_int = loan["accrued_interest"]
        principal = loan["remaining_principal"]
        take_late = min(late_fees, rem)
        late_fees -= take_late
        rem -= take_late
        take_int = min(accrued_int, rem)
        accrued_int -= take_int
        rem -= take_int
        take_prin = min(principal, rem)
        principal -= take_prin
        closed = (late_fees + accrued_int + principal) == 0
        self.db.execute(
            "UPDATE bank_loans SET remaining_principal = ?, accrued_interest = ?, late_fees = ?, "
            "total_paid = total_paid + ?, repaid_at = CASE WHEN ? THEN ? ELSE repaid_at END WHERE id = ?",
            (principal, accrued_int, late_fees, applied, 1 if closed else 0, now_str, loan["id"]),
        )
        return applied, closed

    def _garnish_overdue(self, user_id: int, earned_amount: int, now: datetime | None = None) -> int:
        """Automatically garnish 30% of positive gameplay earnings toward overdue/defaulted loans."""
        if not self.db.execute(
            "SELECT 1 FROM bank_loans WHERE user_id = ? AND status IN ('active', 'overdue', 'defaulted') LIMIT 1",
            (user_id,),
        ).fetchone():
            return 0
        now = now or datetime.now(timezone.utc)
        self._settle_user_loans(user_id, now)
        loan = self.db.execute(
            "SELECT * FROM bank_loans WHERE user_id = ? AND status IN ('overdue', 'defaulted') ORDER BY id LIMIT 1",
            (user_id,),
        ).fetchone()
        if not loan:
            return 0
        owed = loan["remaining_principal"] + loan["accrued_interest"] + loan["late_fees"]
        if owed <= 0:
            return 0
        want = max(1, int(earned_amount * bank.GARNISH_RATE))
        wallet = self.points(user_id)
        take = min(owed, want, wallet)
        if take <= 0:
            return 0
        now_str = self._iso(now)
        with self.db:
            applied, closed = self._apply_loan_payment(loan, take, now_str)
            self.db.execute("UPDATE users SET points = MAX(0, points - ?) WHERE id = ?", (applied, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, -applied, f"bank: loan #{loan['id']} garnishment", now_str))
            self._log_bank_tx(user_id, "garnish", -applied, f"Automatic 30% garnishment for overdue Loan #{loan['id']}", now_str)
            if closed:
                self.db.execute("UPDATE bank_loans SET status = 'repaid_late' WHERE id = ?", (loan["id"],))
                self.db.execute(
                    "UPDATE bank_accounts SET late_loans = late_loans + 1, "
                    "history_points = history_points + ? WHERE user_id = ?",
                    (bank.CREDIT_DELTA_LATE_REPAID, user_id),
                )
        return applied

    def _lifetime_earned(self, user_id: int) -> int:
        row = self.db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ? AND amount > 0 "
            "AND reason NOT LIKE 'duplicate%' AND reason NOT LIKE 'market:%' AND reason NOT LIKE 'trade:%' "
            "AND reason NOT LIKE 'salary%' AND reason NOT LIKE 'bank:%' AND reason NOT LIKE 'casino:%'",
            (user_id,),
        ).fetchone()
        return int(row[0] or 0)

    def _credit_report(self, user_id: int, now: datetime) -> dict:
        acct = self._bank_row(user_id, now)
        user = self.user_by_id(user_id)
        created = _parse_iso(user["created"]) if user else now
        age_days = max(0.0, (now - created).total_seconds() / 86400.0)
        loans = self.db.execute(
            "SELECT * FROM bank_loans WHERE user_id = ? AND status IN ('active', 'overdue', 'defaulted')",
            (user_id,),
        ).fetchall()
        active_debt = sum(r["remaining_principal"] + r["accrued_interest"] + r["late_fees"] for r in loans)
        overdue_debt = sum(
            r["remaining_principal"] + r["accrued_interest"] + r["late_fees"]
            for r in loans if r["status"] in ("overdue", "defaulted")
        )
        return bank.compute_credit_score(
            history_points=acct["history_points"],
            on_time_loans=acct["on_time_loans"],
            late_loans=acct["late_loans"],
            defaults=acct["defaults"],
            active_debt=active_debt,
            overdue_debt=overdue_debt,
            bank_balance=acct["savings"] + acct["high_yield"],
            lifetime_earned=self._lifetime_earned(user_id),
            account_age_days=age_days,
        )

    def _loan_dict(self, r: sqlite3.Row, now: datetime) -> dict:
        owed = r["remaining_principal"] + r["accrued_interest"] + r["late_fees"]
        due = _parse_iso(r["due_at"])
        seconds_left = int((due - now).total_seconds())
        return {
            "id": r["id"],
            "principal": r["principal"],
            "remaining_principal": r["remaining_principal"],
            "accrued_interest": r["accrued_interest"],
            "late_fees": r["late_fees"],
            "total_owed": owed,
            "total_paid": r["total_paid"],
            "daily_rate": r["daily_rate"],
            "term_days": r["term_days"],
            "status": r["status"],
            "created": r["created"],
            "due_at": r["due_at"],
            "repaid_at": r["repaid_at"],
            "seconds_left": seconds_left,
            "overdue": r["status"] in ("overdue", "defaulted"),
        }

    def bank_events(self, limit: int = 20) -> list[dict]:
        rows = self.db.execute("SELECT * FROM bank_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{
            "id": r["id"], "kind": r["kind"], "title": r["title"], "description": r["description"],
            "savings_rate": r["savings_rate"], "high_yield_rate": r["high_yield_rate"],
            "affected": r["affected"], "total_impact": r["total_impact"], "created": r["created"],
        } for r in rows]

    def _active_insurance(self, acct: sqlite3.Row, now: datetime) -> tuple[bank.InsurancePlan | None, int]:
        tier = acct["insurance_tier"] if "insurance_tier" in acct.keys() else ""
        until_s = acct["insurance_until"] if "insurance_until" in acct.keys() else ""
        plan = bank.insurance_plan(tier)
        if not plan or not until_s:
            return None, 0
        secs = int((_parse_iso(until_s) - now).total_seconds())
        if secs <= 0:
            return None, 0
        return plan, secs

    def bank_info(self, user_id: int, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        self._settle_bank_interest(user_id, now)
        self._settle_user_loans(user_id, now)
        acct = self._bank_row(user_id, now)
        credit = self._credit_report(user_id, now)
        loans_rows = self.db.execute("SELECT * FROM bank_loans WHERE user_id = ? ORDER BY id DESC LIMIT 25",
                                     (user_id,)).fetchall()
        active_loans = [self._loan_dict(r, now) for r in loans_rows if r["status"] in ("active", "overdue", "defaulted")]
        past_loans = [self._loan_dict(r, now) for r in loans_rows if r["status"] not in ("active", "overdue", "defaulted")]
        tx_rows = self.db.execute("SELECT * FROM bank_tx WHERE user_id = ? ORDER BY id DESC LIMIT 30",
                                  (user_id,)).fetchall()
        txs = [{"id": r["id"], "kind": r["kind"], "amount": r["amount"], "detail": r["detail"],
                "created": r["created"]} for r in tx_rows]
        lock_seconds = 0
        if acct["hy_lock_until"]:
            lock_seconds = max(0, int((_parse_iso(acct["hy_lock_until"]) - now).total_seconds()))
        plan, ins_secs = self._active_insurance(acct, now)
        eff_cap = max(bank.INSURED_CAP, plan.savings_cap) if plan else bank.INSURED_CAP
        hy_cov = plan.hy_coverage if plan else 0.0
        risk = bank.savings_risk_split(acct["savings"], acct["high_yield"], insured_cap=eff_cap, hy_coverage=hy_cov)
        return {
            "wallet": self.points(user_id),
            "savings": acct["savings"],
            "high_yield": acct["high_yield"],
            "hy_lock_until": acct["hy_lock_until"],
            "hy_lock_seconds": lock_seconds,
            "total_interest_earned": acct["total_interest_earned"],
            "total_risk_lost": acct["total_risk_lost"],
            "risk": risk,
            "insurance": {
                "active": plan is not None,
                "tier": plan.id if plan else "",
                "name": plan.name if plan else "Free SnakeDIC Base",
                "color": plan.color if plan else "#22c55e",
                "savings_cap": eff_cap,
                "hy_coverage_pct": round(hy_cov * 100.0, 1),
                "seconds_left": ins_secs,
                "until": acct["insurance_until"] if plan else "",
                "plans": [
                    {
                        "id": p.id, "name": p.name, "color": p.color, "price": p.price,
                        "duration_days": p.duration_days, "savings_cap": p.savings_cap,
                        "hy_coverage_pct": round(p.hy_coverage * 100.0, 1),
                        "description": p.description,
                    }
                    for p in bank.INSURANCE_PLANS
                ],
            },
            "rates": {
                "savings_daily": bank.SAVINGS_DAILY_RATE,
                "high_yield_daily": bank.HIGH_YIELD_DAILY_RATE,
                "high_yield_lock_hours": bank.HIGH_YIELD_LOCK_HOURS,
                "high_yield_early_fee": bank.HIGH_YIELD_EARLY_FEE,
                "insured_cap": eff_cap,
                "base_insured_cap": bank.INSURED_CAP,
                "max_interest_principal": bank.MAX_INTEREST_PRINCIPAL,
                "origination_fee": bank.LOAN_ORIGINATION_FEE,
                "late_fee_rate": bank.LATE_FEE_RATE,
                "garnish_rate": bank.GARNISH_RATE,
                "min_deposit": bank.MIN_DEPOSIT,
                "min_loan": bank.MIN_LOAN,
                "stock_brokerage_fee": bank.STOCK_BROKERAGE_FEE,
            },
            "credit": credit,
            "active_loans": active_loans,
            "past_loans": past_loans,
            "garnishing": any(ln["overdue"] for ln in active_loans),
            "transactions": txs,
            "events": self.bank_events(10),
        }

    def bank_buy_insurance(self, user_id: int, tier: str, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        plan = bank.insurance_plan(tier)
        if not plan:
            raise ValueError("Choose a valid insurance plan: silver, gold, or platinum.")
        self._settle_bank_interest(user_id, now)
        acct = self._bank_row(user_id, now)
        if self.points(user_id) < plan.price:
            raise ValueError(f"You need {plan.price:,} snake points in your wallet for {plan.name}.")
        cur_plan, cur_secs = self._active_insurance(acct, now)
        # Extending the same plan stacks time (capped at 30 days); switching starts a fresh 7-day policy
        if cur_plan and cur_plan.id == plan.id and cur_secs > 0:
            base_dt = _parse_iso(acct["insurance_until"])
            new_until = min(now + timedelta(days=30), base_dt + timedelta(days=plan.duration_days))
        else:
            new_until = now + timedelta(days=plan.duration_days)
        now_str = self._iso(now)
        until_str = self._iso(new_until)
        with self.db:
            self.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (plan.price, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, -plan.price, f"bank: insurance {plan.id}", now_str))
            self.db.execute(
                "UPDATE bank_accounts SET insurance_tier = ?, insurance_until = ? WHERE user_id = ?",
                (plan.id, until_str, user_id),
            )
            self._log_bank_tx(
                user_id, "insurance", -plan.price,
                f"Purchased {plan.name} ({plan.savings_cap:,} Savings cap, {int(plan.hy_coverage*100)}% HY cover)",
                now_str,
            )
        return {**self.bank_info(user_id, now), "purchased": plan.id, "plan_name": plan.name, "price": plan.price}

    def bank_deposit(self, user_id: int, amount, account: str = "savings", now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        if account not in ("savings", "high_yield"):
            raise ValueError("Choose 'savings' or 'high_yield'.")
        try:
            amt = int(amount)
        except (TypeError, ValueError):
            raise ValueError("Enter a whole number of snake points.") from None
        if amt < bank.MIN_DEPOSIT or amt > bank.MAX_DEPOSIT:
            raise ValueError(f"Deposits must be between {bank.MIN_DEPOSIT:,} and {bank.MAX_DEPOSIT:,} snake points.")
        self._settle_bank_interest(user_id, now)
        if self.points(user_id) < amt:
            raise ValueError("Not enough snake points in your wallet.")
        now_str = self._iso(now)
        with self.db:
            self.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (amt, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, -amt, f"bank: deposit {account}", now_str))
            if account == "savings":
                self.db.execute("UPDATE bank_accounts SET savings = savings + ? WHERE user_id = ?", (amt, user_id))
                self._log_bank_tx(user_id, "deposit", amt, "Deposited to Standard Savings", now_str)
            else:
                lock_until = self._iso(now + timedelta(hours=bank.HIGH_YIELD_LOCK_HOURS))
                self.db.execute("UPDATE bank_accounts SET high_yield = high_yield + ?, hy_lock_until = ? WHERE user_id = ?",
                                (amt, lock_until, user_id))
                self._log_bank_tx(user_id, "deposit", amt, f"Deposited to High-Yield Vault (48h lock)", now_str)
        return {**self.bank_info(user_id, now), "deposited": amt, "account": account}

    def bank_withdraw(self, user_id: int, amount, account: str = "savings", now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        if account not in ("savings", "high_yield"):
            raise ValueError("Choose 'savings' or 'high_yield'.")
        try:
            amt = int(amount)
        except (TypeError, ValueError):
            raise ValueError("Enter a whole number of snake points.") from None
        if amt < bank.MIN_WITHDRAW:
            raise ValueError("Withdrawal amount must be at least 1.")
        self._settle_bank_interest(user_id, now)
        acct = self._bank_row(user_id, now)
        bal = acct["savings"] if account == "savings" else acct["high_yield"]
        if amt > bal:
            raise ValueError("Not enough snake points in that vault.")
        fee = 0
        if account == "high_yield" and acct["hy_lock_until"] and now < _parse_iso(acct["hy_lock_until"]):
            fee = max(1, int(round(amt * bank.HIGH_YIELD_EARLY_FEE)))
        net = max(0, amt - fee)
        now_str = self._iso(now)
        with self.db:
            if account == "savings":
                self.db.execute("UPDATE bank_accounts SET savings = savings - ? WHERE user_id = ?", (amt, user_id))
                self._log_bank_tx(user_id, "withdraw", -amt, "Withdrew from Standard Savings", now_str)
            else:
                self.db.execute("UPDATE bank_accounts SET high_yield = high_yield - ? WHERE user_id = ?", (amt, user_id))
                detail = f"Withdrew from High-Yield Vault (early fee: {fee:,})" if fee else "Withdrew from High-Yield Vault"
                self._log_bank_tx(user_id, "withdraw", -amt, detail, now_str)
            if net > 0:
                self.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (net, user_id))
                self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                                (user_id, net, f"bank: withdraw {account}", now_str))
        return {**self.bank_info(user_id, now), "withdrawn": amt, "fee": fee, "net": net, "account": account}

    def bank_apply_loan(self, user_id: int, amount, term_days, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        self._settle_bank_interest(user_id, now)
        self._settle_user_loans(user_id, now)
        try:
            amt = int(amount)
            term = int(term_days)
        except (TypeError, ValueError):
            raise ValueError("Enter a valid loan amount and term in days.") from None
        active = self.db.execute(
            "SELECT * FROM bank_loans WHERE user_id = ? AND status IN ('active', 'overdue', 'defaulted')",
            (user_id,),
        ).fetchall()
        if any(r["status"] in ("overdue", "defaulted") for r in active):
            raise ValueError("Repay your overdue loan before applying for a new one.")
        credit = self._credit_report(user_id, now)
        if len(active) >= credit["max_active_loans"]:
            raise ValueError(f"Your {credit['tier']} credit tier allows up to {credit['max_active_loans']} active loan(s).")
        if amt < bank.MIN_LOAN:
            raise ValueError(f"Minimum loan amount is {bank.MIN_LOAN:,} snake points.")
        if amt > credit["available_credit"]:
            raise ValueError(f"That exceeds your available credit limit ({credit['available_credit']:,} snake points).")
        if not 1 <= term <= credit["max_term_days"]:
            raise ValueError(f"Loan term must be between 1 and {credit['max_term_days']} days for your credit tier.")
        fee = bank.loan_origination_fee(amt)
        net = max(1, amt - fee)
        now_str = self._iso(now)
        due_str = self._iso(now + timedelta(days=term))
        with self.db:
            cur = self.db.execute(
                "INSERT INTO bank_loans (user_id, principal, remaining_principal, daily_rate, term_days, "
                "status, created, due_at, last_accrued) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)",
                (user_id, amt, amt, credit["daily_rate"], term, now_str, due_str, now_str),
            )
            loan_id = cur.lastrowid
            self.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (net, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, net, f"bank: loan #{loan_id} disbursement", now_str))
            self._log_bank_tx(
                user_id, "loan", net,
                f"Loan #{loan_id} approved: {amt:,} at {credit['daily_rate']*100:.1f}%/day ({fee:,} origination fee)",
                now_str,
            )
        return {**self.bank_info(user_id, now), "loan_id": loan_id, "principal": amt, "fee": fee, "disbursed": net}

    def bank_repay_loan(self, user_id: int, loan_id, amount=None, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        self._settle_user_loans(user_id, now)
        try:
            lid = int(loan_id)
        except (TypeError, ValueError):
            raise ValueError("Invalid loan id.") from None
        loan = self.db.execute(
            "SELECT * FROM bank_loans WHERE id = ? AND user_id = ? AND status IN ('active', 'overdue', 'defaulted')",
            (lid, user_id),
        ).fetchone()
        if not loan:
            raise ValueError("No active loan with that id.")
        owed = loan["remaining_principal"] + loan["accrued_interest"] + loan["late_fees"]
        if amount is None or str(amount).strip().lower() == "all":
            pay = owed
        else:
            try:
                pay = int(amount)
            except (TypeError, ValueError):
                raise ValueError("Enter a whole number to repay.") from None
            if pay < 1:
                raise ValueError("Repayment must be at least 1 snake point.")
            pay = min(pay, owed)
        if self.points(user_id) < pay:
            raise ValueError("Not enough snake points in your wallet.")
        now_str = self._iso(now)
        was_overdue = loan["status"] in ("overdue", "defaulted")
        with self.db:
            applied, closed = self._apply_loan_payment(loan, pay, now_str)
            self.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (applied, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, -applied, f"bank: repay loan #{lid}", now_str))
            self._log_bank_tx(user_id, "repay", -applied, f"Repaid {applied:,} toward Loan #{lid}", now_str)
            credit_delta = 0
            if closed:
                if was_overdue:
                    self.db.execute("UPDATE bank_loans SET status = 'repaid_late' WHERE id = ?", (lid,))
                    credit_delta = bank.CREDIT_DELTA_LATE_REPAID
                    self.db.execute(
                        "UPDATE bank_accounts SET late_loans = late_loans + 1, "
                        "history_points = history_points + ? WHERE user_id = ?",
                        (credit_delta, user_id),
                    )
                else:
                    self.db.execute("UPDATE bank_loans SET status = 'repaid' WHERE id = ?", (lid,))
                    elapsed = max(0.0, (now - _parse_iso(loan["created"])).total_seconds())
                    term_sec = loan["term_days"] * 86400.0
                    if elapsed >= 3600 and elapsed <= term_sec * 0.5:
                        credit_delta = bank.CREDIT_DELTA_EARLY
                    elif elapsed >= 3600:
                        credit_delta = bank.CREDIT_DELTA_ON_TIME
                    else:
                        credit_delta = 8
                    self.db.execute(
                        "UPDATE bank_accounts SET on_time_loans = on_time_loans + 1, "
                        "history_points = history_points + ? WHERE user_id = ?",
                        (credit_delta, user_id),
                    )
        return {**self.bank_info(user_id, now), "paid": applied, "remaining": max(0, owed - applied),
                "closed": closed, "credit_delta": credit_delta}

    def run_bank_risk_event(self, rng=random, now: datetime | None = None, force_kind: str | None = None) -> dict:
        """Trigger a global bank risk event affecting uninsured deposits and High-Yield vaults."""
        now = now or datetime.now(timezone.utc)
        now_str = self._iso(now)
        depositors = self.db.execute(
            "SELECT user_id FROM bank_accounts WHERE savings > 0 OR high_yield > 0"
        ).fetchall()
        for r in depositors:
            self._settle_bank_interest(r["user_id"], now)
        if force_kind:
            match = next((e for e in bank.RISK_EVENTS if e[0] == force_kind), None)
            if not match:
                raise ValueError(f"Unknown risk event kind: {force_kind!r}")
            kind, _w, title, desc, sav_rng, hy_rng = match
            ev = {
                "kind": kind, "title": title, "description": desc,
                "savings_rate": round(rng.uniform(*sav_rng), 4) if sav_rng != (0.0, 0.0) else 0.0,
                "high_yield_rate": round(rng.uniform(*hy_rng), 4) if hy_rng != (0.0, 0.0) else 0.0,
            }
        else:
            ev = bank.roll_risk_event(rng)

        impacts: list[tuple[int, int]] = []
        total_impact = 0
        rows = self.db.execute("SELECT * FROM bank_accounts WHERE savings > 0 OR high_yield > 0").fetchall()
        with self.db:
            for acct in rows:
                uid = acct["user_id"]
                sav, hy = acct["savings"], acct["high_yield"]
                sav_delta, hy_delta = 0, 0
                if ev["kind"] in ("heist", "dip"):
                    plan, _ = self._active_insurance(acct, now)
                    eff_cap = max(bank.INSURED_CAP, plan.savings_cap) if plan else bank.INSURED_CAP
                    hy_exposed = 1.0 - (plan.hy_coverage if plan else 0.0)
                    uninsured_sav = max(0, sav - eff_cap)
                    sav_delta = -int(round(uninsured_sav * abs(ev["savings_rate"])))
                    hy_delta = -int(round(hy * hy_exposed * abs(ev["high_yield_rate"])))
                elif ev["kind"] == "boom":
                    sav_delta = int(round(min(sav, bank.MAX_INTEREST_PRINCIPAL) * ev["savings_rate"]))
                    hy_delta = int(round(min(hy, bank.MAX_INTEREST_PRINCIPAL) * ev["high_yield_rate"]))
                net_delta = sav_delta + hy_delta
                if net_delta != 0:
                    new_sav = max(0, sav + sav_delta)
                    new_hy = max(0, hy + hy_delta)
                    if net_delta < 0:
                        self.db.execute(
                            "UPDATE bank_accounts SET savings = ?, high_yield = ?, "
                            "total_risk_lost = total_risk_lost + ? WHERE user_id = ?",
                            (new_sav, new_hy, abs(net_delta), uid),
                        )
                    else:
                        self.db.execute(
                            "UPDATE bank_accounts SET savings = ?, high_yield = ?, "
                            "total_interest_earned = total_interest_earned + ? WHERE user_id = ?",
                            (new_sav, new_hy, net_delta, uid),
                        )
                    self._log_bank_tx(uid, ev["kind"], net_delta, f"{ev['title']}", now_str)
                    impacts.append((uid, net_delta))
                    total_impact += net_delta
            cur = self.db.execute(
                "INSERT INTO bank_events (kind, title, description, savings_rate, high_yield_rate, "
                "affected, total_impact, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ev["kind"], ev["title"], ev["description"], ev["savings_rate"], ev["high_yield_rate"],
                 len(impacts), total_impact, now_str),
            )
        return {**ev, "id": cur.lastrowid, "affected": len(impacts), "total_impact": total_impact,
                "created": now_str, "impacts": impacts}

    def maybe_run_bank_event(self, now: datetime | None = None, rng=random) -> dict | None:
        now = now or datetime.now(timezone.utc)
        has_depositors = self.db.execute(
            "SELECT 1 FROM bank_accounts WHERE savings > 0 OR high_yield > 0 LIMIT 1"
        ).fetchone()
        if not has_depositors:
            return None
        last = self.db.execute("SELECT created FROM bank_events ORDER BY id DESC LIMIT 1").fetchone()
        if last and (now - _parse_iso(last["created"])).total_seconds() < bank.RISK_EVENT_INTERVAL_HOURS * 3600:
            return None
        return self.run_bank_risk_event(rng=rng, now=now)

    # -- Snake Stock Exchange (economy-backed stocks)

    def bank_economy_metrics(self, now: datetime | None = None) -> dict:
        """Live server-wide economic telemetry powering the Snake Stock Exchange."""
        now = now or datetime.now(timezone.utc)
        day_ago = self._iso(now - timedelta(hours=24))
        b = self.db.execute(
            "SELECT COALESCE(SUM(savings), 0) AS sav, COALESCE(SUM(high_yield), 0) AS hy, "
            "COUNT(*) AS cnt FROM bank_accounts WHERE savings > 0 OR high_yield > 0"
        ).fetchone()
        total_sav = int(b["sav"] or 0)
        total_hy = int(b["hy"] or 0)
        total_bank = total_sav + total_hy
        loan_vol = int(self.db.execute(
            "SELECT COALESCE(SUM(remaining_principal), 0) FROM bank_loans "
            "WHERE status IN ('active', 'overdue', 'defaulted')"
        ).fetchone()[0] or 0)
        active_listings = int(self.db.execute("SELECT COUNT(*) FROM listings").fetchone()[0] or 0)

        # Skin market sales & sale prices in the last 24h (ledger: 'market: bought ...' has negative price)
        m24 = self.db.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(ABS(amount)), 0) AS vol "
            "FROM ledger WHERE created >= ? AND reason LIKE 'market: bought%'",
            (day_ago,),
        ).fetchone()
        skin_sales_24h = int(m24["cnt"] or 0)
        skin_volume_24h = int(m24["vol"] or 0)
        avg_skin_price = int(round(skin_volume_24h / skin_sales_24h)) if skin_sales_24h > 0 else 0

        # General server gameplay income generated in the last 24h
        inc = self.db.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(DISTINCT user_id) AS earners "
            "FROM ledger WHERE created >= ? AND amount > 0 "
            "AND reason NOT LIKE 'market:%' AND reason NOT LIKE 'trade:%' "
            "AND reason NOT LIKE 'jackpot:%' AND reason NOT LIKE 'salary%' "
            "AND reason NOT LIKE 'bank:%' AND reason NOT LIKE 'casino:%'",
            (day_ago,),
        ).fetchone()
        income_24h = int(inc["total"] or 0)
        active_earners_24h = int(inc["earners"] or 0)

        # Market sentiment from latest vault event
        last_ev = self.db.execute("SELECT kind FROM bank_events ORDER BY id DESC LIMIT 1").fetchone()
        sentiment = 0.0
        if last_ev:
            sentiment = {"boom": 0.10, "heist": -0.08, "dip": -0.06}.get(last_ev["kind"], 0.0)

        return {
            "total_bank_points": total_bank,
            "total_savings": total_sav,
            "total_high_yield": total_hy,
            "depositors": int(b["cnt"] or 0),
            "active_loan_volume": loan_vol,
            "active_listings": active_listings,
            "skin_sales_24h": skin_sales_24h,
            "skin_volume_24h": skin_volume_24h,
            "avg_skin_price_24h": avg_skin_price,
            "income_24h": income_24h,
            "active_earners_24h": active_earners_24h,
            "sentiment": sentiment,
        }

    def tick_stock_market(self, now: datetime | None = None, force: bool = False, rng=random) -> dict[str, int]:
        """Advance stock candles when stale (every 5 minutes) or seed initial history."""
        now = now or datetime.now(timezone.utc)
        metrics = self.bank_economy_metrics(now)
        last_row = self.db.execute("SELECT created FROM bank_stock_history ORDER BY id DESC LIMIT 1").fetchone()
        if not last_row:
            # Seed 12 gentle historical ticks leading into current live fundamentals
            seed_rng = random.Random(42)
            prices = {s.symbol: s.base_price for s in bank.STOCKS}
            with self.db:
                for i in range(12):
                    ts = self._iso(now - timedelta(seconds=bank.STOCK_TICK_SECONDS * (11 - i)))
                    prices = bank.step_stock_prices(metrics, prices, rng=seed_rng)
                    for sym, px in prices.items():
                        self.db.execute(
                            "INSERT INTO bank_stock_history (symbol, price, created) VALUES (?, ?, ?)",
                            (sym, px, ts),
                        )
            return prices

        elapsed = (now - _parse_iso(last_row["created"])).total_seconds()
        prev_prices: dict[str, int] = {}
        for s in bank.STOCKS:
            r = self.db.execute(
                "SELECT price FROM bank_stock_history WHERE symbol = ? ORDER BY id DESC LIMIT 1",
                (s.symbol,),
            ).fetchone()
            prev_prices[s.symbol] = int(r["price"]) if r else s.base_price

        if not force and elapsed < bank.STOCK_TICK_SECONDS:
            return prev_prices

        prices = bank.step_stock_prices(metrics, prev_prices, rng=rng)
        now_str = self._iso(now)
        with self.db:
            for sym, px in prices.items():
                self.db.execute(
                    "INSERT INTO bank_stock_history (symbol, price, created) VALUES (?, ?, ?)",
                    (sym, px, now_str),
                )
            # Keep history compact per symbol
            self.db.execute(
                "DELETE FROM bank_stock_history WHERE id NOT IN "
                "(SELECT id FROM bank_stock_history ORDER BY id DESC LIMIT ?)",
                (bank.STOCK_HISTORY_LIMIT * len(bank.STOCKS) * 2,),
            )
        return prices

    def bank_stock_market(self, user_id: int | None = None, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        self.tick_stock_market(now)
        metrics = self.bank_economy_metrics(now)
        targets = bank.stock_fundamental_targets(metrics)
        holdings: dict[str, tuple[int, float]] = {}
        if user_id is not None:
            for r in self.db.execute(
                "SELECT symbol, shares, avg_cost FROM bank_holdings WHERE user_id = ? AND shares > 0",
                (user_id,),
            ).fetchall():
                holdings[r["symbol"]] = (int(r["shares"]), float(r["avg_cost"]))

        stocks_out = []
        port_val = 0
        port_cost = 0
        for s in bank.STOCKS:
            rows = self.db.execute(
                "SELECT price, created FROM bank_stock_history WHERE symbol = ? ORDER BY id DESC LIMIT ?",
                (s.symbol, bank.STOCK_HISTORY_LIMIT),
            ).fetchall()
            hist = [int(r["price"]) for r in reversed(rows)]
            price = hist[-1] if hist else s.base_price
            open_px = hist[0] if len(hist) >= 2 else price
            prev_px = hist[-2] if len(hist) >= 2 else price
            change = price - prev_px
            change_pct = round(((price - open_px) / open_px) * 100.0, 2) if open_px > 0 else 0.0
            shares, avg_cost = holdings.get(s.symbol, (0, 0.0))
            val = shares * price
            cost_basis = int(round(shares * avg_cost))
            pnl = val - cost_basis
            pnl_pct = round((pnl / cost_basis) * 100.0, 2) if cost_basis > 0 else 0.0
            port_val += val
            port_cost += cost_basis
            stocks_out.append({
                "symbol": s.symbol,
                "name": s.name,
                "sector": s.sector,
                "color": s.color,
                "price": price,
                "target_price": int(round(targets[s.symbol])),
                "prev_price": prev_px,
                "change": change,
                "change_pct": change_pct,
                "high": max(hist) if hist else price,
                "low": min(hist) if hist else price,
                "driver_label": s.driver_label,
                "description": s.description,
                "history": hist,
                "shares": shares,
                "avg_cost": round(avg_cost, 1),
                "value": val,
                "pnl": pnl,
                "pnl_pct": pnl_pct,
            })

        return {
            "wallet": self.points(user_id) if user_id is not None else 0,
            "fee_rate": bank.STOCK_BROKERAGE_FEE,
            "max_shares": bank.MAX_SHARES_PER_STOCK,
            "metrics": metrics,
            "stocks": stocks_out,
            "portfolio_value": port_val,
            "portfolio_cost": port_cost,
            "portfolio_pnl": port_val - port_cost,
        }

    def bank_buy_stock(self, user_id: int, symbol: str, shares, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        sym = str(symbol or "").strip().upper()
        if sym not in bank.STOCK_BY_SYMBOL:
            raise ValueError("Unknown stock ticker symbol.")
        try:
            qty = int(shares)
        except (TypeError, ValueError):
            raise ValueError("Enter a whole number of shares.") from None
        if qty < 1:
            raise ValueError("Buy at least 1 share.")
        prices = self.tick_stock_market(now)
        price = prices[sym]
        row = self.db.execute(
            "SELECT shares, avg_cost FROM bank_holdings WHERE user_id = ? AND symbol = ?",
            (user_id, sym),
        ).fetchone()
        cur_shares = int(row["shares"]) if row else 0
        cur_avg = float(row["avg_cost"]) if row else 0.0
        if cur_shares + qty > bank.MAX_SHARES_PER_STOCK:
            raise ValueError(f"Maximum holding is {bank.MAX_SHARES_PER_STOCK:,} shares per stock.")
        gross = price * qty
        fee = bank.stock_trade_fee(gross)
        total_cost = gross + fee
        if self.points(user_id) < total_cost:
            raise ValueError(f"Need {total_cost:,} snake points (incl. {fee:,} fee).")
        new_shares = cur_shares + qty
        new_avg = ((cur_shares * cur_avg) + gross) / new_shares
        now_str = self._iso(now)
        with self.db:
            self.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (total_cost, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, -total_cost, f"bank: stock buy {sym}", now_str))
            self.db.execute(
                "INSERT INTO bank_holdings (user_id, symbol, shares, avg_cost) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id, symbol) DO UPDATE SET shares = excluded.shares, avg_cost = excluded.avg_cost",
                (user_id, sym, new_shares, new_avg),
            )
            self._log_bank_tx(user_id, "stock_buy", -total_cost, f"Bought {qty:,} {sym} @ {price:,} (fee {fee:,})", now_str)
        return {**self.bank_stock_market(user_id, now), "bought": qty, "symbol": sym, "price": price, "fee": fee, "total": total_cost}

    def bank_sell_stock(self, user_id: int, symbol: str, shares, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        sym = str(symbol or "").strip().upper()
        if sym not in bank.STOCK_BY_SYMBOL:
            raise ValueError("Unknown stock ticker symbol.")
        prices = self.tick_stock_market(now)
        price = prices[sym]
        row = self.db.execute(
            "SELECT shares, avg_cost FROM bank_holdings WHERE user_id = ? AND symbol = ?",
            (user_id, sym),
        ).fetchone()
        cur_shares = int(row["shares"]) if row else 0
        if cur_shares < 1:
            raise ValueError(f"You don't own any shares of {sym}.")
        if shares is None or str(shares).strip().lower() == "all":
            qty = cur_shares
        else:
            try:
                qty = int(shares)
            except (TypeError, ValueError):
                raise ValueError("Enter a whole number of shares.") from None
            if qty < 1:
                raise ValueError("Sell at least 1 share.")
            if qty > cur_shares:
                raise ValueError(f"You only own {cur_shares:,} shares of {sym}.")
        gross = price * qty
        fee = bank.stock_trade_fee(gross)
        net = max(1, gross - fee)
        rem = cur_shares - qty
        now_str = self._iso(now)
        with self.db:
            self.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (net, user_id))
            self.db.execute("INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (user_id, net, f"bank: stock sell {sym}", now_str))
            if rem > 0:
                self.db.execute(
                    "UPDATE bank_holdings SET shares = ? WHERE user_id = ? AND symbol = ?",
                    (rem, user_id, sym),
                )
            else:
                self.db.execute("DELETE FROM bank_holdings WHERE user_id = ? AND symbol = ?", (user_id, sym))
            self._log_bank_tx(user_id, "stock_sell", net, f"Sold {qty:,} {sym} @ {price:,} (fee {fee:,})", now_str)
        return {**self.bank_stock_market(user_id, now), "sold": qty, "symbol": sym, "price": price, "fee": fee, "net": net}

    # -- scratch-style game studio & community hub

    def _studio_game_dict(self, r: sqlite3.Row, me: int | None = None, full: bool = False) -> dict:
        likes = self.db.execute("SELECT COUNT(*) FROM studio_likes WHERE game_id = ?", (r["id"],)).fetchone()[0]
        liked = bool(me and self.db.execute(
            "SELECT 1 FROM studio_likes WHERE game_id = ? AND user_id = ?", (r["id"], me)
        ).fetchone())
        top = self.db.execute(
            "SELECT studio_scores.score, users.name FROM studio_scores JOIN users ON users.id = studio_scores.user_id "
            "WHERE studio_scores.game_id = ? ORDER BY studio_scores.score DESC, studio_scores.updated ASC LIMIT 1",
            (r["id"],),
        ).fetchone()
        config = json.loads(r["config"])
        out = {
            "id": r["id"],
            "title": r["title"],
            "description": r["description"],
            "tags": json.loads(r["tags"]),
            "author": r["author_name"],
            "author_avatar": r["author_avatar"] or cos.DEFAULT_AVATAR,
            "mine": bool(me and r["author_id"] == me),
            "published": bool(r["published"]),
            "plays": r["plays"],
            "likes": likes,
            "liked": liked,
            "block_count": r["block_count"],
            "theme": config.get("theme", "neon"),
            "snake_color": config.get("snake_color", "#22c55e"),
            "remixed_from": r["remixed_from"],
            "top_score": {"player": top["name"], "score": top["score"]} if top else None,
            "created": r["created"],
            "updated": r["updated"],
        }
        if full:
            out["config"] = config
            raw_assets = json.loads(r["assets"]) if "assets" in r.keys() and r["assets"] else {}
            out["assets"] = {"sprites": raw_assets.get("sprites", []), "sounds": raw_assets.get("sounds", [])}
            out["scripts"] = json.loads(r["scripts"])
            if r["remixed_from"]:
                parent = self.db.execute(
                    "SELECT studio_games.title, users.name FROM studio_games "
                    "JOIN users ON users.id = studio_games.author_id WHERE studio_games.id = ?",
                    (r["remixed_from"],),
                ).fetchone()
                out["remixed_from_info"] = {"id": r["remixed_from"], "title": parent["title"],
                                            "author": parent["name"]} if parent else None
            scores = self.db.execute(
                "SELECT users.name, studio_scores.score, studio_scores.won, studio_scores.duration_ms, studio_scores.updated "
                "FROM studio_scores JOIN users ON users.id = studio_scores.user_id "
                "WHERE studio_scores.game_id = ? ORDER BY studio_scores.score DESC, studio_scores.updated ASC LIMIT 10",
                (r["id"],),
            ).fetchall()
            out["leaderboard"] = [{"player": s["name"], "score": s["score"], "won": bool(s["won"]),
                                   "duration_ms": s["duration_ms"], "updated": s["updated"]} for s in scores]
        return out

    def list_studio_games(self, query: str = "", sort: str = "popular", tag: str = "",
                          mine: bool = False, me: int | None = None, limit: int = 60) -> list[dict]:
        if mine and me is not None:
            rows = self.db.execute(
                "SELECT studio_games.*, users.name AS author_name, users.avatar AS author_avatar "
                "FROM studio_games JOIN users ON users.id = studio_games.author_id "
                "WHERE studio_games.author_id = ? ORDER BY studio_games.updated DESC",
                (me,),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT studio_games.*, users.name AS author_name, users.avatar AS author_avatar "
                "FROM studio_games JOIN users ON users.id = studio_games.author_id "
                "WHERE studio_games.published = 1",
            ).fetchall()
        words = query.lower().split()[:8]
        tag = tag.strip().lower()
        out = []
        for r in rows:
            tags = json.loads(r["tags"])
            if tag and tag not in tags:
                continue
            hay = f"{r['title']} {r['description']} {r['author_name']} {' '.join(tags)}".lower()
            if not all(w in hay for w in words):
                continue
            out.append(self._studio_game_dict(r, me=me, full=False))
        if sort == "top":
            out.sort(key=lambda g: (-g["likes"], -g["plays"], g["title"].lower()))
        elif sort == "new":
            out.sort(key=lambda g: (g["created"], g["id"]), reverse=True)
        else:  # popular
            out.sort(key=lambda g: (-g["plays"], -g["likes"], g["title"].lower()))
        return out[:limit]

    def get_studio_game(self, game_id, me: int | None = None) -> dict:
        try:
            gid = int(game_id)
        except (TypeError, ValueError):
            raise LookupError("No game with that id.") from None
        row = self.db.execute(
            "SELECT studio_games.*, users.name AS author_name, users.avatar AS author_avatar "
            "FROM studio_games JOIN users ON users.id = studio_games.author_id WHERE studio_games.id = ?",
            (gid,),
        ).fetchone()
        if not row:
            raise LookupError("No game with that id.")
        if not row["published"] and row["author_id"] != me:
            raise PermissionError("That game is a private draft.")
        return self._studio_game_dict(row, me=me, full=True)

    def create_studio_game(self, user_id: int, data: dict) -> dict:
        count = self.db.execute("SELECT COUNT(*) FROM studio_games WHERE author_id = ?", (user_id,)).fetchone()[0]
        if count >= studio.MAX_GAMES_PER_USER:
            raise ValueError(f"You can create up to {studio.MAX_GAMES_PER_USER} Studio games.")
        proj = studio.validate_project(data)
        now_str = now_iso()
        cur = self.db.execute(
            "INSERT INTO studio_games (author_id, title, description, tags, config, assets, scripts, block_count, "
            "published, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, proj["title"], proj["description"], json.dumps(proj["tags"]),
             json.dumps(proj["config"]), json.dumps(proj["assets"]), json.dumps(proj["scripts"]), proj["block_count"],
             1 if proj["published"] else 0, now_str, now_str),
        )
        self.db.commit()
        return self.get_studio_game(cur.lastrowid, me=user_id)

    def update_studio_game(self, user_id: int, game_id, data: dict) -> dict:
        try:
            gid = int(game_id)
        except (TypeError, ValueError):
            raise LookupError("No game with that id.") from None
        row = self.db.execute("SELECT author_id FROM studio_games WHERE id = ?", (gid,)).fetchone()
        if not row:
            raise LookupError("No game with that id.")
        if row["author_id"] != user_id:
            raise PermissionError("You can only edit your own games.")
        proj = studio.validate_project(data)
        self.db.execute(
            "UPDATE studio_games SET title = ?, description = ?, tags = ?, config = ?, assets = ?, scripts = ?, "
            "block_count = ?, published = ?, updated = ? WHERE id = ?",
            (proj["title"], proj["description"], json.dumps(proj["tags"]),
             json.dumps(proj["config"]), json.dumps(proj["assets"]), json.dumps(proj["scripts"]), proj["block_count"],
             1 if proj["published"] else 0, now_iso(), gid),
        )
        self.db.commit()
        return self.get_studio_game(gid, me=user_id)

    def delete_studio_game(self, user_id: int, game_id) -> None:
        try:
            gid = int(game_id)
        except (TypeError, ValueError):
            raise LookupError("No game with that id.") from None
        row = self.db.execute("SELECT author_id FROM studio_games WHERE id = ?", (gid,)).fetchone()
        if not row:
            raise LookupError("No game with that id.")
        if row["author_id"] != user_id:
            raise PermissionError("You can only delete your own games.")
        with self.db:
            self.db.execute("DELETE FROM studio_likes WHERE game_id = ?", (gid,))
            self.db.execute("DELETE FROM studio_scores WHERE game_id = ?", (gid,))
            self.db.execute("DELETE FROM studio_games WHERE id = ?", (gid,))

    def toggle_studio_like(self, user_id: int, game_id) -> dict:
        try:
            gid = int(game_id)
        except (TypeError, ValueError):
            raise LookupError("No game with that id.") from None
        row = self.db.execute("SELECT published, author_id FROM studio_games WHERE id = ?", (gid,)).fetchone()
        if not row or (not row["published"] and row["author_id"] != user_id):
            raise LookupError("No published game with that id.")
        exists = self.db.execute("SELECT 1 FROM studio_likes WHERE game_id = ? AND user_id = ?",
                                 (gid, user_id)).fetchone()
        if exists:
            self.db.execute("DELETE FROM studio_likes WHERE game_id = ? AND user_id = ?", (gid, user_id))
            liked = False
        else:
            self.db.execute("INSERT INTO studio_likes VALUES (?, ?, ?)", (gid, user_id, now_iso()))
            liked = True
        self.db.commit()
        likes = self.db.execute("SELECT COUNT(*) FROM studio_likes WHERE game_id = ?", (gid,)).fetchone()[0]
        return {"id": gid, "likes": likes, "liked": liked}

    def remix_studio_game(self, user_id: int, game_id) -> dict:
        orig = self.get_studio_game(game_id, me=user_id)
        if not orig["published"] and not orig["mine"]:
            raise PermissionError("Only published games can be remixed.")
        count = self.db.execute("SELECT COUNT(*) FROM studio_games WHERE author_id = ?", (user_id,)).fetchone()[0]
        if count >= studio.MAX_GAMES_PER_USER:
            raise ValueError(f"You can create up to {studio.MAX_GAMES_PER_USER} Studio games.")
        title = f"{orig['title'][:52].strip()} (Remix)"
        now_str = now_iso()
        cur = self.db.execute(
            "INSERT INTO studio_games (author_id, title, description, tags, config, assets, scripts, block_count, "
            "published, remixed_from, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
            (user_id, title, orig["description"], json.dumps(orig["tags"]),
             json.dumps(orig["config"]), json.dumps(orig.get("assets", {})), json.dumps(orig["scripts"]), orig["block_count"],
             orig["id"], now_str, now_str),
        )
        self.db.commit()
        return self.get_studio_game(cur.lastrowid, me=user_id)

    def record_studio_play(self, game_id, user_id: int | None, score=0, won: bool = False, duration_ms=0) -> dict:
        try:
            gid = int(game_id)
        except (TypeError, ValueError):
            raise LookupError("No game with that id.") from None
        row = self.db.execute("SELECT published, author_id, plays FROM studio_games WHERE id = ?", (gid,)).fetchone()
        if not row or (not row["published"] and row["author_id"] != user_id):
            raise LookupError("No game with that id.")
        try:
            clean_score = max(-10000, min(1_000_000, int(score)))
        except (TypeError, ValueError):
            clean_score = 0
        try:
            clean_dur = max(0, min(3_600_000, int(duration_ms)))
        except (TypeError, ValueError):
            clean_dur = 0
        with self.db:
            self.db.execute("UPDATE studio_games SET plays = plays + 1 WHERE id = ?", (gid,))
            if user_id is not None:
                prev = self.db.execute("SELECT score FROM studio_scores WHERE game_id = ? AND user_id = ?",
                                       (gid, user_id)).fetchone()
                if not prev or clean_score > prev["score"]:
                    self.db.execute(
                        "INSERT INTO studio_scores (game_id, user_id, score, won, duration_ms, updated) "
                        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(game_id, user_id) DO UPDATE SET "
                        "score = excluded.score, won = excluded.won, duration_ms = excluded.duration_ms, "
                        "updated = excluded.updated",
                        (gid, user_id, clean_score, 1 if won else 0, clean_dur, now_iso()),
                    )
        game = self.get_studio_game(gid, me=user_id)
        return {"id": gid, "plays": game["plays"], "leaderboard": game["leaderboard"]}


# ---- versus rooms ---------------------------------------------------------------------

class Player:
    def __init__(self, ws: web.WebSocketResponse | None, pid: int, name: str, user_id: int | None = None,
                 bot: str | None = None):
        self.ws, self.id, self.name = ws, pid, name
        self.user_id = user_id   # None for guests and bots
        self.bot = bot           # difficulty, for computer players
        self.team = 0
        self.room: Room | None = None
        self.snake = -1  # index in the running game
        self.rank = "Bot" if bot else ""
        self.avatar = ""
        self.ip: str | None = None  # where they're connecting from (for the one-earner-per-network rule)

    @property
    def human(self) -> bool:
        return self.bot is None


class Room:
    """A versus match: lobby -> countdown -> playing -> over (-> lobby on rematch)."""

    def __init__(self, server: "Server", code: str, host: Player):
        self.server, self.code = server, code
        self.players: list[Player] = []
        self.host = host
        self.settings = dict(DEFAULT_SETTINGS)
        self.state = "lobby"
        self.game: Game | None = None
        self.task: asyncio.Task | None = None
        self.scheduled: list[tuple[int, int, str]] = []  # (move, snake, direction): turns for a later move
        self.name = f"{host.name}'s match"
        self.public = False  # public matches show up in everyone's match search
        self.ranked = True   # ranked matches against other people change rank points
        self.battle: Battle | None = None  # the "battle" format's boards, while one's on

    def info(self) -> dict:
        return {"t": "room", "code": self.code, "host": self.host.id, "state": self.state,
                "name": self.name, "public": self.public, "ranked": self.ranked, "settings": self.settings,
                "players": [{"id": p.id, "name": p.name, "team": p.team, "bot": p.bot, "rank": p.rank,
                             "avatar": p.avatar} for p in self.players]}

    @property
    def humans(self) -> list[Player]:
        return [p for p in self.players if p.human]

    @property
    def is_battle(self) -> bool:
        return self.settings.get("format") == "battle"

    @property
    def capacity(self) -> int:
        return MAX_BATTLE if self.is_battle else 2 * MAX_TEAM

    def board(self, p: Player) -> Game | None:
        """The board a player steers, while the match is on."""
        if self.state != "playing":
            return None
        if self.battle:
            return self.battle.sides[p.snake].game if 0 <= p.snake < len(self.battle.sides) else None
        return self.game

    def add_bot(self, team, level) -> str | None:
        if self.state != "lobby":
            return "Bots can only join in the lobby."
        if team not in (0, 1) or level not in LEVELS:
            return "Unknown team or bot level."
        if len(self.players) >= self.capacity:
            return f"The match is full ({self.capacity} players)."
        if not self.is_battle and sum(1 for q in self.players if q.team == team) >= MAX_TEAM:
            return f"That team is full ({MAX_TEAM} players)."
        taken = {q.name for q in self.players}
        name = next((f"{n} (bot)" for n in random.sample(BOT_NAMES, len(BOT_NAMES)) if f"{n} (bot)" not in taken),
                    "Bot")
        bot = Player(None, self.server.new_pid(), name, bot=level)
        bot.rank = f"{LEVEL_NAMES[level]} bot"
        bot.team, bot.room = team, self
        self.players.append(bot)
        return None

    def remove_bot(self, pid) -> str | None:
        if self.state != "lobby":
            return "Bots can only leave in the lobby."
        bot = next((q for q in self.players if q.id == pid and q.bot), None)
        if not bot:
            return "No such bot."
        self.players.remove(bot)
        return None

    def set_details(self, m: dict) -> None:
        """The host's choice of match name and whether it's public."""
        if "name" in m:
            self.name = clean_text(m["name"], MAX_MATCH_NAME) or f"{self.host.name}'s match"
        if isinstance(m.get("public"), bool):
            self.public = m["public"]
        if isinstance(m.get("ranked"), bool) and self.state == "lobby":
            self.ranked = m["ranked"]

    @property
    def open(self) -> bool:
        return self.state == "lobby" and len(self.players) < self.capacity

    def listing(self) -> dict:
        """What the public match search shows about this match."""
        s = self.settings
        return {"code": self.code, "name": self.name, "host": self.host.name, "players": len(self.players),
                "max": self.capacity, "size": s["size"], "speed": s["speed"], "goal": s["goal"],
                "modes": s["modes"], "ranked": self.ranked and not self.is_battle, "format": s.get("format", "classic")}

    async def broadcast(self, msg: dict) -> None:
        text = json.dumps(msg, separators=(",", ":"))
        for p in list(self.players):
            if p.ws is not None and not p.ws.closed:
                try:
                    await p.ws.send_str(text)
                except (ConnectionError, RuntimeError):
                    pass

    def add(self, p: Player) -> None:
        sizes = [sum(1 for q in self.players if q.team == t) for t in (0, 1)]
        p.team = 0 if sizes[0] <= sizes[1] else 1
        p.room = self
        self.players.append(p)

    def remove(self, p: Player) -> None:
        if p in self.players:
            self.players.remove(p)
        p.room = None
        if self.battle and 0 <= p.snake < len(self.battle.sides):
            self.battle.forfeit(p.snake)
        elif self.game and 0 <= p.snake < len(self.game.snakes):
            self.game.snakes[p.snake].dead = True  # leaving mid-match knocks your snake out
        if self.host is p and self.humans:
            self.host = self.humans[0]

    def set_team(self, p: Player, team: int) -> str | None:
        if self.state != "lobby":
            return "You can only switch teams in the lobby."
        if team not in (0, 1):
            return "Unknown team."
        if sum(1 for q in self.players if q.team == team and q is not p) >= MAX_TEAM:
            return f"That team is full ({MAX_TEAM} players)."
        p.team = team
        return None

    def update_settings(self, new: dict) -> None:
        s = self.settings
        if new.get("size") in VERSUS_SIZES:
            s["size"] = new["size"]
        try:
            s["speed"] = min(1.0, max(0.0, float(new.get("speed", s["speed"]))))
            s["apples"] = min(10, max(1, int(new.get("apples", s["apples"]))))
            s["goal"] = min(200, max(0, int(new.get("goal", s["goal"]))))
        except (TypeError, ValueError):
            pass
        if isinstance(new.get("modes"), list):
            s["modes"] = [m for m in VERSUS_MODES if m in new["modes"]]
        if new.get("format") in ("classic", "battle") and (new["format"] != "battle" or len(self.players) <= MAX_BATTLE):
            s["format"] = new["format"]

    def start(self) -> str | None:
        if self.state not in ("lobby", "over"):
            return "The match has already started."
        self.scheduled = []
        if self.is_battle:
            if not 2 <= len(self.players) <= MAX_BATTLE:
                return f"A battle needs 2 to {MAX_BATTLE} players (add bots to fill it up)."
            w, h = VERSUS_SIZES[self.settings["size"]]
            self.game = None
            self.battle = Battle(len(self.players), w, h, self.settings["modes"], self.settings["apples"],
                                 speed_ms(self.settings["speed"]), names=[p.name for p in self.players])
            for i, p in enumerate(self.players):
                p.snake = i
            self.task = asyncio.create_task(self.run_battle())
            return None
        teams = [sum(1 for p in self.players if p.team == t) for t in (0, 1)]
        if not all(teams):
            return "Both teams need at least one player."
        order = sorted(self.players, key=lambda p: p.team)
        w, h = VERSUS_SIZES[self.settings["size"]]
        self.game = Game(w, h, self.settings["modes"], self.settings["apples"],
                         "apple", random.Random(), teams=[p.team for p in order], goal=self.settings["goal"])
        for i, p in enumerate(order):
            p.snake = i
            self.game.snakes[i].name = p.name
        self.task = asyncio.create_task(self.run())
        return None

    async def run(self) -> None:
        g = self.game
        tick = speed_ms(self.settings["speed"]) / 1000
        self.state = "countdown"
        await self.broadcast(self.info())
        skins = [""] * len(g.snakes)
        for p in self.players:
            if 0 <= p.snake < len(skins):
                skins[p.snake] = self.server.equipped_skin(p)
        for p in self.players:
            await self.send(p, {"t": "start", "you": p.snake, "tick_ms": tick * 1000, "skins": skins,
                                "state": game_to_state(g)})
        for n in (3, 2, 1):
            await self.broadcast({"t": "countdown", "n": n})
            await asyncio.sleep(1)
        g.started = True
        self.state = "playing"
        await self.broadcast({"t": "countdown", "n": 0})
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        bot_rng = random.Random()
        while not g.over and self.humans:
            self.apply_scheduled()
            for p in self.players:
                if p.bot and p.snake >= 0:
                    d = bot_choose(g, p.snake, bot_rng, p.bot)
                    if d:
                        g.input_for(p.snake, d)
            g.step()
            state = game_to_state(g)
            g.events.clear()
            await self.broadcast({"t": "state", "s": state})
            deadline += tick
            await asyncio.sleep(max(0.0, deadline - loop.time()))
        self.state = "over"
        await self.broadcast({"t": "over", "winner": g.winner, "scores": [g.team_score(0), g.team_score(1)]})
        await self.reward(g)
        await self.broadcast(self.info())

    time_scale = 1.0  # (tests run battles faster)

    async def run_battle(self) -> None:
        """The "battle" format: everyone on their own board, last snake going wins."""
        b = self.battle
        self.state = "countdown"
        await self.broadcast(self.info())
        players = [{"name": p.name, "avatar": p.avatar, "bot": p.bot, "skin": self.server.equipped_skin(p)}
                   for p in self.players]
        for p in self.players:
            await self.send(p, {"t": "duel_start", "mode": "battle", "you": p.snake, "players": players,
                                "tick_ms": b.base_tick_ms, "state": b.state()})
        for n in (3, 2, 1):
            await self.broadcast({"t": "duel_countdown", "n": n})
            await asyncio.sleep(1 * self.time_scale)
        b.start()
        self.state = "playing"
        await self.broadcast({"t": "duel_countdown", "n": 0})
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while not b.over and self.humans:
            self.apply_scheduled()
            for p in self.players:
                if p.bot:
                    b.steer_bot(p.snake, p.bot, BOT_SLOPPY.get(p.bot, 0.0))
            b.step()
            state = b.state()
            b.clear_events()
            await self.broadcast({"t": "duel_state", "s": state})
            deadline += b.base_tick_ms / 1000 * self.time_scale
            await asyncio.sleep(max(0.0, deadline - loop.time()))
        self.state = "over"
        winner = self.players[b.winner].name if b.winner is not None and b.winner < len(self.players) else None
        for p in list(self.players):
            if p.bot or not (0 <= p.snake < len(b.sides)):
                continue
            won = b.winner == p.snake
            side = b.sides[p.snake]
            out = {"t": "duel_over", "mode": "battle", "won": won, "place": b.place(p.snake), "of": len(b.sides),
                   "winner": winner, "seconds": round(b.tick / b.per_second, 1), "best_chain": side.best_chain,
                   "sent": side.sent}
            if p.user_id is not None:
                db = self.server.db
                points = cos.MATCH_PLAYED + cos.MATCH_PER_FRUIT * side.game.score + (cos.MATCH_WIN if won else 0)
                blocked = await self.server.note_play(p.user_id) or self.server.earn_blocked(p.ip, p.user_id)
                if blocked:
                    points, out["blocked"] = 0, blocked
                else:
                    self.server.earned_on(p.ip, p.user_id)
                info = db.record_match(p.user_id, "win" if won else "loss", False, points)
                db.add_xp(p.user_id, points)
                db.progress(p.user_id, "matches")
                if won and (len(self.humans) >= 2 or any(q.bot and q.bot != "easy" for q in self.players)):
                    db.progress(p.user_id, "wins")
                out.update({"points_earned": info["points"], "balance": info["balance"]})
            await self.send(p, out)
        await self.broadcast(self.info())

    def apply_scheduled(self) -> None:
        """Hand the game the players' turns that were sent ahead for the move it's about to make."""
        if self.battle:
            due = sorted(x for x in self.scheduled if x[0] <= self.battle.tick + 1)
            self.scheduled = [x for x in self.scheduled if x[0] > self.battle.tick + 1]
            for _step, snake, d in due:
                if 0 <= snake < len(self.battle.sides):
                    self.battle.sides[snake].game.input_for(0, d)
            return
        g = self.game
        due = sorted(x for x in self.scheduled if x[0] <= g.tick + 1)
        self.scheduled = [x for x in self.scheduled if x[0] > g.tick + 1]
        for _step, snake, d in due:
            g.input_for(snake, d)

    async def reward(self, g: Game) -> None:
        """Snake points for everyone with an account, and rank points in ranked matches against other people."""
        # (two accounts on one network playing each other would just be one person farming rank)
        ips = [q.ip for q in self.humans]
        ranked = self.ranked and len(self.humans) >= 2 and (None in ips or len(set(ips)) == len(ips))
        for p in self.players:
            if p.user_id is None or not (0 <= p.snake < len(g.snakes)):
                continue
            result = "draw" if g.winner is None else ("win" if g.winner == p.team else "loss")
            points = cos.MATCH_PLAYED + cos.MATCH_PER_FRUIT * g.snakes[p.snake].score + \
                (cos.MATCH_WIN if result == "win" else 0)
            blocked = await self.server.note_play(p.user_id) or self.server.earn_blocked(p.ip, p.user_id)
            points = 0 if blocked else points
            if not blocked:
                self.server.earned_on(p.ip, p.user_id)
            db = self.server.db
            info = db.record_match(p.user_id, result, ranked, points)
            if blocked:
                info["blocked"] = blocked
            db.add_xp(p.user_id, points)
            db.progress(p.user_id, "matches")
            # (wins count against people, or bots that aren't on easy)
            if result == "win" and (len(self.humans) >= 2 or any(q.bot and q.bot != "easy" for q in self.players
                                                                   if q.team != p.team)):
                db.progress(p.user_id, "wins")
            p.rank = info["rank"]
            await self.send(p, {"t": "reward", "result": result, "ranked": ranked, **info})

    async def send(self, p: Player, msg: dict) -> None:
        if p.ws is not None and not p.ws.closed:
            await p.ws.send_str(json.dumps(msg, separators=(",", ":")))


# ---- the server ---------------------------------------------------------------------

class DuelRoom:
    """A story-mode boss duel: one player against a boss, each on their own board (duel.py).
    It answers to what the input handler expects of a Room (game, state, scheduled)."""

    time_scale = 1.0  # (tests run duels faster)

    def __init__(self, server: "Server", player: Player, boss):
        self.server, self.boss = server, boss
        self.code = f"duel-{player.id}"
        self.players = [player]
        player.room, player.snake = self, 0
        self.duel = Duel(boss)
        self.state = "countdown"
        self.scheduled: list[tuple[int, int, str]] = []
        self.task: asyncio.Task | None = None

    @property
    def game(self) -> Game:
        return self.duel.you

    @property
    def humans(self) -> list[Player]:
        return list(self.players)

    def board(self, p: Player) -> Game | None:
        return self.duel.you if self.state == "playing" else None

    def remove(self, p: Player) -> None:
        if p in self.players:
            self.players.remove(p)
        p.room = None
        self.duel.forfeit()  # (leaving a duel gives it up)

    async def send(self, msg: dict) -> None:
        for p in list(self.players):
            if p.ws is not None and not p.ws.closed:
                try:
                    await p.ws.send_str(json.dumps(msg, separators=(",", ":")))
                except (ConnectionError, RuntimeError):
                    pass

    async def broadcast(self, msg: dict) -> None:
        await self.send(msg)

    def apply_scheduled(self) -> None:
        g = self.game
        due = sorted(x for x in self.scheduled if x[0] <= g.tick + 1)
        self.scheduled = [x for x in self.scheduled if x[0] > g.tick + 1]
        for _step, snake, d in due:
            g.input_for(snake, d)

    async def run(self) -> None:
        d, boss = self.duel, self.boss
        player = self.players[0]
        await self.send({"t": "duel_start", "boss": boss.num, "tick_ms": boss.tick_ms, "state": d.state()})
        for n in (3, 2, 1):
            await self.send({"t": "duel_countdown", "n": n})
            await asyncio.sleep(1 * self.time_scale)
        d.start()
        self.state = "playing"
        await self.send({"t": "duel_countdown", "n": 0})
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while not d.over and self.players:
            self.apply_scheduled()
            d.step()
            state = d.state()
            d.clear_events()
            await self.send({"t": "duel_state", "s": state})
            deadline += boss.tick_ms / 1000 * d.speed() * self.time_scale
            await asyncio.sleep(max(0.0, deadline - loop.time()))
        self.state = "over"
        if not self.players or player.user_id is None:
            return  # (given up: nothing to pay)
        won = d.winner == YOU
        you, them = d.sides[YOU], d.sides[BOSS]
        out = {"t": "duel_over", "boss": boss.num, "won": won, "seconds": round(d.tick / d.per_second, 1),
               "best_chain": you.best_chain, "sent": you.sent, "boss_sent": them.sent}
        if won:
            out.update(self.server.db.story_boss_won(player.user_id, boss))
        await self.send(out)
        self.players.clear()
        player.room = None


class Server:
    def __init__(self, data_dir: Path, clients_dir: Path | None = None, default_client: str | None = None):
        self.db = Database(data_dir / "opensnake.db")
        # The web clients this site serves (name -> folder): any game that speaks the
        # OpenSnake API can be one. The default one is served at /, every one at /<name>/.
        self.clients: dict[str, Path] = {}
        if clients_dir and clients_dir.is_dir():
            for d in sorted(clients_dir.iterdir()):
                if d.is_dir() and CLIENT_NAME.match(d.name) and (d / "index.html").is_file() \
                        and d.name not in ("api", "ws", "bank", "studio"):
                    self.clients[d.name] = d
        if default_client and default_client not in self.clients:
            raise ValueError(f"No web client called {default_client!r} in {clients_dir}")
        self.default_client = default_client or next(
            (c for c in PREFERRED_CLIENTS if c in self.clients), next(iter(self.clients), None))
        self.rooms: dict[str, Room] = {}
        self.next_pid = 1
        self.connected: dict[int, set[Player]] = {}  # account id -> its open connections (who's online)
        self.last_round: dict[int, float] = {}       # account id -> when its last round was paid
        self.round_clock: dict[int, float] = {}      # account id -> when its last paid round ended (real time)
        self.ip_earner: dict[str, tuple[int, float]] = {}  # IP -> (the account earning there, last paid)
        self.sessions: dict[int, dict] = {}         # account id -> {start, last, check}: how long it's been playing
        self.duel_starts: dict[str, tuple] = {}     # token -> (account id, boss, seed, started): duels played offline
        self.seen_rounds: dict[int, list[str]] = {}  # account id -> fingerprints of its recent paid rounds
        self.ip_round_points: dict[tuple[str, str], int] = {}  # (IP, day) -> round points paid there today
        self.last_message: dict[int, float] = {}     # account id -> when it last sent a message
        self.settle_task: asyncio.Task | None = None
        self.jackpot_task: asyncio.Task | None = None

    def new_pid(self) -> int:
        self.next_pid += 1
        return self.next_pid - 1

    # -- helpers
    @staticmethod
    def token(request: web.Request) -> str | None:
        auth = request.headers.get("Authorization", "")
        return auth[7:].strip() if auth.startswith("Bearer ") else None

    @staticmethod
    async def body(request: web.Request) -> dict:
        try:
            data = await request.json()
        except (ValueError, UnicodeDecodeError):
            raise web.HTTPBadRequest(text=json.dumps({"error": "Expected JSON."}),
                                     content_type="application/json") from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text=json.dumps({"error": "Expected a JSON object."}),
                                     content_type="application/json")
        return data

    @staticmethod
    def error(message: str, status: int = 400) -> web.Response:
        return web.json_response({"error": message}, status=status)

    def account(self, request: web.Request, message: str) -> sqlite3.Row:
        """The logged-in player making a request; if there isn't one, answers 401 with ``message``."""
        user = self.db.user_for(self.token(request))
        if not user:
            raise web.HTTPUnauthorized(text=json.dumps({"error": message}), content_type="application/json")
        return user

    def app(self) -> web.Application:
        app = web.Application(client_max_size=4 * 1024 * 1024)
        app.on_startup.append(self.startup)
        app.on_cleanup.append(self.shutdown)
        app.on_response_prepare.append(self.revalidate)
        r = app.router
        r.add_get("/api/info", self.info)
        r.add_post("/api/register", self.register)
        r.add_post("/api/login", self.login)
        r.add_post("/api/logout", self.logout)
        r.add_get("/api/me", self.me)
        r.add_get("/api/records", self.records)
        r.add_get("/api/leaderboard/{category}", self.leaderboard)
        r.add_post("/api/runs", self.submit_run)
        r.add_get("/api/matches", self.matches)
        r.add_post("/api/profile", self.set_profile)
        r.add_post("/api/profile/picture", self.set_picture)
        r.add_get("/api/pictures/{name}", self.get_picture)
        r.add_get("/api/users", self.search_users)
        r.add_get("/api/users/{name}", self.user_profile)
        r.add_get("/api/friends", self.friends)
        r.add_post("/api/friends/add", self.add_friend)
        r.add_post("/api/friends/remove", self.remove_friend)
        r.add_post("/api/store/buy", self.buy)
        r.add_post("/api/store/open", self.open_crate)
        r.add_post("/api/rounds", self.finish_round)
        r.add_get("/api/categories", self.categories)
        r.add_post("/api/categories", self.share_category)
        r.add_post("/api/categories/rename", self.rename_category)
        r.add_post("/api/categories/vote", self.vote_category)
        r.add_get("/api/rankings", self.rankings)
        r.add_get("/api/weekly", self.weekly)
        r.add_get("/api/battlepass", self.battlepass)
        r.add_post("/api/battlepass/buy", self.buy_pass)
        r.add_post("/api/battlepass/claim", self.claim_pass)
        r.add_get("/api/market", self.market)
        r.add_post("/api/market/list", self.market_list)
        r.add_post("/api/market/cancel", self.market_cancel)
        r.add_post("/api/market/buy", self.market_buy)
        r.add_get("/api/daily", self.daily)
        r.add_get("/api/login-reward", self.login_reward)
        r.add_post("/api/login-reward/claim", self.claim_login_reward)
        r.add_get("/api/trades", self.trades)
        r.add_post("/api/trades", self.offer_trade)
        r.add_post("/api/trades/answer", self.answer_trade)
        r.add_get("/api/users/{name}/items", self.user_items)
        r.add_get("/api/replay/{category}", self.replay_run)
        r.add_get("/api/presence", self.presence)
        r.add_post("/api/presence", self.presence_answer)
        r.add_post("/api/story/duel/start", self.duel_start)
        r.add_post("/api/story/duel/finish", self.duel_finish)
        r.add_get("/api/story", self.story)
        r.add_post("/api/story/run", self.story_run)
        r.add_get("/api/jackpot", self.jackpot)
        r.add_post("/api/jackpot/enter", self.jackpot_enter)
        r.add_post("/api/daily/claim", self.claim_daily)
        r.add_get("/api/messages", self.chats)
        r.add_get("/api/messages/{name}", self.conversation)
        r.add_post("/api/messages", self.send_message)
        r.add_get("/api/bank", self.bank_status)
        r.add_post("/api/bank/deposit", self.bank_deposit)
        r.add_post("/api/bank/withdraw", self.bank_withdraw)
        r.add_post("/api/bank/insurance/buy", self.bank_insurance_buy)
        r.add_post("/api/bank/loan/apply", self.bank_loan_apply)
        r.add_post("/api/bank/loan/repay", self.bank_loan_repay)
        r.add_get("/api/bank/events", self.bank_events)
        r.add_get("/api/bank/market", self.bank_market)
        r.add_post("/api/bank/stocks/buy", self.bank_stocks_buy)
        r.add_post("/api/bank/stocks/sell", self.bank_stocks_sell)
        r.add_get("/api/studio/templates", self.studio_templates)
        r.add_get("/api/studio/games", self.studio_list)
        r.add_post("/api/studio/games", self.studio_create)
        r.add_get("/api/studio/games/{id}", self.studio_get)
        r.add_put("/api/studio/games/{id}", self.studio_update)
        r.add_post("/api/studio/games/{id}", self.studio_update)
        r.add_delete("/api/studio/games/{id}", self.studio_delete)
        r.add_post("/api/studio/games/{id}/like", self.studio_like)
        r.add_post("/api/studio/games/{id}/remix", self.studio_remix)
        r.add_post("/api/studio/games/{id}/play", self.studio_play)
        r.add_get("/api/casino", self.casino_overview)
        r.add_post("/api/casino/slots/spin", self.casino_slots_spin)
        r.add_post("/api/casino/roulette/spin", self.casino_roulette_spin)
        r.add_post("/api/casino/plinko/drop", self.casino_plinko_drop)
        r.add_post("/api/casino/mines/start", self.casino_mines_start)
        r.add_post("/api/casino/mines/reveal", self.casino_mines_reveal)
        r.add_post("/api/casino/mines/cashout", self.casino_mines_cashout)
        r.add_post("/api/casino/crash/start", self.casino_crash_start)
        r.add_get("/api/casino/crash/status", self.casino_crash_status)
        r.add_post("/api/casino/crash/cashout", self.casino_crash_cashout)
        r.add_post("/api/casino/blackjack/start", self.casino_bj_start)
        r.add_post("/api/casino/blackjack/action", self.casino_bj_action)
        r.add_get("/api/casino/lobbies", self.casino_lobbies_list)
        r.add_post("/api/casino/lobbies", self.casino_lobbies_create)
        r.add_get("/api/casino/lobbies/{id}", self.casino_lobby_get)
        r.add_post("/api/casino/lobbies/{id}/join", self.casino_lobby_join)
        r.add_post("/api/casino/lobbies/{id}/bet", self.casino_lobby_bet)
        r.add_post("/api/casino/lobbies/{id}/start", self.casino_lobby_start)
        r.add_post("/api/casino/lobbies/{id}/action", self.casino_lobby_action)
        r.add_post("/api/casino/lobbies/{id}/leave", self.casino_lobby_leave)
        r.add_get("/ws", self.websocket)
        r.add_get("/api/clients", self.list_clients)
        # Built-in web apps: Banking (/bank/), Game Studio (/studio/), and Casino (/casino/)
        for builtin_app in ("bank", "studio", "casino"):
            folder = WEB_DIR / builtin_app
            if folder.is_dir() and (folder / "index.html").is_file():
                r.add_get(f"/{builtin_app}", self.to_client_folder)
                r.add_get(f"/{builtin_app}/", self.builtin_web_index)
                r.add_static(f"/{builtin_app}/", folder)
        # Every client at /<name>/ (folders go before "/", which would catch them too)...
        for name, folder in self.clients.items():
            r.add_get(f"/{name}", self.to_client_folder)
            r.add_get(f"/{name}/", self.client_index)
            r.add_static(f"/{name}/", folder)
        # (where the Rust game used to be, and PySnake, which is retired: to the main game)
        for old in ("rs", "py"):
            if old not in self.clients:
                r.add_get(f"/{old}", self.to_root)
                r.add_get(f"/{old}/", self.to_root)
        # ...and the default one at /.
        if self.default_client:
            r.add_get("/", self.client_index)
            r.add_static("/", self.clients[self.default_client])
        return app

    @staticmethod
    async def revalidate(request: web.Request, response: web.StreamResponse) -> None:
        """Make browsers check for a newer build every time (a cheap 304 if nothing changed).

        The game files also get a new name with every build (see web-support/build.sh)."""
        response.headers.setdefault("Cache-Control", "no-cache")

    async def startup(self, app: web.Application) -> None:
        async def settle_hourly():
            while True:
                self.db.settle_wr_holds()
                for uid, amount in self.db.pay_salaries():
                    print(f"opensnake: paid user {uid} a salary of {amount:,}", flush=True)
                try:
                    self.db.settle_all_loans()
                    ev = self.db.maybe_run_bank_event()
                    if ev and ev["impacts"]:
                        for uid, delta in ev["impacts"]:
                            await self.notify(uid, {"t": "bank", "kind": ev["kind"], "title": ev["title"], "delta": delta})
                except Exception as e:
                    print(f"opensnake: bank settle failed: {e}", flush=True)
                await asyncio.sleep(600)  # (every 10 minutes: holds settle by the hour themselves)
        self.settle_task = asyncio.create_task(settle_hourly())

        async def draw_jackpots():
            while True:
                await asyncio.sleep(1)
                try:
                    await self.sweep_presence()
                except Exception as e:
                    print(f"opensnake: presence check failed: {e}", flush=True)
                try:
                    result = self.db.jackpot_tick()
                except Exception as e:  # (never let one bad draw stop the loop)
                    print(f"opensnake: jackpot draw failed: {e}", flush=True)
                    continue
                if result and "winner" in result:
                    for uid in result["players"]:
                        await self.notify(uid, {"t": "jackpot", "round": result["round"], "winner": result["winner_name"],
                                                "total": result["total"], "you_won": uid == result["winner"]})
        self.jackpot_task = asyncio.create_task(draw_jackpots())

    async def shutdown(self, app: web.Application) -> None:
        """Stop running matches and close the database (Windows can't delete open files)."""
        if self.settle_task:
            self.settle_task.cancel()
        if self.jackpot_task:
            self.jackpot_task.cancel()
        for room in list(self.rooms.values()):
            if room.task:
                room.task.cancel()
        self.rooms.clear()
        self.db.close()

    # -- web clients
    async def builtin_web_index(self, request: web.Request) -> web.StreamResponse:
        name = request.path.strip("/")
        return web.FileResponse(WEB_DIR / name / "index.html", headers={"Cache-Control": "no-store"})

    async def client_index(self, request: web.Request) -> web.StreamResponse:
        name = request.path.strip("/") or self.default_client
        return web.FileResponse(self.clients[name] / "index.html", headers={"Cache-Control": "no-store"})

    @staticmethod
    async def to_root(request: web.Request) -> web.StreamResponse:
        raise web.HTTPFound("/")

    @staticmethod
    async def to_client_folder(request: web.Request) -> web.StreamResponse:
        raise web.HTTPFound(request.path + "/")  # (a client's files are relative to its folder)

    async def list_clients(self, request: web.Request) -> web.Response:
        """The web clients this site serves, so players (and other clients) can find them."""
        return web.json_response({"default": self.default_client, "clients": [
            {"name": name, "path": "/" if name == self.default_client else f"/{name}/", "folder": f"/{name}/"}
            for name in self.clients]})

    # -- accounts
    async def info(self, request: web.Request) -> web.Response:
        return web.json_response({"server": "OpenSnake", "version": __version__, "site": request.host})

    async def register(self, request: web.Request) -> web.Response:
        data = await self.body(request)
        try:
            token = self.db.register(str(data.get("username", "")), str(data.get("password", "")))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({"token": token, "username": data["username"]})

    async def login(self, request: web.Request) -> web.Response:
        data = await self.body(request)
        try:
            token, name = self.db.login(str(data.get("username", "")), str(data.get("password", "")))
        except ValueError as e:
            return self.error(str(e), 401)
        return web.json_response({"token": token, "username": name})

    async def logout(self, request: web.Request) -> web.Response:
        if self.token(request):
            self.db.logout(self.token(request))
        return web.json_response({})

    async def me(self, request: web.Request) -> web.Response:
        user = self.account(request, "Not logged in.")
        self.db.settle_wr_holds()
        return web.json_response({"username": user["name"], **self.db.profile(self.db.user_by_id(user["id"]), True)})

    def summary(self, row: sqlite3.Row) -> dict:
        """A player as listed in searches and friend lists."""
        _i, rank, _c = cos.rank_for(row["rp"])
        conns = self.connected.get(row["id"], ())
        playing = next((p.room for p in conns if p.room), None)
        return {"name": row["name"], "avatar": row["avatar"] or cos.DEFAULT_AVATAR, "rank": rank, "rp": row["rp"],
                "online": bool(conns), "in_match": bool(playing)}

    async def set_profile(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to edit your profile.")
        try:
            self.db.set_profile(user["id"], await self.body(request))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(self.db.profile(self.db.user_by_id(user["id"]), True))

    async def set_picture(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to change your picture.")
        try:
            png = base64.b64decode(str((await self.body(request)).get("png", "")), validate=True)
        except binascii.Error:
            return self.error("The picture must be a PNG image.")
        try:
            self.db.set_picture(user["id"], png)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(self.db.profile(self.db.user_by_id(user["id"]), True))

    async def get_picture(self, request: web.Request) -> web.Response:
        row = self.db.user_row(request.match_info["name"])
        pic = self.db.picture(row["id"]) if row else None
        if not pic:
            return self.error("No picture.", 404)
        return web.json_response({"png": base64.b64encode(pic["png"]).decode(), "version": pic["version"]},
                                 headers={"Cache-Control": "max-age=3600"})

    async def search_users(self, request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()[:20]
        rows = self.db.search_users(query) if query else []
        return web.json_response({"users": [self.summary(r) for r in rows]})

    async def user_profile(self, request: web.Request) -> web.Response:
        row = self.db.user_row(request.match_info["name"])
        if not row:
            return self.error("No player with that name.", 404)
        me = self.db.user_for(self.token(request))
        return web.json_response({**self.db.profile(row), **self.summary(row),
                                  "friend": self.db.friendship(me["id"], row["id"]) if me else "none"})

    async def friends(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to see your friends.")
        lists = self.db.friends(user["id"])
        out = {key: [self.summary(self.db.user_by_id(uid)) for uid in ids] for key, ids in lists.items()}
        out["friends"].sort(key=lambda f: (not f["online"], f["name"].lower()))
        return web.json_response(out)

    async def friend_target(self, request: web.Request):
        user = self.account(request, "Log in to add friends.")
        other = self.db.user_row(str((await self.body(request)).get("name", "")))
        if not other:
            return None, None, self.error("No player with that name.", 404)
        return user, other, None

    async def add_friend(self, request: web.Request) -> web.Response:
        user, other, err = await self.friend_target(request)
        if err:
            return err
        try:
            state = self.db.add_friend(user["id"], other["id"])
        except ValueError as e:
            return self.error(str(e))
        await self.notify(other["id"], {"t": "friends"})  # refresh their list if it's open
        return web.json_response({"friend": state})

    async def remove_friend(self, request: web.Request) -> web.Response:
        user, other, err = await self.friend_target(request)
        if err:
            return err
        self.db.remove_friend(user["id"], other["id"])
        await self.notify(other["id"], {"t": "friends"})
        return web.json_response({"friend": "none"})

    async def notify(self, user_id: int, msg: dict) -> int:
        """Send a message to every open connection of an account; returns how many got it."""
        sent = 0
        for p in list(self.connected.get(user_id, ())):
            if not p.ws.closed:
                try:
                    await p.ws.send_str(json.dumps(msg))
                    sent += 1
                except (ConnectionError, RuntimeError):
                    pass
        return sent

    # -- store
    async def buy(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to use the store.")
        item = str((await self.body(request)).get("item", ""))
        try:
            balance = self.db.buy(user["id"], item)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({"item": item, "points": balance})

    # -- the player market
    async def market(self, request: web.Request) -> web.Response:
        q = request.query
        user = self.db.user_for(self.token(request))
        rarity = q.get("rarity", "") if q.get("rarity", "") in cos.RARITIES else ""
        return web.json_response({
            "listings": self.db.market(q.get("q", "").strip()[:40], rarity, q.get("sort", "cheap")),
            "mine": self.db.my_listings(user["id"]) if user else [], "fee": cos.MARKET_FEE,
            "min": cos.MARKET_MIN_PRICE, "max": cos.MARKET_MAX_PRICE})

    async def market_list(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to sell things.")
        data = await self.body(request)
        try:
            result = self.db.list_item(user["id"], str(data.get("item", "")), data.get("price"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({**result, "points": self.db.points(user["id"])})

    async def market_cancel(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to use the market.")
        try:
            item = self.db.cancel_listing(user["id"], (await self.body(request)).get("id"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({"item": item, "copies": self.db.copies(user["id"], item)})

    async def market_buy(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to buy things.")
        try:
            result = self.db.buy_listing(user["id"], (await self.body(request)).get("id"))
        except ValueError as e:
            return self.error(str(e))
        seller = result.pop("seller_id")
        await self.notify(seller, {"t": "sold", "item": result["item"], "name": result["name"],
                                   "price": result["price"], "earned": result["price"] - result["fee"],
                                   "buyer": user["name"]})
        return web.json_response(result)

    # -- daily login rewards
    async def login_reward(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in for daily rewards.")
        return web.json_response(self.db.login_reward_info(user["id"]))

    async def claim_login_reward(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in for daily rewards.")
        try:
            return web.json_response(self.db.claim_login_reward(user["id"]))
        except ValueError as e:
            return self.error(str(e))

    # -- trading
    async def trades(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to trade.")
        return web.json_response(self.db.trades_for(user["id"]))

    async def user_items(self, request: web.Request) -> web.Response:
        """What a player has to trade (their items, with how many copies)."""
        row = self.db.user_row(request.match_info["name"])
        if not row:
            return self.error("No player with that name.", 404)
        return web.json_response({"name": row["name"], "items": self.db.tradeable_counts(row["id"])})

    async def offer_trade(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to trade.")
        d = await self.body(request)
        try:
            tid = self.db.offer_trade(user["id"], str(d.get("to", "")), d.get("give", []), d.get("give_points", 0),
                                      d.get("want", []), d.get("want_points", 0))
        except LookupError as e:
            return self.error(str(e), 404)
        except ValueError as e:
            return self.error(str(e))
        t = self.db.trade(tid)
        await self.notify(t["recipient"], {"t": "trade", "from": user["name"], "id": tid})
        return web.json_response(self.db.trade_view(t))

    async def answer_trade(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to trade.")
        d = await self.body(request)
        action = d.get("action")
        if action not in ("accept", "decline", "cancel"):
            return self.error("Accept, decline or cancel?")
        try:
            t = self.db.answer_trade(user["id"], d.get("id"), action)
        except LookupError as e:
            return self.error(str(e), 404)
        except PermissionError as e:
            return self.error(str(e), 403)
        except ValueError as e:
            return self.error(str(e))
        other = t["sender"] if t["recipient"] == user["id"] else t["recipient"]
        await self.notify(other, {"t": "trade", "from": user["name"], "id": t["id"], "status": t["status"]})
        return web.json_response({**self.db.trade_view(t), "points": self.db.points(user["id"])})

    # -- story mode
    async def story(self, request: web.Request) -> web.Response:
        user = self.db.user_for(self.token(request))
        return web.json_response(self.db.story_view(user["id"] if user else None))

    async def story_run(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to earn stars and rewards.")
        run = await self.body(request)
        stage = str(run.get("category", ""))[len(story.STORY_PREFIX):]
        if stage not in story.LEVEL_BY_ID:
            return self.error("Unknown level.")
        if not story.unlocked(stage, self.db.story_stars(user["id"])):
            return self.error("That level isn't unlocked yet.")
        try:
            level, result = await asyncio.get_running_loop().run_in_executor(None, story.replay_level, run)
        except (KeyError, TypeError, ValueError) as e:
            return web.json_response({"valid": False, "message": f"The server couldn't check that run: {e}"})
        if not result.finished:
            return web.json_response({"valid": False, "message": "The replay doesn't finish the level."})
        blocked = await self.note_play(user["id"])
        if blocked:
            return web.json_response({"valid": False, "message": blocked})
        out = self.db.story_level_done(user["id"], level, story.stars_for(level, result), result.elapsed)
        stars = self.db.story_stars(user["id"])
        order = story.stage_ids()
        nxt = order[order.index(stage) + 1] if order.index(stage) + 1 < len(order) else None
        return web.json_response({"valid": True, **out, "next": nxt, "next_unlocked": bool(nxt and story.unlocked(nxt, stars)),
                                  "points": self.db.points(user["id"])})

    # -- the jackpot
    async def jackpot(self, request: web.Request) -> web.Response:
        return web.json_response(self.db.jackpot_state())

    async def jackpot_enter(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play the jackpot.")
        try:
            self.db.jackpot_enter(user["id"], (await self.body(request)).get("items"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(self.db.jackpot_state())

    # -- watching world records
    async def replay_run(self, request: web.Request) -> web.Response:
        """A category's world record run, to watch. Built-in and weekly categories only."""
        category = request.match_info["category"]
        if category.startswith(CUSTOM_PREFIX):
            return self.error("Community runs can't be watched.", 404)
        if category not in CATEGORY_BY_ID and not category.startswith(WEEKLY_PREFIX):
            return self.error("Unknown category.", 404)
        best = self.db.best_run(category)
        if not best:
            return self.error("No world record yet.", 404)
        run = json.loads(best["run"])
        return web.json_response({"player": best["name"], "time_ms": best["time_ms"], "date": best["created"][:10],
                                  "run": {k: run.get(k) for k in ("format", "game", "category", "seed", "time_ms",
                                                                  "inputs", "splits_ms")}})

    # -- daily challenges
    async def daily(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in for daily challenges.")
        return web.json_response(self.db.daily_info(user["id"]))

    async def claim_daily(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in for daily challenges.")
        which = (await self.body(request)).get("id")
        try:
            points = self.db.claim_daily(user["id"], which)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({"points": points, **self.db.daily_info(user["id"])})

    async def open_crate(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to open loot boxes.")
        try:
            result = self.db.open_crate(user["id"], str((await self.body(request)).get("crate", "")))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(result)

    async def finish_round(self, request: web.Request) -> web.Response:
        """Snake points for a finished single-player round (sent by the game when you die or win)."""
        user = self.account(request, "Log in to earn snake points.")
        uid = user["id"]
        body = await self.body(request)
        nothing = {"earned": 0, "points": self.db.points(uid)}
        if not isinstance(body.get("round"), dict):
            # (older games only said how much fruit they ate, which anyone could make up)
            return web.json_response({**nothing, "message": "Update your game to earn snake points from rounds."})
        ip = self.client_ip(request)
        blocked = await self.note_play(uid) or self.earn_blocked(ip, uid)
        if blocked:
            return web.json_response({**nothing, "message": blocked})
        try:
            fruit, played_ms, least_ms = await asyncio.get_running_loop().run_in_executor(None, replay_round, body["round"])
        except (KeyError, TypeError, ValueError, IndexError) as e:
            return web.json_response({**nothing, "message": f"The server couldn't check that round ({e})."})
        now = asyncio.get_running_loop().time()
        if now - self.last_round.get(uid, -1e9) < ROUND_GAP:
            return web.json_response(nothing)
        # A round takes real time to play: it can't have started before the last paid one ended.
        if now - least_ms / 1000 * 0.9 < self.round_clock.get(uid, -1e9):
            return web.json_response({**nothing, "message": "That round came in faster than it could be played."})
        if fruit <= 0:
            # (a round that ate nothing pays nothing: otherwise empty rounds could be sent over and over)
            return web.json_response({**nothing, "fruit": 0})
        mark = hashlib.sha1(json.dumps(body["round"], sort_keys=True).encode()).hexdigest()
        if mark in self.seen_rounds.get(uid, []):
            return web.json_response({**nothing, "message": "That round has already been paid."})
        day = self.db.today()
        today = self.db.db.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ? AND reason = 'round' "
                                   "AND created >= ?", (uid, day)).fetchone()[0]
        room = ROUND_DAILY_CAP - max(today, self.ip_round_points.get((ip or "", day), 0))
        if room <= 0:
            return web.json_response({**nothing, "message": f"That's the most rounds pay in a day "
                                                            f"({ROUND_DAILY_CAP:,} snake points). More tomorrow!"})
        self.last_round[uid] = now
        self.round_clock[uid] = now
        self.seen_rounds[uid] = (self.seen_rounds.get(uid, []) + [mark])[-500:]
        self.earned_on(ip, uid)
        user_id = uid
        earned = min(room, cos.round_points(fruit))
        if ip:
            self.ip_round_points = {k: v for k, v in self.ip_round_points.items() if k[1] == day}
            self.ip_round_points[(ip, day)] = self.ip_round_points.get((ip, day), 0) + earned
        self.db.add_xp(user_id, earned)
        self.db.progress(user_id, "rounds")
        self.db.progress(user_id, "fruit", min(fruit, MAX_ROUND_FRUIT))
        return web.json_response({"earned": earned, "fruit": fruit, "points": self.db.add_points(user_id, earned, "round")})

    # -- "are you still here?"

    async def note_play(self, uid: int) -> str | None:
        """Count some playing towards this account's session. Returns why it can't earn right
        now (a check is waiting for an answer), or None."""
        now = asyncio.get_running_loop().time()
        s = self.sessions.setdefault(uid, {"start": now, "last": now, "check": None})
        if now - s["last"] > PLAY_BREAK:
            s.update(start=now, check=None)  # (back from a break: clearly a person)
        s["last"] = now
        check = s["check"]
        if check and check["shown"] is None and now - check["created"] > CHECK_UNSEEN:
            await self.penalize(uid, "kept playing without answering \"Are you still here?\"")
            return "Your last 6 hours of earnings were taken back: the game asked if you were still there."
        if not check and now - s["start"] >= PLAY_LIMIT:
            code = secrets.randbelow(900) + 100
            choices = {code}
            while len(choices) < 4:
                choices.add(secrets.randbelow(900) + 100)
            s["check"] = {"code": code, "choices": secrets.SystemRandom().sample(sorted(choices), 4), "created": now,
                          "shown": None}
            await self.notify(uid, {"t": "presence"})
            check = s["check"]
        if check:
            return "Answer \"Are you still here?\" to keep earning."
        return None

    async def presence(self, request: web.Request) -> web.Response:
        """Is there an "Are you still here?" for this player to answer? (Games ask while playing.)"""
        user = self.account(request, "Log in.")
        s = self.sessions.get(user["id"])
        check = s and s["check"]
        if not check:
            return web.json_response({"check": None})
        now = asyncio.get_running_loop().time()
        if check["shown"] is None:
            check["shown"] = now
        left = max(0, CHECK_SECONDS - (now - check["shown"]))
        return web.json_response({"check": {"code": check["code"], "choices": check["choices"], "seconds": round(left, 1)}})

    async def presence_answer(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in.")
        s = self.sessions.get(user["id"])
        check = s and s["check"]
        if not check:
            return web.json_response({"ok": True})
        try:
            answer = int((await self.body(request)).get("answer"))
        except (TypeError, ValueError):
            answer = None
        if answer != check["code"]:
            return web.json_response({"ok": False, "message": "That's not the one. Try again!"})
        now = asyncio.get_running_loop().time()
        s.update(start=now, last=now, check=None)  # (a person: the clock starts again)
        return web.json_response({"ok": True})

    async def sweep_presence(self) -> None:
        """Checks the game showed and nobody answered in time: take the earnings back."""
        now = asyncio.get_running_loop().time()
        for uid, s in list(self.sessions.items()):
            check = s["check"]
            if check and check["shown"] is not None and now - check["shown"] > CHECK_SECONDS + CHECK_GRACE:
                await self.penalize(uid, "didn't answer \"Are you still here?\"")

    async def penalize(self, uid: int, why: str) -> None:
        """Take back the last 6 hours of earnings (not trades or sales between players), and kick."""
        db = self.db
        since = (datetime.now(timezone.utc) - timedelta(hours=PENALTY_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        earned = db.db.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ? AND amount > 0 AND created >= ? "
                               "AND reason NOT LIKE 'trade:%' AND reason NOT LIKE 'market:%' AND reason NOT LIKE 'jackpot%' "
                               "AND reason NOT LIKE 'salary%' AND reason NOT LIKE 'bank:%' AND reason NOT LIKE 'casino:%' "
                               "AND reason NOT LIKE 'test%'", (uid, since)).fetchone()[0]
        xp = db.db.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ? AND amount > 0 AND created >= ? "
                           "AND (reason = 'round' OR reason LIKE 'versus %' OR reason LIKE 'story:%')", (uid, since)).fetchone()[0]
        if earned:
            db.add_points(uid, -earned, f"anti-macro: the last {PENALTY_HOURS} hours of earnings taken back")
        if xp:
            db.pass_row(uid)
            db.db.execute("UPDATE battlepass SET xp = MAX(0, xp - ?) WHERE user_id = ? AND week = ?",
                          (xp, uid, db.current_week()))
            db.db.commit()
        now = asyncio.get_running_loop().time()
        self.sessions[uid] = {"start": now, "last": now, "check": None}
        print(f"opensnake: anti-macro: user {uid} {why}; took back {earned} points", flush=True)
        message = (f"You didn't answer \"Are you still here?\", so the last {PENALTY_HOURS} hours of snake points "
                   f"({earned:,}) were taken back.")
        for p in list(self.connected.get(uid, ())):
            await self.leave(p)
            try:
                await p.ws.send_str(json.dumps({"t": "kicked", "message": message, "taken": earned}))
                await p.ws.close()
            except (ConnectionError, RuntimeError):
                pass

    # -- boss duels played on the player's own computer

    async def duel_start(self, request: web.Request) -> web.Response:
        """Start a boss duel the game plays itself: the seed it must use (one go each)."""
        user = self.account(request, "Log in to fight the bosses.")
        try:
            num = int((await self.body(request)).get("boss"))
        except (TypeError, ValueError):
            num = 0
        boss = story.BOSS_BY_NUM.get(num)
        if not boss:
            return self.error("No such boss.")
        if not story.unlocked(f"boss-{num}", self.db.story_stars(user["id"])):
            return self.error("Finish this chapter's ten levels first.")
        now = asyncio.get_running_loop().time()
        self.duel_starts = {k: v for k, v in self.duel_starts.items() if now - v[3] < 3600}
        token = secrets.token_hex(12)
        seed = secrets.randbelow(2 ** 31)
        self.duel_starts[token] = (user["id"], num, seed, now)
        return web.json_response({"token": token, "seed": seed, "boss": num})

    async def duel_finish(self, request: web.Request) -> web.Response:
        """A duel the game played: replay it, and pay a win."""
        user = self.account(request, "Log in to fight the bosses.")
        uid = user["id"]
        body = await self.body(request)
        start = self.duel_starts.pop(str(body.get("token", "")), None)
        if not start or start[0] != uid:
            return self.error("That duel wasn't started here (or was already finished).")
        _uid, num, seed, started = start
        boss = story.BOSS_BY_NUM[num]
        now = asyncio.get_running_loop().time()
        try:
            d, least_ms = await asyncio.get_running_loop().run_in_executor(
                None, replay_duel, boss, seed, body.get("inputs") or [], 40_000)
        except (TypeError, ValueError) as e:
            return self.error(f"The server couldn't check that duel ({e}).")
        you, them = d.sides[YOU], d.sides[BOSS]
        out = {"boss": num, "won": d.over and d.winner == YOU, "seconds": round(d.tick / d.per_second, 1),
               "best_chain": you.best_chain, "sent": you.sent, "boss_sent": them.sent, "ticks": d.tick}
        if not d.over:
            return web.json_response({**out, "won": False, "message": "The replay of that duel doesn't end."})
        if out["won"]:
            # (it takes real time to play: a duel finished faster than that wasn't played)
            if now - started < least_ms / 1000 * 0.85 + 2.0:
                return web.json_response({**out, "won": False, "message": "That duel finished faster than it could be played."})
            blocked = await self.note_play(uid)
            if blocked:
                return web.json_response({**out, "message": blocked, "won": True, "paid": False})
            out.update(self.db.story_boss_won(uid, boss))
        else:
            await self.note_play(uid)
        return web.json_response(out)

    def equipped_skin(self, p: "Player") -> str:
        """The skin a player has on ("" for none, or a bot), so everyone sees it in matches."""
        if p.user_id is None:
            return ""
        row = self.db.user_by_id(p.user_id)
        return (row["skin"] or "") if row else ""

    # -- one account earning per network

    @staticmethod
    def client_ip(request: web.Request) -> str | None:
        """The player's address. Behind the site's own reverse proxy (on this machine) that's
        the address it adds to X-Forwarded-For; otherwise the connection's own."""
        remote = request.remote or ""
        if remote in ("127.0.0.1", "::1", "localhost"):
            fwd = request.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[-1].strip() or remote
        return remote or None

    def earn_blocked(self, ip: str | None, user_id: int) -> str | None:
        """Why this account can't earn from playing right now (another account on its network is), or None."""
        if not ip:
            return None
        other = self.ip_earner.get(ip)
        now = asyncio.get_running_loop().time()
        if other and other[0] != user_id and now - other[1] < IP_EARN_WINDOW:
            mins = max(1, round((IP_EARN_WINDOW - (now - other[1])) / 60))
            return (f"Another account on your network is earning snake points right now. Only one account per "
                    f"network can earn at a time (try again in about {mins} min).")
        return None

    def earned_on(self, ip: str | None, user_id: int) -> None:
        if ip:
            self.ip_earner[ip] = (user_id, asyncio.get_running_loop().time())

    # -- community categories
    async def categories(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        q = request.query
        return web.json_response({"categories": self.db.community(q.get("q", "").strip()[:40], sort=q.get("sort", "top"),
                                                                   me=me["id"] if me else None)})

    async def vote_category(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to upvote categories.")
        data = await self.body(request)
        try:
            result = self.db.vote_category(str(data.get("id", "")), user["id"], data.get("up", True) is not False)
        except LookupError as e:
            return self.error(str(e), 404)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(result)

    # -- the community leaderboard
    async def rankings(self, request: web.Request) -> web.Response:
        """The top 100, plus your own place if you're logged in and further down."""
        ranked = self.db.rankings()
        me = self.db.user_for(self.token(request))
        mine = next((p for p in ranked if me and p["name"].lower() == me["name"].lower()), None)
        return web.json_response({"players": ranked[:100], "me": mine, "total": len(ranked),
                                  "parts": [{"key": k, "label": label, "most": most}
                                            for k, label, most in cos.SCORE_PARTS]})

    # -- messages
    async def chats(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to see your messages.")
        chats = []
        for c in self.db.chats(user["id"]):
            row = self.db.user_by_id(c["user"])
            chats.append({**self.summary(row), "last": c["last"], "unread": c["unread"]})
        return web.json_response({"chats": chats, "unread": sum(c["unread"] for c in chats)})

    async def conversation(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to see your messages.")
        other = self.db.user_row(request.match_info["name"])
        if not other:
            return self.error("No player with that name.", 404)
        try:
            before = int(request.query["before"]) if "before" in request.query else None
        except ValueError:
            before = None
        return web.json_response({"messages": self.db.conversation(user["id"], other["id"], before)})

    async def send_message(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to send messages.")
        data = await self.body(request)
        other = self.db.user_row(str(data.get("to", "")))
        if not other:
            return self.error("No player with that name.", 404)
        now = asyncio.get_running_loop().time()
        if now - self.last_message.get(user["id"], -1e9) < MESSAGE_GAP:
            return self.error("Slow down a little.", 429)
        try:
            msg = self.db.send_message(user["id"], other["id"], data.get("body"))
        except PermissionError as e:
            return self.error(str(e), 403)
        except ValueError as e:
            return self.error(str(e))
        self.last_message[user["id"]] = now
        live = {"t": "dm", **msg}
        await self.notify(other["id"], live)
        await self.notify(user["id"], live)  # your other windows see it too
        return web.json_response(msg)

    async def rename_category(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to rename categories.")
        data = await self.body(request)
        try:
            name = self.db.rename_category(str(data.get("id", "")), user["id"], data.get("name"))
        except LookupError as e:
            return self.error(str(e), 404)
        except PermissionError as e:
            return self.error(str(e), 403)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({"id": data.get("id"), "name": name})

    async def share_category(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to share categories.")
        definition = (await self.body(request)).get("def")
        try:
            cid, new = self.db.share_category(definition if isinstance(definition, dict) else {}, user["id"])
        except (KeyError, TypeError, ValueError) as e:
            return self.error(f"Can't share that category: {str(e).strip(chr(39))}")
        row = self.db.db.execute("SELECT categories.name, users.name AS creator FROM categories "
                                 "JOIN users ON users.id = categories.creator WHERE categories.id = ?", (cid,)).fetchone()
        return web.json_response({"id": cid, "new": new, "name": row["name"], "creator": row["creator"]})

    # -- banking

    async def bank_status(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to access the bank.")
        return web.json_response(self.db.bank_info(user["id"]))

    async def bank_deposit(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to deposit snake points.")
        data = await self.body(request)
        try:
            res = self.db.bank_deposit(user["id"], data.get("amount"), str(data.get("account", "savings")))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def bank_withdraw(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to withdraw snake points.")
        data = await self.body(request)
        try:
            res = self.db.bank_withdraw(user["id"], data.get("amount"), str(data.get("account", "savings")))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def bank_loan_apply(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to apply for a loan.")
        data = await self.body(request)
        try:
            res = self.db.bank_apply_loan(user["id"], data.get("amount"), data.get("term_days", 3))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def bank_loan_repay(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to repay a loan.")
        data = await self.body(request)
        try:
            res = self.db.bank_repay_loan(user["id"], data.get("loan_id"), data.get("amount"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def bank_events(self, request: web.Request) -> web.Response:
        return web.json_response({"events": self.db.bank_events(20), "insured_cap": bank.INSURED_CAP})

    async def bank_insurance_buy(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to buy vault insurance.")
        data = await self.body(request)
        try:
            res = self.db.bank_buy_insurance(user["id"], str(data.get("tier", "")))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def bank_market(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        return web.json_response(self.db.bank_stock_market(me["id"] if me else None))

    async def bank_stocks_buy(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to buy shares on the Snake Exchange.")
        data = await self.body(request)
        try:
            res = self.db.bank_buy_stock(user["id"], str(data.get("symbol", "")), data.get("shares"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def bank_stocks_sell(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to sell shares on the Snake Exchange.")
        data = await self.body(request)
        try:
            res = self.db.bank_sell_stock(user["id"], str(data.get("symbol", "")), data.get("shares"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    # -- scratch-style game studio

    async def studio_templates(self, request: web.Request) -> web.Response:
        return web.json_response({"templates": studio.TEMPLATES, "tags": list(studio.VALID_TAGS),
                                  "themes": list(studio.VALID_THEMES)})

    async def studio_list(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        q = request.query.get("q", "")
        sort = request.query.get("sort", "popular")
        tag = request.query.get("tag", "")
        mine = request.query.get("mine", "") in ("1", "true", "yes")
        if mine and not me:
            return self.error("Log in to see your games.", 401)
        games = self.db.list_studio_games(q, sort, tag, mine=mine, me=me["id"] if me else None)
        return web.json_response({"games": games})

    async def studio_get(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        try:
            game = self.db.get_studio_game(request.match_info["id"], me=me["id"] if me else None)
        except LookupError as e:
            return self.error(str(e), 404)
        except PermissionError as e:
            return self.error(str(e), 403)
        return web.json_response(game)

    async def studio_create(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to save or publish Studio games.")
        data = await self.body(request)
        try:
            game = self.db.create_studio_game(user["id"], data)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(game)

    async def studio_update(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to edit Studio games.")
        data = await self.body(request)
        try:
            game = self.db.update_studio_game(user["id"], request.match_info["id"], data)
        except LookupError as e:
            return self.error(str(e), 404)
        except PermissionError as e:
            return self.error(str(e), 403)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(game)

    async def studio_delete(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to delete Studio games.")
        try:
            self.db.delete_studio_game(user["id"], request.match_info["id"])
        except LookupError as e:
            return self.error(str(e), 404)
        except PermissionError as e:
            return self.error(str(e), 403)
        return web.json_response({"ok": True})

    async def studio_like(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to like games.")
        try:
            res = self.db.toggle_studio_like(user["id"], request.match_info["id"])
        except LookupError as e:
            return self.error(str(e), 404)
        return web.json_response(res)

    async def studio_remix(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to remix games.")
        try:
            game = self.db.remix_studio_game(user["id"], request.match_info["id"])
        except LookupError as e:
            return self.error(str(e), 404)
        except PermissionError as e:
            return self.error(str(e), 403)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(game)

    async def studio_play(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        data = await self.body(request)
        try:
            res = self.db.record_studio_play(
                request.match_info["id"], me["id"] if me else None,
                data.get("score", 0), bool(data.get("won", False)), data.get("duration_ms", 0),
            )
        except LookupError as e:
            return self.error(str(e), 404)
        return web.json_response(res)

    # -- casino (solo games, multi-asset wagering, & multiplayer card lobbies)

    async def _notify_casino_lobby(self, lobby_id: str) -> None:
        for uid in self.db.casino.lobby_member_ids(lobby_id):
            await self.notify(uid, {"t": "casino_lobby", "lobby_id": lobby_id.upper()})

    async def casino_overview(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        return web.json_response(self.db.casino.overview(me["id"] if me else None))

    async def casino_slots_spin(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Snake Slots.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        try:
            res = self.db.casino.play_slots(user["id"], wager)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_roulette_spin(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Roulette.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        try:
            res = self.db.casino.play_roulette(user["id"], wager, data.get("bet_type", "red"), data.get("number"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_plinko_drop(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Serpent Plinko.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        try:
            res = self.db.casino.play_plinko(user["id"], wager, data.get("rows", 8), data.get("risk", "med"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_mines_start(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Venom Mines.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        try:
            res = self.db.casino.mines_start(user["id"], wager, data.get("mines", 3))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_mines_reveal(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Venom Mines.")
        data = await self.body(request)
        try:
            res = self.db.casino.mines_reveal(user["id"], data.get("tile"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_mines_cashout(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to cash out Venom Mines.")
        try:
            res = self.db.casino.mines_cashout(user["id"])
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_crash_start(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Snake Crash.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        try:
            res = self.db.casino.crash_start(user["id"], wager, data.get("auto_cashout"))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_crash_status(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to check Snake Crash.")
        return web.json_response(self.db.casino.crash_status(user["id"]))

    async def casino_crash_cashout(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to cash out Snake Crash.")
        try:
            res = self.db.casino.crash_cashout(user["id"])
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_bj_start(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Blackjack.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        try:
            res = self.db.casino.bj_start(user["id"], wager)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_bj_action(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play Blackjack.")
        data = await self.body(request)
        try:
            res = self.db.casino.bj_action(user["id"], str(data.get("action", "")))
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_lobbies_list(self, request: web.Request) -> web.Response:
        return web.json_response({"lobbies": self.db.casino.list_lobbies()})

    async def casino_lobbies_create(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to open a casino table.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else None
        try:
            res = self.db.casino.create_lobby(
                user["id"],
                data.get("game", "poker"),
                data.get("name", ""),
                data.get("min_bet", 100),
                data.get("max_players", 6),
                data.get("bots", 2),
                bool(data.get("private", False)),
                wager,
            )
        except ValueError as e:
            return self.error(str(e))
        return web.json_response(res)

    async def casino_lobby_get(self, request: web.Request) -> web.Response:
        me = self.db.user_for(self.token(request))
        try:
            res = self.db.casino.lobby_view(request.match_info["id"], me["id"] if me else None)
        except LookupError as e:
            return self.error(str(e), 404)
        return web.json_response(res)

    async def casino_lobby_join(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to join a casino table.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else None
        lid = request.match_info["id"]
        try:
            res = self.db.casino.join_lobby(user["id"], lid, wager)
        except LookupError as e:
            return self.error(str(e), 404)
        except ValueError as e:
            return self.error(str(e))
        await self._notify_casino_lobby(lid)
        return web.json_response(res)

    async def casino_lobby_bet(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to place a table bet.")
        data = await self.body(request)
        wager = data.get("wager") if isinstance(data.get("wager"), dict) else data
        lid = request.match_info["id"]
        try:
            res = self.db.casino.lobby_bet(user["id"], lid, wager)
        except LookupError as e:
            return self.error(str(e), 404)
        except ValueError as e:
            return self.error(str(e))
        await self._notify_casino_lobby(lid)
        return web.json_response(res)

    async def casino_lobby_start(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to deal the hand.")
        lid = request.match_info["id"]
        try:
            res = self.db.casino.start_lobby_hand(user["id"], lid)
        except LookupError as e:
            return self.error(str(e), 404)
        except ValueError as e:
            return self.error(str(e))
        await self._notify_casino_lobby(lid)
        return web.json_response(res)

    async def casino_lobby_action(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to play at this table.")
        data = await self.body(request)
        lid = request.match_info["id"]
        try:
            res = self.db.casino.lobby_action(user["id"], lid, str(data.get("action", "")), data.get("amount", 0))
        except LookupError as e:
            return self.error(str(e), 404)
        except ValueError as e:
            return self.error(str(e))
        await self._notify_casino_lobby(lid)
        return web.json_response(res)

    async def casino_lobby_leave(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to leave a table.")
        lid = request.match_info["id"]
        res = self.db.casino.leave_lobby(user["id"], lid)
        await self._notify_casino_lobby(lid)
        return web.json_response(res)

    # -- world records
    async def records(self, request: web.Request) -> web.Response:
        return web.json_response({"site": request.host, "updated": now_iso(), "records": self.db.records()})

    async def leaderboard(self, request: web.Request) -> web.Response:
        return web.json_response({"category": request.match_info["category"],
                                  "entries": self.db.leaderboard(request.match_info["category"])})

    async def submit_run(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to submit runs.")
        run = await self.body(request)
        category = str(run.get("category", ""))
        if not category.startswith((CUSTOM_PREFIX, WEEKLY_PREFIX)) and category not in CATEGORY_BY_ID:
            return self.error("Unknown category.")
        try:
            weekly = find_category(category, run).weekly if category.startswith(WEEKLY_PREFIX) else ""
            # (weekly speedruns are made from the week's name: no getting a head start on later weeks)
            if weekly and week_start(weekly) > week_start(self.db.current_week()):
                return self.error("That week hasn't started yet.")
        except (KeyError, ValueError):
            return self.error("Unknown category.")
        # Only built-in modes count online: mod modes (or anything else) can't set records.
        definition = run.get("category_def") if isinstance(run.get("category_def"), dict) else {}
        modes = definition.get("modes", [])
        if not isinstance(modes, list) or any(m not in BUILTIN_MODE_IDS for m in modes):
            return self.error("Runs using mods or unknown modes can't be submitted.")
        if not isinstance(run.get("time_ms"), int) or isinstance(run.get("time_ms"), bool):
            return self.error("The run has no time.")  # (verify() only limits the replay by the claimed time)
        # Replaying can take a moment for long runs; keep the server responsive meanwhile.
        ok, message = await asyncio.get_running_loop().run_in_executor(None, verify, run)
        if not ok:
            return web.json_response({"valid": False, "message": message})
        time_ms = int(run["time_ms"])
        name = user["name"].lower()

        def place() -> int | None:
            board = self.db.leaderboard(category, 1000)
            return next((i + 1 for i, e in enumerate(board) if e["player"].lower() == name), None)
        before, rank_before = self.db.best_for(user["id"], category), place()
        self.db.add_run(user["id"], category, time_ms, run)
        rank = place()
        pb = before is None or time_ms < before
        wr = rank == 1 and rank_before != 1
        earned = 0
        # Built-in categories, and this week's weekly ones, pay: moving up the leaderboard
        # (100,000 for 1st, half that for 2nd...) and a real personal best. Community
        # categories keep their records but pay nothing (anyone could make one to farm).
        if category in CATEGORY_BY_ID or (weekly and weekly == self.db.current_week()):
            if rank and (rank_before is None or rank < rank_before):
                earned += cos.placement_points(rank)
            if before is None or time_ms <= before * (1 - cos.PR_MIN_GAIN):
                earned += cos.PR_REWARD
            if earned:
                self.db.add_points(user["id"], earned, f"place {rank} in {category}")
            self.db.add_xp(user["id"], (cos.XP_WEEKLY if weekly else cos.XP_SPEEDRUN) + (cos.XP_PB if pb else 0))
            self.db.progress(user["id"], "speedruns")
            if weekly:
                self.db.progress(user["id"], "weekly")
            if pb and before is not None:  # (a first finish isn't a new best)
                self.db.progress(user["id"], "pbs")
            if category in CATEGORY_BY_ID:
                self.db.settle_wr_holds()
        elif definition and not weekly:
            try:  # the first person to submit a run in a custom category is its creator
                self.db.share_category(definition, user["id"])
            except (KeyError, TypeError, ValueError):
                pass
        return web.json_response({
            "valid": True, "message": message, "time_ms": time_ms, "rank": rank, "rank_before": rank_before,
            "pb": pb, "wr": wr, "earned": earned, "points": self.db.points(user["id"])})

    # -- weekly speedruns and the battle pass
    async def weekly(self, request: web.Request) -> web.Response:
        week = self.db.current_week()
        records = self.db.records()
        cats = []
        for c in weekly_categories(week):
            players = self.db.db.execute("SELECT COUNT(DISTINCT user_id) FROM runs WHERE category = ?",
                                         (c.id,)).fetchone()[0]
            cats.append({"id": c.id, "name": c.name, "desc": c.desc, "players": players, "wr": records.get(c.id),
                         "def": category_def(c)})  # (the rules, for games that don't make them themselves)
        return web.json_response({"week": week, "left": time_left(week), "categories": cats})

    async def battlepass(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to see the battle pass.")
        return web.json_response(self.db.pass_info(user["id"]))

    async def buy_pass(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to buy the battle pass.")
        try:
            balance = self.db.buy_pass(user["id"])
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({**self.db.pass_info(user["id"]), "points": balance})

    async def claim_pass(self, request: web.Request) -> web.Response:
        user = self.account(request, "Log in to claim rewards.")
        try:
            level = int((await self.body(request)).get("level", 0))
        except (TypeError, ValueError):
            return self.error("Expected a level.")
        try:
            result = self.db.claim_pass(user["id"], level)
        except ValueError as e:
            return self.error(str(e))
        return web.json_response({**result, "pass": self.db.pass_info(user["id"]),
                                  "points": self.db.points(user["id"])})

    # -- versus multiplayer
    async def matches(self, request: web.Request) -> web.Response:
        """Public matches that can be joined, optionally searched by name, host or code.

        Every word of ?q= has to appear in one of those (ignoring case)."""
        words = request.query.get("q", "").lower().split()[:8]
        found = []
        for room in self.rooms.values():
            if not (room.public and room.open):
                continue
            text = f"{room.name} {room.host.name} {room.code}".lower()
            if all(w in text for w in words):
                found.append(room)
        found.sort(key=lambda r: (-len(r.players), r.name.lower()))  # busiest first
        return web.json_response({"total": len(found), "matches": [r.listing() for r in found[:MAX_LISTED]]})

    def new_code(self) -> str:
        while True:
            code = "".join(random.choice(CODE_LETTERS) for _ in range(4))
            if code not in self.rooms:
                return code

    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, compress=False)  # (no compression: every move goes out at once)
        await ws.prepare(request)
        # (newer games log in with an "auth" message instead of ?token=, which ends up in web server logs)
        user = self.db.user_for(request.query.get("token"))
        guest = re.sub(r"[^A-Za-z0-9_ -]", "", request.query.get("name", ""))[:16].strip()
        name = user["name"] if user else (guest or f"Guest{random.randint(100, 999)}")
        player = Player(ws, self.new_pid(), name, None)
        player.ip = self.client_ip(request)
        if user:
            self.sign_in(player, user)
        await ws.send_str(json.dumps({"t": "welcome", "id": player.id, "name": player.name, "account": bool(user)}))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    await self.on_message(player, data)
        finally:
            await self.leave(player)
            if player.user_id is not None:
                conns = self.connected.get(player.user_id, set())
                conns.discard(player)
                if not conns:
                    self.connected.pop(player.user_id, None)
        return ws

    def sign_in(self, player: Player, user: sqlite3.Row) -> None:
        row = self.db.user_by_id(user["id"])
        player.user_id, player.name = user["id"], user["name"]
        player.rank, player.avatar = cos.rank_for(row["rp"])[1], row["avatar"] or cos.DEFAULT_AVATAR
        self.connected.setdefault(user["id"], set()).add(player)

    async def on_message(self, p: Player, m: dict) -> None:
        t = m.get("t")
        room = p.room
        err = None
        if t == "auth":  # log this connection in (only before joining a match)
            user = self.db.user_for(str(m.get("token", "")))
            if user and p.user_id is None and not room:
                self.sign_in(p, user)
            await p.ws.send_str(json.dumps({"t": "welcome", "id": p.id, "name": p.name,
                                            "account": p.user_id is not None}))
            return
        if t == "ping":  # lets players see their round-trip time
            await p.ws.send_str(json.dumps({"t": "pong", "at": m.get("at")}))
            return
        board = room.board(p) if room and t == "input" else None
        if t == "input" and board is not None:
            g, d = board, m.get("d")
            own = 0 if g is not room.game else p.snake  # (in a battle or duel, your board has just you)
            if d in DIRS and p.snake >= 0:
                # "step": the move the player's game aimed this turn at (allowing for their
                # ping). Hold it until then; if it's late anyway, apply it there when fair.
                step = m.get("step")
                if not isinstance(step, int) or step == g.tick + 1:
                    g.input_for(own, d)
                elif step > g.tick + 1:
                    if step <= g.tick + 4 and len(room.scheduled) < 40:  # (no far-future or flood)
                        room.scheduled.append((step, p.snake, d))
                elif not (g.tick - step + 1 <= MAX_LATE_MOVES and g.retro_turn(own, d, g.tick - step + 1)):
                    g.input_for(own, d)
            return
        if t == "input":
            return
        if t == "duel":  # story mode: fight a boss
            await self.leave(p)
            boss = story.BOSS_BY_NUM.get(m.get("boss")) if isinstance(m.get("boss"), int) else None
            if p.user_id is None:
                err = "Log in to fight the bosses."
            elif not boss:
                err = "No such boss."
            elif not story.unlocked(f"boss-{boss.num}", self.db.story_stars(p.user_id)):
                err = "Finish this chapter's ten levels first."
            else:
                duel = DuelRoom(self, p, boss)
                duel.task = asyncio.create_task(duel.run())
                return
            await p.ws.send_str(json.dumps({"t": "error", "msg": err}))
            return
        if isinstance(room, DuelRoom) and t not in ("leave", "host", "join"):
            return  # (nothing else to do in a duel)
        if t == "host":
            await self.leave(p)
            room = Room(self, self.new_code(), p)
            room.update_settings(m.get("settings") or {})
            room.set_details(m)
            self.rooms[room.code] = room
            room.add(p)
            for b in (m.get("bots") or [])[:2 * MAX_TEAM - 1] if isinstance(m.get("bots"), list) else []:
                if isinstance(b, dict):
                    room.add_bot(b.get("team"), b.get("level", "normal"))
        elif t == "join":
            await self.leave(p)
            room = self.rooms.get(str(m.get("code", "")).strip().upper())
            if not room:
                err = "No match with that code."
            elif room.state != "lobby":
                err = "That match has already started."
            elif len(room.players) >= room.capacity:
                err = "That match is full."
            else:
                room.add(p)
        elif t == "leave":
            await self.leave(p)
            room = None
        elif t == "hello":  # just connecting (shows you as online to friends)
            return
        elif not room:
            err = "You're not in a match."
        elif t == "team":
            err = room.set_team(p, m.get("team"))
        elif t == "settings":
            if p is not room.host:
                err = "Only the host can change settings."
            elif room.state != "lobby":
                err = "Settings can only change in the lobby."
            else:
                room.update_settings(m.get("settings") or {})
        elif t == "invite":
            err = await self.invite(p, room, str(m.get("name", "")))
            if not err:
                await p.ws.send_str(json.dumps({"t": "invited", "name": m.get("name")}))
                return
        elif t in ("add_bot", "remove_bot"):
            if p is not room.host:
                err = "Only the host can add or remove bots."
            elif t == "add_bot":
                err = room.add_bot(m.get("team"), m.get("level", "normal"))
            else:
                err = room.remove_bot(m.get("id"))
        elif t == "details":
            if p is not room.host:
                err = "Only the host can rename the match or make it public."
            else:
                room.set_details(m)
        elif t == "start":
            err = "Only the host can start." if p is not room.host else room.start()
        elif t == "rematch":
            if p is room.host and room.state == "over":
                room.state = "lobby"
                room.game = None
                room.battle = None
        if err:
            await p.ws.send_str(json.dumps({"t": "error", "msg": err}))
        if room and room.code in self.rooms:
            await room.broadcast(room.info())

    async def invite(self, p: Player, room: Room, name: str) -> str | None:
        """Invite a friend to your match: it pops up wherever they are in the game."""
        if p.user_id is None:
            return "Log in to invite friends."
        friend = self.db.user_row(name)
        if not friend or self.db.friendship(p.user_id, friend["id"]) != "friends":
            return "You can only invite your friends."
        if room.state != "lobby":
            return "Invites can only be sent from the lobby."
        sent = await self.notify(friend["id"], {"t": "invite", "from": p.name, "code": room.code, "match": room.name})
        return None if sent else f"{friend['name']} isn't online."

    async def leave(self, p: Player) -> None:
        room = p.room
        if not room:
            return
        room.remove(p)
        if not room.humans:  # bots don't keep a match going on their own
            self.rooms.pop(room.code, None)
            if room.task:
                room.task.cancel()
        else:
            await room.broadcast(room.info())


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="opensnake-server", description="OpenSnake server: accounts, records, "
                                     "versus and the website's web clients")
    parser.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="folder for accounts and records")
    parser.add_argument("--clients", type=Path, default=DEFAULT_CLIENTS,
                        help="folder of web clients, one folder each, served at /<folder>/ (default: "
                             "web-support/clients)")
    parser.add_argument("--default-client", help="the client served at / (default: crustacean, if there)")
    parser.add_argument("--restart-week", action="store_true",
                        help="start this week over (new weekly speedruns, a fresh battle pass), then exit")
    parser.add_argument("--salary", nargs=3, metavar=("PLAYER", "POINTS", "DAYS"),
                        help="pay PLAYER POINTS snake points every DAYS days, starting now (POINTS 0 stops it); "
                             "salaries don't count on the leaderboard. Then exit")
    args = parser.parse_args(argv)
    if args.salary:
        db = Database(args.data / "opensnake.db")
        name, points, days = args.salary
        try:
            print(db.set_salary(name, int(points), float(days)))
        except (LookupError, ValueError) as e:
            parser.error(str(e))
        finally:
            db.close()
        return
    if args.restart_week:
        db = Database(args.data / "opensnake.db")
        print(f"This week is now {db.restart_week()}: new weekly speedruns and a fresh battle pass until Monday.")
        db.close()
        return
    try:
        server = Server(args.data, args.clients, args.default_client)
    except ValueError as e:
        parser.error(str(e))
    print(f"OpenSnake server {__version__}")
    print(f"  data:     {args.data}")
    if server.clients:
        for name in server.clients:
            print(f"  client:   {name} at {'/' if name == server.default_client else f'/{name}/'}")
    else:
        print(f"  clients:  none in {args.clients} (API only; see web-support/README.md)")
    print(f"  http://localhost:{args.port}/   (Ctrl+C to stop)", flush=True)
    web.run_app(server.app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
