"""Banking system tests: vaults, compound interest, risk events, credit scores, loans, and garnishment."""

import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_server import ServerTestCase  # noqa: E402

from opensnake import bank  # noqa: E402


class BankTests(ServerTestCase):
    async def test_deposit_withdraw_and_compound_interest(self):
        token = await self.account("banker")
        db = self.server.db
        uid = db.user_row("banker")["id"]
        db.add_points(uid, 100_000, "test")

        # Require login
        self.assertEqual((await self.get("/api/bank"))[0], 401)

        # Deposit into standard savings via HTTP
        st, res = await self.post("/api/bank/deposit", {"amount": 40_000, "account": "savings"}, token)
        self.assertEqual(st, 200, res)
        self.assertEqual(res["wallet"], 60_000)
        self.assertEqual(res["savings"], 40_000)
        self.assertEqual(res["risk"]["insured"], 40_000)
        self.assertEqual(res["risk"]["at_risk"], 0)

        # Simulate 2 days passing: Standard Savings earns 3%/day compounded
        t0 = datetime.now(timezone.utc) + timedelta(days=2)
        info = db.bank_info(uid, now=t0)
        expected_int = int(40_000 * ((1 + bank.SAVINGS_DAILY_RATE) ** 2 - 1))
        self.assertAlmostEqual(info["savings"] - 40_000, expected_int, delta=2)
        self.assertGreater(info["total_interest_earned"], 2_000)

        # Free withdrawal from Standard Savings
        res_w = db.bank_withdraw(uid, 10_000, "savings", now=t0)
        self.assertEqual(res_w["fee"], 0)
        self.assertEqual(res_w["net"], 10_000)
        self.assertEqual(res_w["wallet"], 70_000)

    async def test_high_yield_lock_early_fee_and_unlock(self):
        await self.account("yielder")
        db = self.server.db
        uid = db.user_row("yielder")["id"]
        db.add_points(uid, 50_000, "test")

        t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        db.bank_deposit(uid, 20_000, "high_yield", now=t0)

        # Withdraw 10,000 after 6 hours (still locked -> 10% early fee)
        t1 = t0 + timedelta(hours=6)
        w1 = db.bank_withdraw(uid, 10_000, "high_yield", now=t1)
        self.assertEqual(w1["fee"], 1_000)
        self.assertEqual(w1["net"], 9_000)

        # After 49 hours (lock expired), withdrawal has 0 fee and accrued 7.5%/day interest
        t2 = t0 + timedelta(hours=49)
        info2 = db.bank_info(uid, now=t2)
        self.assertEqual(info2["hy_lock_seconds"], 0)
        self.assertGreater(info2["high_yield"], 11_000)
        w2 = db.bank_withdraw(uid, 5_000, "high_yield", now=t2)
        self.assertEqual(w2["fee"], 0)
        self.assertEqual(w2["net"], 5_000)

    async def test_insurance_cap_and_bank_risk_events(self):
        await self.account("safe_user")
        await self.account("risky_user")
        db = self.server.db
        u_safe = db.user_row("safe_user")["id"]
        u_risky = db.user_row("risky_user")["id"]
        db.add_points(u_safe, 50_000, "test")
        db.add_points(u_risky, 200_000, "test")

        t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        db.bank_deposit(u_safe, 50_000, "savings", now=t0)          # 100% insured
        db.bank_deposit(u_risky, 100_000, "savings", now=t0)       # 50k insured, 50k uninsured
        db.bank_deposit(u_risky, 50_000, "high_yield", now=t0)     # 50k uninsured

        # Force a Vault Heist
        ev = db.run_bank_risk_event(rng=random.Random(42), now=t0, force_kind="heist")
        self.assertEqual(ev["kind"], "heist")

        # Safe user's 50,000 insured savings is completely untouched!
        info_safe = db.bank_info(u_safe, now=t0)
        self.assertEqual(info_safe["savings"], 50_000)
        self.assertEqual(info_safe["total_risk_lost"], 0)

        # Risky user lost % of uninsured savings (never dipping below 50k) AND % of High-Yield
        info_risky = db.bank_info(u_risky, now=t0)
        self.assertGreaterEqual(info_risky["savings"], 50_000)
        self.assertLess(info_risky["savings"], 100_000)
        self.assertLess(info_risky["high_yield"], 50_000)
        self.assertGreater(info_risky["total_risk_lost"], 0)

        # Force a Bull Run boom
        sav_before = info_safe["savings"]
        ev_boom = db.run_bank_risk_event(rng=random.Random(7), now=t0, force_kind="boom")
        self.assertEqual(ev_boom["kind"], "boom")
        self.assertGreater(db.bank_info(u_safe, now=t0)["savings"], sav_before)

        # Events endpoint exposes global events
        st, evs = await self.get("/api/bank/events")
        self.assertEqual(st, 200)
        self.assertEqual(len(evs["events"]), 2)

    async def test_credit_score_loans_repayment_and_progression(self):
        token = await self.account("borrower")
        db = self.server.db
        uid = db.user_row("borrower")["id"]

        # Brand-new account with 0 earned points has starter limit (5,000)
        st, info0 = await self.get("/api/bank", token)
        self.assertEqual(st, 200)
        self.assertTrue(info0["credit"]["starter_limited"])
        self.assertEqual(info0["credit"]["max_loan"], bank.STARTER_LOAN_CAP)
        start_score = info0["credit"]["score"]
        self.assertGreaterEqual(start_score, 580)

        # Reject loan over starter limit
        st_bad, _ = await self.post("/api/bank/loan/apply", {"amount": 20_000, "term_days": 3}, token)
        self.assertEqual(st_bad, 400)

        # Take a 2,000 starter loan for 4 days
        t0 = datetime.now(timezone.utc)
        loan_res = db.bank_apply_loan(uid, 2_000, 4, now=t0)
        lid = loan_res["loan_id"]
        self.assertEqual(loan_res["principal"], 2_000)
        self.assertEqual(loan_res["fee"], bank.loan_origination_fee(2_000))
        self.assertEqual(loan_res["disbursed"], 2_000 - loan_res["fee"])
        self.assertEqual(loan_res["wallet"], loan_res["disbursed"])

        # Simulate 1 day passing -> interest accrues
        t1 = t0 + timedelta(days=1)
        info1 = db.bank_info(uid, now=t1)
        ln = info1["active_loans"][0]
        self.assertGreater(ln["accrued_interest"], 0)

        # Give enough points to repay in full on time (early!)
        db.add_points(uid, 5_000, "round")  # also unlocks non-starter tier
        rep = db.bank_repay_loan(uid, lid, "all", now=t1)
        self.assertTrue(rep["closed"])
        self.assertEqual(rep["credit_delta"], bank.CREDIT_DELTA_EARLY)
        self.assertGreater(rep["credit"]["score"], start_score)
        self.assertFalse(rep["credit"]["starter_limited"])
        self.assertGreater(rep["credit"]["max_loan"], bank.STARTER_LOAN_CAP)

    async def test_overdue_loan_late_fees_default_and_auto_garnishment(self):
        await self.account("debtor")
        db = self.server.db
        uid = db.user_row("debtor")["id"]
        db.add_points(uid, 2_000, "round")

        t0 = datetime.now(timezone.utc) - timedelta(days=6)
        loan_res = db.bank_apply_loan(uid, 4_000, 2, now=t0)
        score_before = loan_res["credit"]["score"]

        # 6 days later -> 4 days past the 2-day due date => defaulted, late fees charged, credit dropped!
        now = datetime.now(timezone.utc)
        info = db.bank_info(uid, now=now)
        ln = info["active_loans"][0]
        self.assertEqual(ln["status"], "defaulted")
        self.assertGreater(ln["late_fees"], 0)
        self.assertTrue(info["garnishing"])
        self.assertLess(info["credit"]["score"], score_before - 40)

        # Cannot take a new loan while overdue/defaulted
        with self.assertRaises(ValueError):
            db.bank_apply_loan(uid, 500, 2, now=now)

        # Automatic 30% garnishment when earning gameplay points!
        owed_before = ln["total_owed"]
        wallet_before = db.points(uid)
        db.add_points(uid, 1_000, "round")
        owed_after = db.bank_info(uid, now=now)["active_loans"][0]["total_owed"]
        self.assertEqual(owed_before - owed_after, 300)
        self.assertEqual(db.points(uid) - wallet_before, 700)

        # Pay off the rest via garnishment from a large gameplay reward
        db.add_points(uid, 50_000, "story: s1-01")
        info_after = db.bank_info(uid, now=now)
        self.assertEqual(info_after["active_loans"], [])
        self.assertFalse(info_after["garnishing"])
        self.assertEqual(info_after["past_loans"][0]["status"], "repaid_late")

    async def test_bank_entries_do_not_inflate_leaderboard_earned(self):
        await self.account("whale")
        db = self.server.db
        uid = db.user_row("whale")["id"]
        # Take a loan, deposit, earn interest, withdraw — none of these should count as leaderboard 'earned'
        t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
        db.bank_apply_loan(uid, 4_000, 3, now=t0)
        db.bank_deposit(uid, 3_000, "savings", now=t0)
        db.bank_withdraw(uid, 3_000, "savings", now=t0 + timedelta(days=5))
        self.assertEqual(db.rankings(), [])

    async def test_bank_web_ui_is_served(self):
        r = await self.client.get("/bank/")
        self.assertEqual(r.status, 200)
        text = await r.text()
        self.assertIn("OpenSnake Bank", text)
        r_js = await self.client.get("/bank/app.js")
        self.assertEqual(r_js.status, 200)
