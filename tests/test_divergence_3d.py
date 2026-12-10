"""Tests for Divergence 3D Braille Holographic Tree renderer and CLI preview."""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mogmux.cli import main
from mogmux.divergence_3d import (
    BrailleCanvas,
    Camera3D,
    compute_3d_tree_coords,
    make_demo_run,
    project_3d_point,
    render_3d_ansi,
    render_3d_frame,
)
from mogmux.divergence_zoom import hit_test


class Divergence3DTests(unittest.TestCase):
    def test_compute_3d_tree_coords_1_to_128_nodes(self) -> None:
        single = {"nodes": {"root": {"node_id": "root", "parent_id": None}}}
        c1 = compute_3d_tree_coords(single)
        self.assertEqual(list(c1.keys()), ["root"])

        run31 = make_demo_run(31)
        c31 = compute_3d_tree_coords(run31)
        self.assertEqual(len(c31), len(run31["nodes"]))
        self.assertLess(c31["root"][1], c31["A"][1])
        self.assertEqual(c31["A"][1], c31["B"][1])
        self.assertNotEqual(c31["A"][0], c31["B"][0])

        run128 = make_demo_run(128)
        c128 = compute_3d_tree_coords(run128)
        self.assertEqual(len(c128), 128)
        self.assertEqual(len(set(c128.values())), 128)

    def test_project_3d_point_near_clip_and_orbit(self) -> None:
        self.assertIsNone(project_3d_point(0.0, 0.0, -5.0, yaw=0.0, pitch=0.0, cam_dist=4.0))
        p_a = project_3d_point(2.0, 0.0, 0.0, yaw=0.0, pitch=0.0, cam_dist=10.0, width=100, height=30)
        p_b = project_3d_point(2.0, 0.0, 0.0, yaw=1.4, pitch=0.3, cam_dist=10.0, width=100, height=30)
        self.assertIsNotNone(p_a)
        self.assertIsNotNone(p_b)
        assert p_a is not None and p_b is not None
        self.assertGreater(p_a[0], 50.0)
        self.assertNotAlmostEqual(p_a[0], p_b[0], places=2)

    def test_braille_canvas_emits_valid_unicode_braille(self) -> None:
        canvas = BrailleCanvas(20, 8)
        canvas.draw_line(0, 0, 39, 31, "cyan")
        chars, tags = canvas.to_rows()
        self.assertEqual(len(chars), 8)
        self.assertEqual(len(chars[0]), 20)
        braille_chars = [ch for row in chars for ch in row if ch != " "]
        self.assertGreater(len(braille_chars), 5)
        for ch in braille_chars:
            self.assertGreaterEqual(ord(ch), 0x2800)
            self.assertLessEqual(ord(ch), 0x28FF)
        self.assertTrue(any(tag == "cyan" for row in tags for tag in row))

    def test_render_3d_frame_and_hit_rects_and_ansi_cli(self) -> None:
        run = make_demo_run(24)
        lines, tags, hit_rects = render_3d_frame(
            run,
            width=96,
            height=26,
            yaw=0.6,
            pitch=0.3,
            cam_dist=9.5,
            selected_id="AB",
            auto_orbit=True,
        )
        self.assertEqual(len(lines), 26)
        self.assertTrue(all(len(line) == 96 for line in lines))
        self.assertIn("L3: 3D HOLOGRAM", lines[0])
        self.assertIn("AUTO-ORBIT", lines[0])
        self.assertGreater(len(hit_rects), 0)

        rect, nid = next(iter(hit_rects.items()))
        self.assertEqual(hit_test(hit_rects, rect[0], rect[1]), nid)

        lines_no_pruned, _, _ = render_3d_frame(
            run, width=96, height=26, show_pruned=False
        )
        body = "\n".join(lines_no_pruned[1:-2])
        self.assertNotIn("✕[", body)

        ansi = render_3d_ansi(run, width=84, height=22, color=True)
        self.assertIn("\x1b[38;2;", ansi)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["diverge", "3d", "--demo", "--static", "--width", "84", "--height", "22", "--no-color"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("L3: 3D HOLOGRAM", out)
        self.assertGreater(len(out.splitlines()), 18)

    def test_camera_3d_orbit_zoom_pan_and_reset(self) -> None:
        cam = Camera3D()
        d0 = cam.cam_dist
        cam.zoom_in(3)
        self.assertLess(cam.cam_dist, d0)
        cam.zoom_out(3)
        self.assertAlmostEqual(cam.cam_dist, d0, places=5)
        for _ in range(40):
            cam.zoom_in(1)
        for _ in range(40):
            cam.zoom_out(1)
        self.assertGreater(cam.cam_dist, d0)

        # Pan at yaw=0 shifts along X and Y; pan at yaw=pi/2 shifts along Z and Y.
        cam.reset()
        cam.yaw = 0.0
        cam.pitch = 0.0
        cam.pan(10.0, 5.0)
        self.assertLess(cam.pan_x, 0.0)
        self.assertLess(cam.pan_y, 0.0)
        self.assertAlmostEqual(cam.pan_z, 0.0, places=6)

        cam.reset()
        cam.yaw = 1.57079632679
        cam.pitch = 0.0
        cam.pan(10.0, 0.0)
        self.assertGreater(cam.pan_z, 0.0)
        self.assertAlmostEqual(cam.pan_x, 0.0, places=5)

        cam.orbit(4.0, -2.0)
        cam.reset()
        self.assertEqual((cam.yaw, cam.pitch, cam.cam_dist, cam.pan_x, cam.pan_y, cam.pan_z), (0.55, 0.32, 9.8, 0.0, 0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
