"""Tests for Divergence Semantic Zoom TUI layout, 128-node scaling, and hit testing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mogmux.divergence import child_node_id
from mogmux.divergence_zoom import (
    build_card_grid_layout,
    build_tree_rows,
    hit_test,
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


if __name__ == "__main__":
    unittest.main()
