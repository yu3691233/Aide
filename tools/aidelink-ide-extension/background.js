// AideLink — Background Service Worker

if (typeof importScripts === "function") {
  importScripts("aidelink-task-package-parser.js");
} else if (typeof require === "function" && typeof AideLinkTaskPackage === "undefined") {
  globalThis.AideLinkTaskPackage = require("./aidelink-task-package-parser.js");
}

const SERVER = "http://localhost:5000";
const DEDUPE_KEY = "aidelinkTaskDedupe";
const LAST_SUCCESS_KEY = "aidelinkTaskLastSuccess";
const LAST_ERROR_KEY = "aidelinkTaskLastError";
const SETTINGS_KEY = "aidelinkSettings";
const AUTO_LOG_KEY = "aidelinkAutoExecLog";
const BROWSER_INSTANCE_KEY = "aidelinkBrowserInstanceId";
const WEB_PAGE_SESSION_ID = crypto.randomUUID();
const MAX_RECORDS = 300;
const MAX_AGE_MS = 180 * 24 * 3600 * 1000; // 去重记录保留 180 天
const DEFAULT_SETTINGS = {
  autoDispatch: false,
  autoSendReceipt: false,
  autoSendOnSuccess: false,
  autoSendOnFailure: false,
};

console.log("[AideLink] background.js loaded");

// 点击图标打开侧边栏
try {
  if (typeof chrome !== "undefined" && chrome.sidePanel && typeof chrome.sidePanel.setPanelBehavior === "function") {
    const result = chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
  if (result && result.then) {
    result.then(() => console.log("[AideLink] setPanelBehavior OK"))
          .catch(e => console.error("[AideLink] setPanelBehavior failed:", e));
    }
  }
} catch (e) {
  console.error("[AideLink] setPanelBehavior exception:", e);
}

// ------------------------------------------------------------
// 任务包提交（source=web / surface=web / target_ide=auto / auto_dispatch=false）
// ------------------------------------------------------------

function sha256Hex(text) {
  const data = new TextEncoder().encode(text);
  return crypto.subtle.digest("SHA-256", data).then(function (buf) {
    return Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  });
}

function readStorage(key) {
  return new Promise(function (resolve) {
    chrome.storage.local.get(key, function (data) {
      resolve(data[key]);
    });
  });
}

function writeStorage(obj) {
  return new Promise(function (resolve) {
    chrome.storage.local.set(obj, function () {
      resolve();
    });
  });
}

function removeStorage(keys) {
  return new Promise(function (resolve) {
    chrome.storage.local.remove(keys, function () {
      resolve();
    });
  });
}

async function getBrowserInstanceId() {
  let instanceId = String((await readStorage(BROWSER_INSTANCE_KEY)) || "").trim();
  if (!instanceId) {
    instanceId = crypto.randomUUID();
    await writeStorage({ [BROWSER_INSTANCE_KEY]: instanceId });
  }
  return instanceId;
}

async function readSettings() {
  const stored = await readStorage(SETTINGS_KEY);
  return { ...DEFAULT_SETTINGS, ...(stored || {}) };
}

async function appendAutoLog(entry) {
  const log = (await readStorage(AUTO_LOG_KEY)) || [];
  log.push({ at: Date.now(), ...entry });
  const trimmed = log.slice(-50);
  await writeStorage({ [AUTO_LOG_KEY]: trimmed });
  return trimmed;
}

/**
 * 自动派发：设置开启时，任务创建成功后立即派发到目标 IDE。
 * 派发失败时记录日志并回退手动处理（任务保留，不自动重试）。
 */
async function maybeAutoDispatch(taskId) {
  const settings = await readSettings();
  if (!settings.autoDispatch) return;
  try {
    const res = await fetch(`${SERVER}/api/tasks/${encodeURIComponent(taskId)}/dispatch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    let body = {};
    try {
      body = await res.json();
    } catch (e) {
      body = {};
    }
    if (res.ok && body.ok === true) {
      await appendAutoLog({
        type: "auto_dispatch",
        task_id: taskId,
        ok: true,
        message: body.reply || "已派发",
      });
      console.log(`[AideLink] 自动派发成功 task_id=${taskId}: ${body.reply || ""}`);
    } else {
      const message = body.message || body.error || `HTTP ${res.status}`;
      await appendAutoLog({
        type: "auto_dispatch",
        task_id: taskId,
        ok: false,
        message,
      });
      console.warn(
        `[AideLink] 自动派发失败 task_id=${taskId}，已回退手动处理: ${message}`
      );
    }
  } catch (e) {
    await appendAutoLog({
      type: "auto_dispatch",
      task_id: taskId,
      ok: false,
      message: e && e.message ? e.message : String(e),
    });
    console.warn(
      `[AideLink] 自动派发异常 task_id=${taskId}，已回退手动处理: ${e}`
    );
  }
}

/**
 * 向 AideLink 全量获取任务列表（备用/回退接口）。
 * 验证响应符合 { success: true, tasks: [...] } 规范，格式异常时抛错以防止误判已删除。
 */
async function fetchAllTasks() {
  const res = await fetch(`${SERVER}/api/tasks`);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  let body;
  try {
    body = await res.json();
  } catch (e) {
    throw new Error(`无法解析任务列表响应: ${e && e.message ? e.message : e}`);
  }
  if (!body || typeof body !== "object" || body.success !== true || !Array.isArray(body.tasks)) {
    throw new Error("任务列表响应格式异常，缺少 success:true 或 tasks 数组");
  }
  return body.tasks;
}

/**
 * 向 AideLink 单条查询任务详情。
 * 返回 { confirmed: true, exists: true, task } 或
 *      { confirmed: true, exists: false } 或
 *      { confirmed: false, error }（服务离线 / 响应异常，结果不可信）。
 * 仅在老版本服务未注册单条接口（返回 HTML 404 或 405 Method Not Allowed）时兼容回退全量列表；
 * 新服务返回 JSON 404（error="task_not_found"）时直接确认为不存在，不触发全量查询。
 * 网络异常、5xx 或任意其他 JSON 404 错误均作为不可确认异常处理，必须保留错误抑制语义，不可视为不存在。
 */
async function fetchTaskById(taskId) {
  if (!taskId) return { confirmed: false, error: "task_id 为空" };
  try {
    const res = await fetch(`${SERVER}/api/tasks/${encodeURIComponent(taskId)}`);
    let body = null;
    let isJson = false;
    try {
      body = await res.json();
      isJson = body && typeof body === "object";
    } catch (_) {
      body = null;
      isJson = false;
    }

    if (res.ok) {
      const isSuccess = isJson && (body.ok === true || body.success === true);
      const task = isJson && body.task;
      const isValidTask =
        task &&
        typeof task === "object" &&
        !Array.isArray(task) &&
        task.task_id === taskId;

      if (isSuccess && isValidTask) {
        return { confirmed: true, exists: true, task };
      }
      return {
        confirmed: false,
        error: (body && (body.error || body.message)) || "任务详情响应异常或 task_id 不匹配",
      };
    }

    // 新服务明确返回 404 + JSON error: "task_not_found"
    if (res.status === 404 && isJson && body.error === "task_not_found") {
      return { confirmed: true, exists: false };
    }

    // 仅在明确老服务场景（405 Method Not Allowed 或非 JSON / HTML 404）回退全量列表
    // 任意包含其他 error 的 JSON 404 不回退旧服列表，作为不可确认异常处理
    const isOldServer404 = res.status === 404 && !isJson;
    if (res.status === 405 || isOldServer404) {
      try {
        const tasks = await fetchAllTasks();
        const found = tasks.find((t) => t && t.task_id === taskId);
        return { confirmed: true, exists: Boolean(found), task: found || null };
      } catch (fallbackErr) {
        return { confirmed: false, error: fallbackErr.message || String(fallbackErr) };
      }
    }

    // 5xx、其他状态码或未知 JSON 404 错误：不可信，必须保留错误抑制与幂等语义，不得伪装成不存在
    const errorMsg = (body && (body.error || body.message)) || `HTTP ${res.status}`;
    return { confirmed: false, error: errorMsg };
  } catch (e) {
    return { confirmed: false, error: e.message || String(e) };
  }
}

async function verifyTaskExists(taskId) {
  const result = await fetchTaskById(taskId);
  if (!result.confirmed) {
    return { confirmed: false, error: result.error };
  }
  return { confirmed: true, exists: result.exists };
}

function setBadge(text, color) {
  try {
    chrome.action.setBadgeText({ text: text });
    chrome.action.setBadgeBackgroundColor({ color: color });
  } catch (e) {
    console.error("[AideLink] setBadge failed:", e);
  }
}

function broadcast(payload) {
  try {
    const p = chrome.runtime.sendMessage(payload);
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch (e) {
    // 没有接收方（例如侧边栏未打开）时忽略
  }
}

async function handleTaskPackage(block) {
  const parsed = AideLinkTaskPackage.parseTaskPackage(block);
  if (!parsed.ok) {
    return { ok: false, error: parsed.message || parsed.reason };
  }

  const fingerprint = await AideLinkTaskPackage.fingerprintTaskBlock(
    parsed.parsed,
    sha256Hex
  );
  const dedupe = (await readStorage(DEDUPE_KEY)) || [];
  const existing = dedupe.find((r) => r.fingerprint === fingerprint);
  if (existing) {
    const check = await verifyTaskExists(existing.task_id);
    const decision = AideLinkTaskPackage.resolveDedupeState(existing, check);
    if (decision.action === "duplicate") {
      console.log(
        `[AideLink] 任务包重复（fingerprint=${fingerprint.slice(0, 12)}…），` +
          `服务端确认 task_id=${decision.task_id} 仍存在`
      );
      return { ok: true, duplicate: true, task_id: decision.task_id };
    }
    if (decision.action === "blocked") {
      const err = `${decision.message}：${check.error || "服务不可用"}`;
      await saveFailure(fingerprint, err);
      return { ok: false, error: err, retryable: true };
    }
    // purge_and_create：服务端已确认任务不存在（或记录缺少 task_id），
    // 清除陈旧去重记录后继续走创建流程，避免幽灵去重。
    const cleaned = dedupe.filter((r) => r.fingerprint !== fingerprint);
    await writeStorage({ [DEDUPE_KEY]: cleaned });
    const lastSuccess = await readStorage(LAST_SUCCESS_KEY);
    if (lastSuccess && lastSuccess.fingerprint === fingerprint) {
      await removeStorage(LAST_SUCCESS_KEY);
    }
    console.warn(
      `[AideLink] 去重记录陈旧（${decision.reason}），` +
        `已清除 fingerprint=${fingerprint.slice(0, 12)}…，重新提交任务包`
    );
  }

  const payload = AideLinkTaskPackage.buildCreatePayload(parsed.parsed, block);
  let res;
  try {
    res = await fetch(`${SERVER}/api/tasks/create`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (e) {
    await saveFailure(fingerprint, `无法连接 AideLink 服务：${e.message || e}`);
    return { ok: false, error: `无法连接 AideLink 服务：${e.message || e}`, retryable: true };
  }

  let body = {};
  try {
    body = await res.json();
  } catch (e) {
    body = {};
  }
  if (!res.ok || body.ok !== true) {
    const msg = `HTTP ${res.status}：${body.message || body.error || "未知错误"}`;
    await saveFailure(fingerprint, msg);
    return { ok: false, error: msg, retryable: true };
  }

  const record = {
    fingerprint,
    task_id: String(body.task_id || ""),
    title: parsed.parsed.title,
    source: "web",
    createdAt: Date.now(),
  };
  const next = AideLinkTaskPackage.mergeDedupeRecord(dedupe, record, {
    maxRecords: MAX_RECORDS,
    maxAgeMs: MAX_AGE_MS,
  });
  await writeStorage({
    [DEDUPE_KEY]: next,
    [LAST_SUCCESS_KEY]: { ...record, ok: true, at: Date.now() },
  });
  setBadge("✓", "#2e7d32");
  console.log(`[AideLink] 任务包已创建 task_id=${record.task_id}（草稿，未派发）`);
  broadcast({ type: "TASK_PACKAGE_STATUS", ...record, ok: true, at: Date.now() });
  maybeAutoDispatch(record.task_id);
  return { ok: true, task_id: record.task_id };
}

async function saveFailure(fingerprint, error) {
  const record = { ok: false, fingerprint, error, at: Date.now() };
  await writeStorage({ [LAST_ERROR_KEY]: record });
  setBadge("!", "#c62828");
  console.warn(`[AideLink] 任务包提交失败：${error}`);
  broadcast({ type: "TASK_PACKAGE_STATUS", ...record });
}

// 串行化“读取去重记录 -> 创建 -> 写入去重记录”，避免并发重复创建
let createQueue = Promise.resolve();
function enqueueCreate(block) {
  const run = createQueue.then(() => handleTaskPackage(block));
  createQueue = run.catch(() => {});
  return run;
}

// Ctrl+Click 时保存数据并打开侧边栏
if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage && typeof chrome.runtime.onMessage.addListener === "function") {
  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "ELEMENT_COLLECTED") {
    chrome.storage.local.get("collected", (data) => {
      const list = data.collected || [];
      list.push(msg.data);
      chrome.storage.local.set({ collected: list });
    });
    if (sender.tab) {
      chrome.sidePanel.open({ tabId: sender.tab.id })
        .then(() => console.log("[AideLink] sidePanel opened"))
        .catch(e => console.error("[AideLink] sidePanel.open failed:", e));
    }
    sendResponse({ success: true });
  } else if (msg.type === "CLEAR_COLLECTED") {
    chrome.storage.local.set({ collected: [] });
    sendResponse({ success: true });
  } else if (msg.type === "TASK_PACKAGE_READY") {
    enqueueCreate(String(msg.block || ""))
      .then((result) => sendResponse(result))
      .catch((e) =>
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) })
      );
    return true; // 异步 sendResponse
  } else if (msg.type === "TASK_PACKAGE_GET_STATUS") {
    chrome.storage.local.get(
      [LAST_SUCCESS_KEY, LAST_ERROR_KEY],
      (data) => {
        sendResponse({
          ok: true,
          lastSuccess: data[LAST_SUCCESS_KEY] || null,
          lastError: data[LAST_ERROR_KEY] || null,
        });
      }
    );
    return true;
  } else if (msg.type === "TASK_FEEDBACK_CHECK") {
    Promise.resolve()
      .then(async () => {
        const dedupe = (await readStorage(DEDUPE_KEY)) || [];
        // 只查仍未 feedbackAt 的有效去重记录，按 task_id 去重；空列表不联网
        const pendingTaskIds = Array.from(
          new Set(
            dedupe
              .filter((r) => r && r.task_id && !r.feedbackAt)
              .map((r) => r.task_id)
          )
        );

        if (!pendingTaskIds.length) {
          sendResponse({ ok: true, pending: [] });
          return;
        }

        const tasks = [];
        for (const taskId of pendingTaskIds) {
          const detail = await fetchTaskById(taskId);
          if (!detail.confirmed) {
            throw new Error(detail.error || "无法查询任务状态");
          }
          if (detail && detail.confirmed && detail.exists && detail.task) {
            tasks.push(detail.task);
          }
        }
        const pending = AideLinkTaskPackage.pickFeedbackPending(dedupe, tasks);
        sendResponse({ ok: true, pending });
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "TASK_FEEDBACK_FILLED") {
    Promise.resolve()
      .then(async () => {
        const taskIds = Array.isArray(msg.task_ids) ? msg.task_ids : [];
        const dedupe = (await readStorage(DEDUPE_KEY)) || [];
        const now = Date.now();
        const next = dedupe.map((r) =>
          taskIds.includes(r && r.task_id) && !r.feedbackAt
            ? { ...r, feedbackAt: now }
            : r
        );
        await writeStorage({ [DEDUPE_KEY]: next });
        sendResponse({ ok: true });
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "AIDE_COMMAND_READY") {
    Promise.resolve()
      .then(async () => {
        const res = await fetch(`${SERVER}/api/browser-command`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            command_id: String(msg.command_id || ""),
            command: String(msg.command || "").toLowerCase(),
            arguments: msg.arguments || {},
          }),
        });
        let body = {};
        try {
          body = await res.json();
        } catch (e) {
          body = {};
        }
        if (!res.ok || body.ok !== true) {
          sendResponse({
            ok: false,
            error: body.error || body.message || `HTTP ${res.status}`,
          });
          return;
        }
        sendResponse({
          ok: true,
          duplicate: body.duplicate === true,
          status: body.status || "",
          result: body.result || null,
          error: body.error || null,
        });
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "WEB_COMMAND_NEXT") {
    Promise.resolve()
      .then(async () => {
        const params = new URLSearchParams(msg.params || {});
        const res = await fetch(`${SERVER}/api/web-injection/next?${params.toString()}`, {
          cache: "no-store",
        });
        if (!res.ok) {
          sendResponse({ ok: false, status: res.status });
          return;
        }
        const body = await res.json().catch(() => ({}));
        sendResponse(body);
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "WEB_COMMAND_RESULT") {
    Promise.resolve()
      .then(async () => {
        const res = await fetch(`${SERVER}/api/web-injection/result`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            id: String(msg.command_id || msg.id || ""),
            ok: msg.ok === true,
            details: msg.details || {},
            error: msg.error ? String(msg.error) : null,
          }),
        });
        const body = await res.json().catch(() => ({}));
        sendResponse(body);
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "WEB_TARGET_REGISTER") {
    Promise.resolve()
      .then(async () => {
        const browserInstanceId = await getBrowserInstanceId();
        const source = { ...(msg.target || {}) };
        let hostname = "unknown";
        try {
          hostname = new URL(source.launch_url || source.url || sender.tab?.url || "").hostname.toLowerCase() || "unknown";
        } catch (_) {}
        const browserInstanceLabel = `Chrome ${browserInstanceId.slice(0, 8)}`;
        const target = {
          ...source,
          account_key: source.account_key || `extension:${browserInstanceId}:${hostname}`,
          browser_instance_id: browserInstanceId,
          browser_instance_label: source.browser_instance_label || browserInstanceLabel,
          browser_window_id: sender.tab && sender.tab.windowId != null ? sender.tab.windowId : undefined,
          browser_tab_id: sender.tab && sender.tab.id != null ? sender.tab.id : undefined,
          browser_user_agent: navigator.userAgent || "",
        };
        if (!target.account_email && !target.account_name && target.name && !target.name.includes(browserInstanceLabel)) {
          target.name = `${target.name} (${browserInstanceLabel})`;
        }
        const res = await fetch(`${SERVER}/api/web-targets/register`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(target),
        });
        const body = await res.json().catch(() => ({}));
        sendResponse(body);
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "WEB_TARGET_RESOLVE") {
    Promise.resolve()
      .then(async () => {
        if (!sender.tab || sender.tab.active !== true) {
          sendResponse({ ok: true, target: null });
          return;
        }
        const browserInstanceId = await getBrowserInstanceId();
        const res = await fetch(`${SERVER}/api/web-targets/resolve-extension`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            browser_instance_id: browserInstanceId,
            url: String(msg.url || sender.tab.url || ""),
          }),
        });
        const body = await res.json().catch(() => ({}));
        sendResponse(body);
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "FETCH_MEDIA_DATA") {
    Promise.resolve()
      .then(async () => {
        const res = await fetch(msg.url, { cache: "no-store" });
        if (!res.ok) {
          sendResponse({ ok: false, status: res.status, error: `HTTP ${res.status}` });
          return;
        }
        const mime = res.headers.get("content-type") || "image/png";
        const disposition = res.headers.get("content-disposition") || "";
        const arrayBuf = await res.arrayBuffer();
        let binary = "";
        const bytes = new Uint8Array(arrayBuf);
        const len = bytes.byteLength;
        const chunkSize = 0x8000;
        for (let i = 0; i < len; i += chunkSize) {
          binary += String.fromCharCode.apply(null, bytes.subarray(i, Math.min(i + chunkSize, len)));
        }
        const base64 = btoa(binary);
        sendResponse({ ok: true, base64, mime, disposition });
      })
      .catch((e) => {
        sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
      });
    return true;
  } else if (msg.type === "GET_WEB_PAGE_ID") {
    if (!sender.tab || sender.tab.id == null) {
      sendResponse({ ok: false, error: "无法识别当前浏览器标签页" });
    } else {
      sendResponse({ ok: true, page_id: `${WEB_PAGE_SESSION_ID}:${sender.tab.id}` });
    }
  } else if (msg.type === "FOCUS_OWN_TAB") {
    Promise.resolve()
      .then(async () => {
        if (!sender.tab || sender.tab.id == null || sender.tab.windowId == null) {
          throw new Error("无法识别当前浏览器标签页");
        }
        await chrome.tabs.update(sender.tab.id, { active: true });
        await chrome.windows.update(sender.tab.windowId, { focused: true });
        sendResponse({ ok: true });
      })
      .catch((e) => sendResponse({ ok: false, error: e && e.message ? e.message : String(e) }));
    return true;
  }
  return true;
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    SERVER,
    DEDUPE_KEY,
    LAST_SUCCESS_KEY,
    LAST_ERROR_KEY,
    readStorage,
    writeStorage,
    removeStorage,
    fetchAllTasks,
    fetchTaskById,
    verifyTaskExists,
    handleTaskPackage,
    maybeAutoDispatch,
  };
}
