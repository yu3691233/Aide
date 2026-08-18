# -*- coding: utf-8 -*-
import os, sys
import chatgpt_image_harvest as harvest

def test_find_image_in_binary():
    png_payload = b"\x00\x00\x00" + harvest.PNG_MAGIC + b"some_image_data" + harvest.IEND_MAGIC + b"trailing_bytes"
    extracted = harvest.find_image_in_binary(png_payload)
    assert extracted.startswith(harvest.PNG_MAGIC)
    assert extracted.endswith(harvest.IEND_MAGIC)

def test_candidate_scanner():
    cands = harvest.get_candidate_images_since(0)
    assert isinstance(cands, list)
