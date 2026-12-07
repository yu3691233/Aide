/* Input helpers use the existing bridge; local notes never dispatch themselves. */
(() => {
  'use strict';
  window.createMobileComposer = (app) => {
    const { state, el } = app;
    const byId = id => document.getElementById(id);
    const dialog = byId('composer-dialog');
    const footerFiles = byId('composer-attachments');
    const fileList = byId('composer-file-list');
    const clipboardList = byId('composer-clipboard-list');
    const clipboardStatus = byId('composer-clipboard-status');
    const notesList = byId('composer-notes-list');
    const saveNoteButton = byId('btn-save-note');
    const filesByContext = new Map();
    const fileBlobs = new Map();
    const uploads = new Map();
    const pinWrites = new Set();
    let currentContext = '';
    let clipboard = [];
    let clipboardToken = 0;
    let editingQuick = null;
    const quickKey = 'aidelink_mobile_quick_replies';
    const offlineKey = 'aidelink_mobile_offline_tasks';
    const defaultQuick = ['继续', '请先给出计划', '检查并修复问题', '总结当前进度'];
    const uid = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    const contextKey = () => `aidelink_files_${encodeURIComponent(state.currentProject)}::${encodeURIComponent(state.currentTarget)}`;
    const notesKey = () => `aidelink_local_notes_${encodeURIComponent(state.currentProject)}`;
    const readList = key => {
      const value = JSON.parse(localStorage.getItem(key) || '[]');
      if (!Array.isArray(value)) throw new Error('本机记录格式异常');
      return value;
    };
    function storeList(key, value) {
      try { localStorage.setItem(key, JSON.stringify(value)); return true; }
      catch (_) { app.showNotice('浏览器未能保存本机记录。请保留当前页面和输入后重试。'); return false; }
    }
    function contextFiles(key = contextKey()) {
      if (!filesByContext.has(key)) {
        try {
          filesByContext.set(key, readList(key).filter(file => file && typeof file.id === 'string' && typeof file.name === 'string')
            .map(file => ({ ...file, status: file.status === 'ready' && typeof file.path === 'string' && file.path ? 'ready' : 'error', error: file.path ? '' : '请重新选择文件上传' })));
        } catch (_) { app.showNotice('无法读取本机附件记录。请保留页面中的输入后重试。'); filesByContext.set(key, []); }
      }
      return filesByContext.get(key);
    }
    function persistFiles(key) { return storeList(key, contextFiles(key)); }
    function button(text, handler, className = 'btn-action-secondary') {
      const item = document.createElement('button');
      item.type = 'button'; item.className = className; item.textContent = text;
      item.addEventListener('click', handler);
      return item;
    }
    function appendText(text) {
      if (state.isSwitchingProject) return;
      el.chatInput.value += `${el.chatInput.value && !el.chatInput.value.endsWith('\n') ? '\n' : ''}${text}`;
      app.saveCurrentDraft(); app.resizeChatInput(); app.syncVisualViewport();
      close(); el.chatInput.focus();
    }
    function setTab(tab) {
      dialog.querySelectorAll('[data-composer-tab]').forEach(item => {
        const selected = item.dataset.composerTab === tab;
        item.classList.toggle('active', selected); item.setAttribute('aria-selected', String(selected));
        byId(`composer-${item.dataset.composerTab}-panel`).hidden = !selected;
      });
      if (tab === 'clipboard') loadClipboard();
      if (tab === 'notes') renderNotes();
      if (tab === 'files') renderFiles();
      if (tab === 'quick') renderQuick();
      if (tab === 'offline') renderOffline();
    }
    function open() {
      if (state.isSwitchingProject) return;
      state.isComposerOpen = true; dialog.hidden = false;
      app.updateScreenshotPauseState(); renderNotes(); updateActionState();
    }
    function close() {
      state.isComposerOpen = false; dialog.hidden = true;
      app.updateScreenshotPauseState();
    }
    function renderClipboard() {
      clipboardList.textContent = '';
      const query = byId('composer-clipboard-search').value.trim().toLocaleLowerCase();
      const matches = clipboard.filter(item => String(item.text || '').toLocaleLowerCase().includes(query));
      if (!matches.length) clipboardList.textContent = '暂无匹配的剪贴板内容';
      matches.forEach(item => {
        const row = document.createElement('article'); row.className = 'task-card clipboard-item';
        row.dataset.clipboardId = item.id || '';
        const text = document.createElement('p'); text.className = 'composer-item-text'; text.textContent = item.text || '';
        const actions = document.createElement('div'); actions.className = 'composer-item-actions';
        const pin = button(item.pinned ? '取消置顶' : '置顶', () => togglePin(item));
        pin.dataset.action = 'pin'; pin.disabled = pinWrites.has(item.id || item.text);
        const quote = button('引用', () => appendText(item.text || '')); quote.dataset.action = 'quote';
        actions.append(pin, quote); row.append(text, actions); clipboardList.appendChild(row);
      });
    }
    async function loadClipboard() {
      const token = ++clipboardToken;
      clipboardStatus.textContent = '正在读取…';
      try {
        const res = await app.apiFetch('/clipboard?limit=100');
        const data = await res.json();
        if (token !== clipboardToken) return;
        if (!res.ok || !Array.isArray(data)) throw new Error('读取失败');
        clipboard = data.filter(item => item && typeof item === 'object' && typeof item.text === 'string');
        clipboardStatus.textContent = `${clipboard.length} 条共享记录`;
      } catch (_) {
        if (token !== clipboardToken) return;
        clipboardStatus.textContent = '读取失败，已保留原记录，请点击刷新重试。';
      }
      renderClipboard();
    }
    async function togglePin(item) {
      const id = item.id || item.text;
      if (pinWrites.has(id)) return;
      pinWrites.add(id); renderClipboard();
      try {
        const res = await app.apiFetch('/clipboard/pin', { method: 'POST', body: JSON.stringify(item.id ? { id: item.id } : { text: item.text }) });
        const data = await res.json();
        if (!res.ok || data.status !== 'success') throw new Error(data.message || '置顶失败');
        await loadClipboard();
      } catch (err) { app.showNotice(`置顶未确认，请刷新确认后再重试：${err.message}`); }
      finally { pinWrites.delete(id); renderClipboard(); }
    }
    async function upload(file, key) {
      if (uploads.has(file.id)) return;
      const blob = fileBlobs.get(file.id);
      if (!blob) { app.showNotice('请重新选择该文件后上传。'); return; }
      const controller = new AbortController();
      uploads.set(file.id, controller); file.status = 'uploading'; file.error = '';
      persistFiles(key); renderFiles();
      const timer = setTimeout(() => controller.abort(), 120000);
      try {
        const body = new FormData(); body.append('file', blob, file.name);
        const res = await app.apiFetch('/upload', { method: 'POST', body, signal: controller.signal });
        const data = await res.json();
        if (!res.ok || !data.ok || typeof data.path !== 'string' || !data.path) throw new Error(data.raw || data.message || `HTTP ${res.status}`);
        if (!contextFiles(key).some(item => item.id === file.id)) return;
        file.status = 'ready'; file.path = data.path; file.error = '';
        fileBlobs.delete(file.id);
      } catch (err) {
        if (!contextFiles(key).some(item => item.id === file.id)) return;
        file.status = 'error'; file.error = err.name === 'AbortError' ? '上传中断或超时，请确认后重试' : err.message;
      } finally {
        clearTimeout(timer); uploads.delete(file.id); persistFiles(key); renderFiles();
      }
    }
    function selectFiles(fileInput) {
      const key = contextKey();
      // Keep each upload bound to its originating project and IDE.
      for (const blob of [...fileInput.files]) {
        if (blob.size > 50 * 1024 * 1024) { app.showNotice(`${blob.name} 超过 50 MB，请选择较小文件。`); continue; }
        const file = { id: uid(), name: blob.name, size: blob.size, status: 'uploading', path: '' };
        const reselected = contextFiles(key).find(item => item.status === 'error' && !fileBlobs.has(item.id) && item.name === blob.name && item.size === blob.size);
        if (reselected) contextFiles(key).splice(contextFiles(key).indexOf(reselected), 1);
        contextFiles(key).push(file); fileBlobs.set(file.id, blob);
        upload(file, key);
      }
      fileInput.value = ''; renderFiles();
    }
    function removeFile(file, key = contextKey()) {
      uploads.get(file.id)?.abort(); fileBlobs.delete(file.id);
      filesByContext.set(key, contextFiles(key).filter(item => item.id !== file.id));
      persistFiles(key); renderFiles();
    }
    function renderFiles() {
      const key = contextKey(); const files = contextFiles(key);
      footerFiles.textContent = ''; fileList.textContent = ''; footerFiles.hidden = !files.length;
      for (const file of files) {
        const status = file.status === 'ready' ? '已上传 · 按路径发送' : file.status === 'uploading' ? '上传中…' : `未上传：${file.error || '需要重新选择文件'}`;
        const row = document.createElement('article'); row.className = 'task-card composer-file'; row.dataset.fileId = file.id; row.dataset.status = file.status;
        const label = document.createElement('p'); label.className = 'composer-item-text'; label.textContent = `${file.name}\n${status}`;
        const actions = document.createElement('div'); actions.className = 'composer-item-actions';
        if (file.status === 'error' && fileBlobs.has(file.id)) {
          const retry = button('重试上传', () => upload(file, key)); retry.dataset.action = 'retry'; actions.appendChild(retry);
        }
        const remove = button('移除', () => removeFile(file, key)); remove.dataset.action = 'remove'; actions.appendChild(remove);
        row.append(label, actions); fileList.appendChild(row);
        const chip = button(`${file.name} · ${file.status === 'ready' ? '已上传' : file.status === 'uploading' ? '上传中' : '未上传'}`, () => { open(); setTab('files'); }, 'composer-file-chip');
        chip.title = status; chip.dataset.status = file.status; footerFiles.appendChild(chip);
      }
      app.updateInputActionState(); app.syncVisualViewport();
    }
    function snapshot() {
      const key = contextKey();
      const files = contextFiles(key).filter(file => file.status === 'ready' && file.path).map(file => ({ id: file.id, path: file.path, name: file.name }));
      return { key, files, contextText: files.length ? `附件（电脑上已上传的文件路径，请按需读取）：\n${files.map(file => `- ${file.name.replace(/[\r\n]/g, ' ')}：${file.path}`).join('\n')}` : '' };
    }
    function clearIfUnchanged(saved) {
      if (!saved) return;
      filesByContext.set(saved.key, contextFiles(saved.key).filter(file => !saved.files.some(previous => previous.id === file.id && previous.path === file.path)));
      persistFiles(saved.key); renderFiles();
    }
    function renderNotes() {
      byId('composer-notes-project').textContent = `当前项目：${state.currentProjectName || '未选择项目'}`;
      notesList.textContent = '';
      let notes;
      try { notes = readList(notesKey()); }
      catch (_) { notesList.textContent = '本机随记读取失败，请保留浏览器数据后重试。'; return; }
      if (!notes.length) notesList.textContent = '当前项目暂无本机随记';
      for (const note of notes) {
        if (!note || typeof note.text !== 'string') continue;
        const row = document.createElement('article'); row.className = 'task-card composer-note'; row.dataset.noteId = note.id;
        const text = document.createElement('p'); text.className = 'composer-item-text'; text.textContent = note.text || '附件随记';
        const info = document.createElement('p'); info.className = 'history-hint'; info.textContent = `${note.createdAt || ''}${note.files?.length ? ` · ${note.files.length} 个文件引用` : ''}`;
        const actions = document.createElement('div'); actions.className = 'composer-item-actions';
        const restore = button('回填输入', () => restoreNote(note)); restore.dataset.action = 'restore';
        const remove = button('删除', () => deleteNote(note.id)); remove.dataset.action = 'delete';
        actions.append(restore, remove); row.append(text, info, actions); notesList.appendChild(row);
      }
    }
    function saveNote() {
      if (app.hasActiveWrite() || state.isSwitchingProject) return;
      if (hasBlockedAttachments()) { app.showNotice('随记可保存文字和已上传的文件引用，请先移除或完成未上传附件。'); return; }
      const text = el.chatInput.value;
      const files = snapshot().files;
      if (!text.trim() && !files.length) { app.showNotice('请先输入随记内容。'); return; }
      try {
        const key = notesKey(); const notes = readList(key);
        if (notes.some(note => note.text === text && JSON.stringify(note.files?.map(file => file.path) || []) === JSON.stringify(files.map(file => file.path)))) {
          app.showNotice('相同内容已保存在当前项目的本机随记中。'); return;
        }
        const note = { id: uid(), text, files, createdAt: new Date().toLocaleString('zh-CN') };
        if (!storeList(key, [note, ...notes])) return;
        app.showNotice('已保存为本机随记，当前输入仍保留。'); renderNotes();
      } catch (_) { app.showNotice('随记保存失败，当前输入已保留。'); }
    }
    function restoreNote(note, kind = '随记') {
      if (state.isSwitchingProject) return;
      const key = contextKey();
      for (const file of note.files || []) {
        if (typeof file.path === 'string' && file.path && !contextFiles(key).some(item => item.path === file.path)) {
          contextFiles(key).push({ ...file, id: uid(), status: 'ready' });
        }
      }
      persistFiles(key); renderFiles(); appendText(note.text);
      app.showNotice(`已回填到当前 IDE 输入框，${kind}仍保留，由你决定是否发送。`);
    }
    function deleteNote(id) {
      if (!window.confirm('删除这条本机随记？')) return;
      try {
        const key = notesKey();
        if (storeList(key, readList(key).filter(note => note.id !== id))) renderNotes();
      } catch (_) { app.showNotice('随记删除失败，原记录已保留。'); }
    }
    function hasBlockedAttachments() { return contextFiles().some(file => file.status !== 'ready' || !file.path); }

    function quickReplies() {
      return localStorage.getItem(quickKey) === null ? defaultQuick : readList(quickKey).filter(value => typeof value === 'string');
    }
    function cancelQuickEdit() {
      editingQuick = null; byId('composer-quick-text').value = '';
      byId('btn-save-quick').textContent = '添加回复'; byId('btn-cancel-quick').hidden = true;
    }
    function renderQuick() {
      const list = byId('composer-quick-list'); list.textContent = '';
      try {
        for (const phrase of quickReplies()) {
          const row = document.createElement('div'); row.className = 'composer-quick-row';
          const quote = button(phrase, () => appendText(phrase)); quote.classList.add('composer-quick-quote');
          const edit = button('编辑', () => {
            editingQuick = phrase; byId('composer-quick-text').value = phrase;
            byId('btn-save-quick').textContent = '保存修改'; byId('btn-cancel-quick').hidden = false;
            byId('composer-quick-text').focus();
          }); edit.dataset.action = 'edit';
          const remove = button('删除', () => {
            if (!window.confirm('删除这条快捷回复？')) return;
            try { if (storeList(quickKey, quickReplies().filter(value => value !== phrase))) { cancelQuickEdit(); renderQuick(); } }
            catch (_) { app.showNotice('快捷回复读取失败，原记录已保留。'); }
          }); remove.dataset.action = 'delete';
          row.append(quote, edit, remove); list.appendChild(row);
        }
      } catch (_) { list.textContent = '快捷回复读取失败，请保留浏览器数据后重试。'; }
    }
    function saveQuick() {
      const text = byId('composer-quick-text').value.trim();
      if (!text) { app.showNotice('请输入快捷回复。'); return; }
      try {
        const replies = quickReplies();
        if (replies.some(value => value === text && value !== editingQuick)) { app.showNotice('已有相同回复。'); return; }
        const next = editingQuick === null ? [...replies, text] : replies.map(value => value === editingQuick ? text : value);
        if (storeList(quickKey, next)) { cancelQuickEdit(); renderQuick(); }
      } catch (_) { app.showNotice('保存失败，编辑内容已保留。'); }
    }
    function offlineId() {
      return globalThis.crypto?.randomUUID?.() || 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, value => {
        const byte = globalThis.crypto?.getRandomValues?.(new Uint8Array(1))[0] ?? Math.floor(Math.random() * 256);
        return (value === 'x' ? byte & 15 : (byte & 3) | 8).toString(16);
      });
    }
    function saveOfflineTask() {
      if (app.hasActiveWrite() || state.isSwitchingProject) return;
      if (!state.currentProject) { app.showNotice('请先选择项目；离线时会沿用上次已确认项目。'); return; }
      if (hasBlockedAttachments()) { app.showNotice('离线任务只保存文字和已上传文件引用，请先移除未上传附件。'); return; }
      const text = el.chatInput.value; const saved = snapshot();
      if (!text.trim() && !saved.files.length) { app.showNotice('请输入离线任务内容。'); return; }
      const payloadText = [text.trim(), saved.contextText].filter(Boolean).join('\n\n');
      try {
        const records = readList(offlineKey);
        if (records.some(item => !item.taskId && item.project === state.currentProject && item.target === state.currentTarget && item.payloadText === payloadText)) {
          app.showNotice('相同离线任务已保存。'); return;
        }
        const item = { id: offlineId(), project: state.currentProject, projectName: state.currentProjectName,
          target: state.currentTarget, text, payloadText, files: saved.files, createdAt: new Date().toLocaleString('zh-CN') };
        if (storeList(offlineKey, [item, ...records])) { renderOffline(); app.showNotice('已保存离线任务，输入仍保留；联网后请在输入工具中手动同步。'); }
      } catch (_) { app.showNotice('离线任务保存失败，输入已保留。'); }
    }
    function renderOffline() {
      const list = byId('composer-offline-list'); list.textContent = '';
      try {
        const records = readList(offlineKey);
        byId('composer-offline-status').textContent = `${records.filter(item => !item.taskId).length} 条待同步 · 按原项目保存`;
        if (!records.length) list.textContent = '暂无离线任务';
        for (const item of records) {
          const row = document.createElement('article'); row.className = 'task-card'; row.dataset.offlineId = item.id;
          const text = document.createElement('p'); text.className = 'composer-item-text'; text.textContent = item.text || '附件任务';
          const info = document.createElement('p'); info.className = 'history-hint';
          info.textContent = `${item.projectName || item.project} · ${item.target || '未选 IDE'} · ${item.createdAt} · ${item.taskId ? '已同步（本机副本）' : item.error || '待同步'}`;
          const actions = document.createElement('div'); actions.className = 'composer-item-actions';
          const sync = button(item.taskId ? '已同步' : '同步为电脑草稿', () => syncOfflineTask(item.id)); sync.dataset.action = 'sync';
          sync.disabled = Boolean(item.taskId) || app.hasActiveWrite() || state.isSwitchingProject || !navigator.onLine || !state.projectsLoaded;
          const restore = button('回填输入', () => {
            if (app.hasActiveWrite()) return;
            if (state.currentProject !== item.project) { app.showNotice('请先切换到这条任务的原项目，再回填修改。'); return; }
            restoreNote(item, '离线任务');
          }); restore.dataset.action = 'restore'; restore.disabled = app.hasActiveWrite();
          const remove = button('删除本机副本', () => {
            if (app.hasActiveWrite() || !window.confirm('删除本机离线任务副本？已同步的电脑任务会保留。')) return;
            try { if (storeList(offlineKey, readList(offlineKey).filter(record => record.id !== item.id))) renderOffline(); }
            catch (_) { app.showNotice('删除失败，原记录已保留。'); }
          }); remove.dataset.action = 'delete'; remove.disabled = app.hasActiveWrite();
          actions.append(sync, restore, remove); row.append(text, info, actions); list.appendChild(row);
        }
      } catch (_) { list.textContent = '离线任务读取失败，请保留浏览器数据后重试。'; }
    }
    async function syncOfflineTask(id) {
      if (app.hasActiveWrite() || state.isSwitchingProject || !navigator.onLine || !state.projectsLoaded) return;
      let item;
      try { item = readList(offlineKey).find(record => record.id === id); }
      catch (_) { app.showNotice('无法读取离线任务。'); return; }
      if (!item || item.taskId) return;
      if (!window.confirm(`将此任务同步到原项目「${item.projectName || item.project}」的未派发草稿？`)) return;
      // Persist intent before the request: unknown results always reuse the same immutable id/payload.
      try {
        if (!storeList(offlineKey, readList(offlineKey).map(record => record.id === id ? { ...record, attempted: true } : record))) return;
      } catch (_) { app.showNotice('无法保存同步记录，尚未提交。'); return; }
      state.isOfflineImportBusy = true; app.updateInputActionState();
      try {
        const response = await app.apiFetch('/api/mobile/offline-tasks/import', { method: 'POST', body: JSON.stringify({
          project: item.project, text: item.payloadText, preferred_target_ide: item.target, client_request_id: item.id }) });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok || !data.task_id || data.project !== item.project) throw new Error(data.message || '同步结果未确认，重试会沿用原编号');
        if (!storeList(offlineKey, readList(offlineKey).map(record => record.id === id ? { ...record, taskId: data.task_id, error: '' } : record))) {
          app.showNotice('电脑已保存，但本机回执保存失败；再次同步会沿用原编号。'); return;
        }
        app.showNotice('已同步到原项目的未派发草稿，本机副本仍保留。');
        if (state.currentProject === item.project) app.loadTasks();
      } catch (error) {
        try { storeList(offlineKey, readList(offlineKey).map(record => record.id === id ? { ...record, error: error.message || '结果未确认，可手动重试' } : record)); }
        catch (_) { /* Preserve the original durable record. */ }
        app.showNotice('同步未确认，本机任务已保留；可手动重试，同一编号不会重复创建草稿。');
      } finally { state.isOfflineImportBusy = false; app.updateInputActionState(); }
    }
    function updateActionState() {
      saveNoteButton.disabled = app.hasActiveWrite() || state.isSwitchingProject;
      byId('btn-input-tools').disabled = state.isSwitchingProject;
      byId('btn-save-offline-task').disabled = app.hasActiveWrite() || state.isSwitchingProject || !state.currentProject;
      renderOffline();
    }
    function onContextChange() {
      const key = contextKey();
      if (key !== currentContext) { currentContext = key; close(); renderFiles(); renderNotes(); }
    }
    byId('btn-input-tools').addEventListener('click', open);
    byId('btn-close-composer').addEventListener('click', close);
    dialog.addEventListener('click', event => { if (event.target === dialog) close(); });
    dialog.querySelectorAll('[data-composer-tab]').forEach(item => item.addEventListener('click', () => setTab(item.dataset.composerTab)));
    byId('composer-clipboard-search').addEventListener('input', renderClipboard);
    byId('btn-refresh-clipboard').addEventListener('click', loadClipboard);
    for (const [pickId, inputId] of [['btn-pick-files', 'composer-file-input'], ['btn-pick-images', 'composer-image-input']]) {
      const input = byId(inputId);
      byId(pickId).addEventListener('click', () => input.click());
      input.addEventListener('change', () => selectFiles(input));
    }
    saveNoteButton.addEventListener('click', saveNote);
    byId('btn-save-quick').addEventListener('click', saveQuick);
    byId('btn-cancel-quick').addEventListener('click', cancelQuickEdit);
    byId('btn-save-offline-task').addEventListener('click', saveOfflineTask);
    renderQuick();
    return { close, onContextChange, snapshot, clearIfUnchanged, hasBlockedAttachments, updateActionState, saveOfflineTask };
  };
})();
