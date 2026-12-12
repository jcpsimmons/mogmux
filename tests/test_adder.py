import argparse
import io
import os
import shlex
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.adder import cmd_add, default_agent_from_config
from panemog.cli import main
from panemog.config import load_config
from panemog.zellij import build_new_pane_cmd, new_pane


class ZellijNewPaneTests(unittest.TestCase):
    def test_new_pane_minimal_no_session_no_command(self) -> None:
        proc = subprocess.CompletedProcess(
            args=["/usr/bin/zellij", "action", "new-pane"],
            returncode=0,
            stdout="terminal_12\n",
            stderr="",
        )
        with (
            mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            mock.patch("panemog.zellij.subprocess.run", return_value=proc) as mock_run,
        ):
            ok, res = new_pane(None)

        self.assertTrue(ok)
        self.assertEqual(res, "terminal_12")
        self.assertEqual(mock_run.call_args.args[0], ["/usr/bin/zellij", "action", "new-pane"])

    def test_new_pane_all_flags_and_command(self) -> None:
        proc = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="terminal_24\n",
            stderr="",
        )
        with (
            mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            mock.patch("panemog.zellij.subprocess.run", return_value=proc) as mock_run,
        ):
            ok, res = new_pane(
                "work",
                ["/usr/local/bin/mog", "_pane", "--agent", "claude", "--slot", "7"],
                cwd="/tmp/proj",
                name="○ claude · 7",
                direction="right",
                floating=True,
                close_on_exit=True,
            )

        self.assertTrue(ok)
        self.assertEqual(res, "terminal_24")
        self.assertEqual(
            mock_run.call_args.args[0],
            [
                "/usr/bin/zellij",
                "--session",
                "work",
                "action",
                "new-pane",
                "--cwd",
                "/tmp/proj",
                "--name",
                "○ claude · 7",
                "--direction",
                "right",
                "--floating",
                "--close-on-exit",
                "--",
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "7",
            ],
        )

    def test_build_new_pane_cmd_empty_command_omits_separator(self) -> None:
        cmd = build_new_pane_cmd("sess", [], binary="/usr/bin/zellij")
        self.assertEqual(cmd, ["/usr/bin/zellij", "--session", "sess", "action", "new-pane"])

    def test_new_pane_failure_returns_false_and_stderr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.CompletedProcess(
                args=[],
                returncode=1,
                stdout="",
                stderr="session not found\n",
            )
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
                mock.patch("panemog.zellij.subprocess.run", return_value=proc),
            ):
                ok, err = new_pane("missing")

            self.assertFalse(ok)
            self.assertEqual(err, "session not found")
            self.assertTrue((Path(tmp) / "log").is_file())

    def test_new_pane_missing_zellij_binary(self) -> None:
        with mock.patch("panemog.zellij.find_zellij", return_value=None):
            ok, err = new_pane("panemog")
        self.assertFalse(ok)
        self.assertIn("zellij binary not found", err)

    def test_new_pane_subprocess_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
                mock.patch(
                    "panemog.zellij.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="zellij", timeout=5),
                ),
            ):
                ok, err = new_pane("panemog")
            self.assertFalse(ok)
            self.assertIn("timed out", err)


class DefaultAgentTests(unittest.TestCase):
    def test_default_agent_from_default_config(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.assertEqual(default_agent_from_config(cfg), "agy")

    def test_default_agent_picks_first_in_rows(self) -> None:
        self.assertEqual(
            default_agent_from_config({"grid": {"rows": [["codex", "claude"], ["agy"]]}}),
            "codex",
        )
        self.assertEqual(
            default_agent_from_config({"grid": {"rows": [[], ["  claude  "]]}}),
            "claude",
        )

    def test_default_agent_fallback_to_agy(self) -> None:
        self.assertEqual(default_agent_from_config({}), "agy")
        self.assertEqual(default_agent_from_config({"grid": {"rows": []}}), "agy")
        self.assertEqual(default_agent_from_config({"grid": {"rows": [[""]]}}), "agy")


class AdderTests(unittest.TestCase):
    SAMPLE_PANES = [
        {"id": 0, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        {"id": 4, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        {"id": 5, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        # Floating, plugin, and other-tab panes should not increment slot count.
        {"id": 6, "is_plugin": False, "is_floating": True, "is_suppressed": False, "tab_id": 0},
        {"id": 7, "is_plugin": True, "is_floating": False, "is_suppressed": False, "tab_id": 0},
        {"id": 8, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 1},
    ]

    def _isolated_env(self, stack: ExitStack, extra: dict[str, str] | None = None) -> Path:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        env = {
            "PANEMOG_STATE_DIR": str(tmp / "state"),
            "PANEMOG_CONFIG": str(tmp / "nonexistent.toml"),
            "ZELLIJ_SESSION_NAME": "",
        }
        if extra:
            env.update(extra)
        stack.enter_context(mock.patch.dict(os.environ, env, clear=False))
        return tmp

    def test_add_default_agent_tiled_invokes_balance(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            work_dir = tmp / "repo"
            work_dir.mkdir()
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(work_dir)))
            stack.enter_context(
                mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0, "position": 0})
            )
            stack.enter_context(mock.patch("panemog.adder.list_panes", return_value=self.SAMPLE_PANES))
            mock_new = stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_12"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["add", "-s", "panemog"])

        expected_cwd = str(work_dir.resolve())
        self.assertEqual(rc, 0)
        self.assertIn("Added agy pane terminal_12 (slot 7)", buf.getvalue())
        mock_new.assert_called_once_with(
            "panemog",
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "agy",
                "--slot",
                "7",
                "--cwd",
                expected_cwd,
            ],
            cwd=expected_cwd,
            name="○ agy · 7",
            direction=None,
            floating=False,
        )
        mock_bal.assert_called_once()
        bal_args = mock_bal.call_args.args[0]
        self.assertEqual(bal_args.session, "panemog")
        self.assertIsNone(bal_args.rows)
        self.assertIsNone(bal_args.cols)
        self.assertFalse(bal_args.dry_run)
        self.assertIsNone(bal_args.config)

    def test_add_explicit_agents_claude_and_codex(self) -> None:
        for agent, expected_name in [("claude", "○ claude · 3"), ("codex", "○ codex · 3")]:
            with self.subTest(agent=agent), ExitStack() as stack:
                tmp = self._isolated_env(stack)
                stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
                stack.enter_context(
                    mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0})
                )
                stack.enter_context(
                    mock.patch("panemog.adder.list_panes", return_value=self.SAMPLE_PANES[:2])
                )
                mock_new = stack.enter_context(
                    mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_9"))
                )
                mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
                stack.enter_context(
                    mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
                )
                stack.enter_context(redirect_stdout(io.StringIO()))

                rc = main(["add", agent, "-s", "panemog"])

                self.assertEqual(rc, 0)
                mock_new.assert_called_once_with(
                    "panemog",
                    [
                        "/usr/local/bin/mog",
                        "_pane",
                        "--agent",
                        agent,
                        "--slot",
                        "3",
                        "--cwd",
                        str(tmp.resolve()),
                    ],
                    cwd=str(tmp.resolve()),
                    name=expected_name,
                    direction=None,
                    floating=False,
                )
                mock_bal.assert_called_once()

    def test_add_custom_config_default_agent_and_config_flag(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg_file = tmp / "custom.toml"
            cfg_file.write_text(
                '[grid]\nsession = "work"\nbadge_style = "ascii"\nrows = [["codex", "claude"]]\n',
                encoding="utf-8",
            )
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(mock.patch("panemog.adder.current_tab_info", return_value=None))
            stack.enter_context(mock.patch("panemog.adder.list_tabs", return_value=[]))
            stack.enter_context(mock.patch("panemog.adder.list_panes", return_value=[]))
            mock_new = stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_1"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            stack.enter_context(redirect_stdout(io.StringIO()))

            rc = main(["add", "--config", str(cfg_file)])

        self.assertEqual(rc, 0)
        mock_new.assert_called_once_with(
            "work",
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "codex",
                "--slot",
                "1",
                "--cwd",
                str(tmp.resolve()),
                "--config",
                str(cfg_file),
            ],
            cwd=str(tmp.resolve()),
            name="[CDX] ○ codex · 1",
            direction=None,
            floating=False,
        )
        self.assertEqual(mock_bal.call_args.args[0].config, str(cfg_file))

    def test_add_with_cwd_direction_and_top_level_flags(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            target = tmp / "proj"
            target.mkdir()
            stack.enter_context(
                mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0})
            )
            stack.enter_context(
                mock.patch("panemog.adder.list_panes", return_value=self.SAMPLE_PANES[:1])
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_5"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            stack.enter_context(redirect_stdout(io.StringIO()))

            rc = main(["-s", "alpha", "-C", str(target), "add", "claude", "-d", "down"])

        expected_cwd = str(target.resolve())
        self.assertEqual(rc, 0)
        mock_new.assert_called_once_with(
            "alpha",
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "2",
                "--cwd",
                expected_cwd,
            ],
            cwd=expected_cwd,
            name="○ claude · 2",
            direction="down",
            floating=False,
        )
        self.assertEqual(mock_bal.call_args.args[0].session, "alpha")

    def test_add_floating_skips_balance(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(
                mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0})
            )
            stack.enter_context(
                mock.patch("panemog.adder.list_panes", return_value=self.SAMPLE_PANES[:4])
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_10"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["add", "claude", "-s", "panemog", "--floating"])

        self.assertEqual(rc, 0)
        self.assertIn("Added claude pane terminal_10 (floating)", buf.getvalue())
        self.assertTrue(mock_new.call_args.kwargs["floating"])
        mock_bal.assert_not_called()

    def test_add_no_balance_skips_balance(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(
                mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0})
            )
            stack.enter_context(
                mock.patch("panemog.adder.list_panes", return_value=self.SAMPLE_PANES[:2])
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_11"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            stack.enter_context(redirect_stdout(io.StringIO()))

            rc = main(["add", "codex", "-s", "panemog", "--no-balance"])

        self.assertEqual(rc, 0)
        self.assertFalse(mock_new.call_args.kwargs["floating"])
        mock_bal.assert_not_called()

    def test_add_dry_run_prints_command_without_running(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            target = tmp / "My Repo"
            target.mkdir()
            stack.enter_context(
                mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0})
            )
            stack.enter_context(
                mock.patch("panemog.adder.list_panes", return_value=self.SAMPLE_PANES[:3])
            )
            stack.enter_context(mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"))
            mock_new = stack.enter_context(mock.patch("panemog.adder.new_pane"))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance"))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(
                [
                    "add",
                    "claude",
                    "-s",
                    "work",
                    "-C",
                    str(target),
                    "-d",
                    "right",
                    "--dry-run",
                ]
            )

        self.assertEqual(rc, 0)
        mock_new.assert_not_called()
        mock_bal.assert_not_called()
        parsed = shlex.split(buf.getvalue().strip())
        self.assertEqual(
            parsed,
            [
                "/usr/bin/zellij",
                "--session",
                "work",
                "action",
                "new-pane",
                "--cwd",
                str(target.resolve()),
                "--name",
                "○ claude · 4",
                "--direction",
                "right",
                "--",
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "4",
                "--cwd",
                str(target.resolve()),
            ],
        )

    def test_add_dry_run_without_zellij_binary_falls_back_to_zellij(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(mock.patch("panemog.zellij.find_zellij", return_value=None))
            mock_new = stack.enter_context(mock.patch("panemog.adder.new_pane"))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance"))
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = cmd_add(
                argparse.Namespace(agent="agy", dry_run=True),
                panemog_bin="/usr/local/bin/mog",
                balance_fn=mock_bal,
            )

        self.assertEqual(rc, 0)
        mock_new.assert_not_called()
        mock_bal.assert_not_called()
        parsed = shlex.split(buf.getvalue().strip())
        self.assertEqual(parsed[0], "zellij")
        self.assertIn("--slot", parsed)
        self.assertEqual(parsed[parsed.index("--slot") + 1], "1")

    def test_add_new_pane_failure_skips_balance(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(mock.patch("panemog.adder.current_tab_info", return_value=None))
            stack.enter_context(mock.patch("panemog.adder.list_tabs", return_value=[]))
            stack.enter_context(mock.patch("panemog.adder.list_panes", return_value=[]))
            stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(False, "Session not found"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance"))
            err = io.StringIO()
            stack.enter_context(redirect_stderr(err))

            rc = main(["add", "claude", "-s", "missing"])

        self.assertEqual(rc, 1)
        mock_bal.assert_not_called()
        self.assertIn("Session not found", err.getvalue())

    def test_add_uses_zellij_session_env_and_tab_fallbacks(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack, extra={"ZELLIJ_SESSION_NAME": "live-sess"})
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(mock.patch("panemog.adder.current_tab_info", return_value=None))
            stack.enter_context(
                mock.patch(
                    "panemog.adder.list_tabs",
                    return_value=[{"position": 1, "active": True, "selectable_tiled_panes_count": 3}],
                )
            )
            stack.enter_context(mock.patch("panemog.adder.list_panes", return_value=[]))
            mock_new = stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_4"))
            )
            mock_bal = mock.MagicMock(return_value=0)
            stack.enter_context(redirect_stdout(io.StringIO()))

            rc = cmd_add(
                argparse.Namespace(agent=None),
                panemog_bin="/usr/local/bin/mog",
                balance_fn=mock_bal,
            )

        self.assertEqual(rc, 0)
        self.assertEqual(mock_new.call_args.args[0], "live-sess")
        self.assertEqual(mock_new.call_args.kwargs["name"], "○ agy · 4")
        mock_bal.assert_called_once()

    def test_add_end_to_end_with_cmd_balance(self) -> None:
        seven_panes = [
            {
                "id": i,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "is_focused": i == 0,
                "terminal_command": f"/usr/local/bin/mog _pane --agent agy --slot {i + 1}",
                "pane_x": (i % 4) * 50,
                "pane_y": (i // 4) * 40,
                "tab_id": 0,
            }
            for i in range(7)
        ]
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            stack.enter_context(mock.patch("panemog.adder.os.getcwd", return_value=str(tmp)))
            stack.enter_context(
                mock.patch("panemog.adder.current_tab_info", return_value={"tab_id": 0, "position": 0})
            )
            stack.enter_context(mock.patch("panemog.adder.list_panes", return_value=seven_panes[:6]))
            stack.enter_context(
                mock.patch("panemog.adder.new_pane", return_value=(True, "terminal_6"))
            )
            stack.enter_context(
                mock.patch("panemog.cli.check_zellij", return_value=("/usr/bin/zellij", "0.45.1"))
            )
            stack.enter_context(
                mock.patch("panemog.cli.current_tab_info", return_value={"tab_id": 0, "position": 0})
            )
            stack.enter_context(mock.patch("panemog.cli.list_panes", return_value=seven_panes))
            mock_override = stack.enter_context(
                mock.patch("panemog.cli.override_layout", return_value=(True, ""))
            )
            stack.enter_context(mock.patch("panemog.cli.close_pane"))
            stack.enter_context(mock.patch("panemog.cli.focus_pane_id"))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["add", "claude", "-s", "panemog"])

        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Added claude pane terminal_6 (slot 7)", out)
        self.assertIn("Balanced 7 panes -> 3 + 4", out)
        mock_override.assert_called_once()


if __name__ == "__main__":
    unittest.main()
