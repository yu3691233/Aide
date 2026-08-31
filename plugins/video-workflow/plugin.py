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
        "description": "优先从生成结果 video.currentSrc/<video src> 直链下载无平台水印视频；未提供直链时才监听浏览器下载目录",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_path": {"type": "string"},
                "timeout": {"type": "integer", "minimum": 1, "default": 120},
                "min_mtime": {"type": "number"},
                "video_src": {
                    "type": "string",
                    "description": "生成结果 video.currentSrc 或 video.src 的完整视频直链；优先使用此值，不点击下载按钮",
                },
                "referer": {
                    "type": "string",
                    "description": "读取 video.currentSrc 的页面地址，用于带登录态/来源校验的平台",
                },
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
    {
        "name": "import_storyboard_to_console",
        "description": "IDE Agent 全量或增量导入剧本分镜、世界观资产设定与带标记的提示词到控制台，支持自动依赖标记与会话策略",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "可选项目ID，不传则自动创建"},
                "project_name": {"type": "string", "description": "项目/故事名称"},
                "aspect_ratio": {"type": "string", "enum": ["16:9", "9:16", "1:1"], "default": "16:9"},
                "visual_profile": {"type": "object", "description": "Codex 从剧本解析出的全剧视觉规范；prompt_terms 为默认继承到角色和分镜的自然语言词条"},
                "world_bible": {
                    "type": "object",
                    "properties": {
                        "characters": {"type": "array", "items": {"type": "object"}},
                        "locations": {"type": "array", "items": {"type": "object"}},
                        "props": {"type": "array", "items": {"type": "object"}}
                    }
                },
                "shots": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "sequence_index": {"type": "integer"},
                            "title": {"type": "string"},
                            "narrative_text": {"type": "string"},
                            "dialogue": {"type": "string"},
                            "requested_duration_sec": {"type": "integer", "default": 5},
                            "image_prompt": {"type": "object"},
                            "video_prompt": {"type": "object"}
                        },
                        "required": ["title"]
                    }
                }
            },
            "required": ["shots"]
        }
    }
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

        try:
            import media_watcher
            sync_fn = getattr(media_watcher, "sync_completed_media_shot_tasks", None)
            if callable(sync_fn):
                from shared_runtime import runtime
                sync_fn(runtime=runtime, tasks=shot_tasks)
        except Exception:
            pass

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
                text="暂无排队中的 Web 分镜任务",
                bg="#ffffff",
                fg="#777f8f",
                font=("Microsoft YaHei UI", 8),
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
                font=("Microsoft YaHei UI", 8, "bold"),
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
        if bound_target:
            formatter = getattr(host, "_format_web_target_label", None)
            target_label = (
                formatter(bound_target)
                if callable(formatter)
                else str(bound_target.get("name") or "Web")
            )
            bound_label = f" ➔ [{target_label}]"
        else:
            bound_label = ""

        card = tk.Frame(
            parent,
            bg="#ffffff",
            bd=1,
            relief="solid",
            padx=6,
            pady=6,
        )
        card.pack(fill="x", pady=(0, 6), padx=1)

        # 1. 标题栏
        header = tk.Frame(card, bg="#ffffff")
        header.pack(fill="x", pady=(0, 4))
        status_str = str(task.get("status") or "").lower()
        is_running = not is_done and status_str in {"running", "dispatched", "进行中"}
        tk.Label(
            header,
            text=f"{'✅ [已就绪] ' if is_done else ('🎧 [等待下载] ' if is_running else '🎬 ')}{title}{bound_label}",
            font=("Microsoft YaHei UI", 8, "bold"),
            bg="#ffffff",
            fg="#059669" if is_done else ("#2563eb" if is_running else ("#7c3aed" if bound_target else "#0f172a")),
        ).pack(side="left")

        # 2. 中间内容区：左图右文
        body = tk.Frame(card, bg="#ffffff")
        body.pack(fill="x", pady=(0, 4))

        if image_path and os.path.exists(image_path):
            cache_key = f"{image_path}::thumb-side-68"
            if cache_key not in host.thumbnail_cache:
                try:
                    from PIL import Image, ImageTk
                    with Image.open(image_path) as image:
                        thumbnail = image.copy()
                        thumbnail.thumbnail((68, 120))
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
                image_label.pack(side="left", padx=(0, 6), anchor="n")
                image_label.bind(
                    "<Button-1>",
                    lambda _event, path=image_path: host._copy_single_image(path),
                )

        text_frame = tk.Frame(body, bg="#ffffff")
        text_frame.pack(side="left", fill="both", expand=True, anchor="n")

        def fit_text_to_available_width(_event=None):
            wrap = max(260, text_frame.winfo_width() - 10)
            for widget in text_frame.winfo_children():
                if isinstance(widget, tk.Label):
                    widget.configure(wraplength=wrap)

        text_frame.bind("<Configure>", fit_text_to_available_width)

        if dialogue:
            tk.Label(
                text_frame,
                text=f"💬 {dialogue}",
                font=("Microsoft YaHei UI", 8),
                bg="#ffffff",
                fg="#334155",
                wraplength=720,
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
                wraplength=720,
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

        # 3. 底部操作按钮栏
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

        dispatch_fn = getattr(host, "dispatch_to_calibrated_target_with_task", None)
        if callable(dispatch_fn):
            dispatch_cmd = lambda: dispatch_fn(prompt, image_path, active_target, task=task)
        else:
            dispatch_cmd = lambda: host._dispatch_to_calibrated_target(prompt, image_path, active_target)

        tk.Button(
            button_row,
            text="🔄 重新派发" if is_running else "🚀 派发到输入框",
            command=dispatch_cmd,
            relief="flat",
            bg="#2563eb" if is_running else "#0867f2",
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
            "import_storyboard_to_console": self.handle_import_storyboard_to_console,
        }
        handler = handlers.get(tool_name)
        if handler is None:
            return _error_result(f"视频工作流插件不支持工具: {tool_name}")
        return handler(arguments or {})

    def handle_import_storyboard_to_console(self, arguments):
        """将剧本、分镜、世界观资产与提示词标记直接写入控制台 SQLite 数据库，并同步推入悬浮窗任务流。"""
        shots = arguments.get("shots") or []
        if not shots or not isinstance(shots, list):
            return _error_result("缺少必填参数 shots（列表）")

        import sqlite3
        import time

        db_path = Path(os.environ.get("USERPROFILE", "C:/Users/mi")) / ".aide-video" / "aide-video.db"
        if not db_path.parent.exists():
            db_path.parent.mkdir(parents=True, exist_ok=True)

        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        project_id = arguments.get("project_id") or f"proj_{int(time.time() * 1000)}"
        project_name = arguments.get("project_name") or "从 Agent 导入的漫剧项目"
        aspect_ratio = arguments.get("aspect_ratio") or "16:9"
        visual_profile = arguments.get("visual_profile") or {}

        try:
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()

            # 1. 确保 project 存在
            cursor.execute("SELECT id FROM projects WHERE id = ?", (project_id,))
            if not cursor.fetchone():
                cursor.execute(
                    """
                    INSERT INTO projects (id, name, description, visual_profile, aspect_ratio, fps, voice_name, voice_rate, workspace_path, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 30, 'zh-CN-XiaoxiaoNeural-Female', 1.0, '', ?, ?)
                    """,
                    (project_id, project_name, "由 IDE Agent 导入", json.dumps(visual_profile, ensure_ascii=False), aspect_ratio, now, now),
                )

            # 2. 插入世界观资产 (World Bible)
            world_bible = arguments.get("world_bible") or {}
            world_assets_count = 0
            
            for char in world_bible.get("characters", []):
                asset_id = char.get("id") or f"char_{int(time.time() * 1000)}_{char.get('name', 'char')}"
                tags_json = json.dumps(char.get("tags") or [], ensure_ascii=False)
                meta_json = json.dumps(char.get("prompt_meta") or {"type": "character_design", "dependency": "independent", "session_strategy": "new_session"}, ensure_ascii=False)
                cursor.execute(
                    """
                    INSERT OR REPLACE INTO world_assets (id, project_id, asset_type, name, role, sub_type, tags, cover_url, prompt_zh, prompt_en, prompt_meta, created_at, updated_at)
                    VALUES (?, ?, 'character', ?, ?, '', ?, '', ?, ?, ?, ?, ?)
                    """,
                    (asset_id, project_id, char.get("name", "未命名角色"), char.get("role", ""), tags_json, char.get("prompt_zh", ""), char.get("prompt_en", ""), meta_json, now, now),
                )
                world_assets_count += 1

            for loc in world_bible.get("locations", []):
                asset_id = loc.get("id") or f"loc_{int(time.time() * 1000)}_{loc.get('name', 'loc')}"
                tags_json = json.dumps(loc.get("tags") or [], ensure_ascii=False)
                meta_json = json.dumps(loc.get("prompt_meta") or {"type": "location_establishing", "dependency": "independent", "session_strategy": "new_session"}, ensure_ascii=False)
                cursor.execute(
                    """
                    INSERT OR REPLACE INTO world_assets (id, project_id, asset_type, name, role, sub_type, tags, cover_url, prompt_zh, prompt_en, prompt_meta, created_at, updated_at)
                    VALUES (?, ?, 'location', ?, '', ?, ?, '', ?, ?, ?, ?, ?)
                    """,
                    (asset_id, project_id, loc.get("name", "未命名场景"), loc.get("type", ""), tags_json, loc.get("prompt_zh", ""), loc.get("prompt_en", ""), meta_json, now, now),
                )
                world_assets_count += 1

            for prop in world_bible.get("props", []):
                asset_id = prop.get("id") or f"prop_{int(time.time() * 1000)}_{prop.get('name', 'prop')}"
                tags_json = json.dumps(prop.get("tags") or [], ensure_ascii=False)
                meta_json = json.dumps(prop.get("prompt_meta") or {"type": "prop_closeup", "dependency": "independent", "session_strategy": "new_session"}, ensure_ascii=False)
                cursor.execute(
                    """
                    INSERT OR REPLACE INTO world_assets (id, project_id, asset_type, name, role, sub_type, tags, cover_url, prompt_zh, prompt_en, prompt_meta, created_at, updated_at)
                    VALUES (?, ?, 'prop', ?, '', ?, ?, '', ?, ?, ?, ?, ?)
                    """,
                    (asset_id, project_id, prop.get("name", "未命名道具"), prop.get("type", ""), tags_json, prop.get("prompt_zh", ""), prop.get("prompt_en", ""), meta_json, now, now),
                )
                world_assets_count += 1

            # 3. 插入分镜与提示词
            shots_count = 0
            for idx, shot in enumerate(shots):
                seq_idx = shot.get("sequence_index") or (idx + 1)
                shot_id = f"shot_{int(time.time() * 1000)}_{seq_idx}"
                title = shot.get("title") or f"分镜 {seq_idx}"
                narrative = shot.get("narrative_text") or ""
                dialogue = shot.get("dialogue") or ""
                dur = shot.get("requested_duration_sec") or 5

                cursor.execute(
                    """
                    INSERT INTO storyboard_shots (id, project_id, sequence_index, title, narrative_text, dialogue, requested_duration_sec, status, target_profile_id, metadata, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', 'general', '{}', ?, ?)
                    """,
                    (shot_id, project_id, seq_idx, title, narrative, dialogue, dur, now, now),
                )

                # 图片 Prompt
                img_p = shot.get("image_prompt")
                if img_p:
                    zh = img_p.get("zh", "") if isinstance(img_p, dict) else str(img_p)
                    en = img_p.get("en", "") if isinstance(img_p, dict) else ""
                    meta = img_p.get("meta") if isinstance(img_p, dict) else {}
                    meta_json = json.dumps(meta or {"type": "storyboard_frame", "dependency": "needs_reference", "session_strategy": "continue_session"}, ensure_ascii=False)
                    cursor.execute(
                        """
                        INSERT INTO prompt_revisions (id, project_id, shot_id, prompt_type, version, content, prompt_zh, negative_prompt, prompt_meta, source, created_at)
                        VALUES (?, ?, ?, 'image', 1, ?, ?, '', ?, 'agent_import', ?)
                        """,
                        (f"pr_img_{shot_id}", project_id, shot_id, en or zh, zh, meta_json, now),
                    )

                # 视频 Prompt
                vid_p = shot.get("video_prompt")
                if vid_p:
                    zh = vid_p.get("zh", "") if isinstance(vid_p, dict) else str(vid_p)
                    en = vid_p.get("en", "") if isinstance(vid_p, dict) else ""
                    meta = vid_p.get("meta") if isinstance(vid_p, dict) else {}
                    meta_json = json.dumps(meta or {"type": "video_motion", "platform_hint": "flow"}, ensure_ascii=False)
                    cursor.execute(
                        """
                        INSERT INTO prompt_revisions (id, project_id, shot_id, prompt_type, version, content, prompt_zh, negative_prompt, prompt_meta, source, created_at)
                        VALUES (?, ?, ?, 'video', 1, ?, ?, '', ?, 'agent_import', ?)
                        """,
                        (f"pr_vid_{shot_id}", project_id, shot_id, en or zh, zh, meta_json, now),
                    )

                shots_count += 1

            conn.commit()
            conn.close()

            # 4. 同时同步推入悬浮窗任务流以便无缝派发
            try:
                runtime = _get_runtime()
                for idx, shot in enumerate(shots):
                    title = shot.get("title") or f"分镜 {idx + 1}"
                    img_p = shot.get("image_prompt") or {}
                    prompt_txt = img_p.get("zh") if isinstance(img_p, dict) else str(img_p)
                    runtime.create_task(
                        text=f"【{project_name}】{title} | {prompt_txt}",
                        title=title,
                        source="agent_import",
                        priority="medium",
                        metadata={"project_id": project_id, "shot_index": idx + 1, "task_type": "media_shot"},
                    )
            except Exception:
                pass

            return _text_result(
                json.dumps(
                    {
                        "ok": True,
                        "project_id": project_id,
                        "project_name": project_name,
                        "shots_count": shots_count,
                        "world_assets_count": world_assets_count,
                        "message": f"成功将 {shots_count} 个分镜及 {world_assets_count} 个世界观资产导入控制台！",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        except Exception as exc:
            return _error_result(f"导入控制台数据库失败: {exc}")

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
            # 平台下载按钮可能导出带水印版本。生成卡片的 video.currentSrc
            # 是页面已经解析出的实际 MP4 地址，应直接服务端拉取，避免再次走
            # 下载按钮或浏览器 Downloads 目录。
            video_src = str(arguments.get("video_src") or arguments.get("source_url") or "").strip()
            if video_src:
                from cdp_browser import download_video_url

                result = download_video_url(
                    video_src.replace("&amp;", "&"),
                    target_path=target_path,
                    referer=str(arguments.get("referer") or ""),
                    source="video.currentSrc",
                    timeout=timeout,
                )
                if not result.get("ok"):
                    return _error_result(f"直链归集失败: {result.get('error')}")
                try:
                    import media_watcher
                    sync_fn = getattr(media_watcher, "sync_completed_media_shot_tasks", None)
                    if callable(sync_fn):
                        runtime = _get_runtime()
                        sync_fn(runtime=runtime)
                except Exception:
                    pass
                return _text_result(json.dumps(result, ensure_ascii=False, indent=2))

            from media_watcher import watch_and_harvest_download

            result = watch_and_harvest_download(
                target_path=target_path,
                timeout_sec=timeout,
                min_mtime=min_mtime,
            )
            if not result.get("ok"):
                return _error_result(f"归集失败: {result.get('error')}")
            try:
                import media_watcher
                sync_fn = getattr(media_watcher, "sync_completed_media_shot_tasks", None)
                if callable(sync_fn):
                    runtime = _get_runtime()
                    sync_fn(runtime=runtime)
            except Exception:
                pass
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
