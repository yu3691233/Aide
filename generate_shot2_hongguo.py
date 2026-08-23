
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

prompt = """请参考附带的图片（女主厨沈清的红果漫剧风格2.5D微写实国漫CG插画）。请严格保持同一人物的面部五官比例、骨相特征、精致鹅蛋脸、灵动杏眼、自然通透肤色以及相同的红果漫剧爆款唯美高颜值画风，画面为竖屏9:16。

【画面内容】：
在古代一间四处漏风、极为破旧的茅草屋内。十六岁的古代少女沈清（刚穿越苏醒）正从硬邦邦的木板床上坐起身。虽然因刚生病初愈面容略显苍白憔悴，但双眸清亮有神、神情机敏。她留着黑色长发半挽、斜插一支朴素木簪，身穿浅灰蓝色的粗布交领汉服襦裙，衣着朴素但整洁端庄。
床边坐着一位约四十岁的古代妇人（沈母），面容端庄温婉但带着操劳与憔悴泪痕，身穿褪色深棕粗布衣裙，头发挽成朴素低髻；沈母双眼无神涣散（双目失明），眼角泛着泪光，正带着极度担忧与惊喜，颤巍巍地伸出一只手在床沿摸索着想要触碰女儿。
破屋顶有几处瓦片缺口漏下清晨的微光，纸糊的破木窗，墙角随意堆着两三个破陶罐。
光影细腻唯美，充满母女相依为命的心酸与温情氛围，电影级构图，唯美写实国漫质感。严禁文字、标志或水印，严禁拼接多图。"""

ref = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_1.png'
out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_2.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=ref, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

