"""Tests for lite-model semantic Divergence auditor (main vs tangent + topic clusters)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from panemog.cli import main
from panemog.divergence import load_run, save_run
from panemog.divergence_3d import make_demo_run
from panemog.divergence_audit import (
    audit_divergence_run,
    build_audit_prompt,
    build_lite_audit_command,
    heuristic_audit_run,
    maybe_spawn_divergence_audit,
    parse_audit_response,
)


class DivergenceAuditTests(unittest.TestCase):
    def test_build_lite_audit_command_all_harnesses(self) -> None:
        self.assertEqual(
            build_lite_audit_command("cc", "hi"),
            ["claude", "-p", "--model", "haiku", "--no-session-persistence", "hi"],
        )
        self.assertEqual(
            build_lite_audit_command("claude", "hi", with_model=False),
            ["claude", "-p", "--no-session-persistence", "hi"],
        )
        agy_cmd = build_lite_audit_command("antigravity", "hi")
        self.assertEqual(agy_cmd[:4], ["agy", "-p", "--model", "gemini-4-hydrogen-low"])
        self.assertEqual(
            build_lite_audit_command("codex", "hi"),
            ["codex", "exec", "-s", "read-only", "-m", "o4-mini", "hi"],
        )
        self.assertEqual(
            build_lite_audit_command("opencode", "hi", model_override="flash-lite"),
            ["opencode", "run", "-m", "flash-lite", "hi"],
        )
        self.assertEqual(
            build_lite_audit_command("cursor-cli", "hi"),
            ["cursor-agent", "-p", "--output-format", "text", "hi"],
        )
        self.assertEqual(build_lite_audit_command("grok", "hi"), ["grok", "-p", "hi"])

    def test_build_prompt_and_parse_response_edge_cases(self) -> None:
        run = make_demo_run(8)
        prompt = build_audit_prompt(run)
        self.assertIn("root_goal", prompt)
        self.assertIn("strict JSON ONLY".lower(), prompt.lower())

        raw_fenced = """Here is the audit:
```json
{
  "clusters": [
    {"id": 0, "name": "Local Storage"},
    {"id": 1, "name": "Edge Sync"}
  ],
  "nodes": {
    "root": {"lane": "tangent", "cluster": 0, "reason": "Root"},
    "A": {"lane": "MAIN", "cluster": 0, "reason": "Core SQLite track"},
    "B": {"lane": "tangent", "cluster": 99, "reason": "Redis side-quest"},
    "AA": {"lane": "dead-end", "cluster": 1, "reason": "Stale branch"},
    "unknown": {"lane": "main", "cluster": 0, "reason": "Ignored"}
  }
}
```"""
        parsed = parse_audit_response(raw_fenced, {"root", "A", "B", "AA"})
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["clusters"], {"0": "Local Storage", "1": "Edge Sync"})
        self.assertEqual(parsed["nodes"]["root"]["lane"], "main")  # Root clamped to main
        self.assertEqual(parsed["nodes"]["A"]["lane"], "main")
        self.assertEqual(parsed["nodes"]["B"]["lane"], "tangent")
        self.assertEqual(parsed["nodes"]["B"]["cluster_id"], 1)  # Clamped to valid cluster
        self.assertEqual(parsed["nodes"]["AA"]["lane"], "dead_end")
        self.assertNotIn("unknown", parsed["nodes"])
        self.assertIsNone(parse_audit_response("not json at all", {"root"}))

    def test_heuristic_and_atomic_persistence_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                run = make_demo_run(12)
                run["run_id"] = "audit-test-run"
                run.pop("topic_clusters", None)
                for n in run["nodes"].values():
                    n.pop("lane", None)
                    n.pop("cluster_id", None)
                save_run(run)

                heur = heuristic_audit_run(run)
                self.assertGreaterEqual(len(heur["clusters"]), 2)
                self.assertEqual(heur["nodes"]["root"]["lane"], "main")

                # Mock LLM subprocess succeeding on first call
                fake_json = json.dumps(
                    {
                        "clusters": [{"id": 0, "name": "Storage"}, {"id": 1, "name": "Replication"}],
                        "nodes": {
                            nid: {
                                "lane": "tangent" if nid.startswith("B") else "main",
                                "cluster": 1 if nid.startswith("B") else 0,
                                "reason": f"LLM note for {nid}",
                            }
                            for nid in run["nodes"]
                        },
                    }
                )
                with (
                    mock.patch("panemog.divergence_audit.shutil.which", return_value="/usr/local/bin/agy"),
                    mock.patch(
                        "panemog.divergence_audit.subprocess.run",
                        return_value=subprocess.CompletedProcess(["agy"], 0, stdout=fake_json, stderr=""),
                    ),
                ):
                    res = audit_divergence_run("audit-test-run", use_llm=True)
                self.assertFalse(res["skipped"])
                self.assertEqual(res["audit_source"], "llm:agy")

                loaded = load_run("audit-test-run")
                assert loaded is not None
                self.assertEqual(loaded["nodes"]["B"]["lane"], "tangent")
                self.assertEqual(loaded["nodes"]["B"]["topic"], "Replication")

                # Unchanged fingerprint skips redundant audit unless forced
                res_cached = audit_divergence_run("audit-test-run", use_llm=True)
                self.assertTrue(res_cached["skipped"])

                # CLI `mog diverge audit --heuristic --force --json`
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = main(["diverge", "audit", "--run", "audit-test-run", "--heuristic", "--force", "--json"])
                self.assertEqual(rc, 0)
                cli_out = json.loads(buf.getvalue())
                self.assertEqual(cli_out["audit_source"], "heuristic")
                self.assertFalse(cli_out["skipped"])

                # Debounce check inside unit tests
                self.assertFalse(maybe_spawn_divergence_audit("audit-test-run"))


if __name__ == "__main__":
    unittest.main()
