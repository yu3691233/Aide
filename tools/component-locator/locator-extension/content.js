(function () {
  "use strict";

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
        coord_mode_x: pendingPickerConfig.coordModeX || "percent",
        margin_edge_x: pendingPickerConfig.marginEdgeX || "left",
        coord_mode_y: pendingPickerConfig.coordModeY || "percent",
        margin_edge_y: pendingPickerConfig.marginEdgeY || "top",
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

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg.type === "START_COMPONENT_PICKER") {
      pendingPickerMode = "component";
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
      const input = findPromptInput();
      if (!input) {
        sendResponse({ ok: false, error: "未找到网页提示词输入框，请先在页面上点击输入框" });
        return true;
      }
      const success = setInputValue(input, msg.prompt || "");
      sendResponse({ ok: success });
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
  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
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
      throw new Error("页面尚未提供图片上传控件，未派发图片");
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

  window.addEventListener("AIDE_DOUBAO_MEDIA_CAPTURED", (e) => {
    if (e && e.detail && e.detail.type === "video" && e.detail.vid) {
      const vid = String(e.detail.vid);
      if (!doubaoCapturedVids.includes(vid)) {
        doubaoCapturedVids.push(vid);
        console.log("[AideLink] 收到豆包视频捕获事件 vid:", vid);
      }
    }
  });

  async function fetchDoubaoWatermarkFreeUrl(vid) {
    if (!vid) return null;
    const strVid = String(vid);
    if (doubaoResolvedVideos.has(strVid)) {
      return doubaoResolvedVideos.get(strVid);
    }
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
      const videoItem = nodeData && nodeData.data && nodeData.data.children && nodeData.data.children.find((item) => String(item.key) === strVid);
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

  async function resolvePendingDoubaoVideos() {
    if (!location.hostname.includes("doubao.com") && !location.hostname.includes("dola.com")) return;
    const globalVids = (window.__DOUBAO_CAPTURED__ && Array.isArray(window.__DOUBAO_CAPTURED__.videos))
      ? window.__DOUBAO_CAPTURED__.videos.map((v) => String(v.vid))
      : [];
    const allVids = Array.from(new Set([...doubaoCapturedVids, ...globalVids]));
    for (const vid of allVids) {
      if (!doubaoResolvedVideos.has(vid)) {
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

  function isDoubaoPage() {
    const host = String(location.hostname || "").toLowerCase();
    return host === "doubao.com" || host.endsWith(".doubao.com")
      || host === "dola.com" || host.endsWith(".dola.com");
  }

  function visibleButtonText(button) {
    return String((button && (button.innerText || button.textContent)) || "").replace(/\s+/g, "").trim();
  }

  function readPageOptionActiveSignal(button) {
    const cls = String(button.className || "");
    return button.getAttribute("aria-pressed") === "true"
      || button.getAttribute("data-selected") === "true"
      || button.getAttribute("data-active") === "true"
      || ["active", "selected", "checked"].includes(String(button.getAttribute("data-state") || "").toLowerCase())
      || /(^|\s)(active|selected)(\s|$)/i.test(cls);
  }

  function findVisiblePageControl(label, selector, root) {
    const scope = root || document;
    const normalizedLabel = String(label || "").trim().replace(/\s+/g, " ");
    if (selector) {
      const selected = querySelectorAllDeep(selector).find(el => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0
          && (!normalizedLabel || visibleButtonText(el).replace(/\s+/g, " ").includes(normalizedLabel));
      });
      if (selected) return { control: selected, selector };
    }
    const candidates = scope === document
      ? querySelectorAllDeep("button, [role='button'], [role='option'], option")
      : Array.from(scope.querySelectorAll("button, [role='button'], [role='option'], option"));
    const exact = candidates.find(el => {
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0
        && visibleButtonText(el).trim().replace(/\s+/g, " ") === normalizedLabel;
    });
    return exact ? { control: exact, selector: "text:" + normalizedLabel } : null;
  }

  function setPageControlValue(control, seconds, displayText) {
    if (!control) return false;
    const value = String(seconds);
    if (control.tagName === "SELECT") {
      const options = Array.from(control.options || []);
      const match = options.find(option => String(option.value) === value || String(option.textContent || "").trim() === displayText);
      if (!match) return false;
      control.value = match.value;
    } else if (control.tagName === "INPUT") {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      if (setter) setter.call(control, value);
      else control.value = value;
    } else {
      return false;
    }
    control.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
    control.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
    return true;
  }

  async function preparePageBeforeDispatch(command) {
    if (String(command.generation_type || "").toLowerCase() !== "video") return { requested: false };
    const configured = command.page_prepare && typeof command.page_prepare === "object" ? command.page_prepare : {};
    const legacyDoubao = isDoubaoPage() && configured.configured !== true;
    if (configured.enabled !== true && !legacyDoubao) return { requested: false };

    const modeLabel = String(configured.mode_label || (legacyDoubao ? "视频生成" : "")).trim();
    const modeSelector = String(configured.mode_selector || "").trim();
    const waitMs = Math.max(0, Math.min(30000, Number(configured.wait_ms ?? (legacyDoubao ? 800 : 500)) || 0));
    const details = { requested: true, mode: null, duration: null };

    if (modeLabel || modeSelector) {
      const match = findVisiblePageControl(modeLabel, modeSelector);
      if (!match) throw new Error(`页面未找到派发前模式入口“${modeLabel || modeSelector}”，已阻止派发`);
      const alreadyActive = readPageOptionActiveSignal(match.control);
      if (!alreadyActive) {
        match.control.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
        match.control.focus({ preventScroll: true });
        match.control.click();
        if (waitMs) await sleep(waitMs);
      }
      details.mode = { label: modeLabel, selector: match.selector, clicked: !alreadyActive, activeSignal: readPageOptionActiveSignal(match.control) };
    }

    const durationMode = String(configured.duration_mode || "none").toLowerCase();
    const requestedSeconds = Number(command.requested_duration_sec || 0);
    if (durationMode !== "none" && requestedSeconds > 0) {
      const template = String(configured.duration_template || "{seconds}秒");
      const displayText = template.replaceAll("{seconds}", String(requestedSeconds));
      const durationSelector = String(configured.duration_selector || "").trim();
      if (durationMode === "select") {
        const control = durationSelector ? querySelectorAllDeep(durationSelector).find(el => {
          const rect = el.getBoundingClientRect();
          return rect.width > 0 && rect.height > 0;
        }) : null;
        if (!setPageControlValue(control, requestedSeconds, displayText)) {
          throw new Error(`页面未找到可写入的秒数控件“${durationSelector || displayText}”，已阻止派发`);
        }
        details.duration = { mode: durationMode, seconds: requestedSeconds, selector: durationSelector };
      } else {
        const match = findVisiblePageControl(displayText, durationSelector);
        if (!match) throw new Error(`页面未找到秒数选项“${displayText}”，已阻止派发`);
        if (!readPageOptionActiveSignal(match.control)) {
          match.control.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
          match.control.click();
          if (waitMs) await sleep(waitMs);
        }
        details.duration = { mode: durationMode, seconds: requestedSeconds, label: displayText, selector: match.selector };
      }
    }
    return details;
  }

  async function executeWebCommand(command) {
    if (command.action === "harvest_video") {
      return harvestVideoCommand(command);
    }
    // Video dispatch is explicitly marked by Aide Video.  Ordinary Doubao
    // conversations and focus tests do not switch modes.
    const pagePreparation = await preparePageBeforeDispatch(command);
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
      return { matched: describe(input), candidates, fileInputs, pagePreparation };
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
      if (cleared !== "") {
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
        break;
      }
      await sleep(600);
    }
    if (command.action === "inject_and_send") {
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
      promptInjected: !prompt || actual === prompt,
      image,
      pagePreparation,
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
    if (webCommandBusy) return;
    const pageId = await getWebCommandPageId();
    if (!targetId && !pageId) return;
    webCommandBusy = true;
    let command = null;
    try {
      const params = {
        protocol: "5",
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

  setInterval(pollWebCommand, 900);
  setTimeout(pollWebCommand, 300);

})();
