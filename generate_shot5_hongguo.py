
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

prompt = """请参考附带的图片（古代少女沈清的红果漫剧风格2.5D微写实国漫CG插画）。请严格保持同一少女的角色特征、精致鹅蛋脸、清秀杏眼、自然通透白皙肤色、半挽黑发木簪发型、浅灰蓝粗布交领汉服襦裙以及唯美微写实国漫CG艺术画风，画面为竖屏9:16。

【画面内容】：
在破旧茅屋昏暗的简陋土灶台角落。
十六岁的沈清一只手掀开粗糙发黑的木质锅盖，锅里只剩下两个黑黢黢、表面粗糙干硬的粗粮黑面馒头。
沈清另一只手正拿着其中一个馒头凑在嘴边，刚刚试探性地咬了一小口，嘴里正艰难咀嚼着。
【核心神态与喜感特写】：
作为前世五星级行政总厨的沈清，此刻脸上露出一副【极度嫌弃、生无可恋又无可奈何的干幽默无语表情】——眉毛微蹙，杏眼圆睁瞪着手里干瘪粗糙的黑馒头，神情生动灵动，带着轻微搞笑的反差萌。
灶台旁堆放着空荡荡的瓦罐与干草，烘托出极度贫困的家境。
光影生动细腻，特写半身构图，红果漫剧高颜值爆款质感。严禁文字、标志或水印，严禁拼接多图。"""

ref = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_4.png'
out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_5.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=ref, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

