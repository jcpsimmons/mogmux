"""Tests for Divergence Semantic Zoom TUI layout, 128-node scaling, and hit testing."""

from __future__ import annotations

import os
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from panemog.divergence import child_node_id
from panemog.divergence_3d import make_demo_run, render_3d_frame
from panemog.divergence_zoom import (
    MacOSMiddleButtonTracker,
    ZoomController,
    _clear_active_3d_sentinel,
    _write_active_3d_sentinel,
    build_card_grid_layout,
    build_tree_rows,
    format_positioned_frame,
    hit_test,
    is_diverge_3d_active,
    parse_input_events,
    render_zoom_frame_lines,
)


def _make_tree_run(target_nodes: int = 128) -> dict:
    nodes: dict[str, dict] = {
        "root": {
            "node_id": "root",
            "parent_id": None,
            "title": "Root node",
            "agent": "agy",
            "status": "split",
            "turn_count": 1,
            "snippet": "Initial divergence point",
            "pane_id": "",
            "tab_name": "live-1",
            "tab_index": 1,
        }
    }
    frontier = ["root"]
    while len(nodes) < target_nodes and frontier:
        pid = frontier.pop(0)
        for slot in ("A", "B"):
            if len(nodes) >= target_nodes:
                break
            cid = child_node_id(pid, slot)
            is_pruned = (len(nodes) % 7 == 0)
            nodes[cid] = {
                "node_id": cid,
                "parent_id": pid,
                "choice_slot": slot,
                "title": f"Path {cid}",
                "agent": "agy",
                "status": "pruned" if is_pruned else "active",
                "turn_count": len(cid),
                "snippet": f"Exploring option {cid} cleanly",
                "pane_id": "" if is_pruned else f"terminal_{len(nodes)}",
                "tab_name": f"live-{1 + (len(nodes) // 6)}",
                "tab_index": 1 + (len(nodes) // 6),
                "prune_reason": "user_pruned" if is_pruned else "",
            }
            if not is_pruned:
                frontier.append(cid)
    return {
        "run_id": "run-128",
        "session": "diverge",
        "mode": "idea",
        "max_branches": 128,
        "nodes": nodes,
    }


class DivergenceZoomTests(unittest.TestCase):
    def test_build_tree_rows_128_nodes_collapse_and_filter(self) -> None:
        run = _make_tree_run(128)
        rows = build_tree_rows(run, show_pruned=True)
        self.assertEqual(len(rows), 128)
        self.assertEqual(rows[0]["node_id"], "root")

        no_pruned = build_tree_rows(run, show_pruned=False)
        self.assertTrue(all(r["status"] != "pruned" for r in no_pruned))
        self.assertLess(len(no_pruned), len(rows))

        folded = build_tree_rows(run, collapsed={"A"})
        self.assertLess(len(folded), len(rows))
        self.assertTrue(any(r["node_id"] == "A" and r["fold_marker"] == "+" for r in folded))
        self.assertFalse(any(r["node_id"].startswith("AA") for r in folded))

        filtered = build_tree_rows(run, filter_query="AB")
        self.assertTrue(any(r["node_id"] == "AB" for r in filtered))
        self.assertEqual(filtered[0]["node_id"], "root")

    def test_card_grid_and_hit_testing(self) -> None:
        run = _make_tree_run(24)
        lines_l1, rects_l1 = render_zoom_frame_lines(
            run, level=1, width=120, height=32, selected_id="A"
        )
        self.assertEqual(len(lines_l1), 32)
        self.assertIn("L1: CARD GRID", lines_l1[0])
        self.assertGreater(len(rects_l1), 0)

        rect, nid = next(iter(rects_l1.items()))
        self.assertEqual(hit_test(rects_l1, rect[0] + 1, rect[1] + 1), nid)
        self.assertIsNone(hit_test(rects_l1, 0, 0))

        lines_l2, rects_l2 = render_zoom_frame_lines(
            run, level=2, width=120, height=32, selected_id="B"
        )
        self.assertEqual(len(lines_l2), 32)
        self.assertIn("L2: DECISION TREE", lines_l2[0])
        self.assertGreater(len(rects_l2), 0)

        layout = build_card_grid_layout(list(run["nodes"].values())[:10], 150, 36)
        self.assertEqual(layout["cols"], 4)

    def test_parse_input_events_sgr_mouse_and_split_escape_chunks(self) -> None:
        raw = b"\x1b[<64;12;6M\x1b[<65;12;6M\x1b[<0;15;8M\x1b[<32;20;9M\x1b[<0;20;9m\x1b[<33;18;7M\x1b[ARq"
        evs, rem = parse_input_events(raw)
        self.assertEqual(rem, b"")
        self.assertEqual(len(evs), 9)
        self.assertEqual(evs[0], {"type": "mouse", "cb": 64, "col": 11, "row": 5, "release": False})
        self.assertEqual(evs[1]["cb"], 65)
        self.assertEqual(evs[4], {"type": "mouse", "cb": 0, "col": 19, "row": 8, "release": True})
        self.assertEqual(evs[5]["cb"], 33)
        self.assertEqual(evs[6], {"type": "key", "key": "UP"})
        self.assertEqual(evs[7], {"type": "key", "key": "R"})
        self.assertEqual(evs[8], {"type": "key", "key": "q"})

        # Partial escape buffered across chunks reconstructs cleanly
        evs1, rem1 = parse_input_events(b"\x1b[<65;10")
        self.assertEqual(evs1, [])
        self.assertEqual(rem1, b"\x1b[<65;10")
        evs2, rem2 = parse_input_events(rem1 + b";4M")
        self.assertEqual(rem2, b"")
        self.assertEqual(evs2, [{"type": "mouse", "cb": 65, "col": 9, "row": 3, "release": False}])

    def test_zoom_controller_wheel_drag_click_pan_and_reset(self) -> None:
        run = make_demo_run(24)
        _, _, rects = render_3d_frame(run, width=100, height=28)
        target_rect, target_nid = next(iter(rects.items()))
        tx, ty = target_rect[0], target_rect[1]

        ctrl = ZoomController(initial_level=3)
        ordered = ctrl.ordered_ids(run)
        ctrl.ensure_selected(ordered)

        # Continuous Wheel Up (64) and Wheel Down (65) always zoom in/out cleanly
        d0 = ctrl.cam.cam_dist
        for _ in range(5):
            ctrl.handle_event({"type": "mouse", "cb": 64, "col": 20, "row": 10, "release": False}, run, rects, ordered, 28)
        self.assertLess(ctrl.cam.cam_dist, d0)
        for _ in range(10):
            ctrl.handle_event({"type": "mouse", "cb": 65, "col": 20, "row": 10, "release": False}, run, rects, ordered, 28)
        self.assertGreater(ctrl.cam.cam_dist, d0)

        # Drag starting on a node rotates camera instead of opening the node
        yaw0 = ctrl.cam.yaw
        self.assertEqual(
            ctrl.handle_event({"type": "mouse", "cb": 0, "col": tx, "row": ty, "release": False}, run, rects, ordered, 28, now=1.0),
            "",
        )
        ctrl.handle_event({"type": "mouse", "cb": 32, "col": tx + 8, "row": ty + 2, "release": False}, run, rects, ordered, 28, now=1.1)
        act_after_drag = ctrl.handle_event({"type": "mouse", "cb": 0, "col": tx + 8, "row": ty + 2, "release": True}, run, rects, ordered, 28, now=1.2)
        self.assertEqual(act_after_drag, "")
        self.assertNotAlmostEqual(ctrl.cam.yaw, yaw0, places=3)

        # Clean left click on a node clicks into ("dive") that exact node
        self.assertEqual(
            ctrl.handle_event({"type": "mouse", "cb": 0, "col": tx, "row": ty, "release": False}, run, rects, ordered, 28, now=2.0),
            "",
        )
        act_click = ctrl.handle_event({"type": "mouse", "cb": 0, "col": tx, "row": ty, "release": True}, run, rects, ordered, 28, now=2.05)
        self.assertEqual(act_click, "dive")
        self.assertEqual(ctrl.selected_id, target_nid)

        # Middle mouse drag (Button 3, Cb=33) pans smoothly even if Down event was omitted
        ctrl.handle_event({"type": "mouse", "cb": 33, "col": 30, "row": 12, "release": False}, run, rects, ordered, 28, now=3.0)
        ctrl.handle_event({"type": "mouse", "cb": 33, "col": 38, "row": 15, "release": False}, run, rects, ordered, 28, now=3.05)
        ctrl.handle_event({"type": "mouse", "cb": 1, "col": 38, "row": 15, "release": True}, run, rects, ordered, 28, now=3.1)
        self.assertNotEqual(ctrl.cam.pan_tuple, (0.0, 0.0, 0.0))

        # Option/Alt+Left drag (Cb=40) and Right-drag (Cb=34) also pan cleanly
        ctrl.handle_event({"type": "key", "key": "R"}, run, rects, ordered, 28, now=3.5)
        ctrl.handle_event({"type": "mouse", "cb": 40, "col": 10, "row": 10, "release": False}, run, rects, ordered, 28, now=3.6)
        ctrl.handle_event({"type": "mouse", "cb": 40, "col": 16, "row": 13, "release": False}, run, rects, ordered, 28, now=3.65)
        self.assertNotEqual(ctrl.cam.pan_tuple, (0.0, 0.0, 0.0))

        ctrl.handle_event({"type": "key", "key": "R"}, run, rects, ordered, 28, now=3.7)
        ctrl.handle_event({"type": "mouse", "cb": 34, "col": 20, "row": 10, "release": False}, run, rects, ordered, 28, now=3.8)
        ctrl.handle_event({"type": "mouse", "cb": 34, "col": 28, "row": 14, "release": False}, run, rects, ordered, 28, now=3.85)
        self.assertNotEqual(ctrl.cam.pan_tuple, (0.0, 0.0, 0.0))

        # R resets full 3D camera (yaw, pitch, cam_dist, and pan)
        ctrl.handle_event({"type": "key", "key": "R"}, run, rects, ordered, 28, now=4.0)
        self.assertEqual(ctrl.cam.pan_tuple, (0.0, 0.0, 0.0))
        self.assertEqual((ctrl.cam.yaw, ctrl.cam.pitch, ctrl.cam.cam_dist), (0.55, 0.32, 13.8))

    def test_macos_middle_button_tracker_and_sentinel(self) -> None:
        samples = iter([
            (False, 0.0, 0.0),
            (True, 100.0, 200.0),   # Press anchors at (100, 200) -> zero delta
            (True, 118.0, 236.0),   # +18px X / 9 = +2.0 cols, +36px Y / 18 = +2.0 rows
            (False, 0.0, 0.0),      # Release clears anchor
            (True, 300.0, 400.0),   # Second press re-anchors -> zero delta
        ])
        tracker = MacOSMiddleButtonTracker(reader=lambda: next(samples))
        self.assertEqual(tracker.poll(), (False, 0.0, 0.0))
        self.assertEqual(tracker.poll(), (True, 0.0, 0.0))
        held, dx, dy = tracker.poll()
        self.assertTrue(held)
        self.assertAlmostEqual(dx, 2.0, places=5)
        self.assertAlmostEqual(dy, 2.0, places=5)
        self.assertEqual(tracker.poll(), (False, 0.0, 0.0))
        self.assertEqual(tracker.poll(), (True, 0.0, 0.0))

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}):
                self.assertFalse(is_diverge_3d_active())
                _write_active_3d_sentinel()
                self.assertTrue(is_diverge_3d_active())
                _clear_active_3d_sentinel()
                self.assertFalse(is_diverge_3d_active())
                # Dead PID returns False
                from panemog.divergence_zoom import active_3d_sentinel_path
                active_3d_sentinel_path().write_text("99999999\n", encoding="utf-8")
                self.assertFalse(is_diverge_3d_active())

    def test_hover_motion_f_frame_and_orbit_inertia(self) -> None:
        run = make_demo_run(24)
        _, _, rects = render_3d_frame(run, width=100, height=28, selected_id="A")
        body_rect, target_nid = next((r, nid) for r, nid in rects.items() if r[1] >= 2)
        cx, cy = body_rect[0], body_rect[1]

        ctrl = ZoomController(initial_level=3)
        ordered = ctrl.ordered_ids(run)
        ctrl.ensure_selected(ordered)
        yaw0 = ctrl.cam.yaw

        # Hover motion (SGR 1003h Cb=35) updates hovered_id without orbiting camera
        act_hov = ctrl.handle_event(
            {"type": "mouse", "cb": 35, "col": cx, "row": cy, "release": False},
            run,
            rects,
            ordered,
            28,
            now=1.0,
        )
        self.assertEqual(act_hov, "")
        self.assertEqual(ctrl.hovered_id, target_nid)
        self.assertEqual(ctrl.cam.yaw, yaw0)

        # Pressing F triggers fly-to onto hovered/selected node
        ctrl.handle_event({"type": "key", "key": "f"}, run, rects, ordered, 28, now=1.2)
        self.assertIsNotNone(ctrl.cam.fly_goal)
        self.assertEqual(ctrl.selected_id, target_nid)
        for _ in range(50):
            ctrl.cam.step(0.03)
        self.assertIsNone(ctrl.cam.fly_goal)

        # Pressing t cycles tangent_mode (all -> dim -> hide -> all); m toggles color_mode
        self.assertEqual(ctrl.tangent_mode, "all")
        ctrl.handle_event({"type": "key", "key": "t"}, run, rects, ordered, 28, now=2.10)
        self.assertEqual(ctrl.tangent_mode, "dim")
        ctrl.handle_event({"type": "key", "key": "T"}, run, rects, ordered, 28, now=2.11)
        self.assertEqual(ctrl.tangent_mode, "hide")
        ctrl.handle_event({"type": "key", "key": "t"}, run, rects, ordered, 28, now=2.12)
        self.assertEqual(ctrl.tangent_mode, "all")

        self.assertEqual(ctrl.color_mode, "auto")
        ctrl.handle_event({"type": "key", "key": "m"}, run, rects, ordered, 28, now=2.13)
        self.assertEqual(ctrl.color_mode, "status")
        ctrl.handle_event({"type": "key", "key": "M"}, run, rects, ordered, 28, now=2.14)
        self.assertEqual(ctrl.color_mode, "lane")

        # Default renderer is ASCII/ANSI; pressing v toggles render_mode between ansi and hd
        self.assertEqual(ZoomController(initial_level=3).render_mode, "ansi")
        ctrl_v = ZoomController(initial_level=3, render_mode="hd")
        self.assertEqual(ctrl_v.render_mode, "hd")
        ctrl_v.handle_event({"type": "key", "key": "v"}, run, rects, ordered, 28, now=2.15)
        self.assertEqual(ctrl_v.render_mode, "ansi")
        ctrl_v.handle_event({"type": "key", "key": "V"}, run, rects, ordered, 28, now=2.18)
        self.assertEqual(ctrl_v.render_mode, "hd")

        # Pressing i toggles the right-side Inspector card in Level 3
        self.assertTrue(ctrl.show_inspector)
        ctrl.handle_event({"type": "key", "key": "i"}, run, rects, ordered, 28, now=2.2)
        self.assertFalse(ctrl.show_inspector)
        ctrl.handle_event({"type": "key", "key": "I"}, run, rects, ordered, 28, now=2.3)
        self.assertTrue(ctrl.show_inspector)

        # Releasing an orbit drag seeds smooth inertia
        ctrl.handle_event({"type": "mouse", "cb": 0, "col": 10, "row": 10, "release": False}, run, rects, ordered, 28, now=2.0)
        ctrl.handle_event({"type": "mouse", "cb": 32, "col": 18, "row": 12, "release": False}, run, rects, ordered, 28, now=2.05)
        ctrl.handle_event({"type": "mouse", "cb": 0, "col": 18, "row": 12, "release": True}, run, rects, ordered, 28, now=2.1)
        self.assertNotEqual(ctrl.cam.vel_yaw, 0.0)

        # Pressing K (all levels) or k (Level 3) triggers emergency stop_run killswitch
        self.assertEqual(
            ctrl.handle_event({"type": "key", "key": "k"}, run, rects, ordered, 28, now=2.4),
            "stop_run",
        )
        ctrl.level = 2
        self.assertEqual(
            ctrl.handle_event({"type": "key", "key": "K"}, run, rects, ordered, 28, now=2.5),
            "stop_run",
        )

    def test_positioned_frame_no_autowrap_and_resize_clear(self) -> None:
        frame = format_positioned_frame(["row1", "row2"], clear_screen=False)
        self.assertTrue(frame.startswith("\x1b[?2026h\x1b[?7l"))
        self.assertTrue(frame.endswith("\x1b[?2026l"))
        self.assertIn("\x1b[1;1H\x1b[0m\x1b[2Krow1\x1b[0m", frame)
        self.assertIn("\x1b[2;1H\x1b[0m\x1b[2Krow2\x1b[0m", frame)
        self.assertNotIn("\r\n", frame)
        self.assertNotIn("\x1b[2J", frame)
        self.assertNotIn("row1\x1b[K", frame)
        self.assertNotIn("row2\x1b[K", frame)

        cleared = format_positioned_frame(["row1"], clear_screen=True)
        self.assertIn("\x1b[2J", cleared)
        self.assertIn("\x1b[1;1H\x1b[0m\x1b[2Krow1\x1b[0m", cleared)

        run = _make_tree_run(16)
        for lvl in (1, 2):
            lines, _ = render_zoom_frame_lines(run, level=lvl, width=100, height=28, selected_id="A")
            for line in lines:
                for ch in line:
                    self.assertNotIn(
                        unicodedata.east_asian_width(ch),
                        ("W", "F"),
                        f"Wide glyph {ch!r} U+{ord(ch):04X} in L{lvl}",
                    )

    def test_steer_inline_and_two_step_merge_controller(self) -> None:
        run = make_demo_run(12)
        run["nodes"]["A"]["pending_split"] = {
            "question": "Pick engine?",
            "A": {"title": "Old A", "prompt": "A1"},
            "B": {"title": "Old B", "prompt": "B1"},
        }
        _, _, rects = render_3d_frame(run, width=100, height=28, selected_id="A")
        ctrl = ZoomController(initial_level=3)
        ordered = ctrl.ordered_ids(run)
        ctrl.selected_id = "A"

        # 1) Pressing 's' enters steer_mode for Path A -> ENTER switches to Path B -> appends -> ENTER returns steer_save
        self.assertEqual(ctrl.handle_event({"type": "key", "key": "s"}, run, rects, ordered, 28), "")
        self.assertEqual(ctrl.steer_mode, "a")
        self.assertEqual(ctrl.steer_buf, "A1")
        ctrl.handle_event({"type": "key", "key": "!"}, run, rects, ordered, 28)
        ctrl.handle_event({"type": "key", "key": "ENTER"}, run, rects, ordered, 28)
        self.assertEqual(ctrl.steer_mode, "b")
        self.assertEqual(ctrl.steer_prompt_a, "A1!")
        self.assertEqual(ctrl.steer_buf, "B1")
        ctrl.handle_event({"type": "key", "key": "?"}, run, rects, ordered, 28)
        act_save = ctrl.handle_event({"type": "key", "key": "ENTER"}, run, rects, ordered, 28)
        self.assertEqual(act_save, "steer_save")
        self.assertEqual(ctrl.steer_prompt_b, "B1?")
        self.assertEqual(ctrl.steer_mode, "")

        # 2) Two-step merge: press 'b' on A -> select B -> press 'b' -> returns "merge"
        self.assertEqual(ctrl.handle_event({"type": "key", "key": "b"}, run, rects, ordered, 28), "")
        self.assertEqual(ctrl.merge_anchor_id, "A")
        ctrl.selected_id = "B"
        act_merge = ctrl.handle_event({"type": "key", "key": "b"}, run, rects, ordered, 28)
        self.assertEqual(act_merge, "merge")
        self.assertEqual(ctrl.merge_pair, ("A", "B"))
        self.assertEqual(ctrl.merge_anchor_id, "")

        # Pressing 'b' on anchor and then ESC cancels cleanly
        ctrl.selected_id = "A"
        ctrl.handle_event({"type": "key", "key": "b"}, run, rects, ordered, 28)
        self.assertEqual(ctrl.merge_anchor_id, "A")
        self.assertEqual(ctrl.handle_event({"type": "key", "key": "ESC"}, run, rects, ordered, 28), "")
        self.assertEqual(ctrl.merge_anchor_id, "")


if __name__ == "__main__":
    unittest.main()
