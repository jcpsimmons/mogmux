"""Detached background pane-title flasher for waiting/ready agent panes."""

from __future__ import annotations

import time
from typing import Callable

from mogmux.config import format_flash_title, format_pane_title, load_config
from mogmux.state import load_pane_state, log, save_pane_state
from mogmux.timing import is_stalled, send_macos_notification
from mogmux.zellij import pane_focus_state, rename_pane


def run_flasher(
    session: str,
    pane_id: str,
    token: str,
    mode: str = "waiting",
    config_override: str | None = None,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> None:
    """Alternate a pane's Zellij title until its flash token changes or stops.

    Exits immediately when:
    - Pane state disappears or ``flash_token`` changes (another hook fired)
    - The pane disappears from Zellij
    - ``mode == "done"`` and the user focuses the pane
    - ``flash_max_seconds`` elapses (restores resting title before exiting)
    """
    cfg = load_config(config_override)
    status_cfg = cfg.get("status", {})
    interval = max(0.2, float(status_cfg.get("flash_interval", 0.7)))
    max_seconds = float(status_cfg.get("flash_max_seconds", 300))
    try:
        notify_after = float(status_cfg.get("notify_on_waiting_seconds", 0) or 0)
    except (TypeError, ValueError):
        notify_after = 0.0

    started = monotonic_fn()
    tick = 0
    notified = False

    def _restore_and_clear(st: dict) -> None:
        agent = str(st.get("agent") or "claude")
        status = str(st.get("status") or ("waiting" if mode == "waiting" else "idle"))
        title = str(st.get("title") or "")
        resting = format_pane_title(
            cfg, agent, status, title, stalled=is_stalled(cfg, st)
        )
        rename_pane(session, pane_id, resting)
        latest = load_pane_state(session, pane_id)
        if latest and latest.get("flash_token") == token:
            latest.pop("flash_token", None)
            latest.pop("flash_mode", None)
            try:
                save_pane_state(session, pane_id, latest)
            except OSError:
                pass

    try:
        while True:
            st = load_pane_state(session, pane_id)
            if not st or st.get("flash_token") != token:
                return

            focus = pane_focus_state(session, pane_id)
            if focus == "missing":
                return
            if mode == "done" and focus == "focused":
                _restore_and_clear(st)
                return

            elapsed = monotonic_fn() - started
            if (
                mode == "waiting"
                and not notified
                and notify_after > 0
                and elapsed >= notify_after
            ):
                agent = str(st.get("agent") or "claude")
                title = str(st.get("title") or "")
                send_macos_notification("mogmux: waiting", f"{agent}: {title}")
                notified = True

            if max_seconds > 0 and elapsed >= max_seconds:
                _restore_and_clear(st)
                return

            latest = load_pane_state(session, pane_id)
            if not latest or latest.get("flash_token") != token:
                return
            st = latest

            agent = str(st.get("agent") or "claude")
            status = str(st.get("status") or ("waiting" if mode == "waiting" else "idle"))
            title = str(st.get("title") or "")

            if tick % 2 == 0:
                frame = format_flash_title(cfg, agent, mode, title)
            else:
                frame = format_pane_title(
                    cfg, agent, status, title, stalled=is_stalled(cfg, st)
                )

            rename_pane(session, pane_id, frame)
            tick += 1
            sleep_fn(interval)
    except Exception as exc:
        log(f"[{session}:{pane_id}] flasher error: {exc!r}")
