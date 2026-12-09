"""Shell completion scripts for mog / mogmux."""

from __future__ import annotations

ZSH_COMPLETION = r"""#compdef mog mogmux

_mog_sessions() {
  local -a sessions
  if (( $+commands[zellij] )); then
    sessions=(${(f)"$(zellij list-sessions --no-formatting 2>/dev/null | awk 'NF {print $1}')"})
  fi
  if (( ${#sessions} )); then
    _describe -t sessions 'zellij session' sessions
  else
    _message 'session name'
  fi
}

_mog_presets() {
  local -a presets
  if (( $+commands[mog] )); then
    presets=(${(f)"$(mog preset list --json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print("\n".join(sorted((d.get("presets") or {}).keys())))' 2>/dev/null)"})
  fi
  if (( ${#presets} )); then
    _describe -t presets 'workspace preset' presets
  else
    _message 'preset name'
  fi
}

_mog() {
  local curcontext="$curcontext" state line
  typeset -A opt_args

  local -a subcommands
  subcommands=(
    'launch:Launch or attach to the Zellij grid'
    'next:Jump to the next pane needing attention'
    'add:Spawn a new agent pane and auto-balance the grid'
    'rename:Lock a manual title on a pane'
    'pin:Lock a manual title on a pane'
    'unpin:Unlock a pane manual title'
    'balance:Snap open tiled panes into balanced equal rows'
    'refresh:Re-apply titles and color settings across open panes'
    'top:Live interactive TUI dashboard for all panes'
    'send:Send text or a command to targeted or filtered panes'
    'preset:Save, inspect, delete, or run workspace presets'
    'doctor:Check Zellij, config, hooks, summarizer, watcher, and stale state'
    'setup-zellij:Configure ~/.config/zellij/config.kdl with mogmux UX defaults and keybinds'
    'status:Show active grid panes and task titles'
    'init:Write default ~/.config/mogmux/config.toml'
    'install:Install agent hooks for agy, claude, and codex'
    'uninstall:Remove mogmux hooks'
    'splash:Preview the fullscreen animated MOGMUX intro splash'
    'completion:Print shell completion script'
  )

  _arguments -C \
    '(-V --version)'{-V,--version}'[Show version and exit]' \
    '(-h --help)'{-h,--help}'[Show help and exit]' \
    '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
    '--agents[Agent grid spec, e.g. agy:3,claude:3]:spec:' \
    '--cols[Number of columns per row]:columns:' \
    '(-C --cwd)'{-C,--cwd}'[Working directory for all panes]:directory:_files -/' \
    '*--slot-cwd[Per-slot working directory]:directory:_files -/' \
    '--preset[Launch a saved workspace preset]:preset:_mog_presets' \
    '--fresh[Replace any existing session]' \
    '--dry-run[Print generated KDL layout and exit]' \
    '--tint[Enable subtle pane background tinting]' \
    '--no-tint[Keep native terminal color scheme]' \
    '--no-splash[Skip the fullscreen intro splash]' \
    '--config[Path to config.toml]:config file:_files' \
    '1:command:->cmd' \
    '*::arg:->args'

  case "$state" in
    cmd)
      _describe -t commands 'mog command' subcommands
      ;;
    args)
      case "${line[1]}" in
        launch)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--agents[Agent grid spec, e.g. agy:3,claude:3]:spec:' \
            '--cols[Number of columns per row]:columns:' \
            '(-C --cwd)'{-C,--cwd}'[Working directory for all panes]:directory:_files -/' \
            '*--slot-cwd[Per-slot working directory]:directory:_files -/' \
            '--preset[Launch a saved workspace preset]:preset:_mog_presets' \
            '--fresh[Replace any existing session]' \
            '--dry-run[Print generated KDL layout and exit]' \
            '--tint[Enable subtle pane background tinting]' \
            '--no-tint[Keep native terminal color scheme]' \
            '--no-splash[Skip the fullscreen intro splash]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        next)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--status[Cycle only panes with this status]:status:(waiting idle working fresh)' \
            '--all[Include working and fresh panes when cycling]' \
            '--list[Print ranked candidate panes without focusing]' \
            '--json[Output JSON]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        add)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '(-C --cwd)'{-C,--cwd}'[Working directory for the new pane]:directory:_files -/' \
            '(-d --direction)'{-d,--direction}'[Direction to open pane]:direction:(right down)' \
            '(-f --floating)'{-f,--floating}'[Open as floating pane]' \
            '--no-balance[Skip auto-balancing after spawning]' \
            '--dry-run[Print planned command without spawning]' \
            '--config[Path to config.toml]:config file:_files' \
            '1:agent:(agy claude codex)'
          ;;
        rename|pin)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-u --unlock)'{-u,--unlock}'[Unlock pane title and resume auto-summarizer]' \
            '(-p --pane)'{-p,--pane}'[Target Zellij pane ID]:pane id:' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--config[Path to config.toml]:config file:_files' \
            '*:title:'
          ;;
        unpin)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-p --pane)'{-p,--pane}'[Target Zellij pane ID]:pane id:' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        balance)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--rows[Force number of balanced rows]:rows:' \
            '--cols[Max columns per row]:columns:' \
            '--dry-run[Print generated KDL layout without applying]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        refresh)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--tint[Enable subtle pane background tinting]' \
            '--no-tint[Keep native terminal color scheme]' \
            '--no-splash[Skip the fullscreen intro splash]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        top)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--interval[Refresh interval in seconds]:seconds:' \
            '--once[Render one snapshot and exit]' \
            '--keep-open[Stay open after focusing a pane]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        send)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '(-m --message --text)'{-m,--message,--text}'[Text or command to send]:text:' \
            '--status[Filter target panes by status]:status:(working idle waiting fresh)' \
            '--idle[Target idle panes]' \
            '--agent[Filter target panes by agent]:agent:(agy claude codex)' \
            '--all[Target all panes]' \
            '(-y --yes)'{-y,--yes}'[Confirm sending to all panes]' \
            '--no-enter[Write text without pressing Enter]' \
            '--exclude-self[Skip the current pane]' \
            '--dry-run[Preview matched panes without sending]' \
            '--json[Output JSON]' \
            '--config[Path to config.toml]:config file:_files' \
            '*:target or text:'
          ;;
        preset)
          local -a preset_actions
          preset_actions=(
            'save:Save active tab layout as a preset'
            'list:List saved workspace presets'
            'show:Show a saved workspace preset'
            'delete:Delete a saved workspace preset'
            'run:Launch a saved workspace preset'
          )
          _arguments -C \
            '(-h --help)'{-h,--help}'[Show help]' \
            '1:action:->preset_action' \
            '*::arg:->preset_args'
          case "$state" in
            preset_action)
              _describe -t preset-actions 'preset action' preset_actions
              ;;
            preset_args)
              case "${line[1]}" in
                save)
                  _arguments \
                    '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
                    '--dry-run[Print preset TOML without writing]' \
                    '--config[Path to config.toml]:config file:_files' \
                    '1:preset name:_mog_presets'
                  ;;
                show|delete)
                  _arguments \
                    '--json[Output JSON]' \
                    '--config[Path to config.toml]:config file:_files' \
                    '1:preset name:_mog_presets'
                  ;;
                run)
                  _arguments \
                    '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
                    '--fresh[Replace any existing session]' \
                    '--dry-run[Print generated KDL layout and exit]' \
                    '--config[Path to config.toml]:config file:_files' \
                    '1:preset name:_mog_presets'
                  ;;
                list)
                  _arguments \
                    '--json[Output JSON]' \
                    '--config[Path to config.toml]:config file:_files'
                  ;;
              esac
              ;;
          esac
          ;;
        doctor)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--fix[Start missing watcher and prune orphaned states]' \
            '--json[Output JSON report]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        setup-zellij)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '--config-file[Path to Zellij config.kdl]:kdl file:_files' \
            '--no-keys[Skip installing Alt+Shift keybindings]' \
            '--keep-hover[Keep default mouse_hover_effects]' \
            '--dry-run[Print planned block without modifying config.kdl]' \
            '--uninstall[Remove mogmux block from Zellij config.kdl]'
          ;;
        status)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--json[Output JSON]' \
            '(-w --watch)'{-w,--watch}'[Watch panes in live TUI dashboard]' \
            '--interval[Watch refresh interval in seconds]:seconds:' \
            '--once[Render one snapshot and exit]' \
            '--keep-open[Stay open after focusing a pane]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        init)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '--force[Overwrite existing config.toml]' \
            '--config[Target config path]:config file:_files'
          ;;
        install|uninstall)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '--only[Limit to one agent]:agent:(agy claude codex)'
          ;;
        splash)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '--duration[Animation duration in seconds]:seconds:' \
            '--static[Print final frame once and exit]' \
            '--no-color[Disable ANSI color escapes]' \
            '--config[Path to config.toml]:config file:_files'
          ;;
        completion)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '1:shell:(zsh)'
          ;;
      esac
      ;;
  esac
}

if [ "$funcstack[1]" = "_mog" ]; then
  _mog "$@"
else
  compdef _mog mog mogmux
fi
"""


def render_completion(shell: str) -> str:
    """Return shell completion script text for the requested shell."""
    if shell == "zsh":
        return ZSH_COMPLETION
    raise ValueError(f"Unsupported shell: {shell!r} (supported: zsh)")
