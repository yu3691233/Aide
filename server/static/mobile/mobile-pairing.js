/* Pairing never retries a business write. Credentials stay in an HttpOnly cookie. */
(() => {
  'use strict';
  const key = 'aidelink_pair_request:' + location.origin;
  const dialog = document.getElementById('mobile-pairing-dialog');
  const message = document.getElementById('mobile-pairing-message');
  const submit = document.getElementById('btn-request-pairing');
  const nameInput = document.getElementById('pairing-device-name');
  const reopen = document.getElementById('btn-mobile-pairing');
  if (!dialog || !message || !submit) return;
  document.getElementById('mobile-pairing-origin').textContent = location.origin;
  let pending = null;
  let timer = null;
  let busy = false;
  let dismissed = false;
  let needsApproval = false;
  try { pending = JSON.parse(localStorage.getItem(key) || 'null'); } catch (_) { /* memory-only */ }
  if (!pending || typeof pending.client_secret !== 'string' || !/^[a-f0-9]{64}$/.test(pending.client_secret)) pending = null;

  function save() {
    try {
      if (pending) localStorage.setItem(key, JSON.stringify(pending));
      else localStorage.removeItem(key);
    } catch (_) { /* This tab can still finish pairing without persistent storage. */ }
  }
  function stop() { clearTimeout(timer); timer = null; }
  function freshSecret() {
    const bytes = new Uint8Array(32);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
  }
  function schedule() {
    stop();
    if (!document.hidden && !dismissed && needsApproval && pending?.request_id) timer = setTimeout(poll, 3500);
  }
  async function poll() {
    if (busy || dismissed || document.hidden || !pending) return;
    busy = true;
    submit.disabled = true;
    stop();
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch('/api/pair', {
        method: 'POST', credentials: 'same-origin', signal: controller.signal,
        headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
        body: JSON.stringify({client_secret: pending.client_secret, request_id: pending.request_id || '',
          device_name: (nameInput.value.trim() || '手机浏览器').slice(0, 64)}),
      });
      const result = await response.json();
      if (response.ok && result.status === 'paired') {
        // Verify that this browser accepted the cookie before declaring success.
        const verified = await fetch('/api/projects', {credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
        if (!verified.ok) throw new Error('浏览器未保存配对 Cookie，请允许本站 Cookie 后重新申请');
        pending = null;
        save();
        needsApproval = false;
        dialog.hidden = true;
        reopen.textContent = '检查手机配对';
        window.dispatchEvent(new Event('aidelink:paired'));
      } else if (response.status === 202 && result.request_id) {
        pending.request_id = result.request_id;
        save();
        message.textContent = '申请编号：' + result.request_id + '。请在这台电脑的管理面板中批准设备配对，本页会自动检查结果。';
        submit.textContent = '检查批准结果';
        schedule();
      } else if (response.status === 403 || response.status === 404) {
        pending = null;
        save();
        message.textContent = result.message || '配对申请已失效或被拒绝，请重新申请。';
        submit.textContent = '重新申请配对';
      } else {
        throw new Error(result.message || '配对请求失败 (HTTP ' + response.status + ')');
      }
    } catch (error) {
      message.textContent = error.name === 'AbortError' ? '连接超时，输入和离线任务仍保留。可以点击重试。' : error.message;
      submit.textContent = '重试连接';
      // Pending claims may resume on a user click or when this tab becomes visible.
    } finally {
      clearTimeout(timeout);
      busy = false;
      submit.disabled = false;
    }
  }
  function open() {
    dismissed = false;
    dialog.hidden = false;
    message.textContent = pending?.request_id ? '正在检查之前提交的配对申请…' : '点击申请后，请在这台电脑的管理面板中批准。配对不会发送任务。';
    if (pending?.request_id && needsApproval) poll();
    else submit.focus();
  }
  function requireApproval() {
    needsApproval = true;
    reopen.textContent = '连接需要电脑批准';
    if (dialog.hidden && !dismissed) open();
  }
  submit.onclick = () => {
    needsApproval = true;
    if (!pending) {
      try { pending = {client_secret: freshSecret(), request_id: ''}; save(); }
      catch (_) { message.textContent = '当前浏览器不支持安全配对，请使用支持 crypto.getRandomValues 的浏览器。'; return; }
    }
    poll();
  };
  document.getElementById('btn-pairing-later').onclick = () => { dismissed = true; dialog.hidden = true; stop(); };
  reopen.onclick = open;
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); else schedule(); });
  window.AideLinkPairing = {requireApproval, open};
})();
