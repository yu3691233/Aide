/**
 * AideLink 任务包纯逻辑自动测试（无第三方依赖，Node 内置 assert + crypto）。
 * 运行方式：node tests/task-package-parser.test.js
 */
"use strict";

const assert = require("node:assert");
const crypto = require("node:crypto");
const path = require("node:path");

const lib = require(path.join(__dirname, "..", "aidelink-task-package-parser.js"));

const sha256Hex = (text) =>
  crypto.createHash("sha256").update(String(text), "utf8").digest("hex");

const FULL_BEGIN = lib.BEGIN_MARKER;
const FULL_END = lib.END_MARKER;
const SIMPLE_BEGIN = lib.SIMPLE_BEGIN_TAG;
const SIMPLE_END = lib.SIMPLE_END_TAG;

function wrap(json) {
  return `${FULL_BEGIN}\n${json}\n${FULL_END}`;
}

const VALID_PKG = {
  version: 1,
  title: "实现 ChatGPT 网页任务包监听",
  objective: "扩展浏览器插件，识别助手回复中的任务包并创建草稿。",
  context: ["项目根目录为 F:\\aide", "现有扩展位于 tools/component-locator/locator-extension/"],
  requirements: ["监听只在 ChatGPT 域名启用", "使用 MutationObserver 增量监听"],
  constraints: ["不自动派发任务", "不修改 Server 接口"],
  acceptance: ["只创建一个草稿", "source 为 web"],
  assumptions: ["AideLink 服务运行在 localhost:5000"],
  preferred_target: "codex",
  auto_dispatch: true, // 故意设为 true，验证插件强制覆盖
};

const OTHER_PKG = {
  ...VALID_PKG,
  title: "另一个不同的任务包",
  objective: "完全不同的目标内容，用于验证指纹差异。",
};

let passed = 0;
function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  ok - ${name}`);
  } catch (e) {
    console.error(`  FAIL - ${name}`);
    console.error(`    ${e && e.stack ? e.stack : e}`);
    process.exitCode = 1;
  }
}

console.log("任务包边界识别");

test("简化格式：只有 <T> 开始标签 -> missing_end", () => {
  const res = lib.parseTaskPackage(`${SIMPLE_BEGIN}一句话目标`);
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "missing_end");
});

test("简化格式：只有 </T> 结束标签 -> missing_begin", () => {
  const res = lib.parseTaskPackage(`一句话目标${SIMPLE_END}`);
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "missing_begin");
});

test("半截任务包：只有开始标记 -> missing_end", () => {
  const res = lib.parseTaskPackage(`${FULL_BEGIN}\n{"version":1}`);
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "missing_end");
});

test("半截任务包：只有结束标记 -> missing_begin", () => {
  const res = lib.parseTaskPackage(`{"version":1}\n${FULL_END}`);
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "missing_begin");
});

test("普通文本（无标记）-> no_markers", () => {
  const res = lib.parseTaskPackage("今天天气不错");
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "no_markers");
});

test("空文本 / 非字符串 -> no_markers", () => {
  assert.strictEqual(lib.parseTaskPackage("").ok, false);
  assert.strictEqual(lib.parseTaskPackage(null).ok, false);
});

console.log("合法任务包解析");

test("简化格式：单行 <T>一句话</T> -> ok，标题=目标，精简正文", () => {
  const raw = `${SIMPLE_BEGIN}修复任务筛选框的按钮状态不同步问题${SIMPLE_END}`;
  const res = lib.parseTaskPackage(`助手说明：\n${raw}\n后续补充`);
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.format, "simple");
  assert.strictEqual(res.block, raw);
  assert.strictEqual(res.parsed.version, 2);
  assert.strictEqual(res.parsed.format, "simple");
  assert.strictEqual(res.parsed.title, "修复任务筛选框的按钮状态不同步问题");
  assert.strictEqual(res.parsed.objective, "修复任务筛选框的按钮状态不同步问题");
  assert.strictEqual(res.parsed.auto_dispatch, false);
  const text = lib.formatTaskText(res.parsed);
  assert.ok(text.includes("修复任务筛选框的按钮状态不同步问题"));
  assert.ok(!text.includes("需求（Requirements）"), "精简正文不应包含旧格式章节");
});

test("简化格式：多行内容 -> 第一行为标题，其余内容为正文", () => {
  const content = "修复任务筛选框按钮状态\n用户反复点击时按钮状态不同步，需要恢复为始终一致。";
  const res = lib.parseTaskPackage(`${SIMPLE_BEGIN}\n${content}\n${SIMPLE_END}`);
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.parsed.title, "修复任务筛选框按钮状态");
  assert.strictEqual(
    res.parsed.objective,
    "用户反复点击时按钮状态不同步，需要恢复为始终一致。"
  );
  const text = lib.formatTaskText(res.parsed);
  assert.ok(text.includes("用户反复点击时按钮状态不同步"));
  assert.ok(!text.includes("修复任务筛选框按钮状态"), "正文不应再次展示任务标题");
  assert.ok(!text.includes("目标（Objective）"), "简化正文不应添加重复包装层");
});

test("简化格式：标题前缀与 Markdown 标记会被清理", () => {
  const res = lib.parseTaskPackage(
    `${SIMPLE_BEGIN}\n# 标题：优化任务包解析\n保留真正需要执行的正文。\n${SIMPLE_END}`
  );
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.parsed.title, "优化任务包解析");
  assert.strictEqual(res.parsed.objective, "保留真正需要执行的正文。");
});

test("deriveShortTitle：未提供标题时从正文首句提取并限制长度", () => {
  const longBody = "这是一个没有单独标题但正文非常详细的任务说明，需要自动生成简短标题并保留原始目标。后续说明。";
  const title = lib.deriveShortTitle(longBody, 16);
  assert.strictEqual(title, "这是一个没有单独标题但正文非常详…");
  assert.ok(Array.from(title).length <= 17);
});

test("简化格式：标签大小写不敏感（<t>）", () => {
  const res = lib.parseTaskPackage("<t>一个小写标签任务</t>");
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.parsed.title, "一个小写标签任务");
});

test("简化格式：空内容 -> empty_simple，不创建", () => {
  const res = lib.parseTaskPackage(`${SIMPLE_BEGIN}   ${SIMPLE_END}`);
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "empty_simple");
});

test("简化格式与旧格式并存 -> 优先捕获 <T> 新格式", () => {
  const simple = `${SIMPLE_BEGIN}优先捕获新格式任务${SIMPLE_END}`;
  const legacy = wrap(JSON.stringify(VALID_PKG));
  const res = lib.parseTaskPackage(`${simple}\n\n${legacy}`);
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.format, "simple");
  assert.strictEqual(res.parsed.title, "优先捕获新格式任务");
});

test("简化格式：指纹稳定（同内容两次一致）", async () => {
  const a = lib.parseTaskPackage(`${SIMPLE_BEGIN}统一插件品牌形象${SIMPLE_END}`).parsed;
  const b = lib.parseTaskPackage(`<t>统一插件品牌形象</t>`).parsed;
  const fa = await lib.fingerprintTaskBlock(a, sha256Hex);
  const fb = await lib.fingerprintTaskBlock(b, sha256Hex);
  assert.strictEqual(fa, fb);
  assert.match(fa, /^[0-9a-f]{64}$/);
});

test("简化格式：提交载荷强制 web/auto/不自动派发", () => {
  const raw = `${SIMPLE_BEGIN}新建一个精简任务${SIMPLE_END}`;
  const parsed = lib.parseTaskPackage(raw).parsed;
  const payload = lib.buildCreatePayload(parsed, raw);
  assert.strictEqual(payload.auto_dispatch, false);
  assert.strictEqual(payload.target_ide, "auto");
  assert.strictEqual(payload.source, "web");
  assert.strictEqual(payload.surface, "web");
  assert.strictEqual(payload.original_text, raw);
  assert.strictEqual(payload.title, "新建一个精简任务");
  assert.ok(payload.text.includes("新建一个精简任务"));
});

test("selectAssistantMessages 保留含 <T> 标签的助手消息", () => {
  const assistant = fakeEl("assistant", `${SIMPLE_BEGIN}一句话任务${SIMPLE_END}`);
  const selected = lib.selectAssistantMessages([assistant], (el) => el.textContent);
  assert.strictEqual(selected.length, 1);
  assert.ok(selected[0].text.includes(SIMPLE_BEGIN));
});

test("合法完整任务包 -> ok，且 block 保留两侧标记", () => {
  const raw = wrap(JSON.stringify(VALID_PKG));
  const res = lib.parseTaskPackage(`助手的前置说明：\n${raw}\n后续补充说明`);
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.block, raw);
  assert.strictEqual(res.parsed.version, 1);
  assert.strictEqual(res.parsed.title, VALID_PKG.title);
  assert.strictEqual(res.parsed.objective, VALID_PKG.objective);
});

test("JSON 被 ```json 代码围栏包裹时仍可解析", () => {
  const raw = wrap("```json\n" + JSON.stringify(VALID_PKG) + "\n```");
  const res = lib.parseTaskPackage(raw);
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.parsed.title, VALID_PKG.title);
});

test("版本号为字符串 '1' 时按版本 1 接受", () => {
  const pkg = { ...VALID_PKG, version: "1" };
  const res = lib.parseTaskPackage(wrap(JSON.stringify(pkg)));
  assert.strictEqual(res.ok, true);
});

console.log("无效任务包拒绝");

test("无效 JSON -> invalid_json，不创建", () => {
  const res = lib.parseTaskPackage(`${FULL_BEGIN}\n{这不是合法 JSON\n${FULL_END}`);
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "invalid_json");
});

test("根节点不是对象 -> invalid_json", () => {
  const res = lib.parseTaskPackage(wrap("[1,2,3]"));
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "invalid_json");
});

test("version 不支持 -> unsupported_version", () => {
  const res = lib.parseTaskPackage(wrap(JSON.stringify({ ...VALID_PKG, version: 2 })));
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "unsupported_version");
});

test("缺少 auto_dispatch -> missing_auto_dispatch", () => {
  const { auto_dispatch, ...pkg } = VALID_PKG;
  const res = lib.parseTaskPackage(wrap(JSON.stringify(pkg)));
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "missing_auto_dispatch");
});

test("旧 JSON title 为空 -> 从 objective 自动提取短标题", () => {
  const res = lib.parseTaskPackage(wrap(JSON.stringify({ ...VALID_PKG, title: "  " })));
  assert.strictEqual(res.ok, true);
  assert.ok(res.parsed.title);
  assert.strictEqual(res.parsed.objective, VALID_PKG.objective);
});

test("旧 JSON 未提供 title -> 从 objective 自动提取短标题", () => {
  const { title, ...pkg } = VALID_PKG;
  const res = lib.parseTaskPackage(wrap(JSON.stringify(pkg)));
  assert.strictEqual(res.ok, true);
  assert.ok(res.parsed.title.length <= 31);
  assert.strictEqual(res.parsed.objective, VALID_PKG.objective);
});

test("objective 为空 -> missing_objective", () => {
  const res = lib.parseTaskPackage(wrap(JSON.stringify({ ...VALID_PKG, objective: "" })));
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "missing_objective");
});

console.log("正文格式化");

test("formatTaskText 完整包含主要字段", () => {
  const text = lib.formatTaskText(VALID_PKG);
  for (const keyword of [
    VALID_PKG.title,
    VALID_PKG.objective,
    VALID_PKG.context[0],
    VALID_PKG.requirements[0],
    VALID_PKG.constraints[0],
    VALID_PKG.acceptance[0],
    VALID_PKG.assumptions[0],
    "目标（Objective）",
    "需求（Requirements）",
    "约束（Constraints）",
    "验收标准（Acceptance）",
  ]) {
    assert.ok(text.includes(keyword), `正文缺少: ${keyword}`);
  }
});

console.log("去重指纹");

test("同一任务包（键顺序不同 / 空白不同）指纹一致", async () => {
  const a = wrap(JSON.stringify(VALID_PKG));
  const shuffled = {
    auto_dispatch: true,
    context: VALID_PKG.context,
    requirements: VALID_PKG.requirements,
    title: VALID_PKG.title,
    objective: VALID_PKG.objective,
    constraints: VALID_PKG.constraints,
    assumptions: VALID_PKG.assumptions,
    acceptance: VALID_PKG.acceptance,
    version: 1,
    preferred_target: "codex",
  };
  const b = wrap(JSON.stringify(shuffled, null, 2));
  const fa = await lib.fingerprintTaskBlock(lib.parseTaskPackage(a).parsed, sha256Hex);
  const fb = await lib.fingerprintTaskBlock(lib.parseTaskPackage(b).parsed, sha256Hex);
  assert.strictEqual(fa, fb);
  assert.match(fa, /^[0-9a-f]{64}$/);
});

test("两个不同任务包指纹不同", async () => {
  const fa = await lib.fingerprintTaskBlock(VALID_PKG, sha256Hex);
  const fb = await lib.fingerprintTaskBlock(OTHER_PKG, sha256Hex);
  assert.notStrictEqual(fa, fb);
});

test("mergeDedupeRecord 同指纹去重", () => {
  const r1 = { fingerprint: "abc", task_id: "t1", createdAt: Date.now() };
  const r2 = { fingerprint: "abc", task_id: "t2", createdAt: Date.now() };
  const list = lib.mergeDedupeRecord([r1], r2);
  assert.strictEqual(list.length, 1);
  assert.strictEqual(list[0].task_id, "t2");
});

test("mergeDedupeRecord 裁剪历史上限并过期清理", () => {
  const now = Date.now();
  const old = { fingerprint: "old", task_id: "t-old", createdAt: now - 200 * 24 * 3600 * 1000 };
  const r1 = { fingerprint: "f1", task_id: "t1", createdAt: now };
  const r2 = { fingerprint: "f2", task_id: "t2", createdAt: now };
  const list = lib.mergeDedupeRecord([old, r1], r2, { maxRecords: 2, maxAgeMs: 180 * 24 * 3600 * 1000 });
  assert.ok(!list.some((r) => r.fingerprint === "old"), "过期记录应被删除");
  assert.strictEqual(list.length, 2);
});

test("resolveDedupeState：无记录 -> create", () => {
  const d = lib.resolveDedupeState(null, { confirmed: true, exists: true });
  assert.strictEqual(d.action, "create");
});

test("resolveDedupeState：服务端确认任务仍存在 -> duplicate", () => {
  const d = lib.resolveDedupeState(
    { fingerprint: "f", task_id: "task-1" },
    { confirmed: true, exists: true }
  );
  assert.strictEqual(d.action, "duplicate");
  assert.strictEqual(d.task_id, "task-1");
});

test("resolveDedupeState：服务端确认任务已删除 -> purge_and_create", () => {
  const d = lib.resolveDedupeState(
    { fingerprint: "f", task_id: "task-deleted" },
    { confirmed: true, exists: false }
  );
  assert.strictEqual(d.action, "purge_and_create");
  assert.strictEqual(d.reason, "task_not_found");
});

test("resolveDedupeState：记录缺少 task_id -> purge_and_create", () => {
  const d = lib.resolveDedupeState({ fingerprint: "f" }, { confirmed: true, exists: true });
  assert.strictEqual(d.action, "purge_and_create");
  assert.strictEqual(d.reason, "missing_task_id");
});

test("resolveDedupeState：服务离线无法核实 -> blocked（保留记录并重试）", () => {
  const d = lib.resolveDedupeState(
    { fingerprint: "f", task_id: "task-1" },
    { confirmed: false, error: "网络错误" }
  );
  assert.strictEqual(d.action, "blocked");
  assert.ok(d.message.includes("task-1"));
  const d2 = lib.resolveDedupeState({ fingerprint: "f", task_id: "task-1" }, null);
  assert.strictEqual(d2.action, "blocked");
});

console.log("任务完成回填挑选");

test("pickFeedbackPending：done 且无 feedbackAt -> 待回填", () => {
  const records = [{ fingerprint: "f", task_id: "t1", title: "旧标题" }];
  const tasks = [{ task_id: "t1", title: "新标题", status: "done", summary: "完成摘要" }];
  const pending = lib.pickFeedbackPending(records, tasks);
  assert.strictEqual(pending.length, 1);
  assert.strictEqual(pending[0].task_id, "t1");
  assert.strictEqual(pending[0].title, "新标题");
  assert.strictEqual(pending[0].status, "done");
  assert.strictEqual(pending[0].summary, "完成摘要");
});

test("pickFeedbackPending：已回填 feedbackAt -> 跳过", () => {
  const records = [{ task_id: "t1", feedbackAt: 12345 }];
  const tasks = [{ task_id: "t1", status: "done", summary: "x" }];
  assert.strictEqual(lib.pickFeedbackPending(records, tasks).length, 0);
});

test("pickFeedbackPending：running/draft/任务不存在 -> 跳过", () => {
  const records = [
    { task_id: "t-running" },
    { task_id: "t-draft" },
    { task_id: "t-missing" },
  ];
  const tasks = [
    { task_id: "t-running", status: "running", summary: "" },
    { task_id: "t-draft", status: "draft", summary: "" },
  ];
  assert.strictEqual(lib.pickFeedbackPending(records, tasks).length, 0);
});

test("pickFeedbackPending：failed 任务也会被回填", () => {
  const records = [{ task_id: "t1" }];
  const tasks = [{ task_id: "t1", status: "failed", error: "构建失败" }];
  const pending = lib.pickFeedbackPending(records, tasks);
  assert.strictEqual(pending.length, 1);
  assert.strictEqual(pending[0].status, "failed");
  assert.strictEqual(pending[0].error, "构建失败");
});

test("formatFeedbackText：done 前缀 + summary；failed 前缀 + error；多条用空行分隔", () => {
  const text = lib.formatFeedbackText([
    { task_id: "t1", title: "改图标", status: "done", summary: "已替换为官方图标" },
    { task_id: "t2", title: "修 bug", status: "failed", error: "复现失败" },
  ]);
  assert.ok(text.includes("✅ 任务已完成：改图标"));
  assert.ok(text.includes("已替换为官方图标"));
  assert.ok(text.includes("❌ 任务失败：修 bug"));
  assert.ok(text.includes("复现失败"));
  assert.ok(text.includes("\n\n"));
});

test("formatFeedbackText：空列表 -> 空字符串", () => {
  assert.strictEqual(lib.formatFeedbackText([]), "");
});

console.log("<AIDE> 指令解析（整条严格匹配）");

test("AIDE：完整指令块 -> ok，解析 command_id / command", () => {
  const res = lib.parseAideCommand(
    '<AIDE id="20260804-022015-a7f3">dispatch_next</AIDE>'
  );
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.command_id, "20260804-022015-a7f3");
  assert.strictEqual(res.command, "dispatch_next");
  assert.deepStrictEqual(res.arguments, {});
  assert.strictEqual(res.block, '<AIDE id="20260804-022015-a7f3">dispatch_next</AIDE>');
});

test("AIDE：短格式 <AIDE:xxx> -> ok", () => {
  const res = lib.parseAideCommand("<AIDE:a7f3k9>complete_current</AIDE>");
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.command_id, "a7f3k9");
  assert.strictEqual(res.command, "complete_current");
});

test("AIDE：解释性文本不执行（前后缀）", () => {
  const res = lib.parseAideCommand(
    '你可以使用下面的命令：\n\n<AIDE id="example">dispatch_next</AIDE>'
  );
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "not_whole_message");
});

test("AIDE：Markdown 代码块中的指令不执行", () => {
  const res = lib.parseAideCommand(
    '```\n<AIDE id="example">dispatch_next</AIDE>\n```'
  );
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "not_whole_message");
});

test("AIDE：缺少 command_id -> invalid_command_id", () => {
  const res = lib.parseAideCommand("<AIDE>dispatch_next</AIDE>");
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "invalid_command_id");
});

test("AIDE：非法 command_id 字符 -> invalid_command_id", () => {
  const res = lib.parseAideCommand('<AIDE id="bad id!">dispatch_next</AIDE>');
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "invalid_command_id");
});

test("AIDE：auto_dispatch:on -> command + value 参数", () => {
  const res = lib.parseAideCommand('<AIDE id="cmd-1">auto_dispatch:on</AIDE>');
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.command, "auto_dispatch");
  assert.deepStrictEqual(res.arguments, { value: "on" });
});

test("AIDE：未知指令 -> unsupported_command", () => {
  const res = lib.parseAideCommand('<AIDE id="cmd-1">rm_rf</AIDE>');
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "unsupported_command");
});

test("AIDE：空指令内容 -> empty_command", () => {
  const res = lib.parseAideCommand('<AIDE id="cmd-1">   </AIDE>');
  assert.strictEqual(res.ok, false);
  assert.strictEqual(res.reason, "empty_command");
});

test("AIDE：整条消息含多余空白仍可匹配（trim 后严格等于）", () => {
  const res = lib.parseAideCommand(
    '  \n <AIDE id="cmd-2">status</AIDE>  \n '
  );
  assert.strictEqual(res.ok, true);
  assert.strictEqual(res.command, "status");
});

console.log("自动发送回执决策");

test("decideAutoSendReceipt：主开关关闭 -> 不自动发送", () => {
  const settings = { autoSendReceipt: false, autoSendOnSuccess: true };
  assert.strictEqual(
    lib.decideAutoSendReceipt([{ status: "done" }], settings),
    false
  );
});

test("decideAutoSendReceipt：done + 成功开关开启 -> 自动发送", () => {
  const settings = { autoSendReceipt: true, autoSendOnSuccess: true, autoSendOnFailure: false };
  assert.strictEqual(
    lib.decideAutoSendReceipt([{ status: "done" }], settings),
    true
  );
});

test("decideAutoSendReceipt：done 但成功开关关闭 -> 不自动发送", () => {
  const settings = { autoSendReceipt: true, autoSendOnSuccess: false, autoSendOnFailure: true };
  assert.strictEqual(
    lib.decideAutoSendReceipt([{ status: "done" }], settings),
    false
  );
});

test("decideAutoSendReceipt：failed + 失败开关开启 -> 自动发送", () => {
  const settings = { autoSendReceipt: true, autoSendOnSuccess: true, autoSendOnFailure: true };
  assert.strictEqual(
    lib.decideAutoSendReceipt([{ status: "failed" }], settings),
    true
  );
});

test("decideAutoSendReceipt：混合状态 -> 回退手动不自动发送", () => {
  const settings = { autoSendReceipt: true, autoSendOnSuccess: true, autoSendOnFailure: true };
  assert.strictEqual(
    lib.decideAutoSendReceipt([{ status: "done" }, { status: "failed" }], settings),
    false
  );
});

test("decideAutoSendReceipt：空列表 -> 不自动发送", () => {
  const settings = { autoSendReceipt: true, autoSendOnSuccess: true, autoSendOnFailure: true };
  assert.strictEqual(lib.decideAutoSendReceipt([], settings), false);
});

console.log("用户消息忽略");

function fakeEl(role, text, editable) {
  return {
    role,
    textContent: text,
    getAttribute(name) {
      return name === "data-message-author-role" ? this.role : null;
    },
    matches(selector) {
      return editable && selector.indexOf("contenteditable") !== -1;
    },
  };
}

test("selectAssistantMessages 只保留 assistant 消息", () => {
  const user = fakeEl("user", wrap(JSON.stringify(VALID_PKG)));
  const assistant = fakeEl("assistant", wrap(JSON.stringify(VALID_PKG)));
  const system = fakeEl("system", "system note");
  const selected = lib.selectAssistantMessages([user, assistant, system], (el) => el.textContent);
  assert.strictEqual(selected.length, 1);
  assert.strictEqual(selected[0].role, "assistant");
  assert.ok(selected[0].text.includes(lib.BEGIN_MARKER));
});

test("assistant 但为 contenteditable 容器时忽略", () => {
  const editable = fakeEl("assistant", wrap(JSON.stringify(VALID_PKG)), true);
  const selected = lib.selectAssistantMessages([editable], (el) => el.textContent);
  assert.strictEqual(selected.length, 0);
});

console.log("提交载荷强制覆盖");

test("auto_dispatch=true 被强制为 false，preferred_target=codex 被强制为 auto", () => {
  const raw = wrap(JSON.stringify(VALID_PKG));
  const payload = lib.buildCreatePayload(VALID_PKG, raw);
  assert.strictEqual(payload.auto_dispatch, false);
  assert.strictEqual(payload.target_ide, "auto");
  assert.strictEqual(payload.source, "web");
  assert.strictEqual(payload.surface, "web");
  assert.strictEqual(payload.original_text, raw);
  assert.strictEqual(payload.title, VALID_PKG.title);
  assert.ok(payload.text.includes(VALID_PKG.objective));
  assert.ok(Array.isArray(payload.owned_paths));
});

test("任务包 auto_dispatch=false 时同样保持 false", () => {
  const pkg = { ...VALID_PKG, auto_dispatch: false };
  const payload = lib.buildCreatePayload(pkg, wrap(JSON.stringify(pkg)));
  assert.strictEqual(payload.auto_dispatch, false);
});

console.log("域名门控");

test("isChatGPTUrl 识别 chatgpt.com / chat.openai.com", () => {
  assert.strictEqual(lib.isChatGPTUrl("https://chatgpt.com/c/abc"), true);
  assert.strictEqual(lib.isChatGPTUrl("https://chat.openai.com/chat"), true);
  assert.strictEqual(lib.isChatGPTUrl("https://www.google.com"), false);
  assert.strictEqual(lib.isChatGPTUrl("https://localhost:5000"), false);
});

console.log(`\n通过 ${passed} 项测试`);
if (process.exitCode) {
  console.error("存在失败用例");
}
