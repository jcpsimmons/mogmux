#!/usr/bin/env python3
"""Build 69 varied Synthworld / Atari SF2 WAV cue variants for panemog.

Synthesizes strictly from the raw Atari SF2 WAV assets via build_atari_sfx.SynthEngine
so every cue category has multiple genuinely distinct musical modes, voicings,
arpeggio shapes, basslines, and Atari 2600 percussion takes in
`src/panemog/assets/sfx/variants/`.

Zero third-party dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import sys
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_atari_sfx import (  # noqa: E402
    DEFAULT_SOURCE_DIR,
    SAMPLE_RATE,
    SynthEngine,
    add_buffer,
    apply_slapback,
    cents_ratio,
    finalize_pcm,
    load_sf2_samples,
    note_hz,
    write_wav_pcm16,
)

DEFAULT_VARIANTS_DIR = (
    SCRIPT_DIR.parent / "src" / "panemog" / "assets" / "sfx" / "variants"
)


# ---------------------------------------------------------------------------
# Generic composition helpers
# ---------------------------------------------------------------------------

def _mix_arp_cue(
    e: SynthEngine,
    *,
    notes: list[str],
    step_s: float,
    note_dur_s: float,
    final_dur_s: float,
    chorus_src: str = "auto",
    gain: float = 0.62,
    bass_notes: list[tuple[str, float, str]] | None = None,
    kick_times: list[float] | None = None,
    snare_times: list[float] | None = None,
    hat_times: list[float] | None = None,
    pad_note: tuple[str, float, float, float] | None = None,
    slap_delay_s: float = 0.060,
    slap_gain: float = 0.25,
    glue_drive: float | None = 1.40,
    lp_hz: float | None = None,
    decay_tau_mult: float = 0.65,
) -> list[int]:
    n = len(notes)
    onsets = [i * step_s for i in range(n)]
    durs = [note_dur_s] * max(0, n - 1) + [final_dur_s]
    taus = [max(0.028, d * decay_tau_mult) for d in durs]
    end_t = (onsets[-1] + final_dur_s) if onsets else 0.25
    total_dur = max(end_t + slap_delay_s + 0.04, 0.16)
    mix = [0.0] * int(round(total_dur * SAMPLE_RATE))

    if pad_note is not None:
        p_nt, p_start, p_dur, p_gain = pad_note
        pad, _ = e.render_note(
            "untitled",
            note_hz(p_nt),
            p_dur,
            gain=p_gain,
            attack_s=0.014,
            decay_tau=p_dur * 0.65,
            sustain_floor=0.22,
            release_s=0.025,
            lp_hz=3200.0,
        )
        add_buffer(mix, pad, p_start)

    e.add_arp(
        mix,
        notes,
        onsets,
        durs,
        gain=gain,
        chorus_src=chorus_src,
        decay_taus=taus,
        lp_hz=lp_hz,
    )

    if bass_notes:
        for b_nt, b_t, b_src in bass_notes:
            b_buf, _ = e.render_note(
                b_src,
                note_hz(b_nt),
                min(0.24, final_dur_s + 0.04),
                gain=0.42 if b_src == "bass4" else 0.30,
                attack_s=0.002,
                decay_tau=0.09,
                sustain_floor=0.14,
                release_s=0.015,
                lp_hz=1750.0 if b_src != "bass4" else None,
            )
            add_buffer(mix, b_buf, b_t)

    for kt in kick_times or ():
        add_buffer(mix, e.render_kick(0.115, gain=0.72), kt)
    for st in snare_times or ():
        add_buffer(mix, e.render_snare(0.082, gain=0.46), st)
    for ht in hat_times or ():
        add_buffer(mix, e.render_hat(0.024, gain=0.20, rate=2.9), ht)

    if slap_gain > 0.0:
        apply_slapback(mix, delay_s=slap_delay_s, gain=slap_gain)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=glue_drive)


# ---------------------------------------------------------------------------
# done_agy v2..v6 (5 takes -> 6 total)
# ---------------------------------------------------------------------------

def build_done_agy_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["F5", "A5", "C6", "E6", "G6", "B6"],
        step_s=0.068,
        note_dur_s=0.095,
        final_dur_s=0.22,
        chorus_src="untitled",
        bass_notes=[("F2", 0.0, "bass4"), ("C2", 0.204, "bass4")],
        pad_note=("C5", 0.02, 0.48, 0.14),
        slap_delay_s=0.066,
        slap_gain=0.28,
    )


def build_done_agy_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["G5", "Bb5", "D6", "F6", "A6", "C7"],
        step_s=0.064,
        note_dur_s=0.088,
        final_dur_s=0.20,
        chorus_src="auto",
        bass_notes=[("G1", 0.0, "bass4"), ("D2", 0.192, "bass1")],
        kick_times=[0.0, 0.256],
        hat_times=[0.064, 0.128, 0.192],
        slap_delay_s=0.058,
    )


def build_done_agy_v4(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A5", "E6", "G6", "F#6", "D6", "A6"],
        step_s=0.062,
        note_dur_s=0.085,
        final_dur_s=0.21,
        chorus_src="wierd2",
        bass_notes=[("A2", 0.0, "bass2"), ("E2", 0.186, "bass4")],
        snare_times=[0.124],
        hat_times=[0.062, 0.186, 0.248],
    )


def build_done_agy_v5(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["D5", "Eb5", "G5", "A5", "Bb5", "D6"],
        step_s=0.066,
        note_dur_s=0.092,
        final_dur_s=0.22,
        chorus_src="auto",
        bass_notes=[("D2", 0.0, "wierd1"), ("A1", 0.198, "bass4")],
        kick_times=[0.0],
        snare_times=[0.264],
        slap_delay_s=0.064,
    )


def build_done_agy_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["Bb4", "D5", "F5", "A5", "C6", "E6"],
        step_s=0.070,
        note_dur_s=0.105,
        final_dur_s=0.24,
        chorus_src="untitled",
        bass_notes=[("Bb1", 0.0, "bass4")],
        pad_note=("F5", 0.04, 0.50, 0.15),
        slap_delay_s=0.072,
        slap_gain=0.29,
    )


# ---------------------------------------------------------------------------
# done_claude v2..v6 (5 takes -> 6 total)
# ---------------------------------------------------------------------------

def build_done_claude_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["C5", "G5", "B5", "D6", "E6", "G6"],
        step_s=0.072,
        note_dur_s=0.11,
        final_dur_s=0.24,
        chorus_src="untitled",
        bass_notes=[("C2", 0.0, "bass4")],
        pad_note=("G4", 0.0, 0.50, 0.16),
        slap_delay_s=0.068,
        glue_drive=1.25,
    )


def build_done_claude_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["Eb5", "G5", "Bb5", "D6", "F6", "A6"],
        step_s=0.066,
        note_dur_s=0.095,
        final_dur_s=0.22,
        chorus_src="auto",
        bass_notes=[("Eb2", 0.0, "bass4"), ("Bb1", 0.198, "bass4")],
        pad_note=("Bb4", 0.03, 0.46, 0.14),
        slap_delay_s=0.062,
    )


def build_done_claude_v4(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["C6", "Ab5", "G5", "F5", "G5", "C6", "Eb6"],
        step_s=0.058,
        note_dur_s=0.085,
        final_dur_s=0.22,
        chorus_src="untitled",
        bass_notes=[("F2", 0.0, "bass4"), ("C2", 0.232, "bass4")],
        hat_times=[0.058, 0.174, 0.290],
        slap_delay_s=0.060,
    )


def build_done_claude_v5(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["Ab4", "Eb5", "G5", "Bb5", "C6", "Eb6"],
        step_s=0.068,
        note_dur_s=0.10,
        final_dur_s=0.24,
        chorus_src="untitled",
        bass_notes=[("Ab1", 0.0, "bass4")],
        hat_times=[0.136, 0.272],
        pad_note=("Eb5", 0.02, 0.45, 0.15),
        slap_delay_s=0.065,
    )


def build_done_claude_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["D5", "F5", "A5", "C6", "E6", "G6"],
        step_s=0.065,
        note_dur_s=0.096,
        final_dur_s=0.23,
        chorus_src="auto",
        bass_notes=[("D2", 0.0, "bass4"), ("A2", 0.195, "bass2")],
        snare_times=[0.260],
        slap_delay_s=0.062,
    )


# ---------------------------------------------------------------------------
# done_codex v2..v6 (5 takes -> 6 total)
# ---------------------------------------------------------------------------

def build_done_codex_v2(e: SynthEngine) -> list[int]:
    pcm = _mix_arp_cue(
        e,
        notes=["E5", "B5", "D6", "F#6", "B5", "E6"],
        step_s=0.056,
        note_dur_s=0.072,
        final_dur_s=0.18,
        chorus_src="wierd2",
        bass_notes=[("E2", 0.0, "bass1"), ("B2", 0.168, "bass1")],
        kick_times=[0.0],
        snare_times=[0.112],
        hat_times=[0.056, 0.168, 0.224],
        slap_delay_s=0.054,
        glue_drive=1.55,
    )
    return pcm


def build_done_codex_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["C#5", "E5", "G#5", "B5", "E6", "G#6"],
        step_s=0.054,
        note_dur_s=0.068,
        final_dur_s=0.17,
        chorus_src="wierd2",
        bass_notes=[("C#2", 0.0, "bass2"), ("G#2", 0.162, "bass1")],
        hat_times=[0.0, 0.054, 0.108, 0.162, 0.216],
        slap_delay_s=0.052,
        glue_drive=1.50,
    )


def build_done_codex_v4(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A4", "Bb4", "E5", "G5", "A5", "E6"],
        step_s=0.058,
        note_dur_s=0.074,
        final_dur_s=0.19,
        chorus_src="auto",
        bass_notes=[("A1", 0.0, "wierd1"), ("E2", 0.174, "bass4")],
        kick_times=[0.0, 0.174],
        snare_times=[0.232],
        slap_delay_s=0.056,
        glue_drive=1.55,
    )


def build_done_codex_v5(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["F#5", "A5", "C#6", "E6", "G#6", "C#7"],
        step_s=0.055,
        note_dur_s=0.070,
        final_dur_s=0.18,
        chorus_src="auto",
        bass_notes=[("F#2", 0.0, "bass1"), ("C#2", 0.165, "bass4")],
        kick_times=[0.0],
        snare_times=[0.165],
        hat_times=[0.055, 0.110, 0.220],
        slap_delay_s=0.055,
    )


def build_done_codex_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["B4", "E5", "F#5", "A5", "C#6", "F#6"],
        step_s=0.060,
        note_dur_s=0.078,
        final_dur_s=0.19,
        chorus_src="wierd2",
        bass_notes=[("B1", 0.0, "bass4"), ("F#2", 0.180, "bass1")],
        hat_times=[0.06, 0.12, 0.18, 0.24],
        slap_delay_s=0.058,
    )


# ---------------------------------------------------------------------------
# working_rev v2..v6 (5 takes -> 6 total)
# ---------------------------------------------------------------------------

def build_working_rev_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["D4", "D5", "F4", "A4", "D5"],
        step_s=0.048,
        note_dur_s=0.056,
        final_dur_s=0.12,
        chorus_src="wierd2",
        bass_notes=[("D2", 0.0, "bass1"), ("D1", 0.096, "bass4")],
        kick_times=[0.0],
        hat_times=[0.048, 0.096, 0.144, 0.192],
        slap_delay_s=0.052,
        glue_drive=1.60,
    )


def build_working_rev_v3(e: SynthEngine) -> list[int]:
    dur = 0.34
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    noise = e.render_stepped_noise(
        [0.85, 1.10, 1.45, 1.85, 2.35],
        0.042,
        [0.24, 0.30, 0.36, 0.42, 0.48],
        hp_coef=0.72,
    )
    add_buffer(mix, noise, 0.0)
    add_buffer(mix, e.render_kick(0.11, gain=0.80), 0.17)
    e.add_arp(
        mix,
        ["D5", "A5", "D6"],
        [0.17, 0.21, 0.25],
        [0.05, 0.05, 0.08],
        gain=0.58,
        chorus_src="wierd2",
    )
    apply_slapback(mix, delay_s=0.050, gain=0.22)
    return finalize_pcm(mix, fade_out_s=0.015, glue_drive=1.55)


def build_working_rev_v4(e: SynthEngine) -> list[int]:
    dur = 0.34
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    acid_notes = ["D2", "D3", "F2", "G2", "A2"]
    for idx, nt in enumerate(acid_notes):
        b, _ = e.render_note(
            "bass2",
            note_hz(nt),
            0.052 if idx < 4 else 0.10,
            gain=0.62,
            attack_s=0.002,
            decay_tau=0.036,
            lp_hz=1850.0,
        )
        add_buffer(mix, b, idx * 0.048)
    e.add_arp(
        mix,
        ["A5", "D6"],
        [0.144, 0.192],
        [0.06, 0.10],
        gain=0.52,
        chorus_src="wierd2",
    )
    add_buffer(mix, e.render_hat(0.022, gain=0.22, rate=3.0), 0.096)
    apply_slapback(mix, delay_s=0.054, gain=0.22)
    return finalize_pcm(mix, fade_out_s=0.015, glue_drive=1.55)


def build_working_rev_v5(e: SynthEngine) -> list[int]:
    dur = 0.34
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    toms = [(0.88, 0.68), (0.70, 0.54), (0.54, 0.40), (0.40, 0.28)]
    for idx, (f0, f1) in enumerate(toms):
        add_buffer(mix, e.render_tom(0.068, gain=0.62, f_start=f0, f_end=f1), idx * 0.044)
    e.add_arp(
        mix,
        ["F5", "C6"],
        [0.176, 0.220],
        [0.055, 0.095],
        gain=0.56,
        chorus_src="wierd2",
    )
    apply_slapback(mix, delay_s=0.052, gain=0.20)
    return finalize_pcm(mix, fade_out_s=0.015, glue_drive=1.50)


def build_working_rev_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["D4", "F4", "A4", "C5", "E5"],
        step_s=0.045,
        note_dur_s=0.055,
        final_dur_s=0.11,
        chorus_src="auto",
        bass_notes=[("D2", 0.0, "bass4"), ("A2", 0.135, "bass1")],
        snare_times=[0.090],
        hat_times=[0.045, 0.135, 0.180],
        slap_delay_s=0.050,
    )


# ---------------------------------------------------------------------------
# waiting_boss v2..v6 (5 takes -> 6 total)
# ---------------------------------------------------------------------------

def build_waiting_boss_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A5", "E6", "A5", "E6"],
        step_s=0.095,
        note_dur_s=0.068,
        final_dur_s=0.14,
        chorus_src="untitled",
        bass_notes=[("A1", 0.0, "bass4"), ("A1", 0.190, "bass4")],
        hat_times=[0.095, 0.285],
        slap_delay_s=0.070,
        slap_gain=0.28,
    )


def build_waiting_boss_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["D5", "Eb5", "D5", "A4", "D5"],
        step_s=0.072,
        note_dur_s=0.065,
        final_dur_s=0.15,
        chorus_src="wierd2",
        bass_notes=[("D2", 0.0, "wierd1")],
        snare_times=[0.072, 0.216],
        slap_delay_s=0.058,
    )


def build_waiting_boss_v4(e: SynthEngine) -> list[int]:
    dur = 0.44
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    bell1, _ = e.render_note("wierd1", note_hz("D3"), 0.15, gain=0.65, decay_tau=0.09)
    bell2, _ = e.render_note("wierd1", note_hz("A3"), 0.16, gain=0.68, decay_tau=0.10)
    add_buffer(mix, bell1, 0.0)
    add_buffer(mix, bell2, 0.13)
    e.add_arp(
        mix,
        ["D6", "A6"],
        [0.02, 0.15],
        [0.10, 0.20],
        gain=0.52,
        chorus_src="untitled",
    )
    add_buffer(mix, e.render_kick(0.11, gain=0.70), 0.0)
    apply_slapback(mix, delay_s=0.064, gain=0.24)
    return finalize_pcm(mix, fade_out_s=0.018, glue_drive=1.50)


def build_waiting_boss_v5(e: SynthEngine) -> list[int]:
    dur = 0.46
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    e.add_arp(
        mix,
        ["G5", "D6", "F5", "C6", "G6"],
        [0.0, 0.055, 0.155, 0.210, 0.265],
        [0.05, 0.065, 0.05, 0.06, 0.13],
        gain=0.62,
        chorus_src="auto",
    )
    add_buffer(mix, e.render_snare(0.08, gain=0.45), 0.155)
    apply_slapback(mix, delay_s=0.058, gain=0.24)
    return finalize_pcm(mix, fade_out_s=0.016, glue_drive=1.45)


def build_waiting_boss_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["E5", "G5", "B5", "E6", "B5", "G6"],
        step_s=0.058,
        note_dur_s=0.052,
        final_dur_s=0.16,
        chorus_src="wierd2",
        bass_notes=[("E2", 0.0, "bass2")],
        hat_times=[0.058, 0.174, 0.290],
        slap_delay_s=0.055,
    )


# ---------------------------------------------------------------------------
# ack_combo_{1..4} v2 & v3 (8 takes -> 12 total)
# ---------------------------------------------------------------------------

def build_ack_combo_v(e: SynthEngine, combo: int, bank: int) -> list[int]:
    lydian_seqs = {
        1: ["F5", "C6", "G6"],
        2: ["F5", "A5", "C6", "G6"],
        3: ["F5", "A5", "C6", "E6", "G6"],
        4: ["F5", "A5", "C6", "E6", "G6", "B6", "C7"],
    }
    dorian_seqs = {
        1: ["D5", "A5", "E6"],
        2: ["D5", "F5", "A5", "E6"],
        3: ["D5", "F5", "A5", "C6", "E6"],
        4: ["D5", "A5", "E6", "F6", "A6", "C7", "D7"],
    }
    notes = lydian_seqs[combo] if bank == 2 else dorian_seqs[combo]
    step = 0.055 if bank == 2 else 0.050
    b_src = "bass4" if bank == 2 else "bass1"
    b_nt = "F2" if bank == 2 else "D2"
    return _mix_arp_cue(
        e,
        notes=notes,
        step_s=step,
        note_dur_s=0.072,
        final_dur_s=0.14 + 0.02 * combo,
        chorus_src="untitled" if bank == 2 else "auto",
        bass_notes=[(b_nt, 0.0, b_src)] if combo >= 2 else None,
        kick_times=[0.0] if combo >= 3 else None,
        snare_times=[2 * step] if combo >= 4 else None,
        hat_times=[step, 3 * step] if combo >= 2 else None,
        slap_delay_s=0.056,
    )


# ---------------------------------------------------------------------------
# clear_zap v2..v6 (5 new takes -> 6 total)
# ---------------------------------------------------------------------------

def build_clear_zap_v2(e: SynthEngine) -> list[int]:
    dur = 0.25
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    noise = e.render_stepped_noise(
        [2.20, 1.55, 1.05, 0.65],
        0.036,
        [0.52, 0.42, 0.32, 0.20],
        hp_coef=0.60,
    )
    add_buffer(mix, noise, 0.0)
    e.add_arp(mix, ["D5", "D4"], [0.0, 0.055], [0.050, 0.11], gain=0.60, chorus_src="wierd2")
    apply_slapback(mix, delay_s=0.048, gain=0.20)
    return finalize_pcm(mix, fade_out_s=0.016)


def build_clear_zap_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A6", "F6", "D6", "A5", "D5"],
        step_s=0.036,
        note_dur_s=0.048,
        final_dur_s=0.09,
        chorus_src="auto",
        lp_hz=3800.0,
        slap_delay_s=0.045,
        slap_gain=0.18,
    )


def build_clear_zap_v4(e: SynthEngine) -> list[int]:
    dur = 0.22
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    add_buffer(mix, e.render_tom(0.095, gain=0.78, f_start=0.95, f_end=0.35), 0.0)
    snap, _ = e.render_note("wierd1", note_hz("A2"), 0.07, gain=0.45, decay_tau=0.03)
    add_buffer(mix, snap, 0.03)
    e.add_arp(mix, ["E5", "A4"], [0.0, 0.045], [0.04, 0.09], gain=0.48, chorus_src="wierd2")
    return finalize_pcm(mix, fade_out_s=0.014, glue_drive=1.45)


def build_clear_zap_v5(e: SynthEngine) -> list[int]:
    dur = 0.24
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    e.add_arp(
        mix,
        ["C6", "G5", "C5"],
        [0.0, 0.040, 0.085],
        [0.045, 0.050, 0.10],
        gain=0.58,
        chorus_src="untitled",
    )
    sub, _ = e.render_note("bass4", note_hz("C2"), 0.12, gain=0.48, decay_tau=0.06)
    add_buffer(mix, sub, 0.085)
    apply_slapback(mix, delay_s=0.046, gain=0.22)
    return finalize_pcm(mix, fade_out_s=0.015)


def build_clear_zap_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["E6", "B5", "G5", "D5"],
        step_s=0.038,
        note_dur_s=0.048,
        final_dur_s=0.10,
        chorus_src="untitled",
        hat_times=[0.0],
        slap_delay_s=0.045,
        slap_gain=0.20,
    )


# ---------------------------------------------------------------------------
# wispr_launch v2..v6 (5 new takes -> 6 total)
# ---------------------------------------------------------------------------

def build_wispr_launch_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["D5", "A5", "D6"],
        step_s=0.046,
        note_dur_s=0.062,
        final_dur_s=0.12,
        chorus_src="untitled",
        slap_delay_s=0.052,
    )


def build_wispr_launch_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["F5", "C6", "G6"],
        step_s=0.044,
        note_dur_s=0.058,
        final_dur_s=0.12,
        chorus_src="auto",
        hat_times=[0.044],
        slap_delay_s=0.048,
    )


def build_wispr_launch_v4(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["G5", "B5", "D6", "F#6"],
        step_s=0.040,
        note_dur_s=0.054,
        final_dur_s=0.11,
        chorus_src="untitled",
        slap_delay_s=0.050,
    )


def build_wispr_launch_v5(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A5", "E6", "B6"],
        step_s=0.045,
        note_dur_s=0.056,
        final_dur_s=0.12,
        chorus_src="wierd2",
        slap_delay_s=0.052,
    )


def build_wispr_launch_v6(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["C5", "G5", "D6", "E6"],
        step_s=0.042,
        note_dur_s=0.055,
        final_dur_s=0.11,
        chorus_src="auto",
        hat_times=[0.0],
        slap_delay_s=0.048,
    )


# ---------------------------------------------------------------------------
# hover_{1..6} v2 & v3 (12 takes -> 18 total, distinct timbres, ascending slots)
# ---------------------------------------------------------------------------

def build_hover_variant(e: SynthEngine, slot: int, bank: int) -> list[int]:
    pairs_v2 = [
        ("E5", "B5"),
        ("G5", "D6"),
        ("A5", "E6"),
        ("C6", "G6"),
        ("D6", "A6"),
        ("E6", "B6"),
    ]
    pairs_v3 = [
        ("C5", "G5"),
        ("Eb5", "Bb5"),
        ("F5", "C6"),
        ("G5", "D6"),
        ("Bb5", "F6"),
        ("C6", "G6"),
    ]
    n1, n2 = (pairs_v2 if bank == 2 else pairs_v3)[slot - 1]
    dur = 0.046
    mix = [0.0] * int(round(dur * SAMPLE_RATE))

    chorus_src = "untitled" if bank == 2 else "bass1"
    chorus_db = -6.0 if bank == 2 else -8.5
    p1, pm, pd = e.render_twin_note(
        note_hz(n1),
        0.025,
        gain=0.70,
        chorus_db=chorus_db,
        chorus_src=chorus_src,
        attack_s=0.001,
        decay_tau=0.017,
        sustain_floor=0.18,
        release_s=0.005,
    )
    p2, _, _ = e.render_twin_note(
        note_hz(n2),
        0.027,
        gain=0.78,
        chorus_db=chorus_db,
        chorus_src=chorus_src,
        attack_s=0.001,
        decay_tau=0.017,
        sustain_floor=0.16,
        release_s=0.006,
        phase_main=pm,
        phase_det=pd,
    )
    add_buffer(mix, p1, 0.000)
    add_buffer(mix, p2, 0.017)
    relay_rate = (2.3 if bank == 2 else 1.9) + 0.28 * (slot - 1)
    add_buffer(mix, e.render_relay(0.009, gain=0.10, rate=relay_rate), 0.000)
    return finalize_pcm(mix, fade_in_s=0.0008, fade_out_s=0.005)


# ---------------------------------------------------------------------------
# Remaining UI / session cues v2 & v3 (14 takes -> 21 total)
# ---------------------------------------------------------------------------

def build_pane_add_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["E5", "B5", "E6"],
        step_s=0.048,
        note_dur_s=0.068,
        final_dur_s=0.13,
        chorus_src="untitled",
        bass_notes=[("E2", 0.0, "bass4")],
        kick_times=[0.0],
    )


def build_pane_add_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["G5", "D6", "G6", "B6"],
        step_s=0.042,
        note_dur_s=0.060,
        final_dur_s=0.13,
        chorus_src="auto",
        hat_times=[0.042, 0.084],
    )


def build_pane_close_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["E6", "B5", "E5"],
        step_s=0.046,
        note_dur_s=0.058,
        final_dur_s=0.12,
        chorus_src="wierd2",
        lp_hz=3000.0,
    )


def build_pane_close_v3(e: SynthEngine) -> list[int]:
    dur = 0.22
    mix = [0.0] * int(round(dur * SAMPLE_RATE))
    add_buffer(mix, e.render_tom(0.095, gain=0.72, f_start=0.80, f_end=0.34), 0.04)
    e.add_arp(mix, ["A5", "D5"], [0.0, 0.048], [0.05, 0.11], gain=0.58, chorus_src="untitled")
    apply_slapback(mix, delay_s=0.048, gain=0.20)
    return finalize_pcm(mix, fade_out_s=0.015)


def build_balance_snap_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A5", "D6", "A6"],
        step_s=0.036,
        note_dur_s=0.045,
        final_dur_s=0.10,
        chorus_src="auto",
        snare_times=[0.0],
        hat_times=[0.036, 0.072],
        slap_delay_s=0.042,
        glue_drive=1.60,
    )


def build_balance_snap_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["C6", "G5", "C6", "G6"],
        step_s=0.032,
        note_dur_s=0.042,
        final_dur_s=0.095,
        chorus_src="wierd2",
        kick_times=[0.0],
        hat_times=[0.064],
        slap_delay_s=0.044,
    )


def build_popup_open_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["F5", "C6", "G6"],
        step_s=0.040,
        note_dur_s=0.052,
        final_dur_s=0.10,
        chorus_src="untitled",
        slap_delay_s=0.046,
    )


def build_popup_open_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A5", "E6", "B6"],
        step_s=0.038,
        note_dur_s=0.048,
        final_dur_s=0.10,
        chorus_src="auto",
        hat_times=[0.0],
        slap_delay_s=0.045,
    )


def build_popup_close_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["G6", "C6", "F5"],
        step_s=0.040,
        note_dur_s=0.050,
        final_dur_s=0.09,
        chorus_src="untitled",
        lp_hz=3200.0,
        slap_delay_s=0.044,
    )


def build_popup_close_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["B6", "E6", "A5"],
        step_s=0.038,
        note_dur_s=0.046,
        final_dur_s=0.09,
        chorus_src="wierd2",
        lp_hz=2800.0,
        slap_delay_s=0.044,
    )


def build_overdrive_6up_v2(e: SynthEngine) -> list[int]:
    arp_notes = [
        "F5", "C6", "G6", "A6", "G6", "C6",
        "E6", "B6", "A6", "G6", "F6", "C7",
    ]
    step = 0.060
    return _mix_arp_cue(
        e,
        notes=arp_notes,
        step_s=step,
        note_dur_s=0.085,
        final_dur_s=0.24,
        chorus_src="untitled",
        gain=0.58,
        bass_notes=[
            ("F1", 0.0, "bass4"),
            ("C2", 4 * step, "bass1"),
            ("G1", 8 * step, "bass4"),
            ("F2", 11 * step, "bass1"),
        ],
        kick_times=[0.0, 4 * step, 8 * step, 11 * step],
        snare_times=[2 * step, 6 * step, 10 * step],
        hat_times=[i * step for i in range(1, 12, 2)],
        pad_note=("C5", 6 * step, 0.38, 0.16),
        slap_delay_s=0.062,
        slap_gain=0.26,
        glue_drive=1.60,
    )


def build_overdrive_6up_v3(e: SynthEngine) -> list[int]:
    arp_notes = [
        "E5", "B5", "F#6", "G6", "B6", "D7",
        "B6", "G6", "F#6", "D6", "B5", "E6",
    ]
    step = 0.058
    return _mix_arp_cue(
        e,
        notes=arp_notes,
        step_s=step,
        note_dur_s=0.082,
        final_dur_s=0.23,
        chorus_src="auto",
        gain=0.60,
        bass_notes=[
            ("E1", 0.0, "bass4"),
            ("D2", 4 * step, "bass1"),
            ("C2", 8 * step, "bass2"),
            ("E2", 11 * step, "bass4"),
        ],
        kick_times=[0.0, 4 * step, 8 * step],
        snare_times=[2 * step, 6 * step, 10 * step],
        hat_times=[i * step for i in range(1, 12, 2)],
        slap_delay_s=0.058,
        slap_gain=0.25,
        glue_drive=1.60,
    )


def build_boot_fanfare_v2(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["C5", "G5", "D6", "E6", "G6", "B6", "D7"],
        step_s=0.072,
        note_dur_s=0.105,
        final_dur_s=0.28,
        chorus_src="untitled",
        bass_notes=[("C2", 0.0, "bass4"), ("G2", 0.216, "bass1"), ("C2", 0.432, "bass4")],
        kick_times=[0.0, 0.288, 0.432],
        snare_times=[0.144, 0.360],
        pad_note=("G4", 0.14, 0.55, 0.16),
        slap_delay_s=0.068,
        slap_gain=0.27,
        glue_drive=1.55,
    )


def build_boot_fanfare_v3(e: SynthEngine) -> list[int]:
    return _mix_arp_cue(
        e,
        notes=["A4", "E5", "B5", "C6", "E6", "G6", "A6"],
        step_s=0.070,
        note_dur_s=0.10,
        final_dur_s=0.26,
        chorus_src="auto",
        bass_notes=[("A1", 0.0, "bass4"), ("E2", 0.210, "bass4"), ("A1", 0.420, "wierd1")],
        kick_times=[0.0, 0.210, 0.420],
        snare_times=[0.140, 0.350],
        hat_times=[0.070, 0.280, 0.490],
        slap_delay_s=0.064,
        slap_gain=0.26,
        glue_drive=1.55,
    )


VARIANT_BUILDERS: dict[str, Callable[[SynthEngine], list[int]]] = {
    # done_agy (5)
    "done_agy_v2.wav": build_done_agy_v2,
    "done_agy_v3.wav": build_done_agy_v3,
    "done_agy_v4.wav": build_done_agy_v4,
    "done_agy_v5.wav": build_done_agy_v5,
    "done_agy_v6.wav": build_done_agy_v6,
    # done_claude (5)
    "done_claude_v2.wav": build_done_claude_v2,
    "done_claude_v3.wav": build_done_claude_v3,
    "done_claude_v4.wav": build_done_claude_v4,
    "done_claude_v5.wav": build_done_claude_v5,
    "done_claude_v6.wav": build_done_claude_v6,
    # done_codex (5)
    "done_codex_v2.wav": build_done_codex_v2,
    "done_codex_v3.wav": build_done_codex_v3,
    "done_codex_v4.wav": build_done_codex_v4,
    "done_codex_v5.wav": build_done_codex_v5,
    "done_codex_v6.wav": build_done_codex_v6,
    # working_rev (5)
    "working_rev_v2.wav": build_working_rev_v2,
    "working_rev_v3.wav": build_working_rev_v3,
    "working_rev_v4.wav": build_working_rev_v4,
    "working_rev_v5.wav": build_working_rev_v5,
    "working_rev_v6.wav": build_working_rev_v6,
    # waiting_boss (5)
    "waiting_boss_v2.wav": build_waiting_boss_v2,
    "waiting_boss_v3.wav": build_waiting_boss_v3,
    "waiting_boss_v4.wav": build_waiting_boss_v4,
    "waiting_boss_v5.wav": build_waiting_boss_v5,
    "waiting_boss_v6.wav": build_waiting_boss_v6,
    # ack_combo 1..4 (8)
    "ack_combo_1_v2.wav": lambda e: build_ack_combo_v(e, 1, 2),
    "ack_combo_1_v3.wav": lambda e: build_ack_combo_v(e, 1, 3),
    "ack_combo_2_v2.wav": lambda e: build_ack_combo_v(e, 2, 2),
    "ack_combo_2_v3.wav": lambda e: build_ack_combo_v(e, 2, 3),
    "ack_combo_3_v2.wav": lambda e: build_ack_combo_v(e, 3, 2),
    "ack_combo_3_v3.wav": lambda e: build_ack_combo_v(e, 3, 3),
    "ack_combo_4_v2.wav": lambda e: build_ack_combo_v(e, 4, 2),
    "ack_combo_4_v3.wav": lambda e: build_ack_combo_v(e, 4, 3),
    # clear_zap (5)
    "clear_zap_v2.wav": build_clear_zap_v2,
    "clear_zap_v3.wav": build_clear_zap_v3,
    "clear_zap_v4.wav": build_clear_zap_v4,
    "clear_zap_v5.wav": build_clear_zap_v5,
    "clear_zap_v6.wav": build_clear_zap_v6,
    # wispr_launch (5)
    "wispr_launch_v2.wav": build_wispr_launch_v2,
    "wispr_launch_v3.wav": build_wispr_launch_v3,
    "wispr_launch_v4.wav": build_wispr_launch_v4,
    "wispr_launch_v5.wav": build_wispr_launch_v5,
    "wispr_launch_v6.wav": build_wispr_launch_v6,
    # hover 1..6 (12)
    "hover_1_v2.wav": lambda e: build_hover_variant(e, 1, 2),
    "hover_1_v3.wav": lambda e: build_hover_variant(e, 1, 3),
    "hover_2_v2.wav": lambda e: build_hover_variant(e, 2, 2),
    "hover_2_v3.wav": lambda e: build_hover_variant(e, 2, 3),
    "hover_3_v2.wav": lambda e: build_hover_variant(e, 3, 2),
    "hover_3_v3.wav": lambda e: build_hover_variant(e, 3, 3),
    "hover_4_v2.wav": lambda e: build_hover_variant(e, 4, 2),
    "hover_4_v3.wav": lambda e: build_hover_variant(e, 4, 3),
    "hover_5_v2.wav": lambda e: build_hover_variant(e, 5, 2),
    "hover_5_v3.wav": lambda e: build_hover_variant(e, 5, 3),
    "hover_6_v2.wav": lambda e: build_hover_variant(e, 6, 2),
    "hover_6_v3.wav": lambda e: build_hover_variant(e, 6, 3),
    # remaining UI/session cues (14)
    "pane_add_v2.wav": build_pane_add_v2,
    "pane_add_v3.wav": build_pane_add_v3,
    "pane_close_v2.wav": build_pane_close_v2,
    "pane_close_v3.wav": build_pane_close_v3,
    "balance_snap_v2.wav": build_balance_snap_v2,
    "balance_snap_v3.wav": build_balance_snap_v3,
    "popup_open_v2.wav": build_popup_open_v2,
    "popup_open_v3.wav": build_popup_open_v3,
    "popup_close_v2.wav": build_popup_close_v2,
    "popup_close_v3.wav": build_popup_close_v3,
    "overdrive_6up_v2.wav": build_overdrive_6up_v2,
    "overdrive_6up_v3.wav": build_overdrive_6up_v3,
    "boot_fanfare_v2.wav": build_boot_fanfare_v2,
    "boot_fanfare_v3.wav": build_boot_fanfare_v3,
}


def verify_variants(rendered: dict[str, list[int]]) -> None:
    if len(rendered) != 69:
        raise RuntimeError(f"Expected 69 variants, got {len(rendered)}")
    for name, pcm in rendered.items():
        if pcm[0] != 0 or pcm[-1] != 0:
            raise RuntimeError(f"{name} must start and end at 0")
        pk = max(abs(x) for x in pcm)
        dbfs = 20.0 * math.log10(pk / 32768.0)
        if not (-3.5 <= dbfs <= -2.5):
            raise RuntimeError(f"{name} peak {dbfs:.2f} dBFS outside [-3.5, -2.5]")


def build_all_variants(
    source_dir: Path, output_dir: Path, *, dry_run: bool = False
) -> dict[str, int]:
    samples = load_sf2_samples(source_dir)
    engine = SynthEngine(samples)

    rendered: dict[str, list[int]] = {}
    sizes: dict[str, int] = {}

    for filename, builder in VARIANT_BUILDERS.items():
        pcm = builder(engine)
        rendered[filename] = pcm
        if dry_run:
            sizes[filename] = 44 + len(pcm) * 2
        else:
            sizes[filename] = write_wav_pcm16(output_dir / filename, pcm)

    verify_variants(rendered)
    return sizes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build 69 varied Synthworld Atari SF2 WAV cues for panemog."
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=Path(os.environ.get("ATARI_SF2_DIR", str(DEFAULT_SOURCE_DIR))),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_VARIANTS_DIR,
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    sizes = build_all_variants(args.source_dir, args.output_dir, dry_run=args.dry_run)
    total = sum(sizes.values())
    print(f"Generated {len(sizes)} variant WAVs -> {total} B ({total / 1024:.2f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
