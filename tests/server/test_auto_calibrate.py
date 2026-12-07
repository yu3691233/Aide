import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from PIL import Image

import auto_calibrate
from auto_calibrate import (
    CalibrationSuggestion,
    HIGH_CONFIDENCE,
    MEDIUM_CONFIDENCE,
    auto_detect_dialog_crop,
    auto_detect_input_box,
    confidence_label,
    suggest_calibration,
)


def _make_window_image(width=1200, height=800):
    """构造一个仿真 IDE 窗口截图：顶部工具栏 + 中部对话区 + 底部输入框。"""
    img = Image.new("RGB", (width, height), color=(30, 32, 36))
    px = img.load()
    # 上半部模拟对话气泡(背景均匀)
    for y in range(60, height - 90):
        for x in range(0, width):
            v = 40 + (x % 3)
            px[x, y] = (v, v, v + 4)
    # 底部输入框：宽度占比 60%，高度 60px，离底 24px
    ib_top = height - 90
    ib_bot = height - 24
    ib_left = int(width * 0.2)
    ib_right = int(width * 0.8)
    for y in range(ib_top, ib_bot):
        for x in range(ib_left, ib_right):
            px[x, y] = (220, 222, 226)
    return img


class ConfidenceLabelTests(unittest.TestCase):
    def test_high_confidence_label(self):
        self.assertEqual(confidence_label(0.9), "high")
        self.assertEqual(confidence_label(0.71), "high")

    def test_medium_confidence_label(self):
        self.assertEqual(confidence_label(0.5), "medium")
        self.assertEqual(confidence_label(MEDIUM_CONFIDENCE), "medium")

    def test_low_confidence_label(self):
        self.assertEqual(confidence_label(0.1), "low")
        self.assertEqual(confidence_label(0.0), "low")

    def test_nan_label(self):
        self.assertEqual(confidence_label(float("nan")), "unknown")


class CalibrationSuggestionToDictTests(unittest.TestCase):
    def test_crop_only_dict_omits_input_region(self):
        s = CalibrationSuggestion(left=10, top=20, right=30, bottom=40, dialog_position="center", confidence=0.8, source="visual")
        d = s.to_dict()
        self.assertEqual(d["left"], 10)
        self.assertEqual(d["dialog_position"], "center")
        self.assertNotIn("input_region", d)

    def test_input_only_dict_omits_crop_margins(self):
        s = CalibrationSuggestion(input_x_ratio=0.5, input_y_ratio=0.8, input_width_ratio=0.3, input_height_ratio=0.05, confidence=0.6, source="visual")
        d = s.to_dict()
        self.assertNotIn("left", d)
        self.assertEqual(d["input_region"]["x"], 0.5)

    def test_input_region_uses_top_left_coordinates(self):
        """input_region must match screenshot_engine's top-left + size contract."""
        with patch.object(auto_calibrate, "_detect_input_box", return_value=300):
            result = auto_detect_input_box(_make_window_image(), "trae").to_dict()["input_region"]
        self.assertGreater(result["width"], 0)
        self.assertGreater(result["height"], 0)
        self.assertAlmostEqual(result["x"] + result["width"] / 2, 0.5, places=4)

    def test_empty_dict_is_well_formed(self):
        s = CalibrationSuggestion()
        d = s.to_dict()
        self.assertEqual(d["confidence"], 0.0)
        self.assertEqual(d["source"], "none")
        self.assertNotIn("input_region", d)
        self.assertNotIn("left", d)


class DialogAutoDetectTests(unittest.TestCase):
    def setUp(self):
        self.img = _make_window_image()

    def test_visual_detection_returns_crop_bounds_and_safe_mode(self):
        result = auto_detect_dialog_crop(self.img, "trae")
        # 我们构造的图满足 dialog_detector 的检测前提(下方有显著跳变)，
        # 因此应该走视觉路径。如果检测失败也至少应返回启发式兜底(置信度 0.5)。
        self.assertIsNotNone(result.left)
        self.assertGreaterEqual(result.confidence, MEDIUM_CONFIDENCE)
        # dialog_position 应是已知枚举之一
        self.assertIn(result.dialog_position, {"left", "center", "right"})
        # 所有输出都必须是 None-safe 的整数(像素)
        self.assertIsInstance(result.left, int)
        self.assertIsInstance(result.top, int)
        self.assertIsInstance(result.right, int)
        self.assertIsInstance(result.bottom, int)
        # 输出绝不能破坏窗口完整性
        self.assertLess(result.left + result.right, self.img.width)

    def test_heuristic_only_for_ide_with_no_visual_match(self):
        # 强制让视觉检测失败：截断 detect_input_box 让它直接 raise，
        # 此时 auto_detect_dialog_crop 应回退到 IDE_HEURISTIC。
        with patch.object(auto_calibrate, "find_dialog_bounds", return_value=None):
            result = auto_detect_dialog_crop(self.img, "oc")
        self.assertEqual(result.source, "heuristic")
        self.assertEqual(result.confidence, 0.5)
        self.assertFalse(result.safe_mode)
        self.assertIn("oc", result.notes[0])

    def test_unknown_ide_returns_no_suggestion(self):
        result = auto_detect_dialog_crop(self.img, "completely-unknown-ide")
        self.assertEqual(result.source, "none")
        self.assertEqual(result.confidence, 0.0)
        self.assertFalse(result.safe_mode)

    def test_zero_size_image_is_safe(self):
        result = auto_detect_dialog_crop(None, "trae")
        self.assertEqual(result.source, "none")
        self.assertEqual(result.confidence, 0.0)
        self.assertFalse(result.safe_mode)
        self.assertIn("\u56fe\u50cf\u5c3a\u5bf8\u65e0\u6548", result.notes[0])


class InputBoxAutoDetectTests(unittest.TestCase):
    def setUp(self):
        self.img = _make_window_image()

    def test_visual_detection_returns_0_to_1_ratios(self):
        result = auto_detect_input_box(self.img, "trae")
        if result.source == "visual":
            self.assertGreaterEqual(result.input_y_ratio, 0.0)
            self.assertLessEqual(result.input_y_ratio, 1.0)
            input_center_x = result.input_x_ratio + result.input_width_ratio / 2
            self.assertGreaterEqual(input_center_x, 0.5 - 1e-6)
            self.assertLessEqual(input_center_x, 0.5 + 1e-6)
            # 视觉路径下 safe_mode 取决于置信度阈值
            if result.confidence >= MEDIUM_CONFIDENCE:
                self.assertTrue(result.safe_mode)
            else:
                self.assertFalse(result.safe_mode)
        else:
            # 视觉检测失败时仍可能给启发式兜底
            self.assertEqual(result.source, "heuristic")
            self.assertEqual(result.confidence, 0.4)
            self.assertFalse(result.safe_mode)

    def test_heuristic_only_fallback_for_known_ide(self):
        with patch.object(auto_calibrate, "_detect_input_box", return_value=None):
            result = auto_detect_input_box(self.img, "oc")
        self.assertEqual(result.source, "heuristic")
        self.assertEqual(result.input_y_ratio + result.input_height_ratio / 2, 0.88)
        self.assertFalse(result.safe_mode)

    def test_unknown_ide_returns_no_suggestion(self):
        with patch.object(auto_calibrate, "_detect_input_box", return_value=None):
            result = auto_detect_input_box(self.img, "made-up-ide")
        self.assertEqual(result.source, "none")
        self.assertEqual(result.confidence, 0.0)
        self.assertFalse(result.safe_mode)


class SuggestCalibrationTests(unittest.TestCase):
    def test_returns_both_dialog_and_input_box(self):
        img = _make_window_image()
        result = suggest_calibration(img, "trae")
        self.assertTrue(result["ok"])
        self.assertIn("dialog", result)
        self.assertIn("input_box", result)
        self.assertEqual(result["ide_key"], "trae")
        # 两个分支都不应该写出持久化文件
        self.assertNotIn("left", result["input_box"])
        self.assertNotIn("input_region", result["dialog"])


class CalibrationEndpointTests(unittest.TestCase):
    """通过 Flask 测试客户端验证 /api/calibrate/auto-suggest 不修改任何持久化配置。"""

    def setUp(self):
        from flask import Flask
        import routes.ide_routes as ide_routes
        self.app = Flask(__name__)
        self.app.register_blueprint(ide_routes.ide_bp)
        self.client = self.app.test_client()
        # 准备一个临时 CROPS_FILE
        import tempfile
        from screenshot_engine import CROPS_FILE as real_path
        self._tmpdir = tempfile.TemporaryDirectory()
        self._tmp_path = Path(self._tmpdir.name) / "screenshot_crops.json"
        import screenshot_engine as se
        self._crops_patcher = patch.object(se, "CROPS_FILE", str(self._tmp_path))
        self._window_patcher = patch.object(se, "_find_target_window", return_value=None)
        self._crops_patcher.start()
        self._window_patcher.start()
        self.addCleanup(self._crops_patcher.stop)
        self.addCleanup(self._window_patcher.stop)
        self.addCleanup(self._tmpdir.cleanup)

    def test_endpoint_returns_dialog_and_input_box_for_known_ide(self):
        # 注入一个假的 PIL.Image 捕获，跳过真实截图
        from PIL import Image
        fake_img = _make_window_image()
        with patch("routes.ide_routes._capture_ide_window_image", return_value=(fake_img, "primary")):
            resp = self.client.post("/api/calibrate/auto-suggest", json={"key": "codex"})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["ide_key"], "codex")
        self.assertIn("dialog", body)
        self.assertIn("input_box", body)
        # 重要：绝不能修改任何持久化文件
        self.assertFalse(self._tmp_path.exists(), "auto-suggest 不应创建 CROPS_FILE")

    def test_endpoint_rejects_missing_key(self):
        resp = self.client.post("/api/calibrate/auto-suggest", json={})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.get_json()["ok"])

    def test_endpoint_rejects_invalid_mode(self):
        resp = self.client.post("/api/calibrate/auto-suggest", json={"key": "codex", "mode": "oops"})
        self.assertEqual(resp.status_code, 400)

    def test_endpoint_handles_no_capture_gracefully(self):
        with patch("routes.ide_routes._capture_ide_window_image", return_value=(None, "primary")):
            resp = self.client.post("/api/calibrate/auto-suggest", json={"key": "codex"})
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("\u65e0\u6cd5\u6355\u83b7", body["error"])

    def test_endpoint_filters_mode_to_crop_only(self):
        fake_img = _make_window_image()
        with patch("routes.ide_routes._capture_ide_window_image", return_value=(fake_img, "primary")):
            resp = self.client.post("/api/calibrate/auto-suggest", json={"key": "oc", "mode": "crop"})
        body = resp.get_json()
        self.assertNotIn("input_box", body)
        self.assertIn("dialog", body)


class RightPanelThreeColumnLayoutTests(unittest.TestCase):
    """模拟真实 1920x1080 三栏深色 IDE：左侧文件树 + 中间代码区 + 右侧对话栏。"""

    def _make_three_col_ide(self):
        from PIL import ImageDraw
        w, h = 1920, 1080
        img = Image.new("RGB", (w, h), color=(24, 26, 31))
        draw = ImageDraw.Draw(img)
        # 左侧文件树 (0..260)
        draw.rectangle([0, 40, 260, h], fill=(28, 30, 35))
        draw.line([260, 0, 260, h], fill=(55, 58, 65), width=2)
        for y in range(60, h - 40, 28):
            draw.rectangle([20, y, 180, y + 12], fill=(90, 95, 105))
        # 中间代码编辑区 (262..1280) - 密集代码行
        draw.rectangle([262, 40, 1280, h], fill=(20, 22, 27))
        draw.line([1280, 0, 1280, h], fill=(60, 64, 72), width=2)
        for y in range(60, h - 60, 22):
            draw.rectangle([290, y, 290 + ((y * 17) % 600 + 80), y + 10], fill=(120, 130, 145))
        # 右侧 AI 对话面板 (1282..1920)
        draw.rectangle([1282, 40, w, h], fill=(32, 34, 40))
        # 对话框底部输入框 (1306..1896, h-150..h-40)
        draw.rectangle([1306, h - 150, 1896, h - 40], fill=(48, 52, 62), outline=(95, 102, 118), width=2)
        return img

    def test_right_panel_input_box_center_is_accurate_not_half(self):
        img = self._make_three_col_ide()
        res = auto_detect_input_box(img, "antigravity_ide")
        self.assertEqual(res.source, "visual")
        self.assertGreaterEqual(res.confidence, HIGH_CONFIDENCE)
        center_x = res.input_x_ratio + res.input_width_ratio / 2.0
        center_y = res.input_y_ratio + res.input_height_ratio / 2.0
        # 真实输入框中心在 (1306+1896)/2 / 1920 ≈ 0.834
        self.assertAlmostEqual(center_x, 1601 / 1920, delta=0.04)
        self.assertAlmostEqual(center_y, (1080 - 95) / 1080, delta=0.04)

    def test_right_panel_crop_trims_file_tree_and_code_area(self):
        img = self._make_three_col_ide()
        res = auto_detect_dialog_crop(img, "antigravity_ide")
        self.assertEqual(res.source, "visual")
        self.assertEqual(res.dialog_position, "right")
        # 应准确吸附到 1280 分割线附近，剔除左侧文件树和代码区
        self.assertAlmostEqual(res.left, 1282, delta=25)
        self.assertLessEqual(res.right, 25)


if __name__ == "__main__":
    unittest.main()
