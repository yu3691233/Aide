(function () {
  "use strict";
  const SERVER = "http://localhost:5000";
  let collected = [];
  let selectedIndex = -1;
  let response = null;
  let selectedCandidate = 0;

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  const manifest = chrome.runtime.getManifest ? chrome.runtime.getManifest() : null;
  if ($("extensionVersion") && manifest) {
    $("extensionVersion").textContent = `AideLink · v${manifest.version}`;
  }

  function itemName(item) { return item.componentName || item.ariaLabel || item.text || item.id || item.componentType || "界面组件"; }
  function itemLocation(item) { return ["Web", item.pageTitle, item.location, itemName(item)].filter(Boolean).join(" · "); }

  function renderList() {
    $("count").textContent = collected.length;
    if (!collected.length) {
      $("collectedList").innerHTML = '<div class="empty">尚未选择网页组件</div>';
      selectItem(-1);
      return;
    }
    $("collectedList").innerHTML = collected.map((item, i) => `
      <div class="item ${i === selectedIndex ? "selected" : ""}" data-index="${i}">
        <div class="item-title">${esc(itemName(item))}</div>
        <div class="item-meta">${esc([item.componentType, item.location, item.pageTitle].filter(Boolean).join(" · "))}</div>
      </div>`).join("");
    document.querySelectorAll(".item").forEach((el) => el.addEventListener("click", () => selectItem(Number(el.dataset.index))));
    if (selectedIndex < 0 || selectedIndex >= collected.length) selectItem(collected.length - 1);
  }

  function selectItem(index) {
    selectedIndex = index;
    const item = collected[index];
    $("componentSummary").textContent = item ? itemLocation(item) : "请先在网页中选择组件";
    $("componentName").value = item ? itemName(item) : "";
    document.querySelectorAll(".item").forEach((el) => el.classList.toggle("selected", Number(el.dataset.index) === index));
  }

  function detectPrompt() {
    $("status").textContent = "正在检测当前网页输入框…";
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
      const tab = tabs && tabs[0];
      if (!tab || !tab.id) { $("status").textContent = "未找到当前网页"; return; }
      chrome.tabs.sendMessage(tab.id, { type: "DETECT_PROMPT_INPUT" }, (result) => {
        if (chrome.runtime.lastError || !result || !result.ok) {
          $("status").textContent = "未检测到输入框，请确认当前页面已加载并刷新后重试";
          return;
        }
        collected.push({ componentName: "网页提示词输入框", componentType: result.tag || "textarea", tag: result.tag || "", cssSelector: result.selector || "textarea", placeholder: result.placeholder || "", pageTitle: tab.title || "", url: tab.url || "", location: "Web" });
        renderList();
        selectItem(collected.length - 1);
        $("status").textContent = "已检测：" + (result.selector || "textarea") + (result.placeholder ? "（" + result.placeholder + "）" : "");
      });
    });
  }

  function requestBody() {
    const item = collected[selectedIndex] || {};
    let urlPath = "";
    try { urlPath = new URL(item.url || "").pathname; } catch (_) {}
    return {
      task_type: $("taskType").value,
      user_text: $("userText").value.trim(),
      component: {
        platform: "Web",
        name: $("componentName").value.trim() || itemName(item),
        type: item.componentType || item.tag || "界面组件",
        page: item.pageTitle || "",
        location: item.location || "",
        technical: { tag: item.tag || "", id: item.id || "", role: item.role || "", selector: item.cssSelector || "", url_path: urlPath }
      }
    };
  }

  async function generate() {
    if (selectedIndex < 0) { $("status").textContent = "请先 Ctrl+点击一个网页组件"; return; }
    if (!$("userText").value.trim()) { $("status").textContent = "请补充几个字说明问题或需求"; return; }
    $("generateBtn").disabled = true;
    $("status").textContent = "正在生成…";
    try {
      const r = await fetch(`${SERVER}/api/prompt/compose`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(requestBody()) });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      response = await r.json();
      selectedCandidate = 0;
      renderResult();
      $("status").textContent = response.used_ai ? "已由 Aide 生成" : "AI 暂不可用，已使用基础模板";
    } catch (e) {
      $("status").textContent = `无法连接 AideLink 服务：${e.message}`;
    } finally {
      $("generateBtn").disabled = false;
    }
  }

  function renderResult() {
    if (!response) return;
    $("result").style.display = "block";
    $("typeBadge").textContent = response.task_type_label;
    $("difficultyBadge").textContent = response.difficulty_label;
    $("candidates").innerHTML = (response.candidates || []).map((c, i) => `
      <div class="candidate ${i === selectedCandidate ? "selected" : ""}" data-index="${i}"><strong>${esc(c.title)}</strong><small>${esc(c.understanding)}</small></div>`).join("");
    document.querySelectorAll(".candidate").forEach((el) => el.addEventListener("click", () => { selectedCandidate = Number(el.dataset.index); renderResult(); }));
    const candidate = response.candidates[selectedCandidate] || { prompt: response.prompt };
    $("prompt").textContent = candidate.prompt || "";
  }

  async function copyPrompt() {
    const text = $("prompt").textContent;
    if (!text) return;
    await navigator.clipboard.writeText(text);
    $("status").textContent = "提示词已复制，可直接粘贴到 IDE";
  }

  const AUTO_SETTINGS_DEFAULTS = {
    autoDispatch: false,
    autoSendReceipt: false,
    autoSendOnSuccess: false,
    autoSendOnFailure: false,
  };

  function renderTaskPackageStatus() {
    chrome.storage.local.get(
      ["aidelinkTaskLastSuccess", "aidelinkTaskLastError"],
      (data) => {
        const el = $("taskStatus");
        if (!el) return;
        if (data.aidelinkTaskLastSuccess) {
          const s = data.aidelinkTaskLastSuccess;
          el.textContent =
            `最近任务包：已创建 task_id=${s.task_id}` +
            `${s.duplicate ? "（重复已去重）" : ""} ` +
            `${new Date(s.at).toLocaleTimeString()}`;
          el.className = "task-status ok";
        } else if (data.aidelinkTaskLastError) {
          const e = data.aidelinkTaskLastError;
          el.textContent =
            `最近任务包：失败 ${e.error} ${new Date(e.at).toLocaleTimeString()}`;
          el.className = "task-status err";
        }
      }
    );
  }

  function updateAutoSubState() {
    const enabled = $("autoSendReceipt").checked;
    $("autoSendOnSuccess").disabled = !enabled;
    $("autoSendOnFailure").disabled = !enabled;
  }

  function saveSettings() {
    chrome.storage.local.set({
      aidelinkSettings: {
        autoDispatch: $("autoDispatch").checked,
        autoSendReceipt: $("autoSendReceipt").checked,
        autoSendOnSuccess: $("autoSendOnSuccess").checked,
        autoSendOnFailure: $("autoSendOnFailure").checked,
      },
    });
  }

  function loadSettings() {
    chrome.storage.local.get("aidelinkSettings", (data) => {
      const s = Object.assign({}, AUTO_SETTINGS_DEFAULTS, data.aidelinkSettings || {});
      $("autoDispatch").checked = !!s.autoDispatch;
      $("autoSendReceipt").checked = !!s.autoSendReceipt;
      $("autoSendOnSuccess").checked = !!s.autoSendOnSuccess;
      $("autoSendOnFailure").checked = !!s.autoSendOnFailure;
      updateAutoSubState();
    });
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === "ELEMENT_COLLECTED") {
      collected.push(msg.data);
      if (collected.length > 20) collected = collected.slice(-20);
      selectedIndex = collected.length - 1;
      chrome.storage.local.set({ collected });
      renderList();
    } else if (msg.type === "TASK_PACKAGE_STATUS") {
      renderTaskPackageStatus();
    }
  });
  chrome.storage.local.get("collected", (data) => { collected = data.collected || []; selectedIndex = collected.length - 1; renderList(); });
  renderTaskPackageStatus();
  if ($("clearBtn")) $("clearBtn").addEventListener("click", () => { collected = []; selectedIndex = -1; response = null; if ($("result")) $("result").style.display = "none"; chrome.storage.local.set({ collected: [] }); renderList(); });
  if ($("generateBtn")) $("generateBtn").addEventListener("click", generate);
  if ($("detectPromptBtn")) $("detectPromptBtn").addEventListener("click", detectPrompt);
  if ($("regenerateBtn")) $("regenerateBtn").addEventListener("click", generate);
  if ($("copyBtn")) $("copyBtn").addEventListener("click", copyPrompt);
  if ($("autoDispatch")) $("autoDispatch").addEventListener("change", saveSettings);
  if ($("autoSendReceipt")) $("autoSendReceipt").addEventListener("change", () => {
    updateAutoSubState();
    saveSettings();
  });
  if ($("autoSendOnSuccess")) $("autoSendOnSuccess").addEventListener("change", saveSettings);
  if ($("autoSendOnFailure")) $("autoSendOnFailure").addEventListener("change", saveSettings);
  loadSettings();

  // ------------------------------------------------------------
  // 三模式侧边栏：组件助手、网页助手、视频助手
  // ------------------------------------------------------------
  const tabLocatorBtn = $("tabLocatorBtn");
  const tabWebBtn = $("tabWebBtn");
  const tabVideoBtn = $("tabVideoBtn");
  const paneLocator = $("paneLocator");
  const paneWeb = $("paneWeb");
  const paneVideo = $("paneVideo");
  const refreshMediaBtn = $("refreshMediaBtn");
  const mediaList = $("mediaList");
  const mediaStatus = $("mediaStatus");
  const webAssistantToggle = $("webAssistantToggle");
  const webAssistantStatus = $("webAssistantStatus");
  const startComponentPickerBtn = $("startComponentPickerBtn");
  const startWebPickerBtn = $("startWebPickerBtn");
  const coordFields = ["coordModeX", "marginEdgeX", "coordModeY", "marginEdgeY"];

  function activatePane(button, pane) {
    [tabLocatorBtn, tabWebBtn, tabVideoBtn].forEach((item) => item && item.classList.remove("active"));
    [paneLocator, paneWeb, paneVideo].forEach((item) => item && item.classList.remove("active"));
    if (button) button.classList.add("active");
    if (pane) pane.classList.add("active");
  }

  chrome.storage.local.get("aidelinkCoordinateConfig", (data) => {
    const config = data.aidelinkCoordinateConfig || {};
    coordFields.forEach((id) => { if ($(id) && config[id]) $(id).value = config[id]; });
  });
  coordFields.forEach((id) => {
    if ($(id)) $(id).addEventListener("change", () => {
      const config = {};
      coordFields.forEach((field) => { if ($(field)) config[field] = $(field).value; });
      chrome.storage.local.set({ aidelinkCoordinateConfig: config });
    });
  });

  function readCoordinateConfig() {
    const config = {};
    coordFields.forEach((id) => { if ($(id)) config[id] = $(id).value; });
    return config;
  }

  async function startPicker(messageType, statusText) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    chrome.tabs.sendMessage(tab.id, {
      type: messageType,
      coordConfig: messageType === "START_WEB_PICKER" ? readCoordinateConfig() : undefined,
    }, (response) => {
      if (chrome.runtime.lastError) {
        if (webAssistantStatus) webAssistantStatus.textContent = "当前页面未加载插件，请刷新页面后重试";
        return;
      }
      if (response && response.ok && webAssistantStatus) webAssistantStatus.textContent = statusText;
    });
  }

  function sendRuntimeMessage(message) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage(message, (response) => {
        const error = chrome.runtime.lastError;
        if (error) reject(new Error(error.message || String(error)));
        else resolve(response);
      });
    });
  }

  function sendTabMessage(tabId, message) {
    return new Promise((resolve, reject) => {
      chrome.tabs.sendMessage(tabId, message, (response) => {
        const error = chrome.runtime.lastError;
        if (error) reject(new Error(error.message || String(error)));
        else resolve(response);
      });
    });
  }

  if (startComponentPickerBtn) startComponentPickerBtn.addEventListener("click", () => startPicker("START_COMPONENT_PICKER", "请点击网页组件"));
  if (startWebPickerBtn) startWebPickerBtn.addEventListener("click", () => {
    if (!webAssistantToggle || !webAssistantToggle.checked) {
      if (webAssistantStatus) webAssistantStatus.textContent = "请先打开网页助手通信开关";
      return;
    }
    startPicker("START_WEB_PICKER", "请点击网页输入框");
  });
  if (webAssistantToggle) {
    chrome.storage.local.get("aidelinkWebAssistantEnabled", (data) => {
      webAssistantToggle.checked = data.aidelinkWebAssistantEnabled === true;
      if (webAssistantStatus) webAssistantStatus.textContent = webAssistantToggle.checked ? "网页助手已启用：Shift + Alt + 点击输入框" : "网页助手默认关闭";
    });
    webAssistantToggle.addEventListener("change", () => {
      const enabled = webAssistantToggle.checked;
      chrome.storage.local.set({ aidelinkWebAssistantEnabled: enabled });
      if (webAssistantStatus) webAssistantStatus.textContent = enabled ? "网页助手已启用：Shift + Alt + 点击输入框" : "网页助手已关闭，不会后台轮询网页指令";
    });
  }

  if (tabLocatorBtn) tabLocatorBtn.addEventListener("click", () => activatePane(tabLocatorBtn, paneLocator));
  if (tabWebBtn) tabWebBtn.addEventListener("click", () => activatePane(tabWebBtn, paneWeb));
  if (tabVideoBtn) tabVideoBtn.addEventListener("click", () => { activatePane(tabVideoBtn, paneVideo); loadMediaTasks(); });

  if (refreshMediaBtn) {
    refreshMediaBtn.addEventListener("click", () => loadMediaTasks());
  }

  // 视频助手是当前主流程，打开侧边栏后直接加载排队中的分镜任务。
  loadMediaTasks();

  async function loadMediaTasks() {
    mediaStatus.textContent = "正在拉取分镜任务...";
    try {
      const res = await fetch(SERVER + "/api/floating-window/bootstrap");
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      const allTasks = data.tasks || [];
      const shotTasks = allTasks.filter(t => t.task_type === "media_shot" || (t.metadata && t.metadata.task_type === "media_shot"));

      if (!shotTasks.length) {
        mediaList.innerHTML = '<div class="empty">暂无排队中的分镜任务。<br><span style="font-size:11px;color:#6e7681;">在 Codex 会话中使用 $aide-video 即可自动生成并推入分镜任务。</span></div>';
        mediaStatus.textContent = "";
        return;
      }

      mediaList.innerHTML = shotTasks.map((t, idx) => {
        const meta = t.metadata || {};
        const title = t.title || ("Shot " + (idx + 1));
        const dialogue = t.dialogue || meta.dialogue || "";
        const prompt = t.prompt || meta.prompt || "";
        const imagePath = t.image_path || meta.image_path || "";
        const taskId = t.id || t.task_id || "";

        return '<div class="media-card" data-task-id="' + esc(taskId) + '">' +
            '<div class="media-card-title">' +
              '<span>' + esc(title) + '</span>' +
              '<span style="font-size:11px;color:#8b949e;">#' + (idx + 1) + '</span>' +
            '</div>' +
            (dialogue ? '<div class="media-card-dialogue">💬 ' + esc(dialogue) + '</div>' : '') +
            (prompt ? '<div class="media-card-prompt">' + esc(prompt) + '</div>' : '') +
            '<div class="media-card-actions">' +
              (imagePath ? '<button class="btn-action copy-img-btn" data-img="' + esc(imagePath) + '">📋 复制图片</button>' : '') +
              (prompt ? '<button class="btn-action copy-prompt-btn" data-prompt="' + esc(prompt) + '">📝 复制Prompt</button>' : '') +
              (prompt ? '<button class="btn-action blue inject-page-btn" data-prompt="' + esc(prompt) + '">🚀 填入网页</button>' : '') +
              '<button class="btn-action highlight done-task-btn" data-id="' + esc(taskId) + '">✅ 完成</button>' +
            '</div>' +
          '</div>';
      }).join("");

      document.querySelectorAll(".copy-img-btn").forEach(btn => {
        btn.addEventListener("click", async () => {
          const img = btn.dataset.img;
          mediaStatus.textContent = "正在将图片写入系统剪贴板...";
          try {
            const r = await fetch(SERVER + "/api/media/copy-image", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ image_path: img })
            });
            const d = await r.json();
            if (d.ok) {
              mediaStatus.textContent = "✅ 图片已复制！在 Flow 页面中直接 Ctrl+V 粘贴即可。";
            } else {
              mediaStatus.textContent = "❌ 复制图片失败: " + (d.error || "");
            }
          } catch (e) {
            mediaStatus.textContent = "❌ 请求服务异常: " + e.message;
          }
        });
      });

      document.querySelectorAll(".copy-prompt-btn").forEach(btn => {
        btn.addEventListener("click", () => {
          navigator.clipboard.writeText(btn.dataset.prompt);
          mediaStatus.textContent = "✅ Prompt 已复制到剪贴板！";
        });
      });

      document.querySelectorAll(".inject-page-btn").forEach(btn => {
        btn.addEventListener("click", async () => {
          const prompt = btn.dataset.prompt;
          const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
          if (!tab) {
            mediaStatus.textContent = "❌ 未找到当前激活标签页";
            return;
          }
          chrome.tabs.sendMessage(tab.id, { type: "FILL_PROMPT_TO_PAGE", prompt }, (response) => {
            if (chrome.runtime.lastError) {
              mediaStatus.textContent = "❌ 网页未就绪或未加载插件: " + chrome.runtime.lastError.message;
              return;
            }
            if (response && response.ok) {
              mediaStatus.textContent = "✅ 已成功填入当前网页输入框！";
            } else {
              mediaStatus.textContent = "❌ 填入失败: " + ((response && response.error) || "未找到输入框");
            }
          });
        });
      });

      document.querySelectorAll(".done-task-btn").forEach(btn => {
        btn.addEventListener("click", async () => {
          const id = btn.dataset.id;
          try {
            await fetch(SERVER + "/api/tasks/" + encodeURIComponent(id) + "/complete", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ summary: "分镜视频已在网页生成完成" })
            });
            loadMediaTasks();
          } catch (_) {}
        });
      });

      mediaStatus.textContent = "已加载 " + shotTasks.length + " 个分镜任务";
    } catch (e) {
      mediaList.innerHTML = '<div class="empty">无法连接 AideLink 服务 (' + e.message + ')<br>请确保 AideLink 后台服务已运行。</div>';
      mediaStatus.textContent = "";
    }
  }

})();
