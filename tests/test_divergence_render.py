"""Tests for Divergence ANSI, Murphy Terminal SVG, and pure-Python PNG tree rendering."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from panemog.cartridge import PNG_SIGNATURE, decode_png_rgba
from panemog.divergence import child_node_id
from panemog.divergence_render import (
    compute_tree_layout,
    render_and_save_run,
    render_tree_ansi,
    render_tree_png,
    render_tree_svg,
)


def _sample_finished_run(count: int = 12) -> dict:
    nodes: dict[str, dict] = {
        "root": {
            "node_id": "root",
            "parent_id": None,
            "title": "Architecture split",
            "agent": "claude",
            "status": "split",
            "turn_count": 2,
        }
    }
    frontier = ["root"]
    while len(nodes) < count and frontier:
        pid = frontier.pop(0)
        for slot in ("A", "B"):
            if len(nodes) >= count:
                break
            cid = child_node_id(pid, slot)
            status = "pruned" if cid in ("A", "BA") else "active"
            nodes[cid] = {
                "node_id": cid,
                "parent_id": pid,
                "title": f"Choice {cid}",
                "agent": "claude",
                "status": status,
                "turn_count": len(cid),
                "prune_reason": "dead_end" if status == "pruned" else "",
            }
            if status != "pruned":
                frontier.append(cid)
    winner = "BB" if "BB" in nodes else sorted(nodes)[-1]
    nodes[winner]["status"] = "crowned"
    return {
        "run_id": "run-render-1",
        "session": "diverge",
        "mode": "idea",
        "created_at": 100.0,
        "ended_at": 240.0,
        "crowned_node_id": winner,
        "nodes": nodes,
    }


class DivergenceRenderTests(unittest.TestCase):
    def test_layout_has_no_overlapping_cards_even_at_64_nodes(self) -> None:
        run = _sample_finished_run(64)
        layout = compute_tree_layout(run)
        cw = layout["card_w"]
        ch = layout["card_h"]
        boxes = [(x, y, x + cw, y + ch) for x, y in layout["positions"].values()]
        for i in range(len(boxes)):
            x1, y1, x2, y2 = boxes[i]
            for j in range(i + 1, len(boxes)):
                ax1, ay1, ax2, ay2 = boxes[j]
                overlap = (x1 < ax2 and x2 > ax1) and (y1 < ay2 and y2 > ay1)
                self.assertFalse(overlap, f"Overlapping cards at index {i} and {j}")

    def test_ansi_svg_and_png_outputs(self) -> None:
        run = _sample_finished_run(10)
        ansi = render_tree_ansi(run, color=False)
        self.assertIn("DIVERGENCE TRAVERSAL MAP", ansi)
        self.assertIn("★ [BB]", ansi)
        self.assertIn("✕ [A]", ansi)

        svg = render_tree_svg(run)
        root_el = ET.fromstring(svg)
        self.assertTrue(root_el.tag.endswith("svg"))
        self.assertIn("#F5C542", svg)
        self.assertIn("DIVERGENCE TRAVERSAL TREE", svg)

        png_bytes = render_tree_png(run)
        self.assertTrue(png_bytes.startswith(PNG_SIGNATURE))
        pw, ph, rgba = decode_png_rgba(png_bytes)
        self.assertGreater(pw, 500)
        self.assertGreater(ph, 200)
        self.assertEqual(len(rgba), pw * ph * 4)

    def test_render_and_save_run_writes_artifacts(self) -> None:
        run = _sample_finished_run(8)
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_DIVERGENCE_DIR": tmp, "PANEMOG_NO_OPEN": "1"}):
                res = render_and_save_run(run, fmt="all", open_png=False, color=False)
                self.assertTrue(Path(res["svg_path"]).is_file())
                self.assertTrue(Path(res["png_path"]).is_file())
                self.assertIn("WIN", res["ansi"].upper())


if __name__ == "__main__":
    unittest.main()
