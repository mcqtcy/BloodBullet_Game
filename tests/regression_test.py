# -*- coding: utf-8 -*-
"""
回归测试：把 2026-12-08 修的 5 个 bug 各钉一条用例。
用法：python regression_test.py
不需要 pytest，直接 python 跑，全部通过会打印 [PASS]。
"""
import os
import sys

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import pygame
from pygame.math import Vector2

import config as C
from game import Game
from entities import Enemy, Bullet


class FakeKeys:
    def __init__(self, pressed=()):
        self.pressed = set(pressed)

    def __getitem__(self, k):
        return k in self.pressed


def new_game():
    g = Game()
    g.reset()
    g.state = "playing"
    return g


def test_miss_breaks_streak():
    """bug 1：打空要断连击，否则「精算」= 累计命中。"""
    g = new_game()
    g.player.upgrades.add("precision")
    g.player.hit_streak = 4
    fired = g.player.try_fire()
    g.bullets.extend(fired if fired else
                     [Bullet(g.player.pos + Vector2(0, 200), Vector2(0, -900), 10)])
    for _ in range(120):
        g.update(1 / 60, FakeKeys(), Vector2(g.player.pos.x + 300, g.player.pos.y))
    assert g.player.hit_streak == 0, f"打空后连击应清零，实际 {g.player.hit_streak}"
    print("[PASS] 打空断连击")


def test_multi_level_choices():
    """bug 2：一次升两级，要给两次三选一。"""
    g = new_game()
    xp = 150                       # 35 + 61 = 96，够升到 3 级；第三级要 107，还差一点
    gained = g.player.add_xp(xp)
    assert gained == 2, f"{xp} 经验在 1 级应升 2 级，实际 {gained}"
    g.open_upgrade(gained)
    assert g.state == "upgrade"
    g.choose_upgrade(0)
    assert g.state == "upgrade", "第二级的词条被吞了"
    g.choose_upgrade(0)
    assert g.state == "playing"
    assert len(g.player.upgrades) == 2, f"应有 2 个词条，实际 {len(g.player.upgrades)}"
    print("[PASS] 连升两级发两次选择")


def test_surround_attribution():
    """bug 3：3 个同类敌人围杀，要判成「被围杀」。"""
    g = new_game()
    g.time = 10.0
    g.player.shots_fired = 5
    g.no_fire_time = 0.0
    g.damage_log.clear()
    # 5 只追击者（同类型、不同个体）在 3 秒内各打一下
    for uid in (101, 102, 103, 104, 105):
        g.damage_log.append((9.6, ("chaser", uid), 8.0))
    name, why, _ = g.analyze_death()
    assert name == "被围杀", f"应判被围杀，实际 {name}"
    # 同一只敌人连打三次，不该算围杀
    g.damage_log.clear()
    for t in (9.2, 9.5, 9.8):
        g.damage_log.append((t, ("chaser", 101), 8.0))
    name2, _, _ = g.analyze_death()
    assert name2 != "被围杀", "同一敌人连打三次不该判围杀"
    print(f"[PASS] 围杀去重（5 只同类 → 被围杀；同一只 3 次 → {name2}）")


def test_shooter_bullet_owner():
    """bug 3 配套：敌弹要带主人 uid，否则归因拿不到个体。"""
    g = new_game()
    e = Enemy("shooter", Vector2(100, 100))
    g.enemies.append(e)
    b = None
    for _ in range(240):
        b = e.update(1 / 60, g.player)
        if b:
            break
    assert b is not None, "远程手 4 秒内应该开火"
    assert b.owner == e.uid, f"子弹 owner={b.owner}，敌人 uid={e.uid}"
    print("[PASS] 敌弹带 owner uid")


def test_burst_form():
    """三连发：一次扣双倍血（6 点），打出 3 发，单发各计 2 点血。"""
    g = new_game()
    g.player.upgrades.add("burst")
    hp0 = g.player.hp
    first = g.player.try_fire()
    assert len(first) == 1, "三连发应只先出第一发"
    assert abs((hp0 - g.player.hp) - 6.0) < 1e-6, f"应扣 6 点，实际 {hp0 - g.player.hp}"
    laid = []
    for _ in range(30):
        laid.extend(g.player.update(1 / 60, FakeKeys(), Vector2(g.player.pos.x + 300,
                                                               g.player.pos.y)))
    shots = first + laid
    assert len(shots) == C.BURST_COUNT, f"共应 3 发，实际 {len(shots)}"
    assert all(abs(s.cost - 2.0) < 1e-6 for s in shots), "每发应各计 2 点血"
    print(f"[PASS] 三连发 3 发 / 总耗血 6 / 单发计 2")


def test_spread_form():
    """散弹：一次 3 发扇形，总消耗不变，单发伤害打折。"""
    g = new_game()
    g.player.upgrades.add("spread")
    hp0 = g.player.hp
    shots = g.player.try_fire()
    assert len(shots) == C.SPREAD_COUNT
    assert abs((hp0 - g.player.hp) - C.P_SHOT_COST) < 1e-6, "散弹不该额外收费"
    assert len({(round(s.vel.x, 3), round(s.vel.y, 3)) for s in shots}) == 3, "三发方向应各不相同"
    assert all(abs(s.cost - C.P_SHOT_COST / C.SPREAD_COUNT) < 1e-6 for s in shots)
    assert abs(shots[0].dmg - C.P_BULLET_DMG * C.SPREAD_DMG) < 1e-6
    print(f"[PASS] 散弹 3 发 / 总耗血 {C.P_SHOT_COST} / 单发伤害 {shots[0].dmg:.1f}")


def test_kill_return_by_cost():
    """击杀返还按「实际打进它身上的血」算，不再乘当前单发价。"""
    g = new_game()
    e = Enemy("chaser", Vector2(100, 100))
    e.cost_taken = 6.0
    heal = g.player.on_kill(e)
    expect = 6.0 * C.KILL_HEAL_RATIO
    assert abs(heal - expect) < 1e-6, f"应返还 {expect}，实际 {heal}"
    print(f"[PASS] 击杀返还按实际耗血（6 点 → {heal:.1f}）")


def test_berserk_cap():
    """狂暴加顶：残血时最多 +12，不能一枪秒冲锋者。"""
    g = new_game()
    g.player.upgrades.add("berserk")
    g.player.hp = 20.0
    dmg = g.player.bullet_damage()
    assert dmg == C.P_BULLET_DMG + 12, f"应封顶 +12，实际伤害 {dmg}"
    print(f"[PASS] 狂暴封顶（残血伤害 {dmg:.0f}）")


def test_form_exclusive():
    """子弹形态互斥：选过形态后不再出别的形态；同一轮最多一张形态卡。"""
    forms = {u["id"] for u in C.UPGRADES if u.get("form")}
    g = new_game()
    # 1) 同一轮里最多一张形态卡
    for _ in range(30):
        g.player.upgrades.clear()
        g.player.form = None
        g.state = "playing"
        g.open_upgrade(1)
        got = [u["id"] for u in g.pending_upgrades if u.get("form")]
        assert len(got) <= 1, f"一轮里出现了 {len(got)} 张形态卡：{got}"
        g.state = "playing"
    # 2) 选了散弹之后，三连发和重弹不该再出现
    g.player.upgrades = {"spread"}
    g.player.form = "bullet"
    seen = set()
    for _ in range(60):
        g.state = "playing"
        g.open_upgrade(1)
        seen |= {u["id"] for u in g.pending_upgrades}
        g.state = "playing"
    assert not (seen & (forms - {"spread"})), f"选过散弹还刷出了 {seen & (forms - {'spread'})}"
    print(f"[PASS] 形态互斥（{len(forms)} 种形态，选一种后其余不再出现）")


def test_no_fire_after_choose():
    """bug 4：点卡片选词条那一帧不该白打一枪。"""
    g = new_game()
    g.open_upgrade(1)
    assert g.state == "upgrade"
    g.choose_upgrade(0)
    assert g.suppress_fire is True, "选完词条要压制一帧开火"
    hp = g.player.hp
    if g.suppress_fire:          # run() 里的同款判断
        g.suppress_fire = False
    else:
        g.player.try_fire()
    assert g.player.hp == hp, "选词条掉血了"
    print("[PASS] 选卡不误射")


def test_xp_curve_harder():
    """升级更难：达到 10 次选择所需经验明显上升。"""
    def total(choices, base, growth):
        return sum(int(base * growth ** i) for i in range(choices))
    old = total(10, 30, 1.35)      # 旧曲线
    new = total(10, C.XP_BASE, C.XP_GROWTH)
    assert new > old * 1.4, f"新曲线只比旧的多 {new / old:.2f} 倍，不够难"
    print(f"[PASS] 10 次选择所需经验 {old} → {new}（×{new / old:.2f}）")


def test_highscore_file():
    """存档要能存能读，格式是 best 整数，损坏时要回退 0 而不是崩。

    这里不能直接读仓库里的 src/highscore.json——那是运行时产物（已 gitignore），
    干净检出时并不存在，拿本机残留文件做断言会让 CI 假红。
    改成把游戏的存档目录临时指向临时目录，做一次真实的存-读往返：
    验的是行为，不是"我本机刚好有那个文件"。
    """
    import json
    import tempfile
    import game as game_mod
    from game import Game

    with tempfile.TemporaryDirectory() as tmp:
        old_here = game_mod.HERE
        game_mod.HERE = tmp
        try:
            g = Game()
            g.highscore = 42
            g.save_high()
            saved = os.path.join(tmp, C.SAVE_FILE)
            with open(saved, "r", encoding="utf-8") as f:
                data = json.load(f)
            assert isinstance(data.get("best"), int), f"{C.SAVE_FILE} 内容异常：{data}"
            assert data["best"] == 42, f"写入的最高分不对：{data}"

            g2 = Game()
            assert g2.highscore == 42, f"读回最高分不对：{g2.highscore}"

            # 存档损坏时回退 0，不让存档问题中断游戏
            with open(saved, "w", encoding="utf-8") as f:
                f.write("{ 坏掉的 json")
            g3 = Game()
            assert g3.highscore == 0, "存档损坏时应回退 0"
        finally:
            game_mod.HERE = old_here
    print("[PASS] 存档可存可读、格式正确、损坏时回退 0")


def test_upgrade_levels_stack_and_cap():
    """词条可叠级：同一词条 1→2→3，满级不再出现在三选一池里。"""
    import random
    g = new_game()
    p = g.player
    assert p.grant_upgrade("frenzy") == 1
    assert abs(p.fire_interval() - C.P_FIRE_CD / 1.3) < 1e-9
    assert p.grant_upgrade("frenzy") == 2
    assert abs(p.fire_interval() - C.P_FIRE_CD / 1.45) < 1e-9
    assert p.grant_upgrade("frenzy") == 3
    assert abs(p.fire_interval() - C.P_FIRE_CD / 1.6) < 1e-9
    assert p.grant_upgrade("frenzy") == 3, "超过 3 级应封顶"
    assert p.upgrade_level("frenzy") == 3

    # 已有 Lv.1 时，三选一池里会再次出现同一词条的 Lv.2，并带升级标记
    g2 = new_game()
    g2.player.upgrades.add("frenzy")
    g2.player.upgrade_levels["frenzy"] = 1
    random.seed(3)
    seen_upgrade = False
    for _ in range(120):
        g2.state = "playing"
        g2.open_upgrade(1)
        for u in g2.pending_upgrades:
            if u["id"] == "frenzy":
                seen_upgrade = True
                assert u["_next_level"] == 2 and "Lv.2" in u["name"]
        g2.state = "playing"
    assert seen_upgrade, "已拥有的词条应该能再次刷出来升级"
    g2.player.grant_upgrade("frenzy")
    g2.player.grant_upgrade("frenzy")
    for _ in range(120):
        g2.state = "playing"
        g2.open_upgrade(1)
        assert all(u["id"] != "frenzy" for u in g2.pending_upgrades), "满级词条不该再进池"
        g2.state = "playing"
    print("[PASS] 词条叠级与满级出池")


def test_hit_rate_counts_trigger_once():
    """散弹/三连发多颗子弹命中同一次扣扳机只算一次命中，命中率不会超过 100%。"""
    g = new_game()
    p = g.player
    p.register_hit(1)
    p.register_hit(1)
    p.register_hit(1)
    p.register_hit(2)
    assert p.shots_hit == 2, f"同一次开火只算一次命中，实际 {p.shots_hit}"
    print("[PASS] 扣扳机口径命中统计")


def test_full_hp_heal_not_counted():
    """满血触发回收/击杀回血，实际增量为 0，hp_healed 不能按名义值累加。"""
    g = new_game()
    p = g.player
    p.grant_upgrade("recycle")
    p.grant_upgrade("recycle")
    p.grant_upgrade("recycle")
    assert p.hp == p.max_hp
    p.on_hit(True)
    assert p.hp_healed == 0.0, f"满血回收实际回血 0，记了 {p.hp_healed}"

    e = Enemy("chaser", Vector2(100, 100))
    e.cost_taken = 6.0
    nominal = p.on_kill(e)
    assert nominal > 0 and p.hp_healed == 0.0, f"满血击杀名义 {nominal}，实际增量应为 0"

    p.hp = p.max_hp - 2.0
    p.on_hit(True)
    assert abs(p.hp_healed - 2.0) < 1e-6, f"名义 7 点封顶到 2 点，实际记 {p.hp_healed}"
    print("[PASS] 满血回血只记实际增量")


def test_clear_wave_heal_actual_delta():
    """清波奖励满血时不记 hp_healed，非满血只记实际补上的部分。"""
    g = new_game()
    p = g.player
    keys = FakeKeys()
    mouse = Vector2(p.pos.x + 300, p.pos.y)

    g.waiting_wave = False
    g.enemies = []
    g.update(1 / 60, keys, mouse)
    assert p.hp_healed == 0.0, f"满血清波实际回血 0，记了 {p.hp_healed}"

    g.waiting_wave = False
    g.enemies = []
    p.hp = p.max_hp - 2.0
    g.update(1 / 60, keys, mouse)
    assert abs(p.hp_healed - 2.0) < 1e-6, f"清波名义 8% 封顶到 2 点，实际记 {p.hp_healed}"
    print("[PASS] 清波奖励只记实际增量")


def teardown_module():
    """pytest 收集本文件时也负责退出 pygame，避免进程跑完后卡住。"""
    try:
        pygame.mixer.quit()
    except Exception:
        pass
    pygame.quit()


if __name__ == "__main__":
    test_miss_breaks_streak()
    test_multi_level_choices()
    test_surround_attribution()
    test_shooter_bullet_owner()
    test_burst_form()
    test_spread_form()
    test_kill_return_by_cost()
    test_berserk_cap()
    test_form_exclusive()
    test_no_fire_after_choose()
    test_xp_curve_harder()
    test_highscore_file()
    test_upgrade_levels_stack_and_cap()
    test_hit_rate_counts_trigger_once()
    test_full_hp_heal_not_counted()
    test_clear_wave_heal_actual_delta()
    print("-" * 48)
    print("全部通过")
    pygame.quit()
