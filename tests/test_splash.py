import io
import os
import re
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mogmux.cli import main
from mogmux.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from mogmux.splash import (
    PONYSAY_MESSAGE,
    PONYSAY_REPO_URL,
    check_ponysay_rust,
    play_splash,
    should_play_splash,
    splash_seen_path,
)


class SplashTests(unittest.TestCase):
    def test_default_config_and_toml_include_splash_keys(self) -> None:
        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        self.assertEqual(parsed["grid"]["splash"], "new_session")
        self.assertEqual(parsed["grid"]["splash_duration"], 1.6)
        self.assertEqual(DEFAULT_CONFIG["grid"]["splash"], "new_session")
        self.assertEqual(DEFAULT_CONFIG["grid"]["splash_duration"], 1.6)

    def test_should_play_splash_modes_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"MOGMUX_STATE_DIR": tmp, "MOGMUX_NO_SPLASH": ""},
                clear=False,
            ):
                cfg = load_config(Path(tmp) / "missing.toml")
                self.assertTrue(should_play_splash(cfg, is_new_session=True, is_tty=True))
                self.assertFalse(should_play_splash(cfg, is_new_session=False, is_tty=True))
                self.assertFalse(
                    should_play_splash(cfg, is_new_session=True, no_splash=True, is_tty=True)
                )
                self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=False))

                with mock.patch.dict(os.environ, {"MOGMUX_NO_SPLASH": "1"}, clear=False):
                    self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=True))

                for off_val in ("off", False, "none"):
                    cfg["grid"]["splash"] = off_val
                    self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=True))

                cfg["grid"]["splash"] = "always"
                self.assertTrue(should_play_splash(cfg, is_new_session=False, is_tty=True))

                cfg["grid"]["splash"] = "first_run"
                self.assertTrue(should_play_splash(cfg, is_new_session=False, is_tty=True))
                splash_seen_path().write_text("1\n", encoding="utf-8")
                self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=True))

    def test_check_ponysay_rust_enforces_fork_with_zero_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "ponysay-rust"
            fake_bin.write_text("#!/bin/sh\necho 'ponysay-rust 4.1.0 (Rust)'\n", encoding="utf-8")
            fake_bin.chmod(0o755)

            with (
                mock.patch("mogmux.splash.shutil.which", side_effect=lambda n: str(fake_bin) if n == "ponysay-rust" else None),
                mock.patch(
                    "mogmux.splash.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stdout="ponysay-rust 4.1.0 (Rust)\n", stderr=""),
                ),
            ):
                bin_path, ver = check_ponysay_rust()
                self.assertEqual(bin_path, str(fake_bin))
                self.assertEqual(ver, "ponysay-rust 4.1.0 (Rust)")

            # Missing binary raises RuntimeError mentioning Josh's fork
            with (
                mock.patch("mogmux.splash.shutil.which", return_value=None),
                mock.patch("mogmux.splash.Path.is_file", return_value=False),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    check_ponysay_rust()
                self.assertIn("jcpsimmons/ponysay-rust", str(ctx.exception))
                self.assertIn("no fallback", str(ctx.exception).lower())

            # Non-fork legacy python ponysay is rejected (no fallback)
            legacy_bin = Path(tmp) / "ponysay"
            legacy_bin.write_text("#!/bin/sh\necho 'ponysay 3.0.3'\n", encoding="utf-8")
            legacy_bin.chmod(0o755)
            with (
                mock.patch("mogmux.splash.shutil.which", side_effect=lambda n: str(legacy_bin) if n == "ponysay" else None),
                mock.patch("mogmux.splash.Path.home", return_value=Path(tmp)),
                mock.patch(
                    "mogmux.splash.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stdout="ponysay 3.0.3\n", stderr=""),
                ),
            ):
                with self.assertRaises(RuntimeError) as ctx_legacy:
                    check_ponysay_rust()
                self.assertIn("jcpsimmons/ponysay-rust", str(ctx_legacy.exception))
                self.assertIn("non-fork", str(ctx_legacy.exception).lower())
                self.assertTrue(PONYSAY_REPO_URL.endswith("jcpsimmons/ponysay-rust"))

    def test_ponysay_splash_static_animated_early_key_and_no_fallback_error(self) -> None:
        fake_pony_color = (
            "\x1b[0m ________________________________ \x1b[0m\n"
            "\x1b[0m< welcome to mogmux. i love you. >\x1b[0m\n"
            "\x1b[0m -------------------------------- \x1b[0m        \n"
            "  \x1b[38;5;97m▄▄██▄▄\x1b[0m   \n"
        )
        fake_pony_plain = (
            " ________________________________ \n"
            "< welcome to mogmux. i love you. >\n"
            " -------------------------------- \n"
            "  ▄▄██▄▄   \n"
        )

        # Static --no-color passes --no-color to ponysay-rust
        with (
            mock.patch(
                "mogmux.splash.check_ponysay_rust",
                return_value=("/usr/local/bin/ponysay-rust", "ponysay-rust 4.1.0 (Rust)"),
            ),
            mock.patch(
                "mogmux.splash.subprocess.run",
                return_value=SimpleNamespace(returncode=0, stdout=fake_pony_plain, stderr=""),
            ) as mock_run,
        ):
            out = io.StringIO()
            ok = play_splash(
                {"grid": {"splash": "always"}},
                static=True,
                use_color=False,
                stream=out,
                size=(80, 24),
            )
            self.assertTrue(ok)
            self.assertEqual(
                mock_run.call_args.args[0],
                ["/usr/local/bin/ponysay-rust", "--no-color", "--", PONYSAY_MESSAGE],
            )
            rendered = out.getvalue()
            self.assertIn(PONYSAY_MESSAGE, rendered)
            self.assertNotIn("\x1b[", rendered)

        # Animated color splash with early keypress + first_run sentinel
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False),
                mock.patch(
                    "mogmux.splash.check_ponysay_rust",
                    return_value=("/usr/local/bin/ponysay-rust", "ponysay-rust 4.1.0 (Rust)"),
                ),
                mock.patch(
                    "mogmux.splash.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stdout=fake_pony_color, stderr=""),
                ) as mock_run_c,
            ):
                cfg = load_config(Path(tmp) / "missing.toml")
                cfg["grid"]["splash"] = "first_run"
                # Full animated run reveals full pony + speech message
                out_full = io.StringIO()
                ok_full = play_splash(
                    cfg,
                    duration=0.25,
                    use_color=True,
                    sleep_fn=lambda _s: None,
                    key_ready_fn=lambda: False,
                    stream=out_full,
                    size=(80, 24),
                )
                self.assertTrue(ok_full)
                self.assertEqual(
                    mock_run_c.call_args.args[0],
                    ["/usr/local/bin/ponysay-rust", "--", PONYSAY_MESSAGE],
                )
                full_txt = out_full.getvalue()
                self.assertIn("\x1b[?1049h", full_txt)
                self.assertIn("\x1b[?1049l", full_txt)
                self.assertIn("\x1b[?25h", full_txt)
                self.assertIn(PONYSAY_MESSAGE, re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", full_txt))
                self.assertTrue(splash_seen_path().exists())

                # Early keypress exits animation loop early
                out_anim = io.StringIO()
                sleeps: list[float] = []
                checks = iter([False, False, True])
                ok_anim = play_splash(
                    cfg,
                    duration=1.0,
                    use_color=True,
                    sleep_fn=sleeps.append,
                    key_ready_fn=lambda: next(checks, True),
                    stream=out_anim,
                    size=(80, 24),
                )
                self.assertTrue(ok_anim)
                self.assertEqual(len(sleeps), 2)

        # Missing ponysay-rust raises RuntimeError instead of falling back
        with mock.patch("mogmux.splash.check_ponysay_rust", side_effect=RuntimeError("ponysay-rust required")):
            with self.assertRaises(RuntimeError):
                play_splash({"grid": {"splash": "always"}}, static=True, use_color=False, stream=io.StringIO())

    def test_cli_splash_static_missing_error_and_launch_integration(self) -> None:
        fake_pony_plain = (
            " ________________________________ \n"
            "< welcome to mogmux. i love you. >\n"
            " -------------------------------- \n"
            "  ▄▄██▄▄   \n"
        )
        buf = io.StringIO()
        with (
            mock.patch("shutil.get_terminal_size", return_value=SimpleNamespace(columns=110, lines=26)),
            mock.patch(
                "mogmux.splash.check_ponysay_rust",
                return_value=("/usr/local/bin/ponysay-rust", "ponysay-rust 4.1.0 (Rust)"),
            ),
            mock.patch(
                "mogmux.splash.subprocess.run",
                return_value=SimpleNamespace(returncode=0, stdout=fake_pony_plain, stderr=""),
            ),
            redirect_stdout(buf),
        ):
            rc = main(["splash", "--static", "--no-color", "--config", "/nonexistent.toml"])
        self.assertEqual(rc, 0)
        self.assertIn(PONYSAY_MESSAGE, buf.getvalue())
        self.assertNotIn("\x1b[", buf.getvalue())

        # Missing ponysay-rust returns non-zero exit code with clear message
        err_buf = io.StringIO()
        with (
            mock.patch("mogmux.splash.check_ponysay_rust", side_effect=RuntimeError("ponysay-rust missing")),
            redirect_stderr(err_buf),
        ):
            rc_err = main(["splash", "--static", "--no-color", "--config", "/nonexistent.toml"])
        self.assertEqual(rc_err, 1)
        self.assertIn("ponysay-rust missing", err_buf.getvalue())

        # _cmd_launch: new session triggers splash unless --no-splash is set; reattach skips.
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False),
                mock.patch("mogmux.cli.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                mock.patch("mogmux.cli.list_sessions", return_value=[]),
                mock.patch("mogmux.cli.should_play_splash", return_value=True) as mock_should,
                mock.patch("mogmux.cli.play_splash") as mock_play,
                mock.patch("mogmux.cli.ensure_mouse_daemon"),
                mock.patch("os.execvp"),
            ):
                main(["--config", "/nonexistent.toml"])
                mock_should.assert_called_once()
                self.assertTrue(mock_should.call_args.kwargs["is_new_session"])
                self.assertFalse(mock_should.call_args.kwargs["no_splash"])
                mock_play.assert_called_once()

            with (
                mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False),
                mock.patch("mogmux.cli.check_zellij", return_value=("/usr/bin/zellij", "0.45.1")),
                mock.patch("mogmux.cli.list_sessions", return_value=[("mogmux", False)]),
                mock.patch("mogmux.cli.should_play_splash", return_value=False) as mock_should_re,
                mock.patch("mogmux.cli.play_splash") as mock_play_re,
                mock.patch("mogmux.cli.ensure_mouse_daemon"),
                mock.patch("os.execvp"),
            ):
                main(["--no-splash", "--config", "/nonexistent.toml"])
                self.assertFalse(mock_should_re.call_args.kwargs["is_new_session"])
                self.assertTrue(mock_should_re.call_args.kwargs["no_splash"])
                mock_play_re.assert_not_called()


if __name__ == "__main__":
    unittest.main()
