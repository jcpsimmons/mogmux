"""High-visibility pane attention visual cues via Zellij pane color overrides."""

from __future__ import annotations

from typing import Any

from panemog.config import get_agent_config
from panemog.zellij import set_pane_color

ATTENTION_STYLES = frozenset({"light", "pulse", "amber", "none", "title"})
DEFAULT_ATTENTION_BG = "#F5F1E6"
DEFAULT_ATTENTION_FG = "#16181D"
DEFAULT_READY_BG = "#EBF2F7"
DEFAULT_READY_FG = "#16181D"
DEFAULT_AMBER_BG = "#3B2806"


def attention_style(cfg: dict[str, Any]) -> str:
    """Return the normalized ``status.attention_style`` setting."""
    status_cfg = cfg.get("status", {})
    raw = status_cfg.get("attention_style")
    style = str(raw or "light").strip().lower()
    return style if style in ATTENTION_STYLES else "none"


def attention_colors(cfg: dict[str, Any], mode: str) -> tuple[str, str]:
    """Return ``(bg, fg)`` colors for ``mode`` (``'waiting'`` or ``'done'``)."""
    style = attention_style(cfg)
    if style in ("none", "title"):
        return ("", "")

    status_cfg = cfg.get("status", {})
    if style == "amber":
        bg = str(status_cfg.get("waiting_bg") or DEFAULT_AMBER_BG)
        fg = str(status_cfg.get("waiting_fg") or "")
        return (bg, fg)

    if mode == "done":
        raw_ready_bg = status_cfg.get("ready_bg", DEFAULT_READY_BG)
        raw_ready_fg = status_cfg.get("ready_fg", DEFAULT_READY_FG)
        bg = str(raw_ready_bg or status_cfg.get("attention_bg") or DEFAULT_READY_BG)
        fg = str(raw_ready_fg or status_cfg.get("attention_fg") or DEFAULT_READY_FG)
        return (bg, fg)

    if mode == "waiting":
        bg = str(status_cfg.get("attention_bg") or DEFAULT_ATTENTION_BG)
        fg = str(status_cfg.get("attention_fg") or DEFAULT_ATTENTION_FG)
        return (bg, fg)

    return ("", "")


def should_highlight_pane(cfg: dict[str, Any], mode: str, focus_state: str) -> bool:
    """Return True if the pane background/foreground should be highlighted."""
    style = attention_style(cfg)
    if style in ("none", "title"):
        return False

    status_cfg = cfg.get("status", {})
    if mode == "done":
        return bool(status_cfg.get("attention_on_done", True)) and focus_state == "unfocused"

    if mode == "waiting":
        if focus_state == "missing":
            return False
        if bool(status_cfg.get("attention_on_focused", False)):
            return True
        return focus_state == "unfocused"

    return False


def apply_attention_visual(
    cfg: dict[str, Any],
    session: str | None,
    pane_id: str,
    mode: str,
    *,
    active: bool = True,
    agent_name: str = "claude",
    status: str = "idle",
) -> bool:
    """Apply or restore the attention color override for ``pane_id``."""
    if not pane_id:
        return False

    if active:
        bg, fg = attention_colors(cfg, mode)
        if not bg and not fg:
            return False
        return set_pane_color(session, pane_id, bg=bg, fg=fg)

    pane_tint = bool(cfg.get("grid", {}).get("pane_tint", False))
    if not pane_tint or status == "fresh":
        return set_pane_color(session, pane_id, reset=True)

    agent_cfg = get_agent_config(cfg, agent_name)
    if status == "working":
        bg = str(agent_cfg.get("working_bg", "") or agent_cfg.get("idle_bg", ""))
    else:
        bg = str(agent_cfg.get("idle_bg", ""))
    fg = str(agent_cfg.get("fg", ""))
    if not bg and not fg:
        return set_pane_color(session, pane_id, reset=True)
    if not fg:
        # Clear any dark ink attention --fg before re-applying a dark background tint.
        set_pane_color(session, pane_id, reset=True)
    return set_pane_color(session, pane_id, bg=bg, fg=fg)
