"""Unit tests for the Arcade High-Score Cabinet (`mog scores`)."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import io
import json
import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest import mock

from panemog.config import DEFAULT_CONFIG_TOML, load_config
from panemog.scores import (
    LEADERBOARD_LIMIT,
    RANK_THRESHOLDS,
    RANK_TITLES,
    SCORE_EVENTS,
    cmd_scores,
    configure_scores_parser,
    format_arcade_score,
    load_scores,
    rank_for_points,
    record_score_event,
    render_arcade_cabinet,
    reset_scores,
    resolve_initials,
    sanitize_initials,
    save_scores,
    scan_local_token_usage,
    scores_path,
    set_initials,
    sync_token_scores,
)


def _ts(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute).timestamp()


class ScoreConstantsAndRanksTests(unittest.TestCase):
    def test_score_events_table_matches_spec(self) -> None:
        self.assertEqual(
            SCORE_EVENTS,
            {
                "prompt_sent": 100,
                "turn_done": 250,
                "click_ack": 150,
                "fast_ack": 400,
                "streak_bonus": 150,
                "overdrive_6up": 1500,
                "race_win": 2500,
                "clear_pane": 50,
            },
        )

    def test_rank_progression_and_formatting(self) -> None:
        self.assertEqual(
            RANK_TITLES,
            (
                "COOKED NORMIE",
                "MID OPERATOR",
                "REDPILLED CODER",
                "PANEMAXXED CHAD",
                "SIGMA WARLORD",
                "GIGACHAD OVERLORD",
            ),
        )
        self.assertEqual(rank_for_points(-50), "COOKED NORMIE")
        self.assertEqual(rank_for_points(0), "COOKED NORMIE")
        self.assertEqual(rank_for_points(RANK_THRESHOLDS[1][0] - 1), "COOKED NORMIE")
        for threshold, expected in RANK_THRESHOLDS:
            self.assertEqual(rank_for_points(threshold), expected)
        self.assertEqual(rank_for_points(2_500_000_000), "GIGACHAD OVERLORD")

        self.assertEqual(format_arcade_score(0), "000,000")
        self.assertEqual(format_arcade_score(2500), "002,500")
        self.assertEqual(format_arcade_score(42800), "042,800")
        self.assertEqual(format_arcade_score(1_234_567), "1,234,567")


class InitialsSanitizationTests(unittest.TestCase):
    def test_resolve_initials_priority_and_sanitization(self) -> None:
        self.assertEqual(resolve_initials(env={"USER": "simsies"}), "SIM")
        self.assertEqual(resolve_initials(env={"USER": "j.c.s!"}), "JCS")
        self.assertEqual(resolve_initials(env={"USER": "ab"}), "ABX")
        self.assertEqual(resolve_initials(env={"USER": "7"}), "7XX")
        self.assertEqual(resolve_initials(env={"USER": "---"}), "MOG")
        self.assertEqual(resolve_initials(env={}), "MOG")

        cfg = {"retro": {"arcade_initials": "dr-j"}}
        self.assertEqual(resolve_initials(cfg, env={"USER": "simsies"}), "DRJ")

        empty_cfg = {"retro": {"arcade_initials": "   "}}
        self.assertEqual(resolve_initials(empty_cfg, env={"USER": "alice"}), "ALI")

        self.assertEqual(sanitize_initials("  x_y-9 "), "XY9")
        self.assertEqual(sanitize_initials(None, fallback="ace"), "ACE")

    def test_set_initials_updates_config_and_existing_scores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_file = tmp_path / "config.toml"
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # 1. Creates missing config file
                res = set_initials("j.c.s!", cfg_path=cfg_file)
                self.assertEqual(res, "JCS")
                self.assertEqual(load_config(cfg_file)["retro"]["arcade_initials"], "JCS")

                # 2. Updates existing config file without [retro] while preserving comments/sections
                cfg_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
                res2 = set_initials("simsies", cfg_path=cfg_file)
                self.assertEqual(res2, "SIM")
                parsed = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(parsed["retro"]["arcade_initials"], "SIM")
                self.assertEqual(parsed["grid"]["session"], "panemog")

                # 3. Replaces existing [retro].arcade_initials preserving comments and subsequent sections
                cfg_file.write_text(
                    '[grid]\nsession = "panemog"\n\n[retro]\n# retro settings\narcade_initials = "OLD#1"  # keep me\n\n[sound]\nenabled = false\n',
                    encoding="utf-8",
                )
                record_score_event("prompt_sent", now=_ts(2026, 12, 9))
                res3 = set_initials("neo", cfg_path=cfg_file)
                self.assertEqual(res3, "NEO")
                raw_after = cfg_file.read_text(encoding="utf-8")
                self.assertIn("# keep me", raw_after)
                self.assertIn("# retro settings", raw_after)
                parsed3 = tomllib.loads(raw_after)
                self.assertEqual(parsed3["retro"]["arcade_initials"], "NEO")
                self.assertFalse(parsed3["sound"]["enabled"])
                # Existing scores.json profile stays synchronized
                self.assertEqual(load_scores()["profile"]["initials"], "NEO")

                # 4. Inserts arcade_initials into existing [retro] block lacking key
                cfg_file.write_text(
                    '[retro]\n# empty retro table\n\n[sound]\nenabled = false\n',
                    encoding="utf-8",
                )
                set_initials("ace", cfg_path=cfg_file)
                parsed4 = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(parsed4["retro"]["arcade_initials"], "ACE")

                # 5. Ignores fake [retro] inside multiline TOML strings
                cfg_file.write_text(
                    '[grid]\nnote = """\n[retro]\narcade_initials = "FAK"\n"""\n',
                    encoding="utf-8",
                )
                set_initials("win", cfg_path=cfg_file)
                parsed5 = tomllib.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(parsed5["retro"]["arcade_initials"], "WIN")
                self.assertIn("FAK", parsed5["grid"]["note"])

                # 6. Rejects empty / symbol-only initials
                with self.assertRaises(ValueError):
                    set_initials("---", cfg_path=cfg_file)
                with self.assertRaises(ValueError):
                    set_initials("", cfg_path=cfg_file)

                # Zero stray temp files
                stray = [p.name for p in tmp_path.iterdir() if p.name.startswith(".tmp-")]
                self.assertEqual(stray, [])


class ScorePersistenceAndEventsTests(unittest.TestCase):
    def test_empty_and_corrupt_state_returns_clean_zeroes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "USER": "simsies"},
                clear=False,
            ):
                self.assertEqual(scores_path(), Path(tmp) / "scores.json")
                data = load_scores()
                self.assertEqual(data["profile"]["initials"], "SIM")
                self.assertEqual(data["profile"]["total_points"], 0)
                self.assertEqual(data["profile"]["best_daily"], 0)
                self.assertEqual(data["profile"]["best_streak"], 0)
                self.assertEqual(
                    data["profile"]["counters"],
                    {
                        "prompts": 0,
                        "done": 0,
                        "acks": 0,
                        "races_won": 0,
                        "overdrives": 0,
                        "clears": 0,
                    },
                )
                self.assertEqual(data["daily"], {})
                self.assertEqual(data["leaderboard"], [])

                # Corrupt JSON recovers safely
                scores_path().write_text("{bad json", encoding="utf-8")
                corrupt = load_scores()
                self.assertEqual(corrupt["profile"]["total_points"], 0)
                self.assertEqual(corrupt["leaderboard"], [])

                # Invalid field types sanitize cleanly
                scores_path().write_text(
                    json.dumps(
                        {
                            "profile": {
                                "initials": "jcs",
                                "total_points": True,
                                "best_daily": -10,
                                "counters": {"prompts": "bad", "done": 3},
                            },
                            "daily": {},
                            "leaderboard": [],
                        }
                    ),
                    encoding="utf-8",
                )
                sanitized = load_scores()
                self.assertEqual(sanitized["profile"]["initials"], "JCS")
                self.assertEqual(sanitized["profile"]["total_points"], 0)
                self.assertEqual(sanitized["profile"]["best_daily"], 0)
                self.assertEqual(sanitized["profile"]["counters"]["prompts"], 0)
                self.assertEqual(sanitized["profile"]["counters"]["done"], 3)

    def test_record_score_events_counters_and_streak_multiplier(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"retro": {"arcade_initials": "JCS"}}
            day_ts = _ts(2026, 12, 9, 14, 30)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                r1 = record_score_event(
                    "prompt_sent", cfg=cfg, session="panemog", pane_id="1", now=day_ts
                )
                self.assertEqual(r1["event"], "prompt_sent")
                self.assertEqual(r1["delta"], 100)
                self.assertEqual(r1["total_points"], 100)
                self.assertEqual(r1["daily_points"], 100)
                self.assertEqual(r1["rank"], "COOKED NORMIE")
                self.assertEqual(r1["initials"], "JCS")

                r2 = record_score_event("turn_done", cfg=cfg, now=day_ts + 5)
                self.assertEqual(r2["delta"], 250)

                r3 = record_score_event("click_ack", cfg=cfg, streak=2, now=day_ts + 10)
                self.assertEqual(r3["delta"], 150)

                r4 = record_score_event("fast_ack", cfg=cfg, streak=3, now=day_ts + 15)
                self.assertEqual(r4["delta"], 400)

                r5 = record_score_event("streak_bonus", cfg=cfg, streak=4, now=day_ts + 20)
                self.assertEqual(r5["delta"], 600)

                r6 = record_score_event("overdrive_6up", cfg=cfg, now=day_ts + 25)
                self.assertEqual(r6["delta"], 1500)
                self.assertEqual(r6["rank"], "COOKED NORMIE")

                r7 = record_score_event("race_win", cfg=cfg, now=day_ts + 30)
                self.assertEqual(r7["delta"], 2500)

                r8 = record_score_event("clear_pane", cfg=cfg, now=day_ts + 35)
                self.assertEqual(r8["delta"], 50)

                expected_total = 100 + 250 + 150 + 400 + 600 + 1500 + 2500 + 50
                self.assertEqual(r8["total_points"], expected_total)
                self.assertEqual(r8["daily_points"], expected_total)

                # Zero streak gives 0 delta on streak_bonus
                r9 = record_score_event("streak_bonus", cfg=cfg, streak=0, now=day_ts + 40)
                self.assertEqual(r9["delta"], 0)

                # Explicit points override across token rank tiers
                r10 = record_score_event("prompt_sent", cfg=cfg, points=1_000_000, now=day_ts + 45)
                self.assertEqual(r10["delta"], 1_000_000)
                self.assertEqual(r10["total_points"], expected_total + 1_000_000)
                self.assertEqual(r10["rank"], "MID OPERATOR")

                loaded = load_scores(cfg=cfg)
                self.assertEqual(loaded["profile"]["best_streak"], 4)
                self.assertEqual(
                    loaded["profile"]["counters"],
                    {
                        "prompts": 2,
                        "done": 1,
                        "acks": 2,
                        "races_won": 1,
                        "overdrives": 1,
                        "clears": 1,
                    },
                )
                # Same day stays single leaderboard entry
                self.assertEqual(len(loaded["leaderboard"]), 1)
                self.assertEqual(loaded["leaderboard"][0]["date"], "2026-12-09")
                self.assertEqual(loaded["leaderboard"][0]["points"], expected_total + 1_000_000)

                # Invalid inputs raise ValueError
                with self.assertRaises(ValueError):
                    record_score_event("bogus_event", cfg=cfg)
                with self.assertRaises(ValueError):
                    record_score_event("prompt_sent", cfg=cfg, points=-1)
                with self.assertRaises(ValueError):
                    record_score_event("prompt_sent", cfg=cfg, points=True)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    record_score_event("prompt_sent", cfg=cfg, now=float("nan"))
                with self.assertRaises(ValueError):
                    record_score_event("prompt_sent", cfg=cfg, now=True)  # type: ignore[arg-type]

    def test_daily_rollover_and_top_10_leaderboard_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"retro": {"arcade_initials": "JCS"}}
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # Record 12 separate days with varying scores
                for day_num in range(1, 13):
                    pts = day_num * 1000
                    record_score_event(
                        "race_win",
                        cfg=cfg,
                        points=pts,
                        streak=day_num % 5 + 1,
                        now=_ts(2026, 12, day_num, 15, 0),
                    )
                # Add a second event on day 3 to verify accumulation without duplicate rows
                res_day3 = record_score_event(
                    "prompt_sent",
                    cfg=cfg,
                    now=_ts(2026, 12, 3, 18, 0),
                )
                self.assertEqual(res_day3["daily_points"], 3100)

                data = load_scores(cfg=cfg)
                self.assertEqual(len(data["daily"]), 12)
                self.assertEqual(data["profile"]["best_daily"], 12000)
                self.assertEqual(data["profile"]["total_points"], sum(d * 1000 for d in range(1, 13)) + 100)

                lb = data["leaderboard"]
                self.assertEqual(len(lb), LEADERBOARD_LIMIT)
                self.assertEqual(lb[0]["date"], "2026-12-12")
                self.assertEqual(lb[0]["points"], 12000)
                self.assertEqual(lb[-1]["date"], "2026-12-03")
                self.assertEqual(lb[-1]["points"], 3100)
                # Strictly sorted descending
                self.assertEqual([e["points"] for e in lb], sorted((e["points"] for e in lb), reverse=True))

    def test_atomic_save_and_reset_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                record_score_event("race_win", cfg={"retro": {"arcade_initials": "JCS"}}, now=_ts(2026, 12, 9))
                original = scores_path().read_text(encoding="utf-8")

                with mock.patch("panemog.scores.os.replace", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        save_scores({"profile": {"initials": "BAD", "total_points": 999}})

                # Original preserved and no leftover .tmp-* files
                self.assertEqual(scores_path().read_text(encoding="utf-8"), original)
                stray = [p.name for p in Path(tmp).iterdir() if p.name.startswith(".tmp-")]
                self.assertEqual(stray, [])

                reset_scores()
                self.assertFalse(scores_path().exists())
                self.assertEqual(load_scores()["profile"]["total_points"], 0)
                # Reset when already empty is a clean no-op
                reset_scores()


class CabinetRenderAndCliTests(unittest.TestCase):
    def test_render_arcade_cabinet_and_cpu_rivals_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"retro": {"arcade_initials": "JCS"}}
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                empty = load_scores(cfg=cfg)

                plain_no_rivals = render_arcade_cabinet(
                    empty, today="2026-12-09", include_cpu_rivals=False
                )
                self.assertIn("PANEMOG ARCADE // HIGH SCORES", plain_no_rivals)
                self.assertIn("COOKED NORMIE", plain_no_rivals)
                self.assertIn("NO RUNS RECORDED YET", plain_no_rivals)
                self.assertNotIn("ATR", plain_no_rivals)
                self.assertNotIn("\x1b[", plain_no_rivals)

                with_rivals = render_arcade_cabinet(
                    empty, today="2026-12-09", include_cpu_rivals=True
                )
                self.assertIn("ATR     50,000,000", with_rivals)
                self.assertIn("SID     10,000,000", with_rivals)
                self.assertIn("MOG      1,000,000", with_rivals)
                self.assertIn("1983-CPU", with_rivals)

                # Equal border width on all box rows
                widths = {len(line) for line in with_rivals.splitlines()}
                self.assertEqual(len(widths), 1)

                # Real run interleaves between ATR and SID
                record_score_event("race_win", cfg=cfg, points=12_345_678, streak=5, now=_ts(2026, 12, 9))
                populated = load_scores(cfg=cfg)
                rendered = render_arcade_cabinet(
                    populated, today="2026-12-09", include_cpu_rivals=True
                )
                self.assertIn("JCS     12,345,678", rendered)
                self.assertIn("REDPILLED CODER", rendered)
                self.assertIn("MAX STREAK: 5x", rendered)
                # CPU rivals still shown when < 3 real days exist
                self.assertIn("ATR     50,000,000", rendered)

                # Once 3 real days exist, CPU rivals disappear even with include_cpu_rivals=True
                record_score_event("turn_done", cfg=cfg, now=_ts(2026, 12, 8))
                record_score_event("turn_done", cfg=cfg, now=_ts(2026, 12, 7))
                three_days = load_scores(cfg=cfg)
                no_cpu_needed = render_arcade_cabinet(
                    three_days, today="2026-12-09", include_cpu_rivals=True
                )
                self.assertNotIn("1983-CPU", no_cpu_needed)
                self.assertNotIn("ATR     50,000,000", no_cpu_needed)

                # ANSI color option adds SGR codes cleanly
                colored = render_arcade_cabinet(
                    three_days, today="2026-12-09", use_color=True
                )
                self.assertIn("\x1b[", colored)

                # Partial dict and max-rank >= 1,000,000,000 render safely with uniform widths
                max_rendered = render_arcade_cabinet(
                    {"profile": {"initials": "JCS", "total_points": 1_250_400_000}},
                    today="2026-12-09",
                )
                self.assertIn("GIGACHAD OVERLORD", max_rendered)
                self.assertIn("MAX RANK ACHIEVED", max_rendered)
                self.assertIn("1,250,400,000", max_rendered)
                self.assertEqual(len({len(ln) for ln in max_rendered.splitlines()}), 1)

                # save_scores normalizes, sorts descending, and caps leaderboard at 10
                unsorted_entries = [
                    {"initials": "JCS", "points": i * 100, "date": f"2026-11-{i:02d}"}
                    for i in range(1, 13)
                ]
                save_scores({"profile": {"initials": "JCS"}, "leaderboard": unsorted_entries})
                reloaded = load_scores()
                self.assertEqual(len(reloaded["leaderboard"]), LEADERBOARD_LIMIT)
                self.assertEqual(reloaded["leaderboard"][0]["points"], 1200)
                self.assertEqual(reloaded["leaderboard"][-1]["points"], 300)

    def test_cmd_scores_cli_actions_and_json(self) -> None:
        parser = configure_scores_parser(argparse.ArgumentParser(prog="mog scores"))
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_CONFIG": str(cfg_file),
                "PANEMOG_NO_TOKEN_SYNC": "1",
                "USER": "simsies",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                # 1. --initials sets config and outputs JSON
                out_init = io.StringIO()
                args_init = parser.parse_args(["--initials", "jcs", "--json", "--config", str(cfg_file)])
                with redirect_stdout(out_init):
                    rc = cmd_scores(args_init)
                self.assertEqual(rc, 0)
                init_payload = json.loads(out_init.getvalue())
                self.assertTrue(init_payload["ok"])
                self.assertEqual(init_payload["initials"], "JCS")

                # Text initials confirmation
                out_init_txt = io.StringIO()
                with redirect_stdout(out_init_txt):
                    rc = cmd_scores(parser.parse_args(["--initials", "neo", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertIn("NEO", out_init_txt.getvalue())

                # Invalid initials returns exit 2
                err_init = io.StringIO()
                with redirect_stderr(err_init):
                    rc = cmd_scores(parser.parse_args(["--initials", "!!!", "--config", str(cfg_file)]))
                self.assertEqual(rc, 2)

                # 2. Record today's score and verify `show`, `--today`, and `--json`
                cfg = load_config(cfg_file)
                record_score_event("overdrive_6up", cfg=cfg, streak=3)
                record_score_event("turn_done", cfg=cfg, streak=4)

                out_json = io.StringIO()
                with redirect_stdout(out_json):
                    rc = cmd_scores(parser.parse_args(["--json", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                payload = json.loads(out_json.getvalue())
                self.assertEqual(payload["initials"], "NEO")
                self.assertEqual(payload["total_points"], 1750)
                self.assertEqual(payload["today_points"], 1750)
                self.assertEqual(payload["rank"], "COOKED NORMIE")
                self.assertEqual(len(payload["leaderboard"]), 1)

                out_today_json = io.StringIO()
                with redirect_stdout(out_today_json):
                    rc = cmd_scores(parser.parse_args(["--today", "--json", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                today_payload = json.loads(out_today_json.getvalue())
                self.assertEqual(today_payload["mode"], "today")
                self.assertEqual(today_payload["points"], 1750)
                self.assertEqual(today_payload["stats"]["overdrives"], 1)
                self.assertEqual(today_payload["stats"]["done"], 1)

                out_text = io.StringIO()
                with redirect_stdout(out_text):
                    rc = cmd_scores(parser.parse_args(["--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertIn("PANEMOG ARCADE // HIGH SCORES", out_text.getvalue())
                self.assertIn("NEO        001,750", out_text.getvalue())
                self.assertIn("ATR     50,000,000", out_text.getvalue())

                out_text_no_rivals = io.StringIO()
                with redirect_stdout(out_text_no_rivals):
                    rc = cmd_scores(parser.parse_args(["--no-rivals", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertNotIn("ATR     50,000,000", out_text_no_rivals.getvalue())

                out_today_txt = io.StringIO()
                with redirect_stdout(out_today_txt):
                    rc = cmd_scores(parser.parse_args(["--today", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertIn("PANEMOG ARCADE // TODAY", out_today_txt.getvalue())
                self.assertIn("NEO  001,750", out_today_txt.getvalue())

                # 3. Reset confirmation gates & --yes
                err_reset = io.StringIO()
                with (
                    mock.patch("sys.stdin.isatty", return_value=False),
                    redirect_stderr(err_reset),
                ):
                    rc = cmd_scores(parser.parse_args(["--reset", "--config", str(cfg_file)]))
                self.assertEqual(rc, 2)
                self.assertEqual(load_scores(cfg=cfg)["profile"]["total_points"], 1750)

                # Conflict --reset + --initials
                with redirect_stderr(io.StringIO()):
                    rc = cmd_scores(
                        parser.parse_args(["--reset", "--yes", "--initials", "ABC", "--config", str(cfg_file)])
                    )
                self.assertEqual(rc, 2)

                # Interactive TTY decline keeps data
                with (
                    mock.patch("sys.stdin.isatty", return_value=True),
                    mock.patch("builtins.input", return_value="n"),
                    redirect_stdout(io.StringIO()),
                ):
                    rc = cmd_scores(parser.parse_args(["--reset", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertEqual(load_scores(cfg=cfg)["profile"]["total_points"], 1750)

                # Non-interactive --reset --yes --json wipes scores
                out_reset = io.StringIO()
                with redirect_stdout(out_reset):
                    rc = cmd_scores(parser.parse_args(["--reset", "--yes", "--json", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(out_reset.getvalue())["reset"])
                self.assertEqual(load_scores(cfg=cfg)["profile"]["total_points"], 0)

                # Positional `reset --yes` text mode works too
                record_score_event("prompt_sent", cfg=cfg)
                out_pos_reset = io.StringIO()
                with redirect_stdout(out_pos_reset):
                    rc = cmd_scores(parser.parse_args(["reset", "--yes", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                self.assertIn("reset", out_pos_reset.getvalue().lower())
                self.assertEqual(load_scores(cfg=cfg)["profile"]["total_points"], 0)

                # Minimal Namespace() works directly and honors NO_COLOR even on TTY
                out_min = io.StringIO()
                with (
                    mock.patch("sys.stdout.isatty", return_value=True),
                    mock.patch.dict(os.environ, {"NO_COLOR": "1"}, clear=False),
                    redirect_stdout(out_min),
                ):
                    rc = cmd_scores(argparse.Namespace())
                self.assertEqual(rc, 0)
                self.assertIn("PANEMOG ARCADE // HIGH SCORES", out_min.getvalue())
                self.assertNotIn("\x1b[", out_min.getvalue())

                # Unknown action returns exit 2
                with redirect_stderr(io.StringIO()):
                    rc = cmd_scores(argparse.Namespace(action="bogus", config=str(cfg_file)))
                self.assertEqual(rc, 2)


class TokenScoringSyncTests(unittest.TestCase):
    def test_scan_local_token_usage_claude_agy_codex_and_dedup(self) -> None:
        now_ts = _ts(2026, 12, 9, 20, 0)
        ts_iso = datetime(2026, 12, 9, 15, 0).astimezone().isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude_dir = root / "claude" / "proj"
            agy_dir = root / "agy" / "conv1" / ".system_generated" / "logs"
            codex_dir = root / "codex" / "2026" / "12" / "09"
            claude_dir.mkdir(parents=True)
            agy_dir.mkdir(parents=True)
            codex_dir.mkdir(parents=True)

            # Claude: streaming chunks sharing message id deduplicated by max token count
            claude_lines = [
                json.dumps(
                    {
                        "timestamp": ts_iso,
                        "message": {
                            "id": "msg_1",
                            "usage": {
                                "input_tokens": 10,
                                "output_tokens": 5,
                                "cache_read_input_tokens": 100,
                                "cache_creation_input_tokens": 50,
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "timestamp": ts_iso,
                        "message": {
                            "id": "msg_1",
                            "usage": {
                                "input_tokens": 10,
                                "output_tokens": 25,
                                "cache_read_input_tokens": 100,
                                "cache_creation_input_tokens": 50,
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "timestamp": ts_iso,
                        "message": {
                            "id": "msg_2",
                            "usage": {
                                "input_tokens": 200,
                                "output_tokens": 50,
                                "cache_read_input_tokens": 0,
                                "cache_creation_input_tokens": 0,
                            },
                        },
                    }
                ),
            ]
            (claude_dir / "session.jsonl").write_text("\n".join(claude_lines) + "\n", encoding="utf-8")

            # AGY: only transcript.jsonl inside hidden .system_generated/logs is read; transcript_full.jsonl ignored
            agy_lines = [
                json.dumps(
                    {
                        "source": "MODEL",
                        "created_at": ts_iso,
                        "input_tokens": 2000,
                        "cache_read_tokens": 500,
                        "output_tokens": 120,
                    }
                ),
                json.dumps(
                    {
                        "source": "MODEL",
                        "created_at": ts_iso,
                        "input_tokens": 1000,
                        "cache_read_tokens": 0,
                        "output_tokens": 80,
                    }
                ),
            ]
            (agy_dir / "transcript.jsonl").write_text("\n".join(agy_lines) + "\n", encoding="utf-8")
            (agy_dir / "transcript_full.jsonl").write_text(
                json.dumps({"created_at": ts_iso, "input_tokens": 9_999_999, "output_tokens": 1}) + "\n",
                encoding="utf-8",
            )

            # Codex: cumulative total_token_usage snapshots -> max per file (4000, not 1000+4000)
            codex_lines = [
                json.dumps({"timestamp": ts_iso, "payload": {"info": {"total_token_usage": {"total_tokens": 1000}}}}),
                json.dumps({"timestamp": ts_iso, "payload": {"info": {"total_token_usage": {"total_tokens": 4000}}}}),
            ]
            (codex_dir / "rollout.jsonl").write_text("\n".join(codex_lines) + "\n", encoding="utf-8")

            usage = scan_local_token_usage(
                since_days=1,
                claude_dir=root / "claude",
                agy_dir=root / "agy",
                codex_dir=root / "codex",
                now=now_ts,
            )
            self.assertIn("2026-12-09", usage)
            day = usage["2026-12-09"]
            # Claude: msg_1 max(165, 185) + msg_2(250) = 435
            self.assertEqual(day["claude"], 435)
            # AGY: 2620 + 1080 = 3700 (transcript_full.jsonl ignored)
            self.assertEqual(day["agy"], 3700)
            # Codex: max 4000
            self.assertEqual(day["codex"], 4000)
            self.assertEqual(day["total"], 8135)

    def test_sync_token_scores_idempotent_and_1_token_equals_1_point(self) -> None:
        now_ts = _ts(2026, 12, 9, 20, 0)
        ts_iso = datetime(2026, 12, 9, 15, 0).astimezone().isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir_path = root / "state"
            agy_dir = root / "agy" / "c1"
            agy_dir.mkdir(parents=True)
            (agy_dir / "transcript.jsonl").write_text(
                json.dumps(
                    {
                        "source": "MODEL",
                        "created_at": ts_iso,
                        "input_tokens": 800_000_000,
                        "cache_read_tokens": 88_000_000,
                        "output_tokens": 724_288,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            cfg = {"retro": {"arcade_initials": "JCS"}}
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(state_dir_path)}, clear=False):
                # Record existing action counters before token sync
                record_score_event("prompt_sent", cfg=cfg, streak=4, now=now_ts)
                record_score_event("turn_done", cfg=cfg, now=now_ts)

                first = sync_token_scores(
                    cfg=cfg,
                    since_days=1,
                    claude_dir=root / "missing-claude",
                    agy_dir=root / "agy",
                    codex_dir=root / "missing-codex",
                    now=now_ts,
                )
                second = sync_token_scores(
                    cfg=cfg,
                    since_days=1,
                    claude_dir=root / "missing-claude",
                    agy_dir=root / "agy",
                    codex_dir=root / "missing-codex",
                    now=now_ts,
                )
                self.assertEqual(first["profile"]["total_points"], 888_724_288)
                self.assertEqual(first["profile"]["total_tokens"], 888_724_288)
                self.assertEqual(second["profile"]["total_points"], 888_724_288)
                self.assertEqual(rank_for_points(first["profile"]["total_points"]), "SIGMA WARLORD")
                self.assertEqual(first["profile"]["counters"]["prompts"], 1)
                self.assertEqual(first["profile"]["counters"]["done"], 1)
                self.assertEqual(first["profile"]["best_streak"], 4)
                self.assertEqual(rank_for_points(1_000_000_000), "GIGACHAD OVERLORD")

    def test_render_cabinet_uniform_widths_for_billion_token_scores(self) -> None:
        rendered = render_arcade_cabinet(
            {
                "profile": {
                    "initials": "JCS",
                    "total_points": 1_234_567_890,
                    "total_tokens": 1_234_567_890,
                    "token_sources": {"claude": 100_000_000, "agy": 1_100_000_000, "codex": 34_567_890},
                },
                "leaderboard": [
                    {"initials": "JCS", "points": 888_724_288, "date": "2026-12-09", "best_streak": 6, "prompts": 42}
                ],
            },
            today="2026-12-09",
        )
        self.assertIn("888,724,288", rendered)
        self.assertIn("1,234,567,890", rendered)
        self.assertIn("1 RAW TOKEN = 1 PT", rendered)
        widths = {len(line) for line in rendered.splitlines()}
        self.assertEqual(len(widths), 1)
        self.assertLessEqual(next(iter(widths)), 72)

    def test_cmd_scores_sync_action_json(self) -> None:
        parser = configure_scores_parser(argparse.ArgumentParser(prog="mog scores"))
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_CONFIG": str(cfg_file),
                "USER": "simsies",
            }
            today_str = datetime.now().strftime("%Y-%m-%d")
            fake_usage = {
                today_str: {"total": 12_500_000, "claude": 2_500_000, "agy": 10_000_000, "codex": 0}
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.scores.scan_local_token_usage", return_value=fake_usage),
            ):
                out_sync = io.StringIO()
                with redirect_stdout(out_sync):
                    rc = cmd_scores(parser.parse_args(["sync", "--json", "--config", str(cfg_file)]))
                self.assertEqual(rc, 0)
                payload = json.loads(out_sync.getvalue())
                self.assertTrue(payload["ok"])
                self.assertTrue(payload["synced"])
                self.assertEqual(payload["total_points"], 12_500_000)
                self.assertEqual(payload["total_tokens"], 12_500_000)
                self.assertEqual(payload["today_tokens"], 12_500_000)
                self.assertEqual(payload["rank"], "REDPILLED CODER")

    def test_scan_local_token_usage_uses_mtime_size_cache_and_invalidates_on_edit(self) -> None:
        now_ts = _ts(2026, 12, 9, 20, 0)
        ts_iso = datetime(2026, 12, 9, 15, 0).astimezone().isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_root = root / "state"
            claude_dir = root / "claude" / "proj"
            agy_dir = root / "agy" / "conv1"
            codex_dir = root / "codex" / "2026" / "12" / "09"
            claude_dir.mkdir(parents=True)
            agy_dir.mkdir(parents=True)
            codex_dir.mkdir(parents=True)

            (claude_dir / "s.jsonl").write_text(
                json.dumps(
                    {
                        "timestamp": ts_iso,
                        "message": {"id": "m1", "usage": {"input_tokens": 300, "output_tokens": 50}},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            agy_file = agy_dir / "transcript.jsonl"
            agy_file.write_text(
                json.dumps({"created_at": ts_iso, "input_tokens": 1000, "output_tokens": 200}) + "\n",
                encoding="utf-8",
            )
            (codex_dir / "r.jsonl").write_text(
                json.dumps({"timestamp": ts_iso, "payload": {"info": {"total_token_usage": {"total_tokens": 500}}}})
                + "\n",
                encoding="utf-8",
            )

            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(state_root)}, clear=False):
                first = scan_local_token_usage(
                    since_days=1,
                    claude_dir=root / "claude",
                    agy_dir=root / "agy",
                    codex_dir=root / "codex",
                    now=now_ts,
                )
                self.assertEqual(first["2026-12-09"]["total"], 2050)
                self.assertTrue((state_root / "token_scan_cache.json").is_file())

                # Second call hits cache with zero file reparses
                with (
                    mock.patch("panemog.scores._parse_claude_file_tokens", side_effect=AssertionError("reparse claude")),
                    mock.patch("panemog.scores._parse_agy_file_tokens", side_effect=AssertionError("reparse agy")),
                    mock.patch("panemog.scores._parse_codex_file_tokens", side_effect=AssertionError("reparse codex")),
                ):
                    second = scan_local_token_usage(
                        since_days=1,
                        claude_dir=root / "claude",
                        agy_dir=root / "agy",
                        codex_dir=root / "codex",
                        now=now_ts,
                    )
                self.assertEqual(second, first)

                # Modifying only AGY reparses only AGY, keeping Claude & Codex cached
                with agy_file.open("a", encoding="utf-8") as f:
                    f.write(
                        json.dumps({"created_at": ts_iso, "input_tokens": 400, "output_tokens": 100}) + "\n"
                    )
                with (
                    mock.patch("panemog.scores._parse_claude_file_tokens", side_effect=AssertionError("reparse claude")),
                    mock.patch("panemog.scores._parse_codex_file_tokens", side_effect=AssertionError("reparse codex")),
                ):
                    third = scan_local_token_usage(
                        since_days=1,
                        claude_dir=root / "claude",
                        agy_dir=root / "agy",
                        codex_dir=root / "codex",
                        now=now_ts,
                    )
                self.assertEqual(third["2026-12-09"]["agy"], 1700)
                self.assertEqual(third["2026-12-09"]["total"], 2550)


if __name__ == "__main__":
    unittest.main()
