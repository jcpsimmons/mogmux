"""Tests for Synthworld ambient vibe WAV loops and `panemog.vibe` loop controller."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import math
import os
from pathlib import Path
import signal
import struct
import sys
import tempfile
import unittest
from unittest import mock
import wave

from panemog import vibe
from panemog.vibe import (
    DEFAULT_VIBE_THRESHOLD,
    DEFAULT_VIBE_VOLUME,
    VIBE_DIR,
    cmd__vibe,
    cmd_vibe,
    configure_hidden_vibe_parser,
    configure_vibe_parser,
    count_working_panes,
    ensure_vibe_daemon,
    is_playback_suppressed,
    is_sound_suppressed,
    is_vibe_running,
    load_vibe_state,
    resolve_vibe_path,
    resolve_vibe_threshold,
    resolve_vibe_volume,
    run_vibe_daemon,
    save_vibe_state,
    select_vibe_track,
    stop_vibe_daemon,
    vibe_lock_path,
)


def _clean_sound_env(state_dir_path: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PANEMOG_SOUND", "PANEMOG_VIBE", "PANEMOG_NO_VIBE_DAEMON")
    }
    env["PANEMOG_STATE_DIR"] = state_dir_path
    return env


class VibeAssetsTests(unittest.TestCase):
    def test_vibe_wav_assets_valid_format_size_level_and_seamless_boundary(self) -> None:
        self.assertTrue(VIBE_DIR.is_dir(), f"Missing vibe dir: {VIBE_DIR}")
        actual = sorted(p.name for p in VIBE_DIR.glob("*.wav"))
        self.assertEqual(actual, ["vibe_chill.wav", "vibe_hyper.wav"])

        specs = {
            "vibe_chill.wav": {
                "dur_range": (7.0, 9.0),
                "size_range": (300 * 1024, 390 * 1024),
                "peak_range": (-11.5, -8.5),
            },
            "vibe_hyper.wav": {
                "dur_range": (3.3, 4.5),
                "size_range": (140 * 1024, 210 * 1024),
                "peak_range": (-9.5, -6.5),
            },
        }

        for name, expected in specs.items():
            path = VIBE_DIR / name
            raw = path.read_bytes()
            self.assertEqual(raw[:4], b"RIFF", f"{name} missing RIFF")
            self.assertEqual(raw[8:12], b"WAVE", f"{name} missing WAVE")
            sz = len(raw)
            lo_sz, hi_sz = expected["size_range"]
            self.assertGreaterEqual(sz, lo_sz, f"{name} too small: {sz} B")
            self.assertLessEqual(sz, hi_sz, f"{name} too large: {sz} B")

            with wave.open(str(path), "rb") as w:
                self.assertEqual(w.getnchannels(), 1, f"{name} must be mono")
                self.assertEqual(w.getsampwidth(), 2, f"{name} must be 16-bit PCM")
                self.assertEqual(w.getframerate(), 22050, f"{name} must be 22050 Hz")
                self.assertEqual(w.getcomptype(), "NONE", f"{name} must be uncompressed PCM")
                nf = w.getnframes()
                self.assertGreater(nf, 0, f"{name} is empty")
                dur_s = nf / 22050.0
                lo_d, hi_d = expected["dur_range"]
                self.assertGreaterEqual(dur_s, lo_d, f"{name} duration too short: {dur_s:.3f}s")
                self.assertLessEqual(dur_s, hi_d, f"{name} duration too long: {dur_s:.3f}s")
                samples = struct.unpack(f"<{nf}h", w.readframes(nf))

            peak = max(abs(x) for x in samples)
            peak_dbfs = 20.0 * math.log10(peak / 32768.0)
            lo_p, hi_p = expected["peak_range"]
            self.assertGreaterEqual(peak_dbfs, lo_p, f"{name} peak too low: {peak_dbfs:.2f}")
            self.assertLessEqual(peak_dbfs, hi_p, f"{name} peak too hot: {peak_dbfs:.2f}")

            mean = sum(samples) / len(samples)
            self.assertLess(abs(mean), 25.0, f"{name} DC bias too high: {mean:.2f}")

            # Seamless wraparound boundary invariants
            self.assertEqual(samples[0], 0, f"{name} must start at 0")
            self.assertEqual(samples[-1], 0, f"{name} must end at 0")
            self.assertEqual(abs(samples[0] - samples[-1]), 0)
            self.assertLess(abs(samples[1] - samples[0]), 250, f"{name} start slope too steep")
            self.assertLess(abs(samples[-1] - samples[-2]), 250, f"{name} end slope too steep")

    def test_build_script_periodic_helpers(self) -> None:
        scripts_dir = str(Path(__file__).resolve().parent.parent / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import build_vibe_loops as bvl

        dst = [0.0] * 10
        bvl.add_buffer_wrap(dst, [1.0, 2.0, 3.0, 4.0], 8.0 / bvl.SAMPLE_RATE, gain=0.5)
        self.assertEqual(dst[8], 0.5)
        self.assertEqual(dst[9], 1.0)
        self.assertEqual(dst[0], 1.5)
        self.assertEqual(dst[1], 2.0)

        tap_buf = [0.0] * 10
        tap_buf[8] = 1.0
        bvl.apply_delay_taps_wrap(tap_buf, [(4.0 / bvl.SAMPLE_RATE, 0.25)])
        self.assertAlmostEqual(tap_buf[2], 0.25)

        pcm = bvl.finalize_loop_pcm([0.2 + 0.5 * math.sin(i * 0.1) for i in range(400)], target_peak_dbfs=-10.0)
        self.assertEqual(pcm[0], 0)
        self.assertEqual(pcm[-1], 0)
        pk_db = 20.0 * math.log10(max(abs(x) for x in pcm) / 32768.0)
        self.assertAlmostEqual(pk_db, -10.0, delta=0.2)

        # Verify build_vibe_loops dry-run orchestrator with synthetic SF2 waveforms
        fake_samples = {}
        for key, spec in bvl.sfx_build.SAMPLE_SPECS.items():
            sr = 44100
            n = 2048
            hz = spec.base_hz or 220.0
            buf = tuple(0.4 * math.sin(2.0 * math.pi * hz * i / sr) for i in range(n))
            fake_samples[key] = bvl.sfx_build.LoadedSample(
                name=key,
                samples=buf,
                base_hz=spec.base_hz,
                is_looped=spec.loop_range is not None,
                src_sr=sr,
            )
        with mock.patch.object(bvl, "load_sf2_samples", return_value=fake_samples):
            sizes = bvl.build_vibe_loops(Path("/unused"), Path("/unused"), dry_run=True)
        self.assertEqual(sorted(sizes.keys()), ["vibe_chill.wav", "vibe_hyper.wav"])


class SelectVibeTrackAndConfigTests(unittest.TestCase):
    def test_select_vibe_track_thresholds_and_pins(self) -> None:
        for count in (0, 1, 2, 3):
            self.assertEqual(select_vibe_track(count), "chill")
        for count in (4, 5, 6, 12):
            self.assertEqual(select_vibe_track(count), "hyper")

        # Configurable threshold
        self.assertEqual(select_vibe_track(1, threshold=2), "chill")
        self.assertEqual(select_vibe_track(2, threshold=2), "hyper")
        self.assertEqual(select_vibe_track(5, threshold=6), "chill")
        self.assertEqual(select_vibe_track(6, threshold=6), "hyper")

        # Mode pinning overrides pane counts
        self.assertEqual(select_vibe_track(10, mode="chill", threshold=4), "chill")
        self.assertEqual(select_vibe_track(0, mode="hyper", threshold=4), "hyper")
        self.assertEqual(select_vibe_track(4, mode="on", threshold=4), "hyper")
        self.assertEqual(select_vibe_track(-3, mode="auto", threshold=0), "chill")

    def test_volume_threshold_and_path_resolution(self) -> None:
        self.assertAlmostEqual(resolve_vibe_volume(None), DEFAULT_VIBE_VOLUME)
        self.assertAlmostEqual(resolve_vibe_volume({"retro": {"vibe_volume": 0.35}}), 0.35)
        self.assertAlmostEqual(resolve_vibe_volume({"retro": {"vibe_volume": 5.0}}), 2.0)
        self.assertAlmostEqual(resolve_vibe_volume({"retro": {"vibe_volume": -1.0}}), 0.0)
        self.assertAlmostEqual(
            resolve_vibe_volume({"retro": {"vibe_volume": 0.35}}, override=0.15),
            0.15,
        )
        self.assertAlmostEqual(resolve_vibe_volume({"retro": {"vibe_volume": True}}), 0.20)

        self.assertEqual(resolve_vibe_threshold(None), DEFAULT_VIBE_THRESHOLD)
        self.assertEqual(resolve_vibe_threshold({"retro": {"vibe_threshold": 3}}), 3)
        self.assertEqual(resolve_vibe_threshold({"retro": {"vibe_hyper_threshold": 5}}), 5)
        self.assertEqual(resolve_vibe_threshold({"retro": {"vibe_threshold": 0}}), 1)
        self.assertEqual(resolve_vibe_threshold({"retro": {"vibe_threshold": 3}}, override=2), 2)

        self.assertEqual(resolve_vibe_path("chill").name, "vibe_chill.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_vibe_path("hyper").name, "vibe_hyper.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_vibe_path("vibe_chill.wav").name, "vibe_chill.wav")  # type: ignore[union-attr]
        self.assertIsNone(resolve_vibe_path("../vibe_chill"))
        self.assertIsNone(resolve_vibe_path("unknown"))
        self.assertIsNone(resolve_vibe_path(""))


class SuppressionAndDndTests(unittest.TestCase):
    def test_env_and_dnd_suppression(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, _clean_sound_env(tmp), clear=True),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
            ):
                self.assertFalse(is_sound_suppressed())
                self.assertEqual(is_playback_suppressed({}), (False, None))

                with mock.patch.dict(os.environ, {"PANEMOG_SOUND": "0"}, clear=False):
                    self.assertTrue(is_sound_suppressed())
                    self.assertEqual(is_playback_suppressed({}), (True, "env"))
                    self.assertFalse(ensure_vibe_daemon("panemog"))

                with mock.patch("panemog.alerts.is_dnd_active", return_value=True):
                    self.assertEqual(is_playback_suppressed({"sound": {"respect_dnd": True}}), (True, "dnd"))
                    self.assertEqual(is_playback_suppressed({}), (True, "dnd"))
                    self.assertEqual(is_playback_suppressed({"sound": {"respect_dnd": False}}), (False, None))

                with mock.patch("panemog.vibe.is_dnd_active", return_value=True):
                    self.assertEqual(is_playback_suppressed({"sound": {"respect_dnd": True}}), (True, "dnd"))


class VibeDaemonTests(unittest.TestCase):
    def test_ensure_daemon_and_auto_swell_switching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.vibe.subprocess.Popen") as mock_popen,
            ):
                self.assertTrue(ensure_vibe_daemon("panemog"))
                mock_popen.assert_called_once()
                cmd = mock_popen.call_args.args[0]
                self.assertEqual(cmd[-2:], ["_vibe", "panemog"])

            # Working pane count transitions 2 -> 4 switch chill -> hyper seamlessly
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.vibe.count_working_panes", side_effect=[2, 4]),
                mock.patch("panemog.vibe.list_sessions", return_value=[]),
            ):
                fake_procs = []
                for idx in range(2):
                    proc = mock.MagicMock()
                    proc.pid = 5000 + idx
                    proc.poll.return_value = 0
                    fake_procs.append(proc)

                with mock.patch("panemog.vibe.subprocess.Popen", side_effect=fake_procs) as mock_popen:
                    rc = run_vibe_daemon(
                        "panemog",
                        cfg={"retro": {"vibe_volume": 0.25, "vibe_threshold": 4}, "sound": {"respect_dnd": True}},
                        max_iterations=2,
                        sleep_fn=lambda _s: None,
                    )

                self.assertEqual(rc, 0)
                self.assertEqual(mock_popen.call_count, 2)
                first_cmd = mock_popen.call_args_list[0].args[0]
                second_cmd = mock_popen.call_args_list[1].args[0]
                self.assertEqual(first_cmd, ["/usr/bin/afplay", "-v", "0.25", str(VIBE_DIR / "vibe_chill.wav")])
                self.assertEqual(second_cmd, ["/usr/bin/afplay", "-v", "0.25", str(VIBE_DIR / "vibe_hyper.wav")])

                # Lock released and PIDs cleared on exit
                self.assertFalse(is_vibe_running("panemog"))
                st = load_vibe_state("panemog")
                self.assertIsNone(st["daemon_pid"])
                self.assertIsNone(st["child_pid"])

    def test_linux_fallback_and_dnd_pause_and_mode_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            # DND blocks spawning player at all
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "linux"),
                mock.patch(
                    "panemog.vibe.shutil.which",
                    side_effect=lambda b: "/usr/bin/paplay" if b == "paplay" else None,
                ),
                mock.patch("panemog.alerts.is_dnd_active", return_value=True),
                mock.patch("panemog.vibe.subprocess.Popen") as mock_popen,
            ):
                rc = run_vibe_daemon(
                    "panemog",
                    cfg={"sound": {"respect_dnd": True}},
                    max_iterations=1,
                    sleep_fn=lambda _s: None,
                )
                self.assertEqual(rc, 0)
                mock_popen.assert_not_called()

            # Linux paplay command + explicit mode change mid-loop triggers switch
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "linux"),
                mock.patch(
                    "panemog.vibe.shutil.which",
                    side_effect=lambda b: "/usr/bin/paplay" if b == "paplay" else None,
                ),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.vibe.count_working_panes", return_value=1),
                mock.patch("panemog.vibe.list_sessions", return_value=[]),
            ):
                save_vibe_state("panemog", {"enabled": True, "mode": "auto"})
                proc1 = mock.MagicMock()
                proc1.pid = 7001
                poll_calls = {"n": 0}

                def _poll1() -> int | None:
                    poll_calls["n"] += 1
                    if poll_calls["n"] == 3:
                        # Simulate user running `mog vibe hyper` mid-playback
                        save_vibe_state("panemog", {"enabled": True, "mode": "hyper"})
                    return None if poll_calls["n"] < 20 else 0

                proc1.poll.side_effect = _poll1

                proc2 = mock.MagicMock()
                proc2.pid = 7002
                proc2.poll.return_value = 0

                with mock.patch("panemog.vibe.subprocess.Popen", side_effect=[proc1, proc2]) as mock_popen:
                    rc = run_vibe_daemon(
                        "panemog",
                        cfg={"retro": {"vibe_volume": 0.20}},
                        check_interval=0.2,
                        poll_step=0.05,
                        max_iterations=2,
                        sleep_fn=lambda _s: None,
                    )

                self.assertEqual(rc, 0)
                proc1.terminate.assert_called()
                self.assertEqual(mock_popen.call_count, 2)
                self.assertEqual(
                    mock_popen.call_args_list[0].args[0],
                    ["/usr/bin/paplay", "--volume=13107", str(VIBE_DIR / "vibe_chill.wav")],
                )
                self.assertEqual(
                    mock_popen.call_args_list[1].args[0],
                    ["/usr/bin/paplay", "--volume=13107", str(VIBE_DIR / "vibe_hyper.wav")],
                )

    def test_stop_vibe_daemon_kills_both_daemon_and_child_pid_on_sigterm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            with mock.patch.dict(os.environ, env, clear=True):
                save_vibe_state(
                    "panemog",
                    {
                        "enabled": True,
                        "mode": "auto",
                        "track": "chill",
                        "daemon_pid": 41111,
                        "child_pid": 42222,
                    },
                )
                lock_p = vibe_lock_path("panemog")
                lock_p.parent.mkdir(parents=True, exist_ok=True)
                lock_p.write_text("41111\n42222\n", encoding="utf-8")

                probe_states = [(True, 41111, 42222), (False, None, None)]
                with (
                    mock.patch("panemog.vibe._probe_vibe_lock", side_effect=probe_states),
                    mock.patch("panemog.vibe.os.kill") as mock_kill,
                ):
                    stopped = stop_vibe_daemon("panemog", wait_timeout=0.1)

                self.assertTrue(stopped)
                mock_kill.assert_any_call(42222, signal.SIGTERM)
                mock_kill.assert_any_call(41111, signal.SIGTERM)
                st = load_vibe_state("panemog")
                self.assertFalse(st["enabled"])
                self.assertEqual(st["mode"], "off")
                self.assertIsNone(st["daemon_pid"])
                self.assertIsNone(st["child_pid"])

    def test_real_lock_file_detection_and_pane_counting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            with mock.patch.dict(os.environ, env, clear=True):
                # Write sample pane states and verify working count
                panes_dir = Path(tmp) / "panes" / "panemog"
                panes_dir.mkdir(parents=True, exist_ok=True)
                for idx, status in enumerate(("working", "working", "idle", "waiting", "working", "working")):
                    (panes_dir / f"p{idx}.json").write_text(
                        json.dumps({"pane_id": str(idx), "status": status}),
                        encoding="utf-8",
                    )
                self.assertEqual(count_working_panes("panemog"), 4)

                # Held lock reports running=True; unlocked reports False
                lock_p = vibe_lock_path("panemog")
                lock_p.parent.mkdir(parents=True, exist_ok=True)
                lock_p.write_text("99999\n88888\n", encoding="utf-8")

                # Parse both 2-line and JSON lock contents
                self.assertEqual(vibe._parse_lock_text("99999\n88888\n"), (99999, 88888))
                self.assertEqual(vibe._parse_lock_text('{"pid": 123, "child_pid": 456}'), (123, 456))

                with mock.patch("panemog.vibe.fcntl.flock", side_effect=BlockingIOError("locked")):
                    running, dpid, cpid = vibe._probe_vibe_lock("panemog")
                self.assertTrue(running)
                self.assertEqual(dpid, 99999)
                self.assertEqual(cpid, 88888)
                self.assertFalse(is_vibe_running("panemog"))

    def test_daemon_exits_on_session_end_and_sigterm_and_dnd_mid_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            # 1. Session becomes EXITED -> daemon terminates active child and exits
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.vibe.count_working_panes", return_value=0),
                mock.patch(
                    "panemog.vibe.list_sessions",
                    side_effect=[[("panemog", False)], [("panemog", True)]],
                ),
            ):
                proc = mock.MagicMock()
                proc.pid = 6001
                proc.poll.return_value = None
                with mock.patch("panemog.vibe.subprocess.Popen", return_value=proc):
                    rc = run_vibe_daemon(
                        "panemog",
                        cfg={"retro": {"vibe_volume": 0.20}},
                        check_interval=0.2,
                        poll_step=0.05,
                        session_check_interval=1.0,
                        max_iterations=5,
                        sleep_fn=lambda _s: None,
                    )
                self.assertEqual(rc, 0)
                proc.terminate.assert_called()

            # 2. DND flips on mid-playback -> stops child, pauses, resumes when DND clears
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.vibe.count_working_panes", return_value=0),
                mock.patch("panemog.vibe.list_sessions", return_value=[]),
            ):
                dnd_flag = {"active": False}

                def _dnd() -> bool:
                    return dnd_flag["active"]

                proc1 = mock.MagicMock()
                proc1.pid = 6101
                polls = {"n": 0}

                def _poll() -> int | None:
                    polls["n"] += 1
                    if polls["n"] == 2:
                        dnd_flag["active"] = True
                    return None

                proc1.poll.side_effect = _poll
                proc2 = mock.MagicMock()
                proc2.pid = 6102
                proc2.poll.return_value = 0

                sleep_calls = {"n": 0}

                def _sleep(_s: float) -> None:
                    sleep_calls["n"] += 1
                    # Once DND paused iteration 2, clear DND for iteration 3
                    if dnd_flag["active"] and sleep_calls["n"] >= 6:
                        dnd_flag["active"] = False

                with (
                    mock.patch("panemog.alerts.is_dnd_active", side_effect=_dnd),
                    mock.patch("panemog.vibe.subprocess.Popen", side_effect=[proc1, proc2]) as mock_popen,
                ):
                    rc = run_vibe_daemon(
                        "panemog",
                        cfg={"sound": {"respect_dnd": True}},
                        check_interval=0.2,
                        poll_step=0.05,
                        max_iterations=3,
                        sleep_fn=_sleep,
                    )
                self.assertEqual(rc, 0)
                proc1.terminate.assert_called()
                self.assertEqual(mock_popen.call_count, 2)

            # 3. SIGTERM directly triggers clean child termination
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.vibe.count_working_panes", return_value=0),
                mock.patch("panemog.vibe.list_sessions", return_value=[]),
            ):
                proc_sig = mock.MagicMock()
                proc_sig.pid = 6201
                proc_sig.poll.return_value = None
                sig_calls = {"n": 0}

                def _send_sigterm(_s: float) -> None:
                    sig_calls["n"] += 1
                    if sig_calls["n"] == 2:
                        os.kill(os.getpid(), signal.SIGTERM)

                with mock.patch("panemog.vibe.subprocess.Popen", return_value=proc_sig):
                    rc = run_vibe_daemon(
                        "panemog",
                        check_interval=1.0,
                        poll_step=0.05,
                        max_iterations=5,
                        sleep_fn=_send_sigterm,
                    )
                self.assertEqual(rc, 0)
                proc_sig.terminate.assert_called()

    def test_ensure_daemon_guards_and_panemog_bin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            fake_bin = Path(tmp) / "mog"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_bin.chmod(0o755)

            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.vibe.subprocess.Popen") as mock_popen,
            ):
                self.assertTrue(ensure_vibe_daemon("panemog", panemog_bin=str(fake_bin)))
                self.assertEqual(mock_popen.call_args.args[0], [str(fake_bin), "_vibe", "panemog"])

                with mock.patch.dict(os.environ, {"PANEMOG_NO_VIBE_DAEMON": "1"}, clear=False):
                    self.assertFalse(ensure_vibe_daemon("panemog"))

                with mock.patch("panemog.vibe._probe_vibe_lock", return_value=(True, 1234, None)):
                    mock_popen.reset_mock()
                    self.assertTrue(ensure_vibe_daemon("panemog"))
                    mock_popen.assert_not_called()


class CmdVibeCliTests(unittest.TestCase):
    def test_parser_and_cmd_vibe_actions(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="subcommand")
        configure_vibe_parser(sub.add_parser("vibe"))
        configure_hidden_vibe_parser(sub.add_parser("_vibe"))

        parsed = parser.parse_args(["vibe", "hyper", "--volume", "0.3", "--threshold", "5", "--json"])
        self.assertEqual(parsed.vibe_action, "hyper")
        self.assertAlmostEqual(parsed.volume, 0.3)
        self.assertEqual(parsed.threshold, 5)
        self.assertTrue(parsed.json)

        parsed_hidden = parser.parse_args(["_vibe", "work"])
        self.assertEqual(parsed_hidden.subcommand, "_vibe")
        self.assertEqual(parsed_hidden.session, "work")

        with tempfile.TemporaryDirectory() as tmp:
            env = _clean_sound_env(tmp)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.sys.platform", "darwin"),
                mock.patch("panemog.vibe.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.vibe.subprocess.Popen") as mock_popen,
            ):
                # Status when off
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="status", json=True)), 0)
                st = json.loads(out.getvalue())
                self.assertFalse(st["enabled"])
                self.assertEqual(st["volume"], 0.20)
                self.assertEqual(st["threshold"], 4)

                # Turn on (auto-swell)
                out_on = io.StringIO()
                with redirect_stdout(out_on):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="on", json=True)), 0)
                st_on = json.loads(out_on.getvalue())
                self.assertTrue(st_on["ok"])
                self.assertTrue(st_on["enabled"])
                self.assertEqual(st_on["mode"], "auto")
                self.assertTrue(st_on["started"])
                mock_popen.assert_called_once()

                # Pin chill & hyper
                out_chill = io.StringIO()
                with redirect_stdout(out_chill):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="chill", json=True)), 0)
                self.assertEqual(json.loads(out_chill.getvalue())["track"], "chill")

                out_hyper = io.StringIO()
                with redirect_stdout(out_hyper):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="hyper", json=True)), 0)
                self.assertEqual(json.loads(out_hyper.getvalue())["track"], "hyper")

                # Toggle off -> disables cleanly
                out_tog = io.StringIO()
                with redirect_stdout(out_tog):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="toggle", json=True)), 0)
                st_tog = json.loads(out_tog.getvalue())
                self.assertEqual(st_tog["action"], "off")
                self.assertFalse(st_tog["enabled"])

                # Toggle back on
                out_tog2 = io.StringIO()
                with redirect_stdout(out_tog2):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="toggle", json=True)), 0)
                self.assertTrue(json.loads(out_tog2.getvalue())["enabled"])

                # Explicit off
                out_off = io.StringIO()
                with redirect_stdout(out_off):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="off")), 0)
                self.assertIn("off", out_off.getvalue().lower())

                # Plain-text status output
                out_txt = io.StringIO()
                with redirect_stdout(out_txt):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="status")), 0)
                self.assertIn("vibe (", out_txt.getvalue().lower())

                # PANEMOG_SOUND=0 suppresses spawning during `on`
                with mock.patch.dict(os.environ, {"PANEMOG_SOUND": "0"}, clear=False):
                    mock_popen.reset_mock()
                    out_muted = io.StringIO()
                    with redirect_stdout(out_muted):
                        self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="on", json=True)), 0)
                    muted_payload = json.loads(out_muted.getvalue())
                    self.assertTrue(muted_payload["sound_suppressed"])
                    self.assertFalse(muted_payload["started"])
                    mock_popen.assert_not_called()

                # Invalid action -> rc=2
                err = io.StringIO()
                with redirect_stderr(err):
                    self.assertEqual(cmd_vibe(argparse.Namespace(vibe_action="bogus")), 2)

            # Hidden _vibe entry point delegates to run_vibe_daemon
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("panemog.vibe.run_vibe_daemon", return_value=0) as mock_run,
            ):
                self.assertEqual(cmd__vibe(argparse.Namespace(session="my-sess", config=None)), 0)
                mock_run.assert_called_once_with("my-sess", config_override=None)


if __name__ == "__main__":
    unittest.main()
