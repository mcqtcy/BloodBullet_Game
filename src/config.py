# -*- coding: utf-8 -*-
"""
《血弹》 BLOOD BULLET
数值配表 —— 所有可调参数集中在此文件，改数值不用动逻辑。

设计核心：HP 同时是生命资源与攻击资源（资源二义性）。
开枪消耗 HP，击杀回复 HP。杀不死就活不下去，但开枪本身在杀你。
"""

# ---------- 屏幕 ----------
WIDTH, HEIGHT = 1280, 720
FPS = 60

# ---------- 配色 ----------
BG         = (13, 17, 23)
GRID       = (17, 23, 33)
PLAYER     = (78, 205, 196)
PLAYER_HURT= (255, 120, 120)
BULLET     = (255, 214, 102)
EBULLET    = (214, 92, 214)
HP_BAR     = (233, 69, 96)
HP_BAR_LOW = (255, 64, 64)
SHIELD     = (140, 220, 255)
WHITE      = (232, 238, 246)
GREY       = (118, 132, 150)
DARKGREY   = (52, 62, 76)
PANEL      = (20, 26, 36)
PANEL_EDGE = (46, 60, 78)
GOLD       = (255, 196, 87)
HEAL       = (110, 226, 146)

ENEMY_COLORS = {
    "chaser":  (255, 86, 86),
    "shooter": (200, 120, 255),
    "charger": (255, 160, 60),
    "elite":   (255, 96, 160),
}

# ---------- 玩家 ----------
P_MAX_HP      = 120.0     # 生命上限（也是弹药上限的思想上限）
P_SPEED       = 265.0     # 移动速度 px/s
P_RADIUS      = 11
P_INVULN      = 0.55      # 受击无敌帧
P_FIRE_CD     = 0.18      # 射击冷却（≈5.5 发/秒）
P_SHOT_COST   = 3.0       # 每发消耗 HP —— 核心张力来源
P_BULLET_DMG  = 10.0
P_BULLET_SPD  = 900.0
P_BULLET_R    = 4
P_KILL_HEAL   = 14.0      # 击杀回血保底值
KILL_HEAL_RATIO = 1.35     # 击杀返还：在该怪身上消耗的血量的倍数（核心经济系数）

# ---------- 子弹形态 ----------
# 散弹：一次 3 发扇形，总消耗不变，单发伤害打折——贴脸三中才回本，远了就亏
SPREAD_COUNT   = 3
SPREAD_ANGLE   = 9.0       # 每侧偏角（度）
SPREAD_DMG     = 0.60      # 单发伤害系数
# 三连发：一次扣双倍血，三发同向快速点射，单发 80% 伤害
BURST_COUNT    = 3
BURST_GAP      = 0.06      # 两发之间的间隔（秒）
BURST_DMG      = 0.90      # 单发伤害系数
BURST_COST_MULT = 2        # 一次触发的血量倍数（用户要求：双倍）

# ---------- 敌人 ----------
ENEMY = {
    "chaser": dict(
        hp=20.0, speed=86.0, r=14, dmg=8.0, heal=12.0, score=10,
        color=ENEMY_COLORS["chaser"], label="追击者",
    ),
    "shooter": dict(
        hp=16.0, speed=68.0, r=13, dmg=7.0, heal=13.0, score=14,
        color=ENEMY_COLORS["shooter"], label="远程手",
        keep_dist=250.0, shoot_cd=1.55, bullet_spd=300.0, bullet_dmg=7.0,
    ),
    "charger": dict(
        hp=34.0, speed=55.0, r=17, dmg=16.0, heal=18.0, score=18,
        color=ENEMY_COLORS["charger"], label="冲锋者",
        charge_speed=430.0, windup=0.62, charge_cd=2.4, charge_time=0.55,
    ),
}

ELITE_MULT = dict(hp=5.0, dmg=1.6, r=1.85, heal=5.0, score=5.0, speed=0.85)

# ---------- 波次 ----------
WAVE_BASE_COUNT = 3
WAVE_GROW       = 1.25       # 每波敌人数 = base + wave*grow
WAVE_GAP        = 2.0        # 波次间隔秒
ELITE_EVERY     = 5          # 每 5 波一只精英
MAX_ALIVE       = 26         # 同屏敌人上限

# ---------- 经验与升级 ----------
# 击杀攒经验，满则三选一。经验 = 敌人的 score（小怪 10~18，精英 ×5 分数，再 ×ELITE_XP_MULT 经验）
# 0.9.2 调整：30/1.35 → 35/1.75。
# 原来 12 个词条、一局能拿满 12 次，等于没有取舍；改后一局 6~8 次，必须挑路线。
# 曲线形状：前三级两三只怪就升，中段十几只，十级之后一级要八十多只普通怪（或 7~9 只精英）。
XP_BASE   = 35               # 1 级升 2 级所需
XP_GROWTH = 1.75             # 每级需求递乘
ELITE_XP_MULT = 2            # 精英的经验是它分数的 2 倍，让「打精英」成为一条成长路径

# ---------- 升级词条池 ----------
# 全部围绕「血=弹」核心循环设计，没有一个是无关的凑数项
# 0.9.3 平衡：狂暴加成长上限、扩容 4→3、狂热 40%→30%，并新增散弹 / 三连发两个形态词条
# form 字段 = 子弹形态，三者互斥：选了其中一个，另外两个不再出现在词条池里
# 1.0.0 起词条可叠级：普通词条最多 3 级，三种子弹形态仍然唯一（max_level=1）。
# levels 是每一级对应的实际效果说明，三选一卡片会按下一级自动展示。
UPGRADES = [
    dict(id="mag",      name="扩容弹匣", desc="每次击杀多回复 4 点生命",                     icon="＋", max_level=3,
         levels=["每次击杀多回复 4 点生命", "每次击杀多回复 8 点生命", "每次击杀多回复 12 点生命"]),
    dict(id="hot",      name="高温弹",   desc="子弹伤害 +4，但每次开火多消耗 1 点生命",       icon="火", max_level=3,
         levels=["子弹伤害 +4，每次开火多消耗 1 点生命", "子弹伤害 +8，每次开火多消耗 2 点生命", "子弹伤害 +12，每次开火多消耗 3 点生命"]),
    dict(id="pierce",   name="穿透弹",   desc="子弹可穿透 1 个额外敌人",                     icon="穿", max_level=3,
         levels=["子弹可穿透 1 个额外敌人", "子弹可穿透 2 个额外敌人", "子弹可穿透 3 个额外敌人"]),
    dict(id="spread",   name="散弹",     desc="一次打出 3 发扇形弹，单发伤害 60%，总消耗不变", icon="散", form="bullet", max_level=1,
         levels=["一次打出 3 发扇形弹，单发伤害 60%，总消耗不变"]),
    dict(id="burst",    name="三连发",   desc="一次扣双倍生命，连打 3 发，单发伤害 90%",       icon="连", form="bullet", max_level=1,
         levels=["一次扣双倍生命，连打 3 发，单发伤害 90%"]),
    dict(id="heavy",    name="重弹",     desc="子弹体积翻倍、速度降低，伤害 +60%",            icon="重", form="bullet", max_level=1,
         levels=["子弹体积翻倍、速度降低，伤害 +60%"]),
    dict(id="staunch",  name="止血",     desc="生命低于 35% 时，击杀回复翻倍",               icon="止", max_level=3,
         levels=["生命低于 35% 时，击杀回复翻倍", "生命低于 40% 时，击杀回复 ×2.25", "生命低于 45% 时，击杀回复 ×2.5"]),
    dict(id="predator", name="掠食",     desc="击杀后 1.5 秒内再击杀，额外回复 6 点生命",    icon="掠", max_level=3,
         levels=["击杀后 1.5 秒内再击杀，额外回复 6 点生命", "击杀后 1.5 秒内再击杀，额外回复 9 点生命", "击杀后 1.5 秒内再击杀，额外回复 12 点生命"]),
    dict(id="shield",   name="血盾",     desc="每 12 秒获得 1 层护盾，护盾可抵扣一次射击消耗", icon="盾", max_level=3,
         levels=["每 12 秒获得 1 层护盾，护盾可抵扣一次射击消耗", "每 10 秒获得 1 层护盾，护盾可抵扣一次射击消耗", "每 8 秒获得 1 层护盾，护盾可抵扣一次射击消耗"]),
    dict(id="recycle",  name="回收",     desc="暴击时返还 3 点生命",                          icon="回", max_level=3,
         levels=["暴击时返还 3 点生命", "暴击时返还 5 点生命", "暴击时返还 7 点生命"]),
    dict(id="frenzy",   name="狂热",     desc="射速提升 30%",                                 icon="快", max_level=3,
         levels=["射速提升 30%", "射速提升 45%", "射速提升 60%"]),
    dict(id="silent",   name="静默",     desc="静止 1 秒后，每次开火少消耗 1 点",             icon="静", max_level=3,
         levels=["静止 1 秒后，每次开火少消耗 1 点", "静止 1 秒后，每次开火少消耗 2 点", "静止 1 秒后，每次开火少消耗 3 点"]),
    dict(id="precision",name="精算",     desc="连续命中 5 发后，下一发不消耗生命",            icon="算", max_level=3,
         levels=["连续命中 5 发后，下一发不消耗生命", "连续命中 4 发后，下一发不消耗生命", "连续命中 3 发后，下一发不消耗生命"]),
    dict(id="berserk",  name="狂暴",     desc="生命每缺 10 点，子弹伤害 +3（最多 +12）",       icon="暴", max_level=3,
         levels=["生命每缺 10 点，子弹伤害 +3（最多 +12）", "生命每缺 10 点，子弹伤害 +6（最多 +16）", "生命每缺 10 点，子弹伤害 +9（最多 +20）"]),
]

# ---------- 存档 ----------
SAVE_FILE = "highscore.json"

