"""Livestream privacy mode (`mog redact`): redaction state, text scrubbing, and pane refresh."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from panemog.config import load_config
from panemog.layout import parse_terminal_command
from panemog.state import load_pane_state, normalize_pane_id, state_dir
from panemog.timing import is_stalled
from panemog.zellij import apply_pane_appearance, list_panes

REDACT_TOKEN = "[REDACTED]"
_ENV_TRUE = frozenset({"1", "true", "yes", "on"})
_ENV_FALSE = frozenset({"0", "false", "no", "off"})
_VALID_ACTIONS = frozenset({"on", "off", "toggle", "status"})
_SAFE_AGENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
_SLOT_PREFIX_RE = re.compile(r"^(?:terminal_|slot[-_\s]*)", re.IGNORECASE)

_AUTH_BEARER_RE = re.compile(
    r"(?i:\b(authorization[ \t]*:[ \t]*)bearer[ \t]+[A-Za-z0-9._~+/=-]*[A-Za-z0-9_~+/=-])"
)
_BEARER_RE = re.compile(
    r"\bBearer[ \t]+(?=[A-Za-z0-9._~+/=-]*(?:[0-9._~+/=-]|[A-Za-z]{6}))"
    r"[A-Za-z0-9._~+/=-]*[A-Za-z0-9_~+/=-]"
)
_URL_CREDS_RE = re.compile(r"(://)[^\s/@:]+:[^\s/@]+@")
_HOME_PATH_RE = re.compile(
    r"/(?:Users|home)/[^\s\x00-\x1f\"'`<>()\[\]{}|;,:/]+"
    r"(?:/[^\s\x00-\x1f\"'`<>()\[\]{}|;,:]*[^\s\x00-\x1f\"'`<>()\[\]{}|;,:.])?/?(?<![.,;])"
)
_API_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"sk-(?:proj-|ant-|or-v1-|svcacct-)?[A-Za-z0-9_-]{4,}"
    r"|sk_(?:live|test)_[A-Za-z0-9]{4,}"
    r"|pk_(?:live|test)_[A-Za-z0-9]{4,}"
    r"|rk_(?:live|test)_[A-Za-z0-9]{4,}"
    r"|gh[pousr]_[A-Za-z0-9]{4,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|xox[bpars]-[A-Za-z0-9-]{4,}"
    r"|xapp-[A-Za-z0-9-]{6,}"
    r"|AIza[0-9A-Za-z_-]{16,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|hf_[A-Za-z0-9]{10,}"
    r"|npm_[A-Za-z0-9]{10,}"
    r")"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
    r"\.[A-Za-z]{2,}(?![A-Za-z0-9_%+-]|\.[A-Za-z0-9])"
)


def redact_state_path() -> Path:
    """Return the path to the persisted redaction state JSON file."""
    return state_dir() / "redact.json"


def _parse_env_override(raw: str | None) -> bool | None:
    if raw is None:
        return None
    cleaned = str(raw).strip().lower()
    if cleaned in _ENV_TRUE:
        return True
    if cleaned in _ENV_FALSE:
        return False
    return None


def _load_redact_state() -> dict[str, Any]:
    path = redact_state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None

    if not isinstance(raw, dict):
        return {"global": False, "sessions": {}}

    global_flag = bool(raw.get("global", False))
    raw_sessions = raw.get("sessions")
    sessions: dict[str, bool] = {}
    if isinstance(raw_sessions, dict):
        for key, val in raw_sessions.items():
            clean_key = str(key).strip()
            if clean_key:
                sessions[clean_key] = bool(val)
    return {"global": global_flag, "sessions": sessions}


def _save_redact_state(state: dict[str, Any]) -> None:
    path = redact_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "global": bool(state.get("global", False)),
        "sessions": {
            str(key).strip(): bool(val)
            for key, val in (state.get("sessions") or {}).items()
            if str(key).strip()
        },
    }
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=".tmp-redact-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def is_redacted(
    session: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True if privacy redaction is active for ``session`` or globally."""
    environ = os.environ if env is None else env
    override = _parse_env_override(environ.get("PANEMOG_REDACT"))
    if override is not None:
        return override

    state = _load_redact_state()
    sess_key = str(session).strip() if session is not None else ""
    if sess_key and sess_key in state["sessions"]:
        return bool(state["sessions"][sess_key])
    return bool(state["global"])


def set_redacted(enabled: bool, session: str | None = None) -> bool:
    """Persist redaction ``enabled`` globally or for ``session`` atomically."""
    flag = bool(enabled)
    state = _load_redact_state()
    sess_key = str(session).strip() if session is not None else ""
    if sess_key:
        state["sessions"][sess_key] = flag
    else:
        state["global"] = flag
    _save_redact_state(state)
    return flag


def redact_title(
    title: str,
    *,
    slot: int | str | None = None,
    agent: str = "",
) -> str:
    """Replace a repo/project/task title with a safe generic slot label."""
    _ = title  # Never leak any part of the real title.
    slot_label = ""
    if slot is not None and not isinstance(slot, bool):
        raw_slot = str(slot).strip()
        if raw_slot:
            stripped = _SLOT_PREFIX_RE.sub("", raw_slot).strip()
            slot_label = f"slot {stripped}" if stripped else raw_slot

    clean_agent = str(agent or "").strip()
    safe_agent = clean_agent[:12] if _SAFE_AGENT_RE.fullmatch(clean_agent) else ""

    if slot_label:
        suffix = safe_agent or "work"
        return f"{slot_label} · {suffix}"
    if safe_agent:
        return f"{safe_agent} · work"
    return "work"


def redact_branch(branch: str) -> str:
    """Replace a git branch name with a generic safe placeholder."""
    if not str(branch or "").strip():
        return ""
    return "branch"


def redact_text(text: str) -> str:
    """Scrub API keys/tokens, Bearer headers, emails, and home paths from text."""
    if not text:
        return ""
    scrubbed = _AUTH_BEARER_RE.sub(rf"\1{REDACT_TOKEN}", str(text))
    scrubbed = _BEARER_RE.sub(REDACT_TOKEN, scrubbed)
    scrubbed = _URL_CREDS_RE.sub(rf"\1{REDACT_TOKEN}@", scrubbed)
    scrubbed = _HOME_PATH_RE.sub(REDACT_TOKEN, scrubbed)
    scrubbed = _API_KEY_RE.sub(REDACT_TOKEN, scrubbed)
    scrubbed = _EMAIL_RE.sub(REDACT_TOKEN, scrubbed)
    return scrubbed


def _pane_id_sort_key(raw_id: Any) -> tuple[int, int | str]:
    norm = normalize_pane_id(raw_id if raw_id is not None else "")
    if norm.isdigit():
        return (0, int(norm))
    return (1, norm)


def _parse_pane_cmd(
    terminal_command: str | None,
) -> tuple[str | None, str | None, int | None]:
    parsed = parse_terminal_command(terminal_command)
    if not parsed:
        return None, None, None
    _, cmd_args = parsed
    agent: str | None = None
    cwd: str | None = None
    slot: int | None = None
    i = 0
    while i < len(cmd_args):
        tok = cmd_args[i]
        if tok == "--agent" and i + 1 < len(cmd_args):
            agent = cmd_args[i + 1].strip() or None
            i += 2
        elif tok.startswith("--agent="):
            agent = tok.split("=", 1)[1].strip() or None
            i += 1
        elif tok == "--cwd" and i + 1 < len(cmd_args):
            cwd = cmd_args[i + 1] or None
            i += 2
        elif tok.startswith("--cwd="):
            cwd = tok.split("=", 1)[1] or None
            i += 1
        elif tok == "--slot" and i + 1 < len(cmd_args):
            raw_slot = cmd_args[i + 1].strip()
            if raw_slot.isdigit() and int(raw_slot) >= 1:
                slot = int(raw_slot)
            i += 2
        elif tok.startswith("--slot="):
            raw_slot = tok.split("=", 1)[1].strip()
            if raw_slot.isdigit() and int(raw_slot) >= 1:
                slot = int(raw_slot)
            i += 1
        else:
            i += 1
    return agent, cwd, slot


def refresh_redacted_panes(session: str, cfg: dict[str, Any]) -> int:
    """Update all live tracked panes in ``session`` with redacted or restored titles."""
    effective_cfg = cfg if isinstance(cfg, dict) else load_config()
    try:
        panes = list_panes(session)
    except RuntimeError:
        return 0
    if not panes:
        return 0

    live_panes = [
        p
        for p in panes
        if isinstance(p, dict)
        and not p.get("is_plugin")
        and not p.get("is_suppressed")
        and p.get("id") is not None
    ]
    live_panes.sort(
        key=lambda p: (
            int(p.get("pane_y") or 0),
            int(p.get("pane_x") or 0),
            _pane_id_sort_key(p.get("id")),
        )
    )

    redacted = is_redacted(session)
    updated = 0
    for idx, pane in enumerate(live_panes, start=1):
        norm_id = normalize_pane_id(pane["id"])
        term_id = f"terminal_{norm_id}" if norm_id else str(pane["id"])
        st = load_pane_state(session, norm_id) if norm_id else {}
        if not st and term_id and term_id != norm_id:
            st = load_pane_state(session, term_id)

        cmd_agent, cmd_cwd, cmd_slot = _parse_pane_cmd(pane.get("terminal_command"))
        if not st and not cmd_agent:
            continue

        agent = str(st.get("agent") or cmd_agent or "claude")
        status = str(st.get("status") or ("fresh" if cmd_agent else "idle"))
        slot = st.get("slot") or cmd_slot or idx
        stalled = is_stalled(effective_cfg, st) if st else False
        raw_title = str(st.get("title") or "")
        if not raw_title and cmd_agent:
            raw_title = f"{agent} · {slot}"
        raw_cwd = str(st.get("cwd") or cmd_cwd or "")

        if redacted:
            target_title = redact_title(raw_title, slot=slot, agent=agent)
            target_cwd = ""
        else:
            target_title = raw_title
            target_cwd = raw_cwd

        apply_pane_appearance(
            effective_cfg,
            session,
            term_id,
            agent,
            status,
            target_title,
            reset_if_untinted=True,
            stalled=stalled,
            cwd=target_cwd,
        )
        updated += 1

    return updated


def _resolve_session(args: argparse.Namespace, cfg: dict[str, Any]) -> str:
    session_arg = getattr(args, "session", None)
    return (
        (str(session_arg).strip() if session_arg else "")
        or os.environ.get("ZELLIJ_SESSION_NAME", "").strip()
        or str(cfg.get("grid", {}).get("session") or "panemog")
    )


def cmd_redact(args: argparse.Namespace) -> int:
    """CLI handler for ``mog redact {on,off,toggle,status}``."""
    cfg = load_config(getattr(args, "config", None))
    is_global = bool(
        getattr(args, "global", False)
        or getattr(args, "global_scope", False)
        or getattr(args, "is_global", False)
    )
    resolved_session = _resolve_session(args, cfg)
    target_session: str | None = None if is_global else resolved_session
    scope = "global" if is_global else "session"
    use_json = bool(getattr(args, "json", False))

    raw_action = getattr(args, "action", None)
    if raw_action is None:
        raw_action = getattr(args, "redact_action", None)
    action = str(raw_action).strip().lower() if raw_action is not None else "status"
    if not action:
        action = "status"

    if action not in _VALID_ACTIONS:
        msg = f"Unknown redact action {action!r} (expected on, off, toggle, or status)."
        if use_json:
            print(
                json.dumps(
                    {"ok": False, "action": action, "scope": scope, "error": msg},
                    indent=2,
                )
            )
        else:
            print(msg, file=sys.stderr)
        return 2

    env_override = _parse_env_override(os.environ.get("PANEMOG_REDACT"))

    if action == "status":
        state = _load_redact_state()
        effective = is_redacted(target_session)
        payload = {
            "ok": True,
            "action": "status",
            "scope": scope,
            "session": target_session,
            "redacted": effective,
            "global": state["global"],
            "sessions": state["sessions"],
            "env_override": env_override,
            "state_path": str(redact_state_path()),
        }
        if use_json:
            print(json.dumps(payload, indent=2))
            return 0
        state_str = "ON" if effective else "OFF"
        scope_desc = "global" if is_global else f"session {resolved_session!r}"
        override_note = (
            f" (PANEMOG_REDACT={'1' if env_override else '0'} override)"
            if env_override is not None
            else ""
        )
        print(f"Privacy mode ({scope_desc}): {state_str}{override_note}")
        return 0

    if action == "on":
        new_flag = True
    elif action == "off":
        new_flag = False
    else:
        cur_state = _load_redact_state()
        if target_session is None:
            cur_flag = bool(cur_state["global"])
        else:
            cur_flag = bool(
                cur_state["sessions"].get(target_session, cur_state["global"])
            )
        new_flag = not cur_flag

    set_redacted(new_flag, target_session)
    refreshed = refresh_redacted_panes(resolved_session, cfg)
    state = _load_redact_state()
    effective = is_redacted(target_session)

    payload = {
        "ok": True,
        "action": action,
        "scope": scope,
        "session": target_session,
        "redacted": effective,
        "persisted": new_flag,
        "global": state["global"],
        "sessions": state["sessions"],
        "refreshed_panes": refreshed,
        "env_override": env_override,
        "state_path": str(redact_state_path()),
    }
    if use_json:
        print(json.dumps(payload, indent=2))
        return 0

    state_str = "ON" if new_flag else "OFF"
    target_desc = "globally" if is_global else f"for session {resolved_session!r}"
    noun = "pane" if refreshed == 1 else "panes"
    override_note = (
        f" [effective {('ON' if effective else 'OFF')} via PANEMOG_REDACT]"
        if env_override is not None
        else ""
    )
    print(
        f"Privacy mode {state_str} {target_desc} "
        f"(refreshed {refreshed} {noun}){override_note}"
    )
    return 0
