"""Reusable DOM/CDP hints for supported web-injection platforms.

These are platform rules, not account data. Account-specific browser/profile/URL
information remains in ``state/web_targets.json``.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Any, Dict, Optional
from urllib.parse import urlparse


PLATFORM_PROFILES: Dict[str, Dict[str, Any]] = {
    "auto_chatgpt_com": {
        "domains": ("chatgpt.com", "chat.openai.com"),
        "prompt_selectors": (
            "#prompt-textarea",
            "[contenteditable='true'][role='textbox']",
            "[role='textbox']",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": ("[role='tab']", "button"),
        "load_markers": ("#prompt-textarea", "描述新图片", "与 ChatGPT 聊天", "Images"),
        "uia_prompt_terms": (
            "描述新图片",
            "与 ChatGPT 聊天",
            "问问 ChatGPT",
            "Describe a new image",
        ),
        "duration_min_sec": 0,
        "duration_max_sec": 0,
        "duration_control": "unsupported",
        # ChatGPT's Images workspace is an image composer.  Do not expose a
        # video-download default here; image harvest requires its own explicit
        # route and must not be mistaken for a completed video capture.
        "harvest_defaults": {
            "mode": "manual",
            "video_selectors": (),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "server",
            "download_selectors": (),
            "resource_url_patterns": (),
            "wait_timeout_sec": 180,
            "settle_ms": 1200,
        },
    },
    "gemini": {
        "domains": ("gemini.google.com",),
        "prompt_selectors": (
            "textarea",
            "textarea[placeholder*='Enter a prompt' i]",
            "textarea[placeholder*='Ask Gemini' i]",
            "[contenteditable='true']",
            "[role='textbox']",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": ("[role='tab']", "button"),
        "load_markers": ("textarea", "Gemini", "Ask Gemini"),
        "uia_prompt_terms": (
            "Enter a prompt",
            "Ask Gemini",
            "输入提示",
        ),
        "duration_min_sec": 0,
        "duration_max_sec": 0,
        "duration_control": "unsupported",
        "harvest_defaults": {
            "mode": "download_directory",
            "video_selectors": ("video",),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "server",
            "download_selectors": (),
            "resource_url_patterns": (),
            "wait_timeout_sec": 120,
            "settle_ms": 1500,
        },
    },
    "jimeng": {
        "domains": ("jimeng.jianying.com", "jimeng.com"),
        "prompt_selectors": (
            "input.prompt-input-ZAmc58",
            "input.input-GtpbNd",
            "input[placeholder*='输入文字，描述你想创作的画面内容']",
            "input[placeholder*='描述你想创作的画面内容']",
            "input.prompt-input-KcV3eA",
            "input[placeholder='Describe the video you\'re imagining']",
            "textarea.prompt-textarea-VmuAIn",
            "textarea.lv-textarea.textarea-mt3YJE",
            "textarea[placeholder*='Describe']",
            "textarea",
            "[contenteditable='true']",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": ("[role='tab']", "button"),
        "load_markers": ("textarea", "prompt-textarea", "生成", "Generate"),
        "uia_prompt_terms": (
            "输入文字，描述你想创作的画面内容",
            "描述你想创作的画面内容",
        ),
        "duration_min_sec": 5,
        "duration_max_sec": 10,
        "duration_control": "manual",
        "harvest_defaults": {
            "mode": "video_src",
            "video_selectors": ("video",),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "server",
            "download_selectors": (),
            "resource_url_patterns": ("mime_type=video_mp4", "vlabvod.com", "/video/"),
            "wait_timeout_sec": 180,
            "settle_ms": 1200,
        },
    },
    "flow": {
        "domains": ("labs.google", "labs.google.com"),
        "prompt_selectors": (
            "textarea",
            "textarea[placeholder*='prompt' i]",
            "[contenteditable='true']",
            "[role='textbox']",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": ("[role='tab']", "button"),
        "load_markers": ("textarea", "Flow", "prompt"),
        "uia_prompt_terms": (
            "您希望创作什么内容",
            "what would you like to create",
        ),
        "duration_min_sec": 4,
        "duration_max_sec": 10,
        "duration_control": "prompt",
        "harvest_defaults": {
            "mode": "video_src",
            "video_selectors": ("video",),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "browser_download",
            "download_selectors": (),
            "resource_url_patterns": ("/fx/api/trpc/media.getMediaUrlRedirect",),
            "wait_timeout_sec": 180,
            "settle_ms": 1500,
        },
    },
    "dreamina": {
        "domains": ("dreamina.capcut.com", "dreamina.com"),
        "prompt_selectors": (
            "textarea",
            "textarea[placeholder*='prompt' i]",
            "[contenteditable='true']",
            "[role='textbox']",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": ("[role='tab']", "button"),
        "load_markers": ("textarea", "Dreamina", "prompt"),
        "duration_min_sec": 5,
        "duration_max_sec": 5,
        "duration_control": "fixed",
        "harvest_defaults": {
            "mode": "video_src",
            "video_selectors": ("video",),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "server",
            "download_selectors": (),
            "resource_url_patterns": ("mime_type=video_mp4", "/video/"),
            "wait_timeout_sec": 180,
            "settle_ms": 1200,
        },
    },
    "doubao": {
        "domains": ("doubao.com", "dola.com"),
        "prompt_selectors": (
            "div.tiptap.ProseMirror[contenteditable]:not([contenteditable='false'])",
            ".ProseMirror[contenteditable]:not([contenteditable='false'])",
            "[data-lexical-editor='true']",
            "[contenteditable]:not([contenteditable='false'])[role='textbox']",
            "[contenteditable]:not([contenteditable='false'])",
            "[role='textbox']",
            "textarea",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": (
            "button[data-component-type='skill-item'][data-skill-id='skill_bar_button_17']",
            "button[data-component-type='skill-item'][data-input-engine-action-source='actionbar']",
            "button.skill-bar-button[data-dbx-name='button']",
        ),
        "load_markers": ("ProseMirror", "豆包", "视频生成"),
        "uia_prompt_terms": ("问问豆包", "发送消息", "描述你想生成的视频"),
        "duration_min_sec": 0,
        "duration_max_sec": 0,
        "duration_control": "platform",
        "harvest_defaults": {
            "mode": "video_src",
            "video_selectors": ("video",),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "browser_download",
            "download_selectors": (),
            "resource_url_patterns": ("doubao", "byteimg", "bytecdn", ".mp4"),
            "wait_timeout_sec": 240,
            "settle_ms": 1500,
        },
    },
    "pixverse": {
        "domains": ("pixverse.ai", "app.pixverse.ai"),
        "prompt_selectors": (
            "textarea.w-full",
            "textarea.bg-transparent",
            "textarea.border-0",
            "textarea[placeholder*='PixVerse' i]",
            "textarea[placeholder*='describe' i]",
            "textarea[placeholder*='prompt' i]",
            "textarea",
            "[contenteditable='true']",
        ),
        "model_selectors": ("[role='combobox']", "button"),
        "mode_selectors": ("[role='tab']", "button"),
        "load_markers": ("textarea", "PixVerse", "Create"),
        "uia_prompt_terms": (
            "PixVerse",
            "Create",
            "prompt",
        ),
        "duration_min_sec": 4,
        "duration_max_sec": 8,
        "duration_control": "manual",
        "harvest_defaults": {
            "mode": "video_src",
            "video_selectors": ("video",),
            "video_url_attribute": "currentSrc",
            "fetch_mode": "server",
            "download_selectors": (),
            "resource_url_patterns": ("/ori/", "media.pixverse.ai", "mime_type=video_mp4", ".mp4"),
            "wait_timeout_sec": 180,
            "settle_ms": 1200,
        },
    },
}


def profile_for_url(url: str) -> Optional[Dict[str, Any]]:
    host = (urlparse(str(url or "")).hostname or "").lower()
    for key, profile in PLATFORM_PROFILES.items():
        if any(host == domain or host.endswith("." + domain) for domain in profile["domains"]):
            return {"id": key, **profile}
    return None


class _PromptElementParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []

    def handle_starttag(self, tag, attrs):
        values = {str(key).lower(): str(value or "") for key, value in attrs}
        contenteditable = values.get("contenteditable", "").lower()
        if tag.lower() in {"input", "textarea"} or (contenteditable and contenteditable != "false"):
            self.elements.append({"tag": tag.lower(), "attrs": values})


def parse_prompt_element(source: str) -> Dict[str, Any]:
    """Turn pasted Prompt HTML into stable DOM and UIA matching hints."""
    parser = _PromptElementParser()
    parser.feed(str(source or "").strip())
    if not parser.elements:
        raise ValueError("没有解析到 input、textarea 或 contenteditable 输入元素")
    selectors = []
    all_classes = []
    placeholders = []
    for element in parser.elements:
        tag = element["tag"]
        attrs = element["attrs"]
        placeholder = attrs.get("placeholder", "").strip()
        element_id = attrs.get("id", "").strip()
        classes = [item for item in attrs.get("class", "").split() if item]
        all_classes.extend(classes)
        if placeholder:
            placeholders.append(placeholder)
            escaped = placeholder.replace("\\", "\\\\").replace("'", "\\'")
            selectors.append(f"{tag}[placeholder='{escaped}']")
        if element_id:
            selectors.append(f"{tag}#{element_id}")
        semantic_classes = sorted(
            classes,
            key=lambda value: ("prompt" not in value.lower(), tag not in value.lower(), len(value)),
        )
        selectors.extend(f"{tag}.{value}" for value in semantic_classes[:3])
        if not placeholder and not element_id and not classes:
            selectors.append("[contenteditable]:not([contenteditable='false'])" if attrs.get("contenteditable", "").lower() not in {"", "false"} else tag)
    primary = parser.elements[0]
    primary_placeholder = primary["attrs"].get("placeholder", "").strip()
    return {
        "prompt_element_tag": primary["tag"],
        "prompt_placeholder": primary_placeholder,
        "prompt_classes": list(dict.fromkeys(all_classes)),
        "prompt_selectors": list(dict.fromkeys(selectors)),
        "uia_prompt_terms": list(dict.fromkeys(placeholders)),
        "selector": selectors[0],
    }
