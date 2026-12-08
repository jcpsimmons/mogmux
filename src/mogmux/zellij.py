"""Thin wrapper around the Zellij CLI for pane renaming, tinting, and queries."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any

from mogmux.config import format_pane_title, get_agent_config
from mogmux.state import log


def find_zellij() -> str | None:
    """Locate the zellij binary on PATH."""
    return shutil.which("zellij")


def check_zellij() -> tuple[str, str]:
    """Return (binary_path, version_string) or raise RuntimeError if missing."""
    binary = find_zellij()
    if not binary:
        raise RuntimeError(
            "zellij binary not found on PATH. Install Zellij (https://zellij.dev) first."
        )
    res = subprocess.run(
        [binary, "--version"], capture_output=True, text=True, timeout=5
    )
    version = (res.stdout or res.stderr or "").strip()
    return binary, version


def _base_cmd(session: str | None) -> list[str]:
    binary = find_zellij()
    if not binary:
        raise RuntimeError("zellij binary not found")
    cmd = [binary]
    if session:
        cmd.extend(["--session", session])
    return cmd


def _run_quiet(cmd: list[str], timeout: float = 2.0) -> bool:
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        if res.returncode != 0:
            err = (res.stderr or "").strip()
            log(f"zellij cmd failed rc={res.returncode}: {' '.join(cmd)} :: {err}")
            return False
        return True
    except Exception as exc:
        log(f"zellij cmd error: {' '.join(cmd)} :: {exc!r}")
        return False


def rename_pane(session: str | None, pane_id: str, title: str) -> bool:
    """Rename a specific Zellij pane."""
    cmd = _base_cmd(session) + ["action", "rename-pane", "-p", str(pane_id), title]
    return _run_quiet(cmd)


def set_pane_color(
    session: str | None,
    pane_id: str,
    bg: str = "",
    fg: str = "",
    reset: bool = False,
) -> bool:
    """Set or reset a Zellij pane's foreground/background color."""
    cmd = _base_cmd(session) + ["action", "set-pane-color", "-p", str(pane_id)]
    if reset:
        cmd.append("--reset")
        return _run_quiet(cmd)
    if bg:
        cmd.extend(["--bg", bg])
    if fg:
        cmd.extend(["--fg", fg])
    if not bg and not fg:
        return True
    return _run_quiet(cmd)


def set_pane_frame_style(session: str | None, style: str) -> bool:
    """Apply Zellij pane frame style ('full', 'titles', or 'none')."""
    if style not in ("full", "titles", "none"):
        return False
    cmd = _base_cmd(session) + ["action", "set-pane-frame-style", style]
    return _run_quiet(cmd)


def list_sessions() -> list[tuple[str, bool]]:
    """Return list of (session_name, is_exited) from `zellij list-sessions`."""
    binary = find_zellij()
    if not binary:
        return []
    res = subprocess.run(
        [binary, "list-sessions", "--no-formatting"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if res.returncode != 0:
        return []
    sessions: list[tuple[str, bool]] = []
    for raw in (res.stdout or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        name = line.split()[0]
        is_exited = "(EXITED" in line
        sessions.append((name, is_exited))
    return sessions


def delete_session(session: str) -> bool:
    """Delete an exited or active Zellij session cleanly."""
    binary = find_zellij()
    if not binary:
        return False
    return _run_quiet([binary, "delete-session", "--force", session], timeout=5.0)


def list_panes(session: str | None) -> list[dict[str, Any]]:
    """Query `zellij action list-panes -a -j` and return parsed pane objects."""
    cmd = _base_cmd(session) + ["action", "list-panes", "-a", "-j"]
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return []
        data = json.loads(res.stdout or "[]")
        return data if isinstance(data, list) else []
    except Exception:
        return []


def apply_pane_appearance(
    cfg: dict[str, Any],
    session: str | None,
    pane_id: str,
    agent_name: str,
    status: str,
    task_title: str,
) -> None:
    """Update both the Zellij pane title and color tint for the given pane."""
    if not pane_id:
        return
    formatted = format_pane_title(cfg, agent_name, status, task_title)
    rename_pane(session, pane_id, formatted)

    if not cfg.get("grid", {}).get("pane_tint", True):
        return

    agent_cfg = get_agent_config(cfg, agent_name)
    status_cfg = cfg.get("status", {})
    if status == "waiting":
        bg = status_cfg.get("waiting_bg", "") or agent_cfg.get("idle_bg", "")
        fg = status_cfg.get("waiting_fg", "") or agent_cfg.get("fg", "")
    elif status == "working":
        bg = agent_cfg.get("working_bg", "") or agent_cfg.get("idle_bg", "")
        fg = agent_cfg.get("fg", "")
    else:
        bg = agent_cfg.get("idle_bg", "")
        fg = agent_cfg.get("fg", "")
    set_pane_color(session, pane_id, bg=bg, fg=fg)
