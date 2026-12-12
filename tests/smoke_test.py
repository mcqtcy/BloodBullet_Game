# -*- coding: utf-8 -*-
"""
自动化测试：无头跑完整局，验证不崩溃 + 平衡曲线 + 出界面截图。
用法：
    python smoke_test.py            # 3 局统计 + 出截图
    python smoke_test.py 5          # 5 局统计
"""
import os
import sys
import math
import random

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import pygame
from pygame.math import Vector2
import config as C
from game import Game


class FakeKeys:
    def __init__(self, pressed=()):
        self.pressed = set(pressed)

    def __getitem__(self, k):
        return k in self.pressed


def simulate(seed, max_seconds=150, do_draw=False, shot_at=None, jitter=16):
    """跑一局。aim_jitter 模拟人类精度，只有瞄得差不多才扣扳机。

    0.9.3 改了开火策略：之前每帧无脑开枪，与「打得准才赚钱」的设计相反，
    三连发这种一次扣双倍血的形态会被它自己亏死，测出来的数字也是假的。
    返回 (wave, kills, dead, seconds, upgrades, game)
    """
    random.seed(seed)
    g = Game()
    g.reset()
    g.spawn_wave()
    g.state = "playing"

    ticks, shots, upgrades = 0, 0, 0
    limit = int(max_seconds * C.FPS)
    FIRE_CONE = 7.0          # 准星偏差小于这个角度才开火

    while g.state != "dead" and ticks < limit:
        ticks += 1

        target, best = None, 1e18
        for e in g.enemies:
            d2 = (e.pos - g.player.pos).length_squared()
            if d2 < best:
                best, target = d2, e

        if target is not None:
            j = jitter
            mouse = (target.pos.x + random.uniform(-j, j),
                     target.pos.y + random.uniform(-j, j))
        else:
            mouse = (g.player.pos.x + 240, g.player.pos.y)

        pressed = set()
        if target is not None and best < 210 ** 2:
            away = g.player.pos - target.pos
            if away.length_squared() > 1:
                away = away.normalize()
            if away.x > 0.3:
                pressed.add(pygame.K_d)
            if away.x < -0.3:
                pressed.add(pygame.K_a)
            if away.y > 0.3:
                pressed.add(pygame.K_s)
            if away.y < -0.3:
                pressed.add(pygame.K_w)
        keys = FakeKeys(pressed)

        if g.state == "playing":
            g.update(1 / C.FPS, keys, Vector2(*mouse))
            if g.state == "playing" and target is not None:
                to_t = target.pos - g.player.pos
                if 1 < to_t.length() < 620:
                    cos = max(-1.0, min(1.0, g.player.aim.dot(to_t.normalize())))
                    if math.degrees(math.acos(cos)) <= FIRE_CONE:
                        new = g.player.try_fire()
                        if new:
                            g.bullets.extend(new)
                            shots += 1
            if do_draw:
                g.draw_play(g.screen)
        elif g.state == "upgrade":
            g.choose_upgrade(0)
            upgrades += 1
            if do_draw:
                g.draw_upgrade(g.screen)
        else:
            g.update(1 / C.FPS, keys, Vector2(*mouse))

        if do_draw and shot_at and ticks == shot_at:
            pygame.image.save(g.screen, "shot_play.png")

    return g.wave, g.kills, g.state == "dead", ticks / C.FPS, upgrades, g


def main():
    rounds = 3
    if len(sys.argv) > 1:
        try:
            rounds = int(sys.argv[1])
        except ValueError:
            pass

    print("=" * 64)
    print("平衡抽样（AI 瞄准抖动 ±16px，约等于中等水平人类玩家）")
    print("=" * 64)

    waves, kills, died, secs = [], [], 0, []
    for i in range(rounds):
        w, k, d, t, u, _ = simulate(seed=7 + i * 13)
        waves.append(w); kills.append(k); secs.append(t)
        died += 1 if d else 0
        print(f"  第 {i+1} 局：波次 {w:2d}　击杀 {k:3d}　用时 {t:5.1f}s　"
              f"升级 {u} 次　{'阵亡' if d else '超时未死'}")

    print("-" * 64)
    print(f"  平均波次 {sum(waves)/len(waves):.1f}　"
          f"平均击杀 {sum(kills)/len(kills):.0f}　"
          f"平均用时 {sum(secs)/len(secs):.1f}s　"
          f"阵亡 {died}/{rounds}")
    if died < rounds:
        print("  [warn] 有局未死，后期压力可能不足")
    if sum(waves) / len(waves) < 5:
        print("  [warn] 平均不到 5 波，开局可能太硬")
    print("=" * 64)

    # ---- 出截图 ----
    g = Game()
    g.draw_title(g.screen)
    pygame.image.save(g.screen, "shot_title.png")

    w, k, d, t, u, g = simulate(seed=7, max_seconds=150, do_draw=True, shot_at=480, jitter=30)
    print(f"[截图局] 波次 {w}　击杀 {k}　用时 {t:.1f}s　{'阵亡' if d else '未死'}")

    if not d:
        # 该局在时间上限内没死：仅为验证结算页渲染而手动触发，不代表实际平衡
        print("[info] 该局未阵亡，手动触发一次死亡以验证结算页渲染")
        g.player.hp = 0
        g.player.dead = True
        g.on_player_dead()
        d = True

    if d:
        print("[归因]", g.death_cause[0], "|", g.death_cause[1])
        g.draw_dead(g.screen); pygame.image.save(g.screen, "shot_death1.png")
        g.death_stage = 1
        g.draw_dead(g.screen); pygame.image.save(g.screen, "shot_death2.png")
        g.death_stage = 2
        g.draw_dead(g.screen); pygame.image.save(g.screen, "shot_death3.png")
    else:
        print("[warn] 截图局未死亡，死亡页截图跳过")

    g.reset()
    g.spawn_wave()
    g.state = "playing"
    g.open_upgrade()
    g.draw_upgrade(g.screen)
    pygame.image.save(g.screen, "shot_upgrade.png")

    print("[ok] 截图已生成")
    pygame.quit()


if __name__ == "__main__":
    main()
