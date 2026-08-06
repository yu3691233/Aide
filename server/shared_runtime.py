import os
import time
from datetime import datetime
from paths import BRIDGE_DIR, HISTORY_FILE, CLIPBOARD_FILE
from json_utils import safe_read_json, safe_write_json
from task_runtime import TaskRuntime

MAX_UNPINNED_CLIPBOARD_ITEMS = 100

def detect_category(text):
    text_strip = (text or "").strip()
    if text_strip.startswith("http://") or text_strip.startswith("https://") or text_strip.startswith("www."):
        return "link"
    code_keywords = ["def ", "function", "class ", "import ", "const ", "var ", "let ", "val ", "fun ", "select ", "where "]
    if any(kw in text_strip.lower() for kw in code_keywords) or ("{" in text_strip and "}" in text_strip) or (";" in text_strip and "\n" in text_strip):
        return "code"
    if text_strip.lower().startswith("prompt:") or "请" in text_strip or "帮我" in text_strip or len(text_strip) > 200:
        return "prompt"
    return "text"

runtime = TaskRuntime(BRIDGE_DIR)

def init_files():
    if not os.path.exists(HISTORY_FILE):
        safe_write_json(HISTORY_FILE, [])
    if not os.path.exists(CLIPBOARD_FILE):
        safe_write_json(CLIPBOARD_FILE, [])
    runtime.ensure_storage()

def read_history():
    init_files()
    return safe_read_json(HISTORY_FILE, [])

def write_history(history):
    safe_write_json(HISTORY_FILE, history)

def read_clipboard():
    init_files()
    data = safe_read_json(CLIPBOARD_FILE, [])
    if not isinstance(data, list):
        return []
    return data

def write_clipboard(history):
    safe_write_json(CLIPBOARD_FILE, history)

def append_clipboard_item(text, source="phone", pinned=False, category=None):
    text_clean = (text or "").strip()
    if not text_clean:
        return read_clipboard()

    history = read_clipboard()
    if not isinstance(history, list):
        history = []

    existing_pinned = False
    existing_id = None
    new_history = []

    for item in history:
        if isinstance(item, dict) and item.get("text", "").strip() == text_clean:
            if item.get("pinned"):
                existing_pinned = True
            if item.get("id"):
                existing_id = item.get("id")
        elif isinstance(item, dict):
            new_history.append(item)

    is_pinned = bool(pinned or existing_pinned)
    item_id = existing_id or f"clip_{int(time.time() * 1000)}"
    item_category = category or detect_category(text_clean)

    new_item = {
        "id": item_id,
        "text": text_clean,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "timestamp": time.time(),
        "source": source,
        "pinned": is_pinned,
        "category": item_category,
    }

    new_history.insert(0, new_item)

    pinned_items = [it for it in new_history if isinstance(it, dict) and it.get("pinned")]
    unpinned_items = [it for it in new_history if isinstance(it, dict) and not it.get("pinned")]
    unpinned_items = unpinned_items[:MAX_UNPINNED_CLIPBOARD_ITEMS]

    final_history = pinned_items + unpinned_items
    write_clipboard(final_history)
    return final_history

def toggle_pin_clipboard_item(item_id_or_text):
    history = read_clipboard()
    if not isinstance(history, list):
        return []
    target = str(item_id_or_text or "").strip()
    if not target:
        return history

    for item in history:
        if isinstance(item, dict):
            if item.get("id") == target or item.get("text", "").strip() == target:
                item["pinned"] = not item.get("pinned", False)
                break

    pinned_items = [it for it in history if isinstance(it, dict) and it.get("pinned")]
    unpinned_items = [it for it in history if isinstance(it, dict) and not it.get("pinned")]
    unpinned_items = unpinned_items[:MAX_UNPINNED_CLIPBOARD_ITEMS]

    final_history = pinned_items + unpinned_items
    write_clipboard(final_history)
    return final_history

def clean_clipboard_history(action="rule_clean", max_days=7):
    history = read_clipboard()
    if not isinstance(history, list):
        return []

    if action == "clear_all":
        write_clipboard([])
        return []

    if action == "clear_unpinned":
        pinned_items = [it for it in history if isinstance(it, dict) and it.get("pinned")]
        write_clipboard(pinned_items)
        return pinned_items

    now = time.time()
    cutoff = now - (max_days * 86400)
    final_history = []
    for item in history:
        if not isinstance(item, dict):
            continue
        if item.get("pinned"):
            final_history.append(item)
            continue
        ts = item.get("timestamp", 0)
        text = (item.get("text") or "").strip()
        if not text:
            continue
        if ts > 0 and ts < cutoff:
            continue
        final_history.append(item)

    write_clipboard(final_history)
    return final_history
