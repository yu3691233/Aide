"""Small Chromium CDP bridge used by Web injection targets."""
from __future__ import annotations

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from web_platform_profiles import profile_for_url


def clean_dola_script_candidates() -> list[Path]:
    """Locate clean_dola_watermark.py without hardcoded drive letters.

    Order of preference: the explicitly configured Aide Video root, the
    currently configured project, then code-relative locations (this
    installation's ``scripts`` folder and a sibling ``aide-video`` checkout).
    Callers must still check ``is_file()`` before using a candidate.
    """
    candidates: list[Path] = []
    configured_root = str(os.environ.get("AIDE_VIDEO_ROOT") or "").strip()
    if configured_root:
        candidates.append(Path(configured_root) / "scripts" / "clean_dola_watermark.py")
    try:
        from paths import PROJECT_ROOT
        candidates.append(Path(str(PROJECT_ROOT)) / "scripts" / "clean_dola_watermark.py")
    except Exception:
        pass
    here = Path(__file__).resolve()
    candidates.append(here.parents[1] / "scripts" / "clean_dola_watermark.py")
    candidates.append(here.parents[2] / "aide-video" / "scripts" / "clean_dola_watermark.py")
    return candidates


def scan_all_open_tabs(ports: list, *, timeout: float = 0.35) -> list:
    """Scan all CDP ports and return every open page tab with its port.

    Returns a list of dicts: {port, id, url, title, webSocketDebuggerUrl}
    Unreachable ports are silently skipped.
    """
    if not ports:
        return []
    results = []
    def probe_port(port):
        try:
            port_int = int(port)
            resp = requests.get(
                f"http://127.0.0.1:{port_int}/json",
                timeout=timeout,
            )
            if resp.status_code == 200:
                pages = resp.json()
                port_tabs = []
                for page in pages:
                    if page.get("type") == "page":
                        port_tabs.append({
                            "port": port_int,
                            "id": str(page.get("id") or ""),
                            "url": str(page.get("url") or ""),
                            "title": str(page.get("title") or ""),
                            "webSocketDebuggerUrl": str(page.get("webSocketDebuggerUrl") or ""),
                        })
                return port_tabs
        except Exception:
            pass
        return []

    with ThreadPoolExecutor(max_workers=min(32, max(1, len(ports)))) as executor:
        for tab_list in executor.map(probe_port, ports):
            results.extend(tab_list)
    return results


def launch_with_cdp(target: Dict[str, Any], url: str, port: int) -> bool:
    executable = str(target.get("browser_executable") or target.get("process_name") or "chrome.exe")
    args = [executable, f"--remote-debugging-port={int(port)}"]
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
            pages = requests.get(f"http://127.0.0.1:{int(port)}/json", timeout=0.35).json()
            candidates = [p for p in pages if p.get("type") == "page"]
            if url_part:
                candidates = [p for p in candidates if url_part in str(p.get("url") or "")] or candidates
            if candidates:
                return candidates[0]
        except Exception:
            pass
        time.sleep(0.1)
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


def _page_for_target(target: Dict[str, Any], timeout: float = 3.0) -> Optional[Dict[str, Any]]:
    port = int(target.get("cdp_port") or 0)
    if not port:
        return None
    launch_url = str(target.get("launch_url") or "")
    return wait_for_page(port, url_part=urlparse_host(launch_url), timeout=timeout)


def click_download_buttons(target: Dict[str, Any], selectors: list[str], timeout: float = 5.0) -> Dict[str, Any]:
    """Click a configured platform download button in the target page."""
    page = _page_for_target(target, timeout=timeout)
    if not page:
        return {"ok": False, "error": "未找到目标浏览器的 CDP 页面"}
    selector_json = json.dumps([str(item) for item in selectors if str(item).strip()], ensure_ascii=False)
    expression = f"""(() => {{
      const selectors = {selector_json};
      for (const selector of selectors) {{
        const node = document.querySelector(selector);
        if (node) {{ node.click(); return {{ok:true, selector}}; }}
      }}
      return {{ok:false, error:'未找到配置的下载按钮'}};
    }})()"""
    try:
        result = evaluate(page, expression, timeout=timeout)
        return result if isinstance(result, dict) else {"ok": False, "error": "下载按钮点击未返回结果"}
    except Exception as exc:
        return {"ok": False, "error": f"点击下载按钮失败: {exc}"}


def download_video_url(
    url: str,
    target_path: str,
    *,
    referer: str = "",
    source: str = "dom",
    timeout: float = 180.0,
    cancel_event=None,
) -> Dict[str, Any]:
    """Download a page-observed video URL to an atomic local MP4 path."""
    if not str(url or "").strip():
        return {"ok": False, "error": "页面未返回视频地址"}
    output = Path(target_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    part = output.with_name(output.name + ".part")
    headers = {"User-Agent": "Mozilla/5.0", "Referer": str(referer or "")}
    try:
        with requests.get(str(url), headers=headers, stream=True, timeout=(10, max(30, int(timeout))), allow_redirects=True) as response:
            response.raise_for_status()
            with part.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 256):
                    if cancel_event is not None and cancel_event.is_set():
                        return {"ok": False, "error": "cancelled"}
                    if chunk:
                        handle.write(chunk)
        if not part.exists() or part.stat().st_size <= 0:
            return {"ok": False, "error": "页面视频下载结果为空"}
        os.replace(str(part), str(output))

        ref_lower = str(referer or "").lower()
        url_lower = str(url or "").lower()
        if "dola.com" in ref_lower or "dola" in ref_lower or "dola" in url_lower:
            try:
                candidate_scripts = clean_dola_script_candidates()
                clean_script = next((p for p in candidate_scripts if p.is_file()), None)
                if clean_script and clean_script.is_file():
                    cleaned_target = str(output.with_name(output.stem + "_clean.mp4"))
                    py_exe = sys.executable if sys.executable else "python"
                    delogo_proc = subprocess.run(
                        [py_exe, str(clean_script), str(output), cleaned_target, "--method", "delogo"],
                        capture_output=True,
                        text=True,
                        timeout=45,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if delogo_proc.returncode == 0 and os.path.isfile(cleaned_target) and os.path.getsize(cleaned_target) > 1000:
                        os.replace(cleaned_target, str(output))
            except Exception:
                pass

        return {
            "ok": True,
            "harvested_from": str(url),
            "target_path": str(output),
            "size": output.stat().st_size,
            "source": source or "dom",
        }
    except Exception as exc:
        return {"ok": False, "error": f"下载页面视频失败: {exc}"}
    finally:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass


def capture_video_from_page(
    target: Dict[str, Any],
    rule: Dict[str, Any],
    target_path: str,
    timeout: float = 180.0,
    cancel_event=None,
) -> Dict[str, Any]:
    """Read a generated video URL from the configured page and download it."""
    page = _page_for_target(target, timeout=min(timeout, 8.0))
    if not page:
        return {"ok": False, "error": "未找到目标浏览器的 CDP 页面，无法读取视频地址"}

    selectors = json.dumps(list(rule.get("video_selectors") or ["video"]), ensure_ascii=False)
    patterns = json.dumps(list(rule.get("resource_url_patterns") or []), ensure_ascii=False)
    attribute = json.dumps(str(rule.get("video_url_attribute") or "currentSrc"), ensure_ascii=False)
    mode = json.dumps(str(rule.get("mode") or "video_src"), ensure_ascii=False)
    try:
        settle_ms = max(0, min(int(rule.get("settle_ms") or 0), 30000))
    except (TypeError, ValueError):
        settle_ms = 0
    expression = f"""(async () => {{
      const selectors = {selectors};
      const patterns = {patterns};
      const attribute = {attribute};
      const mode = {mode};
      const settleMs = {settle_ms};
      const deadline = Date.now() + {max(1, int(timeout)) * 1000};
      const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms));
      const matches = (url) => !patterns.length || patterns.some((item) => String(url).includes(item));
      const inspect = (node) => {{
        if (!node) return null;
        const url = attribute === 'href' ? node.href : (node[attribute] || node.currentSrc || node.src || '');
        const duration = Number(node.duration || 0);
        const readyState = Number(node.readyState || 0);
        return url && !String(url).startsWith('blob:') && matches(url) && (readyState >= 2 || duration > 0)
          ? {{url:String(url), duration, readyState}} : null;
      }};
      while (Date.now() < deadline) {{
        for (const selector of selectors) {{
          for (const node of document.querySelectorAll(selector)) {{
            const found = inspect(node);
            if (found) {{
              if (settleMs) await sleep(settleMs);
              const stable = inspect(node) || found;
              return {{ok:true, ...stable, page_url:location.href, source:'dom'}};
            }}
          }}
        }}
        if (mode === 'network_resource') {{
          const resources = performance.getEntriesByType('resource').slice().reverse();
          const found = resources.find((entry) => matches(entry.name) && !String(entry.name).startsWith('blob:'));
          if (found) {{
            if (settleMs) await sleep(settleMs);
            return {{ok:true, url:String(found.name), duration:0, readyState:0, page_url:location.href, source:'performance'}};
          }}
        }}
        await sleep(500);
      }}
      return {{ok:false, error:'等待页面视频地址超时'}};
    }})()"""
    try:
        result = evaluate(page, expression, timeout=max(10.0, timeout + 2.0))
    except Exception as exc:
        return {"ok": False, "error": f"读取页面视频地址失败: {exc}"}
    if not isinstance(result, dict) or not result.get("ok") or not result.get("url"):
        return result if isinstance(result, dict) else {"ok": False, "error": "页面未返回视频地址"}
    if cancel_event is not None and cancel_event.is_set():
        return {"ok": False, "error": "cancelled"}

    return download_video_url(
        str(result["url"]),
        target_path,
        referer=str(result.get("page_url") or target.get("launch_url") or ""),
        source=str(result.get("source") or "dom"),
        timeout=timeout,
        cancel_event=cancel_event,
    )


def browser_download_video_from_page(
    target: Dict[str, Any],
    rule: Dict[str, Any],
    filename: str = "aide-video.mp4",
    timeout: float = 180.0,
) -> Dict[str, Any]:
    """Fetch a page video with the browser's login state and start a local download."""
    page = _page_for_target(target, timeout=min(timeout, 8.0))
    if not page:
        return {"ok": False, "error": "未找到目标浏览器的 CDP 页面，无法使用浏览器登录态下载"}
    selectors = json.dumps(list(rule.get("video_selectors") or ["video"]), ensure_ascii=False)
    patterns = json.dumps(list(rule.get("resource_url_patterns") or []), ensure_ascii=False)
    attribute = json.dumps(str(rule.get("video_url_attribute") or "currentSrc"), ensure_ascii=False)
    safe_filename = json.dumps(Path(filename).name or "aide-video.mp4", ensure_ascii=False)
    try:
        settle_ms = max(0, min(int(rule.get("settle_ms") or 0), 30000))
    except (TypeError, ValueError):
        settle_ms = 0
    expression = f"""(async () => {{
      const selectors = {selectors};
      const patterns = {patterns};
      const attribute = {attribute};
      const filename = {safe_filename};
      const deadline = Date.now() + {max(1, int(timeout)) * 1000};
      const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms));
      const matches = (url) => !patterns.length || patterns.some((item) => String(url).includes(item));
      const inspect = (node) => {{
        const url = attribute === 'href' ? node?.href : (node?.[attribute] || node?.currentSrc || node?.src || '');
        const duration = Number(node?.duration || 0);
        const readyState = Number(node?.readyState || 0);
        return url && !String(url).startsWith('blob:') && matches(url) && (readyState >= 2 || duration > 0) ? String(url) : '';
      }};
      let videoUrl = '';
      while (Date.now() < deadline && !videoUrl) {{
        for (const selector of selectors) {{
          for (const node of document.querySelectorAll(selector)) {{
            videoUrl = inspect(node);
            if (videoUrl) break;
          }}
          if (videoUrl) break;
        }}
        if (!videoUrl) await sleep(500);
      }}
      if (!videoUrl) return {{ok:false, error:'等待页面视频地址超时'}};
      if ({settle_ms}) await sleep({settle_ms});
      const response = await fetch(videoUrl, {{credentials:'include'}});
      if (!response.ok) return {{ok:false, error:'浏览器请求视频失败: HTTP ' + response.status}};
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = objectUrl;
      anchor.download = filename;
      anchor.style.display = 'none';
      document.body.appendChild(anchor);
      anchor.click();
      setTimeout(() => {{ URL.revokeObjectURL(objectUrl); anchor.remove(); }}, 30000);
      return {{ok:true, url:videoUrl, size:blob.size, source:'browser_fetch'}};
    }})()"""
    try:
        result = evaluate(page, expression, timeout=max(15.0, timeout + 5.0))
        return result if isinstance(result, dict) else {"ok": False, "error": "浏览器下载未返回结果"}
    except Exception as exc:
        return {"ok": False, "error": f"浏览器登录态下载失败: {exc}"}


def navigate_to_url(port: int, url: str, timeout: float = 5.0, url_part: str = "") -> bool:
    """Navigate a page in the exact browser profile exposed by this CDP port."""
    page = wait_for_page(port, url_part=url_part or urlparse_host(url), timeout=1.5)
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


def read_prompt_value(port: int, url: str) -> str:
    """Read the visible prompt editor value from the configured platform page."""
    page = wait_for_page(port, urlparse_host(url), timeout=3.0)
    profile = profile_for_url(url)
    if not page or not profile:
        return ""
    selectors = json.dumps(list(profile.get("prompt_selectors") or []), ensure_ascii=False)
    expression = f"""(() => {{
      const selectors = {selectors};
      const visible = (node) => {{
        if (!(node instanceof HTMLElement)) return false;
        const rect = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      }};
      let best = '';
      for (const selector of selectors) {{
        let nodes = [];
        try {{ nodes = [...document.querySelectorAll(selector)]; }} catch (_) {{ continue; }}
        for (const node of nodes) {{
          if (!visible(node)) continue;
          const value = String(node.value ?? node.textContent ?? '');
          if (value.length > best.length) best = value;
        }}
      }}
      return best;
    }})()"""
    try:
        result = evaluate(page, expression, timeout=3.0)
        return result if isinstance(result, str) else ""
    except Exception:
        return ""


def click_jimeng_submit(port: int, url: str) -> Dict[str, Any]:
    """Click the visible, enabled Jimeng video submit button."""
    page = wait_for_page(port, urlparse_host(url), timeout=3.0)
    if not page:
        return {"ok": False, "error": "未找到即梦页面的 CDP 会话"}
    expression = """(() => {
      const visible = (node) => {
        if (!(node instanceof HTMLElement)) return false;
        const rect = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
      };
      const candidates = [...document.querySelectorAll(
        "button[class*='submit-button'], button[type='submit'], button"
      )].filter((node) => visible(node) && !node.disabled && !node.getAttribute('aria-disabled')
        && !String(node.className).includes('collapsed'));
      const submit = candidates.find((node) => String(node.className).includes('submit-button')) || candidates.find((node) => {
        const label = (node.getAttribute('aria-label') || node.textContent || '').trim().toLowerCase();
        return /生成|提交|generate|submit|create/.test(label);
      });
      if (!submit) return {ok:false, error:'未找到可用的即梦生成按钮'};
      submit.click();
      return {ok:true, button_class:String(submit.className || ''), button_label:(submit.getAttribute('aria-label') || submit.textContent || '').trim()};
    })()"""
    try:
        result = evaluate(page, expression, timeout=3.0)
        return result if isinstance(result, dict) else {"ok": False, "error": "即梦生成按钮点击未返回结果"}
    except Exception as exc:
        return {"ok": False, "error": f"点击即梦生成按钮失败: {exc}"}


def upload_jimeng_references(port: int, url: str, image_paths: list[str]) -> Dict[str, Any]:
    """Upload Jimeng references through the main form's file inputs via CDP."""
    page = wait_for_page(port, urlparse_host(url), timeout=3.0)
    paths = [str(item) for item in image_paths if str(item).strip()]
    if not page or not paths:
        return {"ok": False, "error": "即梦页面或参考图路径不可用"}
    if not all(os.path.isfile(item) for item in paths):
        return {"ok": False, "error": "即梦参考图文件不存在"}
    try:
        import websocket
        ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=5.0, suppress_origin=True)
        next_id = 0

        def command(method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
            nonlocal next_id
            next_id += 1
            ws.send(json.dumps({"id": next_id, "method": method, "params": params or {}}))
            while True:
                result = json.loads(ws.recv())
                if result.get("id") != next_id:
                    continue
                if result.get("error"):
                    raise RuntimeError(str(result["error"]))
                return result.get("result") or {}

        root = command("DOM.getDocument", {"depth": 1}).get("root") or {}
        node_ids = command("DOM.querySelectorAll", {
            "nodeId": int(root.get("nodeId") or 0),
            "selector": "input[type=file]",
        }).get("nodeIds") or []
        if len(node_ids) < len(paths):
            return {"ok": False, "error": "即梦主表单未找到足够的参考图控件"}
        # DOM order is stable here: the first two inputs are the expanded
        # 首帧/尾帧 group, followed by the collapsed responsive duplicate.
        for node_id, path in zip(node_ids[:len(paths)], paths):
            command("DOM.setFileInputFiles", {
                "nodeId": int(node_id),
                "files": [str(Path(path).resolve())],
            })
        return {"ok": True, "uploaded_count": len(paths)}
    except Exception as exc:
        return {"ok": False, "error": f"即梦参考图上传失败: {exc}"}
    finally:
        try:
            ws.close()
        except Exception:
            pass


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
