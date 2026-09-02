# -*- coding: utf-8 -*-
import os, sys
from pathlib import Path
import chatgpt_image_harvest as harvest

def test_find_image_in_binary():
    png_payload = b"\x00\x00\x00" + harvest.PNG_MAGIC + b"some_image_data" + harvest.IEND_MAGIC + b"trailing_bytes"
    extracted = harvest.find_image_in_binary(png_payload)
    assert extracted.startswith(harvest.PNG_MAGIC)
    assert extracted.endswith(harvest.IEND_MAGIC)

def test_candidate_scanner():
    cands = harvest.get_candidate_images_since(0)
    assert isinstance(cands, list)

def test_harvest_waits_for_complete_png(tmp_path, monkeypatch):
    source = tmp_path / 'f_cache'
    output = tmp_path / 'shot.png'
    source.write_bytes(harvest.PNG_MAGIC + b'incomplete')

    calls = {'count': 0}

    def candidates(_since_ts):
        calls['count'] += 1
        if calls['count'] == 2:
            source.write_bytes(harvest.PNG_MAGIC + b'x' * 60000 + harvest.IEND_MAGIC)
        return [(1.0, source.stat().st_size, str(source))]

    monkeypatch.setattr(harvest, 'get_candidate_images_since', candidates)

    assert harvest.harvest_image(str(output), 0, timeout_sec=1, poll_interval=0.01)
    assert output.read_bytes().startswith(harvest.PNG_MAGIC)
    assert output.read_bytes().endswith(harvest.IEND_MAGIC)


def test_image_dispatch_keeps_chatgpt_mode_switch(monkeypatch):
    import inject_to_ide

    key_calls = []
    win = type("Window", (), {"left": 0, "top": 0, "width": 1200, "height": 800})()
    monkeypatch.setattr(inject_to_ide, "resolve_target_window", lambda _target: win)
    monkeypatch.setattr(inject_to_ide, "activate_window", lambda _win: True)
    monkeypatch.setattr(inject_to_ide, "robust_copy", lambda _text: True)
    monkeypatch.setattr(
        inject_to_ide,
        "_send_key_combination",
        lambda *keys: key_calls.append(keys) or True,
    )
    monkeypatch.setattr(harvest.time, "sleep", lambda _seconds: None)

    ok, _detail = harvest.dispatch_i2i_to_chatgpt("draw a storyboard frame")

    assert ok
    assert key_calls[:2] == [(0x12, 0x31), (0x12, 0x31)]
