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

from mogmux.cli import main
from mogmux.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from mogmux.mouse_clear import _command_runs_agent
from mogmux.splash import PONYSAY_MESSAGE, play_splash
from mogmux.terminals import encode_kitty_image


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

        with mock.patch("mogmux.splash.check_ponysay_rust", side_effect=RuntimeError("ponysay-rust required")):
            with self.assertRaises(RuntimeError):
                play_splash({"grid": {"splash": "always"}}, static=True, use_color=False, stream=io.StringIO())

        with (
            mock.patch("mogmux.splash.check_ponysay_rust", return_value=("/usr/local/bin/ponysay-rust", "ponysay-rust 4.1.0 (Rust)")),
            mock.patch("mogmux.splash.subprocess.run", return_value=mock.Mock(returncode=0, stdout=f"< {PONYSAY_MESSAGE} >\n", stderr="")),
        ):
            out = io.StringIO()
            self.assertTrue(play_splash({"grid": {"splash": "always"}}, static=True, use_color=False, stream=out, size=(100, 30)))
            self.assertIn(PONYSAY_MESSAGE, out.getvalue())

    def test_cli_dispatch_for_all_wave4_subcommands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.toml"
            cfg_file.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
            env = {
                "MOGMUX_STATE_DIR": tmp,
                "MOGMUX_CONFIG": str(cfg_file),
                "MOGMUX_AGENT_CONTEXT": "",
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
                    mock.patch("mogmux.onboard.discover_environment", return_value={"installed_agents": ["claude"], "tools": {}, "summarizers": ["heuristic"], "terminal": {"terminal": "wezterm"}}),
                    mock.patch("mogmux.doctor.run_doctor", return_value={"session": "mogmux", "ok": True, "checks": []}),
                    redirect_stdout(out_onb),
                ):
                    self.assertEqual(main(["onboard", "--yes", "--dry-run", "--json", "--config", str(cfg_file)]), 0)
                self.assertTrue(json.loads(out_onb.getvalue())["ok"])

                # race --dry-run --json
                with (
                    mock.patch("mogmux.race.find_repo_root", return_value=Path(tmp)),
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
        from mogmux.watcher import run_agy_watcher

        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "history.jsonl"
            hist.write_text("", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {"MOGMUX_STATE_DIR": tmp}, clear=False),
                mock.patch("mogmux.harnesses.poll_generic_watcher_panes") as mock_poll,
            ):
                run_agy_watcher(
                    "mogmux",
                    history_path=hist,
                    poll_interval=0.05,
                    sleep_fn=lambda _s: None,
                    session_active_fn=lambda _s: True,
                    max_ticks=4,
                )
            mock_poll.assert_called_once()


if __name__ == "__main__":
    unittest.main()
