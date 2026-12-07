/* First-use checklist. Reads status only; task dispatch stays a user action. */
window.openAideLinkSetup = function () {
  if (document.getElementById('setup-checklist-overlay')) return;
  const overlay = document.createElement('div');
  overlay.id = 'setup-checklist-overlay';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.62);z-index:20000;display:flex;align-items:center;justify-content:center;padding:20px';
  overlay.innerHTML = `<section role="dialog" aria-modal="true" aria-labelledby="setup-heading" style="background:var(--panel,#20242b);color:var(--text,#fff);max-width:540px;width:100%;padding:24px;border-radius:12px;max-height:90vh;overflow:auto">
    <h2 id="setup-heading" style="margin:0 0 14px;font-size:20px">首次使用 AideLink</h2>
    <p id="setup-status" aria-live="polite">正在检查项目和 IDE…</p>
    <ol style="padding-left:22px;line-height:1.9">
      <li><span id="setup-project-status">项目：检查中</span> <button class="btn btn-sm btn-outline" data-action="project">添加项目</button></li>
      <li><span id="setup-ide-status">IDE：检查中</span> <button class="btn btn-sm btn-outline" data-action="config">检查设置</button></li>
      <li>在任务管理中创建一条测试任务，选定项目和目标 IDE，手动派发并检查结果。</li>
    </ol>
    <p style="font-size:13px;color:var(--text-secondary)">手机连接为可选步骤：在设置中启用局域网访问并重启，再用手机打开该电脑的连接地址，回到电脑批准配对。未安装 ADB 不影响手机网页和 App 的网络连接。</p>
    <label style="display:flex;gap:8px;font-size:13px"><input id="setup-first-task" type="checkbox">我已手动完成首条任务并检查结果</label>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:18px;flex-wrap:wrap">
      <button class="btn btn-outline" data-action="later">稍后设置</button>
      <button class="btn btn-outline" data-action="refresh">重新检查</button>
      <button class="btn btn-primary" data-action="done" disabled>完成设置</button>
    </div>
    <p style="font-size:12px;color:var(--text-muted);margin-bottom:0">可随时从顶部“首次使用”重新打开。</p>
  </section>`;
  document.body.appendChild(overlay);
  let ready = false;
  const done = overlay.querySelector('[data-action="done"]');
  const firstTask = overlay.querySelector('#setup-first-task');
  const sync = () => { done.disabled = !ready || !firstTask.checked; };
  const dismiss = () => { localStorage.setItem('aidelink_setup_dismissed', '1'); overlay.remove(); };
  const check = async () => {
    ready = false;
    sync();
    const status = overlay.querySelector('#setup-status');
    status.textContent = '正在检查项目和 IDE…';
    try {
      const get = async url => {
        const response = await fetch(url, {signal: AbortSignal.timeout(10000)});
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      };
      const [projects, ides] = await Promise.all([get('/api/projects'), get('/api/desktop-ides')]);
      if (!overlay.isConnected) return;
      const projectCount = (projects.projects || []).length;
      const ideCount = (ides.ides || []).filter(ide => ide.enabled !== false).length;
      overlay.querySelector('#setup-project-status').textContent = projectCount ? `已配置 ${projectCount} 个项目` : '尚未添加项目';
      overlay.querySelector('#setup-ide-status').textContent = ideCount ? `已发现 ${ideCount} 个可用 IDE` : '尚无可用 IDE，请检查设置';
      ready = projectCount > 0 && ideCount > 0;
      status.textContent = ready ? '项目和 IDE 已就绪，请手动验证首条任务。' : '请完成下面的项目和 IDE 设置。';
      sync();
    } catch (error) {
      status.textContent = '检查未完成：' + error.message + '。请确认服务正常后重试。';
    }
  };
  firstTask.onchange = sync;
  overlay.querySelector('[data-action="later"]').onclick = dismiss;
  overlay.querySelector('[data-action="refresh"]').onclick = check;
  overlay.querySelector('[data-action="done"]').onclick = () => {
    if (!ready || !firstTask.checked) return;
    localStorage.setItem('aidelink_setup_wizard_done', '1');
    overlay.remove();
  };
  overlay.querySelector('[data-action="project"]').onclick = () => {
    dismiss();
    switchPage('tasks');
    openAddProjectFromMap();
  };
  overlay.querySelector('[data-action="config"]').onclick = () => { dismiss(); switchPage('config'); };
  check();
  overlay.querySelector('[data-action="later"]').focus();
};
