import argparse
import curses
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.config import load_config
from panemog.focus import (
    FOOTER_HINT,
    cmd_focus,
    cmd_zoom,
    fuzzy_match_panes,
    render_focus_lines,
    run_focus_picker,
)
from panemog.state import save_pane_state
from panemog.zellij import toggle_fullscreen


class _FakeStdscr:
    def __init__(
        self,
        keys: list[int],
        *,
        max_y: int = 20,
        max_x: int = 90,
        with_nodelay: bool = False,
    ) -> None:
        self._keys = iter(keys)
        self._max_y = max_y
        self._max_x = max_x
        self.frames: list[list[str]] = []
        self._cur_lines: dict[int, str] = {}
        self.timeout_ms: int | None = None
        self.keypad_enabled: bool | None = None
        self.cursor_pos: tuple[int, int] | None = None
        self.nodelay_history: list[bool] = []
        self._with_nodelay = with_nodelay
        if with_nodelay:
            self.nodelay = self._nodelay

    def _nodelay(self, flag: bool) -> None:
        self.nodelay_history.append(flag)

    def keypad(self, flag: bool) -> None:
        self.keypad_enabled = flag

    def timeout(self, ms: int) -> None:
        self.timeout_ms = ms

    def getmaxyx(self) -> tuple[int, int]:
        return self._max_y, self._max_x

    def erase(self) -> None:
        self._cur_lines = {}

    def addstr(self, y: int, _x: int, text: str, _attr: int = 0) -> None:
        self._cur_lines[y] = text

    def move(self, y: int, x: int) -> None:
        self.cursor_pos = (y, x)

    def refresh(self) -> None:
        ordered = [self._cur_lines[k] for k in sorted(self._cur_lines)]
        self.frames.append(ordered)

    def getch(self) -> int:
        return next(self._keys, -1 if self._with_nodelay else 27)


class ZellijToggleFullscreenTests(unittest.TestCase):
    def test_toggle_fullscreen_with_and_without_session_and_pane(self) -> None:
        ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
        with (
            mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            mock.patch("panemog.zellij.subprocess.run", return_value=ok_res) as mock_run,
        ):
            self.assertTrue(toggle_fullscreen("panemog", "terminal_3"))
            self.assertTrue(toggle_fullscreen("panemog"))
            self.assertTrue(toggle_fullscreen(None, "terminal_5"))
            self.assertTrue(toggle_fullscreen(None))

        cmds = [call.args[0] for call in mock_run.call_args_list]
        self.assertEqual(
            cmds[0],
            ["/usr/bin/zellij", "--session", "panemog", "action", "toggle-fullscreen", "-p", "terminal_3"],
        )
        self.assertEqual(
            cmds[1],
            ["/usr/bin/zellij", "--session", "panemog", "action", "toggle-fullscreen"],
        )
        self.assertEqual(
            cmds[2],
            ["/usr/bin/zellij", "action", "toggle-fullscreen", "-p", "terminal_5"],
        )
        self.assertEqual(
            cmds[3],
            ["/usr/bin/zellij", "action", "toggle-fullscreen"],
        )

    def test_toggle_fullscreen_failure_and_exception(self) -> None:
        fail_res = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="no pane")
        with (
            mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            mock.patch("panemog.zellij.subprocess.run", return_value=fail_res),
        ):
            self.assertFalse(toggle_fullscreen("panemog", "terminal_9"))

        with (
            mock.patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            mock.patch("panemog.zellij.subprocess.run", side_effect=OSError("boom")),
        ):
            self.assertFalse(toggle_fullscreen("panemog", "terminal_9"))


class FuzzyMatchPanesTests(unittest.TestCase):
    def test_filters_plugins_suppressed_and_collects_all_fields(self) -> None:
        panes = [
            {"id": 99, "is_plugin": True, "is_suppressed": False, "title": "status-bar"},
            {"id": 98, "is_plugin": False, "is_suppressed": True, "title": "hidden"},
            {
                "id": 0,
                "is_plugin": False,
                "is_suppressed": False,
                "is_focused": True,
                "title": "fallback title",
                "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 1 --cwd /Users/dev/alpha/",
            },
        ]
        states = {
            "terminal_0": {
                "pane_id": "terminal_0",
                "agent": "agy",
                "status": "waiting",
                "title": "approve bash",
                "cwd": "/Users/dev/alpha/",
                "updated": 123.5,
            }
        }
        matches = fuzzy_match_panes(panes, states)
        self.assertEqual(len(matches), 1)
        self.assertEqual(
            matches[0],
            {
                "pane_id": "0",
                "term_id": "terminal_0",
                "agent": "agy",
                "status": "waiting",
                "title": "approve bash",
                "cwd": "/Users/dev/alpha/",
                "cwd_name": "alpha",
                "is_focused": True,
                "updated": 123.5,
                "formatted_title": "🔵 ! approve bash",
            },
        )

    def test_empty_query_sorts_waiting_done_flash_idle_fresh_working_then_id(self) -> None:
        panes = [
            {"id": 10, "is_plugin": False, "is_suppressed": False},
            {"id": 2, "is_plugin": False, "is_suppressed": False},
            {"id": 3, "is_plugin": False, "is_suppressed": False},
            {"id": 4, "is_plugin": False, "is_suppressed": False},
            {"id": 5, "is_plugin": False, "is_suppressed": False},
            {"id": 6, "is_plugin": False, "is_suppressed": False},
            {"id": 7, "is_plugin": False, "is_suppressed": False, "title": "plain shell"},
        ]
        states = {
            "10": {"pane_id": "10", "agent": "agy", "status": "waiting", "title": "wait 10"},
            "2": {"pane_id": "2", "agent": "claude", "status": "waiting", "title": "wait 2"},
            "3": {
                "pane_id": "3",
                "agent": "claude",
                "status": "idle",
                "title": "done flash",
                "flash_mode": "done",
                "flash_token": "tok-3",
            },
            "4": {"pane_id": "4", "agent": "codex", "status": "idle", "title": "idle 4"},
            "5": {"pane_id": "5", "agent": "agy", "status": "fresh", "title": "new session"},
            "6": {"pane_id": "6", "agent": "claude", "status": "working", "title": "work 6"},
        }
        matches = fuzzy_match_panes(panes, states, "")
        self.assertEqual(
            [m["pane_id"] for m in matches],
            ["2", "10", "3", "4", "5", "6", "7"],
        )

    def test_scoring_id_exact_prefix_substring_cwd_subsequence_and_no_match(self) -> None:
        panes = [
            {"id": 1, "is_plugin": False, "is_suppressed": False},
            {"id": 2, "is_plugin": False, "is_suppressed": False},
            {"id": 3, "is_plugin": False, "is_suppressed": False},
            {"id": 4, "is_plugin": False, "is_suppressed": False},
            {"id": 13, "is_plugin": False, "is_suppressed": False},
        ]
        states = {
            "1": {"pane_id": "1", "agent": "agy", "status": "working", "title": "auth", "cwd": "/work/api"},
            "2": {"pane_id": "2", "agent": "claude", "status": "idle", "title": "auth middleware", "cwd": "/work/web"},
            "3": {"pane_id": "3", "agent": "codex", "status": "idle", "title": "fix oauth flow", "cwd": "/work/panemog"},
            "4": {"pane_id": "4", "agent": "claude", "status": "waiting", "title": "audit theme", "cwd": "/work/auth"},
            "13": {"pane_id": "13", "agent": "agy", "status": "idle", "title": "build ui", "cwd": "/work/mobile"},
        }

        # Exact pane ID beats everything ("3" and "terminal_3")
        by_num = fuzzy_match_panes(panes, states, "3")
        self.assertEqual(by_num[0]["pane_id"], "3")
        self.assertIn("13", [m["pane_id"] for m in by_num])

        by_term = fuzzy_match_panes(panes, states, "terminal_3")
        self.assertEqual([m["pane_id"] for m in by_term], ["3"])

        # Exact title ("1") > exact cwd_name ("4") > prefix title ("2") > word title ("3")
        by_title = fuzzy_match_panes(panes, states, "auth")
        self.assertEqual([m["pane_id"] for m in by_title], ["1", "4", "2", "3"])

        # Agent match
        by_agent = fuzzy_match_panes(panes, states, "claude")
        # Waiting pane 4 ranks before idle pane 2 on equal agent score
        self.assertEqual([m["pane_id"] for m in by_agent], ["4", "2"])

        # CWD name match + subsequence match across cwd_name
        by_cwd = fuzzy_match_panes(panes, states, "panemog")
        self.assertEqual([m["pane_id"] for m in by_cwd], ["3"])
        by_cwd_subseq = fuzzy_match_panes(panes, states, "pnmg")
        self.assertEqual([m["pane_id"] for m in by_cwd_subseq], ["3"])

        # Subsequence across "{pane_id} {agent} {title} {cwd_name}"
        by_cross = fuzzy_match_panes(panes, states, "13bui")
        self.assertEqual([m["pane_id"] for m in by_cross], ["13"])

        # Multi-token query ("claude web")
        by_tokens = fuzzy_match_panes(panes, states, "claude web")
        self.assertEqual([m["pane_id"] for m in by_tokens], ["2"])

        # No match
        self.assertEqual(fuzzy_match_panes(panes, states, "zzzznotfound"), [])


class FocusCliTests(unittest.TestCase):
    def _missing_cfg(self, tmp: str) -> str:
        return str(Path(tmp) / "missing.toml")

    def _seed_panes_and_states(self, session: str) -> list[dict[str, object]]:
        save_pane_state(
            session,
            "2",
            {
                "pane_id": "2",
                "agent": "claude",
                "status": "idle",
                "title": "write tests",
                "cwd": "/tmp/callbridge",
                "updated": 100.0,
            },
        )
        save_pane_state(
            session,
            "3",
            {
                "pane_id": "3",
                "agent": "agy",
                "status": "waiting",
                "title": "approve bash",
                "cwd": "/tmp/panemog",
                "updated": 200.0,
            },
        )
        return [
            {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": False},
        ]

    def test_cmd_focus_direct_jump_and_zoom_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                panes = self._seed_panes_and_states("panemog")

                # Direct focus without zoom
                out_focus = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus,
                    mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs,
                    redirect_stdout(out_focus),
                ):
                    rc = main(["focus", "-s", "panemog", "write", "tests", "--config", cfg_path])
                self.assertEqual(rc, 0)
                mock_focus.assert_called_once_with("panemog", "terminal_2")
                mock_fs.assert_not_called()
                self.assertIn("Focused pane 2", out_focus.getvalue())

                # Direct focus with --zoom
                out_fz = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus2,
                    mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs2,
                    redirect_stdout(out_fz),
                ):
                    rc_fz = main(["-s", "panemog", "focus", "approve", "--zoom", "--config", cfg_path])
                self.assertEqual(rc_fz, 0)
                mock_focus2.assert_called_once_with("panemog", "terminal_3")
                mock_fs2.assert_called_once_with("panemog", "terminal_3")
                self.assertIn("Focused & zoomed pane 3", out_fz.getvalue())

                # mog zoom defaults to zoom=True
                out_z = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus3,
                    mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs3,
                    redirect_stdout(out_z),
                ):
                    rc_z = main(["zoom", "-s", "panemog", "callbridge", "--config", cfg_path])
                self.assertEqual(rc_z, 0)
                mock_focus3.assert_called_once_with("panemog", "terminal_2")
                mock_fs3.assert_called_once_with("panemog", "terminal_2")
                self.assertIn("Focused & zoomed pane 2", out_z.getvalue())

    def test_cmd_focus_no_match_and_action_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                panes = self._seed_panes_and_states("panemog")

                err_buf = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id") as mock_focus,
                    mock.patch("panemog.focus.toggle_fullscreen") as mock_fs,
                    redirect_stderr(err_buf),
                ):
                    rc = main(["focus", "-s", "panemog", "nope", "--config", cfg_path])
                self.assertEqual(rc, 1)
                mock_focus.assert_not_called()
                mock_fs.assert_not_called()
                self.assertIn("No panes matching 'nope'", err_buf.getvalue())

                # focus_pane_id failure skips toggle_fullscreen
                err_focus = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id", return_value=False),
                    mock.patch("panemog.focus.toggle_fullscreen") as mock_fs2,
                    redirect_stderr(err_focus),
                ):
                    rc_ff = cmd_zoom(argparse.Namespace(query="3", session="panemog", config=cfg_path))
                self.assertEqual(rc_ff, 1)
                mock_fs2.assert_not_called()
                self.assertIn("Failed to focus pane 3", err_focus.getvalue())

                # toggle_fullscreen failure returns 1
                err_zoom = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id", return_value=True),
                    mock.patch("panemog.focus.toggle_fullscreen", return_value=False),
                    redirect_stderr(err_zoom),
                ):
                    rc_zf = cmd_focus(
                        argparse.Namespace(query=["3"], zoom=True, session="panemog", config=cfg_path)
                    )
                self.assertEqual(rc_zf, 1)
                self.assertIn("Failed to zoom pane 3", err_zoom.getvalue())

    def test_cmd_focus_list_and_json_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                panes = self._seed_panes_and_states("panemog")

                # --list without query: waiting pane 3 comes before idle pane 2
                buf_list = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id") as mock_focus,
                    redirect_stdout(buf_list),
                ):
                    rc_list = main(["focus", "-s", "panemog", "--list", "--config", cfg_path])
                self.assertEqual(rc_list, 0)
                mock_focus.assert_not_called()
                lines = [ln for ln in buf_list.getvalue().splitlines() if ln.strip()]
                self.assertIn("Session: panemog", lines[0])
                self.assertIn("1. [waiting] 3", lines[1])
                self.assertIn("approve bash", lines[1])
                self.assertIn("(panemog)", lines[1])
                self.assertIn("2. [idle] 2", lines[2])

                # --json with query
                buf_json = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    mock.patch("panemog.focus.focus_pane_id") as mock_focus2,
                    redirect_stdout(buf_json),
                ):
                    rc_json = main(["focus", "-s", "panemog", "tests", "--json", "--config", cfg_path])
                self.assertEqual(rc_json, 0)
                mock_focus2.assert_not_called()
                parsed = json.loads(buf_json.getvalue())
                self.assertEqual(parsed["session"], "panemog")
                self.assertEqual(parsed["query"], "tests")
                self.assertEqual([m["pane_id"] for m in parsed["matches"]], ["2"])

                # --list and --json with non-matching query return 1
                buf_miss = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    redirect_stdout(buf_miss),
                ):
                    rc_miss_list = main(["focus", "-s", "panemog", "missing", "--list", "--config", cfg_path])
                self.assertEqual(rc_miss_list, 1)

                buf_miss_json = io.StringIO()
                with (
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    redirect_stdout(buf_miss_json),
                ):
                    rc_miss_json = main(["focus", "-s", "panemog", "missing", "--json", "--config", cfg_path])
                self.assertEqual(rc_miss_json, 1)
                self.assertEqual(json.loads(buf_miss_json.getvalue())["matches"], [])

    def test_empty_query_tty_and_non_tty_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                panes = self._seed_panes_and_states("panemog")

                # Non-TTY fallback prints numbered matches and returns 0
                out_nontty = io.StringIO()
                with (
                    mock.patch("sys.stdin.isatty", return_value=False),
                    mock.patch("sys.stdout.isatty", return_value=False),
                    mock.patch("panemog.focus.list_panes", return_value=panes),
                    redirect_stdout(out_nontty),
                ):
                    rc_nontty = main(["focus", "-s", "panemog", "--config", cfg_path])
                self.assertEqual(rc_nontty, 0)
                self.assertIn("1. [waiting] 3", out_nontty.getvalue())

                # TTY launches run_focus_picker with zoom_default=False / True
                with (
                    mock.patch("sys.stdin.isatty", return_value=True),
                    mock.patch("sys.stdout.isatty", return_value=True),
                    mock.patch("panemog.focus.run_focus_picker", return_value=0) as mock_picker,
                ):
                    rc_focus_tty = main(["focus", "-s", "panemog", "--config", cfg_path])
                    rc_zoom_tty = main(["zoom", "-s", "panemog", "--config", cfg_path])
                self.assertEqual(rc_focus_tty, 0)
                self.assertEqual(rc_zoom_tty, 0)
                self.assertEqual(mock_picker.call_count, 2)
                self.assertFalse(mock_picker.call_args_list[0].kwargs["zoom_default"])
                self.assertTrue(mock_picker.call_args_list[1].kwargs["zoom_default"])


class FocusPickerCursesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.panes = [
            {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": True},
        ]
        self.states = [
            {"pane_id": "1", "agent": "agy", "status": "idle", "title": "build ui", "cwd": "/repo/web"},
            {"pane_id": "2", "agent": "claude", "status": "waiting", "title": "fix auth", "cwd": "/repo/api"},
            {"pane_id": "3", "agent": "codex", "status": "working", "title": "auth tests", "cwd": "/repo/tests"},
        ]

    def test_render_focus_lines_layout(self) -> None:
        matches = fuzzy_match_panes(self.panes, self.states)
        lines = render_focus_lines(matches, query="au", selected=1, zoom_default=False, width=80)
        self.assertEqual(lines[0], "Focus> au")
        self.assertTrue(lines[1].startswith("  1. [waiting] 2  claude  fix auth  (api)"))
        self.assertTrue(lines[2].startswith("> 2. [idle] 1  agy  build ui  (web)"))
        self.assertEqual(lines[-1], FOOTER_HINT)

        zoom_lines = render_focus_lines(matches, query="", selected=0, zoom_default=True, width=80)
        self.assertEqual(zoom_lines[0], "Focus+Zoom> ")

    def test_picker_type_filter_backspace_arrows_and_enter(self) -> None:
        # Type 'a','u','t','h' -> prefix match pane 3 ranks #1, word match pane 2 ranks #2;
        # Down selects pane 2; Enter focuses pane 2
        keys = [ord("a"), ord("u"), ord("t"), ord("h"), curses.KEY_DOWN, 10]
        stdscr = _FakeStdscr(keys)
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus,
            mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr)),
        ):
            rc = run_focus_picker("panemog", self.cfg)

        self.assertEqual(rc, 0)
        mock_focus.assert_called_once_with("panemog", "terminal_2")
        mock_fs.assert_not_called()
        self.assertEqual(stdscr.frames[0][0], "Focus> ")
        self.assertEqual(stdscr.frames[-1][0], "Focus> auth")
        self.assertIn("> 2. [waiting] 2", stdscr.frames[-1][2])
        self.assertEqual(stdscr.frames[-1][-1], FOOTER_HINT)

        # Backspace + Ctrl+N / Ctrl+P + Enter with zoom_default=True
        keys2 = [ord("a"), ord("x"), curses.KEY_BACKSPACE, 14, 16, 13]
        stdscr2 = _FakeStdscr(keys2)
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus2,
            mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs2,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr2)),
        ):
            rc2 = run_focus_picker("panemog", self.cfg, zoom_default=True)

        self.assertEqual(rc2, 0)
        self.assertEqual(stdscr2.frames[-1][0], "Focus+Zoom> a")
        # For query 'a', prefix title pane 3 ranks #1; Ctrl+N -> #2 (pane 2), Ctrl+P -> #1 (pane 3)
        mock_focus2.assert_called_once_with("panemog", "terminal_3")
        mock_fs2.assert_called_once_with("panemog", "terminal_3")

        # initial_query + Ctrl+U (21) clears query back to all panes
        keys3 = [21, 10]
        stdscr3 = _FakeStdscr(keys3)
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus3,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr3)),
        ):
            rc3 = run_focus_picker("panemog", self.cfg, initial_query="build")

        self.assertEqual(rc3, 0)
        self.assertEqual(stdscr3.frames[0][0], "Focus> build")
        self.assertEqual(stdscr3.frames[-1][0], "Focus> ")
        # After Ctrl+U clears query, waiting pane 2 ranks #1 again
        mock_focus3.assert_called_once_with("panemog", "terminal_2")

    def test_picker_tab_ctrl_z_alt_enter_zoom_and_esc_ctrl_c_cancel(self) -> None:
        # Tab zooms top match
        stdscr_tab = _FakeStdscr([9])
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus,
            mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr_tab)),
        ):
            rc_tab = run_focus_picker("panemog", self.cfg)
        self.assertEqual(rc_tab, 0)
        mock_focus.assert_called_once_with("panemog", "terminal_2")
        mock_fs.assert_called_once_with("panemog", "terminal_2")

        # Ctrl+Z (\x1a = 26) zooms selected match
        stdscr_cz = _FakeStdscr([curses.KEY_DOWN, 26])
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus2,
            mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs2,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr_cz)),
        ):
            rc_cz = run_focus_picker("panemog", self.cfg)
        self.assertEqual(rc_cz, 0)
        mock_focus2.assert_called_once_with("panemog", "terminal_1")
        mock_fs2.assert_called_once_with("panemog", "terminal_1")

        # Alt+Enter (27, 10) with nodelay zooms top match
        stdscr_alt = _FakeStdscr([27, 10], with_nodelay=True)
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus3,
            mock.patch("panemog.focus.toggle_fullscreen", return_value=True) as mock_fs3,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr_alt)),
        ):
            rc_alt = run_focus_picker("panemog", self.cfg)
        self.assertEqual(rc_alt, 0)
        mock_focus3.assert_called_once_with("panemog", "terminal_2")
        mock_fs3.assert_called_once_with("panemog", "terminal_2")

        # Esc cancels cleanly without focusing or zooming
        stdscr_esc = _FakeStdscr([ord("a"), 27], with_nodelay=True)
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id") as mock_focus4,
            mock.patch("panemog.focus.toggle_fullscreen") as mock_fs4,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr_esc)),
        ):
            rc_esc = run_focus_picker("panemog", self.cfg)
        self.assertEqual(rc_esc, 0)
        mock_focus4.assert_not_called()
        mock_fs4.assert_not_called()

        # Ctrl+C (3) cancels cleanly
        stdscr_cc = _FakeStdscr([3])
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id") as mock_focus5,
            mock.patch("panemog.focus.toggle_fullscreen") as mock_fs5,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr_cc)),
        ):
            rc_cc = run_focus_picker("panemog", self.cfg)
        self.assertEqual(rc_cc, 0)
        mock_focus5.assert_not_called()
        mock_fs5.assert_not_called()

    def test_picker_scrolling_self_popup_filter_and_non_tty_query_exit(self) -> None:
        # Scrolling with max_y=4 (1 top + 2 body + 1 footer) and floating self popup hidden
        panes = list(self.panes) + [
            {
                "id": 99,
                "is_plugin": False,
                "is_suppressed": False,
                "is_floating": True,
                "terminal_command": "/usr/local/bin/mog focus",
            }
        ]
        stdscr = _FakeStdscr([curses.KEY_DOWN, curses.KEY_DOWN, 10], max_y=4, max_x=70)
        with (
            mock.patch.dict(os.environ, {"ZELLIJ_PANE_ID": "99"}, clear=False),
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.focus.list_panes", return_value=panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            mock.patch("panemog.focus.focus_pane_id", return_value=True) as mock_focus,
            mock.patch("panemog.focus.curses.wrapper", side_effect=lambda fn: fn(stdscr)),
        ):
            rc = run_focus_picker("panemog", self.cfg)
        self.assertEqual(rc, 0)
        mock_focus.assert_called_once_with("panemog", "terminal_3")
        for frame in stdscr.frames:
            self.assertLessEqual(len(frame), 4)
            self.assertNotIn("99", "\n".join(frame))

        # Non-TTY fallback with non-matching initial_query exits 1
        buf = io.StringIO()
        with (
            mock.patch("sys.stdin.isatty", return_value=False),
            mock.patch("sys.stdout.isatty", return_value=False),
            mock.patch("panemog.focus.list_panes", return_value=self.panes),
            mock.patch("panemog.focus.list_pane_states", return_value=self.states),
            redirect_stdout(buf),
        ):
            rc_miss = run_focus_picker("panemog", self.cfg, initial_query="nope")
        self.assertEqual(rc_miss, 1)
        self.assertIn("No panes matching 'nope'", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
