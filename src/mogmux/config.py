"""Configuration loading, defaults, agent specs, and pane title formatting."""

from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "grid": {
        "session": "mogmux",
        "rows": [["agy", "agy", "agy"], ["claude", "claude", "claude"]],
        "frame_style": "full",
        "compact_bar": True,
        "shell_on_exit": True,
        "pane_tint": True,
        "badge_style": "emoji",
    },
    "summarizer": {
        "providers": [
            "openrouter",
            "ai_gateway",
            "openai",
            "anthropic",
            "claude_cli",
            "heuristic",
        ],
        "max_words": 3,
        "max_chars": 24,
        "openrouter_model": "google/gemini-2.5-flash-lite",
        "ai_gateway_model": "anthropic/claude-haiku-4.5",
        "openai_model": "gpt-4o-mini",
        "anthropic_model": "claude-haiku-4-5",
        "custom_base_url": "",
        "custom_model": "",
        "custom_api_key_env": "",
    },
    "status": {
        "working_glyph": "●",
        "idle_glyph": "✓",
        "waiting_glyph": "!",
        "waiting_bg": "#2A1B06",
        "waiting_fg": "",
    },
    "agents": {
        "agy": {
            "command": ["agy"],
            "args": [],
            "label": "agy",
            "emoji": "🔵",
            "ascii_badge": "AGY",
            "idle_bg": "#06141B",
            "working_bg": "#0A2230",
            "fg": "",
        },
        "claude": {
            "command": ["claude"],
            "args": [],
            "label": "claude",
            "emoji": "🟠",
            "ascii_badge": "CC",
            "idle_bg": "#170C08",
            "working_bg": "#25130C",
            "fg": "",
        },
        "codex": {
            "command": ["codex"],
            "args": [],
            "label": "codex",
            "emoji": "🟢",
            "ascii_badge": "CDX",
            "idle_bg": "#08170E",
            "working_bg": "#0E2818",
            "fg": "",
        },
    },
}

DEFAULT_CONFIG_TOML = """# mogmux configuration
# Location: ~/.config/mogmux/config.toml (override with MOGMUX_CONFIG or --config)

[grid]
session = "mogmux"
# Each inner list is a horizontal row of agent panes.
# Default is a 3x2 6-up grid: 3 agy panes on top, 3 claude panes on bottom.
rows = [
  ["agy", "agy", "agy"],
  ["claude", "claude", "claude"],
]
frame_style = "full"     # "full", "titles", or "none"
compact_bar = true
shell_on_exit = true     # drop to an interactive shell if an agent exits
pane_tint = true         # tint each pane background by agent + status
badge_style = "emoji"    # "emoji", "ascii", or "none"

[summarizer]
# Tried in order until one succeeds (first provider with valid credentials wins).
providers = ["openrouter", "ai_gateway", "openai", "anthropic", "claude_cli", "heuristic"]
max_words = 3
max_chars = 24
openrouter_model = "google/gemini-2.5-flash-lite"
ai_gateway_model = "anthropic/claude-haiku-4.5"
openai_model = "gpt-4o-mini"
anthropic_model = "claude-haiku-4-5"
# Optional OpenAI-compatible local or custom endpoint (add "custom" to providers above):
custom_base_url = ""
custom_model = ""
custom_api_key_env = ""

[status]
working_glyph = "●"
idle_glyph = "✓"
waiting_glyph = "!"
waiting_bg = "#2A1B06"
waiting_fg = ""

[agents.agy]
command = ["agy"]
args = []
label = "agy"
emoji = "🔵"
ascii_badge = "AGY"
idle_bg = "#06141B"
working_bg = "#0A2230"
fg = ""

[agents.claude]
command = ["claude"]
args = []
label = "claude"
emoji = "🟠"
ascii_badge = "CC"
idle_bg = "#170C08"
working_bg = "#25130C"
fg = ""

[agents.codex]
command = ["codex"]
args = []
label = "codex"
emoji = "🟢"
ascii_badge = "CDX"
idle_bg = "#08170E"
working_bg = "#0E2818"
fg = ""
"""


def config_path(override: str | Path | None = None) -> Path:
    """Resolve the active config.toml path."""
    if override:
        return Path(override).expanduser()
    env_path = os.environ.get("MOGMUX_CONFIG")
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / ".config" / "mogmux" / "config.toml"


def _deep_merge(base: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, val in user.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load config merged with defaults. Missing config file returns defaults."""
    cfg_file = config_path(path)
    if not cfg_file.is_file():
        return copy.deepcopy(DEFAULT_CONFIG)
    with cfg_file.open("rb") as f:
        user_cfg = tomllib.load(f)
    return _deep_merge(DEFAULT_CONFIG, user_cfg)


def get_agent_config(cfg: dict[str, Any], agent_name: str) -> dict[str, Any]:
    """Return agent config with sensible fallbacks for custom agent names."""
    agents = cfg.get("agents", {})
    if agent_name in agents:
        base = {
            "command": [agent_name],
            "args": [],
            "label": agent_name,
            "emoji": "⚪",
            "ascii_badge": agent_name[:3].upper(),
            "idle_bg": "#111318",
            "working_bg": "#181C24",
            "fg": "",
        }
        base.update(agents[agent_name])
        return base
    return {
        "command": [agent_name],
        "args": [],
        "label": agent_name,
        "emoji": "⚪",
        "ascii_badge": agent_name[:3].upper(),
        "idle_bg": "#111318",
        "working_bg": "#181C24",
        "fg": "",
    }


def parse_agents_spec(spec: str, cols: int | None = None) -> list[list[str]]:
    """Parse `--agents agy:3,claude:3` (or `agy,claude`) into balanced grid rows."""
    flat: list[str] = []
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if ":" in part:
            name, count_str = part.split(":", 1)
            name = name.strip()
            count = int(count_str.strip())
            if count < 1:
                raise ValueError(f"Agent count must be >= 1 for {name!r}")
            flat.extend([name] * count)
        else:
            flat.append(part)
    if not flat:
        raise ValueError("Agent specification must include at least one agent")
    if cols is None:
        if len(flat) <= 3:
            cols = len(flat)
        elif len(flat) == 4:
            cols = 2
        else:
            cols = 3
    if cols < 1:
        raise ValueError("Column count must be >= 1")
    return [flat[i : i + cols] for i in range(0, len(flat), cols)]


def format_pane_title(
    cfg: dict[str, Any], agent_name: str, status: str, task_title: str
) -> str:
    """Build the formatted Zellij pane title for an agent slot."""
    agent_cfg = get_agent_config(cfg, agent_name)
    badge_style = cfg.get("grid", {}).get("badge_style", "emoji")
    status_cfg = cfg.get("status", {})

    glyph = ""
    if status == "working":
        glyph = status_cfg.get("working_glyph", "●")
    elif status == "idle":
        glyph = status_cfg.get("idle_glyph", "✓")
    elif status == "waiting":
        glyph = status_cfg.get("waiting_glyph", "!")

    parts: list[str] = []
    if badge_style == "emoji" and agent_cfg.get("emoji"):
        parts.append(agent_cfg["emoji"])
    elif badge_style == "ascii" and agent_cfg.get("ascii_badge"):
        parts.append(f"[{agent_cfg['ascii_badge']}]")

    if glyph:
        parts.append(glyph)
    if task_title:
        parts.append(task_title)
    return " ".join(parts)
