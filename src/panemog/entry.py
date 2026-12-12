"""Process entry point for `mog` / `python -m panemog`.

Agent CLIs run `mog hook ...` on every lifecycle event, so hot background entry
points are dispatched here before `panemog.cli` (and every command module it
pulls in) is imported.
"""

from __future__ import annotations

import argparse
import sys


def fast_path(argv: list[str]) -> int | None:
    """Dispatch hot background entry points without building the full parser.

    Agent CLIs invoke `mog hook ...` on every lifecycle event, so this path only
    imports what the hook needs. Returns None when argv is not a fast-path call.
    """
    if not argv or argv[0] not in ("hook", "_worker", "_flash", "_watch"):
        return None
    if any(a in ("-h", "--help") for a in argv[1:]):
        return None
    p = argparse.ArgumentParser(prog=f"mog {argv[0]}", add_help=False)
    p.add_argument("--config")
    cmd = argv[0]
    if cmd == "hook":
        p.add_argument("agent", choices=["agy", "claude", "codex"])
        p.add_argument("event", nargs="?")
    elif cmd == "_worker":
        p.add_argument("session")
        p.add_argument("pane_id")
    elif cmd == "_flash":
        p.add_argument("session")
        p.add_argument("pane_id")
        p.add_argument("token")
        p.add_argument("--mode", choices=["waiting", "done"], default="waiting")
    else:
        p.add_argument("session")
    args = p.parse_args(argv[1:])
    if cmd == "hook":
        from panemog.hooks import handle_hook

        return handle_hook(args.agent, args.event, config_override=args.config)
    if cmd == "_worker":
        from panemog.summarizer import run_worker

        run_worker(args.session, args.pane_id, config_override=args.config)
        return 0
    if cmd == "_flash":
        from panemog.flasher import run_flasher

        run_flasher(args.session, args.pane_id, args.token, mode=args.mode, config_override=args.config)
        return 0
    from panemog.watcher import run_agy_watcher

    run_agy_watcher(args.session, config_override=args.config)
    return 0


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    fast = fast_path(raw)
    if fast is not None:
        return fast
    from panemog.cli import main as cli_main

    return cli_main(raw)
