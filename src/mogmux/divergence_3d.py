"""Pure-Python 3D Braille Holographic Decision Tree renderer for Divergence mode."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from mogmux.divergence import children_of, lineage_path, live_pane_nodes, node_depth

# Unicode Braille dot bitmask per (dx in {0,1}, dy in {0,1,2,3}):
# (0,0)=0x01  (0,1)=0x02  (0,2)=0x04  (0,3)=0x40
# (1,0)=0x08  (1,1)=0x10  (1,2)=0x20  (1,3)=0x80
_BRAILLE_BITS: tuple[tuple[int, int], ...] = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)

_COLOR_PRIORITY: dict[str, int] = {
    "": 0,
    "grid": 1,
    "red": 2,
    "split": 3,
    "magenta": 4,
    "green": 5,
    "amber": 6,
    "cyan": 7,
    "gold": 8,
    "hud": 9,
}

_ANSI_RGB: dict[str, tuple[int, int, int]] = {
    "gold": (245, 197, 66),
    "cyan": (0, 255, 245),
    "green": (56, 242, 184),
    "split": (76, 184, 142),
    "amber": (255, 184, 77),
    "magenta": (183, 140, 255),
    "red": (217, 75, 90),
    "grid": (26, 68, 46),
    "hud": (160, 224, 196),
}


@dataclass
class Camera3D:
    """Interactive 3D Blender-style orbit + pan + exponential zoom camera state."""

    yaw: float = 0.55
    pitch: float = 0.32
    cam_dist: float = 9.8
    pan_x: float = 0.0
    pan_y: float = 0.0
    pan_z: float = 0.0

    def reset(self) -> None:
        self.yaw = 0.55
        self.pitch = 0.32
        self.cam_dist = 9.8
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.pan_z = 0.0

    def orbit(self, dx: float, dy: float) -> None:
        self.yaw = (self.yaw + dx * 0.045) % math.tau
        self.pitch = max(-1.48, min(1.48, self.pitch + dy * 0.035))

    def zoom_in(self, steps: int = 1) -> None:
        self.cam_dist = max(2.2, self.cam_dist * (0.88 ** max(1, steps)))

    def zoom_out(self, steps: int = 1) -> None:
        self.cam_dist = min(28.0, self.cam_dist / (0.88 ** max(1, steps)))

    def pan(self, dx: float, dy: float) -> None:
        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        right = (cy, 0.0, -sy)
        down = (-sy * sp, cp, -cy * sp)
        step_x = self.cam_dist * 0.018 * dx
        step_y = self.cam_dist * 0.036 * dy
        self.pan_x -= right[0] * step_x + down[0] * step_y
        self.pan_y -= right[1] * step_x + down[1] * step_y
        self.pan_z -= right[2] * step_x + down[2] * step_y

    @property
    def pan_tuple(self) -> tuple[float, float, float]:
        return (self.pan_x, self.pan_y, self.pan_z)

_GLYPHS: dict[str, str] = {
    "active": "●",
    "waiting_split": "⚡",
    "paused": "⏸",
    "split": "◆",
    "pruned": "✕",
    "crowned": "★",
}


class BrailleCanvas:
    """High-density Unicode Braille sub-pixel framebuffer with per-cell color tags."""

    def __init__(self, width_cols: int, height_rows: int) -> None:
        self.cols = max(1, int(width_cols))
        self.rows = max(1, int(height_rows))
        self.px_w = self.cols * 2
        self.px_h = self.rows * 4
        self._bits: list[list[int]] = [[0] * self.cols for _ in range(self.rows)]
        self._tags: list[list[str]] = [[""] * self.cols for _ in range(self.rows)]

    def set_pixel(self, px: int, py: int, tag: str = "green") -> None:
        if px < 0 or py < 0 or px >= self.px_w or py >= self.px_h:
            return
        cx = px // 2
        cy = py // 4
        self._bits[cy][cx] |= _BRAILLE_BITS[py % 4][px % 2]
        prev = self._tags[cy][cx]
        if _COLOR_PRIORITY.get(tag, 0) >= _COLOR_PRIORITY.get(prev, 0):
            self._tags[cy][cx] = tag

    def draw_line(self, x0: int, y0: int, x1: int, y1: int, tag: str = "green") -> None:
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        x, y = x0, y0
        steps = 0
        limit = dx + dy + 4
        while steps <= limit:
            self.set_pixel(x, y, tag)
            if x == x1 and y == y1:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x += sx
            if e2 < dx:
                err += dx
                y += sy
            steps += 1

    def to_rows(self) -> tuple[list[list[str]], list[list[str]]]:
        chars = [
            [chr(0x2800 + bits) if bits else " " for bits in row_bits]
            for row_bits in self._bits
        ]
        tags = [list(row_tags) for row_tags in self._tags]
        return chars, tags


def compute_3d_tree_coords(run: Mapping[str, Any]) -> dict[str, tuple[float, float, float]]:
    """Assign balanced 3D constellation coordinates ``(x, y, z)`` for up to 128 nodes."""
    nodes = run.get("nodes") or {}
    if "root" not in nodes:
        return {}

    coords: dict[str, tuple[float, float, float]] = {"root": (0.0, -2.4, 0.0)}
    seen: set[str] = {"root"}

    def _walk(pid: str, px: float, py: float, pz: float, depth: int) -> None:
        kids = [c for c in children_of(nodes, pid) if c in nodes]
        if not kids:
            return
        spread = max(0.38, 2.6 * (0.66 ** depth))
        twist = 0.42 * depth
        if depth % 2 == 0:
            dx_base, dz_base = math.cos(twist) * spread, math.sin(twist) * spread
        else:
            dx_base, dz_base = -math.sin(twist) * spread, math.cos(twist) * spread

        for idx, cid in enumerate(kids):
            if cid in seen:
                continue
            seen.add(cid)
            slot = str(nodes[cid].get("choice_slot") or ("A" if idx == 0 else "B")).upper()
            sign = -1.0 if slot == "A" or idx == 0 else 1.0
            nx = px + sign * dx_base
            ny = py + 1.15
            nz = pz + sign * dz_base
            coords[cid] = (nx, ny, nz)
            _walk(cid, nx, ny, nz, depth + 1)

    _walk("root", 0.0, -2.4, 0.0, 0)
    # Include any orphan nodes deterministically below root.
    orphan_idx = 0
    for nid in sorted(nodes):
        if nid not in coords:
            angle = orphan_idx * 1.1
            coords[nid] = (math.cos(angle) * 2.0, -2.4 + 1.15 * node_depth(nid), math.sin(angle) * 2.0)
            orphan_idx += 1
    return coords


def project_3d_point(
    x: float,
    y: float,
    z: float,
    *,
    yaw: float = 0.55,
    pitch: float = 0.32,
    cam_dist: float = 9.8,
    target: tuple[float, float, float] = (0.0, 0.0, 0.0),
    width: int = 100,
    height: int = 30,
) -> tuple[float, float, float] | None:
    """Project a 3D world point into continuous terminal cell ``(col_f, row_f, z_cam)``."""
    tx = x - target[0]
    ty = y - target[1]
    tz = z - target[2]

    cy, sy = math.cos(yaw), math.sin(yaw)
    x1 = tx * cy - tz * sy
    z1 = tx * sy + tz * cy

    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = ty * cp - z1 * sp
    z2 = ty * sp + z1 * cp

    z_cam = z2 + cam_dist
    if z_cam <= 0.6:
        return None

    fov_scale = min(width * 0.52, height * 1.05) * 1.25
    aspect = 2.0  # terminal character cells are roughly 2x taller than wide
    col_f = width * 0.5 + (x1 * fov_scale * aspect * 0.55) / z_cam
    row_f = height * 0.46 + (y2 * fov_scale * 0.55) / z_cam
    return (col_f, row_f, z_cam)


def _edge_tag(
    pid: str,
    cid: str,
    child_status: str,
    winning_spine: set[str],
    selected_spine: set[str],
) -> str:
    if pid in winning_spine and cid in winning_spine:
        return "gold"
    if child_status == "pruned":
        return "red"
    if pid in selected_spine and cid in selected_spine:
        return "cyan"
    if child_status == "waiting_split":
        return "amber"
    if child_status == "paused":
        return "magenta"
    if child_status == "active":
        return "green"
    return "split"


def _node_matches_filter(node: Mapping[str, Any], query: str) -> bool:
    if not query.strip():
        return True
    q = query.strip().lower()
    hay = " ".join(
        [
            str(node.get("node_id") or ""),
            str(node.get("title") or ""),
            str(node.get("snippet") or ""),
            str(node.get("question") or ""),
        ]
    ).lower()
    return q in hay


def _stamp_chip(
    char_grid: list[list[str]],
    tag_grid: list[list[str]],
    col: int,
    row: int,
    text: str,
    tag: str,
    *,
    width: int,
    min_row: int = 1,
    max_row: int = 999,
) -> tuple[int, int, int, int] | None:
    if row < min_row or row > max_row or not text:
        return None
    start_x = max(0, min(width - len(text), col - len(text) // 2))
    drawn_end = start_x
    for i, ch in enumerate(text):
        px = start_x + i
        if 0 <= px < width:
            char_grid[row][px] = ch
            tag_grid[row][px] = tag
            drawn_end = px + 1
    if drawn_end <= start_x:
        return None
    return (start_x, row, drawn_end - start_x, 1)


def render_3d_frame(
    run: Mapping[str, Any],
    *,
    width: int = 100,
    height: int = 30,
    yaw: float = 0.55,
    pitch: float = 0.32,
    cam_dist: float = 9.8,
    pan: tuple[float, float, float] = (0.0, 0.0, 0.0),
    selected_id: str = "",
    show_pruned: bool = True,
    auto_orbit: bool = False,
    filter_query: str = "",
    status_banner: str = "",
) -> tuple[list[str], list[list[str]], dict[tuple[int, int, int, int], str]]:
    """Render an interactive 3D Braille wireframe + floating chip frame and hit rects."""
    w = max(48, int(width))
    h = max(14, int(height))
    nodes = run.get("nodes") or {}
    coords = compute_3d_tree_coords(run)

    crowned_id = str(run.get("crowned_node_id") or "")
    winning_spine = set(lineage_path(nodes, crowned_id)) if crowned_id and crowned_id in nodes else set()
    selected_spine = set(lineage_path(nodes, selected_id)) if selected_id and selected_id in nodes else set()

    if coords:
        ys = [c[1] for c in coords.values()]
        base_target = (0.0, (min(ys) + max(ys)) * 0.5, 0.0)
        floor_y = max(ys) + 0.85
    else:
        base_target = (0.0, 0.0, 0.0)
        floor_y = 2.0
    target = (base_target[0] + pan[0], base_target[1] + pan[1], base_target[2] + pan[2])

    canvas = BrailleCanvas(w, h)

    # Synthworld 3D perspective floor grid
    grid_vals = [-5.0, -2.5, 0.0, 2.5, 5.0]
    for gx in grid_vals:
        p0 = project_3d_point(gx, floor_y, -5.0, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        p1 = project_3d_point(gx, floor_y, 5.0, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        if p0 and p1:
            canvas.draw_line(int(p0[0] * 2), int(p0[1] * 4), int(p1[0] * 2), int(p1[1] * 4), "grid")
    for gz in grid_vals:
        p0 = project_3d_point(-5.0, floor_y, gz, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        p1 = project_3d_point(5.0, floor_y, gz, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        if p0 and p1:
            canvas.draw_line(int(p0[0] * 2), int(p0[1] * 4), int(p1[0] * 2), int(p1[1] * 4), "grid")

    projected: dict[str, tuple[float, float, float]] = {}
    for nid, (wx, wy, wz) in coords.items():
        node = nodes.get(nid) or {}
        if not show_pruned and str(node.get("status") or "") == "pruned":
            continue
        proj = project_3d_point(
            wx, wy, wz, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h
        )
        if proj is not None:
            projected[nid] = proj

    # Draw parent -> child edges in Braille
    for cid, node in nodes.items():
        pid = node.get("parent_id")
        if not pid or pid not in projected or cid not in projected:
            continue
        p0 = projected[pid]
        p1 = projected[cid]
        tag = _edge_tag(pid, cid, str(node.get("status") or "active"), winning_spine, selected_spine)
        canvas.draw_line(int(p0[0] * 2), int(p0[1] * 4), int(p1[0] * 2), int(p1[1] * 4), tag)

    char_grid, tag_grid = canvas.to_rows()
    hit_rects: dict[tuple[int, int, int, int], str] = {}

    # Sort back-to-front (largest z_cam first) so closer nodes draw on top and win hit testing
    sorted_nids = sorted(projected.keys(), key=lambda k: projected[k][2], reverse=True)
    for nid in sorted_nids:
        node = nodes.get(nid) or {}
        if filter_query.strip() and not _node_matches_filter(node, filter_query):
            continue
        col_f, row_f, z_cam = projected[nid]
        col_i = int(round(col_f))
        row_i = int(round(row_f))
        st = str(node.get("status") or "active")
        glyph = _GLYPHS.get(st, "●")
        raw_title = " ".join(str(node.get("title") or "").split())

        if nid == selected_id:
            short = raw_title[:18]
            label = f"╔{glyph}[{nid}] {short}╗" if short else f"╔{glyph}[{nid}]╗"
            tag = "gold" if (nid in winning_spine or st == "crowned") else "cyan"
        elif z_cam < 11.5:
            short = raw_title[:14]
            label = f"{glyph}[{nid}] {short}" if short else f"{glyph}[{nid}]"
            tag = (
                "gold"
                if nid in winning_spine or st == "crowned"
                else ("red" if st == "pruned" else ("amber" if st == "waiting_split" else ("magenta" if st == "paused" else "green")))
            )
        else:
            label = f"{glyph}[{nid}]"
            tag = "gold" if nid in winning_spine else ("red" if st == "pruned" else "split")

        rect = _stamp_chip(
            char_grid,
            tag_grid,
            col_i,
            row_i,
            label,
            tag,
            width=w,
            min_row=1,
            max_row=h - 3,
        )
        if rect is not None:
            hit_rects[rect] = nid

    # Top HUD + Bottom Info/Controls bar
    live_cnt = len(live_pane_nodes(run))
    orbit_flag = " AUTO-ORBIT" if auto_orbit else ""
    hud = (
        f" MOGMUX // DIVERGENCE [L3: 3D HOLOGRAM]{orbit_flag}  "
        f"yaw={math.degrees(yaw) % 360:03.0f}° pitch={math.degrees(pitch):+02.0f}° zoom={cam_dist:4.1f}  "
        f"live={live_cnt} total={len(nodes)}/{run.get('max_branches', 128)}"
    )
    if filter_query.strip():
        hud += f" /{filter_query.strip()}/"
    hud_padded = hud[:w].ljust(w)
    for x, ch in enumerate(hud_padded):
        char_grid[0][x] = ch
        tag_grid[0][x] = "cyan"

    sel_node = nodes.get(selected_id) if selected_id in nodes else None
    if status_banner.strip():
        info = f" {status_banner.strip()}"
        info_tag = "cyan"
    elif sel_node:
        snip = " ".join(str(sel_node.get("snippet") or sel_node.get("prompt") or "").split())
        info = f" SELECTED [{selected_id}] ({sel_node.get('status', 'active')}): {sel_node.get('title', '')}"
        if snip:
            info += f" — {snip}"
        info_tag = "gold" if sel_node.get("status") == "crowned" else "hud"
    else:
        info = " Drag to orbit · Button3/Shift+Drag to pan · Wheel to zoom · Click any node to open"
        info_tag = "hud"
    for x, ch in enumerate(info[:w].ljust(w)):
        char_grid[h - 2][x] = ch
        tag_grid[h - 2][x] = info_tag

    footer = (
        " [Drag] Orbit  [MMB/Shift+Drag] Pan  [Wheel/+-] Zoom  [Click Node] Open  "
        "[R] Reset  [o] Auto  [1/2/3] View  [q] Quit"
    )
    for x, ch in enumerate(footer[:w].ljust(w)):
        char_grid[h - 1][x] = ch
        tag_grid[h - 1][x] = "cyan"

    return ["".join(r) for r in char_grid], tag_grid, hit_rects


def format_ansi_frame(
    lines: list[str],
    tag_grid: list[list[str]],
    *,
    color: bool = True,
) -> str:
    """Convert ``(lines, tag_grid)`` into a 24-bit ANSI string cleanly."""
    if not color:
        return "\n".join(lines)
    out_lines: list[str] = []
    for row_chars, row_tags in zip(lines, tag_grid):
        parts: list[str] = []
        cur_tag = ""
        for ch, tag in zip(row_chars, row_tags):
            eff = tag if ch != " " else ""
            if eff != cur_tag:
                if cur_tag:
                    parts.append("\x1b[0m")
                if eff and eff in _ANSI_RGB:
                    r, g, b = _ANSI_RGB[eff]
                    parts.append(f"\x1b[38;2;{r};{g};{b}m")
                cur_tag = eff
            parts.append(ch)
        if cur_tag:
            parts.append("\x1b[0m")
        out_lines.append("".join(parts))
    return "\n".join(out_lines)


def render_3d_ansi(
    run: Mapping[str, Any],
    *,
    width: int = 100,
    height: int = 28,
    yaw: float = 0.55,
    pitch: float = 0.32,
    cam_dist: float = 9.8,
    pan: tuple[float, float, float] = (0.0, 0.0, 0.0),
    selected_id: str = "",
    show_pruned: bool = True,
    auto_orbit: bool = False,
    filter_query: str = "",
    status_banner: str = "",
    color: bool = True,
) -> str:
    """Render a single static 3D Braille Hologram frame (optionally 24-bit ANSI colored)."""
    if not selected_id and (run.get("nodes") or {}):
        selected_id = str(run.get("crowned_node_id") or "root")
    lines, tags, _ = render_3d_frame(
        run,
        width=width,
        height=height,
        yaw=yaw,
        pitch=pitch,
        cam_dist=cam_dist,
        pan=pan,
        selected_id=selected_id,
        show_pruned=show_pruned,
        auto_orbit=auto_orbit,
        filter_query=filter_query,
        status_banner=status_banner,
    )
    return format_ansi_frame(lines, tags, color=color)


def make_demo_run(node_count: int = 31) -> dict[str, Any]:
    """Generate a rich demo Divergence tree for ``mog diverge 3d --demo`` previews."""
    sample_titles = [
        "Root Architecture",
        "SQLite Local Cache",
        "Redis Edge Streams",
        "WAL Mode + FTS5",
        "LMDB Zero-Copy",
        "CRDT Delta Sync",
        "PubSub Fanout",
        "S3 Snapshot Tier",
        "BTree Page Pin",
        "DuckDB Parquet",
        "MsgPack Frames",
        "WebSocket Multiplex",
        "GRPC Bidirectional",
        "Bloom Filter Index",
        "Adaptive TTL",
        "Hybrid Vector Store",
    ]
    nodes: dict[str, dict[str, Any]] = {
        "root": {
            "node_id": "root",
            "parent_id": None,
            "choice_slot": None,
            "title": sample_titles[0],
            "status": "split",
            "agent": "agy",
            "turn_count": 1,
            "snippet": "Evaluate storage & replication topology for low latency.",
            "pane_id": "",
            "tab_name": "live-1",
            "tab_index": 1,
        }
    }
    frontier = ["root"]
    count = max(3, min(128, int(node_count)))
    while len(nodes) < count and frontier:
        pid = frontier.pop(0)
        for slot in ("A", "B"):
            if len(nodes) >= count:
                break
            cid = slot if pid == "root" else f"{pid}{slot}"
            idx = len(nodes)
            is_pruned = idx % 5 == 0 and cid not in ("A", "AB")
            is_wait = idx % 6 == 2
            is_pause = idx % 9 == 4
            status = (
                "pruned"
                if is_pruned
                else ("waiting_split" if is_wait else ("paused" if is_pause else "active"))
            )
            title = sample_titles[idx] if idx < len(sample_titles) else f"Branch {cid}"
            nodes[cid] = {
                "node_id": cid,
                "parent_id": pid,
                "choice_slot": slot,
                "title": title,
                "status": status,
                "agent": "agy" if idx % 2 else "claude",
                "turn_count": (idx % 4) + 1,
                "snippet": f"Exploring {title} ({cid}) tradeoffs cleanly.",
                "pane_id": "" if is_pruned else f"terminal_{idx + 1}",
                "tab_name": f"live-{1 + (idx // 6)}",
                "tab_index": 1 + (idx // 6),
                "prune_reason": "latency_too_high" if is_pruned else "",
            }
            if not is_pruned:
                frontier.append(cid)

    winner = "ABA" if "ABA" in nodes else ("AB" if "AB" in nodes else sorted(nodes)[-1])
    nodes[winner]["status"] = "crowned"
    return {
        "run_id": "demo-3d",
        "session": "diverge-demo",
        "mode": "idea",
        "max_branches": 128,
        "crowned_node_id": winner,
        "nodes": nodes,
    }
