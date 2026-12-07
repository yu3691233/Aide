/* Focused browser acceptance for the mobile PWA (Android single-workspace layout).
 * All bridge APIs run against tests/support/mobile_preview.py on an ephemeral loopback-only port. */
'use strict';

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const readline = require('node:readline');

const root = path.resolve(__dirname, '..');
const support = path.join(__dirname, 'support', 'mobile_preview.py');
const playwrightModule = process.env.AIDELINK_PLAYWRIGHT_MODULE || 'playwright';
const { chromium } = require(playwrightModule);
const outputDir = path.join(os.tmpdir(), 'aidelink-mobile-acceptance');
fs.mkdirSync(outputDir, { recursive: true });

const python = spawn(process.env.PYTHON || 'python', [support], { cwd: root, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
const lines = readline.createInterface({ input: python.stdout });
let baseURL;
let startupError = '';
python.stderr.on('data', (chunk) => { startupError += chunk.toString(); });
const ready = new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error(`Preview host did not start. ${startupError}`)), 15000);
  lines.once('line', (line) => {
    clearTimeout(timer);
    try {
      const data = JSON.parse(line);
      baseURL = data.url;
      resolve();
    } catch (error) {
      reject(new Error(`Invalid preview startup response: ${line}\n${startupError}\n${error}`));
    }
  });
  python.once('error', reject);
  python.once('exit', (code) => reject(new Error(`Preview host exited (${code}). ${startupError}`)));
});

async function readState(page) {
  return page.evaluate(async () => (await fetch('/__test/state')).json());
}

async function setScenario(page, scenario) {
  await page.evaluate(async (value) => {
    await fetch('/__test/control', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scenario: value }) });
  }, scenario);
}

async function setCropProfile(page, crop_profile) {
  await page.evaluate(async (value) => {
    await fetch('/__test/control', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ crop_profile: value }) });
  }, crop_profile);
}

async function expectRequest(page, pathPart, method = 'POST') {
  await page.waitForFunction(({ pathPart: target, method: verb }) => {
    return fetch('/__test/state').then((r) => r.json()).then((s) => s.requests.some((item) => item.path.includes(target) && item.method === verb));
  }, { pathPart, method }, { timeout: 7000 });
  const state = await readState(page);
  return state.requests.filter((item) => item.path.includes(pathPart) && item.method === method).at(-1);
}

async function assertMonitorFooterLayout(page, width, height) {
  await page.setViewportSize({ width, height });
  await page.waitForTimeout(50);
  const before = await page.evaluate(() => {
    const rect = (selector) => {
      const { top, bottom, left, right, height: boxHeight } = document.querySelector(selector).getBoundingClientRect();
      return { top, bottom, left, right, height: boxHeight };
    };
    const tasks = document.querySelector('#tasks-list');
    return {
      viewport: { width: innerWidth, height: innerHeight },
      document: { width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight },
      footer: rect('#chat-input-bar'),
      header: rect('#top-bar'),
      main: rect('#main-content'),
      tasks: { clientHeight: tasks.clientHeight, scrollHeight: tasks.scrollHeight, scrollTop: tasks.scrollTop },
      input: rect('#chat-input'),
    };
  });
  assert.ok(before.document.width <= width, `${width}x${height}: document has horizontal overflow`);
  assert.ok(before.document.height <= height + 1, `${width}x${height}: document has vertical overflow`);
  assert.ok(Math.abs(before.footer.bottom - height) <= 1, `${width}x${height}: footer is not attached to the viewport bottom (${before.footer.bottom})`);
  assert.ok(before.footer.top >= before.main.top && before.footer.bottom <= height, `${width}x${height}: footer is outside the visible app`);
  assert.ok(before.tasks.clientHeight < before.tasks.scrollHeight, `${width}x${height}: task feed should scroll independently`);

  await page.locator('#tasks-list').evaluate((list) => { list.scrollTop = list.scrollHeight; });
  const after = await page.locator('#chat-input-bar').evaluate((footer) => {
    const { top, bottom } = footer.getBoundingClientRect();
    return { top, bottom, scrollTop: document.querySelector('#tasks-list').scrollTop };
  });
  assert.ok(after.scrollTop > 0, 'long task feed should scroll');
  assert.equal(after.top, before.footer.top, 'scrolling tasks must not move the input bar');
  assert.equal(after.bottom, before.footer.bottom, 'scrolling tasks must not move the input bar');
  assert.ok(before.input.height <= 96, 'input should stay within its bounded multi-line height');
}

async function run() {
  await ready;
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  const pageErrors = [];
  const dialogs = [];
  page.on('pageerror', (error) => pageErrors.push(error.message));
  page.on('dialog', async (dialog) => {
    dialogs.push(dialog.message());
    await dialog.dismiss();
  });

  try {
    const response = await page.goto(`${baseURL}/mobile/`, { waitUntil: 'networkidle' });
    assert.equal(response.status(), 200, 'mobile entry should load');

    // 1. Android single-workspace layout checks:
    // NO bottom navigation and NO separate Aide tab!
    assert.equal(await page.locator('#bottom-nav').count(), 0, 'bottom nav must not exist in IDE-only layout');
    assert.equal(await page.locator('[data-nav="aidelink"]').count(), 0, 'independent Aide page must be removed');

    // Top Bar elements
    await page.locator('#top-bar').waitFor();
    await page.locator('#ide-select').waitFor();
    await page.locator('#btn-open-settings').waitFor();

    // Upper monitor and lower tasks co-exist on the same page
    await page.locator('#panel-screenshot').waitFor({ state: 'visible' });
    await page.locator('#panel-tasks').waitFor({ state: 'visible' });
    await page.locator('#chat-input-bar').waitFor({ state: 'visible' });
    await page.evaluate(() => window.__AideLinkMobileTestHarness?.stopPolling());
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot);

    assert.equal(await page.locator('#task-detail-dialog').isVisible(), false, 'closed task dialog must not cover the app');
    assert.equal(await page.locator('#settings-dialog').isVisible(), false, 'closed settings dialog must not cover the app');

    // Manifest and Apple meta
    assert.ok(await page.locator('link[rel="manifest"]').getAttribute('href'), 'PWA manifest must be discoverable');
    assert.equal(await page.locator('meta[name="apple-mobile-web-app-capable"]').getAttribute('content'), 'yes', 'iOS home-screen metadata should be present');

    // 2. Settings dialog & project selection inside settings:
    await page.locator('#btn-open-settings').click();
    await page.locator('#settings-dialog').waitFor({ state: 'visible' });
    await page.locator('#settings-sw-state').getByText('离线页面缓存已启用').waitFor({ timeout: 10000 });
    assert.equal(await page.locator('#link-desktop-dashboard').getAttribute('href'), '/?desktop=1');

    // Select second project inside settings
    await page.locator('.project-item[data-path="C:/Projects/second"]').click();
    const selected = await expectRequest(page, '/api/projects/select');
    assert.deepEqual(selected.json, { path: 'C:/Projects/second' });
    assert.equal(await page.locator('#settings-dialog').isVisible(), false, 'selecting project should close settings dialog');
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.currentProject), 'C:/Projects/second');
    assert.equal(await page.locator('#tasks-project-label').count(), 0, 'project name should stay in settings instead of taking feed space');
    await page.locator('#btn-open-settings').click();
    assert.equal(await page.locator('.project-item.active').getAttribute('data-path'), 'C:/Projects/second');
    await page.locator('#btn-close-settings').click();

    // IDE selection never auto-starts an unstarted IDE; the user must press the explicit button.
    await setScenario(page, 'success');
    await page.locator('#ide-select').selectOption('cursor');
    await page.locator('#btn-launch-ide').waitFor({ state: 'visible' });
    assert.equal((await readState(page)).requests.filter((r) => r.path === '/api/launch-ide').length, 0);
    await page.locator('#btn-launch-ide').click();
    const launch = await expectRequest(page, '/api/launch-ide');
    assert.deepEqual(launch.json, { key: 'cursor' });
    await page.locator('#btn-launch-ide').waitFor({ state: 'hidden' });

    // 3. IDE dropdown & draft isolation per project + IDE:
    await page.locator('#ide-select').selectOption('cursor');
    await page.locator('#chat-input').fill('第二项目 Cursor 草稿');

    await page.locator('#ide-select').selectOption('codex');
    assert.equal(await page.locator('#chat-input').inputValue(), '', 'switching IDE should restore that IDE draft');
    await page.locator('#chat-input').fill('第二项目 Codex 草稿');

    await page.locator('#ide-select').selectOption('cursor');
    assert.equal(await page.locator('#chat-input').inputValue(), '第二项目 Cursor 草稿');

    // Failed project switch keeps both the server-confirmed project and its draft.
    await setScenario(page, 'project-failure');
    await page.locator('#btn-open-settings').click();
    await page.locator('.project-item[data-path="C:/Projects/demo"]').click();
    await expectRequest(page, '/api/projects/select');
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/second' && !s.isSwitchingProject;
    });
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.currentProject), 'C:/Projects/second');
    assert.equal(await page.locator('.project-item.active').getAttribute('data-path'), 'C:/Projects/second');
    assert.equal(await page.locator('#chat-input').inputValue(), '第二项目 Cursor 草稿');
    assert.equal(await page.locator('#settings-dialog').isVisible(), true, 'failed switch leaves project picker open');

    // Writes are blocked while server project confirmation is pending.
    await setScenario(page, 'project-delay');
    await page.locator('.project-item[data-path="C:/Projects/demo"]').click();
    await expectRequest(page, '/api/projects/select');
    assert.equal(await page.locator('#btn-send').isDisabled(), true);
    assert.equal(await page.locator('#btn-send-task').isDisabled(), true);
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.currentProject), 'C:/Projects/second', 'project commits only after server confirmation');
    await page.waitForTimeout(900);
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/demo' && !s.isSwitchingProject;
    });
    assert.equal((await readState(page)).requests.filter((r) => r.path === '/send' || r.path === '/api/tasks/create').length, 0);
    await setScenario(page, 'success');
    await page.locator('#btn-open-settings').click();
    await page.locator('.project-item[data-path="C:/Projects/second"]').click();
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/second' && !s.isSwitchingProject;
    });
    assert.equal(await page.locator('#chat-input').inputValue(), '第二项目 Cursor 草稿');

    // Switch project via settings, verify project draft isolation
    await page.locator('#btn-open-settings').click();
    await page.locator('.project-item[data-path="C:/Projects/demo"]').click();
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/demo' && !s.isSwitchingProject;
    });
    assert.equal(await page.locator('#chat-input').inputValue(), '', 'switching project should restore a separate draft');

    // Switch back to second project
    await page.locator('#btn-open-settings').click();
    await page.locator('.project-item[data-path="C:/Projects/second"]').click();
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/second' && !s.isSwitchingProject && document.querySelector('#chat-input')?.value === '第二项目 Cursor 草稿';
    });

    // Same-project task requests use latest-request-wins, even when responses arrive out of order.
    await setScenario(page, 'same-project-task-race');
    await page.evaluate(() => {
      const h = window.__AideLinkMobileTestHarness;
      h.loadTasks();
      setTimeout(() => h.loadTasks(), 80);
    });
    await page.locator('.task-card[data-task-id="task-latest-response"]').waitFor();
    await page.waitForTimeout(900);
    assert.equal(await page.locator('.task-card[data-task-id="task-stale-response"]').count(), 0, 'older same-project task response must not overwrite the latest list');

    // IDE status responses use latest-request-wins as well.
    await setScenario(page, 'ide-race');
    await page.evaluate(() => {
      const h = window.__AideLinkMobileTestHarness;
      h.loadDesktopIdes();
      setTimeout(() => h.loadDesktopIdes(), 80);
    });
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.desktopIdes.find((ide) => ide.key === 'cursor')?.running === true);
    await page.waitForTimeout(900);
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.desktopIdes.find((ide) => ide.key === 'cursor').running), true, 'older IDE status must not overwrite latest status');

    // Stale task race protection across project switches:
    await setScenario(page, 'task-race');
    await page.locator('#btn-refresh-tasks').click();
    await page.waitForFunction(() => fetch('/__test/state').then((r) => r.json()).then((s) => s.requests.some((x) => x.path === '/api/tasks' && x.query.project === 'C:/Projects/second')));
    await page.locator('#btn-open-settings').click();
    await page.locator('.project-item[data-path="C:/Projects/demo"]').click();
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/demo' && !s.isSwitchingProject;
    });
    await page.locator('.task-card[data-task-id="task-draft-1"]').waitFor();
    await page.waitForTimeout(1000);
    assert.equal(await page.locator('.task-card[data-task-id="task-xss-1"]').count(), 0, 'a stale prior-project response must not replace the current list');

    await setScenario(page, 'success');
    await page.locator('#btn-open-settings').click();
    await page.locator('.project-item[data-path="C:/Projects/second"]').click();
    await page.waitForFunction(() => {
      const s = window.__AideLinkMobileTestHarness?.state;
      return s?.currentProject === 'C:/Projects/second' && !s.isSwitchingProject;
    });

    // Task categories preserve queued drafts, pending_test, and failed terminal records.
    await page.locator('.task-tab-btn[data-tab="running"]').click();
    const pendingTestCard = page.locator('.task-card[data-task-id="task-pending-test-1"]');
    await pendingTestCard.waitFor();
    assert.equal(await pendingTestCard.locator('.status-pill').innerText(), '待验收');
    await page.locator('.task-tab-btn[data-tab="done"]').click();
    const failedCard = page.locator('.task-card[data-task-id="task-failed-1"]');
    await failedCard.waitFor();
    assert.equal(await page.locator('.task-tab-btn[data-tab="done"]').innerText(), '已结束');
    await failedCard.click();
    assert.equal(await page.locator('#task-detail-status').innerText(), '失败');

    // Feedback uses the existing task_id/feedback body and does not issue another dispatch.
    await setScenario(page, 'success');
    await page.locator('#task-feedback-input').fill('只记录的失败任务反馈');
    await page.locator('#btn-submit-task-feedback').click();
    const feedback = await expectRequest(page, '/api/tasks/feedback');
    assert.deepEqual(feedback.json, { task_id: 'task-failed-1', feedback: '只记录的失败任务反馈' });
    assert.equal((await readState(page)).requests.filter((r) => r.path.endsWith('/dispatch')).length, 0, 'feedback must not trigger UI auto-requeue');
    await page.locator('#btn-close-task-detail').click();

    await page.locator('.task-tab-btn[data-tab="draft"]').click();
    const oldAutoTask = page.locator('.task-card[data-task-id="task-auto-1"]');
    await oldAutoTask.waitFor();
    await oldAutoTask.locator('.btn-task-dispatch').click();
    await page.locator('#btn-modal-dispatch').click();
    const fallbackDispatch = await expectRequest(page, '/api/tasks/task-auto-1/dispatch');
    assert.equal(fallbackDispatch.json.target_ide, 'cursor', 'legacy auto target should fall back to selected IDE');

    // 5. Direct send to IDE:
    await setScenario(page, 'success');
    await page.locator('#ide-select').selectOption('cursor');
    const directMessage = '只发送一次的消息\n第二行\n第三行';
    await page.locator('#chat-input').fill(directMessage);
    const expandedInputHeight = await page.locator('#chat-input').evaluate((input) => Number.parseFloat(input.style.height));
    assert.ok(expandedInputHeight > 40, 'multi-line direct message expands the input before sending');
    await page.locator('#btn-send').click();
    const sendOk = await expectRequest(page, '/send');
    assert.equal(sendOk.json.text, directMessage);
    assert.equal(sendOk.json.target, 'cursor');
    assert.equal(await page.locator('#chat-input').inputValue(), '', 'successful send clears input');
    assert.equal(await page.locator('#chat-input').evaluate((input) => Number.parseFloat(input.style.height)), 40, 'successful send shrinks the cleared input to one row');

    // Send/create share one write lock and only clear the exact origin draft snapshot.
    await setScenario(page, 'send-delayed-success');
    await page.locator('#chat-input').fill('原始 Cursor 发送快照');
    await page.locator('#btn-send').click();
    const delayedSend = await expectRequest(page, '/send');
    assert.equal(delayedSend.json.target, 'cursor');
    assert.equal(await page.locator('#btn-send-task').isDisabled(), true);
    await page.locator('#chat-input').fill('原目标编辑保留');
    await page.locator('#ide-select').selectOption('codex');
    await page.locator('#chat-input').fill('Codex 独立草稿');
    await page.waitForTimeout(950);
    assert.equal(await page.locator('#chat-input').inputValue(), 'Codex 独立草稿');
    await page.locator('#ide-select').selectOption('cursor');
    assert.equal(await page.locator('#chat-input').inputValue(), '原目标编辑保留', 'successful send must not erase edits made in the origin draft');
    await page.locator('#ide-select').selectOption('codex');
    assert.equal(await page.locator('#chat-input').inputValue(), 'Codex 独立草稿', 'successful send must not erase a different IDE draft');

    await setScenario(page, 'create-delayed');
    await page.locator('#ide-select').selectOption('cursor');
    await page.locator('#chat-input').fill('原始任务草稿快照');
    await page.locator('#btn-send-task').click();
    const delayedCreate = await expectRequest(page, '/api/tasks/create');
    assert.deepEqual({ text: delayedCreate.json.text, target_ide: delayedCreate.json.target_ide, auto_dispatch: delayedCreate.json.auto_dispatch }, {
      text: '原始任务草稿快照', target_ide: 'cursor', auto_dispatch: false,
    });
    assert.equal(await page.locator('#btn-send').isDisabled(), true);
    await page.locator('#chat-input').fill('任务原草稿修改保留');
    await page.locator('#ide-select').selectOption('codex');
    await page.locator('#chat-input').fill('Codex 另一份草稿');
    await page.waitForTimeout(950);
    assert.equal(await page.locator('#chat-input').inputValue(), 'Codex 另一份草稿');
    await page.locator('#ide-select').selectOption('cursor');
    assert.equal(await page.locator('#chat-input').inputValue(), '任务原草稿修改保留');
    await page.locator('#ide-select').selectOption('codex');
    assert.equal(await page.locator('#chat-input').inputValue(), 'Codex 另一份草稿');

    // 6. Send failure preserves draft without auto-retrying:
    await setScenario(page, 'send-failure');
    await page.locator('#chat-input').fill('服务端拒绝的消息');
    await page.locator('#btn-send').click();
    await expectRequest(page, '/send');
    await page.waitForTimeout(900);
    let state = await readState(page);
    let sends = state.requests.filter((r) => r.path === '/send');
    assert.equal(sends.length, 1, 'failed sends must not be retried automatically');
    assert.equal(await page.locator('#chat-input').inputValue(), '服务端拒绝的消息', 'failed send text must remain available in textarea');
    assert.match(await page.locator('#mobile-notice-text').innerText(), /发送未确认|发送结果不确定/, 'HTTP send failures should be reported without claiming non-delivery');
    assert.ok((await page.locator('#connection-status-dot').getAttribute('class')).includes('offline'), '5xx responses should update connection state');

    // 7. Create task draft & explicit dispatch:
    await setScenario(page, 'success');
    await page.locator('#btn-open-settings').click();
    await page.locator('#btn-recheck-connection').click();
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness.state.isOnline);
    await page.locator('#btn-close-settings').click();
    await page.locator('#ide-select').selectOption('cursor');
    await page.locator('#chat-input').fill('请保留为草稿');
    await page.locator('#btn-send-task').click();
    const create = await expectRequest(page, '/api/tasks/create');
    assert.equal(create.json.text, '请保留为草稿');
    assert.equal(create.json.target_ide, 'cursor');
    assert.equal(create.json.auto_dispatch, false, 'task creation must never dispatch implicitly');
    assert.equal(await page.locator('#chat-input').inputValue(), '', 'task creation clears input');

    // Task list shows draft and allows explicit dispatch
    const createdTask = page.locator('.task-card[data-task-id="task-created-1"]');
    await createdTask.waitFor({ state: 'visible' });
    await createdTask.locator('.btn-task-dispatch').click();
    await page.locator('#btn-modal-dispatch').click();
    const dispatch = await expectRequest(page, '/api/tasks/task-created-1/dispatch');
    assert.deepEqual(dispatch.json, { target_ide: 'cursor' }, 'explicit dispatch should carry the selected IDE');

    // 8. Screenshot monitor upper section:
    await page.locator('#ide-select').selectOption('cursor');
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot);
    const refreshButtonStyle = await page.locator('#btn-refresh-screenshot').evaluate((button) => ({
      height: button.getBoundingClientRect().height,
      radius: Number.parseFloat(getComputedStyle(button).borderTopLeftRadius),
    }));
    assert.ok(refreshButtonStyle.height >= 40, `screenshot refresh target is only ${refreshButtonStyle.height}px high`);
    assert.ok(refreshButtonStyle.radius >= 8, 'screenshot refresh control should use rounded app button styling');

    await page.locator('#ide-select').selectOption('codex');
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot && !window.__AideLinkMobileTestHarness?.state.screenshotRefreshPending);

    await page.locator('#btn-refresh-screenshot').click();
    await page.waitForFunction(() => document.querySelector('#screenshot-img')?.complete && document.querySelector('#screenshot-img')?.naturalWidth > 0);
    await page.locator('#screenshot-loading').waitFor({ state: 'hidden' });
    assert.equal(await page.locator('#screenshot-loading').isVisible(), false, 'loaded screenshot should hide loading indicator');
    assert.equal(await page.locator('#screenshot-placeholder').isVisible(), false, 'loaded screenshot should replace placeholder');
    assert.deepEqual(await page.locator('#screenshot-img').evaluate((image) => [image.naturalWidth, image.naturalHeight]), [320, 300], 'monitor uses the saved server crop dimensions');

    const defaultMonitorLayout = await page.evaluate(() => {
      const viewport = document.querySelector('#screenshot-viewport');
      const image = document.querySelector('#screenshot-img');
      const imageRect = image.getBoundingClientRect();
      const viewportRect = viewport.getBoundingClientRect();
      return {
        viewportWidth: viewport.clientWidth,
        viewportScrollWidth: viewport.scrollWidth,
        imageWidth: imageRect.width,
        imageLeft: imageRect.left,
        viewportLeft: viewportRect.left,
        imageHeight: imageRect.height,
        expectedHeight: imageRect.width * image.naturalHeight / image.naturalWidth,
        maxScroll: viewport.scrollHeight - viewport.clientHeight,
        monitorHeight: document.querySelector('#panel-screenshot').getBoundingClientRect().height,
        tasksHeight: document.querySelector('#panel-tasks').getBoundingClientRect().height,
      };
    });
    assert.ok(Math.abs(defaultMonitorLayout.imageWidth - defaultMonitorLayout.viewportWidth) < 1, 'screenshot fills the viewport width without side bars');
    assert.ok(defaultMonitorLayout.viewportScrollWidth <= defaultMonitorLayout.viewportWidth, 'screenshot viewport has no horizontal overflow');
    assert.ok(Math.abs(defaultMonitorLayout.imageLeft - defaultMonitorLayout.viewportLeft) < 1, 'screenshot begins at the viewport left edge');
    assert.ok(Math.abs(defaultMonitorLayout.imageHeight - defaultMonitorLayout.expectedHeight) < 1, 'screenshot keeps its natural aspect ratio');
    assert.ok(defaultMonitorLayout.maxScroll > 0, 'tall full-width screenshot can be browsed vertically');

    const visibleTopBeforeScroll = await page.locator('#screenshot-img').evaluate((image) => image.getBoundingClientRect().top);
    await page.locator('#screenshot-viewport').evaluate((viewport) => { viewport.scrollTop = 50; });
    const visibleTopBeforeRefresh = await page.locator('#screenshot-img').evaluate((image) => image.getBoundingClientRect().top);
    assert.ok(visibleTopBeforeRefresh < visibleTopBeforeScroll, 'vertical scrolling reveals lower screenshot content');
    await page.evaluate(() => { void window.__AideLinkMobileTestHarness.refreshScreenshot({ manual: true }); });
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot === true);
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot === false);
    await page.waitForTimeout(50);
    assert.equal(await page.locator('#screenshot-viewport').evaluate((viewport) => viewport.scrollTop), 50, 'screenshot refresh preserves vertical reading position');
    assert.ok(Math.abs((await page.locator('#screenshot-img').evaluate((image) => image.getBoundingClientRect().top)) - visibleTopBeforeRefresh) < 1, 'refresh keeps the same screenshot content in view');

    const footerBeforeMonitorExpand = await page.locator('#chat-input-bar').evaluate((footer) => footer.getBoundingClientRect().bottom);
    await page.locator('#btn-monitor-size').click();
    await page.waitForFunction(() => document.querySelector('#btn-monitor-size')?.getAttribute('aria-pressed') === 'true');
    const expandedMonitorLayout = await page.evaluate(() => ({
      monitorHeight: document.querySelector('#panel-screenshot').getBoundingClientRect().height,
      tasksHeight: document.querySelector('#panel-tasks').getBoundingClientRect().height,
      footerBottom: document.querySelector('#chat-input-bar').getBoundingClientRect().bottom,
      scrollHeight: document.documentElement.scrollHeight,
      clientHeight: document.documentElement.clientHeight,
    }));
    assert.ok(expandedMonitorLayout.monitorHeight > defaultMonitorLayout.monitorHeight, 'monitor toggle allocates more vertical space to the screenshot');
    assert.ok(expandedMonitorLayout.tasksHeight < defaultMonitorLayout.tasksHeight, 'expanded monitor takes space from the task feed');
    assert.equal(expandedMonitorLayout.footerBottom, footerBeforeMonitorExpand, 'monitor sizing never moves the fixed composer');
    assert.ok(expandedMonitorLayout.scrollHeight <= expandedMonitorLayout.clientHeight + 1, 'monitor sizing creates no page overflow');
    await page.locator('#btn-monitor-size').click();
    await page.waitForFunction(() => document.querySelector('#btn-monitor-size')?.getAttribute('aria-pressed') === 'false');

    await setCropProfile(page, 'saved-updated');
    await page.locator('#btn-refresh-screenshot').click();
    await page.waitForFunction(() => document.querySelector('#screenshot-img')?.naturalWidth === 400);
    assert.deepEqual(await page.locator('#screenshot-img').evaluate((image) => [image.naturalWidth, image.naturalHeight]), [400, 180], 'changed saved crop config is reflected by the next crop response');
    assert.ok(await page.locator('#screenshot-img').evaluate((image) => Math.abs(image.getBoundingClientRect().width - document.querySelector('#screenshot-viewport').clientWidth) < 1), 'updated crop continues to fill the monitor width');

    // A capture lasting longer than the former 5-second interval must still complete.
    await setScenario(page, 'screenshot-slow');
    const slowCaptureStart = await page.evaluate(async () => (await fetch('/__test/state')).json().then((state) => state.requests.filter((r) => r.path === '/screenshot/crop').length));
    await page.evaluate(() => {
      window.__AideLinkMobileTestHarness.state.screenshotPollingStarted = true;
      void window.__AideLinkMobileTestHarness.refreshScreenshot({ manual: true });
    });
    await page.waitForFunction(async (initial) => (await fetch('/__test/state').then((r) => r.json())).requests.filter((r) => r.path === '/screenshot/crop').length === initial + 1, slowCaptureStart);
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot === true);
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot === false, null, { timeout: 9000 });
    assert.equal(await page.locator('#screenshot-img').isVisible(), true, 'slow capture should not be invalidated by automatic polling');
    await page.waitForTimeout(300);
    assert.equal((await readState(page)).requests.filter((r) => r.path === '/screenshot/crop').length, 1, 'automatic refresh waits five seconds after capture completion');
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    await setScenario(page, 'success');

    // A -> B -> A while Blob conversion is pending must discard the old request and coalesce one fresh fetch.
    await page.evaluate(() => {
      const originalBlob = Response.prototype.blob;
      const originalCreate = URL.createObjectURL.bind(URL);
      const originalRevoke = URL.revokeObjectURL.bind(URL);
      window.__createdObjectUrls = [];
      window.__revokedObjectUrls = [];
      URL.createObjectURL = (blob) => {
        const url = originalCreate(blob);
        window.__createdObjectUrls.push(url);
        return url;
      };
      URL.revokeObjectURL = (url) => {
        window.__revokedObjectUrls.push(url);
        return originalRevoke(url);
      };
      window.__delayNextScreenshotBlob = true;
      window.__blobHookCalled = false;
      Response.prototype.blob = function () {
        if (window.__delayNextScreenshotBlob) {
          window.__delayNextScreenshotBlob = false;
          window.__blobHookCalled = true;
          return new Promise((resolve, reject) => setTimeout(() => originalBlob.call(this).then(resolve, reject), 650));
        }
        return originalBlob.call(this);
      };
    });
    await setScenario(page, 'screenshot-delayed');
    await page.evaluate(() => { void window.__AideLinkMobileTestHarness.refreshScreenshot(); });
    await expectRequest(page, '/screenshot/crop', 'GET');
    await page.waitForFunction(() => window.__blobHookCalled === true, null, { timeout: 3000 });
    await page.evaluate(() => {
      const h = window.__AideLinkMobileTestHarness;
      h.switchTarget('cursor');
      h.switchTarget('codex');
    });
    await page.waitForFunction(() => window.__createdObjectUrls?.length === 1 && document.querySelector('#screenshot-img')?.complete && document.querySelector('#screenshot-img')?.naturalWidth > 0, null, { timeout: 5000 }).catch(async (error) => {
      const debug = await page.evaluate(() => ({
        created: window.__createdObjectUrls,
        revoked: window.__revokedObjectUrls,
        state: {
          target: window.__AideLinkMobileTestHarness?.state.currentTarget,
          isFetchingScreenshot: window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot,
          pending: window.__AideLinkMobileTestHarness?.state.screenshotRefreshPending,
          token: window.__AideLinkMobileTestHarness?.state.screenshotRequestToken,
        },
        image: { src: document.querySelector('#screenshot-img')?.src, hidden: document.querySelector('#screenshot-img')?.hidden },
      }));
      throw new Error(`${error.message}\nScreenshot race state: ${JSON.stringify(debug)}`);
    });
    state = await readState(page);
    assert.ok(state.requests.filter((r) => r.path === '/screenshot/crop').length >= 2, 'a target change during screenshot fetch schedules a fresh serialized request');
    assert.equal(state.requests.filter((r) => r.path === '/screenshot/crop').at(-1).query.target, 'codex');
    const firstObjectUrl = await page.evaluate(() => window.__createdObjectUrls[0]);
    await page.evaluate(() => window.__AideLinkMobileTestHarness.refreshScreenshot());
    await page.waitForFunction((url) => window.__revokedObjectUrls?.includes(url), firstObjectUrl);

    // Enlarge / lightbox
    await page.locator('#btn-enlarge-screenshot').click();
    await page.locator('#screenshot-lightbox-dialog').waitFor({ state: 'visible' });
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.screenshotPaused), true, 'opening the lightbox pauses monitor capture');
    assert.equal(await page.locator('#screenshot-loading').isVisible(), false, 'opening the lightbox clears the busy state');
    assert.ok(await page.locator('#screenshot-lightbox-img').getAttribute('src'), 'lightbox image should display loaded screenshot');
    await page.locator('#btn-close-lightbox').click();
    assert.equal(await page.locator('#screenshot-lightbox-dialog').isVisible(), false, 'closing lightbox hides dialog');
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness.state.screenshotPaused === false);

    // Exactly 120 seconds without interaction pauses capture; one interaction wakes one request.
    await page.evaluate(() => {
      window.__testOriginalNow = Date.now.bind(Date);
      window.__testNow = window.__testOriginalNow();
      Date.now = () => window.__testNow;
      window.__zeroDelayTimers = 0;
      window.__realSetTimeout = window.setTimeout.bind(window);
      window.setTimeout = (callback, delay, ...args) => {
        if (window.__countIdleTimers && Number(delay) === 0) window.__zeroDelayTimers += 1;
        return window.__realSetTimeout(callback, delay, ...args);
      };
      window.__countIdleTimers = true;
      window.__AideLinkMobileTestHarness.state.screenshotLastInteractionAt = window.__testNow;
      window.__testNow += 119999;
      window.__AideLinkMobileTestHarness.updateScreenshotPauseState();
      window.__testNow += 1;
    });
    await page.locator('#screenshot-pause-notice').waitFor({ state: 'visible' });
    await page.waitForTimeout(100);
    assert.equal(await page.evaluate(() => window.__zeroDelayTimers), 0, 'idle expiry must not recursively schedule zero-delay timers');
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.screenshotIdleTimer), null, 'paused monitor should leave no idle timer armed');
    const pausedCount = (await readState(page)).requests.filter((r) => r.path === '/screenshot/crop').length;
    await page.locator('body').click({ position: { x: 8, y: 8 } });
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.screenshotPaused === false);
    await page.waitForFunction(async (initial) => (await fetch('/__test/state').then((r) => r.json())).requests.filter((r) => r.path === '/screenshot/crop').length === initial + 1, pausedCount);
    await page.waitForTimeout(300);
    assert.equal((await readState(page)).requests.filter((r) => r.path === '/screenshot/crop').length, pausedCount + 1, 'waking the monitor issues exactly one capture');
    await page.evaluate(() => {
      Date.now = window.__testOriginalNow;
      window.__countIdleTimers = false;
      window.__AideLinkMobileTestHarness.state.screenshotLastInteractionAt = Date.now();
      window.__AideLinkMobileTestHarness.updateScreenshotPauseState();
    });

    // Screenshot failure handling
    await setScenario(page, 'screenshot-failure');
    await page.waitForTimeout(1600);
    await page.locator('#btn-refresh-screenshot').click();
    await page.waitForTimeout(400);
    state = await readState(page);
    assert.equal(state.requests.filter((r) => r.path === '/screenshot/crop').length, 1, 'failed screenshot loads must not loop');
    assert.ok(await page.locator('#screenshot-error-banner').isVisible(), 'screenshot failure banner should be visible');
    assert.equal(await page.locator('#screenshot-img').isVisible(), true, 'failed refresh should retain the last good image');

    await page.locator('#ide-select').selectOption('cursor');
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness?.state.isFetchingScreenshot);
    assert.equal(await page.locator('#screenshot-img').isVisible(), false, 'first-load failure has no stale image to retain');
    assert.equal(await page.locator('#screenshot-placeholder').isVisible(), true, 'first-load failure keeps the empty-state placeholder visible');
    assert.match(await page.locator('#screenshot-error-text').innerText(), /当前没有可用画面/);

    // HTTP 200 fallback captures are not presented as a screenshot of the selected IDE if the server says no window was found.
    await setScenario(page, 'screenshot-window-not-found');
    await page.locator('#btn-refresh-screenshot').click();
    await page.locator('#screenshot-error-text').getByText('未找到 IDE 窗口').waitFor();
    assert.equal(await page.locator('#screenshot-img').isVisible(), false);

    // 9. The footer stays in the visible viewport while the long feed scrolls, including keyboard-sized layouts.
    await page.locator('.task-tab-btn[data-tab="all"]').click();
    await page.locator('.task-card[data-task-id="task-auto-1"]').click();
    await page.locator('#task-detail-dialog').waitFor({ state: 'visible' });
    assert.equal(await page.locator('#task-detail-text').innerText(), '使用当前 IDE 派发', 'full task text remains available in task details');
    await page.locator('#btn-close-task-detail').click();
    assert.equal(await page.locator('#task-detail-dialog').isVisible(), false, 'task detail closes without changing the footer layout');
    await page.locator('.task-tab-btn[data-tab="draft"]').click();
    await page.locator('#chat-input').fill('第一行\n第二行\n第三行\n第四行\n第五行');
    await page.waitForFunction(() => Number.parseFloat(document.querySelector('#chat-input').style.height) >= 40);
    const multilineInputHeight = await page.locator('#chat-input').evaluate((input) => Number.parseFloat(input.style.height));
    assert.ok(multilineInputHeight <= 96, 'multi-line input grows only to its configured limit');
    await page.locator('#chat-input').fill('');

    for (const [width, height] of [[390, 844], [390, 400], [320, 568]]) {
      await assertMonitorFooterLayout(page, width, height);
      await page.screenshot({ path: path.join(outputDir, `mobile-${width}x${height}.png`), fullPage: true });
      const inputFont = await page.locator('#chat-input').evaluate((input) => Number.parseFloat(getComputedStyle(input).fontSize));
      assert.ok(inputFont >= 16, `chat input is ${inputFont}px; iOS keyboard focus can zoom the page`);
    }

    const visualViewportOriginal = await page.evaluateHandle(() => window.visualViewport);
    const viewportSnapshots = await page.evaluate(() => {
      const original = window.visualViewport;
      const listeners = new Map();
      const mock = {
        height: 250,
        offsetTop: 16,
        addEventListener(type, listener) { listeners.set(type, listener); },
        dispatch(type) { listeners.get(type)?.(); },
      };
      Object.defineProperty(window, 'visualViewport', { configurable: true, value: mock });
      const sync = window.__AideLinkMobileTestHarness.syncVisualViewport;
      mock.addEventListener('resize', sync);
      mock.addEventListener('scroll', sync);
      window.__AideLinkMobileTestHarness.syncVisualViewport();
      const snapshots = [];
      mock.height = 220;
      mock.offsetTop = 24;
      mock.dispatch('resize');
      snapshots.push([getComputedStyle(document.documentElement).getPropertyValue('--visual-viewport-top').trim(), getComputedStyle(document.documentElement).getPropertyValue('--app-viewport-height').trim()]);
      mock.height = 200;
      mock.offsetTop = 30;
      mock.dispatch('scroll');
      snapshots.push([getComputedStyle(document.documentElement).getPropertyValue('--visual-viewport-top').trim(), getComputedStyle(document.documentElement).getPropertyValue('--app-viewport-height').trim()]);
      return snapshots;
    });
    const mockedViewport = await page.evaluate(() => ({
      app: document.querySelector('#app').getBoundingClientRect().toJSON(),
    }));
    assert.deepEqual(viewportSnapshots, [['24px', '220px'], ['30px', '200px']], 'visual viewport resize/scroll updates both height and offset');
    assert.equal(mockedViewport.app.top, 30);
    assert.equal(mockedViewport.app.bottom, 230);
    await page.evaluate((original) => {
      Object.defineProperty(window, 'visualViewport', { configurable: true, value: original });
      window.__AideLinkMobileTestHarness.syncVisualViewport();
    }, visualViewportOriginal);
    await visualViewportOriginal.dispose();

    // 10. Empty project scenario:
    await setScenario(page, 'empty-project');
    const emptyProjectPage = await context.newPage();
    emptyProjectPage.on('pageerror', (error) => pageErrors.push(error.message));
    await emptyProjectPage.goto(`${baseURL}/mobile/`, { waitUntil: 'networkidle' });
    await emptyProjectPage.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.projectsLoaded === true);
    assert.equal(await emptyProjectPage.evaluate(() => window.__AideLinkMobileTestHarness.state.currentProject), '');
    assert.equal(await emptyProjectPage.locator('#tasks-project-label').count(), 0, 'project name should not take space in the task feed');
    await emptyProjectPage.close();

    // 11. Insecure HTTP LAN origin (ServiceWorker disabled):
    const insecureContext = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
    const insecurePage = await insecureContext.newPage();
    await insecurePage.addInitScript(() => Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false }));
    await insecurePage.goto(`${baseURL}/mobile/`, { waitUntil: 'networkidle' });
    await insecurePage.locator('#btn-open-settings').click();
    const insecureStatus = await insecurePage.locator('#settings-sw-state').innerText();
    assert.match(insecureStatus, /离线缓存需 HTTPS/);
    assert.doesNotMatch(insecureStatus, /已启用/);
    await insecureContext.close();

    // A resolved registration without an active worker must never be called enabled.
    const installingContext = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
    const installingPage = await installingContext.newPage();
    await installingPage.addInitScript(() => {
      Object.defineProperty(navigator, 'serviceWorker', {
        configurable: true,
        value: {
          register: async () => ({ active: null, scope: `${location.origin}/mobile/` }),
          ready: new Promise(() => {}),
        },
      });
    });
    await installingPage.goto(`${baseURL}/mobile/`, { waitUntil: 'networkidle' });
    await installingPage.locator('#btn-open-settings').click();
    await installingPage.locator('#settings-sw-state').getByText('离线页面缓存安装中').waitFor();
    assert.doesNotMatch(await installingPage.locator('#settings-sw-state').innerText(), /已启用/);
    await installingContext.close();

    assert.deepEqual(pageErrors, [], `uncaught browser errors: ${pageErrors.join('; ')}`);
    console.log(JSON.stringify({ status: 'passed', screenshotDir: outputDir, screenshots: [320, 390].map((width) => path.join(outputDir, `mobile-${width}.png`)), viewportWidths: [320, 390] }, null, 2));
  } finally {
    await context.close().catch(() => {});
    await browser.close().catch(() => {});
    python.kill();
    lines.close();
  }
}

run().catch((error) => {
  console.error(error.stack || error);
  process.exitCode = 1;
  python.kill();
  lines.close();
});
