# -*- coding: utf-8 -*-
"""
针对 ``media_harvest_routes`` 的最小回归测试：

- start 接受合法参数后立刻返回 ``job_id`` 并进入 ``watching``
- status 在没有该 ``job_id`` 时返回 404
- 真实的 ``watch_and_harvest_download`` 命中下载文件后进入 ``collected``
- 超时没有文件则进入 ``timed_out``
- cancel 设置后会快速进入 ``cancelled``，并且 watch 线程随之退出
- 非法请求体（缺字段、坏类型）返回 400
- 整个进程内启动任意后台线程崩溃也不能让服务进程崩溃
"""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch


# ``tests/test_*.py`` -> 上一级是 ``F:/aide``，因此 server 目录位于 ``parents[1] / "server"``
SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER_DIR))

from flask import Flask  # noqa: E402

from routes import media_harvest_routes as harvest_routes  # noqa: E402


def _make_client():
    """每个用例一份独立的 Flask app + test_client，避免 ``_jobs`` 注册表互相污染。"""
    app = Flask(__name__)
    app.register_blueprint(harvest_routes.media_harvest_bp)
    return app.test_client()


def _reset_jobs():
    """清空模块级 ``_jobs`` 注册表，让用例之间互相独立。

    ``_jobs`` 是 media_harvest_routes 模块的单例 dict；不同测试之间如果不重置，
    之前的终止/活跃作业会污染后续测试的容量计数。
    """
    with harvest_routes._jobs_lock:
        harvest_routes._jobs.clear()


def _wait_for_status(client, job_id, targets, timeout=15.0):
    """轮询直到作业状态进入 ``targets``，或返回最新快照用于断言。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        resp = client.get(f"/api/media/harvest/{job_id}")
        if resp.status_code == 404:
            return None
        last = resp.get_json()
        if last and last.get("status") in targets:
            return last
        time.sleep(0.1)
    return last


class StartAndStatusTests(unittest.TestCase):
    def setUp(self):
        _reset_jobs()
        self.client = _make_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_start_returns_job_id_and_watching(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(self.tmpdir / "out.mp4"),
                "timeout": 30,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        self.assertEqual(202, resp.status_code)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual("watching", body["status"])
        self.assertEqual(16, len(body["job_id"]))

    def test_status_returns_watching_immediately(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(self.tmpdir / "out.mp4"),
                "timeout": 5,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        job_id = resp.get_json()["job_id"]
        snap = self.client.get(f"/api/media/harvest/{job_id}").get_json()
        self.assertTrue(snap["ok"])
        self.assertIn(snap["status"], {"watching", "timed_out"})

    def test_status_unknown_job_is_404(self):
        resp = self.client.get("/api/media/harvest/nonexistent_job")
        self.assertEqual(404, resp.status_code)
        self.assertFalse(resp.get_json()["ok"])


class RequestValidationTests(unittest.TestCase):
    def setUp(self):
        _reset_jobs()
        self.client = _make_client()

    def test_missing_target_path_returns_400(self):
        resp = self.client.post("/api/media/harvest/start", json={"timeout": 30})
        self.assertEqual(400, resp.status_code)
        self.assertIn("target_path", resp.get_json()["error"])

    def test_dom_harvest_fails_before_dispatch_when_no_collector_is_live(self):
        with patch("cdp_browser._page_for_target", return_value=None), patch(
            "routes.web_injection_command_routes.is_web_target_extension_live",
            return_value=False,
        ):
            resp = self.client.post(
                "/api/media/harvest/start",
                json={
                    "target_path": "F:/out.mp4",
                    "timeout": 30,
                    "target": {"id": "target_dreamina_1", "cdp_port": 9225},
                    "harvest_rule": {"mode": "video_src", "fetch_mode": "server"},
                },
            )
        self.assertEqual(409, resp.status_code)
        body = resp.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("没有可用的视频抓取通道", body["error"])

    def test_bad_timeout_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": "F:/tmp/x.mp4", "timeout": "soon"},
        )
        self.assertEqual(400, resp.status_code)

    def test_non_positive_timeout_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": "F:/tmp/x.mp4", "timeout": 0},
        )
        self.assertEqual(400, resp.status_code)

    def test_bad_min_mtime_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": "F:/tmp/x.mp4", "min_mtime": "yesterday"},
        )
        self.assertEqual(400, resp.status_code)

    def test_bad_custom_dir_type_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": "F:/tmp/x.mp4", "custom_dir": 12345},
        )
        self.assertEqual(400, resp.status_code)

    def test_target_path_integer_returns_400(self):
        # 数字 target_path 必须 400 而不是 500 —— 校验类型先于 strip()
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": 12345, "timeout": 30},
        )
        self.assertEqual(400, resp.status_code)
        self.assertIn("string", resp.get_json()["error"])

    def test_target_path_list_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": ["x.mp4"], "timeout": 30},
        )
        self.assertEqual(400, resp.status_code)

    def test_target_path_null_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={"target_path": None, "timeout": 30},
        )
        self.assertEqual(400, resp.status_code)
        self.assertIn("required", resp.get_json()["error"])

    def test_invalid_json_body_returns_400(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(400, resp.status_code)


class SuccessAndFailureTests(unittest.TestCase):
    def setUp(self):
        _reset_jobs()
        self.client = _make_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_success_path_records_collected(self):
        target_path = self.tmpdir / "harvested.mp4"
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(target_path),
                "timeout": 15,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 30,
            },
        )
        self.assertEqual(202, resp.status_code)
        job_id = resp.get_json()["job_id"]

        # 立刻在 custom_dir 里放一个未来 mtime 的文件，让 watcher 命中
        future_mtime = time.time() + 30
        fake = self.tmpdir / "downloaded.mp4"
        fake.write_bytes(b"hello-aide-video")
        os.utime(fake, (future_mtime, future_mtime))

        snap = _wait_for_status(self.client, job_id, {"collected", "timed_out"}, timeout=15.0)
        self.assertIsNotNone(snap)
        self.assertEqual("collected", snap["status"], msg=str(snap))
        self.assertTrue(snap["result"]["ok"])
        self.assertTrue(target_path.exists())

    def test_timeout_records_timed_out(self):
        target_path = self.tmpdir / "nope.mp4"
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(target_path),
                "timeout": 2,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        self.assertEqual(202, resp.status_code)
        job_id = resp.get_json()["job_id"]

        snap = _wait_for_status(self.client, job_id, {"timed_out"}, timeout=10.0)
        self.assertIsNotNone(snap)
        self.assertEqual("timed_out", snap["status"])

    def test_failed_status_when_harvest_crashes(self):
        # 必须先打 patch 再触发 start，避免后台线程在 patch 生效前已经调用原函数
        with patch(
            "routes.media_harvest_routes.media_watcher.watch_and_harvest_download",
            side_effect=RuntimeError("boom"),
        ):
            resp = self.client.post(
                "/api/media/harvest/start",
                json={
                    "target_path": str(self.tmpdir / "x.mp4"),
                    "timeout": 5,
                    "custom_dir": str(self.tmpdir),
                    "min_mtime": time.time() + 600,
                },
            )
            self.assertEqual(202, resp.status_code)
            job_id = resp.get_json()["job_id"]
            snap = _wait_for_status(self.client, job_id, {"failed"}, timeout=10.0)
        self.assertIsNotNone(snap)
        self.assertEqual("failed", snap["status"])
        self.assertIn("boom", snap["result"]["error"])


class CancelTests(unittest.TestCase):
    def setUp(self):
        _reset_jobs()
        self.client = _make_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cancel_terminates_polling_quickly(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(self.tmpdir / "x.mp4"),
                "timeout": 30,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        self.assertEqual(202, resp.status_code)
        job_id = resp.get_json()["job_id"]

        started = time.time()
        cancel_resp = self.client.post(f"/api/media/harvest/{job_id}/cancel")
        elapsed = time.time() - started
        self.assertEqual(200, cancel_resp.status_code)
        self.assertEqual("cancelled", cancel_resp.get_json()["status"])
        # 真正终止轮询：不应当让客户端阻塞超过数秒
        self.assertLess(elapsed, 6.0)

        snap = self.client.get(f"/api/media/harvest/{job_id}").get_json()
        self.assertEqual("cancelled", snap["status"])

    def test_cancel_is_idempotent(self):
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(self.tmpdir / "x.mp4"),
                "timeout": 30,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        job_id = resp.get_json()["job_id"]

        first = self.client.post(f"/api/media/harvest/{job_id}/cancel").get_json()
        second = self.client.post(f"/api/media/harvest/{job_id}/cancel").get_json()
        self.assertEqual("cancelled", first["status"])
        self.assertEqual("cancelled", second["status"])

    def test_cancel_unknown_job_returns_404(self):
        resp = self.client.post("/api/media/harvest/zzz/cancel")
        self.assertEqual(404, resp.status_code)


class CancelWorkerTerminationTests(unittest.TestCase):
    """修复 #2：cancel 路由必须在后台 worker 真正结束后才返回响应。"""

    def setUp(self):
        _reset_jobs()
        self.client = _make_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cancel_response_only_after_worker_thread_finishes(self):
        # 用一个遵守 cancel_event 的 mock 替代 watch_and_harvest_download，
        # 让 worker 卡住直到 cancel 路由把 cancel_event 置位。
        worker_entered = threading.Event()

        def slow_watch(*args, cancel_event=None, **kwargs):
            worker_entered.set()
            if cancel_event is not None:
                # 阻塞等待 cancel_event；测试在调用 cancel 后就会 set 它。
                cancel_event.wait(timeout=10)
            return {"ok": False, "error": "cancelled"}

        with patch(
            "routes.media_harvest_routes.media_watcher.watch_and_harvest_download",
            slow_watch,
        ):
            resp = self.client.post(
                "/api/media/harvest/start",
                json={
                    "target_path": str(self.tmpdir / "x.mp4"),
                    "timeout": 30,
                    "custom_dir": str(self.tmpdir),
                    "min_mtime": time.time() + 600,
                },
            )
            self.assertEqual(202, resp.status_code)
            job_id = resp.get_json()["job_id"]

            # 等待 worker 进入 slow_watch 并阻塞在 cancel_event.wait()
            self.assertTrue(worker_entered.wait(5))
            worker_name = f"media-harvest-{job_id}"
            # 等到对应名字的 worker 线程可见（避免旧测试残留线程干扰）
            deadline = time.time() + 3
            worker = None
            while time.time() < deadline and worker is None:
                matches = [t for t in threading.enumerate() if t.name == worker_name]
                if matches:
                    worker = matches[0]
                    break
                time.sleep(0.02)
            self.assertIsNotNone(worker, msg="worker thread not found")
            self.assertTrue(worker.is_alive(), msg="worker must be alive before cancel")

            # cancel 必须等到 worker 真正退出才能返回
            cancel_resp = self.client.post(f"/api/media/harvest/{job_id}/cancel")
            self.assertEqual(200, cancel_resp.status_code)
            self.assertEqual("cancelled", cancel_resp.get_json()["status"])
            self.assertFalse(
                worker.is_alive(),
                msg="cancel returned but worker thread is still alive",
            )

    def test_status_shows_cancelling_while_worker_is_tearing_down(self):
        # 在 cancel 路由把 cancel_event.set() 之后、worker 完成之前，
        # GET status 应当观察到 "cancelling" 这个中间态，而不是直接变成终态。
        worker_can_finish = threading.Event()

        def slow_watch(*args, cancel_event=None, **kwargs):
            if cancel_event is not None:
                cancel_event.wait(timeout=10)
            worker_can_finish.wait(timeout=5)
            return {"ok": False, "error": "cancelled"}

        with patch(
            "routes.media_harvest_routes.media_watcher.watch_and_harvest_download",
            slow_watch,
        ):
            resp = self.client.post(
                "/api/media/harvest/start",
                json={
                    "target_path": str(self.tmpdir / "x.mp4"),
                    "timeout": 30,
                    "custom_dir": str(self.tmpdir),
                    "min_mtime": time.time() + 600,
                },
            )
            job_id = resp.get_json()["job_id"]

            # 后台线程单独跑 cancel，这样我们能在 worker 收尾期间观察状态。
            cancel_result = {}

            def do_cancel():
                cancel_result["resp"] = self.client.post(
                    f"/api/media/harvest/{job_id}/cancel"
                )

            threading.Thread(target=do_cancel, daemon=True).start()
            # 给 cancel 路由一点时间把 cancel_event set 上但仍在等 worker
            deadline = time.time() + 3
            seen_cancelling = False
            while time.time() < deadline:
                snap = self.client.get(f"/api/media/harvest/{job_id}").get_json()
                if snap.get("status") == "cancelling":
                    seen_cancelling = True
                    break
                time.sleep(0.02)
            self.assertTrue(seen_cancelling, msg="never observed intermediate cancelling state")
            worker_can_finish.set()


class CapacityTests(unittest.TestCase):
    """修复 #3：``_MAX_JOBS`` 上限到达后必须返回 429，绝不删除活跃作业。"""

    def setUp(self):
        _reset_jobs()
        self.client = _make_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)
        # 把上限压到 3，便于快速塞满
        self._max_jobs_patcher = patch.object(harvest_routes, "_MAX_JOBS", 3)
        self._max_jobs_patcher.start()
        # 让 worker 在 cancel_event 上永久阻塞，避免被自然清理
        entered = []
        entered_lock = threading.Lock()

        def slow_watch(*args, cancel_event=None, **kwargs):
            with entered_lock:
                entered.append(1)
            if cancel_event is not None:
                cancel_event.wait(timeout=30)
            return {"ok": False, "error": "cancelled"}

        self._entered = entered
        self._entered_lock = entered_lock
        self._watch_patcher = patch(
            "routes.media_harvest_routes.media_watcher.watch_and_harvest_download",
            slow_watch,
        )
        self._watch_patcher.start()

    def tearDown(self):
        self._watch_patcher.stop()
        self._max_jobs_patcher.stop()
        self.tmp.cleanup()

    def test_429_when_active_jobs_fill_capacity_and_active_jobs_preserved(self):
        job_ids = []
        for _ in range(3):
            resp = self.client.post(
                "/api/media/harvest/start",
                json={
                    "target_path": str(self.tmpdir / "x.mp4"),
                    "timeout": 30,
                    "custom_dir": str(self.tmpdir),
                    "min_mtime": time.time() + 600,
                },
            )
            self.assertEqual(202, resp.status_code)
            job_ids.append(resp.get_json()["job_id"])

        # 等到全部 3 个 worker 都进入 slow_watch 并阻塞
        deadline = time.time() + 5
        while time.time() < deadline and len(self._entered) < 3:
            time.sleep(0.05)
        self.assertEqual(3, len(self._entered))

        # 第 4 个必须返回 429，绝不能覆盖前面的活跃作业
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(self.tmpdir / "x.mp4"),
                "timeout": 30,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        self.assertEqual(429, resp.status_code)
        self.assertFalse(resp.get_json()["ok"])

        # 三个活跃作业必须仍然可查，且状态仍是 watching
        for jid in job_ids:
            r = self.client.get(f"/api/media/harvest/{jid}")
            self.assertEqual(200, r.status_code, msg=f"active job {jid} was wrongly removed")
            self.assertEqual("watching", r.get_json()["status"])

        # cleanup: cancel them all so daemon threads can exit
        for jid in job_ids:
            self.client.post(f"/api/media/harvest/{jid}/cancel")

    def test_capacity_recovers_after_terminal_jobs_are_pruned(self):
        # 让前 3 个作业正常走完到终态，slot 应被回收，第 4 个能成功。
        job_ids = []
        for _ in range(3):
            resp = self.client.post(
                "/api/media/harvest/start",
                json={
                    "target_path": str(self.tmpdir / "x.mp4"),
                    "timeout": 30,
                    "custom_dir": str(self.tmpdir),
                    "min_mtime": time.time() + 600,
                },
            )
            job_ids.append(resp.get_json()["job_id"])

        for jid in job_ids:
            self.client.post(f"/api/media/harvest/{jid}/cancel")

        # 等待所有作业进入终态
        deadline = time.time() + 5
        while time.time() < deadline:
            snaps = [
                self.client.get(f"/api/media/harvest/{jid}").get_json()
                for jid in job_ids
            ]
            if all(s["status"] == "cancelled" for s in snaps):
                break
            time.sleep(0.05)

        # 现在再 start 应当成功 —— 终态作业被强制驱逐，slot 恢复。
        resp = self.client.post(
            "/api/media/harvest/start",
            json={
                "target_path": str(self.tmpdir / "x.mp4"),
                "timeout": 30,
                "custom_dir": str(self.tmpdir),
                "min_mtime": time.time() + 600,
            },
        )
        self.assertEqual(202, resp.status_code, msg=resp.get_data(as_text=True))
        new_jid = resp.get_json()["job_id"]
        self.client.post(f"/api/media/harvest/{new_jid}/cancel")


class BackwardCompatTests(unittest.TestCase):
    """保证 ``media_watcher.watch_and_harvest_download`` 在没有 cancel_event 时行为不变。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_function_signature_accepts_cancel_event_default_none(self):
        sys.path.insert(0, str(SERVER_DIR))
        from media_watcher import watch_and_harvest_download

        target = self.tmpdir / "out.mp4"
        future = time.time() + 600
        result = watch_and_harvest_download(
            target_path=str(target),
            timeout_sec=2,
            custom_dir=str(self.tmpdir),
            min_mtime=future,
        )
        self.assertFalse(result["ok"])
        self.assertIn("Timeout", result["error"])


class ExtensionHarvestFallbackTests(unittest.TestCase):
    def test_bound_extension_returns_url_then_server_downloads_it(self):
        cancel_event = threading.Event()
        target = {"id": "target_dreamina_1", "launch_url": "https://dreamina.capcut.com/ai-tool/home"}
        rule = {"mode": "video_src", "video_selectors": ["video"], "wait_timeout_sec": 30}
        with patch(
            "routes.web_injection_command_routes.enqueue_web_command",
            return_value={"id": "command_1"},
        ) as enqueue, patch(
            "routes.web_injection_command_routes.wait_web_command",
            return_value={"id": "command_1", "status": "done"},
        ) as wait, patch(
            "routes.web_injection_command_routes.consume_web_command_details",
            return_value={
                "video_url": "https://cdn.example/video.mp4?token=secret",
                "page_url": target["launch_url"],
                "source": "dom",
            },
        ), patch(
            "cdp_browser.download_video_url",
            return_value={"ok": True, "target_path": "F:/out.mp4", "size": 1024},
        ) as download:
            result = harvest_routes._capture_video_via_bound_extension(
                target, rule, "F:/out.mp4", 30, cancel_event
            )

        self.assertTrue(result["ok"])
        self.assertEqual("harvest_video", enqueue.call_args.kwargs["action"])
        self.assertEqual(30, enqueue.call_args.kwargs["harvest_rule"]["wait_timeout_sec"])
        self.assertEqual(20.0, wait.call_args.kwargs["claim_timeout"])
        self.assertEqual("https://cdn.example/video.mp4?token=secret", download.call_args.args[0])

        with patch("routes.web_injection_command_routes.enqueue_web_command", return_value={"id": "command_2"}), \
             patch("routes.web_injection_command_routes.wait_web_command", return_value={"status": "failed", "error": "offline"}) as long_wait:
            harvest_routes._capture_video_via_bound_extension(target, rule, "F:/out.mp4", 600, cancel_event)
        self.assertEqual(90.0, long_wait.call_args.kwargs["claim_timeout"])


class ScanAllTabsTests(unittest.TestCase):
    def setUp(self):
        self.client = _make_client()

    def test_scan_all_tabs_aggregates_media_from_each_reachable_tab(self):
        tabs = [
            {
                "port": 9222,
                "url": "https://app.pixverse.ai/create",
                "title": "PixVerse",
                "webSocketDebuggerUrl": "ws://one",
            },
            {
                "port": 9223,
                "url": "https://dreamina.capcut.com/create",
                "title": "Dreamina",
                "webSocketDebuggerUrl": "ws://two",
            },
        ]

        def evaluate(tab, _expression, timeout):
            self.assertEqual(2.0, timeout)
            suffix = "one" if tab["port"] == 9222 else "two"
            return {
                "ok": True,
                "videos": [f"https://cdn.example/{suffix}.mp4"],
                "images": [f"https://cdn.example/{suffix}.jpg"],
            }

        with patch("cdp_browser.scan_all_open_tabs", return_value=tabs), patch(
            "cdp_browser.evaluate", side_effect=evaluate
        ):
            response = self.client.post(
                "/api/media/harvest/scan-all-tabs",
                json={"ports": [9222, 9223]},
            )

        self.assertEqual(200, response.status_code)
        payload = response.get_json()
        self.assertEqual(2, payload["total_videos"])
        self.assertEqual(2, payload["total_images"])
        self.assertEqual({9222, 9223}, {tab["port"] for tab in payload["tabs"]})

    def test_scan_all_tabs_rejects_invalid_minimum_image_width(self):
        response = self.client.post(
            "/api/media/harvest/scan-all-tabs",
            json={"ports": [9222], "min_image_width": "not-a-number"},
        )
        self.assertEqual(400, response.status_code)
        self.assertIn("min_image_width", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
