import pytest
import os
import time
from unittest.mock import patch
import sys
from pathlib import Path

_server_dir = str(Path(__file__).parent.parent.parent / "server")
if _server_dir not in sys.path:
    sys.path.insert(0, _server_dir)

import shared_runtime
from shared_runtime import (
    read_clipboard,
    write_clipboard,
    append_clipboard_item,
    toggle_pin_clipboard_item,
    clean_clipboard_history,
    detect_category,
    MAX_UNPINNED_CLIPBOARD_ITEMS,
)

@pytest.fixture(autouse=True)
def temp_clipboard_file(tmp_path, monkeypatch):
    clip_file = tmp_path / "test_clipboard.json"
    monkeypatch.setattr(shared_runtime, "CLIPBOARD_FILE", clip_file)
    write_clipboard([])
    return clip_file

def test_detect_category():
    assert detect_category("https://aidelink.cc") == "link"
    assert detect_category("http://localhost:8000") == "link"
    assert detect_category("def hello_world(): return 42") == "code"
    assert detect_category("function test() { console.log(1); }") == "code"
    assert detect_category("请帮我修复这个 Bug") == "prompt"
    assert detect_category("普通文本测试") == "text"

def test_append_clipboard_item_basic():
    res = append_clipboard_item("测试 1", source="phone")
    assert len(res) == 1
    assert res[0]["text"] == "测试 1"
    assert res[0]["source"] == "phone"
    assert res[0]["category"] == "text"
    assert res[0]["pinned"] is False

def test_append_clipboard_deduplication_and_bump_to_top():
    append_clipboard_item("第一条")
    append_clipboard_item("第二条")
    res = append_clipboard_item("第一条") # Repeat item
    
    assert len(res) == 2
    assert res[0]["text"] == "第一条" # Bumped to top
    assert res[1]["text"] == "第二条"

def test_append_clipboard_empty_filter():
    append_clipboard_item("有效数据")
    res1 = append_clipboard_item("")
    res2 = append_clipboard_item("   \n\t  ")
    assert len(res1) == 1
    assert len(res2) == 1
    assert res2[0]["text"] == "有效数据"

def test_append_clipboard_capping():
    for i in range(120):
        append_clipboard_item(f"条目 {i}")
    res = read_clipboard()
    assert len(res) == MAX_UNPINNED_CLIPBOARD_ITEMS
    assert res[0]["text"] == "条目 119"

def test_toggle_pin_item():
    res = append_clipboard_item("重要 Prompt", pinned=False)
    item_id = res[0]["id"]
    
    # Pin it
    res_pinned = toggle_pin_clipboard_item(item_id)
    assert res_pinned[0]["pinned"] is True
    
    # Unpin it
    res_unpinned = toggle_pin_clipboard_item(item_id)
    assert res_unpinned[0]["pinned"] is False

def test_clean_clipboard_history():
    append_clipboard_item("普通条目 1")
    append_clipboard_item("普通条目 2")
    res_pin = append_clipboard_item("置顶条目", pinned=True)
    
    # Clear unpinned
    cleaned = clean_clipboard_history(action="clear_unpinned")
    assert len(cleaned) == 1
    assert cleaned[0]["text"] == "置顶条目"
    
    # Clear all
    all_cleaned = clean_clipboard_history(action="clear_all")
    assert len(all_cleaned) == 0
