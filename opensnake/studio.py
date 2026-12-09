"""OpenSnake Studio: Scratch-style visual block game definitions, validation, and starter templates.

Games are declarative block ASTs (never arbitrary executable code), validated server-side so
they can be safely shared, played, rated, and remixed in the community hub.
"""

from __future__ import annotations

import re
from typing import Any

MAX_TITLE = 60
MIN_TITLE = 3
MAX_DESC = 300
MAX_GAMES_PER_USER = 50
MAX_SCRIPTS = 30
MAX_BLOCKS = 250
MAX_DEPTH = 6
MAX_TAGS = 4

VALID_TAGS = ("arcade", "survival", "puzzle", "chaos", "speed", "bots", "maze", "classic")
VALID_THEMES = ("neon", "forest", "lava", "ice", "retro", "void")
VALID_FOODS = ("any", "apple", "golden", "poison", "boost")
VALID_HITS = ("wall", "bomb", "self", "edge", "bot")
VALID_KEYS = ("space", "w", "a", "s", "d", "up", "down", "left", "right", "shift")
VALID_DIRS = ("up", "down", "left", "right", "random")
VALID_OBJECTS = ("apple", "golden", "poison", "boost", "bomb", "wall", "portal")
VALID_CLEAR = ("all", "food", "walls", "bombs", "portals", "bots")
VALID_COUNT = ("food", "walls", "bombs", "portals", "bots")
VALID_SOUNDS = ("eat", "powerup", "boom", "win", "lose", "portal", "beep")
VALID_CMPS = (">", "<", ">=", "<=", "==")
VALID_AI = ("easy", "aggressive")

HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ]{0,23}$")

HAT_OPS = {"on_start", "on_tick", "on_eat", "on_hit", "on_key", "on_timer", "on_score"}
BLOCK_OPS = {
    "set_speed", "change_speed", "grow", "shrink", "set_snake_color",
    "teleport_random", "teleport_xy", "turn", "give_shield", "reverse_snake", "set_wrap",
    "spawn_random", "spawn_xy", "clear_objects", "spawn_bot", "set_theme",
    "flash_screen", "play_sound",
    "change_score", "set_score", "set_var", "change_var", "show_banner",
    "repeat", "if", "if_else", "wait_ticks", "win_game", "lose_game",
}
COND_OPS = {"score_cmp", "length_cmp", "time_cmp", "var_cmp", "chance", "count_cmp", "has_shield"}


def _clean(text: Any, limit: int) -> str:
    s = "".join(ch for ch in str(text or "") if ch.isprintable())
    return " ".join(s.split()).strip()[:limit].strip()


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_num(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        n = float(val)
    except (TypeError, ValueError):
        return default
    if n != n:  # NaN
        return default
    return max(lo, min(hi, round(n, 3)))


def _color(val: Any, default: str = "#22c55e") -> str:
    s = str(val or "").strip()
    return s.lower() if HEX_COLOR_RE.match(s) else default


def _choice(val: Any, valid: tuple[str, ...], default: str) -> str:
    s = str(val or "").strip().lower()
    return s if s in valid else default


def _var_name(val: Any) -> str:
    s = _clean(val, 24)
    return s if VAR_NAME_RE.match(s) else "score_bonus"


def sanitize_config(raw: Any) -> dict:
    d = raw if isinstance(raw, dict) else {}
    return {
        "width": _clamp_int(d.get("width"), 8, 32, 18),
        "height": _clamp_int(d.get("height"), 8, 24, 14),
        "tick_ms": _clamp_int(d.get("tick_ms"), 50, 350, 130),
        "wrap": bool(d.get("wrap", False)),
        "theme": _choice(d.get("theme"), VALID_THEMES, "neon"),
        "snake_color": _color(d.get("snake_color"), "#22c55e"),
        "start_length": _clamp_int(d.get("start_length"), 2, 12, 3),
        "start_apples": _clamp_int(d.get("start_apples"), 0, 15, 2),
        "goal_score": _clamp_int(d.get("goal_score"), 0, 10000, 0),
    }


def _sanitize_cond(raw: Any) -> dict:
    if not isinstance(raw, dict):
        return {"op": "score_cmp", "cmp": ">=", "value": 10}
    op = str(raw.get("op", ""))
    if op not in COND_OPS:
        return {"op": "score_cmp", "cmp": ">=", "value": 10}
    if op in ("score_cmp", "length_cmp", "time_cmp"):
        return {
            "op": op,
            "cmp": _choice(raw.get("cmp"), VALID_CMPS, ">="),
            "value": _clamp_num(raw.get("value"), -100000, 100000, 10),
        }
    if op == "var_cmp":
        return {
            "op": op,
            "name": _var_name(raw.get("name")),
            "cmp": _choice(raw.get("cmp"), VALID_CMPS, ">="),
            "value": _clamp_num(raw.get("value"), -100000, 100000, 1),
        }
    if op == "chance":
        return {"op": op, "pct": _clamp_int(raw.get("pct"), 1, 100, 25)}
    if op == "count_cmp":
        return {
            "op": op,
            "kind": _choice(raw.get("kind"), VALID_COUNT, "food"),
            "cmp": _choice(raw.get("cmp"), VALID_CMPS, "<"),
            "value": _clamp_int(raw.get("value"), 0, 200, 3),
        }
    return {"op": "has_shield"}


def _sanitize_hat(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Each script must start with a valid hat block.")
    op = str(raw.get("op", ""))
    if op not in HAT_OPS:
        raise ValueError(f"Unknown event hat block: {op!r}.")
    args = raw.get("args") if isinstance(raw.get("args"), dict) else {}
    if op == "on_eat":
        return {"op": op, "args": {"food": _choice(args.get("food"), VALID_FOODS, "any")}}
    if op == "on_hit":
        return {"op": op, "args": {"target": _choice(args.get("target"), VALID_HITS, "wall")}}
    if op == "on_key":
        return {"op": op, "args": {"key": _choice(args.get("key"), VALID_KEYS, "space")}}
    if op == "on_timer":
        return {"op": op, "args": {"seconds": _clamp_num(args.get("seconds"), 0.5, 60.0, 3.0)}}
    if op == "on_score":
        return {"op": op, "args": {"value": _clamp_int(args.get("value"), 1, 100000, 10)}}
    return {"op": op, "args": {}}


def _sanitize_block(raw: Any, counter: list[int], depth: int) -> dict:
    if depth > MAX_DEPTH:
        raise ValueError(f"Blocks are nested too deeply (max {MAX_DEPTH} levels).")
    if not isinstance(raw, dict):
        raise ValueError("Invalid block format.")
    op = str(raw.get("op", ""))
    if op not in BLOCK_OPS:
        raise ValueError(f"Unknown block type: {op!r}.")
    counter[0] += 1
    if counter[0] > MAX_BLOCKS:
        raise ValueError(f"Too many blocks (max {MAX_BLOCKS} per game).")
    args = raw.get("args") if isinstance(raw.get("args"), dict) else {}

    out_args: dict[str, Any] = {}
    if op == "set_speed":
        out_args = {"ms": _clamp_int(args.get("ms"), 45, 400, 120)}
    elif op == "change_speed":
        out_args = {"delta": _clamp_int(args.get("delta"), -100, 100, -5)}
    elif op in ("grow", "shrink"):
        out_args = {"amount": _clamp_int(args.get("amount"), 1, 20, 1)}
    elif op == "set_snake_color":
        out_args = {"color": _color(args.get("color"), "#38bdf8")}
    elif op == "teleport_xy":
        out_args = {"x": _clamp_int(args.get("x"), 0, 31, 5), "y": _clamp_int(args.get("y"), 0, 23, 5)}
    elif op == "turn":
        out_args = {"dir": _choice(args.get("dir"), VALID_DIRS, "random")}
    elif op == "give_shield":
        out_args = {"hits": _clamp_int(args.get("hits"), 1, 20, 1)}
    elif op == "set_wrap":
        out_args = {"enabled": bool(args.get("enabled", True))}
    elif op == "spawn_random":
        out_args = {"kind": _choice(args.get("kind"), VALID_OBJECTS, "apple")}
    elif op == "spawn_xy":
        out_args = {
            "kind": _choice(args.get("kind"), VALID_OBJECTS, "wall"),
            "x": _clamp_int(args.get("x"), 0, 31, 5),
            "y": _clamp_int(args.get("y"), 0, 23, 5),
        }
    elif op == "clear_objects":
        out_args = {"kind": _choice(args.get("kind"), VALID_CLEAR, "walls")}
    elif op == "spawn_bot":
        out_args = {"ai": _choice(args.get("ai"), VALID_AI, "easy"), "color": _color(args.get("color"), "#f97316")}
    elif op == "set_theme":
        out_args = {"theme": _choice(args.get("theme"), VALID_THEMES, "neon")}
    elif op == "flash_screen":
        out_args = {"color": _color(args.get("color"), "#facc15")}
    elif op == "play_sound":
        out_args = {"sound": _choice(args.get("sound"), VALID_SOUNDS, "eat")}
    elif op == "change_score":
        out_args = {"delta": _clamp_int(args.get("delta"), -1000, 1000, 1)}
    elif op == "set_score":
        out_args = {"value": _clamp_int(args.get("value"), -10000, 100000, 0)}
    elif op == "set_var":
        out_args = {"name": _var_name(args.get("name")), "value": _clamp_num(args.get("value"), -100000, 100000, 0)}
    elif op == "change_var":
        out_args = {"name": _var_name(args.get("name")), "delta": _clamp_num(args.get("delta"), -10000, 10000, 1)}
    elif op == "show_banner":
        out_args = {"text": _clean(args.get("text"), 80) or "Nice!"}
    elif op == "wait_ticks":
        out_args = {"ticks": _clamp_int(args.get("ticks"), 1, 100, 3)}
    elif op == "win_game":
        out_args = {"message": _clean(args.get("message"), 80) or "You Win!"}
    elif op == "lose_game":
        out_args = {"message": _clean(args.get("message"), 80) or "Game Over!"}
    elif op == "repeat":
        out_args = {"times": _clamp_int(args.get("times"), 1, 25, 3)}
    elif op in ("if", "if_else"):
        out_args = {"cond": _sanitize_cond(args.get("cond"))}

    block: dict[str, Any] = {"op": op, "args": out_args}
    if op in ("repeat", "if", "if_else"):
        raw_body = raw.get("body") if isinstance(raw.get("body"), list) else []
        block["body"] = [_sanitize_block(b, counter, depth + 1) for b in raw_body]
    if op == "if_else":
        raw_else = raw.get("else_body") if isinstance(raw.get("else_body"), list) else []
        block["else_body"] = [_sanitize_block(b, counter, depth + 1) for b in raw_else]
    return block


def validate_project(data: dict) -> dict:
    """Validate and normalize a Studio game project payload."""
    title = _clean(data.get("title"), MAX_TITLE)
    if len(title) < MIN_TITLE:
        raise ValueError(f"Game title must be at least {MIN_TITLE} characters.")
    description = _clean(data.get("description"), MAX_DESC)
    raw_tags = data.get("tags") if isinstance(data.get("tags"), list) else []
    tags: list[str] = []
    for t in raw_tags:
        s = str(t or "").strip().lower()
        if s in VALID_TAGS and s not in tags:
            tags.append(s)
            if len(tags) >= MAX_TAGS:
                break
    config = sanitize_config(data.get("config"))
    raw_scripts = data.get("scripts")
    if not isinstance(raw_scripts, list):
        raise ValueError("Game must include a scripts list.")
    if len(raw_scripts) > MAX_SCRIPTS:
        raise ValueError(f"Too many scripts (max {MAX_SCRIPTS}).")

    counter = [0]
    scripts = []
    for i, sc in enumerate(raw_scripts):
        if not isinstance(sc, dict):
            raise ValueError("Invalid script entry.")
        hat = _sanitize_hat(sc.get("hat"))
        raw_blocks = sc.get("blocks") if isinstance(sc.get("blocks"), list) else []
        blocks = [_sanitize_block(b, counter, 1) for b in raw_blocks]
        scripts.append({
            "id": _clean(sc.get("id"), 32) or f"s{i + 1}",
            "x": _clamp_int(sc.get("x"), -2000, 4000, 24 + (i % 3) * 320),
            "y": _clamp_int(sc.get("y"), -2000, 4000, 24 + (i // 3) * 240),
            "hat": hat,
            "blocks": blocks,
        })

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "config": config,
        "scripts": scripts,
        "published": bool(data.get("published", True)),
        "block_count": counter[0],
    }


# ---- built-in starter templates ------------------------------------------------------

TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "classic_remix",
        "title": "Neon Golden Snake",
        "description": "Eat apples to grow and speed up. Every bite has a 30% chance to spawn a Golden Apple worth +5!",
        "tags": ["classic", "arcade"],
        "config": {
            "width": 18, "height": 14, "tick_ms": 130, "wrap": False,
            "theme": "neon", "snake_color": "#22c55e", "start_length": 3, "start_apples": 2, "goal_score": 0,
        },
        "scripts": [
            {
                "id": "start", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "show_banner", "args": {"text": "Eat apples! Watch for Golden Apples (+5)!"}},
                ],
            },
            {
                "id": "eat_apple", "x": 24, "y": 170,
                "hat": {"op": "on_eat", "args": {"food": "apple"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 1}},
                    {"op": "change_speed", "args": {"delta": -2}},
                    {"op": "play_sound", "args": {"sound": "eat"}},
                    {"op": "spawn_random", "args": {"kind": "apple"}},
                    {
                        "op": "if",
                        "args": {"cond": {"op": "chance", "pct": 30}},
                        "body": [
                            {"op": "spawn_random", "args": {"kind": "golden"}},
                        ],
                    },
                ],
            },
            {
                "id": "eat_golden", "x": 380, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "golden"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 5}},
                    {"op": "grow", "args": {"amount": 2}},
                    {"op": "flash_screen", "args": {"color": "#facc15"}},
                    {"op": "play_sound", "args": {"sound": "powerup"}},
                    {"op": "show_banner", "args": {"text": "GOLDEN +5!"}},
                ],
            },
        ],
    },
    {
        "id": "lava_survival",
        "title": "Lava Bomb Survival",
        "description": "Bombs rain down every 3 seconds! Press SPACE to spend 3 energy for an emergency shield + teleport.",
        "tags": ["survival", "chaos"],
        "config": {
            "width": 20, "height": 15, "tick_ms": 115, "wrap": True,
            "theme": "lava", "snake_color": "#f97316", "start_length": 4, "start_apples": 3, "goal_score": 40,
        },
        "scripts": [
            {
                "id": "init", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "set_var", "args": {"name": "energy", "value": 3}},
                    {"op": "give_shield", "args": {"hits": 1}},
                    {"op": "show_banner", "args": {"text": "Survive the bombs! SPACE = Shield Blink"}},
                ],
            },
            {
                "id": "rain", "x": 24, "y": 210,
                "hat": {"op": "on_timer", "args": {"seconds": 3}},
                "blocks": [
                    {"op": "spawn_random", "args": {"kind": "bomb"}},
                    {
                        "op": "if",
                        "args": {"cond": {"op": "count_cmp", "kind": "bombs", "cmp": ">", "value": 12}},
                        "body": [
                            {"op": "clear_objects", "args": {"kind": "bombs"}},
                            {"op": "show_banner", "args": {"text": "Lava wave cleared!"}},
                        ],
                    },
                ],
            },
            {
                "id": "eat", "x": 380, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "any"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 2}},
                    {"op": "change_var", "args": {"name": "energy", "delta": 1}},
                    {"op": "play_sound", "args": {"sound": "eat"}},
                    {"op": "spawn_random", "args": {"kind": "apple"}},
                ],
            },
            {
                "id": "blink", "x": 380, "y": 210,
                "hat": {"op": "on_key", "args": {"key": "space"}},
                "blocks": [
                    {
                        "op": "if",
                        "args": {"cond": {"op": "var_cmp", "name": "energy", "cmp": ">=", "value": 3}},
                        "body": [
                            {"op": "change_var", "args": {"name": "energy", "delta": -3}},
                            {"op": "give_shield", "args": {"hits": 1}},
                            {"op": "teleport_random", "args": {}},
                            {"op": "flash_screen", "args": {"color": "#38bdf8"}},
                            {"op": "play_sound", "args": {"sound": "portal"}},
                        ],
                    },
                ],
            },
            {
                "id": "win", "x": 730, "y": 24,
                "hat": {"op": "on_score", "args": {"value": 40}},
                "blocks": [
                    {"op": "play_sound", "args": {"sound": "win"}},
                    {"op": "win_game", "args": {"message": "You survived the Lava Pit!"}},
                ],
            },
        ],
    },
    {
        "id": "portal_maze",
        "title": "Portal Maze Runner",
        "description": "Warp through portals, dodge shifting walls, and grab 25 points to escape the Void Maze.",
        "tags": ["maze", "puzzle"],
        "config": {
            "width": 18, "height": 14, "tick_ms": 125, "wrap": True,
            "theme": "void", "snake_color": "#a855f7", "start_length": 3, "start_apples": 2, "goal_score": 25,
        },
        "scripts": [
            {
                "id": "setup", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "repeat", "args": {"times": 2}, "body": [
                        {"op": "spawn_random", "args": {"kind": "portal"}},
                    ]},
                    {"op": "repeat", "args": {"times": 10}, "body": [
                        {"op": "spawn_random", "args": {"kind": "wall"}},
                    ]},
                    {"op": "spawn_random", "args": {"kind": "golden"}},
                    {"op": "show_banner", "args": {"text": "Reach 25 points to escape the maze!"}},
                ],
            },
            {
                "id": "eat_any", "x": 380, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "any"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 2}},
                    {"op": "play_sound", "args": {"sound": "eat"}},
                    {"op": "spawn_random", "args": {"kind": "apple"}},
                    {"op": "spawn_random", "args": {"kind": "wall"}},
                ],
            },
            {
                "id": "win_goal", "x": 380, "y": 210,
                "hat": {"op": "on_score", "args": {"value": 25}},
                "blocks": [
                    {"op": "play_sound", "args": {"sound": "win"}},
                    {"op": "win_game", "args": {"message": "Maze Escaped!"}},
                ],
            },
        ],
    },
    {
        "id": "bot_arena",
        "title": "Viper Bot Arena",
        "description": "Share the arena with two hungry bot snakes! Grab blue boosts for shields and outlast them.",
        "tags": ["bots", "arcade"],
        "config": {
            "width": 22, "height": 16, "tick_ms": 110, "wrap": True,
            "theme": "ice", "snake_color": "#38bdf8", "start_length": 4, "start_apples": 4, "goal_score": 0,
        },
        "scripts": [
            {
                "id": "arena_start", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "spawn_bot", "args": {"ai": "easy", "color": "#f43f5e"}},
                    {"op": "spawn_bot", "args": {"ai": "aggressive", "color": "#f59e0b"}},
                    {"op": "spawn_random", "args": {"kind": "boost"}},
                    {"op": "show_banner", "args": {"text": "Outscore the Arena Bots!"}},
                ],
            },
            {
                "id": "eat_food", "x": 380, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "apple"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 1}},
                    {"op": "play_sound", "args": {"sound": "eat"}},
                    {"op": "spawn_random", "args": {"kind": "apple"}},
                ],
            },
            {
                "id": "eat_boost", "x": 380, "y": 190,
                "hat": {"op": "on_eat", "args": {"food": "boost"}},
                "blocks": [
                    {"op": "give_shield", "args": {"hits": 2}},
                    {"op": "change_score", "args": {"delta": 3}},
                    {"op": "flash_screen", "args": {"color": "#38bdf8"}},
                    {"op": "play_sound", "args": {"sound": "powerup"}},
                    {"op": "show_banner", "args": {"text": "SHIELD +2!"}},
                ],
            },
            {
                "id": "boost_spawn", "x": 24, "y": 220,
                "hat": {"op": "on_timer", "args": {"seconds": 6}},
                "blocks": [
                    {"op": "spawn_random", "args": {"kind": "boost"}},
                ],
            },
        ],
    },
    {
        "id": "turbo_rush",
        "title": "30s Turbo Gold Rush",
        "description": "High-speed 30-second sprint! Golden apples rain down fast — hit 50 points before time runs out!",
        "tags": ["speed", "arcade"],
        "config": {
            "width": 16, "height": 12, "tick_ms": 95, "wrap": True,
            "theme": "retro", "snake_color": "#eab308", "start_length": 3, "start_apples": 4, "goal_score": 50,
        },
        "scripts": [
            {
                "id": "rush_start", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "repeat", "args": {"times": 3}, "body": [
                        {"op": "spawn_random", "args": {"kind": "golden"}},
                    ]},
                    {"op": "show_banner", "args": {"text": "30 SECONDS! Get 50 points!"}},
                ],
            },
            {
                "id": "rush_eat", "x": 380, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "any"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 3}},
                    {"op": "change_speed", "args": {"delta": -1}},
                    {"op": "play_sound", "args": {"sound": "powerup"}},
                    {"op": "spawn_random", "args": {"kind": "golden"}},
                ],
            },
            {
                "id": "rush_tick", "x": 24, "y": 210,
                "hat": {"op": "on_tick", "args": {}},
                "blocks": [
                    {
                        "op": "if",
                        "args": {"cond": {"op": "time_cmp", "cmp": ">=", "value": 30}},
                        "body": [
                            {"op": "play_sound", "args": {"sound": "lose"}},
                            {"op": "lose_game", "args": {"message": "Time's up! Try going even faster!"}},
                        ],
                    },
                ],
            },
            {
                "id": "rush_win", "x": 380, "y": 210,
                "hat": {"op": "on_score", "args": {"value": 50}},
                "blocks": [
                    {"op": "play_sound", "args": {"sound": "win"}},
                    {"op": "win_game", "args": {"message": "GOLD RUSH CHAMPION!"}},
                ],
            },
        ],
    },
]
