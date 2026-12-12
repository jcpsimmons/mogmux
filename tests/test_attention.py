import io
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.attention import (
    apply_attention_visual,
    attention_colors,
    should_highlight_pane,
)
from panemog.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from panemog.flasher import run_flasher
from panemog.hooks import handle_hook
from panemog.state import load_pane_state, save_pane_state


def _write_toml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


class AttentionVisualTests(unittest.TestCase):
    def test_default_config_and_toml_include_attention_settings(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        status = cfg["status"]
        self.assertEqual(status["attention_style"], "light")
        self.assertEqual(status["attention_bg"], "#F5F1E6")
        self.assertEqual(status["attention_fg"], "#16181D")
        self.assertEqual(status["ready_bg"], "#EBF2F7")
        self.assertEqual(status["ready_fg"], "#16181D")
        self.assertTrue(status["attention_on_done"])
        self.assertFalse(status["attention_on_focused"])
        self.assertTrue(status["attention_clear_on_focus"])

        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        for key in (
            "attention_style",
            "attention_bg",
            "attention_fg",
            "ready_bg",
            "ready_fg",
            "attention_on_done",
            "attention_on_focused",
            "attention_clear_on_focus",
        ):
            self.assertEqual(parsed["status"][key], DEFAULT_CONFIG["status"][key])

    def test_attention_colors_all_styles_for_waiting_and_done(self) -> None:
        base = load_config(Path("/nonexistent/panemog-config.toml"))

        # "light" (default)
        self.assertEqual(attention_colors(base, "waiting"), ("#F5F1E6", "#16181D"))
        self.assertEqual(attention_colors(base, "done"), ("#EBF2F7", "#16181D"))

        # "pulse" uses same palette as "light"
        pulse_cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        pulse_cfg["status"]["attention_style"] = "pulse"
        self.assertEqual(attention_colors(pulse_cfg, "waiting"), ("#F5F1E6", "#16181D"))
        self.assertEqual(attention_colors(pulse_cfg, "done"), ("#EBF2F7", "#16181D"))

        # ready_bg/ready_fg empty falls back to attention_bg/attention_fg
        fallback_cfg = {
            "status": {
                "attention_style": "light",
                "attention_bg": "#FAF5E8",
                "attention_fg": "#20222A",
                "ready_bg": "",
                "ready_fg": "",
            }
        }
        self.assertEqual(attention_colors(fallback_cfg, "done"), ("#FAF5E8", "#20222A"))

        # "amber" uses waiting_bg / waiting_fg (defaulting waiting_bg to #3B2806 if empty)
        amber_default = load_config(Path("/nonexistent/panemog-config.toml"))
        amber_default["status"]["attention_style"] = "amber"
        self.assertEqual(attention_colors(amber_default, "waiting"), ("#241C08", ""))
        self.assertEqual(attention_colors(amber_default, "done"), ("#241C08", ""))

        amber_empty = {"status": {"attention_style": "amber", "waiting_bg": "", "waiting_fg": ""}}
        self.assertEqual(attention_colors(amber_empty, "waiting"), ("#3B2806", ""))
        self.assertEqual(attention_colors(amber_empty, "done"), ("#3B2806", ""))

        # "none" and "title" return empty pair
        for disabled in ("none", "title"):
            off_cfg = {"status": {"attention_style": disabled}}
            self.assertEqual(attention_colors(off_cfg, "waiting"), ("", ""))
            self.assertEqual(attention_colors(off_cfg, "done"), ("", ""))

    def test_should_highlight_pane_focus_and_flags(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))

        # Never flashbangs focused pane by default
        self.assertFalse(should_highlight_pane(cfg, "waiting", "focused"))
        self.assertTrue(should_highlight_pane(cfg, "waiting", "unfocused"))
        self.assertFalse(should_highlight_pane(cfg, "waiting", "unknown"))
        self.assertFalse(should_highlight_pane(cfg, "waiting", "missing"))

        # Done only highlights when unfocused and attention_on_done is True
        self.assertFalse(should_highlight_pane(cfg, "done", "focused"))
        self.assertTrue(should_highlight_pane(cfg, "done", "unfocused"))
        self.assertFalse(should_highlight_pane(cfg, "done", "unknown"))

        # Respects attention_on_focused=True for waiting (still not done)
        cfg_focused = load_config(Path("/nonexistent/panemog-config.toml"))
        cfg_focused["status"]["attention_on_focused"] = True
        self.assertTrue(should_highlight_pane(cfg_focused, "waiting", "focused"))
        self.assertTrue(should_highlight_pane(cfg_focused, "waiting", "unfocused"))
        self.assertFalse(should_highlight_pane(cfg_focused, "done", "focused"))

        # Respects attention_on_done=False
        cfg_no_done = load_config(Path("/nonexistent/panemog-config.toml"))
        cfg_no_done["status"]["attention_on_done"] = False
        self.assertFalse(should_highlight_pane(cfg_no_done, "done", "unfocused"))
        self.assertTrue(should_highlight_pane(cfg_no_done, "waiting", "unfocused"))

        # Disabled styles never highlight
        for disabled in ("none", "title"):
            cfg_off = load_config(Path("/nonexistent/panemog-config.toml"))
            cfg_off["status"]["attention_style"] = disabled
            cfg_off["status"]["attention_on_focused"] = True
            self.assertFalse(should_highlight_pane(cfg_off, "waiting", "unfocused"))
            self.assertFalse(should_highlight_pane(cfg_off, "waiting", "focused"))
            self.assertFalse(should_highlight_pane(cfg_off, "done", "unfocused"))

    def test_apply_attention_visual_respects_pane_tint_on_restore(self) -> None:
        cfg_untinted = load_config(Path("/nonexistent/panemog-config.toml"))
        with mock.patch("panemog.attention.set_pane_color", return_value=True) as mock_color:
            self.assertTrue(
                apply_attention_visual(cfg_untinted, "panemog", "3", "waiting", active=True)
            )
            mock_color.assert_called_with("panemog", "3", bg="#F5F1E6", fg="#16181D")

            mock_color.reset_mock()
            self.assertTrue(
                apply_attention_visual(
                    cfg_untinted, "panemog", "3", "waiting", active=False, agent_name="claude"
                )
            )
            mock_color.assert_called_once_with("panemog", "3", reset=True)

        cfg_tinted = load_config(Path("/nonexistent/panemog-config.toml"))
        cfg_tinted["grid"]["pane_tint"] = True
        with mock.patch("panemog.attention.set_pane_color", return_value=True) as mock_color:
            apply_attention_visual(
                cfg_tinted,
                "panemog",
                "3",
                "waiting",
                active=False,
                agent_name="claude",
                status="idle",
            )
            self.assertEqual(
                mock_color.call_args_list,
                [
                    mock.call("panemog", "3", reset=True),
                    mock.call("panemog", "3", bg="#121018", fg=""),
                ],
            )

            mock_color.reset_mock()
            apply_attention_visual(
                cfg_tinted,
                "panemog",
                "3",
                "waiting",
                active=False,
                agent_name="claude",
                status="working",
            )
            self.assertEqual(
                mock_color.call_args_list,
                [
                    mock.call("panemog", "3", reset=True),
                    mock.call("panemog", "3", bg="#1B1626", fg=""),
                ],
            )

            # Custom agent with explicit fg restores in one call without reset
            cfg_tinted["agents"]["custom"] = {
                "idle_bg": "#101214",
                "working_bg": "#181A1E",
                "fg": "#D8DEE9",
            }
            mock_color.reset_mock()
            apply_attention_visual(
                cfg_tinted,
                "panemog",
                "3",
                "done",
                active=False,
                agent_name="custom",
                status="idle",
            )
            mock_color.assert_called_once_with(
                "panemog", "3", bg="#101214", fg="#D8DEE9"
            )

    def test_run_flasher_waiting_snaps_light_on_unfocused_and_resets_on_focus_while_keeping_title_flash(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "4",
                    {
                        "pane_id": "4",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "approve bash",
                        "flash_token": "tok-wait",
                        "flash_mode": "waiting",
                    },
                )
                renames: list[str] = []
                color_calls: list[dict] = []
                focus_seq = ["unfocused", "unfocused", "focused", "focused", "unfocused"]
                tick_idx = [0]

                def fake_focus(_s: str, _p: str) -> str:
                    idx = tick_idx[0]
                    tick_idx[0] += 1
                    if idx < len(focus_seq):
                        return focus_seq[idx]
                    return "focused"

                def fake_sleep(_sec: float) -> None:
                    if tick_idx[0] >= len(focus_seq):
                        st = load_pane_state("panemog", "4")
                        st.pop("flash_token", None)
                        save_pane_state("panemog", "4", st)

                def fake_set_color(
                    session: str | None,
                    pane_id: str,
                    bg: str = "",
                    fg: str = "",
                    reset: bool = False,
                ) -> bool:
                    color_calls.append(
                        {"session": session, "pane_id": pane_id, "bg": bg, "fg": fg, "reset": reset}
                    )
                    return True

                with (
                    mock.patch("panemog.flasher.pane_focus_state", side_effect=fake_focus),
                    mock.patch(
                        "panemog.flasher.rename_pane",
                        side_effect=lambda _s, _p, title: renames.append(title) or True,
                    ),
                    mock.patch("panemog.attention.set_pane_color", side_effect=fake_set_color),
                ):
                    run_flasher(
                        "panemog",
                        "4",
                        "tok-wait",
                        mode="waiting",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: 0.0,
                    )

                # Applied light mode once on tick 0, snapped to --reset on tick 2 focus,
                # and did NOT re-light on tick 4 blur after user acknowledged by focusing.
                self.assertEqual(
                    color_calls,
                    [
                        {
                            "session": "panemog",
                            "pane_id": "4",
                            "bg": "#F5F1E6",
                            "fg": "#16181D",
                            "reset": False,
                        },
                        {
                            "session": "panemog",
                            "pane_id": "4",
                            "bg": "",
                            "fg": "",
                            "reset": True,
                        },
                    ],
                )
                # Title kept flashing while focused until token was cleared!
                self.assertEqual(
                    renames,
                    [
                        "🔴 WAIT ! approve bash",
                        "🟠 ! approve bash",
                        "🔴 WAIT ! approve bash",
                        "🟠 ! approve bash",
                        "🔴 WAIT ! approve bash",
                    ],
                )

    def test_run_flasher_done_snaps_cool_light_then_resets_on_focus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "title": "cua thing",
                        "flash_token": "tok-done",
                        "flash_mode": "done",
                    },
                )
                renames: list[str] = []
                color_calls: list[dict] = []
                focus_seq = iter(["unfocused", "unfocused", "focused"])
                t = [0.0]

                def fake_sleep(sec: float) -> None:
                    t[0] += sec

                def fake_set_color(
                    session: str | None,
                    pane_id: str,
                    bg: str = "",
                    fg: str = "",
                    reset: bool = False,
                ) -> bool:
                    color_calls.append(
                        {"session": session, "pane_id": pane_id, "bg": bg, "fg": fg, "reset": reset}
                    )
                    return True

                with (
                    mock.patch("panemog.flasher.pane_focus_state", side_effect=focus_seq),
                    mock.patch(
                        "panemog.flasher.rename_pane",
                        side_effect=lambda _s, _p, title: renames.append(title) or True,
                    ),
                    mock.patch("panemog.attention.set_pane_color", side_effect=fake_set_color),
                ):
                    run_flasher(
                        "panemog",
                        "3",
                        "tok-done",
                        mode="done",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: t[0],
                    )

                self.assertEqual(
                    color_calls,
                    [
                        {
                            "session": "panemog",
                            "pane_id": "3",
                            "bg": "#EBF2F7",
                            "fg": "#16181D",
                            "reset": False,
                        },
                        {
                            "session": "panemog",
                            "pane_id": "3",
                            "bg": "",
                            "fg": "",
                            "reset": True,
                        },
                    ],
                )
                self.assertEqual(
                    renames,
                    [
                        "🟡 READY · cua thing",
                        "🔵 ✓ cua thing",
                        "🔵 ✓ cua thing",
                    ],
                )
                self.assertNotIn("flash_token", load_pane_state("panemog", "3"))

    def test_run_flasher_pulse_mode_alternates_light_and_dark_each_tick(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = _write_toml(
                Path(tmp) / "config.toml",
                '[status]\nattention_style = "pulse"\n',
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "5",
                    {
                        "pane_id": "5",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "run deploy",
                        "flash_token": "tok-pulse",
                        "flash_mode": "waiting",
                    },
                )
                color_calls: list[tuple[str, str, bool]] = []
                ticks = [0]

                def fake_sleep(_sec: float) -> None:
                    ticks[0] += 1
                    if ticks[0] >= 4:
                        st = load_pane_state("panemog", "5")
                        st.pop("flash_token", None)
                        save_pane_state("panemog", "5", st)

                def fake_set_color(
                    _s: str | None,
                    _p: str,
                    bg: str = "",
                    fg: str = "",
                    reset: bool = False,
                ) -> bool:
                    color_calls.append((bg, fg, reset))
                    return True

                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.attention.set_pane_color", side_effect=fake_set_color),
                ):
                    run_flasher(
                        "panemog",
                        "5",
                        "tok-pulse",
                        mode="waiting",
                        config_override=str(cfg_path),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: 0.0,
                    )

                self.assertEqual(
                    color_calls,
                    [
                        ("#F5F1E6", "#16181D", False),
                        ("", "", True),
                        ("#F5F1E6", "#16181D", False),
                        ("", "", True),
                    ],
                )

    def test_run_flasher_none_style_never_changes_pane_color(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = _write_toml(
                Path(tmp) / "config.toml",
                '[status]\nattention_style = "none"\n',
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "6",
                    {
                        "pane_id": "6",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "title": "done task",
                        "flash_token": "tok-none",
                        "flash_mode": "done",
                    },
                )
                focus_seq = iter(["unfocused", "focused"])
                with (
                    mock.patch("panemog.flasher.pane_focus_state", side_effect=focus_seq),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.attention.set_pane_color") as mock_color,
                ):
                    run_flasher(
                        "panemog",
                        "6",
                        "tok-none",
                        mode="done",
                        config_override=str(cfg_path),
                        sleep_fn=lambda _s: None,
                        monotonic_fn=lambda: 0.0,
                    )
                mock_color.assert_not_called()

    def test_run_flasher_superseded_token_does_not_clobber_replacement_flasher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "7",
                    {
                        "pane_id": "7",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "confirm edit",
                        "flash_token": "tok-1",
                        "flash_mode": "waiting",
                    },
                )
                color_calls: list[tuple[str, str, bool]] = []

                def fake_sleep(_sec: float) -> None:
                    st = load_pane_state("panemog", "7")
                    st["flash_token"] = "tok-2"
                    save_pane_state("panemog", "7", st)

                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch(
                        "panemog.attention.set_pane_color",
                        side_effect=lambda _s, _p, bg="", fg="", reset=False: color_calls.append(
                            (bg, fg, reset)
                        )
                        or True,
                    ),
                ):
                    run_flasher(
                        "panemog",
                        "7",
                        "tok-1",
                        mode="waiting",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: 0.0,
                    )

                # Applied light mode on tick 0, then exited silently without resetting tok-2's pane.
                self.assertEqual(color_calls, [("#F5F1E6", "#16181D", False)])

    def test_run_flasher_amber_and_keep_visual_when_clear_on_focus_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = _write_toml(
                Path(tmp) / "config.toml",
                '[status]\nattention_style = "amber"\nwaiting_bg = "#3B2806"\nattention_clear_on_focus = false\n',
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "11",
                    {
                        "pane_id": "11",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "approve",
                        "flash_token": "tok-amb",
                        "flash_mode": "waiting",
                    },
                )
                color_calls: list[tuple[str, str, bool]] = []
                focus_seq = ["unfocused", "focused"]
                idx = [0]

                def fake_focus(_s: str, _p: str) -> str:
                    res = focus_seq[min(idx[0], len(focus_seq) - 1)]
                    idx[0] += 1
                    return res

                def fake_sleep(_sec: float) -> None:
                    if idx[0] >= len(focus_seq):
                        st = load_pane_state("panemog", "11")
                        st.pop("flash_token", None)
                        save_pane_state("panemog", "11", st)

                with (
                    mock.patch("panemog.flasher.pane_focus_state", side_effect=fake_focus),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch(
                        "panemog.attention.set_pane_color",
                        side_effect=lambda _s, _p, bg="", fg="", reset=False: color_calls.append(
                            (bg, fg, reset)
                        )
                        or True,
                    ),
                ):
                    run_flasher(
                        "panemog",
                        "11",
                        "tok-amb",
                        mode="waiting",
                        config_override=str(cfg_path),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: 0.0,
                    )

                # Stays amber across focus when attention_clear_on_focus=false, resets when token clears
                self.assertEqual(
                    color_calls,
                    [("#3B2806", "", False), ("", "", True)],
                )

    def test_run_flasher_timeout_resets_attention_color(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = _write_toml(
                Path(tmp) / "config.toml",
                "[status]\nflash_max_seconds = 1.0\n",
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "8",
                    {
                        "pane_id": "8",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "approve",
                        "flash_token": "tok-to",
                        "flash_mode": "waiting",
                    },
                )
                t = [0.0]
                color_calls: list[tuple[str, str, bool]] = []
                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch(
                        "panemog.attention.set_pane_color",
                        side_effect=lambda _s, _p, bg="", fg="", reset=False: color_calls.append(
                            (bg, fg, reset)
                        )
                        or True,
                    ),
                ):
                    run_flasher(
                        "panemog",
                        "8",
                        "tok-to",
                        mode="waiting",
                        config_override=str(cfg_path),
                        sleep_fn=lambda _s: t.__setitem__(0, t[0] + 1.0),
                        monotonic_fn=lambda: t[0],
                    )
                self.assertEqual(
                    color_calls,
                    [("#F5F1E6", "#16181D", False), ("", "", True)],
                )
                self.assertNotIn("flash_token", load_pane_state("panemog", "8"))

    def test_hooks_reset_pane_color_when_transitioning_out_of_waiting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "10",
                "ZELLIJ_SESSION_NAME": "panemog",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.zellij.rename_pane", return_value=True),
                mock.patch("panemog.zellij.set_pane_color", return_value=True) as mock_color,
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks._ensure_watcher"),
                redirect_stdout(io.StringIO()),
            ):
                # Claude: PermissionRequest -> waiting, then PreToolUse -> working resets color
                with mock.patch(
                    "sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "cwd": "/tmp/app"}))
                ):
                    handle_hook("claude", "PermissionRequest", config_override=cfg_path)
                mock_color.assert_not_called()

                with mock.patch(
                    "sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "cwd": "/tmp/app"}))
                ):
                    handle_hook("claude", "PreToolUse", config_override=cfg_path)
                mock_color.assert_called_once_with("panemog", "10", reset=True)

                # Claude: Notification(permission_prompt) -> waiting, then UserPromptSubmit -> working resets
                mock_color.reset_mock()
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "s1",
                                "cwd": "/tmp/app",
                                "notification_type": "permission_prompt",
                            }
                        )
                    ),
                ):
                    handle_hook("claude", "Notification", config_override=cfg_path)
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {"session_id": "s1", "cwd": "/tmp/app", "prompt": "continue"}
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit", config_override=cfg_path)
                mock_color.assert_called_once_with("panemog", "10", reset=True)

                # Claude: waiting -> Stop while focused resets color
                mock_color.reset_mock()
                with mock.patch(
                    "sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "cwd": "/tmp/app"}))
                ):
                    handle_hook("claude", "PermissionRequest", config_override=cfg_path)
                with (
                    mock.patch("panemog.hooks.pane_focus_state", return_value="focused"),
                    mock.patch(
                        "sys.stdin", io.StringIO(json.dumps({"session_id": "s1", "cwd": "/tmp/app"}))
                    ),
                ):
                    handle_hook("claude", "Stop", config_override=cfg_path)
                mock_color.assert_called_once_with("panemog", "10", reset=True)

                # Agy: ask_question -> PostToolUse resets color; PreInvocation -> working resets color
                mock_color.reset_mock()
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreToolUse",
                                "conversationId": "c-1",
                                "toolCall": {"name": "ask_question"},
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy", config_override=cfg_path)
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PostToolUse",
                                "conversationId": "c-1",
                                "toolCall": {"name": "ask_question"},
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy", config_override=cfg_path)
                mock_color.assert_called_once_with("panemog", "10", reset=True)

                mock_color.reset_mock()
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreToolUse",
                                "conversationId": "c-1",
                                "toolCall": {"name": "ask_question"},
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy", config_override=cfg_path)
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreInvocation",
                                "conversationId": "c-1",
                                "invocationNum": 1,
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy", config_override=cfg_path)
                mock_color.assert_called_once_with("panemog", "10", reset=True)

    def test_run_flasher_done_preserves_light_while_hover_focused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "7",
                    {
                        "pane_id": "7",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "idle",
                        "title": "done work",
                        "flash_token": "tok-hover",
                        "flash_mode": "done",
                    },
                )
                color_calls: list[dict] = []
                # unfocused (apply light) -> hover focused (stay light!) ->
                # unfocused (clears focus_source) -> keyboard focused (clears & exits!)
                seq = ["unfocused", "focused", "unfocused", "focused"]
                idx = [0]

                def fake_focus(_s: str, _p: str) -> str:
                    cur = seq[min(idx[0], len(seq) - 1)]
                    if idx[0] == 1:
                        st = load_pane_state("panemog", "7")
                        st["focus_source"] = "hover"
                        save_pane_state("panemog", "7", st)
                    idx[0] += 1
                    return cur

                def fake_set_color(
                    session: str | None,
                    pane_id: str,
                    bg: str = "",
                    fg: str = "",
                    reset: bool = False,
                ) -> bool:
                    color_calls.append({"bg": bg, "fg": fg, "reset": reset})
                    return True

                with (
                    mock.patch("panemog.flasher.pane_focus_state", side_effect=fake_focus),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.attention.set_pane_color", side_effect=fake_set_color),
                ):
                    run_flasher(
                        "panemog",
                        "7",
                        "tok-hover",
                        mode="done",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=lambda _s: None,
                    )

                self.assertEqual(
                    color_calls,
                    [
                        {"bg": "#EBF2F7", "fg": "#16181D", "reset": False},
                        {"bg": "", "fg": "", "reset": True},
                    ],
                )
                st_after = load_pane_state("panemog", "7")
                self.assertNotIn("flash_token", st_after)
                self.assertNotIn("focus_source", st_after)

    def test_duplicate_stop_and_late_worker_preserve_active_done_flash(self) -> None:
        from panemog.summarizer import run_worker

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "PANEMOG_STATE_DIR": tmp,
                        "ZELLIJ_PANE_ID": "12",
                        "ZELLIJ_SESSION_NAME": "panemog",
                    },
                    clear=False,
                ),
                mock.patch("panemog.hooks._ensure_watcher"),
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks.pane_focus_state", return_value="unfocused"),
            ):
                save_pane_state(
                    "panemog",
                    "12",
                    {
                        "pane_id": "12",
                        "session": "panemog",
                        "agent": "agy",
                        "session_id": "c-dup",
                        "title": "fix bug",
                        "title_source": "llm",
                        "status": "idle",
                        "flash_token": "tok-keep",
                        "flash_mode": "done",
                        "job": {
                            "prompt": "fix bug",
                            "history": [],
                            "title": "",
                            "cwd": "/tmp/app",
                            "session_id": "c-dup",
                        },
                    },
                )
                with (
                    mock.patch("panemog.hooks.apply_pane_appearance") as mock_hook_app,
                    mock.patch(
                        "sys.stdin",
                        io.StringIO(
                            json.dumps(
                                {
                                    "hookEventName": "Stop",
                                    "conversationId": "c-dup",
                                    "cwd": "/tmp/app",
                                }
                            )
                        ),
                    ),
                ):
                    handle_hook("agy", config_override=cfg_path)

                mock_hook_app.assert_not_called()
                st1 = load_pane_state("panemog", "12")
                self.assertEqual(st1.get("flash_token"), "tok-keep")
                self.assertEqual(st1.get("flash_mode"), "done")

                # Late summarizer worker must not overwrite pane color while flash_token is active
                with (
                    mock.patch(
                        "panemog.summarizer.summarize_with_providers",
                        return_value=("better title", "llm"),
                    ),
                    mock.patch("panemog.summarizer.apply_pane_appearance") as mock_sum_app,
                ):
                    run_worker("panemog", "12", config_override=cfg_path)

                mock_sum_app.assert_not_called()
                st2 = load_pane_state("panemog", "12")
                self.assertEqual(st2.get("title"), "better title")
                self.assertEqual(st2.get("flash_token"), "tok-keep")

    def test_run_flasher_done_applies_white_even_if_hovered_from_tick_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "8",
                    {
                        "pane_id": "8",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "title": "done hovered",
                        "flash_token": "tok-h0",
                        "flash_mode": "done",
                        "focus_source": "hover",
                    },
                )
                color_calls: list[dict] = []
                ticks = [0]

                def fake_sleep(_s: float) -> None:
                    ticks[0] += 1
                    if ticks[0] >= 2:
                        # Simulate real click clearing focus_source -> exits next tick
                        st = load_pane_state("panemog", "8")
                        st.pop("focus_source", None)
                        save_pane_state("panemog", "8", st)

                def fake_set_color(
                    session: str | None,
                    pane_id: str,
                    bg: str = "",
                    fg: str = "",
                    reset: bool = False,
                ) -> bool:
                    color_calls.append({"bg": bg, "fg": fg, "reset": reset})
                    return True

                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="focused"),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.attention.set_pane_color", side_effect=fake_set_color),
                ):
                    run_flasher(
                        "panemog",
                        "8",
                        "tok-h0",
                        mode="done",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=fake_sleep,
                    )

                self.assertEqual(
                    color_calls,
                    [
                        {"bg": "#EBF2F7", "fg": "#16181D", "reset": False},
                        {"bg": "", "fg": "", "reset": True},
                    ],
                )


if __name__ == "__main__":
    unittest.main()
