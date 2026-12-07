/* Input tools acceptance uses only the isolated mock bridge. */
'use strict';
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs');
const readline = require('node:readline');
const { chromium } = require(process.env.AIDELINK_PLAYWRIGHT_MODULE || 'playwright');
const host = spawn(process.env.PYTHON || 'python', [path.join(__dirname, 'support/mobile_preview.py')], { cwd: path.resolve(__dirname, '..'), stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true });
const lines = readline.createInterface({ input: host.stdout });
let hostError = '';
host.stderr.on('data', chunk => { hostError += chunk; });
const ready = new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error(hostError || 'Preview startup timed out')), 15000);
  lines.once('line', line => { clearTimeout(timer); try { resolve(JSON.parse(line).url); } catch (error) { reject(error); } });
  host.once('error', reject);
});

async function run() {
  const url = await ready;
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const page = await context.newPage(); page.setDefaultTimeout(9000);
  const errors = []; page.on('pageerror', error => { errors.push(error.message); console.error(error.stack); });
  page.on('dialog', dialog => dialog.accept());
  const tools = async tab => {
    if (!await page.locator('#composer-dialog').isVisible()) await page.locator('#btn-input-tools').click();
    await page.locator(`[data-composer-tab="${tab}"]`).click();
  };
  const close = () => page.locator('#btn-close-composer').click();
  const records = () => page.evaluate(() => JSON.parse(localStorage.getItem('aidelink_mobile_offline_tasks') || '[]'));
  const snapshot = () => page.evaluate(async () => (await (await fetch('/__test/state')).json()));
  const scenario = name => page.evaluate(async scenario => {
    await fetch('/__test/control', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scenario }) });
  }, name);
  const reload = async () => {
    await page.reload({ waitUntil: 'networkidle' });
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
  };
  const settle = () => page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isOfflineImportBusy);
  try {
    await page.goto(`${url}/mobile/`, { waitUntil: 'networkidle' });
    await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller));
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    await tools('quick');
    const dangerous = '<img src=x onerror=window.quickXss=1>';
    await page.locator('#composer-quick-text').fill(dangerous);
    await page.locator('#btn-save-quick').click();
    let row = page.locator('.composer-quick-row').filter({ hasText: dangerous });
    await row.locator('[data-action="edit"]').click();
    await page.locator('#composer-quick-text').fill('检查任务并汇报');
    await page.locator('#btn-save-quick').click();
    await reload(); await tools('quick');
    row = page.locator('.composer-quick-row').filter({ hasText: '检查任务并汇报' });
    await row.locator('.composer-quick-quote').click();
    assert.equal(await page.locator('#chat-input').inputValue(), '检查任务并汇报');
    await tools('quick'); await row.locator('[data-action="delete"]').click();
    assert.equal(await row.count(), 0);
    assert.equal(await page.evaluate(() => window.quickXss), undefined);
    await close();

    await page.locator('#btn-open-settings').click();
    await page.locator('#pref-screenshot-interval').selectOption('0');
    await page.locator('#pref-screenshot-idle').selectOption('30000');
    await page.locator('#pref-input-font').selectOption('20');
    await page.locator('#pref-monitor-expanded').check();
    await page.locator('#btn-close-settings').click();
    await reload();
    assert.equal(await page.locator('#chat-input').evaluate(input => getComputedStyle(input).fontSize), '20px');
    assert.equal(await page.evaluate(() => window.__AideLinkMobileTestHarness.state.isMonitorExpanded), true);
    let before = (await snapshot()).requests.filter(r => r.path === '/screenshot/crop').length;
    await page.locator('#btn-refresh-screenshot').click();
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isFetchingScreenshot);
    assert.equal((await snapshot()).requests.filter(r => r.path === '/screenshot/crop').length, before + 1);
    await page.locator('#btn-open-settings').click();
    assert.equal(await page.locator('#pref-screenshot-interval').inputValue(), '0');
    await page.locator('#btn-reset-mobile-preferences').click();
    assert.equal(await page.locator('#pref-screenshot-interval').inputValue(), '5000');
    await page.locator('#btn-close-settings').click();
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());

    await context.setOffline(true);
    await page.waitForFunction(() => !navigator.onLine);
    await page.locator('#chat-input').fill('断网时保存的任务');
    await page.locator('#btn-send-task').getByText('存离线').waitFor();
    await page.locator('#btn-send-task').click();
    assert.equal((await records()).length, 1);
    const original = (await records())[0];
    assert.equal(original.project, 'C:/Projects/demo');
    assert.match(original.id, /^[a-f0-9-]{36}$/);
    await reload(); await tools('offline');
    await page.locator('[data-action="sync"]').getByText('同步为电脑草稿').waitFor();
    assert.equal(await page.locator('[data-action="sync"]').isDisabled(), true);
    assert.equal((await records())[0].payloadText, '断网时保存的任务');
    await close();
    await context.setOffline(false);
    // Some Chromium offline navigations omit the online event; exercise the user recovery control too.
    await page.locator('#btn-open-settings').click();
    await page.locator('#btn-recheck-connection').click();
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness.state.projectsLoaded && window.__AideLinkMobileTestHarness.state.isOnline);
    await page.locator('#btn-close-settings').click();

    await page.waitForTimeout(300);
    assert.equal((await snapshot()).requests.filter(r => r.method === 'POST' && /offline-tasks|tasks\/create|dispatch|^\/send$/.test(r.path)).length, 0);
    await page.locator('#btn-project-badge').click();
    await page.locator('.project-item[data-path="C:/Projects/second"]').click();
    await page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isSwitchingProject && window.__AideLinkMobileTestHarness.state.currentProject === 'C:/Projects/second');
    await scenario('offline-receipt-lost');
    await tools('offline');
    let saved = page.locator(`[data-offline-id="${original.id}"]`);
    await saved.locator('[data-action="sync"]').click(); await settle();
    assert.equal((await records())[0].taskId, undefined);
    assert.equal((await snapshot()).tasks.filter(t => t.task_id === `mobile-${original.id}`).length, 1);
    await scenario('offline-import-delayed');
    await saved.locator('[data-action="sync"]').click();
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness.state.isOfflineImportBusy);
    assert.equal(await saved.locator('[data-action="delete"]').isDisabled(), true);
    await settle();
    assert.equal((await records())[0].taskId, `mobile-${original.id}`);
    let state = await snapshot();
    assert.equal(state.tasks.filter(t => t.task_id === `mobile-${original.id}`).length, 1);
    const imported = state.requests.find(r => r.path === '/api/mobile/offline-tasks/import').json;
    assert.equal(imported.project, original.project);
    assert.equal(imported.client_request_id, original.id);
    assert.equal(state.requests.filter(r => /dispatch|^\/send$|tasks\/create/.test(r.path)).length, 0);
    await saved.locator('[data-action="delete"]').click();
    assert.equal((await records()).length, 0);
    assert.equal((await snapshot()).tasks.filter(t => t.task_id === `mobile-${original.id}`).length, 1);
    await close();

    await page.locator('#chat-input').fill('项目被移除时保留');
    await tools('offline'); await page.locator('#btn-save-offline-task').click();
    await scenario('offline-project-removed');
    await page.locator('[data-action="sync"]').click(); await settle();
    assert.equal((await records()).length, 1);
    assert.equal((await records())[0].taskId, undefined);
    await page.evaluate(() => {
      window.originalSetItem = Storage.prototype.setItem;
      Storage.prototype.setItem = function(key, value) {
        if (key === 'aidelink_mobile_offline_tasks') throw new Error('quota');
        return window.originalSetItem.call(this, key, value);
      };
    });
    await close(); await page.locator('#chat-input').fill('存储失败仍保留输入');
    await tools('offline'); await page.locator('#btn-save-offline-task').click();
    assert.equal((await records()).length, 1);
    assert.equal(await page.locator('#chat-input').inputValue(), '存储失败仍保留输入');
    await page.evaluate(() => { Storage.prototype.setItem = window.originalSetItem; });
    const screenshotDir = path.join(os.tmpdir(), 'aidelink-mobile-fifth-batch'); fs.mkdirSync(screenshotDir, { recursive: true });
    for (const [width, height] of [[320, 568], [390, 844], [390, 320]]) {
      await page.setViewportSize({ width, height }); await page.waitForTimeout(250);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      const box = await page.locator('#composer-dialog .dialog-sheet').boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height + 1);
      await page.screenshot({ path: path.join(screenshotDir, `offline-${width}x${height}.png`) });
    }
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ status: 'passed', screenshotDir, checks: ['custom quick reply CRUD/reload', 'local preferences and manual screenshots', 'offline save/reload', 'no automatic sync on reconnect', 'lost receipt retry has one draft', 'original project despite switching', 'removed project preserves local tasks', 'storage failure preserves input', 'short viewport layout'] }, null, 2));
  } finally { await browser.close(); host.kill(); lines.close(); }
}
run().catch(error => { console.error(error.stack || error); process.exitCode = 1; host.kill(); lines.close(); });
