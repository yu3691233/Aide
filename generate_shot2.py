
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

prompt = """请参考附带的图片（女主厨沈清的2.5D国漫厚涂插画）。请严格保持同一人物的面部特征、鹅蛋脸、清秀杏眼、自然白皙肤色以及相同的2.5D国漫厚涂插画艺术风格，画面为竖屏9:16。

【画面内容】：
在古代一间四处漏风、破旧不堪的茅屋中。十六岁的古代少女沈清刚从硬邦邦的木板床上坐起身，神情略带苍白但眼神清明机敏。她长黑发半挽、插着一支朴素的素木簪，身穿浅灰蓝色的粗布交领襦裙。
床边坐着一位约四十岁的古代妇人（沈母），面容温婉但带着憔悴泪痕，身穿褪色棕色粗布衣裙，头发盘成简单的低髻；沈母双眼无神涣散（双目失明），正带着担忧与喜悦用手摸索着伸向床上的女儿。
破屋顶有几处缝隙透下微弱的晨光，纸糊的破窗，角落堆着几个破瓦罐。
画面充满浓厚的温情与心酸感，光影细腻，电影级氛围，精致国漫厚涂风格。严禁真人写实，严禁文字、标志或水印，严禁拼接多图。"""

ref = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_1.png'
out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_2.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=ref, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

