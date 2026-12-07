# qrcodejs 1.0.0 (vendored)

`qrcode.min.js` / `qrcode.js` 是第三方库 **qrcodejs 1.0.0** 的原样拷贝，
由 AideLink 仓库内置，用于离线生成手机配对二维码。
本目录不做任何源码修改，也不包含 npm 构建步骤。

## 来源与版本

| 项目 | 值 |
| --- | --- |
| 库名 | qrcodejs |
| 版本 | 1.0.0（cdnjs 上该库唯一发布版本） |
| 上游项目 | https://github.com/davidshimjs/qrcodejs |
| 作者 | davidshimjs |
| 许可证 | MIT（见同目录 `LICENSE`） |
| 发行页 | https://cdnjs.com/libraries/qrcodejs |
| 固定版本 CDN 文件 | https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js |
| 固定版本未压缩文件 | https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.js |
| 上游许可证原文 | https://raw.githubusercontent.com/davidshimjs/qrcodejs/master/LICENSE |

## 文件校验 (SHA-256)

```text
c541ef06327885a8415bca8df6071e14189b4855336def4f36db54bde8484f36  qrcode.min.js
f3f78b1fabdbaa28e135f2f46817f8ac6d19d05cde9cd6d86ee47657fcd221b1  qrcode.js
aaa1f349028a59432eb00222b8ddfe4d2ccebdce04cf8348dcb8d41b7068107b  LICENSE
```

## 使用方式

`server/templates/dashboard.html` 直接引用本地副本：

```html
<script src="/static/vendor/qrcodejs/qrcode.min.js"></script>
```

对外暴露的全局对象是 `QRCode`（含 `QRCode.CorrectLevel`），
由 `server/static/js/qr-modal.js` 使用。

## 离线说明

上游文件只在开发阶段下载一次并提交进仓库；安装后的用户不访问 CDN，
断网时二维码功能照常可用。

