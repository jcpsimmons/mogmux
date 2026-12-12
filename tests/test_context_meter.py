import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from panemog.context_meter import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_MODEL_CONTEXT_WINDOWS,
    cmd_context,
    find_session_log,
    format_context_badge,
    heat_tier,
    read_context_metrics,
)
from panemog.state import save_pane_state


def _encode_claude_cwd(cwd: str) -> str:
    return "".join(ch if (ch.isalnum() or ch == "-") else "-" for ch in cwd)


class ModelWindowDefaultsTests(unittest.TestCase):
    def test_default_model_context_windows_contains_expected_families(self) -> None:
        self.assertEqual(DEFAULT_CONTEXT_WINDOW, 200_000)
        joined = " ".join(DEFAULT_MODEL_CONTEXT_WINDOWS.keys())
        self.assertIn("claude", joined)
        self.assertIn("codex", joined)
        self.assertIn("gemini", joined)
        self.assertEqual(DEFAULT_MODEL_CONTEXT_WINDOWS["gemini"], 1_000_000)
        self.assertEqual(DEFAULT_MODEL_CONTEXT_WINDOWS["[1m]"], 1_000_000)
        self.assertEqual(DEFAULT_MODEL_CONTEXT_WINDOWS["claude"], 200_000)


class FindSessionLogTests(unittest.TestCase):
    def test_find_claude_log_by_session_id_and_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            projects_dir = Path(tmp) / "claude_projects"
            cwd = "/Users/dev/my.repo"
            enc_dir = projects_dir / _encode_claude_cwd(cwd)
            enc_dir.mkdir(parents=True)

            older = enc_dir / "sess-old.jsonl"
            newer = enc_dir / "sess-new.jsonl"
            older.write_text("{}\n", encoding="utf-8")
            newer.write_text("{}\n", encoding="utf-8")
            os.utime(older, (1000.0, 1000.0))
            os.utime(newer, (2000.0, 2000.0))

            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                self.assertEqual(
                    find_session_log("claude", session_id="sess-old"), older
                )
                self.assertEqual(
                    find_session_log("claude", session_id="sess-new", cwd=cwd), newer
                )
                # Explicit missing session_id must not fall back to another session in cwd.
                self.assertIsNone(
                    find_session_log("claude", session_id="missing-id", cwd=cwd)
                )
                # Without session_id, newest log for cwd is selected.
                self.assertEqual(find_session_log("claude", cwd=cwd), newer)
                # Empty session_id and cwd returns None.
                self.assertIsNone(find_session_log("claude"))
                # Path traversal and glob wildcards in session_id do not leak arbitrary files.
                self.assertIsNone(find_session_log("claude", session_id="../sess-new"))
                self.assertIsNone(find_session_log("claude", session_id="*"))

    def test_find_claude_log_resolves_symlink_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            projects_dir = base / "projects"
            real_repo = base / "real-repo"
            real_repo.mkdir()
            link_repo = base / "link-repo"
            link_repo.symlink_to(real_repo)

            resolved_cwd = str(real_repo.resolve())
            enc_dir = projects_dir / _encode_claude_cwd(resolved_cwd)
            enc_dir.mkdir(parents=True)
            log_file = enc_dir / "abc-123.jsonl"
            log_file.write_text("{}\n", encoding="utf-8")

            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                self.assertEqual(
                    find_session_log("claude", cwd=str(link_repo)), log_file
                )

    def test_find_codex_log_by_session_id_and_cwd_with_large_session_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sessions_dir = Path(tmp) / "codex_sessions" / "2026" / "12" / "09"
            sessions_dir.mkdir(parents=True)
            cwd = "/Users/dev/codex-proj"

            sid_1 = "01a251ef-0000-0000-0000-000000000001"
            sid_2 = "01a251ef-0000-0000-0000-000000000002"
            f1 = sessions_dir / f"rollout-2026-12-09T10-00-00-{sid_1}.jsonl"
            f2 = sessions_dir / f"rollout-2026-12-09T11-00-00-{sid_2}.jsonl"

            # Large session_meta (>28KB, like real Codex logs) must still parse cwd.
            huge_prompt = "x" * 30_000
            meta_1 = {
                "type": "session_meta",
                "payload": {
                    "id": sid_1,
                    "cwd": cwd,
                    "base_instructions": {"text": huge_prompt},
                },
            }
            meta_2 = {
                "type": "session_meta",
                "payload": {"id": sid_2, "cwd": "/Users/dev/other"},
            }
            f1.write_text(json.dumps(meta_1) + "\n", encoding="utf-8")
            f2.write_text(json.dumps(meta_2) + "\n", encoding="utf-8")
            os.utime(f1, (1000.0, 1000.0))
            os.utime(f2, (2000.0, 2000.0))

            with mock.patch.dict(
                os.environ, {"PANEMOG_CODEX_SESSIONS_DIR": str(Path(tmp) / "codex_sessions")}
            ):
                self.assertEqual(find_session_log("codex", session_id=sid_2), f2)
                self.assertEqual(find_session_log("codex", cwd=cwd), f1)
                self.assertIsNone(
                    find_session_log("codex", session_id="does-not-exist", cwd=cwd)
                )

    def test_find_agy_log_by_id_history_and_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agy_dir = Path(tmp) / "agy"
            conv_hist = "11111111-1111-1111-1111-111111111111"
            conv_db = "22222222-2222-2222-2222-222222222222"

            t_hist = agy_dir / "brain" / conv_hist / ".system_generated" / "logs" / "transcript.jsonl"
            t_db = agy_dir / "brain" / conv_db / ".system_generated" / "logs" / "transcript.jsonl"
            t_hist.parent.mkdir(parents=True)
            t_db.parent.mkdir(parents=True)
            t_hist.write_text("{}\n", encoding="utf-8")
            t_db.write_text("{}\n", encoding="utf-8")

            hist_file = agy_dir / "history.jsonl"
            hist_file.write_text(
                json.dumps(
                    {
                        "display": "hello",
                        "workspace": "/Users/dev/hist-proj",
                        "conversationId": conv_hist,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            db_file = agy_dir / "conversation_summaries.db"
            conn = sqlite3.connect(db_file)
            conn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, "
                "workspace_uris TEXT NOT NULL, "
                "last_modified_time TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                (
                    conv_db,
                    json.dumps(["file:///Users/dev/db-proj"]),
                    "2026-12-09 20:00:00+00:00",
                ),
            )
            conn.commit()
            conn.close()

            with mock.patch.dict(os.environ, {"PANEMOG_AGY_DIR": str(agy_dir)}):
                self.assertEqual(find_session_log("agy", session_id=conv_hist), t_hist)
                self.assertEqual(
                    find_session_log("agy", cwd="/Users/dev/hist-proj"), t_hist
                )
                self.assertEqual(
                    find_session_log("agy", cwd="/Users/dev/db-proj"), t_db
                )
                self.assertIsNone(find_session_log("agy", session_id="missing"))
                self.assertIsNone(find_session_log("unknown-agent", cwd="/Users/dev/db-proj"))


class ReadContextMetricsTests(unittest.TestCase):
    def test_claude_metrics_additive_cache_dedup_and_1m_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            projects_dir = Path(tmp) / "projects"
            proj = projects_dir / "-Users-dev-proj"
            proj.mkdir(parents=True)
            sid = "claude-sess-1"
            log_path = proj / f"{sid}.jsonl"

            lines = [
                # Streaming duplicate message.id should count as 1 turn.
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "id": "msg_1",
                            "model": "claude-opus-4-5",
                            "usage": {
                                "input_tokens": 100,
                                "cache_read_input_tokens": 20_000,
                                "cache_creation_input_tokens": 5_000,
                                "output_tokens": 50,
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "id": "msg_1",
                            "model": "claude-opus-4-5",
                            "usage": {
                                "input_tokens": 100,
                                "cache_read_input_tokens": 20_000,
                                "cache_creation_input_tokens": 5_000,
                                "output_tokens": 120,
                            },
                        },
                    }
                ),
                # Second turn with updated tokens.
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "id": "msg_2",
                            "model": "claude-opus-4-5",
                            "usage": {
                                "input_tokens": 2_000,
                                "cache_read_input_tokens": 80_000,
                                "cache_creation_input_tokens": 2_000,
                                "output_tokens": 300,
                            },
                        },
                    }
                ),
                # Cumulative cost-state must NOT overwrite per-turn usage.
                json.dumps(
                    {
                        "type": "cost-state",
                        "modelUsage": {
                            "claude-opus-4-5": {
                                "inputTokens": 9_999_999,
                                "cacheReadInputTokens": 9_999_999,
                            }
                        },
                    }
                ),
                # Synthetic placeholder message must be skipped.
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "id": "msg_syn",
                            "model": "<synthetic>",
                            "usage": {"input_tokens": 0},
                        },
                    }
                ),
            ]
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                m = read_context_metrics("claude", session_id=sid)

            self.assertEqual(m["used_tokens"], 84_000)
            self.assertEqual(m["window_tokens"], 200_000)
            self.assertEqual(m["pct"], 42.0)
            self.assertEqual(m["turns"], 2)
            self.assertEqual(m["model"], "claude-opus-4-5")
            self.assertEqual(m["log_path"], str(log_path))
            self.assertEqual(format_context_badge(m), "42%")

            # 1M Claude variant uses 1_000_000 window.
            sid_1m = "claude-sess-1m"
            (proj / f"{sid_1m}.jsonl").write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "id": "m1",
                            "model": "claude-sonnet-4-5[1m]",
                            "usage": {
                                "input_tokens": 50_000,
                                "cache_read_input_tokens": 800_000,
                            },
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                m1 = read_context_metrics("claude", session_id=sid_1m)
            self.assertEqual(m1["window_tokens"], 1_000_000)
            self.assertEqual(m1["pct"], 85.0)
            self.assertEqual(format_context_badge(m1), "85%⚠")

    def test_codex_metrics_uses_last_token_usage_and_explicit_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sessions_dir = Path(tmp) / "sessions" / "2026" / "12" / "09"
            sessions_dir.mkdir(parents=True)
            sid = "codex-abc"
            log_path = sessions_dir / f"rollout-2026-12-09T12-00-00-{sid}.jsonl"

            lines = [
                json.dumps(
                    {
                        "type": "session_meta",
                        "payload": {"id": sid, "cwd": "/Users/dev/repo"},
                    }
                ),
                json.dumps(
                    {
                        "type": "turn_context",
                        "payload": {"model": "gpt-5-codex", "cwd": "/Users/dev/repo"},
                    }
                ),
                # Null info heartbeat must be skipped.
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {"type": "token_count", "info": None},
                    }
                ),
                # Paired token_usage_record + token_count counts as 1 turn.
                json.dumps(
                    {
                        "type": "token_usage_record",
                        "payload": {
                            "model": "gpt-5-codex",
                            "usage": {
                                "input_tokens": 100_000,
                                "cached_input_tokens": 80_000,
                                "output_tokens": 500,
                                "total_tokens": 100_500,
                            },
                        },
                    }
                ),
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "info": {
                                "total_token_usage": {
                                    "input_tokens": 5_000_000,
                                    "total_tokens": 5_100_000,
                                },
                                "last_token_usage": {
                                    "input_tokens": 100_000,
                                    "cached_input_tokens": 80_000,
                                    "output_tokens": 500,
                                    "total_tokens": 100_500,
                                },
                                "model_context_window": 258_400,
                            },
                        },
                    }
                ),
                # Second turn via token_count only.
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "info": {
                                "total_token_usage": {
                                    "input_tokens": 5_220_000,
                                    "total_tokens": 5_320_000,
                                },
                                "last_token_usage": {
                                    "input_tokens": 206_200,
                                    "cached_input_tokens": 180_000,
                                    "output_tokens": 520,
                                    "total_tokens": 206_720,
                                },
                                "model_context_window": 258_400,
                            },
                        },
                    }
                ),
            ]
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with mock.patch.dict(
                os.environ, {"PANEMOG_CODEX_SESSIONS_DIR": str(Path(tmp) / "sessions")}
            ):
                m = read_context_metrics("codex", session_id=sid)

            self.assertEqual(m["used_tokens"], 206_720)
            self.assertEqual(m["window_tokens"], 258_400)
            self.assertEqual(m["pct"], 80.0)
            self.assertEqual(m["turns"], 2)
            self.assertEqual(m["model"], "gpt-5-codex")
            self.assertEqual(format_context_badge(m), "80%⚠")

    def test_agy_metrics_planner_response_with_gemini_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            agy_dir = Path(tmp) / "agy"
            cid = "agy-conv-1"
            tpath = agy_dir / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
            tpath.parent.mkdir(parents=True)

            lines = [
                json.dumps({"type": "GENERIC", "source": "USER", "content": "hi"}),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-hydrogen-tiered-xhigh",
                        "input_tokens": 25_000,
                        "cache_read_tokens": 0,
                        "output_tokens": 300,
                    }
                ),
                json.dumps(
                    {
                        "step_index": 4,
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-4-hydrogen-tiered-xhigh",
                        "input_tokens": 15_000,
                        "cache_read_tokens": 345_000,
                        "output_tokens": 250,
                    }
                ),
            ]
            tpath.write_text("\n".join(lines) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"PANEMOG_AGY_DIR": str(agy_dir)}):
                m = read_context_metrics("agy", session_id=cid)

            self.assertEqual(m["used_tokens"], 360_000)
            self.assertEqual(m["window_tokens"], 1_000_000)
            self.assertEqual(m["pct"], 36.0)
            self.assertEqual(m["turns"], 2)
            self.assertEqual(m["model"], "gemini-4-hydrogen-tiered-xhigh")
            self.assertEqual(format_context_badge(m), "36%")

    def test_tail_bytes_reads_only_tail_and_handles_malformed_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            projects_dir = Path(tmp) / "projects"
            proj = projects_dir / "-Users-dev-tail"
            proj.mkdir(parents=True)
            sid = "tail-test"
            log_path = proj / f"{sid}.jsonl"

            old_turn = json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": "old",
                        "model": "claude-sonnet-4",
                        "usage": {"input_tokens": 10_000},
                    },
                }
            )
            filler = json.dumps({"type": "user", "content": "A" * 1500})
            tail_turn = json.dumps(
                {
                    "type": "assistant",
                    "message": {
                        "id": "new",
                        "model": "claude-sonnet-4",
                        "usage": {"total_tokens": 150_000, "context_window": 200_000},
                    },
                }
            )
            truncated_tail = '{"type":"assistant","message":{"usage":{"input_tokens":999'

            with log_path.open("wb") as f:
                f.write((old_turn + "\n").encode("utf-8"))
                for _ in range(5):
                    f.write((filler + "\n").encode("utf-8"))
                f.write((tail_turn + "\n").encode("utf-8"))
                f.write(b"\xff\xfe bad utf8 line\n")
                f.write(b'{"usage": "wrong-type", "input_tokens": true}\n')
                f.write(truncated_tail.encode("utf-8"))

            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                # tail_bytes=1024 excludes old_turn & filler, keeps tail_turn despite bad trailing lines.
                m = read_context_metrics("claude", session_id=sid, tail_bytes=1024)

            self.assertEqual(m["used_tokens"], 150_000)
            self.assertEqual(m["window_tokens"], 200_000)
            self.assertEqual(m["pct"], 75.0)
            self.assertEqual(m["turns"], 1)

            # Empty / completely corrupt log returns zeroed metrics gracefully.
            corrupt = proj / "corrupt.jsonl"
            corrupt.write_bytes(b"not json\n{broken\n")
            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                mc = read_context_metrics("claude", session_id="corrupt")
            self.assertEqual(mc["used_tokens"], 0)
            self.assertEqual(mc["window_tokens"], 0)
            self.assertEqual(mc["pct"], 0.0)
            self.assertEqual(mc["turns"], 0)
            self.assertEqual(format_context_badge(mc), "")

            # Missing log returns empty/zero metrics.
            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                mm = read_context_metrics("claude", session_id="nonexistent")
            self.assertEqual(
                mm,
                {
                    "used_tokens": 0,
                    "window_tokens": 0,
                    "pct": 0.0,
                    "turns": 0,
                    "model": "",
                    "log_path": "",
                },
            )

    def test_pct_clamps_to_100_when_used_exceeds_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            projects_dir = Path(tmp) / "projects"
            proj = projects_dir / "-Users-dev-over"
            proj.mkdir(parents=True)
            (proj / "over.jsonl").write_text(
                json.dumps({"total_tokens": 240_000, "context_window": 200_000}) + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ, {"PANEMOG_CLAUDE_PROJECTS_DIR": str(projects_dir)}
            ):
                m = read_context_metrics("claude", session_id="over")
            self.assertEqual(m["pct"], 100.0)
            self.assertEqual(format_context_badge(m), "100%⚠")

    def test_codex_without_total_tokens_and_unknown_model_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sessions_dir = Path(tmp) / "sessions"
            sessions_dir.mkdir(parents=True)
            sid = "codex-no-total"
            (sessions_dir / f"rollout-{sid}.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "turn_context",
                                "payload": {"model": "custom-unknown-model"},
                            }
                        ),
                        json.dumps(
                            {
                                "type": "event_msg",
                                "payload": {
                                    "type": "token_count",
                                    "info": {
                                        "last_token_usage": {
                                            "input_tokens": 80_000,
                                            "cached_input_tokens": 50_000,
                                        }
                                    },
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            with mock.patch.dict(
                os.environ, {"PANEMOG_CODEX_SESSIONS_DIR": str(sessions_dir)}
            ):
                m = read_context_metrics("codex", session_id=sid)
            # cached_input_tokens is a subset of input_tokens (no double count).
            self.assertEqual(m["used_tokens"], 80_000)
            self.assertEqual(m["window_tokens"], DEFAULT_CONTEXT_WINDOW)
            self.assertEqual(m["pct"], 40.0)
            self.assertEqual(format_context_badge(m), "40%")


class FormatContextBadgeTests(unittest.TestCase):
    def test_badge_thresholds_and_unknown_cases(self) -> None:
        self.assertEqual(format_context_badge(None), "")
        self.assertEqual(format_context_badge({}), "")
        self.assertEqual(
            format_context_badge(
                {"used_tokens": 0, "window_tokens": 0, "pct": 0.0, "turns": 0}
            ),
            "",
        )
        self.assertEqual(format_context_badge({"pct": None}), "")
        self.assertEqual(format_context_badge({"pct": float("nan")}), "")
        self.assertEqual(format_context_badge({"pct": True}), "")

        self.assertEqual(
            format_context_badge(
                {"used_tokens": 0, "window_tokens": 200_000, "pct": 0.0, "turns": 1}
            ),
            "0%",
        )
        self.assertEqual(format_context_badge({"pct": 42}), "42%")
        self.assertEqual(format_context_badge({"pct": 79.9}), "79%")
        self.assertEqual(format_context_badge({"pct": 80.0}), "80%⚠")
        self.assertEqual(format_context_badge({"pct": 85.4}), "85%⚠")
        self.assertEqual(format_context_badge({"pct": 110}), "100%⚠")


class HeatTierTests(unittest.TestCase):
    def test_heat_tier_idle_and_done_boundaries(self) -> None:
        for st in ("idle", "done", "IDLE"):
            self.assertEqual(heat_tier(st, 0), "normal")
            self.assertEqual(heat_tier(st, 299.9), "normal")
            self.assertEqual(heat_tier(st, 300.0), "warm")
            self.assertEqual(heat_tier(st, 899.9), "warm")
            self.assertEqual(heat_tier(st, 900.0), "stale")
            self.assertEqual(heat_tier(st, 1799.9), "stale")
            self.assertEqual(heat_tier(st, 1800.0), "cold")
            self.assertEqual(heat_tier(st, 7200.0), "cold")

    def test_heat_tier_never_escalates_active_or_fresh_statuses(self) -> None:
        for st in ("working", "waiting", "fresh", "", "-"):
            self.assertEqual(heat_tier(st, 300.0), "normal")
            self.assertEqual(heat_tier(st, 900.0), "normal")
            self.assertEqual(heat_tier(st, 36_000.0), "normal")

    def test_heat_tier_invalid_age_and_config_overrides(self) -> None:
        self.assertEqual(heat_tier("idle", None), "normal")
        self.assertEqual(heat_tier("idle", -5.0), "normal")
        self.assertEqual(heat_tier("idle", float("nan")), "normal")
        self.assertEqual(heat_tier("idle", True), "normal")  # type: ignore[arg-type]

        cfg = {"status": {"warm_seconds": 60, "stale_seconds": 120, "cold_seconds": 180}}
        self.assertEqual(heat_tier("idle", 59.0, cfg), "normal")
        self.assertEqual(heat_tier("idle", 60.0, cfg), "warm")
        self.assertEqual(heat_tier("idle", 120.0, cfg), "stale")
        self.assertEqual(heat_tier("idle", 180.0, cfg), "cold")

        cfg_ctx = {"context": {"warm_seconds": 30, "stale_seconds": 90, "cold_seconds": 0}}
        self.assertEqual(heat_tier("done", 30.0, cfg_ctx), "warm")
        self.assertEqual(heat_tier("done", 3600.0, cfg_ctx), "stale")


class CmdContextTests(unittest.TestCase):
    def test_cmd_context_table_and_json_from_pane_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            claude_dir = root / "claude"
            codex_dir = root / "codex"
            agy_dir = root / "agy"

            (claude_dir / "-Users-dev-app1").mkdir(parents=True)
            (claude_dir / "-Users-dev-app1" / "c-1.jsonl").write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "id": "m1",
                            "model": "claude-sonnet-4",
                            "usage": {
                                "input_tokens": 10_000,
                                "cache_read_input_tokens": 160_000,
                            },
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            codex_sess = codex_dir / "2026" / "12" / "09"
            codex_sess.mkdir(parents=True)
            (codex_sess / "rollout-x-1.jsonl").write_text(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {
                            "type": "token_count",
                            "info": {
                                "last_token_usage": {"total_tokens": 100_000},
                                "model_context_window": 250_000,
                            },
                        },
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            agy_t = agy_dir / "brain" / "a-1" / ".system_generated" / "logs" / "transcript.jsonl"
            agy_t.parent.mkdir(parents=True)
            agy_t.write_text(
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "model": "gemini-2.5-pro",
                        "input_tokens": 20_000,
                        "cache_read_tokens": 180_000,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            now = 2_000_000.0
            env = {
                "PANEMOG_STATE_DIR": str(state_dir),
                "PANEMOG_CLAUDE_PROJECTS_DIR": str(claude_dir),
                "PANEMOG_CODEX_SESSIONS_DIR": str(codex_dir),
                "PANEMOG_AGY_DIR": str(agy_dir),
            }
            with mock.patch.dict(os.environ, env):
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "idle",
                        "status_since": now - 400.0,  # warm
                        "session_id": "c-1",
                        "cwd": "/Users/dev/app1",
                        "title": "fix auth",
                    },
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "panemog",
                        "agent": "codex",
                        "status": "working",
                        "status_since": now - 3600.0,  # working never escalates
                        "session_id": "x-1",
                        "cwd": "/Users/dev/app2",
                        "title": "build cli",
                    },
                )
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "status_since": now - 2000.0,  # cold
                        "session_id": "a-1",
                        "cwd": "/Users/dev/app3",
                        "title": "review pr",
                    },
                )
                save_pane_state(
                    "panemog",
                    "4",
                    {
                        "pane_id": "4",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "fresh",
                        "status_since": now - 10.0,
                        "session_id": "",
                        # Must NOT inherit c-1 log just because cwd matches!
                        "cwd": "/Users/dev/app1",
                        "title": "new session",
                    },
                )

                with mock.patch("panemog.context_meter.list_panes", return_value=[]):
                    out_table = io.StringIO()
                    with redirect_stdout(out_table):
                        rc = cmd_context(
                            SimpleNamespace(session="panemog", config=None, json=False),
                            now=now,
                        )
                    self.assertEqual(rc, 0)
                    text = out_table.getvalue()
                    self.assertIn("Session: panemog", text)
                    self.assertIn("85%⚠", text)
                    self.assertIn("warm", text)
                    self.assertIn("40%", text)
                    self.assertIn("cold", text)
                    self.assertIn("20%", text)
                    self.assertIn("170k/200k", text)
                    self.assertIn("fix auth", text)

                    out_json = io.StringIO()
                    with redirect_stdout(out_json):
                        rc_json = cmd_context(
                            SimpleNamespace(session="panemog", config=None, json=True),
                            now=now,
                        )
                    self.assertEqual(rc_json, 0)
                    payload = json.loads(out_json.getvalue())
                    self.assertEqual(payload["session"], "panemog")
                    panes = payload["panes"]
                    self.assertEqual([p["pane_id"] for p in panes], ["1", "2", "3", "4"])
                    self.assertEqual(panes[0]["heat"], "warm")
                    self.assertEqual(panes[0]["badge"], "85%⚠")
                    self.assertEqual(panes[1]["heat"], "normal")
                    self.assertEqual(panes[1]["pct"], 40.0)
                    self.assertEqual(panes[2]["heat"], "cold")
                    self.assertEqual(panes[2]["window_tokens"], 1_000_000)
                    self.assertEqual(panes[3]["used_tokens"], 0)
                    self.assertEqual(panes[3]["badge"], "")

    def test_cmd_context_filters_live_panes_and_handles_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp}
            with mock.patch.dict(os.environ, env):
                with mock.patch("panemog.context_meter.list_panes", return_value=[]):
                    out = io.StringIO()
                    with redirect_stdout(out):
                        rc = cmd_context(SimpleNamespace(session="empty-sess", json=False))
                    self.assertEqual(rc, 0)
                    self.assertIn("No panes found for session 'empty-sess'.", out.getvalue())

                live_panes = [
                    {"id": 9, "is_plugin": True, "pane_y": 0, "pane_x": 0},
                    {
                        "id": 5,
                        "is_plugin": False,
                        "is_suppressed": False,
                        "pane_y": 0,
                        "pane_x": 0,
                        "title": "live claude",
                        "terminal_command": "mog _pane --agent claude --cwd /tmp/nonexistent-p5",
                    },
                ]
                with mock.patch("panemog.context_meter.list_panes", return_value=live_panes):
                    out_json = io.StringIO()
                    with redirect_stdout(out_json):
                        rc = cmd_context(
                            SimpleNamespace(session="panemog", json=True, pane="5")
                        )
                    self.assertEqual(rc, 0)
                    payload = json.loads(out_json.getvalue())
                    self.assertEqual(len(payload["panes"]), 1)
                    self.assertEqual(payload["panes"][0]["pane_id"], "5")
                    self.assertEqual(payload["panes"][0]["agent"], "claude")
                    self.assertEqual(payload["panes"][0]["cwd"], "/tmp/nonexistent-p5")

                save_pane_state(
                    "panemog",
                    "8",
                    {
                        "pane_id": "8",
                        "session": "panemog",
                        "agent": "codex",
                        "status": "idle",
                        "status_since": 100.0,
                        "cwd": "/tmp/nonexistent-p8",
                    },
                )
                with mock.patch("panemog.context_meter.list_panes", return_value=[]):
                    out_agent = io.StringIO()
                    with redirect_stdout(out_agent):
                        rc = cmd_context(
                            SimpleNamespace(session="panemog", json=True, agent="codex"),
                            now=500.0,
                        )
                    self.assertEqual(rc, 0)
                    filtered = json.loads(out_agent.getvalue())
                    self.assertEqual([p["pane_id"] for p in filtered["panes"]], ["8"])
                    self.assertEqual(filtered["panes"][0]["heat"], "warm")


if __name__ == "__main__":
    unittest.main()
