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

_mog() {
  local curcontext="$curcontext" state line
  typeset -A opt_args

  local -a subcommands
  subcommands=(
    'launch:Launch or attach to the Zellij grid'
    'balance:Snap open tiled panes into balanced equal rows'
    'refresh:Re-apply titles and color settings across open panes'
    'status:Show active grid panes and task titles'
    'init:Write default ~/.config/mogmux/config.toml'
    'install:Install agent hooks for agy and claude'
    'uninstall:Remove mogmux hooks'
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
    '--fresh[Replace any existing session]' \
    '--dry-run[Print generated KDL layout and exit]' \
    '--tint[Enable subtle pane background tinting]' \
    '--no-tint[Keep native terminal color scheme]' \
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
            '--fresh[Replace any existing session]' \
            '--dry-run[Print generated KDL layout and exit]' \
            '--tint[Enable subtle pane background tinting]' \
            '--no-tint[Keep native terminal color scheme]' \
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
            '--config[Path to config.toml]:config file:_files'
          ;;
        status)
          _arguments \
            '(-h --help)'{-h,--help}'[Show help]' \
            '(-s --session)'{-s,--session}'[Zellij session name]:session:_mog_sessions' \
            '--json[Output JSON]' \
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
            '--only[Limit to one agent]:agent:(agy claude)'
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
