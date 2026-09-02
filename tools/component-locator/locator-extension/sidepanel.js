(function () {
  "use strict";

  const SERVER = "http://localhost:5000";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

  let currentPlatformName = "unknown";
  let currentPlatformId = "custom";
  let activeTabUrl = "";
  let lastCalibratedTarget = null;
  let currentActiveTask = null;
  let lastCapturedVideoUrl = "";

  function displayCapturedVideo(videoSrc, info = {}) {
    if (!videoSrc) return;
    lastCapturedVideoUrl = videoSrc;
    const container = $("videoPreviewContainer");
    const videoEl = $("videoPreviewEl");
    const metaEl = $("videoPreviewMeta");
    if (!container || !videoEl) return;

    container.style.display = "flex";
    videoEl.src = videoSrc;
    if (metaEl) {
      const dim = info.width && info.height ? (info.width + "×" + info.height) : "已解析";
      const dur = info.duration ? (" · " + info.duration + "s") : "";
      const tag = info.isOri ? " [✨ 无水印原片]" : " [视频流]";
      metaEl.innerHTML = "<span style='font-weight:bold; color:#7ee787;'>" + esc(dim + dur + tag) + "</span><span style='color:#34d399;'>🟢 预览就绪</span>";
    }
  }
  let prepSteps = [];

  function renderPrepSteps() {
    const container = $("prepStepsContainer");
    if (!container) return;
    if (!prepSteps.length) {
      container.innerHTML = '<div style="color:#8b949e; font-size:11px; text-align:center; padding:8px;">暂无准备动作步骤，点击上方按钮添加</div>';
      return;
    }
    container.innerHTML = prepSteps.map((s, idx) => {
      const typeIcons = {
        click: "🖱️ 点击",
        select_option: "🔽 选择",
        sync_duration: "⏱️ 秒数",
        sync_ratio: "📐 画幅",
        wait: "⏳ 等待"
      };
      const icon = typeIcons[s.type] || "🔹 动作";
      const detail = s.text_match || s.value || s.selector || (s.wait_ms ? (s.wait_ms + "ms") : "");
      return '<div style="background:#161b22; border:1px solid #30363d; border-radius:5px; padding:6px 8px; display:flex; justify-content:space-between; align-items:center; font-size:11px;">' +
          '<div style="display:flex; align-items:center; gap:6px; overflow:hidden;">' +
            '<span style="font-weight:700; color:#58a6ff;">#' + (idx + 1) + '</span>' +
            '<span style="padding:1px 4px; border-radius:3px; background:#21262d; color:#a5d6ff; font-size:10px;">' + icon + '</span>' +
            (s.optional === true ? '<span style="padding:1px 4px; border-radius:3px; background:#3b2f14; color:#fbbf24; font-size:10px;">可选</span>' : '') +
            '<span style="color:#e6edf3; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="' + esc(detail) + '">' + esc(s.label || detail) + '</span>' +
          '</div>' +
          '<div style="display:flex; gap:4px; flex-shrink:0;">' +
            '<button class="btn-act btn-test-single-step" data-idx="' + idx + '" style="padding:2px 6px; font-size:10px;" title="单步测试此动作">⚡</button>' +
            '<button class="btn-act btn-delete-step" data-idx="' + idx + '" style="padding:2px 6px; font-size:10px; color:#f87171;" title="删除此步骤">🗑️</button>' +
          '</div>' +
        '</div>';
    }).join("");

    container.querySelectorAll(".btn-delete-step").forEach(btn => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const idx = Number(btn.dataset.idx);
        prepSteps.splice(idx, 1);
        renderPrepSteps();
      });
    });

    container.querySelectorAll(".btn-test-single-step").forEach(btn => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const idx = Number(btn.dataset.idx);
        const step = prepSteps[idx];
        const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
        if (!tab || !tab.id) return;
        chrome.tabs.sendMessage(tab.id, { type: "EXECUTE_PREP_STEPS", steps: [step], durationSec: 5, ratio: "16:9" }, (res) => {
          if (res && res.ok) alert("✅ 步骤 #" + (idx + 1) + " 执行成功: " + (res.results?.[0]?.message || "完成"));
          else alert("❌ 步骤 #" + (idx + 1) + " 执行失败: " + ((res && res.error) || "未找到目标"));
        });
      });
    });
  }

  // 视图切换
  const paneDispatch = $("paneDispatch");
  const paneSettings = $("paneSettings");
  $("btnOpenSettings").addEventListener("click", () => {
    paneDispatch.classList.remove("active");
    paneSettings.classList.add("active");
      async function ensureTabScriptReady(tabId, tabUrl) {
    if (!tabId) return false;
    const isAlive = await new Promise((resolve) => {
      chrome.tabs.sendMessage(tabId, { type: "PING" }, (res) => {
        if (chrome.runtime.lastError || !res || !res.ok) {
          resolve(false);
        } else {
          resolve(true);
        }
      });
    });
    if (isAlive) return true;

    if (chrome.scripting) {
      try {
        await chrome.scripting.insertCSS({ target: { tabId }, files: ["content.css"] }).catch(() => {});
        await chrome.scripting.executeScript({
          target: { tabId },
          files: ["aidelink-task-package-parser.js", "content.js"]
        });
        const url = tabUrl || activeTabUrl || "";
        if (url.includes("doubao.com") || url.includes("dola.com")) {
          await chrome.scripting.executeScript({
            target: { tabId },
            files: ["doubao-inject.js"],
            world: "MAIN"
          }).catch(() => {});
        }
        await new Promise((r) => setTimeout(r, 150));
        return true;
      } catch (err) {
        console.warn("[AideLink] 动态热注入异常:", err);
      }
    }
    return false;
  }

  detectActiveTabPlatform();
    loadExistingPlatformRule();
  });
  $("btnBackToDispatch").addEventListener("click", () => {
    paneSettings.classList.remove("active");
    paneDispatch.classList.add("active");
    loadMediaTasks();
  });

  $("btnRefreshTasks").addEventListener("click", () => loadMediaTasks());

  async function detectActiveTabPlatform() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.url) return;
    activeTabUrl = tab.url;
    const url = tab.url.toLowerCase();
    if (url.includes("jimeng.jianying.com")) { currentPlatformName = "即梦 AI (国内版)"; currentPlatformId = "jimeng"; }
    else if (url.includes("dreamina.capcut.com")) { currentPlatformName = "Dreamina (即梦国际版)"; currentPlatformId = "dreamina"; }
    else if (url.includes("labs.google/fx") || url.includes("flow")) { currentPlatformName = "Google Flow"; currentPlatformId = "flow"; }
    else if (url.includes("pixverse.ai")) { currentPlatformName = "PixVerse AI"; currentPlatformId = "pixverse"; }
    else if (url.includes("doubao.com")) { currentPlatformName = "豆包 AI (视频生成)"; currentPlatformId = "doubao"; }
    else if (url.includes("dola.com")) { currentPlatformName = "Dola AI"; currentPlatformId = "dola"; }
    else if (url.includes("gemini.google.com")) { currentPlatformName = "Google Gemini"; currentPlatformId = "gemini"; }
    else {
      try {
        const host = new URL(tab.url).hostname;
        currentPlatformName = host;
        currentPlatformId = "auto_" + host.replace(/[^a-z0-9_-]+/gi, "_");
      } catch (_) {
        currentPlatformName = "当前网页";
        currentPlatformId = "custom";
      }
    }
    $("detectedPlatformText").textContent = "🌐 " + currentPlatformName;
  }

    async function ensureTabScriptReady(tabId, tabUrl) {
    if (!tabId) return false;
    const isAlive = await new Promise((resolve) => {
      chrome.tabs.sendMessage(tabId, { type: "PING" }, (res) => {
        if (chrome.runtime.lastError || !res || !res.ok) {
          resolve(false);
        } else {
          resolve(true);
        }
      });
    });
    if (isAlive) return true;

    if (chrome.scripting) {
      try {
        await chrome.scripting.insertCSS({ target: { tabId }, files: ["content.css"] }).catch(() => {});
        await chrome.scripting.executeScript({
          target: { tabId },
          files: ["aidelink-task-package-parser.js", "content.js"]
        });
        const url = tabUrl || activeTabUrl || "";
        if (url.includes("doubao.com") || url.includes("dola.com")) {
          await chrome.scripting.executeScript({
            target: { tabId },
            files: ["doubao-inject.js"],
            world: "MAIN"
          }).catch(() => {});
        }
        await new Promise((r) => setTimeout(r, 150));
        return true;
      } catch (err) {
        console.warn("[AideLink] 动态热注入异常:", err);
      }
    }
    return false;
  }

  detectActiveTabPlatform();
  loadMediaTasks();
  sniffVideosOnPage();

  // 加载已保存的平台规则预填表单
  async function loadExistingPlatformRule() {
    try {
      const res = await fetch(SERVER + "/api/web-platform-rules");
      if (!res.ok) return;
      const data = await res.json();
      const rule = data.rules && data.rules[currentPlatformId];
      if (rule) {
        if (rule.mode && $("ruleHarvestMode")) $("ruleHarvestMode").value = rule.mode;
        if (rule.video_selectors && $("ruleVideoSelectors")) $("ruleVideoSelectors").value = rule.video_selectors.join("\n");
        if (rule.download_selectors && $("ruleDownloadSelectors")) $("ruleDownloadSelectors").value = rule.download_selectors.join("\n");
      }

      // 从当前平台账号中加载已配置的动作序列
      const tRes = await fetch(SERVER + "/api/floating-window/bootstrap");
      if (tRes.ok) {
        const tData = await tRes.json();
        const targets = tData.targets || [];
        const matched = targets.find(t => (t.platform_config_id || t.platform_id) === currentPlatformId);
        if (matched) {
          lastCalibratedTarget = matched;
          if (Array.isArray(matched.steps) && matched.steps.length > 0) {
            prepSteps = matched.steps;
          } else if (matched.page_prepare_mode_label) {
            prepSteps = [{
              id: "step_mode",
              type: "click",
              label: "点击「" + matched.page_prepare_mode_label + "」",
              text_match: matched.page_prepare_mode_label,
              selector: matched.page_prepare_mode_selector || "",
              wait_ms: matched.page_prepare_wait_ms || 800,
              optional: currentPlatformId === "doubao" || currentPlatformId === "dola"
            }];
          } else if (currentPlatformId === "doubao" || currentPlatformId === "dola") {
            prepSteps = [{
              id: "step_doubao_def",
              type: "click",
              label: "点击「视频生成」",
              text_match: "视频生成",
              selector: "button[data-skill-id='skill_bar_button_17']",
              wait_ms: 800,
              optional: true
            }];
          }
          renderPrepSteps();
        } else if (currentPlatformId === "doubao" || currentPlatformId === "dola") {
          prepSteps = [{
            id: "step_doubao_def",
            type: "click",
            label: "点击「视频生成」",
            text_match: "视频生成",
            selector: "button[data-skill-id='skill_bar_button_17']",
            wait_ms: 800,
            optional: true
          }];
          renderPrepSteps();
        }
      }
    } catch (_) {}
  }

  // 加载待派发分镜
  async function loadMediaTasks() {
    $("shotCardList").innerHTML = '<div class="empty">正在拉取创作控制台分镜队列...</div>';
    try {
      const res = await fetch(SERVER + "/api/floating-window/bootstrap");
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      $("serverStatusPill").textContent = "● 连接正常";
      $("serverStatusPill").className = "status-pill online";

      const allTasks = data.tasks || [];
      const shotTasks = allTasks.filter(t => t.task_type === "media_shot" || (t.metadata && t.metadata.task_type === "media_shot"));
      $("taskCountText").textContent = shotTasks.length + " 个待派发";
      if (!currentActiveTask && shotTasks.length > 0) {
        currentActiveTask = shotTasks[0];
      }

      if (!shotTasks.length) {
        $("shotCardList").innerHTML = '<div class="empty">暂无待派发的分镜任务。<br><span style="font-size:11px;color:#6e7681;">在控制台生成分镜或派发到 AideLink 后即可在此一键填入。</span></div>';
        return;
      }

      $("shotCardList").innerHTML = shotTasks.map((t, idx) => {
        const meta = t.metadata || {};
        const title = t.title || ("Shot #" + (idx + 1));
        const dialogue = t.dialogue || meta.dialogue || "";
        const prompt = t.prompt || meta.prompt || "";
        const imagePath = t.image_path || meta.image_path || "";
        const imagePaths = Array.isArray(meta.image_paths) ? meta.image_paths : (imagePath ? [imagePath] : []);
        const taskId = t.id || t.task_id || "";

        return '<div class="media-card" data-task-id="' + esc(taskId) + '">' +
            '<div class="media-card-header">' +
              '<span class="media-card-title">' + esc(title) + '</span>' +
              '<span class="media-card-badge">#' + (idx + 1) + '</span>' +
            '</div>' +
            (imagePaths.length > 0 ? (
              '<div class="media-card-images">' +
                imagePaths.map(p => '<img src="' + SERVER + '/api/media/preview?path=' + encodeURIComponent(p) + '" class="media-thumb" title="' + esc(p) + '" data-path="' + esc(p) + '">').join('') +
              '</div>'
            ) : '') +
            (dialogue ? '<div class="media-card-dialogue">💬 ' + esc(dialogue) + '</div>' : '') +
            (prompt ? '<div class="media-card-prompt">' + esc(prompt) + '</div>' : '') +
            '<div class="media-card-actions">' +
              '<button class="btn-act primary btn-inject-all" data-prompt="' + esc(prompt) + '" data-imgs="' + esc(JSON.stringify(imagePaths)) + '">🚀 一键填入网页</button>' +
              (imagePaths.length > 0 ? '<button class="btn-act btn-copy-img" data-img="' + esc(imagePaths[0]) + '">🖼️ 复制图片</button>' : '') +
              (prompt ? '<button class="btn-act btn-copy-prompt" data-prompt="' + esc(prompt) + '">📝 复制Prompt</button>' : '') +
              '<button class="btn-act success btn-done-task" data-id="' + esc(taskId) + '">✅ 完成</button>' + '<button class="btn-act btn-delete-task" data-id="' + esc(taskId) + '" style="color:#f87171; border-color:#7f1d1d;" title="删除此分镜">🗑️ 删除</button>' +
            '</div>' +
          '</div>';
      }).join("");

      // 绑定一键填入网页按钮
      document.querySelectorAll(".btn-inject-all").forEach(btn => {
        btn.addEventListener("click", async () => {
          const cardEl = btn.closest(".media-card");
          const taskId = cardEl ? cardEl.dataset.taskId : "";
          const foundTask = shotTasks.find(t => (t.id || t.task_id) === taskId);
          if (foundTask) currentActiveTask = foundTask;
          const prompt = btn.dataset.prompt;
          const imgs = JSON.parse(btn.dataset.imgs || "[]");
          const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
          if (!tab || !tab.id) return;

          btn.textContent = "⏳ 正在注入...";
          // 自动监听需要知道“当前生成结果属于哪一个分镜”。把用户刚选中的
          // 分镜上下文按标签页保存到后台，侧边栏关闭后仍能准确入库。
          try {
            await chrome.runtime.sendMessage({ type: "SET_ACTIVE_MEDIA_TASK", task: foundTask });
          } catch (_) {}
          await ensureTabScriptReady(tab.id, tab.url);
          chrome.tabs.sendMessage(tab.id, {
            type: "FILL_PROMPT_TO_PAGE",
            prompt: prompt,
            images: imgs,
            prepSteps: prepSteps,
            durationSec: 5,
            ratio: "16:9"
          }, (res) => {
            if (chrome.runtime.lastError || !res || !res.ok) {
              btn.textContent = "❌ 注入失败";
              setTimeout(() => btn.textContent = "🚀 一键填入网页", 2000);
            } else {
              btn.textContent = "✅ 已填入输入框";
              setTimeout(() => btn.textContent = "🚀 一键填入网页", 2000);
            }
          });
        });
      });

      // 复制图片
      document.querySelectorAll(".btn-copy-img").forEach(btn => {
        btn.addEventListener("click", async () => {
          const p = btn.dataset.img;
          try {
            const r = await fetch(SERVER + "/api/media/copy-image", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ image_path: p })
            });
            const d = await r.json();
            if (d.ok) btn.textContent = "✅ 图片已复制";
            else btn.textContent = "❌ 复制失败";
            setTimeout(() => btn.textContent = "🖼️ 复制图片", 1500);
          } catch (_) {
            btn.textContent = "❌ 服务异常";
          }
        });
      });

      // 复制 Prompt
      document.querySelectorAll(".btn-copy-prompt").forEach(btn => {
        btn.addEventListener("click", async () => {
          await navigator.clipboard.writeText(btn.dataset.prompt);
          btn.textContent = "✅ 已复制";
          setTimeout(() => btn.textContent = "📝 复制Prompt", 1500);
        });
      });

      // 标记完成
      document.querySelectorAll(".btn-done-task").forEach(btn => {
        btn.addEventListener("click", async () => {
          const id = btn.dataset.id;
          try {
            await fetch(SERVER + "/api/tasks/" + encodeURIComponent(id) + "/complete", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ summary: "分镜视频已在网页生成完成" })
            });
            loadMediaTasks();
          } catch (_) {}
        });
      });

      // 删除单条分镜任务
      document.querySelectorAll(".btn-delete-task").forEach(btn => {
        btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const id = btn.dataset.id;
          if (!id) return;
          try {
            await fetch(SERVER + "/api/tasks/" + encodeURIComponent(id), { method: "DELETE" });
            loadMediaTasks();
          } catch (_) {}
        });
      });

    } catch (e) {
      $("serverStatusPill").textContent = "● 未连接 AideLink";
      $("serverStatusPill").className = "status-pill offline";
      $("shotCardList").innerHTML = '<div class="empty">无法连接 AideLink 后台 (' + e.message + ')<br>请确认本地服务已启动。</div>';
    }
  }

  // 嗅探当前页面的视频元素
  async function sniffVideosOnPage() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    await ensureTabScriptReady(tab.id, tab.url);
    chrome.tabs.sendMessage(tab.id, { type: "SNIFF_VIDEO_ELEMENTS" }, (res) => {
      if (chrome.runtime.lastError || !res || !res.ok) {
        $("videoSniffStatus").textContent = "未检测到已渲染视频";
        return;
      }
      $("videoSniffStatus").textContent = "检测到 " + res.videoCount + " 个视频";
    });
  }

  
  // ------------------------------------------------------------
  // 视频预览卡片操作按钮绑定
  // ------------------------------------------------------------
  if ($("btnDirectPickVideo")) {
    $("btnDirectPickVideo").addEventListener("click", async () => {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!tab || !tab.id) return;
      $("harvestMsg").textContent = "请切换到网页，直接点击正在播放的视频画面...";
      chrome.tabs.sendMessage(tab.id, { type: "START_VIDEO_PICKER" }, (res) => {
        if (chrome.runtime.lastError) {
          $("harvestMsg").textContent = "请刷新当前网页后重试拾取";
        }
      });
    });
  }

  if ($("btnPlayFullscreen")) {
    $("btnPlayFullscreen").addEventListener("click", async () => {
      if (!lastCapturedVideoUrl) {
        $("harvestMsg").textContent = "⚠️ 尚未捕获到视频地址";
        return;
      }
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (tab && tab.id) {
        await ensureTabScriptReady(tab.id, tab.url);
        chrome.tabs.sendMessage(tab.id, {
          type: "PLAY_FULLSCREEN_THEATER",
          videoSrc: lastCapturedVideoUrl
        }, (res) => {
          if (chrome.runtime.lastError || !res || !res.ok) {
            const playerUrl = chrome.runtime.getURL("player.html?url=" + encodeURIComponent(lastCapturedVideoUrl) + "&platform=" + encodeURIComponent(currentPlatformName));
            if (chrome.tabs && typeof chrome.tabs.create === "function") {
              chrome.tabs.create({ url: playerUrl });
            } else {
              window.open(playerUrl, "_blank");
            }
          }
        });
        $("harvestMsg").textContent = "🖥️ 已在网页中开启全屏大窗播放！(按 ESC 可关闭)";
      } else {
        const playerUrl = chrome.runtime.getURL("player.html?url=" + encodeURIComponent(lastCapturedVideoUrl) + "&platform=" + encodeURIComponent(currentPlatformName));
        if (chrome.tabs && typeof chrome.tabs.create === "function") {
          chrome.tabs.create({ url: playerUrl });
        } else {
          window.open(playerUrl, "_blank");
        }
      }
    });
  }

  if ($("btnClearAllTasks")) {
    $("btnClearAllTasks").addEventListener("click", async () => {
      if (!confirm("确定要清空插件中全部待派发分镜任务吗？")) return;
      try {
        await fetch(SERVER + "/api/tasks/clear-media-shots", { method: "POST" });
        loadMediaTasks();
      } catch (_) {}
    });
  }

  if ($("btnCopyVideoUrl")) {
    $("btnCopyVideoUrl").addEventListener("click", async () => {
      if (!lastCapturedVideoUrl) {
        $("harvestMsg").textContent = "⚠️ 尚未捕获到视频地址";
        return;
      }
      try {
        await navigator.clipboard.writeText(lastCapturedVideoUrl);
        $("harvestMsg").textContent = "📋 视频直链已成功复制到剪贴板！";
      } catch (err) {
        const input = document.createElement("textarea");
        input.value = lastCapturedVideoUrl;
        document.body.appendChild(input);
        input.select();
        document.execCommand("copy");
        document.body.removeChild(input);
        $("harvestMsg").textContent = "📋 视频直链已复制！";
      }
    });
  }

  if ($("btnDownloadVideoDirect")) {
    $("btnDownloadVideoDirect").addEventListener("click", () => {
      if (!lastCapturedVideoUrl) {
        $("harvestMsg").textContent = "⚠️ 尚未捕获到视频地址";
        return;
      }
      $("harvestMsg").textContent = "📥 正在发起浏览器下载...";
      if (chrome.downloads && typeof chrome.downloads.download === "function") {
        const ext = lastCapturedVideoUrl.includes(".webm") ? ".webm" : ".mp4";
        chrome.downloads.download({
          url: lastCapturedVideoUrl,
          filename: "video_" + Date.now() + ext,
          saveAs: true
        }, (downloadId) => {
          if (chrome.runtime.lastError || !downloadId) {
            const a = document.createElement("a");
            a.href = lastCapturedVideoUrl;
            a.download = "video_" + Date.now() + ".mp4";
            a.target = "_blank";
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
          } else {
            $("harvestMsg").textContent = "✅ 已通过浏览器发起下载！";
          }
        });
      } else {
        const a = document.createElement("a");
        a.href = lastCapturedVideoUrl;
        a.download = "video_" + Date.now() + ".mp4";
        a.target = "_blank";
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        $("harvestMsg").textContent = "✅ 已通过浏览器发起下载！";
      }
    });
  }

  if ($("btnSaveHarvestedVideo")) {
    $("btnSaveHarvestedVideo").addEventListener("click", async () => {
      if (!lastCapturedVideoUrl) {
        $("harvestMsg").textContent = "⚠️ 尚未捕获到视频地址";
        return;
      }
      $("harvestMsg").textContent = "正在将捕获的视频保存到素材库...";
      try {
        const meta = (currentActiveTask && currentActiveTask.metadata) || {};
        const projectId = meta.project_id || meta.projectId || (currentActiveTask && currentActiveTask.project_id) || "";
        const shotId = meta.shot_id || meta.shotId || (currentActiveTask && currentActiveTask.shot_id) || "";
        const shotIndex = meta.shot_index || 1;
        const targetPath = meta.video_target_path || meta.target_path || "";

        const r = await fetch(SERVER + "/api/web-injection/harvest-now", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            video_url: lastCapturedVideoUrl,
            platform: currentPlatformName,
            page_url: activeTabUrl,
            project_id: projectId,
            shot_id: shotId,
            shot_index: shotIndex,
            target_path: targetPath
          })
        });
        const d = await r.json().catch(() => ({}));
        if (d.ok) {
          $("harvestMsg").textContent = "✅ " + (d.message || "视频已成功取回并保存到当前素材库！");
          loadMediaTasks();
        } else {
          $("harvestMsg").textContent = "❌ 保存失败: " + (d.error || "后台未返回成功状态");
        }
      } catch (err) {
        $("harvestMsg").textContent = "❌ 连接后台异常: " + err.message;
      }
    });
  }

  async function doSniffVideo(autoSave = false) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) {
      $("harvestMsg").textContent = "未找到活动标签页";
      return;
    }
    $("harvestMsg").textContent = "正在嗅探当前页面生成的视频...";
    await ensureTabScriptReady(tab.id, tab.url);
    chrome.tabs.sendMessage(tab.id, { type: "SNIFF_VIDEO_ELEMENTS" }, async (res) => {
        if (chrome.runtime.lastError || !res || !res.ok || !res.videoCount) {
          $("harvestMsg").textContent = "❌ 当前页面未检测到可用的视频，请等待生成完成并在页面出现";
          if ($("videoSniffStatus")) $("videoSniffStatus").textContent = "检测到 0 个视频";
          return;
        }
        const count = res.videoCount || 0;
        const oriCount = (res.videos || []).filter(v => v.isOri).length;
        if ($("videoSniffStatus")) {
          $("videoSniffStatus").textContent = "检测到 " + count + " 个视频" + (oriCount > 0 ? " (✨ " + oriCount + " 个无水印原片)" : "");
        }
        const topVideo = (res.videos || []).find(v => v.isOri && v.src) || (res.videos || []).find(v => v.src && !v.isBlob) || res.videos[0];
        if (topVideo && topVideo.src) {
          displayCapturedVideo(topVideo.src, topVideo);
          $("harvestMsg").textContent = "✅ 已成功捕获当前会话视频！" + (topVideo.isOri ? " (✨ 无水印直链就绪)" : "");
          if (autoSave) {
            $("btnSaveHarvestedVideo").click();
          }
        } else {
          $("harvestMsg").textContent = "⚠️ 检测到视频卡片，等待加载完成...";
        }
      });
  }

  $("btnRefreshSniff").addEventListener("click", () => doSniffVideo(false));

  // 一键嗅探并取回当前视频
  $("btnSniffAndHarvest").addEventListener("click", () => doSniffVideo(true));

  // ------------------------------------------------------------
  // 设置页 1: 标定输入框与坐标
  // ------------------------------------------------------------
  $("btnStartCalibrateInput").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    $("calibrateResultBox").textContent = "请切换到网页，点击提示词输入框...";
    await ensureTabScriptReady(tab.id, tab.url);
    chrome.tabs.sendMessage(tab.id, {
      type: "START_WEB_PICKER",
      coordConfig: { coordModeX: "percent", marginEdgeX: "left", coordModeY: "margin", marginEdgeY: "top" }
    }, (res) => {
      if (chrome.runtime.lastError) {
        $("calibrateResultBox").textContent = "请刷新当前网页后重试标定";
      }
    });
  });

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === "WEB_TARGET_CALIBRATED" || msg.type === "ELEMENT_COLLECTED") {
      const data = msg.data || msg.target || {};
      lastCalibratedTarget = data;
      const xDesc = data.pct_x !== undefined ? Math.round(data.pct_x * 100) + "%" : "未计算";
      const yDesc = data.offset_y !== undefined ? data.offset_y + "px" : "未计算";
      $("calibrateResultBox").innerHTML =
        "<b>标定成功！</b><br>" +
        "选择器: <code>" + esc(data.selector || "textarea") + "</code><br>" +
        "坐标: X=" + xDesc + " (距左), Y=" + yDesc + " (距上)";
    }
    if (msg.type === "PREP_BUTTON_PICKED") {
      const d = msg.data || {};
      const newStep = {
        id: "step_" + Date.now().toString(36),
        type: "click",
        label: "点击「" + (d.text || "按钮") + "」",
        text_match: d.text || "",
        selector: d.selector || "",
        wait_ms: 600
      };
      prepSteps.push(newStep);
      renderPrepSteps();
      if ($("prepTestStatusBox")) $("prepTestStatusBox").textContent = "✅ 已录入步骤：点击「" + (d.text || d.selector) + "」";
    }
    if (msg.type === "VIDEO_ELEMENT_PICKED") {
      const d = msg.data || {};
      if (d.kind === "video") {
        if (d.src) {
          displayCapturedVideo(d.src, d);
          $("harvestMsg").textContent = "✅ 已直接捕获视频元素并加载预览！";
        }
        $("ruleHarvestMode").value = "video_src";
        const cur = $("ruleVideoSelectors").value.trim();
        $("ruleVideoSelectors").value = cur ? (cur + "\n" + d.selector) : d.selector;
        $("videoPickResultBox").innerHTML =
          "<b style='color:#34d399;'>✅ 已捕获 Video 元素</b><br>" +
          "选择器: <code>" + esc(d.selector) + "</code><br>" +
          "尺寸: " + d.width + "×" + d.height + " px, 时长: " + (d.duration || 0) + "s<br>" +
          (d.src ? "地址: <span style='color:#79c0ff;'>" + esc(d.src.slice(0, 50)) + "...</span>" : "(视频尚未加载播放地址)");
      } else if (d.kind === "download_button") {
        $("ruleHarvestMode").value = "download_button";
        const cur = $("ruleDownloadSelectors").value.trim();
        $("ruleDownloadSelectors").value = cur ? (cur + "\n" + d.selector) : d.selector;
        $("videoPickResultBox").innerHTML =
          "<b style='color:#34d399;'>✅ 已捕获下载按钮</b><br>" +
          "选择器: <code>" + esc(d.selector) + "</code><br>" +
          "文字/属性: " + esc(d.text);
      } else {
        const cur = $("ruleVideoSelectors").value.trim();
        $("ruleVideoSelectors").value = cur ? (cur + "\n" + d.selector) : d.selector;
        $("videoPickResultBox").innerHTML =
          "<b style='color:#79c0ff;'>ℹ️ 已捕获页面元素</b><br>" +
          "选择器: <code>" + esc(d.selector) + "</code>";
      }
    }
  });

  $("btnTestFocus").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    chrome.tabs.sendMessage(tab.id, { type: "DETECT_PROMPT_INPUT" }, (res) => {
      if (res && res.ok) alert("🎯 成功定位并聚焦输入框: " + res.selector);
      else alert("未能聚焦输入框，请确认输入框在可视区域");
    });
  });

  $("btnPickPrepButton").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    if ($("prepTestStatusBox")) $("prepTestStatusBox").textContent = "请切换到网页，点击要操作的按钮或模式 Tab...";
    chrome.tabs.sendMessage(tab.id, { type: "START_PREP_PICKER" }, (res) => {
      if (chrome.runtime.lastError && $("prepTestStatusBox")) {
        $("prepTestStatusBox").textContent = "请刷新当前网页后重试拾取";
      }
    });
  });

  if ($("btnAddDurationStep")) {
    $("btnAddDurationStep").addEventListener("click", () => {
      prepSteps.push({
        id: "step_dur_" + Date.now().toString(36),
        type: "sync_duration",
        label: "同步分镜秒数 ({seconds}秒)",
        value: "{seconds}秒",
        wait_ms: 300
      });
      renderPrepSteps();
    });
  }

  if ($("btnAddRatioStep")) {
    $("btnAddRatioStep").addEventListener("click", () => {
      prepSteps.push({
        id: "step_ratio_" + Date.now().toString(36),
        type: "sync_ratio",
        label: "同步分镜画幅 ({ratio})",
        value: "{ratio}",
        wait_ms: 300
      });
      renderPrepSteps();
    });
  }

  if ($("btnAddWaitStep")) {
    $("btnAddWaitStep").addEventListener("click", () => {
      prepSteps.push({
        id: "step_wait_" + Date.now().toString(36),
        type: "wait",
        label: "等待界面稳定 (800ms)",
        wait_ms: 800
      });
      renderPrepSteps();
    });
  }

  if ($("btnClearPrepSteps")) {
    $("btnClearPrepSteps").addEventListener("click", () => {
      prepSteps = [];
      renderPrepSteps();
      if ($("prepTestStatusBox")) $("prepTestStatusBox").textContent = "已清空准备动作步骤";
    });
  }

  $("btnTestPagePrep").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    if (!prepSteps.length) {
      alert("请先点击上方按钮添加或录制至少一个步骤");
      return;
    }
    $("btnTestPagePrep").textContent = "⏳ 正在连续回放...";
    chrome.tabs.sendMessage(tab.id, { type: "EXECUTE_PREP_STEPS", steps: prepSteps, durationSec: 5, ratio: "16:9" }, (res) => {
      $("btnTestPagePrep").textContent = "⚡ 连续回放测试全部步骤";
      if (res && res.ok) {
        if ($("prepTestStatusBox")) $("prepTestStatusBox").textContent = "✅ " + res.message;
        alert("✅ " + res.message);
      } else {
        const err = "❌ 步骤 #" + (res?.stepIndex || "") + " 执行失败: " + (res?.error || "未找到目标");
        if ($("prepTestStatusBox")) $("prepTestStatusBox").textContent = err;
        alert(err);
      }
    });
  });

  // 设置页 3: 交互式拾取与嗅探
  $("btnPickVideoElement").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    $("videoPickResultBox").textContent = "请切换到网页，点击想要捕获的 Video 播放器或下载按钮...";
    chrome.tabs.sendMessage(tab.id, { type: "START_VIDEO_PICKER" }, (res) => {
      if (chrome.runtime.lastError) {
        $("videoPickResultBox").textContent = "请刷新当前网页后重试拾取";
      }
    });
  });

  $("btnSniffRules").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) return;
    chrome.tabs.sendMessage(tab.id, { type: "SNIFF_VIDEO_ELEMENTS" }, (res) => {
      if (res && res.ok) {
        $("videoPickResultBox").innerHTML =
          "<b>自动嗅探分析结果:</b><br>" +
          "检测到视频元素: " + res.videoCount + " 个<br>" +
          "检测到下载按钮: " + (res.downloadButtons ? res.downloadButtons.length : 0) + " 个<br>" +
          (res.videos.length > 0 ? "首个视频地址: " + esc(res.videos[0].src.slice(0, 60)) + "..." : "");
        if (res.videos.length > 0 && $("ruleVideoSelectors").value.trim() === "") {
          $("ruleVideoSelectors").value = "video";
        }
        if (res.downloadButtons && res.downloadButtons.length > 0 && $("ruleDownloadSelectors").value.trim() === "") {
          $("ruleDownloadSelectors").value = res.downloadButtons.map(b => b.tag).join("\n");
        }
      }
    });
  });

  // 保存平台规则
  $("btnSavePlatformSettings").addEventListener("click", async () => {
    const payload = {
      platform_id: currentPlatformId,
      mode: $("ruleHarvestMode").value,
      video_selectors: $("ruleVideoSelectors").value.split("\n").map(s => s.trim()).filter(Boolean),
      download_selectors: $("ruleDownloadSelectors").value.split("\n").map(s => s.trim()).filter(Boolean),
      video_url_attribute: "currentSrc",
      fetch_mode: currentPlatformId === "flow" ? "browser_download" : "server",
      resource_url_patterns: [".mp4", "/video/"],
      wait_timeout_sec: 180,
      settle_ms: 1200
    };
    try {
      const res = await fetch(SERVER + "/api/web-platform-rules/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const d = await res.json();

      // 同步保存准备动作序列到目标配置
      if (lastCalibratedTarget || prepSteps.length > 0) {
        const targetPayload = {
          ...(lastCalibratedTarget || {}),
          platform_id: currentPlatformId,
          platform_config_id: currentPlatformId,
          page_prepare_enabled: prepSteps.length > 0,
          steps: prepSteps,
          page_prepare_mode_label: prepSteps.find(s => s.type === 'click')?.text_match || '',
          page_prepare_mode_selector: prepSteps.find(s => s.type === 'click')?.selector || ''
        };
        await fetch(SERVER + "/api/web-targets/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(targetPayload)
        }).catch(() => {});
      }

      if (d.ok) {
        alert("✅ 平台规则已保存并同步到 Aide Video 控制台！");
      } else {
        alert("❌ 保存失败: " + (d.error || "未知错误"));
      }
    } catch (err) {
      alert("❌ 无法连接 AideLink 服务: " + err.message);
    }
  });

})();
