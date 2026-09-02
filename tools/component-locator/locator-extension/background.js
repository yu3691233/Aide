// AideLink — Background Service Worker

importScripts("aidelink-task-package-parser.js");

const SERVER = "http://localhost:5000";
const DEDUPE_KEY = "aidelinkTaskDedupe";
const LAST_SUCCESS_KEY = "aidelinkTaskLastSuccess";
const LAST_ERROR_KEY = "aidelinkTaskLastError";
const SETTINGS_KEY = "aidelinkSettings";
const AUTO_LOG_KEY = "aidelinkAutoExecLog";
const BROWSER_INSTANCE_KEY = "aidelinkBrowserInstanceId";
const AUTO_HARVEST_DEDUPE_KEY = "aidelinkAutoHarvestDedupe";
const ACTIVE_MEDIA_TASKS_KEY = "aidelinkActiveMediaTasks";
const AUTO_HARVEST_MENU_ID = "toggle_auto_harvest";
const WEB_PAGE_SESSION_ID = crypto.randomUUID();
const EXTENSION_UPDATE_TARGET_KEY = "aidelinkExtensionUpdateTarget";
const MAX_RECORDS = 300;
const MAX_AGE_MS = 180 * 24 * 3600 * 1000; // 去重记录保留 180 天
const DEFAULT_SETTINGS = {
  autoDispatch: false,
  autoSendReceipt: false,
  autoSendOnSuccess: false,
  autoSendOnFailure: false,
  autoHarvest: false,
};

console.log("[AideLink] background.js loaded");

// 点击图标打开侧边栏
try {
  const result = chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
  if (result && result.then) {
    result.then(() => console.log("[AideLink] setPanelBehavior OK"))
          .catch(e => console.error("[AideLink] setPanelBehavior failed:", e));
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

async function getChromeProfileIdentity() {
  try {
    const info = await chrome.identity.getProfileUserInfo({ accountStatus: "ANY" });
    const email = String((info && info.email) || "").trim();
    return {
      account_email: email,
      account_name: email.includes("@") ? email.split("@", 1)[0] : "",
    };
  } catch (_) {
    return { account_email: "", account_name: "" };
  }
}

async function setAutoHarvestEnabled(enabled) {
  const next = { ...(await readSettings()), autoHarvest: enabled === true };
  await writeStorage({ [SETTINGS_KEY]: next });
  updateAutoHarvestMenu(next.autoHarvest);
  broadcast({ type: "AUTO_HARVEST_STATE", enabled: next.autoHarvest });
  try {
    const tabs = await chrome.tabs.query({ url: ["http://*/*", "https://*/*"] });
    await Promise.all(tabs.filter((tab) => tab.id).map((tab) =>
      chrome.tabs.sendMessage(tab.id, {
        type: "AUTO_HARVEST_STATE",
        enabled: next.autoHarvest,
      }).catch(() => {})
    ));
  } catch (_) {}
  return next.autoHarvest;
}

function updateAutoHarvestMenu(enabled) {
  try {
    chrome.contextMenus.update(AUTO_HARVEST_MENU_ID, { checked: enabled === true }, () => {
      // Chrome reports an expected error when the service worker is waking up
      // before the menu has been created. It is harmless and should not leak
      // as an uncaught lastError in DevTools.
      void chrome.runtime.lastError;
    });
  } catch (_) {}
}

async function createAutoHarvestMenu() {
  if (!chrome.contextMenus) return;
  const settings = await readSettings();
  chrome.contextMenus.removeAll(() => {
    void chrome.runtime.lastError;
    try {
      chrome.contextMenus.create({
        id: AUTO_HARVEST_MENU_ID,
        title: "⚡ 自动监听新视频并自动入库",
        type: "checkbox",
        checked: settings.autoHarvest === true,
        contexts: ["action"],
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });
}

async function readActiveMediaTasks() {
  return (await readStorage(ACTIVE_MEDIA_TASKS_KEY)) || {};
}

async function rememberActiveMediaTask(tabId, task) {
  if (tabId == null || !task || typeof task !== "object") return;
  const tasks = await readActiveMediaTasks();
  tasks[String(tabId)] = { task, at: Date.now() };
  const entries = Object.entries(tasks)
    .sort((a, b) => Number(b[1]?.at || 0) - Number(a[1]?.at || 0))
    .slice(0, 50);
  await writeStorage({ [ACTIVE_MEDIA_TASKS_KEY]: Object.fromEntries(entries) });
}

function isOpenMediaShotTask(task) {
  const meta = task && task.metadata || {};
  const kind = task && (task.task_type || meta.task_type);
  const status = String(task && task.status || "").toLowerCase();
  return kind === "media_shot" && !["completed", "done", "failed", "cancelled"].includes(status);
}

function mediaTaskHarvestFields(task) {
  const meta = task && task.metadata || {};
  return {
    project_id: meta.project_id || meta.projectId || task.project_id || "",
    shot_id: meta.shot_id || meta.shotId || task.shot_id || "",
    shot_index: meta.shot_index || task.shot_index || 1,
    target_path: meta.video_target_path || meta.target_path || task.video_target_path || task.target_path || "",
  };
}

async function findActiveMediaTask(tabId) {
  const remembered = await readActiveMediaTasks();
  const item = remembered[String(tabId)];
  if (item && isOpenMediaShotTask(item.task)) return item.task;

  // Do not guess among several shots. An automatic download must never be
  // silently assigned to the wrong storyboard shot.
  try {
    const res = await fetch(`${SERVER}/api/floating-window/bootstrap?strict_project=0`, { cache: "no-store" });
    const body = res.ok ? await res.json().catch(() => ({})) : {};
    const candidates = (body.tasks || []).filter(isOpenMediaShotTask);
    return candidates.length === 1 ? candidates[0] : null;
  } catch (_) {
    return null;
  }
}

async function handleCapturedVideo(tabId, capture, force = false) {
  const settings = await readSettings();
  if (!force && settings.autoHarvest !== true) return { ok: true, ignored: true, reason: "auto_harvest_off" };

  const videoUrl = String(capture && (capture.video_url || capture.src || capture.clean_url) || "").trim();
  if (!/^https?:\/\//i.test(videoUrl)) {
    return { ok: false, skipped: true, error: "捕获的视频没有可下载的 HTTP 直链" };
  }

  const captureKey = String(capture && (capture.vid || capture.video_id || videoUrl) || videoUrl);
  const dedupe = (await readStorage(AUTO_HARVEST_DEDUPE_KEY)) || {};
  const previous = dedupe[captureKey];
  if (previous && Date.now() - Number(previous.at || 0) < 24 * 3600 * 1000) {
    return { ok: true, duplicate: true, target_path: previous.target_path || "" };
  }

  const task = await findActiveMediaTask(tabId);
  const fields = task ? mediaTaskHarvestFields(task) : { project_id: "", shot_id: "", shot_index: undefined, target_path: "" };
  try {
    const res = await fetch(`${SERVER}/api/web-injection/harvest-now`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video_url: videoUrl,
        platform: capture.platform || "当前网页",
        page_url: capture.page_url || "",
        referer: capture.page_url || "",
        ...fields,
        project_id: capture.project_id || fields.project_id || "",
        shot_id: capture.import_scope === "unassigned" ? "" : (fields.shot_id || ""),
        import_scope: capture.import_scope || (fields.shot_id ? "shot" : "unassigned"),
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || body.ok !== true) throw new Error(body.error || body.message || `HTTP ${res.status}`);

    dedupe[captureKey] = { at: Date.now(), target_path: body.target_path || fields.target_path };
    const kept = Object.entries(dedupe)
      .sort((a, b) => Number(b[1]?.at || 0) - Number(a[1]?.at || 0))
      .slice(0, 100);
    await writeStorage({ [AUTO_HARVEST_DEDUPE_KEY]: Object.fromEntries(kept) });
    const defaultMsg = task ? "视频已自动导入当前分镜" : "视频已成功导入素材中心！可在创作控制台待分配素材池中手动绑定";
    const result = { ok: true, target_path: body.target_path || fields.target_path, message: body.message || defaultMsg };
    try { await chrome.tabs.sendMessage(tabId, { type: "AUTO_HARVEST_RESULT", ...result }); } catch (_) {}
    broadcast({ type: "AUTO_HARVEST_RESULT", ...result, tab_id: tabId });
    return result;
  } catch (error) {
    const result = { ok: false, error: error && error.message ? error.message : String(error) };
    try { await chrome.tabs.sendMessage(tabId, { type: "AUTO_HARVEST_RESULT", ...result }); } catch (_) {}
    return result;
  }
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
 * 向 AideLink 查询任务是否仍存在。
 * 返回 { confirmed: true, exists: boolean } 或
 *      { confirmed: false, error }（服务离线 / 响应异常，结果不可信）。
 * 服务端没有单条 GET 接口，使用全量列表按 task_id 匹配。
 */
async function fetchAllTasks() {
  const res = await fetch(`${SERVER}/api/tasks`);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  const body = await res.json();
  return Array.isArray(body.tasks) ? body.tasks : [];
}

async function verifyTaskExists(taskId) {
  if (!taskId) return { confirmed: false, error: "task_id 为空" };
  try {
    const tasks = await fetchAllTasks();
    return { confirmed: true, exists: tasks.some((t) => t.task_id === taskId) };
  } catch (e) {
    return { confirmed: false, error: e.message || String(e) };
  }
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

try {
  chrome.contextMenus.onClicked.addListener((info) => {
    if (!info || info.menuItemId !== AUTO_HARVEST_MENU_ID) return;
    void setAutoHarvestEnabled(info.checked === true);
  });
} catch (_) {}

// Ctrl+Click 时保存数据并打开侧边栏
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
  } else if (msg.type === "GET_AUTO_HARVEST_STATE") {
    readSettings()
      .then((settings) => sendResponse({ ok: true, enabled: settings.autoHarvest === true }))
      .catch((e) => sendResponse({ ok: false, error: e && e.message ? e.message : String(e) }));
    return true;
  } else if (msg.type === "SET_AUTO_HARVEST") {
    setAutoHarvestEnabled(msg.enabled === true)
      .then((enabled) => sendResponse({ ok: true, enabled }))
      .catch((e) => sendResponse({ ok: false, error: e && e.message ? e.message : String(e) }));
    return true;
  } else if (msg.type === "SET_ACTIVE_MEDIA_TASK") {
    rememberActiveMediaTask(sender.tab && sender.tab.id, msg.task)
      .then(() => sendResponse({ ok: true }))
      .catch((e) => sendResponse({ ok: false, error: e && e.message ? e.message : String(e) }));
    return true;
  } else if (msg.type === "VIDEO_CAPTURED" || msg.type === "HARVEST_CAPTURED_VIDEO") {
    handleCapturedVideo(
      sender.tab && sender.tab.id,
      { ...(msg.capture || {}), page_url: msg.capture?.page_url || sender.tab?.url || "" },
      msg.type === "HARVEST_CAPTURED_VIDEO"
    )
      .then((result) => sendResponse(result))
      .catch((e) => sendResponse({ ok: false, error: e && e.message ? e.message : String(e) }));
    return true;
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
        const tasks = await fetchAllTasks();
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
        const profileIdentity = await getChromeProfileIdentity();
        const source = { ...(msg.target || {}) };
        let hostname = "unknown";
        try {
          hostname = (new URL(source.launch_url || source.url || sender.tab?.url || "").hostname.toLowerCase() || "unknown").replace(/^www\./, "");
        } catch (_) {}
        const browserInstanceLabel = `Chrome ${browserInstanceId.slice(0, 8)}`;
        const target = {
          ...source,
          account_key: source.account_key || `extension:${browserInstanceId}:${hostname}:window:${sender.tab?.windowId ?? "unknown"}:tab:${sender.tab?.id ?? "unknown"}`,
          browser_instance_id: browserInstanceId,
          browser_instance_label: source.browser_instance_label || browserInstanceLabel,
          browser_window_id: sender.tab && sender.tab.windowId != null ? sender.tab.windowId : undefined,
          browser_tab_id: sender.tab && sender.tab.id != null ? sender.tab.id : undefined,
          browser_user_agent: navigator.userAgent || "",
          account_email: source.account_email || (source.preserve_existing_account ? "" : profileIdentity.account_email),
          account_name: source.account_name || (source.preserve_existing_account ? "" : profileIdentity.account_name),
        };
        if (target.account_name && hostname && hostname !== "unknown") {
          target.name = `${hostname}（${target.account_name}-Chrome）`;
        }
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
            browser_window_id: sender.tab.windowId,
            browser_tab_id: sender.tab.id,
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


// 在扩展加载/安装/更新时，自动为所有已有匹配标签页热注入 content script，无需用户刷新页面
async function injectToExistingTabs() {
  if (!chrome.scripting) return;
  try {
    const tabs = await chrome.tabs.query({ url: ["http://*/*", "https://*/*"] });
    for (const tab of tabs) {
      if (!tab.id || !tab.url || tab.url.startsWith("chrome://") || tab.url.startsWith("edge://")) continue;
      try {
        await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          files: ["aidelink-task-package-parser.js", "content.js"]
        }).catch(() => {});
        if (tab.url.includes("doubao.com") || tab.url.includes("dola.com")) {
          await chrome.scripting.executeScript({
            target: { tabId: tab.id },
            files: ["doubao-inject.js"],
            world: "MAIN"
          }).catch(() => {});
        }
        // 内容脚本有单例保护；扩展热重载后，旧页面可能仍保留旧版
        // 悬浮窗。补一个无刷新兼容按钮，保证面板始终可以收起。
        await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: () => {
            const host = document.getElementById("__aidelink_floating_capture__");
            const shadow = host && host.shadowRoot;
            const panel = shadow && shadow.getElementById("panel");
            if (!panel || shadow.getElementById("collapse")) return;
            const button = document.createElement("button");
            button.id = "collapse";
            button.className = "action";
            button.textContent = "收起面板";
            button.addEventListener("click", () => panel.classList.remove("open"));
            panel.appendChild(button);
          }
        }).catch(() => {});
      } catch (_) {}
    }
  } catch (_) {}
}

chrome.runtime.onInstalled.addListener(() => {
  createAutoHarvestMenu();
  injectToExistingTabs();
});

chrome.runtime.onStartup.addListener(() => {
  createAutoHarvestMenu();
});

async function checkBundledExtensionUpdate() {
  try {
    const response = await fetch(`${SERVER}/api/web-extension/version`, { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    const currentVersion = chrome.runtime.getManifest().version;
    const bundledVersion = String(data.version || "").trim();
    if (!bundledVersion || bundledVersion === currentVersion) return;
    const lastTarget = String((await readStorage(EXTENSION_UPDATE_TARGET_KEY)) || "");
    if (lastTarget === bundledVersion) return;
    await writeStorage({ [EXTENSION_UPDATE_TARGET_KEY]: bundledVersion });
    chrome.runtime.reload();
  } catch (_) {}
}

createAutoHarvestMenu();
injectToExistingTabs();
void checkBundledExtensionUpdate();
setInterval(checkBundledExtensionUpdate, 30000);
