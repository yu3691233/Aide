from pathlib import Path


CONFIG_JS = Path(__file__).resolve().parents[2] / "server" / "static" / "js" / "config.js"


def _source():
    return CONFIG_JS.read_text(encoding="utf-8")


def test_auto_suggestion_has_separate_candidate_overlays():
    source = _source()
    assert 'id="calib-rect"' in source
    assert 'id="calib-input-rect"' in source
    assert 'id="calib-auto-crop-rect"' in source
    assert 'id="calib-auto-input-rect"' in source
    assert "#58a6ff" in source  # manual/saved crop
    assert "#3fb950" in source  # manual/saved input
    assert "#f0883e" in source  # unapplied auto candidate


def test_detection_only_renders_candidate_and_apply_promotes_it():
    source = _source()
    detect_start = source.index("autoSuggestResult = resp;")
    detect_end = source.index("} catch (e)", detect_start)
    detection = source[detect_start:detect_end]
    assert "renderAutoCandidate();" in detection
    assert "initLeft =" not in detection
    assert "overlay.dataset.inputRegion =" not in detection

    apply_start = source.index("function applyAutoSuggestion(mode)")
    apply_end = source.index("if (autoDetectBtn)", apply_start)
    apply_block = source[apply_start:apply_end]
    assert "initLeft = Number(data.left)" in apply_block
    assert "currentInputRegion = region" in apply_block
    assert "autoSuggestViewMode = null" in apply_block
    assert "手动保存" in apply_block or "\\u624b\\u52a8\\u4fdd\\u5b58" in apply_block
