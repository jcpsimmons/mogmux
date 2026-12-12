"""Unit tests for Konami Code detector and Synthworld neon wireframe tunnel."""

from __future__ import annotations

import argparse
import curses
import io
import os
import re
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

from panemog.konami import (
    DEFAULT_DURATION,
    FPS,
    KONAMI_SEQUENCE,
    _PALETTE,
    KonamiDetector,
    cmd_konami,
    play_konami_curses,
    play_konami_tunnel,
    render_tunnel_frame,
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class _FakeCursesStdscr:
    """Minimal curses stdscr test double supporting nodelay, resize, and color addstr."""

    def __init__(
        self,
        keys: list[int] | None = None,
        *,
        max_y: int = 24,
        max_x: int = 80,
        raise_on_nodelay: bool = False,
    ) -> None:
        self._keys = iter(keys or [])
        self._max_y = max_y
        self._max_x = max_x
        self._raise_on_nodelay = raise_on_nodelay
        self.nodelay_calls: list[bool] = []
        self.timeout_calls: list[int] = []
        self.frames: list[list[str]] = []
        self._buf: list[list[str]] = []

    def nodelay(self, flag: bool) -> None:
        self.nodelay_calls.append(flag)
        if self._raise_on_nodelay:
            raise curses.error("nodelay unsupported")

    def keypad(self, enabled: bool) -> None:
        pass

    def timeout(self, ms: int) -> None:
        self.timeout_calls.append(ms)

    def getmaxyx(self) -> tuple[int, int]:
        return self._max_y, self._max_x

    def erase(self) -> None:
        self._buf = [[" "] * self._max_x for _ in range(self._max_y)]

    def addstr(self, y: int, x: int, text: str, _attr: int = 0) -> None:
        if 0 <= y < self._max_y:
            for idx, ch in enumerate(text):
                if 0 <= x + idx < self._max_x:
                    self._buf[y][x + idx] = ch

    def refresh(self) -> None:
        self.frames.append(["".join(row).rstrip() for row in self._buf])

    def getch(self) -> int:
        return next(self._keys, -1)


class KonamiDetectorTests(unittest.TestCase):
    def test_symbolic_sequence_completion_and_case_insensitivity(self) -> None:
        detector = KonamiDetector()
        self.assertEqual(
            detector.sequence,
            ("UP", "UP", "DOWN", "DOWN", "LEFT", "RIGHT", "LEFT", "RIGHT", "B", "A"),
        )
        self.assertEqual(detector.sequence, KONAMI_SEQUENCE)

        tokens = ["up", "UP", "Down", "down", "left", "RIGHT", "Left", "right", "b"]
        for expected_pos, tok in enumerate(tokens, start=1):
            self.assertFalse(detector.feed(tok))
            self.assertEqual(detector.progress, expected_pos)

        # Final "a" (lowercase) completes and resets state to 0
        self.assertTrue(detector.feed("a"))
        self.assertEqual(detector.progress, 0)

        # Immediately feeding full uppercase sequence succeeds again
        for tok in KONAMI_SEQUENCE[:-1]:
            self.assertFalse(detector.feed(tok))
        self.assertTrue(detector.feed("A"))
        self.assertEqual(detector.progress, 0)

    def test_curses_key_ints_and_mixed_inputs(self) -> None:
        detector = KonamiDetector()
        curses_seq = [
            curses.KEY_UP,
            curses.KEY_UP,
            curses.KEY_DOWN,
            curses.KEY_DOWN,
            curses.KEY_LEFT,
            curses.KEY_RIGHT,
            curses.KEY_LEFT,
            curses.KEY_RIGHT,
            ord("B"),
            ord("a"),
        ]
        for key in curses_seq[:-1]:
            self.assertFalse(detector.feed(key))
        self.assertTrue(detector.feed(curses_seq[-1]))
        self.assertEqual(detector.progress, 0)

        # Mixed lowercase ord('b'), uppercase ord('A'), arrow glyphs, ANSI arrows
        mixed = [
            "↑",
            "\x1b[A",
            curses.KEY_DOWN,
            "↓",
            "←",
            "→",
            "\x1b[D",
            "\x1b[C",
            ord("b"),
            ord("A"),
        ]
        for key in mixed[:-1]:
            self.assertFalse(detector.feed(key))
        self.assertTrue(detector.feed(mixed[-1]))

    def test_partial_overlaps_stuttered_up_and_mid_restart(self) -> None:
        detector = KonamiDetector()

        # Stuttered start: UP, UP, UP keeps prefix depth at 2 instead of resetting to 0!
        self.assertFalse(detector.feed("UP"))
        self.assertFalse(detector.feed("UP"))
        self.assertEqual(detector.progress, 2)
        self.assertFalse(detector.feed("UP"))
        self.assertEqual(detector.progress, 2)

        for tok in ("DOWN", "DOWN", "LEFT", "RIGHT", "LEFT", "RIGHT", "b"):
            self.assertFalse(detector.feed(tok))
        self.assertTrue(detector.feed("A"))
        self.assertEqual(detector.progress, 0)

        # Mid-sequence overlap: UP, UP, DOWN, UP -> falls back to prefix depth 1 ("UP")
        for tok in ("UP", "UP", "DOWN"):
            self.assertFalse(detector.feed(tok))
        self.assertEqual(detector.progress, 3)
        self.assertFalse(detector.feed("UP"))
        self.assertEqual(detector.progress, 1)
        for tok in ("UP", "DOWN", "DOWN", "LEFT", "RIGHT", "LEFT", "RIGHT", "B"):
            self.assertFalse(detector.feed(tok))
        self.assertTrue(detector.feed("A"))

    def test_wrong_key_recovery_and_ignored_idle_events(self) -> None:
        detector = KonamiDetector()
        for tok in ("UP", "UP", "DOWN"):
            self.assertFalse(detector.feed(tok))
        self.assertEqual(detector.progress, 3)

        # Idle/resize signals do not break in-progress sequence
        for benign in (-1, None, curses.KEY_RESIZE):
            self.assertFalse(detector.feed(benign))
            self.assertEqual(detector.progress, 3)

        # Unrelated key or boolean resets state cleanly
        self.assertFalse(detector.feed("X"))
        self.assertEqual(detector.progress, 0)
        self.assertFalse(detector.feed(True))
        self.assertEqual(detector.progress, 0)
        self.assertFalse(detector.feed(ord("q")))
        self.assertEqual(detector.progress, 0)

        # Full sequence recovers and completes cleanly
        for tok in KONAMI_SEQUENCE[:-1]:
            self.assertFalse(detector.feed(tok))
        self.assertTrue(detector.feed("a"))
        self.assertEqual(detector.progress, 0)

        # Manual reset() and empty sequence validation
        self.assertFalse(detector.feed("UP"))
        self.assertEqual(detector.progress, 1)
        detector.reset()
        self.assertEqual(detector.progress, 0)
        with self.assertRaises(ValueError):
            KonamiDetector(())

        # Suffix mismatch inside LEFT, RIGHT, LEFT, RIGHT drops back to 0 cleanly
        for tok in ("UP", "UP", "DOWN", "DOWN", "LEFT", "RIGHT", "LEFT"):
            self.assertFalse(detector.feed(tok))
        self.assertEqual(detector.progress, 7)
        self.assertFalse(detector.feed("LEFT"))
        self.assertEqual(detector.progress, 0)


class TunnelRendererTests(unittest.TestCase):
    def test_palette_and_frame_dimensions_across_sizes(self) -> None:
        for required_key in (
            "cyan_bright",
            "magenta_bright",
            "violet_bright",
            "phosphor_hi",
        ):
            self.assertIn(required_key, _PALETTE)
            rgb = _PALETTE[required_key]
            self.assertEqual(len(rgb), 3)
            self.assertTrue(all(0 <= ch <= 255 for ch in rgb))

        for cols, rows in ((24, 8), (40, 12), (80, 24), (120, 36)):
            plain = render_tunnel_frame(0, 1, cols, rows, use_color=False)
            self.assertNotIn("\x1b[", plain)
            plain_lines = plain.splitlines()
            self.assertEqual(len(plain_lines), rows)
            self.assertTrue(
                all(len(ln) <= cols for ln in plain_lines),
                f"plain line exceeded {cols} cols at {cols}x{rows}",
            )
            self.assertIn("PANEMOG", plain)

            colored = render_tunnel_frame(3, 24, cols, rows, use_color=True)
            self.assertIn("\x1b[38;2;", colored)
            self.assertIn("\x1b[0m", colored)
            colored_lines = colored.splitlines()
            self.assertEqual(len(colored_lines), rows)
            stripped_lines = [_ANSI_RE.sub("", ln) for ln in colored_lines]
            self.assertTrue(
                all(len(ln) <= cols for ln in stripped_lines),
                f"colored line exceeded {cols} cols at {cols}x{rows}",
            )

    def test_determinism_and_frame_progression(self) -> None:
        frame_a1 = render_tunnel_frame(7, 48, 90, 26, use_color=True)
        frame_a2 = render_tunnel_frame(7, 48, 90, 26, use_color=True)
        self.assertEqual(frame_a1, frame_a2)

        frame_b = render_tunnel_frame(8, 48, 90, 26, use_color=True)
        self.assertNotEqual(frame_a1, frame_b)

        static_hero = render_tunnel_frame(0, 1, 80, 24, use_color=False)
        self.assertIn("SYNTHWORLD // OVERDRIVE", static_hero)
        self.assertIn("PANEMOG", static_hero)


class KonamiPlaybackAndCliTests(unittest.TestCase):
    def test_play_konami_tunnel_instant_key_skip_and_audio_cues(self) -> None:
        self.assertAlmostEqual(DEFAULT_DURATION, 3.8)
        self.assertGreaterEqual(FPS, 20)

        out = io.StringIO()
        sleeps: list[float] = []
        checks = iter([False, False, True])

        with mock.patch("panemog.atari_sfx.play_cue", return_value=False) as mock_cue:
            ok = play_konami_tunnel(
                {"grid": {}},
                duration=1.0,
                use_color=False,
                sleep_fn=sleeps.append,
                key_ready_fn=lambda: next(checks, True),
                stream=out,
                size=(80, 24),
            )

        self.assertTrue(ok)
        self.assertEqual(len(sleeps), 2)
        rendered = out.getvalue()
        self.assertIn("\x1b[?1049h", rendered)
        self.assertIn("\x1b[?1049l", rendered)
        self.assertIn("\x1b[?25h", rendered)
        self.assertIn("SYNTHWORLD // OVERDRIVE", rendered)
        cues = [call.args[0] for call in mock_cue.call_args_list]
        self.assertEqual(cues, ["overdrive_6up", "boot"])

    def test_play_konami_tunnel_static_and_sound_env_guard(self) -> None:
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"PANEMOG_SOUND": "0"}, clear=False),
            mock.patch("subprocess.Popen") as mock_popen,
        ):
            ok = play_konami_tunnel(
                {"sound": {"enabled": True}},
                static=True,
                use_color=False,
                stream=out,
                size=(80, 24),
            )
        self.assertTrue(ok)
        mock_popen.assert_not_called()
        text = out.getvalue()
        self.assertNotIn("\x1b[?1049h", text)
        self.assertNotIn("\x1b[", text)
        self.assertIn("PANEMOG", text)
        self.assertIn("SYNTHWORLD // OVERDRIVE", text)

        # Even animated playback honors PANEMOG_SOUND=0 and tolerates play_cue errors
        out_anim = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"PANEMOG_SOUND": "0"}, clear=False),
            mock.patch("subprocess.Popen") as mock_popen_anim,
        ):
            play_konami_tunnel(
                {"sound": {"enabled": True}},
                duration=0.3,
                use_color=True,
                sleep_fn=lambda _s: None,
                key_ready_fn=lambda: False,
                stream=out_anim,
                size=(80, 24),
            )
        mock_popen_anim.assert_not_called()

        with mock.patch("panemog.atari_sfx.play_cue", side_effect=RuntimeError("boom")):
            self.assertTrue(
                play_konami_tunnel(
                    {},
                    duration=0.2,
                    use_color=False,
                    sleep_fn=lambda _s: None,
                    key_ready_fn=lambda: True,
                    stream=io.StringIO(),
                    size=(60, 20),
                )
            )

    def test_play_konami_curses_overlay_preserves_mode_and_exits_on_key(self) -> None:
        stdscr = _FakeCursesStdscr(keys=[-1, curses.KEY_RESIZE, -1, ord(" ")], max_y=24, max_x=80)
        sleeps: list[float] = []

        with (
            mock.patch("panemog.konami.curses.curs_set"),
            mock.patch("panemog.konami.curses.has_colors", return_value=False),
            mock.patch("panemog.konami.curses.endwin") as mock_endwin,
            mock.patch("panemog.atari_sfx.play_cue", return_value=False) as mock_cue,
        ):
            ok = play_konami_curses(
                stdscr,
                cfg={},
                duration=1.0,
                use_color=True,
                sleep_fn=sleeps.append,
                restore_timeout_ms=500,
            )

        self.assertTrue(ok)
        mock_endwin.assert_not_called()
        # Temporarily enables nodelay, then always disables it and restores timeout
        self.assertEqual(stdscr.nodelay_calls, [True, False])
        self.assertEqual(stdscr.timeout_calls, [500])
        # KEY_RESIZE did not exit early; space key on check 4 exited after 3 rendered frames
        self.assertEqual(len(stdscr.frames), 3)
        self.assertEqual(len(sleeps), 3)
        joined = "\n".join(stdscr.frames[0])
        self.assertIn("PANEMOG", joined)
        self.assertIn("SYNTHWORLD // OVERDRIVE", joined)
        self.assertIn("[ press any key ]", joined)
        cues = [call.args[0] for call in mock_cue.call_args_list]
        self.assertEqual(cues, ["overdrive_6up", "boot"])

        # Color-off and curses.error resilience
        stdscr2 = _FakeCursesStdscr(keys=[ord("q")], max_y=12, max_x=40, raise_on_nodelay=True)
        with (
            mock.patch("panemog.konami.curses.has_colors", side_effect=curses.error("no initscr")),
            mock.patch("panemog.atari_sfx.play_cue", side_effect=RuntimeError("sfx error")),
        ):
            ok2 = play_konami_curses(stdscr2, use_color=False, sleep_fn=lambda _s: None)
        self.assertTrue(ok2)
        self.assertEqual(stdscr2.nodelay_calls, [True, False])
        self.assertEqual(len(stdscr2.frames), 0)

    def test_cmd_konami_static_no_color_and_non_tty_fallback(self) -> None:
        # Explicit --static --no-color
        buf_static = io.StringIO()
        with (
            mock.patch(
                "shutil.get_terminal_size",
                return_value=SimpleNamespace(columns=80, lines=24),
            ),
            redirect_stdout(buf_static),
        ):
            rc = cmd_konami(
                argparse.Namespace(
                    config="/nonexistent.toml",
                    duration=None,
                    static=True,
                    no_color=True,
                )
            )
        self.assertEqual(rc, 0)
        self.assertNotIn("\x1b[", buf_static.getvalue())
        self.assertIn("PANEMOG", buf_static.getvalue())
        self.assertIn("SYNTHWORLD // OVERDRIVE", buf_static.getvalue())

        # Non-TTY fallback without --static: prints clean static plain frame immediately
        buf_nontty = io.StringIO()
        with (
            mock.patch("sys.stdin.isatty", return_value=False),
            mock.patch(
                "shutil.get_terminal_size",
                return_value=SimpleNamespace(columns=80, lines=24),
            ),
            mock.patch("time.sleep", side_effect=AssertionError("should not sleep in non-TTY")),
            redirect_stdout(buf_nontty),
        ):
            rc2 = cmd_konami(
                argparse.Namespace(
                    config="/nonexistent.toml",
                    duration=3.8,
                    static=False,
                    no_color=False,
                )
            )
        self.assertEqual(rc2, 0)
        self.assertNotIn("\x1b[", buf_nontty.getvalue())
        self.assertIn("SYNTHWORLD // OVERDRIVE", buf_nontty.getvalue())

        # TTY path forwards duration & color flags into play_konami_tunnel
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("sys.stdout.isatty", return_value=True),
            mock.patch("panemog.konami.play_konami_tunnel", return_value=True) as mock_play,
        ):
            rc3 = cmd_konami(
                argparse.Namespace(
                    config="/nonexistent.toml",
                    duration=2.5,
                    static=False,
                    no_color=False,
                )
            )
        self.assertEqual(rc3, 0)
        mock_play.assert_called_once()
        self.assertEqual(mock_play.call_args.kwargs["duration"], 2.5)
        self.assertFalse(mock_play.call_args.kwargs["static"])
        self.assertTrue(mock_play.call_args.kwargs["use_color"])

    def test_extreme_dimensions_interrupt_cleanup_and_curses_colors(self) -> None:
        # Extreme small sizes & degenerate frame args never raise and obey dimensions
        for cols, rows in ((1, 1), (10, 4), (20, 6)):
            for color_flag in (False, True):
                frame = render_tunnel_frame(-1, 0, cols, rows, use_color=color_flag)
                lines = frame.splitlines()
                self.assertEqual(len(lines), rows)
                self.assertTrue(all(len(_ANSI_RE.sub("", ln)) <= cols for ln in lines))

        # KeyboardInterrupt during play_konami_tunnel restores terminal cleanly
        out = io.StringIO()
        ok = play_konami_tunnel(
            {"grid": {"konami_duration": 0.4}},
            use_color=False,
            sleep_fn=mock.Mock(side_effect=KeyboardInterrupt),
            key_ready_fn=lambda: False,
            stream=out,
            size=(70, 20),
        )
        self.assertTrue(ok)
        self.assertIn("\x1b[?1049h", out.getvalue())
        self.assertIn("\x1b[0m\x1b[?25h\x1b[?1049l", out.getvalue())

        # Curses 256-color init + KeyboardInterrupt still disables nodelay
        stdscr_color = _FakeCursesStdscr(keys=[-1, -1], max_y=26, max_x=84)
        with (
            mock.patch("panemog.konami.curses.has_colors", return_value=True),
            mock.patch("panemog.konami.curses.start_color"),
            mock.patch("panemog.konami.curses.use_default_colors"),
            mock.patch("panemog.konami.curses.COLORS", 256, create=True),
            mock.patch("panemog.konami.curses.COLOR_PAIRS", 64, create=True),
            mock.patch("panemog.konami.curses.init_pair") as mock_init_pair,
            mock.patch("panemog.konami.curses.color_pair", side_effect=lambda n: n * 256),
            mock.patch("panemog.konami.curses.curs_set"),
            mock.patch("panemog.atari_sfx.play_cue", return_value=False),
        ):
            ok_c = play_konami_curses(
                stdscr_color,
                duration=0.3,
                use_color=True,
                sleep_fn=mock.Mock(side_effect=KeyboardInterrupt),
            )
        self.assertTrue(ok_c)
        self.assertEqual(stdscr_color.nodelay_calls, [True, False])
        self.assertEqual(mock_init_pair.call_count, 5)
        self.assertEqual(mock_init_pair.call_args_list[0].args[0], 20)

    def test_dashboard_konami_swallows_step9_b_and_unlocks_without_balancing(self) -> None:
        from panemog.dashboard import _curses_loop

        # Feed UP UP DOWN DOWN LEFT RIGHT LEFT RIGHT b a then q
        seq = [
            curses.KEY_UP,
            curses.KEY_UP,
            curses.KEY_DOWN,
            curses.KEY_DOWN,
            curses.KEY_LEFT,
            curses.KEY_RIGHT,
            curses.KEY_LEFT,
            curses.KEY_RIGHT,
            ord("b"),
            ord("a"),
            ord("q"),
        ]
        scr = _FakeCursesStdscr(keys=seq, max_y=28, max_x=100)
        balance_cb = mock.Mock(return_value="Balanced")
        with (
            mock.patch("panemog.dashboard.collect_dashboard_rows", return_value=[]),
            mock.patch("panemog.dashboard.curses.curs_set"),
            mock.patch("panemog.konami.play_konami_curses", return_value=True) as mock_play_k,
            mock.patch("panemog.scores.record_score_event"),
        ):
            rc = _curses_loop(
                scr,
                "panemog",
                {"grid": {"session": "panemog"}},
                interval=1.0,
                keep_open=False,
                actions={"balance": balance_cb},
            )
        self.assertEqual(rc, 0)
        mock_play_k.assert_called_once()
        balance_cb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
