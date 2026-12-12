"""Real-time ANSI-aware PTY redaction proxy for livestream privacy mode."""

from __future__ import annotations

import codecs
import errno
import fcntl
import os
import pty
import re
import select
import signal
import sys
import termios
import time
import tty
from collections.abc import Callable, Sequence
from typing import Any

from panemog.redact import is_redacted, redact_state_path, redact_text, same_width_mask

_MAX_TOKEN_BUFFER = 160
_MAX_ESC_BUFFER = 4096
_PENDING_FLUSH_TIMEOUT = 0.015
_IDLE_SELECT_TIMEOUT = 0.25

_ANSI_TOKEN_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    r"|\x1b\[[0-?]*[ -/]*[@-~]"          # CSI
    r"|\x1b[PX^_][^\x1b]*\x1b\\"         # DCS / SOS / PM / APC
    r"|\x1b[()*+\-./#][ -~]"             # 3-byte charset/private ESC
    r"|\x1b[@-OQ-WY-Z\\78=>c]"           # 2-byte ESC (excludes [, ], P, X, ^, _)
)
_OSC_CAPTURE_RE = re.compile(r"^\x1b\](\d+);(.*)(\x07|\x1b\\)$", re.DOTALL)
_OSC_SCRUB_CODES = frozenset({"0", "1", "2", "7", "8"})
_INCOMPLETE_CSI_RE = re.compile(r"^\x1b\[[0-?]*[ -/]*$")
_TRAILING_NONWS_RE = re.compile(r"(\S+)$")


def _is_incomplete_escape_tail(tail: str) -> bool:
    """Return True if ``tail`` starting with ESC may complete on the next read."""
    if not tail.startswith("\x1b"):
        return False
    if len(tail) == 1:
        return True
    if len(tail) > _MAX_ESC_BUFFER:
        return False
    second = tail[1]
    if second == "[":
        return bool(_INCOMPLETE_CSI_RE.fullmatch(tail))
    if second == "]":
        return "\x07" not in tail and "\x1b\\" not in tail
    if second in "PX^_":
        return "\x1b\\" not in tail
    if second in " ()*+-./#":
        return len(tail) == 2
    return False


def _write_all(fd: int, data: bytes) -> None:
    """Write all bytes to ``fd``, handling partial writes and EINTR."""
    view = memoryview(data)
    written = 0
    while written < len(view):
        try:
            n = os.write(fd, view[written:])
            if n <= 0:
                break
            written += n
        except InterruptedError:
            continue


def _copy_winsize(src_fd: int, dst_fd: int) -> None:
    """Propagate terminal window size from ``src_fd`` to ``dst_fd`` when available."""
    try:
        winsize = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, b"\x00" * 8)
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


class PtyRedactor:
    """Stream-scrub PII and secrets from PTY byte output while preserving ANSI layout."""

    def __init__(
        self,
        *,
        extra_terms: Sequence[str] | None = None,
        check_enabled: Callable[[], bool] | None = None,
        enabled: bool = True,
    ) -> None:
        self._extra_terms = [t for t in (extra_terms or ()) if t]
        self._check_enabled = check_enabled
        self._enabled = bool(enabled)
        self._last_check = 0.0
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._esc_buf = ""
        self._tok_buf = ""

    def _is_active(self) -> bool:
        if self._check_enabled is None:
            return self._enabled
        now = time.monotonic()
        if now - self._last_check >= 0.25:
            try:
                self._enabled = bool(self._check_enabled())
            except Exception:
                pass
            self._last_check = now
        return self._enabled

    def has_pending(self) -> bool:
        """Return True when incomplete escape or trailing token bytes are buffered."""
        return bool(self._esc_buf or self._tok_buf)

    def _scrub_visible(self, text: str) -> str:
        if not text:
            return ""
        if not self._is_active():
            return text
        return redact_text(
            text,
            mask_fn=same_width_mask,
            extra_terms=self._extra_terms,
        )

    def _scrub_ansi(self, seq: str) -> str:
        if not self._is_active():
            return seq
        m = _OSC_CAPTURE_RE.fullmatch(seq)
        if not m:
            return seq
        code, payload, term = m.groups()
        if code not in _OSC_SCRUB_CODES or not payload:
            return seq
        scrubbed = redact_text(payload, extra_terms=self._extra_terms)
        return f"\x1b]{code};{scrubbed}{term}"

    def _emit_plain(self, segment: str, out: list[str], *, hold_trailing: bool) -> None:
        combined = self._tok_buf + segment
        self._tok_buf = ""
        if not combined:
            return
        if hold_trailing:
            m = _TRAILING_NONWS_RE.search(combined)
            if m:
                tail = m.group(1)
                if len(tail) <= _MAX_TOKEN_BUFFER:
                    prefix = combined[: m.start(1)]
                    if prefix:
                        out.append(self._scrub_visible(prefix))
                    self._tok_buf = tail
                    return
        out.append(self._scrub_visible(combined))

    def feed(self, data: bytes) -> bytes:
        """Process a raw PTY byte chunk and return scrubbed UTF-8 bytes."""
        if not data:
            return b""
        text = self._esc_buf + self._decoder.decode(data, final=False)
        self._esc_buf = ""
        if not text:
            return b""

        out: list[str] = []
        pos = 0
        n = len(text)
        while pos < n:
            m = _ANSI_TOKEN_RE.search(text, pos)
            if m is None:
                esc_idx = text.find("\x1b", pos)
                if esc_idx != -1:
                    tail = text[esc_idx:]
                    if _is_incomplete_escape_tail(tail):
                        if esc_idx > pos:
                            self._emit_plain(text[pos:esc_idx], out, hold_trailing=False)
                        elif self._tok_buf:
                            out.append(self._scrub_visible(self._tok_buf))
                            self._tok_buf = ""
                        self._esc_buf = tail
                        break
                    # Unrecognized lone/malformed ESC: emit up through ESC and continue.
                    self._emit_plain(text[pos : esc_idx + 1], out, hold_trailing=False)
                    pos = esc_idx + 1
                    continue
                self._emit_plain(text[pos:], out, hold_trailing=True)
                break

            if m.start() > pos:
                self._emit_plain(text[pos : m.start()], out, hold_trailing=False)
            elif self._tok_buf:
                out.append(self._scrub_visible(self._tok_buf))
                self._tok_buf = ""
            out.append(self._scrub_ansi(m.group(0)))
            pos = m.end()

        return "".join(out).encode("utf-8", errors="replace")

    def flush(self) -> bytes:
        """Flush any buffered UTF-8, trailing token, or incomplete escape bytes."""
        tail_decoded = self._decoder.decode(b"", final=True)
        out: list[str] = []
        if tail_decoded:
            out.append(self.feed_text_tail(tail_decoded))
        if self._tok_buf:
            out.append(self._scrub_visible(self._tok_buf))
            self._tok_buf = ""
        if self._esc_buf:
            out.append(self._esc_buf)
            self._esc_buf = ""
        return "".join(out).encode("utf-8", errors="replace")

    def feed_text_tail(self, tail: str) -> str:
        """Scrub a decoded final-flush string fragment."""
        if not tail:
            return ""
        combined = self._tok_buf + tail
        self._tok_buf = ""
        return self._scrub_visible(combined)


def _make_session_checker(session: str | None) -> Callable[[], bool]:
    """Return a cached redaction-state checker backed by ``redact.json`` mtime."""
    state_file = redact_state_path()
    last_mtime: float | None = None
    last_val = is_redacted(session)

    def _check() -> bool:
        nonlocal last_mtime, last_val
        if "PANEMOG_REDACT" in os.environ:
            return is_redacted(session)
        try:
            mtime = state_file.stat().st_mtime
        except OSError:
            mtime = -1.0
        if mtime != last_mtime:
            last_mtime = mtime
            last_val = is_redacted(session)
        return last_val

    return _check


def run_pty_redacted_proxy(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    session: str | None = None,
    extra_terms: Sequence[str] | None = None,
    stdin_fd: int | None = None,
    stdout_fd: int | None = None,
) -> int:
    """Spawn ``argv`` inside a child PTY and scrub PII/secrets from its output live."""
    if not argv:
        return 127

    in_fd = sys.stdin.fileno() if stdin_fd is None else stdin_fd
    out_fd = sys.stdout.fileno() if stdout_fd is None else stdout_fd
    child_env = os.environ.copy() if env is None else dict(env)

    master_fd, slave_fd = pty.openpty()
    _copy_winsize(in_fd, slave_fd)

    pid = os.fork()
    if pid == 0:
        try:
            os.close(master_fd)
            os.setsid()
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            except OSError:
                pass
            os.dup2(slave_fd, 0)
            os.dup2(slave_fd, 1)
            os.dup2(slave_fd, 2)
            if slave_fd > 2:
                os.close(slave_fd)
            os.execvpe(argv[0], argv, child_env)
        except Exception:
            os._exit(127)

    os.close(slave_fd)

    orig_termios: list[Any] | None = None
    if os.isatty(in_fd):
        try:
            orig_termios = termios.tcgetattr(in_fd)
            tty.setraw(in_fd)
        except termios.error:
            orig_termios = None

    winch_pending = False
    prev_winch = None
    try:
        prev_winch = signal.getsignal(signal.SIGWINCH)

        def _on_winch(_signum: int, _frame: Any) -> None:
            nonlocal winch_pending
            winch_pending = True

        signal.signal(signal.SIGWINCH, _on_winch)
    except ValueError:
        prev_winch = None

    redactor = PtyRedactor(
        extra_terms=extra_terms,
        check_enabled=_make_session_checker(session),
        enabled=is_redacted(session),
    )

    watch_stdin = True
    try:
        while True:
            if winch_pending:
                winch_pending = False
                _copy_winsize(in_fd, master_fd)

            read_fds = [master_fd]
            if watch_stdin:
                read_fds.append(in_fd)
            timeout = _PENDING_FLUSH_TIMEOUT if redactor.has_pending() else _IDLE_SELECT_TIMEOUT
            try:
                ready, _, _ = select.select(read_fds, [], [], timeout)
            except InterruptedError:
                continue

            if not ready:
                if redactor.has_pending():
                    flushed = redactor.flush()
                    if flushed:
                        _write_all(out_fd, flushed)
                continue

            if watch_stdin and in_fd in ready:
                try:
                    in_data = os.read(in_fd, 4096)
                except OSError:
                    in_data = b""
                if not in_data:
                    watch_stdin = False
                else:
                    _write_all(master_fd, in_data)

            if master_fd in ready:
                try:
                    out_data = os.read(master_fd, 16384)
                except OSError as exc:
                    if exc.errno == errno.EIO:
                        out_data = b""
                    else:
                        raise
                if not out_data:
                    break
                scrubbed = redactor.feed(out_data)
                if scrubbed:
                    _write_all(out_fd, scrubbed)

        tail = redactor.flush()
        if tail:
            _write_all(out_fd, tail)
    finally:
        if prev_winch is not None:
            try:
                signal.signal(signal.SIGWINCH, prev_winch)
            except ValueError:
                pass
        if orig_termios is not None:
            try:
                termios.tcsetattr(in_fd, termios.TCSADRAIN, orig_termios)
            except termios.error:
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass

    _, status = os.waitpid(pid, 0)
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return 1
