"""Tests for the OpenSnake Casino: rules, multi-asset escrow, solo games, and card lobbies."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import AioHTTPTestCase

from opensnake import casino, cosmetics as cos
from opensnake.server import Database, Server


class CasinoRulesTest(unittest.TestCase):
    def test_poker_evaluator_ranking(self):
        rf = casino.evaluate_poker(["AS", "KS", "QS", "JS", "TS", "2D", "3C"])
        sf = casino.evaluate_poker(["9H", "8H", "7H", "6H", "5H", "AS", "KD"])
        quads = casino.evaluate_poker(["AC", "AD", "AH", "AS", "KC", "2D", "3S"])
        fh = casino.evaluate_poker(["KC", "KD", "KH", "TS", "TD", "2S", "9C"])
        flush = casino.evaluate_poker(["AS", "JS", "9S", "6S", "2S", "KH", "QD"])
        wheel = casino.evaluate_poker(["AS", "2D", "3C", "4H", "5S", "KH", "QD"])
        trips = casino.evaluate_poker(["8C", "8D", "8H", "AS", "KD", "2S", "4C"])
        two_pair = casino.evaluate_poker(["AC", "AD", "KS", "KH", "9C", "2D", "3S"])
        pair = casino.evaluate_poker(["JC", "JD", "AS", "9H", "5C", "2D", "3S"])
        high = casino.evaluate_poker(["AS", "KD", "9C", "7H", "4S", "2D", "3C"])

        order = [rf, sf, quads, fh, flush, wheel, trips, two_pair, pair, high]
        cats = [x[0] for x in order]
        self.assertEqual(cats, [9, 8, 7, 6, 5, 4, 3, 2, 1, 0])
        self.assertEqual(rf[2], "Royal Flush")
        self.assertIn("Full House", fh[2])

    def test_3card_evaluator(self):
        sf = casino.evaluate_3card(["AS", "2S", "3S"])
        trips = casino.evaluate_3card(["7H", "7D", "7C"])
        straight = casino.evaluate_3card(["QC", "KD", "AH"])
        flush = casino.evaluate_3card(["2D", "9D", "KD"])
        pair = casino.evaluate_3card(["TC", "TH", "4S"])
        high = casino.evaluate_3card(["AS", "9C", "4D"])
        self.assertEqual([x[0] for x in [sf, trips, straight, flush, pair, high]], [5, 4, 3, 2, 1, 0])

    def test_blackjack_math(self):
        self.assertEqual(casino.bj_value(["AS", "KH"]), (21, True))
        self.assertEqual(casino.bj_value(["AS", "9H", "5D"]), (15, False))
        self.assertTrue(casino.bj_is_natural(["AS", "TD"]))
        self.assertFalse(casino.bj_is_natural(["AS", "TD"], from_split=True))
        self.assertEqual(casino.bj_hand_multiplier(["AS", "KH"], ["9D", "8C"]), (2.5, "blackjack"))
        self.assertEqual(casino.bj_hand_multiplier(["TD", "9S"], ["TD", "8S"]), (2.0, "win"))
        self.assertEqual(casino.bj_hand_multiplier(["TD", "8S"], ["TD", "8H"]), (1.0, "push"))
        self.assertEqual(casino.bj_hand_multiplier(["TD", "6S"], ["TD", "9H"], surrendered=True), (0.5, "surrender"))

    def test_mines_and_plinko_and_slots(self):
        m1 = casino.mines_multiplier(3, 1)
        m5 = casino.mines_multiplier(3, 5)
        self.assertGreater(m1, 1.0)
        self.assertGreater(m5, m1)
        p = casino.drop_plinko(12, "high")
        self.assertEqual(len(p["steps"]), 12)
        self.assertEqual(p["slot"], sum(p["steps"]))
        s = casino.spin_slots()
        self.assertEqual(len(s["grid"]), 3)


class CasinoMultiAssetDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")
        self.db.register("alice", "pw123456")
        self.db.register("bob", "pw123456")
        self.u1 = self.db.user_row("alice")["id"]
        self.u2 = self.db.user_row("bob")["id"]
        self.db.add_points(self.u1, 100_000, "test seed")
        self.db.add_points(self.u2, 100_000, "test seed")
        # Give alice a tradeable skin, savings, and stocks
        self.skin = f"skin:{next(s.id for s in cos.SKINS if f'skin:{s.id}' not in cos.UNTRADEABLE)}"
        self.db.grant(self.u1, self.skin)
        self.db.bank_deposit(self.u1, 10_000, "savings")
        self.db.bank_buy_stock(self.u1, "SNKB", 5)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_untradeable_skin_cannot_be_wagered(self):
        untrade = next(iter(cos.UNTRADEABLE))
        self.db.grant(self.u1, untrade)
        with self.assertRaises(ValueError):
            self.db.casino.parse_and_escrow(self.u1, {"items": [untrade]}, "test")

    def test_multi_asset_win_returns_original_assets_and_pays_profit(self):
        skin_val = cos.item_value(self.skin)
        assets_before = self.db.casino.player_assets(self.u1)
        snkb_px = assets_before["stock_prices"]["SNKB"]
        wallet_before = assets_before["wallet"]

        bundle = self.db.casino.parse_and_escrow(
            self.u1,
            {"points": 1_000, "savings": 500, "items": [self.skin], "stocks": {"SNKB": 3}},
            "test win",
        )
        expected_total = 1_000 + 500 + skin_val + 3 * snkb_px
        self.assertEqual(bundle["total_value"], expected_total)
        # Assets are escrowed (removed while in play)
        self.assertEqual(self.db.copies(self.u1, self.skin), 0)

        # Settle at 2.0x win -> skin & 3 SNKB shares return intact, plus SP for cash stake + full profit!
        res = self.db.casino.settle_house_wager(self.u1, bundle, 2.0, "test", "2x win")
        self.assertEqual(res["profit"], expected_total)
        self.assertEqual(self.db.copies(self.u1, self.skin), 1)
        holdings = {s["symbol"]: s["shares"] for s in self.db.casino.player_assets(self.u1)["stocks"]}
        self.assertEqual(holdings["SNKB"], 5)
        # Wallet gained savings(500) + profit(expected_total)
        self.assertEqual(self.db.points(self.u1), wallet_before + 500 + expected_total)

        # Verify casino wins are excluded from gameplay earned rankings and credit income
        self.assertEqual(self.db._lifetime_earned(self.u1), 100_000)  # only test seed counted, not casino win!

    def test_multi_asset_loss_forfeits_staked_assets(self):
        bundle = self.db.casino.parse_and_escrow(
            self.u1,
            {"points": 200, "items": [self.skin], "stocks": {"SNKB": 2}},
            "test loss",
        )
        res = self.db.casino.settle_house_wager(self.u1, bundle, 0.0, "test", "lost")
        self.assertEqual(res["payout_value"], 0)
        self.assertEqual(self.db.copies(self.u1, self.skin), 0)
        holdings = {s["symbol"]: s["shares"] for s in self.db.casino.player_assets(self.u1)["stocks"]}
        self.assertEqual(holdings["SNKB"], 3)

    def test_orphaned_lobby_escrow_refunded_on_restart(self):
        # Create a poker lobby with skin + stocks, then simulate a server restart
        self.db.casino.create_lobby(
            self.u1, "poker", "Restart Test", min_bet=100, bots=1,
            wager={"points": 1_000, "items": [self.skin], "stocks": {"SNKB": 2}},
        )
        self.assertEqual(self.db.copies(self.u1, self.skin), 0)
        db_path = Path(self.tmp.name) / "test.db"
        self.db.close()
        # Re-open database -> should auto-refund orphaned escrow!
        self.db = Database(db_path)
        self.assertEqual(self.db.copies(self.u1, self.skin), 1)
        holdings = {s["symbol"]: s["shares"] for s in self.db.casino.player_assets(self.u1)["stocks"]}
        self.assertEqual(holdings["SNKB"], 5)


class CasinoHttpApiTest(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.srv = Server(Path(self.tmp.name))
        t1 = self.srv.db.register("alice", "pw123456")
        t2 = self.srv.db.register("bob", "pw123456")
        self.u1 = {"id": self.srv.db.user_row("alice")["id"], "token": t1}
        self.u2 = {"id": self.srv.db.user_row("bob")["id"], "token": t2}
        self.srv.db.add_points(self.u1["id"], 100_000, "test seed")
        self.srv.db.add_points(self.u2["id"], 100_000, "test seed")
        self.skin = f"skin:{next(s.id for s in cos.SKINS if f'skin:{s.id}' not in cos.UNTRADEABLE)}"
        self.srv.db.grant(self.u1["id"], self.skin)
        self.srv.db.grant(self.u2["id"], self.skin)
        return self.srv.app()

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.srv.db.close()
        self.tmp.cleanup()

    def auth(self, u):
        return {"Authorization": f"Bearer {u['token']}"}

    async def test_solo_games_and_multiplayer_lobbies(self):
        # 1. Overview
        r = await self.client.get("/api/casino", headers=self.auth(self.u1))
        self.assertEqual(r.status, 200)
        ov = await r.json()
        self.assertIn("assets", ov)
        self.assertEqual(ov["assets"]["wallet"], 100_000)

        # 2. Slots, Roulette, Plinko
        r = await self.client.post("/api/casino/slots/spin", headers=self.auth(self.u1), json={"wager": {"points": 100}})
        self.assertEqual(r.status, 200)
        self.assertIn("grid", await r.json())

        r = await self.client.post("/api/casino/roulette/spin", headers=self.auth(self.u1),
                                   json={"wager": {"points": 100}, "bet_type": "red"})
        self.assertEqual(r.status, 200)
        self.assertIn("landed", await r.json())

        r = await self.client.post("/api/casino/plinko/drop", headers=self.auth(self.u1),
                                   json={"wager": {"points": 100}, "rows": 8, "risk": "med"})
        self.assertEqual(r.status, 200)
        self.assertEqual(len((await r.json())["steps"]), 8)

        # 3. Venom Mines start + reveal
        r = await self.client.post("/api/casino/mines/start", headers=self.auth(self.u1),
                                   json={"wager": {"points": 100}, "mines": 1})
        self.assertEqual(r.status, 200)
        m = await r.json()
        self.assertTrue(m["active"])
        self.assertEqual(m["mines"], [])  # hidden!
        r = await self.client.post("/api/casino/mines/reveal", headers=self.auth(self.u1), json={"tile": 0})
        self.assertEqual(r.status, 200)
        m2 = await r.json()
        if m2["active"]:
            r = await self.client.post("/api/casino/mines/cashout", headers=self.auth(self.u1), json={})
            self.assertEqual(r.status, 200)
            self.assertFalse((await r.json())["active"])

        # 4. Snake Crash start + cashout
        r = await self.client.post("/api/casino/crash/start", headers=self.auth(self.u1),
                                   json={"wager": {"points": 100}})
        self.assertEqual(r.status, 200)
        c = await r.json()
        if c["active"]:
            self.assertIsNone(c["crash_point"])  # never leaked while active!
            r = await self.client.post("/api/casino/crash/cashout", headers=self.auth(self.u1), json={})
            self.assertEqual(r.status, 200)
            self.assertFalse((await r.json())["active"])

        # 5. Solo Blackjack
        r = await self.client.post("/api/casino/blackjack/start", headers=self.auth(self.u1),
                                   json={"wager": {"points": 100}})
        self.assertEqual(r.status, 200)
        bj = await r.json()
        if bj["active"]:
            self.assertEqual(bj["dealer"][1], "??")
            r = await self.client.post("/api/casino/blackjack/action", headers=self.auth(self.u1),
                                       json={"action": "stand"})
            self.assertEqual(r.status, 200)
            self.assertFalse((await r.json())["active"])

        # 6. Multiplayer Texas Hold'em Poker lobby (2 humans + 1 bot, with skin buy-in!)
        r = await self.client.post("/api/casino/lobbies", headers=self.auth(self.u1), json={
            "game": "poker", "name": "High Rollers", "min_bet": 100, "bots": 1,
            "wager": {"points": 1000, "items": [self.skin]},
        })
        self.assertEqual(r.status, 200)
        lob = await r.json()
        lid = lob["id"]

        r = await self.client.post(f"/api/casino/lobbies/{lid}/join", headers=self.auth(self.u2),
                                   json={"wager": {"points": 2000}})
        self.assertEqual(r.status, 200)

        r = await self.client.post(f"/api/casino/lobbies/{lid}/start", headers=self.auth(self.u1), json={})
        self.assertEqual(r.status, 200)
        st = await r.json()
        self.assertEqual(st["phase"], "preflop")
        # Alice sees her own cards, NOT Bob's!
        alice_seat = next(s for s in st["seats"] if s["name"] == "alice")
        bob_seat = next(s for s in st["seats"] if s["name"] == "bob")
        self.assertNotIn("??", alice_seat["cards"])
        self.assertEqual(bob_seat["cards"], ["??", "??"])

        # Both leave cleanly
        r = await self.client.post(f"/api/casino/lobbies/{lid}/leave", headers=self.auth(self.u1), json={})
        self.assertEqual(r.status, 200)
        r = await self.client.post(f"/api/casino/lobbies/{lid}/leave", headers=self.auth(self.u2), json={})
        self.assertEqual(r.status, 200)

        # 7. Multiplayer 3-Card Asset Showdown (2 humans, 0 bots, both ante a skin + SP!)
        # Make sure both have a copy of self.skin
        if self.srv.db.copies(self.u1["id"], self.skin) == 0:
            self.srv.db.grant(self.u1["id"], self.skin)
        r = await self.client.post("/api/casino/lobbies", headers=self.auth(self.u1), json={
            "game": "showdown", "name": "Skin Pot", "min_bet": 100, "bots": 0,
            "wager": {"points": 100, "items": [self.skin]},
        })
        self.assertEqual(r.status, 200)
        sid = (await r.json())["id"]
        r = await self.client.post(f"/api/casino/lobbies/{sid}/join", headers=self.auth(self.u2),
                                   json={"wager": {"points": 100, "items": [self.skin]}})
        self.assertEqual(r.status, 200)
        r = await self.client.post(f"/api/casino/lobbies/{sid}/start", headers=self.auth(self.u1), json={})
        self.assertEqual(r.status, 200)
        st = await r.json()
        self.assertEqual(len(st["pot_items"]), 2)
        # Play to showdown (check/check)
        for _ in range(4):
            if st["phase"] == "waiting":
                break
            turn_seat = next(s for s in st["seats"] if s["is_turn"])
            who = self.u1 if turn_seat["name"] == "alice" else self.u2
            r = await self.client.post(f"/api/casino/lobbies/{sid}/action", headers=self.auth(who),
                                       json={"action": "check"})
            self.assertEqual(r.status, 200)
            st = await r.json()
        self.assertEqual(st["phase"], "waiting")
        # Conservation of skins: total copies of self.skin across alice + bob must equal 2!
        total_skins = self.srv.db.copies(self.u1["id"], self.skin) + self.srv.db.copies(self.u2["id"], self.skin)
        self.assertEqual(total_skins, 2)

        # 8. Built-in /casino/ web UI is served
        r = await self.client.get("/casino/")
        self.assertEqual(r.status, 200)
        self.assertIn("OpenSnake Grand Casino", await r.text())


if __name__ == "__main__":
    unittest.main()
