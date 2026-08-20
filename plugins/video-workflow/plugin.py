"""AI video workflow task contract and MCP tool implementation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"


def _get_runtime():
    from task_runtime import TaskRuntime

    return TaskRuntime(str(SERVER_DIR))


def _text_result(value):
    return {"content": [{"type": "text", "text": value}]}


def _error_result(value):
    return {"isError": True, "content": [{"type": "text", "text": value}]}


MCP_TOOL_DEFINITIONS = [
    {
        "name": "push_media_shot_tasks",
        "description": "批量创建 Web 视频分镜任务；每个镜头保留图片、台词和视频 Prompt 的对应关系",
        "inputSchema": {
            "type": "object",
            "properties": {
                "shots": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "image_path": {"type": "string"},
                            "prompt": {"type": "string"},
                            "dialogue": {"type": "string"},
                        },
                        "required": ["prompt"],
                    },
                }
            },
            "required": ["shots"],
        },
    },
    {
        "name": "harvest_media_download",
        "description": "监听浏览器下载目录，并把新生成的视频归集到指定镜头路径",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_path": {"type": "string"},
                "timeout": {"type": "integer", "minimum": 1, "default": 120},
                "min_mtime": {"type": "number"},
            },
            "required": ["target_path"],
        },
    },
    {
        "name": "assemble_video_via_mpt",
        "description": "使用 MoneyPrinterTurbo 按分镜顺序合成配音、字幕和最终视频",
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_script": {"type": "string"},
                "video_materials": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "array", "items": {"type": "string"}},
                    ]
                },
                "voice_name": {"type": "string"},
                "voice_rate": {"type": "number", "default": 1.2},
                "video_aspect": {"type": "string", "default": "9:16"},
                "video_clip_duration": {"type": "integer", "default": 5},
                "mpt_dir": {"type": "string"},
            },
            "required": ["video_script", "video_materials"],
        },
    },
]


class VideoWorkflowPlugin:
    def register(self, context) -> None:
        self.context = context

    def get_mcp_tool_definitions(self):
        return [dict(tool) for tool in MCP_TOOL_DEFINITIONS]

    def handle_mcp_tool(self, tool_name, arguments):
        handlers = {
            "push_media_shot_tasks": self.handle_push_media_shot_tasks,
            "harvest_media_download": self.handle_harvest_media_download,
            "assemble_video_via_mpt": self.handle_assemble_video_via_mpt,
        }
        handler = handlers.get(tool_name)
        if handler is None:
            return _error_result(f"视频工作流插件不支持工具: {tool_name}")
        return handler(arguments or {})

    def handle_push_media_shot_tasks(self, arguments):
        shots = arguments.get("shots") or []
        if not shots or not isinstance(shots, list):
            return _error_result("缺少必填参数 shots（列表）")

        runtime = _get_runtime()
        created_tasks = []
        for idx, shot in enumerate(shots):
            if not isinstance(shot, dict):
                continue
            title = str(shot.get("title") or f"分镜 {idx + 1}").strip()
            image_path = str(shot.get("image_path") or "").strip()
            prompt = str(shot.get("prompt") or "").strip()
            dialogue = str(shot.get("dialogue") or "").strip()
            metadata = {
                "surface": "web",
                "task_type": "media_shot",
                "project_scope": "global",
                "plugin_id": "video-workflow",
                "contract_version": 1,
                "shot_index": idx + 1,
                "image_path": image_path,
                "prompt": prompt,
                "dialogue": dialogue,
            }
            task = runtime.create_task(
                text=f"【镜头】{title} | 【台词】{dialogue} | 【Prompt】{prompt}",
                title=title,
                source="primary_ide",
                target_ide=None,
                priority="medium",
                metadata=metadata,
            )
            created_tasks.append(
                {
                    "task_id": task.get("task_id"),
                    "title": title,
                    "image_path": image_path,
                    "prompt": prompt,
                }
            )
        return _text_result(
            json.dumps(
                {"ok": True, "count": len(created_tasks), "tasks": created_tasks},
                ensure_ascii=False,
                indent=2,
            )
        )

    def handle_harvest_media_download(self, arguments):
        target_path = str(arguments.get("target_path") or "").strip()
        if not target_path:
            return _error_result("缺少必填参数 target_path")
        timeout = int(arguments.get("timeout") or 120)
        min_mtime = arguments.get("min_mtime")
        try:
            from media_watcher import watch_and_harvest_download

            result = watch_and_harvest_download(
                target_path=target_path,
                timeout_sec=timeout,
                min_mtime=min_mtime,
            )
            if not result.get("ok"):
                return _error_result(f"归集失败: {result.get('error')}")
            return _text_result(json.dumps(result, ensure_ascii=False, indent=2))
        except Exception as exc:
            return _error_result(f"归集异常: {exc}")

    def handle_assemble_video_via_mpt(self, arguments):
        script = str(arguments.get("video_script") or arguments.get("script") or "").strip()
        materials = arguments.get("video_materials") or arguments.get("materials") or []
        if isinstance(materials, str):
            material_value = materials.strip()
        else:
            material_value = ",".join(str(path).strip() for path in materials if path)
        if not script or not material_value:
            return _error_result("缺少必填参数 video_script 或 video_materials")

        from media_watcher import resolve_moneyprinter_turbo_dir

        mpt_dir = str(resolve_moneyprinter_turbo_dir(arguments.get("mpt_dir") or ""))
        command = [
            "uv",
            "run",
            "python",
            "cli.py",
            "--video-script",
            script,
            "--voice-name",
            str(arguments.get("voice_name") or "minimax:Chinese (Mandarin)_Sweet_Lady").strip(),
            "--voice-rate",
            str(float(arguments.get("voice_rate") or 1.2)),
            "--video-source",
            "local",
            "--video-materials",
            material_value,
            "--video-aspect",
            str(arguments.get("video_aspect") or "9:16").strip(),
            "--video-clip-duration",
            str(int(arguments.get("video_clip_duration") or 5)),
            "--video-concat-mode",
            "sequential",
        ]
        try:
            result = subprocess.run(
                command,
                cwd=mpt_dir,
                capture_output=True,
                text=True,
                timeout=300,
            )
            if result.returncode != 0:
                return _error_result(f"MPT 合成失败: {result.stderr or result.stdout}")
            return _text_result(result.stdout)
        except Exception as exc:
            return _error_result(f"MPT 调度异常: {exc}")


def create_plugin():
    return VideoWorkflowPlugin()
