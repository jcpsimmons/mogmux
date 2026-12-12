import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.hooks import (
    handle_hook,
    install_agy_hooks,
    install_claude_hooks,
    uninstall_agy_hooks,
    uninstall_claude_hooks,
)
from panemog.state import load_pane_state


class HooksTests(unittest.TestCase):
    def test_install_uninstall_preserves_existing_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            claude_dir = root / ".claude"
            claude_dir.mkdir()
            settings = claude_dir / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "hooks": {
                            "UserPromptSubmit": [
                                {"hooks": [{"type": "command", "command": "other-hook.py"}]}
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            install_claude_hooks("/usr/local/bin/panemog", claude_dir=claude_dir)
            install_claude_hooks("/usr/local/bin/mog", claude_dir=claude_dir)
            install_claude_hooks("/usr/local/bin/mog", claude_dir=claude_dir)
            data = json.loads(settings.read_text(encoding="utf-8"))
            ups = data["hooks"]["UserPromptSubmit"]
            self.assertEqual(len(ups), 2)
            self.assertEqual(ups[0]["hooks"][0]["command"], "other-hook.py")
            self.assertIn("/usr/local/bin/mog", ups[1]["hooks"][0]["command"])

            uninstall_claude_hooks(claude_dir=claude_dir)
            data = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(len(data["hooks"]["UserPromptSubmit"]), 1)
            self.assertNotIn("Stop", data["hooks"])

            gemini_dir = root / ".gemini"
            (gemini_dir / "config").mkdir(parents=True)
            agy_hooks = gemini_dir / "config" / "hooks.json"
            agy_hooks.write_text(json.dumps({"existing": {"Stop": []}}), encoding="utf-8")

            install_agy_hooks("/usr/local/bin/panemog", gemini_dir=gemini_dir)
            adata = json.loads(agy_hooks.read_text(encoding="utf-8"))
            self.assertIn("existing", adata)
            self.assertIn("panemog", adata)
            self.assertEqual(
                set(adata["panemog"].keys()),
                {"SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop"},
            )
            self.assertEqual(adata["panemog"]["PreInvocation"][0]["type"], "command")
            self.assertEqual(adata["panemog"]["PreToolUse"][0]["matcher"], "ask_question")

            uninstall_agy_hooks(gemini_dir=gemini_dir)
            adata = json.loads(agy_hooks.read_text(encoding="utf-8"))
            self.assertIn("existing", adata)
            self.assertNotIn("panemog", adata)

    def test_agy_hook_strict_stdout_and_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "7",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            payload = {
                "hookEventName": "PreInvocation",
                "conversationId": "conv-123",
                "invocationNum": 0,
                "lastUserInput": "build zellij grid cli",
                "cwd": "/tmp/panemog",
            }
            buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("sys.stdin", io.StringIO(json.dumps(payload))),
                mock.patch("panemog.hooks.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.hooks._spawn_worker") as mock_spawn,
                mock.patch("panemog.hooks._ensure_watcher") as mock_watch,
                redirect_stdout(buf),
            ):
                rc = handle_hook("agy")
                st = load_pane_state("test-grid", "7")

            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "{}")
            mock_apply.assert_called_once()
            mock_spawn.assert_called_once()
            mock_watch.assert_called_once()
            self.assertEqual(st["agent"], "agy")
            self.assertEqual(st["status"], "working")

    def test_claude_hook_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "12",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.hooks.set_pane_color") as mock_color,
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks._spawn_flasher") as mock_flash,
                mock.patch("panemog.hooks.pane_focus_state", return_value="unfocused"),
            ):
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "s1",
                                "cwd": "/tmp/app",
                                "prompt": "fix webhook retries",
                            }
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")
                self.assertEqual(load_pane_state("test-grid", "12")["status"], "working")

                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "PermissionRequest")
                st = load_pane_state("test-grid", "12")
                self.assertEqual(st["status"], "waiting")
                self.assertTrue(st.get("flash_token"))
                self.assertEqual(st.get("flash_mode"), "waiting")
                mock_flash.assert_called()

                # idle_prompt notifications must not flip status to waiting
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s1", "notification_type": "idle_prompt"})
                    ),
                ):
                    handle_hook("claude", "Notification")
                self.assertEqual(load_pane_state("test-grid", "12")["status"], "waiting")

                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "PreToolUse")
                st = load_pane_state("test-grid", "12")
                self.assertEqual(st["status"], "working")
                self.assertNotIn("flash_token", st)

                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "Stop")
                st = load_pane_state("test-grid", "12")
                self.assertEqual(st["status"], "idle")
                self.assertEqual(st.get("flash_mode"), "done")

                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "SessionEnd")
                self.assertEqual(load_pane_state("test-grid", "12"), {})
                mock_color.assert_called_with("test-grid", "12", reset=True)
                self.assertGreaterEqual(mock_apply.call_count, 4)

    def test_claude_clear_sets_fresh_and_resumes_on_next_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "15",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.watcher.apply_pane_appearance") as mock_fresh_apply,
                mock.patch("panemog.hooks.apply_pane_appearance") as mock_hook_apply,
                mock.patch("panemog.hooks._spawn_worker") as mock_spawn,
            ):
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "s1",
                                "cwd": "/tmp/app",
                                "prompt": "fix webhook retries",
                            }
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")

                # Claude fires SessionEnd(reason="clear") followed by SessionStart(source="clear").
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s1", "cwd": "/tmp/app", "reason": "clear"})
                    ),
                ):
                    handle_hook("claude", "SessionEnd")

                st = load_pane_state("test-grid", "15")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["title"], "new session")
                self.assertEqual(st["title_source"], "fresh")
                self.assertEqual(st["session_id"], "")
                self.assertEqual(st["history"], [])

                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s2", "cwd": "/tmp/app", "source": "clear"})
                    ),
                ):
                    handle_hook("claude", "SessionStart")

                st2 = load_pane_state("test-grid", "15")
                self.assertEqual(st2["status"], "fresh")
                self.assertEqual(st2["title"], "new session")
                self.assertEqual(st2["session_id"], "s2")
                self.assertEqual(mock_fresh_apply.call_count, 2)
                self.assertEqual(mock_fresh_apply.call_args.args[4], "fresh")
                self.assertEqual(mock_fresh_apply.call_args.args[5], "new session")

                # Next prompt transitions out of fresh and spawns summarizer.
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "s2",
                                "cwd": "/tmp/app",
                                "prompt": "build auth middleware",
                            }
                        )
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")

                st3 = load_pane_state("test-grid", "15")
                self.assertEqual(st3["status"], "working")
                self.assertNotEqual(st3["title"], "new session")
                self.assertEqual(mock_spawn.call_count, 2)
                self.assertGreaterEqual(mock_hook_apply.call_count, 2)

    def test_claude_compact_preserves_existing_llm_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "16",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance") as mock_apply,
            ):
                from panemog.state import save_pane_state

                save_pane_state(
                    "test-grid",
                    "16",
                    {
                        "pane_id": "16",
                        "session": "test-grid",
                        "agent": "claude",
                        "session_id": "s1",
                        "title": "stripe webhook",
                        "title_source": "llm",
                        "status": "working",
                        "cwd": "/tmp/app",
                        "history": ["fix stripe"],
                    },
                )
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s1", "cwd": "/tmp/app", "source": "compact"})
                    ),
                ):
                    handle_hook("claude", "SessionStart")

                st = load_pane_state("test-grid", "16")
                self.assertEqual(st["title"], "stripe webhook")
                self.assertEqual(st["title_source"], "llm")
                self.assertEqual(st["status"], "idle")
                mock_apply.assert_called_once()

    def test_slash_skill_spawns_worker_but_ui_slash_does_not(self) -> None:
        from panemog.hooks import _should_spawn_worker

        base = {"title_source": "default", "busy": 0}
        self.assertTrue(_should_spawn_worker(base, "/drj-viral-scout"))
        self.assertTrue(_should_spawn_worker(base, "/plan refactor auth"))
        self.assertFalse(_should_spawn_worker(base, "/help"))
        self.assertFalse(_should_spawn_worker(base, "/clear"))
        self.assertFalse(_should_spawn_worker(base, "/compact"))
        self.assertFalse(_should_spawn_worker(base, "/model sonnet"))
        self.assertFalse(_should_spawn_worker(base, "/btw what is 2+2"))

    def test_claude_startup_in_new_pane_sets_fresh_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "21",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.watcher.apply_pane_appearance") as mock_apply,
            ):
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s-new", "cwd": "/tmp/app", "source": "startup"})
                    ),
                ):
                    handle_hook("claude", "SessionStart")

                st = load_pane_state("test-grid", "21")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["title"], "new session")
                self.assertEqual(st["session_id"], "s-new")
                mock_apply.assert_called_once()

    def test_pane_start_and_exit_cli_and_zsh_autolaunch(self) -> None:
        from panemog.cli import _prepare_zsh_autolaunch, main

        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "22",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.watcher.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.cli.ensure_agy_watcher") as mock_watch,
                mock.patch("panemog.cli.set_pane_color") as mock_color,
                mock.patch("panemog.cli.rename_pane") as mock_rename,
            ):
                rc = main(["_pane-start", "agy", "--cwd", "/tmp/app", "--config", "/nonexistent.toml"])
                self.assertEqual(rc, 0)
                st = load_pane_state("test-grid", "22")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["title"], "new session")
                mock_apply.assert_called_once()
                mock_watch.assert_called_once()

                rc2 = main(["_pane-exit", "--config", "/nonexistent.toml"])
                self.assertEqual(rc2, 0)
                self.assertEqual(load_pane_state("test-grid", "22"), {})
                mock_color.assert_called_with("test-grid", "22", reset=True)
                mock_rename.assert_called_once()

                launch_env, zdir = _prepare_zsh_autolaunch(["/bin/agy", "--flag"], "/bin/mog")
                self.assertEqual(launch_env["ZDOTDIR"], str(zdir))
                self.assertEqual(launch_env["PANEMOG_LAUNCH_CMD"], "/bin/agy --flag")
                zshrc_text = (zdir / ".zshrc").read_text(encoding="utf-8")
                self.assertIn("zle-line-init", zshrc_text)
                self.assertIn("_pane-exit", zshrc_text)


if __name__ == "__main__":
    unittest.main()
