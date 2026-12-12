"""Retro pane-title animations and Synthworld streak banners (#1 CRT clear, #2 glitch decode, #6 streaks)."""

from __future__ import annotations

from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import random
import re
import tempfile
import time
from typing import Any, Callable, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

from panemog.atari_sfx import play_cue
from panemog.config import format_pane_title
from panemog.gitinfo import pane_title_with_git
from panemog.sender import format_terminal_pane_id
from panemog.state import (
    _safe_segment,
    load_pane_state,
    log,
    normalize_pane_id,
    pane_state_path,
    state_dir,
)
from panemog.zellij import rename_pane

GLITCH_GLYPHS = "░▒▓█▌▀▐┼═◆✦"
DEFAULT_STREAK_WINDOW_SEC = 20.0
DEFAULT_TOAST_TTL_SEC = 4.0

_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

__all__ = [
    "GLITCH_GLYPHS",
    "DEFAULT_STREAK_WINDOW_SEC",
    "DEFAULT_TOAST_TTL_SEC",
    "is_fx_enabled",
    "crt_clear_frames",
    "play_crt_clear_fx",
    "glitch_title_frames",
    "animate_glitch_title",
    "streak_state_path",
    "toast_path",
    "resolve_streak_tier",
    "record_streak_clear",
    "read_active_toast",
    "render_toast_banner",
]


def _is_env_no_fx() -> bool:
    raw = os.environ.get("PANEMOG_NO_FX")
    if raw is None:
        return False
    return raw.strip().lower() in _TRUTHY_VALUES


def _is_retro_cfg_enabled(
    cfg: dict[str, Any] | None = None,
    feature_key: str | None = None,
) -> bool:
    """Return True unless ``cfg['retro']`` disables retro effects or ``feature_key``."""
    retro_cfg = (cfg or {}).get("retro") if isinstance(cfg, dict) else None
    if isinstance(retro_cfg, dict):
        if not bool(retro_cfg.get("enabled", True)):
            return False
        if feature_key is not None and not bool(retro_cfg.get(feature_key, True)):
            return False
    return True


def is_fx_enabled(
    cfg: dict[str, Any] | None = None,
    feature_key: str | None = None,
) -> bool:
    """Return True unless ``PANEMOG_NO_FX`` or ``cfg['retro']`` disables the effect."""
    if _is_env_no_fx():
        return False
    return _is_retro_cfg_enabled(cfg, feature_key)


def _load_any_pane_state(session: str, pane_id: str) -> dict[str, Any]:
    """Load pane state checking exact, normalized, and ``terminal_``-prefixed IDs."""
    st = load_pane_state(session, pane_id)
    if st:
        return st
    norm_id = normalize_pane_id(pane_id)
    if norm_id and norm_id != pane_id and pane_state_path(session, norm_id).is_file():
        st = load_pane_state(session, norm_id)
        if st:
            return st
    term_id = format_terminal_pane_id(pane_id)
    if term_id and term_id != pane_id and pane_state_path(session, term_id).is_file():
        st = load_pane_state(session, term_id)
        if st:
            return st
    return {}


def _has_flash_token(session: str, pane_id: str) -> bool:
    st = _load_any_pane_state(session, pane_id)
    return bool(st.get("flash_token"))


def _is_session_redacted(session: str) -> bool:
    try:
        from panemog.redact import is_redacted

        return bool(is_redacted(session))
    except Exception:
        return False


def _redact_task_title(task_title: str, *, pane_id: str, agent_name: str) -> str:
    try:
        from panemog.redact import redact_title

        return redact_title(task_title, slot=pane_id, agent=agent_name)
    except Exception:
        return "work"


def _run_frame_sequence(
    session: str,
    term_id: str,
    intermediate_frames: list[str],
    final_frame: str,
    *,
    step_ms: int,
    sleep_fn: Callable[[float], None],
    rename_fn: Callable[[str | None, str, str], Any],
    abort_check_fn: Callable[[], bool] | None = None,
) -> bool:
    """Step through pane header frames strictly via Zellij ``rename_fn``, never touching stdio."""
    if abort_check_fn is not None and abort_check_fn():
        return False

    step_sec = max(0.0, float(step_ms) / 1000.0)
    mutated = False
    failed = False

    for idx, frame in enumerate(intermediate_frames):
        if idx > 0 and abort_check_fn is not None and abort_check_fn():
            return False
        try:
            ok = rename_fn(session, term_id, frame)
        except Exception as exc:
            log(f"[{session}:{term_id}] retro_fx rename error: {exc!r}")
            failed = True
            break
        if ok is False:
            failed = True
            break
        mutated = True
        if step_sec > 0.0:
            sleep_fn(step_sec)

    if failed and not mutated:
        return False

    if abort_check_fn is not None and abort_check_fn():
        return False

    try:
        final_ok = rename_fn(session, term_id, final_frame)
    except Exception as exc:
        log(f"[{session}:{term_id}] retro_fx final rename error: {exc!r}")
        return False

    return (not failed) and (final_ok is not False)


def crt_clear_frames(final_title: str = "○ new session", *, width: int = 20) -> list[str]:
    """Build 4 horizontal CRT phosphor pinch frames followed by ``final_title``."""
    w = max(8, int(width))

    inner1 = max(6, w - 4)
    side1 = inner1 // 3
    mid1 = inner1 - (2 * side1)
    frame1 = f"[{'▓' * side1}{'▒' * mid1}{'▓' * side1}]"

    core2 = "[ ✦ ]"
    target2 = max(len(core2) + 2, (w * 3) // 4)
    wing2 = max(1, (target2 - len(core2)) // 2)
    outer2 = (wing2 + 1) // 2
    inner2 = wing2 // 2
    wing_l = ("━" * outer2) + ("═" * inner2)
    wing_r = ("═" * inner2) + ("━" * outer2)
    frame2 = f"{wing_l}{core2}{wing_r}"

    target3 = max(5, int(w * 0.65))
    half3 = max(1, (target3 - 1) // 2)
    frame3 = f"{'─' * half3}✦{'─' * half3}"
    frame4 = f"{' ' * half3}·{' ' * half3}"

    return [frame1, frame2, frame3, frame4, final_title]


def play_crt_clear_fx(
    session: str,
    pane_id: str,
    cfg: dict[str, Any] | None = None,
    *,
    final_title: str | None = None,
    step_ms: int = 40,
    sleep_fn: Callable[[float], None] = time.sleep,
    rename_fn: Callable[[str | None, str, str], Any] = rename_pane,
    width: int = 20,
) -> bool:
    """Animate the 4-frame CRT collapse on ``pane_id``'s Zellij header and settle on ``final_title``."""
    if not is_fx_enabled(cfg, "crt_clear"):
        return False
    if pane_id is None or not str(pane_id).strip():
        return False

    term_id = format_terminal_pane_id(pane_id)
    if not term_id:
        return False

    effective_cfg = cfg if isinstance(cfg, dict) else {}
    if final_title is None:
        st = _load_any_pane_state(session, pane_id)
        agent_name = str(st.get("agent") or "agy")
        status_cfg = effective_cfg.get("status")
        fresh_raw = (
            status_cfg.get("fresh_title") if isinstance(status_cfg, dict) else None
        )
        fresh_title = str(fresh_raw or "").strip() or "new session"
        resolved_final = format_pane_title(
            effective_cfg, agent_name, "fresh", fresh_title
        )
    else:
        resolved_final = str(final_title)

    frames = crt_clear_frames(resolved_final, width=width)
    return _run_frame_sequence(
        session,
        term_id,
        frames[:-1],
        frames[-1],
        step_ms=step_ms,
        sleep_fn=sleep_fn,
        rename_fn=rename_fn,
    )


def glitch_title_frames(
    target_title: str, *, steps: int = 5, seed: int = 0
) -> list[str]:
    """Generate a deterministic left-to-right retro glyph scramble-decode sequence."""
    target = str(target_title)
    total_steps = max(1, int(steps))
    if not target or total_steps == 1:
        return [target]

    rng = random.Random(seed)
    n = len(target)
    frames: list[str] = []

    for step in range(total_steps - 1):
        locked = (step * n) // (total_steps - 1)
        chars: list[str] = [target[:locked]]
        for ch in target[locked:]:
            chars.append(ch if ch.isspace() else rng.choice(GLITCH_GLYPHS))
        frames.append("".join(chars))

    frames.append(target)
    return frames


def animate_glitch_title(
    session: str,
    pane_id: str,
    cfg: dict[str, Any] | None = None,
    *,
    agent_name: str,
    status: str,
    task_title: str,
    stalled: bool = False,
    cwd: str = "",
    step_ms: int = 45,
    sleep_fn: Callable[[float], None] = time.sleep,
    rename_fn: Callable[[str | None, str, str], Any] = rename_pane,
    steps: int = 5,
    seed: int = 0,
) -> bool:
    """Animate left-to-right glitch decode in ``pane_id``'s Zellij header without clobbering flashers."""
    if not is_fx_enabled(cfg, "glitch_titles"):
        return False
    if pane_id is None or not str(pane_id).strip():
        return False

    term_id = format_terminal_pane_id(pane_id)
    if not term_id:
        return False

    clean_task = str(task_title or "")
    if not clean_task.strip():
        return False

    effective_cfg = cfg if isinstance(cfg, dict) else {}
    redacted = _is_session_redacted(session)
    if redacted:
        decode_target = _redact_task_title(
            clean_task, pane_id=pane_id, agent_name=agent_name
        )
        final_task = decode_target
    else:
        decode_target = clean_task
        final_task = (
            pane_title_with_git(effective_cfg, clean_task, cwd) if cwd else clean_task
        )

    raw_frames = glitch_title_frames(decode_target, steps=steps, seed=seed)
    intermediate = [
        format_pane_title(
            effective_cfg, agent_name, status, frame, stalled=stalled
        )
        for frame in raw_frames[:-1]
    ]
    final_formatted = format_pane_title(
        effective_cfg, agent_name, status, final_task, stalled=stalled
    )

    return _run_frame_sequence(
        session,
        term_id,
        intermediate,
        final_formatted,
        step_ms=step_ms,
        sleep_fn=sleep_fn,
        rename_fn=rename_fn,
        abort_check_fn=lambda: _has_flash_token(session, pane_id),
    )


def streak_state_path(session: str) -> Path:
    """Return the per-session streak counter JSON file path under ``state_dir()``."""
    return state_dir() / f"streak-{_safe_segment(session)}.json"


def toast_path(session: str) -> Path:
    """Return the per-session active toast JSON file path under ``state_dir()``."""
    return state_dir() / f"toast-{_safe_segment(session)}.json"


def _atomic_write_json(path: Path, data: dict[str, Any], *, prefix: str = ".tmp-fx-") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=prefix)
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


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


@contextmanager
def _streak_lock(session: str) -> Iterator[None]:
    root = state_dir()
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / f".streak-{_safe_segment(session)}.lock"
    if fcntl is None:
        yield
        return
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def resolve_streak_tier(count: int) -> tuple[str, str, str | None]:
    """Map a consecutive ack count to ``(banner_text, tier_name, cue_name)``."""
    n = max(1, int(count))
    if n == 1:
        return "", "none", None
    if n == 2:
        return "2x SYNC LOCK", "sync_lock", "ack_combo"
    if n == 3:
        return "3x HYPER STREAK", "hyper_streak", "ack_combo"
    if n == 4:
        return "4x NEON OVERDRIVE", "neon_overdrive", "ack_combo"
    return f"{n}x SYNTHWAVE GODLIKE", "synthwave_godlike", "overdrive"


def record_streak_clear(
    session: str,
    cfg: dict[str, Any] | None = None,
    *,
    now: float | None = None,
    window_sec: float = DEFAULT_STREAK_WINDOW_SEC,
    trigger_sfx: bool = True,
    toast_ttl_sec: float = DEFAULT_TOAST_TTL_SEC,
) -> dict[str, Any]:
    """Atomically advance/reset the clear streak for ``session`` and emit toast/SFX at 2x+."""
    sess = (session or "default").strip() or "default"
    cur = time.time() if now is None else float(now)
    if not math.isfinite(cur):
        cur = time.time()

    try:
        window = float(window_sec)
    except (TypeError, ValueError):
        window = DEFAULT_STREAK_WINDOW_SEC
    if not math.isfinite(window) or window < 0.0:
        window = 0.0

    try:
        ttl = float(toast_ttl_sec)
    except (TypeError, ValueError):
        ttl = DEFAULT_TOAST_TTL_SEC
    if not math.isfinite(ttl) or ttl <= 0.0:
        ttl = DEFAULT_TOAST_TTL_SEC

    path = streak_state_path(sess)
    with _streak_lock(sess):
        prev = _load_json_dict(path)
        count = 1
        prev_count = prev.get("count")
        prev_ts = prev.get("timestamp")
        if (
            window > 0.0
            and isinstance(prev_count, int)
            and not isinstance(prev_count, bool)
            and prev_count >= 1
            and isinstance(prev_ts, (int, float))
            and not isinstance(prev_ts, bool)
        ):
            prev_t = float(prev_ts)
            if math.isfinite(prev_t):
                elapsed = cur - prev_t
                if 0.0 <= elapsed < window:
                    count = prev_count + 1

        _atomic_write_json(
            path,
            {
                "session": sess,
                "count": count,
                "timestamp": cur,
                "updated_at": cur,
            },
            prefix=".tmp-streak-",
        )

    banner, tier, cue = resolve_streak_tier(count)
    toast_payload: dict[str, Any] | None = None
    sfx_played = False

    if count >= 2 and _is_retro_cfg_enabled(cfg, "streak_banners"):
        toast_payload = {
            "text": banner,
            "streak": count,
            "tier": tier,
            "created_at": cur,
            "expires_at": cur + ttl,
        }
        _atomic_write_json(toast_path(sess), toast_payload, prefix=".tmp-toast-")

        if trigger_sfx and cue:
            try:
                if cue == "ack_combo":
                    sfx_played = bool(play_cue("ack_combo", cfg, combo=count))
                else:
                    sfx_played = bool(play_cue(cue, cfg))
            except Exception as exc:
                log(f"[{sess}] retro_fx streak sfx error: {exc!r}")
                sfx_played = False

    return {
        "session": sess,
        "streak": count,
        "tier": tier,
        "text": banner,
        "cue": cue,
        "toast": toast_payload,
        "sfx_played": sfx_played,
        "updated_at": cur,
    }


def read_active_toast(session: str, *, now: float | None = None) -> dict[str, Any] | None:
    """Return the active unexpired toast dict for ``session``, or ``None``."""
    sess = (session or "default").strip() or "default"
    data = _load_json_dict(toast_path(sess))
    if not data:
        return None

    text = str(data.get("text") or "").strip()
    if not text:
        return None

    raw_exp = data.get("expires_at")
    if not isinstance(raw_exp, (int, float)) or isinstance(raw_exp, bool):
        return None
    expires_at = float(raw_exp)
    if not math.isfinite(expires_at):
        return None

    cur = time.time() if now is None else float(now)
    if not math.isfinite(cur) or cur >= expires_at:
        return None

    return data


def render_toast_banner(toast: dict[str, Any] | None, width: int = 40) -> str:
    """Format an active streak toast as a centered Synthworld banner line for ``mog top``."""
    if not isinstance(toast, dict):
        return ""
    raw_text = _ANSI_CSI_RE.sub("", str(toast.get("text") or ""))
    clean_text = " ".join("".join(ch for ch in raw_text if ch.isprintable()).split())
    if not clean_text:
        return ""

    w = int(width)
    if w <= 0:
        return ""

    core = f"◈ {clean_text} ◈"
    if len(core) > w:
        if len(clean_text) <= w:
            return clean_text.center(w)
        if w == 1:
            return clean_text[0]
        return clean_text[: w - 1] + "…"

    padded = f" {core} "
    if len(padded) <= w:
        rem = w - len(padded)
        left = rem // 2
        right = rem - left
        return f"{'═' * left}{padded}{'═' * right}"

    return core.center(w)
