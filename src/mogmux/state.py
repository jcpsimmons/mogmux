"""Atomic per-pane state persistence and debug logging."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any


def state_dir() -> Path:
    """Return the root cache/state directory for mogmux."""
    env_dir = os.environ.get("MOGMUX_STATE_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".cache" / "mogmux"


def _safe_segment(value: str) -> str:
    cleaned = "".join(c for c in value if c.isalnum() or c in "-_.")
    return cleaned or "default"


def pane_state_path(session: str, pane_id: str) -> Path:
    """Return the JSON state file path for a specific session + pane ID."""
    return (
        state_dir()
        / "panes"
        / _safe_segment(session or "default")
        / f"{_safe_segment(pane_id)}.json"
    )


def load_pane_state(session: str, pane_id: str) -> dict[str, Any]:
    """Load state for a pane; returns empty dict if missing or corrupt."""
    path = pane_state_path(session, pane_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_pane_state(session: str, pane_id: str, state: dict[str, Any]) -> None:
    """Atomically write pane state JSON to disk."""
    path = pane_state_path(session, pane_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def delete_pane_state(session: str, pane_id: str) -> None:
    """Delete a pane's state file if present."""
    try:
        pane_state_path(session, pane_id).unlink()
    except OSError:
        pass


def list_pane_states(session: str | None = None) -> list[dict[str, Any]]:
    """List saved pane state dicts, optionally filtered to one session."""
    root = state_dir() / "panes"
    if not root.is_dir():
        return []
    dirs = [root / _safe_segment(session)] if session else sorted(root.iterdir())
    results: list[dict[str, Any]] = []
    for d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    results.append(data)
            except (OSError, ValueError):
                pass
    return results


def log(msg: str) -> None:
    """Append a timestamped diagnostic line to the mogmux log file."""
    try:
        root = state_dir()
        root.mkdir(parents=True, exist_ok=True)
        with (root / "log").open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass
