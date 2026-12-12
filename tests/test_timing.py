import io
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, format_pane_title, load_config
from panemog.flasher import run_flasher
from panemog.hooks import handle_hook
from panemog.state import load_pane_state, save_pane_state
from panemog.timing import (
    format_elapsed,
    is_stalled,
    send_macos_notification,
    status_age_seconds,
    transition_status,
)
from panemog.watcher import apply_fresh_state


class TimingUnitTests(unittest.TestCase):
    def test_format_elapsed_ranges(self) -> None:
        self.assertEqual(format_elapsed(-10), "0s")
        self.assertEqual(format_elapsed(0), "0s")
        self.assertEqual(format_elapsed(0.9), "0s")
        self.assertEqual(format_elapsed(45), "45s")
        self.assertEqual(format_elapsed(59.8), "59s")
        self.assertEqual(format_elapsed(60), "1m")
        self.assertEqual(format_elapsed(180), "3m")
        self.assertEqual(format_elapsed(3599), "59m")
        self.assertEqual(format_elapsed(3600), "1h")
        self.assertEqual(format_elapsed(4320), "1h 12m")
        self.assertEqual(format_elapsed(86399), "23h 59m")
        self.assertEqual(format_elapsed(86400), "1d")
        self.assertEqual(format_elapsed(187200), "2d 4h")
        self.assertEqual(format_elapsed(float("nan")), "0s")
        self.assertEqual(format_elapsed(float("inf")), "0s")

    def test_status_age_seconds_fallback_and_clamping(self) -> None:
        self.assertIsNone(status_age_seconds({}, now=100.0))
        self.assertEqual(
            status_age_seconds({"status_since": 80.0, "updated": 95.0}, now=100.0),
            20.0,
        )
        self.assertEqual(
            status_age_seconds({"updated": 60.0}, now=100.0),
            40.0,
        )
        self.assertEqual(
            status_age_seconds({"status_since": 0.0}, now=50.0),
            50.0,
        )
        self.assertEqual(
            status_age_seconds({"status_since": 200.0}, now=100.0),
            0.0,
        )
        self.assertIsNone(status_age_seconds({"status_since": "bad"}, now=100.0))

    def test_transition_status_preserves_and_resets_status_since(self) -> None:
        state: dict[str, object] = {}
        transition_status(state, "working", now=100.0)
        self.assertEqual(state["status"], "working")
        self.assertEqual(state["status_since"], 100.0)

        # Repeated same-status hook preserves original start timestamp.
        transition_status(state, "working", now=250.0)
        self.assertEqual(state["status"], "working")
        self.assertEqual(state["status_since"], 100.0)

        # Status change resets status_since.
        transition_status(state, "waiting", now=300.0)
        self.assertEqual(state["status"], "waiting")
        self.assertEqual(state["status_since"], 300.0)

        transition_status(state, "waiting", now=340.0)
        self.assertEqual(state["status_since"], 300.0)

        transition_status(state, "idle", now=400.0)
        self.assertEqual(state["status"], "idle")
        self.assertEqual(state["status_since"], 400.0)

        # Legacy state without status_since gets initialized even if status matches.
        legacy: dict[str, object] = {"status": "idle"}
        transition_status(legacy, "idle", now=500.0)
        self.assertEqual(legacy["status_since"], 500.0)

    def test_is_stalled_logic(self) -> None:
        cfg = load_config(Path("/nonexistent/missing.toml"))
        self.assertEqual(cfg["status"]["stall_seconds"], 300)
        self.assertEqual(cfg["status"]["stall_glyph"], "⏳")
        self.assertEqual(cfg["status"]["notify_on_waiting_seconds"], 0)

        parsed_toml = tomllib.loads(DEFAULT_CONFIG_TOML)
        self.assertEqual(
            parsed_toml["status"]["stall_seconds"],
            DEFAULT_CONFIG["status"]["stall_seconds"],
        )
        self.assertEqual(
            parsed_toml["status"]["stall_glyph"],
            DEFAULT_CONFIG["status"]["stall_glyph"],
        )
        self.assertEqual(
            parsed_toml["status"]["notify_on_waiting_seconds"],
            DEFAULT_CONFIG["status"]["notify_on_waiting_seconds"],
        )

        # Below threshold
        self.assertFalse(
            is_stalled(cfg, {"status": "working", "status_since": 100.0}, now=399.9)
        )
        # At threshold
        self.assertTrue(
            is_stalled(cfg, {"status": "working", "status_since": 100.0}, now=400.0)
        )
        self.assertTrue(
            is_stalled(cfg, {"status": "waiting", "status_since": 100.0}, now=450.0)
        )
        # Non-stallable statuses never stall
        self.assertFalse(
            is_stalled(cfg, {"status": "idle", "status_since": 100.0}, now=1000.0)
        )
        self.assertFalse(
            is_stalled(cfg, {"status": "fresh", "status_since": 100.0}, now=1000.0)
        )
        # Missing timestamp never stalls
        self.assertFalse(is_stalled(cfg, {"status": "working"}, now=1000.0))
        # Disabled when stall_seconds == 0
        disabled_cfg = load_config(Path("/nonexistent/missing.toml"))
        disabled_cfg["status"]["stall_seconds"] = 0
        self.assertFalse(
            is_stalled(
                disabled_cfg, {"status": "working", "status_since": 100.0}, now=1000.0
            )
        )

    def test_format_pane_title_stalled(self) -> None:
        cfg = load_config(Path("/nonexistent/missing.toml"))
        self.assertEqual(
            format_pane_title(cfg, "agy", "working", "stripe webhook", stalled=True),
            "🔵 ⏳ stripe webhook",
        )
        self.assertEqual(
            format_pane_title(cfg, "claude", "waiting", "approve bash", stalled=True),
            "🟠 ⏳ approve bash",
        )
        # idle and fresh are not affected by stalled=True
        self.assertEqual(
            format_pane_title(cfg, "agy", "idle", "stripe webhook", stalled=True),
            "🔵 ✓ stripe webhook",
        )
        self.assertEqual(
            format_pane_title(cfg, "agy", "fresh", "new session", stalled=True),
            "○ new session",
        )

        cfg["grid"]["badge_style"] = "ascii"
        self.assertEqual(
            format_pane_title(cfg, "claude", "waiting", "approve bash", stalled=True),
            "[CC] ⏳ approve bash",
        )
        cfg["grid"]["badge_style"] = "none"
        self.assertEqual(
            format_pane_title(cfg, "agy", "working", "stripe webhook", stalled=True),
            "⏳ stripe webhook",
        )

    def test_send_macos_notification(self) -> None:
        with (
            mock.patch("panemog.timing.sys.platform", "linux"),
            mock.patch("panemog.timing.subprocess.run") as mock_run,
        ):
            self.assertFalse(send_macos_notification("panemog: waiting", "claude: task"))
            mock_run.assert_not_called()

        with (
            mock.patch("panemog.timing.sys.platform", "darwin"),
            mock.patch("panemog.timing.subprocess.run") as mock_run,
        ):
            mock_run.return_value = mock.Mock(returncode=0)
            ok = send_macos_notification('mog "alert"', 'claude: fix \\ "bug"\nnow')
            self.assertTrue(ok)
            cmd = mock_run.call_args.args[0]
            self.assertEqual(cmd[0], "osascript")
            self.assertEqual(cmd[1], "-e")
            self.assertIn('with title "mog \\"alert\\""', cmd[2])
            self.assertIn('display notification "claude: fix \\\\ \\"bug\\" now"', cmd[2])

            mock_run.side_effect = OSError("failed")
            self.assertFalse(send_macos_notification("t", "m"))


class TimingIntegrationTests(unittest.TestCase):
    def test_hooks_preserve_status_since_across_same_status_and_reset_on_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "10",
                "ZELLIJ_SESSION_NAME": "panemog",
            }
            fake_now = [1000.0]

            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance"),
                mock.patch("panemog.watcher.apply_pane_appearance"),
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks._ensure_watcher"),
                mock.patch("panemog.hooks.pane_focus_state", return_value="focused"),
                mock.patch("panemog.hooks.time.time", side_effect=lambda: fake_now[0]),
                mock.patch("panemog.watcher.time.time", side_effect=lambda: fake_now[0]),
                redirect_stdout(io.StringIO()),
            ):
                # 1. Start working at t=1000
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "s1",
                                "cwd": "/tmp/app",
                                "prompt": "build feature x",
                            }
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")
                st = load_pane_state("panemog", "10")
                self.assertEqual(st["status"], "working")
                self.assertEqual(st["status_since"], 1000.0)

                # 2. Repeated UserPromptSubmit at t=1120 keeps working -> preserves 1000.0
                fake_now[0] = 1120.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "s1",
                                "cwd": "/tmp/app",
                                "prompt": "also check edge cases",
                            }
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")
                st = load_pane_state("panemog", "10")
                self.assertEqual(st["status"], "working")
                self.assertEqual(st["status_since"], 1000.0)
                self.assertEqual(st["updated"], 1120.0)

                # 3. PermissionRequest at t=1200 -> waiting, status_since=1200.0
                fake_now[0] = 1200.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "PermissionRequest")
                st = load_pane_state("panemog", "10")
                self.assertEqual(st["status"], "waiting")
                self.assertEqual(st["status_since"], 1200.0)

                # 4. Follow-up Notification(permission_prompt) at t=1205 keeps status_since=1200.0
                fake_now[0] = 1205.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {"session_id": "s1", "notification_type": "permission_prompt"}
                        )
                    ),
                ):
                    handle_hook("claude", "Notification")
                st = load_pane_state("panemog", "10")
                self.assertEqual(st["status"], "waiting")
                self.assertEqual(st["status_since"], 1200.0)

                # 5. PreToolUse at t=1250 transitions waiting -> working, status_since=1250.0
                fake_now[0] = 1250.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "PreToolUse")
                st = load_pane_state("panemog", "10")
                self.assertEqual(st["status"], "working")
                self.assertEqual(st["status_since"], 1250.0)

                # 6. Stop at t=1300 -> idle, status_since=1300.0
                fake_now[0] = 1300.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "Stop")
                st = load_pane_state("panemog", "10")
                self.assertEqual(st["status"], "idle")
                self.assertEqual(st["status_since"], 1300.0)

                # 7. apply_fresh_state at t=1400 -> fresh, status_since=1400.0
                fake_now[0] = 1400.0
                cfg = load_config(Path("/nonexistent/missing.toml"))
                fresh_st = apply_fresh_state(cfg, "panemog", "10", "claude", session_id="s1")
                self.assertEqual(fresh_st["status"], "fresh")
                self.assertEqual(fresh_st["status_since"], 1400.0)

    def test_agy_hooks_preserve_status_since_on_repeated_working(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "11",
                "ZELLIJ_SESSION_NAME": "panemog",
            }
            fake_now = [2000.0]
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance"),
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks._ensure_watcher"),
                mock.patch("panemog.hooks.time.time", side_effect=lambda: fake_now[0]),
                redirect_stdout(io.StringIO()),
            ):
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreInvocation",
                                "conversationId": "conv-a",
                                "invocationNum": 0,
                                "lastUserInput": "implement timing",
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy")
                st = load_pane_state("panemog", "11")
                self.assertEqual(st["status_since"], 2000.0)

                fake_now[0] = 2090.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreInvocation",
                                "conversationId": "conv-a",
                                "invocationNum": 0,
                                "lastUserInput": "keep going",
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy")
                st2 = load_pane_state("panemog", "11")
                self.assertEqual(st2["status_since"], 2000.0)
                self.assertEqual(st2["updated"], 2090.0)

    def test_flasher_waiting_notification_fires_once_and_renders_stalled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                "[status]\n"
                "flash_interval = 10.0\n"
                "flash_max_seconds = 60.0\n"
                "notify_on_waiting_seconds = 30.0\n"
                "stall_seconds = 50.0\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # Start wall-clock timestamp at 1000.0
                wall_now = [1000.0]
                mono_now = [0.0]
                save_pane_state(
                    "panemog",
                    "5",
                    {
                        "pane_id": "5",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "status_since": 1000.0,
                        "title": "approve bash",
                        "flash_token": "tok-notify",
                        "flash_mode": "waiting",
                    },
                )
                renames: list[str] = []

                def fake_sleep(sec: float) -> None:
                    mono_now[0] += sec
                    wall_now[0] += sec

                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.apply_attention_visual", return_value=True),
                    mock.patch(
                        "panemog.flasher.rename_pane",
                        side_effect=lambda _s, _p, title: renames.append(title) or True,
                    ),
                    mock.patch(
                        "panemog.flasher.send_macos_notification", return_value=True
                    ) as mock_notify,
                    mock.patch("panemog.timing.time.time", side_effect=lambda: wall_now[0]),
                ):
                    run_flasher(
                        "panemog",
                        "5",
                        "tok-notify",
                        mode="waiting",
                        config_override=str(cfg_path),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: mono_now[0],
                    )

                mock_notify.assert_called_once_with(
                    "panemog: waiting", "claude: approve bash"
                )
                # Ticks: 0(flash), 10(rest), 20(flash), 30(rest+notify), 40(flash), 50(rest stalled), 60(timeout stalled)
                self.assertEqual(
                    renames,
                    [
                        "🔴 WAIT ! approve bash",
                        "🟠 ! approve bash",
                        "🔴 WAIT ! approve bash",
                        "🟠 ! approve bash",
                        "🔴 WAIT ! approve bash",
                        "🟠 ⏳ approve bash",
                        "🟠 ⏳ approve bash",
                    ],
                )

    def test_flasher_does_not_notify_when_disabled_or_done_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                "[status]\n"
                "flash_interval = 10.0\n"
                "flash_max_seconds = 40.0\n"
                "notify_on_waiting_seconds = 0\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "6",
                    {
                        "pane_id": "6",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "waiting",
                        "status_since": 1000.0,
                        "title": "ask input",
                        "flash_token": "tok-0",
                        "flash_mode": "waiting",
                    },
                )
                t = [0.0]
                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.apply_attention_visual", return_value=True),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.flasher.send_macos_notification") as mock_notify,
                ):
                    run_flasher(
                        "panemog",
                        "6",
                        "tok-0",
                        mode="waiting",
                        config_override=str(cfg_path),
                        sleep_fn=lambda sec: t.__setitem__(0, t[0] + sec),
                        monotonic_fn=lambda: t[0],
                    )
                mock_notify.assert_not_called()

                # Even with notify_on_waiting_seconds > 0, done mode does not notify
                cfg_path.write_text(
                    "[status]\n"
                    "flash_interval = 10.0\n"
                    "flash_max_seconds = 40.0\n"
                    "notify_on_waiting_seconds = 5\n",
                    encoding="utf-8",
                )
                save_pane_state(
                    "panemog",
                    "6",
                    {
                        "pane_id": "6",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "status_since": 1000.0,
                        "title": "finished task",
                        "flash_token": "tok-done",
                        "flash_mode": "done",
                    },
                )
                t[0] = 0.0
                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.apply_attention_visual", return_value=True),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.flasher.send_macos_notification") as mock_notify,
                ):
                    run_flasher(
                        "panemog",
                        "6",
                        "tok-done",
                        mode="done",
                        config_override=str(cfg_path),
                        sleep_fn=lambda sec: t.__setitem__(0, t[0] + sec),
                        monotonic_fn=lambda: t[0],
                    )
                mock_notify.assert_not_called()

    def test_cmd_status_shows_age_column_stalled_indicator_and_json_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now = 2_000_000.0
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "working",
                        "status_since": now - 45,
                        "title": "stripe webhook",
                        "cwd": "/tmp/app",
                    },
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "status_since": now - 360,
                        "title": "approve bash",
                        "cwd": "/tmp/api",
                    },
                )
                panes = [
                    {"id": 1, "is_plugin": False, "title": "raw1"},
                    {"id": 2, "is_plugin": False, "title": "raw2"},
                    {"id": 3, "is_plugin": False, "title": "zsh"},
                ]

                text_buf = io.StringIO()
                with (
                    mock.patch("panemog.cli.list_panes", return_value=panes),
                    mock.patch("panemog.cli.time.time", return_value=now),
                    redirect_stdout(text_buf),
                ):
                    rc = main(["status", "-s", "panemog", "--config", "/nonexistent.toml"])
                self.assertEqual(rc, 0)
                text_out = text_buf.getvalue()
                self.assertIn("AGE", text_out)
                self.assertIn("45s", text_out)
                self.assertIn("6m ⏳", text_out)
                self.assertIn("-", text_out)

                json_buf = io.StringIO()
                with (
                    mock.patch("panemog.cli.list_panes", return_value=panes),
                    mock.patch("panemog.cli.time.time", return_value=now),
                    redirect_stdout(json_buf),
                ):
                    rc2 = main(
                        ["status", "-s", "panemog", "--json", "--config", "/nonexistent.toml"]
                    )
                self.assertEqual(rc2, 0)
                payload = json.loads(json_buf.getvalue())
                by_id = {p["pane_id"]: p for p in payload["panes"]}
                self.assertEqual(by_id["1"]["age"], "45s")
                self.assertEqual(by_id["1"]["age_seconds"], 45.0)
                self.assertFalse(by_id["1"]["stalled"])

                self.assertEqual(by_id["2"]["age"], "6m")
                self.assertEqual(by_id["2"]["age_seconds"], 360.0)
                self.assertTrue(by_id["2"]["stalled"])

                self.assertEqual(by_id["3"]["age"], "-")
                self.assertIsNone(by_id["3"]["age_seconds"])
                self.assertFalse(by_id["3"]["stalled"])

    def test_cmd_refresh_passes_stalled_flag(self) -> None:
        now = 2_000_000.0
        panes = [{"id": 0, "is_plugin": False, "is_suppressed": False}]
        states = [
            {
                "pane_id": "0",
                "agent": "agy",
                "status": "working",
                "status_since": now - 600,
                "title": "long task",
            }
        ]
        with (
            mock.patch("panemog.cli.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
            mock.patch("panemog.cli.list_panes", return_value=panes),
            mock.patch("panemog.cli.list_pane_states", return_value=states),
            mock.patch("panemog.cli.sync_agy_clears"),
            mock.patch("panemog.cli.ensure_agy_watcher"),
            mock.patch("panemog.cli.apply_pane_appearance") as mock_apply,
            mock.patch("panemog.timing.time.time", return_value=now),
            redirect_stdout(io.StringIO()),
        ):
            rc = main(["refresh", "-s", "panemog", "--config", "/nonexistent.toml"])
        self.assertEqual(rc, 0)
        self.assertTrue(mock_apply.call_args.kwargs["stalled"])


if __name__ == "__main__":
    unittest.main()
