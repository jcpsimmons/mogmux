import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from panemog.cli import main
from panemog.peek import resolve_single_pane, strip_ansi, tail_pane_output
from panemog.state import save_pane_state
from panemog.zellij import dump_screen


class _FakeTTYStream(io.StringIO):
    def __init__(self, initial: str = "", *, tty: bool = True) -> None:
        super().__init__(initial)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class ZellijDumpScreenTests(unittest.TestCase):
    def test_dump_screen_command_all_flags(self) -> None:
        ok_res = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="line 1\nline 2\n", stderr=""
        )
        with (
            patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            patch("panemog.zellij.subprocess.run", return_value=ok_res) as mock_run,
        ):
            out = dump_screen("panemog", "terminal_3", full=True, ansi=True)

        self.assertEqual(out, "line 1\nline 2\n")
        mock_run.assert_called_once()
        self.assertEqual(
            mock_run.call_args.args[0],
            [
                "/usr/bin/zellij",
                "--session",
                "panemog",
                "action",
                "dump-screen",
                "-p",
                "terminal_3",
                "-f",
                "-a",
            ],
        )
        self.assertTrue(mock_run.call_args.kwargs["capture_output"])
        self.assertTrue(mock_run.call_args.kwargs["text"])
        self.assertEqual(mock_run.call_args.kwargs["timeout"], 5)

    def test_dump_screen_command_minimal(self) -> None:
        ok_res = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="focused screen\n", stderr=""
        )
        with (
            patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
            patch("panemog.zellij.subprocess.run", return_value=ok_res) as mock_run,
        ):
            out = dump_screen(None)

        self.assertEqual(out, "focused screen\n")
        self.assertEqual(
            mock_run.call_args.args[0],
            ["/usr/bin/zellij", "action", "dump-screen"],
        )

    def test_dump_screen_failure_logs_stderr_and_returns_empty(self) -> None:
        fail_res = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="ignored", stderr="pane terminal_99 missing\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
                patch("panemog.zellij.subprocess.run", return_value=fail_res),
            ):
                out = dump_screen("panemog", "terminal_99")
            self.assertEqual(out, "")
            log_text = (Path(tmp) / "log").read_text(encoding="utf-8")
            self.assertIn("dump-screen failed rc=1", log_text)
            self.assertIn("pane terminal_99 missing", log_text)

    def test_dump_screen_missing_binary_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.zellij.find_zellij", return_value=None),
            ):
                self.assertEqual(dump_screen("panemog", "terminal_1"), "")

            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                patch("panemog.zellij.find_zellij", return_value="/usr/bin/zellij"),
                patch(
                    "panemog.zellij.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="zellij", timeout=5),
                ),
            ):
                self.assertEqual(dump_screen("panemog", "terminal_1"), "")


class TailPaneOutputTests(unittest.TestCase):
    def test_strip_ansi_csi_osc_and_charset(self) -> None:
        raw = (
            "\x1b]0;agent title\x07"
            "\x1b[1;32m✓\x1b[0m \x1b[38;5;214mpassed\x1b[0m "
            "\x1b]8;;https://example.com\x1b\\link\x1b]8;;\x1b\\"
            "\x1b(B\x1b=\x1b>\x1b[?25l"
        )
        self.assertEqual(strip_ansi(raw), "✓ passed link")

    def test_tail_pane_output_strips_ansi_and_trailing_clutter(self) -> None:
        raw = (
            "\n   \n"
            "\x1b[36mline 1   \x1b[0m\n"
            "\x1b[36mline 2\x1b[0m\n"
            "────────────────────────\n"
            "line 3   \n"
            "line 4\t\n"
            "\x1b[90m────────────────────────\x1b[0m\n"
            "========================\n"
            "╰──────────────────────╯\n"
            "   \n\n"
        )
        # With lines=3: keeps internal divider before line 3/4, drops trailing clutter
        self.assertEqual(
            tail_pane_output(raw, lines=3),
            ["────────────────────────", "line 3", "line 4"],
        )
        self.assertEqual(tail_pane_output(raw, lines=2), ["line 3", "line 4"])

    def test_tail_pane_output_keep_ansi_and_edge_cases(self) -> None:
        raw = "\x1b[31merror line\x1b[0m   \n\x1b[90m────────\x1b[0m\n\x1b[0m   \n"
        self.assertEqual(
            tail_pane_output(raw, lines=5, keep_ansi=True),
            ["\x1b[31merror line\x1b[0m"],
        )
        self.assertEqual(tail_pane_output("a\r\nspin1\rspin2\r\n   \n", lines=5), ["a", "spin2"])
        self.assertEqual(tail_pane_output("\n\n────\n----\n", lines=5), [])
        self.assertEqual(tail_pane_output("abc", lines=0), [])

    def test_tail_pane_output_trims_leading_blank_inside_slice(self) -> None:
        raw = "header\n\nline a\nline b\n"
        self.assertEqual(tail_pane_output(raw, lines=3), ["line a", "line b"])


class ResolveSinglePaneTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_suppressed": False, "is_focused": False, "title": "tab-bar"},
        {"id": 9, "is_plugin": False, "is_suppressed": True, "is_focused": True, "title": "hidden"},
        {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "zsh"},
        {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": True, "title": "issue 3 oauth"},
        {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "auth"},
    ]
    STATES = {
        "1": {"pane_id": "1", "agent": "agy", "status": "working", "title": "stripe webhook"},
        "terminal_2": {"pane_id": "terminal_2", "agent": "claude", "status": "waiting", "title": "oauth fix"},
        "3": {"pane_id": "3", "agent": "codex", "status": "idle", "title": "auth"},
    }

    def test_default_returns_focused_or_first(self) -> None:
        focused = resolve_single_pane(self.PANES, self.STATES, None)
        self.assertIsNotNone(focused)
        self.assertEqual(focused["id"], 2)

        unfocused_panes = [{**p, "is_focused": False} for p in self.PANES]
        first = resolve_single_pane(unfocused_panes, self.STATES, None)
        self.assertIsNotNone(first)
        self.assertEqual(first["id"], 1)

        self.assertIsNone(resolve_single_pane([], self.STATES, None))

    def test_id_match_precedes_title_substring(self) -> None:
        # Pane 2 live title has "issue 3", but ID "3" must match pane 3 first.
        by_num = resolve_single_pane(self.PANES, self.STATES, "3")
        self.assertEqual(by_num["id"], 3)

        by_term = resolve_single_pane(self.PANES, self.STATES, "terminal_2")
        self.assertEqual(by_term["id"], 2)

    def test_title_substring_case_insensitive(self) -> None:
        by_state_title = resolve_single_pane(self.PANES, self.STATES, "STRIPE")
        self.assertEqual(by_state_title["id"], 1)

        # Exact title "auth" prefers pane 3 over substring "oauth" in pane 2
        by_exact = resolve_single_pane(self.PANES, self.STATES, "AUTH")
        self.assertEqual(by_exact["id"], 3)

        self.assertIsNone(resolve_single_pane(self.PANES, self.STATES, "nonexistent"))


class CmdPeekTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_suppressed": False, "is_focused": False, "title": "tab-bar"},
        {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "🔵 ● stripe"},
        {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": True, "title": "🟠 ! tests"},
    ]

    def _seed_states(self, session: str = "panemog") -> None:
        save_pane_state(
            session,
            "1",
            {
                "pane_id": "1",
                "session": session,
                "agent": "agy",
                "status": "working",
                "title": "stripe webhook",
                "updated": 100.0,
            },
        )
        save_pane_state(
            session,
            "terminal_2",
            {
                "pane_id": "terminal_2",
                "session": session,
                "agent": "claude",
                "status": "waiting",
                "title": "fix failing tests",
                "updated": 200.0,
            },
        )

    def test_peek_focused_default_and_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                mock_dump = stack.enter_context(
                    patch(
                        "panemog.peek.dump_screen",
                        return_value="\x1b[32mline 1\x1b[0m\nline 2\nline 3\n───\n\n",
                    )
                )
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = main(["peek", "--config", cfg_path, "-n", "2", "--full", "--ansi"])

            self.assertEqual(rc, 0)
            mock_dump.assert_called_once_with("panemog", "terminal_2", full=True, ansi=True)
            rendered = out.getvalue()
            self.assertIn("=== Pane 2 · fix failing tests ===", rendered)
            self.assertIn("line 2\nline 3", rendered)
            self.assertNotIn("line 1", rendered)

    def test_peek_by_id_title_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states("dev")
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                mock_dump = stack.enter_context(
                    patch(
                        "panemog.peek.dump_screen",
                        return_value="\x1b[33mstripe retry ok\x1b[0m\nready\n\n",
                    )
                )
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = main(["peek", "stripe", "-s", "dev", "--config", cfg_path, "--json"])

            self.assertEqual(rc, 0)
            mock_dump.assert_called_once_with("dev", "terminal_1", full=False, ansi=False)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["session"], "dev")
            self.assertEqual(payload["pane_id"], "1")
            self.assertEqual(payload["term_id"], "terminal_1")
            self.assertEqual(payload["agent"], "agy")
            self.assertEqual(payload["status"], "working")
            self.assertEqual(payload["title"], "stripe webhook")
            self.assertEqual(payload["lines"], ["stripe retry ok", "ready"])
            self.assertEqual(payload["line_count"], 2)

            # Top-level -s flag before subcommand is also respected
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                mock_dump2 = stack.enter_context(
                    patch("panemog.peek.dump_screen", return_value="top level session\n")
                )
                out2 = io.StringIO()
                stack.enter_context(redirect_stdout(out2))
                rc2 = main(["-s", "dev", "peek", "1", "--config", cfg_path])
            self.assertEqual(rc2, 0)
            mock_dump2.assert_called_once_with("dev", "terminal_1", full=False, ansi=False)

    def test_peek_interactive_picker_number_enter_and_quit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.peek.dump_screen", return_value="picked pane output\n")
                )
                fake_in = _FakeTTYStream("bad\n1\n", tty=True)
                fake_out = _FakeTTYStream("", tty=True)
                stack.enter_context(patch("sys.stdin", fake_in))
                stack.enter_context(patch("sys.stdout", fake_out))
                rc = main(["peek", "--config", cfg_path])

            self.assertEqual(rc, 0)
            text = fake_out.getvalue()
            self.assertIn("1) Pane 1 · stripe webhook", text)
            self.assertIn("2) Pane 2 · fix failing tests", text)
            self.assertIn("Enter a number between 1 and 2", text)
            self.assertIn("=== Pane 1 · stripe webhook ===", text)
            self.assertIn("picked pane output", text)

            # Empty Enter selects focused pane (Pane 2)
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.peek.dump_screen", return_value="focused output\n")
                )
                fake_in = _FakeTTYStream("\n", tty=True)
                fake_out = _FakeTTYStream("", tty=True)
                stack.enter_context(patch("sys.stdin", fake_in))
                stack.enter_context(patch("sys.stdout", fake_out))
                rc_enter = main(["peek", "--config", cfg_path])
            self.assertEqual(rc_enter, 0)
            self.assertIn("=== Pane 2 · fix failing tests ===", fake_out.getvalue())

            # 'q' cancels cleanly without calling dump_screen
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                mock_dump = stack.enter_context(patch("panemog.peek.dump_screen"))
                fake_in = _FakeTTYStream("q\n", tty=True)
                fake_out = _FakeTTYStream("", tty=True)
                stack.enter_context(patch("sys.stdin", fake_in))
                stack.enter_context(patch("sys.stdout", fake_out))
                rc_quit = main(["peek", "--config", cfg_path])
            self.assertEqual(rc_quit, 0)
            mock_dump.assert_not_called()

    def test_peek_wait_flag_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.peek.dump_screen", return_value=""))
                mock_wait = stack.enter_context(patch("panemog.peek._wait_for_dismiss"))
                fake_in = _FakeTTYStream("", tty=True)
                fake_out = _FakeTTYStream("", tty=True)
                stack.enter_context(patch("sys.stdin", fake_in))
                stack.enter_context(patch("sys.stdout", fake_out))
                rc = main(["peek", "1", "--wait", "--config", cfg_path])
            self.assertEqual(rc, 0)
            self.assertIn("(no output)", fake_out.getvalue())
            mock_wait.assert_called_once()

            # Missing target returns 1
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                err = io.StringIO()
                stack.enter_context(redirect_stderr(err))
                rc_miss = main(["peek", "99", "--config", cfg_path])
            self.assertEqual(rc_miss, 1)
            self.assertIn("No matching pane", err.getvalue())

            # Invalid --lines returns 2
            err2 = io.StringIO()
            with redirect_stderr(err2):
                rc_bad = main(["peek", "1", "-n", "0", "--config", cfg_path])
            self.assertEqual(rc_bad, 2)


class CmdDigestTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_suppressed": False, "is_focused": False, "title": "tab-bar"},
        {"id": 1, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "working pane"},
        {"id": 2, "is_plugin": False, "is_suppressed": False, "is_focused": True, "title": "waiting pane"},
        {"id": 3, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "done flash pane"},
        {"id": 4, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "idle pane"},
        {"id": 5, "is_plugin": False, "is_suppressed": False, "is_focused": False, "title": "zsh"},
    ]

    def _seed_states(self, session: str = "panemog", now: float = 1000.0) -> None:
        save_pane_state(
            session,
            "1",
            {
                "pane_id": "1",
                "session": session,
                "agent": "agy",
                "status": "working",
                "title": "build api",
                "updated": now - 10,
                "status_since": now - 10,
            },
        )
        save_pane_state(
            session,
            "2",
            {
                "pane_id": "2",
                "session": session,
                "agent": "claude",
                "status": "waiting",
                "title": "approve bash",
                "flash_mode": "waiting",
                "flash_token": "tok2",
                "updated": now - 120,
                "status_since": now - 120,
            },
        )
        save_pane_state(
            session,
            "3",
            {
                "pane_id": "3",
                "session": session,
                "agent": "codex",
                "status": "idle",
                "title": "refactor cli",
                "flash_mode": "done",
                "flash_token": "tok3",
                "updated": now - 45,
                "status_since": now - 45,
            },
        )
        save_pane_state(
            session,
            "4",
            {
                "pane_id": "4",
                "session": session,
                "agent": "agy",
                "status": "idle",
                "title": "stripe fix",
                "updated": now - 30,
                "status_since": now - 30,
            },
        )
        # Pane 5 intentionally has no saved state (untracked shell)

    def _mock_dump(self, _session: str | None, pane_id: str | None = None, **_kwargs: object) -> str:
        outputs = {
            "terminal_1": "compiling crate...\nstep 2/5\n",
            "terminal_2": "Run rm -rf dist/?\nAllow this tool? [y/N]\n──────\n",
            "terminal_3": "Edited 3 files\nAll 42 tests passed.\n\n",
            "terminal_4": "line a\nline b\nline c\nline d\nline e\n",
            "terminal_5": "$ git status\nnothing to commit\n",
        }
        return outputs.get(str(pane_id), "")

    def test_digest_default_filters_waiting_done_idle_in_priority_order(self) -> None:
        now = 1000.0
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states(now=now)
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.peek.dump_screen", side_effect=self._mock_dump))
                stack.enter_context(patch("panemog.peek.time.time", return_value=now))
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = main(["digest", "--lines", "2", "--config", cfg_path, "--json"])

            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertFalse(payload["all"])
            self.assertEqual(payload["lines"], 2)
            # Waiting (2), flashing done (3), idle (4); skips working (1) and untracked (5)
            self.assertEqual([p["pane_id"] for p in payload["panes"]], ["2", "3", "4"])
            self.assertEqual(payload["panes"][0]["age"], "2m")
            self.assertEqual(payload["panes"][0]["lines"], ["Run rm -rf dist/?", "Allow this tool? [y/N]"])
            self.assertEqual(payload["panes"][2]["lines"], ["line d", "line e"])

    def test_digest_all_includes_working_and_untracked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.peek.dump_screen", side_effect=self._mock_dump))
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = main(["digest", "--all", "--config", cfg_path])

            self.assertEqual(rc, 0)
            rendered = out.getvalue()
            self.assertIn("Session: panemog (5 panes)", rendered)
            self.assertIn("Pane 2 · approve bash [claude · waiting", rendered)
            self.assertIn("Pane 3 · refactor cli [codex · ready", rendered)
            self.assertIn("Pane 1 · build api [agy · working", rendered)
            self.assertIn("Pane 5 · zsh", rendered)
            self.assertIn("nothing to commit", rendered)

    def test_digest_summarize_uses_providers_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '[summarizer]\nproviders = ["heuristic"]\n',
                encoding="utf-8",
            )
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.peek.dump_screen", side_effect=self._mock_dump))
                mock_sum = stack.enter_context(
                    patch(
                        "panemog.peek.summarize_with_providers",
                        side_effect=[
                            ("confirm rm dist", "llm"),
                            (None, "none"),
                            ("stripe tests ok", "heuristic"),
                        ],
                    )
                )
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = main(["digest", "--summarize", "--config", str(cfg_path), "--json"])

            self.assertEqual(rc, 0)
            self.assertEqual(mock_sum.call_count, 3)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["summarize"])
            self.assertEqual(payload["panes"][0]["summary"], "confirm rm dist")
            self.assertEqual(payload["panes"][0]["summary_source"], "llm")
            # Second pane fell back to last meaningful tail line when summarizer returned None
            self.assertEqual(payload["panes"][1]["summary"], "All 42 tests passed.")
            self.assertEqual(payload["panes"][1]["summary_source"], "tail")
            self.assertEqual(payload["panes"][2]["summary"], "stripe tests ok")

    def test_digest_summarize_text_output_and_empty_case(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '[summarizer]\nproviders = ["heuristic"]\n',
                encoding="utf-8",
            )
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.peek.dump_screen", side_effect=self._mock_dump))
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = main(["digest", "--summarize", "--config", str(cfg_path)])

            self.assertEqual(rc, 0)
            self.assertIn("Summary:", out.getvalue())

            # Empty attention set returns 0 gracefully
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                stack.enter_context(
                    patch(
                        "panemog.peek.list_panes",
                        return_value=[self.PANES[1]],
                    )
                )
                out_empty = io.StringIO()
                stack.enter_context(redirect_stdout(out_empty))
                rc_empty = main(["digest", "--config", str(cfg_path)])
            self.assertEqual(rc_empty, 0)
            self.assertIn("No waiting, ready, or idle panes", out_empty.getvalue())

            # Empty dump_screen skips summarize_with_providers
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.peek.list_panes", return_value=[self.PANES[2]]))
                stack.enter_context(patch("panemog.peek.dump_screen", return_value=""))
                mock_sum = stack.enter_context(patch("panemog.peek.summarize_with_providers"))
                out_blank = io.StringIO()
                stack.enter_context(redirect_stdout(out_blank))
                rc_blank = main(["digest", "--summarize", "--config", str(cfg_path), "--json"])
            self.assertEqual(rc_blank, 0)
            mock_sum.assert_not_called()
            blank_payload = json.loads(out_blank.getvalue())
            self.assertEqual(blank_payload["panes"][0]["summary"], "")
            self.assertEqual(blank_payload["panes"][0]["summary_source"], "none")

            err = io.StringIO()
            with redirect_stderr(err):
                rc_bad = main(["digest", "--lines", "0", "--config", str(cfg_path)])
            self.assertEqual(rc_bad, 2)


if __name__ == "__main__":
    unittest.main()
