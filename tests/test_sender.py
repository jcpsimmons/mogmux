import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from panemog.cli import main
from panemog.sender import resolve_target_panes, send_to_pane
from panemog.state import save_pane_state
from panemog.zellij import send_keys, write_bytes, write_chars


class ZellijSendHelperTests(unittest.TestCase):
    def test_write_chars_command_with_and_without_session(self) -> None:
        ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with (
            patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            patch("panemog.zellij.subprocess.run", return_value=ok_res) as mock_run,
        ):
            self.assertTrue(write_chars("panemog", "terminal_3", "/clear"))
            self.assertTrue(write_chars(None, "terminal_4", "echo hi"))

        self.assertEqual(mock_run.call_count, 2)
        self.assertEqual(
            mock_run.call_args_list[0].args[0],
            [
                "/usr/bin/zellij",
                "--session",
                "panemog",
                "action",
                "write-chars",
                "-p",
                "terminal_3",
                "/clear",
            ],
        )
        self.assertEqual(
            mock_run.call_args_list[1].args[0],
            [
                "/usr/bin/zellij",
                "action",
                "write-chars",
                "-p",
                "terminal_4",
                "echo hi",
            ],
        )

    def test_send_keys_and_write_bytes_commands(self) -> None:
        ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with (
            patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            patch("panemog.zellij.subprocess.run", return_value=ok_res) as mock_run,
        ):
            self.assertTrue(send_keys("panemog", "terminal_2", "Ctrl-c", "Enter"))
            self.assertTrue(write_bytes("panemog", "terminal_2", 13))
            self.assertTrue(write_bytes(None, "terminal_2", 27, 91, 65))
            self.assertTrue(send_keys("panemog", "terminal_2"))
            self.assertTrue(write_bytes("panemog", "terminal_2"))

        self.assertEqual(mock_run.call_count, 3)
        self.assertEqual(
            mock_run.call_args_list[0].args[0],
            [
                "/usr/bin/zellij",
                "--session",
                "panemog",
                "action",
                "send-keys",
                "-p",
                "terminal_2",
                "Ctrl-c",
                "Enter",
            ],
        )
        self.assertEqual(
            mock_run.call_args_list[1].args[0],
            [
                "/usr/bin/zellij",
                "--session",
                "panemog",
                "action",
                "write",
                "-p",
                "terminal_2",
                "13",
            ],
        )
        self.assertEqual(
            mock_run.call_args_list[2].args[0],
            [
                "/usr/bin/zellij",
                "action",
                "write",
                "-p",
                "terminal_2",
                "27",
                "91",
                "65",
            ],
        )

    def test_write_chars_failure_returns_false(self) -> None:
        fail_res = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="pane not found"
        )
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
                patch("panemog.zellij.subprocess.run", return_value=fail_res),
            ):
                self.assertFalse(write_chars("panemog", "terminal_9", "hi"))

    def test_send_to_pane_with_and_without_enter(self) -> None:
        with (
            patch("panemog.sender.write_chars", return_value=True) as mock_wc,
            patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
        ):
            self.assertTrue(send_to_pane("panemog", "terminal_3", "/clear"))
            mock_wc.assert_called_once_with("panemog", "terminal_3", "/clear")
            mock_wb.assert_called_once_with("panemog", "terminal_3", 13)

        with (
            patch("panemog.sender.write_chars", return_value=True) as mock_wc,
            patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
        ):
            self.assertTrue(
                send_to_pane("panemog", "terminal_3", "draft", press_enter=False)
            )
            mock_wc.assert_called_once_with("panemog", "terminal_3", "draft")
            mock_wb.assert_not_called()

        with (
            patch("panemog.sender.write_chars", return_value=False),
            patch("panemog.sender.write_bytes") as mock_wb,
        ):
            self.assertFalse(send_to_pane("panemog", "terminal_3", "fail"))
            mock_wb.assert_not_called()


class ResolveTargetPanesTests(unittest.TestCase):
    SAMPLE_PANES = [
        {"id": 0, "is_plugin": True, "is_suppressed": False, "title": "tab-bar"},
        {"id": 9, "is_plugin": False, "is_suppressed": True, "title": "hidden shell"},
        {"id": 0, "is_plugin": False, "is_suppressed": False, "title": "🔵 ● stripe webhook"},
        {"id": 2, "is_plugin": False, "is_suppressed": False, "title": "🟠 ✓ fix tests"},
        {"id": 3, "is_plugin": False, "is_suppressed": False, "title": "🟠 ! idle watcher"},
        {"id": 4, "is_plugin": False, "is_suppressed": False, "title": "🔵 ○ new session"},
        {"id": 5, "is_plugin": False, "is_suppressed": False, "title": "plain zsh"},
    ]
    SAMPLE_STATES = [
        {"pane_id": "0", "agent": "agy", "status": "working", "title": "stripe webhook"},
        {"pane_id": "terminal_2", "agent": "claude", "status": "idle", "title": "fix tests"},
        {"pane_id": "3", "agent": "claude", "status": "waiting", "title": "idle watcher"},
        {"pane_id": "4", "agent": "agy", "status": "fresh", "title": "new session"},
    ]

    def test_id_and_terminal_n_match(self) -> None:
        self.assertEqual(
            [p["id"] for p in resolve_target_panes(self.SAMPLE_PANES, self.SAMPLE_STATES, target="0")],
            [0],
        )
        self.assertEqual(
            [
                p["id"]
                for p in resolve_target_panes(
                    self.SAMPLE_PANES, self.SAMPLE_STATES, target="terminal_3"
                )
            ],
            [3],
        )
        self.assertEqual(
            [p["id"] for p in resolve_target_panes(self.SAMPLE_PANES, self.SAMPLE_STATES, target="9")],
            [],
        )

    def test_title_substring_match_case_insensitive(self) -> None:
        res = resolve_target_panes(
            self.SAMPLE_PANES, self.SAMPLE_STATES, target="STRIPE"
        )
        self.assertEqual([p["id"] for p in res], [0])

        res_live = resolve_target_panes(
            self.SAMPLE_PANES, self.SAMPLE_STATES, target="PLAIN ZSH"
        )
        self.assertEqual([p["id"] for p in res_live], [5])

    def test_status_target_and_filters(self) -> None:
        self.assertEqual(
            [
                p["id"]
                for p in resolve_target_panes(
                    self.SAMPLE_PANES, self.SAMPLE_STATES, target="idle"
                )
            ],
            [2],
        )
        self.assertEqual(
            [
                p["id"]
                for p in resolve_target_panes(
                    self.SAMPLE_PANES, self.SAMPLE_STATES, target="fresh"
                )
            ],
            [4],
        )
        # When status_filter is set, target "idle" falls back to title substring.
        self.assertEqual(
            [
                p["id"]
                for p in resolve_target_panes(
                    self.SAMPLE_PANES,
                    self.SAMPLE_STATES,
                    target="idle",
                    status_filter="waiting",
                )
            ],
            [3],
        )
        # Filter by agent + status without positional target.
        self.assertEqual(
            [
                p["id"]
                for p in resolve_target_panes(
                    self.SAMPLE_PANES,
                    self.SAMPLE_STATES,
                    agent_filter="agy",
                    status_filter="fresh",
                )
            ],
            [4],
        )

    def test_send_all_and_exclude_self_and_dict_states(self) -> None:
        state_dict = {st["pane_id"]: st for st in self.SAMPLE_STATES}
        all_res = resolve_target_panes(
            self.SAMPLE_PANES, state_dict, send_all=True, exclude_pane_id="terminal_0"
        )
        self.assertEqual([p["id"] for p in all_res], [2, 3, 4, 5])

        claude_all = resolve_target_panes(
            self.SAMPLE_PANES,
            state_dict,
            target="all",
            agent_filter="claude",
            exclude_pane_id="2",
        )
        self.assertEqual([p["id"] for p in claude_all], [3])

    def test_no_target_or_filters_returns_empty(self) -> None:
        self.assertEqual(resolve_target_panes(self.SAMPLE_PANES, self.SAMPLE_STATES), [])


class SendCliTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_suppressed": False, "title": "compact-bar"},
        {"id": 1, "is_plugin": False, "is_suppressed": False, "title": "🔵 ● stripe api"},
        {"id": 2, "is_plugin": False, "is_suppressed": False, "title": "🟠 ✓ fix tests"},
        {"id": 3, "is_plugin": False, "is_suppressed": False, "title": "🟠 ✓ docs cleanup"},
    ]

    def _seed_states(self, tmp: str, session: str = "panemog") -> None:
        save_pane_state(
            session,
            "1",
            {
                "pane_id": "1",
                "session": session,
                "agent": "agy",
                "status": "working",
                "title": "stripe api",
            },
        )
        save_pane_state(
            session,
            "2",
            {
                "pane_id": "2",
                "session": session,
                "agent": "claude",
                "status": "idle",
                "title": "fix tests",
            },
        )
        save_pane_state(
            session,
            "terminal_3",
            {
                "pane_id": "terminal_3",
                "session": session,
                "agent": "claude",
                "status": "idle",
                "title": "docs cleanup",
            },
        )

    def test_send_by_id_and_dash_dash_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
                redirect_stdout(io.StringIO()) as out,
            ):
                self._seed_states(tmp)
                rc = main(["send", "-s", "panemog", "--config", missing_cfg, "2", "/clear"])
                self.assertEqual(rc, 0)
                self.assertIn("terminal_2", out.getvalue())
                mock_wc.assert_called_once_with("panemog", "terminal_2", "/clear")
                mock_wb.assert_called_once_with("panemog", "terminal_2", 13)

                mock_wc.reset_mock()
                mock_wb.reset_mock()
                rc2 = main(
                    [
                        "-s",
                        "panemog",
                        "--config",
                        missing_cfg,
                        "send",
                        "terminal_3",
                        "--",
                        "git",
                        "status",
                        "-s",
                    ]
                )
                self.assertEqual(rc2, 0)
                mock_wc.assert_called_once_with("panemog", "terminal_3", "git status -s")
                mock_wb.assert_called_once_with("panemog", "terminal_3", 13)

    def test_send_idle_and_status_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
                redirect_stdout(io.StringIO()),
            ):
                self._seed_states(tmp)
                rc = main(["send", "-s", "panemog", "--config", missing_cfg, "--idle", "/clear"])
                self.assertEqual(rc, 0)
                self.assertEqual(
                    [call.args for call in mock_wc.call_args_list],
                    [
                        ("panemog", "terminal_2", "/clear"),
                        ("panemog", "terminal_3", "/clear"),
                    ],
                )
                self.assertEqual(mock_wb.call_count, 2)

                mock_wc.reset_mock()
                mock_wb.reset_mock()
                rc2 = main(
                    [
                        "send",
                        "-s",
                        "panemog",
                        "--config",
                        missing_cfg,
                        "--status",
                        "idle",
                        "-m",
                        "/compact",
                    ]
                )
                self.assertEqual(rc2, 0)
                self.assertEqual(
                    [call.args for call in mock_wc.call_args_list],
                    [
                        ("panemog", "terminal_2", "/compact"),
                        ("panemog", "terminal_3", "/compact"),
                    ],
                )

    def test_send_all_requires_yes_unless_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
            ):
                self._seed_states(tmp)

                err = io.StringIO()
                with redirect_stderr(err):
                    rc = main(["send", "-s", "panemog", "--config", missing_cfg, "all", "/clear"])
                self.assertEqual(rc, 2)
                self.assertIn("Pass --yes to send to all 3 panes", err.getvalue())
                mock_wc.assert_not_called()
                mock_wb.assert_not_called()

                err2 = io.StringIO()
                with redirect_stderr(err2):
                    rc2 = main(
                        ["send", "-s", "panemog", "--config", missing_cfg, "--all", "-m", "/clear"]
                    )
                self.assertEqual(rc2, 2)
                self.assertIn("Pass --yes to send to all 3 panes", err2.getvalue())
                mock_wc.assert_not_called()

                out_dry = io.StringIO()
                with redirect_stdout(out_dry):
                    rc_dry = main(
                        [
                            "send",
                            "-s",
                            "panemog",
                            "--config",
                            missing_cfg,
                            "--all",
                            "--dry-run",
                            "/clear",
                        ]
                    )
                self.assertEqual(rc_dry, 0)
                self.assertIn("[dry-run] Would send to 3 panes", out_dry.getvalue())
                mock_wc.assert_not_called()

                out_yes = io.StringIO()
                with redirect_stdout(out_yes):
                    rc_yes = main(
                        [
                            "send",
                            "-s",
                            "panemog",
                            "--config",
                            missing_cfg,
                            "all",
                            "/clear",
                            "--yes",
                        ]
                    )
                self.assertEqual(rc_yes, 0)
                self.assertEqual(mock_wc.call_count, 3)
                self.assertEqual(mock_wb.call_count, 3)

    def test_send_no_enter_exclude_self_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            env = {"PANEMOG_STATE_DIR": tmp, "ZELLIJ_PANE_ID": "2"}
            with (
                patch.dict(os.environ, env, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
            ):
                self._seed_states(tmp)
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(
                        [
                            "send",
                            "-s",
                            "panemog",
                            "--config",
                            missing_cfg,
                            "--agent",
                            "claude",
                            "--exclude-self",
                            "--no-enter",
                            "--json",
                            "-m",
                            "partial input",
                        ]
                    )
                self.assertEqual(rc, 0)
                mock_wc.assert_called_once_with("panemog", "terminal_3", "partial input")
                mock_wb.assert_not_called()

                payload = json.loads(out.getvalue())
                self.assertEqual(payload["session"], "panemog")
                self.assertFalse(payload["dry_run"])
                self.assertFalse(payload["press_enter"])
                self.assertEqual(payload["text"], "partial input")
                self.assertEqual(len(payload["panes"]), 1)
                self.assertEqual(payload["panes"][0]["pane_id"], "terminal_3")
                self.assertTrue(payload["panes"][0]["sent"])
                self.assertTrue(payload["panes"][0]["ok"])

    def test_send_error_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(main(["send", "3"]), 2)
                self.assertEqual(main(["send", "-m", "hi"]), 2)
                self.assertEqual(
                    main(["send", "--idle", "--status", "working", "-m", "hi"]), 2
                )
                self.assertEqual(
                    main(["send", "-s", "panemog", "--config", missing_cfg, "99", "hi"]), 1
                )

    def test_send_title_substring_text_flag_dry_run_json_and_partial_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
            ):
                self._seed_states(tmp)
                with redirect_stdout(io.StringIO()):
                    rc = main(
                        [
                            "send",
                            "-s",
                            "panemog",
                            "--config",
                            missing_cfg,
                            "stripe",
                            "--text",
                            "run pytest",
                        ]
                    )
                self.assertEqual(rc, 0)
                mock_wc.assert_called_once_with("panemog", "terminal_1", "run pytest")
                mock_wb.assert_called_once_with("panemog", "terminal_1", 13)

                mock_wc.reset_mock()
                mock_wb.reset_mock()
                out_dry = io.StringIO()
                with redirect_stdout(out_dry):
                    rc_dry = main(
                        [
                            "send",
                            "-s",
                            "panemog",
                            "--config",
                            missing_cfg,
                            "--idle",
                            "--dry-run",
                            "--json",
                            "--",
                            "echo",
                            "hello",
                        ]
                    )
                self.assertEqual(rc_dry, 0)
                mock_wc.assert_not_called()
                mock_wb.assert_not_called()
                dry_payload = json.loads(out_dry.getvalue())
                self.assertTrue(dry_payload["dry_run"])
                self.assertEqual(dry_payload["text"], "echo hello")
                self.assertEqual(
                    [p["pane_id"] for p in dry_payload["panes"]],
                    ["terminal_2", "terminal_3"],
                )
                self.assertTrue(all(not p["sent"] and p["ok"] for p in dry_payload["panes"]))

            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", return_value=self.PANES),
                patch("panemog.sender.write_chars", side_effect=[True, False]),
                patch("panemog.sender.write_bytes", return_value=True),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as err,
            ):
                rc_fail = main(
                    ["send", "-s", "panemog", "--config", missing_cfg, "--idle", "/clear"]
                )
                self.assertEqual(rc_fail, 1)
                self.assertIn("terminal_3", err.getvalue())

            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.sender.list_panes", side_effect=RuntimeError("zellij binary not found")),
                redirect_stderr(io.StringIO()) as err,
            ):
                rc_missing = main(
                    ["send", "-s", "panemog", "--config", missing_cfg, "1", "hi"]
                )
                self.assertEqual(rc_missing, 1)
                self.assertIn("zellij binary not found", err.getvalue())


if __name__ == "__main__":
    unittest.main()
