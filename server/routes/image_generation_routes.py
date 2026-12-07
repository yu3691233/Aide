# -*- coding: utf-8 -*-
"""Thin HTTP bridge for ChatGPT Desktop image generation."""

from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import Blueprint, jsonify, request

import chatgpt_image_harvest


image_generation_bp = Blueprint("image_generation", __name__)


def _chatgpt_browser_target(payload):
    """Resolve an exact persisted browser target; never guess an account."""
    target_id = str(
        payload.get("target_id")
        or (payload.get("target") if isinstance(payload.get("target"), dict) else {}).get("id")
        or ""
    ).strip()
    if not target_id:
        return None, "浏览器生图必须指定已绑定的 ChatGPT target_id"
    try:
        from routes.misc_routes import _read_web_targets
        targets = _read_web_targets()
    except Exception as exc:
        return None, f"读取浏览器目标失败: {exc}"
    stored = next((item for item in targets if str(item.get("id") or "") == target_id), None)
    if not stored:
        return None, "指定的 ChatGPT 浏览器目标不存在，请先从平台设置重新绑定"
    launch_url = str(stored.get("launch_url") or stored.get("url") or "").lower()
    platform = str(stored.get("platform_id") or stored.get("platform_config_id") or "").lower()
    if "chatgpt.com" not in launch_url and "chat.openai.com" not in launch_url and "chatgpt" not in platform:
        return None, "指定目标不是 ChatGPT 浏览器账号，已拒绝跨平台派发"
    # Renderer data may contain a fresh page id/selector; persisted account and
    # browser identity stay authoritative while harmless DOM hints are merged.
    client_target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
    allowed_hints = {
        "web_page_id", "selector", "prompt_selectors", "prompt_element_tag",
        "prompt_placeholder", "browser_tab_id", "browser_window_id",
    }
    merged = {**stored, **{key: value for key, value in client_target.items() if key in allowed_hints}}
    return merged, ""


def _prepare_chatgpt_images_target(target):
    """Normalize this target to a valid ChatGPT workspace before dispatch."""
    target_id = str(target.get("id") or "").strip()
    try:
        from routes.web_injection_command_routes import list_open_extension_pages
        live_pages = [p for p in list_open_extension_pages(min_protocol=2, max_age_sec=30.0) if str(p.get("target_id") or "") == target_id]
        if live_pages:
            live = live_pages[0]
            live_url = str(live.get("page_url") or "").strip()
            if "chatgpt.com" in live_url or "chat.openai.com" in live_url:
                target["launch_url"] = live_url
                target["url"] = live_url
                target["web_page_id"] = str(live.get("page_id") or "")
                return live_url
    except Exception:
        pass
    raw_url = str(target.get("launch_url") or target.get("url") or "https://chatgpt.com/images").strip()
    try:
        parsed = urlsplit(raw_url)
        host = parsed.netloc or "chatgpt.com"
        fragment = dict(parse_qsl(parsed.fragment, keep_blank_values=True))
        if target_id:
            fragment["aidelink_target"] = target_id
        path_name = parsed.path if parsed.path and parsed.path != "/" else "/images"
        normalized = urlunsplit((parsed.scheme or "https", host, path_name, parsed.query, urlencode(fragment)))
    except Exception:
        normalized = f"https://chatgpt.com/images#aidelink_target={target.get('id', '')}"
    target["launch_url"] = normalized
    target["url"] = normalized
    return normalized


def _generate_image_via_chatgpt_browser(payload, prompt, image_paths, expected_count, timeout_sec, output_path, output_dir):
    """Send one explicit browser command and harvest only new generated tiles."""
    target, error = _chatgpt_browser_target(payload)
    if error:
        return {"ok": False, "error": error}, 400
    _prepare_chatgpt_images_target(target)
    effective_output_dir = output_dir or (str(Path(output_path).parent) if output_path else "")
    project_id = str(payload.get("project_id") or "").strip()
    shot_id = str(payload.get("shot_id") or "").strip()
    from media_watcher import dispatch_via_web_extension

    inspected = dispatch_via_web_extension(
        target,
        action="inspect",
        generation_type="image",
        timeout_sec=min(30.0, max(8.0, timeout_sec / 4.0)),
        # The browser page must be opened explicitly once by the target
        # manager.  This generation route has three sequential commands
        # (inspect, send, harvest); allowing each one to auto-open can create
        # duplicate Chrome windows when the page is still settling.
        allow_auto_open=False,
        project_id=project_id,
        shot_id=shot_id,
    )
    if not inspected.get("ok"):
        return {"ok": False, "error": f"ChatGPT 图片页检查失败: {inspected.get('error') or '未知错误'}"}, 502
    inspect_details = inspected.get("details") if isinstance(inspected.get("details"), dict) else {}
    baseline_items = inspect_details.get("generatedImages") if isinstance(inspect_details.get("generatedImages"), list) else []
    baseline_urls = [str(item.get("url") or "").strip() for item in baseline_items if isinstance(item, dict) and item.get("url")]
    baseline_ids = [str(item.get("id") or "").strip() for item in baseline_items if isinstance(item, dict) and item.get("id")]
    bound_page_id = str(inspected.get("page_id") or target.get("web_page_id") or "").strip()
    if bound_page_id:
        target["web_page_id"] = bound_page_id

    dispatched = dispatch_via_web_extension(
        target,
        prompt=prompt,
        image_paths=image_paths,
        action="inject_and_send",
        timeout_sec=min(60.0, max(20.0, timeout_sec / 3.0)),
        allow_auto_open=False,
        generation_type="image",
        project_id=project_id,
        shot_id=shot_id,
    )
    if not dispatched.get("ok"):
        return {"ok": False, "error": f"ChatGPT 浏览器生图派发失败: {dispatched.get('error') or '未知错误'}"}, 502
    if str(dispatched.get("page_id") or "").strip():
        target["web_page_id"] = str(dispatched.get("page_id")).strip()
    dispatch_details = dispatched.get("details") if isinstance(dispatched.get("details"), dict) else {}
    if dispatch_details.get("sendSuppressed") or dispatch_details.get("promptInjected") is not True:
        return {"ok": False, "error": "提示词或参考图未在 ChatGPT 图片页完成确认，已阻止继续抓取", "details": dispatch_details}, 502

    rule = {
        "wait_timeout_sec": timeout_sec,
        "expected_count": expected_count,
        "prompt": prompt,
        "source": "chatgpt_images_current",
        "baseline_urls": baseline_urls,
        "baseline_ids": baseline_ids,
        "output_path": output_path,
        "output_dir": effective_output_dir,
        "file_prefix": str(payload.get("file_prefix") or "generated_"),
    }
    harvested = dispatch_via_web_extension(
        target,
        action="harvest_image",
        generation_type="image",
        timeout_sec=timeout_sec + 20.0,
        allow_auto_open=False,
        project_id=project_id,
        shot_id=shot_id,
        harvest_rule=rule,
    )
    if not harvested.get("ok"):
        return {"ok": False, "error": harvested.get("error") or "ChatGPT 图片资料库未抓到新生成图片"}, 504
    details = harvested.get("details") if isinstance(harvested.get("details"), dict) else {}
    saved_images = details.get("saved_images") if isinstance(details.get("saved_images"), list) else []
    saved_images = [str(item).strip() for item in saved_images if str(item).strip()]
    if not saved_images:
        return {"ok": False, "error": "ChatGPT 图片资料库回执没有本地图片路径"}, 504
    return {
        "ok": True,
        "count": len(saved_images),
        "saved_images": saved_images,
        "image_metadata": details.get("images") if isinstance(details.get("images"), list) else [],
        "output_path": saved_images[0] if output_path else "",
        "browser_route": True,
        "library_url": details.get("page_url") or "https://chatgpt.com/library?tab=images&source=generated",
        "generated_filter_active": details.get("generated_filter_active") is True,
        "baseline_count": details.get("baseline_count") or (len(baseline_urls) + len(baseline_ids)),
    }, 200


@image_generation_bp.route("/api/media/generate-image", methods=["POST"])
def api_media_generate_image():
    payload = request.get_json(silent=True) or {}
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return jsonify({"ok": False, "error": "prompt is required"}), 400

    output_path = payload.get("output_path")
    output_dir = payload.get("output_dir")
    if not isinstance(output_path, str) and not isinstance(output_dir, str):
        return jsonify({"ok": False, "error": "output_path or output_dir is required"}), 400
    output_path = output_path.strip() if isinstance(output_path, str) else ""
    output_dir = output_dir.strip() if isinstance(output_dir, str) else ""
    if not output_path and not output_dir:
        return jsonify({"ok": False, "error": "output_path or output_dir is required"}), 400

    try:
        expected_count = max(1, int(payload.get("expected_count", 1)))
        timeout_sec = min(600, max(10, int(payload.get("timeout", 180))))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "expected_count and timeout must be numbers"}), 400

    image_paths = payload.get("image_paths")
    if image_paths is None and payload.get("image_path"):
        image_paths = [payload.get("image_path")]
    if not isinstance(image_paths, list):
        image_paths = None
    image_paths = [str(item) for item in (image_paths or []) if isinstance(item, str) and Path(item).is_file()]

    route = str(payload.get("route") or payload.get("generation_route") or "desktop").strip().lower()
    if route in {"browser", "web", "chatgpt_browser"}:
        result, status = _generate_image_via_chatgpt_browser(
            payload,
            prompt.strip(),
            image_paths,
            expected_count,
            timeout_sec,
            output_path,
            output_dir,
        )
        return jsonify(result), status

    since_ts = time.time() - 2.0
    force_new_chat = bool(payload.get("force_new_chat", True))
    success, detail = chatgpt_image_harvest.dispatch_i2i_to_chatgpt(
        prompt.strip(),
        image_paths=image_paths,
        upload_wait_sec=12.0 if image_paths else 1.0,
        force_new_chat=force_new_chat,
        auto_switch_back=True,
    )
    if not success:
        return jsonify({"ok": False, "error": f"ChatGPT 生图派发失败: {detail}"}), 502

    if expected_count > 1 or output_dir:
        target_dir = output_dir or str(Path(output_path).parent)
        saved_images = chatgpt_image_harvest.harvest_batch_images(
            target_dir,
            file_prefix=str(payload.get("file_prefix") or "generated_"),
            expected_count=expected_count,
            since_ts=since_ts,
            timeout_sec=timeout_sec,
        )
        if not saved_images:
            return jsonify({"ok": False, "error": f"已派发，但 {timeout_sec}s 内没有抓到完整图片"}), 504
        return jsonify({"ok": True, "saved_images": saved_images, "count": len(saved_images)})

    if chatgpt_image_harvest.harvest_image(output_path, since_ts, timeout_sec=timeout_sec):
        return jsonify({"ok": True, "output_path": output_path, "count": 1})
    return jsonify({"ok": False, "error": f"已派发，但 {timeout_sec}s 内没有抓到完整图片"}), 504
