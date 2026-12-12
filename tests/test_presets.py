import argparse
import io
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from panemog.cli import main
from panemog.config import DEFAULT_CONFIG_TOML, load_config
from panemog.presets import (
    apply_preset_to_config,
    cmd_preset,
    delete_preset_from_toml,
    get_preset,
    list_presets,
    save_preset_to_toml,
    snapshot_active_tab,
    validate_preset_name,
)
from panemog.state import save_pane_state


class PresetHelpersTests(unittest.TestCase):
    def test_validate_preset_name(self) -> None:
        self.assertEqual(validate_preset_name("video"), "video")
        self.assertEqual(validate_preset_name("my-work_01"), "my-work_01")
        for bad in ("", "a.b", "a b", "a/b", "[x]", "ok\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_preset_name(bad)

    def test_list_and_get_preset(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.assertEqual(cfg["presets"], {})
        self.assertEqual(list_presets(cfg), {})
        with self.assertRaises(KeyError):
            get_preset(cfg, "missing")

        cfg["presets"]["video"] = {"session": "video", "rows": [["agy", "claude"]]}
        self.assertIn("video", list_presets(cfg))
        self.assertEqual(get_preset(cfg, "video")["session"], "video")

    def test_apply_preset_to_config_deep_copies_and_applies_options(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        cfg["presets"]["video"] = {
            "session": "video",
            "rows": [["agy", "agy", "agy"], ["claude", "claude"]],
            "slot_cwds": ["/tmp/movies", "/tmp/proj"],
            "pane_tint": True,
            "frame_style": "titles",
        }
        updated, slot_cwds, preset_session = apply_preset_to_config(cfg, "video")

        self.assertEqual(
            updated["grid"]["rows"],
            [["agy", "agy", "agy"], ["claude", "claude"]],
        )
        self.assertTrue(updated["grid"]["pane_tint"])
        self.assertEqual(updated["grid"]["frame_style"], "titles")
        self.assertEqual(slot_cwds, ["/tmp/movies", "/tmp/proj"])
        self.assertEqual(preset_session, "video")
        # Original config remains untouched.
        self.assertFalse(cfg["grid"]["pane_tint"])
        self.assertEqual(cfg["grid"]["frame_style"], "full")
        self.assertEqual(len(cfg["grid"]["rows"][1]), 3)

    def test_apply_preset_minimal_and_errors(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        cfg["presets"]["mini"] = {"rows": [["codex"]]}
        updated, slot_cwds, preset_session = apply_preset_to_config(cfg, "mini")
        self.assertEqual(updated["grid"]["rows"], [["codex"]])
        self.assertIsNone(slot_cwds)
        self.assertIsNone(preset_session)
        self.assertFalse(updated["grid"]["pane_tint"])

        with self.assertRaises(KeyError):
            apply_preset_to_config(cfg, "unknown")

        cfg["presets"]["bad_frame"] = {"rows": [["agy"]], "frame_style": "bogus"}
        with self.assertRaises(ValueError):
            apply_preset_to_config(cfg, "bad_frame")

        cfg["presets"]["bad_rows"] = {"rows": []}
        with self.assertRaises(ValueError):
            apply_preset_to_config(cfg, "bad_rows")


class SnapshotTests(unittest.TestCase):
    def test_snapshot_active_tab_groups_rows_and_infers_agent_and_cwd(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        panes = [
            # Plugin bar, floating pane, suppressed pane, and other tab pane must be ignored.
            {
                "id": 90,
                "is_plugin": True,
                "is_floating": False,
                "is_suppressed": False,
                "pane_x": 0,
                "pane_y": 80,
                "tab_id": 0,
            },
            {
                "id": 91,
                "is_plugin": False,
                "is_floating": True,
                "is_suppressed": False,
                "pane_x": 10,
                "pane_y": 10,
                "tab_id": 0,
            },
            {
                "id": 92,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": True,
                "pane_x": 0,
                "pane_y": 0,
                "tab_id": 0,
            },
            {
                "id": 93,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "pane_x": 0,
                "pane_y": 0,
                "tab_id": 1,
            },
            # Active tab panes intentionally out of order.
            # Row 1 (y=40): left (x=0) from state, right (x=100) fallback to agy + os.getcwd()
            {
                "id": 4,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "pane_x": 100,
                "pane_y": 40,
                "terminal_command": None,
                "tab_id": 0,
            },
            {
                "id": 3,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "pane_x": 0,
                "pane_y": 40,
                "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 3 --cwd /tmp/ignored",
                "tab_id": 0,
            },
            # Row 0 (y=0): left (x=0) from terminal_command (with spaces in cwd), middle (x=80) from state, right (x=160) from terminal_command
            {
                "id": 2,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "pane_x": 160,
                "pane_y": 0,
                "terminal_command": "/usr/local/bin/panemog _pane --agent claude --slot 3 --cwd /Users/simsies/github/callbridge --frame-style full",
                "tab_id": 0,
            },
            {
                "id": 0,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "is_focused": True,
                "pane_x": 0,
                "pane_y": 0,
                "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 1 --cwd /tmp/My Project --frame-style full",
                "tab_id": 0,
            },
            {
                "id": 1,
                "is_plugin": False,
                "is_floating": False,
                "is_suppressed": False,
                "pane_x": 80,
                "pane_y": 0,
                "terminal_command": None,
                "tab_id": 0,
            },
        ]
        states = [
            {"pane_id": "terminal_1", "agent": "codex", "cwd": "/tmp/from-state"},
            {"pane_id": "3", "agent": "claude", "cwd": "/tmp/state-wins"},
        ]
        snap = snapshot_active_tab("video", cfg, panes=panes, states=states)
        self.assertEqual(snap["session"], "video")
        self.assertEqual(
            snap["rows"],
            [
                ["agy", "codex", "claude"],
                ["claude", "agy"],
            ],
        )
        self.assertEqual(
            snap["slot_cwds"],
            [
                "/tmp/My Project",
                "/tmp/from-state",
                "/Users/simsies/github/callbridge",
                "/tmp/state-wins",
                os.getcwd(),
            ],
        )

    def test_snapshot_reads_state_dir_and_mocked_zellij(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}):
                save_pane_state(
                    "work",
                    "terminal_10",
                    {"pane_id": "terminal_10", "agent": "claude", "cwd": "/tmp/repo-a"},
                )
                cfg = load_config(Path("/nonexistent/panemog-config.toml"))
                panes = [
                    {
                        "id": 10,
                        "is_plugin": False,
                        "is_floating": False,
                        "is_suppressed": False,
                        "pane_x": 0,
                        "pane_y": 0,
                        "tab_id": 5,
                    },
                    {
                        "id": 11,
                        "is_plugin": False,
                        "is_floating": False,
                        "is_suppressed": False,
                        "pane_x": 0,
                        "pane_y": 0,
                        "tab_id": 6,
                    },
                ]
                with (
                    patch("panemog.presets.current_tab_info", return_value={"tab_id": 5}),
                    patch("panemog.presets.list_panes", return_value=panes),
                ):
                    snap = snapshot_active_tab("work", cfg)

        self.assertEqual(
            snap,
            {
                "session": "work",
                "rows": [["claude"]],
                "slot_cwds": ["/tmp/repo-a"],
            },
        )


class TomlPersistenceTests(unittest.TestCase):
    def test_save_append_and_overwrite_preserves_comments_and_roundtrips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                DEFAULT_CONFIG_TOML
                + '\n# Keep this custom comment\n[agents.custom]\ncommand = ["custom"]\n',
                encoding="utf-8",
            )

            video_preset = {
                "session": "video",
                "rows": [["agy", "agy", "agy"], ["claude", "claude"]],
                "slot_cwds": ["/Users/simsies/Movies", "/tmp/dir \"quoted\""],
                "pane_tint": True,
                "frame_style": "titles",
            }
            save_preset_to_toml(cfg_path, "video", video_preset)

            # Append a second preset and then overwrite the first preset.
            other_preset = {
                "session": "code",
                "rows": [["codex", "claude"]],
                "slot_cwds": ["/tmp/a", "/tmp/b"],
            }
            save_preset_to_toml(cfg_path, "code", other_preset)

            updated_video = {
                "session": "video-v2",
                "rows": [["agy", "claude"]],
                "slot_cwds": ["/tmp/v1", "/tmp/v2"],
            }
            save_preset_to_toml(cfg_path, "video", updated_video)

            text = cfg_path.read_text(encoding="utf-8")
            self.assertIn("# Keep this custom comment", text)
            self.assertIn("# drop to an interactive shell if an agent exits", text)
            self.assertEqual(text.count("[presets.video]"), 1)
            self.assertEqual(text.count("[presets.code]"), 1)

            parsed = tomllib.loads(text)
            self.assertEqual(parsed["presets"]["video"], updated_video)
            self.assertEqual(parsed["presets"]["code"], other_preset)
            self.assertEqual(parsed["agents"]["custom"]["command"], ["custom"])

            loaded = load_config(cfg_path)
            self.assertEqual(loaded["presets"]["video"]["session"], "video-v2")
            self.assertEqual(loaded["presets"]["code"]["rows"], [["codex", "claude"]])

    def test_overwrite_middle_section_preserves_following_section_comment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '# Top comment\n[grid]\nsession = "panemog"\n\n'
                '[presets.alpha]\nsession = "a"\nrows = [\n  ["agy"],\n]\n\n'
                '# Comment belonging to beta\n[presets.beta]\nsession = "b"\nrows = [["claude"]]\n',
                encoding="utf-8",
            )

            save_preset_to_toml(
                cfg_path,
                "alpha",
                {"session": "a2", "rows": [["codex"]], "slot_cwds": ["/tmp/c"]},
            )
            text = cfg_path.read_text(encoding="utf-8")
            self.assertIn("# Top comment", text)
            self.assertIn("# Comment belonging to beta", text)
            parsed = tomllib.loads(text)
            self.assertEqual(parsed["presets"]["alpha"]["session"], "a2")
            self.assertEqual(parsed["presets"]["beta"]["session"], "b")

    def test_save_creates_parent_and_rejects_toml_conflict_without_corrupting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            new_cfg = Path(tmp) / "nested" / "config.toml"
            save_preset_to_toml(new_cfg, "solo", {"session": "solo", "rows": [["agy"]]})
            self.assertTrue(new_cfg.is_file())
            self.assertEqual(load_config(new_cfg)["presets"]["solo"]["rows"], [["agy"]])

            bad_cfg = Path(tmp) / "conflict.toml"
            original = 'presets = "not-a-table"\n'
            bad_cfg.write_text(original, encoding="utf-8")
            with self.assertRaises(tomllib.TOMLDecodeError):
                save_preset_to_toml(bad_cfg, "solo", {"rows": [["agy"]]})
            self.assertEqual(bad_cfg.read_text(encoding="utf-8"), original)

    def test_delete_preset_from_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            self.assertFalse(delete_preset_from_toml(cfg_path, "missing"))

            cfg_path.write_text(
                '# Header comment\n[grid]\nsession = "panemog"\n\n'
                '[presets.video]\nsession = "video"\nrows = [\n  ["agy", "agy"],\n]\n\n'
                '# Keep beta comment\n[presets.video2]\nsession = "video2"\nrows = [["claude"]]\n',
                encoding="utf-8",
            )
            self.assertFalse(delete_preset_from_toml(cfg_path, "nope"))
            self.assertTrue(delete_preset_from_toml(cfg_path, "video"))

            text = cfg_path.read_text(encoding="utf-8")
            self.assertNotIn("[presets.video]", text)
            self.assertIn("[presets.video2]", text)
            self.assertIn("# Header comment", text)
            self.assertIn("# Keep beta comment", text)
            parsed = tomllib.loads(text)
            self.assertNotIn("video", parsed["presets"])
            self.assertIn("video2", parsed["presets"])

    def test_toml_scanner_ignores_brackets_inside_multiline_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text(
                '[grid]\nsession = "panemog"\n'
                'note = """\n[presets.video]\nsession = "fake"\n"""\n\n'
                '[presets.video]\nsession = "real"\nrows = [\n  ["agy"],\n]\n',
                encoding="utf-8",
            )
            self.assertTrue(delete_preset_from_toml(cfg_path, "video"))
            text = cfg_path.read_text(encoding="utf-8")
            self.assertIn('note = """\n[presets.video]\nsession = "fake"\n"""', text)
            parsed = tomllib.loads(text)
            self.assertNotIn("video", parsed.get("presets", {}))


class PresetCliTests(unittest.TestCase):
    def test_cli_preset_list_show_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text("[grid]\nsession = \"panemog\"\n", encoding="utf-8")

            # Empty list
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--config", str(cfg_path), "preset", "list"])
            self.assertEqual(rc, 0)
            self.assertIn("No presets configured", out.getvalue())

            save_preset_to_toml(
                cfg_path,
                "video",
                {
                    "session": "video",
                    "rows": [["agy", "agy"], ["claude"]],
                    "slot_cwds": ["/tmp/1", "/tmp/2", "/tmp/3"],
                },
            )

            # Table list + JSON list
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["preset", "list", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertIn("video", out.getvalue())
            self.assertIn("2+1", out.getvalue())

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["preset", "list", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(
                json.loads(out.getvalue())["presets"]["video"]["session"], "video"
            )

            # Show TOML + JSON + missing
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["preset", "show", "video", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertIn("[presets.video]", out.getvalue())

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["preset", "show", "video", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            show_data = json.loads(out.getvalue())
            self.assertEqual(show_data["name"], "video")
            self.assertEqual(show_data["rows"], [["agy", "agy"], ["claude"]])

            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["preset", "show", "missing", "--config", str(cfg_path)])
            self.assertEqual(rc, 1)

            # Delete existing + missing
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["preset", "delete", "video", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(load_config(cfg_path)["presets"], {})

            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["preset", "delete", "video", "--config", str(cfg_path)])
            self.assertEqual(rc, 1)

    def test_cli_preset_save_dry_run_and_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text('[grid]\nsession = "work"\n', encoding="utf-8")
            state_dir = Path(tmp) / "state"
            panes = [
                {
                    "id": 1,
                    "is_plugin": False,
                    "is_floating": False,
                    "is_suppressed": False,
                    "pane_x": 0,
                    "pane_y": 0,
                    "terminal_command": "/usr/local/bin/mog _pane --agent agy --slot 1 --cwd /tmp/dir-a",
                    "tab_id": 0,
                },
                {
                    "id": 2,
                    "is_plugin": False,
                    "is_floating": False,
                    "is_suppressed": False,
                    "pane_x": 0,
                    "pane_y": 20,
                    "terminal_command": "/usr/local/bin/mog _pane --agent claude --slot 2 --cwd /tmp/dir-b",
                    "tab_id": 0,
                },
            ]

            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(state_dir)}),
                patch("panemog.presets.current_tab_info", return_value={"tab_id": 0}),
                patch("panemog.presets.list_panes", return_value=panes),
            ):
                # Dry-run does not modify config.toml
                dry_out = io.StringIO()
                with redirect_stdout(dry_out):
                    rc = main(
                        ["preset", "save", "dev", "-s", "work", "--config", str(cfg_path), "--dry-run"]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("[presets.dev]", dry_out.getvalue())
                self.assertEqual(load_config(cfg_path)["presets"], {})

                # Actual save persists preset
                save_out = io.StringIO()
                with redirect_stdout(save_out):
                    rc = main(["preset", "save", "dev", "-s", "work", "--config", str(cfg_path)])
                self.assertEqual(rc, 0)
                self.assertIn("Saved preset 'dev'", save_out.getvalue())

            saved = load_config(cfg_path)["presets"]["dev"]
            self.assertEqual(saved["session"], "work")
            self.assertEqual(saved["rows"], [["agy"], ["claude"]])
            self.assertEqual(saved["slot_cwds"], ["/tmp/dir-a", "/tmp/dir-b"])

            # Empty active tab returns error without saving
            err = io.StringIO()
            with (
                patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(state_dir)}),
                patch("panemog.presets.current_tab_info", return_value={"tab_id": 0}),
                patch("panemog.presets.list_panes", return_value=[]),
                redirect_stderr(err),
            ):
                rc = main(["preset", "save", "empty", "--config", str(cfg_path)])
            self.assertEqual(rc, 1)
            self.assertNotIn("empty", load_config(cfg_path)["presets"])

    def test_cli_launch_with_preset_dry_run_and_run_subcommand(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            dir_a = Path(tmp) / "movies"
            dir_b = Path(tmp) / "repo"
            dir_a.mkdir()
            dir_b.mkdir()
            save_preset_to_toml(
                cfg_path,
                "video",
                {
                    "session": "video",
                    "rows": [["agy", "agy"], ["claude"]],
                    "slot_cwds": [str(dir_a), str(dir_b), str(dir_a)],
                    "pane_tint": True,
                    "frame_style": "titles",
                },
            )

            # Top-level mog --preset video --dry-run
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--preset", "video", "--dry-run", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            kdl = out.getvalue()
            self.assertIn('split_direction="horizontal"', kdl)
            self.assertEqual(kdl.count('split_direction="vertical"'), 1)
            self.assertIn('"--agent" "agy" "--slot" "1"', kdl)
            self.assertIn('"--agent" "claude" "--slot" "3"', kdl)
            self.assertIn(f'"--cwd" "{dir_a.resolve()}"', kdl)
            self.assertIn(f'"--cwd" "{dir_b.resolve()}"', kdl)
            self.assertIn('"--frame-style" "titles"', kdl)

            # Subcommand mog launch --preset video --dry-run
            out_launch = io.StringIO()
            with redirect_stdout(out_launch):
                rc = main(["launch", "--preset", "video", "--dry-run", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(out_launch.getvalue(), kdl)

            # Subcommand mog preset run video --dry-run
            out_run = io.StringIO()
            with redirect_stdout(out_run):
                rc = main(["preset", "run", "video", "--dry-run", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(out_run.getvalue(), kdl)

            # Unknown preset errors cleanly
            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["--preset", "missing", "--dry-run", "--config", str(cfg_path)])
            self.assertEqual(rc, 1)
            self.assertIn("not found", err.getvalue())

            # CLI flags (--agents, --slot-cwd, -s) override preset defaults
            dir_c = Path(tmp) / "override"
            dir_c.mkdir()
            out_override = io.StringIO()
            with redirect_stdout(out_override):
                rc = main(
                    [
                        "--preset",
                        "video",
                        "-s",
                        "override-sess",
                        "--agents",
                        "codex:1",
                        "--slot-cwd",
                        str(dir_c),
                        "--dry-run",
                        "--config",
                        str(cfg_path),
                    ]
                )
            self.assertEqual(rc, 0)
            kdl_ov = out_override.getvalue()
            self.assertEqual(kdl_ov.count('"--agent"'), 1)
            self.assertIn('"--agent" "codex" "--slot" "1"', kdl_ov)
            self.assertIn(f'"--cwd" "{dir_c.resolve()}"', kdl_ov)

    def test_cmd_preset_run_forwards_fresh_and_session(self) -> None:
        mock_launch = MagicMock(return_value=0)
        ns = argparse.Namespace(
            preset_action="run",
            name="video",
            fresh=True,
            dry_run=False,
            session="custom-sess",
            config="/tmp/c.toml",
        )
        rc = cmd_preset(ns, launch_fn=mock_launch)
        self.assertEqual(rc, 0)
        mock_launch.assert_called_once()
        passed = mock_launch.call_args[0][0]
        self.assertEqual(passed.preset, "video")
        self.assertTrue(passed.fresh)
        self.assertFalse(passed.dry_run)
        self.assertEqual(passed.session, "custom-sess")
        self.assertEqual(passed.config, "/tmp/c.toml")

    def test_cli_preset_without_action_returns_usage_error(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["preset"])
        self.assertEqual(rc, 2)
        self.assertIn("save", out.getvalue())


if __name__ == "__main__":
    unittest.main()
