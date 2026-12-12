"""Unit and ephemeral HTTP/SSE integration tests for ``panemog.web_cockpit``."""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import subprocess
import tempfile
import threading
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from http.client import HTTPMessage
from pathlib import Path
from typing import Any
from unittest import mock

from panemog.config import load_config
from panemog.redact import REDACT_TOKEN, is_redacted, set_redacted
from panemog.state import save_pane_state
from panemog.web_cockpit import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_BODY_BYTES,
    build_cockpit_snapshot,
    build_cockpit_url,
    cmd_serve,
    configure_serve_parser,
    create_cockpit_server,
    detect_tailscale_ip,
    execute_cockpit_action,
    generate_serve_token,
    render_cockpit_html,
    verify_bearer_token,
)


def _sample_panes() -> list[dict[str, Any]]:
    return [
        {
            "id": 0,
            "is_plugin": True,
            "is_suppressed": False,
            "title": "compact-bar",
            "pane_x": 0,
            "pane_y": 24,
        },
        {
            "id": 1,
            "is_plugin": False,
            "is_suppressed": False,
            "is_focused": True,
            "title": "claude · 1",
            "terminal_command": "mog --agent claude --slot 1 --cwd /Users/alice/secret-repo",
            "pane_x": 0,
            "pane_y": 0,
            "pane_columns": 80,
            "pane_rows": 24,
        },
        {
            "id": 2,
            "is_plugin": False,
            "is_suppressed": False,
            "is_focused": False,
            "title": "codex · 2",
            "terminal_command": "mog --agent codex --slot 2 --cwd /Users/alice/infra",
            "pane_x": 80,
            "pane_y": 0,
            "pane_columns": 80,
            "pane_rows": 24,
        },
        {
            "id": 9,
            "is_plugin": False,
            "is_suppressed": True,
            "title": "hidden-pane",
            "pane_x": 0,
            "pane_y": 0,
        },
    ]


class SecurityTests(unittest.TestCase):
    def test_defaults_and_token_generation(self) -> None:
        self.assertEqual(DEFAULT_HOST, "127.0.0.1")
        self.assertEqual(DEFAULT_PORT, 8765)
        tok1 = generate_serve_token()
        tok2 = generate_serve_token()
        self.assertGreaterEqual(len(tok1), 24)
        self.assertNotEqual(tok1, tok2)

    def test_detect_tailscale_ip_valid_and_failure_cases(self) -> None:
        ok_res = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="100.64.12.34\n", stderr=""
        )
        with mock.patch(
            "panemog.web_cockpit.subprocess.run", return_value=ok_res
        ) as mock_run:
            self.assertEqual(detect_tailscale_ip(), "100.64.12.34")
        mock_run.assert_called_once()
        self.assertEqual(mock_run.call_args.args[0], ["tailscale", "ip", "-4"])
        self.assertEqual(mock_run.call_args.kwargs["timeout"], 2.0)
        self.assertEqual(mock_run.call_args.kwargs["stdin"], subprocess.DEVNULL)

        bad_res = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="not-an-ip\nfd7a:115c::1\n", stderr=""
        )
        with mock.patch("panemog.web_cockpit.subprocess.run", return_value=bad_res):
            self.assertIsNone(detect_tailscale_ip())

        fail_res = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="stopped"
        )
        with mock.patch("panemog.web_cockpit.subprocess.run", return_value=fail_res):
            self.assertIsNone(detect_tailscale_ip())

        with mock.patch(
            "panemog.web_cockpit.subprocess.run", side_effect=FileNotFoundError()
        ):
            self.assertIsNone(detect_tailscale_ip())

        with mock.patch(
            "panemog.web_cockpit.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="tailscale", timeout=2.0),
        ):
            self.assertIsNone(detect_tailscale_ip())

    def test_verify_bearer_token_sources_and_no_auth(self) -> None:
        self.assertTrue(verify_bearer_token({}, "", None))
        self.assertTrue(verify_bearer_token({}, "", ""))

        secret = "tok_abc_123"
        self.assertFalse(verify_bearer_token({}, "", secret))
        self.assertFalse(verify_bearer_token({"Authorization": "Bearer wrong"}, "", secret))
        self.assertFalse(verify_bearer_token({"Authorization": "Basic dXNlcjpwYXNz"}, "", secret))
        self.assertFalse(verify_bearer_token({"Authorization": "Bearer \u2603"}, "", secret))

        self.assertTrue(
            verify_bearer_token({"authorization": f"bearer {secret}"}, "", secret)
        )
        msg = HTTPMessage()
        msg["Authorization"] = f"Bearer {secret}"
        self.assertTrue(verify_bearer_token(msg, "", secret))

        self.assertTrue(verify_bearer_token({}, f"token={secret}", secret))
        self.assertTrue(verify_bearer_token({}, f"?foo=1&token={secret}", secret))
        self.assertFalse(verify_bearer_token({}, "token=wrong", secret))

        self.assertTrue(
            verify_bearer_token(
                {"Cookie": f"theme=dark; panemog_token={secret}; foo=bar"},
                "",
                secret,
            )
        )
        self.assertFalse(
            verify_bearer_token({"Cookie": "panemog_token=wrong"}, "", secret)
        )


class SnapshotTests(unittest.TestCase):
    def test_snapshot_filters_plugins_counts_states_and_redacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0", "PANEMOG_REDACT": ""}
            with mock.patch.dict(os.environ, env, clear=False):
                cfg = load_config(Path(tmp) / "missing.toml")
                save_pane_state(
                    "demo",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "demo",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "acme-billing sk-ant-secret123",
                        "cwd": "/Users/alice/secret-repo",
                        "last_prompt": "Deploy prod keys",
                        "slot": 1,
                        "updated": 100.0,
                    },
                )
                save_pane_state(
                    "demo",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "demo",
                        "agent": "codex",
                        "status": "idle",
                        "flash_mode": "done",
                        "flash_token": "tok1",
                        "title": "fix tests",
                        "cwd": "/Users/alice/infra",
                        "slot": 2,
                        "updated": 120.0,
                    },
                )

                screens = {
                    "terminal_1": "Authorization: Bearer super_secret_tok\nApprove? [y/n]\n",
                    "terminal_2": "All tests passed for alice@example.com in /Users/alice/infra\n",
                }

                with (
                    mock.patch("panemog.web_cockpit.list_panes", return_value=_sample_panes()),
                    mock.patch(
                        "panemog.web_cockpit.dump_screen",
                        side_effect=lambda _s, tid: screens.get(tid, ""),
                    ),
                ):
                    snap = build_cockpit_snapshot("demo", cfg, lines=10)

                self.assertEqual(snap["session"], "demo")
                self.assertFalse(snap["redacted"])
                self.assertFalse(snap["sound_enabled"])
                self.assertEqual(
                    snap["counts"],
                    {"total": 2, "waiting": 1, "working": 0, "idle": 1, "fresh": 0, "done": 1},
                )
                pane1, pane2 = snap["panes"]
                self.assertEqual(pane1["pane_id"], "1")
                self.assertEqual(pane1["title"], "acme-billing sk-ant-secret123")
                self.assertIn("super_secret_tok", pane1["tail"])
                self.assertEqual(pane1["cwd"], "/Users/alice/secret-repo")
                self.assertTrue(pane2["is_done"])

                # Enable privacy redaction and verify title, tail, cwd, and prompt are scrubbed.
                set_redacted(True, session="demo")
                with (
                    mock.patch("panemog.web_cockpit.list_panes", return_value=_sample_panes()),
                    mock.patch(
                        "panemog.web_cockpit.dump_screen",
                        side_effect=lambda _s, tid: screens.get(tid, ""),
                    ),
                ):
                    red_snap = build_cockpit_snapshot("demo", cfg, lines=10)

                self.assertTrue(red_snap["redacted"])
                r1, r2 = red_snap["panes"]
                self.assertEqual(r1["title"], "slot 1 · claude")
                self.assertNotIn("acme-billing", r1["title"])
                self.assertNotIn("sk-ant-secret123", r1["title"])
                self.assertNotIn("super_secret_tok", r1["tail"])
                self.assertIn(REDACT_TOKEN, r1["tail"])
                self.assertEqual(r1["cwd"], "")
                self.assertEqual(r1["last_prompt"], "")

                self.assertEqual(r2["title"], "slot 2 · codex")
                self.assertNotIn("alice@example.com", r2["tail"])
                self.assertNotIn("/Users/alice/infra", r2["tail"])
                self.assertIn(REDACT_TOKEN, r2["tail"])

    def test_snapshot_peek_and_list_panes_failures_degrade_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0"}):
                cfg = load_config(Path(tmp) / "missing.toml")
                with (
                    mock.patch("panemog.web_cockpit.list_panes", return_value=_sample_panes()),
                    mock.patch(
                        "panemog.web_cockpit.peek_pane",
                        side_effect=RuntimeError("dump failed"),
                    ),
                ):
                    snap = build_cockpit_snapshot("demo", cfg, lines=15)
                self.assertEqual(len(snap["panes"]), 2)
                self.assertEqual(snap["panes"][0]["tail"], "")
                self.assertEqual(snap["panes"][0]["tail_lines"], [])

                with mock.patch(
                    "panemog.web_cockpit.list_panes",
                    side_effect=RuntimeError("no zellij"),
                ):
                    err_snap = build_cockpit_snapshot("demo", cfg)
                self.assertEqual(err_snap["panes"], [])
                self.assertIn("no zellij", err_snap["error"])


class ActionExecutorTests(unittest.TestCase):
    def test_pane_actions_validate_live_ids_and_execute_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0", "PANEMOG_REDACT": ""}
            with mock.patch.dict(os.environ, env, clear=False):
                cfg = load_config(Path(tmp) / "missing.toml")
                save_pane_state(
                    "demo",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "demo",
                        "agent": "codex",
                        "status": "working",
                        "title": "working task",
                        "cwd": "/tmp/work",
                    },
                )

                with (
                    mock.patch("panemog.web_cockpit.list_panes", return_value=_sample_panes()),
                    mock.patch("panemog.web_cockpit.write_chars", return_value=True) as m_chars,
                    mock.patch("panemog.web_cockpit.write_bytes", return_value=True) as m_bytes,
                    mock.patch("panemog.web_cockpit.focus_pane_id", return_value=True) as m_focus,
                    mock.patch("panemog.web_cockpit.apply_fresh_state") as m_fresh,
                ):
                    # Unknown pane rejected before writing anything.
                    code, res = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="99", payload={"text": "y"}
                    )
                    self.assertEqual(code, 404)
                    self.assertFalse(res["ok"])
                    m_chars.assert_not_called()

                    # Plugin and suppressed panes forbidden (403).
                    code, res = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="0", payload={"text": "y"}
                    )
                    self.assertEqual(code, 403)
                    self.assertFalse(res["ok"])
                    code, res = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="9", payload={"text": "y"}
                    )
                    self.assertEqual(code, 403)
                    m_chars.assert_not_called()

                    # Invalid pane ID / bad payload -> 400.
                    code, _ = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="bad/id", payload={"text": "y"}
                    )
                    self.assertEqual(code, 400)
                    code, _ = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="1", payload={"text": ""}
                    )
                    self.assertEqual(code, 400)

                    # Valid send with enter=True.
                    code, res = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="terminal_1", payload={"text": "y", "enter": True}
                    )
                    self.assertEqual(code, 200)
                    self.assertTrue(res["ok"])
                    m_chars.assert_called_once_with("demo", "terminal_1", "y")
                    m_bytes.assert_called_once_with("demo", "terminal_1", 13)

                    # Send with enter=False skips write_bytes.
                    m_chars.reset_mock()
                    m_bytes.reset_mock()
                    code, res = execute_cockpit_action(
                        "demo", cfg, "send", pane_id="1", payload={"text": "draft", "enter": False}
                    )
                    self.assertEqual(code, 200)
                    m_chars.assert_called_once_with("demo", "terminal_1", "draft")
                    m_bytes.assert_not_called()

                    # Clear sends /clear + Enter and resets fresh state.
                    m_chars.reset_mock()
                    m_bytes.reset_mock()
                    code, res = execute_cockpit_action("demo", cfg, "clear", pane_id="2")
                    self.assertEqual(code, 200)
                    self.assertTrue(res["ok"])
                    m_chars.assert_called_once_with("demo", "terminal_2", "/clear")
                    m_bytes.assert_called_once_with("demo", "terminal_2", 13)
                    m_fresh.assert_called_once_with(
                        cfg, "demo", "2", "codex", cwd="/tmp/work"
                    )

                    # Focus calls focus_pane_id.
                    code, res = execute_cockpit_action("demo", cfg, "focus", pane_id="1")
                    self.assertEqual(code, 200)
                    m_focus.assert_called_once_with("demo", "terminal_1")

    def test_global_actions_balance_sound_and_redact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "", "PANEMOG_REDACT": ""}
            with mock.patch.dict(os.environ, env, clear=False):
                cfg = load_config(Path(tmp) / "missing.toml")

                with mock.patch(
                    "panemog.web_cockpit.rebalance_session",
                    return_value=(True, "Balanced 2 panes -> 2"),
                ) as m_bal:
                    code, res = execute_cockpit_action(
                        "demo", cfg, "action", payload={"action": "balance"}
                    )
                self.assertEqual(code, 200)
                self.assertTrue(res["ok"])
                m_bal.assert_called_once()

                code, res = execute_cockpit_action(
                    "demo", cfg, "action", payload={"action": "sound_toggle"}
                )
                self.assertEqual(code, 200)
                self.assertTrue(res["sound_enabled"])

                with mock.patch("panemog.web_cockpit.refresh_redacted_panes", return_value=2):
                    code, res = execute_cockpit_action(
                        "demo", cfg, "action", payload={"action": "redact_toggle"}
                    )
                self.assertEqual(code, 200)
                self.assertTrue(res["redacted"])
                self.assertTrue(is_redacted("demo"))

                code, res = execute_cockpit_action(
                    "demo", cfg, "action", payload={"action": "nuke"}
                )
                self.assertEqual(code, 400)
                self.assertFalse(res["ok"])


class CockpitServerHTTPTests(unittest.TestCase):
    def _request(
        self,
        port: int,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, HTTPMessage, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, resp.headers, data
        finally:
            conn.close()

    def test_ephemeral_server_auth_state_actions_and_sse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0", "PANEMOG_REDACT": ""}
            with ExitStack() as stack:
                stack.enter_context(mock.patch.dict(os.environ, env, clear=False))
                cfg = load_config(Path(tmp) / "missing.toml")
                save_pane_state(
                    "demo",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "demo",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "secret-project-alpha",
                        "slot": 1,
                        "updated": 100.0,
                    },
                )
                save_pane_state(
                    "demo",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "demo",
                        "agent": "codex",
                        "status": "working",
                        "title": "build-runner",
                        "slot": 2,
                        "updated": 110.0,
                    },
                )

                screens = {
                    "terminal_1": "Proceed with sk-ant-mykey999? [y/n]\n",
                    "terminal_2": "Running unit tests...\n",
                }
                stack.enter_context(
                    mock.patch("panemog.web_cockpit.list_panes", return_value=_sample_panes())
                )
                stack.enter_context(
                    mock.patch(
                        "panemog.web_cockpit.dump_screen",
                        side_effect=lambda _s, tid: screens.get(tid, ""),
                    )
                )
                m_chars = stack.enter_context(
                    mock.patch("panemog.web_cockpit.write_chars", return_value=True)
                )
                m_bytes = stack.enter_context(
                    mock.patch("panemog.web_cockpit.write_bytes", return_value=True)
                )
                m_focus = stack.enter_context(
                    mock.patch("panemog.web_cockpit.focus_pane_id", return_value=True)
                )
                m_fresh = stack.enter_context(
                    mock.patch("panemog.web_cockpit.apply_fresh_state")
                )
                m_bal = stack.enter_context(
                    mock.patch(
                        "panemog.web_cockpit.rebalance_session",
                        return_value=(True, "Balanced 2 panes -> 2"),
                    )
                )
                stack.enter_context(
                    mock.patch("panemog.web_cockpit.refresh_redacted_panes", return_value=2)
                )

                token = "ephemeral-secret-token"
                server = create_cockpit_server(
                    "demo",
                    cfg,
                    host="127.0.0.1",
                    port=0,
                    token=token,
                    interval=0.05,
                    peek_lines=10,
                )
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    port = server.bind_port
                    self.assertGreater(port, 0)

                    # 1. /healthz unauthenticated without sensitive data.
                    status, _, raw = self._request(port, "GET", "/healthz")
                    self.assertEqual(status, 200)
                    health = json.loads(raw.decode("utf-8"))
                    self.assertEqual(health, {"ok": True})

                    # 2. / returns HTML cockpit without leaking token when unauthenticated.
                    status, hdrs, raw = self._request(port, "GET", "/")
                    self.assertEqual(status, 200)
                    self.assertIn("text/html", hdrs.get("Content-Type", ""))
                    html_doc = raw.decode("utf-8")
                    self.assertIn("EventSource", html_doc)
                    self.assertIn("Approve (y)", html_doc)
                    self.assertNotIn(token, html_doc)

                    # 3. /?token=... sets HttpOnly cookie.
                    status, hdrs, _ = self._request(port, "GET", f"/?token={token}")
                    self.assertEqual(status, 200)
                    self.assertIn(f"panemog_token={token}", hdrs.get("Set-Cookie", ""))

                    # 4. /api/state auth checks: 401 vs Bearer vs ?token= vs cookie.
                    status, hdrs, raw = self._request(port, "GET", "/api/state")
                    self.assertEqual(status, 401)
                    self.assertEqual(json.loads(raw), {"ok": False, "error": "Unauthorized"})
                    self.assertEqual(hdrs.get("WWW-Authenticate"), "Bearer")

                    status, _, raw = self._request(
                        port, "GET", "/api/state", headers={"Authorization": "Bearer nope"}
                    )
                    self.assertEqual(status, 401)

                    status, _, raw = self._request(
                        port,
                        "GET",
                        "/api/state",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(status, 200)
                    snap = json.loads(raw.decode("utf-8"))
                    self.assertEqual(snap["counts"]["waiting"], 1)
                    self.assertEqual(snap["panes"][0]["title"], "secret-project-alpha")

                    # Redaction via POST /api/action + ?token= check on /api/state.
                    status, _, raw = self._request(
                        port,
                        "POST",
                        "/api/action",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=json.dumps({"action": "redact_toggle"}).encode("utf-8"),
                    )
                    self.assertEqual(status, 200)
                    self.assertTrue(json.loads(raw)["redacted"])

                    status, _, raw = self._request(
                        port, "GET", f"/api/state?token={token}"
                    )
                    self.assertEqual(status, 200)
                    red_snap = json.loads(raw.decode("utf-8"))
                    self.assertTrue(red_snap["redacted"])
                    self.assertEqual(red_snap["panes"][0]["title"], "slot 1 · claude")
                    self.assertNotIn("sk-ant-mykey999", red_snap["panes"][0]["tail"])
                    self.assertIn(REDACT_TOKEN, red_snap["panes"][0]["tail"])

                    # 5. POST /api/pane/<id>/send, unknown 404, plugin 403, invalid 400, >64KB 400.
                    status, _, raw = self._request(
                        port,
                        "POST",
                        "/api/pane/1/send",
                        headers={"Content-Type": "application/json"},
                        body=b'{"text":"y"}',
                    )
                    self.assertEqual(status, 401)

                    status, _, raw = self._request(
                        port,
                        "POST",
                        "/api/pane/1/send",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=b'{"text":"y","enter":true}',
                    )
                    self.assertEqual(status, 200)
                    self.assertTrue(json.loads(raw)["ok"])
                    m_chars.assert_called_once_with("demo", "terminal_1", "y")
                    m_bytes.assert_called_once_with("demo", "terminal_1", 13)

                    status, _, _ = self._request(
                        port,
                        "POST",
                        "/api/pane/999/send",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=b'{"text":"y"}',
                    )
                    self.assertEqual(status, 404)

                    status, _, _ = self._request(
                        port,
                        "POST",
                        "/api/pane/0/send",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=b'{"text":"y"}',
                    )
                    self.assertEqual(status, 403)

                    status, _, _ = self._request(
                        port,
                        "POST",
                        "/api/pane/1/send",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=b"{not-json",
                    )
                    self.assertEqual(status, 400)

                    oversized = json.dumps({"text": "x" * (MAX_BODY_BYTES + 100)}).encode("utf-8")
                    status, _, _ = self._request(
                        port,
                        "POST",
                        "/api/pane/1/send",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=oversized,
                    )
                    self.assertEqual(status, 400)

                    # Clear, Focus, Sound toggle, and Balance endpoints.
                    m_chars.reset_mock()
                    m_bytes.reset_mock()
                    status, _, raw = self._request(
                        port,
                        "POST",
                        "/api/pane/2/clear",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(status, 200)
                    self.assertTrue(json.loads(raw)["ok"])
                    m_chars.assert_called_once_with("demo", "terminal_2", "/clear")
                    m_bytes.assert_called_once_with("demo", "terminal_2", 13)
                    m_fresh.assert_called_once_with(
                        cfg, "demo", "2", "codex", cwd="/Users/alice/infra"
                    )

                    status, _, _ = self._request(
                        port,
                        "POST",
                        "/api/pane/1/focus",
                        headers={"Cookie": f"panemog_token={token}"},
                    )
                    self.assertEqual(status, 200)
                    m_focus.assert_called_once_with("demo", "terminal_1")

                    status, _, raw = self._request(
                        port,
                        "POST",
                        "/api/action",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=b'{"action":"sound_toggle"}',
                    )
                    self.assertEqual(status, 200)
                    self.assertTrue(json.loads(raw)["ok"])

                    status, _, raw = self._request(
                        port,
                        "POST",
                        "/api/action",
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                        },
                        body=b'{"action":"balance"}',
                    )
                    self.assertEqual(status, 200)
                    m_bal.assert_called_once()

                    # Unknown API route enforces auth first (401), then 404.
                    status, _, _ = self._request(port, "GET", "/api/unknown")
                    self.assertEqual(status, 401)
                    status, _, _ = self._request(
                        port,
                        "GET",
                        "/api/unknown",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(status, 404)

                    # 6. SSE /api/events auth + streaming updates.
                    status, _, _ = self._request(port, "GET", "/api/events")
                    self.assertEqual(status, 401)

                    sse_conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                    try:
                        sse_conn.request("GET", f"/api/events?token={token}")
                        sse_resp = sse_conn.getresponse()
                        self.assertEqual(sse_resp.status, 200)
                        self.assertIn("text/event-stream", sse_resp.getheader("Content-Type", ""))

                        events: list[dict[str, Any]] = []
                        keepalive_seen = False
                        # Read initial snapshot event.
                        while True:
                            line = sse_resp.fp.readline().decode("utf-8")
                            if not line:
                                break
                            if line.startswith("data: "):
                                events.append(json.loads(line[len("data: ") :]))
                                break
                        self.assertEqual(len(events), 1)
                        self.assertEqual(events[0]["counts"]["waiting"], 1)

                        # Wait for at least one keepalive or mutate state to trigger second event.
                        save_pane_state(
                            "demo",
                            "1",
                            {
                                "pane_id": "1",
                                "session": "demo",
                                "agent": "claude",
                                "status": "working",
                                "title": "secret-project-alpha",
                                "slot": 1,
                                "updated": 120.0,
                            },
                        )
                        for _ in range(40):
                            line = sse_resp.fp.readline().decode("utf-8")
                            if not line:
                                break
                            if line.startswith(": keepalive"):
                                keepalive_seen = True
                            if line.startswith("data: "):
                                payload = json.loads(line[len("data: ") :])
                                if payload["counts"]["working"] == 2:
                                    events.append(payload)
                                    break
                        self.assertEqual(len(events), 2)
                        self.assertEqual(events[1]["counts"]["waiting"], 0)
                        self.assertEqual(events[1]["counts"]["working"], 2)
                        _ = keepalive_seen
                    finally:
                        sse_conn.close()
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=2.0)


class ServeCLITests(unittest.TestCase):
    def test_render_html_escapes_session_and_builds_url(self) -> None:
        doc = render_cockpit_html('demo"</script><script>', token_in_url="tok123")
        self.assertIn("demo&quot;&lt;/script&gt;&lt;script&gt;", doc)
        self.assertNotIn("</script><script>", doc)
        self.assertIn("\\u003c/script\\u003e\\u003cscript\\u003e", doc)
        self.assertEqual(
            build_cockpit_url("0.0.0.0", 8765, "tok+1"),
            "http://127.0.0.1:8765/?token=tok%2B1",
        )
        self.assertEqual(
            build_cockpit_url("100.64.0.1", 9000, None),
            "http://100.64.0.1:9000/",
        )

    def test_rebalance_session_delegates_to_cmd_balance(self) -> None:
        from panemog.web_cockpit import rebalance_session

        def _fake_balance(ns: argparse.Namespace) -> int:
            print(f"Balanced {ns.session} -> 2 + 2")
            return 0

        with mock.patch("panemog.cli._cmd_balance", side_effect=_fake_balance) as m_bal:
            ok, msg = rebalance_session("demo", {})
        self.assertTrue(ok)
        self.assertEqual(msg, "Balanced demo -> 2 + 2")
        m_bal.assert_called_once()

    def test_cmd_serve_dry_run_tailscale_and_no_auth(self) -> None:
        parser = configure_serve_parser(argparse.ArgumentParser(prog="mog serve"))

        # Tailscale detected.
        args_ts = parser.parse_args(
            ["--tailscale", "--port", "8888", "--token", "fixedtok", "-s", "work", "--dry-run"]
        )
        out = io.StringIO()
        with (
            mock.patch("panemog.web_cockpit.detect_tailscale_ip", return_value="100.77.88.99"),
            redirect_stdout(out),
        ):
            rc = cmd_serve(args_ts)
        self.assertEqual(rc, 0)
        summary = json.loads(out.getvalue())
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["host"], "100.77.88.99")
        self.assertEqual(summary["port"], 8888)
        self.assertEqual(summary["session"], "work")
        self.assertTrue(summary["auth"])
        self.assertEqual(summary["url"], "http://100.77.88.99:8888/?token=fixedtok")

        # Tailscale missing -> fallback to 127.0.0.1 + no-auth.
        args_fallback = parser.parse_args(["--tailscale", "--no-auth", "--dry-run"])
        out2 = io.StringIO()
        err2 = io.StringIO()
        with (
            mock.patch("panemog.web_cockpit.detect_tailscale_ip", return_value=None),
            redirect_stdout(out2),
            redirect_stderr(err2),
        ):
            rc2 = cmd_serve(args_fallback)
        self.assertEqual(rc2, 0)
        summary2 = json.loads(out2.getvalue())
        self.assertEqual(summary2["host"], "127.0.0.1")
        self.assertFalse(summary2["auth"])
        self.assertEqual(summary2["url"], "http://127.0.0.1:8765/")
        self.assertIn("falling back to 127.0.0.1", err2.getvalue())

    def test_cmd_serve_invalid_flags_and_keyboard_interrupt_shutdown(self) -> None:
        parser = configure_serve_parser(argparse.ArgumentParser(prog="mog serve"))
        bad_port = parser.parse_args(["--port", "70000", "--dry-run"])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(cmd_serve(bad_port), 2)

        bad_interval = parser.parse_args(["--interval", "0", "--dry-run"])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(cmd_serve(bad_interval), 2)

        args_run = parser.parse_args(["--port", "0", "--token", "clitok", "-s", "demo"])
        out = io.StringIO()
        with (
            mock.patch(
                "panemog.web_cockpit.CockpitServer.serve_forever",
                side_effect=KeyboardInterrupt,
            ),
            redirect_stdout(out),
        ):
            rc = cmd_serve(args_run)
        self.assertEqual(rc, 0)
        self.assertIn("?token=clitok", out.getvalue())


if __name__ == "__main__":
    unittest.main()
