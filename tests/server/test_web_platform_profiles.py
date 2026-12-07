import sys
from pathlib import Path


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from web_platform_profiles import parse_prompt_element, profile_for_url


def test_chatgpt_images_url_resolves_to_account_bound_chatgpt_profile():
    profile = profile_for_url("https://chatgpt.com/images")

    assert profile is not None
    assert profile["id"] == "auto_chatgpt_com"
    assert profile["prompt_selectors"][0] == "#prompt-textarea"
    assert profile["harvest_defaults"]["mode"] == "manual"


def test_gemini_url_resolves_to_gemini_platform():
    profile = profile_for_url("https://gemini.google.com/app")

    assert profile is not None
    assert profile["id"] == "gemini"
    assert "textarea" in profile["prompt_selectors"]


def test_pixverse_url_exposes_direct_video_harvest_defaults():
    profile = profile_for_url("https://app.pixverse.ai/create")

    assert profile is not None
    assert profile["id"] == "pixverse"
    assert profile["duration_min_sec"] == 4
    assert profile["duration_max_sec"] == 8
    assert profile["harvest_defaults"]["mode"] == "video_src"
    assert "/ori/" in profile["harvest_defaults"]["resource_url_patterns"]


def test_doubao_profile_exposes_video_mode_and_rich_editor_selectors():
    profile = profile_for_url("https://www.doubao.com/chat/123")

    assert profile is not None
    assert profile["id"] == "doubao"
    assert "button[data-component-type='skill-item'][data-skill-id='skill_bar_button_17']" in profile["mode_selectors"]
    assert "[contenteditable]:not([contenteditable='false'])" in profile["prompt_selectors"]


def test_parse_plaintext_only_contenteditable_as_prompt_input():
    parsed = parse_prompt_element(
        '<div role="textbox" contenteditable="plaintext-only" data-lexical-editor="true"></div>'
    )

    assert parsed["prompt_element_tag"] == "div"
    assert "[contenteditable]:not([contenteditable='false'])" in parsed["prompt_selectors"]


def test_parse_prompt_element_prefers_placeholder_and_prompt_class():
    parsed = parse_prompt_element(
        '<input translate="no" placeholder="输入文字，描述你想创作的画面内容" '
        'class="lv-input input-GtpbNd prompt-input-ZAmc58" value="">'
    )

    assert parsed["prompt_element_tag"] == "input"
    assert parsed["prompt_placeholder"] == "输入文字，描述你想创作的画面内容"
    assert parsed["prompt_selectors"][0] == "input[placeholder='输入文字，描述你想创作的画面内容']"
    assert "input.prompt-input-ZAmc58" in parsed["prompt_selectors"]
    assert parsed["uia_prompt_terms"] == ["输入文字，描述你想创作的画面内容"]


def test_parse_prompt_element_rejects_non_editable_markup():
    try:
        parse_prompt_element('<div class="search-result"></div>')
    except ValueError as exc:
        assert "没有解析到" in str(exc)
    else:
        raise AssertionError("non-editable markup must be rejected")


def test_parse_multiple_synchronised_prompt_elements_keeps_dom_order():
    parsed = parse_prompt_element(
        '<div class="prompt-textarea-sizer-REfmOW">这是输入框</div>'
        '<textarea class="lv-textarea prompt-textarea-t8tkKh" placeholder="描述画面">这是输入框</textarea>'
        '<input class="lv-input prompt-input-ZAmc58" placeholder="描述画面" value="这是输入框">'
    )

    assert parsed["prompt_element_tag"] == "textarea"
    assert parsed["prompt_selectors"][0] == "textarea[placeholder='描述画面']"
    assert "textarea.prompt-textarea-t8tkKh" in parsed["prompt_selectors"]
    assert "input.prompt-input-ZAmc58" in parsed["prompt_selectors"]
