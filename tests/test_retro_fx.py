"""Unit tests for retro pane-title FX and Synthworld streak banners."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.config import DEFAULT_CONFIG
from panemog.retro_fx import (
    GLITCH_GLYPHS,
    animate_glitch_title,
    crt_clear_frames,
    glitch_title_frames,
    play_crt_clear_fx,
    read_active_toast,
    record_streak_clear,
    render_toast_banner,
    resolve_streak_tier,
    streak_state_path,
    toast_path,
)
from panemog.state import save_pane_state


class CrtClearFxTests(unittest.TestCase):
    def test_crt_clear_frames_default_and_widths(self) -> None:
        frames = crt_clear_frames()
        self.assertEqual(
            frames,
            [
                "[▓▓▓▓▓▒▒▒▒▒▒▓▓▓▓▓]",
                "━━━══[ ✦ ]══━━━",
                "──────✦──────",
                "      ·      ",
                "○ new session",
            ],
        )

        custom = crt_clear_frames("○ fresh slot", width=30)
        self.assertEqual(len(custom), 5)
        self.assertEqual(custom[-1], "○ fresh slot")
        self.assertIn("✦", custom[1])
        self.assertIn("✦", custom[2])
        self.assertIn("·", custom[3])

        tiny = crt_clear_frames("done", width=2)
        self.assertEqual(len(tiny), 5)
        self.assertEqual(tiny[-1], "done")

    def test_play_crt_clear_fx_steps_through_frames_via_rename_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "PANEMOG_NO_FX": "0"},
                clear=False,
            ):
                renames: list[tuple[str | None, str, str]] = []
                sleeps: list[float] = []
                stdout_buf = io.StringIO()

                with (
                    mock.patch("panemog.zellij.write_chars") as mock_write_chars,
                    mock.patch("panemog.zellij.write_bytes") as mock_write_bytes,
                    redirect_stdout(stdout_buf),
                ):
                    ok = play_crt_clear_fx(
                        "panemog",
                        "3",
                        DEFAULT_CONFIG,
                        sleep_fn=sleeps.append,
                        rename_fn=lambda s, p, t: renames.append((s, p, t)) or True,
                    )

                self.assertTrue(ok)
                self.assertEqual(stdout_buf.getvalue(), "")
                mock_write_chars.assert_not_called()
                mock_write_bytes.assert_not_called()
                self.assertEqual(sleeps, [0.04, 0.04, 0.04, 0.04])
                self.assertEqual(
                    renames,
                    [
                        ("panemog", "terminal_3", "[▓▓▓▓▓▒▒▒▒▒▒▓▓▓▓▓]"),
                        ("panemog", "terminal_3", "━━━══[ ✦ ]══━━━"),
                        ("panemog", "terminal_3", "──────✦──────"),
                        ("panemog", "terminal_3", "      ·      "),
                        ("panemog", "terminal_3", "○ new session"),
                    ],
                )

    def test_play_crt_clear_fx_uses_pane_agent_ascii_badge_and_custom_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "terminal_5",
                    {"pane_id": "terminal_5", "session": "panemog", "agent": "claude"},
                )
                cfg = {
                    "grid": {"badge_style": "ascii"},
                    "status": {"fresh_glyph": "○", "fresh_title": "ready"},
                    "agents": {"claude": {"ascii_badge": "CC"}},
                    "retro": {"crt_clear": True},
                }
                renames: list[tuple[str | None, str, str]] = []
                ok = play_crt_clear_fx(
                    "panemog",
                    "terminal_5",
                    cfg,
                    step_ms=10,
                    sleep_fn=lambda _s: None,
                    rename_fn=lambda s, p, t: renames.append((s, p, t)),
                )
                self.assertTrue(ok)
                self.assertEqual(renames[-1], ("panemog", "terminal_5", "[CC] ○ ready"))

                renames.clear()
                ok2 = play_crt_clear_fx(
                    "panemog",
                    "5",
                    cfg,
                    final_title="custom end",
                    step_ms=0,
                    sleep_fn=lambda _s: self.fail("should not sleep when step_ms=0"),
                    rename_fn=lambda s, p, t: renames.append((s, p, t)) or True,
                )
                self.assertTrue(ok2)
                self.assertEqual(renames[-1], ("panemog", "terminal_5", "custom end"))

    def test_play_crt_clear_fx_respects_no_fx_config_and_failures(self) -> None:
        renames: list[str] = []
        sleeps: list[float] = []

        with mock.patch.dict(os.environ, {"PANEMOG_NO_FX": "1"}, clear=False):
            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "1",
                    DEFAULT_CONFIG,
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
        self.assertEqual(renames, [])
        self.assertEqual(sleeps, [])

        with mock.patch.dict(os.environ, {"PANEMOG_NO_FX": "0"}, clear=False):
            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "1",
                    {"retro": {"crt_clear": False}},
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "1",
                    {"retro": {"enabled": False}},
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "",
                    DEFAULT_CONFIG,
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
            self.assertEqual(renames, [])
            self.assertEqual(sleeps, [])

            # First frame failure aborts without sleeping
            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "2",
                    DEFAULT_CONFIG,
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, _t: False,
                )
            )
            self.assertEqual(sleeps, [])

            # Mid-animation failure still restores final_title so header is not stuck
            calls: list[str] = []

            def fail_second(_s: str | None, _p: str, title: str) -> bool:
                calls.append(title)
                if len(calls) == 2:
                    return False
                return True

            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "2",
                    DEFAULT_CONFIG,
                    final_title="○ clean",
                    sleep_fn=sleeps.append,
                    rename_fn=fail_second,
                )
            )
            self.assertEqual(calls, ["[▓▓▓▓▓▒▒▒▒▒▒▓▓▓▓▓]", "━━━══[ ✦ ]══━━━", "○ clean"])

            # Exception from rename_fn is handled safely
            def raise_err(_s: str | None, _p: str, _t: str) -> bool:
                raise RuntimeError("zellij missing")

            self.assertFalse(
                play_crt_clear_fx(
                    "panemog",
                    "2",
                    DEFAULT_CONFIG,
                    sleep_fn=sleeps.append,
                    rename_fn=raise_err,
                )
            )


class GlitchTitleFxTests(unittest.TestCase):
    def test_glitch_title_frames_deterministic_left_to_right_decode(self) -> None:
        target = "fix auth bug"
        frames_a = glitch_title_frames(target, steps=5, seed=7)
        frames_b = glitch_title_frames(target, steps=5, seed=7)
        frames_other = glitch_title_frames(target, steps=5, seed=99)

        self.assertEqual(frames_a, frames_b)
        self.assertNotEqual(frames_a[:-1], frames_other[:-1])
        self.assertEqual(len(frames_a), 5)
        self.assertEqual(frames_a[-1], target)

        glyph_set = set(GLITCH_GLYPHS)
        prev_locked = 0
        for idx, frame in enumerate(frames_a[:-1]):
            self.assertEqual(len(frame), len(target))
            locked = (idx * len(target)) // 4
            self.assertGreaterEqual(locked, prev_locked)
            prev_locked = locked
            self.assertEqual(frame[:locked], target[:locked])
            for pos in range(locked, len(target)):
                if target[pos].isspace():
                    self.assertEqual(frame[pos], target[pos])
                else:
                    self.assertIn(frame[pos], glyph_set)

        self.assertEqual(glitch_title_frames("", steps=5), [""])
        self.assertEqual(glitch_title_frames("abc", steps=1), ["abc"])

    def test_animate_glitch_title_formats_and_appends_git_on_final(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "PANEMOG_NO_FX": "0"},
                clear=False,
            ):
                renames: list[tuple[str | None, str, str]] = []
                sleeps: list[float] = []

                with (
                    mock.patch("panemog.retro_fx._is_session_redacted", return_value=False),
                    mock.patch(
                        "panemog.retro_fx.pane_title_with_git",
                        return_value="fix auth bug [wt5/fx*]",
                    ) as mock_git,
                ):
                    ok = animate_glitch_title(
                        "panemog",
                        "4",
                        DEFAULT_CONFIG,
                        agent_name="claude",
                        status="working",
                        task_title="fix auth bug",
                        stalled=False,
                        cwd="/tmp/repo",
                        step_ms=45,
                        sleep_fn=sleeps.append,
                        rename_fn=lambda s, p, t: renames.append((s, p, t)) or True,
                        seed=3,
                    )

                self.assertTrue(ok)
                mock_git.assert_called_once_with(DEFAULT_CONFIG, "fix auth bug", "/tmp/repo")
                self.assertEqual(sleeps, [0.045, 0.045, 0.045, 0.045])
                self.assertEqual(len(renames), 5)
                for sess, term_id, title in renames[:-1]:
                    self.assertEqual(sess, "panemog")
                    self.assertEqual(term_id, "terminal_4")
                    self.assertTrue(title.startswith("🟠 ● "))
                self.assertEqual(
                    renames[-1],
                    ("panemog", "terminal_4", "🟠 ● fix auth bug [wt5/fx*]"),
                )

                # Verify stalled=True passes through to format_pane_title
                stalled_renames: list[str] = []
                self.assertTrue(
                    animate_glitch_title(
                        "panemog",
                        "4",
                        DEFAULT_CONFIG,
                        agent_name="claude",
                        status="working",
                        task_title="fix auth bug",
                        stalled=True,
                        sleep_fn=lambda _s: None,
                        rename_fn=lambda _s, _p, t: stalled_renames.append(t) or True,
                    )
                )
                self.assertTrue(all(t.startswith("🟠 ⏳ ") for t in stalled_renames))
                self.assertEqual(stalled_renames[-1], "🟠 ⏳ fix auth bug")

    def test_animate_glitch_title_never_overwrites_flash_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "PANEMOG_NO_FX": "0"},
                clear=False,
            ):
                # Case 1: flash_token already active before start (stored under numeric ID)
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "waiting",
                        "title": "approve bash",
                        "flash_token": "tok-existing",
                    },
                )
                renames: list[str] = []
                sleeps: list[float] = []
                self.assertFalse(
                    animate_glitch_title(
                        "panemog",
                        "terminal_3",
                        DEFAULT_CONFIG,
                        agent_name="agy",
                        status="working",
                        task_title="new summary",
                        sleep_fn=sleeps.append,
                        rename_fn=lambda _s, _p, t: renames.append(t) or True,
                    )
                )
                self.assertEqual(renames, [])
                self.assertEqual(sleeps, [])

                # Case 2: flash_token appears right before final frame
                save_pane_state(
                    "panemog",
                    "7",
                    {
                        "pane_id": "7",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "working",
                        "title": "old",
                    },
                )
                calls_before_flash: list[str] = []

                def inject_flash_on_4th_sleep(_sec: float) -> None:
                    if len(calls_before_flash) == 4:
                        save_pane_state(
                            "panemog",
                            "7",
                            {
                                "pane_id": "7",
                                "session": "panemog",
                                "agent": "claude",
                                "status": "waiting",
                                "title": "old",
                                "flash_token": "tok-mid",
                            },
                        )

                ok = animate_glitch_title(
                    "panemog",
                    "7",
                    DEFAULT_CONFIG,
                    agent_name="claude",
                    status="working",
                    task_title="ship wave five",
                    sleep_fn=inject_flash_on_4th_sleep,
                    rename_fn=lambda _s, _p, t: calls_before_flash.append(t) or True,
                )
                self.assertFalse(ok)
                self.assertEqual(len(calls_before_flash), 4)
                self.assertNotIn("ship wave five", calls_before_flash[-1])

                # Case 3: direct load_pane_state mock returns flash_token on final check
                mock_renames: list[str] = []
                with mock.patch(
                    "panemog.retro_fx.load_pane_state",
                    side_effect=[{}, {}, {}, {}, {"flash_token": "tok-final"}],
                ) as mock_load:
                    ok_mock = animate_glitch_title(
                        "panemog",
                        "9",
                        DEFAULT_CONFIG,
                        agent_name="agy",
                        status="working",
                        task_title="final guard",
                        sleep_fn=lambda _s: None,
                        rename_fn=lambda _s, _p, t: mock_renames.append(t) or True,
                    )
                self.assertFalse(ok_mock)
                self.assertEqual(len(mock_renames), 4)
                self.assertEqual(mock_load.call_count, 5)

    def test_animate_glitch_title_respects_no_fx_disabled_and_redaction(self) -> None:
        renames: list[str] = []
        sleeps: list[float] = []

        with mock.patch.dict(os.environ, {"PANEMOG_NO_FX": "1"}, clear=False):
            self.assertFalse(
                animate_glitch_title(
                    "panemog",
                    "1",
                    DEFAULT_CONFIG,
                    agent_name="claude",
                    status="working",
                    task_title="secret task",
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
        self.assertEqual(renames, [])

        with mock.patch.dict(os.environ, {"PANEMOG_NO_FX": "0"}, clear=False):
            self.assertFalse(
                animate_glitch_title(
                    "panemog",
                    "1",
                    {"retro": {"glitch_titles": False}},
                    agent_name="claude",
                    status="working",
                    task_title="secret task",
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
            self.assertFalse(
                animate_glitch_title(
                    "panemog",
                    "1",
                    DEFAULT_CONFIG,
                    agent_name="claude",
                    status="working",
                    task_title="   ",
                    sleep_fn=sleeps.append,
                    rename_fn=lambda _s, _p, t: renames.append(t) or True,
                )
            )
            self.assertEqual(renames, [])

            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch.dict(
                    os.environ,
                    {"PANEMOG_STATE_DIR": tmp, "PANEMOG_REDACT": "1"},
                    clear=False,
                ):
                    ok = animate_glitch_title(
                        "panemog",
                        "2",
                        DEFAULT_CONFIG,
                        agent_name="claude",
                        status="working",
                        task_title="sk-ant-secret-repo",
                        cwd="/Users/alice/private",
                        sleep_fn=sleeps.append,
                        rename_fn=lambda _s, _p, t: renames.append(t) or True,
                    )
                    self.assertTrue(ok)
                    self.assertEqual(renames[-1], "🟠 ● slot 2 · claude")
                    for rendered in renames:
                        self.assertNotIn("secret", rendered)
                        self.assertNotIn("alice", rendered)


class StreakBannerAndToastTests(unittest.TestCase):
    def test_paths_and_tier_escalation_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(
                    streak_state_path("panemog"), Path(tmp) / "streak-panemog.json"
                )
                self.assertEqual(toast_path("panemog"), Path(tmp) / "toast-panemog.json")
                self.assertEqual(
                    streak_state_path("../evil/sess").parent, Path(tmp)
                )

                with mock.patch("panemog.retro_fx.play_cue", return_value=True) as mock_cue:
                    r1 = record_streak_clear("panemog", DEFAULT_CONFIG, now=100.0)
                    self.assertEqual(r1["streak"], 1)
                    self.assertEqual(r1["text"], "")
                    self.assertFalse(toast_path("panemog").exists())
                    mock_cue.assert_not_called()

                    r2 = record_streak_clear("panemog", DEFAULT_CONFIG, now=105.0)
                    self.assertEqual(r2["streak"], 2)
                    self.assertEqual(r2["text"], "2x SYNC LOCK")
                    self.assertEqual(r2["tier"], "sync_lock")
                    mock_cue.assert_called_once_with("ack_combo", DEFAULT_CONFIG, combo=2)
                    mock_cue.reset_mock()

                    r3 = record_streak_clear("panemog", DEFAULT_CONFIG, now=110.0)
                    self.assertEqual(r3["streak"], 3)
                    self.assertEqual(r3["text"], "3x HYPER STREAK")
                    self.assertEqual(r3["tier"], "hyper_streak")
                    mock_cue.assert_called_once_with("ack_combo", DEFAULT_CONFIG, combo=3)
                    mock_cue.reset_mock()

                    r4 = record_streak_clear("panemog", DEFAULT_CONFIG, now=115.0)
                    self.assertEqual(r4["streak"], 4)
                    self.assertEqual(r4["text"], "4x NEON OVERDRIVE")
                    self.assertEqual(r4["tier"], "neon_overdrive")
                    mock_cue.assert_called_once_with("ack_combo", DEFAULT_CONFIG, combo=4)
                    mock_cue.reset_mock()

                    r5 = record_streak_clear("panemog", DEFAULT_CONFIG, now=120.0)
                    self.assertEqual(r5["streak"], 5)
                    self.assertEqual(r5["text"], "5x SYNTHWAVE GODLIKE")
                    self.assertEqual(r5["tier"], "synthwave_godlike")
                    mock_cue.assert_called_once_with("overdrive", DEFAULT_CONFIG)
                    mock_cue.reset_mock()

                    r6 = record_streak_clear("panemog", DEFAULT_CONFIG, now=125.0)
                    self.assertEqual(r6["streak"], 6)
                    self.assertEqual(r6["text"], "6x SYNTHWAVE GODLIKE")
                    mock_cue.assert_called_once_with("overdrive", DEFAULT_CONFIG)
                    mock_cue.reset_mock()

                    # Separate session starts independently
                    other = record_streak_clear("work-2", DEFAULT_CONFIG, now=126.0)
                    self.assertEqual(other["streak"], 1)

                    # Exact window expiry (125 + 20 == 145) resets streak to 1
                    reset_res = record_streak_clear("panemog", DEFAULT_CONFIG, now=145.0)
                    self.assertEqual(reset_res["streak"], 1)
                    mock_cue.assert_not_called()

                    # Backward clock skew resets cleanly to 1
                    skew_res = record_streak_clear("panemog", DEFAULT_CONFIG, now=90.0)
                    self.assertEqual(skew_res["streak"], 1)

    def test_toast_persistence_ttl_and_corrupt_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0"},
                clear=False,
            ):
                # Corrupt streak file recovers to 1
                streak_state_path("panemog").write_text("{bad-json", encoding="utf-8")
                with mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen:
                    r1 = record_streak_clear("panemog", DEFAULT_CONFIG, now=200.0)
                    r2 = record_streak_clear("panemog", DEFAULT_CONFIG, now=202.0)
                    mock_popen.assert_not_called()  # PANEMOG_SOUND=0 suppresses playback

                self.assertEqual(r1["streak"], 1)
                self.assertEqual(r2["streak"], 2)
                self.assertFalse(r2["sfx_played"])

                saved = json.loads(toast_path("panemog").read_text(encoding="utf-8"))
                self.assertEqual(saved["text"], "2x SYNC LOCK")
                self.assertEqual(saved["streak"], 2)
                self.assertEqual(saved["tier"], "sync_lock")
                self.assertEqual(saved["created_at"], 202.0)
                self.assertEqual(saved["expires_at"], 206.0)

                active = read_active_toast("panemog", now=205.9)
                self.assertIsNotNone(active)
                self.assertEqual(active["text"], "2x SYNC LOCK")  # type: ignore[index]

                # Exact expiry and post-expiry return None
                self.assertIsNone(read_active_toast("panemog", now=206.0))
                self.assertIsNone(read_active_toast("panemog", now=210.0))

                # Corrupt toast file returns None
                toast_path("panemog").write_text("{corrupt", encoding="utf-8")
                self.assertIsNone(read_active_toast("panemog", now=203.0))

    def test_streak_banners_disabled_and_trigger_sfx_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                with mock.patch("panemog.retro_fx.play_cue") as mock_cue:
                    disabled_cfg = {"retro": {"streak_banners": False}}
                    record_streak_clear("panemog", disabled_cfg, now=10.0)
                    res = record_streak_clear("panemog", disabled_cfg, now=12.0)
                    self.assertEqual(res["streak"], 2)
                    self.assertIsNone(res["toast"])
                    self.assertFalse(toast_path("panemog").exists())
                    mock_cue.assert_not_called()

                    res_no_sfx = record_streak_clear(
                        "panemog",
                        DEFAULT_CONFIG,
                        now=14.0,
                        trigger_sfx=False,
                    )
                    self.assertEqual(res_no_sfx["streak"], 3)
                    self.assertEqual(res_no_sfx["text"], "3x HYPER STREAK")
                    self.assertTrue(toast_path("panemog").is_file())
                    mock_cue.assert_not_called()

    def test_render_toast_banner_formatting_and_bounds(self) -> None:
        self.assertEqual(render_toast_banner(None), "")
        self.assertEqual(render_toast_banner({}), "")
        self.assertEqual(render_toast_banner({"text": "   "}), "")
        self.assertEqual(render_toast_banner({"text": "3x HYPER STREAK"}, width=0), "")

        line = render_toast_banner({"text": "3x HYPER STREAK"}, width=40)
        self.assertEqual(len(line), 40)
        self.assertIn("◈ 3x HYPER STREAK ◈", line)
        self.assertNotIn("\n", line)
        self.assertTrue(line.startswith("═") and line.endswith("═"))

        tight = render_toast_banner({"text": "3x HYPER STREAK"}, width=19)
        self.assertEqual(tight, "◈ 3x HYPER STREAK ◈")

        narrow = render_toast_banner({"text": "3x HYPER STREAK"}, width=10)
        self.assertLessEqual(len(narrow), 10)
        self.assertTrue(narrow.endswith("…"))

        sanitized = render_toast_banner({"text": "2x SYNC\n\x1b[31m LOCK"}, width=40)
        self.assertNotIn("\n", sanitized)
        self.assertNotIn("\x1b", sanitized)
        self.assertIn("◈ 2x SYNC LOCK ◈", sanitized)

        self.assertEqual(resolve_streak_tier(1), ("", "none", None))
        self.assertEqual(resolve_streak_tier(5), ("5x SYNTHWAVE GODLIKE", "synthwave_godlike", "overdrive"))


if __name__ == "__main__":
    unittest.main()
