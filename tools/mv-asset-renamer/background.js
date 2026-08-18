// MV Asset Renamer — Background Service Worker

const DEFAULT_SETTINGS = {
  enabled: true,
  autoAdvance: true,
  subfolder: "MV_Assets",
};

// 点击插件图标直接打开侧边栏
try {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
} catch (e) {}

// 读取 storage
function getStorage(keys) {
  return new Promise((resolve) => {
    chrome.storage.local.get(keys, (data) => resolve(data));
  });
}

// 写入 storage
function setStorage(obj) {
  return new Promise((resolve) => {
    chrome.storage.local.set(obj, () => resolve());
  });
}

// ------------------------------------------------------------
// 下载拦截与自动命名核心逻辑
// ------------------------------------------------------------
if (chrome.downloads && chrome.downloads.onDeterminingFilename) {
  chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
    (async () => {
      try {
        const data = await getStorage(["mvQueue", "mvActiveIndex", "mvSettings"]);
        const settings = Object.assign({}, DEFAULT_SETTINGS, data.mvSettings || {});
        
        if (!settings.enabled) {
          suggest();
          return;
        }

        const queue = Array.isArray(data.mvQueue) ? data.mvQueue : [];
        let activeIdx = typeof data.mvActiveIndex === "number" ? data.mvActiveIndex : -1;

        if (activeIdx < 0 || activeIdx >= queue.length) {
          suggest();
          return;
        }

        const currentItem = queue[activeIdx];
        if (!currentItem || !currentItem.name) {
          suggest();
          return;
        }

        const originalName = item.filename || "";
        const mime = item.mime || "";
        const isMedia = mime.startsWith("image/") || mime.startsWith("video/") ||
                        /\.(png|jpe?g|webp|gif|bmp|mp4|mov|webm)$/i.test(originalName);

        // 如果不是媒体文件且不是空扩展，忽略
        if (!isMedia && !originalName.includes(".")) {
          suggest();
          return;
        }

        // 清理非法字符
        let cleanName = currentItem.name.replace(/[\\/:*?"<>|]/g, "_").trim();
        
        // 获取/保留扩展名
        let ext = ".png";
        const matchExt = originalName.match(/\.(png|jpe?g|webp|gif|bmp|mp4|mov|webm)$/i);
        if (matchExt) {
          ext = matchExt[0].toLowerCase();
        } else if (mime === "image/jpeg") {
          ext = ".jpg";
        } else if (mime === "image/webp") {
          ext = ".webp";
        } else if (mime === "video/mp4") {
          ext = ".mp4";
        }

        if (!cleanName.toLowerCase().endsWith(ext)) {
          cleanName += ext;
        }

        const subfolder = (settings.subfolder || "").trim();
        const finalFilename = subfolder ? `${subfolder}/${cleanName}` : cleanName;

        console.log(`[MV Renamer] 🎯 重命名下载文件: ${originalName} -> ${finalFilename}`);
        suggest({
          filename: finalFilename,
          conflictAction: "uniquify",
        });

        // 1. 标记当前条目为已完成
        currentItem.completed = true;
        currentItem.downloadedAt = Date.now();

        // 2. 如果开启了自动递进，寻找下一个未完成条目
        if (settings.autoAdvance) {
          let nextIdx = -1;
          // 从当前项后查找
          for (let i = activeIdx + 1; i < queue.length; i++) {
            if (!queue[i].completed) {
              nextIdx = i;
              break;
            }
          }
          // 如果后面没有了，从头部查找未完成的
          if (nextIdx === -1) {
            for (let i = 0; i < activeIdx; i++) {
              if (!queue[i].completed) {
                nextIdx = i;
                break;
              }
            }
          }
          activeIdx = nextIdx;
        }

        // 保存更新后的状态
        await setStorage({
          mvQueue: queue,
          mvActiveIndex: activeIdx,
        });

        // 通知侧边栏更新界面
        try {
          chrome.runtime.sendMessage({ type: "QUEUE_UPDATED" });
        } catch (e) {}

        return;
      } catch (err) {
        console.warn("[MV Renamer] 重命名过程发生错误:", err);
      }
      suggest();
    })();
    return true; // 异步 suggest
  });
}
