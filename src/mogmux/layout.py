"""KDL layout generator for arbitrary NxM Zellij agent grids."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mogmux.config import format_pane_title, get_agent_config


def kdl_escape(value: str) -> str:
    """Escape a Python string for double-quoted KDL literals."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def generate_layout_kdl(
    cfg: dict[str, Any],
    mogmux_bin: str,
    cwd: str | Path | None = None,
    slot_cwds: list[str] | None = None,
) -> str:
    """Generate a Zellij KDL layout matching `cfg['grid']['rows']`."""
    grid = cfg.get("grid", {})
    rows: list[list[str]] = grid.get("rows") or [
        ["agy", "agy", "agy"],
        ["claude", "claude", "claude"],
    ]
    compact_bar = bool(grid.get("compact_bar", True))
    frame_style = str(grid.get("frame_style", "full"))
    default_cwd = str(Path(cwd).expanduser().resolve()) if cwd else str(Path.cwd())

    lines: list[str] = ["layout {"]
    if compact_bar:
        lines.extend(
            [
                "    default_tab_template {",
                "        children",
                '        pane size=1 borderless=true {',
                '            plugin location="compact-bar"',
                "        }",
                "    }",
            ]
        )

    def _emit_row(row_agents: list[str], indent: str, slot_start: int) -> int:
        slot = slot_start
        for agent_name in row_agents:
            agent_cfg = get_agent_config(cfg, agent_name)
            label = agent_cfg.get("label", agent_name)
            pane_title = format_pane_title(cfg, agent_name, "", f"{label} · {slot}")
            pane_cwd = default_cwd
            if slot_cwds and slot - 1 < len(slot_cwds) and slot_cwds[slot - 1]:
                pane_cwd = str(Path(slot_cwds[slot - 1]).expanduser().resolve())

            arg_parts = [
                '"_pane"',
                '"--agent"',
                f'"{kdl_escape(agent_name)}"',
                '"--slot"',
                f'"{slot}"',
                '"--cwd"',
                f'"{kdl_escape(pane_cwd)}"',
            ]
            if slot == 1 and frame_style in ("full", "titles", "none"):
                arg_parts.extend(['"--frame-style"', f'"{kdl_escape(frame_style)}"'])

            lines.append(
                f'{indent}pane name="{kdl_escape(pane_title)}" '
                f'command="{kdl_escape(mogmux_bin)}" {{'
            )
            lines.append(f"{indent}    args {' '.join(arg_parts)}")
            lines.append(f"{indent}}}")
            slot += 1
        return slot

    slot = 1
    if len(rows) == 1:
        if len(rows[0]) == 1:
            _emit_row(rows[0], "    ", slot)
        else:
            lines.append('    pane split_direction="vertical" {')
            _emit_row(rows[0], "        ", slot)
            lines.append("    }")
    else:
        lines.append('    pane split_direction="horizontal" {')
        for row in rows:
            if len(row) == 1:
                slot = _emit_row(row, "        ", slot)
            else:
                lines.append('        pane split_direction="vertical" {')
                slot = _emit_row(row, "            ", slot)
                lines.append("        }")
        lines.append("    }")

    lines.append("}")
    return "\n".join(lines) + "\n"
