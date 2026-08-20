---
name: aide-video
description: 全自动 AI 视频与漫剧创作流水线。当用户提到“制作AI视频”、“做漫剧”、“生成分镜视频”、“结合Flow做视频”或调用本技能时使用。严格遵守 0 额外额度消耗与用户自主掌控原则，自动串联剧本分镜规划、ChatGPT桌面端生图($gpt-img)、AideLink悬浮窗任务队列分发与 MoneyPrinterTurbo 本地高品质配音字幕合成。
---

# AideLink AI 视频与漫剧创作规范 (Aide-Video Workflow)

本技能定义了低成本、高质量、零多余额度消耗、且**完全免装浏览器插件**的标准 AI 视频创作流水线。

## 核心原则 (Zero-Quota-Waste & Standalone-Floating-Window)

1. **生图额度隔离**：
   - **严禁在当前 Codex 会话中直接调用生图工具**。
   - **必须严格使用 `$gpt-img` 技能**，调度 ChatGPT 桌面端个人会员会话生成高清分镜插画（0 Codex 额度消耗）。
2. **纯桌面悬浮窗交互（零浏览器插件依赖）**：
   - 用户可能使用多种不同浏览器（Chrome、Edge、360极速浏览器、Firefox 等）及多账号窗口；
   - **完全不要求在浏览器中安装任何插件**，所有标定、聚焦校验、多账号任务绑定、一键派发与下载自动归集，**全部在 AideLink 桌面悬浮窗中闭环完成**。
3. **精准派发与多账号排班**：
   - 支持多浏览器窗口一键标定，并在悬浮窗直观展示今日生成次数角标 `[N次]`；
   - 支持多账号手动排序与 `[有额度/无额度]` 切换；
   - 支持 `[自动绑定]`（自动将未完成镜头轮询分配给有额度账号）与 `[一键派发]`（后台按顺序切到各个浏览器窗口自动填入图文）。
4. **全浏览器下载自动归集**：
   - 悬浮窗顶部开启 `[监听中]` 后，自动联合监听全盘所有浏览器的下载目录，生成完毕点击下载后秒级自动按镜头顺序重命名归集进素材库。
5. **本地音画合成**：
   - 统一调度本地 MoneyPrinterTurbo 管道，优先读取 `MONEYPRINTER_TURBO_DIR`；未配置时自动寻找 AideLink 同级的 `MoneyPrinterTurbo` 目录。

## 四步标准执行流程

### 阶段一：剧本规划与分镜拆解 (Story & Shot Planning)
将用户提供的主题或剧情拆解为 3~6 个连贯的分镜卡片。每个分镜必须包含：
- **镜头序号与标题**：如 `Shot 1: 书店偶遇`
- **台词/解说词**：精炼的一句话（约 3~5 秒）。
- **画面描述（绘图 Prompt）**：详细画面描述（9:16 竖屏或 16:9 横屏）。
- **运镜英文 Prompt**：供视频生成模型（Flow/Veo/即梦）使用的英文运镜指令（如 `gentle camera pan right, cinematic golden particles floating`）。

### 阶段二：分镜插画生成 (使用 $gpt-img 技能)
1. 引用并执行 `$gpt-img` 技能。
2. 将每个分镜的画面描述格式化为独立的生图指令（严禁拼图）：
   ```text
   Please generate {N} separate, independent full-size images (do NOT combine or stitch them into a single image):
   Image 1: ...
   Image 2: ...
   ```
3. 提取生成的高清分镜图到 MoneyPrinterTurbo 的 `storage/local_story/` 工作目录。

### 阶段三：推入 AideLink 任务队列与网页端生成
1. **推入分镜任务卡片**：
   - 调用 AideLink MCP 工具 `push_media_shot_tasks`：
     ```json
     {
       "shots": [
         {
           "title": "Shot 1: 书店偶遇",
           "image_path": "<MoneyPrinterTurbo>/storage/local_story/scene1.png",
           "prompt": "A girl discovers an ancient glowing magical diary in a warm cozy bookstore, golden light, Makoto Shinkai aesthetic",
           "dialogue": "林溪在旧书店的角落，偶然翻开了一本会发光的魔法日记。"
         },
         ...
       ]
     }
     ```
2. **悬浮窗自主取用与生成**：
   - 悬浮窗中出现排队的分镜卡片，每张卡片展示该镜头的标题、台词、英文 Prompt 与图片路径。
   - 用户在悬浮窗查看卡片，需要生成某镜头时：
     - 点击调用/复制图片（将图片 Bitmap 数据写入剪贴板），在 Flow 上传区直接 **`Ctrl + V`** 贴图；
     - 点击复制该镜头的 Prompt，在 Flow 提示词框 **`Ctrl + V`** 粘贴；
     - 点击 Generate 生成视频。
3. **下载自动嗅探归集**：
   - 网页端生成完成后，用户随手点击 **Download**。
   - AideLink 自动监听 Downloads 目录，将下载完成的视频秒级搬运并规整命名至项目目录（如 `shot_1.mp4`, `shot_2.mp4`）。

### 阶段四：MoneyPrinterTurbo 全自动终剪 (Final Assembly)
1. 当所有分镜视频归集完毕后：
2. 调用 AideLink 工具 `assemble_video_via_mpt` 或执行 MPT CLI：
   ```powershell
   uv run python cli.py `
     --video-script "合并后的完整台词文案..." `
     --voice-name "minimax:Chinese (Mandarin)_Sweet_Lady" `
     --voice-rate 1.2 `
     --video-source local `
     --video-materials "shot_1.mp4,shot_2.mp4,shot_3.mp4" `
     --video-aspect 9:16
   ```
3. 自动生成包含：MiniMax 甜美配音 + 字幕时间轴精准对齐 + 背景音乐混音的最终成片并交付给用户。
