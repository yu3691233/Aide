/* IDE operations reuse bridge adapters. No action runs merely by opening a panel. */
(() => {
  'use strict';
  window.createMobileTools = app => {
    const { state, apiFetch } = app;
    const ids = ['tools-capabilities', 'tools-result', 'tools-sessions', 'tools-session-list',
      'tools-crop-editor', 'tools-crop-status', 'tools-crop-preview', 'tools-crop-image', 'tools-crop-region',
      'btn-tools-focus', 'btn-tools-maximize', 'btn-tools-stop', 'btn-tools-project', 'btn-tools-history',
      'btn-tools-crop', 'btn-tools-crop-save', 'btn-tools-crop-reset', 'btn-tools-crop-reload',
      'tools-screen-status', 'btn-tools-screen-refresh', 'btn-tools-wake', 'btn-tools-screen-off',
      'btn-tools-oc', 'tools-oc-panel', 'tools-oc-status', 'tools-oc-title', 'btn-tools-oc-create',
      'btn-tools-oc-refresh', 'tools-oc-list', 'tools-oc-detail-title', 'tools-oc-messages'];
    const dom = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
    const sides = ['left', 'right', 'top', 'bottom'];
    const fields = Object.fromEntries(sides.map(side => [side, document.getElementById(`tools-crop-${side}`)]));
    let epoch = 0, context = null, capabilities = null, crop = null, imageUrl = null;
    let sessionsLoading = false, cropLoading = false;
    let screenSupported = false, screenLoading = false, ocLoading = false, ocToken = 0;
    const controllers = new Set();
    const same = snap => snap && state.isIdeToolsOpen && snap.epoch === epoch &&
      snap.target === state.currentTarget && snap.project === state.currentProject;
    const snapshot = () => ({ epoch, target: state.currentTarget, project: state.currentProject });
    const result = message => { dom['tools-result'].textContent = message; };
    const canWrite = () => !app.hasActiveWrite() && !state.isSwitchingProject &&
      state.idesLoaded && state.projectsLoaded && navigator.onLine && same(context);
    const running = () => state.desktopIdes.find(ide => ide.key === state.currentTarget)?.running;

    async function request(url, options = {}, raw = false) {
      const controller = new AbortController(); controllers.add(controller);
      // Reads may be cancelled when a panel closes. Once submitted, a write keeps
      // its lock until the response/timeout; cancellation cannot undo PC actions.
      const timer = setTimeout(() => controller.abort(), 30000);
      try {
        const response = await apiFetch(url, { ...options, signal: controller.signal });
        if (raw) {
          if (!response.ok) throw new Error(`预览读取失败（${response.status}）`);
          return { source: response.headers.get('X-Capture-Source'), blob: await response.blob() };
        }
        const data = await response.json();
        if (!response.ok || data.ok === false || data.success === false)
          throw new Error(data.error || data.message || data.reason || `请求失败（${response.status}）`);
        return data;
      } finally { clearTimeout(timer); controllers.delete(controller); }
    }
    function discardImage() {
      dom['tools-crop-image'].removeAttribute('src');
      dom['tools-crop-preview'].hidden = true;
      if (imageUrl) URL.revokeObjectURL(imageUrl);
      imageUrl = null;
    }
    function close() {
      epoch++; context = null; capabilities = null; crop = null;
      if (!state.isIdeOperationBusy) controllers.forEach(controller => controller.abort());
      sessionsLoading = false; cropLoading = false;
      screenSupported = false; screenLoading = false; ocLoading = false; ocToken++;
      dom['tools-oc-panel'].hidden = true; dom['tools-oc-list'].replaceChildren();
      dom['tools-oc-messages'].replaceChildren(); dom['tools-oc-detail-title'].hidden = true;
      dom['tools-oc-title'].value = '';
      dom['tools-sessions'].hidden = true; dom['tools-crop-editor'].hidden = true;
      dom['tools-session-list'].replaceChildren(); discardImage();
    }
    function render() {
      if (context && !same(context)) { app.closeIdeTools(); return; }
      const enabled = canWrite();
      const reading = cropLoading || sessionsLoading || ocLoading;
      for (const name of ['focus', 'maximize', 'stop', 'crop']) dom[`btn-tools-${name}`].disabled = !enabled || !running() || (name === 'crop' && reading);
      document.getElementById('btn-tools-launch').disabled = !enabled;
      dom['btn-tools-project'].disabled = !enabled || !state.currentProject || !capabilities?.includes('open_project');
      dom['btn-tools-history'].disabled = !enabled || reading || !capabilities?.includes('history');
      dom['btn-tools-crop-reload'].disabled = !enabled || cropLoading;
      dom['btn-tools-crop-reset'].disabled = !enabled || !crop;
      dom['btn-tools-crop-save'].disabled = !enabled || !crop || !validMargins();
      dom['tools-session-list'].querySelectorAll('button').forEach(button => { button.disabled = !enabled; });
      dom['btn-tools-screen-refresh'].disabled = !enabled || screenLoading;
      dom['btn-tools-wake'].disabled = !enabled || !screenSupported || screenLoading;
      dom['btn-tools-screen-off'].disabled = !enabled || !screenSupported || screenLoading;
      for (const name of ['oc', 'oc-refresh', 'oc-create']) dom[`btn-tools-${name}`].disabled = !enabled || !state.currentProject || reading;
      dom['tools-oc-list'].querySelectorAll('button').forEach(button => { button.disabled = !enabled || ocLoading; });
    }
    async function open() {
      close(); context = snapshot(); const snap = context;
      result(''); dom['tools-capabilities'].textContent = '正在读取 IDE 支持的功能…'; render();
      loadScreen(snap);
      if (!snap.target) {
        capabilities = []; dom['tools-capabilities'].textContent = '请选择 IDE 后使用项目和历史功能'; render(); return;
      }
      try {
        const data = await request(`/api/ide-profiles/${encodeURIComponent(snap.target)}`);
        if (!same(snap)) return;
        capabilities = Array.isArray(data.profile?.capabilities) ? data.profile.capabilities : [];
        const missing = [];
        if (!capabilities.includes('open_project')) missing.push('打开项目');
        if (!capabilities.includes('history')) missing.push('历史会话');
        dom['tools-capabilities'].textContent = missing.length ? `当前 IDE 暂不支持：${missing.join('、')}` : '支持打开项目和历史会话';
      } catch (error) {
        if (same(snap)) dom['tools-capabilities'].textContent = `能力读取失败：${error.message}；可关闭后重新打开`;
      } finally { if (same(snap)) render(); }
    }
    async function write(snap, operation) {
      if (!same(snap) || !canWrite()) return;
      state.isIdeOperationBusy = true; app.updateInputActionState(); render(); result('正在处理…');
      try {
        const message = await operation();
        if (same(snap)) result(message);
      } catch (error) {
        if (same(snap)) result(`操作未确认：${error.name === 'AbortError' ? '连接超时，请检查电脑状态后再决定是否重试' : error.message}`);
      } finally {
        state.isIdeOperationBusy = false; app.updateInputActionState(); render();
      }
    }
    const post = (url, body) => request(url, { method: 'POST', body: JSON.stringify(body) });
    async function loadScreen(snap = context) {
      if (!same(snap) || screenLoading) return;
      screenLoading = true; screenSupported = false; render();
      dom['tools-screen-status'].textContent = '正在读取电脑屏幕状态…';
      try {
        const data = await request('/screen/status');
        if (!same(snap)) return;
        screenSupported = data.supported === true && !data.error;
        dom['tools-screen-status'].textContent = !screenSupported ? '当前电脑不支持屏幕控制'
          : `${data.locked ? '电脑已锁屏' : '电脑未锁屏'}（无法判断显示器亮灭）`;
      } catch (error) { if (same(snap)) dom['tools-screen-status'].textContent = `屏幕状态读取失败：${error.message}`; }
      finally { if (same(snap)) { screenLoading = false; render(); } }
    }
    dom['btn-tools-screen-refresh'].addEventListener('click', () => { if (canWrite()) loadScreen(); });
    dom['btn-tools-wake'].addEventListener('click', () => {
      if (!screenSupported) return;
      const snap = snapshot();
      write(snap, async () => {
        const data = await post('/screen/wake', {});
        await loadScreen(snap);
        return data.locked_after === true ? '已请求唤醒；电脑仍锁屏，请在电脑端解锁' : '已请求唤醒电脑屏幕';
      });
    });
    dom['btn-tools-screen-off'].addEventListener('click', () => {
      if (!screenSupported || !canWrite()) return;
      const snap = snapshot();
      if (!confirm('关闭电脑显示器？电脑和正在运行的任务会继续运行。')) return;
      write(snap, async () => { await post('/screen/off', {}); return '已发送关闭显示器指令，电脑继续运行'; });
    });
    function showOcMessage(text) { dom['tools-oc-status'].textContent = text; }
    async function loadOcSession(session, snap = context) {
      if (!same(snap) || !canWrite() || ocLoading) return;
      const token = ++ocToken; ocLoading = true; render(); showOcMessage('正在读取会话文本记录…');
      dom['tools-oc-detail-title'].hidden = true; dom['tools-oc-messages'].replaceChildren();
      try {
        const data = await request(`/api/mobile/opencode/sessions/${encodeURIComponent(session.id)}?project=${encodeURIComponent(snap.project)}`);
        if (!same(snap) || token !== ocToken) return;
        dom['tools-oc-detail-title'].textContent = data.session?.title || '会话记录';
        dom['tools-oc-detail-title'].hidden = false;
        for (const message of Array.isArray(data.messages) ? data.messages : []) {
          const item = document.createElement('div'); item.className = 'message-item';
          const label = document.createElement('strong'); label.textContent = `${message.role === 'assistant' ? 'OpenCode 回复' : message.role === 'user' ? '用户' : '会话记录'}\n`;
          item.append(label, document.createTextNode(String(message.text || ''))); dom['tools-oc-messages'].append(item);
        }
        showOcMessage(dom['tools-oc-messages'].childElementCount ? '最近 30 条文本消息；未展示工具输出或文件变更' : '暂无文本消息；未发送任何指令');
      } catch (error) { if (same(snap) && token === ocToken) showOcMessage(`会话读取失败：${error.message}`); }
      finally { if (same(snap) && token === ocToken) { ocLoading = false; render(); } }
    }
    function renderOcSessions(sessions, snap) {
      dom['tools-oc-list'].replaceChildren();
      for (const session of sessions) {
        const button = document.createElement('button'); button.type = 'button'; button.className = 'tools-oc-session btn-action-secondary';
        button.textContent = session.title || '未命名会话'; button.addEventListener('click', () => loadOcSession(session, snap));
        dom['tools-oc-list'].append(button);
      }
    }
    async function loadOc() {
      if (!canWrite() || !state.currentProject || ocLoading) return;
      const snap = snapshot(), token = ++ocToken; ocLoading = true;
      dom['tools-oc-panel'].hidden = false; render(); showOcMessage('正在读取当前项目会话…');
      dom['tools-sessions'].hidden = true; dom['tools-crop-editor'].hidden = true;
      dom['tools-oc-detail-title'].hidden = true; dom['tools-oc-messages'].replaceChildren();
      try {
        const data = await request(`/api/mobile/opencode/sessions?project=${encodeURIComponent(snap.project)}`);
        if (!same(snap) || token !== ocToken) return;
        renderOcSessions(Array.isArray(data.sessions) ? data.sessions : [], snap);
        showOcMessage(`${data.sessions?.length || 0} 条当前项目会话（最多 100 条），点击查看`);
      } catch (error) { if (same(snap) && token === ocToken) showOcMessage(`会话列表读取失败：${error.message}`); }
      finally { if (same(snap) && token === ocToken) { ocLoading = false; render(); } }
    }
    dom['btn-tools-oc'].addEventListener('click', loadOc);
    dom['btn-tools-oc-refresh'].addEventListener('click', loadOc);
    dom['btn-tools-oc-create'].addEventListener('click', () => {
      if (!canWrite() || ocLoading || !state.currentProject) return;
      const snap = snapshot(), title = dom['tools-oc-title'].value.trim() || '新会话';
      write(snap, async () => {
        const data = await post('/api/mobile/opencode/sessions', { project: snap.project, title });
        if (same(snap)) {
          renderOcSessions([data.session], snap); dom['tools-oc-messages'].replaceChildren();
          dom['tools-oc-detail-title'].hidden = true; showOcMessage('空会话已创建，点击查看；当前输入未发送');
        }
        return 'OpenCode 空会话已创建，未发送指令';
      });
    });
    for (const name of ['focus', 'maximize']) dom[`btn-tools-${name}`].addEventListener('click', () => {
      const snap = snapshot();
      write(snap, async () => {
        await post(`/window/${name}`, { target: snap.target });
        return name === 'focus' ? '已聚焦目标窗口' : '已请求最大化目标窗口';
      });
    });
    dom['btn-tools-stop'].addEventListener('click', () => {
      if (!canWrite()) return;
      const snap = snapshot();
      const name = state.desktopIdes.find(ide => ide.key === snap.target)?.name || snap.target;
      if (!confirm(`关闭 ${name} 的运行实例？此操作会结束该 IDE 的进程，未保存的内容可能丢失。`)) return;
      write(snap, async () => {
        const data = await post('/api/stop-ide', { key: snap.target });
        await app.loadDesktopIdes(); return data.message || '已请求关闭 IDE，请核对运行状态';
      });
    });
    dom['btn-tools-project'].addEventListener('click', () => {
      if (!capabilities?.includes('open_project')) return;
      const snap = snapshot();
      write(snap, async () => {
        const data = await post(`/ide/${encodeURIComponent(snap.target)}/open-project`, { path: snap.project });
        return data.message || '已请求电脑端 IDE 打开当前项目';
      });
    });
    dom['btn-tools-history'].addEventListener('click', async () => {
      if (!canWrite() || sessionsLoading || !capabilities?.includes('history')) return;
      const snap = snapshot(); sessionsLoading = true; render(); result('正在读取历史会话…');
      dom['tools-sessions'].hidden = false; dom['tools-crop-editor'].hidden = true;
      dom['tools-oc-panel'].hidden = true;
      try {
        const data = await request(`/ide/${encodeURIComponent(snap.target)}/sessions?limit=30`);
        if (!same(snap)) return;
        dom['tools-session-list'].replaceChildren();
        for (const session of Array.isArray(data.sessions) ? data.sessions : []) {
          const button = document.createElement('button'); button.type = 'button'; button.className = 'tools-session btn-action-secondary';
          button.textContent = `${session.title || '未命名会话'}${session.updated_at ? ` · ${session.updated_at}` : ''}`;
          button.addEventListener('click', () => write(snap, async () => {
            const data = await post(`/ide/${encodeURIComponent(snap.target)}/sessions/${encodeURIComponent(session.id)}/open`, {});
            return data.message || '已请求电脑打开历史会话';
          }));
          dom['tools-session-list'].append(button);
        }
        result(dom['tools-session-list'].childElementCount ? '点击会话，在电脑端打开' : '暂无历史会话');
      } catch (error) { if (same(snap)) result(`历史会话读取失败：${error.message}`); }
      finally { if (same(snap)) { sessionsLoading = false; render(); } }
    });

    async function identity(target) {
      const [info, data] = await Promise.all([
        request(`/screenshot/window-info?target=${encodeURIComponent(target)}`), request('/screenshot/monitors'),
      ]);
      const win = info.window;
      if (!win || ![win.left, win.top, win.right, win.bottom].every(Number.isFinite)) throw new Error('未能确认目标窗口');
      const x = Math.floor((win.left + win.right) / 2), y = Math.floor((win.top + win.bottom) / 2);
      const monitor = data.monitors?.find(mon => mon.left <= x && x < mon.right && mon.top <= y && y < mon.bottom);
      if (!monitor) throw new Error('未能确认目标显示器');
      return { monitor: Object.fromEntries(['name', 'left', 'top', 'right', 'bottom'].map(key => [key, monitor[key]])),
        width: win.right - win.left, height: win.bottom - win.top };
    }
    const unchanged = (a, b) => JSON.stringify(a) === JSON.stringify(b);
    function margins() { return Object.fromEntries(sides.map(side => [side, Number(fields[side].value)])); }
    function validMargins() {
      if (!crop) return false;
      const m = margins();
      return sides.every(side => fields[side].value !== '' && Number.isInteger(m[side]) && m[side] >= 0) &&
        m.left + m.right < crop.width - 10 && m.top + m.bottom < crop.height - 10;
    }
    function preview() {
      if (validMargins()) {
        const m = margins(), region = dom['tools-crop-region'];
        for (const side of sides) region.style[side] = `${100 * m[side] / (side === 'left' || side === 'right' ? crop.width : crop.height)}%`;
        region.hidden = false;
      } else dom['tools-crop-region'].hidden = true;
      render();
    }
    async function loadCrop() {
      if (!canWrite() || cropLoading) return;
      const snap = snapshot(); cropLoading = true; crop = null; discardImage(); render();
      dom['tools-crop-editor'].hidden = false; dom['tools-sessions'].hidden = true;
      dom['tools-oc-panel'].hidden = true;
      dom['tools-crop-status'].textContent = '正在读取显示器和未裁剪预览…';
      try {
        const original = await identity(snap.target);
        if (!same(snap)) return;
        const config = await request(`/screenshot/crop-config?target=${encodeURIComponent(snap.target)}`);
        if (!same(snap)) return;
        if (config.monitor !== original.monitor.name) throw new Error('目标显示器已变化，请重新读取');
        const response = await request(`/screenshot/full?target=${encodeURIComponent(snap.target)}`, {}, true);
        if (response.source !== 'window') throw new Error('目标窗口无法捕获，请在电脑恢复窗口后重新读取');
        if (!same(snap)) return;
        imageUrl = URL.createObjectURL(response.blob);
        const image = dom['tools-crop-image']; image.src = imageUrl;
        await image.decode(); if (!same(snap)) return;
        const fresh = await identity(snap.target); if (!same(snap)) return;
        if (!unchanged(original, fresh)) throw new Error('窗口尺寸或显示器已变化，请重新读取');
        const cfg = config.config || {};
        // Both API config and full preview use the phone-scaled window dimensions.
        const width = image.naturalWidth, height = image.naturalHeight;
        if ((cfg.calib_width && cfg.calib_width !== width) || (cfg.calib_height && cfg.calib_height !== height))
          throw new Error('预览尺寸与裁剪配置不一致，请重新读取');
        crop = { identity: original, width, height };
        for (const side of sides) fields[side].value = Math.max(0, Math.trunc(Number(cfg[side]) || 0));
        dom['tools-crop-preview'].hidden = false;
        dom['tools-crop-status'].textContent = `显示器：${original.monitor.name} · 预览 ${width} × ${height}`;
        preview();
      } catch (error) {
        if (same(snap)) { crop = null; discardImage(); dom['tools-crop-status'].textContent = `读取失败：${error.message}`; }
      } finally { if (same(snap)) { cropLoading = false; render(); } }
    }
    dom['btn-tools-crop'].addEventListener('click', loadCrop);
    dom['btn-tools-crop-reload'].addEventListener('click', loadCrop);
    dom['btn-tools-crop-reset'].addEventListener('click', () => {
      if (!canWrite() || !crop) return;
      sides.forEach(side => { fields[side].value = 0; }); preview();
    });
    sides.forEach(side => fields[side].addEventListener('input', preview));
    dom['btn-tools-crop-save'].addEventListener('click', () => {
      if (!validMargins()) return;
      const snap = snapshot(), savedCrop = crop, savedMargins = margins();
      write(snap, async () => {
        const fresh = await identity(snap.target);
        if (!same(snap)) return '';
        if (!unchanged(fresh, savedCrop.identity)) {
          crop = null; throw new Error('窗口尺寸或显示器已变化，未保存旧裁剪；请重新读取');
        }
        try {
          await post('/screenshot/crop-config', { target: snap.target, monitor: fresh.monitor.name,
            expected_monitor: savedCrop.identity.monitor, ...savedMargins,
            calib_width: savedCrop.width, calib_height: savedCrop.height });
        } catch (error) {
          // Preserve edits on failure, but require a fresh identity/config snapshot.
          if (same(snap)) crop = null;
          throw error;
        }
        if (same(snap)) dom['tools-crop-status'].textContent = '裁剪已保存，关闭面板后恢复监控';
        // Normal monitor polling is still paused while this panel is open.
        return '裁剪已保存';
      });
    });
    return { open, close, render };
  };
})();
