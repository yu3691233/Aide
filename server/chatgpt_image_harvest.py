# -*- coding: utf-8 -*-
PNG_MAGIC = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
IEND_MAGIC = bytes([0x49, 0x45, 0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82])

def find_image_in_binary(data: bytes) -> bytes:
    start = data.find(PNG_MAGIC)
    if start == -1:
        return b""
    end = data.find(IEND_MAGIC, start)
    if end == -1:
        return b""
    return data[start : end + len(IEND_MAGIC)]

import os, sys, time, shutil, subprocess, json
from pathlib import Path
import pyautogui
import pygetwindow as gw
from paths import STATE_DIR

CACHE_DIRS = [
    Path(os.path.expandvars(r'%LOCALAPPDATA%\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Roaming\Codex\web\Codex\Default\Cache\Cache_Data')),
    Path(os.path.expandvars(r'%LOCALAPPDATA%\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Roaming\Codex\web\Codex\Default\Partitions\codex-browser-app\Cache\Cache_Data')),
    Path(os.path.expandvars(r'%LOCALAPPDATA%\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Roaming\Codex\Cache\Cache_Data')),
]
# 状态文件跟随运行时数据目录，不能写死开发机的绝对路径。
STATE_FILE = STATE_DIR / 'chatgpt_session_binding.json'

def get_bound_session():
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f).get('thread_id')
        except Exception: pass
    return None

def save_bound_session(thread_id, topic=''):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump({'thread_id': thread_id, 'topic': topic, 'updated_at': time.strftime('%Y-%m-%d %H:%M:%S')}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f'[WARN] 保存绑定会话失败: {e}')

def clear_bound_session():
    if STATE_FILE.exists():
        try: STATE_FILE.unlink()
        except Exception: pass

def set_image_to_clipboard(image_path):
    if os.name != 'nt': return False
    try:
        from dispatch_utils import set_image_to_clipboard as ps_set_img
        return ps_set_img(image_path)
    except Exception as e:
        print(f'[ERROR] set_image_to_clipboard failed: {e}', flush=True)
        return False

def dispatch_i2i_to_chatgpt(
    prompt,
    image_path=None,
    image_paths=None,
    upload_wait_sec=4.0,
    force_new_chat=True,
    auto_switch_back=False,
):
    """极速派发生图任务（优化等待时延）"""
    from inject_to_ide import resolve_target_window, activate_window, robust_copy, _send_key_combination
    win = resolve_target_window('codex')
    if not win: return False, 'Target window not found'
    if not activate_window(win): return False, 'Activate window failed'
    time.sleep(0.2)
    
    VK_MENU, VK_1, VK_CONTROL, VK_V, VK_RETURN = 0x12, 0x31, 0x11, 0x56, 0x0D
    
    if force_new_chat:
        print('[SESSION] 触发双击 Alt+1：首次切入 ChatGPT 模式，再次新建专属生图会话...')
        _send_key_combination(VK_MENU, VK_1)
        time.sleep(0.35)
        _send_key_combination(VK_MENU, VK_1)
        time.sleep(0.5)
    else:
        left, top, width, height = win.left, win.top, win.width, win.height
        click_x = left + int(width * 0.5)
        click_y = top + height - 80
        print(f'[FOCUS] 聚焦输入框: ({click_x}, {click_y})')
        pyautogui.click(click_x, click_y)
        time.sleep(0.2)
    
    all_images = []
    if image_paths and isinstance(image_paths, list):
        all_images.extend([p for p in image_paths if p and os.path.exists(p)])
        if len(all_images) != len([p for p in image_paths if p]):
            return False, '至少一张参考图不存在，已阻止只发送提示词'
    elif image_path and os.path.exists(image_path):
        all_images.append(image_path)
    elif image_path:
        return False, '参考图不存在，已阻止只发送提示词'
        
    if all_images:
        for idx, img_p in enumerate(all_images):
            print(f'[INFO] 注入参考图 ({idx+1}/{len(all_images)}): {img_p}')
            if not set_image_to_clipboard(img_p):
                return False, f'第 {idx + 1} 张参考图写入剪贴板失败，已阻止发送'
            time.sleep(0.2)
            _send_key_combination(VK_CONTROL, VK_V)
            wait_t = 2.0 if idx < len(all_images) - 1 else upload_wait_sec
            time.sleep(wait_t)
                
    print('[INFO] 粘贴提示词...')
    if not robust_copy(prompt):
        return False, '提示词写入剪贴板失败，已阻止发送'
    time.sleep(0.2)
    _send_key_combination(VK_CONTROL, VK_V)
    time.sleep(0.3)
        
    print('[INFO] 发送 Enter 提交任务...')
    _send_key_combination(VK_RETURN)
    time.sleep(1.0)
    return True, '任务已成功派发'

def get_candidate_images_since(since_ts: float):
    cands = []
    for d in CACHE_DIRS:
        if d.exists():
            for p in d.glob('f_*'):
                try:
                    sz = p.stat().st_size
                    if sz > 100000:
                        m = p.stat().st_mtime
                        if m >= since_ts:
                            cands.append((m, sz, str(p)))
                except Exception: continue
    cands.sort(key=lambda x: (x[0], x[2]))
    return cands

def harvest_image(output_path: str, since_ts: float, timeout_sec: int = 60, poll_interval: float = 0.8) -> bool:
    """高频轮询缓存，仅在 PNG 的 IEND 已完整落盘后提取。"""
    out_file = Path(output_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout_sec
    
    print(f'[HARVEST] 实时监听生成落盘 (高频轮询 {poll_interval}s)...')
    while time.time() < deadline:
        candidates = get_candidate_images_since(since_ts)
        if candidates:
            _, size, path_str = candidates[-1]
            try:
                png_payload = find_image_in_binary(Path(path_str).read_bytes())
                if len(png_payload) > 50000:
                    out_file.write_bytes(png_payload)
                    print(f'[HARVEST] 瞬间捕获原图: {path_str} ({size} bytes) -> {out_file}')
                    return True
            except Exception: pass
        time.sleep(poll_interval)
        
    print('[HARVEST] 超时未检测到新图落盘')
    return False

def harvest_batch_images(output_dir: str, file_prefix: str = "shot_", expected_count: int = 1, since_ts: float = 0, timeout_sec: int = 90, poll_interval: float = 0.8) -> list:
    """多图实时监听：达到 expected_count 张数立即完成并返回，无任何死等"""
    out_dir_path = Path(output_dir).resolve()
    out_dir_path.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout_sec
    
    print(f'[HARVEST_BATCH] 实时批量监听 (期望 {expected_count} 张, 轮询 {poll_interval}s)...')
    while time.time() < deadline:
        candidates = get_candidate_images_since(since_ts)
        complete_candidates = []
        for candidate in candidates:
            try:
                png_payload = find_image_in_binary(Path(candidate[2]).read_bytes())
                if len(png_payload) > 50000:
                    complete_candidates.append((candidate, png_payload))
            except Exception:
                continue
        if len(complete_candidates) >= expected_count:
            print(f'[HARVEST_BATCH] 检测到全部 {len(complete_candidates)} 张完整新图，立即提取落盘...')
            saved_paths = []
            for idx, ((_, size, path_str), png_payload) in enumerate(complete_candidates[:expected_count]):
                shot_num = f'{idx+1:02d}'
                target_file = out_dir_path / f'{file_prefix}{shot_num}.png'
                try:
                    target_file.write_bytes(png_payload)
                    saved_paths.append(str(target_file))
                except Exception as e:
                    print(f'  [Error] 复制失败: {e}')
            if len(saved_paths) == expected_count:
                return saved_paths
        time.sleep(poll_interval)
        
    candidates = get_candidate_images_since(since_ts)
    saved_paths = []
    if candidates:
        for _, size, path_str in candidates:
            try:
                png_payload = find_image_in_binary(Path(path_str).read_bytes())
            except Exception:
                continue
            if len(png_payload) <= 50000:
                continue
            idx = len(saved_paths)
            shot_num = f'{idx+1:02d}'
            target_file = out_dir_path / f'{file_prefix}{shot_num}.png'
            target_file.write_bytes(png_payload)
            saved_paths.append(str(target_file))
    return saved_paths
