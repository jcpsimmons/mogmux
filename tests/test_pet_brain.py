"""Unit tests for the multi-timescale CyberPet behavioral brain (`panemog.pet_brain`)."""

from __future__ import annotations

import json
import os
import random
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from panemog.pet import PET_SOURCE_PATH
from panemog.pet_brain import (
    BEHAVIOR_CHAPTERS,
    DAILY_VIBES,
    PET_ANIMATION_GROUPS,
    PET_ANIMATIONS,
    PET_COLLECTIBLES,
    PET_SKINS,
    PET_SNACKS,
    PET_TOYS,
    PetBrain,
    circadian_accent,
    circadian_period,
    compute_collectibles,
    daily_vibe_for_date,
    format_pane_alert_label,
    load_pet_memory,
    pet_memory_path,
    render_pet_journal,
    resolve_companion_tier,
    resolve_effective_skin,
    save_pet_memory,
)


def _wall(year: int, month: int, day: int, hour: int) -> float:
    return datetime(year, month, day, hour, 30).timestamp()


class PetBrainRegistryAndCircadianTests(unittest.TestCase):
    def test_64_animations_unique_and_matched_to_swift(self) -> None:
        self.assertEqual(len(PET_ANIMATIONS), 64)
        self.assertEqual(len(set(PET_ANIMATIONS)), 64)
        self.assertEqual(
            sum(len(v) for v in PET_ANIMATION_GROUPS.values()),
            64,
        )
        swift_src = PET_SOURCE_PATH.read_text(encoding="utf-8")
        for anim in PET_ANIMATIONS:
            self.assertIn(f'"{anim}"', swift_src)

    def test_circadian_periods_and_accents(self) -> None:
        self.assertEqual(circadian_period(7), "morning")
        self.assertEqual(circadian_accent("morning"), "dawn")
        self.assertEqual(circadian_period(14), "day")
        self.assertEqual(circadian_accent("day"), "day")
        self.assertEqual(circadian_period(19), "evening")
        self.assertEqual(circadian_accent("evening"), "dusk")
        self.assertEqual(circadian_period(23), "night")
        self.assertEqual(circadian_period(2), "night")
        self.assertEqual(circadian_accent("night"), "night")


class PetMemoryAndTierTests(unittest.TestCase):
    def test_memory_persistence_daily_vibe_and_tier_evolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                w1 = _wall(2026, 12, 9, 14)
                mem = load_pet_memory(now_wall=w1)
                self.assertIn("2026-12-09", mem["days_seen"])
                self.assertEqual(mem["daily_vibe"], daily_vibe_for_date("2026-12-09"))
                self.assertIn(mem["daily_vibe"], DAILY_VIBES)

                mem["alerts_resolved"] = 42
                mem["turns_witnessed"] = 100
                save_pet_memory(mem, now_wall=w1)
                reloaded = load_pet_memory(now_wall=w1)
                self.assertTrue(pet_memory_path().is_file())
                self.assertEqual(reloaded["alerts_resolved"], 42)
                self.assertEqual(reloaded["turns_witnessed"], 100)

                # Later calendar day appends days_seen & updates daily_vibe deterministically
                w2 = _wall(2026, 12, 10, 9)
                next_day = load_pet_memory(now_wall=w2)
                self.assertEqual(next_day["days_seen"], ["2026-12-09", "2026-12-10"])
                self.assertEqual(next_day["daily_vibe"], daily_vibe_for_date("2026-12-10"))

                # Tier maps scores.json token thresholds 0..5 cleanly
                for pts, expected_tier in (
                    (500_000, 0),
                    (1_500_000, 1),
                    (25_000_000, 2),
                    (250_000_000, 3),
                    (600_000_000, 4),
                    (1_500_000_000, 5),
                ):
                    (Path(tmp) / "scores.json").write_text(
                        json.dumps({"profile": {"total_points": pts}}),
                        encoding="utf-8",
                    )
                    self.assertEqual(resolve_companion_tier(), expected_tier)


class PetMultiTimescaleBehaviorTests(unittest.TestCase):
    PANES = [
        {"id": "0", "is_plugin": False, "pane_x": 0, "pane_y": 0, "pane_columns": 60, "pane_rows": 20},
        {"id": "1", "is_plugin": False, "pane_x": 60, "pane_y": 0, "pane_columns": 60, "pane_rows": 20},
    ]
    WIN = (0.0, 0.0, 1200.0, 800.0)

    def test_short_term_alert_urgency_escalation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                brain = PetBrain(
                    "demo",
                    rng=random.Random(7),
                    now_mono=100.0,
                    now_wall=_wall(2026, 12, 9, 15),
                    persist=False,
                )
                base = {"x": 800.0, "y": 100.0, "mood": "alert", "label": "!", "flip": False, "hide": False, "pane_id": "1"}
                res_polite = brain.step(base, panes=self.PANES, states={"1": {"status": "waiting"}}, win_rect=self.WIN, now_mono=105.0, now_wall=_wall(2026, 12, 9, 15))
                self.assertIn(res_polite["anim"], ("flag_wave", "megaphone_shout", "pager_buzz"))

                res_insist = brain.step(base, panes=self.PANES, states={"1": {"status": "waiting"}}, win_rect=self.WIN, now_mono=135.0, now_wall=_wall(2026, 12, 9, 15))
                self.assertIn(res_insist["anim"], ("siren_hat", "knock_glass", "spotlight_beam", "drum_roll"))

                res_dramatic = brain.step(base, panes=self.PANES, states={"1": {"status": "waiting"}}, win_rect=self.WIN, now_mono=175.0, now_wall=_wall(2026, 12, 9, 15))
                self.assertIn(res_dramatic["anim"], ("hourglass_flip", "tap_foot", "jump_jacks", "laser_eyes"))

    def test_medium_term_idle_depth_chapter_rotation_and_no_immediate_repeats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                w = _wall(2026, 12, 9, 15)
                brain = PetBrain("demo", rng=random.Random(42), now_mono=0.0, now_wall=w, persist=False)
                base_idle = {"x": 1100.0, "y": 760.0, "mood": "idle", "label": "", "flip": False, "hide": False}

                self.assertEqual(brain.idle_stage(30.0), "rest")
                r_rest = brain.step(base_idle, panes=self.PANES, states={}, win_rect=self.WIN, now_mono=30.0, now_wall=w)
                self.assertIn(r_rest["anim"], PET_ANIMATION_GROUPS["idle"])

                self.assertEqual(brain.idle_stage(240.0), "hobby")
                self.assertEqual(brain.idle_stage(700.0), "wind_down")
                self.assertEqual(brain.idle_stage(1400.0), "deep_sleep")
                r_deep = brain.step(base_idle, panes=self.PANES, states={}, win_rect=self.WIN, now_mono=1400.0, now_wall=w)
                self.assertLess(r_deep["energy"], 0.65)
                self.assertIn(r_deep["chapter"], BEHAVIOR_CHAPTERS)

                # Non-repeating shuffle bag across 12 consecutive working transitions
                base_work = {"x": 300.0, "y": 350.0, "mood": "working", "label": "", "flip": False, "hide": False}
                seen_seq: list[str] = []
                for step_i in range(12):
                    brain.anim_until = -1.0
                    rw = brain.step(
                        base_work,
                        panes=self.PANES,
                        states={"0": {"status": "working"}, "1": {"status": "working"}},
                        win_rect=self.WIN,
                        now_mono=1500.0 + step_i * 30.0,
                        now_wall=w,
                    )
                    seen_seq.append(rw["anim"])
                for i in range(1, len(seen_seq)):
                    self.assertNotEqual(seen_seq[i], seen_seq[i - 1])
                self.assertGreaterEqual(len(set(seen_seq)), 8)

    def test_working_perch_is_calm_then_visits_over_minutes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                w = _wall(2026, 12, 9, 14)
                brain = PetBrain("demo", rng=random.Random(11), now_mono=0.0, now_wall=w, persist=False)
                base = {"x": 200.0, "y": 350.0, "mood": "working", "label": "", "flip": False, "hide": False}
                states = {"0": {"status": "working"}, "1": {"status": "working"}}

                p1 = brain.step(base, panes=self.PANES, states=states, win_rect=self.WIN, now_mono=5.0, now_wall=w)
                p2 = brain.step(base, panes=self.PANES, states=states, win_rect=self.WIN, now_mono=8.0, now_wall=w)
                # Steady calm perch over short 3s window (no jittery oscillation)
                self.assertEqual((p1["x"], p1["y"]), (p2["x"], p2["y"]))

                # After perch window expires (~14..30s), chooses a fresh perch across working panes
                coords = set()
                for m in range(6):
                    rm = brain.step(base, panes=self.PANES, states=states, win_rect=self.WIN, now_mono=5.0 + m * 35.0, now_wall=w)
                    coords.add((rm["x"], rm["y"]))
                self.assertGreater(len(coords), 1)


class PetLivingCompanionV2Tests(unittest.TestCase):
    PANES = [
        {"id": "0", "is_plugin": False, "is_focused": False, "pane_x": 0, "pane_y": 0, "pane_columns": 40, "pane_rows": 20},
        {"id": "1", "is_plugin": False, "is_focused": False, "pane_x": 40, "pane_y": 0, "pane_columns": 40, "pane_rows": 20},
        {"id": "2", "is_plugin": False, "is_focused": False, "pane_x": 80, "pane_y": 0, "pane_columns": 40, "pane_rows": 20},
    ]
    WIN = (0.0, 0.0, 1200.0, 800.0)

    def test_skins_snacks_toys_and_collectibles_swift_parity(self) -> None:
        swift_src = PET_SOURCE_PATH.read_text(encoding="utf-8")
        for skin in PET_SKINS:
            self.assertIn(f"case {skin}", swift_src)
        for snack in PET_SNACKS:
            self.assertIn(f'"{snack}"', swift_src)
        for toy in PET_TOYS:
            self.assertIn(f'"{toy}"', swift_src)
        for prop in PET_COLLECTIBLES:
            self.assertIn(f'"{prop}"', swift_src)

        self.assertEqual(resolve_effective_skin("auto", "morning"), "solar")
        self.assertEqual(resolve_effective_skin("auto", "day"), "synth")
        self.assertEqual(resolve_effective_skin("auto", "evening"), "vapor")
        self.assertEqual(resolve_effective_skin("auto", "night"), "frost")
        self.assertEqual(resolve_effective_skin("amber", "night"), "amber")

    def test_contextual_alert_label_and_multi_alert_scout(self) -> None:
        self.assertEqual(format_pane_alert_label("!", None), "!")
        self.assertEqual(format_pane_alert_label("!", {"title": "new session"}), "!")
        self.assertEqual(format_pane_alert_label("!", {"title": "fix auth bug"}), "! FIX AUTH BUG")
        self.assertEqual(format_pane_alert_label("!", {"title": "audio transcription"}), "! AUDIO TRANSCRIPTION")
        self.assertEqual(format_pane_alert_label("READY", {"title": "fix auth bug"}), "✓ FIX AUTH BUG")
        swift_src = PET_SOURCE_PATH.read_text(encoding="utf-8")
        self.assertIn("drawMarqueeText", swift_src)
        self.assertIn("ctx.clip(to:", swift_src)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                brain = PetBrain("demo", rng=random.Random(3), now_mono=0.0, now_wall=_wall(2026, 12, 10, 14), persist=False)
                base_alert = {"x": 300.0, "y": 100.0, "mood": "alert", "label": "!", "flip": False, "hide": False, "pane_id": "0"}
                states_multi = {
                    "0": {"status": "waiting", "title": "api tests"},
                    "1": {"status": "waiting", "title": "db schema"},
                    "2": {"status": "idle"},
                }
                res = brain.step(base_alert, panes=self.PANES, states=states_multi, win_rect=self.WIN, now_mono=2.0, now_wall=_wall(2026, 12, 10, 14))
                self.assertEqual(res["label"], "! API TESTS")
                self.assertEqual(res["scout_mode"], "alert")
                self.assertEqual(res["scout_label"], "!")
                self.assertGreater(res["scout_x"], 400.0)

                # Overdrive triggers orbit mode + coil collectible when 3 panes work
                base_work = {"x": 300.0, "y": 700.0, "mood": "working", "label": "", "flip": False, "hide": False, "pane_id": "0"}
                states_od = {
                    "0": {"status": "working"},
                    "1": {"status": "working"},
                    "2": {"status": "working"},
                }
                res_od = brain.step(base_work, panes=self.PANES, states=states_od, win_rect=self.WIN, now_mono=5.0, now_wall=_wall(2026, 12, 10, 23))
                self.assertTrue(res_od["overdrive"])
                self.assertEqual(res_od["scout_mode"], "orbit")
                self.assertIn("coil", res_od["props"])
                self.assertIn("lantern", compute_collectibles(brain.memory, tier=0))

    def test_bonds_memory_and_journal_card_width(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                w = _wall(2026, 12, 10, 10)
                brain = PetBrain("demo", rng=random.Random(9), now_mono=0.0, now_wall=w, persist=True)
                self.assertEqual(brain.set_name("Pixel Fox!!"), "PIXELFOX")
                self.assertEqual(brain.set_skin("vapor"), "vapor")
                self.assertEqual(brain.record_petted(now_wall=w), 1)
                self.assertEqual(brain.record_snack("coffee", now_wall=w), "CAFFEINE+")
                self.assertEqual(brain.record_snack("coffee", now_wall=w), "CAFFEINE+")
                self.assertEqual(brain.record_snack("ramen", now_wall=w), "UMAMI ♥")
                self.assertEqual(brain.record_toy("ball", now_wall=w), 1)

                reloaded = load_pet_memory(now_wall=w)
                self.assertEqual(reloaded["name"], "PIXELFOX")
                self.assertEqual(reloaded["skin"], "vapor")
                self.assertEqual(reloaded["snacks_eaten"], 3)
                self.assertEqual(reloaded["pets_given"], 1)
                self.assertEqual(reloaded["toys_played"], 1)
                self.assertIn("mug", reloaded["collectibles"])
                self.assertIn("bento", reloaded["collectibles"])
                self.assertIn("yarn", reloaded["collectibles"])

                card = render_pet_journal(reloaded, {"chapter": "groover", "anim": "synth_headphones", "skin": "vapor"}, tier=2, use_color=False)
                self.assertIn("PIXELFOX", card)
                self.assertIn("coffee (2)", card)
                for line in card.splitlines():
                    self.assertLessEqual(len(line), 64)

    def test_atari_quips_corpus_shuffle_bag_and_chatter_modes(self) -> None:
        from panemog.pet_brain import CHATTER_MODES
        from panemog.pet_quips import (
            ALL_QUIPS,
            PET_QUIPS,
            QUIP_CATEGORIES,
            compose_window_quip,
            pick_quip,
            total_quip_count,
        )

        self.assertGreaterEqual(total_quip_count(), 550)
        self.assertEqual(total_quip_count(), len(ALL_QUIPS))
        self.assertGreaterEqual(CHATTER_MODES["normal"][0], 180.0)
        for cat in QUIP_CATEGORIES:
            pool = PET_QUIPS[cat]
            self.assertGreaterEqual(len(pool), 20)
            self.assertEqual(len(pool), len(set(pool)))
            for line in pool:
                self.assertTrue(line.strip())
                self.assertLessEqual(len(line), 64)

        self.assertIn(pick_quip("idle"), PET_QUIPS["idle"])
        with self.assertRaises(ValueError):
            pick_quip("nonexistent")

        # Window-mirroring quip composer reflects live tasks, repos, topics, waiting & overdrive
        q_wait = compose_window_quip(
            {"1": {"status": "waiting", "title": "api tests", "cwd": "/tmp/callbridge", "agent": "claude"}},
            mood="alert",
            rng=random.Random(1),
        )
        self.assertLessEqual(len(q_wait), 64)
        self.assertTrue("API TESTS" in q_wait or "CALLBRIDGE" in q_wait)

        q_work = compose_window_quip(
            {"0": {"status": "working", "title": "fix audio bug", "cwd": "/tmp/panemog", "agent": "agy"}},
            mood="working",
            rng=random.Random(2),
        )
        self.assertLessEqual(len(q_work), 64)
        self.assertTrue(any(tok in q_work for tok in ("PANEMOG", "AUDIO", "BUG", "FIX", "AGY")))

        q_od = compose_window_quip(
            {
                "0": {"status": "working", "title": "task a", "cwd": "/tmp/repoA"},
                "1": {"status": "working", "title": "task b", "cwd": "/tmp/repoB"},
                "2": {"status": "working", "title": "task c", "cwd": "/tmp/repoC"},
            },
            mood="working",
            overdrive=True,
            rng=random.Random(3),
        )
        self.assertLessEqual(len(q_od), 64)
        self.assertTrue(any(tok in q_od for tok in ("3X", "3 ", "REPOA", "TASK A")))

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                w = _wall(2026, 12, 10, 14)
                brain = PetBrain("demo", rng=random.Random(21), now_mono=0.0, now_wall=w, persist=False)

                # Non-repeating shuffle-bag across 25 idle draws
                spoken = [brain.next_quip("idle", now_wall=w) for _ in range(25)]
                self.assertEqual(len(spoken), len(set(spoken)))
                self.assertEqual(brain.memory["quips_spoken"], 25)

                # Normal mode stays calm on startup (no instant boot speech spam)
                base_work = {"x": 300.0, "y": 400.0, "mood": "working", "label": "", "flip": False, "hide": False}
                r_start = brain.step(base_work, panes=self.PANES, states={"0": {"status": "working"}}, win_rect=self.WIN, now_mono=1.0, now_wall=w)
                self.assertNotIn("whisper", r_start)

                # Infrequent chatter fires after chatty interval elapses & mirrors window state
                brain.set_chatter("chatty", now_mono=10.0, now_wall=w)
                r_quip = brain.step(
                    base_work,
                    panes=self.PANES,
                    states={"0": {"status": "working", "title": "pet game", "cwd": "/tmp/panemog"}},
                    win_rect=self.WIN,
                    now_mono=220.0,
                    now_wall=w,
                )
                self.assertTrue(r_quip.get("whisper"))
                self.assertGreaterEqual(r_quip["whisper_ttl"], 4.2)

                # Deep sleep & chatter=off stay quiet
                brain.set_chatter("off", now_mono=220.0, now_wall=w)
                self.assertEqual(brain.memory["chatter"], "off")
                r_silent = brain.step(base_work, panes=self.PANES, states={"0": {"status": "working"}}, win_rect=self.WIN, now_mono=900.0, now_wall=w)
                self.assertNotIn("whisper", r_silent)

                brain.set_chatter("on", now_mono=900.0, now_wall=w)
                self.assertEqual(brain.memory["chatter"], "normal")
                base_idle = {"x": 1100.0, "y": 760.0, "mood": "idle", "label": "", "flip": False, "hide": False}
                brain.idle_since = 0.0
                brain.last_mood = "idle"
                brain.next_quip_at = 1300.0
                r_sleep = brain.step(base_idle, panes=self.PANES, states={}, win_rect=self.WIN, now_mono=1400.0, now_wall=w)
                self.assertNotIn("whisper", r_sleep)

                # Record Breakout game result & unlock breaker collectible
                gres = brain.record_game_result(game="breakout", score=1250, wave=3, bricks=42, now_wall=w)
                self.assertTrue(gres["is_new_high"])
                self.assertEqual(gres["high_score"], 1250)
                self.assertIn("breaker", compute_collectibles(brain.memory, tier=0))
                self.assertEqual(brain.memory["breakout_best_wave"], 3)

                # Record Missile Command result, unlock commander collectible & build_pane_cities
                from panemog.pet_brain import build_pane_cities

                mres = brain.record_game_result(game="missile", score=3400, wave=4, intercepts=22, now_wall=w)
                self.assertTrue(mres["is_new_high"])
                self.assertEqual(mres["high_score"], 3400)
                self.assertIn("commander", compute_collectibles(brain.memory, tier=0))
                self.assertEqual(brain.memory["missile_best_wave"], 4)
                self.assertEqual(brain.memory["missile_intercepts"], 22)

                cities = build_pane_cities(
                    [
                        {"id": "terminal_2", "pane_x": 40, "pane_y": 0, "is_plugin": False},
                        {"id": "terminal_0", "pane_x": 0, "pane_y": 0, "is_plugin": False},
                        {"id": "plugin_9", "pane_x": 0, "pane_y": 0, "is_plugin": True},
                    ],
                    {
                        "0": {"status": "waiting", "title": "fix auth", "cwd": "/tmp/callbridge"},
                        "2": {"status": "idle", "flash_mode": "done", "cwd": "/tmp/panemog"},
                    },
                )
                self.assertEqual(len(cities), 2)
                self.assertEqual(cities[0], {"id": "0", "label": "FIX AUTH", "status": "waiting", "repo": "CALLBRIDGE"})
                self.assertEqual(cities[1], {"id": "2", "label": "PANEMOG", "status": "done", "repo": "PANEMOG"})


if __name__ == "__main__":
    unittest.main()
