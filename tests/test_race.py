"""Unit tests for Parallel Race / Best-of-N Arena (`panemog.race`)."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from panemog.config import load_config
from panemog.race import (
    build_race_parser,
    clean_race,
    cmd_race,
    judge_race,
    load_race_state,
    parse_race_agents,
    pick_race_winner,
    poll_pane_ready,
    race_state_path,
    race_status,
    start_race,
)
from panemog.state import save_pane_state


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-b", "master", str(path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test User")
    (path / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    _git(path, "add", "app.py")
    _git(path, "commit", "-m", "initial commit")
    return path.resolve()


class RaceStateAndAgentParseTests(unittest.TestCase):
    def test_race_state_path_sanitizes_session_and_respects_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                p1 = race_state_path("my-session")
                p2 = race_state_path("bad/session name!")
                p3 = race_state_path("")
        self.assertEqual(p1, Path(tmp) / "races" / "my-session.json")
        self.assertEqual(p2, Path(tmp) / "races" / "badsessionname.json")
        self.assertEqual(p3, Path(tmp) / "races" / "default.json")

    def test_atomic_write_cleans_up_temp_file_on_replace_failure(self) -> None:
        from panemog.race import _atomic_write_json

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "races" / "sess.json"
            with mock.patch("panemog.race.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    _atomic_write_json(target, {"race_id": "x"})
            self.assertFalse(target.exists())
            self.assertEqual(list((Path(tmp) / "races").iterdir()), [])

    def test_parse_race_agents_variants_and_defaults(self) -> None:
        cfg_default = load_config(Path("/nonexistent/config.toml"))
        self.assertEqual(parse_race_agents(None, cfg_default), ["agy", "claude"])
        self.assertEqual(parse_race_agents("", cfg_default), ["agy", "claude"])

        cfg_single = {"grid": {"rows": [["claude", "claude"]]}}
        self.assertEqual(parse_race_agents(None, cfg_single), ["claude", "codex"])
        self.assertEqual(parse_race_agents(None, {}), ["claude", "codex"])

        self.assertEqual(
            parse_race_agents("claude,codex,agy", cfg_default),
            ["claude", "codex", "agy"],
        )
        self.assertEqual(
            parse_race_agents("claude:2,codex", cfg_default),
            ["claude", "claude", "codex"],
        )
        self.assertEqual(
            parse_race_agents(["claude:2", "codex"], cfg_default),
            ["claude", "claude", "codex"],
        )

        for bad in ("claude:0", "claude:abc", ":2", ",", []):
            with self.assertRaises(ValueError):
                parse_race_agents(bad, cfg_default)


class PollPaneReadyTests(unittest.TestCase):
    def test_poll_pane_ready_from_screen_output(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp)}, clear=False)
            )
            stack.enter_context(
                mock.patch("panemog.race.list_panes", return_value=[{"id": 10}])
            )
            m_dump = stack.enter_context(
                mock.patch("panemog.race.dump_screen", side_effect=["", "Claude Code\n❯ "])
            )
            sleeps: list[float] = []
            ready = poll_pane_ready(
                "panemog",
                "terminal_10",
                timeout=2.0,
                poll_interval=0.1,
                settle_seconds=0.05,
                sleep_fn=sleeps.append,
            )
        self.assertTrue(ready)
        self.assertEqual(m_dump.call_count, 2)
        self.assertEqual(sleeps, [0.1, 0.05])

    def test_poll_pane_ready_from_pane_state_and_empty_session(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp)}, clear=False)
            )
            save_pane_state("panemog", "7", {"pane_id": "7", "status": "idle"})
            stack.enter_context(mock.patch("panemog.race.dump_screen", return_value=""))
            self.assertTrue(
                poll_pane_ready("panemog", "terminal_7", timeout=1.0, sleep_fn=lambda _: None)
            )

            stack.enter_context(mock.patch("panemog.race.list_panes", return_value=[]))
            self.assertFalse(
                poll_pane_ready("panemog", "terminal_99", timeout=1.0, sleep_fn=lambda _: None)
            )


class StartRaceTests(unittest.TestCase):
    def _isolated_env(self, stack: ExitStack) -> Path:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(
            mock.patch.dict(
                os.environ,
                {
                    "PANEMOG_STATE_DIR": str(tmp / "state"),
                    "PANEMOG_SOUND": "0",
                    "ZELLIJ_SESSION_NAME": "",
                },
                clear=False,
            )
        )
        return tmp

    def test_start_race_validation_errors(self) -> None:
        cfg = load_config(Path("/nonexistent/config.toml"))
        with self.assertRaises(ValueError):
            start_race(cfg, "s", "   ")
        with self.assertRaises(ValueError):
            start_race(cfg, "s", "fix bug", stagger_ms=-1)
        with mock.patch("panemog.race.find_repo_root", return_value=None):
            with self.assertRaises(ValueError):
                start_race(cfg, "s", "fix bug", cwd="/tmp/not-git")

    def test_start_race_dry_run_makes_no_side_effects(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            repo = (tmp / "myrepo").resolve()
            repo.mkdir()
            cfg = load_config(tmp / "nonexistent.toml")
            stack.enter_context(mock.patch("panemog.race.find_repo_root", return_value=repo))
            m_run = stack.enter_context(mock.patch("panemog.race.subprocess.run"))
            m_new = stack.enter_context(mock.patch("panemog.race.new_pane"))
            m_chars = stack.enter_context(mock.patch("panemog.race.write_chars"))
            m_bytes = stack.enter_context(mock.patch("panemog.race.write_bytes"))

            plan = start_race(
                cfg,
                "panemog",
                "fix auth bug",
                agents="claude:2,my/agent@v1",
                cwd=repo,
                base_ref="master",
                test_cmd="pytest -q",
                dry_run=True,
            )

        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["repo_root"], str(repo))
        self.assertEqual(plan["base_ref"], "master")
        self.assertEqual(plan["test_cmd"], "pytest -q")
        self.assertEqual(len(plan["contestants"]), 3)
        self.assertEqual(
            [c["agent"] for c in plan["contestants"]],
            ["claude", "claude", "my/agent@v1"],
        )
        self.assertTrue(
            plan["contestants"][2]["branch"].endswith("-3-my-agent-v1")
        )
        self.assertTrue(
            plan["contestants"][0]["worktree"].startswith(str(repo.parent / "myrepo.worktrees"))
        )
        self.assertIn("new-pane", plan["contestants"][0]["pane_cmd"])
        m_run.assert_not_called()
        m_new.assert_not_called()
        m_chars.assert_not_called()
        m_bytes.assert_not_called()
        self.assertFalse(race_state_path("panemog").exists())

    def test_start_race_executes_git_zellij_poll_send_and_saves_state(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            repo = (tmp / "app").resolve()
            repo.mkdir()
            cfg = load_config(tmp / "nonexistent.toml")

            stack.enter_context(mock.patch("panemog.race.find_repo_root", return_value=repo))

            def fake_git(cmd, **_kwargs):
                if "rev-parse" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout="deadbeef1234\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            m_run = stack.enter_context(mock.patch("panemog.race.subprocess.run", side_effect=fake_git))
            m_new = stack.enter_context(
                mock.patch(
                    "panemog.race.new_pane",
                    side_effect=[(True, "terminal_11"), (True, "12")],
                )
            )
            m_poll = stack.enter_context(
                mock.patch("panemog.race.poll_pane_ready", return_value=True)
            )
            m_chars = stack.enter_context(
                mock.patch("panemog.race.write_chars", return_value=True)
            )
            m_bytes = stack.enter_context(
                mock.patch("panemog.race.write_bytes", return_value=True)
            )
            m_cue = stack.enter_context(mock.patch("panemog.race._play_cue_safe"))
            sleeps: list[float] = []

            res = start_race(
                cfg,
                "panemog",
                "implement caching",
                agents="claude,codex",
                cwd=repo,
                test_cmd="pytest -q",
                stagger_ms=150,
                sleep_fn=sleeps.append,
            )
            saved = json.loads(race_state_path("panemog").read_text(encoding="utf-8"))

        self.assertFalse(res["dry_run"])
        self.assertEqual(res["base_commit"], "deadbeef1234")
        self.assertEqual([c["pane_id"] for c in res["contestants"]], ["terminal_11", "terminal_12"])
        self.assertTrue(all(c["ready"] and c["prompt_sent"] for c in res["contestants"]))
        self.assertEqual(m_new.call_count, 2)
        self.assertEqual(m_poll.call_count, 2)
        self.assertEqual(m_chars.call_args_list[0].args, ("panemog", "terminal_11", "implement caching"))
        self.assertEqual(m_chars.call_args_list[1].args, ("panemog", "terminal_12", "implement caching"))
        self.assertEqual(m_bytes.call_args_list[0].args, ("panemog", "terminal_11", 13))
        self.assertEqual(m_bytes.call_args_list[1].args, ("panemog", "terminal_12", 13))
        self.assertEqual(sleeps, [0.15])
        self.assertEqual([c.args[0] for c in m_cue.call_args_list], ["pane_add", "working"])

        wt_add_cmds = [c.args[0] for c in m_run.call_args_list if "worktree" in c.args[0]]
        self.assertEqual(len(wt_add_cmds), 2)
        self.assertEqual(wt_add_cmds[0][3:6], ["worktree", "add", "-b"])

        self.assertEqual(saved["race_id"], res["race_id"])
        self.assertEqual(saved["prompt"], "implement caching")
        self.assertEqual(len(saved["contestants"]), 2)

    def test_start_race_rolls_back_on_pane_spawn_failure(self) -> None:
        with ExitStack() as stack:
            tmp = self._isolated_env(stack)
            repo = (tmp / "app").resolve()
            repo.mkdir()
            cfg = load_config(tmp / "nonexistent.toml")

            stack.enter_context(mock.patch("panemog.race.find_repo_root", return_value=repo))
            git_calls: list[list[str]] = []

            def fake_git(cmd, **_kwargs):
                git_calls.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            stack.enter_context(mock.patch("panemog.race.subprocess.run", side_effect=fake_git))
            stack.enter_context(
                mock.patch(
                    "panemog.race.new_pane",
                    side_effect=[(True, "terminal_21"), (False, "zellij error")],
                )
            )
            m_close = stack.enter_context(mock.patch("panemog.race.close_pane", return_value=True))

            with self.assertRaises(RuntimeError):
                start_race(cfg, "panemog", "do work", agents="claude,codex", cwd=repo)

        m_close.assert_called_once_with("panemog", "terminal_21")
        self.assertTrue(any("remove" in cmd and "--force" in cmd for cmd in git_calls))
        self.assertTrue(any("branch" in cmd and "-D" in cmd for cmd in git_calls))
        self.assertFalse(race_state_path("panemog").exists())


class RaceStatusAndJudgeTests(unittest.TestCase):
    def _seed_race(self, tmp: Path, *, test_cmd: str = "pytest -q") -> dict:
        wt1 = tmp / "app.worktrees" / "race-r1-1-claude"
        wt2 = tmp / "app.worktrees" / "race-r1-2-codex"
        wt1.mkdir(parents=True)
        wt2.mkdir(parents=True)
        record = {
            "race_id": "r1",
            "session": "panemog",
            "repo_root": str(tmp / "app"),
            "base_ref": "HEAD",
            "base_commit": "abc1234",
            "prompt": "fix tests",
            "test_cmd": test_cmd,
            "created_at": 1000.0,
            "winner": None,
            "contestants": [
                {
                    "index": 1,
                    "slot": 1,
                    "agent": "claude",
                    "branch": "mog/race-r1-1-claude",
                    "worktree": str(wt1),
                    "pane_id": "terminal_1",
                },
                {
                    "index": 2,
                    "slot": 2,
                    "agent": "codex",
                    "branch": "mog/race-r1-2-codex",
                    "worktree": str(wt2),
                    "pane_id": "terminal_2",
                    "judge": {
                        "ok": True,
                        "returncode": 0,
                        "duration_ms": 42.5,
                    },
                },
            ],
        }
        path = race_state_path("panemog")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    def test_race_status_aggregates_pane_states_and_diffstats(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp / "state")}, clear=False)
            )
            record = self._seed_race(tmp)
            wt1 = Path(record["contestants"][0]["worktree"])
            (wt1 / "new_file.py").write_text("line1\nline2\nline3\n", encoding="utf-8")

            save_pane_state("panemog", "1", {"pane_id": "1", "status": "working"})
            save_pane_state("panemog", "2", {"pane_id": "2", "status": "idle"})
            stack.enter_context(
                mock.patch(
                    "panemog.race.list_panes",
                    return_value=[{"id": 1, "is_plugin": False, "is_suppressed": False}],
                )
            )

            def fake_git(cmd, **_kwargs):
                wt = cmd[2]
                if "--numstat" in cmd:
                    if wt == str(wt1):
                        return subprocess.CompletedProcess(
                            cmd, 0, stdout="10\t2\tsrc/a.py\n3\t1\tsrc/b.py\n", stderr=""
                        )
                    return subprocess.CompletedProcess(cmd, 0, stdout="4\t0\tsrc/c.py\n", stderr="")
                if "status" in cmd:
                    if wt == str(wt1):
                        return subprocess.CompletedProcess(
                            cmd, 0, stdout=" M src/a.py\n?? new_file.py\n", stderr=""
                        )
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            stack.enter_context(mock.patch("panemog.race.subprocess.run", side_effect=fake_git))
            status = race_status({}, "panemog")

        self.assertEqual(status["race_id"], "r1")
        c1, c2 = status["contestants"]
        self.assertEqual(c1["pane_status"], "working")
        self.assertEqual(c1["files_changed"], 3)
        self.assertEqual(c1["insertions"], 16)  # 10 + 3 + 3 untracked lines
        self.assertEqual(c1["deletions"], 3)
        self.assertTrue(c1["dirty"])
        self.assertIsNone(c1["judge_ok"])

        self.assertEqual(c2["pane_status"], "closed")
        self.assertEqual(c2["files_changed"], 1)
        self.assertEqual(c2["insertions"], 4)
        self.assertEqual(c2["deletions"], 0)
        self.assertTrue(c2["judge_ok"])
        self.assertEqual(c2["judge_rc"], 0)
        self.assertEqual(c2["judge_ms"], 42.5)

    def test_judge_race_ranking_tails_shortstat_and_sfx(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp / "state")}, clear=False)
            )
            record = self._seed_race(tmp, test_cmd="pytest -q")
            wt3 = tmp / "app.worktrees" / "race-r1-3-agy"
            wt3.mkdir(parents=True)
            record["contestants"].append(
                {
                    "index": 3,
                    "slot": 3,
                    "agent": "agy",
                    "branch": "mog/race-r1-3-agy",
                    "worktree": str(wt3),
                    "pane_id": "terminal_3",
                }
            )
            race_state_path("panemog").write_text(json.dumps(record), encoding="utf-8")

            long_out = "\n".join(f"line {i}" for i in range(1, 31))
            wt1 = str(record["contestants"][0]["worktree"])
            wt2 = str(record["contestants"][1]["worktree"])

            def fake_sub(cmd, **kwargs):
                if cmd[0] == "git":
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=" 1 file changed, 5 insertions(+)\n", stderr=""
                    )
                cwd = kwargs.get("cwd")
                if cwd == wt1:
                    return subprocess.CompletedProcess(
                        cmd, 1, stdout="=== 3 failed, 2 passed ===", stderr=""
                    )
                if cwd == wt2:
                    return subprocess.CompletedProcess(
                        cmd, 0, stdout=long_out, stderr=""
                    )
                return subprocess.CompletedProcess(
                    cmd, 1, stdout="=== 1 failed, 4 passed ===", stderr=""
                )

            stack.enter_context(mock.patch("panemog.race.subprocess.run", side_effect=fake_sub))
            m_cue = stack.enter_context(mock.patch("panemog.race._play_cue_safe"))
            # Deterministic monotonic durations: wt1=20ms, wt2=50ms, wt3=30ms
            mono = iter([10.0, 10.02, 20.0, 20.05, 30.0, 30.03])
            stack.enter_context(mock.patch("panemog.race.time.monotonic", side_effect=lambda: next(mono)))

            res = judge_race({}, "panemog")
            saved = load_race_state("panemog")

        self.assertTrue(res["any_passed"])
        self.assertEqual([r["agent"] for r in res["ranked"]], ["codex", "agy", "claude"])
        self.assertEqual([r["rank"] for r in res["ranked"]], [1, 2, 3])
        self.assertEqual(res["recommended_winner"]["agent"], "codex")
        self.assertEqual(len(res["ranked"][0]["stdout_tail"].splitlines()), 20)
        self.assertTrue(res["ranked"][0]["stdout_tail"].startswith("line 11"))
        self.assertEqual(res["ranked"][0]["diff_shortstat"], "1 file changed, 5 insertions(+)")
        m_cue.assert_called_once_with("overdrive", {})

        # Stored contestants retain original slot index order (1, 2, 3).
        assert saved is not None
        self.assertEqual([c["index"] for c in saved["contestants"]], [1, 2, 3])
        self.assertTrue(saved["contestants"][1]["judge"]["ok"])

    def test_judge_race_all_fail_timeout_and_waiting_cue(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp / "state")}, clear=False)
            )
            record = self._seed_race(tmp, test_cmd="")
            wt1 = str(record["contestants"][0]["worktree"])

            def fake_sub(cmd, **kwargs):
                if cmd[0] == "git":
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if kwargs.get("cwd") == wt1:
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=5.0, output="partial")
                return subprocess.CompletedProcess(
                    cmd, 1, stdout="", stderr="FAILED (failures=1, errors=1)"
                )

            stack.enter_context(mock.patch("panemog.race.subprocess.run", side_effect=fake_sub))
            m_cue = stack.enter_context(mock.patch("panemog.race._play_cue_safe"))

            with self.assertRaises(ValueError):
                judge_race({}, "panemog")

            res = judge_race({}, "panemog", test_cmd="python3 -m unittest", timeout=5.0)

        self.assertFalse(res["any_passed"])
        self.assertIsNone(res["recommended_winner"])
        # Contestant 2 failed normally (2 failures) so it ranks ahead of timed-out contestant 1.
        self.assertEqual([r["index"] for r in res["ranked"]], [2, 1])
        self.assertTrue(res["ranked"][1]["timed_out"])
        self.assertEqual(res["ranked"][1]["returncode"], 124)
        m_cue.assert_called_once_with("waiting", {})


class PickAndCleanRaceTests(unittest.TestCase):
    def _seed_two(self, tmp: Path, repo: Path) -> dict:
        wt1 = tmp / "app.worktrees" / "race-r2-1-claude"
        wt2 = tmp / "app.worktrees" / "race-r2-2-codex"
        record = {
            "race_id": "r2",
            "session": "panemog",
            "repo_root": str(repo),
            "base_ref": "HEAD",
            "prompt": "add mul",
            "test_cmd": "python3 -c 'import app; assert app.mul(2, 3) == 6'",
            "created_at": 1000.0,
            "winner": None,
            "contestants": [
                {
                    "index": 1,
                    "slot": 1,
                    "agent": "claude",
                    "branch": "mog/race-r2-1-claude",
                    "worktree": str(wt1),
                    "pane_id": "terminal_11",
                },
                {
                    "index": 2,
                    "slot": 2,
                    "agent": "codex",
                    "branch": "mog/race-r2-2-codex",
                    "worktree": str(wt2),
                    "pane_id": "terminal_12",
                },
            ],
        }
        path = race_state_path("panemog")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    def test_pick_winner_dirty_repo_guard_and_selectors(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp / "state")}, clear=False)
            )
            repo = tmp / "app"
            repo.mkdir()
            record = self._seed_two(tmp, repo)

            # Ambiguous agent selector
            record["contestants"].append(
                {
                    "index": 3,
                    "slot": 3,
                    "agent": "claude",
                    "branch": "mog/race-r2-3-claude",
                    "worktree": str(tmp / "app.worktrees" / "race-r2-3-claude"),
                    "pane_id": "terminal_13",
                }
            )
            race_state_path("panemog").write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaises(ValueError):
                pick_race_winner({}, "panemog", "claude")
            with self.assertRaises(ValueError):
                pick_race_winner({}, "panemog", "nonexistent")

            # Dirty main repo fails clearly without calling merge
            def fake_dirty(cmd, **_kwargs):
                if "status" in cmd and cmd[2] == str(repo):
                    return subprocess.CompletedProcess(cmd, 0, stdout=" M dirty.py\n", stderr="")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            m_run = stack.enter_context(mock.patch("panemog.race.subprocess.run", side_effect=fake_dirty))
            dry = pick_race_winner({}, "panemog", "codex", dry_run=True)
            self.assertTrue(dry["repo_dirty"])
            self.assertFalse(dry["merged"])
            self.assertEqual(dry["winner"]["index"], 2)

            with self.assertRaises(RuntimeError):
                pick_race_winner({}, "panemog", "terminal_12")
            self.assertFalse(any("merge" in c.args[0] for c in m_run.call_args_list))

            # Selectors by index ("1"), numeric pane ID ("12"), terminal pane ID ("terminal_12"), and unique agent
            def fake_clean(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with mock.patch("panemog.race.subprocess.run", side_effect=fake_clean):
                # Restore 2-contestant race so "claude" is unique too
                record["contestants"] = record["contestants"][:2]
                race_state_path("panemog").write_text(json.dumps(record), encoding="utf-8")
                self.assertEqual(pick_race_winner({}, "panemog", "1", dry_run=True)["winner"]["index"], 1)
                self.assertEqual(pick_race_winner({}, "panemog", "12", dry_run=True)["winner"]["index"], 2)
                self.assertEqual(pick_race_winner({}, "panemog", "terminal_12", dry_run=True)["winner"]["index"], 2)
                self.assertEqual(pick_race_winner({}, "panemog", "CODEX", dry_run=True)["winner"]["index"], 2)

    def test_real_git_end_to_end_race_judge_pick_and_clean(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(
                    os.environ,
                    {
                        "PANEMOG_STATE_DIR": str(tmp / "state"),
                        "PANEMOG_SOUND": "0",
                    },
                    clear=False,
                )
            )
            repo = _init_git_repo(tmp / "proj")
            cfg = load_config(tmp / "nonexistent.toml")

            pane_ids = iter(["terminal_1", "terminal_2"])
            stack.enter_context(
                mock.patch("panemog.race.new_pane", side_effect=lambda *_a, **_kw: (True, next(pane_ids)))
            )
            stack.enter_context(mock.patch("panemog.race.poll_pane_ready", return_value=True))
            stack.enter_context(mock.patch("panemog.race.write_chars", return_value=True))
            stack.enter_context(mock.patch("panemog.race.write_bytes", return_value=True))

            started = start_race(
                cfg,
                "panemog",
                "add multiply function",
                agents="claude,codex",
                cwd=repo,
                test_cmd="python3 -B -c 'import app; assert app.mul(2, 3) == 6'",
                stagger_ms=0,
            )
            wt1 = Path(started["contestants"][0]["worktree"])
            wt2 = Path(started["contestants"][1]["worktree"])
            self.assertTrue(wt1.is_dir())
            self.assertTrue(wt2.is_dir())

            # Contestant 1 writes wrong implementation and commits; contestant 2 implements correctly and commits.
            (wt1 / "app.py").write_text(
                "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a + b\n",
                encoding="utf-8",
            )
            _git(wt1, "add", "app.py")
            _git(wt1, "commit", "-m", "wrong mul")

            (wt2 / "app.py").write_text(
                "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n",
                encoding="utf-8",
            )
            _git(wt2, "add", "app.py")
            _git(wt2, "commit", "-m", "correct mul")

            status = race_status(cfg, "panemog")
            self.assertEqual(status["contestants"][0]["files_changed"], 1)
            self.assertEqual(status["contestants"][1]["files_changed"], 1)

            judged = judge_race(cfg, "panemog")
            self.assertTrue(judged["any_passed"])
            self.assertEqual(judged["recommended_winner"]["agent"], "codex")

            with (
                mock.patch("panemog.race.list_panes", return_value=[{"id": 1}, {"id": 2}]),
                mock.patch("panemog.race.close_pane", return_value=True) as m_close,
            ):
                picked = pick_race_winner(cfg, "panemog", "codex", clean_losers=True)

            self.assertTrue(picked["merged"])
            self.assertEqual(picked["winner"]["agent"], "codex")
            self.assertIn("def mul", (repo / "app.py").read_text(encoding="utf-8"))
            self.assertFalse(wt1.exists())
            self.assertTrue(wt2.exists())
            m_close.assert_called_once_with("panemog", "terminal_1")

            with (
                mock.patch("panemog.race.list_panes", return_value=[{"id": 2}]),
                mock.patch("panemog.race.close_pane", return_value=True) as m_close_clean,
            ):
                cleaned = clean_race(cfg, "panemog")

            self.assertTrue(cleaned["record_removed"])
            self.assertFalse(wt2.exists())
            self.assertFalse(race_state_path("panemog").exists())
            m_close_clean.assert_called_once_with("panemog", "terminal_2")

    def test_clean_race_preserves_record_if_dirty_worktree_without_force(self) -> None:
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": str(tmp / "state")}, clear=False)
            )
            repo = _init_git_repo(tmp / "proj")
            wt1 = tmp / "proj.worktrees" / "race-r3-1-claude"
            wt1.parent.mkdir(parents=True)
            _git(repo, "worktree", "add", "-b", "mog/race-r3-1-claude", str(wt1), "HEAD")
            (wt1 / "uncommitted.txt").write_text("wip\n", encoding="utf-8")

            record = {
                "race_id": "r3",
                "session": "panemog",
                "repo_root": str(repo),
                "base_ref": "HEAD",
                "prompt": "wip",
                "test_cmd": "",
                "created_at": 1.0,
                "contestants": [
                    {
                        "index": 1,
                        "slot": 1,
                        "agent": "claude",
                        "branch": "mog/race-r3-1-claude",
                        "worktree": str(wt1),
                        "pane_id": "terminal_9",
                    }
                ],
            }
            path = race_state_path("panemog")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record), encoding="utf-8")

            stack.enter_context(mock.patch("panemog.race.list_panes", side_effect=RuntimeError("no zellij")))
            res_no_force = clean_race({}, "panemog", force=False)
            self.assertFalse(res_no_force["record_removed"])
            self.assertTrue(res_no_force["errors"])
            self.assertTrue(wt1.exists())
            self.assertTrue(path.exists())

            res_force = clean_race({}, "panemog", force=True)
            self.assertTrue(res_force["record_removed"])
            self.assertFalse(wt1.exists())
            self.assertFalse(path.exists())


class CmdRaceCliTests(unittest.TestCase):
    def test_cmd_race_start_status_judge_pick_clean_dispatch(self) -> None:
        parser = build_race_parser()
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(
                    os.environ,
                    {"PANEMOG_STATE_DIR": str(tmp), "PANEMOG_SOUND": "0"},
                    clear=False,
                )
            )
            cfg_path = str(tmp / "missing.toml")

            # Start dry-run via positional prompt
            out = io.StringIO()
            args = parser.parse_args(
                [
                    "fix auth",
                    "--agents",
                    "claude,codex",
                    "--test",
                    "pytest -q",
                    "--dry-run",
                    "--json",
                    "-s",
                    "mysess",
                    "--config",
                    cfg_path,
                ]
            )
            with (
                mock.patch("panemog.race.find_repo_root", return_value=tmp),
                redirect_stdout(out),
            ):
                rc = cmd_race(args)
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["dry_run"])
            self.assertEqual(payload["session"], "mysess")
            self.assertEqual(payload["prompt"], "fix auth")

            # Status JSON
            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.race_status",
                    return_value={"race_id": "r1", "session": "mysess", "contestants": []},
                ) as m_st,
                redirect_stdout(out),
            ):
                rc = cmd_race(parser.parse_args(["status", "--json", "-s", "mysess", "--config", cfg_path]))
            self.assertEqual(rc, 0)
            m_st.assert_called_once()
            self.assertEqual(json.loads(out.getvalue())["race_id"], "r1")

            # Judge JSON (exit 1 when none passed)
            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.judge_race",
                    return_value={
                        "race_id": "r1",
                        "session": "mysess",
                        "test_cmd": "pytest",
                        "any_passed": False,
                        "ranked": [],
                    },
                ),
                redirect_stdout(out),
            ):
                rc = cmd_race(parser.parse_args(["judge", "--json", "-s", "mysess", "--config", cfg_path]))
            self.assertEqual(rc, 1)

            # Pick JSON
            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.pick_race_winner",
                    return_value={
                        "race_id": "r1",
                        "session": "mysess",
                        "repo_root": str(tmp),
                        "dry_run": False,
                        "merged": True,
                        "merge_commit": "abc123",
                        "winner": {"index": 2, "agent": "codex", "branch": "b", "worktree": str(tmp), "dirty": False},
                        "cleaned_losers": [],
                    },
                ) as m_pick,
                redirect_stdout(out),
            ):
                rc = cmd_race(
                    parser.parse_args(
                        ["pick", "2", "--clean-losers", "--json", "-s", "mysess", "--config", cfg_path]
                    )
                )
            self.assertEqual(rc, 0)
            self.assertTrue(m_pick.call_args.kwargs["clean_losers"])

            # Clean JSON
            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.clean_race",
                    return_value={
                        "race_id": "r1",
                        "session": "mysess",
                        "record_removed": True,
                        "contestants": [],
                        "errors": [],
                    },
                ) as m_clean,
                redirect_stdout(out),
            ):
                rc = cmd_race(
                    parser.parse_args(["clean", "--force", "--json", "-s", "mysess", "--config", cfg_path])
                )
            self.assertEqual(rc, 0)
            self.assertTrue(m_clean.call_args.kwargs["force"])

            # Missing args returns 2
            err = io.StringIO()
            with redirect_stderr(err):
                rc = cmd_race(argparse.Namespace(config=cfg_path))
            self.assertEqual(rc, 2)

            # Empty --agents flag returns 2
            err = io.StringIO()
            with redirect_stderr(err):
                rc = cmd_race(
                    parser.parse_args(
                        ["fix bug", "--agents", "", "--config", cfg_path]
                    )
                )
            self.assertEqual(rc, 2)

            # Subparser-style namespace + --prompt override
            out = io.StringIO()
            with (
                mock.patch("panemog.race.find_repo_root", return_value=tmp),
                redirect_stdout(out),
            ):
                rc = cmd_race(
                    parser.parse_args(
                        ["--prompt", "status check", "--dry-run", "--config", cfg_path]
                    )
                )
            self.assertEqual(rc, 0)
            self.assertIn("[dry-run] Would start race", out.getvalue())

    def test_cmd_race_human_output_formats(self) -> None:
        parser = build_race_parser()
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(
                mock.patch.dict(
                    os.environ,
                    {"PANEMOG_STATE_DIR": str(tmp), "PANEMOG_SOUND": "0"},
                    clear=False,
                )
            )
            cfg_path = str(tmp / "missing.toml")

            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.race_status",
                    return_value={
                        "race_id": "r1",
                        "session": "panemog",
                        "base_ref": "HEAD",
                        "prompt": "fix bug",
                        "contestants": [
                            {
                                "index": 1,
                                "agent": "claude",
                                "pane_id": "terminal_1",
                                "pane_status": "working",
                                "files_changed": 2,
                                "insertions": 10,
                                "deletions": 3,
                                "judge_ok": True,
                                "judge_rc": 0,
                                "judge_ms": 25.0,
                                "branch": "mog/race-r1-1-claude",
                            },
                            {
                                "index": 2,
                                "agent": "codex",
                                "pane_id": "",
                                "pane_status": "-",
                                "files_changed": 0,
                                "insertions": 0,
                                "deletions": 0,
                                "judge_ok": False,
                                "judge_rc": 1,
                                "judge_ms": 15.0,
                                "branch": "mog/race-r1-2-codex",
                            },
                        ],
                    },
                ),
                redirect_stdout(out),
            ):
                rc = cmd_race(parser.parse_args(["status", "--config", cfg_path]))
            self.assertEqual(rc, 0)
            self.assertIn("PASS (25.0ms)", out.getvalue())
            self.assertIn("FAIL rc=1", out.getvalue())

            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.judge_race",
                    return_value={
                        "race_id": "r1",
                        "session": "panemog",
                        "test_cmd": "pytest",
                        "any_passed": True,
                        "recommended_winner": {"index": 1, "agent": "claude", "branch": "mog/race-r1-1-claude"},
                        "ranked": [
                            {
                                "rank": 1,
                                "index": 1,
                                "agent": "claude",
                                "ok": True,
                                "returncode": 0,
                                "duration_ms": 12.3,
                                "diff_shortstat": "1 file changed",
                            }
                        ],
                    },
                ),
                redirect_stdout(out),
            ):
                rc = cmd_race(parser.parse_args(["judge", "--config", cfg_path]))
            self.assertEqual(rc, 0)
            self.assertIn("Recommended winner:", out.getvalue())

            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.pick_race_winner",
                    return_value={
                        "race_id": "r1",
                        "session": "panemog",
                        "repo_root": str(tmp),
                        "dry_run": False,
                        "merged": True,
                        "merge_commit": "abc999",
                        "winner": {"index": 1, "agent": "claude", "branch": "mog/race-r1-1-claude", "worktree": str(tmp), "dirty": False},
                        "cleaned_losers": [{"index": 2}],
                    },
                ),
                redirect_stdout(out),
            ):
                rc = cmd_race(parser.parse_args(["pick", "1", "--clean-losers", "--config", cfg_path]))
            self.assertEqual(rc, 0)
            self.assertIn("Merged race winner", out.getvalue())

            out = io.StringIO()
            with (
                mock.patch(
                    "panemog.race.clean_race",
                    return_value={
                        "race_id": "r1",
                        "session": "panemog",
                        "record_removed": True,
                        "contestants": [
                            {
                                "index": 1,
                                "agent": "claude",
                                "pane_closed": True,
                                "worktree_removed": True,
                                "branch_deleted": False,
                                "branch_kept_unmerged": True,
                            }
                        ],
                        "errors": [],
                    },
                ),
                redirect_stdout(out),
            ):
                rc = cmd_race(parser.parse_args(["clean", "--config", cfg_path]))
            self.assertEqual(rc, 0)
            self.assertIn("branch kept (unmerged)", out.getvalue())
            self.assertIn("Cleaned race r1.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
