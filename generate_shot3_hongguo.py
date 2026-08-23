
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

prompt = """请参考附带的图片（古代少女沈清与盲眼母亲的2.5D微写实红果漫剧风格插画）。请严格保持同一对母女的角色特征、面部五官骨相、发型发饰、服饰色彩（沈清为浅灰蓝粗布汉服襦裙+木簪，母亲为深棕粗布衣裙）以及唯美微写实国漫CG艺术画风，画面为竖屏9:16。

【画面内容】：
一段凄凉压抑的记忆闪回场景。
在古代一座气派豪华的大商贾宅院厚重的朱红色大门外。天空飘着凄冷细雨，湿漉漉的青石板路面泛着冷光。
十六岁的沈清（身穿浅灰蓝粗布衣）神情凄楚但眼神隐忍坚强，一手紧紧搀扶着四十岁的盲眼母亲（身穿深棕粗布衣，双目含泪失焦），母女二人身上只挎着一个简陋的小布包裹，被无情地赶出家门。
在正缓缓合上的厚重朱漆大门缝隙中，隐约露出一只身穿绫罗绸缎的华贵男子手掌，阴冷地拿着一张盖着官印的房契与酒楼地契。
冷色调电影级光影，淅沥雨丝与青石反光，强烈的情绪张力与被夺家产的悲凉感，红果漫剧高颜值质感。严禁文字、标志或水印，严禁拼接多图。"""

ref = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_2.png'
out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_3.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=ref, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

