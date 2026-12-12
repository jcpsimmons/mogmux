# panemog

Docs and live preview: [panemog.pdl.wtf](https://panemog.pdl.wtf)

A configurable 6-up Zellij workspace for AI coding agents (`agy`, `claude`, `codex`, or custom CLIs) with clean header color-coding, live 1-3 word task titles, flashing pane headers when an agent is waiting on you, and one-command grid balancing.

```text
+-----------------------+-----------------------+-----------------------+
| 🔵 ● wezterm tab ui   | 🔵 ✓ stripe webhook   | 🔵 ✓ auth refactor    |
+-----------------------+-----------------------+-----------------------+
| 🟠 ✓ pharmacist mvp   | 🔴 WAIT ! approve sh  | 🟡 READY · zellij kdl |
+-----------------------+-----------------------+-----------------------+
```

## First 5 Minutes

```sh
./install.sh            # or: brew install jcpsimmons/tap/panemog && mog init && mog install
mog                     # 3x2 grid of agents (attach again any time with `mog`)
mog next                # jump to whichever pane is waiting on you
mog balance             # re-tile after opening or closing panes
mog doctor --fix        # if anything looks off
```

That's the core loop. Everything below is optional. The toys live under `mog fun`.

## Features

- **Instant 3×2 grid + `mog balance`:** launch 3 `agy` panes on top and 3 `claude` panes on bottom (or any N×M layout), and run `mog balance` anytime to snap any number of open panes into balanced rows (4→2+2, 5→2+3, 6→3+3) without killing running agents.
- **Native terminal color scheme by default:** keeps your regular terminal theme untouched for chat readability (`pane_tint = false`), using clean header badges (`🔵` AGY, `🟠` Claude, `🟢` Codex, or ASCII `[AGY]`/`[CC]`/`[CDX]`). Subtle opt-in background tints are still available via `pane_tint = true` or `mog --tint`.
- **Flashing + light-mode attention cues:** unfocused `waiting` panes snap to crisp warm light mode (`#F5F1E6` / `#16181D`) and flash `🔴 WAIT !` (and unfocused `done` panes snap to cool light mode `#EBF2F7` + flash `🟡 READY ·`), then snap straight back to dark/native colors the instant you focus or respond.
- **In-agent floating mission control:** `Alt+Shift` Zellij shortcuts launch floating popups straight over running agents without leaving your TUI — `mog focus` / `mog zoom` (fuzzy jump + fullscreen toggle), `mog inbox` (attention queue with `[y]`/`[n]`/`[c]` quick replies), `mog top` (single-key command deck: `z` zoom, `p` peek, `c` clear, `x` close, `i` inbox, `b` balance), `mog peek` / `mog digest` (clean scrollback tail), and `mog close` (safe cleanup + auto-balance).
- **Per-pane Git worktree flow & hot-swap:** automatic `[branch*]` title badges for worktree panes (`show_git_branch = "worktree"`), one-command isolated Git worktrees (`mog wt <branch>` / `mog add -w <branch>` + `mog wt clean`), `mog clone` / `mog swap` (hot-swap agent in-place keeping cwd), and `mog history` activity sprint replay.
- **Focus-aware sound/TTS alerts, hover-focus, Wispr Flow auto-Enter & right-click `/clear`:** optional cooldown-gated macOS sound/spoken alerts (`[alerts]`, DND-aware via `mog alert`), hover-to-focus + Wispr Flow dictation auto-Enter (`mog mouse`, `[mouse]`), and WezTerm right-click `/clear` (`mog setup-wezterm` maps right-clicking any agent pane directly to `/clear` + Enter via `mog clear-at`).
- **Full `agy` / `claude` / `codex` parity + `Ctrl+Z` job control:** lifecycle hooks for all three CLIs, interactive `zsh` job control (`Ctrl+Z`, `jobs`, `fg`), workspace presets (`mog preset`), `mog setup-zellij`, and `mog doctor --fix`.
- **Clean `/clear` reset:** running `/clear` (or `/new` in `agy`/`codex`) resets the pane title to `○ new session` with a hollow circle instead of the colored agent dot, ready for the next task.
- **Live 1-3 word pane titles:** summarized in the background without adding turn latency.
- **Zero third-party Python dependencies:** Python 3.11+ stdlib only.
- **Flexible summarizer fallback chain:** OpenRouter, Vercel AI Gateway, OpenAI, Anthropic, `claude -p --model haiku`, custom OpenAI-compatible local/hosted endpoints, or an offline keyword heuristic.

## Requirements

- [Zellij](https://zellij.dev) (`0.40+`; pane color tinting uses `zellij action set-pane-color` introduced in newer Zellij releases such as `0.45+`, while pane titles work on any version with `rename-pane`)
- Python 3.11+
- At least one agent CLI (`agy`, `claude`, `codex`, etc.)

## Install

```sh
git clone https://github.com/jcpsimmons/panemog.git ~/github/panemog
cd ~/github/panemog
./install.sh
```

`install.sh` installs `~/.local/bin/mog` (plus a `panemog` alias) linked directly to your clone (so `git pull` updates it in place), writes `~/.config/panemog/config.toml` if missing, and installs global hooks for Antigravity CLI (`~/.gemini/config/hooks.json`) and Claude Code (`~/.claude/settings.json`, preserving all existing hooks).

Alternatively, install via **Homebrew**, **Nix**, or `uv`:

```sh
# Homebrew (macOS / Linux)
brew install jcpsimmons/tap/panemog
mog init && mog install

# Nix flake
nix run github:jcpsimmons/panemog
nix profile install github:jcpsimmons/panemog

# uv / pipx
uv tool install git+https://github.com/jcpsimmons/panemog.git
mog init
mog install
```

## Usage

```sh
# Launch (or re-attach to) the default 3x2 grid, or spin up an extra parallel grid
mog
mog --new                # launch an independent session (panemog-2, panemog-3, ...) alongside the current one
mog -s work --agents claude:4

# Custom grid composition & columns
mog --agents agy:2,claude:2 --cols 2
mog --agents claude:4,codex:2 --cols 3

# Launch in a specific directory, or replace an existing session
mog -C ~/code/my-app --fresh

# Inspect live pane titles, states, and elapsed age (or launch live TUI dashboard)
mog status
mog top                  # or: mog status -w

# Jump directly to the next pane waiting/ready for you, or open floating popups
mog next
mog focus                # interactive fuzzy pane jump (--zoom / mog zoom for fullscreen)
mog inbox                # waiting/ready triage queue with [y]/[n]/[c] quick replies
mog peek 3 -n 20         # inspect last 20 clean lines without switching focus
mog digest               # compact tail summary across waiting/ready/idle panes

# Spawn panes, isolated Git worktrees, clone, hot-swap, and clean close
mog add claude -C ~/code/my-app
mog wt feat-auth agy     # create/reuse Git worktree + spawn locked pane (mog wt clean removes idle ones)
mog clone                # duplicate focused pane cwd into a new pane
mog swap codex           # hot-swap focused pane in-place while keeping cwd
mog close --fresh        # close all fresh (○ new session) panes and rebalance the grid

# Lock a manual pane title (prevent auto-retitle) or unlock it
mog rename "auth refactor"
mog unpin

# Batch-send commands, fan-out prompts, relay context, queue follow-ups, & sprint history
mog blast -p "/compact" --idle        # broadcast to all idle panes with 100ms stagger
mog relay 1 4 --diff                  # send pane 1 scrollback + git diff to pane 4 for review
mog queue add 2 "run pytest and push" # auto-dispatch next prompt once pane 2 finishes
mog send --idle "/clear"
mog diff                              # floating worktree diff & ship overlay ([d] diff [c] commit)
mog context                           # per-pane context-window fill % + idle heat aging
mog history --today                   # timestamped agent activity log & sprint replay
mog alert status                      # check sound/TTS alert settings, DND state, and cooldown

# Maximalist Atari 2600 Sound-On mode (24 synthesized TIA cues from real Atari SF2 samples)
mog sound on                          # flip on all Atari cues (hover pentatonic, combos, boot, 6-up overdrive)
mog sound off                         # mute all Atari cues
mog sound test overdrive_6up          # preview any cue

# Livestream privacy mode, templates, & crash recovery checkpoints
mog redact on                         # mask sensitive repo/branch/secrets across headers, peek, & TTS
mog template save dev                 # snapshot multi-repo grid blueprint (launch via `mog --template dev`)
mog save                              # save rolling session checkpoint
mog restore                           # rebuild grid & resume Claude/Codex sessions

# Save and launch named multi-repo workspace presets
mog preset save work
mog --preset work

# Universal harness matrix (agy, claude, codex, opencode, cursor, grok + custom),
# parallel race arena, interactive onboard, terminal parity, context injection & web cockpit
mog harnesses                           # list detected CLIs + hook vs screen-diff mode
mog race "fix flaky auth" --agents claude,codex --test "pytest -q"
mog race judge && mog race pick 1       # benchmark contestants & merge winner
mog serve --tailscale                   # localhost / Tailscale token-authed companion web UI
mog onboard --heal                      # 30s guided setup + self-heal via preferred agent
mog setup-terminal                      # auto-configure WezTerm, Ghostty, Kitty, or iTerm2
mog context-inject status|on|off        # zero-bloat (~55 tok) `mog help --agent` pointer
mog help --agent                        # token-efficient subcommand cheat sheet for LLMs

# Retro-whimsical extras (Synthworld edition): `mog fun` lists them; each also works as `mog <toy>`
mog fun pet on                          # click-through pixel mascot dashing to attention panes
mog fun vibe on                         # ambient Synthworld hum (swells at 4+ busy panes)
mog fun scores                          # retro 3-initial arcade high-score cabinet
mog fun cart                            # export shareable Atari cartridge PNG / ANSI flex card
mog fun konami                          # Synthworld neon wireframe tunnel (or ↑↑↓↓←→←→BA in mog top)

# Snap open tiled panes in the active tab into balanced equal rows (e.g. 5 -> 2 + 3)
mog balance
mog balance --rows 1   # equal-width columns
mog balance --cols 1   # equal-height rows

# Re-apply titles and color settings to all open panes (resets tint when pane_tint = false)
mog refresh

# Diagnostics, automatic stale-pane GC, Zellij Alt+Shift shortcuts, & mouse automation
mog doctor --fix
mog setup-zellij       # sets mouse_hover_effects false + Alt+Shift (n/f/i/t/b/a/x/m/d/r/s) shortcuts
mog setup-wezterm      # right-click /clear, middle-click zoom, Shift+right-click clone inside Zellij panes
mog mouse status       # inspect/toggle hover-to-focus and Wispr Flow dictation auto-Enter (hover-on/off, wispr-on/off, on/off)

# Preview the fullscreen animated PANEMOG intro splash (plays on new sessions by default)
mog splash
mog --no-splash        # skip intro splash on launch

# Print zsh autocompletion script (installed automatically by ./install.sh)
mog completion zsh

# Preview the generated Zellij KDL layout without launching
mog --dry-run
```

### Divergence (3D Branch Explorer)

Experimental A/B branching explorer for testing parallel agent ideas or git-worktree code paths in one Teletext BBS 3D cockpit:

```bash
mog diverge agy "Compare SQLite vs DuckDB"   # gated by default (--auto opt-in, depth=3, max-live=6)
mog diverge 3d --demo                         # preview 31-node Style #5 Teletext 3D tree
mog diverge steer -n root --a "..." --b "..." # edit proposed A/B prompts before splitting
mog diverge merge A B                         # synthesize two branches into one merged pane
mog diverge audit                             # tag main-train vs tangent lanes & topic clusters
mog diverge stop [--all]                      # emergency killswitch (also Ctrl+Shift+K in Zellij / K in 3D)
```

In the 3D view: drag to orbit, scroll to zoom, MMB/Shift+drag to pan, click any node card to jump straight to its pane, `[y]` fork, `[s]` steer prompts inline, `[b]` two-step merge, `[t]` dim/hide tangents, `[K]` stop run.

`panemog` also works as an alias for `mog`.

## Credits

The startup splash bundles a pure-Python port of [ponysay](https://github.com/jcpsimmons/ponysay-rust) with its pony art. The art and balloons are GPL-3.0-or-later and ship in `src/panemog/ponysay/assets/` with their own `COPYING`, `LICENSE` and `CREDITS`. The rest of panemog is MIT.

## Configuration (`~/.config/panemog/config.toml`)

Run `mog init` to generate `~/.config/panemog/config.toml`. Highlights:

- **`[grid]`**: customize `session`, `rows` (any 2D array of agent names), `frame_style` (`"full"`, `"titles"`, `"none"`), `badge_style` (`"emoji"`, `"ascii"`, `"none"`), `show_git_branch` (`"worktree"`, `"always"`, `"off"`), `pane_tint` (`false` by default to preserve your terminal theme), `splash` (`"new_session"`, `"first_run"`, `"always"`, or `"off"`), `splash_duration`, and `shell_on_exit`.
- **`[status]`**: configure `working_glyph`, `idle_glyph`, `waiting_glyph`, `fresh_glyph` (`○`), `fresh_title` (`new session`), `stall_seconds` (`300`), `stall_glyph` (`⏳`), `notify_on_waiting_seconds`, `attention_style` (`"light"`, `"pulse"`, `"amber"`, or `"none"`), `attention_bg` / `attention_fg`, `ready_bg` / `ready_fg`, `flash_on_waiting`, `flash_on_done`, `flash_interval`, and `flash_max_seconds`.
- **`[alerts]`**: configure `sound_enabled`, `waiting_sound` (`"Glass"`), `done_sound` (`"Pop"`), `speak_enabled`, `speak_voice`, `speak_rate`, `cooldown_seconds` (`15`), `only_when_unfocused`, and `respect_dnd`.
- **`[sound]`**: maximalist Atari 2600 SFX bank (`enabled = false`, `volume = 0.65`, `respect_dnd = true`; toggle cleanly with `mog sound on|off` or `Alt+Shift+s`).
- **`[queue]`**: `settle_seconds` (`2.5`) settle wait before auto-dispatching queued prompts.
- **`[snapshots]`**: `auto_interval_seconds` (`60`) periodic checkpoint interval for `mog restore`.
- **`[mouse]`**: configure `hover_focus` (`true`), `hover_dwell_ms` (`120`), `wispr_auto_enter` (`true`), `wispr_enter_delay_ms` (`200`), `middle_click_zoom` (`true`), `shift_right_click_clone` (`true`), `wispr_app_bundle`, and `wispr_db_path`.
- **`[presets.<name>]`**: saved via `mog preset save <name>` (`session`, `rows`, `slot_cwds`) and launched via `mog --preset <name>`.
- **`[summarizer]`**: reorder `providers` (`openrouter`, `ai_gateway`, `openai`, `anthropic`, `claude_cli`, `custom`, `heuristic`), tune `max_words` / `max_chars`, or point `custom_base_url` + `custom_model` at a local vLLM / Ollama / LM Studio server.
- **`[agents.<name>]`**: override `command`, `args` (for example `args = ["--dangerously-skip-permissions"]`), `emoji`, `ascii_badge`, `idle_bg`, `working_bg`, and `fg`, or add your own custom agent sections.

## How It Works

1. `mog` generates a Zellij KDL layout and starts a named session where each pane runs `mog _pane`.
2. `_pane` sets the initial title + tint, launches your agent CLI as a real foreground `zsh` job (supporting `Ctrl+Z`, `jobs`, `fg`), and resets pane color/title when the agent exits.
3. Lifecycle hooks (`SessionStart`, `PreInvocation`/`UserPromptSubmit`, `PermissionRequest`, `Notification`, `PostToolUse`, `Stop`, `SessionEnd`) for `agy`, `claude`, and `codex` only activate when `ZELLIJ_PANE_ID` is present, leaving normal non-Zellij terminals untouched.
4. On new or shifted prompts, the hook spawns a detached `mog _worker` that picks a 1-3 word lowercase task label and updates the pane title and color via `zellij action`.

## Uninstall

```sh
~/github/panemog/install.sh --uninstall
```
