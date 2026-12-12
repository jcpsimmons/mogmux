"""Konami Code detector and Synthworld neon wireframe tunnel easter egg (`mog konami`)."""

from __future__ import annotations

import argparse
import curses
import math
import os
import select
import shutil
import sys
import termios
import time
import tty
from typing import Any, Callable, Sequence, TextIO

from panemog.config import load_config

FPS = 24
DEFAULT_DURATION = 3.8

KONAMI_SEQUENCE: tuple[str, ...] = (
    "UP",
    "UP",
    "DOWN",
    "DOWN",
    "LEFT",
    "RIGHT",
    "LEFT",
    "RIGHT",
    "B",
    "A",
)

# Retro Synthworld 24-bit RGB palette: glowing cyan, hot neon magenta, synth violet, phosphor stars.
_PALETTE: dict[str, tuple[int, int, int]] = {
    "cyan_bright": (0, 255, 245),
    "cyan_mid": (0, 196, 238),
    "cyan_dim": (18, 96, 148),
    "magenta_bright": (255, 42, 212),
    "magenta_mid": (218, 30, 178),
    "magenta_dim": (122, 24, 108),
    "violet_bright": (180, 98, 255),
    "violet_mid": (126, 56, 214),
    "violet_dim": (64, 30, 124),
    "phosphor_hi": (236, 255, 250),
    "phosphor_lo": (118, 138, 182),
    "sun_gold": (255, 192, 74),
    "sun_pink": (255, 72, 148),
}

_CREST_WORDMARK: tuple[str, ...] = (
    "█▄ ▄█ ▄▀▀▄ ▄▀▀▀ █▄ ▄█ █  █ ▀▄▀",
    "█ ▀ █ █  █ █ ▀█ █ ▀ █ █  █  █ ",
    "█   █  ▀▀   ▀▀▀ █   █  ▀▀  ▀ ▀",
)
_MARQUEE_TEXT = "SYNTHWORLD // OVERDRIVE   ✦   PANEMOG 6-UP   ✦   ↑↑↓↓←→←→BA   ✦   "
_STATIC_BANNER = "SYNTHWORLD // OVERDRIVE"
_SKIP_HINT = "[ press any key ]"

_STR_KEY_MAP: dict[str, str] = {
    "UP": "UP",
    "KEY_UP": "UP",
    "↑": "UP",
    "\x1b[A": "UP",
    "\x1bOA": "UP",
    "DOWN": "DOWN",
    "KEY_DOWN": "DOWN",
    "↓": "DOWN",
    "\x1b[B": "DOWN",
    "\x1bOB": "DOWN",
    "LEFT": "LEFT",
    "KEY_LEFT": "LEFT",
    "←": "LEFT",
    "\x1b[D": "LEFT",
    "\x1bOD": "LEFT",
    "RIGHT": "RIGHT",
    "KEY_RIGHT": "RIGHT",
    "→": "RIGHT",
    "\x1b[C": "RIGHT",
    "\x1bOC": "RIGHT",
    "B": "B",
    "A": "A",
}

# Precomputed deterministic sky starfield seeds: (angle_rad, initial_depth, speed_mult).
_STAR_SEEDS: tuple[tuple[float, float, float], ...] = tuple(
    (
        (((i * 2654435761) & 0xFFFF) / 65536.0) * math.tau,
        (((i * 1597334677 + 1013904223) & 0xFFFF) / 65536.0),
        0.65 + (((i * 374761393) & 0xFF) / 255.0) * 0.9,
    )
    for i in range(56)
)

__all__ = [
    "FPS",
    "DEFAULT_DURATION",
    "KONAMI_SEQUENCE",
    "KonamiDetector",
    "render_tunnel_frame",
    "play_konami_tunnel",
    "play_konami_curses",
    "cmd_konami",
]


def _ignored_curses_key(key: int | str | None) -> bool:
    if key is None:
        return True
    if isinstance(key, bool):
        return False
    if isinstance(key, int):
        resize_code = getattr(curses, "KEY_RESIZE", -2)
        return key == -1 or key == resize_code
    return False


def _normalize_key(key: int | str | None) -> str | None:
    """Normalize curses int keycodes and symbolic strings into Konami tokens."""
    if key is None or isinstance(key, bool):
        return None
    if isinstance(key, int):
        int_map = {
            getattr(curses, "KEY_UP", 259): "UP",
            getattr(curses, "KEY_DOWN", 258): "DOWN",
            getattr(curses, "KEY_LEFT", 260): "LEFT",
            getattr(curses, "KEY_RIGHT", 261): "RIGHT",
            ord("b"): "B",
            ord("B"): "B",
            ord("a"): "A",
            ord("A"): "A",
        }
        return int_map.get(key)
    if isinstance(key, str):
        if key in _STR_KEY_MAP:
            return _STR_KEY_MAP[key]
        stripped = key.strip().upper()
        return _STR_KEY_MAP.get(stripped)
    return None


def _compute_lps(seq: Sequence[str]) -> tuple[int, ...]:
    """Build KMP longest-proper-prefix-suffix table for exact partial-overlap fallback."""
    n = len(seq)
    lps = [0] * n
    length = 0
    idx = 1
    while idx < n:
        if seq[idx] == seq[length]:
            length += 1
            lps[idx] = length
            idx += 1
        elif length > 0:
            length = lps[length - 1]
        else:
            lps[idx] = 0
            idx += 1
    return tuple(lps)


class KonamiDetector:
    """KMP-backed state machine detecting the Konami Code (`↑↑↓↓←→←→BA`)."""

    def __init__(self, sequence: Sequence[str] = KONAMI_SEQUENCE) -> None:
        normalized = tuple((_normalize_key(tok) or str(tok).strip().upper()) for tok in sequence)
        if not normalized:
            raise ValueError("KonamiDetector sequence must be non-empty")
        self._sequence: tuple[str, ...] = normalized
        self._lps: tuple[int, ...] = _compute_lps(self._sequence)
        self._pos: int = 0

    @property
    def sequence(self) -> tuple[str, ...]:
        return self._sequence

    @property
    def progress(self) -> int:
        """Current matched prefix depth."""
        return self._pos

    def reset(self) -> None:
        """Reset matched prefix depth to zero."""
        self._pos = 0

    def feed(self, key: int | str | None) -> bool:
        """Advance state machine with a curses key int or symbolic token.

        Ignores idle/resize signals (`None`, `-1`, `curses.KEY_RESIZE`).
        Returns `True` and resets state when the full sequence completes.
        """
        if _ignored_curses_key(key):
            return False

        token = _normalize_key(key)
        if token is None:
            self._pos = 0
            return False

        pos = self._pos
        while pos > 0 and token != self._sequence[pos]:
            pos = self._lps[pos - 1]

        if token == self._sequence[pos]:
            pos += 1

        if pos >= len(self._sequence):
            self._pos = 0
            return True

        self._pos = pos
        return False


def _rgb(color_key: str) -> str:
    r, g, b = _PALETTE[color_key]
    return f"\x1b[38;2;{r};{g};{b}m"


def _set_cell(
    chars: list[list[str]],
    colors: list[list[str | None]],
    x: int,
    y: int,
    ch: str,
    color: str,
    *,
    cols: int,
    rows: int,
) -> None:
    if 0 <= x < cols and 0 <= y < rows:
        chars[y][x] = ch
        colors[y][x] = color


def _draw_diagonal_rail(
    chars: list[list[str]],
    colors: list[list[str | None]],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    ch: str,
    color: str,
    *,
    cols: int,
    rows: int,
) -> None:
    """Draw a crisp 1-cell-per-row perspective guide rail without horizontal stair-stepping."""
    dy = y1 - y0
    steps = abs(dy)
    if steps == 0:
        return
    dx = x1 - x0
    for step in range(1, steps + 1):
        t = step / steps
        x = int(round(x0 + dx * t))
        y = int(round(y0 + dy * t))
        if 0 <= x < cols and 0 <= y < rows and chars[y][x] == " ":
            chars[y][x] = ch
            colors[y][x] = color


def _draw_line(
    chars: list[list[str]],
    colors: list[list[str | None]],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    ch: str,
    color: str,
    *,
    cols: int,
    rows: int,
    skip_existing: bool = False,
) -> None:
    dx = x1 - x0
    dy = y1 - y0
    steps = max(abs(dx), abs(dy))
    if steps == 0:
        if not skip_existing or (0 <= x0 < cols and 0 <= y0 < rows and chars[y0][x0] == " "):
            _set_cell(chars, colors, x0, y0, ch, color, cols=cols, rows=rows)
        return
    for step in range(steps + 1):
        t = step / steps
        x = int(round(x0 + dx * t))
        y = int(round(y0 + dy * t))
        if 0 <= x < cols and 0 <= y < rows:
            if skip_existing and chars[y][x] != " ":
                continue
            chars[y][x] = ch
            colors[y][x] = color


def _draw_tunnel_ring(
    chars: list[list[str]],
    colors: list[list[str | None]],
    *,
    cx: float,
    cy: float,
    rx: int,
    ry: int,
    edge_color: str,
    corner_color: str,
    bright: bool,
    cols: int,
    rows: int,
) -> None:
    if rx < 2 or ry < 1:
        return
    cxi = int(round(cx))
    cyi = int(round(cy))
    x_left = cxi - rx
    x_right = cxi + rx
    y_top = cyi - ry
    y_bot = cyi + ry

    # Chamfered octagonal corners for crisp 80s arcade wireframe feel.
    chamfer_y = max(1, ry // 3) if ry >= 3 else 0
    chamfer_x = max(1, min(rx // 3, chamfer_y * 2)) if chamfer_y > 0 and rx >= 4 else 0

    h_ch = "═" if bright else "─"
    v_ch = "║" if bright else "│"
    corner_ch = "+" if not bright else "✦"

    ix_l = x_left + chamfer_x
    ix_r = x_right - chamfer_x
    iy_t = y_top + chamfer_y
    iy_b = y_bot - chamfer_y

    # Top and bottom horizontal spans
    for x in range(ix_l, ix_r + 1):
        _set_cell(chars, colors, x, y_top, h_ch, edge_color, cols=cols, rows=rows)
        _set_cell(chars, colors, x, y_bot, h_ch, edge_color, cols=cols, rows=rows)

    # Left and right vertical spans
    for y in range(iy_t, iy_b + 1):
        _set_cell(chars, colors, x_left, y, v_ch, edge_color, cols=cols, rows=rows)
        _set_cell(chars, colors, x_right, y, v_ch, edge_color, cols=cols, rows=rows)

    # Four beveled diagonal struts
    if chamfer_x > 0 and chamfer_y > 0:
        _draw_line(chars, colors, x_left, iy_t, ix_l, y_top, "/", edge_color, cols=cols, rows=rows)
        _draw_line(chars, colors, ix_r, y_top, x_right, iy_t, "\\", edge_color, cols=cols, rows=rows)
        _draw_line(chars, colors, x_left, iy_b, ix_l, y_bot, "\\", edge_color, cols=cols, rows=rows)
        _draw_line(chars, colors, ix_r, y_bot, x_right, iy_b, "/", edge_color, cols=cols, rows=rows)

    # Highlight the 8 octagon vertices
    for vx, vy in (
        (ix_l, y_top),
        (ix_r, y_top),
        (ix_l, y_bot),
        (ix_r, y_bot),
        (x_left, iy_t),
        (x_right, iy_t),
        (x_left, iy_b),
        (x_right, iy_b),
    ):
        _set_cell(chars, colors, vx, vy, corner_ch, corner_color, cols=cols, rows=rows)


def _draw_text_centered(
    chars: list[list[str]],
    colors: list[list[str | None]],
    y: int,
    text: str,
    color: str,
    *,
    cols: int,
    rows: int,
) -> None:
    if not (0 <= y < rows) or not text:
        return
    clipped = text[:cols]
    x0 = max(0, (cols - len(clipped)) // 2)
    for offset, ch in enumerate(clipped):
        if x0 + offset >= cols:
            break
        chars[y][x0 + offset] = ch
        colors[y][x0 + offset] = color


def _make_crest_borders(inner_w: int, title_tag: str) -> tuple[str, str]:
    side_len = max(0, inner_w - len(title_tag))
    left_bar = "═" * (side_len // 2)
    right_bar = "═" * (side_len - len(left_bar))
    return f"╔{left_bar}{title_tag}{right_bar}╗", f"╚{'═' * inner_w}╝"


def _marquee_slice(width: int, frame_idx: int, total_frames: int) -> str:
    if width <= 0:
        return ""
    if total_frames <= 1 or frame_idx == 0:
        if len(_STATIC_BANNER) <= width:
            pad_l = (width - len(_STATIC_BANNER)) // 2
            pad_r = width - len(_STATIC_BANNER) - pad_l
            return (" " * pad_l) + _STATIC_BANNER + (" " * pad_r)
        return _STATIC_BANNER[:width]
    buf = _MARQUEE_TEXT * ((width // len(_MARQUEE_TEXT)) + 3)
    offset = frame_idx % len(_MARQUEE_TEXT)
    return buf[offset : offset + width]


def _compose_tunnel_buffer(
    frame_idx: int,
    total_frames: int,
    cols: int,
    rows: int,
    *,
    show_hint: bool = False,
) -> tuple[list[list[str]], list[list[str | None]]]:
    """Build deterministic `(char_grid, palette_key_grid)` for one tunnel frame."""
    cols = max(1, int(cols))
    rows = max(1, int(rows))
    total = max(1, int(total_frames))
    idx = max(0, int(frame_idx))
    t = 0.0 if total <= 1 else (idx / total)

    chars: list[list[str]] = [[" "] * cols for _ in range(rows)]
    colors: list[list[str | None]] = [[None] * cols for _ in range(rows)]

    cx = (cols - 1) / 2.0
    cy = rows * 0.54
    horizon_y = max(0, min(rows - 1, int(round(rows * 0.50))))

    # 1. Perspective starfield in upper sky (and deep background).
    for theta, z0, speed in _STAR_SEEDS:
        z = 1.0 - ((z0 + t * speed * 1.4) % 0.92)
        radial = (1.0 - z) / max(0.14, z)
        sx = int(round(cx + math.cos(theta) * radial * (cols * 0.44)))
        sy = int(round(cy + math.sin(theta) * radial * (rows * 0.44)))
        if 0 <= sx < cols and 0 <= sy < horizon_y:
            if z < 0.25:
                ch, col = ("✦" if ((idx + sx) % 3 == 0) else "*"), "phosphor_hi"
            elif z < 0.55:
                ch, col = "+", "cyan_dim"
            else:
                ch, col = "·", "phosphor_lo"
            _set_cell(chars, colors, sx, sy, ch, col, cols=cols, rows=rows)

    # 2. Synthwave horizon bar + perspective grid floor.
    if rows >= 4:
        for x in range(cols):
            pulse = (x + idx) % 6 == 0
            _set_cell(
                chars,
                colors,
                x,
                horizon_y,
                "═" if cols >= 20 else "-",
                "sun_pink" if pulse else "magenta_mid",
                cols=cols,
                rows=rows,
            )
        # Subtle glowing horizon sun arc behind center vanishing point
        if cols >= 30 and rows >= 12 and horizon_y >= 4:
            sun_rx = min(10, cols // 7)
            sun_ry = min(3, max(1, horizon_y // 4))
            for sy_off in range(1, sun_ry + 1):
                y = horizon_y - sy_off
                half_w = int(round(sun_rx * math.sqrt(max(0.0, 1.0 - (sy_off / (sun_ry + 0.6)) ** 2))))
                sun_col = "sun_gold" if sy_off >= 2 else "sun_pink"
                sun_ch = "░" if sy_off == sun_ry else "▒"
                for x in range(int(round(cx)) - half_w, int(round(cx)) + half_w + 1):
                    _set_cell(chars, colors, x, y, sun_ch, sun_col, cols=cols, rows=rows)

    max_dy = max(1, rows - 1 - horizon_y)
    floor_lanes = (-7.5, -4.6, -2.6, -1.25, 0.0, 1.25, 2.6, 4.6, 7.5)
    grid_speed = t * 4.5
    prev_rung = int((max_dy * 2.8) / 0.5 + grid_speed)

    for y in range(horizon_y + 1, rows):
        dy = y - horizon_y
        depth_frac = dy / max_dy
        u = (max_dy * 2.8) / max(0.5, float(dy)) + grid_speed
        cur_rung = int(u)
        is_h_line = (cur_rung != prev_rung and dy >= 2) or y == rows - 1
        prev_rung = cur_rung

        if depth_frac > 0.65:
            floor_col = "magenta_bright"
            h_char = "─" if cols >= 20 else "-"
        elif depth_frac > 0.30:
            floor_col = "magenta_mid"
            h_char = "─" if cols >= 20 else "-"
        else:
            floor_col = "violet_mid"
            h_char = "·"

        if is_h_line:
            for x in range(cols):
                _set_cell(chars, colors, x, y, h_char, floor_col, cols=cols, rows=rows)

        for lane in floor_lanes:
            if dy <= 1 and abs(lane) > 0.01 and abs(lane) < 2.0:
                continue
            dx = lane * depth_frac * (cols * 0.24)
            gx = int(round(cx + dx))
            if not (0 <= gx < cols):
                continue
            if abs(lane) < 0.01:
                r_ch = "|"
            elif dx < -0.5:
                r_ch = "/"
            else:
                r_ch = "\\"
            cell_ch = "+" if is_h_line else r_ch
            cell_col = "cyan_mid" if (is_h_line and abs(lane) < 0.01) else floor_col
            _set_cell(chars, colors, gx, y, cell_ch, cell_col, cols=cols, rows=rows)

    # 3. Tunnel longitudinal corner rails + zooming geometric wireframe rings.
    if cols >= 16 and rows >= 6:
        cxi = int(round(cx))
        cyi = int(round(cy))
        for tx, ty, rail_ch in (
            (0, 0, "\\"),
            (cols - 1, 0, "/"),
            (0, rows - 1, "/"),
            (cols - 1, rows - 1, "\\"),
        ):
            _draw_diagonal_rail(
                chars,
                colors,
                cxi,
                cyi,
                tx,
                ty,
                rail_ch,
                "violet_dim",
                cols=cols,
                rows=rows,
            )

    num_rings = 7
    rings: list[tuple[float, int]] = []
    for k in range(num_rings):
        raw = ((k / num_rings) - (t * 2.5)) % 1.0
        rings.append((raw, k))
    # Painter's order: draw farthest rings first so foreground rings stay crisp.
    rings.sort(key=lambda item: item[0], reverse=True)

    for raw, k in rings:
        scale = 0.16 / (0.14 + raw * 1.15)
        rx = int(round(scale * cols * 0.56))
        ry = int(round(scale * rows * 0.50))
        if raw < 0.25:
            edge_col = "cyan_bright" if (k % 2 == 0) else "magenta_bright"
            corner_col = "phosphor_hi"
            bright = True
        elif raw < 0.60:
            edge_col = "cyan_mid" if (k % 2 == 0) else "violet_bright"
            corner_col = "cyan_bright"
            bright = False
        else:
            edge_col = "cyan_dim" if (k % 2 == 0) else "violet_dim"
            corner_col = "violet_mid"
            bright = False
        _draw_tunnel_ring(
            chars,
            colors,
            cx=cx,
            cy=cy,
            rx=rx,
            ry=ry,
            edge_color=edge_col,
            corner_color=corner_col,
            bright=bright,
            cols=cols,
            rows=rows,
        )

    # 4. PANEMOG crest + scrolling SYNTHWORLD // OVERDRIVE ribbon.
    crest_lines: list[tuple[str, str]] = []
    x0 = 0
    y0 = 0
    if cols >= 50 and rows >= 20:
        inner_w = min(cols - 6, 46)
        x0 = (cols - (inner_w + 2)) // 2
        y0 = 1
        top_border, bot_border = _make_crest_borders(inner_w, "[ ✦ PANEMOG // KONAMI ✦ ]")
        crest_lines.append((top_border, "cyan_bright"))
        for word_row in _CREST_WORDMARK:
            pad_l = max(0, (inner_w - len(word_row)) // 2)
            pad_r = max(0, inner_w - len(word_row) - pad_l)
            crest_lines.append((f"║{' ' * pad_l}{word_row[:inner_w]}{' ' * pad_r}║", "phosphor_hi"))
        crest_lines.append((f"║{_marquee_slice(inner_w, idx, total)}║", "magenta_bright"))
        crest_lines.append((bot_border, "cyan_bright"))
    elif cols >= 30 and rows >= 9:
        inner_w = min(cols - 4, 34)
        top_border, bot_border = _make_crest_borders(inner_w, "[ PANEMOG ]")
        x0 = max(0, (cols - len(top_border)) // 2)
        y0 = 1 if rows >= 11 else 0
        crest_lines = [
            (top_border, "cyan_bright"),
            (f"║{_marquee_slice(inner_w, idx, total)}║", "magenta_bright"),
            (bot_border, "cyan_bright"),
        ]
    else:
        compact_msg = f"PANEMOG :: {_marquee_slice(max(8, cols - 10), idx, total)}"
        _draw_text_centered(chars, colors, 0, compact_msg, "cyan_bright", cols=cols, rows=rows)

    for row_off, (line_txt, line_col) in enumerate(crest_lines):
        y = y0 + row_off
        if not (0 <= y < rows):
            continue
        for c_off, ch in enumerate(line_txt):
            x = x0 + c_off
            if 0 <= x < cols:
                if ch in ("╔", "╗", "╚", "╝", "═", "║"):
                    cell_col = "cyan_bright"
                elif ch in ("✦", "[", "]"):
                    cell_col = "sun_gold"
                else:
                    cell_col = line_col
                chars[y][x] = ch
                colors[y][x] = cell_col

    if show_hint and rows >= 6 and cols >= len(_SKIP_HINT) + 4:
        _draw_text_centered(chars, colors, rows - 1, _SKIP_HINT, "phosphor_lo", cols=cols, rows=rows)

    return chars, colors


def render_tunnel_frame(
    frame_idx: int,
    total_frames: int,
    cols: int,
    rows: int,
    *,
    use_color: bool = True,
) -> str:
    """Render one deterministic Synthworld wireframe tunnel frame fitting `cols x rows`."""
    cols = max(1, int(cols))
    rows = max(1, int(rows))
    chars, colors = _compose_tunnel_buffer(frame_idx, total_frames, cols, rows, show_hint=False)

    if not use_color:
        out_lines = ["".join(row[:cols]).rstrip() for row in chars]
        # Keep trailing line non-empty when rows >= 1 so splitlines() preserves exact row count.
        if out_lines and out_lines[-1] == "":
            out_lines[-1] = "-" * min(cols, 3) if cols >= 3 else "-"
        return "\n".join(out_lines)

    rendered_lines: list[str] = []
    for y in range(rows):
        row_ch = chars[y]
        row_col = colors[y]
        last_non_space = -1
        for x in range(cols - 1, -1, -1):
            if row_ch[x] != " ":
                last_non_space = x
                break
        if last_non_space < 0:
            if y == rows - 1:
                fill = "-" * min(cols, 3) if cols >= 3 else "-"
                rendered_lines.append(f"{_rgb('magenta_dim')}{fill}\x1b[0m")
            else:
                rendered_lines.append("")
            continue

        buf: list[str] = []
        active_col: str | None = None
        for x in range(last_non_space + 1):
            ch = row_ch[x]
            col = row_col[x]
            if ch == " ":
                if active_col is not None:
                    buf.append("\x1b[0m")
                    active_col = None
                buf.append(" ")
                continue
            if col != active_col:
                if col is None:
                    buf.append("\x1b[0m")
                else:
                    buf.append(_rgb(col))
                active_col = col
            buf.append(ch)
        if active_col is not None:
            buf.append("\x1b[0m")
        rendered_lines.append("".join(buf))

    return "\n".join(rendered_lines)


def _play_konami_audio(cfg: dict[str, Any] | None = None) -> None:
    """Trigger Synthworld Atari `overdrive_6up` and `boot` cues safely (honors PANEMOG_SOUND=0)."""
    try:
        from panemog.atari_sfx import play_cue

        play_cue("overdrive_6up", cfg)
        play_cue("boot", cfg)
    except Exception:
        pass


def _resolve_duration(cfg: dict[str, Any] | None, duration: float | None) -> float:
    if duration is not None:
        return max(0.1, float(duration))
    grid_cfg = (cfg or {}).get("grid", {})
    raw = grid_cfg.get("konami_duration", DEFAULT_DURATION) if isinstance(grid_cfg, dict) else DEFAULT_DURATION
    try:
        val = float(raw)
        if not math.isfinite(val):
            return DEFAULT_DURATION
        return max(0.1, val)
    except (TypeError, ValueError):
        return DEFAULT_DURATION


def _default_key_ready(stdin_fd: int) -> bool:
    try:
        readable, _, _ = select.select([stdin_fd], [], [], 0.0)
        if readable:
            try:
                os.read(stdin_fd, 64)
            except OSError:
                pass
            return True
    except (OSError, ValueError):
        pass
    return False


def play_konami_tunnel(
    cfg: dict[str, Any] | None = None,
    *,
    duration: float | None = None,
    static: bool = False,
    use_color: bool = True,
    sleep_fn: Callable[[float], None] = time.sleep,
    key_ready_fn: Callable[[], bool] | None = None,
    stream: TextIO | None = None,
    size: tuple[int, int] | None = None,
) -> bool:
    """Play (or statically print) the Konami Code Synthworld neon wireframe tunnel."""
    out = stream if stream is not None else sys.stdout
    dur = _resolve_duration(cfg, duration)

    if size is not None:
        cols, rows = max(1, int(size[0])), max(1, int(size[1]))
    else:
        tsize = shutil.get_terminal_size((100, 30))
        cols, rows = max(1, tsize.columns), max(1, tsize.lines)

    if static:
        frame = render_tunnel_frame(0, 1, cols, rows, use_color=use_color)
        out.write(frame + "\n")
        out.flush()
        return True

    total_frames = max(6, int(round(dur * FPS)))
    frame_delay = dur / total_frames

    stdin_fd: int | None = None
    orig_termios = None
    if key_ready_fn is None and sys.stdin.isatty():
        try:
            stdin_fd = sys.stdin.fileno()
            orig_termios = termios.tcgetattr(stdin_fd)
            tty.setcbreak(stdin_fd)
        except (OSError, termios.error):
            orig_termios = None
            stdin_fd = None

    try:
        if stdin_fd is not None:
            while _default_key_ready(stdin_fd):
                pass
        out.write("\x1b[?1049h\x1b[?25l\x1b[2J")
        out.flush()
        _play_konami_audio(cfg)

        for idx in range(total_frames):
            if key_ready_fn is not None:
                if key_ready_fn():
                    break
            elif stdin_fd is not None and idx >= 4 and _default_key_ready(stdin_fd):
                break

            frame = render_tunnel_frame(idx, total_frames, cols, rows, use_color=use_color)
            cleared_lines = "\x1b[K\n".join(frame.split("\n")) + "\x1b[K\x1b[J"
            out.write(f"\x1b[H{cleared_lines}")
            out.flush()

            if idx < total_frames - 1:
                sleep_fn(frame_delay)
    except KeyboardInterrupt:
        pass
    finally:
        if orig_termios is not None and stdin_fd is not None:
            try:
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, orig_termios)
            except (OSError, termios.error):
                pass
        try:
            out.write("\x1b[0m\x1b[?25h\x1b[?1049l")
            out.flush()
        except OSError:
            pass

    return True


def _init_konami_curses_attrs(*, use_color: bool = True) -> dict[str, int]:
    """Initialize Synthworld curses color attributes safely; never raises."""
    attrs: dict[str, int] = {
        "cyan_bright": curses.A_BOLD,
        "cyan_mid": curses.A_NORMAL,
        "cyan_dim": curses.A_DIM,
        "magenta_bright": curses.A_BOLD,
        "magenta_mid": curses.A_NORMAL,
        "magenta_dim": curses.A_DIM,
        "violet_bright": curses.A_BOLD,
        "violet_mid": curses.A_NORMAL,
        "violet_dim": curses.A_DIM,
        "phosphor_hi": curses.A_BOLD,
        "phosphor_lo": curses.A_DIM,
        "sun_gold": curses.A_BOLD,
        "sun_pink": curses.A_BOLD,
    }
    if not use_color:
        return {k: curses.A_NORMAL for k in attrs}

    try:
        if not curses.has_colors():
            return attrs
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK

        max_pairs = getattr(curses, "COLOR_PAIRS", 0)
        base = 20 if max_pairs > 25 else 1
        if max_pairs <= 5:
            return attrs

        if getattr(curses, "COLORS", 8) >= 256:
            fg_cyan, fg_mag, fg_vio, fg_white, fg_gold = 51, 201, 135, 231, 220
        else:
            fg_cyan = curses.COLOR_CYAN
            fg_mag = curses.COLOR_MAGENTA
            fg_vio = curses.COLOR_BLUE
            fg_white = curses.COLOR_WHITE
            fg_gold = curses.COLOR_YELLOW

        curses.init_pair(base + 0, fg_cyan, bg)
        curses.init_pair(base + 1, fg_mag, bg)
        curses.init_pair(base + 2, fg_vio, bg)
        curses.init_pair(base + 3, fg_white, bg)
        curses.init_pair(base + 4, fg_gold, bg)

        c_cyan = curses.color_pair(base + 0)
        c_mag = curses.color_pair(base + 1)
        c_vio = curses.color_pair(base + 2)
        c_white = curses.color_pair(base + 3)
        c_gold = curses.color_pair(base + 4)

        attrs.update(
            {
                "cyan_bright": c_cyan | curses.A_BOLD,
                "cyan_mid": c_cyan,
                "cyan_dim": c_cyan | curses.A_DIM,
                "magenta_bright": c_mag | curses.A_BOLD,
                "magenta_mid": c_mag,
                "magenta_dim": c_mag | curses.A_DIM,
                "violet_bright": c_vio | curses.A_BOLD,
                "violet_mid": c_vio,
                "violet_dim": c_vio | curses.A_DIM,
                "phosphor_hi": c_white | curses.A_BOLD,
                "phosphor_lo": c_white | curses.A_DIM,
                "sun_gold": c_gold | curses.A_BOLD,
                "sun_pink": c_mag | curses.A_BOLD,
            }
        )
    except Exception:
        pass
    return attrs


def play_konami_curses(
    stdscr: Any,
    cfg: dict[str, Any] | None = None,
    *,
    duration: float | None = None,
    use_color: bool = True,
    sleep_fn: Callable[[float], None] = time.sleep,
    restore_timeout_ms: int | None = None,
) -> bool:
    """Render the Konami neon wireframe tunnel directly inside an active curses `stdscr`."""
    dur = _resolve_duration(cfg, duration)
    total_frames = max(6, int(round(dur * FPS)))
    frame_delay = dur / total_frames

    color_attrs = _init_konami_curses_attrs(use_color=use_color)
    resize_code = getattr(curses, "KEY_RESIZE", -2)

    try:
        curses.curs_set(0)
    except Exception:
        pass

    if hasattr(stdscr, "nodelay"):
        try:
            stdscr.nodelay(True)
        except Exception:
            pass
    flushinp_fn = getattr(curses, "flushinp", None)
    if callable(flushinp_fn):
        try:
            flushinp_fn()
        except Exception:
            pass

    _play_konami_audio(cfg)

    try:
        for idx in range(total_frames):
            try:
                ch = stdscr.getch()
            except Exception:
                ch = -1
            if ch != -1 and ch != resize_code:
                break

            max_y, max_x = stdscr.getmaxyx()
            draw_w = max(1, max_x - 1)
            draw_h = max(1, max_y)
            chars, colors = _compose_tunnel_buffer(
                idx,
                total_frames,
                draw_w,
                draw_h,
                show_hint=True,
            )

            stdscr.erase()
            for y in range(min(draw_h, max_y)):
                row_ch = chars[y]
                row_col = colors[y]
                x = 0
                while x < draw_w:
                    if row_ch[x] == " ":
                        x += 1
                        continue
                    col_key = row_col[x]
                    start_x = x
                    while x < draw_w and row_ch[x] != " " and row_col[x] == col_key:
                        x += 1
                    chunk = "".join(row_ch[start_x:x])
                    attr = color_attrs.get(col_key or "", curses.A_NORMAL) if use_color else curses.A_NORMAL
                    try:
                        if attr != curses.A_NORMAL:
                            stdscr.addstr(y, start_x, chunk, attr)
                        else:
                            stdscr.addstr(y, start_x, chunk)
                    except curses.error:
                        pass
            stdscr.refresh()

            if idx < total_frames - 1:
                sleep_fn(frame_delay)
    except KeyboardInterrupt:
        pass
    finally:
        if hasattr(stdscr, "nodelay"):
            try:
                stdscr.nodelay(False)
            except Exception:
                pass
        if restore_timeout_ms is not None and hasattr(stdscr, "timeout"):
            try:
                stdscr.timeout(int(restore_timeout_ms))
            except Exception:
                pass

    return True


def cmd_konami(args: argparse.Namespace) -> int:
    """CLI handler for `mog konami`."""
    cfg = load_config(getattr(args, "config", None))
    duration = getattr(args, "duration", None)
    explicit_static = bool(getattr(args, "static", False))
    is_tty = bool(sys.stdin.isatty() and sys.stdout.isatty())
    static = explicit_static or not is_tty
    no_color = bool(getattr(args, "no_color", False)) or bool(os.environ.get("NO_COLOR"))
    if explicit_static:
        use_color = not no_color
    else:
        use_color = (not no_color) and bool(sys.stdout.isatty())
    play_konami_tunnel(cfg, duration=duration, static=static, use_color=use_color)
    return 0
