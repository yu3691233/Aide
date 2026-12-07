/**
 * AideLink Dashboard - Device Pairing Management
 * Built with DOM createElement and event delegation for XSS safety.
 */

let pairingPollTimer = null;

async function loadPairingData() {
  const pendingEl = document.getElementById('pairing-pending-list');
  const pairedEl = document.getElementById('pairing-paired-list');
  const alertEl = document.getElementById('dashboard-pairing-alert');
  const alertTextEl = document.getElementById('dashboard-pairing-alert-text');

  try {
    const res = await fetch('/api/pair/devices');
    if (!res.ok) {
      if (pendingEl) {
        pendingEl.textContent = '加载失败 (HTTP ' + res.status + ')';
        pendingEl.style.color = 'var(--text-muted)';
      }
      return;
    }
    const data = await res.json();
    if (!data.ok) return;

    const pending = Array.isArray(data.pending) ? data.pending : [];
    const paired = Array.isArray(data.paired) ? data.paired : [];

    // Dashboard banner alert
    if (alertEl && alertTextEl) {
      if (pending.length > 0) {
        alertEl.style.display = 'flex';
        alertTextEl.textContent = pending.map(p => (p.device_name || p.device_id || '移动设备') + ' (' + (p.remote_ip || '局域网') + ')').join('、');
      } else {
        alertEl.style.display = 'none';
      }
    }

    // Render pending requests safely
    if (pendingEl) {
      pendingEl.innerHTML = '';
      if (pending.length === 0) {
        const emptyDiv = document.createElement('div');
        emptyDiv.style.cssText = 'color:var(--text-muted);font-size:12px;padding:8px 0;';
        emptyDiv.textContent = '暂无等待批准的配对申请';
        pendingEl.appendChild(emptyDiv);
      } else {
        pending.forEach(req => {
          const item = document.createElement('div');
          item.style.cssText = 'display:flex;align-items:center;justify-content:space-between;padding:10px 12px;background:var(--bg-secondary,#1c1f26);border-radius:6px;margin-bottom:8px;border:1px solid var(--border,#2e3440);';

          const infoDiv = document.createElement('div');
          const titleDiv = document.createElement('div');
          titleDiv.style.cssText = 'font-weight:600;font-size:13px;display:flex;align-items:center;gap:6px;';

          const nameSpan = document.createElement('span');
          nameSpan.textContent = '📱 ' + (req.device_name || '移动设备');
          titleDiv.appendChild(nameSpan);

          const badge = document.createElement('span');
          badge.style.cssText = 'font-size:11px;padding:1px 6px;border-radius:4px;background:rgba(234,179,8,0.2);color:#eab308;';
          badge.textContent = '待批准';
          titleDiv.appendChild(badge);

          const subDiv = document.createElement('div');
          subDiv.style.cssText = 'font-size:12px;color:var(--text-muted);margin-top:2px;';
          const timeStr = req.requested_at ? new Date(req.requested_at * 1000).toLocaleTimeString() : '';
          subDiv.textContent = 'IP: ' + (req.remote_ip || '未知') + ' · 申请编号: ' + (req.request_id || '') + ' · 时间: ' + timeStr;

          infoDiv.appendChild(titleDiv);
          infoDiv.appendChild(subDiv);

          const actionsDiv = document.createElement('div');
          actionsDiv.style.cssText = 'display:flex;gap:6px;';

          const btnApprove = document.createElement('button');
          btnApprove.className = 'btn btn-sm btn-success';
          btnApprove.textContent = '批准连接';
          btnApprove.dataset.action = 'approve';
          btnApprove.dataset.requestId = req.request_id || '';

          const btnReject = document.createElement('button');
          btnReject.className = 'btn btn-sm btn-outline';
          btnReject.textContent = '拒绝';
          btnReject.dataset.action = 'reject';
          btnReject.dataset.requestId = req.request_id || '';

          actionsDiv.appendChild(btnApprove);
          actionsDiv.appendChild(btnReject);

          item.appendChild(infoDiv);
          item.appendChild(actionsDiv);
          pendingEl.appendChild(item);
        });
      }
    }

    // Render paired devices safely
    if (pairedEl) {
      pairedEl.innerHTML = '';
      if (paired.length === 0) {
        const emptyDiv = document.createElement('div');
        emptyDiv.style.cssText = 'color:var(--text-muted);font-size:12px;padding:8px 0;';
        emptyDiv.textContent = '暂无已配对授权设备';
        pairedEl.appendChild(emptyDiv);
      } else {
        paired.forEach(dev => {
          const item = document.createElement('div');
          item.style.cssText = 'display:flex;align-items:center;justify-content:space-between;padding:10px 12px;background:var(--bg-secondary,#1c1f26);border-radius:6px;margin-bottom:8px;border:1px solid var(--border,#2e3440);';

          const infoDiv = document.createElement('div');
          const titleDiv = document.createElement('div');
          titleDiv.style.cssText = 'font-weight:600;font-size:13px;display:flex;align-items:center;gap:6px;';

          const nameSpan = document.createElement('span');
          nameSpan.textContent = '🟢 ' + (dev.device_name || '已配对设备');
          titleDiv.appendChild(nameSpan);

          const badge = document.createElement('span');
          badge.style.cssText = 'font-size:11px;padding:1px 6px;border-radius:4px;background:rgba(34,197,94,0.15);color:#22c55e;';
          badge.textContent = '已授权';
          titleDiv.appendChild(badge);

          const subDiv = document.createElement('div');
          subDiv.style.cssText = 'font-size:12px;color:var(--text-muted);margin-top:2px;';
          const lastSeen = dev.last_seen ? new Date(dev.last_seen * 1000).toLocaleTimeString() : '';
          subDiv.textContent = '设备标识: ' + (dev.principal_id || '') + ' · IP: ' + (dev.remote_ip || '未知') + ' · 最近活跃: ' + lastSeen;

          infoDiv.appendChild(titleDiv);
          infoDiv.appendChild(subDiv);

          const actionsDiv = document.createElement('div');
          const btnRevoke = document.createElement('button');
          btnRevoke.className = 'btn btn-sm btn-outline';
          btnRevoke.style.cssText = 'color:var(--accent-red,#ef4444);border-color:rgba(239,68,68,0.4);';
          btnRevoke.textContent = '撤销授权';
          btnRevoke.dataset.action = 'revoke';
          btnRevoke.dataset.principalId = dev.principal_id || '';

          actionsDiv.appendChild(btnRevoke);

          item.appendChild(infoDiv);
          item.appendChild(actionsDiv);
          pairedEl.appendChild(item);
        });
      }
    }
  } catch (err) {
    console.error('loadPairingData failed', err);
  }
}

async function handleApprove(requestId) {
  if (!requestId) return;
  try {
    const res = await fetch('/api/pair/approve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request_id: requestId }),
    });
    const data = await res.json();
    if (data.ok) {
      if (typeof showToast === 'function') showToast('已批准设备配对', 'success');
      await loadPairingData();
      if (typeof loadDevices === 'function') loadDevices();
    } else {
      if (typeof showToast === 'function') showToast(data.message || '批准失败', 'error');
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast('网络请求异常: ' + err.message, 'error');
  }
}

async function handleReject(requestId) {
  if (!requestId) return;
  try {
    const res = await fetch('/api/pair/reject', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request_id: requestId }),
    });
    const data = await res.json();
    if (data.ok) {
      if (typeof showToast === 'function') showToast('已拒绝配对申请', 'info');
      await loadPairingData();
    } else {
      if (typeof showToast === 'function') showToast(data.message || '操作失败', 'error');
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast('网络请求异常: ' + err.message, 'error');
  }
}

async function handleRevoke(principalId) {
  if (!principalId) return;
  if (!confirm('确定要撤销此设备 (' + principalId + ') 的配对访问授权吗？撤销后该设备的所有活跃长连接将被即刻中断。')) return;
  try {
    const res = await fetch('/api/pair/revoke', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ principal_id: principalId }),
    });
    const data = await res.json();
    if (data.ok) {
      if (typeof showToast === 'function') showToast('已撤销设备配对授权', 'success');
      await loadPairingData();
      if (typeof loadDevices === 'function') loadDevices();
    } else {
      if (typeof showToast === 'function') showToast(data.message || '撤销失败', 'error');
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast('网络请求异常: ' + err.message, 'error');
  }
}

function initPairingDelegation() {
  const pendingEl = document.getElementById('pairing-pending-list');
  if (pendingEl) {
    pendingEl.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-action]');
      if (!btn) return;
      const action = btn.dataset.action;
      const reqId = btn.dataset.requestId;
      if (action === 'approve') handleApprove(reqId);
      else if (action === 'reject') handleReject(reqId);
    });
  }

  const pairedEl = document.getElementById('pairing-paired-list');
  if (pairedEl) {
    pairedEl.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-action="revoke"]');
      if (!btn) return;
      handleRevoke(btn.dataset.principalId);
    });
  }
}

async function loadTrustedExtensions() {
  const textarea = document.getElementById('trusted-extensions-input');
  if (!textarea) return;
  try {
    const res = await fetch('/settings');
    if (!res.ok) return;
    const data = await res.json();
    const ids = data?.settings?.trusted_extension_ids || [];
    textarea.value = Array.isArray(ids) ? ids.join('\n') : '';
  } catch (err) {
    console.error('loadTrustedExtensions failed', err);
  }
}

async function saveTrustedExtensions() {
  const textarea = document.getElementById('trusted-extensions-input');
  if (!textarea) return;
  const lines = textarea.value.split('\n').map(s => s.trim()).filter(Boolean);
  try {
    const res = await fetch('/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trusted_extension_ids: lines }),
    });
    const data = await res.json();
    if (data.ok) {
      if (typeof showToast === 'function') showToast('已保存受信任扩展名单', 'success');
    } else {
      if (typeof showToast === 'function') showToast(data.message || '保存失败', 'error');
    }
  } catch (err) {
    if (typeof showToast === 'function') showToast('保存失败: ' + err.message, 'error');
  }
}

function startPairingPolling() {
  if (pairingPollTimer) clearInterval(pairingPollTimer);
  initPairingDelegation();
  loadPairingData();
  loadTrustedExtensions();
  pairingPollTimer = setInterval(loadPairingData, 8000);
}

document.addEventListener('DOMContentLoaded', () => {
  startPairingPolling();
});
