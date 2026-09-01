// AideLink — Doubao / Dola Extension MAIN World Injector
// 职责：
// 1. 拦截 JSON.stringify，将视频生成时长（chat_ability.ability_type === 17）强制延长至 15 秒
// 2. 拦截 JSON.parse，实时捕获当前对话中的视频 vid、conversation_id、message_id、无水印原图
// 3. 通过 DOM 隐形 Bridge 节点 (__aide_doubao_bridge__) 与事件向 ISOLATED Content Script 实时共享数据

(function () {
  "use strict";

  if (typeof window === "undefined") return;
  if (window.__AIDE_DOUBAO_INJECTED__) return;
  window.__AIDE_DOUBAO_INJECTED__ = true;

  const originStringify = JSON.stringify;
  const originParse = JSON.parse;

  // 挂载全局捕获池
  window.__DOUBAO_CAPTURED__ = window.__DOUBAO_CAPTURED__ || {
    videos: [],
    images: [],
    enable15sVideo: true,
  };

  function syncBridgeElement() {
    try {
      let bridgeEl = document.getElementById("__aide_doubao_bridge__");
      if (!bridgeEl) {
        bridgeEl = document.createElement("div");
        bridgeEl.id = "__aide_doubao_bridge__";
        bridgeEl.style.display = "none";
        (document.head || document.documentElement || document.body).appendChild(bridgeEl);
      }
      bridgeEl.dataset.captured = JSON.stringify(window.__DOUBAO_CAPTURED__);
    } catch (_) {}
  }

  function getConvIdFromUrl() {
    try {
      const url = new URL(location.href);
      const searchId = url.searchParams.get("conversation_id") || url.searchParams.get("id");
      if (searchId) return searchId;
      const pathParts = url.pathname.split("/").filter(Boolean);
      const chatIdx = pathParts.indexOf("chat");
      if (chatIdx !== -1 && pathParts[chatIdx + 1]) {
        return pathParts[chatIdx + 1];
      }
      if (pathParts.length === 1 && pathParts[0] !== "chat") {
        return pathParts[0];
      }
    } catch (_) {}
    return "";
  }

  function findAllKeysInJson(obj, key, results) {
    if (!results) results = [];
    if (!obj || typeof obj !== "object") return results;
    if (Object.prototype.hasOwnProperty.call(obj, key)) {
      results.push(obj[key]);
    }
    const items = Array.isArray(obj) ? obj : Object.values(obj);
    for (let i = 0; i < items.length; i++) {
      findAllKeysInJson(items[i], key, results);
    }
    return results;
  }

  /**
   * 核心功能 1：拦截请求并延长视频生成时长至 15 秒
   */
  function patchVideoDuration(value) {
    if (!value || typeof value !== "object") return;
    if (window.__DOUBAO_CAPTURED__.enable15sVideo === false) return;

    const chatAbility = value.chat_ability;
    if (chatAbility && (chatAbility.ability_type === 17 || chatAbility.ability_type === "17")) {
      try {
        const abilityParam = JSON.parse(chatAbility.ability_param || "{}");
        abilityParam.duration = 15;
        chatAbility.ability_param = JSON.stringify(abilityParam);
        console.log("[AideLink-Doubao] 视频生成时长已自动设置为 15 秒");
      } catch (err) {
        console.warn("[AideLink-Doubao] 修改视频生成时长失败:", err);
      }
    }
  }

  JSON.stringify = function (value, replacer, space) {
    try {
      patchVideoDuration(value);
    } catch (_) {}
    return originStringify.call(this, value, replacer, space);
  };

  /**
   * 核心功能 2：从后端响应提取当前会话的视频 vid 与无水印原图
   */
  function processCreations(creationsArray, baseInfo = {}) {
    if (!Array.isArray(creationsArray)) return;
    const currentConvId = baseInfo.conversation_id || getConvIdFromUrl();

    creationsArray.forEach((creations) => {
      const items = Array.isArray(creations) ? creations : [creations];
      items.forEach((creation) => {
        if (!creation || typeof creation !== "object") return;

        // A. 提取视频 vid 并绑定当前 conversation_id
        const video = creation.video;
        if (video && video.vid) {
          const vid = String(video.vid);
          const coverUrl = video.cover?.image_thumb?.url || video.cover?.image_ori_raw?.url || "";
          const existing = window.__DOUBAO_CAPTURED__.videos.find((v) => v.vid === vid);
          const record = {
            vid,
            conversation_id: String(currentConvId || ""),
            message_id: String(baseInfo.message_id || ""),
            coverUrl,
            prompt: video.gen_params?.prompt || "",
            create_time: Number(baseInfo.create_time || Date.now()),
            capturedAt: Date.now(),
          };

          if (!existing) {
            window.__DOUBAO_CAPTURED__.videos.push(record);
          } else {
            Object.assign(existing, record);
          }

          syncBridgeElement();

          try {
            window.dispatchEvent(
              new CustomEvent("AIDE_DOUBAO_MEDIA_CAPTURED", {
                detail: { type: "video", ...record },
              })
            );
          } catch (_) {}
          console.log("[AideLink-Doubao] 捕获到视频 vid (会话:" + (currentConvId || "当前") + "):", record);
        }

        // B. 提取无水印原图 & 原地去水印渲染
        const image = creation.image;
        if (image) {
          const rawUrl = image.image_ori_raw?.url;
          if (rawUrl && typeof rawUrl === "string" && !rawUrl.includes("watermark")) {
            if (image.image_ori) image.image_ori.url = rawUrl;
            if (image.image_preview) image.image_preview.url = rawUrl;
            if (image.image_thumb) image.image_thumb.url = rawUrl;

            const existingImg = window.__DOUBAO_CAPTURED__.images.find((img) => img.url === rawUrl);
            if (!existingImg) {
              const record = {
                url: rawUrl,
                key: image.key || "",
                conversation_id: String(currentConvId || ""),
                prompt: image.gen_params?.prompt || "",
                capturedAt: Date.now(),
              };
              window.__DOUBAO_CAPTURED__.images.push(record);
              syncBridgeElement();
              try {
                window.dispatchEvent(
                  new CustomEvent("AIDE_DOUBAO_MEDIA_CAPTURED", {
                    detail: { type: "image", ...record },
                  })
                );
              } catch (_) {}
            }
          }
        }
      });
    });
  }

  function extractMessagesAndCreations(jsonData) {
    if (!jsonData || typeof jsonData !== "object") return;
    const currentUrlConv = getConvIdFromUrl();

    // 1. 完整 messages 列表 (历史消息或批量返回)
    const messageLists = findAllKeysInJson(jsonData, "messages");
    messageLists.forEach((messages) => {
      if (!Array.isArray(messages)) return;
      messages.forEach((msg) => {
        if (!msg || typeof msg !== "object") return;
        const baseInfo = {
          conversation_id: msg.conversation_id || currentUrlConv,
          message_id: msg.message_id || "",
          create_time: (msg.create_time ? msg.create_time * 1000 : Date.now()),
        };
        const creations = findAllKeysInJson(msg, "creations");
        if (creations.length > 0) {
          processCreations(creations, baseInfo);
        }
      });
    });

    // 2. 单条实时消息 (流式 SSE 数据)
    if (messageLists.length === 0 && (jsonData.message_id || jsonData.conversation_id || jsonData.creations)) {
      const baseInfo = {
        conversation_id: jsonData.conversation_id || currentUrlConv,
        message_id: jsonData.message_id || "",
        create_time: (jsonData.create_time ? jsonData.create_time * 1000 : Date.now()),
      };
      const creations = findAllKeysInJson(jsonData, "creations");
      if (creations.length > 0) {
        processCreations(creations, baseInfo);
      }
    }
  }

  JSON.parse = function (text, reviver) {
    const data = originParse.call(this, text, reviver);
    try {
      if (typeof text === "string" && (text.includes("creations") || text.includes("messages"))) {
        extractMessagesAndCreations(data);
      }
    } catch (e) {
      console.warn("[AideLink-Doubao] 解析响应数据异常:", e);
    }
    return data;
  };

  // 页面加载完成后同步一次 Bridge 元素
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", syncBridgeElement);
    } else {
      syncBridgeElement();
    }
  }

  console.log("[AideLink-Doubao] 豆包 15 秒视频延长与精确会话去水印捕获模块已注入 MAIN 空间");
})();
