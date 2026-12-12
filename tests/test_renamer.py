import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.config import load_config
from panemog.hooks import _should_spawn_worker, handle_hook
from panemog.renamer import lock_pane_title, unlock_pane_title
from panemog.state import load_pane_state, save_pane_state
from panemog.summarizer import run_worker
from panemog.watcher import apply_agy_clear_entry


class RenamerTests(unittest.TestCase):
    def test_lock_initializes_missing_state_and_unlock_resets_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.renamer.apply_pane_appearance") as mock_apply,
            ):
                with self.assertRaises(ValueError):
                    lock_pane_title(cfg, "panemog", "5", "   ")

                st = lock_pane_title(cfg, "panemog", "5", "  deploy hotfix  ")
                self.assertEqual(st["pane_id"], "5")
                self.assertEqual(st["session"], "panemog")
                self.assertEqual(st["agent"], "agy")
                self.assertEqual(st["status"], "idle")
                self.assertEqual(st["title"], "deploy hotfix")
                self.assertEqual(st["title_source"], "manual")
                self.assertTrue(st["title_locked"])
                mock_apply.assert_called_once_with(
                    cfg, "panemog", "5", "agy", "idle", "deploy hotfix"
                )

                loaded = load_pane_state("panemog", "5")
                self.assertTrue(loaded["title_locked"])
                self.assertEqual(loaded["title"], "deploy hotfix")

                unlocked = unlock_pane_title(cfg, "panemog", "5")
                self.assertFalse(unlocked["title_locked"])
                self.assertEqual(unlocked["title_source"], "default")
                self.assertEqual(unlocked["title"], "deploy hotfix")

                reloaded = load_pane_state("panemog", "5")
                self.assertFalse(reloaded["title_locked"])
                self.assertEqual(reloaded["title_source"], "default")

                # Missing pane returns empty dict without creating state.
                self.assertEqual(unlock_pane_title(cfg, "panemog", "999"), {})
                self.assertEqual(load_pane_state("panemog", "999"), {})

    def test_lock_preserves_existing_state_and_unlock_keeps_non_manual_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "8",
                    {
                        "pane_id": "8",
                        "session": "panemog",
                        "agent": "claude",
                        "session_id": "sid-8",
                        "title": "old llm title",
                        "title_source": "llm",
                        "status": "working",
                        "cwd": "/tmp/repo",
                        "history": ["first prompt"],
                    },
                )
                with mock.patch("panemog.renamer.apply_pane_appearance") as mock_apply:
                    st = lock_pane_title(cfg, "panemog", "8", "auth refactor")
                self.assertEqual(st["agent"], "claude")
                self.assertEqual(st["status"], "working")
                self.assertEqual(st["session_id"], "sid-8")
                self.assertEqual(st["cwd"], "/tmp/repo")
                self.assertEqual(st["history"], ["first prompt"])
                self.assertEqual(st["title"], "auth refactor")
                self.assertEqual(st["title_source"], "manual")
                self.assertTrue(st["title_locked"])
                mock_apply.assert_called_once_with(
                    cfg, "panemog", "8", "claude", "working", "auth refactor"
                )

                # Unlocking a state whose source was 'llm' preserves 'llm'.
                save_pane_state(
                    "panemog",
                    "9",
                    {
                        "pane_id": "9",
                        "session": "panemog",
                        "agent": "claude",
                        "title": "llm title",
                        "title_source": "llm",
                        "title_locked": True,
                        "status": "idle",
                    },
                )
                st9 = unlock_pane_title(cfg, "panemog", "9")
                self.assertFalse(st9["title_locked"])
                self.assertEqual(st9["title_source"], "llm")

    def test_cli_rename_pin_unpin_and_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(
                '[grid]\nsession = "cfg-grid"\nbadge_style = "ascii"\n',
                encoding="utf-8",
            )
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "3",
                "ZELLIJ_SESSION_NAME": "env-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.renamer.apply_pane_appearance") as mock_apply,
            ):
                # Multi-word rename using env vars
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["rename", "fix", "stripe", "bug"])
                self.assertEqual(rc, 0)
                self.assertIn("Pinned pane 3", out.getvalue())
                st = load_pane_state("env-grid", "3")
                self.assertEqual(st["title"], "fix stripe bug")
                self.assertTrue(st["title_locked"])

                # `pin` alias + explicit -s/-p/--config
                out2 = io.StringIO()
                with redirect_stdout(out2):
                    rc2 = main(
                        [
                            "--config",
                            str(cfg_file),
                            "pin",
                            "-p",
                            "4",
                            "-s",
                            "custom-grid",
                            "deploy",
                            "v2",
                        ]
                    )
                self.assertEqual(rc2, 0)
                self.assertIn("[AGY]", out2.getvalue())
                st4 = load_pane_state("custom-grid", "4")
                self.assertEqual(st4["title"], "deploy v2")
                self.assertTrue(st4["title_locked"])

                # Top-level -s before `rename` works cleanly (argparse.SUPPRESS)
                with redirect_stdout(io.StringIO()):
                    rc3 = main(["-s", "top-grid", "rename", "-p", "0", "pane zero"])
                self.assertEqual(rc3, 0)
                self.assertEqual(load_pane_state("top-grid", "0")["title"], "pane zero")

                # `rename --unlock`, `pin --unlock`, and `unpin`
                with redirect_stdout(io.StringIO()):
                    rc4 = main(["rename", "--unlock", "-p", "4", "-s", "custom-grid"])
                self.assertEqual(rc4, 0)
                self.assertFalse(load_pane_state("custom-grid", "4")["title_locked"])

                with redirect_stdout(io.StringIO()):
                    rc5 = main(["unpin", "-s", "top-grid", "-p", "0"])
                self.assertEqual(rc5, 0)
                self.assertFalse(load_pane_state("top-grid", "0")["title_locked"])

                with redirect_stdout(io.StringIO()):
                    rc6 = main(["pin", "--unlock"])
                self.assertEqual(rc6, 0)
                self.assertFalse(load_pane_state("env-grid", "3")["title_locked"])

                # `--config` after `rename` resolves default session from config when env unset
                env_no_sess = {"PANEMOG_STATE_DIR": tmp, "ZELLIJ_PANE_ID": "5"}
                with (
                    mock.patch.dict(os.environ, env_no_sess, clear=True),
                    redirect_stdout(io.StringIO()),
                ):
                    rc7 = main(["rename", "--config", str(cfg_file), "subcmd", "cfg"])
                    self.assertEqual(rc7, 0)
                    self.assertEqual(load_pane_state("cfg-grid", "5")["title"], "subcmd cfg")

                # Empty title fails fast with exit code 2
                err = io.StringIO()
                with redirect_stderr(err):
                    rc_empty = main(["rename", "   "])
                self.assertEqual(rc_empty, 2)
                self.assertIn("cannot be empty", err.getvalue())
                self.assertEqual(mock_apply.call_count, 4)

    def test_cli_fallback_to_focused_pane_when_env_unset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clean_env = os.environ.copy()
            clean_env["PANEMOG_STATE_DIR"] = tmp
            clean_env.pop("ZELLIJ_PANE_ID", None)
            clean_env.pop("ZELLIJ_SESSION_NAME", None)

            panes = [
                {"id": 0, "is_plugin": True, "is_suppressed": False, "is_focused": True},
                {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                {
                    "id": 2,
                    "is_plugin": False,
                    "is_suppressed": False,
                    "is_focused": True,
                    "terminal_command": "/usr/local/bin/mog _pane --agent claude --slot 3",
                },
            ]
            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch("panemog.renamer.list_panes", return_value=panes),
                mock.patch("panemog.renamer.apply_pane_appearance") as mock_apply,
                redirect_stdout(io.StringIO()),
            ):
                rc = main(["rename", "-s", "panemog", "focused task"])
                st = load_pane_state("panemog", "2")

            self.assertEqual(rc, 0)
            self.assertEqual(st["agent"], "claude")
            self.assertEqual(st["title"], "focused task")
            self.assertTrue(st["title_locked"])
            mock_apply.assert_called_once()

            # Also resolves existing `terminal_<id>` state file when list_panes gives numeric id
            with mock.patch.dict(os.environ, clean_env, clear=True):
                save_pane_state(
                    "panemog-term",
                    "terminal_2",
                    {
                        "pane_id": "terminal_2",
                        "session": "panemog-term",
                        "agent": "agy",
                        "status": "working",
                        "title": "old",
                        "title_source": "llm",
                    },
                )
                with (
                    mock.patch("panemog.renamer.list_panes", return_value=panes),
                    mock.patch("panemog.renamer.apply_pane_appearance"),
                    redirect_stdout(io.StringIO()),
                ):
                    rc_term = main(["pin", "-s", "panemog-term", "kept key"])
                self.assertEqual(rc_term, 0)
                st_term = load_pane_state("panemog-term", "terminal_2")
                self.assertEqual(st_term["title"], "kept key")
                self.assertTrue(st_term["title_locked"])

            # Error if no focused non-plugin pane exists
            err = io.StringIO()
            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch(
                    "panemog.renamer.list_panes",
                    return_value=[{"id": 0, "is_plugin": True, "is_focused": True}],
                ),
                redirect_stderr(err),
            ):
                rc_err = main(["rename", "-s", "panemog", "orphan"])
            self.assertEqual(rc_err, 1)
            self.assertIn("Could not find a focused pane", err.getvalue())

    def test_claude_hooks_preserve_locked_title_across_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "12",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.renamer.apply_pane_appearance"),
                mock.patch("panemog.hooks.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.hooks._spawn_worker") as mock_spawn,
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks.pane_focus_state", return_value="unfocused"),
            ):
                save_pane_state(
                    "test-grid",
                    "12",
                    {
                        "pane_id": "12",
                        "session": "test-grid",
                        "agent": "claude",
                        "session_id": "s1",
                        "title": "old title",
                        "title_source": "llm",
                        "status": "idle",
                    },
                )
                lock_pane_title(cfg, "test-grid", "12", "manual claude")
                self.assertFalse(
                    _should_spawn_worker(load_pane_state("test-grid", "12"), "long prompt here")
                )

                events = [
                    ("SessionStart", {"session_id": "s1", "source": "startup", "cwd": "/tmp/app"}),
                    (
                        "SessionStart",
                        {
                            "session_id": "s1",
                            "source": "compact",
                            "session_title": "auto compact name",
                            "cwd": "/tmp/app",
                        },
                    ),
                    (
                        "UserPromptSubmit",
                        {
                            "session_id": "s1",
                            "cwd": "/tmp/app",
                            "prompt": "please rewrite the entire database layer",
                        },
                    ),
                    ("PermissionRequest", {"session_id": "s1"}),
                    ("PreToolUse", {"session_id": "s1"}),
                    (
                        "Notification",
                        {"session_id": "s1", "notification_type": "permission_prompt"},
                    ),
                    ("Stop", {"session_id": "s1"}),
                ]
                expected_statuses = [
                    "idle",
                    "idle",
                    "working",
                    "waiting",
                    "working",
                    "waiting",
                    "idle",
                ]
                for (event, payload), expected_status in zip(events, expected_statuses):
                    with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
                        handle_hook("claude", event)
                    st = load_pane_state("test-grid", "12")
                    self.assertEqual(st["title"], "manual claude")
                    self.assertEqual(st["title_source"], "manual")
                    self.assertTrue(st["title_locked"])
                    self.assertEqual(st["status"], expected_status)
                    self.assertEqual(mock_apply.call_args.args[4], expected_status)
                    self.assertEqual(mock_apply.call_args.args[5], "manual claude")

                mock_spawn.assert_not_called()

    def test_agy_hooks_preserve_locked_title_across_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "7",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.renamer.apply_pane_appearance"),
                mock.patch("panemog.hooks.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.hooks._spawn_worker") as mock_spawn,
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks._ensure_watcher"),
                mock.patch("panemog.hooks.pane_focus_state", return_value="unfocused"),
                mock.patch("panemog.hooks._agy_db_title", return_value="db summary"),
                redirect_stdout(io.StringIO()),
            ):
                # Lock BEFORE any agy hook fires (session_id is still empty)
                lock_pane_title(cfg, "test-grid", "7", "manual agy", agent="agy")

                events = [
                    ("SessionStart", {"hookEventName": "SessionStart", "conversationId": "c1", "cwd": "/tmp/app"}),
                    (
                        "PreInvocation",
                        {
                            "hookEventName": "PreInvocation",
                            "conversationId": "c1",
                            "invocationNum": 0,
                            "lastUserInput": "implement oauth callback server",
                            "cwd": "/tmp/app",
                        },
                    ),
                    (
                        "PreToolUse",
                        {
                            "hookEventName": "PreToolUse",
                            "conversationId": "c1",
                            "toolCall": {"name": "ask_question"},
                        },
                    ),
                    (
                        "PostToolUse",
                        {
                            "hookEventName": "PostToolUse",
                            "conversationId": "c1",
                            "toolCall": {"name": "ask_question"},
                        },
                    ),
                    ("Stop", {"hookEventName": "Stop", "conversationId": "c1"}),
                ]
                expected_statuses = ["idle", "working", "waiting", "working", "idle"]
                for (_, payload), expected_status in zip(events, expected_statuses):
                    with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))):
                        handle_hook("agy")
                    st = load_pane_state("test-grid", "7")
                    self.assertEqual(st["title"], "manual agy")
                    self.assertEqual(st["title_source"], "manual")
                    self.assertTrue(st["title_locked"])
                    self.assertEqual(st["session_id"], "c1")
                    self.assertEqual(st["status"], expected_status)
                    self.assertEqual(mock_apply.call_args.args[4], expected_status)
                    self.assertEqual(mock_apply.call_args.args[5], "manual agy")

                mock_spawn.assert_not_called()

    def test_summarizer_run_worker_aborts_when_locked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # Case 1: locked before worker starts
                save_pane_state(
                    "panemog",
                    "10",
                    {
                        "pane_id": "10",
                        "session": "panemog",
                        "agent": "claude",
                        "session_id": "s10",
                        "title": "pinned title",
                        "title_source": "manual",
                        "title_locked": True,
                        "status": "working",
                        "busy": 1234.0,
                        "job": {
                            "prompt": "do something",
                            "history": [],
                            "title": "",
                            "cwd": "/tmp",
                            "session_id": "s10",
                        },
                    },
                )
                with (
                    mock.patch("panemog.summarizer.summarize_with_providers") as mock_sum,
                    mock.patch("panemog.summarizer.apply_pane_appearance") as mock_apply,
                ):
                    run_worker("panemog", "10", config_override=str(Path(tmp) / "missing.toml"))
                mock_sum.assert_not_called()
                mock_apply.assert_not_called()
                st10 = load_pane_state("panemog", "10")
                self.assertEqual(st10["title"], "pinned title")
                self.assertIsNone(st10["job"])
                self.assertNotIn("busy", st10)

                # Case 2: locked while summarize_with_providers is in flight
                save_pane_state(
                    "panemog",
                    "11",
                    {
                        "pane_id": "11",
                        "session": "panemog",
                        "agent": "agy",
                        "session_id": "s11",
                        "title": "agy · repo",
                        "title_source": "default",
                        "status": "working",
                        "busy": 1234.0,
                        "job": {
                            "prompt": "build billing retry queue",
                            "history": [],
                            "title": "",
                            "cwd": "/tmp/repo",
                            "session_id": "s11",
                        },
                    },
                )

                def lock_during_summarize(**_kwargs: object) -> tuple[str, str]:
                    with mock.patch("panemog.renamer.apply_pane_appearance"):
                        lock_pane_title(cfg, "panemog", "11", "user override")
                    return "billing retry queue", "llm"

                with (
                    mock.patch(
                        "panemog.summarizer.summarize_with_providers",
                        side_effect=lock_during_summarize,
                    ),
                    mock.patch("panemog.summarizer.apply_pane_appearance") as mock_apply2,
                ):
                    run_worker("panemog", "11", config_override=str(Path(tmp) / "missing.toml"))

                mock_apply2.assert_not_called()
                st11 = load_pane_state("panemog", "11")
                self.assertEqual(st11["title"], "user override")
                self.assertEqual(st11["title_source"], "manual")
                self.assertTrue(st11["title_locked"])
                self.assertIsNone(st11["job"])
                self.assertNotIn("busy", st11)

    def test_clear_and_unlock_resume_summarizer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "14",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.renamer.apply_pane_appearance"),
                mock.patch("panemog.watcher.apply_pane_appearance"),
                mock.patch("panemog.hooks.apply_pane_appearance"),
                mock.patch("panemog.hooks._spawn_worker") as mock_spawn,
                mock.patch("panemog.hooks._ensure_watcher"),
                redirect_stdout(io.StringIO()),
            ):
                # 1) Claude /clear via UserPromptSubmit unlocks and next prompt spawns worker
                save_pane_state(
                    "test-grid",
                    "14",
                    {
                        "pane_id": "14",
                        "session": "test-grid",
                        "agent": "claude",
                        "session_id": "s1",
                        "title": "old",
                        "title_source": "llm",
                        "status": "idle",
                    },
                )
                lock_pane_title(cfg, "test-grid", "14", "locked claude")
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(json.dumps({"session_id": "s1", "cwd": "/tmp/app", "prompt": "/clear"})),
                ):
                    handle_hook("claude", "UserPromptSubmit")

                cleared = load_pane_state("test-grid", "14")
                self.assertFalse(cleared.get("title_locked"))
                self.assertEqual(cleared["status"], "fresh")
                self.assertEqual(cleared["title"], "new session")

                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {"session_id": "s2", "cwd": "/tmp/app", "prompt": "new feature work"}
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")
                self.assertEqual(mock_spawn.call_count, 1)

                # 2) Agy /clear via watcher unlocks
                save_pane_state(
                    "test-grid",
                    "15",
                    {
                        "pane_id": "15",
                        "session": "test-grid",
                        "agent": "agy",
                        "session_id": "conv-15",
                        "title": "locked agy",
                        "title_source": "manual",
                        "title_locked": True,
                        "status": "idle",
                        "updated": 1000.0,
                    },
                )
                res = apply_agy_clear_entry(
                    "test-grid",
                    cfg,
                    {
                        "display": "/clear",
                        "timestamp": 2000_000,
                        "conversationId": "conv-15",
                        "type": "slash_command",
                    },
                )
                self.assertEqual(res, ["15"])
                st15 = load_pane_state("test-grid", "15")
                self.assertFalse(st15.get("title_locked"))
                self.assertEqual(st15["status"], "fresh")

                # 3) Explicit unlock_pane_title also lets next prompt spawn worker
                env["ZELLIJ_PANE_ID"] = "16"
                lock_pane_title(cfg, "test-grid", "16", "pinned task", agent="agy")
                unlock_pane_title(cfg, "test-grid", "16")
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreInvocation",
                                "conversationId": "conv-16",
                                "invocationNum": 0,
                                "lastUserInput": "implement rate limiter",
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy")
                self.assertEqual(mock_spawn.call_count, 2)


if __name__ == "__main__":
    unittest.main()
