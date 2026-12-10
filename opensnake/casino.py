"""OpenSnake Casino: pure game rules, hand evaluators, paytables, and bot AI.

Everything is virtual snake points, tradeable skins/packs, and virtual bank stock shares:
no real money is ever involved.
"""

from __future__ import annotations

import itertools
import math
import secrets
from collections import Counter

RNG = secrets.SystemRandom()

# ---- wager & economy constants -------------------------------------------------------

MIN_BET = 10
MAX_BET = 2_000_000
MAX_WAGER_ITEMS = 8
MAX_LOBBIES_PER_USER = 2
LOBBY_MAX_PLAYERS = 6
LOBBY_IDLE_TIMEOUT = 1800  # 30 minutes

# ---- standard 52-card deck -----------------------------------------------------------

RANKS = "23456789TJQKA"
SUITS = "SHDC"  # Spades, Hearts, Diamonds, Clubs
RANK_VAL = {r: i + 2 for i, r in enumerate(RANKS)}
RANK_NAME = {
    2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven",
    8: "Eight", 9: "Nine", 10: "Ten", 11: "Jack", 12: "Queen", 13: "King", 14: "Ace",
}
RANK_PLURAL = {
    2: "Twos", 3: "Threes", 4: "Fours", 5: "Fives", 6: "Sixes", 7: "Sevens",
    8: "Eights", 9: "Nines", 10: "Tens", 11: "Jacks", 12: "Queens", 13: "Kings", 14: "Aces",
}

POKER_CAT_NAMES = [
    "High Card",
    "One Pair",
    "Two Pair",
    "Three of a Kind",
    "Straight",
    "Flush",
    "Full House",
    "Four of a Kind",
    "Straight Flush",
    "Royal Flush",
]


def new_deck(num_decks: int = 1, rng=RNG) -> list[str]:
    cards = [r + s for _ in range(num_decks) for r in RANKS for s in SUITS]
    rng.shuffle(cards)
    return cards


def card_rank(card: str) -> int:
    return RANK_VAL[card[0]]


def card_suit(card: str) -> str:
    return card[1]


# ---- Texas Hold'em 5-to-7 card evaluator ---------------------------------------------

def _eval_5(cards: tuple[str, ...]) -> tuple[int, tuple[int, ...]]:
    vals = sorted((RANK_VAL[c[0]] for c in cards), reverse=True)
    suits = [c[1] for c in cards]
    flush = len(set(suits)) == 1

    uniq = sorted(set(vals), reverse=True)
    straight_high = 0
    if len(uniq) == 5:
        if uniq[0] - uniq[4] == 4:
            straight_high = uniq[0]
        elif uniq == [14, 5, 4, 3, 2]:
            straight_high = 5

    if flush and straight_high:
        if straight_high == 14:
            return (9, (14,))
        return (8, (straight_high,))

    counts = Counter(vals)
    groups = sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
    pattern = tuple(c for _, c in groups)
    ordered = tuple(v for v, _ in groups)

    if pattern == (4, 1):
        return (7, ordered)
    if pattern == (3, 2):
        return (6, ordered)
    if flush:
        return (5, tuple(vals))
    if straight_high:
        return (4, (straight_high,))
    if pattern == (3, 1, 1):
        return (3, ordered)
    if pattern == (2, 2, 1):
        return (2, ordered)
    if pattern == (2, 1, 1, 1):
        return (1, ordered)
    return (0, tuple(vals))


def evaluate_poker(cards: list[str]) -> tuple[int, tuple[int, ...], str]:
    """Evaluate 5..7 cards for Texas Hold'em. Returns (category, tiebreakers, label)."""
    if len(cards) < 5:
        # Partial hand preview (e.g. 2 hole cards pre-flop)
        vals = sorted((RANK_VAL[c[0]] for c in cards), reverse=True)
        counts = Counter(vals)
        groups = sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
        if groups and groups[0][1] == 2:
            r = groups[0][0]
            return (1, tuple(v for v, _ in groups), f"Pocket {RANK_PLURAL[r]}")
        if vals:
            return (0, tuple(vals), f"{RANK_NAME[vals[0]]} High")
        return (0, (), "No Cards")

    best: tuple[int, tuple[int, ...]] | None = None
    for comb in itertools.combinations(cards, 5):
        score = _eval_5(comb)
        if best is None or score > best:
            best = score
    assert best is not None
    cat, tb = best
    label = format_poker_hand(cat, tb)
    return (cat, tb, label)


def format_poker_hand(cat: int, tb: tuple[int, ...]) -> str:
    if cat == 9:
        return "Royal Flush"
    if cat == 8:
        return f"Straight Flush ({RANK_NAME[tb[0]]}-high)"
    if cat == 7:
        return f"Four of a Kind ({RANK_PLURAL[tb[0]]})"
    if cat == 6:
        return f"Full House ({RANK_PLURAL[tb[0]]} over {RANK_PLURAL[tb[1]]})"
    if cat == 5:
        return f"Flush ({RANK_NAME[tb[0]]}-high)"
    if cat == 4:
        return f"Straight ({RANK_NAME[tb[0]]}-high)"
    if cat == 3:
        return f"Three of a Kind ({RANK_PLURAL[tb[0]]})"
    if cat == 2:
        return f"Two Pair ({RANK_PLURAL[tb[0]]} & {RANK_PLURAL[tb[1]]})"
    if cat == 1:
        return f"Pair of {RANK_PLURAL[tb[0]]}"
    return f"{RANK_NAME[tb[0]]} High" if tb else "High Card"


# ---- 3-Card Showdown (Brag / 3-Card Poker) evaluator ---------------------------------

def evaluate_3card(cards: list[str]) -> tuple[int, tuple[int, ...], str]:
    """Evaluate a 3-card hand: Straight Flush (5) > Trips (4) > Straight (3) > Flush (2) > Pair (1) > High (0)."""
    if len(cards) != 3:
        return (0, (), "Incomplete")
    vals = sorted((RANK_VAL[c[0]] for c in cards), reverse=True)
    suits = [c[1] for c in cards]
    flush = len(set(suits)) == 1
    uniq = sorted(set(vals), reverse=True)

    straight_high = 0
    if len(uniq) == 3:
        if uniq[0] - uniq[2] == 2:
            straight_high = uniq[0]
        elif uniq == [14, 3, 2]:
            straight_high = 3

    counts = Counter(vals)
    groups = sorted(counts.items(), key=lambda kv: (kv[1], kv[0]), reverse=True)
    ordered = tuple(v for v, _ in groups)

    if flush and straight_high:
        return (5, (straight_high,), f"Straight Flush ({RANK_NAME[straight_high]}-high)")
    if groups[0][1] == 3:
        return (4, ordered, f"Three {RANK_PLURAL[ordered[0]]}")
    if straight_high:
        return (3, (straight_high,), f"Straight ({RANK_NAME[straight_high]}-high)")
    if flush:
        return (2, tuple(vals), f"Flush ({RANK_NAME[vals[0]]}-high)")
    if groups[0][1] == 2:
        return (1, ordered, f"Pair of {RANK_PLURAL[ordered[0]]}")
    return (0, tuple(vals), f"{RANK_NAME[vals[0]]} High")


# ---- Blackjack rules -----------------------------------------------------------------

def bj_value(cards: list[str]) -> tuple[int, bool]:
    """Return (best_total, is_soft) for a Blackjack hand."""
    total = 0
    aces = 0
    for c in cards:
        r = c[0]
        if r == "A":
            aces += 1
            total += 11
        elif r in "TJQK":
            total += 10
        else:
            total += int(r)
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total, aces > 0


def bj_is_natural(cards: list[str], from_split: bool = False) -> bool:
    return (not from_split) and len(cards) == 2 and bj_value(cards)[0] == 21


def bj_can_split(cards: list[str]) -> bool:
    if len(cards) != 2:
        return False
    v0 = 10 if cards[0][0] in "TJQK" else (11 if cards[0][0] == "A" else int(cards[0][0]))
    v1 = 10 if cards[1][0] in "TJQK" else (11 if cards[1][0] == "A" else int(cards[1][0]))
    return v0 == v1


def bj_dealer_play(dealer: list[str], deck: list[str]) -> list[str]:
    """Dealer draws until reaching 17+ (stands on all 17s)."""
    while True:
        val, _soft = bj_value(dealer)
        if val >= 17:
            break
        if not deck:
            deck.extend(new_deck(4))
        dealer.append(deck.pop())
    return dealer


def bj_hand_multiplier(
    player_cards: list[str],
    dealer_cards: list[str],
    *,
    surrendered: bool = False,
    from_split: bool = False,
) -> tuple[float, str]:
    """Return (total_return_multiplier, outcome_tag) for a single Blackjack hand."""
    if surrendered:
        return 0.5, "surrender"
    ptot, _ = bj_value(player_cards)
    dtot, _ = bj_value(dealer_cards)
    p_nat = bj_is_natural(player_cards, from_split=from_split)
    d_nat = bj_is_natural(dealer_cards, from_split=False)

    if ptot > 21:
        return 0.0, "bust"
    if p_nat and d_nat:
        return 1.0, "push"
    if p_nat:
        return 2.5, "blackjack"
    if d_nat:
        return 0.0, "dealer_blackjack"
    if dtot > 21:
        return 2.0, "win"
    if ptot > dtot:
        return 2.0, "win"
    if ptot == dtot:
        return 1.0, "push"
    return 0.0, "lose"


# ---- Card Bot AI (for Poker, 3-Card Showdown, Blackjack lobbies) ---------------------

BOT_NAMES = [
    "ViperBot", "CobraAI", "MambaAce", "PythonPro", "BoaDealer", "RattlerBot",
]


def poker_bot_decision(
    hole: list[str],
    board: list[str],
    to_call: int,
    pot: int,
    chips: int,
    min_raise: int,
    rng=RNG,
) -> tuple[str, int]:
    """Decide (action, raise_to_or_amount) for an AI Texas Hold'em seat."""
    if chips <= 0:
        return ("check", 0)

    # Estimate normalized strength in [0.0, 1.0]
    if len(board) < 3:
        r1, r2 = sorted((card_rank(hole[0]), card_rank(hole[1])), reverse=True)
        suited = card_suit(hole[0]) == card_suit(hole[1])
        pair = r1 == r2
        strength = (r1 + r2) / 28.0
        if pair:
            strength = min(0.98, 0.55 + (r1 / 14.0) * 0.42)
        elif suited:
            strength += 0.08
        if abs(r1 - r2) <= 2:
            strength += 0.05
    else:
        cat, tb, _ = evaluate_poker(hole + board)
        base = {0: 0.20, 1: 0.46, 2: 0.68, 3: 0.78, 4: 0.84, 5: 0.88, 6: 0.94, 7: 0.97, 8: 0.99, 9: 1.0}[cat]
        kicker = (tb[0] / 14.0) * 0.10 if tb else 0.0
        strength = min(1.0, base + kicker)

    # Slight personality randomness + rare bluff
    strength = max(0.0, min(1.0, strength + rng.uniform(-0.10, 0.10)))
    bluff = rng.random() < 0.08

    if to_call <= 0:
        if (strength > 0.66 or bluff) and chips > min_raise:
            amt = max(min_raise, min(chips, int(max(pot * rng.uniform(0.45, 0.85), min_raise))))
            return ("raise", amt)
        return ("check", 0)

    pot_odds = to_call / max(1, pot + to_call)
    if strength < pot_odds * 0.85 and not bluff:
        return ("fold", 0)
    if (strength > 0.76 or (bluff and to_call < chips // 3)) and chips > to_call + min_raise:
        amt = max(min_raise, min(chips - to_call, int(max(pot * 0.6, min_raise))))
        return ("raise", amt)
    if to_call >= chips:
        return ("allin", chips) if strength >= 0.45 else ("fold", 0)
    return ("call", to_call)


def showdown_bot_decision(hole: list[str], to_call: int, chips: int, min_bet: int, rng=RNG) -> tuple[str, int]:
    """Decide (action, bet_amount) for a 3-Card Showdown bot."""
    cat, tb, _ = evaluate_3card(hole)
    strength = min(1.0, cat * 0.22 + ((tb[0] / 14.0) * 0.18 if tb else 0.0) + rng.uniform(-0.08, 0.08))
    if to_call <= 0:
        if strength >= 0.42 and chips >= min_bet:
            return ("bet", min(chips, min_bet))
        return ("check", 0)
    if strength >= 0.30 or to_call <= min_bet // 2:
        return ("call", min(chips, to_call))
    return ("fold", 0)


def bj_bot_decision(cards: list[str], dealer_up: str) -> str:
    """Basic-strategy-inspired Blackjack bot move."""
    tot, soft = bj_value(cards)
    dval = 11 if dealer_up[0] == "A" else (10 if dealer_up[0] in "TJQK" else int(dealer_up[0]))
    if soft:
        if tot >= 19:
            return "stand"
        if tot == 18 and dval in (2, 7, 8):
            return "stand"
        return "hit"
    if tot >= 17:
        return "stand"
    if 13 <= tot <= 16 and dval <= 6:
        return "stand"
    if tot == 12 and 4 <= dval <= 6:
        return "stand"
    return "hit"


# ---- Snake Slots (3x3, 5 paylines) ---------------------------------------------------

SLOT_SYMBOLS = [
    # (id, label, color, weight, pay_3, pay_2)
    ("apple", "Golden Apple", "#facc15", 5, 25.0, 2.5),
    ("crown", "Boss Crown", "#fb923c", 7, 14.0, 1.5),
    ("diamond", "Prism Gem", "#38bdf8", 10, 9.0, 1.0),
    ("wild", "Serpent Wild", "#a855f7", 4, 40.0, 3.0),
    ("portal", "Warp Portal", "#818cf8", 14, 5.0, 0.0),
    ("cherry", "Ruby Berry", "#f43f5e", 18, 3.2, 0.0),
    ("key", "Vault Key", "#34d399", 21, 2.2, 0.0),
    ("leaf", "Jungle Leaf", "#4ade80", 24, 1.5, 0.0),
]
SLOT_BY_ID = {s[0]: s for s in SLOT_SYMBOLS}
SLOT_WEIGHTS = [s[3] for s in SLOT_SYMBOLS]
SLOT_IDS = [s[0] for s in SLOT_SYMBOLS]

# 5 paylines on a 3x3 grid (row, col): top, mid, bot, diag-down, diag-up
SLOT_LINES = [
    ("Top Row", [(0, 0), (0, 1), (0, 2)]),
    ("Middle Row", [(1, 0), (1, 1), (1, 2)]),
    ("Bottom Row", [(2, 0), (2, 1), (2, 2)]),
    ("Diagonal Down", [(0, 0), (1, 1), (2, 2)]),
    ("Diagonal Up", [(2, 0), (1, 1), (0, 2)]),
]


def spin_slots(rng=RNG) -> dict:
    """Spin a 3x3 Snake Slots board across 5 paylines. Each line carries 1/5th of stake."""
    grid = [[rng.choices(SLOT_IDS, weights=SLOT_WEIGHTS, k=1)[0] for _ in range(3)] for _ in range(3)]
    wins = []
    total_mult = 0.0
    for idx, (name, coords) in enumerate(SLOT_LINES):
        syms = [grid[r][c] for r, c in coords]
        non_wild = [s for s in syms if s != "wild"]
        if not non_wild:
            sym = "wild"
            line_mult = SLOT_BY_ID["wild"][4]
            match_n = 3
        elif len(set(non_wild)) == 1:
            sym = non_wild[0]
            line_mult = SLOT_BY_ID[sym][4]
            match_n = 3
        elif (syms[0] == syms[1]) or (syms[0] == "wild") or (syms[1] == "wild"):
            sym = syms[1] if syms[0] == "wild" else syms[0]
            if sym == "wild":
                sym = syms[1]
            p2 = SLOT_BY_ID[sym][5]
            line_mult = p2
            match_n = 2 if p2 > 0 else 0
        else:
            sym = ""
            line_mult = 0.0
            match_n = 0

        if line_mult > 0:
            contrib = round(line_mult / len(SLOT_LINES), 4)
            total_mult += contrib
            wins.append({
                "line": idx,
                "name": name,
                "symbol": sym,
                "count": match_n,
                "line_mult": line_mult,
                "total_mult": contrib,
                "coords": coords,
            })

    # Bonus: 3+ Golden Apples anywhere on the board (scatter!)
    apples = sum(1 for row in grid for s in row if s == "apple")
    scatter_mult = 0.0
    if apples >= 3:
        scatter_mult = 3.0 if apples == 3 else (10.0 if apples == 4 else 30.0)
        total_mult += scatter_mult

    total_mult = round(total_mult, 4)
    return {
        "grid": grid,
        "wins": wins,
        "scatter_apples": apples,
        "scatter_mult": scatter_mult,
        "multiplier": total_mult,
    }


# ---- European Roulette (0..36) -------------------------------------------------------

ROULETTE_RED = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
ROULETTE_WHEEL = [
    0, 32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10,
    5, 24, 16, 33, 1, 20, 14, 31, 9, 22, 18, 29, 7, 28, 12, 35, 3, 26,
]

ROULETTE_BETS = {
    "red": ("Red", 2.0),
    "black": ("Black", 2.0),
    "even": ("Even", 2.0),
    "odd": ("Odd", 2.0),
    "low": ("1-18", 2.0),
    "high": ("19-36", 2.0),
    "dozen1": ("1st 12 (1-12)", 3.0),
    "dozen2": ("2nd 12 (13-24)", 3.0),
    "dozen3": ("3rd 12 (25-36)", 3.0),
    "green": ("Zero (0)", 36.0),
    "number": ("Straight Number", 36.0),
}


def roulette_color(n: int) -> str:
    if n == 0:
        return "green"
    return "red" if n in ROULETTE_RED else "black"


def spin_roulette(bet_type: str, number: int | None = None, rng=RNG) -> dict:
    bt = str(bet_type or "").strip().lower()
    if bt not in ROULETTE_BETS:
        raise ValueError("Unknown roulette bet type.")
    target_num = None
    if bt == "number":
        try:
            target_num = int(number)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            raise ValueError("Pick a number from 0 to 36.") from None
        if not 0 <= target_num <= 36:
            raise ValueError("Pick a number from 0 to 36.")
    elif bt == "green":
        target_num = 0

    landed = rng.randint(0, 36)
    color = roulette_color(landed)
    won = False
    if bt == "red":
        won = color == "red"
    elif bt == "black":
        won = color == "black"
    elif bt == "even":
        won = landed > 0 and landed % 2 == 0
    elif bt == "odd":
        won = landed > 0 and landed % 2 == 1
    elif bt == "low":
        won = 1 <= landed <= 18
    elif bt == "high":
        won = 19 <= landed <= 36
    elif bt == "dozen1":
        won = 1 <= landed <= 12
    elif bt == "dozen2":
        won = 13 <= landed <= 24
    elif bt == "dozen3":
        won = 25 <= landed <= 36
    elif bt in ("green", "number"):
        won = landed == target_num

    mult = ROULETTE_BETS[bt][1] if won else 0.0
    return {
        "landed": landed,
        "color": color,
        "bet_type": bt,
        "target_number": target_num,
        "won": won,
        "multiplier": mult,
    }


# ---- Venom Mines (5x5 board) ---------------------------------------------------------

MINES_SIZE = 25
MINES_HOUSE_EDGE = 0.97


def mines_multiplier(mine_count: int, revealed_safe: int) -> float:
    """Exact combinatorial fair multiplier with a 3% house edge."""
    if revealed_safe <= 0:
        return 1.0
    safe_total = MINES_SIZE - mine_count
    if revealed_safe > safe_total:
        revealed_safe = safe_total
    prob = 1.0
    for i in range(revealed_safe):
        prob *= (safe_total - i) / (MINES_SIZE - i)
    if prob <= 0:
        return 1.0
    return round(max(1.01, (1.0 / prob) * MINES_HOUSE_EDGE), 2)


def generate_mines(mine_count: int, rng=RNG) -> list[int]:
    if not 1 <= mine_count <= 20:
        raise ValueError("Choose between 1 and 20 Venom Mines.")
    return sorted(rng.sample(range(MINES_SIZE), mine_count))


# ---- Snake Crash ---------------------------------------------------------------------

CRASH_GROWTH_RATE = 0.085  # m(t) = exp(0.085 * t): ~8.2s -> 2x, ~18.9s -> 5x, ~27s -> 10x
CRASH_MAX_MULT = 100.0


def generate_crash_point(rng=RNG) -> float:
    """Server-authoritative crash point (~97% RTP, 3% instant-crash at 1.00x)."""
    u = rng.random()
    if u < 0.03:
        return 1.00
    raw = 0.97 / max(1e-9, 1.0 - u)
    return round(min(CRASH_MAX_MULT, max(1.01, raw)), 2)


def crash_mult_at(elapsed_sec: float) -> float:
    if elapsed_sec <= 0.0:
        return 1.0
    return round(min(CRASH_MAX_MULT, math.exp(CRASH_GROWTH_RATE * elapsed_sec)), 2)


def crash_time_for(mult: float) -> float:
    if mult <= 1.0:
        return 0.0
    return math.log(min(CRASH_MAX_MULT, mult)) / CRASH_GROWTH_RATE


# ---- Serpent Plinko ------------------------------------------------------------------

PLINKO_TABLES: dict[tuple[int, str], list[float]] = {
    (8, "low"):  [5.6, 2.1, 1.1, 1.0, 0.5, 1.0, 1.1, 2.1, 5.6],
    (8, "med"):  [13.0, 3.0, 1.3, 0.7, 0.4, 0.7, 1.3, 3.0, 13.0],
    (8, "high"): [29.0, 4.0, 1.5, 0.3, 0.2, 0.3, 1.5, 4.0, 29.0],
    (12, "low"):  [10.0, 3.0, 1.6, 1.4, 1.1, 1.0, 0.5, 1.0, 1.1, 1.4, 1.6, 3.0, 10.0],
    (12, "med"):  [33.0, 11.0, 4.0, 2.0, 1.1, 0.6, 0.3, 0.6, 1.1, 2.0, 4.0, 11.0, 33.0],
    (12, "high"): [110.0, 24.0, 8.1, 2.0, 0.7, 0.2, 0.2, 0.2, 0.7, 2.0, 8.1, 24.0, 110.0],
}


def drop_plinko(rows: int = 8, risk: str = "med", rng=RNG) -> dict:
    try:
        r = int(rows)
    except (TypeError, ValueError):
        raise ValueError("Plinko supports 8 or 12 rows.") from None
    rk = str(risk or "med").strip().lower()
    if (r, rk) not in PLINKO_TABLES:
        raise ValueError("Pick 8 or 12 rows and risk low, med, or high.")
    steps = [rng.choice((0, 1)) for _ in range(r)]  # 0 = left, 1 = right
    slot = sum(steps)
    table = PLINKO_TABLES[(r, rk)]
    mult = table[slot]
    return {
        "rows": r,
        "risk": rk,
        "steps": steps,
        "slot": slot,
        "table": table,
        "multiplier": mult,
    }


# ---- catalog export ------------------------------------------------------------------

def casino_catalog() -> dict:
    return {
        "min_bet": MIN_BET,
        "max_bet": MAX_BET,
        "max_wager_items": MAX_WAGER_ITEMS,
        "crash_growth_rate": CRASH_GROWTH_RATE,
        "crash_max_mult": CRASH_MAX_MULT,
        "slot_symbols": [
            {"id": s[0], "name": s[1], "color": s[2], "pay3": s[4], "pay2": s[5]}
            for s in SLOT_SYMBOLS
        ],
        "roulette_wheel": ROULETTE_WHEEL,
        "roulette_red": sorted(ROULETTE_RED),
        "roulette_bets": [
            {"id": k, "name": v[0], "mult": v[1]} for k, v in ROULETTE_BETS.items()
        ],
        "plinko_tables": {
            f"{rows}_{risk}": vals for (rows, risk), vals in PLINKO_TABLES.items()
        },
        "lobby_games": [
            {"id": "poker", "name": "Texas Hold'em Poker", "min_players": 2, "max_players": 6,
             "desc": "No-Limit Texas Hold'em with multi-asset buy-ins (SP, skins, stocks) & optional bots."},
            {"id": "blackjack", "name": "Multiplayer Blackjack", "min_players": 1, "max_players": 5,
             "desc": "Shared shoe & dealer table for up to 5 seats. Bet SP, savings, skins, or stocks."},
            {"id": "showdown", "name": "3-Card Asset Showdown", "min_players": 2, "max_players": 6,
             "desc": "Fast PvP 3-card pot! Ante skins, stocks & SP directly into the pot — winner takes ALL."},
        ],
    }
