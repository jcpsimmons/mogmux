"""Tests for native Swift HD 3D rasterizer & Kitty Graphics Protocol bridge."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from panemog.cli import main
from panemog.divergence_3d import make_demo_run
from panemog.divergence_3d_gfx import (
    Native3DRasterClient,
    build_3d_scene_payload,
    clear_kitty_graphics,
    detect_3d_gfx_protocol,
    encode_kitty_frame,
    encode_osc1337_frame,
    ensure_3d_raster_binary,
    get_terminal_pixel_size,
)


class Divergence3DGfxTests(unittest.TestCase):
    def test_detect_3d_gfx_protocol_variants(self) -> None:
        self.assertEqual(detect_3d_gfx_protocol({"TERM_PROGRAM": "WezTerm"}), "kitty")
        self.assertEqual(
            detect_3d_gfx_protocol({"TERM_PROGRAM": "WezTerm", "ZELLIJ": "0"}),
            "kitty",
        )
        self.assertEqual(detect_3d_gfx_protocol({"GHOSTTY_RESOURCES_DIR": "/app"}), "kitty")
        self.assertEqual(detect_3d_gfx_protocol({"KITTY_WINDOW_ID": "2"}), "kitty")
        self.assertEqual(detect_3d_gfx_protocol({"TERM_PROGRAM": "iTerm.app"}), "osc1337")
        self.assertEqual(
            detect_3d_gfx_protocol({"TERM_PROGRAM": "iTerm.app", "ZELLIJ": "1"}),
            "ansi",
        )
        self.assertEqual(
            detect_3d_gfx_protocol({"TERM_PROGRAM": "WezTerm", "SSH_TTY": "/dev/pts/0"}),
            "ansi",
        )
        self.assertEqual(detect_3d_gfx_protocol({"TERM_PROGRAM": "Apple_Terminal"}), "ansi")

    def test_encode_kitty_clear_osc1337_and_pixel_clamp(self) -> None:
        fake_png = b"\x89PNG\r\n\x1a\n" + (b"x" * 6000)
        seq = encode_kitty_frame(fake_png, cols=110, rows=32)
        self.assertIn("\x1b_Ga=T,f=100,t=d,q=2,i=77,p=1,C=1,c=110,r=32,m=1;", seq)
        self.assertIn("\x1b_Gm=0;", seq)
        self.assertEqual(encode_kitty_frame(b"", cols=80, rows=24), "")

        self.assertEqual(clear_kitty_graphics(), "\x1b_Ga=d,d=A,q=2\x1b\\")

        osc = encode_osc1337_frame(fake_png[:64], cols=90, rows=28)
        self.assertIn("\x1b]1337;File=", osc)
        self.assertIn("width=90;height=28;preserveAspectRatio=0:", osc)

        px_w, px_h = get_terminal_pixel_size(fd=-1, cols=200, rows=100, max_w=1440, max_h=860)
        self.assertLessEqual(px_w, 1440)
        self.assertLessEqual(px_h, 860)
        self.assertGreaterEqual(px_w, 480)
        self.assertGreaterEqual(px_h, 260)

    def test_native_swift_rasterizer_renders_png_hits_and_latency(self) -> None:
        if sys.platform != "darwin" or not os.path.isfile("/usr/bin/swiftc"):
            self.skipTest("macOS swiftc unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            bin_path = ensure_3d_raster_binary(cache_dir=tmp)
            self.assertIsNotNone(bin_path)
            assert bin_path is not None
            self.assertTrue(bin_path.is_file())

            # Second call hits cached binary without invoking swiftc again
            with mock.patch("panemog.divergence_3d_gfx.subprocess.run") as run_mock:
                cached = ensure_3d_raster_binary(cache_dir=tmp)
                self.assertEqual(cached, bin_path)
                run_mock.assert_not_called()

            run31 = make_demo_run(31)
            run128 = make_demo_run(128)
            with Native3DRasterClient(binary_path=bin_path) as client:
                self.assertTrue(client.available)
                # Warmup frame spawns daemon and initializes RenderSurface cache
                p_warm = build_3d_scene_payload(run31, px_w=1280, px_h=720, cols=120, rows=34, selected_id="AB", hovered_id="A")
                warm_res = client.render_frame(p_warm)
                self.assertIsNotNone(warm_res)

                # Interactive 960x540 direct-KGP path (CI runners can be noisy on wall-clock timing)
                is_ci = bool(os.environ.get("CI"))
                fast_budget_ms = 60.0 if is_ci else 35.0
                full_budget_ms = 120.0 if is_ci else 55.0

                p_fast = build_3d_scene_payload(
                    run31,
                    px_w=960,
                    px_h=540,
                    cols=120,
                    rows=34,
                    selected_id="AB",
                    hovered_id="A",
                    encode_protocol="kitty",
                )
                self.assertIsNotNone(client.render_frame_encoded(p_fast))  # resize warmup
                t_fast = time.perf_counter()
                fast_res = client.render_frame_encoded(p_fast)
                dt_fast_ms = (time.perf_counter() - t_fast) * 1000.0
                self.assertIsNotNone(fast_res)
                assert fast_res is not None
                kgp_seq, fast_rects = fast_res
                self.assertIn("\x1b_Ga=T,f=100,t=d,q=2,i=77,p=1,C=1,c=120,r=34,", kgp_seq)
                self.assertIn("A", fast_rects.values())
                self.assertIn("root", fast_rects.values())
                self.assertLess(dt_fast_ms, fast_budget_ms, f"Interactive 960x540 KGP frame too slow: {dt_fast_ms:.1f}ms")

                # Settled 1280x720 RGB PNG path (budget: PNG < 240 KB, 128 nodes < 22ms)
                p31 = build_3d_scene_payload(run31, px_w=1280, px_h=720, cols=120, rows=34, selected_id="AB", hovered_id="A")
                self.assertIsNotNone(client.render_frame(p31))  # 1280x720 resize warmup
                res31 = client.render_frame(p31)
                self.assertIsNotNone(res31)
                assert res31 is not None
                png31, rects31 = res31
                self.assertTrue(png31.startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertGreater(len(png31), 5000)
                self.assertLess(len(png31), 240 * 1024, f"31-node PNG too large: {len(png31)} bytes")
                self.assertIn("A", rects31.values())
                self.assertIn("root", rects31.values())

                p128 = build_3d_scene_payload(run128, px_w=1280, px_h=720, cols=120, rows=34, selected_id="A")
                t128 = time.perf_counter()
                res128 = client.render_frame(p128)
                dt128_ms = (time.perf_counter() - t128) * 1000.0
                self.assertIsNotNone(res128)
                assert res128 is not None
                self.assertTrue(res128[0].startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertLess(len(res128[0]), 340 * 1024, f"128-node PNG too large: {len(res128[0])} bytes")
                self.assertLess(dt128_ms, full_budget_ms, f"128-node 1280x720 frame too slow: {dt128_ms:.1f}ms")

            # CLI --png integration check
            out_png = Path(tmp) / "cli_preview.png"
            buf = io.StringIO()
            with mock.patch("panemog.divergence_3d_gfx.ensure_3d_raster_binary", return_value=bin_path):
                with redirect_stdout(buf):
                    rc = main(["diverge", "3d", "--demo", "--png", str(out_png)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_png.is_file())
            self.assertTrue(out_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))


if __name__ == "__main__":
    unittest.main()
