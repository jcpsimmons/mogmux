"""Unit tests for the multi-timescale CyberPet behavioral brain (`mogmux.pet_brain`)."""

from __future__ import annotations

import json
import os
import random
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from mogmux.pet import PET_SOURCE_PATH
from mogmux.pet_brain import (
    BEHAVIOR_CHAPTERS,
    DAILY_VIBES,
    PET_ANIMATION_GROUPS,
    PET_ANIMATIONS,
    PetBrain,
    circadian_accent,
    circadian_period,
    daily_vibe_for_date,
    load_pet_memory,
    pet_memory_path,
    resolve_companion_tier,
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
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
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
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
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
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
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
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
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


if __name__ == "__main__":
    unittest.main()
