"""Tests for the bundled pure-Python ponysay renderer."""

from __future__ import annotations

import hashlib
import random
import time
import unittest

from panemog import ponysay
from panemog.ponysay.render import _prepare_message, _wrap_message, render_template, visible_width

MESSAGE = "welcome to panemog. i love you."

# sha256 of `ponysay -f NAME [--no-color] -- MESSAGE` from ponysay-rust 4.1.0
# writing to a pipe (no terminal clipping). Covers top, bottom ("BALLOON:
# bottom"), interior ("regular"/"2") balloons and symlink aliases.
GOLDEN = {
    ("twilight", True): "cbc867e3c548b9ebab32293dbe56fe934b7648bf914d2b060cb441337d71e28f",
    ("twilight", False): "2978a52a8e425e6d7e99783c4ca52757810fd7e31e36c6c60b3e40f96c71c601",
    ("peachbottom", True): "c478b14f930c7e6c1d9a8c37c897f8d27b3fc78326ebe59d2a6ff1fb948b3186",
    ("peachbottom", False): "d6e4d219946adb2db271960b619f4670839b8435b809ff93503b7bc662a7f8ae",
    ("tirek", True): "81d2d68b934d88c4f344a3cb0d4832d863be36bd8bd7cc40ca723fdd2d36715c",
    ("tirek", False): "4aeb2a45f2a78be56f915b956407e114fac44a3e643be4dfac0598921442c94b",
    ("fluttershybathang", True): "0f5565533e177a420d334eb03c07edd9793c7d64c2311bdd57fed2825542cf58",
    ("fluttershybathang", False): "70b47910b5fe8c19ddadabd7cb1ba8c88ddfaa7d503add905a9661a873c6b3a6",
    ("twilightrage", True): "89ef5ff85be6e3b422c15e1e1493a415accbe60f78f203a180a9160681ba3fa8",
    ("twilightrage", False): "2ee881d0e0fab5fdb565928cc666ab798b506440d4078afc7c303ffab2151af2",
    ("strawberrycream", True): "2baf37a9a05935b3a162200408b2b71b6e2d9ffb5275950ed8af12f856a6115e",
    ("strawberrycream", False): "d90a2a14701696dd1957056bb17072dc5eb139b15e8a041434f4eac652c9f2ea",
    ("marble", True): "4c7f74491ae1910cd86e8cfdbeb13d4606d9ca3aeebed18cc862ed5c24be9443",
    ("marble", False): "cee682eb8e584cc0382a4a2506385f718506c3d0a504a7d38d080010a69c9dc5",
    ("royalpin", True): "1b88fd69bf23d8b03adecc8895e4bc3e4ba844ebdeb7393953b57547abb22a85",
    ("royalpin", False): "4984eda9dad281435611d04d937aab847eb9b160d57c5bbf39bb63d539b93833",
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
