#!/usr/bin/env python3
"""Build all 24 Synthworld / Atari SF2 WAV cues for panemog.

Synthesizes strictly from the raw Atari SF2 WAV assets (01_Bass1L, 02_Bass2L,
04_Bass4L, 05_Noise1L, 06_Sq2L, 07_Wierd1L, 08_Wierd2L, 09_Untitled, 12_d-1R)
using:
- Embedded SF2 loop ranges with 64-sample cosine crossfades
- Unipolar TIA DC offset removal (mean subtraction) before mixing
- Band-limited anti-aliased Lanczos-3 resampling to 22050 Hz mono 16-bit PCM
- Twin-voice SID/synthwave chorus (06_Sq2L + -7 dB / +7 cents 08_Wierd2L/09_Untitled)
- Discrete Synthworld slapback echo (~58-70ms at ~0.26x, respecting dead-air gaps)
- Exact -3.0 dBFS peak normalization and zeroed first/last samples

Zero third-party dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import math
import os
from pathlib import Path
import struct
import wave
from typing import Callable

SAMPLE_RATE = 22050
SRC_SAMPLE_RATE = 44100
XFADE_SAMPLES = 64
TARGET_PEAK_DBFS = -3.0
TOTAL_SIZE_LIMIT_BYTES = 470 * 1024

DEFAULT_SOURCE_DIR = (
    Path.home()
    / "Library"
    / "CloudStorage"
    / "GoogleDrive-josh@drjoshcsimmons.com"
    / "My Drive"
    / "10 Content"
    / "Movies"
    / "Assets"
    / "SFX"
    / "Atari SF2"
)
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent.parent / "src" / "panemog" / "assets" / "sfx"

NOTE_SEMITONES: dict[str, int] = {
    "C": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "D#": 3,
    "Eb": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "Gb": 6,
    "G": 7,
    "G#": 8,
    "Ab": 8,
    "A": 9,
    "A#": 10,
    "Bb": 10,
    "B": 11,
}


@dataclass(frozen=True)
class SampleSpec:
    filename: str
    base_hz: float | None
    loop_range: tuple[int, int] | None


SAMPLE_SPECS: dict[str, SampleSpec] = {
    "bass1": SampleSpec("01_Bass1L.wav", 65.42, (5931, 16042)),
    "bass2": SampleSpec("02_Bass2L.wav", 67.53, (3527, 11363)),
    "bass4": SampleSpec("04_Bass4L.wav", 33.77, (1170, 19455)),
    "noise1": SampleSpec("05_Noise1L.wav", None, (9263, 35616)),
    "sq2": SampleSpec("06_Sq2L.wav", 261.65, (114, 15281)),
    "wierd1": SampleSpec("07_Wierd1L.wav", 65.51, (0, 27909)),
    "wierd2": SampleSpec("08_Wierd2L.wav", 67.53, (8203, 17345)),
    "untitled": SampleSpec("09_Untitled.wav", 265.67, (117179, 281845)),
    "drum": SampleSpec("12_d-1R.wav", None, None),
}


def note_hz(name: str) -> float:
    """Convert scientific pitch notation (e.g. 'D4', 'F#5', 'Eb4') to Hz (A4=440)."""
    s = name.strip()
    if len(s) < 2:
        raise ValueError(f"Invalid note name: {name!r}")
    if len(s) >= 3 and s[1] in ("#", "b"):
        pitch_cls = s[:2]
        octave = int(s[2:])
    else:
        pitch_cls = s[0]
        octave = int(s[1:])
    midi = (octave + 1) * 12 + NOTE_SEMITONES[pitch_cls]
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def cents_ratio(cents: float) -> float:
    return 2.0 ** (cents / 1200.0)


def db_to_gain(db: float) -> float:
    return 10.0 ** (db / 20.0)


@dataclass(frozen=True)
class LoadedSample:
    name: str
    samples: tuple[float, ...]
    base_hz: float | None
    is_looped: bool
    src_sr: int


def _read_mono_wav_float(path: Path) -> tuple[list[float], int]:
    if not path.is_file():
        raise FileNotFoundError(f"Missing Atari SF2 source sample: {path}")
    with wave.open(str(path), "rb") as w:
        nch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        n = w.getnframes()
        if nch != 1 or sw != 2:
            raise ValueError(f"{path} must be mono 16-bit PCM (got ch={nch}, sw={sw})")
        raw = struct.unpack(f"<{n}h", w.readframes(n))
    return [x / 32768.0 for x in raw], sr


def load_sf2_samples(source_dir: Path) -> dict[str, LoadedSample]:
    """Load, loop-crossfade (64 samples), and DC-strip all Atari SF2 source WAVs."""
    loaded: dict[str, LoadedSample] = {}
    for key, spec in SAMPLE_SPECS.items():
        raw, sr = _read_mono_wav_float(source_dir / spec.filename)
        if spec.loop_range is not None:
            ls, le = spec.loop_range
            buf = list(raw[ls : le + 1])
            xf = min(XFADE_SAMPLES, len(buf) // 4)
            if xf > 0:
                if ls >= xf:
                    pre = raw[ls - xf : ls]
                    for i in range(xf):
                        w = 0.5 * (1.0 - math.cos(math.pi * (i + 1) / xf))
                        buf[-xf + i] = (1.0 - w) * buf[-xf + i] + w * pre[i]
                elif le + 1 + xf <= len(raw):
                    post = raw[le + 1 : le + 1 + xf]
                    for i in range(xf):
                        w = 0.5 * (1.0 - math.cos(math.pi * i / xf))
                        buf[i] = (1.0 - w) * post[i] + w * buf[i]
            is_looped = True
        else:
            buf = list(raw)
            is_looped = False

        mean = sum(buf) / len(buf)
        dc_stripped = tuple(x - mean for x in buf)
        loaded[key] = LoadedSample(
            name=key,
            samples=dc_stripped,
            base_hz=spec.base_hz,
            is_looped=is_looped,
            src_sr=sr,
        )
    return loaded


def _lanczos3_sample(
    buf: tuple[float, ...],
    pos: float,
    scale: float,
    is_looped: bool,
) -> float:
    """Evaluate band-limited Lanczos-3 interpolation/decimation at source index `pos`."""
    n = len(buf)
    s = scale if scale > 1.0 else 1.0
    inv_s = 1.0 / s
    radius = 3.0 * s
    k0 = int(math.floor(pos - radius)) + 1
    k1 = int(math.ceil(pos + radius))
    acc = 0.0
    wsum = 0.0
    pi = math.pi
    if is_looped:
        for k in range(k0, k1):
            d = (pos - k) * inv_s
            if d == 0.0:
                w = 1.0
            else:
                px = pi * d
                w = (math.sin(px) / px) * (math.sin(px / 3.0) / (px / 3.0))
            acc += buf[k % n] * w
            wsum += w
    else:
        for k in range(k0, k1):
            if 0 <= k < n:
                d = (pos - k) * inv_s
                if d == 0.0:
                    w = 1.0
                else:
                    px = pi * d
                    w = (math.sin(px) / px) * (math.sin(px / 3.0) / (px / 3.0))
                acc += buf[k] * w
                wsum += w
    return acc / wsum if wsum != 0.0 else 0.0


def lowpass_1pole(buf: list[float], cutoff_hz: float) -> list[float]:
    if not buf:
        return buf
    alpha = 1.0 - math.exp(-2.0 * math.pi * cutoff_hz / SAMPLE_RATE)
    out = [0.0] * len(buf)
    y = 0.0
    for i, x in enumerate(buf):
        y += alpha * (x - y)
        out[i] = y
    return out


def highpass_1pole(buf: list[float], coef: float = 0.85) -> list[float]:
    if not buf:
        return buf
    out = [0.0] * len(buf)
    prev_x = 0.0
    prev_y = 0.0
    for i, x in enumerate(buf):
        y = x - prev_x + coef * prev_y
        out[i] = y
        prev_x = x
        prev_y = y
    return out


def add_buffer(dst: list[float], src: list[float], start_s: float, gain: float = 1.0) -> None:
    start_idx = int(round(start_s * SAMPLE_RATE))
    n_dst = len(dst)
    for i, v in enumerate(src):
        idx = start_idx + i
        if 0 <= idx < n_dst:
            dst[idx] += v * gain


def apply_slapback(
    buf: list[float],
    delay_s: float = 0.062,
    gain: float = 0.26,
    *,
    start_idx: int = 0,
    end_idx: int | None = None,
) -> None:
    """Apply a discrete slapback echo tap inside [start_idx:end_idx] without leaking past bounds."""
    hi = len(buf) if end_idx is None else min(len(buf), end_idx)
    lo = max(0, start_idx)
    delay_n = int(round(delay_s * SAMPLE_RATE))
    if delay_n <= 0 or lo >= hi:
        return
    dry = buf[lo:hi]
    for i, v in enumerate(dry):
        dst_i = lo + i + delay_n
        if dst_i < hi:
            buf[dst_i] += v * gain


class SynthEngine:
    """Pure-Python SF2 synthesis & Synthworld sequencer engine."""

    def __init__(self, samples: dict[str, LoadedSample]) -> None:
        self.samples = samples

    def render_note(
        self,
        sample_key: str,
        freq_or_speed: float,
        dur_s: float,
        *,
        gain: float = 1.0,
        attack_s: float = 0.003,
        decay_tau: float | None = 0.075,
        sustain_floor: float = 0.12,
        release_s: float = 0.012,
        lp_hz: float | None = None,
        hp_coef: float | None = None,
        phase0: float = 0.0,
        is_speed: bool = False,
    ) -> tuple[list[float], float]:
        smp = self.samples[sample_key]
        n_out = max(1, int(round(dur_s * SAMPLE_RATE)))
        if is_speed or smp.base_hz is None:
            speed = float(freq_or_speed)
        else:
            speed = float(freq_or_speed) / smp.base_hz
        step = speed * (smp.src_sr / SAMPLE_RATE)
        scale = max(1.0, step)

        att_n = max(1, int(round(attack_s * SAMPLE_RATE)))
        rel_n = max(1, int(round(release_s * SAMPLE_RATE)))
        out = [0.0] * n_out
        pos = phase0
        buf = smp.samples
        looped = smp.is_looped
        n_src = len(buf)

        for i in range(n_out):
            if not looped and pos >= n_src + 3.0 * scale:
                break
            val = _lanczos3_sample(buf, pos, scale, looped)
            env = 1.0
            if i < att_n:
                env *= 0.5 * (1.0 - math.cos(math.pi * i / att_n))
            elif decay_tau is not None and decay_tau > 0.0:
                t_dec = (i - att_n) / SAMPLE_RATE
                env *= sustain_floor + (1.0 - sustain_floor) * math.exp(-t_dec / decay_tau)
            rem = n_out - 1 - i
            if rem < rel_n:
                env *= 0.5 * (1.0 - math.cos(math.pi * rem / rel_n))
            out[i] = val * env * gain
            pos += step

        if lp_hz is not None:
            out = lowpass_1pole(out, lp_hz)
        if hp_coef is not None:
            out = highpass_1pole(out, hp_coef)
        next_phase = pos % n_src if looped else 0.0
        return out, next_phase

    def render_dynamic_speed(
        self,
        sample_key: str,
        dur_s: float,
        speed_fn: Callable[[float], float],
        env_fn: Callable[[float, float], float],
        *,
        gain: float = 1.0,
        lp_hz: float | None = None,
        hp_coef: float | None = None,
    ) -> list[float]:
        smp = self.samples[sample_key]
        n_out = max(1, int(round(dur_s * SAMPLE_RATE)))
        out = [0.0] * n_out
        pos = 0.0
        sr_ratio = smp.src_sr / SAMPLE_RATE
        buf = smp.samples
        looped = smp.is_looped
        n_src = len(buf)

        for i in range(n_out):
            t = i / SAMPLE_RATE
            spd = max(0.02, speed_fn(t))
            step = spd * sr_ratio
            scale = max(1.0, step)
            if not looped and pos >= n_src + 3.0 * scale:
                break
            val = _lanczos3_sample(buf, pos, scale, looped)
            out[i] = val * env_fn(t, dur_s) * gain
            pos += step

        if lp_hz is not None:
            out = lowpass_1pole(out, lp_hz)
        if hp_coef is not None:
            out = highpass_1pole(out, hp_coef)
        return out

    def render_twin_note(
        self,
        freq_hz: float,
        dur_s: float,
        *,
        gain: float = 0.72,
        detune_cents: float = 7.0,
        chorus_db: float = -7.0,
        chorus_src: str = "auto",
        attack_s: float = 0.0025,
        decay_tau: float | None = 0.065,
        sustain_floor: float = 0.14,
        release_s: float = 0.012,
        lp_hz: float | None = None,
        phase_main: float = 0.0,
        phase_det: float = 0.0,
    ) -> tuple[list[float], float, float]:
        """Twin-voice Synthworld lead: 06_Sq2L + -7 dB / +7c detuned 08_Wierd2L/09_Untitled."""
        main_buf, next_m = self.render_note(
            "sq2",
            freq_hz,
            dur_s,
            gain=gain,
            attack_s=attack_s,
            decay_tau=decay_tau,
            sustain_floor=sustain_floor,
            release_s=release_s,
            lp_hz=lp_hz,
            phase0=phase_main,
        )
        if chorus_src == "auto":
            c_key = "untitled" if freq_hz >= 1450.0 else "wierd2"
        else:
            c_key = chorus_src
        det_hz = freq_hz * cents_ratio(detune_cents)
        det_gain = gain * db_to_gain(chorus_db)
        det_buf, next_d = self.render_note(
            c_key,
            det_hz,
            dur_s,
            gain=det_gain,
            attack_s=attack_s,
            decay_tau=decay_tau,
            sustain_floor=sustain_floor,
            release_s=release_s,
            lp_hz=lp_hz,
            phase0=phase_det,
        )
        mixed = [a + b for a, b in zip(main_buf, det_buf)]
        return mixed, next_m, next_d

    def add_arp(
        self,
        dst: list[float],
        notes: list[str],
        onsets: list[float],
        durs: list[float],
        *,
        gain: float = 0.65,
        chorus_src: str = "auto",
        decay_taus: list[float] | None = None,
        sustain_floor: float = 0.14,
        attack_s: float = 0.0025,
        release_s: float = 0.012,
        lp_hz: float | None = None,
        detune_cents: float = 7.0,
        chorus_db: float = -7.0,
    ) -> None:
        pm = 0.0
        pd = 173.0  # slight initial offset prevents phase cancellation on note 1
        for idx, (note, onset, dur) in enumerate(zip(notes, onsets, durs)):
            dtau = decay_taus[idx] if decay_taus is not None else min(0.11, dur * 0.62)
            buf, pm, pd = self.render_twin_note(
                note_hz(note),
                dur,
                gain=gain,
                detune_cents=detune_cents,
                chorus_db=chorus_db,
                chorus_src=chorus_src,
                attack_s=attack_s,
                decay_tau=dtau,
                sustain_floor=sustain_floor,
                release_s=release_s,
                lp_hz=lp_hz,
                phase_main=pm,
                phase_det=pd,
            )
            add_buffer(dst, buf, onset, 1.0)

    def render_stepped_noise(
        self,
        rates: list[float],
        step_dur_s: float,
        amps: list[float],
        *,
        hp_coef: float = 0.65,
    ) -> list[float]:
        n_step = max(1, int(round(step_dur_s * SAMPLE_RATE)))
        total = n_step * len(rates)
        out = [0.0] * total
        smp = self.samples["noise1"]
        buf = smp.samples
        n_src = len(buf)
        sr_ratio = smp.src_sr / SAMPLE_RATE
        pos = 0.0
        fade_n = min(32, n_step // 4)
        for s_idx, (rate, amp) in enumerate(zip(rates, amps)):
            step = rate * sr_ratio
            scale = max(1.0, step)
            base_i = s_idx * n_step
            for j in range(n_step):
                env = 1.0
                if s_idx == 0 and j < fade_n:
                    env *= 0.5 * (1.0 - math.cos(math.pi * j / fade_n))
                if s_idx == len(rates) - 1 and n_step - 1 - j < fade_n:
                    rem = n_step - 1 - j
                    env *= 0.5 * (1.0 - math.cos(math.pi * rem / fade_n))
                out[base_i + j] = _lanczos3_sample(buf, pos, scale, True) * amp * env
                pos += step
                if pos >= n_src:
                    pos %= n_src
        if hp_coef > 0.0:
            out = highpass_1pole(out, hp_coef)
        return out

    def render_kick(self, dur_s: float = 0.140, gain: float = 0.85) -> list[float]:
        def spd(t: float) -> float:
            u = min(1.0, t / max(1e-6, dur_s))
            return 0.34 * ((0.12 / 0.34) ** u)

        def env(t: float, d: float) -> float:
            att = min(1.0, t / 0.0015)
            dec = math.exp(-t / 0.065)
            tail = 1.0 if (d - t) > 0.012 else max(0.0, (d - t) / 0.012)
            return att * dec * tail

        return self.render_dynamic_speed("drum", dur_s, spd, env, gain=gain, lp_hz=560.0)

    def render_tom(
        self,
        dur_s: float = 0.090,
        gain: float = 0.65,
        f_start: float = 0.48,
        f_end: float = 0.28,
    ) -> list[float]:
        def spd(t: float) -> float:
            u = min(1.0, t / max(1e-6, dur_s))
            return f_start * ((f_end / f_start) ** u)

        def env(t: float, d: float) -> float:
            att = min(1.0, t / 0.0015)
            dec = math.exp(-t / 0.042)
            tail = 1.0 if (d - t) > 0.010 else max(0.0, (d - t) / 0.010)
            return att * dec * tail

        return self.render_dynamic_speed("drum", dur_s, spd, env, gain=gain, lp_hz=920.0)

    def render_snare(self, dur_s: float = 0.095, gain: float = 0.62) -> list[float]:
        def spd(t: float) -> float:
            u = min(1.0, t / max(1e-6, dur_s))
            return 1.02 * ((0.88 / 1.02) ** u)

        def env_body(t: float, d: float) -> float:
            att = min(1.0, t / 0.001)
            dec = math.exp(-t / 0.036)
            tail = 1.0 if (d - t) > 0.010 else max(0.0, (d - t) / 0.010)
            return att * dec * tail

        body = self.render_dynamic_speed("drum", dur_s, spd, env_body, gain=gain * 0.78)
        noise, _ = self.render_note(
            "noise1",
            1.52,
            dur_s,
            gain=gain * 0.56,
            attack_s=0.001,
            decay_tau=0.052,
            sustain_floor=0.22,
            release_s=0.024,
            hp_coef=0.72,
            is_speed=True,
        )
        return [a + b for a, b in zip(body, noise)]

    def render_hat(self, dur_s: float = 0.028, gain: float = 0.25, rate: float = 2.85) -> list[float]:
        hat, _ = self.render_note(
            "drum",
            rate,
            dur_s,
            gain=gain,
            attack_s=0.0008,
            decay_tau=0.007,
            sustain_floor=0.0,
            release_s=0.006,
            hp_coef=0.86,
            is_speed=True,
        )
        return hat

    def render_relay(self, dur_s: float = 0.022, gain: float = 0.22, rate: float = 2.8) -> list[float]:
        tick, _ = self.render_note(
            "drum",
            rate,
            dur_s,
            gain=gain,
            attack_s=0.0008,
            decay_tau=0.008,
            sustain_floor=0.0,
            release_s=0.005,
            is_speed=True,
        )
        return tick


def _fade_edges(buf: list[float], fade_in_s: float = 0.0015, fade_out_s: float = 0.012) -> None:
    n = len(buf)
    fi = min(n // 4, max(1, int(round(fade_in_s * SAMPLE_RATE))))
    fo = min(n // 3, max(1, int(round(fade_out_s * SAMPLE_RATE))))
    for i in range(fi):
        buf[i] *= 0.5 * (1.0 - math.cos(math.pi * i / fi))
    for i in range(fo):
        buf[n - 1 - i] *= 0.5 * (1.0 - math.cos(math.pi * i / fo))


def analog_glue(buf: list[float], drive: float = 1.45) -> list[float]:
    """Apply gentle odd-symmetric analog saturation so drum/bass peaks glue without ducking leads."""
    peak = max(abs(x) for x in buf)
    if peak <= 0.0 or drive <= 0.0:
        return buf
    norm = math.tanh(drive)
    inv_peak = drive / peak
    return [math.tanh(x * inv_peak) / norm for x in buf]


def finalize_pcm(
    buf: list[float],
    *,
    fade_in_s: float = 0.0015,
    fade_out_s: float = 0.012,
    zero_ranges: list[tuple[int, int]] | None = None,
    glue_drive: float | None = None,
) -> list[int]:
    """Optionally glue peaks, fade edges, zero dead-air ranges, and normalize to -3.0 dBFS."""
    out = analog_glue(buf, drive=glue_drive) if glue_drive else list(buf)
    _fade_edges(out, fade_in_s=fade_in_s, fade_out_s=fade_out_s)
    if zero_ranges:
        for i0, i1 in zero_ranges:
            lo = max(0, i0)
            hi = min(len(out), i1)
            for idx in range(lo, hi):
                out[idx] = 0.0
    peak = max(abs(x) for x in out)
    if peak <= 0.0:
        raise ValueError("Synthesized cue buffer is silent")
    target_amp = 32768.0 * db_to_gain(TARGET_PEAK_DBFS)
    scale = target_amp / peak
    pcm = [max(-32767, min(32767, int(round(x * scale)))) for x in out]
    pcm[0] = 0
    pcm[-1] = 0
    if zero_ranges:
        for i0, i1 in zero_ranges:
            lo = max(0, i0)
            hi = min(len(pcm), i1)
            for idx in range(lo, hi):
                pcm[idx] = 0
    return pcm


def write_wav_pcm16(path: Path, pcm: list[int]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
    return path.stat().st_size


# ---------------------------------------------------------------------------
# 24 Musical Synthworld Cue Builders
# ---------------------------------------------------------------------------


def build_boot_fanfare(e: SynthEngine) -> list[int]:
    dur = 1.40
    n = int(round(dur * SAMPLE_RATE))
    mix = [0.0] * n

    # Section 1 (0.000 .. 0.635): Dark D1/D2 04_Bass4L sequencer + 8-step 05_Noise1L sweep
    seq1_notes = ["D1", "D1", "D2", "D1", "F1", "D1", "A1", "D2"]
    step = 0.078
    for idx, nt in enumerate(seq1_notes):
        onset = idx * step
        gdur = 0.070 if idx < 7 else 0.068
        sub, _ = e.render_note("bass4", note_hz(nt), gdur, gain=0.62, decay_tau=0.055, release_s=0.012)
        add_buffer(mix, sub, onset)
        if nt in ("D2", "A1"):
            grit, _ = e.render_note(
                "bass1", note_hz(nt), gdur, gain=0.28, decay_tau=0.045, release_s=0.012, lp_hz=1500.0
            )
            add_buffer(mix, grit, onset)

    sweep_rates = [0.58, 0.72, 0.90, 1.12, 1.38, 1.70, 2.10, 2.60]
    sweep_amps = [0.09, 0.12, 0.15, 0.18, 0.22, 0.26, 0.30, 0.34]
    noise_sweep = e.render_stepped_noise(sweep_rates, 0.077, sweep_amps, hp_coef=0.62)
    add_buffer(mix, noise_sweep, 0.0)

    # Fade section 1 cleanly to zero before 0.64s dead air
    i_fade0 = int(0.616 * SAMPLE_RATE)
    i_zero0 = int(0.638 * SAMPLE_RATE)
    i_zero1 = int(0.722 * SAMPLE_RATE)
    fade_len = max(1, i_zero0 - i_fade0)
    for k in range(fade_len):
        mix[i_fade0 + k] *= 0.5 * (1.0 + math.cos(math.pi * k / fade_len))
    for k in range(i_zero0, i_zero1):
        mix[k] = 0.0

    # Section 2 (0.722 .. 1.400): Kick + Wierd1L D2 stab + sweeping Dm9 arp + 09_Untitled shimmer
    sec2_start = 0.722
    i_sec2 = int(round(sec2_start * SAMPLE_RATE))

    add_buffer(mix, e.render_kick(0.145, gain=0.90), sec2_start)
    stab, _ = e.render_note(
        "wierd1", note_hz("D2"), 0.24, gain=0.58, attack_s=0.002, decay_tau=0.11, release_s=0.025, lp_hz=1800.0
    )
    add_buffer(mix, stab, sec2_start)
    sub_anchor, _ = e.render_note(
        "bass4", note_hz("D1"), 0.56, gain=0.55, attack_s=0.004, decay_tau=0.28, sustain_floor=0.22, release_s=0.04
    )
    add_buffer(mix, sub_anchor, sec2_start)

    # Sweeping D-minor-9th arpeggio: D4-A4-E5-F5-A5-C6-E6-D6
    arp_notes = ["D4", "A4", "E5", "F5", "A5", "C6", "E6", "D6"]
    arp_onsets = [sec2_start + i * 0.054 for i in range(8)]
    arp_durs = [0.095, 0.095, 0.095, 0.095, 0.095, 0.095, 0.105, 0.215]
    arp_taus = [0.055, 0.055, 0.055, 0.055, 0.060, 0.060, 0.068, 0.125]
    e.add_arp(mix, arp_notes, arp_onsets, arp_durs, gain=0.56, chorus_src="wierd2", decay_taus=arp_taus)

    # Warm 09_Untitled pad shimmer underneath section 2
    for pad_nt, pad_gain in [("D4", 0.18), ("A4", 0.16), ("E5", 0.14)]:
        pad, _ = e.render_note(
            "untitled",
            note_hz(pad_nt) * cents_ratio(4.0),
            0.60,
            gain=pad_gain,
            attack_s=0.045,
            decay_tau=0.26,
            sustain_floor=0.18,
            release_s=0.065,
            lp_hz=2400.0,
        )
        add_buffer(mix, pad, sec2_start + 0.025)

    # Gated snare & crisp hats in section 2
    add_buffer(mix, e.render_snare(0.090, gain=0.45), sec2_start + 0.216)
    add_buffer(mix, e.render_hat(0.026, gain=0.20, rate=2.9), sec2_start + 0.108)
    add_buffer(mix, e.render_hat(0.026, gain=0.22, rate=3.0), sec2_start + 0.324)

    # Crisp discrete slapback ONLY inside section 2 (zero leakage into dead air)
    apply_slapback(mix, delay_s=0.062, gain=0.26, start_idx=i_sec2, end_idx=n)

    i0, i1 = int(0.64 * SAMPLE_RATE), int(0.72 * SAMPLE_RATE)
    return finalize_pcm(mix, fade_in_s=0.002, fade_out_s=0.024, zero_ranges=[(i0, i1)], glue_drive=1.65)


def build_done_agy(e: SynthEngine) -> list[int]:
    dur = 0.46
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Neon-cyan D-Dorian sus2/m9 5-note arp: D5-E5-A5-C6-E6
    notes = ["D5", "E5", "A5", "C6", "E6"]
    onsets = [0.000, 0.056, 0.112, 0.168, 0.224]
    durs = [0.095, 0.095, 0.095, 0.105, 0.160]
    taus = [0.050, 0.050, 0.055, 0.060, 0.090]
    e.add_arp(mix, notes, onsets, durs, gain=0.64, chorus_src="wierd2", decay_taus=taus)

    # Warm 09_Untitled final harmonic shimmer on E6
    shim, _ = e.render_note(
        "untitled", note_hz("E6") * cents_ratio(6.0), 0.165, gain=0.18, attack_s=0.012, decay_tau=0.085, release_s=0.024, lp_hz=4500.0
    )
    add_buffer(mix, shim, 0.224)

    # 04_Bass4L sub pulse
    b1, _ = e.render_note("bass4", note_hz("D2"), 0.155, gain=0.58, decay_tau=0.085, release_s=0.018)
    b2, _ = e.render_note("bass4", note_hz("D1"), 0.180, gain=0.62, decay_tau=0.095, release_s=0.024)
    add_buffer(mix, b1, 0.000)
    add_buffer(mix, b2, 0.168)

    apply_slapback(mix, delay_s=0.060, gain=0.26)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.35)


def build_done_claude(e: SynthEngine) -> list[int]:
    dur = 0.50
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Warm-amber A-minor-9th 6-note dream-synth arp: A4-E5-B5-C6-E6-G6
    notes = ["A4", "E5", "B5", "C6", "E6", "G6"]
    onsets = [0.000, 0.054, 0.108, 0.162, 0.216, 0.270]
    durs = [0.095, 0.095, 0.095, 0.095, 0.105, 0.155]
    taus = [0.052, 0.052, 0.055, 0.058, 0.065, 0.092]
    e.add_arp(mix, notes, onsets, durs, gain=0.62, chorus_src="wierd2", decay_taus=taus)

    # Subtle 09_Untitled dream-pad tail
    pad, _ = e.render_note(
        "untitled", note_hz("A4") * cents_ratio(5.0), 0.22, gain=0.16, attack_s=0.025, decay_tau=0.12, release_s=0.03, lp_hz=2600.0
    )
    add_buffer(mix, pad, 0.200)

    # 01_Bass1L octave pulse
    for nt, t, d in [("A1", 0.000, 0.150), ("A2", 0.162, 0.100), ("A1", 0.270, 0.150)]:
        b, _ = e.render_note("bass1", note_hz(nt), d, gain=0.44, decay_tau=0.075, release_s=0.020, lp_hz=1450.0)
        add_buffer(mix, b, t)

    apply_slapback(mix, delay_s=0.062, gain=0.26)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.35)


def build_done_codex(e: SynthEngine) -> list[int]:
    dur = 0.50
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Matrix-emerald E-minor-11th 6-note modular cascade: E5-F#5-B5-D6-G6-F#6
    notes = ["E5", "F#5", "B5", "D6", "G6", "F#6"]
    onsets = [0.000, 0.054, 0.108, 0.162, 0.216, 0.270]
    durs = [0.092, 0.092, 0.092, 0.092, 0.100, 0.155]
    taus = [0.050, 0.050, 0.052, 0.056, 0.062, 0.088]
    e.add_arp(mix, notes, onsets, durs, gain=0.62, chorus_src="auto", decay_taus=taus)

    # 02_Bass2L bass
    for nt, t, d in [("E2", 0.000, 0.150), ("B2", 0.162, 0.100), ("E2", 0.270, 0.150)]:
        b, _ = e.render_note("bass2", note_hz(nt), d, gain=0.45, decay_tau=0.075, release_s=0.020, lp_hz=1500.0)
        add_buffer(mix, b, t)

    # Subtle closed-hat ticks
    for ht in [0.054, 0.162, 0.270]:
        add_buffer(mix, e.render_hat(0.024, gain=0.22, rate=2.9), ht)

    apply_slapback(mix, delay_s=0.058, gain=0.26)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.35)


def build_waiting_boss(e: SynthEngine) -> list[int]:
    dur = 0.52
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Dark D-Phrygian radar-lock 6-note tension sequence: D4-Eb4-A4-Bb4-Eb5-A4
    notes = ["D4", "Eb4", "A4", "Bb4", "Eb5", "A4"]
    onsets = [0.000, 0.062, 0.124, 0.186, 0.248, 0.310]
    durs = [0.090, 0.090, 0.090, 0.090, 0.095, 0.135]
    taus = [0.048, 0.048, 0.052, 0.052, 0.056, 0.082]
    e.add_arp(mix, notes, onsets, durs, gain=0.58, chorus_src="wierd2", decay_taus=taus)

    # Gritty 07_Wierd1L growl (D2 pulsing twice for radar tension)
    g1, _ = e.render_note("wierd1", note_hz("D2"), 0.18, gain=0.52, decay_tau=0.085, release_s=0.022, lp_hz=1400.0)
    g2, _ = e.render_note("wierd1", note_hz("D2"), 0.21, gain=0.48, decay_tau=0.095, release_s=0.025, lp_hz=1400.0)
    add_buffer(mix, g1, 0.000)
    add_buffer(mix, g2, 0.186)

    # 12_d-1R double-thump
    add_buffer(mix, e.render_tom(0.085, gain=0.68, f_start=0.44, f_end=0.22), 0.000)
    add_buffer(mix, e.render_tom(0.090, gain=0.62, f_start=0.38, f_end=0.19), 0.092)

    apply_slapback(mix, delay_s=0.064, gain=0.25)
    return finalize_pcm(mix, fade_out_s=0.020, glue_drive=1.45)


def build_working_rev(e: SynthEngine) -> list[int]:
    dur = 0.40
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Accelerating 6-note Dsus2 modular sequencer spool-up: D4-A4-D5-E5-A5-D6
    notes = ["D4", "A4", "D5", "E5", "A5", "D6"]
    onsets = [0.000, 0.058, 0.110, 0.156, 0.197, 0.233]
    durs = [0.072, 0.068, 0.065, 0.062, 0.062, 0.095]
    taus = [0.040, 0.038, 0.036, 0.036, 0.038, 0.052]
    e.add_arp(mix, notes, onsets, durs, gain=0.62, chorus_src="wierd2", decay_taus=taus)

    # 04_Bass4L + 01_Bass1L octave bass climb
    b1, _ = e.render_note("bass4", note_hz("D1"), 0.115, gain=0.58, decay_tau=0.065, release_s=0.015)
    b2, _ = e.render_note("bass4", note_hz("D2"), 0.100, gain=0.52, decay_tau=0.055, release_s=0.014)
    b3, _ = e.render_note("bass1", note_hz("A2"), 0.110, gain=0.40, decay_tau=0.055, release_s=0.016, lp_hz=1500.0)
    add_buffer(mix, b1, 0.000)
    add_buffer(mix, b2, 0.110)
    add_buffer(mix, b3, 0.197)

    apply_slapback(mix, delay_s=0.058, gain=0.25)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.35)


def build_ack_combo(e: SynthEngine, level: int) -> list[int]:
    if level == 1:
        dur = 0.30
        mix = [0.0] * int(round(dur * SAMPLE_RATE))
        # Dm9 3-note lock
        e.add_arp(
            mix,
            ["D5", "A5", "E6"],
            [0.000, 0.054, 0.108],
            [0.080, 0.085, 0.125],
            gain=0.66,
            chorus_src="wierd2",
            decay_taus=[0.044, 0.048, 0.072],
        )
        b, _ = e.render_note("bass4", note_hz("D2"), 0.16, gain=0.56, decay_tau=0.08, release_s=0.018)
        add_buffer(mix, b, 0.000)
        add_buffer(mix, e.render_relay(0.020, gain=0.24, rate=2.7), 0.000)
        apply_slapback(mix, delay_s=0.058, gain=0.26)
        return finalize_pcm(mix, fade_out_s=0.014)

    if level == 2:
        dur = 0.36
        mix = [0.0] * int(round(dur * SAMPLE_RATE))
        # Em9 4-note lock
        e.add_arp(
            mix,
            ["E5", "B5", "F#6", "G6"],
            [0.000, 0.052, 0.104, 0.156],
            [0.080, 0.082, 0.090, 0.132],
            gain=0.64,
            chorus_src="auto",
            decay_taus=[0.044, 0.046, 0.052, 0.076],
        )
        b1, _ = e.render_note("bass4", note_hz("E2"), 0.12, gain=0.56, decay_tau=0.065, release_s=0.015)
        b2, _ = e.render_note("bass1", note_hz("E2"), 0.14, gain=0.38, decay_tau=0.070, release_s=0.018, lp_hz=1500.0)
        add_buffer(mix, b1, 0.000)
        add_buffer(mix, b2, 0.104)
        add_buffer(mix, e.render_hat(0.024, gain=0.22, rate=2.8), 0.000)
        add_buffer(mix, e.render_hat(0.024, gain=0.22, rate=3.0), 0.156)
        apply_slapback(mix, delay_s=0.060, gain=0.26)
        return finalize_pcm(mix, fade_out_s=0.015)

    if level == 3:
        dur = 0.44
        mix = [0.0] * int(round(dur * SAMPLE_RATE))
        # F#m11 5-note lock
        e.add_arp(
            mix,
            ["F#5", "B5", "C#6", "E6", "G#6"],
            [0.000, 0.050, 0.100, 0.150, 0.200],
            [0.082, 0.082, 0.085, 0.092, 0.150],
            gain=0.62,
            chorus_src="auto",
            decay_taus=[0.045, 0.045, 0.048, 0.054, 0.085],
        )
        b1, _ = e.render_note("bass4", note_hz("F#1"), 0.14, gain=0.56, decay_tau=0.075, release_s=0.016)
        b2, _ = e.render_note("bass2", note_hz("F#2"), 0.15, gain=0.40, decay_tau=0.075, release_s=0.018, lp_hz=1550.0)
        add_buffer(mix, b1, 0.000)
        add_buffer(mix, b2, 0.150)
        add_buffer(mix, e.render_hat(0.024, gain=0.22, rate=2.9), 0.050)
        add_buffer(mix, e.render_hat(0.024, gain=0.24, rate=3.1), 0.200)
        apply_slapback(mix, delay_s=0.060, gain=0.26)
        return finalize_pcm(mix, fade_out_s=0.016)

    # Level 4: 8-note sweeping Am9 -> Dadd9 climax with sub drop + gated snare
    dur = 0.56
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    e.add_arp(
        mix,
        ["A4", "E5", "B5", "C6", "D5", "A5", "E6", "F#6"],
        [0.000, 0.046, 0.092, 0.138, 0.184, 0.230, 0.276, 0.322],
        [0.078, 0.078, 0.078, 0.078, 0.080, 0.082, 0.090, 0.160],
        gain=0.58,
        chorus_src="auto",
        decay_taus=[0.042, 0.042, 0.042, 0.042, 0.044, 0.046, 0.054, 0.090],
    )
    shim, _ = e.render_note(
        "untitled", note_hz("F#6") * cents_ratio(6.0), 0.16, gain=0.16, attack_s=0.012, decay_tau=0.085, release_s=0.022, lp_hz=5000.0
    )
    add_buffer(mix, shim, 0.322)

    sub1, _ = e.render_note("bass4", note_hz("A1"), 0.18, gain=0.60, decay_tau=0.09, release_s=0.018)
    sub2, _ = e.render_note("bass4", note_hz("D1"), 0.24, gain=0.64, decay_tau=0.12, release_s=0.025)
    add_buffer(mix, sub1, 0.000)
    add_buffer(mix, sub2, 0.184)
    add_buffer(mix, e.render_kick(0.130, gain=0.78), 0.000)
    add_buffer(mix, e.render_snare(0.092, gain=0.54), 0.184)
    add_buffer(mix, e.render_hat(0.025, gain=0.22, rate=2.95), 0.092)
    add_buffer(mix, e.render_hat(0.025, gain=0.24, rate=3.10), 0.276)

    apply_slapback(mix, delay_s=0.062, gain=0.26)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.45)


def build_clear_zap(e: SynthEngine) -> list[int]:
    dur = 0.34
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Stepped downward 05_Noise1L degauss sweep
    noise = e.render_stepped_noise([1.85, 1.42, 1.08, 0.78, 0.55], 0.042, [0.34, 0.28, 0.22, 0.17, 0.12], hp_coef=0.68)
    add_buffer(mix, noise, 0.000)

    # Dark descending Dm crystal cascade: A5-F5-E5-D5-A4
    e.add_arp(
        mix,
        ["A5", "F5", "E5", "D5", "A4"],
        [0.000, 0.042, 0.084, 0.126, 0.168],
        [0.068, 0.068, 0.068, 0.072, 0.098],
        gain=0.62,
        chorus_src="wierd2",
        decay_taus=[0.036, 0.036, 0.036, 0.038, 0.052],
    )
    apply_slapback(mix, delay_s=0.058, gain=0.24)
    return finalize_pcm(mix, fade_out_s=0.018)


def build_wispr_launch(e: SynthEngine) -> list[int]:
    dur = 0.38
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # 4-step noise air-burst
    air = e.render_stepped_noise([0.95, 1.25, 1.65, 2.15], 0.035, [0.18, 0.24, 0.29, 0.22], hp_coef=0.72)
    add_buffer(mix, air, 0.000)

    # 6-note sus2 sci-fi uplink arp: A4-D5-E5-A5-D6-E6
    e.add_arp(
        mix,
        ["A4", "D5", "E5", "A5", "D6", "E6"],
        [0.000, 0.040, 0.080, 0.120, 0.160, 0.200],
        [0.068, 0.068, 0.068, 0.072, 0.078, 0.105],
        gain=0.62,
        chorus_src="auto",
        decay_taus=[0.036, 0.036, 0.036, 0.040, 0.044, 0.056],
    )

    # Low sub kick
    add_buffer(mix, e.render_kick(0.130, gain=0.76), 0.000)
    sub, _ = e.render_note("bass4", note_hz("A1"), 0.14, gain=0.48, decay_tau=0.07, release_s=0.016)
    add_buffer(mix, sub, 0.000)

    apply_slapback(mix, delay_s=0.060, gain=0.26)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.30)


def build_pane_add(e: SynthEngine) -> list[int]:
    dur = 0.36
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Modular power-up: D4-A4-E5-A5
    e.add_arp(
        mix,
        ["D4", "A4", "E5", "A5"],
        [0.000, 0.050, 0.100, 0.150],
        [0.078, 0.078, 0.082, 0.120],
        gain=0.64,
        chorus_src="wierd2",
        decay_taus=[0.042, 0.042, 0.048, 0.062],
    )
    swell, _ = e.render_note(
        "bass4", note_hz("D2"), 0.24, gain=0.60, attack_s=0.035, decay_tau=0.14, sustain_floor=0.20, release_s=0.025
    )
    add_buffer(mix, swell, 0.000)
    add_buffer(mix, e.render_relay(0.020, gain=0.22, rate=2.5), 0.000)

    apply_slapback(mix, delay_s=0.060, gain=0.25)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.30)


def build_pane_close(e: SynthEngine) -> list[int]:
    dur = 0.34
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Modular power-down: A5-E5-A4-D4
    e.add_arp(
        mix,
        ["A5", "E5", "A4", "D4"],
        [0.000, 0.046, 0.092, 0.138],
        [0.072, 0.072, 0.076, 0.115],
        gain=0.62,
        chorus_src="wierd2",
        decay_taus=[0.040, 0.040, 0.044, 0.060],
    )
    sub_dec, _ = e.render_note("bass4", note_hz("D1"), 0.22, gain=0.58, attack_s=0.004, decay_tau=0.085, release_s=0.025)
    add_buffer(mix, sub_dec, 0.046)

    apply_slapback(mix, delay_s=0.058, gain=0.24)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.30)


def build_balance_snap(e: SynthEngine) -> list[int]:
    dur = 0.36
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # 3-tap stepped 12_d-1R matrix sync pulse
    add_buffer(mix, e.render_relay(0.022, gain=0.38, rate=2.50), 0.000)
    add_buffer(mix, e.render_relay(0.024, gain=0.36, rate=1.85), 0.044)
    add_buffer(mix, e.render_relay(0.026, gain=0.34, rate=1.35), 0.088)

    # Resolving Dsus4 -> Dsus2 4-note arp: D5-G5-A5-E6
    e.add_arp(
        mix,
        ["D5", "G5", "A5", "E6"],
        [0.044, 0.092, 0.140, 0.188],
        [0.074, 0.074, 0.078, 0.100],
        gain=0.62,
        chorus_src="wierd2",
        decay_taus=[0.040, 0.040, 0.044, 0.052],
    )
    sub, _ = e.render_note("bass4", note_hz("D2"), 0.18, gain=0.52, decay_tau=0.09, release_s=0.020)
    add_buffer(mix, sub, 0.044)

    apply_slapback(mix, delay_s=0.058, gain=0.25)
    return finalize_pcm(mix, fade_out_s=0.018)


def build_popup_open(e: SynthEngine) -> list[int]:
    dur = 0.24
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Holographic fifth-stack open: A4-E5-B5
    e.add_arp(
        mix,
        ["A4", "E5", "B5"],
        [0.000, 0.042, 0.084],
        [0.064, 0.066, 0.086],
        gain=0.66,
        chorus_src="wierd2",
        decay_taus=[0.034, 0.036, 0.045],
    )
    add_buffer(mix, e.render_relay(0.018, gain=0.20, rate=2.85), 0.000)

    apply_slapback(mix, delay_s=0.058, gain=0.24)
    return finalize_pcm(mix, fade_out_s=0.016)


def build_popup_close(e: SynthEngine) -> list[int]:
    dur = 0.22
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Holographic fifth-stack close: B5-E5-A4
    e.add_arp(
        mix,
        ["B5", "E5", "A4"],
        [0.000, 0.040, 0.080],
        [0.060, 0.062, 0.082],
        gain=0.66,
        chorus_src="wierd2",
        decay_taus=[0.032, 0.034, 0.044],
    )
    apply_slapback(mix, delay_s=0.058, gain=0.22)
    return finalize_pcm(mix, fade_out_s=0.016)


def build_overdrive_6up(e: SynthEngine) -> list[int]:
    dur = 1.04
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Full Synthworld Hyperdrive 12-note D-Dorian/m9 rolling arpeggio
    arp_notes = ["D5", "A5", "E6", "F6", "E6", "A5", "C6", "G6", "F6", "E6", "D6", "A6"]
    step = 0.062
    onsets = [i * step for i in range(12)]
    durs = [0.088] * 11 + [0.220]
    taus = [0.048] * 11 + [0.115]
    e.add_arp(mix, arp_notes, onsets, durs, gain=0.58, chorus_src="wierd2", decay_taus=taus)

    # Warm 09_Untitled shimmer on final climb
    shim, _ = e.render_note(
        "untitled", note_hz("A6") * cents_ratio(7.0), 0.22, gain=0.16, attack_s=0.015, decay_tau=0.11, release_s=0.025, lp_hz=6000.0
    )
    add_buffer(mix, shim, 11 * step)

    # Driving 16th 01_Bass1L + 04_Bass4L bassline
    bass_notes = ["D1", "D2", "D1", "D2", "C1", "C2", "F1", "F2", "G1", "G2", "A1", "D2"]
    for idx, bnt in enumerate(bass_notes):
        t = idx * step
        gd = 0.058 if idx < 11 else 0.19
        sub, _ = e.render_note("bass4", note_hz(bnt), gd, gain=0.46, decay_tau=0.048, release_s=0.010)
        add_buffer(mix, sub, t)
        upper_nt = bnt[0] + str(max(2, int(bnt[1])))
        grit, _ = e.render_note("bass1", note_hz(upper_nt), gd, gain=0.28, decay_tau=0.040, release_s=0.010, lp_hz=1550.0)
        add_buffer(mix, grit, t)

    # Gated kick / snare / closed hi-hat groove
    for kt in [0 * step, 4 * step, 8 * step, 12 * step]:
        add_buffer(mix, e.render_kick(0.125, gain=0.82), kt)
    for st in [2 * step, 6 * step, 10 * step]:
        add_buffer(mix, e.render_snare(0.088, gain=0.52), st)
    for ht in [1 * step, 3 * step, 5 * step, 7 * step, 9 * step, 11 * step, 13 * step]:
        add_buffer(mix, e.render_hat(0.025, gain=0.22, rate=2.95), ht)

    apply_slapback(mix, delay_s=0.062, gain=0.26)
    return finalize_pcm(mix, fade_out_s=0.022, glue_drive=1.60)


def build_hover(e: SynthEngine, slot: int) -> list[int]:
    pairs = [
        ("D5", "A5"),
        ("F5", "C6"),
        ("G5", "D6"),
        ("A5", "E6"),
        ("C6", "G6"),
        ("D6", "A6"),
    ]
    n1, n2 = pairs[slot - 1]
    dur = 0.046
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    # Crisp dark-synth 2-note stacked-fifth micro-pluck
    p1, pm, pd = e.render_twin_note(
        note_hz(n1),
        0.026,
        gain=0.72,
        chorus_db=-8.0,
        chorus_src="wierd2",
        attack_s=0.001,
        decay_tau=0.018,
        sustain_floor=0.20,
        release_s=0.005,
    )
    p2, _, _ = e.render_twin_note(
        note_hz(n2),
        0.028,
        gain=0.80,
        chorus_db=-8.0,
        chorus_src="wierd2",
        attack_s=0.001,
        decay_tau=0.018,
        sustain_floor=0.18,
        release_s=0.006,
        phase_main=pm,
        phase_det=pd,
    )
    add_buffer(mix, p1, 0.000)
    add_buffer(mix, p2, 0.018)

    # Whisper-light 12_d-1R relay transient scaling monotonically with slot
    add_buffer(mix, e.render_relay(0.009, gain=0.11, rate=2.1 + 0.3 * (slot - 1)), 0.000)

    return finalize_pcm(mix, fade_in_s=0.0008, fade_out_s=0.005)


CUE_BUILDERS: dict[str, Callable[[SynthEngine], list[int]]] = {
    "boot_fanfare.wav": build_boot_fanfare,
    "hover_1.wav": lambda e: build_hover(e, 1),
    "hover_2.wav": lambda e: build_hover(e, 2),
    "hover_3.wav": lambda e: build_hover(e, 3),
    "hover_4.wav": lambda e: build_hover(e, 4),
    "hover_5.wav": lambda e: build_hover(e, 5),
    "hover_6.wav": lambda e: build_hover(e, 6),
    "done_agy.wav": build_done_agy,
    "done_claude.wav": build_done_claude,
    "done_codex.wav": build_done_codex,
    "ack_combo_1.wav": lambda e: build_ack_combo(e, 1),
    "ack_combo_2.wav": lambda e: build_ack_combo(e, 2),
    "ack_combo_3.wav": lambda e: build_ack_combo(e, 3),
    "ack_combo_4.wav": lambda e: build_ack_combo(e, 4),
    "waiting_boss.wav": build_waiting_boss,
    "working_rev.wav": build_working_rev,
    "clear_zap.wav": build_clear_zap,
    "wispr_launch.wav": build_wispr_launch,
    "pane_add.wav": build_pane_add,
    "pane_close.wav": build_pane_close,
    "balance_snap.wav": build_balance_snap,
    "popup_open.wav": build_popup_open,
    "popup_close.wav": build_popup_close,
    "overdrive_6up.wav": build_overdrive_6up,
}


def verify_outputs(rendered: dict[str, list[int]], sizes: dict[str, int]) -> None:
    total_bytes = sum(sizes.values())
    if total_bytes >= TOTAL_SIZE_LIMIT_BYTES:
        raise RuntimeError(f"Total WAV payload {total_bytes} B >= limit {TOTAL_SIZE_LIMIT_BYTES} B")

    for name, pcm in rendered.items():
        if pcm[0] != 0 or pcm[-1] != 0:
            raise RuntimeError(f"{name} must start and end at 0")
        pk = max(abs(x) for x in pcm)
        dbfs = 20.0 * math.log10(pk / 32768.0)
        if not (-3.5 <= dbfs <= -2.5):
            raise RuntimeError(f"{name} peak {dbfs:.2f} dBFS outside [-3.5, -2.5]")

    boot = rendered["boot_fanfare.wav"]
    i0, i1 = int(0.64 * SAMPLE_RATE), int(0.72 * SAMPLE_RATE)
    if max(abs(x) for x in boot[i0:i1]) != 0:
        raise RuntimeError("boot_fanfare.wav dead air [0.64s..0.72s] is non-zero")

    zcrs: list[int] = []
    for idx in range(1, 7):
        s = rendered[f"hover_{idx}.wav"]
        zc = sum(1 for i in range(1, len(s)) if (s[i - 1] < 0 <= s[i]) or (s[i - 1] >= 0 > s[i]))
        zcrs.append(zc)
    if zcrs != sorted(zcrs) or zcrs[-1] <= zcrs[0] or len(set(zcrs)) < len(zcrs):
        raise RuntimeError(f"hover_1..6 ZCRs not strictly ascending: {zcrs}")


def build_all(source_dir: Path, output_dir: Path, *, dry_run: bool = False) -> dict[str, int]:
    samples = load_sf2_samples(source_dir)
    engine = SynthEngine(samples)

    rendered: dict[str, list[int]] = {}
    sizes: dict[str, int] = {}

    for filename, builder in CUE_BUILDERS.items():
        pcm = builder(engine)
        rendered[filename] = pcm
        if dry_run:
            sizes[filename] = 44 + len(pcm) * 2
        else:
            sizes[filename] = write_wav_pcm16(output_dir / filename, pcm)

    verify_outputs(rendered, sizes)
    return sizes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build 24 Synthworld Atari SF2 WAV cues for panemog.")
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=Path(os.environ.get("ATARI_SF2_DIR", str(DEFAULT_SOURCE_DIR))),
        help="Directory containing extracted Atari SF2 WAV samples.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Destination directory for synthesized panemog WAV cues.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Synthesize and verify without writing files.")
    args = parser.parse_args(argv)

    sizes = build_all(args.source_dir, args.output_dir, dry_run=args.dry_run)
    total = sum(sizes.values())
    for name in sorted(sizes):
        sz = sizes[name]
        dur_s = (sz - 44) / (SAMPLE_RATE * 2)
        print(f"  {name:20s} {sz:6d} B  ({dur_s:.3f}s)")
    print(f"Generated {len(sizes)} WAVs -> {total} B ({total / 1024:.2f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
