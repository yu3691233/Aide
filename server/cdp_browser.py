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
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=timeout)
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
        ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=timeout)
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
