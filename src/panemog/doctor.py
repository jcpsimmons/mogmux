"""Diagnostic health checks (`mog doctor`) and remediation helpers."""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

from panemog import codex_hooks, hooks
from panemog.config import DEFAULT_CONFIG, config_path, load_config
from panemog.mouse_daemon import ensure_mouse_daemon, mouse_daemon_status
from panemog.state import (
    list_pane_states,
    list_stale_pane_states,
    prune_stale_pane_states,
)
from panemog.summarizer import _find_claude_bin
from panemog.splash import check_ponysay_bundle
from panemog.watcher import ensure_agy_watcher, is_watcher_running
from panemog.zellij import check_zellij, extract_live_pane_ids, list_panes

_PROVIDER_ENV_VARS: dict[str, str] = {
    "openrouter": "OPENROUTER_API_KEY",
    "ai_gateway": "AI_GATEWAY_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

_EXPECTED_AGY_EVENTS = (*hooks.AGY_HOOK_EVENTS, "PreToolUse", "PostToolUse")


def _zsh_completion_paths() -> tuple[Path, ...]:
    return (
        Path("/opt/homebrew/share/zsh/site-functions/_mog"),
        Path("/usr/local/share/zsh/site-functions/_mog"),
        Path.home() / ".zsh" / "completions" / "_mog",
    )


def _check_zellij() -> dict[str, Any]:
    try:
        binary, version = check_zellij()
    except Exception as exc:
        return {"name": "zellij", "status": "fail", "detail": str(exc)}
    detail = f"{version} ({binary})" if version else binary
    return {"name": "zellij", "status": "ok", "detail": detail}


def _check_ponysay() -> dict[str, Any]:
    try:
        _source, detail = check_ponysay_bundle()
    except Exception as exc:
        return {"name": "ponysay", "status": "fail", "detail": str(exc)}
    return {"name": "ponysay", "status": "ok", "detail": detail}


def _check_config(config_override: str | None = None) -> dict[str, Any]:
    path = config_path(config_override)
    if not path.exists():
        return {
            "name": "config",
            "status": "ok",
            "detail": f"Using built-in defaults ({path} not present)",
        }
    if not path.is_file():
        return {
            "name": "config",
            "status": "fail",
            "detail": f"Config path is not a file: {path}",
        }
    try:
        with path.open("rb") as f:
            parsed = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        return {
            "name": "config",
            "status": "fail",
            "detail": f"Invalid TOML in {path}: {exc}",
        }
    if not isinstance(parsed, dict):
        return {
            "name": "config",
            "status": "fail",
            "detail": f"Config root must be a TOML table in {path}",
        }
    return {
        "name": "config",
        "status": "ok",
        "detail": f"Valid TOML at {path}",
    }


def _load_json_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Read a JSON file expecting a dict root. Returns ``(data, error_detail)``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"Invalid JSON in {path}: {exc}"
    if not isinstance(data, dict):
        return None, f"Unexpected JSON root in {path}"
    return data, None


def _check_claude_hooks() -> dict[str, Any]:
    settings_path = hooks._claude_settings_path()
    if not settings_path.exists():
        return {
            "name": "claude_hooks",
            "status": "warn",
            "detail": f"Missing {settings_path} (run `mog install --only claude`)",
        }
    if not settings_path.is_file():
        return {
            "name": "claude_hooks",
            "status": "fail",
            "detail": f"Settings path is not a file: {settings_path}",
        }
    data, err = _load_json_dict(settings_path)
    if err is not None or data is None:
        return {"name": "claude_hooks", "status": "fail", "detail": err or "Unreadable"}

    hook_map = data.get("hooks")
    if not isinstance(hook_map, dict):
        return {
            "name": "claude_hooks",
            "status": "warn",
            "detail": f"No panemog hooks in {settings_path} (run `mog install --only claude`)",
        }

    installed_events: list[str] = []
    missing_events: list[str] = []
    for event in hooks.CLAUDE_HOOK_EVENTS:
        entries = hook_map.get(event)
        found = False
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                inner = entry.get("hooks")
                if not isinstance(inner, list):
                    continue
                if any(
                    isinstance(h, dict)
                    and hooks._is_panemog_claude_command(str(h.get("command") or ""))
                    for h in inner
                ):
                    found = True
                    break
        if found:
            installed_events.append(event)
        else:
            missing_events.append(event)

    if not installed_events:
        return {
            "name": "claude_hooks",
            "status": "warn",
            "detail": f"No panemog hooks in {settings_path} (run `mog install --only claude`)",
        }
    if missing_events:
        return {
            "name": "claude_hooks",
            "status": "warn",
            "detail": (
                f"Partial hooks in {settings_path} "
                f"({len(installed_events)}/{len(hooks.CLAUDE_HOOK_EVENTS)} events; "
                f"missing: {', '.join(missing_events)})"
            ),
        }
    return {
        "name": "claude_hooks",
        "status": "ok",
        "detail": f"Installed in {settings_path} ({len(installed_events)} events)",
    }


def _check_agy_hooks() -> dict[str, Any]:
    hooks_path = hooks._agy_hooks_path()
    if not hooks_path.exists():
        return {
            "name": "agy_hooks",
            "status": "warn",
            "detail": f"Missing {hooks_path} (run `mog install --only agy`)",
        }
    if not hooks_path.is_file():
        return {
            "name": "agy_hooks",
            "status": "fail",
            "detail": f"Hooks path is not a file: {hooks_path}",
        }
    data, err = _load_json_dict(hooks_path)
    if err is not None or data is None:
        return {"name": "agy_hooks", "status": "fail", "detail": err or "Unreadable"}

    entry = data.get(hooks.AGY_HOOK_KEY)
    if not isinstance(entry, dict) or not entry:
        return {
            "name": "agy_hooks",
            "status": "warn",
            "detail": (
                f"No {hooks.AGY_HOOK_KEY!r} key in {hooks_path} "
                "(run `mog install --only agy`)"
            ),
        }

    missing = [ev for ev in _EXPECTED_AGY_EVENTS if not entry.get(ev)]
    if missing:
        return {
            "name": "agy_hooks",
            "status": "warn",
            "detail": (
                f"Partial {hooks.AGY_HOOK_KEY!r} hooks in {hooks_path} "
                f"(missing: {', '.join(missing)})"
            ),
        }
    return {
        "name": "agy_hooks",
        "status": "ok",
        "detail": f"Installed in {hooks_path} ({len(_EXPECTED_AGY_EVENTS)} events)",
    }


def _check_codex_hooks() -> dict[str, Any]:
    hooks_path = codex_hooks.codex_hooks_path()
    if not hooks_path.exists():
        return {
            "name": "codex_hooks",
            "status": "warn",
            "detail": f"Missing {hooks_path} (run `mog install --only codex`)",
        }
    if not hooks_path.is_file():
        return {
            "name": "codex_hooks",
            "status": "fail",
            "detail": f"Hooks path is not a file: {hooks_path}",
        }
    data, err = _load_json_dict(hooks_path)
    if err is not None or data is None:
        return {"name": "codex_hooks", "status": "fail", "detail": err or "Unreadable"}

    hook_map = data.get("hooks")
    if not isinstance(hook_map, dict):
        return {
            "name": "codex_hooks",
            "status": "warn",
            "detail": f"No panemog hooks in {hooks_path} (run `mog install --only codex`)",
        }

    installed_events: list[str] = []
    missing_events: list[str] = []
    for event in codex_hooks.CODEX_HOOK_EVENTS:
        entries = hook_map.get(event)
        found = False
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                inner = entry.get("hooks")
                if isinstance(inner, list):
                    if any(
                        isinstance(h, dict)
                        and codex_hooks._is_panemog_codex_command(str(h.get("command") or ""))
                        for h in inner
                    ):
                        found = True
                        break
                elif codex_hooks._is_panemog_codex_command(str(entry.get("command") or "")):
                    found = True
                    break
        if found:
            installed_events.append(event)
        else:
            missing_events.append(event)

    if not installed_events:
        return {
            "name": "codex_hooks",
            "status": "warn",
            "detail": f"No panemog hooks in {hooks_path} (run `mog install --only codex`)",
        }
    if missing_events:
        return {
            "name": "codex_hooks",
            "status": "warn",
            "detail": (
                f"Partial hooks in {hooks_path} "
                f"({len(installed_events)}/{len(codex_hooks.CODEX_HOOK_EVENTS)} events; "
                f"missing: {', '.join(missing_events)})"
            ),
        }
    return {
        "name": "codex_hooks",
        "status": "ok",
        "detail": f"Installed in {hooks_path} ({len(installed_events)} events)",
    }


def _check_summarizer(cfg: dict[str, Any]) -> dict[str, Any]:
    sum_cfg = cfg.get("summarizer", {})
    providers = [str(p) for p in (sum_cfg.get("providers") or ["heuristic"])]
    ready: list[str] = []
    ready_notes: list[str] = []
    custom_url = str(sum_cfg.get("custom_base_url") or "").strip()
    custom_model = str(sum_cfg.get("custom_model") or "").strip()
    custom_key_env = str(sum_cfg.get("custom_api_key_env") or "").strip()

    for provider in providers:
        if provider in _PROVIDER_ENV_VARS:
            env_name = _PROVIDER_ENV_VARS[provider]
            # Only inspect presence; never format or log secret values.
            if os.environ.get(env_name, "").strip():
                ready.append(provider)
                ready_notes.append(f"{provider} ({env_name})")
        elif provider == "claude_cli":
            claude_bin = _find_claude_bin()
            if claude_bin:
                ready.append("claude_cli")
                ready_notes.append(f"claude_cli ({claude_bin})")
        elif provider == "custom":
            has_key = True if not custom_key_env else bool(os.environ.get(custom_key_env, "").strip())
            if custom_url and custom_model and has_key:
                ready.append("custom")
                if custom_key_env:
                    ready_notes.append(f"custom (custom_base_url + {custom_key_env})")
                else:
                    ready_notes.append("custom (custom_base_url)")
        elif provider == "heuristic":
            ready.append("heuristic")
            ready_notes.append("heuristic")

    if not ready:
        return {
            "name": "summarizer",
            "status": "fail",
            "detail": "No configured summarizer providers available",
        }

    non_heuristic = [p for p in ready if p != "heuristic"]
    if non_heuristic:
        return {
            "name": "summarizer",
            "status": "ok",
            "detail": f"Active: {ready[0]} (ready: {', '.join(ready_notes)})",
        }

    if providers == ["heuristic"]:
        return {
            "name": "summarizer",
            "status": "ok",
            "detail": "Active: heuristic (offline fallback configured)",
        }

    extra = ""
    if custom_url and "custom" not in providers:
        extra = "; note: custom_base_url is set but 'custom' is not in providers"
    elif "custom" in providers and custom_url and not custom_model:
        extra = "; note: custom_base_url requires custom_model"

    return {
        "name": "summarizer",
        "status": "warn",
        "detail": (
            "Only offline heuristic fallback ready "
            "(no OPENROUTER_API_KEY, AI_GATEWAY_API_KEY, OPENAI_API_KEY, "
            f"ANTHROPIC_API_KEY, claude binary, or custom_base_url configured{extra})"
        ),
    }


def _check_stale_panes(session: str, *, fix: bool = False) -> dict[str, Any]:
    try:
        panes = list_panes(session)
    except RuntimeError as exc:
        return {
            "name": "stale_panes",
            "status": "warn",
            "detail": f"Skipped stale-pane check ({exc})",
        }

    live_ids = extract_live_pane_ids(panes)
    if not live_ids:
        saved = list_pane_states(session)
        return {
            "name": "stale_panes",
            "status": "ok",
            "detail": f"Session {session!r} has no active panes ({len(saved)} saved state(s) kept)",
        }

    stale_ids = list_stale_pane_states(session, live_ids)
    if not stale_ids:
        return {
            "name": "stale_panes",
            "status": "ok",
            "detail": f"0 orphaned state files for session {session!r} ({len(live_ids)} live pane(s))",
        }

    if fix:
        pruned = prune_stale_pane_states(session, live_ids)
        return {
            "name": "stale_panes",
            "status": "ok",
            "detail": (
                f"Pruned {len(pruned)} orphaned state file(s) for session {session!r}: "
                f"{', '.join(pruned)}"
            ),
        }

    return {
        "name": "stale_panes",
        "status": "warn",
        "detail": (
            f"{len(stale_ids)} orphaned state file(s) for session {session!r}: "
            f"{', '.join(stale_ids)} (run `mog doctor --fix`)"
        ),
    }


def _check_watcher(
    session: str,
    *,
    fix: bool = False,
    config_override: str | None = None,
    panemog_bin: str = "mog",
) -> dict[str, Any]:
    agy_panes = [st for st in list_pane_states(session) if st.get("agent") == "agy"]
    running = is_watcher_running(session)
    if not agy_panes:
        detail = (
            f"Running for session {session!r} (no active agy pane state)"
            if running
            else f"Not needed (no agy panes in session {session!r})"
        )
        return {"name": "watcher", "status": "ok", "detail": detail}

    if running:
        return {
            "name": "watcher",
            "status": "ok",
            "detail": f"Running for session {session!r} ({len(agy_panes)} agy pane(s))",
        }

    if fix:
        try:
            started = ensure_agy_watcher(
                panemog_bin, session, config_override=config_override
            )
        except Exception as exc:
            return {
                "name": "watcher",
                "status": "warn",
                "detail": f"Failed to start watcher for session {session!r}: {exc}",
            }
        if started:
            return {
                "name": "watcher",
                "status": "ok",
                "detail": f"Started watcher for session {session!r} ({len(agy_panes)} agy pane(s))",
            }
        if os.environ.get("PANEMOG_NO_WATCHER"):
            return {
                "name": "watcher",
                "status": "warn",
                "detail": f"Disabled via PANEMOG_NO_WATCHER ({len(agy_panes)} agy pane(s))",
            }
        return {
            "name": "watcher",
            "status": "warn",
            "detail": f"Not running; could not start (session {session!r} inactive in Zellij)",
        }

    return {
        "name": "watcher",
        "status": "warn",
        "detail": (
            f"Not running for session {session!r} with {len(agy_panes)} agy pane(s) "
            "(run `mog doctor --fix`)"
        ),
    }


def _check_mouse(
    session: str,
    cfg: dict[str, Any],
    *,
    fix: bool = False,
    config_override: str | None = None,
) -> dict[str, Any]:
    if sys.platform != "darwin":
        return {
            "name": "mouse",
            "status": "ok",
            "detail": "Disabled (macOS only)",
        }

    status = mouse_daemon_status(session, cfg)
    hover_on = bool(status.get("hover_focus"))
    wispr_on = bool(status.get("wispr_auto_enter"))
    if not hover_on and not wispr_on:
        return {
            "name": "mouse",
            "status": "ok",
            "detail": f"Disabled for session {session!r}",
        }

    if status.get("running"):
        pid = status.get("pid")
        pid_part = f" (pid {pid})" if pid else ""
        return {
            "name": "mouse",
            "status": "ok",
            "detail": f"Running for session {session!r}{pid_part}",
        }

    if fix:
        try:
            started = ensure_mouse_daemon(
                session, config_path=config_override, cfg=cfg
            )
        except Exception as exc:
            return {
                "name": "mouse",
                "status": "warn",
                "detail": f"Failed to start mouse daemon for session {session!r}: {exc}",
            }
        if started:
            return {
                "name": "mouse",
                "status": "ok",
                "detail": f"Started mouse daemon for session {session!r}",
            }
        if os.environ.get("PANEMOG_NO_MOUSE_DAEMON"):
            return {
                "name": "mouse",
                "status": "warn",
                "detail": f"Disabled via PANEMOG_NO_MOUSE_DAEMON for session {session!r}",
            }
        return {
            "name": "mouse",
            "status": "warn",
            "detail": f"Not running for session {session!r}; could not start",
        }

    return {
        "name": "mouse",
        "status": "warn",
        "detail": (
            f"Not running for session {session!r} "
            "(Run 'mog mouse start' or 'mog doctor --fix')"
        ),
    }


def _check_zsh_completion() -> dict[str, Any]:
    found = [str(p) for p in _zsh_completion_paths() if p.is_file()]
    if found:
        return {
            "name": "zsh_completion",
            "status": "ok",
            "detail": f"Installed at {', '.join(found)}",
        }
    return {
        "name": "zsh_completion",
        "status": "warn",
        "detail": (
            "Not found in standard paths "
            "(/opt/homebrew/share/zsh/site-functions/_mog, "
            "/usr/local/share/zsh/site-functions/_mog, "
            "~/.zsh/completions/_mog)"
        ),
    }


def run_doctor(
    cfg: dict[str, Any],
    session: str,
    *,
    fix: bool = False,
    config_override: str | None = None,
    panemog_bin: str = "mog",
) -> dict[str, Any]:
    """Run all panemog health checks for ``session`` and return structured results."""
    zellij_res = _check_zellij()
    ponysay_res = _check_ponysay()
    config_res = _check_config(config_override)
    claude_res = _check_claude_hooks()
    agy_res = _check_agy_hooks()
    codex_res = _check_codex_hooks()
    summarizer_res = _check_summarizer(cfg)
    # Run stale-pane cleanup before checking watcher so closed agy panes do not trigger a start.
    stale_res = _check_stale_panes(session, fix=fix)
    watcher_res = _check_watcher(
        session,
        fix=fix,
        config_override=config_override,
        panemog_bin=panemog_bin,
    )
    mouse_res = _check_mouse(
        session,
        cfg,
        fix=fix,
        config_override=config_override,
    )
    zsh_res = _check_zsh_completion()

    checks = [
        zellij_res,
        ponysay_res,
        config_res,
        claude_res,
        agy_res,
        codex_res,
        summarizer_res,
        watcher_res,
        mouse_res,
        stale_res,
        zsh_res,
    ]
    report: dict[str, Any] = {
        "session": session,
        "ok": not any(c["status"] == "fail" for c in checks),
        "checks": checks,
    }
    try:
        from panemog.agent_context import is_context_injection_enabled
        from panemog.harnesses import list_harnesses

        report["agent_context"] = is_context_injection_enabled(cfg)
        report["installed_harnesses"] = [
            h["name"] for h in list_harnesses(cfg) if h.get("installed")
        ]
    except Exception:
        pass
    return report


def cmd_doctor(args: argparse.Namespace, *, panemog_bin: str = "mog") -> int:
    """CLI handler for `mog doctor`."""
    cfg_override = getattr(args, "config", None)
    try:
        cfg = load_config(cfg_override)
    except Exception:
        cfg = copy.deepcopy(DEFAULT_CONFIG)

    session = (
        getattr(args, "session", None)
        or os.environ.get("ZELLIJ_SESSION_NAME")
        or cfg.get("grid", {}).get("session")
        or "panemog"
    )
    report = run_doctor(
        cfg,
        session,
        fix=bool(getattr(args, "fix", False)),
        config_override=cfg_override,
        panemog_bin=panemog_bin,
    )

    if getattr(args, "json", False):
        print(json.dumps(report, indent=2))
        return 0 if report.get("ok") else 1

    checks = report.get("checks", [])
    print(f"panemog doctor (session: {report.get('session', session)})")
    for item in checks:
        badge = f"[{str(item.get('status', 'ok')).upper()}]"
        name = str(item.get("name", ""))
        detail = str(item.get("detail", ""))
        print(f"{badge:<6} {name:<15} {detail}")

    ok_n = sum(1 for c in checks if c.get("status") == "ok")
    warn_n = sum(1 for c in checks if c.get("status") == "warn")
    fail_n = sum(1 for c in checks if c.get("status") == "fail")
    print(f"Summary: {ok_n} ok, {warn_n} warn, {fail_n} fail")
    if fail_n > 0:
        print("Verdict: cooked (run `mog doctor --fix` to hold frame)")
    elif warn_n > 0:
        print("Verdict: slightly chopped (run `mog doctor --fix`)")
    else:
        print("Verdict: gigachad (holding frame)")
    return 0 if fail_n == 0 else 1
