import io
import json
import math
import os
import struct
import subprocess
import tempfile
import unittest
import wave
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.atari_sfx import (
    SFX_DIR,
    SFX_VARIANTS_DIR,
    check_and_update_cue_cooldown,
    cmd_sound,
    is_sound_enabled,
    list_cue_variants,
    list_cues,
    play_cue,
    record_ack_combo,
    resolve_cue_path,
    select_cue_variant,
    set_sound_enabled,
    sfx_variants_dir,
    sound_enabled_path,
)

EXPECTED_WAV_FILES = [
    "boot_fanfare.wav",
    "hover_1.wav",
    "hover_2.wav",
    "hover_3.wav",
    "hover_4.wav",
    "hover_5.wav",
    "hover_6.wav",
    "done_agy.wav",
    "done_claude.wav",
    "done_codex.wav",
    "ack_combo_1.wav",
    "ack_combo_2.wav",
    "ack_combo_3.wav",
    "ack_combo_4.wav",
    "waiting_boss.wav",
    "working_rev.wav",
    "clear_zap.wav",
    "wispr_launch.wav",
    "pane_add.wav",
    "pane_close.wav",
    "balance_snap.wav",
    "popup_open.wav",
    "popup_close.wav",
    "overdrive_6up.wav",
]


class AtariSfxAssetsTests(unittest.TestCase):
    def test_all_wav_assets_exist_valid_pcm_22050_and_under_budget(self) -> None:
        self.assertTrue(SFX_DIR.is_dir(), f"Missing SFX dir: {SFX_DIR}")
        actual_files = sorted(p.name for p in SFX_DIR.glob("*.wav"))
        self.assertEqual(actual_files, sorted(EXPECTED_WAV_FILES))

        total_bytes = 0
        for name in EXPECTED_WAV_FILES:
            path = SFX_DIR / name
            self.assertTrue(path.is_file(), f"Missing WAV: {path}")
            raw = path.read_bytes()
            total_bytes += len(raw)
            self.assertEqual(raw[:4], b"RIFF", f"{name} missing RIFF header")
            self.assertEqual(raw[8:12], b"WAVE", f"{name} missing WAVE header")

            with wave.open(str(path), "rb") as w:
                self.assertEqual(w.getnchannels(), 1, f"{name} must be mono")
                self.assertEqual(w.getsampwidth(), 2, f"{name} must be 16-bit PCM")
                self.assertEqual(w.getframerate(), 22050, f"{name} must be 22050 Hz")
                self.assertEqual(w.getcomptype(), "NONE", f"{name} must be uncompressed PCM")
                nframes = w.getnframes()
                self.assertGreater(nframes, 0, f"{name} is empty")
                samples = struct.unpack(f"<{nframes}h", w.readframes(nframes))

            peak = max(abs(s) for s in samples)
            peak_dbfs = 20.0 * math.log10(peak / 32768.0)
            self.assertGreaterEqual(peak_dbfs, -4.0, f"{name} peak too low: {peak_dbfs:.2f}")
            self.assertLessEqual(peak_dbfs, -2.0, f"{name} peak too hot: {peak_dbfs:.2f}")
            self.assertEqual(samples[0], 0, f"{name} should start at zero")
            self.assertEqual(samples[-1], 0, f"{name} should end at zero")

        self.assertLess(total_bytes, 600 * 1024, f"Total WAV payload {total_bytes} B >= 600 KB")
        self.assertLess(total_bytes, 480 * 1024, f"Total WAV payload {total_bytes} B >= 480 KB")
        self.assertEqual(len(list_cues()), len(EXPECTED_WAV_FILES))

    def test_boot_fanfare_dead_air_and_hover_ascending_pitch(self) -> None:
        with wave.open(str(SFX_DIR / "boot_fanfare.wav"), "rb") as w:
            n = w.getnframes()
            samples = struct.unpack(f"<{n}h", w.readframes(n))
        # 80ms silence gap around 0.64s..0.72s
        i0, i1 = int(0.64 * 22050), int(0.72 * 22050)
        self.assertEqual(max(abs(x) for x in samples[i0:i1]), 0)

        zcrs = []
        for idx in range(1, 7):
            with wave.open(str(SFX_DIR / f"hover_{idx}.wav"), "rb") as w:
                n = w.getnframes()
                s = struct.unpack(f"<{n}h", w.readframes(n))
            zc = sum(1 for i in range(1, len(s)) if (s[i - 1] < 0 <= s[i]) or (s[i - 1] >= 0 > s[i]))
            zcrs.append(zc)
        self.assertEqual(zcrs, sorted(zcrs))
        self.assertGreater(zcrs[-1], zcrs[0])


class SoundTogglePersistenceTests(unittest.TestCase):
    def test_sentinel_config_fallback_and_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "PANEMOG_SOUND"}
            env["PANEMOG_STATE_DIR"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertFalse(is_sound_enabled())
                self.assertTrue(is_sound_enabled({"sound": {"enabled": True}}))
                self.assertFalse(is_sound_enabled({"sound": {"enabled": False}}))

                # Persisted toggle overrides config fallback
                self.assertTrue(set_sound_enabled(True))
                self.assertTrue(sound_enabled_path().is_file())
                self.assertTrue(is_sound_enabled({"sound": {"enabled": False}}))

                self.assertFalse(set_sound_enabled(False))
                self.assertFalse(is_sound_enabled({"sound": {"enabled": True}}))

                # Env override beats both sentinel and config
                with mock.patch.dict(os.environ, {"PANEMOG_SOUND": "1"}, clear=False):
                    self.assertTrue(is_sound_enabled({"sound": {"enabled": False}}))
                with mock.patch.dict(os.environ, {"PANEMOG_SOUND": "0"}, clear=False):
                    set_sound_enabled(True)
                    self.assertFalse(is_sound_enabled({"sound": {"enabled": True}}))


class CueResolutionTests(unittest.TestCase):
    def test_logical_cues_and_direct_stems(self) -> None:
        self.assertEqual(resolve_cue_path("boot").name, "boot_fanfare.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("waiting").name, "waiting_boss.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("working").name, "working_rev.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("clear").name, "clear_zap.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("wispr").name, "wispr_launch.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("pane_add").name, "pane_add.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("pane_close").name, "pane_close.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("balance").name, "balance_snap.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("popup_open").name, "popup_open.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("popup_close").name, "popup_close.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("overdrive_6up").name, "overdrive_6up.wav")  # type: ignore[union-attr]

        for slot in range(1, 7):
            p = resolve_cue_path("hover", slot=slot)
            self.assertIsNotNone(p)
            self.assertEqual(p.name, f"hover_{slot}.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("hover", slot=7).name, "hover_1.wav")  # type: ignore[union-attr]

        self.assertEqual(resolve_cue_path("done", agent="agy").name, "done_agy.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("done", agent="claude").name, "done_claude.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("done", agent="codex").name, "done_codex.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("done", agent="unknown").name, "done_agy.wav")  # type: ignore[union-attr]

        for lvl in range(1, 5):
            self.assertEqual(resolve_cue_path(f"ack_combo_{lvl}").name, f"ack_combo_{lvl}.wav")  # type: ignore[union-attr]
            self.assertEqual(resolve_cue_path("ack", combo=lvl).name, f"ack_combo_{lvl}.wav")  # type: ignore[union-attr]

        self.assertEqual(resolve_cue_path("boot_fanfare").name, "boot_fanfare.wav")  # type: ignore[union-attr]
        self.assertEqual(resolve_cue_path("waiting_boss.wav").name, "waiting_boss.wav")  # type: ignore[union-attr]

        self.assertIsNone(resolve_cue_path(""))
        self.assertIsNone(resolve_cue_path("../boot_fanfare"))
        self.assertIsNone(resolve_cue_path("nonexistent_cue"))


class AckComboTests(unittest.TestCase):
    def test_combo_escalation_caps_at_4_and_resets_after_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=100.0), 1)
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=103.0), 2)
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=106.0), 3)
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=109.0), 4)
                # Caps at 4 within window
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=112.0), 4)
                # Separate session tracks independently
                self.assertEqual(record_ack_combo("other", window_seconds=12.0, now=113.0), 1)
                # At exact window expiry resets to 1
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=124.0), 1)

                # Corrupt JSON and backward clock skew recover cleanly
                (Path(tmp) / "sfx_combo.json").write_text("{corrupt", encoding="utf-8")
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=200.0), 1)
                self.assertEqual(record_ack_combo("panemog", window_seconds=12.0, now=150.0), 1)


class PlayCueTests(unittest.TestCase):
    def _clean_env(self, state_dir_path: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k != "PANEMOG_SOUND"}
        env["PANEMOG_STATE_DIR"] = state_dir_path
        return env

    def test_disabled_and_dnd_block_playback_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, self._clean_env(tmp), clear=True),
                mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
            ):
                # Disabled by default -> blocked
                self.assertFalse(play_cue("boot"))
                mock_popen.assert_not_called()

                # Enabled + DND active -> blocked via panemog.alerts.is_dnd_active
                set_sound_enabled(True)
                with mock.patch("panemog.alerts.is_dnd_active", return_value=True):
                    self.assertFalse(play_cue("boot"))
                    mock_popen.assert_not_called()

                # Also blocked if patched directly on panemog.atari_sfx.is_dnd_active
                with mock.patch("panemog.atari_sfx.is_dnd_active", return_value=True):
                    self.assertFalse(play_cue("boot"))
                    mock_popen.assert_not_called()

                # respect_dnd=False in cfg allows playback while DND is active
                with mock.patch("panemog.alerts.is_dnd_active", return_value=True):
                    self.assertTrue(
                        play_cue(
                            "boot",
                            cfg={"sound": {"respect_dnd": False}},
                            volume=0.65,
                        )
                    )
                    mock_popen.assert_called_once_with(
                        ["/usr/bin/afplay", "-v", "0.65", str(SFX_DIR / "boot_fanfare.wav")],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                mock_popen.reset_mock()

                # force=True bypasses disabled + DND
                set_sound_enabled(False)
                with mock.patch("panemog.alerts.is_dnd_active", return_value=True):
                    self.assertTrue(play_cue("boot", force=True, volume=0.75, vary=False))
                    mock_popen.assert_called_once_with(
                        ["/usr/bin/afplay", "-v", "0.75", str(SFX_DIR / "boot_fanfare.wav")],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )

    def test_afplay_invocation_and_linux_fallbacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, self._clean_env(tmp), clear=True):
                set_sound_enabled(True)

                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                    mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                ):
                    self.assertTrue(play_cue("done", agent="claude", volume=0.9))
                    mock_popen.assert_called_once_with(
                        ["/usr/bin/afplay", "-v", "0.9", str(SFX_DIR / "done_claude.wav")],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )

                # Linux paplay fallback
                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "linux"),
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    mock.patch(
                        "panemog.atari_sfx.shutil.which",
                        side_effect=lambda b: "/usr/bin/paplay" if b == "paplay" else None,
                    ),
                    mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                ):
                    self.assertTrue(play_cue("clear", volume=0.5))
                    mock_popen.assert_called_once_with(
                        ["/usr/bin/paplay", "--volume=32768", str(SFX_DIR / "clear_zap.wav")],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )

                # Linux aplay fallback when paplay absent
                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "linux"),
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    mock.patch(
                        "panemog.atari_sfx.shutil.which",
                        side_effect=lambda b: "/usr/bin/aplay" if b == "aplay" else None,
                    ),
                    mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                ):
                    self.assertTrue(play_cue("wispr"))
                    mock_popen.assert_called_once_with(
                        ["/usr/bin/aplay", "-q", str(SFX_DIR / "wispr_launch.wav")],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )

                # OSError never crashes
                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                    mock.patch("panemog.atari_sfx.subprocess.Popen", side_effect=OSError("boom")),
                ):
                    self.assertFalse(play_cue("boot"))

    def test_per_cue_debouncing_hover_and_working(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, self._clean_env(tmp), clear=True):
                set_sound_enabled(True)
                now_val = [1000.0]

                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                    mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                    mock.patch("panemog.atari_sfx.time.time", side_effect=lambda: now_val[0]),
                ):
                    self.assertTrue(play_cue("hover", slot=1))
                    self.assertFalse(play_cue("hover", slot=2))  # within 0.06s
                    now_val[0] = 1000.07
                    self.assertTrue(play_cue("hover", slot=3))

                    self.assertTrue(play_cue("working"))
                    now_val[0] = 1000.20
                    self.assertFalse(play_cue("working"))  # within 0.25s
                    now_val[0] = 1000.35
                    self.assertTrue(play_cue("working"))

                    self.assertEqual(mock_popen.call_count, 4)

                self.assertTrue((Path(tmp) / "sfx_cooldowns.json").is_file())
                self.assertFalse(check_and_update_cue_cooldown("hover", 0.06, now=1000.08))
                self.assertTrue(check_and_update_cue_cooldown("hover", 0.06, now=1000.20))


class CmdSoundTests(unittest.TestCase):
    def test_cmd_sound_on_off_toggle_status_and_test(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "PANEMOG_SOUND"}
            env["PANEMOG_STATE_DIR"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cmd_sound(Namespace(sound_action="on"))
                self.assertEqual(rc, 0)
                self.assertTrue(is_sound_enabled())
                self.assertIn("on", out.getvalue().lower())

                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cmd_sound(Namespace(sound_action="toggle"))
                self.assertEqual(rc, 0)
                self.assertFalse(is_sound_enabled())

                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cmd_sound(Namespace(sound_action="toggle"))
                self.assertEqual(rc, 0)
                self.assertTrue(is_sound_enabled())

                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cmd_sound(Namespace(sound_action="off"))
                self.assertEqual(rc, 0)
                self.assertFalse(is_sound_enabled())

                json_out = io.StringIO()
                with (
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    redirect_stdout(json_out),
                ):
                    rc = cmd_sound(Namespace(sound_action="status", json=True))
                self.assertEqual(rc, 0)
                payload = json.loads(json_out.getvalue())
                self.assertFalse(payload["enabled"])
                self.assertEqual(payload["cue_count"], len(EXPECTED_WAV_FILES))

                # test [cue] works even when disabled (force=True)
                test_out = io.StringIO()
                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                    mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                    mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                    redirect_stdout(test_out),
                ):
                    rc = cmd_sound(Namespace(sound_action="test", cue="overdrive_6up"))
                self.assertEqual(rc, 0)
                mock_popen.assert_called_once()
                self.assertIn("overdrive_6up.wav", mock_popen.call_args.args[0][-1])

                err = io.StringIO()
                with redirect_stderr(err):
                    rc_bad = cmd_sound(Namespace(sound_action="test", cue="missing_nope"))
                self.assertEqual(rc_bad, 2)

                err2 = io.StringIO()
                with redirect_stderr(err2):
                    rc_bad2 = cmd_sound(Namespace(sound_action="bogus"))
                self.assertEqual(rc_bad2, 2)

                # Text status via `action` attr and default parser help handling
                status_text = io.StringIO()
                with (
                    mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                    redirect_stdout(status_text),
                ):
                    rc_status = cmd_sound(Namespace(action="status"))
                self.assertEqual(rc_status, 0)
                self.assertIn("Atari sound: off", status_text.getvalue())

                fake_parser = mock.Mock()
                self.assertEqual(cmd_sound(Namespace(_sound_parser=fake_parser)), 2)
                fake_parser.print_help.assert_called_once()

                # Default bare test plays boot
                boot_out = io.StringIO()
                with (
                    mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                    mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                    mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen_boot,
                    redirect_stdout(boot_out),
                ):
                    rc_boot = cmd_sound(Namespace(action="test"))
                self.assertEqual(rc_boot, 0)
                self.assertIn("boot_fanfare.wav", mock_popen_boot.call_args.args[0][-1])


class SynthworldVariantsTests(unittest.TestCase):
    def _clean_env(self, state_dir_path: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("PANEMOG_SOUND", "PANEMOG_SOUND_VARY")}
        env["PANEMOG_STATE_DIR"] = state_dir_path
        return env

    def test_variant_wavs_exist_valid_pcm_and_distinct(self) -> None:
        vdir = sfx_variants_dir()
        self.assertEqual(vdir, SFX_VARIANTS_DIR)
        self.assertTrue(vdir.is_dir(), f"Missing SFX variants dir: {vdir}")
        variant_files = sorted(p for p in vdir.glob("*.wav") if p.is_file())
        self.assertEqual(len(variant_files), 69)

        for path in variant_files:
            raw = path.read_bytes()
            self.assertEqual(raw[:4], b"RIFF", f"{path.name} missing RIFF header")
            with wave.open(str(path), "rb") as w:
                self.assertEqual(w.getnchannels(), 1, f"{path.name} must be mono")
                self.assertEqual(w.getsampwidth(), 2, f"{path.name} must be 16-bit PCM")
                self.assertEqual(w.getframerate(), 22050, f"{path.name} must be 22050 Hz")
                nframes = w.getnframes()
                self.assertGreater(nframes, 0)
                samples = struct.unpack(f"<{nframes}h", w.readframes(nframes))
            peak = max(abs(s) for s in samples)
            peak_dbfs = 20.0 * math.log10(peak / 32768.0)
            self.assertGreaterEqual(peak_dbfs, -4.0, f"{path.name} peak {peak_dbfs:.2f}")
            self.assertLessEqual(peak_dbfs, -2.0, f"{path.name} peak {peak_dbfs:.2f}")
            self.assertEqual(samples[0], 0, f"{path.name} should start at zero")
            self.assertEqual(samples[-1], 0, f"{path.name} should end at zero")

        # Variants are distinct compositions (unique payloads)
        for base_stem in ("done_agy", "working_rev", "waiting_boss"):
            variants = list_cue_variants(SFX_DIR / f"{base_stem}.wav")
            self.assertEqual(len(variants), 6)
            payloads = [p.read_bytes() for p in variants]
            self.assertEqual(len(set(payloads)), 6, f"{base_stem} variants collided")

    def test_shuffle_bag_non_repeating_and_first_play_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, self._clean_env(tmp), clear=True),
                mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
            ):
                set_sound_enabled(True)
                cmds: list[list[str]] = []
                for _ in range(12):
                    self.assertTrue(play_cue("done", agent="agy"))
                    cmds.append(list(mock_popen.call_args.args[0]))

                # Play #1 in fresh state dir is deterministic base WAV with no -r
                self.assertEqual(Path(cmds[0][-1]).name, "done_agy.wav")
                self.assertNotIn("-r", cmds[0])

                # First 6 plays cover all 6 unique takes without repeating
                first_six = [Path(c[-1]).name for c in cmds[:6]]
                self.assertEqual(len(set(first_six)), 6)

                # No consecutive repeats across all 12 plays
                names = [Path(c[-1]).name for c in cmds]
                for i in range(1, len(names)):
                    self.assertNotEqual(names[i], names[i - 1])

                # When rate != 1.0, afplay receives -r <rate> -q 1
                with mock.patch("panemog.atari_sfx.random.choice", return_value=1.0595):
                    chosen, rate = select_cue_variant(SFX_DIR / "done_claude.wav", "done")
                    # First play returns 1.0; second triggers random.choice -> 1.0595
                    self.assertEqual(rate, 1.0)
                    chosen2, rate2 = select_cue_variant(SFX_DIR / "done_claude.wav", "done")
                    self.assertAlmostEqual(rate2, 1.0595, places=4)
                    self.assertNotEqual(chosen, chosen2)

    def test_hover_varies_timbre_without_rate_shift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            now_val = [1000.0]
            with (
                mock.patch.dict(os.environ, self._clean_env(tmp), clear=True),
                mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
                mock.patch("panemog.atari_sfx.time.time", side_effect=lambda: now_val[0]),
            ):
                set_sound_enabled(True)
                played: list[str] = []
                for idx in range(3):
                    now_val[0] = 1000.0 + idx
                    self.assertTrue(play_cue("hover", slot=2))
                    cmd = list(mock_popen.call_args.args[0])
                    self.assertNotIn("-r", cmd)
                    played.append(Path(cmd[-1]).name)
                self.assertEqual(set(played), {"hover_2.wav", "hover_2_v2.wav", "hover_2_v3.wav"})

    def test_vary_false_and_env_override_pin_base_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, self._clean_env(tmp), clear=True),
                mock.patch("panemog.atari_sfx.sys.platform", "darwin"),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.atari_sfx.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.atari_sfx.subprocess.Popen") as mock_popen,
            ):
                set_sound_enabled(True)
                for _ in range(3):
                    self.assertTrue(play_cue("waiting", vary=False))
                    self.assertEqual(Path(mock_popen.call_args.args[0][-1]).name, "waiting_boss.wav")
                    self.assertNotIn("-r", mock_popen.call_args.args[0])

                with mock.patch.dict(os.environ, {"PANEMOG_SOUND_VARY": "0"}, clear=False):
                    for _ in range(3):
                        self.assertTrue(play_cue("working", force=True))
                        self.assertEqual(Path(mock_popen.call_args.args[0][-1]).name, "working_rev.wav")

    def test_status_reports_variant_count_and_direct_variant_resolve(self) -> None:
        vpath = resolve_cue_path("done_agy_v3")
        self.assertIsNotNone(vpath)
        self.assertEqual(vpath.name, "done_agy_v3.wav")  # type: ignore[union-attr]
        self.assertEqual(vpath.parent, SFX_VARIANTS_DIR)  # type: ignore[union-attr]

        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, self._clean_env(tmp), clear=True),
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
            ):
                json_out = io.StringIO()
                with redirect_stdout(json_out):
                    rc = cmd_sound(Namespace(sound_action="status", json=True))
                self.assertEqual(rc, 0)
                payload = json.loads(json_out.getvalue())
                self.assertTrue(payload["vary_enabled"])
                self.assertEqual(payload["cue_count"], 24)
                self.assertEqual(payload["variant_count"], 69)
                self.assertEqual(payload["total_cue_files"], 93)


if __name__ == "__main__":
    unittest.main()
