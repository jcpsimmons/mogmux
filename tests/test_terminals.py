"""Unit tests for panemog.terminals."""

from __future__ import annotations

import argparse
import base64
import importlib.resources
import io
import json
import os
import re
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.mouse_clear import WEZTERM_BLOCK_START
from panemog.terminals import (
    GHOSTTY_BLOCK_END,
    GHOSTTY_BLOCK_START,
    KITTY_BLOCK_END,
    KITTY_BLOCK_START,
    _atomic_write,
    _upsert_managed_block,
    cmd_setup_terminal,
    detect_terminal,
    encode_kitty_image,
    render_ghostty_block,
    render_kitty_block,
    setup_ghostty,
    setup_kitty,
    setup_terminal,
)

_KITTY_APC_RE = re.compile(r"\x1b_G([^;]*);([^\x1b]*)\x1b\\")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="mog setup-terminal")
    parser.add_argument(
        "--terminal",
        default="auto",
        choices=["auto", "wezterm", "ghostty", "kitty", "iterm2"],
    )
    parser.add_argument("--config")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


class DetectTerminalTests(unittest.TestCase):
    def test_detects_all_supported_terminals_and_protocols(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            with mock.patch("panemog.terminals.Path.home", return_value=fake_home):
                cases = [
                    (
                        {"GHOSTTY_RESOURCES_DIR": "/Applications/Ghostty.app/Contents/Resources"},
                        "darwin",
                        "ghostty",
                        "kitty",
                        True,
                        False,
                        False,
                        str(fake_home / ".config" / "ghostty" / "config"),
                    ),
                    (
                        {"TERM_PROGRAM": "Ghostty"},
                        "linux",
                        "ghostty",
                        "kitty",
                        True,
                        False,
                        False,
                        str(fake_home / ".config" / "ghostty" / "config"),
                    ),
                    (
                        {"KITTY_WINDOW_ID": "1"},
                        "darwin",
                        "kitty",
                        "kitty",
                        True,
                        False,
                        False,
                        str(fake_home / ".config" / "kitty" / "kitty.conf"),
                    ),
                    (
                        {"TERM": "xterm-kitty"},
                        "linux",
                        "kitty",
                        "kitty",
                        True,
                        False,
                        False,
                        str(fake_home / ".config" / "kitty" / "kitty.conf"),
                    ),
                    (
                        {"TERM_PROGRAM": "kitty"},
                        "darwin",
                        "kitty",
                        "kitty",
                        True,
                        False,
                        False,
                        str(fake_home / ".config" / "kitty" / "kitty.conf"),
                    ),
                    (
                        {"WEZTERM_EXECUTABLE": "/Applications/WezTerm.app/Contents/MacOS/wezterm"},
                        "darwin",
                        "wezterm",
                        "osc1337",
                        False,
                        True,
                        True,
                        str(fake_home / ".wezterm.lua"),
                    ),
                    (
                        {"WEZTERM_PANE": "0"},
                        "linux",
                        "wezterm",
                        "osc1337",
                        False,
                        True,
                        False,
                        str(fake_home / ".wezterm.lua"),
                    ),
                    (
                        {"TERM_PROGRAM": "WezTerm"},
                        "darwin",
                        "wezterm",
                        "osc1337",
                        False,
                        True,
                        True,
                        str(fake_home / ".wezterm.lua"),
                    ),
                    (
                        {"ITERM_SESSION_ID": "w0t0p0:123"},
                        "darwin",
                        "iterm2",
                        "osc1337",
                        False,
                        True,
                        False,
                        None,
                    ),
                    (
                        {"TERM_PROGRAM": "iTerm.app"},
                        "darwin",
                        "iterm2",
                        "osc1337",
                        False,
                        True,
                        False,
                        None,
                    ),
                    (
                        {"TERM_PROGRAM": "Apple_Terminal"},
                        "darwin",
                        "apple_terminal",
                        "halfblock",
                        False,
                        False,
                        False,
                        None,
                    ),
                    (
                        {},
                        "darwin",
                        "unknown",
                        "halfblock",
                        False,
                        False,
                        False,
                        None,
                    ),
                ]
                for (
                    env,
                    plat,
                    expected_term,
                    expected_proto,
                    expected_kitty,
                    expected_osc,
                    expected_mouse,
                    expected_cfg,
                ) in cases:
                    info = detect_terminal(env, platform=plat)
                    self.assertEqual(info["terminal"], expected_term, msg=f"env={env}")
                    self.assertEqual(info["image_protocol"], expected_proto, msg=f"env={env}")
                    self.assertEqual(info["supports_kitty_graphics"], expected_kitty)
                    self.assertEqual(info["supports_osc1337"], expected_osc)
                    self.assertEqual(info["mouse_daemon_supported"], expected_mouse)
                    self.assertEqual(info["default_config_path"], expected_cfg)
                    self.assertFalse(info["inside_zellij"])
                    self.assertFalse(info["inside_ssh"])

    def test_zellij_and_ssh_fallback_to_halfblock_and_ignore_empty_vars(self) -> None:
        zellij_ghostty = detect_terminal(
            {"GHOSTTY_RESOURCES_DIR": "/res", "ZELLIJ": "0"},
            platform="darwin",
        )
        self.assertEqual(zellij_ghostty["terminal"], "ghostty")
        self.assertTrue(zellij_ghostty["inside_zellij"])
        self.assertFalse(zellij_ghostty["inside_ssh"])
        self.assertTrue(zellij_ghostty["supports_kitty_graphics"])
        self.assertEqual(zellij_ghostty["image_protocol"], "halfblock")

        zellij_name = detect_terminal(
            {"TERM_PROGRAM": "WezTerm", "ZELLIJ_SESSION_NAME": "panemog"},
            platform="darwin",
        )
        self.assertTrue(zellij_name["inside_zellij"])
        self.assertEqual(zellij_name["image_protocol"], "halfblock")
        self.assertTrue(zellij_name["supports_osc1337"])

        for ssh_key in ("SSH_CLIENT", "SSH_TTY", "SSH_CONNECTION"):
            ssh_kitty = detect_terminal(
                {"TERM": "xterm-kitty", ssh_key: "1"},
                platform="linux",
            )
            self.assertTrue(ssh_kitty["inside_ssh"])
            self.assertEqual(ssh_kitty["image_protocol"], "halfblock")
            self.assertTrue(ssh_kitty["supports_kitty_graphics"])

        empty_vals = detect_terminal(
            {
                "GHOSTTY_RESOURCES_DIR": "",
                "KITTY_WINDOW_ID": "   ",
                "WEZTERM_PANE": "",
                "ITERM_SESSION_ID": "",
                "ZELLIJ": "",
                "SSH_TTY": "",
            },
            platform="darwin",
        )
        self.assertEqual(empty_vals["terminal"], "unknown")
        self.assertFalse(empty_vals["inside_zellij"])
        self.assertFalse(empty_vals["inside_ssh"])

    def test_uses_os_environ_when_env_is_none(self) -> None:
        with mock.patch.dict(os.environ, {"TERM_PROGRAM": "ghostty"}, clear=True):
            info = detect_terminal(platform="darwin")
            self.assertEqual(info["terminal"], "ghostty")
            self.assertEqual(info["image_protocol"], "kitty")


class EncodeKittyImageTests(unittest.TestCase):
    def test_empty_bytes_returns_empty_string(self) -> None:
        self.assertEqual(encode_kitty_image(b""), "")

    def test_single_chunk_and_exact_4096_boundary(self) -> None:
        small = b"\x89PNG\r\n\x1a\nsmall-payload"
        seq = encode_kitty_image(small, cols=40, rows=21, image_id=7, quiet=1)
        matches = _KITTY_APC_RE.findall(seq)
        self.assertEqual(len(matches), 1)
        header, payload = matches[0]
        self.assertEqual(header, "a=T,f=100,t=d,q=1,i=7,c=40,r=21,m=0")
        self.assertEqual(base64.b64decode(payload), small)

        # 3072 raw bytes == exactly 4096 base64 chars -> single chunk m=0.
        exact_3072 = b"A" * 3072
        seq_3072 = encode_kitty_image(exact_3072)
        m_3072 = _KITTY_APC_RE.findall(seq_3072)
        self.assertEqual(len(m_3072), 1)
        self.assertEqual(m_3072[0][0], "a=T,f=100,t=d,q=2,i=1,m=0")
        self.assertEqual(len(m_3072[0][1]), 4096)
        self.assertEqual(base64.b64decode(m_3072[0][1]), exact_3072)

    def test_multichunk_streaming_and_packaged_gigachad_png(self) -> None:
        # 3073 bytes -> 4100 base64 chars -> 2 chunks (m=1, then m=0).
        two_chunk_bytes = os.urandom(3073)
        seq_two = encode_kitty_image(two_chunk_bytes, cols=20)
        m_two = _KITTY_APC_RE.findall(seq_two)
        self.assertEqual(len(m_two), 2)
        self.assertEqual(m_two[0][0], "a=T,f=100,t=d,q=2,i=1,c=20,m=1")
        self.assertEqual(len(m_two[0][1]), 4096)
        self.assertEqual(m_two[1][0], "m=0")
        self.assertEqual(len(m_two[1][1]), 4)
        self.assertEqual(base64.b64decode(m_two[0][1] + m_two[1][1]), two_chunk_bytes)

        # 9000 bytes -> 3 chunks (m=1, middle m=1, final m=0).
        three_chunk_bytes = bytes(range(256)) * 36  # 9216 bytes -> 12288 b64 chars
        seq_three = encode_kitty_image(three_chunk_bytes, rows=24)
        m_three = _KITTY_APC_RE.findall(seq_three)
        self.assertEqual(len(m_three), 3)
        self.assertEqual(m_three[0][0], "a=T,f=100,t=d,q=2,i=1,r=24,m=1")
        self.assertEqual(m_three[1][0], "m=1")
        self.assertEqual(m_three[2][0], "m=0")
        self.assertTrue(all(len(p) <= 4096 for _, p in m_three))
        self.assertEqual(base64.b64decode("".join(p for _, p in m_three)), three_chunk_bytes)

        # Real packaged gigachad.png asset round-trips cleanly.
        png_data = (
            importlib.resources.files("panemog")
            .joinpath("assets/gigachad.png")
            .read_bytes()
        )
        encoded_png = encode_kitty_image(png_data, cols=44, rows=22)
        m_png = _KITTY_APC_RE.findall(encoded_png)
        self.assertGreater(len(m_png), 2)
        self.assertEqual(m_png[0][0], "a=T,f=100,t=d,q=2,i=1,c=44,r=22,m=1")
        self.assertTrue(all(h == "m=1" for h, _ in m_png[1:-1]))
        self.assertEqual(m_png[-1][0], "m=0")
        self.assertTrue(all(len(p) <= 4096 for _, p in m_png))
        self.assertEqual(base64.b64decode("".join(p for _, p in m_png)), png_data)

    def test_invalid_parameters_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            encode_kitty_image(b"png", cols=0)
        with self.assertRaises(ValueError):
            encode_kitty_image(b"png", rows=-2)
        with self.assertRaises(ValueError):
            encode_kitty_image(b"png", image_id=-1)


class ManagedBlockAndAtomicWriteTests(unittest.TestCase):
    def test_rendered_blocks_have_expected_markers_and_settings(self) -> None:
        ghostty = render_ghostty_block()
        self.assertTrue(ghostty.startswith(GHOSTTY_BLOCK_START + "\n"))
        self.assertTrue(ghostty.endswith(GHOSTTY_BLOCK_END + "\n"))
        self.assertIn("macos-option-as-alt = true", ghostty)
        self.assertIn("mouse-hide-while-typing = false", ghostty)
        self.assertIn("copy-on-select = clipboard", ghostty)

        kitty = render_kitty_block()
        self.assertTrue(kitty.startswith(KITTY_BLOCK_START + "\n"))
        self.assertTrue(kitty.endswith(KITTY_BLOCK_END + "\n"))
        self.assertIn("macos_option_as_alt yes", kitty)
        self.assertIn("allow_remote_control yes", kitty)
        self.assertIn("mouse_hide_wait 0", kitty)

    def test_upsert_managed_block_append_replace_middle_and_idempotency(self) -> None:
        block = render_ghostty_block()
        self.assertEqual(
            _upsert_managed_block("", GHOSTTY_BLOCK_START, GHOSTTY_BLOCK_END, block),
            block,
        )

        # Append to existing file without trailing newline.
        appended = _upsert_managed_block(
            "font-size = 15",
            GHOSTTY_BLOCK_START,
            GHOSTTY_BLOCK_END,
            block,
        )
        self.assertTrue(appended.startswith("font-size = 15\n\n"))
        self.assertEqual(appended.count(GHOSTTY_BLOCK_START), 1)
        self.assertEqual(
            _upsert_managed_block(appended, GHOSTTY_BLOCK_START, GHOSTTY_BLOCK_END, block),
            appended,
        )

        # Replace existing block in middle while preserving surrounding config.
        middle_existing = (
            "font-size = 14\n\n"
            f"{GHOSTTY_BLOCK_START}\n"
            "macos-option-as-alt = false\n"
            f"{GHOSTTY_BLOCK_END}\n\n"
            "theme = Dracula\n"
        )
        replaced = _upsert_managed_block(
            middle_existing,
            GHOSTTY_BLOCK_START,
            GHOSTTY_BLOCK_END,
            block,
        )
        self.assertIn("font-size = 14\n\n", replaced)
        self.assertIn("\n\ntheme = Dracula\n", replaced)
        self.assertNotIn("macos-option-as-alt = false", replaced)
        self.assertIn("macos-option-as-alt = true", replaced)
        self.assertLess(replaced.index("font-size = 14"), replaced.index(GHOSTTY_BLOCK_START))
        self.assertLess(replaced.index(GHOSTTY_BLOCK_END), replaced.index("theme = Dracula"))

        # Works cleanly when caller passes raw body without markers.
        raw_body_res = _upsert_managed_block(
            "alpha = 1\n",
            "# BEGIN TEST",
            "# END TEST",
            "beta = 2\n",
        )
        self.assertEqual(
            raw_body_res,
            "alpha = 1\n\n# BEGIN TEST\nbeta = 2\n# END TEST\n",
        )

        # Deduplicates accidental repeated blocks.
        dup_existing = (
            "top = 1\n"
            f"{GHOSTTY_BLOCK_START}\nold1 = 1\n{GHOSTTY_BLOCK_END}\n\n"
            f"{GHOSTTY_BLOCK_START}\nold2 = 2\n{GHOSTTY_BLOCK_END}\n"
            "bottom = 2\n"
        )
        deduped = _upsert_managed_block(
            dup_existing,
            GHOSTTY_BLOCK_START,
            GHOSTTY_BLOCK_END,
            block,
        )
        self.assertEqual(deduped.count(GHOSTTY_BLOCK_START), 1)
        self.assertEqual(deduped.count(GHOSTTY_BLOCK_END), 1)
        self.assertIn("top = 1\n", deduped)
        self.assertIn("bottom = 2\n", deduped)

    def test_atomic_write_creates_target_and_cleans_up_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "conf"
            _atomic_write(target, "hello = world\n", mode=0o600)
            self.assertEqual(target.read_text(encoding="utf-8"), "hello = world\n")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual([p.name for p in target.parent.iterdir()], ["conf"])

            with mock.patch("panemog.terminals.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    _atomic_write(target, "new\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "hello = world\n")
            self.assertEqual([p.name for p in target.parent.iterdir()], ["conf"])


class SetupGhosttyAndKittyTests(unittest.TestCase):
    def test_setup_ghostty_lifecycle_dry_run_check_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "ghostty" / "config"

            # Check missing file returns ok=False without creating anything.
            chk_missing = setup_ghostty(cfg, check=True)
            self.assertFalse(chk_missing["ok"])
            self.assertFalse(chk_missing["configured"])
            self.assertTrue(chk_missing["would_change"])
            self.assertFalse(cfg.exists())
            self.assertFalse(cfg.parent.exists())

            # Dry-run does not create anything.
            dry = setup_ghostty(cfg, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertFalse(dry["changed"])
            self.assertTrue(dry["would_change"])
            self.assertIn("macos-option-as-alt = true", dry["preview"])
            self.assertFalse(cfg.exists())

            # Install creates config.
            created = setup_ghostty(cfg)
            self.assertTrue(created["ok"])
            self.assertTrue(created["changed"])
            self.assertTrue(created["configured"])
            self.assertFalse(cfg.with_name("config.bak-panemog").exists())
            content = cfg.read_text(encoding="utf-8")
            self.assertIn("macos-option-as-alt = true", content)
            self.assertIn("mouse-hide-while-typing = false", content)
            self.assertIn("copy-on-select = clipboard", content)

            # Second run is idempotent; check passes.
            again = setup_ghostty(cfg)
            self.assertTrue(again["ok"])
            self.assertFalse(again["changed"])
            chk_ok = setup_ghostty(cfg, check=True)
            self.assertTrue(chk_ok["ok"])
            self.assertTrue(chk_ok["configured"])
            self.assertFalse(chk_ok["would_change"])

            # Existing config preserves user lines, file mode, and creates one backup.
            user_cfg = Path(tmp) / "user_ghostty"
            original = "font-family = JetBrains Mono\n\ntheme = Nord\n"
            user_cfg.write_text(original, encoding="utf-8")
            os.chmod(user_cfg, 0o600)

            updated_res = setup_ghostty(user_cfg)
            self.assertTrue(updated_res["ok"])
            self.assertTrue(updated_res["changed"])
            bak = user_cfg.with_name("user_ghostty.bak-panemog")
            self.assertTrue(bak.is_file())
            self.assertEqual(bak.read_text(encoding="utf-8"), original)
            self.assertEqual(stat.S_IMODE(user_cfg.stat().st_mode), 0o600)
            installed = user_cfg.read_text(encoding="utf-8")
            self.assertIn("font-family = JetBrains Mono", installed)
            self.assertIn("theme = Nord", installed)
            self.assertIn(GHOSTTY_BLOCK_START, installed)

    def test_setup_kitty_lifecycle_and_directory_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "kitty" / "kitty.conf"
            cfg.parent.mkdir(parents=True)
            cfg.write_text("font_size 13.0\n", encoding="utf-8")

            chk_before = setup_kitty(cfg, check=True)
            self.assertFalse(chk_before["ok"])
            self.assertFalse(chk_before["configured"])

            res = setup_kitty(cfg)
            self.assertTrue(res["ok"])
            self.assertTrue(res["changed"])
            text = cfg.read_text(encoding="utf-8")
            self.assertIn("font_size 13.0", text)
            self.assertIn("macos_option_as_alt yes", text)
            self.assertIn("allow_remote_control yes", text)
            self.assertIn("mouse_hide_wait 0", text)
            self.assertTrue(cfg.with_name("kitty.conf.bak-panemog").is_file())

            chk_after = setup_kitty(cfg, check=True)
            self.assertTrue(chk_after["ok"])
            self.assertTrue(chk_after["configured"])

            # Directory target fails cleanly.
            dir_target = Path(tmp) / "a_dir"
            dir_target.mkdir()
            err_res = setup_kitty(dir_target)
            self.assertFalse(err_res["ok"])
            self.assertIn("not a file", err_res["error"])


class SetupTerminalAndCliTests(unittest.TestCase):
    def test_setup_terminal_auto_and_explicit_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            with mock.patch("panemog.terminals.Path.home", return_value=fake_home):
                with mock.patch.dict(os.environ, {"TERM_PROGRAM": "ghostty"}, clear=True):
                    auto_ghostty = setup_terminal("auto")
                    self.assertTrue(auto_ghostty["ok"])
                    self.assertEqual(auto_ghostty["terminal"], "ghostty")
                    self.assertTrue(auto_ghostty["changed"])
                    self.assertTrue((fake_home / ".config" / "ghostty" / "config").is_file())
                    self.assertEqual(auto_ghostty["detected"]["terminal"], "ghostty")

                with mock.patch.dict(os.environ, {"KITTY_WINDOW_ID": "3"}, clear=True):
                    auto_kitty = setup_terminal("auto")
                    self.assertTrue(auto_kitty["ok"])
                    self.assertEqual(auto_kitty["terminal"], "kitty")
                    self.assertTrue((fake_home / ".config" / "kitty" / "kitty.conf").is_file())

            # Real WezTerm delegation via setup_wezterm_config.
            wez_cfg = Path(tmp) / ".wezterm.lua"
            chk_wez_missing = setup_terminal("wezterm", mog_bin="/opt/mog", config_path=wez_cfg, check=True)
            self.assertFalse(chk_wez_missing["ok"])
            self.assertFalse(wez_cfg.exists())

            res_wez = setup_terminal("wezterm", mog_bin="/opt/mog", config_path=wez_cfg)
            self.assertTrue(res_wez["ok"])
            self.assertEqual(res_wez["terminal"], "wezterm")
            self.assertTrue(res_wez["changed"])
            wez_text = wez_cfg.read_text(encoding="utf-8")
            self.assertIn(WEZTERM_BLOCK_START, wez_text)
            self.assertIn('"/opt/mog"', wez_text)

            chk_wez_ok = setup_terminal("wezterm", mog_bin="/opt/mog", config_path=wez_cfg, check=True)
            self.assertTrue(chk_wez_ok["ok"])
            self.assertFalse(chk_wez_ok["changed"])

            # Verify mock delegation signature matches mouse_clear.setup_wezterm_config.
            with mock.patch(
                "panemog.mouse_clear.setup_wezterm_config",
                return_value=(True, "[dry-run] Would update"),
            ) as mock_wez:
                delegated = setup_terminal(
                    "wezterm",
                    mog_bin="/custom/mog",
                    config_path=wez_cfg,
                    dry_run=True,
                )
            mock_wez.assert_called_once_with(
                wez_cfg,
                mog_bin="/custom/mog",
                dry_run=True,
            )
            self.assertTrue(delegated["ok"])
            self.assertFalse(delegated["changed"])
            self.assertTrue(delegated["would_change"])

            # iTerm2 and unknown/other return structured ok=True with instructions.
            iterm_res = setup_terminal("iterm2")
            self.assertTrue(iterm_res["ok"])
            self.assertEqual(iterm_res["terminal"], "iterm2")
            self.assertIn("OSC 1337", iterm_res["notes"])
            self.assertIn("Esc+", iterm_res["notes"])

            other_res = setup_terminal("apple_terminal")
            self.assertTrue(other_res["ok"])
            self.assertEqual(other_res["terminal"], "apple_terminal")
            self.assertIn("OSC 1337", other_res["notes"])
            self.assertIn("Esc+", other_res["notes"])

    def test_cmd_setup_terminal_cli_flags_json_and_check_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            kitty_cfg = Path(tmp) / "kitty.conf"

            # --check --json fails (rc=1) when missing.
            out_chk_fail = io.StringIO()
            with redirect_stdout(out_chk_fail):
                rc_fail = cmd_setup_terminal(
                    _parse_args(
                        ["--terminal", "kitty", "--config", str(kitty_cfg), "--check", "--json"]
                    )
                )
            self.assertEqual(rc_fail, 1)
            payload_fail = json.loads(out_chk_fail.getvalue())
            self.assertFalse(payload_fail["ok"])
            self.assertFalse(payload_fail["configured"])
            self.assertFalse(kitty_cfg.exists())

            # --dry-run does not create file.
            out_dry = io.StringIO()
            with redirect_stdout(out_dry):
                rc_dry = cmd_setup_terminal(
                    _parse_args(
                        ["--terminal", "kitty", "--config", str(kitty_cfg), "--dry-run"]
                    )
                )
            self.assertEqual(rc_dry, 0)
            self.assertIn("dry-run", out_dry.getvalue())
            self.assertFalse(kitty_cfg.exists())

            # Apply and verify JSON output.
            out_apply = io.StringIO()
            with redirect_stdout(out_apply):
                rc_apply = cmd_setup_terminal(
                    _parse_args(
                        ["--terminal", "kitty", "--config", str(kitty_cfg), "--json"]
                    )
                )
            self.assertEqual(rc_apply, 0)
            payload_apply = json.loads(out_apply.getvalue())
            self.assertTrue(payload_apply["ok"])
            self.assertTrue(payload_apply["changed"])

            # --check passes (rc=0) after apply.
            out_chk_ok = io.StringIO()
            with redirect_stdout(out_chk_ok):
                rc_ok = cmd_setup_terminal(
                    _parse_args(["--terminal", "kitty", "--config", str(kitty_cfg), "--check"])
                )
            self.assertEqual(rc_ok, 0)
            self.assertIn("up to date", out_chk_ok.getvalue())

            # iTerm2 human-readable output prints notes cleanly.
            out_iterm = io.StringIO()
            with redirect_stdout(out_iterm):
                rc_iterm = cmd_setup_terminal(_parse_args(["--terminal", "iterm2"]))
            self.assertEqual(rc_iterm, 0)
            self.assertIn("OSC 1337", out_iterm.getvalue())

            # Error path prints to stderr and returns 1.
            bad_dir = Path(tmp) / "dir_target"
            bad_dir.mkdir()
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_err = cmd_setup_terminal(
                    _parse_args(["--terminal", "ghostty", "--config", str(bad_dir)])
                )
            self.assertEqual(rc_err, 1)
            self.assertIn("Error:", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
