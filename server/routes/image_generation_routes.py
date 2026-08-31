# -*- coding: utf-8 -*-
"""Thin HTTP bridge for ChatGPT Desktop image generation."""

from __future__ import annotations

import time
from pathlib import Path

from flask import Blueprint, jsonify, request

import chatgpt_image_harvest


image_generation_bp = Blueprint("image_generation", __name__)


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
