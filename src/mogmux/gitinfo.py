"""Per-pane Git branch, dirty, ahead/behind, and worktree detection."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

_GIT_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}
_MAX_CACHE_ENTRIES = 256


def clear_git_cache() -> None:
    """Clear the module-level git status TTL cache."""
    _GIT_CACHE.clear()


def _normalize_cwd(cwd: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(cwd.strip())))


def _is_git_worktree(cwd: str) -> bool:
    """Return True when ``cwd`` resides inside a linked git worktree."""
    try:
        raw_path = Path(cwd).expanduser()
        if not raw_path.is_absolute():
            raw_path = Path(os.path.abspath(raw_path))
        candidates = [raw_path]
        resolved = raw_path.resolve()
        if resolved != raw_path:
            candidates.append(resolved)

        for base in candidates:
            for directory in (base, *base.parents):
                dot_git = directory / ".git"
                if dot_git.is_file():
                    try:
                        text = dot_git.read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        return True
                    if text.startswith("gitdir:"):
                        raw_target = text[len("gitdir:") :].strip()
                        target = Path(raw_target)
                        if not target.is_absolute():
                            target = (directory / target).resolve()
                        # Submodules also use a .git file pointing under .git/modules/<name>,
                        # whereas linked worktrees have a commondir file in their gitdir.
                        if "modules" in target.parts and not (target / "commondir").is_file():
                            return False
                    return True
                if dot_git.is_dir():
                    return False
    except OSError:
        return False
    return False


def _parse_porcelain_v2(output: str, *, is_worktree: bool) -> dict[str, Any] | None:
    """Parse ``git status --porcelain=v2 --branch`` output into a status dict."""
    branch_oid = ""
    branch_head = ""
    ahead = 0
    behind = 0
    dirty_count = 0

    for line in output.splitlines():
        if line.startswith("# branch.oid "):
            branch_oid = line[len("# branch.oid ") :].strip()
        elif line.startswith("# branch.head "):
            branch_head = line[len("# branch.head ") :].strip()
        elif line.startswith("# branch.ab "):
            ab_parts = line[len("# branch.ab ") :].split()
            if len(ab_parts) >= 2:
                try:
                    ahead = abs(int(ab_parts[0]))
                    behind = abs(int(ab_parts[1]))
                except ValueError:
                    pass
        elif line.startswith(("1 ", "2 ", "u ", "? ")):
            dirty_count += 1

    if not branch_head:
        return None

    if branch_head == "(detached)":
        if branch_oid and branch_oid != "(initial)":
            branch = f"detached@{branch_oid[:7]}"
        else:
            branch = "detached"
    else:
        branch = branch_head

    return {
        "branch": branch,
        "dirty": dirty_count > 0,
        "dirty_count": dirty_count,
        "ahead": ahead,
        "behind": behind,
        "is_worktree": is_worktree,
    }


def _prune_cache(target_cache: dict[str, Any], now: float, ttl: float) -> None:
    if len(target_cache) <= _MAX_CACHE_ENTRIES:
        return
    expired = [
        key
        for key, entry in target_cache.items()
        if not isinstance(entry, tuple)
        or len(entry) != 2
        or (now - entry[0]) >= ttl
    ]
    for key in expired:
        target_cache.pop(key, None)
    if len(target_cache) > _MAX_CACHE_ENTRIES:
        target_cache.clear()


def get_git_info(
    cwd: str,
    *,
    timeout: float = 0.5,
    ttl: float = 2.0,
    cache: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return git branch/dirty/ahead/behind/worktree info for ``cwd`` or ``None``.

    Uses an in-process TTL cache keyed by normalized ``cwd`` to avoid duplicate
    subprocesses within a render pass or rapid refresh ticks.
    """
    if not cwd or not isinstance(cwd, str) or not cwd.strip():
        return None

    norm_cwd = _normalize_cwd(cwd)
    target_cache = _GIT_CACHE if cache is None else cache
    now = time.monotonic()

    if ttl > 0 and norm_cwd in target_cache:
        entry = target_cache[norm_cwd]
        if isinstance(entry, tuple) and len(entry) == 2:
            cached_at, cached_val = entry
            if (now - cached_at) < ttl:
                return dict(cached_val) if isinstance(cached_val, dict) else None

    try:
        res = subprocess.run(
            ["git", "-C", norm_cwd, "status", "--porcelain=v2", "--branch"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        if ttl > 0:
            _prune_cache(target_cache, now, ttl)
            target_cache[norm_cwd] = (time.monotonic(), None)
        return None

    if res.returncode != 0:
        if ttl > 0:
            _prune_cache(target_cache, now, ttl)
            target_cache[norm_cwd] = (time.monotonic(), None)
        return None

    is_worktree = _is_git_worktree(norm_cwd)
    info = _parse_porcelain_v2(res.stdout or "", is_worktree=is_worktree)

    if ttl > 0:
        _prune_cache(target_cache, now, ttl)
        target_cache[norm_cwd] = (
            time.monotonic(),
            dict(info) if info is not None else None,
        )

    return info


def format_git_badge(info: dict[str, Any] | None) -> str:
    """Format a compact git badge: ``<branch>[*][ ↑N][ ↓N]``."""
    if not isinstance(info, dict):
        return ""
    branch = str(info.get("branch") or "").strip()
    if not branch:
        return ""

    badge = branch
    if info.get("dirty"):
        badge += "*"
    try:
        ahead = int(info.get("ahead") or 0)
    except (TypeError, ValueError):
        ahead = 0
    try:
        behind = int(info.get("behind") or 0)
    except (TypeError, ValueError):
        behind = 0

    if ahead > 0:
        badge += f" ↑{ahead}"
    if behind > 0:
        badge += f" ↓{behind}"
    return badge


def _resolve_show_mode(cfg: dict[str, Any]) -> str:
    raw = cfg.get("grid", {}).get("show_git_branch", "worktree")
    if raw is False:
        return "off"
    if raw is None:
        return "worktree"
    mode = str(raw).strip().lower()
    if not mode:
        return "worktree"
    if mode in ("off", "false", "0", "no", "none"):
        return "off"
    if mode in ("worktree", "always"):
        return mode
    return "worktree"


def pane_title_with_git(cfg: dict[str, Any], task_title: str, cwd: str) -> str:
    """Append ``[badge]`` to ``task_title`` per ``cfg['grid']['show_git_branch']``."""
    mode = _resolve_show_mode(cfg)
    if mode == "off" or not cwd or not cwd.strip():
        return task_title

    info = get_git_info(cwd)
    if not info:
        return task_title
    if mode == "worktree" and not info.get("is_worktree"):
        return task_title

    badge = format_git_badge(info)
    if not badge:
        return task_title

    bracketed = f"[{badge}]"
    if bracketed in task_title:
        return task_title
    cleaned = task_title.rstrip()
    if not cleaned:
        return bracketed
    return f"{cleaned} {bracketed}"
