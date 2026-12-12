import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.codex_hooks import handle_codex_hook
from panemog.config import load_config
from panemog.history import (
    MAX_HISTORY_BYTES,
    ROTATE_KEEP_LINES,
    history_log_path,
    parse_since,
    read_history,
    record_event,
    summarize_history,
)
from panemog.hooks import handle_hook
from panemog.renamer import lock_pane_title
from panemog.state import load_pane_state, save_pane_state
from panemog.summarizer import run_worker
from panemog.watcher import apply_fresh_state


class HistoryLogTests(unittest.TestCase):
    def test_history_log_path_respects_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(history_log_path(), Path(tmp) / "history.jsonl")

    def test_record_event_compact_json_and_swallows_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                record_event(
                    "panemog",
                    "7",
                    "claude",
                    "turn_done",
                    title="fix auth",
                    duration=12.3456,
                    cwd="/Users/dev/callbridge",
                    ts=1796800100.5,
                )
                record_event(
                    "panemog",
                    "7",
                    "claude",
                    "title_locked",
                    title="manual task",
                    cwd="/Users/dev/callbridge",
                    ts=1796800200.0,
                )

                raw_lines = history_log_path().read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(raw_lines), 2)
                # Compact JSON has no spaces after separators
                self.assertNotIn('": ', raw_lines[0])
                ev1 = json.loads(raw_lines[0])
                self.assertEqual(
                    ev1,
                    {
                        "ts": 1796800100.5,
                        "session": "panemog",
                        "pane_id": "7",
                        "agent": "claude",
                        "kind": "turn_done",
                        "title": "fix auth",
                        "cwd": "/Users/dev/callbridge",
                        "duration": 12.346,
                    },
                )
                ev2 = json.loads(raw_lines[1])
                self.assertNotIn("duration", ev2)

            # Pointing state_dir inside a regular file causes OSError on mkdir; must not raise.
            blocker = Path(tmp) / "not-a-dir"
            blocker.write_text("x", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(blocker)}, clear=False):
                record_event("panemog", "1", "agy", "turn_done", duration=1.0)

    def test_record_event_rotates_past_512kb_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                path = history_log_path()
                path.parent.mkdir(parents=True, exist_ok=True)

                # Write >512 KB across 3500 lines so appending one more triggers rotation.
                total_pre = ROTATE_KEEP_LINES + 1000
                pad = "x" * 120
                with path.open("w", encoding="utf-8") as f:
                    for i in range(total_pre):
                        f.write(
                            json.dumps(
                                {
                                    "ts": 1796800000.0 + i,
                                    "session": "panemog",
                                    "pane_id": "1",
                                    "agent": "claude",
                                    "kind": "turn_done",
                                    "title": f"task {i} {pad}",
                                    "cwd": "/tmp/panemog",
                                    "duration": 5.0,
                                },
                                separators=(",", ":"),
                            )
                            + "\n"
                        )
                self.assertGreater(path.stat().st_size, MAX_HISTORY_BYTES)

                record_event(
                    "panemog",
                    "1",
                    "claude",
                    "turn_done",
                    title="newest event",
                    duration=9.0,
                    cwd="/tmp/panemog",
                    ts=1796809999.0,
                )

                lines = path.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), ROTATE_KEEP_LINES)
                first = json.loads(lines[0])
                last = json.loads(lines[-1])
                # Total lines before rotation was total_pre + 1; keeping newest 2500 drops first 1001.
                self.assertEqual(first["ts"], 1796800000.0 + (total_pre + 1 - ROTATE_KEEP_LINES))
                self.assertEqual(last["title"], "newest event")
                self.assertEqual(last["ts"], 1796809999.0)
                # Ensure no leftover temp files.
                self.assertEqual(list(path.parent.glob(".tmp-history-*")), [])

    def test_parse_since_formats_and_errors(self) -> None:
        ref = datetime(2026, 12, 9, 15, 30, 45).timestamp()
        today_mid = datetime(2026, 12, 9, 0, 0, 0).timestamp()
        yest_mid = (datetime(2026, 12, 9, 0, 0, 0) - timedelta(days=1)).timestamp()

        self.assertEqual(parse_since("today", now=ref), today_mid)
        self.assertEqual(parse_since(" TODAY ", now=ref), today_mid)
        self.assertEqual(parse_since("yesterday", now=ref), yest_mid)
        self.assertAlmostEqual(parse_since("30m", now=ref), ref - 1800)
        self.assertAlmostEqual(parse_since("2h", now=ref), ref - 7200)
        self.assertAlmostEqual(parse_since("1.5h", now=ref), ref - 5400)
        self.assertAlmostEqual(parse_since("1d", now=ref), ref - 86400)
        self.assertAlmostEqual(parse_since("7d", now=ref), ref - 7 * 86400)
        self.assertAlmostEqual(parse_since("45s", now=ref), ref - 45)
        self.assertAlmostEqual(parse_since("1w", now=ref), ref - 7 * 86400)

        for bad in ("", "   ", "tomorrow", "-2h", "10x", "2hours", "abc"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_since(bad, now=ref)

    def test_read_history_ignores_corrupt_lines_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(read_history(), [])

                path = history_log_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                lines = [
                    "not valid json",
                    "[]",
                    json.dumps({"ts": 100.0, "session": "s1", "pane_id": "3", "agent": "claude", "kind": "turn_done", "title": "old", "cwd": "/tmp/r1", "duration": 10.0}),
                    "",
                    json.dumps({"ts": 300.0, "session": "s1", "pane_id": "terminal_3", "agent": "claude", "kind": "turn_done", "title": "new", "cwd": "/tmp/r1", "duration": 20.0}),
                    json.dumps({"ts": 200.0, "session": "s1", "pane_id": "4", "agent": "agy", "kind": "waiting_resolved", "title": "mid", "cwd": "/tmp/r2", "duration": 5.0}),
                    json.dumps({"ts": 400.0, "session": "s2", "pane_id": "3", "agent": "codex", "kind": "cleared", "title": "other", "cwd": "/tmp/r3"}),
                    '{"truncated": ',
                ]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")

                # Chronological sorting
                all_events = read_history(limit=None)
                self.assertEqual([e["ts"] for e in all_events], [100.0, 200.0, 300.0, 400.0])

                # Limit keeps newest N in chronological order
                latest_two = read_history(limit=2)
                self.assertEqual([e["ts"] for e in latest_two], [300.0, 400.0])
                self.assertEqual(read_history(limit=0), [])

                # Pane normalization matches both "3" and "terminal_3"
                p3_events = read_history(session="s1", pane_id="3")
                self.assertEqual([e["ts"] for e in p3_events], [100.0, 300.0])
                p3_term_events = read_history(session="s1", pane_id="terminal_3")
                self.assertEqual([e["ts"] for e in p3_term_events], [100.0, 300.0])

                # Agent & since_ts filtering
                agy_events = read_history(agent="AGY")
                self.assertEqual([e["title"] for e in agy_events], ["mid"])
                recent = read_history(since_ts=250.0)
                self.assertEqual([e["ts"] for e in recent], [300.0, 400.0])

    def test_summarize_history_aggregates_metrics(self) -> None:
        events = [
            {"ts": 10.0, "session": "s", "pane_id": "1", "agent": "claude", "kind": "title_set", "title": "sprint replay", "cwd": "/Users/dev/panemog"},
            {"ts": 20.0, "session": "s", "pane_id": "1", "agent": "claude", "kind": "turn_done", "title": "sprint replay", "cwd": "/Users/dev/panemog", "duration": 45.5},
            {"ts": 30.0, "session": "s", "pane_id": "2", "agent": "agy", "kind": "waiting_resolved", "title": "call ui", "cwd": "/Users/dev/callbridge", "duration": 12.25},
            {"ts": 40.0, "session": "s", "pane_id": "2", "agent": "agy", "kind": "turn_done", "title": "call ui", "cwd": "/Users/dev/callbridge", "duration": 14.5},
            {"ts": 50.0, "session": "s", "pane_id": "2", "agent": "agy", "kind": "cleared", "title": "new session", "cwd": "/Users/dev/callbridge"},
        ]
        summary = summarize_history(events)
        self.assertEqual(summary["turns_completed"], 2)
        self.assertEqual(summary["waits_resolved"], 1)
        self.assertEqual(summary["clears"], 1)
        self.assertEqual(summary["total_active_seconds"], 60.0)
        self.assertEqual(summary["total_wait_seconds"], 12.25)
        self.assertEqual(summary["repos"], ["panemog", "callbridge"])
        self.assertEqual(summary["titles"], ["sprint replay", "call ui"])
        self.assertEqual(
            summary["by_agent"]["claude"],
            {
                "events": 2,
                "turns_completed": 1,
                "waits_resolved": 0,
                "clears": 0,
                "active_seconds": 45.5,
                "wait_seconds": 0.0,
            },
        )
        self.assertEqual(
            summary["by_agent"]["agy"],
            {
                "events": 3,
                "turns_completed": 1,
                "waits_resolved": 1,
                "clears": 1,
                "active_seconds": 14.5,
                "wait_seconds": 12.25,
            },
        )

        empty = summarize_history([])
        self.assertEqual(empty["turns_completed"], 0)
        self.assertEqual(empty["waits_resolved"], 0)
        self.assertEqual(empty["clears"], 0)
        self.assertEqual(empty["total_active_seconds"], 0.0)
        self.assertEqual(empty["total_wait_seconds"], 0.0)
        self.assertEqual(empty["by_agent"], {})
        self.assertEqual(empty["repos"], [])
        self.assertEqual(empty["titles"], [])


class HistoryWiringTests(unittest.TestCase):
    def test_claude_hooks_emit_waiting_resolved_and_turn_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "12",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            cur_time = [1000.0]

            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance"),
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks.pane_focus_state", return_value="focused"),
                mock.patch("panemog.hooks.time.time", side_effect=lambda: cur_time[0]),
            ):
                # 1. Start working at t=1000
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s1", "cwd": "/tmp/panemog", "prompt": "fix tests"})
                    ),
                ):
                    handle_hook("claude", "UserPromptSubmit")

                # 2. Enter waiting at t=1020
                cur_time[0] = 1020.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "PermissionRequest")

                # 3. Leave waiting -> working at t=1035 (wait duration = 15s)
                cur_time[0] = 1035.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "PostToolUse")

                # 4. Stop from working at t=1080 (turn duration = 45s)
                cur_time[0] = 1080.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "Stop")

                # 5. Stop while already idle at t=1100 -> must NOT emit another turn_done
                cur_time[0] = 1100.0
                with mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"}))):
                    handle_hook("claude", "Stop")

                # 6. Notification waiting -> resolved via UserPromptSubmit
                cur_time[0] = 1200.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"session_id": "s1", "notification_type": "permission_prompt"})
                    ),
                ):
                    handle_hook("claude", "Notification")

                cur_time[0] = 1208.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(json.dumps({"session_id": "s1", "prompt": "go ahead"})),
                ):
                    handle_hook("claude", "UserPromptSubmit")

                events = read_history(limit=None)

            self.assertEqual(
                [e["kind"] for e in events],
                ["waiting_resolved", "turn_done", "waiting_resolved"],
            )
            self.assertEqual(events[0]["agent"], "claude")
            self.assertEqual(events[0]["duration"], 15.0)
            self.assertEqual(events[0]["cwd"], "/tmp/panemog")
            self.assertEqual(events[1]["agent"], "claude")
            self.assertEqual(events[1]["duration"], 45.0)
            self.assertEqual(events[1]["ts"], 1080.0)
            self.assertEqual(events[2]["duration"], 8.0)

    def test_agy_hooks_emit_waiting_resolved_and_turn_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "7",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            cur_time = [2000.0]

            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.hooks.apply_pane_appearance"),
                mock.patch("panemog.hooks._spawn_worker"),
                mock.patch("panemog.hooks._spawn_flasher"),
                mock.patch("panemog.hooks._ensure_watcher"),
                mock.patch("panemog.hooks.pane_focus_state", return_value="focused"),
                mock.patch("panemog.hooks.time.time", side_effect=lambda: cur_time[0]),
                redirect_stdout(io.StringIO()),
            ):
                # 1. PreInvocation -> working at t=2000
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreInvocation",
                                "conversationId": "c1",
                                "invocationNum": 0,
                                "lastUserInput": "implement sprint replay",
                                "cwd": "/tmp/app",
                            }
                        )
                    ),
                ):
                    handle_hook("agy")

                # 2. PreToolUse ask_question -> waiting at t=2010
                cur_time[0] = 2010.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PreToolUse",
                                "conversationId": "c1",
                                "toolCall": {"name": "ask_question"},
                            }
                        )
                    ),
                ):
                    handle_hook("agy")

                # 3. PostToolUse -> working at t=2022 (wait = 12s)
                cur_time[0] = 2022.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps(
                            {
                                "hookEventName": "PostToolUse",
                                "conversationId": "c1",
                                "toolCall": {"name": "ask_question"},
                            }
                        )
                    ),
                ):
                    handle_hook("agy")

                # 4. Stop -> idle at t=2052 (turn = 30s)
                cur_time[0] = 2052.0
                with mock.patch(
                    "sys.stdin",
                    io.StringIO(
                        json.dumps({"hookEventName": "Stop", "conversationId": "c1"})
                    ),
                ):
                    handle_hook("agy")

                events = read_history(limit=None)

            self.assertEqual([e["kind"] for e in events], ["waiting_resolved", "turn_done"])
            self.assertEqual(events[0]["agent"], "agy")
            self.assertEqual(events[0]["duration"], 12.0)
            self.assertEqual(events[1]["agent"], "agy")
            self.assertEqual(events[1]["duration"], 30.0)

    def test_codex_hooks_emit_waiting_resolved_and_turn_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "ZELLIJ_PANE_ID": "31",
                "ZELLIJ_SESSION_NAME": "test-grid",
            }
            cfg = load_config(Path(tmp) / "missing.toml")
            cur_time = [3000.0]

            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.codex_hooks.apply_pane_appearance"),
                mock.patch("panemog.codex_hooks._spawn_worker"),
                mock.patch("panemog.codex_hooks._spawn_flasher"),
                mock.patch("panemog.codex_hooks.pane_focus_state", return_value="focused"),
                mock.patch("panemog.codex_hooks.time.time", side_effect=lambda: cur_time[0]),
            ):
                handle_codex_hook(
                    {"session_id": "cx1", "cwd": "/tmp/codex-repo", "prompt": "add feature"},
                    "UserPromptSubmit",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )
                cur_time[0] = 3005.0
                handle_codex_hook(
                    {"session_id": "cx1"},
                    "PermissionRequest",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )
                # Leaving waiting via PreToolUse at t=3025 (wait = 20s)
                cur_time[0] = 3025.0
                handle_codex_hook(
                    {"session_id": "cx1"},
                    "PreToolUse",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )
                # Stop at t=3075 (turn = 50s)
                cur_time[0] = 3075.0
                handle_codex_hook(
                    {"session_id": "cx1"},
                    "Stop",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )
                # Idle Stop -> no duplicate turn_done
                cur_time[0] = 3090.0
                handle_codex_hook(
                    {"session_id": "cx1"},
                    "Stop",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )
                # Notification waiting -> resolved via UserPromptSubmit
                cur_time[0] = 3100.0
                handle_codex_hook(
                    {"session_id": "cx1", "notification_type": "elicitation_dialog"},
                    "Notification",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )
                cur_time[0] = 3111.0
                handle_codex_hook(
                    {"session_id": "cx1", "prompt": "option a"},
                    "UserPromptSubmit",
                    "test-grid",
                    "31",
                    cfg,
                    "mog",
                )

                events = read_history(limit=None)

            self.assertEqual(
                [e["kind"] for e in events],
                ["waiting_resolved", "turn_done", "waiting_resolved"],
            )
            self.assertEqual(events[0]["agent"], "codex")
            self.assertEqual(events[0]["duration"], 20.0)
            self.assertEqual(events[1]["agent"], "codex")
            self.assertEqual(events[1]["duration"], 50.0)
            self.assertEqual(events[1]["cwd"], "/tmp/codex-repo")
            self.assertEqual(events[2]["duration"], 11.0)

    def test_summarizer_watcher_and_renamer_emit_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # 1. Summarizer worker sets new title -> emits "title_set"
                save_pane_state(
                    "panemog",
                    "5",
                    {
                        "pane_id": "5",
                        "session": "panemog",
                        "agent": "claude",
                        "session_id": "sid-5",
                        "title": "claude · app",
                        "title_source": "default",
                        "status": "working",
                        "cwd": "/tmp/app",
                        "job": {
                            "prompt": "build activity log",
                            "history": [],
                            "title": "",
                            "cwd": "/tmp/app",
                            "session_id": "sid-5",
                        },
                    },
                )
                with (
                    mock.patch(
                        "panemog.summarizer.summarize_with_providers",
                        return_value=("build activity log", "llm"),
                    ),
                    mock.patch("panemog.summarizer.apply_pane_appearance"),
                ):
                    run_worker("panemog", "5", config_override=str(Path(tmp) / "missing.toml"))

                # 2. Renamer locks pane title -> emits "title_locked"
                with mock.patch("panemog.renamer.apply_pane_appearance"):
                    lock_pane_title(cfg, "panemog", "5", "pinned sprint")

                # Locked title prevents worker from emitting another "title_set"
                st_locked = load_pane_state("panemog", "5")
                st_locked["job"] = {
                    "prompt": "ignored prompt",
                    "history": [],
                    "title": "",
                    "cwd": "/tmp/app",
                    "session_id": "sid-5",
                }
                save_pane_state("panemog", "5", st_locked)
                with (
                    mock.patch(
                        "panemog.summarizer.summarize_with_providers",
                        return_value=("should not apply", "llm"),
                    ),
                    mock.patch("panemog.summarizer.apply_pane_appearance"),
                ):
                    run_worker("panemog", "5", config_override=str(Path(tmp) / "missing.toml"))

                # 3. Watcher apply_fresh_state on non-fresh pane -> emits "cleared"
                with mock.patch("panemog.watcher.apply_pane_appearance"):
                    apply_fresh_state(cfg, "panemog", "5", "claude", cwd="/tmp/app")
                    # Calling again while already fresh must NOT emit another "cleared"
                    apply_fresh_state(cfg, "panemog", "5", "claude", cwd="/tmp/app")
                    # Calling on brand-new pane must NOT emit "cleared"
                    apply_fresh_state(cfg, "panemog", "99", "agy", cwd="/tmp/app")

                events = read_history(limit=None)
                pane5_state = load_pane_state("panemog", "5")

            self.assertEqual(
                [e["kind"] for e in events],
                ["title_set", "title_locked", "cleared"],
            )
            self.assertEqual(events[0]["title"], "build activity log")
            self.assertEqual(events[0]["cwd"], "/tmp/app")
            self.assertEqual(events[1]["title"], "pinned sprint")
            self.assertEqual(events[2]["title"], "pinned sprint")
            self.assertEqual(pane5_state["status"], "fresh")


class HistoryCliTests(unittest.TestCase):
    def test_cli_history_today_summary_json_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text('[grid]\nsession = "default-sess"\n', encoding="utf-8")

            now = time.time()
            old_ts = now - 5 * 86400  # 5 days ago
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # Empty log first
                out_empty = io.StringIO()
                with redirect_stdout(out_empty):
                    rc_empty = main(["history"])
                self.assertEqual(rc_empty, 0)
                self.assertIn("No activity recorded", out_empty.getvalue())

                # Populate events (1 old, 3 today)
                record_event(
                    "work",
                    "1",
                    "agy",
                    "turn_done",
                    title="old sprint task",
                    duration=100.0,
                    cwd="/Users/dev/legacy",
                    ts=old_ts,
                )
                record_event(
                    "work",
                    "3",
                    "claude",
                    "waiting_resolved",
                    title="fix auth",
                    duration=15.0,
                    cwd="/Users/dev/panemog",
                    ts=now - 120,
                )
                record_event(
                    "work",
                    "terminal_3",
                    "claude",
                    "turn_done",
                    title="fix auth",
                    duration=75.0,
                    cwd="/Users/dev/panemog",
                    ts=now - 60,
                )
                record_event(
                    "personal",
                    "4",
                    "codex",
                    "cleared",
                    title="notes cleanup",
                    cwd="/Users/dev/notes",
                    ts=now - 30,
                )

                # JSON output with --today --summary --json and top-level --config
                buf_json = io.StringIO()
                with redirect_stdout(buf_json):
                    rc_json = main(
                        [
                            "--config",
                            str(cfg_file),
                            "history",
                            "--today",
                            "--summary",
                            "--json",
                        ]
                    )
                self.assertEqual(rc_json, 0)
                data = json.loads(buf_json.getvalue())
                self.assertEqual(data["count"], 3)
                self.assertEqual([e["title"] for e in data["events"]], ["fix auth", "fix auth", "notes cleanup"])
                self.assertEqual(data["summary"]["turns_completed"], 1)
                self.assertEqual(data["summary"]["waits_resolved"], 1)
                self.assertEqual(data["summary"]["clears"], 1)
                self.assertEqual(data["summary"]["total_active_seconds"], 75.0)
                self.assertEqual(data["summary"]["total_wait_seconds"], 15.0)
                self.assertEqual(data["summary"]["repos"], ["panemog", "notes"])
                self.assertEqual(data["summary"]["titles"], ["fix auth", "notes cleanup"])
                self.assertIn("since_ts", data)

                # Filtered JSON (-s, -p, --agent, --since, --limit)
                buf_filtered = io.StringIO()
                with redirect_stdout(buf_filtered):
                    rc_filt = main(
                        [
                            "history",
                            "-s",
                            "work",
                            "-p",
                            "3",
                            "--agent",
                            "claude",
                            "--since",
                            "1h",
                            "--limit",
                            "1",
                            "--json",
                        ]
                    )
                self.assertEqual(rc_filt, 0)
                filt = json.loads(buf_filtered.getvalue())
                self.assertEqual(filt["count"], 1)
                self.assertEqual(filt["events"][0]["kind"], "turn_done")

                # Human-readable timeline + summary footer
                buf_txt = io.StringIO()
                with redirect_stdout(buf_txt):
                    rc_txt = main(["history", "--today", "--summary"])
                self.assertEqual(rc_txt, 0)
                text = buf_txt.getvalue()
                self.assertIn("TIME", text)
                self.assertIn("PANE", text)
                self.assertIn("turn_done", text)
                self.assertIn("waiting_resolved", text)
                self.assertIn("fix auth", text)
                self.assertIn("panemog", text)
                self.assertIn("Summary:", text)
                self.assertIn("1 turn", text)
                self.assertIn("1 wait resolved", text)
                self.assertIn("1 clear", text)
                self.assertIn("Agents:", text)
                self.assertIn("Repos:", text)

                # Invalid --since returns exit code 2
                err_buf = io.StringIO()
                with redirect_stderr(err_buf):
                    rc_bad = main(["history", "--since", "not-a-duration"])
                self.assertEqual(rc_bad, 2)
                self.assertIn("Invalid --since", err_buf.getvalue())

                # Negative --limit returns exit code 2
                err_lim = io.StringIO()
                with redirect_stderr(err_lim):
                    rc_lim = main(["history", "--limit", "-1"])
                self.assertEqual(rc_lim, 2)
                self.assertIn("--limit", err_lim.getvalue())


if __name__ == "__main__":
    unittest.main()
