"""Tests for Divergence 3D Braille Holographic Tree renderer and CLI preview."""

from __future__ import annotations

import io
import sys
import unicodedata
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from panemog.cli import main
from panemog.divergence_3d import (
    BrailleCanvas,
    Camera3D,
    _build_inspector_spec,
    _wrap_card_lines,
    base_tree_target,
    compute_3d_tree_coords,
    make_demo_run,
    project_3d_point,
    render_3d_ansi,
    render_3d_frame,
)
from panemog.divergence_zoom import hit_test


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
        self.assertNotIn("x [", body)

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
        self.assertEqual((cam.yaw, cam.pitch, cam.cam_dist, cam.pan_x, cam.pan_y, cam.pan_z), (0.55, 0.32, 13.8, 0.0, 0.0, 0.0))

        # Blender F fly-to converges smoothly onto target & clears fly_goal
        run = make_demo_run(12)
        coords = compute_3d_tree_coords(run)
        base = base_tree_target(coords)
        cam.frame_world_point(coords["AB"], base, dist=5.5)
        self.assertIsNotNone(cam.fly_goal)
        for _ in range(80):
            cam.step(0.03)
        self.assertIsNone(cam.fly_goal)
        self.assertAlmostEqual(cam.cam_dist, 5.5, places=2)
        self.assertAlmostEqual(cam.pan_x, coords["AB"][0] - base[0], places=2)

        # Release orbit inertia glides smoothly and decays to zero
        cam.add_orbit_inertia(6.0, -4.0)
        yaw_before = cam.yaw
        self.assertTrue(cam.step(0.03))
        self.assertNotEqual(cam.yaw, yaw_before)
        for _ in range(80):
            cam.step(0.03)
        self.assertEqual((cam.vel_yaw, cam.vel_pitch), (0.0, 0.0))

    def test_wrap_card_lines_word_boundaries(self) -> None:
        self.assertEqual(
            _wrap_card_lines("SQLite Local Cache", 16, max_lines=2),
            ["SQLite Local", "Cache"],
        )
        self.assertEqual(
            _wrap_card_lines("WAL Mode + FTS5", 16, max_lines=2),
            ["WAL Mode + FTS5"],
        )
        wrapped_ellipsis = _wrap_card_lines(
            "Evaluate storage and replication topology safely",
            18,
            max_lines=2,
        )
        self.assertEqual(len(wrapped_ellipsis), 2)
        self.assertTrue(all(len(line) <= 18 for line in wrapped_ellipsis))
        self.assertTrue(wrapped_ellipsis[-1].endswith("…"))
        self.assertEqual(
            _wrap_card_lines("superlongidentifierword", 10, max_lines=1),
            ["superlong…"],
        )

    def test_polish_declutter_breadcrumbs_gizmo_fog_and_pulses(self) -> None:
        run = make_demo_run(31)
        lines, tags, hit_rects = render_3d_frame(
            run,
            width=100,
            height=28,
            selected_id="AB",
            hovered_id="A",
            anim_phase=0.35,
        )
        # Row 1 carries clickable lineage breadcrumb bar
        self.assertIn("PATH:", lines[1])
        self.assertIn("root", lines[1])
        crumb_hits = {nid: rect for rect, nid in hit_rects.items() if rect[1] == 1}
        self.assertIn("root", crumb_hits)
        self.assertIn("A", crumb_hits)

        # Hover-expanded opaque wrapped card preserves full words without overlapping any sibling box
        body_text = "\n".join(lines[2:-2])
        self.assertIn("╔═", body_text)
        self.assertIn("[A]", body_text)
        self.assertIn("SQLite Local", body_text)
        self.assertIn("Cache", body_text)
        self.assertIn("░", body_text)
        self.assertNotIn("SQLite Loc╗", body_text)

        body_rects = [(rect, nid) for rect, nid in hit_rects.items() if 2 <= rect[1] <= 25]
        hovered_rect = next(rect for rect, nid in body_rects if nid == "A")
        self.assertGreaterEqual(hovered_rect[3], 3)

        for i in range(len(body_rects)):
            x0, y0, w0, h0 = body_rects[i][0]
            for j in range(i + 1, len(body_rects)):
                x1, y1, w1, h1 = body_rects[j][0]
                horiz_sep = (x0 + w0 <= x1) or (x1 + w1 <= x0)
                vert_sep = (y0 + h0 <= y1) or (y1 + h1 <= y0)
                self.assertTrue(
                    horiz_sep or vert_sep,
                    f"Overlapping 2D card boxes {body_rects[i]} and {body_rects[j]}",
                )

        # Opaque background ANSI escapes emitted alongside foreground colors
        ansi = render_3d_ansi(run, width=108, height=28, selected_id="AB", hovered_id="A", color=True)
        self.assertIn("38;2;", ansi)
        self.assertIn("48;2;", ansi)

        # Wide view renders docked Inspector card unless disabled
        wide_lines, _, _ = render_3d_frame(run, width=120, height=32, selected_id="AB", hovered_id="A", show_inspector=True)
        self.assertIn("INSPECTOR", "\n".join(wide_lines))
        wide_no_insp, _, _ = render_3d_frame(run, width=120, height=32, selected_id="AB", hovered_id="A", show_inspector=False)
        self.assertNotIn("INSPECTOR", "\n".join(wide_no_insp))

        flat_tags = {t for row in tags for t in row if t}
        self.assertTrue({"axis_x", "axis_y", "axis_z"} <= flat_tags)
        self.assertTrue("drop" in flat_tags or "drop_hi" in flat_tags)
        self.assertTrue("pulse" in flat_tags or "gold" in flat_tags)

    def test_lane_topic_colors_and_tangent_filtering(self) -> None:
        run = make_demo_run(24)
        # Lane mode puts tangent badge on tangent nodes & cluster/lane info in Inspector
        lines_all, tags_all, rects_all = render_3d_frame(
            run,
            width=120,
            height=32,
            selected_id="B",
            hovered_id="B",
            color_mode="lane",
            tangent_mode="all",
        )
        body_all = "\n".join(lines_all[2:-2])
        self.assertIn("TANGENT", body_all)
        self.assertIn("Edge Sync", body_all)

        # Dim mode applies muted tangent_dim card/edge styles & HUD indicator
        lines_dim, tags_dim, _ = render_3d_frame(
            run,
            width=120,
            height=32,
            selected_id="ABA",
            color_mode="lane",
            tangent_mode="dim",
        )
        self.assertIn("TANGENTS:DIM", lines_dim[0])
        flat_dim = {t for row in tags_dim for t in row if t}
        self.assertTrue(any(t.startswith("card_hdr_tangent_dim") for t in flat_dim) or "tangent_edge_dim" in flat_dim)

        # Hide mode removes non-focal tangent cards and displays MAIN-ONLY chip
        lines_hide, _, rects_hide = render_3d_frame(
            run,
            width=120,
            height=32,
            selected_id="ABA",
            color_mode="lane",
            tangent_mode="hide",
        )
        self.assertIn("MAIN-ONLY", lines_hide[0])
        hidden_body_nids = {nid for r, nid in rects_hide.items() if r[1] >= 2}
        self.assertNotIn("B", hidden_body_nids)
        self.assertLessEqual(len(rects_hide), len(rects_all))

    def test_hover_zero_layout_shift_and_single_width_glyphs(self) -> None:
        run = make_demo_run(31)
        base_lines, _, base_rects = render_3d_frame(
            run, width=120, height=32, selected_id="AB", hovered_id=""
        )
        base_body_rects = {r: nid for r, nid in base_rects.items() if r[1] >= 2}
        self.assertGreater(len(base_body_rects), 0)
        for line in base_lines:
            for ch in line:
                self.assertNotIn(
                    unicodedata.east_asian_width(ch),
                    ("W", "F"),
                    f"Wide glyph {ch!r} U+{ord(ch):04X} breaks terminal cell alignment",
                )

        insp_heights: set[int] = set()
        for nid in base_body_rects.values():
            hover_lines, _, hover_rects = render_3d_frame(
                run, width=120, height=32, selected_id="AB", hovered_id=nid
            )
            hover_body_rects = {r: n for r, n in hover_rects.items() if r[1] >= 2}
            self.assertEqual(
                hover_body_rects,
                base_body_rects,
                f"Hovering {nid} shifted body card layout",
            )
            for line in hover_lines:
                for ch in line:
                    self.assertNotIn(
                        unicodedata.east_asian_width(ch),
                        ("W", "F"),
                        f"Wide glyph {ch!r} U+{ord(ch):04X} while hovering {nid}",
                    )
            spec = _build_inspector_spec(nid, run["nodes"], width=120, height=32)
            self.assertIsNotNone(spec)
            assert spec is not None
            insp_heights.add(spec[3])
        self.assertEqual(len(insp_heights), 1)


if __name__ == "__main__":
    unittest.main()
