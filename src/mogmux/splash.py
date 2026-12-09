"""Fullscreen animated MOGMUX + Gigachad ASCII intro splash."""

from __future__ import annotations

import argparse
import base64
import functools
import importlib.resources
import os
import re
import select
import shutil
import subprocess
import sys
import termios
import time
import tty
import zlib
from pathlib import Path
from typing import Any, Callable, TextIO

from mogmux.config import load_config
from mogmux.state import state_dir

FPS = 24
DEFAULT_DURATION = 1.6

# High-contrast chiseled Gigachad portrait (40 cols x 21 rows, 2:1 cell ratio monochrome fallback).
GIGACHAD_ART: tuple[str, ...] = (
    "                 ▄▄▄▄▄▄                 ",
    "             ▄░░░░░░░▒░░░▄▄             ",
    "            ▒▒░░░▒▒▒▒▒▒░░░░▄            ",
    "           ▒▓▓▒▒▒▒▒▓▓▓▒░░░░░            ",
    "           █▓▒▒░░░▒▒▓▓▓▒▒░░░░           ",
    "          ▄▒▒▒▒░░░░▒▒▓▓▓▒░▒▒░           ",
    "          ▒░░▒▓▒░░░▒▓▓▓▓▓▒▓▓▒           ",
    "          ▓▒▒▓▓▓░░▒▒▒▓▓▓▒▒▓▒▒           ",
    "          █▒▒▒░░░░░▒▒░░▒▒▒▓▓            ",
    "           ▒▒▓▒▒▒▒░░░░░░▒▒▒▓            ",
    "           ▒▒▓░░░░░░░░░░▒▒▒▓            ",
    "           ▄▒▒░░░░░░░░░░▒▒▓▓            ",
    "           ▀▒░░░░░░░░░▒▓▓▓▓▓▄           ",
    "            ▀░░░░░░░▒▓▓▓▓▓▓▓▓▓▄▄        ",
    "               ▀█▓▒▒▒▓▓▓▓▓▓▓▓▓▓▒▒▒▒▒▄▄  ",
    "                ██▓▒▒▓▒▒▓▓▓▓▓▓▓▒▒░▒▒▒▒▒▒",
    "              ▄▄███▒▒▒▒▒▓▓▓▓▓▓▓▒░░░░░░▒▒",
    "           ▄▓▓▓▓███▒▒▒▒▒▓▒▒▒▒▒▒▒▒▒▒▒▒▒░░",
    "         ▄██▓▓▒▓███▓░▒▓▒▒▒▒▒▒▒▒▒▒▒▒▒▒░░▒",
    "     ▄▓▓▒▒▒▓█▓▓▓▒▒▒▓▒▓▓▓▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒",
    "▄██▓▓▓▓▒▒▒▓▓▓▓▓▓▒▒▒▒▒▓▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒",
)

# 2x-vertical luminance pixels (40 cols x 42 px -> 21 half-block terminal rows).
_PIXEL_ALPHABET = "0123456789abcdefghijklmnopqrstuv"
_GLINT_PORTRAIT_POS = (9, 13)
GIGACHAD_PIXELS: tuple[str, ...] = (
    "                                        ",
    "                 432435                 ",
    "              20003557545               ",
    "             10010136965458             ",
    "            6322258ab975335             ",
    "            cgbabcehig954545            ",
    "           9licabdgjjib44642            ",
    "           ilfa9abfijie85444            ",
    "           ojeeaa9bhjlhb85226           ",
    "           qida41259gjli95315           ",
    "           jd832147bfikmb5525           ",
    "          823gf30066bijme6bga           ",
    "          e20gj60259ehkmhcnkd           ",
    "          957ekd348eikkjfbkde           ",
    "          jbchlf448dhiji9cmf6           ",
    "          qheifi639dcggf9alge           ",
    "          vddc76421cc799b8jk            ",
    "          ubba424404b25ac8ij            ",
    "           fdb6ce9045069acgk            ",
    "           a8nigb8243035ddek            ",
    "           8anba94032035cbdl            ",
    "           aae222003203576fl            ",
    "            8e411104203439ll            ",
    "           k983000251014elmm            ",
    "           lb520146501ahklnm            ",
    "            f71235622cgiilmnl           ",
    "            e6112213cgghikmnlg          ",
    "             610124agiiiikmnmhfg        ",
    "               fui79gjihjlmnmjfedeee    ",
    "                vtbafjfgjmmnmjhecdcbcd  ",
    "                vve9eiefjlmmnkkc9aabbbbd",
    "                vun9cfcfjllmmlid75689abb",
    "                vspc9dbejkkmllhd6335689a",
    "              npvsng9a9fihikjigc74345678",
    "            nppmutmf989fhdeeddca75567775",
    "           oomjfuvqd88cef8878999abcefc62",
    "          qqkhfgvvth79iba9decbaaabddd826",
    "         opmkhfinnvn7flfgcaba9988aba956c",
    "      mlhegkokifddjm9knnfb89999aabba98be",
    "     ljfcacnomligeafglkfdc99bccbbaa98acd",
    " oonmlifcaekhkjhea9afkfca9addddcbaa99acc",
    "sqoomifcdhjhfegfc977gmfbaaceffdcaa9aaabc",
)

# High-res compressed 80x84 master pixel map for dynamic ANSI fallback in Zellij/SSH.
_MASTER_PIXELS_ZLIB_B64 = (
    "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"
)
_INLINE_IMAGE_TERMS = ("WezTerm", "iTerm.app", "Hyper", "mintty")

# 6-line chiseled block-letter MOGMUX wordmark (48 cols x 6 rows).
MOGMUX_LOGO: tuple[str, ...] = (
    "███╗   ███╗ ██████╗  ██████╗ ███╗   ███╗██╗   ██╗██╗  ██╗",
    "████╗ ████║██╔═══██╗██╔════╝ ████╗ ████║██║   ██║╚██╗██╔╝",
    "██╔████╔██║██║   ██║██║  ███╗██╔████╔██║██║   ██║ ╚███╔╝ ",
    "██║╚██╔╝██║██║   ██║██║   ██║██║╚██╔╝██║██║   ██║ ██╔██╗ ",
    "██║ ╚═╝ ██║╚██████╔╝╚██████╔╝██║ ╚═╝ ██║╚██████╔╝██╔╝ ██╗",
    "╚═╝     ╚═╝ ╚═════╝  ╚═════╝ ╚═╝     ╚═╝ ╚═════╝ ╚═╝  ╚═╝",
)

COMPACT_LOGO: tuple[str, ...] = (
    "█▄ ▄█ ▄▀▀▄ ▄▀▀▀ █▄ ▄█ █  █ ▀▄▀",
    "█ ▀ █ █  █ █ ▀█ █ ▀ █ █  █  █ ",
    "█   █  ▀▀   ▀▀▀ █   █  ▀▀  ▀ ▀",
)

TAGLINE = "6-UP AGENT GRID"
SKIP_HINT = "press any key"
_DISSOLVE_CHARS = "░▒▓█"
PONYSAY_MESSAGE = "welcome to mogmux. i love you."
_ANSI_ESC_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANSI_TOKEN_RE = re.compile(r"(\x1b\[[0-9;?]*[ -/]*[@-~])")


def _strip_ansi(text: str) -> str:
    return _ANSI_ESC_RE.sub("", text)


def _trim_ansi_trailing_spaces(line: str) -> str:
    parts = [p for p in _ANSI_TOKEN_RE.split(line.rstrip("\r\n")) if p]
    while parts:
        tail = parts[-1]
        if _ANSI_ESC_RE.fullmatch(tail):
            parts.pop()
            continue
        stripped = tail.rstrip(" ")
        if stripped:
            parts[-1] = stripped
            break
        parts.pop()
    return "".join(parts)


def _trim_ansi_leading_spaces(line: str, count: int) -> str:
    if count <= 0:
        return line
    rem = count
    out: list[str] = []
    for part in _ANSI_TOKEN_RE.split(line):
        if not part:
            continue
        if _ANSI_ESC_RE.fullmatch(part) or rem == 0:
            out.append(part)
            continue
        i = 0
        while i < len(part) and rem > 0 and part[i] == " ":
            i += 1
            rem -= 1
        if i < len(part):
            out.append(part[i:])
    return "".join(out)


def _truncate_ansi_visible(line: str, max_cols: int) -> str:
    if max_cols <= 0:
        return ""
    vis = 0
    out: list[str] = []
    has_ansi = False
    for part in _ANSI_TOKEN_RE.split(line):
        if not part:
            continue
        if _ANSI_ESC_RE.fullmatch(part):
            out.append(part)
            has_ansi = True
            continue
        take = max(0, min(len(part), max_cols - vis))
        if take > 0:
            out.append(part[:take])
            vis += take
        if vis >= max_cols:
            break
    joined = "".join(out)
    return f"{joined}\x1b[0m" if has_ansi else joined


def _find_ponysay() -> str | None:
    found = shutil.which("ponysay")
    if found:
        return found
    cand = Path.home() / ".local" / "bin" / "ponysay"
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return None


def _use_ponysay_splash(cfg: dict[str, Any] | None) -> bool:
    env_style = os.environ.get("MOGMUX_SPLASH_STYLE")
    if env_style is not None:
        norm = env_style.strip().lower()
        if norm in ("gigachad", "logo", "ascii", "off"):
            return False
        if norm in ("ponysay", "pony"):
            return True
    grid_cfg = (cfg or {}).get("grid", {})
    if isinstance(grid_cfg, dict):
        cfg_style = str(grid_cfg.get("splash_style", "ponysay")).strip().lower()
        if cfg_style in ("gigachad", "logo", "ascii"):
            return False
    return True


def _capture_ponysay(
    message: str = PONYSAY_MESSAGE,
    *,
    use_color: bool = True,
    max_cols: int | None = None,
    max_rows: int | None = None,
) -> list[str] | None:
    ponysay_bin = _find_ponysay()
    if not ponysay_bin:
        return None
    cmd = [ponysay_bin]
    if not use_color:
        cmd.append("--no-color")
    cmd.extend(["--", message])
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    trimmed = [_trim_ansi_trailing_spaces(ln) for ln in proc.stdout.splitlines()]
    while trimmed and not _strip_ansi(trimmed[0]).strip():
        trimmed.pop(0)
    while trimmed and not _strip_ansi(trimmed[-1]).strip():
        trimmed.pop()
    if not trimmed:
        return None

    indents = [
        len(vis) - len(vis.lstrip(" "))
        for ln in trimmed
        for vis in (_strip_ansi(ln),)
        if vis.strip()
    ]
    min_indent = min(indents) if indents else 0
    if min_indent > 0:
        trimmed = [_trim_ansi_leading_spaces(ln, min_indent) for ln in trimmed]

    if max_rows is not None and max_rows > 0 and len(trimmed) > max_rows:
        trimmed = trimmed[:max_rows]

    out: list[str] = []
    for ln in trimmed:
        if max_cols is not None and max_cols > 0 and len(_strip_ansi(ln)) > max_cols:
            ln = _truncate_ansi_visible(ln, max_cols)
        elif use_color and "\x1b[" in ln and not ln.endswith("\x1b[0m"):
            ln = f"{ln}\x1b[0m"
        out.append(ln)
    return out


@functools.lru_cache(maxsize=1)
def _master_pixels() -> tuple[str, ...]:
    raw = zlib.decompress(base64.b64decode(_MASTER_PIXELS_ZLIB_B64)).decode("ascii")
    return tuple(raw.splitlines())


@functools.lru_cache(maxsize=16)
def _sample_pixels(target_cols: int, target_px_rows: int) -> tuple[str, ...]:
    """Sample high-res 80x84 master pixel map cleanly to any target resolution."""
    src = _master_pixels()
    sh = len(src)
    sw = len(src[0])
    out: list[str] = []
    for r in range(target_px_rows):
        sy = min(sh - 1, int((r + 0.5) * sh / target_px_rows))
        srow = src[sy]
        chars = [srow[min(sw - 1, int((c + 0.5) * sw / target_cols))] for c in range(target_cols)]
        out.append("".join(chars))
    return tuple(out)


def _pad_center(text: str, width: int) -> str:
    if len(text) >= width:
        return text[:width]
    left = (width - len(text)) // 2
    right = width - len(text) - left
    return (" " * left) + text + (" " * right)


def _compose_scene(
    cols: int, rows: int, *, use_color: bool = True
) -> tuple[list[str], str, tuple[int, int] | None, tuple[int, int] | None, tuple[str, ...] | None]:
    """Compose centered canvas lines, mode, glint coord, portrait origin, and pixel map."""
    wide_art_w = len(GIGACHAD_ART[0])
    wide_logo_w = len(MOGMUX_LOGO[0])
    gap = 4
    total_wide_w = wide_art_w + gap + wide_logo_w

    content_lines: list[str] = []
    glint_local: tuple[int, int] | None = None
    art_origin: tuple[int, int] | None = None
    art_pixels: tuple[str, ...] | None = None

    if cols >= total_wide_w + 4 and rows >= len(GIGACHAD_ART) + 4:
        # Side-by-side: scale up dynamically inside large color terminals.
        if use_color and cols >= 120 and rows >= 30:
            art_h = min(38, rows - 4)
            art_w = min(76, cols - wide_logo_w - 8, int(round(art_h * 1.92)))
            art_h = max(21, min(art_h, int(round(art_w / 1.92))))
            art_pixels = _sample_pixels(art_w, art_h * 2)
            art_rows: list[str] = []
            for r in range(art_h):
                top_s = art_pixels[2 * r]
                bot_s = art_pixels[2 * r + 1]
                art_rows.append("".join(" " if (top_s[c] == " " and bot_s[c] == " ") else "█" for c in range(art_w)))
            glint_local = (int(round(art_h * _GLINT_PORTRAIT_POS[0] / 21)), int(round(art_w * _GLINT_PORTRAIT_POS[1] / 40)))
        else:
            art_rows = list(GIGACHAD_ART)
            art_pixels = GIGACHAD_PIXELS
            glint_local = _GLINT_PORTRAIT_POS

        logo_block = list(MOGMUX_LOGO) + ["", _pad_center(TAGLINE, wide_logo_w), _pad_center(SKIP_HINT, wide_logo_w)]
        top_pad = max(0, (len(art_rows) - len(logo_block)) // 2)
        for i, art_line in enumerate(art_rows):
            logo_idx = i - top_pad
            right = logo_block[logo_idx] if 0 <= logo_idx < len(logo_block) else (" " * wide_logo_w)
            content_lines.append(f"{art_line}{' ' * gap}{right}")
        art_origin = (0, 0)
        mode = "wide"
    elif cols >= wide_logo_w + 4 and rows >= len(GIGACHAD_ART) + len(MOGMUX_LOGO) + 5:
        # Stacked: Gigachad above full MOGMUX wordmark.
        block_w = max(wide_art_w, wide_logo_w)
        art_c0 = (block_w - wide_art_w) // 2
        for art_line in GIGACHAD_ART:
            content_lines.append(_pad_center(art_line, block_w))
        content_lines.append("")
        for logo_line in MOGMUX_LOGO:
            content_lines.append(_pad_center(logo_line, block_w))
        content_lines.append("")
        content_lines.append(_pad_center(TAGLINE, block_w))
        content_lines.append(_pad_center(SKIP_HINT, block_w))
        glint_local = (_GLINT_PORTRAIT_POS[0], art_c0 + _GLINT_PORTRAIT_POS[1])
        art_origin = (0, art_c0)
        art_pixels = GIGACHAD_PIXELS
        mode = "stacked"
    elif cols >= wide_logo_w + 2 and rows >= len(MOGMUX_LOGO) + 4:
        # Medium-short terminal: wordmark + tagline.
        for logo_line in MOGMUX_LOGO:
            content_lines.append(logo_line)
        content_lines.append("")
        content_lines.append(_pad_center(TAGLINE, wide_logo_w))
        content_lines.append(_pad_center(SKIP_HINT, wide_logo_w))
        glint_local = (1, 12)
        art_origin = None
        art_pixels = None
        mode = "logo"
    else:
        # Compact fallback for tiny panes.
        compact_w = len(COMPACT_LOGO[0])
        for logo_line in COMPACT_LOGO:
            content_lines.append(logo_line[: max(1, cols - 2)])
        if rows >= len(COMPACT_LOGO) + 3:
            content_lines.append(_pad_center(TAGLINE, min(compact_w, max(1, cols - 2))))
        glint_local = None
        art_origin = None
        art_pixels = None
        mode = "compact"

    if len(content_lines) > rows:
        content_lines = content_lines[:rows]
    return content_lines, mode, glint_local, art_origin, art_pixels


def _rgb(r: int, g: int, b: int) -> str:
    return f"\x1b[38;2;{r};{g};{b}m"


def _pixel_rgb(ch: str, shimmer_dist: float | None) -> tuple[int, int, int]:
    lvl = _PIXEL_ALPHABET.index(ch)
    lum = 30.0 + (lvl / 31.0) * 222.0
    r = int(lum * 0.96)
    g = int(lum * 0.99)
    b = min(255, int(lum * 1.05))
    if shimmer_dist is not None:
        if shimmer_dist < 2.2:
            r = min(255, r + 55)
            g = min(255, g + 48)
            b = min(255, b + 20)
        elif shimmer_dist < 5.0:
            r = min(255, r + 24)
            g = min(255, g + 26)
            b = min(255, b + 28)
    return r, g, b


def _color_for_char(
    ch: str,
    *,
    is_tagline: bool,
    is_hint: bool,
    shimmer_dist: float | None,
) -> str:
    if is_hint:
        return "\x1b[2;38;2;128;134;148m"
    if is_tagline:
        if shimmer_dist is not None and shimmer_dist < 4.0:
            return _rgb(245, 210, 120)
        return _rgb(168, 178, 198)
    if shimmer_dist is not None:
        if shimmer_dist < 2.2:
            return _rgb(255, 245, 200)
        if shimmer_dist < 5.0:
            return _rgb(230, 236, 248)
    if ch in ("█", "▀", "▄", "▐", "▌", "╔", "╗", "╚", "╝", "═", "║"):
        return _rgb(228, 234, 244)
    if ch in ("▓",):
        return _rgb(156, 166, 184)
    if ch in ("▒", "░"):
        return _rgb(104, 114, 132)
    return _rgb(212, 220, 234)


def render_splash_frame(
    frame_idx: int,
    total_frames: int,
    cols: int,
    rows: int,
    *,
    use_color: bool = True,
) -> str:
    """Render one deterministic fullscreen splash frame for `(cols, rows)`."""
    cols = max(20, int(cols))
    rows = max(6, int(rows))
    total = max(1, int(total_frames))
    idx = max(0, min(total - 1, int(frame_idx)))
    progress = 1.0 if total == 1 else idx / (total - 1)

    content, _mode, glint_local, art_origin, art_pixels = _compose_scene(
        cols, rows, use_color=use_color
    )
    scene_h = len(content)
    scene_w = max((len(line) for line in content), default=0)
    top_margin = max(0, (rows - scene_h) // 2)
    left_margin = max(0, (cols - scene_w) // 2)

    # Phase 1: 0.00..0.35 scanline reveal
    reveal_frac = min(1.0, progress / 0.35) if progress < 0.35 else 1.0
    reveal_rows = reveal_frac * scene_h

    # Phase 2: 0.35..0.82 diagonal metallic shimmer sweep
    shimmer_pos: float | None = None
    if 0.35 <= progress <= 0.82:
        sweep_t = (progress - 0.35) / 0.47
        span = scene_w + scene_h * 1.4
        shimmer_pos = -6.0 + sweep_t * (span + 12.0)

    show_glint = glint_local is not None and 0.50 <= progress <= 0.68
    px_map = art_pixels if art_pixels is not None else GIGACHAD_PIXELS
    art_w = len(px_map[0])
    art_h = len(px_map) // 2

    lines_out: list[str] = []
    for r in range(rows):
        local_r = r - top_margin
        if not (0 <= local_r < scene_h):
            lines_out.append("")
            continue

        raw_line = content[local_r]
        if local_r > reveal_rows:
            lines_out.append("")
            continue

        edge_dist = reveal_rows - local_r
        dissolving = reveal_frac < 1.0 and edge_dist < 1.15

        is_tagline = TAGLINE in raw_line
        is_hint = SKIP_HINT in raw_line
        if (is_tagline or is_hint) and progress < 0.30:
            lines_out.append("")
            continue

        row_chars = list(raw_line)
        glint_col: int | None = None
        if show_glint and glint_local is not None and local_r == glint_local[0]:
            gc = glint_local[1]
            if 0 <= gc < len(row_chars):
                row_chars[gc] = "✦"
                glint_col = gc

        if not use_color:
            rendered_chars: list[str] = []
            for c_idx, ch in enumerate(row_chars):
                if ch == " ":
                    rendered_chars.append(" ")
                elif dissolving and ((local_r + c_idx + idx) % 3 != 0):
                    rendered_chars.append(_DISSOLVE_CHARS[(c_idx + idx) % len(_DISSOLVE_CHARS)])
                else:
                    rendered_chars.append(ch)
            line_str = ((" " * left_margin) + "".join(rendered_chars)).rstrip()[:cols]
            lines_out.append(line_str)
            continue

        buf: list[str] = [" " * left_margin]
        last_style = ""
        in_art_row = (
            art_origin is not None
            and art_origin[0] <= local_r < art_origin[0] + art_h
        )
        pr = (local_r - art_origin[0]) if (in_art_row and art_origin is not None) else -1
        art_c0 = art_origin[1] if art_origin is not None else 0

        for c_idx, ch in enumerate(row_chars):
            if left_margin + c_idx >= cols:
                break

            shimmer_dist = (
                abs((c_idx + local_r * 1.4) - shimmer_pos)
                if shimmer_pos is not None
                else None
            )

            if in_art_row and art_c0 <= c_idx < art_c0 + art_w:
                pc = c_idx - art_c0
                top_px = px_map[2 * pr][pc]
                bot_px = px_map[2 * pr + 1][pc]
                if top_px == " " and bot_px == " ":
                    if last_style:
                        buf.append("\x1b[0m")
                        last_style = ""
                    buf.append(" ")
                    continue

                if glint_col == c_idx:
                    if bot_px != " ":
                        br, bg, bb = _pixel_rgb(bot_px, shimmer_dist)
                        style = f"\x1b[1;38;2;255;235;140;48;2;{br};{bg};{bb}m"
                    else:
                        style = "\x1b[1;38;2;255;235;140;49m"
                    out_ch = "✦"
                elif dissolving and ((local_r + c_idx + idx) % 3 != 0):
                    sample_px = top_px if top_px != " " else bot_px
                    sr, sg, sb = _pixel_rgb(sample_px, shimmer_dist)
                    style = f"\x1b[38;2;{sr};{sg};{sb};49m"
                    out_ch = _DISSOLVE_CHARS[(c_idx + idx) % len(_DISSOLVE_CHARS)]
                elif top_px != " " and bot_px != " ":
                    tr, tg, tb = _pixel_rgb(top_px, shimmer_dist)
                    br, bg, bb = _pixel_rgb(bot_px, shimmer_dist)
                    style = f"\x1b[38;2;{tr};{tg};{tb};48;2;{br};{bg};{bb}m"
                    out_ch = "▀"
                elif top_px != " ":
                    tr, tg, tb = _pixel_rgb(top_px, shimmer_dist)
                    style = f"\x1b[38;2;{tr};{tg};{tb};49m"
                    out_ch = "▀"
                else:
                    br, bg, bb = _pixel_rgb(bot_px, shimmer_dist)
                    style = f"\x1b[38;2;{br};{bg};{bb};49m"
                    out_ch = "▄"

                if style != last_style:
                    buf.append(style)
                    last_style = style
                buf.append(out_ch)
                if out_ch == "✦":
                    buf.append("\x1b[0m")
                    last_style = ""
                continue

            if ch == " ":
                if last_style:
                    buf.append("\x1b[0m")
                    last_style = ""
                buf.append(" ")
                continue

            out_ch = ch
            if dissolving and ((local_r + c_idx + idx) % 3 != 0):
                out_ch = _DISSOLVE_CHARS[(c_idx + idx) % len(_DISSOLVE_CHARS)]

            if out_ch == "✦":
                style = "\x1b[1;38;2;255;235;140;49m"
            else:
                style = _color_for_char(
                    out_ch,
                    is_tagline=is_tagline,
                    is_hint=is_hint,
                    shimmer_dist=shimmer_dist,
                )
            if style != last_style:
                buf.append(style)
                last_style = style
            buf.append(out_ch)

        if last_style:
            buf.append("\x1b[0m")
        lines_out.append("".join(buf).rstrip())

    return "\n".join(lines_out)


def splash_seen_path() -> Any:
    """Return sentinel file path used when `grid.splash == "first_run"`."""
    return state_dir() / "splash_seen"


def should_play_splash(
    cfg: dict[str, Any],
    *,
    is_new_session: bool,
    no_splash: bool = False,
    is_tty: bool | None = None,
) -> bool:
    """Determine whether the intro splash should play for this launch."""
    if no_splash or os.environ.get("MOGMUX_NO_SPLASH") == "1":
        return False
    tty_ok = (sys.stdout.isatty() and sys.stdin.isatty()) if is_tty is None else is_tty
    if not tty_ok:
        return False

    raw_mode = cfg.get("grid", {}).get("splash", "new_session")
    if raw_mode is False:
        return False
    if raw_mode is True:
        mode = "always"
    else:
        mode = str(raw_mode or "new_session").strip().lower()

    if mode in ("off", "false", "0", "none"):
        return False
    if mode == "always":
        return True
    if mode == "first_run":
        return not splash_seen_path().exists()
    # Default: "new_session"
    return bool(is_new_session)


def _mark_splash_seen() -> None:
    try:
        p = splash_seen_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{time.time():.0f}\n", encoding="utf-8")
    except OSError:
        pass


def _default_key_ready(stdin_fd: int) -> bool:
    try:
        r, _, _ = select.select([stdin_fd], [], [], 0.0)
        if r:
            try:
                os.read(stdin_fd, 64)
            except OSError:
                pass
            return True
    except (OSError, ValueError):
        pass
    return False


def _load_gigachad_png() -> bytes | None:
    """Load packaged masked Gigachad PNG bytes."""
    try:
        data = importlib.resources.files("mogmux").joinpath("assets/gigachad.png").read_bytes()
        if data:
            return data
    except (FileNotFoundError, ModuleNotFoundError, OSError, TypeError):
        pass
    fallback = Path(__file__).resolve().parent / "assets" / "gigachad.png"
    try:
        return fallback.read_bytes()
    except OSError:
        return None


def _inline_image_protocol(
    *, use_color: bool = True, env: dict[str, str] | None = None
) -> str | None:
    """Return ``'osc1337'``, ``'kitty'``, or ``None`` for native Retina splash graphics."""
    e = os.environ if env is None else env
    if not use_color or e.get("MOGMUX_SPLASH_IMAGE") == "0":
        return None
    if any(e.get(k) for k in ("ZELLIJ", "TMUX", "STY")):
        return None
    if e.get("MOGMUX_SPLASH_IMAGE") == "1":
        return "osc1337"
    if e.get("TERM_PROGRAM") in _INLINE_IMAGE_TERMS or any(
        bool(e.get(k)) for k in ("WEZTERM_PANE", "WEZTERM_EXECUTABLE", "ITERM_SESSION_ID")
    ):
        return "osc1337"
    try:
        from mogmux.terminals import detect_terminal

        info = detect_terminal(e)
        proto = str(info.get("image_protocol") or "halfblock")
        if proto in ("kitty", "osc1337"):
            return proto
    except Exception:
        pass
    return None


def supports_inline_image(
    *, use_color: bool = True, env: dict[str, str] | None = None
) -> bool:
    """Return True when terminal natively supports OSC 1337 or Kitty Graphics inline images."""
    return _inline_image_protocol(use_color=use_color, env=env) is not None


def _iterm2_image_seq(png_bytes: bytes, cols: int, rows: int) -> str:
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return (
        f"\x1b]1337;File=name=Z2lnYWNoYWQucG5n;size={len(png_bytes)};"
        f"width={cols};height={rows};preserveAspectRatio=1;inline=1:{b64}\x07"
    )


def _inline_image_seq(
    png_bytes: bytes, cols: int, rows: int, protocol: str | None = None
) -> str:
    if protocol == "kitty":
        from mogmux.terminals import encode_kitty_image

        return encode_kitty_image(png_bytes, cols=cols, rows=rows)
    return _iterm2_image_seq(png_bytes, cols, rows)


def _inline_image_layout(
    cols: int, rows: int, *, logo_h: int
) -> tuple[str, int, int, int, int, int, int, int] | None:
    """Compute 1-based coords `(mode, img_left, img_top, img_cols, img_rows, logo_left, logo_top, total_h)`."""
    logo_w = len(MOGMUX_LOGO[0])
    gap = 4
    if cols >= logo_w + gap + 26 and rows >= 14:
        img_rows = min(rows - 4, 28)
        img_cols = min(cols - logo_w - 8, max(20, int(round(img_rows * 1.92))))
        img_rows = max(12, min(img_rows, int(round(img_cols / 1.92))))
        total_w = img_cols + gap + logo_w
        total_h = max(img_rows, logo_h)
        top_row = max(1, (rows - total_h) // 2 + 1)
        left_col = max(1, (cols - total_w) // 2 + 1)
        img_top = top_row + (total_h - img_rows) // 2
        logo_top = top_row + (total_h - logo_h) // 2
        return ("wide", left_col, img_top, img_cols, img_rows, left_col + img_cols + gap, logo_top, total_h)
    if cols >= logo_w + 2 and rows >= 22:
        img_rows = max(10, min(rows - logo_h - 4, 22))
        img_cols = min(cols - 4, max(20, int(round(img_rows * 1.92))))
        img_rows = max(10, min(img_rows, int(round(img_cols / 1.92))))
        total_h = img_rows + 1 + logo_h
        top_row = max(1, (rows - total_h) // 2 + 1)
        img_left = max(1, (cols - img_cols) // 2 + 1)
        logo_left = max(1, (cols - logo_w) // 2 + 1)
        return ("stacked", img_left, top_row, img_cols, img_rows, logo_left, top_row + img_rows + 1, total_h)
    return None


def _render_logo_block_row(
    line: str,
    r_idx: int,
    total_rows: int,
    frame_idx: int,
    total_frames: int,
    *,
    logo_w: int,
) -> str:
    progress = 1.0 if total_frames <= 1 else max(0, min(total_frames - 1, frame_idx)) / (total_frames - 1)
    reveal_frac = min(1.0, progress / 0.35) if progress < 0.35 else 1.0
    reveal_rows = reveal_frac * total_rows
    if r_idx > reveal_rows:
        return ""
    is_tagline = TAGLINE in line
    is_hint = SKIP_HINT in line
    if (is_tagline or is_hint) and progress < 0.30:
        return ""

    dissolving = reveal_frac < 1.0 and (reveal_rows - r_idx) < 1.15
    shimmer_pos: float | None = None
    if 0.35 <= progress <= 0.82:
        sweep_t = (progress - 0.35) / 0.47
        shimmer_pos = -6.0 + sweep_t * (logo_w + total_rows * 1.4 + 12.0)

    row_chars = list(line)
    if 0.50 <= progress <= 0.68 and r_idx == 1 and 12 < len(row_chars):
        row_chars[12] = "✦"

    buf: list[str] = []
    last_style = ""
    for c_idx, ch in enumerate(row_chars):
        if ch == " ":
            if last_style:
                buf.append("\x1b[0m")
                last_style = ""
            buf.append(" ")
            continue
        out_ch = (
            _DISSOLVE_CHARS[(c_idx + frame_idx) % len(_DISSOLVE_CHARS)]
            if dissolving and ((r_idx + c_idx + frame_idx) % 3 != 0)
            else ch
        )
        if out_ch == "✦":
            style = "\x1b[1;38;2;255;235;140;49m"
        else:
            sdist = abs((c_idx + r_idx * 1.4) - shimmer_pos) if shimmer_pos is not None else None
            style = _color_for_char(out_ch, is_tagline=is_tagline, is_hint=is_hint, shimmer_dist=sdist)
        if style != last_style:
            buf.append(style)
            last_style = style
        buf.append(out_ch)
        if out_ch == "✦":
            buf.append("\x1b[0m")
            last_style = ""
    if last_style:
        buf.append("\x1b[0m")
    return "".join(buf)


def play_splash(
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
    """Play (or statically print) the fullscreen animated MOGMUX + Gigachad splash."""
    out = stream if stream is not None else sys.stdout
    grid_cfg = (cfg or {}).get("grid", {})
    dur = (
        float(duration)
        if duration is not None
        else float(grid_cfg.get("splash_duration", DEFAULT_DURATION))
    )
    dur = max(0.1, dur)

    if size is not None:
        cols, rows = size
    else:
        tsize = shutil.get_terminal_size((100, 32))
        cols, rows = tsize.columns, tsize.lines

    grid_cfg_dict = (cfg or {}).get("grid", {})
    pony_lines = (
        _capture_ponysay(
            PONYSAY_MESSAGE,
            use_color=use_color,
            max_cols=max(20, cols),
            max_rows=max(8, rows - (2 if not static else 0)),
        )
        if _use_ponysay_splash(cfg)
        else None
    )
    if pony_lines is not None:
        block_w = max((len(_strip_ansi(ln)) for ln in pony_lines), default=0)
        left_pad = max(0, (cols - block_w) // 2)
        prefix = " " * left_pad
        display_lines = [f"{prefix}{ln}" for ln in pony_lines]
        if not static and len(display_lines) + 2 <= rows:
            hint_pad = max(0, (cols - len(SKIP_HINT)) // 2)
            hint_str = (
                f"\x1b[38;2;120;135;165m{SKIP_HINT}\x1b[0m"
                if use_color
                else SKIP_HINT
            )
            display_lines.extend(["", f"{' ' * hint_pad}{hint_str}"])

        if static:
            out.write("\n".join(display_lines) + "\n")
            out.flush()
            if str(grid_cfg_dict.get("splash", "")).strip().lower() == "first_run":
                _mark_splash_seen()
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

        top_pad = max(0, (rows - len(display_lines)) // 2)
        try:
            out.write("\x1b[?1049h\x1b[?25l\x1b[2J")
            try:
                from mogmux.atari_sfx import play_cue

                play_cue("boot", cfg)
            except Exception:
                pass
            out.flush()

            total_lines = len(display_lines)
            for idx in range(total_frames):
                if key_ready_fn is not None:
                    if key_ready_fn():
                        break
                elif stdin_fd is not None and _default_key_ready(stdin_fd):
                    break

                progress = 1.0 if total_frames <= 1 else idx / (total_frames - 1)
                reveal_n = max(1, min(total_lines, int(round(total_lines * min(1.0, progress / 0.40)))))
                frame_rows = ([""] * top_pad) + display_lines[:reveal_n]
                cleared = "\x1b[K\n".join(frame_rows) + "\x1b[K\x1b[J"
                out.write(f"\x1b[H{cleared}")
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
            if str(grid_cfg_dict.get("splash", "")).strip().lower() == "first_run":
                _mark_splash_seen()
        return True

    logo_w = len(MOGMUX_LOGO[0])
    logo_block = list(MOGMUX_LOGO) + ["", _pad_center(TAGLINE, logo_w)]
    if not static:
        logo_block.append(_pad_center(SKIP_HINT, logo_w))

    img_proto = _inline_image_protocol(use_color=use_color)
    png_bytes = _load_gigachad_png() if img_proto is not None else None
    img_layout = (
        _inline_image_layout(cols, rows, logo_h=len(logo_block))
        if png_bytes is not None
        else None
    )

    if static:
        if png_bytes is not None and img_layout is not None:
            _mode, img_left, img_top, img_cols, img_rows, logo_left, logo_top, total_h = img_layout
            block_top = min(img_top, logo_top)
            img_rel_row = img_top - block_top
            logo_rel_row = logo_top - block_top
            parts = ["\r", "\n" * total_h, f"\x1b[{total_h}A", "\x1b7"]
            if img_rel_row > 0:
                parts.append(f"\x1b[{img_rel_row}B")
            if img_left > 1:
                parts.append(f"\x1b[{img_left - 1}C")
            parts.append(_inline_image_seq(png_bytes, img_cols, img_rows, img_proto))
            for r_idx, row_txt in enumerate(logo_block):
                parts.append("\x1b8")
                row_down = logo_rel_row + r_idx
                if row_down > 0:
                    parts.append(f"\x1b[{row_down}B")
                if logo_left > 1:
                    parts.append(f"\x1b[{logo_left - 1}C")
                parts.append(
                    _render_logo_block_row(row_txt, r_idx, len(logo_block), 1, 1, logo_w=logo_w)
                )
            parts.append(f"\x1b8\x1b[{total_h}B\r\n")
            out.write("".join(parts))
            out.flush()
        else:
            frame = render_splash_frame(1, 1, cols, rows, use_color=use_color)
            out.write(frame + "\n")
            out.flush()
        if str(grid_cfg.get("splash", "")).strip().lower() == "first_run":
            _mark_splash_seen()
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
        out.write("\x1b[?1049h\x1b[?25l\x1b[2J")
        try:
            from mogmux.atari_sfx import play_cue

            play_cue("boot", cfg)
        except Exception:
            pass
        if png_bytes is not None and img_layout is not None:
            _mode, img_left, img_top, img_cols, img_rows, logo_left, logo_top, _total_h = img_layout
            # Emit Retina image once so the animated wordmark never causes image flicker.
            out.write(
                f"\x1b[{img_top};{img_left}H"
                f"{_inline_image_seq(png_bytes, img_cols, img_rows, img_proto)}"
            )
        out.flush()

        for idx in range(total_frames):
            if key_ready_fn is not None:
                if key_ready_fn():
                    break
            elif stdin_fd is not None and _default_key_ready(stdin_fd):
                break

            if png_bytes is not None and img_layout is not None:
                _mode, _il, _it, _ic, _ir, logo_left, logo_top, _th = img_layout
                chunks = [
                    f"\x1b[{logo_top + r_idx};{logo_left}H"
                    f"{_render_logo_block_row(row_txt, r_idx, len(logo_block), idx, total_frames, logo_w=logo_w)}\x1b[0m\x1b[K"
                    for r_idx, row_txt in enumerate(logo_block)
                ]
                out.write("".join(chunks))
                out.flush()
            else:
                frame = render_splash_frame(idx, total_frames, cols, rows, use_color=use_color)
                # Reposition to home and clear each line cleanly to prevent flicker.
                cleared_lines = "\x1b[K\n".join(frame.splitlines()) + "\x1b[K\x1b[J"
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
        if str(grid_cfg.get("splash", "")).strip().lower() == "first_run":
            _mark_splash_seen()

    return True


def cmd_splash(args: argparse.Namespace) -> int:
    """CLI handler for `mog splash`."""
    cfg = load_config(getattr(args, "config", None))
    duration = getattr(args, "duration", None)
    static = bool(getattr(args, "static", False))
    use_color = not bool(getattr(args, "no_color", False))
    play_splash(cfg, duration=duration, static=static, use_color=use_color)
    return 0
