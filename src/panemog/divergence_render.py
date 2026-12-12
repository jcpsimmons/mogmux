"""ANSI terminal, Murphy Terminal SVG, and pure-Python PNG traversal tree renderer."""

from __future__ import annotations

import html
import os
import platform
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from panemog.cartridge import _FONT_5X7, encode_png_rgba
from panemog.divergence import (
    _HARNESS_BADGES,
    children_of,
    lineage_path,
    node_depth,
    run_dir,
)

CARD_W = 220
CARD_H = 66
COL_GAP = 54
ROW_GAP = 16
MARGIN_X = 36
HEADER_H = 64
FOOTER_H = 44

_GLYPHS = {
    ch: tuple((dx, dy) for dy, row in enumerate(rows) for dx, px in enumerate(row) if px == "#")
    for ch, rows in _FONT_5X7.items()
}


def _hex_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


_BG_RGBA = _hex_rgba("#070B08")
_GRID_RGBA = _hex_rgba("#102017")
_CARD_BG_RGBA = _hex_rgba("#0D1511")
_WIN_RGBA = _hex_rgba("#F5C542")
_ACTIVE_RGBA = _hex_rgba("#38F2B8")
_SPLIT_RGBA = _hex_rgba("#4CB88E")
_PRUNED_RGBA = _hex_rgba("#D94B5A")
_PAUSED_RGBA = _hex_rgba("#B78CFF")
_TEXT_RGBA = _hex_rgba("#E8F5ED")
_DIM_RGBA = _hex_rgba("#769182")


def _tree_stats(run: Mapping[str, Any]) -> dict[str, Any]:
    nodes = run.get("nodes") or {}
    total = len(nodes)
    pruned = sum(1 for n in nodes.values() if str(n.get("status") or "") == "pruned")
    crowned_id = str(run.get("crowned_node_id") or "")
    max_depth = max((node_depth(nid) for nid in nodes), default=0)
    live = sum(
        1
        for n in nodes.values()
        if str(n.get("status") or "") in ("active", "waiting_split", "paused", "crowned")
    )
    spine = lineage_path(nodes, crowned_id) if crowned_id and crowned_id in nodes else []
    created = float(run.get("created_at") or 0.0)
    ended = float(run.get("ended_at") or time.time())
    elapsed = max(0, int(ended - created)) if created > 0 else 0
    return {
        "total": total,
        "pruned": pruned,
        "live": live,
        "max_depth": max_depth,
        "crowned_id": crowned_id,
        "spine": spine,
        "elapsed_sec": elapsed,
    }


def compute_tree_layout(run: Mapping[str, Any]) -> dict[str, Any]:
    """Compute non-overlapping left-to-right hierarchical coordinates for all nodes."""
    nodes = run.get("nodes") or {}
    if "root" not in nodes:
        return {
            "width": 640,
            "height": 240,
            "card_w": CARD_W,
            "card_h": CARD_H,
            "positions": {},
            "edges": [],
            "winning_spine": set(),
            "stats": _tree_stats(run),
        }

    stats = _tree_stats(run)
    spine_set = set(stats["spine"])
    positions: dict[str, tuple[int, int]] = {}
    edges: list[tuple[str, str]] = []
    seen: set[str] = set()
    next_leaf_row = [0]

    def _assign_y(nid: str) -> int:
        if nid in seen:
            return positions[nid][1]
        seen.add(nid)
        depth = node_depth(nid)
        x = MARGIN_X + depth * (CARD_W + COL_GAP)
        kids = [c for c in children_of(nodes, nid) if c in nodes]
        if not kids:
            y = HEADER_H + next_leaf_row[0] * (CARD_H + ROW_GAP)
            next_leaf_row[0] += 1
            positions[nid] = (x, y)
            return y
        kid_ys: list[int] = []
        for cid in kids:
            edges.append((nid, cid))
            kid_ys.append(_assign_y(cid))
        y = (min(kid_ys) + max(kid_ys)) // 2
        positions[nid] = (x, y)
        return y

    _assign_y("root")
    # Include any disconnected nodes gracefully below the main tree.
    for nid in sorted(nodes):
        if nid not in positions:
            x = MARGIN_X + node_depth(nid) * (CARD_W + COL_GAP)
            y = HEADER_H + next_leaf_row[0] * (CARD_H + ROW_GAP)
            next_leaf_row[0] += 1
            positions[nid] = (x, y)

    max_x = max((pos[0] for pos in positions.values()), default=MARGIN_X) + CARD_W + MARGIN_X
    max_y = max((pos[1] for pos in positions.values()), default=HEADER_H) + CARD_H + FOOTER_H
    return {
        "width": max(760, max_x),
        "height": max(300, max_y),
        "card_w": CARD_W,
        "card_h": CARD_H,
        "positions": positions,
        "edges": edges,
        "winning_spine": spine_set,
        "stats": stats,
    }


def _short_label(text: str, max_len: int) -> str:
    s = " ".join(str(text or "").split())
    if len(s) <= max_len:
        return s
    return s[: max(1, max_len - 1)].rstrip() + "."


def render_tree_ansi(run: Mapping[str, Any], *, color: bool = True) -> str:
    """Render an inline Unicode ANSI traversal tree summary for ``run``."""
    nodes = run.get("nodes") or {}
    stats = _tree_stats(run)
    spine_set = set(stats["spine"])

    def _c(code: str, txt: str) -> str:
        return f"\033[{code}m{txt}\033[0m" if color else txt

    lines: list[str] = []
    hdr = (
        f"PANEMOG // DIVERGENCE TRAVERSAL MAP  "
        f"[run={run.get('run_id', '-')}, sess={run.get('session', '-')}, mode={str(run.get('mode', 'idea')).upper()}]"
    )
    lines.append(_c("1;36", hdr))
    lines.append(_c("36", "─" * min(96, max(44, len(hdr)))))

    if "root" in nodes:
        seen: set[str] = set()

        def _walk(nid: str, prefix: str, is_last: bool, is_root: bool) -> None:
            if nid in seen or nid not in nodes:
                return
            seen.add(nid)
            node = nodes[nid]
            st = str(node.get("status") or "active")
            title = str(node.get("title") or nid)
            agent = _HARNESS_BADGES.get(str(node.get("agent") or "").lower(), str(node.get("agent") or "AG").upper()[:3])
            turns = int(node.get("turn_count") or 0)
            glyph = "★" if st == "crowned" else ("✕" if st == "pruned" else ("⚡" if st == "waiting_split" else ("⏸" if st == "paused" else "●")))
            conn = "" if is_root else (prefix + ("└── " if is_last else "├── "))
            label = f"{glyph} [{nid}] {title} [{agent} t{turns}]"
            if st == "pruned" and node.get("prune_reason"):
                label += f" ({node['prune_reason']})"

            if nid in spine_set:
                lines.append(f"{_c('2', conn)}{_c('1;33', label)}")
            elif st == "pruned":
                lines.append(f"{_c('2', conn)}{_c('31', label)}")
            elif st == "paused":
                lines.append(f"{_c('2', conn)}{_c('35', label)}")
            else:
                lines.append(f"{_c('2', conn)}{_c('32', label)}")

            next_prefix = "" if is_root else (prefix + ("    " if is_last else "│   "))
            kids = [c for c in children_of(nodes, nid) if c in nodes]
            for idx, cid in enumerate(kids):
                _walk(cid, next_prefix, idx == len(kids) - 1, False)

        _walk("root", "", True, True)

    lines.append(_c("36", "─" * 64))
    win_str = " -> ".join(stats["spine"]) if stats["spine"] else "(none crowned yet)"
    summary = (
        f"Nodes: {stats['total']}  Live: {stats['live']}  Pruned: {stats['pruned']}  "
        f"Max depth: {stats['max_depth']}  Winner: {win_str}"
    )
    lines.append(_c("1;33" if stats["crowned_id"] else "37", summary))
    return "\n".join(lines)


def _node_palette_hex(nid: str, status: str, spine_set: set[str]) -> tuple[str, str, str]:
    if status == "crowned" or nid in spine_set:
        return "#F5C542", "#1A1609", "#FFE58F"
    if status == "pruned":
        return "#D94B5A", "#160B0D", "#F29CA4"
    if status == "paused":
        return "#B78CFF", "#140E1C", "#DCC5FF"
    if status == "waiting_split":
        return "#38F2B8", "#0A1B16", "#A7FFE4"
    return "#4CB88E", "#0D1511", "#D8EFE2"


def render_tree_svg(run: Mapping[str, Any]) -> str:
    """Render a Murphy Terminal CRT-styled SVG traversal tree for ``run``."""
    layout = compute_tree_layout(run)
    w = layout["width"]
    h = layout["height"]
    cw = layout["card_w"]
    ch = layout["card_h"]
    nodes = run.get("nodes") or {}
    spine_set: set[str] = layout["winning_spine"]
    stats = layout["stats"]

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        "<defs>",
        '  <filter id="gold-glow" x="-20%" y="-20%" width="140%" height="140%">',
        '    <feGaussianBlur stdDeviation="3" result="blur" />',
        '    <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>',
        "  </filter>",
        '  <pattern id="crt-grid" width="24" height="24" patternUnits="userSpaceOnUse">',
        '    <path d="M 24 0 L 0 0 0 24" fill="none" stroke="#102017" stroke-width="1"/>',
        "  </pattern>",
        "</defs>",
        f'<rect width="{w}" height="{h}" fill="#070B08"/>',
        f'<rect width="{w}" height="{h}" fill="url(#crt-grid)"/>',
        (
            f'<text x="{MARGIN_X}" y="30" fill="#38F2B8" font-family="BigBlueTerm437, Menlo, Monaco, monospace" '
            f'font-size="16" font-weight="bold">PANEMOG // DIVERGENCE TRAVERSAL TREE</text>'
        ),
        (
            f'<text x="{MARGIN_X}" y="48" fill="#769182" font-family="BigBlueTerm437, Menlo, Monaco, monospace" '
            f'font-size="11">run={html.escape(str(run.get("run_id") or ""))}  '
            f'sess={html.escape(str(run.get("session") or ""))}  '
            f'mode={html.escape(str(run.get("mode") or "idea").upper())}  '
            f'branches={stats["total"]}  pruned={stats["pruned"]}  depth={stats["max_depth"]}</text>'
        ),
    ]

    for pid, cid in layout["edges"]:
        if pid not in layout["positions"] or cid not in layout["positions"]:
            continue
        x1, y1 = layout["positions"][pid]
        x2, y2 = layout["positions"][cid]
        sx, sy = x1 + cw, y1 + ch // 2
        ex, ey = x2, y2 + ch // 2
        mx = (sx + ex) // 2
        cnode = nodes.get(cid) or {}
        cst = str(cnode.get("status") or "active")
        in_win = pid in spine_set and cid in spine_set
        if in_win:
            stroke, sw, dash, flt = "#F5C542", 3.5, "", ' filter="url(#gold-glow)"'
        elif cst == "pruned":
            stroke, sw, dash, flt = "#D94B5A", 1.5, ' stroke-dasharray="5,4"', ""
        else:
            stroke, sw, dash, flt = "#38F2B8", 2.0, "", ""
        parts.append(
            f'<path d="M {sx} {sy} C {mx} {sy}, {mx} {ey}, {ex} {ey}" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw}"{dash}{flt}/>'
        )

    for nid, (x, y) in layout["positions"].items():
        node = nodes.get(nid) or {}
        st = str(node.get("status") or "active")
        stroke, fill, text_fg = _node_palette_hex(nid, st, spine_set)
        sw = 2.5 if (nid in spine_set or st == "crowned") else 1.5
        glow = ' filter="url(#gold-glow)"' if nid in spine_set else ""
        badge = _HARNESS_BADGES.get(str(node.get("agent") or "").lower(), str(node.get("agent") or "AG").upper()[:3])
        turns = int(node.get("turn_count") or 0)
        glyph = "★ " if st == "crowned" else ("✕ " if st == "pruned" else "")
        title = _short_label(f"{glyph}[{nid}] {node.get('title') or nid}", 25)
        sub = f"[{badge}] t{turns} · {st}"
        if st == "pruned" and node.get("prune_reason"):
            sub = _short_label(f"[{badge}] t{turns} · {node['prune_reason']}", 28)

        parts.append(
            f'<g{glow}>'
            f'<rect x="{x}" y="{y}" width="{cw}" height="{ch}" rx="4" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<text x="{x + 10}" y="{y + 25}" fill="{text_fg}" font-family="BigBlueTerm437, Menlo, Monaco, monospace" '
            f'font-size="12" font-weight="bold">{html.escape(title)}</text>'
            f'<text x="{x + 10}" y="{y + 46}" fill="#8FB39E" font-family="BigBlueTerm437, Menlo, Monaco, monospace" '
            f'font-size="10">{html.escape(sub)}</text>'
            "</g>"
        )

    win_path = " -> ".join(stats["spine"]) if stats["spine"] else "in progress"
    parts.append(
        f'<text x="{MARGIN_X}" y="{h - 16}" fill="#F5C542" font-family="BigBlueTerm437, Menlo, Monaco, monospace" '
        f'font-size="11">WINNING PATH: {html.escape(win_path)}</text>'
    )
    parts.append("</svg>\n")
    return "\n".join(parts)


def _fill_rect(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    w: int,
    h: int,
    rgba: tuple[int, int, int, int],
) -> None:
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(width, x + w)
    y1 = min(height, y + h)
    if x0 >= x1 or y0 >= y1:
        return
    pixel = bytes(rgba)
    row_bytes = pixel * (x1 - x0)
    stride = width * 4
    for py in range(y0, y1):
        off = py * stride + x0 * 4
        buf[off : off + len(row_bytes)] = row_bytes


def _stroke_rect(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    w: int,
    h: int,
    rgba: tuple[int, int, int, int],
    thickness: int = 2,
) -> None:
    _fill_rect(buf, width, height, x, y, w, thickness, rgba)
    _fill_rect(buf, width, height, x, y + h - thickness, w, thickness, rgba)
    _fill_rect(buf, width, height, x, y, thickness, h, rgba)
    _fill_rect(buf, width, height, x + w - thickness, y, thickness, h, rgba)


def _draw_line_ortho(
    buf: bytearray,
    width: int,
    height: int,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    rgba: tuple[int, int, int, int],
    thickness: int = 2,
) -> None:
    mx = (x1 + x2) // 2
    t = max(1, thickness)
    half = t // 2
    _fill_rect(buf, width, height, min(x1, mx), y1 - half, abs(mx - x1) + t, t, rgba)
    _fill_rect(buf, width, height, mx - half, min(y1, y2), t, abs(y2 - y1) + t, rgba)
    _fill_rect(buf, width, height, min(mx, x2), y2 - half, abs(x2 - mx) + t, t, rgba)


def _draw_text(
    buf: bytearray,
    width: int,
    height: int,
    x: int,
    y: int,
    text: str,
    rgba: tuple[int, int, int, int],
    scale: int = 1,
) -> None:
    cx = x
    step = 6 * scale
    for ch in text:
        mapped = ch if ch in _GLYPHS else ("*" if ch == "★" else ("X" if ch == "✕" else " "))
        offs = _GLYPHS.get(mapped)
        if offs:
            for dx, dy in offs:
                _fill_rect(buf, width, height, cx + dx * scale, y + dy * scale, scale, scale, rgba)
        cx += step


def render_tree_png(run: Mapping[str, Any]) -> bytes:
    """Render a crisp Murphy Terminal CRT PNG traversal graph using pure stdlib."""
    layout = compute_tree_layout(run)
    raw_w = layout["width"]
    raw_h = layout["height"]
    # Keep extremely large 128-node renders compact & crisp inside <= 2800px canvas height.
    scale_x = 1.0 if raw_w <= 2800 else 2800.0 / raw_w
    scale_y = 1.0 if raw_h <= 2800 else 2800.0 / raw_h
    s = min(scale_x, scale_y)
    w = max(320, int(raw_w * s))
    h = max(200, int(raw_h * s))

    buf = bytearray(_BG_RGBA) * (w * h)
    for gx in range(0, w, 24):
        _fill_rect(buf, w, h, gx, 0, 1, h, _GRID_RGBA)
    for gy in range(0, h, 24):
        _fill_rect(buf, w, h, 0, gy, w, 1, _GRID_RGBA)

    stats = layout["stats"]
    spine_set: set[str] = layout["winning_spine"]
    nodes = run.get("nodes") or {}
    cw = max(120, int(layout["card_w"] * s))
    ch = max(44, int(layout["card_h"] * s))

    _draw_text(buf, w, h, int(MARGIN_X * s), 14, "PANEMOG // DIVERGENCE TRAVERSAL TREE", _ACTIVE_RGBA, scale=2)
    meta_hdr = f"RUN:{run.get('run_id', '')}  NODES:{stats['total']}  PRUNED:{stats['pruned']}  DEPTH:{stats['max_depth']}"
    _draw_text(buf, w, h, int(MARGIN_X * s), 38, meta_hdr[:110], _DIM_RGBA, scale=1)

    for pid, cid in layout["edges"]:
        if pid not in layout["positions"] or cid not in layout["positions"]:
            continue
        px, py = layout["positions"][pid]
        cx, cy = layout["positions"][cid]
        sx, sy = int(px * s) + cw, int(py * s) + ch // 2
        ex, ey = int(cx * s), int(cy * s) + ch // 2
        cnode = nodes.get(cid) or {}
        cst = str(cnode.get("status") or "active")
        in_win = pid in spine_set and cid in spine_set
        rgba = _WIN_RGBA if in_win else (_PRUNED_RGBA if cst == "pruned" else _ACTIVE_RGBA)
        thick = 4 if in_win else 2
        _draw_line_ortho(buf, w, h, sx, sy, ex, ey, rgba, thickness=thick)

    for nid, (rx, ry) in layout["positions"].items():
        x = int(rx * s)
        y = int(ry * s)
        node = nodes.get(nid) or {}
        st = str(node.get("status") or "active")
        in_win = nid in spine_set or st == "crowned"
        border = _WIN_RGBA if in_win else (_PRUNED_RGBA if st == "pruned" else (_PAUSED_RGBA if st == "paused" else _SPLIT_RGBA))
        _fill_rect(buf, w, h, x, y, cw, ch, _CARD_BG_RGBA)
        _stroke_rect(buf, w, h, x, y, cw, ch, border, thickness=3 if in_win else 2)
        prefix = "* " if st == "crowned" else ("X " if st == "pruned" else "")
        line1 = _short_label(f"{prefix}[{nid}] {node.get('title') or nid}", max(12, (cw - 14) // 6))
        badge = _HARNESS_BADGES.get(str(node.get("agent") or "").lower(), str(node.get("agent") or "AG").upper()[:3])
        turns = int(node.get("turn_count") or 0)
        line2 = _short_label(f"[{badge}] t{turns} {st}", max(12, (cw - 14) // 6))
        _draw_text(buf, w, h, x + 8, y + 12, line1, _WIN_RGBA if in_win else _TEXT_RGBA, scale=1)
        _draw_text(buf, w, h, x + 8, y + 32, line2, _PRUNED_RGBA if st == "pruned" else _DIM_RGBA, scale=1)

    win_path = " -> ".join(stats["spine"]) if stats["spine"] else "IN PROGRESS"
    _draw_text(buf, w, h, int(MARGIN_X * s), max(16, h - 22), f"WINNER: {win_path}"[:110], _WIN_RGBA, scale=1)
    return encode_png_rgba(w, h, bytes(buf))


def _open_file_native(path: Path) -> None:
    if os.environ.get("PANEMOG_NO_OPEN") == "1":
        return
    try:
        sys_name = platform.system().lower()
        opener = "open" if sys_name == "darwin" else "xdg-open"
        subprocess.Popen(
            [opener, str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        pass


def render_and_save_run(
    run: Mapping[str, Any],
    *,
    fmt: str = "all",
    open_png: bool = False,
    color: bool = True,
) -> dict[str, str]:
    """Render ANSI / SVG / PNG traversal artifacts into the run's directory."""
    run_id = str(run.get("run_id") or "run")
    out_dir = run_dir(run_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, str] = {}

    if fmt in ("all", "ansi"):
        result["ansi"] = render_tree_ansi(run, color=color)
    if fmt in ("all", "svg"):
        svg_path = out_dir / "tree.svg"
        svg_path.write_text(render_tree_svg(run), encoding="utf-8")
        result["svg_path"] = str(svg_path)
    if fmt in ("all", "png"):
        png_path = out_dir / "tree.png"
        png_path.write_bytes(render_tree_png(run))
        result["png_path"] = str(png_path)
        if open_png:
            _open_file_native(png_path)
    return result
