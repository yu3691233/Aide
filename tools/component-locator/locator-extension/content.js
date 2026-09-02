(function () {
  "use strict";

  const CONTENT_SCRIPT_VERSION = chrome.runtime.getManifest().version;
  if (window.__AIDE_CONTENT_SCRIPT_LOADED__ === CONTENT_SCRIPT_VERSION) return;
  // A boolean was used by older releases. Version the sentinel so a runtime
  // reload can hot-inject the new content script into an already-open tab.
  window.__AIDE_CONTENT_SCRIPT_LOADED__ = CONTENT_SCRIPT_VERSION;

  let hoveredEl = null;

  // Common editor surfaces used by Agent/chat products.  `contenteditable`
  // may be `plaintext-only` (not just `true`), while Lexical/Slate editors
  // frequently expose their own semantic attributes.
  const AGENT_EDITABLE_SELECTOR = [
    "textarea",
    "input:not([type])",
    "input[type='text']",
    "input[type='search']",
    "[contenteditable]:not([contenteditable='false'])",
    "[role='textbox']",
    "[aria-multiline='true']",
    "[data-lexical-editor='true']",
    "[data-slate-editor='true']"
  ].join(",");

  function resolveEditableTarget(event) {
    const path = typeof event.composedPath === "function" ? event.composedPath() : [event.target];
    for (const node of path) {
      if (!(node instanceof Element)) continue;
      if (node.matches(AGENT_EDITABLE_SELECTOR)) return node;
      const closest = node.closest(AGENT_EDITABLE_SELECTOR);
      if (closest) return closest;
    }
    return null;
  }

  function querySelectorAllDeep(selector, root = document) {
    const found = [];
    const visit = currentRoot => {
      try {
        currentRoot.querySelectorAll(selector).forEach(el => found.push(el));
        currentRoot.querySelectorAll("*").forEach(el => {
          if (el.shadowRoot) visit(el.shadowRoot);
        });
      } catch (_) {}
    };
    visit(root);
    return Array.from(new Set(found));
  }

  function buildPromptSelectors(input, info) {
    const selectors = [];
    const escapeAttr = value => String(value || "").replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    if (info.placeholder) selectors.push(`${info.tag}[placeholder='${escapeAttr(info.placeholder)}']`);
    if (info.id) selectors.push(`${info.tag}#${CSS.escape(info.id)}`);
    const testId = input.getAttribute("data-testid");
    if (testId) selectors.push(`[data-testid='${escapeAttr(testId)}']`);
    if (input.getAttribute("data-lexical-editor") === "true") selectors.push("[data-lexical-editor='true']");
    if (input.getAttribute("data-slate-editor") === "true") selectors.push("[data-slate-editor='true']");
    if (info.role === "textbox" && info.ariaLabel) {
      selectors.push(`[role='textbox'][aria-label='${escapeAttr(info.ariaLabel)}']`);
    }
    if (input.hasAttribute("contenteditable")) {
      selectors.push(`${info.tag}[contenteditable]:not([contenteditable='false'])`);
    }
    const classes = info.className.split(/\s+/).filter(Boolean)
      .filter(cls => !/^(css-|[a-z0-9_-]{18,}$)/i.test(cls))
      .sort((a, b) => Number(!/(prompt|editor|composer|input|chat)/i.test(a)) - Number(!/(prompt|editor|composer|input|chat)/i.test(b)));
    classes.slice(0, 3).forEach(cls => selectors.push(`${info.tag}.${CSS.escape(cls)}`));
    if (!selectors.length) selectors.push(info.cssSelector || AGENT_EDITABLE_SELECTOR);
    return { selectors: Array.from(new Set(selectors)), classes };
  }

  function getXPath(el) {
    if (!el) return "";
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === Node.ELEMENT_NODE) {
      let idx = 0;
      let sib = cur.previousSibling;
      while (sib) {
        if (sib.nodeType === Node.ELEMENT_NODE && sib.nodeName === cur.nodeName) idx++;
        sib = sib.previousSibling;
      }
      parts.unshift(`${cur.nodeName.toLowerCase()}[${idx + 1}]`);
      cur = cur.parentNode;
    }
    return "/" + parts.join("/");
  }

  function getCssSelector(el) {
    if (!el) return "";
    if (el.id) return `#${el.id}`;
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === Node.ELEMENT_NODE) {
      let sel = cur.nodeName.toLowerCase();
      if (cur.id) {
        sel = `#${cur.id}`;
        parts.unshift(sel);
        break;
      }
      if (cur.className && typeof cur.className === "string") {
        const cls = cur.className.trim().split(/\s+/).filter(Boolean).slice(0, 2).join(".");
        if (cls) sel += "." + cls;
      }
      parts.unshift(sel);
      cur = cur.parentElement;
    }
    return parts.join(" > ");
  }

  function collectInfo(el) {
    const rect = el.getBoundingClientRect();
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute("role") || "";
    const inputType = el.getAttribute("type") || "";
    const label = findLabel(el);
    const componentType = inferComponentType(tag, role, inputType, el);
    const componentName = label || componentType;
    return {
      tag,
      id: el.id || "",
      className: el.className && typeof el.className === "string" ? el.className : "",
      text: isSensitiveInput(el) ? "" : (el.textContent || "").trim().slice(0, 200),
      ariaLabel: el.getAttribute("aria-label") || "",
      placeholder: el.getAttribute("placeholder") || "",
      contentEditable: el.getAttribute("contenteditable") || "",
      ariaMultiline: el.getAttribute("aria-multiline") || "",
      dataTestId: el.getAttribute("data-testid") || "",
      role,
      inputType,
      componentType,
      componentName,
      location: findLocation(el),
      pageTitle: document.title || "",
      xpath: getXPath(el),
      cssSelector: getCssSelector(el),
      rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) },
      url: location.origin + location.pathname,
      timestamp: Date.now(),
    };
  }

  function isSensitiveInput(el) {
    const type = (el.getAttribute("type") || "").toLowerCase();
    return el.matches("input, textarea") && ["password", "email", "tel"].includes(type);
  }

  function findLabel(el) {
    if (el.id) {
      const direct = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (direct && direct.textContent.trim()) return direct.textContent.trim().slice(0, 80);
    }
    const labelledBy = el.getAttribute("aria-labelledby");
    if (labelledBy) {
      const labelled = document.getElementById(labelledBy);
      if (labelled && labelled.textContent.trim()) return labelled.textContent.trim().slice(0, 80);
    }
    const aria = el.getAttribute("aria-label");
    if (aria) return aria.trim().slice(0, 80);
    const placeholder = el.getAttribute("placeholder");
    if (placeholder) return placeholder.trim().slice(0, 80);
    const wrappingLabel = el.closest("label");
    if (wrappingLabel && wrappingLabel.textContent.trim()) return wrappingLabel.textContent.trim().slice(0, 80);
    const ownText = (el.textContent || "").trim().replace(/\s+/g, " ");
    return ownText.length <= 80 ? ownText : "";
  }

  function inferComponentType(tag, role, inputType, el) {
    if (role === "tab") return "标签页";
    if (role === "dialog") return "对话框";
    if (tag === "textarea") return "多行输入框";
    if (tag === "select" || role === "combobox" || el.getAttribute("aria-haspopup") === "listbox") return "下拉框";
    if (tag === "button" || role === "button") return "按钮";
    if (tag === "input") {
      if (["checkbox", "radio"].includes(inputType)) return inputType === "checkbox" ? "复选框" : "单选按钮";
      return "输入框";
    }
    if (tag === "a") return "链接";
    if (tag === "img") return "图片";
    return "界面组件";
  }

  function findLocation(el) {
    const parts = [];
    const selectedTab = document.querySelector('[role="tab"][aria-selected="true"], .tab.active, .active-tab');
    if (selectedTab) {
      const tabText = findLabel(selectedTab);
      if (tabText) parts.push(`${tabText} Tab`);
    }
    const container = el.closest('[role="dialog"], dialog, section, main, .card, .panel, .modal');
    if (container) {
      const heading = container.querySelector('h1, h2, h3, [role="heading"], .card-title, .modal-title');
      const headingText = heading ? (heading.textContent || "").trim().replace(/\s+/g, " ").slice(0, 80) : "";
      if (headingText && !parts.includes(headingText)) parts.push(headingText);
    }
    return parts.join(" · ");
  }

  function flash(el) {
    el.classList.add("aidelink-collected");
    setTimeout(() => el.classList.remove("aidelink-collected"), 400);
  }

  // 侧边栏按钮启动的一次性拾取模式；保留原有快捷键作为兼容入口。
  let pendingPickerMode = "";
  let pendingPickerConfig = {};
  // 拾取悬浮高亮反馈
  document.addEventListener('mousemove', function (e) {
    if (!pendingPickerMode) {
      if (hoveredEl) {
        hoveredEl.classList.remove('aidelink-picker-hover');
        hoveredEl = null;
      }
      return;
    }
    const target = e.target;
    if (hoveredEl && hoveredEl !== target) {
      hoveredEl.classList.remove('aidelink-picker-hover');
    }
    if (target && target instanceof Element) {
      hoveredEl = target;
      target.classList.add('aidelink-picker-hover');
    }
  }, true);



  // ------------------------------------------------------------
  // Shift + Alt + Click: 专属 Web 派发输入框快速捕获
  // ------------------------------------------------------------
  function showToast(msg, isErr = false) {
    let toast = document.getElementById("aidelink-toast-msg");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "aidelink-toast-msg";
      toast.style.cssText = "position:fixed;top:20px;right:20px;z-index:999999;padding:10px 16px;border-radius:8px;font:13px -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;font-weight:600;box-shadow:0 4px 12px rgba(0,0,0,0.25);transition:all 0.3s ease;pointer-events:none;";
      document.body.appendChild(toast);
    }
    toast.style.background = isErr ? "#ef4444" : "#10b981";
    toast.style.color = "#ffffff";
    toast.textContent = msg;
    toast.style.opacity = "1";
    toast.style.transform = "translateY(0)";
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(-10px)";
    }, 2500);
  }

  document.addEventListener("click", async function (e) {
    const pickerMode = pendingPickerMode;
    if (pickerMode) pendingPickerMode = "";

    // 快捷键 1: Shift + Alt + Click 专门捕获 Web 派发输入框
    if ((e.shiftKey && e.altKey) || pickerMode === "web") {
      e.preventDefault();
      e.stopPropagation();
      const input = resolveEditableTarget(e);
      if (!input) {
        showToast("请点击真实的输入框或 Agent 富文本编辑器", true);
        return;
      }
      flash(input);
      const info = collectInfo(input);
      const { selectors, classes } = buildPromptSelectors(input, info);
      const marker = "聚焦成功";
      if (!setInputValue(input, marker)) {
        showToast("已找到输入框，但验证文字写入失败", true);
        return;
      }
      await sleep(350);
      const actual = input.isContentEditable ? (input.innerText || input.textContent || "") : (input.value || "");
      if (actual !== marker) {
        showToast("输入框没有保留验证文字，未保存标定", true);
        return;
      }
      const boundTargetId = getAideLinkTargetId();
      const cleanUrl = new URL(location.href);
      const hashParams = new URLSearchParams((cleanUrl.hash || "").replace(/^#/, ""));
      hashParams.delete("aidelink_target");
      cleanUrl.hash = hashParams.toString() ? `#${hashParams}` : "";

      // 精准计算输入框在当前视口中的真实中心坐标、百分比与边距
      const rect = input.getBoundingClientRect();
      const winW = window.innerWidth || document.documentElement.clientWidth || 1920;
      const winH = window.innerHeight || document.documentElement.clientHeight || 1080;
      const centerX = rect.left + rect.width / 2;
      const centerY = rect.top + rect.height / 2;

      const margin_edge_x = pendingPickerConfig.marginEdgeX || "left";
      const margin_edge_y = pendingPickerConfig.marginEdgeY || "top";
      const pct_x = Math.max(0, Math.min(1, Math.round((centerX / winW) * 10000) / 10000));
      const pct_y = Math.max(0, Math.min(1, Math.round((centerY / winH) * 10000) / 10000));
      const offset_x = Math.round(margin_edge_x === "right" ? (winW - centerX) : centerX);
      const offset_y = Math.round(margin_edge_y === "bottom" ? (winH - centerY) : centerY);

      const targetData = {
        // An empty id lets the server reuse the stable extension-profile
        // account identity supplied by background.js after a tab/session reset.
        id: boundTargetId || "",
        name: document.title ? document.title.slice(0, 24) : "Web 输入框",
        window_title: document.title || "",
        url: cleanUrl.href,
        launch_url: cleanUrl.href,
        selector: selectors[0],
        prompt_selectors: selectors,
        prompt_element_tag: info.tag,
        prompt_placeholder: info.placeholder,
        prompt_classes: classes,
        uia_prompt_terms: info.placeholder ? [info.placeholder] : [],
        focus_verified: true,
        calibration_status: "verified",
        pct_x,
        pct_y,
        offset_x,
        offset_y,
        coord_mode_x: pendingPickerConfig.coordModeX || "percent",
        margin_edge_x,
        coord_mode_y: pendingPickerConfig.coordModeY || "margin",
        margin_edge_y,
        client_width: winW,
        client_height: winH,
        updated_at: new Date().toLocaleTimeString()
      };

      try {
        let d = null;
        try {
          d = await sendMessageToBackground({
            type: "WEB_TARGET_REGISTER",
            target: targetData,
          });
        } catch (_) {
          const res = await fetch("http://localhost:5000/api/web-targets/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(targetData)
          });
          d = await res.json().catch(() => ({}));
        }
        if (d.ok) {
          const registeredTargetId = String((d.target && d.target.id) || targetData.id || "").trim();
          if (registeredTargetId) {
            sessionStorage.setItem("aidelink_web_target_id", registeredTargetId);
          }
          input.blur();
          await sleep(120);
          await focusPromptInput(input);
          if (!setInputValue(input, marker)) throw new Error("标定后自动聚焦写入失败");
          await sleep(350);
          const verified = input.isContentEditable
            ? (input.innerText || input.textContent || "")
            : (input.value || "");
          if (verified !== marker) throw new Error("标定后自动聚焦验证未通过");
          if (!setInputValue(input, "")) throw new Error("标定成功，但验证文字清除失败");
          await sleep(120);
          await focusPromptInput(input);
          showToast("🎯 标定成功，自动聚焦验证已通过");
        } else {
          showToast("⚠️ 标定同步失败: " + (d.error || ""), true);
        }
      } catch (err) {
        showToast("⚠️ 无法连接 AideLink 本地服务", true);
      }
      return;
    }

    
    // 拾取模式: 视频元素 / 下载按钮交互式拾取
    if (pickerMode === 'video_element') {
      e.preventDefault();
      e.stopPropagation();
      if (hoveredEl) {
        hoveredEl.classList.remove('aidelink-picker-hover');
        hoveredEl = null;
      }
      const targetEl = e.target;
      flash(targetEl);
      
      const isVideo = targetEl.tagName === 'VIDEO' || targetEl.querySelector('video');
      const videoEl = targetEl.tagName === 'VIDEO' ? targetEl : targetEl.querySelector('video');
      const isDownloadBtn = targetEl.matches('button, a, [role="button"]') || targetEl.closest('button, a, [role="button"]');
      const btnEl = targetEl.matches('button, a, [role="button"]') ? targetEl : targetEl.closest('button, a, [role="button"]');
      const selector = getCssSelector(videoEl || btnEl || targetEl);

      if (isVideo && videoEl) {
        let src = videoEl.currentSrc || videoEl.src || (videoEl.querySelector('source') && videoEl.querySelector('source').src) || '';
        let isOri = false;
        if (location.hostname.includes("doubao.com") || location.hostname.includes("dola.com")) {
          const firstClean = Array.from(doubaoResolvedVideos.values())[0];
          if (firstClean) {
            src = firstClean;
            isOri = true;
          }
        }
        showToast('🎞️ 已拾取视频' + (isOri ? ' [无水印原片]' : '') + ': ' + (selector || 'video'));
        chrome.runtime.sendMessage({
          type: 'VIDEO_ELEMENT_PICKED',
          data: {
            kind: 'video',
            selector: selector || 'video',
            src: src,
            isOri: isOri,
            tag: 'video',
            width: Math.round(videoEl.getBoundingClientRect().width),
            height: Math.round(videoEl.getBoundingClientRect().height),
            duration: Math.round((videoEl.duration || 0) * 10) / 10
          }
        });
      } else if (isDownloadBtn && btnEl) {
        const btnSelector = getCssSelector(btnEl);
        const btnText = (btnEl.innerText || btnEl.getAttribute('aria-label') || btnEl.getAttribute('title') || '下载').trim().slice(0, 20);
        showToast('📥 已拾取下载按钮: ' + (btnSelector || 'button'));
        chrome.runtime.sendMessage({
          type: 'VIDEO_ELEMENT_PICKED',
          data: {
            kind: 'download_button',
            selector: btnSelector || 'button',
            text: btnText,
            tag: btnEl.tagName.toLowerCase()
          }
        });
      } else {
        showToast('🔎 已拾取页面元素: ' + selector);
        chrome.runtime.sendMessage({
          type: 'VIDEO_ELEMENT_PICKED',
          data: {
            kind: 'generic',
            selector: selector,
            tag: targetEl.tagName.toLowerCase(),
            text: (targetEl.innerText || '').trim().slice(0, 30)
          }
        });
      }
      return;
    }

    // 拾取模式: 页面准备模式按钮交互式拾取
    if (pickerMode === 'prep_button') {
      e.preventDefault();
      e.stopPropagation();
      if (hoveredEl) {
        hoveredEl.classList.remove('aidelink-picker-hover');
        hoveredEl = null;
      }
      const targetEl = e.target;
      flash(targetEl);
      
      const btnEl = targetEl.matches('button, a, div[role="button"], span[role="button"], [data-testid], [tabindex]')
        ? targetEl
        : (targetEl.closest('button, a, div[role="button"], span[role="button"], [data-testid], [tabindex]') || targetEl);
      
      const text = (btnEl.innerText || btnEl.textContent || btnEl.getAttribute('title') || btnEl.getAttribute('aria-label') || '').trim().slice(0, 30);
      const selector = getCssSelector(btnEl);
      
      showToast('🎬 已拾取模式按钮: ' + (text || selector));
      chrome.runtime.sendMessage({
        type: 'PREP_BUTTON_PICKED',
        data: {
          text: text || '视频生成',
          selector: selector,
          tag: btnEl.tagName.toLowerCase()
        }
      });
      return;
    }

    // 快捷键 2: Ctrl + Alt + Click 原有组件定位
    if ((e.ctrlKey && e.altKey) || pickerMode === "component") {
      e.preventDefault();
      e.stopPropagation();
      const info = collectInfo(e.target);
      flash(e.target);
      chrome.runtime.sendMessage({ type: "ELEMENT_COLLECTED", data: info });
      return;
    }
  }, true);

  // ============================================================
  // ChatGPT 任务包监听（仅在 ChatGPT 域名启用，不影响其他网页）
  // ============================================================
  const taskPkgLib =
    (typeof globalThis !== "undefined" && globalThis.AideLinkTaskPackage) || null;
  const QUIET_MS = 800; // 任务包完整输出后的静默等待期
  const SCAN_DEBOUNCE_MS = 150;
  const MAX_RETRY_ATTEMPTS = 5;

  if (taskPkgLib && taskPkgLib.isChatGPTUrl(location.href)) {
    installTaskPackageWatcher(taskPkgLib);
    installTaskFeedbackWatcher(taskPkgLib);
    installAideCommandWatcher(taskPkgLib);
  }

  function installTaskPackageWatcher(lib) {
    const successful = new Set(); // 已成功提交的消息容器
    const inflight = new Set(); // 正在提交中的消息容器
    const pending = new Map(); // 等待静默期 / 重试的 { block, parsed, timer }
    const retryCount = new Map();
    let scanTimer = null;
    let structureWarnAt = 0;

    function scan() {
      const roleNodes = document.querySelectorAll("[data-message-author-role]");
      if (!roleNodes.length) {
        // 页面结构无法确认助手身份：停止处理并输出调试日志，不扫描整页文本。
        const now = Date.now();
        if (now - structureWarnAt > 30000) {
          structureWarnAt = now;
          console.debug(
            "[AideLink] ChatGPT 页面未检测到 data-message-author-role 属性，" +
              "任务包监听暂停，不处理任何消息"
          );
        }
        return;
      }
      const assistants = lib.selectAssistantMessages(
        roleNodes,
        (el) => el.textContent || ""
      );
      for (const { element, text } of assistants) {
        const res = lib.parseTaskPackage(text);
        if (!res.ok) {
          if (res.reason !== "no_markers") {
            console.debug("[AideLink] 任务包解析未通过:", res.reason, res.message || "");
          }
          pending.delete(element);
          continue;
        }
        scheduleFinalize(element, res.block, res.parsed);
      }
    }

    function scheduleFinalize(el, block, parsed) {
      if (successful.has(el) || inflight.has(el)) return;
      const prev = pending.get(el);
      if (prev && prev.block === block) return; // 静默计时器已在运行，且文本未变化
      if (prev) clearTimeout(prev.timer);
      const timer = setTimeout(() => finalize(el, block, parsed), QUIET_MS);
      pending.set(el, { block, parsed, timer });
    }

    async function finalize(el, block, parsed) {
      if (successful.has(el) || inflight.has(el)) return;
      inflight.add(el);
      pending.delete(el);
      try {
        if (
          typeof chrome === "undefined" ||
          !chrome.runtime ||
          !chrome.runtime.sendMessage
        ) {
          // 扩展被重载 / 浏览器更新后，旧 content script 的 chrome.runtime 绑定
          // 已被收回。继续重试没有意义，提示用户刷新页面即可。
          console.warn(
            "[AideLink] 扩展上下文已失效（通常是扩展刚被重载）。" +
              "请刷新当前 ChatGPT 页面后重新输出任务包。"
          );
          return;
        }
        let resp;
        try {
          resp = await chrome.runtime.sendMessage({
            type: "TASK_PACKAGE_READY",
            block,
          });
        } catch (e) {
          const msg = e && e.message ? e.message : String(e);
          const contextLost =
            /Extension context invalidated|context invalidated|Receiving end does not exist/i.test(
              msg
            );
          if (contextLost) {
            console.warn(
              "[AideLink] 扩展上下文已失效（通常是扩展被重载或浏览器更新）。" +
                "请刷新当前 ChatGPT 页面后重新输出任务包。"
            );
            return;
          }
          console.warn("[AideLink] 任务包消息发送失败:", msg);
          scheduleRetry(el, block, parsed);
          return;
        }
        if (resp && resp.ok) {
          successful.add(el);
          retryCount.delete(el);
          console.log(
            `[AideLink] 任务包已创建 task_id=${resp.task_id || ""}` +
              (resp.duplicate ? "（重复已去重）" : "")
          );
        } else {
          const err = (resp && resp.error) || "未知错误";
          console.warn(`[AideLink] 任务包提交失败: ${err}`);
          scheduleRetry(el, block, parsed);
        }
      } finally {
        inflight.delete(el);
      }
    }

    function scheduleRetry(el, block, parsed) {
      const attempt = (retryCount.get(el) || 0) + 1;
      retryCount.set(el, attempt);
      if (attempt > MAX_RETRY_ATTEMPTS) {
        console.warn(
          "[AideLink] 任务包重试已达上限，" +
            "消息重新渲染或刷新页面后可再次尝试（服务端未记录成功指纹）"
        );
        return;
      }
      // 5s -> 15s -> 45s -> 2min -> 2min，指数退避并封顶
      const delay = Math.min(5000 * Math.pow(3, attempt - 1), 120000);
      const timer = setTimeout(() => finalize(el, block, parsed), delay);
      pending.set(el, { block, parsed, timer });
    }

    const observer = new MutationObserver(function () {
      clearTimeout(scanTimer);
      scanTimer = setTimeout(scan, SCAN_DEBOUNCE_MS);
    });
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    scan();
    console.log("[AideLink] ChatGPT 任务包监听已启用（仅处理助手消息）");
  }

  // ============================================================
  // 任务完成回填：轮询 AideLink 服务端，将已完成/失败任务的
  // summary 自动填入 ChatGPT 输入框（不自动发送，可编辑后发送）
  // ============================================================
  function installTaskFeedbackWatcher(lib) {
    const CHECK_INTERVAL_MS = 60000;
    let lastWarnAt = 0;

    // 扩展重载/更新/卸载后旧 content script 的 chrome.runtime 绑定会失效。
    // 立即停止后续 sendMessage 调用，避免每 60 秒往错误页面刷一记录。
    let contextLost = false;
    function isContextLost() {
      if (contextLost) return true;
      try {
        if (
          typeof chrome === "undefined" ||
          !chrome.runtime ||
          !chrome.runtime.id
        ) {
          return true;
        }
      } catch (e) {
        return true;
      }
      return false;
    }
    function markContextLostIfMatch(msg) {
      if (
        /Extension context invalidated|context invalidated|Receiving end does not exist/i.test(
          String(msg || "")
        )
      ) {
        contextLost = true;
      }
    }

    function readSettings() {
      return new Promise((resolve) => {
        chrome.storage.local.get("aidelinkSettings", (data) => {
          resolve(
            Object.assign(
              {
                autoDispatch: false,
                autoSendReceipt: false,
                autoSendOnSuccess: false,
                autoSendOnFailure: false,
              },
              data.aidelinkSettings || {}
            )
          );
        });
      });
    }

    function appendAutoLog(entry) {
      return new Promise((resolve) => {
        chrome.storage.local.get("aidelinkAutoExecLog", (data) => {
          const log = data.aidelinkAutoExecLog || [];
          log.push({ at: Date.now(), ...entry });
          chrome.storage.local.set(
            { aidelinkAutoExecLog: log.slice(-50) },
            () => resolve()
          );
        });
      });
    }

    // 触发 ChatGPT 发送。优先模拟回车（依赖输入框焦点，不依赖按钮是否在 DOM），
    // 回退到点击发送按钮。返回 { ok, reason, method?: "enter"|"click" }。
    function triggerSend() {
      const composer = findComposer();
      if (composer) {
        composer.focus();
        // 显式 isComposing=false：脚本合成事件不会经过 IME，
        // 但 ProseMirror 仍会检查该字段，避免误判为输入法候选上屏。
        const enterEvent = new KeyboardEvent("keydown", {
          key: "Enter",
          code: "Enter",
          keyCode: 13,
          which: 13,
          bubbles: true,
          cancelable: true,
          composed: true,
          isComposing: false,
        });
        const accepted = composer.dispatchEvent(enterEvent);
        if (accepted) {
          return { ok: true, method: "enter" };
        }
      }
      // 回退：点击发送按钮。选择器按命中率从高到低排列，
      // 即使 ChatGPT 改版也能有多重兜底。
      const selectors = [
        "#composer-submit-button",
        'button[data-testid="send-button"]',
        'button[aria-label="发送提示"]',
        'button[aria-label="Send prompt"]',
        'button.composer-submit-btn',
        'button[aria-label*="发送" i]',
        'button[aria-label*="Send" i]',
        'form button[type="submit"]',
      ];
      for (const sel of selectors) {
        const btn = document.querySelector(sel);
        if (!btn) continue;
        if (btn.disabled) {
          return { ok: false, reason: "send_button_disabled" };
        }
        btn.click();
        return { ok: true, method: "click" };
      }
      return { ok: false, reason: "send_button_not_found" };
    }

    function findComposer() {
      const selectors = [
        "#prompt-textarea",
        ".ProseMirror[contenteditable]:not([contenteditable='false'])",
        'textarea[data-testid="chat-input"]',
        "[contenteditable]:not([contenteditable='false'])",
      ];
      for (const sel of selectors) {
        const el = document.querySelector(sel);
        if (el) return el;
      }
      return null;
    }

    function isInputEmpty(el) {
      if (!el) return true;
      return !(el.innerText || el.textContent || "").trim();
    }

    function fillComposer(el, text) {
      el.focus();
      el.textContent = "";
      el.dispatchEvent(
        new InputEvent("input", { bubbles: true, inputType: "deleteContentBackward" })
      );
      el.textContent = text;
      el.dispatchEvent(
        new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" })
      );
      el.focus();
    }

    async function check() {
      if (isContextLost()) return;
      let resp;
      try {
        resp = await chrome.runtime.sendMessage({ type: "TASK_FEEDBACK_CHECK" });
      } catch (e) {
        const msg = e && e.message ? e.message : String(e);
        markContextLostIfMatch(msg);
        if (contextLost) {
          console.warn(
            "[AideLink] 扩展上下文已失效（通常是扩展刚被重载或浏览器更新）。任务完成回填监听暂停，请刷新当前 ChatGPT 页面后继续。"
          );
          return;
        }
        const now = Date.now();
        if (now - lastWarnAt > 30000) {
          lastWarnAt = now;
          console.warn("[AideLink] 任务完成回填检查失败:", msg);
        }
        return;
      }
      if (!resp || !resp.ok || !Array.isArray(resp.pending) || !resp.pending.length) {
        return;
      }
      const el = findComposer();
      if (!el) {
        console.debug("[AideLink] 未找到 ChatGPT 输入框，任务完成回填等待下次轮询");
        return;
      }
      if (!isInputEmpty(el)) {
        console.debug("[AideLink] 输入框已有内容，任务完成回填等待下次轮询");
        return;
      }
      const text = lib.formatFeedbackText(resp.pending);
      fillComposer(el, text);
      try {
        await chrome.runtime.sendMessage({
          type: "TASK_FEEDBACK_FILLED",
          task_ids: resp.pending.map((p) => p.task_id),
        });
      } catch (e) {
        markContextLostIfMatch(e && e.message ? e.message : String(e));
        // 扩展上下文失效等：回填仍留在输入框，忽略确认失败
      }
      const settings = await readSettings();
      const autoSend = lib.decideAutoSendReceipt(resp.pending, settings);
      let autoSent = false;
      if (autoSend) {
        const send = triggerSend();
        autoSent = send.ok;
        await appendAutoLog({
          type: "auto_send",
          task_ids: resp.pending.map((p) => p.task_id),
          ok: send.ok,
          message: send.ok
            ? `执行回执已自动发送（${send.method || "click"}）`
            : `自动发送失败，回退手动处理：${send.reason || "未知原因"}`,
        });
      }
      console.log(
        `[AideLink] 任务完成信息${autoSent ? "已自动发送" : "已填入输入框"}: ${resp.pending
          .map((p) => p.title)
          .join("、")}` +
          (autoSend && !autoSent ? "（自动发送失败，已回退手动）" : "")
      );
    }

    check();
    setInterval(check, CHECK_INTERVAL_MS);
    console.log("[AideLink] 任务完成回填监听已启用（每 60 秒检查）");
  }

  // ============================================================
  // <AIDE> 操作执行指令监听（三层保护）：
  // 1) 启动历史基线：插件启动前的助手消息只登记不执行；
  // 2) 唯一 command_id + 本地执行记录：刷新/重渲染/重复发现都忽略；
  // 3) 服务端原子幂等：POST /api/browser-command 由服务端去重。
  // 整条消息必须严格等于一个 <AIDE> 块，解释文本/代码块不执行。
  // ============================================================
  function installAideCommandWatcher(lib) {
    const QUIET_MS = 800;
    const SCAN_DEBOUNCE_MS = 150;
    const MAX_STABLE_FAILS = 3;
    const COMMAND_LOG_KEY = "aidelinkCommandLog";
    const MAX_LOG_ENTRIES = 500;

    // element -> { state: pending|executing|done|ignored, lastText, stableFails, timer }
    // lastText 是最近一次 scan 看到的文本快照；只有文本稳定不再变化时
    // 才会在静默期结束后解析，避免流式增量导致 not_whole_message 误判。
    const known = new Map();
    let baselineDone = false;
    let scanTimer = null;

    function readCommandLog() {
      return new Promise((resolve) => {
        chrome.storage.local.get(COMMAND_LOG_KEY, (data) => {
          resolve(data[COMMAND_LOG_KEY] || {});
        });
      });
    }

    function writeCommandLog(log) {
      return new Promise((resolve) => {
        chrome.storage.local.set({ [COMMAND_LOG_KEY]: log }, () => resolve());
      });
    }

    async function executeCommand(parsed) {
      const log = await readCommandLog();
      if (log[parsed.command_id]) {
        console.log(
          `[AideLink] <AIDE> 指令已执行过（本地记录），忽略: ${parsed.command_id}`
        );
        return;
      }
      if (
        typeof chrome === "undefined" ||
        !chrome.runtime ||
        !chrome.runtime.sendMessage
      ) {
        console.warn("[AideLink] 扩展上下文已失效，<AIDE> 指令未执行");
        return;
      }
      let resp;
      try {
        resp = await chrome.runtime.sendMessage({
          type: "AIDE_COMMAND_READY",
          command_id: parsed.command_id,
          command: parsed.command,
          arguments: parsed.arguments,
        });
      } catch (e) {
        console.warn(
          "[AideLink] <AIDE> 指令发送失败:",
          e && e.message ? e.message : e
        );
        return;
      }
      if (!resp || !resp.ok) {
        console.warn(
          `[AideLink] <AIDE> 指令执行失败: ${(resp && resp.error) || "未知错误"}`
        );
        return; // 服务端未记录，后续重渲染/新消息可再尝试
      }
      const nextLog = await readCommandLog();
      nextLog[parsed.command_id] = {
        command: parsed.command,
        executed_at: Date.now(),
        status: resp.duplicate ? "duplicate" : resp.status || "success",
        result: resp.result || null,
        error: resp.error || null,
      };
      const keys = Object.keys(nextLog);
      if (keys.length > MAX_LOG_ENTRIES) {
        for (const key of keys.slice(0, keys.length - MAX_LOG_ENTRIES)) {
          delete nextLog[key];
        }
      }
      await writeCommandLog(nextLog);
      const detail = resp.duplicate
        ? "服务端已执行过（duplicate）"
        : resp.result
          ? JSON.stringify(resp.result)
          : resp.error || "";
      console.log(
        `[AideLink] <AIDE> 指令 ${resp.duplicate ? "重复忽略" : "已执行"}: ` +
          `${parsed.command} id=${parsed.command_id} ${detail}`
      );
    }

    function resetSettleTimer(entry, element) {
      if (entry.timer) clearTimeout(entry.timer);
      entry.timer = setTimeout(() => settle(element), QUIET_MS);
    }

    function settle(element) {
      const entry = known.get(element);
      if (!entry || entry.state === "done" || entry.state === "ignored") return;
      // 解析时读取最新文本，不再使用 scan 时的快照。
      const text = String((element.textContent || "")).trim();
      if (text !== entry.lastText) {
        // 静默期间文本仍在变化：流式输出未结束，重新开始静默计时。
        entry.lastText = text;
        entry.stableFails = 0;
        resetSettleTimer(entry, element);
        return;
      }
      const res = lib.parseAideCommand(text);
      if (res.ok) {
        entry.state = "executing";
        executeCommand(res).then(() => {
          const cur = known.get(element);
          if (cur && cur.state === "executing") cur.state = "done";
        });
        return;
      }
      if (res.reason === "not_whole_message" && /<AIDE/i.test(text)) {
        // 疑似指令但当前文本不是完整指令块：保持待定，等 scan 检测到
        // 文本变化后重新计时；连续多次稳定后仍未成形则安全忽略。
        entry.stableFails = (entry.stableFails || 0) + 1;
        if (entry.stableFails >= MAX_STABLE_FAILS) {
          entry.state = "ignored";
          console.debug(
            "[AideLink] <AIDE> 消息多次稳定后仍不是完整指令块，已忽略"
          );
        }
        return;
      }
      entry.state = "ignored";
    }

    function scan() {
      if (
        typeof chrome === "undefined" ||
        !chrome.runtime ||
        !chrome.runtime.sendMessage
      ) {
        return;
      }
      const roleNodes = document.querySelectorAll("[data-message-author-role]");
      const assistants = lib.selectAssistantMessages(
        roleNodes,
        (el) => el.textContent || ""
      );
      for (const { element, text } of assistants) {
        const current = String(text || "").trim();
        if (!known.has(element)) {
          known.set(element, {
            state: "pending",
            lastText: current,
            stableFails: 0,
            timer: null,
          });
          if (baselineDone && current) {
            resetSettleTimer(known.get(element), element);
          }
        } else if (baselineDone) {
          const entry = known.get(element);
          if (entry.state !== "pending") continue;
          if (current !== entry.lastText) {
            // 流式增量：文本变化即重新开始稳定静默计时。
            entry.lastText = current;
            entry.stableFails = 0;
            resetSettleTimer(entry, element);
          }
          // 文本未变化：保持 pending，让已有静默计时自然走完。
        }
      }
      // 首次扫描即基线：启动前的历史消息只登记不执行。
      baselineDone = true;
    }

    const observer = new MutationObserver(function () {
      clearTimeout(scanTimer);
      scanTimer = setTimeout(scan, SCAN_DEBOUNCE_MS);
    });
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      characterData: true,
    });
    scan();
    console.log("[AideLink] <AIDE> 指令监听已启用（启动前历史消息不执行）");
  }

  chrome.runtime.sendMessage({ type: "CONTENT_READY" });

  // ------------------------------------------------------------
  // Web 媒体/分镜提示词与图片自动注入引擎 (针对 Flow / 即梦 / 可灵 等)
  // ------------------------------------------------------------
  function findPromptInput() {
    // 1. 优先当前获得焦点的输入框
    const active = document.activeElement;
    if (active && active.matches && active.matches(AGENT_EDITABLE_SELECTOR)) {
      return active;
    }
    // 2. 查找常见的 AI 提示词输入框选择器
    const selectors = [
      "textarea[placeholder*='prompt' i]",
      "textarea[placeholder*='提示词' i]",
      "textarea[placeholder*='描述' i]",
      "textarea[placeholder*='story' i]",
      "textarea[placeholder*='video' i]",
      "[data-lexical-editor='true']",
      "[data-slate-editor='true']",
      "[contenteditable]:not([contenteditable='false'])[role='textbox']",
      "[contenteditable]:not([contenteditable='false'])",
      "[aria-multiline='true']",
      "textarea",
      "input[type='text']",
      "input[type='search']"
    ];
    for (const sel of selectors) {
      const el = querySelectorAllDeep(sel).find(candidate => candidate.offsetParent !== null);
      if (el) {
        return el;
      }
    }
    return null;
  }

  function setInputValue(input, value) {
    if (!input) return false;
    input.focus();
    if (input.isContentEditable || (input.hasAttribute("contenteditable") && input.getAttribute("contenteditable") !== "false") || input.getAttribute("role") === "textbox") {
      try {
        // 优先使用 execCommand('selectAll') 清除旧内容后插入新文本
        // 这是 Slate.js / Draft.js / Lexical / Flow 富文本编辑器唯一不破坏内部虚拟树与按键监听的注入方式
        document.execCommand("selectAll", false, null);

        if (!value) {
          document.execCommand("delete", false, null);
        } else {
          const success = document.execCommand("insertText", false, value);
          if (!success) {
            const dt = new DataTransfer();
            dt.setData("text/plain", value);
            input.dispatchEvent(new ClipboardEvent("paste", {
              bubbles: true,
              cancelable: true,
              composed: true,
              clipboardData: dt
            }));
          }
        }
      } catch (err) {
        console.warn("[AideLink] 富文本 execCommand 注入异常:", err);
      }

      input.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      input.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      return true;
    }
    // React / Vue / Angular 受控输入框兼容赋值
    // 必须使用与实际元素类型对应的 setter；textarea 的 setter 不能用于 input。
    const owner = input.tagName === "TEXTAREA"
      ? window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement.prototype;
    const nativeSetter = Object.getOwnPropertyDescriptor(owner, "value")?.set;
    const previousValue = input.value || "";
    if (nativeSetter) {
      nativeSetter.call(input, value);
    } else {
      input.value = value;
    }
    // React 的 value tracker 需要保留写入前的值，才能把下面的 input
    // 事件识别为真实变化；否则受控组件会在下一次渲染时回滚。
    if (input._valueTracker) {
      input._valueTracker.setValue(previousValue);
    }
    input.dispatchEvent(new InputEvent("input", {
      bubbles: true,
      composed: true,
      inputType: "insertText",
      data: value
    }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  function findModeButton(modeLabel, modeSelector) {
    if (modeSelector) {
      try {
        const el = document.querySelector(modeSelector);
        if (el) return el;
      } catch (_) {}
    }
    const label = (modeLabel || "").trim();
    if (!label) return null;

    // 1. 优先检测已知平台技能/模式按钮
    const knownCandidates = Array.from(document.querySelectorAll([
      "button[data-component-type='skill-item'][data-skill-id='skill_bar_button_17']",
      "button[data-component-type='skill-item'][data-input-engine-action-source='actionbar']",
      "button.skill-bar-button",
      "button[data-skill-id='skill_bar_button_17']",
      "button[data-testid*='video']",
      "button[data-testid*='skill']",
      "[role='tab']",
      "button"
    ].join(",")));

    for (const el of knownCandidates) {
      const text = (el.innerText || el.textContent || "").trim();
      const title = (el.getAttribute("title") || "").trim();
      const aria = (el.getAttribute("aria-label") || "").trim();
      if (text.includes(label) || title.includes(label) || aria.includes(label)) {
        return el;
      }
    }

    // 2. 深度检索所有可交互按钮与元素
    const allClickables = querySelectorAllDeep("button, a, div[role='button'], span[role='button'], div[data-testid], [tabindex]");
    for (const el of allClickables) {
      const text = (el.innerText || el.textContent || "").trim();
      const title = (el.getAttribute("title") || "").trim();
      const aria = (el.getAttribute("aria-label") || "").trim();
      if (text === label || title === label || aria === label) {
        return el;
      }
    }
    for (const el of allClickables) {
      const text = (el.innerText || el.textContent || "").trim();
      if (text.includes(label) && text.length <= label.length + 12) {
        return el;
      }
    }

    return null;
  }

  async function executePrepStep(step, durationSec = 5, ratio = "16:9") {
    if (!step) return { ok: true };
    const type = step.type || "click";
    const waitMs = Number.isFinite(step.wait_ms) ? Number(step.wait_ms) : 500;
    const missingResult = (error) => step.optional === true
      ? { ok: true, skipped: true, message: "已跳过可选步骤：" + error }
      : { ok: false, error };

    if (type === "wait") {
      await sleep(waitMs);
      return { ok: true, message: "等待 " + waitMs + "ms" };
    }

    if (type === "sync_duration") {
      const template = step.value || "{seconds}秒";
      const targetStr = template.replace("{seconds}", String(durationSec));
      const el = findModeButton(targetStr, step.selector);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        flash(el);
        const opts = { bubbles: true, cancelable: true, view: window };
        el.dispatchEvent(new MouseEvent("mousedown", opts));
        el.dispatchEvent(new MouseEvent("mouseup", opts));
        el.dispatchEvent(new MouseEvent("click", opts));
        if (typeof el.click === "function") try { el.click(); } catch (_) {}
        await sleep(waitMs);
        return { ok: true, message: "已同步秒数选项「" + targetStr + "」" };
      }
      return missingResult("未找到秒数选项「" + targetStr + "」");
    }

    if (type === "sync_ratio") {
      const targetRatio = step.value ? step.value.replace("{ratio}", ratio) : ratio;
      const el = findModeButton(targetRatio, step.selector);
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        flash(el);
        const opts = { bubbles: true, cancelable: true, view: window };
        el.dispatchEvent(new MouseEvent("mousedown", opts));
        el.dispatchEvent(new MouseEvent("mouseup", opts));
        el.dispatchEvent(new MouseEvent("click", opts));
        if (typeof el.click === "function") try { el.click(); } catch (_) {}
        await sleep(waitMs);
        return { ok: true, message: "已同步画幅选项「" + targetRatio + "」" };
      }
      return missingResult("未找到画幅选项「" + targetRatio + "」");
    }

    // click or select_option
    const targetBtn = findModeButton(step.text_match || step.value || step.label, step.selector);
    if (targetBtn) {
      targetBtn.scrollIntoView({ behavior: "smooth", block: "center" });
      flash(targetBtn);
      const btnName = (targetBtn.innerText || targetBtn.getAttribute("title") || targetBtn.getAttribute("aria-label") || step.label || "按钮").trim().slice(0, 24);
      const opts = { bubbles: true, cancelable: true, view: window };
      targetBtn.dispatchEvent(new MouseEvent("mousedown", opts));
      targetBtn.dispatchEvent(new MouseEvent("mouseup", opts));
      targetBtn.dispatchEvent(new MouseEvent("click", opts));
      if (typeof targetBtn.click === "function") try { targetBtn.click(); } catch (_) {}
      await sleep(waitMs);
      return { ok: true, message: "已执行「" + btnName + "」" };
    }

    return missingResult("页面未找到匹配「" + (step.text_match || step.selector || step.label) + "」的元素");
  }

    function openInPageTheaterPlayer(videoSrc) {
    if (!videoSrc) return;
    let overlay = document.getElementById("__aide_theater_overlay__");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.id = "__aide_theater_overlay__";
      overlay.style.cssText = "position:fixed; top:0; left:0; width:100vw; height:100vh; background:rgba(0,0,0,0.94); z-index:2147483647; display:flex; flex-direction:column; align-items:center; justify-content:center; backdrop-filter:blur(8px);";

      const topBar = document.createElement("div");
      topBar.style.cssText = "position:absolute; top:16px; right:24px; display:flex; gap:12px; z-index:10;";

      const badge = document.createElement("div");
      badge.innerHTML = "✨ AideLink 无水印高清原片";
      badge.style.cssText = "background:#064e3b; color:#34d399; border:1px solid #059669; padding:8px 16px; border-radius:6px; font-size:13px; font-weight:700;";

      const closeBtn = document.createElement("button");
      closeBtn.innerHTML = "✕ 关闭全屏 (ESC)";
      closeBtn.style.cssText = "background:#1e293b; color:#f8fafc; border:1px solid #475569; padding:8px 16px; border-radius:6px; font-size:13px; font-weight:600; cursor:pointer;";
      closeBtn.onclick = () => {
        overlay.style.display = "none";
        const v = document.getElementById("__aide_theater_video__");
        if (v) v.pause();
      };

      topBar.appendChild(badge);
      topBar.appendChild(closeBtn);
      overlay.appendChild(topBar);

      const video = document.createElement("video");
      video.id = "__aide_theater_video__";
      video.controls = true;
      video.autoplay = true;
      video.loop = true;
      video.playsInline = true;
      video.style.cssText = "max-width:92vw; max-height:86vh; border-radius:8px; box-shadow:0 10px 40px rgba(0,0,0,0.8); outline:none; background:#000;";
      overlay.appendChild(video);

      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && overlay.style.display !== "none") {
          overlay.style.display = "none";
          video.pause();
        }
      });

      overlay.onclick = (e) => {
        if (e.target === overlay) {
          overlay.style.display = "none";
          video.pause();
        }
      };

      document.body.appendChild(overlay);
    }

    const video = document.getElementById("__aide_theater_video__");
    if (video) {
      video.src = videoSrc;
      overlay.style.display = "flex";
      video.play().catch(() => {});
      if (typeof video.requestFullscreen === "function") {
        video.requestFullscreen().catch(() => {});
      }
    }
  }

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg.type === "AUTO_HARVEST_STATE") {
      autoHarvestEnabled = msg.enabled === true;
      if (autoHarvestEnabled) startAutoVideoObserver();
      else stopAutoVideoObserver();
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "AUTO_HARVEST_RESULT") {
      if (msg.ok) {
        showToast("✅ " + (msg.message || "视频已自动导入当前分镜"));
      } else if (!msg.skipped) {
        showToast("⚠️ 自动入库失败：" + (msg.error || "未知错误"), true);
      }
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "PLAY_FULLSCREEN_THEATER") {
      openInPageTheaterPlayer(msg.videoSrc);
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "PING") {
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "START_COMPONENT_PICKER") {
      pendingPickerMode = "component";
      sendResponse({ ok: true });
      return true;
    }
    
    if (msg.type === 'START_VIDEO_PICKER') {
      pendingPickerMode = 'video_element';
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === 'START_PREP_PICKER') {
      pendingPickerMode = 'prep_button';
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "START_WEB_PICKER") {
      pendingPickerMode = "web";
      pendingPickerConfig = msg.coordConfig || {};
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "DETECT_PROMPT_INPUT") {
      const input = detectBestPromptInput();
      if (!input) { sendResponse({ ok: false, error: "未找到输入框" }); return true; }
      input.focus();
      const selector = input.matches("input.prompt-input-KcV3eA")
        ? "input.prompt-input-KcV3eA"
        : input.matches("textarea.prompt-textarea-VmuAIn")
          ? "textarea.prompt-textarea-VmuAIn"
          : input.hasAttribute("contenteditable") ? "[contenteditable]:not([contenteditable='false'])" : "[role='textbox']";
      sendResponse({ ok: true, selector, tag: input.tagName.toLowerCase(), placeholder: input.getAttribute("placeholder") || "" });
      return true;
    }
    if (msg.type === "FILL_PROMPT_TO_PAGE") {
      (async () => {
        // 自动顺序执行页面准备动作步骤（如果有）
        if (Array.isArray(msg.prepSteps) && msg.prepSteps.length > 0) {
          for (const step of msg.prepSteps) {
            await executePrepStep(step, msg.durationSec || 5, msg.ratio || "16:9");
          }
        }
        const input = findPromptInput();
        if (!input) {
          sendResponse({ ok: false, error: "未找到网页提示词输入框，请先在页面上点击输入框" });
          return;
        }
        const success = setInputValue(input, msg.prompt || "");
        sendResponse({ ok: success });
      })();
      return true;
    }
    if (msg.type === "EXECUTE_PREP_STEPS") {
      (async () => {
        const steps = Array.isArray(msg.steps) ? msg.steps : [];
        if (!steps.length) {
          sendResponse({ ok: true, message: "步骤列表为空，无需执行" });
          return;
        }
        const results = [];
        for (let i = 0; i < steps.length; i++) {
          const res = await executePrepStep(steps[i], msg.durationSec || 5, msg.ratio || "16:9");
          results.push(res);
          if (!res.ok) {
            sendResponse({ ok: false, stepIndex: i + 1, error: res.error, results });
            return;
          }
        }
        sendResponse({ ok: true, message: "全部 " + steps.length + " 个准备动作步骤已成功按序执行！", results });
      })();
      return true;
    }
    if (msg.type === "SNIFF_VIDEO_ELEMENTS") {
      (async () => {
        const isDoubao = location.hostname.includes("doubao.com") || location.hostname.includes("dola.com");
        const cleanVideos = [];
        if (isDoubao) {
          try {
            await resolvePendingDoubaoVideos();
            const currentVideos = getDoubaoCurrentVideos();
            for (const item of currentVideos) {
              const vid = String(item.vid || "");
              const cleanUrl = doubaoResolvedVideos.get(vid);
              if (cleanUrl) {
                cleanVideos.push({
                  index: cleanVideos.length + 1,
                  src: cleanUrl,
                  width: 1920,
                  height: 1080,
                  duration: 15,
                  isBlob: false,
                  isOri: true,
                  cleanVid: vid,
                  prompt: item.prompt || "",
                  paused: false
                });
              }
            }
          } catch (e) {
            console.warn("[AideLink] 嗅探解析豆包当前对话无水印视频失败:", e);
          }
        }

        const domVideos = Array.from(document.querySelectorAll("video"));
        const domVideoInfos = domVideos.map((v, i) => {
          const src = v.currentSrc || v.src || (v.querySelector("source") && v.querySelector("source").src) || "";
          const rect = v.getBoundingClientRect();
          return {
            index: cleanVideos.length + i + 1,
            src,
            width: Math.round(rect.width),
            height: Math.round(rect.height),
            duration: Math.round((v.duration || 0) * 10) / 10,
            isBlob: src.startsWith("blob:"),
            isOri: src.includes("/ori/") || src.includes("original") || src.includes("raw"),
            paused: v.paused
          };
        });

        // 如果在豆包且当前对话成功解析出无水印原片，则优先以当前对话无水印视频为主
        const allVideos = cleanVideos.length > 0 ? [...cleanVideos, ...domVideoInfos] : domVideoInfos;

        const downloadButtons = Array.from(document.querySelectorAll("button, a")).filter(el => {
          const aria = (el.getAttribute("aria-label") || "").toLowerCase();
          const title = (el.getAttribute("title") || "").toLowerCase();
          const text = (el.innerText || el.textContent || "").toLowerCase();
          return aria.includes("download") || aria.includes("下载") || title.includes("download") || title.includes("下载") || text.includes("下载") || el.hasAttribute("download");
        }).slice(0, 5).map(el => {
          return {
            text: (el.innerText || el.getAttribute("aria-label") || el.getAttribute("title") || "下载").trim().slice(0, 20),
            tag: el.tagName.toLowerCase()
          };
        });

        sendResponse({
          ok: true,
          videoCount: allVideos.length,
          videos: allVideos,
          downloadButtons
        });
      })();
      return true;
    }
    if (msg.type === "TEST_PAGE_PREPARATION") {
      const modeLabel = (msg.mode_label || "").trim();
      const modeSelector = (msg.mode_selector || "").trim();
      if (modeLabel || modeSelector) {
        const targetBtn = findModeButton(modeLabel, modeSelector);
        if (targetBtn) {
          targetBtn.scrollIntoView({ behavior: "smooth", block: "center" });
          flash(targetBtn);
          const btnName = (targetBtn.innerText || targetBtn.getAttribute("title") || targetBtn.getAttribute("aria-label") || modeLabel).trim().slice(0, 24);

          const opts = { bubbles: true, cancelable: true, view: window };
          targetBtn.dispatchEvent(new MouseEvent("mousedown", opts));
          targetBtn.dispatchEvent(new MouseEvent("mouseup", opts));
          targetBtn.dispatchEvent(new MouseEvent("click", opts));
          if (typeof targetBtn.click === "function") {
            try { targetBtn.click(); } catch (_) {}
          }

          sendResponse({ ok: true, message: "已成功定位并点击模式按钮「" + btnName + "」" });
          return true;
        } else {
          sendResponse({ ok: false, error: "页面未找到文字或属性匹配「" + (modeLabel || modeSelector) + "」的按钮" });
          return true;
        }
      }
      sendResponse({ ok: true, message: "未指定模式按钮，无需执行点击" });
      return true;
    }
  });


  // ------------------------------------------------------------
  // 智能输入框多策略自动探测引擎 (DOM结构 + ARIA + 语义属性 + 尺寸评分)
  // ------------------------------------------------------------
  function detectBestPromptInput() {
    // Dreamina 官方提示词输入框的稳定语义/结构选择器，优先于通用评分。
    const isRendered = el => {
      if (!el) return false;
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0
        && style.display !== "none" && style.visibility !== "hidden"
        && Number(style.opacity || 1) > 0;
    };
    // 即梦真实 Prompt 元素。优先使用 placeholder 语义，哈希 class 仅作辅助，
    // 避免页面改版后误选顶部搜索框。
    const jimengCandidates = Array.from(document.querySelectorAll([
      "input.prompt-input-ZAmc58",
      "input.input-GtpbNd",
      "input[placeholder*='输入文字，描述你想创作的画面内容']",
      "input[placeholder*='描述你想创作的画面内容']"
    ].join(",")));
    const jimengInput = jimengCandidates
      .filter(el =>
        isRendered(el)
        && !(typeof el.className === "string" && el.className.includes("collapsed"))
        && (el.getAttribute("placeholder") || "").includes("描述你想创作的画面内容")
      )
      .sort((a, b) => {
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return (br.width * br.height) - (ar.width * ar.height);
      })[0];
    if (jimengInput) {
      return jimengInput;
    }
    // 即梦启动/切换模型时会先渲染 Seedance 临时 textarea。正式 Prompt
    // 出现前不得退回通用评分，否则会稳定聚焦到错误的临时编辑器。
    if (location.hostname === "jimeng.jianying.com" || location.hostname.endsWith(".jimeng.jianying.com")) {
      return null;
    }
    const dreaminaCandidates = Array.from(document.querySelectorAll([
      "input.prompt-input-KcV3eA",
      "input[placeholder='Describe the video you\\'re imagining']",
      "textarea.prompt-textarea-VmuAIn",
      "textarea.lv-textarea.textarea-mt3YJE"
    ].join(",")));
    const dreaminaInput = dreaminaCandidates.find(el =>
      isRendered(el) && (el.getAttribute("placeholder") || "").includes("Describe the video")
    );
    if (dreaminaInput) {
      return dreaminaInput;
    }
    // Dreamina 首屏会短暂渲染一个 0×0 的过渡输入框（Describe your idea）。
    // 正式 Prompt 控件出现前必须继续等待，不能退回通用评分误命中它。
    if (location.hostname === "dreamina.capcut.com") return null;
    // 1. 优先检测当前已有焦点的输入框
    const active = document.activeElement;
    if (active && active.matches && active.matches(AGENT_EDITABLE_SELECTOR)) {
      if (active.offsetWidth > 100 && active.offsetHeight > 20) {
        return active;
      }
    }

    // 2. 收集页面所有可编辑/输入候选元素
    const candidates = querySelectorAllDeep(AGENT_EDITABLE_SELECTOR).filter(el => {
      if (!el || el.offsetParent === null) return false;
      const rect = el.getBoundingClientRect();
      return rect.width >= 120 && rect.height >= 24; // 排除搜索小图标或微型输入框
    });

    if (!candidates.length) return null;

    // 3. 智能评分系统 (寻找最符合 AI 提示词特征的主输入框)
    let bestEl = null;
    let maxScore = -999;

    candidates.forEach(el => {
      let score = 0;
      const ph = (el.getAttribute("placeholder") || "").toLowerCase();
      const aria = (el.getAttribute("aria-label") || "").toLowerCase();
      const cls = (el.className || "").toString().toLowerCase();
      const id = (el.id || "").toLowerCase();
      const rect = el.getBoundingClientRect();

      // 关键词加分
      const keywords = ["prompt", "describe", "story", "video", "generate", "输入", "描述", "提示词", "文案", "画面", "chat", "create"];
      keywords.forEach(kw => {
        if (ph.includes(kw)) score += 50;
        if (aria.includes(kw)) score += 40;
        if (cls.includes(kw) || id.includes(kw)) score += 30;
      });

      // 标签与尺寸加分 (textarea 和 contenteditable 权重大于单行 input)
      if (el.tagName === "TEXTAREA") score += 30;
      if (el.isContentEditable) score += 35;
      score += Math.min(rect.width * rect.height / 1000, 40); // 面积越大权重越高

      // 位置加分 (AI 生成输入框通常位于视口下半部分)
      if (rect.top > window.innerHeight * 0.4) score += 25;

      if (score > maxScore) {
        maxScore = score;
        bestEl = el;
      }
    });

    return bestEl || candidates[0];
  }

  // 网页端收到注入指令时执行精准探测与高亮
    function openInPageTheaterPlayer(videoSrc) {
    if (!videoSrc) return;
    let overlay = document.getElementById("__aide_theater_overlay__");
    if (!overlay) {
      overlay = document.createElement("div");
      overlay.id = "__aide_theater_overlay__";
      overlay.style.cssText = "position:fixed; top:0; left:0; width:100vw; height:100vh; background:rgba(0,0,0,0.94); z-index:2147483647; display:flex; flex-direction:column; align-items:center; justify-content:center; backdrop-filter:blur(8px);";

      const topBar = document.createElement("div");
      topBar.style.cssText = "position:absolute; top:16px; right:24px; display:flex; gap:12px; z-index:10;";

      const badge = document.createElement("div");
      badge.innerHTML = "✨ AideLink 无水印高清原片";
      badge.style.cssText = "background:#064e3b; color:#34d399; border:1px solid #059669; padding:8px 16px; border-radius:6px; font-size:13px; font-weight:700;";

      const closeBtn = document.createElement("button");
      closeBtn.innerHTML = "✕ 关闭全屏 (ESC)";
      closeBtn.style.cssText = "background:#1e293b; color:#f8fafc; border:1px solid #475569; padding:8px 16px; border-radius:6px; font-size:13px; font-weight:600; cursor:pointer;";
      closeBtn.onclick = () => {
        overlay.style.display = "none";
        const v = document.getElementById("__aide_theater_video__");
        if (v) v.pause();
      };

      topBar.appendChild(badge);
      topBar.appendChild(closeBtn);
      overlay.appendChild(topBar);

      const video = document.createElement("video");
      video.id = "__aide_theater_video__";
      video.controls = true;
      video.autoplay = true;
      video.loop = true;
      video.playsInline = true;
      video.style.cssText = "max-width:92vw; max-height:86vh; border-radius:8px; box-shadow:0 10px 40px rgba(0,0,0,0.8); outline:none; background:#000;";
      overlay.appendChild(video);

      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape" && overlay.style.display !== "none") {
          overlay.style.display = "none";
          video.pause();
        }
      });

      overlay.onclick = (e) => {
        if (e.target === overlay) {
          overlay.style.display = "none";
          video.pause();
        }
      };

      document.body.appendChild(overlay);
    }

    const video = document.getElementById("__aide_theater_video__");
    if (video) {
      video.src = videoSrc;
      overlay.style.display = "flex";
      video.play().catch(() => {});
      if (typeof video.requestFullscreen === "function") {
        video.requestFullscreen().catch(() => {});
      }
    }
  }

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg.type === "PLAY_FULLSCREEN_THEATER") {
      openInPageTheaterPlayer(msg.videoSrc);
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "PING") {
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "FILL_PROMPT_TO_PAGE" || msg.type === "INJECT_SHOT_TO_PAGE") {
      const input = detectBestPromptInput();
      if (!input) {
        sendResponse({ ok: false, error: "未能自动识别到当前网页的提示词输入框，请先在页面上点击一下输入框" });
        return true;
      }

      input.scrollIntoView({ behavior: "smooth", block: "center" });
      input.focus();

      // 视觉微闪烁提示用户输入框已被精准锁定
      const origBorder = input.style.border;
      input.style.border = "2px solid #10b981";
      setTimeout(() => input.style.border = origBorder, 1000);

      const promptText = msg.prompt || "";
      setInputValue(input, promptText);

      sendResponse({ ok: true, matched_tag: input.tagName, placeholder: input.placeholder || "" });
      return true;
    }
  });

  // ------------------------------------------------------------
  // AideLink 悬浮窗 -> 本地队列 -> 当前浏览器账号页面
  // 每个目标页由启动 URL 的 hash 绑定 target_id，不依赖窗口坐标。
  // ------------------------------------------------------------
  const WEB_COMMAND_BASE = "http://localhost:5000/api/web-injection";
  let webCommandBusy = false;

  function sendMessageToBackground(msg) {
    return new Promise((resolve, reject) => {
      try {
        chrome.runtime.sendMessage(msg, (response) => {
          const err = chrome.runtime.lastError;
          if (err) {
            reject(new Error(err.message || String(err)));
          } else {
            resolve(response);
          }
        });
      } catch (e) {
        reject(e);
      }
    });
  }

  async function fetchMediaAsFile(imageUrl, fallbackName) {
    let blob = null;
    let mime = "image/png";
    let fileName = fallbackName || "";
    try {
      const res = await sendMessageToBackground({ type: "FETCH_MEDIA_DATA", url: imageUrl });
      if (res && res.ok && res.base64) {
        mime = res.mime || "image/png";
        const binary = atob(res.base64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) {
          bytes[i] = binary.charCodeAt(i);
        }
        blob = new Blob([bytes], { type: mime });
        if (!fileName && res.disposition) {
          const match = res.disposition.match(/filename\*?=['"]?(?:UTF-\d['"]*)?([^;\r\n'"]*)['"]?/i);
          if (match && match[1]) fileName = decodeURIComponent(match[1]);
        }
      }
    } catch (_) {}
    if (!blob) {
      const response = await fetch(imageUrl, { cache: "no-store" });
      if (!response.ok) throw new Error(`读取待派发图片失败 (${response.status}): ${imageUrl}`);
      blob = await response.blob();
      mime = blob.type || "image/png";
    }
    const ext = mime.includes("jpeg") ? "jpg" : (mime.split("/")[1] || "png").split("+")[0];
    if (!fileName) {
      try {
        const urlObj = new URL(imageUrl, location.href);
        const paramPath = urlObj.searchParams.get("path") || urlObj.searchParams.get("file");
        if (paramPath) {
          fileName = decodeURIComponent(paramPath.replace(/\\/g, "/").split("/").pop());
        } else {
          fileName = decodeURIComponent(urlObj.pathname.split("/").pop());
        }
      } catch (_) {}
    }
    if (!fileName || fileName.startsWith("media")) fileName = `reference.${ext}`;
    if (!fileName.includes(".")) fileName = `${fileName}.${ext}`;
    return new File([blob], fileName, { type: mime });
  }

  function getAideLinkTargetId() {
    try {
      const hash = new URLSearchParams((location.hash || "").replace(/^#/, ""));
      const fromUrl = hash.get("aidelink_target") || new URL(location.href).searchParams.get("aidelink_target");
      if (fromUrl) {
        sessionStorage.setItem("aidelink_web_target_id", fromUrl);
        return fromUrl;
      }
      return sessionStorage.getItem("aidelink_web_target_id") || "";
    } catch (_) {
      return "";
    }
  }

  let targetResolvePromise = null;
  let targetResolveAttemptAt = 0;

  async function ensureAideLinkTargetId() {
    const existing = getAideLinkTargetId();
    if (existing) return existing;
    if (targetResolvePromise) return targetResolvePromise;
    if (Date.now() - targetResolveAttemptAt < 3000) return "";
    targetResolveAttemptAt = Date.now();
    targetResolvePromise = (async () => {
      try {
        const response = await sendMessageToBackground({
          type: "WEB_TARGET_RESOLVE",
          url: location.href,
        });
        const targetId = String((response && response.target && response.target.id) || "").trim();
        if (targetId) {
          sessionStorage.setItem("aidelink_web_target_id", targetId);
          return targetId;
        }
      } catch (_) {}
      return "";
    })();
    try {
      return await targetResolvePromise;
    } finally {
      targetResolvePromise = null;
    }
  }

  function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  function detectConfiguredPromptInput(selectors) {
    const matches = [];
    for (const selector of selectors || []) {
      try {
        querySelectorAllDeep(selector).forEach(el => {
          const rect = el.getBoundingClientRect();
          const cls = typeof el.className === "string" ? el.className : "";
          if (rect.width > 0 && rect.height > 0 && !cls.includes("collapsed")) {
            matches.push({ el, area: rect.width * rect.height });
          }
        });
      } catch (_) {}
    }
    matches.sort((a, b) => b.area - a.area);
    return matches[0]?.el || null;
  }

  async function waitForPromptInput(timeoutMs = 30000, selectors = []) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const input = selectors.length
        ? detectConfiguredPromptInput(selectors)
        : detectBestPromptInput();
      if (input) return input;
      await sleep(500);
    }
    return null;
  }

  async function focusPromptInput(input) {
    try {
      // 兼容尚未重载 background.js 的旧插件进程：它会保持消息通道开启但不回包。
      // 最多等待 700ms，DOM 聚焦本身不能被后台响应永久阻塞。
      await Promise.race([
        chrome.runtime.sendMessage({ type: "FOCUS_OWN_TAB" }),
        sleep(700)
      ]);
    } catch (_) {}
    input.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
    input.focus({ preventScroll: true });
    const originalOutline = input.style.outline;
    input.style.outline = "2px solid #10b981";
    setTimeout(() => { input.style.outline = originalOutline; }, 1200);
  }

  async function injectCommandImages(imageUrls, imageNames) {
    const urls = (Array.isArray(imageUrls) ? imageUrls : [imageUrls]).filter(Boolean);
    if (!urls.length) return { requested: false, injected: false, count: 0 };
    const fileInputs = Array.from(document.querySelectorAll("input[type='file']"));
    const imageInputs = fileInputs.filter(el => /image|png|jpe?g|webp/i.test(el.accept || ""));
    const input = (imageInputs.length ? imageInputs : fileInputs)
      .map(el => {
        const rect = (el.parentElement || el).getBoundingClientRect();
        return { el, area: rect.width * rect.height };
      })
      .sort((a, b) => b.area - a.area)[0]?.el;
    if (!input) {
      throw new Error("IMAGE_UPLOAD_CONTROL_UNAVAILABLE");
    }
    const transfer = new DataTransfer();
    for (let i = 0; i < urls.length; i++) {
      const imageUrl = urls[i];
      const fallbackName = (imageNames && imageNames[i]) || `reference_${i + 1}`;
      const file = await fetchMediaAsFile(imageUrl, fallbackName);
      transfer.items.add(file);
    }
    input.files = transfer.files;
    input.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    input.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
    await sleep(1500);
    return { requested: true, injected: true, count: urls.length, fileInputCount: fileInputs.length };
  }

  // 豆包 / Dola 无水印视频直链换取与捕获监听
  const doubaoCapturedVids = [];
  const doubaoResolvedVideos = new Map(); // vid -> main_url
  const capturedVideoKeys = new Set();
  let autoHarvestEnabled = false;
  let autoVideoObserver = null;
  let autoVideoScanTimer = null;

  function captureKey(capture) {
    return String(capture && (capture.vid || capture.video_id || capture.video_url || capture.src) || "").trim();
  }

  function notifyCapturedVideo(capture) {
    if (!autoHarvestEnabled || !capture || !capture.video_url) return;
    const key = captureKey(capture);
    if (!key || capturedVideoKeys.has("reported:" + key)) return;
    capturedVideoKeys.add("reported:" + key);
    void sendMessageToBackground({
      type: "VIDEO_CAPTURED",
      capture: {
        ...capture,
        page_url: location.href,
        platform: getCurrentVideoPlatformName(),
      },
    }).catch(() => {});
  }

  function getCurrentVideoPlatformName() {
    const host = String(location.hostname || "").toLowerCase();
    if (host.includes("doubao.com")) return "豆包 AI (视频生成)";
    if (host.includes("dola.com")) return "Dola AI";
    if (host.includes("jimeng.jianying.com")) return "即梦 AI (国内版)";
    if (host.includes("dreamina.capcut.com")) return "Dreamina (即梦国际版)";
    if (host.includes("pixverse.ai")) return "PixVerse AI";
    if (host.includes("labs.google") || host.includes("flow")) return "Google Flow";
    if (host.includes("gemini.google.com")) return "Google Gemini";
    return host || "当前网页";
  }

  function isSupportedVideoPlatform() {
    const host = String(location.hostname || "").toLowerCase();
    return host.includes("doubao.com") || host.includes("dola.com")
      || host.includes("jimeng.jianying.com") || host.includes("dreamina.capcut.com")
      || host.includes("pixverse.ai") || host.includes("labs.google")
      || host.includes("gemini.google.com") || host === "flow.google" || host.endsWith(".flow.google");
  }

  function initializeDoubaoCaptureBaseline() {
    if (!isDoubaoPage()) return;
    const bridgeData = getCapturedDataFromBridge();
    (Array.isArray(bridgeData.videos) ? bridgeData.videos : []).forEach((item) => {
      const key = captureKey(item);
      if (key) capturedVideoKeys.add(key);
    });
  }

  initializeDoubaoCaptureBaseline();

  window.addEventListener("AIDE_DOUBAO_MEDIA_CAPTURED", (e) => {
    if (e && e.detail && e.detail.type === "video" && e.detail.vid) {
      const detail = { ...e.detail };
      const vid = String(detail.vid);
      if (capturedVideoKeys.has(vid)) return;
      capturedVideoKeys.add(vid);
      doubaoCapturedVids.push(vid);
      console.log("[AideLink] 收到豆包视频捕获事件 vid:", vid);
      // 豆包页面里的 video 常常只是 blob/带水印播放流；先按当前会话
      // 换取 aispace 的 main_url，再交给后台自动入库。
      void fetchDoubaoWatermarkFreeUrl(vid).then((cleanUrl) => {
        if (cleanUrl) notifyCapturedVideo({ ...detail, vid, video_url: cleanUrl, clean_url: cleanUrl, source: "doubao_aispace_raw" });
      }).catch(() => {});
    }
  });

    async function fetchLatestDoubaoCreationVideo() {
    const API_PARAMS = "aid=497858&device_platform=web&samantha_web=1&use-olympus-account=1&version_code=20800&pkg_type=release_version";
    const post = async (path, body = {}) => {
      const res = await fetch(path + "?" + API_PARAMS, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      if (data && data.code !== 0 && data.code !== undefined) {
        throw new Error(data.message || "接口请求异常");
      }
      return data;
    };

    try {
      const homeData = await post("/samantha/aispace/homepage");
      const creationNode = homeData && homeData.data && homeData.data.children && homeData.data.children.find((item) => item.name === "我的创作");
      if (!creationNode || !creationNode.id) return null;

      const nodeData = await post("/samantha/aispace/node_info", {
        node_id: creationNode.id,
        need_full_path: true,
        size: 50,
        sort_param: { need_sort_config: true, sort_order: 1, sort_type: 0 },
      });
      const children = (nodeData && nodeData.data && nodeData.data.children) || [];
      for (const item of children) {
        if (!item || !item.id) continue;
        const itemKey = String(item.key || "");
        if (doubaoResolvedVideos.has(itemKey)) {
          return doubaoResolvedVideos.get(itemKey);
        }
        const downloadData = await post("/samantha/aispace/get_download_info", {
          requests: [{ node_id: item.id }],
        });
        const mainUrl = downloadData && downloadData.data && downloadData.data.download_infos && downloadData.data.download_infos[0] && downloadData.data.download_infos[0].main_url;
        if (mainUrl) {
          doubaoResolvedVideos.set(itemKey || ("node_" + item.id), mainUrl);
          console.log("[AideLink] 成功从豆包创作空间直取最新无水印视频:", mainUrl);
          return mainUrl;
        }
      }
    } catch (e) {
      console.warn("[AideLink] 直取豆包最新创作视频失败:", e);
    }
    return null;
  }

  async function fetchDoubaoWatermarkFreeUrl(vid) {
    if (!vid) return null;
    const strVid = String(vid);
    if (doubaoResolvedVideos.has(strVid)) {
      return doubaoResolvedVideos.get(strVid);
    }
    const origin = location.origin || "https://www.doubao.com";
    const API_PARAMS = "aid=497858&device_platform=web&samantha_web=1&use-olympus-account=1&version_code=20800&pkg_type=release_version";
    const post = async (path, body = {}) => {
      const fullUrl = (path.startsWith("http") ? path : (origin + path)) + "?" + API_PARAMS;
      const res = await fetch(fullUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      if (data && data.code !== 0 && data.code !== undefined) {
        throw new Error(data.message || "接口请求异常");
      }
      return data;
    };

    try {
      const homeData = await post("/samantha/aispace/homepage");
      const creationNode = homeData && homeData.data && homeData.data.children && homeData.data.children.find((item) => item.name === "我的创作");
      if (!creationNode || !creationNode.id) return null;

      const nodeData = await post("/samantha/aispace/node_info", {
        node_id: creationNode.id,
        need_full_path: true,
        size: 50,
        sort_param: { need_sort_config: true, sort_order: 1, sort_type: 0 },
      });
      const children = (nodeData && nodeData.data && nodeData.data.children) || [];
      const videoItem = children.find((item) => String(item.key) === strVid);
      if (!videoItem || !videoItem.id) return null;

      const downloadData = await post("/samantha/aispace/get_download_info", {
        requests: [{ node_id: videoItem.id }],
      });
      const mainUrl = downloadData && downloadData.data && downloadData.data.download_infos && downloadData.data.download_infos[0] && downloadData.data.download_infos[0].main_url;
      if (mainUrl) {
        doubaoResolvedVideos.set(strVid, mainUrl);
        return mainUrl;
      }
    } catch (e) {
      console.warn("[AideLink] 获取豆包无水印视频直链失败:", e);
    }
    return null;
  }

  function getCapturedDataFromBridge() {
    try {
      const bridgeEl = document.getElementById("__aide_doubao_bridge__");
      if (bridgeEl && bridgeEl.dataset && bridgeEl.dataset.captured) {
        return JSON.parse(bridgeEl.dataset.captured);
      }
    } catch (_) {}
    return { videos: [], images: [] };
  }

  function getDoubaoCurrentConversationId() {
    try {
      const url = new URL(location.href);
      const searchId = url.searchParams.get("conversation_id") || url.searchParams.get("id");
      if (searchId) return searchId;
      const pathParts = url.pathname.split("/").filter(Boolean);
      const chatIdx = pathParts.indexOf("chat");
      if (chatIdx !== -1 && pathParts[chatIdx + 1]) {
        return pathParts[chatIdx + 1];
      }
      if (pathParts.length === 1 && pathParts[0] !== "chat") {
        return pathParts[0];
      }
    } catch (_) {}
    return "";
  }

  function getDoubaoCurrentVideos() {
    const currentConvId = getDoubaoCurrentConversationId();
    const bridgeData = getCapturedDataFromBridge();
    const globalVideos = Array.isArray(bridgeData.videos) ? bridgeData.videos : [];
    
    // 优先匹配属于当前对话的视频
    if (currentConvId) {
      const matched = globalVideos.filter((v) => v.conversation_id === currentConvId);
      if (matched.length > 0) {
        return matched.sort((a, b) => Number(b.capturedAt || b.create_time || 0) - Number(a.capturedAt || a.create_time || 0));
      }
    }
    
    // 兜底返回全局最近的视频列表（按捕获时间倒序）
    return globalVideos.slice().sort((a, b) => Number(b.capturedAt || b.create_time || 0) - Number(a.capturedAt || a.create_time || 0));
  }

  async function resolvePendingDoubaoVideos() {
    if (!location.hostname.includes("doubao.com") && !location.hostname.includes("dola.com")) return;
    const currentVideos = getDoubaoCurrentVideos();
    for (const item of currentVideos) {
      const vid = String(item.vid || "");
      if (vid && !doubaoResolvedVideos.has(vid)) {
        await fetchDoubaoWatermarkFreeUrl(vid);
      }
    }
  }

  function collectVideoCandidates(rule) {
    const selectors = Array.isArray(rule.video_selectors) && rule.video_selectors.length
      ? rule.video_selectors
      : ["video"];
    const attribute = rule.video_url_attribute || "currentSrc";
    const candidates = [];

    // 针对豆包平台，优先注入已解析的无水印 MP4 直链
    if (location.hostname.includes("doubao.com") || location.hostname.includes("dola.com")) {
      for (const [vid, rawUrl] of doubaoResolvedVideos.entries()) {
        if (rawUrl) {
          candidates.push({
            vid,
            url: rawUrl,
            source: "doubao_aispace_raw",
            visible: true,
            area: 999999,
            readyState: 4,
          });
        }
      }
    }

    for (const selector of selectors) {
      try {
        document.querySelectorAll(selector).forEach((node) => {
          const url = attribute === "href"
            ? node.href
            : (node[attribute] || node.currentSrc || node.src || "");
          if (!url || String(url).startsWith("blob:")) return;
          const rect = node.getBoundingClientRect();
          candidates.push({
            url: String(url),
            source: "dom",
            visible: rect.width > 0 && rect.height > 0,
            area: Math.max(0, rect.width * rect.height),
            readyState: Number(node.readyState || 0),
          });
        });
      } catch (_) {}
    }
    if (rule.mode === "network_resource") {
      const patterns = Array.isArray(rule.resource_url_patterns) ? rule.resource_url_patterns : [];
      const matches = (url) => !patterns.length || patterns.some((pattern) => String(url).includes(String(pattern)));
      try {
        performance.getEntriesByType("resource").slice().reverse().forEach((entry) => {
          if (entry && entry.name && !String(entry.name).startsWith("blob:") && matches(entry.name)) {
            candidates.push({ url: String(entry.name), source: "performance", visible: false, area: 0, readyState: 0 });
          }
        });
      } catch (_) {}
    }
    const deduped = Array.from(new Map(candidates.map((item) => [item.url, item])).values());
    return deduped.sort((a, b) =>
      Number(b.visible) - Number(a.visible) || b.area - a.area || b.readyState - a.readyState
    );
  }

  async function harvestVideoCommand(command) {
    const rule = command.harvest_rule || {};
    const allowExisting = rule.allow_existing === true;
    const timeoutMs = Math.max(1000, Math.min(3600000, Number(rule.wait_timeout_sec || 180) * 1000));
    const settleMs = Math.max(0, Math.min(30000, Number(rule.settle_ms || 0)));
    await resolvePendingDoubaoVideos();
    const baseline = new Set(collectVideoCandidates(rule).map((item) => item.url));
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      await resolvePendingDoubaoVideos();
      const candidates = collectVideoCandidates(rule);
      const selected = allowExisting ? candidates[0] : candidates.find((item) => !baseline.has(item.url));
      if (selected) {
        if (settleMs) await sleep(settleMs);
        return {
          video_url: selected.url,
          source: selected.source,
          page_url: location.href,
          baseline_count: baseline.size,
        };
      }
      await sleep(500);
    }
    throw new Error(allowExisting ? "当前页面未发现可抓取的视频地址" : "等待新生成视频地址超时");
  }

  function scanNewPageVideos() {
    if (!autoHarvestEnabled || isDoubaoPage()) return;
    document.querySelectorAll("video").forEach((video) => {
      const src = video.currentSrc || video.src || (video.querySelector("source") && video.querySelector("source").src) || "";
      if (!/^https?:\/\//i.test(src)) return;
      const key = captureKey({ video_url: src });
      if (!key || capturedVideoKeys.has(key)) return;
      capturedVideoKeys.add(key);
      const rect = video.getBoundingClientRect();
      notifyCapturedVideo({
        video_url: src,
        src,
        source: "dom",
        width: Math.round(rect.width),
        height: Math.round(rect.height),
        duration: Number.isFinite(video.duration) ? Math.round(video.duration * 10) / 10 : 0,
        isOri: /\/ori\/|original|raw/i.test(src),
      });
    });
  }

  function startAutoVideoObserver() {
    if (!autoHarvestEnabled || !isSupportedVideoPlatform() || autoVideoObserver) return;
    // 页面启动时已有的视频是基线，只处理监听开启后新出现的地址。
    document.querySelectorAll("video").forEach((video) => {
      const src = video.currentSrc || video.src || (video.querySelector("source") && video.querySelector("source").src) || "";
      if (src) capturedVideoKeys.add(captureKey({ video_url: src }));
    });
    autoVideoObserver = new MutationObserver(() => scanNewPageVideos());
    autoVideoObserver.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ["src"] });
    autoVideoScanTimer = setInterval(scanNewPageVideos, 1200);
    console.log("[AideLink] 自动视频监听已启用:", getCurrentVideoPlatformName());
  }

  function stopAutoVideoObserver() {
    if (autoVideoObserver) autoVideoObserver.disconnect();
    autoVideoObserver = null;
    if (autoVideoScanTimer) clearInterval(autoVideoScanTimer);
    autoVideoScanTimer = null;
  }

  async function getCurrentPageVideos() {
    const isDoubao = isDoubaoPage();
    if (isDoubao) await resolvePendingDoubaoVideos();
    let candidates = collectVideoCandidates({ video_selectors: ["video"], video_url_attribute: "currentSrc", mode: "video_src" });
    if (isDoubao) {
      // collectVideoCandidates 还维护着历史解析缓存；悬浮列表只允许
      // 当前会话的 vid，避免再次显示旧对话中的视频。
      const currentVids = new Set(getDoubaoCurrentVideos().map((item) => String(item.vid || "")));
      const clean = candidates.filter((item) => item.source === "doubao_aispace_raw" && currentVids.has(String(item.vid || "")));
      const dom = candidates.filter((item) => item.source !== "doubao_aispace_raw");
      // 同一豆包作品通常同时暴露无水印母版和页面播放流。只要已经
      // 解析到当前会话的母版，就不要把同一作品的播放流重复列出。
      candidates = clean.length ? clean : dom;
    }
    const valid = candidates.filter((item) => item && /^https?:\/\//i.test(item.url || ""));
    if (!valid.length) throw new Error("当前页面未发现可抓取的视频，请等待生成完成");
    return valid;
  }

  async function getCurrentPageVideo() {
    const videos = await getCurrentPageVideos();
    return videos.find((item) => item.source === "doubao_aispace_raw") || videos[0];
  }

  let floatingLastVideoUrl = "";
  let materialImportProjectId = sessionStorage.getItem("aidelink_material_project_id") || "";
  let floatingWidget = null;

  function setFloatingStatus(text, isError = false) {
    if (!floatingWidget) return;
    const status = floatingWidget.shadowRoot && floatingWidget.shadowRoot.getElementById("status");
    if (!status) return;
    status.textContent = text;
    status.style.color = isError ? "#fca5a5" : "#86efac";
  }

  async function captureFromFloatingWidget() {
    try {
      setFloatingStatus("⏳");
      const videos = await getCurrentPageVideos();
      floatingLastVideoUrl = videos[0].url;
      renderFloatingVideoList(videos);
      const panel = floatingWidget && floatingWidget.shadowRoot && floatingWidget.shadowRoot.getElementById("panel");
      if (panel) panel.classList.add("open");
      setFloatingStatus("✅");
    } catch (error) {
      setFloatingStatus("⚠️", true);
      showToast(String(error && error.message || error), true);
    }
  }

  async function harvestFromFloatingWidget(videoUrl = "") {
    try {
      if (videoUrl) floatingLastVideoUrl = videoUrl;
      if (!floatingLastVideoUrl) {
        const selected = await getCurrentPageVideo();
        floatingLastVideoUrl = selected.url;
      }
      setFloatingStatus("⏳");
      const response = await sendMessageToBackground({
        type: "HARVEST_CAPTURED_VIDEO",
        capture: {
          video_url: floatingLastVideoUrl,
          source: "floating_widget",
          page_url: location.href,
          platform: getCurrentVideoPlatformName(),
          project_id: materialImportProjectId,
          import_scope: "unassigned",
        },
      });
      if (!response || !response.ok) throw new Error(response && response.error || "未能导入当前分镜");
      setFloatingStatus("✅");
    } catch (error) {
      setFloatingStatus("⚠️", true);
      showToast(String(error && error.message || error), true);
    }
  }

  function renderFloatingVideoList(videos) {
    if (!floatingWidget) return;
    const shadow = floatingWidget.shadowRoot;
    const list = shadow && shadow.getElementById("video-list");
    if (!list) return;
    list.innerHTML = "";
    videos.forEach((item, index) => {
      const row = document.createElement("div");
      row.className = "video-row";
      const preview = document.createElement("video");
      preview.src = item.url;
      preview.muted = true;
      preview.playsInline = true;
      preview.preload = "metadata";
      preview.title = `视频 ${index + 1}`;
      const actions = document.createElement("div");
      actions.className = "row-actions";
      const play = document.createElement("button");
      play.className = "icon-action";
      play.textContent = "▶";
      play.title = "全屏播放";
      play.setAttribute("aria-label", "全屏播放");
      play.addEventListener("click", () => openInPageTheaterPlayer(item.url));
      const save = document.createElement("button");
      save.className = "icon-action";
      save.textContent = "💾";
      save.title = "导入当前分镜";
      save.setAttribute("aria-label", "导入当前分镜");
      save.addEventListener("click", () => harvestFromFloatingWidget(item.url));
      actions.append(play, save);
      row.append(preview, actions);
      list.appendChild(row);
    });
  }

  function createFloatingCaptureWidget() {
    if (!isSupportedVideoPlatform() || document.getElementById("__aidelink_floating_capture__")) return;
    const host = document.createElement("div");
    host.id = "__aidelink_floating_capture__";
    host.style.cssText = "position:fixed;right:18px;bottom:78px;z-index:2147483646;";
    const shadow = host.attachShadow({ mode: "open" });
    shadow.innerHTML = `
      <style>
        :host { all: initial; }
        * { box-sizing: border-box; font-family: -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }
        .root { position: relative; color: #e2e8f0; user-select: none; }
        .pill, .action { border: 1px solid rgba(96,165,250,.55); color:#e0f2fe; background:rgba(15,23,42,.94); box-shadow:0 6px 22px rgba(0,0,0,.28); cursor:pointer; font-size:12px; font-weight:700; }
        .pill { width:38px; height:38px; padding:0; border-radius:999px; font-size:18px; cursor:grab; touch-action:none; }
        .pill:active { cursor:grabbing; }
        .pill:hover, .action:hover { background:#1e3a8a; }
        .panel { display:none; position:absolute; right:0; bottom:44px; width:220px; max-height:330px; padding:8px; border:1px solid #334155; border-radius:10px; background:rgba(15,23,42,.98); box-shadow:0 12px 30px rgba(0,0,0,.4); }
        .panel.open { display:flex; flex-direction:column; gap:6px; }
        .action { width:100%; border-radius:7px; padding:7px 8px; text-align:left; }
        .status { min-height:16px; padding:0 2px 2px; color:#94a3b8; font-size:13px; text-align:center; }
        .video-list { display:flex; flex-direction:column; gap:6px; max-height:260px; overflow:auto; }
        .video-row { display:flex; align-items:center; gap:6px; padding:4px; border:1px solid #334155; border-radius:7px; background:#0b1220; }
        .video-row video { width:148px; height:84px; object-fit:contain; background:#000; border-radius:4px; }
        .row-actions { display:flex; flex-direction:column; gap:5px; }
        .icon-action { width:30px; height:30px; padding:0; border:1px solid #475569; border-radius:6px; color:#e2e8f0; background:#1e293b; cursor:pointer; font-size:15px; }
        .icon-action:hover { background:#1e40af; }
      </style>
      <div class="root">
        <div class="panel" id="panel">
          <div class="status" id="status" aria-label="状态">🎞️</div>
          <div class="video-list" id="video-list"></div>
          <button class="action" id="capture" title="重新抓取" aria-label="重新抓取">🔄</button>
          <button class="action" id="collapse" title="收起面板" aria-label="收起面板">✕</button>
        </div>
        <button class="pill" id="toggle" title="抓取视频" aria-label="抓取视频">🎞️</button>
      </div>`;
    document.documentElement.appendChild(host);
    floatingWidget = host;
    try {
      const saved = JSON.parse(sessionStorage.getItem("aidelink_floating_position") || "null");
      if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
        host.style.left = `${saved.left}px`;
        host.style.top = `${saved.top}px`;
        host.style.right = "auto";
        host.style.bottom = "auto";
      }
    } catch (_) {}

    let dragState = null;
    let suppressToggleClick = false;
    const toggle = shadow.getElementById("toggle");
    toggle.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      const rect = host.getBoundingClientRect();
      dragState = { startX: event.clientX, startY: event.clientY, left: rect.left, top: rect.top, moved: false };
      toggle.setPointerCapture?.(event.pointerId);
      event.preventDefault();
    });
    toggle.addEventListener("pointermove", (event) => {
      if (!dragState) return;
      const dx = event.clientX - dragState.startX;
      const dy = event.clientY - dragState.startY;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) dragState.moved = true;
      if (!dragState.moved) return;
      const width = host.offsetWidth || 38;
      const height = host.offsetHeight || 38;
      const left = Math.max(4, Math.min(window.innerWidth - width - 4, dragState.left + dx));
      const top = Math.max(4, Math.min(window.innerHeight - height - 4, dragState.top + dy));
      host.style.left = `${left}px`;
      host.style.top = `${top}px`;
      host.style.right = "auto";
      host.style.bottom = "auto";
    });
    toggle.addEventListener("pointerup", () => {
      if (!dragState) return;
      if (dragState.moved) {
        suppressToggleClick = true;
        try { sessionStorage.setItem("aidelink_floating_position", JSON.stringify({ left: host.offsetLeft, top: host.offsetTop })); } catch (_) {}
      }
      dragState = null;
    });

    // 主按钮单击只抓取并显示视频列表；列表中的 ▶ 图标才进入全屏播放。
    toggle.addEventListener("click", () => {
      if (suppressToggleClick) {
        suppressToggleClick = false;
        return;
      }
      const panel = shadow.getElementById("panel");
      if (panel.classList.contains("open")) {
        panel.classList.remove("open");
      } else {
        captureFromFloatingWidget();
      }
    });
    shadow.getElementById("capture").addEventListener("click", captureFromFloatingWidget);
    shadow.getElementById("collapse").addEventListener("click", () => shadow.getElementById("panel").classList.remove("open"));
  }

  function initializeAutoHarvestState() {
    void sendMessageToBackground({ type: "GET_AUTO_HARVEST_STATE" }).then((response) => {
      autoHarvestEnabled = response && response.enabled === true;
      if (autoHarvestEnabled) startAutoVideoObserver();
    }).catch(() => {});
  }

  function isDoubaoPage() {
    const host = String(location.hostname || "").toLowerCase();
    return host === "doubao.com" || host.endsWith(".doubao.com")
      || host === "dola.com" || host.endsWith(".dola.com");
  }

  function visibleButtonText(button) {
    return String((button && (button.innerText || button.textContent)) || "").replace(/\s+/g, "").trim();
  }

  function findDoubaoVideoModeButton() {
    const exactSelectors = [
      "button[data-component-type='skill-item'][data-skill-id='skill_bar_button_17']",
      "button[data-component-type='skill-item'][data-input-engine-action-source='actionbar']",
      "button.skill-bar-button[data-dbx-name='button']"
    ];
    for (const selector of exactSelectors) {
      const button = querySelectorAllDeep(selector).find(el => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && visibleButtonText(el).includes("视频生成");
      });
      if (button) return { button, selector };
    }
    return null;
  }

  function readDoubaoModeSignal(button) {
    const cls = String(button.className || "");
    return button.getAttribute("aria-pressed") === "true"
      || button.getAttribute("data-selected") === "true"
      || button.getAttribute("data-active") === "true"
      || ["active", "selected", "checked"].includes(String(button.getAttribute("data-state") || "").toLowerCase())
      || /(^|\s)(active|selected)(\s|$)/i.test(cls);
  }

  async function ensureDoubaoVideoMode(command) {
    if (String(command.generation_type || "").toLowerCase() !== "video" || !isDoubaoPage()) {
      return { requested: false, sendSafe: true };
    }
    const modeRequired = command.page_prepare && command.page_prepare.mode_required === true;
    const match = findDoubaoVideoModeButton();
    if (!match) {
      return {
        requested: true,
        required: false,
        clicked: false,
        skipped: true,
        label: "视频生成",
        reason: "video_mode_button_unavailable",
        sendSafe: false,
      };
    }
    const { button, selector } = match;
    const alreadyActive = readDoubaoModeSignal(button);
    if (!alreadyActive) {
      button.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
      button.focus({ preventScroll: true });
      button.click();
      await sleep(800);
    }
    const current = findDoubaoVideoModeButton();
    if (!current || visibleButtonText(current.button) !== "视频生成") {
      return {
        requested: true,
        required: false,
        clicked: !alreadyActive,
        skipped: true,
        label: "视频生成",
        selector,
        reason: "video_mode_unconfirmed",
        sendSafe: false,
      };
    }
    return {
      requested: true,
      required: modeRequired,
      clicked: !alreadyActive,
      label: "视频生成",
      selector,
      activeSignal: readDoubaoModeSignal(current.button),
      sendSafe: true,
    };
  }

  async function ensureConfiguredPagePreparation(command) {
    const doubaoMode = await ensureDoubaoVideoMode(command);
    if (doubaoMode.requested) return doubaoMode;

    const prep = command.page_prepare && typeof command.page_prepare === "object"
      ? command.page_prepare
      : {};
    const modeLabel = String(prep.mode_label || "").trim();
    const modeSelector = String(prep.mode_selector || "").trim();
    if (prep.enabled !== true || (!modeLabel && !modeSelector)) {
      return { requested: false, sendSafe: true };
    }

    const result = await executePrepStep({
      type: "click",
      label: modeLabel || "页面模式切换",
      text_match: modeLabel,
      selector: modeSelector,
      wait_ms: Number.isFinite(prep.wait_ms) ? Number(prep.wait_ms) : 500,
      optional: true,
    });
    return {
      requested: true,
      required: prep.mode_required === true,
      clicked: result.ok === true && result.skipped !== true,
      skipped: result.skipped === true,
      label: modeLabel,
      selector: modeSelector,
      reason: result.skipped === true ? "configured_mode_button_unavailable" : "",
      sendSafe: result.skipped !== true,
      message: result.message || "",
    };
  }

  async function executeWebCommand(command) {
    if (command.action === "harvest_video") {
      return harvestVideoCommand(command);
    }
    if (command.project_id) {
      materialImportProjectId = String(command.project_id);
      sessionStorage.setItem("aidelink_material_project_id", materialImportProjectId);
    }
    // A command claimed by this profile must activate its own tab/window.
    // Otherwise focusing the DOM succeeds invisibly while the user remains in
    // whichever Chrome account happened to be foreground.
    await sendMessageToBackground({ type: "FOCUS_OWN_TAB" });
    // Video dispatch is explicitly marked by Aide Video.  Ordinary Doubao
    // conversations and focus tests do not switch modes.
    const videoMode = await ensureConfiguredPagePreparation(command);
    const configuredSelectors = Array.isArray(command.prompt_selectors) ? command.prompt_selectors : [];
    const input = await waitForPromptInput(30000, configuredSelectors);
    if (!input) throw new Error("页面加载完成后仍未找到提示词输入框");
    await focusPromptInput(input);
    const describe = el => ({
      tag: el.tagName.toLowerCase(),
      id: el.id || "",
      className: typeof el.className === "string" ? el.className : "",
      placeholder: el.getAttribute("placeholder") || "",
      role: el.getAttribute("role") || "",
      width: Math.round(el.getBoundingClientRect().width),
      height: Math.round(el.getBoundingClientRect().height)
    });
    if (command.action === "inspect") {
      const candidates = querySelectorAllDeep(AGENT_EDITABLE_SELECTOR)
        .filter(el => el.offsetWidth > 0 && el.offsetHeight > 0).slice(0, 20).map(describe);
      const fileInputs = Array.from(document.querySelectorAll("input[type='file']")).slice(0, 20).map(el => ({
        id: el.id || "",
        className: typeof el.className === "string" ? el.className : "",
        name: el.getAttribute("name") || "",
        accept: el.getAttribute("accept") || "",
        multiple: !!el.multiple,
        parentClassName: el.parentElement && typeof el.parentElement.className === "string" ? el.parentElement.className : "",
        parentText: (el.parentElement && el.parentElement.innerText || "").trim().replace(/\s+/g, " ").slice(0, 160)
      }));
      await focusPromptInput(input);
      return { matched: describe(input), candidates, fileInputs, videoMode };
    }
    if (command.action === "focus") {
      const marker = command.focus_text || "聚焦成功";
      if (!setInputValue(input, marker)) {
        throw new Error("已找到输入框，但聚焦验证文字写入失败");
      }
      await sleep(500);
      const actual = input.isContentEditable
        ? (input.innerText || input.textContent || "")
        : (input.value || "");
      if (actual !== marker) {
        throw new Error(`聚焦验证文字未保留（实际 ${actual.length} 字符）`);
      }
      if (!setInputValue(input, "")) {
        throw new Error("聚焦验证成功，但测试文字清除失败");
      }
      await sleep(120);
      await focusPromptInput(input);
      const cleared = input.isContentEditable
        ? (input.innerText || input.textContent || "")
        : (input.value || "");
      if (cleared.trim() !== "" && input.isContentEditable) {
        input.focus();
        try {
          document.execCommand("selectAll", false, null);
          document.execCommand("delete", false, null);
        } catch (_) {}
        if ((input.innerText || input.textContent || "").trim() !== "") {
          input.innerHTML = "<p><br></p>";
          input.dispatchEvent(new InputEvent("input", { bubbles: true, composed: true, inputType: "deleteContentBackward" }));
          input.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
        }
        await sleep(120);
      }
      const finallyCleared = input.isContentEditable
        ? (input.innerText || input.textContent || "").trim()
        : (input.value || "");
      if (finallyCleared !== "") {
        throw new Error("聚焦验证成功，但输入框仍残留测试文字");
      }
      return {
        focused: true,
        focusTextConfirmed: true,
        focusTextCleared: true,
        ...describe(input),
      };
    }

    const allImageUrls = [];
    if (Array.isArray(command.image_urls) && command.image_urls.length) {
      allImageUrls.push(...command.image_urls);
    } else if (command.image_url) {
      allImageUrls.push(command.image_url);
    }
    const image = await injectCommandImages(allImageUrls, command.image_names || []);
    const prompt = command.prompt || "";
    // 图片上传会触发 Dreamina 重建 Prompt 区域。等待上传状态稳定后再取
    // 新元素，并允许受控组件在一次异步重建后重试，避免写入旧 DOM。
    if (image.requested) await sleep(3200);
    let currentInput = await waitForPromptInput(10000, configuredSelectors) || input;
    let actual = "";
    let promptVerified = !prompt;
    for (let attempt = 0; attempt < 3; attempt++) {
      currentInput = (configuredSelectors.length
        ? detectConfiguredPromptInput(configuredSelectors)
        : detectBestPromptInput()) || currentInput;
      await focusPromptInput(currentInput);

      actual = currentInput.isContentEditable
        ? (currentInput.innerText || currentInput.textContent || "")
        : (currentInput.value || "");

      const cleanActual = actual.replace(/[\r\n\s\u200B-\u200D\uFEFF]/g, "");
      const cleanPrompt = (prompt || "").replace(/[\r\n\s\u200B-\u200D\uFEFF]/g, "");

      if (!prompt || cleanActual === cleanPrompt || (cleanPrompt.length >= 20 && cleanActual.includes(cleanPrompt.slice(0, 30)))) {
        promptVerified = true;
        break;
      }

      if (prompt && !setInputValue(currentInput, prompt)) {
        throw new Error("已找到输入框，但提示词写入失败");
      }
      await sleep(500 + attempt * 500);
      actual = currentInput.isContentEditable
        ? (currentInput.innerText || currentInput.textContent || "")
        : (currentInput.value || "");

      const verifyActual = actual.replace(/[\r\n\s\u200B-\u200D\uFEFF]/g, "");
      if (!prompt || verifyActual === cleanPrompt || (cleanPrompt.length >= 20 && verifyActual.includes(cleanPrompt.slice(0, 30)))) {
        promptVerified = true;
        break;
      }
      await sleep(600);
    }
    const sendSuppressed = (
      videoMode.sendSafe === false
      || (image.requested === true && image.injected !== true)
    );
    if (command.action === "inject_and_send" && !sendSuppressed) {
      currentInput.focus();
      const enterAccepted = currentInput.dispatchEvent(new KeyboardEvent("keydown", {
        key: "Enter", code: "Enter", keyCode: 13, which: 13,
        bubbles: true, cancelable: true, composed: true, isComposing: false
      }));
      let sendMethod = enterAccepted ? "enter" : "";
      if (!sendMethod) {
        const buttons = Array.from(document.querySelectorAll("button, [role='button']"));
        const button = buttons.find(el => {
          const text = `${el.getAttribute("aria-label") || ""} ${el.innerText || ""}`.toLowerCase();
          return /发送|生成|generate|create|submit|send/.test(text) && !el.disabled;
        });
        if (button) {
          button.click();
          sendMethod = "click";
        }
      }
      if (!sendMethod) throw new Error("已写入提示词，但未找到可用的生成/发送按钮");
    }
    return {
      focused: true,
      promptInjected: promptVerified,
      image,
      videoMode,
      pagePreparation: videoMode,
      sendSuppressed,
      sendSuppressedReason: sendSuppressed
        ? (
            image.requested === true && image.injected !== true
              ? "图片上传控件不可用，提示词已注入但未自动发送"
              : "页面准备条件未满足，内容已注入但未自动发送"
          )
        : "",
      tag: currentInput.tagName.toLowerCase(),
      placeholder: currentInput.getAttribute("placeholder") || ""
    };
  }

  async function reportWebCommandResult(command, ok, details, error) {
    try {
      const resp = await sendMessageToBackground({
        type: "WEB_COMMAND_RESULT",
        command_id: command.id,
        ok: !!ok,
        details: details || {},
        error: error ? String(error.message || error) : null,
      });
      if (resp && resp.ok === true) return;
    } catch (_) {}
    try {
      await fetch(`${WEB_COMMAND_BASE}/result`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: command.id,
          ok,
          ...(ok ? { details: details || {} } : { error: String(error && error.message || error) })
        })
      });
    } catch (_) {}
  }

  function runHarvestCommandInBackground(command) {
    // harvest_video may wait minutes for a newly generated <video>.  It must
    // not hold webCommandBusy, otherwise the inject/send command that creates
    // that video can never be claimed by this page.
    void executeWebCommand(command)
      .then(async (details) => {
        await reportWebCommandResult(command, true, details);
        showToast("AideLink 已抓取页面视频");
      })
      .catch(async (error) => {
        try {
          await reportWebCommandResult(command, false, undefined, error);
        } catch (_) {}
        showToast(String(error && error.message || error), true);
      });
  }

  let webCommandPageId = "";
  let targetIdentitySynced = "";

  async function getWebCommandPageId() {
    if (webCommandPageId) return webCommandPageId;
    try {
      const result = await chrome.runtime.sendMessage({ type: "GET_WEB_PAGE_ID" });
      if (result && result.ok && result.page_id) {
        webCommandPageId = String(result.page_id);
      }
    } catch (_) {}
    return webCommandPageId;
  }

  async function pollWebCommand() {
    const targetId = await ensureAideLinkTargetId();
    if (targetId && targetIdentitySynced !== targetId) {
      try {
        const synced = await sendMessageToBackground({
          type: "WEB_TARGET_REGISTER",
          target: {
            id: targetId,
            preserve_existing_account: true,
            name: "",
            window_title: document.title || "",
            launch_url: location.href,
            url: location.href,
          },
        });
        if (synced && synced.ok) targetIdentitySynced = targetId;
      } catch (_) {}
    }
    if (webCommandBusy) return;
    const pageId = await getWebCommandPageId();
    if (!targetId && !pageId) return;
    webCommandBusy = true;
    let command = null;
    try {
      const params = {
        protocol: "5",
        extension_version: CONTENT_SCRIPT_VERSION,
        target_id: targetId,
        page_id: pageId,
        page_url: location.href,
        page_title: document.title || "",
      };
      let payload = null;
      try {
        payload = await sendMessageToBackground({
          type: "WEB_COMMAND_NEXT",
          params,
        });
      } catch (_) {
        const q = new URLSearchParams(params);
        const next = await fetch(`${WEB_COMMAND_BASE}/next?${q.toString()}`, { cache: "no-store" });
        if (next.ok) payload = await next.json().catch(() => ({}));
      }
      if (!payload || !payload.ok) return;
      command = payload.command || null;
      if (!command) return;
      if (command.action === "harvest_video") {
        runHarvestCommandInBackground(command);
        showToast("AideLink 已开始监听页面视频");
        return;
      }
      const details = await executeWebCommand(command);
      await reportWebCommandResult(command, true, details);
      showToast(command.action === "focus" ? "AideLink 已聚焦输入框" : "AideLink 已派发图文");
    } catch (error) {
      if (command && command.id) {
        try {
          await reportWebCommandResult(command, false, undefined, error);
        } catch (_) {}
        showToast(String(error && error.message || error), true);
      }
    } finally {
      webCommandBusy = false;
    }
  }

  createFloatingCaptureWidget();
  initializeAutoHarvestState();

  setInterval(pollWebCommand, 900);
  setTimeout(pollWebCommand, 300);

})();
