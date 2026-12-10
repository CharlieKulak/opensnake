"""Export the catalogue (and test data) for clients written in other languages.

Crustacean (Rust) embeds what this writes, so these rules stay the single source
of truth for skins, packs, loot boxes, ranks, modes and speedrun categories:

    python tools/export_catalog.py ../crustacean/assets

Writes:
  catalog.json        everything a game shows or plays by
  golden.json         Python's random numbers and recorded runs, which a client
                      must reproduce exactly (the server re-checks every run by
                      replaying it with these rules)
"""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from opensnake import __version__, bank, casino, cosmetics as cos, story, studio  # noqa: E402
from opensnake.game import game_to_state  # noqa: E402
from opensnake.modes import (CONFLICTS, MODES, SNAKE_COLORS, SPEED_TICKS, VERSUS_MODES,  # noqa: E402
                             VERSUS_SIZES)
from opensnake.speedrun import CATEGORIES, category_def, make_custom, weekly_categories  # noqa: E402



def hexcol(c) -> str | None:
    return None if c is None else "#%02x%02x%02x" % tuple(c)


def catalog() -> dict:
    return {
        "version": __version__,
        "skins": [{"id": s.id, "name": s.name, "rarity": s.rarity, "pattern": s.pattern,
                   "colors": [hexcol(c) for c in s.colors], "outline": hexcol(s.outline), "glow": s.glow,
                   "price": s.price, "series": s.series} for s in cos.SKINS],
        "packs": [{"id": p.id, "name": p.name, "rarity": p.rarity, "swatch": [hexcol(c) for c in p.swatch],
                   "price": p.price} for p in cos.PACKS],
        "crates": [{"id": c.id, "name": c.name, "price": c.price, "color": hexcol(c.color), "odds": c.odds,
                    "series": c.series}
                   for c in cos.CRATES],
        "rarities": [{"id": r, "name": cos.RARITY_NAMES[r], "color": hexcol(cos.RARITY_COLORS[r])}
                     for r in cos.RARITIES],
        "ranks": [{"rp": lo, "name": name, "color": hexcol(col),
                   "rewards": cos.rank_reward_names(i)} for i, (lo, name, col) in enumerate(cos.RANKS)],
        "untradeable": sorted(cos.UNTRADEABLE),
        "story": story.story_def(),
        "pass_only": sorted(cos.PASS_ONLY),
        "avatar_icons": cos.AVATAR_ICONS,
        "avatar_colors": [hexcol(c) for c in cos.AVATAR_COLORS],
        "modes": [{"id": i, "name": n, "desc": d} for i, n, d in MODES],
        "conflicts": CONFLICTS,
        "versus_modes": VERSUS_MODES,
        "versus_sizes": VERSUS_SIZES,
        "speed_ticks": SPEED_TICKS,
        "snake_colors": {k: [hexcol(a), hexcol(b), name] for k, (a, b, name) in SNAKE_COLORS.items()},
        "categories": [{**category_def(c), "desc": c.desc, "accel": c.accel, "min_tick_ms": c.min_tick_ms}
                       for c in CATEGORIES],
        "economy": {"round_base": cos.ROUND_BASE, "round_per_fruit": cos.ROUND_PER_FRUIT,
                    "round_cap": cos.ROUND_CAP, "pr_reward": cos.PR_REWARD, "wr_reward": cos.WR_REWARD,
                    "wr_hold_reward": cos.WR_HOLD_REWARD, "pass_price": cos.PASS_PRICE,
                    "level_xp": cos.LEVEL_XP, "pass_levels": cos.PASS_LEVELS,
                    "market_fee": cos.MARKET_FEE, "market_min": cos.MARKET_MIN_PRICE,
                    "market_max": cos.MARKET_MAX_PRICE, "daily_bonus": cos.DAILY_BONUS,
                    "rarity_value": cos.RARITY_VALUE, "jackpot_countdown": cos.JACKPOT_COUNTDOWN,
                    "jackpot_max_items": cos.JACKPOT_MAX_ITEMS, "bank": bank.bank_catalog()},
        "studio": {"tags": list(studio.VALID_TAGS), "themes": list(studio.VALID_THEMES)},
        "casino": casino.casino_catalog(),
    }


def golden() -> dict:
    """Random numbers and runs the Rust game has to reproduce."""
    rng_cases = []
    for seed in (0, 1, 42, 2 ** 31 - 1, 123456789, 2 ** 40 + 7):
        r = random.Random(seed)
        rng_cases.append({"seed": seed,
                          "u32": [r.getrandbits(32) for _ in range(8)],
                          "randrange": [r.randrange(n) for n in (1, 2, 3, 7, 10, 17, 100, 1000, 12345, 2 ** 31)],
                          "random": [r.random() for _ in range(3)],
                          "choice": [r.choice(["a", "b", "c", "d", "e"]) for _ in range(6)]})
    sys.path.insert(0, str(ROOT / "tests"))
    from test_speedrun import bot_run  # noqa: E402

    cats = list(CATEGORIES) + weekly_categories("2026-W46")[:4] + [
        make_custom(14, 12, ["portal", "key"], 12, 2, 120, "mixed"),
        make_custom(10, 9, ["sokoban"], 4, 1, 130),
        make_custom(12, 11, ["wall", "gate", "dimension", "minesweeper", "magnet"], 10, 2, 110),
        make_custom(10, 9, ["poison", "borderless", "twin", "statue"], 8, 2, 130),
        make_custom(9, 8, ["cheese", "arrow", "shield", "light"], 10, 1, 130),
        make_custom(12, 11, ["wall"], 12, 1, 160, accel=5),
        story.LEVEL_BY_ID["s4-10"].category, story.LEVEL_BY_ID["s8-06"].category, story.LEVEL_BY_ID["s8-05"].category,
    ]
    runs = []
    for c in cats:
        for seed in (1, 7):
            run = bot_run(c, seed, random.Random(seed))
            state = game_to_state(run.game)
            state.pop("events")
            runs.append({"category": category_def(c) | {"accel": c.accel, "min_tick_ms": c.min_tick_ms},
                         "id": c.id, "seed": seed, "inputs": run.inputs, "elapsed": run.elapsed,
                         "time_ms": round(run.elapsed), "finished": run.finished, "splits": run.splits,
                         "state": state})
    # boss duels: a game plays them itself, and the server replays them to check a win
    from opensnake import bots, duel
    duels = []
    for num, seed in ((1, 11), (2, 5), (4, 7), (5, 3), (6, 9), (7, 2), (8, 4), (8, 21)):
        boss = story.BOSS_BY_NUM[num]
        d = duel.Duel(boss, seed)
        d.start()
        rng, inputs = random.Random(seed), []
        while not d.over and d.tick < 6000:
            g = d.you
            if not g.over:
                m = bots.choose(g, 0, rng, "hard")
                if m:
                    inputs.append([d.tick, m])
                    g.input_for(0, m)
            d.step()
            d.clear_events()
        duels.append({"boss": num, "seed": seed, "inputs": inputs, "tick": d.tick, "winner": d.winner, "over": d.over,
                      "sides": [{"body": [[q.x, q.y] for q in s.game.snakes[0].body], "walls": sorted(s.game.walls),
                                 "apples": [[a.x, a.y, int(a.poison)] for a in s.game.apples],
                                 "arrows": sorted([x, y, dd] for (x, y), dd in s.game.arrows.items()),
                                 "sent": s.sent, "best_chain": s.best_chain, "score": s.game.score}
                                for s in d.sides]})
    return {"rng": rng_cases, "runs": runs, "duels": duels}


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT.parent / "crustacean" / "assets")
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(json.dumps(catalog(), indent=1))
    (out / "golden.json").write_text(json.dumps(golden()))
    print(f"Wrote the catalogue and golden data to {out}")


if __name__ == "__main__":
    main()
