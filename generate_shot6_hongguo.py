
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

prompt = """请参考附带的图片（古代少女沈清的红果漫剧风格2.5D微写实国漫CG插画）。请严格保持同一少女的角色特征、精致鹅蛋脸、清秀杏眼、自然通透白皙肤色、半挽黑发木簪发型、浅灰蓝粗布交领汉服襦裙以及唯美微写实国漫CG艺术画风，画面为竖屏9:16。

【画面内容】：
十六岁的沈清正站在破旧茅屋中间。
她身前空气中浮现着一个半透明、泛着幽幽淡蓝色微光的科幻仙侠感系统光幕面板（光幕上只有简洁发光的美食餐车与食材图标粒子，没有任何文字或字母）。
在沈清摊开的白皙手掌上方，一包用复古牛皮纸绳密封包裹的大包烹饪炸鸡调料凭空凝结出现，周围环绕着星星点点的幽蓝粒子光晕。
沈清神情极度震惊而惊喜，杏眼睁大；同时她正警惕而好奇地转头看向背景中紧闭的破旧木门（门外正传来急促的敲门声）。
幽蓝色的系统面板微光与茅屋内温暖的晨曦交织，形成强烈的奇幻与短剧爽点氛围，特写半身构图，红果漫剧高颜值爆款质感。严禁任何可读文字、标志或水印，严禁拼接多图。"""

ref = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_5.png'
out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_6.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=ref, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

