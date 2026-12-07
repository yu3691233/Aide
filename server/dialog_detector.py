"""
dialog_detector.py — 通用 IDE 对话面板区域检测引擎

双策略：
  1. 从底部输入框反推（适用于 PrintWindow 捕获的干净窗口截图）
  2. IDE 内置比例启发式（兜底，适用于全屏截图/PrintWindow 不可用时）

对 Electron 应用（Trae / Cursor / VS Code），PrintWindow 通常不可用，
会用 IDE 配置文件中的固定比例裁切 + 列扫描微调。
"""
import numpy as np
from PIL import Image

_INPUT_BOX_VAR_THRESHOLD = 8
_COLUMN_SHIFT_THRESHOLD = 12
_TOP_TRIM_RATIO = 0.08
_BOTTOM_EDGE_MARGIN = 3
_HIGH_RES_DETECT_WIDTH = 1200

# 各 IDE 聊天面板在窗口中的近似比例（左、右百分比）
# 当自动检测失败时用此兜底
IDE_HEURISTIC = {
    "trae": {"left_ratio": 0.38, "right_ratio": 0.58},
    "trae_cn": {"left_ratio": 0.25, "right_ratio": 0.65},
    "antigravity_ide": {"left_ratio": 0.68, "right_ratio": 0.95},
    "antigravity_ide2": {"left_ratio": 0.20, "right_ratio": 0.60},
    "oc": {"left_ratio": 0.15, "right_ratio": 0.65},
    "mimo": {"left_ratio": 0.15, "right_ratio": 0.85},
}


def _find_contiguous_runs(mask_1d, min_len):
    """在布尔一维数组中找出所有长度 >= min_len 的连续 True 区间 [start, end)。"""
    runs = []
    n = len(mask_1d)
    i = 0
    while i < n:
        if mask_1d[i]:
            j = i + 1
            while j < n and mask_1d[j]:
                j += 1
            if j - i >= min_len:
                runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


def _refine_box_horizontal_span(roi_gray, top_y, bot_y, seed_l, seed_r):
    """在候选水平边界 [top_y, bot_y] 内微调输入框左右边界。"""
    h, w = roi_gray.shape
    inner_t = min(bot_y, top_y + max(2, (bot_y - top_y) // 6))
    inner_b = max(inner_t + 1, bot_y - max(2, (bot_y - top_y) // 6))
    band = roi_gray[inner_t:inner_b, :]
    if band.size == 0:
        return seed_l, seed_r

    col_med = np.median(band, axis=0)
    span_w = max(1, seed_r - seed_l)
    inner_sample_l = seed_l + span_w // 5
    inner_sample_r = seed_r - span_w // 5
    if inner_sample_r <= inner_sample_l:
        return seed_l, seed_r

    box_bg = float(np.median(col_med[inner_sample_l:inner_sample_r]))
    # 向左、向右寻找与箱体内部背景色差明显或存在垂直边框的位置
    search_pad = max(16, int(w * 0.04))
    left_bound = max(0, seed_l - search_pad)
    right_bound = min(w, seed_r + search_pad)

    # 先找局部列梯度峰值
    col_diff = np.abs(np.diff(col_med))
    refined_l = seed_l
    for x in range(min(w - 2, seed_l + search_pad // 2), max(1, left_bound), -1):
        if col_diff[x - 1] >= 4.0 or abs(float(col_med[x - 1]) - box_bg) >= 6.0:
            # 确认外侧背景与内部背景确实不同，或此处就是边框
            refined_l = x
            break

    refined_r = seed_r
    for x in range(max(1, seed_r - search_pad // 2), min(w - 1, right_bound)):
        if col_diff[x - 1] >= 4.0 or abs(float(col_med[x]) - box_bg) >= 6.0:
            refined_r = x
            break

    if refined_r - refined_l < max(40, int(w * 0.10)):
        return seed_l, seed_r
    return refined_l, refined_r


def detect_input_box_rect(img, ide_key=""):
    """在窗口下半部分高精度定位对话输入框矩形框。

    返回原图坐标系下的 (in_left, in_top, in_right, in_bottom) 或 None。
    不依赖外部模型，对深色/浅色主题、左右/居中布局均适用。
    """
    if img is None or img.width <= 0 or img.height <= 0:
        return None
    w, h = img.width, img.height
    if w < 120 or h < 120:
        return None

    scale = min(_HIGH_RES_DETECT_WIDTH / max(w, 1), 1.0)
    sw = max(1, int(round(w * scale)))
    sh = max(1, int(round(h * scale)))
    small = img.resize((sw, sh), Image.LANCZOS) if scale < 1.0 else img
    arr = np.array(small.convert("RGB"), dtype=np.float32)
    gray = arr.mean(axis=2)

    roi_y0 = int(sh * 0.50)
    roi_y1 = max(roi_y0 + 20, int(sh * 0.99))
    roi = gray[roi_y0:roi_y1, :]
    rh, rw = roi.shape
    if rh < 24 or rw < 80:
        return None

    # 垂直方向相邻行差，用于发现输入框上下边线
    v_grad = np.abs(np.diff(roi, axis=0))
    min_box_w = max(60, int(rw * 0.12))
    max_box_w = int(rw * 0.92)
    min_box_h = max(24, int(sh * 0.03))
    max_box_h = max(min_box_h + 10, int(sh * 0.28))

    # 收集所有强水平线段 (y, x_start, x_end, strength)
    edge_thresh = max(3.5, float(np.percentile(v_grad, 88)) * 0.55)
    horiz_segments = []
    for y in range(1, rh - 1):
        row = v_grad[y]
        runs = _find_contiguous_runs(row >= edge_thresh, min_box_w)
        for xs, xe in runs:
            span = xe - xs
            if min_box_w <= span <= max_box_w:
                strength = float(np.mean(row[xs:xe]))
                horiz_segments.append((y, xs, xe, strength))

    if not horiz_segments:
        return None

    # 按 y 聚类合并相邻 2px 的同位置边线
    best_score = -1.0
    best_rect = None

    for idx_t, (ty, t_xs, t_xe, t_str) in enumerate(horiz_segments):
        for by, b_xs, b_xe, b_str in horiz_segments[idx_t + 1:]:
            bh = by - ty
            if bh < min_box_h:
                continue
            if bh > max_box_h:
                break

            # 顶边和底边的水平重叠度需足够高
            inter_l = max(t_xs, b_xs)
            inter_r = min(t_xe, b_xe)
            union_w = max(t_xe, b_xe) - min(t_xs, b_xs)
            if union_w <= 0 or (inter_r - inter_l) / union_w < 0.65:
                continue

            in_l, in_r = _refine_box_horizontal_span(roi, ty, by, inter_l, inter_r)
            bw = in_r - in_l
            if bw < min_box_w or bw > max_box_w:
                continue

            # 排除最底部贴边状态栏 (高度过小且紧贴窗口最底)
            abs_by = roi_y0 + by
            if abs_by > int(sh * 0.975) and bh < int(sh * 0.045):
                continue

            # 1. 内部均匀性评分：取中间区域行像素，输入框内部大多数像素很均匀
            inner_patch = roi[ty + 2:by - 1, in_l + 4:in_r - 4]
            if inner_patch.size == 0:
                continue
            inner_med = float(np.median(inner_patch))
            uniform_ratio = float(np.mean(np.abs(inner_patch - inner_med) <= 10.0))

            # 2. 外侧背景对比度：输入框上下紧邻区域通常与框内存在明显色差或边框
            outer_top = roi[max(0, ty - 6):max(1, ty - 1), in_l + 4:in_r - 4]
            outer_diff = abs(float(np.median(outer_top)) - inner_med) if outer_top.size else 0.0
            contrast_score = min(1.0, (t_str + b_str) / 24.0 + outer_diff / 30.0)

            # 3. 位置评分：对话输入框一般位于窗口底部 65%~96% 区间
            center_y_ratio = (roi_y0 + (ty + by) * 0.5) / sh
            pos_score = 1.0 - min(1.0, abs(center_y_ratio - 0.86) / 0.35)

            # 4. 上方对话区留白评分：输入框正上方 [0.25sh, roi_y0 + ty] 应有较高纯色背景比例
            above_y0 = int(sh * 0.25)
            above_y1 = max(above_y0 + 10, roi_y0 + ty - 4)
            above_patch = gray[above_y0:above_y1, in_l:in_r]
            if above_patch.size > 0:
                above_med = float(np.median(above_patch))
                above_blank = float(np.mean(np.abs(above_patch - above_med) <= 12.0))
            else:
                above_blank = 0.5

            # 5. 宽高合理性：理想宽度 18%~70% 窗口宽，高度 4%~16% 窗口高
            w_ratio = bw / rw
            h_ratio = bh / sh
            geom_score = 1.0 if (0.16 <= w_ratio <= 0.78 and 0.04 <= h_ratio <= 0.20) else 0.7

            score = (
                0.30 * uniform_ratio
                + 0.25 * contrast_score
                + 0.20 * pos_score
                + 0.15 * above_blank
                + 0.10 * geom_score
            )

            if score > best_score:
                best_score = score
                best_rect = (in_l, roi_y0 + ty, in_r, roi_y0 + by)

    if best_rect is None or best_score < 0.42:
        return None

    inv = 1.0 / scale
    l, t, r, b = best_rect
    return (
        max(0, min(w - 2, int(round(l * inv)))),
        max(0, min(h - 2, int(round(t * inv)))),
        max(1, min(w, int(round(r * inv)))),
        max(1, min(h, int(round(b * inv)))),
    )


def _find_vertical_splitter(gray, search_l, search_r, y0, y1, from_right=False):
    """在 [search_l, search_r) 内寻找贯穿 [y0, y1) 的垂直面板分割线。"""
    if search_r - search_l < 3 or y1 - y0 < 20:
        return None
    strip = gray[y0:y1, search_l:search_r]
    # 计算相邻列差值在垂直方向上有明显跳变的行占比
    col_diff = np.abs(np.diff(strip, axis=1))
    strong_ratio = np.mean(col_diff >= 6.0, axis=0)
    col_mean_diff = np.abs(np.diff(np.mean(strip, axis=0)))
    indices = range(len(strong_ratio) - 1, -1, -1) if from_right else range(len(strong_ratio))
    for i in indices:
        if strong_ratio[i] >= 0.45 or col_mean_diff[i] >= 8.0:
            return search_l + i
    return None


def detect_dialog_horizontal_bounds(img, ide_key=""):
    """以输入框为基准确定对话区左右边界，返回 (panel_left, panel_right, input_rect) 或 None。"""
    rect = detect_input_box_rect(img, ide_key)
    if rect is None:
        return None

    w, h = img.width, img.height
    in_left, in_top, in_right, in_bottom = rect
    box_w = max(1, in_right - in_left)

    gray = np.array(img.convert("RGB"), dtype=np.float32).mean(axis=2)
    scan_y0 = int(h * 0.20)
    scan_y1 = max(scan_y0 + 30, in_top - 6)
    search_margin = max(24, int(w * 0.08))

    # 1. 找左侧面板边界
    if in_left <= max(16, int(w * 0.04)):
        panel_left = 0
    else:
        sl = _find_vertical_splitter(
            gray, max(0, in_left - search_margin), in_left, scan_y0, scan_y1, from_right=True
        )
        if sl is not None:
            panel_left = min(in_left, sl + 2)
        else:
            panel_left = max(0, in_left - max(12, int(box_w * 0.035)))

    # 2. 找右侧面板边界
    if w - in_right <= max(16, int(w * 0.04)):
        panel_right = w
    else:
        sr = _find_vertical_splitter(
            gray, in_right, min(w, in_right + search_margin), scan_y0, scan_y1, from_right=False
        )
        if sr is not None:
            panel_right = max(in_right, sr - 1)
        else:
            panel_right = min(w, in_right + max(12, int(box_w * 0.035)))

    if panel_right - panel_left < max(80, int(w * 0.10)):
        return None

    return (panel_left, panel_right, rect)


def _detect_input_box(arr):
    """从底部向上扫描，找输入框顶部（低方差→高方差的跳变点）"""
    h = arr.shape[0]
    if h < 50:
        return None
    gray = arr.mean(axis=2)
    row_var = gray.std(axis=1)
    scan_bottom = min(h - _BOTTOM_EDGE_MARGIN, h - 1)
    scan_top = int(h * 0.5)
    for y in range(scan_bottom, scan_top, -1):
        if y - 1 < 0 or y >= len(row_var):
            continue
        v_cur, v_prev = float(row_var[y]), float(row_var[y - 1])
        if abs(v_cur - v_prev) > _INPUT_BOX_VAR_THRESHOLD:
            if float(np.mean(row_var[max(0, y):min(h, y + int(h * 0.03))])) < 12:
                return y - 1
    return None


def _detect_panel_edges(arr, input_box_y):
    """在输入框区域扫描列，找左右面板边界"""
    h, w = arr.shape[:2]
    scan_top = max(0, input_box_y - 5)
    scan_bot = min(h, input_box_y + int(h * 0.04))
    region = arr[scan_top:scan_bot, :, :]
    if region.size == 0:
        return None, None
    gray = region.mean(axis=2)
    col_mean = gray.mean(axis=0)
    if len(col_mean) < 3:
        return None, None
    # 从右向左找最左侧的分隔线
    left_edge = None
    for x in range(len(col_mean) - 2, 1, -1):
        if abs(float(col_mean[x]) - float(col_mean[x - 1])) > _COLUMN_SHIFT_THRESHOLD:
            left_edge = x
            break
    if left_edge is None:
        return None, None
    # 向左继续找第二个边界（居中面板场景）
    right_edge = w
    for x in range(left_edge - 1, 1, -1):
        if abs(float(col_mean[x]) - float(col_mean[x - 1])) > _COLUMN_SHIFT_THRESHOLD:
            if abs(x - left_edge) > max(int(w * 0.05), 20):
                right_edge = left_edge
                left_edge = x
                break
    return left_edge, right_edge


def find_dialog_bounds(img, ide_key="trae"):
    """
    检测 IDE 对话面板边界（以输入框为基准定左右宽度）。

    返回 (left, top, right, bottom) 或 None。
    """
    if img is None or img.width <= 0 or img.height <= 0:
        return None
    w, h = img.width, img.height

    # 优先：高分辨率输入框矩形 + 分割线吸附定位左右边界
    horiz = detect_dialog_horizontal_bounds(img, ide_key)
    if horiz is not None:
        left, right, _rect = horiz
        top = int(h * _TOP_TRIM_RATIO)
        bottom = h
        if right - left >= 100 and bottom - top >= 100:
            return (left, top, right, bottom)

    # 兜底：旧版 400px 快速扫描策略
    scale = min(400 / max(w, 1), 1.0)
    small = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    m = lambda x: int(x / scale)
    arr = np.array(small.convert("RGB"), dtype=np.float32)
    ib_y = _detect_input_box(arr)
    if ib_y is None or ib_y >= arr.shape[0] - 10:
        return None
    left_e, right_e = _detect_panel_edges(arr, ib_y)
    if left_e is None or right_e is None or right_e - left_e < max(int(arr.shape[1] * 0.05), 20):
        return None
    left, right = m(left_e), m(right_e)
    top = m(int(arr.shape[0] * _TOP_TRIM_RATIO))
    bottom = m(arr.shape[0])
    left = max(0, left); right = min(w, right)
    top = max(0, top); bottom = min(h, bottom)
    if right - left < 100 or bottom - top < 100:
        return None
    return (left, top, right, bottom)


def detect_and_crop(img, ide_key="trae"):
    """检测并裁切对话面板。返回裁切后的 PIL.Image 或 None。"""
    bounds = find_dialog_bounds(img, ide_key)
    if bounds is None:
        return None
    l, t, r, b = bounds
    if r <= l or b <= t:
        return None
    return img.crop((l, t, r, b))

