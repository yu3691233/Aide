"""AI video workflow task contract and MCP tool implementation."""

from __future__ import annotations

import json
import os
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
        from floating_window_ui_registry import FloatingWindowContribution

        contributions = [
            FloatingWindowContribution(
                contribution_id="video-workflow.auto-bind",
                host_tab="web",
                slot="header_after_listener",
                render=self.render_auto_bind_action,
                order=10,
                owner="video-workflow",
            ),
            FloatingWindowContribution(
                contribution_id="video-workflow.batch-dispatch",
                host_tab="web",
                slot="header_after_calibration",
                render=self.render_batch_dispatch_action,
                order=10,
                owner="video-workflow",
            ),
            FloatingWindowContribution(
                contribution_id="video-workflow.target-binding",
                host_tab="web",
                slot="target_row_actions",
                render=self.render_target_binding_action,
                order=10,
                owner="video-workflow",
            ),
            FloatingWindowContribution(
                contribution_id="video-workflow.workspace",
                host_tab="web",
                slot="content",
                render=self.render_video_workspace,
                order=10,
                owner="video-workflow",
            ),
        ]
        for contribution in contributions:
            context.ui_registry.register_contribution(contribution)

    def render_auto_bind_action(self, host, parent, _context):
        tk = host.tk
        enabled = getattr(host, "auto_bind_enabled", False)
        tk.Button(
            parent,
            text="🟢 自动绑定" if enabled else "⚪ 自动绑定",
            command=host.toggle_auto_bind,
            relief="flat",
            bg="#2563eb" if enabled else "#f1f5f9",
            fg="#ffffff" if enabled else "#475569",
            font=("Microsoft YaHei UI", 7, "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right", padx=(0, 4))

    def render_batch_dispatch_action(self, host, parent, _context):
        host.tk.Button(
            parent,
            text="一键派发",
            command=host._batch_dispatch_bound_shots,
            relief="flat",
            bg="#7c3aed",
            fg="#ffffff",
            font=("Microsoft YaHei UI", 7, "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
        ).pack(side="right", padx=(0, 4))

    def render_target_binding_action(self, host, parent, context):
        target = context.get("target") or {}
        host.tk.Button(
            parent,
            text="绑定",
            command=lambda target_obj=target: host._show_bind_shot_menu(target_obj),
            relief="flat",
            bg="#eff6ff",
            fg="#1d4ed8",
            font=("Microsoft YaHei UI", 7),
            cursor="hand2",
            padx=3,
            pady=0,
        ).pack(side="right", padx=(2, 0))

    @staticmethod
    def _is_media_shot(task):
        metadata = task.get("metadata") or {}
        return task.get("task_type") == "media_shot" or metadata.get("task_type") == "media_shot"

    def render_video_workspace(self, host, parent, _context):
        tk = host.tk
        model = getattr(host, "current_model", {}) or {}
        all_tasks = getattr(host, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = [task for task in all_tasks if self._is_media_shot(task)]
        if not shot_tasks:
            try:
                from shared_runtime import runtime

                shot_tasks = [task for task in runtime.read_tasks() if self._is_media_shot(task)]
            except Exception:
                shot_tasks = []

        completed_statuses = {"done", "completed", "已完成"}
        active_shots = [
            task
            for task in shot_tasks
            if str(task.get("status") or "").lower() not in completed_statuses
        ]
        ready_shots = [
            task
            for task in shot_tasks
            if str(task.get("status") or "").lower() in completed_statuses
        ]

        if not active_shots and not ready_shots:
            tk.Label(
                parent,
                text=(
                    "暂无排队中的 Web 分镜任务\n\n"
                    "在 Codex 中输入 $aide-video 即可全自动规划分镜并推送到这里！"
                ),
                bg="#ffffff",
                fg="#777f8f",
                font=("Microsoft YaHei UI", host._navigation_font_size()),
                justify="center",
                pady=16,
            ).pack(fill="x")
            return

        for task in active_shots:
            self.render_shot_card(host, parent, task, is_done=False)

        if ready_shots:
            archive_bar = tk.Frame(
                parent,
                bg="#f1faf4",
                bd=1,
                relief="solid",
                padx=6,
                pady=4,
            )
            archive_bar.pack(fill="x", pady=(8, 4), padx=1)
            collapsed = getattr(host, "archived_shots_collapsed", True)
            arrow = "▶" if collapsed else "▼"
            toggle = tk.Label(
                archive_bar,
                text=f"{arrow} 已就绪/已归档分镜 ({len(ready_shots)}个)",
                font=("Microsoft YaHei UI", 7.5, "bold"),
                bg="#f1faf4",
                fg="#166534",
                cursor="hand2",
            )
            toggle.pack(side="left")
            toggle.bind("<Button-1>", lambda _event: host._toggle_archived_shots())

            def clean_all_archived():
                try:
                    from shared_runtime import runtime

                    completed_ids = {
                        task.get("task_id") or task.get("id") for task in ready_shots
                    }
                    remaining = [
                        task
                        for task in runtime.read_tasks()
                        if (task.get("task_id") or task.get("id")) not in completed_ids
                    ]
                    runtime.write_tasks(remaining)
                    host._set_status(
                        f"已清理归档 {len(ready_shots)} 个分镜任务",
                        "#239957",
                        2000,
                    )
                    host.refresh()
                except Exception as exc:
                    host._set_status(f"归档失败: {exc}", "#b42318", 2000)

            tk.Button(
                archive_bar,
                text="🧹 一键清理已完成",
                command=clean_all_archived,
                relief="flat",
                bg="#ffffff",
                fg="#166534",
                font=("Microsoft YaHei UI", 7),
                cursor="hand2",
                padx=4,
                pady=1,
                bd=1,
            ).pack(side="right")

            if not collapsed:
                for task in ready_shots:
                    self.render_shot_card(host, parent, task, is_done=True)

    def render_shot_card(self, host, parent, task, is_done=False):
        tk = host.tk
        metadata = task.get("metadata") or {}
        title = task.get("title") or "分镜"
        dialogue = task.get("dialogue") or metadata.get("dialogue") or ""
        prompt = task.get("prompt") or metadata.get("prompt") or ""
        image_path = task.get("image_path") or metadata.get("image_path") or ""
        task_id = task.get("task_id") or task.get("id") or ""
        bound_target_id = getattr(host, "shot_target_bindings", {}).get(task_id)
        bound_target = next(
            (
                target
                for target in (host.web_targets or [])
                if target.get("id") == bound_target_id
            ),
            None,
        )
        bound_label = (
            f" ➔ [{bound_target.get('name', '')[:12]}]" if bound_target else ""
        )

        card = tk.Frame(
            parent,
            bg="#ffffff",
            bd=1,
            relief="solid",
            padx=8,
            pady=8,
        )
        card.pack(fill="x", pady=(0, 6), padx=1)
        header = tk.Frame(card, bg="#ffffff")
        header.pack(fill="x", pady=(0, 3))
        tk.Label(
            header,
            text=f"{'✅ [已就绪] ' if is_done else '🎬 '}{title}{bound_label}",
            font=("Microsoft YaHei UI", 8, "bold"),
            bg="#ffffff",
            fg="#059669" if is_done else ("#7c3aed" if bound_target else "#0f172a"),
        ).pack(side="left")

        body = tk.Frame(card, bg="#ffffff")
        body.pack(fill="x", pady=(0, 4))
        if image_path and os.path.exists(image_path):
            cache_key = f"{image_path}::video-plugin-full-height-v1"
            if cache_key not in host.thumbnail_cache:
                try:
                    from PIL import Image, ImageTk

                    with Image.open(image_path) as image:
                        thumbnail = image.copy()
                        thumbnail.thumbnail((180, 300))
                        host.thumbnail_cache[cache_key] = ImageTk.PhotoImage(thumbnail)
                except Exception:
                    pass
            thumbnail = host.thumbnail_cache.get(cache_key)
            if thumbnail:
                image_label = tk.Label(
                    body,
                    image=thumbnail,
                    bg="#f8fafc",
                    bd=1,
                    relief="solid",
                    cursor="hand2",
                )
                image_label._thumb = thumbnail
                image_label.pack(side="left", padx=(0, 8))
                image_label.bind(
                    "<Button-1>",
                    lambda _event, path=image_path: host._copy_single_image(path),
                )

        text_frame = tk.Frame(body, bg="#ffffff")
        text_frame.pack(side="left", fill="both", expand=True)

        def fit_text(_event=None):
            wrap = max(260, text_frame.winfo_width() - 8)
            for widget in text_frame.winfo_children():
                if isinstance(widget, tk.Label):
                    widget.configure(wraplength=wrap)

        text_frame.bind("<Configure>", fit_text)
        if dialogue:
            tk.Label(
                text_frame,
                text=f"💬 {dialogue}",
                font=("Microsoft YaHei UI", 7.5),
                bg="#ffffff",
                fg="#334155",
                wraplength=260,
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(0, 2))
        if prompt:
            prompt_box = tk.Label(
                text_frame,
                text=prompt,
                font=("Microsoft YaHei UI", 7),
                bg="#f0fdf4",
                fg="#15803d",
                wraplength=260,
                justify="left",
                anchor="w",
                padx=4,
                pady=3,
                bd=1,
                relief="solid",
                cursor="hand2",
            )
            prompt_box.pack(fill="x")
            prompt_box.bind(
                "<Button-1>",
                lambda _event, value=prompt: host._copy_single_text(
                    value,
                    "Prompt 已复制",
                ),
            )

        button_row = tk.Frame(card, bg="#ffffff")
        button_row.pack(fill="x", pady=(3, 0))
        active_target = bound_target or next(
            (
                target
                for target in (host.web_targets or [])
                if target.get("id") == host.selected_target_id
            ),
            None,
        )
        tk.Button(
            button_row,
            text="🚀 派发到输入框",
            command=lambda: host._dispatch_to_calibrated_target(
                prompt,
                image_path,
                active_target,
            ),
            relief="flat",
            bg="#0867f2",
            fg="#ffffff",
            font=("Microsoft YaHei UI", 7, "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
        ).pack(side="left", padx=(0, 3))
        if image_path:
            tk.Button(
                button_row,
                text="📋 贴图",
                command=lambda: host._copy_single_image(image_path),
                relief="flat",
                bg="#f1f5f9",
                fg="#334155",
                font=("Microsoft YaHei UI", 7),
                cursor="hand2",
                padx=3,
                pady=1,
            ).pack(side="left", padx=(0, 3))
        if prompt:
            tk.Button(
                button_row,
                text="📝 贴词",
                command=lambda: host._copy_single_text(prompt, "Prompt 已复制"),
                relief="flat",
                bg="#f1f5f9",
                fg="#334155",
                font=("Microsoft YaHei UI", 7),
                cursor="hand2",
                padx=3,
                pady=1,
            ).pack(side="left", padx=(0, 3))
        tk.Button(
            button_row,
            text="✅ 已完成" if is_done else "标记完成",
            command=lambda: host.execute_task_action("complete", task),
            relief="flat",
            bg="#ecfdf5" if is_done else "#f1f5f9",
            fg="#047857" if is_done else "#64748b",
            font=("Microsoft YaHei UI", 7),
            cursor="hand2",
            padx=3,
            pady=1,
        ).pack(side="right")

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
