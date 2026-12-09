"""Synthwave pixel cyber-pet overlay daemon and ASCII mascot (`mog pet`)."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from mogmux.config import load_config
from mogmux.mouse_clear import parse_session_from_title
from mogmux.mouse_daemon import (
    _build_state_map,
    _filter_active_tab_panes,
    get_frontmost_window_if_owner,
    query_wezterm_active_pane,
)
from mogmux.pet_brain import (
    BEHAVIOR_CHAPTERS,
    PET_ANIMATION_GROUPS,
    PET_ANIMATIONS,
    PetBrain,
    load_pet_brain_state,
    load_pet_memory,
    pet_brain_state_path,
    resolve_companion_tier,
)
from mogmux.state import (
    _safe_segment,
    list_pane_states,
    log,
    normalize_pane_id,
    state_dir,
)
from mogmux.zellij import list_panes, list_sessions, list_tabs

_PET_ACTIONS = ("status", "on", "off", "toggle", "once", "tricks", "trick")
_DEFAULT_SWIFTC = "/usr/bin/swiftc"
PET_BINARY_NAME = "mogmux-pet-overlay"
PET_SOURCE_PATH = Path(__file__).resolve().parent / "assets" / "pet_overlay.swift"


def _find_swiftc() -> str | None:
    """Locate the Swift compiler binary on macOS."""
    if os.path.isfile(_DEFAULT_SWIFTC) and os.access(_DEFAULT_SWIFTC, os.X_OK):
        return _DEFAULT_SWIFTC
    return shutil.which("swiftc")


def pet_binary_path(cache_dir: Path | str | None = None) -> Path:
    """Return the cached compiled overlay binary path."""
    base = Path(cache_dir).expanduser() if cache_dir is not None else state_dir()
    return base / "bin" / PET_BINARY_NAME


def _atomic_write_text(path: Path, text: str, prefix: str) -> None:
    """Write ``text`` atomically to ``path`` via a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def ensure_pet_binary(
    cache_dir: Path | str | None = None,
    *,
    force: bool = False,
    source_path: Path | str | None = None,
) -> Path | None:
    """Compile ``pet_overlay.swift`` into ``cache_dir/bin/mogmux-pet-overlay`` if needed.

    Recompiles only when the cached executable is missing, older than the Swift
    source, its SHA-256 stamp mismatches, or ``force`` is True. Returns ``None``
    quietly on non-macOS systems, missing ``swiftc``, or compile errors.
    """
    if sys.platform != "darwin":
        return None

    src = Path(source_path) if source_path is not None else PET_SOURCE_PATH
    try:
        if not src.is_file():
            log(f"pet overlay skipped: source missing at {src}")
            return None
        src_stat = src.stat()
        source_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    except OSError as exc:
        log(f"pet overlay source read failed: {exc!r}")
        return None

    bin_path = pet_binary_path(cache_dir)
    stamp_path = bin_path.with_suffix(".sha256")

    if not force and bin_path.is_file() and os.access(bin_path, os.X_OK):
        try:
            bin_stat = bin_path.stat()
            stamp_hash = (
                stamp_path.read_text(encoding="utf-8").strip()
                if stamp_path.is_file()
                else None
            )
            hash_ok = stamp_hash is None or stamp_hash == source_hash
            if hash_ok and bin_stat.st_mtime_ns >= src_stat.st_mtime_ns:
                return bin_path
        except OSError:
            pass

    swiftc = _find_swiftc()
    if not swiftc:
        log("pet overlay skipped: swiftc not found")
        return None

    tmp_path = ""
    try:
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=bin_path.parent, prefix=".tmp-pet-bin-")
        os.close(fd)
        res = subprocess.run(
            [swiftc, "-O", str(src), "-o", tmp_path],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode != 0 or not os.path.isfile(tmp_path):
            err = (res.stderr or res.stdout or "").strip()[:300]
            log(f"pet overlay compile failed (rc={res.returncode}): {err}")
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return None

        os.chmod(tmp_path, 0o755)
        os.replace(tmp_path, bin_path)
        _atomic_write_text(stamp_path, f"{source_hash}\n", ".tmp-pet-stamp-")
        return bin_path
    except Exception as exc:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        log(f"pet overlay compile error: {exc!r}")
        return None


def _pane_id(pane: dict[str, Any]) -> str:
    """Extract and normalize a pane's ID without dropping integer ``0``."""
    raw = pane.get("id")
    return normalize_pane_id(raw) if raw is not None else ""


def _coerce_state_map(
    states: dict[str, dict[str, Any]] | Sequence[dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """Normalize pane states (dict or sequence) into ``{norm_pane_id: state}``."""
    if not states:
        return {}
    if isinstance(states, dict):
        out: dict[str, dict[str, Any]] = {}
        for key, value in states.items():
            if not isinstance(value, dict):
                continue
            raw_id = value.get("pane_id")
            norm = normalize_pane_id(raw_id if raw_id is not None else key)
            if norm:
                out[norm] = value
        return out
    return _build_state_map(states)


def _grid_dimensions(panes: Sequence[dict[str, Any]]) -> tuple[int, int]:
    """Return total ``(max_col, max_row)`` spanned by Zellij pane coordinates."""
    max_col = 0
    max_row = 0
    for pane in panes:
        try:
            px = int(pane.get("pane_x") or 0)
            py = int(pane.get("pane_y") or 0)
            pw = int(pane.get("pane_columns") or 0)
            ph = int(pane.get("pane_rows") or 0)
        except (TypeError, ValueError):
            continue
        max_col = max(max_col, px + max(0, pw))
        max_row = max(max_row, py + max(0, ph))
    return max_col, max_row


def _pane_screen_rect(
    pane: dict[str, Any],
    win_rect: tuple[float, float, float, float],
    max_col: int,
    max_row: int,
) -> tuple[float, float, float, float]:
    """Map one Zellij pane's grid geometry into global screen ``(l, t, r, b)``."""
    wx, wy, ww, wh = (
        float(win_rect[0]),
        float(win_rect[1]),
        float(win_rect[2]),
        float(win_rect[3]),
    )
    if max_col <= 0 or max_row <= 0:
        return (wx, wy, wx + ww, wy + wh)
    try:
        px = float(pane.get("pane_x") or 0)
        py = float(pane.get("pane_y") or 0)
        pw = float(pane.get("pane_columns") or 0)
        ph = float(pane.get("pane_rows") or 0)
    except (TypeError, ValueError):
        return (wx, wy, wx + ww, wy + wh)
    if pw <= 0 or ph <= 0:
        return (wx, wy, wx + ww, wy + wh)

    left = wx + (px / max_col) * ww
    right = wx + ((px + pw) / max_col) * ww
    top = wy + (py / max_row) * wh
    bottom = wy + ((py + ph) / max_row) * wh
    return (left, top, right, bottom)


def _clamp_to_window(
    x: float,
    y: float,
    win_rect: tuple[float, float, float, float],
) -> tuple[float, float]:
    """Keep the pet sprite center comfortably inside the WezTerm window."""
    wx, wy, ww, wh = (
        float(win_rect[0]),
        float(win_rect[1]),
        float(win_rect[2]),
        float(win_rect[3]),
    )
    pad_x = min(36.0, max(0.0, ww * 0.25))
    pad_top = min(40.0, max(0.0, wh * 0.25))
    pad_bot = min(28.0, max(0.0, wh * 0.25))
    cx = min(max(x, wx + pad_x), wx + ww - pad_x)
    cy = min(max(y, wy + pad_top), wy + wh - pad_bot)
    return (round(cx, 1), round(cy, 1))


def _pane_sort_key(pane: dict[str, Any]) -> tuple[int, int, int, str]:
    """Deterministic top-to-bottom, left-to-right pane ordering."""
    try:
        py = int(pane.get("pane_y") or 0)
    except (TypeError, ValueError):
        py = 0
    try:
        px = int(pane.get("pane_x") or 0)
    except (TypeError, ValueError):
        px = 0
    norm = _pane_id(pane)
    return (py, px, 0 if norm.isdigit() else 1, norm.zfill(8) if norm.isdigit() else norm)


def select_pet_target(
    panes: Sequence[dict[str, Any]],
    states: dict[str, dict[str, Any]] | Sequence[dict[str, Any]] | None,
    front_win_rect: tuple[float, float, float, float] | None,
    now: float = 0.0,
    *,
    tabs: Sequence[dict[str, Any]] | None = None,
    celebrate_until: float = 0.0,
    celebrate_pane_id: str | None = None,
    last_x: float | None = None,
) -> dict[str, Any]:
    """Compute the cyber-pet target coordinates, mood, label, and visibility.

    Priority order:
      1. Unfocused ``waiting`` pane -> top-right edge inside pane (``alert``, ``"!"``)
      2. Unfocused ``done`` flash pane -> top-right edge inside pane (``alert``, ``"READY"``)
      3. Active ``celebrate`` window -> cheer above acknowledged pane (``celebrate``, ``"★"``)
      4. Active ``working`` pane -> gentle patrol along border (``working``)
      5. All idle/fresh -> curl up quietly in bottom-right corner (``idle``)
      6. WezTerm not frontmost (``front_win_rect is None``) -> ``{"hide": True}``
    """
    if (
        front_win_rect is None
        or len(front_win_rect) != 4
        or float(front_win_rect[2]) <= 0
        or float(front_win_rect[3]) <= 0
    ):
        return {
            "x": 0.0,
            "y": 0.0,
            "mood": "idle",
            "label": "",
            "flip": False,
            "hide": True,
            "pane_id": None,
        }

    win_rect = (
        float(front_win_rect[0]),
        float(front_win_rect[1]),
        float(front_win_rect[2]),
        float(front_win_rect[3]),
    )
    state_map = _coerce_state_map(states)
    pane_list = [p for p in panes if isinstance(p, dict)]
    tab_list = [t for t in (tabs or []) if isinstance(t, dict)]
    tab_panes, _floating = _filter_active_tab_panes(pane_list, tab_list)

    max_col, max_row = _grid_dimensions(tab_panes or pane_list)
    candidates = sorted(
        (
            p
            for p in tab_panes
            if not p.get("is_plugin") and not p.get("is_suppressed")
        ),
        key=_pane_sort_key,
    )

    def _alert_for_pane(pane: dict[str, Any], label: str) -> dict[str, Any]:
        left, top, right, bottom = _pane_screen_rect(pane, win_rect, max_col, max_row)
        raw_x = right - min(38.0, max(12.0, (right - left) * 0.2))
        raw_y = top + min(42.0, max(12.0, (bottom - top) * 0.25))
        tx, ty = _clamp_to_window(raw_x, raw_y, win_rect)
        flip = (tx < last_x) if last_x is not None else False
        return {
            "x": tx,
            "y": ty,
            "mood": "alert",
            "label": label,
            "flip": bool(flip),
            "hide": False,
            "pane_id": _pane_id(pane) or None,
        }

    # 1. Unfocused waiting pane
    for pane in candidates:
        if pane.get("is_focused"):
            continue
        pid = _pane_id(pane)
        st = state_map.get(pid, {})
        if st.get("status") == "waiting":
            return _alert_for_pane(pane, "!")

    # 2. Unfocused done flash pane
    for pane in candidates:
        if pane.get("is_focused"):
            continue
        pid = _pane_id(pane)
        st = state_map.get(pid, {})
        if st.get("flash_mode") == "done":
            return _alert_for_pane(pane, "READY")

    # Optional brief celebration after clearing / completing an alert
    if now < celebrate_until:
        norm_celebrate = normalize_pane_id(celebrate_pane_id) if celebrate_pane_id else ""
        target_pane = next(
            (
                p
                for p in candidates
                if norm_celebrate and _pane_id(p) == norm_celebrate
            ),
            None,
        )
        if target_pane is not None:
            left, top, right, bottom = _pane_screen_rect(
                target_pane, win_rect, max_col, max_row
            )
            raw_x = (left + right) * 0.5
            raw_y = top + min(44.0, max(14.0, (bottom - top) * 0.28))
            pid_out: str | None = norm_celebrate
        else:
            wx, wy, ww, wh = win_rect
            raw_x = wx + ww - min(48.0, ww * 0.2)
            raw_y = wy + wh - min(36.0, wh * 0.2)
            pid_out = None
        tx, ty = _clamp_to_window(raw_x, raw_y, win_rect)
        return {
            "x": tx,
            "y": ty,
            "mood": "celebrate",
            "label": "★",
            "flip": False,
            "hide": False,
            "pane_id": pid_out,
        }

    # 3. Active working pane -> patrol gently along the bottom border
    working = [
        p
        for p in candidates
        if state_map.get(_pane_id(p), {}).get("status") == "working"
    ]
    if working:
        chosen = next((p for p in working if p.get("is_focused")), working[0])
        left, top, right, bottom = _pane_screen_rect(chosen, win_rect, max_col, max_row)
        span = max(0.0, (right - left) - 72.0)
        cx = (left + right) * 0.5
        wave = math.sin(now * 1.4)
        vel = math.cos(now * 1.4)
        raw_x = cx + wave * (span * 0.38)
        raw_y = bottom - min(28.0, max(10.0, (bottom - top) * 0.2))
        tx, ty = _clamp_to_window(raw_x, raw_y, win_rect)
        return {
            "x": tx,
            "y": ty,
            "mood": "working",
            "label": "",
            "flip": bool(vel < 0.0),
            "hide": False,
            "pane_id": _pane_id(chosen) or None,
        }

    # 4. All idle/fresh -> curl up quietly in bottom-right corner
    wx, wy, ww, wh = win_rect
    tx, ty = _clamp_to_window(
        wx + ww - min(44.0, ww * 0.15),
        wy + wh - min(34.0, wh * 0.15),
        win_rect,
    )
    return {
        "x": tx,
        "y": ty,
        "mood": "idle",
        "label": "",
        "flip": False,
        "hide": False,
        "pane_id": None,
    }


def render_ascii_pet(
    states: dict[str, dict[str, Any]] | Sequence[dict[str, Any]] | None,
    tick: int = 0,
    *,
    celebrate: bool = False,
) -> list[str]:
    """Render a compact 3-line (<= 14 chars wide) ASCII/pixel mascot for ``mog top``."""
    state_map = _coerce_state_map(states)
    values = list(state_map.values())
    frame = int(tick) % 4

    if celebrate or any(st.get("status") == "celebrate" for st in values):
        if frame == 0:
            return [
                " ★ /\\__/\\ ★ ",
                "  ★(^ω^)★   ",
                "   /    \\   ",
            ]
        if frame == 1:
            return [
                " * /\\__/\\ * ",
                "  ★(^ω^)★   ",
                "   \\    /   ",
            ]
        if frame == 2:
            return [
                " ✦ /\\__/\\ ✦ ",
                "  (^ω^) ♪   ",
                "   /|  |\\   ",
            ]
        return [
            " + /\\__/\\ + ",
            "  ★(^▽^)★   ",
            "   \\    /   ",
        ]

    if any(
        st.get("status") == "waiting" or st.get("flash_mode") == "done"
        for st in values
    ):
        if frame % 2 == 0:
            return [
                "  /\\__/\\ !  ",
                " ( o.o  )   ",
                "  d    b    ",
            ]
        return [
            "  /\\__/\\ !! ",
            " ( O.O  )   ",
            "   b  d     ",
        ]

    if any(st.get("status") == "working" for st in values):
        if frame == 0:
            return [
                "   /\\__/\\   ",
                "  [^.^] ♪   ",
                "   >    <   ",
            ]
        if frame == 1:
            return [
                "   /\\__/\\   ",
                "  [^.^] ♪♪  ",
                "   <    >   ",
            ]
        if frame == 2:
            return [
                "   /\\__/\\   ",
                "  [o.o] ~_  ",
                "   d____b   ",
            ]
        return [
            "   /\\__/\\   ",
            "  [^-^] ♫   ",
            "   >____<   ",
        ]

    if frame == 0:
        return [
            "   /\\__/\\   ",
            "  (-.-) zZ  ",
            "  (______)  ",
        ]
    if frame == 1:
        return [
            "   /\\__/\\   ",
            "  (-.-) zZ  ",
            "   (____)   ",
        ]
    if frame == 2:
        return [
            "   /\\__/\\   ",
            "  (o.o) ·   ",
            "  (______)  ",
        ]
    return [
        "   /\\__/\\   ",
        "  (-ω-) ~   ",
        "  (______)  ",
    ]


def pet_lock_path(session: str) -> Path:
    """Return the flock lock file path for the ``mog pet`` daemon."""
    return state_dir() / f"pet-{_safe_segment(session)}.lock"


def pet_flags_path(session: str) -> Path:
    """Return the runtime toggle JSON file path for ``mog pet``."""
    return state_dir() / f"pet-flags-{_safe_segment(session)}.json"


def pet_trick_path(session: str) -> Path:
    """Return the one-shot trick trigger JSON file path for ``mog pet trick``."""
    return state_dir() / f"pet-trick-{_safe_segment(session)}.json"


def trigger_pet_trick(
    session: str,
    trick_name: str = "random",
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Queue a one-shot animation trick for the running ``mog _pet`` daemon."""
    cleaned = str(trick_name or "random").strip().lower()
    if cleaned == "random" or not cleaned:
        chosen = random.choice(PET_ANIMATIONS)
    elif cleaned in PET_ANIMATIONS:
        chosen = cleaned
    else:
        raise ValueError(
            f"Unknown pet trick {trick_name!r}. Run 'mog pet tricks' to list all {len(PET_ANIMATIONS)}."
        )
    ts = float(now if now is not None else time.time())
    payload = {"trick": chosen, "ts": ts}
    _atomic_write_text(pet_trick_path(session), json.dumps(payload), ".tmp-pet-trick-")
    return payload


def _consume_pet_trick(session: str, *, max_age_sec: float = 15.0) -> str | None:
    """Read and remove a queued one-shot trick if fresh."""
    path = pet_trick_path(session)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        try:
            path.unlink()
        except OSError:
            pass
        if not isinstance(raw, dict):
            return None
        trick = str(raw.get("trick") or "").strip()
        ts = float(raw.get("ts") or 0.0)
        if trick in PET_ANIMATIONS and (time.time() - ts) <= max_age_sec:
            return trick
    except (OSError, ValueError, TypeError):
        pass
    return None


def _acquire_pet_lock(session: str):
    """Acquire an exclusive non-blocking flock for ``session``; return open file or None."""
    lock_path = pet_lock_path(session)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    try:
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()}\n")
        f.flush()
    except OSError:
        pass
    return f


def _probe_pet_lock(session: str) -> tuple[bool, int | None]:
    """Return ``(is_running, pid)`` by probing the non-blocking pet daemon flock."""
    lock_path = pet_lock_path(session)
    if not lock_path.exists():
        return False, None
    try:
        with lock_path.open("a+", encoding="utf-8") as f:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                pid: int | None = None
                try:
                    f.seek(0)
                    raw = f.read().strip()
                    if raw.isdigit():
                        pid = int(raw)
                except OSError:
                    pid = None
                return True, pid
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            return False, None
    except OSError:
        return False, None


def load_pet_enabled(session: str, cfg: dict[str, Any] | None = None) -> bool:
    """Return effective ``pet_enabled`` flag from config + runtime overrides."""
    effective_cfg = cfg if cfg is not None else load_config()
    pet_cfg = effective_cfg.get("pet", {}) if isinstance(effective_cfg, dict) else {}
    enabled = bool(pet_cfg.get("enabled", False)) if isinstance(pet_cfg, dict) else False

    flags_path = pet_flags_path(session)
    if flags_path.is_file():
        try:
            data = json.loads(flags_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("pet_enabled"), bool):
                enabled = data["pet_enabled"]
        except (OSError, ValueError):
            pass
    return enabled


def save_pet_enabled(
    session: str,
    enabled: bool,
    cfg: dict[str, Any] | None = None,
) -> dict[str, bool]:
    """Atomically save runtime ``pet_enabled`` flag for ``session``."""
    _ = cfg
    payload = {"pet_enabled": bool(enabled)}
    path = pet_flags_path(session)
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False), ".tmp-pet-flags-")
    return payload


def ensure_pet_daemon(
    session: str,
    *,
    config_path: str | Path | None = None,
    cfg: dict[str, Any] | None = None,
) -> bool:
    """Ensure a single detached ``mog _pet <session>`` daemon is running on macOS."""
    if sys.platform != "darwin" or os.environ.get("MOGMUX_NO_PET_DAEMON"):
        return False
    effective_cfg = cfg if cfg is not None else load_config(config_path)
    if not load_pet_enabled(session, effective_cfg):
        return False

    running, _pid = _probe_pet_lock(session)
    if running:
        return True

    env = os.environ.copy()
    env["MOGMUX_CHILD"] = "1"
    cmd = [sys.executable, "-m", "mogmux", "_pet", session]
    if config_path:
        cmd.extend(["--config", str(config_path)])
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    return True


def stop_pet_daemon(session: str) -> bool:
    """Stop a running pet daemon for ``session`` via SIGTERM."""
    running, pid = _probe_pet_lock(session)
    if not running or pid is None:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False

    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        still_running, _ = _probe_pet_lock(session)
        if not still_running:
            return True
        time.sleep(0.02)

    still_running, _ = _probe_pet_lock(session)
    return not still_running


def pet_status(
    session: str,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return structured status dict for ``mog pet status``."""
    effective_cfg = cfg if cfg is not None else load_config()
    running, pid = _probe_pet_lock(session)
    enabled = load_pet_enabled(session, effective_cfg)
    bin_path = pet_binary_path()
    mem = load_pet_memory()
    live = load_pet_brain_state(session) or {}
    return {
        "session": session,
        "running": running,
        "pid": pid,
        "enabled": enabled,
        "pet_enabled": enabled,
        "binary_path": str(bin_path),
        "binary_exists": bin_path.is_file() and os.access(bin_path, os.X_OK),
        "platform_supported": sys.platform == "darwin",
        "animation_count": len(PET_ANIMATIONS),
        "chapter": live.get("chapter"),
        "anim": live.get("anim"),
        "circadian": live.get("circadian"),
        "idle_stage": live.get("idle_stage"),
        "energy": live.get("energy"),
        "tier": live.get("tier", resolve_companion_tier(mem)),
        "daily_vibe": live.get("daily_vibe", mem.get("daily_vibe")),
        "days_seen": len(mem.get("days_seen", ())),
        "alerts_resolved": mem.get("alerts_resolved", 0),
        "turns_witnessed": mem.get("turns_witnessed", 0),
    }


def _spawn_overlay(binary_path: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [str(binary_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )


def _send_overlay_cmd(proc: Any, payload: dict[str, Any]) -> bool:
    stdin = getattr(proc, "stdin", None)
    if stdin is None:
        return False
    try:
        stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        stdin.flush()
        return True
    except OSError:
        return False


def _close_overlay(proc: Any) -> None:
    if proc is None:
        return
    stdin = getattr(proc, "stdin", None)
    if stdin is not None:
        try:
            stdin.close()
        except OSError:
            pass
    try:
        proc.wait(timeout=1.0)
        return
    except Exception:
        pass
    try:
        proc.terminate()
        proc.wait(timeout=0.5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _window_for_session(
    session: str,
    owner_hint: str,
    cached_wt_pane: dict[str, Any] | None,
    last_wt_ts: float,
    now: float,
) -> tuple[tuple[float, float, float, float] | None, dict[str, Any] | None, float]:
    """Return frontmost window rect only if WezTerm is active on ``session``."""
    front_rect = get_frontmost_window_if_owner(owner_hint)
    if front_rect is None:
        return None, cached_wt_pane, last_wt_ts

    if last_wt_ts < 0 or (now - last_wt_ts) >= 1.5:
        cached_wt_pane = query_wezterm_active_pane()
        last_wt_ts = now

    if isinstance(cached_wt_pane, dict):
        wt_title = str(
            cached_wt_pane.get("title")
            or cached_wt_pane.get("window_title")
            or ""
        )
        wt_sess = parse_session_from_title(wt_title)
        if wt_sess is not None and wt_sess != session:
            return None, cached_wt_pane, last_wt_ts

    return front_rect, cached_wt_pane, last_wt_ts


def run_pet_daemon(
    session: str,
    cfg: dict[str, Any],
    *,
    max_iterations: int | None = None,
    session_check_interval: float = 5.0,
    spawn_overlay_fn: Callable[[Path], Any] | None = None,
    binary_path: Path | None = None,
) -> int:
    """Run the cyber-pet overlay coordinate feeder daemon loop."""
    lock_file = _acquire_pet_lock(session)
    if lock_file is None:
        return 0

    stop_requested = False

    def _on_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    prev_sigterm = None
    prev_sigint = None
    installed_signals = False
    try:
        prev_sigterm = signal.signal(signal.SIGTERM, _on_signal)
        prev_sigint = signal.signal(signal.SIGINT, _on_signal)
        installed_signals = True
    except ValueError:
        pass

    pet_cfg = cfg.get("pet", {}) if isinstance(cfg, dict) else {}
    owner_hint = str(
        pet_cfg.get("window_owner", "WezTerm") if isinstance(pet_cfg, dict) else "WezTerm"
    )
    spawner = spawn_overlay_fn or _spawn_overlay
    overlay_proc: Any = None
    last_spawn_ts = -10.0

    cached_panes: list[dict[str, Any]] = []
    cached_tabs: list[dict[str, Any]] = []
    cached_states: dict[str, dict[str, Any]] = {}
    cached_wt_pane: dict[str, Any] | None = None

    last_flags_ts = -1.0
    last_panes_ts = -1.0
    last_wt_ts = -1.0
    last_session_ts = time.monotonic()
    last_send_ts = -1.0
    consecutive_session_misses = 0

    prev_alert_panes: set[str] = set()
    prev_working_panes: set[str] = set()
    celebrate_until = 0.0
    celebrate_pane_id: str | None = None
    last_x: float | None = None
    last_payload: dict[str, Any] | None = None
    brain = PetBrain(session=session)

    iterations = 0
    try:
        resolved_bin = binary_path if binary_path is not None else ensure_pet_binary()
        if resolved_bin is None and spawn_overlay_fn is None:
            return 1
        while not stop_requested:
            if max_iterations is not None and iterations >= max_iterations:
                break

            now = time.monotonic()
            if last_flags_ts < 0 or (now - last_flags_ts) >= 0.5:
                if not load_pet_enabled(session, cfg):
                    break
                last_flags_ts = now

            if iterations > 0 and (now - last_session_ts) >= session_check_interval:
                last_session_ts = now
                try:
                    sessions = dict(list_sessions())
                    if session in sessions and not sessions[session]:
                        consecutive_session_misses = 0
                    else:
                        consecutive_session_misses += 1
                except Exception:
                    consecutive_session_misses += 1
                if consecutive_session_misses >= 3:
                    log(f"[{session}] pet daemon stopping: session gone")
                    break

            if overlay_proc is None or overlay_proc.poll() is not None:
                if overlay_proc is not None:
                    _close_overlay(overlay_proc)
                    overlay_proc = None
                if (now - last_spawn_ts) >= 2.0:
                    try:
                        overlay_proc = spawner(resolved_bin)
                        last_spawn_ts = now
                        last_payload = None
                    except Exception as exc:
                        log(f"[{session}] pet overlay spawn failed: {exc!r}")
                        last_spawn_ts = now
                        overlay_proc = None

            front_rect, cached_wt_pane, last_wt_ts = _window_for_session(
                session, owner_hint, cached_wt_pane, last_wt_ts, now
            )

            if front_rect is not None:
                if last_panes_ts < 0 or (now - last_panes_ts) >= 0.35:
                    cached_panes = list_panes(session)
                    cached_tabs = list_tabs(session)
                    cached_states = _build_state_map(list_pane_states(session))
                    last_panes_ts = now

                cur_alerts = {
                    pid
                    for pid, st in cached_states.items()
                    if st.get("status") == "waiting" or st.get("flash_mode") == "done"
                }
                cur_working = {
                    pid
                    for pid, st in cached_states.items()
                    if st.get("status") == "working"
                }
                cleared = prev_alert_panes - cur_alerts
                if cleared:
                    celebrate_until = now + 2.5
                    celebrate_pane_id = sorted(cleared)[0]
                    brain.record_alert_resolved()
                finished_work = prev_working_panes - cur_working
                if finished_work:
                    brain.record_turn_witnessed()
                prev_alert_panes = cur_alerts
                prev_working_panes = cur_working

                target = select_pet_target(
                    cached_panes,
                    cached_states,
                    front_rect,
                    now,
                    tabs=cached_tabs,
                    celebrate_until=celebrate_until,
                    celebrate_pane_id=celebrate_pane_id,
                    last_x=last_x,
                )
                target = brain.step(
                    target,
                    panes=cached_panes,
                    states=cached_states,
                    win_rect=front_rect,
                    now_mono=now,
                )
                if not target.get("hide"):
                    last_x = float(target["x"])
            else:
                target = select_pet_target([], {}, None, now)

            payload: dict[str, Any] = {
                "x": target["x"],
                "y": target["y"],
                "mood": target["mood"],
                "label": target["label"],
                "flip": bool(target["flip"]),
                "hide": bool(target["hide"]),
            }
            for opt_key in ("anim", "chapter", "energy", "tier", "accent"):
                if opt_key in target:
                    payload[opt_key] = target[opt_key]
            queued_trick = _consume_pet_trick(session)
            if queued_trick is not None:
                payload["trick"] = queued_trick
                brain.record_trick()

            if overlay_proc is not None and (
                queued_trick is not None
                or payload != last_payload
                or (now - last_send_ts) >= 0.4
            ):
                if _send_overlay_cmd(overlay_proc, payload):
                    last_payload = payload
                    last_send_ts = now
                else:
                    _close_overlay(overlay_proc)
                    overlay_proc = None

            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                break
            if stop_requested:
                break

            time.sleep(0.1 if front_rect is not None else 0.3)
    finally:
        _close_overlay(overlay_proc)
        if installed_signals:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
                signal.signal(signal.SIGINT, prev_sigint)
            except (ValueError, TypeError):
                pass
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            lock_file.close()
        except OSError:
            pass

    return 0


def _emit_pet_status(
    payload: dict[str, Any],
    use_json: bool,
    message: str | None = None,
) -> None:
    if use_json:
        print(json.dumps(payload, indent=2))
        return
    if message:
        print(message)
        return
    state = "running" if payload.get("running") else "stopped"
    pid_part = f" (pid {payload['pid']})" if payload.get("pid") else ""
    enabled_str = "on" if payload.get("enabled") else "off"
    bin_state = "cached" if payload.get("binary_exists") else "uncompiled"
    print(f"Pet daemon ({payload.get('session')}): {state}{pid_part}")
    print(f"  enabled: {enabled_str}")
    if payload.get("chapter"):
        stage = f" ({payload['idle_stage']})" if payload.get("idle_stage") else ""
        print(
            f"  brain: chapter={payload.get('chapter')}{stage}  "
            f"anim={payload.get('anim')}  vibe={payload.get('daily_vibe')}  "
            f"tier={payload.get('tier')}  days={payload.get('days_seen')}"
        )
    else:
        print(
            f"  brain: vibe={payload.get('daily_vibe')}  tier={payload.get('tier')}  "
            f"days={payload.get('days_seen')}  anims={payload.get('animation_count')}"
        )
    print(f"  overlay: {bin_state} ({payload.get('binary_path')})")
    if not payload.get("platform_supported"):
        print("  note: overlay requires macOS")


def cmd_pet(args: argparse.Namespace) -> int:
    """Execute the ``mog pet`` CLI subcommand."""
    config_override = getattr(args, "config", None)
    cfg = load_config(config_override)
    session = (
        getattr(args, "session", None)
        or os.environ.get("ZELLIJ_SESSION_NAME")
        or cfg["grid"]["session"]
    )
    action = str(getattr(args, "action", None) or "status").strip().lower()
    use_json = bool(getattr(args, "json", False))

    if action not in _PET_ACTIONS:
        msg = f"Unknown pet action {action!r}."
        if use_json:
            print(json.dumps({"ok": False, "session": session, "error": msg}, indent=2))
        else:
            print(msg, file=sys.stderr)
        return 2

    if action == "status":
        _emit_pet_status(pet_status(session, cfg), use_json)
        return 0

    if action == "tricks":
        payload = {
            "count": len(PET_ANIMATIONS),
            "tricks": list(PET_ANIMATIONS),
            "groups": {k: list(v) for k, v in PET_ANIMATION_GROUPS.items()},
        }
        if use_json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"CyberPet animations ({len(PET_ANIMATIONS)}):")
            for group_name, items in PET_ANIMATION_GROUPS.items():
                print(f"  [{group_name} ({len(items)})]")
                for i in range(0, len(items), 4):
                    row = ", ".join(f"{t:<18}" for t in items[i : i + 4])
                    print(f"    {row.rstrip()}")
            print("Run: mog pet trick <name|random>")
        return 0

    if action == "trick":
        raw_name = str(getattr(args, "target", None) or "random").strip()
        try:
            res = trigger_pet_trick(session, raw_name)
        except ValueError as exc:
            if use_json:
                print(json.dumps({"ok": False, "session": session, "error": str(exc)}, indent=2))
            else:
                print(str(exc), file=sys.stderr)
            return 2
        if use_json:
            print(json.dumps({"ok": True, "session": session, **res}, indent=2))
        else:
            print(f"Queued CyberPet trick -> {res['trick']}")
        return 0

    if action == "once":
        pet_cfg = cfg.get("pet", {}) if isinstance(cfg, dict) else {}
        owner_hint = str(
            pet_cfg.get("window_owner", "WezTerm")
            if isinstance(pet_cfg, dict)
            else "WezTerm"
        )
        front_rect, _, _ = _window_for_session(session, owner_hint, None, -1.0, 0.0)
        panes = list_panes(session)
        tabs = list_tabs(session)
        states = list_pane_states(session)
        target = select_pet_target(panes, states, front_rect, time.monotonic(), tabs=tabs)
        ascii_lines = render_ascii_pet(states)
        payload = {"ok": True, "session": session, **target, "ascii": ascii_lines}
        if use_json:
            print(json.dumps(payload, indent=2))
        else:
            vis = "hidden" if target["hide"] else f"({target['x']}, {target['y']})"
            lbl = f" [{target['label']}]" if target["label"] else ""
            print(f"Pet ({session}): mood={target['mood']}{lbl} pos={vis}")
            for line in ascii_lines:
                print(line)
        return 0

    if action == "toggle":
        current = pet_status(session, cfg)
        action = "off" if (current["running"] or current["enabled"]) else "on"
        toggled = True
    else:
        toggled = False

    if action == "on":
        flags = save_pet_enabled(session, True, cfg=cfg)
        started = ensure_pet_daemon(session, config_path=config_override, cfg=cfg)
        status = pet_status(session, cfg)
        payload = {
            "ok": True,
            "action": "toggle" if toggled else "on",
            "toggled_to": "on" if toggled else None,
            "started": started,
            **status,
            **flags,
        }
        if not toggled:
            payload.pop("toggled_to", None)
        _emit_pet_status(payload, use_json, f"Enabled synthwave cyber-pet for {session!r}")
        return 0

    # action == "off"
    flags = save_pet_enabled(session, False, cfg=cfg)
    stopped = stop_pet_daemon(session)
    status = pet_status(session, cfg)
    payload = {
        "ok": True,
        "action": "toggle" if toggled else "off",
        "toggled_to": "off" if toggled else None,
        "stopped": stopped,
        **status,
        **flags,
    }
    if not toggled:
        payload.pop("toggled_to", None)
    _emit_pet_status(payload, use_json, f"Disabled synthwave cyber-pet for {session!r}")
    return 0


def cmd__pet(args: argparse.Namespace) -> int:
    """Execute the hidden ``mog _pet`` daemon entry point."""
    config_override = getattr(args, "config", None)
    cfg = load_config(config_override)
    session = str(getattr(args, "session", "") or "").strip() or str(cfg["grid"]["session"])
    return run_pet_daemon(session, cfg)


def configure_pet_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Configure parser options for ``mog pet``."""
    parser.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=list(_PET_ACTIONS),
        help="Pet action (default: status)",
    )
    parser.add_argument(
        "target",
        nargs="?",
        default=None,
        help="Optional animation trick name (with 'trick')",
    )
    parser.add_argument(
        "-s",
        "--session",
        default=argparse.SUPPRESS,
        help="Zellij session name",
    )
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to config.toml",
    )
    return parser


def configure_hidden_pet_parser(
    parser: argparse.ArgumentParser,
) -> argparse.ArgumentParser:
    """Configure parser options for ``mog _pet``."""
    parser.add_argument("session")
    parser.add_argument("--config")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Standalone CLI entrypoint for ``python -m mogmux.pet``."""
    parser = argparse.ArgumentParser(prog="mog pet")
    configure_pet_parser(parser)
    args = parser.parse_args(argv)
    return cmd_pet(args)


if __name__ == "__main__":
    raise SystemExit(main())
