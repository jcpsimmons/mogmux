import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.navigator import next_cursor_path, rank_attention_panes
from panemog.state import save_pane_state


class NavigatorTests(unittest.TestCase):
    def _missing_cfg(self, tmp: str) -> str:
        return str(Path(tmp) / "missing.toml")

    def test_rank_attention_panes_priority_ordering(self) -> None:
        panes = [
            {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 4, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 5, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 6, "is_plugin": False, "is_suppressed": False, "is_focused": False},
        ]
        states = {
            "1": {"pane_id": "1", "agent": "agy", "status": "working", "title": "build ui", "updated": 10},
            "2": {"pane_id": "2", "agent": "claude", "status": "fresh", "title": "new session", "updated": 20},
            "3": {"pane_id": "3", "agent": "agy", "status": "idle", "title": "done plain", "updated": 30},
            "4": {
                "pane_id": "4",
                "agent": "claude",
                "status": "idle",
                "title": "done flash",
                "flash_mode": "done",
                "flash_token": "tok-4",
                "updated": 40,
            },
            "5": {
                "pane_id": "5",
                "agent": "agy",
                "status": "waiting",
                "title": "approve bash",
                "flash_mode": "waiting",
                "flash_token": "tok-5",
                "updated": 50,
            },
            # Stale flash_mode without flash_token should rank as plain idle (priority 2).
            "6": {
                "pane_id": "6",
                "agent": "codex",
                "status": "idle",
                "title": "stale flash",
                "flash_mode": "done",
                "updated": 35,
            },
        }

        ranked = rank_attention_panes(panes, states)
        self.assertEqual([c["pane_id"] for c in ranked], ["5", "4", "3", "6", "2", "1"])
        self.assertEqual([c["priority"] for c in ranked], [0, 1, 2, 2, 3, 4])
        self.assertEqual(
            ranked[0],
            {
                "pane_id": "5",
                "term_id": "terminal_5",
                "agent": "agy",
                "status": "waiting",
                "title": "approve bash",
                "flash_mode": "waiting",
                "is_focused": False,
                "updated": 50.0,
                "priority": 0,
            },
        )
        self.assertEqual(ranked[3]["flash_mode"], "")

    def test_rank_attention_panes_tie_breaks_by_oldest_updated_then_numeric_id(self) -> None:
        panes = [
            {"id": 10, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 7, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": 12, "is_plugin": False, "is_suppressed": False, "is_focused": False},
        ]
        states = [
            {"pane_id": "terminal_2", "agent": "agy", "status": "waiting", "title": "newer wait", "updated": 200.0},
            {"pane_id": "terminal_10", "agent": "claude", "status": "waiting", "title": "older wait", "updated": 100.0},
            {"pane_id": "12", "agent": "agy", "status": "idle", "title": "idle 12", "updated": 300.0},
            {"pane_id": "7", "agent": "claude", "status": "idle", "title": "idle 7", "updated": 300.0},
        ]

        ranked = rank_attention_panes(panes, states)
        # Oldest waiting (10 @ 100.0) before newer waiting (2 @ 200.0),
        # then numeric pane ID for equal updated idle panes (7 before 12).
        self.assertEqual([c["pane_id"] for c in ranked], ["10", "2", "7", "12"])
        self.assertEqual([c["term_id"] for c in ranked], ["terminal_10", "terminal_2", "terminal_7", "terminal_12"])

    def test_rank_attention_panes_filters_plugins_suppressed_untracked_and_focused(self) -> None:
        panes = [
            {"id": 0, "is_plugin": True, "is_suppressed": False, "is_focused": False},
            {"id": 0, "is_plugin": False, "is_suppressed": False, "is_focused": True},
            {"id": 1, "is_plugin": False, "is_suppressed": True, "is_focused": False},
            {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
            {"id": "terminal_3", "is_plugin": False, "is_suppressed": False, "is_focused": False},
        ]
        states = {
            "0": {"pane_id": "0", "agent": "agy", "status": "waiting", "title": "focused wait", "updated": 10},
            "1": {"pane_id": "1", "agent": "claude", "status": "waiting", "title": "suppressed wait", "updated": 20},
            # Pane 2 has no panemog state -> ignored.
            "terminal_3": {"pane_id": "terminal_3", "agent": "claude", "status": "idle", "title": "ready", "updated": 30},
        }

        unfocused_only = rank_attention_panes(panes, states)
        self.assertEqual([c["pane_id"] for c in unfocused_only], ["3"])

        with_focused = rank_attention_panes(panes, states, include_focused=True)
        self.assertEqual([c["pane_id"] for c in with_focused], ["0", "3"])
        self.assertTrue(with_focused[0]["is_focused"])
        self.assertFalse(with_focused[1]["is_focused"])

    def test_cmd_next_focuses_highest_priority_and_prints_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "waiting",
                        "title": "approve bash",
                        "updated": 100.0,
                    },
                )
                save_pane_state(
                    "panemog",
                    "5",
                    {
                        "pane_id": "5",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "idle",
                        "title": "write tests",
                        "updated": 50.0,
                    },
                )
                panes = [
                    {"id": 0, "is_plugin": False, "is_suppressed": False, "is_focused": True},
                    {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                    {"id": 5, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                ]
                buf = io.StringIO()
                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")) as mock_check,
                    mock.patch("panemog.navigator.list_panes", return_value=panes),
                    mock.patch("panemog.navigator.focus_pane_id", return_value=True) as mock_focus,
                    redirect_stdout(buf),
                ):
                    rc = main(["-s", "panemog", "next", "--config", cfg_path])

                self.assertEqual(rc, 0)
                mock_check.assert_called_once()
                mock_focus.assert_called_once_with("panemog", "terminal_3")
                self.assertEqual(buf.getvalue().strip(), "Focused pane 3 (🔵 ! approve bash)")
                cursor = json.loads(next_cursor_path("panemog").read_text(encoding="utf-8"))
                self.assertEqual(cursor["last_pane_id"], "3")

    def test_cmd_next_skips_focused_and_cycles_across_repeated_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "dev",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "dev",
                        "agent": "agy",
                        "status": "waiting",
                        "title": "confirm edit",
                        "updated": 10.0,
                    },
                )
                save_pane_state(
                    "dev",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "dev",
                        "agent": "claude",
                        "status": "idle",
                        "title": "done flash",
                        "flash_mode": "done",
                        "flash_token": "tok-2",
                        "updated": 20.0,
                    },
                )
                save_pane_state(
                    "dev",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "dev",
                        "agent": "codex",
                        "status": "idle",
                        "title": "plain idle",
                        "updated": 30.0,
                    },
                )
                save_pane_state(
                    "dev",
                    "4",
                    {
                        "pane_id": "4",
                        "session": "dev",
                        "agent": "agy",
                        "status": "working",
                        "title": "busy task",
                        "updated": 5.0,
                    },
                )

                focused_id = [4]

                def dynamic_panes(_session: str) -> list[dict]:
                    return [
                        {"id": i, "is_plugin": False, "is_suppressed": False, "is_focused": (i == focused_id[0])}
                        for i in (1, 2, 3, 4)
                    ]

                focused_calls: list[str] = []

                def fake_focus(_session: str, term_id: str) -> bool:
                    focused_calls.append(term_id)
                    focused_id[0] = int(term_id.removeprefix("terminal_"))
                    return True

                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", side_effect=dynamic_panes),
                    mock.patch("panemog.navigator.focus_pane_id", side_effect=fake_focus),
                    redirect_stdout(io.StringIO()),
                ):
                    for _ in range(4):
                        self.assertEqual(main(["next", "-s", "dev", "--config", cfg_path]), 0)

                self.assertEqual(
                    focused_calls,
                    ["terminal_1", "terminal_2", "terminal_3", "terminal_1"],
                )

    def test_cmd_next_preempts_to_newly_arrived_waiting_pane(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                base_ts = time.time() - 10.0
                save_pane_state(
                    "panemog",
                    "2",
                    {"pane_id": "2", "agent": "claude", "status": "idle", "title": "idle two", "updated": base_ts},
                )
                save_pane_state(
                    "panemog",
                    "3",
                    {"pane_id": "3", "agent": "claude", "status": "idle", "title": "idle three", "updated": base_ts + 1},
                )
                panes = [
                    {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                    {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                    {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                ]
                focused: list[str] = []
                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", return_value=panes),
                    mock.patch(
                        "panemog.navigator.focus_pane_id",
                        side_effect=lambda _s, tid: focused.append(tid) or True,
                    ),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main(["next", "-s", "panemog", "--config", cfg_path]), 0)

                    # Pane 1 becomes waiting AFTER the first navigation cursor was recorded.
                    save_pane_state(
                        "panemog",
                        "1",
                        {
                            "pane_id": "1",
                            "agent": "agy",
                            "status": "waiting",
                            "title": "urgent prompt",
                            "updated": time.time() + 1.0,
                        },
                    )
                    self.assertEqual(main(["next", "-s", "panemog", "--config", cfg_path]), 0)

                self.assertEqual(focused, ["terminal_2", "terminal_1"])

    def test_cmd_next_status_filter_and_single_focused_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {"pane_id": "1", "agent": "agy", "status": "waiting", "title": "only wait", "updated": 10.0},
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {"pane_id": "2", "agent": "claude", "status": "working", "title": "work a", "updated": 20.0},
                )
                save_pane_state(
                    "panemog",
                    "3",
                    {"pane_id": "3", "agent": "codex", "status": "working", "title": "work b", "updated": 30.0},
                )

                focused_id = [2]

                def panes_fn(_s: str) -> list[dict]:
                    return [
                        {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": (focused_id[0] == 1)},
                        {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": (focused_id[0] == 2)},
                        {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": (focused_id[0] == 3)},
                    ]

                calls: list[str] = []

                def focus_fn(_s: str, tid: str) -> bool:
                    calls.append(tid)
                    focused_id[0] = int(tid.removeprefix("terminal_"))
                    return True

                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", side_effect=panes_fn),
                    mock.patch("panemog.navigator.focus_pane_id", side_effect=focus_fn),
                    redirect_stdout(io.StringIO()),
                ):
                    # Cycle --status working across panes 2 and 3 (skipping focused pane 2 -> 3 -> 2).
                    self.assertEqual(main(["next", "-s", "panemog", "--status", "working", "--config", cfg_path]), 0)
                    self.assertEqual(main(["next", "-s", "panemog", "--status", "working", "--config", cfg_path]), 0)

                    # Now focus pane 1 (only waiting pane); --status waiting should still match it.
                    focused_id[0] = 1
                    self.assertEqual(main(["next", "-s", "panemog", "--status", "waiting", "--config", cfg_path]), 0)

                self.assertEqual(calls, ["terminal_3", "terminal_2", "terminal_1"])

    def test_cmd_next_all_flag_includes_fresh_and_working(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {"pane_id": "1", "agent": "agy", "status": "working", "title": "working job", "updated": 10.0},
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {"pane_id": "2", "agent": "claude", "status": "fresh", "title": "new session", "updated": 20.0},
                )
                panes = [
                    {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                    {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                ]

                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", return_value=panes),
                    mock.patch("panemog.navigator.focus_pane_id", return_value=True) as mock_focus,
                ):
                    buf_default = io.StringIO()
                    with redirect_stdout(buf_default):
                        rc_default = main(["next", "-s", "panemog", "--config", cfg_path])
                    self.assertEqual(rc_default, 1)
                    mock_focus.assert_not_called()

                    buf_all = io.StringIO()
                    with redirect_stdout(buf_all):
                        rc_all = main(["next", "-s", "panemog", "--all", "--config", cfg_path])
                    self.assertEqual(rc_all, 0)
                    # Fresh (priority 3) ranks ahead of working (priority 4).
                    mock_focus.assert_called_once_with("panemog", "terminal_2")
                    self.assertIn("Focused pane 2", buf_all.getvalue())

    def test_cmd_next_list_and_json_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "2",
                    {"pane_id": "2", "agent": "claude", "status": "idle", "title": "done task", "updated": 20.0},
                )
                save_pane_state(
                    "panemog",
                    "4",
                    {"pane_id": "4", "agent": "agy", "status": "waiting", "title": "approve tool", "updated": 30.0},
                )
                save_pane_state(
                    "panemog",
                    "5",
                    {"pane_id": "5", "agent": "codex", "status": "working", "title": "busy work", "updated": 10.0},
                )
                panes = [
                    {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                    {"id": 4, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                    {"id": 5, "is_plugin": False, "is_suppressed": False, "is_focused": False},
                ]

                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", return_value=panes),
                    mock.patch("panemog.navigator.focus_pane_id", return_value=True) as mock_focus,
                ):
                    list_buf = io.StringIO()
                    with redirect_stdout(list_buf):
                        rc_list = main(["next", "-s", "panemog", "--list", "--config", cfg_path])
                    self.assertEqual(rc_list, 0)
                    mock_focus.assert_not_called()
                    self.assertFalse(next_cursor_path("panemog").exists())
                    lines = [ln for ln in list_buf.getvalue().splitlines() if ln.strip()]
                    self.assertIn("Session: panemog", lines[0])
                    self.assertTrue(lines[2].startswith("4 "))
                    self.assertTrue(lines[3].startswith("2 "))
                    self.assertNotIn("busy work", list_buf.getvalue())

                    list_json_buf = io.StringIO()
                    with redirect_stdout(list_json_buf):
                        rc_lj = main(["next", "-s", "panemog", "--list", "--all", "--json", "--config", cfg_path])
                    self.assertEqual(rc_lj, 0)
                    mock_focus.assert_not_called()
                    lj_data = json.loads(list_json_buf.getvalue())
                    self.assertEqual(lj_data["session"], "panemog")
                    self.assertEqual([c["pane_id"] for c in lj_data["candidates"]], ["4", "2", "5"])

                    focus_json_buf = io.StringIO()
                    with redirect_stdout(focus_json_buf):
                        rc_fj = main(["next", "-s", "panemog", "--json", "--config", cfg_path])
                    self.assertEqual(rc_fj, 0)
                    mock_focus.assert_called_once_with("panemog", "terminal_4")
                    fj_data = json.loads(focus_json_buf.getvalue())
                    self.assertEqual(fj_data["focused"]["pane_id"], "4")
                    self.assertEqual(fj_data["label"], "🔵 ! approve tool")

    def test_cmd_next_empty_results_and_focus_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = self._missing_cfg(tmp)
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", return_value=[]),
                    mock.patch("panemog.navigator.focus_pane_id") as mock_focus,
                ):
                    empty_buf = io.StringIO()
                    with redirect_stdout(empty_buf):
                        rc = main(["next", "-s", "empty-sess", "--config", cfg_path])
                    self.assertEqual(rc, 1)
                    self.assertIn("No panes need attention", empty_buf.getvalue())
                    mock_focus.assert_not_called()

                    empty_json_buf = io.StringIO()
                    with redirect_stdout(empty_json_buf):
                        rc_j = main(["next", "-s", "empty-sess", "--json", "--config", cfg_path])
                    self.assertEqual(rc_j, 1)
                    data = json.loads(empty_json_buf.getvalue())
                    self.assertIsNone(data["focused"])
                    self.assertEqual(data["candidates"], [])

                    empty_list_buf = io.StringIO()
                    with redirect_stdout(empty_list_buf):
                        rc_l = main(["next", "-s", "empty-sess", "--list", "--config", cfg_path])
                    self.assertEqual(rc_l, 0)
                    self.assertIn("No panes need attention", empty_list_buf.getvalue())

                # Verify focus_pane_id failure returns 1 and does not persist cursor.
                save_pane_state(
                    "panemog",
                    "7",
                    {"pane_id": "7", "agent": "agy", "status": "waiting", "title": "need ok", "updated": 10.0},
                )
                panes = [{"id": 7, "is_plugin": False, "is_suppressed": False, "is_focused": False}]
                err_buf = io.StringIO()
                with (
                    mock.patch("panemog.navigator.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                    mock.patch("panemog.navigator.list_panes", return_value=panes),
                    mock.patch("panemog.navigator.focus_pane_id", return_value=False),
                    redirect_stderr(err_buf),
                ):
                    rc_fail = main(["next", "-s", "panemog", "--config", cfg_path])
                self.assertEqual(rc_fail, 1)
                self.assertIn("Failed to focus pane 7", err_buf.getvalue())
                self.assertFalse(next_cursor_path("panemog").exists())


if __name__ == "__main__":
    unittest.main()
