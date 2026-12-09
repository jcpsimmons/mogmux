"""Fullscreen animated MOGMUX + Gigachad ASCII intro splash."""

from __future__ import annotations

import argparse
import os
import select
import shutil
import sys
import termios
import time
import tty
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


def _pad_center(text: str, width: int) -> str:
    if len(text) >= width:
        return text[:width]
    left = (width - len(text)) // 2
    right = width - len(text) - left
    return (" " * left) + text + (" " * right)


def _compose_scene(
    cols: int, rows: int
) -> tuple[list[str], str, tuple[int, int] | None, tuple[int, int] | None]:
    """Compose centered canvas lines, layout mode, optional glint coord, and portrait origin `(row, col)`."""
    wide_art_w = len(GIGACHAD_ART[0])
    wide_logo_w = len(MOGMUX_LOGO[0])
    gap = 4
    total_wide_w = wide_art_w + gap + wide_logo_w

    content_lines: list[str] = []
    glint_local: tuple[int, int] | None = None
    art_origin: tuple[int, int] | None = None

    if cols >= total_wide_w + 4 and rows >= len(GIGACHAD_ART) + 4:
        # Side-by-side: Gigachad portrait on left, MOGMUX wordmark + tagline on right.
        logo_block = list(MOGMUX_LOGO) + ["", _pad_center(TAGLINE, wide_logo_w), _pad_center(SKIP_HINT, wide_logo_w)]
        top_pad = max(0, (len(GIGACHAD_ART) - len(logo_block)) // 2)
        for i, art_line in enumerate(GIGACHAD_ART):
            logo_idx = i - top_pad
            right = logo_block[logo_idx] if 0 <= logo_idx < len(logo_block) else (" " * wide_logo_w)
            content_lines.append(f"{art_line}{' ' * gap}{right}")
        glint_local = _GLINT_PORTRAIT_POS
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
        mode = "compact"

    if len(content_lines) > rows:
        content_lines = content_lines[:rows]
    return content_lines, mode, glint_local, art_origin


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

    content, _mode, glint_local, art_origin = _compose_scene(cols, rows)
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
    art_w = len(GIGACHAD_ART[0])
    art_h = len(GIGACHAD_ART)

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
                top_px = GIGACHAD_PIXELS[2 * pr][pc]
                bot_px = GIGACHAD_PIXELS[2 * pr + 1][pc]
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

    if static:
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
        out.flush()
        for idx in range(total_frames):
            if key_ready_fn is not None:
                if key_ready_fn():
                    break
            elif stdin_fd is not None and _default_key_ready(stdin_fd):
                break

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
