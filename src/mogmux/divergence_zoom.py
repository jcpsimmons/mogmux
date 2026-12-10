"""Interactive 3-level Semantic Zoom TUI for Divergence mode (Cards <-> 128-Node Tree)."""

from __future__ import annotations

import curses
import os
import time
from collections.abc import Mapping, Sequence
from typing import Any

from mogmux.divergence import (
    _read_json_safe,
    children_of,
    crown_branch,
    execute_split,
    focus_branch_node,
    live_pane_nodes,
    load_session_run,
    node_depth,
    prune_branch,
    toggle_pause_branch,
    zoom_ipc_path,
)
from mogmux.zellij import go_to_tab_name

STATUS_GLYPHS: dict[str, str] = {
    "active": "●",
    "waiting_split": "⚡",
    "paused": "⏸",
    "split": "◆",
    "pruned": "✕",
    "crowned": "★",
}

_FOOTER_TEXT = (
    "[Wheel/+-] Zoom  [Enter/DblClick] Dive  [x/X] Prune  "
    "[w] Crown  [y] Split  [l] Lock  [Space] Fold  [p] Pruned  [/] Filter  [g] PNG  [q] Back"
)


def _clamp_text(text: str, width: int) -> str:
    if width <= 0:
        return ""
    s = " ".join(str(text or "").split())
    if len(s) <= width:
        return s
    if width == 1:
        return s[:1]
    return s[: width - 1] + "…"


def _node_matches_filter(node: Mapping[str, Any], query: str) -> bool:
    if not query:
        return True
    q = query.strip().lower()
    if not q:
        return True
    haystack = " ".join(
        [
            str(node.get("node_id") or ""),
            str(node.get("title") or ""),
            str(node.get("question") or ""),
            str(node.get("snippet") or ""),
            str(node.get("agent") or ""),
        ]
    ).lower()
    return q in haystack


def build_tree_rows(
    run: Mapping[str, Any],
    *,
    show_pruned: bool = True,
    collapsed: set[str] | None = None,
    filter_query: str = "",
) -> list[dict[str, Any]]:
    """Flatten ``run['nodes']`` into depth-first display rows with Unicode tree prefixes."""
    nodes = run.get("nodes") or {}
    if "root" not in nodes:
        return []
    folded = collapsed or set()
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    query = filter_query.strip()

    def _has_matching_descendant(nid: str) -> bool:
        for cid in children_of(nodes, nid):
            cnode = nodes.get(cid) or {}
            if not show_pruned and str(cnode.get("status") or "") == "pruned":
                continue
            if _node_matches_filter(cnode, query) or _has_matching_descendant(cid):
                return True
        return False

    def _walk(nid: str, prefix: str, is_last: bool, is_root: bool) -> None:
        if nid in seen or nid not in nodes:
            return
        seen.add(nid)
        node = nodes[nid]
        status = str(node.get("status") or "active")
        if not show_pruned and status == "pruned":
            return
        if query and not _node_matches_filter(node, query) and not _has_matching_descendant(nid):
            return

        kids = [
            cid
            for cid in children_of(nodes, nid)
            if cid in nodes and (show_pruned or str(nodes[cid].get("status") or "") != "pruned")
        ]
        if query:
            kids = [
                cid
                for cid in kids
                if _node_matches_filter(nodes[cid], query) or _has_matching_descendant(cid)
            ]

        branch = "" if is_root else (prefix + ("└── " if is_last else "├── "))
        next_prefix = "" if is_root else (prefix + ("    " if is_last else "│   "))
        fold_marker = "+" if (nid in folded and kids) else ("-" if kids else " ")

        rows.append(
            {
                "node_id": nid,
                "depth": node_depth(nid),
                "branch_prefix": branch,
                "fold_marker": fold_marker,
                "has_children": bool(kids),
                "collapsed": nid in folded,
                "status": status,
                "glyph": STATUS_GLYPHS.get(status, "●"),
                "title": str(node.get("title") or nid),
                "agent": str(node.get("agent") or ""),
                "turn_count": int(node.get("turn_count") or 0),
                "snippet": str(node.get("snippet") or ""),
                "question": str(node.get("question") or ""),
                "pane_id": str(node.get("pane_id") or ""),
                "tab_name": str(node.get("tab_name") or ""),
                "prune_reason": str(node.get("prune_reason") or ""),
            }
        )

        if nid in folded:
            return
        for idx, cid in enumerate(kids):
            _walk(cid, next_prefix, idx == len(kids) - 1, False)

    _walk("root", "", True, True)
    return rows


def build_card_grid_layout(
    nodes: Sequence[Mapping[str, Any]],
    width: int,
    height: int,
    *,
    scroll_row: int = 0,
) -> dict[str, Any]:
    """Compute responsive Level-1 summary cards layout for active Divergence panes."""
    eff_w = max(40, width)
    eff_h = max(12, height)
    usable_h = max(6, eff_h - 4)  # header + footer

    cols = 4 if eff_w >= 144 else (3 if eff_w >= 96 else (2 if eff_w >= 56 else 1))
    gap_x = 1
    card_w = max(20, (eff_w - gap_x * (cols + 1)) // cols)
    card_h = 5
    rows_per_page = max(1, usable_h // (card_h + 1))

    total = len(nodes)
    total_grid_rows = max(1, (total + cols - 1) // cols)
    max_scroll = max(0, total_grid_rows - rows_per_page)
    eff_scroll = max(0, min(scroll_row, max_scroll))

    cards: list[dict[str, Any]] = []
    start_idx = eff_scroll * cols
    end_idx = min(total, start_idx + rows_per_page * cols)
    for vis_idx, item in enumerate(nodes[start_idx:end_idx]):
        r = vis_idx // cols
        c = vis_idx % cols
        x = gap_x + c * (card_w + gap_x)
        y = 2 + r * (card_h + 1)
        if y + card_h > eff_h - 2:
            break
        cards.append(
            {
                "node_id": str(item.get("node_id") or ""),
                "x": x,
                "y": y,
                "w": card_w,
                "h": card_h,
                "title": str(item.get("title") or item.get("node_id") or ""),
                "status": str(item.get("status") or "active"),
                "agent": str(item.get("agent") or ""),
                "turn_count": int(item.get("turn_count") or 0),
                "snippet": str(item.get("snippet") or item.get("prompt") or ""),
                "tab_name": str(item.get("tab_name") or ""),
                "pane_id": str(item.get("pane_id") or ""),
            }
        )

    return {
        "cols": cols,
        "card_w": card_w,
        "card_h": card_h,
        "rows_per_page": rows_per_page,
        "total_grid_rows": total_grid_rows,
        "scroll_row": eff_scroll,
        "max_scroll": max_scroll,
        "cards": cards,
    }


def _card_source_nodes(run: Mapping[str, Any], filter_query: str = "") -> list[dict[str, Any]]:
    live = live_pane_nodes(run)
    if not live:
        nodes = run.get("nodes") or {}
        live = [
            dict(n)
            for n in nodes.values()
            if isinstance(n, Mapping) and str(n.get("status") or "") not in ("split", "pruned")
        ]
    if filter_query.strip():
        live = [n for n in live if _node_matches_filter(n, filter_query)]
    return live


def hit_test(hit_rects: Mapping[tuple[int, int, int, int], str], col: int, row: int) -> str | None:
    """Return node ID whose screen rectangle ``(x, y, w, h)`` contains ``(col, row)``."""
    for (x, y, w, h), nid in hit_rects.items():
        if x <= col < x + w and y <= row < y + h:
            return nid
    return None


def _overlay_str(buf: list[list[str]], x: int, y: int, text: str) -> None:
    if y < 0 or y >= len(buf):
        return
    row = buf[y]
    for i, ch in enumerate(text):
        px = x + i
        if 0 <= px < len(row):
            row[px] = ch


def render_zoom_frame_lines(
    run: Mapping[str, Any],
    *,
    level: int = 1,
    width: int = 100,
    height: int = 30,
    selected_id: str = "",
    scroll_y: int = 0,
    show_pruned: bool = True,
    collapsed: set[str] | None = None,
    filter_query: str = "",
) -> tuple[list[str], dict[tuple[int, int, int, int], str]]:
    """Render Level 1 (Card Grid) or Level 2 (128-Node Decision Tree) lines & click hit rects."""
    w = max(40, width)
    h = max(12, height)
    buf = [[" " for _ in range(w)] for _ in range(h)]
    hit_rects: dict[tuple[int, int, int, int], str] = {}

    nodes = run.get("nodes") or {}
    live_count = len(live_pane_nodes(run))
    total_count = len(nodes)
    max_branches = int(run.get("max_branches") or 128)
    session = str(run.get("session") or "diverge")
    mode_tag = str(run.get("mode") or "idea").upper()
    level_label = "L1: CARD GRID" if level == 1 else "L2: DECISION TREE"

    header = (
        f" MOGMUX // DIVERGENCE [{level_label}]  sess={session}  mode={mode_tag}  "
        f"live={live_count}  total={total_count}/{max_branches}"
    )
    if filter_query.strip():
        header += f"  filter=/{filter_query.strip()}/"
    _overlay_str(buf, 0, 0, _clamp_text(header, w).ljust(w))
    _overlay_str(buf, 0, 1, "─" * w)

    if level == 1:
        source = _card_source_nodes(run, filter_query=filter_query)
        layout = build_card_grid_layout(source, w, h, scroll_row=scroll_y)
        cards = layout["cards"]
        if not cards:
            _overlay_str(buf, 2, 3, _clamp_text("No active branch cards match filter. Press [2] for full tree.", w - 4))
        for card in cards:
            cid = card["node_id"]
            cx, cy, cw, ch = card["x"], card["y"], card["w"], card["h"]
            sel = cid == selected_id
            glyph = STATUS_GLYPHS.get(card["status"], "●")
            tl, tr, bl, br, hz, vt = ("╔", "╗", "╚", "╝", "═", "║") if sel else ("╭", "╮", "╰", "╯", "─", "│")
            top_label = f"[{cid}] {card['title']}"
            top_bar = tl + " " + _clamp_text(top_label, cw - 4) + " "
            top_bar += hz * max(0, cw - 1 - len(top_bar)) + tr
            _overlay_str(buf, cx, cy, top_bar[:cw])

            meta = f"{glyph} {card['status']} · {card['agent']} · t{card['turn_count']}"
            if card["tab_name"]:
                meta += f" · {card['tab_name']}"
            line1 = f"{vt} " + _clamp_text(meta, cw - 4).ljust(cw - 4) + f" {vt}"
            _overlay_str(buf, cx, cy + 1, line1[:cw])

            snip = card["snippet"] or "(awaiting agent response)"
            line2 = f"{vt} " + _clamp_text(snip, cw - 4).ljust(cw - 4) + f" {vt}"
            _overlay_str(buf, cx, cy + 2, line2[:cw])

            qhint = "Cmd+Click/Enter: Dive  x: Prune" if sel else ""
            line3 = f"{vt} " + _clamp_text(qhint, cw - 4).ljust(cw - 4) + f" {vt}"
            _overlay_str(buf, cx, cy + 3, line3[:cw])

            bot_bar = bl + hz * max(0, cw - 2) + br
            _overlay_str(buf, cx, cy + 4, bot_bar[:cw])
            hit_rects[(cx, cy, cw, ch)] = cid
    else:
        rows = build_tree_rows(
            run,
            show_pruned=show_pruned,
            collapsed=collapsed,
            filter_query=filter_query,
        )
        body_h = max(1, h - 4)
        eff_scroll = max(0, min(scroll_y, max(0, len(rows) - body_h)))
        for idx, row in enumerate(rows[eff_scroll : eff_scroll + body_h]):
            y = 2 + idx
            nid = row["node_id"]
            sel_mark = "▸ " if nid == selected_id else "  "
            fold = f"({row['fold_marker']})" if row["has_children"] else "   "
            meta = f" [{row['agent']} t{row['turn_count']}]"
            if row["status"] == "pruned" and row["prune_reason"]:
                meta += f" ({row['prune_reason']})"
            elif row["snippet"]:
                meta += f" — {row['snippet']}"
            text = (
                f"{sel_mark}{row['branch_prefix']}{row['glyph']} {fold} "
                f"[{nid}] {row['title']}{meta}"
            )
            _overlay_str(buf, 0, y, _clamp_text(text, w - 1))
            hit_rects[(0, y, w, 1)] = nid

    _overlay_str(buf, 0, h - 2, "─" * w)
    _overlay_str(buf, 0, h - 1, _clamp_text(_FOOTER_TEXT, w).ljust(w))
    return ["".join(r) for r in buf], hit_rects


def _init_colors() -> None:
    if not curses.has_colors():
        return
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_CYAN, -1)     # header / borders
    curses.init_pair(2, curses.COLOR_GREEN, -1)    # active / selected
    curses.init_pair(3, curses.COLOR_YELLOW, -1)   # waiting_split / crowned
    curses.init_pair(4, curses.COLOR_RED, -1)      # pruned
    curses.init_pair(5, curses.COLOR_MAGENTA, -1)  # paused


def _color_for_line(line: str, row_idx: int, total_rows: int) -> int:
    if row_idx in (0, total_rows - 1):
        return curses.color_pair(1) | curses.A_BOLD
    if "★" in line or "⚡" in line:
        return curses.color_pair(3) | curses.A_BOLD
    if "✕" in line:
        return curses.color_pair(4)
    if "⏸" in line:
        return curses.color_pair(5)
    if "▸" in line or "╔" in line or "║" in line:
        return curses.color_pair(2) | curses.A_BOLD
    return curses.color_pair(1) if row_idx in (1, total_rows - 2) else 0


def _tag_curses_attr(tag: str) -> int:
    if tag == "gold":
        return curses.color_pair(3) | curses.A_BOLD
    if tag in ("cyan", "hud"):
        return curses.color_pair(1) | curses.A_BOLD
    if tag == "green":
        return curses.color_pair(2) | curses.A_BOLD
    if tag == "amber":
        return curses.color_pair(3)
    if tag == "red":
        return curses.color_pair(4)
    if tag == "magenta":
        return curses.color_pair(5)
    if tag == "grid":
        return curses.color_pair(1) | curses.A_DIM
    if tag == "split":
        return curses.color_pair(2)
    return 0


def _draw_3d_rows(stdscr: Any, lines: list[str], tag_grid: list[list[str]], h: int, w: int) -> None:
    limit_w = max(1, w - 1)
    for r_idx, (line, row_tags) in enumerate(zip(lines[:h], tag_grid[:h])):
        col = 0
        max_c = min(len(line), limit_w)
        while col < max_c:
            tag = row_tags[col] if col < len(row_tags) else ""
            end = col + 1
            while end < max_c and (row_tags[end] if end < len(row_tags) else "") == tag:
                end += 1
            try:
                stdscr.addnstr(r_idx, col, line[col:end], end - col, _tag_curses_attr(tag))
            except curses.error:
                pass
            col = end


def run_zoom_tui(
    session: str,
    *,
    initial_level: int = 3,
    persistent: bool = False,
    mogmux_bin: str = "mog",
    demo_run: Mapping[str, Any] | None = None,
) -> int:
    """Launch interactive curses Semantic Zoom TUI (L1 Cards / L2 Tree / L3 3D Hologram)."""
    from mogmux.divergence_3d import render_3d_frame

    wheel_up = getattr(curses, "BUTTON4_PRESSED", 0)
    wheel_down = getattr(curses, "BUTTON5_PRESSED", 0)
    dbl_click = getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0)
    click_mask = getattr(curses, "BUTTON1_CLICKED", 0) | getattr(curses, "BUTTON1_PRESSED", 0)

    def _main(stdscr: Any) -> int:
        curses.curs_set(0)
        stdscr.keypad(True)
        _init_colors()
        try:
            curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
        except Exception:
            pass

        level = initial_level if initial_level in (1, 2, 3) else 3
        yaw = 0.55
        pitch = 0.32
        cam_dist = 9.8
        auto_orbit = False
        scroll_y = 0
        show_pruned = True
        collapsed: set[str] = set()
        filter_query = ""
        selected_id = ""
        last_ipc_ts = 0.0
        ipc_path = zoom_ipc_path(session)
        local_demo = dict(demo_run) if demo_run is not None else None

        while True:
            stdscr.timeout(75 if (level == 3 and auto_orbit) else 250)
            ipc = _read_json_safe(ipc_path) if local_demo is None else {}
            ipc_ts = float(ipc.get("ts") or 0.0)
            if ipc_ts > last_ipc_ts:
                last_ipc_ts = ipc_ts
                req_level = int(ipc.get("zoom_level") or level)
                level = req_level if req_level in (1, 2, 3) else 3
                scroll_y = 0
                if ipc.get("selected_node"):
                    selected_id = str(ipc["selected_node"])

            run = local_demo if local_demo is not None else load_session_run(session)
            if not run:
                stdscr.erase()
                stdscr.addstr(1, 2, f"Waiting for active Divergence run in session '{session}'...")
                stdscr.refresh()
                ch = stdscr.getch()
                if ch in (ord("q"), 27) and not persistent:
                    return 0
                time.sleep(0.1)
                continue

            h, w = stdscr.getmaxyx()
            if level == 1:
                ordered_ids = [c["node_id"] for c in _card_source_nodes(run, filter_query=filter_query)]
            else:
                ordered_ids = [
                    r["node_id"]
                    for r in build_tree_rows(
                        run,
                        show_pruned=show_pruned,
                        collapsed=collapsed,
                        filter_query=filter_query,
                    )
                ]
            if ordered_ids and selected_id not in ordered_ids:
                selected_id = ordered_ids[0]

            stdscr.erase()
            if level == 3:
                lines, tag_grid, hit_rects = render_3d_frame(
                    run,
                    width=w,
                    height=h,
                    yaw=yaw,
                    pitch=pitch,
                    cam_dist=cam_dist,
                    selected_id=selected_id,
                    show_pruned=show_pruned,
                    auto_orbit=auto_orbit,
                    filter_query=filter_query,
                )
                _draw_3d_rows(stdscr, lines, tag_grid, h, w)
            else:
                lines, hit_rects = render_zoom_frame_lines(
                    run,
                    level=level,
                    width=w,
                    height=h,
                    selected_id=selected_id,
                    scroll_y=scroll_y,
                    show_pruned=show_pruned,
                    collapsed=collapsed,
                    filter_query=filter_query,
                )
                for r_idx, line in enumerate(lines[:h]):
                    attr = _color_for_line(line, r_idx, len(lines))
                    try:
                        stdscr.addnstr(r_idx, 0, line, max(1, w - 1), attr)
                    except curses.error:
                        pass
            stdscr.refresh()

            ch = stdscr.getch()
            if ch == -1:
                if level == 3 and auto_orbit:
                    yaw = (yaw + 0.055) % 6.2831853
                continue

            if ch == curses.KEY_MOUSE:
                try:
                    _, mx, my, _, bstate = curses.getmouse()
                except curses.error:
                    continue
                clicked_id = hit_test(hit_rects, mx, my)
                if wheel_down and (bstate & wheel_down):
                    if level == 3:
                        cam_dist = min(24.0, cam_dist + 0.9)
                    elif level == 1:
                        level = 2
                        scroll_y = 0
                    else:
                        scroll_y = min(max(0, len(ordered_ids) - max(1, h - 4)), scroll_y + 3)
                    continue
                if wheel_up and (bstate & wheel_up):
                    if level == 3:
                        if cam_dist <= 4.6:
                            if clicked_id:
                                selected_id = clicked_id
                            if selected_id and local_demo is None:
                                focus_branch_node(run, selected_id)
                                if not persistent:
                                    return 0
                        else:
                            cam_dist = max(4.2, cam_dist - 0.9)
                    elif level == 2 and scroll_y > 0:
                        scroll_y = max(0, scroll_y - 3)
                    elif level == 2:
                        level = 1
                        scroll_y = 0
                    else:
                        if clicked_id:
                            selected_id = clicked_id
                        if selected_id and local_demo is None:
                            focus_branch_node(run, selected_id)
                            if not persistent:
                                return 0
                    continue
                if clicked_id:
                    was_selected = clicked_id == selected_id
                    selected_id = clicked_id
                    is_dbl = bool(dbl_click and (bstate & dbl_click))
                    is_click = bool(click_mask and (bstate & click_mask))
                    if is_dbl or (level == 3 and was_selected and is_click):
                        if local_demo is None:
                            focus_branch_node(run, selected_id)
                            if not persistent:
                                return 0
                continue

            if ch in (ord("+"), ord("=")):
                if level == 3:
                    if cam_dist <= 4.6 and selected_id and local_demo is None:
                        focus_branch_node(run, selected_id)
                        if not persistent:
                            return 0
                    else:
                        cam_dist = max(4.2, cam_dist - 0.9)
                elif level == 2:
                    level = 1
                    scroll_y = 0
                elif selected_id and local_demo is None:
                    focus_branch_node(run, selected_id)
                    if not persistent:
                        return 0
            elif ch == ord("-"):
                if level == 3:
                    cam_dist = min(24.0, cam_dist + 0.9)
                elif level == 1:
                    level = 2
                    scroll_y = 0
                elif level == 2:
                    level = 3
            elif ch == ord("1"):
                level = 1
                scroll_y = 0
            elif ch == ord("2"):
                level = 2
                scroll_y = 0
            elif ch == ord("3"):
                level = 3
                scroll_y = 0
            elif level == 3 and ch in (curses.KEY_LEFT, ord("a")):
                yaw -= 0.14
            elif level == 3 and ch in (curses.KEY_RIGHT, ord("d")):
                yaw += 0.14
            elif level == 3 and ch in (curses.KEY_UP, ord("e")):
                pitch = max(-1.25, pitch - 0.10)
            elif level == 3 and ch in (curses.KEY_DOWN, ord("c")):
                pitch = min(1.25, pitch + 0.10)
            elif ch in (9, ord("n")) and ordered_ids:  # Tab or n -> next node
                idx = ordered_ids.index(selected_id) if selected_id in ordered_ids else 0
                selected_id = ordered_ids[(idx + 1) % len(ordered_ids)]
            elif ch in (getattr(curses, "KEY_BTAB", -2), ord("N")) and ordered_ids:
                idx = ordered_ids.index(selected_id) if selected_id in ordered_ids else 0
                selected_id = ordered_ids[(idx - 1) % len(ordered_ids)]
            elif level == 3 and ch == ord("o"):
                auto_orbit = not auto_orbit
            elif level == 3 and ch == ord("r"):
                yaw, pitch, cam_dist = 0.55, 0.32, 9.8
            elif ch in (curses.KEY_DOWN, ord("j")) and ordered_ids:
                idx = ordered_ids.index(selected_id) if selected_id in ordered_ids else 0
                idx = min(len(ordered_ids) - 1, idx + 1)
                selected_id = ordered_ids[idx]
                if level == 2 and idx >= scroll_y + max(1, h - 4):
                    scroll_y = idx - max(1, h - 5)
            elif ch in (curses.KEY_UP, ord("k")) and ordered_ids and ch != ord("k"):
                idx = ordered_ids.index(selected_id) if selected_id in ordered_ids else 0
                idx = max(0, idx - 1)
                selected_id = ordered_ids[idx]
                if level == 2 and idx < scroll_y:
                    scroll_y = idx
            elif ch == curses.KEY_LEFT and ordered_ids:
                idx = ordered_ids.index(selected_id) if selected_id in ordered_ids else 0
                selected_id = ordered_ids[max(0, idx - 1)]
            elif ch == curses.KEY_RIGHT and ordered_ids:
                idx = ordered_ids.index(selected_id) if selected_id in ordered_ids else 0
                selected_id = ordered_ids[min(len(ordered_ids) - 1, idx + 1)]
            elif ch in (curses.KEY_ENTER, 10, 13) and selected_id:
                if local_demo is None:
                    focus_branch_node(run, selected_id)
                if not persistent:
                    return 0
            elif ch == ord("x") and selected_id:
                if local_demo is not None:
                    local_demo["nodes"][selected_id]["status"] = "pruned"
                else:
                    prune_branch(run["run_id"], selected_id, subtree=False)
            elif ch == ord("X") and selected_id:
                if local_demo is not None:
                    local_demo["nodes"][selected_id]["status"] = "pruned"
                else:
                    prune_branch(run["run_id"], selected_id, subtree=True)
            elif ch == ord("y") and selected_id and local_demo is None:
                execute_split(run["run_id"], selected_id, mogmux_bin=mogmux_bin)
            elif ch == ord("w") and selected_id:
                if local_demo is not None:
                    for nid, n in local_demo["nodes"].items():
                        if n.get("status") == "crowned":
                            n["status"] = "active"
                    local_demo["nodes"][selected_id]["status"] = "crowned"
                    local_demo["crowned_node_id"] = selected_id
                else:
                    crown_branch(run["run_id"], selected_id, close_losers=True, open_graphic=True)
            elif ch == ord("l") and selected_id and local_demo is None:
                toggle_pause_branch(run["run_id"], selected_id)
            elif ch == ord(" ") and selected_id and level == 2:
                if selected_id in collapsed:
                    collapsed.remove(selected_id)
                else:
                    collapsed.add(selected_id)
            elif ch == ord("p"):
                show_pruned = not show_pruned
            elif ch == ord("g"):
                from mogmux.divergence_render import render_and_save_run

                render_and_save_run(run, fmt="all", open_png=True)
            elif ch == ord("/"):
                curses.echo()
                stdscr.timeout(-1)
                try:
                    stdscr.addnstr(h - 1, 0, "Filter (/): ".ljust(w - 1), max(1, w - 1))
                    stdscr.move(h - 1, 12)
                    raw_q = stdscr.getstr(h - 1, 12, 40)
                    filter_query = raw_q.decode("utf-8", errors="ignore").strip()
                except Exception:
                    pass
                finally:
                    curses.noecho()
                    stdscr.timeout(250)
            elif ch in (ord("q"), 27):
                if filter_query:
                    filter_query = ""
                    continue
                if persistent and local_demo is None:
                    target_tab = str(
                        (run.get("nodes") or {}).get(selected_id, {}).get("tab_name") or "live-1"
                    )
                    go_to_tab_name(session, target_tab)
                else:
                    return 0

    try:
        return int(curses.wrapper(_main))
    except curses.error:
        return 0
    except KeyboardInterrupt:
        return 0
