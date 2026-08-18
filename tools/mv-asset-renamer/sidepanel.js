// MV Asset Renamer — Side Panel Script

(function () {
  "use strict";

  let queue = [];
  let activeIndex = -1;
  let currentFilter = "all";
  let importVisible = true;

  const DEFAULT_SETTINGS = {
    enabled: true,
    autoAdvance: true,
    subfolder: "MV_Assets",
  };

  const $ = (id) => document.getElementById(id);

  // ------------------------------------------------------------
  // 数据持久化
  // ------------------------------------------------------------
  function loadState() {
    chrome.storage.local.get(["mvQueue", "mvActiveIndex", "mvSettings"], (data) => {
      queue = Array.isArray(data.mvQueue) ? data.mvQueue : [];
      activeIndex = typeof data.mvActiveIndex === "number" ? data.mvActiveIndex : -1;
      
      const s = Object.assign({}, DEFAULT_SETTINGS, data.mvSettings || {});
      $("chkEnabled").checked = !!s.enabled;
      $("chkAutoAdvance").checked = !!s.autoAdvance;
      $("chkSubfolder").checked = !!s.subfolder;

      if (queue.length > 0) {
        importVisible = false;
        $("importSection").style.display = "none";
      }

      // 如果没有选中的 activeIndex，自动选择第一个未完成项
      if (activeIndex === -1 && queue.length > 0) {
        activeIndex = queue.findIndex((it) => !it.completed);
        saveActiveIndex();
      }

      render();
    });
  }

  function saveQueue() {
    chrome.storage.local.set({ mvQueue: queue });
  }

  function saveActiveIndex() {
    chrome.storage.local.set({ mvActiveIndex: activeIndex });
  }

  function saveSettings() {
    const s = {
      enabled: $("chkEnabled").checked,
      autoAdvance: $("chkAutoAdvance").checked,
      subfolder: $("chkSubfolder").checked ? "MV_Assets" : "",
    };
    chrome.storage.local.set({ mvSettings: s });
  }

  // ------------------------------------------------------------
  // 智能文本解析器
  // ------------------------------------------------------------
  function parseInputText(text) {
    if (!text || !text.trim()) return [];
    const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const results = [];

    for (let i = 0; i < lines.length; i++) {
      let line = lines[i];

      // 1. 去除列表前缀 (- / * / 1. / 1、/ #### )
      line = line.replace(/^[-*•\d+.\s#]+/, "").trim();

      // 2. 匹配 [MV:xxx] 或 [IMG:xxx] 或 【xxx】
      const tagMatch = line.match(/^\[(?:MV|IMG|FILENAME|SCENE)\s*[:：]\s*([a-zA-Z0-9_\u4e00-\u9fa5\-]+)\](.*)/i) ||
                       line.match(/^【([a-zA-Z0-9_\u4e00-\u9fa5\-]+)】(.*)/);
      if (tagMatch) {
        const name = tagMatch[1].trim();
        const prompt = (tagMatch[2] || "").trim().replace(/^[:：\-—]\s*/, "");
        if (name) {
          results.push({ id: Date.now() + "_" + i, name, prompt, completed: false });
          continue;
        }
      }

      // 3. 匹配冒号或破折号分隔格式： "01_清晨出发: 提示词描述..."
      const splitMatch = line.match(/^([a-zA-Z0-9_\u4e00-\u9fa5\-]+)\s*[:：\-—]\s*(.+)$/);
      if (splitMatch) {
        const name = splitMatch[1].trim();
        const prompt = splitMatch[2].trim();
        if (name) {
          results.push({ id: Date.now() + "_" + i, name, prompt, completed: false });
          continue;
        }
      }

      // 4. 纯文件名一行
      const cleanName = line.replace(/[\\/:*?"<>|]/g, "_").trim();
      if (cleanName) {
        results.push({ id: Date.now() + "_" + i, name: cleanName, prompt: "", completed: false });
      }
    }

    return results;
  }

  // ------------------------------------------------------------
  // 渲染界面
  // ------------------------------------------------------------
  function render() {
    renderActiveBanner();
    renderProgress();
    renderTabs();
    renderList();
  }

  function renderActiveBanner() {
    const bannerEl = $("activeBanner");
    const nameEl = $("activeName");

    if (activeIndex >= 0 && activeIndex < queue.length) {
      const activeItem = queue[activeIndex];
      nameEl.textContent = `${activeItem.name}`;
      bannerEl.style.borderColor = "#7c3aed";
    } else {
      const allDone = queue.length > 0 && queue.every((it) => it.completed);
      nameEl.textContent = allDone ? "🎉 全部素材已下载完成！" : "（未选择，点击下方选择）";
      bannerEl.style.borderColor = allDone ? "#238636" : "rgba(124, 58, 237, 0.5)";
    }
  }

  function renderProgress() {
    const total = queue.length;
    const completed = queue.filter((it) => it.completed).length;
    const percent = total > 0 ? Math.round((completed / total) * 100) : 0;

    $("progressText").textContent = `进度：${completed} / ${total} 已完成 (${percent}%)`;
    $("totalCountText").textContent = `共 ${total} 个镜头`;
    $("progressFill").style.width = `${percent}%`;
  }

  function renderTabs() {
    const total = queue.length;
    const completed = queue.filter((it) => it.completed).length;
    const pending = total - completed;

    $("tabAll").textContent = `全部 (${total})`;
    $("tabPending").textContent = `待下载 (${pending})`;
    $("tabCompleted").textContent = `已完成 (${completed})`;
  }

  function renderList() {
    const container = $("listContainer");
    if (!queue.length) {
      container.innerHTML = `
        <div class="empty-state">
          <p>暂无素材镜头清单</p>
          <p style="font-size: 11px; margin-top: 6px;">点击上方「➕ 导入清单」粘贴 Agent 输出的镜头名称</p>
        </div>`;
      return;
    }

    const filtered = queue.map((item, idx) => ({ item, originalIndex: idx })).filter(({ item }) => {
      if (currentFilter === "pending") return !item.completed;
      if (currentFilter === "completed") return item.completed;
      return true;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state"><p>该筛选下无镜头条目</p></div>`;
      return;
    }

    container.innerHTML = filtered.map(({ item, originalIndex }) => {
      const isActive = originalIndex === activeIndex;
      const isCompleted = item.completed;
      const icon = isActive ? "🎯" : (isCompleted ? "✅" : "⏳");
      const cardClass = `item-card ${isActive ? "is-active" : ""} ${isCompleted ? "is-completed" : ""}`;

      return `
        <div class="${cardClass}" data-index="${originalIndex}">
          <div class="item-icon">${icon}</div>
          <div class="item-body">
            <div class="item-title">${escapeHtml(item.name)}</div>
            ${item.prompt ? `<div class="item-prompt" title="${escapeHtml(item.prompt)}">${escapeHtml(item.prompt)}</div>` : ""}
          </div>
          <div class="item-actions">
            ${item.prompt ? `<button class="btn btn-ghost btn-sm btn-copy-prompt" data-index="${originalIndex}" title="复制生图提示词">📋 复制</button>` : ""}
            <button class="btn btn-ghost btn-sm btn-toggle-done" data-index="${originalIndex}" title="标记为已完成/未完成">${isCompleted ? "↩️ 撤销" : "✓ 完成"}</button>
            <button class="btn btn-ghost btn-sm btn-delete" data-index="${originalIndex}" title="删除此条">×</button>
          </div>
        </div>
      `;
    }).join("");

    // 绑定事件
    container.querySelectorAll(".item-card").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        const idx = Number(card.dataset.index);
        setActive(idx);
      });
    });

    container.querySelectorAll(".btn-copy-prompt").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const idx = Number(btn.dataset.index);
        const p = queue[idx] && queue[idx].prompt;
        if (p) {
          await navigator.clipboard.writeText(p);
          const orig = btn.textContent;
          btn.textContent = "已复制!";
          setTimeout(() => (btn.textContent = orig), 1500);
        }
      });
    });

    container.querySelectorAll(".btn-toggle-done").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const idx = Number(btn.dataset.index);
        toggleCompleted(idx);
      });
    });

    container.querySelectorAll(".btn-delete").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const idx = Number(btn.dataset.index);
        deleteItem(idx);
      });
    });
  }

  function escapeHtml(str) {
    return String(str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  // ------------------------------------------------------------
  // 交互操作
  // ------------------------------------------------------------
  function setActive(index) {
    activeIndex = index;
    saveActiveIndex();
    render();
  }

  function toggleCompleted(index) {
    if (!queue[index]) return;
    queue[index].completed = !queue[index].completed;
    if (queue[index].completed) {
      queue[index].downloadedAt = Date.now();
      // 如果完成的是当前 active 项且开启了自动递进，自动激活下一个未完成
      if (index === activeIndex && $("chkAutoAdvance").checked) {
        const next = queue.findIndex((it, i) => i > index && !it.completed);
        activeIndex = next !== -1 ? next : queue.findIndex((it) => !it.completed);
        saveActiveIndex();
      }
    }
    saveQueue();
    render();
  }

  function deleteItem(index) {
    queue.splice(index, 1);
    if (activeIndex === index) {
      activeIndex = queue.findIndex((it) => !it.completed);
      saveActiveIndex();
    } else if (activeIndex > index) {
      activeIndex--;
      saveActiveIndex();
    }
    saveQueue();
    render();
  }

  function skipToNext() {
    if (!queue.length) return;
    let next = queue.findIndex((it, i) => i > activeIndex && !it.completed);
    if (next === -1) {
      next = queue.findIndex((it) => !it.completed);
    }
    if (next !== -1) {
      setActive(next);
    }
  }

  // ------------------------------------------------------------
  // 初始化与事件监听
  // ------------------------------------------------------------
  $("btnToggleImport").addEventListener("click", () => {
    importVisible = !importVisible;
    $("importSection").style.display = importVisible ? "block" : "none";
  });

  $("btnParseImport").addEventListener("click", () => {
    const text = $("textareaImport").value;
    const newItems = parseInputText(text);
    if (newItems.length > 0) {
      queue = queue.concat(newItems);
      $("textareaImport").value = "";
      importVisible = false;
      $("importSection").style.display = "none";
      if (activeIndex === -1) {
        activeIndex = queue.findIndex((it) => !it.completed);
        saveActiveIndex();
      }
      saveQueue();
      render();
    }
  });

  $("btnPasteClipboard").addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      $("textareaImport").value = text;
    } catch (e) {
      alert("读取剪贴板失败，请手动右键粘贴");
    }
  });

  $("btnClear").addEventListener("click", () => {
    if (confirm("确定要清空当前所有镜头清单吗？")) {
      queue = [];
      activeIndex = -1;
      saveQueue();
      saveActiveIndex();
      render();
    }
  });

  $("btnSkipNext").addEventListener("click", skipToNext);

  $("chkAutoAdvance").addEventListener("change", saveSettings);
  $("chkSubfolder").addEventListener("change", saveSettings);
  $("chkEnabled").addEventListener("change", saveSettings);

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      currentFilter = tab.dataset.filter;
      renderList();
    });
  });

  // 监听后台下载完成触发的更新
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === "QUEUE_UPDATED") {
      loadState();
    }
  });

  loadState();
})();
