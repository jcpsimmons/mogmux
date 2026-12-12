"""Multi-timescale behavioral brain & 64-animation registry for CyberPet."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from panemog.pet_quips import (
    ALL_QUIPS,
    PET_QUIPS,
    QUIP_CATEGORIES,
    compose_window_quip,
    total_quip_count,
)
from panemog.state import _safe_segment, normalize_pane_id, state_dir

PET_ANIMATION_GROUPS: dict[str, tuple[str, ...]] = {
    "idle": (
        "nap_curl",
        "groom_paw",
        "big_stretch",
        "yawn_big",
        "tail_swish",
        "ear_twitch_blink",
        "loaf_mode",
        "sip_coffee",
        "ramen_nom",
        "synth_headphones",
        "chase_laser",
        "butterfly_watch",
        "reading_manual",
        "bonsai_trim",
        "campfire_warm",
        "rain_umbrella",
        "stargaze_blanket",
        "firefly_jar",
        "telescope_sky",
        "vinyl_spin",
        "cassette_tape",
        "paper_plane",
        "origami_crane",
        "fishing_bobber",
    ),
    "working": (
        "laptop_hack",
        "keytar_shred",
        "dj_turntable",
        "wizard_cast",
        "skateboard_ollie",
        "jetpack_hover",
        "meditate_levitate",
        "juggle_tokens",
        "solder_pcb",
        "oscilloscope_tune",
        "rubber_duck",
        "synth_patchbay",
        "server_rack_blink",
        "whiteboard_math",
        "espresso_double",
        "floppy_save",
        "radar_sweep",
        "terminal_matrix",
    ),
    "alert": (
        "flag_wave",
        "megaphone_shout",
        "siren_hat",
        "jump_jacks",
        "laser_eyes",
        "drum_roll",
        "knock_glass",
        "hourglass_flip",
        "spotlight_beam",
        "tap_foot",
        "pager_buzz",
    ),
    "celebrate": (
        "nyan_sprint",
        "backflip_spin",
        "moonwalk_glide",
        "ufo_abduct_beam",
        "fireworks_cheer",
        "matrix_shades",
        "aurora_curtain",
        "shooting_star",
        "trophy_lift",
        "confetti_pop",
        "constellation_draw",
    ),
}

PET_ANIMATIONS: tuple[str, ...] = tuple(
    anim
    for group in ("idle", "working", "alert", "celebrate")
    for anim in PET_ANIMATION_GROUPS[group]
)

BEHAVIOR_CHAPTERS: tuple[str, ...] = (
    "observer",
    "tinkerer",
    "explorer",
    "groover",
    "cozy",
)

DAILY_VIBES: tuple[str, ...] = (
    "zen",
    "hacker",
    "vinyl",
    "explorer",
    "cozy",
    "arcade",
)

_IDLE_REST_POOL: tuple[str, ...] = (
    "ear_twitch_blink",
    "tail_swish",
    "groom_paw",
    "sip_coffee",
    "reading_manual",
    "bonsai_trim",
)
_IDLE_HOBBY_POOL: tuple[str, ...] = (
    "vinyl_spin",
    "cassette_tape",
    "origami_crane",
    "paper_plane",
    "fishing_bobber",
    "butterfly_watch",
    "ramen_nom",
    "synth_headphones",
    "chase_laser",
)
_IDLE_WIND_DOWN_POOL: tuple[str, ...] = (
    "big_stretch",
    "yawn_big",
    "campfire_warm",
    "rain_umbrella",
    "stargaze_blanket",
    "firefly_jar",
    "telescope_sky",
    "loaf_mode",
)
_IDLE_DEEP_SLEEP_POOL: tuple[str, ...] = (
    "nap_curl",
    "loaf_mode",
    "stargaze_blanket",
    "campfire_warm",
)

_GRIND_DEEP_POOL: tuple[str, ...] = (
    "espresso_double",
    "rubber_duck",
    "whiteboard_math",
    "server_rack_blink",
    "oscilloscope_tune",
    "terminal_matrix",
    "solder_pcb",
    "synth_patchbay",
    "floppy_save",
    "radar_sweep",
)

_ALERT_POLITE_POOL: tuple[str, ...] = ("flag_wave", "megaphone_shout", "pager_buzz")
_ALERT_INSISTENT_POOL: tuple[str, ...] = (
    "siren_hat",
    "knock_glass",
    "spotlight_beam",
    "drum_roll",
)
_ALERT_DRAMATIC_POOL: tuple[str, ...] = (
    "hourglass_flip",
    "tap_foot",
    "jump_jacks",
    "laser_eyes",
)

_RARE_AMBIENT_POOL: tuple[str, ...] = (
    "aurora_curtain",
    "shooting_star",
    "constellation_draw",
    "firefly_jar",
)

_TIER_THRESHOLDS: tuple[int, ...] = (
    0,
    1_000_000,
    10_000_000,
    100_000_000,
    500_000_000,
    1_000_000_000,
)

_CHAPTER_ANIM_AFFINITY: dict[str, tuple[str, ...]] = {
    "observer": (
        "reading_manual",
        "bonsai_trim",
        "ear_twitch_blink",
        "telescope_sky",
        "rubber_duck",
        "whiteboard_math",
        "radar_sweep",
        "oscilloscope_tune",
    ),
    "tinkerer": (
        "laptop_hack",
        "solder_pcb",
        "oscilloscope_tune",
        "synth_patchbay",
        "server_rack_blink",
        "terminal_matrix",
        "floppy_save",
        "espresso_double",
    ),
    "explorer": (
        "butterfly_watch",
        "paper_plane",
        "telescope_sky",
        "fishing_bobber",
        "rain_umbrella",
        "jetpack_hover",
        "skateboard_ollie",
        "radar_sweep",
        "firefly_jar",
    ),
    "groover": (
        "synth_headphones",
        "vinyl_spin",
        "cassette_tape",
        "keytar_shred",
        "dj_turntable",
        "nyan_sprint",
        "moonwalk_glide",
    ),
    "cozy": (
        "sip_coffee",
        "ramen_nom",
        "campfire_warm",
        "stargaze_blanket",
        "loaf_mode",
        "nap_curl",
        "origami_crane",
        "meditate_levitate",
    ),
}

_VIBE_CHAPTER_BIAS: dict[str, tuple[str, ...]] = {
    "zen": ("observer", "cozy", "cozy", "explorer"),
    "hacker": ("tinkerer", "tinkerer", "observer", "groover"),
    "vinyl": ("groover", "groover", "cozy", "observer"),
    "explorer": ("explorer", "explorer", "tinkerer", "observer"),
    "cozy": ("cozy", "cozy", "observer", "groover"),
    "arcade": ("tinkerer", "groover", "explorer", "observer"),
}

PET_SKINS: tuple[str, ...] = (
    "synth",
    "amber",
    "gameboy",
    "matrix",
    "vapor",
    "frost",
    "solar",
)
PET_SKIN_CHOICES: tuple[str, ...] = (*PET_SKINS, "auto")

PET_SNACKS: tuple[str, ...] = (
    "coffee",
    "ramen",
    "pizza",
    "boba",
    "battery",
    "floppy",
    "sushi",
)
SNACK_REACTIONS: dict[str, tuple[str, float]] = {
    "coffee": ("CAFFEINE+", 0.16),
    "ramen": ("UMAMI ♥", 0.14),
    "pizza": ("CHEESY!", 0.14),
    "boba": ("BOBA POP", 0.12),
    "battery": ("+9000V ⚡", 0.20),
    "floppy": ("SAVED!", 0.10),
    "sushi": ("FRESH ★", 0.14),
}

PET_TOYS: tuple[str, ...] = ("ball", "laser", "yarn", "drone")
PET_TRAVEL_STYLES: tuple[str, ...] = (
    "auto",
    "dash",
    "leap",
    "portal",
    "grapple",
    "jetpack",
)
CHATTER_MODES: dict[str, tuple[float, float] | None] = {
    "off": None,
    "quiet": (420.0, 780.0),
    "normal": (210.0, 420.0),
    "chatty": (75.0, 150.0),
}

PET_COLLECTIBLES: dict[str, str] = {
    "mug": "Espresso Mug (5+ turns or 1+ snack)",
    "lantern": "Night Owl Lantern (late-night session)",
    "coil": "Overdrive Coil (3+ panes working at once)",
    "trophy": "Clean Sweep Trophy (10+ alerts cleared)",
    "bento": "Pixel Bento (3+ snacks fed)",
    "yarn": "Synth Yarn Ball (1+ play or 3+ pets)",
    "breaker": "Breakout Paddle (play Brick Breaker)",
    "commander": "Missile Silo Badge (play Missile Command)",
    "holo": "Overlord Holocrown (Tier 5 / 1B+ tokens)",
}
_FEATURED_COLLECTIBLE_ORDER: tuple[str, ...] = (
    "holo",
    "commander",
    "breaker",
    "coil",
    "lantern",
    "trophy",
    "mug",
    "bento",
    "yarn",
)
_GENERIC_PANE_TITLES: frozenset[str] = frozenset(
    {
        "",
        "new session",
        "panemog",
        "bash",
        "zsh",
        "fish",
        "sh",
        "agent",
        "terminal",
    }
)


def resolve_effective_skin(skin: str | None, period: str) -> str:
    """Resolve explicit skin or ``auto`` circadian skin into a valid skin ID."""
    cleaned = str(skin or "synth").strip().lower()
    if cleaned == "auto":
        return {
            "morning": "solar",
            "day": "synth",
            "evening": "vapor",
            "night": "frost",
        }.get(period, "synth")
    return cleaned if cleaned in PET_SKINS else "synth"


def sanitize_pet_name(raw: str | None) -> str:
    """Normalize a custom CyberPet name to uppercase ASCII ``[A-Z0-9_-]`` (max 12)."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "", str(raw or "").strip()).upper()
    return cleaned[:12] if cleaned else "MOG"


def compute_collectibles(memory: Mapping[str, Any], *, tier: int = 0) -> list[str]:
    """Compute unlocked CyberPet collectible IDs in canonical order."""
    unlocked: set[str] = set()
    raw_existing = memory.get("collectibles")
    if isinstance(raw_existing, list):
        for item in raw_existing:
            s = str(item or "").strip().lower()
            if s in PET_COLLECTIBLES:
                unlocked.add(s)

    turns = int(memory.get("turns_witnessed", 0) or 0)
    alerts = int(memory.get("alerts_resolved", 0) or 0)
    snacks = int(memory.get("snacks_eaten", 0) or 0)
    pets = int(memory.get("pets_given", 0) or 0)
    toys = int(memory.get("toys_played", 0) or 0)
    overdrives = int(memory.get("overdrives_seen", 0) or 0)
    late_nights = memory.get("late_night_dates")
    has_night = isinstance(late_nights, list) and len(late_nights) > 0

    if turns >= 5 or snacks >= 1:
        unlocked.add("mug")
    if has_night:
        unlocked.add("lantern")
    if overdrives >= 1:
        unlocked.add("coil")
    if alerts >= 10:
        unlocked.add("trophy")
    if snacks >= 3:
        unlocked.add("bento")
    if toys >= 1 or pets >= 3:
        unlocked.add("yarn")
    if int(memory.get("breakout_games_played", 0) or 0) >= 1 or int(memory.get("breakout_high_score", 0) or 0) > 0:
        unlocked.add("breaker")
    if int(memory.get("missile_games_played", 0) or 0) >= 1 or int(memory.get("missile_high_score", 0) or 0) > 0:
        unlocked.add("commander")
    if tier >= 5:
        unlocked.add("holo")

    return [key for key in PET_COLLECTIBLES if key in unlocked]


def build_pane_cities(
    panes: Sequence[Mapping[str, Any]],
    states: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None,
    *,
    max_cities: int = 6,
) -> list[dict[str, str]]:
    """Build ordered city descriptors for Missile Command (up to ``max_cities`` panes)."""
    state_map: dict[str, Mapping[str, Any]] = {}
    if isinstance(states, Mapping):
        for k, v in states.items():
            if isinstance(v, Mapping):
                nid = normalize_pane_id(v.get("pane_id") or k)
                if nid:
                    state_map[nid] = v
    elif states:
        for item in states:
            if isinstance(item, Mapping):
                nid = normalize_pane_id(item.get("pane_id"))
                if nid:
                    state_map[nid] = item

    def _sort_key(p: Mapping[str, Any]) -> tuple[int, int, str]:
        try:
            py = int(p.get("pane_y") or 0)
        except (TypeError, ValueError):
            py = 0
        try:
            px = int(p.get("pane_x") or 0)
        except (TypeError, ValueError):
            px = 0
        return (py, px, normalize_pane_id(p.get("id")))

    visible = sorted(
        (
            p
            for p in panes
            if isinstance(p, Mapping) and not p.get("is_plugin") and not p.get("is_suppressed")
        ),
        key=_sort_key,
    )

    cities: list[dict[str, str]] = []
    for idx, pane in enumerate(visible[: max(1, int(max_cities))]):
        pid = normalize_pane_id(pane.get("id"))
        st = state_map.get(pid, {})
        raw_status = str(st.get("status") or "").strip().lower()
        flash_mode = str(st.get("flash_mode") or "").strip().lower()
        if raw_status == "waiting":
            eff_status = "waiting"
        elif flash_mode == "done":
            eff_status = "done"
        elif raw_status == "working":
            eff_status = "working"
        else:
            eff_status = "idle"

        repo = os.path.basename(str(st.get("cwd") or "").rstrip("/\\")).upper()[:12]
        raw_title = " ".join(str(st.get("title") or "").strip().split())
        if raw_title.lower() not in _GENERIC_PANE_TITLES and raw_title:
            label = raw_title.upper()[:12].rstrip()
        elif repo:
            label = repo
        else:
            label = f"PANE {idx + 1}"

        cities.append(
            {
                "id": pid or str(idx),
                "label": label,
                "status": eff_status,
                "repo": repo,
            }
        )
    return cities


def format_pane_alert_label(
    base_label: str,
    pane_state: Mapping[str, Any] | None,
) -> str:
    """Enrich an alert/done badge with a concise pane title when meaningful."""
    if not isinstance(pane_state, Mapping):
        return base_label
    raw_title = str(pane_state.get("title") or "").strip()
    if raw_title.lower() in _GENERIC_PANE_TITLES:
        return base_label
    compact = " ".join(raw_title.upper().split())
    if not compact:
        return base_label
    prefix = "✓ " if base_label == "READY" else "! "
    budget = 48 - len(prefix)
    if len(compact) > budget:
        trimmed = compact[:budget].rstrip()
        if " " in trimmed:
            trimmed = trimmed.rsplit(" ", 1)[0].rstrip()
        compact = trimmed or compact[:budget].rstrip()
    return f"{prefix}{compact}" if compact else base_label


def circadian_period(local_hour: int) -> str:
    """Map local clock hour (0..23) to ``morning``, ``day``, ``evening``, or ``night``."""
    h = int(local_hour) % 24
    if 5 <= h <= 10:
        return "morning"
    if 11 <= h <= 16:
        return "day"
    if 17 <= h <= 21:
        return "evening"
    return "night"


def circadian_accent(period: str) -> str:
    """Map circadian period to overlay theme accent."""
    return {
        "morning": "dawn",
        "day": "day",
        "evening": "dusk",
        "night": "night",
    }.get(period, "day")


def daily_vibe_for_date(day_str: str) -> str:
    """Return deterministic daily personality vibe seeded from ``YYYY-MM-DD``."""
    digest = hashlib.sha256(day_str.encode("utf-8")).digest()
    return DAILY_VIBES[digest[0] % len(DAILY_VIBES)]


def _atomic_write_json(path: Path, data: Mapping[str, Any], prefix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def pet_memory_path() -> Path:
    """Return shared persistent CyberPet companion memory path."""
    return state_dir() / "pet-memory.json"


def pet_brain_state_path(session: str) -> Path:
    """Return live per-session CyberPet brain snapshot path."""
    return state_dir() / f"pet-state-{_safe_segment(session)}.json"


def _normalize_memory(raw: Any, *, now_wall: float | None = None) -> dict[str, Any]:
    now_val = float(time.time() if now_wall is None else now_wall)
    today = datetime.fromtimestamp(now_val).strftime("%Y-%m-%d")
    mapping = raw if isinstance(raw, Mapping) else {}

    raw_born = mapping.get("born_at")
    try:
        born_at = float(raw_born) if raw_born is not None else now_val
        if born_at <= 0:
            born_at = now_val
    except (TypeError, ValueError):
        born_at = now_val

    days_raw = mapping.get("days_seen")
    days: list[str] = []
    if isinstance(days_raw, list):
        seen_set: set[str] = set()
        for item in days_raw:
            s = str(item or "").strip()
            if s and s not in seen_set:
                seen_set.add(s)
                days.append(s)
    if today not in days:
        days.append(today)
    if len(days) > 365:
        days = days[-365:]

    def _int_field(k: str) -> int:
        v = mapping.get(k, 0)
        if isinstance(v, bool):
            return 0
        try:
            return max(0, int(v))
        except (TypeError, ValueError):
            return 0

    try:
        longest_grind = max(0.0, float(mapping.get("longest_grind_sec", 0.0) or 0.0))
    except (TypeError, ValueError):
        longest_grind = 0.0

    vibe_date = str(mapping.get("daily_vibe_date") or "").strip()
    raw_vibe = str(mapping.get("daily_vibe") or "").strip()
    if vibe_date != today or raw_vibe not in DAILY_VIBES:
        vibe_date = today
        raw_vibe = daily_vibe_for_date(today)

    raw_skin = str(mapping.get("skin") or "synth").strip().lower()
    skin = raw_skin if raw_skin in PET_SKIN_CHOICES else "synth"
    raw_chatter = str(mapping.get("chatter") or "normal").strip().lower()
    chatter = raw_chatter if raw_chatter in CHATTER_MODES else "normal"
    name = sanitize_pet_name(mapping.get("name"))

    fav_raw = mapping.get("favorite_snacks")
    fav_snacks: dict[str, int] = {}
    if isinstance(fav_raw, Mapping):
        for k, v in fav_raw.items():
            sk = str(k or "").strip().lower()
            if sk in PET_SNACKS and not isinstance(v, bool):
                try:
                    cnt = max(0, int(v))
                except (TypeError, ValueError):
                    cnt = 0
                if cnt > 0:
                    fav_snacks[sk] = cnt

    nights_raw = mapping.get("late_night_dates")
    late_nights: list[str] = []
    if isinstance(nights_raw, list):
        seen_n: set[str] = set()
        for item in nights_raw:
            s = str(item or "").strip()
            if s and s not in seen_n:
                seen_n.add(s)
                late_nights.append(s)
    if len(late_nights) > 90:
        late_nights = late_nights[-90:]

    base_mem: dict[str, Any] = {
        "version": 2,
        "name": name,
        "skin": skin,
        "chatter": chatter,
        "born_at": born_at,
        "days_seen": days,
        "turns_witnessed": _int_field("turns_witnessed"),
        "alerts_resolved": _int_field("alerts_resolved"),
        "tricks_performed": _int_field("tricks_performed"),
        "pets_given": _int_field("pets_given"),
        "snacks_eaten": _int_field("snacks_eaten"),
        "favorite_snacks": fav_snacks,
        "toys_played": _int_field("toys_played"),
        "overdrives_seen": _int_field("overdrives_seen"),
        "quips_spoken": _int_field("quips_spoken"),
        "breakout_high_score": _int_field("breakout_high_score"),
        "breakout_games_played": _int_field("breakout_games_played"),
        "breakout_best_wave": _int_field("breakout_best_wave"),
        "breakout_bricks_broken": _int_field("breakout_bricks_broken"),
        "missile_high_score": _int_field("missile_high_score"),
        "missile_games_played": _int_field("missile_games_played"),
        "missile_best_wave": _int_field("missile_best_wave"),
        "missile_intercepts": _int_field("missile_intercepts"),
        "late_night_dates": late_nights,
        "longest_grind_sec": round(longest_grind, 1),
        "daily_vibe_date": vibe_date,
        "daily_vibe": raw_vibe,
        "collectibles": mapping.get("collectibles") if isinstance(mapping.get("collectibles"), list) else [],
    }
    base_mem["collectibles"] = compute_collectibles(base_mem, tier=0)
    return base_mem


def load_pet_memory(*, now_wall: float | None = None) -> dict[str, Any]:
    """Load and normalize persistent CyberPet companion memory."""
    path = pet_memory_path()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
    else:
        raw = {}
    return _normalize_memory(raw, now_wall=now_wall)


def save_pet_memory(memory: Mapping[str, Any], *, now_wall: float | None = None) -> dict[str, Any]:
    """Atomically normalize and persist CyberPet companion memory."""
    normalized = _normalize_memory(memory, now_wall=now_wall)
    _atomic_write_json(pet_memory_path(), normalized, ".tmp-pet-mem-")
    return normalized


def load_pet_brain_state(session: str) -> dict[str, Any] | None:
    """Load the live per-session PetBrain snapshot if available."""
    path = pet_brain_state_path(session)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def resolve_companion_tier(memory: Mapping[str, Any] | None = None) -> int:
    """Compute subtle CyberPet evolution tier ``0..5`` from token arcade scores or XP."""
    sc_path = state_dir() / "scores.json"
    if sc_path.is_file():
        try:
            raw = json.loads(sc_path.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                profile = raw.get("profile")
                if isinstance(profile, Mapping):
                    pts = int(profile.get("total_points", 0) or 0)
                    tier = 0
                    for idx, thresh in enumerate(_TIER_THRESHOLDS):
                        if pts >= thresh:
                            tier = idx
                    return max(0, min(5, tier))
        except (OSError, ValueError, TypeError):
            pass

    mem = memory if isinstance(memory, Mapping) else {}
    xp = (
        int(mem.get("turns_witnessed", 0) or 0)
        + int(mem.get("alerts_resolved", 0) or 0) * 2
        + len(mem.get("days_seen", ())) * 10
    )
    for idx, cut in enumerate((0, 15, 50, 150, 400, 1000)):
        if xp >= cut:
            tier = idx
    return max(0, min(5, tier))


def _pane_rect_local(
    pane: Mapping[str, Any],
    win_rect: tuple[float, float, float, float],
    max_col: int,
    max_row: int,
) -> tuple[float, float, float, float]:
    wx, wy, ww, wh = win_rect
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
    return (
        wx + (px / max_col) * ww,
        wy + (py / max_row) * wh,
        wx + ((px + pw) / max_col) * ww,
        wy + ((py + ph) / max_row) * wh,
    )


def _clamp_window_coords(
    x: float, y: float, win_rect: tuple[float, float, float, float]
) -> tuple[float, float]:
    wx, wy, ww, wh = win_rect
    pad_x = min(36.0, max(0.0, ww * 0.25))
    pad_top = min(40.0, max(0.0, wh * 0.25))
    pad_bot = min(28.0, max(0.0, wh * 0.25))
    return (
        round(min(max(x, wx + pad_x), wx + ww - pad_x), 1),
        round(min(max(y, wy + pad_top), wy + wh - pad_bot), 1),
    )


class PetBrain:
    """Multi-timescale behavior controller for CyberPet."""

    def __init__(
        self,
        session: str = "panemog",
        *,
        rng: random.Random | None = None,
        now_mono: float | None = None,
        now_wall: float | None = None,
        persist: bool = True,
    ) -> None:
        self.session = session
        self.rng = rng or random.Random()
        self.persist = persist
        mono = float(time.monotonic() if now_mono is None else now_mono)
        wall = float(time.time() if now_wall is None else now_wall)

        self.memory = load_pet_memory(now_wall=wall)
        if self.persist:
            try:
                save_pet_memory(self.memory, now_wall=wall)
            except OSError:
                pass
        self.tier = resolve_companion_tier(self.memory)

        self.chapter: str = self._pick_initial_chapter(wall)
        self.chapter_until: float = mono + self.rng.uniform(240.0, 600.0)
        self.energy: float = self._initial_energy(wall)

        self.current_anim: str = "sip_coffee"
        self.anim_until: float = -1.0
        self.recent_anims: list[str] = []
        self.bag_by_key: dict[str, list[str]] = {}

        self.idle_since: float = mono
        self.grind_since: float | None = None
        self.alert_since: float | None = None
        self.alert_pane_id: str | None = None
        self.last_mood: str | None = None
        self.next_rare_at: float = mono + self.rng.uniform(720.0, 1440.0)

        self.perch_xy: tuple[float, float] | None = None
        self.perch_pane_id: str | None = None
        self.perch_until: float = -1.0
        self.last_anchor_x: float | None = None

        self._last_mem_flush_ts: float = mono
        self._last_state_flush_ts: float = -999.0
        self._last_energy_ts: float = mono
        self._memory_dirty: bool = False
        self._overdrive_active: bool = False
        self._greeted: bool = False
        self._last_travel_pos: tuple[float, float] | None = None
        self._queued_whisper: tuple[str, float] | None = None
        self._last_auto_quip_at: float = -999.0
        self.recent_quips: list[str] = []
        self.quip_bags: dict[str, list[str]] = {}
        self.next_quip_at: float = self._schedule_next_quip(mono)

    def _schedule_next_quip(self, mono: float) -> float:
        mode = str(self.memory.get("chatter") or "normal")
        window = CHATTER_MODES.get(mode, CHATTER_MODES["normal"])
        if window is None:
            return mono + 86400.0
        lo, hi = window
        return mono + self.rng.uniform(lo, hi)

    @staticmethod
    def quip_ttl_for(text: str) -> float:
        return round(min(13.0, max(4.8, 2.4 + len(text) * 0.13)), 1)

    def next_quip(
        self,
        category: str | None = None,
        *,
        now_wall: float | None = None,
    ) -> str:
        cat = str(category or "").strip().lower()
        if not cat or cat == "any":
            key = "any"
            pool = ALL_QUIPS
        else:
            if cat not in PET_QUIPS:
                raise ValueError(
                    f"Unknown quip category {category!r}. Valid: any, {', '.join(QUIP_CATEGORIES)}"
                )
            key = cat
            pool = PET_QUIPS[cat]

        bag = self.quip_bags.get(key, [])
        pool_set = set(pool)
        bag = [q for q in bag if q in pool_set]
        if not bag:
            bag = list(pool)
            self.rng.shuffle(bag)

        recent_tail = set(self.recent_quips)
        idx = 0
        for i, cand in enumerate(bag):
            if cand not in recent_tail:
                idx = i
                break
        chosen = bag.pop(idx)
        self.quip_bags[key] = bag
        self.recent_quips.append(chosen)
        if len(self.recent_quips) > 48:
            del self.recent_quips[:-48]
        self.memory["quips_spoken"] = int(self.memory.get("quips_spoken", 0)) + 1
        self._memory_dirty = True
        _ = now_wall
        return chosen

    def set_chatter(
        self,
        mode: str,
        *,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> str:
        cleaned = str(mode or "").strip().lower()
        if cleaned == "on":
            cleaned = "normal"
        if cleaned not in CHATTER_MODES:
            raise ValueError(
                f"Unknown chatter mode {mode!r}. Valid: on, {', '.join(CHATTER_MODES)}"
            )
        mono = float(time.monotonic() if now_mono is None else now_mono)
        self.memory["chatter"] = cleaned
        self.next_quip_at = self._schedule_next_quip(mono)
        self._flush_memory(now_wall=now_wall)
        return cleaned

    def _flush_memory(self, *, now_wall: float | None = None) -> None:
        self.tier = resolve_companion_tier(self.memory)
        self.memory["collectibles"] = compute_collectibles(self.memory, tier=self.tier)
        self._memory_dirty = True
        if self.persist:
            try:
                self.memory = save_pet_memory(self.memory, now_wall=now_wall)
                self._memory_dirty = False
            except OSError:
                pass

    def queue_whisper(self, text: str, ttl: float = 3.5) -> None:
        cleaned = str(text or "").strip()
        if cleaned:
            self._queued_whisper = (cleaned[:88], max(1.0, float(ttl)))

    def record_petted(self, *, now_wall: float | None = None) -> int:
        self.memory["pets_given"] = int(self.memory.get("pets_given", 0)) + 1
        self.energy = min(1.0, self.energy + 0.05)
        self._flush_memory(now_wall=now_wall)
        return int(self.memory["pets_given"])

    def record_snack(self, snack: str, *, now_wall: float | None = None) -> str:
        cleaned = str(snack or "ramen").strip().lower()
        if cleaned not in SNACK_REACTIONS:
            cleaned = "ramen"
        whisper, boost = SNACK_REACTIONS[cleaned]
        self.memory["snacks_eaten"] = int(self.memory.get("snacks_eaten", 0)) + 1
        favs = dict(self.memory.get("favorite_snacks") or {})
        favs[cleaned] = int(favs.get(cleaned, 0)) + 1
        self.memory["favorite_snacks"] = favs
        self.energy = min(1.0, self.energy + boost)
        self._flush_memory(now_wall=now_wall)
        return whisper

    def record_toy(self, toy: str = "ball", *, now_wall: float | None = None) -> int:
        _ = toy
        self.memory["toys_played"] = int(self.memory.get("toys_played", 0)) + 1
        self.energy = min(1.0, self.energy + 0.08)
        self._flush_memory(now_wall=now_wall)
        return int(self.memory["toys_played"])

    def record_game_result(
        self,
        *,
        game: str = "breakout",
        score: int = 0,
        wave: int = 1,
        bricks: int = 0,
        intercepts: int = 0,
        now_wall: float | None = None,
    ) -> dict[str, Any]:
        gkey = "missile" if str(game or "").strip().lower().startswith("missile") else "breakout"
        sc = max(0, int(score))
        wv = max(1, int(wave))
        if gkey == "missile":
            hits = max(0, int(intercepts))
            prev_hi = int(self.memory.get("missile_high_score", 0) or 0)
            is_new_high = sc > prev_hi and sc > 0
            self.memory["missile_games_played"] = int(self.memory.get("missile_games_played", 0)) + 1
            if sc > prev_hi:
                self.memory["missile_high_score"] = sc
            if wv > int(self.memory.get("missile_best_wave", 0) or 0):
                self.memory["missile_best_wave"] = wv
            self.memory["missile_intercepts"] = int(self.memory.get("missile_intercepts", 0)) + hits
            self._flush_memory(now_wall=now_wall)
            return {
                "is_new_high": is_new_high,
                "high_score": int(self.memory.get("missile_high_score", 0)),
            }

        br = max(0, int(bricks))
        prev_hi = int(self.memory.get("breakout_high_score", 0) or 0)
        is_new_high = sc > prev_hi and sc > 0
        self.memory["breakout_games_played"] = int(self.memory.get("breakout_games_played", 0)) + 1
        if sc > prev_hi:
            self.memory["breakout_high_score"] = sc
        if wv > int(self.memory.get("breakout_best_wave", 0) or 0):
            self.memory["breakout_best_wave"] = wv
        self.memory["breakout_bricks_broken"] = int(self.memory.get("breakout_bricks_broken", 0)) + br
        self._flush_memory(now_wall=now_wall)
        return {
            "is_new_high": is_new_high,
            "high_score": int(self.memory.get("breakout_high_score", 0)),
        }

    def set_skin(self, skin: str, *, now_wall: float | None = None) -> str:
        cleaned = str(skin or "").strip().lower()
        if cleaned not in PET_SKIN_CHOICES:
            raise ValueError(
                f"Unknown skin {skin!r}. Valid: {', '.join(PET_SKIN_CHOICES)}"
            )
        self.memory["skin"] = cleaned
        self._flush_memory(now_wall=now_wall)
        return cleaned

    def set_name(self, name: str, *, now_wall: float | None = None) -> str:
        cleaned = sanitize_pet_name(name)
        self.memory["name"] = cleaned
        self._flush_memory(now_wall=now_wall)
        return cleaned

    def _pick_initial_chapter(self, now_wall: float) -> str:
        vibe = str(self.memory.get("daily_vibe") or "cozy")
        bias = _VIBE_CHAPTER_BIAS.get(vibe, BEHAVIOR_CHAPTERS)
        hour = datetime.fromtimestamp(now_wall).hour
        period = circadian_period(hour)
        if period == "night":
            return self.rng.choice((*bias, "cozy", "observer"))
        return self.rng.choice(bias)

    def _initial_energy(self, now_wall: float) -> float:
        period = circadian_period(datetime.fromtimestamp(now_wall).hour)
        return {
            "morning": 0.78,
            "day": 0.84,
            "evening": 0.70,
            "night": 0.56,
        }.get(period, 0.75)

    def set_chapter(self, chapter: str, *, now_mono: float | None = None, hold_sec: float = 420.0) -> None:
        cleaned = str(chapter or "").strip().lower()
        if cleaned not in BEHAVIOR_CHAPTERS:
            raise ValueError(f"Unknown chapter {chapter!r}. Valid: {', '.join(BEHAVIOR_CHAPTERS)}")
        mono = float(time.monotonic() if now_mono is None else now_mono)
        self.chapter = cleaned
        self.chapter_until = mono + max(30.0, hold_sec)
        self.anim_until = -1.0  # force fresh animation aligned to chapter
        self.perch_until = -1.0

    def record_alert_resolved(self, *, now_wall: float | None = None) -> None:
        self.memory["alerts_resolved"] = int(self.memory.get("alerts_resolved", 0)) + 1
        self.energy = min(1.0, self.energy + 0.06)
        self._memory_dirty = True
        self.tier = resolve_companion_tier(self.memory)
        if self.persist:
            try:
                self.memory = save_pet_memory(self.memory, now_wall=now_wall)
                self._memory_dirty = False
            except OSError:
                pass

    def record_turn_witnessed(self, *, now_wall: float | None = None) -> None:
        self.memory["turns_witnessed"] = int(self.memory.get("turns_witnessed", 0)) + 1
        self.energy = min(1.0, self.energy + 0.04)
        self._memory_dirty = True
        self.tier = resolve_companion_tier(self.memory)
        if self.persist:
            try:
                self.memory = save_pet_memory(self.memory, now_wall=now_wall)
                self._memory_dirty = False
            except OSError:
                pass

    def record_trick(self, *, now_wall: float | None = None) -> None:
        self.memory["tricks_performed"] = int(self.memory.get("tricks_performed", 0)) + 1
        self._memory_dirty = True
        if self.persist:
            try:
                self.memory = save_pet_memory(self.memory, now_wall=now_wall)
                self._memory_dirty = False
            except OSError:
                pass

    def _rotate_chapter_if_due(
        self,
        mono: float,
        *,
        period: str,
        working_count: int,
        idle_dur: float,
    ) -> None:
        if mono < self.chapter_until:
            return
        vibe = str(self.memory.get("daily_vibe") or "cozy")
        candidates: list[str] = list(_VIBE_CHAPTER_BIAS.get(vibe, BEHAVIOR_CHAPTERS))
        if working_count >= 2:
            candidates.extend(["tinkerer", "tinkerer", "groover", "observer"])
        elif idle_dur >= 480.0 or period == "night":
            candidates.extend(["cozy", "cozy", "observer"])
        elif period == "morning":
            candidates.extend(["observer", "explorer", "tinkerer"])
        else:
            candidates.extend(["explorer", "groover", "observer"])

        filtered = [c for c in candidates if c != self.chapter]
        self.chapter = self.rng.choice(filtered or list(BEHAVIOR_CHAPTERS))
        self.chapter_until = mono + self.rng.uniform(240.0, 720.0)

    def _pick_from_bag(self, bag_key: str, pool: Sequence[str]) -> str:
        items = list(dict.fromkeys(pool))
        if not items:
            return "nap_curl"
        bag = self.bag_by_key.get(bag_key, [])
        pool_set = set(items)
        bag = [x for x in bag if x in pool_set]

        if not bag:
            bag = list(items)
            # Bias chapter affinity earlier in freshly shuffled bag
            affinity = set(_CHAPTER_ANIM_AFFINITY.get(self.chapter, ()))
            if affinity and len(bag) > 2:
                fav = [x for x in bag if x in affinity]
                rest = [x for x in bag if x not in affinity]
                self.rng.shuffle(fav)
                self.rng.shuffle(rest)
                bag = fav + rest
            else:
                self.rng.shuffle(bag)

        # Avoid immediate back-to-back or very recent repetition when alternatives exist
        chosen_idx = 0
        recent_tail = set(self.recent_anims[-4:]) if len(items) > 4 else {self.current_anim}
        for idx, cand in enumerate(bag):
            if cand != self.current_anim and cand not in recent_tail:
                chosen_idx = idx
                break
        else:
            for idx, cand in enumerate(bag):
                if cand != self.current_anim:
                    chosen_idx = idx
                    break

        chosen = bag.pop(chosen_idx)
        self.bag_by_key[bag_key] = bag
        self.recent_anims.append(chosen)
        if len(self.recent_anims) > 8:
            del self.recent_anims[:-8]
        return chosen

    def idle_stage(self, mono: float) -> str:
        elapsed = max(0.0, mono - self.idle_since)
        if elapsed < 120.0:
            return "rest"
        if elapsed < 480.0:
            return "hobby"
        if elapsed < 1200.0:
            return "wind_down"
        return "deep_sleep"

    def alert_urgency_stage(self, mono: float) -> str:
        if self.alert_since is None:
            return "polite"
        elapsed = max(0.0, mono - self.alert_since)
        if elapsed < 20.0:
            return "polite"
        if elapsed < 60.0:
            return "insistent"
        return "dramatic"

    def _select_animation(
        self,
        mood: str,
        mono: float,
        *,
        period: str,
        working_count: int,
    ) -> tuple[str, float]:
        # Mood transitions always pick an appropriate animation immediately
        mood_changed = mood != self.last_mood
        if not mood_changed and mono < self.anim_until:
            return self.current_anim, self.anim_until

        if mood == "alert":
            urgency = self.alert_urgency_stage(mono)
            if urgency == "polite":
                pool = _ALERT_POLITE_POOL
            elif urgency == "insistent":
                pool = _ALERT_INSISTENT_POOL
            else:
                pool = _ALERT_DRAMATIC_POOL
            hold = 7.0 if urgency == "dramatic" else 9.0
            return self._pick_from_bag(f"alert_{urgency}", pool), mono + hold

        if mood == "celebrate":
            pool = list(PET_ANIMATION_GROUPS["celebrate"])
            if period in ("evening", "night"):
                pool.extend(["aurora_curtain", "shooting_star", "constellation_draw"])
            return self._pick_from_bag("celebrate", pool), mono + 5.5

        if mood == "working":
            grind_dur = 0.0 if self.grind_since is None else max(0.0, mono - self.grind_since)
            if working_count >= 3 or grind_dur >= 600.0:
                pool = tuple(dict.fromkeys((*PET_ANIMATION_GROUPS["working"], *_GRIND_DEEP_POOL)))
                key = "work_deep"
            elif working_count >= 2:
                pool = PET_ANIMATION_GROUPS["working"]
                key = "work_team"
            else:
                # Single pane working: bias calmly toward focused tinkering/observing
                focused = (
                    "laptop_hack",
                    "solder_pcb",
                    "oscilloscope_tune",
                    "rubber_duck",
                    "synth_patchbay",
                    "server_rack_blink",
                    "whiteboard_math",
                    "espresso_double",
                    "floppy_save",
                    "radar_sweep",
                    "terminal_matrix",
                    "meditate_levitate",
                )
                pool = focused
                key = "work_solo"
            hold = self.rng.uniform(11.0, 22.0)
            return self._pick_from_bag(key, pool), mono + hold

        # Idle mood: 4 progressive depth stages + occasional evening/night wonder
        if mono >= self.next_rare_at and period in ("evening", "night", "morning"):
            self.next_rare_at = mono + self.rng.uniform(720.0, 1500.0)
            chosen_rare = self._pick_from_bag("rare_ambient", _RARE_AMBIENT_POOL)
            return chosen_rare, mono + 14.0

        stage = self.idle_stage(mono)
        if stage == "rest":
            pool = _IDLE_REST_POOL
            hold = self.rng.uniform(12.0, 20.0)
        elif stage == "hobby":
            pool = _IDLE_HOBBY_POOL
            hold = self.rng.uniform(14.0, 24.0)
        elif stage == "wind_down":
            pool = _IDLE_WIND_DOWN_POOL
            hold = self.rng.uniform(15.0, 26.0)
        else:
            pool = _IDLE_DEEP_SLEEP_POOL
            hold = self.rng.uniform(22.0, 38.0)

        if period == "morning" and stage == "rest":
            pool = ("sip_coffee", "bonsai_trim", "reading_manual", "big_stretch", "ear_twitch_blink")
        return self._pick_from_bag(f"idle_{stage}", pool), mono + hold

    def _plan_natural_perch(
        self,
        base_target: dict[str, Any],
        *,
        panes: Sequence[Mapping[str, Any]],
        states: Mapping[str, Mapping[str, Any]],
        win_rect: tuple[float, float, float, float],
        mono: float,
    ) -> tuple[float, float, bool]:
        mood = str(base_target.get("mood") or "idle")
        tx = float(base_target.get("x") or 0.0)
        ty = float(base_target.get("y") or 0.0)
        flip = bool(base_target.get("flip"))

        if mood in ("alert", "celebrate"):
            self.perch_xy = (tx, ty)
            self.perch_pane_id = base_target.get("pane_id")
            self.perch_until = -1.0
            self.last_anchor_x = tx
            return tx, ty, flip

        wx, wy, ww, wh = win_rect
        max_col = 0
        max_row = 0
        for p in panes:
            try:
                max_col = max(max_col, int(p.get("pane_x") or 0) + max(0, int(p.get("pane_columns") or 0)))
                max_row = max(max_row, int(p.get("pane_y") or 0) + max(0, int(p.get("pane_rows") or 0)))
            except (TypeError, ValueError):
                continue

        candidates = [p for p in panes if not p.get("is_plugin") and not p.get("is_suppressed")]

        if mood == "working" and candidates:
            working_panes = [
                p for p in candidates
                if states.get(normalize_pane_id(p.get("id")), {}).get("status") == "working"
            ]
            pool_panes = working_panes or candidates
            valid_ids = {normalize_pane_id(p.get("id")) for p in pool_panes}
            need_new = (
                self.perch_xy is None
                or self.perch_until < 0
                or mono >= self.perch_until
                or (self.perch_pane_id not in valid_ids)
            )
            if need_new:
                chosen = self.rng.choice(pool_panes)
                chosen_pid = normalize_pane_id(chosen.get("id"))
                left, top, right, bottom = _pane_rect_local(chosen, win_rect, max_col, max_row)
                pw = max(1.0, right - left)
                ph = max(1.0, bottom - top)
                corner = self.rng.choice(("br", "bl", "bm", "tr"))
                if corner == "br":
                    rx, ry = right - min(42.0, pw * 0.16), bottom - min(28.0, ph * 0.18)
                elif corner == "bl":
                    rx, ry = left + min(42.0, pw * 0.16), bottom - min(28.0, ph * 0.18)
                elif corner == "bm":
                    rx, ry = (left + right) * 0.5 + self.rng.uniform(-pw * 0.18, pw * 0.18), bottom - min(26.0, ph * 0.16)
                else:
                    rx, ry = right - min(40.0, pw * 0.15), top + min(40.0, ph * 0.22)
                nx, ny = _clamp_window_coords(rx, ry, win_rect)
                self.perch_xy = (nx, ny)
                self.perch_pane_id = chosen_pid
                self.perch_until = mono + self.rng.uniform(14.0, 30.0)
            px, py = self.perch_xy or (tx, ty)
            if self.last_anchor_x is not None and abs(px - self.last_anchor_x) > 4.0:
                flip = px < self.last_anchor_x
            self.last_anchor_x = px
            return px, py, flip

        # Idle mood: quiet default home perch, with occasional calm explorer strolls
        home_x, home_y = _clamp_window_coords(
            wx + ww - min(44.0, ww * 0.15),
            wy + wh - min(34.0, wh * 0.15),
            win_rect,
        )
        stage = self.idle_stage(mono)
        need_new_idle = self.perch_xy is None or mono >= self.perch_until
        if need_new_idle:
            if stage in ("rest", "hobby") and self.chapter == "explorer" and ww > 240.0 and self.rng.random() < 0.45:
                spot = self.rng.choice(("home", "bl", "mid_b"))
                if spot == "bl":
                    rx, ry = wx + min(54.0, ww * 0.12), wy + wh - min(34.0, wh * 0.14)
                elif spot == "mid_b":
                    rx, ry = wx + ww * self.rng.uniform(0.35, 0.72), wy + wh - min(34.0, wh * 0.14)
                else:
                    rx, ry = home_x, home_y
                self.perch_xy = _clamp_window_coords(rx, ry, win_rect)
                self.perch_until = mono + self.rng.uniform(18.0, 36.0)
            else:
                self.perch_xy = (home_x, home_y)
                self.perch_until = mono + self.rng.uniform(25.0, 50.0)

        px, py = self.perch_xy or (home_x, home_y)
        if self.last_anchor_x is not None and abs(px - self.last_anchor_x) > 4.0:
            flip = px < self.last_anchor_x
        self.last_anchor_x = px
        return px, py, flip

    def _compute_scout_target(
        self,
        *,
        mood: str,
        primary_pane_id: Any,
        overdrive: bool,
        panes: Sequence[Mapping[str, Any]],
        states: Mapping[str, Mapping[str, Any]],
        win_rect: tuple[float, float, float, float] | None,
    ) -> dict[str, Any]:
        """Compute auxiliary Scout Bit mode & coordinates for multi-alert awareness."""
        if win_rect is not None and len(win_rect) == 4 and float(win_rect[2]) > 0 and float(win_rect[3]) > 0:
            wr = (float(win_rect[0]), float(win_rect[1]), float(win_rect[2]), float(win_rect[3]))
            max_col = 0
            max_row = 0
            for p in panes:
                try:
                    max_col = max(max_col, int(p.get("pane_x") or 0) + max(0, int(p.get("pane_columns") or 0)))
                    max_row = max(max_row, int(p.get("pane_y") or 0) + max(0, int(p.get("pane_rows") or 0)))
                except (TypeError, ValueError):
                    continue
            norm_primary = normalize_pane_id(primary_pane_id) if primary_pane_id is not None else ""
            candidates = [p for p in panes if not p.get("is_plugin") and not p.get("is_suppressed")]
            secondary_waiting: list[tuple[Mapping[str, Any], str]] = []
            secondary_done: list[tuple[Mapping[str, Any], str]] = []
            for pane in candidates:
                if pane.get("is_focused"):
                    continue
                pid = normalize_pane_id(pane.get("id"))
                if not pid or pid == norm_primary:
                    continue
                st = states.get(pid, {})
                if st.get("status") == "waiting":
                    secondary_waiting.append((pane, "!"))
                elif st.get("flash_mode") == "done":
                    secondary_done.append((pane, "✓"))
            picked = secondary_waiting[0] if secondary_waiting else (secondary_done[0] if secondary_done else None)
            if picked is not None:
                pane, badge = picked
                left, top, right, bottom = _pane_rect_local(pane, wr, max_col, max_row)
                sx, sy = _clamp_window_coords(
                    right - min(36.0, max(12.0, (right - left) * 0.2)),
                    top + min(40.0, max(12.0, (bottom - top) * 0.25)),
                    wr,
                )
                return {
                    "scout_mode": "alert",
                    "scout_x": sx,
                    "scout_y": sy,
                    "scout_label": badge,
                }
        if overdrive or (mood in ("working", "celebrate") and self.tier >= 3):
            return {"scout_mode": "orbit"}
        return {"scout_mode": "off"}

    def _choose_travel_style(self, x: float, y: float, mood: str) -> str | None:
        if self._last_travel_pos is None:
            self._last_travel_pos = (x, y)
            return None
        dist = math.hypot(x - self._last_travel_pos[0], y - self._last_travel_pos[1])
        self._last_travel_pos = (x, y)
        if dist < 90.0:
            return None
        if mood == "alert":
            return self.rng.choice(("dash", "grapple", "leap"))
        choices = ["dash", "leap", "grapple", "jetpack"]
        if dist >= 240.0:
            choices.append("portal")
        return self.rng.choice(choices)

    def _featured_props(self, collectibles: Sequence[str]) -> list[str]:
        present = [k for k in _FEATURED_COLLECTIBLE_ORDER if k in collectibles]
        return present[:3]

    def step(
        self,
        base_target: dict[str, Any],
        *,
        panes: Sequence[Mapping[str, Any]] = (),
        states: Mapping[str, Mapping[str, Any]] | Sequence[Mapping[str, Any]] | None = None,
        win_rect: tuple[float, float, float, float] | None = None,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> dict[str, Any]:
        """Enrich a `select_pet_target` dict with evolving multi-timescale behavior."""
        out = dict(base_target)
        mono = float(time.monotonic() if now_mono is None else now_mono)
        wall = float(time.time() if now_wall is None else now_wall)
        period = circadian_period(datetime.fromtimestamp(wall).hour)
        accent = circadian_accent(period)

        if out.get("hide"):
            return out

        state_map: dict[str, Mapping[str, Any]] = {}
        if isinstance(states, Mapping):
            for k, v in states.items():
                if isinstance(v, Mapping):
                    nid = normalize_pane_id(v.get("pane_id") or k)
                    if nid:
                        state_map[nid] = v
        elif states:
            for item in states:
                if isinstance(item, Mapping):
                    nid = normalize_pane_id(item.get("pane_id"))
                    if nid:
                        state_map[nid] = item

        # Record late-night attendance once per day
        if period == "night":
            today_str = datetime.fromtimestamp(wall).strftime("%Y-%m-%d")
            nights = list(self.memory.get("late_night_dates") or [])
            if today_str not in nights:
                nights.append(today_str)
                if len(nights) > 90:
                    nights = nights[-90:]
                self.memory["late_night_dates"] = nights
                self._memory_dirty = True

        working_count = sum(1 for st in state_map.values() if st.get("status") == "working")
        overdrive = working_count >= 3
        chatter_mode = str(self.memory.get("chatter") or "normal")
        if overdrive and not self._overdrive_active:
            self.memory["overdrives_seen"] = int(self.memory.get("overdrives_seen", 0)) + 1
            self._memory_dirty = True
            if chatter_mode != "off" and (mono - self._last_auto_quip_at) >= 120.0:
                od_line = compose_window_quip(
                    state_map,
                    panes=panes,
                    mood="working",
                    overdrive=True,
                    period=period,
                    rng=self.rng,
                    recent=self.recent_quips,
                    now_wall=wall,
                )
                self.recent_quips.append(od_line)
                if len(self.recent_quips) > 48:
                    del self.recent_quips[:-48]
                self.memory["quips_spoken"] = int(self.memory.get("quips_spoken", 0)) + 1
                self.queue_whisper(od_line, self.quip_ttl_for(od_line))
                self._last_auto_quip_at = mono
                self.next_quip_at = self._schedule_next_quip(mono)
        self._overdrive_active = overdrive

        mood = str(out.get("mood") or "idle")
        dt = max(0.0, mono - self._last_energy_ts)
        self._last_energy_ts = mono

        if not self._greeted and mood != "alert":
            self._greeted = True
            if chatter_mode == "chatty":
                boot_line = self.next_quip("boot", now_wall=wall)
                self.queue_whisper(boot_line, 4.8)
                self._last_auto_quip_at = mono
            if chatter_mode != "off":
                self.next_quip_at = self._schedule_next_quip(mono)

        # Contextual alert badge from pane title when meaningful
        if mood == "alert" and out.get("pane_id") is not None:
            apid = normalize_pane_id(out.get("pane_id"))
            if apid in state_map:
                out["label"] = format_pane_alert_label(str(out.get("label") or "!"), state_map[apid])

        # Update timescale timers (real-time dt-based exponential smoothing)
        if mood == "idle":
            if self.last_mood != "idle":
                self.idle_since = mono
            if self.grind_since is not None:
                grind_len = max(0.0, mono - self.grind_since)
                if grind_len > float(self.memory.get("longest_grind_sec", 0.0)):
                    self.memory["longest_grind_sec"] = round(grind_len, 1)
                    self._memory_dirty = True
                self.grind_since = None
            target_e = {"rest": 0.68, "hobby": 0.62, "wind_down": 0.45, "deep_sleep": 0.28}[self.idle_stage(mono)]
            if period == "night":
                target_e = min(target_e, 0.48)
            alpha = 1.0 - math.exp(-max(0.1, dt) / 240.0) if dt > 0.0 else 0.08
            self.energy += (target_e - self.energy) * alpha
        elif mood == "working":
            if self.grind_since is None:
                self.grind_since = mono
            target_e = min(0.96, 0.72 + 0.06 * working_count)
            alpha = 1.0 - math.exp(-max(0.1, dt) / 120.0) if dt > 0.0 else 0.12
            self.energy += (target_e - self.energy) * alpha
        elif mood == "alert":
            pid = out.get("pane_id")
            if self.last_mood != "alert" or pid != self.alert_pane_id:
                self.alert_since = mono
                self.alert_pane_id = pid
            self.energy = min(1.0, self.energy + 0.05)
        elif mood == "celebrate":
            self.alert_since = None
            self.alert_pane_id = None
            self.energy = min(1.0, self.energy + 0.08)

        if mood != "alert":
            self.alert_since = None
            self.alert_pane_id = None

        idle_dur = max(0.0, mono - self.idle_since) if mood == "idle" else 0.0
        self._rotate_chapter_if_due(mono, period=period, working_count=working_count, idle_dur=idle_dur)

        # Urgency stage transitions can advance alert animation immediately
        if mood == "alert" and self.last_mood == "alert":
            urg = self.alert_urgency_stage(mono)
            if (urg == "insistent" and self.current_anim in _ALERT_POLITE_POOL) or (
                urg == "dramatic" and self.current_anim not in _ALERT_DRAMATIC_POOL
            ):
                self.anim_until = -1.0

        chosen_anim, next_until = self._select_animation(
            mood, mono, period=period, working_count=working_count
        )
        self.current_anim = chosen_anim
        self.anim_until = next_until
        self.last_mood = mood

        if win_rect is not None and len(win_rect) == 4 and float(win_rect[2]) > 0 and float(win_rect[3]) > 0:
            nx, ny, nflip = self._plan_natural_perch(
                out,
                panes=panes,
                states=state_map,
                win_rect=(float(win_rect[0]), float(win_rect[1]), float(win_rect[2]), float(win_rect[3])),
                mono=mono,
            )
            out["x"] = nx
            out["y"] = ny
            out["flip"] = nflip

        travel = self._choose_travel_style(float(out.get("x") or 0.0), float(out.get("y") or 0.0), mood)
        if travel is not None:
            out["travel"] = travel

        scout_info = self._compute_scout_target(
            mood=mood,
            primary_pane_id=out.get("pane_id"),
            overdrive=overdrive,
            panes=panes,
            states=state_map,
            win_rect=win_rect,
        )
        out.update(scout_info)

        self.tier = resolve_companion_tier(self.memory)
        collectibles = compute_collectibles(self.memory, tier=self.tier)
        if collectibles != self.memory.get("collectibles"):
            self.memory["collectibles"] = collectibles
            self._memory_dirty = True

        self.energy = round(max(0.25, min(1.0, self.energy)), 3)
        eff_skin = resolve_effective_skin(self.memory.get("skin", "synth"), period)
        if chatter_mode != "off" and mono >= self.next_quip_at and self._queued_whisper is None:
            if mood == "idle" and self.idle_stage(mono) == "deep_sleep":
                self.next_quip_at = mono + 60.0
            elif mood == "alert" and self.alert_urgency_stage(mono) != "dramatic":
                self.next_quip_at = mono + 20.0
            else:
                if state_map and self.rng.random() < 0.8:
                    line = compose_window_quip(
                        state_map,
                        panes=panes,
                        mood=mood,
                        overdrive=overdrive,
                        period=period,
                        rng=self.rng,
                        recent=self.recent_quips,
                        now_wall=wall,
                    )
                    self.recent_quips.append(line)
                    if len(self.recent_quips) > 48:
                        del self.recent_quips[:-48]
                    self.memory["quips_spoken"] = int(self.memory.get("quips_spoken", 0)) + 1
                    self._memory_dirty = True
                else:
                    if mood == "alert":
                        q_cat = "alert"
                    elif mood == "celebrate":
                        q_cat = "celebrate"
                    elif period == "night" and mood in ("idle", "working") and self.rng.random() < 0.4:
                        q_cat = "night"
                    elif overdrive:
                        q_cat = "overdrive"
                    elif mood == "working":
                        q_cat = "working"
                    else:
                        q_cat = "idle"
                    line = self.next_quip(q_cat, now_wall=wall)
                self.queue_whisper(line, self.quip_ttl_for(line))
                self._last_auto_quip_at = mono
                self.next_quip_at = self._schedule_next_quip(mono)

        out["anim"] = self.current_anim
        out["chapter"] = self.chapter
        out["energy"] = self.energy
        out["tier"] = self.tier
        out["accent"] = accent
        out["skin"] = eff_skin
        out["overdrive"] = overdrive
        out["working_count"] = working_count
        out["chatter"] = chatter_mode
        out["props"] = self._featured_props(collectibles)
        if self._queued_whisper is not None:
            w_text, w_ttl = self._queued_whisper
            out["whisper"] = w_text
            out["whisper_ttl"] = w_ttl
            self._queued_whisper = None

        if self.persist:
            if self._memory_dirty and (mono - self._last_mem_flush_ts) >= 15.0:
                try:
                    self.memory = save_pet_memory(self.memory, now_wall=wall)
                    self._memory_dirty = False
                    self._last_mem_flush_ts = mono
                except OSError:
                    pass
            if (mono - self._last_state_flush_ts) >= 2.0:
                self._last_state_flush_ts = mono
                snap = {
                    "session": self.session,
                    "name": self.memory.get("name", "MOG"),
                    "skin": eff_skin,
                    "chatter": chatter_mode,
                    "quips_spoken": self.memory.get("quips_spoken", 0),
                    "quip_corpus_size": total_quip_count(),
                    "breakout_high_score": self.memory.get("breakout_high_score", 0),
                    "missile_high_score": self.memory.get("missile_high_score", 0),
                    "mood": mood,
                    "anim": self.current_anim,
                    "chapter": self.chapter,
                    "daily_vibe": self.memory.get("daily_vibe", "cozy"),
                    "circadian": period,
                    "accent": accent,
                    "idle_stage": self.idle_stage(mono) if mood == "idle" else None,
                    "energy": self.energy,
                    "tier": self.tier,
                    "overdrive": overdrive,
                    "collectibles": collectibles,
                    "pets_given": self.memory.get("pets_given", 0),
                    "snacks_eaten": self.memory.get("snacks_eaten", 0),
                    "toys_played": self.memory.get("toys_played", 0),
                    "turns_witnessed": self.memory.get("turns_witnessed", 0),
                    "alerts_resolved": self.memory.get("alerts_resolved", 0),
                    "days_seen": len(self.memory.get("days_seen", ())),
                    "updated_at": round(wall, 1),
                }
                try:
                    _atomic_write_json(pet_brain_state_path(self.session), snap, ".tmp-pet-state-")
                except OSError:
                    pass

        return out


def render_pet_journal(
    memory: Mapping[str, Any],
    live_state: Mapping[str, Any] | None = None,
    *,
    tier: int | None = None,
    use_color: bool = True,
) -> str:
    """Render a compact <=64-col CyberPet companion memory & collectibles card."""
    live = live_state if isinstance(live_state, Mapping) else {}
    eff_tier = resolve_companion_tier(memory) if tier is None else max(0, min(5, int(tier)))
    collectibles = compute_collectibles(memory, tier=eff_tier)
    name = sanitize_pet_name(memory.get("name"))
    skin = str(live.get("skin") or memory.get("skin") or "synth")
    vibe = str(live.get("daily_vibe") or memory.get("daily_vibe") or "cozy")
    chapter = str(live.get("chapter") or "idle")
    anim = str(live.get("anim") or "nap_curl")
    days = len(memory.get("days_seen", ()))
    turns = int(memory.get("turns_witnessed", 0) or 0)
    alerts = int(memory.get("alerts_resolved", 0) or 0)
    pets = int(memory.get("pets_given", 0) or 0)
    snacks = int(memory.get("snacks_eaten", 0) or 0)
    toys = int(memory.get("toys_played", 0) or 0)
    quips = int(memory.get("quips_spoken", 0) or 0)
    chatter = str(live.get("chatter") or memory.get("chatter") or "normal")
    favs = memory.get("favorite_snacks")
    fav_str = "none"
    if isinstance(favs, Mapping) and favs:
        top_snack = max(favs.items(), key=lambda kv: (int(kv[1]), kv[0]))[0]
        fav_str = f"{top_snack} ({int(favs[top_snack])})"

    c_cyan = "\x1b[38;2;0;245;255m" if use_color else ""
    c_gold = "\x1b[38;2;255;214;74m" if use_color else ""
    c_pink = "\x1b[38;2;255;78;214m" if use_color else ""
    c_dim = "\x1b[2m" if use_color else ""
    c_rst = "\x1b[0m" if use_color else ""

    inner = 60
    bar = "+" + ("-" * inner) + "+"

    def _row(text: str) -> str:
        plain = text[:inner]
        return f"| {plain:<{inner - 2}} |"

    lines = [
        f"{c_cyan}{bar}{c_rst}",
        f"{c_gold}{_row(f'CYBERPET JOURNAL :: {name}   TIER {eff_tier}/5   DAYS {days}')}{c_rst}",
        f"{c_cyan}{bar}{c_rst}",
        _row(f"Skin: {skin:<10} Vibe: {vibe:<10} Chapter: {chapter}"),
        _row(f"Anim: {anim:<18} Fav Snack: {fav_str}"),
        _row(f"Turns: {turns:<6} Alerts: {alerts:<6} Pets: {pets:<5} Play: {toys}"),
        _row(f"Snacks: {snacks:<5} Talk: {chatter:<7} Quips: {quips} ({total_quip_count()} bank)"),
        _row(
            f"Missile HI: {int(memory.get('missile_high_score', 0) or 0):<8} "
            f"Breakout HI: {int(memory.get('breakout_high_score', 0) or 0)}"
        ),
        f"{c_pink}{_row('COLLECTIBLES (' + str(len(collectibles)) + '/' + str(len(PET_COLLECTIBLES)) + ')')}{c_rst}",
    ]
    for key, desc in PET_COLLECTIBLES.items():
        mark = "[x]" if key in collectibles else "[ ]"
        prefix = c_gold if key in collectibles else c_dim
        lines.append(f"{prefix}{_row(f'{mark} {desc}')}{c_rst}")
    lines.append(f"{c_cyan}{bar}{c_rst}")
    return "\n".join(lines)
