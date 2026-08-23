import sys, json, time
sys.path.insert(0, r'F:\aide\server')
from shared_runtime import runtime

tasks_data = [
    {
        "shot_index": 1,
        "title": "《满朝文武都被我馋哭了》EP01 Shot 1 爆炸穿越 [Flow 6s]",
        "dialogue": "轰——！五星级主厨沈清，死前还在心疼锅里那道菜。",
        "image_path": r"F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_1.png",
        "prompt": "Create exactly a 6-second vertical 9:16 video based on the reference image.\n[Character Note]: Entirely original fictional anime chef named Xiao Qing, not a real person.\n0-2s: The anime chef rapidly shakes the black iron wok as a dramatic flame flares up from under the wok, bright firelight illuminating her shocked and focused face.\n2-4s: Hot airflow slightly moves stray hair and apron edges, camera does a controlled impact shake, sparks and white steam billow toward the lens.\n4-6s: Blinding warm light and fire glow rapidly fill the entire screen, creating a clean whiteout transition.\nOriginal 2.5D Chinese anime illustration, no dialogue, no visible injury, stable facial features.",
        "status": "completed"
    },
    {
        "shot_index": 2,
        "title": "《满朝文武都被我馋哭了》EP01 Shot 2 破屋初醒 [Flow 8s]",
        "dialogue": "再睁眼，她却躺进了一间四处漏风的破屋。床边的妇人摸索着靠近：“闺女，你醒了？”",
        "image_path": r"F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_2.png",
        "prompt": "Create exactly an 8-second vertical 9:16 video based on the reference image.\n[Character Note]: Entirely original fictional anime character, not a celebrity.\n0-3s: The 16-year-old girl slowly opens her almond eyes and sits up on the wooden bed in the poor cottage.\n3-6s: Her blind mother hears the sound, tearfully searches with hands, gently touches her sleeve, mouthing words.\n6-8s: The girl looks down at her mother's trembling hand with deep emotion. Subtle cinematic motion, 2.5D anime style.",
        "status": "draft"
    },
    {
        "shot_index": 3,
        "title": "《满朝文武都被我馋哭了》EP01 Shot 3 家产被夺 [即梦 5s]",
        "dialogue": "陌生记忆涌入脑海：父亲意外离世，堂哥霸占酒楼，将她们母女赶出家门；母亲也因此哭瞎了双眼。",
        "image_path": r"F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_3.png",
        "prompt": "Create exactly a 5-second vertical 9:16 video based on the reference image.\n[Character Note]: Entirely original fictional anime character, not a celebrity.\n0-2s: Heavy red mansion gate slowly closes in the cold rain, showing a hand holding a deed from inside.\n2-5s: The girl holds the small cloth bundle tightly, protecting her blind mother as they take a step back in the light rain. Slow camera pull-back.",
        "status": "draft"
    },
    {
        "shot_index": 4,
        "title": "《满朝文武都被我馋哭了》EP01 Shot 4 第一次叫娘 [Flow 8s]",
        "dialogue": "沈清在现代从未有过亲人。既然占了原主的身体，她会替原主照顾好母亲。“娘，我没事。您坐着，我去拿吃的。”",
        "image_path": r"F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_4.png",
        "prompt": "Create exactly an 8-second vertical 9:16 video based on the reference image.\n[Character Note]: Entirely original fictional anime character, not a celebrity.\n0-3s: The girl gently holds her mother's arms, guiding her to sit steadily on the bed.\n3-6s: Mother smiles through tears, touching the girl's cheek; girl slightly leans into the hand, mouthing 'Mother'.\n6-8s: Warm morning light pours in through the broken roof, peaceful emotional scene.",
        "status": "draft"
    },
    {
        "shot_index": 5,
        "title": "《满朝文武都被我馋哭了》EP01 Shot 5 两个粗面馒头 [即梦 5s]",
        "dialogue": "锅里只剩两个粗面馒头。五星级大厨沈清咬下一口，第一次被一顿饭难吃到沉默。",
        "image_path": r"F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_5.png",
        "prompt": "Create exactly a 5-second vertical 9:16 video based on the reference image.\n[Character Note]: Entirely original fictional anime character, not a celebrity.\n0-2s: The girl slowly chews the dark coarse bun, swallowing with obvious difficulty.\n2-5s: She looks down at the bun with wide eyes and a deadpan, deeply disgusted funny expression. Subtle camera push-in.",
        "status": "draft"
    },
    {
        "shot_index": 6,
        "title": "《满朝文武都被我馋哭了》EP01 Shot 6 美食系统绑定 [Flow 8s]",
        "dialogue": "【美食系统绑定成功。任务：卖出脆皮炸鸡一千份。奖励：白银五百两。】门外忽然响起敲门声：“是你家订的鸡肉吗？”",
        "image_path": r"F:\MoneyPrinterTurbo\storage\story_sessions\manchao_food_ep01_20260820\images\shot_6.png",
        "prompt": "Create exactly an 8-second vertical 9:16 video based on the reference image.\n[Character Note]: Entirely original fictional anime character, not a celebrity.\n0-3s: Glowing blue holographic panel particles shimmer, spice packet gently rests in her palm.\n3-6s: Clear rapid knocking sounds come from the wooden door in background.\n6-8s: The girl quickly and alertly turns her head toward the door, suspenseful cliffhanger.",
        "status": "draft"
    }
]

now_iso = time.strftime('%Y-%m-%dT%H:%M:%S')
new_tasks = []
for item in tasks_data:
    task = {
        "task_id": f"task-media-shot-{item['shot_index']:02d}",
        "parent_task_id": None,
        "title": item["title"],
        "text": f"{item['title']} | {item['dialogue']} | {item['prompt']}",
        "source": "primary_ide",
        "target_ide": None,
        "project": r"F:\MoneyPrinterTurbo",
        "status": item["status"],
        "priority": "medium",
        "image": None,
        "owned_paths": [],
        "worktree_path": None,
        "result_ref": None,
        "summary": None,
        "error": None,
        "metadata": {
            "surface": "web",
            "task_type": "media_shot",
            "project_scope": "global",
            "plugin_id": "video-workflow",
            "contract_version": 1,
            "shot_index": item["shot_index"],
            "image_path": item["image_path"],
            "prompt": item["prompt"],
            "dialogue": item["dialogue"]
        },
        "app_version": "1.0.15",
        "git_version": "1339ee8",
        "created_at": now_iso,
        "updated_at": now_iso,
        "queued_at": None,
        "started_at": None,
        "completed_at": None,
        "retry_count": 0
    }
    new_tasks.append(task)

runtime.write_tasks(new_tasks)
print(f"Successfully wrote {len(new_tasks)} media shot tasks to runtime.")

