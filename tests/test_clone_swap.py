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

from panemog.cli import main
from panemog.clone_swap import cmd_clone, cmd_swap, resolve_source_pane
from panemog.state import load_pane_state, save_pane_state
from panemog.zellij import build_new_pane_cmd, new_pane


class ZellijNewPaneInPlaceTests(unittest.TestCase):
    def test_build_new_pane_cmd_preserves_defaults_and_adds_in_place_flags(self) -> None:
        base_cmd = build_new_pane_cmd(
            "panemog",
            ["/usr/local/bin/mog", "_pane", "--agent", "claude"],
            cwd="/tmp/proj",
            name="○ claude · 2",
            binary="/usr/bin/zellij",
        )
        self.assertNotIn("--in-place", base_cmd)
        self.assertNotIn("--close-replaced-pane", base_cmd)
        self.assertNotIn("--pane-id", base_cmd)

        swap_cmd = build_new_pane_cmd(
            "panemog",
            ["/usr/local/bin/mog", "_pane", "--agent", "claude"],
            cwd="/tmp/proj",
            name="○ claude · 2",
            in_place=True,
            close_replaced_pane=True,
            pane_id="terminal_3",
            binary="/usr/bin/zellij",
        )
        self.assertEqual(
            swap_cmd,
            [
                "/usr/bin/zellij",
                "--session",
                "panemog",
                "action",
                "new-pane",
                "--cwd",
                "/tmp/proj",
                "--name",
                "○ claude · 2",
                "--in-place",
                "--close-replaced-pane",
                "--pane-id",
                "terminal_3",
                "--",
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
            ],
        )

    def test_build_new_pane_cmd_pane_id_zero_and_blank(self) -> None:
        cmd_zero = build_new_pane_cmd("s", pane_id="0", binary="/usr/bin/zellij")
        self.assertEqual(cmd_zero[-2:], ["--pane-id", "0"])

        cmd_blank = build_new_pane_cmd("s", pane_id="   ", binary="/usr/bin/zellij")
        self.assertNotIn("--pane-id", cmd_blank)

    def test_new_pane_passes_in_place_flags_to_subprocess(self) -> None:
        proc = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="terminal_15\n",
            stderr="",
        )
        with (
            mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            mock.patch("panemog.zellij.subprocess.run", return_value=proc) as mock_run,
        ):
            ok, res = new_pane(
                "work",
                ["/usr/local/bin/mog", "_pane", "--agent", "codex", "--slot", "3"],
                cwd="/tmp/repo",
                name="○ codex · 3",
                in_place=True,
                close_replaced_pane=True,
                pane_id="terminal_3",
            )

        self.assertTrue(ok)
        self.assertEqual(res, "terminal_15")
        self.assertEqual(
            mock_run.call_args.args[0],
            [
                "/usr/bin/zellij",
                "--session",
                "work",
                "action",
                "new-pane",
                "--cwd",
                "/tmp/repo",
                "--name",
                "○ codex · 3",
                "--in-place",
                "--close-replaced-pane",
                "--pane-id",
                "terminal_3",
                "--",
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "codex",
                "--slot",
                "3",
            ],
        )


class ResolveSourcePaneTests(unittest.TestCase):
    def test_resolve_from_saved_state_takes_precedence_over_terminal_command(self) -> None:
        panes = [
            {
                "id": 3,
                "is_plugin": True,
                "is_focused": True,
                "terminal_command": "tab-bar",
            },
            {
                "id": 3,
                "is_plugin": False,
                "is_focused": False,
                "title": "pane title",
                "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 4 --cwd /tmp/from-cmd",
            },
        ]
        states = [
            {
                "pane_id": "3",
                "agent": "claude",
                "status": "idle",
                "cwd": "/tmp/from-state",
                "title": "state title",
            }
        ]

        res_num = resolve_source_pane("panemog", "3", panes=panes, states=states)
        res_term = resolve_source_pane("panemog", "terminal_3", panes=panes, states=states)

        for res in (res_num, res_term):
            self.assertIsNotNone(res)
            assert res is not None
            self.assertEqual(res["pane_id"], "3")
            self.assertEqual(res["term_id"], "terminal_3")
            self.assertEqual(res["agent"], "claude")
            self.assertEqual(res["cwd"], "/tmp/from-state")
            self.assertEqual(res["status"], "idle")
            self.assertEqual(res["title"], "state title")
            self.assertEqual(res["slot"], 4)
            self.assertFalse(res["pane"]["is_plugin"])

    def test_resolve_falls_back_to_terminal_command_with_spaces_in_cwd(self) -> None:
        panes = [
            {
                "id": 5,
                "is_plugin": False,
                "is_focused": True,
                "terminal_command": "/usr/local/bin/mog _pane --agent codex --slot 2 --cwd /tmp/My Repo",
            }
        ]
        res = resolve_source_pane("panemog", None, panes=panes, states=[])
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["pane_id"], "5")
        self.assertEqual(res["term_id"], "terminal_5")
        self.assertEqual(res["agent"], "codex")
        self.assertEqual(res["cwd"], "/tmp/My Repo")
        self.assertEqual(res["slot"], 2)
        self.assertEqual(res["status"], "")

    def test_resolve_defaults_to_agy_and_getcwd_when_untracked_shell(self) -> None:
        panes = [
            {"id": 1, "is_plugin": True, "is_focused": True},
            {"id": 2, "is_plugin": False, "is_suppressed": True, "is_focused": True},
            {"id": 7, "is_plugin": False, "is_focused": True, "terminal_command": None},
        ]
        with mock.patch("panemog.clone_swap.os.getcwd", return_value="/tmp/fallback-cwd"):
            res = resolve_source_pane("panemog", None, panes=panes, states={})

        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["pane_id"], "7")
        self.assertEqual(res["agent"], "agy")
        self.assertEqual(res["cwd"], "/tmp/fallback-cwd")
        self.assertIsNone(res["slot"])

    def test_resolve_reads_from_list_panes_and_isolated_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            panes = [
                {
                    "id": "terminal_4",
                    "is_plugin": False,
                    "is_focused": True,
                    "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 3",
                }
            ]
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.clone_swap.list_panes", return_value=panes),
            ):
                save_pane_state(
                    "work",
                    "4",
                    {
                        "pane_id": "4",
                        "agent": "claude",
                        "status": "working",
                        "cwd": "/tmp/live-cwd",
                    },
                )
                res = resolve_source_pane("work", None)

        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res["pane_id"], "4")
        self.assertEqual(res["term_id"], "terminal_4")
        self.assertEqual(res["agent"], "claude")
        self.assertEqual(res["cwd"], "/tmp/live-cwd")
        self.assertEqual(res["status"], "working")

    def test_resolve_returns_none_when_missing_or_unfocused(self) -> None:
        panes = [{"id": 1, "is_plugin": False, "is_focused": False}]
        self.assertIsNone(resolve_source_pane("s", None, panes=panes, states=[]))
        self.assertIsNone(resolve_source_pane("s", "99", panes=panes, states=[]))
        self.assertIsNone(resolve_source_pane("s", None, panes=[], states=[]))


class CloneSwapTestBase(unittest.TestCase):
    def _isolated_env(
        self, stack: ExitStack, extra: dict[str, str] | None = None
    ) -> Path:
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


class CloneTests(CloneSwapTestBase):
    SAMPLE_PANES = [
        {
            "id": 0,
            "is_plugin": False,
            "is_floating": False,
            "is_suppressed": False,
            "is_focused": False,
            "tab_id": 0,
            "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 1 --cwd /tmp/proj-a",
        },
        {
            "id": 1,
            "is_plugin": False,
            "is_floating": False,
            "is_suppressed": False,
            "is_focused": True,
            "tab_id": 0,
            "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 2 --cwd /tmp/proj-b",
        },
        # Floating, plugin, and other-tab panes do not increment tiled slot count.
        {
            "id": 2,
            "is_plugin": False,
            "is_floating": True,
            "is_suppressed": False,
            "is_focused": False,
            "tab_id": 0,
        },
        {
            "id": 3,
            "is_plugin": True,
            "is_floating": False,
            "is_suppressed": False,
            "is_focused": False,
            "tab_id": 0,
        },
        {
            "id": 4,
            "is_plugin": False,
            "is_floating": False,
            "is_suppressed": False,
            "is_focused": False,
            "tab_id": 1,
        },
    ]

    def test_clone_same_agent_from_focused_pane_auto_balances(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self.SAMPLE_PANES)
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_9"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["clone", "-s", "panemog"])

        self.assertEqual(rc, 0)
        self.assertIn("Cloned pane 1 -> agy pane terminal_9 (slot 3) in /tmp/proj-b", buf.getvalue())
        mock_new.assert_called_once_with(
            "panemog",
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "agy",
                "--slot",
                "3",
                "--cwd",
                "/tmp/proj-b",
            ],
            cwd="/tmp/proj-b",
            name="○ agy · 3",
            floating=False,
        )
        mock_bal.assert_called_once()
        bal_args = mock_bal.call_args.args[0]
        self.assertEqual(bal_args.session, "panemog")
        self.assertFalse(bal_args.dry_run)

    def test_clone_different_agent_with_target_pane_and_config(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg_file = tmp / "custom.toml"
            cfg_file.write_text(
                '[grid]\nsession = "work"\nbadge_style = "ascii"\n',
                encoding="utf-8",
            )
            save_pane_state(
                "work",
                "0",
                {"pane_id": "0", "agent": "agy", "status": "working", "cwd": "/tmp/state-cwd"},
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self.SAMPLE_PANES)
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_10"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            stack.enter_context(redirect_stdout(io.StringIO()))

            rc = main(["clone", "claude", "-p", "0", "--config", str(cfg_file)])

        self.assertEqual(rc, 0)
        mock_new.assert_called_once_with(
            "work",
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "3",
                "--cwd",
                "/tmp/state-cwd",
                "--config",
                str(cfg_file),
            ],
            cwd="/tmp/state-cwd",
            name="[CC] ○ claude · 3",
            floating=False,
        )
        self.assertEqual(mock_bal.call_args.args[0].config, str(cfg_file))

    def test_clone_floating_and_no_balance_skip_balance(self) -> None:
        for extra_flags, expect_floating in [(["--floating"], True), (["--no-balance"], False)]:
            with self.subTest(flags=extra_flags), ExitStack() as stack:
                self._isolated_env(stack)
                stack.enter_context(
                    mock.patch("panemog.clone_swap.list_panes", return_value=self.SAMPLE_PANES)
                )
                mock_new = stack.enter_context(
                    mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_11"))
                )
                mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
                stack.enter_context(
                    mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
                )
                stack.enter_context(redirect_stdout(io.StringIO()))

                rc = main(["clone", "codex", "-s", "panemog", *extra_flags])

                self.assertEqual(rc, 0)
                self.assertEqual(mock_new.call_args.kwargs["floating"], expect_floating)
                mock_bal.assert_not_called()

    def test_clone_dry_run_prints_command_without_running_or_balancing(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self.SAMPLE_PANES)
            )
            stack.enter_context(mock.patch("panemog.zellij.find_zellij", return_value=None))
            mock_new = stack.enter_context(mock.patch("panemog.clone_swap.new_pane"))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance"))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["clone", "claude", "-s", "alpha", "-p", "terminal_1", "--dry-run"])

        self.assertEqual(rc, 0)
        mock_new.assert_not_called()
        mock_bal.assert_not_called()
        parsed = shlex.split(buf.getvalue().strip())
        self.assertEqual(
            parsed,
            [
                "zellij",
                "--session",
                "alpha",
                "action",
                "new-pane",
                "--cwd",
                "/tmp/proj-b",
                "--name",
                "○ claude · 3",
                "--",
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "3",
                "--cwd",
                "/tmp/proj-b",
            ],
        )

    def test_clone_failure_returns_nonzero_and_skips_balance(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self.SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(False, "session missing"))
            )
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance"))
            err = io.StringIO()
            stack.enter_context(redirect_stderr(err))

            rc = cmd_clone(
                argparse.Namespace(agent="claude", session="missing"),
                panemog_bin="/usr/local/bin/mog",
                balance_fn=mock_bal,
            )

        self.assertEqual(rc, 1)
        mock_bal.assert_not_called()
        self.assertIn("session missing", err.getvalue())

    def test_clone_missing_source_pane_returns_error(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(mock.patch("panemog.clone_swap.list_panes", return_value=[]))
            err = io.StringIO()
            stack.enter_context(redirect_stderr(err))
            rc = main(["clone", "-s", "panemog", "-p", "99"])

        self.assertEqual(rc, 1)
        self.assertIn("99", err.getvalue())

    def test_clone_end_to_end_with_cmd_balance(self) -> None:
        panes_before = [
            {
                "id": i,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "is_focused": i == 0,
                "terminal_command": f"/usr/local/bin/mog _pane --agent agy --slot {i + 1} --cwd /tmp/proj",
                "pane_x": (i % 3) * 50,
                "pane_y": (i // 3) * 40,
                "tab_id": 0,
            }
            for i in range(4)
        ]
        panes_after = panes_before + [
            {
                "id": 4,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "is_focused": True,
                "terminal_command": "/usr/local/bin/mog _pane --agent claude --slot 5 --cwd /tmp/proj",
                "pane_x": 150,
                "pane_y": 40,
                "tab_id": 0,
            }
        ]
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=panes_before)
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_4"))
            )
            stack.enter_context(
                mock.patch("panemog.cli.check_zellij", return_value=("/usr/bin/zellij", "0.45.1"))
            )
            stack.enter_context(
                mock.patch("panemog.cli.current_tab_info", return_value={"tab_id": 0, "position": 0})
            )
            stack.enter_context(mock.patch("panemog.cli.list_panes", return_value=panes_after))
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

            rc = main(["clone", "claude", "-s", "panemog"])

        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Cloned pane 0 -> claude pane terminal_4 (slot 5) in /tmp/proj", out)
        self.assertIn("Balanced 5 panes -> 2 + 3", out)
        mock_override.assert_called_once()


class SwapTests(CloneSwapTestBase):
    def _sample_panes(self) -> list[dict[str, object]]:
        return [
            {
                "id": 3,
                "is_plugin": False,
                "is_focused": True,
                "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 4 --cwd /tmp/swap-repo",
            }
        ]

    def test_swap_refuses_working_and_waiting_without_force(self) -> None:
        for busy_status in ("working", "waiting"):
            with self.subTest(status=busy_status), ExitStack() as stack:
                self._isolated_env(stack)
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "agent": "agy",
                        "status": busy_status,
                        "cwd": "/tmp/swap-repo",
                    },
                )
                stack.enter_context(
                    mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
                )
                mock_new = stack.enter_context(mock.patch("panemog.clone_swap.new_pane"))
                err = io.StringIO()
                stack.enter_context(redirect_stderr(err))

                rc = main(["swap", "claude", "-s", "panemog"])

                self.assertEqual(rc, 2)
                mock_new.assert_not_called()
                self.assertIn(busy_status, err.getvalue())
                self.assertIn("--force", err.getvalue())
                self.assertEqual(load_pane_state("panemog", "3")["status"], busy_status)

    def test_swap_dry_run_allows_working_pane_without_mutating(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            save_pane_state(
                "panemog",
                "3",
                {
                    "pane_id": "3",
                    "agent": "agy",
                    "status": "working",
                    "cwd": "/tmp/swap-repo",
                },
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
            )
            stack.enter_context(
                mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij")
            )
            mock_new = stack.enter_context(mock.patch("panemog.clone_swap.new_pane"))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["swap", "claude", "-s", "panemog", "--dry-run"])

            self.assertEqual(rc, 0)
            mock_new.assert_not_called()
            self.assertEqual(load_pane_state("panemog", "3")["status"], "working")
        parsed = shlex.split(buf.getvalue().strip())
        self.assertEqual(
            parsed,
            [
                "/usr/bin/zellij",
                "--session",
                "panemog",
                "action",
                "new-pane",
                "--cwd",
                "/tmp/swap-repo",
                "--name",
                "○ claude · 4",
                "--in-place",
                "--close-replaced-pane",
                "--pane-id",
                "terminal_3",
                "--",
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "4",
                "--cwd",
                "/tmp/swap-repo",
            ],
        )

    def test_swap_working_pane_succeeds_with_force_and_clears_old_state(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            save_pane_state(
                "panemog",
                "3",
                {
                    "pane_id": "3",
                    "agent": "agy",
                    "status": "working",
                    "cwd": "/tmp/swap-repo",
                },
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_12"))
            )
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["swap", "claude", "-s", "panemog", "--force"])

            self.assertEqual(rc, 0)
            self.assertIn("Swapped pane 3 (agy -> claude) -> terminal_12", buf.getvalue())
            self.assertEqual(load_pane_state("panemog", "3"), {})
        mock_new.assert_called_once_with(
            "panemog",
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "4",
                "--cwd",
                "/tmp/swap-repo",
            ],
            cwd="/tmp/swap-repo",
            name="○ claude · 4",
            in_place=True,
            close_replaced_pane=True,
            pane_id="terminal_3",
        )

    def test_swap_idle_pane_clears_terminal_prefixed_state_and_preserves_failure_state(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            save_pane_state(
                "work",
                "terminal_3",
                {
                    "pane_id": "terminal_3",
                    "agent": "agy",
                    "status": "idle",
                    "cwd": "/tmp/work-repo",
                },
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(False, "boom"))
            )
            err = io.StringIO()
            stack.enter_context(redirect_stderr(err))

            rc_fail = main(["-s", "work", "swap", "codex", "-p", "3"])
            self.assertEqual(rc_fail, 1)
            self.assertIn("boom", err.getvalue())
            # State must remain intact when swap fails.
            self.assertEqual(load_pane_state("work", "terminal_3")["agent"], "agy")

            stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_18"))
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            rc_ok = main(["-s", "work", "swap", "codex", "-p", "terminal_3"])

            self.assertEqual(rc_ok, 0)
            self.assertEqual(load_pane_state("work", "terminal_3"), {})

    def test_swap_interactive_chooser_picks_numbered_agent(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            save_pane_state(
                "panemog",
                "3",
                {"pane_id": "3", "agent": "agy", "status": "idle", "cwd": "/tmp/swap-repo"},
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_19"))
            )
            fake_stdin = io.StringIO("2\n")
            stack.enter_context(mock.patch("panemog.clone_swap.sys.stdin", fake_stdin))
            stack.enter_context(mock.patch.object(fake_stdin, "isatty", return_value=True))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["swap", "-s", "panemog"])

            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("1: agy  2: claude  3: codex", out)
            self.assertEqual(load_pane_state("panemog", "3"), {})
        self.assertEqual(
            mock_new.call_args.args[1],
            [
                "/usr/local/bin/mog",
                "_pane",
                "--agent",
                "claude",
                "--slot",
                "4",
                "--cwd",
                "/tmp/swap-repo",
            ],
        )

    def test_swap_interactive_chooser_invalid_and_non_tty_errors(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
            )
            mock_new = stack.enter_context(mock.patch("panemog.clone_swap.new_pane"))

            # Non-TTY without agent -> exit code 2
            fake_non_tty = io.StringIO("")
            stack.enter_context(mock.patch("panemog.clone_swap.sys.stdin", fake_non_tty))
            stack.enter_context(mock.patch.object(fake_non_tty, "isatty", return_value=False))
            err = io.StringIO()
            stack.enter_context(redirect_stderr(err))
            rc_nontty = cmd_swap(
                argparse.Namespace(session="panemog"),
                panemog_bin="/usr/local/bin/mog",
            )
            self.assertEqual(rc_nontty, 2)
            self.assertIn("agent argument is required", err.getvalue())

            # Interactive TTY with out-of-range selection -> exit code 2
            fake_tty = io.StringIO("99\n")
            stack.enter_context(mock.patch("panemog.clone_swap.sys.stdin", fake_tty))
            stack.enter_context(mock.patch.object(fake_tty, "isatty", return_value=True))
            stack.enter_context(redirect_stdout(io.StringIO()))
            err2 = io.StringIO()
            stack.enter_context(redirect_stderr(err2))
            rc_bad = cmd_swap(
                argparse.Namespace(session="panemog"),
                panemog_bin="/usr/local/bin/mog",
            )
            self.assertEqual(rc_bad, 2)
            self.assertIn("Invalid selection", err2.getvalue())

            # Interactive TTY with empty input / EOF -> cancelled (exit code 1)
            fake_eof = io.StringIO("")
            stack.enter_context(mock.patch("panemog.clone_swap.sys.stdin", fake_eof))
            stack.enter_context(mock.patch.object(fake_eof, "isatty", return_value=True))
            stack.enter_context(redirect_stdout(io.StringIO()))
            err3 = io.StringIO()
            stack.enter_context(redirect_stderr(err3))
            rc_eof = cmd_swap(
                argparse.Namespace(session="panemog"),
                panemog_bin="/usr/local/bin/mog",
            )
            self.assertEqual(rc_eof, 1)
            self.assertIn("cancelled", err3.getvalue().lower())
            mock_new.assert_not_called()

    def test_swap_interactive_custom_config_agent_by_name(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg_file = tmp / "custom.toml"
            cfg_file.write_text(
                '[grid]\nsession = "work"\n'
                '[agents.gemini]\ncommand = ["gemini"]\nlabel = "gemini"\n',
                encoding="utf-8",
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.list_panes", return_value=self._sample_panes())
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.clone_swap.new_pane", return_value=(True, "terminal_22"))
            )
            fake_tty = io.StringIO("gemini\n")
            stack.enter_context(mock.patch("panemog.clone_swap.sys.stdin", fake_tty))
            stack.enter_context(mock.patch.object(fake_tty, "isatty", return_value=True))
            stack.enter_context(
                mock.patch("panemog.cli._resolve_panemog_bin", return_value="/usr/local/bin/mog")
            )
            buf = io.StringIO()
            stack.enter_context(redirect_stdout(buf))

            rc = main(["swap", "--config", str(cfg_file)])

        self.assertEqual(rc, 0)
        self.assertIn("7: gemini", buf.getvalue())
        self.assertIn("--agent", mock_new.call_args.args[1])
        self.assertEqual(
            mock_new.call_args.args[1][mock_new.call_args.args[1].index("--agent") + 1],
            "gemini",
        )
        self.assertIn("--config", mock_new.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
