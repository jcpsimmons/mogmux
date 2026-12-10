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
    "drop": 2,
    "red_far": 3,
    "split_far": 4,
    "green_far": 5,
    "magenta_far": 6,
    "amber_far": 7,
    "cyan_far": 8,
    "gold_far": 9,
    "red_mid": 10,
    "split_mid": 11,
    "green_mid": 12,
    "cyan_mid": 13,
    "gold_mid": 14,
    "red": 15,
    "split": 16,
    "magenta": 17,
    "green": 18,
    "amber": 19,
    "amber_hi": 20,
    "drop_hi": 21,
    "cyan": 22,
    "gold": 23,
    "axis_x": 24,
    "axis_y": 25,
    "axis_z": 26,
    "pulse": 27,
    "crumb": 28,
    "hud": 29,
}

# Dimmed wireframe + muted depth tiers so opaque cards & focal spines dominate figure-ground
_ANSI_RGB: dict[str, tuple[int, int, int]] = {
    "pulse": (220, 255, 250),
    "gold": (245, 197, 66),
    "gold_mid": (136, 106, 36),
    "gold_far": (82, 62, 22),
    "cyan": (0, 255, 245),
    "cyan_mid": (12, 128, 134),
    "cyan_far": (14, 76, 86),
    "green": (58, 224, 172),
    "green_mid": (28, 118, 90),
    "green_far": (16, 68, 52),
    "split": (56, 134, 104),
    "split_mid": (32, 84, 64),
    "split_far": (18, 48, 38),
    "amber": (245, 182, 72),
    "amber_hi": (255, 232, 140),
    "amber_far": (94, 66, 26),
    "magenta": (176, 134, 240),
    "magenta_far": (70, 52, 102),
    "red": (196, 68, 82),
    "red_mid": (112, 40, 48),
    "red_far": (64, 24, 30),
    "drop": (18, 56, 44),
    "drop_hi": (52, 172, 152),
    "grid": (15, 39, 28),
    "axis_x": (255, 94, 108),
    "axis_y": (56, 242, 184),
    "axis_z": (72, 206, 255),
    "hud": (160, 224, 196),
    "crumb": (148, 212, 186),
}

# Composite (fg_rgb, bg_rgb, bold) styles for true 24-bit opaque surfaces + wireframe
_ANSI_STYLES: dict[str, tuple[tuple[int, int, int] | None, tuple[int, int, int] | None, bool]] = {
    tag: (rgb, None, tag in ("pulse", "gold", "cyan", "axis_x", "axis_y", "axis_z"))
    for tag, rgb in _ANSI_RGB.items()
}

_CARD_THEME_SPECS: dict[
    str,
    tuple[
        tuple[int, int, int],  # border
        tuple[int, int, int],  # header
        tuple[int, int, int],  # body
        tuple[int, int, int],  # meta
        tuple[int, int, int],  # bg
    ],
] = {
    "sel": ((0, 245, 240), (118, 255, 250), (232, 252, 250), (118, 204, 210), (10, 30, 36)),
    "gold": ((245, 197, 66), (255, 226, 126), (252, 244, 216), (214, 174, 82), (30, 23, 8)),
    "green": ((56, 224, 170), (108, 255, 206), (224, 248, 238), (112, 186, 158), (11, 24, 20)),
    "amber": ((248, 184, 72), (255, 220, 124), (250, 240, 216), (205, 162, 86), (30, 22, 10)),
    "magenta": ((186, 138, 252), (220, 188, 255), (238, 228, 252), (162, 132, 204), (22, 15, 34)),
    "split": ((64, 152, 118), (116, 212, 172), (206, 232, 220), (104, 156, 134), (12, 22, 19)),
    "red": ((208, 72, 86), (245, 122, 136), (226, 184, 190), (166, 94, 102), (28, 12, 16)),
}

for _theme_name, (_bd, _hd, _by, _mt, _bg) in _CARD_THEME_SPECS.items():
    _ANSI_STYLES[f"card_border_{_theme_name}"] = (_bd, _bg, _theme_name in ("sel", "gold"))
    _ANSI_STYLES[f"card_hdr_{_theme_name}"] = (_hd, _bg, True)
    _ANSI_STYLES[f"card_body_{_theme_name}"] = (_by, _bg, False)
    _ANSI_STYLES[f"card_meta_{_theme_name}"] = (_mt, _bg, False)
    _ANSI_RGB[f"card_border_{_theme_name}"] = _bd
    _ANSI_RGB[f"card_hdr_{_theme_name}"] = _hd
    _ANSI_RGB[f"card_body_{_theme_name}"] = _by
    _ANSI_RGB[f"card_meta_{_theme_name}"] = _mt

_CHROME_STYLES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], bool]] = {
    "card_shadow": ((10, 18, 15), (4, 9, 8), False),
    "hud_bar": ((168, 238, 216), (8, 22, 20), True),
    "hud_dim": ((110, 176, 156), (8, 22, 20), False),
    "crumb_bar": ((138, 204, 180), (10, 18, 16), False),
    "crumb_hi": ((0, 255, 245), (12, 32, 36), True),
    "crumb_gold": ((245, 197, 66), (30, 23, 8), True),
    "footer_bar": ((142, 208, 188), (8, 18, 16), False),
    "footer_key": ((0, 255, 245), (14, 34, 34), True),
    "insp_border": ((64, 216, 192), (10, 20, 18), True),
    "insp_title": ((234, 252, 246), (10, 20, 18), True),
    "insp_body": ((206, 232, 222), (10, 20, 18), False),
    "insp_dim": ((118, 174, 154), (10, 20, 18), False),
}

for _ctag, _cval in _CHROME_STYLES.items():
    _ANSI_STYLES[_ctag] = _cval
    _ANSI_RGB[_ctag] = _cval[0]


def _depth_tag(base_tag: str, z_cam: float, min_z: float, max_z: float) -> str:
    span = max(1.5, max_z - min_z)
    t = (z_cam - min_z) / span
    if t < 0.42:
        return base_tag
    if t < 0.72:
        mid = f"{base_tag}_mid"
        return mid if mid in _ANSI_RGB else base_tag
    far = f"{base_tag}_far"
    return far if far in _ANSI_RGB else base_tag


DEFAULT_CAM_DIST = 13.8


def base_tree_target(coords: Mapping[str, tuple[float, float, float]]) -> tuple[float, float, float]:
    """Return default 3D look-at pivot centered vertically on ``coords``."""
    if not coords:
        return (0.0, 0.0, 0.0)
    ys = [c[1] for c in coords.values()]
    return (0.0, (min(ys) + max(ys)) * 0.5, 0.0)


@dataclass
class Camera3D:
    """Interactive 3D Blender-style orbit + pan + exponential zoom + fly-to camera state."""

    yaw: float = 0.55
    pitch: float = 0.32
    cam_dist: float = DEFAULT_CAM_DIST
    pan_x: float = 0.0
    pan_y: float = 0.0
    pan_z: float = 0.0
    vel_yaw: float = 0.0
    vel_pitch: float = 0.0
    vel_zoom: float = 0.0
    fly_goal: tuple[float, float, float, float] | None = None

    def reset(self) -> None:
        self.yaw = 0.55
        self.pitch = 0.32
        self.cam_dist = DEFAULT_CAM_DIST
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.pan_z = 0.0
        self.cancel_motion()

    def cancel_motion(self) -> None:
        self.vel_yaw = 0.0
        self.vel_pitch = 0.0
        self.vel_zoom = 0.0
        self.fly_goal = None

    def orbit(self, dx: float, dy: float) -> None:
        self.yaw = (self.yaw + dx * 0.045) % math.tau
        self.pitch = max(-1.48, min(1.48, self.pitch + dy * 0.035))

    def zoom_in(self, steps: int = 1) -> None:
        self.cam_dist = max(2.2, self.cam_dist * (0.88 ** max(1, steps)))

    def zoom_out(self, steps: int = 1) -> None:
        self.cam_dist = min(44.0, self.cam_dist / (0.88 ** max(1, steps)))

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

    def frame_world_point(
        self,
        world_pos: tuple[float, float, float],
        base_target: tuple[float, float, float],
        *,
        dist: float = 7.8,
    ) -> None:
        """Smoothly glide camera pivot & zoom onto ``world_pos`` (Blender F)."""
        self.vel_yaw = 0.0
        self.vel_pitch = 0.0
        self.vel_zoom = 0.0
        self.fly_goal = (
            world_pos[0] - base_target[0],
            world_pos[1] - base_target[1],
            world_pos[2] - base_target[2],
            max(2.2, min(44.0, float(dist))),
        )

    def add_orbit_inertia(self, dx: float, dy: float) -> None:
        """Seed gentle damped inertia upon releasing a manual orbit drag."""
        self.vel_yaw = max(-0.12, min(0.12, dx * 0.018))
        self.vel_pitch = max(-0.09, min(0.09, dy * 0.014))

    def step(self, dt: float = 0.025) -> bool:
        """Advance smooth fly-to and ease-out inertia; return True if camera moved."""
        moved = False
        safe_dt = max(0.001, min(0.2, float(dt)))
        if self.fly_goal is not None:
            gx, gy, gz, gd = self.fly_goal
            alpha = min(1.0, 1.0 - math.exp(-safe_dt * 11.0))
            dx = gx - self.pan_x
            dy = gy - self.pan_y
            dz = gz - self.pan_z
            dd = gd - self.cam_dist
            if abs(dx) < 1e-3 and abs(dy) < 1e-3 and abs(dz) < 1e-3 and abs(dd) < 1e-3:
                self.pan_x, self.pan_y, self.pan_z, self.cam_dist = gx, gy, gz, gd
                self.fly_goal = None
            else:
                self.pan_x += dx * alpha
                self.pan_y += dy * alpha
                self.pan_z += dz * alpha
                self.cam_dist += dd * alpha
            moved = True

        if abs(self.vel_yaw) > 5e-4 or abs(self.vel_pitch) > 5e-4 or abs(self.vel_zoom) > 5e-4:
            self.yaw = (self.yaw + self.vel_yaw) % math.tau
            self.pitch = max(-1.48, min(1.48, self.pitch + self.vel_pitch))
            if abs(self.vel_zoom) > 5e-4:
                self.cam_dist = max(2.2, min(28.0, self.cam_dist + self.vel_zoom))
            decay = math.exp(-safe_dt * 9.0)
            self.vel_yaw *= decay
            self.vel_pitch *= decay
            self.vel_zoom *= decay
            if abs(self.vel_yaw) <= 5e-4:
                self.vel_yaw = 0.0
            if abs(self.vel_pitch) <= 5e-4:
                self.vel_pitch = 0.0
            if abs(self.vel_zoom) <= 5e-4:
                self.vel_zoom = 0.0
            moved = True

        return moved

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

    coords: dict[str, tuple[float, float, float]] = {"root": (0.0, -3.7, 0.0)}
    seen: set[str] = {"root"}

    def _walk(pid: str, px: float, py: float, pz: float, depth: int) -> None:
        kids = [c for c in children_of(nodes, pid) if c in nodes]
        if not kids:
            return
        spread = max(1.1, 4.8 * (0.74 ** depth))
        twist = 0.48 * depth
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
            ny = py + 1.85
            nz = pz + sign * dz_base
            coords[cid] = (nx, ny, nz)
            _walk(cid, nx, ny, nz, depth + 1)

    _walk("root", 0.0, -3.7, 0.0, 0)
    # Include any orphan nodes deterministically below root.
    orphan_idx = 0
    for nid in sorted(nodes):
        if nid not in coords:
            angle = orphan_idx * 1.1
            coords[nid] = (math.cos(angle) * 3.0, -3.7 + 1.85 * node_depth(nid), math.sin(angle) * 3.0)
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


def _draw_dashed_line(
    canvas: BrailleCanvas,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    tag: str,
) -> None:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    steps = 0
    limit = dx + dy + 4
    while steps <= limit:
        if (steps % 5) < 2:
            canvas.set_pixel(x, y, tag)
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


def _clamp_words(text: str, max_width: int) -> str:
    """Clamp text at word boundaries with a trailing ellipsis when truncated."""
    if max_width <= 0:
        return ""
    words = str(text or "").split()
    if not words:
        return ""
    if len(words[0]) > max_width:
        return words[0] if len(words[0]) <= max_width else (words[0][: max(1, max_width - 1)] + "…" if max_width > 1 else words[0][:1])
    out = words[0]
    for i, w in enumerate(words[1:], start=1):
        if len(out) + 1 + len(w) <= max_width:
            out += " " + w
        else:
            if len(out) + 1 <= max_width:
                return out + "…"
            while out and len(out) + 1 > max_width:
                if " " in out:
                    out = out.rsplit(" ", 1)[0]
                else:
                    out = out[: max(0, max_width - 1)]
                    break
            return (out + "…")[:max_width]
    return out


def _wrap_card_lines(text: str, max_width: int, max_lines: int = 2) -> list[str]:
    """Word-wrap text into up to ``max_lines`` lines without chopping short words mid-word."""
    if max_width <= 0 or max_lines <= 0:
        return []
    words = str(text or "").split()
    if not words:
        return []
    if max_lines == 1:
        return [_clamp_words(" ".join(words), max_width)]

    lines: list[str] = []
    cur = ""
    idx = 0
    truncated = False
    while idx < len(words):
        word = words[idx]
        if not cur:
            if len(word) <= max_width:
                cur = word
                idx += 1
            else:
                if len(lines) + 1 < max_lines:
                    lines.append(word[:max_width])
                    words[idx] = word[max_width:]
                else:
                    cur = word[: max(1, max_width - 1)] + "…" if max_width > 1 else word[:1]
                    idx += 1
                    truncated = idx < len(words)
                    break
        elif len(cur) + 1 + len(word) <= max_width:
            cur += " " + word
            idx += 1
        else:
            if len(lines) + 1 < max_lines:
                lines.append(cur)
                cur = ""
            else:
                truncated = True
                break

    if cur:
        lines.append(cur)
    if truncated and lines:
        last = lines[-1]
        if not last.endswith("…"):
            if len(last) + 1 <= max_width:
                lines[-1] = last + "…"
            else:
                trimmed = last.rsplit(" ", 1)[0] if " " in last else last[: max(0, max_width - 1)]
                lines[-1] = (trimmed + "…")[:max_width]
    return lines[:max_lines]


def _theme_for_base_tag(base_tag: str) -> str:
    if base_tag == "gold":
        return "gold"
    if base_tag == "cyan":
        return "sel"
    if base_tag == "red":
        return "red"
    if base_tag in ("amber", "amber_hi"):
        return "amber"
    if base_tag == "magenta":
        return "magenta"
    if base_tag == "green":
        return "green"
    return "split"


def _build_node_card(
    nid: str,
    node: Mapping[str, Any],
    *,
    glyph: str,
    theme: str,
    is_focal: bool,
    tier: int,
    is_hovered: bool,
    is_selected: bool,
    is_crowned: bool,
) -> tuple[list[str], list[list[str]]]:
    """Build opaque bordered/wrapped card characters and per-cell style tags."""
    raw_title = " ".join(str(node.get("title") or nid).split()) or nid
    st = str(node.get("status") or "active")
    b_tag = f"card_border_{theme}"
    h_tag = f"card_hdr_{theme}"
    t_tag = f"card_body_{theme}"
    m_tag = f"card_meta_{theme}"

    if tier >= 2:
        pill = f" {glyph} [{nid}] "
        return [pill], [[h_tag] * len(pill)]

    if tier == 1:
        hdr = f"{glyph}[{nid}]"
        body = _wrap_card_lines(raw_title, 13, max_lines=1)[0]
        bw = max(14, min(18, max(len(hdr) + 4, len(body) + 4)))
        cw = bw - 4
        body = _wrap_card_lines(raw_title, cw, max_lines=1)[0].ljust(cw)
        pad_top = max(0, bw - 3 - len(hdr))
        top = f"╭─{hdr}{'─' * pad_top}╮"
        top_tags = [b_tag, b_tag] + [h_tag] * len(hdr) + [b_tag] * (pad_top + 1)
        mid = f"│ {body} │"
        mid_tags = [b_tag, b_tag] + [t_tag] * cw + [b_tag, b_tag]
        bot = f"╰{'─' * (bw - 2)}╯"
        bot_tags = [b_tag] * bw
        return [top, mid, bot], [top_tags, mid_tags, bot_tags]

    # Tier 0: Full opaque word-wrapped 3D card
    tl, tr, bl, br, hz, vt = ("╔", "╗", "╚", "╝", "═", "║") if is_focal else ("╭", "╮", "╰", "╯", "─", "│")
    agent = str(node.get("agent") or "").strip()[:6]
    hdr_txt = f"{glyph} [{nid}] · {agent}" if (is_focal and agent and len(nid) <= 4) else f"{glyph} [{nid}]"
    bot_txt = ""
    if is_crowned:
        bot_txt = "★ CROWNED"
    elif is_hovered:
        bot_txt = "▸ HOVER"
    elif is_selected:
        bot_txt = "▸ FOCUS"
    elif st == "waiting_split":
        bot_txt = "⚡ SPLIT"

    wrap_cap = 16
    wrapped = _wrap_card_lines(raw_title, wrap_cap, max_lines=2)
    max_line_len = max((len(line) for line in wrapped), default=4)
    bw = max(
        16,
        min(
            22 if is_focal else 20,
            max(max_line_len + 4, len(hdr_txt) + 6, (len(bot_txt) + 6) if bot_txt else 0),
        ),
    )
    cw = bw - 4
    wrapped = _wrap_card_lines(raw_title, cw, max_lines=2) or [nid[:cw]]

    top_fill = max(0, bw - 5 - len(hdr_txt))
    top_str = f"{tl}{hz} {hdr_txt} {hz * top_fill}{tr}"
    top_tags = [b_tag, b_tag, h_tag] + [h_tag] * len(hdr_txt) + [h_tag] + [b_tag] * (top_fill + 1)

    rows_str = [top_str[:bw]]
    rows_tags = [top_tags[:bw]]

    for line in wrapped:
        padded = line.ljust(cw)[:cw]
        rows_str.append(f"{vt} {padded} {vt}")
        rows_tags.append([b_tag, b_tag] + [t_tag] * cw + [b_tag, b_tag])

    if bot_txt and bw >= len(bot_txt) + 6:
        bot_fill = max(0, bw - 5 - len(bot_txt))
        bot_str = f"{bl}{hz} {bot_txt} {hz * bot_fill}{br}"
        bot_tags = [b_tag, b_tag, m_tag] + [m_tag] * len(bot_txt) + [m_tag] + [b_tag] * (bot_fill + 1)
    else:
        bot_str = f"{bl}{hz * (bw - 2)}{br}"
        bot_tags = [b_tag] * bw
    rows_str.append(bot_str[:bw])
    rows_tags.append(bot_tags[:bw])
    return rows_str, rows_tags


def _try_place_box(
    occupied: list[tuple[int, int, int, int]],
    col: int,
    row: int,
    bw: int,
    bh: int,
    *,
    width: int,
    min_row: int,
    max_row: int,
    allow_nudge: bool = True,
    pad_x: int = 2,
    pad_y: int = 1,
) -> tuple[int, int] | None:
    if bw <= 0 or bh <= 0 or bw > width or (max_row - min_row + 1) < bh:
        return None
    base_x = col - bw // 2
    base_y = row - bh // 2
    offsets = (
        (
            (0, 0),
            (0, -1),
            (0, 1),
            (-3, 0),
            (3, 0),
            (0, -2),
            (0, 2),
            (-5, -1),
            (5, -1),
            (-5, 1),
            (5, 1),
            (0, -3),
            (0, 3),
        )
        if allow_nudge
        else ((0, 0),)
    )
    for dx, dy in offsets:
        sx = max(0, min(width - bw, base_x + dx))
        sy = max(min_row, min(max_row - bh + 1, base_y + dy))
        if sx < 0 or sx + bw > width or sy < min_row or sy + bh - 1 > max_row:
            continue
        conflict = any(
            not (
                sx + bw + pad_x <= ox
                or ox + ow + pad_x <= sx
                or sy + bh + pad_y <= oy
                or oy + oh + pad_y <= sy
            )
            for ox, oy, ow, oh in occupied
        )
        if not conflict:
            occupied.append((sx, sy, bw, bh))
            return (sx, sy)
    return None


def _build_inspector_spec(
    focus_id: str,
    nodes: Mapping[str, Any],
    *,
    width: int,
    height: int,
) -> tuple[int, int, int, int, list[str], list[list[str]]] | None:
    """Build right-docked opaque Inspector Card geometry and cells."""
    if width < 104 or height < 20 or not focus_id or focus_id not in nodes:
        return None
    node = nodes[focus_id]
    insp_w = 30 if width >= 112 else 28
    x0 = width - insp_w - 2
    y0 = 2
    max_insp_h = max(7, height - 12)
    cw = insp_w - 4

    st = str(node.get("status") or "active")
    glyph = _GLYPHS.get(st, "●")
    agent = str(node.get("agent") or "agent")
    turns = int(node.get("turn_count") or 0)
    tab = str(node.get("tab_name") or "")

    title = " ".join(str(node.get("title") or focus_id).split())
    title_lines = _wrap_card_lines(title, cw, max_lines=2) or [focus_id[:cw]]

    detail_src = ""
    if st == "pruned" and node.get("prune_reason"):
        detail_src = f"Pruned: {node['prune_reason']}"
    elif node.get("snippet"):
        detail_src = str(node["snippet"])
    elif node.get("question"):
        detail_src = str(node["question"])
    elif node.get("prompt"):
        detail_src = str(node["prompt"])
    else:
        detail_src = "Click card or press Enter to open pane."
    detail_lines = _wrap_card_lines(detail_src, cw, max_lines=3)

    kids = children_of(nodes, focus_id)
    kid_line = (
        f"Branches: {', '.join(f'{c[-1]}:{c}' for c in kids[:2])}"
        if kids
        else "Leaf · Click card: Open"
    )
    base_meta = f"{glyph} {st} · {agent} · t{turns}"
    if tab and len(base_meta) + 3 + len(tab) <= cw:
        meta_line = f"{base_meta} · {tab}"
    else:
        meta_line = _clamp_words(base_meta, cw)

    # Assemble candidate interior rows and clamp smoothly to max_insp_h
    body: list[tuple[str, str]] = [(meta_line, "insp_dim")]
    for tl in title_lines:
        body.append((tl, "insp_title"))
    if len(body) + 4 <= max_insp_h and detail_lines:
        body.append(("─" * cw, "insp_border"))
        avail_det = max(1, max_insp_h - len(body) - 3)
        for dl in detail_lines[:avail_det]:
            body.append((dl, "insp_body"))
    if len(body) + 3 <= max_insp_h:
        body.append((_clamp_words(kid_line, cw), "insp_dim"))

    insp_h = min(max_insp_h, len(body) + 2)
    body = body[: max(1, insp_h - 2)]

    hdr = f"INSPECTOR · [{focus_id}]"
    hdr = _clamp_words(hdr, insp_w - 5)
    top_fill = max(0, insp_w - 5 - len(hdr))
    rows_str = [f"╭─ {hdr} {'─' * top_fill}╮"[:insp_w]]
    rows_tags: list[list[str]] = [
        (["insp_border", "insp_border", "insp_title"] + ["insp_title"] * len(hdr) + ["insp_border"] * (top_fill + 2))[:insp_w]
    ]
    for text, tag in body:
        if text == "─" * cw:
            rows_str.append(f"├─{text}─┤")
            rows_tags.append(["insp_border"] * insp_w)
        else:
            padded = text.ljust(cw)[:cw]
            rows_str.append(f"│ {padded} │")
            rows_tags.append(["insp_border", "insp_border"] + [tag] * cw + ["insp_border", "insp_border"])
    rows_str.append(f"╰{'─' * (insp_w - 2)}╯")
    rows_tags.append(["insp_border"] * insp_w)
    return (x0, y0, insp_w, len(rows_str), rows_str, rows_tags)


def _blit_shadow_and_box(
    char_grid: list[list[str]],
    tag_grid: list[list[str]],
    x: int,
    y: int,
    rows_str: list[str],
    rows_tags: list[list[str]],
    *,
    width: int,
    min_row: int,
    max_row: int,
    shadow: bool = True,
) -> None:
    bh = len(rows_str)
    bw = len(rows_str[0]) if rows_str else 0
    if shadow and bh > 0 and bw > 0:
        sx_right = x + bw
        if 0 <= sx_right < width:
            for ry in range(y + 1, min(max_row + 1, y + bh + 1)):
                if ry >= min_row:
                    char_grid[ry][sx_right] = " "
                    tag_grid[ry][sx_right] = "card_shadow"
        sy_bot = y + bh
        if min_row <= sy_bot <= max_row:
            for rx in range(max(0, x + 1), min(width, x + bw + 1)):
                char_grid[sy_bot][rx] = " "
                tag_grid[sy_bot][rx] = "card_shadow"

    for dy, (rstr, rtags) in enumerate(zip(rows_str, rows_tags)):
        ry = y + dy
        if ry < min_row or ry > max_row:
            continue
        for dx, (ch, tg) in enumerate(zip(rstr, rtags)):
            rx = x + dx
            if 0 <= rx < width:
                char_grid[ry][rx] = ch
                tag_grid[ry][rx] = tg


def _draw_corner_gizmo(
    canvas: BrailleCanvas,
    char_grid: list[list[str]],
    tag_grid: list[list[str]],
    *,
    yaw: float,
    pitch: float,
    width: int,
    height: int,
) -> None:
    if width < 64 or height < 18:
        return
    cx = width - 8
    cy = height - 6
    cyaw, syaw = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)

    axes: list[tuple[str, float, float, float, str]] = []
    for label, (ax, ay, az), tag in (
        ("X", (1.0, 0.0, 0.0), "axis_x"),
        ("Y", (0.0, 1.0, 0.0), "axis_y"),
        ("Z", (0.0, 0.0, 1.0), "axis_z"),
    ):
        x1 = ax * cyaw - az * syaw
        z1 = ax * syaw + az * cyaw
        y2 = ay * cp - z1 * sp
        z2 = ay * sp + z1 * cp
        axes.append((label, x1, y2, z2, tag))

    # Draw farthest-from-camera axes first, nearest last.
    axes.sort(key=lambda item: item[3], reverse=True)
    for _label, ox, oy, _depth, tag in axes:
        tip_x = cx + ox * 4.8
        tip_y = cy + oy * 2.4
        canvas.draw_line(int(cx * 2 + 1), int(cy * 4 + 2), int(tip_x * 2 + 1), int(tip_y * 4 + 2), tag)

    giz_chars, giz_tags = canvas.to_rows()
    for ry in range(max(2, cy - 4), min(height - 2, cy + 4)):
        for rx in range(max(0, cx - 7), min(width, cx + 8)):
            if giz_chars[ry][rx] != " ":
                char_grid[ry][rx] = giz_chars[ry][rx]
                tag_grid[ry][rx] = giz_tags[ry][rx]

    if 2 <= cy < height - 2 and 0 <= cx < width:
        char_grid[cy][cx] = "┼"
        tag_grid[cy][cx] = "hud"
    for label, ox, oy, _depth, tag in axes:
        lx = max(1, min(width - 2, int(round(cx + ox * 5.2))))
        ly = max(2, min(height - 3, int(round(cy + oy * 2.6))))
        char_grid[ly][lx] = label
        tag_grid[ly][lx] = tag


def render_3d_frame(
    run: Mapping[str, Any],
    *,
    width: int = 100,
    height: int = 30,
    yaw: float = 0.55,
    pitch: float = 0.32,
    cam_dist: float = DEFAULT_CAM_DIST,
    pan: tuple[float, float, float] = (0.0, 0.0, 0.0),
    selected_id: str = "",
    hovered_id: str = "",
    anim_phase: float = 0.0,
    show_pruned: bool = True,
    auto_orbit: bool = False,
    filter_query: str = "",
    status_banner: str = "",
    show_inspector: bool = True,
) -> tuple[list[str], list[list[str]], dict[tuple[int, int, int, int], str]]:
    """Render an interactive 3D Braille wireframe + opaque wrapped cards frame and hit rects."""
    w = max(48, int(width))
    h = max(14, int(height))
    nodes = run.get("nodes") or {}
    coords = compute_3d_tree_coords(run)

    crowned_id = str(run.get("crowned_node_id") or "")
    focus_id = hovered_id if (hovered_id and hovered_id in nodes) else selected_id
    winning_spine = set(lineage_path(nodes, crowned_id)) if crowned_id and crowned_id in nodes else set()
    selected_spine = set(lineage_path(nodes, focus_id)) if focus_id and focus_id in nodes else set()

    if coords:
        ys = [c[1] for c in coords.values()]
        base_target = base_tree_target(coords)
        floor_y = max(ys) + 1.25
    else:
        base_target = (0.0, 0.0, 0.0)
        floor_y = 2.0
    target = (base_target[0] + pan[0], base_target[1] + pan[1], base_target[2] + pan[2])

    canvas = BrailleCanvas(w, h)

    # Synthworld 3D perspective floor grid
    grid_vals = [-8.0, -4.0, 0.0, 4.0, 8.0]
    for gx in grid_vals:
        p0 = project_3d_point(gx, floor_y, -8.0, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        p1 = project_3d_point(gx, floor_y, 8.0, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        if p0 and p1:
            canvas.draw_line(int(p0[0] * 2), int(p0[1] * 4), int(p1[0] * 2), int(p1[1] * 4), "grid")
    for gz in grid_vals:
        p0 = project_3d_point(-8.0, floor_y, gz, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
        p1 = project_3d_point(8.0, floor_y, gz, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h)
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

    z_vals = [p[2] for p in projected.values()]
    min_z = min(z_vals, default=5.0)
    max_z = max(z_vals, default=14.0)

    # Floor pin drop-lines for key/active nodes so 3D altitude reads immediately
    for nid, p_node in projected.items():
        node = nodes.get(nid) or {}
        st = str(node.get("status") or "active")
        is_focal = nid in (focus_id, selected_id, hovered_id, crowned_id, "root")
        if not (is_focal or st in ("active", "waiting_split")):
            continue
        wx, _wy, wz = coords[nid]
        p_floor = project_3d_point(
            wx, floor_y, wz, yaw=yaw, pitch=pitch, cam_dist=cam_dist, target=target, width=w, height=h
        )
        if p_floor is not None:
            drop_tag = "drop_hi" if is_focal else "drop"
            _draw_dashed_line(
                canvas,
                int(p_node[0] * 2),
                int(p_node[1] * 4),
                int(p_floor[0] * 2),
                int(p_floor[1] * 4),
                drop_tag,
            )
            fx, fy = int(p_floor[0] * 2), int(p_floor[1] * 4)
            canvas.set_pixel(fx - 1, fy, drop_tag)
            canvas.set_pixel(fx + 1, fy, drop_tag)

    # Depth-shaded parent -> child edges + live activity pulses
    for cid, node in nodes.items():
        pid = node.get("parent_id")
        if not pid or pid not in projected or cid not in projected:
            continue
        p0 = projected[pid]
        p1 = projected[cid]
        cst = str(node.get("status") or "active")
        base_tag = _edge_tag(pid, cid, cst, winning_spine, selected_spine)
        mid_z = (p0[2] + p1[2]) * 0.5
        if (pid in winning_spine and cid in winning_spine) or (pid in selected_spine and cid in selected_spine):
            edge_tag = base_tag
        else:
            edge_tag = _depth_tag(base_tag, mid_z, min_z, max_z)
        canvas.draw_line(int(p0[0] * 2), int(p0[1] * 4), int(p1[0] * 2), int(p1[1] * 4), edge_tag)

        if cst in ("active", "waiting_split", "crowned"):
            seed = sum(ord(ch) * (i + 1) for i, ch in enumerate(cid))
            u = (anim_phase * 0.65 + (seed % 100) / 100.0) % 1.0
            px = int((p0[0] + (p1[0] - p0[0]) * u) * 2)
            py = int((p0[1] + (p1[1] - p0[1]) * u) * 4)
            ptag = "gold" if cst == "crowned" else "pulse"
            for dx in (0, 1):
                for dy in (0, 1):
                    canvas.set_pixel(px + dx, py + dy, ptag)

    char_grid, tag_grid = canvas.to_rows()
    hit_rects: dict[tuple[int, int, int, int], str] = {}

    inspector_spec = (
        _build_inspector_spec(focus_id, nodes, width=w, height=h)
        if show_inspector
        else None
    )

    # Priority decluttered placement: focal nodes first, then nearest z_cam first
    priority_front: list[str] = []
    for special in (hovered_id, selected_id, crowned_id, "root"):
        if special and special in projected and special not in priority_front:
            priority_front.append(special)
    others = sorted(
        (nid for nid in projected if nid not in priority_front),
        key=lambda k: projected[k][2],
    )
    placement_order = priority_front + others

    occupied_boxes: list[tuple[int, int, int, int]] = []
    if inspector_spec is not None:
        ix, iy, iw, ih, _, _ = inspector_spec
        occupied_boxes.append((ix, iy, iw, ih))
    if w >= 64 and h >= 18:
        occupied_boxes.append((max(0, w - 16), max(2, h - 10), 16, 8))

    placed_cards: list[tuple[str, int, int, list[str], list[list[str]], float, int, int, str]] = []
    pulse_tick = int(anim_phase * 4.0) % 2
    near_thresh = max(14.0, cam_dist * 1.08)
    mid_thresh = max(18.5, cam_dist * 1.45)

    for nid in placement_order:
        node = nodes.get(nid) or {}
        if filter_query.strip() and not _node_matches_filter(node, filter_query):
            continue
        col_f, row_f, z_cam = projected[nid]
        col_i = int(round(col_f))
        row_i = int(round(row_f))
        st = str(node.get("status") or "active")
        glyph = _GLYPHS.get(st, "●")
        if st == "active" and pulse_tick == 1:
            glyph = "◉"

        if nid in winning_spine or st == "crowned":
            base_tag = "gold"
        elif nid in (hovered_id, selected_id) or nid in selected_spine:
            base_tag = "cyan"
        elif st == "pruned":
            base_tag = "red"
        elif st == "waiting_split":
            base_tag = "amber_hi" if pulse_tick == 0 else "amber"
        elif st == "paused":
            base_tag = "magenta"
        elif st == "active":
            base_tag = "green"
        else:
            base_tag = "split"

        is_hovered = bool(hovered_id and nid == hovered_id)
        is_selected = bool(selected_id and nid == selected_id)
        is_crowned = bool(st == "crowned" or (crowned_id and nid == crowned_id))
        is_focal = is_hovered or is_selected or is_crowned
        is_vip = nid in priority_front
        theme = _theme_for_base_tag(base_tag)

        if is_vip or nid in selected_spine or z_cam <= near_thresh:
            tiers: tuple[int, ...] = (0, 1, 2)
        elif z_cam <= mid_thresh:
            tiers = (1, 2)
        else:
            tiers = (2,)

        chosen: tuple[int, int, list[str], list[list[str]]] | None = None
        for tier in tiers:
            rows_str, rows_tags = _build_node_card(
                nid,
                node,
                glyph=glyph,
                theme=theme,
                is_focal=is_focal,
                tier=tier,
                is_hovered=is_hovered,
                is_selected=is_selected,
                is_crowned=is_crowned,
            )
            bh = len(rows_str)
            bw = len(rows_str[0]) if rows_str else 0
            placed = _try_place_box(
                occupied_boxes,
                col_i,
                row_i,
                bw,
                bh,
                width=w,
                min_row=2,
                max_row=h - 3,
                allow_nudge=True,
                pad_x=2,
                pad_y=1,
            )
            if placed is not None:
                chosen = (placed[0], placed[1], rows_str, rows_tags)
                break

        if chosen is not None:
            sx, sy, rows_str, rows_tags = chosen
            placed_cards.append((nid, sx, sy, rows_str, rows_tags, z_cam, col_i, row_i, base_tag))

    # Draw cards back-to-front (painter's order) with opaque shadows occluding Braille edges
    placed_cards.sort(key=lambda c: (2 if c[0] == hovered_id else (1 if c[0] == selected_id else 0), -c[5]))
    for nid, sx, sy, rows_str, rows_tags, _zc, col_i, row_i, base_tag in placed_cards:
        bh = len(rows_str)
        bw = len(rows_str[0]) if rows_str else 0
        # Mark exact projected wireframe anchor when box was nudged away
        if (abs(col_i - (sx + bw // 2)) > 2 or abs(row_i - (sy + bh // 2)) > 1) and (
            2 <= row_i <= h - 3 and 0 <= col_i < w
        ):
            inside_any = any(x0 <= col_i < x0 + w0 and y0 <= row_i < y0 + h0 for x0, y0, w0, h0 in occupied_boxes)
            if not inside_any:
                char_grid[row_i][col_i] = "◆"
                tag_grid[row_i][col_i] = base_tag
        _blit_shadow_and_box(
            char_grid,
            tag_grid,
            sx,
            sy,
            rows_str,
            rows_tags,
            width=w,
            min_row=2,
            max_row=h - 3,
            shadow=True,
        )
        hit_rects[(sx, sy, bw, bh)] = nid

    # Docked opaque right-side Inspector Card (kept out of hit_rects so hover focuses on tree nodes)
    if inspector_spec is not None:
        ix, iy, _iw, _ih, insp_str, insp_tags = inspector_spec
        _blit_shadow_and_box(
            char_grid,
            tag_grid,
            ix,
            iy,
            insp_str,
            insp_tags,
            width=w,
            min_row=2,
            max_row=h - 3,
            shadow=True,
        )

    # Rotating 3D corner XYZ orientation gizmo
    _draw_corner_gizmo(
        BrailleCanvas(w, h),
        char_grid,
        tag_grid,
        yaw=yaw,
        pitch=pitch,
        width=w,
        height=h,
    )

    # Row 0: Opaque Top HUD
    live_cnt = len(live_pane_nodes(run))
    orbit_flag = " AUTO-ORBIT" if auto_orbit else ""
    hud = (
        f" MOGMUX // DIVERGENCE [L3: 3D HOLOGRAM]{orbit_flag}  "
        f"yaw={math.degrees(yaw) % 360:03.0f}° pitch={math.degrees(pitch):+02.0f}° zoom={cam_dist:4.1f}  "
        f"live={live_cnt} total={len(nodes)}/{run.get('max_branches', 128)}"
    )
    if filter_query.strip():
        hud += f" /{filter_query.strip()}/"
    for x, ch in enumerate(hud[:w].ljust(w)):
        char_grid[0][x] = ch
        tag_grid[0][x] = "hud_bar"

    # Row 1: Opaque Clickable Lineage Breadcrumb Bar
    crumb_chain = lineage_path(nodes, focus_id) if focus_id and focus_id in nodes else (["root"] if "root" in nodes else [])
    for x in range(w):
        char_grid[1][x] = " "
        tag_grid[1][x] = "crumb_bar"
    cx_pos = 1
    prefix_lbl = "PATH: "
    for ch in prefix_lbl:
        if cx_pos < w - 1:
            char_grid[1][cx_pos] = ch
            tag_grid[1][cx_pos] = "hud_dim"
            cx_pos += 1
    for idx, cid in enumerate(crumb_chain):
        if idx > 0:
            sep = " › "
            for ch in sep:
                if cx_pos < w - 2:
                    char_grid[1][cx_pos] = ch
                    tag_grid[1][cx_pos] = "crumb_bar"
                    cx_pos += 1
        cnode = nodes.get(cid) or {}
        c_title = " ".join(str(cnode.get("title") or cid).split())[:14]
        seg = f"★{cid}" if cid == crowned_id else (f"{cid}:{c_title}" if idx == len(crumb_chain) - 1 and c_title else cid)
        if cx_pos + len(seg) >= w - 26:
            break
        seg_start = cx_pos
        seg_tag = "crumb_gold" if cid in winning_spine else ("crumb_hi" if cid == focus_id else "crumb_bar")
        for ch in seg:
            char_grid[1][cx_pos] = ch
            tag_grid[1][cx_pos] = seg_tag
            cx_pos += 1
        hit_rects[(seg_start, 1, len(seg), 1)] = cid
    right_hint = "[F] Frame  [i] Info  [R] Reset"
    if cx_pos + len(right_hint) + 2 < w:
        rx0 = w - len(right_hint) - 1
        for i, ch in enumerate(right_hint):
            char_grid[1][rx0 + i] = ch
            tag_grid[1][rx0 + i] = "hud_dim"

    sel_node = nodes.get(focus_id) if focus_id in nodes else None
    if status_banner.strip():
        info = f" {status_banner.strip()}"
        info_tag = "crumb_hi"
    elif sel_node:
        role = "HOVERED" if (hovered_id and focus_id == hovered_id) else "SELECTED"
        snip = " ".join(str(sel_node.get("snippet") or sel_node.get("prompt") or "").split())
        info = f" {role} [{focus_id}] ({sel_node.get('status', 'active')}): {sel_node.get('title', '')}"
        if snip:
            info += f" — {snip}"
        info_tag = "crumb_gold" if sel_node.get("status") == "crowned" else ("crumb_hi" if role == "HOVERED" else "crumb_bar")
    else:
        info = " Drag to orbit · MMB/Shift+Drag to pan · Wheel to zoom · Hover/Click card to open"
        info_tag = "crumb_bar"
    for x, ch in enumerate(info[:w].ljust(w)):
        char_grid[h - 2][x] = ch
        tag_grid[h - 2][x] = info_tag

    footer = (
        " [Drag] Orbit  [MMB/Shift] Pan  [Wheel/+-] Zoom  [F] Frame  [i] Info  [R] Reset  "
        "[o] Auto  [1/2/3] View  [q] Quit"
    )
    in_key = False
    for x, ch in enumerate(footer[:w].ljust(w)):
        char_grid[h - 1][x] = ch
        if ch == "[":
            in_key = True
            tag_grid[h - 1][x] = "footer_key"
        elif ch == "]":
            tag_grid[h - 1][x] = "footer_key"
            in_key = False
        else:
            tag_grid[h - 1][x] = "footer_key" if in_key else "footer_bar"

    return ["".join(r) for r in char_grid], tag_grid, hit_rects


_ANSI_PREFIX: dict[str, str] = {}
_STYLE_HAS_BG: set[str] = set()
for _sname, (_sfg, _sbg, _sbold) in _ANSI_STYLES.items():
    _sgr: list[str] = []
    if _sbold:
        _sgr.append("1")
    if _sfg is not None:
        _sgr.append(f"38;2;{_sfg[0]};{_sfg[1]};{_sfg[2]}")
    if _sbg is not None:
        _sgr.append(f"48;2;{_sbg[0]};{_sbg[1]};{_sbg[2]}")
        _STYLE_HAS_BG.add(_sname)
    if _sgr:
        _ANSI_PREFIX[_sname] = f"\x1b[{';'.join(_sgr)}m"


def format_ansi_frame(
    lines: list[str],
    tag_grid: list[list[str]],
    *,
    color: bool = True,
) -> str:
    """Convert ``(lines, tag_grid)`` into a 24-bit ANSI string with opaque backgrounds."""
    if not color:
        return "\n".join(lines)
    out_lines: list[str] = []
    has_bg = _STYLE_HAS_BG
    prefixes = _ANSI_PREFIX
    for row_chars, row_tags in zip(lines, tag_grid):
        parts: list[str] = []
        cur_tag = ""
        for ch, tag in zip(row_chars, row_tags):
            eff = tag if (ch != " " or tag in has_bg) else ""
            if eff != cur_tag:
                if cur_tag:
                    parts.append("\x1b[0m")
                if eff:
                    seq = prefixes.get(eff)
                    if seq:
                        parts.append(seq)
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
    cam_dist: float = DEFAULT_CAM_DIST,
    pan: tuple[float, float, float] = (0.0, 0.0, 0.0),
    selected_id: str = "",
    hovered_id: str = "",
    anim_phase: float = 0.0,
    show_pruned: bool = True,
    auto_orbit: bool = False,
    filter_query: str = "",
    status_banner: str = "",
    show_inspector: bool = True,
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
        hovered_id=hovered_id,
        anim_phase=anim_phase,
        show_pruned=show_pruned,
        auto_orbit=auto_orbit,
        filter_query=filter_query,
        status_banner=status_banner,
        show_inspector=show_inspector,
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
