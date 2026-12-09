"""CLI entry point for mogmux."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from mogmux import __version__
from mogmux.adder import cmd_add
from mogmux.agent_context import (
    cmd_context_inject,
    cmd_help_agent,
    inject_command_context,
    install_mogmux_skill,
    uninstall_mogmux_skill,
)
from mogmux.alerts import cmd_alert
from mogmux.atari_sfx import cmd_sound
from mogmux.blast import cmd_blast
from mogmux.cartridge import cmd_cart, configure_cart_parser
from mogmux.clone_swap import cmd_clone, cmd_swap
from mogmux.closer import cmd_close
from mogmux.codex_hooks import install_codex_hooks, uninstall_codex_hooks
from mogmux.completion import render_completion
from mogmux.config import (
    DEFAULT_CONFIG_TOML,
    config_path,
    get_agent_config,
    load_config,
    parse_agents_spec,
)
from mogmux.context_meter import cmd_context
from mogmux.dashboard import cmd_top, default_actions, run_dashboard
from mogmux.diffview import cmd_diff
from mogmux.doctor import cmd_doctor
from mogmux.flasher import run_flasher
from mogmux.focus import cmd_focus, cmd_zoom
from mogmux.gitinfo import format_git_badge, get_git_info
from mogmux.harnesses import cmd_harnesses, uses_generic_watcher
from mogmux.history import cmd_history
from mogmux.hooks import (
    handle_hook,
    install_agy_hooks,
    install_claude_hooks,
    uninstall_agy_hooks,
    uninstall_claude_hooks,
)
from mogmux.inbox import cmd_inbox
from mogmux.konami import cmd_konami
from mogmux.layout import (
    balanced_row_counts,
    generate_balance_layout_kdl,
    generate_layout_kdl,
    parse_terminal_command,
)
from mogmux.mouse_actions import cmd_clone_at, cmd_zoom_at
from mogmux.mouse_clear import cmd_clear_at, cmd_setup_wezterm
from mogmux.mouse_daemon import cmd__mouse, cmd_mouse, ensure_mouse_daemon
from mogmux.navigator import VALID_STATUSES, cmd_next
from mogmux.onboard import cmd_onboard, configure_onboard_parser
from mogmux.peek import cmd_digest, cmd_peek
from mogmux.pet import cmd__pet, cmd_pet, configure_hidden_pet_parser, configure_pet_parser
from mogmux.presets import apply_preset_to_config, cmd_preset, validate_preset_name
from mogmux.queue import cmd_queue
from mogmux.race import cmd_race, configure_race_parser
from mogmux.redact import cmd_redact
from mogmux.relay import cmd_relay, configure_relay_parser
from mogmux.renamer import cmd_rename
from mogmux.scores import cmd_scores, configure_scores_parser
from mogmux.sender import cmd_send
from mogmux.snapshots import cmd_restore, cmd_save
from mogmux.splash import cmd_splash, play_splash, should_play_splash
from mogmux.templates import cmd_template, launch_template
from mogmux.terminals import cmd_setup_terminal
from mogmux.vibe import cmd__vibe, cmd_vibe, configure_hidden_vibe_parser, configure_vibe_parser
from mogmux.state import (
    delete_pane_state,
    list_pane_states,
    load_pane_state,
    normalize_pane_id,
    prune_stale_pane_states,
    save_pane_state,
    state_dir,
)
from mogmux.summarizer import run_worker
from mogmux.timing import (
    format_elapsed,
    is_stalled,
    status_age_seconds,
    transition_status,
)
from mogmux.watcher import apply_fresh_state, ensure_agy_watcher, run_agy_watcher, sync_agy_clears
from mogmux.web_cockpit import cmd_serve, configure_serve_parser
from mogmux.worktrees import cmd_wt
from mogmux.zellij import (
    apply_pane_appearance,
    check_zellij,
    close_pane,
    current_tab_info,
    delete_session,
    extract_live_pane_ids,
    focus_pane_id,
    list_panes,
    list_sessions,
    list_tabs,
    override_layout,
    rename_pane,
    set_pane_color,
    set_pane_frame_style,
)
from mogmux.zellij_setup import cmd_setup_zellij


def _resolve_mogmux_bin() -> str:
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and os.path.basename(argv0) in ("mog", "mogmux"):
        found = shutil.which(argv0) or (argv0 if os.path.isfile(argv0) else None)
        if found and os.access(found, os.X_OK):
            return str(Path(found).resolve())
    for candidate in (
        shutil.which("mog"),
        str(Path.home() / ".local" / "bin" / "mog"),
        shutil.which("mogmux"),
        str(Path.home() / ".local" / "bin" / "mogmux"),
    ):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return str(Path(candidate).resolve())
    return argv0 or "mog"


def _cmd_init(args: argparse.Namespace) -> int:
    target = config_path(args.config)
    if target.exists() and not args.force:
        print(f"Config already exists: {target} (use --force to overwrite)")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    print(f"Wrote {target}")
    return 0


def _cmd_install(args: argparse.Namespace) -> int:
    mogmux_bin = _resolve_mogmux_bin()
    targets = [args.only] if args.only else ["agy", "claude", "codex"]
    if "claude" in targets:
        p = install_claude_hooks(mogmux_bin)
        print(f"Installed Claude Code hooks -> {p}")
    if "agy" in targets:
        p = install_agy_hooks(mogmux_bin)
        print(f"Installed Antigravity CLI hooks -> {p}")
    if "codex" in targets:
        p = install_codex_hooks(mogmux_bin)
        print(f"Installed Codex CLI hooks -> {p}")
    if not args.only:
        try:
            skill_path = install_mogmux_skill()
            print(f"Installed mogmux agent skill -> {skill_path}")
        except OSError:
            pass
    return 0


def _cmd_uninstall(args: argparse.Namespace) -> int:
    targets = [args.only] if args.only else ["agy", "claude", "codex"]
    if "claude" in targets:
        p = uninstall_claude_hooks()
        if p:
            print(f"Removed mogmux hooks from {p}")
    if "agy" in targets:
        p = uninstall_agy_hooks()
        if p:
            print(f"Removed mogmux hooks from {p}")
    if "codex" in targets:
        p = uninstall_codex_hooks()
        if p:
            print(f"Removed mogmux hooks from {p}")
    if not args.only:
        try:
            removed_skill = uninstall_mogmux_skill()
            if removed_skill:
                print(f"Removed mogmux agent skill -> {removed_skill}")
        except OSError:
            pass
    return 0


def _infer_cwd_from_command(cmd: str | None) -> str:
    parsed = parse_terminal_command(cmd)
    if not parsed:
        return ""
    _, args = parsed
    i = 0
    while i < len(args) - 1:
        if args[i] == "--cwd":
            return args[i + 1]
        i += 1
    return ""


def _build_status_row(
    cfg: dict[str, Any],
    pane_id: str,
    st: dict[str, Any],
    fallback_title: str = "",
    *,
    now: float,
    fallback_cwd: str = "",
    git_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    age_sec = status_age_seconds(st, now=now) if st else None
    cwd = str(st.get("cwd") or fallback_cwd or "")
    git_info = get_git_info(cwd, cache=git_cache) if cwd else None
    return {
        "pane_id": pane_id,
        "agent": st.get("agent", "-"),
        "status": st.get("status", "-"),
        "age": format_elapsed(age_sec) if age_sec is not None else "-",
        "age_seconds": round(age_sec, 1) if age_sec is not None else None,
        "stalled": is_stalled(cfg, st, now=now) if st else False,
        "title": st.get("title") or fallback_title,
        "cwd": cwd,
        "git": git_info,
    }


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    session = args.session or os.environ.get("ZELLIJ_SESSION_NAME") or cfg["grid"]["session"]
    if getattr(args, "watch", False):
        return run_dashboard(
            session,
            cfg,
            interval=float(getattr(args, "interval", 1.0)),
            once=bool(getattr(args, "once", False)),
            keep_open=bool(getattr(args, "keep_open", False)),
            actions=default_actions(session, config_override=args.config),
        )
    panes = list_panes(session)
    live_ids = extract_live_pane_ids(panes)
    if live_ids:
        prune_stale_pane_states(session, live_ids)
    states = {str(s.get("pane_id")): s for s in list_pane_states(session)}
    now = time.time()
    git_cache: dict[str, Any] = {}

    rows: list[dict[str, Any]] = []
    if panes:
        for p in panes:
            if p.get("is_plugin"):
                continue
            pid = str(p.get("id", ""))
            st = states.get(pid) or states.get(f"terminal_{pid}") or {}
            fallback_cwd = _infer_cwd_from_command(p.get("terminal_command"))
            rows.append(
                _build_status_row(
                    cfg,
                    pid,
                    st,
                    str(p.get("title", "")),
                    now=now,
                    fallback_cwd=fallback_cwd,
                    git_cache=git_cache,
                )
            )
    else:
        for pid, st in sorted(states.items()):
            rows.append(_build_status_row(cfg, pid, st, now=now, git_cache=git_cache))

    if args.json:
        print(json.dumps({"session": session, "panes": rows}, indent=2))
        return 0

    if not rows:
        print(f"No panes found for session {session!r}.")
        return 0

    stall_glyph = str(cfg.get("status", {}).get("stall_glyph") or "⏳")
    branch_badges = [format_git_badge(r.get("git")) or "-" for r in rows]
    branch_col_w = max(8, min(24, max((len(b) for b in branch_badges), default=1) + 2))
    print(f"Session: {session}")
    print(
        f"{'PANE':<12} {'AGENT':<8} {'STATUS':<9} {'AGE':<11} "
        f"{'TITLE':<26} {'BRANCH':<{branch_col_w}} {'CWD'}"
    )
    for r, badge in zip(rows, branch_badges):
        age_cell = f"{r['age']} {stall_glyph}" if r["stalled"] else str(r["age"])
        if len(badge) >= branch_col_w:
            badge_cell = badge[: branch_col_w - 2] + "…"
        else:
            badge_cell = badge
        print(
            f"{r['pane_id']:<12} {r['agent']:<8} {r['status']:<9} {age_cell:<11} "
            f"{str(r['title'])[:25]:<26} {badge_cell:<{branch_col_w}} {r['cwd']}"
        )
    return 0


def _inspect_active_tab(
    session: str | None,
) -> tuple[
    list[dict[str, Any]],
    int,
    list[tuple[str, int]],
    list[tuple[str, int]],
    int | None,
]:
    """Return ``(tiled_terminals, pane_count, top_bars, bottom_bars, tab_id)``."""
    tab = current_tab_info(session)
    if tab is None:
        tabs = list_tabs(session)
        tab = next((t for t in tabs if t.get("active")), tabs[0] if tabs else None)

    tab_id = tab.get("tab_id") if tab is not None else None
    panes = list_panes(session)
    if tab_id is not None:
        tab_panes = [p for p in panes if p.get("tab_id") == tab_id]
    elif tab is not None and tab.get("position") is not None:
        pos = tab["position"]
        tab_panes = [p for p in panes if p.get("tab_position") == pos]
    else:
        tab_panes = panes

    tiled_terminals = [
        p
        for p in tab_panes
        if not p.get("is_plugin")
        and not p.get("is_floating")
        and not p.get("is_suppressed")
    ]
    # Keep reading order (top-to-bottom, left-to-right) so panes stay put visually.
    tiled_terminals.sort(
        key=lambda p: (
            int(p.get("pane_y") or 0),
            int(p.get("pane_x") or 0),
            int(p.get("id") or 0),
        )
    )
    pane_count = len(tiled_terminals)
    if pane_count == 0 and tab is not None:
        pane_count = int(tab.get("selectable_tiled_panes_count") or 0)

    min_term_y = min((int(p.get("pane_y") or 0) for p in tiled_terminals), default=0)
    bar_plugins = [
        p
        for p in tab_panes
        if p.get("is_plugin")
        and not p.get("is_floating")
        and not p.get("is_suppressed")
        and p.get("plugin_url")
        and (
            p.get("is_selectable") is False
            or (
                int(p.get("pane_rows") or 0) <= 2
                and str(p.get("plugin_url")).endswith(
                    ("tab-bar", "status-bar", "compact-bar")
                )
            )
        )
    ]
    bar_plugins.sort(key=lambda p: int(p.get("pane_y") or 0))

    top_bars: list[tuple[str, int]] = []
    bottom_bars: list[tuple[str, int]] = []
    for p in bar_plugins:
        url = str(p["plugin_url"])
        size = max(1, int(p.get("pane_rows") or 1))
        pane_y = int(p.get("pane_y") or 0)
        if pane_y == 0 or (tiled_terminals and pane_y < min_term_y):
            top_bars.append((url, size))
        else:
            bottom_bars.append((url, size))

    return tiled_terminals, pane_count, top_bars, bottom_bars, tab_id


def _cmd_balance(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    session = args.session or os.environ.get("ZELLIJ_SESSION_NAME") or cfg["grid"]["session"]
    check_zellij()

    tiled_terminals, pane_count, top_bars, bottom_bars, tab_id = _inspect_active_tab(session)
    if pane_count < 1:
        print(f"No tiled panes found in active tab for session {session!r}.", file=sys.stderr)
        return 1

    try:
        row_counts = balanced_row_counts(pane_count, rows=args.rows, cols=args.cols)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    pane_commands = (
        [parse_terminal_command(p.get("terminal_command")) for p in tiled_terminals]
        if tiled_terminals
        else None
    )
    kdl = generate_balance_layout_kdl(
        row_counts,
        pane_commands=pane_commands,
        top_bars=top_bars,
        bottom_bars=bottom_bars,
    )
    if args.dry_run:
        sys.stdout.write(kdl)
        return 0

    if getattr(args, "no_agent_context", False):
        os.environ["MOGMUX_AGENT_CONTEXT"] = "0"

    before_ids = {p.get("id") for p in tiled_terminals if p.get("id") is not None}
    focused_id = next(
        (p.get("id") for p in tiled_terminals if p.get("is_focused") and p.get("id") is not None),
        None,
    )

    ok, err = override_layout(
        session,
        kdl,
        apply_only_to_active_tab=True,
        retain_existing_terminal_panes=True,
        retain_existing_plugin_panes=False,
    )
    if not ok:
        print(
            f"Failed to balance session {session!r}: {err or 'override-layout failed'}",
            file=sys.stderr,
        )
        return 1

    # Safety cleanup: if any command pane had non-default run flags and Zellij
    # spawned an unmatched duplicate slot, close only the newly created IDs.
    if before_ids:
        after_panes = list_panes(session)
        stray_ids = [
            p.get("id")
            for p in after_panes
            if (tab_id is None or p.get("tab_id") == tab_id)
            and not p.get("is_plugin")
            and not p.get("is_floating")
            and not p.get("is_suppressed")
            and p.get("id") is not None
            and p.get("id") not in before_ids
        ]
        for pid in stray_ids:
            close_pane(session, f"terminal_{pid}")

    if focused_id is not None:
        focus_pane_id(session, f"terminal_{focused_id}")

    shape = " + ".join(str(c) for c in row_counts)
    noun = "pane" if pane_count == 1 else "panes"
    print(f"Balanced {pane_count} {noun} -> {shape}")
    return 0


def _cmd_refresh(args: argparse.Namespace) -> int:
    """Re-apply current config titles and color/tint settings to all open panes."""
    cfg = load_config(args.config)
    if args.tint:
        cfg["grid"]["pane_tint"] = True
    elif args.no_tint:
        cfg["grid"]["pane_tint"] = False

    session = args.session or os.environ.get("ZELLIJ_SESSION_NAME") or cfg["grid"]["session"]
    check_zellij()

    panes = list_panes(session)
    if not panes:
        print(f"No open panes found for session {session!r}.", file=sys.stderr)
        return 1

    live_ids = extract_live_pane_ids(panes)
    if live_ids:
        prune_stale_pane_states(session, live_ids)
    sync_agy_clears(session, cfg)
    states = {str(s.get("pane_id")): s for s in list_pane_states(session)}
    if any(st.get("agent") == "agy" for st in states.values()):
        ensure_agy_watcher(_resolve_mogmux_bin(), session, config_override=args.config)
    pane_tint = bool(cfg.get("grid", {}).get("pane_tint", False))
    updated = 0

    for p in panes:
        if p.get("is_plugin") or p.get("is_suppressed"):
            continue
        raw_id = p.get("id")
        if raw_id is None:
            continue
        pid_str = str(raw_id)
        term_id = f"terminal_{pid_str}"
        st = states.get(pid_str) or states.get(term_id)
        if st:
            apply_pane_appearance(
                cfg,
                session,
                term_id,
                str(st.get("agent") or "claude"),
                str(st.get("status") or "idle"),
                str(st.get("title") or ""),
                reset_if_untinted=True,
                stalled=is_stalled(cfg, st),
                cwd=str(st.get("cwd") or _infer_cwd_from_command(p.get("terminal_command"))),
            )
            updated += 1
        elif not pane_tint:
            set_pane_color(session, term_id, reset=True)
            updated += 1

    mode_desc = "tinted" if pane_tint else "native terminal colors"
    noun = "pane" if updated == 1 else "panes"
    print(f"Refreshed {updated} {noun} ({mode_desc})")
    return 0


def _prepare_zsh_autolaunch(
    cmd_list: list[str],
    mogmux_bin: str,
    *,
    extra_env: dict[str, str] | None = None,
) -> tuple[dict[str, str], Path]:
    """Create a self-cleaning ZDOTDIR shim that runs `cmd_list` as an interactive zsh job.

    Running the agent inside interactive zsh gives full POSIX job control (Ctrl+Z,
    `jobs`, `fg`, `bg`) while keeping the user's normal `~/.zshrc` and dropping right
    back to the prompt when the agent exits.
    """
    zdot_root = state_dir() / "zdot"
    zdot_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="mog-", dir=zdot_root))

    orig_zdot = os.environ.get("ZDOTDIR", "")
    real_dir = orig_zdot or str(Path.home())
    q_real = shlex.quote(real_dir)
    q_tmp = shlex.quote(str(tmp_dir))

    for fname in (".zshenv", ".zprofile", ".zlogin"):
        (tmp_dir / fname).write_text(
            f'[[ -f {q_real}/{fname} ]] && source {q_real}/{fname}\n',
            encoding="utf-8",
        )

    (tmp_dir / ".zshrc").write_text(
        f"""if [[ -n "${{MOGMUX_ORIG_ZDOTDIR:-}}" ]]; then
  export ZDOTDIR="$MOGMUX_ORIG_ZDOTDIR"
else
  unset ZDOTDIR
fi
[[ -f {q_real}/.zshrc ]] && source {q_real}/.zshrc
rm -rf {q_tmp} 2>/dev/null

_mogmux_pane_exit_check() {{
  if (( ${{#jobstates}} == 0 )); then
    precmd_functions=(${{precmd_functions:#_mogmux_pane_exit_check}})
    unset -f _mogmux_pane_exit_check 2>/dev/null
    if [[ -n "${{MOGMUX_EXIT_BIN:-}}" && -n "${{ZELLIJ_PANE_ID:-}}" ]]; then
      "$MOGMUX_EXIT_BIN" _pane-exit >/dev/null 2>&1 &!
    fi
  fi
}}

_mogmux_autolaunch() {{
  zle -D zle-line-init 2>/dev/null
  if [[ -n "${{_MOGMUX_ORIG_LINE_INIT:-}}" ]]; then
    zle -N zle-line-init "$_MOGMUX_ORIG_LINE_INIT"
    unset _MOGMUX_ORIG_LINE_INIT
  fi
  local cmd="$MOGMUX_LAUNCH_CMD"
  unset MOGMUX_LAUNCH_CMD
  if [[ -n "$cmd" ]]; then
    precmd_functions+=(_mogmux_pane_exit_check)
    BUFFER="$cmd"
    zle accept-line
  fi
}}

if (( $+widgets[zle-line-init] )); then
  _MOGMUX_ORIG_LINE_INIT="${{widgets[zle-line-init]#user:}}"
fi
zle -N zle-line-init _mogmux_autolaunch
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    env["ZDOTDIR"] = str(tmp_dir)
    if orig_zdot:
        env["MOGMUX_ORIG_ZDOTDIR"] = orig_zdot
    else:
        env.pop("MOGMUX_ORIG_ZDOTDIR", None)
    env["MOGMUX_LAUNCH_CMD"] = shlex.join(cmd_list)
    env["MOGMUX_EXIT_BIN"] = mogmux_bin
    return env, tmp_dir


def _cmd_pane_start(args: argparse.Namespace) -> int:
    if os.environ.get("MOGMUX_CHILD"):
        return 0
    pane_id = os.environ.get("ZELLIJ_PANE_ID", "").strip()
    if not pane_id:
        return 0
    cfg = load_config(args.config)
    session = os.environ.get("ZELLIJ_SESSION_NAME", "").strip() or cfg["grid"]["session"]
    cwd = args.cwd or os.getcwd()
    apply_fresh_state(cfg, session, pane_id, args.agent, session_id="", cwd=cwd)
    if args.agent == "agy":
        ensure_agy_watcher(_resolve_mogmux_bin(), session, config_override=args.config)
    return 0


def _cmd_pane_exit(args: argparse.Namespace) -> int:
    pane_id = os.environ.get("ZELLIJ_PANE_ID", "").strip()
    if not pane_id:
        return 0
    cfg = load_config(args.config)
    session = os.environ.get("ZELLIJ_SESSION_NAME", "").strip() or cfg["grid"]["session"]
    if pane_id:
        set_pane_color(session, pane_id, reset=True)
        delete_pane_state(session, pane_id)
    shell = os.environ.get("SHELL") or "/bin/zsh"
    rename_pane(session, pane_id, os.path.basename(shell))
    return 0


def _cmd_pane(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    agent_name = args.agent
    agent_cfg = get_agent_config(cfg, agent_name)
    session = os.environ.get("ZELLIJ_SESSION_NAME", "").strip() or cfg["grid"]["session"]
    pane_id = os.environ.get("ZELLIJ_PANE_ID", "").strip()
    cwd = args.cwd or os.getcwd()

    if args.frame_style and pane_id:
        set_pane_frame_style(session, args.frame_style)

    if pane_id:
        norm_id = normalize_pane_id(pane_id)
        existing = (
            load_pane_state(session, pane_id)
            or (load_pane_state(session, norm_id) if norm_id else {})
            or (load_pane_state(session, f"terminal_{norm_id}") if norm_id else {})
        )
        locked = bool(existing.get("title_locked") and existing.get("title"))
        label = str(agent_cfg.get("label") or agent_name)
        initial_title = str(existing["title"]) if locked else f"{label} · {args.slot}"
        now = time.time()
        pane_state: dict[str, Any] = {
            "pane_id": pane_id,
            "session": session,
            "agent": agent_name,
            "session_id": "",
            "title": initial_title,
            "title_source": str(existing.get("title_source") or "manual") if locked else "fresh",
            "cwd": cwd,
            "history": [],
            "updated": now,
        }
        if locked:
            pane_state["title_locked"] = True
        transition_status(pane_state, "fresh", now=now)
        save_pane_state(session, pane_id, pane_state)
        apply_pane_appearance(
            cfg,
            session,
            pane_id,
            agent_name,
            "fresh",
            initial_title,
            reset_if_untinted=True,
            cwd=cwd,
        )
        if agent_name == "agy" or uses_generic_watcher(agent_name, cfg):
            ensure_agy_watcher(_resolve_mogmux_bin(), session, config_override=args.config)

    cmd_list = list(agent_cfg.get("command") or [agent_name]) + list(
        agent_cfg.get("args") or []
    )
    exe = shutil.which(cmd_list[0])
    rc = 0
    if not exe:
        print(f"[mogmux] {cmd_list[0]!r} not found on PATH.", file=sys.stderr)
        rc = 127
    else:
        cmd_list[0] = exe
        cmd_list, ctx_env = inject_command_context(
            agent_name,
            cmd_list,
            session=session,
            pane_id=pane_id,
            cfg=cfg,
            no_flag=bool(getattr(args, "no_agent_context", False)),
        )
        os.chdir(cwd)
        shell_on_exit = bool(cfg.get("grid", {}).get("shell_on_exit", True))
        shell = os.environ.get("SHELL") or "/bin/zsh"
        if (
            shell_on_exit
            and os.path.basename(shell) == "zsh"
            and os.path.isfile(shell)
            and os.access(shell, os.X_OK)
        ):
            env, _ = _prepare_zsh_autolaunch(cmd_list, _resolve_mogmux_bin(), extra_env=ctx_env)
            os.execvpe(shell, [shell, "-i"], env)
        prev_env = {k: os.environ.get(k) for k in ctx_env}
        os.environ.update(ctx_env)
        try:
            rc = subprocess.call(cmd_list)
        except KeyboardInterrupt:
            rc = 130
        finally:
            for k, orig_val in prev_env.items():
                if orig_val is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = orig_val

    if pane_id:
        set_pane_color(session, pane_id, reset=True)
        delete_pane_state(session, pane_id)

    if cfg.get("grid", {}).get("shell_on_exit", True):
        shell = os.environ.get("SHELL") or "/bin/zsh"
        if pane_id:
            rename_pane(session, pane_id, os.path.basename(shell))
        os.execvp(shell, [shell])
    return rc


def _next_available_session_name(base: str, existing: dict[str, bool]) -> str:
    """Return ``base`` if unused, else the first ``<base>-<N>`` not in ``existing``."""
    if base not in existing:
        return base
    idx = 2
    while f"{base}-{idx}" in existing:
        idx += 1
    return f"{base}-{idx}"


def _cmd_launch(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    template_name = getattr(args, "template", None)
    if template_name:
        return launch_template(
            str(template_name),
            cfg,
            session=getattr(args, "session", None),
            dry_run=bool(getattr(args, "dry_run", False)),
            fresh=bool(getattr(args, "fresh", False)),
            new=bool(getattr(args, "new", False)),
            no_splash=bool(getattr(args, "no_splash", False)),
            config_override=args.config,
        )

    preset_cwds: list[str] | None = None
    preset_session: str | None = None
    preset_name = getattr(args, "preset", None)
    if preset_name:
        try:
            validate_preset_name(preset_name)
            cfg, preset_cwds, preset_session = apply_preset_to_config(cfg, preset_name)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        except KeyError:
            print(f"Preset {preset_name!r} not found.", file=sys.stderr)
            return 1

    if args.agents:
        cfg["grid"]["rows"] = parse_agents_spec(args.agents, cols=args.cols)
    elif args.cols:
        flat = [a for row in cfg["grid"]["rows"] for a in row]
        cfg["grid"]["rows"] = [
            flat[i : i + args.cols] for i in range(0, len(flat), args.cols)
        ]
    if args.tint:
        cfg["grid"]["pane_tint"] = True
    elif args.no_tint:
        cfg["grid"]["pane_tint"] = False

    session = args.session or preset_session or cfg["grid"]["session"]
    mogmux_bin = _resolve_mogmux_bin()
    slot_cwds = args.slot_cwd or preset_cwds or None
    kdl = generate_layout_kdl(cfg, mogmux_bin=mogmux_bin, cwd=args.cwd, slot_cwds=slot_cwds)

    if args.dry_run:
        sys.stdout.write(kdl)
        return 0

    if getattr(args, "no_agent_context", False):
        os.environ["MOGMUX_AGENT_CONTEXT"] = "0"

    zellij_bin, _ = check_zellij()

    existing = dict(list_sessions())
    if getattr(args, "new", False):
        session = _next_available_session_name(session, existing)
    is_new_session = (session not in existing) or bool(existing[session]) or bool(args.fresh)
    if should_play_splash(
        cfg,
        is_new_session=is_new_session,
        no_splash=bool(getattr(args, "no_splash", False)),
    ):
        try:
            play_splash(cfg)
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    if session in existing:
        is_exited = existing[session]
        if is_exited or args.fresh:
            if not is_exited:
                subprocess.run(
                    [zellij_bin, "kill-session", session],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            delete_session(session)
        else:
            if os.environ.get("ZELLIJ_SESSION_NAME") == session:
                print(
                    f"Already inside Zellij session {session!r}. "
                    "Use 'mog --new' or 'mog -s <name>' to start another grid.",
                    file=sys.stderr,
                )
                return 1
            ensure_mouse_daemon(session, config_path=args.config, cfg=cfg)
            os.execvp(zellij_bin, [zellij_bin, "attach", session])
            return 0

    layout_dir = state_dir() / "layouts"
    layout_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c for c in session if c.isalnum() or c in "-_.") or "mogmux"
    layout_path = layout_dir / f"{safe_name}.kdl"
    layout_path.write_text(kdl, encoding="utf-8")

    ensure_mouse_daemon(session, config_path=args.config, cfg=cfg)

    os.execvp(
        zellij_bin,
        [
            zellij_bin,
            "--new-session-with-layout",
            str(layout_path),
            "--session",
            session,
        ],
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mog",
        description="Configurable 6-up Zellij grid for AI coding agents with live color-coding and 1-3 word task titles.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"mogmux {__version__}")

    # Top-level launch flags so bare `mog` and `mog --agents ...` work directly.
    parser.add_argument("-s", "--session", help="Zellij session name (default from config)")
    parser.add_argument("--agents", help="Agent grid spec, e.g. agy:3,claude:3")
    parser.add_argument("--cols", type=int, help="Number of columns per row")
    parser.add_argument("-C", "--cwd", help="Working directory for all panes")
    parser.add_argument(
        "--slot-cwd",
        action="append",
        help="Per-slot working directory (repeatable, in slot order)",
    )
    parser.add_argument("-N", "--new", action="store_true", help="Launch a new independent session (e.g. mogmux-2) instead of attaching")
    parser.add_argument("--fresh", action="store_true", help="Replace any existing session")
    parser.add_argument("--dry-run", action="store_true", help="Print generated KDL layout and exit")
    parser.add_argument("--tint", action="store_true", help="Enable subtle pane background tinting")
    parser.add_argument("--no-tint", action="store_true", help="Keep native terminal color scheme (default)")
    parser.add_argument("--config", help="Path to config.toml")
    parser.add_argument("--preset", help="Launch a saved workspace preset by name")
    parser.add_argument("--template", help="Launch a saved multi-repo template blueprint")
    parser.add_argument("--no-splash", action="store_true", help="Skip the fullscreen intro splash")
    parser.add_argument(
        "--no-agent-context",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Disable automatic mogmux context pointer for launched agents",
    )

    sub = parser.add_subparsers(dest="subcommand")

    p_launch = sub.add_parser("launch", help="Launch or attach to the Zellij grid")
    p_launch.add_argument("-s", "--session")
    p_launch.add_argument("--agents")
    p_launch.add_argument("--cols", type=int)
    p_launch.add_argument("-C", "--cwd")
    p_launch.add_argument("--slot-cwd", action="append")
    p_launch.add_argument("-N", "--new", action="store_true", default=argparse.SUPPRESS, help="Launch a new independent session (e.g. mogmux-2) instead of attaching")
    p_launch.add_argument("--fresh", action="store_true")
    p_launch.add_argument("--dry-run", action="store_true")
    p_launch.add_argument("--tint", action="store_true")
    p_launch.add_argument("--no-tint", action="store_true")
    p_launch.add_argument("--config")
    p_launch.add_argument("--preset", default=argparse.SUPPRESS, help="Launch a saved workspace preset by name")
    p_launch.add_argument("--template", default=argparse.SUPPRESS, help="Launch a saved multi-repo template blueprint")
    p_launch.add_argument("--no-splash", action="store_true", default=argparse.SUPPRESS, help="Skip the fullscreen intro splash")
    p_launch.add_argument("--no-agent-context", action="store_true", default=argparse.SUPPRESS, help="Disable automatic mogmux context pointer")

    p_init = sub.add_parser("init", help="Write default ~/.config/mogmux/config.toml")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config.toml")
    p_init.add_argument("--config", help="Target config path")

    p_install = sub.add_parser("install", help="Install agent hooks for agy, claude, and codex")
    p_install.add_argument("--only", choices=["agy", "claude", "codex"])

    p_uninstall = sub.add_parser("uninstall", help="Remove mogmux hooks")
    p_uninstall.add_argument("--only", choices=["agy", "claude", "codex"])

    p_status = sub.add_parser("status", help="Show active grid panes and task titles")
    p_status.add_argument("-s", "--session", default=argparse.SUPPRESS)
    p_status.add_argument("--json", action="store_true")
    p_status.add_argument(
        "-w", "--watch", action="store_true", help="Watch panes in a live TUI dashboard"
    )
    p_status.add_argument(
        "--interval", type=float, default=1.0, help="Watch refresh interval in seconds"
    )
    p_status.add_argument(
        "--once", action="store_true", help="Render one dashboard snapshot and exit"
    )
    p_status.add_argument(
        "--keep-open", action="store_true", help="Stay open after focusing a pane"
    )
    p_status.add_argument("--config", default=argparse.SUPPRESS)

    p_top = sub.add_parser(
        "top",
        help="Live interactive TUI dashboard for all panes in the session",
    )
    p_top.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_top.add_argument(
        "--interval", type=float, default=1.0, help="Refresh interval in seconds (default: 1.0)"
    )
    p_top.add_argument(
        "--once", action="store_true", help="Render one snapshot and exit"
    )
    p_top.add_argument(
        "--keep-open", action="store_true", help="Stay open after focusing a pane"
    )
    p_top.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_inbox = sub.add_parser(
        "inbox",
        help="Floating interactive attention inbox for waiting, ready, and idle panes",
    )
    p_inbox.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_inbox.add_argument(
        "--waiting-only",
        action="store_true",
        help="Include only waiting and flashing-ready panes (exclude plain idle panes)",
    )
    p_inbox.add_argument(
        "--once",
        action="store_true",
        help="Print one inbox snapshot and exit",
    )
    p_inbox.add_argument(
        "--json",
        action="store_true",
        help="Output inbox items as JSON",
    )
    p_inbox.add_argument(
        "--interval",
        type=float,
        default=1.5,
        help="Refresh interval in seconds (default: 1.5)",
    )
    p_inbox.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_balance = sub.add_parser(
        "balance",
        help="Snap tiled panes in the active tab into balanced equal-size rows",
    )
    p_balance.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_balance.add_argument("--rows", type=int, help="Force number of balanced rows")
    p_balance.add_argument("--cols", type=int, default=argparse.SUPPRESS, help="Max columns per row")
    p_balance.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print generated KDL layout without applying",
    )
    p_balance.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_add = sub.add_parser(
        "add",
        help="Spawn a new agent pane in the active tab and auto-balance the grid",
    )
    p_add.add_argument(
        "agent",
        nargs="?",
        help="Agent name to launch (default: first agent in config grid.rows)",
    )
    p_add.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_add.add_argument("-C", "--cwd", default=argparse.SUPPRESS, help="Working directory for the new pane")
    p_add.add_argument(
        "-d",
        "--direction",
        choices=["right", "down"],
        help="Split direction for the new pane",
    )
    p_add.add_argument(
        "-f",
        "--floating",
        action="store_true",
        help="Open as a floating pane (skips grid balance)",
    )
    p_add.add_argument(
        "--no-balance",
        action="store_true",
        help="Do not auto-balance the grid after spawning",
    )
    p_add.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print the zellij action new-pane command without running",
    )
    p_add.add_argument(
        "-w",
        "--worktree",
        metavar="BRANCH",
        help="Create or reuse a Git worktree for BRANCH and launch the pane there",
    )
    p_add.add_argument(
        "--base",
        dest="base_ref",
        help="Base Git ref when creating a new branch with --worktree",
    )
    p_add.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_wt = sub.add_parser(
        "wt",
        aliases=["worktree"],
        help="Spawn an agent pane in a Git worktree, list worktrees, or clean idle ones",
    )
    p_wt.add_argument(
        "action_or_branch",
        nargs="?",
        metavar="BRANCH|list|clean|new",
        help="Action ('list', 'clean', 'new') or branch name to spawn",
    )
    p_wt.add_argument(
        "extra",
        nargs="*",
        metavar="ARG",
        help="Agent name (shorthand) or branch and agent (for 'new')",
    )
    p_wt.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_wt.add_argument("-C", "--cwd", default=argparse.SUPPRESS, help="Repository path / working directory")
    p_wt.add_argument("--base", dest="base_ref", help="Base Git ref for creating a new branch")
    p_wt.add_argument(
        "-f",
        "--floating",
        action="store_true",
        help="Open as a floating pane (skips grid balance)",
    )
    p_wt.add_argument(
        "--no-balance",
        action="store_true",
        help="Do not auto-balance the grid after spawning",
    )
    p_wt.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Preview planned command or clean targets without applying",
    )
    p_wt.add_argument("--json", action="store_true", help="Output JSON (for list/clean)")
    p_wt.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Confirm removing clean idle worktrees without prompting",
    )
    p_wt.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_clone = sub.add_parser(
        "clone",
        help="Clone a pane's working directory into a new agent pane",
    )
    p_clone.add_argument(
        "agent",
        nargs="?",
        help="Agent name to launch (default: same agent as source pane)",
    )
    p_clone.add_argument(
        "-p",
        "--pane",
        help="Source Zellij pane ID (e.g. 3 or terminal_3; default: focused pane)",
    )
    p_clone.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_clone.add_argument(
        "-f",
        "--floating",
        action="store_true",
        help="Open as a floating pane (skips grid balance)",
    )
    p_clone.add_argument(
        "--no-balance",
        action="store_true",
        help="Do not auto-balance the grid after cloning",
    )
    p_clone.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print the zellij action new-pane command without running",
    )
    p_clone.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_swap = sub.add_parser(
        "swap",
        help="Hot-swap a pane's running agent in place while keeping its cwd",
    )
    p_swap.add_argument(
        "agent",
        nargs="?",
        help="Replacement agent name (prompts interactively if omitted in a TTY)",
    )
    p_swap.add_argument(
        "-p",
        "--pane",
        help="Target Zellij pane ID (e.g. 3 or terminal_3; default: focused pane)",
    )
    p_swap.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_swap.add_argument(
        "--force",
        action="store_true",
        help="Swap even if the target pane is currently working or waiting",
    )
    p_swap.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print the zellij action new-pane command without running",
    )
    p_swap.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_close = sub.add_parser(
        "close",
        help="Close fresh or targeted panes cleanly and rebalance the grid",
    )
    p_close.add_argument(
        "target",
        nargs="?",
        help="Target pane ID (3 or terminal_3) or title substring",
    )
    p_close.add_argument(
        "--fresh",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Sweep all fresh (○ new session) panes",
    )
    p_close.add_argument(
        "--current",
        action="store_true",
        help="Close the currently focused non-plugin pane",
    )
    p_close.add_argument(
        "--force",
        action="store_true",
        help="Allow closing active working or waiting panes",
    )
    p_close.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Confirm closing multiple non-fresh panes",
    )
    p_close.add_argument(
        "--no-balance",
        action="store_true",
        help="Do not auto-balance remaining tiled panes after closing",
    )
    p_close.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Preview matched panes without closing",
    )
    p_close.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON",
    )
    p_close.add_argument(
        "-s",
        "--session",
        default=argparse.SUPPRESS,
        help="Zellij session name",
    )
    p_close.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to config.toml",
    )

    p_refresh = sub.add_parser(
        "refresh",
        help="Re-apply titles and color settings (resets tint when pane_tint is off)",
    )
    p_refresh.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_refresh.add_argument("--tint", action="store_true", default=argparse.SUPPRESS)
    p_refresh.add_argument("--no-tint", action="store_true", default=argparse.SUPPRESS)
    p_refresh.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_next = sub.add_parser(
        "next",
        help="Jump to the next tracked agent pane needing attention",
    )
    p_next.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_next.add_argument(
        "--status",
        choices=list(VALID_STATUSES),
        help="Cycle only panes with this status",
    )
    p_next.add_argument(
        "--all",
        action="store_true",
        help="Include working and fresh panes when cycling",
    )
    p_next.add_argument(
        "--list",
        action="store_true",
        help="Print ranked candidate panes without focusing",
    )
    p_next.add_argument("--json", action="store_true", help="Output JSON")
    p_next.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_focus = sub.add_parser(
        "focus",
        help="Fuzzy-jump to any pane (interactive popup when no query given)",
    )
    p_focus.add_argument(
        "query",
        nargs="*",
        help="Optional fuzzy query (pane ID, title, agent, or folder)",
    )
    p_focus.add_argument(
        "-z",
        "--zoom",
        action="store_true",
        help="Toggle fullscreen zoom on the focused pane",
    )
    p_focus.add_argument(
        "--list",
        action="store_true",
        help="Print ranked matching panes without focusing",
    )
    p_focus.add_argument("--json", action="store_true", help="Output JSON")
    p_focus.add_argument(
        "-s", "--session", default=argparse.SUPPRESS, help="Zellij session name"
    )
    p_focus.add_argument(
        "--config", default=argparse.SUPPRESS, help="Path to config.toml"
    )

    p_zoom = sub.add_parser(
        "zoom",
        help="Fuzzy-jump to any pane and toggle fullscreen zoom",
    )
    p_zoom.add_argument(
        "query",
        nargs="*",
        help="Optional fuzzy query (pane ID, title, agent, or folder)",
    )
    p_zoom.add_argument(
        "--list",
        action="store_true",
        help="Print ranked matching panes without focusing",
    )
    p_zoom.add_argument("--json", action="store_true", help="Output JSON")
    p_zoom.add_argument(
        "-s", "--session", default=argparse.SUPPRESS, help="Zellij session name"
    )
    p_zoom.add_argument(
        "--config", default=argparse.SUPPRESS, help="Path to config.toml"
    )

    p_rename = sub.add_parser(
        "rename",
        aliases=["pin"],
        help="Lock a manual title on a pane so auto-summarizer won't overwrite it",
    )
    p_rename.add_argument("title", nargs="*", help="Manual pane title")
    p_rename.add_argument(
        "-u",
        "--unlock",
        action="store_true",
        help="Unlock pane title and resume auto-summarizer",
    )
    p_rename.add_argument(
        "-p",
        "--pane",
        help="Target Zellij pane ID (defaults to ZELLIJ_PANE_ID or focused pane)",
    )
    p_rename.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_rename.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_unpin = sub.add_parser(
        "unpin",
        help="Unlock a pane's manual title so auto-summarizer resumes",
    )
    p_unpin.set_defaults(unlock=True, title=[])
    p_unpin.add_argument(
        "-p",
        "--pane",
        help="Target Zellij pane ID (defaults to ZELLIJ_PANE_ID or focused pane)",
    )
    p_unpin.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_unpin.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_doctor = sub.add_parser(
        "doctor",
        help="Check Zellij, config, hooks, summarizer, watcher, and stale state",
    )
    p_doctor.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_doctor.add_argument(
        "--fix",
        action="store_true",
        help="Start missing agy watcher and prune orphaned pane states",
    )
    p_doctor.add_argument("--json", action="store_true", help="Output JSON report")
    p_doctor.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_history = sub.add_parser(
        "history",
        help="Show timestamped session activity log and sprint replay summary",
    )
    p_history.add_argument(
        "--today",
        action="store_true",
        help="Show activity since local midnight today with summary",
    )
    p_history.add_argument(
        "--since",
        help="Show activity since time spec (e.g. today, yesterday, 30m, 2h, 1d, 7d)",
    )
    p_history.add_argument(
        "-s",
        "--session",
        default=argparse.SUPPRESS,
        help="Filter by Zellij session name",
    )
    p_history.add_argument(
        "-p",
        "--pane",
        help="Filter by pane ID (e.g. 3 or terminal_3)",
    )
    p_history.add_argument(
        "--agent",
        help="Filter by agent name (e.g. agy, claude, codex)",
    )
    p_history.add_argument(
        "--summary",
        action="store_true",
        help="Include sprint summary footer",
    )
    p_history.add_argument(
        "--limit",
        type=int,
        default=40,
        help="Maximum number of recent events to show (default: 40)",
    )
    p_history.add_argument(
        "--json",
        action="store_true",
        help="Output JSON report",
    )
    p_history.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to config.toml",
    )

    p_send = sub.add_parser(
        "send",
        help="Send text or a command to targeted or filtered Zellij panes",
    )
    p_send.add_argument(
        "target",
        nargs="?",
        help="Target pane ID (3 or terminal_3), title substring, status, or 'all'",
    )
    p_send.add_argument(
        "text",
        nargs="*",
        help="Text or command to send (alternative to -m/--message)",
    )
    p_send.add_argument(
        "-m",
        "--message",
        "--text",
        dest="message",
        help="Text or command to send",
    )
    p_send.add_argument(
        "--status",
        choices=["working", "idle", "waiting", "fresh"],
        help="Filter target panes by agent status",
    )
    p_send.add_argument(
        "--idle",
        action="store_true",
        help="Target idle panes (shorthand for --status idle)",
    )
    p_send.add_argument(
        "--agent",
        help="Filter target panes by agent name (e.g. agy, claude, codex)",
    )
    p_send.add_argument(
        "--all",
        action="store_true",
        help="Target all panes (requires --yes unless --dry-run)",
    )
    p_send.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Confirm sending when targeting all panes",
    )
    p_send.add_argument(
        "--no-enter",
        action="store_true",
        help="Write text without pressing Enter",
    )
    p_send.add_argument(
        "--exclude-self",
        action="store_true",
        help="Skip the current pane ($ZELLIJ_PANE_ID)",
    )
    p_send.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Preview matched panes without sending",
    )
    p_send.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON",
    )
    p_send.add_argument(
        "-s",
        "--session",
        default=argparse.SUPPRESS,
        help="Zellij session name",
    )
    p_send.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to config.toml",
    )

    p_peek = sub.add_parser(
        "peek",
        help="Peek at the trimmed scrollback tail of a pane without switching focus",
    )
    p_peek.add_argument(
        "target",
        nargs="?",
        help="Target pane ID (3 or terminal_3) or title substring",
    )
    p_peek.add_argument(
        "-n",
        "--lines",
        type=int,
        default=15,
        help="Number of trailing lines to show (default: 15)",
    )
    p_peek.add_argument(
        "--full",
        action="store_true",
        help="Capture full scrollback instead of viewport only",
    )
    p_peek.add_argument(
        "--ansi",
        action="store_true",
        help="Preserve ANSI colors and styling",
    )
    p_peek.add_argument("--json", action="store_true", help="Output JSON")
    p_peek.add_argument(
        "--wait",
        action="store_true",
        help="Wait for q or Enter before closing (for floating popup usage)",
    )
    p_peek.add_argument(
        "-s",
        "--session",
        default=argparse.SUPPRESS,
        help="Zellij session name",
    )
    p_peek.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to config.toml",
    )

    p_digest = sub.add_parser(
        "digest",
        help="Show a compact multi-pane tail digest for waiting, ready, and idle panes",
    )
    p_digest.add_argument(
        "--all",
        action="store_true",
        help="Include all non-plugin panes (working, fresh, and untracked)",
    )
    p_digest.add_argument(
        "-n",
        "--lines",
        type=int,
        default=4,
        help="Number of trailing lines per pane (default: 4)",
    )
    p_digest.add_argument(
        "--summarize",
        action="store_true",
        help="Include a concise 1-line summary alongside each pane tail",
    )
    p_digest.add_argument("--json", action="store_true", help="Output JSON")
    p_digest.add_argument(
        "-s",
        "--session",
        default=argparse.SUPPRESS,
        help="Zellij session name",
    )
    p_digest.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        help="Path to config.toml",
    )

    p_completion = sub.add_parser("completion", help="Print shell completion script (zsh)")
    p_completion.add_argument("shell", choices=["zsh"], help="Target shell")

    p_splash = sub.add_parser(
        "splash",
        help="Preview the fullscreen animated ponysay-rust intro splash",
    )
    p_splash.add_argument("--duration", type=float, help="Animation duration in seconds")
    p_splash.add_argument("--static", action="store_true", help="Print final frame once and exit")
    p_splash.add_argument("--no-color", action="store_true", help="Disable ANSI color escapes")
    p_splash.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_setup_zellij = sub.add_parser(
        "setup-zellij",
        help="Configure ~/.config/zellij/config.kdl with mogmux UX defaults and keybinds",
    )
    p_setup_zellij.add_argument(
        "--config-file",
        help="Path to Zellij config.kdl (default: ~/.config/zellij/config.kdl)",
    )
    p_setup_zellij.add_argument(
        "--no-keys",
        action="store_true",
        help="Skip installing Alt+Shift keybindings",
    )
    p_setup_zellij.add_argument(
        "--keep-hover",
        action="store_true",
        help="Keep Zellij default mouse_hover_effects instead of setting false",
    )
    p_setup_zellij.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print planned config block without modifying config.kdl",
    )
    p_setup_zellij.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove the mogmux block from Zellij config.kdl",
    )

    def _add_mouse_at_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--col", type=int, help="0-based terminal column")
        sp.add_argument("--row", type=int, help="0-based terminal row")
        sp.add_argument(
            "--from-cursor",
            action="store_true",
            help="Resolve target cell from current macOS mouse cursor and WezTerm window",
        )
        sp.add_argument("--cols", type=int, help="Terminal viewport columns")
        sp.add_argument("--rows", type=int, help="Terminal viewport rows")
        sp.add_argument("--pane-px", help="Pane pixel dimensions WxH")
        sp.add_argument("--win-px", help="Window pixel dimensions WxH")
        sp.add_argument("--dpi", type=float, help="Display DPI (e.g. 144)")
        sp.add_argument("--tab-bar", help="Whether WezTerm tab bar is visible (0|1)")
        sp.add_argument("--tab-bar-bottom", help="Whether WezTerm tab bar is at bottom (0|1)")
        sp.add_argument("--title", help="Pane title string (used to infer session)")
        sp.add_argument("--pid", type=int, help="Optional window/pane process ID")
        sp.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
        sp.add_argument(
            "--dry-run",
            action="store_true",
            default=argparse.SUPPRESS,
            help="Resolve target pane without applying action",
        )
        sp.add_argument("--json", action="store_true", help="Output JSON")
        sp.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_clear_at = sub.add_parser(
        "clear-at",
        help="Send /clear (or custom command) to the agent pane at cell or cursor position",
    )
    _add_mouse_at_args(p_clear_at)
    p_clear_at.add_argument("--command", default="/clear", help="Command to send (default: /clear)")
    p_clear_at.add_argument(
        "--any",
        action="store_true",
        help="Allow targeting non-agent panes (shells, popups)",
    )
    p_clear_at.add_argument(
        "--no-clear-line",
        action="store_true",
        help="Skip sending Ctrl+U before writing the command",
    )

    p_zoom_at = sub.add_parser(
        "zoom-at",
        help="Focus the Zellij pane at a cell or cursor position and toggle fullscreen zoom",
    )
    _add_mouse_at_args(p_zoom_at)

    p_clone_at = sub.add_parser(
        "clone-at",
        help="Clone the agent pane at a cell or cursor position into a new pane",
    )
    _add_mouse_at_args(p_clone_at)
    p_clone_at.add_argument("--agent", help="Override agent to launch in cloned pane")
    p_clone_at.add_argument("-f", "--floating", action="store_true", help="Open cloned pane floating")
    p_clone_at.add_argument("--no-balance", action="store_true", help="Skip auto-balance")

    p_setup_wezterm = sub.add_parser(
        "setup-wezterm",
        help="Install right-click /clear mouse binding into ~/.wezterm.lua",
    )
    p_setup_wezterm.add_argument(
        "--path",
        help="Path to WezTerm config (default: ~/.wezterm.lua)",
    )
    p_setup_wezterm.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Preview changes without modifying ~/.wezterm.lua",
    )
    p_setup_wezterm.add_argument(
        "--remove",
        action="store_true",
        help="Remove the mogmux right-click block from ~/.wezterm.lua",
    )
    p_setup_wezterm.add_argument(
        "--print",
        action="store_true",
        dest="print_block",
        help="Print the WezTerm Lua snippet and exit",
    )
    p_setup_wezterm.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_mouse = sub.add_parser(
        "mouse",
        help="Manage hover-to-focus and Wispr Flow dictation auto-enter daemon",
    )
    p_mouse.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=[
            "status",
            "start",
            "stop",
            "on",
            "off",
            "hover-on",
            "hover-off",
            "wispr-on",
            "wispr-off",
        ],
        help="Daemon action (default: status)",
    )
    p_mouse.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_mouse.add_argument("--json", action="store_true", help="Output JSON")
    p_mouse.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_preset = sub.add_parser("preset", help="Save, inspect, delete, or run workspace presets")
    p_preset.set_defaults(_preset_parser=p_preset)
    preset_sub = p_preset.add_subparsers(dest="preset_action")

    p_preset_save = preset_sub.add_parser("save", help="Save active tab layout as a preset")
    p_preset_save.add_argument("name", help="Preset name ([A-Za-z0-9_-]+)")
    p_preset_save.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_preset_save.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")
    p_preset_save.add_argument(
        "--dry-run",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Print preset TOML without writing config.toml",
    )

    p_preset_list = preset_sub.add_parser("list", help="List saved workspace presets")
    p_preset_list.add_argument("--json", action="store_true", help="Output JSON")
    p_preset_list.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_preset_show = preset_sub.add_parser("show", help="Show a saved workspace preset")
    p_preset_show.add_argument("name", help="Preset name")
    p_preset_show.add_argument("--json", action="store_true", help="Output JSON")
    p_preset_show.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_preset_delete = preset_sub.add_parser("delete", help="Delete a saved workspace preset")
    p_preset_delete.add_argument("name", help="Preset name")
    p_preset_delete.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_preset_run = preset_sub.add_parser("run", help="Launch a saved workspace preset")
    p_preset_run.add_argument("name", help="Preset name")
    p_preset_run.add_argument(
        "--fresh", action="store_true", default=argparse.SUPPRESS, help="Replace any existing session"
    )
    p_preset_run.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print generated KDL layout and exit"
    )
    p_preset_run.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_preset_run.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_alert = sub.add_parser(
        "alert",
        help="Inspect or test focus-aware sound and spoken alerts",
    )
    p_alert.set_defaults(_alert_parser=p_alert)
    alert_sub = p_alert.add_subparsers(dest="alert_action")

    p_alert_status = alert_sub.add_parser(
        "status",
        help="Show [alerts] configuration, DND state, and resolved sound paths",
    )
    p_alert_status.add_argument("--json", action="store_true", help="Output JSON")
    p_alert_status.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_alert_test = alert_sub.add_parser(
        "test",
        help="Test sound and/or spoken alerts immediately",
    )
    p_alert_test.add_argument(
        "--mode",
        choices=["waiting", "done"],
        default="waiting",
        help="Alert mode to test (default: waiting)",
    )
    p_alert_test.add_argument("--sound", action="store_true", help="Test sound alert")
    p_alert_test.add_argument("--speak", action="store_true", help="Test spoken alert")
    p_alert_test.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_sound = sub.add_parser(
        "sound",
        help="Toggle or test maximalist Atari 2600 SFX mode (on/off)",
    )
    p_sound.set_defaults(_sound_parser=p_sound)
    p_sound.add_argument(
        "sound_action",
        nargs="?",
        choices=["on", "off", "toggle", "status", "test"],
        help="Sound action: on, off, toggle, status, or test",
    )
    p_sound.add_argument("cue", nargs="?", help="Cue name for 'mog sound test [cue]'")
    p_sound.add_argument("--slot", type=int, help="Slot 1-6 for hover cue test")
    p_sound.add_argument("--agent", help="Agent name (agy/claude/codex) for done cue test")
    p_sound.add_argument("--combo", type=int, help="Combo tier 1-4 for ack_combo test")
    p_sound.add_argument("--volume", type=float, help="Override playback volume multiplier")
    p_sound.add_argument("--json", action="store_true", help="Output JSON")
    p_sound.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_blast = sub.add_parser(
        "blast",
        help="Broadcast one prompt simultaneously to filtered or selected panes",
    )
    p_blast.add_argument("-p", "--prompt", help="Prompt text to broadcast")
    p_blast.add_argument("--all", action="store_true", help="Target all open agent panes")
    p_blast.add_argument("--idle", action="store_true", help="Target only idle/done panes")
    p_blast.add_argument("--fresh", action="store_true", help="Target only fresh panes")
    p_blast.add_argument("--agent", help="Filter by agent name (e.g. claude, codex, agy)")
    p_blast.add_argument("--panes", help="Comma-separated target pane IDs or titles")
    p_blast.add_argument("--exclude", help="Comma-separated pane IDs to exclude")
    p_blast.add_argument("--no-enter", action="store_true", help="Write without pressing Enter")
    p_blast.add_argument(
        "--stagger-ms",
        type=float,
        default=100,
        help="Delay in milliseconds between pane sends (default: 100)",
    )
    p_blast.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Preview targets without sending")
    p_blast.add_argument("--json", action="store_true", help="Output JSON")
    p_blast.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_blast.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_diff = sub.add_parser(
        "diff",
        help="Floating worktree diff & ship overlay",
    )
    p_diff.add_argument("--dirty-only", action="store_true", help="Show only dirty repos")
    p_diff.add_argument("--plain", action="store_true", help="Print plain snapshot without TUI")
    p_diff.add_argument("--once", action="store_true", help="Print one snapshot and exit")
    p_diff.add_argument("--interval", type=float, default=2.0, help="Refresh interval seconds")
    p_diff.add_argument("-p", "--pane", help="Filter by pane ID, title, or branch")
    p_diff.add_argument("--json", action="store_true", help="Output JSON")
    p_diff.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_diff.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_relay = sub.add_parser(
        "relay",
        help="Relay output (and optional git diff) from one pane to another",
    )
    configure_relay_parser(p_relay)

    p_context = sub.add_parser(
        "context",
        help="Show per-pane context-window fill percentage, tokens, and idle heat aging",
    )
    p_context.add_argument("-p", "--pane", help="Filter by pane ID or title")
    p_context.add_argument("--agent", help="Filter by agent name")
    p_context.add_argument("--json", action="store_true", help="Output JSON")
    p_context.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_context.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_template = sub.add_parser(
        "template",
        help="Save, load, list, inspect, or delete multi-repo workspace blueprints",
    )
    p_template.set_defaults(_template_parser=p_template)
    tpl_sub = p_template.add_subparsers(dest="template_action")

    def _add_tpl_common(sp: argparse.ArgumentParser, *, need_name: bool = True) -> None:
        if need_name:
            sp.add_argument("name", help="Template blueprint name")
        sp.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
        sp.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Preview without applying")
        sp.add_argument("--json", action="store_true", help="Output JSON")
        sp.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_tpl_save = tpl_sub.add_parser("save", help="Save active grid as a template blueprint")
    _add_tpl_common(p_tpl_save)

    p_tpl_load = tpl_sub.add_parser("load", help="Launch a saved template blueprint")
    _add_tpl_common(p_tpl_load)
    p_tpl_load.add_argument("--fresh", action="store_true", default=argparse.SUPPRESS, help="Replace existing session")
    p_tpl_load.add_argument("-N", "--new", action="store_true", default=argparse.SUPPRESS, help="Launch new independent session")
    p_tpl_load.add_argument("--no-splash", action="store_true", default=argparse.SUPPRESS, help="Skip intro splash")

    p_tpl_run = tpl_sub.add_parser("run", help="Alias for 'template load'")
    _add_tpl_common(p_tpl_run)
    p_tpl_run.add_argument("--fresh", action="store_true", default=argparse.SUPPRESS, help="Replace existing session")
    p_tpl_run.add_argument("-N", "--new", action="store_true", default=argparse.SUPPRESS, help="Launch new independent session")
    p_tpl_run.add_argument("--no-splash", action="store_true", default=argparse.SUPPRESS, help="Skip intro splash")

    p_tpl_list = tpl_sub.add_parser("list", help="List saved template blueprints")
    _add_tpl_common(p_tpl_list, need_name=False)

    p_tpl_show = tpl_sub.add_parser("show", help="Show a saved template blueprint")
    _add_tpl_common(p_tpl_show)

    p_tpl_del = tpl_sub.add_parser("delete", help="Delete a saved template blueprint")
    _add_tpl_common(p_tpl_del)

    p_queue = sub.add_parser(
        "queue",
        help="Auto-pilot per-pane prompt queue (fires when pane settles to idle/done)",
    )
    p_queue.set_defaults(_queue_parser=p_queue)
    q_sub = p_queue.add_subparsers(dest="queue_action")

    p_q_add = q_sub.add_parser("add", help="Queue a follow-up prompt onto a pane")
    p_q_add.add_argument("target", help="Pane ID or title substring")
    p_q_add.add_argument("prompt", nargs="+", help="Follow-up prompt text")
    p_q_add.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_q_add.add_argument("--json", action="store_true", help="Output JSON")
    p_q_add.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_q_list = q_sub.add_parser("list", help="List queued prompts")
    p_q_list.add_argument("target", nargs="?", help="Optional pane ID or title")
    p_q_list.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_q_list.add_argument("--json", action="store_true", help="Output JSON")
    p_q_list.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_q_clear = q_sub.add_parser("clear", help="Clear queued prompts")
    p_q_clear.add_argument("target", nargs="?", help="Optional pane ID or title")
    p_q_clear.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_q_clear.add_argument("--json", action="store_true", help="Output JSON")
    p_q_clear.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    for q_act, q_help in (
        ("pause", "Pause auto-dispatch for a pane queue"),
        ("resume", "Resume auto-dispatch for a pane queue"),
        ("next", "Dispatch next queued prompt immediately"),
    ):
        p_q_act = q_sub.add_parser(q_act, help=q_help)
        p_q_act.add_argument("target", help="Pane ID or title substring")
        p_q_act.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
        p_q_act.add_argument("--json", action="store_true", help="Output JSON")
        p_q_act.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_redact = sub.add_parser(
        "redact",
        help="Toggle livestream privacy mode (masks repo/branch/tokens/secrets)",
    )
    p_redact.add_argument(
        "action",
        nargs="?",
        choices=["on", "off", "toggle", "status"],
        default="status",
        help="Privacy mode action (default: status)",
    )
    p_redact.add_argument("--global", dest="global_scope", action="store_true", help="Apply globally across sessions")
    p_redact.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_redact.add_argument("--json", action="store_true", help="Output JSON")
    p_redact.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_save = sub.add_parser(
        "save",
        help="Capture a recovery checkpoint snapshot of the live grid",
    )
    p_save.add_argument("--list", action="store_true", help="List saved snapshots")
    p_save.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Preview without saving")
    p_save.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_save.add_argument("--json", action="store_true", help="Output JSON")
    p_save.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_restore = sub.add_parser(
        "restore",
        help="Rehydrate the grid from the latest (or named) snapshot checkpoint",
    )
    p_restore.add_argument("snapshot", nargs="?", default="latest", help="Snapshot ID or 'latest'")
    p_restore.add_argument("--list", action="store_true", help="List available snapshots")
    p_restore.add_argument("--resume", action="store_true", default=argparse.SUPPRESS, help="Resume saved Claude/Codex sessions (default)")
    p_restore.add_argument("--no-resume", action="store_true", help="Open fresh panes in saved CWDs without resuming")
    p_restore.add_argument("--fresh", action="store_true", default=argparse.SUPPRESS, help="Replace existing live session")
    p_restore.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Print generated restore KDL without launching")
    p_restore.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Zellij session name")
    p_restore.add_argument("--json", action="store_true", help="Output JSON")
    p_restore.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_harnesses = sub.add_parser(
        "harnesses",
        help="List supported AI coding harnesses, install paths, and watcher modes",
    )
    p_harnesses.add_argument("--json", action="store_true", help="Output JSON")
    p_harnesses.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_race = sub.add_parser(
        "race",
        help="Parallel multi-agent worktree race, judge benchmarks, and winner merge",
    )
    configure_race_parser(p_race)

    p_setup_terminal = sub.add_parser(
        "setup-terminal",
        help="Configure terminal emulator (WezTerm, Ghostty, Kitty, iTerm2) for mogmux",
    )
    p_setup_terminal.add_argument(
        "--terminal",
        default="auto",
        help="Target terminal emulator (auto, wezterm, ghostty, kitty, iterm2)",
    )
    p_setup_terminal.add_argument("--config", default=argparse.SUPPRESS, help="Path to terminal config file")
    p_setup_terminal.add_argument("--path", default=argparse.SUPPRESS, help="Explicit terminal config path")
    p_setup_terminal.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS, help="Preview without writing")
    p_setup_terminal.add_argument("--check", action="store_true", help="Check terminal config without editing")
    p_setup_terminal.add_argument("--json", action="store_true", help="Output JSON")

    p_onboard = sub.add_parser(
        "onboard",
        help="Interactive setup wizard and agent-assisted self-healing check",
    )
    configure_onboard_parser(p_onboard)

    p_serve = sub.add_parser(
        "serve",
        help="Start localhost/Tailscale companion web cockpit server",
    )
    configure_serve_parser(p_serve)

    p_ctx_inject = sub.add_parser(
        "context-inject",
        help="Inspect or toggle automatic zero-bloat mogmux agent context injection",
    )
    p_ctx_inject.add_argument(
        "context_action",
        nargs="?",
        choices=["status", "on", "off"],
        default="status",
        help="Action (default: status)",
    )
    p_ctx_inject.add_argument("--skill", action="store_true", help="Install managed ~/.agents/skills/mogmux/SKILL.md")
    p_ctx_inject.add_argument("--uninstall-skill", action="store_true", help="Remove managed mogmux SKILL.md")
    p_ctx_inject.add_argument("--force", action="store_true", help="Overwrite unmanaged skill file when installing")
    p_ctx_inject.add_argument("--json", action="store_true", help="Output JSON")
    p_ctx_inject.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_help = sub.add_parser(
        "help",
        help="Show CLI help or compact LLM cheat sheet (`mog help --agent`)",
    )
    p_help.add_argument("topic", nargs="?", help="Optional subcommand name")
    p_help.add_argument("--agent", action="store_true", help="Print compact grouped cheat sheet for AI agents")
    p_help.add_argument("--json", action="store_true", help="Output JSON (with --agent)")
    p_help.add_argument("-s", "--session", default=argparse.SUPPRESS, help="Session hint")
    p_help.add_argument("--pane", help="Pane ID hint")

    p_scores = sub.add_parser(
        "scores",
        help="Retro arcade high-score cabinet and leaderboard",
    )
    configure_scores_parser(p_scores)

    p_pet = sub.add_parser(
        "pet",
        help="Toggle click-through Synthworld pixel mascot running across your panes",
    )
    configure_pet_parser(p_pet)

    p_vibe = sub.add_parser(
        "vibe",
        help="Ambient Synthworld modular synth loop daemon (swells on 4+ busy panes)",
    )
    configure_vibe_parser(p_vibe)

    p_konami = sub.add_parser(
        "konami",
        help="Trigger the Synthworld neon wireframe tunnel Easter egg",
    )
    p_konami.add_argument("--duration", type=float, default=None, help="Tunnel duration in seconds")
    p_konami.add_argument("--static", action="store_true", help="Print single frame and exit")
    p_konami.add_argument("--no-color", action="store_true", help="Disable ANSI color escapes")
    p_konami.add_argument("--config", default=argparse.SUPPRESS, help="Path to config.toml")

    p_cart = sub.add_parser(
        "cart",
        help="Generate a shareable Atari Cartridge PNG / ANSI flex card",
    )
    configure_cart_parser(p_cart)

    p_hook = sub.add_parser("hook", help=argparse.SUPPRESS)
    p_hook.add_argument("agent", choices=["agy", "claude", "codex"])
    p_hook.add_argument("event", nargs="?")
    p_hook.add_argument("--config")

    p_pane = sub.add_parser("_pane", help=argparse.SUPPRESS)
    p_pane.add_argument("--agent", required=True)
    p_pane.add_argument("--slot", type=int, default=1)
    p_pane.add_argument("--cwd")
    p_pane.add_argument("--frame-style")
    p_pane.add_argument("--config")
    p_pane.add_argument("--no-agent-context", action="store_true", default=argparse.SUPPRESS)

    p_pane_start = sub.add_parser("_pane-start", help=argparse.SUPPRESS)
    p_pane_start.add_argument("agent")
    p_pane_start.add_argument("--cwd")
    p_pane_start.add_argument("--config")

    p_pane_exit = sub.add_parser("_pane-exit", help=argparse.SUPPRESS)
    p_pane_exit.add_argument("--config")

    p_worker = sub.add_parser("_worker", help=argparse.SUPPRESS)
    p_worker.add_argument("session")
    p_worker.add_argument("pane_id")
    p_worker.add_argument("--config")

    p_flash = sub.add_parser("_flash", help=argparse.SUPPRESS)
    p_flash.add_argument("session")
    p_flash.add_argument("pane_id")
    p_flash.add_argument("token")
    p_flash.add_argument("--mode", choices=["waiting", "done"], default="waiting")
    p_flash.add_argument("--config")

    p_watch = sub.add_parser("_watch", help=argparse.SUPPRESS)
    p_watch.add_argument("session")
    p_watch.add_argument("--config")

    p_hidden_mouse = sub.add_parser("_mouse", help=argparse.SUPPRESS)
    p_hidden_mouse.add_argument("session")
    p_hidden_mouse.add_argument("--config")

    p_hidden_pet = sub.add_parser("_pet", help=argparse.SUPPRESS)
    configure_hidden_pet_parser(p_hidden_pet)

    p_hidden_vibe = sub.add_parser("_vibe", help=argparse.SUPPRESS)
    configure_hidden_vibe_parser(p_hidden_vibe)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    cmd = args.subcommand

    if cmd in (None, "launch"):
        return _cmd_launch(args)
    if cmd == "init":
        return _cmd_init(args)
    if cmd == "install":
        return _cmd_install(args)
    if cmd == "uninstall":
        return _cmd_uninstall(args)
    if cmd == "status":
        return _cmd_status(args)
    if cmd == "top":
        return cmd_top(args)
    if cmd == "inbox":
        return cmd_inbox(args)
    if cmd == "balance":
        return _cmd_balance(args)
    if cmd == "add":
        return cmd_add(args, mogmux_bin=_resolve_mogmux_bin(), balance_fn=_cmd_balance)
    if cmd in ("wt", "worktree"):
        return cmd_wt(args, mogmux_bin=_resolve_mogmux_bin(), balance_fn=_cmd_balance)
    if cmd == "clone":
        return cmd_clone(args, mogmux_bin=_resolve_mogmux_bin(), balance_fn=_cmd_balance)
    if cmd == "swap":
        return cmd_swap(args, mogmux_bin=_resolve_mogmux_bin())
    if cmd == "close":
        return cmd_close(args, balance_fn=_cmd_balance)
    if cmd == "refresh":
        return _cmd_refresh(args)
    if cmd == "next":
        return cmd_next(args)
    if cmd == "focus":
        return cmd_focus(args)
    if cmd == "zoom":
        return cmd_zoom(args)
    if cmd in ("rename", "pin", "unpin"):
        return cmd_rename(args)
    if cmd == "doctor":
        return cmd_doctor(args, mogmux_bin=_resolve_mogmux_bin())
    if cmd == "history":
        return cmd_history(args)
    if cmd == "send":
        return cmd_send(args)
    if cmd == "peek":
        return cmd_peek(args)
    if cmd == "digest":
        return cmd_digest(args)
    if cmd == "completion":
        sys.stdout.write(render_completion(args.shell))
        return 0
    if cmd == "splash":
        return cmd_splash(args)
    if cmd == "setup-zellij":
        return cmd_setup_zellij(args, mogmux_bin=_resolve_mogmux_bin())
    if cmd == "clear-at":
        return cmd_clear_at(args)
    if cmd == "zoom-at":
        return cmd_zoom_at(args)
    if cmd == "clone-at":
        return cmd_clone_at(args, mogmux_bin=_resolve_mogmux_bin(), balance_fn=_cmd_balance)
    if cmd == "setup-wezterm":
        return cmd_setup_wezterm(args)
    if cmd == "mouse":
        return cmd_mouse(args)
    if cmd == "preset":
        return cmd_preset(args, launch_fn=_cmd_launch)
    if cmd == "alert":
        return cmd_alert(args)
    if cmd == "sound":
        return cmd_sound(args)
    if cmd == "blast":
        return cmd_blast(args)
    if cmd == "diff":
        return cmd_diff(args)
    if cmd == "relay":
        return cmd_relay(args)
    if cmd == "context":
        return cmd_context(args)
    if cmd == "template":
        return cmd_template(args)
    if cmd == "queue":
        return cmd_queue(args)
    if cmd == "redact":
        return cmd_redact(args)
    if cmd == "save":
        return cmd_save(args)
    if cmd == "restore":
        return cmd_restore(args, script_bin=_resolve_mogmux_bin())
    if cmd == "harnesses":
        return cmd_harnesses(args)
    if cmd == "race":
        return cmd_race(args)
    if cmd == "setup-terminal":
        return cmd_setup_terminal(args)
    if cmd == "onboard":
        return cmd_onboard(args, mogmux_bin=_resolve_mogmux_bin())
    if cmd == "serve":
        return cmd_serve(args)
    if cmd == "context-inject":
        return cmd_context_inject(args)
    if cmd == "help":
        if getattr(args, "agent", False):
            return cmd_help_agent(args)
        topic = getattr(args, "topic", None)
        if topic:
            try:
                parser.parse_args([str(topic), "--help"])
            except SystemExit as exc:
                return int(exc.code or 0)
        parser.print_help()
        return 0
    if cmd == "scores":
        return cmd_scores(args)
    if cmd == "pet":
        return cmd_pet(args)
    if cmd == "vibe":
        return cmd_vibe(args, mogmux_bin=_resolve_mogmux_bin())
    if cmd == "konami":
        return cmd_konami(args)
    if cmd == "cart":
        return cmd_cart(args)
    if cmd == "hook":
        return handle_hook(args.agent, args.event, config_override=args.config)
    if cmd == "_pane":
        return _cmd_pane(args)
    if cmd == "_pane-start":
        return _cmd_pane_start(args)
    if cmd == "_pane-exit":
        return _cmd_pane_exit(args)
    if cmd == "_worker":
        run_worker(args.session, args.pane_id, config_override=args.config)
        return 0
    if cmd == "_flash":
        run_flasher(
            args.session,
            args.pane_id,
            args.token,
            mode=args.mode,
            config_override=args.config,
        )
        return 0
    if cmd == "_watch":
        run_agy_watcher(args.session, config_override=args.config)
        return 0
    if cmd == "_mouse":
        return cmd__mouse(args)
    if cmd == "_pet":
        return cmd__pet(args)
    if cmd == "_vibe":
        return cmd__vibe(args)
    parser.print_help()
    return 2
