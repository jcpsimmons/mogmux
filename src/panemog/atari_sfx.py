"""Maximalist Atari 2600 Sound-On mode (`mog sound`) and non-blocking SFX playback."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import importlib.resources
import json
import math
import os
from pathlib import Path
import random
import re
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

from panemog import alerts as _alerts
from panemog.alerts import is_dnd_active as _orig_is_dnd_active
from panemog.config import load_config
from panemog.state import list_pane_states, log, state_dir

is_dnd_active = _orig_is_dnd_active

SFX_DIR = Path(__file__).resolve().parent / "assets" / "sfx"
SFX_VARIANTS_DIR = SFX_DIR / "variants"

_VARIANT_SUFFIX_RE = re.compile(r"_v(\d+)$")
_MUSICAL_RATES: tuple[float, ...] = (0.8909, 0.9439, 1.0, 1.0, 1.0595, 1.1225, 1.1892)

CUE_ALIASES: dict[str, str] = {
    "boot": "boot_fanfare.wav",
    "boot_fanfare": "boot_fanfare.wav",
    "waiting": "waiting_boss.wav",
    "waiting_boss": "waiting_boss.wav",
    "working": "working_rev.wav",
    "working_rev": "working_rev.wav",
    "clear": "clear_zap.wav",
    "clear_zap": "clear_zap.wav",
    "wispr": "wispr_launch.wav",
    "wispr_launch": "wispr_launch.wav",
    "pane_add": "pane_add.wav",
    "pane_close": "pane_close.wav",
    "balance": "balance_snap.wav",
    "balance_snap": "balance_snap.wav",
    "popup_open": "popup_open.wav",
    "popup_close": "popup_close.wav",
    "overdrive": "overdrive_6up.wav",
    "overdrive_6up": "overdrive_6up.wav",
}

DEFAULT_CUE_COOLDOWNS: dict[str, float] = {
    "hover": 0.06,
    "working": 0.25,
}

DEFAULT_CUE_VOLUMES: dict[str, float] = {
    "hover": 0.45,
}

DEFAULT_VOLUME = 0.85

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSY_VALUES = frozenset({"0", "false", "no", "off"})

__all__ = [
    "SFX_DIR",
    "SFX_VARIANTS_DIR",
    "CUE_ALIASES",
    "DEFAULT_CUE_COOLDOWNS",
    "sound_enabled_path",
    "sfx_dir",
    "sfx_variants_dir",
    "list_cues",
    "list_cue_variants",
    "select_cue_variant",
    "is_sound_enabled",
    "set_sound_enabled",
    "resolve_cue_path",
    "record_ack_combo",
    "check_and_update_cue_cooldown",
    "play_cue",
    "play_working_or_overdrive",
    "cmd_sound",
]


def _check_dnd() -> bool:
    """Respect patches on either ``panemog.atari_sfx.is_dnd_active`` or ``panemog.alerts.is_dnd_active``."""
    try:
        if is_dnd_active is not _orig_is_dnd_active:
            return bool(is_dnd_active())
        return bool(_alerts.is_dnd_active())
    except Exception:
        return False


def sfx_dir() -> Path:
    """Return the packaged directory containing synthesized Atari 2600 WAV cues."""
    if SFX_DIR.is_dir():
        return SFX_DIR
    try:
        res = importlib.resources.files("panemog").joinpath("assets/sfx")
        res_path = Path(str(res))
        if res_path.is_dir():
            return res_path
    except Exception:
        pass
    return SFX_DIR


def sfx_variants_dir() -> Path:
    """Return the packaged directory containing varied Atari SF2 alternate WAV cues."""
    if SFX_VARIANTS_DIR.is_dir():
        return SFX_VARIANTS_DIR
    base = sfx_dir()
    cand = base / "variants"
    if cand.is_dir():
        return cand
    return SFX_VARIANTS_DIR


def _variant_sort_key(path: Path) -> tuple[int, str]:
    match = _VARIANT_SUFFIX_RE.search(path.stem)
    if match:
        return (int(match.group(1)), path.name)
    return (0, path.name)


def list_cue_variants(base_path: Path) -> list[Path]:
    """Return ``[base_path]`` plus sorted ``variants/<stem>_v*.wav`` alternate takes."""
    if not base_path.is_file():
        return []
    variants_root = sfx_variants_dir()
    extras: list[Path] = []
    if variants_root.is_dir():
        prefix = f"{base_path.stem}_v"
        for p in variants_root.glob(f"{prefix}*.wav"):
            if p.is_file():
                extras.append(p)
        extras.sort(key=_variant_sort_key)
    return [base_path, *extras]


def list_cues() -> list[str]:
    """Return sorted WAV stem names available in the SFX directory."""
    root = sfx_dir()
    if not root.is_dir():
        return []
    return sorted(p.stem for p in root.glob("*.wav") if p.is_file())


def sound_enabled_path() -> Path:
    """Return the atomic sentinel file path for binary sound-on state."""
    return state_dir() / "sound_enabled"


def _atomic_write_text(path: Path, text: str, *, prefix: str = ".tmp-sfx-") -> None:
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


def _atomic_write_json(path: Path, data: dict[str, Any], *, prefix: str = ".tmp-sfx-") -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False), prefix=prefix)


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


@contextmanager
def _state_lock(filename: str) -> Iterator[None]:
    root = state_dir()
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / filename
    if fcntl is None:
        yield
        return
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def is_sound_enabled(cfg: dict[str, Any] | None = None) -> bool:
    """Return whether Atari 2600 sound-on mode is active.

    Precedence:
    1. ``PANEMOG_SOUND`` env var (``1/true/yes/on`` or ``0/false/no/off``)
    2. Atomic sentinel file ``state_dir() / "sound_enabled"``
    3. ``bool((cfg or {}).get("sound", {}).get("enabled", False))``
    """
    env_raw = os.environ.get("PANEMOG_SOUND")
    if env_raw is not None:
        env_norm = env_raw.strip().lower()
        if env_norm in _TRUTHY_VALUES:
            return True
        if env_norm in _FALSY_VALUES:
            return False

    sentinel = sound_enabled_path()
    try:
        if sentinel.is_file():
            raw = sentinel.read_text(encoding="utf-8").strip().lower()
            if raw in _TRUTHY_VALUES or raw == "":
                return True
            if raw in _FALSY_VALUES:
                return False
    except OSError:
        pass

    sound_cfg = (cfg or {}).get("sound", {})
    if isinstance(sound_cfg, dict):
        return bool(sound_cfg.get("enabled", False))
    return False


def set_sound_enabled(enabled: bool) -> bool:
    """Atomically persist binary sound-on state to ``state_dir() / 'sound_enabled'``."""
    val = bool(enabled)
    _atomic_write_text(sound_enabled_path(), "1\n" if val else "0\n", prefix=".tmp-sound-")
    return val


def _normalize_slot(slot: int | None) -> int:
    if slot is None or isinstance(slot, bool):
        return 1
    try:
        idx = int(slot)
    except (TypeError, ValueError):
        return 1
    if idx < 1:
        return 1
    return ((idx - 1) % 6) + 1


def _normalize_agent(agent: str | None) -> str:
    raw = str(agent or "").strip().lower()
    if raw in ("claude", "claude-code", "cc"):
        return "claude"
    if raw in ("codex", "cdx"):
        return "codex"
    if raw in ("agy", "antigravity"):
        return "agy"
    return "agy"


def _clamp_combo(combo: int | None) -> int:
    if combo is None or isinstance(combo, bool):
        return 1
    try:
        val = int(combo)
    except (TypeError, ValueError):
        return 1
    return max(1, min(4, val))


def resolve_cue_path(
    cue: str,
    *,
    slot: int | None = None,
    agent: str | None = None,
    combo: int | None = None,
) -> Path | None:
    """Map a logical cue name or direct WAV stem to an existing packaged WAV path."""
    if not isinstance(cue, str):
        return None
    raw = cue.strip().lower()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        return None

    stem = raw[:-4] if raw.endswith(".wav") else raw
    if not stem or "." in stem:
        return None

    if stem == "hover":
        filename = f"hover_{_normalize_slot(slot)}.wav"
    elif stem == "done":
        filename = f"done_{_normalize_agent(agent)}.wav"
    elif stem in ("ack", "ack_combo"):
        filename = f"ack_combo_{_clamp_combo(combo)}.wav"
    elif stem in CUE_ALIASES:
        filename = CUE_ALIASES[stem]
    else:
        filename = f"{stem}.wav"

    candidate = sfx_dir() / filename
    if candidate.is_file():
        return candidate
    variant_candidate = sfx_variants_dir() / filename
    if variant_candidate.is_file():
        return variant_candidate
    return None


def _is_variation_enabled(cfg: dict[str, Any] | None = None) -> bool:
    env_raw = os.environ.get("PANEMOG_SOUND_VARY")
    if env_raw is not None:
        env_norm = env_raw.strip().lower()
        if env_norm in _TRUTHY_VALUES:
            return True
        if env_norm in _FALSY_VALUES:
            return False

    sound_cfg = (cfg or {}).get("sound", {})
    if isinstance(sound_cfg, dict) and "vary" in sound_cfg:
        return bool(sound_cfg.get("vary", True))
    return True


def _pick_musical_rate(last_rate: float | None, *, allow_rate_shift: bool) -> float:
    if not allow_rate_shift:
        return 1.0
    candidates = [
        r for r in _MUSICAL_RATES
        if last_rate is None or abs(r - last_rate) > 1e-3
    ]
    if not candidates:
        candidates = list(_MUSICAL_RATES)
    return float(random.choice(candidates))


def select_cue_variant(
    base_path: Path,
    cue_key: str,
    *,
    allow_rate_shift: bool = True,
) -> tuple[Path, float]:
    """Select a non-repeating alternate take and musical rate across processes."""
    variants = list_cue_variants(base_path)
    if not variants:
        return (base_path, 1.0)
    by_name = {p.name: p for p in variants}
    base_key = base_path.stem
    allow_rate = bool(allow_rate_shift and cue_key != "hover")
    path = state_dir() / "sfx_variants.json"

    with _state_lock(".sfx_variants.lock"):
        data = _load_json_dict(path)
        entry = data.get(base_key)

        # Deterministic first play in fresh state dir: play canonical base WAV at 1.0x
        if not isinstance(entry, dict) or "last" not in entry:
            bag = [p.name for p in variants[1:]]
            random.shuffle(bag)
            data[base_key] = {
                "last": base_path.name,
                "bag": bag,
                "last_rate": 1.0,
                "updated_at": time.time(),
            }
            _atomic_write_json(path, data, prefix=".tmp-sfxv-")
            return (base_path, 1.0)

        last_name = str(entry.get("last") or "")
        raw_bag = entry.get("bag")
        bag: list[str] = (
            [str(item) for item in raw_bag if str(item) in by_name]
            if isinstance(raw_bag, list)
            else []
        )

        if not bag:
            bag = [p.name for p in variants]
            random.shuffle(bag)
            if len(bag) > 1 and bag[0] == last_name:
                bag.append(bag.pop(0))

        chosen_name = bag.pop(0)
        if len(variants) > 1 and chosen_name == last_name and bag:
            bag.append(chosen_name)
            chosen_name = bag.pop(0)

        raw_last_rate = entry.get("last_rate")
        last_rate = (
            float(raw_last_rate)
            if isinstance(raw_last_rate, (int, float)) and not isinstance(raw_last_rate, bool)
            else None
        )
        rate = _pick_musical_rate(last_rate, allow_rate_shift=allow_rate)

        data[base_key] = {
            "last": chosen_name,
            "bag": bag,
            "last_rate": rate,
            "updated_at": time.time(),
        }
        _atomic_write_json(path, data, prefix=".tmp-sfxv-")
        return (by_name.get(chosen_name, base_path), rate)


def _cue_cooldown_key(cue: str) -> str:
    raw = str(cue or "").strip().lower()
    stem = raw[:-4] if raw.endswith(".wav") else raw
    if stem == "hover" or (stem.startswith("hover_") and stem[6:].isdigit()):
        return "hover"
    if stem in ("working", "working_rev"):
        return "working"
    return stem


def _parse_positive_float(raw: Any, default: float) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val) or val < 0:
        return default
    return val


def check_and_update_cue_cooldown(
    cue_key: str,
    cooldown_seconds: float,
    *,
    now: float | None = None,
) -> bool:
    """Atomically enforce per-cue debouncing in ``state_dir() / 'sfx_cooldowns.json'``."""
    cooldown = _parse_positive_float(cooldown_seconds, 0.0)
    if cooldown <= 0:
        return True

    cur = time.time() if now is None else float(now)
    if not math.isfinite(cur):
        return True

    norm_key = (cue_key or "").strip().lower()
    if not norm_key:
        return True

    path = state_dir() / "sfx_cooldowns.json"
    with _state_lock(".sfx_cooldowns.lock"):
        data = _load_json_dict(path)

        last_raw = data.get(norm_key)
        last_ts: float | None = None
        if isinstance(last_raw, (int, float)) and not isinstance(last_raw, bool):
            last_ts = float(last_raw)
        elif isinstance(last_raw, dict):
            ts_inner = last_raw.get("timestamp")
            if isinstance(ts_inner, (int, float)) and not isinstance(ts_inner, bool):
                last_ts = float(ts_inner)

        if last_ts is not None and math.isfinite(last_ts):
            elapsed = cur - last_ts
            if 0 <= elapsed < cooldown:
                return False

        cleaned: dict[str, float] = {}
        for k, v in data.items():
            ts_val: float | None = None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                ts_val = float(v)
            elif isinstance(v, dict):
                ts_inner = v.get("timestamp")
                if isinstance(ts_inner, (int, float)) and not isinstance(ts_inner, bool):
                    ts_val = float(ts_inner)
            if ts_val is not None and math.isfinite(ts_val) and abs(cur - ts_val) <= 86400:
                cleaned[str(k)] = ts_val

        cleaned[norm_key] = cur
        _atomic_write_json(path, cleaned)
        return True


def record_ack_combo(
    session: str,
    *,
    window_seconds: float = 12.0,
    now: float | None = None,
) -> int:
    """Increment and return the per-session ack combo level (1..4) within ``window_seconds``."""
    sess = (session or "default").strip() or "default"
    window = _parse_positive_float(window_seconds, 0.0)
    cur = time.time() if now is None else float(now)
    if not math.isfinite(cur):
        return 1

    path = state_dir() / "sfx_combo.json"
    with _state_lock(".sfx_combo.lock"):
        data = _load_json_dict(path)

        combo = 1
        entry = data.get(sess)
        if window > 0 and isinstance(entry, dict):
            raw_count = entry.get("count")
            raw_ts = entry.get("timestamp")
            if (
                isinstance(raw_count, int)
                and not isinstance(raw_count, bool)
                and isinstance(raw_ts, (int, float))
                and not isinstance(raw_ts, bool)
            ):
                prev_ts = float(raw_ts)
                if math.isfinite(prev_ts):
                    elapsed = cur - prev_ts
                    if 0 <= elapsed < window:
                        combo = min(4, max(1, raw_count) + 1)

        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            if not isinstance(v, dict):
                continue
            ts_val = v.get("timestamp")
            if (
                isinstance(ts_val, (int, float))
                and not isinstance(ts_val, bool)
                and math.isfinite(float(ts_val))
                and abs(cur - float(ts_val)) <= 86400
            ):
                cleaned[str(k)] = v

        cleaned[sess] = {"count": combo, "timestamp": cur}
        _atomic_write_json(path, cleaned)
        return combo


def _resolve_volume(
    cue_key: str,
    cfg: dict[str, Any] | None,
    volume: float | None,
) -> float:
    if volume is not None and not isinstance(volume, bool):
        try:
            v = float(volume)
            if math.isfinite(v):
                return max(0.0, min(2.0, v))
        except (TypeError, ValueError):
            pass

    sound_cfg = (cfg or {}).get("sound", {})
    if isinstance(sound_cfg, dict) and "volume" in sound_cfg:
        raw_cfg_vol = sound_cfg.get("volume")
        if raw_cfg_vol is not None and not isinstance(raw_cfg_vol, bool):
            try:
                v = float(raw_cfg_vol)
                if math.isfinite(v):
                    return max(0.0, min(2.0, v))
            except (TypeError, ValueError):
                pass

    return DEFAULT_CUE_VOLUMES.get(cue_key, DEFAULT_VOLUME)


def _format_volume(vol: float) -> str:
    text = f"{vol:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def _resolve_player_cmd(
    wav_path: Path,
    volume: float,
    *,
    rate: float = 1.0,
) -> list[str] | None:
    if sys.platform == "darwin":
        afplay_bin = shutil.which("afplay")
        if not afplay_bin:
            return None
        if abs(rate - 1.0) > 1e-4:
            return [
                afplay_bin,
                "-v",
                _format_volume(volume),
                "-r",
                f"{rate:.4f}",
                "-q",
                "1",
                str(wav_path),
            ]
        return [afplay_bin, "-v", _format_volume(volume), str(wav_path)]

    paplay_bin = shutil.which("paplay")
    if paplay_bin:
        pa_vol = int(round(max(0.0, min(1.0, volume)) * 65536))
        return [paplay_bin, f"--volume={pa_vol}", str(wav_path)]

    aplay_bin = shutil.which("aplay")
    if aplay_bin:
        return [aplay_bin, "-q", str(wav_path)]

    return None


def _cue_cooldown_seconds(cue_key: str, cfg: dict[str, Any] | None) -> float:
    sound_cfg = (cfg or {}).get("sound", {})
    if isinstance(sound_cfg, dict):
        custom = sound_cfg.get("cooldowns")
        if isinstance(custom, dict) and cue_key in custom:
            return _parse_positive_float(custom.get(cue_key), DEFAULT_CUE_COOLDOWNS.get(cue_key, 0.0))
    return DEFAULT_CUE_COOLDOWNS.get(cue_key, 0.0)


def play_cue(
    cue: str,
    cfg: dict[str, Any] | None = None,
    *,
    slot: int | None = None,
    agent: str | None = None,
    combo: int | None = None,
    force: bool = False,
    volume: float | None = None,
    vary: bool | None = None,
) -> bool:
    """Play an Atari 2600 SFX cue detached and non-blocking; never blocks or raises."""
    try:
        if not force:
            if not is_sound_enabled(cfg):
                return False
            sound_cfg = (cfg or {}).get("sound", {})
            respect_dnd = (
                bool(sound_cfg.get("respect_dnd", True))
                if isinstance(sound_cfg, dict)
                else True
            )
            if respect_dnd and _check_dnd():
                return False

        wav_path = resolve_cue_path(cue, slot=slot, agent=agent, combo=combo)
        if wav_path is None:
            return False

        cue_key = _cue_cooldown_key(cue)
        if not force:
            cooldown = _cue_cooldown_seconds(cue_key, cfg)
            if cooldown > 0 and not check_and_update_cue_cooldown(cue_key, cooldown):
                return False

        should_vary = _is_variation_enabled(cfg) if vary is None else bool(vary)
        is_explicit_variant = wav_path.parent == sfx_variants_dir() or bool(
            _VARIANT_SUFFIX_RE.search(wav_path.stem)
        )
        rate = 1.0
        if should_vary and not is_explicit_variant:
            wav_path, rate = select_cue_variant(
                wav_path,
                cue_key,
                allow_rate_shift=(cue_key != "hover"),
            )

        vol = _resolve_volume(cue_key, cfg, volume)
        cmd = _resolve_player_cmd(wav_path, vol, rate=rate)
        if not cmd:
            return False

        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except Exception as exc:
        log(f"atari_sfx play_cue({cue!r}) failed: {exc}")
        return False


def play_working_or_overdrive(
    session: str,
    cfg: dict[str, Any] | None = None,
) -> bool:
    """Play ``overdrive_6up`` when all >=4 active panes are working, else ``working_rev``."""
    try:
        if not is_sound_enabled(cfg):
            return False
        states = list_pane_states(session)
        active = [st for st in states if st.get("status") != "fresh"]
        working_count = sum(1 for st in active if st.get("status") == "working")
        cue = "overdrive_6up" if len(active) >= 4 and working_count == len(active) else "working"
        return play_cue(cue, cfg)
    except Exception:
        return play_cue("working", cfg)


def _sound_status_payload(cfg: dict[str, Any], cfg_override: str | None = None) -> dict[str, Any]:
    root = sfx_dir()
    vroot = sfx_variants_dir()
    cues = list_cues()
    variant_paths = (
        sorted(p for p in vroot.glob("*.wav") if p.is_file())
        if vroot.is_dir()
        else []
    )
    total_bytes = sum((root / f"{stem}.wav").stat().st_size for stem in cues if (root / f"{stem}.wav").is_file())
    variant_bytes = sum(p.stat().st_size for p in variant_paths)
    sentinel = sound_enabled_path()
    return {
        "enabled": is_sound_enabled(cfg),
        "vary_enabled": _is_variation_enabled(cfg),
        "dnd_active": _check_dnd(),
        "env_override": os.environ.get("PANEMOG_SOUND"),
        "sentinel_path": str(sentinel),
        "sentinel_exists": sentinel.is_file(),
        "platform": sys.platform,
        "sfx_dir": str(root),
        "sfx_variants_dir": str(vroot),
        "cue_count": len(cues),
        "variant_count": len(variant_paths),
        "total_cue_files": len(cues) + len(variant_paths),
        "total_bytes": total_bytes,
        "variant_bytes": variant_bytes,
        "cues": cues,
        "tools": {
            "afplay": shutil.which("afplay"),
            "paplay": shutil.which("paplay"),
            "aplay": shutil.which("aplay"),
        },
        "config_loaded": cfg_override is not None,
    }


def cmd_sound(args: argparse.Namespace) -> int:
    """Dispatch ``mog sound <on|off|toggle|status|test> [cue]`` CLI subcommands."""
    raw_action = getattr(args, "sound_action", None)
    if raw_action is None:
        raw_action = getattr(args, "action", None)

    if not raw_action:
        sound_parser = getattr(args, "_sound_parser", None)
        if sound_parser is not None:
            sound_parser.print_help()
            return 2
        action = "status"
    else:
        action = str(raw_action).strip().lower()

    cfg_override = getattr(args, "config", None)
    cfg = load_config(cfg_override)
    use_json = bool(getattr(args, "json", False))

    if action == "on":
        enabled = set_sound_enabled(True)
        if use_json:
            print(json.dumps({"ok": True, "enabled": enabled, "sentinel_path": str(sound_enabled_path())}, indent=2))
        else:
            print("Atari sound: on")
        return 0

    if action == "off":
        enabled = set_sound_enabled(False)
        if use_json:
            print(json.dumps({"ok": True, "enabled": enabled, "sentinel_path": str(sound_enabled_path())}, indent=2))
        else:
            print("Atari sound: off")
        return 0

    if action == "toggle":
        enabled = set_sound_enabled(not is_sound_enabled(cfg))
        if use_json:
            print(json.dumps({"ok": True, "enabled": enabled, "sentinel_path": str(sound_enabled_path())}, indent=2))
        else:
            print(f"Atari sound: {'on' if enabled else 'off'}")
        return 0

    if action == "status":
        payload = _sound_status_payload(cfg, cfg_override)
        if use_json:
            print(json.dumps(payload, indent=2))
            return 0
        print(f"Atari sound: {'on' if payload['enabled'] else 'off'}")
        print(f"  sentinel: {payload['sentinel_path']} (exists={payload['sentinel_exists']})")
        if payload["env_override"] is not None:
            print(f"  PANEMOG_SOUND: {payload['env_override']!r}")
        print(f"  dnd_active: {payload['dnd_active']}")
        print(
            f"  sfx_dir: {payload['sfx_dir']} "
            f"({payload['cue_count']} base + {payload['variant_count']} variants "
            f"= {payload['total_cue_files']} total WAVs, "
            f"{payload['total_bytes'] + payload['variant_bytes']} B)"
        )
        return 0

    if action == "test":
        cue = str(getattr(args, "cue", None) or "boot").strip() or "boot"
        slot = getattr(args, "slot", None)
        agent = getattr(args, "agent", None)
        combo = getattr(args, "combo", None)
        volume = getattr(args, "volume", None)
        wav_path = resolve_cue_path(cue, slot=slot, agent=agent, combo=combo)
        if wav_path is None:
            msg = f"Unknown sound cue: {cue!r}"
            if use_json:
                print(json.dumps({"ok": False, "cue": cue, "error": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2

        ok = play_cue(
            cue,
            cfg,
            slot=slot,
            agent=agent,
            combo=combo,
            force=True,
            volume=volume,
        )
        if use_json:
            print(json.dumps({"ok": ok, "cue": cue, "path": str(wav_path)}, indent=2))
        else:
            print(f"Sound test ({cue}): {wav_path.name} -> {'ok' if ok else 'failed'}")
        return 0 if ok else 1

    msg = f"Unknown sound action: {action!r}"
    if use_json:
        print(json.dumps({"ok": False, "error": msg}, indent=2))
    else:
        print(msg, file=sys.stderr)
    return 2
