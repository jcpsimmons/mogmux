"""Ambient Synthworld vibe loop controller (`mog vibe` and `mog _vibe`)."""

from __future__ import annotations

import argparse
import importlib.resources
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Any, Callable

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

from panemog import alerts as _alerts
from panemog.alerts import is_dnd_active as _orig_is_dnd_active
from panemog.atari_sfx import (
    _atomic_write_json,
    _load_json_dict,
    _resolve_player_cmd,
)
from panemog.config import config_path, load_config
from panemog.state import _safe_segment, list_pane_states, log, state_dir
from panemog.zellij import list_sessions

is_dnd_active = _orig_is_dnd_active

VIBE_DIR = Path(__file__).resolve().parent / "assets" / "vibe"

VIBE_TRACKS: dict[str, str] = {
    "chill": "vibe_chill.wav",
    "hyper": "vibe_hyper.wav",
}

VALID_VIBE_MODES = frozenset({"auto", "chill", "hyper"})
VALID_VIBE_ACTIONS = ("on", "off", "toggle", "status", "chill", "hyper")

DEFAULT_VIBE_VOLUME = 0.20
DEFAULT_VIBE_THRESHOLD = 4
DEFAULT_CHECK_INTERVAL = 2.0

_FALSY_VALUES = frozenset({"0", "false", "no", "off"})
_STALE_CHILD_SECONDS = 15.0

__all__ = [
    "VIBE_DIR",
    "VIBE_TRACKS",
    "VALID_VIBE_MODES",
    "VALID_VIBE_ACTIONS",
    "DEFAULT_VIBE_VOLUME",
    "DEFAULT_VIBE_THRESHOLD",
    "DEFAULT_CHECK_INTERVAL",
    "vibe_dir",
    "vibe_lock_path",
    "vibe_state_path",
    "is_sound_suppressed",
    "is_playback_suppressed",
    "resolve_vibe_volume",
    "resolve_vibe_threshold",
    "count_working_panes",
    "select_vibe_track",
    "resolve_vibe_path",
    "load_vibe_state",
    "save_vibe_state",
    "is_vibe_running",
    "vibe_status",
    "ensure_vibe_daemon",
    "stop_vibe_daemon",
    "run_vibe_daemon",
    "configure_vibe_parser",
    "configure_hidden_vibe_parser",
    "cmd_vibe",
    "cmd__vibe",
]


def _check_dnd() -> bool:
    """Respect patches on either ``panemog.vibe.is_dnd_active`` or ``panemog.alerts.is_dnd_active``."""
    try:
        if is_dnd_active is not _orig_is_dnd_active:
            return bool(is_dnd_active())
        return bool(_alerts.is_dnd_active())
    except Exception:
        return False


def vibe_dir() -> Path:
    """Return the packaged directory containing synthesized Synthworld vibe WAV loops."""
    if VIBE_DIR.is_dir():
        return VIBE_DIR
    try:
        res = importlib.resources.files("panemog").joinpath("assets/vibe")
        res_path = Path(str(res))
        if res_path.is_dir():
            return res_path
    except Exception:
        pass
    return VIBE_DIR


def vibe_lock_path(session: str) -> Path:
    """Return the flock lock file path for the ``mog vibe`` daemon."""
    return state_dir() / f"vibe-{_safe_segment(session)}.lock"


def vibe_state_path(session: str) -> Path:
    """Return the runtime state JSON path for the ``mog vibe`` daemon."""
    return state_dir() / f"vibe-{_safe_segment(session)}.json"


def is_sound_suppressed() -> bool:
    """Return True when environment explicitly mutes sound/vibe playback."""
    for env_key in ("PANEMOG_SOUND", "PANEMOG_VIBE"):
        raw = os.environ.get(env_key)
        if raw is not None and raw.strip().lower() in _FALSY_VALUES:
            return True
    return False


def _should_respect_dnd(cfg: dict[str, Any] | None) -> bool:
    sound_cfg = (cfg or {}).get("sound", {})
    if isinstance(sound_cfg, dict):
        return bool(sound_cfg.get("respect_dnd", True))
    return True


def is_playback_suppressed(cfg: dict[str, Any] | None = None) -> tuple[bool, str | None]:
    """Return ``(suppressed, reason)`` checking ``PANEMOG_SOUND=0`` and ``[sound].respect_dnd``."""
    if is_sound_suppressed():
        return True, "env"
    if _should_respect_dnd(cfg) and _check_dnd():
        return True, "dnd"
    return False, None


def resolve_vibe_volume(
    cfg: dict[str, Any] | None = None,
    override: float | None = None,
) -> float:
    """Resolve effective playback volume multiplier from override or ``[retro].vibe_volume``."""
    for raw in (
        override,
        ((cfg or {}).get("retro", {}) or {}).get("vibe_volume")
        if isinstance((cfg or {}).get("retro"), dict)
        else None,
    ):
        if raw is None or isinstance(raw, bool):
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(val):
            return max(0.0, min(2.0, val))
    return DEFAULT_VIBE_VOLUME


def resolve_vibe_threshold(
    cfg: dict[str, Any] | None = None,
    override: int | None = None,
) -> int:
    """Resolve working-pane auto-swell threshold from override or ``[retro].vibe_threshold``."""
    retro_cfg = (cfg or {}).get("retro", {})
    raw_cfg = None
    if isinstance(retro_cfg, dict):
        if "vibe_threshold" in retro_cfg:
            raw_cfg = retro_cfg.get("vibe_threshold")
        elif "vibe_hyper_threshold" in retro_cfg:
            raw_cfg = retro_cfg.get("vibe_hyper_threshold")

    for raw in (override, raw_cfg):
        if raw is None or isinstance(raw, bool):
            continue
        try:
            val = int(raw)
        except (TypeError, ValueError):
            continue
        return max(1, val)
    return DEFAULT_VIBE_THRESHOLD


def count_working_panes(session: str) -> int:
    """Count panes currently in ``working`` status for ``session``."""
    return sum(1 for st in list_pane_states(session) if st.get("status") == "working")


def select_vibe_track(
    working_count: int,
    mode: str = "auto",
    threshold: int = 4,
) -> str:
    """Select ``'chill'`` or ``'hyper'`` based on pinned mode or working pane threshold."""
    norm_mode = str(mode or "auto").strip().lower()
    if norm_mode in ("chill", "vibe_chill", "vibe_chill.wav"):
        return "chill"
    if norm_mode in ("hyper", "vibe_hyper", "vibe_hyper.wav"):
        return "hyper"

    eff_threshold = DEFAULT_VIBE_THRESHOLD
    if not isinstance(threshold, bool):
        try:
            eff_threshold = max(1, int(threshold))
        except (TypeError, ValueError):
            eff_threshold = DEFAULT_VIBE_THRESHOLD

    eff_count = 0
    if not isinstance(working_count, bool):
        try:
            eff_count = max(0, int(working_count))
        except (TypeError, ValueError):
            eff_count = 0

    return "hyper" if eff_count >= eff_threshold else "chill"


def resolve_vibe_path(track: str) -> Path | None:
    """Resolve a logical track (``'chill'``/``'hyper'``) or WAV stem to an existing asset path."""
    if not isinstance(track, str):
        return None
    raw = track.strip().lower()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        return None

    stem = raw[:-4] if raw.endswith(".wav") else raw
    if not stem or "." in stem:
        return None

    if stem in VIBE_TRACKS:
        filename = VIBE_TRACKS[stem]
    elif stem.startswith("vibe_") and stem[5:] in VIBE_TRACKS:
        filename = VIBE_TRACKS[stem[5:]]
    else:
        return None

    candidate = vibe_dir() / filename
    return candidate if candidate.is_file() else None


def _parse_pid(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def _parse_lock_text(raw_text: str) -> tuple[int | None, int | None]:
    text = raw_text.strip()
    if not text:
        return None, None
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                dpid = _parse_pid(parsed.get("pid") or parsed.get("daemon_pid"))
                cpid = _parse_pid(parsed.get("child_pid") or parsed.get("afplay_pid"))
                return dpid, cpid
        except Exception:
            pass
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    dpid = _parse_pid(lines[0]) if len(lines) >= 1 else None
    cpid = _parse_pid(lines[1]) if len(lines) >= 2 else None
    return dpid, cpid


def _write_lock_pids(lock_file: Any, daemon_pid: int, child_pid: int | None = None) -> None:
    if lock_file is None:
        return
    try:
        lock_file.seek(0)
        lock_file.truncate()
        if child_pid is not None and child_pid > 0:
            lock_file.write(f"{daemon_pid}\n{child_pid}\n")
        else:
            lock_file.write(f"{daemon_pid}\n")
        lock_file.flush()
    except OSError:
        pass


def _acquire_vibe_lock(session: str):
    """Acquire an exclusive non-blocking flock for ``session``; return open file or None."""
    lock_path = vibe_lock_path(session)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = lock_path.open("a+", encoding="utf-8")
    if fcntl is not None:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return None
    _write_lock_pids(f, os.getpid(), None)
    return f


def _probe_vibe_lock(session: str) -> tuple[bool, int | None, int | None]:
    """Return ``(is_running, daemon_pid, lock_child_pid)`` by probing the daemon flock."""
    lock_path = vibe_lock_path(session)
    if not lock_path.exists():
        return False, None, None
    try:
        with lock_path.open("a+", encoding="utf-8") as f:
            if fcntl is not None:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    try:
                        f.seek(0)
                        dpid, cpid = _parse_lock_text(f.read())
                    except OSError:
                        dpid, cpid = None, None
                    return True, dpid, cpid
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            return False, None, None
    except OSError:
        return False, None, None


def is_vibe_running(session: str) -> bool:
    """Return True if a ``_vibe`` daemon currently holds the lock for ``session``."""
    running, _dpid, _cpid = _probe_vibe_lock(session)
    return running


def load_vibe_state(
    session: str,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load persisted vibe state for ``session`` merged with defaults."""
    retro_cfg = (cfg or {}).get("retro", {})
    default_mode = "auto"
    if isinstance(retro_cfg, dict):
        raw_mode = str(retro_cfg.get("vibe_mode") or "auto").strip().lower()
        if raw_mode in VALID_VIBE_MODES:
            default_mode = raw_mode

    raw = _load_json_dict(vibe_state_path(session))
    mode = str(raw.get("mode") or default_mode).strip().lower()
    if mode not in (*VALID_VIBE_MODES, "off"):
        mode = default_mode

    enabled = raw.get("enabled")
    if not isinstance(enabled, bool):
        enabled = False

    vol_override = raw.get("volume")
    if isinstance(vol_override, bool) or not isinstance(vol_override, (int, float)):
        vol_override = None
    elif not math.isfinite(float(vol_override)):
        vol_override = None
    else:
        vol_override = float(vol_override)

    thresh_override = raw.get("threshold")
    if isinstance(thresh_override, bool) or not isinstance(thresh_override, int):
        thresh_override = None
    else:
        thresh_override = max(1, thresh_override)

    updated = raw.get("updated")
    if isinstance(updated, bool) or not isinstance(updated, (int, float)):
        updated_f: float | None = None
    else:
        updated_f = float(updated)

    track = raw.get("track")
    track_str = str(track).strip().lower() if isinstance(track, str) and track.strip() else None

    return {
        "session": session,
        "enabled": enabled,
        "mode": mode,
        "track": track_str,
        "daemon_pid": _parse_pid(raw.get("daemon_pid")),
        "child_pid": _parse_pid(raw.get("child_pid")),
        "volume": vol_override,
        "threshold": thresh_override,
        "updated": updated_f,
    }


def save_vibe_state(session: str, state: dict[str, Any]) -> dict[str, Any]:
    """Atomically persist vibe state JSON for ``session``."""
    payload = {
        "session": session,
        "enabled": bool(state.get("enabled", False)),
        "mode": str(state.get("mode") or "auto"),
        "track": state.get("track"),
        "daemon_pid": _parse_pid(state.get("daemon_pid")),
        "child_pid": _parse_pid(state.get("child_pid")),
        "volume": state.get("volume"),
        "threshold": state.get("threshold"),
        "updated": time.time(),
    }
    _atomic_write_json(vibe_state_path(session), payload, prefix=".tmp-vibe-")
    return payload


def _update_vibe_state(session: str, cfg: dict[str, Any] | None = None, **updates: Any) -> dict[str, Any]:
    st = load_vibe_state(session, cfg)
    st.update(updates)
    return save_vibe_state(session, st)


def vibe_status(
    session: str,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return structured status dict for ``mog vibe status``."""
    effective_cfg = cfg if cfg is not None else load_config()
    running, lock_dpid, lock_cpid = _probe_vibe_lock(session)
    st = load_vibe_state(session, effective_cfg)
    mode = str(st.get("mode") or "auto")
    effective_mode = "auto" if mode == "off" else mode
    working_count = count_working_panes(session)
    threshold = resolve_vibe_threshold(effective_cfg, override=st.get("threshold"))
    volume = resolve_vibe_volume(effective_cfg, override=st.get("volume"))
    selected_track = select_vibe_track(working_count, mode=effective_mode, threshold=threshold)
    track = st.get("track") if (running and st.get("track") in VIBE_TRACKS) else selected_track
    suppressed, suppress_reason = is_playback_suppressed(effective_cfg)
    root = vibe_dir()
    tracks_present = sorted(p.stem for p in root.glob("*.wav") if p.is_file()) if root.is_dir() else []

    return {
        "session": session,
        "running": running,
        "enabled": bool(st.get("enabled", False)) or running,
        "mode": mode,
        "track": track,
        "track_file": VIBE_TRACKS.get(track, f"vibe_{track}.wav"),
        "working_count": working_count,
        "threshold": threshold,
        "volume": volume,
        "pid": lock_dpid if running else st.get("daemon_pid"),
        "child_pid": lock_cpid or st.get("child_pid"),
        "dnd_active": _check_dnd(),
        "respect_dnd": _should_respect_dnd(effective_cfg),
        "sound_suppressed": is_sound_suppressed(),
        "suppressed": suppressed,
        "suppress_reason": suppress_reason,
        "vibe_dir": str(root),
        "tracks": tracks_present,
        "tools": {
            "afplay": shutil.which("afplay"),
            "paplay": shutil.which("paplay"),
            "aplay": shutil.which("aplay"),
        },
    }


def ensure_vibe_daemon(
    session: str,
    *,
    config_path: str | Path | None = None,
    cfg: dict[str, Any] | None = None,
    panemog_bin: str | None = None,
) -> bool:
    """Ensure a single detached ``mog _vibe <session>`` daemon is running."""
    if not session or is_sound_suppressed() or os.environ.get("PANEMOG_NO_VIBE_DAEMON"):
        return False

    running, _dpid, _cpid = _probe_vibe_lock(session)
    if running:
        return True

    probe_wav = resolve_vibe_path("chill") or resolve_vibe_path("hyper")
    if probe_wav is None or _resolve_player_cmd(probe_wav, DEFAULT_VIBE_VOLUME) is None:
        return False

    env = os.environ.copy()
    env["PANEMOG_CHILD"] = "1"
    if panemog_bin and os.path.isfile(panemog_bin) and os.access(panemog_bin, os.X_OK):
        cmd = [panemog_bin, "_vibe", session]
    else:
        cmd = [sys.executable, "-m", "panemog", "_vibe", session]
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


def _sigterm_pid(pid: int | None) -> bool:
    if pid is None or pid <= 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def stop_vibe_daemon(session: str, *, wait_timeout: float = 0.5) -> bool:
    """Stop the ``mog vibe`` daemon and any active child player PID cleanly on SIGTERM."""
    running, lock_dpid, lock_cpid = _probe_vibe_lock(session)
    st = load_vibe_state(session)
    state_dpid = st.get("daemon_pid")
    state_cpid = st.get("child_pid")
    updated = st.get("updated")
    child_recent = updated is None or abs(time.time() - float(updated)) <= _STALE_CHILD_SECONDS

    save_vibe_state(
        session,
        {
            **st,
            "enabled": False,
            "mode": "off",
            "track": None,
            "daemon_pid": None,
            "child_pid": None,
        },
    )

    killed_any = False
    child_candidates: list[int] = []
    for candidate in (lock_cpid, state_cpid):
        if candidate is not None and candidate not in child_candidates:
            if running or child_recent:
                child_candidates.append(candidate)

    for cpid in child_candidates:
        if _sigterm_pid(cpid):
            killed_any = True

    daemon_pid = lock_dpid if running else (state_dpid if running else None)
    if running and daemon_pid is not None and daemon_pid not in child_candidates:
        if _sigterm_pid(daemon_pid):
            killed_any = True

    if running and wait_timeout > 0:
        deadline = time.monotonic() + wait_timeout
        while time.monotonic() < deadline:
            still_running, _dp, _cp = _probe_vibe_lock(session)
            if not still_running:
                return True
            time.sleep(0.02)
        still_running, _dp, _cp = _probe_vibe_lock(session)
        return (not still_running) or killed_any

    return killed_any or running


def _terminate_proc(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=0.5)
    except OSError:
        pass


def _config_mtime(override: str | Path | None) -> float:
    if override is None:
        try:
            return config_path().stat().st_mtime
        except OSError:
            return 0.0
    try:
        return config_path(override).stat().st_mtime
    except OSError:
        return 0.0


def run_vibe_daemon(
    session: str,
    cfg: dict[str, Any] | None = None,
    *,
    config_override: str | Path | None = None,
    check_interval: float = DEFAULT_CHECK_INTERVAL,
    poll_step: float = 0.2,
    session_check_interval: float = 5.0,
    max_iterations: int | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> int:
    """Run the background Synthworld vibe loop daemon for ``session``."""
    lock_file = _acquire_vibe_lock(session)
    if lock_file is None:
        return 0

    effective_cfg = cfg if cfg is not None else load_config(config_override)
    allow_reload = cfg is None or config_override is not None
    cfg_mtime = _config_mtime(config_override) if allow_reload else 0.0

    stop_requested = False
    active_proc: subprocess.Popen[Any] | None = None

    def _on_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True
        if active_proc is not None:
            try:
                if active_proc.poll() is None:
                    active_proc.terminate()
            except OSError:
                pass

    prev_sigterm = None
    prev_sigint = None
    installed_signals = False
    try:
        prev_sigterm = signal.signal(signal.SIGTERM, _on_signal)
        prev_sigint = signal.signal(signal.SIGINT, _on_signal)
        installed_signals = True
    except ValueError:
        pass

    daemon_pid = os.getpid()
    step_s = max(0.02, float(poll_step))
    check_s = max(0.1, float(check_interval))
    sess_check_s = max(1.0, float(session_check_interval))
    saw_active_session = False
    consecutive_session_misses = 0
    elapsed_session_s = 0.0
    last_session_ts = time.monotonic()

    def _check_session_alive(dt_sim: float = 0.0) -> bool:
        nonlocal saw_active_session, consecutive_session_misses, elapsed_session_s, last_session_ts
        elapsed_session_s += dt_sim
        now = time.monotonic()
        if max(elapsed_session_s, now - last_session_ts) < sess_check_s:
            return True
        elapsed_session_s = 0.0
        last_session_ts = now
        if not state_dir().is_dir():
            return False
        try:
            sessions = dict(list_sessions())
        except Exception:
            return True
        if session in sessions:
            if sessions[session]:
                return False  # EXITED
            saw_active_session = True
            consecutive_session_misses = 0
            return True
        if saw_active_session:
            consecutive_session_misses += 1
            if consecutive_session_misses >= 3:
                return False
        return True

    def _reload_cfg_if_changed() -> None:
        nonlocal cfg_mtime, effective_cfg
        if not allow_reload:
            return
        new_mtime = _config_mtime(config_override)
        if new_mtime != cfg_mtime:
            cfg_mtime = new_mtime
            effective_cfg = load_config(config_override)

    def _sleep_interruptible(seconds: float) -> float:
        remaining = max(0.0, seconds)
        slept = 0.0
        while remaining > 0 and not stop_requested:
            chunk = min(step_s, remaining)
            sleep_fn(chunk)
            remaining -= chunk
            slept += chunk
        return slept

    iterations = 0
    try:
        st = load_vibe_state(session, effective_cfg)
        if not st.get("enabled"):
            save_vibe_state(
                session,
                {
                    **st,
                    "enabled": True,
                    "mode": "auto" if st.get("mode") == "off" else st.get("mode", "auto"),
                    "daemon_pid": daemon_pid,
                    "child_pid": None,
                },
            )
        else:
            save_vibe_state(session, {**st, "daemon_pid": daemon_pid, "child_pid": None})

        while not stop_requested:
            if max_iterations is not None and iterations >= max_iterations:
                break
            if not _check_session_alive(0.0):
                break

            _reload_cfg_if_changed()
            st = load_vibe_state(session, effective_cfg)
            if not st.get("enabled") or st.get("mode") == "off":
                break

            suppressed, _reason = is_playback_suppressed(effective_cfg)
            if suppressed:
                _update_vibe_state(session, effective_cfg, daemon_pid=daemon_pid, child_pid=None)
                _write_lock_pids(lock_file, daemon_pid, None)
                iterations += 1
                if max_iterations is not None and iterations >= max_iterations:
                    break
                slept = _sleep_interruptible(check_s)
                _check_session_alive(slept)
                continue

            mode = str(st.get("mode") or "auto")
            threshold = resolve_vibe_threshold(effective_cfg, override=st.get("threshold"))
            volume = resolve_vibe_volume(effective_cfg, override=st.get("volume"))
            working_count = count_working_panes(session)
            track = select_vibe_track(working_count, mode=mode, threshold=threshold)
            wav_path = resolve_vibe_path(track)
            cmd = _resolve_player_cmd(wav_path, volume) if wav_path is not None else None

            if not cmd or volume <= 0.0:
                iterations += 1
                if max_iterations is not None and iterations >= max_iterations:
                    break
                slept = _sleep_interruptible(check_s)
                _check_session_alive(slept)
                continue

            try:
                active_proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as exc:
                log(f"[{session}] vibe player launch failed: {exc!r}")
                active_proc = None
                iterations += 1
                if max_iterations is not None and iterations >= max_iterations:
                    break
                slept = _sleep_interruptible(check_s)
                _check_session_alive(slept)
                continue

            child_pid = getattr(active_proc, "pid", None)
            _write_lock_pids(lock_file, daemon_pid, child_pid)
            _update_vibe_state(
                session,
                effective_cfg,
                daemon_pid=daemon_pid,
                child_pid=child_pid,
                track=track,
            )

            waited_since_check = 0.0
            last_check_ts = time.monotonic()
            pinned_mode = mode
            pinned_vol = volume

            while not stop_requested:
                rc = active_proc.poll()
                if rc is not None:
                    break

                sleep_fn(step_s)
                waited_since_check += step_s
                if stop_requested:
                    _terminate_proc(active_proc)
                    break

                now = time.monotonic()
                if max(waited_since_check, now - last_check_ts) >= check_s:
                    elapsed_dt = max(waited_since_check, now - last_check_ts)
                    waited_since_check = 0.0
                    last_check_ts = now
                    if not _check_session_alive(elapsed_dt):
                        stop_requested = True
                        _terminate_proc(active_proc)
                        break

                    _reload_cfg_if_changed()
                    cur_st = load_vibe_state(session, effective_cfg)
                    if not cur_st.get("enabled") or cur_st.get("mode") == "off":
                        stop_requested = True
                        _terminate_proc(active_proc)
                        break

                    cur_sup, _ = is_playback_suppressed(effective_cfg)
                    if cur_sup:
                        _terminate_proc(active_proc)
                        break

                    cur_mode = str(cur_st.get("mode") or "auto")
                    cur_vol = resolve_vibe_volume(effective_cfg, override=cur_st.get("volume"))
                    # Explicit mode pin or volume change interrupts cleanly; auto-swell waits for loop boundary.
                    if cur_mode != pinned_mode or abs(cur_vol - pinned_vol) > 1e-6:
                        _terminate_proc(active_proc)
                        break

                    # Re-check pane count so track transitions cleanly at loop end (or if mocked loop ends).
                    cur_thresh = resolve_vibe_threshold(effective_cfg, override=cur_st.get("threshold"))
                    _ = select_vibe_track(count_working_panes(session), mode=cur_mode, threshold=cur_thresh)

                    if max_iterations is not None and (iterations + 1) >= max_iterations:
                        _terminate_proc(active_proc)
                        break

            _terminate_proc(active_proc)
            active_proc = None
            _write_lock_pids(lock_file, daemon_pid, None)
            _update_vibe_state(session, effective_cfg, daemon_pid=daemon_pid, child_pid=None)
            iterations += 1
    except Exception as exc:
        log(f"[{session}] vibe daemon error: {exc!r}")
    finally:
        _terminate_proc(active_proc)
        active_proc = None
        try:
            cur_st = load_vibe_state(session, effective_cfg)
            save_vibe_state(
                session,
                {
                    **cur_st,
                    "daemon_pid": None,
                    "child_pid": None,
                },
            )
        except Exception:
            pass
        if installed_signals:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
                signal.signal(signal.SIGINT, prev_sigint)
            except (ValueError, TypeError):
                pass
        if fcntl is not None:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            lock_file.close()
        except OSError:
            pass

    return 0


def configure_vibe_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach CLI arguments for ``mog vibe [on|off|toggle|status|chill|hyper]``."""
    parser.set_defaults(_vibe_parser=parser)
    parser.add_argument(
        "vibe_action",
        nargs="?",
        default="status",
        choices=list(VALID_VIBE_ACTIONS),
        help="Vibe action: on (auto-swell), off, toggle, status, chill, or hyper",
    )
    parser.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    parser.add_argument("--volume", type=float, help="Override vibe volume multiplier (default: 0.20)")
    parser.add_argument("--threshold", type=int, help="Working-pane threshold for auto-hyper swell (default: 4)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")
    return parser


def configure_hidden_vibe_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Attach CLI arguments for the hidden ``mog _vibe <session>`` daemon."""
    parser.add_argument("session", help="Zellij session name")
    parser.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")
    return parser


def _emit_vibe_status(payload: dict[str, Any], use_json: bool, message: str | None = None) -> None:
    if use_json:
        print(json.dumps(payload, indent=2))
        return
    if message:
        print(message)
        return
    state = "running" if payload.get("running") else ("enabled" if payload.get("enabled") else "off")
    pid_part = f" (pid {payload['pid']})" if payload.get("pid") else ""
    print(f"Vibe ({payload.get('session')}): {state}{pid_part}")
    print(
        f"  mode:      {payload.get('mode')} -> {payload.get('track_file')} "
        f"({payload.get('working_count')}/{payload.get('threshold')} working panes)"
    )
    print(f"  volume:    {payload.get('volume'):.2f}  dnd_active={payload.get('dnd_active')}")
    if payload.get("suppressed"):
        print(f"  paused:    suppressed ({payload.get('suppress_reason')})")


def cmd_vibe(args: argparse.Namespace, *, panemog_bin: str | None = None) -> int:
    """Execute ``mog vibe [on|off|toggle|status|chill|hyper]`` CLI subcommand."""
    raw_action = getattr(args, "vibe_action", None)
    if raw_action is None:
        raw_action = getattr(args, "action", None)
    action = str(raw_action or "status").strip().lower()

    cfg_override = getattr(args, "config", None)
    cfg = load_config(cfg_override)
    session = (
        getattr(args, "session", None)
        or os.environ.get("ZELLIJ_SESSION_NAME")
        or str(cfg.get("grid", {}).get("session") or "panemog")
    )
    use_json = bool(getattr(args, "json", False))

    if action not in VALID_VIBE_ACTIONS:
        msg = f"Unknown vibe action: {action!r}"
        if use_json:
            print(json.dumps({"ok": False, "session": session, "error": msg}, indent=2))
        else:
            print(msg, file=sys.stderr)
        return 2

    if action == "status":
        _emit_vibe_status(vibe_status(session, cfg), use_json)
        return 0

    if action == "toggle":
        cur_state = load_vibe_state(session, cfg)
        currently_on = is_vibe_running(session) or bool(cur_state.get("enabled", False))
        action = "off" if currently_on else "on"

    if action == "off":
        stopped = stop_vibe_daemon(session)
        status = vibe_status(session, cfg)
        payload = {"ok": True, "action": "off", "stopped": stopped, **status}
        msg = f"Vibe ({session}): off" if stopped else f"Vibe ({session}): off (already stopped)"
        _emit_vibe_status(payload, use_json, msg)
        return 0

    # action in ("on", "chill", "hyper")
    mode = "auto" if action == "on" else action
    raw_vol = getattr(args, "volume", None)
    raw_thresh = getattr(args, "threshold", None)
    vol_override = None
    if raw_vol is not None and not isinstance(raw_vol, bool):
        try:
            vf = float(raw_vol)
            if math.isfinite(vf):
                vol_override = max(0.0, min(2.0, vf))
        except (TypeError, ValueError):
            vol_override = None

    thresh_override = None
    if raw_thresh is not None and not isinstance(raw_thresh, bool):
        try:
            thresh_override = max(1, int(raw_thresh))
        except (TypeError, ValueError):
            thresh_override = None

    cur = load_vibe_state(session, cfg)
    save_vibe_state(
        session,
        {
            **cur,
            "enabled": True,
            "mode": mode,
            "volume": vol_override,
            "threshold": thresh_override,
        },
    )
    started = ensure_vibe_daemon(
        session,
        config_path=cfg_override,
        cfg=cfg,
        panemog_bin=panemog_bin,
    )
    status = vibe_status(session, cfg)
    payload = {"ok": True, "action": action, "started": started, **status}
    if status.get("sound_suppressed"):
        msg = f"Vibe ({session}): {mode} (muted by PANEMOG_SOUND=0)"
    elif started:
        msg = f"Vibe ({session}): {mode} -> {status['track_file']}"
    else:
        msg = f"Vibe ({session}): {mode} (daemon not started)"
    _emit_vibe_status(payload, use_json, msg)
    return 0


def cmd__vibe(args: argparse.Namespace) -> int:
    """Execute the hidden ``mog _vibe <session>`` daemon entry point."""
    config_override = getattr(args, "config", None)
    cfg = load_config(config_override)
    session = str(getattr(args, "session", "") or "").strip() or str(
        cfg.get("grid", {}).get("session") or "panemog"
    )
    return run_vibe_daemon(session, config_override=config_override)
