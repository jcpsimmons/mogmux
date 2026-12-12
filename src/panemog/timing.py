"""Elapsed duration formatting, status transition timing, and stall detection."""

from __future__ import annotations

import math
import subprocess
import sys
import time
from typing import Any

STALLABLE_STATUSES = frozenset({"working", "waiting"})


def format_elapsed(seconds: float) -> str:
    """Format an elapsed duration in seconds into a compact human-readable string."""
    try:
        val = float(seconds)
    except (TypeError, ValueError):
        return "0s"
    if not math.isfinite(val) or val <= 0:
        return "0s"
    total = int(val)
    if total < 60:
        return f"{total}s"
    if total < 3600:
        return f"{total // 60}m"
    if total < 86400:
        hours = total // 3600
        minutes = (total % 3600) // 60
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    days = total // 86400
    hours = (total % 86400) // 3600
    return f"{days}d {hours}h" if hours else f"{days}d"


def status_age_seconds(
    state: dict[str, Any], *, now: float | None = None
) -> float | None:
    """Return seconds elapsed since the pane entered its current status, or None."""
    if not isinstance(state, dict):
        return None
    raw = state.get("status_since")
    if raw is None or raw == "" or isinstance(raw, bool):
        raw = state.get("updated")
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    try:
        ts = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(ts):
        return None
    cur = time.time() if now is None else float(now)
    if not math.isfinite(cur):
        return None
    return max(0.0, cur - ts)


def is_stalled(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    now: float | None = None,
) -> bool:
    """Return True when a working or waiting pane has exceeded `stall_seconds`."""
    if not isinstance(state, dict):
        return False
    if state.get("status") not in STALLABLE_STATUSES:
        return False
    status_cfg = (cfg or {}).get("status", {})
    raw_threshold = status_cfg.get("stall_seconds", 300)
    if raw_threshold is None or isinstance(raw_threshold, bool):
        return False
    try:
        threshold = float(raw_threshold)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(threshold) or threshold <= 0:
        return False
    age = status_age_seconds(state, now=now)
    if age is None:
        return False
    return age >= threshold


def transition_status(
    state: dict[str, Any],
    new_status: str,
    *,
    now: float | None = None,
) -> None:
    """Set `state['status']` and update `status_since` when status changes or is unset."""
    ts = time.time() if now is None else float(now)
    prev_status = state.get("status")
    since = state.get("status_since")
    if prev_status != new_status or since is None or since == "":
        state["status_since"] = ts
    state["status"] = new_status


def _escape_applescript(text: str) -> str:
    cleaned = str(text).replace("\r", " ").replace("\n", " ").replace("\x00", "")
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')


def send_macos_notification(title: str, message: str) -> bool:
    """Send an optional macOS notification via osascript; fails quietly."""
    if sys.platform != "darwin":
        return False
    script = (
        f'display notification "{_escape_applescript(message)}" '
        f'with title "{_escape_applescript(title)}"'
    )
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return res.returncode == 0
    except Exception:
        return False
