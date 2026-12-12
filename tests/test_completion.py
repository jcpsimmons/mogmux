"""Tests for Zsh shell completion coverage and syntax (`mog completion zsh`)."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from panemog.cli import _build_parser
from panemog.completion import ZSH_COMPLETION, render_completion


class CompletionParityTests(unittest.TestCase):
    def test_render_completion_valid_zsh_syntax(self) -> None:
        script = render_completion("zsh")
        self.assertEqual(script, ZSH_COMPLETION)
        with self.assertRaises(ValueError):
            render_completion("fish")

        zsh_bin = shutil.which("zsh")
        if zsh_bin:
            with tempfile.TemporaryDirectory() as tmp:
                comp_file = Path(tmp) / "_mog"
                comp_file.write_text(script, encoding="utf-8")
                res = subprocess.run(
                    [zsh_bin, "-n", str(comp_file)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_every_public_cli_subcommand_has_completion_and_case_handler(self) -> None:
        parser = _build_parser()
        sub_actions = [
            a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
        ]
        self.assertEqual(len(sub_actions), 1)
        public_cmds = sorted(
            name for name in sub_actions[0].choices.keys() if not name.startswith("_")
        )

        # Top-level subcommands array (lines between `subcommands=(` and matching `)`)
        m_list = re.search(r"subcommands=\(\n(.*?)\n\s*\)", ZSH_COMPLETION, re.S)
        self.assertIsNotNone(m_list)
        listed_cmds = set(re.findall(r"^\s+'([a-z0-9_-]+):", m_list.group(1), re.M))

        # Case handlers inside `case "${line[1]}" in`
        case_cmds: set[str] = set()
        for m in re.finditer(r"^\s{8}([a-z0-9_|-]+)\)", ZSH_COMPLETION, re.M):
            for pat in m.group(1).split("|"):
                case_cmds.add(pat)

        missing_list = [c for c in public_cmds if c not in listed_cmds]
        missing_case = [c for c in public_cmds if c not in case_cmds]
        self.assertEqual(missing_list, [], f"Missing from subcommands: {missing_list}")
        self.assertEqual(missing_case, [], f"Missing case handlers: {missing_case}")

    def test_recent_subactions_present(self) -> None:
        for needle in (
            "tricks",
            "trick",
            "ufo_abduct_beam",
            "sync",
            "--no-sync",
            "--days",
            "overdrive_6up",
            "clear-at",
            "zoom-at",
            "clone-at",
            "_mog_pet",
            "_mog_pet_eye",
            "calibrate",
            "--static",
            "--if-active",
            "steer",
            "audit",
        ):
            self.assertIn(needle, ZSH_COMPLETION)

    def test_no_duplicate_local_state_or_top_level_cases(self) -> None:
        # Re-declaring `local ... state line` inside the same Zsh function prints
        # `state=(...)` / `line=(...)` to stdout and breaks zsh-autocomplete.
        funcs = re.split(r"(?m)^([a-zA-Z0-9_]+\(\)\s*\{)", ZSH_COMPLETION)
        for idx in range(1, len(funcs), 2):
            header = funcs[idx]
            body = funcs[idx + 1]
            state_decls = re.findall(r"^\s*local\b[^\n]*\bstate\b", body, re.M)
            self.assertLessEqual(
                len(state_decls),
                1,
                f"Duplicate `local ... state` in {header}: {state_decls}",
            )

        # No duplicate top-level command cases inside `_mog()`
        mog_body = ZSH_COMPLETION.split("_mog() {", 1)[1]
        seen: set[str] = set()
        dups: list[str] = []
        for m in re.finditer(r"^\s{8}([a-z0-9_|-]+)\)", mog_body, re.M):
            for pat in m.group(1).split("|"):
                if pat in seen:
                    dups.append(pat)
                seen.add(pat)
        self.assertEqual(dups, [], f"Duplicate top-level case branches: {dups}")


if __name__ == "__main__":
    unittest.main()
