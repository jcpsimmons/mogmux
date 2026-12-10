"""Tests for the bundled pure-Python ponysay renderer."""

from __future__ import annotations

import hashlib
import random
import time
import unittest

from mogmux import ponysay
from mogmux.ponysay.render import _prepare_message, _wrap_message, render_template, visible_width

MESSAGE = "welcome to mogmux. i love you."

# sha256 of `ponysay -f NAME [--no-color] -- MESSAGE` from ponysay-rust 4.1.0
# writing to a pipe (no terminal clipping). Covers top, bottom ("BALLOON:
# bottom"), interior ("regular"/"2") balloons and symlink aliases.
GOLDEN = {
    ("twilight", True): "c5394a3ea4eda41e58b754644117ee12768d93baefea69e2d6ddeb9708feee19",
    ("twilight", False): "3288d9ad5bce45161cb81c98a4088e76ed638b9094d077942db059cef221888b",
    ("peachbottom", True): "5b935ec519ab9065e684c93a8431369741664705416ec5ec851dc55b1d4cbcf8",
    ("peachbottom", False): "ae54d1994e71110d233eadb890ed38e20b4f274b0940849f3306a0b840f4f8d6",
    ("tirek", True): "aba71ea19f4044a110f25f9f5b4b4965ec221ecea366e8c35e5cf4b7fcb20a71",
    ("tirek", False): "3586200db96018326423449cb3a4223c7be8daa2f75f4b1665d9de5a8a054525",
    ("fluttershybathang", True): "fc0ffcee13448268e8c2e3102dbdb81579341cb2104eddf891df3ec7f0d2f0d0",
    ("fluttershybathang", False): "38c8aecc8901360d9cb7702352b3d0a7c2ba1da3c22520b1187ebfa42776114f",
    ("twilightrage", True): "c9ee3226dc17908f39d2f138448627f04b9decbfb91b0c5822b8321695e67d3d",
    ("twilightrage", False): "ad060ffc9072d3c7b6cffcb5607ddd4510d07bffb20afe12fa6731ae386a0485",
    ("strawberrycream", True): "f93107f9f2e8cb7bbc1508a33ccba2d1dd016e78d163d72b25c4a60a1f28a89c",
    ("strawberrycream", False): "b784164a6b7a0e348ac63d6a4d8d34395f2f9346e908d92d242cb715a5b03d09",
    ("marble", True): "2cb1546af3699bb5a86dd0da7a0a7ecbfb4fa5cb15ad6543131d21a3fcc32a86",
    ("marble", False): "5244638ee455359bc5557bc1105a683acc6bbb65e709f54aeae60f51d230fce5",
    ("royalpin", True): "0477773c79ce20333ea44f65269b492ce4cf41bd47b59bb042cb6ac0015e958d",
    ("royalpin", False): "16ab092d98ceddec9f203ece6d70a90b39caf85afed320bdab676b060efcbcea",
}


def plain(text: str) -> str:
    return ponysay.strip_ansi(text)


def unwrapped(pony: str, message: str, **kw: object) -> str:
    return render_template(pony, message, wrap=None, **kw)  # type: ignore[arg-type]


class GoldenParityTests(unittest.TestCase):
    def test_matches_ponysay_rust_byte_for_byte(self) -> None:
        for (name, color), digest in GOLDEN.items():
            with self.subTest(pony=name, color=color):
                out = ponysay.render(MESSAGE, pony=name, color=color)
                self.assertEqual(hashlib.sha256(out.encode("utf-8")).hexdigest(), digest)

    def test_every_bundled_pony_renders(self) -> None:
        names = ponysay.list_ponies()
        self.assertEqual(len(names), 475)
        self.assertEqual(list(names), sorted(names, key=lambda n: (n + ".pony").encode()))
        for name in names:
            out = ponysay.render(MESSAGE, pony=name)
            self.assertIn(MESSAGE, plain(out), name)
            self.assertNotIn("$balloon", out, name)
            self.assertNotIn("$$$", out, name)
            self.assertTrue(out.endswith("\n"))

    def test_aliases_resolve_to_their_target(self) -> None:
        self.assertIn("marble", ponysay.list_ponies())
        self.assertEqual(ponysay.load_pony("marble"), ponysay.load_pony("inky"))
        self.assertEqual(ponysay.load_pony("royalpin.pony"), ponysay.load_pony("royalpin"))
        for bad in ("nope", "../COPYING", "", ".hidden"):
            with self.assertRaises(ponysay.PonyError):
                ponysay.load_pony(bad)

    def test_random_pick_uses_rng_and_render_is_fast(self) -> None:
        a = ponysay.render(MESSAGE, rng=random.Random(7))
        b = ponysay.render(MESSAGE, rng=random.Random(7))
        self.assertEqual(a, b)
        ponysay.render(MESSAGE, pony="twilight")  # warm caches
        start = time.perf_counter()
        for _ in range(10):
            ponysay.render(MESSAGE, pony="twilight")
        self.assertLess((time.perf_counter() - start) / 10, 0.05)

    def test_width_clips_lines_to_terminal_columns(self) -> None:
        out = ponysay.render(MESSAGE, pony="twilight", width=20)
        self.assertTrue(all(visible_width(ln) <= 20 for ln in out.splitlines()))
        self.assertIn("\x1b[", out)


class FormatTests(unittest.TestCase):
    def test_default_single_and_multiline_balloon_geometry(self) -> None:
        self.assertEqual(plain(unwrapped("$balloon$", "hi")), " ____ \n< hi >\n ---- ")
        self.assertEqual(
            plain(unwrapped("$balloon$", "one\ntwo")),
            " _____ \n/ one \\\n\\ two /\n ----- ",
        )

    def test_messages_are_literal(self) -> None:
        msg = r"C:\new\path $balloon$ $(touch /tmp/nope) 'q' \u1234"
        out = plain(unwrapped("$balloon$\n $\\$\nPONY\n", msg))
        self.assertIn(msg, out)
        self.assertTrue(out.endswith(" \\\nPONY\n"))

    def test_top_bottom_and_embedded_balloons(self) -> None:
        self.assertEqual(
            plain(unwrapped("  $balloon$\n  $\\$\npony", "hi")),
            "   ____ \n  < hi >\n   ---- \n  \\\npony",
        )
        self.assertEqual(
            plain(unwrapped("pony\n$/$\n$balloon$\n", "hi")),
            "pony\n/\n ____ \n< hi >\n ---- ",
        )
        self.assertEqual(
            plain(unwrapped("pony\nab$balloon$TAIL\n01xxxxxxxxTAIL\n23xxxxxxxxTAIL\nend", "hi")),
            "pony\nab ____ TAIL\n01< hi >xxTAIL\n23 ---- xxTAIL\nend",
        )

    def test_variables_dollars_and_think(self) -> None:
        out = plain(unwrapped("$v=C:\\literal\\n$ $v$ $$ $\\$ $/$ $X$", "", think=True))
        self.assertEqual(out, " C:\\literal\\n $ o o o")

    def test_pony_only_drops_reserved_rows(self) -> None:
        pony = "$$$\nNAME: Example\nBALLOON TOP: 2\nBALLOON BOTTOM: 1\n$$$\n$balloon$\n$\\$\ncoloured pony\n$/$\n"
        self.assertEqual(unwrapped(pony, "ignored", pony_only=True), "coloured pony\n")
        self.assertEqual(ponysay.metadata(pony)["NAME"], "Example")

    def test_unicode_widths(self) -> None:
        self.assertEqual(visible_width("\x1b[31m界e\u0301🙂\x1b[0m"), 5)
        self.assertEqual(visible_width("\x1b]8;;https://example.org\x1b\\hello\x1b]8;;\x07"), 5)
        self.assertEqual(visible_width("▄▀█"), 3)

    def test_wrapping_and_message_prep(self) -> None:
        self.assertEqual(_wrap_message("abcdefghijklmno", 8), ["abcdefg-", "hijklmno"])
        out = plain(render_template("$balloon$", "hello world\n界界界界界界 e\u0301", wrap=14))
        self.assertTrue(all(visible_width(ln) <= 14 for ln in out.splitlines()), out)
        self.assertEqual(
            _prepare_message("  first   line\nsecond\n\n third paragraph  ", True),
            "first line second\n\nthird paragraph",
        )
        self.assertEqual(_prepare_message("界\tx", False), "界      x")

    def test_ansi_message_colours_resume_across_lines(self) -> None:
        out = unwrapped("$balloon$\n\x1b[32mPONY\x1b[0m", "\x1b[31mred\nred too")
        self.assertIn("\x1b[31mred too\x1b[0m", out)
        self.assertIn("\x1b[32mPONY\x1b[0m", out)

    def test_balloon_alignment_and_height(self) -> None:
        left = plain(unwrapped("$balloon4l12,6$", "hi"))
        self.assertEqual(len(left.splitlines()), 6)
        self.assertTrue(all(visible_width(ln) == 12 for ln in left.splitlines()))
        self.assertTrue(left.startswith("     ______ "))

    def test_malformed_templates_raise(self) -> None:
        for pony in (
            "$unknown$",
            "$balloonnope$",
            "$balloon2r1$",
            "$balloon1,2,3$",
            "$balloon999999999$",
            "$unclosed",
            "$$$\nNAME: no end",
            "$=bad$",
        ):
            with self.subTest(pony=pony), self.assertRaises(ponysay.PonyError):
                unwrapped(pony, "test")
        for balloon in (":bad", "n:value", "unknown:yes"):
            with self.subTest(balloon=balloon), self.assertRaises(ponysay.PonyError):
                render_template("$balloon$", "test", wrap=None, balloon=balloon)

    def test_strip_ansi_matches_no_color(self) -> None:
        self.assertEqual(
            ponysay.strip_ansi("\x1b[31mhello\x1b[0m \x1b]8;;https://example.org\x1b\\link\x1b]8;;\x1b\\"),
            "hello link",
        )
        self.assertEqual(ponysay.strip_ansi("\x1b]PA5FAF00\x1b[32mPONY\x1b]R tail"), "PONY tail")
        self.assertEqual(ponysay.strip_ansi("\x1bPpayload\x1b\\PONY"), "PONY")


if __name__ == "__main__":
    unittest.main()
