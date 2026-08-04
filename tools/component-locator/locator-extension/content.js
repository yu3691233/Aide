(function () {
  "use strict";

  let hoveredEl = null;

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

  // Ctrl+Click 收集元素
  document.addEventListener("click", function (e) {
    if (!e.ctrlKey) return;
    e.preventDefault();
    e.stopPropagation();
    const info = collectInfo(e.target);
    flash(e.target);
    chrome.runtime.sendMessage({ type: "ELEMENT_COLLECTED", data: info });
  }, true);

  // Ctrl 按住时悬停高亮
  document.addEventListener("keydown", function (e) {
    if (e.key === "Control") {
      document.body.style.cursor = "crosshair";
    }
  });

  document.addEventListener("keyup", function (e) {
    if (e.key === "Control") {
      document.body.style.cursor = "";
      if (hoveredEl) {
        hoveredEl.classList.remove("aidelink-locator-highlight");
        hoveredEl = null;
      }
    }
  });

  // 按住 Ctrl 时悬停高亮
  document.addEventListener("mouseover", function (e) {
    if (!e.ctrlKey) return;
    if (hoveredEl) hoveredEl.classList.remove("aidelink-locator-highlight");
    hoveredEl = e.target;
    hoveredEl.classList.add("aidelink-locator-highlight");
  });

  document.addEventListener("mouseout", function (e) {
    if (hoveredEl) {
      hoveredEl.classList.remove("aidelink-locator-highlight");
      hoveredEl = null;
    }
  });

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
        ".ProseMirror[contenteditable='true']",
        'textarea[data-testid="chat-input"]',
        "[contenteditable='true']",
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
})();
