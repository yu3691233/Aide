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
  const page = await context.newPage(); page.setDefaultTimeout(8000);
  const errors = []; page.on('pageerror', error => errors.push(error.message));
  page.on('dialog', dialog => dialog.accept());
  const requests = () => page.evaluate(async () => (await (await fetch('/__test/state')).json()).requests);
  const scenario = scenario => page.evaluate(async scenario => {
    await fetch('/__test/control', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scenario }) });
  }, scenario);
  const tools = async tab => { if (!await page.locator('#composer-dialog').isVisible()) await page.locator('#btn-input-tools').click(); await page.locator(`[data-composer-tab="${tab}"]`).click(); };
  const closeTools = () => page.locator('#btn-close-composer').click();
  const file = name => ({ name, mimeType: name.endsWith('.png') ? 'image/png' : 'text/plain', buffer: Buffer.from('mock file content') });
  const upload = name => page.locator('#composer-file-input').setInputFiles(file(name));
  const waitReady = name => page.locator('.composer-file[data-status="ready"]').filter({ hasText: name }).waitFor();
  const settleWrites = () => page.waitForFunction(() => !window.__AideLinkMobileTestHarness.state.isInputWriteBusy);
  const switchProject = async project => {
    if (await page.locator('#composer-dialog').isVisible()) await closeTools();
    await page.locator('#btn-project-badge').click();
    await page.locator(`.project-item[data-path="C:/Projects/${project}"]`).click();
    await page.waitForFunction(project => window.__AideLinkMobileTestHarness.state.currentProject === `C:/Projects/${project}` && !window.__AideLinkMobileTestHarness.state.isSwitchingProject, project);
  };
  try {
    await page.goto(`${url}/mobile/`, { waitUntil: 'networkidle' });
    await page.waitForFunction(() => Boolean(navigator.serviceWorker.controller));
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    await page.locator('#chat-input').fill('保留输入');
    await tools('quick');
    await page.locator('#composer-quick-list').getByRole('button', { name: '继续', exact: true }).click();
    assert.equal(await page.locator('#chat-input').inputValue(), '保留输入\n继续');
    assert.equal((await requests()).filter(request => request.path === '/send').length, 0);
    await tools('clipboard');
    const clip = page.locator('.clipboard-item[data-clipboard-id="clip-1"]');
    await clip.waitFor();
    await clip.locator('[data-action="pin"]').click();
    await clip.getByRole('button', { name: '取消置顶' }).waitFor();
    assert.deepEqual((await requests()).find(request => request.path === '/clipboard/pin').json, { id: 'clip-1' });
    await page.locator('#composer-clipboard-search').fill('共享');
    assert.equal(await page.locator('.clipboard-item').count(), 1);
    await scenario('clipboard-failure');
    await page.locator('#btn-refresh-clipboard').click();
    await page.locator('#composer-clipboard-status').getByText(/读取失败/).waitFor();
    await clip.locator('[data-action="quote"]').click();
    assert.match(await page.locator('#chat-input').inputValue(), /保留输入\n继续\n共享剪贴板引用内容/);
    assert.equal(await page.evaluate(() => window.composerXss), undefined);

    await scenario('upload-delayed');
    await tools('files');
    await upload('alpha.txt');
    assert.equal(await page.locator('#btn-send').isDisabled(), true);
    await closeTools();
    await page.locator('#ide-select').selectOption('cursor');
    assert.equal(await page.locator('#composer-attachments').isVisible(), false);
    await page.waitForTimeout(950);
    await page.locator('#ide-select').selectOption('codex');
    await tools('files'); await waitReady('alpha.txt');
    const firstUpload = (await requests()).find(request => request.path === '/upload');
    assert.equal(firstUpload.file, 'alpha.txt'); assert.deepEqual(firstUpload.form, {});
    await scenario('upload-failure');
    await upload('beta.png');
    const failed = page.locator('.composer-file[data-status="error"]').filter({ hasText: 'beta.png' });
    await failed.waitFor();
    assert.equal(await page.locator('#btn-send').isDisabled(), true);
    await scenario('success');
    await failed.locator('[data-action="retry"]').click(); await waitReady('beta.png');
    await closeTools();
    await switchProject('second');
    assert.equal(await page.locator('#composer-attachments').isVisible(), false);
    await switchProject('demo');
    assert.match(await page.locator('#composer-attachments').innerText(), /alpha.txt/);

    await page.locator('#chat-input').fill('读取文件');
    await scenario('send-failure');
    await page.locator('#btn-send').click(); await settleWrites();
    assert.equal(await page.locator('#chat-input').inputValue(), '读取文件');
    assert.match(await page.locator('#composer-attachments').innerText(), /alpha.txt.*beta.png/s);
    await scenario('send-delayed-success');
    await page.locator('#btn-send').click();
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness.state.isInputWriteBusy);
    await page.locator('#chat-input').fill('提交期间的新输入');
    await tools('files'); await upload('gamma.txt'); await waitReady('gamma.txt'); await closeTools();
    await settleWrites();
    const sent = (await requests()).find(request => request.path === '/send');
    assert.match(sent.json.text, /C:\/Bridge\/uploads\/alpha.txt/);
    assert.match(sent.json.text, /C:\/Bridge\/uploads\/beta.png/);
    assert.doesNotMatch(sent.json.text, /gamma.txt/);
    assert.equal(sent.json.image, undefined, 'files are explicitly sent as text paths, not fake visual attachments');
    assert.equal(await page.locator('#chat-input').inputValue(), '提交期间的新输入');
    assert.match(await page.locator('#composer-attachments').innerText(), /gamma.txt/);
    assert.doesNotMatch(await page.locator('#composer-attachments').innerText(), /alpha.txt|beta.png/);
    await scenario('success');
    await page.locator('#btn-send-task').click(); await settleWrites();
    const created = (await requests()).find(request => request.path === '/api/tasks/create');
    assert.match(created.json.text, /gamma.txt/); assert.equal(created.json.auto_dispatch, false);
    assert.equal(await page.locator('#composer-attachments').isVisible(), false);

    await tools('files'); await upload('note.txt'); await waitReady('note.txt'); await closeTools();
    await page.locator('#chat-input').fill('离线随记，恢复后由我发送');
    await tools('notes');
    await page.locator('#btn-save-note').click();
    assert.equal(await page.locator('.composer-note').count(), 1);
    await page.locator('#btn-save-note').click();
    assert.equal(await page.locator('.composer-note').count(), 1, 'saving the same note twice should not duplicate it');
    await closeTools(); await switchProject('second');
    await tools('notes'); assert.equal(await page.locator('.composer-note').count(), 0);
    await closeTools(); await switchProject('demo');
    await context.setOffline(true);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => window.__AideLinkMobileTestHarness?.state.currentProject === 'C:/Projects/demo');
    await tools('notes');
    assert.equal(await page.locator('.composer-note').count(), 1, 'offline shell should retain the last project and its local notes');
    await closeTools();
    assert.equal(await page.locator('#btn-send').isDisabled(), true, 'restored offline context is not a live IDE connection');
    await page.locator('#chat-input').fill('断网时新增随记');
    await tools('notes'); await page.locator('#btn-save-note').click();
    assert.equal(await page.locator('.composer-note').count(), 2);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await tools('notes'); assert.equal(await page.locator('.composer-note').count(), 2);
    const savedNote = page.locator('.composer-note').filter({ hasText: '离线随记，恢复后由我发送' });
    await savedNote.locator('[data-action="restore"]').click();
    assert.match(await page.locator('#chat-input').inputValue(), /断网时新增随记\n离线随记/);
    assert.match(await page.locator('#composer-attachments').innerText(), /note.txt/);
    await context.setOffline(false);
    try {
      await page.waitForFunction(() => window.__AideLinkMobileTestHarness.state.idesLoaded && window.__AideLinkMobileTestHarness.state.projectsLoaded);
    } catch (error) {
      console.error(await page.evaluate(() => ({ online: navigator.onLine, project: window.__AideLinkMobileTestHarness.state.currentProject, projectsLoaded: window.__AideLinkMobileTestHarness.state.projectsLoaded, idesLoaded: window.__AideLinkMobileTestHarness.state.idesLoaded, inputBusy: window.__AideLinkMobileTestHarness.state.isInputWriteBusy })));
      throw error;
    }
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    assert.equal((await requests()).filter(request => request.path === '/send' || request.path.endsWith('/dispatch')).length, 0, 'reconnecting and restoring notes must not send or dispatch');
    await tools('notes');
    await page.locator('.composer-note').filter({ hasText: '断网时新增随记' }).locator('[data-action="delete"]').click();
    assert.equal(await page.locator('.composer-note').count(), 1);
    await closeTools(); await page.locator('#chat-input').fill('');
    await scenario('success');
    await page.locator('#btn-send').click(); await settleWrites();
    assert.match((await requests()).find(request => request.path === '/send').json.text, /请查看以下附件。/);
    assert.equal(await page.locator('#composer-attachments').isVisible(), false);

    // Re-select failed files after a reload: the browser cannot retain File objects.
    await scenario('upload-failure'); await tools('files'); await upload('reload.txt');
    await page.locator('.composer-file[data-status="error"]').waitFor();
    await page.reload({ waitUntil: 'networkidle' });
    await page.evaluate(() => window.__AideLinkMobileTestHarness.stopPolling());
    await tools('files'); assert.match(await page.locator('#composer-file-list').innerText(), /重新选择/);
    await scenario('success'); await upload('reload.txt'); await waitReady('reload.txt');
    assert.equal(await page.locator('.composer-file').count(), 1);
    await page.locator('.composer-file [data-action="remove"]').click();
    assert.equal(await page.locator('#composer-attachments').isVisible(), false);
    const screenshotDir = path.join(os.tmpdir(), 'aidelink-mobile-second-batch'); fs.mkdirSync(screenshotDir, { recursive: true });
    for (const [width, height] of [[320, 568], [390, 844], [390, 320]]) {
      await page.setViewportSize({ width, height }); await page.waitForTimeout(50);
      const box = await page.locator('#composer-dialog .dialog-sheet').boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height + 1, 'tools dialog must fit the visible viewport');
      await page.screenshot({ path: path.join(screenshotDir, `composer-${width}x${height}.png`) });
    }
    assert.deepEqual(errors, []);
    console.log(JSON.stringify({ status: 'passed', screenshotDir, checks: ['quick phrases and safe clipboard quotes', 'pin and clipboard failures', 'upload retries and IDE/project isolation', 'send snapshots preserve later edits and files', 'task attachment context', 'offline notes after reload', 'no automatic dispatch after reconnect', 'file re-selection after reload', 'attachment-only sending', 'small-screen dialogs'] }, null, 2));
  } finally { await browser.close(); host.kill(); lines.close(); }
}
run().catch(error => { console.error(error.stack || error); process.exitCode = 1; host.kill(); lines.close(); });
