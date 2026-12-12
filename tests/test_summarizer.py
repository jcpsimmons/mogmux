import unittest

from panemog.summarizer import clean_words, heuristic_title, parse_summary_reply


class SummarizerTests(unittest.TestCase):
    def test_clean_words_limits_and_strips(self) -> None:
        self.assertEqual(clean_words('  "Fix Auth Bug!"  '), "fix auth bug")
        self.assertEqual(
            clean_words("one two three four five", max_words=3, max_chars=24),
            "one two three",
        )
        self.assertEqual(
            clean_words("superlongfirstword second third", max_words=3, max_chars=18),
            "superlongfirstword",
        )

    def test_parse_summary_reply(self) -> None:
        self.assertIsNone(parse_summary_reply("KEEP", has_existing_title=True))
        self.assertIsNone(parse_summary_reply("keep.", has_existing_title=True))
        self.assertEqual(
            parse_summary_reply("NEW: Pharmacist Call MVP!", has_existing_title=True),
            "pharmacist call mvp",
        )
        self.assertEqual(
            parse_summary_reply("`wezterm tab colors`\nextra line", has_existing_title=False),
            "wezterm tab colors",
        )

    def test_heuristic_fallback(self) -> None:
        title = heuristic_title("Can you please fix the stripe webhook retries?")
        self.assertEqual(title, "fix stripe webhook")
        self.assertEqual(heuristic_title("", cwd="/tmp/callbridge"), "callbridge")


if __name__ == "__main__":
    unittest.main()
