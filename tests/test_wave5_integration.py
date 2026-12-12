"""Cross-module Wave 5 retro-whimsical CLI, config, FX, and dashboard integration tests."""

from __future__ import annotations

import io
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from panemog.dashboard import render_dashboard_lines


class Wave5IntegrationTests(unittest.TestCase):
    def test_config_and_toml_include_retro_section(self) -> None:
        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        self.assertIn("retro", DEFAULT_CONFIG)
        self.assertIn("retro", parsed)
        self.assertEqual(parsed["retro"], DEFAULT_CONFIG["retro"])
        cfg = load_config(Path("/nonexistent/wave5-missing.toml"))
        self.assertTrue(cfg["retro"]["crt_clear"])
        self.assertTrue(cfg["retro"]["glitch_titles"])
        self.assertTrue(cfg["retro"]["streak_banners"])
        self.assertAlmostEqual(cfg["retro"]["vibe_volume"], 0.20)
        self.assertEqual(cfg["retro"]["vibe_threshold"], 4)

    def test_cli_dispatch_for_all_wave5_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_CONFIG": str(cfg_file),
                "PANEMOG_SOUND": "0",
                "PANEMOG_NO_FX": "1",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                # scores --json
                out_sc = io.StringIO()
                with redirect_stdout(out_sc):
                    self.assertEqual(main(["scores", "--initials", "jcs", "--json", "--config", str(cfg_file)]), 0)
                sc_data = json.loads(out_sc.getvalue())
                self.assertEqual(sc_data["profile"]["initials"], "JCS")

                # pet status --json
                out_pet = io.StringIO()
                with redirect_stdout(out_pet):
                    self.assertEqual(main(["pet", "status", "-s", "panemog", "--json", "--config", str(cfg_file)]), 0)
                self.assertFalse(json.loads(out_pet.getvalue())["running"])

                # vibe status --json
                out_vibe = io.StringIO()
                with redirect_stdout(out_vibe):
                    self.assertEqual(main(["vibe", "status", "-s", "panemog", "--json", "--config", str(cfg_file)]), 0)
                self.assertFalse(json.loads(out_vibe.getvalue())["running"])

                # konami --static --no-color
                out_kon = io.StringIO()
                with redirect_stdout(out_kon):
                    self.assertEqual(main(["konami", "--static", "--no-color", "--config", str(cfg_file)]), 0)
                self.assertGreater(len(out_kon.getvalue().strip()), 20)

                # cart --output ... --json
                out_png = Path(tmp) / "card.png"
                out_cart = io.StringIO()
                with (
                    mock.patch("panemog.cartridge.list_panes", return_value=[]),
                    mock.patch("panemog.cartridge.list_pane_states", return_value=[]),
                    redirect_stdout(out_cart),
                ):
                    self.assertEqual(
                        main(["cart", "-s", "panemog", "-o", str(out_png), "--json", "--config", str(cfg_file)]),
                        0,
                    )
                self.assertTrue(out_png.is_file())
                self.assertTrue(out_png.read_bytes().startswith(b"\x89PNG"))

    def test_dashboard_renders_streak_toast_and_ascii_pet_when_supplied(self) -> None:
        lines = render_dashboard_lines(
            "panemog",
            [{"pane_id": "1", "term_id": "terminal_1", "agent": "claude", "status": "idle", "age_str": "2s", "title": "ready", "cwd": "/tmp", "is_focused": True}],
            width=80,
            toast={"text": "3x HYPER STREAK", "streak": 3},
            pet_lines=[" /\\__/\\ ! ", "( >^.^<)  ", "  u  u    "],
        )
        joined = "\n".join(lines)
        self.assertIn("HYPER STREAK", joined)
        self.assertIn("( >^.^<)", joined)


if __name__ == "__main__":
    unittest.main()
