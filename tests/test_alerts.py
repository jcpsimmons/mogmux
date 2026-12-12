import io
import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog import alerts
from panemog.alerts import (
    check_and_update_cooldown,
    is_dnd_active,
    play_sound,
    resolve_sound_path,
    speak_text,
    trigger_alert,
)
from panemog.cli import main
from panemog.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from panemog.flasher import run_flasher
from panemog.state import save_pane_state


class AlertConfigTests(unittest.TestCase):
    def test_default_config_and_toml_include_alerts_keys(self) -> None:
        expected = {
            "sound_enabled": False,
            "waiting_sound": "Glass",
            "done_sound": "Pop",
            "speak_enabled": False,
            "speak_voice": "",
            "speak_rate": 200,
            "cooldown_seconds": 15,
            "only_when_unfocused": True,
            "respect_dnd": True,
        }
        self.assertEqual(DEFAULT_CONFIG["alerts"], expected)

        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.assertEqual(cfg["alerts"], expected)

        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        self.assertIn("alerts", parsed)
        self.assertEqual(parsed["alerts"], expected)

    def test_toml_partial_alerts_override_merges_with_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '[alerts]\nsound_enabled = true\nwaiting_sound = "Hero"\n',
                encoding="utf-8",
            )
            cfg = load_config(cfg_path)
            self.assertTrue(cfg["alerts"]["sound_enabled"])
            self.assertEqual(cfg["alerts"]["waiting_sound"], "Hero")
            self.assertEqual(cfg["alerts"]["done_sound"], "Pop")
            self.assertFalse(cfg["alerts"]["speak_enabled"])
            self.assertEqual(cfg["alerts"]["cooldown_seconds"], 15)
            self.assertTrue(cfg["alerts"]["only_when_unfocused"])
            self.assertTrue(cfg["alerts"]["respect_dnd"])


class ResolveSoundPathTests(unittest.TestCase):
    def test_resolves_explicit_file_and_system_extensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            custom = tmp_dir / "custom_chime.wav"
            custom.write_bytes(b"RIFF")

            sys_dir = tmp_dir / "SystemSounds"
            sys_dir.mkdir()
            glass = sys_dir / "Glass.aiff"
            glass.write_bytes(b"FORM")
            caf_sound = sys_dir / "AlertCaf.caf"
            caf_sound.write_bytes(b"caff")
            wav_sound = sys_dir / "AlertWav.wav"
            wav_sound.write_bytes(b"RIFF")

            with mock.patch.object(alerts, "SYSTEM_SOUNDS_DIR", sys_dir):
                self.assertEqual(resolve_sound_path(str(custom)), custom)
                self.assertEqual(resolve_sound_path("Glass"), glass)
                self.assertEqual(resolve_sound_path("Glass.aiff"), glass)
                self.assertEqual(resolve_sound_path("AlertCaf"), caf_sound)
                self.assertEqual(resolve_sound_path("AlertWav"), wav_sound)
                self.assertIsNone(resolve_sound_path("MissingSound"))
                self.assertIsNone(resolve_sound_path(str(tmp_dir / "missing.wav")))
                self.assertIsNone(resolve_sound_path(""))
                self.assertIsNone(resolve_sound_path("   "))
                self.assertIsNone(resolve_sound_path("../Glass"))


class DndTests(unittest.TestCase):
    def test_non_darwin_returns_false(self) -> None:
        with (
            mock.patch("panemog.alerts.sys.platform", "linux"),
            mock.patch("panemog.alerts.subprocess.run") as mock_run,
        ):
            self.assertFalse(is_dnd_active())
            mock_run.assert_not_called()

    def test_assertions_json_active_and_inactive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            db_dir = fake_home / "Library" / "DoNotDisturb" / "DB"
            db_dir.mkdir(parents=True)
            assertions_file = db_dir / "Assertions.json"

            assertions_file.write_text(
                json.dumps({"data": [{"storeAssertionRecords": [{"assertionUUID": "1"}]}]}),
                encoding="utf-8",
            )
            with (
                mock.patch("panemog.alerts.sys.platform", "darwin"),
                mock.patch("panemog.alerts.Path.home", return_value=fake_home),
            ):
                self.assertTrue(is_dnd_active())

            assertions_file.write_text(
                json.dumps({"data": [{"storeAssertionRecords": []}]}),
                encoding="utf-8",
            )
            with (
                mock.patch("panemog.alerts.sys.platform", "darwin"),
                mock.patch("panemog.alerts.Path.home", return_value=fake_home),
            ):
                self.assertFalse(is_dnd_active())

    def test_defaults_fallback_and_fail_open_on_timeout_or_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)  # No Assertions.json present
            with (
                mock.patch("panemog.alerts.sys.platform", "darwin"),
                mock.patch("panemog.alerts.Path.home", return_value=fake_home),
                mock.patch("panemog.alerts.subprocess.run") as mock_run,
            ):
                mock_run.return_value = mock.Mock(returncode=0, stdout="1\n")
                self.assertTrue(is_dnd_active())
                self.assertLessEqual(mock_run.call_args.kwargs["timeout"], 2.0)

                mock_run.return_value = mock.Mock(returncode=1, stdout="")
                self.assertFalse(is_dnd_active())

                mock_run.side_effect = subprocess.TimeoutExpired(cmd="defaults", timeout=1.0)
                self.assertFalse(is_dnd_active())

                mock_run.side_effect = PermissionError("denied")
                self.assertFalse(is_dnd_active())

    def test_assertions_json_permission_error_falls_back_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            db_dir = fake_home / "Library" / "DoNotDisturb" / "DB"
            db_dir.mkdir(parents=True)
            assertions_file = db_dir / "Assertions.json"
            assertions_file.write_text("{}", encoding="utf-8")

            with (
                mock.patch("panemog.alerts.sys.platform", "darwin"),
                mock.patch("panemog.alerts.Path.home", return_value=fake_home),
                mock.patch.object(Path, "read_text", side_effect=PermissionError("TCC denied")),
                mock.patch("panemog.alerts.subprocess.run") as mock_run,
            ):
                mock_run.return_value = mock.Mock(returncode=1, stdout="")
                self.assertFalse(is_dnd_active())
                mock_run.assert_called_once()


class CooldownTests(unittest.TestCase):
    def test_cooldown_throttles_multi_pane_finishes_and_allows_after_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # First pane finishes -> allowed and records timestamp
                self.assertTrue(
                    check_and_update_cooldown("panemog", "1", "done", 15, now=1000.0)
                )
                cooldown_file = Path(tmp) / "alert_cooldown.json"
                self.assertTrue(cooldown_file.is_file())
                saved = json.loads(cooldown_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["panemog:done"]["timestamp"], 1000.0)
                self.assertEqual(saved["panemog:done"]["pane_id"], "1")

                # Different pane finishes 2s later in same session+mode -> suppressed
                self.assertFalse(
                    check_and_update_cooldown("panemog", "2", "done", 15, now=1002.0)
                )
                # Different mode ("waiting") in same session -> allowed
                self.assertTrue(
                    check_and_update_cooldown("panemog", "2", "waiting", 15, now=1002.0)
                )
                # Different session -> allowed
                self.assertTrue(
                    check_and_update_cooldown("other", "1", "done", 15, now=1002.0)
                )

                # Still inside 15s window -> suppressed
                self.assertFalse(
                    check_and_update_cooldown("panemog", "3", "done", 15, now=1014.9)
                )
                # At exact cooldown boundary -> allowed
                self.assertTrue(
                    check_and_update_cooldown("panemog", "3", "done", 15, now=1015.0)
                )

    def test_cooldown_zero_and_corrupt_file_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertTrue(
                    check_and_update_cooldown("panemog", "1", "done", 0, now=100.0)
                )
                self.assertTrue(
                    check_and_update_cooldown("panemog", "1", "done", 0, now=100.5)
                )

                cooldown_file = Path(tmp) / "alert_cooldown.json"
                cooldown_file.write_text("{broken json", encoding="utf-8")
                self.assertTrue(
                    check_and_update_cooldown("panemog", "1", "done", 15, now=200.0)
                )
                # Backward clock skew does not permanently wedge cooldown
                self.assertTrue(
                    check_and_update_cooldown("panemog", "1", "done", 15, now=150.0)
                )


class SpawnAudioTests(unittest.TestCase):
    def test_play_sound_spawns_afplay_detached_on_darwin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sound_file = Path(tmp) / "Glass.aiff"
            sound_file.write_bytes(b"FORM")

            with (
                mock.patch("panemog.alerts.sys.platform", "darwin"),
                mock.patch("panemog.alerts.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.alerts.subprocess.Popen") as mock_popen,
            ):
                self.assertTrue(play_sound(str(sound_file)))
                mock_popen.assert_called_once_with(
                    ["/usr/bin/afplay", str(sound_file)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )

            with (
                mock.patch("panemog.alerts.sys.platform", "linux"),
                mock.patch("panemog.alerts.subprocess.Popen") as mock_popen,
            ):
                self.assertFalse(play_sound(str(sound_file)))
                mock_popen.assert_not_called()

            with (
                mock.patch("panemog.alerts.sys.platform", "darwin"),
                mock.patch("panemog.alerts.shutil.which", return_value="/usr/bin/afplay"),
                mock.patch("panemog.alerts.subprocess.Popen", side_effect=OSError("boom")),
            ):
                self.assertFalse(play_sound(str(sound_file)))

    def test_speak_text_spawns_say_detached_with_voice_and_rate(self) -> None:
        with (
            mock.patch("panemog.alerts.sys.platform", "darwin"),
            mock.patch("panemog.alerts.shutil.which", return_value="/usr/bin/say"),
            mock.patch("panemog.alerts.subprocess.Popen") as mock_popen,
        ):
            self.assertTrue(
                speak_text("  fix\nauth   ready ", voice="Samantha", rate=220)
            )
            mock_popen.assert_called_once_with(
                ["/usr/bin/say", "-v", "Samantha", "-r", "220", "fix auth ready"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            mock_popen.reset_mock()
            self.assertTrue(speak_text("--leading-dash", voice="", rate=0))
            mock_popen.assert_called_once_with(
                ["/usr/bin/say", "leading-dash"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            mock_popen.reset_mock()
            self.assertFalse(speak_text("   "))
            mock_popen.assert_not_called()

        with (
            mock.patch("panemog.alerts.sys.platform", "linux"),
            mock.patch("panemog.alerts.subprocess.Popen") as mock_popen,
        ):
            self.assertFalse(speak_text("hello"))
            mock_popen.assert_not_called()


class TriggerAlertTests(unittest.TestCase):
    def _cfg(self, **overrides: object) -> dict:
        cfg = load_config(Path("/nonexistent/panemog.toml"))
        cfg["alerts"].update(overrides)
        return cfg

    def test_only_when_unfocused_and_respect_dnd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound,
                mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak,
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
            ):
                cfg = self._cfg(sound_enabled=True, speak_enabled=True, only_when_unfocused=True)
                # Focused pane is skipped and does NOT consume cooldown
                res_focused = trigger_alert(
                    cfg, "panemog", "1", "waiting", agent="claude", title="fix auth", is_focused=True
                )
                self.assertEqual(res_focused, {"sound": False, "speak": False})
                mock_sound.assert_not_called()
                mock_speak.assert_not_called()
                self.assertFalse((Path(tmp) / "alert_cooldown.json").exists())

                # Unfocused pane triggers immediately (cooldown wasn't burned)
                res_unfocused = trigger_alert(
                    cfg, "panemog", "1", "waiting", agent="claude", title="fix auth", is_focused=False
                )
                self.assertEqual(res_unfocused, {"sound": True, "speak": True})
                mock_sound.assert_called_once_with("Glass")
                mock_speak.assert_called_once_with("fix auth waiting", voice="", rate=200)

                # When only_when_unfocused=False, focused pane also alerts (with cooldown=0)
                cfg_always = self._cfg(
                    sound_enabled=True,
                    speak_enabled=False,
                    only_when_unfocused=False,
                    cooldown_seconds=0,
                )
                mock_sound.reset_mock()
                res_always = trigger_alert(
                    cfg_always, "panemog", "2", "done", agent="agy", title="", is_focused=True
                )
                self.assertEqual(res_always, {"sound": True, "speak": False})
                mock_sound.assert_called_once_with("Pop")

    def test_respect_dnd_blocks_and_bypass_when_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound,
                mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak,
                mock.patch("panemog.alerts.is_dnd_active", return_value=True),
            ):
                cfg_dnd = self._cfg(sound_enabled=True, speak_enabled=True, respect_dnd=True)
                res = trigger_alert(
                    cfg_dnd, "panemog", "1", "done", agent="claude", title="tests pass", is_focused=False
                )
                self.assertEqual(res, {"sound": False, "speak": False})
                mock_sound.assert_not_called()
                mock_speak.assert_not_called()

                cfg_ignore_dnd = self._cfg(
                    sound_enabled=False,
                    speak_enabled=True,
                    speak_voice="Alex",
                    speak_rate=240,
                    respect_dnd=False,
                )
                res2 = trigger_alert(
                    cfg_ignore_dnd, "panemog", "1", "done", agent="claude", title="", is_focused=False
                )
                self.assertEqual(res2, {"sound": False, "speak": True})
                mock_speak.assert_called_once_with("claude ready", voice="Alex", rate=240)


class FlasherAlertIntegrationTests(unittest.TestCase):
    def test_flasher_triggers_alert_once_per_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                "[status]\n"
                "flash_interval = 1.0\n"
                "flash_max_seconds = 3.0\n"
                "[alerts]\n"
                "sound_enabled = true\n"
                "speak_enabled = true\n"
                "respect_dnd = false\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "7",
                    {
                        "pane_id": "7",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "waiting",
                        "title": "approve bash",
                        "flash_token": "tok-alert",
                        "flash_mode": "waiting",
                    },
                )
                t = [0.0]

                def fake_sleep(sec: float) -> None:
                    t[0] += sec

                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="unfocused"),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.attention.set_pane_color", return_value=True),
                    mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound,
                    mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak,
                ):
                    run_flasher(
                        "panemog",
                        "7",
                        "tok-alert",
                        mode="waiting",
                        config_override=str(cfg_path),
                        sleep_fn=fake_sleep,
                        monotonic_fn=lambda: t[0],
                    )

                mock_sound.assert_called_once_with("Glass")
                mock_speak.assert_called_once_with("approve bash waiting", voice="", rate=200)

    def test_flasher_done_focused_exits_without_triggering_alert(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                "[alerts]\nsound_enabled = true\nrespect_dnd = false\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "8",
                    {
                        "pane_id": "8",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "idle",
                        "title": "done work",
                        "flash_token": "tok-done",
                        "flash_mode": "done",
                    },
                )
                with (
                    mock.patch("panemog.flasher.pane_focus_state", return_value="focused"),
                    mock.patch("panemog.flasher.rename_pane", return_value=True),
                    mock.patch("panemog.attention.set_pane_color", return_value=True),
                    mock.patch("panemog.flasher.trigger_alert") as mock_trigger,
                ):
                    run_flasher(
                        "panemog",
                        "8",
                        "tok-done",
                        mode="done",
                        config_override=str(cfg_path),
                        sleep_fn=lambda _s: None,
                        monotonic_fn=lambda: 0.0,
                    )
                mock_trigger.assert_not_called()


class AlertCliTests(unittest.TestCase):
    def test_cli_alert_status_text_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '[alerts]\nsound_enabled = true\nwaiting_sound = "Glass"\n',
                encoding="utf-8",
            )
            glass_path = Path(tmp) / "Glass.aiff"
            glass_path.write_bytes(b"FORM")

            json_buf = io.StringIO()
            with (
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch(
                    "panemog.alerts.resolve_sound_path",
                    side_effect=lambda name: glass_path if name == "Glass" else None,
                ),
                mock.patch(
                    "panemog.alerts.shutil.which",
                    side_effect=lambda bin_name: f"/usr/bin/{bin_name}",
                ),
                redirect_stdout(json_buf),
            ):
                rc = main(["alert", "status", "--json", "--config", str(cfg_path)])

            self.assertEqual(rc, 0)
            payload = json.loads(json_buf.getvalue())
            self.assertFalse(payload["dnd_active"])
            self.assertTrue(payload["alerts"]["sound_enabled"])
            self.assertEqual(payload["resolved_sounds"]["waiting"], str(glass_path))
            self.assertIsNone(payload["resolved_sounds"]["done"])

            text_buf = io.StringIO()
            with (
                mock.patch("panemog.alerts.is_dnd_active", return_value=True),
                mock.patch("panemog.alerts.resolve_sound_path", return_value=glass_path),
                redirect_stdout(text_buf),
            ):
                rc2 = main(["alert", "status", "--config", str(cfg_path)])

            self.assertEqual(rc2, 0)
            out = text_buf.getvalue()
            self.assertIn("sound_enabled: True", out)
            self.assertIn("dnd_active: True", out)
            self.assertIn(str(glass_path), out)

            # Top-level --config before subcommand also propagates via SUPPRESS
            top_buf = io.StringIO()
            with (
                mock.patch("panemog.alerts.is_dnd_active", return_value=False),
                mock.patch("panemog.alerts.resolve_sound_path", return_value=glass_path),
                redirect_stdout(top_buf),
            ):
                rc3 = main(["--config", str(cfg_path), "alert", "status", "--json"])
            self.assertEqual(rc3, 0)
            self.assertTrue(json.loads(top_buf.getvalue())["alerts"]["sound_enabled"])

    def test_cli_alert_test_bypasses_disabled_and_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                "[alerts]\n"
                "sound_enabled = false\n"
                "speak_enabled = false\n"
                'waiting_sound = "Glass"\n'
                'done_sound = "Pop"\n'
                'speak_voice = "Daniel"\n'
                "speak_rate = 190\n"
                "cooldown_seconds = 60\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # Default `mog alert test` when both are disabled tests both immediately
                buf = io.StringIO()
                with (
                    mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound,
                    mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak,
                    mock.patch("panemog.alerts.is_dnd_active", return_value=True),
                    redirect_stdout(buf),
                ):
                    rc = main(["alert", "test", "--config", str(cfg_path)])
                self.assertEqual(rc, 0)
                mock_sound.assert_called_once_with("Glass")
                mock_speak.assert_called_once_with("panemog waiting", voice="Daniel", rate=190)

                # Explicit --sound --mode done tests only sound immediately (even twice in a row)
                buf2 = io.StringIO()
                with (
                    mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound2,
                    mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak2,
                    redirect_stdout(buf2),
                ):
                    rc2 = main(
                        ["alert", "test", "--mode", "done", "--sound", "--config", str(cfg_path)]
                    )
                self.assertEqual(rc2, 0)
                mock_sound2.assert_called_once_with("Pop")
                mock_speak2.assert_not_called()

                # Explicit --speak --mode done tests only speech
                buf3 = io.StringIO()
                with (
                    mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound3,
                    mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak3,
                    redirect_stdout(buf3),
                ):
                    rc3 = main(
                        ["alert", "test", "--mode", "done", "--speak", "--config", str(cfg_path)]
                    )
                self.assertEqual(rc3, 0)
                mock_sound3.assert_not_called()
                mock_speak3.assert_called_once_with("panemog ready", voice="Daniel", rate=190)

                # Returns non-zero if requested sound/speech fails (e.g., non-macOS)
                buf4 = io.StringIO()
                with (
                    mock.patch("panemog.alerts.play_sound", return_value=False),
                    redirect_stdout(buf4),
                ):
                    rc4 = main(["alert", "test", "--sound", "--config", str(cfg_path)])
                self.assertEqual(rc4, 1)

                # When config enables only sound, bare `mog alert test` exercises sound only
                cfg_sound_only = Path(tmp) / "sound_only.toml"
                cfg_sound_only.write_text("[alerts]\nsound_enabled = true\n", encoding="utf-8")
                buf5 = io.StringIO()
                with (
                    mock.patch("panemog.alerts.play_sound", return_value=True) as mock_sound5,
                    mock.patch("panemog.alerts.speak_text", return_value=True) as mock_speak5,
                    redirect_stdout(buf5),
                ):
                    rc5 = main(["alert", "test", "--config", str(cfg_sound_only)])
                self.assertEqual(rc5, 0)
                mock_sound5.assert_called_once_with("Glass")
                mock_speak5.assert_not_called()

    def test_cli_alert_without_action_returns_2(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["alert"])
        self.assertEqual(rc, 2)
        self.assertIn("usage:", buf.getvalue().lower())


if __name__ == "__main__":
    unittest.main()
