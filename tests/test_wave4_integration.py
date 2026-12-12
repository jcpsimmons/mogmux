"""Cross-module Wave 4 integration tests."""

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
from panemog.mouse_clear import _command_runs_agent
from panemog.splash import PONYSAY_MESSAGE, play_splash
from panemog.terminals import encode_kitty_image


class Wave4IntegrationTests(unittest.TestCase):
    def test_config_includes_new_harnesses_and_agent_context_flag(self) -> None:
        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        self.assertTrue(DEFAULT_CONFIG["grid"]["inject_agent_context"])
        self.assertTrue(parsed["grid"]["inject_agent_context"])
        for agent_name in ("agy", "claude", "codex", "opencode", "cursor", "grok"):
            self.assertIn(agent_name, DEFAULT_CONFIG["agents"])
            self.assertIn(agent_name, parsed["agents"])

        cfg = load_config(Path("/nonexistent/wave4-missing.toml"))
        self.assertEqual(cfg["agents"]["cursor"]["command"], ["cursor-agent"])
        self.assertEqual(cfg["agents"]["grok"]["command"], ["grok"])
        self.assertEqual(cfg["agents"]["opencode"]["command"], ["opencode"])

    def test_mouse_clear_recognizes_all_wave4_harnesses(self) -> None:
        for cmd in ("opencode", "cursor-agent", "agent", "grok", "claude", "codex", "agy"):
            self.assertTrue(_command_runs_agent(cmd), f"expected agent executable: {cmd}")
        self.assertFalse(_command_runs_agent("/bin/zsh"))

    def test_splash_kitty_protocol_integration(self) -> None:
        encoded = encode_kitty_image(b"\x89PNG\r\n\x1a\n", cols=20, rows=10)
        self.assertIn("\x1b_Ga=T,f=100", encoded)

        with mock.patch("panemog.splash.ponysay.render", side_effect=ValueError("broken pony")):
            with self.assertRaises(RuntimeError):
                play_splash({"grid": {"splash": "always"}}, static=True, use_color=False, stream=io.StringIO())

        out = io.StringIO()
        self.assertTrue(play_splash({"grid": {"splash": "always"}}, static=True, use_color=False, stream=out, size=(100, 30)))
        self.assertIn(PONYSAY_MESSAGE, out.getvalue())

    def test_cli_dispatch_for_all_wave4_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_CONFIG": str(cfg_file),
                "PANEMOG_AGENT_CONTEXT": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                # harnesses --json
                out_h = io.StringIO()
                with redirect_stdout(out_h):
                    self.assertEqual(main(["harnesses", "--json", "--config", str(cfg_file)]), 0)
                h_data = json.loads(out_h.getvalue())
                names = {item["name"] for item in h_data["harnesses"]}
                self.assertTrue({"agy", "claude", "codex", "opencode", "cursor", "grok"}.issubset(names))

                # help --agent --json
                out_help = io.StringIO()
                with redirect_stdout(out_help):
                    self.assertEqual(main(["help", "--agent", "--json"]), 0)
                help_data = json.loads(out_help.getvalue())
                self.assertIn("groups", help_data)

                # context-inject off -> on
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["context-inject", "off", "--config", str(cfg_file)]), 0)
                self.assertFalse(load_config(cfg_file)["grid"]["inject_agent_context"])
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["context-inject", "on", "--config", str(cfg_file)]), 0)
                self.assertTrue(load_config(cfg_file)["grid"]["inject_agent_context"])

                # setup-terminal --dry-run
                out_term = io.StringIO()
                with redirect_stdout(out_term):
                    self.assertEqual(main(["setup-terminal", "--terminal", "ghostty", "--dry-run", "--json"]), 0)
                self.assertEqual(json.loads(out_term.getvalue())["terminal"], "ghostty")

                # onboard --dry-run --yes --json
                out_onb = io.StringIO()
                with (
                    mock.patch("panemog.onboard.discover_environment", return_value={"installed_agents": ["claude"], "tools": {}, "summarizers": ["heuristic"], "terminal": {"terminal": "wezterm"}}),
                    mock.patch("panemog.doctor.run_doctor", return_value={"session": "panemog", "ok": True, "checks": []}),
                    redirect_stdout(out_onb),
                ):
                    self.assertEqual(main(["onboard", "--yes", "--dry-run", "--json", "--config", str(cfg_file)]), 0)
                self.assertTrue(json.loads(out_onb.getvalue())["ok"])

                # race --dry-run --json
                with (
                    mock.patch("panemog.race.find_repo_root", return_value=Path(tmp)),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(
                        main(["race", "fix bug", "--agents", "claude,codex", "--dry-run", "--json", "--config", str(cfg_file)]),
                        0,
                    )

                # serve --dry-run --json
                out_srv = io.StringIO()
                with redirect_stdout(out_srv):
                    self.assertEqual(main(["serve", "--dry-run", "--json", "--config", str(cfg_file)]), 0)
                self.assertIn("url", json.loads(out_srv.getvalue()))

    def test_watcher_polls_generic_harnesses(self) -> None:
        from panemog.watcher import run_agy_watcher

        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "history.jsonl"
            hist.write_text("", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False),
                mock.patch("panemog.harnesses.poll_generic_watcher_panes") as mock_poll,
            ):
                run_agy_watcher(
                    "panemog",
                    history_path=hist,
                    poll_interval=0.05,
                    sleep_fn=lambda _s: None,
                    session_active_fn=lambda _s: True,
                    max_ticks=4,
                )
            mock_poll.assert_called_once()


if __name__ == "__main__":
    unittest.main()
