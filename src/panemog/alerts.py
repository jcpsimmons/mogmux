"""Focus-aware macOS sound and spoken alerts (`mog alert` and flasher integration)."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

from panemog.config import config_path, load_config
from panemog.state import log, state_dir

SYSTEM_SOUNDS_DIR = Path("/System/Library/Sounds")
SOUND_EXTENSIONS = (".aiff", ".caf", ".wav")


def _dnd_assertions_path() -> Path:
    return Path.home() / "Library" / "DoNotDisturb" / "DB" / "Assertions.json"


def _parse_cooldown(raw: Any, default: float = 15.0) -> float:
    if isinstance(raw, bool):
        return 0.0
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val) or val < 0:
        return 0.0
    return val


def _parse_rate(raw: Any, default: int = 200) -> int:
    if isinstance(raw, bool):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else 0


def resolve_sound_path(sound_name: str) -> Path | None:
    """Resolve a sound file path or macOS system sound name.

    Checks whether ``sound_name`` is an existing file path first, then looks for
    ``{sound_name}`` and ``{sound_name}{.aiff,.caf,.wav}`` inside
    ``/System/Library/Sounds``.
    """
    if not isinstance(sound_name, str):
        return None
    cleaned = sound_name.strip()
    if not cleaned:
        return None

    direct = Path(cleaned).expanduser()
    if direct.is_file():
        return direct

    if "/" in cleaned or "\\" in cleaned or cleaned in (".", ".."):
        return None

    exact = SYSTEM_SOUNDS_DIR / cleaned
    if exact.is_file():
        return exact

    for ext in SOUND_EXTENSIONS:
        candidate = SYSTEM_SOUNDS_DIR / f"{cleaned}{ext}"
        if candidate.is_file():
            return candidate
    return None


def is_dnd_active() -> bool:
    """Return True when macOS Focus / Do Not Disturb is active.

    Only checks on ``sys.platform == "darwin"``, uses short timeouts, and fails
    open (returns ``False``) on any missing file, permission error, or timeout.
    """
    if sys.platform != "darwin":
        return False

    assertions_path = _dnd_assertions_path()
    try:
        if assertions_path.is_file():
            data = json.loads(assertions_path.read_text(encoding="utf-8"))
            records = data.get("data") if isinstance(data, dict) else None
            if isinstance(records, list):
                for item in records:
                    if not isinstance(item, dict):
                        continue
                    assertions = item.get("storeAssertionRecords")
                    if isinstance(assertions, list) and len(assertions) > 0:
                        return True
                return False
    except (OSError, ValueError):
        pass

    try:
        res = subprocess.run(
            [
                "defaults",
                "-currentHost",
                "read",
                "com.apple.notificationcenterui",
                "doNotDisturb",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=1.0,
        )
        if res.returncode == 0 and res.stdout.strip().lower() in ("1", "true", "yes"):
            return True
    except Exception:
        return False
    return False


@contextmanager
def _cooldown_lock(root: Path) -> Iterator[None]:
    lock_path = root / ".alert_cooldown.lock"
    if fcntl is None:
        yield
        return
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=".tmp-alert-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def check_and_update_cooldown(
    session: str,
    pane_id: str,
    mode: str,
    cooldown_seconds: float,
    *,
    now: float | None = None,
) -> bool:
    """Atomically check and update alert cooldown in ``state_dir() / 'alert_cooldown.json'``.

    Keyed per ``(session, mode)`` so rapid multi-pane finishes in the same session
    do not spam audio. Returns ``True`` (and records the current timestamp) when
    alerting is allowed, or ``False`` if still within ``cooldown_seconds``.
    """
    cooldown = _parse_cooldown(cooldown_seconds, default=0.0)
    if cooldown <= 0:
        return True

    cur = time.time() if now is None else float(now)
    if not math.isfinite(cur):
        return True

    sess = (session or "default").strip() or "default"
    norm_mode = (mode or "waiting").strip() or "waiting"
    key = f"{sess}:{norm_mode}"

    root = state_dir()
    root.mkdir(parents=True, exist_ok=True)
    path = root / "alert_cooldown.json"

    with _cooldown_lock(root):
        data: dict[str, Any] = {}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, ValueError):
                data = {}

        entry = data.get(key)
        last_ts: float | None = None
        if isinstance(entry, dict):
            raw_ts = entry.get("timestamp")
            if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
                last_ts = float(raw_ts)
        elif isinstance(entry, (int, float)) and not isinstance(entry, bool):
            last_ts = float(entry)

        if last_ts is not None and math.isfinite(last_ts):
            elapsed = cur - last_ts
            if 0 <= elapsed < cooldown:
                return False

        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            ts_val: float | None = None
            if isinstance(v, dict):
                raw_ts = v.get("timestamp")
                if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
                    ts_val = float(raw_ts)
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                ts_val = float(v)
            if ts_val is not None and math.isfinite(ts_val) and abs(cur - ts_val) <= 86400:
                cleaned[k] = v

        cleaned[key] = {"timestamp": cur, "pane_id": str(pane_id)}
        _atomic_write_json(path, cleaned)
        return True


def play_sound(sound_name: str) -> bool:
    """Spawn ``afplay <path>`` detached and non-blocking on macOS when the sound exists."""
    if sys.platform != "darwin":
        return False
    sound_path = resolve_sound_path(sound_name)
    if sound_path is None:
        return False
    afplay_bin = shutil.which("afplay")
    if not afplay_bin:
        return False
    try:
        subprocess.Popen(
            [afplay_bin, str(sound_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def speak_text(text: str, *, voice: str = "", rate: int = 200) -> bool:
    """Spawn macOS ``say`` detached and non-blocking with optional voice and rate."""
    if sys.platform != "darwin":
        return False
    cleaned = " ".join(str(text or "").replace("\x00", "").split())
    while cleaned.startswith("-"):
        cleaned = cleaned[1:].lstrip()
    if not cleaned:
        return False
    say_bin = shutil.which("say")
    if not say_bin:
        return False

    cmd = [say_bin]
    clean_voice = str(voice or "").strip()
    if clean_voice:
        cmd.extend(["-v", clean_voice])
    rate_int = _parse_rate(rate, default=0)
    if rate_int > 0:
        cmd.extend(["-r", str(rate_int)])
    cmd.append(cleaned)

    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def _alert_spoken_text(mode: str, *, agent: str = "", title: str = "") -> str:
    clean_title = " ".join(str(title or "").split())
    clean_agent = " ".join(str(agent or "").split())
    subject = clean_title or clean_agent or "agent"
    suffix = "waiting" if mode == "waiting" else "ready"
    return f"{subject} {suffix}"


def _configured_sound_name(alerts_cfg: dict[str, Any], mode: str) -> str:
    sound_key = "done_sound" if mode == "done" else "waiting_sound"
    default_sound = "Pop" if mode == "done" else "Glass"
    raw = alerts_cfg.get(sound_key, default_sound)
    return "" if raw is None else str(raw)


def trigger_alert(
    cfg: dict[str, Any],
    session: str,
    pane_id: str,
    mode: str,
    *,
    agent: str = "",
    title: str = "",
    is_focused: bool = False,
) -> dict[str, bool]:
    """Trigger configured sound and/or spoken alerts for a waiting/done pane."""
    result: dict[str, bool] = {"sound": False, "speak": False}
    alerts_cfg = (cfg or {}).get("alerts", {})
    if not isinstance(alerts_cfg, dict):
        return result

    sound_enabled = bool(alerts_cfg.get("sound_enabled", False))
    speak_enabled = bool(alerts_cfg.get("speak_enabled", False))
    if speak_enabled:
        try:
            from panemog.redact import is_redacted

            if is_redacted(session):
                speak_enabled = False
        except Exception:
            pass
    if not sound_enabled and not speak_enabled:
        return result

    only_when_unfocused = bool(alerts_cfg.get("only_when_unfocused", True))
    if only_when_unfocused and is_focused:
        return result

    respect_dnd = bool(alerts_cfg.get("respect_dnd", True))
    if respect_dnd and is_dnd_active():
        return result

    norm_mode = "done" if mode == "done" else "waiting"
    cooldown_seconds = _parse_cooldown(alerts_cfg.get("cooldown_seconds", 15), default=15.0)
    if not check_and_update_cooldown(session, pane_id, norm_mode, cooldown_seconds):
        return result

    if sound_enabled:
        sound_name = _configured_sound_name(alerts_cfg, norm_mode)
        result["sound"] = play_sound(sound_name)

    if speak_enabled:
        spoken = _alert_spoken_text(norm_mode, agent=agent, title=title)
        voice = str(alerts_cfg.get("speak_voice") or "")
        rate = _parse_rate(alerts_cfg.get("speak_rate", 200), default=200)
        result["speak"] = speak_text(spoken, voice=voice, rate=rate)

    if result["sound"] or result["speak"]:
        log(
            f"[{session}:{pane_id}] alert mode={norm_mode} "
            f"sound={result['sound']} speak={result['speak']}"
        )
    return result


def cmd_alert(args: argparse.Namespace) -> int:
    """Dispatch ``mog alert <status|test>`` CLI subcommands."""
    action = getattr(args, "alert_action", None)
    if not action:
        alert_parser = getattr(args, "_alert_parser", None)
        if alert_parser is not None:
            alert_parser.print_help()
        else:
            print("Usage: mog alert {status,test} ...", file=sys.stderr)
        return 2

    cfg_override = getattr(args, "config", None)
    cfg = load_config(cfg_override)
    raw_alerts = cfg.get("alerts", {})
    alerts_cfg = raw_alerts if isinstance(raw_alerts, dict) else {}

    if action == "status":
        dnd = is_dnd_active()
        waiting_sound = _configured_sound_name(alerts_cfg, "waiting")
        done_sound = _configured_sound_name(alerts_cfg, "done")
        waiting_path = resolve_sound_path(waiting_sound)
        done_path = resolve_sound_path(done_sound)

        if getattr(args, "json", False):
            payload = {
                "config_path": str(config_path(cfg_override)),
                "platform": sys.platform,
                "dnd_active": dnd,
                "alerts": dict(alerts_cfg),
                "resolved_sounds": {
                    "waiting": str(waiting_path) if waiting_path else None,
                    "done": str(done_path) if done_path else None,
                },
                "tools": {
                    "afplay": shutil.which("afplay"),
                    "say": shutil.which("say"),
                },
            }
            print(json.dumps(payload, indent=2))
            return 0

        print(f"Alerts status ({config_path(cfg_override)})")
        print(f"  platform: {sys.platform}")
        print(f"  sound_enabled: {bool(alerts_cfg.get('sound_enabled', False))}")
        print(
            f"  waiting_sound: {waiting_sound or '(none)'} -> {waiting_path or 'not found'}"
        )
        print(f"  done_sound: {done_sound or '(none)'} -> {done_path or 'not found'}")
        print(f"  speak_enabled: {bool(alerts_cfg.get('speak_enabled', False))}")
        voice_str = str(alerts_cfg.get("speak_voice") or "") or "(system default)"
        print(f"  speak_voice: {voice_str}")
        print(f"  speak_rate: {alerts_cfg.get('speak_rate', 200)}")
        print(f"  cooldown_seconds: {alerts_cfg.get('cooldown_seconds', 15)}")
        print(f"  only_when_unfocused: {bool(alerts_cfg.get('only_when_unfocused', True))}")
        print(f"  respect_dnd: {bool(alerts_cfg.get('respect_dnd', True))}")
        print(f"  dnd_active: {dnd}")
        return 0

    if action == "test":
        mode = "done" if getattr(args, "mode", "waiting") == "done" else "waiting"
        explicit_sound = bool(getattr(args, "sound", False))
        explicit_speak = bool(getattr(args, "speak", False))
        if explicit_sound or explicit_speak:
            do_sound = explicit_sound
            do_speak = explicit_speak
        else:
            cfg_sound = bool(alerts_cfg.get("sound_enabled", False))
            cfg_speak = bool(alerts_cfg.get("speak_enabled", False))
            if cfg_sound or cfg_speak:
                do_sound = cfg_sound
                do_speak = cfg_speak
            else:
                do_sound = True
                do_speak = True

        all_ok = True
        if do_sound:
            sound_name = _configured_sound_name(alerts_cfg, mode)
            sound_ok = play_sound(sound_name)
            status_label = "ok" if sound_ok else "failed"
            print(f"Sound ({mode}): {sound_name or '(none)'} -> {status_label}")
            all_ok = all_ok and sound_ok

        if do_speak:
            spoken = _alert_spoken_text(mode, agent="panemog", title="panemog")
            voice = str(alerts_cfg.get("speak_voice") or "")
            rate = _parse_rate(alerts_cfg.get("speak_rate", 200), default=200)
            speak_ok = speak_text(spoken, voice=voice, rate=rate)
            status_label = "ok" if speak_ok else "failed"
            print(f"Speak ({mode}): {spoken!r} -> {status_label}")
            all_ok = all_ok and speak_ok

        return 0 if all_ok else 1

    print(f"Unknown alert action: {action!r}", file=sys.stderr)
    return 2
