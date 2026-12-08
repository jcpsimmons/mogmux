"""CLI entry point for mogmux."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from mogmux import __version__
from mogmux.config import (
    DEFAULT_CONFIG_TOML,
    config_path,
    get_agent_config,
    load_config,
    parse_agents_spec,
)
from mogmux.hooks import (
    handle_hook,
    install_agy_hooks,
    install_claude_hooks,
    uninstall_agy_hooks,
    uninstall_claude_hooks,
)
from mogmux.layout import generate_layout_kdl
from mogmux.state import delete_pane_state, list_pane_states, save_pane_state, state_dir
from mogmux.summarizer import run_worker
from mogmux.zellij import (
    apply_pane_appearance,
    check_zellij,
    delete_session,
    list_panes,
    list_sessions,
    rename_pane,
    set_pane_color,
    set_pane_frame_style,
)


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
    targets = [args.only] if args.only else ["agy", "claude"]
    if "claude" in targets:
        p = install_claude_hooks(mogmux_bin)
        print(f"Installed Claude Code hooks -> {p}")
    if "agy" in targets:
        p = install_agy_hooks(mogmux_bin)
        print(f"Installed Antigravity CLI hooks -> {p}")
    return 0


def _cmd_uninstall(args: argparse.Namespace) -> int:
    targets = [args.only] if args.only else ["agy", "claude"]
    if "claude" in targets:
        p = uninstall_claude_hooks()
        if p:
            print(f"Removed mogmux hooks from {p}")
    if "agy" in targets:
        p = uninstall_agy_hooks()
        if p:
            print(f"Removed mogmux hooks from {p}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    session = args.session or os.environ.get("ZELLIJ_SESSION_NAME") or cfg["grid"]["session"]
    panes = list_panes(session)
    states = {str(s.get("pane_id")): s for s in list_pane_states(session)}

    rows: list[dict[str, Any]] = []
    if panes:
        for p in panes:
            if p.get("is_plugin"):
                continue
            pid = str(p.get("id", ""))
            st = states.get(pid) or states.get(f"terminal_{pid}") or {}
            rows.append(
                {
                    "pane_id": pid,
                    "agent": st.get("agent", "-"),
                    "status": st.get("status", "-"),
                    "title": st.get("title") or p.get("title", ""),
                    "cwd": st.get("cwd", ""),
                }
            )
    else:
        for pid, st in sorted(states.items()):
            rows.append(
                {
                    "pane_id": pid,
                    "agent": st.get("agent", "-"),
                    "status": st.get("status", "-"),
                    "title": st.get("title", ""),
                    "cwd": st.get("cwd", ""),
                }
            )

    if args.json:
        print(json.dumps({"session": session, "panes": rows}, indent=2))
        return 0

    if not rows:
        print(f"No panes found for session {session!r}.")
        return 0

    print(f"Session: {session}")
    print(f"{'PANE':<12} {'AGENT':<8} {'STATUS':<9} {'TITLE':<26} {'CWD'}")
    for r in rows:
        print(
            f"{r['pane_id']:<12} {r['agent']:<8} {r['status']:<9} "
            f"{str(r['title'])[:25]:<26} {r['cwd']}"
        )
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
        label = str(agent_cfg.get("label") or agent_name)
        initial_title = f"{label} · {args.slot}"
        save_pane_state(
            session,
            pane_id,
            {
                "pane_id": pane_id,
                "session": session,
                "agent": agent_name,
                "session_id": "",
                "title": initial_title,
                "title_source": "default",
                "status": "idle",
                "cwd": cwd,
                "history": [],
                "updated": time.time(),
            },
        )
        apply_pane_appearance(cfg, session, pane_id, agent_name, "idle", initial_title)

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
        os.chdir(cwd)
        try:
            rc = subprocess.call(cmd_list)
        except KeyboardInterrupt:
            rc = 130

    if pane_id:
        set_pane_color(session, pane_id, reset=True)
        delete_pane_state(session, pane_id)

    if cfg.get("grid", {}).get("shell_on_exit", True):
        shell = os.environ.get("SHELL") or "/bin/zsh"
        if pane_id:
            rename_pane(session, pane_id, os.path.basename(shell))
        os.execvp(shell, [shell])
    return rc


def _cmd_launch(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.agents:
        cfg["grid"]["rows"] = parse_agents_spec(args.agents, cols=args.cols)
    elif args.cols:
        flat = [a for row in cfg["grid"]["rows"] for a in row]
        cfg["grid"]["rows"] = [
            flat[i : i + args.cols] for i in range(0, len(flat), args.cols)
        ]
    if args.no_tint:
        cfg["grid"]["pane_tint"] = False

    session = args.session or cfg["grid"]["session"]
    mogmux_bin = _resolve_mogmux_bin()
    slot_cwds = args.slot_cwd or None
    kdl = generate_layout_kdl(cfg, mogmux_bin=mogmux_bin, cwd=args.cwd, slot_cwds=slot_cwds)

    if args.dry_run:
        sys.stdout.write(kdl)
        return 0

    zellij_bin, _ = check_zellij()

    existing = dict(list_sessions())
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
            os.execvp(zellij_bin, [zellij_bin, "attach", session])

    layout_dir = state_dir() / "layouts"
    layout_dir.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c for c in session if c.isalnum() or c in "-_.") or "mogmux"
    layout_path = layout_dir / f"{safe_name}.kdl"
    layout_path.write_text(kdl, encoding="utf-8")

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
    parser.add_argument("--fresh", action="store_true", help="Replace any existing session")
    parser.add_argument("--dry-run", action="store_true", help="Print generated KDL layout and exit")
    parser.add_argument("--no-tint", action="store_true", help="Disable pane background tinting")
    parser.add_argument("--config", help="Path to config.toml")

    sub = parser.add_subparsers(dest="subcommand")

    p_launch = sub.add_parser("launch", help="Launch or attach to the Zellij grid")
    p_launch.add_argument("-s", "--session")
    p_launch.add_argument("--agents")
    p_launch.add_argument("--cols", type=int)
    p_launch.add_argument("-C", "--cwd")
    p_launch.add_argument("--slot-cwd", action="append")
    p_launch.add_argument("--fresh", action="store_true")
    p_launch.add_argument("--dry-run", action="store_true")
    p_launch.add_argument("--no-tint", action="store_true")
    p_launch.add_argument("--config")

    p_init = sub.add_parser("init", help="Write default ~/.config/mogmux/config.toml")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config.toml")
    p_init.add_argument("--config", help="Target config path")

    p_install = sub.add_parser("install", help="Install agent hooks for agy and claude")
    p_install.add_argument("--only", choices=["agy", "claude"])

    p_uninstall = sub.add_parser("uninstall", help="Remove mogmux hooks")
    p_uninstall.add_argument("--only", choices=["agy", "claude"])

    p_status = sub.add_parser("status", help="Show active grid panes and task titles")
    p_status.add_argument("-s", "--session")
    p_status.add_argument("--json", action="store_true")
    p_status.add_argument("--config")

    p_hook = sub.add_parser("hook", help=argparse.SUPPRESS)
    p_hook.add_argument("agent", choices=["agy", "claude"])
    p_hook.add_argument("event", nargs="?")
    p_hook.add_argument("--config")

    p_pane = sub.add_parser("_pane", help=argparse.SUPPRESS)
    p_pane.add_argument("--agent", required=True)
    p_pane.add_argument("--slot", type=int, default=1)
    p_pane.add_argument("--cwd")
    p_pane.add_argument("--frame-style")
    p_pane.add_argument("--config")

    p_worker = sub.add_parser("_worker", help=argparse.SUPPRESS)
    p_worker.add_argument("session")
    p_worker.add_argument("pane_id")
    p_worker.add_argument("--config")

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
    if cmd == "hook":
        return handle_hook(args.agent, args.event, config_override=args.config)
    if cmd == "_pane":
        return _cmd_pane(args)
    if cmd == "_worker":
        run_worker(args.session, args.pane_id, config_override=args.config)
        return 0
    parser.print_help()
    return 2
