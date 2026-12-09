"""Multi-timescale behavioral brain & 64-animation registry for CyberPet."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import tempfile
import time
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from mogmux.state import _safe_segment, normalize_pane_id, state_dir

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

    return {
        "version": 1,
        "born_at": born_at,
        "days_seen": days,
        "turns_witnessed": _int_field("turns_witnessed"),
        "alerts_resolved": _int_field("alerts_resolved"),
        "tricks_performed": _int_field("tricks_performed"),
        "longest_grind_sec": round(longest_grind, 1),
        "daily_vibe_date": vibe_date,
        "daily_vibe": raw_vibe,
    }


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
        session: str = "mogmux",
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

        working_count = sum(1 for st in state_map.values() if st.get("status") == "working")
        mood = str(out.get("mood") or "idle")
        dt = max(0.0, mono - self._last_energy_ts)
        self._last_energy_ts = mono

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

        self.energy = round(max(0.25, min(1.0, self.energy)), 3)
        out["anim"] = self.current_anim
        out["chapter"] = self.chapter
        out["energy"] = self.energy
        out["tier"] = self.tier
        out["accent"] = accent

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
                    "mood": mood,
                    "anim": self.current_anim,
                    "chapter": self.chapter,
                    "daily_vibe": self.memory.get("daily_vibe", "cozy"),
                    "circadian": period,
                    "accent": accent,
                    "idle_stage": self.idle_stage(mono) if mood == "idle" else None,
                    "energy": self.energy,
                    "tier": self.tier,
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
