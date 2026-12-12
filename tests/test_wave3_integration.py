"""Cross-module Wave 3 CLI, redaction, sound, watcher, and config integration tests."""

from __future__ import annotations

import io
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.alerts import trigger_alert
from panemog.atari_sfx import play_working_or_overdrive, set_sound_enabled
from panemog.cli import main
from panemog.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from panemog.redact import set_redacted
from panemog.state import save_pane_state
from panemog.watcher import run_agy_watcher
from panemog.zellij import apply_pane_appearance
from panemog.zellij_setup import render_zellij_block


class Wave3IntegrationTests(unittest.TestCase):
    def test_config_and_toml_include_wave3_sections(self) -> None:
        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        for sec in ("sound", "queue", "snapshots", "mouse"):
            self.assertIn(sec, DEFAULT_CONFIG)
            self.assertIn(sec, parsed)
        self.assertEqual(parsed["sound"]["enabled"], False)
        self.assertEqual(parsed["queue"]["settle_seconds"], 2.5)
        self.assertEqual(parsed["snapshots"]["auto_interval_seconds"], 60)
        self.assertTrue(parsed["mouse"]["middle_click_zoom"])
        self.assertTrue(parsed["mouse"]["shift_right_click_clone"])

    def test_zellij_setup_block_includes_wave3_keybinds(self) -> None:
        block = render_zellij_block("mog")
        self.assertIn('bind "Alt Shift m" { Run "mog" "blast"', block)
        self.assertIn('bind "Alt Shift d" { Run "mog" "diff"', block)
        self.assertIn('bind "Alt Shift r" { Run "mog" "redact" "toggle"', block)
        self.assertIn('bind "Alt Shift s" { Run "mog" "sound" "toggle"', block)

    def test_cli_dispatch_for_all_wave3_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_TEMPLATES_DIR": str(Path(tmp) / "templates"),
                "PANEMOG_SOUND": "",
                "PANEMOG_REDACT": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                # sound
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["sound", "on", "--config", "/nonexistent.toml"]), 0)
                    self.assertEqual(main(["sound", "status", "--json", "--config", "/nonexistent.toml"]), 0)
                    self.assertEqual(main(["sound", "off", "--config", "/nonexistent.toml"]), 0)
                self.assertIn('"enabled": true', out.getvalue().lower())

                # redact
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main(["redact", "status", "--json", "--config", "/nonexistent.toml"]), 0)
                self.assertIn('"redacted": false', out.getvalue().lower())

                # context & template list & queue list & save --list & restore --list
                out = io.StringIO()
                with (
                    mock.patch("panemog.context_meter.collect_context_rows", return_value=[]),
                    redirect_stdout(out),
                ):
                    self.assertEqual(main(["context", "--json", "--config", "/nonexistent.toml"]), 0)
                self.assertIn('"panes": []', out.getvalue())

                for argv in (
                    ["template", "list", "--json", "--config", "/nonexistent.toml"],
                    ["queue", "list", "--json", "--config", "/nonexistent.toml"],
                    ["save", "--list", "--json", "--config", "/nonexistent.toml"],
                    ["restore", "--list", "--json", "--config", "/nonexistent.toml"],
                ):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        self.assertEqual(main(argv), 0, msg=f"failed argv={argv}")

                # mouse-at dry runs
                with mock.patch("panemog.mouse_actions.zoom_pane_at", return_value={"ok": True, "dry_run": True}):
                    self.assertEqual(main(["zoom-at", "--col", "1", "--row", "1", "--dry-run", "--json"]), 0)
                with mock.patch("panemog.mouse_actions.clone_pane_at", return_value={"ok": True, "dry_run": True}):
                    self.assertEqual(main(["clone-at", "--col", "1", "--row", "1", "--dry-run", "--json"]), 0)

                # blast, diff, relay, --template CLI wiring
                with (
                    mock.patch("panemog.blast.select_blast_targets", return_value=[{"pane_id": "1", "agent": "claude", "status": "idle", "title": "t", "cwd": tmp}]),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main(["blast", "--all", "-p", "hi", "--dry-run", "--json", "--config", "/nonexistent.toml"]), 0)
                with (
                    mock.patch("panemog.diffview.collect_pane_diffs", return_value=[]),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main(["diff", "--json", "--config", "/nonexistent.toml"]), 0)
                with (
                    mock.patch("panemog.relay.relay_between_panes", return_value={"ok": True, "dry_run": True, "destinations": [], "payload": "x", "payload_chars": 1}),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main(["relay", "1", "2", "--dry-run", "--json", "--config", "/nonexistent.toml"]), 0)
                with mock.patch("panemog.cli.launch_template", return_value=0) as mock_tpl:
                    self.assertEqual(main(["--template", "dev", "--dry-run", "--config", "/nonexistent.toml"]), 0)
                    mock_tpl.assert_called_once()

    def test_redact_masks_alerts_peek_and_pane_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_REDACT": ""}, clear=False):
                cfg = load_config(Path(tmp) / "missing.toml")
                cfg["alerts"]["speak_enabled"] = True
                cfg["alerts"]["sound_enabled"] = False
                cfg["alerts"]["respect_dnd"] = False
                set_redacted(True, session="panemog")

                with mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak:
                    res = trigger_alert(cfg, "panemog", "1", "done", agent="claude", title="secret-repo")
                    self.assertFalse(res["speak"])
                    mock_speak.assert_not_called()

                with (
                    mock.patch("panemog.zellij.rename_pane") as mock_rename,
                    mock.patch("panemog.zellij.set_pane_color"),
                ):
                    apply_pane_appearance(cfg, "panemog", "2", "claude", "working", "secret client repo", cwd="/Users/alice/secret")
                    renamed = mock_rename.call_args.args[2]
                    self.assertNotIn("secret", renamed)
                    self.assertIn("slot 2", renamed)

                out = io.StringIO()
                panes = [{"id": "terminal_2", "title": "secret", "is_plugin": False, "is_suppressed": False, "is_focused": True}]
                with (
                    mock.patch("panemog.peek.list_panes", return_value=panes),
                    mock.patch("panemog.peek.dump_screen", return_value="token=sk-1234567890abcdef /Users/alice/code"),
                    redirect_stdout(out),
                ):
                    rc = main(["peek", "2", "--json", "--config", "/nonexistent.toml"])
                self.assertEqual(rc, 0)
                payload = json.loads(out.getvalue())
                self.assertNotIn("secret", payload["title"])
                self.assertNotIn("sk-1234567890abcdef", "\n".join(payload["lines"]))
                self.assertNotIn("/Users/alice", "\n".join(payload["lines"]))

    def test_watcher_runs_queues_and_checkpoints_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                hist = Path(tmp) / "history.jsonl"
                hist.write_text("", encoding="utf-8")
                with (
                    mock.patch("panemog.queue.process_queues_once", return_value=[]) as mock_q,
                    mock.patch("panemog.snapshots.checkpoint_session", return_value=True) as mock_ckpt,
                ):
                    run_agy_watcher(
                        "panemog",
                        config_override="/nonexistent.toml",
                        history_path=hist,
                        poll_interval=0.05,
                        session_check_ticks=100,
                        sleep_fn=lambda _s: None,
                        session_active_fn=lambda _s: True,
                        max_ticks=20,
                    )
                self.assertGreaterEqual(mock_q.call_count, 5)
                self.assertGreaterEqual(mock_ckpt.call_count, 1)

    def test_overdrive_6up_triggers_when_four_plus_active_panes_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": ""}, clear=False):
                set_sound_enabled(True)
                for idx in range(1, 5):
                    save_pane_state("s", str(idx), {"pane_id": str(idx), "agent": "claude", "status": "working", "title": f"t{idx}"})
                with mock.patch("panemog.atari_sfx.play_cue", return_value=True) as mock_play:
                    play_working_or_overdrive("s", {})
                    mock_play.assert_called_once_with("overdrive_6up", {})

                save_pane_state("s", "2", {"pane_id": "2", "agent": "claude", "status": "idle", "title": "t2"})
                with mock.patch("panemog.atari_sfx.play_cue", return_value=True) as mock_play2:
                    play_working_or_overdrive("s", {})
                    mock_play2.assert_called_once_with("working", {})


if __name__ == "__main__":
    unittest.main()
