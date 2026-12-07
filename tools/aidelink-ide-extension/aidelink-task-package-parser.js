/**
 * AideLink 任务包纯逻辑模块
 *
 * 同时支持浏览器（挂载到 globalThis.AideLinkTaskPackage）和 Node 测试
 * （CommonJS module.exports）。所有函数均为纯函数，不依赖 DOM 或 chrome API，
 * 便于使用 Node 内置 assert 独立测试。
 *
 * 职责范围：
 * - 识别 <AIDE> 操作执行指令（整条消息严格匹配）与
 * - 识别简化 <T>任务内容</T> 格式（优先）与
 * - 识别 [AIDELINK_TASK_V1_BEGIN] / [AIDELINK_TASK_V1_END] 边界
 * - 校验 version / title / objective / auto_dispatch 字段（旧格式）
 * - 格式化完整任务正文
 * - 规范化 JSON 并计算 SHA-256 指纹（哈希函数由调用方注入）
 * - 组装 POST /api/tasks/create 的请求体（强制 source=web / surface=web /
 *   target_ide=auto / auto_dispatch=false）
 * - 去重记录合并与历史上限裁剪
 * - 助手消息容器筛选（仅 data-message-author-role="assistant"）
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.AideLinkTaskPackage = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const BEGIN_MARKER = "[AIDELINK_TASK_V1_BEGIN]";
  const END_MARKER = "[AIDELINK_TASK_V1_END]";
  const SIMPLE_BEGIN_TAG = "<T>";
  const SIMPLE_END_TAG = "</T>";
  const SHORT_TITLE_MAX_LENGTH = 30;
  const AIDE_COMMAND_RE =
    /^<AIDE(?:\s+id=["']([^"']*)["']|:([A-Za-z0-9_-]{1,64}))?>\s*([\s\S]*?)\s*<\/AIDE>$/i;
  const AIDE_COMMAND_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
  const AIDE_KNOWN_COMMANDS = ["status", "dispatch_next", "complete_current", "auto_dispatch"];

  /**
   * 解析 <AIDE> 操作执行指令。
   *
   * 安全要求：助手消息去除首尾空白后，必须完整等于一个指令块（整条严格匹配），
   * 解释性文本、Markdown 代码块、示例代码一律不执行。
   *
   * 支持两种写法：
   *   <AIDE id="20260804-022015-a7f3">dispatch_next</AIDE>
   *   <AIDE:a7f3k9>dispatch_next</AIDE>
   *
   * 指令文本可携带参数：<AIDE id="...">auto_dispatch:on</AIDE>
   *
   * 返回 { ok: true, command_id, command, arguments, block } 或
   *      { ok: false, reason, message }。
   */
  function parseAideCommand(text) {
    if (typeof text !== "string") {
      return { ok: false, reason: "not_string", message: "指令消息必须是字符串" };
    }
    const trimmed = text.trim();
    if (!trimmed) {
      return { ok: false, reason: "empty_message", message: "指令消息为空" };
    }
    const match = AIDE_COMMAND_RE.exec(trimmed);
    if (!match) {
      return {
        ok: false,
        reason: "not_whole_message",
        message: "指令必须整条消息严格匹配，不允许解释文本或代码块",
      };
    }
    const commandId = String(match[1] || match[2] || "").trim();
    if (!commandId || !AIDE_COMMAND_ID_RE.test(commandId)) {
      return { ok: false, reason: "invalid_command_id", message: "指令缺少合法的唯一 command_id" };
    }
    const rawCommand = String(match[3] || "").trim();
    if (!rawCommand) {
      return { ok: false, reason: "empty_command", message: "指令内容为空" };
    }
    // 指令格式：command 或 command:value（如 auto_dispatch:on）
    const parts = /^([A-Za-z_][A-Za-z0-9_]*)(?::(\S+)|\s+(\S+))?$/.exec(rawCommand);
    if (!parts) {
      return { ok: false, reason: "invalid_command", message: "指令格式无法识别" };
    }
    const command = parts[1].toLowerCase();
    if (!AIDE_KNOWN_COMMANDS.includes(command)) {
      return {
        ok: false,
        reason: "unsupported_command",
        message: `不支持的指令: ${command}`,
      };
    }
    const value = parts[2] !== undefined ? parts[2] : parts[3];
    const argumentsObj = {};
    if (command === "auto_dispatch" && value !== undefined) {
      argumentsObj.value = String(value).toLowerCase();
    } else if (value !== undefined) {
      argumentsObj.text = String(value);
    }
    return {
      ok: true,
      command_id: commandId,
      command,
      arguments: argumentsObj,
      block: trimmed,
    };
  }

  /**
   * 提取第一个简化 <T>...</T> 任务块（大小写不敏感，兼容 ChatGPT 渲染差异）。
   * 返回 { format: "simple", block, simpleText, start, end }，未找到时返回 null。
   * block 保留两侧标签，作为 original_text 的原始内容。
   */
  function extractSimpleBlock(text) {
    if (typeof text !== "string") return null;
    const match = /<T>([\s\S]*?)<\/T>/i.exec(text);
    if (!match) return null;
    return {
      format: "simple",
      block: match[0],
      simpleText: String(match[1] || "").trim(),
      start: match.index,
      end: match.index + match[0].length,
    };
  }

  /**
   * 从完整文本中提取第一个任务包块。
   * 优先识别简化 <T> 格式；其次识别旧 [AIDELINK_TASK_V1_BEGIN] 格式。
   * 新格式返回 { format, block, simpleText, start, end }；
   * 旧格式返回 { block, jsonText, start, end }。未找到时返回 null。
   * block 保留两侧标记，作为 original_text 的原始内容。
   */
  function extractTaskBlock(text) {
    if (typeof text !== "string") return null;
    const simple = extractSimpleBlock(text);
    if (simple) return simple;
    const beginIdx = text.indexOf(BEGIN_MARKER);
    if (beginIdx === -1) return null;
    const endIdx = text.indexOf(END_MARKER, beginIdx + BEGIN_MARKER.length);
    if (endIdx === -1) return null;
    const blockEnd = endIdx + END_MARKER.length;
    const block = text.slice(beginIdx, blockEnd);
    let jsonText = text.slice(beginIdx + BEGIN_MARKER.length, endIdx).trim();
    jsonText = unwrapCodeFence(jsonText);
    return { block, jsonText, start: beginIdx, end: blockEnd };
  }

  /**
   * 兼容 ChatGPT 将 JSON 放在 ```json 代码块中的输出：
   * 仅当整个中间内容被一对代码围栏包裹时移除围栏，不破坏 JSON 内部内容。
   */
  function unwrapCodeFence(jsonText) {
    const match = /^```(?:json)?\s*\r?\n([\s\S]*?)\r?\n\s*```$/.exec(jsonText);
    return match ? match[1].trim() : jsonText;
  }

  /**
   * 从正文中提取可用于任务列表的短标题。
   * 这是无模型依赖的兜底逻辑：优先首个非空行/句，并按 Unicode 字符裁剪。
   */
  function deriveShortTitle(text, maxLength) {
    const limit = Number(maxLength) > 0 ? Number(maxLength) : SHORT_TITLE_MAX_LENGTH;
    const normalized = String(text || "")
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .join(" ")
      .replace(/^#{1,6}\s*/, "")
      .replace(/^(?:任务|标题|title)\s*[:：]\s*/i, "")
      .replace(/\s+/g, " ")
      .trim();
    if (!normalized) return "";
    const sentenceMatch = normalized.match(/^.*?[。！？!?；;]/);
    const sentence = sentenceMatch ? sentenceMatch[0] : normalized;
    const chars = Array.from(sentence.trim());
    return chars.length > limit ? chars.slice(0, limit).join("") + "…" : chars.join("");
  }

  /**
   * 拆分简化 <T> 内容：多行时首个非空行是标题，其余原样作为正文；
   * 单行格式继续兼容，并将该行同时作为可执行正文。
   */
  function splitSimpleContent(text) {
    const normalized = String(text || "").replace(/\r\n?/g, "\n").trim();
    const lines = normalized.split("\n");
    const firstIndex = lines.findIndex((line) => line.trim());
    if (firstIndex === -1) return { title: "", body: "" };

    const firstLine = lines[firstIndex].trim();
    const explicitTitle = firstLine
      .replace(/^#{1,6}\s*/, "")
      .replace(/^(?:任务|标题|title)\s*[:：]\s*/i, "")
      .trim();
    const body = lines.slice(firstIndex + 1).join("\n").trim();

    if (body && explicitTitle) {
      return { title: explicitTitle, body };
    }
    const fallbackBody = body || normalized;
    return {
      title: explicitTitle || deriveShortTitle(fallbackBody),
      body: fallbackBody,
    };
  }

  /**
   * 解析并校验任务包。
   * 成功返回 { ok: true, block, parsed }；
   * 失败返回 { ok: false, reason, message, block?, parsed? }。
   */
  function parseTaskPackage(text) {
    const found = extractTaskBlock(text);
    if (!found) {
      const hasBegin = typeof text === "string" && text.indexOf(BEGIN_MARKER) !== -1;
      const hasEnd = typeof text === "string" && text.indexOf(END_MARKER) !== -1;
      const hasSimpleBegin =
        typeof text === "string" && new RegExp(SIMPLE_BEGIN_TAG, "i").test(text);
      const hasSimpleEnd =
        typeof text === "string" && new RegExp(SIMPLE_END_TAG, "i").test(text);
      if (hasSimpleBegin && !hasSimpleEnd) {
        return {
          ok: false,
          reason: "missing_end",
          message: "简化任务包缺少结束标记 </T>",
        };
      }
      if (hasSimpleEnd && !hasSimpleBegin) {
        return {
          ok: false,
          reason: "missing_begin",
          message: "简化任务包缺少开始标记 <T>",
        };
      }
      return {
        ok: false,
        reason: hasBegin ? "missing_end" : hasEnd ? "missing_begin" : "no_markers",
        message: hasBegin
          ? "任务包缺少结束标记 [AIDELINK_TASK_V1_END]"
          : hasEnd
            ? "任务包缺少开始标记 [AIDELINK_TASK_V1_BEGIN]"
            : "未发现任务包标记",
      };
    }

    // 简化 <T> 格式：多行时首行是标题，其余内容才是正文。
    // 单行旧格式仍保持可执行：该行既作为标题，也作为正文。
    if (found.format === "simple") {
      const content = found.simpleText;
      if (!content) {
        return {
          ok: false,
          reason: "empty_simple",
          message: "简化任务包 <T> 内容为空",
          block: found.block,
        };
      }
      const separated = splitSimpleContent(content);
      const parsed = {
        version: 2,
        format: "simple",
        title: separated.title || deriveShortTitle(content),
        objective: separated.body,
        context: [],
        requirements: [],
        constraints: [],
        acceptance: [],
        assumptions: [],
        preferred_target: "auto",
        auto_dispatch: false,
      };
      return { ok: true, block: found.block, parsed, format: "simple" };
    }

    let parsed;
    try {
      parsed = JSON.parse(found.jsonText);
    } catch (e) {
      return {
        ok: false,
        reason: "invalid_json",
        message: `任务包 JSON 解析失败：${e.message}`,
        block: found.block,
      };
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return {
        ok: false,
        reason: "invalid_json",
        message: "任务包根节点必须是 JSON 对象",
        block: found.block,
      };
    }

    if (parsed.version !== 1 && parsed.version !== "1") {
      return {
        ok: false,
        reason: "unsupported_version",
        message: `不支持的任务包版本：${JSON.stringify(parsed.version)}，仅支持 1`,
        block: found.block,
        parsed,
      };
    }
    if (typeof parsed.auto_dispatch !== "boolean") {
      return {
        ok: false,
        reason: "missing_auto_dispatch",
        message: "任务包缺少布尔类型 auto_dispatch 字段",
        block: found.block,
        parsed,
      };
    }
    const objective = typeof parsed.objective === "string" ? parsed.objective.trim() : "";
    if (!objective) {
      return {
        ok: false,
        reason: "missing_objective",
        message: "任务包缺少非空 objective 字段",
        block: found.block,
        parsed,
      };
    }
    const suppliedTitle = typeof parsed.title === "string" ? parsed.title.trim() : "";
    const title = suppliedTitle || deriveShortTitle(objective);
    parsed = { ...parsed, title, objective };

    return { ok: true, block: found.block, parsed };
  }

  /** 将任务包字段格式化成完整、可读的任务正文。 */
  function formatTaskText(pkg) {
    const parts = [];
    if (pkg && pkg.format === "simple") {
      // title 已独立写入任务字段，正文不再重复输出标题或 Objective 包装层。
      parts.push(String(pkg.objective || "").trim() || String(pkg.title || "").trim());
      parts.push("");
      parts.push("> 由 AideLink 网页任务包捕获创建，未自动派发。");
      return parts.join("\n");
    }
    parts.push(`# 任务：${pkg.title}`);
    parts.push("");
    parts.push(section("目标（Objective）", pkg.objective));
    parts.push("");
    parts.push(section("背景（Context）", pkg.context));
    parts.push("");
    parts.push(section("需求（Requirements）", pkg.requirements));
    parts.push("");
    parts.push(section("约束（Constraints）", pkg.constraints));
    parts.push("");
    parts.push(section("验收标准（Acceptance）", pkg.acceptance));
    parts.push("");
    parts.push(section("假设（Assumptions）", pkg.assumptions));
    parts.push("");
    parts.push("> 由 AideLink 网页任务包捕获创建，未自动派发。");
    return parts.join("\n");
  }

  function section(name, value) {
    const lines = [`## ${name}`];
    if (value == null) {
      lines.push("（未提供）");
      return lines.join("\n");
    }
    if (Array.isArray(value)) {
      if (!value.length) {
        lines.push("（未提供）");
        return lines.join("\n");
      }
      value.forEach((item, i) => lines.push(`${i + 1}. ${String(item).trim()}`));
      return lines.join("\n");
    }
    if (typeof value === "string" && value.trim()) {
      lines.push(value.trim());
      return lines.join("\n");
    }
    lines.push("（未提供）");
    return lines.join("\n");
  }

  /**
   * 递归规范化 JSON（键按字典序排序），保证同一任务包
   * 在键顺序或空白不同的情况下指纹一致。
   */
  function canonicalJson(value) {
    if (value === null) return "null";
    const type = typeof value;
    if (type === "string") return JSON.stringify(value);
    if (type === "number" || type === "boolean") return String(value);
    if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
    if (type === "object") {
      const keys = Object.keys(value).sort();
      return "{" + keys.map((k) => JSON.stringify(k) + ":" + canonicalJson(value[k])).join(",") + "}";
    }
    return JSON.stringify(value);
  }

  /**
   * 计算任务包指纹。sha256Hex 由调用方注入：
   * - background service worker：crypto.subtle.digest 的封装
   * - Node 测试：crypto.createHash('sha256') 的封装
   */
  function fingerprintTaskBlock(parsed, sha256Hex) {
    return sha256Hex(canonicalJson(parsed));
  }

  /**
   * 只挑选 data-message-author-role="assistant" 的消息容器。
   * 用户消息（user）、系统消息（system）一律忽略；
   * 输入框 / textarea / contenteditable 容器一律忽略。
   */
  function selectAssistantMessages(elements, getText) {
    const result = [];
    for (const el of elements || []) {
      if (!el) continue;
      const role =
        typeof el.getAttribute === "function"
          ? el.getAttribute("data-message-author-role")
          : el.role;
      if (role !== "assistant") continue;
      if (
        typeof el.matches === "function" &&
        el.matches("input, textarea, [contenteditable], [contenteditable='true']")
      ) {
        continue;
      }
      const text =
        typeof getText === "function"
          ? getText(el)
          : typeof el.textContent === "string"
            ? el.textContent
            : "";
      result.push({ element: el, role, text: String(text || "") });
    }
    return result;
  }

  /**
   * 组装提交给 POST /api/tasks/create 的请求体。
   * 无论任务包中 auto_dispatch / preferred_target 是什么值，
   * 第一版一律强制 auto_dispatch=false、target_ide=auto。
   */
  function buildCreatePayload(pkg, rawBlock) {
    return {
      title: String(pkg.title || "").trim(),
      text: formatTaskText(pkg),
      original_text: String(rawBlock || ""),
      source: "web",
      surface: "web",
      target_ide: "auto",
      auto_dispatch: false,
      priority:
        typeof pkg.priority === "string" && pkg.priority.trim() ? pkg.priority.trim() : "medium",
      owned_paths: Array.isArray(pkg.owned_paths) ? pkg.owned_paths.map(String) : [],
    };
  }

  /**
   * 合并去重记录并裁剪：
   * - 同指纹记录去重（保留新记录）
   * - 超过 maxAgeMs 的过期记录删除
   * - 超过 maxRecords 时只保留最新的记录
   */
  function mergeDedupeRecord(records, record, options) {
    const opts = options || {};
    const maxRecords = opts.maxRecords > 0 ? opts.maxRecords : 300;
    const maxAgeMs = opts.maxAgeMs > 0 ? opts.maxAgeMs : 180 * 24 * 3600 * 1000;
    const now = Date.now();
    let list = Array.isArray(records)
      ? records.filter((r) => r && typeof r === "object")
      : [];
    list = list.filter((r) => r.fingerprint !== record.fingerprint);
    list.push(record);
    list = list.filter((r) => now - Number(r.createdAt || 0) <= maxAgeMs);
    if (list.length > maxRecords) list = list.slice(list.length - maxRecords);
    return list;
  }

  /**
   * 根据去重记录与服务端核实结果决定后续动作，防止“幽灵去重”：
   * 服务器上的任务被删除后，指纹记录不应永久阻止重新创建。
   *
   * verification 由调用方传入：{ confirmed: boolean, exists?: boolean }
   * - 未提供 / confirmed=false：无法核实，保持记录并重试（action=blocked）
   * - confirmed && exists：任务仍存在，判定为重复（action=duplicate）
   * - confirmed && !exists：任务已删除，清除记录并重新创建（action=purge_and_create）
   * - 记录缺少 task_id：无法核实，同样视为陈旧记录（action=purge_and_create）
   */
  function resolveDedupeState(record, verification) {
    if (!record) return { action: "create" };
    if (!record.task_id) {
      return { action: "purge_and_create", reason: "missing_task_id" };
    }
    if (!verification || verification.confirmed !== true) {
      return {
        action: "blocked",
        message: `无法核实任务 ${record.task_id} 是否仍存在，保留去重记录`,
      };
    }
    if (verification.exists === true) {
      return { action: "duplicate", task_id: record.task_id };
    }
    return { action: "purge_and_create", reason: "task_not_found" };
  }

  /**
   * 从去重记录与服务端任务列表中挑选“已完成/失败但尚未回填 ChatGPT”的任务。
   * records: 扩展去重记录 [{ task_id, title, feedbackAt? }]
   * tasks: 服务端 /api/tasks 全量任务列表
   * 返回 [{ task_id, title, summary, error, status }]，按去重记录原顺序。
   */
  function pickFeedbackPending(records, tasks) {
    const byId = new Map();
    for (const t of tasks || []) {
      if (t && t.task_id) byId.set(t.task_id, t);
    }
    const pending = [];
    for (const r of records || []) {
      if (!r || typeof r !== "object") continue;
      if (!r.task_id || r.feedbackAt) continue;
      const t = byId.get(r.task_id);
      if (!t) continue;
      const status = t.status;
      if (status !== "done" && status !== "failed") continue;
      pending.push({
        task_id: r.task_id,
        title: String(t.title || r.title || "").trim(),
        summary: String(t.summary || "").trim(),
        error: String(t.error || "").trim(),
        status,
      });
    }
    return pending;
  }

  /** 将待回填任务格式化为可直接粘贴进 ChatGPT 输入框的文本。 */
  function formatFeedbackText(items) {
    const parts = [];
    for (const item of items || []) {
      const name = item && item.title ? item.title : "未命名任务";
      const head = item && item.status === "failed" ? `❌ 任务失败：${name}` : `✅ 任务已完成：${name}`;
      const body = [item && item.summary, item && item.error]
        .map((s) => String(s || "").trim())
        .filter(Boolean)
        .join("\n");
      parts.push(head + (body ? `\n${body}` : ""));
    }
    return parts.join("\n\n");
  }

  /**
   * 决定是否自动发送执行回执（自动发送到当前 ChatGPT 会话）。
   * 保守规则：主开关 autoSendReceipt 必须开启；待回填列表必须非空且
   * 状态一致（全部 done 或全部 failed），并按对应子开关放行；
   * 混合状态一律回退手动（只填输入框，不自动发送）。
   */
  function decideAutoSendReceipt(pending, settings) {
    if (
      !settings ||
      settings.autoSendReceipt !== true ||
      !Array.isArray(pending) ||
      !pending.length
    ) {
      return false;
    }
    const statuses = new Set();
    for (const item of pending) {
      if (!item || typeof item.status !== "string") return false;
      statuses.add(item.status);
    }
    if (statuses.size !== 1) return false;
    const status = statuses.values().next().value;
    if (status === "done") return settings.autoSendOnSuccess === true;
    if (status === "failed") return settings.autoSendOnFailure === true;
    return false;
  }

  /** 判断页面是否属于 ChatGPT 域名（chatgpt.com / chat.openai.com）。 */
  function isChatGPTUrl(href) {
    try {
      const hostname = new URL(String(href || "")).hostname.toLowerCase();
      return (
        hostname === "chatgpt.com" ||
        hostname.endsWith(".chatgpt.com") ||
        hostname === "chat.openai.com" ||
        hostname.endsWith(".chat.openai.com")
      );
    } catch (e) {
      return false;
    }
  }

  return {
    BEGIN_MARKER,
    END_MARKER,
    SIMPLE_BEGIN_TAG,
    SIMPLE_END_TAG,
    parseAideCommand,
    AIDE_KNOWN_COMMANDS,
    extractTaskBlock,
    extractSimpleBlock,
    unwrapCodeFence,
    deriveShortTitle,
    splitSimpleContent,
    parseTaskPackage,
    formatTaskText,
    canonicalJson,
    fingerprintTaskBlock,
    selectAssistantMessages,
    buildCreatePayload,
    mergeDedupeRecord,
    resolveDedupeState,
    pickFeedbackPending,
    formatFeedbackText,
    decideAutoSendReceipt,
    isChatGPTUrl,
  };
});
