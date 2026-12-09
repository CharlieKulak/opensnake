"""Scratch-style Game Studio & Community Hub tests."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_server import ServerTestCase  # noqa: E402

from opensnake import studio  # noqa: E402


class StudioTests(ServerTestCase):
    async def test_builtin_templates_validate_and_serve(self):
        st, res = await self.get("/api/studio/templates")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(res["templates"]), 5)
        for tpl in res["templates"]:
            cleaned = studio.validate_project(tpl)
            self.assertEqual(cleaned["title"], tpl["title"])
            self.assertGreater(cleaned["block_count"], 0)

    async def test_create_list_edit_like_remix_play_and_delete(self):
        alice = await self.account("alice")
        bob = await self.account("bob")

        sample = {
            "title": "Super Portal Snake",
            "description": "Warp around and grab golden apples!",
            "tags": ["arcade", "maze", "invalid_tag"],
            "published": True,
            "config": {"width": 16, "height": 12, "tick_ms": 110, "wrap": True, "theme": "void", "snake_color": "#a855f7"},
            "scripts": [
                {
                    "id": "s1",
                    "hat": {"op": "on_eat", "args": {"food": "any"}},
                    "blocks": [
                        {"op": "change_score", "args": {"delta": 2}},
                        {
                            "op": "if",
                            "args": {"cond": {"op": "chance", "pct": 50}},
                            "body": [{"op": "spawn_random", "args": {"kind": "golden"}}],
                        },
                    ],
                }
            ],
        }

        # Auth required to create
        self.assertEqual((await self.post("/api/studio/games", sample))[0], 401)

        # Alice publishes her game
        st, created = await self.post("/api/studio/games", sample, alice)
        self.assertEqual(st, 200, created)
        gid = created["id"]
        self.assertEqual(created["tags"], ["arcade", "maze"])
        self.assertEqual(created["block_count"], 3)

        # Public listing finds it by search and tag
        st, listed = await self.get("/api/studio/games?q=portal&tag=maze")
        self.assertEqual(st, 200)
        self.assertEqual([g["id"] for g in listed["games"]], [gid])

        # Bob cannot edit or delete Alice's game
        r_put = await self.client.put(f"/api/studio/games/{gid}", json={**sample, "title": "Hacked"},
                                      headers={"Authorization": f"Bearer {bob}"})
        self.assertEqual(r_put.status, 403)
        r_del = await self.client.delete(f"/api/studio/games/{gid}",
                                         headers={"Authorization": f"Bearer {bob}"})
        self.assertEqual(r_del.status, 403)

        # Bob likes Alice's game (and can toggle unlike -> like)
        st, lk1 = await self.post(f"/api/studio/games/{gid}/like", {}, bob)
        self.assertEqual((st, lk1["likes"], lk1["liked"]), (200, 1, True))
        st, lk2 = await self.post(f"/api/studio/games/{gid}/like", {}, bob)
        self.assertEqual((st, lk2["likes"], lk2["liked"]), (200, 0, False))
        await self.post(f"/api/studio/games/{gid}/like", {}, bob)

        # Bob plays Alice's game and posts a high score (must NOT award snake points!)
        st, pl = await self.post(f"/api/studio/games/{gid}/play", {"score": 42, "won": True, "duration_ms": 18000}, bob)
        self.assertEqual((st, pl["plays"]), (200, 1))
        self.assertEqual(pl["leaderboard"][0]["player"], "bob")
        self.assertEqual(pl["leaderboard"][0]["score"], 42)
        self.assertEqual((await self.get("/api/me", bob))[1]["points"], 0)

        # Bob remixes Alice's game (starts as Bob's private draft)
        st, remix = await self.post(f"/api/studio/games/{gid}/remix", {}, bob)
        self.assertEqual(st, 200, remix)
        self.assertEqual(remix["remixed_from"], gid)
        self.assertEqual(remix["remixed_from_info"]["author"], "alice")
        self.assertFalse(remix["published"])

        # Alice gets 403 trying to view Bob's private draft; Bob sees it in mine=1
        self.assertEqual((await self.get(f"/api/studio/games/{remix['id']}", alice))[0], 403)
        st, bobs_mine = await self.get("/api/studio/games?mine=1", bob)
        self.assertEqual((st, [g["id"] for g in bobs_mine["games"]]), (200, [remix["id"]]))

        # Alice updates then deletes her game
        r_upd = await self.client.put(f"/api/studio/games/{gid}", json={**sample, "title": "Super Portal Snake v2"},
                                      headers={"Authorization": f"Bearer {alice}"})
        self.assertEqual(r_upd.status, 200)
        self.assertEqual((await r_upd.json())["title"], "Super Portal Snake v2")
        r_del_ok = await self.client.delete(f"/api/studio/games/{gid}",
                                            headers={"Authorization": f"Bearer {alice}"})
        self.assertEqual(r_del_ok.status, 200)
        self.assertEqual((await self.get(f"/api/studio/games/{gid}", alice))[0], 404)

    async def test_validation_blocks_unsafe_or_excessive_scripts(self):
        token = await self.account("coder")
        # Unknown hat opcode
        st, _ = await self.post("/api/studio/games", {
            "title": "Bad Hat",
            "scripts": [{"hat": {"op": "eval_js"}, "blocks": []}],
        }, token)
        self.assertEqual(st, 400)

        # Unknown block opcode
        st, _ = await self.post("/api/studio/games", {
            "title": "Bad Block",
            "scripts": [{"hat": {"op": "on_start"}, "blocks": [{"op": "steal_points"}]}],
        }, token)
        self.assertEqual(st, 400)

        # Excessive nesting depth (> 6)
        nested = {"op": "change_score", "args": {"delta": 1}}
        for _ in range(8):
            nested = {"op": "repeat", "args": {"times": 2}, "body": [nested]}
        st, _ = await self.post("/api/studio/games", {
            "title": "Too Deep",
            "scripts": [{"hat": {"op": "on_start"}, "blocks": [nested]}],
        }, token)
        self.assertEqual(st, 400)

    async def test_studio_web_ui_is_served(self):
        r = await self.client.get("/studio/")
        self.assertEqual(r.status, 200)
        self.assertIn("OpenSnake Studio", await r.text())
        self.assertEqual((await self.client.get("/studio/engine.js")).status, 200)
        self.assertEqual((await self.client.get("/studio/app.js")).status, 200)

    async def test_assets_npcs_dialogue_and_move_modes_persist_and_remix(self):
        alice = await self.account("rpgmaker")
        bob = await self.account("remixer")
        tpl = next(t for t in studio.TEMPLATES if t["id"] == "whispering_woods")

        # Save rich RPG template with PNG sprites, synth sounds, NPCs, dialogue, and functions
        st, created = await self.post("/api/studio/games", tpl, alice)
        self.assertEqual(st, 200, created)
        self.assertEqual(created["config"]["move_mode"], "step")
        self.assertEqual(len(created["assets"]["sprites"]), 2)
        self.assertEqual(len(created["assets"]["sounds"]), 2)
        self.assertEqual(created["config"]["initial_npcs"][0]["id"], "elder")

        # Remix preserves assets (sprites + sounds) and config
        st, remixed = await self.post(f"/api/studio/games/{created['id']}/remix", {}, bob)
        self.assertEqual(st, 200, remixed)
        self.assertEqual(len(remixed["assets"]["sprites"]), 2)
        self.assertEqual(len(remixed["assets"]["sounds"]), 2)
        self.assertEqual(remixed["config"]["head_sprite"], "hero")

        # Invalid PNG data is rejected
        bad = {
            "title": "Bad Sprite",
            "assets": {"sprites": [{"id": "bad", "name": "Bad", "png": "bm90IGEgcG5n"}]},
            "scripts": [],
        }
        st, _ = await self.post("/api/studio/games", bad, alice)
        self.assertEqual(st, 400)
