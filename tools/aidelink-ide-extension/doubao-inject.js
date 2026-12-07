// AideLink — Doubao / Dola Extension MAIN World Injector
// 职责：
// 1. 拦截 JSON.stringify，将视频生成时长（chat_ability.ability_type === 17）强制延长至 15 秒
// 2. 拦截 JSON.parse，实时捕获后端返回的视频 vid 与无水印原图 image_ori_raw.url
// 3. 自动原地替换页面展示的图片为无水印原图，并通过事件与全局对象供扩展 Content Script 换取无水印视频直链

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

  /**
   * 递归检索对象中的特定 key
   */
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
  function patchSingleChatAbility(chatAbility) {
    if (!chatAbility || typeof chatAbility !== "object") return false;
    const abilityType = Number(chatAbility.ability_type);
    if (abilityType === 17 || String(chatAbility.ability_type) === "17") {
      try {
        let abilityParam = {};
        const isParamObj = chatAbility.ability_param && typeof chatAbility.ability_param === "object";
        if (typeof chatAbility.ability_param === "string") {
          try {
            abilityParam = JSON.parse(chatAbility.ability_param || "{}");
          } catch (_) {
            abilityParam = {};
          }
        } else if (isParamObj) {
          abilityParam = chatAbility.ability_param;
        }

        const targetDuration = 15;
        abilityParam.duration = targetDuration;
        abilityParam.need_watermark = false;
        abilityParam.without_watermark = true;

        if (isParamObj) {
          chatAbility.ability_param = abilityParam;
        } else {
          chatAbility.ability_param = JSON.stringify(abilityParam);
        }
        console.log(`[AideLink-Doubao] 视频生成时长已自动设置为 ${targetDuration} 秒`);
        return true;
      } catch (err) {
        console.warn("[AideLink-Doubao] 修改视频生成时长失败:", err);
      }
    }
    return false;
  }

  function patchVideoDuration(value) {
    if (!value || typeof value !== "object") return;
    if (window.__DOUBAO_CAPTURED__.enable15sVideo === false) return;

    if (value.chat_ability) {
      patchSingleChatAbility(value.chat_ability);
    }
    const abilities = findAllKeysInJson(value, "chat_ability");
    for (const ab of abilities) {
      patchSingleChatAbility(ab);
    }
  }

  // 覆盖原生 JSON.stringify
  JSON.stringify = function (value, replacer, space) {
    try {
      patchVideoDuration(value);
    } catch (_) {}
    return originStringify.call(this, value, replacer, space);
  };

  // 拦截原生 fetch 避免提前序列化的请求绕过
  if (typeof window !== "undefined" && typeof window.fetch === "function") {
    const originFetch = window.fetch;
    window.fetch = function (input, init) {
      try {
        if (init && typeof init.body === "string" && (init.body.includes('"chat_ability"') || init.body.includes('"ability_type"'))) {
          try {
            const parsed = JSON.parse(init.body);
            patchVideoDuration(parsed);
            init.body = originStringify.call(JSON, parsed);
          } catch (_) {}
        }
      } catch (_) {}
      return originFetch.apply(this, arguments);
    };
  }

  // 拦截原生 XMLHttpRequest
  if (typeof XMLHttpRequest !== "undefined" && XMLHttpRequest.prototype && XMLHttpRequest.prototype.send) {
    const originXhrSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function (body) {
      try {
        if (typeof body === "string" && (body.includes('"chat_ability"') || body.includes('"ability_type"'))) {
          try {
            const parsed = JSON.parse(body);
            patchVideoDuration(parsed);
            body = originStringify.call(JSON, parsed);
          } catch (_) {}
        }
      } catch (_) {}
      return originXhrSend.call(this, body);
    };
  }

  /**
   * 核心功能 2：从后端响应提取无水印原图与视频 vid
   */
  function processCreations(creationsList) {
    creationsList.forEach((creations) => {
      if (!Array.isArray(creations)) return;
      creations.forEach((creation) => {
        if (!creation || typeof creation !== "object") return;

        // A. 提取视频 vid
        const video = creation.video;
        if (video && video.vid) {
          const vid = String(video.vid);
          const coverUrl = video.cover?.image_thumb?.url || video.cover?.image_ori_raw?.url || "";
          const existing = window.__DOUBAO_CAPTURED__.videos.find((v) => v.vid === vid);
          if (!existing) {
            const record = {
              vid,
              coverUrl,
              prompt: video.gen_params?.prompt || "",
              capturedAt: Date.now(),
            };
            window.__DOUBAO_CAPTURED__.videos.push(record);
            try {
              window.dispatchEvent(
                new CustomEvent("AIDE_DOUBAO_MEDIA_CAPTURED", {
                  detail: { type: "video", ...record },
                })
              );
            } catch (_) {}
            console.log("[AideLink-Doubao] 捕获到视频 creation:", record);
          }
        }

        // B. 提取无水印原图 & 原地去水印渲染
        const image = creation.image;
        if (image) {
          const rawUrl = image.image_ori_raw?.url;
          if (rawUrl && typeof rawUrl === "string" && !rawUrl.includes("watermark")) {
            // 原地替换使页面渲染无水印原图
            if (image.image_ori) image.image_ori.url = rawUrl;
            if (image.image_preview) image.image_preview.url = rawUrl;
            if (image.image_thumb) image.image_thumb.url = rawUrl;

            const existingImg = window.__DOUBAO_CAPTURED__.images.find((img) => img.url === rawUrl);
            if (!existingImg) {
              const record = {
                url: rawUrl,
                key: image.key || "",
                prompt: image.gen_params?.prompt || "",
                capturedAt: Date.now(),
              };
              window.__DOUBAO_CAPTURED__.images.push(record);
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

  // 覆盖原生 JSON.parse
  JSON.parse = function (text, reviver) {
    const data = originParse.call(this, text, reviver);
    try {
      if (typeof text === "string" && text.includes("creations")) {
        const creationsList = findAllKeysInJson(data, "creations");
        if (creationsList.length > 0) {
          processCreations(creationsList);
        }
      }
    } catch (e) {
      console.warn("[AideLink-Doubao] 解析 creations 响应失败:", e);
    }
    return data;
  };

  console.log("[AideLink-Doubao] 豆包 15 秒视频延长与无水印捕获模块已注入 MAIN 空间");
})();
