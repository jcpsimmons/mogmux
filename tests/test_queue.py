import argparse
import fcntl
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
from unittest import mock

from panemog.history import read_history
from panemog.queue import (
    DEFAULT_SETTLE_SECONDS,
    clear_queue,
    cmd_queue,
    enqueue_prompt,
    load_queues,
    process_queues_once,
    queue_path,
    set_queue_paused,
)
from panemog.state import load_pane_state, save_pane_state


def _run_cmd(args: argparse.Namespace) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cmd_queue(args)
    return rc, out.getvalue(), err.getvalue()


class QueueStorageTests(unittest.TestCase):
    def test_queue_path_uses_state_dir_and_sanitizes_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(
                    queue_path("panemog"),
                    Path(tmp) / "queues" / "panemog.json",
                )
                self.assertEqual(
                    queue_path(""),
                    Path(tmp) / "queues" / "default.json",
                )
                self.assertEqual(
                    queue_path("my/sess:1"),
                    Path(tmp) / "queues" / "mysess1.json",
                )

    def test_load_queues_missing_and_corrupt_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                self.assertEqual(load_queues("panemog"), {"panes": {}})
                # Reading missing session should not leave empty queues directory behind.
                self.assertFalse(queue_path("panemog").parent.exists())

                p = queue_path("panemog")
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("{corrupt json", encoding="utf-8")
                self.assertEqual(load_queues("panemog"), {"panes": {}})

                p.write_text('["not", "a", "dict"]', encoding="utf-8")
                self.assertEqual(load_queues("panemog"), {"panes": {}})

    def test_enqueue_list_clear_pause_resume_and_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                it1 = enqueue_prompt("s1", "terminal_3", "first task", now=100.0)
                it2 = enqueue_prompt("s1", "3", "second task", now=101.0)
                it3 = enqueue_prompt("s1", "0", "pane zero task", now=102.0)

                self.assertEqual(it1["text"], "first task")
                self.assertEqual(it1["added_at"], 100.0)
                self.assertTrue(it1["id"])
                self.assertNotEqual(it1["id"], it2["id"])

                q = load_queues("s1")
                self.assertEqual(set(q["panes"].keys()), {"3", "0"})
                self.assertFalse(q["panes"]["3"]["paused"])
                self.assertEqual(
                    [it["text"] for it in q["panes"]["3"]["items"]],
                    ["first task", "second task"],
                )

                paused_entry = set_queue_paused("s1", "terminal_3", True)
                self.assertTrue(paused_entry["paused"])
                self.assertTrue(load_queues("s1")["panes"]["3"]["paused"])

                resumed_entry = set_queue_paused("s1", "3", False)
                self.assertFalse(resumed_entry["paused"])
                self.assertFalse(load_queues("s1")["panes"]["3"]["paused"])

                # Pause a pane that does not yet have items.
                new_paused = set_queue_paused("s1", "9", True)
                self.assertEqual(new_paused, {"paused": True, "items": []})

                cleared_p3 = clear_queue("s1", "terminal_3")
                self.assertEqual(cleared_p3, 2)
                self.assertNotIn("3", load_queues("s1")["panes"])
                self.assertEqual(clear_queue("s1", "3"), 0)

                cleared_all = clear_queue("s1")
                self.assertEqual(cleared_all, 1)
                self.assertEqual(load_queues("s1"), {"panes": {}})

    def test_enqueue_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                with self.assertRaises(ValueError):
                    enqueue_prompt("s1", "", "hello")
                with self.assertRaises(ValueError):
                    enqueue_prompt("s1", "terminal_", "hello")
                with self.assertRaises(ValueError):
                    enqueue_prompt("s1", "3", "   ")

    def test_flock_used_and_concurrent_enqueues_preserve_all_items(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                with mock.patch("panemog.queue.fcntl.flock", wraps=fcntl.flock) as mock_flock:
                    enqueue_prompt("s1", "3", "locked check", now=10.0)
                modes = [call.args[1] for call in mock_flock.call_args_list]
                self.assertIn(fcntl.LOCK_EX, modes)
                self.assertIn(fcntl.LOCK_UN, modes)

                clear_queue("s1")
                errors: list[Exception] = []

                def worker(idx: int) -> None:
                    try:
                        for j in range(10):
                            enqueue_prompt("s1", "3", f"task-{idx}-{j}", now=100.0 + idx)
                    except Exception as exc:
                        errors.append(exc)

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

                self.assertEqual(errors, [])
                items = load_queues("s1")["panes"]["3"]["items"]
                self.assertEqual(len(items), 40)
                self.assertEqual(len({it["id"] for it in items}), 40)


class QueueProcessTests(unittest.TestCase):
    def test_process_dispatches_done_idle_fresh_after_settle_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "1",
                    {
                        "pane_id": "1",
                        "agent": "claude",
                        "status": "done",
                        "status_since": 100.0,
                        "title": "pane one",
                        "cwd": "/tmp/repo1",
                        "flash_token": "tok-1",
                        "flash_mode": "done",
                        "focus_source": "auto",
                    },
                )
                save_pane_state(
                    "panemog",
                    "terminal_2",
                    {
                        "pane_id": "terminal_2",
                        "agent": "agy",
                        "status": "idle",
                        "status_since": 100.0,
                        "title": "pane two",
                        "cwd": "/tmp/repo2",
                    },
                )
                save_pane_state(
                    "panemog",
                    "10",
                    {
                        "pane_id": "10",
                        "agent": "codex",
                        "status": "fresh",
                        "status_since": 100.0,
                        "title": "new session",
                        "cwd": "/tmp/repo10",
                    },
                )

                enqueue_prompt("panemog", "1", "prompt 1a", now=90.0)
                enqueue_prompt("panemog", "1", "prompt 1b", now=91.0)
                enqueue_prompt("panemog", "2", "prompt 2a", now=92.0)
                enqueue_prompt("panemog", "10", "prompt 10a", now=93.0)

                sent: list[tuple[str, str, str]] = []

                def fake_sender(session: str, pane_id: str, text: str) -> bool:
                    sent.append((session, pane_id, text))
                    return True

                # Default settle_seconds is 2.5: at now=102.4 nothing is settled yet.
                self.assertEqual(DEFAULT_SETTLE_SECONDS, 2.5)
                early = process_queues_once(
                    "panemog", {}, now=102.4, sender_fn=fake_sender
                )
                self.assertEqual(early, [])
                self.assertEqual(sent, [])

                # At now=102.5 (102.5 - 100.0 == 2.5), all three panes dispatch head item.
                dispatched = process_queues_once(
                    "panemog", {}, now=102.5, sender_fn=fake_sender
                )
                self.assertEqual(
                    [(d["pane_id"], d["text"]) for d in dispatched],
                    [("1", "prompt 1a"), ("2", "prompt 2a"), ("10", "prompt 10a")],
                )
                self.assertEqual(
                    sent,
                    [
                        ("panemog", "terminal_1", "prompt 1a"),
                        ("panemog", "terminal_2", "prompt 2a"),
                        ("panemog", "terminal_10", "prompt 10a"),
                    ],
                )

                # State updated to working & flash fields cleared, preserving storage key.
                st1 = load_pane_state("panemog", "1")
                self.assertEqual(st1["status"], "working")
                self.assertEqual(st1["status_since"], 102.5)
                self.assertNotIn("flash_token", st1)
                self.assertNotIn("flash_mode", st1)
                self.assertNotIn("focus_source", st1)

                st2 = load_pane_state("panemog", "terminal_2")
                self.assertEqual(st2["status"], "working")
                st10 = load_pane_state("panemog", "10")
                self.assertEqual(st10["status"], "working")

                # Pane 1 still has prompt 1b queued, but now it's working so next tick skips it.
                q_after = load_queues("panemog")
                self.assertEqual(
                    [it["text"] for it in q_after["panes"]["1"]["items"]],
                    ["prompt 1b"],
                )
                self.assertEqual(q_after["panes"]["2"]["items"], [])
                self.assertEqual(
                    process_queues_once("panemog", {}, now=200.0, sender_fn=fake_sender),
                    [],
                )

                # History recorded queue_dispatch events.
                events = read_history(session="panemog")
                self.assertEqual(len(events), 3)
                self.assertEqual(
                    [ev["kind"] for ev in events],
                    ["queue_dispatch", "queue_dispatch", "queue_dispatch"],
                )
                self.assertEqual([ev["pane_id"] for ev in events], ["1", "terminal_2", "10"])

    def test_custom_settle_seconds_and_missing_timestamp_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {"pane_id": "3", "agent": "claude", "status": "idle", "status_since": 100.0},
                )
                save_pane_state(
                    "panemog",
                    "4",
                    {"pane_id": "4", "agent": "claude", "status": "idle"},
                )
                enqueue_prompt("panemog", "3", "custom settle", now=50.0)
                enqueue_prompt("panemog", "4", "missing since", now=50.0)

                cfg = {"queue": {"settle_seconds": 5.0}}
                sent: list[tuple[str, str]] = []

                def two_arg_sender(pane_id: str, text: str) -> bool:
                    sent.append((pane_id, text))
                    return True

                self.assertEqual(
                    process_queues_once("panemog", cfg, now=104.9, sender_fn=two_arg_sender),
                    [],
                )
                res = process_queues_once("panemog", cfg, now=105.0, sender_fn=two_arg_sender)
                self.assertEqual(len(res), 1)
                self.assertEqual(res[0]["pane_id"], "3")
                self.assertEqual(sent, [("terminal_3", "custom settle")])
                # Pane 4 lacking status_since/updated must never dispatch.
                self.assertEqual(
                    len(load_queues("panemog")["panes"]["4"]["items"]),
                    1,
                )

    def test_settle_fallbacks_and_future_status_since_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                # Updated fallback when status_since omitted.
                save_pane_state(
                    "panemog",
                    "1",
                    {"pane_id": "1", "agent": "agy", "status": "idle", "updated": 100.0},
                )
                # Clock skew / future status_since must not dispatch even with settle=0.
                save_pane_state(
                    "panemog",
                    "2",
                    {"pane_id": "2", "agent": "agy", "status": "idle", "status_since": 200.0},
                )
                enqueue_prompt("panemog", "1", "fallback updated", now=50.0)
                enqueue_prompt("panemog", "2", "future since", now=50.0)

                # Invalid settle_seconds values safely fall back to DEFAULT_SETTLE_SECONDS (2.5).
                for bad_cfg in (
                    {"queue": None},
                    {"queue": {"settle_seconds": -5}},
                    {"queue": {"settle_seconds": "bad"}},
                    {"queue": {"settle_seconds": True}},
                ):
                    self.assertEqual(
                        process_queues_once("panemog", bad_cfg, now=102.4, sender_fn=lambda *_: True),
                        [],
                    )

                res = process_queues_once(
                    "panemog",
                    {"queue": {"settle_seconds": "bad"}},
                    now=102.5,
                    sender_fn=lambda *_: True,
                )
                self.assertEqual([d["pane_id"] for d in res], ["1"])
                self.assertEqual(
                    process_queues_once(
                        "panemog",
                        {"queue": {"settle_seconds": 0.0}},
                        now=150.0,
                        sender_fn=lambda *_: True,
                    ),
                    [],
                )

    def test_waiting_safety_block_and_paused_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "agent": "claude",
                        "status": "waiting",
                        "status_since": 1.0,
                        "title": "permission prompt",
                    },
                )
                save_pane_state(
                    "panemog",
                    "4",
                    {
                        "pane_id": "4",
                        "agent": "agy",
                        "status": "idle",
                        "status_since": 1.0,
                        "title": "paused pane",
                    },
                )
                save_pane_state(
                    "panemog",
                    "5",
                    {
                        "pane_id": "5",
                        "agent": "claude",
                        "status": "working",
                        "status_since": 1.0,
                    },
                )

                enqueue_prompt("panemog", "3", "do not interrupt waiting", now=2.0)
                enqueue_prompt("panemog", "4", "do not run while paused", now=2.0)
                enqueue_prompt("panemog", "5", "do not interrupt working", now=2.0)
                enqueue_prompt("panemog", "6", "untracked pane", now=2.0)
                set_queue_paused("panemog", "4", True)

                calls: list[str] = []
                res = process_queues_once(
                    "panemog",
                    {"queue": {"settle_seconds": 0.0}},
                    now=10000.0,
                    sender_fn=lambda _s, p, t: calls.append(f"{p}:{t}") or True,
                )
                self.assertEqual(res, [])
                self.assertEqual(calls, [])
                self.assertEqual(load_pane_state("panemog", "3")["status"], "waiting")
                self.assertEqual(len(load_queues("panemog")["panes"]["3"]["items"]), 1)
                self.assertEqual(len(load_queues("panemog")["panes"]["4"]["items"]), 1)
                self.assertEqual(read_history(session="panemog"), [])

                # Resuming pane 4 allows dispatch on next tick.
                set_queue_paused("panemog", "4", False)
                res2 = process_queues_once(
                    "panemog",
                    {},
                    now=10000.0,
                    sender_fn=lambda _s, p, t: calls.append(f"{p}:{t}") or True,
                )
                self.assertEqual(len(res2), 1)
                self.assertEqual(res2[0]["pane_id"], "4")
                self.assertEqual(calls, ["terminal_4:do not run while paused"])

    def test_send_failure_and_exception_retain_item_and_leave_state_intact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"PANEMOG_STATE_DIR": tmp}, clear=False):
                save_pane_state(
                    "panemog",
                    "3",
                    {
                        "pane_id": "3",
                        "agent": "claude",
                        "status": "idle",
                        "status_since": 100.0,
                        "title": "flaky pane",
                    },
                )
                it1 = enqueue_prompt("panemog", "3", "first", now=101.0)
                it2 = enqueue_prompt("panemog", "3", "second", now=102.0)

                # Case 1: sender returns False.
                res_false = process_queues_once(
                    "panemog", {}, now=110.0, sender_fn=lambda _s, _p, _t: False
                )
                self.assertEqual(res_false, [])
                items = load_queues("panemog")["panes"]["3"]["items"]
                self.assertEqual([i["id"] for i in items], [it1["id"], it2["id"]])
                self.assertEqual(load_pane_state("panemog", "3")["status"], "idle")
                self.assertEqual(read_history(session="panemog"), [])

                # Case 2: default sender.send_to_pane raises RuntimeError.
                with mock.patch(
                    "panemog.sender.send_to_pane",
                    side_effect=RuntimeError("zellij disconnected"),
                ):
                    res_exc = process_queues_once("panemog", {}, now=111.0)
                self.assertEqual(res_exc, [])
                items_after_exc = load_queues("panemog")["panes"]["3"]["items"]
                self.assertEqual(
                    [i["id"] for i in items_after_exc],
                    [it1["id"], it2["id"]],
                )
                self.assertEqual(load_pane_state("panemog", "3")["status"], "idle")
                self.assertEqual(read_history(session="panemog"), [])

                # Case 3: default sender.send_to_pane recovers and succeeds.
                with mock.patch(
                    "panemog.sender.send_to_pane",
                    return_value=True,
                ) as mock_send:
                    res_ok = process_queues_once("panemog", {}, now=112.0)
                mock_send.assert_called_once_with("panemog", "terminal_3", "first")
                self.assertEqual(len(res_ok), 1)
                self.assertEqual(res_ok[0]["id"], it1["id"])
                self.assertEqual(
                    [i["id"] for i in load_queues("panemog")["panes"]["3"]["items"]],
                    [it2["id"]],
                )
                self.assertEqual(load_pane_state("panemog", "3")["status"], "working")
                self.assertEqual(len(read_history(session="panemog")), 1)


class CmdQueueCliTests(unittest.TestCase):
    def test_cmd_queue_add_list_pause_resume_clear_json_and_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            cfg_path.write_text('[grid]\nsession = "work"\n', encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "ZELLIJ_SESSION_NAME": ""},
                clear=False,
            ):
                # Add with multi-word prompt & --json
                rc, out, err = _run_cmd(
                    argparse.Namespace(
                        queue_action="add",
                        target="terminal_3",
                        prompt=["run", "unit", "tests"],
                        session="work",
                        config=str(cfg_path),
                        json=True,
                    )
                )
                self.assertEqual(rc, 0, err)
                payload_add = json.loads(out)
                self.assertEqual(payload_add["action"], "add")
                self.assertEqual(payload_add["pane_id"], "3")
                self.assertEqual(payload_add["term_id"], "terminal_3")
                self.assertEqual(payload_add["item"]["text"], "run unit tests")
                self.assertEqual(payload_add["queue_length"], 1)

                # Add pane 0 (edge case: falsy int/zero string) falling back to cfg session
                rc0, out0, err0 = _run_cmd(
                    argparse.Namespace(
                        queue_action="add",
                        target=0,
                        prompt="check pane zero",
                        config=str(cfg_path),
                        json=False,
                    )
                )
                self.assertEqual(rc0, 0, err0)
                self.assertIn("pane 0", out0)

                # Pause & resume
                rc_p, out_p, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="pause",
                        target="3",
                        session="work",
                        config=str(cfg_path),
                        json=True,
                    )
                )
                self.assertEqual(rc_p, 0)
                self.assertTrue(json.loads(out_p)["paused"])

                # Text list shows paused indicator and items
                rc_l_txt, out_l_txt, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="list",
                        session="work",
                        config=str(cfg_path),
                        json=False,
                    )
                )
                self.assertEqual(rc_l_txt, 0)
                self.assertIn("Pane 3 [paused]", out_l_txt)
                self.assertIn("run unit tests", out_l_txt)
                self.assertIn("Pane 0 [active]", out_l_txt)

                rc_r, out_r, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="resume",
                        target="3",
                        session="work",
                        config=str(cfg_path),
                        json=True,
                    )
                )
                self.assertEqual(rc_r, 0)
                self.assertFalse(json.loads(out_r)["paused"])

                # List JSON
                rc_l, out_l, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="list",
                        session="work",
                        config=str(cfg_path),
                        json=True,
                    )
                )
                self.assertEqual(rc_l, 0)
                listed = json.loads(out_l)
                self.assertEqual(set(listed["panes"].keys()), {"0", "3"})

                # Clear single target
                rc_c1, out_c1, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="clear",
                        target="3",
                        session="work",
                        config=str(cfg_path),
                        json=True,
                    )
                )
                self.assertEqual(rc_c1, 0)
                self.assertEqual(json.loads(out_c1)["cleared"], 1)

                # Clear remaining all
                rc_ca, out_ca, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="clear",
                        target=None,
                        session="work",
                        config=str(cfg_path),
                        json=True,
                    )
                )
                self.assertEqual(rc_ca, 0)
                self.assertEqual(json.loads(out_ca)["cleared"], 1)

                rc_empty, out_empty, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="list",
                        session="work",
                        config=str(cfg_path),
                        json=False,
                    )
                )
                self.assertEqual(rc_empty, 0)
                self.assertIn("No queued prompts", out_empty)

    def test_cmd_queue_next_force_dispatches_and_handles_failure_and_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "ZELLIJ_SESSION_NAME": ""},
                clear=False,
            ):
                save_pane_state(
                    "panemog",
                    "5",
                    {
                        "pane_id": "5",
                        "agent": "claude",
                        "status": "idle",
                        "status_since": 9999999999.0,  # far future / unsettled
                        "title": "auth refactor",
                    },
                )
                enqueue_prompt("panemog", "5", "first forced", now=10.0)
                enqueue_prompt("panemog", "5", "second waiting", now=11.0)
                set_queue_paused("panemog", "5", True)

                # Failed send retains item and exits 1.
                with (
                    mock.patch("panemog.queue.list_panes", return_value=[]),
                    mock.patch("panemog.sender.send_to_pane", return_value=False),
                ):
                    rc_fail, out_fail, _ = _run_cmd(
                        argparse.Namespace(
                            queue_action="next",
                            target="auth",
                            session="panemog",
                            json=True,
                        )
                    )
                self.assertEqual(rc_fail, 1)
                fail_payload = json.loads(out_fail)
                self.assertFalse(fail_payload["dispatched"])
                self.assertEqual(fail_payload["reason"], "send_failed")
                self.assertEqual(len(load_queues("panemog")["panes"]["5"]["items"]), 2)

                # Force-send bypasses pause and settle gate; title target resolved via states.
                with (
                    mock.patch("panemog.queue.list_panes", return_value=[]),
                    mock.patch("panemog.sender.send_to_pane", return_value=True) as mock_send,
                ):
                    rc_ok, out_ok, err_ok = _run_cmd(
                        argparse.Namespace(
                            queue_action="next",
                            target="auth",
                            session="panemog",
                            json=True,
                        )
                    )
                self.assertEqual(rc_ok, 0, err_ok)
                mock_send.assert_called_once_with("panemog", "terminal_5", "first forced")
                ok_payload = json.loads(out_ok)
                self.assertTrue(ok_payload["dispatched"])
                self.assertEqual(ok_payload["remaining"], 1)
                self.assertEqual(load_pane_state("panemog", "5")["status"], "working")
                self.assertTrue(load_queues("panemog")["panes"]["5"]["paused"])
                self.assertEqual(len(read_history(session="panemog")), 1)

                # Dispatch second via text mode then test empty queue next.
                with mock.patch("panemog.sender.send_to_pane", return_value=True):
                    rc_ok2, out_ok2, _ = _run_cmd(
                        argparse.Namespace(
                            queue_action="next",
                            target="5",
                            session="panemog",
                            json=False,
                        )
                    )
                self.assertEqual(rc_ok2, 0)
                self.assertIn("0 remaining", out_ok2)

                rc_empty, _, err_empty = _run_cmd(
                    argparse.Namespace(
                        queue_action="next",
                        target="5",
                        session="panemog",
                        json=False,
                    )
                )
                self.assertEqual(rc_empty, 1)
                self.assertIn("empty", err_empty)

    def test_cmd_queue_error_cases_and_live_pane_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                os.environ,
                {"PANEMOG_STATE_DIR": tmp, "ZELLIJ_SESSION_NAME": "env-sess"},
                clear=False,
            ):
                rc_none, _, err_none = _run_cmd(argparse.Namespace(queue_action=None))
                self.assertEqual(rc_none, 2)
                self.assertIn("Usage:", err_none)

                rc_bad, _, err_bad = _run_cmd(argparse.Namespace(queue_action="bogus"))
                self.assertEqual(rc_bad, 2)
                self.assertIn("unknown queue action", err_bad)

                rc_notgt, _, _ = _run_cmd(
                    argparse.Namespace(queue_action="add", target=None, prompt="hi")
                )
                self.assertEqual(rc_notgt, 2)

                rc_noprompt, _, _ = _run_cmd(
                    argparse.Namespace(queue_action="add", target="3", prompt="   ")
                )
                self.assertEqual(rc_noprompt, 2)

                # Live panes ambiguity check + ZELLIJ_SESSION_NAME fallback.
                panes = [
                    {"id": 1, "is_plugin": False, "is_suppressed": False, "title": "claude task a"},
                    {"id": 2, "is_plugin": False, "is_suppressed": False, "title": "claude task b"},
                ]
                with mock.patch("panemog.queue.list_panes", return_value=panes):
                    rc_ambig, _, err_ambig = _run_cmd(
                        argparse.Namespace(
                            queue_action="add",
                            target="claude",
                            prompt="go",
                            session="panemog",
                        )
                    )
                self.assertEqual(rc_ambig, 1)
                self.assertIn("multiple panes", err_ambig)

                with mock.patch("panemog.queue.list_panes", return_value=panes):
                    rc_one, out_one, err_one = _run_cmd(
                        argparse.Namespace(
                            queue_action="add",
                            target="task b",
                            prompt="go",
                            json=True,
                        )
                    )
                self.assertEqual(rc_one, 0, err_one)
                payload_one = json.loads(out_one)
                self.assertEqual(payload_one["pane_id"], "2")
                self.assertEqual(payload_one["session"], "env-sess")

                # Alternative Namespace attrs (`action`, `text`) and `list <target>`.
                rc_alt, out_alt, err_alt = _run_cmd(
                    argparse.Namespace(
                        action="add",
                        target="1",
                        text=["alt", "attrs"],
                        session="env-sess",
                        json=True,
                    )
                )
                self.assertEqual(rc_alt, 0, err_alt)
                self.assertEqual(json.loads(out_alt)["item"]["text"], "alt attrs")

                rc_lt, out_lt, _ = _run_cmd(
                    argparse.Namespace(
                        queue_action="list",
                        target="2",
                        session="env-sess",
                        json=True,
                    )
                )
                self.assertEqual(rc_lt, 0)
                self.assertEqual(list(json.loads(out_lt)["panes"].keys()), ["2"])

                # Status keyword target matches title literally without broadcasting.
                kw_panes = [
                    {"id": 3, "is_plugin": False, "is_suppressed": False, "title": "idle watcher"},
                    {"id": 4, "is_plugin": False, "is_suppressed": False, "title": "build fix"},
                ]
                with mock.patch("panemog.queue.list_panes", return_value=kw_panes):
                    rc_kw, out_kw, err_kw = _run_cmd(
                        argparse.Namespace(
                            queue_action="add",
                            target="idle",
                            prompt="ping",
                            session="env-sess",
                            json=True,
                        )
                    )
                self.assertEqual(rc_kw, 0, err_kw)
                self.assertEqual(json.loads(out_kw)["pane_id"], "3")


if __name__ == "__main__":
    unittest.main()
