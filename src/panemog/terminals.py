"""Terminal emulator detection, Kitty graphics PNG encoding, and parity setup."""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import stat
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from panemog import mouse_clear

GHOSTTY_BLOCK_START = "# BEGIN PANEMOG TERMINAL"
GHOSTTY_BLOCK_END = "# END PANEMOG TERMINAL"
KITTY_BLOCK_START = "# BEGIN PANEMOG TERMINAL"
KITTY_BLOCK_END = "# END PANEMOG TERMINAL"

_KITTY_CHUNK_SIZE = 4096

_ITERM2_NOTES = (
    "iTerm2 supports OSC 1337 inline images natively outside Zellij/SSH. "
    "No config file edit is required; for Zellij Alt+Shift keybinds on macOS, "
    "set Profiles -> Keys -> General -> Left Option Key to 'Esc+'."
)

_OTHER_TERMINAL_NOTES = (
    "No managed config block is required for this terminal; half-block ANSI "
    "splash rendering is used automatically. For Zellij Alt+Shift keybinds on "
    "macOS, enable Option-as-Meta / Esc+ in your terminal profile. Native "
    "Retina splash images use OSC 1337 (WezTerm, iTerm2) or Kitty Graphics "
    "Protocol (Ghostty, Kitty) outside Zellij/SSH."
)


def _env_truthy(env: Mapping[str, str], key: str) -> bool:
    """Return True if ``key`` is present and non-empty in ``env``."""
    val = env.get(key)
    return bool(str(val).strip()) if val is not None else False


def _default_config_path_for(terminal: str) -> str | None:
    """Return the default config file path string for ``terminal``, or ``None``."""
    home = Path.home()
    mapping = {
        "wezterm": home / ".wezterm.lua",
        "ghostty": home / ".config" / "ghostty" / "config",
        "kitty": home / ".config" / "kitty" / "kitty.conf",
    }
    target = mapping.get(terminal)
    return str(target) if target is not None else None


def detect_terminal(
    env: Mapping[str, str] | None = None,
    *,
    platform: str | None = None,
) -> dict[str, Any]:
    """Detect the host terminal emulator, multiplexer/SSH context, and image protocol."""
    effective_env: Mapping[str, str] = os.environ if env is None else env
    effective_platform = sys.platform if platform is None else platform

    term_program = str(effective_env.get("TERM_PROGRAM") or "").lower()
    term = str(effective_env.get("TERM") or "").lower()

    if _env_truthy(effective_env, "GHOSTTY_RESOURCES_DIR") or "ghostty" in term_program:
        terminal = "ghostty"
    elif (
        _env_truthy(effective_env, "KITTY_WINDOW_ID")
        or "kitty" in term
        or "kitty" in term_program
    ):
        terminal = "kitty"
    elif (
        _env_truthy(effective_env, "WEZTERM_EXECUTABLE")
        or _env_truthy(effective_env, "WEZTERM_PANE")
        or "wezterm" in term_program
    ):
        terminal = "wezterm"
    elif _env_truthy(effective_env, "ITERM_SESSION_ID") or "iterm" in term_program:
        terminal = "iterm2"
    elif "apple_terminal" in term_program:
        terminal = "apple_terminal"
    else:
        terminal = "unknown"

    inside_zellij = bool(
        effective_env.get("ZELLIJ") or effective_env.get("ZELLIJ_SESSION_NAME")
    )
    inside_ssh = bool(
        effective_env.get("SSH_CLIENT")
        or effective_env.get("SSH_TTY")
        or effective_env.get("SSH_CONNECTION")
    )

    supports_kitty = terminal in ("ghostty", "kitty")
    supports_osc1337 = terminal in ("wezterm", "iterm2")

    if not inside_zellij and not inside_ssh:
        if supports_kitty:
            image_protocol = "kitty"
        elif supports_osc1337:
            image_protocol = "osc1337"
        else:
            image_protocol = "halfblock"
    else:
        image_protocol = "halfblock"

    return {
        "terminal": terminal,
        "platform": effective_platform,
        "inside_zellij": inside_zellij,
        "inside_ssh": inside_ssh,
        "image_protocol": image_protocol,
        "supports_kitty_graphics": supports_kitty,
        "supports_osc1337": supports_osc1337,
        "mouse_daemon_supported": (
            effective_platform.lower() == "darwin" and terminal == "wezterm"
        ),
        "default_config_path": _default_config_path_for(terminal),
    }


def encode_kitty_image(
    png_bytes: bytes,
    *,
    cols: int | None = None,
    rows: int | None = None,
    image_id: int = 1,
    quiet: int = 2,
) -> str:
    """Encode PNG bytes as chunked Kitty Graphics Protocol APC escape sequences."""
    if not png_bytes:
        return ""
    if int(image_id) < 0:
        raise ValueError(f"image_id must be non-negative, got {image_id!r}")

    header_parts = [
        "a=T",
        "f=100",
        "t=d",
        f"q={int(quiet)}",
        f"i={int(image_id)}",
    ]
    if cols is not None:
        if int(cols) <= 0:
            raise ValueError(f"cols must be positive, got {cols!r}")
        header_parts.append(f"c={int(cols)}")
    if rows is not None:
        if int(rows) <= 0:
            raise ValueError(f"rows must be positive, got {rows!r}")
        header_parts.append(f"r={int(rows)}")

    encoded = base64.b64encode(png_bytes).decode("ascii")
    chunks = [
        encoded[i : i + _KITTY_CHUNK_SIZE]
        for i in range(0, len(encoded), _KITTY_CHUNK_SIZE)
    ]

    if len(chunks) == 1:
        header_parts.append("m=0")
        return f"\x1b_G{','.join(header_parts)};{chunks[0]}\x1b\\"

    header_parts.append("m=1")
    parts = [f"\x1b_G{','.join(header_parts)};{chunks[0]}\x1b\\"]
    for mid in chunks[1:-1]:
        parts.append(f"\x1b_Gm=1;{mid}\x1b\\")
    parts.append(f"\x1b_Gm=0;{chunks[-1]}\x1b\\")
    return "".join(parts)


def render_ghostty_block() -> str:
    """Render the managed Ghostty config block for Zellij and mouse parity."""
    lines = [
        GHOSTTY_BLOCK_START,
        "# panemog: Alt+Shift Zellij bindings & mouse ergonomics",
        "macos-option-as-alt = true",
        "mouse-hide-while-typing = false",
        "copy-on-select = clipboard",
        GHOSTTY_BLOCK_END,
    ]
    return "\n".join(lines) + "\n"


def render_kitty_block() -> str:
    """Render the managed Kitty config block for Zellij and remote-control parity."""
    lines = [
        KITTY_BLOCK_START,
        "# panemog: Alt+Shift Zellij bindings, remote control & mouse ergonomics",
        "macos_option_as_alt yes",
        "allow_remote_control yes",
        "mouse_hide_wait 0",
        KITTY_BLOCK_END,
    ]
    return "\n".join(lines) + "\n"


def _normalize_managed_block(
    start_marker: str,
    end_marker: str,
    block_body: str,
) -> str:
    """Wrap ``block_body`` in ``start_marker``/``end_marker`` unless already wrapped."""
    lines = block_body.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()

    if (
        len(lines) >= 2
        and lines[0].strip() == start_marker.strip()
        and lines[-1].strip() == end_marker.strip()
    ):
        inner = lines[1:-1]
    else:
        inner = lines

    return "\n".join([start_marker, *inner, end_marker]) + "\n"


def _upsert_managed_block(
    existing_text: str,
    start_marker: str,
    end_marker: str,
    block_body: str,
) -> str:
    """Idempotently replace an existing managed block or append cleanly."""
    managed = _normalize_managed_block(start_marker, end_marker, block_body)
    if not existing_text.strip():
        return managed

    lines = existing_text.splitlines(keepends=True)
    spans: list[tuple[int, int]] = []
    start_idx: int | None = None
    start_s = start_marker.strip()
    end_s = end_marker.strip()

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if start_idx is None:
            if stripped == start_s:
                start_idx = idx
        elif stripped == end_s:
            spans.append((start_idx, idx))
            start_idx = None

    if not spans:
        base = existing_text.rstrip("\r\n")
        return f"{base}\n\n{managed}"

    first_start, first_end = spans[0]
    before = "".join(lines[:first_start])
    tail_lines = list(lines[first_end + 1 :])

    if len(spans) > 1:
        offset = first_end + 1
        for dup_start, dup_end in reversed(spans[1:]):
            s = dup_start - offset
            e = dup_end - offset
            b_part = tail_lines[:s]
            a_part = tail_lines[e + 1 :]
            if b_part and a_part and b_part[-1].strip() == "" and a_part[0].strip() == "":
                a_part.pop(0)
            elif not a_part:
                while b_part and not b_part[-1].strip():
                    b_part.pop()
            tail_lines = b_part + a_part

    after = "".join(tail_lines)
    combined = f"{before}{managed}{after}"
    if combined and not combined.endswith("\n"):
        combined += "\n"
    return combined


def _atomic_write(
    path: str | Path,
    content: str,
    *,
    mode: int | None = None,
) -> None:
    """Atomically write UTF-8 text to ``path`` via a same-directory temp file."""
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_path, mode if mode is not None else 0o644)
        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _resolve_config_target(
    config_path: str | Path | None,
    default_path: Path,
) -> Path:
    if config_path is not None and str(config_path).strip():
        return Path(config_path).expanduser()
    return default_path


def _setup_managed_terminal_config(
    *,
    terminal: str,
    display_name: str,
    default_path: Path,
    start_marker: str,
    end_marker: str,
    block_text: str,
    config_path: str | Path | None,
    dry_run: bool,
    check: bool,
) -> dict[str, Any]:
    """Install or check a marker-delimited terminal configuration block."""
    target = _resolve_config_target(config_path, default_path)
    if target.exists() and not target.is_file():
        return {
            "ok": False,
            "terminal": terminal,
            "config_path": str(target),
            "configured": False,
            "changed": False,
            "would_change": False,
            "dry_run": dry_run,
            "check": check,
            "error": f"Config path is not a file: {target}",
        }

    existed = target.is_file()
    try:
        existing = target.read_text(encoding="utf-8") if existed else ""
    except OSError as exc:
        return {
            "ok": False,
            "terminal": terminal,
            "config_path": str(target),
            "configured": False,
            "changed": False,
            "would_change": False,
            "dry_run": dry_run,
            "check": check,
            "error": f"Could not read {target}: {exc}",
        }

    updated = _upsert_managed_block(existing, start_marker, end_marker, block_text)
    needs_update = (not existed) or (updated != existing)

    if check:
        msg = (
            f"{display_name} config needs setup -> {target}"
            if needs_update
            else f"{display_name} config is up to date -> {target}"
        )
        return {
            "ok": not needs_update,
            "terminal": terminal,
            "config_path": str(target),
            "configured": not needs_update,
            "changed": False,
            "would_change": needs_update,
            "dry_run": dry_run,
            "check": True,
            "message": msg,
        }

    if dry_run:
        msg = (
            f"[dry-run] Would update {target}\n\n{updated}"
            if needs_update
            else f"[dry-run] {display_name} config already up to date -> {target}"
        )
        return {
            "ok": True,
            "terminal": terminal,
            "config_path": str(target),
            "configured": not needs_update,
            "changed": False,
            "would_change": needs_update,
            "dry_run": True,
            "check": False,
            "preview": updated,
            "message": msg,
        }

    if not needs_update:
        return {
            "ok": True,
            "terminal": terminal,
            "config_path": str(target),
            "configured": True,
            "changed": False,
            "would_change": False,
            "dry_run": False,
            "check": False,
            "message": f"{display_name} config already up to date -> {target}",
        }

    try:
        existing_mode = stat.S_IMODE(target.stat().st_mode) if existed else None
        if existed:
            backup = target.with_name(f"{target.name}.bak-panemog")
            if not backup.exists():
                shutil.copy2(target, backup)
        _atomic_write(target, updated, mode=existing_mode)
    except OSError as exc:
        return {
            "ok": False,
            "terminal": terminal,
            "config_path": str(target),
            "configured": False,
            "changed": False,
            "would_change": True,
            "dry_run": False,
            "check": False,
            "error": f"Failed to write {target}: {exc}",
        }

    return {
        "ok": True,
        "terminal": terminal,
        "config_path": str(target),
        "configured": True,
        "changed": True,
        "would_change": True,
        "dry_run": False,
        "check": False,
        "message": f"Configured {display_name} settings -> {target}",
    }


def setup_ghostty(
    config_path: str | Path | None = None,
    *,
    dry_run: bool = False,
    check: bool = False,
) -> dict[str, Any]:
    """Idempotently install or check panemog settings in Ghostty's config."""
    return _setup_managed_terminal_config(
        terminal="ghostty",
        display_name="Ghostty",
        default_path=Path.home() / ".config" / "ghostty" / "config",
        start_marker=GHOSTTY_BLOCK_START,
        end_marker=GHOSTTY_BLOCK_END,
        block_text=render_ghostty_block(),
        config_path=config_path,
        dry_run=dry_run,
        check=check,
    )


def setup_kitty(
    config_path: str | Path | None = None,
    *,
    dry_run: bool = False,
    check: bool = False,
) -> dict[str, Any]:
    """Idempotently install or check panemog settings in Kitty's ``kitty.conf``."""
    return _setup_managed_terminal_config(
        terminal="kitty",
        display_name="Kitty",
        default_path=Path.home() / ".config" / "kitty" / "kitty.conf",
        start_marker=KITTY_BLOCK_START,
        end_marker=KITTY_BLOCK_END,
        block_text=render_kitty_block(),
        config_path=config_path,
        dry_run=dry_run,
        check=check,
    )


def _setup_wezterm_delegated(
    *,
    mog_bin: str,
    config_path: str | Path | None,
    dry_run: bool,
    check: bool,
) -> dict[str, Any]:
    """Delegate WezTerm configuration to ``panemog.mouse_clear.setup_wezterm_config``."""
    target = _resolve_config_target(config_path, Path.home() / ".wezterm.lua")
    if target.exists() and not target.is_file():
        return {
            "ok": False,
            "terminal": "wezterm",
            "config_path": str(target),
            "configured": False,
            "changed": False,
            "would_change": False,
            "dry_run": dry_run,
            "check": check,
            "error": f"Config path is not a file: {target}",
        }

    try:
        changed_or_would, message = mouse_clear.setup_wezterm_config(
            target,
            mog_bin=mog_bin,
            dry_run=bool(dry_run or check),
        )
    except OSError as exc:
        return {
            "ok": False,
            "terminal": "wezterm",
            "config_path": str(target),
            "configured": False,
            "changed": False,
            "would_change": False,
            "dry_run": dry_run,
            "check": check,
            "error": f"Failed to configure WezTerm at {target}: {exc}",
        }

    needs_update = bool(changed_or_would)
    if check:
        check_msg = (
            f"WezTerm config needs setup -> {target}"
            if needs_update
            else f"WezTerm config is up to date -> {target}"
        )
        return {
            "ok": not needs_update,
            "terminal": "wezterm",
            "config_path": str(target),
            "configured": not needs_update,
            "changed": False,
            "would_change": needs_update,
            "dry_run": dry_run,
            "check": True,
            "message": check_msg,
        }

    if dry_run:
        return {
            "ok": True,
            "terminal": "wezterm",
            "config_path": str(target),
            "configured": not needs_update,
            "changed": False,
            "would_change": needs_update,
            "dry_run": True,
            "check": False,
            "message": message,
        }

    return {
        "ok": True,
        "terminal": "wezterm",
        "config_path": str(target),
        "configured": True,
        "changed": needs_update,
        "would_change": needs_update,
        "dry_run": False,
        "check": False,
        "message": message,
    }


def setup_terminal(
    target: str = "auto",
    *,
    mog_bin: str = "mog",
    config_path: str | Path | None = None,
    dry_run: bool = False,
    check: bool = False,
) -> dict[str, Any]:
    """Configure or check terminal parity settings for WezTerm, Ghostty, Kitty, or iTerm2."""
    normalized = (target or "auto").strip().lower()
    detected_info: dict[str, Any] | None = None
    if normalized == "auto":
        detected_info = detect_terminal()
        resolved = str(detected_info.get("terminal") or "unknown").strip().lower()
    elif normalized == "iterm":
        resolved = "iterm2"
    else:
        resolved = normalized

    if resolved == "wezterm":
        result = _setup_wezterm_delegated(
            mog_bin=mog_bin,
            config_path=config_path,
            dry_run=dry_run,
            check=check,
        )
    elif resolved == "ghostty":
        result = setup_ghostty(
            config_path=config_path,
            dry_run=dry_run,
            check=check,
        )
    elif resolved == "kitty":
        result = setup_kitty(
            config_path=config_path,
            dry_run=dry_run,
            check=check,
        )
    else:
        notes = _ITERM2_NOTES if resolved == "iterm2" else _OTHER_TERMINAL_NOTES
        result = {
            "ok": True,
            "terminal": resolved,
            "config_path": None,
            "configured": True,
            "changed": False,
            "would_change": False,
            "dry_run": dry_run,
            "check": check,
            "notes": notes,
            "message": notes,
        }

    if detected_info is not None:
        result["detected"] = detected_info
    return result


def cmd_setup_terminal(args: argparse.Namespace) -> int:
    """Execute the ``mog setup-terminal`` CLI subcommand."""
    target = str(getattr(args, "terminal", None) or "auto")
    config_path = (
        getattr(args, "config_path", None)
        or getattr(args, "config", None)
        or getattr(args, "path", None)
    )
    dry_run = bool(getattr(args, "dry_run", False))
    check = bool(getattr(args, "check", False))
    use_json = bool(getattr(args, "json", False))
    mog_bin = getattr(args, "mog_bin", None) or mouse_clear._resolve_default_mog_bin()

    result = setup_terminal(
        target,
        mog_bin=str(mog_bin),
        config_path=config_path,
        dry_run=dry_run,
        check=check,
    )

    if use_json:
        print(json.dumps(result, indent=2))
        return 0 if result.get("ok") else 1

    if result.get("error"):
        print(f"Error: {result['error']}", file=sys.stderr)
        return 1

    message = str(result.get("message") or "")
    if message:
        print(message)
    notes = result.get("notes")
    if notes and notes != message:
        print(notes)
    return 0 if result.get("ok") else 1
