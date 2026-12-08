# mogmux

Docs and live preview: [mogmux.pdl.wtf](https://mogmux.pdl.wtf)

A configurable 6-up Zellij workspace for AI coding agents (`agy`, `claude`, `codex`, or custom CLIs) where every pane color-codes itself by agent and status and automatically updates its pane title with a 1-3 word task summary.

```text
+-----------------------+-----------------------+-----------------------+
| 🔵 ● wezterm tab ui   | 🔵 ✓ stripe webhook   | 🔵 ✓ auth refactor    |
+-----------------------+-----------------------+-----------------------+
| 🟠 ✓ pharmacist mvp   | 🟠 ! approve bash     | 🟠 ● zellij layout    |
+-----------------------+-----------------------+-----------------------+
```

## Features

- **Instant 3×2 grid** (3 `agy` panes on top, 3 `claude` panes on bottom, or any custom N×M layout).
- **Live 1-3 word pane titles** summarized in the background without adding turn latency.
- **Color-coded by agent + state:**
  - **AGY**: cool cyan/teal tint (`🔵`)
  - **Claude**: warm terracotta tint (`🟠`)
  - **Codex** (optional): emerald tint (`🟢`)
  - **Working (`●`)** / **Idle (`✓`)** / **Needs input (`!`)** (shifts background to amber when waiting for permission).
- **Zero third-party Python dependencies** (Python 3.11+ stdlib only).
- **Flexible summarizer fallback chain:** OpenRouter, Vercel AI Gateway, OpenAI, Anthropic, `claude -p --model haiku`, custom OpenAI-compatible local/hosted endpoints, or an offline keyword heuristic.

## Requirements

- [Zellij](https://zellij.dev) (`0.40+`; pane color tinting uses `zellij action set-pane-color` introduced in newer Zellij releases such as `0.45+`, while pane titles work on any version with `rename-pane`)
- Python 3.11+
- At least one agent CLI (`agy`, `claude`, `codex`, etc.)

## Install

```sh
git clone https://github.com/jcpsimmons/mogmux.git ~/github/mogmux
cd ~/github/mogmux
./install.sh
```

`install.sh` installs `~/.local/bin/mog` (plus a `mogmux` alias) linked directly to your clone (so `git pull` updates it in place), writes `~/.config/mogmux/config.toml` if missing, and installs global hooks for Antigravity CLI (`~/.gemini/config/hooks.json`) and Claude Code (`~/.claude/settings.json`, preserving all existing hooks).

Alternatively, install via `uv` or `pipx`:

```sh
uv tool install git+https://github.com/jcpsimmons/mogmux.git
mog init
mog install
```

## Usage

```sh
# Launch (or re-attach to) the default 3x2 grid (3 agy + 3 claude)
mog

# Custom grid composition & columns
mog --agents agy:2,claude:2 --cols 2
mog --agents claude:4,codex:2 --cols 3

# Launch in a specific directory, or replace an existing session
mog -C ~/code/my-app --fresh

# Inspect live pane titles and states
mog status

# Preview the generated Zellij KDL layout without launching
mog --dry-run
```

`mogmux` also works as an alias for `mog`.

## Configuration (`~/.config/mogmux/config.toml`)

Run `mog init` to generate `~/.config/mogmux/config.toml`. Highlights:

- **`[grid]`**: customize `session`, `rows` (any 2D array of agent names), `frame_style` (`"full"`, `"titles"`, `"none"`), `badge_style` (`"emoji"`, `"ascii"`, `"none"`), `pane_tint`, and `shell_on_exit`.
- **`[summarizer]`**: reorder `providers` (`openrouter`, `ai_gateway`, `openai`, `anthropic`, `claude_cli`, `custom`, `heuristic`), tune `max_words` / `max_chars`, or point `custom_base_url` + `custom_model` at a local vLLM / Ollama / LM Studio server.
- **`[agents.<name>]`**: override `command`, `args` (for example `args = ["--dangerously-skip-permissions"]`), `emoji`, `ascii_badge`, `idle_bg`, `working_bg`, and `fg`, or add your own custom agent sections.

## How It Works

1. `mog` generates a Zellij KDL layout and starts a named session where each pane runs `mog _pane`.
2. `_pane` sets the initial title + tint, runs your agent CLI directly, and drops to an interactive shell (resetting pane color) if the agent exits.
3. Lifecycle hooks (`SessionStart`, `PreInvocation`/`UserPromptSubmit`, `PermissionRequest`, `Notification`, `PostToolUse`, `Stop`, `SessionEnd`) only activate when `ZELLIJ_PANE_ID` is present, leaving normal non-Zellij terminals untouched.
4. On new or shifted prompts, the hook spawns a detached `mog _worker` that picks a 1-3 word lowercase task label and updates the pane title and color via `zellij action`.

## Uninstall

```sh
~/github/mogmux/install.sh --uninstall
```
