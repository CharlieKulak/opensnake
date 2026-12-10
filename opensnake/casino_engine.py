"""OpenSnake Casino Engine: multi-asset escrow, solo games, and multiplayer card lobbies.

Handles SP, Standard Savings, tradeable skins/packs, and bank stock share wagers
atomically against SQLite, with zero asset duplication and full server authority.
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timezone
from typing import Any

from . import bank, casino, cosmetics as cos


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CasinoEngine:
    """Attached to Database (for solo/asset methods) and Server (for live multiplayer lobbies)."""

    def __init__(self, db) -> None:
        self.db = db
        self.lobbies: dict[str, dict[str, Any]] = {}
        self._refund_orphaned_escrows()

    # ---- startup crash-safety recovery -----------------------------------------------

    def _refund_orphaned_escrows(self) -> None:
        """If the server restarted while a multiplayer lobby had escrowed assets, return them safely."""
        rows = self.db.db.execute(
            "SELECT id, user_id, bundle_json FROM casino_lobby_escrow WHERE settled = 0"
        ).fetchall()
        if not rows:
            return
        now_str = _now_iso()
        with self.db.db:
            for r in rows:
                try:
                    b = json.loads(r["bundle_json"])
                except Exception:
                    continue
                self._return_bundle_tx(r["user_id"], b, "casino: lobby refund (server restart)", now_str)
                self.db.db.execute(
                    "UPDATE casino_lobby_escrow SET settled = 1 WHERE id = ?", (r["id"],)
                )

    def _record_escrow_tx(self, lobby_id: str, user_id: int, bundle: dict) -> int:
        cur = self.db.db.execute(
            "INSERT INTO casino_lobby_escrow (lobby_id, user_id, bundle_json, settled, created) VALUES (?, ?, ?, 0, ?)",
            (lobby_id, user_id, json.dumps(bundle), _now_iso()),
        )
        return int(cur.lastrowid)

    def _mark_escrows_settled_tx(self, lobby_id: str, user_id: int) -> None:
        self.db.db.execute(
            "UPDATE casino_lobby_escrow SET settled = 1 WHERE lobby_id = ? AND user_id = ? AND settled = 0",
            (lobby_id, user_id),
        )

    # ---- multi-asset wager parsing, appraisal & atomic escrow ------------------------

    def player_assets(self, user_id: int) -> dict:
        """All bettable assets a player currently holds (wallet, savings, tradeable items, stocks)."""
        now = datetime.now(timezone.utc)
        self.db._settle_bank_interest(user_id, now)
        brow = self.db.db.execute(
            "SELECT savings, high_yield FROM bank_accounts WHERE user_id = ?", (user_id,)
        ).fetchone()
        savings = int(brow["savings"]) if brow else 0
        wallet = self.db.points(user_id)

        counts = self.db.tradeable_counts(user_id)
        items = [
            {
                "id": it,
                "qty": qty,
                "value": cos.item_value(it),
                "rarity": cos.item_rarity(it) or "common",
            }
            for it, qty in sorted(counts.items(), key=lambda kv: (-cos.item_value(kv[0]), kv[0]))
        ]

        prices = self.db.tick_stock_market(now)
        holdings = self.db.db.execute(
            "SELECT symbol, shares, avg_cost FROM bank_holdings WHERE user_id = ? AND shares > 0",
            (user_id,),
        ).fetchall()
        stocks = []
        for h in holdings:
            sym = h["symbol"]
            px = int(prices.get(sym, 100))
            sh = int(h["shares"])
            stocks.append({
                "symbol": sym,
                "shares": sh,
                "price": px,
                "value": sh * px,
                "avg_cost": round(float(h["avg_cost"]), 1),
            })

        return {
            "wallet": wallet,
            "savings": savings,
            "items": items,
            "stocks": stocks,
            "stock_prices": {k: int(v) for k, v in prices.items()},
        }

    def parse_and_escrow(
        self,
        user_id: int,
        wager: dict | None,
        reason: str,
        *,
        min_val: int = casino.MIN_BET,
        max_val: int = casino.MAX_BET,
        lobby_id: str | None = None,
    ) -> dict:
        """Validate ownership of SP, Savings, tradeable items, and stocks; escrow atomically."""
        if not isinstance(wager, dict):
            raise ValueError("Provide a wager.")

        # Support shorthand {"bet": 500} or full {"points": 500, "savings": 0, "items": [...], "stocks": {...}}
        raw_pts = wager.get("points", wager.get("bet", 0))
        raw_sav = wager.get("savings", 0)
        raw_items = wager.get("items") or []
        raw_stocks = wager.get("stocks") or {}

        try:
            pts = int(raw_pts or 0)
            sav = int(raw_sav or 0)
        except (TypeError, ValueError):
            raise ValueError("Points and savings wager must be whole numbers.") from None
        if pts < 0 or sav < 0:
            raise ValueError("Wager amounts can't be negative.")

        if not isinstance(raw_items, list) or len(raw_items) > casino.MAX_WAGER_ITEMS:
            raise ValueError(f"You can bet up to {casino.MAX_WAGER_ITEMS} items at once.")
        items = [str(it) for it in raw_items if it]
        for it in items:
            if cos.item_rarity(it) is None:
                raise ValueError(f"Unknown item: {it}")
            if it in cos.UNTRADEABLE:
                raise ValueError("Ranked and gift skins can't be wagered.")

        if not isinstance(raw_stocks, dict):
            raise ValueError("Stocks wager must be a map of symbol -> shares.")
        stocks_req: dict[str, int] = {}
        for k, v in raw_stocks.items():
            sym = str(k or "").strip().upper()
            try:
                qty = int(v or 0)
            except (TypeError, ValueError):
                raise ValueError("Stock share count must be a whole number.") from None
            if qty <= 0:
                continue
            if sym not in bank.STOCK_BY_SYMBOL:
                raise ValueError(f"Unknown stock symbol: {sym}")
            stocks_req[sym] = stocks_req.get(sym, 0) + qty

        now = datetime.now(timezone.utc)
        self.db._settle_bank_interest(user_id, now)
        prices = self.db.tick_stock_market(now)

        # Verify balances & ownership
        if pts > 0 and self.db.points(user_id) < pts:
            raise ValueError("Not enough snake points in wallet.")
        if sav > 0:
            brow = self.db.db.execute(
                "SELECT savings FROM bank_accounts WHERE user_id = ?", (user_id,)
            ).fetchone()
            have_sav = int(brow["savings"]) if brow else 0
            if have_sav < sav:
                raise ValueError("Not enough snake points in Standard Savings.")

        need_items: dict[str, int] = {}
        for it in items:
            need_items[it] = need_items.get(it, 0) + 1
        if need_items:
            have_counts = self.db.counts(user_id)
            for it, cnt in need_items.items():
                if have_counts.get(it, 0) < cnt:
                    raise ValueError("You don't own enough copies of that item.")

        stocks_bundle: dict[str, dict[str, Any]] = {}
        stocks_val = 0
        for sym, qty in stocks_req.items():
            hrow = self.db.db.execute(
                "SELECT shares, avg_cost FROM bank_holdings WHERE user_id = ? AND symbol = ?",
                (user_id, sym),
            ).fetchone()
            have_sh = int(hrow["shares"]) if hrow else 0
            if have_sh < qty:
                raise ValueError(f"You only own {have_sh:,} shares of {sym}.")
            px = int(prices[sym])
            stocks_bundle[sym] = {
                "shares": qty,
                "price": px,
                "avg_cost": float(hrow["avg_cost"]) if hrow else float(px),
            }
            stocks_val += qty * px

        items_val = sum(cos.item_value(it) for it in items)
        total_value = pts + sav + items_val + stocks_val
        if total_value < min_val:
            raise ValueError(f"Minimum bet is {min_val:,} snake points of value.")
        if total_value > max_val:
            raise ValueError(f"Maximum bet is {max_val:,} snake points of value.")

        bundle = {
            "points": pts,
            "savings": sav,
            "items": list(items),
            "items_value": items_val,
            "stocks": stocks_bundle,
            "stocks_value": stocks_val,
            "total_value": total_value,
        }

        now_str = _now_iso()
        with self.db.db:
            if pts > 0:
                self.db.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (pts, user_id))
                self.db.db.execute(
                    "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                    (user_id, -pts, f"casino: {reason}", now_str),
                )
            if sav > 0:
                self.db.db.execute(
                    "UPDATE bank_accounts SET savings = savings - ? WHERE user_id = ?", (sav, user_id)
                )
                self.db._log_bank_tx(user_id, "casino_bet", -sav, f"Casino wager from Savings ({reason})", now_str)
            for it in items:
                self.db.take(user_id, it)
            for sym, info in stocks_bundle.items():
                qty = info["shares"]
                cur = self.db.db.execute(
                    "SELECT shares FROM bank_holdings WHERE user_id = ? AND symbol = ?", (user_id, sym)
                ).fetchone()
                rem = int(cur["shares"]) - qty
                if rem > 0:
                    self.db.db.execute(
                        "UPDATE bank_holdings SET shares = ? WHERE user_id = ? AND symbol = ?",
                        (rem, user_id, sym),
                    )
                else:
                    self.db.db.execute(
                        "DELETE FROM bank_holdings WHERE user_id = ? AND symbol = ?", (user_id, sym)
                    )
            if lobby_id is not None:
                self._record_escrow_tx(lobby_id, user_id, bundle)

        return bundle

    def _credit_stocks_tx(self, user_id: int, sym: str, qty: int, price: float) -> None:
        if qty <= 0:
            return
        row = self.db.db.execute(
            "SELECT shares, avg_cost FROM bank_holdings WHERE user_id = ? AND symbol = ?", (user_id, sym)
        ).fetchone()
        cur_sh = int(row["shares"]) if row else 0
        cur_avg = float(row["avg_cost"]) if row else 0.0
        new_sh = cur_sh + qty
        new_avg = ((cur_sh * cur_avg) + (qty * price)) / new_sh if new_sh > 0 else price
        self.db.db.execute(
            "INSERT INTO bank_holdings (user_id, symbol, shares, avg_cost) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id, symbol) DO UPDATE SET shares = excluded.shares, avg_cost = excluded.avg_cost",
            (user_id, sym, new_sh, new_avg),
        )

    def _return_bundle_tx(self, user_id: int, bundle: dict, reason: str, now_str: str) -> None:
        pts = int(bundle.get("points", 0))
        sav = int(bundle.get("savings", 0))
        if pts > 0:
            self.db.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (pts, user_id))
            self.db.db.execute(
                "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                (user_id, pts, reason, now_str),
            )
        if sav > 0:
            self.db.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (sav, user_id))
            self.db.db.execute(
                "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                (user_id, sav, reason, now_str),
            )
        for it in bundle.get("items", []):
            self.db.grant(user_id, it, commit=False)
        for sym, info in (bundle.get("stocks") or {}).items():
            self._credit_stocks_tx(user_id, sym, int(info["shares"]), float(info.get("avg_cost", info.get("price", 100))))

    def settle_house_wager(
        self,
        user_id: int,
        bundle: dict,
        multiplier: float,
        game: str,
        detail: str,
        *,
        extra_sp_stake: int = 0,
    ) -> dict:
        """Settle a house game wager atomically and record casino history.

        - multiplier >= 1.0: original staked items & stocks are returned intact, plus SP for cash stake + profit.
        - 0 < multiplier < 1.0: staked items & stocks are liquidated; player receives floor(total * multiplier) SP.
        - multiplier <= 0: all staked assets are forfeited to the house.
        """
        total_stake = int(bundle["total_value"]) + int(extra_sp_stake)
        payout_value = max(0, int(round(total_stake * float(multiplier))))
        profit = payout_value - total_stake
        now_str = _now_iso()

        returned_items: list[str] = []
        returned_stocks: dict[str, int] = {}
        cash_payout = 0

        with self.db.db:
            if multiplier >= 1.0:
                for it in bundle.get("items", []):
                    self.db.grant(user_id, it, commit=False)
                    returned_items.append(it)
                for sym, info in (bundle.get("stocks") or {}).items():
                    sh = int(info["shares"])
                    self._credit_stocks_tx(user_id, sym, sh, float(info.get("avg_cost", info.get("price", 100))))
                    returned_stocks[sym] = sh
                asset_val = int(bundle.get("items_value", 0)) + int(bundle.get("stocks_value", 0))
                cash_payout = max(0, payout_value - asset_val)
            elif payout_value > 0:
                cash_payout = payout_value

            if cash_payout > 0:
                tag = "push" if abs(multiplier - 1.0) < 1e-6 else ("win" if profit > 0 else "return")
                self.db.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (cash_payout, user_id))
                self.db.db.execute(
                    "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                    (user_id, cash_payout, f"casino: {game} {tag}", now_str),
                )

            self._log_history_tx(user_id, game, total_stake, payout_value, profit, bundle, detail, now_str)

        return {
            "stake_value": total_stake,
            "payout_value": payout_value,
            "profit": profit,
            "multiplier": round(float(multiplier), 4),
            "cash_payout": cash_payout,
            "returned_items": returned_items,
            "returned_stocks": returned_stocks,
            "forfeited_items": [] if multiplier >= 1.0 else list(bundle.get("items", [])),
            "forfeited_stocks": {} if multiplier >= 1.0 else {k: v["shares"] for k, v in (bundle.get("stocks") or {}).items()},
            "wallet": self.db.points(user_id),
        }

    def _log_history_tx(
        self,
        user_id: int,
        game: str,
        stake_value: int,
        payout_value: int,
        profit: int,
        bundle: dict,
        detail: str,
        now_str: str,
    ) -> None:
        summary = {
            "points": int(bundle.get("points", 0)),
            "savings": int(bundle.get("savings", 0)),
            "items": list(bundle.get("items", [])),
            "stocks": {k: int(v["shares"]) for k, v in (bundle.get("stocks") or {}).items()},
        }
        self.db.db.execute(
            "INSERT INTO casino_history (user_id, game, stake_value, payout_value, profit, assets_json, detail, created) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, game, stake_value, payout_value, profit, json.dumps(summary), detail, now_str),
        )

    # ---- overview, stats, and recent feed --------------------------------------------

    def overview(self, user_id: int | None = None) -> dict:
        recent_rows = self.db.db.execute(
            "SELECT h.id, h.game, h.stake_value, h.payout_value, h.profit, h.assets_json, h.detail, h.created, u.name "
            "FROM casino_history h JOIN users u ON u.id = h.user_id "
            "ORDER BY h.id DESC LIMIT 20"
        ).fetchall()
        feed = [
            {
                "id": r["id"],
                "player": r["name"],
                "game": r["game"],
                "stake": r["stake_value"],
                "payout": r["payout_value"],
                "profit": r["profit"],
                "assets": json.loads(r["assets_json"] or "{}"),
                "detail": r["detail"],
                "created": r["created"],
            }
            for r in recent_rows
        ]

        out: dict[str, Any] = {
            "catalog": casino.casino_catalog(),
            "feed": feed,
            "lobbies": self.list_lobbies(),
            "assets": None,
            "stats": None,
            "history": [],
            "active_sessions": {},
        }

        if user_id is not None:
            out["assets"] = self.player_assets(user_id)
            st = self.db.db.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(stake_value), 0) AS wagered, "
                "COALESCE(SUM(payout_value), 0) AS won, COALESCE(SUM(profit), 0) AS net, "
                "COALESCE(MAX(profit), 0) AS biggest_win "
                "FROM casino_history WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            out["stats"] = {
                "games": int(st["n"]),
                "wagered": int(st["wagered"]),
                "won": int(st["won"]),
                "net": int(st["net"]),
                "biggest_win": max(0, int(st["biggest_win"])),
            }
            my_rows = self.db.db.execute(
                "SELECT id, game, stake_value, payout_value, profit, assets_json, detail, created "
                "FROM casino_history WHERE user_id = ? ORDER BY id DESC LIMIT 25",
                (user_id,),
            ).fetchall()
            out["history"] = [
                {
                    "id": r["id"],
                    "game": r["game"],
                    "stake": r["stake_value"],
                    "payout": r["payout_value"],
                    "profit": r["profit"],
                    "assets": json.loads(r["assets_json"] or "{}"),
                    "detail": r["detail"],
                    "created": r["created"],
                }
                for r in my_rows
            ]
            # Active solo sessions (mines, crash, blackjack)
            for gname in ("mines", "crash", "blackjack"):
                s = self._get_session(user_id, gname)
                if s is not None:
                    if gname == "mines":
                        out["active_sessions"]["mines"] = self._mines_view(s)
                    elif gname == "crash":
                        out["active_sessions"]["crash"] = self._crash_view(user_id, s)
                    elif gname == "blackjack":
                        out["active_sessions"]["blackjack"] = self._bj_view(s)
        return out

    # ---- solo session persistence helpers --------------------------------------------

    def _get_session(self, user_id: int, game: str) -> dict | None:
        row = self.db.db.execute(
            "SELECT state_json FROM casino_sessions WHERE user_id = ? AND game = ?", (user_id, game)
        ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["state_json"])
        except Exception:
            return None

    def _save_session(self, user_id: int, game: str, state: dict) -> None:
        self.db.db.execute(
            "INSERT INTO casino_sessions (user_id, game, state_json, updated) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id, game) DO UPDATE SET state_json = excluded.state_json, updated = excluded.updated",
            (user_id, game, json.dumps(state), _now_iso()),
        )
        self.db.db.commit()

    def _clear_session(self, user_id: int, game: str) -> None:
        self.db.db.execute("DELETE FROM casino_sessions WHERE user_id = ? AND game = ?", (user_id, game))
        self.db.db.commit()

    # ---- Solo Game 1: Snake Slots ----------------------------------------------------

    def play_slots(self, user_id: int, wager: dict) -> dict:
        bundle = self.parse_and_escrow(user_id, wager, "slots bet")
        spin = casino.spin_slots()
        mult = spin["multiplier"]
        detail = (
            f"{len(spin['wins'])} line(s)"
            + (f" + {spin['scatter_apples']} Golden Apples" if spin["scatter_mult"] > 0 else "")
            + f" ({mult:.2f}x)"
        ) if mult > 0 else "No matching lines"
        settlement = self.settle_house_wager(user_id, bundle, mult, "slots", detail)
        return {**spin, **settlement, "assets": self.player_assets(user_id)}

    # ---- Solo Game 2: European Roulette ----------------------------------------------

    def play_roulette(self, user_id: int, wager: dict, bet_type: str, number: int | None = None) -> dict:
        # Validate roulette bet type BEFORE escrowing assets!
        bt = str(bet_type or "").strip().lower()
        if bt not in casino.ROULETTE_BETS:
            raise ValueError("Unknown roulette bet type.")
        if bt == "number":
            try:
                n = int(number)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                raise ValueError("Pick a number from 0 to 36.") from None
            if not 0 <= n <= 36:
                raise ValueError("Pick a number from 0 to 36.")

        bundle = self.parse_and_escrow(user_id, wager, f"roulette {bt}")
        res = casino.spin_roulette(bt, number)
        label = casino.ROULETTE_BETS[bt][0]
        if bt == "number":
            label = f"#{res['target_number']}"
        detail = f"Bet {label}, landed {res['landed']} ({res['color']})"
        settlement = self.settle_house_wager(user_id, bundle, res["multiplier"], "roulette", detail)
        return {**res, **settlement, "assets": self.player_assets(user_id)}

    # ---- Solo Game 3: Serpent Plinko -------------------------------------------------

    def play_plinko(self, user_id: int, wager: dict, rows: int = 8, risk: str = "med") -> dict:
        try:
            r = int(rows)
        except (TypeError, ValueError):
            raise ValueError("Plinko supports 8 or 12 rows.") from None
        rk = str(risk or "med").strip().lower()
        if (r, rk) not in casino.PLINKO_TABLES:
            raise ValueError("Pick 8 or 12 rows and risk low, med, or high.")

        bundle = self.parse_and_escrow(user_id, wager, f"plinko {r}r {rk}")
        res = casino.drop_plinko(r, rk)
        detail = f"{r}-row {rk} risk -> slot {res['slot']} ({res['multiplier']}x)"
        settlement = self.settle_house_wager(user_id, bundle, res["multiplier"], "plinko", detail)
        return {**res, **settlement, "assets": self.player_assets(user_id)}

    # ---- Solo Game 4: Venom Mines ----------------------------------------------------

    def _mines_view(self, state: dict, reveal_all: bool = False) -> dict:
        mc = int(state["mine_count"])
        rev = list(state["revealed"])
        cur_mult = casino.mines_multiplier(mc, len(rev)) if rev else 1.0
        next_mult = casino.mines_multiplier(mc, len(rev) + 1) if len(rev) < casino.MINES_SIZE - mc else cur_mult
        return {
            "active": not state.get("over", False),
            "mine_count": mc,
            "revealed": rev,
            "mines": list(state["mines"]) if (reveal_all or state.get("over")) else [],
            "hit_mine": state.get("hit_mine"),
            "stake_value": int(state["bundle"]["total_value"]),
            "current_multiplier": cur_mult,
            "next_multiplier": next_mult,
            "cashout_value": int(round(state["bundle"]["total_value"] * cur_mult)),
        }

    def mines_start(self, user_id: int, wager: dict, mine_count: int = 3) -> dict:
        if self._get_session(user_id, "mines") is not None:
            raise ValueError("Finish or cash out your current Venom Mines board first.")
        try:
            mc = int(mine_count)
        except (TypeError, ValueError):
            raise ValueError("Mine count must be between 1 and 20.") from None
        mines = casino.generate_mines(mc)
        bundle = self.parse_and_escrow(user_id, wager, f"mines ({mc})")
        state = {
            "bundle": bundle,
            "mine_count": mc,
            "mines": mines,
            "revealed": [],
            "over": False,
            "hit_mine": None,
        }
        self._save_session(user_id, "mines", state)
        return {**self._mines_view(state), "assets": self.player_assets(user_id)}

    def mines_reveal(self, user_id: int, tile: int) -> dict:
        state = self._get_session(user_id, "mines")
        if state is None:
            raise ValueError("No active Venom Mines game. Start one first.")
        try:
            idx = int(tile)
        except (TypeError, ValueError):
            raise ValueError("Invalid tile index.") from None
        if not 0 <= idx < casino.MINES_SIZE:
            raise ValueError("Tile index must be 0..24.")
        if idx in state["revealed"]:
            return {**self._mines_view(state), "assets": self.player_assets(user_id)}

        if idx in state["mines"]:
            state["over"] = True
            state["hit_mine"] = idx
            self._clear_session(user_id, "mines")
            detail = f"Hit venom mine on tile #{idx} ({state['mine_count']} mines, {len(state['revealed'])} safe)"
            settlement = self.settle_house_wager(user_id, state["bundle"], 0.0, "mines", detail)
            return {**self._mines_view(state, reveal_all=True), **settlement, "assets": self.player_assets(user_id)}

        state["revealed"].append(idx)
        safe_total = casino.MINES_SIZE - int(state["mine_count"])
        if len(state["revealed"]) >= safe_total:
            # Cleared the entire board! Auto-cashout!
            mult = casino.mines_multiplier(int(state["mine_count"]), len(state["revealed"]))
            state["over"] = True
            self._clear_session(user_id, "mines")
            detail = f"Cleared all {safe_total} safe tiles ({state['mine_count']} mines, {mult}x)"
            settlement = self.settle_house_wager(user_id, state["bundle"], mult, "mines", detail)
            return {**self._mines_view(state, reveal_all=True), **settlement, "assets": self.player_assets(user_id)}

        self._save_session(user_id, "mines", state)
        return {**self._mines_view(state), "assets": self.player_assets(user_id)}

    def mines_cashout(self, user_id: int) -> dict:
        state = self._get_session(user_id, "mines")
        if state is None:
            raise ValueError("No active Venom Mines game.")
        if not state["revealed"]:
            raise ValueError("Reveal at least one safe tile before cashing out.")
        mult = casino.mines_multiplier(int(state["mine_count"]), len(state["revealed"]))
        state["over"] = True
        self._clear_session(user_id, "mines")
        detail = f"Cashed out after {len(state['revealed'])} safe tiles ({state['mine_count']} mines, {mult}x)"
        settlement = self.settle_house_wager(user_id, state["bundle"], mult, "mines", detail)
        return {**self._mines_view(state, reveal_all=True), **settlement, "assets": self.player_assets(user_id)}

    # ---- Solo Game 5: Snake Crash ----------------------------------------------------

    def _crash_view(self, user_id: int, state: dict, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        elapsed = max(0.0, now - float(state["started_at"]))
        cur_mult = casino.crash_mult_at(elapsed)
        cp = float(state["crash_point"])
        auto = state.get("auto_cashout")

        # Check auto-cashout or crash settlement lazily on status/view
        if auto is not None and auto <= cur_mult and auto < cp:
            self._clear_session(user_id, "crash")
            settlement = self.settle_house_wager(
                user_id, state["bundle"], float(auto), "crash",
                f"Auto-cashed out at {auto:.2f}x (crash was {cp:.2f}x)",
            )
            return {
                "active": False,
                "status": "cashed_out",
                "elapsed": elapsed,
                "current_multiplier": float(auto),
                "crash_point": cp,
                "auto_cashout": auto,
                "growth_rate": casino.CRASH_GROWTH_RATE,
                **settlement,
            }

        if cur_mult >= cp:
            self._clear_session(user_id, "crash")
            settlement = self.settle_house_wager(
                user_id, state["bundle"], 0.0, "crash",
                f"Crashed at {cp:.2f}x",
            )
            return {
                "active": False,
                "status": "crashed",
                "elapsed": elapsed,
                "current_multiplier": cp,
                "crash_point": cp,
                "auto_cashout": auto,
                "growth_rate": casino.CRASH_GROWTH_RATE,
                **settlement,
            }

        return {
            "active": True,
            "status": "running",
            "elapsed": round(elapsed, 3),
            "started_at": state["started_at"],
            "server_now": now,
            "current_multiplier": cur_mult,
            "crash_point": None,  # hidden while running!
            "auto_cashout": auto,
            "stake_value": int(state["bundle"]["total_value"]),
            "growth_rate": casino.CRASH_GROWTH_RATE,
        }

    def crash_start(self, user_id: int, wager: dict, auto_cashout: float | None = None) -> dict:
        existing = self._get_session(user_id, "crash")
        if existing is not None:
            v = self._crash_view(user_id, existing)
            if v["active"]:
                raise ValueError("You already have an active Snake Crash run!")
        auto = None
        if auto_cashout is not None and str(auto_cashout).strip() != "":
            try:
                auto = round(float(auto_cashout), 2)
            except (TypeError, ValueError):
                raise ValueError("Auto-cashout must be a multiplier like 2.0.") from None
            if not 1.05 <= auto <= casino.CRASH_MAX_MULT:
                raise ValueError(f"Auto-cashout must be between 1.05x and {casino.CRASH_MAX_MULT:.0f}x.")

        bundle = self.parse_and_escrow(user_id, wager, "crash bet")
        cp = casino.generate_crash_point()
        now = time.time()
        state = {
            "bundle": bundle,
            "crash_point": cp,
            "started_at": now,
            "auto_cashout": auto,
        }
        if cp <= 1.00:
            # Instant crash at 1.00x!
            settlement = self.settle_house_wager(user_id, bundle, 0.0, "crash", "Instant crash at 1.00x")
            return {
                "active": False,
                "status": "crashed",
                "elapsed": 0.0,
                "current_multiplier": 1.00,
                "crash_point": 1.00,
                "auto_cashout": auto,
                "growth_rate": casino.CRASH_GROWTH_RATE,
                **settlement,
                "assets": self.player_assets(user_id),
            }
        self._save_session(user_id, "crash", state)
        return {**self._crash_view(user_id, state, now), "assets": self.player_assets(user_id)}

    def crash_status(self, user_id: int) -> dict:
        state = self._get_session(user_id, "crash")
        if state is None:
            return {"active": False, "status": "idle", "assets": self.player_assets(user_id)}
        v = self._crash_view(user_id, state)
        return {**v, "assets": self.player_assets(user_id)}

    def crash_cashout(self, user_id: int) -> dict:
        state = self._get_session(user_id, "crash")
        if state is None:
            raise ValueError("No active Snake Crash run.")
        now = time.time()
        elapsed = max(0.0, now - float(state["started_at"]))
        cur_mult = casino.crash_mult_at(elapsed)
        cp = float(state["crash_point"])
        auto = state.get("auto_cashout")

        if auto is not None and auto < cur_mult and auto < cp:
            cur_mult = float(auto)

        self._clear_session(user_id, "crash")
        if cur_mult >= cp:
            settlement = self.settle_house_wager(user_id, state["bundle"], 0.0, "crash", f"Crashed at {cp:.2f}x")
            return {
                "active": False,
                "status": "crashed",
                "elapsed": round(elapsed, 3),
                "current_multiplier": cp,
                "crash_point": cp,
                "auto_cashout": auto,
                "growth_rate": casino.CRASH_GROWTH_RATE,
                **settlement,
                "assets": self.player_assets(user_id),
            }

        settlement = self.settle_house_wager(
            user_id, state["bundle"], cur_mult, "crash",
            f"Cashed out at {cur_mult:.2f}x (crash was {cp:.2f}x)",
        )
        return {
            "active": False,
            "status": "cashed_out",
            "elapsed": round(elapsed, 3),
            "current_multiplier": cur_mult,
            "crash_point": cp,
            "auto_cashout": auto,
            "growth_rate": casino.CRASH_GROWTH_RATE,
            **settlement,
            "assets": self.player_assets(user_id),
        }

    # ---- Solo Game 6: Instant Blackjack ----------------------------------------------

    def _bj_view(self, state: dict) -> dict:
        over = bool(state.get("over", False))
        dealer = list(state["dealer"])
        shown_dealer = dealer if over else [dealer[0], "??"]
        d_val, d_soft = casino.bj_value(dealer if over else [dealer[0]])
        hands_out = []
        active_idx = int(state.get("active_hand", 0))
        for i, h in enumerate(state["hands"]):
            val, soft = casino.bj_value(h["cards"])
            can_act = (not over) and (i == active_idx) and (not h["done"])
            hands_out.append({
                "cards": h["cards"],
                "value": val,
                "soft": soft,
                "stake": h["stake"],
                "doubled": h.get("doubled", False),
                "surrendered": h.get("surrendered", False),
                "from_split": h.get("from_split", False),
                "done": h.get("done", False),
                "outcome": h.get("outcome"),
                "multiplier": h.get("multiplier"),
                "can_hit": can_act,
                "can_stand": can_act,
                "can_double": can_act and len(h["cards"]) == 2 and not h.get("doubled"),
                "can_split": can_act and len(state["hands"]) == 1 and casino.bj_can_split(h["cards"]),
                "can_surrender": can_act and len(state["hands"]) == 1 and len(h["cards"]) == 2,
            })
        return {
            "active": not over,
            "dealer": shown_dealer,
            "dealer_value": d_val,
            "dealer_soft": d_soft,
            "hands": hands_out,
            "active_hand": active_idx,
            "base_stake": int(state["bundle"]["total_value"]),
            "extra_sp": int(state.get("extra_sp", 0)),
        }

    def _bj_finish_and_settle(self, user_id: int, state: dict) -> dict:
        all_busted_or_surr = all(
            h.get("surrendered") or casino.bj_value(h["cards"])[0] > 21
            for h in state["hands"]
        )
        if not all_busted_or_surr:
            casino.bj_dealer_play(state["dealer"], state["deck"])
        state["over"] = True
        total_stake = sum(int(h["stake"]) for h in state["hands"])
        total_payout = 0
        tags = []
        for h in state["hands"]:
            mult, tag = casino.bj_hand_multiplier(
                h["cards"],
                state["dealer"],
                surrendered=bool(h.get("surrendered")),
                from_split=bool(h.get("from_split")),
            )
            h["multiplier"] = mult
            h["outcome"] = tag
            total_payout += int(round(int(h["stake"]) * mult))
            tags.append(tag)

        eff_mult = (total_payout / total_stake) if total_stake > 0 else 0.0
        self._clear_session(user_id, "blackjack")
        dtot, _ = casino.bj_value(state["dealer"])
        detail = f"{', '.join(tags)} (dealer {dtot})"
        settlement = self.settle_house_wager(
            user_id,
            state["bundle"],
            eff_mult,
            "blackjack",
            detail,
            extra_sp_stake=int(state.get("extra_sp", 0)),
        )
        return {**self._bj_view(state), **settlement, "assets": self.player_assets(user_id)}

    def bj_start(self, user_id: int, wager: dict) -> dict:
        if self._get_session(user_id, "blackjack") is not None:
            raise ValueError("Finish your current Blackjack hand first.")
        bundle = self.parse_and_escrow(user_id, wager, "blackjack bet")
        deck = casino.new_deck(6)
        player = [deck.pop(), deck.pop()]
        dealer = [deck.pop(), deck.pop()]
        state: dict[str, Any] = {
            "bundle": bundle,
            "extra_sp": 0,
            "deck": deck,
            "dealer": dealer,
            "hands": [{
                "cards": player,
                "stake": int(bundle["total_value"]),
                "doubled": False,
                "surrendered": False,
                "from_split": False,
                "done": False,
            }],
            "active_hand": 0,
            "over": False,
        }
        # Instant settlement on player or dealer natural 21
        if casino.bj_is_natural(player) or casino.bj_is_natural(dealer):
            state["hands"][0]["done"] = True
            return self._bj_finish_and_settle(user_id, state)

        self._save_session(user_id, "blackjack", state)
        return {**self._bj_view(state), "assets": self.player_assets(user_id)}

    def bj_action(self, user_id: int, action: str) -> dict:
        state = self._get_session(user_id, "blackjack")
        if state is None:
            raise ValueError("No active Blackjack hand.")
        act = str(action or "").strip().lower()
        idx = int(state["active_hand"])
        hand = state["hands"][idx]
        if hand["done"]:
            raise ValueError("This hand is already finished.")

        if act == "hit":
            hand["cards"].append(state["deck"].pop())
            if casino.bj_value(hand["cards"])[0] >= 21:
                hand["done"] = True
        elif act == "stand":
            hand["done"] = True
        elif act == "double":
            if len(hand["cards"]) != 2 or hand.get("doubled"):
                raise ValueError("You can only double down on your opening two cards.")
            add = int(hand["stake"])
            if self.db.points(user_id) < add:
                raise ValueError(f"Need {add:,} SP in wallet to double down.")
            with self.db.db:
                self.db.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (add, user_id))
                self.db.db.execute(
                    "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                    (user_id, -add, "casino: blackjack double", _now_iso()),
                )
            state["extra_sp"] = int(state.get("extra_sp", 0)) + add
            hand["stake"] = int(hand["stake"]) + add
            hand["doubled"] = True
            hand["cards"].append(state["deck"].pop())
            hand["done"] = True
        elif act == "split":
            if len(state["hands"]) != 1 or not casino.bj_can_split(hand["cards"]):
                raise ValueError("You can only split a matching opening pair.")
            add = int(hand["stake"])
            if self.db.points(user_id) < add:
                raise ValueError(f"Need {add:,} SP in wallet to split.")
            with self.db.db:
                self.db.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (add, user_id))
                self.db.db.execute(
                    "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                    (user_id, -add, "casino: blackjack split", _now_iso()),
                )
            state["extra_sp"] = int(state.get("extra_sp", 0)) + add
            c0, c1 = hand["cards"]
            state["hands"] = [
                {"cards": [c0, state["deck"].pop()], "stake": add, "doubled": False, "surrendered": False, "from_split": True, "done": False},
                {"cards": [c1, state["deck"].pop()], "stake": add, "doubled": False, "surrendered": False, "from_split": True, "done": False},
            ]
            if casino.bj_value(state["hands"][0]["cards"])[0] == 21:
                state["hands"][0]["done"] = True
            if casino.bj_value(state["hands"][1]["cards"])[0] == 21:
                state["hands"][1]["done"] = True
        elif act == "surrender":
            if len(state["hands"]) != 1 or len(hand["cards"]) != 2:
                raise ValueError("Surrender is only available on your opening two cards.")
            hand["surrendered"] = True
            hand["done"] = True
        else:
            raise ValueError("Unknown Blackjack action.")

        # Advance to next unfinished hand or finish round
        while state["active_hand"] < len(state["hands"]) and state["hands"][state["active_hand"]]["done"]:
            state["active_hand"] += 1
        if state["active_hand"] >= len(state["hands"]):
            return self._bj_finish_and_settle(user_id, state)

        self._save_session(user_id, "blackjack", state)
        return {**self._bj_view(state), "assets": self.player_assets(user_id)}

    # ==================================================================================
    # MULTIPLAYER CARD GAME LOBBIES (Texas Hold'em Poker, Blackjack Table, 3-Card Showdown)
    # ==================================================================================

    def _user_meta(self, user_id: int) -> tuple[str, str]:
        r = self.db.db.execute("SELECT name, avatar FROM users WHERE id = ?", (user_id,)).fetchone()
        return (r["name"], r["avatar"]) if r else (f"Player{user_id}", "")

    def _prune_stale_lobbies(self) -> None:
        now = time.time()
        stale = [
            lid for lid, lob in self.lobbies.items()
            if ((not any(not s["bot"] for s in lob["seats"])) and now - lob["created"] > 60)
            or (now - lob["updated"] > casino.LOBBY_IDLE_TIMEOUT and lob["phase"] == "waiting")
        ]
        for lid in stale:
            lob = self.lobbies.pop(lid, None)
            if not lob:
                continue
            for seat in lob["seats"]:
                if not seat["bot"]:
                    self._settle_seat_leave(lob, seat, reason="idle timeout")

    def list_lobbies(self) -> list[dict]:
        self._prune_stale_lobbies()
        out = []
        for lob in sorted(self.lobbies.values(), key=lambda x: -x["created"]):
            if lob.get("private"):
                continue
            out.append({
                "id": lob["id"],
                "name": lob["name"],
                "game": lob["game"],
                "host": lob["host_name"],
                "min_bet": lob["min_bet"],
                "max_players": lob["max_players"],
                "bots": lob["bot_count"],
                "phase": lob["phase"],
                "players": sum(1 for s in lob["seats"] if not s["bot"]),
                "seated": len(lob["seats"]),
                "pot": lob.get("pot", 0),
                "asset_count": len(lob.get("pot_items", [])) + len(lob.get("table_items", [])),
            })
        return out

    def create_lobby(
        self,
        user_id: int,
        game: str,
        name: str = "",
        min_bet: int = 100,
        max_players: int = 6,
        bots: int = 2,
        private: bool = False,
        wager: dict | None = None,
    ) -> dict:
        self._prune_stale_lobbies()
        g = str(game or "poker").strip().lower()
        if g not in ("poker", "blackjack", "showdown"):
            raise ValueError("Lobby game must be poker, blackjack, or showdown.")
        owned = sum(1 for lob in self.lobbies.values() if lob["host_id"] == user_id)
        if owned >= casino.MAX_LOBBIES_PER_USER:
            raise ValueError(f"You can host up to {casino.MAX_LOBBIES_PER_USER} casino tables at once.")
        try:
            mb = int(min_bet or 100)
            mp = int(max_players or (5 if g == "blackjack" else 6))
            bc = int(bots or 0)
        except (TypeError, ValueError):
            raise ValueError("Invalid lobby parameters.") from None
        mb = max(casino.MIN_BET, min(500_000, mb))
        mp = max(2 if g != "blackjack" else 1, min(5 if g == "blackjack" else 6, mp))
        bc = max(0, min(mp - 1, bc))

        uname, _ = self._user_meta(user_id)
        title = str(name or "").strip()[:36] or f"{uname}'s {g.title()} Table"
        lid = secrets.token_urlsafe(6).replace("-", "").replace("_", "")[:8].upper()
        now = time.time()
        lob: dict[str, Any] = {
            "id": lid,
            "name": title,
            "game": g,
            "host_id": user_id,
            "host_name": uname,
            "min_bet": mb,
            "max_players": mp,
            "bot_count": bc,
            "private": bool(private),
            "created": now,
            "updated": now,
            "phase": "waiting",
            "hand_num": 0,
            "seats": [],
            "deck": [],
            "board": [],
            "dealer_cards": [],
            "dealer_idx": 0,
            "turn_idx": 0,
            "pot": 0,
            "current_bet": 0,
            "min_raise": mb,
            "pot_items": [],
            "pot_stocks": {},
            "table_items": [],
            "table_stocks": {},
            "last_summary": "",
            "log": [f"{uname} opened {title}."],
        }
        self.lobbies[lid] = lob

        # Automatically seat the host (if poker without explicit wager, buy in with 5x min_bet SP)
        try:
            self.join_lobby(user_id, lid, wager)
        except Exception:
            self.lobbies.pop(lid, None)
            raise
        return self.lobby_view(lid, user_id)

    def _find_seat(self, lob: dict, user_id: int) -> dict | None:
        for s in lob["seats"]:
            if not s["bot"] and s["user_id"] == user_id:
                return s
        return None

    def _fill_bots(self, lob: dict) -> None:
        """Ensure requested AI bots are seated up to max_players."""
        cur_bots = sum(1 for s in lob["seats"] if s["bot"])
        need = min(lob["bot_count"], lob["max_players"] - len(lob["seats"]) + cur_bots) - cur_bots
        used = {s["name"] for s in lob["seats"]}
        for _ in range(max(0, need)):
            if len(lob["seats"]) >= lob["max_players"]:
                break
            bname = next((n for n in casino.BOT_NAMES if n not in used), f"Bot{len(lob['seats']) + 1}")
            used.add(bname)
            lob["seats"].append({
                "seat_id": f"bot:{bname}",
                "user_id": None,
                "name": bname,
                "avatar": "",
                "bot": True,
                "chips": lob["min_bet"] * 20,
                "buyin_value": lob["min_bet"] * 20,
                "escrow_items": [],
                "escrow_stocks": {},
                "bet_bundle": None,
                "cards": [],
                "hands": [],
                "active_hand": 0,
                "bet": 0,
                "round_bet": 0,
                "folded": False,
                "all_in": False,
                "acted": False,
                "last_action": "",
                "outcome": "",
            })

    def join_lobby(self, user_id: int, lobby_id: str, wager: dict | None = None) -> dict:
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            raise LookupError("Casino table not found.")
        if self._find_seat(lob, user_id) is not None:
            return self.lobby_view(lob["id"], user_id)

        # Remove a bot if table is full of bots and a human wants to join (during waiting phase)
        if len(lob["seats"]) >= lob["max_players"]:
            if lob["phase"] == "waiting":
                bot_idx = next((i for i, s in enumerate(lob["seats"]) if s["bot"]), None)
                if bot_idx is not None:
                    lob["seats"].pop(bot_idx)
        if len(lob["seats"]) >= lob["max_players"]:
            raise ValueError("This table is full.")

        uname, avatar = self._user_meta(user_id)
        chips = 0
        buyin_val = 0
        escrow_items: list[str] = []
        escrow_stocks: dict[str, dict] = {}
        bet_bundle = None

        if lob["game"] == "poker":
            min_buyin = lob["min_bet"] * 5
            if not wager:
                wager = {"points": min_buyin}
            bundle = self.parse_and_escrow(
                user_id, wager, f"poker buy-in {lob['id']}",
                min_val=min_buyin, max_val=casino.MAX_BET, lobby_id=lob["id"],
            )
            chips = int(bundle["total_value"])
            buyin_val = chips
            escrow_items = list(bundle["items"])
            escrow_stocks = {k: dict(v) for k, v in bundle["stocks"].items()}
        elif wager:
            # Optional initial bet for Blackjack / Showdown
            bet_bundle = self.parse_and_escrow(
                user_id, wager, f"{lob['game']} bet {lob['id']}",
                min_val=lob["min_bet"], max_val=casino.MAX_BET, lobby_id=lob["id"],
            )

        seat = {
            "seat_id": f"u:{user_id}",
            "user_id": user_id,
            "name": uname,
            "avatar": avatar,
            "bot": False,
            "chips": chips,
            "buyin_value": buyin_val,
            "escrow_items": escrow_items,
            "escrow_stocks": escrow_stocks,
            "bet_bundle": bet_bundle,
            "cards": [],
            "hands": [],
            "active_hand": 0,
            "bet": int(bet_bundle["total_value"]) if bet_bundle else 0,
            "round_bet": 0,
            "folded": lob["phase"] != "waiting",
            "all_in": False,
            "acted": False,
            "last_action": "joined",
            "outcome": "",
        }
        lob["seats"].append(seat)
        lob["updated"] = time.time()
        lob["log"] = (lob["log"] + [f"{uname} joined the table."])[-30:]
        return self.lobby_view(lob["id"], user_id)

    def lobby_bet(self, user_id: int, lobby_id: str, wager: dict) -> dict:
        """Place round bet (Blackjack/Showdown) or add chips/rebuy (Poker)."""
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            raise LookupError("Casino table not found.")
        seat = self._find_seat(lob, user_id)
        if not seat:
            raise ValueError("Join the table first.")
        if lob["phase"] != "waiting":
            raise ValueError("Wait for the current hand to finish before betting or rebuying.")

        if lob["game"] == "poker":
            bundle = self.parse_and_escrow(
                user_id, wager, f"poker rebuy {lob['id']}",
                min_val=lob["min_bet"], max_val=casino.MAX_BET, lobby_id=lob["id"],
            )
            seat["chips"] += int(bundle["total_value"])
            seat["buyin_value"] += int(bundle["total_value"])
            seat["escrow_items"].extend(bundle["items"])
            for sym, info in bundle["stocks"].items():
                if sym in seat["escrow_stocks"]:
                    seat["escrow_stocks"][sym]["shares"] += info["shares"]
                else:
                    seat["escrow_stocks"][sym] = dict(info)
            lob["log"] = (lob["log"] + [f"{seat['name']} added {bundle['total_value']:,} chips."])[-30:]
        else:
            if seat["bet_bundle"] is not None:
                raise ValueError("You already placed your bet for the next round.")
            bundle = self.parse_and_escrow(
                user_id, wager, f"{lob['game']} bet {lob['id']}",
                min_val=lob["min_bet"], max_val=casino.MAX_BET, lobby_id=lob["id"],
            )
            seat["bet_bundle"] = bundle
            seat["bet"] = int(bundle["total_value"])
            seat["last_action"] = f"bet {bundle['total_value']:,}"
            lob["log"] = (lob["log"] + [f"{seat['name']} wagered {bundle['total_value']:,} SP value."])[-30:]

        lob["updated"] = time.time()
        return self.lobby_view(lob["id"], user_id)

    def _settle_seat_leave(self, lob: dict, seat: dict, reason: str = "left") -> dict:
        """Atomically return remaining chips / unclaimed assets when a human leaves a lobby."""
        uid = seat["user_id"]
        if uid is None:
            return {}
        now_str = _now_iso()
        returned_items: list[str] = []
        returned_stocks: dict[str, int] = {}
        cash = 0

        if lob["game"] == "poker":
            chips = max(0, int(seat["chips"]))
            buyin = int(seat["buyin_value"])
            rem = chips
            with self.db.db:
                # 1. Reclaim own staked items & stocks if player still has enough chips to cover them
                for it in list(seat["escrow_items"]):
                    val = cos.item_value(it)
                    if rem >= val:
                        self.db.grant(uid, it, commit=False)
                        returned_items.append(it)
                        rem -= val
                    else:
                        lob["table_items"].append(it)
                for sym, info in list(seat["escrow_stocks"].items()):
                    px = int(info["price"])
                    sh = int(info["shares"])
                    can_keep = min(sh, rem // max(1, px))
                    if can_keep > 0:
                        self._credit_stocks_tx(uid, sym, can_keep, float(info.get("avg_cost", px)))
                        returned_stocks[sym] = returned_stocks.get(sym, 0) + can_keep
                        rem -= can_keep * px
                    forfeit = sh - can_keep
                    if forfeit > 0:
                        if sym in lob["table_stocks"]:
                            lob["table_stocks"][sym]["shares"] += forfeit
                        else:
                            lob["table_stocks"][sym] = {"shares": forfeit, "price": px, "avg_cost": float(px)}

                # 2. If player profited, award forfeited opponent assets from the table pool!
                if chips > buyin and rem > 0:
                    kept_pool: list[str] = []
                    for it in lob["table_items"]:
                        val = cos.item_value(it)
                        if rem >= val:
                            self.db.grant(uid, it, commit=False)
                            returned_items.append(it)
                            rem -= val
                        else:
                            kept_pool.append(it)
                    lob["table_items"] = kept_pool

                    for sym in list(lob["table_stocks"].keys()):
                        info = lob["table_stocks"][sym]
                        px = int(info["price"])
                        sh = int(info["shares"])
                        take = min(sh, rem // max(1, px))
                        if take > 0:
                            self._credit_stocks_tx(uid, sym, take, float(px))
                            returned_stocks[sym] = returned_stocks.get(sym, 0) + take
                            rem -= take * px
                            info["shares"] -= take
                        if info["shares"] <= 0:
                            del lob["table_stocks"][sym]

                cash = max(0, rem)
                if cash > 0:
                    self.db.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (cash, uid))
                    self.db.db.execute(
                        "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                        (uid, cash, f"casino: poker cashout ({lob['id']})", now_str),
                    )
                self._mark_escrows_settled_tx(lob["id"], uid)
                if buyin > 0:
                    self._log_history_tx(
                        uid, "poker", buyin, chips, chips - buyin,
                        {"points": buyin, "items": seat["escrow_items"], "stocks": seat["escrow_stocks"]},
                        f"Table {lob['name']} cashout ({reason})", now_str,
                    )
            seat["chips"] = 0
            seat["escrow_items"] = []
            seat["escrow_stocks"] = {}
        else:
            # Blackjack / Showdown: if waiting and bet not yet played, refund intact
            if lob["phase"] == "waiting" and seat.get("bet_bundle"):
                with self.db.db:
                    self._return_bundle_tx(uid, seat["bet_bundle"], f"casino: {lob['game']} refund", now_str)
                    self._mark_escrows_settled_tx(lob["id"], uid)
                seat["bet_bundle"] = None
            else:
                with self.db.db:
                    self._mark_escrows_settled_tx(lob["id"], uid)

        return {"cash": cash, "items": returned_items, "stocks": returned_stocks}

    def leave_lobby(self, user_id: int, lobby_id: str) -> dict:
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            return {"left": True, "assets": self.player_assets(user_id)}
        seat = self._find_seat(lob, user_id)
        if not seat:
            return {"left": True, "assets": self.player_assets(user_id)}

        # If in the middle of a Poker/Showdown hand, fold first
        if lob["phase"] != "waiting" and lob["game"] in ("poker", "showdown"):
            seat["folded"] = True
            seat["acted"] = True

        settled = self._settle_seat_leave(lob, seat, reason="cashed out")
        lob["seats"] = [s for s in lob["seats"] if s["seat_id"] != seat["seat_id"]]
        lob["log"] = (lob["log"] + [f"{seat['name']} left the table."])[-30:]

        # Transfer host or close empty table
        humans = [s for s in lob["seats"] if not s["bot"]]
        if not humans:
            self.lobbies.pop(lob["id"], None)
        else:
            if lob["host_id"] == user_id:
                lob["host_id"] = humans[0]["user_id"]
                lob["host_name"] = humans[0]["name"]
            if lob["phase"] != "waiting":
                if lob["game"] == "poker":
                    self._poker_advance(lob)
                elif lob["game"] == "showdown":
                    self._showdown_advance(lob)
                elif lob["game"] == "blackjack":
                    self._bj_lobby_advance(lob)

        return {"left": True, "settled": settled, "assets": self.player_assets(user_id)}

    def start_lobby_hand(self, user_id: int, lobby_id: str) -> dict:
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            raise LookupError("Casino table not found.")
        seat = self._find_seat(lob, user_id)
        if not seat:
            raise ValueError("Join the table before dealing.")
        if lob["phase"] != "waiting":
            raise ValueError("A hand is already in progress.")

        self._fill_bots(lob)
        lob["hand_num"] += 1
        lob["updated"] = time.time()

        if lob["game"] == "poker":
            self._poker_start(lob)
        elif lob["game"] == "blackjack":
            self._bj_lobby_start(lob)
        elif lob["game"] == "showdown":
            self._showdown_start(lob)

        return self.lobby_view(lob["id"], user_id)

    def lobby_action(self, user_id: int, lobby_id: str, action: str, amount: int = 0) -> dict:
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            raise LookupError("Casino table not found.")
        seat = self._find_seat(lob, user_id)
        if not seat:
            raise ValueError("You aren't seated at this table.")
        if lob["phase"] == "waiting":
            raise ValueError("No active hand right now. Deal a hand first.")

        lob["updated"] = time.time()
        if lob["game"] == "poker":
            self._poker_act(lob, seat, action, amount)
        elif lob["game"] == "blackjack":
            self._bj_lobby_act(lob, seat, action)
        elif lob["game"] == "showdown":
            self._showdown_act(lob, seat, action)
        return self.lobby_view(lob["id"], user_id)

    # ---- Texas Hold'em Poker Lobby Logic ---------------------------------------------

    def _poker_start(self, lob: dict) -> None:
        # Top up broke bots so games stay lively
        for s in lob["seats"]:
            if s["bot"] and s["chips"] < lob["min_bet"] * 2:
                s["chips"] = lob["min_bet"] * 20
        eligible = [s for s in lob["seats"] if s["chips"] > 0]
        if len(eligible) < 2:
            raise ValueError("Need at least 2 players with chips (add a bot or wait for a player).")

        lob["deck"] = casino.new_deck(1)
        lob["board"] = []
        lob["pot"] = 0
        lob["phase"] = "preflop"
        lob["last_summary"] = ""
        sb = max(5, lob["min_bet"] // 2)
        bb = lob["min_bet"]
        lob["min_raise"] = bb

        for s in lob["seats"]:
            s["cards"] = [lob["deck"].pop(), lob["deck"].pop()] if s["chips"] > 0 else []
            s["bet"] = 0
            s["round_bet"] = 0
            s["folded"] = s["chips"] <= 0
            s["all_in"] = False
            s["acted"] = False
            s["last_action"] = ""
            s["outcome"] = ""

        n = len(lob["seats"])
        lob["dealer_idx"] = (lob["dealer_idx"] + 1) % n
        active_indices = [i for i, s in enumerate(lob["seats"]) if not s["folded"]]
        # Pick small blind and big blind seats
        sb_idx = active_indices[0] if len(active_indices) == 2 else active_indices[1 % len(active_indices)]
        bb_idx = active_indices[1] if len(active_indices) == 2 else active_indices[2 % len(active_indices)]

        def post(idx: int, amt: int, label: str) -> None:
            st = lob["seats"][idx]
            paid = min(st["chips"], amt)
            st["chips"] -= paid
            st["bet"] += paid
            st["round_bet"] += paid
            lob["pot"] += paid
            if st["chips"] == 0:
                st["all_in"] = True
            st["last_action"] = f"{label} {paid:,}"

        post(sb_idx, sb, "SB")
        post(bb_idx, bb, "BB")
        lob["current_bet"] = max(lob["seats"][sb_idx]["round_bet"], lob["seats"][bb_idx]["round_bet"])
        # First to act preflop is seat after BB
        bb_pos = active_indices.index(bb_idx)
        lob["turn_idx"] = active_indices[(bb_pos + 1) % len(active_indices)]
        lob["log"] = (lob["log"] + [f"Hand #{lob['hand_num']} dealt (blinds {sb:,}/{bb:,})."])[-30:]
        self._poker_run_bots(lob)

    def _poker_act(self, lob: dict, seat: dict, action: str, amount: int = 0) -> None:
        idx = lob["seats"].index(seat)
        if idx != lob["turn_idx"]:
            raise ValueError("It's not your turn.")
        if seat["folded"] or seat["all_in"]:
            raise ValueError("You can't act right now.")

        act = str(action or "").strip().lower()
        to_call = max(0, lob["current_bet"] - seat["round_bet"])

        if act == "fold":
            seat["folded"] = True
            seat["acted"] = True
            seat["last_action"] = "Fold"
        elif act == "check":
            if to_call > 0:
                raise ValueError(f"You need to call {to_call:,}, raise, or fold.")
            seat["acted"] = True
            seat["last_action"] = "Check"
        elif act == "call":
            paid = min(seat["chips"], to_call)
            seat["chips"] -= paid
            seat["bet"] += paid
            seat["round_bet"] += paid
            lob["pot"] += paid
            if seat["chips"] == 0:
                seat["all_in"] = True
                seat["last_action"] = f"All-In {paid:,}"
            else:
                seat["last_action"] = f"Call {paid:,}" if paid > 0 else "Check"
            seat["acted"] = True
        elif act in ("raise", "bet", "allin"):
            if act == "allin":
                add = seat["chips"]
            else:
                try:
                    add_above_call = int(amount or lob["min_raise"])
                except (TypeError, ValueError):
                    add_above_call = lob["min_raise"]
                add_above_call = max(lob["min_raise"], add_above_call)
                add = min(seat["chips"], to_call + add_above_call)
            if add <= 0:
                raise ValueError("No chips left to bet.")
            seat["chips"] -= add
            seat["bet"] += add
            seat["round_bet"] += add
            lob["pot"] += add
            if seat["round_bet"] > lob["current_bet"]:
                raise_delta = seat["round_bet"] - lob["current_bet"]
                lob["min_raise"] = max(lob["min_raise"], raise_delta)
                lob["current_bet"] = seat["round_bet"]
                for other in lob["seats"]:
                    if other is not seat and not other["folded"] and not other["all_in"]:
                        other["acted"] = False
            if seat["chips"] == 0:
                seat["all_in"] = True
                seat["last_action"] = f"All-In {seat['round_bet']:,}"
            else:
                seat["last_action"] = f"Raise to {seat['round_bet']:,}"
            seat["acted"] = True
        else:
            raise ValueError("Action must be fold, check, call, raise, or allin.")

        lob["log"] = (lob["log"] + [f"{seat['name']}: {seat['last_action']}"])[-30:]
        self._poker_advance(lob)

    def _poker_advance(self, lob: dict) -> None:
        if lob["phase"] == "waiting":
            return
        in_hand = [s for s in lob["seats"] if not s["folded"]]
        if len(in_hand) <= 1:
            self._poker_showdown(lob)
            return

        can_act = [s for s in in_hand if not s["all_in"]]
        round_done = all(s["acted"] and s["round_bet"] == lob["current_bet"] for s in can_act)

        if round_done or len(can_act) <= 1 and all(s["round_bet"] >= lob["current_bet"] or s["all_in"] for s in in_hand):
            # Advance street
            for s in lob["seats"]:
                s["round_bet"] = 0
                s["acted"] = False
            lob["current_bet"] = 0
            lob["min_raise"] = lob["min_bet"]

            if lob["phase"] == "preflop":
                lob["board"].extend([lob["deck"].pop(), lob["deck"].pop(), lob["deck"].pop()])
                lob["phase"] = "flop"
                lob["log"] = (lob["log"] + [f"Flop: {' '.join(lob['board'])}"])[-30:]
            elif lob["phase"] == "flop":
                lob["board"].append(lob["deck"].pop())
                lob["phase"] = "turn"
                lob["log"] = (lob["log"] + [f"Turn: {lob['board'][-1]}"])[-30:]
            elif lob["phase"] == "turn":
                lob["board"].append(lob["deck"].pop())
                lob["phase"] = "river"
                lob["log"] = (lob["log"] + [f"River: {lob['board'][-1]}"])[-30:]
            else:
                self._poker_showdown(lob)
                return

            # If fewer than 2 players can still bet (everyone all-in), run out remaining board
            if len([s for s in in_hand if not s["all_in"]]) < 2:
                while len(lob["board"]) < 5:
                    lob["board"].append(lob["deck"].pop())
                self._poker_showdown(lob)
                return

            # Find first active player after dealer
            n = len(lob["seats"])
            for offset in range(1, n + 1):
                i = (lob["dealer_idx"] + offset) % n
                st = lob["seats"][i]
                if not st["folded"] and not st["all_in"]:
                    lob["turn_idx"] = i
                    break
            self._poker_run_bots(lob)
            return

        # Next player in same street
        n = len(lob["seats"])
        for offset in range(1, n + 1):
            i = (lob["turn_idx"] + offset) % n
            st = lob["seats"][i]
            if not st["folded"] and not st["all_in"] and (not st["acted"] or st["round_bet"] < lob["current_bet"]):
                lob["turn_idx"] = i
                break
        self._poker_run_bots(lob)

    def _poker_run_bots(self, lob: dict) -> None:
        guard = 0
        while lob["phase"] != "waiting" and guard < 40:
            guard += 1
            if not (0 <= lob["turn_idx"] < len(lob["seats"])):
                break
            st = lob["seats"][lob["turn_idx"]]
            if not st["bot"] or st["folded"] or st["all_in"]:
                break
            to_call = max(0, lob["current_bet"] - st["round_bet"])
            act, amt = casino.poker_bot_decision(
                st["cards"], lob["board"], to_call, lob["pot"], st["chips"], lob["min_raise"]
            )
            self._poker_act(lob, st, act, amt)

    def _poker_showdown(self, lob: dict) -> None:
        in_hand = [s for s in lob["seats"] if not s["folded"]]
        pot = int(lob["pot"])
        if len(in_hand) == 1:
            w = in_hand[0]
            w["chips"] += pot
            w["outcome"] = f"Won {pot:,} (everyone folded)"
            lob["last_summary"] = f"{w['name']} won {pot:,} chips!"
        else:
            scored = []
            for s in in_hand:
                cat, tb, label = casino.evaluate_poker(s["cards"] + lob["board"])
                s["outcome"] = label
                scored.append(((cat, tb), label, s))
            best_score = max(x[0] for x in scored)
            winners = [x for x in scored if x[0] == best_score]
            share = pot // len(winners)
            rem = pot - share * len(winners)
            names = []
            for i, (_, label, w) in enumerate(winners):
                gain = share + (rem if i == 0 else 0)
                w["chips"] += gain
                w["outcome"] = f"WINNER +{gain:,} ({label})"
                names.append(f"{w['name']} ({label})")
            lob["last_summary"] = f"Pot {pot:,} -> " + ", ".join(names)

        lob["log"] = (lob["log"] + [lob["last_summary"]])[-30:]
        lob["pot"] = 0
        lob["current_bet"] = 0
        lob["phase"] = "waiting"

    # ---- Multiplayer Blackjack Table Logic -------------------------------------------

    def _bj_lobby_start(self, lob: dict) -> None:
        # Bots auto-place standard min_bet; humans must have placed a bet (or auto-bet min_bet SP if they have it)
        for s in lob["seats"]:
            if s["bot"]:
                s["bet"] = lob["min_bet"]
                s["bet_bundle"] = {"total_value": lob["min_bet"], "points": lob["min_bet"], "items": [], "stocks": {}}
            elif s["bet_bundle"] is None:
                # Try convenient auto-bet of min_bet SP if host hits deal immediately
                try:
                    b = self.parse_and_escrow(
                        s["user_id"], {"points": lob["min_bet"]}, f"blackjack table {lob['id']}",
                        min_val=lob["min_bet"], max_val=casino.MAX_BET, lobby_id=lob["id"],
                    )
                    s["bet_bundle"] = b
                    s["bet"] = int(b["total_value"])
                except ValueError:
                    s["bet"] = 0

        playing = [s for s in lob["seats"] if s["bet_bundle"] is not None]
        if not playing:
            raise ValueError("Place a bet first (or make sure you have enough SP for the table minimum).")

        lob["deck"] = casino.new_deck(6)
        lob["dealer_cards"] = [lob["deck"].pop(), lob["deck"].pop()]
        lob["phase"] = "playing"
        lob["last_summary"] = ""

        for s in lob["seats"]:
            if s["bet_bundle"] is None:
                s["hands"] = []
                s["acted"] = True
                s["outcome"] = "Sitting out"
                continue
            cards = [lob["deck"].pop(), lob["deck"].pop()]
            nat = casino.bj_is_natural(cards)
            s["hands"] = [{
                "cards": cards,
                "stake": int(s["bet_bundle"]["total_value"]),
                "extra_sp": 0,
                "doubled": False,
                "from_split": False,
                "done": nat,
                "outcome": "blackjack" if nat else None,
            }]
            s["active_hand"] = 0
            s["acted"] = nat
            s["last_action"] = "Blackjack!" if nat else ""
            s["outcome"] = ""

        # If dealer has natural 21, settle right away
        if casino.bj_is_natural(lob["dealer_cards"]):
            self._bj_lobby_settle(lob)
            return

        lob["turn_idx"] = 0
        self._bj_lobby_advance(lob)

    def _bj_lobby_act(self, lob: dict, seat: dict, action: str) -> None:
        idx = lob["seats"].index(seat)
        if idx != lob["turn_idx"]:
            raise ValueError("Wait for your seat's turn.")
        hidx = int(seat["active_hand"])
        hand = seat["hands"][hidx]
        if hand["done"]:
            raise ValueError("Your hand is done.")

        act = str(action or "").strip().lower()
        if act == "hit":
            hand["cards"].append(lob["deck"].pop())
            if casino.bj_value(hand["cards"])[0] >= 21:
                hand["done"] = True
            seat["last_action"] = "Hit"
        elif act == "stand":
            hand["done"] = True
            seat["last_action"] = "Stand"
        elif act == "double":
            if len(hand["cards"]) != 2 or hand["doubled"]:
                raise ValueError("Double only allowed on opening 2 cards.")
            add = int(hand["stake"])
            if not seat["bot"]:
                if self.db.points(seat["user_id"]) < add:
                    raise ValueError(f"Need {add:,} SP in wallet to double down.")
                with self.db.db:
                    self.db.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (add, seat["user_id"]))
                    self.db.db.execute(
                        "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                        (seat["user_id"], -add, f"casino: blackjack table double ({lob['id']})", _now_iso()),
                    )
            hand["extra_sp"] = int(hand.get("extra_sp", 0)) + add
            hand["stake"] += add
            hand["doubled"] = True
            hand["cards"].append(lob["deck"].pop())
            hand["done"] = True
            seat["last_action"] = "Double"
        elif act == "split":
            if len(seat["hands"]) != 1 or not casino.bj_can_split(hand["cards"]):
                raise ValueError("You can only split a matching opening pair.")
            add = int(hand["stake"])
            if not seat["bot"]:
                if self.db.points(seat["user_id"]) < add:
                    raise ValueError(f"Need {add:,} SP in wallet to split.")
                with self.db.db:
                    self.db.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (add, seat["user_id"]))
                    self.db.db.execute(
                        "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                        (seat["user_id"], -add, f"casino: blackjack table split ({lob['id']})", _now_iso()),
                    )
            c0, c1 = hand["cards"]
            seat["hands"] = [
                {"cards": [c0, lob["deck"].pop()], "stake": add, "extra_sp": 0, "doubled": False, "from_split": True, "done": False},
                {"cards": [c1, lob["deck"].pop()], "stake": add, "extra_sp": add, "doubled": False, "from_split": True, "done": False},
            ]
            seat["last_action"] = "Split"
        else:
            raise ValueError("Action must be hit, stand, double, or split.")

        while seat["active_hand"] < len(seat["hands"]) and seat["hands"][seat["active_hand"]]["done"]:
            seat["active_hand"] += 1
        if seat["active_hand"] >= len(seat["hands"]):
            seat["acted"] = True

        self._bj_lobby_advance(lob)

    def _bj_lobby_advance(self, lob: dict) -> None:
        if lob["phase"] == "waiting":
            return
        guard = 0
        while guard < 40:
            guard += 1
            nxt = next((i for i, s in enumerate(lob["seats"]) if s["hands"] and not s["acted"]), None)
            if nxt is None:
                self._bj_lobby_settle(lob)
                return
            lob["turn_idx"] = nxt
            st = lob["seats"][nxt]
            if st["bot"]:
                h = st["hands"][st["active_hand"]]
                mv = casino.bj_bot_decision(h["cards"], lob["dealer_cards"][0])
                self._bj_lobby_act(lob, st, mv)
            else:
                return

    def _bj_lobby_settle(self, lob: dict) -> None:
        any_live = any(
            casino.bj_value(h["cards"])[0] <= 21
            for s in lob["seats"] for h in s["hands"]
        )
        if any_live:
            casino.bj_dealer_play(lob["dealer_cards"], lob["deck"])
        dtot, _ = casino.bj_value(lob["dealer_cards"])
        summaries = []
        for s in lob["seats"]:
            if not s["hands"] or s["bet_bundle"] is None:
                continue
            total_stake = sum(int(h["stake"]) for h in s["hands"])
            extra_sp = sum(int(h.get("extra_sp", 0)) for h in s["hands"])
            total_payout = 0
            tags = []
            for h in s["hands"]:
                mult, tag = casino.bj_hand_multiplier(h["cards"], lob["dealer_cards"], from_split=h.get("from_split", False))
                h["outcome"] = tag
                total_payout += int(round(int(h["stake"]) * mult))
                tags.append(tag)
            eff_mult = (total_payout / total_stake) if total_stake > 0 else 0.0
            s["outcome"] = f"{'/'.join(tags)} ({total_payout:,})"
            summaries.append(f"{s['name']}: {'/'.join(tags)}")
            if not s["bot"]:
                self.settle_house_wager(
                    s["user_id"], s["bet_bundle"], eff_mult, "blackjack_table",
                    f"Table {lob['name']}: {', '.join(tags)} vs dealer {dtot}",
                    extra_sp_stake=extra_sp,
                )
                with self.db.db:
                    self._mark_escrows_settled_tx(lob["id"], s["user_id"])
            s["bet_bundle"] = None
            s["bet"] = 0

        lob["last_summary"] = f"Dealer {dtot} · " + " · ".join(summaries)
        lob["log"] = (lob["log"] + [lob["last_summary"]])[-30:]
        lob["phase"] = "waiting"

    # ---- 3-Card Asset Showdown (PvP Physical Pot!) Logic -----------------------------

    def _showdown_start(self, lob: dict) -> None:
        for s in lob["seats"]:
            if s["bot"]:
                s["bet"] = lob["min_bet"]
                s["bet_bundle"] = {"total_value": lob["min_bet"], "points": lob["min_bet"], "items": [], "stocks": {}}
            elif s["bet_bundle"] is None:
                try:
                    b = self.parse_and_escrow(
                        s["user_id"], {"points": lob["min_bet"]}, f"showdown ante {lob['id']}",
                        min_val=lob["min_bet"], max_val=casino.MAX_BET, lobby_id=lob["id"],
                    )
                    s["bet_bundle"] = b
                    s["bet"] = int(b["total_value"])
                except ValueError:
                    s["bet"] = 0

        playing = [s for s in lob["seats"] if s["bet_bundle"] is not None]
        if len(playing) < 2:
            raise ValueError("Need at least 2 seated players (or bots) with antes to deal Showdown.")

        lob["deck"] = casino.new_deck(1)
        lob["pot"] = 0
        lob["pot_items"] = []
        lob["pot_stocks"] = {}
        lob["current_bet"] = 0
        lob["phase"] = "betting"
        lob["last_summary"] = ""

        for s in lob["seats"]:
            if s["bet_bundle"] is None:
                s["cards"] = []
                s["folded"] = True
                s["acted"] = True
                s["outcome"] = "Sitting out"
                continue
            b = s["bet_bundle"]
            lob["pot"] += int(b["total_value"])
            lob["pot_items"].extend(b.get("items", []))
            for sym, info in (b.get("stocks") or {}).items():
                if sym in lob["pot_stocks"]:
                    lob["pot_stocks"][sym]["shares"] += int(info["shares"])
                else:
                    lob["pot_stocks"][sym] = dict(info)
            s["cards"] = [lob["deck"].pop(), lob["deck"].pop(), lob["deck"].pop()]
            s["round_bet"] = 0
            s["folded"] = False
            s["acted"] = False
            s["last_action"] = f"Ante {b['total_value']:,}"
            s["outcome"] = ""

        lob["turn_idx"] = next(i for i, s in enumerate(lob["seats"]) if not s["folded"])
        lob["log"] = (lob["log"] + [f"3-Card Showdown #{lob['hand_num']}: {lob['pot']:,} SP pot ({len(lob['pot_items'])} skins)."])[-30:]
        self._showdown_run_bots(lob)

    def _showdown_act(self, lob: dict, seat: dict, action: str) -> None:
        idx = lob["seats"].index(seat)
        if idx != lob["turn_idx"]:
            raise ValueError("Not your turn.")
        act = str(action or "").strip().lower()
        to_call = max(0, lob["current_bet"] - seat["round_bet"])

        if act == "fold":
            seat["folded"] = True
            seat["acted"] = True
            seat["last_action"] = "Fold"
        elif act == "check":
            if to_call > 0:
                raise ValueError(f"Call {to_call:,} SP or fold.")
            seat["acted"] = True
            seat["last_action"] = "Check"
        elif act in ("bet", "call"):
            add = lob["min_bet"] if (act == "bet" and to_call == 0) else to_call
            if add > 0 and not seat["bot"]:
                if self.db.points(seat["user_id"]) < add:
                    raise ValueError(f"Need {add:,} SP in wallet to {act}.")
                with self.db.db:
                    self.db.db.execute("UPDATE users SET points = points - ? WHERE id = ?", (add, seat["user_id"]))
                    self.db.db.execute(
                        "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                        (seat["user_id"], -add, f"casino: showdown {act} ({lob['id']})", _now_iso()),
                    )
            seat["round_bet"] += add
            seat["bet"] += add
            lob["pot"] += add
            if seat["round_bet"] > lob["current_bet"]:
                lob["current_bet"] = seat["round_bet"]
                for other in lob["seats"]:
                    if other is not seat and not other["folded"]:
                        other["acted"] = False
            seat["acted"] = True
            seat["last_action"] = f"{act.title()} {add:,}" if add > 0 else "Check"
        else:
            raise ValueError("Action must be check, bet, call, or fold.")

        lob["log"] = (lob["log"] + [f"{seat['name']}: {seat['last_action']}"])[-30:]
        self._showdown_advance(lob)

    def _showdown_advance(self, lob: dict) -> None:
        if lob["phase"] == "waiting":
            return
        alive = [s for s in lob["seats"] if not s["folded"]]
        if len(alive) <= 1 or all(s["acted"] and s["round_bet"] == lob["current_bet"] for s in alive):
            self._showdown_settle(lob)
            return
        n = len(lob["seats"])
        for offset in range(1, n + 1):
            i = (lob["turn_idx"] + offset) % n
            st = lob["seats"][i]
            if not st["folded"] and (not st["acted"] or st["round_bet"] < lob["current_bet"]):
                lob["turn_idx"] = i
                break
        self._showdown_run_bots(lob)

    def _showdown_run_bots(self, lob: dict) -> None:
        guard = 0
        while lob["phase"] != "waiting" and guard < 30:
            guard += 1
            st = lob["seats"][lob["turn_idx"]]
            if not st["bot"] or st["folded"]:
                break
            to_call = max(0, lob["current_bet"] - st["round_bet"])
            act, _ = casino.showdown_bot_decision(st["cards"], to_call, 999_999, lob["min_bet"])
            self._showdown_act(lob, st, act)

    def _showdown_settle(self, lob: dict) -> None:
        alive = [s for s in lob["seats"] if not s["folded"]]
        pot = int(lob["pot"])
        now_str = _now_iso()

        if len(alive) == 1:
            winners = [(alive[0], "Uncontested")]
        else:
            scored = []
            for s in alive:
                cat, tb, label = casino.evaluate_3card(s["cards"])
                s["outcome"] = label
                scored.append(((cat, tb), label, s))
            best = max(x[0] for x in scored)
            winners = [(s, label) for sc, label, s in scored if sc == best]

        share = pot // len(winners)
        rem = pot - share * len(winners)
        win_ids = {w["seat_id"] for w, _ in winners}

        # Award physical assets (items & stocks in the pot) to the winning human(s), deducting value from cash share!
        pot_items = list(lob["pot_items"])
        pot_stocks = {k: dict(v) for k, v in lob["pot_stocks"].items()}

        with self.db.db:
            for i, (w, label) in enumerate(winners):
                gain = share + (rem if i == 0 else 0)
                w["outcome"] = f"WON {gain:,} ({label})"
                if not w["bot"]:
                    uid = w["user_id"]
                    rem_val = gain
                    won_items = []
                    kept_items = []
                    for it in pot_items:
                        iv = cos.item_value(it)
                        if rem_val >= iv:
                            self.db.grant(uid, it, commit=False)
                            won_items.append(it)
                            rem_val -= iv
                        else:
                            kept_items.append(it)
                    pot_items = kept_items

                    for sym in list(pot_stocks.keys()):
                        info = pot_stocks[sym]
                        px = int(info["price"])
                        sh = int(info["shares"])
                        take = min(sh, rem_val // max(1, px))
                        if take > 0:
                            self._credit_stocks_tx(uid, sym, take, float(px))
                            rem_val -= take * px
                            info["shares"] -= take
                        if info["shares"] <= 0:
                            del pot_stocks[sym]

                    if rem_val > 0:
                        self.db.db.execute("UPDATE users SET points = points + ? WHERE id = ?", (rem_val, uid))
                        self.db.db.execute(
                            "INSERT INTO ledger (user_id, amount, reason, created) VALUES (?, ?, ?, ?)",
                            (uid, rem_val, f"casino: showdown win ({lob['id']})", now_str),
                        )

            # Log history & clear escrows for all participating humans
            for s in lob["seats"]:
                if not s["bot"] and s["bet_bundle"] is not None:
                    stake = int(s["bet"])
                    payout = (share + (rem if winners[0][0] is s else 0)) if s["seat_id"] in win_ids else 0
                    self._log_history_tx(
                        s["user_id"], "showdown", stake, payout, payout - stake,
                        s["bet_bundle"], f"3-Card Showdown ({s['outcome'] or 'Folded'})", now_str,
                    )
                    self._mark_escrows_settled_tx(lob["id"], s["user_id"])
                s["bet_bundle"] = None
                s["bet"] = 0

        lob["last_summary"] = f"Pot {pot:,} -> " + ", ".join(f"{w['name']} ({lbl})" for w, lbl in winners)
        lob["log"] = (lob["log"] + [lob["last_summary"]])[-30:]
        lob["pot"] = 0
        lob["pot_items"] = []
        lob["pot_stocks"] = {}
        lob["phase"] = "waiting"

    # ---- Sanitized per-viewer lobby snapshot -----------------------------------------

    def lobby_view(self, lobby_id: str, viewer_id: int | None = None) -> dict:
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            raise LookupError("Casino table not found.")
        reveal_all = lob["phase"] == "waiting"

        seats_out = []
        for i, s in enumerate(lob["seats"]):
            is_me = (not s["bot"]) and (viewer_id is not None) and (s["user_id"] == viewer_id)
            show_cards = is_me or (reveal_all and not s["folded"])
            cards = list(s["cards"]) if show_cards else ["??" for _ in s["cards"]]

            hand_label = ""
            if show_cards and s["cards"]:
                if lob["game"] == "poker":
                    _, _, hand_label = casino.evaluate_poker(s["cards"] + lob["board"])
                elif lob["game"] == "showdown" and len(s["cards"]) == 3:
                    _, _, hand_label = casino.evaluate_3card(s["cards"])

            bj_hands = []
            for h in s.get("hands", []):
                val, soft = casino.bj_value(h["cards"])
                bj_hands.append({
                    "cards": h["cards"],
                    "value": val,
                    "soft": soft,
                    "stake": h["stake"],
                    "done": h["done"],
                    "outcome": h.get("outcome"),
                })

            seats_out.append({
                "index": i,
                "name": s["name"],
                "avatar": s["avatar"],
                "bot": s["bot"],
                "is_me": is_me,
                "chips": s["chips"],
                "buyin": s["buyin_value"],
                "bet": s["bet"],
                "round_bet": s["round_bet"],
                "folded": s["folded"],
                "all_in": s["all_in"],
                "is_turn": lob["phase"] != "waiting" and i == lob["turn_idx"],
                "cards": cards,
                "hand_label": hand_label,
                "hands": bj_hands,
                "active_hand": s.get("active_hand", 0),
                "escrow_items": list(s["escrow_items"]),
                "escrow_stocks": {k: int(v["shares"]) for k, v in (s.get("escrow_stocks") or {}).items()},
                "has_bet": s.get("bet_bundle") is not None,
                "last_action": s["last_action"],
                "outcome": s["outcome"],
            })

        dealer_shown = []
        dealer_val = 0
        if lob["game"] == "blackjack" and lob["dealer_cards"]:
            if reveal_all:
                dealer_shown = list(lob["dealer_cards"])
                dealer_val, _ = casino.bj_value(dealer_shown)
            else:
                dealer_shown = [lob["dealer_cards"][0], "??"]
                dealer_val, _ = casino.bj_value([lob["dealer_cards"][0]])

        my_seat = next((s for s in seats_out if s["is_me"]), None)
        to_call = max(0, lob["current_bet"] - my_seat["round_bet"]) if my_seat else 0

        return {
            "id": lob["id"],
            "name": lob["name"],
            "game": lob["game"],
            "host": lob["host_name"],
            "is_host": viewer_id is not None and lob["host_id"] == viewer_id,
            "min_bet": lob["min_bet"],
            "max_players": lob["max_players"],
            "bots": lob["bot_count"],
            "phase": lob["phase"],
            "hand_num": lob["hand_num"],
            "pot": lob["pot"],
            "current_bet": lob["current_bet"],
            "min_raise": lob["min_raise"],
            "to_call": to_call,
            "board": list(lob["board"]),
            "dealer": dealer_shown,
            "dealer_value": dealer_val,
            "pot_items": list(lob["pot_items"]) + list(lob["table_items"]),
            "pot_stocks": {
                k: int(v["shares"])
                for k, v in {**lob["table_stocks"], **lob["pot_stocks"]}.items()
            },
            "seats": seats_out,
            "seated": my_seat is not None,
            "my_turn": bool(my_seat and my_seat["is_turn"]),
            "last_summary": lob["last_summary"],
            "log": list(lob["log"][-10:]),
            "assets": self.player_assets(viewer_id) if viewer_id is not None else None,
        }

    def lobby_member_ids(self, lobby_id: str) -> list[int]:
        lob = self.lobbies.get(lobby_id.upper())
        if not lob:
            return []
        return [int(s["user_id"]) for s in lob["seats"] if not s["bot"] and s["user_id"] is not None]
