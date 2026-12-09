# mogmux

Docs and live preview: [mogmux.pdl.wtf](https://mogmux.pdl.wtf)

A configurable 6-up Zellij workspace for AI coding agents (`agy`, `claude`, `codex`, or custom CLIs) with clean header color-coding, live 1-3 word task titles, flashing pane headers when an agent is waiting on you, and one-command grid balancing.

```text
+-----------------------+-----------------------+-----------------------+
| 🔵 ● wezterm tab ui   | 🔵 ✓ stripe webhook   | 🔵 ✓ auth refactor    |
+-----------------------+-----------------------+-----------------------+
| 🟠 ✓ pharmacist mvp   | 🔴 WAIT ! approve sh  | 🟡 READY · zellij kdl |
+-----------------------+-----------------------+-----------------------+
```

## Features

- **Instant 3×2 grid + `mog balance`:** launch 3 `agy` panes on top and 3 `claude` panes on bottom (or any N×M layout), and run `mog balance` anytime to snap any number of open panes into balanced rows (4→2+2, 5→2+3, 6→3+3) without killing running agents.
- **Native terminal color scheme by default:** keeps your regular terminal theme untouched for chat readability (`pane_tint = false`), using clean header badges (`🔵` AGY, `🟠` Claude, `🟢` Codex, or ASCII `[AGY]`/`[CC]`/`[CDX]`). Subtle opt-in background tints are still available via `pane_tint = true` or `mog --tint`.
- **Flashing pane titles when waiting on you:** pane headers flash `🔴 WAIT !` on permission prompts and `ask_question` dialogs, and flash `🟡 READY ·` on unfocused panes when a turn finishes (stopping automatically the moment you focus that pane or send a prompt).
- **Clean `/clear` reset:** running `/clear` (or `/new` in `agy`) resets the pane title to `○ new session` with a hollow circle instead of the colored agent dot, ready for the next task.
- **Live 1-3 word pane titles:** summarized in the background without adding turn latency.
- **Zero third-party Python dependencies:** Python 3.11+ stdlib only.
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

# Snap open tiled panes in the active tab into balanced equal rows (e.g. 5 -> 2 + 3)
mog balance
mog balance --rows 1   # equal-width columns
mog balance --cols 1   # equal-height rows

# Re-apply titles and color settings to all open panes (resets tint when pane_tint = false)
mog refresh

# Print zsh autocompletion script (installed automatically by ./install.sh)
mog completion zsh

# Preview the generated Zellij KDL layout without launching
mog --dry-run
```

`mogmux` also works as an alias for `mog`.

## Configuration (`~/.config/mogmux/config.toml`)

Run `mog init` to generate `~/.config/mogmux/config.toml`. Highlights:

- **`[grid]`**: customize `session`, `rows` (any 2D array of agent names), `frame_style` (`"full"`, `"titles"`, `"none"`), `badge_style` (`"emoji"`, `"ascii"`, `"none"`), `pane_tint` (`false` by default to preserve your terminal theme), and `shell_on_exit`.
- **`[status]`**: configure `working_glyph`, `idle_glyph`, `waiting_glyph`, `fresh_glyph` (`○`), `fresh_title` (`new session`), `flash_on_waiting`, `flash_on_done`, `flash_interval`, and `flash_max_seconds`.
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
