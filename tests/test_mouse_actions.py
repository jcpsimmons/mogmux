import argparse
import io
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.config import load_config
from panemog.mouse_actions import (
    clone_pane_at,
    cmd_clone_at,
    cmd_zoom_at,
    resolve_pane_at,
    zoom_pane_at,
)
from panemog.mouse_clear import (
    WEZTERM_BLOCK_END,
    WEZTERM_BLOCK_START,
    render_wezterm_block,
    setup_wezterm_config,
)
from panemog.state import load_pane_state, save_pane_state


SAMPLE_TABS = [
    {"tab_id": 0, "position": 0, "active": True, "are_floating_panes_visible": False},
    {"tab_id": 1, "position": 1, "active": False, "are_floating_panes_visible": False},
]

SAMPLE_PANES = [
    {
        "id": 99,
        "is_plugin": True,
        "is_floating": False,
        "is_suppressed": False,
        "pane_x": 0,
        "pane_y": 0,
        "pane_columns": 160,
        "pane_rows": 48,
        "tab_id": 0,
    },
    {
        "id": 1,
        "is_plugin": False,
        "is_floating": False,
        "is_suppressed": False,
        "is_focused": False,
        "is_fullscreen": False,
        "terminal_command": "/usr/local/bin/mog _pane --agent claude --slot 1 --cwd /tmp/proj-alpha",
        "title": "🟠 ✓ fix auth",
        "pane_x": 0,
        "pane_y": 0,
        "pane_columns": 80,
        "pane_rows": 24,
        "tab_id": 0,
    },
    {
        "id": 2,
        "is_plugin": False,
        "is_floating": False,
        "is_suppressed": False,
        "is_focused": True,
        "is_fullscreen": False,
        "terminal_command": "/bin/zsh",
        "title": "zsh",
        "pane_x": 80,
        "pane_y": 0,
        "pane_columns": 80,
        "pane_rows": 24,
        "tab_id": 0,
    },
    {
        "id": 3,
        "is_plugin": False,
        "is_floating": False,
        "is_suppressed": False,
        "is_focused": False,
        "is_fullscreen": False,
        "terminal_command": "/usr/local/bin/mog _pane --agent codex --slot 3 --cwd /tmp/My Repo",
        "title": "🟢 ● api work",
        "pane_x": 0,
        "pane_y": 24,
        "pane_columns": 80,
        "pane_rows": 24,
        "tab_id": 0,
    },
    {
        "id": 4,
        "is_plugin": False,
        "is_floating": True,
        "is_suppressed": False,
        "is_focused": False,
        "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 4 --cwd /tmp/float",
        "title": "floating pane",
        "pane_x": 20,
        "pane_y": 5,
        "pane_columns": 60,
        "pane_rows": 15,
        "tab_id": 0,
    },
    {
        "id": 10,
        "is_plugin": False,
        "is_floating": False,
        "is_suppressed": False,
        "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 1 --cwd /tmp/other-tab",
        "pane_x": 0,
        "pane_y": 0,
        "pane_columns": 160,
        "pane_rows": 48,
        "tab_id": 1,
    },
]


class MouseActionsTestBase(unittest.TestCase):
    def _isolated_env(self, stack: ExitStack) -> Path:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        env = {
            "PANEMOG_STATE_DIR": str(tmp / "state"),
            "PANEMOG_CONFIG": str(tmp / "missing.toml"),
            "ZELLIJ_SESSION_NAME": "",
        }
        stack.enter_context(mock.patch.dict(os.environ, env, clear=False))
        return tmp


class ResolvePaneAtTests(MouseActionsTestBase):
    def test_cell_hit_resolution_session_and_state(self) -> None:
        with ExitStack() as stack:
            self._isolated_env(stack)
            save_pane_state(
                "work-2",
                "1",
                {
                    "pane_id": "1",
                    "agent": "claude",
                    "status": "idle",
                    "title": "state title",
                    "cwd": "/tmp/from-state",
                },
            )
            mock_lp = stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )

            # Empty session falls back to session parsed from title
            hit1 = resolve_pane_at(
                "",
                col=10,
                row=5,
                pid=4242,
                title="work-2 | 🟠 ✓ fix auth",
            )
            self.assertIsNotNone(hit1)
            assert hit1 is not None
            mock_lp.assert_called_with("work-2")
            self.assertEqual(hit1["session"], "work-2")
            self.assertEqual(hit1["pane_id"], "terminal_1")
            self.assertEqual(hit1["norm_id"], "1")
            self.assertEqual(hit1["title"], "state title")
            self.assertTrue(hit1["is_agent"])
            self.assertEqual(hit1["pane"]["id"], 1)

            # Explicit session overrides title
            hit2 = resolve_pane_at(
                "explicit-sess",
                col=90,
                row=5,
                title="work-2 | Tab #1",
            )
            self.assertIsNotNone(hit2)
            assert hit2 is not None
            mock_lp.assert_called_with("explicit-sess")
            self.assertEqual(hit2["session"], "explicit-sess")
            self.assertEqual(hit2["pane_id"], "terminal_2")
            self.assertFalse(hit2["is_agent"])

            # Bottom-left pane & misses (outside grid, negative coords)
            hit3 = resolve_pane_at("work-2", col=10, row=30)
            self.assertIsNotNone(hit3)
            assert hit3 is not None
            self.assertEqual(hit3["pane_id"], "terminal_3")
            self.assertIsNone(resolve_pane_at("work-2", col=120, row=35))
            self.assertIsNone(resolve_pane_at("work-2", col=-1, row=0))

    def test_floating_and_fullscreen_resolution(self) -> None:
        tabs_floating = [
            {"tab_id": 0, "position": 0, "active": True, "are_floating_panes_visible": True}
        ]
        with ExitStack() as stack:
            self._isolated_env(stack)
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=tabs_floating)
            )
            hit = resolve_pane_at("panemog", col=30, row=10)
            self.assertIsNotNone(hit)
            assert hit is not None
            self.assertEqual(hit["pane_id"], "terminal_4")
            self.assertTrue(hit["is_floating"])


class ZoomPaneAtTests(MouseActionsTestBase):
    def test_zoom_focuses_clears_done_attention_and_toggles_fullscreen(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg = load_config(tmp / "missing.toml")
            save_pane_state(
                "panemog",
                "1",
                {
                    "pane_id": "1",
                    "agent": "claude",
                    "status": "idle",
                    "title": "ready task",
                    "cwd": "/tmp/proj-alpha",
                    "flash_token": "tok-done-1",
                    "flash_mode": "done",
                    "focus_source": "hover",
                },
            )
            calls: list[tuple[str, tuple[object, ...]]] = []

            def _focus(sess: str | None, pid: str) -> bool:
                calls.append(("focus", (sess, pid)))
                return True

            def _toggle(sess: str | None, pid: str | None = None) -> bool:
                calls.append(("toggle", (sess, pid)))
                return True

            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.focus_pane_id", side_effect=_focus)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.toggle_fullscreen", side_effect=_toggle)
            )
            mock_vis = stack.enter_context(
                mock.patch("panemog.mouse_actions.apply_attention_visual", return_value=True)
            )
            mock_ren = stack.enter_context(
                mock.patch("panemog.mouse_actions.rename_pane", return_value=True)
            )

            res = zoom_pane_at(cfg, col=10, row=5, title="panemog | Tab #1")

        self.assertTrue(res["ok"])
        self.assertEqual(res["action"], "zoom-at")
        self.assertEqual(res["session"], "panemog")
        self.assertEqual(res["pane_id"], "terminal_1")
        self.assertTrue(res["focused"])
        self.assertTrue(res["toggled"])
        self.assertFalse(res["was_fullscreen"])
        self.assertTrue(res["zoomed"])
        self.assertTrue(res["attention_cleared"])
        self.assertEqual(
            calls,
            [
                ("focus", ("panemog", "terminal_1")),
                ("toggle", ("panemog", "terminal_1")),
            ],
        )
        mock_vis.assert_called_once_with(
            cfg,
            "panemog",
            "terminal_1",
            "done",
            active=False,
            agent_name="claude",
            status="idle",
        )
        mock_ren.assert_called_once()
        with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp / "state")}, clear=False):
            st_after = load_pane_state("panemog", "1")
        self.assertNotIn("flash_token", st_after)
        self.assertNotIn("flash_mode", st_after)
        self.assertNotIn("focus_source", st_after)

    def test_zoom_preserves_waiting_attention_and_toggles_unzoom(self) -> None:
        fullscreen_panes = [
            {
                "id": 5,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "is_fullscreen": True,
                "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 1",
                "title": "🔵 ! approve",
                "pane_x": 0,
                "pane_y": 0,
                "pane_columns": 160,
                "pane_rows": 48,
                "tab_id": 0,
            }
        ]
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg = load_config(tmp / "missing.toml")
            save_pane_state(
                "panemog",
                "terminal_5",
                {
                    "pane_id": "terminal_5",
                    "agent": "agy",
                    "status": "waiting",
                    "title": "approve",
                    "flash_token": "tok-wait-5",
                    "flash_mode": "waiting",
                },
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=fullscreen_panes)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.focus_pane_id", return_value=True)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.toggle_fullscreen", return_value=True)
            )
            mock_vis = stack.enter_context(
                mock.patch("panemog.mouse_actions.apply_attention_visual")
            )

            res = zoom_pane_at(cfg, session="panemog", col=20, row=10)
            st_after = load_pane_state("panemog", "terminal_5")

        self.assertTrue(res["ok"])
        self.assertTrue(res["was_fullscreen"])
        self.assertFalse(res["zoomed"])
        self.assertFalse(res["attention_cleared"])
        mock_vis.assert_not_called()
        self.assertEqual(st_after.get("flash_mode"), "waiting")
        self.assertEqual(st_after.get("flash_token"), "tok-wait-5")

    def test_zoom_dry_run_and_error_paths(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg = load_config(tmp / "missing.toml")
            save_pane_state(
                "panemog",
                "1",
                {"pane_id": "1", "flash_token": "tok", "flash_mode": "done"},
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            mock_focus = stack.enter_context(
                mock.patch("panemog.mouse_actions.focus_pane_id")
            )
            mock_toggle = stack.enter_context(
                mock.patch("panemog.mouse_actions.toggle_fullscreen")
            )

            dry = zoom_pane_at(cfg, session="panemog", col=10, row=5, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertFalse(dry["focused"])
            self.assertFalse(dry["toggled"])
            self.assertFalse(dry["attention_cleared"])
            mock_focus.assert_not_called()
            mock_toggle.assert_not_called()
            self.assertEqual(load_pane_state("panemog", "1").get("flash_mode"), "done")

            # Missing cell
            miss = zoom_pane_at(cfg, session="panemog", col=999, row=999)
            self.assertFalse(miss["ok"])
            self.assertIn("No pane found", miss["error"])

            # focus_pane_id failure skips toggle_fullscreen
            mock_focus.return_value = False
            fail_focus = zoom_pane_at(cfg, session="panemog", col=10, row=5)
            self.assertFalse(fail_focus["ok"])
            self.assertFalse(fail_focus["focused"])
            mock_toggle.assert_not_called()

            # toggle_fullscreen failure
            mock_focus.return_value = True
            mock_toggle.return_value = False
            fail_toggle = zoom_pane_at(cfg, session="panemog", col=10, row=5)
            self.assertFalse(fail_toggle["ok"])
            self.assertTrue(fail_toggle["focused"])
            self.assertFalse(fail_toggle["toggled"])

    def test_cmd_zoom_at_cli_from_cursor_and_json(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            missing_cfg = str(tmp / "missing.toml")
            mock_lp = stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            # 160x48 cells across 1600x480pt (10x10pt cells) -> cursor (850, 50) hits col=85, row=5 (pane 2)
            stack.enter_context(
                mock.patch(
                    "panemog.mouse_actions.get_macos_mouse_and_window",
                    return_value=((850.0, 50.0), (0.0, 0.0, 1600.0, 480.0)),
                )
            )
            mock_focus = stack.enter_context(
                mock.patch("panemog.mouse_actions.focus_pane_id", return_value=True)
            )
            mock_toggle = stack.enter_context(
                mock.patch("panemog.mouse_actions.toggle_fullscreen", return_value=True)
            )

            out = io.StringIO()
            with redirect_stdout(out):
                rc = cmd_zoom_at(
                    argparse.Namespace(
                        from_cursor=True,
                        title="zoom-sess | zsh",
                        cols=160,
                        rows=48,
                        pane_px="3200x960",
                        win_px="3200x960",
                        dpi=144.0,
                        tab_bar="0",
                        tab_bar_bottom="0",
                        json=True,
                        config=missing_cfg,
                    )
                )

        self.assertEqual(rc, 0)
        mock_lp.assert_called_with("zoom-sess")
        mock_focus.assert_called_once_with("zoom-sess", "terminal_2")
        mock_toggle.assert_called_once_with("zoom-sess", "terminal_2")
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["pane_id"], "terminal_2")
        self.assertEqual(payload["col"], 85)
        self.assertEqual(payload["row"], 5)

        # Arg validation errors remain deterministic even if Divergence 3D sentinel is active
        err = io.StringIO()
        with mock.patch("panemog.divergence_zoom.is_diverge_3d_active", return_value=True), redirect_stderr(err):
            rc_conflict = cmd_zoom_at(
                argparse.Namespace(from_cursor=True, col=1, row=1, config=missing_cfg)
            )
            rc_missing = cmd_zoom_at(argparse.Namespace(config=missing_cfg))
        self.assertEqual(rc_conflict, 2)
        self.assertEqual(rc_missing, 2)

        with (
            mock.patch("panemog.divergence_zoom.is_diverge_3d_active", return_value=True),
            mock.patch("panemog.mouse_actions.zoom_pane_at") as mock_zpa,
        ):
            rc_suppressed = cmd_zoom_at(argparse.Namespace(col=1, row=1, config=missing_cfg))
        self.assertEqual(rc_suppressed, 0)
        mock_zpa.assert_not_called()


class ClonePaneAtTests(MouseActionsTestBase):
    def test_clone_pane_at_inspects_state_and_cmd_and_spawns(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg = load_config(tmp / "missing.toml")
            save_pane_state(
                "panemog",
                "1",
                {
                    "pane_id": "1",
                    "agent": "agy",
                    "status": "working",
                    "cwd": "/tmp/state-override",
                },
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.mouse_actions.new_pane", return_value=(True, "terminal_11"))
            )

            # Pane 1 has saved state overriding agent/cwd; 3 tiled panes in tab 0 -> slot 4
            res1 = clone_pane_at(
                cfg,
                session="panemog",
                col=10,
                row=5,
                panemog_bin="/usr/local/bin/mog",
            )
            self.assertTrue(res1["ok"])
            self.assertTrue(res1["spawned"])
            self.assertEqual(res1["source_pane_id"], "terminal_1")
            self.assertEqual(res1["cloned_pane_id"], "terminal_11")
            self.assertEqual(res1["agent"], "agy")
            self.assertEqual(res1["cwd"], "/tmp/state-override")
            self.assertEqual(res1["slot"], 4)
            mock_new.assert_called_once_with(
                "panemog",
                [
                    "/usr/local/bin/mog",
                    "_pane",
                    "--agent",
                    "agy",
                    "--slot",
                    "4",
                    "--cwd",
                    "/tmp/state-override",
                ],
                cwd="/tmp/state-override",
                name="○ agy · 4",
                floating=False,
            )

            # Pane 3 falls back to terminal_command with spaces in --cwd
            mock_new.reset_mock()
            res3 = clone_pane_at(
                cfg,
                session="panemog",
                col=10,
                row=30,
                panemog_bin="/usr/local/bin/mog",
            )
            self.assertTrue(res3["ok"])
            self.assertEqual(res3["agent"], "codex")
            self.assertEqual(res3["cwd"], "/tmp/My Repo")
            mock_new.assert_called_once_with(
                "panemog",
                [
                    "/usr/local/bin/mog",
                    "_pane",
                    "--agent",
                    "codex",
                    "--slot",
                    "4",
                    "--cwd",
                    "/tmp/My Repo",
                ],
                cwd="/tmp/My Repo",
                name="○ codex · 4",
                floating=False,
            )

    def test_clone_pane_at_dry_run_and_failures(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg = load_config(tmp / "missing.toml")
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            stack.enter_context(mock.patch("panemog.zellij.find_zellij", return_value=None))
            mock_new = stack.enter_context(mock.patch("panemog.mouse_actions.new_pane"))

            dry = clone_pane_at(
                cfg,
                session="alpha",
                col=10,
                row=5,
                dry_run=True,
                panemog_bin="/usr/local/bin/mog",
            )
            self.assertTrue(dry["ok"])
            self.assertFalse(dry["spawned"])
            self.assertTrue(dry["dry_run"])
            mock_new.assert_not_called()
            self.assertEqual(
                shlex.split(dry["dry_run_command"]),
                [
                    "zellij",
                    "--session",
                    "alpha",
                    "action",
                    "new-pane",
                    "--cwd",
                    "/tmp/proj-alpha",
                    "--name",
                    "○ claude · 4",
                    "--",
                    "/usr/local/bin/mog",
                    "_pane",
                    "--agent",
                    "claude",
                    "--slot",
                    "4",
                    "--cwd",
                    "/tmp/proj-alpha",
                ],
            )

            miss = clone_pane_at(cfg, session="alpha", col=500, row=500)
            self.assertFalse(miss["ok"])
            self.assertFalse(miss["spawned"])

            mock_new.return_value = (False, "session missing")
            fail = clone_pane_at(cfg, session="alpha", col=10, row=5)
            self.assertFalse(fail["ok"])
            self.assertFalse(fail["spawned"])
            self.assertIn("session missing", fail["error"])

    def test_cmd_clone_at_cli_and_optional_balance(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            missing_cfg = str(tmp / "missing.toml")
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.mouse_actions.new_pane", return_value=(True, "terminal_12"))
            )
            mock_bal = mock.Mock(return_value=0)

            out = io.StringIO()
            with redirect_stdout(out):
                rc = cmd_clone_at(
                    argparse.Namespace(
                        col=10,
                        row=5,
                        title="clone-sess | Tab #1",
                        json=True,
                        config=missing_cfg,
                    ),
                    panemog_bin="/usr/local/bin/mog",
                    balance_fn=mock_bal,
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["session"], "clone-sess")
            self.assertEqual(payload["cloned_pane_id"], "terminal_12")
            mock_bal.assert_called_once()

            # --no-balance skips balance_fn
            mock_bal.reset_mock()
            out_nb = io.StringIO()
            with redirect_stdout(out_nb):
                rc_nb = cmd_clone_at(
                    argparse.Namespace(
                        col=10,
                        row=5,
                        session="clone-sess",
                        no_balance=True,
                        config=missing_cfg,
                    ),
                    panemog_bin="/usr/local/bin/mog",
                    balance_fn=mock_bal,
                )
            self.assertEqual(rc_nb, 0)
            mock_bal.assert_not_called()
            self.assertEqual(mock_new.call_count, 2)
            self.assertIn("Cloned pane 1 -> claude pane terminal_12 (slot 4)", out_nb.getvalue())

            # --from-cursor + --agent + --floating + cross-module mouse_clear patch
            stack.enter_context(
                mock.patch(
                    "panemog.mouse_clear.get_macos_mouse_and_window",
                    return_value=((50.0, 50.0), (0.0, 0.0, 1600.0, 480.0)),
                )
            )
            out_fc = io.StringIO()
            with redirect_stdout(out_fc):
                rc_fc = cmd_clone_at(
                    argparse.Namespace(
                        from_cursor=True,
                        title="fc-sess | Tab #1",
                        cols=160,
                        rows=48,
                        pane_px="3200x960",
                        win_px="3200x960",
                        dpi=144.0,
                        tab_bar="0",
                        tab_bar_bottom="0",
                        agent="codex",
                        floating=True,
                        config=missing_cfg,
                    ),
                    panemog_bin="/usr/local/bin/mog",
                    balance_fn=mock_bal,
                )
            self.assertEqual(rc_fc, 0)
            mock_bal.assert_not_called()
            self.assertIn("Cloned pane 1 -> codex pane terminal_12 (floating)", out_fc.getvalue())
            self.assertTrue(mock_new.call_args.kwargs["floating"])

            # Bad CLI args -> rc=2
            with redirect_stderr(io.StringIO()):
                self.assertEqual(cmd_clone_at(argparse.Namespace(config=missing_cfg)), 2)
                self.assertEqual(
                    cmd_clone_at(
                        argparse.Namespace(from_cursor=True, col=1, row=1, config=missing_cfg)
                    ),
                    2,
                )

    def test_clone_direct_agent_command_and_untracked_shell_fallback(self) -> None:
        direct_panes = [
            {
                "id": 7,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "terminal_command": "env FOO=1 claude --resume",
                "pane_x": 0,
                "pane_y": 0,
                "pane_columns": 80,
                "pane_rows": 24,
                "tab_id": 2,
            },
            {
                "id": 8,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "terminal_command": "/bin/zsh",
                "pane_x": 80,
                "pane_y": 0,
                "pane_columns": 80,
                "pane_rows": 24,
                "tab_id": 2,
            },
        ]
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            cfg = load_config(tmp / "missing.toml")
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=direct_panes)
            )
            stack.enter_context(
                mock.patch(
                    "panemog.mouse_actions.list_tabs",
                    return_value=[{"tab_id": 2, "active": True, "are_floating_panes_visible": False}],
                )
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.os.getcwd", return_value="/tmp/fallback-dir")
            )
            stack.enter_context(
                mock.patch("panemog.clone_swap.os.getcwd", return_value="/tmp/fallback-dir")
            )
            mock_new = stack.enter_context(
                mock.patch("panemog.mouse_actions.new_pane", return_value=(True, "terminal_20"))
            )

            res_direct = clone_pane_at(
                cfg, session="panemog", col=10, row=5, panemog_bin="/usr/local/bin/mog"
            )
            self.assertTrue(res_direct["ok"])
            self.assertEqual(res_direct["agent"], "claude")
            self.assertEqual(res_direct["cwd"], "/tmp/fallback-dir")
            self.assertEqual(res_direct["slot"], 3)

            res_shell = clone_pane_at(
                cfg, session="panemog", col=90, row=5, panemog_bin="/usr/local/bin/mog"
            )
            self.assertTrue(res_shell["ok"])
            self.assertEqual(res_shell["agent"], "agy")
            self.assertEqual(res_shell["cwd"], "/tmp/fallback-dir")
            self.assertEqual(mock_new.call_count, 2)

    def test_zoom_text_output_and_runtime_error_resilience(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            missing_cfg = str(tmp / "missing.toml")
            cfg = load_config(tmp / "missing.toml")
            save_pane_state(
                "panemog",
                "1",
                {"pane_id": "1", "agent": "claude", "status": "idle", "flash_mode": "done"},
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_panes", return_value=SAMPLE_PANES)
            )
            stack.enter_context(
                mock.patch("panemog.mouse_actions.list_tabs", return_value=SAMPLE_TABS)
            )
            stack.enter_context(
                mock.patch("panemog.zellij.focus_pane_id", return_value=True)
            )
            stack.enter_context(
                mock.patch("panemog.zellij.toggle_fullscreen", return_value=True)
            )
            # Even if visual/rename fail with RuntimeError, zoom succeeds
            stack.enter_context(
                mock.patch(
                    "panemog.mouse_actions.apply_attention_visual",
                    side_effect=RuntimeError("no zellij"),
                )
            )
            stack.enter_context(
                mock.patch(
                    "panemog.mouse_actions.rename_pane",
                    side_effect=RuntimeError("no zellij"),
                )
            )

            out_live = io.StringIO()
            with redirect_stdout(out_live):
                rc_live = cmd_zoom_at(
                    argparse.Namespace(col=10, row=5, config=missing_cfg)
                )
            self.assertEqual(rc_live, 0)
            self.assertIn("Focused and zoomed terminal_1", out_live.getvalue())

            out_dry = io.StringIO()
            with redirect_stdout(out_dry):
                rc_dry = cmd_zoom_at(
                    argparse.Namespace(col=10, row=5, dry_run=True, config=missing_cfg)
                )
            self.assertEqual(rc_dry, 0)
            self.assertIn("[dry-run] Would focus and toggle zoom on terminal_1", out_dry.getvalue())

            # RuntimeError from list_panes surfaces cleanly
            stack.enter_context(
                mock.patch(
                    "panemog.mouse_actions.list_panes",
                    side_effect=RuntimeError("zellij missing"),
                )
            )
            err_res = zoom_pane_at(cfg, session="panemog", col=10, row=5)
            self.assertFalse(err_res["ok"])
            self.assertIn("zellij missing", err_res["error"])


class WeztermMultiBindingLuaTests(unittest.TestCase):
    def test_render_and_setup_temp_wezterm_lua_install_upgrade_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lua_path = Path(tmp) / "wezterm.lua"

            # Legacy v0.4 block gets cleanly upgraded to 3 mouse bindings
            legacy = (
                'local wezterm = require("wezterm")\n'
                "local my_cfg = wezterm.config_builder()\n"
                "my_cfg.font_size = 14\n\n"
                f"{WEZTERM_BLOCK_START}\n"
                'my_cfg.mouse_bindings = my_cfg.mouse_bindings or {}\n'
                "-- old block\n"
                f"{WEZTERM_BLOCK_END}\n\n"
                "return my_cfg\n"
            )
            lua_path.write_text(legacy, encoding="utf-8")

            changed, msg = setup_wezterm_config(lua_path, mog_bin="/opt/bin/mog")
            self.assertTrue(changed)
            self.assertIn(str(lua_path), msg)
            content = lua_path.read_text(encoding="utf-8")

            self.assertEqual(content.count(WEZTERM_BLOCK_START), 1)
            self.assertEqual(content.count(WEZTERM_BLOCK_END), 1)
            self.assertIn("my_cfg.font_size = 14", content)
            self.assertIn("my_cfg.mouse_bindings = my_cfg.mouse_bindings or {}", content)
            self.assertIn("table.insert(my_cfg.mouse_bindings,", content)
            self.assertIn('button = "Right"', content)
            self.assertIn('button = "Middle"', content)
            self.assertIn('mods = "NONE"', content)
            self.assertIn('mods = "SHIFT"', content)
            self.assertIn('"clear-at"', content)
            self.assertIn('"zoom-at"', content)
            self.assertIn('"clone-at"', content)
            self.assertLess(content.index(WEZTERM_BLOCK_END), content.index("return my_cfg"))

            # Idempotent on repeat run
            changed_again, _ = setup_wezterm_config(lua_path, mog_bin="/opt/bin/mog")
            self.assertFalse(changed_again)
            self.assertEqual(lua_path.read_text(encoding="utf-8"), content)

            # Remove leaves base config intact without panemog block
            removed, _ = setup_wezterm_config(lua_path, remove=True)
            self.assertTrue(removed)
            after_remove = lua_path.read_text(encoding="utf-8")
            self.assertNotIn(WEZTERM_BLOCK_START, after_remove)
            self.assertIn("my_cfg.font_size = 14", after_remove)
            self.assertIn("return my_cfg", after_remove)

    def test_generated_wezterm_lua_executes_all_three_bindings_in_lua(self) -> None:
        lua_bin = shutil.which("lua")
        if not lua_bin:
            self.skipTest("lua interpreter not installed")

        with tempfile.TemporaryDirectory() as tmp:
            lua_path = Path(tmp) / "wezterm.lua"
            changed, _ = setup_wezterm_config(lua_path, mog_bin="/opt/bin/mog")
            self.assertTrue(changed)

            # Execute generated wezterm.lua with a stub wezterm module and inspect mouse_bindings
            harness = Path(tmp) / "harness.lua"
            harness.write_text(
                f"""
local spawned = {{}}
local nops = 0
local scrolled = 0
local wezterm = {{
  config_builder = function() return {{}} end,
  action = {{ Nop = "NOP", ScrollByCurrentEventWheelDelta = "SCROLL" }},
  action_callback = function(fn) return fn end,
  background_child_process = function(cmd) table.insert(spawned, cmd) end,
}}
package.loaded["wezterm"] = wezterm

local cfg = dofile({json.dumps(str(lua_path))})
assert(#cfg.mouse_bindings == 7, "expected 7 mouse_bindings entries, got " .. tostring(#cfg.mouse_bindings))

local fake_window = {{
  get_dimensions = function() return {{ pixel_width = 3200, pixel_height = 1800, dpi = 144 }} end,
  effective_config = function() return {{ enable_tab_bar = true, tab_bar_at_bottom = false }} end,
  perform_action = function(_, act, _)
    if act == "NOP" then nops = nops + 1 end
    if act == "SCROLL" then scrolled = scrolled + 1 end
  end,
}}
local zellij_pane = {{
  get_foreground_process_name = function() return "/opt/homebrew/bin/zellij" end,
  get_dimensions = function() return {{ cols = 160, viewport_rows = 48, pixel_width = 3200, pixel_height = 1760 }} end,
  get_title = function() return "panemog | Tab #1" end,
}}
local diverge_pane = {{
  get_foreground_process_name = function() return "/opt/homebrew/bin/zellij" end,
  get_dimensions = function() return {{ cols = 160, viewport_rows = 48, pixel_width = 3200, pixel_height = 1760 }} end,
  get_title = function() return "diverge | Tab #1" end,
}}
local shell_pane = {{
  get_foreground_process_name = function() return "/bin/zsh" end,
  get_dimensions = function() return {{ cols = 80, viewport_rows = 24, pixel_width = 800, pixel_height = 240 }} end,
  get_title = function() return "zsh" end,
}}

local function find_binding(kind, button, mods)
  for _, b in ipairs(cfg.mouse_bindings) do
    local b_btn = b.event[kind] and b.event[kind].button
    local match_btn = (b_btn == button) or (type(b_btn) == "table" and b_btn.WheelDown ~= nil and button == "WheelDown")
    if match_btn and b.mods == mods and b.mouse_reporting == true then
      return b
    end
  end
  error("missing binding: " .. kind .. " " .. button .. " " .. mods)
end

find_binding("Down", "Right", "NONE").action(fake_window, zellij_pane)
find_binding("Up", "Right", "NONE").action(fake_window, zellij_pane)
find_binding("Down", "Middle", "NONE").action(fake_window, zellij_pane)
find_binding("Up", "Middle", "NONE").action(fake_window, zellij_pane)
find_binding("Down", "Right", "SHIFT").action(fake_window, zellij_pane)
find_binding("Up", "Right", "SHIFT").action(fake_window, zellij_pane)
find_binding("Down", "WheelDown", "SUPER").action(fake_window, zellij_pane)
find_binding("Down", "WheelDown", "SUPER").action(fake_window, diverge_pane)

-- Middle-click inside diverge session skips mog zoom-at so 3D pan stays local
find_binding("Down", "Middle", "NONE").action(fake_window, diverge_pane)

-- Non-zellij panes are ignored on both Down and Up
find_binding("Down", "Middle", "NONE").action(fake_window, shell_pane)
find_binding("Up", "Middle", "NONE").action(fake_window, shell_pane)

assert(#spawned == 4, "expected 4 spawned commands, got " .. tostring(#spawned))
assert(nops == 3, "expected 3 Nop actions, got " .. tostring(nops))
assert(scrolled == 1, "expected 1 fallback scroll action, got " .. tostring(scrolled))
assert(spawned[4][2] == "diverge" and spawned[4][3] == "zoom-out" and spawned[4][5] == "diverge")
for i = 1, 3 do
  local cmd = spawned[i]
  assert(cmd[1] == "/opt/bin/mog")
  print(i .. ":" .. cmd[2] .. ":" .. cmd[3] .. ":" .. cmd[5])
end
""",
                encoding="utf-8",
            )

            proc = subprocess.run(
                [lua_bin, str(harness)],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
            self.assertEqual(
                proc.stdout.strip().splitlines(),
                [
                    "1:clear-at:--from-cursor:panemog | Tab #1",
                    "2:zoom-at:--from-cursor:panemog | Tab #1",
                    "3:clone-at:--from-cursor:panemog | Tab #1",
                ],
            )

            # Direct render_wezterm_block check
            rendered = render_wezterm_block("custom", "/usr/local/bin/mog")
            self.assertIn("custom.mouse_bindings", rendered)
            self.assertIn('"zoom-at"', rendered)
            self.assertIn('"clone-at"', rendered)


if __name__ == "__main__":
    unittest.main()
