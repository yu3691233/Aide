/* Visible task selection and explicit sequential operations; no automatic retry. */
(() => {
  'use strict';
  window.createMobileBatch = app => {
    const { state } = app;
    const ids = ['btn-batch-toggle', 'task-batch-toolbar', 'batch-count', 'btn-batch-visible',
      'btn-batch-dispatch', 'btn-batch-complete', 'btn-batch-delete', 'batch-dispatch-dialog',
      'btn-close-batch-dispatch', 'batch-dispatch-summary', 'batch-dispatch-target', 'btn-batch-confirm-dispatch'];
    const dom = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
    let visible = [], contextKey = '', revision = 0, dispatchSnapshot = null;
    const context = () => `${state.currentProject}::${state.currentTarget}`;
    const selected = () => visible.filter(task => state.selectedTaskIds.has(task.task_id));
    const eligible = (task, operation) => operation === 'delete' || (operation === 'complete'
      ? String(task.status).toLowerCase() === 'pending_test'
      : ['draft', 'queued', 'pending', 'pending_dispatch'].includes(String(task.status).toLowerCase()));
    const canWrite = () => !app.hasActiveWrite() && !state.isSwitchingProject && state.projectsLoaded &&
      state.tasksProject === state.currentProject && Boolean(state.currentProject) && navigator.onLine;
    const snapshot = () => ({ project: state.currentProject, projectName: state.currentProjectName, target: state.currentTarget,
      revision, projectToken: state.projectRaceToken, targetToken: state.targetSelectionToken });
    const same = snap => snap && snap.project === state.currentProject && snap.target === state.currentTarget &&
      snap.revision === revision && snap.projectToken === state.projectRaceToken && snap.targetToken === state.targetSelectionToken;
    const pathKey = path => String(path || '').replace(/\\/g, '/').replace(/\/$/, '').toLowerCase();
    function closeDialog() {
      dispatchSnapshot = null; state.isBatchDialogOpen = false;
      dom['batch-dispatch-dialog'].hidden = true; app.updateScreenshotPauseState();
    }
    function close() {
      revision++; state.isBatchMode = false; state.selectedTaskIds.clear(); closeDialog(); update(); app.syncVisualViewport();
    }
    function update() {
      const tasks = selected(), enabled = canWrite();
      dom['btn-batch-toggle'].hidden = state.workspaceView !== 'tasks';
      dom['btn-batch-toggle'].textContent = state.isBatchMode ? '退出多选' : '多选';
      dom['btn-batch-toggle'].disabled = app.hasActiveWrite() || state.tasksProject !== state.currentProject;
      dom['task-batch-toolbar'].hidden = !state.isBatchMode || state.workspaceView !== 'tasks';
      dom['batch-count'].textContent = state.isBatchWriteBusy ? '处理中…' : `已选 ${tasks.length}`;
      dom['btn-batch-visible'].disabled = state.isBatchWriteBusy || !visible.length;
      const all = visible.length && visible.every(task => state.selectedTaskIds.has(task.task_id));
      dom['btn-batch-visible'].textContent = all ? '取消全选' : '全选当前';
      for (const operation of ['dispatch', 'complete', 'delete'])
        dom[`btn-batch-${operation}`].disabled = !enabled || !tasks.some(task => eligible(task, operation));
      dom['btn-batch-confirm-dispatch'].disabled = !enabled || !same(dispatchSnapshot?.context) ||
        !state.desktopIdes.some(ide => ide.key === dom['batch-dispatch-target'].value);
      document.querySelectorAll('.task-batch-checkbox').forEach(input => { input.disabled = state.isBatchWriteBusy; });
    }
    function render(tasks) {
      if (contextKey !== context()) { close(); contextKey = context(); }
      visible = tasks;
      const ids = new Set(tasks.map(task => task.task_id));
      state.selectedTaskIds.forEach(id => { if (!ids.has(id)) state.selectedTaskIds.delete(id); });
      if (dispatchSnapshot && dispatchSnapshot.tasks.some(task => !state.selectedTaskIds.has(task.task_id))) closeDialog();
      update();
    }
    function toggle(taskId) {
      if (!state.isBatchMode || state.isBatchWriteBusy) return;
      if (state.selectedTaskIds.has(taskId)) state.selectedTaskIds.delete(taskId);
      else state.selectedTaskIds.add(taskId);
      app.renderTasks();
    }
    function decorate(header, task) {
      if (!state.isBatchMode) return;
      const checkbox = document.createElement('input'); checkbox.type = 'checkbox';
      checkbox.className = 'task-batch-checkbox'; checkbox.checked = state.selectedTaskIds.has(task.task_id);
      checkbox.disabled = state.isBatchWriteBusy; checkbox.setAttribute('aria-label', `选择任务 ${task.title || task.task_id}`);
      checkbox.addEventListener('click', event => event.stopPropagation());
      checkbox.addEventListener('change', () => toggle(task.task_id)); header.prepend(checkbox);
    }
    async function request(url, options = {}) {
      const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 30000);
      try {
        const response = await app.apiFetch(url, { ...options, signal: controller.signal });
        const data = await response.json();
        if (!response.ok || !(data.ok || data.success)) {
          const error = new Error(data.error || data.message || `HTTP ${response.status}`);
          error.uncertain = response.status >= 500; throw error;
        }
        return data;
      } finally { clearTimeout(timer); }
    }
    async function execute(operation, tasks, snap, target = '') {
      if (!canWrite() || !same(snap)) return;
      if (operation === 'dispatch' && !state.desktopIdes.some(ide => ide.key === target)) return;
      state.isBatchWriteBusy = true; app.updateInputActionState(); update();
      let successes = 0, rejected = 0, skipped = 0, stopped = false;
      const issues = [];
      try {
        for (const task of tasks) {
          if (!same(snap) || !navigator.onLine) { stopped = true; break; }
          const label = String(task.title || task.task_id).slice(0, 24);
          try {
            const current = (await request(`/api/tasks/${encodeURIComponent(task.task_id)}`)).task;
            if (!same(snap)) { stopped = true; break; }
            if (!current || pathKey(current.project) !== pathKey(snap.project) || !eligible(current, operation)) {
              skipped++; issues.push(`${label}：状态或项目已变，已跳过`); continue;
            }
            if (operation === 'dispatch' && !state.desktopIdes.some(ide => ide.key === target)) {
              stopped = true; issues.push('所选 IDE 已不可用'); break;
            }
            const url = `/api/tasks/${encodeURIComponent(task.task_id)}${operation === 'delete' ? '' : `/${operation}`}`;
            await request(url, operation === 'delete' ? { method: 'DELETE' } : {
              method: 'POST', ...(operation === 'dispatch' ? { body: JSON.stringify({ target_ide: target }) } : {}),
            });
            successes++;
            if (same(snap)) state.selectedTaskIds.delete(task.task_id);
          } catch (error) {
            rejected++; issues.push(`${label}：${error.message || '连接异常'}`);
            if (error.uncertain !== false) { stopped = true; break; }
          }
        }
      } finally {
        state.isBatchWriteBusy = false; app.updateInputActionState();
        await app.loadTasks(); app.renderTasks(); app.syncVisualViewport();
        const origin = same(snap) ? '' : `原项目 ${snap.projectName || '任务项目'}${operation === 'dispatch' ? ` → ${target}` : ''} · `;
        app.showNotice(`${origin}批量${{ dispatch: '派发', complete: '验收', delete: '删除' }[operation]}：成功 ${successes}，失败/未确认 ${rejected}，跳过 ${skipped}${stopped ? '；后续已停止，请刷新核对' : ''}${issues.length ? `。${issues.slice(0, 3).join('；')}` : ''}`);
      }
    }
    dom['btn-batch-toggle'].addEventListener('click', () => {
      if (app.hasActiveWrite()) return;
      if (state.isBatchMode) close();
      else { contextKey = context(); state.isBatchMode = true; state.selectedTaskIds.clear(); }
      app.renderTasks(); app.syncVisualViewport();
    });
    dom['btn-batch-visible'].addEventListener('click', () => {
      if (state.isBatchWriteBusy) return;
      const all = visible.every(task => state.selectedTaskIds.has(task.task_id));
      visible.forEach(task => all ? state.selectedTaskIds.delete(task.task_id) : state.selectedTaskIds.add(task.task_id));
      app.renderTasks();
    });
    for (const operation of ['complete', 'delete']) dom[`btn-batch-${operation}`].addEventListener('click', () => {
      if (!canWrite()) return;
      const all = selected(), tasks = all.filter(task => eligible(task, operation)), snap = snapshot();
      if (!tasks.length) return;
      const message = operation === 'delete' ? `删除所选 ${tasks.length} 条任务记录？删除记录不会保证电脑 IDE 已停止执行。`
        : `确认验收 ${tasks.length} 条待验收任务？其余 ${all.length - tasks.length} 条将保留选择。`;
      if (confirm(message)) execute(operation, tasks, snap);
    });
    dom['btn-batch-dispatch'].addEventListener('click', () => {
      if (!canWrite()) return;
      const all = selected(), tasks = all.filter(task => eligible(task, 'dispatch'));
      if (!tasks.length) return;
      dispatchSnapshot = { tasks, context: snapshot() };
      const select = dom['batch-dispatch-target']; select.replaceChildren();
      const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = '请选择执行 IDE'; select.append(placeholder);
      state.desktopIdes.forEach(ide => { const option = document.createElement('option'); option.value = ide.key; option.textContent = ide.name || ide.key; select.append(option); });
      dom['batch-dispatch-summary'].textContent = `待派发 ${tasks.length} 条；其余 ${all.length - tasks.length} 条不派发。`;
      state.isBatchDialogOpen = true; dom['batch-dispatch-dialog'].hidden = false; update(); app.updateScreenshotPauseState();
    });
    dom['btn-batch-confirm-dispatch'].addEventListener('click', () => {
      const snap = dispatchSnapshot, target = dom['batch-dispatch-target'].value;
      if (!snap || !canWrite() || !same(snap.context) || !state.desktopIdes.some(ide => ide.key === target)) return;
      closeDialog(); execute('dispatch', snap.tasks, snap.context, target);
    });
    dom['batch-dispatch-target'].addEventListener('change', update);
    dom['btn-close-batch-dispatch'].addEventListener('click', closeDialog);
    dom['batch-dispatch-dialog'].addEventListener('click', event => { if (event.target === dom['batch-dispatch-dialog']) closeDialog(); });
    return { render, update, close, closeDialog, toggle, decorate };
  };
})();
