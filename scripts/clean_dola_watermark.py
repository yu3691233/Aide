#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dola AI 视频右下角水印专用消除工具
- 100% 保持原始视频画面尺寸与分辨率（不裁剪构图）
- 自动检测并计算右下角固定的 "Dola AI" 水印坐标
- 支持 FFmpeg 原生 delogo 极速修复（推荐，1-2秒完成）与 OpenCV 精细掩码 Inpainting 修复
"""

import os
import sys
import argparse
import subprocess
import cv2
import numpy as np

def calculate_dola_watermark_box(width: int, height: int):
    """
    自适应计算 Dola AI 在不同分辨率下的右下角水印坐标 (x, y, w, h)
    基准 (720x1280): x=470, y=1180, w=210, h=70
    - 水印距右边缘约 40px，距下边缘约 30px
    """
    scale = width / 720.0 if width <= height else height / 720.0
    scale = max(0.5, min(3.0, scale))

    w = int(round(210 * scale))
    h = int(round(70 * scale))
    margin_right = int(round(40 * scale))
    margin_bottom = int(round(30 * scale))

    x = max(0, width - w - margin_right)
    y = max(0, height - h - margin_bottom)

    # 确保偶数对齐
    x = x - (x % 2)
    y = y - (y % 2)
    w = w + (w % 2)
    h = h + (h % 2)

    return x, y, w, h

def remove_watermark_delogo(input_path: str, output_path: str) -> bool:
    """使用 FFmpeg 原生 delogo 滤镜极速消除右下角水印（100% 保留画幅，不损失画面）"""
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        print(f"[Error] 无法打开视频文件: {input_path}")
        return False

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()

    x, y, w, h = calculate_dola_watermark_box(width, height)
    print(f"[Dola-Delogo] 视频分辨率: {width}x{height}, 标定水印区域: x={x}, y={y}, w={w}, h={h}")

    delogo_filter = f"delogo=x={x}:y={y}:w={w}:h={h}:show=0"

    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-vf", delogo_filter,
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-c:a", "copy",
        output_path
    ]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        print(f"[Dola-Delogo] 处理完成，已输出无水印视频: {output_path}")
        return True
    except subprocess.CalledProcessError as e:
        print(f"[Error] FFmpeg delogo 失败: {e.stderr}")
        return False

def remove_watermark_inpaint(input_path: str, output_path: str) -> bool:
    """使用 OpenCV Telea 算法精细识别高亮笔画并修复（更适合复杂纹理）"""
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        print(f"[Error] 无法打开视频文件: {input_path}")
        return False

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    x, y, w, h = calculate_dola_watermark_box(width, height)
    print(f"[Dola-Inpaint] 分辨率: {width}x{height}, 帧数: {total_frames}, 水印坐标: ({x}, {y}, {w}, {h})")

    temp_no_audio = output_path + ".temp.mp4"
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    out = cv2.VideoWriter(temp_no_audio, fourcc, fps, (width, height))

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        roi = frame[y:y+h, x:x+w]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        _, mask = cv2.threshold(gray, 170, 255, cv2.THRESH_BINARY)
        dilated = cv2.dilate(mask, kernel, iterations=1)
        inpainted_roi = cv2.inpaint(roi, dilated, 3, cv2.INPAINT_TELEA)

        frame[y:y+h, x:x+w] = inpainted_roi
        out.write(frame)

    cap.release()
    out.release()

    # 封装音频回原视频
    cmd = [
        "ffmpeg", "-y",
        "-i", temp_no_audio,
        "-i", input_path,
        "-map", "0:v:0",
        "-map", "1:a:0?",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-c:a", "copy",
        output_path
    ]
    try:
        subprocess.run(cmd, capture_output=True, check=True)
        if os.path.exists(temp_no_audio):
            os.remove(temp_no_audio)
        print(f"[Dola-Inpaint] 处理完成: {output_path}")
        return True
    except Exception as e:
        print(f"[Warn] 合并音频异常，保留纯净视频: {e}")
        if os.path.exists(temp_no_audio):
            if os.path.exists(output_path): os.remove(output_path)
            os.rename(temp_no_audio, output_path)
        return True

def main():
    parser = argparse.ArgumentParser(description="Dola AI 视频右下角水印消除工具")
    parser.add_argument("input", help="输入视频文件路径")
    parser.add_argument("output", nargs="?", default="", help="输出视频文件路径（默认在原名后加 _clean）")
    parser.add_argument("--method", choices=["delogo", "inpaint"], default="delogo", help="去水印算法: delogo (默认极速) 或 inpaint (精细笔画)")

    args = parser.parse_args()

    input_path = os.path.abspath(args.input)
    if not os.path.exists(input_path):
        print(f"[Error] 文件不存在: {input_path}")
        sys.exit(1)

    if not args.output:
        base, ext = os.path.splitext(input_path)
        output_path = f"{base}_clean{ext}"
    else:
        output_path = os.path.abspath(args.output)

    if args.method == "inpaint":
        success = remove_watermark_inpaint(input_path, output_path)
    else:
        success = remove_watermark_delogo(input_path, output_path)

    sys.exit(0 if success else 1)

if __name__ == "__main__":
    main()
