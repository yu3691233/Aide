# -*- coding: utf-8 -*-
"""
AideLink Media Harvest HTTP Bridge.

在已有 ``media_watcher.watch_and_harvest_download`` 之上叠加一个最薄、可取消、可查询
的 HTTP 桥，供 ``F:\\aide-video`` 桌面客户端的 “开始监听 / 停止监听 / 状态查询” 调用。

约束：
- 仅复用 ``media_watcher`` 与 ``flask.Blueprint``；不新增任何鉴权层。
- 启动后立即返回 ``job_id``，后台线程跑 ``watch_and_harvest_download``。
- ``cancel`` 必须等到后台 watcher 真正退出后才返回响应（通过 ``done_event`` 实现）。
- 作业状态集合：``watching`` / ``cancelling``（中间态）/ ``collected`` /
  ``timed_out`` / ``failed`` / ``cancelled``（终态）。
- 内存作业数量有上限；只清理终态作业；活跃作业被强制删除；容量耗尽时返回 429。
- worker 只捕获 ``Exception``，``KeyboardInterrupt`` / ``SystemExit`` 一律向上传播。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

import media_watcher


logger = logging.getLogger(__name__)

media_harvest_bp = Blueprint("media_harvest", __name__)


# 内存中最多保留多少个作业（含终态），超过后清理最老的终态作业。
_MAX_JOBS = 64

# 终态作业的 TTL（秒）。到期后将被清理，避免长时间内存堆积。
_TERMINAL_TTL_SECONDS = 30 * 60

# ``cancel`` 后等待作业真正进入终态的最大秒数。
_CANCEL_WAIT_SECONDS = 5.0

# ``watch`` 单次允许的最大 timeout（秒），避免一次请求把线程挂太久。
_MAX_TIMEOUT_SECONDS = 3600

_TERMINAL_STATUSES = frozenset({"collected", "timed_out", "failed", "cancelled"})


_jobs: Dict[str, Dict[str, Any]] = {}
_jobs_lock = threading.Lock()


# ------------------------------------------------------------
# 内部辅助
# ------------------------------------------------------------

def _job_snapshot(job: Dict[str, Any]) -> Dict[str, Any]:
    """只返回对外可序列化字段；不暴露内部 Event / threading 原语。"""
    return {
        "job_id": job.get("job_id"),
        "status": job.get("status"),
        "target_path": job.get("target_path"),
        "custom_dir": job.get("custom_dir"),
        "timeout_sec": job.get("timeout_sec"),
        "min_mtime": job.get("min_mtime"),
        "started_at": job.get("started_at"),
        "ended_at": job.get("ended_at"),
        "result": job.get("result"),
    }


def _prune_terminal_jobs_locked() -> None:
    """仅按 TTL 删除终态作业。活跃作业（``watching`` / ``cancelling``）永远保留。"""
    if not _jobs:
        return
    now = time.time()
    for jid in list(_jobs.keys()):
        job = _jobs[jid]
        if job.get("status") in _TERMINAL_STATUSES:
            ended = job.get("ended_at") or 0.0
            if ended and now - ended > _TERMINAL_TTL_SECONDS:
                _jobs.pop(jid, None)


def _try_reserve_slot_locked() -> bool:
    """为新作业尝试预留一个 slot。

    顺序：
    1. 先按 TTL 清理过期的终态作业；
    2. 若仍有空位（< ``_MAX_JOBS``），直接返回 True；
    3. 否则再清理 *所有**终态作业（包括刚结束的）；
    4. 仍满则返回 False，让调用方返回 429。

    任何时候都绝不删除活跃作业（``watching`` / ``cancelling``）。
    """
    _prune_terminal_jobs_locked()
    if len(_jobs) < _MAX_JOBS:
        return True
    # 主动驱逐所有终态条目，让活跃作业继续运行。
    for jid in list(_jobs.keys()):
        if _jobs[jid].get("status") in _TERMINAL_STATUSES:
            _jobs.pop(jid, None)
    return len(_jobs) < _MAX_JOBS


def _capture_video_via_bound_extension(
    target: Dict[str, Any],
    rule: Dict[str, Any],
    target_path: str,
    timeout_sec: int,
    cancel_event: threading.Event,
) -> Dict[str, Any]:
    """Use the account-bound page extension when Chrome CDP is unavailable."""
    target_id = str(target.get("id") or "").strip()
    page_id = str(target.get("open_page_id") or "").strip()
    if not target_id and not page_id:
        return {"ok": False, "error": "视频抓取目标缺少 target_id 或 open_page_id"}
    try:
        from routes.web_injection_command_routes import (
            consume_web_command_details,
            enqueue_web_command,
            wait_web_command,
        )
        from cdp_browser import download_video_url

        command = enqueue_web_command(
            target_id,
            action="harvest_video",
            harvest_rule={**rule, "wait_timeout_sec": timeout_sec},
            page_id=page_id,
        )
        completed = wait_web_command(
            command["id"],
            timeout=timeout_sec + 5.0,
            # The same tab first uploads references and sends the prompt.
            # A five-image video dispatch can occupy its command lane for
            # roughly a minute, so the collector must stay queued until the
            # content script can claim it after submission.
            claim_timeout=min(90.0, max(20.0, timeout_sec / 6.0)),
        )
        if cancel_event.is_set():
            return {"ok": False, "error": "cancelled"}
        if completed.get("status") != "done":
            return {"ok": False, "error": completed.get("error") or "浏览器扩展视频抓取失败"}
        details = consume_web_command_details(command["id"])
        video_url = str(details.get("video_url") or "").strip()
        if not video_url:
            return {"ok": False, "error": "浏览器扩展未返回视频地址"}
        return download_video_url(
            video_url,
            target_path,
            referer=str(details.get("page_url") or target.get("launch_url") or ""),
            source=f"extension:{details.get('source') or 'dom'}",
            timeout=timeout_sec,
            cancel_event=cancel_event,
        )
    except Exception as exc:
        return {"ok": False, "error": f"浏览器扩展视频抓取异常: {exc}"}


def _run_harvest_job(
    job_id: str,
    target_path: str,
    timeout_sec: int,
    min_mtime: Optional[float],
    custom_dir: Optional[str],
    cancel_event: threading.Event,
    target: Optional[Dict[str, Any]],
    harvest_rule: Optional[Dict[str, Any]],
) -> None:
    """后台线程入口：调用 ``watch_and_harvest_download`` 并把结果写回注册表。

    ``done_event`` 是注册表中与 ``job_id`` 关联的 threading.Event，``cancel`` 路由会
    阻塞等待它 set 之后再返回响应，从而保证“cancel 响应已返回 ⇒ worker 已结束”。
    """
    done_event: Optional[threading.Event] = None
    result: Dict[str, Any] = {}
    crashed: Optional[Exception] = None

    try:
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is not None:
                done_event = job.get("done_event")
        if done_event is None:
            # 注册表里已经没有这个作业（容量压力下被回收），直接退出。
            return
        rule = dict(harvest_rule or {})
        mode = str(rule.get("mode") or "download_directory")
        if mode == "manual":
            result = {"ok": False, "error": "当前平台配置为手动导入，不启动自动抓取"}
        elif mode in {"video_src", "network_resource"}:
            if str(rule.get("fetch_mode") or "server") == "browser_download":
                from cdp_browser import browser_download_video_from_page
                from pathlib import Path
                browser_result = browser_download_video_from_page(
                    target or {}, {**rule, "mode": mode}, filename=Path(target_path).name, timeout=timeout_sec
                )
                if not browser_result.get("ok"):
                    result = browser_result
                else:
                    result = media_watcher.watch_and_harvest_download(
                        target_path=target_path,
                        timeout_sec=timeout_sec,
                        min_mtime=min_mtime,
                        custom_dir=custom_dir,
                        cancel_event=cancel_event,
                        extensions=(".mp4", ".mov", ".webm"),
                    )
            else:
                from cdp_browser import _page_for_target, capture_video_from_page
                bound_target = target or {}
                # Standard Chrome often reuses an existing profile process and
                # silently ignores a later --remote-debugging-port flag.  Use
                # CDP only when the port is actually reachable; otherwise the
                # account-bound extension observes the same DOM without a
                # global browser restart.
                if _page_for_target(bound_target, timeout=0.4):
                    result = capture_video_from_page(
                        bound_target,
                        {**rule, "mode": mode},
                        target_path,
                        timeout=timeout_sec,
                        cancel_event=cancel_event,
                    )
                else:
                    result = _capture_video_via_bound_extension(
                        bound_target,
                        {**rule, "mode": mode},
                        target_path,
                        timeout_sec,
                        cancel_event,
                    )
                if not result.get("ok"):
                    fallback_mode = str(rule.get("fallback_mode") or "")
                    if fallback_mode == "download_directory":
                        result = media_watcher.watch_and_harvest_download(
                            target_path=target_path,
                            timeout_sec=timeout_sec,
                            min_mtime=min_mtime,
                            custom_dir=custom_dir,
                            cancel_event=cancel_event,
                            extensions=(".mp4", ".mov", ".webm"),
                        )
        elif mode == "download_button":
            from cdp_browser import click_download_buttons
            click_result = click_download_buttons(target or {}, list(rule.get("download_selectors") or []), timeout=min(timeout_sec, 8))
            if not click_result.get("ok"):
                result = click_result
            else:
                result = media_watcher.watch_and_harvest_download(
                    target_path=target_path,
                    timeout_sec=timeout_sec,
                    min_mtime=min_mtime,
                    custom_dir=custom_dir,
                    cancel_event=cancel_event,
                    extensions=(".mp4", ".mov", ".webm"),
                )
        else:
            result = media_watcher.watch_and_harvest_download(
                target_path=target_path,
                timeout_sec=timeout_sec,
                min_mtime=min_mtime,
                custom_dir=custom_dir,
                cancel_event=cancel_event,
                extensions=(".mp4", ".mov", ".webm"),
            )
    except Exception as exc:  # 只捕获 Exception，KeyboardInterrupt/SystemExit 仍会向上传播
        crashed = exc
        result = {"ok": False, "error": f"harvest crashed: {exc!r}"}

    try:
        with _jobs_lock:
            job = _jobs.get(job_id)
            if job is None:
                return
            cancelled = bool(cancel_event.is_set() or job.get("cancel_requested"))
            ok = bool(result.get("ok"))
            if crashed is not None:
                job["status"] = "failed"
            elif ok:
                job["status"] = "collected"
                try:
                    sync_fn = getattr(media_watcher, "sync_completed_media_shot_tasks", None)
                    if callable(sync_fn):
                        sync_fn()
                except Exception:
                    pass
            elif cancelled:
                job["status"] = "cancelled"
            elif "cancel" in str(result.get("error") or "").lower():
                job["status"] = "cancelled"
            else:
                job["status"] = "timed_out"
            job["result"] = result
            job["ended_at"] = time.time()
            _prune_terminal_jobs_locked()
    except Exception:
        logger.exception("media_harvest: failed to record job %s", job_id)
    finally:
        if done_event is not None:
            done_event.set()


def _get_job_snapshot(job_id: str) -> Optional[Dict[str, Any]]:
    with _jobs_lock:
        job = _jobs.get(job_id)
        return _job_snapshot(job) if job is not None else None


# ------------------------------------------------------------
# 路由
# ------------------------------------------------------------

@media_harvest_bp.route("/api/media/harvest/start", methods=["POST"])
def api_media_harvest_start():
    """启动一个新的下载监听作业；立即返回 ``job_id``，后台线程负责轮询。"""
    payload = request.get_json(silent=True) or {}

    # 先做类型校验，再 strip —— 否则 JSON 数字会因没有 .strip() 抛 500。
    target_path_raw = payload.get("target_path")
    # 视频助手可以只提交分镜序号，服务端统一解析到 MoneyPrinterTurbo 的镜头输出路径。
    if target_path_raw is None and payload.get("shot_index") is not None:
        try:
            shot_index = int(payload.get("shot_index"))
            if shot_index > 0:
                target_path_raw = str(media_watcher.media_shot_video_path(shot_index))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "shot_index must be a positive integer"}), 400
    if target_path_raw is None:
        return jsonify({"ok": False, "error": "target_path or shot_index is required"}), 400
    if not isinstance(target_path_raw, str):
        return jsonify({"ok": False, "error": "target_path must be a string"}), 400
    target_path = target_path_raw.strip()
    if not target_path:
        return jsonify({"ok": False, "error": "target_path is required"}), 400

    raw_timeout = payload.get("timeout", 120)
    try:
        timeout_sec = int(raw_timeout)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "timeout must be an integer (seconds)"}), 400
    if timeout_sec <= 0:
        return jsonify({"ok": False, "error": "timeout must be positive"}), 400
    timeout_sec = min(timeout_sec, _MAX_TIMEOUT_SECONDS)

    min_mtime: Optional[float] = None
    if payload.get("min_mtime") is not None:
        try:
            min_mtime = float(payload["min_mtime"])
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "min_mtime must be a number"}), 400

    custom_dir = payload.get("custom_dir")
    if custom_dir is not None and not isinstance(custom_dir, str):
        return jsonify({"ok": False, "error": "custom_dir must be a string"}), 400
    if isinstance(custom_dir, str):
        custom_dir = custom_dir.strip() or None

    target = payload.get("target") if isinstance(payload.get("target"), dict) else None
    harvest_rule = payload.get("harvest_rule") if isinstance(payload.get("harvest_rule"), dict) else None

    # DOM video harvest must be observable before dispatch is allowed.  Chrome
    # can silently ignore --remote-debugging-port when it reuses an existing
    # profile process; returning 202 in that state caused paid/quota generation
    # to proceed while no collector was actually attached.
    rule_mode = str((harvest_rule or {}).get("mode") or "download_directory")
    fetch_mode = str((harvest_rule or {}).get("fetch_mode") or "server")
    if rule_mode in {"video_src", "network_resource"} and fetch_mode == "server":
        from cdp_browser import _page_for_target
        from routes.web_injection_command_routes import (
            is_web_page_extension_live,
            is_web_target_extension_live,
        )

        cdp_live = bool(target and _page_for_target(target, timeout=0.25))
        open_page_id = str((target or {}).get("open_page_id") or "")
        extension_live = bool(target and (
            is_web_page_extension_live(open_page_id, min_protocol=5)
            if open_page_id
            else is_web_target_extension_live(str(target.get("id") or ""), min_protocol=4)
        ))
        if not cdp_live and not extension_live:
            return jsonify({
                "ok": False,
                "error": (
                    "该账号没有可用的视频抓取通道：CDP 端口未连通，且账号页面未运行 "
                    "AideLink 扩展。请在此 Chrome 账号加载 AideLink 扩展后，从平台设置重新打开页面。"
                ),
                "capability": {"cdp": False, "extension": False},
            }), 409

    job_id = uuid.uuid4().hex[:16]
    cancel_event = threading.Event()
    done_event = threading.Event()
    started_at = time.time()

    with _jobs_lock:
        if not _try_reserve_slot_locked():
            return jsonify({"ok": False, "error": "too many active jobs, please retry later"}), 429
        _jobs[job_id] = {
            "job_id": job_id,
            "status": "watching",
            "target_path": target_path,
            "custom_dir": custom_dir,
            "timeout_sec": timeout_sec,
            "min_mtime": min_mtime,
            "started_at": started_at,
            "ended_at": None,
            "result": None,
            "cancel_event": cancel_event,
            "done_event": done_event,
            "cancel_requested": False,
        }

    thread = threading.Thread(
        target=_run_harvest_job,
        args=(job_id, target_path, timeout_sec, min_mtime, custom_dir, cancel_event, target, harvest_rule),
        name=f"media-harvest-{job_id}",
        daemon=True,
    )
    try:
        thread.start()
    except RuntimeError as exc:
        with _jobs_lock:
            _jobs.pop(job_id, None)
        logger.exception("media_harvest: failed to start thread for job %s", job_id)
        return jsonify({"ok": False, "error": f"failed to start watcher: {exc}"}), 500

    return jsonify({"ok": True, "job_id": job_id, "status": "watching"}), 202


@media_harvest_bp.route("/api/media/harvest/<job_id>", methods=["GET"])
def api_media_harvest_status(job_id: str):
    """查询单个作业的当前状态。"""
    job_id = (job_id or "").strip()
    if not job_id:
        return jsonify({"ok": False, "error": "job_id is required"}), 400
    snap = _get_job_snapshot(job_id)
    if snap is None:
        return jsonify({"ok": False, "error": "job not found"}), 404
    return jsonify({"ok": True, **snap})


@media_harvest_bp.route("/api/media/harvest/<job_id>/cancel", methods=["POST"])
def api_media_harvest_cancel(job_id: str):
    """取消一个仍在运行的作业；等到后台 worker 真正结束后再返回响应。

    中间状态 ``cancelling``（已请求取消、worker 仍在收尾）与终态 ``cancelled``
    都对外可见。终态作业重复调用 cancel 直接返回当前快照（幂等）。
    """
    job_id = (job_id or "").strip()
    if not job_id:
        return jsonify({"ok": False, "error": "job_id is required"}), 400

    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return jsonify({"ok": False, "error": "job not found"}), 404
        if job.get("status") in _TERMINAL_STATUSES:
            return jsonify({"ok": True, **_job_snapshot(job)})
        cancel_event: threading.Event = job["cancel_event"]
        done_event: threading.Event = job["done_event"]
        # 标记请求已收到，但不擅自把状态写成终态 —— worker 才是终态的唯一判定者。
        job["cancel_requested"] = True
        if job.get("status") == "watching":
            job["status"] = "cancelling"

    cancel_event.set()

    # 关键：阻塞等到 worker 的 finally 真的把 done_event.set() 跑完。
    worker_finished = done_event.wait(timeout=_CANCEL_WAIT_SECONDS)

    snap = _get_job_snapshot(job_id)
    if snap is None:
        # 期间被 TTL 回收；语义上仍视为 cancelled。
        return jsonify({"ok": True, "job_id": job_id, "status": "cancelled"}), 200

    if worker_finished and snap["status"] in _TERMINAL_STATUSES:
        return jsonify({"ok": True, **snap}), 200

    # worker 超过取消等待窗口仍未结束：返回当前快照（仍是 cancelling）。
    if snap["status"] not in _TERMINAL_STATUSES:
        snap["status"] = "cancelling"
    return jsonify({"ok": True, **snap}), 202


_MIN_IMAGE_DIMENSION = 80   # px — ignore tiny icons/tracking pixels
_MIN_IMAGE_BYTES = 4096     # byte size heuristic for data-uri filter


@media_harvest_bp.route("/api/media/harvest/scan-all-tabs", methods=["POST"])
def api_media_harvest_scan_all_tabs():
    """Scan every open browser tab on all configured CDP ports and extract
    media URLs (videos + images) found in the DOM.

    Request body (all fields optional):
      {
        "ports": [9222, 9223, ...],   // CDP ports to scan; defaults to all ports in web_targets.json
        "include_images": true,        // also harvest <img> elements (default true)
        "include_videos": true,        // harvest <video> elements (default true)
        "min_image_width": 80,         // skip images narrower than this (default 80px)
        "timeout": 1.5,                // per-port connect timeout in seconds (default 1.5)
      }

    Response:
      {
        "ok": true,
        "tabs": [
          {
            "port": 9222,
            "tab_url": "https://...",
            "tab_title": "...",
            "videos": ["https://media.pixverse.ai/..."],
            "images": ["https://..."],
          },
          ...
        ],
        "total_videos": N,
        "total_images": M,
      }
    """
    payload = request.get_json(silent=True) or {}
    include_images = bool(payload.get("include_images", True))
    include_videos = bool(payload.get("include_videos", True))
    try:
        min_image_width = max(1, int(payload.get("min_image_width", _MIN_IMAGE_DIMENSION)))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "min_image_width must be an integer"}), 400
    try:
        cdp_timeout = float(payload.get("timeout", 1.5))
        cdp_timeout = max(0.3, min(cdp_timeout, 10.0))
    except (TypeError, ValueError):
        cdp_timeout = 1.5

    # Determine which ports to scan
    if "ports" in payload and isinstance(payload["ports"], list):
        ports = [int(p) for p in payload["ports"] if str(p).isdigit() or isinstance(p, int)]
    else:
        # Collect all cdp_port values from web_targets.json
        try:
            from routes.misc_routes import _read_web_targets
            all_targets = _read_web_targets()
        except Exception:
            all_targets = []
        seen = set()
        ports = []
        for t in all_targets:
            p = t.get("cdp_port")
            if p and isinstance(p, int) and p not in seen:
                seen.add(p)
                ports.append(p)

    if not ports:
        return jsonify({"ok": True, "tabs": [], "total_videos": 0, "total_images": 0,
                        "warning": "没有可用的 CDP 端口，请先打开 Chrome 并配置 web targets"}), 200

    from cdp_browser import scan_all_open_tabs, evaluate

    open_tabs = scan_all_open_tabs(ports, timeout=cdp_timeout)

    tabs_result = []
    total_videos = 0
    total_images = 0

    # JS to extract all video + image URLs from a tab
    min_w = int(min_image_width)
    js_expr = f"""(() => {{
      const videos = [];
      const images = [];
      if ({str(include_videos).lower()}) {{
        document.querySelectorAll('video,source').forEach(el => {{
          const src = el.currentSrc || el.src || el.getAttribute('src') || '';
          if (src && !src.startsWith('blob:') && !src.startsWith('data:') && !videos.includes(src))
            videos.push(src);
        }});
        // Also check performance resource entries for video MIME types
        performance.getEntriesByType('resource').forEach(e => {{
          const n = e.name;
          if (n && (n.includes('.mp4') || n.includes('.webm') || n.includes('.mov'))
              && !n.startsWith('blob:') && !n.startsWith('data:') && !videos.includes(n))
            videos.push(n);
        }});
      }}
      if ({str(include_images).lower()}) {{
        document.querySelectorAll('img').forEach(el => {{
          const src = el.currentSrc || el.src || '';
          if (src && !src.startsWith('blob:') && !src.startsWith('data:')
              && el.naturalWidth >= {min_w} && el.naturalHeight >= {min_w}
              && !images.includes(src))
            images.push(src);
        }});
        // Also check CSS background-image for visible elements
        document.querySelectorAll('[style*="background-image"]').forEach(el => {{
          const m = (el.style.backgroundImage || '').match(/url\\(["']?([^"')]+)["']?\\)/);
          if (m && m[1] && !m[1].startsWith('data:') && !images.includes(m[1]))
            images.push(m[1]);
        }});
      }}
      return {{ok: true, videos, images}};
    }})()"""

    def inspect_tab(tab):
        ws_url = tab.get("webSocketDebuggerUrl", "")
        if not ws_url:
            return None
        try:
            result = evaluate(tab, js_expr, timeout=2.0)
        except Exception:
            result = None
        if not isinstance(result, dict) or not result.get("ok"):
            return None
        vids = [v for v in (result.get("videos") or []) if isinstance(v, str) and v.strip()]
        imgs = [i for i in (result.get("images") or []) if isinstance(i, str) and i.strip()]
        return {
            "port": tab["port"],
            "tab_url": tab["url"],
            "tab_title": tab["title"],
            "videos": vids,
            "images": imgs,
        }

    if open_tabs:
        with ThreadPoolExecutor(max_workers=min(16, len(open_tabs))) as executor:
            for item in executor.map(inspect_tab, open_tabs):
                if item:
                    total_videos += len(item["videos"])
                    total_images += len(item["images"])
                    tabs_result.append(item)

    return jsonify({
        "ok": True,
        "tabs": tabs_result,
        "total_videos": total_videos,
        "total_images": total_images,
    }), 200
