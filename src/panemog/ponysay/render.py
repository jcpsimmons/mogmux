"""Pure-Python renderer for ponysay ``.pony`` templates and ``.say`` balloons.

Output is byte-compatible with ``ponysay-rust`` (jcpsimmons/ponysay-rust) when
that binary writes to a pipe, for a single literal message with the default
cowsay balloon and the default 65-column wrap.

Pony template format, in short:

* An optional metadata header between two ``$$$`` lines.
* ``$balloon<spec>$`` marks where the speech balloon goes. ``<spec>`` is
  ``WIDTH[,HEIGHT]`` or ``LEFT{l,c,r}RIGHT[,HEIGHT]``.
* ``$\\$``, ``$/$`` and ``$X$`` are balloon tail glyphs taken from the style.
* ``$name=value$`` defines a variable, ``$name$`` expands it, ``$$`` is a
  literal dollar.
* Everything else is artwork, including raw ANSI SGR escapes.

A balloon on the first source row inserts rows above the art; anywhere else
it is painted over the art on the rows that follow.
"""

from __future__ import annotations

import json
import random
import re
import unicodedata
from functools import lru_cache
from importlib import resources
from typing import Iterator

RESET = "\x1b[0m"
MAX_DIMENSION = 16_384
DEFAULT_WRAP = 65

_ASSETS = resources.files("panemog.ponysay").joinpath("assets")

_STYLE_KEYS = (
    "\\", "/", "X", "ww", "ee", "nw", "nnw", "n", "nne", "ne", "nee", "e",
    "see", "se", "sse", "s", "ssw", "sw", "sww", "w", "nww",
)
_SINGLE_ROW_KEYS = ("\\", "/", "X", "ww", "ee", "nee", "e", "see", "sww", "w", "nww")
_NORTH = ("nw", "nnw", "n", "nne", "ne")
_SOUTH = ("sw", "ssw", "s", "sse", "se")

_THINK_STYLE = (
    "/:o\n\\:o\nX:o\nn:_\ns:-\nw:( \ne: )\nww:( \nee: )\nnw: _\nne:_ \nsw: -\n"
    "se:- \nnnw:_\nnne:_\nssw:-\nsse:-\nnww:( \nnee: )\nsww:( \nsee: )\n"
)


class PonyError(ValueError):
    """A pony template, balloon style, or pony name could not be used."""


# --------------------------------------------------------------------------
# Terminal cell widths and tokenising
# --------------------------------------------------------------------------

# Escape sequences, as terminals delimit them: CSI runs to its final byte;
# OSC/DCS/APC/PM run to BEL or ST; Linux-console palette (ESC ] P + 7 hex)
# and reset (ESC ] R) have no terminator; any other ESC eats one character.
_ESCAPE_RE = re.compile(
    r"\x1b(?:"
    r"\[[^\x40-\x7e]*[\x40-\x7e]?"
    r"|\]P[\s\S]{0,7}"
    r"|\]R"
    r"|[\]P_^][\s\S]*?(?:\x07|\x1b\\|\Z)"
    r"|[\s\S]?"
    r")"
)
# --no-color stripping is slightly stricter about which terminators count.
_STRIP_RE = re.compile(
    r"\x1b(?:"
    r"\[[^\x40-\x7e]*[\x40-\x7e]?"
    r"|\]P[\s\S]{0,7}"
    r"|\]R"
    r"|\][\s\S]*?(?:\x07|\x1b\\|\Z)"
    r"|[P_^][\s\S]*?(?:\x1b\\|\Z)"
    r"|[\s\S]?"
    r")"
)
_SGR_PARAM_RE = re.compile(r"\+?[0-9]+")


@lru_cache(maxsize=4096)
def _char_width(ch: str) -> int:
    cp = ord(ch)
    if cp < 0x7F:
        return 1
    if ch == "­":
        return 1
    if 0x1160 <= cp <= 0x11FF or cp in (0x200B, 0x2060):
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def _is_control(ch: str) -> bool:
    return unicodedata.category(ch) == "Cc"


def _is_zero_width(ch: str) -> bool:
    cp = ord(ch)
    if cp < 0x300:
        return False
    return _char_width(ch) == 0 or 0x1F3FB <= cp <= 0x1F3FF or 0xFE00 <= cp <= 0xFE0F


def _cluster_width(text: str) -> int:
    if len(text) == 1:
        return _char_width(text)
    first = ord(text[0])
    if 0x1F1E6 <= first <= 0x1F1FF and len(text) >= 2 and 0x1F1E6 <= ord(text[1]) <= 0x1F1FF:
        return 2
    if "‍" in text or "️" in text:
        return 2
    return sum(_char_width(c) for c in text)


def _glyphs(text: str) -> Iterator[tuple[str, int]]:
    """Split plain text into grapheme-ish clusters with their cell widths."""
    n = len(text)
    i = 0
    while i < n:
        first = text[i]
        j = i + 1
        if first > "\x7f" or (j < n and text[j] > "˿"):
            if not _is_control(first):
                join_next = False
                regional = 0x1F1E6 <= ord(first) <= 0x1F1FF
                while j < n:
                    nxt = text[j]
                    if _is_control(nxt):
                        break
                    flag = regional and 0x1F1E6 <= ord(nxt) <= 0x1F1FF
                    if not _is_zero_width(nxt) and not join_next and not flag:
                        break
                    join_next = nxt == "‍"
                    regional = False
                    j += 1
        piece = text[i:j]
        yield piece, _cluster_width(piece)
        i = j


def _tokens(text: str) -> Iterator[tuple[bool, str, int]]:
    """Yield ``(is_escape, text, width)`` tokens; escapes have width 0."""
    pos = 0
    for m in _ESCAPE_RE.finditer(text):
        if m.start() > pos:
            for g, w in _glyphs(text[pos : m.start()]):
                yield False, g, w
        yield True, m.group(), 0
        pos = m.end()
    if pos < len(text):
        for g, w in _glyphs(text[pos:]):
            yield False, g, w


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences (what ``ponysay --no-color`` does)."""
    if "\x1b" not in text:
        return text
    return _STRIP_RE.sub("", text)


def visible_width(text: str) -> int:
    """Terminal columns occupied by *text*, ignoring escape sequences."""
    if "\x1b" in text:
        text = _ESCAPE_RE.sub("", text)
    if text.isascii():
        return len(text)
    return sum(w for _g, w in _glyphs(text))


class _AnsiState:
    """Tracks the SGR codes in effect so they can be re-applied after a reset."""

    __slots__ = ("codes",)

    def __init__(self, codes: list[str] | None = None) -> None:
        self.codes: list[str] = list(codes) if codes else []

    def copy(self) -> "_AnsiState":
        return _AnsiState(self.codes)

    def feed(self, code: str) -> None:
        if not (code.startswith("\x1b[") and code.endswith("m")):
            return
        params = code[2:-1].split(";")
        i = 0
        while i < len(params):
            raw = params[i]
            p = int(raw) if _SGR_PARAM_RE.fullmatch(raw) else 0
            if p > 0xFFFF:
                p = 0
            if p == 0:
                self.codes.clear()
            if p in (38, 48, 58) and i + 1 < len(params):
                i += {"2": 4, "5": 2}.get(params[i + 1], 0)
            i += 1
        self.codes.append(code)

    def restore(self) -> str:
        return RESET + "".join(self.codes)


# --------------------------------------------------------------------------
# Balloon styles
# --------------------------------------------------------------------------


class BalloonStyle:
    def __init__(self, raw: str) -> None:
        fields: dict[str, list[str]] = {}
        last: str | None = None
        for index, line in enumerate(raw.split("\n"), start=1):
            if line.endswith("\r"):
                line = line[:-1]
            if not line:
                continue
            if ":" not in line:
                raise PonyError(f"invalid balloon style line {index}: expected key:value")
            key, value = line.split(":", 1)
            if not key:
                if last is None:
                    raise PonyError(f"balloon continuation without a key on line {index}")
                key = last
            elif key not in _STYLE_KEYS:
                raise PonyError(f"unknown balloon style key: {key}")
            fields.setdefault(key, []).append(value)
            last = key
        for key in _STYLE_KEYS:
            if key not in fields:
                raise PonyError(f"balloon style is missing {key}:")
        for group in (_NORTH, _SOUTH):
            count = len(fields[group[2]])
            if any(len(fields[k]) != count for k in group):
                raise PonyError(f"balloon {group[2]} border parts have inconsistent row counts")
        for key in _SINGLE_ROW_KEYS:
            if len(fields[key]) != 1:
                raise PonyError(f"balloon {key}: must have exactly one row")

        def edge(keys: tuple[str, ...]) -> int:
            return max((visible_width(s) for k in keys for s in fields[k]), default=0)

        self.fields = fields
        self.min_width = edge(("nw", "nww", "w", "sww", "sw", "ww")) + edge(
            ("ne", "nee", "e", "see", "se", "ee")
        )
        if self.min_width > MAX_DIMENSION:
            raise PonyError("balloon style is too wide")

    def one(self, key: str) -> str:
        return self.fields[key][0]

    def _border(self, out: list[str], keys: tuple[str, ...], width: int, prefix: str) -> None:
        for row in range(len(self.fields[keys[2]])):
            f = [self.fields[k][row] for k in keys]
            outer = visible_width(f[0]) + visible_width(f[4])
            inner = visible_width(f[1]) + visible_width(f[3])
            if outer + inner <= width:
                out.append(f"{prefix}{f[0]}{f[1]}{_fill(f[2], width - outer - inner)}{f[3]}{f[4]}")
            else:
                out.append(f"{prefix}{f[0]}{_fill(f[2], max(0, width - outer))}{f[4]}")

    def make(self, message: str, spec: "_BalloonSpec", left: int, wrap: int | None) -> list[str]:
        if wrap is not None:
            wrap = max(8, max(0, max(0, wrap - self.min_width) - left))
        rows = _wrap_message(message, wrap)
        top_h = len(self.fields["n"])
        bottom_h = len(self.fields["s"])
        while len(rows) + top_h + bottom_h < spec.height:
            rows.append("")
        msg_w = max((visible_width(r) for r in rows), default=0)
        width = max(spec.width, msg_w + self.min_width)
        if width > MAX_DIMENSION:
            raise PonyError(f"rendered balloon exceeds {MAX_DIMENSION} columns")
        extra_left = spec.inner_left
        if spec.justify is not None:
            actual = msg_w + self.min_width
            if actual > spec.width:
                if spec.justify == "r":
                    extra_left -= actual - spec.width
                elif spec.justify == "c":
                    extra_left -= (actual - spec.width) // 2
                extra_left = max(0, extra_left)
                if spec.justify != "r" and wrap is not None and extra_left + actual > wrap:
                    extra_left -= max(0, actual - wrap)
        prefix = " " * max(0, extra_left)

        out: list[str] = []
        self._border(out, _NORTH, width, prefix)
        count = len(rows)
        state = _AnsiState()
        for i, msg in enumerate(rows):
            if count == 1:
                west, east = "ww", "ee"
            elif i == 0:
                west, east = "nww", "nee"
            elif i == count - 1:
                west, east = "sww", "see"
            else:
                west, east = "w", "e"
            w_s, e_s = self.one(west), self.one(east)
            pad = max(0, width - (visible_width(msg) + visible_width(w_s) + visible_width(e_s)))
            begin = state.restore()
            if "\x1b" in msg:
                for m in _ESCAPE_RE.finditer(msg):
                    state.feed(m.group())
            out.append(f"{prefix}{w_s}{begin}{msg}{RESET}{' ' * pad}{e_s}")
        self._border(out, _SOUTH, width, prefix)
        return out


def _fill(pattern: str, width: int) -> str:
    size = visible_width(pattern)
    if size == 0:
        return " " * width
    return pattern * (width // size) + " " * (width % size)


class _BalloonSpec:
    __slots__ = ("width", "height", "inner_left", "justify")

    def __init__(self, raw: str) -> None:
        def dim(s: str) -> int:
            if not s:
                return 0
            if not _SGR_PARAM_RE.fullmatch(s):
                raise PonyError(f"invalid balloon dimensions: {s}")
            v = int(s)
            if v > MAX_DIMENSION:
                raise PonyError(f"balloon dimension exceeds {MAX_DIMENSION}: {s}")
            return v

        width_s, _, height_s = raw.partition(",")
        self.height = dim(height_s)
        self.inner_left = 0
        self.justify: str | None = None
        m = re.search(r"[lcr]", width_s)
        if m:
            self.inner_left = dim(width_s[: m.start()])
            right = dim(width_s[m.start() + 1 :])
            if right < self.inner_left:
                raise PonyError("balloon's right bound is smaller than its left bound")
            self.width = right - self.inner_left
            self.justify = m.group()
        else:
            self.width = dim(width_s)


# --------------------------------------------------------------------------
# Message preparation and wrapping
# --------------------------------------------------------------------------


def _prepare_message(message: str, compact: bool = False) -> str:
    if "\t" in message:
        buf: list[str] = []
        col = 0
        for is_esc, text, w in _tokens(message):
            if is_esc:
                buf.append(text)
            elif text == "\n":
                buf.append("\n")
                col = 0
            elif text == "\t":
                n = 8 - col % 8
                buf.append(" " * n)
                col += n
            else:
                buf.append(text)
                col += w
        message = "".join(buf)
    lines = message.split("\n")
    indent = min(len(ln) - len(ln.lstrip(" ")) for ln in lines)
    result = "\n".join(ln[indent:].rstrip(" ") for ln in lines)
    if not compact:
        return result
    paragraphs: list[str] = []
    para: list[str] = []
    for line in result.splitlines():
        if not line.strip():
            if para:
                paragraphs.append(" ".join(para))
                para = []
        else:
            para.extend(line.split())
    if para:
        paragraphs.append(" ".join(para))
    return "\n\n".join(paragraphs)


def _wrap_message(message: str, limit: int | None) -> list[str]:
    if limit is None:
        return message.split("\n")
    out: list[str] = []
    for source in message.split("\n"):
        toks = list(_tokens(source))
        indent = 0
        for _e, t, _w in toks:
            if t != " ":
                break
            indent += 1
        indent = min(indent, max(0, limit - 1))
        row = ""
        col = 0
        idx = 0
        pending = ""
        n = len(toks)
        while idx < n:
            if toks[idx][1] == " " and not toks[idx][0]:
                pending += " "
                idx += 1
                continue
            begin = idx
            while idx < n and not (toks[idx][1] == " " and not toks[idx][0]):
                idx += 1
            word = toks[begin:idx]
            word_w = sum(w for _e, _t, w in word)
            if col > indent and col + len(pending) + word_w > limit:
                out.append(row)
                row = " " * indent
                col = indent
                pending = ""
            if col + len(pending) < limit:
                row += pending
                col += len(pending)
            pending = ""
            pos = 0
            remaining = word_w
            while pos < len(word):
                _e, text, w = word[pos]
                if w > 0 and col + remaining > limit and col > indent:
                    room = max(0, limit - col)
                    if room <= w:
                        if room > 0:
                            row += "-"
                        out.append(row)
                        row = " " * indent
                        col = indent
                        continue
                if text != "­":
                    row += text
                    col += w
                remaining = max(0, remaining - w)
                pos += 1
        out.append(row.rstrip(" "))
    return out


# --------------------------------------------------------------------------
# Template parsing and rendering
# --------------------------------------------------------------------------


def _strip_metadata(pony: str) -> tuple[str, int, int]:
    if not pony.startswith("$$$\n"):
        return pony, 0, 0
    rest = pony[4:]
    if rest.startswith("$$$\n"):
        meta, body = "", rest[4:]
    elif "\n$$$\n" in rest:
        meta, body = rest.split("\n$$$\n", 1)
    elif rest.endswith("\n$$$"):
        meta, body = rest[:-4], ""
    else:
        raise PonyError("unterminated pony metadata: expected a closing $$$ line")
    top = bottom = 0
    for line in meta.split("\n"):
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key in ("BALLOON TOP", "BALLOON BOTTOM") and value:
            if not _SGR_PARAM_RE.fullmatch(value):
                raise PonyError(f"invalid {key} metadata: {value}")
            if key == "BALLOON TOP":
                top = int(value)
            else:
                bottom = int(value)
    return body, top, bottom


def metadata(pony: str) -> dict[str, str]:
    """Return the ``KEY: value`` pairs from a pony's ``$$$`` header."""
    out: dict[str, str] = {}
    if not pony.startswith("$$$\n"):
        return out
    head = pony[4:].split("\n$$$", 1)[0]
    for line in head.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            out[key.strip()] = value.strip()
    return out


_TEXT, _LINK, _BALLOON = 0, 1, 2


def _parse_template(body: str, style: BalloonStyle, pony_only: bool) -> list[tuple[int, object]]:
    parts: list[tuple[int, object]] = []
    variables: dict[str, str] = {}
    offset = 0
    n = len(body)
    while offset < n:
        start = body.find("$", offset)
        if start < 0:
            parts.append((_TEXT, body[offset:]))
            break
        if start > offset:
            parts.append((_TEXT, body[offset:start]))
        end = body.find("$", start + 1)
        if end < 0:
            line = body.count("\n", 0, start) + 1
            raise PonyError(f"unterminated pony macro on line {line}")
        name = body[start + 1 : end]
        if "=" in name:
            key, value = name.split("=", 1)
            if not key or "\n" in key:
                raise PonyError("pony variable definitions need a nonempty, single-line name")
            variables[key] = value
        elif not name:
            parts.append((_TEXT, "$"))
        elif name in variables:
            parts.append((_TEXT, variables[name]))
        elif name.startswith("balloon"):
            parts.append((_BALLOON, _BalloonSpec(name[len("balloon") :])))
        elif name in ("\\", "/", "X"):
            parts.append((_TEXT, " ") if pony_only else (_LINK, style.one(name)))
        else:
            raise PonyError(f"unknown pony macro ${name}$")
        offset = end + 1
    return parts


def _clip(text: str, width: int) -> str:
    out: list[str] = []
    col = 0
    clipped = False
    for is_esc, t, w in _tokens(text):
        if is_esc:
            out.append(t)
            continue
        if not clipped and col + w <= width:
            out.append(t)
        else:
            clipped = True
        col += w
    return "".join(out)


def _overlay(original: str, column: int, replacement: str, initial: _AnsiState) -> str:
    end = column + visible_width(replacement)
    prefix: list[str] = []
    suffix: list[str] = []
    state = initial.copy()
    x = 0
    for is_esc, t, w in _tokens(original):
        if is_esc:
            if x < column:
                prefix.append(t)
                state.feed(t)
            elif x < end:
                state.feed(t)
            else:
                suffix.append(t)
            continue
        if x + w <= column:
            prefix.append(t)
        elif x < column:
            prefix.append(" " * (column - x))
        if x >= end:
            suffix.append(t)
        elif x + w > end:
            suffix.append(" " * (x + w - end))
        x += w
    if x < column:
        prefix.append(" " * (column - x))
    return f"{''.join(prefix)}{RESET}{replacement}{state.restore()}{''.join(suffix)}"


def _split_art(text: str) -> Iterator[tuple[int, str]]:
    """Yield (kind, text) chunks: 0 = plain run, 1 = escape, 2 = newline, 3 = tab."""
    pos = 0
    for m in _ART_SPLIT_RE.finditer(text):
        if m.start() > pos:
            yield 0, text[pos : m.start()]
        g = m.group()
        yield (2 if g == "\n" else 3 if g == "\t" else 1), g
        pos = m.end()
    if pos < len(text):
        yield 0, text[pos:]


_ART_SPLIT_RE = re.compile(r"\n|\t|" + _ESCAPE_RE.pattern)


def render_template(
    pony: str,
    message: str,
    *,
    wrap: int | None = DEFAULT_WRAP,
    think: bool = False,
    pony_only: bool = False,
    width: int | None = None,
    balloon: str | None = None,
    compact: bool = False,
) -> str:
    """Render raw ``.pony`` text with *message*. ANSI colour is preserved."""
    if wrap is not None and wrap > MAX_DIMENSION:
        raise PonyError(f"wrap width exceeds {MAX_DIMENSION} columns")
    pony = pony.replace("\r\n", "\n")
    body, trim_top, trim_bottom = _strip_metadata(pony)
    style = BalloonStyle(balloon) if balloon is not None else default_style(think)
    message = _prepare_message(message, compact)
    parts = _parse_template(body, style, pony_only)

    lines: list[str] = [""]
    line_states: list[_AnsiState] = [_AnsiState()]
    state = _AnsiState()
    source_row = 0
    overlays: list[tuple[int, int, str]] = []

    for kind, payload in parts:
        if kind == _TEXT:
            for ck, chunk in _split_art(payload):  # type: ignore[arg-type]
                if ck == 0:
                    lines[-1] += chunk
                elif ck == 1:
                    lines[-1] += chunk
                    state.feed(chunk)
                elif ck == 2:
                    source_row += 1
                    lines.append("")
                    line_states.append(state.copy())
                else:
                    lines[-1] += " " * (8 - visible_width(lines[-1]) % 8)
        elif kind == _LINK:
            lines[-1] += RESET + payload + state.restore()  # type: ignore[operator]
        else:
            if pony_only:
                continue
            column = visible_width(lines[-1])
            rows = style.make(message, payload, column, wrap)  # type: ignore[arg-type]
            start_row = len(lines) - 1
            restore = state.restore()
            lines[-1] += RESET + rows[0] + restore
            if source_row == 0:
                pad = " " * column
                for row in rows[1:]:
                    lines.append(f"{pad}{RESET}{row}{restore}")
                    line_states.append(state.copy())
            else:
                for offset, row in enumerate(rows[1:], start=1):
                    overlays.append((start_row + offset, column, row))

    for row, column, text in overlays:
        while len(lines) <= row:
            lines.append("")
            line_states.append(state.copy())
        lines[row] = _overlay(lines[row], column, text, line_states[row])

    trailing_newline = bool(lines) and lines[-1] == ""
    if trailing_newline:
        lines.pop()
    if pony_only:
        end = max(0, len(lines) - trim_bottom)
        lines = lines[min(trim_top, end) : end]
    if width is not None:
        lines = [_clip(ln, width) for ln in lines]
    output = "\n".join(lines)
    if trailing_newline and lines:
        output += "\n"
    return output


@lru_cache(maxsize=2)
def default_style(think: bool = False) -> BalloonStyle:
    if think:
        return BalloonStyle(_THINK_STYLE)
    raw = _ASSETS.joinpath("balloons", "cowsay.say").read_text(encoding="utf-8")
    return BalloonStyle(raw)


# --------------------------------------------------------------------------
# Bundled pony assets
# --------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _aliases() -> dict[str, str]:
    data = _ASSETS.joinpath("aliases.json").read_text(encoding="utf-8")
    return dict(json.loads(data))


@lru_cache(maxsize=1)
def list_ponies() -> tuple[str, ...]:
    """All bundled pony names (aliases included), sorted like ``ponysay -l``."""
    names = {
        entry.name[: -len(".pony")]
        for entry in _ASSETS.joinpath("ponies").iterdir()
        if entry.name.endswith(".pony") and not entry.name.startswith(".")
    }
    names.update(_aliases())
    return tuple(sorted(names, key=lambda n: (n + ".pony").encode("utf-8")))


def load_pony(name: str) -> str:
    """Return the raw ``.pony`` template for a bundled pony name or alias."""
    if name.endswith(".pony"):
        name = name[: -len(".pony")]
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise PonyError(f"pony {name!r} not found")
    real = _aliases().get(name, name)
    path = _ASSETS.joinpath("ponies", f"{real}.pony")
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError) as exc:
        raise PonyError(f"pony {name!r} not found") from exc


def render(
    message: str,
    *,
    pony: str | None = None,
    color: bool = True,
    width: int | None = None,
    wrap: int | None = DEFAULT_WRAP,
    think: bool = False,
    rng: random.Random | None = None,
) -> str:
    """Render *message* in a speech balloon over a bundled pony.

    ``pony`` picks a pony by name (aliases allowed); ``None`` picks one at
    random from :func:`list_ponies` using ``rng``. ``width`` clips every line
    to that many terminal columns (``None`` = no clipping, which is what
    ``ponysay`` does when writing to a pipe). ``wrap`` is the total balloon
    width (default 65). The result always ends with a newline.
    """
    if pony is None:
        pony = (rng or random).choice(list_ponies())
    out = render_template(load_pony(pony), message, wrap=wrap, think=think, width=width)
    if not color:
        out = strip_ansi(out)
    if not out.endswith("\n"):
        out += "\n"
    return out
