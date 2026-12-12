"""Unit tests for pure-Python stdlib Atari Cartridge card generator (`mog cart`)."""

from __future__ import annotations

import sys
import argparse
import io
import json
import os
import struct
import subprocess
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from panemog.cartridge import (
    _FONT_5X7,
    CARTRIDGE_HEIGHT,
    CARTRIDGE_WIDTH,
    FOOTER_TAG,
    PNG_SIGNATURE,
    cmd_cart,
    collect_cartridge_stats,
    configure_cart_parser,
    decode_png_rgba,
    encode_png_rgba,
    render_cartridge_ansi,
    render_cartridge_png,
)
from panemog.redact import set_redacted
from panemog.state import save_pane_state


def _make_png_chunk(ctype: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)


def _build_synthetic_png(
    width: int,
    height: int,
    color_type: int,
    bit_depth: int,
    scanline_rows: list[tuple[int, bytes]],
    *,
    palette: bytes = b"",
    trns: bytes = b"",
    interlace: int = 0,
) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, interlace)
    raw = b"".join(bytes([ft]) + row for ft, row in scanline_rows)
    chunks = [PNG_SIGNATURE, _make_png_chunk(b"IHDR", ihdr)]
    if palette:
        chunks.append(_make_png_chunk(b"PLTE", palette))
    if trns:
        chunks.append(_make_png_chunk(b"tRNS", trns))
    chunks.append(_make_png_chunk(b"IDAT", zlib.compress(raw)))
    chunks.append(_make_png_chunk(b"IEND", b""))
    return b"".join(chunks)


def _extract_png_chunks(png_bytes: bytes) -> list[tuple[bytes, bytes]]:
    assert png_bytes[:8] == PNG_SIGNATURE
    pos = 8
    chunks: list[tuple[bytes, bytes]] = []
    while pos < len(png_bytes):
        length, ctype = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        data = png_bytes[pos + 8 : pos + 8 + length]
        crc = struct.unpack(">I", png_bytes[pos + 8 + length : pos + 12 + length])[0]
        assert (zlib.crc32(ctype + data) & 0xFFFFFFFF) == crc
        chunks.append((ctype, data))
        pos += 12 + length
    return chunks


class CartridgePngCodecTests(unittest.TestCase):
    def test_decode_real_gigachad_asset_ya8(self) -> None:
        asset_path = (
            Path(__file__).resolve().parents[1]
            / "src"
            / "panemog"
            / "assets"
            / "gigachad.png"
        )
        raw = asset_path.read_bytes()
        self.assertTrue(raw.startswith(PNG_SIGNATURE))

        chunks = _extract_png_chunks(raw)
        ctype, ihdr = chunks[0]
        self.assertEqual(ctype, b"IHDR")
        w_hdr, h_hdr, bd, ct, _comp, _flt, _inter = struct.unpack(">IIBBBBB", ihdr)
        self.assertEqual((w_hdr, h_hdr, bd, ct), (260, 270, 8, 4))

        width, height, rgba = decode_png_rgba(raw)
        self.assertEqual((width, height), (260, 270))
        self.assertEqual(len(rgba), 260 * 270 * 4)

        alphas = rgba[3::4]
        non_transparent = sum(1 for a in alphas if a > 0)
        transparent = sum(1 for a in alphas if a == 0)
        self.assertGreater(non_transparent, 30_000)
        self.assertGreater(transparent, 20_000)

        # YA8 expands luminance evenly into R==G==B
        for idx in range(0, len(rgba), 4):
            self.assertEqual(rgba[idx], rgba[idx + 1])
            self.assertEqual(rgba[idx + 1], rgba[idx + 2])

    def test_encode_decode_roundtrip_all_png_filters(self) -> None:
        w, h = 11, 9
        rgba = bytearray(w * h * 4)
        for y in range(h):
            for x in range(w):
                o = (y * w + x) * 4
                rgba[o] = (x * 23 + y * 11) & 0xFF
                rgba[o + 1] = (y * 29 + 40) & 0xFF
                rgba[o + 2] = ((x ^ y) * 19) & 0xFF
                rgba[o + 3] = 255 if (x + y) % 3 else 128

        for fmode in ("none", "sub", "up", "avg", "paeth", 0, 1, 2, 3, 4):
            encoded = encode_png_rgba(w, h, rgba, filter_type=fmode)
            self.assertTrue(encoded.startswith(PNG_SIGNATURE))
            chunks = _extract_png_chunks(encoded)
            self.assertEqual(chunks[0][0], b"IHDR")
            self.assertEqual(chunks[-1][0], b"IEND")
            dw, dh, decoded = decode_png_rgba(encoded)
            self.assertEqual((dw, dh), (w, h))
            self.assertEqual(decoded, bytes(rgba))

    def test_decode_rgb_ya8_grayscale_indexed_and_adam7(self) -> None:
        # RGB (color_type=2) with filter Sub + Up + tRNS transparent key
        rgb_png = _build_synthetic_png(
            2,
            2,
            2,
            8,
            [
                (1, bytes([10, 20, 30, 10, 20, 30])),  # (10,20,30), (20,40,60)
                (2, bytes([1, 2, 3, 5, 5, 5])),        # (11,22,33), (25,45,65)
            ],
            trns=struct.pack(">HHH", 10, 20, 30),
        )
        w, h, rgba = decode_png_rgba(rgb_png)
        self.assertEqual((w, h), (2, 2))
        self.assertEqual(
            list(rgba),
            [
                10, 20, 30, 0,
                20, 40, 60, 255,
                11, 22, 33, 255,
                25, 45, 65, 255,
            ],
        )

        # Indexed PLTE (color_type=3, bit_depth=4) with tRNS
        plte = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255])
        trns = bytes([128, 255])
        idx_png = _build_synthetic_png(
            3,
            1,
            3,
            4,
            [(0, bytes([0x01, 0x20]))],
            palette=plte,
            trns=trns,
        )
        w, h, rgba_idx = decode_png_rgba(idx_png)
        self.assertEqual((w, h), (3, 1))
        self.assertEqual(
            list(rgba_idx),
            [255, 0, 0, 128, 0, 255, 0, 255, 0, 0, 255, 255],
        )

        # Grayscale (color_type=0, bit_depth=8) + Paeth filter
        gray_png = _build_synthetic_png(
            2,
            2,
            0,
            8,
            [(0, bytes([50, 90])), (4, bytes([10, 20]))],
        )
        w, h, rgba_gray = decode_png_rgba(gray_png)
        self.assertEqual((w, h), (2, 2))
        self.assertEqual(
            list(rgba_gray),
            [50, 50, 50, 255, 90, 90, 90, 255, 60, 60, 60, 255, 110, 110, 110, 255],
        )

        # Adam7 interlaced 2x2 RGBA (only passes (0,0,8,8), (4,0..skip), (0,4..skip),
        # (2,0..skip), (0,2..skip), (1,0,2,2), (0,1,1,2) have pixels -> 3 non-empty passes)
        adam7_png = _build_synthetic_png(
            2,
            2,
            6,
            8,
            [
                (0, bytes([1, 2, 3, 255])),               # pass 1: (0,0)
                (0, bytes([4, 5, 6, 255])),               # pass 6: (1,0)
                (0, bytes([7, 8, 9, 255, 10, 11, 12, 200])),  # pass 7: (0,1), (1,1)
            ],
            interlace=1,
        )
        w, h, rgba_adam = decode_png_rgba(adam7_png)
        self.assertEqual((w, h), (2, 2))
        self.assertEqual(
            list(rgba_adam),
            [1, 2, 3, 255, 4, 5, 6, 255, 7, 8, 9, 255, 10, 11, 12, 200],
        )

    def test_decode_ya8_all_five_filters(self) -> None:
        # 2x3 YA8 (color_type=4, bit_depth=8) exercising None(0), Sub(1), Up(2), Avg(3), Paeth(4)
        # Target pixels:
        # row 0: (100, 255), (120, 200) -> Sub: [100, 255, 20, 201] (120-100=20, 200-255=-55 & 255 = 201)
        # row 1: (110, 255), (140, 210) -> Up:  [10, 0, 20, 10]
        # row 2: (120, 250), (150, 220) -> Avg on row 2:
        #   i=0: a=0, b=110 -> avg=55 -> 120-55=65
        #   i=1: a=0, b=255 -> avg=127 -> 250-127=123
        #   i=2: a=120, b=140 -> avg=130 -> 150-130=20
        #   i=3: a=250, b=210 -> avg=230 -> 220-230=-10 & 255 = 246
        ya8_sub_up_avg = _build_synthetic_png(
            2,
            3,
            4,
            8,
            [
                (1, bytes([100, 255, 20, 201])),
                (2, bytes([10, 0, 20, 10])),
                (3, bytes([65, 123, 20, 246])),
            ],
        )
        w, h, rgba = decode_png_rgba(ya8_sub_up_avg)
        self.assertEqual((w, h), (2, 3))
        self.assertEqual(
            list(rgba),
            [
                100, 100, 100, 255, 120, 120, 120, 200,
                110, 110, 110, 255, 140, 140, 140, 210,
                120, 120, 120, 250, 150, 150, 150, 220,
            ],
        )

        # Paeth on YA8 row 1: a=(0,0) then (110,255), b=(100,255),(120,200), c=(0,0),(100,255)
        ya8_paeth = _build_synthetic_png(
            2,
            2,
            4,
            8,
            [
                (0, bytes([100, 255, 120, 200])),
                (4, bytes([10, 0, 20, 20])),  # paeth predictors give b=[100,255,120,200] -> +[10,0,20,20]
            ],
        )
        w2, h2, rgba2 = decode_png_rgba(ya8_paeth)
        self.assertEqual((w2, h2), (2, 2))
        self.assertEqual(
            list(rgba2),
            [100, 100, 100, 255, 120, 120, 120, 200, 110, 110, 110, 255, 140, 140, 140, 220],
        )

    def test_decode_rejects_corrupt_or_bad_crc_png(self) -> None:
        with self.assertRaises(ValueError):
            decode_png_rgba(b"not a png")

        valid = bytearray(encode_png_rgba(2, 2, bytes([255] * 16)))
        valid[-5] ^= 0xFF  # Corrupt IEND CRC
        with self.assertRaises(ValueError):
            decode_png_rgba(bytes(valid))

        with self.assertRaises(ValueError):
            encode_png_rgba(2, 2, b"\x00" * 12)


class CartridgeFontAndStatsTests(unittest.TestCase):
    def test_font_5x7_coverage_and_dimensions(self) -> None:
        required_chars = (
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "abcdefghijklmnopqrstuvwxyz"
            "0123456789"
            ":/.-+!%#@()|* "
        )
        for ch in required_chars:
            self.assertIn(ch, _FONT_5X7, f"Missing 5x7 glyph for {ch!r}")
            rows = _FONT_5X7[ch]
            self.assertEqual(len(rows), 7, f"Expected 7 rows for {ch!r}")
            for row in rows:
                self.assertEqual(len(row), 5, f"Expected 5 cols for {ch!r}")
                self.assertTrue(set(row) <= {".", "#"})

    def test_collect_cartridge_stats_scores_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_REDACT": "",
                "PANEMOG_SOUND": "0",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                # Save 4 pane states across statuses
                save_pane_state(
                    "demo",
                    "1",
                    {
                        "pane_id": "1",
                        "slot": 1,
                        "agent": "claude",
                        "status": "idle",
                        "title": "secret-fintech-api",
                        "cwd": "/Users/alice/secret-fintech-api",
                        "updated": 1000.0,
                    },
                )
                save_pane_state(
                    "demo",
                    "2",
                    {
                        "pane_id": "2",
                        "slot": 2,
                        "agent": "agy",
                        "status": "working",
                        "title": "kernel-exploit-audit",
                        "cwd": "/Users/alice/kernel-exploit-audit",
                        "updated": 1050.0,
                    },
                )
                save_pane_state(
                    "demo",
                    "3",
                    {
                        "pane_id": "3",
                        "slot": 3,
                        "agent": "claude",
                        "status": "waiting",
                        "title": "deploy prod token sk-proj-123456",
                        "cwd": "/Users/alice/deploy",
                        "updated": 1040.0,
                    },
                )
                save_pane_state(
                    "demo",
                    "4",
                    {
                        "pane_id": "4",
                        "slot": 4,
                        "agent": "codex",
                        "status": "fresh",
                        "title": "new session",
                        "updated": 1060.0,
                    },
                )

                # Write scores.json
                (Path(tmp) / "scores.json").write_text(
                    json.dumps({"initials": "jcs", "high_score": 54321, "rank": "OVERLORD"}),
                    encoding="utf-8",
                )

                fake_panes = [
                    {"id": 1, "is_plugin": False, "pane_x": 0, "pane_y": 0},
                    {"id": 2, "is_plugin": False, "pane_x": 40, "pane_y": 0},
                    {"id": 3, "is_plugin": False, "pane_x": 0, "pane_y": 20},
                    {"id": 4, "is_plugin": False, "pane_x": 40, "pane_y": 20},
                ]

                with mock.patch("panemog.cartridge.list_panes", return_value=fake_panes):
                    stats = collect_cartridge_stats("demo", now=1100.0)

                self.assertEqual(stats["session"], "demo")
                self.assertEqual(stats["initials"], "JCS")
                self.assertEqual(stats["high_score"], 54321)
                self.assertEqual(stats["rank"], "OVERLORD")
                self.assertFalse(stats["redacted"])
                self.assertEqual(stats["counts"]["total"], 4)
                self.assertEqual(stats["counts"]["waiting"], 1)
                self.assertEqual(stats["counts"]["working"], 1)
                self.assertEqual(stats["counts"]["idle"], 1)
                self.assertEqual(stats["counts"]["fresh"], 1)
                self.assertEqual(stats["roster"], {"claude": 2, "agy": 1, "codex": 1})
                # Top 3 prioritized: waiting -> working -> idle
                self.assertEqual(len(stats["top_panes"]), 3)
                self.assertEqual(stats["top_panes"][0]["status"], "waiting")
                self.assertEqual(stats["top_panes"][1]["status"], "working")
                self.assertEqual(stats["top_panes"][2]["status"], "idle")

                # Enable panemog.redact privacy mode and verify masking
                set_redacted(True, "demo")
                with mock.patch("panemog.cartridge.list_panes", return_value=fake_panes):
                    redacted_stats = collect_cartridge_stats("demo", now=1100.0)

                self.assertTrue(redacted_stats["redacted"])
                for p in redacted_stats["panes"]:
                    self.assertNotIn("secret-fintech-api", p["title"])
                    self.assertNotIn("kernel-exploit-audit", p["title"])
                    self.assertNotIn("sk-proj-", p["title"])
                    self.assertEqual(p["cwd"], "")
                    self.assertIn("slot ", p["title"])
                for p in redacted_stats["top_panes"]:
                    self.assertIn("slot ", p["title"])

    def test_collect_stats_handles_corrupt_scores_and_offline_zellij(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "scores.json").write_text("{not-valid-json", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_REDACT": "0"}, clear=False),
                mock.patch("panemog.cartridge.list_panes", side_effect=RuntimeError("no zellij")),
            ):
                stats = collect_cartridge_stats("offline-sess", initials="ab99")
            self.assertEqual(stats["session"], "offline-sess")
            self.assertEqual(stats["initials"], "AB9")
            self.assertEqual(stats["high_score"], 0)
            self.assertEqual(stats["rank"], "COOKED")
            self.assertEqual(stats["counts"]["total"], 0)
            self.assertEqual(stats["roster_text"], "STANDBY")

            # Also verify leaderboard entries list schema in scores.json
            (Path(tmp) / "scores.json").write_text(
                json.dumps(
                    {
                        "entries": [
                            {"initials": "aaa", "score": 5000},
                            {"initials": "ace", "score": 115000},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp, "PANEMOG_REDACT": "0"}, clear=False),
                mock.patch("panemog.cartridge.list_panes", return_value=[]),
            ):
                board_stats = collect_cartridge_stats("offline-sess")
            self.assertEqual(board_stats["initials"], "ACE")
            self.assertEqual(board_stats["high_score"], 115000)
            self.assertEqual(board_stats["rank"], "GIGACHAD")


class CartridgeRenderingAndCliTests(unittest.TestCase):
    def _sample_stats(self, *, redacted: bool = False) -> dict:
        return {
            "session": "panemog",
            "initials": "MOG",
            "high_score": 42000,
            "rank": "WARLORD",
            "redacted": redacted,
            "counts": {"total": 6, "working": 2, "waiting": 1, "idle": 3, "fresh": 0, "stalled": 0},
            "roster": {"agy": 3, "claude": 3},
            "roster_text": "AGY:3 CC:3",
            "top_panes": [
                {
                    "pane_id": "1",
                    "slot": 1,
                    "agent": "claude",
                    "badge": "CC",
                    "status": "waiting",
                    "title": "slot 1 · claude" if redacted else "auth review",
                    "clean_title": "slot 1 · claude" if redacted else "auth review",
                    "age": "1m",
                    "stalled": False,
                },
                {
                    "pane_id": "2",
                    "slot": 2,
                    "agent": "agy",
                    "badge": "AGY",
                    "status": "working",
                    "title": "slot 2 · agy" if redacted else "build png codec",
                    "clean_title": "slot 2 · agy" if redacted else "build png codec",
                    "age": "12s",
                    "stalled": False,
                },
            ],
            "footer": FOOTER_TAG,
        }

    def test_render_cartridge_png_680x860_valid_and_transparent_corners(self) -> None:
        stats = self._sample_stats()
        png_bytes = render_cartridge_png(stats)
        self.assertTrue(png_bytes.startswith(PNG_SIGNATURE))

        chunks = _extract_png_chunks(png_bytes)
        ctypes = [c[0] for c in chunks]
        self.assertEqual(ctypes[0], b"IHDR")
        self.assertIn(b"IDAT", ctypes)
        self.assertEqual(ctypes[-1], b"IEND")

        w, h, rgba = decode_png_rgba(png_bytes)
        self.assertEqual((w, h), (CARTRIDGE_WIDTH, CARTRIDGE_HEIGHT))
        self.assertEqual((w, h), (680, 860))
        self.assertEqual(len(rgba), 680 * 860 * 4)

        # Rounded cartridge corners are transparent; center cartridge body is opaque
        self.assertEqual(rgba[3], 0)  # top-left (0, 0)
        self.assertEqual(rgba[((859 * 680 + 679) * 4) + 3], 0)  # bottom-right
        center_alpha = rgba[((400 * 680 + 340) * 4) + 3]
        self.assertEqual(center_alpha, 255)

        # Fallback silhouette path when asset cache is unavailable
        with mock.patch("panemog.cartridge._cached_gigachad_rgba", return_value=None):
            fallback_png = render_cartridge_png(stats)
        fw, fh, _ = decode_png_rgba(fallback_png)
        self.assertEqual((fw, fh), (680, 860))

    def test_render_cartridge_ansi_halfblock_plain_and_inline_protocols(self) -> None:
        stats = self._sample_stats()
        colored = render_cartridge_ansi(stats, inline_image=False, use_color=True)
        self.assertIn("\x1b[38;2;", colored)
        self.assertIn("▀", colored)
        self.assertIn("PANEMOG 6-UP", colored)
        self.assertIn("HI-SCORE 042000", colored)
        self.assertIn("WARLORD", colored)
        self.assertIn("AGY:3 CC:3", colored)
        self.assertIn("auth review", colored)
        self.assertIn(FOOTER_TAG, colored)

        plain = render_cartridge_ansi(stats, inline_image=False, use_color=False)
        self.assertNotIn("\x1b[", plain)
        self.assertIn("PANEMOG 6-UP", plain)
        self.assertIn(FOOTER_TAG, plain)

        fake_png = encode_png_rgba(2, 2, bytes([255] * 16))
        wez_env = {"TERM_PROGRAM": "WezTerm", "WEZTERM_PANE": "1"}
        wez_ansi = render_cartridge_ansi(stats, png_bytes=fake_png, use_color=True, env=wez_env)
        self.assertIn("\x1b]1337;File=", wez_ansi)

        ghostty_env = {"TERM_PROGRAM": "ghostty", "GHOSTTY_RESOURCES_DIR": "/Applications/Ghostty.app"}
        kitty_ansi = render_cartridge_ansi(stats, png_bytes=fake_png, use_color=True, env=ghostty_env)
        self.assertIn("\x1b_Ga=T,f=100", kitty_ansi)

    def test_cmd_cart_output_json_ansi_and_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_png = Path(tmp) / "sub" / "flex.png"
            env = {"PANEMOG_STATE_DIR": tmp, "PANEMOG_SOUND": "0", "PANEMOG_REDACT": "0"}

            parser = argparse.ArgumentParser()
            configure_cart_parser(parser)
            args = parser.parse_args(["--output", str(out_png), "--json", "--initials", "drj"])

            stdout_buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.cartridge.list_panes", return_value=[]),
                redirect_stdout(stdout_buf),
            ):
                rc = cmd_cart(args)

            self.assertEqual(rc, 0)
            self.assertTrue(out_png.is_file())
            payload = json.loads(stdout_buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["width"], 680)
            self.assertEqual(payload["height"], 860)
            self.assertEqual(payload["output"], str(out_png))
            self.assertEqual(payload["stats"]["initials"], "DRJ")

            w, h, _ = decode_png_rgba(out_png.read_bytes())
            self.assertEqual((w, h), (680, 860))

            # Verify --ansi mode without creating stray files
            ansi_buf = io.StringIO()
            ansi_args = SimpleNamespace(ansi=True, no_color=True, session="card-test")
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.cartridge.list_panes", return_value=[]),
                redirect_stdout(ansi_buf),
            ):
                rc_ansi = cmd_cart(ansi_args)
            self.assertEqual(rc_ansi, 0)
            self.assertIn("PANEMOG 6-UP", ansi_buf.getvalue())
            self.assertFalse((Path(tmp) / "cards").exists())

            # Verify --open invokes native opener safely with mocked subprocess
            open_args = SimpleNamespace(open=True, session="card-test")
            open_buf = io.StringIO()
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.cartridge.list_panes", return_value=[]),
                mock.patch("panemog.cartridge.shutil.which", return_value="/usr/bin/open"),
                mock.patch("panemog.cartridge.subprocess.run", return_value=SimpleNamespace(returncode=0)) as run_mock,
                redirect_stdout(open_buf),
            ):
                rc_open = cmd_cart(open_args)

            self.assertEqual(rc_open, 0)
            run_mock.assert_called_once()
            call_args, call_kwargs = run_mock.call_args
            self.assertEqual(call_args[0][0], "open" if sys.platform == "darwin" else "xdg-open")
            self.assertTrue(call_args[0][1].endswith(".png"))
            self.assertEqual(call_kwargs["stdin"], subprocess.DEVNULL)
            self.assertGreater(call_kwargs["timeout"], 0)

            # Verify --output - writes binary PNG to stdout.buffer and --redact masks titles
            fake_stdout = SimpleNamespace(buffer=io.BytesIO())
            pipe_args = parser.parse_args(["-s", "pipe-sess", "--output", "-", "--redact"])
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.cartridge.list_panes", return_value=[]),
                mock.patch("panemog.cartridge.sys.stdout", fake_stdout),
            ):
                save_pane_state(
                    "pipe-sess",
                    "1",
                    {
                        "pane_id": "1",
                        "slot": 1,
                        "agent": "claude",
                        "status": "working",
                        "title": "top-secret-repo",
                    },
                )
                rc_pipe = cmd_cart(pipe_args)
            self.assertEqual(rc_pipe, 0)
            pw, ph, _ = decode_png_rgba(fake_stdout.buffer.getvalue())
            self.assertEqual((pw, ph), (680, 860))

            red_buf = io.StringIO()
            red_args = parser.parse_args(["-s", "pipe-sess", "--ansi", "--no-color", "--redact"])
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("panemog.cartridge.list_panes", return_value=[]),
                redirect_stdout(red_buf),
            ):
                rc_red = cmd_cart(red_args)
            self.assertEqual(rc_red, 0)
            self.assertNotIn("top-secret-repo", red_buf.getvalue())
            self.assertIn("slot 1", red_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
