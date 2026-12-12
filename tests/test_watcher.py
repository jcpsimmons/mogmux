import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panemog.config import load_config
from panemog.state import load_pane_state, save_pane_state
from panemog.watcher import (
    _acquire_watcher_lock,
    is_clear_history_entry,
    is_watcher_running,
    run_agy_watcher,
    sync_agy_clears,
)


class WatcherTests(unittest.TestCase):
    def test_is_clear_history_entry(self) -> None:
        self.assertTrue(
            is_clear_history_entry(
                {
                    "display": "/clear",
                    "timestamp": 1796837646248,
                    "conversationId": "conv-1",
                    "type": "slash_command",
                }
            )
        )
        self.assertTrue(
            is_clear_history_entry(
                {
                    "display": " /NEW ",
                    "timestamp": 1796837646248,
                    "conversationId": "conv-1",
                    "type": "slash_command",
                }
            )
        )
        self.assertFalse(
            is_clear_history_entry(
                {
                    "display": "/clear",
                    "timestamp": 1796837646248,
                    "type": "slash_command",
                }
            )
        )
        self.assertFalse(
            is_clear_history_entry(
                {
                    "display": "/compact",
                    "timestamp": 1796837646248,
                    "conversationId": "conv-1",
                    "type": "slash_command",
                }
            )
        )
        self.assertFalse(
            is_clear_history_entry(
                {
                    "display": "/clear",
                    "timestamp": 1796837646248,
                    "conversationId": "conv-1",
                    "type": "user_message",
                }
            )
        )

    def test_sync_agy_clears_only_clears_newer_matching_panes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / "history.jsonl"
            cfg = load_config(root / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "panemog",
                        "agent": "agy",
                        "session_id": "conv-cleared",
                        "title": "old task",
                        "title_source": "llm",
                        "status": "idle",
                        "cwd": "/tmp/app",
                        "flash_token": "tok-old",
                        "updated": 1_796_800_000.0,
                    },
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "panemog",
                        "agent": "agy",
                        "session_id": "conv-resumed",
                        "title": "resumed task",
                        "title_source": "llm",
                        "status": "idle",
                        "cwd": "/tmp/app",
                        "updated": 1_796_801_000.0,
                    },
                )
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "claude",
                        "session_id": "conv-cleared",
                        "title": "claude task",
                        "title_source": "llm",
                        "status": "idle",
                        "cwd": "/tmp/app",
                        "updated": 1_796_800_000.0,
                    },
                )

                lines = [
                    json.dumps(
                        {
                            "display": "/clear",
                            "timestamp": 1_796_800_500_000,
                            "conversationId": "conv-cleared",
                            "type": "slash_command",
                        }
                    ),
                    json.dumps(
                        {
                            "display": "/clear",
                            "timestamp": 1_796_800_500_000,
                            "conversationId": "conv-resumed",
                            "type": "slash_command",
                        }
                    ),
                ]
                history.write_text("\n".join(lines) + "\n", encoding="utf-8")

                with mock.patch("panemog.watcher.apply_pane_appearance") as mock_apply:
                    cleared = sync_agy_clears("panemog", cfg, history_path=history)

                self.assertEqual(cleared, ["1"])
                st1 = load_pane_state("panemog", "1")
                self.assertEqual(st1["status"], "fresh")
                self.assertEqual(st1["title"], "new session")
                self.assertEqual(st1["session_id"], "")
                self.assertNotIn("flash_token", st1)

                # Resumed conversation (updated=2000 > clear=1500) stays untouched.
                st2 = load_pane_state("panemog", "2")
                self.assertEqual(st2["status"], "idle")
                self.assertEqual(st2["title"], "resumed task")

                # Claude pane is never cleared by agy history.
                st3 = load_pane_state("panemog", "3")
                self.assertEqual(st3["status"], "idle")
                mock_apply.assert_called_once()
                self.assertEqual(mock_apply.call_args.args[4], "fresh")
                self.assertEqual(mock_apply.call_args.args[5], "new session")

    def test_run_agy_watcher_tails_appended_clear_and_handles_partial_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / "history.jsonl"
            history.write_text("", encoding="utf-8")

            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "7",
                    {
                        "pane_id": "7",
                        "session": "panemog",
                        "agent": "agy",
                        "session_id": "conv-live",
                        "title": "live task",
                        "title_source": "llm",
                        "status": "idle",
                        "cwd": "/tmp/app",
                        "updated": 1000.0,
                    },
                )

                record = json.dumps(
                    {
                        "display": "/clear",
                        "timestamp": 1005_000,
                        "conversationId": "conv-live",
                        "type": "slash_command",
                    }
                )
                split = len(record) // 2
                tick = [0]

                def fake_sleep(_sec: float) -> None:
                    tick[0] += 1
                    if tick[0] == 1:
                        with history.open("a", encoding="utf-8") as f:
                            f.write(record[:split])
                    elif tick[0] == 2:
                        with history.open("a", encoding="utf-8") as f:
                            f.write(record[split:] + "\n")

                with mock.patch("panemog.watcher.apply_pane_appearance") as mock_apply:
                    run_agy_watcher(
                        "panemog",
                        config_override=str(root / "missing.toml"),
                        history_path=history,
                        poll_interval=0.05,
                        session_check_ticks=100,
                        sleep_fn=fake_sleep,
                        session_active_fn=lambda _s: True,
                        max_ticks=4,
                    )

                st = load_pane_state("panemog", "7")
                self.assertEqual(st["status"], "fresh")
                self.assertEqual(st["title"], "new session")
                self.assertEqual(st["session_id"], "")
                mock_apply.assert_called_once()

    def test_watcher_single_instance_lock_and_exit_when_session_gone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            history = root / "history.jsonl"
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertFalse(is_watcher_running("panemog"))
                lock = _acquire_watcher_lock("panemog")
                self.assertIsNotNone(lock)
                try:
                    self.assertTrue(is_watcher_running("panemog"))
                    # A second watcher exits immediately without sleeping.
                    sleeps = [0]
                    run_agy_watcher(
                        "panemog",
                        config_override=str(root / "missing.toml"),
                        history_path=history,
                        sleep_fn=lambda _s: sleeps.__setitem__(0, sleeps[0] + 1),
                        session_active_fn=lambda _s: True,
                        max_ticks=5,
                    )
                    self.assertEqual(sleeps[0], 0)
                finally:
                    lock.close()

                self.assertFalse(is_watcher_running("panemog"))
                # Exits when session disappears on check tick.
                ticks = [0]
                run_agy_watcher(
                    "panemog",
                    config_override=str(root / "missing.toml"),
                    history_path=history,
                    session_check_ticks=2,
                    sleep_fn=lambda _s: ticks.__setitem__(0, ticks[0] + 1),
                    session_active_fn=lambda _s: False,
                    max_ticks=10,
                )
                self.assertEqual(ticks[0], 2)


if __name__ == "__main__":
    unittest.main()
