
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

prompt = """请参考附带的图片（古代少女沈清与盲眼母亲在破茅屋中的红果漫剧插画）。请严格保持同一对母女的角色特征、面部五官比例、发型发饰、服饰色彩（沈清浅灰蓝粗布襦裙+木簪，母亲深棕粗布衣裙）以及唯美微写实国漫CG艺术画风，画面为竖屏9:16。

【必须体现的核心动作与镜头构图】：
1. 镜头必须是【半身近景特写】（镜头拉近聚焦在两人的上半身与面部互动，不再展示大面积木床与下半身）。
2. 【核心动作】：沈清已经下了床，正站在母亲身前，双手温柔地扶着母亲的胳膊肘让母亲在床沿坐稳；而母亲抬起右手，手指深情而颤抖地贴在沈清的脸颊上。
3. 【神态变化】：沈清神情动容温和，不再是防备坐着的姿态，微微低头看着母亲，眼中闪烁着温柔与坚定；母亲面带宽慰泪笑。
4. 背景是破茅屋内照进的一缕斜阳，形成温馨微暖的丁达尔光束。
严禁文字、标志或水印，严禁拼接多图。"""

ref = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_2.png'
out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_4.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=ref, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

