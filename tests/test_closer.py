import argparse
import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.closer import (
    _read_single_key,
    cmd_close,
    execute_close,
    resolve_close_targets,
    run_close_picker,
)
from panemog.config import load_config
from panemog.state import load_pane_state, save_pane_state


def _isolated_env(stack: ExitStack, extra: dict[str, str] | None = None) -> Path:
    tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    env = {
        "PANEMOG_STATE_DIR": str(tmp / "state"),
        "PANEMOG_CONFIG": str(tmp / "nonexistent.toml"),
        "ZELLIJ_SESSION_NAME": "",
        "ZELLIJ_PANE_ID": "",
    }
    if extra:
        env.update(extra)
    stack.enter_context(mock.patch.dict(os.environ, env, clear=False))
    return tmp


class ResolveCloseTargetsTests(unittest.TestCase):
    SAMPLE_PANES = [
        {"id": 0, "is_plugin": True, "is_floating": False, "is_suppressed": False, "title": "tab-bar"},
        {"id": 0, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🔵 ○ new session"},
        {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟠 ● bambu slicer"},
        {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": True, "title": "🟠 ✓ bambu auth"},
        {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟢 ! approve deploy"},
        {"id": 4, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🔵 ○ new session"},
        {"id": 5, "is_plugin": False, "is_floating": False, "is_suppressed": True, "is_focused": False, "title": "hidden pane"},
        {"id": 6, "is_plugin": False, "is_floating": True, "is_suppressed": False, "is_focused": False, "title": "floating bambu scratch"},
        {"id": 99, "is_plugin": False, "is_floating": True, "is_suppressed": False, "is_focused": False, "title": "mog close"},
    ]

    SAMPLE_STATES = [
        {"pane_id": "0", "agent": "agy", "status": "fresh", "title": "new session"},
        {"pane_id": "1", "agent": "claude", "status": "working", "title": "bambu slicer"},
        {"pane_id": "terminal_2", "agent": "claude", "status": "idle", "title": "bambu auth"},
        {"pane_id": "3", "agent": "codex", "status": "waiting", "title": "approve deploy"},
        {"pane_id": "4", "agent": "agy", "status": "fresh", "title": "new session"},
        {"pane_id": "6", "agent": "agy", "status": "fresh", "title": "floating scratch"},
    ]

    def test_fresh_only_matches_non_floating_fresh_panes(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack, {"ZELLIJ_PANE_ID": "99"})
            to_close, blocked = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, fresh_only=True
            )
        self.assertEqual([r["pane_id"] for r in to_close], ["0", "4"])
        self.assertEqual([r["term_id"] for r in to_close], ["terminal_0", "terminal_4"])
        self.assertEqual(blocked, [])

    def test_target_id_and_terminal_n_and_id_priority_over_title(self) -> None:
        panes = [
            {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "step 3 refactor"},
            {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "other task"},
            {"id": 6, "is_plugin": False, "is_floating": True, "is_suppressed": False, "title": "floating pane"},
        ]
        states = [
            {"pane_id": "1", "agent": "agy", "status": "idle", "title": "step 3 refactor"},
            {"pane_id": "3", "agent": "claude", "status": "idle", "title": "other task"},
        ]
        with ExitStack() as stack:
            _isolated_env(stack)
            # Exact ID 3 takes priority over title substring "step 3".
            to_close, blocked = resolve_close_targets(panes, states, target="3")
            self.assertEqual([r["pane_id"] for r in to_close], ["3"])
            self.assertEqual(blocked, [])

            # terminal_N form works too, including zero and floating explicit ID.
            t_zero, _ = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, target="terminal_0"
            )
            self.assertEqual([r["pane_id"] for r in t_zero], ["0"])

            t_float, _ = resolve_close_targets(panes, states, target="6")
            self.assertEqual([r["pane_id"] for r in t_float], ["6"])
            self.assertTrue(t_float[0]["is_floating"])

            # Suppressed pane cannot be targeted.
            t_sup, b_sup = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, target="5"
            )
            self.assertEqual((t_sup, b_sup), ([], []))

            # Fallback to title substring when numeric target is not a live pane ID.
            panes_404 = [
                {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "fix 404 handler"}
            ]
            t_404, _ = resolve_close_targets(panes_404, [], target="404")
            self.assertEqual([r["pane_id"] for r in t_404], ["1"])

            # Strict terminal_N does not fall back to title substring.
            t_term_miss, _ = resolve_close_targets(
                [{"id": 1, "is_plugin": False, "title": "terminal_99"}], [], target="terminal_99"
            )
            self.assertEqual(t_term_miss, [])

    def test_title_substring_case_insensitive_and_blocks_active_unless_force(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack, {"ZELLIJ_PANE_ID": "99"})
            to_close, blocked = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, target="BAMBU"
            )
        # Pane 1 (working) is blocked, pane 2 (idle) is closeable, floating pane 6 skipped.
        self.assertEqual([r["pane_id"] for r in to_close], ["2"])
        self.assertEqual([r["pane_id"] for r in blocked], ["1"])
        self.assertEqual(blocked[0]["status"], "working")

        with ExitStack() as stack:
            _isolated_env(stack, {"ZELLIJ_PANE_ID": "99"})
            to_close_f, blocked_f = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, target="bambu", force=True
            )
        self.assertEqual([r["pane_id"] for r in to_close_f], ["1", "2"])
        self.assertEqual(blocked_f, [])

    def test_waiting_status_is_blocked_unless_force(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            to_close, blocked = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, target="3"
            )
            self.assertEqual(to_close, [])
            self.assertEqual([r["pane_id"] for r in blocked], ["3"])

            to_close_f, blocked_f = resolve_close_targets(
                self.SAMPLE_PANES, self.SAMPLE_STATES, target="3", force=True
            )
            self.assertEqual([r["pane_id"] for r in to_close_f], ["3"])
            self.assertEqual(blocked_f, [])

    def test_ignores_floating_popup_self_on_title_search_and_current(self) -> None:
        panes = [
            {"id": 99, "is_plugin": False, "is_floating": True, "is_focused": True, "title": "mog close"},
            {"id": 2, "is_plugin": False, "is_floating": False, "is_focused": False, "title": "close old pr"},
        ]
        with ExitStack() as stack:
            _isolated_env(stack, {"ZELLIJ_PANE_ID": "terminal_99"})
            to_close, blocked = resolve_close_targets(panes, {}, target="close")
            self.assertEqual([r["pane_id"] for r in to_close], ["2"])
            self.assertEqual(blocked, [])

            cur_to_close, cur_blocked = resolve_close_targets(panes, {}, current=True)
            self.assertEqual((cur_to_close, cur_blocked), ([], []))

    def test_current_matches_focused_non_plugin_pane_and_dict_states(self) -> None:
        states_dict = {
            "2": {"status": "working", "agent": "claude", "title": "bambu auth"},
        }
        with ExitStack() as stack:
            _isolated_env(stack)
            to_close, blocked = resolve_close_targets(
                self.SAMPLE_PANES, states_dict, current=True
            )
            self.assertEqual(to_close, [])
            self.assertEqual([r["pane_id"] for r in blocked], ["2"])

            to_close_f, blocked_f = resolve_close_targets(
                self.SAMPLE_PANES, states_dict, current=True, force=True
            )
            self.assertEqual([r["pane_id"] for r in to_close_f], ["2"])
            self.assertEqual(blocked_f, [])

    def test_no_selector_returns_empty(self) -> None:
        self.assertEqual(resolve_close_targets(self.SAMPLE_PANES, self.SAMPLE_STATES), ([], []))


class ExecuteCloseTests(unittest.TestCase):
    def test_execute_close_deletes_state_and_rebalances_when_tiled_remain(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "0", {"pane_id": "0", "status": "fresh"})
            save_pane_state("panemog", "terminal_4", {"pane_id": "terminal_4", "status": "fresh"})
            save_pane_state("panemog", "2", {"pane_id": "2", "status": "idle"})

            remaining_panes = [
                {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
            ]
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=remaining_panes))
            mock_bal = mock.Mock(return_value=0)

            targets = [
                {"pane_id": "0", "term_id": "terminal_0", "status": "fresh", "agent": "agy", "title": "new session", "is_floating": False},
                {"pane_id": "4", "term_id": "terminal_4", "status": "fresh", "agent": "agy", "title": "new session", "is_floating": False},
            ]
            results = execute_close("panemog", targets, balance=True, balance_fn=mock_bal)

            self.assertEqual(len(results), 2)
            self.assertTrue(all(r["closed"] and r["ok"] for r in results))
            self.assertEqual(
                [c.args for c in mock_close.call_args_list],
                [("panemog", "terminal_0"), ("panemog", "terminal_4")],
            )
            self.assertEqual(load_pane_state("panemog", "0"), {})
            self.assertEqual(load_pane_state("panemog", "terminal_4"), {})
            self.assertEqual(load_pane_state("panemog", "2"), {"pane_id": "2", "status": "idle"})
            mock_bal.assert_called_once()
            bal_args = mock_bal.call_args.args[0]
            self.assertIsInstance(bal_args, argparse.Namespace)
            self.assertEqual(bal_args.session, "panemog")

    def test_execute_close_skips_balance_when_no_tiled_remain_or_floating_only_or_no_balance(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            # Case 1: last tiled pane closed -> no remaining tiled panes (even if list_panes returns static list).
            stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", side_effect=RuntimeError("no zellij")))
            stack.enter_context(
                mock.patch(
                    "panemog.closer.list_panes",
                    return_value=[{"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False}],
                )
            )
            mock_bal = mock.Mock()
            execute_close("panemog", [{"id": 1, "is_floating": False}], balance=True, balance_fn=mock_bal)
            mock_bal.assert_not_called()

        with ExitStack() as stack:
            _isolated_env(stack)
            # Case 2: only floating pane closed -> skip balance even when tiled panes remain.
            stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            stack.enter_context(
                mock.patch(
                    "panemog.closer.list_panes",
                    return_value=[{"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False}],
                )
            )
            mock_bal = mock.Mock()
            execute_close("panemog", [{"id": 6, "is_floating": True}], balance=True, balance_fn=mock_bal)
            mock_bal.assert_not_called()

        with ExitStack() as stack:
            _isolated_env(stack)
            # Case 3: balance=False -> skip balance.
            stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_list = stack.enter_context(mock.patch("panemog.closer.list_panes"))
            mock_bal = mock.Mock()
            execute_close("panemog", [{"id": 1, "is_floating": False}], balance=False, balance_fn=mock_bal)
            mock_bal.assert_not_called()
            mock_list.assert_not_called()

    def test_execute_close_dry_run_and_close_failure(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "1", {"pane_id": "1", "status": "idle"})
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=False))
            mock_del = stack.enter_context(mock.patch("panemog.closer.delete_pane_state"))
            mock_bal = mock.Mock()

            dry_res = execute_close("panemog", [{"id": 1, "is_floating": False}], dry_run=True, balance_fn=mock_bal)
            self.assertEqual(len(dry_res), 1)
            self.assertFalse(dry_res[0]["closed"])
            self.assertTrue(dry_res[0]["ok"])
            mock_close.assert_not_called()
            mock_del.assert_not_called()
            mock_bal.assert_not_called()

            fail_res = execute_close("panemog", [{"id": 1, "is_floating": False}], dry_run=False, balance_fn=mock_bal)
            self.assertFalse(fail_res[0]["closed"])
            self.assertFalse(fail_res[0]["ok"])
            mock_del.assert_not_called()
            mock_bal.assert_not_called()


class CloseCliTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_floating": False, "is_suppressed": False, "title": "compact-bar"},
        {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🔵 ○ new session", "tab_id": 0},
        {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟠 ○ new session", "tab_id": 0},
        {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": True, "title": "🟠 ✓ bambu auth", "tab_id": 0},
        {"id": 4, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟠 ✓ bambu ui", "tab_id": 0},
        {"id": 5, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟢 ● fix tests", "tab_id": 0},
        {"id": 6, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🔵 ! approve deploy", "tab_id": 0},
    ]

    def _seed(self) -> None:
        save_pane_state("panemog", "1", {"pane_id": "1", "agent": "agy", "status": "fresh", "title": "new session"})
        save_pane_state("panemog", "2", {"pane_id": "2", "agent": "claude", "status": "fresh", "title": "new session"})
        save_pane_state("panemog", "3", {"pane_id": "3", "agent": "claude", "status": "idle", "title": "bambu auth"})
        save_pane_state("panemog", "4", {"pane_id": "4", "agent": "claude", "status": "idle", "title": "bambu ui"})
        save_pane_state("panemog", "5", {"pane_id": "5", "agent": "codex", "status": "working", "title": "fix tests"})
        save_pane_state("panemog", "6", {"pane_id": "6", "agent": "agy", "status": "waiting", "title": "approve deploy"})

    def test_cli_fresh_sweep_no_yes_needed_and_triggers_balance(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            out = io.StringIO()
            stack.enter_context(redirect_stdout(out))

            rc = main(["close", "--fresh", "-s", "panemog"])

        self.assertEqual(rc, 0)
        self.assertEqual(
            [c.args for c in mock_close.call_args_list],
            [("panemog", "terminal_1"), ("panemog", "terminal_2")],
        )
        mock_bal.assert_called_once()
        self.assertIn("Closed 2 panes and rebalanced", out.getvalue())

    def test_cli_fresh_sweep_empty_returns_zero(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "3", {"pane_id": "3", "agent": "claude", "status": "idle", "title": "bambu auth"})
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=[self.PANES[3]]))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane"))
            out = io.StringIO()
            stack.enter_context(redirect_stdout(out))

            rc = main(["close", "--fresh", "-s", "panemog"])

        self.assertEqual(rc, 0)
        self.assertIn("No fresh panes to close", out.getvalue())
        mock_close.assert_not_called()

    def test_cli_target_by_id_and_current_and_no_balance(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))
            out = io.StringIO()
            stack.enter_context(redirect_stdout(out))

            rc = main(["close", "3", "--no-balance", "-s", "panemog"])
            self.assertEqual(rc, 0)
            mock_close.assert_called_once_with("panemog", "terminal_3")
            mock_bal.assert_not_called()
            self.assertEqual(load_pane_state("panemog", "3"), {})

            mock_close.reset_mock()
            rc_cur = main(["close", "--current", "-s", "panemog"])
            self.assertEqual(rc_cur, 0)
            mock_close.assert_called_once_with("panemog", "terminal_3")
            mock_bal.assert_called_once()

    def test_cli_active_working_waiting_guard_unless_force(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))

            err = io.StringIO()
            with redirect_stderr(err):
                rc_block = main(["close", "5", "-s", "panemog"])
            self.assertEqual(rc_block, 1)
            self.assertIn("--force", err.getvalue())
            self.assertIn("working", err.getvalue())
            mock_close.assert_not_called()

            err_wait = io.StringIO()
            with redirect_stderr(err_wait):
                rc_wait = main(["close", "6", "-s", "panemog"])
            self.assertEqual(rc_wait, 1)
            self.assertIn("waiting", err_wait.getvalue())
            mock_close.assert_not_called()

            with redirect_stdout(io.StringIO()):
                rc_force = main(["close", "5", "--force", "-s", "panemog"])
            self.assertEqual(rc_force, 0)
            mock_close.assert_called_once_with("panemog", "terminal_5")
            mock_bal.assert_called_once()

    def test_cli_multi_pane_yes_guard_and_dry_run_and_json(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))

            # Matching 2 idle panes ("bambu") requires --yes unless --dry-run.
            err = io.StringIO()
            with redirect_stderr(err):
                rc_guard = main(["close", "bambu", "-s", "panemog"])
            self.assertEqual(rc_guard, 2)
            self.assertIn("--yes", err.getvalue())
            mock_close.assert_not_called()

            # --dry-run succeeds without --yes and performs no actions.
            out_dry = io.StringIO()
            with redirect_stdout(out_dry):
                rc_dry = main(["close", "bambu", "--dry-run", "-s", "panemog"])
            self.assertEqual(rc_dry, 0)
            self.assertIn("[dry-run] Would close 2 panes", out_dry.getvalue())
            mock_close.assert_not_called()
            mock_bal.assert_not_called()

            # --dry-run --json returns structured preview.
            out_dry_json = io.StringIO()
            with redirect_stdout(out_dry_json):
                rc_dry_j = main(["close", "bambu", "--dry-run", "--json", "-s", "panemog"])
            self.assertEqual(rc_dry_j, 0)
            payload_dry = json.loads(out_dry_json.getvalue())
            self.assertTrue(payload_dry["dry_run"])
            self.assertFalse(payload_dry["balanced"])
            self.assertEqual([p["pane_id"] for p in payload_dry["closed"]], ["terminal_3", "terminal_4"])
            self.assertTrue(all(not p["closed"] and p["ok"] for p in payload_dry["closed"]))

            # --yes --json executes close + rebalance.
            out_yes_json = io.StringIO()
            with redirect_stdout(out_yes_json):
                rc_yes = main(["close", "bambu", "--yes", "--json", "-s", "panemog"])
            self.assertEqual(rc_yes, 0)
            payload_yes = json.loads(out_yes_json.getvalue())
            self.assertFalse(payload_yes["dry_run"])
            self.assertTrue(payload_yes["balanced"])
            self.assertEqual([p["pane_id"] for p in payload_yes["closed"]], ["terminal_3", "terminal_4"])
            self.assertTrue(all(p["closed"] and p["ok"] for p in payload_yes["closed"]))
            mock_bal.assert_called_once()

    def test_cli_top_level_flags_and_no_args_tty_vs_nontty(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))

            # Top-level -s and --fresh are preserved (not clobbered by subparser).
            with redirect_stdout(io.StringIO()):
                rc_top = main(["-s", "panemog", "--fresh", "close"])
            self.assertEqual(rc_top, 0)
            self.assertEqual(mock_close.call_count, 2)

            # Non-TTY without target -> exit 2.
            err = io.StringIO()
            with (
                mock.patch("sys.stdin.isatty", return_value=False),
                mock.patch("sys.stdout.isatty", return_value=False),
                redirect_stderr(err),
            ):
                rc_nontty = main(["close", "-s", "panemog"])
            self.assertEqual(rc_nontty, 2)
            self.assertIn("target", err.getvalue())

            # Interactive TTY without target -> launches run_close_picker.
            mock_picker = stack.enter_context(
                mock.patch("panemog.closer.run_close_picker", return_value=0)
            )
            with (
                mock.patch("sys.stdin.isatty", return_value=True),
                mock.patch("sys.stdout.isatty", return_value=True),
            ):
                rc_tty = main(["close", "-s", "panemog"])
            self.assertEqual(rc_tty, 0)
            mock_picker.assert_called_once()

            # Conflicting selectors -> exit 2.
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(["close", "--fresh", "--current"]), 2)
                self.assertEqual(main(["close", "--fresh", "3"]), 2)

    def test_cli_mixed_blocked_and_idle_plus_error_paths(self) -> None:
        panes = [
            {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "api idle", "tab_id": 0},
            {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "api busy", "tab_id": 0},
            {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "other", "tab_id": 0},
        ]
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "1", {"pane_id": "1", "agent": "agy", "status": "idle", "title": "api idle"})
            save_pane_state("panemog", "2", {"pane_id": "2", "agent": "claude", "status": "working", "title": "api busy"})
            save_pane_state("panemog", "3", {"pane_id": "3", "agent": "codex", "status": "idle", "title": "other"})

            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=panes))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = stack.enter_context(mock.patch("panemog.cli._cmd_balance", return_value=0))

            # Dry-run shows both would-close and blocked.
            out_dry = io.StringIO()
            with redirect_stdout(out_dry):
                rc_dry = main(["close", "api", "--dry-run", "-s", "panemog"])
            self.assertEqual(rc_dry, 0)
            self.assertIn("Would close 1 pane", out_dry.getvalue())
            self.assertIn("Blocked 1 active pane", out_dry.getvalue())

            # Partial close: closes idle pane 1, skips & warns on working pane 2, returns 1.
            out_part = io.StringIO()
            err_part = io.StringIO()
            with redirect_stdout(out_part), redirect_stderr(err_part):
                rc_part = main(["close", "api", "-s", "panemog"])
            self.assertEqual(rc_part, 1)
            mock_close.assert_called_once_with("panemog", "terminal_1")
            mock_bal.assert_called_once()
            self.assertIn("Closed 1 pane and rebalanced: terminal_1", out_part.getvalue())
            self.assertIn("Skipped active pane(s)", err_part.getvalue())

            # Not found returns 1 (plain and JSON).
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(["close", "nonexistent", "-s", "panemog"]), 1)
            out_miss_json = io.StringIO()
            with redirect_stdout(out_miss_json):
                self.assertEqual(main(["close", "nonexistent", "--json", "-s", "panemog"]), 1)
            self.assertIn("error", json.loads(out_miss_json.getvalue()))

            # Direct cmd_close invocation defaults balance_fn to cli._cmd_balance.
            mock_close.reset_mock()
            mock_bal.reset_mock()
            with redirect_stdout(io.StringIO()):
                rc_direct = cmd_close(argparse.Namespace(target="3", session="panemog"))
            self.assertEqual(rc_direct, 0)
            mock_close.assert_called_once_with("panemog", "terminal_3")
            mock_bal.assert_called_once()

    def test_cli_runtime_errors_and_end_to_end_rebalance(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            with (
                mock.patch("panemog.closer.list_panes", side_effect=RuntimeError("zellij missing")),
                redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(main(["close", "1", "-s", "panemog"]), 1)
                self.assertIn("zellij missing", err.getvalue())

            out_j = io.StringIO()
            with (
                mock.patch("panemog.closer.list_panes", side_effect=RuntimeError("zellij missing")),
                redirect_stdout(out_j),
            ):
                self.assertEqual(main(["close", "1", "--json", "-s", "panemog"]), 1)
            self.assertEqual(json.loads(out_j.getvalue())["error"], "zellij missing")

        # End-to-end with real _cmd_balance (mocking zellij calls).
        panes_before = [
            {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "tab_id": 0, "pane_x": 0, "pane_y": 0, "terminal_command": "/usr/bin/mog _pane --agent agy --slot 1"},
            {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": True, "tab_id": 0, "pane_x": 100, "pane_y": 0, "terminal_command": "/usr/bin/mog _pane --agent claude --slot 2"},
            {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "tab_id": 0, "pane_x": 0, "pane_y": 40, "terminal_command": "/usr/bin/mog _pane --agent codex --slot 3"},
        ]
        panes_after = panes_before[1:]
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "1", {"pane_id": "1", "agent": "agy", "status": "fresh", "title": "new session"})
            stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            stack.enter_context(
                mock.patch("panemog.closer.list_panes", side_effect=[panes_before, panes_after])
            )
            stack.enter_context(mock.patch("panemog.cli.check_zellij", return_value=("/usr/bin/zellij", "0.43.0")))
            stack.enter_context(mock.patch("panemog.cli.current_tab_info", return_value={"tab_id": 0}))
            stack.enter_context(
                mock.patch("panemog.cli.list_panes", side_effect=[panes_after, panes_after])
            )
            mock_override = stack.enter_context(
                mock.patch("panemog.cli.override_layout", return_value=(True, ""))
            )
            stack.enter_context(mock.patch("panemog.cli.focus_pane_id", return_value=True))
            out = io.StringIO()
            stack.enter_context(redirect_stdout(out))

            rc = main(["close", "--fresh", "-s", "panemog"])

        self.assertEqual(rc, 0)
        mock_override.assert_called_once()
        self.assertIn("Balanced 2 panes -> 2", out.getvalue())
        self.assertIn("Closed 1 pane and rebalanced: terminal_1", out.getvalue())

    def test_execute_close_multi_tab_does_not_rebalance_empty_active_tab(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            panes = [
                {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 0},
                {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "tab_id": 1},
            ]
            stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value={"tab_id": 0}))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=panes))
            mock_bal = mock.Mock()

            execute_close("panemog", [{"id": 1, "is_floating": False}], balance=True, balance_fn=mock_bal)
            mock_bal.assert_not_called()


class ClosePickerTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_floating": False, "is_suppressed": False, "title": "tab-bar", "pane_x": 0, "pane_y": 0},
        {"id": 99, "is_plugin": False, "is_floating": True, "is_suppressed": False, "title": "mog close", "pane_x": 0, "pane_y": 0},
        {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟠 ● fix auth", "pane_x": 100, "pane_y": 0},
        {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🔵 ○ new session", "pane_x": 0, "pane_y": 0},
        {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": True, "title": "🟢 ✓ docs pr", "pane_x": 0, "pane_y": 40},
        {"id": 4, "is_plugin": False, "is_floating": False, "is_suppressed": False, "is_focused": False, "title": "🟠 ! approve bash", "pane_x": 100, "pane_y": 40},
    ]

    def _seed(self) -> None:
        save_pane_state("panemog", "1", {"pane_id": "1", "agent": "agy", "status": "fresh", "title": "new session"})
        save_pane_state("panemog", "2", {"pane_id": "2", "agent": "claude", "status": "working", "title": "fix auth"})
        save_pane_state("panemog", "3", {"pane_id": "3", "agent": "codex", "status": "idle", "title": "docs pr"})
        save_pane_state("panemog", "4", {"pane_id": "4", "agent": "claude", "status": "waiting", "title": "approve bash"})

    def test_picker_lists_tiled_panes_and_sweeps_fresh_on_f(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            cfg = load_config(Path("/nonexistent.toml"))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value=None))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = mock.Mock(return_value=0)
            out = io.StringIO()

            rc = run_close_picker(
                "panemog",
                cfg,
                balance_fn=mock_bal,
                read_key_fn=iter(["f"]).__next__,
                out=out,
            )

        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("[f] Sweep all fresh (○ new session) panes (1)", text)
        self.assertNotIn("mog close", text)
        self.assertNotIn("tab-bar", text)
        # Reading order: (y=0,x=0)->pane 1, (y=0,x=100)->pane 2, (y=40,x=0)->pane 3, (y=40,x=100)->pane 4
        self.assertIn("[1] ○ new session  (agy, fresh)", text)
        self.assertIn("[2] 🟠 ● fix auth  (working)", text)
        self.assertIn("[3] 🟢 ✓ docs pr  (idle)", text)
        self.assertIn("[4] 🟠 ! approve bash  (waiting)", text)
        mock_close.assert_called_once_with("panemog", "terminal_1")
        mock_bal.assert_called_once()

    def test_picker_number_key_idle_and_working_confirmation(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            self._seed()
            cfg = load_config(Path("/nonexistent.toml"))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=self.PANES))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value=None))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = mock.Mock(return_value=0)

            # Pressing '3' (idle pane 3) closes immediately without prompt.
            out_idle = io.StringIO()
            rc_idle = run_close_picker(
                "panemog", cfg, balance_fn=mock_bal, read_key_fn=iter(["3"]).__next__, out=out_idle
            )
            self.assertEqual(rc_idle, 0)
            mock_close.assert_called_once_with("panemog", "terminal_3")
            mock_bal.assert_called_once()

            # Pressing '2' (working pane 2) then 'n' skips; subsequent '4' (waiting) then 'y' closes pane 4.
            mock_close.reset_mock()
            mock_bal.reset_mock()
            out_conf = io.StringIO()
            rc_conf = run_close_picker(
                "panemog",
                cfg,
                balance_fn=mock_bal,
                read_key_fn=iter(["2", "n", "4", "y"]).__next__,
                out=out_conf,
            )
            self.assertEqual(rc_conf, 0)
            self.assertIn("is working. Close anyway? [y/N]", out_conf.getvalue())
            self.assertIn("is waiting. Close anyway? [y/N]", out_conf.getvalue())
            mock_close.assert_called_once_with("panemog", "terminal_4")
            mock_bal.assert_called_once()

    def test_picker_quit_esc_and_no_fresh_banner_when_none_fresh(self) -> None:
        non_fresh_panes = [p for p in self.PANES if p["id"] != 1]
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "2", {"pane_id": "2", "agent": "claude", "status": "working", "title": "fix auth"})
            cfg = load_config(Path("/nonexistent.toml"))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=non_fresh_panes))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value=None))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane"))

            for cancel_key in ("q", "\x1b"):
                out = io.StringIO()
                rc = run_close_picker(
                    "panemog",
                    cfg,
                    read_key_fn=iter([cancel_key]).__next__,
                    out=out,
                )
                self.assertEqual(rc, 0)
                self.assertNotIn("Sweep all fresh", out.getvalue())
                self.assertIn("Cancelled.", out.getvalue())
            mock_close.assert_not_called()

    def test_picker_reads_from_non_tty_stdin_and_tty_escape(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            with mock.patch("sys.stdin", io.StringIO("\n2\ny\n")):
                self.assertEqual(_read_single_key(), "2")
                self.assertEqual(_read_single_key(), "y")
                self.assertEqual(_read_single_key(), "")

            fake_stdin = mock.MagicMock()
            fake_stdin.isatty.return_value = True
            fake_stdin.fileno.return_value = 0
            with (
                mock.patch("sys.stdin", fake_stdin),
                mock.patch("panemog.closer.termios.tcgetattr", return_value=[0]),
                mock.patch("panemog.closer.termios.tcsetattr"),
                mock.patch("panemog.closer.tty.setcbreak"),
                mock.patch("panemog.closer.os.read", side_effect=[b"\x1b", b"[A", b"\x1b"]),
                mock.patch("panemog.closer.select.select", side_effect=[([0], [], []), ([], [], [])]),
            ):
                # Arrow sequence returns ESC_SEQ; bare Esc returns '\x1b'.
                self.assertEqual(_read_single_key(), "ESC_SEQ")
                self.assertEqual(_read_single_key(), "\x1b")

    def test_picker_empty_and_out_of_range_and_sweep_all_skips_balance(self) -> None:
        with ExitStack() as stack:
            _isolated_env(stack)
            cfg = load_config(Path("/nonexistent.toml"))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=[]))
            out_empty = io.StringIO()
            rc_empty = run_close_picker("panemog", cfg, out=out_empty)
            self.assertEqual(rc_empty, 0)
            self.assertIn("No open tiled panes", out_empty.getvalue())

        only_fresh = [
            {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "○ new session"},
        ]
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "1", {"pane_id": "1", "agent": "agy", "status": "fresh", "title": "new session"})
            cfg = load_config(Path("/nonexistent.toml"))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=only_fresh))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value=None))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane", return_value=True))
            mock_bal = mock.Mock()
            out = io.StringIO()

            rc = run_close_picker(
                "panemog",
                cfg,
                balance_fn=mock_bal,
                read_key_fn=iter(["9", "f"]).__next__,
                out=out,
            )
            self.assertEqual(rc, 0)
            self.assertIn("No pane #9.", out.getvalue())
            self.assertIn("Swept 1 fresh pane.", out.getvalue())
            mock_close.assert_called_once_with("panemog", "terminal_1")
            mock_bal.assert_not_called()

    def test_picker_cancel_confirmation_with_esc(self) -> None:
        panes = [
            {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "fix auth"},
        ]
        with ExitStack() as stack:
            _isolated_env(stack)
            save_pane_state("panemog", "2", {"pane_id": "2", "agent": "claude", "status": "working", "title": "fix auth"})
            cfg = load_config(Path("/nonexistent.toml"))
            stack.enter_context(mock.patch("panemog.closer.list_panes", return_value=panes))
            stack.enter_context(mock.patch("panemog.closer.current_tab_info", return_value=None))
            mock_close = stack.enter_context(mock.patch("panemog.closer.close_pane"))
            out = io.StringIO()

            rc = run_close_picker(
                "panemog",
                cfg,
                read_key_fn=iter(["1", "\x1b"]).__next__,
                out=out,
            )
            self.assertEqual(rc, 0)
            self.assertIn("Cancelled.", out.getvalue())
            mock_close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
