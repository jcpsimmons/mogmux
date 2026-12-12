import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panemog.blast import (
    blast_prompt,
    build_blast_parser,
    cmd_blast,
    pick_targets_interactively,
    select_blast_targets,
)
from panemog.history import history_log_path, read_history
from panemog.state import save_pane_state


SAMPLE_PANES = [
    {"id": 0, "is_plugin": True, "is_floating": False, "is_suppressed": False, "title": "compact-bar", "pane_x": 0, "pane_y": 0},
    {"id": 9, "is_plugin": False, "is_floating": False, "is_suppressed": True, "title": "suppressed pane", "pane_x": 0, "pane_y": 0},
    {"id": 99, "is_plugin": False, "is_floating": True, "is_suppressed": False, "title": "floating popup", "pane_x": 0, "pane_y": 0},
    {"id": 3, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "🟠 ✓ docs cleanup", "pane_x": 0, "pane_y": 40, "tab_position": 0},
    {"id": 2, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "🟠 ✓ fix tests", "pane_x": 100, "pane_y": 0, "tab_position": 0},
    {"id": 1, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "🔵 ● stripe api", "pane_x": 0, "pane_y": 0, "tab_position": 0},
    {"id": 4, "is_plugin": False, "is_floating": False, "is_suppressed": False, "title": "🔵 ○ new session", "pane_x": 100, "pane_y": 40, "tab_position": 0},
    {
        "id": 5,
        "is_plugin": False,
        "is_floating": False,
        "is_suppressed": False,
        "title": "plain shell",
        "pane_x": 0,
        "pane_y": 80,
        "tab_position": 0,
        "terminal_command": "/usr/local/bin/mog _pane --agent codex --cwd /repo/shell",
    },
]


def _seed_sample_states(session: str = "panemog") -> None:
    save_pane_state(
        session,
        "1",
        {
            "pane_id": "1",
            "session": session,
            "agent": "agy",
            "status": "working",
            "title": "stripe api",
            "cwd": "/repo/stripe",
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
            "cwd": "/repo/tests",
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
            "cwd": "/repo/docs",
        },
    )
    save_pane_state(
        session,
        "4",
        {
            "pane_id": "4",
            "session": session,
            "agent": "agy",
            "status": "fresh",
            "title": "new session",
            "cwd": "/repo/fresh",
        },
    )
    save_pane_state(
        session,
        "99",
        {
            "pane_id": "99",
            "session": session,
            "agent": "claude",
            "status": "idle",
            "title": "floating popup",
            "cwd": "/repo/float",
        },
    )


class SelectBlastTargetsTests(unittest.TestCase):
    def test_no_filters_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()
                self.assertEqual(select_blast_targets("panemog"), [])

    def test_all_panes_orders_deterministically_and_skips_plugin_suppressed_floating(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()
                targets = select_blast_targets("panemog", all_panes=True)

        self.assertEqual(
            [t["pane_id"] for t in targets],
            ["terminal_1", "terminal_2", "terminal_3", "terminal_4", "terminal_5"],
        )
        self.assertEqual(
            targets[0],
            {
                "pane_id": "terminal_1",
                "agent": "agy",
                "status": "working",
                "title": "stripe api",
                "cwd": "/repo/stripe",
            },
        )
        self.assertEqual(
            targets[4],
            {
                "pane_id": "terminal_5",
                "agent": "codex",
                "status": "",
                "title": "plain shell",
                "cwd": "/repo/shell",
            },
        )

    def test_idle_fresh_and_agent_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()
                idle_targets = select_blast_targets("panemog", idle_only=True)
                fresh_targets = select_blast_targets("panemog", fresh_only=True)
                both_targets = select_blast_targets("panemog", idle_only=True, fresh_only=True)
                agy_targets = select_blast_targets("panemog", agent="AGY")
                agy_fresh = select_blast_targets("panemog", agent="agy", fresh_only=True)

        self.assertEqual([t["pane_id"] for t in idle_targets], ["terminal_2", "terminal_3"])
        self.assertEqual([t["pane_id"] for t in fresh_targets], ["terminal_4"])
        self.assertEqual(
            [t["pane_id"] for t in both_targets],
            ["terminal_2", "terminal_3", "terminal_4"],
        )
        self.assertEqual([t["pane_id"] for t in agy_targets], ["terminal_1", "terminal_4"])
        self.assertEqual([t["pane_id"] for t in agy_fresh], ["terminal_4"])

    def test_panes_csv_and_exclude_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()
                explicit = select_blast_targets(
                    "panemog",
                    panes_csv="terminal_3, 1, 99, 9, 0",
                )
                excluded = select_blast_targets(
                    "panemog",
                    all_panes=True,
                    exclude_csv="terminal_2, 4",
                )
                excluded_explicit = select_blast_targets(
                    "panemog",
                    panes_csv="1,2,3",
                    exclude_csv="2",
                )
                empty_csv = select_blast_targets("panemog", panes_csv=",")

        # 99 is floating -> included when explicitly targeted; 0 is plugin & 9 is suppressed -> skipped.
        self.assertEqual(
            [t["pane_id"] for t in explicit],
            ["terminal_1", "terminal_3", "terminal_99"],
        )
        self.assertEqual(
            [t["pane_id"] for t in excluded],
            ["terminal_1", "terminal_3", "terminal_5"],
        )
        self.assertEqual(
            [t["pane_id"] for t in excluded_explicit],
            ["terminal_1", "terminal_3"],
        )
        self.assertEqual(empty_csv, [])

    def test_patches_zellij_and_state_modules_directly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.zellij.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()
                targets = select_blast_targets("panemog", idle_only=True)
        self.assertEqual([t["pane_id"] for t in targets], ["terminal_2", "terminal_3"])


class BlastPromptTests(unittest.TestCase):
    TARGETS = [
        {
            "pane_id": "terminal_1",
            "agent": "agy",
            "status": "idle",
            "title": "stripe api",
            "cwd": "/repo/stripe",
        },
        {
            "pane_id": "2",
            "agent": "claude",
            "status": "idle",
            "title": "fix tests",
            "cwd": "/repo/tests",
        },
        {
            "pane_id": "terminal_3",
            "agent": "codex",
            "status": "fresh",
            "title": "",
            "cwd": "/repo/docs",
        },
    ]

    def test_blast_sends_staggers_and_records_history(self) -> None:
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                mock.patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
            ):
                results = blast_prompt(
                    "panemog",
                    self.TARGETS,
                    "run unit tests",
                    press_enter=True,
                    stagger_ms=150,
                    sleep_fn=sleeps.append,
                )

                events = read_history(session="panemog", limit=None)

        self.assertEqual(
            [c.args for c in mock_wc.call_args_list],
            [
                ("panemog", "terminal_1", "run unit tests"),
                ("panemog", "terminal_2", "run unit tests"),
                ("panemog", "terminal_3", "run unit tests"),
            ],
        )
        self.assertEqual(
            [c.args for c in mock_wb.call_args_list],
            [
                ("panemog", "terminal_1", 13),
                ("panemog", "terminal_2", 13),
                ("panemog", "terminal_3", 13),
            ],
        )
        self.assertEqual(sleeps, [0.15, 0.15])
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r["sent"] and r["ok"] for r in results))
        self.assertEqual([r["pane_id"] for r in results], ["terminal_1", "terminal_2", "terminal_3"])

        self.assertEqual(len(events), 3)
        self.assertTrue(all(ev["kind"] == "blast" for ev in events))
        self.assertEqual([ev["pane_id"] for ev in events], ["terminal_1", "terminal_2", "terminal_3"])
        self.assertEqual(events[0]["title"], "stripe api")
        self.assertEqual(events[2]["title"], "run unit tests")

    def test_no_enter_and_zero_stagger_and_single_target(self) -> None:
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                mock.patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
            ):
                res_zero = blast_prompt(
                    "panemog",
                    self.TARGETS[:2],
                    "draft prompt",
                    press_enter=False,
                    stagger_ms=0,
                    sleep_fn=sleeps.append,
                )
                res_one = blast_prompt(
                    "panemog",
                    self.TARGETS[:1],
                    "single",
                    press_enter=False,
                    stagger_ms=200,
                    sleep_fn=sleeps.append,
                )

        self.assertEqual(mock_wc.call_count, 3)
        mock_wb.assert_not_called()
        self.assertEqual(sleeps, [])
        self.assertEqual(len(res_zero), 2)
        self.assertEqual(len(res_one), 1)

    def test_dry_run_skips_send_sleep_and_history(self) -> None:
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.sender.send_to_pane") as mock_send,
                mock.patch("panemog.history.record_event") as mock_hist,
            ):
                results = blast_prompt(
                    "panemog",
                    self.TARGETS,
                    "echo hi",
                    dry_run=True,
                    stagger_ms=500,
                    sleep_fn=sleeps.append,
                )
                self.assertFalse(history_log_path().exists())

        mock_send.assert_not_called()
        mock_hist.assert_not_called()
        self.assertEqual(sleeps, [])
        self.assertEqual(len(results), 3)
        self.assertTrue(all((not r["sent"]) and r["ok"] for r in results))

    def test_partial_failure_records_only_successful_panes(self) -> None:
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.send_to_pane", side_effect=[True, False, True]),
            ):
                results = blast_prompt(
                    "panemog",
                    self.TARGETS,
                    "ping",
                    stagger_ms=50,
                    sleep_fn=sleeps.append,
                )
                events = read_history(session="panemog", limit=None)

        self.assertEqual(sleeps, [0.05, 0.05])
        self.assertEqual([(r["pane_id"], r["sent"], r["ok"]) for r in results], [
            ("terminal_1", True, True),
            ("terminal_2", False, False),
            ("terminal_3", True, True),
        ])
        self.assertEqual([ev["pane_id"] for ev in events], ["terminal_1", "terminal_3"])

    def test_blast_prompt_validation_errors(self) -> None:
        self.assertEqual(blast_prompt("panemog", [], "hi"), [])
        with self.assertRaises(ValueError):
            blast_prompt("panemog", self.TARGETS, "")
        with self.assertRaises(ValueError):
            blast_prompt("panemog", self.TARGETS, "hi", stagger_ms=-1)
        with self.assertRaises(ValueError):
            blast_prompt("panemog", [{"pane_id": ""}], "hi")


class InteractivePickerTests(unittest.TestCase):
    CANDIDATES = [
        {"pane_id": "terminal_1", "agent": "agy", "status": "working", "title": "one", "cwd": "/a"},
        {"pane_id": "terminal_2", "agent": "claude", "status": "idle", "title": "two", "cwd": "/b"},
        {"pane_id": "terminal_3", "agent": "claude", "status": "idle", "title": "three", "cwd": "/c"},
        {"pane_id": "terminal_4", "agent": "agy", "status": "fresh", "title": "four", "cwd": "/d"},
        {"pane_id": "terminal_5", "agent": "codex", "status": "idle", "title": "five", "cwd": "/e"},
    ]

    def test_number_and_range_selection_reprompts_on_invalid(self) -> None:
        buf = io.StringIO()
        responses = iter(["0", "5-2", "abc", "1,3-5"])
        chosen = pick_targets_interactively(
            self.CANDIDATES,
            input_fn=lambda _: next(responses),
            out=buf,
        )
        self.assertEqual(
            [c["pane_id"] for c in chosen],
            ["terminal_1", "terminal_3", "terminal_4", "terminal_5"],
        )
        self.assertIn("Select target panes", buf.getvalue())
        self.assertIn("out of bounds", buf.getvalue())

    def test_all_and_cancel_and_eof_and_empty_candidates(self) -> None:
        buf = io.StringIO()
        chosen_all = pick_targets_interactively(
            self.CANDIDATES,
            input_fn=lambda _: "a",
            out=buf,
        )
        self.assertEqual(len(chosen_all), 5)

        chosen_q = pick_targets_interactively(
            self.CANDIDATES,
            input_fn=lambda _: "q",
            out=buf,
        )
        self.assertEqual(chosen_q, [])

        def _raise_eof(_: str) -> str:
            raise EOFError

        chosen_eof = pick_targets_interactively(self.CANDIDATES, input_fn=_raise_eof, out=buf)
        self.assertEqual(chosen_eof, [])

        def _raise_kbd(_: str) -> str:
            raise KeyboardInterrupt

        chosen_kbd = pick_targets_interactively(self.CANDIDATES, input_fn=_raise_kbd, out=buf)
        self.assertEqual(chosen_kbd, [])

        chosen_dedup = pick_targets_interactively(
            self.CANDIDATES,
            input_fn=lambda _: " 3 , 1 , 3 ",
            out=buf,
        )
        self.assertEqual([c["pane_id"] for c in chosen_dedup], ["terminal_1", "terminal_3"])
        self.assertEqual(pick_targets_interactively([], input_fn=lambda _: "a", out=buf), [])

    def test_pick_targets_with_session_name_and_exclude(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()
                buf = io.StringIO()
                chosen = pick_targets_interactively(
                    "panemog",
                    exclude_csv="1,5",
                    input_fn=lambda _: "all",
                    out=buf,
                )
        self.assertEqual(
            [c["pane_id"] for c in chosen],
            ["terminal_2", "terminal_3", "terminal_4"],
        )


class CmdBlastTests(unittest.TestCase):
    def _parse(self, argv: list[str]) -> argparse.Namespace:
        return build_blast_parser().parse_args(argv)

    def test_cli_filters_dry_run_no_enter_stagger_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
                mock.patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                mock.patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
                mock.patch("panemog.blast.time.sleep") as mock_sleep,
            ):
                _seed_sample_states()

                dry_out = io.StringIO()
                with redirect_stdout(dry_out):
                    rc_dry = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--idle",
                                "--prompt",
                                "/compact",
                                "--dry-run",
                                "--json",
                            ]
                        )
                    )
                self.assertEqual(rc_dry, 0)
                mock_wc.assert_not_called()
                mock_wb.assert_not_called()
                mock_sleep.assert_not_called()
                dry_payload = json.loads(dry_out.getvalue())
                self.assertTrue(dry_payload["dry_run"])
                self.assertEqual(dry_payload["prompt"], "/compact")
                self.assertEqual(
                    [p["pane_id"] for p in dry_payload["panes"]],
                    ["terminal_2", "terminal_3"],
                )
                self.assertTrue(all((not p["sent"]) and p["ok"] for p in dry_payload["panes"]))

                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--all",
                                "--exclude",
                                "1,5",
                                "--no-enter",
                                "--stagger-ms",
                                "25",
                                "--prompt",
                                "status?",
                                "--json",
                            ]
                        )
                    )
                self.assertEqual(rc, 0)
                self.assertEqual(
                    [c.args for c in mock_wc.call_args_list],
                    [
                        ("panemog", "terminal_2", "status?"),
                        ("panemog", "terminal_3", "status?"),
                        ("panemog", "terminal_4", "status?"),
                    ],
                )
                mock_wb.assert_not_called()
                self.assertEqual([c.args for c in mock_sleep.call_args_list], [(0.025,), (0.025,)])
                payload = json.loads(out.getvalue())
                self.assertFalse(payload["press_enter"])
                self.assertEqual(payload["stagger_ms"], 25)
                self.assertEqual(payload["count"], 3)
                self.assertEqual(
                    [p["pane_id"] for p in payload["panes"]],
                    ["terminal_2", "terminal_3", "terminal_4"],
                )

                history_events = read_history(session="panemog", limit=None)
                self.assertEqual(len(history_events), 3)

    def test_cli_reads_prompt_from_stdin_and_interactive_tty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
                mock.patch("panemog.sender.write_chars", return_value=True) as mock_wc,
                mock.patch("panemog.sender.write_bytes", return_value=True) as mock_wb,
                mock.patch("panemog.blast.time.sleep"),
            ):
                _seed_sample_states()

                # Piped stdin with --fresh
                with (
                    mock.patch("sys.stdin", io.StringIO("hello from stdin\n")),
                    redirect_stdout(io.StringIO()) as out_pipe,
                ):
                    rc_pipe = cmd_blast(
                        argparse.Namespace(
                            session="panemog",
                            config=missing_cfg,
                            fresh=True,
                        )
                    )
                self.assertEqual(rc_pipe, 0)
                self.assertIn("Blasted to 1 pane: terminal_4", out_pipe.getvalue())
                mock_wc.assert_called_once_with("panemog", "terminal_4", "hello from stdin")
                mock_wb.assert_called_once_with("panemog", "terminal_4", 13)

                mock_wc.reset_mock()
                mock_wb.reset_mock()

                # TTY fallback: no filter flags -> interactive picker + interactive input()
                out_tty = io.StringIO()
                with (
                    redirect_stdout(out_tty),
                    mock.patch("sys.stdin.isatty", return_value=True),
                    mock.patch("sys.stdout.isatty", return_value=True),
                    mock.patch("builtins.input", side_effect=["2,4", "tty prompt"]),
                ):
                    rc_tty = cmd_blast(
                        argparse.Namespace(
                            session="panemog",
                            config=missing_cfg,
                        )
                    )
                self.assertEqual(rc_tty, 0)
                self.assertIn("Blasted to 2 panes: terminal_2, terminal_4", out_tty.getvalue())
                self.assertEqual(
                    [c.args for c in mock_wc.call_args_list],
                    [
                        ("panemog", "terminal_2", "tty prompt"),
                        ("panemog", "terminal_4", "tty prompt"),
                    ],
                )

    def test_cli_tty_cancel_and_dry_run_text_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
                mock.patch("panemog.sender.write_chars", return_value=True) as mock_wc,
            ):
                _seed_sample_states()
                out_cancel = io.StringIO()
                with (
                    redirect_stdout(out_cancel),
                    mock.patch("sys.stdin.isatty", return_value=True),
                    mock.patch("sys.stdout.isatty", return_value=True),
                    mock.patch("builtins.input", return_value="q"),
                ):
                    rc_cancel = cmd_blast(
                        argparse.Namespace(session="panemog", config=missing_cfg)
                    )
                self.assertEqual(rc_cancel, 0)
                self.assertIn("Cancelled.", out_cancel.getvalue())
                mock_wc.assert_not_called()

                out_dry = io.StringIO()
                with redirect_stdout(out_dry):
                    rc_dry = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--agent",
                                "claude",
                                "--prompt",
                                "check status",
                                "--dry-run",
                            ]
                        )
                    )
                self.assertEqual(rc_dry, 0)
                self.assertIn("[dry-run] Would blast to 2 panes", out_dry.getvalue())
                self.assertIn("terminal_2 (claude, idle) - fix tests", out_dry.getvalue())

    def test_cli_error_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=SAMPLE_PANES),
            ):
                _seed_sample_states()

                # Non-TTY with no filter flag -> exit 2
                with (
                    mock.patch("sys.stdin", io.StringIO("hi")),
                    mock.patch("sys.stdout.isatty", return_value=False),
                    redirect_stderr(io.StringIO()) as err,
                ):
                    rc_nofilter = cmd_blast(
                        self._parse(["-s", "panemog", "--config", missing_cfg, "--prompt", "hi"])
                    )
                self.assertEqual(rc_nofilter, 2)
                self.assertIn("Specify a target filter", err.getvalue())

                # Empty --prompt -> exit 2
                with redirect_stderr(io.StringIO()):
                    rc_empty_prompt = cmd_blast(
                        self._parse(
                            ["-s", "panemog", "--config", missing_cfg, "--all", "--prompt", "  "]
                        )
                    )
                self.assertEqual(rc_empty_prompt, 2)

                # Empty stdin when --prompt omitted -> exit 2
                with (
                    mock.patch("sys.stdin", io.StringIO("")),
                    redirect_stderr(io.StringIO()),
                ):
                    rc_empty_stdin = cmd_blast(
                        self._parse(["-s", "panemog", "--config", missing_cfg, "--all"])
                    )
                self.assertEqual(rc_empty_stdin, 2)

                # Negative --stagger-ms -> exit 2 (with --json)
                out_bad_stagger = io.StringIO()
                with redirect_stdout(out_bad_stagger):
                    rc_stagger = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--all",
                                "--prompt",
                                "hi",
                                "--stagger-ms",
                                "-5",
                                "--json",
                            ]
                        )
                    )
                self.assertEqual(rc_stagger, 2)
                self.assertIn("error", json.loads(out_bad_stagger.getvalue()))

                # No matching panes -> exit 1
                with redirect_stderr(io.StringIO()):
                    rc_nomatch = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--panes",
                                "999",
                                "--prompt",
                                "hi",
                            ]
                        )
                    )
                self.assertEqual(rc_nomatch, 1)

                # Partial failure -> exit 1
                with (
                    mock.patch("panemog.sender.write_chars", side_effect=[True, False]),
                    mock.patch("panemog.sender.write_bytes", return_value=True),
                    mock.patch("panemog.blast.time.sleep"),
                    redirect_stdout(io.StringIO()),
                    redirect_stderr(io.StringIO()) as err_fail,
                ):
                    rc_partial = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--idle",
                                "--prompt",
                                "hi",
                            ]
                        )
                    )
                self.assertEqual(rc_partial, 1)
                self.assertIn("terminal_3", err_fail.getvalue())

                # Partial failure with --json -> exit 1 + valid JSON
                out_partial_json = io.StringIO()
                with (
                    mock.patch("panemog.sender.write_chars", side_effect=[True, False]),
                    mock.patch("panemog.sender.write_bytes", return_value=True),
                    mock.patch("panemog.blast.time.sleep"),
                    redirect_stdout(out_partial_json),
                ):
                    rc_partial_json = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--idle",
                                "--prompt",
                                "hi",
                                "--json",
                            ]
                        )
                    )
                self.assertEqual(rc_partial_json, 1)
                partial_payload = json.loads(out_partial_json.getvalue())
                self.assertEqual(
                    [(p["pane_id"], p["ok"]) for p in partial_payload["panes"]],
                    [("terminal_2", True), ("terminal_3", False)],
                )

                # RuntimeError from send_to_pane -> exit 1
                with (
                    mock.patch("panemog.blast.send_to_pane", side_effect=RuntimeError("send boom")),
                    redirect_stderr(io.StringIO()) as err_send,
                ):
                    rc_send_err = cmd_blast(
                        self._parse(
                            [
                                "-s",
                                "panemog",
                                "--config",
                                missing_cfg,
                                "--idle",
                                "--prompt",
                                "hi",
                            ]
                        )
                    )
                self.assertEqual(rc_send_err, 1)
                self.assertIn("send boom", err_send.getvalue())

                # TTY EOF on interactive Prompt input -> exit 1
                with (
                    redirect_stdout(io.StringIO()),
                    redirect_stderr(io.StringIO()),
                    mock.patch("sys.stdin.isatty", return_value=True),
                    mock.patch("sys.stdout.isatty", return_value=True),
                    mock.patch("builtins.input", side_effect=["1", EOFError]),
                ):
                    rc_eof_prompt = cmd_blast(
                        argparse.Namespace(session="panemog", config=missing_cfg)
                    )
                self.assertEqual(rc_eof_prompt, 1)

            # TTY fallback with no eligible panes -> exit 1
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", return_value=[SAMPLE_PANES[0], SAMPLE_PANES[2]]),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as err_no_eligible,
                mock.patch("sys.stdin.isatty", return_value=True),
                mock.patch("sys.stdout.isatty", return_value=True),
            ):
                rc_no_elig = cmd_blast(
                    argparse.Namespace(session="panemog", config=missing_cfg)
                )
            self.assertEqual(rc_no_elig, 1)
            self.assertIn("No eligible panes", err_no_eligible.getvalue())

            # RuntimeError from list_panes -> exit 1
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.blast.list_panes", side_effect=RuntimeError("zellij missing")),
                redirect_stderr(io.StringIO()) as err_rt,
            ):
                rc_rt = cmd_blast(
                    self._parse(
                        [
                            "-s",
                            "panemog",
                            "--config",
                            missing_cfg,
                            "--all",
                            "--prompt",
                            "hi",
                        ]
                    )
                )
            self.assertEqual(rc_rt, 1)
            self.assertIn("zellij missing", err_rt.getvalue())


if __name__ == "__main__":
    unittest.main()
