#!/usr/bin/env python3
"""Build 2 seamless Synthworld / Atari SF2 ambient vibe loops for panemog.

Synthesizes strictly from Josh's raw Atari SF2 WAV assets at 22050 Hz mono
16-bit PCM using exact measured bases, 64-sample loop crossfades, DC offset
removal, Lanczos-3 resampling, and periodic wraparound tail mixing so each loop
repeats seamlessly with zero click (`samples[0] == samples[-1] == 0`).

Zero third-party dependencies (Python 3.11+ standard library only).
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import build_atari_sfx as sfx_build  # noqa: E402
from build_atari_sfx import (  # noqa: E402
    DEFAULT_SOURCE_DIR,
    SAMPLE_RATE,
    SynthEngine,
    analog_glue,
    cents_ratio,
    db_to_gain,
    load_sf2_samples,
    lowpass_1pole,
    note_hz,
    write_wav_pcm16,
)

DEFAULT_OUTPUT_DIR = (
    Path(__file__).resolve().parent.parent / "src" / "panemog" / "assets" / "vibe"
)

CHILL_PEAK_DBFS = -10.0
HYPER_PEAK_DBFS = -8.0


def add_buffer_wrap(
    dst: list[float],
    src: list[float],
    start_s: float,
    gain: float = 1.0,
) -> None:
    """Mix `src` into `dst` periodically, wrapping overhang back into the loop start."""
    n_dst = len(dst)
    if n_dst == 0 or not src:
        return
    start_idx = int(round(start_s * SAMPLE_RATE))
    for i, val in enumerate(src):
        dst[(start_idx + i) % n_dst] += val * gain


def apply_delay_taps_wrap(
    buf: list[float],
    taps: list[tuple[float, float]],
) -> None:
    """Apply periodic delay taps `(delay_s, gain)` wrapping seamlessly across loop end."""
    n = len(buf)
    if n == 0 or not taps:
        return
    dry = list(buf)
    for delay_s, gain in taps:
        delay_n = int(round(delay_s * SAMPLE_RATE))
        if delay_n <= 0 or gain == 0.0:
            continue
        for i, val in enumerate(dry):
            buf[(i + delay_n) % n] += val * gain


def finalize_loop_pcm(
    buf: list[float],
    *,
    target_peak_dbfs: float,
    glue_drive: float | None = None,
    edge_fade_s: float = 0.003,
) -> list[int]:
    """Strip DC, apply periodic boundary micro-taper, and normalize to `target_peak_dbfs`."""
    if len(buf) < 16:
        raise ValueError("Loop buffer too short")

    out = analog_glue(buf, drive=glue_drive) if glue_drive else list(buf)

    # Remove any residual DC offset before boundary shaping so silence/edges sit at 0.
    mean = sum(out) / len(out)
    if mean != 0.0:
        out = [x - mean for x in out]

    # Smooth raised-cosine edge taper ensures samples[0] == samples[-1] == 0 with low slope.
    xf = min(len(out) // 16, max(4, int(round(edge_fade_s * SAMPLE_RATE))))
    for i in range(xf):
        w = 0.5 * (1.0 - math.cos(math.pi * i / xf))
        out[i] *= w
        out[len(out) - 1 - i] *= w

    peak = max(abs(x) for x in out)
    if peak <= 0.0:
        raise ValueError("Synthesized vibe loop buffer is silent")

    target_amp = 32768.0 * db_to_gain(target_peak_dbfs)
    scale = target_amp / peak
    pcm = [max(-32767, min(32767, int(round(x * scale)))) for x in out]
    pcm[0] = 0
    pcm[-1] = 0
    return pcm


def build_vibe_chill(e: SynthEngine) -> list[int]:
    """Build `vibe_chill.wav`: 8.0s @ 105 BPM (14 beats), D-Dorian hypnotic Synthworld loop."""
    bpm = 105.0
    beats = 14
    beat_s = 60.0 / bpm
    n_samples = int(round(beats * beat_s * SAMPLE_RATE))  # 176,400 frames = 8.000s
    mix = [0.0] * n_samples

    # 1. Hypnotic whisper-soft 04_Bass4L D1 sub pulse (two 7-beat tides)
    sub_beats = [0.0, 2.0, 4.0, 5.5, 7.0, 9.0, 11.0, 12.5]
    sub_durs = [1.75, 1.75, 1.35, 1.35, 1.75, 1.75, 1.35, 1.35]
    sub_phase = 0.0
    for b_onset, b_dur in zip(sub_beats, sub_durs):
        sub_buf, sub_phase = e.render_note(
            "bass4",
            note_hz("D1"),
            b_dur * beat_s,
            gain=0.56,
            attack_s=0.022,
            decay_tau=0.36,
            sustain_floor=0.22,
            release_s=0.090,
            lp_hz=220.0,
            phase0=sub_phase,
        )
        add_buffer_wrap(mix, sub_buf, b_onset * beat_s)

    # 2. Warm dark 09_Untitled pad shimmer (low-passed softly to stay under TTS/voice)
    pad_chords = [
        (0.15, 4.30, [("D3", 0.0, 0.12), ("A3", 4.0, 0.09), ("C4", -3.0, 0.06), ("E4", 5.0, 0.07)]),
        (4.15, 4.30, [("F3", 2.0, 0.11), ("C4", -4.0, 0.08), ("E4", 4.0, 0.06), ("A4", -2.0, 0.05)]),
    ]
    for onset_s, dur_s, voices in pad_chords:
        p0 = 41.0
        for nt, det_c, gain in voices:
            pad_buf, p0 = e.render_note(
                "untitled",
                note_hz(nt) * cents_ratio(det_c),
                dur_s,
                gain=gain,
                attack_s=0.65,
                decay_tau=1.80,
                sustain_floor=0.45,
                release_s=0.80,
                lp_hz=1200.0,
                phase0=p0,
            )
            add_buffer_wrap(mix, pad_buf, onset_s)

    # Gentle high air shimmer on E5 in the second half
    shimmer, _ = e.render_note(
        "untitled",
        note_hz("E5") * cents_ratio(6.0),
        3.20,
        gain=0.028,
        attack_s=0.80,
        decay_tau=1.40,
        sustain_floor=0.30,
        release_s=0.90,
        lp_hz=1750.0,
    )
    add_buffer_wrap(mix, shimmer, 4.40)

    # 3. Sparse glassy D-Dorian arpeggio motif (D4-A4-E5-F5) with periodic echo taps
    arp_bus = [0.0] * n_samples
    motif_phrases = [
        ([1.0, 2.0, 3.0, 4.0], ["D4", "A4", "E5", "F5"], 0.30),
        ([8.0, 9.0, 10.0, 11.5], ["D4", "A4", "E5", "F5"], 0.25),
    ]
    pm = 0.0
    pd = 173.0
    for beat_list, notes, gain in motif_phrases:
        for idx, (b_onset, nt) in enumerate(zip(beat_list, notes)):
            dur_s = 0.42 if idx < 3 else 0.56
            note_buf, pm, pd = e.render_twin_note(
                note_hz(nt),
                dur_s,
                gain=gain,
                detune_cents=6.0,
                chorus_db=-9.0,
                chorus_src="untitled",
                attack_s=0.008,
                decay_tau=0.18 if idx < 3 else 0.24,
                sustain_floor=0.06,
                release_s=0.065,
                lp_hz=2350.0,
                phase_main=pm,
                phase_det=pd,
            )
            add_buffer_wrap(arp_bus, note_buf, b_onset * beat_s)

    apply_delay_taps_wrap(
        arp_bus,
        [
            (0.064, 0.22),
            (beat_s * 0.75, 0.16),
            (beat_s * 1.50, 0.09),
        ],
    )
    add_buffer_wrap(mix, arp_bus, 0.0)

    return finalize_loop_pcm(
        mix,
        target_peak_dbfs=CHILL_PEAK_DBFS,
        glue_drive=1.20,
        edge_fade_s=0.003,
    )


def build_vibe_hyper(e: SynthEngine) -> list[int]:
    """Build `vibe_hyper.wav`: ~3.81s @ 126 BPM (2 bars, 32 sixteenths), driving Dm9 Synthworld loop."""
    step_samples = 2625  # exact 16th-note step at 22050 Hz -> 126.0 BPM
    n_steps = 32
    n_samples = step_samples * n_steps  # 84,000 frames = 3.8095s (~168 KB)
    step_s = step_samples / SAMPLE_RATE
    mix = [0.0] * n_samples

    # 1. Rolling 16th 01_Bass1L + 04_Bass4L octave bassline (Dm -> F -> G -> C -> Am -> Dm -> C/A)
    bass_seq = [
        "D1", "D2", "D1", "D2", "D1", "D2", "D1", "D2",
        "F1", "F2", "F1", "F2", "G1", "G2", "G1", "G2",
        "C1", "C2", "C1", "C2", "A1", "A2", "A1", "A2",
        "D1", "D2", "D1", "D2", "C1", "C2", "A1", "A2",
    ]
    p_b4 = 0.0
    p_b1 = 67.0
    for idx, nt in enumerate(bass_seq):
        onset_s = idx * step_s
        sub_buf, p_b4 = e.render_note(
            "bass4",
            note_hz(nt),
            step_s * 0.92,
            gain=0.52 if (idx % 2 == 0) else 0.44,
            attack_s=0.003,
            decay_tau=0.078,
            sustain_floor=0.22,
            release_s=0.014,
            lp_hz=440.0,
            phase0=p_b4,
        )
        add_buffer_wrap(mix, sub_buf, onset_s)

        upper_nt = nt[0] + str(max(2, int(nt[1])))
        grit_buf, p_b1 = e.render_note(
            "bass1",
            note_hz(upper_nt),
            step_s * 0.86,
            gain=0.32 if (idx % 2 == 1) else 0.24,
            attack_s=0.003,
            decay_tau=0.065,
            sustain_floor=0.18,
            release_s=0.014,
            lp_hz=1500.0,
            phase0=p_b1,
        )
        add_buffer_wrap(mix, grit_buf, onset_s)

    # 2. Twin-detuned 06_Sq2L + 08_Wierd2L driving Dm9 arpeggio sequence
    arp_seq = [
        "D4", "A4", "E5", "F5", "D5", "A4", "E5", "A5",
        "F4", "C5", "G5", "A5", "G4", "D5", "A5", "D5",
        "C5", "G5", "D5", "E5", "A4", "E5", "B4", "C5",
        "D4", "A4", "E5", "F5", "C5", "A4", "E5", "C5",
    ]
    arp_bus = [0.0] * n_samples
    pm = 0.0
    pd = 173.0
    for idx, nt in enumerate(arp_seq):
        accent = 0.42 if (idx % 4 == 0) else (0.36 if (idx % 2 == 0) else 0.30)
        arp_buf, pm, pd = e.render_twin_note(
            note_hz(nt),
            step_s * 0.96,
            gain=accent,
            detune_cents=7.0,
            chorus_db=-7.0,
            chorus_src="wierd2",
            attack_s=0.0025,
            decay_tau=0.068,
            sustain_floor=0.18,
            release_s=0.015,
            lp_hz=3300.0,
            phase_main=pm,
            phase_det=pd,
        )
        add_buffer_wrap(arp_bus, arp_buf, idx * step_s)

    apply_delay_taps_wrap(arp_bus, [(0.059, 0.24)])
    add_buffer_wrap(mix, arp_bus, 0.0)

    # 3. Subtle 12_d-1R + 05_Noise1L soft analog pulse groove
    kick = lowpass_1pole(e.render_kick(0.130, gain=0.58), 440.0)
    snare = lowpass_1pole(e.render_snare(0.088, gain=0.35), 3800.0)
    hat = e.render_hat(0.024, gain=0.15, rate=2.85)
    shaker = e.render_stepped_noise([1.35], step_s * 0.42, [0.06], hp_coef=0.78)

    for idx in range(n_steps):
        onset_s = idx * step_s
        if idx % 4 == 0:
            add_buffer_wrap(mix, kick, onset_s)
        if idx % 8 == 4:
            add_buffer_wrap(mix, snare, onset_s)
        if idx % 4 == 2:
            add_buffer_wrap(mix, hat, onset_s)
        elif idx % 2 == 1:
            add_buffer_wrap(mix, shaker, onset_s)

    return finalize_loop_pcm(
        mix,
        target_peak_dbfs=HYPER_PEAK_DBFS,
        glue_drive=1.65,
        edge_fade_s=0.003,
    )


LOOP_BUILDERS = {
    "vibe_chill.wav": build_vibe_chill,
    "vibe_hyper.wav": build_vibe_hyper,
}


def verify_vibe_outputs(rendered: dict[str, list[int]], sizes: dict[str, int]) -> None:
    """Validate sample format boundaries, peak headroom, DC neutrality, and file sizes."""
    expected_peaks = {
        "vibe_chill.wav": (-11.0, -9.0),
        "vibe_hyper.wav": (-9.0, -7.0),
    }
    expected_sizes = {
        "vibe_chill.wav": (300 * 1024, 390 * 1024),
        "vibe_hyper.wav": (140 * 1024, 210 * 1024),
    }

    for name, pcm in rendered.items():
        if not pcm:
            raise RuntimeError(f"{name} is empty")
        if pcm[0] != 0 or pcm[-1] != 0:
            raise RuntimeError(f"{name} must start and end at 0")
        if abs(pcm[1] - pcm[0]) > 250 or abs(pcm[-1] - pcm[-2]) > 250:
            raise RuntimeError(f"{name} boundary slope too steep for seamless wrap")
        mean = sum(pcm) / len(pcm)
        if abs(mean) > 25.0:
            raise RuntimeError(f"{name} DC offset too high: {mean:.2f}")

        pk = max(abs(x) for x in pcm)
        dbfs = 20.0 * math.log10(pk / 32768.0)
        lo_db, hi_db = expected_peaks[name]
        if not (lo_db <= dbfs <= hi_db):
            raise RuntimeError(f"{name} peak {dbfs:.2f} dBFS outside [{lo_db}, {hi_db}]")

        sz = sizes[name]
        lo_sz, hi_sz = expected_sizes[name]
        if not (lo_sz <= sz <= hi_sz):
            raise RuntimeError(f"{name} size {sz} B outside [{lo_sz}, {hi_sz}]")


def build_vibe_loops(
    source_dir: Path,
    output_dir: Path,
    *,
    dry_run: bool = False,
) -> dict[str, int]:
    """Synthesize both seamless Synthworld vibe WAV loops and verify outputs."""
    samples = load_sf2_samples(source_dir)
    engine = SynthEngine(samples)

    rendered: dict[str, list[int]] = {}
    sizes: dict[str, int] = {}

    for filename, builder in LOOP_BUILDERS.items():
        pcm = builder(engine)
        rendered[filename] = pcm
        if dry_run:
            sizes[filename] = 44 + len(pcm) * 2
        else:
            sizes[filename] = write_wav_pcm16(output_dir / filename, pcm)

    verify_vibe_outputs(rendered, sizes)
    return sizes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build 2 seamless Synthworld Atari SF2 vibe loops for panemog."
    )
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
        help="Destination directory for synthesized vibe WAV loops.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Synthesize and verify without writing files.",
    )
    args = parser.parse_args(argv)

    sizes = build_vibe_loops(args.source_dir, args.output_dir, dry_run=args.dry_run)
    for name in sorted(sizes):
        sz = sizes[name]
        dur_s = (sz - 44) / (SAMPLE_RATE * 2)
        print(f"  {name:18s} {sz:7d} B  ({dur_s:.3f}s, {sz / 1024:.1f} KiB)")
    total = sum(sizes.values())
    print(f"Generated {len(sizes)} vibe loops -> {total} B ({total / 1024:.2f} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
