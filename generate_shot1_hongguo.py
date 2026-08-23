
import sys, os, time
from pathlib import Path

sys.path.insert(0, r'F:\aide\server')
import chatgpt_image_harvest as c

# 红果漫剧爆款风格：写实五官比例与骨相 + 精致国漫CG质感 + 唯美高颜值 + 电影级光影 + 竖屏9:16
prompt = """请生成一张高质量竖屏9:16短剧漫剧插画，采用国内红果/抖音爆款动态漫剧的【精致2.5D微写实国漫CG风格】（类似《完美世界》《眷思量》唯美高颜值写实国风CG动漫，既有写实立体的五官骨相与细腻皮肤质感，又有动漫的精致唯美，绝非简陋2D平涂，也非真人摄影）。

【画面主角】：
沈清，23岁中国顶尖女主厨。顶级骨相美人，精致小巧的鹅蛋脸，明亮灵动的清秀杏眼，微翘长睫毛，秀气直鼻，自然红润唇色，皮肤白皙细腻带有通透微光。黑色秀发干练挽成高发髻，几缕碎发随动态飘散。
身穿合身挺括的纯白双排扣高级主厨制服，系深灰色修身围裙，身姿飒爽，眼神专注中透着震惊。

【场景与动态】：
在现代奢华的五星级酒店不锈钢后厨。沈清手持黑色铁炒锅，锅底猛然窜起一道剧烈耀眼的橘红色爆炒火焰！
强烈的火光映照在她精致震惊的侧颜与白皙脖颈上，形成戏剧性的冷暖对比光影（背景不锈钢冷蓝光与前方橘红火光）。
动态低机位半身特写构图，空气中弥漫着细腻的水汽与点点飞溅的火星，电影感镜头景深。

【画面要求】：
单张独立9:16竖屏画面，严禁九宫格拼图。
红果漫剧爆款高颜值画风，人物面部极其精致立体，细节丰富。
严禁画面出现任何文字、对话框、水印或台标。"""

out_p = r'F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_1_hongguo.png'

ts = time.time()
ok, msg = c.dispatch_i2i_to_chatgpt(prompt, image_path=None, force_new_chat=True)
print(f"DISPATCH_RESULT: {ok} {msg}", flush=True)

harvested = c.harvest_image(out_p, ts, timeout_sec=90)
print(f"HARVEST_RESULT: {harvested}", flush=True)

