import argparse
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from panemog.history import read_history
from panemog.relay import (
    SelfRelayError,
    build_relay_payload,
    cmd_relay,
    configure_relay_parser,
    relay_between_panes,
)
from panemog.state import save_pane_state


def _make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mog relay")
    return configure_relay_parser(parser)


class BuildRelayPayloadTests(unittest.TestCase):
    def test_formats_metadata_cleaned_scrollback_prefix_and_diff(self) -> None:
        meta = {
            "pane_id": "2",
            "term_id": "terminal_2",
            "agent": "claude",
            "title": "oauth fix",
            "cwd": "/Users/dev/callbridge",
        }
        raw_lines = [
            "",
            "\x1b[32mPASS\x1b[0m auth tests   ",
            "spin1\rfinal status line",
            "",
        ]
        diff = "\x1b[31m-old\x1b[0m\n\x1b[32m+new\x1b[0m\n"

        payload = build_relay_payload(
            meta,
            raw_lines,
            git_diff_text=diff,
            prompt_prefix="Take over the remaining test cleanup.",
            max_chars=4000,
        )

        self.assertTrue(payload.startswith("Take over the remaining test cleanup."))
        self.assertIn("Pane 2 (terminal_2)", payload)
        self.assertIn("- Agent: claude", payload)
        self.assertIn("- Title: oauth fix", payload)
        self.assertIn("- CWD: /Users/dev/callbridge", payload)
        self.assertIn("PASS auth tests\nfinal status line", payload)
        self.assertIn("### Git Diff (HEAD)", payload)
        self.assertIn("```diff\n-old\n+new\n```", payload)
        self.assertNotIn("\x1b[", payload)
        self.assertNotIn("spin1", payload)

    def test_omits_diff_when_empty_and_uses_safe_fence(self) -> None:
        meta = {"pane_id": "1", "agent": "codex", "title": "docs", "cwd": "/tmp/repo"}
        payload = build_relay_payload(
            meta,
            ["example:", "```python", "print('hi')", "```"],
            git_diff_text="   \n\t ",
        )
        self.assertNotIn("Git Diff", payload)
        self.assertIn("````\nexample:", payload)
        self.assertIn("- Agent: codex", payload)

        empty_payload = build_relay_payload({}, [])
        self.assertIn("## Handoff Context", empty_payload)
        self.assertIn("(no output)", empty_payload)

    def test_truncation_respects_max_chars_and_preserves_recent_tail_and_diff(self) -> None:
        meta = {
            "pane_id": "3",
            "agent": "agy",
            "title": "long task",
            "cwd": "/Users/dev/panemog",
        }
        lines = [f"scrollback line {i:03d}: " + ("x" * 40) for i in range(60)]
        diff = "\n".join(
            [
                "diff --git a/app.py b/app.py",
                "--- a/app.py",
                "+++ b/app.py",
                "@@ -1,4 +1,4 @@",
                *[f"+added_line_{i} = 'value'" for i in range(80)],
            ]
        )

        payload = build_relay_payload(
            meta,
            lines,
            git_diff_text=diff,
            prompt_prefix="Continue from here.",
            max_chars=650,
        )

        self.assertLessEqual(len(payload), 650)
        self.assertIn("Continue from here.", payload)
        self.assertIn("- Agent: agy", payload)
        self.assertIn("- Title: long task", payload)
        self.assertIn("... [older output truncated]", payload)
        self.assertIn("scrollback line 059:", payload)
        self.assertIn("### Git Diff (HEAD)", payload)
        self.assertIn("diff --git a/app.py b/app.py", payload)
        self.assertIn("... [diff truncated]", payload)

    def test_truncation_extreme_small_max_chars_bounds(self) -> None:
        meta = {"pane_id": "1", "agent": "claude", "title": "tiny", "cwd": "/tmp"}
        lines = ["line " + ("a" * 200)]

        for limit in (120, 40, 16, 5, 1, 0):
            payload = build_relay_payload(meta, lines, git_diff_text="diff\n+x\n", max_chars=limit)
            self.assertLessEqual(len(payload), limit)
        self.assertEqual(build_relay_payload(meta, lines, max_chars=0), "")

    def test_truncation_scrollback_only_and_diff_only(self) -> None:
        meta = {"pane_id": "1", "agent": "claude", "title": "only", "cwd": "/tmp"}
        lines = [f"entry {i:02d} " + ("z" * 30) for i in range(25)]
        p_scroll = build_relay_payload(meta, lines, max_chars=300)
        self.assertLessEqual(len(p_scroll), 300)
        self.assertIn("entry 24", p_scroll)
        self.assertIn("... [older output truncated]", p_scroll)

        diff = "\n".join(f"+row_{i} = {i}" for i in range(60))
        p_diff = build_relay_payload(meta, [], git_diff_text=diff, max_chars=300)
        self.assertLessEqual(len(p_diff), 300)
        self.assertIn("+row_0 = 0", p_diff)
        self.assertIn("... [diff truncated]", p_diff)


class RelayBetweenPanesTests(unittest.TestCase):
    PANES = [
        {"id": 0, "is_plugin": True, "is_suppressed": False, "is_focused": False, "title": "tab-bar"},
        {"id": 9, "is_plugin": False, "is_suppressed": True, "is_focused": False, "title": "hidden"},
        {
            "id": 1,
            "is_plugin": False,
            "is_suppressed": False,
            "is_focused": False,
            "title": "🔵 ● stripe webhook",
            "terminal_command": "mog _pane --agent agy --slot 1 --cwd /tmp/stripe-repo",
        },
        {
            "id": 2,
            "is_plugin": False,
            "is_suppressed": False,
            "is_focused": True,
            "title": "🟠 ! oauth fix",
        },
        {
            "id": 3,
            "is_plugin": False,
            "is_suppressed": False,
            "is_focused": False,
            "title": "🟢 ✓ write tests",
        },
    ]

    def _seed_states(self, session: str = "panemog", *, pane2_cwd: str = "/tmp/oauth-repo") -> None:
        save_pane_state(
            session,
            "1",
            {
                "pane_id": "1",
                "session": session,
                "agent": "agy",
                "status": "working",
                "title": "stripe webhook",
                "cwd": "/tmp/stripe-repo",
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
                "title": "oauth fix",
                "cwd": pane2_cwd,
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
                "title": "write tests",
                "cwd": "/tmp/tests-repo",
            },
        )

    def test_relay_explicit_source_and_dest_logs_history_and_sends(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                mock_dump = stack.enter_context(
                    patch(
                        "panemog.relay.dump_screen",
                        return_value="\x1b[36mline A\x1b[0m\nline B\nline C\n────────\n\n",
                    )
                )
                mock_wc = stack.enter_context(patch("panemog.sender.write_chars", return_value=True))
                mock_wb = stack.enter_context(patch("panemog.sender.write_bytes", return_value=True))

                result = relay_between_panes(
                    "panemog",
                    "1",
                    "tests",
                    lines=2,
                    prompt_prefix="Verify this output.",
                )

                events = read_history(session="panemog")

            mock_dump.assert_called_once_with("panemog", "terminal_1", full=True)
            self.assertTrue(result["ok"])
            self.assertEqual(result["source"]["pane_id"], "1")
            self.assertEqual(result["source"]["agent"], "agy")
            self.assertEqual(result["source"]["cwd"], "/tmp/stripe-repo")
            self.assertEqual(result["lines"], ["line B", "line C"])
            self.assertEqual(len(result["destinations"]), 1)
            self.assertEqual(result["destinations"][0]["pane_id"], "terminal_3")
            self.assertTrue(result["destinations"][0]["sent"])

            mock_wc.assert_called_once_with("panemog", "terminal_3", result["payload"])
            mock_wb.assert_called_once_with("panemog", "terminal_3", 13)
            self.assertIn("Verify this output.", result["payload"])
            self.assertIn("line B\nline C", result["payload"])
            self.assertNotIn("line A", result["payload"])

            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["kind"], "relay")
            self.assertEqual(events[0]["pane_id"], "1")
            self.assertEqual(events[0]["agent"], "agy")
            self.assertEqual(events[0]["cwd"], "/tmp/stripe-repo")
            self.assertIn("3", events[0]["title"])

    def test_from_focused_resolves_focused_pane(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                mock_dump = stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="focused pane output\n")
                )
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))

                result = relay_between_panes("panemog", None, "3", press_enter=False)

            mock_dump.assert_called_once_with("panemog", "terminal_2", full=True)
            mock_send.assert_called_once_with(
                "panemog", "terminal_3", result["payload"], press_enter=False
            )
            self.assertEqual(result["source"]["pane_id"], "2")
            self.assertEqual(result["source"]["title"], "oauth fix")
            self.assertIn("focused pane output", result["payload"])

    def test_include_diff_runs_git_diff_head_in_real_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp) / "repo"
            repo_dir.mkdir()
            subprocess.run(
                ["git", "-C", str(repo_dir), "init"],
                check=True,
                capture_output=True,
                text=True,
            )
            tracked = repo_dir / "hello.txt"
            tracked.write_text("before\n", encoding="utf-8")
            subprocess.run(
                ["git", "-C", str(repo_dir), "add", "hello.txt"],
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_dir),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "commit",
                    "-m",
                    "init",
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            tracked.write_text("after\n", encoding="utf-8")

            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states(pane2_cwd=str(repo_dir))
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="tests passed\n")
                )
                stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))

                result = relay_between_panes("panemog", "2", "3", include_diff=True)

            self.assertTrue(result["include_diff"])
            self.assertTrue(result["diff_included"])
            self.assertIn("### Git Diff (HEAD)", result["payload"])
            self.assertIn("-before", result["payload"])
            self.assertIn("+after", result["payload"])

    def test_dry_run_skips_send_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="preview line\n")
                )
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane"))

                result = relay_between_panes("panemog", "1", "3", dry_run=True)
                events = read_history(session="panemog")

            mock_send.assert_not_called()
            self.assertTrue(result["dry_run"])
            self.assertTrue(result["ok"])
            self.assertFalse(result["destinations"][0]["sent"])
            self.assertTrue(result["destinations"][0]["ok"])
            self.assertIn("preview line", result["payload"])
            self.assertEqual(events, [])

    def test_self_relay_rejected_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="self output\n")
                )
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))

                with self.assertRaises(SelfRelayError):
                    relay_between_panes("panemog", "2", "terminal_2")

                with self.assertRaises(SelfRelayError):
                    relay_between_panes("panemog", None, "oauth fix")

                mock_send.assert_not_called()
                self.assertEqual(read_history(session="panemog"), [])

                forced = relay_between_panes("panemog", "2", "2", force=True)
                self.assertTrue(forced["ok"])
                self.assertTrue(forced["force"])
                self.assertEqual(forced["destinations"][0]["pane_id"], "terminal_2")
                mock_send.assert_called_once()
                self.assertEqual(len(read_history(session="panemog")), 1)

    def test_broadcast_to_all_excludes_self_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="broadcast output\n")
                )
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))

                result = relay_between_panes("panemog", "2", "all")

            self.assertEqual(
                [d["pane_id"] for d in result["destinations"]],
                ["terminal_1", "terminal_3"],
            )
            self.assertEqual(mock_send.call_count, 2)

    def test_error_conditions_and_failed_send_skips_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states()
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.relay.dump_screen", return_value="out\n"))
                stack.enter_context(patch("panemog.relay.send_to_pane", return_value=False))

                with self.assertRaises(ValueError):
                    relay_between_panes("panemog", "1", "3", lines=0)
                with self.assertRaises(ValueError):
                    relay_between_panes("panemog", "1", "3", max_chars=0)
                with self.assertRaises(ValueError):
                    relay_between_panes("panemog", "missing", "3")
                with self.assertRaises(ValueError):
                    relay_between_panes("panemog", "1", "missing")

                res = relay_between_panes("panemog", "1", "3")
                self.assertFalse(res["ok"])
                self.assertFalse(res["destinations"][0]["sent"])
                self.assertEqual(read_history(session="panemog"), [])


class CmdRelayTests(unittest.TestCase):
    PANES = RelayBetweenPanesTests.PANES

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
                "cwd": "/tmp/stripe-repo",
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
                "title": "oauth fix",
                "cwd": "/tmp/oauth-repo",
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
                "title": "write tests",
                "cwd": "/tmp/tests-repo",
            },
        )

    def test_cmd_relay_two_args_and_flags_json(self) -> None:
        parser = _make_parser()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            args = parser.parse_args(
                [
                    "1",
                    "3",
                    "-s",
                    "dev",
                    "--config",
                    cfg_path,
                    "--lines",
                    "25",
                    "--diff",
                    "--prompt",
                    "Review carefully",
                    "--max-chars",
                    "1200",
                    "--no-enter",
                    "--json",
                ]
            )
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states("dev")
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="build ok\n")
                )
                mock_git = stack.enter_context(
                    patch(
                        "panemog.relay.subprocess.run",
                        return_value=subprocess.CompletedProcess(
                            args=[], returncode=0, stdout="diff --git a/x b/x\n+ok\n", stderr=""
                        ),
                    )
                )
                mock_wc = stack.enter_context(patch("panemog.sender.write_chars", return_value=True))
                mock_wb = stack.enter_context(patch("panemog.sender.write_bytes", return_value=True))
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = cmd_relay(args)

            self.assertEqual(rc, 0)
            mock_git.assert_called_once()
            self.assertEqual(
                mock_git.call_args.args[0],
                ["git", "-C", "/tmp/stripe-repo", "diff", "HEAD"],
            )
            mock_wc.assert_called_once()
            mock_wb.assert_not_called()

            data = json.loads(out.getvalue())
            self.assertEqual(data["session"], "dev")
            self.assertTrue(data["ok"])
            self.assertFalse(data["press_enter"])
            self.assertTrue(data["diff_included"])
            self.assertIn("Review carefully", data["payload"])
            self.assertIn("+ok", data["payload"])

    def test_cmd_relay_from_focused_single_arg_and_dry_run(self) -> None:
        parser = _make_parser()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            args = parser.parse_args(
                ["--from-focused", "3", "--config", cfg_path, "--dry-run"]
            )
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states("panemog")
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="focused tail\n")
                )
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane"))
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc = cmd_relay(args)

            self.assertEqual(rc, 0)
            mock_send.assert_not_called()
            text = out.getvalue()
            self.assertIn("[dry-run] Would relay Pane 2 (terminal_2)", text)
            self.assertIn("terminal_3", text)
            self.assertIn("focused tail", text)

    def test_cmd_relay_self_relay_rejected_unless_forced(self) -> None:
        parser = _make_parser()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states("panemog")
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(
                    patch("panemog.relay.dump_screen", return_value="self tail\n")
                )
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))

                err = io.StringIO()
                with redirect_stderr(err):
                    rc_reject = cmd_relay(parser.parse_args(["2", "2", "--config", cfg_path]))
                self.assertEqual(rc_reject, 1)
                self.assertIn("Refusing to relay pane 2", err.getvalue())
                mock_send.assert_not_called()

                out = io.StringIO()
                with redirect_stdout(out):
                    rc_force = cmd_relay(
                        parser.parse_args(["2", "2", "--force", "--config", cfg_path])
                    )
                self.assertEqual(rc_force, 0)
                self.assertIn("Relayed Pane 2 -> 1 pane: terminal_2", out.getvalue())
                mock_send.assert_called_once()

    def test_cmd_relay_validation_errors_and_namespace_flexibility(self) -> None:
        parser = _make_parser()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")

            # Missing destination without --from-focused
            err = io.StringIO()
            with redirect_stderr(err):
                rc1 = cmd_relay(parser.parse_args(["1", "--config", cfg_path]))
            self.assertEqual(rc1, 2)

            # --from-focused without destination
            out_json = io.StringIO()
            with redirect_stdout(out_json):
                rc2 = cmd_relay(
                    parser.parse_args(["--from-focused", "--json", "--config", cfg_path])
                )
            self.assertEqual(rc2, 2)
            self.assertIn("Destination target is required", json.loads(out_json.getvalue())["error"])

            # --from-focused with two positionals
            err3 = io.StringIO()
            with redirect_stderr(err3):
                rc3 = cmd_relay(
                    parser.parse_args(["--from-focused", "1", "3", "--config", cfg_path])
                )
            self.assertEqual(rc3, 2)

            # Invalid --lines / --max-chars
            with redirect_stderr(io.StringIO()):
                self.assertEqual(
                    cmd_relay(parser.parse_args(["1", "3", "--lines", "0", "--config", cfg_path])),
                    2,
                )
                self.assertEqual(
                    cmd_relay(
                        parser.parse_args(["1", "3", "--max-chars", "0", "--config", cfg_path])
                    ),
                    2,
                )

            # Manual Namespace with from_focused=True and target="3" (without source attr)
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states("panemog")
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.relay.dump_screen", return_value="ns out\n"))
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))
                out = io.StringIO()
                stack.enter_context(redirect_stdout(out))
                rc_ns = cmd_relay(
                    argparse.Namespace(from_focused=True, target="3", config=cfg_path)
                )
            self.assertEqual(rc_ns, 0)
            mock_send.assert_called_once()
            self.assertIn("terminal_3", out.getvalue())

            # RuntimeError from list_panes returns 1
            err_rt = io.StringIO()
            with (
                patch("panemog.relay.list_panes", side_effect=RuntimeError("zellij missing")),
                redirect_stderr(err_rt),
            ):
                rc_rt = cmd_relay(parser.parse_args(["1", "3", "--config", cfg_path]))
            self.assertEqual(rc_rt, 1)
            self.assertIn("zellij missing", err_rt.getvalue())

            # Alternative Namespace shapes (src/dst, targets, bool lines)
            with redirect_stderr(io.StringIO()):
                self.assertEqual(
                    cmd_relay(
                        argparse.Namespace(source="1", target="3", lines=True, config=cfg_path)
                    ),
                    2,
                )

            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                self._seed_states("panemog")
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.relay.dump_screen", return_value="alt shape\n"))
                mock_send = stack.enter_context(patch("panemog.relay.send_to_pane", return_value=True))
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        cmd_relay(argparse.Namespace(src="1", dst="3", config=cfg_path)), 0
                    )
                    self.assertEqual(
                        cmd_relay(argparse.Namespace(targets=["1", "3"], config=cfg_path)), 0
                    )
                self.assertEqual(mock_send.call_count, 2)

    def test_cmd_relay_send_failure_and_non_git_diff_graceful(self) -> None:
        parser = _make_parser()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = str(Path(tmp) / "missing.toml")
            non_git_dir = Path(tmp) / "plain-dir"
            non_git_dir.mkdir()

            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False))
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "working",
                        "title": "plain",
                        "cwd": str(non_git_dir),
                    },
                )
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "codex",
                        "status": "idle",
                        "title": "dest",
                        "cwd": str(non_git_dir),
                    },
                )
                stack.enter_context(patch("panemog.relay.list_panes", return_value=self.PANES))
                stack.enter_context(patch("panemog.relay.dump_screen", return_value="hello\n"))
                stack.enter_context(patch("panemog.relay.send_to_pane", return_value=False))

                err = io.StringIO()
                with redirect_stderr(err):
                    rc_fail = cmd_relay(
                        parser.parse_args(["1", "3", "--diff", "--config", cfg_path])
                    )
                self.assertEqual(rc_fail, 1)
                self.assertIn("Failed to relay to: terminal_3", err.getvalue())

                out_json = io.StringIO()
                with redirect_stdout(out_json):
                    rc_json = cmd_relay(
                        parser.parse_args(["1", "3", "--diff", "--json", "--config", cfg_path])
                    )
                self.assertEqual(rc_json, 1)
                data = json.loads(out_json.getvalue())
                self.assertFalse(data["ok"])
                self.assertFalse(data["diff_included"])
                self.assertIn("hello", data["payload"])


if __name__ == "__main__":
    unittest.main()
