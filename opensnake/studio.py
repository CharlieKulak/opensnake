"""OpenSnake Studio: Scratch-style visual block game definitions, asset library
(PNG sprites + synth sounds), NPCs, branching dialogue, movement modes, validation,
and built-in starter templates.

Games are declarative block ASTs + sanitized assets (never arbitrary executable code),
validated server-side so they can be safely shared, played, rated, and remixed.
"""

from __future__ import annotations

import base64
import re
import struct
import zlib
from typing import Any

MAX_TITLE = 60
MIN_TITLE = 3
MAX_DESC = 300
MAX_GAMES_PER_USER = 50
MAX_SCRIPTS = 40
MAX_BLOCKS = 400
MAX_DEPTH = 6
MAX_TAGS = 4

MAX_SPRITES = 24
MAX_SPRITE_BYTES = 48 * 1024
MAX_SPRITE_DIM = 128
MAX_SOUNDS = 24
MAX_SOUND_NOTES = 8
MAX_INITIAL_TILES = 600
MAX_INITIAL_OBJECTS = 160
MAX_INITIAL_NPCS = 24

VALID_TAGS = (
    "arcade", "survival", "puzzle", "chaos", "speed", "bots", "maze", "classic",
    "rpg", "adventure", "shooter",
)
VALID_THEMES = ("pack", "neon", "forest", "lava", "ice", "retro", "void")
VALID_MOVE_MODES = ("snake", "step", "free", "bounce", "car")
VALID_TILES = ("floor", "grass", "water", "lava", "ice", "path", "sand")
VALID_SPRITE_ROLES = ("any", "snake_head", "snake_body", "food", "npc", "wall", "tile", "portrait")
VALID_WAVES = ("sine", "square", "triangle", "saw", "noise")
VALID_NPC_BEHAVIORS = ("idle", "wander", "patrol", "follow", "flee", "chase")
VALID_NPC_MOVES = ("up", "down", "left", "right", "random", "toward_player", "away_player")
VALID_PROJ_TARGETS = ("any", "npc", "bot", "wall")
VALID_FOODS = ("any", "apple", "golden", "poison", "boost")
VALID_HITS = ("wall", "bomb", "self", "edge", "bot", "npc")
VALID_KEYS = ("space", "e", "enter", "q", "shift", "w", "a", "s", "d", "up", "down", "left", "right", "1", "2", "3")
VALID_DIRS = ("up", "down", "left", "right", "random")
VALID_OBJECTS = ("apple", "golden", "poison", "boost", "bomb", "wall", "portal")
VALID_CLEAR = ("all", "food", "walls", "bombs", "portals", "bots", "npcs", "projectiles")
VALID_COUNT = ("food", "walls", "bombs", "portals", "bots", "npcs")
VALID_SOUNDS = ("eat", "powerup", "boom", "win", "lose", "portal", "beep")
VALID_CMPS = (">", "<", ">=", "<=", "==")
VALID_AI = ("easy", "aggressive")

HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_ ]{0,23}$")
SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

HAT_OPS = {
    "on_start", "on_tick", "on_eat", "on_hit", "on_key", "on_timer", "on_score",
    "on_interact", "on_npc_touch", "on_dialogue_choice", "on_fn", "on_projectile_hit", "on_npc_defeat",
}
BLOCK_OPS = {
    # Movement & player customization
    "set_move_mode", "set_speed", "change_speed", "grow", "shrink", "set_snake_color",
    "set_player_sprite", "teleport_random", "teleport_xy", "turn", "dash",
    "give_shield", "reverse_snake", "set_wrap", "set_solid_walls", "set_grow_on_eat",
    "shoot_projectile",
    # World & tiles
    "spawn_random", "spawn_xy", "clear_objects", "set_tile", "clear_tiles",
    "spawn_bot", "set_theme", "flash_screen", "play_sound",
    # NPCs
    "spawn_npc", "move_npc", "set_npc_behavior", "set_npc_sprite", "npc_say",
    "damage_npc", "remove_npc",
    # Dialogue & UI
    "show_dialogue", "close_dialogue", "show_banner",
    # Data & RPG inventory/flags
    "change_score", "set_score", "set_var", "change_var",
    "set_flag", "give_item", "take_item",
    # Control & functions
    "repeat", "if", "if_else", "wait_ticks", "call_fn", "win_game", "lose_game",
}
COND_OPS = {
    "score_cmp", "length_cmp", "time_cmp", "var_cmp", "chance", "count_cmp", "has_shield",
    "has_flag", "has_item", "npc_exists", "near_npc",
}


def _clean(text: Any, limit: int) -> str:
    s = "".join(ch for ch in str(text or "") if ch.isprintable() or ch == "\n")
    s = " ".join(s.replace("\r", " ").split()).strip()
    return s[:limit].strip()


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


def _var_name(val: Any, default: str = "score_bonus") -> str:
    s = _clean(val, 24)
    return s if VAR_NAME_RE.match(s) else default


def _slug(val: Any, default: str = "") -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "_", str(val or "").strip()).strip("_")[:32]
    return s if s and SLUG_RE.match(s) else default


def _sound_ref(val: Any) -> str:
    s = str(val or "").strip()
    if s.lower() in VALID_SOUNDS:
        return s.lower()
    if s.startswith("sfx:"):
        slug = _slug(s[4:])
        if slug:
            return f"sfx:{slug}"
    return "eat"


def _validate_png_b64(raw: Any) -> str:
    s = str(raw or "").strip()
    if s.startswith("data:image/png;base64,"):
        s = s.split(",", 1)[1]
    if not s or len(s) > MAX_SPRITE_BYTES * 2:
        raise ValueError("Sprite PNG data is missing or too large (max 48 KB).")
    try:
        data = base64.b64decode(s, validate=True)
    except Exception:
        raise ValueError("Sprite PNG must be valid base64.") from None
    if len(data) > MAX_SPRITE_BYTES:
        raise ValueError("Sprite PNG exceeds 48 KB limit.")
    if len(data) < 24 or not data.startswith(PNG_MAGIC) or data[12:16] != b"IHDR":
        raise ValueError("Sprite image must be a valid PNG file.")
    w, h = struct.unpack(">II", data[16:24])
    if w < 1 or h < 1 or w > MAX_SPRITE_DIM or h > MAX_SPRITE_DIM:
        raise ValueError(f"Sprite PNG dimensions must be at most {MAX_SPRITE_DIM}x{MAX_SPRITE_DIM}.")
    return base64.b64encode(data).decode("ascii")


def sanitize_assets(raw: Any) -> dict:
    """Validate and normalize a project's sprite (PNG) and custom synth sound libraries."""
    d = raw if isinstance(raw, dict) else {}
    raw_sprites = d.get("sprites") if isinstance(d.get("sprites"), list) else []
    if len(raw_sprites) > MAX_SPRITES:
        raise ValueError(f"Too many sprites in library (max {MAX_SPRITES}).")
    sprites: list[dict[str, Any]] = []
    seen_sp: set[str] = set()
    for i, sp in enumerate(raw_sprites):
        if not isinstance(sp, dict):
            continue
        sid = _slug(sp.get("id"), f"sprite_{i + 1}")
        if sid in seen_sp:
            sid = f"{sid[:26]}_{i + 1}"
        seen_sp.add(sid)
        png_b64 = _validate_png_b64(sp.get("png"))
        sprites.append({
            "id": sid,
            "name": _clean(sp.get("name"), 32) or sid,
            "role": _choice(sp.get("role"), VALID_SPRITE_ROLES, "any"),
            "png": png_b64,
        })

    raw_sounds = d.get("sounds") if isinstance(d.get("sounds"), list) else []
    if len(raw_sounds) > MAX_SOUNDS:
        raise ValueError(f"Too many custom sounds in library (max {MAX_SOUNDS}).")
    sounds: list[dict[str, Any]] = []
    seen_snd: set[str] = set()
    for i, snd in enumerate(raw_sounds):
        if not isinstance(snd, dict):
            continue
        sid = _slug(snd.get("id"), f"sound_{i + 1}")
        if sid in seen_snd:
            sid = f"{sid[:26]}_{i + 1}"
        seen_snd.add(sid)
        wave = _choice(snd.get("wave"), VALID_WAVES, "square")
        raw_notes = snd.get("notes") if isinstance(snd.get("notes"), list) else []
        notes: list[dict[str, Any]] = []
        for n in raw_notes[:MAX_SOUND_NOTES]:
            if not isinstance(n, dict):
                continue
            notes.append({
                "freq": _clamp_num(n.get("freq"), 50.0, 4000.0, 440.0),
                "dur": _clamp_num(n.get("dur"), 0.02, 1.5, 0.12),
                "slide": _clamp_num(n.get("slide"), -2000.0, 2000.0, 0.0),
                "gain": _clamp_num(n.get("gain"), 0.02, 1.0, 0.25),
                "delay": _clamp_num(n.get("delay"), 0.0, 2.0, 0.0),
            })
        if not notes:
            notes = [{"freq": 520.0, "dur": 0.1, "slide": 120.0, "gain": 0.25, "delay": 0.0}]
        sounds.append({
            "id": sid,
            "name": _clean(snd.get("name"), 32) or sid,
            "wave": wave,
            "notes": notes,
        })

    return {"sprites": sprites, "sounds": sounds}


def sanitize_config(raw: Any) -> dict:
    d = raw if isinstance(raw, dict) else {}
    width = _clamp_int(d.get("width"), 8, 40, 18)
    height = _clamp_int(d.get("height"), 8, 28, 14)

    raw_tiles = d.get("initial_tiles") if isinstance(d.get("initial_tiles"), list) else []
    initial_tiles: list[dict[str, Any]] = []
    for t in raw_tiles[:MAX_INITIAL_TILES]:
        if isinstance(t, dict):
            initial_tiles.append({
                "x": _clamp_int(t.get("x"), 0, width - 1, 0),
                "y": _clamp_int(t.get("y"), 0, height - 1, 0),
                "tile": _choice(t.get("tile"), VALID_TILES, "grass"),
            })

    raw_objs = d.get("initial_objects") if isinstance(d.get("initial_objects"), list) else []
    initial_objects: list[dict[str, Any]] = []
    for o in raw_objs[:MAX_INITIAL_OBJECTS]:
        if isinstance(o, dict):
            initial_objects.append({
                "x": _clamp_int(o.get("x"), 0, width - 1, 0),
                "y": _clamp_int(o.get("y"), 0, height - 1, 0),
                "kind": _choice(o.get("kind"), VALID_OBJECTS, "wall"),
                "sprite": _slug(o.get("sprite"), ""),
            })

    raw_npcs = d.get("initial_npcs") if isinstance(d.get("initial_npcs"), list) else []
    initial_npcs: list[dict[str, Any]] = []
    seen_npc: set[str] = set()
    for i, n in enumerate(raw_npcs[:MAX_INITIAL_NPCS]):
        if not isinstance(n, dict):
            continue
        nid = _slug(n.get("id"), f"npc_{i + 1}")
        if nid in seen_npc:
            nid = f"{nid[:26]}_{i + 1}"
        seen_npc.add(nid)
        initial_npcs.append({
            "id": nid,
            "name": _clean(n.get("name"), 32) or nid,
            "x": _clamp_int(n.get("x"), 0, width - 1, 2),
            "y": _clamp_int(n.get("y"), 0, height - 1, 2),
            "sprite": _slug(n.get("sprite"), ""),
            "color": _color(n.get("color"), "#38bdf8"),
            "behavior": _choice(n.get("behavior"), VALID_NPC_BEHAVIORS, "idle"),
            "solid": bool(n.get("solid", True)),
            "hp": _clamp_int(n.get("hp"), 1, 999, 3),
            "dialogue": _clean(n.get("dialogue"), 220),
        })

    return {
        "width": width,
        "height": height,
        "tick_ms": _clamp_int(d.get("tick_ms"), 45, 400, 130),
        "wrap": bool(d.get("wrap", False)),
        "theme": _choice(d.get("theme"), VALID_THEMES, "pack"),
        "snake_color": _color(d.get("snake_color"), "#22c55e"),
        "use_equipped_skin": bool(d.get("use_equipped_skin", True)),
        "start_length": _clamp_int(d.get("start_length"), 1, 12, 3),
        "start_apples": _clamp_int(d.get("start_apples"), 0, 15, 2),
        "goal_score": _clamp_int(d.get("goal_score"), 0, 10000, 0),
        "move_mode": _choice(d.get("move_mode"), VALID_MOVE_MODES, "snake"),
        "grow_on_eat": bool(d.get("grow_on_eat", True)),
        "allow_reverse": bool(d.get("allow_reverse", False)),
        "solid_edges": bool(d.get("solid_edges", False)),
        "solid_walls": bool(d.get("solid_walls", False)),
        "head_sprite": _slug(d.get("head_sprite"), ""),
        "body_sprite": _slug(d.get("body_sprite"), ""),
        "food_sprite": _slug(d.get("food_sprite"), ""),
        "wall_sprite": _slug(d.get("wall_sprite"), ""),
        "initial_tiles": initial_tiles,
        "initial_objects": initial_objects,
        "initial_npcs": initial_npcs,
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
    if op == "has_flag":
        return {"op": op, "name": _slug(raw.get("name"), "quest_started")}
    if op == "has_item":
        return {
            "op": op,
            "item": _slug(raw.get("item"), "key"),
            "cmp": _choice(raw.get("cmp"), VALID_CMPS, ">="),
            "value": _clamp_int(raw.get("value"), 0, 999, 1),
        }
    if op == "npc_exists":
        return {"op": op, "npc_id": _slug(raw.get("npc_id"), "any")}
    if op == "near_npc":
        return {
            "op": op,
            "npc_id": _slug(raw.get("npc_id"), "any"),
            "dist": _clamp_int(raw.get("dist"), 1, 10, 2),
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
    if op in ("on_interact", "on_npc_touch", "on_npc_defeat"):
        return {"op": op, "args": {"npc_id": _slug(args.get("npc_id"), "any")}}
    if op == "on_dialogue_choice":
        return {"op": op, "args": {"choice_id": _slug(args.get("choice_id"), "yes")}}
    if op == "on_fn":
        return {"op": op, "args": {"name": _slug(args.get("name"), "my_func")}}
    if op == "on_projectile_hit":
        return {"op": op, "args": {"target": _choice(args.get("target"), VALID_PROJ_TARGETS, "any")}}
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
    if op == "set_move_mode":
        out_args = {"mode": _choice(args.get("mode"), VALID_MOVE_MODES, "snake")}
    elif op == "set_speed":
        out_args = {"ms": _clamp_int(args.get("ms"), 45, 400, 120)}
    elif op == "change_speed":
        out_args = {"delta": _clamp_int(args.get("delta"), -100, 100, -5)}
    elif op in ("grow", "shrink"):
        out_args = {"amount": _clamp_int(args.get("amount"), 1, 20, 1)}
    elif op == "set_snake_color":
        out_args = {"color": _color(args.get("color"), "#38bdf8")}
    elif op == "set_player_sprite":
        out_args = {"head": _slug(args.get("head"), ""), "body": _slug(args.get("body"), "")}
    elif op == "teleport_xy":
        out_args = {"x": _clamp_int(args.get("x"), 0, 39, 5), "y": _clamp_int(args.get("y"), 0, 27, 5)}
    elif op == "turn":
        out_args = {"dir": _choice(args.get("dir"), VALID_DIRS, "random")}
    elif op == "dash":
        out_args = {"steps": _clamp_int(args.get("steps"), 1, 8, 3)}
    elif op == "give_shield":
        out_args = {"hits": _clamp_int(args.get("hits"), 1, 20, 1)}
    elif op in ("set_wrap", "set_solid_walls", "set_grow_on_eat"):
        out_args = {"enabled": bool(args.get("enabled", True))}
    elif op == "shoot_projectile":
        out_args = {
            "color": _color(args.get("color"), "#38bdf8"),
            "sprite": _slug(args.get("sprite"), ""),
            "range": _clamp_int(args.get("range"), 2, 30, 12),
            "damage": _clamp_int(args.get("damage"), 1, 50, 1),
        }
    elif op == "spawn_random":
        out_args = {"kind": _choice(args.get("kind"), VALID_OBJECTS, "apple"), "sprite": _slug(args.get("sprite"), "")}
    elif op == "spawn_xy":
        out_args = {
            "kind": _choice(args.get("kind"), VALID_OBJECTS, "wall"),
            "x": _clamp_int(args.get("x"), 0, 39, 5),
            "y": _clamp_int(args.get("y"), 0, 27, 5),
            "sprite": _slug(args.get("sprite"), ""),
        }
    elif op == "clear_objects":
        out_args = {"kind": _choice(args.get("kind"), VALID_CLEAR, "walls")}
    elif op == "set_tile":
        out_args = {
            "x": _clamp_int(args.get("x"), 0, 39, 5),
            "y": _clamp_int(args.get("y"), 0, 27, 5),
            "tile": _choice(args.get("tile"), VALID_TILES, "grass"),
        }
    elif op == "spawn_bot":
        out_args = {"ai": _choice(args.get("ai"), VALID_AI, "easy"), "color": _color(args.get("color"), "#f97316")}
    elif op == "set_theme":
        out_args = {"theme": _choice(args.get("theme"), VALID_THEMES, "neon")}
    elif op == "flash_screen":
        out_args = {"color": _color(args.get("color"), "#facc15")}
    elif op == "play_sound":
        out_args = {"sound": _sound_ref(args.get("sound"))}
    elif op == "spawn_npc":
        out_args = {
            "id": _slug(args.get("id"), "npc1"),
            "name": _clean(args.get("name"), 32) or "Villager",
            "x": _clamp_int(args.get("x"), 0, 39, 4),
            "y": _clamp_int(args.get("y"), 0, 27, 4),
            "sprite": _slug(args.get("sprite"), ""),
            "color": _color(args.get("color"), "#38bdf8"),
            "behavior": _choice(args.get("behavior"), VALID_NPC_BEHAVIORS, "idle"),
            "solid": bool(args.get("solid", True)),
            "hp": _clamp_int(args.get("hp"), 1, 999, 3),
        }
    elif op == "move_npc":
        out_args = {
            "id": _slug(args.get("id"), "npc1"),
            "dir": _choice(args.get("dir"), VALID_NPC_MOVES, "random"),
        }
    elif op == "set_npc_behavior":
        out_args = {
            "id": _slug(args.get("id"), "npc1"),
            "behavior": _choice(args.get("behavior"), VALID_NPC_BEHAVIORS, "wander"),
        }
    elif op == "set_npc_sprite":
        out_args = {
            "id": _slug(args.get("id"), "npc1"),
            "sprite": _slug(args.get("sprite"), ""),
        }
    elif op == "npc_say":
        out_args = {
            "id": _slug(args.get("id"), "npc1"),
            "text": _clean(args.get("text"), 80) or "Hello!",
        }
    elif op == "damage_npc":
        out_args = {
            "id": _slug(args.get("id"), "any"),
            "amount": _clamp_int(args.get("amount"), 1, 100, 1),
        }
    elif op == "remove_npc":
        out_args = {"id": _slug(args.get("id"), "npc1")}
    elif op == "show_dialogue":
        raw_choices = args.get("choices") if isinstance(args.get("choices"), list) else []
        choices: list[dict[str, str]] = []
        for ch in raw_choices[:3]:
            if isinstance(ch, dict):
                lbl = _clean(ch.get("label"), 40)
                cid = _slug(ch.get("id"), "")
                if lbl and cid:
                    choices.append({"label": lbl, "id": cid})
        out_args = {
            "speaker": _clean(args.get("speaker"), 32) or "Narrator",
            "portrait": _slug(args.get("portrait"), ""),
            "text": _clean(args.get("text"), 240) or "Welcome, traveler!",
            "choices": choices,
        }
    elif op == "change_score":
        out_args = {"delta": _clamp_int(args.get("delta"), -1000, 1000, 1)}
    elif op == "set_score":
        out_args = {"value": _clamp_int(args.get("value"), -10000, 100000, 0)}
    elif op == "set_var":
        out_args = {"name": _var_name(args.get("name")), "value": _clamp_num(args.get("value"), -100000, 100000, 0)}
    elif op == "change_var":
        out_args = {"name": _var_name(args.get("name")), "delta": _clamp_num(args.get("delta"), -10000, 10000, 1)}
    elif op == "set_flag":
        out_args = {"name": _slug(args.get("name"), "quest_started"), "value": bool(args.get("value", True))}
    elif op in ("give_item", "take_item"):
        out_args = {"item": _slug(args.get("item"), "key"), "amount": _clamp_int(args.get("amount"), 1, 999, 1)}
    elif op == "show_banner":
        out_args = {"text": _clean(args.get("text"), 80) or "Nice!"}
    elif op == "wait_ticks":
        out_args = {"ticks": _clamp_int(args.get("ticks"), 1, 100, 3)}
    elif op == "call_fn":
        out_args = {"name": _slug(args.get("name"), "my_func")}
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
    assets = sanitize_assets(data.get("assets"))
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
        "assets": assets,
        "scripts": scripts,
        "published": bool(data.get("published", True)),
        "block_count": counter[0],
    }


# ---- tiny pure-Python pixel PNG encoder for built-in template sprites ----------------

def _make_pixel_png_b64(rows: list[str], palette: dict[str, tuple[int, int, int, int]]) -> str:
    h = len(rows)
    w = len(rows[0])
    raw = bytearray()
    for row in rows:
        raw.append(0)
        for ch in row:
            raw.extend(palette.get(ch, (0, 0, 0, 0)))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = PNG_MAGIC + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
    return base64.b64encode(png).decode("ascii")


_HERO_PNG = _make_pixel_png_b64([
    "....gggggggg....",
    "...gGGGGGGGGg...",
    "..gGggggggggGg..",
    "..gGppppppppGg..",
    "..gpWWppppWWpg..",
    "..gpWKppppWKpg..",
    "..gppppppppppg..",
    "...gppprrpppg...",
    "....bbbbbbbb....",
    "...bBBBBBBBBb...",
    "..bBbbYYYYbbBb..",
    "..bbBBBBBBBBbb..",
    "...bbbbbbbbbb...",
    "....bb....bb....",
    "...ddd....ddd...",
    "................",
], {
    "g": (20, 83, 45, 255), "G": (34, 197, 94, 255), "p": (253, 213, 177, 255),
    "W": (255, 255, 255, 255), "K": (15, 23, 42, 255), "r": (239, 68, 68, 255),
    "b": (29, 78, 216, 255), "B": (59, 130, 246, 255), "Y": (250, 204, 21, 255),
    "d": (92, 64, 51, 255),
})

_WIZARD_PNG = _make_pixel_png_b64([
    ".......pp.......",
    "......pPPp......",
    ".....pPPPPp.....",
    "....pPPYYPPp....",
    "...pPPPPPPPPp...",
    "..pppppppppppp..",
    "...sWWssssWWs...",
    "...sWKssssWKs...",
    "...ssssssssss...",
    "..WWWWWWWWWWWW..",
    "..WwwwwwwwwwwW..",
    "...pPPPPPPPPp...",
    "..pPPYYYYYYPPp..",
    "..pPPPPPPPPPPp..",
    "...pppppppppp...",
    "................",
], {
    "p": (88, 28, 135, 255), "P": (168, 85, 247, 255), "Y": (250, 204, 21, 255),
    "s": (253, 213, 177, 255), "W": (241, 245, 249, 255), "w": (203, 213, 225, 255),
    "K": (15, 23, 42, 255),
})

_SHIP_PNG = _make_pixel_png_b64([
    ".......cc.......",
    "......cCCc......",
    ".....cCCCCc.....",
    "....cCCWWCCc....",
    "....cCWWWWCc....",
    "...cCCCCCCCCc...",
    "..cCCbbbbbbCCc..",
    ".cCCbBBBBBBbCCc.",
    "cCCcbBBBBBBbcCCc",
    "cC..cCCCCCCc..Cc",
    "....cCccccCc....",
    ".....oOOOOo.....",
    "......oYYo......",
    ".......oo.......",
    "................",
    "................",
], {
    "c": (14, 116, 144, 255), "C": (56, 189, 248, 255), "W": (224, 242, 254, 255),
    "b": (30, 41, 59, 255), "B": (99, 102, 241, 255), "o": (234, 88, 12, 255),
    "O": (249, 115, 22, 255), "Y": (250, 204, 21, 255),
})

_DRONE_PNG = _make_pixel_png_b64([
    "....rrrrrrrr....",
    "..rrRRRRRRRRrr..",
    ".rRRddddddddRRr.",
    ".rRdRRRRRRRRdRr.",
    "rRRdRYYddYYRdRRr",
    "rRRdRYYddYYRdRRr",
    "rRRdRRRRRRRRdRRr",
    ".rRRddddddddRRr.",
    "..rrRRRRRRRRrr..",
    "...rR..rr..Rr...",
    "..rR...rr...Rr..",
    ".rR..........Rr.",
    "................",
    "................",
    "................",
    "................",
], {
    "r": (153, 27, 27, 255), "R": (239, 68, 68, 255), "d": (30, 41, 59, 255),
    "Y": (250, 204, 21, 255),
})


# ---- built-in starter templates ------------------------------------------------------

TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "whispering_woods",
        "title": "Whispering Woods Quest",
        "description": "Step-move RPG with custom PNG sprites, custom synth sounds, Elder Wizard NPC, branching dialogue choices, and a quest function!",
        "tags": ["rpg", "adventure"],
        "config": {
            "width": 16, "height": 12, "tick_ms": 120, "wrap": False,
            "theme": "forest", "snake_color": "#22c55e", "start_length": 1, "start_apples": 0, "goal_score": 0,
            "move_mode": "step", "grow_on_eat": False, "allow_reverse": True, "solid_edges": True, "solid_walls": True,
            "head_sprite": "hero", "body_sprite": "", "food_sprite": "", "wall_sprite": "",
            "initial_tiles": [
                {"x": 7, "y": 5, "tile": "path"}, {"x": 8, "y": 5, "tile": "path"}, {"x": 9, "y": 5, "tile": "path"},
                {"x": 6, "y": 5, "tile": "path"}, {"x": 5, "y": 5, "tile": "path"}, {"x": 4, "y": 5, "tile": "path"},
                {"x": 7, "y": 6, "tile": "path"}, {"x": 7, "y": 7, "tile": "path"}, {"x": 7, "y": 4, "tile": "path"},
                {"x": 2, "y": 2, "tile": "water"}, {"x": 3, "y": 2, "tile": "water"}, {"x": 2, "y": 3, "tile": "water"},
                {"x": 13, "y": 9, "tile": "grass"}, {"x": 12, "y": 9, "tile": "grass"}, {"x": 13, "y": 8, "tile": "grass"},
            ],
            "initial_objects": [
                {"x": 12, "y": 2, "kind": "golden", "sprite": ""},
                {"x": 3, "y": 9, "kind": "golden", "sprite": ""},
                {"x": 13, "y": 9, "kind": "golden", "sprite": ""},
            ],
            "initial_npcs": [
                {
                    "id": "elder", "name": "Elder Moss", "x": 10, "y": 5,
                    "sprite": "wizard", "color": "#a855f7", "behavior": "idle", "solid": True, "hp": 10,
                    "dialogue": "Greetings! Bring me 3 Golden Apples from the woods.",
                },
            ],
        },
        "assets": {
            "sprites": [
                {"id": "hero", "name": "Forest Hero", "role": "snake_head", "png": _HERO_PNG},
                {"id": "wizard", "name": "Elder Moss", "role": "npc", "png": _WIZARD_PNG},
            ],
            "sounds": [
                {
                    "id": "talk_blip", "name": "Talk Blip", "wave": "triangle",
                    "notes": [{"freq": 420.0, "dur": 0.06, "slide": 90.0, "gain": 0.25, "delay": 0.0}],
                },
                {
                    "id": "quest_fanfare", "name": "Quest Fanfare", "wave": "square",
                    "notes": [
                        {"freq": 523.0, "dur": 0.11, "slide": 0.0, "gain": 0.22, "delay": 0.0},
                        {"freq": 659.0, "dur": 0.11, "slide": 0.0, "gain": 0.22, "delay": 0.1},
                        {"freq": 784.0, "dur": 0.12, "slide": 0.0, "gain": 0.24, "delay": 0.2},
                        {"freq": 1046.0, "dur": 0.28, "slide": 0.0, "gain": 0.28, "delay": 0.31},
                    ],
                },
            ],
        },
        "scripts": [
            {
                "id": "intro", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "show_banner", "args": {"text": "Walk with Arrows/WASD · Press E next to Elder Moss to talk!"}},
                    {"op": "npc_say", "args": {"id": "elder", "text": "Come speak with me, traveler!"}},
                ],
            },
            {
                "id": "talk_elder", "x": 24, "y": 170,
                "hat": {"op": "on_interact", "args": {"npc_id": "elder"}},
                "blocks": [
                    {"op": "play_sound", "args": {"sound": "sfx:talk_blip"}},
                    {
                        "op": "if_else",
                        "args": {"cond": {"op": "has_item", "item": "golden_apple", "cmp": ">=", "value": 3}},
                        "body": [
                            {"op": "call_fn", "args": {"name": "complete_quest"}},
                        ],
                        "else_body": [
                            {
                                "op": "show_dialogue",
                                "args": {
                                    "speaker": "Elder Moss",
                                    "portrait": "wizard",
                                    "text": "The Whispering Woods lost 3 Golden Apples! Will you gather them for our village?",
                                    "choices": [
                                        {"label": "Accept Quest!", "id": "accept_quest"},
                                        {"label": "Any hints?", "id": "ask_hint"},
                                    ],
                                },
                            },
                        ],
                    },
                ],
            },
            {
                "id": "choice_accept", "x": 380, "y": 24,
                "hat": {"op": "on_dialogue_choice", "args": {"choice_id": "accept_quest"}},
                "blocks": [
                    {"op": "set_flag", "args": {"name": "quest_active", "value": True}},
                    {"op": "npc_say", "args": {"id": "elder", "text": "Good luck, hero!"}},
                    {"op": "show_banner", "args": {"text": "Quest Active: Collect 3 Golden Apples!"}},
                ],
            },
            {
                "id": "choice_hint", "x": 380, "y": 180,
                "hat": {"op": "on_dialogue_choice", "args": {"choice_id": "ask_hint"}},
                "blocks": [
                    {
                        "op": "show_dialogue",
                        "args": {
                            "speaker": "Elder Moss",
                            "portrait": "wizard",
                            "text": "Search the corners of the glade — three shiny golden apples wait for you!",
                            "choices": [],
                        },
                    },
                ],
            },
            {
                "id": "collect_apple", "x": 720, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "golden"}},
                "blocks": [
                    {"op": "give_item", "args": {"item": "golden_apple", "amount": 1}},
                    {"op": "change_score", "args": {"delta": 10}},
                    {"op": "play_sound", "args": {"sound": "powerup"}},
                    {"op": "show_banner", "args": {"text": "Found a Golden Apple! Return to Elder Moss with 3."}},
                ],
            },
            {
                "id": "fn_complete", "x": 720, "y": 200,
                "hat": {"op": "on_fn", "args": {"name": "complete_quest"}},
                "blocks": [
                    {"op": "take_item", "args": {"item": "golden_apple", "amount": 3}},
                    {"op": "change_score", "args": {"delta": 50}},
                    {"op": "play_sound", "args": {"sound": "sfx:quest_fanfare"}},
                    {"op": "win_game", "args": {"message": "Quest Complete! You saved the Whispering Woods!"}},
                ],
            },
        ],
    },
    {
        "id": "cyber_blaster",
        "title": "Cyber Blaster Arena",
        "description": "Free-move arcade shooter! Press SPACE to fire lasers, SHIFT to dash, and blast chasing Cyber Drones.",
        "tags": ["shooter", "arcade"],
        "config": {
            "width": 20, "height": 14, "tick_ms": 95, "wrap": True,
            "theme": "neon", "snake_color": "#38bdf8", "start_length": 1, "start_apples": 2, "goal_score": 50,
            "move_mode": "free", "grow_on_eat": False, "allow_reverse": True, "solid_edges": False, "solid_walls": True,
            "head_sprite": "ship", "body_sprite": "", "food_sprite": "", "wall_sprite": "",
            "initial_tiles": [],
            "initial_objects": [],
            "initial_npcs": [
                {"id": "drone1", "name": "Drone-A", "x": 3, "y": 3, "sprite": "drone", "color": "#ef4444", "behavior": "chase", "solid": True, "hp": 2, "dialogue": ""},
                {"id": "drone2", "name": "Drone-B", "x": 16, "y": 10, "sprite": "drone", "color": "#ef4444", "behavior": "chase", "solid": True, "hp": 2, "dialogue": ""},
            ],
        },
        "assets": {
            "sprites": [
                {"id": "ship", "name": "Starfighter", "role": "snake_head", "png": _SHIP_PNG},
                {"id": "drone", "name": "Cyber Drone", "role": "npc", "png": _DRONE_PNG},
            ],
            "sounds": [
                {
                    "id": "laser", "name": "Laser Bolt", "wave": "saw",
                    "notes": [{"freq": 980.0, "dur": 0.09, "slide": -680.0, "gain": 0.22, "delay": 0.0}],
                },
            ],
        },
        "scripts": [
            {
                "id": "boot", "x": 24, "y": 24,
                "hat": {"op": "on_start", "args": {}},
                "blocks": [
                    {"op": "give_shield", "args": {"hits": 2}},
                    {"op": "show_banner", "args": {"text": "Hold WASD/Arrows to fly · SPACE = Laser · SHIFT = Dash!"}},
                ],
            },
            {
                "id": "fire", "x": 24, "y": 170,
                "hat": {"op": "on_key", "args": {"key": "space"}},
                "blocks": [
                    {"op": "shoot_projectile", "args": {"color": "#38bdf8", "sprite": "", "range": 14, "damage": 1}},
                    {"op": "play_sound", "args": {"sound": "sfx:laser"}},
                ],
            },
            {
                "id": "boost_dash", "x": 360, "y": 24,
                "hat": {"op": "on_key", "args": {"key": "shift"}},
                "blocks": [
                    {"op": "dash", "args": {"steps": 3}},
                    {"op": "flash_screen", "args": {"color": "#38bdf8"}},
                ],
            },
            {
                "id": "drone_down", "x": 360, "y": 170,
                "hat": {"op": "on_npc_defeat", "args": {"npc_id": "any"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 10}},
                    {"op": "play_sound", "args": {"sound": "boom"}},
                    {"op": "flash_screen", "args": {"color": "#f97316"}},
                    {"op": "spawn_npc", "args": {"id": "drone_wave", "name": "Cyber Drone", "x": 2, "y": 2, "sprite": "drone", "color": "#ef4444", "behavior": "chase", "solid": True, "hp": 2}},
                ],
            },
            {
                "id": "eat_cell", "x": 700, "y": 24,
                "hat": {"op": "on_eat", "args": {"food": "any"}},
                "blocks": [
                    {"op": "change_score", "args": {"delta": 5}},
                    {"op": "give_shield", "args": {"hits": 1}},
                    {"op": "spawn_random", "args": {"kind": "apple", "sprite": ""}},
                ],
            },
        ],
    },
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
