"""Small Chromium CDP bridge used by Web injection targets."""
from __future__ import annotations

import json
import subprocess
import time
from typing import Any, Dict, Optional

import requests

from web_platform_profiles import profile_for_url


def launch_with_cdp(target: Dict[str, Any], url: str, port: int) -> bool:
    executable = str(target.get("browser_executable") or target.get("process_name") or "chrome.exe")
    args = [executable, f"--remote-debugging-port={int(port)}", "--new-window"]
    user_data = str(target.get("browser_user_data_dir") or "").strip()
    profile = str(target.get("browser_profile_directory") or "").strip()
    if user_data:
        args.append(f"--user-data-dir={user_data}")
    if profile:
        args.append(f"--profile-directory={profile}")
    args.append(url)
    try:
        subprocess.Popen(args)
        return True
    except OSError:
        return False


def wait_for_page(port: int, url_part: str = "", timeout: float = 20.0) -> Optional[Dict[str, Any]]:
    end = time.time() + timeout
    while time.time() < end:
        try:
            pages = requests.get(f"http://127.0.0.1:{int(port)}/json", timeout=1.5).json()
            candidates = [p for p in pages if p.get("type") == "page"]
            if url_part:
                candidates = [p for p in candidates if url_part in str(p.get("url") or "")] or candidates
            if candidates:
                return candidates[0]
        except Exception:
            pass
        time.sleep(0.5)
    return None


def evaluate(page: Dict[str, Any], expression: str, timeout: float = 5.0) -> Any:
    try:
        import websocket
    except ImportError as exc:
        raise RuntimeError("CDP 需要 websocket-client 依赖") from exc
    # Chromium 132+ rejects arbitrary WebSocket Origin headers unless the
    # browser was launched with a broad remote-allow-origins flag. CDP clients
    # do not need an Origin, so omit it instead of weakening browser startup.
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=timeout, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        }}))
        while True:
            result = json.loads(ws.recv())
            if result.get("id") == 1:
                if "exceptionDetails" in result.get("result", {}):
                    raise RuntimeError(str(result["result"]["exceptionDetails"]))
                return result.get("result", {}).get("result", {}).get("value")
    finally:
        ws.close()


def navigate_to_url(port: int, url: str, timeout: float = 5.0) -> bool:
    """Navigate a page in the exact browser profile exposed by this CDP port."""
    page = wait_for_page(port, timeout=1.5)
    if not page:
        return False
    try:
        import websocket
        ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=timeout, suppress_origin=True)
        try:
            ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))
            while True:
                result = json.loads(ws.recv())
                if result.get("id") == 1:
                    return not bool(result.get("error"))
        finally:
            ws.close()
    except Exception:
        return False


def focus_prompt(port: int, url: str) -> bool:
    page = wait_for_page(port, url_part=(urlparse_host(url) or ""), timeout=1.0)
    profile = profile_for_url(url)
    if not page or not profile:
        return False
    selectors = json.dumps(list(profile.get("prompt_selectors") or []), ensure_ascii=False)
    expression = f"""(() => {{
      const selectors = {selectors};
      for (const selector of selectors) {{
        const node = document.querySelector(selector);
        if (node) {{ node.focus(); node.scrollIntoView({{block:'center'}}); return true; }}
      }}
      return false;
    }})()"""
    return evaluate(page, expression) is True


def inject_prompt(port: int, url: str, text: str) -> bool:
    page = wait_for_page(port, urlparse_host(url), timeout=3.0)
    profile = profile_for_url(url)
    if not page or not profile:
        return False
    selectors = json.dumps(list(profile.get("prompt_selectors") or []), ensure_ascii=False)
    value = json.dumps(str(text or ""), ensure_ascii=False)
    expression = f"""(() => {{
      const selectors = {selectors};
      let node = null;
      for (const selector of selectors) {{ node = document.querySelector(selector); if (node) break; }}
      if (!node) return false;
      node.focus();
      const proto = node.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
      if (setter) setter.call(node, {value}); else node.value = {value};
      node.dispatchEvent(new Event('input', {{bubbles:true}}));
      node.dispatchEvent(new Event('change', {{bubbles:true}}));
      return true;
    }})()"""
    return evaluate(page, expression) is True


def prepare_jimeng_video_dispatch(
    port: int,
    url: str,
    model_label: str,
    reference_mode: str = "text",
) -> Dict[str, Any]:
    """Select the verified Jimeng web model/mode before browser injection.

    This intentionally uses current user-facing labels supplied by Aide Video.
    It does not guess from the community CLI's stale internal aliases.
    """
    page = wait_for_page(port, urlparse_host(url), timeout=3.0)
    if not page:
        return {"ok": False, "error": "未找到即梦页面的 CDP 会话"}
    model_value = json.dumps(str(model_label or ""), ensure_ascii=False)
    mode_label = "全能参考" if reference_mode == "omni" else ("首尾帧" if reference_mode == "frame" else "")
    mode_value = json.dumps(mode_label, ensure_ascii=False)
    expression = f"""(async () => {{
      const modelLabel = {model_value};
      const modeLabel = {mode_value};
      const wait = (ms) => new Promise(resolve => setTimeout(resolve, ms));
      const visible = (node) => {{
        if (!(node instanceof HTMLElement)) return false;
        const rect = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      }};
      const exactNodes = (text) => [...document.querySelectorAll('button,[role="button"],[role="option"],div,span')]
        .filter(node => visible(node) && (node.textContent || '').trim() === text);
      const clickable = (node) => node.closest('[role="option"],button,[role="button"]') || node;
      const optionFor = (label) => exactNodes(label)
        .find(node => node.closest('[role="option"]'))?.closest('[role="option"]');
      const modelCombobox = () => [...document.querySelectorAll('[role="combobox"]')]
        .find(node => visible(node) && (node.textContent || '').includes('Seedance'));
      const modeCombobox = () => [...document.querySelectorAll('[role="combobox"]')]
        .find(node => visible(node) && ['全能参考','首尾帧','首帧','尾帧'].includes((node.textContent || '').trim()));
      const selectModel = async () => {{
        const combo = modelCombobox();
        if (!combo) return '未找到即梦模型选择器';
        if ((combo.textContent || '').trim() === modelLabel) return '';
        const open = combo.getAttribute('aria-expanded') === 'true' || String(combo.className).includes('select-open');
        if (!open) {{ combo.click(); await wait(350); }}
        const option = optionFor(modelLabel);
        if (!option) return '当前账号不可见模型: ' + modelLabel;
        option.click();
        await wait(500);
        return (modelCombobox()?.textContent || '').trim() === modelLabel ? '' : '网页未确认模型切换: ' + modelLabel;
      }};
      const selectMode = async () => {{
        if (!modeLabel) return '';
        const openModel = modelCombobox();
        if (openModel && String(openModel.className).includes('select-open')) {{ openModel.click(); await wait(200); }}
        const combo = modeCombobox();
        if (!combo) return '未找到即梦参考模式选择器';
        if ((combo.textContent || '').trim() === modeLabel) return '';
        const open = combo.getAttribute('aria-expanded') === 'true' || String(combo.className).includes('select-open');
        if (!open) {{ combo.click(); await wait(300); }}
        const option = optionFor(modeLabel);
        if (!option) return '当前模型不支持模式: ' + modeLabel;
        option.click();
        await wait(450);
        return (modeCombobox()?.textContent || '').trim() === modeLabel ? '' : '网页未确认参考模式: ' + modeLabel;
      }};
      let error = '';
      if (modeLabel === '首尾帧') {{
        error = await selectMode();
        if (!error) error = await selectModel();
      }} else {{
        error = await selectModel();
        if (!error) error = await selectMode();
      }}
      if (error) return {{ok:false,error}};
      return {{ok:true,model:modelLabel,reference_mode:modeLabel || '文本'}};
    }})()"""
    try:
        result = evaluate(page, expression, timeout=12.0)
        return result if isinstance(result, dict) else {"ok": False, "error": "即梦模型选择未返回确认结果"}
    except Exception as exc:
        return {"ok": False, "error": f"即梦模型选择失败: {exc}"}


def ensure_cdp_focus(target: Dict[str, Any], url: str) -> bool:
    port = int(target.get("cdp_port") or 9222)
    if focus_prompt(port, url):
        return True
    if not launch_with_cdp(target, url, port):
        return False
    page = wait_for_page(port, urlparse_host(url), timeout=8.0)
    if not page:
        return False
    for _ in range(3):
        if focus_prompt(port, url):
            return True
        time.sleep(0.8)
    return False


def urlparse_host(url: str) -> str:
    from urllib.parse import urlparse
    return (urlparse(str(url or "")).hostname or "")
