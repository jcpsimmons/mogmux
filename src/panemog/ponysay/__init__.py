"""Bundled ponysay renderer (pure Python, stdlib only).

The pony artwork and balloon style under ``assets/`` come from ponysay
(GPL-3.0-or-later) via jcpsimmons/ponysay-rust; see ``assets/README.md``.
"""

from panemog.ponysay.render import (
    PonyError,
    list_ponies,
    load_pony,
    metadata,
    render,
    render_template,
    strip_ansi,
    visible_width,
)

__all__ = [
    "PonyError",
    "list_ponies",
    "load_pony",
    "metadata",
    "render",
    "render_template",
    "strip_ansi",
    "visible_width",
]
