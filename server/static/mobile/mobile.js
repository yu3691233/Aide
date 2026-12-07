/**
 * AideLink Mobile PWA - Android Single-Workspace Layout
 * Upper: Screen Monitor | Lower: Tasks Information & Actions
 */
(() => {
  'use strict';

  // --- Global Application State ---
  const state = {
    currentProject: '',
    currentProjectName: '',
    projects: [],
    desktopIdes: [],
    currentTarget: '', // Strictly an IDE key (no default 'aide')
    tasksTab: 'draft', // 'draft' | 'running' | 'done' | 'inspiration'
    tasks: [],
    tasksProject: null,
    workspaceView: 'tasks',
    taskSearch: '',
    taskIdeFilter: 'all',
    history: [],
    historyLoaded: false,
    historyError: '',
    historyRequestToken: 0,
    detailRequestToken: 0,
    activeTask: null,
    isIdeToolsOpen: false,
    isComposerOpen: false,
    activeTaskId: null,
    isOnline: true,
    requiresPairing: false,
    lastTasksError: null,
    projectRaceToken: 0,
    projectsRequestToken: 0,
    projectSwitchToken: 0,
    isSwitchingProject: false,
    projectsLoaded: false,
    idesLoaded: false,
    idesRequestToken: 0,
    targetSelectionToken: 0,
    taskRequestToken: 0,
    isSending: false,
    isCreatingTask: false,
    isInputWriteBusy: false,
    isLaunchingIde: false,
    isIdeOperationBusy: false,
    isBatchWriteBusy: false,
    isOfflineImportBusy: false,
    isBatchMode: false,
    isBatchDialogOpen: false,
    selectedTaskIds: new Set(),
    dispatchingTaskIds: new Set(),
    activeTaskWriteIds: new Set(),
    isFetchingScreenshot: false,
    screenshotRequestToken: 0,
    screenshotRefreshPending: false,
    screenshotObjectUrl: null,
    screenshotController: null,
    screenshotTimer: null,
    screenshotIdleTimer: null,
    screenshotLastInteractionAt: Date.now(),
    screenshotPaused: false,
    screenshotPollingStarted: false,
    taskPollTimer: null,
    screenshotRateLimitUntil: 0,
    isSettingsOpen: false,
    isDetailOpen: false,
    isLightboxOpen: false,
    isMonitorExpanded: false,
  };

  // --- DOM Elements Cache ---
  const el = {};
  let composer = null;
  let ideTools = null;
  let batch = null;
  const preferenceDefaults = { interval: 5000, idle: 120000, font: 16, expanded: false };
  let preferences = { ...preferenceDefaults };
  function initMobilePreferences() {
    try {
      const saved = JSON.parse(localStorage.getItem('aidelink_mobile_preferences') || '{}');
      for (const [key, allowed] of Object.entries({ interval: [0, 3000, 5000, 10000, 30000], idle: [30000, 120000, 300000], font: [16, 18, 20], expanded: [true, false] })) {
        if (allowed.includes(saved?.[key])) preferences[key] = saved[key];
      }
    } catch (_) { showNotice('手机设置读取失败，本次使用默认值。'); }
    state.isMonitorExpanded = preferences.expanded;
    updateMonitorSizeLabel();
    const fields = { interval: 'pref-screenshot-interval', idle: 'pref-screenshot-idle', font: 'pref-input-font', expanded: 'pref-monitor-expanded' };
    const apply = () => {
      for (const [key, id] of Object.entries(fields)) {
        const input = document.getElementById(id);
        if (key === 'expanded') input.checked = preferences[key]; else input.value = String(preferences[key]);
      }
      document.documentElement.style.setProperty('--mobile-input-font', `${preferences.font}px`);
      resizeChatInput(); syncVisualViewport(); updateScreenshotPauseState();
    };
    const save = next => {
      try { localStorage.setItem('aidelink_mobile_preferences', JSON.stringify(next)); }
      catch (_) { showNotice('手机设置未能保存，请重试。'); apply(); return; }
      preferences = next; apply();
    };
    for (const [key, id] of Object.entries(fields)) {
      document.getElementById(id).addEventListener('change', event => {
        save({ ...preferences, [key]: key === 'expanded' ? event.target.checked : Number(event.target.value) });
      });
    }
    document.getElementById('btn-reset-mobile-preferences').addEventListener('click', () => {
      if (window.confirm('恢复本机手机显示与省流量设置？草稿、离线任务和快捷回复会保留。')) save({ ...preferenceDefaults });
    });
    apply();
  }

  function initElements() {
    ['workspace-view', 'task-count', 'task-tabs-toolbar', 'task-filters', 'task-search', 'task-ide-filter',
      'history-panel', 'history-list', 'btn-refresh-history', 'mobile-notice', 'mobile-notice-text',
      'btn-dismiss-notice', 'btn-ide-tools', 'ide-tools-dialog', 'btn-close-ide-tools', 'ide-tools-status',
      'btn-tools-launch', 'btn-tools-refresh', 'task-edit-section', 'task-edit-text', 'btn-task-edit',
      'btn-task-save-edit', 'btn-task-delete', 'task-dispatch-target', 'task-dispatch-label',
      'task-thread-list', 'btn-refresh-task-detail', 'task-detail-error', 'task-feedback-hint'].forEach((id) => {
      el[id.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = document.getElementById(id);
    });
    el.app = document.getElementById('app');
    el.mainContent = document.getElementById('main-content');
    el.topBar = document.getElementById('top-bar');
    el.ideSelect = document.getElementById('ide-select');
    el.btnLaunchIde = document.getElementById('btn-launch-ide');
    el.btnProjectBadge = document.getElementById('btn-project-badge');
    el.currentProjectName = document.getElementById('current-project-name');
    el.connectionStatusDot = document.getElementById('connection-status-dot');
    el.btnOpenSettings = document.getElementById('btn-open-settings');

    // Monitor section
    el.panelScreenshot = document.getElementById('panel-screenshot');
    el.screenshotTimestamp = document.getElementById('screenshot-timestamp');
    el.btnRefreshScreenshot = document.getElementById('btn-refresh-screenshot');
    el.btnEnlargeScreenshot = document.getElementById('btn-enlarge-screenshot');
    el.btnMonitorSize = document.getElementById('btn-monitor-size');
    el.screenshotViewport = document.getElementById('screenshot-viewport');
    el.screenshotImg = document.getElementById('screenshot-img');
    el.screenshotPlaceholder = document.getElementById('screenshot-placeholder');
    el.screenshotPlaceholderText = document.getElementById('screenshot-placeholder-text');
    el.screenshotLoading = document.getElementById('screenshot-loading');
    el.screenshotPauseNotice = document.getElementById('screenshot-pause-notice');
    el.screenshotErrorBanner = document.getElementById('screenshot-error-banner');
    el.screenshotErrorText = document.getElementById('screenshot-error-text');

    // Tasks section
    el.panelTasks = document.getElementById('panel-tasks');
    el.taskTabButtons = document.querySelectorAll('.task-tab-btn');
    el.btnRefreshTasks = document.getElementById('btn-refresh-tasks');
    el.tasksList = document.getElementById('tasks-list');

    // Chat input bar
    el.chatInputBar = document.getElementById('chat-input-bar');
    el.chatInput = document.getElementById('chat-input');
    el.btnSendTask = document.getElementById('btn-send-task');
    el.btnSend = document.getElementById('btn-send');

    // Settings dialog
    el.settingsDialog = document.getElementById('settings-dialog');
    el.btnCloseSettings = document.getElementById('btn-close-settings');
    el.projectList = document.getElementById('project-list');
    el.settingsBridgeOrigin = document.getElementById('settings-bridge-origin');
    el.settingsNetworkState = document.getElementById('settings-network-state');
    el.settingsSwState = document.getElementById('settings-sw-state');
    el.btnRecheckConnection = document.getElementById('btn-recheck-connection');
    el.linkDesktopDashboard = document.getElementById('link-desktop-dashboard');

    // Task detail dialog
    el.taskDetailDialog = document.getElementById('task-detail-dialog');
    el.taskDetailTitle = document.getElementById('task-detail-title');
    el.btnCloseTaskDetail = document.getElementById('btn-close-task-detail');
    el.taskDetailStatus = document.getElementById('task-detail-status');
    el.taskDetailIde = document.getElementById('task-detail-ide');
    el.taskDetailTime = document.getElementById('task-detail-time');
    el.taskDetailText = document.getElementById('task-detail-text');
    el.taskFeedbacksSection = document.getElementById('task-feedbacks-section');
    el.taskFeedbacksList = document.getElementById('task-feedbacks-list');
    el.taskFeedbackInput = document.getElementById('task-feedback-input');
    el.btnSubmitTaskFeedback = document.getElementById('btn-submit-task-feedback');
    el.btnModalDispatch = document.getElementById('btn-modal-dispatch');
    el.btnModalComplete = document.getElementById('btn-modal-complete');

    // Lightbox dialog
    el.screenshotLightboxDialog = document.getElementById('screenshot-lightbox-dialog');
    el.btnCloseLightbox = document.getElementById('btn-close-lightbox');
    el.screenshotLightboxImg = document.getElementById('screenshot-lightbox-img');
  }

  // --- Draft Storage Helpers (Project + IDE Isolation) ---
  function getDraftKey(projectPath, target) {
    const p = projectPath || '__no_project__';
    const t = target || '__no_ide__';
    return `aidelink_draft_${encodeURIComponent(p)}::${encodeURIComponent(t)}`;
  }

  function saveMobileContext() {
    try {
      localStorage.setItem('aidelink_mobile_context', JSON.stringify({ project: state.currentProject, target: state.currentTarget }));
    } catch (_) {}
  }

  function restoreMobileContext() {
    try {
      const saved = JSON.parse(localStorage.getItem('aidelink_mobile_context') || '{}');
      if (typeof saved.project === 'string') state.currentProject = saved.project;
      if (typeof saved.target === 'string') state.currentTarget = saved.target;
    } catch (_) {}
    updateProjectUI();
    if (state.currentTarget) {
      const option = document.createElement('option'); option.value = state.currentTarget;
      option.textContent = `${state.currentTarget}（本机草稿，连接中…）`; option.selected = true;
      el.ideSelect.replaceChildren(option);
    }
  }

  function saveCurrentDraft() {
    if (!el.chatInput) return;
    const text = el.chatInput.value;
    const key = getDraftKey(state.currentProject, state.currentTarget);
    try {
      if (text) {
        localStorage.setItem(key, text);
      } else {
        localStorage.removeItem(key);
      }
    } catch (_) {}
  }

  function restoreCurrentDraft() {
    if (!el.chatInput) return;
    const key = getDraftKey(state.currentProject, state.currentTarget);
    try {
      const saved = localStorage.getItem(key) || '';
      el.chatInput.value = saved;
    } catch (_) {
      el.chatInput.value = '';
    }
    resizeChatInput();
    composer?.onContextChange();
  }

  function resizeChatInput() {
    if (!el.chatInput) return;
    el.chatInput.style.height = 'auto';
    const maxHeight = Number.parseFloat(getComputedStyle(el.chatInput).maxHeight) || 96;
    el.chatInput.style.height = `${Math.min(Math.max(el.chatInput.scrollHeight, 40), maxHeight)}px`;
    el.chatInput.style.overflowY = el.chatInput.scrollHeight > maxHeight ? 'auto' : 'hidden';
  }

  function syncVisualViewport() {
    const viewport = window.visualViewport;
    const height = viewport?.height || window.innerHeight;
    el.app?.classList.toggle('batch-compact', state.isBatchMode && height <= 440);
    document.documentElement.style.setProperty('--app-viewport-height', `${Math.round(height)}px`);
    document.documentElement.style.setProperty('--visual-viewport-top', `${Math.round(viewport?.offsetTop || 0)}px`);
    const workspaceHeight = Math.max(0, el.mainContent?.clientHeight || height - (el.topBar?.getBoundingClientRect().height || 48) - (el.chatInputBar?.getBoundingClientRect().height || 54));
    const monitorRatio = state.isMonitorExpanded ? 0.65 : 0.45;
    const monitorMax = state.isMonitorExpanded ? 450 : 360;
    const renderedImageHeight = el.screenshotImg?.naturalWidth
      ? el.screenshotViewport.clientWidth * el.screenshotImg.naturalHeight / el.screenshotImg.naturalWidth
      : Number.POSITIVE_INFINITY;
    const imageFitHeight = renderedImageHeight + (el.panelScreenshot?.querySelector('.monitor-toolbar')?.getBoundingClientRect().height || 44);
    const controls = ['workspaceView', 'taskTabsToolbar', 'taskFilters'].reduce((sum, key) => sum + (el[key]?.getBoundingClientRect().height || 0), 0)
      + (document.getElementById('task-batch-toolbar')?.getBoundingClientRect().height || 0);
    const taskReserve = Math.min(controls + 48, Math.max(0, workspaceHeight - 44));
    const monitorMin = Math.min(120, Math.max(44, workspaceHeight - taskReserve));
    const monitorHeight = Math.max(monitorMin, Math.min(workspaceHeight * monitorRatio, monitorMax, imageFitHeight, workspaceHeight - taskReserve));
    document.documentElement.style.setProperty('--monitor-min-height', `${monitorMin}px`);
    document.documentElement.style.setProperty('--monitor-region-height', `${monitorHeight}px`);
  }

  function toggleMonitorSize() {
    state.isMonitorExpanded = !state.isMonitorExpanded;
    updateMonitorSizeLabel();
    syncVisualViewport();
  }

  function updateMonitorSizeLabel() {
    const label = state.isMonitorExpanded ? '收起' : '展开';
    const accessibleLabel = state.isMonitorExpanded ? '缩小监控区域' : '扩大监控区域';
    if (el.btnMonitorSize) {
      el.btnMonitorSize.textContent = label;
      el.btnMonitorSize.title = accessibleLabel;
      el.btnMonitorSize.setAttribute('aria-label', accessibleLabel);
      el.btnMonitorSize.setAttribute('aria-pressed', state.isMonitorExpanded ? 'true' : 'false');
    }
  }

  function clearDraftIfUnchanged(snapshot) {
    composer?.clearIfUnchanged(snapshot.attachments);
    try {
      if (localStorage.getItem(snapshot.key) === snapshot.rawText) {
        localStorage.removeItem(snapshot.key);
      }
    } catch (_) {}
    if (
      state.currentProject === snapshot.project &&
      state.currentTarget === snapshot.target &&
      el.chatInput?.value === snapshot.rawText
    ) {
      el.chatInput.value = '';
      resizeChatInput();
      saveCurrentDraft();
    }
  }

  function inputOriginSnapshot(rawText) {
    const attachments = composer?.snapshot();
    return {
      project: state.currentProject,
      target: state.currentTarget,
      rawText,
      text: attachments?.contextText ? `${rawText.trim() || '请查看以下附件。'}\n\n${attachments.contextText}` : rawText.trim(),
      attachments,
      key: getDraftKey(state.currentProject, state.currentTarget),
    };
  }

  function hasActiveWrite() {
    return state.isInputWriteBusy || state.isLaunchingIde || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.activeTaskWriteIds.size > 0;
  }

  function updateInputActionState() {
    const disabled = state.isInputWriteBusy || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject || !state.currentTarget || !state.idesLoaded || !state.projectsLoaded || composer?.hasBlockedAttachments();
    if (el.btnSend) el.btnSend.disabled = disabled;
    if (el.btnSendTask) {
      const offline = !navigator.onLine || !state.isOnline;
      el.btnSendTask.textContent = offline ? '存离线' : '存任务';
      el.btnSendTask.disabled = offline ? hasActiveWrite() || state.isSwitchingProject || !state.currentProject || composer?.hasBlockedAttachments() : disabled;
    }
    if (el.btnIdeTools) el.btnIdeTools.disabled = state.isSwitchingProject;
    if (state.activeTask) updateTaskActionState();
    if (el.btnProjectBadge) el.btnProjectBadge.disabled = hasActiveWrite() || state.isSwitchingProject;
    if (el.btnOpenSettings) el.btnOpenSettings.disabled = state.isSwitchingProject;
    if (el.projectList) {
      el.projectList.querySelectorAll('.project-item').forEach((item) => {
        item.setAttribute('aria-disabled', hasActiveWrite() || state.isSwitchingProject ? 'true' : 'false');
      });
    }
    composer?.updateActionState();
    ideTools?.render();
    batch?.update();
  }

  function showNotice(message) {
    el.mobileNoticeText.textContent = message;
    el.mobileNotice.hidden = false;
    syncVisualViewport();
  }

  function resetProjectWorkspace() {
    batch?.close();
    composer?.close();
    closeTaskDetail();
    closeIdeTools();
    state.tasks = [];
    state.tasksProject = null;
    state.lastTasksError = null;
    renderTasks();
  }

  function setInputWriteBusy(busy, kind = '') {
    state.isInputWriteBusy = busy;
    state.isSending = busy && kind === 'send';
    state.isCreatingTask = busy && kind === 'create';
    updateInputActionState();
    composer?.updateActionState();
  }

  // --- Network API Client ---
  function requirePairing() {
    state.requiresPairing = true;
    setConnectionStatus(false);
    stopPolling();
    window.AideLinkPairing?.requireApproval();
  }
  async function apiFetch(url, options = {}) {
    const defaultHeaders = { 'Accept': 'application/json' };
    if (options.body && typeof options.body === 'string' && !options.headers?.['Content-Type']) {
      defaultHeaders['Content-Type'] = 'application/json';
    }
    const finalOptions = {
      ...options,
      headers: { ...defaultHeaders, ...options.headers },
    };

    try {
      const response = await fetch(url, finalOptions);
      if (response.status === 401) {
        requirePairing();
      } else if (response.status >= 500) {
        setConnectionStatus(false);
      } else if (!state.requiresPairing) {
        setConnectionStatus(true);
      }
      return response;
    } catch (err) {
      setConnectionStatus(false);
      throw err;
    }
  }

  function setConnectionStatus(online) {
    const changed = state.isOnline !== online;
    state.isOnline = online;
    if (el.connectionStatusDot) {
      el.connectionStatusDot.className = `status-indicator ${online ? 'online' : 'offline'}`;
      el.connectionStatusDot.title = online ? '服务连接正常' : '网络连接失败';
    }
    if (el.settingsNetworkState) {
      el.settingsNetworkState.textContent = online ? '正常' : '连接中断';
      el.settingsNetworkState.className = `status-tag ${online ? 'success' : 'error'}`;
    }
    if (!online && !state.idesLoaded && state.currentTarget && el.ideSelect.options[0]) {
      el.ideSelect.options[0].textContent = `${state.currentTarget}（离线草稿）`;
    }
    if (changed) updateInputActionState();
  }

  // --- Project Management ---
  async function loadProjects() {
    if (state.isSwitchingProject) return;
    const requestToken = ++state.projectsRequestToken;
    const switchToken = state.projectSwitchToken;
    try {
      const res = await apiFetch('/api/projects');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (requestToken !== state.projectsRequestToken || switchToken !== state.projectSwitchToken) return;
      state.projects = data.projects || [];

      // Follow server's current_project strictly (do not guess first item if empty)
      const current = data.current_project || '';
      const changedExternally = current !== state.currentProject && !state.isSwitchingProject;
      if (changedExternally) {
        saveCurrentDraft();
        state.projectRaceToken += 1;
        resetProjectWorkspace();
      }
      state.currentProject = current;
      state.projectsLoaded = true;
      updateProjectUI();
      if (changedExternally) restoreCurrentDraft();
    } catch (err) {
      if (requestToken !== state.projectsRequestToken) return;
      console.warn('Failed to load projects:', err);
    }
  }

  function updateProjectUI() {
    const proj = state.projects.find(p => p.path === state.currentProject);
    const displayName = proj?.name || (state.currentProject ? state.currentProject.split(/[\\/]/).pop() : '选择项目');
    state.currentProjectName = displayName;
    saveMobileContext();

    if (el.currentProjectName) {
      el.currentProjectName.textContent = displayName || '选择项目';
    }
    renderProjectList();
    updateInputActionState();
  }

  function renderProjectList() {
    if (!el.projectList) return;
    el.projectList.textContent = '';

    if (state.projects.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.textContent = '暂无关联项目，请在电脑端设置添加';
      el.projectList.appendChild(empty);
      return;
    }

    state.projects.forEach((p) => {
      const item = document.createElement('div');
      const isActive = p.path === state.currentProject;
      item.className = `project-item ${isActive ? 'active' : ''}`;
      item.setAttribute('data-path', p.path);
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', isActive ? 'true' : 'false');

      const nameSpan = document.createElement('span');
      nameSpan.className = 'project-item-name';
      nameSpan.textContent = p.name || p.path.split(/[\\/]/).pop() || p.path;

      const pathSpan = document.createElement('span');
      pathSpan.className = 'project-item-path';
      pathSpan.textContent = p.path;

      item.appendChild(nameSpan);
      item.appendChild(pathSpan);

      item.addEventListener('click', () => {
        selectProject(p.path).then((selected) => {
          if (selected) closeSettings();
        });
      });

      el.projectList.appendChild(item);
    });
  }

  async function selectProject(path) {
    if (state.currentProject === path) return true;
    if (state.isSwitchingProject || hasActiveWrite()) return false;
    saveCurrentDraft();
    const previousProject = state.currentProject;
    state.isSwitchingProject = true;
    const switchToken = ++state.projectSwitchToken;
    state.projectsRequestToken += 1;
    state.projectRaceToken += 1;
    closeTaskDetail();
    closeIdeTools();
    updateInputActionState();

    try {
      const res = await apiFetch('/api/projects/select', {
        method: 'POST',
        body: JSON.stringify({ path }),
      });
      const data = await res.json();
      if (switchToken !== state.projectSwitchToken) return;
      if (!res.ok || !(data.ok || data.success) || (data.current_project && data.current_project !== path)) {
        throw new Error(data.message || `HTTP ${res.status}`);
      }
      state.currentProject = data.current_project || path;
      state.projectRaceToken += 1;
      resetProjectWorkspace();
      updateProjectUI();
      restoreCurrentDraft();
      await loadTasks(state.projectRaceToken);
      return true;
    } catch (err) {
      console.warn('Failed to switch project on server:', err);
      if (switchToken === state.projectSwitchToken) {
        state.currentProject = previousProject;
        state.projectRaceToken += 1;
        updateProjectUI();
        restoreCurrentDraft();
        await loadTasks(state.projectRaceToken);
        showNotice(`切换项目失败，已保留原项目与草稿：${err.message || '连接异常'}`);
      }
      return false;
    } finally {
      if (switchToken === state.projectSwitchToken) {
        state.isSwitchingProject = false;
        updateInputActionState();
      }
    }
  }

  function openSettings() {
    state.isSettingsOpen = true;
    if (el.settingsDialog) el.settingsDialog.hidden = false;
    updateScreenshotPauseState();
  }

  function closeSettings() {
    state.isSettingsOpen = false;
    if (el.settingsDialog) el.settingsDialog.hidden = true;
    updateScreenshotPauseState();
  }

  // --- IDE Management (Native Select) ---
  async function loadDesktopIdes() {
    const requestToken = ++state.idesRequestToken;
    const selectionToken = state.targetSelectionToken;
    try {
      const [idesRes, activeRes] = await Promise.allSettled([
        apiFetch('/api/desktop-ides'),
        apiFetch('/api/ide/active_status'),
      ]);

      let ides = [];
      if (idesRes.status === 'fulfilled' && idesRes.value.ok) {
        const data = await idesRes.value.json();
        ides = data.ides || [];
      } else return; // Do not erase the selected IDE when a refresh fails.

      let runningMap = {};
      if (activeRes.status === 'fulfilled' && activeRes.value.ok) {
        const activeData = await activeRes.value.json();
        (activeData.ides || []).forEach((item) => {
          runningMap[item.key] = item.running;
        });
      }

      if (requestToken !== state.idesRequestToken) return;

      // Filter out Aide (IDE-only layout) and respect allowlist
      const previousIdes = state.desktopIdes;
      state.desktopIdes = ides
        .filter(ide => ide.key !== 'aide' && ide.enabled !== false)
        .map((ide) => ({
          ...ide,
          running: runningMap[ide.key] !== undefined ? runningMap[ide.key] : (previousIdes.find(item => item.key === ide.key)?.running ?? Boolean(ide.running)),
        }));

      state.idesLoaded = true;

      // Select initial IDE: prefer running IDE, else first available
      if (selectionToken === state.targetSelectionToken && (!state.currentTarget || !state.desktopIdes.some(i => i.key === state.currentTarget))) {
        const runningIde = state.desktopIdes.find(i => i.running);
        if (runningIde) {
          state.currentTarget = runningIde.key;
        } else if (state.desktopIdes.length > 0) {
          state.currentTarget = state.desktopIdes[0].key;
        } else {
          state.currentTarget = '';
        }
      }

      renderIdeSelect();
      updateIdeUI();
    } catch (err) {
      if (requestToken !== state.idesRequestToken) return;
      console.warn('Failed to load IDEs:', err);
    }
  }

  function renderIdeSelect() {
    if (!el.ideSelect) return;
    el.ideSelect.textContent = '';

    if (state.desktopIdes.length === 0) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '未检测到可用 IDE';
      opt.disabled = true;
      opt.selected = true;
      el.ideSelect.appendChild(opt);
      return;
    }

    state.desktopIdes.forEach((ide) => {
      const opt = document.createElement('option');
      opt.value = ide.key;
      const statusText = ide.running ? '🟢 运行中' : '⚪ 未启动';
      opt.textContent = `${ide.name || ide.key} (${statusText})`;
      if (ide.key === state.currentTarget) {
        opt.selected = true;
      }
      el.ideSelect.appendChild(opt);
    });
  }

  function updateIdeUI() {
    saveMobileContext();
    if (el.ideSelect) el.ideSelect.value = state.currentTarget;
    const hasIde = Boolean(state.currentTarget);
    const selectedIde = state.desktopIdes.find(ide => ide.key === state.currentTarget);
    if (el.btnLaunchIde) {
      el.btnLaunchIde.hidden = !selectedIde || selectedIde.running === true;
      el.btnLaunchIde.disabled = state.isLaunchingIde || state.isSwitchingProject || hasActiveWrite();
      el.btnLaunchIde.textContent = state.isLaunchingIde ? '启动中…' : '启动 IDE';
    }
    updateInputActionState();
    renderIdeTools();

    if (!hasIde) {
      if (el.screenshotPlaceholderText) {
        el.screenshotPlaceholderText.textContent = '暂无可用桌面 IDE，请在电脑端打开或配置 IDE';
      }
    }
  }

  function switchTarget(key) {
    if (state.currentTarget === key) return;
    saveCurrentDraft();
    batch?.close();
    closeIdeTools();

    // Immediately clear old screenshot and timestamp to prevent showing stale picture
    clearScreenshotDisplay();
    if (el.screenshotViewport) el.screenshotViewport.scrollTop = 0;

    state.currentTarget = key;
    state.targetSelectionToken += 1;
    updateIdeUI();
    restoreCurrentDraft();
    renderTasks();
    renderHistory();
    if (state.workspaceView === 'history') loadHistory();

    // Automatically trigger one fresh screenshot for the newly selected IDE
    if (state.currentTarget) {
      refreshScreenshot();
    }
  }

  async function launchSelectedIde() {
    const key = state.currentTarget;
    const ide = state.desktopIdes.find(item => item.key === key);
    if (!key || !ide || ide.running || hasActiveWrite() || state.isSwitchingProject || !navigator.onLine) return;

    state.isLaunchingIde = true;
    updateIdeUI();
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 30000);
    try {
      const res = await apiFetch('/api/launch-ide', {
        method: 'POST',
        body: JSON.stringify({ key }),
        signal: controller.signal,
      });
      const data = await res.json();
      if (!res.ok || !(data.ok || data.success)) {
        throw new Error(data.message || data.error || `HTTP ${res.status}`);
      }
      await loadDesktopIdes();
      const confirmed = state.desktopIdes.find(item => item.key === key)?.running;
      showNotice(`${ide.name || key}：${confirmed ? '已检测到运行' : '已请求启动，尚未确认运行，请稍后刷新状态'}`);
    } catch (err) {
      showNotice(`${ide.name || key} 启动未确认：${err.name === 'AbortError' ? '连接超时，请检查电脑状态后再决定是否重试' : err.message || '连接异常'}`);
    } finally {
      clearTimeout(timeout);
      state.isLaunchingIde = false;
      updateIdeUI();
    }
  }

  function renderIdeTools() {
    if (!el.ideToolsStatus) return;
    const ide = state.desktopIdes.find(item => item.key === state.currentTarget);
    el.ideToolsStatus.textContent = ide ? `${ide.name || ide.key} · ${ide.running ? '运行中' : '未启动'}` : '暂无可用 IDE';
    el.btnToolsLaunch.hidden = !ide || ide.running;
    el.btnToolsLaunch.disabled = hasActiveWrite() || state.isSwitchingProject;
    el.btnToolsLaunch.textContent = state.isLaunchingIde ? '启动中…' : '启动当前 IDE';
    ideTools?.render();
  }

  function openIdeTools() {
    state.isIdeToolsOpen = true;
    el.ideToolsDialog.hidden = false;
    renderIdeTools();
    updateScreenshotPauseState();
    ideTools?.open();
  }

  function closeIdeTools() {
    ideTools?.close();
    state.isIdeToolsOpen = false;
    if (el.ideToolsDialog) el.ideToolsDialog.hidden = true;
    updateScreenshotPauseState();
  }

  function clearScreenshotDisplay() {
    state.screenshotRequestToken += 1;
    state.screenshotRefreshPending = false;
    cancelScreenshotRequest();
    if (el.screenshotImg) {
      el.screenshotImg.src = '';
      el.screenshotImg.hidden = true;
    }
    if (el.screenshotLightboxImg) el.screenshotLightboxImg.src = '';
    if (state.screenshotObjectUrl) {
      URL.revokeObjectURL(state.screenshotObjectUrl);
      state.screenshotObjectUrl = null;
    }
    if (el.screenshotTimestamp) {
      el.screenshotTimestamp.textContent = '未捕获';
    }
    if (el.screenshotPlaceholder) {
      el.screenshotPlaceholder.hidden = false;
    }
    if (el.screenshotErrorBanner) {
      el.screenshotErrorBanner.hidden = true;
    }
    if (el.screenshotLoading) {
      el.screenshotLoading.hidden = true;
    }
  }

  // --- Screen Monitor (Screenshot & Refresh & Lightbox) ---
  const SCREENSHOT_TIMEOUT_MS = 20000;

  function screenshotModalOpen() {
    return state.isSettingsOpen || state.isDetailOpen || state.isLightboxOpen || state.isIdeToolsOpen || state.isComposerOpen || state.isBatchDialogOpen;
  }

  function screenshotShouldPause(manual = false) {
    return state.requiresPairing || !navigator.onLine || document.hidden || screenshotModalOpen() || (!manual && (!preferences.interval || Date.now() - state.screenshotLastInteractionAt >= preferences.idle));
  }

  function setScreenshotPaused(paused) {
    if (el.screenshotPauseNotice) el.screenshotPauseNotice.textContent = preferences.interval ? '屏幕监控已暂停，点击页面继续' : '已设为手动监控，点击“刷新”获取截图';
    if (state.screenshotPaused === paused) return;
    state.screenshotPaused = paused;
    if (el.screenshotPauseNotice) el.screenshotPauseNotice.hidden = !paused;
    if (paused) {
      clearTimeout(state.screenshotTimer);
      state.screenshotTimer = null;
      state.screenshotRefreshPending = false;
      cancelScreenshotRequest();
      if (el.screenshotLoading) el.screenshotLoading.hidden = true;
    } else {
      refreshScreenshot();
    }
  }

  function updateScreenshotPauseState() {
    setScreenshotPaused(screenshotShouldPause());
    scheduleScreenshotIdleCheck();
    if (!state.screenshotPaused) scheduleScreenshotRefresh();
  }

  function scheduleScreenshotIdleCheck() {
    clearTimeout(state.screenshotIdleTimer);
    state.screenshotIdleTimer = null;
    if (document.hidden || screenshotModalOpen() || state.screenshotPaused) return;
    const remaining = preferences.idle - (Date.now() - state.screenshotLastInteractionAt);
    state.screenshotIdleTimer = setTimeout(() => {
      setScreenshotPaused(screenshotShouldPause());
      scheduleScreenshotIdleCheck();
    }, Math.max(0, remaining));
  }

  function scheduleScreenshotRefresh() {
    clearTimeout(state.screenshotTimer);
    state.screenshotTimer = null;
    if (!state.screenshotPollingStarted || screenshotShouldPause() || !state.currentTarget || state.isFetchingScreenshot) return;
    state.screenshotTimer = setTimeout(() => {
      state.screenshotTimer = null;
      refreshScreenshot();
    }, preferences.interval);
  }

  function cancelScreenshotRequest() {
    const controller = state.screenshotController;
    state.screenshotController = null;
    state.isFetchingScreenshot = false;
    if (controller) controller.abort();
  }

  function markScreenshotInteraction(event) {
    if (event && !event.isTrusted) return;
    const wasPaused = state.screenshotPaused;
    state.screenshotLastInteractionAt = Date.now();
    if (wasPaused) setScreenshotPaused(screenshotShouldPause());
    scheduleScreenshotIdleCheck();
  }

  function decodeScreenshot(url, signal) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      const cleanup = () => signal.removeEventListener('abort', onAbort);
      const onAbort = () => {
        cleanup();
        reject(signal.reason || new DOMException('Aborted', 'AbortError'));
      };
      image.onload = () => { cleanup(); resolve(); };
      image.onerror = () => { cleanup(); reject(new Error('截图图片无法解码')); };
      signal.addEventListener('abort', onAbort, { once: true });
      if (signal.aborted) return onAbort();
      image.src = url;
      if (image.decode) image.decode().then(() => { cleanup(); resolve(); }, (error) => { cleanup(); reject(error); });
    });
  }

  async function refreshScreenshot(options = {}) {
    const manual = options === true || options?.manual === true;
    if (!state.currentTarget || screenshotShouldPause(manual)) return;
    if (state.isFetchingScreenshot) {
      return;
    }
    const requestToken = ++state.screenshotRequestToken;
    const requestedTarget = state.currentTarget;
    const controller = new AbortController();
    state.screenshotController = controller;
    state.isFetchingScreenshot = true;
    state.screenshotRefreshPending = false;
    const showBusy = manual || !state.screenshotObjectUrl;
    if (showBusy && el.screenshotLoading) el.screenshotLoading.hidden = false;
    if (!state.screenshotObjectUrl && el.screenshotPlaceholder) el.screenshotPlaceholder.hidden = true;
    if (el.screenshotErrorBanner) el.screenshotErrorBanner.hidden = true;
    let timeoutId;
    let objectUrl = null;

    try {
      const url = `/screenshot/crop?target=${encodeURIComponent(requestedTarget)}&t=${Date.now()}`;
      timeoutId = setTimeout(() => controller.abort(new Error('截图请求超时')), SCREENSHOT_TIMEOUT_MS);
      const res = await fetch(url, { signal: controller.signal });
      if (res.status === 401) requirePairing();

      if (requestToken !== state.screenshotRequestToken || requestedTarget !== state.currentTarget || controller.signal.aborted || state.screenshotController !== controller) {
        return;
      }

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      if (res.headers.get('X-Window-Found') === 'false') {
        throw new Error('未找到 IDE 窗口，请启动或显示窗口后刷新');
      }

      const blob = await res.blob();
      // A switch can happen while Blob decoding is pending; target equality alone
      // cannot distinguish the A -> B -> A case, so also require this request token.
      if (requestToken !== state.screenshotRequestToken || requestedTarget !== state.currentTarget || controller.signal.aborted || state.screenshotController !== controller) return;
      objectUrl = URL.createObjectURL(blob);
      await decodeScreenshot(objectUrl, controller.signal);
      if (requestToken !== state.screenshotRequestToken || requestedTarget !== state.currentTarget || controller.signal.aborted) return;
      const acceptedObjectUrl = objectUrl;
      const oldObjectUrl = state.screenshotObjectUrl;
      const retainedScrollTop = el.screenshotViewport?.scrollTop || 0;
      state.screenshotObjectUrl = acceptedObjectUrl;
      objectUrl = null;

      if (el.screenshotImg) {
        el.screenshotImg.src = acceptedObjectUrl;
        el.screenshotImg.hidden = false;
      }
      syncVisualViewport();
      if (el.screenshotViewport) {
        requestAnimationFrame(() => {
          if (requestToken !== state.screenshotRequestToken || state.screenshotObjectUrl !== acceptedObjectUrl) return;
          el.screenshotViewport.scrollTop = Math.min(retainedScrollTop, el.screenshotViewport.scrollHeight - el.screenshotViewport.clientHeight);
        });
      }
      if (el.screenshotTimestamp) {
        const d = new Date();
        el.screenshotTimestamp.textContent = d.toLocaleTimeString();
      }
      if (el.screenshotPlaceholder) el.screenshotPlaceholder.hidden = true;
      if (el.screenshotLoading) el.screenshotLoading.hidden = true;
      if (el.screenshotErrorBanner) el.screenshotErrorBanner.hidden = true;

      if (el.screenshotLightboxImg && state.isLightboxOpen) {
        el.screenshotLightboxImg.src = acceptedObjectUrl;
      }
      if (oldObjectUrl) URL.revokeObjectURL(oldObjectUrl);
    } catch (err) {
      if (requestToken !== state.screenshotRequestToken || requestedTarget !== state.currentTarget || (controller.signal.aborted && state.screenshotController !== controller)) return;
      if (el.screenshotLoading) el.screenshotLoading.hidden = true;
      const missingWindow = err.message?.includes('未找到 IDE 窗口');
      if (missingWindow) {
        if (el.screenshotImg) el.screenshotImg.hidden = true;
        if (state.screenshotObjectUrl) URL.revokeObjectURL(state.screenshotObjectUrl);
        state.screenshotObjectUrl = null;
        if (el.screenshotImg) el.screenshotImg.src = '';
        if (el.screenshotTimestamp) el.screenshotTimestamp.textContent = '未捕获';
        if (el.screenshotPlaceholder) el.screenshotPlaceholder.hidden = false;
      } else if (!state.screenshotObjectUrl && el.screenshotPlaceholder) {
        el.screenshotPlaceholder.hidden = false;
      }
      if (el.screenshotErrorBanner) {
        el.screenshotErrorBanner.hidden = false;
        if (el.screenshotErrorText) {
          el.screenshotErrorText.textContent = missingWindow
            ? err.message
            : (controller.signal.aborted && !screenshotShouldPause()
              ? (state.screenshotObjectUrl ? '截图请求超时，保留上次成功画面' : '截图请求超时，暂无可用画面')
              : (state.screenshotObjectUrl ? '无法获取新截图，保留上次成功画面' : '无法获取截图，当前没有可用画面'));
        }
      }
    } finally {
      clearTimeout(timeoutId);
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      if (state.screenshotController === controller) {
        state.screenshotController = null;
        state.isFetchingScreenshot = false;
      }
      if (requestToken === state.screenshotRequestToken && state.screenshotPollingStarted && !screenshotShouldPause()) {
        if (el.screenshotLoading) el.screenshotLoading.hidden = true;
        scheduleScreenshotRefresh();
      }
      if (state.screenshotController !== controller && state.screenshotRefreshPending && state.currentTarget && !screenshotShouldPause()) {
        state.screenshotRefreshPending = false;
        queueMicrotask(() => refreshScreenshot({ manual: true }));
      }
    }
  }

  function openLightbox() {
    if (!el.screenshotImg || !el.screenshotImg.src || el.screenshotImg.hidden) return;
    state.isLightboxOpen = true;
    updateScreenshotPauseState();
    if (el.screenshotLightboxImg) el.screenshotLightboxImg.src = el.screenshotImg.src;
    if (el.screenshotLightboxDialog) el.screenshotLightboxDialog.hidden = false;
  }

  function closeLightbox() {
    state.isLightboxOpen = false;
    if (el.screenshotLightboxDialog) el.screenshotLightboxDialog.hidden = true;
    if (el.screenshotLightboxImg) el.screenshotLightboxImg.src = '';
    updateScreenshotPauseState();
  }

  // --- Tasks Management ---
  function setWorkspaceView(view) {
    if (view === 'history') batch?.close();
    state.workspaceView = view === 'history' ? 'history' : 'tasks';
    const history = state.workspaceView === 'history';
    el.workspaceView.querySelectorAll('[data-view]').forEach((button) => {
      const selected = button.dataset.view === state.workspaceView;
      button.classList.toggle('active', selected);
      button.setAttribute('aria-selected', String(selected));
    });
    el.taskTabsToolbar.hidden = history;
    el.taskFilters.hidden = history;
    el.tasksList.hidden = history;
    el.historyPanel.hidden = !history;
    el.btnRefreshHistory.hidden = !history;
    renderTasks();
    syncVisualViewport();
    if (history) loadHistory();
  }

  async function loadHistory() {
    const token = ++state.historyRequestToken;
    try {
      const res = await apiFetch('/history?limit=200');
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (token !== state.historyRequestToken) return;
      if (!Array.isArray(data)) throw new Error('记录格式异常');
      state.history = data;
      state.historyLoaded = true;
      state.historyError = '';
    } catch (err) {
      if (token !== state.historyRequestToken) return;
      state.historyError = '记录读取失败，已保留原记录；点击刷新重试。';
    }
    renderHistory();
    renderTaskThread();
  }

  function renderMessageList(container, messages) {
    const stickToBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 32;
    const scrollTop = container.scrollTop;
    container.textContent = '';
    if (state.historyError) {
      const error = document.createElement('p');
      error.className = 'history-hint error';
      error.textContent = state.historyError;
      container.appendChild(error);
    }
    if (!messages.length) {
      const empty = document.createElement('p');
      empty.className = 'history-hint';
      empty.textContent = state.historyLoaded ? '暂无关联记录' : '正在读取记录…';
      container.appendChild(empty);
    }
    messages.forEach((message) => {
      const item = document.createElement('article');
      item.className = `message-item ${message.sender === 'user' ? 'from-user' : 'from-service'}`;
      const meta = document.createElement('p');
      meta.className = 'message-meta';
      meta.textContent = `${message.sender === 'user' ? '我' : '服务记录'} · ${message.time || ''}${message.task_id ? ' · 任务记录' : ''}`;
      const body = document.createElement('div');
      body.textContent = message.text || '';
      item.append(meta, body);
      container.appendChild(item);
    });
    container.scrollTop = stickToBottom ? container.scrollHeight : scrollTop;
  }

  function renderHistory() {
    renderMessageList(el.historyList, state.history.filter(message => message.target === state.currentTarget));
  }

  function renderTaskThread() {
    if (!state.activeTaskId) return;
    renderMessageList(el.taskThreadList, state.history.filter(message => message.task_id === state.activeTaskId));
  }

  function matchesTaskTab(status, tab, taskType) {
    const s = (status || '').toLowerCase();
    if (tab === 'all') return true;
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

  async function loadTasks(expectedToken) {
    const token = expectedToken !== undefined ? expectedToken : state.projectRaceToken;
    const requestToken = ++state.taskRequestToken;
    try {
      const url = state.currentProject
        ? `/api/tasks?project=${encodeURIComponent(state.currentProject)}`
        : '/api/tasks';

      const res = await apiFetch(url);
      if (token !== state.projectRaceToken || requestToken !== state.taskRequestToken) return;
      if (!res.ok) throw new Error(`HTTP ${res.status}`);

      const data = await res.json();
      if (token !== state.projectRaceToken || requestToken !== state.taskRequestToken) return;
      state.lastTasksError = null;
      state.tasks = data.tasks || [];
      state.tasksProject = state.currentProject;
      renderTasks();
      const active = state.tasks.find(task => task.task_id === state.activeTaskId);
      if (active) renderTaskDetail(active);
    } catch (err) {
      if (token !== state.projectRaceToken || requestToken !== state.taskRequestToken) return;
      state.lastTasksError = '网络读取失败，已保持原有任务列表';
      renderTasks();
    }
  }

  function renderTasks() {
    if (!el.tasksList) return;
    const scrollTop = el.tasksList.scrollTop;
    el.tasksList.textContent = '';

    if (state.lastTasksError) {
      const errBanner = document.createElement('div');
      errBanner.className = 'status-tag error';
      errBanner.textContent = state.lastTasksError;
      errBanner.style.marginBottom = '8px';
      el.tasksList.appendChild(errBanner);
    }

    const currentTab = state.tasksTab;
    const query = state.taskSearch.trim().toLocaleLowerCase();
    const projectTasks = state.tasksProject === state.currentProject ? state.tasks : [];
    const filtered = projectTasks.filter(t => matchesTaskTab(t.status, currentTab, t.task_type)
      && (state.taskIdeFilter !== 'current' || t.target_ide === state.currentTarget)
      && (!query || [t.title, t.text, t.message, t.target_ide, t.task_id].join(' ').toLocaleLowerCase().includes(query)));
    el.taskCount.textContent = state.workspaceView === 'tasks' ? `${filtered.length} / ${projectTasks.length}` : '';
    batch?.render(filtered);

    if (filtered.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      const icon = document.createElement('span');
      icon.className = 'empty-icon';
      icon.textContent = '📋';
      const text = document.createElement('p');
      text.className = 'empty-text';
      text.textContent = query || state.taskIdeFilter === 'current' ? '没有匹配的任务' : `暂无${getTabLabel(currentTab)}任务`;
      empty.appendChild(icon);
      empty.appendChild(text);
      el.tasksList.appendChild(empty);
      return;
    }

    filtered.forEach((task) => {
      const card = createTaskCard(task);
      el.tasksList.appendChild(card);
    });
    el.tasksList.scrollTop = scrollTop;
  }

  function getTabLabel(tab) {
    switch (tab) {
      case 'draft': return '待派发';
      case 'all': return '';
      case 'running': return '进行中';
      case 'done': return '已结束';
      case 'inspiration': return '随记';
      default: return '';
    }
  }

  function taskDisplayTitle(task) {
    const title = String(task.title || '')
      .replace(/<think\b[^>]*>[\s\S]*?(?:<\/think>|$)/gi, '').trim();
    return title || String(task.text || task.message || '').trim().split(/\r?\n/)[0].slice(0, 40) || '未命名任务';
  }

  function createTaskCard(task) {
    const card = document.createElement('article');
    card.className = 'task-card';
    card.setAttribute('data-task-id', task.task_id);
    card.tabIndex = 0;
    card.addEventListener('keydown', (event) => {
      if (event.target === card && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        if (state.isBatchMode) batch?.toggle(task.task_id);
        else openTaskDetail(task);
      }
    });

    const header = document.createElement('div');
    header.className = 'task-card-header';

    const title = document.createElement('h3');
    title.className = 'task-card-title';
    title.textContent = taskDisplayTitle(task);
    header.appendChild(title);
    batch?.decorate(header, task);

    const statusPill = document.createElement('span');
    statusPill.className = `status-pill ${normalizeStatusClass(task.status)}`;
    statusPill.textContent = taskStatusLabel(task.status);
    header.appendChild(statusPill);

    card.appendChild(header);

    const footer = document.createElement('div');
    footer.className = 'task-card-footer';

    const ideTag = document.createElement('span');
    ideTag.className = 'ide-tag';
    ideTag.textContent = task.target_ide || '未分配';
    footer.appendChild(ideTag);

    const actions = document.createElement('div');
    actions.className = 'task-card-actions';
    actions.hidden = state.isBatchMode;

    if (['draft', 'queued', 'pending'].includes((task.status || '').toLowerCase())) {
      const btnDispatch = document.createElement('button');
      btnDispatch.type = 'button';
      btnDispatch.className = 'btn-task-action primary btn-task-dispatch';
      btnDispatch.textContent = '派发';
      btnDispatch.disabled = state.dispatchingTaskIds.has(task.task_id);
      btnDispatch.addEventListener('click', (e) => {
        e.stopPropagation();
        openTaskDetail(task);
        el.taskDispatchTarget.focus();
      });
      actions.appendChild(btnDispatch);
    } else if ((task.status || '').toLowerCase() === 'pending_test') {
      const btnComplete = document.createElement('button');
      btnComplete.type = 'button';
      btnComplete.className = 'btn-task-action btn-task-complete';
      btnComplete.textContent = '验收';
      btnComplete.addEventListener('click', (e) => {
        e.stopPropagation();
        completeTask(task.task_id);
      });
      actions.appendChild(btnComplete);
    }

    footer.appendChild(actions);
    card.appendChild(footer);

    card.addEventListener('click', () => {
      if (state.isBatchMode) batch?.toggle(task.task_id);
      else openTaskDetail(task);
    });

    return card;
  }

  function normalizeStatusClass(status) {
    const s = (status || '').toLowerCase();
    if (['draft', 'queued', 'pending', 'pending_dispatch', 'pending_upload'].includes(s)) return 'draft';
    if (['done', 'completed'].includes(s)) return 'done';
    if (['failed', 'test_failed', 'merge_conflict', 'timeout', 'cancelled', 'error'].includes(s)) return 'failed';
    return 'running';
  }

  function taskStatusLabel(status) {
    const s = (status || '').toLowerCase();
    if (s === 'pending_test') return '待验收';
    if (['draft', 'queued', 'pending', 'pending_dispatch', 'pending_upload'].includes(s)) return '待派发';
    if (s === 'cancelled') return '已取消';
    if (s === 'timeout') return '超时';
    if (['failed', 'test_failed', 'merge_conflict', 'error'].includes(s)) return '失败';
    if (['done', 'completed'].includes(s)) return '已完成';
    if (s === 'running') return '进行中';
    return status || 'draft';
  }

  function resolveConcreteTaskTarget(preferredTarget) {
    const concrete = (value) => {
      const key = (value || '').trim().toLowerCase();
      return key && key !== 'auto' && key !== 'aide' ? key : '';
    };
    const preferred = concrete(preferredTarget);
    if (preferred && state.desktopIdes.some((ide) => ide.key === preferred)) return preferred;
    return concrete(state.currentTarget);
  }

  async function dispatchTask(taskId, targetIde) {
    if (state.dispatchingTaskIds.has(taskId) || state.activeTaskWriteIds.has(taskId) || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    if (state.activeTaskId === taskId && !el.taskEditSection.hidden && el.taskEditText.value.trim() !== String(state.activeTask?.text || state.activeTask?.message || '').trim()) {
      showNotice('请先保存修改，再派发任务。');
      return;
    }
    const ide = resolveConcreteTaskTarget(targetIde);
    if (state.activeTaskId === taskId && !state.desktopIdes.some(item => item.key === targetIde)) {
      showNotice('所选 IDE 已不可用，请重新选择派发目标。');
      return;
    }
    if (!ide) {
      showNotice('请选择具体的桌面 IDE 进行派发');
      return;
    }

    state.dispatchingTaskIds.add(taskId);
    state.activeTaskWriteIds.add(taskId);
    if (state.activeTaskId === taskId && el.btnModalDispatch) el.btnModalDispatch.disabled = true;
    updateInputActionState();
    renderTasks();
    try {
      const res = await apiFetch(`/api/tasks/${taskId}/dispatch`, {
        method: 'POST',
        body: JSON.stringify({ target_ide: ide }),
      });
      const data = await res.json();
      if (res.ok && (data.ok || data.success)) {
        await loadTasks();
        if (state.activeTaskId === taskId) closeTaskDetail();
        showNotice('任务已派发，请在进行中查看状态。');
      } else {
        showNotice('派发失败: ' + (data.message || data.reply || '未知错误'));
      }
    } catch (err) {
      showNotice('派发结果不确定。请刷新任务状态确认是否已接收，再决定是否重试。');
    } finally {
      state.dispatchingTaskIds.delete(taskId);
      state.activeTaskWriteIds.delete(taskId);
      updateInputActionState();
      if (state.activeTaskId === taskId) updateTaskActionState();
      renderTasks();
    }
  }

  async function completeTask(taskId) {
    if (state.activeTaskWriteIds.has(taskId) || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    state.activeTaskWriteIds.add(taskId);
    updateInputActionState();
    try {
      const res = await apiFetch(`/api/tasks/${taskId}/complete`, { method: 'POST' });
      const data = await res.json().catch(() => ({}));
      if (res.ok && (data.ok || data.success)) {
        await loadTasks();
        if (state.activeTaskId === taskId) closeTaskDetail();
        showNotice('任务已确认完成。');
      } else {
        showNotice(`标记完成失败：${data.message || `HTTP ${res.status}`}`);
      }
    } catch (err) {
      showNotice('操作结果不确定。请刷新任务状态确认后再重试。');
    } finally {
      state.activeTaskWriteIds.delete(taskId);
      updateInputActionState();
    }
  }

  // --- Task Detail Dialog ---
  function openTaskDetail(task) {
    if (state.activeTaskId !== task.task_id && state.activeTaskWriteIds.size > 0) return;
    state.activeTaskId = task.task_id;
    state.activeTask = task;
    state.isDetailOpen = true;
    updateScreenshotPauseState();
    if (!el.taskDetailDialog) return;

    const edit = readTaskDraft('edit', task.task_id);
    el.taskEditText.value = edit ?? (task.text || task.message || '');
    el.taskEditSection.hidden = edit === null;
    el.taskFeedbackInput.value = readTaskDraft('feedback', task.task_id) || '';
    el.taskDetailError.hidden = true;
    el.taskDispatchTarget.textContent = '';
    state.desktopIdes.forEach((ide) => {
      const option = document.createElement('option');
      option.value = ide.key;
      option.textContent = `${ide.name || ide.key}${ide.running ? '' : '（未启动）'}`;
      el.taskDispatchTarget.appendChild(option);
    });
    el.taskDispatchTarget.value = resolveConcreteTaskTarget(task.target_ide);
    renderTaskDetail(task);
    renderTaskThread();
    el.taskDetailDialog.hidden = false;
    refreshTaskDetail();
  }

  function renderTaskDetail(task) {
    if (!state.isDetailOpen || task.task_id !== state.activeTaskId) return;
    state.activeTask = task;

    el.taskDetailTitle.textContent = taskDisplayTitle(task);
    el.taskDetailStatus.textContent = taskStatusLabel(task.status);
    el.taskDetailStatus.className = `status-pill ${normalizeStatusClass(task.status)}`;
    el.taskDetailIde.textContent = task.target_ide || '未分配 IDE';
    el.taskDetailTime.textContent = task.created_at || task.time || '';
    el.taskDetailText.textContent = task.text || task.message || '';

    const feedbacks = [...(Array.isArray(task.feedbacks) ? task.feedbacks : [])];
    if (task.summary || task.result_ref) feedbacks.push({ text: [task.summary, task.result_ref].filter(Boolean).join('\n') });
    if (feedbacks.length > 0) {
      el.taskFeedbacksSection.hidden = false;
      el.taskFeedbacksList.textContent = '';
      feedbacks.forEach((fb) => {
        const item = document.createElement('div');
        item.className = 'task-feedback-item';
        item.textContent = fb.text || fb.feedback || JSON.stringify(fb);
        el.taskFeedbacksList.appendChild(item);
      });
    } else {
      el.taskFeedbacksSection.hidden = true;
    }

    if (['draft', 'queued', 'pending'].includes((task.status || '').toLowerCase())) {
      el.btnModalDispatch.hidden = false;
      el.btnModalDispatch.onclick = () => dispatchTask(task.task_id, el.taskDispatchTarget.value);
    } else {
      el.btnModalDispatch.hidden = true;
    }

    el.btnModalComplete.onclick = () => completeTask(task.task_id);
    el.btnModalComplete.textContent = (task.status || '').toLowerCase() === 'pending_test' ? '确认验收完成' : '标记完成';
    el.btnModalComplete.hidden = (task.status || '').toLowerCase() !== 'pending_test';
    el.taskDispatchTarget.hidden = el.btnModalDispatch.hidden;
    el.taskDispatchLabel.hidden = el.btnModalDispatch.hidden;
    el.btnTaskEdit.hidden = !canEditTask(task);
    const noteOnly = ['done', 'failed'].includes((task.status || '').toLowerCase());
    el.btnSubmitTaskFeedback.textContent = noteOnly ? '记录备注' : '发送补充指令';
    el.taskFeedbackHint.textContent = noteOnly ? '仅记录备注，不会重新派发。' : '补充指令会发送到任务 IDE，并可能重新派发此任务。';
    updateTaskActionState();
  }

  function canEditTask(task) {
    // Follow advertised actions; legacy servers support these draft/error states.
    if (Array.isArray(task.allowed_actions)) return task.allowed_actions.includes('edit');
    return ['draft', 'pending', 'queued', 'failed', 'timeout', 'test_failed', 'merge_conflict'].includes((task.status || '').toLowerCase());
  }

  function updateTaskActionState() {
    const task = state.activeTask;
    if (!task) return;
    const busy = state.activeTaskWriteIds.has(task.task_id) || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject;
    const dirty = !el.taskEditSection.hidden && el.taskEditText.value.trim() !== String(task.text || task.message || '').trim();
    el.btnTaskSaveEdit.disabled = busy || !canEditTask(task) || !el.taskEditText.value.trim() || !dirty;
    el.btnTaskDelete.disabled = busy;
    el.btnModalComplete.disabled = busy;
    el.btnModalDispatch.disabled = busy || dirty || !state.desktopIdes.some(ide => ide.key === el.taskDispatchTarget.value);
    el.taskDispatchTarget.disabled = busy;
    el.btnSubmitTaskFeedback.disabled = busy || !['running', 'dispatched', 'pending_test', 'done', 'failed'].includes((task.status || '').toLowerCase());
    el.btnTaskEdit.disabled = busy;
  }

  function taskDraftKey(kind, taskId) {
    return `aidelink_task_${kind}_${encodeURIComponent(state.currentProject)}::${encodeURIComponent(taskId)}`;
  }

  function readTaskDraft(kind, taskId) {
    try { return localStorage.getItem(taskDraftKey(kind, taskId)); } catch (_) { return null; }
  }

  function saveTaskDraft(kind, input) {
    if (!state.activeTaskId) return;
    try {
      const key = taskDraftKey(kind, state.activeTaskId);
      if (input.value || kind === 'edit') localStorage.setItem(key, input.value);
      else localStorage.removeItem(key);
    } catch (_) {}
  }

  async function refreshTaskDetail() {
    const taskId = state.activeTaskId;
    if (!taskId) return;
    const token = ++state.detailRequestToken;
    const project = state.currentProject;
    const valid = () => token === state.detailRequestToken && state.activeTaskId === taskId && state.currentProject === project;
    const historyRead = loadHistory();
    try {
      const res = await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`);
      const data = await res.json();
      if (!valid()) return;
      if (!res.ok || !(data.ok || data.success) || !data.task) throw new Error(data.message || `HTTP ${res.status}`);
      renderTaskDetail(data.task);
      el.taskDetailError.hidden = true;
    } catch (err) {
      if (valid()) {
        el.taskDetailError.textContent = `详情刷新失败，保留原内容与输入：${err.message}`;
        el.taskDetailError.hidden = false;
      }
    }
    await historyRead;
  }

  async function saveTaskEdit() {
    const task = state.activeTask;
    if (!task || !canEditTask(task) || state.activeTaskWriteIds.has(task.task_id) || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    const text = el.taskEditText.value;
    if (!text.trim()) return;
    const key = taskDraftKey('edit', task.task_id);
    state.activeTaskWriteIds.add(task.task_id);
    updateInputActionState();
    try {
      const res = await apiFetch('/api/tasks/edit', { method: 'POST', body: JSON.stringify({ task_id: task.task_id, message: text.trim() }) });
      const data = await res.json();
      if (!res.ok || !(data.ok || data.success)) throw new Error(data.message || `HTTP ${res.status}`);
      try { if (localStorage.getItem(key) === text) localStorage.removeItem(key); } catch (_) {}
      if (state.activeTaskId === task.task_id && el.taskEditText.value === text) el.taskEditSection.hidden = true;
      showNotice('任务已保存并退回待派发，请选择 IDE 后派发。');
      await loadTasks();
      if (state.activeTaskId === task.task_id) await refreshTaskDetail();
    } catch (err) {
      showNotice(`修改未确认，已保留输入，请刷新确认后再重试：${err.message}`);
    } finally {
      state.activeTaskWriteIds.delete(task.task_id);
      updateInputActionState();
    }
  }

  async function deleteTask() {
    const taskId = state.activeTaskId;
    if (!taskId || state.activeTaskWriteIds.has(taskId) || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    if (!window.confirm('删除这条任务？删除任务记录不会自动终止 IDE 中的执行。')) return;
    state.activeTaskWriteIds.add(taskId);
    updateInputActionState();
    try {
      const res = await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
      const data = await res.json();
      if (!res.ok || !(data.ok || data.success)) throw new Error(data.message || `HTTP ${res.status}`);
      if (state.activeTaskId === taskId) closeTaskDetail();
      state.tasks = state.tasks.filter(task => task.task_id !== taskId);
      renderTasks();
      showNotice('任务已删除。');
      await loadTasks();
    } catch (err) {
      showNotice(`删除未确认，请刷新任务确认后再重试：${err.message}`);
    } finally {
      state.activeTaskWriteIds.delete(taskId);
      updateInputActionState();
    }
  }

  function closeTaskDetail() {
    state.activeTaskId = null;
    state.activeTask = null;
    state.detailRequestToken += 1;
    state.isDetailOpen = false;
    if (el.taskDetailDialog) el.taskDetailDialog.hidden = true;
    updateScreenshotPauseState();
  }

  async function submitTaskFeedback() {
    if (!state.activeTaskId || !el.taskFeedbackInput || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    if (el.btnSubmitTaskFeedback.disabled) return;
    const taskId = state.activeTaskId;
    const text = el.taskFeedbackInput.value.trim();
    if (!text) return;
    if (state.activeTaskWriteIds.has(taskId)) return;
    state.activeTaskWriteIds.add(taskId);
    updateInputActionState();
    if (el.btnSubmitTaskFeedback) el.btnSubmitTaskFeedback.disabled = true;

    try {
      const res = await apiFetch('/api/tasks/feedback', {
        method: 'POST',
        body: JSON.stringify({
          task_id: taskId,
          feedback: text,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && (data.ok || data.success)) {
        if (state.activeTaskId === taskId && el.taskFeedbackInput.value.trim() === text) {
          el.taskFeedbackInput.value = '';
          saveTaskDraft('feedback', el.taskFeedbackInput);
        }
        await loadTasks();
        if (state.activeTaskId === taskId) await refreshTaskDetail();
        showNotice('反馈已提交，请在任务详情查看更新。');
      } else {
        showNotice(`发送反馈失败：${data.message || `HTTP ${res.status}`}`);
      }
    } catch (err) {
      showNotice('反馈结果不确定。请刷新任务详情确认后再决定是否重试。');
    } finally {
      state.activeTaskWriteIds.delete(taskId);
      updateInputActionState();
      if (state.activeTaskId === taskId) updateTaskActionState();
    }
  }

  // --- Input Actions (Send Message & Save Task) ---
  async function sendMessage() {
    if (!el.chatInput || state.isInputWriteBusy || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    if (composer?.hasBlockedAttachments()) { showNotice('请先完成附件上传，或移除未上传的附件。'); return; }
    const snapshot = inputOriginSnapshot(el.chatInput.value);
    if (!snapshot.text) return;

    if (!snapshot.target) {
      showNotice('请先在上方选择或启动桌面 IDE');
      return;
    }

    setInputWriteBusy(true, 'send');

    try {
      const res = await apiFetch('/send', {
        method: 'POST',
        body: JSON.stringify({
          text: snapshot.text,
          target: snapshot.target,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        clearDraftIfUnchanged(snapshot);
        showNotice('已发送到 IDE。执行结果请查看截图或任务反馈。');
        loadHistory();
      } else {
        showNotice(`发送未确认，草稿已保留。请刷新确认是否已送达后再决定是否重试：${data.raw || data.message || `HTTP ${res.status}`}`);
      }
    } catch (err) {
      showNotice('发送结果不确定，草稿已保留。请刷新确认是否已送达后再决定是否重试。');
    } finally {
      setInputWriteBusy(false);
    }
  }

  async function createTaskFromInput() {
    if (!navigator.onLine || !state.isOnline) { composer?.saveOfflineTask(); return; }
    if (!el.chatInput || state.isInputWriteBusy || state.isIdeOperationBusy || state.isBatchWriteBusy || state.isOfflineImportBusy || state.isSwitchingProject) return;
    if (composer?.hasBlockedAttachments()) { showNotice('请先完成附件上传，或移除未上传的附件。'); return; }
    const snapshot = inputOriginSnapshot(el.chatInput.value);
    if (!snapshot.text) {
      showNotice('请在输入框中输入任务内容');
      return;
    }

    if (!snapshot.target) {
      showNotice('请先在上方选择或启动桌面 IDE');
      return;
    }

    setInputWriteBusy(true, 'create');

    try {
      const res = await apiFetch('/api/tasks/create', {
        method: 'POST',
        body: JSON.stringify({
          text: snapshot.text,
          target_ide: snapshot.target,
          auto_dispatch: false, // Explicit draft creation
          source: 'app',
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (res.ok && (data.ok || data.success)) {
        clearDraftIfUnchanged(snapshot);
        showNotice('任务已保存，待你选择 IDE 后派发。');
        setWorkspaceView('tasks');
        // Switch to 'draft' tab and reload tasks
        state.tasksTab = 'draft';
        updateTaskTabUI();
        await loadTasks();
      } else {
        showNotice(`草稿创建未确认，输入已保留。请刷新任务列表确认是否已创建后再决定是否重试：${data.message || `HTTP ${res.status}`}`);
      }
    } catch (err) {
      showNotice('草稿创建结果不确定，输入已保留。请刷新任务列表确认是否已创建后再决定是否重试。');
    } finally {
      setInputWriteBusy(false);
    }
  }

  function updateTaskTabUI() {
    el.taskTabButtons.forEach((btn) => {
      const isTarget = btn.getAttribute('data-tab') === state.tasksTab;
      btn.classList.toggle('active', isTarget);
      btn.setAttribute('aria-selected', isTarget ? 'true' : 'false');
    });
    renderTasks();
  }

  // --- Background / Foreground Lifecycle & Polling ---
  function startPolling() {
    stopPolling();
    if (state.requiresPairing) return;
    state.screenshotPollingStarted = true;
    // Low-frequency serial background refresh (every 5 seconds)
    state.taskPollTimer = setInterval(() => {
      if (document.hidden) return;
      if (!state.projectsLoaded) loadProjects();
      loadTasks();
      loadDesktopIdes();
      if (state.workspaceView === 'history' || state.isDetailOpen) loadHistory();
    }, 5000);

    updateScreenshotPauseState();
    scheduleScreenshotRefresh();
  }

  function stopPolling() {
    state.screenshotPollingStarted = false;
    if (state.taskPollTimer) {
      clearInterval(state.taskPollTimer);
      state.taskPollTimer = null;
    }
    if (state.screenshotTimer) {
      clearTimeout(state.screenshotTimer);
      state.screenshotTimer = null;
    }
  }

  // --- Service Worker & PWA Registration ---
  async function initServiceWorker() {
    if (el.settingsBridgeOrigin) {
      el.settingsBridgeOrigin.textContent = window.location.origin;
    }

    if (!window.isSecureContext) {
      if (el.settingsSwState) {
        el.settingsSwState.textContent = 'HTTP 局域网访问（离线缓存需 HTTPS）';
        el.settingsSwState.className = 'status-tag';
      }
      return;
    }

    if ('serviceWorker' in navigator) {
      try {
        if (el.settingsSwState) {
          el.settingsSwState.textContent = '离线页面缓存安装中…';
          el.settingsSwState.className = 'status-tag';
        }
        const registration = await navigator.serviceWorker.register('/mobile/sw.js', { scope: '/mobile/' });
        const activateUpdate = () => registration.waiting?.postMessage({ type: 'SKIP_WAITING' });
        registration.addEventListener?.('updatefound', () => {
          const installing = registration.installing;
          installing?.addEventListener('statechange', () => {
            if (installing.state === 'installed') activateUpdate();
          });
        });
        activateUpdate(); // Activate the fully cached shell without reloading or losing input.
        let activeRegistration = registration;
        if (!registration.active) {
          activeRegistration = await navigator.serviceWorker.ready;
        }
        if (!activeRegistration?.active || !activeRegistration.scope.endsWith('/mobile/')) {
          throw new Error('缓存尚未激活');
        }
        if (el.settingsSwState) {
          el.settingsSwState.textContent = '离线页面缓存已启用 (PWA)';
          el.settingsSwState.className = 'status-tag success';
        }
      } catch (err) {
        if (el.settingsSwState) {
          el.settingsSwState.textContent = '注册未完成: ' + err.message;
          el.settingsSwState.className = 'status-tag error';
        }
      }
    } else {
      if (el.settingsSwState) {
        el.settingsSwState.textContent = '浏览器不支持 ServiceWorker';
      }
    }
  }

  // --- Event Bindings ---
  function bindEvents() {
    window.addEventListener('aidelink:paired', async () => {
      state.requiresPairing = false;
      setConnectionStatus(true);
      // Read status only; failed sends and offline drafts require a new user action.
      await Promise.allSettled([loadProjects(), loadDesktopIdes()]);
      restoreCurrentDraft();
      await loadTasks();
      startPolling();
      updateInputActionState();
    });
    window.addEventListener('offline', () => { setConnectionStatus(false); stopPolling(); updateInputActionState(); updateScreenshotPauseState(); });
    window.addEventListener('online', async () => {
      await Promise.allSettled([loadProjects(), loadDesktopIdes()]);
      restoreCurrentDraft(); loadTasks(); startPolling();
    });
    syncVisualViewport();
    window.addEventListener('resize', syncVisualViewport, { passive: true });
    window.visualViewport?.addEventListener('resize', syncVisualViewport, { passive: true });
    window.visualViewport?.addEventListener('scroll', syncVisualViewport, { passive: true });

    ['pointerdown', 'touchstart', 'click', 'keydown', 'input', 'scroll'].forEach((eventName) => {
      document.addEventListener(eventName, markScreenshotInteraction, { passive: true, capture: true });
    });

    // IDE Select
    el.ideSelect?.addEventListener('change', (e) => {
      switchTarget(e.target.value);
    });
    el.btnLaunchIde?.addEventListener('click', launchSelectedIde);
    el.btnIdeTools.addEventListener('click', openIdeTools);
    el.btnCloseIdeTools.addEventListener('click', closeIdeTools);
    el.ideToolsDialog.addEventListener('click', (event) => { if (event.target === el.ideToolsDialog) closeIdeTools(); });
    el.btnToolsLaunch.addEventListener('click', launchSelectedIde);
    el.btnToolsRefresh.addEventListener('click', loadDesktopIdes);
    el.btnDismissNotice.addEventListener('click', () => { el.mobileNotice.hidden = true; syncVisualViewport(); });

    // Settings modal open/close
    el.btnOpenSettings?.addEventListener('click', openSettings);
    el.btnProjectBadge?.addEventListener('click', openSettings);
    el.btnCloseSettings?.addEventListener('click', closeSettings);
    el.settingsDialog?.addEventListener('click', (e) => {
      if (e.target === el.settingsDialog) closeSettings();
    });

    // Screenshot actions
    el.btnRefreshScreenshot?.addEventListener('click', () => refreshScreenshot({ manual: true }));
    el.btnMonitorSize?.addEventListener('click', toggleMonitorSize);
    el.btnEnlargeScreenshot?.addEventListener('click', openLightbox);
    el.screenshotImg?.addEventListener('click', openLightbox);
    el.screenshotImg?.addEventListener('load', syncVisualViewport);
    el.btnCloseLightbox?.addEventListener('click', closeLightbox);
    el.screenshotLightboxDialog?.addEventListener('click', (e) => {
      if (e.target === el.screenshotLightboxDialog) closeLightbox();
    });

    // Tasks Tabs
    el.taskTabButtons.forEach((btn) => {
      btn.addEventListener('click', () => {
        const tab = btn.getAttribute('data-tab');
        if (tab) {
          state.tasksTab = tab;
          updateTaskTabUI();
        }
      });
    });

    el.btnRefreshTasks?.addEventListener('click', () => loadTasks());
    el.workspaceView.querySelectorAll('[data-view]').forEach((button) => {
      button.addEventListener('click', () => setWorkspaceView(button.dataset.view));
    });
    el.btnRefreshHistory.addEventListener('click', loadHistory);
    el.taskSearch.addEventListener('input', () => { state.taskSearch = el.taskSearch.value; renderTasks(); });
    el.taskIdeFilter.addEventListener('change', () => { state.taskIdeFilter = el.taskIdeFilter.value; renderTasks(); });

    // Input actions
    el.btnSend?.addEventListener('click', sendMessage);
    el.btnSendTask?.addEventListener('click', createTaskFromInput);
    el.chatInput?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        sendMessage();
      }
    });
    el.chatInput?.addEventListener('input', () => {
      saveCurrentDraft();
      resizeChatInput();
    });

    // Task Detail
    el.btnCloseTaskDetail?.addEventListener('click', closeTaskDetail);
    el.taskDetailDialog?.addEventListener('click', (e) => {
      if (e.target === el.taskDetailDialog) closeTaskDetail();
    });
    el.btnSubmitTaskFeedback?.addEventListener('click', submitTaskFeedback);
    el.btnRefreshTaskDetail.addEventListener('click', refreshTaskDetail);
    el.btnTaskEdit.addEventListener('click', () => {
      el.taskEditSection.hidden = false;
      if (readTaskDraft('edit', state.activeTaskId) === null) el.taskEditText.value = state.activeTask.text || state.activeTask.message || '';
      updateTaskActionState();
      el.taskEditText.focus();
    });
    el.taskEditText.addEventListener('input', () => { saveTaskDraft('edit', el.taskEditText); updateTaskActionState(); });
    el.taskFeedbackInput.addEventListener('input', () => saveTaskDraft('feedback', el.taskFeedbackInput));
    el.taskDispatchTarget.addEventListener('change', updateTaskActionState);
    el.btnTaskSaveEdit.addEventListener('click', saveTaskEdit);
    el.btnTaskDelete.addEventListener('click', deleteTask);
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (state.isComposerOpen) composer.close();
      else if (state.isDetailOpen) closeTaskDetail();
      else if (state.isSettingsOpen) closeSettings();
      else if (state.isBatchDialogOpen) batch?.closeDialog();
      else if (state.isIdeToolsOpen) closeIdeTools();
      else if (state.isLightboxOpen) closeLightbox();
    });

    // Settings recheck
    el.btnRecheckConnection?.addEventListener('click', async () => {
      try {
        const res = await apiFetch('/ping');
        if (res.ok) {
          await Promise.allSettled([loadProjects(), loadDesktopIdes()]);
          restoreCurrentDraft(); await loadTasks(); startPolling(); updateInputActionState();
        }
        showNotice(res.ok ? '服务通信正常！' : '响应异常');
      } catch (err) {
        showNotice('无法连接到服务，请确认电脑处于开机及局域网同一网络下');
      }
    });

    // Visibility change
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        stopPolling();
        updateScreenshotPauseState();
      } else {
        loadProjects().then(() => loadTasks());
        loadDesktopIdes();
        updateScreenshotPauseState();
        startPolling();
      }
    });
  }

  // --- App Initialization ---
  async function init() {
    initElements();
    composer = window.createMobileComposer({ state, el, apiFetch, saveCurrentDraft, resizeChatInput,
      syncVisualViewport, showNotice, hasActiveWrite, updateInputActionState, updateScreenshotPauseState, loadTasks });
    ideTools = window.createMobileTools({ state, apiFetch, hasActiveWrite, updateInputActionState,
      loadDesktopIdes, closeIdeTools });
    batch = window.createMobileBatch({ state, apiFetch, hasActiveWrite, renderTasks, loadTasks,
      updateInputActionState, syncVisualViewport, updateScreenshotPauseState, showNotice });
    restoreMobileContext();
    initMobilePreferences();
    bindEvents();

    await Promise.allSettled([
      loadProjects(),
      loadDesktopIdes(),
    ]);

    restoreCurrentDraft();
    resizeChatInput();
    await loadTasks();

    if (state.currentTarget) {
      refreshScreenshot();
    }

    initServiceWorker();
    startPolling();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // Expose test harness for automated testing & validation
  window.__AideLinkMobileTestHarness = {
    state,
    loadProjects,
    selectProject,
    loadDesktopIdes,
    switchTarget,
    launchSelectedIde,
    sendMessage,
    createTaskFromInput,
    loadTasks,
    dispatchTask,
    completeTask,
    getDraftKey,
    saveCurrentDraft,
    restoreCurrentDraft,
    matchesTaskTab,
    refreshScreenshot,
    markScreenshotInteraction,
    updateScreenshotPauseState,
    stopPolling,
    taskStatusLabel,
    resolveConcreteTaskTarget,
    openSettings,
    closeSettings,
    syncVisualViewport,
    toggleMonitorSize,
  };
})();
