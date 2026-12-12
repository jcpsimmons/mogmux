import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.config import format_flash_title, load_config
from panemog.flasher import run_flasher
from panemog.hooks import handle_hook
from panemog.state import load_pane_state, save_pane_state


class FlasherAndColorTests(unittest.TestCase):
    def test_pane_tint_defaults_false(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.assertFalse(cfg["grid"]["pane_tint"])
        self.assertTrue(cfg["status"]["flash_on_waiting"])
        self.assertTrue(cfg["status"]["flash_on_done"])

    def test_format_flash_title_styles(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.assertEqual(
            format_flash_title(cfg, "claude", "waiting", "approve bash"),
            "🔴 WAIT ! approve bash",
        )
        self.assertEqual(
            format_flash_title(cfg, "agy", "done", "stripe webhook"),
            "🟡 READY · stripe webhook",
        )
        cfg["grid"]["badge_style"] = "ascii"
        self.assertEqual(
            format_flash_title(cfg, "claude", "waiting", "approve bash"),
            "[!!] WAIT ! approve bash",
        )
        self.assertEqual(
            format_flash_title(cfg, "agy", "done", "stripe webhook"),
            "[**] READY stripe webhook",
        )

    def test_run_flasher_alternates_and_stops_on_focus_for_done_mode(self) -> None:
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
                        "flash_token": "tok-1",
                        "flash_mode": "done",
                    },
                )
                renames: list[str] = []
                focus_seq = iter(["unfocused", "unfocused", "focused"])
                t = [0.0]

                def fake_sleep(sec: float) -> None:
                    t[0] += sec

                with (
                    mock.patch("panemog.flasher.pane_focus_state", side_effect=focus_seq),
                    mock.patch(
                        "panemog.flasher.rename_pane",
                        side_effect=lambda _s, _p, title: renames.append(title) or True,
                    ),
                    mock.patch("panemog.attention.set_pane_color", return_value=True),
                ):
                    run_flasher(
                        "panemog",
                        "3",
                        "tok-1",
                        mode="done",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: t[0],
                    )

                self.assertEqual(
                    renames,
                    [
                        "🟡 READY · cua thing",
                        "🔵 ✓ cua thing",
                        "🔵 ✓ cua thing",
                    ],
                )
                st = load_pane_state("panemog", "3")
                self.assertNotIn("flash_token", st)

    def test_run_flasher_stops_when_token_changes(self) -> None:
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
                        "flash_token": "tok-a",
                        "flash_mode": "waiting",
                    },
                )
                renames: list[str] = []

                def fake_sleep(_sec: float) -> None:
                    st = load_pane_state("panemog", "4")
                    st.pop("flash_token", None)
                    save_pane_state("panemog", "4", st)

                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="focused"),
                    mock.patch(
                        "panemog.flasher.rename_pane",
                        side_effect=lambda _s, _p, title: renames.append(title) or True,
                    ),
                    mock.patch("panemog.attention.set_pane_color", return_value=True),
                ):
                    run_flasher(
                        "panemog",
                        "4",
                        "tok-a",
                        mode="waiting",
                        config_override=str(Path(tmp) / "missing.toml"),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: 0.0,
                    )

                self.assertEqual(renames, ["🔴 WAIT ! approve bash"])

    def test_agy_ask_question_flashes_and_clears_on_post_tool_use(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "9",
                "ZELLIJ_SESSION_NAME": "panemog",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance"),
                mock.patch("panemog.hooks._spawn_flasher") as mock_flash,
                mock.patch("panemog.hooks._ensure_watcher"),
                redirect_stdout(io.StringIO()),
            ):
                pre = {
                    "hookEventName": "PreToolUse",
                    "conversationId": "c-1",
                    "toolCall": {"name": "ask_question"},
                    "cwd": "/tmp/app",
                }
                with mock.patch("sys.stdin", io.StringIO(json.dumps(pre))):
                    handle_hook("agy")
                st = load_pane_state("panemog", "9")
                self.assertEqual(st["status"], "waiting")
                self.assertEqual(st["flash_mode"], "waiting")
                mock_flash.assert_called_once()

                post = {
                    "hookEventName": "PostToolUse",
                    "conversationId": "c-1",
                    "toolCall": {"name": "ask_question"},
                    "cwd": "/tmp/app",
                }
                with mock.patch("sys.stdin", io.StringIO(json.dumps(post))):
                    handle_hook("agy")
                st2 = load_pane_state("panemog", "9")
                self.assertEqual(st2["status"], "working")
                self.assertNotIn("flash_token", st2)

    def test_agy_stop_does_not_flash_when_pane_focused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "9",
                "ZELLIJ_SESSION_NAME": "panemog",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                save_pane_state(
                    "panemog",
                    "9",
                    {
                        "pane_id": "9",
                        "session": "panemog",
                        "agent": "agy",
                        "session_id": "c-1",
                        "status": "working",
                        "title": "fix tests",
                        "title_source": "llm",
                    },
                )
                with (
                    mock.patch("panemog.hooks.apply_pane_appearance"),
                    mock.patch("panemog.hooks._spawn_flasher") as mock_flash,
                    mock.patch("panemog.hooks._ensure_watcher"),
                    mock.patch("panemog.hooks.pane_focus_state", return_value="focused"),
                    redirect_stdout(io.StringIO()),
                    mock.patch(
                        "sys.stdin",
                        io.StringIO(json.dumps({"hookEventName": "Stop", "conversationId": "c-1"})),
                    ),
                ):
                    handle_hook("agy")
                mock_flash.assert_not_called()

    def test_cmd_refresh_resets_tint_for_open_panes(self) -> None:
        buf = io.StringIO()
        panes = [
            {"id": 0, "is_plugin": False, "is_suppressed": False},
            {"id": 1, "is_plugin": False, "is_suppressed": False},
            {"id": 0, "is_plugin": True, "is_suppressed": True},
        ]
        states = [
            {"pane_id": "0", "agent": "agy", "status": "working", "title": "mog balance"}
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.cli.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                mock.patch("panemog.cli.list_panes", return_value=panes),
                mock.patch("panemog.cli.list_pane_states", return_value=states),
                mock.patch("panemog.cli.sync_agy_clears") as mock_sync,
                mock.patch("panemog.cli.ensure_agy_watcher") as mock_watch,
                mock.patch("panemog.cli.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.cli.set_pane_color") as mock_color,
                redirect_stdout(buf),
            ):
                rc = main(["refresh", "-s", "panemog", "--config", "/nonexistent/panemog.toml"])

        self.assertEqual(rc, 0)
        self.assertIn("Refreshed 2 panes (native terminal colors)", buf.getvalue())
        mock_sync.assert_called_once()
        mock_watch.assert_called_once()
        mock_apply.assert_called_once()
        self.assertTrue(mock_apply.call_args.kwargs["reset_if_untinted"])
        mock_color.assert_called_once_with("panemog", "terminal_1", reset=True)

    def test_cmd_completion_zsh(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["completion", "zsh"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("#compdef mog panemog", out)
        self.assertIn("balance:", out)
        self.assertIn("refresh:", out)
        self.assertIn("_mog_sessions", out)


if __name__ == "__main__":
    unittest.main()
