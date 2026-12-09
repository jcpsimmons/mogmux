import io
import os
import re
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mogmux.cli import main
from mogmux.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from mogmux.splash import (
    GIGACHAD_ART,
    GIGACHAD_PIXELS,
    TAGLINE,
    _PIXEL_ALPHABET,
    _load_gigachad_png,
    play_splash,
    render_splash_frame,
    should_play_splash,
    splash_seen_path,
    supports_inline_image,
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
                # Default: new_session
                self.assertTrue(should_play_splash(cfg, is_new_session=True, is_tty=True))
                self.assertFalse(should_play_splash(cfg, is_new_session=False, is_tty=True))
                self.assertFalse(
                    should_play_splash(cfg, is_new_session=True, no_splash=True, is_tty=True)
                )
                self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=False))

                # Env override suppresses
                with mock.patch.dict(os.environ, {"MOGMUX_NO_SPLASH": "1"}, clear=False):
                    self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=True))

                # Off / False disables
                for off_val in ("off", False, "none"):
                    cfg["grid"]["splash"] = off_val
                    self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=True))

                # Always plays even on reattach
                cfg["grid"]["splash"] = "always"
                self.assertTrue(should_play_splash(cfg, is_new_session=False, is_tty=True))

                # first_run respects splash_seen sentinel
                cfg["grid"]["splash"] = "first_run"
                self.assertTrue(should_play_splash(cfg, is_new_session=False, is_tty=True))
                splash_seen_path().write_text("1\n", encoding="utf-8")
                self.assertFalse(should_play_splash(cfg, is_new_session=True, is_tty=True))

    def test_render_splash_frame_sizes_and_phases(self) -> None:
        # Wide layout (side-by-side Gigachad + MOGMUX)
        final_wide = render_splash_frame(23, 24, 120, 40, use_color=False)
        self.assertIn(TAGLINE, final_wide)
        self.assertIn("████", final_wide)
        self.assertNotIn("\x1b[", final_wide)

        # Mid-animation shimmer with truecolor + glint
        shimmer_wide = render_splash_frame(14, 24, 120, 40, use_color=True)
        self.assertIn("\x1b[38;2;", shimmer_wide)
        self.assertIn("✦", shimmer_wide)

        # Early scanline frame shows partial top only (no tagline yet)
        early = render_splash_frame(1, 24, 120, 40, use_color=False)
        self.assertNotIn(TAGLINE, early)

        # Medium stacked layout (80x32)
        stacked = render_splash_frame(1, 1, 80, 32, use_color=False)
        self.assertIn(TAGLINE, stacked)
        self.assertIn("███╗", stacked)

        # Tiny compact fallback (40x12) never exceeds width/rows
        compact = render_splash_frame(1, 1, 40, 12, use_color=False)
        lines = compact.splitlines()
        self.assertLessEqual(len(lines), 12)
        self.assertTrue(all(len(ln) <= 40 for ln in lines))

    def test_gigachad_pixel_and_halfblock_rendering(self) -> None:
        self.assertEqual(len(GIGACHAD_ART), 21)
        self.assertTrue(all(len(row) == 40 for row in GIGACHAD_ART))
        self.assertEqual(len(GIGACHAD_PIXELS), 42)
        self.assertTrue(all(len(row) == 40 for row in GIGACHAD_PIXELS))
        valid_chars = set(_PIXEL_ALPHABET) | {" "}
        self.assertTrue(all(set(row) <= valid_chars for row in GIGACHAD_PIXELS))

        colored = render_splash_frame(23, 24, 120, 40, use_color=True)
        self.assertIn("\x1b[38;2;", colored)
        self.assertIn(";48;2;", colored)
        self.assertIn("▀", colored)

        plain = render_splash_frame(23, 24, 120, 40, use_color=False)
        self.assertNotIn("\x1b[", plain)
        self.assertIn(GIGACHAD_ART[5].strip(), plain)

        # Large colored fallback scales beyond 40 cols dynamically
        hires = render_splash_frame(23, 24, 160, 44, use_color=True)
        portrait_rows = [ln for ln in hires.splitlines() if "▀" in ln]
        self.assertGreater(len(portrait_rows), 25)

    def test_inline_image_detection_and_wezterm_osc1337_emission(self) -> None:
        png = _load_gigachad_png()
        self.assertIsNotNone(png)
        assert png is not None
        self.assertTrue(png.startswith(b"\x89PNG"))

        self.assertTrue(supports_inline_image(use_color=True, env={"TERM_PROGRAM": "WezTerm"}))
        self.assertFalse(
            supports_inline_image(use_color=True, env={"TERM_PROGRAM": "WezTerm", "ZELLIJ": "0"})
        )
        self.assertFalse(
            supports_inline_image(use_color=True, env={"TERM_PROGRAM": "WezTerm", "TMUX": "/tmp/tmux"})
        )
        self.assertFalse(
            supports_inline_image(use_color=False, env={"TERM_PROGRAM": "WezTerm"})
        )
        self.assertFalse(
            supports_inline_image(
                use_color=True,
                env={"TERM_PROGRAM": "WezTerm", "MOGMUX_SPLASH_IMAGE": "0"},
            )
        )

        # Animated inline mode emits OSC 1337 image exactly once (zero flicker).
        clean_env = {"TERM_PROGRAM": "WezTerm"}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            out = io.StringIO()
            ok = play_splash(
                {"grid": {"splash": "always"}},
                duration=0.3,
                use_color=True,
                sleep_fn=lambda _s: None,
                stream=out,
                size=(140, 36),
            )
            self.assertTrue(ok)
            rendered = out.getvalue()
            self.assertEqual(rendered.count("\x1b]1337;File="), 1)
            plain_rendered = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
            self.assertIn(TAGLINE, plain_rendered)

            out_static = io.StringIO()
            play_splash(
                {"grid": {"splash": "always"}},
                static=True,
                use_color=True,
                stream=out_static,
                size=(140, 36),
            )
            self.assertEqual(out_static.getvalue().count("\x1b]1337;File="), 1)
            plain_static = re.sub(r"\x1b\[[0-9;]*m", "", out_static.getvalue())
            self.assertIn(TAGLINE, plain_static)

    def test_play_splash_early_keypress_and_first_run_sentinel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                cfg = load_config(Path(tmp) / "missing.toml")
                cfg["grid"]["splash"] = "first_run"

                out = io.StringIO()
                sleeps: list[float] = []
                # Exit on 3rd frame check
                checks = iter([False, False, True])
                ok = play_splash(
                    cfg,
                    duration=1.0,
                    use_color=False,
                    sleep_fn=sleeps.append,
                    key_ready_fn=lambda: next(checks, True),
                    stream=out,
                    size=(100, 28),
                )
                self.assertTrue(ok)
                self.assertEqual(len(sleeps), 2)
                rendered = out.getvalue()
                self.assertIn("\x1b[?1049h", rendered)
                self.assertIn("\x1b[?1049l", rendered)
                self.assertIn("\x1b[?25h", rendered)
                self.assertTrue(splash_seen_path().exists())

    def test_cli_splash_static_and_launch_integration(self) -> None:
        buf = io.StringIO()
        with (
            mock.patch("shutil.get_terminal_size", return_value=SimpleNamespace(columns=110, lines=26)),
            redirect_stdout(buf),
        ):
            rc = main(["splash", "--static", "--no-color", "--config", "/nonexistent.toml"])
        self.assertEqual(rc, 0)
        self.assertIn(TAGLINE, buf.getvalue())
        self.assertNotIn("\x1b[", buf.getvalue())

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
