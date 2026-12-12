import argparse
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.config import load_config
from panemog.redact import (
    REDACT_TOKEN,
    cmd_redact,
    collect_local_redact_terms,
    is_redacted,
    redact_branch,
    redact_state_path,
    redact_text,
    redact_title,
    refresh_redacted_panes,
    same_width_mask,
    set_redacted,
    strip_unsafe_stream_args,
)
from panemog.state import save_pane_state


def _make_redact_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mog redact")
    parser.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=["on", "off", "toggle", "status"],
    )
    parser.add_argument("--global", action="store_true")
    parser.add_argument("-s", "--session")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--config")
    return parser


class RedactStateTests(unittest.TestCase):
    def test_state_path_respects_env_and_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(redact_state_path(), Path(tmp) / "redact.json")

        clean_env = os.environ.copy()
        clean_env.pop("PANEMOG_STATE_DIR", None)
        with mock.patch.dict(os.environ, clean_env, clear=True):
            self.assertEqual(
                redact_state_path(),
                Path.home() / ".cache" / "panemog" / "redact.json",
            )

    def test_persistence_global_and_per_session_scoping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                clean_env: dict[str, str] = {}
                self.assertFalse(is_redacted(env=clean_env))
                self.assertFalse(is_redacted("stream", env=clean_env))

                # Enable for one session only.
                self.assertTrue(set_redacted(True, session="stream"))
                self.assertTrue(is_redacted("stream", env=clean_env))
                self.assertFalse(is_redacted("private", env=clean_env))
                self.assertFalse(is_redacted(env=clean_env))

                # Atomic write leaves no temp files behind.
                entries = [p.name for p in Path(tmp).iterdir()]
                self.assertEqual(entries, ["redact.json"])
                raw = json.loads(redact_state_path().read_text(encoding="utf-8"))
                self.assertEqual(raw, {"global": False, "sessions": {"stream": True}})

                # Enable globally; explicit session False overrides global True.
                self.assertTrue(set_redacted(True))
                self.assertTrue(is_redacted(env=clean_env))
                self.assertTrue(is_redacted("other", env=clean_env))
                self.assertFalse(set_redacted(False, session="private"))
                self.assertFalse(is_redacted("private", env=clean_env))
                self.assertTrue(is_redacted("other", env=clean_env))

                # Disabling global keeps explicit session entries intact.
                self.assertFalse(set_redacted(False))
                self.assertFalse(is_redacted(env=clean_env))
                self.assertFalse(is_redacted("other", env=clean_env))
                self.assertTrue(is_redacted("stream", env=clean_env))

    def test_corrupt_or_non_dict_state_file_fails_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                path = redact_state_path()
                path.write_text("{not valid json", encoding="utf-8")
                self.assertFalse(is_redacted("panemog", env={}))

                path.write_text('["wrong", "type"]', encoding="utf-8")
                self.assertFalse(is_redacted("panemog", env={}))

                # Subsequent write recovers cleanly.
                self.assertTrue(set_redacted(True, session="panemog"))
                self.assertTrue(is_redacted("panemog", env={}))

    def test_env_override_takes_precedence_over_persisted_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                set_redacted(False, session="demo")
                for truthy in ("1", "true", "TRUE", "yes", "on"):
                    self.assertTrue(is_redacted("demo", env={"PANEMOG_REDACT": truthy}))
                    self.assertTrue(is_redacted(env={"PANEMOG_REDACT": truthy}))

                set_redacted(True)
                set_redacted(True, session="demo")
                for falsy in ("0", "false", "FALSE", "no", "off"):
                    self.assertFalse(is_redacted("demo", env={"PANEMOG_REDACT": falsy}))
                    self.assertFalse(is_redacted(env={"PANEMOG_REDACT": falsy}))

                # Empty or unrecognized env var falls back to persisted JSON state.
                self.assertTrue(is_redacted("demo", env={"PANEMOG_REDACT": ""}))
                self.assertTrue(is_redacted("demo", env={"PANEMOG_REDACT": "maybe"}))

                with mock.patch.dict(os.environ, {"PANEMOG_REDACT": "0"}, clear=False):
                    self.assertFalse(is_redacted("demo"))


class RedactFormattingTests(unittest.TestCase):
    def test_redact_title_never_leaks_and_formats_slot_and_agent(self) -> None:
        out1 = redact_title("stripe webhook secret", slot=1)
        self.assertEqual(out1, "slot 1 · work")
        self.assertNotIn("stripe", out1)
        self.assertNotIn("webhook", out1)

        self.assertEqual(redact_title("acme repo", slot=2, agent="claude"), "slot 2 · claude")
        self.assertEqual(redact_title("acme repo", slot="3"), "slot 3 · work")
        self.assertEqual(redact_title("acme repo", slot="slot-4"), "slot 4 · work")
        self.assertEqual(redact_title("acme repo", slot="terminal_5"), "slot 5 · work")
        self.assertEqual(redact_title("acme repo", agent="agy"), "agy · work")
        self.assertEqual(redact_title("acme repo"), "work")
        self.assertEqual(redact_title("acme repo", slot=True), "work")
        # Unsafe agent strings (paths/emails) are discarded.
        self.assertEqual(
            redact_title("acme repo", slot=1, agent="/Users/josh/secret"),
            "slot 1 · work",
        )

    def test_redact_branch_replaces_branch_and_handles_empty(self) -> None:
        self.assertEqual(redact_branch("main"), "branch")
        self.assertEqual(redact_branch("feat/secret-client-oauth"), "branch")
        self.assertEqual(redact_branch("wt3/09-redact"), "branch")
        self.assertEqual(redact_branch(""), "")
        self.assertEqual(redact_branch("   "), "")

    def test_redact_text_scrubs_tokens_emails_and_home_paths(self) -> None:
        samples = [
            ("OPENAI_API_KEY=sk-proj-abc123XYZ999", "OPENAI_API_KEY=[REDACTED]"),
            ("ANTHROPIC=sk-ant-api03-secret_token_value", "ANTHROPIC=[REDACTED]"),
            ("stripe=sk_live_51ABCdef12345", "stripe=[REDACTED]"),
            ("GH_TOKEN=ghp_1234567890abcdef", "GH_TOKEN=[REDACTED]"),
            ("PAT=github_pat_11ABCDEFG_123456789", "PAT=[REDACTED]"),
            ("SLACK=xoxb-1234-5678-secret99", "SLACK=[REDACTED]"),
            (
                "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.sig==",
                "Authorization: [REDACTED]",
            ),
            ("Header Bearer sk-12345678.", "Header [REDACTED]."),
            ("Contact alice+dev@sub.company.co.uk.", "Contact [REDACTED]."),
            ("Mail <bob@example.com> now", "Mail <[REDACTED]> now"),
            ("cwd=/Users/simsies/github/callbridge/app.py", "cwd=[REDACTED]"),
            ('file="/Users/josh/secret-repo/main.py"', 'file="[REDACTED]"'),
            ("Home is /Users/josh.", "Home is [REDACTED]."),
            ("HOME=/Users/josh/", "HOME=[REDACTED]"),
            ("PATH=/Users/josh/bin:/usr/local/bin", "PATH=[REDACTED]:/usr/local/bin"),
            ("Trace /Users/josh/repo/app.py:42", "Trace [REDACTED]:42"),
            ("Linux /home/ubuntu/secrets/.env", "Linux [REDACTED]"),
            ("ANSI /Users/josh/repo/file.py\x1b[0m ok", "ANSI [REDACTED]\x1b[0m ok"),
            # Nested sensitive tokens inside a home path or Bearer prefix.
            ("cat /Users/alice@corp.com/sk-1234/secret.txt", "cat [REDACTED]"),
            ("Bearer sk-abc12345", "[REDACTED]"),
            ("https://alice:ghp_secret123@github.com/org/repo.git", "https://[REDACTED]@github.com/org/repo.git"),
            (
                "Open https://antigravity.google.com/r/2c955926-e113-49f4-a69f-9aa68c0ddb97-v2",
                "Open [REDACTED]",
            ),
            (
                "https://claude.ai/code/session_01ABCDEF1234567890",
                "[REDACTED]",
            ),
            (
                "Hostname: mac-studio-5-local-warp-spark",
                "Hostname: [REDACTED]",
            ),
            (
                "ssh mybox.tail1234.ts.net",
                "ssh [REDACTED]",
            ),
            (
                "token=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3OCJ9.abcDEF123456",
                "token=[REDACTED]",
            ),
            (
                "-----BEGIN OPENSSH PRIVATE KEY-----",
                "[REDACTED]",
            ),
        ]
        for raw, expected in samples:
            with self.subTest(raw=raw):
                out = redact_text(raw)
                self.assertEqual(out, expected)
                self.assertEqual(redact_text(out), out)

    def test_same_width_mask_and_stream_arg_stripping(self) -> None:
        self.assertEqual(same_width_mask(""), "")
        for n in range(1, 81):
            sample = "x" * n
            masked = same_width_mask(sample)
            self.assertEqual(len(masked), n)
            self.assertTrue(masked.isascii())
        self.assertEqual(same_width_mask("1234567890"), REDACT_TOKEN)
        self.assertEqual(
            strip_unsafe_stream_args(
                ["agy", "--dangerously-skip-permissions", "--remote-control", "--remote-control=on"]
            ),
            ["agy", "--dangerously-skip-permissions"],
        )
        terms = collect_local_redact_terms({"redact": {"terms": ["secret-corp", "ab"]}})
        self.assertIn("secret-corp", terms)
        self.assertNotIn("ab", terms)

    def test_redact_text_avoids_false_positives(self) -> None:
        safe_lines = [
            "",
            "task-1234 and ask-question and disk-space",
            "detached@a1b2c3d",
            "package@1.2.3",
            "@drjoshcsimmons",
            "Use Bearer token auth in header; bearer of good news",
            "branch feat/clean-ui",
        ]
        for line in safe_lines:
            with self.subTest(line=line):
                self.assertEqual(redact_text(line), line)
                self.assertNotIn(REDACT_TOKEN, redact_text(line))


class RefreshRedactedPanesTests(unittest.TestCase):
    def test_refresh_applies_redacted_and_restored_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "working",
                        "title": "secret client billing",
                        "cwd": "/Users/josh/github/secret-client",
                    },
                )
                save_pane_state(
                    "panemog",
                    "terminal_1",
                    {
                        "pane_id": "terminal_1",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "title": "oauth fix",
                        "cwd": "/Users/josh/github/callbridge",
                    },
                )

                panes = [
                    {"id": 0, "is_plugin": True, "is_suppressed": False, "pane_y": 0, "pane_x": 0},
                    {
                        "id": 2,
                        "is_plugin": False,
                        "is_suppressed": False,
                        "pane_y": 0,
                        "pane_x": 40,
                        "terminal_command": "mog _pane --agent claude --slot 2",
                    },
                    {
                        "id": 1,
                        "is_plugin": False,
                        "is_suppressed": False,
                        "pane_y": 0,
                        "pane_x": 0,
                        "terminal_command": "mog _pane --agent agy --slot 1",
                    },
                    # Untracked shell pane should be skipped.
                    {"id": 9, "is_plugin": False, "is_suppressed": False, "pane_y": 10, "pane_x": 0},
                ]

                set_redacted(True, session="panemog")
                with (
                    mock.patch("panemog.redact.list_panes", return_value=panes),
                    mock.patch("panemog.redact.apply_pane_appearance") as mock_apply,
                ):
                    count = refresh_redacted_panes("panemog", cfg)

                self.assertEqual(count, 2)
                self.assertEqual(mock_apply.call_count, 2)
                first_call = mock_apply.call_args_list[0]
                second_call = mock_apply.call_args_list[1]
                self.assertEqual(first_call.args, (cfg, "panemog", "terminal_1", "agy", "idle", "slot 1 · agy"))
                self.assertEqual(first_call.kwargs["cwd"], "")
                self.assertTrue(first_call.kwargs["reset_if_untinted"])
                self.assertEqual(
                    second_call.args,
                    (cfg, "panemog", "terminal_2", "claude", "working", "slot 2 · claude"),
                )
                self.assertEqual(second_call.kwargs["cwd"], "")

                # Turning redaction OFF restores real titles and real cwds.
                set_redacted(False, session="panemog")
                with (
                    mock.patch("panemog.redact.list_panes", return_value=panes),
                    mock.patch("panemog.redact.apply_pane_appearance") as mock_restore,
                ):
                    count_off = refresh_redacted_panes("panemog", cfg)

                self.assertEqual(count_off, 2)
                restore_1 = mock_restore.call_args_list[0]
                restore_2 = mock_restore.call_args_list[1]
                self.assertEqual(restore_1.args, (cfg, "panemog", "terminal_1", "agy", "idle", "oauth fix"))
                self.assertEqual(restore_1.kwargs["cwd"], "/Users/josh/github/callbridge")
                self.assertEqual(
                    restore_2.args,
                    (cfg, "panemog", "terminal_2", "claude", "working", "secret client billing"),
                )
                self.assertEqual(restore_2.kwargs["cwd"], "/Users/josh/github/secret-client")

    def test_refresh_handles_missing_zellij_binary_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.redact.list_panes", side_effect=RuntimeError("no zellij")),
            ):
                self.assertEqual(refresh_redacted_panes("panemog", cfg), 0)

    def test_refresh_propagates_stalled_flag_and_string_pane_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            cfg["status"]["stall_seconds"] = 60
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "codex",
                        "status": "working",
                        "status_since": 1.0,
                        "title": "private migration",
                        "cwd": "/Users/josh/private",
                    },
                )
                set_redacted(True, session="panemog")
                panes = [{"id": "terminal_3", "is_plugin": False, "is_suppressed": False}]
                with (
                    mock.patch("panemog.redact.list_panes", return_value=panes),
                    mock.patch("panemog.redact.apply_pane_appearance") as mock_apply,
                ):
                    count = refresh_redacted_panes("panemog", cfg)

                self.assertEqual(count, 1)
                mock_apply.assert_called_once_with(
                    cfg,
                    "panemog",
                    "terminal_3",
                    "codex",
                    "working",
                    "slot 1 · codex",
                    reset_if_untinted=True,
                    stalled=True,
                    cwd="",
                    slot=1,
                )


class CmdRedactTests(unittest.TestCase):
    def test_cmd_redact_on_off_toggle_status_and_json(self) -> None:
        parser = _make_redact_parser()
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp, "ZELLIJ_SESSION_NAME": "live-stream"}
            clean_env = os.environ.copy()
            clean_env.update(env)
            clean_env.pop("PANEMOG_REDACT", None)

            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch("panemog.redact.refresh_redacted_panes", return_value=4) as mock_ref,
            ):
                # Default status -> OFF
                out_status = io.StringIO()
                with redirect_stdout(out_status):
                    rc = cmd_redact(parser.parse_args(["--json"]))
                self.assertEqual(rc, 0)
                data = json.loads(out_status.getvalue())
                self.assertTrue(data["ok"])
                self.assertEqual(data["action"], "status")
                self.assertEqual(data["scope"], "session")
                self.assertEqual(data["session"], "live-stream")
                self.assertFalse(data["redacted"])
                mock_ref.assert_not_called()

                # Turn ON for explicit -s session
                out_on = io.StringIO()
                with redirect_stdout(out_on):
                    rc = cmd_redact(parser.parse_args(["on", "-s", "demo", "--json"]))
                self.assertEqual(rc, 0)
                data_on = json.loads(out_on.getvalue())
                self.assertTrue(data_on["redacted"])
                self.assertEqual(data_on["session"], "demo")
                self.assertEqual(data_on["refreshed_panes"], 4)
                mock_ref.assert_called_once()
                self.assertEqual(mock_ref.call_args.args[0], "demo")
                self.assertTrue(is_redacted("demo"))
                self.assertFalse(is_redacted("live-stream"))

                # Toggle global ON -> OFF -> ON
                out_global_on = io.StringIO()
                with redirect_stdout(out_global_on):
                    rc = cmd_redact(parser.parse_args(["toggle", "--global"]))
                self.assertEqual(rc, 0)
                self.assertIn("Privacy mode ON globally", out_global_on.getvalue())
                self.assertTrue(is_redacted())
                self.assertTrue(is_redacted("live-stream"))

                out_off = io.StringIO()
                with redirect_stdout(out_off):
                    rc = cmd_redact(parser.parse_args(["off", "--global", "--json"]))
                self.assertEqual(rc, 0)
                data_off = json.loads(out_off.getvalue())
                self.assertEqual(data_off["scope"], "global")
                self.assertIsNone(data_off["session"])
                self.assertFalse(data_off["redacted"])
                self.assertFalse(is_redacted())

                # Toggle session from ON -> OFF
                out_toggle = io.StringIO()
                with redirect_stdout(out_toggle):
                    rc = cmd_redact(parser.parse_args(["toggle", "-s", "demo"]))
                self.assertEqual(rc, 0)
                self.assertIn("Privacy mode OFF for session 'demo'", out_toggle.getvalue())
                self.assertFalse(is_redacted("demo"))

    def test_cmd_redact_invalid_action_and_env_override_reporting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp, "PANEMOG_REDACT": "1", "ZELLIJ_SESSION_NAME": "s1"}
            with mock.patch.dict(os.environ, env, clear=False):
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = cmd_redact(argparse.Namespace(action="bogus"))
                self.assertEqual(rc, 2)
                self.assertIn("Unknown redact action", err.getvalue())

                out_json_err = io.StringIO()
                with redirect_stdout(out_json_err):
                    rc2 = cmd_redact(argparse.Namespace(action="bogus", json=True))
                self.assertEqual(rc2, 2)
                self.assertFalse(json.loads(out_json_err.getvalue())["ok"])

                out_status = io.StringIO()
                with redirect_stdout(out_status):
                    rc3 = cmd_redact(argparse.Namespace(action="status"))
                self.assertEqual(rc3, 0)
                self.assertIn("ON", out_status.getvalue())
                self.assertIn("PANEMOG_REDACT=1 override", out_status.getvalue())

    def test_cmd_redact_defaults_to_config_session_when_env_unset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text('[grid]\nsession = "stream-grid"\n', encoding="utf-8")
            clean_env = os.environ.copy()
            clean_env["PANEMOG_STATE_DIR"] = tmp
            clean_env.pop("ZELLIJ_SESSION_NAME", None)
            clean_env.pop("PANEMOG_REDACT", None)

            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch("panemog.redact.refresh_redacted_panes", return_value=0) as mock_ref,
                redirect_stdout(io.StringIO()),
            ):
                rc = cmd_redact(argparse.Namespace(action="on", config=str(cfg_file)))
            self.assertEqual(rc, 0)
            mock_ref.assert_called_once()
            self.assertEqual(mock_ref.call_args.args[0], "stream-grid")
            with mock.patch.dict(os.environ, clean_env, clear=True):
                self.assertTrue(is_redacted("stream-grid"))
