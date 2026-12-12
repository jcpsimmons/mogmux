import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from panemog.cli_parser import build_parser
from panemog.config import load_config
from panemog.pty_redact import PtyRedactor, run_pty_redacted_proxy
from panemog.redact import set_redacted
from panemog.state import save_pane_state
from panemog.zellij import apply_pane_appearance


class PtyRedactorTests(unittest.TestCase):
    def test_preserves_csi_colors_and_exact_width_for_visible_pii(self) -> None:
        r = PtyRedactor(extra_terms=["mac-studio-5"])
        sample = (
            b"\x1b[38;2;0;120;255m"
            b"jcpsimmons@gmail.com "
            b"/Users/simsies/.local/bin/agy "
            b"Hostname: mac-studio-5-local-warp-spark "
            b"https://antigravity.google.com/r/2c955926-e113-49f4-a69f-9aa68c0ddb97-v2"
            b"\x1b[0m\r\n"
        )
        out = r.feed(sample) + r.flush()
        text = out.decode("utf-8")

        self.assertIn("\x1b[38;2;0;120;255m", text)
        self.assertIn("\x1b[0m", text)
        for secret in (
            "jcpsimmons@gmail.com",
            "simsies",
            "mac-studio-5",
            "2c955926",
            "antigravity.google.com/r/",
        ):
            self.assertNotIn(secret, text)

        # Exact character count preserved between SGR open/reset.
        stripped = text.replace("\x1b[38;2;0;120;255m", "").replace("\x1b[0m", "")
        raw_stripped = (
            "jcpsimmons@gmail.com "
            "/Users/simsies/.local/bin/agy "
            "Hostname: mac-studio-5-local-warp-spark "
            "https://antigravity.google.com/r/2c955926-e113-49f4-a69f-9aa68c0ddb97-v2\r\n"
        )
        self.assertEqual(len(stripped), len(raw_stripped))

    def test_scrubs_split_chunks_and_osc_sequences(self) -> None:
        r = PtyRedactor()
        payload = (
            b"\x1b]2;/Users/simsies/github/secret-repo\x07"
            b"\x1b]8;;https://antigravity.google.com/r/abc-123\x1b\\"
            b"click\x1b]8;;\x1b\\ "
            b"mail=jcpsimmons@gmail.com ok\n"
        )
        # Feed 3 bytes at a time across escape/token/UTF-8 boundaries.
        chunks = [r.feed(payload[i : i + 3]) for i in range(0, len(payload), 3)]
        chunks.append(r.flush())
        text = b"".join(chunks).decode("utf-8")

        self.assertIn("\x1b]2;[REDACTED]\x07", text)
        self.assertIn("\x1b]8;;[REDACTED]\x1b\\click\x1b]8;;\x1b\\", text)
        self.assertNotIn("jcpsimmons@gmail.com", text)
        self.assertNotIn("simsies", text)
        self.assertNotIn("abc-123", text)

    def test_live_toggle_disables_and_reenables_scrubbing(self) -> None:
        state = {"on": True}
        r = PtyRedactor(check_enabled=lambda: state["on"])
        r._last_check = -1.0
        out1 = (r.feed(b"a@b.com ") + r.flush()).decode("utf-8")
        self.assertNotIn("a@b.com", out1)

        state["on"] = False
        r._last_check = -1.0
        out2 = (r.feed(b"a@b.com ") + r.flush()).decode("utf-8")
        self.assertIn("a@b.com", out2)


class RealPtyProxyIntegrationTests(unittest.TestCase):
    def test_run_pty_redacted_proxy_scrubs_child_output_end_to_end(self) -> None:
        child_code = (
            'import sys; '
            'sys.stdout.write("\\x1b[32mjcpsimmons@gmail.com\\x1b[0m\\n"); '
            'sys.stdout.write("/Users/simsies/.local/bin/agy\\n"); '
            'sys.stdout.write("Hostname: mac-studio-5-local-warp-spark\\n"); '
            'sys.stdout.write("https://antigravity.google.com/r/2c955926-e113-49f4-a69f-9aa68c0ddb97-v2\\n"); '
            'sys.stdout.flush()'
        )
        with tempfile.TemporaryDirectory() as tmp:
            in_r, in_w = os.pipe()
            out_r, out_w = os.pipe()
            os.close(in_w)
            try:
                with mock.patch.dict(
                    os.environ,
                    {"PANEMOG_STATE_DIR": tmp, "PANEMOG_REDACT": "1"},
                    clear=False,
                ):
                    rc = run_pty_redacted_proxy(
                        [sys.executable, "-c", child_code],
                        session="stream-test",
                        stdin_fd=in_r,
                        stdout_fd=out_w,
                    )
            finally:
                os.close(in_r)
                os.close(out_w)

            captured = b""
            while True:
                chunk = os.read(out_r, 8192)
                if not chunk:
                    break
                captured += chunk
            os.close(out_r)

        text = captured.decode("utf-8", errors="replace")
        self.assertEqual(rc, 0)
        self.assertIn("\x1b[32m", text)
        self.assertIn("REDACTED", text)
        for leak in (
            "jcpsimmons@gmail.com",
            "simsies",
            "mac-studio-5-local-warp-spark",
            "2c955926",
            "antigravity.google.com/r/",
        ):
            self.assertNotIn(leak, text)


class StreamCliAndSlotTests(unittest.TestCase):
    def test_parser_accepts_stream_and_redact_aliases(self) -> None:
        parser = build_parser()
        ns1 = parser.parse_args(["--stream", "--fresh"])
        self.assertTrue(ns1.stream)
        self.assertTrue(ns1.fresh)

        ns2 = parser.parse_args(["launch", "--redact"])
        self.assertTrue(ns2.stream)

    def test_apply_pane_appearance_uses_saved_slot_in_redact_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(Path(tmp) / "missing.toml")
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                set_redacted(True, session="panemog")
                save_pane_state(
                    "panemog",
                    "terminal_0",
                    {"pane_id": "terminal_0", "session": "panemog", "slot": 1, "agent": "agy"},
                )
                with (
                    mock.patch("panemog.zellij.rename_pane") as mock_rename,
                    mock.patch("panemog.zellij.set_pane_color"),
                ):
                    apply_pane_appearance(
                        cfg,
                        "panemog",
                        "terminal_0",
                        "agy",
                        "fresh",
                        "secret title",
                    )
                mock_rename.assert_called_once()
                self.assertIn("slot 1 · agy", mock_rename.call_args.args[2])
