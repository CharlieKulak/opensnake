"""OpenSnake Banking System: savings vaults, risk events, credit scores, and loans.

Pure rules and economy constants shared between the server, catalog export, and tests.
Everything is virtual snake points (no real money).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

# ---- deposit accounts & interest -----------------------------------------------------

SAVINGS_DAILY_RATE = 0.03          # 3.0% daily interest on Standard Savings (accrues hourly)
HIGH_YIELD_DAILY_RATE = 0.075      # 7.5% daily interest on High-Yield Risk Vault (accrues hourly)
HIGH_YIELD_LOCK_HOURS = 48.0       # hours after a High-Yield deposit before withdrawal is penalty-free
HIGH_YIELD_EARLY_FEE = 0.10        # 10% early-withdrawal penalty on locked High-Yield funds
INSURED_CAP = 50_000               # Standard Savings up to this amount is 100% SnakeDIC insured
MAX_INTEREST_PRINCIPAL = 2_000_000 # per-bucket principal cap that earns interest
MIN_DEPOSIT = 100
MIN_WITHDRAW = 1
MAX_DEPOSIT = 50_000_000

# ---- bank risk events (heists, market dips, booms) -----------------------------------

RISK_EVENT_INTERVAL_HOURS = 6.0    # how often a global vault risk check runs

RISK_EVENTS = [
    # (kind, weight, title, description, savings_uninsured_delta_range, hy_delta_range)
    ("calm", 42, "Quiet Vault",
     "Vault security held steady and markets were calm. All deposits are untouched.",
     (0.0, 0.0), (0.0, 0.0)),
    ("heist", 24, "Viper Syndicate Heist",
     "The Viper Syndicate breached the outer vaults! Insured Savings (up to 50,000) stayed safe, "
     "but uninsured deposits and High-Yield vaults took losses.",
     (-0.14, -0.06), (-0.18, -0.09)),
    ("dip", 20, "Snake Exchange Flash Crash",
     "Market volatility shook the bank's reserves! Uninsured Savings and High-Yield vaults dipped.",
     (-0.09, -0.04), (-0.14, -0.07)),
    ("boom", 14, "Golden Apple Bull Run",
     "A booming snake market paid out bonus dividends to active vault depositors!",
     (0.01, 0.025), (0.03, 0.06)),
]


def roll_risk_event(rng=random) -> dict:
    """Pick a global bank risk event and its exact percentage deltas."""
    weights = [e[1] for e in RISK_EVENTS]
    kind, _w, title, desc, sav_rng, hy_rng = rng.choices(RISK_EVENTS, weights=weights, k=1)[0]
    sav_delta = round(rng.uniform(*sav_rng), 4) if sav_rng != (0.0, 0.0) else 0.0
    hy_delta = round(rng.uniform(*hy_rng), 4) if hy_rng != (0.0, 0.0) else 0.0
    return {
        "kind": kind,
        "title": title,
        "description": desc,
        "savings_rate": sav_delta,
        "high_yield_rate": hy_delta,
    }


def savings_risk_split(savings: int, high_yield: int) -> dict:
    """How much of a player's bank holdings is insured vs. exposed to risk events."""
    savings = max(0, int(savings))
    high_yield = max(0, int(high_yield))
    insured = min(savings, INSURED_CAP)
    uninsured_savings = max(0, savings - INSURED_CAP)
    uninsured_total = uninsured_savings + high_yield
    total = savings + high_yield
    return {
        "total": total,
        "insured": insured,
        "insured_cap": INSURED_CAP,
        "uninsured_savings": uninsured_savings,
        "uninsured_high_yield": high_yield,
        "at_risk": uninsured_total,
        "at_risk_pct": round((uninsured_total / total) * 100, 1) if total > 0 else 0.0,
    }


def accrued_interest(balance: int, daily_rate: float, elapsed_seconds: float) -> int:
    """Interest earned over ``elapsed_seconds`` on ``balance`` (capped at MAX_INTEREST_PRINCIPAL)."""
    if balance <= 0 or elapsed_seconds <= 0 or daily_rate <= 0:
        return 0
    principal = min(int(balance), MAX_INTEREST_PRINCIPAL)
    days = elapsed_seconds / 86400.0
    # Compound smoothly: principal * ((1 + r)^days - 1)
    earned = principal * (math.pow(1.0 + daily_rate, days) - 1.0)
    return int(math.floor(earned))


# ---- credit score & loans ------------------------------------------------------------

CREDIT_MIN = 300
CREDIT_MAX = 850
CREDIT_START = 620

MIN_LOAN = 500
STARTER_EARNED_THRESHOLD = 500     # accounts below this lifetime earned & 0 repaid loans use starter cap
STARTER_LOAN_CAP = 5_000
LOAN_ORIGINATION_FEE = 0.02        # 2% fee deducted at origination (or added to principal)
LATE_FEE_RATE = 0.05               # 5% late fee per overdue day (up to MAX_LATE_FEE_DAYS)
MAX_LATE_FEE_DAYS = 5
DEFAULT_AFTER_DAYS = 3.0           # days past due before loan enters default
GARNISH_RATE = 0.30                # 30% of positive game earnings garnished while overdue/defaulted

CREDIT_DELTA_ON_TIME = 20
CREDIT_DELTA_EARLY = 28
CREDIT_DELTA_LATE_REPAID = 6
CREDIT_DELTA_OVERDUE = -35
CREDIT_DELTA_DEFAULT = -80


@dataclass(frozen=True)
class CreditTier:
    min_score: int
    name: str
    color: str
    max_loan: int
    daily_rate: float
    max_term_days: int
    max_active_loans: int


CREDIT_TIERS = [
    CreditTier(780, "Excellent", "#22c55e", 500_000, 0.012, 14, 2),
    CreditTier(720, "Very Good", "#38bdf8", 200_000, 0.020, 10, 2),
    CreditTier(650, "Good",      "#a855f7",  75_000, 0.032,  7, 2),
    CreditTier(550, "Fair",      "#f59e0b",  25_000, 0.050,  5, 1),
    CreditTier(300, "Poor",      "#ef4444",   5_000, 0.080,  3, 1),
]


def credit_tier(score: int) -> CreditTier:
    score = max(CREDIT_MIN, min(CREDIT_MAX, int(score)))
    for tier in CREDIT_TIERS:
        if score >= tier.min_score:
            return tier
    return CREDIT_TIERS[-1]


def compute_credit_score(
    *,
    history_points: int = 0,
    on_time_loans: int = 0,
    late_loans: int = 0,
    defaults: int = 0,
    active_debt: int = 0,
    overdue_debt: int = 0,
    bank_balance: int = 0,
    lifetime_earned: int = 0,
    account_age_days: float = 0.0,
) -> dict:
    """Compute a realistic 300-850 credit score with transparent FICO-like factor breakdown."""
    # 1. Payment history (base 70/100; moves with history_points & overdue status)
    pay_score = 70.0 + history_points * 0.45 - (25.0 if overdue_debt > 0 else 0.0)
    pay_score = max(0.0, min(100.0, pay_score))

    # 2. Credit utilization & reserve backing (0-100)
    reserve_basis = max(10_000, bank_balance * 2 + lifetime_earned)
    if active_debt <= 0:
        util_score = 82.0 + min(18.0, (bank_balance / 100_000.0) * 18.0)
    else:
        ratio = active_debt / reserve_basis
        # Low utilization (under 30%) is great; high utilization hurts
        if ratio <= 0.30:
            util_score = 92.0 - ratio * 40.0
        else:
            util_score = max(0.0, 80.0 - (ratio - 0.30) * 100.0)
    util_score = max(0.0, min(100.0, util_score))

    # 3. Account standing: lifetime earned + account age (0-100)
    earn_part = min(65.0, (max(0, lifetime_earned) / 250_000.0) ** 0.45 * 65.0)
    age_part = min(35.0, (max(0.0, account_age_days) / 30.0) ** 0.5 * 35.0)
    standing_score = max(0.0, min(100.0, earn_part + age_part))

    # 4. Credit experience: completed loans + active savings (0-100)
    exp_part = min(75.0, on_time_loans * 15.0 + late_loans * 3.0)
    sav_part = min(25.0, (max(0, bank_balance) / 50_000.0) ** 0.5 * 25.0)
    exp_score = max(0.0, min(100.0, exp_part + sav_part - defaults * 20.0))

    # Weighted composite (0..100) mapped onto 300..850
    weighted = (
        pay_score * 0.35
        + util_score * 0.30
        + standing_score * 0.20
        + exp_score * 0.15
    )
    # Anchor so a fresh account (history=0, earned=0, debt=0, age=0) starts right around 620
    # Fresh weighted = 70*0.35 + 82*0.30 + 0 + 0 = 24.5 + 24.6 = 49.1 -> 300 + 49.1*5.5 = 570
    # Add +50 base calibration offset, clamped to [300, 850]
    raw = CREDIT_MIN + weighted * 5.5 + 50.0
    score = int(round(max(CREDIT_MIN, min(CREDIT_MAX, raw))))
    tier = credit_tier(score)

    # Effective loan limit: starter cap protects against fresh-alt loan abuse
    effective_max = tier.max_loan
    starter_limited = False
    if lifetime_earned < STARTER_EARNED_THRESHOLD and on_time_loans < 1:
        effective_max = min(effective_max, STARTER_LOAN_CAP)
        starter_limited = True
    available_credit = max(0, effective_max - active_debt)

    return {
        "score": score,
        "min": CREDIT_MIN,
        "max": CREDIT_MAX,
        "tier": tier.name,
        "color": tier.color,
        "max_loan": effective_max,
        "tier_max_loan": tier.max_loan,
        "available_credit": available_credit,
        "starter_limited": starter_limited,
        "daily_rate": tier.daily_rate,
        "max_term_days": tier.max_term_days,
        "max_active_loans": tier.max_active_loans,
        "factors": {
            "payment_history": round(pay_score, 1),
            "utilization": round(util_score, 1),
            "account_standing": round(standing_score, 1),
            "credit_experience": round(exp_score, 1),
        },
        "stats": {
            "on_time_loans": on_time_loans,
            "late_loans": late_loans,
            "defaults": defaults,
        },
    }


def loan_interest_accrued(principal: int, daily_rate: float, elapsed_seconds: float) -> int:
    """Simple-daily interest accrued on a loan's remaining principal."""
    if principal <= 0 or elapsed_seconds <= 0 or daily_rate <= 0:
        return 0
    days = elapsed_seconds / 86400.0
    return int(math.ceil(principal * daily_rate * days))


def loan_origination_fee(amount: int) -> int:
    return max(10, int(round(amount * LOAN_ORIGINATION_FEE)))


def bank_catalog() -> dict:
    """Banking constants exported to clients via catalog.json."""
    return {
        "savings_daily_rate": SAVINGS_DAILY_RATE,
        "high_yield_daily_rate": HIGH_YIELD_DAILY_RATE,
        "high_yield_lock_hours": HIGH_YIELD_LOCK_HOURS,
        "high_yield_early_fee": HIGH_YIELD_EARLY_FEE,
        "insured_cap": INSURED_CAP,
        "max_interest_principal": MAX_INTEREST_PRINCIPAL,
        "min_deposit": MIN_DEPOSIT,
        "min_loan": MIN_LOAN,
        "origination_fee": LOAN_ORIGINATION_FEE,
        "late_fee_rate": LATE_FEE_RATE,
        "garnish_rate": GARNISH_RATE,
        "credit_min": CREDIT_MIN,
        "credit_max": CREDIT_MAX,
        "tiers": [
            {
                "min_score": t.min_score,
                "name": t.name,
                "color": t.color,
                "max_loan": t.max_loan,
                "daily_rate": t.daily_rate,
                "max_term_days": t.max_term_days,
                "max_active_loans": t.max_active_loans,
            }
            for t in CREDIT_TIERS
        ],
    }
