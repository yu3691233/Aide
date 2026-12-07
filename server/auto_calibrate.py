"""
auto_calibrate.py — IDE 输入框与对话面板自动识别（第一版）

目标：在保留人工校准为兜底的前提下，让 IDE 输入框定位和对话区域
裁剪边界可由本地、确定性的启发式自动给出候选，并附带置信度，
避免外部 AI 依赖。

安全约束：
- 不修改任何持久化配置，仅返回候选。
- 自动识别结果在 UI 上必须由用户确认才生效。
- 不会触发任何键盘/鼠标后台动作（不替代 `focus_input_enabled`）。
- 不在密码/敏感输入条件下注入自动操作（密码识别仅依靠 IDE 主动
  提示，本模块无法从纯图像可靠判定）。
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# 复用现有 dialog_detector 的视觉检测常量与启发式表，确保自动识别
# 与 `/screenshot/dialog` 的行为保持一致。
try:
    from dialog_detector import (
        IDE_HEURISTIC,
        _detect_input_box,
        _detect_panel_edges,
        detect_input_box_rect,
        find_dialog_bounds,
    )
except Exception:  # pragma: no cover - 单元测试时会直接 stub
    IDE_HEURISTIC = {}
    _detect_input_box = None  # type: ignore[assignment]
    _detect_panel_edges = None  # type: ignore[assignment]
    detect_input_box_rect = None  # type: ignore[assignment]
    find_dialog_bounds = None  # type: ignore[assignment]


logger = logging.getLogger("aidelink.auto_calibrate")


# 置信度阈值 — UI 据此决定显示哪种提示，需要与前端 badge 颜色一致。
HIGH_CONFIDENCE = 0.7
MEDIUM_CONFIDENCE = 0.4


@dataclass
class CalibrationSuggestion:
    """统一的自动识别结果结构，便于后端/前端复用。"""

    # crop 模式：四个边距（像素，原图坐标系）
    left: Optional[int] = None
    top: Optional[int] = None
    right: Optional[int] = None
    bottom: Optional[int] = None
    dialog_position: Optional[str] = None  # "left"/"center"/"right"
    # input 模式：相对于原图 (0..1) 的输入框中心
    input_x_ratio: Optional[float] = None
    input_y_ratio: Optional[float] = None
    input_width_ratio: Optional[float] = None
    input_height_ratio: Optional[float] = None
    # 公共字段
    confidence: float = 0.0
    source: str = "none"  # visual / heuristic / none
    notes: List[str] = field(default_factory=list)
    safe_mode: bool = True  # 是否可以在自动识别后直接保存（False 需用户确认）

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "confidence": round(self.confidence, 3),
            "source": self.source,
            "notes": list(self.notes),
            "safe_mode": self.safe_mode,
        }
        if self.input_x_ratio is not None:
            out["input_region"] = {
                "x": round(self.input_x_ratio, 6),
                "y": round(self.input_y_ratio, 6) if self.input_y_ratio is not None else None,
                "width": round(self.input_width_ratio, 6) if self.input_width_ratio is not None else None,
                "height": round(self.input_height_ratio, 6) if self.input_height_ratio is not None else None,
            }
        if self.left is not None or self.top is not None or self.right is not None or self.bottom is not None:
            out["left"] = self.left
            out["top"] = self.top
            out["right"] = self.right
            out["bottom"] = self.bottom
            out["dialog_position"] = self.dialog_position
        return out


def _resolve_ide_key(ide_key: str) -> Tuple[str, Dict[str, float]]:
    """把可能的别名映射到 IDE_HEURISTIC 的实际 key。"""
    if not ide_key:
        return "", {}
    candidates = [ide_key]
    if ide_key.endswith("_ide"):
        candidates.append(ide_key[:-4])
    if ide_key == "codex":
        candidates.append("oc")
    for name in candidates:
        if name in IDE_HEURISTIC:
            return name, IDE_HEURISTIC[name]
    return ide_key, {}


def _image_dimensions(img) -> Tuple[int, int]:
    if img is None:
        return 0, 0
    try:
        return int(img.width), int(img.height)
    except Exception:
        return 0, 0


def _classify_dialog_position(left_ratio: float, right_ratio: float) -> str:
    """根据两侧余量推断对话框在窗口中的位置：left/center/right。"""
    span = max(0.0, right_ratio - left_ratio)
    if span <= 0.0:
        return "center"
    center = (left_ratio + right_ratio) / 2.0
    if center < 0.4:
        return "left"
    if center > 0.6:
        return "right"
    return "center"


# ---------------------------------------------------------------------------
# 对话面板自动识别
# ---------------------------------------------------------------------------


def auto_detect_dialog_crop(img, ide_key: str) -> CalibrationSuggestion:
    """从窗口截图检测对话面板的 left/top/right/bottom 边距。

    返回 CalibrationSuggestion，crop 字段可能有值，input 字段为 None。
    置信度 >=0.7 视为高置信度（视觉检测成功）；0.4~0.7 为启发式兜底；
    <0.4 视为失败。
    """
    width, height = _image_dimensions(img)
    if width <= 0 or height <= 0:
        return CalibrationSuggestion(
            source="none",
            notes=["图像尺寸无效"],
            confidence=0.0,
            safe_mode=False,
        )

    notes: List[str] = []
    actual_key, heuristic = _resolve_ide_key(ide_key)

    # 1. 视觉检测路径
    if find_dialog_bounds is not None:
        try:
            bounds = find_dialog_bounds(img, actual_key or ide_key)
        except Exception as exc:
            notes.append(f"视觉检测异常: {exc}")
            bounds = None
        if bounds is not None:
            l, t, r, b = bounds
            left = max(0, int(l))
            top = max(0, int(t))
            right = max(0, int(width - r))
            bottom = max(0, int(height - b))
            if left + right < width and top + bottom < height:
                dialog_pos = _classify_dialog_position(l / width, r / width)
                # 视觉检测成功：宽度占比合理即高置信度
                span = (r - l) / max(1, width)
                aspect = max(0.4, min(1.6, (height - t - b) / max(1.0, (r - l) or 1)))
                confidence = 0.55 + 0.25 * min(1.0, span) + 0.15 * min(1.0, aspect / 1.4)
                confidence = max(0.0, min(0.95, confidence))
                return CalibrationSuggestion(
                    left=left,
                    top=top,
                    right=right,
                    bottom=bottom,
                    dialog_position=dialog_pos,
                    confidence=confidence,
                    source="visual",
                    notes=notes + [f"基于 {actual_key or ide_key} 视觉检测"],
                    safe_mode=True,
                )

    # 2. 启发式兜底
    if heuristic:
        left_ratio = float(heuristic.get("left_ratio", 0.0))
        right_ratio = float(heuristic.get("right_ratio", 1.0))
        if 0.0 <= left_ratio < right_ratio <= 1.0:
            left = int(width * left_ratio)
            right = int(width * (1.0 - right_ratio))
            top = int(height * 0.08)
            bottom = int(height * 0.12)
            dialog_pos = _classify_dialog_position(left_ratio, right_ratio)
            confidence = 0.5  # 启发式仅能给出大致位置
            return CalibrationSuggestion(
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                dialog_position=dialog_pos,
                confidence=confidence,
                source="heuristic",
                notes=notes + [f"基于 {actual_key} 内置比例"],
                safe_mode=False,  # 启发式必须用户确认
            )

    # 3. 完全没有线索
    return CalibrationSuggestion(
        source="none",
        notes=notes + ["未找到适用的启发式/视觉检测，请手动框选"],
        confidence=0.0,
        safe_mode=False,
    )


# ---------------------------------------------------------------------------
# 输入框自动识别
# ---------------------------------------------------------------------------


def auto_detect_input_box(img, ide_key: str) -> CalibrationSuggestion:
    """从窗口截图检测输入框中心，返回 0..1 比例。

    置信度分级与对话检测一致。该函数永远不修改任何持久化配置。
    """
    width, height = _image_dimensions(img)
    if width <= 0 or height <= 0:
        return CalibrationSuggestion(
            source="none",
            notes=["图像尺寸无效"],
            confidence=0.0,
            safe_mode=False,
        )

    notes: List[str] = []
    actual_key, heuristic = _resolve_ide_key(ide_key)

    # 1. 高精度矩形视觉检测路径 — 优先获取真实输入框 (left, top, right, bottom)
    if detect_input_box_rect is not None:
        try:
            rect = detect_input_box_rect(img, actual_key or ide_key)
        except Exception as exc:
            notes.append(f"输入框矩形检测失败: {exc}")
            rect = None
        if rect is not None:
            in_l, in_t, in_r, in_b = rect
            if in_r > in_l and in_b > in_t:
                x_ratio = max(0.0, min(0.99, in_l / max(1, width)))
                y_ratio = max(0.0, min(0.99, in_t / max(1, height)))
                w_ratio = max(0.01, min(1.0 - x_ratio, (in_r - in_l) / max(1, width)))
                h_ratio = max(0.01, min(1.0 - y_ratio, (in_b - in_t) / max(1, height)))
                return CalibrationSuggestion(
                    input_x_ratio=x_ratio,
                    input_y_ratio=y_ratio,
                    input_width_ratio=w_ratio,
                    input_height_ratio=h_ratio,
                    confidence=0.85,
                    source="visual",
                    notes=notes + [f"基于 {actual_key or ide_key} 输入框矩形检测"],
                    safe_mode=True,
                )

    # 2. 兼容视觉检测路径 — 复用 dialog_detector 的行方差检测
    detected_y: Optional[int] = None
    row_var = None
    if _detect_input_box is not None:
        try:
            import numpy as np
            arr = np.array(img.convert("RGB"), dtype=np.float32)
            detected_y = _detect_input_box(arr)
            row_var = arr.mean(axis=2).std(axis=1) if arr.size else None
        except Exception as exc:
            notes.append(f"输入框视觉检测失败: {exc}")
            detected_y = None

    if detected_y is not None and width > 0:
        # 通过行宽缩放回原图坐标系
        try:
            scale = min(400.0 / max(1, width), 1.0)
            full_y = int(detected_y / scale)
        except Exception:
            full_y = detected_y
        # 输入框高度估算：原图高度的 5%
        box_height = max(8, int(height * 0.05))
        box_width = max(8, int(width * 0.3))
        x_center = max(0.0, min(1.0, 0.5))
        y_center = max(0.0, min(1.0, (full_y + box_height / 2.0) / max(1, height)))
        width_ratio = min(0.5, box_width / max(1, width))
        height_ratio = min(0.2, box_height / max(1, height))
        confidence = _score_input_box(row_var, detected_y, height) if row_var is not None else 0.6
        return CalibrationSuggestion(
            # input_region 使用左上角 + 宽高；派发时会再取区域中心。
            input_x_ratio=max(0.0, x_center - width_ratio / 2.0),
            input_y_ratio=max(0.0, y_center - height_ratio / 2.0),
            input_width_ratio=width_ratio,
            input_height_ratio=height_ratio,
            confidence=confidence,
            source="visual",
            notes=notes + [f"基于 {actual_key or ide_key} 视觉检测"],
            safe_mode=False if confidence < MEDIUM_CONFIDENCE else True,
        )

    # 2. 启发式兜底（仅基于 dialog_position 推断 X，Y 固定偏底）
    if heuristic:
        left_ratio = float(heuristic.get("left_ratio", 0.0))
        right_ratio = float(heuristic.get("right_ratio", 1.0))
        if 0.0 <= left_ratio < right_ratio <= 1.0:
            x_center = (left_ratio + right_ratio) / 2.0
            y_center = 0.88
            width_ratio = min(0.5, (right_ratio - left_ratio) / 2.0)
            height_ratio = 0.05
            return CalibrationSuggestion(
                input_x_ratio=max(0.0, x_center - width_ratio / 2.0),
                input_y_ratio=max(0.0, y_center - height_ratio / 2.0),
                input_width_ratio=width_ratio,
                input_height_ratio=height_ratio,
                confidence=0.4,
                source="heuristic",
                notes=notes + [f"基于 {actual_key} 内置比例（X 推断，Y 取默认底部）"],
                safe_mode=False,  # 启发式必须用户确认
            )

    return CalibrationSuggestion(
        source="none",
        notes=notes + ["未识别到输入框，请手动点击"],
        confidence=0.0,
        safe_mode=False,
    )


# ---------------------------------------------------------------------------
# 顶层入口
# ---------------------------------------------------------------------------


def _score_input_box(row_var, detected_y: int, height: int) -> float:
    """根据方差谱给输入框定位打分，反映识别独特性。"""
    if detected_y is None or height <= 0:
        return 0.0
    if row_var is None:
        return 0.6
    try:
        import numpy as np
        above = max(0, int(detected_y) - 5)
        below = min(len(row_var), int(detected_y) + 5)
        if above >= below:
            return 0.55
        above_var = float(np.mean(row_var[above:int(detected_y)])) if above < detected_y else 0.0
        below_var = float(np.mean(row_var[int(detected_y):below]))
        if below_var <= 0:
            return 0.5
        ratio = max(0.0, min(1.0, below_var / (above_var + 1.0)))
        return max(0.0, min(0.95, 0.55 + 0.35 * ratio))
    except Exception:
        return 0.6


def suggest_calibration(img, ide_key: str) -> Dict[str, Any]:
    """为 IDE 校准流程生成 crop + input 候选。

    返回 dict，可直接 `jsonify`。所有结果都不写入磁盘。
    """
    dialog = auto_detect_dialog_crop(img, ide_key)
    input_box = auto_detect_input_box(img, ide_key)
    return {
        "ok": True,
        "ide_key": ide_key,
        "dialog": dialog.to_dict(),
        "input_box": input_box.to_dict(),
    }


def confidence_label(value: float) -> str:
    """与前端 badge 颜色对应：>=0.7 高，0.4~0.7 中，<0.4 低。"""
    if math.isnan(value):
        return "unknown"
    if value >= HIGH_CONFIDENCE:
        return "high"
    if value >= MEDIUM_CONFIDENCE:
        return "medium"
    return "low"
