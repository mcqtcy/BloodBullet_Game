# -*- coding: utf-8 -*-
"""平衡测试实验室：多机器人 × 多策略 × 固定种子批量模拟。

用法：
    python balance_lab.py --seeds 1-8 --bots kite,rusher,mid --report ../docs/平衡测试实验室报告.md --json ../docs/平衡测试实验室数据.json
    python balance_lab.py --seeds 1-8 --bots kite,rusher --forms spread,burst,heavy,none

三类机器人（都基于「瞄准偏差 ≤ 阈值才开火」，不再无脑扫射）：
    kite   原策略：贴到 210px 内就后撤，适合测三连发/远程消耗
    mid    中距：保持约 170px，进 120px 退、超 240px 追，带横向绕走
    rusher 贴脸：主动压到 70px 左右并横向绕走，专门测散弹/重弹这类近距离形态
每个机器人有各自的词条优先级，升级时按优先级选，不再无脑选第一张。
"""
import os
import sys
import json
import math
import random
import argparse
from collections import Counter, OrderedDict

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import pygame  # noqa: E402
from pygame.math import Vector2  # noqa: E402
import config as C  # noqa: E402
from game import Game  # noqa: E402


class FrameKeys:
    def __init__(self, pressed=()):
        self.pressed = set(pressed)

    def __getitem__(self, k):
        return k in self.pressed


# prefer 里的顺序 = 有就优先拿；同一个 id 可以一路叠到 Lv.3
BOTS = {
    "kite": {
        "label": "风筝（原策略）",
        "desc": "目标进入 210px 就后撤，准星偏差 ≤7° 才开火",
        "retreat": 210.0, "approach": 0.0, "desired": (150.0, 210.0),
        "fire_range": 620.0, "cone": 7.0, "strafe": 0.0,
        "prefer": ["burst", "frenzy", "precision", "recycle", "berserk", "shield",
                   "mag", "pierce", "predator", "silent", "staunch", "hot", "heavy", "spread"],
    },
    "mid": {
        "label": "中距",
        "desc": "保持约 170px：进 120px 退、超 240px 追，边走边打",
        "retreat": 120.0, "approach": 240.0, "desired": (120.0, 240.0),
        "fire_range": 380.0, "cone": 8.0, "strafe": 0.8,
        "prefer": ["burst", "spread", "frenzy", "precision", "recycle", "shield",
                   "mag", "pierce", "staunch", "predator", "silent", "berserk", "heavy", "hot"],
    },
    "rusher": {
        "label": "贴脸",
        "desc": "主动压到约 70px 并横向绕走，专门给散弹/重弹发挥空间",
        "retreat": 45.0, "approach": 95.0, "desired": (45.0, 95.0),
        "fire_range": 230.0, "cone": 10.0, "strafe": 1.0,
        "prefer": ["spread", "heavy", "staunch", "berserk", "frenzy", "mag",
                   "predator", "recycle", "shield", "pierce", "silent", "precision", "hot", "burst"],
    },
}


def _nearest(g):
    target, best = None, 1e18
    for e in g.enemies:
        d2 = (e.pos - g.player.pos).length_squared()
        if d2 < best:
            best, target = d2, e
    return target, best


def _move_keys(move):
    pressed = set()
    if move.x > 0.3:
        pressed.add(pygame.K_d)
    elif move.x < -0.3:
        pressed.add(pygame.K_a)
    if move.y > 0.3:
        pressed.add(pygame.K_s)
    elif move.y < -0.3:
        pressed.add(pygame.K_w)
    return pressed


def _bot_inputs(g, profile, bot_rng, jitter, strafe_sign):
    target, best = _nearest(g)
    p = g.player
    if target is not None:
        mouse = (target.pos.x + bot_rng.uniform(-jitter, jitter),
                 target.pos.y + bot_rng.uniform(-jitter, jitter))
    else:
        mouse = (p.pos.x + 240, p.pos.y)

    move = Vector2()
    if target is not None:
        to_t = target.pos - p.pos
        dist = to_t.length()
        direction = to_t.normalize() if dist > 1e-6 else Vector2(1, 0)
        if dist < profile["retreat"]:
            move = -direction
        elif profile["approach"] > 0 and dist > profile["approach"]:
            move = direction
        else:
            # 在舒适距离内：按策略横向绕走，避免站桩（值越高绕得越明显）
            if profile["strafe"] > 0:
                side = Vector2(-direction.y, direction.x) * strafe_sign
                move = side * profile["strafe"]
        # 贴墙时不往墙里走：被逼到角落就往切线方向滑
        if p.pos.x < 46 and move.x < 0:
            move.x = 0
        if p.pos.x > C.WIDTH - 46 and move.x > 0:
            move.x = 0
        if p.pos.y < 46 and move.y < 0:
            move.y = 0
        if p.pos.y > C.HEIGHT - 46 and move.y > 0:
            move.y = 0
    return target, mouse, _move_keys(move)


def _wants_fire(g, target, profile):
    if g.state != "playing" or target is None:
        return False
    to_t = target.pos - g.player.pos
    dist = to_t.length()
    if not (1 < dist < profile["fire_range"]):
        return False
    cos = max(-1.0, min(1.0, g.player.aim.dot(to_t.normalize())))
    return math.degrees(math.acos(cos)) <= profile["cone"]


def _form_entry(uid):
    """按 open_upgrade 的格式构造一张指定形态卡，用于强制形态对照。"""
    for u in C.UPGRADES:
        if u["id"] == uid:
            item = dict(u)
            item["_current_level"] = 0
            item["_next_level"] = 1
            levels = u.get("levels")
            if levels:
                item["desc"] = levels[0]
            return item
    raise KeyError("未知形态: %s" % uid)


def _choose_upgrade(g, profile, force_form=None):
    opts = g.pending_upgrades
    if not opts:
        return 0
    if force_form:
        if force_form != "none":
            for i, u in enumerate(opts):
                if u["id"] == force_form:
                    return i
        # 限定了形态就跳过其他形态，避免提前锁死
        valid = [i for i, u in enumerate(opts)
                 if not u.get("form") or u["id"] == force_form]
    else:
        valid = list(range(len(opts)))
    if not valid:
        valid = list(range(len(opts)))
    for pid in profile["prefer"]:
        for i in valid:
            if opts[i]["id"] == pid:
                return i
    return valid[0]


def simulate(seed, bot_name, max_seconds=180.0, force_form=None, jitter=16):
    profile = BOTS[bot_name]
    random.seed(seed)
    g = Game()
    g.reset()
    g.spawn_wave()
    g.state = "playing"
    bot_rng = random.Random(seed * 100003 + 17)
    ticks = 0
    limit = int(max_seconds * C.FPS)
    strafe_sign = 1.0
    strafe_clock = 0

    while g.state != "dead" and ticks < limit:
        ticks += 1
        if g.state == "upgrade":
            # 强制形态：第一次升级直接把指定形态塞进三选一，保证每个对照局真的拿到它
            if force_form and force_form != "none" and g.player.form is None:
                idx = next((i for i, u in enumerate(g.pending_upgrades)
                            if u["id"] == force_form), None)
                if idx is None:
                    g.pending_upgrades[-1] = _form_entry(force_form)
                    idx = len(g.pending_upgrades) - 1
                g.choose_upgrade(idx)
            else:
                idx = _choose_upgrade(g, profile, force_form)
                g.choose_upgrade(idx)
            continue

        target, mouse, keys = _bot_inputs(g, profile, bot_rng, jitter, strafe_sign)
        g.update(1.0 / C.FPS, FrameKeys(keys), Vector2(*mouse))

        # 每隔约 1.5 秒换一次绕走方向，避免一直贴墙或绕圈
        strafe_clock += 1
        if strafe_clock >= C.FPS * 1.5:
            strafe_clock = 0
            strafe_sign *= -1.0

        if _wants_fire(g, target, profile):
            new = g.player.try_fire()
            if new:
                g.bullets.extend(new)

    p = g.player
    return {
        "seed": seed,
        "bot": bot_name,
        "force_form": force_form or "free",
        "dead": g.state == "dead",
        "seconds": round(ticks / C.FPS, 1),
        "wave": g.wave,
        "kills": g.kills,
        "score": g.score,
        "level": p.level,
        "form": p.form or "none",
        "shots_fired": p.shots_fired,
        "shots_hit": p.shots_hit,
        "accuracy": round(p.shots_hit / p.shots_fired, 4) if p.shots_fired else 0.0,
        "hp_spent": round(p.hp_spent, 1),
        "hp_healed": round(p.hp_healed, 1),
        "hp_net": round(p.hp_spent - p.hp_healed, 1),
        "damage_dealt": round(p.damage_dealt, 1),
        "upgrades": {u: p.upgrade_level(u) for u in
                     [x["id"] for x in C.UPGRADES] if p.upgrade_level(u) > 0},
        "picks": sum(p.upgrade_level(x["id"]) for x in C.UPGRADES),
        "cause": g.death_cause[0] if g.death_cause else "超时未死",
    }


def summarize(runs):
    n = len(runs)
    if not n:
        return {}
    fires = sum(r["shots_fired"] for r in runs)
    hits = sum(r["shots_hit"] for r in runs)
    forms = Counter(r["form"] for r in runs)
    causes = Counter(r["cause"] for r in runs)
    up_counter = Counter()
    max_lv = Counter()
    for r in runs:
        for uid, lv in r["upgrades"].items():
            up_counter[uid] += 1
            if lv >= 3:
                max_lv[uid] += 1
    return {
        "runs": n,
        "deaths": sum(1 for r in runs if r["dead"]),
        "avg_wave": round(sum(r["wave"] for r in runs) / n, 2),
        "max_wave": max(r["wave"] for r in runs),
        "avg_kills": round(sum(r["kills"] for r in runs) / n, 1),
        "avg_seconds": round(sum(r["seconds"] for r in runs) / n, 1),
        "accuracy": round(hits / fires, 4) if fires else 0.0,
        "avg_damage": round(sum(r["damage_dealt"] for r in runs) / n, 1),
        "avg_hp_net": round(sum(r["hp_net"] for r in runs) / n, 1),
        "avg_picks": round(sum(r["picks"] for r in runs) / n, 1),
        "forms": dict(forms),
        "causes": dict(causes),
        "upgrade_pick_rate": dict(up_counter.most_common()),
        "max_level_count": dict(max_lv.most_common()),
    }


def parse_seeds(text):
    lo, _, hi = text.partition("-")
    if hi:
        return list(range(int(lo), int(hi) + 1))
    return [int(x) for x in text.split(",") if x.strip()]


def build_md(result):
    L = ["# 平衡测试实验室报告", "",
         "- 生成方式：`python src/balance_lab.py`（无头模拟，固定种子 + 独立随机源）",
         "- 数据文件：`docs/平衡测试实验室数据.json`",
         f"- 参数：每局上限 {result['meta']['max_seconds']} 秒，种子 {result['meta']['seeds']}，"
         f"瞄准抖动 ±{result['meta']['jitter']}px", "",
         "## 一、机器人策略", "",
         "| 机器人 | 策略 | 行为 |", "|---|---|---|"]
    for key, prof in BOTS.items():
        L.append(f"| `{key}` | {prof['label']} | {prof['desc']} |")

    L += ["", "## 二、总体结果（自由选词条）", "",
          "| 机器人 | 局数 | 阵亡 | 平均波次 | 最高波次 | 平均击杀 | 平均存活(s) | 命中率 | 平均伤害 | 平均净耗血 | 平均词条数 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for bot, s in result["summary"]["free"].items():
        L.append(f"| `{bot}` | {s['runs']} | {s['deaths']}/{s['runs']} | {s['avg_wave']} | {s['max_wave']} | "
                 f"{s['avg_kills']} | {s['avg_seconds']} | {s['accuracy']*100:.1f}% | {s['avg_damage']} | "
                 f"{s['avg_hp_net']} | {s['avg_picks']} |")
    L += ["", "> 净耗血 = 开火消耗 − 击杀回血；越低说明这一局越“打得回来”。超时未死会截尾，看平均存活时间时注意。", ""]

    if result["summary"].get("ablation"):
        L += ["## 三、子弹形态对照（强制形态，同一批机器人与种子）", "",
              "| 形态 | 机器人 | 局数 | 阵亡 | 平均波次 | 最高波次 | 平均击杀 | 平均存活(s) | 命中率 | 平均伤害 | 平均净耗血 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for key in result["ablation_order"]:
            bot, form = key.split("|")
            s = result["summary"]["ablation"][key]
            form_label = {"none": "纯直射（不拿形态）", "spread": "散弹", "burst": "三连发", "heavy": "重弹"}.get(form, form)
            L.append(f"| {form_label} | `{bot}` | {s['runs']} | {s['deaths']}/{s['runs']} | {s['avg_wave']} | {s['max_wave']} | "
                     f"{s['avg_kills']} | {s['avg_seconds']} | {s['accuracy']*100:.1f}% | {s['avg_damage']} | {s['avg_hp_net']} |")
        L.append("")

    L += ["## 四、词条选择与叠级情况（自由模式）", "",
          "| 机器人 | 词条获取率（出现该词条的局/总局数） | 升到 Lv.3 的局数 | 形态分布与死亡原因 |",
          "|---|---|---|---|"]
    name_map = {u["id"]: u["name"] for u in C.UPGRADES}
    for bot, s in result["summary"]["free"].items():
        n = s["runs"]
        picks = "、".join(f"{name_map.get(k, k)} {v}/{n}" for k, v in list(s["upgrade_pick_rate"].items())[:8])
        maxed = "、".join(f"{name_map.get(k, k)} {v}" for k, v in s["max_level_count"].items()) or "无"
        causes = "、".join(f"{k} {v}" for k, v in s["causes"].items())
        form_dist = "、".join(f"{ {'none':'无形态','spread':'散弹','burst':'三连发','heavy':'重弹'}.get(k, k)} {v}"
                              for k, v in s["forms"].items())
        L.append(f"| `{bot}` | {picks} | {maxed} | {form_dist}；{causes} |")
    L.append("")

    L += ["## 五、结论", ""]
    free = result["summary"]["free"]
    ranked = sorted(free.items(), key=lambda kv: kv[1]["avg_wave"], reverse=True)
    L.append("- 自由模式下平均波次排序：" + " > ".join(
        f"`{b}` {s['avg_wave']}" for b, s in ranked) + "。")
    if result["summary"].get("ablation"):
        for bot in result["meta"]["bots"]:
            rows = [(k.split("|")[1], v["avg_wave"]) for k, v in result["summary"]["ablation"].items()
                    if k.startswith(bot + "|")]
            if rows:
                rows.sort(key=lambda x: x[1], reverse=True)
                L.append(f"- `{bot}` 的形态排序：" + " > ".join(
                    f"{ {'spread':'散弹','burst':'三连发','heavy':'重弹','none':'纯直射'}.get(f, f)} {w}" for f, w in rows) + "。")
    L += ["- 每个组合样本量有限（见上表局数），结论用于发现明显失衡和回归，不替代大量样本的统计检验。", ""]

    L += ["## 六、逐局明细", "",
          "| 机器人 | 限制 | 种子 | 结果 | 波次 | 击杀 | 存活(s) | 词条 | 形态 | 命中率 | 伤害 | 净耗血 | 死因 |",
          "|---|---|---:|---|---:|---:|---:|---|---|---:|---:|---:|---|"]
    for r in result["runs"]:
        L.append(f"| `{r['bot']}` | {r['force_form']} | {r['seed']} | {'阵亡' if r['dead'] else '超时'} | {r['wave']} | "
                 f"{r['kills']} | {r['seconds']} | {r['picks']} | {r['form']} | {r['accuracy']*100:.0f}% | "
                 f"{r['damage_dealt']} | {r['hp_net']} | {r['cause']} |")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="BloodBullet 多机器人平衡测试实验室")
    ap.add_argument("--seeds", default="1-8", help="种子范围，如 1-8 或 1,3,5")
    ap.add_argument("--bots", default="kite,rusher,mid")
    ap.add_argument("--max-seconds", type=float, default=180.0)
    ap.add_argument("--jitter", type=float, default=16.0)
    ap.add_argument("--forms", default="", help="额外跑强制形态对照：spread,burst,heavy,none")
    ap.add_argument("--json", default="")
    ap.add_argument("--report", default="")
    args = ap.parse_args()

    seeds = parse_seeds(args.seeds)
    bots = [b.strip() for b in args.bots.split(",") if b.strip()]
    for b in bots:
        if b not in BOTS:
            raise SystemExit(f"未知机器人: {b}，可选 {list(BOTS)}")

    runs = []
    print("自由模式：")
    for bot in bots:
        for seed in seeds:
            r = simulate(seed, bot, args.max_seconds, None, args.jitter)
            runs.append(r)
            print(f"  {bot:6s} seed={seed:<3d} 波次={r['wave']:2d} 击杀={r['kills']:3d} "
                  f"存活={r['seconds']:5.1f}s 形态={r['form']:6s} 词条={r['picks']} {'阵亡' if r['dead'] else '超时'}")

    ablation = OrderedDict()
    ablation_order = []
    if args.forms:
        forms = [f.strip() for f in args.forms.split(",") if f.strip()]
        print("强制形态对照：")
        for bot in bots:
            for form in forms:
                key = f"{bot}|{form}"
                ablation_order.append(key)
                sub = []
                for seed in seeds:
                    r = simulate(seed, bot, args.max_seconds, form, args.jitter)
                    runs.append(r)
                    sub.append(r)
                    print(f"  {bot:6s} 形态={form:6s} seed={seed:<3d} 波次={r['wave']:2d} "
                          f"击杀={r['kills']:3d} 存活={r['seconds']:5.1f}s {'阵亡' if r['dead'] else '超时'}")
                ablation[key] = summarize(sub)

    summary_free = {}
    for bot in bots:
        summary_free[bot] = summarize([r for r in runs if r["bot"] == bot and r["force_form"] == "free"])
    result = {
        "meta": {"seeds": seeds, "bots": bots, "max_seconds": args.max_seconds,
                 "jitter": args.jitter, "forms": args.forms},
        "summary": {"free": summary_free, "ablation": ablation},
        "ablation_order": ablation_order,
        "runs": runs,
    }

    if args.json:
        path = args.json if os.path.isabs(args.json) else os.path.join(HERE, "..", args.json)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print("JSON ->", os.path.abspath(path))
    if args.report:
        path = args.report if os.path.isabs(args.report) else os.path.join(HERE, "..", args.report)
        with open(path, "w", encoding="utf-8") as f:
            f.write(build_md(result))
        print("报告 ->", os.path.abspath(path))

    print("\n自由模式汇总：")
    for bot, s in summary_free.items():
        print(f"  {bot:6s} 平均波次 {s['avg_wave']:5.2f}  最高 {s['max_wave']:2d}  命中率 {s['accuracy']*100:5.1f}%  "
              f"平均伤害 {s['avg_damage']:7.1f}  净耗血 {s['avg_hp_net']:6.1f}  阵亡 {s['deaths']}/{s['runs']}")


if __name__ == "__main__":
    main()