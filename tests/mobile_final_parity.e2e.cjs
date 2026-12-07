/* Fourth batch: only the isolated mock host, never real tasks or PC controls. */
'use strict';
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const readline = require('node:readline');
const { chromium } = require(process.env.AIDELINK_PLAYWRIGHT_MODULE || 'playwright');
const host = spawn(process.env.PYTHON || 'python', [path.join(__dirname, 'support/mobile_preview.py')], { cwd: path.resolve(__dirname, '..'), stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
const lines = readline.createInterface({ input: host.stdout });
let hostError = ''; host.stderr.on('data', chunk => { hostError += chunk; });
const ready = new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error(hostError || 'Preview startup timed out')), 15000);
  lines.once('line', line => { clearTimeout(timer); try { resolve(JSON.parse(line).url); } catch (error) { reject(error); } });
  host.once('error', reject);
});
async function run() {
  const url = await ready, browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await context.newPage(); page.setDefaultTimeout(8000);
  const errors = []; page.on('pageerror', error => errors.push(error.message));
  let approve = true; page.on('dialog', dialog => approve ? dialog.accept() : dialog.dismiss());
  const scenario = scenario => page.evaluate(async scenario => { await fetch('/__test/control', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scenario }) }); }, scenario);
  const requests = () => page.evaluate(async () => (await (await fetch('/__test/state')).json()).requests);
  const writes = async () => (await requests()).filter(req => req.method !== 'GET');
  const waitBatch = () => page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isBatchWriteBusy);
  const checked = id => page.locator(`.task-card[data-task-id="${id}"] .task-batch-checkbox`);
  const selectMode = async () => { if (!await page.locator('#task-batch-toolbar').isVisible()) await page.locator('#btn-batch-toggle').click(); };
  const dispatch = async target => {
    await page.locator('#btn-batch-dispatch').click();
    assert.equal(await page.locator('#btn-batch-confirm-dispatch').isDisabled(), true);
    await page.locator('#batch-dispatch-target').selectOption(target);
    await page.locator('#btn-batch-confirm-dispatch').click(); await waitBatch();
  };
  const openTools = async () => {
    await page.locator('#btn-ide-tools').click();
    await page.waitForFunction(() => !document.getElementById('tools-capabilities').textContent.includes('正在读取'));
    await page.waitForFunction(() => !document.getElementById('tools-screen-status').textContent.includes('正在读取'));
  };
  try {
    await page.goto(`${url}/mobile/`, { waitUntil: 'networkidle' });
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    await page.locator('#chat-input').fill('保留输入，不自动发送');
    await page.locator('[data-tab="all"]').click(); await selectMode(); await page.locator('#btn-batch-visible').click();
    assert.equal(await page.locator('.task-batch-checkbox:checked').count(), 2);
    await scenario('batch-status-changed'); await dispatch('cursor');
    assert.deepEqual((await writes()).map(req => [req.path, req.json]), [['/api/tasks/task-queued-1/dispatch', { target_ide: 'cursor' }]]);
    assert.equal(await checked('task-draft-1').isChecked(), true);
    await page.locator('#mobile-notice-text').getByText(/跳过 1/).waitFor();
    await scenario('batch-task-moved'); await dispatch('codex'); assert.equal((await writes()).length, 0);
    await scenario('success'); await dispatch('codex');
    assert.deepEqual((await writes())[0].json, { target_ide: 'codex' });
    assert.equal(await page.locator('.task-batch-checkbox:checked').count(), 0);
    await page.locator('#btn-batch-visible').click(); await scenario('batch-delete-partial');
    approve = false; await page.locator('#btn-batch-delete').click(); assert.equal((await writes()).length, 0);
    approve = true; await page.locator('#btn-batch-delete').click(); await waitBatch();
    assert.equal((await writes()).length, 2);
    assert.equal(await checked('task-draft-1').isChecked(), true);
    await page.locator('#mobile-notice-text').getByText(/成功 1，失败\/未确认 1/).waitFor();
    await page.locator('#btn-project-badge').click(); await page.locator('.project-item[data-path="C:/Projects/second"]').click();
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isSwitchingProject);
    assert.equal(await page.locator('#task-batch-toolbar').isVisible(), false);
    await page.locator('#task-search').fill('布局滚动任务'); await selectMode(); await page.locator('#btn-batch-visible').click();
    assert.equal(await page.locator('.task-batch-checkbox:checked').count(), 5);
    await scenario('delete-failure'); await page.locator('#btn-batch-delete').click(); await waitBatch();
    assert.equal((await writes()).length, 1);
    assert.equal(await page.locator('.task-batch-checkbox:checked').count(), 5);
    await scenario('batch-delete-delayed'); await page.locator('#btn-batch-delete').click();
    await page.waitForFunction(async () => (await (await fetch('/__test/state')).json()).requests.some(req => req.method === 'DELETE'));
    await page.locator('#ide-select').selectOption('cursor'); await waitBatch();
    assert.equal((await writes()).length, 1);
    assert.equal(await page.locator('#task-batch-toolbar').isVisible(), false);
    await scenario('success'); await page.locator('#task-search').fill(''); await selectMode();
    await checked('task-pending-test-1').check(); await checked('task-failed-1').check();
    await page.locator('#btn-batch-complete').click(); await waitBatch();
    assert.deepEqual((await writes()).map(req => req.path), ['/api/tasks/task-pending-test-1/complete']);
    assert.equal(await checked('task-failed-1').isChecked(), true);
    await page.locator('#task-search').fill('布局滚动任务'); assert.equal(await page.locator('.task-batch-checkbox:checked').count(), 0);
    await page.locator('#btn-batch-visible').click();
    for (const viewport of [{ width: 320, height: 568 }, { width: 430, height: 932 }, { width: 844, height: 390 }, { width: 390, height: 320 }]) {
      await page.setViewportSize(viewport);
      await page.waitForFunction(height => Math.abs(Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--app-viewport-height')) - height) <= 1, viewport.height);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      const sizes = await page.evaluate(() => Object.fromEntries(
        ['app', 'top-bar', 'main-content', 'panel-screenshot', 'panel-tasks', 'workspace-view', 'task-tabs-toolbar', 'task-filters', 'task-batch-toolbar', 'tasks-list', 'mobile-notice', 'chat-input-bar'].map(id => [id, {
          height: document.getElementById(id).getBoundingClientRect().height, class: document.getElementById(id).className,
        }])));
      assert.ok((await page.locator('#tasks-list').boundingBox()).height >= 30, JSON.stringify(sizes));
      const bar = await page.locator('#chat-input-bar').boundingBox();
      if (bar) assert.ok(bar.y + bar.height <= viewport.height + 1);
      else assert.ok(viewport.height <= 440);
    }
    const output = path.join(os.tmpdir(), 'aidelink-mobile-fourth-batch'); fs.mkdirSync(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'batch-390x320.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    await context.setOffline(true); await page.locator('#btn-batch-delete[disabled]').waitFor();
    await context.setOffline(false); await scenario('success'); await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isSwitchingProject);
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    assert.equal((await writes()).length, 0);
    await page.locator('#btn-batch-toggle').click(); await page.locator('#task-search').fill('');
    await page.locator('#chat-input').fill('OpenCode 操作期间保留的草稿');
    await scenario('screen-locked'); await openTools();
    await page.locator('#btn-tools-wake').click(); await page.locator('#tools-result').getByText(/仍锁屏/).waitFor();
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isIdeOperationBusy);
    approve = false; await page.locator('#btn-tools-screen-off').click(); assert.equal((await writes()).filter(req => req.path === '/screen/off').length, 0);
    approve = true; await page.locator('#btn-tools-screen-off').click(); await page.locator('#tools-result').getByText(/电脑继续运行/).waitFor();
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isIdeOperationBusy);
    assert.deepEqual((await writes()).map(req => req.path), ['/screen/wake', '/screen/off']);
    await scenario('screen-failure'); await page.locator('#btn-tools-wake').click(); await page.locator('#tools-result').getByText(/screen control failed/).waitFor();
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isIdeOperationBusy);
    await page.locator('#btn-close-ide-tools').click(); await scenario('screen-unsupported'); await openTools();
    assert.equal(await page.locator('#btn-tools-wake').isDisabled(), true); assert.equal(await page.locator('#btn-tools-screen-off').isDisabled(), true);
    await scenario('success'); await page.locator('#btn-tools-oc').click(); await page.locator('.tools-oc-session').waitFor();
    assert.equal(await page.evaluate(() => window.ocXss), undefined);
    assert.equal((await writes()).length, 0);
    await page.locator('.tools-oc-session').click(); await page.locator('#tools-oc-messages').getByText(/OpenCode 实际回复/).waitFor();
    assert.equal(await page.locator('#tools-oc-messages').locator('script').count(), 0);
    assert.equal(await page.evaluate(() => window.ocXss), undefined);
    await page.locator('#tools-oc-title').fill('测试空会话'); await page.locator('#btn-tools-oc-create').click();
    await page.locator('#tools-result').getByText(/空会话已创建/).waitFor(); await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isIdeOperationBusy);
    assert.deepEqual((await writes()).find(req => req.path === '/api/mobile/opencode/sessions').json, { project: 'C:/Projects/second', title: '测试空会话' });
    assert.equal(await page.locator('#chat-input').inputValue(), 'OpenCode 操作期间保留的草稿');
    await scenario('oc-auth-failure'); await page.locator('#btn-tools-oc-refresh').click(); await page.locator('#tools-oc-status').getByText(/认证失败/).waitFor();
    await scenario('oc-delayed'); await page.locator('#btn-tools-oc-refresh').click(); await page.locator('#ide-select').selectOption('codex');
    await openTools(); assert.equal(await page.locator('#tools-oc-panel').isVisible(), false); assert.equal(await page.locator('.tools-oc-session').count(), 0);
    await page.locator('#btn-close-ide-tools').click(); await scenario('empty-ides');
    await page.evaluate(() => window.__AideLinkMobileTestHarness.loadDesktopIdes()); await openTools();
    assert.equal(await page.locator('#btn-tools-wake').isEnabled(), true); assert.equal(await page.locator('#btn-tools-focus').isDisabled(), true);
    await page.locator('#btn-tools-oc').click(); await page.locator('.tools-oc-session').waitFor();
    await page.locator('#tools-oc-title').scrollIntoViewIfNeeded(); await page.screenshot({ path: path.join(output, 'opencode-390x844.png') });
    assert.equal((await requests()).filter(req => req.path === '/send').length, 0);
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ ok: true, screenshots: output, checks: ['batch freshness, partial failure and uncertain stop', 'target/project and filter isolation', 'viewport and offline', 'screen controls and confirmation', 'OpenCode sessions, empty creation and auth', 'stale reads and no-IDE controls'] }));
  } finally { await browser.close(); }
}
run().catch(error => { console.error(error); process.exitCode = 1; }).finally(() => { lines.close(); host.kill(); });
