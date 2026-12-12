import io
import json
import os
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from panemog.cli import main
from panemog.config import DEFAULT_CONFIG, DEFAULT_CONFIG_TOML, load_config
from panemog.dashboard import _display_width, collect_dashboard_rows, render_dashboard_lines
from panemog.gitinfo import (
    clear_git_cache,
    format_git_badge,
    get_git_info,
    pane_title_with_git,
)
from panemog.hooks import handle_hook
from panemog.state import load_pane_state, save_pane_state
from panemog.zellij import apply_pane_appearance


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "Test"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    return env


class GitInfoUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_git_cache()

    def tearDown(self) -> None:
        clear_git_cache()

    def test_default_config_and_toml_include_show_git_branch(self) -> None:
        cfg = load_config(Path("/nonexistent/panemog-config.toml"))
        self.assertEqual(cfg["grid"]["show_git_branch"], "worktree")
        parsed = tomllib.loads(DEFAULT_CONFIG_TOML)
        self.assertEqual(parsed["grid"]["show_git_branch"], DEFAULT_CONFIG["grid"]["show_git_branch"])

    def test_porcelain_v2_parsing_variants(self) -> None:
        # Clean repo with ahead/behind
        clean_out = (
            "# branch.oid 0123456789abcdef0123456789abcdef01234567\n"
            "# branch.head mvp\n"
            "# branch.upstream origin/mvp\n"
            "# branch.ab +0 -0\n"
        )
        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            return_value=mock.Mock(returncode=0, stdout=clean_out, stderr=""),
        ):
            info = get_git_info("/tmp/nonexistent-repo-1", cache={})
        self.assertEqual(
            info,
            {
                "branch": "mvp",
                "dirty": False,
                "dirty_count": 0,
                "ahead": 0,
                "behind": 0,
                "is_worktree": False,
            },
        )

        # Dirty lines: ordinary (1 ), rename (2 ), unmerged (u ), untracked (? ), ignored (! ignored)
        dirty_out = (
            "# branch.oid 1111111222222233333334444444555555566666\n"
            "# branch.head feat/auth\n"
            "# branch.upstream origin/feat/auth\n"
            "# branch.ab +2 -3\n"
            "1 .M N... 100644 100644 100644 aaa bbb src/auth.py\n"
            "2 R. N... 100644 100644 100644 aaa bbb R100 new.py\told.py\n"
            "u UU N... 100644 100644 100644 100644 aaa bbb ccc conflict.py\n"
            "? scratch.txt\n"
            "! ignored.log\n"
        )
        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            return_value=mock.Mock(returncode=0, stdout=dirty_out, stderr=""),
        ):
            info_dirty = get_git_info("/tmp/nonexistent-repo-2", cache={})
        self.assertEqual(
            info_dirty,
            {
                "branch": "feat/auth",
                "dirty": True,
                "dirty_count": 4,
                "ahead": 2,
                "behind": 3,
                "is_worktree": False,
            },
        )

        # Detached HEAD -> short SHA from branch.oid
        detached_out = (
            "# branch.oid a1b2c3d4e5f678901234567890abcdef12345678\n"
            "# branch.head (detached)\n"
            "? untracked.md\n"
        )
        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            return_value=mock.Mock(returncode=0, stdout=detached_out, stderr=""),
        ):
            info_det = get_git_info("/tmp/nonexistent-repo-3", cache={})
        self.assertEqual(info_det["branch"], "detached@a1b2c3d")
        self.assertTrue(info_det["dirty"])
        self.assertEqual(info_det["dirty_count"], 1)

        # Unborn branch before initial commit
        unborn_out = "# branch.oid (initial)\n# branch.head master\n? README.md\n"
        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            return_value=mock.Mock(returncode=0, stdout=unborn_out, stderr=""),
        ):
            info_unborn = get_git_info("/tmp/nonexistent-repo-4", cache={})
        self.assertEqual(info_unborn["branch"], "master")
        self.assertTrue(info_unborn["dirty"])

    def test_missing_cwd_non_repo_failure_and_timeout(self) -> None:
        self.assertIsNone(get_git_info(""))
        self.assertIsNone(get_git_info("   "))

        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            return_value=mock.Mock(returncode=128, stdout="", stderr="fatal: not a git repository"),
        ):
            self.assertIsNone(get_git_info("/tmp/not-a-repo", cache={}))

        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=0.5),
        ):
            self.assertIsNone(get_git_info("/tmp/slow-repo", cache={}))

        with mock.patch(
            "panemog.gitinfo.subprocess.run",
            side_effect=FileNotFoundError("git missing"),
        ):
            self.assertIsNone(get_git_info("/tmp/no-git-bin", cache={}))

    def test_ttl_cache_deduplication_and_expiry(self) -> None:
        out = "# branch.oid abcdef1234567890\n# branch.head main\n"
        cache: dict = {}
        now = [100.0]

        with (
            mock.patch("panemog.gitinfo.time.monotonic", side_effect=lambda: now[0]),
            mock.patch(
                "panemog.gitinfo.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout=out, stderr=""),
            ) as mock_run,
        ):
            first = get_git_info("/tmp/cached-repo", ttl=2.0, cache=cache)
            second = get_git_info("/tmp/cached-repo/", ttl=2.0, cache=cache)
            third = get_git_info("/tmp/cached-repo/.", ttl=2.0, cache=cache)
            self.assertEqual(mock_run.call_count, 1)
            self.assertEqual(first, second)
            self.assertEqual(first, third)

            # Mutating returned dict does not poison cache
            assert first is not None
            first["branch"] = "mutated"
            fourth = get_git_info("/tmp/cached-repo", ttl=2.0, cache=cache)
            assert fourth is not None
            self.assertEqual(fourth["branch"], "main")
            self.assertEqual(mock_run.call_count, 1)

            # Advance past TTL -> triggers fresh subprocess call
            now[0] = 102.5
            fifth = get_git_info("/tmp/cached-repo", ttl=2.0, cache=cache)
            assert fifth is not None
            self.assertEqual(fifth["branch"], "main")
            self.assertEqual(mock_run.call_count, 2)

            # Negative result (non-git) is also cached within TTL
            mock_run.return_value = mock.Mock(returncode=128, stdout="", stderr="")
            self.assertIsNone(get_git_info("/tmp/not-git", ttl=2.0, cache=cache))
            self.assertIsNone(get_git_info("/tmp/not-git/", ttl=2.0, cache=cache))
            self.assertEqual(mock_run.call_count, 3)

    def test_worktree_detection_synthetic_and_real_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wt_dir = root / "synthetic-wt"
            wt_dir.mkdir()
            (wt_dir / ".git").write_text("gitdir: /tmp/main/.git/worktrees/wt1\n", encoding="utf-8")

            main_dir = root / "synthetic-main"
            (main_dir / ".git").mkdir(parents=True)

            submod_dir = root / "synthetic-submodule"
            submod_dir.mkdir()
            (submod_dir / ".git").write_text("gitdir: ../.git/modules/sub\n", encoding="utf-8")

            out = "# branch.oid 1234567890abcdef\n# branch.head wt/feat\n"
            with mock.patch(
                "panemog.gitinfo.subprocess.run",
                return_value=mock.Mock(returncode=0, stdout=out, stderr=""),
            ):
                self.assertTrue(get_git_info(str(wt_dir), cache={})["is_worktree"])
                self.assertFalse(get_git_info(str(main_dir), cache={})["is_worktree"])
                self.assertFalse(get_git_info(str(submod_dir), cache={})["is_worktree"])

            # Real git repository + linked worktree end-to-end
            if shutil.which("git"):
                env = _git_env()
                repo = root / "real-repo"
                repo.mkdir()
                subprocess.run(["git", "-C", str(repo), "init", "-b", "master"], env=env, check=True, capture_output=True)
                (repo / "README.md").write_text("hi\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "README.md"], env=env, check=True, capture_output=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], env=env, check=True, capture_output=True)

                linked = root / "real-wt"
                subprocess.run(
                    ["git", "-C", str(repo), "worktree", "add", "-b", "feat/wt", str(linked)],
                    env=env,
                    check=True,
                    capture_output=True,
                )
                sub_in_wt = linked / "nested"
                sub_in_wt.mkdir()
                (sub_in_wt / "untracked.txt").write_text("dirty\n", encoding="utf-8")

                main_info = get_git_info(str(repo), cache={})
                self.assertIsNotNone(main_info)
                assert main_info is not None
                self.assertEqual(main_info["branch"], "master")
                self.assertFalse(main_info["is_worktree"])
                self.assertFalse(main_info["dirty"])

                wt_info = get_git_info(str(sub_in_wt), cache={})
                self.assertIsNotNone(wt_info)
                assert wt_info is not None
                self.assertEqual(wt_info["branch"], "feat/wt")
                self.assertTrue(wt_info["is_worktree"])
                self.assertTrue(wt_info["dirty"])
                self.assertEqual(wt_info["dirty_count"], 1)

    def test_format_git_badge(self) -> None:
        self.assertEqual(format_git_badge(None), "")
        self.assertEqual(format_git_badge({}), "")
        self.assertEqual(format_git_badge({"branch": "mvp", "dirty": False, "ahead": 0, "behind": 0}), "mvp")
        self.assertEqual(format_git_badge({"branch": "mvp", "dirty": True, "ahead": 0, "behind": 0}), "mvp*")
        self.assertEqual(
            format_git_badge({"branch": "feat/auth", "dirty": True, "ahead": 1, "behind": 0}),
            "feat/auth* ↑1",
        )
        self.assertEqual(
            format_git_badge({"branch": "feat/auth", "dirty": False, "ahead": 2, "behind": 3}),
            "feat/auth ↑2 ↓3",
        )
        self.assertEqual(
            format_git_badge({"branch": "detached@a1b2", "dirty": False, "ahead": 0, "behind": 0}),
            "detached@a1b2",
        )

    def test_pane_title_with_git_modes(self) -> None:
        main_info = {
            "branch": "master",
            "dirty": False,
            "dirty_count": 0,
            "ahead": 0,
            "behind": 0,
            "is_worktree": False,
        }
        wt_info = {
            "branch": "feat/auth",
            "dirty": True,
            "dirty_count": 2,
            "ahead": 1,
            "behind": 0,
            "is_worktree": True,
        }

        cfg_off = load_config(Path("/nonexistent/c.toml"))
        cfg_off["grid"]["show_git_branch"] = "off"
        with mock.patch("panemog.gitinfo.get_git_info", return_value=wt_info) as mock_git:
            self.assertEqual(pane_title_with_git(cfg_off, "fix auth", "/repo/wt"), "fix auth")
            mock_git.assert_not_called()

        cfg_wt = load_config(Path("/nonexistent/c.toml"))
        self.assertEqual(cfg_wt["grid"]["show_git_branch"], "worktree")
        self.assertEqual(pane_title_with_git(cfg_wt, "fix auth", ""), "fix auth")

        with mock.patch("panemog.gitinfo.get_git_info", return_value=main_info):
            self.assertEqual(pane_title_with_git(cfg_wt, "fix auth", "/repo/main"), "fix auth")
        with mock.patch("panemog.gitinfo.get_git_info", return_value=wt_info):
            self.assertEqual(
                pane_title_with_git(cfg_wt, "fix auth", "/repo/wt"),
                "fix auth [feat/auth* ↑1]",
            )
            # Idempotent when [badge] is already present
            self.assertEqual(
                pane_title_with_git(cfg_wt, "fix auth [feat/auth* ↑1]", "/repo/wt"),
                "fix auth [feat/auth* ↑1]",
            )
            # Empty task title returns just [badge]
            self.assertEqual(
                pane_title_with_git(cfg_wt, "", "/repo/wt"),
                "[feat/auth* ↑1]",
            )

        # Branch name substring in task title should still get [branch] appended
        auth_info = dict(wt_info, branch="auth", dirty=False, ahead=0)
        cfg_always = load_config(Path("/nonexistent/c.toml"))
        cfg_always["grid"]["show_git_branch"] = "always"
        with mock.patch("panemog.gitinfo.get_git_info", return_value=main_info):
            self.assertEqual(
                pane_title_with_git(cfg_always, "fix bug", "/repo/main"),
                "fix bug [master]",
            )
        with mock.patch("panemog.gitinfo.get_git_info", return_value=auth_info):
            self.assertEqual(
                pane_title_with_git(cfg_always, "fix auth", "/repo/main"),
                "fix auth [auth]",
            )

    def test_apply_pane_appearance_and_hooks_include_git_badge_in_worktree(self) -> None:
        wt_info = {
            "branch": "wt/login",
            "dirty": True,
            "dirty_count": 1,
            "ahead": 0,
            "behind": 0,
            "is_worktree": True,
        }
        cfg = load_config(Path("/nonexistent/c.toml"))
        with (
            mock.patch("panemog.gitinfo.get_git_info", return_value=wt_info),
            mock.patch("panemog.zellij.rename_pane", return_value=True) as mock_rename,
        ):
            apply_pane_appearance(cfg, "panemog", "terminal_0", "claude", "working", "fix oauth", cwd="/tmp/wt")
        mock_rename.assert_called_once_with("panemog", "terminal_0", "🟠 ● fix oauth [wt/login*]")

        # Hook integration: state["title"] stays clean, while Zellij pane gets [wt/login*]
        with tempfile.TemporaryDirectory() as tmp:
            missing_cfg = str(Path(tmp) / "missing.toml")
            env = {
                "PANEMOG_STATE_DIR": tmp,
                "PANEMOG_CONFIG": missing_cfg,
                "ZELLIJ_PANE_ID": "9",
                "ZELLIJ_SESSION_NAME": "git-grid",
            }
            payload = {
                "session_id": "s-git",
                "cwd": "/tmp/wt-repo",
                "prompt": "fix oauth callback",
            }
            with (
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("sys.stdin", io.StringIO(json.dumps(payload))),
                mock.patch("panemog.gitinfo.get_git_info", return_value=wt_info),
                mock.patch("panemog.zellij.rename_pane", return_value=True) as mock_rename2,
                mock.patch("panemog.zellij.set_pane_color"),
                mock.patch("panemog.hooks._spawn_worker"),
            ):
                rc = handle_hook("claude", "UserPromptSubmit", config_override=missing_cfg)
                st = load_pane_state("git-grid", "9")
            self.assertEqual(rc, 0)
            self.assertEqual(st["title"], "claude · wt-repo")
            mock_rename2.assert_called_once_with("git-grid", "9", "🟠 ● claude · wt-repo [wt/login*]")

    def test_status_cli_and_dashboard_render_branch_column(self) -> None:
        wt_info = {
            "branch": "feat/auth",
            "dirty": True,
            "dirty_count": 2,
            "ahead": 1,
            "behind": 0,
            "is_worktree": True,
        }
        main_info = {
            "branch": "master",
            "dirty": False,
            "dirty_count": 0,
            "ahead": 0,
            "behind": 0,
            "is_worktree": False,
        }

        def fake_git(cwd: str, **_kwargs):
            if "wt" in cwd:
                return dict(wt_info)
            if "main" in cwd:
                return dict(main_info)
            return None

        with tempfile.TemporaryDirectory() as tmp:
            now = 2_000_000.0
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "session": "panemog",
                        "agent": "agy",
                        "status": "working",
                        "status_since": now - 20,
                        "title": "oauth flow",
                        "cwd": "/repos/app-wt",
                        "updated": now - 20,
                    },
                )
                save_pane_state(
                    "panemog",
                    "2",
                    {
                        "pane_id": "2",
                        "session": "panemog",
                        "agent": "claude",
                        "status": "idle",
                        "status_since": now - 120,
                        "title": "docs update",
                        "cwd": "/repos/app-main",
                        "updated": now - 120,
                    },
                )
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "session": "panemog",
                        "agent": "codex",
                        "status": "fresh",
                        "status_since": now - 5,
                        "title": "new session",
                        "cwd": "/tmp/plain",
                        "updated": now - 5,
                    },
                )
                panes = [
                    {"id": 1, "is_plugin": False, "is_suppressed": False, "pane_x": 0, "pane_y": 0},
                    {"id": 2, "is_plugin": False, "is_suppressed": False, "pane_x": 50, "pane_y": 0},
                    {"id": 3, "is_plugin": False, "is_suppressed": False, "pane_x": 100, "pane_y": 0},
                ]

                # mog status text & json
                text_buf = io.StringIO()
                with (
                    mock.patch("panemog.cli.list_panes", return_value=panes),
                    mock.patch("panemog.cli.get_git_info", side_effect=fake_git),
                    mock.patch("panemog.cli.time.time", return_value=now),
                    redirect_stdout(text_buf),
                ):
                    rc = main(["status", "-s", "panemog", "--config", "/nonexistent.toml"])
                self.assertEqual(rc, 0)
                text_out = text_buf.getvalue()
                self.assertIn("BRANCH", text_out)
                self.assertIn("feat/auth* ↑1", text_out)
                self.assertIn("master", text_out)

                json_buf = io.StringIO()
                with (
                    mock.patch("panemog.cli.list_panes", return_value=panes),
                    mock.patch("panemog.cli.get_git_info", side_effect=fake_git),
                    mock.patch("panemog.cli.time.time", return_value=now),
                    redirect_stdout(json_buf),
                ):
                    rc_json = main(["status", "-s", "panemog", "--json", "--config", "/nonexistent.toml"])
                self.assertEqual(rc_json, 0)
                parsed = json.loads(json_buf.getvalue())
                by_id = {p["pane_id"]: p for p in parsed["panes"]}
                self.assertEqual(by_id["1"]["git"], wt_info)
                self.assertEqual(by_id["2"]["git"], main_info)
                self.assertIsNone(by_id["3"]["git"])

                # mog top (collect_dashboard_rows + render_dashboard_lines)
                cfg = load_config(Path("/nonexistent.toml"))
                with (
                    mock.patch("panemog.dashboard.list_panes", return_value=panes),
                    mock.patch("panemog.dashboard.get_git_info", side_effect=fake_git),
                    mock.patch("panemog.gitinfo.get_git_info", side_effect=fake_git),
                ):
                    rows = collect_dashboard_rows("panemog", cfg, now=now)

                self.assertEqual(rows[0]["branch"], "feat/auth* ↑1")
                self.assertEqual(rows[1]["branch"], "master")
                self.assertEqual(rows[2]["branch"], "")

                lines = render_dashboard_lines("panemog", rows, width=110)
                self.assertIn("BRANCH", lines[1])
                self.assertIn("feat/auth* ↑1", lines[2])
                self.assertIn("master", lines[3])
                self.assertIn("-", lines[4])
                for line in lines:
                    self.assertLessEqual(_display_width(line), 110)

                # Narrow width still respects display width cap
                narrow = render_dashboard_lines("panemog", rows, width=55)
                self.assertIn("BRANCH", narrow[1])
                for line in narrow:
                    self.assertLessEqual(_display_width(line), 55)

                # When no rows have a git branch, BRANCH column is omitted
                no_git_rows = [dict(r, branch="") for r in rows]
                plain_lines = render_dashboard_lines("panemog", no_git_rows, width=100)
                self.assertNotIn("BRANCH", plain_lines[1])


if __name__ == "__main__":
    unittest.main()
