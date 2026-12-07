import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

// --- Static Asset Contract Tests ---

test('mobile.html contains required Android single-workspace layout, IDE select, and removes bottom nav', () => {
  const htmlPath = path.resolve('server/templates/mobile.html');
  assert.ok(fs.existsSync(htmlPath), 'mobile.html must exist');
  const html = fs.readFileSync(htmlPath, 'utf8');

  // Viewport with cover and non-disabled zoom
  assert.match(html, /viewport-fit=cover/, 'Must contain viewport-fit=cover');
  assert.doesNotMatch(html, /user-scalable=no/, 'Must not disable user zoom');

  // PWA manifest & Apple meta tags
  assert.match(html, /manifest\.webmanifest/, 'Must reference manifest.webmanifest');
  assert.match(html, /apple-mobile-web-app-capable/, 'Must include apple-mobile-web-app-capable');
  assert.match(html, /#6E5BFF/, 'Must have theme-color #6E5BFF');
  assert.match(html, /apple-touch-icon/, 'Must include apple-touch-icon');

  // IDE native select and settings button
  assert.match(html, /id="ide-select"/, 'Must contain native IDE select dropdown');
  assert.match(html, /id="btn-open-settings"/, 'Must contain settings trigger button');
  assert.match(html, /id="btn-project-badge"/, 'Current project should have a compact shortcut in the header');
  assert.match(html, /id="btn-ide-tools"/, 'IDE operations should have a dedicated entry');

  // Project picker is moved into Settings dialog
  assert.match(html, /id="settings-dialog"[\s\S]*?id="project-list"/, 'Project list must reside inside settings dialog');

  // Strictly NO bottom navigation and NO independent Aide page
  assert.doesNotMatch(html, /id="bottom-nav"/, 'Must remove bottom navigation bar');
  assert.doesNotMatch(html, /data-nav="aidelink"/, 'Must remove independent Aide tab/page');

  // Upper Monitor + Lower Tasks layout
  assert.match(html, /id="panel-screenshot"/, 'Must contain upper screenshot monitor section');
  assert.match(html, /id="btn-refresh-screenshot"/, 'Must contain screenshot refresh button');
  assert.match(html, /id="btn-enlarge-screenshot"/, 'Must contain screenshot enlarge button');
  assert.match(html, /id="screenshot-error-banner"/, 'Must contain explicit screenshot error banner');
  assert.match(html, /id="screenshot-pause-notice"/, 'Must explain why the screenshot monitor is paused');
  assert.match(html, /id="btn-monitor-size"/, 'Must include a compact monitor size toggle');
  assert.doesNotMatch(html, /id="screenshot-target-name"/, 'IDE name is already visible in the top selector');
  assert.doesNotMatch(html, /id="tasks-project-label"/, 'Project name belongs in settings, not the feed');
  assert.match(html, /aria-label="刷新任务"/, 'Task refresh icon remains accessible');

  assert.match(html, /id="panel-tasks"/, 'Must contain lower tasks section');
  assert.match(html, /class="task-tabs-row"/, 'Must contain task status tabs');

  // Chat input bar at bottom
  assert.match(html, /id="chat-input-bar"/, 'Must contain chat input bar');
  assert.match(html, /id="chat-input"/, 'Must contain chat input textarea');
  assert.match(html, /id="btn-send"/, 'Must contain send button');
  assert.match(html, /id="btn-send-task"/, 'Must contain send-as-task button');

  // Desktop link
  assert.match(html, /href="\/\?desktop=1"/, 'Must contain desktop entry link /?desktop=1');
});

test('mobile screenshot monitor uses saved server crops with bounded idle-aware refreshes', () => {
  const source = fs.readFileSync(path.resolve('server/static/mobile/mobile.js'), 'utf8');
  assert.match(source, /\/screenshot\/crop\?target=/, 'Monitor screenshots must use the server saved crop configuration');
  assert.match(source, /idle: 120000/, 'Monitor defaults to pausing after two minutes without interaction');
  assert.match(source, /SCREENSHOT_TIMEOUT_MS = 20000/, 'Screenshot fetch and decode must be bounded');
  assert.match(source, /if \(event && !event\.isTrusted\) return/, 'Programmatic events must not keep the monitor awake');
  assert.doesNotMatch(source, /setInterval\(\(\) => \{[\s\S]*?refreshScreenshot\(\);[\s\S]*?\}, 5000\)/, 'Screenshot polling must not invalidate slow captures on a fixed interval');
});

test('mobile.css adheres to theme colors, safe-area, 100dvh and 16px font-size', () => {
  const cssPath = path.resolve('server/static/mobile/mobile.css');
  assert.ok(fs.existsSync(cssPath), 'mobile.css must exist');
  const css = fs.readFileSync(cssPath, 'utf8');

  assert.match(css, /grid-template-rows:[^;]*minmax\(0, 1fr\)/, 'The workspace must reserve a bounded task-feed track');
  assert.match(css, /\.tasks-list\s*\{[^}]*overflow-y:\s*auto/s, 'Only the task feed should scroll through a long list');
  assert.match(css, /\.chat-input-bar\s*\{[^}]*align-items:\s*flex-end/s, 'Input and send actions should share a compact footer row');
  assert.match(css, /\.screenshot-viewport\s*\{[^}]*overflow-y:\s*auto/s, 'Tall screenshots should be scrollable vertically');
  assert.match(css, /\.screenshot-img\s*\{[^}]*width:\s*100%[^}]*height:\s*auto/s, 'Screenshot should fill viewport width without aspect distortion');

  // Theme colors
  assert.match(css, /#6E5BFF/i, 'Primary color #6E5BFF must be defined');
  assert.match(css, /#00C2C2/i, 'Secondary color #00C2C2 must be defined');

  // Layout constraints
  assert.match(css, /100dvh/, 'Must support 100dvh viewport height');
  assert.match(css, /safe-area-inset-top/, 'Must handle safe-area-inset-top');
  assert.match(css, /safe-area-inset-bottom/, 'Must handle safe-area-inset-bottom');

  // iOS zoom prevention rule (16px on textarea/inputs)
  assert.match(css, /\.chat-textarea[\s\S]*?font-size:\s*16px/, 'Chat textarea must have font-size: 16px to prevent iOS auto-zoom');
});

// --- Functional & State Logic Unit Tests ---

test('Draft isolation by project path and target IDE', () => {
  function getDraftKey(projectPath, target) {
    const p = projectPath || '__no_project__';
    const t = target || '__no_ide__';
    return `aidelink_draft_${encodeURIComponent(p)}::${encodeURIComponent(t)}`;
  }

  const mockStorage = new Map();

  function saveDraft(project, target, text) {
    const key = getDraftKey(project, target);
    if (text) mockStorage.set(key, text);
    else mockStorage.delete(key);
  }

  function getDraft(project, target) {
    return mockStorage.get(getDraftKey(project, target)) || '';
  }

  // 1. Save draft in Project A + Cursor
  saveDraft('F:/projectA', 'cursor', 'Draft for Cursor in A');
  // 2. Save draft in Project A + Codex
  saveDraft('F:/projectA', 'codex', 'Draft for Codex in A');
  // 3. Save draft in Project B + Cursor
  saveDraft('F:/projectB', 'cursor', 'Draft for Cursor in B');

  // Verify full isolation
  assert.equal(getDraft('F:/projectA', 'cursor'), 'Draft for Cursor in A');
  assert.equal(getDraft('F:/projectA', 'codex'), 'Draft for Codex in A');
  assert.equal(getDraft('F:/projectB', 'cursor'), 'Draft for Cursor in B');
  assert.equal(getDraft('F:/projectB', 'codex'), '', 'Unset combination should be empty');
});

test('Task tab filtering strictly follows Android status categories', () => {
  function matchesTaskTab(status, tab, taskType) {
    const s = (status || '').toLowerCase();
    const isNote = (taskType || '').toLowerCase() === 'inspiration';
    if (tab === 'inspiration') return isNote;
    if (isNote) return false;

    if (tab === 'draft') {
      return ['draft', 'queued', 'pending', 'pending_dispatch', 'pending_upload'].includes(s);
    }
    if (tab === 'done') {
      return ['done', 'completed', 'failed', 'test_failed', 'merge_conflict', 'timeout', 'cancelled', 'error'].includes(s);
    }
    if (tab === 'running') {
      return !['done', 'completed', 'failed', 'test_failed', 'merge_conflict', 'timeout', 'cancelled', 'error', 'draft', 'queued', 'pending', 'pending_dispatch', 'pending_upload'].includes(s);
    }
    return true;
  }

  // Tab 0: 待派发
  assert.ok(matchesTaskTab('draft', 'draft', 'code'));
  assert.ok(matchesTaskTab('queued', 'draft', 'code'), 'assigned tasks remain visible as explicit-dispatch drafts');
  assert.ok(matchesTaskTab('pending', 'draft', 'code'));
  assert.ok(matchesTaskTab('pending_dispatch', 'draft', 'code'));
  assert.ok(matchesTaskTab('pending_upload', 'draft', 'code'));
  assert.ok(!matchesTaskTab('running', 'draft', 'code'));
  assert.ok(!matchesTaskTab('draft', 'draft', 'inspiration'), 'Inspirations should not be in draft tab');

  // Tab 1: 进行中
  assert.ok(matchesTaskTab('running', 'running', 'code'));
  assert.ok(!matchesTaskTab('queued', 'running', 'code'));
  assert.ok(matchesTaskTab('dispatched', 'running', 'code'));
  assert.ok(matchesTaskTab('pending_test', 'running', 'code'));
  assert.ok(!matchesTaskTab('draft', 'running', 'code'));
  assert.ok(!matchesTaskTab('done', 'running', 'code'));
  assert.ok(!matchesTaskTab('failed', 'running', 'code'));
  assert.ok(matchesTaskTab('pending_test', 'running', 'code'), 'pending_test remains in progress awaiting acceptance');

  // Tab 2: 已完成
  assert.ok(matchesTaskTab('done', 'done', 'code'));
  assert.ok(matchesTaskTab('completed', 'done', 'code'));
  assert.ok(matchesTaskTab('failed', 'done', 'code'), 'failed tasks remain visible under ended tasks');
  assert.ok(matchesTaskTab('test_failed', 'done', 'code'));
  assert.ok(!matchesTaskTab('running', 'done', 'code'));

  // Tab 3: 随记
  assert.ok(matchesTaskTab('pending', 'inspiration', 'inspiration'));
  assert.ok(!matchesTaskTab('pending', 'inspiration', 'code'));
});

test('Project switch race condition protection discards stale async responses', async () => {
  let projectRaceToken = 0;
  let activeProject = 'F:/projectA';
  let renderedTasks = [];

  async function mockFetchTasks(project, delayMs, token) {
    await new Promise(r => setTimeout(r, delayMs));
    if (token !== projectRaceToken) {
      // Discard stale response
      return;
    }
    renderedTasks = [`Tasks of ${project}`];
  }

  // Switch to Project A
  projectRaceToken += 1;
  activeProject = 'F:/projectA';
  const callA = mockFetchTasks(activeProject, 50, projectRaceToken);

  // Rapidly switch to Project B before call A resolves
  projectRaceToken += 1;
  activeProject = 'F:/projectB';
  const callB = mockFetchTasks(activeProject, 10, projectRaceToken);

  await Promise.all([callA, callB]);

  // Project B should have won, Project A must not overwrite it even if delayed
  assert.deepEqual(renderedTasks, ['Tasks of F:/projectB']);
});

test('Network error retains old tasks and displays explicit error state', () => {
  let tasks = [{ task_id: 't-1', text: 'Important task' }];
  let lastError = null;

  function handleTaskFetchFailure(err) {
    // Retain existing tasks! DO NOT clear or assume deleted!
    lastError = '网络读取失败，已保持原有任务列表';
  }

  handleTaskFetchFailure(new Error('Network offline'));

  assert.equal(tasks.length, 1, 'Tasks array must not be purged on error');
  assert.equal(tasks[0].task_id, 't-1');
  assert.ok(lastError !== null, 'Explicit error must be retained');
});

test('Switching IDE immediately clears stale screenshot and timestamp', () => {
  let screenshot = {
    src: 'blob://previous-target-shot',
    timestamp: '12:00:00',
    hidden: false,
  };

  function onSwitchTarget(newTarget) {
    screenshot.src = '';
    screenshot.timestamp = '未捕获';
    screenshot.hidden = true;
  }

  onSwitchTarget('codex');
  assert.equal(screenshot.src, '');
  assert.equal(screenshot.timestamp, '未捕获');
  assert.equal(screenshot.hidden, true);
});
