"""Arcade High-Score Cabinet (`mog scores`) tracking and retro CRT cabinet display."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import tomllib
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

from panemog.config import config_path, load_config
from panemog.state import state_dir

__all__ = [
    "SCORE_EVENTS",
    "RANK_THRESHOLDS",
    "RANK_TITLES",
    "LEADERBOARD_LIMIT",
    "scores_path",
    "sanitize_initials",
    "resolve_initials",
    "rank_for_points",
    "format_arcade_score",
    "default_arcade_rivals",
    "load_scores",
    "save_scores",
    "record_score_event",
    "scan_local_token_usage",
    "sync_token_scores",
    "token_scan_cache_path",
    "set_initials",
    "reset_scores",
    "render_arcade_cabinet",
    "configure_scores_parser",
    "cmd_scores",
]

SCORE_EVENTS: dict[str, int] = {
    "prompt_sent": 100,
    "turn_done": 250,
    "click_ack": 150,
    "fast_ack": 400,
    "streak_bonus": 150,
    "overdrive_6up": 1500,
    "race_win": 2500,
    "clear_pane": 50,
}

RANK_THRESHOLDS: tuple[tuple[int, str], ...] = (
    (0, "COOKED NORMIE"),
    (1_000_000, "MID OPERATOR"),
    (10_000_000, "REDPILLED CODER"),
    (100_000_000, "PANEMAXXED CHAD"),
    (500_000_000, "SIGMA WARLORD"),
    (1_000_000_000, "GIGACHAD OVERLORD"),
)

RANK_TITLES: tuple[str, ...] = tuple(title for _, title in RANK_THRESHOLDS)

TOKEN_SOURCES: tuple[str, ...] = ("claude", "agy", "codex")

COUNTER_KEYS: tuple[str, ...] = (
    "prompts",
    "done",
    "acks",
    "races_won",
    "overdrives",
    "clears",
)

_EVENT_COUNTER_MAP: dict[str, str] = {
    "prompt_sent": "prompts",
    "turn_done": "done",
    "click_ack": "acks",
    "fast_ack": "acks",
    "overdrive_6up": "overdrives",
    "race_win": "races_won",
    "clear_pane": "clears",
}

LEADERBOARD_LIMIT = 10
_DEFAULT_INITIALS = "MOG"
_RETRO_HEADER_RE = re.compile(r"^\s*\[\s*retro\s*\]\s*(?:#.*)?$")
_TABLE_HEADER_RE = re.compile(r"^\s*\[")
_ARCADE_INITIALS_KEY_RE = re.compile(
    r'^(\s*arcade_initials\s*=\s*)("(?:\\.|[^"\\])*"|\'(?:[^\']*)\'|[^#\n]*?)(\s*(?:#.*)?)\r?\n?$'
)
_NON_ALNUM_ASCII_RE = re.compile(r"[^A-Za-z0-9]+")

# 24-bit CRT neon palette (only used when ANSI color is enabled)
_ANSI_RESET = "\x1b[0m"
_ANSI_BOLD = "\x1b[1m"
_ANSI_DIM = "\x1b[2m"
_ANSI_CYAN = "\x1b[38;2;0;245;255m"
_ANSI_GOLD = "\x1b[38;2;255;214;74m"
_ANSI_MAGENTA = "\x1b[38;2;255;78;214m"
_ANSI_GREEN = "\x1b[38;2;86;255;148m"
_ANSI_SLATE = "\x1b[38;2;130;155;185m"


def scores_path() -> Path:
    """Return the persistent arcade high-score state JSON file path."""
    return state_dir() / "scores.json"


def token_scan_cache_path() -> Path:
    """Return the incremental per-file token scan cache JSON file path."""
    return state_dir() / "token_scan_cache.json"


def _safe_nonneg_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, parsed)


def _clean_alnum_upper(raw: str) -> str:
    return _NON_ALNUM_ASCII_RE.sub("", raw).upper()


def _pad_or_trim_initials(cleaned: str) -> str:
    if len(cleaned) >= 3:
        return cleaned[:3]
    return cleaned.ljust(3, "X")


def sanitize_initials(raw: Any, *, fallback: str = _DEFAULT_INITIALS) -> str:
    """Normalize arbitrary text to 3 uppercase ASCII alphanumeric initials."""
    if raw is not None and not isinstance(raw, bool):
        cleaned = _clean_alnum_upper(str(raw))
        if cleaned:
            return _pad_or_trim_initials(cleaned)
    fb_clean = _clean_alnum_upper(fallback)
    return _pad_or_trim_initials(fb_clean or _DEFAULT_INITIALS)


def _explicit_cfg_initials(cfg: Mapping[str, Any] | None) -> str | None:
    if not isinstance(cfg, Mapping):
        return None
    retro = cfg.get("retro")
    if not isinstance(retro, Mapping):
        return None
    raw = retro.get("arcade_initials")
    if raw is None or isinstance(raw, bool):
        return None
    cleaned = _clean_alnum_upper(str(raw))
    if not cleaned:
        return None
    return _pad_or_trim_initials(cleaned)


def resolve_initials(
    cfg: Mapping[str, Any] | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve 3-character arcade initials from ``[retro].arcade_initials`` or ``$USER``."""
    from_cfg = _explicit_cfg_initials(cfg)
    if from_cfg is not None:
        return from_cfg

    environ = os.environ if env is None else env
    raw_user = environ.get("USER")
    if raw_user:
        cleaned_user = _clean_alnum_upper(str(raw_user))
        if cleaned_user:
            return _pad_or_trim_initials(cleaned_user)

    return _DEFAULT_INITIALS


def rank_for_points(points: int) -> str:
    """Return the arcade rank title corresponding to ``points``."""
    pts = _safe_nonneg_int(points, 0)
    rank = RANK_THRESHOLDS[0][1]
    for threshold, title in RANK_THRESHOLDS:
        if pts >= threshold:
            rank = title
        else:
            break
    return rank


def next_rank_info(points: int) -> tuple[str | None, int, int]:
    """Return ``(next_rank_title, current_floor, next_threshold)`` for ``points``."""
    pts = _safe_nonneg_int(points, 0)
    prev_floor = 0
    for threshold, title in RANK_THRESHOLDS:
        if pts < threshold:
            return title, prev_floor, threshold
        prev_floor = threshold
    return None, RANK_THRESHOLDS[-1][0], RANK_THRESHOLDS[-1][0]


def format_arcade_score(points: int) -> str:
    """Format an integer score in zero-padded comma-grouped arcade style (e.g. ``042,800``)."""
    pts = _safe_nonneg_int(points, 0)
    return f"{pts:07,d}"


def _empty_counters() -> dict[str, int]:
    return {key: 0 for key in COUNTER_KEYS}


def _empty_token_sources() -> dict[str, int]:
    return {key: 0 for key in TOKEN_SOURCES}


def _normalize_token_sources(raw: Any) -> dict[str, int]:
    sources = _empty_token_sources()
    if not isinstance(raw, Mapping):
        return sources
    for key in TOKEN_SOURCES:
        sources[key] = _safe_nonneg_int(raw.get(key), 0)
    return sources


def _normalize_counters(raw: Any) -> dict[str, int]:
    counters = _empty_counters()
    if not isinstance(raw, Mapping):
        return counters
    for key in COUNTER_KEYS:
        counters[key] = _safe_nonneg_int(raw.get(key), 0)
    return counters


def _normalize_daily_entry(raw: Any, *, fallback_initials: str) -> dict[str, Any]:
    mapping = raw if isinstance(raw, Mapping) else {}
    entry: dict[str, Any] = {
        "points": _safe_nonneg_int(mapping.get("points"), 0),
        "tokens": _safe_nonneg_int(mapping.get("tokens"), 0),
        "token_sources": _normalize_token_sources(mapping.get("token_sources")),
        "initials": sanitize_initials(mapping.get("initials"), fallback=fallback_initials),
        "best_streak": _safe_nonneg_int(mapping.get("best_streak"), 0),
    }
    for key in COUNTER_KEYS:
        entry[key] = _safe_nonneg_int(mapping.get(key), 0)
    return entry


def _normalize_leaderboard_entry(
    raw: Any, *, fallback_initials: str
) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    pts = _safe_nonneg_int(raw.get("points"), 0)
    date_str = str(raw.get("date") or "").strip() or "1970-01-01"
    initials = sanitize_initials(raw.get("initials"), fallback=fallback_initials)
    entry: dict[str, Any] = {
        "initials": initials,
        "points": pts,
        "date": date_str,
        "rank": rank_for_points(pts),
        "best_streak": _safe_nonneg_int(raw.get("best_streak"), 0),
    }
    for key in COUNTER_KEYS:
        entry[key] = _safe_nonneg_int(raw.get(key), 0)
    if raw.get("cpu"):
        entry["cpu"] = True
    return entry


def _sort_and_cap_leaderboard(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(
        entries,
        key=lambda item: (
            _safe_nonneg_int(item.get("points"), 0),
            str(item.get("date") or ""),
        ),
        reverse=True,
    )
    return ordered[:LEADERBOARD_LIMIT]


def _normalize_scores_data(
    raw: Any,
    *,
    cfg: Mapping[str, Any] | None = None,
    prefer_resolved_initials: bool = False,
) -> dict[str, Any]:
    mapping = raw if isinstance(raw, Mapping) else {}
    raw_profile = mapping.get("profile")
    profile_map = raw_profile if isinstance(raw_profile, Mapping) else {}

    cfg_initials = _explicit_cfg_initials(cfg)
    if cfg_initials is not None:
        initials = cfg_initials
    elif prefer_resolved_initials:
        initials = resolve_initials(cfg)
    else:
        stored_raw = profile_map.get("initials")
        if stored_raw and _clean_alnum_upper(str(stored_raw)):
            initials = sanitize_initials(stored_raw)
        else:
            initials = resolve_initials(cfg)

    counters = _normalize_counters(profile_map.get("counters"))
    total_points = _safe_nonneg_int(profile_map.get("total_points"), 0)
    total_tokens = _safe_nonneg_int(profile_map.get("total_tokens"), 0)
    best_daily = _safe_nonneg_int(profile_map.get("best_daily"), 0)
    best_streak = _safe_nonneg_int(profile_map.get("best_streak"), 0)
    raw_mode = str(profile_map.get("score_mode") or "tokens").strip().lower()
    score_mode = raw_mode if raw_mode in ("tokens", "events") else "tokens"
    token_synced_at = _safe_nonneg_int(profile_map.get("token_synced_at"), 0)
    token_sources = _normalize_token_sources(profile_map.get("token_sources"))

    daily: dict[str, dict[str, Any]] = {}
    raw_daily = mapping.get("daily")
    if isinstance(raw_daily, Mapping):
        for day_key, day_val in raw_daily.items():
            day_str = str(day_key or "").strip()
            if not day_str:
                continue
            norm_day = _normalize_daily_entry(day_val, fallback_initials=initials)
            daily[day_str] = norm_day
            best_daily = max(best_daily, norm_day["points"])
            best_streak = max(best_streak, norm_day["best_streak"])

    lb_entries: list[dict[str, Any]] = []
    raw_lb = mapping.get("leaderboard")
    if isinstance(raw_lb, list):
        for item in raw_lb:
            norm_item = _normalize_leaderboard_entry(item, fallback_initials=initials)
            if norm_item is not None:
                lb_entries.append(norm_item)
                best_streak = max(best_streak, norm_item["best_streak"])

    return {
        "version": 1,
        "profile": {
            "initials": initials,
            "total_points": total_points,
            "total_tokens": total_tokens,
            "score_mode": score_mode,
            "token_synced_at": token_synced_at,
            "token_sources": token_sources,
            "best_daily": best_daily,
            "best_streak": best_streak,
            "counters": counters,
        },
        "daily": daily,
        "leaderboard": _sort_and_cap_leaderboard(lb_entries),
    }


def default_arcade_rivals() -> list[dict[str, Any]]:
    """Return classic 1983 Atari CPU rival high-score entries for display only."""
    rivals = [
        ("ATR", 50_000_000, 6, 42, 28, 16, 2, 1, 5),
        ("SID", 10_000_000, 4, 24, 14, 8, 1, 0, 3),
        ("MOG", 1_000_000, 2, 12, 6, 4, 0, 0, 2),
    ]
    return [
        {
            "initials": initials,
            "points": points,
            "date": "1983-01-01",
            "rank": rank_for_points(points),
            "best_streak": best_streak,
            "prompts": prompts,
            "done": done,
            "acks": acks,
            "races_won": races_won,
            "overdrives": overdrives,
            "clears": clears,
            "cpu": True,
        }
        for (
            initials,
            points,
            best_streak,
            prompts,
            done,
            acks,
            races_won,
            overdrives,
            clears,
        ) in rivals
    ]


@contextmanager
def _scores_lock() -> Iterator[None]:
    root = state_dir()
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".scores.lock"
    if fcntl is None:
        yield
        return
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _atomic_write_text(
    path: Path,
    text: str,
    *,
    prefix: str = ".tmp-scores-",
    mode: int | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _load_scores_unlocked(*, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    path = scores_path()
    if not path.is_file():
        return _normalize_scores_data({}, cfg=cfg, prefer_resolved_initials=True)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _normalize_scores_data({}, cfg=cfg, prefer_resolved_initials=True)
        return _normalize_scores_data(raw, cfg=cfg, prefer_resolved_initials=False)
    except (OSError, ValueError):
        return _normalize_scores_data({}, cfg=cfg, prefer_resolved_initials=True)


def _save_scores_unlocked(data: dict[str, Any]) -> None:
    normalized = _normalize_scores_data(data, prefer_resolved_initials=False)
    payload = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(scores_path(), payload, prefix=".tmp-scores-")


def load_scores(*, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Load arcade high-score state from ``scores_path()`` (safe on missing/corrupt files)."""
    with _scores_lock():
        return _load_scores_unlocked(cfg=cfg)


def save_scores(data: dict[str, Any]) -> None:
    """Atomically normalize and persist arcade high-score state to ``scores_path()``."""
    with _scores_lock():
        _save_scores_unlocked(data)


def _compute_event_delta(
    event_name: str,
    *,
    points: int | None,
    streak: int,
) -> int:
    if points is not None:
        if isinstance(points, bool):
            raise ValueError("points must be an integer")
        delta = int(points)
        if delta < 0:
            raise ValueError("points must be >= 0")
        return delta
    if event_name == "streak_bonus":
        return SCORE_EVENTS["streak_bonus"] * max(0, streak)
    return SCORE_EVENTS[event_name]


def _local_day_key(now: float | None = None) -> str:
    if now is None:
        cur_ts = time.time()
    else:
        if isinstance(now, bool):
            raise ValueError("now must be a finite timestamp")
        cur_ts = float(now)
        if not math.isfinite(cur_ts):
            raise ValueError("now must be a finite timestamp")
    return datetime.fromtimestamp(cur_ts).strftime("%Y-%m-%d")


def record_score_event(
    event: str,
    *,
    cfg: Mapping[str, Any] | None = None,
    session: str = "",
    pane_id: str = "",
    points: int | None = None,
    streak: int = 0,
    now: float | None = None,
) -> dict[str, Any]:
    """Atomically award points and update daily/lifetime counters and leaderboard."""
    ev_name = str(event or "").strip().lower()
    if ev_name not in SCORE_EVENTS:
        raise ValueError(f"Unknown score event: {event!r}")

    streak_val = 0 if isinstance(streak, bool) else max(0, int(streak))
    delta = _compute_event_delta(ev_name, points=points, streak=streak_val)
    day_key = _local_day_key(now)

    with _scores_lock():
        data = _load_scores_unlocked(cfg=cfg)
        profile = data["profile"]
        initials = _explicit_cfg_initials(cfg)
        if initials is None:
            if scores_path().is_file() and _clean_alnum_upper(str(profile.get("initials") or "")):
                initials = sanitize_initials(profile["initials"])
            else:
                initials = resolve_initials(cfg)

        profile["initials"] = initials
        profile["total_points"] += delta
        if streak_val > 0:
            profile["best_streak"] = max(profile["best_streak"], streak_val)

        daily = data["daily"]
        day_entry = daily.get(day_key)
        if not isinstance(day_entry, dict):
            day_entry = _normalize_daily_entry({}, fallback_initials=initials)
            daily[day_key] = day_entry

        day_entry["initials"] = initials
        day_entry["points"] += delta
        if streak_val > 0:
            day_entry["best_streak"] = max(day_entry["best_streak"], streak_val)

        counter_key = _EVENT_COUNTER_MAP.get(ev_name)
        if counter_key is not None:
            profile["counters"][counter_key] += 1
            day_entry[counter_key] += 1

        profile["best_daily"] = max(profile["best_daily"], day_entry["points"])

        # Keep one live leaderboard row per day (upserted & sorted descending by score).
        if day_entry["points"] > 0:
            lb = [item for item in data["leaderboard"] if item.get("date") != day_key]
            lb_entry: dict[str, Any] = {
                "initials": initials,
                "points": day_entry["points"],
                "date": day_key,
                "rank": rank_for_points(day_entry["points"]),
                "best_streak": day_entry["best_streak"],
            }
            for key in COUNTER_KEYS:
                lb_entry[key] = day_entry[key]
            lb.append(lb_entry)
            data["leaderboard"] = _sort_and_cap_leaderboard(lb)

        _save_scores_unlocked(data)

    total_pts = profile["total_points"]
    daily_pts = day_entry["points"]
    result: dict[str, Any] = {
        "event": ev_name,
        "delta": delta,
        "total_points": total_pts,
        "daily_points": daily_pts,
        "rank": rank_for_points(total_pts),
        "daily_rank": rank_for_points(daily_pts),
        "initials": initials,
        "date": day_key,
        "best_streak": profile["best_streak"],
    }
    if session:
        result["session"] = str(session)
    if pane_id:
        result["pane_id"] = str(pane_id)
    return result


def _iso_to_local_day(ts_raw: Any) -> str | None:
    if not ts_raw or not isinstance(ts_raw, str):
        return None
    ts_str = ts_raw.strip()
    if not ts_str:
        return None
    try:
        if ts_str.endswith("Z"):
            ts_str = ts_str[:-1] + "+00:00"
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        return None


def _iter_recent_files_with_stat(
    root: Path, *, cutoff_ts: float, filename_pred: Any
) -> Iterator[tuple[str, int, int, float]]:
    if not root.exists():
        return
    stack: list[str] = [str(root)]
    while stack:
        cur_dir = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False) and filename_pred(entry.name):
                            st = entry.stat(follow_symlinks=False)
                            if st.st_mtime >= cutoff_ts:
                                yield entry.path, int(st.st_mtime_ns), int(st.st_size), float(st.st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue


def _iter_agy_transcripts_with_stat(
    root: Path, *, cutoff_ts: float
) -> Iterator[tuple[str, int, int, float]]:
    if not root.exists():
        return
    root_str = str(root)
    direct = os.path.join(root_str, "transcript.jsonl")
    try:
        st = os.stat(direct)
        if st.st_mtime >= cutoff_ts:
            yield direct, int(st.st_mtime_ns), int(st.st_size), float(st.st_mtime)
    except OSError:
        pass
    try:
        with os.scandir(root_str) as it:
            for entry in it:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                for rel in ("transcript.jsonl", os.path.join(".system_generated", "logs", "transcript.jsonl")):
                    cand = os.path.join(entry.path, rel)
                    try:
                        st = os.stat(cand)
                        if st.st_mtime >= cutoff_ts:
                            yield cand, int(st.st_mtime_ns), int(st.st_size), float(st.st_mtime)
                    except OSError:
                        continue
    except OSError:
        return


def _parse_claude_file_tokens(path_str: str, fallback_mtime: float) -> dict[str, int]:
    """Parse one Claude JSONL log and return raw tokens per local YYYY-MM-DD."""
    seen: dict[str, tuple[str, int]] = {}
    days: dict[str, int] = {}
    fallback_day = _local_day_key(fallback_mtime)
    try:
        with open(path_str, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if '"usage"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, Mapping):
                    continue
                msg = rec.get("message")
                usage = msg.get("usage") if isinstance(msg, Mapping) else None
                if not isinstance(usage, Mapping):
                    continue
                raw_toks = (
                    _safe_nonneg_int(usage.get("input_tokens"), 0)
                    + _safe_nonneg_int(usage.get("output_tokens"), 0)
                    + _safe_nonneg_int(usage.get("cache_read_input_tokens"), 0)
                    + _safe_nonneg_int(usage.get("cache_creation_input_tokens"), 0)
                )
                if raw_toks <= 0:
                    continue
                day_key = _iso_to_local_day(rec.get("timestamp") or rec.get("created_at")) or fallback_day
                mid_raw = msg.get("id") or rec.get("requestId") or rec.get("uuid")
                if mid_raw:
                    mid = str(mid_raw)
                    prev = seen.get(mid)
                    if prev is None or raw_toks >= prev[1]:
                        seen[mid] = (day_key, raw_toks)
                else:
                    days[day_key] = days.get(day_key, 0) + raw_toks
    except OSError:
        return {}

    for day_key, toks in seen.values():
        days[day_key] = days.get(day_key, 0) + toks
    return days


def _parse_agy_file_tokens(path_str: str) -> dict[str, int]:
    """Parse one AGY transcript.jsonl and return raw tokens per local YYYY-MM-DD."""
    days: dict[str, int] = {}
    try:
        with open(path_str, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if '"input_tokens"' not in line and '"output_tokens"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, Mapping):
                    continue
                day_key = _iso_to_local_day(rec.get("created_at") or rec.get("timestamp"))
                if day_key is None:
                    continue
                raw_toks = (
                    _safe_nonneg_int(rec.get("input_tokens"), 0)
                    + _safe_nonneg_int(rec.get("output_tokens"), 0)
                    + _safe_nonneg_int(rec.get("cache_read_tokens"), 0)
                    + _safe_nonneg_int(rec.get("cache_creation_tokens"), 0)
                )
                if raw_toks > 0:
                    days[day_key] = days.get(day_key, 0) + raw_toks
    except OSError:
        return {}
    return days


def _parse_codex_file_tokens(path_str: str, fallback_mtime: float) -> dict[str, int]:
    """Parse one Codex JSONL log and return cumulative max tokens on its local day."""
    best_tokens = 0
    best_day: str | None = None
    try:
        with open(path_str, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "total_token_usage" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, Mapping):
                    continue
                payload = rec.get("payload")
                info = payload.get("info") if isinstance(payload, Mapping) else None
                tu = info.get("total_token_usage") if isinstance(info, Mapping) else None
                if not isinstance(tu, Mapping):
                    continue
                toks = _safe_nonneg_int(tu.get("total_tokens"), 0)
                if toks == 0:
                    toks = (
                        _safe_nonneg_int(tu.get("input_tokens"), 0)
                        + _safe_nonneg_int(tu.get("cached_input_tokens"), 0)
                        + _safe_nonneg_int(tu.get("output_tokens"), 0)
                        + _safe_nonneg_int(tu.get("reasoning_output_tokens"), 0)
                    )
                if toks >= best_tokens:
                    best_tokens = toks
                    cand_day = _iso_to_local_day(rec.get("timestamp"))
                    if cand_day is not None:
                        best_day = cand_day
    except OSError:
        return {}
    if best_tokens <= 0:
        return {}
    if best_day is None:
        best_day = _local_day_key(fallback_mtime)
    return {best_day: best_tokens}


@contextmanager
def _token_scan_cache_lock() -> Iterator[None]:
    root = state_dir()
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / ".token_scan_cache.lock"
    if fcntl is None:
        yield
        return
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _load_token_scan_cache_unlocked() -> dict[str, dict[str, Any]]:
    path = token_scan_cache_path()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        files = raw.get("files")
        if not isinstance(files, dict):
            return {}
        return {
            str(k): v
            for k, v in files.items()
            if isinstance(v, dict) and isinstance(v.get("days"), dict)
        }
    except (OSError, ValueError):
        return {}


def scan_local_token_usage(
    *,
    since_days: int = 30,
    claude_dir: Path | None = None,
    agy_dir: Path | None = None,
    codex_dir: Path | None = None,
    now: float | None = None,
    use_cache: bool = True,
) -> dict[str, dict[str, int]]:
    """Scan local Claude, AGY, and Codex logs for raw token totals grouped by local day."""
    now_ts = time.time() if now is None else float(now)
    days = max(1, int(since_days))
    start_dt = datetime.fromtimestamp(now_ts).replace(
        hour=0, minute=0, second=0, microsecond=0
    ) - timedelta(days=days - 1)
    cutoff_ts = start_dt.timestamp()
    cutoff_day = start_dt.strftime("%Y-%m-%d")

    claude_root = (
        Path(claude_dir).expanduser()
        if claude_dir is not None
        else Path("~/.claude/projects").expanduser()
    )
    agy_root = (
        Path(agy_dir).expanduser()
        if agy_dir is not None
        else Path("~/.gemini/antigravity-cli/brain").expanduser()
    )
    codex_root = (
        Path(codex_dir).expanduser()
        if codex_dir is not None
        else Path("~/.codex/sessions").expanduser()
    )

    per_day: dict[str, dict[str, int]] = {}

    def _add_file_days(file_days: Mapping[str, Any], source: str) -> None:
        for day_key, raw_val in file_days.items():
            toks = _safe_nonneg_int(raw_val, 0)
            if not day_key or day_key < cutoff_day or toks <= 0:
                continue
            bucket = per_day.get(day_key)
            if bucket is None:
                bucket = {"total": 0, "claude": 0, "agy": 0, "codex": 0}
                per_day[day_key] = bucket
            bucket[source] += toks
            bucket["total"] += toks

    cached_files: dict[str, dict[str, Any]] = {}
    if use_cache:
        with _token_scan_cache_lock():
            cached_files = _load_token_scan_cache_unlocked()

    updated_files = dict(cached_files)
    dirty = False

    source_specs = (
        ("claude", claude_root, lambda n: n.endswith(".jsonl")),
        ("agy", agy_root, None),
        ("codex", codex_root, lambda n: n.endswith(".jsonl")),
    )
    for source, root, pred in source_specs:
        file_iter = (
            _iter_agy_transcripts_with_stat(root, cutoff_ts=cutoff_ts)
            if source == "agy"
            else _iter_recent_files_with_stat(root, cutoff_ts=cutoff_ts, filename_pred=pred)
        )
        for fpath, mtime_ns, size, mtime in file_iter:
            cached = cached_files.get(fpath) if use_cache else None
            if (
                cached is not None
                and cached.get("source") == source
                and cached.get("mtime_ns") == mtime_ns
                and cached.get("size") == size
                and isinstance(cached.get("days"), dict)
            ):
                _add_file_days(cached["days"], source)
                continue

            if source == "claude":
                file_days = _parse_claude_file_tokens(fpath, mtime)
            elif source == "agy":
                file_days = _parse_agy_file_tokens(fpath)
            else:
                file_days = _parse_codex_file_tokens(fpath, mtime)

            _add_file_days(file_days, source)
            if use_cache:
                updated_files[fpath] = {
                    "source": source,
                    "mtime_ns": mtime_ns,
                    "size": size,
                    "days": file_days,
                }
                dirty = True

    if use_cache and dirty:
        payload = json.dumps(
            {"version": 1, "files": updated_files},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with _token_scan_cache_lock():
            _atomic_write_text(
                token_scan_cache_path(),
                payload,
                prefix=".tmp-tokcache-",
            )

    return per_day


def sync_token_scores(
    *,
    cfg: Mapping[str, Any] | None = None,
    since_days: int = 30,
    claude_dir: Path | None = None,
    agy_dir: Path | None = None,
    codex_dir: Path | None = None,
    now: float | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Scan local agent token usage and sync 1 raw token = 1 arcade point."""
    usage = scan_local_token_usage(
        since_days=since_days,
        claude_dir=claude_dir,
        agy_dir=agy_dir,
        codex_dir=codex_dir,
        now=now,
        use_cache=use_cache,
    )
    sync_ts = int(time.time() if now is None else float(now))

    with _scores_lock():
        data = _load_scores_unlocked(cfg=cfg)
        profile = data["profile"]
        initials = _explicit_cfg_initials(cfg)
        if initials is None:
            if scores_path().is_file() and _clean_alnum_upper(str(profile.get("initials") or "")):
                initials = sanitize_initials(profile["initials"])
            else:
                initials = resolve_initials(cfg)
        profile["initials"] = initials

        daily = data["daily"]
        for day_key, breakdown in usage.items():
            day_entry = daily.get(day_key)
            if not isinstance(day_entry, dict):
                day_entry = _normalize_daily_entry({}, fallback_initials=initials)
                daily[day_key] = day_entry
            day_entry["initials"] = initials
            day_entry["tokens"] = breakdown["total"]
            day_entry["token_sources"] = {
                "claude": breakdown["claude"],
                "agy": breakdown["agy"],
                "codex": breakdown["codex"],
            }
            day_entry["points"] = breakdown["total"]

        agg_sources = _empty_token_sources()
        total_pts = 0
        total_toks = 0
        best_daily = 0
        lb: list[dict[str, Any]] = []
        for day_key, day_entry in daily.items():
            pts = _safe_nonneg_int(day_entry.get("points"), 0)
            toks = _safe_nonneg_int(day_entry.get("tokens"), 0)
            src = _normalize_token_sources(day_entry.get("token_sources"))
            for key in TOKEN_SOURCES:
                agg_sources[key] += src[key]
            total_pts += pts
            total_toks += toks
            if pts > best_daily:
                best_daily = pts
            if pts > 0:
                lb_entry: dict[str, Any] = {
                    "initials": sanitize_initials(day_entry.get("initials"), fallback=initials),
                    "points": pts,
                    "date": day_key,
                    "rank": rank_for_points(pts),
                    "best_streak": _safe_nonneg_int(day_entry.get("best_streak"), 0),
                }
                for key in COUNTER_KEYS:
                    lb_entry[key] = _safe_nonneg_int(day_entry.get(key), 0)
                lb.append(lb_entry)

        profile["total_points"] = total_pts
        profile["total_tokens"] = total_toks
        profile["best_daily"] = best_daily
        profile["score_mode"] = "tokens"
        profile["token_synced_at"] = sync_ts
        profile["token_sources"] = agg_sources
        data["leaderboard"] = _sort_and_cap_leaderboard(lb)
        _save_scores_unlocked(data)
        return _normalize_scores_data(data, cfg=cfg, prefer_resolved_initials=False)


def _scan_toml_line_state(
    line: str, in_multiline: str | None, bracket_depth: int
) -> tuple[str | None, int]:
    """Track TOML multiline strings and bracket depth across lines."""
    i = 0
    n = len(line)
    in_single_quote: str | None = None
    while i < n:
        ch = line[i]
        if in_multiline is not None:
            if line.startswith(in_multiline, i):
                i += 3
                in_multiline = None
                continue
            if in_multiline == '"""' and ch == "\\":
                i += 2
                continue
            i += 1
            continue

        if in_single_quote is not None:
            if in_single_quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == in_single_quote:
                in_single_quote = None
            i += 1
            continue

        if ch == "#":
            break
        if line.startswith('"""', i):
            in_multiline = '"""'
            i += 3
            continue
        if line.startswith("'''", i):
            in_multiline = "'''"
            i += 3
            continue
        if ch in ('"', "'"):
            in_single_quote = ch
            i += 1
            continue
        if ch == "[":
            bracket_depth += 1
        elif ch == "]" and bracket_depth > 0:
            bracket_depth -= 1
        i += 1

    return in_multiline, bracket_depth


def _find_retro_section_bounds(lines: list[str]) -> tuple[int, int] | None:
    in_multiline: str | None = None
    bracket_depth = 0
    retro_start: int | None = None

    for idx, line in enumerate(lines):
        if in_multiline is None and bracket_depth == 0:
            if retro_start is None:
                if _RETRO_HEADER_RE.match(line):
                    retro_start = idx
                    continue
            else:
                if _TABLE_HEADER_RE.match(line):
                    return retro_start, idx
        in_multiline, bracket_depth = _scan_toml_line_state(
            line, in_multiline, bracket_depth
        )

    if retro_start is not None:
        return retro_start, len(lines)
    return None


def set_initials(initials: str, cfg_path: str | Path | None = None) -> str:
    """Sanitize and persist ``[retro].arcade_initials`` atomically in config.toml."""
    if not isinstance(initials, str) or isinstance(initials, bool):
        raise ValueError("Initials must be a string with at least one alphanumeric character.")
    cleaned = _clean_alnum_upper(initials)
    if not cleaned:
        raise ValueError("Initials must contain at least one alphanumeric character.")
    normalized = _pad_or_trim_initials(cleaned)

    target = config_path(cfg_path)
    existed = target.is_file()
    existing_mode = stat.S_IMODE(target.stat().st_mode) if existed else None

    if not existed:
        new_text = f'[retro]\narcade_initials = "{normalized}"\n'
        tomllib.loads(new_text)
        _atomic_write_text(target, new_text, prefix=".tmp-config-", mode=0o644)
    else:
        raw = target.read_text(encoding="utf-8")
        tomllib.loads(raw)
        unix_text = raw.replace("\r\n", "\n")
        lines = unix_text.splitlines(keepends=True)
        bounds = _find_retro_section_bounds(lines)

        if bounds is None:
            prefix = unix_text.rstrip("\n")
            block = f'[retro]\narcade_initials = "{normalized}"\n'
            new_text = f"{prefix}\n\n{block}" if prefix else block
        else:
            start, end = bounds
            in_multiline: str | None = None
            bracket_depth = 0
            replaced = False
            for idx in range(start + 1, end):
                line = lines[idx]
                if in_multiline is None and bracket_depth == 0:
                    match = _ARCADE_INITIALS_KEY_RE.match(line)
                    if match:
                        suffix = match.group(3)
                        lines[idx] = f'{match.group(1)}"{normalized}"{suffix}\n'
                        replaced = True
                        break
                in_multiline, bracket_depth = _scan_toml_line_state(
                    line, in_multiline, bracket_depth
                )

            if not replaced:
                insert_at = end
                while insert_at > start + 1 and not lines[insert_at - 1].strip():
                    insert_at -= 1
                if insert_at > start + 1 and not lines[insert_at - 1].endswith("\n"):
                    lines[insert_at - 1] += "\n"
                lines.insert(insert_at, f'arcade_initials = "{normalized}"\n')

            new_text = "".join(lines)

        if not new_text.endswith("\n"):
            new_text += "\n"
        tomllib.loads(new_text)
        _atomic_write_text(
            target,
            new_text,
            prefix=".tmp-config-",
            mode=existing_mode if existing_mode is not None else 0o644,
        )

    # Keep existing scores.json profile initials synchronized if already created.
    with _scores_lock():
        if scores_path().is_file():
            data = _load_scores_unlocked()
            data["profile"]["initials"] = normalized
            _save_scores_unlocked(data)

    return normalized


def reset_scores() -> None:
    """Atomically wipe saved arcade high-score state."""
    with _scores_lock():
        try:
            scores_path().unlink()
        except FileNotFoundError:
            pass


def _style(text: str, ansi: str, *, use_color: bool) -> str:
    if not use_color:
        return text
    return f"{ansi}{text}{_ANSI_RESET}"


def _pad_box_line(inner: str, width: int) -> str:
    if len(inner) >= width:
        return inner
    return inner + (" " * (width - len(inner)))


def _format_compact_tokens(n: int) -> str:
    val = _safe_nonneg_int(n, 0)
    if val >= 1_000_000_000:
        return f"{val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.1f}M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}K"
    return str(val)


def _format_counters_row(label: str, counters: Mapping[str, Any]) -> str:
    return (
        f"  {label:<11} "
        f"PRM:{_safe_nonneg_int(counters.get('prompts'), 0):<3} "
        f"DON:{_safe_nonneg_int(counters.get('done'), 0):<3} "
        f"ACK:{_safe_nonneg_int(counters.get('acks'), 0):<3} "
        f"WIN:{_safe_nonneg_int(counters.get('races_won'), 0):<2} "
        f"OVR:{_safe_nonneg_int(counters.get('overdrives'), 0):<2} "
        f"CLR:{_safe_nonneg_int(counters.get('clears'), 0)}"
    )


def _format_progress_bar(points: int) -> str:
    nxt, floor, target = next_rank_info(points)
    if nxt is None:
        return "  MAX RANK ACHIEVED: [██████████] 100%  OVERDRIVE"
    span = max(1, target - floor)
    filled = max(0, min(10, int(((points - floor) / span) * 10)))
    pct = max(0, min(99, int(((points - floor) / span) * 100)))
    bar = ("█" * filled) + ("░" * (10 - filled))
    return (
        f"  NEXT: {nxt} ({_format_compact_tokens(points)}/{_format_compact_tokens(target)}) "
        f"[{bar}] {pct:>2}%"
    )


def _build_cabinet_frame(
    rows: list[tuple[str, str]],
    *,
    use_color: bool,
    min_width: int = 64,
) -> str:
    content_width = max(min_width, *(len(text) for kind, text in rows if kind != "sep"))
    border_top = f"╔{'═' * content_width}╗"
    border_sep = f"╠{'═' * content_width}╣"
    border_bot = f"╚{'═' * content_width}╝"
    left_edge = _style("║", _ANSI_CYAN + _ANSI_BOLD, use_color=use_color)
    right_edge = left_edge

    out: list[str] = [_style(border_top, _ANSI_CYAN + _ANSI_BOLD, use_color=use_color)]
    for kind, text in rows:
        if kind == "sep":
            out.append(_style(border_sep, _ANSI_CYAN + _ANSI_BOLD, use_color=use_color))
            continue
        padded = _pad_box_line(text, content_width)
        if kind == "title":
            styled = _style(padded, _ANSI_GOLD + _ANSI_BOLD, use_color=use_color)
        elif kind == "player":
            styled = _style(padded, _ANSI_GREEN + _ANSI_BOLD, use_color=use_color)
        elif kind == "meta":
            styled = _style(padded, _ANSI_CYAN, use_color=use_color)
        elif kind == "progress":
            styled = _style(padded, _ANSI_MAGENTA, use_color=use_color)
        elif kind == "colhdr":
            styled = _style(padded, _ANSI_GOLD, use_color=use_color)
        elif kind == "top1":
            styled = _style(padded, _ANSI_GOLD + _ANSI_BOLD, use_color=use_color)
        elif kind == "cpu":
            styled = _style(padded, _ANSI_SLATE + _ANSI_DIM, use_color=use_color)
        elif kind == "run":
            styled = _style(padded, _ANSI_GREEN, use_color=use_color)
        elif kind == "stats":
            styled = _style(padded, _ANSI_CYAN, use_color=use_color)
        else:
            styled = padded
        out.append(f"{left_edge}{styled}{right_edge}")
    out.append(_style(border_bot, _ANSI_CYAN + _ANSI_BOLD, use_color=use_color))
    return "\n".join(out)


def _format_token_sources_line(sources: Mapping[str, Any]) -> str | None:
    norm = _normalize_token_sources(sources)
    if sum(norm.values()) <= 0:
        return None
    return (
        f"  TOKENS: AGY {_format_compact_tokens(norm['agy'])}  "
        f"CLAUDE {_format_compact_tokens(norm['claude'])}  "
        f"CODEX {_format_compact_tokens(norm['codex'])}"
    )


def render_arcade_cabinet(
    data: dict[str, Any],
    *,
    today: str | None = None,
    include_cpu_rivals: bool = False,
    use_color: bool = False,
) -> str:
    """Render a glowing retro CRT Arcade High-Score Cabinet ASCII box."""
    normalized = _normalize_scores_data(data, prefer_resolved_initials=False)
    profile = normalized["profile"]
    initials = profile["initials"]
    total_points = profile["total_points"]
    best_daily = profile["best_daily"]
    best_streak = profile["best_streak"]
    overall_rank = rank_for_points(total_points)

    today_key = today.strip() if isinstance(today, str) and today.strip() else _local_day_key()
    today_entry = normalized["daily"].get(
        today_key, _normalize_daily_entry({}, fallback_initials=initials)
    )
    today_points = today_entry["points"]

    real_entries = [dict(item) for item in normalized["leaderboard"]]
    display_entries = list(real_entries)
    if include_cpu_rivals and len(real_entries) < 3:
        display_entries.extend(default_arcade_rivals())
        display_entries = _sort_and_cap_leaderboard(display_entries)

    rows: list[tuple[str, str]] = [
        ("title", "  PANEMOG ARCADE // HIGH SCORES         [1 RAW TOKEN = 1 PT]"),
        ("sep", ""),
        (
            "player",
            f"  PLAYER: {initials}  [{overall_rank}]"
            f"  TOTAL: {format_arcade_score(total_points)}",
        ),
        (
            "meta",
            f"  TODAY: {format_arcade_score(today_points)}"
            f"  BEST: {format_arcade_score(best_daily)}"
            f"  MAX STREAK: {best_streak}x",
        ),
    ]
    tok_line = _format_token_sources_line(profile.get("token_sources") or {})
    if tok_line is not None:
        rows.append(("meta", tok_line))
    rows.extend(
        [
            ("progress", _format_progress_bar(total_points)),
            ("sep", ""),
            ("colhdr", "  POS  PLY  SCORE          DATE        STRK  RANK"),
            ("colhdr", "  ───  ───  ─────────────  ──────────  ────  ─────────────────"),
        ]
    )

    if not display_entries:
        rows.append(
            ("cpu", "       ---  NO RUNS RECORDED YET — RUN AGENTS TO SCORE")
        )
    else:
        for idx, entry in enumerate(display_entries, start=1):
            is_cpu = bool(entry.get("cpu"))
            date_col = "1983-CPU" if is_cpu else str(entry.get("date") or "-")[:10]
            e_init = sanitize_initials(entry.get("initials"), fallback=initials)
            e_score = format_arcade_score(_safe_nonneg_int(entry.get("points"), 0))
            e_streak = f"{_safe_nonneg_int(entry.get('best_streak'), 0)}x"
            e_rank = str(entry.get("rank") or rank_for_points(entry.get("points", 0)))
            line = (
                f"  #{idx:02d}  {e_init}  {e_score:>13}  {date_col:<10}"
                f"  {e_streak:>4}  {e_rank}"
            )
            if idx == 1 and not is_cpu:
                kind = "top1"
            elif is_cpu:
                kind = "cpu"
            else:
                kind = "run"
            rows.append((kind, line))

    rows.extend(
        [
            ("sep", ""),
            ("stats", _format_counters_row("TODAY STATS", today_entry)),
            ("stats", _format_counters_row("ALL-TIME", profile["counters"])),
        ]
    )
    return _build_cabinet_frame(rows, use_color=use_color, min_width=64)


def _render_today_cabinet(
    data: dict[str, Any],
    *,
    today: str,
    use_color: bool = False,
) -> str:
    normalized = _normalize_scores_data(data, prefer_resolved_initials=False)
    profile = normalized["profile"]
    initials = profile["initials"]
    day_entry = normalized["daily"].get(
        today, _normalize_daily_entry({}, fallback_initials=initials)
    )
    day_pts = day_entry["points"]
    day_rank = rank_for_points(day_pts)

    rows: list[tuple[str, str]] = [
        ("title", f"  PANEMOG ARCADE // TODAY ({today})      [1 RAW TOKEN = 1 PT]"),
        ("sep", ""),
        (
            "player",
            f"  {initials}  {format_arcade_score(day_pts)}  DAILY RANK: [{day_rank}]",
        ),
        (
            "meta",
            f"  LIFETIME: {format_arcade_score(profile['total_points'])}"
            f" [{rank_for_points(profile['total_points'])}]"
            f"  STREAK: {day_entry['best_streak']}x",
        ),
    ]
    tok_line = _format_token_sources_line(day_entry.get("token_sources") or {})
    if tok_line is not None:
        rows.append(("meta", tok_line))
    rows.extend(
        [
            ("sep", ""),
            ("stats", _format_counters_row("TODAY STATS", day_entry)),
            ("stats", _format_counters_row("ALL-TIME", profile["counters"])),
        ]
    )
    return _build_cabinet_frame(rows, use_color=use_color, min_width=64)


def _should_use_color(args: argparse.Namespace) -> bool:
    if bool(getattr(args, "no_color", False)):
        return False
    if os.environ.get("NO_COLOR") or os.environ.get("PANEMOG_NO_COLOR"):
        return False
    return bool(sys.stdout.isatty())


def configure_scores_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Register CLI flags for ``mog scores`` on ``parser``."""
    parser.add_argument(
        "scores_action",
        nargs="?",
        choices=["show", "sync", "reset"],
        default="show",
        help="Scores action: show (default), sync (token backfill), or reset",
    )
    parser.add_argument(
        "--initials",
        help="Set 3-character arcade cabinet initials in config.toml",
    )
    parser.add_argument(
        "--today",
        action="store_true",
        help="Show today's score and stats only",
    )
    parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip automatic local agent token log sync",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Token log lookback window in days (default: 30)",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reset saved high-score history (requires --yes in non-interactive shells)",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Confirm --reset non-interactively",
    )
    parser.add_argument(
        "--no-rivals",
        action="store_true",
        help="Hide classic 1983 Atari CPU rival entries on empty/short boards",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI neon CRT color output",
    )
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")
    return parser


def cmd_scores(args: argparse.Namespace) -> int:
    """CLI handler for ``mog scores``."""
    cfg_override = getattr(args, "config", None)
    as_json = bool(getattr(args, "json", False))
    raw_action = getattr(args, "scores_action", None) or getattr(args, "action", None) or "show"
    action = str(raw_action).strip().lower()
    want_reset = bool(getattr(args, "reset", False)) or action == "reset"
    raw_initials = getattr(args, "initials", None)
    only_today = bool(getattr(args, "today", False))
    yes = bool(getattr(args, "yes", False))

    if raw_initials is not None and want_reset:
        msg = "Cannot combine --initials with --reset."
        if as_json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"Error: {msg}", file=sys.stderr)
        return 2

    if raw_initials is not None:
        try:
            updated_initials = set_initials(str(raw_initials), cfg_path=cfg_override)
        except ValueError as exc:
            if as_json:
                print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
            else:
                print(f"Error: {exc}", file=sys.stderr)
            return 2

        cfg = load_config(cfg_override)
        data = load_scores(cfg=cfg)
        resolved_cfg = config_path(cfg_override)
        if as_json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "initials": updated_initials,
                        "config_path": str(resolved_cfg),
                        "profile": data["profile"],
                        "rank": rank_for_points(data["profile"]["total_points"]),
                        "scores_path": str(scores_path()),
                    },
                    indent=2,
                )
            )
        else:
            print(f"Arcade initials set to {updated_initials} ({resolved_cfg})")
        return 0

    if want_reset:
        if not yes:
            if sys.stdin.isatty():
                try:
                    answer = (
                        input("Reset all panemog arcade high scores? [y/N]: ")
                        .strip()
                        .lower()
                    )
                except (EOFError, KeyboardInterrupt):
                    print("\nAborted.")
                    return 130
                if answer not in ("y", "yes"):
                    print("Aborted.")
                    return 0
            else:
                msg = "Pass --yes to reset arcade high scores."
                if as_json:
                    print(json.dumps({"ok": False, "error": msg}, indent=2))
                else:
                    print(f"Error: {msg}", file=sys.stderr)
                return 2

        reset_scores()
        if as_json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "reset": True,
                        "scores_path": str(scores_path()),
                    },
                    indent=2,
                )
            )
        else:
            print("Arcade high scores reset.")
        return 0

    if action not in ("show", "sync", ""):
        msg = f"Unknown scores action: {action!r}"
        if as_json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"Error: {msg}", file=sys.stderr)
        return 2

    cfg = load_config(cfg_override)
    raw_days = getattr(args, "days", 30)
    since_days = max(1, _safe_nonneg_int(raw_days, 30) or 30)
    env_no_sync = os.environ.get("PANEMOG_NO_TOKEN_SYNC", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    no_sync = bool(getattr(args, "no_sync", False)) or env_no_sync

    synced = False
    if action == "sync" or (not no_sync and action in ("show", "")):
        data = sync_token_scores(cfg=cfg, since_days=since_days)
        synced = True
    else:
        data = load_scores(cfg=cfg)

    profile = data["profile"]
    initials = profile["initials"]
    today_key = _local_day_key()
    today_stats = data["daily"].get(
        today_key, _normalize_daily_entry({}, fallback_initials=initials)
    )
    today_points = today_stats["points"]
    total_points = profile["total_points"]
    total_tokens = profile.get("total_tokens", 0)
    today_tokens = today_stats.get("tokens", 0)
    overall_rank = rank_for_points(total_points)
    today_rank = rank_for_points(today_points)

    if as_json:
        if only_today:
            payload: dict[str, Any] = {
                "ok": True,
                "mode": "today",
                "synced": synced,
                "score_mode": profile.get("score_mode", "tokens"),
                "today": today_key,
                "initials": initials,
                "points": today_points,
                "today_points": today_points,
                "today_tokens": today_tokens,
                "total_points": total_points,
                "total_tokens": total_tokens,
                "token_sources": today_stats.get("token_sources", _empty_token_sources()),
                "rank": today_rank,
                "today_rank": today_rank,
                "overall_rank": overall_rank,
                "stats": today_stats,
                "today_stats": today_stats,
                "scores_path": str(scores_path()),
            }
        else:
            payload = {
                "ok": True,
                "synced": synced,
                "score_mode": profile.get("score_mode", "tokens"),
                "initials": initials,
                "rank": overall_rank,
                "total_points": total_points,
                "total_tokens": total_tokens,
                "token_sources": profile.get("token_sources", _empty_token_sources()),
                "best_daily": profile["best_daily"],
                "best_streak": profile["best_streak"],
                "today": today_key,
                "today_points": today_points,
                "today_tokens": today_tokens,
                "today_rank": today_rank,
                "today_stats": today_stats,
                "profile": profile,
                "daily": data["daily"],
                "leaderboard": data["leaderboard"],
                "scores_path": str(scores_path()),
            }
        print(json.dumps(payload, indent=2))
        return 0

    use_color = _should_use_color(args)
    if only_today:
        print(_render_today_cabinet(data, today=today_key, use_color=use_color))
    else:
        include_rivals = not bool(getattr(args, "no_rivals", False))
        print(
            render_arcade_cabinet(
                data,
                today=today_key,
                include_cpu_rivals=include_rivals,
                use_color=use_color,
            )
        )
    return 0
