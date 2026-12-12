"""Unit tests for universal harness registry and hookless screen-diff watcher."""

from __future__ import annotations

import argparse
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.config import load_config
from panemog.harnesses import (
    HARNESS_REGISTRY,
    all_agent_executables,
    analyze_pane_screen,
    clear_watcher_cache,
    cmd_harnesses,
    default_agent_entries,
    detect_harness_from_command,
    get_harness_spec,
    list_harnesses,
    poll_generic_watcher_panes,
    uses_generic_watcher,
)
from panemog.state import load_pane_state, save_pane_state


class HarnessRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_watcher_cache()

    def test_registry_contains_all_builtin_harnesses_in_order(self) -> None:
        self.assertEqual(
            list(HARNESS_REGISTRY.keys()),
            ["agy", "claude", "codex", "opencode", "cursor", "grok"],
        )
        self.assertEqual(HARNESS_REGISTRY["agy"]["emoji"], "🔵")
        self.assertEqual(HARNESS_REGISTRY["agy"]["ascii_badge"], "AGY")
        self.assertEqual(HARNESS_REGISTRY["agy"]["executables"], ("agy", "agy-censor"))
        self.assertEqual(HARNESS_REGISTRY["agy"]["detection_mode"], "hooks")

        self.assertEqual(HARNESS_REGISTRY["claude"]["emoji"], "🟠")
        self.assertEqual(HARNESS_REGISTRY["claude"]["ascii_badge"], "CC")
        self.assertEqual(HARNESS_REGISTRY["claude"]["detection_mode"], "hooks")

        self.assertEqual(HARNESS_REGISTRY["codex"]["emoji"], "🟢")
        self.assertEqual(HARNESS_REGISTRY["codex"]["ascii_badge"], "CDX")
        self.assertEqual(HARNESS_REGISTRY["codex"]["detection_mode"], "hooks")

        self.assertEqual(HARNESS_REGISTRY["opencode"]["emoji"], "🟣")
        self.assertEqual(HARNESS_REGISTRY["opencode"]["ascii_badge"], "OC")
        self.assertEqual(HARNESS_REGISTRY["opencode"]["command"], ["opencode"])
        self.assertEqual(HARNESS_REGISTRY["opencode"]["detection_mode"], "generic_watcher")

        self.assertEqual(HARNESS_REGISTRY["cursor"]["emoji"], "🔷")
        self.assertEqual(HARNESS_REGISTRY["cursor"]["ascii_badge"], "CUR")
        self.assertEqual(HARNESS_REGISTRY["cursor"]["command"], ["cursor-agent"])
        self.assertEqual(HARNESS_REGISTRY["cursor"]["executables"], ("cursor-agent", "agent"))
        self.assertEqual(HARNESS_REGISTRY["cursor"]["detection_mode"], "generic_watcher")

        self.assertEqual(HARNESS_REGISTRY["grok"]["emoji"], "⚡")
        self.assertEqual(HARNESS_REGISTRY["grok"]["ascii_badge"], "GRK")
        self.assertEqual(HARNESS_REGISTRY["grok"]["command"], ["grok"])
        self.assertEqual(HARNESS_REGISTRY["grok"]["detection_mode"], "generic_watcher")

    def test_default_agent_entries_and_executables(self) -> None:
        all_entries = default_agent_entries()
        self.assertEqual(
            list(all_entries.keys()),
            ["agy", "claude", "codex", "opencode", "cursor", "grok"],
        )
        required_keys = {
            "command",
            "args",
            "label",
            "emoji",
            "ascii_badge",
            "idle_bg",
            "working_bg",
            "fg",
        }
        for entry in all_entries.values():
            self.assertEqual(set(entry.keys()), required_keys)

        non_hooks = default_agent_entries(include_hooks=False)
        self.assertEqual(list(non_hooks.keys()), ["opencode", "cursor", "grok"])

        base_exes = all_agent_executables()
        self.assertEqual(
            base_exes,
            frozenset(
                {
                    "agy",
                    "agy-censor",
                    "claude",
                    "codex",
                    "opencode",
                    "cursor-agent",
                    "agent",
                    "grok",
                }
            ),
        )

        custom_cfg = {
            "agents": {
                "aider": {"command": ["/opt/bin/aider-cli", "--dark"], "executables": ["aider"]},
                "goose": {"command": "env FOO=1 /usr/local/bin/Goose"},
            }
        }
        merged_exes = all_agent_executables(custom_cfg)
        self.assertIn("aider-cli", merged_exes)
        self.assertIn("aider", merged_exes)
        self.assertIn("goose", merged_exes)

    def test_get_harness_spec_resolves_aliases_executables_and_custom(self) -> None:
        self.assertEqual(get_harness_spec("cursor-agent")["name"], "cursor")
        self.assertEqual(get_harness_spec("agent")["name"], "cursor")
        self.assertEqual(
            get_harness_spec("/opt/homebrew/bin/cursor-agent --print")["name"],
            "cursor",
        )
        self.assertEqual(get_harness_spec("agy-censor")["name"], "agy")
        self.assertEqual(get_harness_spec("cc")["name"], "claude")
        self.assertEqual(get_harness_spec("cdx")["name"], "codex")

        custom_cfg = {
            "agents": {
                "aider": {
                    "command": ["aider-cli"],
                    "label": "aider",
                    "emoji": "🤖",
                    "ascii_badge": "AID",
                },
                "claude": {"detection_mode": "generic_watcher"},
                "opencode": {"detection_mode": "hooks"},
            }
        }
        aider = get_harness_spec("aider-cli", custom_cfg)
        self.assertEqual(aider["name"], "aider")
        self.assertEqual(aider["emoji"], "🤖")
        self.assertEqual(aider["detection_mode"], "generic_watcher")
        self.assertFalse(aider["builtin"])

        self.assertEqual(get_harness_spec("claude", custom_cfg)["detection_mode"], "generic_watcher")
        self.assertEqual(get_harness_spec("opencode", custom_cfg)["detection_mode"], "hooks")

        adhoc = get_harness_spec("custom-bot")
        self.assertEqual(adhoc["name"], "custom-bot")
        self.assertEqual(adhoc["detection_mode"], "generic_watcher")

    def test_uses_generic_watcher_and_list_harnesses(self) -> None:
        self.assertFalse(uses_generic_watcher("agy"))
        self.assertFalse(uses_generic_watcher("claude"))
        self.assertFalse(uses_generic_watcher("codex"))
        self.assertFalse(uses_generic_watcher(""))
        self.assertFalse(uses_generic_watcher(None))
        self.assertFalse(uses_generic_watcher("-"))

        self.assertTrue(uses_generic_watcher("opencode"))
        self.assertTrue(uses_generic_watcher("cursor"))
        self.assertTrue(uses_generic_watcher("cursor-agent"))
        self.assertTrue(uses_generic_watcher("agent"))
        self.assertTrue(uses_generic_watcher("grok"))
        self.assertTrue(uses_generic_watcher("aider", {"agents": {"aider": {"command": ["aider"]}}}))

        override_cfg = {
            "agents": {
                "claude": {"detection_mode": "generic_watcher"},
                "opencode": {"detection_mode": "hooks"},
                "zeta": {"command": ["zeta-bin"]},
                "alpha": {"command": ["alpha-bin"]},
            }
        }
        self.assertTrue(uses_generic_watcher("claude", override_cfg))
        self.assertFalse(uses_generic_watcher("opencode", override_cfg))

        fake_bins = {
            "claude": "/opt/homebrew/bin/claude",
            "agent": "/usr/local/bin/agent",
            "zeta-bin": "/usr/local/bin/zeta-bin",
        }
        listed = list_harnesses(override_cfg, which_fn=fake_bins.get)
        self.assertEqual(
            [item["name"] for item in listed],
            ["agy", "claude", "codex", "opencode", "cursor", "grok", "alpha", "zeta"],
        )
        by_name = {item["name"]: item for item in listed}
        self.assertTrue(by_name["claude"]["installed"])
        self.assertEqual(by_name["claude"]["resolved_bin"], "/opt/homebrew/bin/claude")
        self.assertTrue(by_name["cursor"]["installed"])
        self.assertEqual(by_name["cursor"]["resolved_bin"], "/usr/local/bin/agent")
        self.assertFalse(by_name["grok"]["installed"])
        self.assertIsNone(by_name["grok"]["resolved_bin"])
        self.assertTrue(by_name["zeta"]["installed"])
        self.assertFalse(by_name["alpha"]["installed"])


class ScreenDiffAnalyzerTests(unittest.TestCase):
    def test_fresh_empty_and_welcome_screens(self) -> None:
        self.assertEqual(analyze_pane_screen(""), ("fresh", ""))
        self.assertEqual(analyze_pane_screen("\x1b[2J\x1b[H   \n\n"), ("fresh", ""))
        self.assertEqual(analyze_pane_screen("> \n"), ("fresh", ""))
        self.assertEqual(analyze_pane_screen("❯ █\n"), ("fresh", ""))

        welcome = (
            "╭────────────────────────────╮\n"
            "│   Welcome to OpenCode!     │\n"
            "╰────────────────────────────╯\n"
            "Model: claude-sonnet-4\n"
            "Type a message or /help to get started.\n"
            "› Ask anything...\n"
        )
        self.assertEqual(analyze_pane_screen(welcome), ("fresh", ""))

    def test_working_markers_and_ansi_stripping(self) -> None:
        screen_spinner = "\x1b[36m> fix auth middleware\x1b[0m\nLoading...\r\x1b[33m⠋ Thinking...\x1b[0m\n>"
        status, hint = analyze_pane_screen(screen_spinner)
        self.assertEqual(status, "working")
        self.assertEqual(hint, "fix auth middleware")

        for marker in (
            "Working...",
            "Thinking",
            "Generating response...",
            "Running pytest -q",
            "Executing bash",
            "Searching codebase...",
            "(esc to cancel)",
            "(ctrl+c to interrupt)",
        ):
            st, _ = analyze_pane_screen(f"> refactor parser\n{marker}")
            self.assertEqual(st, "working", msg=f"failed to detect working for {marker!r}")

    def test_waiting_prompts_and_false_positive_guards(self) -> None:
        for prompt_line in (
            "Run bash `pytest`? [y/N]",
            "Continue with edit? (y/n)",
            "Approve tool execution?",
            "Allow bash tool to run rm?",
            "Permission required to write file",
            "Press Enter to confirm",
            "Do you want to apply this change?",
            "Accept? [Accept / Reject]",
            "1. Allow once\n2. Reject\nSelect an option:",
        ):
            st, hint = analyze_pane_screen(f"> fix stripe webhook\n{prompt_line}")
            self.assertEqual(st, "waiting", msg=f"failed for {prompt_line!r}")
            self.assertEqual(hint, "fix stripe webhook")

        st_no_user, hint_no_user = analyze_pane_screen("Allow bash tool? [y/N]")
        self.assertEqual(st_no_user, "waiting")
        self.assertEqual(hint_no_user, "Allow bash tool?")

        # Old confirmation prompt > 30 non-empty lines up should be ignored.
        old_waiting = "Allow bash tool? [y/N]\n" + "\n".join(f"log line {i}" for i in range(35)) + "\n>"
        st_old, _ = analyze_pane_screen(old_waiting)
        self.assertEqual(st_old, "idle")

        # Traceback permission denied / past-tense approved should NOT trigger waiting.
        st_err, _ = analyze_pane_screen(
            "> run tests\nPermissionError: [Errno 13] Permission denied: '/etc/shadow'\nApproved previously.\n>"
        )
        self.assertEqual(st_err, "idle")

    def test_full_transition_sequence_and_unchanged_polls_debounce(self) -> None:
        welcome = "Grok CLI\nReady.\n>"
        self.assertEqual(analyze_pane_screen(welcome), ("fresh", ""))

        working1 = "> add oauth login\n⠋ Thinking..."
        self.assertEqual(
            analyze_pane_screen(working1, prev_text=welcome, unchanged_polls=0),
            ("working", "add oauth login"),
        )

        waiting = "> add oauth login\nAllow edit tool on auth.py? [y/N]"
        self.assertEqual(
            analyze_pane_screen(waiting, prev_text=working1, unchanged_polls=0),
            ("waiting", "add oauth login"),
        )
        # Stays waiting even after multiple unchanged polls.
        self.assertEqual(
            analyze_pane_screen(waiting, prev_text=waiting, unchanged_polls=3),
            ("waiting", "add oauth login"),
        )

        working2 = "> add oauth login\nApplying patch to auth.py\n⠙ Working..."
        self.assertEqual(
            analyze_pane_screen(working2, prev_text=waiting, unchanged_polls=0),
            ("working", "add oauth login"),
        )

        # Streaming output without prompt: unchanged_polls=0 -> working, 1 -> working, 2 -> idle.
        stream = "> add oauth login\nUpdated auth.py and added tests."
        self.assertEqual(
            analyze_pane_screen(stream, prev_text=working2, unchanged_polls=0),
            ("working", "add oauth login"),
        )
        self.assertEqual(
            analyze_pane_screen(stream, prev_text=stream, unchanged_polls=1),
            ("working", "add oauth login"),
        )
        self.assertEqual(
            analyze_pane_screen(stream, prev_text=stream, unchanged_polls=2),
            ("idle", "add oauth login"),
        )

        # Prompt line after work transitions to idle immediately.
        idle_prompt = "> add oauth login\nStreaming updates finished.\n❯\n? for help · ctrl+c to quit"
        self.assertEqual(
            analyze_pane_screen(idle_prompt, prev_text=working2, unchanged_polls=0),
            ("idle", "add oauth login"),
        )


class GenericWatcherPollTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_watcher_cache()

    def test_poll_lifecycle_transitions_and_unchanged_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_config(root / "missing.toml")
            cfg["alerts"]["sound_enabled"] = False
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0"}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "panemog",
                        "agent": "opencode",
                        "title": "opencode · 1",
                        "title_source": "fresh",
                        "status": "fresh",
                        "cwd": "/tmp/callbridge",
                    },
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "panemog",
                        "agent": "claude",
                        "title": "claude task",
                        "title_source": "llm",
                        "status": "working",
                        "cwd": "/tmp/callbridge",
                    },
                )

                screens: dict[str, str] = {
                    "terminal_1": "Welcome to OpenCode\n>",
                }
                live_panes = [
                    {"id": "terminal_1", "is_plugin": False, "is_focused": False, "terminal_command": "opencode"},
                    {"id": "terminal_2", "is_plugin": False, "is_focused": True, "terminal_command": "claude"},
                ]

                with (
                    mock.patch("panemog.harnesses.list_panes", return_value=live_panes),
                    mock.patch("panemog.harnesses.dump_screen", side_effect=lambda _s, pid: screens[pid]) as mock_dump,
                    mock.patch("panemog.harnesses.apply_pane_appearance") as mock_apply,
                    mock.patch("panemog.alerts.trigger_alert") as mock_alert,
                    mock.patch("panemog.history.record_state_event") as mock_hist,
                    mock.patch("panemog.atari_sfx.play_cue") as mock_sfx,
                ):
                    # Poll 1: welcome screen stays fresh, no state write/appearance call.
                    self.assertEqual(poll_generic_watcher_panes("panemog", cfg, now=100.0), [])
                    mock_dump.assert_called_once_with("panemog", "terminal_1")
                    mock_apply.assert_not_called()

                    # Poll 2: user submits prompt -> working + heuristic title summary.
                    screens["terminal_1"] = "> fix stripe webhook retries\n⠋ Thinking..."
                    updated = poll_generic_watcher_panes("panemog", cfg, now=101.0)
                    self.assertEqual(updated, ["1"])
                    st1 = load_pane_state("panemog", "1")
                    self.assertEqual(st1["status"], "working")
                    self.assertEqual(st1["title"], "fix stripe webhook")
                    self.assertEqual(st1["title_source"], "heuristic")
                    mock_apply.assert_called_once()
                    self.assertEqual(mock_apply.call_args.args[4], "working")
                    self.assertEqual(mock_apply.call_args.args[5], "fix stripe webhook")
                    mock_alert.assert_not_called()
                    mock_sfx.assert_not_called()

                    # Poll 3: identical working screen -> no rewrite/appearance call.
                    mock_apply.reset_mock()
                    self.assertEqual(poll_generic_watcher_panes("panemog", cfg, now=102.0), [])
                    mock_apply.assert_not_called()

                    # Poll 4: waiting prompt -> alert + waiting cue.
                    screens["terminal_1"] = "> fix stripe webhook retries\nAllow bash tool to run pytest? [y/N]"
                    updated = poll_generic_watcher_panes("panemog", cfg, now=105.0)
                    self.assertEqual(updated, ["1"])
                    st1 = load_pane_state("panemog", "1")
                    self.assertEqual(st1["status"], "waiting")
                    mock_alert.assert_called_once_with(
                        cfg,
                        "panemog",
                        "1",
                        "waiting",
                        agent="opencode",
                        title="fix stripe webhook",
                        is_focused=False,
                    )
                    mock_sfx.assert_called_once_with("waiting", cfg)

                    # Poll 5: approved -> working again, records waiting_resolved.
                    mock_apply.reset_mock()
                    mock_alert.reset_mock()
                    mock_sfx.reset_mock()
                    screens["terminal_1"] = "> fix stripe webhook retries\nRunning pytest...\n⠙ Working..."
                    updated = poll_generic_watcher_panes("panemog", cfg, now=110.0)
                    self.assertEqual(updated, ["1"])
                    self.assertEqual(load_pane_state("panemog", "1")["status"], "working")
                    mock_hist.assert_called_once()
                    self.assertEqual(mock_hist.call_args.args[3], "waiting_resolved")

                    # Poll 6: returns to prompt -> idle + turn_done + done alert + done cue.
                    mock_hist.reset_mock()
                    screens["terminal_1"] = "> fix stripe webhook retries\nAll 8 tests pass.\n>"
                    updated = poll_generic_watcher_panes("panemog", cfg, now=120.0)
                    self.assertEqual(updated, ["1"])
                    self.assertEqual(load_pane_state("panemog", "1")["status"], "idle")
                    mock_hist.assert_called_once()
                    self.assertEqual(mock_hist.call_args.args[3], "turn_done")
                    mock_alert.assert_called_once_with(
                        cfg,
                        "panemog",
                        "1",
                        "done",
                        agent="opencode",
                        title="fix stripe webhook",
                        is_focused=False,
                    )
                    mock_sfx.assert_called_once_with("done", cfg, agent="opencode")

                    # Poll 7: identical idle screen -> no-op.
                    mock_apply.reset_mock()
                    mock_alert.reset_mock()
                    self.assertEqual(poll_generic_watcher_panes("panemog", cfg, now=121.0), [])
                    mock_apply.assert_not_called()
                    mock_alert.assert_not_called()

                    # Claude hook-backed pane was never polled.
                    self.assertEqual(load_pane_state("panemog", "2")["status"], "working")

    def test_detects_untracked_panes_and_respects_title_lock_and_debounce(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_config(root / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0"}, clear=False):
                save_pane_state(
                    "panemog",
                    "9",
                    {
                        "pane_id": "9",
                        "session": "panemog",
                        "agent": "grok",
                        "title": "pinned task",
                        "title_source": "manual",
                        "title_locked": True,
                        "status": "fresh",
                        "cwd": "/tmp/app",
                    },
                )
                live_panes = [
                    {
                        "id": "terminal_4",
                        "is_plugin": False,
                        "is_focused": True,
                        "terminal_command": "/usr/local/bin/panemog _pane --agent cursor --slot 1 --cwd /tmp/repo",
                    },
                    {
                        "id": "terminal_5",
                        "is_plugin": False,
                        "is_focused": False,
                        "terminal_command": "/bin/zsh",
                    },
                    {
                        "id": "terminal_9",
                        "is_plugin": False,
                        "is_focused": False,
                        "terminal_command": "grok",
                    },
                ]
                screens = {
                    "terminal_4": "> inspect billing handler\nStreaming analysis chunk",
                    "terminal_9": "> different prompt\n⠋ Thinking...",
                }

                with (
                    mock.patch("panemog.harnesses.list_panes", return_value=live_panes),
                    mock.patch("panemog.harnesses.apply_pane_appearance") as mock_apply,
                    mock.patch("panemog.alerts.maybe_trigger_alert", create=True) as mock_maybe_alert,
                    mock.patch("panemog.history.record_state_event"),
                    mock.patch("panemog.atari_sfx.play_cue"),
                ):
                    updated = poll_generic_watcher_panes(
                        "panemog",
                        cfg,
                        now=200.0,
                        dump_fn=lambda _s, pid: screens[pid],
                    )
                    self.assertEqual(sorted(updated), ["4", "9"])
                    self.assertEqual(load_pane_state("panemog", "4")["agent"], "cursor")
                    self.assertEqual(load_pane_state("panemog", "4")["cwd"], "/tmp/repo")
                    self.assertEqual(load_pane_state("panemog", "4")["status"], "working")
                    self.assertEqual(load_pane_state("panemog", "4")["title"], "inspect billing handler")
                    # Locked title preserved on pane 9.
                    self.assertEqual(load_pane_state("panemog", "9")["title"], "pinned task")
                    # Plain zsh pane 5 was not tracked.
                    self.assertEqual(load_pane_state("panemog", "5"), {})

                    # Debounce: 1 unchanged poll stays working; 2nd unchanged poll settles to idle.
                    self.assertEqual(
                        poll_generic_watcher_panes("panemog", cfg, now=201.0, dump_fn=lambda _s, pid: screens[pid]),
                        [],
                    )
                    screens["terminal_9"] = "> different prompt\nStill spinning ⠙"
                    updated_idle = poll_generic_watcher_panes(
                        "panemog",
                        cfg,
                        now=202.0,
                        dump_fn=lambda _s, pid: screens[pid],
                    )
                    self.assertEqual(updated_idle, ["4"])
                    self.assertEqual(load_pane_state("panemog", "4")["status"], "idle")
                    mock_maybe_alert.assert_called_once()
                    self.assertTrue(mock_maybe_alert.call_args.kwargs["is_focused"])
                    self.assertGreaterEqual(mock_apply.call_count, 3)

                self.assertEqual(
                    detect_harness_from_command("env A=1 /opt/bin/cursor-agent --model sonnet", cfg),
                    ("cursor", ""),
                )
                self.assertEqual(
                    detect_harness_from_command(
                        'python3 -m panemog _pane --agent opencode --slot 1 --cwd "/tmp/my app"',
                        cfg,
                    ),
                    ("opencode", "/tmp/my app"),
                )
                self.assertIsNone(detect_harness_from_command("/bin/zsh", cfg))

    def test_resilience_empty_dump_clear_to_fresh_and_summarize_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_config(root / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0"}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "cursor",
                        "title": "cursor · 3",
                        "title_source": "fresh",
                        "status": "fresh",
                        "cwd": "/tmp/app",
                    },
                )
                screen_val = ["> build rate limiter\n⠋ Working..."]
                with (
                    mock.patch("panemog.harnesses.list_panes", return_value=[]),
                    mock.patch("panemog.harnesses.apply_pane_appearance") as mock_apply,
                    mock.patch("panemog.summarizer.summarize_prompt", create=True, return_value=("rate limiter", "llm")),
                    mock.patch("panemog.alerts.trigger_alert", side_effect=RuntimeError("boom")),
                    mock.patch("panemog.history.record_state_event", side_effect=RuntimeError("boom")),
                    mock.patch("panemog.atari_sfx.play_cue", side_effect=RuntimeError("boom")),
                ):
                    updated = poll_generic_watcher_panes(
                        "panemog", cfg, now=300.0, dump_fn=lambda _s, _p: screen_val[0]
                    )
                    self.assertEqual(updated, ["3"])
                    st3 = load_pane_state("panemog", "3")
                    self.assertEqual(st3["status"], "working")
                    self.assertEqual(st3["title"], "rate limiter")
                    self.assertEqual(st3["title_source"], "llm")

                    # Transient empty dump_screen must NOT reset working pane to fresh.
                    screen_val[0] = ""
                    self.assertEqual(
                        poll_generic_watcher_panes(
                            "panemog", cfg, now=301.0, dump_fn=lambda _s, _p: screen_val[0]
                        ),
                        [],
                    )
                    self.assertEqual(load_pane_state("panemog", "3")["status"], "working")

                    # Returning to welcome screen (e.g. /clear) transitions back to fresh cleanly even if side effects throw.
                    screen_val[0] = "Cursor Agent\nReady.\n❯"
                    updated2 = poll_generic_watcher_panes(
                        "panemog", cfg, now=302.0, dump_fn=lambda _s, _p: screen_val[0]
                    )
                    self.assertEqual(updated2, ["3"])
                    st3_after = load_pane_state("panemog", "3")
                    self.assertEqual(st3_after["status"], "fresh")
                    self.assertEqual(st3_after["title"], "new session")
                    self.assertEqual(st3_after["title_source"], "fresh")
                    self.assertEqual(mock_apply.call_count, 2)

    def test_returned_specs_do_not_mutate_registry(self) -> None:
        spec = get_harness_spec("cursor")
        spec["command"].append("--bad")
        entries = default_agent_entries()
        entries["cursor"]["command"].append("--bad2")
        self.assertEqual(HARNESS_REGISTRY["cursor"]["command"], ["cursor-agent"])


class CmdHarnessesTests(unittest.TestCase):
    def test_cmd_harnesses_json_and_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '[agents.mybot]\ncommand = ["mybot-cli"]\nemoji = "🤖"\n',
                encoding="utf-8",
            )
            fake_bins = {
                "claude": "/opt/homebrew/bin/claude",
                "opencode": "/usr/local/bin/opencode",
                "cursor-agent": "/usr/local/bin/cursor-agent",
            }

            out_json = io.StringIO()
            with (
                mock.patch("panemog.harnesses.shutil.which", side_effect=fake_bins.get),
                redirect_stdout(out_json),
            ):
                rc = cmd_harnesses(
                    argparse.Namespace(config=str(cfg_path), json=True)
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out_json.getvalue())
            self.assertEqual(payload["count"], 7)
            names = [h["name"] for h in payload["harnesses"]]
            self.assertEqual(
                names,
                ["agy", "claude", "codex", "opencode", "cursor", "grok", "mybot"],
            )
            by_name = {h["name"]: h for h in payload["harnesses"]}
            self.assertTrue(by_name["cursor"]["installed"])
            self.assertEqual(by_name["cursor"]["resolved_bin"], "/usr/local/bin/cursor-agent")
            self.assertEqual(by_name["mybot"]["detection_mode"], "generic_watcher")
            self.assertFalse(by_name["mybot"]["installed"])

            out_table = io.StringIO()
            with (
                mock.patch("panemog.harnesses.shutil.which", side_effect=fake_bins.get),
                redirect_stdout(out_table),
            ):
                rc2 = cmd_harnesses(
                    argparse.Namespace(config=str(cfg_path), json=False)
                )
            self.assertEqual(rc2, 0)
            text = out_table.getvalue()
            lines = text.splitlines()
            self.assertIn("HARNESS", lines[0])
            self.assertIn("INSTALLED", lines[0])
            self.assertIn("DETECTION", lines[0])
            self.assertIn("COMMAND", lines[0])
            self.assertIn("PATH", lines[0])
            self.assertIn("opencode", text)
            self.assertIn("cursor-agent", text)
            self.assertIn("generic_watcher", text)
            self.assertIn("/usr/local/bin/cursor-agent", text)
            self.assertIn("mybot", text)


if __name__ == "__main__":
    unittest.main()
