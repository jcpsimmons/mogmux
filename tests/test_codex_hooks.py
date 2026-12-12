import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.codex_hooks import (
    CODEX_HOOK_EVENTS,
    codex_hooks_path,
    handle_codex_hook,
    install_codex_hooks,
    uninstall_codex_hooks,
)
from panemog.config import format_pane_title, load_config
from panemog.hooks import handle_hook
from panemog.state import load_pane_state, save_pane_state


class CodexHooksTests(unittest.TestCase):
    def test_codex_hooks_path_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit = root / "explicit"
            env_dir = root / "from-env"
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(env_dir)}, clear=False):
                self.assertEqual(codex_hooks_path(explicit), explicit / "hooks.json")
                self.assertEqual(codex_hooks_path(), env_dir / "hooks.json")
            with mock.patch.dict(os.environ, {"CODEX_HOME": ""}, clear=False):
                self.assertEqual(codex_hooks_path(), Path.home() / ".codex" / "hooks.json")

    def test_install_uninstall_idempotent_and_preserves_existing_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            codex_dir = Path(tmp) / ".codex"
            codex_dir.mkdir()
            hooks_file = codex_dir / "hooks.json"
            existing = {
                "version": 1,
                "hooks": {
                    "UserPromptSubmit": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 /Users/test/esp32-screen/host/agent_hook.py",
                                    "timeout": 3,
                                }
                            ]
                        }
                    ],
                    "Stop": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "node /Users/test/.codex/shellular-notify.mjs",
                                },
                                {
                                    "type": "command",
                                    "command": '"/old/bin/mog" hook claude Stop',
                                },
                            ],
                        }
                    ],
                },
            }
            hooks_file.write_text(json.dumps(existing, indent=2), encoding="utf-8")

            out_path = install_codex_hooks("/usr/local/bin/panemog", codex_dir=codex_dir)
            self.assertEqual(out_path, hooks_file)

            backup = codex_dir / "hooks.json.bak-panemog"
            self.assertTrue(backup.is_file())
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), existing)

            # Re-install with different binary path must replace prior panemog codex hooks only.
            install_codex_hooks("/opt/homebrew/bin/mog", codex_dir=codex_dir)
            install_codex_hooks("/opt/homebrew/bin/mog", codex_dir=codex_dir)

            mode = stat.S_IMODE(hooks_file.stat().st_mode)
            self.assertEqual(mode, 0o600)

            data = json.loads(hooks_file.read_text(encoding="utf-8"))
            self.assertEqual(data["version"], 1)
            hooks = data["hooks"]
            self.assertEqual(set(CODEX_HOOK_EVENTS), set(hooks.keys()))

            ups = hooks["UserPromptSubmit"]
            self.assertEqual(len(ups), 2)
            self.assertEqual(
                ups[0]["hooks"][0]["command"],
                "python3 /Users/test/esp32-screen/host/agent_hook.py",
            )
            self.assertEqual(
                ups[1]["hooks"][0]["command"],
                '"/opt/homebrew/bin/mog" hook codex UserPromptSubmit',
            )
            self.assertEqual(ups[1]["hooks"][0]["timeout"], 5)

            stop = hooks["Stop"]
            self.assertEqual(len(stop), 2)
            self.assertEqual(stop[0]["matcher"], "*")
            self.assertEqual(
                [h["command"] for h in stop[0]["hooks"]],
                [
                    "node /Users/test/.codex/shellular-notify.mjs",
                    '"/old/bin/mog" hook claude Stop',
                ],
            )
            self.assertEqual(
                stop[1]["hooks"][0]["command"],
                '"/opt/homebrew/bin/mog" hook codex Stop',
            )

            removed_path = uninstall_codex_hooks(codex_dir=codex_dir)
            self.assertEqual(removed_path, hooks_file)
            after = json.loads(hooks_file.read_text(encoding="utf-8"))
            self.assertEqual(after["version"], 1)
            self.assertEqual(set(after["hooks"].keys()), {"UserPromptSubmit", "Stop"})
            self.assertEqual(len(after["hooks"]["UserPromptSubmit"]), 1)
            self.assertEqual(
                after["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"],
                "python3 /Users/test/esp32-screen/host/agent_hook.py",
            )
            self.assertEqual(len(after["hooks"]["Stop"]), 1)
            self.assertEqual(
                after["hooks"]["Stop"][0]["hooks"][0]["command"],
                "node /Users/test/.codex/shellular-notify.mjs",
            )

            missing_dir = Path(tmp) / "missing"
            self.assertIsNone(uninstall_codex_hooks(codex_dir=missing_dir))

    def test_codex_full_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "31",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.watcher.apply_pane_appearance") as mock_fresh_apply,
                mock.patch("panemog.codex_hooks.apply_pane_appearance") as mock_apply,
                mock.patch("panemog.codex_hooks.set_pane_color") as mock_color,
                mock.patch("panemog.codex_hooks._spawn_worker") as mock_worker,
                mock.patch("panemog.codex_hooks._spawn_flasher") as mock_flash,
                mock.patch("panemog.codex_hooks.pane_focus_state", return_value="unfocused"),
            ):
                # 1. Startup -> fresh state
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "cx-1",
                                "cwd": "/tmp/app",
                                "source": "startup",
                            }
                        )
                    ),
                ):
                    rc = handle_hook("codex", "SessionStart")
                self.assertEqual(rc, 0)
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["agent"], "codex")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["title"], "new session")
                mock_fresh_apply.assert_called_once()

                # 2. First prompt -> working + worker spawned + history tracked
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "cx-1",
                                "cwd": "/tmp/app",
                                "prompt": "fix webhook retries",
                            }
                        )
                    ),
                ):
                    handle_hook("codex", "UserPromptSubmit")
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["status"], "working")
                self.assertEqual(st["title"], "codex · app")
                self.assertEqual(st["history"], ["fix webhook retries"])
                mock_worker.assert_called_once()
                cfg = load_config("/nonexistent.toml")
                self.assertEqual(
                    format_pane_title(cfg, "codex", "working", st["title"]),
                    "🟢 ● codex · app",
                )

                # 3. PermissionRequest -> waiting + flash
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "cx-1"}))):
                    handle_hook("codex", "PermissionRequest")
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["status"], "waiting")
                self.assertTrue(st.get("flash_token"))
                self.assertEqual(st.get("flash_mode"), "waiting")
                self.assertEqual(mock_flash.call_args.args[4], "waiting")

                # 4. PreToolUse -> clears waiting flash, resumes working
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "cx-1"}))):
                    handle_hook("codex", "PreToolUse")
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["status"], "working")
                self.assertNotIn("flash_token", st)
                self.assertNotIn("flash_mode", st)

                # Subsequent PostToolUse while working + untokened is a no-op
                apply_count_before = mock_apply.call_count
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "cx-1"}))):
                    handle_hook("codex", "PostToolUse")
                self.assertEqual(mock_apply.call_count, apply_count_before)

                # 5. Notification(permission_prompt / elicitation_dialog) flashes; idle_prompt ignored
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "cx-1", "notification_type": "idle_prompt"})
                    ),
                ):
                    handle_hook("codex", "Notification")
                self.assertEqual(load_pane_state("test-grid", "31")["status"], "working")

                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {"session_id": "cx-1", "notification_type": "elicitation_dialog"}
                        )
                    ),
                ):
                    handle_hook("codex", "Notification")
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["status"], "waiting")
                self.assertEqual(st.get("flash_mode"), "waiting")

                # 6. PostToolUse clears waiting flash again
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "cx-1"}))):
                    handle_hook("codex", "PostToolUse")
                self.assertEqual(load_pane_state("test-grid", "31")["status"], "working")

                # 7. Stop while unfocused -> idle + done flash
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "cx-1"}))):
                    handle_hook("codex", "Stop")
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["status"], "idle")
                self.assertEqual(st.get("flash_mode"), "done")
                self.assertEqual(mock_flash.call_args.args[4], "done")

                # 8. /new prompt -> fresh state
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "cx-1", "cwd": "/tmp/app", "prompt": "/new"})
                    ),
                ):
                    handle_hook("codex", "UserPromptSubmit")
                st = load_pane_state("test-grid", "31")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["title"], "new session")
                self.assertEqual(st["history"], [])
                self.assertEqual(st["session_id"], "")

                # 9. SessionEnd exit -> resets color and deletes pane state
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "cx-1"}))):
                    handle_hook("codex", "SessionEnd")
                self.assertEqual(load_pane_state("test-grid", "31"), {})
                mock_color.assert_called_with("test-grid", "31", reset=True)

    def test_codex_clear_lifecycle_and_slash_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "32",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.watcher.apply_pane_appearance") as mock_fresh_apply,
                mock.patch("panemog.codex_hooks.apply_pane_appearance"),
                mock.patch("panemog.codex_hooks._spawn_worker") as mock_worker,
            ):
                # Skill slash command DOES spawn worker; UI slash command does NOT.
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "cx-1",
                                "cwd": "/tmp/app",
                                "prompt": "/help",
                            }
                        )
                    ),
                ):
                    handle_hook("codex", "UserPromptSubmit")
                self.assertEqual(mock_worker.call_count, 0)
                self.assertEqual(load_pane_state("test-grid", "32")["history"], [])

                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "cx-1",
                                "cwd": "/tmp/app",
                                "prompt": "/plan refactor auth",
                            }
                        )
                    ),
                ):
                    handle_hook("codex", "UserPromptSubmit")
                self.assertEqual(mock_worker.call_count, 1)
                self.assertEqual(
                    load_pane_state("test-grid", "32")["history"],
                    ["/plan refactor auth"],
                )

                # /clear via UserPromptSubmit
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "cx-1", "cwd": "/tmp/app", "prompt": "/clear"})
                    ),
                ):
                    handle_hook("codex", "UserPromptSubmit")
                self.assertEqual(load_pane_state("test-grid", "32")["status"], "fresh")
                self.assertEqual(mock_fresh_apply.call_count, 1)

                # SessionEnd(reason="clear") + SessionStart(source="clear")
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "cx-1", "cwd": "/tmp/app", "reason": "clear"})
                    ),
                ):
                    handle_hook("codex", "SessionEnd")
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "cx-2", "cwd": "/tmp/app", "source": "clear"})
                    ),
                ):
                    handle_hook("codex", "SessionStart")
                st = load_pane_state("test-grid", "32")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["session_id"], "cx-2")
                self.assertEqual(mock_fresh_apply.call_count, 3)

                # Next prompt after clear resumes working + spawns worker
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "session_id": "cx-2",
                                "cwd": "/tmp/app",
                                "prompt": "build auth middleware",
                            }
                        )
                    ),
                ):
                    handle_hook("codex", "UserPromptSubmit")
                self.assertEqual(load_pane_state("test-grid", "32")["status"], "working")
                self.assertEqual(mock_worker.call_count, 2)

    def test_codex_compact_preserves_llm_and_session_title(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "33",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.codex_hooks.apply_pane_appearance") as mock_apply,
            ):
                save_pane_state(
                    "test-grid",
                    "33",
                    {
                        "pane_id": "33",
                        "session": "test-grid",
                        "agent": "codex",
                        "session_id": "cx-1",
                        "title": "stripe webhook",
                        "title_source": "llm",
                        "status": "working",
                        "cwd": "/tmp/app",
                        "history": ["fix stripe"],
                        "flash_token": "tok-old",
                        "flash_mode": "waiting",
                    },
                )
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "cx-1", "cwd": "/tmp/app", "source": "compact"})
                    ),
                ):
                    handle_hook("codex", "SessionStart")

                st = load_pane_state("test-grid", "33")
                self.assertEqual(st["title"], "stripe webhook")
                self.assertEqual(st["title_source"], "llm")
                self.assertEqual(st["status"], "idle")
                self.assertNotIn("flash_token", st)
                mock_apply.assert_called_once()

    def test_codex_camelcase_and_snakecase_payload_tolerance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "34",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            cfg = load_config("/nonexistent.toml")
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.watcher.apply_pane_appearance"),
                mock.patch("panemog.codex_hooks.apply_pane_appearance"),
                mock.patch("panemog.codex_hooks._spawn_worker") as mock_worker,
                mock.patch("panemog.codex_hooks._spawn_flasher") as mock_flash,
                mock.patch("panemog.codex_hooks.pane_focus_state", return_value="focused"),
            ):
                # No event_arg; read camelCase hookEventName, sessionId, workspacePaths, lastUserInput
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "UserPromptSubmit",
                                "sessionId": "camel-1",
                                "workspacePaths": ["/tmp/codex-repo"],
                                "lastUserInput": "implement oauth callback",
                            }
                        )
                    ),
                ):
                    handle_hook("codex")

                st = load_pane_state("test-grid", "34")
                self.assertEqual(st["agent"], "codex")
                self.assertEqual(st["session_id"], "camel-1")
                self.assertEqual(st["cwd"], "/tmp/codex-repo")
                self.assertEqual(st["status"], "working")
                self.assertEqual(st["title"], "codex · codex-repo")
                self.assertEqual(st["history"], ["implement oauth callback"])
                mock_worker.assert_called_once()

                # camelCase Notification(notificationType="permission_prompt")
                handle_codex_hook(
                    {
                        "hookEventName": "Notification",
                        "sessionId": "camel-1",
                        "notificationType": "permission_prompt",
                    },
                    None,
                    "test-grid",
                    "34",
                    cfg,
                    "mog",
                )
                st2 = load_pane_state("test-grid", "34")
                self.assertEqual(st2["status"], "waiting")
                mock_flash.assert_called_once()

                # Focused pane Stop must NOT flash done
                handle_codex_hook(
                    {"hookEventName": "Stop", "sessionId": "camel-1"},
                    None,
                    "test-grid",
                    "34",
                    cfg,
                    "mog",
                )
                st3 = load_pane_state("test-grid", "34")
                self.assertEqual(st3["status"], "idle")
                self.assertNotIn("flash_token", st3)
                self.assertEqual(mock_flash.call_count, 1)

    def test_cli_install_uninstall_and_hook_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            codex_dir = root / ".codex"
            buf = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "CODEX_HOME": str(codex_dir),
                        "PANEMOG_STATE_DIR": str(root / "state"),
                        "ZELLIJ_PANE_ID": "40",
                        "ZELLIJ_SESSION_NAME": "cli-grid",
                    },
                    clear=False,
                ),
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/bin/mog"),
                redirect_stdout(buf),
            ):
                rc_inst = main(["install", "--only", "codex"])
                self.assertEqual(rc_inst, 0)
                hooks_file = codex_dir / "hooks.json"
                self.assertTrue(hooks_file.is_file())
                self.assertIn("Codex CLI hooks", buf.getvalue())

                with (
                    mock.patch("panemog.codex_hooks.apply_pane_appearance"),
                    mock.patch("panemog.codex_hooks._spawn_worker"),
                    mock.patch(
                        "sys.stdin",
                        io.StringIO(
                            json.dumps(
                                {
                                    "session_id": "cli-1",
                                    "cwd": "/tmp/cli-app",
                                    "prompt": "add tests for codex",
                                }
                            )
                        ),
                    ),
                ):
                    rc_hook = main(["hook", "codex", "UserPromptSubmit"])
                self.assertEqual(rc_hook, 0)
                st = load_pane_state("cli-grid", "40")
                self.assertEqual(st["agent"], "codex")
                self.assertEqual(st["status"], "working")

                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc_uninst = main(["uninstall", "--only", "codex"])
                self.assertEqual(rc_uninst, 0)
                self.assertIn("Removed panemog hooks", buf2.getvalue())
                data = json.loads(hooks_file.read_text(encoding="utf-8"))
                self.assertEqual(data["hooks"], {})

            # Verify default `install` and `uninstall` invoke all three agents.
            with (
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/bin/mog"),
                mock.patch("panemog.cli.install_claude_hooks", return_value=root / "c.json") as m_ic,
                mock.patch("panemog.cli.install_agy_hooks", return_value=root / "a.json") as m_ia,
                mock.patch("panemog.cli.install_codex_hooks", return_value=root / "x.json") as m_ix,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(["install"]), 0)
                m_ic.assert_called_once_with("/usr/bin/mog")
                m_ia.assert_called_once_with("/usr/bin/mog")
                m_ix.assert_called_once_with("/usr/bin/mog")

            with (
                mock.patch("panemog.cli.uninstall_claude_hooks", return_value=root / "c.json") as m_uc,
                mock.patch("panemog.cli.uninstall_agy_hooks", return_value=root / "a.json") as m_ua,
                mock.patch("panemog.cli.uninstall_codex_hooks", return_value=root / "x.json") as m_ux,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main(["uninstall"]), 0)
                m_uc.assert_called_once()
                m_ua.assert_called_once()
                m_ux.assert_called_once()


if __name__ == "__main__":
    unittest.main()
