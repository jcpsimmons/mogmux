"""Unit tests for the synthwave pixel cyber-pet (`mogmux.pet` + `pet_overlay.swift`)."""

from __future__ import annotations

import argparse
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from mogmux.config import DEFAULT_CONFIG
from mogmux.pet import (
    PET_SOURCE_PATH,
    _acquire_pet_lock,
    _probe_pet_lock,
    _window_for_session,
    cmd__pet,
    cmd_pet,
    configure_hidden_pet_parser,
    configure_pet_parser,
    ensure_pet_binary,
    ensure_pet_daemon,
    load_pet_enabled,
    main,
    pet_binary_path,
    pet_flags_path,
    pet_lock_path,
    pet_status,
    render_ascii_pet,
    run_pet_daemon,
    save_pet_enabled,
    select_pet_target,
    stop_pet_daemon,
)


class _FakeStdin:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.closed = False

    def write(self, text: str) -> int:
        if self.closed:
            raise BrokenPipeError("closed")
        self.lines.append(text)
        return len(text)

    def flush(self) -> None:
        if self.closed:
            raise BrokenPipeError("closed")

    def close(self) -> None:
        self.closed = True


class _FakeOverlayProc:
    def __init__(self) -> None:
        self.stdin = _FakeStdin()
        self.returncode: int | None = None
        self.waited = False
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        _ = timeout
        self.waited = True
        self.returncode = 0
        return 0

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.returncode = -9


class PetOverlaySwiftTests(unittest.TestCase):
    def test_swift_source_has_click_through_and_non_activating_flags(self) -> None:
        self.assertTrue(PET_SOURCE_PATH.is_file())
        src = PET_SOURCE_PATH.read_text(encoding="utf-8")
        self.assertIn("window.ignoresMouseEvents = true", src)
        self.assertIn("window.isOpaque = false", src)
        self.assertIn("window.backgroundColor = .clear", src)
        self.assertIn("window.hasShadow = false", src)
        self.assertIn("window.level = .floating", src)
        self.assertIn("setActivationPolicy(.accessory)", src)
        self.assertIn("canBecomeKey: Bool { false }", src)
        self.assertNotIn(".canJoinAllSpaces", src)
        self.assertIn(".moveToActiveSpace", src)
        self.assertIn("activeSpaceDidChangeNotification", src)
        self.assertIn(".fullScreenAuxiliary", src)
        self.assertIn("EyeHudCanvasView", src)
        self.assertIn("eyeHudWindow", src)
        self.assertIn("CMD+SHIFT+C", src)
        self.assertIn("RECALIBRATE", src)
        self.assertIn("CMD+SHIFT+E", src)
        self.assertIn("STOP", src)

    def test_swiftc_compiles_cleanly_and_exits_on_eof(self) -> None:
        swiftc = "/usr/bin/swiftc"
        if sys.platform != "darwin" or not os.path.isfile(swiftc):
            self.skipTest("macOS swiftc unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            compiled = ensure_pet_binary(cache_dir=tmp, force=True)
            self.assertIsNotNone(compiled)
            assert compiled is not None
            self.assertTrue(compiled.is_file())
            self.assertTrue(os.access(compiled, os.X_OK))

            # Second call hits cache without running swiftc again.
            with mock.patch("mogmux.pet.subprocess.run") as mock_run:
                cached = ensure_pet_binary(cache_dir=tmp)
            self.assertEqual(cached, compiled)
            mock_run.assert_not_called()

            # Binary cleanly exits on stdin EOF after receiving a hide command.
            res = subprocess.run(
                [str(compiled)],
                input='{"hide":true}\n',
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)


class PetBinaryCompilerTests(unittest.TestCase):
    def test_returns_none_on_non_darwin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch("mogmux.pet.sys.platform", "linux"):
            self.assertIsNone(ensure_pet_binary(cache_dir=tmp))

    def test_returns_none_when_swiftc_missing(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch("mogmux.pet.sys.platform", "darwin"),
            mock.patch("mogmux.pet._find_swiftc", return_value=None),
        ):
            self.assertIsNone(ensure_pet_binary(cache_dir=tmp))

    def test_returns_none_and_cleans_temp_on_compile_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "bad.swift"
            src.write_text("broken swift", encoding="utf-8")
            fake_fail = subprocess.CompletedProcess(["swiftc"], 1, stdout="", stderr="syntax error")
            with (
                mock.patch("mogmux.pet.sys.platform", "darwin"),
                mock.patch("mogmux.pet._find_swiftc", return_value="/usr/bin/swiftc"),
                mock.patch("mogmux.pet.subprocess.run", return_value=fake_fail),
            ):
                self.assertIsNone(ensure_pet_binary(cache_dir=tmp, source_path=src))
            bin_dir = Path(tmp) / "bin"
            leftovers = list(bin_dir.glob(".tmp-pet-*")) if bin_dir.exists() else []
            self.assertEqual(leftovers, [])

    def test_returns_none_on_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ok.swift"
            src.write_text("print(1)", encoding="utf-8")
            with (
                mock.patch("mogmux.pet.sys.platform", "darwin"),
                mock.patch("mogmux.pet._find_swiftc", return_value="/usr/bin/swiftc"),
                mock.patch(
                    "mogmux.pet.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(["swiftc"], 60),
                ),
            ):
                self.assertIsNone(ensure_pet_binary(cache_dir=tmp, source_path=src))

    def test_recompiles_only_when_missing_changed_or_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "pet.swift"
            src.write_text("let a = 1\n", encoding="utf-8")
            calls = 0

            def fake_run(cmd, **_kwargs):
                nonlocal calls
                calls += 1
                Path(cmd[-1]).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with (
                mock.patch("mogmux.pet.sys.platform", "darwin"),
                mock.patch("mogmux.pet._find_swiftc", return_value="/usr/bin/swiftc"),
                mock.patch("mogmux.pet.subprocess.run", side_effect=fake_run),
            ):
                out1 = ensure_pet_binary(cache_dir=tmp, source_path=src)
                self.assertEqual(out1, pet_binary_path(tmp))
                self.assertEqual(calls, 1)

                # Cache hit: no recompile.
                out2 = ensure_pet_binary(cache_dir=tmp, source_path=src)
                self.assertEqual(out2, out1)
                self.assertEqual(calls, 1)

                # Source modified -> recompile.
                src.write_text("let a = 2\n", encoding="utf-8")
                os.utime(src, (time_ns := src.stat().st_atime_ns + 1_000_000_000, time_ns))
                out3 = ensure_pet_binary(cache_dir=tmp, source_path=src)
                self.assertEqual(out3, out1)
                self.assertEqual(calls, 2)

                # Force flag -> recompile.
                out4 = ensure_pet_binary(cache_dir=tmp, source_path=src, force=True)
                self.assertEqual(out4, out1)
                self.assertEqual(calls, 3)


class PetTargetMapperTests(unittest.TestCase):
    WIN = (100.0, 50.0, 1200.0, 800.0)
    PANES = [
        {
            "id": 0,
            "is_plugin": False,
            "is_focused": True,
            "pane_x": 0,
            "pane_y": 0,
            "pane_columns": 60,
            "pane_rows": 20,
        },
        {
            "id": "terminal_1",
            "is_plugin": False,
            "is_focused": False,
            "pane_x": 60,
            "pane_y": 0,
            "pane_columns": 60,
            "pane_rows": 20,
        },
        {
            "id": "terminal_2",
            "is_plugin": False,
            "is_focused": False,
            "pane_x": 0,
            "pane_y": 20,
            "pane_columns": 120,
            "pane_rows": 20,
        },
    ]

    def test_hides_when_wezterm_not_frontmost(self) -> None:
        target = select_pet_target(self.PANES, {"1": {"status": "waiting"}}, None, now=1.0)
        self.assertTrue(target["hide"])

    def test_priority_1_unfocused_waiting_pane(self) -> None:
        states = {
            "0": {"pane_id": "0", "status": "working"},
            "1": {"pane_id": "1", "status": "waiting"},
            "2": {"pane_id": "2", "status": "idle", "flash_mode": "done"},
        }
        target = select_pet_target(self.PANES, states, self.WIN, now=5.0)
        self.assertFalse(target["hide"])
        self.assertEqual(target["mood"], "alert")
        self.assertEqual(target["label"], "!")
        self.assertEqual(target["pane_id"], "1")
        # Pane 1 spans x=[700, 1300], y=[50, 450]; top-right edge inside pane 1:
        self.assertGreater(target["x"], 1000.0)
        self.assertLessEqual(target["x"], 1300.0)
        self.assertGreaterEqual(target["y"], 50.0)
        self.assertLess(target["y"], 200.0)

    def test_integer_pane_zero_unfocused_waiting_works(self) -> None:
        panes = [
            {**self.PANES[0], "is_focused": False},
            {**self.PANES[1], "is_focused": True},
        ]
        states = [{"pane_id": "terminal_0", "status": "waiting"}]
        target = select_pet_target(panes, states, self.WIN, now=1.0)
        self.assertEqual(target["mood"], "alert")
        self.assertEqual(target["label"], "!")
        self.assertEqual(target["pane_id"], "0")
        # Pane 0 spans x=[100, 700]
        self.assertGreater(target["x"], 500.0)
        self.assertLess(target["x"], 700.0)

    def test_focused_waiting_pane_does_not_alert_over_cursor(self) -> None:
        states = {"0": {"pane_id": "0", "status": "waiting"}}
        target = select_pet_target(self.PANES, states, self.WIN, now=2.0)
        self.assertEqual(target["mood"], "idle")
        self.assertEqual(target["label"], "")

    def test_priority_2_unfocused_done_flash_pane(self) -> None:
        states = {
            "0": {"pane_id": "0", "status": "working"},
            "2": {"pane_id": "2", "status": "idle", "flash_mode": "done"},
        }
        target = select_pet_target(self.PANES, states, self.WIN, now=3.0)
        self.assertFalse(target["hide"])
        self.assertEqual(target["mood"], "alert")
        self.assertEqual(target["label"], "READY")
        self.assertEqual(target["pane_id"], "2")
        # Pane 2 starts at y=450
        self.assertGreaterEqual(target["y"], 450.0)

    def test_priority_3_working_patrol_oscillates_and_flips(self) -> None:
        states = {"0": {"pane_id": "0", "status": "working"}}
        xs = []
        flips = set()
        for t in (0.0, 1.1, 2.2, 3.3, 4.4):
            res = select_pet_target(self.PANES, states, self.WIN, now=t)
            self.assertEqual(res["mood"], "working")
            self.assertFalse(res["hide"])
            xs.append(res["x"])
            flips.add(res["flip"])
        self.assertGreater(max(xs) - min(xs), 40.0)
        self.assertEqual(flips, {True, False})

    def test_priority_4_idle_bottom_right_corner(self) -> None:
        states = {"0": {"status": "idle"}, "1": {"status": "fresh"}}
        target = select_pet_target(self.PANES, states, self.WIN, now=1.0)
        self.assertFalse(target["hide"])
        self.assertEqual(target["mood"], "idle")
        self.assertEqual(target["label"], "")
        self.assertGreater(target["x"], 1200.0)
        self.assertGreater(target["y"], 780.0)

    def test_celebrate_window_yields_to_alert_and_runs_when_clear(self) -> None:
        target_clear = select_pet_target(
            self.PANES,
            {"1": {"status": "idle"}},
            self.WIN,
            now=10.0,
            celebrate_until=12.0,
            celebrate_pane_id="1",
        )
        self.assertEqual(target_clear["mood"], "celebrate")
        self.assertEqual(target_clear["label"], "★")

        target_alert = select_pet_target(
            self.PANES,
            {"1": {"status": "waiting"}},
            self.WIN,
            now=10.0,
            celebrate_until=12.0,
            celebrate_pane_id="2",
        )
        self.assertEqual(target_alert["mood"], "alert")

    def test_flip_faces_direction_of_sprint(self) -> None:
        states = {"2": {"status": "waiting"}}
        # Pane 2 right edge is ~1262; from 200 -> right (flip=False), from 1290 -> left (flip=True)
        res_right = select_pet_target(self.PANES, states, self.WIN, now=1.0, last_x=200.0)
        res_left = select_pet_target(self.PANES, states, self.WIN, now=1.0, last_x=1290.0)
        self.assertFalse(res_right["flip"])
        self.assertTrue(res_left["flip"])


class AsciiPetTests(unittest.TestCase):
    def test_ascii_pet_all_moods_compact_and_animated(self) -> None:
        cases = [
            ({"0": {"status": "waiting"}}, "/\\__/\\ !"),
            ({"0": {"status": "idle", "flash_mode": "done"}}, "/\\__/\\ !"),
            ({"0": {"status": "working"}}, "[^.^] ♪"),
            ({"0": {"status": "idle"}}, "(-.-) zZ"),
            ([], "(-.-) zZ"),
        ]
        for states, needle in cases:
            f0 = render_ascii_pet(states, tick=0)
            f1 = render_ascii_pet(states, tick=1)
            self.assertEqual(len(f0), 3)
            self.assertEqual(len(f1), 3)
            self.assertNotEqual(f0, f1)
            for line in f0 + f1:
                self.assertLessEqual(len(line), 14)
            self.assertIn(needle, "\n".join(f0))

        cel0 = render_ascii_pet({}, tick=0, celebrate=True)
        cel1 = render_ascii_pet({}, tick=1, celebrate=True)
        self.assertEqual(len(cel0), 3)
        self.assertNotEqual(cel0, cel1)
        self.assertIn("★(^ω^)★", "\n".join(cel0))
        for line in cel0 + cel1:
            self.assertLessEqual(len(line), 14)


class PetDaemonAndCliTests(unittest.TestCase):
    def test_flags_and_status_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                self.assertEqual(pet_lock_path("my/sess").name, "pet-mysess.lock")
                self.assertEqual(pet_flags_path("my/sess").name, "pet-flags-mysess.json")
                self.assertFalse(load_pet_enabled("demo", DEFAULT_CONFIG))
                save_pet_enabled("demo", True)
                self.assertTrue(load_pet_enabled("demo", DEFAULT_CONFIG))
                st = pet_status("demo", DEFAULT_CONFIG)
                self.assertFalse(st["running"])
                self.assertTrue(st["enabled"])
                self.assertFalse(st["binary_exists"])

    def test_ensure_and_stop_pet_daemon_respect_flock_and_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"MOGMUX_STATE_DIR": tmp, "MOGMUX_NO_PET_DAEMON": ""},
                clear=False,
            ):
                save_pet_enabled("demo", False)
                self.assertFalse(ensure_pet_daemon("demo", cfg=DEFAULT_CONFIG))

                save_pet_enabled("demo", True)
                with (
                    mock.patch("mogmux.pet.sys.platform", "darwin"),
                    mock.patch("mogmux.pet.subprocess.Popen") as mock_popen,
                ):
                    self.assertTrue(ensure_pet_daemon("demo", cfg=DEFAULT_CONFIG))
                    mock_popen.assert_called_once()
                    args_called = mock_popen.call_args[0][0]
                    self.assertEqual(args_called[-2:], ["_pet", "demo"])

                    # When lock is held, ensure_pet_daemon does NOT spawn another process.
                    lock = _acquire_pet_lock("demo")
                    self.assertIsNotNone(lock)
                    try:
                        running, pid = _probe_pet_lock("demo")
                        self.assertTrue(running)
                        self.assertEqual(pid, os.getpid())
                        self.assertTrue(ensure_pet_daemon("demo", cfg=DEFAULT_CONFIG))
                        self.assertEqual(mock_popen.call_count, 1)

                        with mock.patch("mogmux.pet.os.kill") as mock_kill:
                            stop_pet_daemon("demo")
                            mock_kill.assert_called_once_with(os.getpid(), signal.SIGTERM)
                    finally:
                        assert lock is not None
                        lock.close()

                with mock.patch.dict(os.environ, {"MOGMUX_NO_PET_DAEMON": "1"}, clear=False):
                    self.assertFalse(ensure_pet_daemon("demo", cfg=DEFAULT_CONFIG))

    def test_run_pet_daemon_feeds_overlay_celebrates_and_hides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                save_pet_enabled("demo", True)
                fake_proc = _FakeOverlayProc()
                panes = [
                    {
                        "id": "1",
                        "is_plugin": False,
                        "is_focused": False,
                        "pane_x": 0,
                        "pane_y": 0,
                        "pane_columns": 80,
                        "pane_rows": 24,
                    }
                ]
                state_seq = [
                    [{"pane_id": "1", "status": "waiting"}],
                    [{"pane_id": "1", "status": "idle"}],
                    [{"pane_id": "1", "status": "idle"}],
                ]
                win_seq = [
                    (0.0, 0.0, 1000.0, 700.0),
                    (0.0, 0.0, 1000.0, 700.0),
                    None,
                ]
                times = iter([10.0, 10.5, 11.0, 11.5])
                with (
                    mock.patch("mogmux.pet.get_frontmost_window_if_owner", side_effect=win_seq),
                    mock.patch("mogmux.pet.query_wezterm_active_pane", return_value={"title": "demo | claude"}),
                    mock.patch("mogmux.pet.list_panes", return_value=panes),
                    mock.patch("mogmux.pet.list_tabs", return_value=[]),
                    mock.patch("mogmux.pet.list_pane_states", side_effect=state_seq),
                    mock.patch("mogmux.pet.time.monotonic", side_effect=lambda: next(times, 12.0)),
                    mock.patch("mogmux.pet.time.sleep"),
                ):
                    rc = run_pet_daemon(
                        "demo",
                        DEFAULT_CONFIG,
                        max_iterations=3,
                        spawn_overlay_fn=lambda _p: fake_proc,
                        binary_path=Path("/fake/pet"),
                    )

                self.assertEqual(rc, 0)
                self.assertTrue(fake_proc.stdin.closed)
                self.assertTrue(fake_proc.waited)
                sent = [json.loads(line) for line in fake_proc.stdin.lines]
                self.assertEqual(sent[0]["mood"], "alert")
                self.assertEqual(sent[0]["label"], "!")
                self.assertFalse(sent[0]["hide"])
                self.assertEqual(sent[1]["mood"], "celebrate")
                self.assertEqual(sent[1]["label"], "★")
                self.assertTrue(sent[2]["hide"])

    def test_run_pet_daemon_edge_cases_lock_missing_bin_and_session_gone(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                # 1. Missing binary returns 1 and releases flock
                with mock.patch("mogmux.pet.ensure_pet_binary", return_value=None):
                    self.assertEqual(run_pet_daemon("demo", DEFAULT_CONFIG), 1)
                self.assertEqual(_probe_pet_lock("demo"), (False, None))

                # 2. Already locked returns 0 immediately
                lock = _acquire_pet_lock("demo")
                self.assertIsNotNone(lock)
                try:
                    self.assertEqual(run_pet_daemon("demo", DEFAULT_CONFIG), 0)
                finally:
                    assert lock is not None
                    lock.close()

                # 3. Exits when session disappears 3 consecutive checks & hides on other session window
                save_pet_enabled("demo", True)
                fake_proc = _FakeOverlayProc()
                times = iter([0.0, 1.0, 6.0, 12.0, 18.0, 24.0])
                with (
                    mock.patch(
                        "mogmux.pet.get_frontmost_window_if_owner",
                        return_value=(0.0, 0.0, 1000.0, 700.0),
                    ),
                    mock.patch(
                        "mogmux.pet.query_wezterm_active_pane",
                        return_value={"title": "other-session | claude"},
                    ),
                    mock.patch("mogmux.pet.list_sessions", return_value=[("other-session", False)]),
                    mock.patch("mogmux.pet.time.monotonic", side_effect=lambda: next(times, 30.0)),
                    mock.patch("mogmux.pet.time.sleep"),
                ):
                    rc = run_pet_daemon(
                        "demo",
                        DEFAULT_CONFIG,
                        session_check_interval=5.0,
                        spawn_overlay_fn=lambda _p: fake_proc,
                        binary_path=Path("/fake/pet"),
                    )
                self.assertEqual(rc, 0)
                self.assertTrue(fake_proc.stdin.closed)
                sent = [json.loads(line) for line in fake_proc.stdin.lines]
                self.assertTrue(sent)
                self.assertTrue(all(item["hide"] for item in sent))

    def test_cli_on_off_toggle_status_once_and_hidden_pet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"MOGMUX_STATE_DIR": tmp, "MOGMUX_NO_PET_DAEMON": "1"},
                clear=False,
            ):
                # status --json
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["status", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                self.assertFalse(json.loads(out.getvalue())["enabled"])

                # toggle -> on
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["toggle", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                data_on = json.loads(out.getvalue())
                self.assertEqual(data_on["toggled_to"], "on")
                self.assertTrue(data_on["pet_enabled"])

                # toggle -> off
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["toggle", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                data_off = json.loads(out.getvalue())
                self.assertEqual(data_off["toggled_to"], "off")
                self.assertFalse(data_off["pet_enabled"])

                # on / off explicit
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["on", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(out.getvalue())["pet_enabled"])

                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["off", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                self.assertFalse(json.loads(out.getvalue())["pet_enabled"])

                # once --json + plain text
                with (
                    mock.patch(
                        "mogmux.pet.get_frontmost_window_if_owner",
                        return_value=(10.0, 20.0, 900.0, 600.0),
                    ),
                    mock.patch("mogmux.pet.query_wezterm_active_pane", return_value=None),
                    mock.patch("mogmux.pet.list_panes", return_value=[]),
                    mock.patch("mogmux.pet.list_tabs", return_value=[]),
                    mock.patch("mogmux.pet.list_pane_states", return_value=[]),
                ):
                    out = io.StringIO()
                    with redirect_stdout(out):
                        rc = main(["once", "-s", "demo", "--json"])
                    self.assertEqual(rc, 0)
                    once_data = json.loads(out.getvalue())
                    self.assertEqual(once_data["mood"], "idle")
                    self.assertEqual(len(once_data["ascii"]), 3)

                    out = io.StringIO()
                    with redirect_stdout(out):
                        rc = main(["once", "-s", "demo"])
                    self.assertEqual(rc, 0)
                    self.assertIn("mood=idle", out.getvalue())

                # Hidden _pet parser + cmd__pet
                parser = argparse.ArgumentParser()
                configure_hidden_pet_parser(parser)
                ns = parser.parse_args(["demo"])
                with mock.patch("mogmux.pet.run_pet_daemon", return_value=0) as mock_daemon:
                    self.assertEqual(cmd__pet(ns), 0)
                mock_daemon.assert_called_once()
                self.assertEqual(mock_daemon.call_args[0][0], "demo")

                # Public parser + invalid action guard
                pub = argparse.ArgumentParser()
                configure_pet_parser(pub)
                parsed = pub.parse_args(["status", "-s", "demo"])
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(cmd_pet(parsed), 0)

                bad_ns = argparse.Namespace(action="bogus", session="demo", json=False)
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(cmd_pet(bad_ns), 2)

    def test_64_animations_registry_and_trick_trigger(self) -> None:
        from mogmux.pet import PET_ANIMATION_GROUPS, PET_ANIMATIONS, PET_SOURCE_PATH, _consume_pet_trick

        self.assertEqual(len(PET_ANIMATIONS), 64)
        self.assertEqual(sum(len(v) for v in PET_ANIMATION_GROUPS.values()), 64)
        swift_src = PET_SOURCE_PATH.read_text(encoding="utf-8")
        for anim in PET_ANIMATIONS:
            self.assertIn(f'"{anim}"', swift_src)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                out_tricks = io.StringIO()
                with redirect_stdout(out_tricks):
                    rc = main(["tricks", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                t_data = json.loads(out_tricks.getvalue())
                self.assertEqual(t_data["count"], 64)
                self.assertEqual(set(t_data["groups"].keys()), {"idle", "working", "alert", "celebrate"})

                out_pick = io.StringIO()
                with redirect_stdout(out_pick):
                    rc2 = main(["trick", "ufo_abduct_beam", "-s", "demo", "--json"])
                self.assertEqual(rc2, 0)
                self.assertEqual(json.loads(out_pick.getvalue())["trick"], "ufo_abduct_beam")
                self.assertEqual(_consume_pet_trick("demo"), "ufo_abduct_beam")
                self.assertIsNone(_consume_pet_trick("demo"))

                out_rand = io.StringIO()
                with redirect_stdout(out_rand):
                    rc3 = main(["trick", "random", "-s", "demo", "--json"])
                self.assertEqual(rc3, 0)
                self.assertIn(json.loads(out_rand.getvalue())["trick"], PET_ANIMATIONS)

    def test_interactive_pet_cli_actions_and_daemon_event_flow(self) -> None:
        from mogmux.pet import _consume_pet_actions, queue_pet_action

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                # feed / play / say / pat / skin / mood / name / journal CLI
                for argv, key, val in (
                    (["feed", "coffee", "-s", "demo", "--json"], "snack", "coffee"),
                    (["play", "ball", "-s", "demo", "--json"], "toy", "ball"),
                    (["say", "ship", "it!", "-s", "demo", "--json"], "text", "ship it!"),
                    (["skin", "vapor", "-s", "demo", "--json"], "skin", "vapor"),
                    (["mood", "groover", "-s", "demo", "--json"], "chapter", "groover"),
                    (["name", "byte", "-s", "demo", "--json"], "name", "BYTE"),
                    (["pat", "-s", "demo", "--json"], "action", "pat"),
                ):
                    out = io.StringIO()
                    with redirect_stdout(out):
                        rc = main(argv)
                    self.assertEqual(rc, 0)
                    parsed = json.loads(out.getvalue())
                    self.assertTrue(parsed["ok"])
                    self.assertEqual(parsed[key], val)

                # Invalid choices return 2
                for bad_argv in (
                    ["feed", "bogus_snack", "-s", "demo", "--json"],
                    ["play", "bogus_toy", "-s", "demo", "--json"],
                    ["skin", "bogus_skin", "-s", "demo", "--json"],
                    ["mood", "bogus_mood", "-s", "demo", "--json"],
                    ["say", "-s", "demo", "--json"],
                ):
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(main(bad_argv), 2)

                # Journal CLI (both json and text)
                out_j = io.StringIO()
                with redirect_stdout(out_j):
                    self.assertEqual(main(["journal", "-s", "demo", "--json"]), 0)
                j_data = json.loads(out_j.getvalue())
                self.assertEqual(j_data["memory"]["name"], "BYTE")

                out_txt = io.StringIO()
                with redirect_stdout(out_txt):
                    self.assertEqual(main(["journal", "-s", "demo"]), 0)
                self.assertIn("CYBERPET JOURNAL :: BYTE", out_txt.getvalue())

                # Daemon consumes queued actions and emits them in overlay JSON payload
                _ = _consume_pet_actions("demo")  # clear queue first
                queue_pet_action("demo", {"action": "feed", "snack": "sushi"})
                queue_pet_action("demo", {"action": "say", "text": "HELLO"})

                save_pet_enabled("demo", True)
                fake_proc = _FakeOverlayProc()
                panes = [
                    {
                        "id": "1",
                        "is_plugin": False,
                        "is_focused": False,
                        "pane_x": 0,
                        "pane_y": 0,
                        "pane_columns": 80,
                        "pane_rows": 24,
                    }
                ]
                times = iter([10.0, 10.5, 11.0])
                with (
                    mock.patch(
                        "mogmux.pet.get_frontmost_window_if_owner",
                        return_value=(0.0, 0.0, 1000.0, 700.0),
                    ),
                    mock.patch(
                        "mogmux.pet.query_wezterm_active_pane",
                        return_value={"title": "demo | claude"},
                    ),
                    mock.patch("mogmux.pet.list_panes", return_value=panes),
                    mock.patch("mogmux.pet.list_tabs", return_value=[]),
                    mock.patch("mogmux.pet.list_pane_states", return_value=[]),
                    mock.patch("mogmux.pet.time.monotonic", side_effect=lambda: next(times, 12.0)),
                    mock.patch("mogmux.pet.time.sleep"),
                ):
                    rc = run_pet_daemon(
                        "demo",
                        DEFAULT_CONFIG,
                        max_iterations=1,
                        spawn_overlay_fn=lambda _p: fake_proc,
                        binary_path=Path("/fake/pet"),
                    )
                self.assertEqual(rc, 0)
                sent = [json.loads(line) for line in fake_proc.stdin.lines]
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0]["snack"], "sushi")
                self.assertEqual(sent[0]["whisper"], "HELLO")
                self.assertEqual(sent[0]["win_w"], 1000.0)

    def test_cli_quip_talk_and_long_say(self) -> None:
        from mogmux.pet import _consume_pet_actions, queue_pet_action
        from mogmux.pet_quips import PET_QUIPS, total_quip_count

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False):
                out_q = io.StringIO()
                with redirect_stdout(out_q):
                    rc = main(["quip", "idle", "-s", "demo", "--json"])
                self.assertEqual(rc, 0)
                q_data = json.loads(out_q.getvalue())
                self.assertEqual(q_data["category"], "idle")
                self.assertIn(q_data["quip"], PET_QUIPS["idle"])
                self.assertEqual(q_data["corpus_size"], total_quip_count())

                for mode_in, mode_expected in (("quiet", "quiet"), ("off", "off"), ("on", "normal"), ("chatty", "chatty")):
                    out_t = io.StringIO()
                    with redirect_stdout(out_t):
                        rc_t = main(["talk", mode_in, "-s", "demo", "--json"])
                    self.assertEqual(rc_t, 0)
                    self.assertEqual(json.loads(out_t.getvalue())["chatter"], mode_expected)

                # Multi-word long say (>20 chars) passes cleanly up to 88 chars
                long_msg = "PLAYER ONE READY! INSERT COIN TO CONTINUE GRINDING"
                out_s = io.StringIO()
                with redirect_stdout(out_s):
                    self.assertEqual(main(["say", long_msg, "-s", "demo", "--json"]), 0)
                self.assertEqual(json.loads(out_s.getvalue())["text"], long_msg)

                for bad_argv in (
                    ["quip", "bogus_cat", "-s", "demo", "--json"],
                    ["talk", "bogus_mode", "-s", "demo", "--json"],
                ):
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(main(bad_argv), 2)

                acts = _consume_pet_actions("demo")
                self.assertTrue(any(a["action"] == "quip" for a in acts))
                self.assertTrue(any(a["action"] == "talk" for a in acts))

                # Missile Command & Breakout game CLI modes (default missile, toggle, status, invalid) + daemon forwarding
                for argv_g, exp_mode in (
                    (["game", "-s", "demo", "--json"], "missile"),
                    (["game", "missile-auto", "-s", "demo", "--json"], "missile-auto"),
                    (["game", "breakout", "-s", "demo", "--json"], "breakout"),
                    (["game", "auto", "-s", "demo", "--json"], "auto"),
                    (["game", "stop", "-s", "demo", "--json"], "off"),
                ):
                    out_g = io.StringIO()
                    with redirect_stdout(out_g):
                        self.assertEqual(main(argv_g), 0)
                    self.assertEqual(json.loads(out_g.getvalue())["mode"], exp_mode)

                # Toggle switches off -> missile -> off cleanly
                out_t1 = io.StringIO()
                with redirect_stdout(out_t1):
                    self.assertEqual(main(["game", "toggle", "-s", "demo", "--json"]), 0)
                self.assertEqual(json.loads(out_t1.getvalue())["mode"], "missile")

                out_t2 = io.StringIO()
                with redirect_stdout(out_t2):
                    self.assertEqual(main(["game", "toggle", "-s", "demo", "--json"]), 0)
                self.assertEqual(json.loads(out_t2.getvalue())["mode"], "off")

                out_gs = io.StringIO()
                with redirect_stdout(out_gs):
                    self.assertEqual(main(["game", "status", "-s", "demo", "--json"]), 0)
                gs_data = json.loads(out_gs.getvalue())
                self.assertEqual(gs_data["game"], "missile")
                self.assertIn("missile", gs_data)
                self.assertIn("breakout", gs_data)

                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["game", "bogus_game", "-s", "demo", "--json"]), 2)

                _ = _consume_pet_actions("demo")
                queue_pet_action("demo", {"action": "game", "mode": "missile"})
                save_pet_enabled("demo", True)
                fake_proc = _FakeOverlayProc()
                panes = [
                    {
                        "id": "1",
                        "is_plugin": False,
                        "is_focused": False,
                        "pane_x": 0,
                        "pane_y": 0,
                        "pane_columns": 80,
                        "pane_rows": 24,
                    }
                ]
                times = iter([10.0, 10.5, 11.0])
                with (
                    mock.patch(
                        "mogmux.pet.get_frontmost_window_if_owner",
                        return_value=(0.0, 0.0, 1000.0, 700.0),
                    ),
                    mock.patch(
                        "mogmux.pet.query_wezterm_active_pane",
                        return_value={"title": "demo | claude"},
                    ),
                    mock.patch("mogmux.pet.list_panes", return_value=panes),
                    mock.patch("mogmux.pet.list_tabs", return_value=[]),
                    mock.patch("mogmux.pet.list_pane_states", return_value=[]),
                    mock.patch("mogmux.pet.time.monotonic", side_effect=lambda: next(times, 12.0)),
                    mock.patch("mogmux.pet.time.sleep"),
                ):
                    rc_d = run_pet_daemon(
                        "demo",
                        DEFAULT_CONFIG,
                        max_iterations=1,
                        spawn_overlay_fn=lambda _p: fake_proc,
                        binary_path=Path("/fake/pet"),
                    )
                self.assertEqual(rc_d, 0)
                sent_g = [json.loads(line) for line in fake_proc.stdin.lines]
                self.assertEqual(sent_g[0]["game"], "missile")
                self.assertEqual(len(sent_g[0]["cities"]), 1)
                self.assertEqual(sent_g[0]["cities"][0]["id"], "1")

    def test_window_for_session_rejects_other_wezterm_instances_and_spaces(self) -> None:
        win_rect = (0.0, 0.0, 1600.0, 1000.0)

        # Matching session title in CG window title shows pet without polling wezterm CLI.
        with (
            mock.patch(
                "mogmux.pet.get_frontmost_window_info_if_owner",
                return_value=(win_rect, "demo | 🔵 ● task"),
            ),
            mock.patch("mogmux.pet.query_wezterm_active_pane") as m_wt,
        ):
            rect, _cached, _ts = _window_for_session("demo", "WezTerm", None, -1.0, 10.0)
        self.assertEqual(rect, win_rect)
        m_wt.assert_not_called()

        # Non-Zellij WezTerm windows (e.g., ssh/hermes) must hide even if wezterm CLI returns demo.
        for bad_title in ("simsies@bigbox: ~", "hermes", "other | tab"):
            with (
                mock.patch(
                    "mogmux.pet.get_frontmost_window_info_if_owner",
                    return_value=(win_rect, bad_title),
                ),
                mock.patch(
                    "mogmux.pet.query_wezterm_active_pane",
                    return_value={"title": "demo | claude"},
                ),
            ):
                rect, _cached, _ts = _window_for_session("demo", "WezTerm", None, -1.0, 10.0)
            self.assertIsNone(rect, f"expected None for WezTerm title {bad_title!r}")

        # Empty CG title falls back to query_wezterm_active_pane and rejects non-matching/non-Zellij.
        for wt_title, expect_visible in (
            ("demo | claude", True),
            ("hermes", False),
            ("other | claude", False),
        ):
            with (
                mock.patch(
                    "mogmux.pet.get_frontmost_window_info_if_owner",
                    return_value=(win_rect, ""),
                ),
                mock.patch(
                    "mogmux.pet.query_wezterm_active_pane",
                    return_value={"title": wt_title},
                ),
            ):
                rect, _cached, _ts = _window_for_session("demo", "WezTerm", None, -1.0, 10.0)
            self.assertEqual(rect is not None, expect_visible)

        # No active pane info still allows display when CG title is blank (matches CLI once test).
        with (
            mock.patch(
                "mogmux.pet.get_frontmost_window_info_if_owner",
                return_value=(win_rect, ""),
            ),
            mock.patch("mogmux.pet.query_wezterm_active_pane", return_value=None),
        ):
            rect, _cached, _ts = _window_for_session("demo", "WezTerm", None, -1.0, 10.0)
        self.assertEqual(rect, win_rect)


if __name__ == "__main__":
    unittest.main()
