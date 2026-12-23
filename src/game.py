# -*- coding: utf-8 -*-
"""
《血弹》 BLOOD BULLET —— 主流程
状态机：title → playing → upgrade / dead(三段式结算) → playing
"""
import os
import sys
import json
import array
import math
import random
from collections import deque

import pygame
from pygame.math import Vector2

import config as C
from entities import Player, Enemy, Bullet, Particle, FloatingText

HERE = os.path.dirname(os.path.abspath(__file__))
# 字体目录按环境变量推导，避免把系统盘符写死；找不到时 load_font 会回退到 pygame 默认字体
_WIN_FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
FONT_BOLD = os.path.join(_WIN_FONTS, "msyhbd.ttc")
FONT_REG = os.path.join(_WIN_FONTS, "msyh.ttc")


# ----------------------------- 字体 / 音效 -----------------------------
def load_font(size, bold=False):
    path = FONT_BOLD if bold else FONT_REG
    try:
        return pygame.font.Font(path, size)
    except Exception:
        return pygame.font.SysFont("microsoftyahei,simhei,arial", size, bold=bold)


def make_sound(f0, f1, dur, vol=0.25, kind="square"):
    """不依赖 numpy，直接合成 PCM 短音效。"""
    try:
        rate = 22050
        n = int(rate * dur)
        buf = array.array("h")
        phase = 0.0
        for i in range(n):
            t = i / n
            freq = f0 + (f1 - f0) * t
            phase += freq / rate
            p = phase % 1.0
            if kind == "square":
                s = 1.0 if p < 0.5 else -1.0
            elif kind == "noise":
                s = random.uniform(-1, 1)
            else:
                s = math.sin(p * math.tau)
            env = (1.0 - t) ** 2
            buf.append(int(max(-1, min(1, s * env * vol)) * 32767))
        return pygame.mixer.Sound(buffer=buf)
    except Exception:
        return None


# ----------------------------- 游戏主体 -----------------------------
class Game:
    def __init__(self):
        pygame.init()
        try:
            pygame.mixer.pre_init(22050, -16, 1, 512)
            pygame.mixer.init()
        except Exception:
            pass
        self.screen = pygame.display.set_mode((C.WIDTH, C.HEIGHT))
        pygame.display.set_caption("血弹 · BLOOD BULLET")
        pygame.mouse.set_visible(False)   # 自己有准星，系统箭头留着会出现两个光标
        self.clock = pygame.time.Clock()

        self.f_huge = load_font(64, True)
        self.f_big = load_font(42, True)
        self.f_mid = load_font(26, True)
        self.f_txt = load_font(19)
        self.f_small = load_font(15)
        self.f_num = load_font(30, True)

        self.snd_shoot = make_sound(760, 420, 0.07, 0.16, "square")
        self.snd_hit = make_sound(300, 120, 0.06, 0.18, "noise")
        self.snd_kill = make_sound(420, 780, 0.09, 0.14, "sine")
        self.snd_hurt = make_sound(180, 70, 0.16, 0.28, "square")
        self.snd_up = make_sound(520, 900, 0.14, 0.16, "sine")

        self.highscore = self.load_high()

        self.fonts = {}
        # HUD 底板：避免敌人走到界面区域时压住读数
        self.state = "title"
        self.reset()

    def get_font(self, size, bold=True):
        key = (size, bold)
        if key not in self.fonts:
            self.fonts[key] = load_font(size, bold=bold)
        return self.fonts[key]

    # ---------------- 存档 ----------------
    def load_high(self):
        """读最高分；文件损坏、字段缺失或数值异常时回退 0，不让存档问题中断游戏。"""
        try:
            with open(os.path.join(HERE, C.SAVE_FILE), "r", encoding="utf-8") as f:
                best = int(json.load(f).get("best", 0))
            return best if best >= 0 else 0
        except Exception:
            return 0

    def save_high(self):
        """原子写：先写临时文件再替换，避免写入中途被中断导致存档损坏。"""
        tmp = os.path.join(HERE, C.SAVE_FILE + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"best": self.highscore}, f)
            os.replace(tmp, os.path.join(HERE, C.SAVE_FILE))
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass

    # ---------------- 重置 ----------------
    def reset(self):
        self.player = Player((C.WIDTH / 2, C.HEIGHT / 2))
        self.enemies = []
        self.bullets = []
        self.particles = []
        self.texts = []
        self.wave = 0
        self.wave_timer = 1.2
        self.waiting_wave = True
        self.time = 0.0
        self.score = 0
        self.kills = 0
        self.damage_log = deque(maxlen=240)
        self.no_fire_time = 0.0
        self.shake = 0.0
        self.cam = Vector2()
        self.pending_upgrades = []
        self.pending_levelups = 0     # 一次击杀可能升多级，按次数补发三选一
        self.suppress_fire = False    # 点卡片 / 点重开那一帧，左键还按着，别顺手打一枪
        self.death_stage = 0
        self.death_cause = None
        self.flash_alpha = 0
        self.hitstop = 0.0

    # ---------------- 工具 ----------------
    def add_shake(self, v):
        self.shake = min(18.0, self.shake + v)

    def burst(self, pos, color, n=10, speed=260, size=3, life=0.4):
        for _ in range(n):
            self.particles.append(Particle(pos, color, speed, life, size))

    def float_text(self, pos, text, color, size=18):
        # 轻微随机偏移，避免同一点连续飘字完全重叠
        p = Vector2(pos) + Vector2(random.uniform(-13, 13), random.uniform(-4, 4))
        self.texts.append(FloatingText(p, text, color, size))

    # ---------------- 波次 ----------------
    def spawn_wave(self):
        self.wave += 1
        # 前两波固定 3 只：开局要有一个能看懂机制的舒适区
        if self.wave <= 2:
            n = 3
        else:
            n = int(C.WAVE_BASE_COUNT + self.wave * C.WAVE_GROW)
        n = min(n, C.MAX_ALIVE)
        elite = (self.wave % C.ELITE_EVERY == 0)
        if elite:
            n = max(3, n - 3)

        # 难度：前期线性，10 波后加速收束，避免构筑成型后无限滚雪球
        late = max(0, self.wave - 10)
        hp_mult = 1.0 + (self.wave - 1) * 0.11 + late * 0.55
        dmg_mult = 1.0 + (self.wave - 1) * 0.03 + late * 0.18

        for _ in range(n):
            kind = self.pick_kind()
            pos = self.spawn_point()
            e = Enemy(kind, pos)
            e.hp *= hp_mult
            e.max_hp = e.hp
            e.touch_dmg *= dmg_mult
            e.bullet_dmg *= dmg_mult
            self.enemies.append(e)

        if elite:
            pos = self.spawn_point()
            e = Enemy("charger" if self.wave >= 6 else "chaser", pos, elite=True)
            e.hp *= hp_mult * 0.8
            e.max_hp = e.hp
            self.enemies.append(e)
            self.float_text((C.WIDTH / 2, 120), "精英出现", C.GOLD, 30)
            self.add_shake(8)

        self.waiting_wave = False

    def pick_kind(self):
        if self.wave < 3:
            return "chaser"
        if self.wave < 6:
            return random.choices(["chaser", "shooter"], [70, 30])[0]
        return random.choices(["chaser", "shooter", "charger"], [52, 26, 22])[0]

    def spawn_point(self):
        """从屏幕外圈生成，离玩家至少 280px。"""
        for _ in range(30):
            side = random.randint(0, 3)
            if side == 0:
                p = Vector2(random.uniform(0, C.WIDTH), -40)
            elif side == 1:
                p = Vector2(random.uniform(0, C.WIDTH), C.HEIGHT + 40)
            elif side == 2:
                p = Vector2(-40, random.uniform(0, C.HEIGHT))
            else:
                p = Vector2(C.WIDTH + 40, random.uniform(0, C.HEIGHT))
            if (p - self.player.pos).length() > 280:
                return p
        return Vector2(random.uniform(80, C.WIDTH - 80), -40)

    # ---------------- 主更新 ----------------
    def update(self, dt, keys, mouse_world):
        if self.hitstop > 0:
            self.hitstop -= dt
            dt *= 0.35

        mx, my = mouse_world
        laid = self.player.update(dt, keys, mouse_world)
        if laid:                     # 三连发排队里的后续子弹
            self.bullets.extend(laid)
        self.time += dt

        if self.player.hp < self.player.shot_cost():
            self.no_fire_time += dt
        else:
            self.no_fire_time = 0.0

        # 敌人
        new_bullets = []
        for e in self.enemies:
            b = e.update(dt, self.player)
            if b:
                new_bullets.append(b)
        self.bullets.extend(new_bullets)

        # 接触伤害
        for e in self.enemies:
            if e.dead:
                continue
            d = (e.pos - self.player.pos).length()
            if d < e.radius + self.player.radius and e.hit_cd <= 0:
                e.hit_cd = 0.8
                self.hurt_player(e.touch_dmg, e.kind, e.uid)

        # 子弹
        for b in self.bullets:
            b.update(dt)
            if b.dead:
                # 一发都没碰到就消失 = 打空，连击要断。
                # 否则「精算」的连击永远不清零，等于把词条白送。
                if b.friendly and not b.hit:
                    self.player.on_miss()
                continue
            if b.friendly:
                for e in self.enemies:
                    if e.dead or id(e) in b.hit:
                        continue
                    if (e.pos - b.pos).length() < e.radius + b.radius:
                        crit = random.random() < 0.12
                        dmg = b.dmg * (1.8 if crit else 1.0)
                        e.hits_taken += 1
                        e.cost_taken += b.cost      # 击杀返还按实际打进它身上的血算
                        killed = e.take_damage(dmg)
                        self.player.register_hit(b.shot_id)
                        self.player.damage_dealt += dmg
                        self.player.on_hit(crit)
                        b.hit.add(id(e))
                        self.burst(b.pos, C.BULLET, 5, 200, 2, 0.28)
                        self.float_text(e.pos - Vector2(0, e.radius + 8),
                                        ("暴击 " if crit else "") + str(int(dmg)),
                                        C.GOLD if crit else C.WHITE, 20 if crit else 16)
                        if self.snd_hit:
                            self.snd_hit.play()
                        if killed:
                            self.on_enemy_killed(e)
                        if len(b.hit) > b.pierce:
                            b.dead = True
                            break
            else:
                if (self.player.pos - b.pos).length() < self.player.radius + b.radius:
                    b.dead = True
                    self.hurt_player(b.dmg, "eshooter", b.owner)

        # 清理
        self.bullets = [b for b in self.bullets if not b.dead]
        self.enemies = [e for e in self.enemies if not e.dead]
        self.particles = [p for p in self.particles if p.update(dt)]
        self.texts = [t for t in self.texts if t.update(dt)]

        # 屏幕震动
        if self.shake > 0.3:
            self.cam = Vector2(random.uniform(-self.shake, self.shake),
                               random.uniform(-self.shake, self.shake))
            self.shake *= 0.86
        else:
            self.shake = 0.0
            self.cam = Vector2()

        # 波次推进
        if not self.waiting_wave and not self.enemies:
            self.waiting_wave = True
            self.wave_timer = C.WAVE_GAP
            # 清波奖励：推进本身要有正反馈，否则曲线只会一路向下
            if not self.player.dead:
                bonus = self.player.max_hp * 0.08
                self.player.hp = min(self.player.max_hp, self.player.hp + bonus)
                self.player.hp_healed += bonus
                self.float_text(self.player.pos - Vector2(0, 30),
                                f"清波 +{int(bonus)}", C.HEAL, 18)

        if self.waiting_wave:
            self.wave_timer -= dt
            if self.wave_timer <= 0 and self.state == "playing":
                self.spawn_wave()

    def hurt_player(self, dmg, source, src_uid=None):
        if self.player.take_damage(dmg):
            # 记 (时间, (来源类型, 个体 uid), 伤害)。
            # 归因要算「几个不同的敌人」在打你，只按类型去重会把 5 只追击者算成 1 个。
            self.damage_log.append((self.time, (source, src_uid), dmg))
            self.add_shake(9)
            self.flash_alpha = 90
            self.burst(self.player.pos, C.PLAYER_HURT, 12, 240, 3, 0.4)
            self.float_text(self.player.pos - Vector2(0, 24), f"-{int(dmg)}", C.HP_BAR, 20)
            # 受击击退：把贴身的敌人推开，避免被围住后无解
            for e in self.enemies:
                d = e.pos - self.player.pos
                if 1 < d.length() < 130:
                    e.pos += d.normalize() * 28
            if self.snd_hurt:
                self.snd_hurt.play()
            if self.player.dead:
                self.on_player_dead()

    def on_enemy_killed(self, e):
        # 越往上，血越难赚：这是让每一局都有结尾的关键收束手段
        if self.wave <= 10:
            scale = 1.0
        elif self.wave <= 14:
            scale = 0.7
        else:
            scale = 0.45
        heal = self.player.on_kill(e, scale)
        self.kills += 1
        self.score += int(e.score)
        self.burst(e.pos, e.color, 16, 320, 4, 0.5)
        self.float_text(e.pos, f"+{int(heal)}", C.HEAL, 22)
        self.float_text(e.pos - Vector2(0, 20), f"EXP +{int(e.score)}", C.SHIELD, 14)
        self.add_shake(4)
        if self.snd_kill:
            self.snd_kill.play()
        # 击杀攒经验，满则升级三选一。
        # add_xp 可能一次升好几级（精英经验高，低等级能连升 2 级），
        # 所以要把级数传下去，不然第二级的词条会被吞掉。
        xp = int(e.score) * (C.ELITE_XP_MULT if e.elite else 1)
        gained = self.player.add_xp(xp)
        if gained:
            self.open_upgrade(gained)

    def on_player_dead(self):
        self.state = "dead"
        self.death_stage = 0
        self.death_cause = self.analyze_death()
        self.add_shake(20)
        if self.score > self.highscore:
            self.highscore = self.score
            self.save_high()

    # ---------------- 死因归因（对应策划案第七章的规则版） ----------------
    def analyze_death(self):
        now = self.time
        recent3 = [x for x in self.damage_log if now - x[0] <= 3.0]
        recent4 = [x for x in self.damage_log if now - x[0] <= 4.0]
        # (类型, 个体 uid) 去重：同一个敌人连打你三次算一个来源
        sources = set(x[1] for x in recent3)
        proj_hits = len([x for x in recent4 if x[1][0] == "eshooter"])
        last = self.damage_log[-1] if self.damage_log else None

        if self.no_fire_time >= 1.2 and self.player.shots_fired > 0:
            return ("弹药枯竭",
                    "你的生命已经不够开下一枪了——最后那段时间你只能跑，却跑不掉。",
                    "血是弹药，打空了自己也就空了。")
        if len(sources) >= 3:
            return ("被围杀",
                    f"最后 3 秒里，你被 {len(sources)} 个不同的敌人同时命中。",
                    "别站在怪堆中间，边退边打。")
        if last and last[1][0] == "charger":
            return ("冲锋撞击",
                    "冲锋者的蓄力冲刺直接撞在了你身上。",
                    "地上亮起黄圈就是它在蓄力，那 0.6 秒必须横向走。")
        if proj_hits >= 3:
            return ("火力压制",
                    f"最后 4 秒里你吃到了 {proj_hits} 发远程弹，几乎没有喘息。",
                    "远程手不死就得一直动，站定就是靶子。")
        return ("被磨死",
                "没有哪一下是致命的，你是一点一点被磨没的。",
                "血量低的时候要敢于停火，等一个必中的角度。")

    # ---------------- 升级 ----------------
    def open_upgrade(self, n=1):
        if self.state == "upgrade":
            # 已经在选词条了，把这次多出来的级数排队，选完再补发
            self.pending_levelups += n
            return
        pool = []
        for u in C.UPGRADES:
            cur = self.player.upgrade_level(u["id"])
            max_level = u.get("max_level", 1)
            if cur >= max_level:
                continue
            # 子弹形态互斥：已经选过形态，其余形态不再进池
            if u.get("form") and self.player.form:
                continue
            item = dict(u)
            nxt = cur + 1
            item["_current_level"] = cur
            item["_next_level"] = nxt
            levels = u.get("levels")
            if levels and nxt <= len(levels):
                item["desc"] = levels[nxt - 1]
            if nxt > 1:
                item["name"] = f"{u['name']} Lv.{nxt}"
            pool.append(item)
        if not pool:
            self.pending_levelups = 0
            return
        self.pending_levelups += n - 1
        random.shuffle(pool)
        # 同一轮里最多出现一个形态，避免"两个形态二选一"这种假选择
        picked, seen_forms = [], set()
        for u in pool:
            f = u.get("form")
            if f:
                if f in seen_forms:
                    continue
                seen_forms.add(f)
            picked.append(u)
            if len(picked) == 3:
                break
        self.pending_upgrades = picked
        self.state = "upgrade"
        if self.snd_up:
            self.snd_up.play()

    def choose_upgrade(self, idx):
        if 0 <= idx < len(self.pending_upgrades):
            u = self.pending_upgrades[idx]
            self.player.grant_upgrade(u["id"])
            if u.get("form"):
                # 记录具体形态 id（spread/burst/heavy），既有判断只看真假，不受影响
                self.player.form = u["id"]
            self.float_text(self.player.pos - Vector2(0, 46),
                            u["name"], C.GOLD, 19)
            self.last_upgrade = u["name"]
            self.state = "playing"
            self.pending_upgrades = []
            self.suppress_fire = True     # 点击选卡时左键还按着，这一帧不开火

            # 还有攒下的升级次数，直接接着开下一轮
            if self.pending_levelups > 0:
                left = self.pending_levelups
                self.pending_levelups = 0
                self.open_upgrade(left)

            # 只有场上清空时才排下一波，避免升级后与残留敌人叠加
            if self.state == "playing" and not self.enemies:
                self.waiting_wave = True
                self.wave_timer = 0.8

    # ---------------- 绘制 ----------------
    def draw_grid(self, surf):
        surf.fill(C.BG)
        step = 64
        off_x = int(self.cam[0]) % step
        off_y = int(self.cam[1]) % step
        for x in range(-step, C.WIDTH + step, step):
            pygame.draw.line(surf, C.GRID, (x + off_x, 0), (x + off_x, C.HEIGHT))
        for y in range(-step, C.HEIGHT + step, step):
            pygame.draw.line(surf, C.GRID, (0, y + off_y), (C.WIDTH, y + off_y))

    def draw_play(self, surf):
        self.draw_grid(surf)
        cam = self.cam

        for p in self.particles:
            p.draw(surf, cam)
        for b in self.bullets:
            b.draw(surf, cam)
        for e in self.enemies:
            e.draw(surf, cam)
        if not self.player.dead:
            self.player.draw(surf, cam)
        for t in self.texts:
            t.draw(surf, self.get_font, cam)

        self.draw_hud(surf)

        if self.flash_alpha > 0:
            s = pygame.Surface((C.WIDTH, C.HEIGHT))
            s.set_alpha(int(self.flash_alpha))
            s.fill((255, 40, 60))
            surf.blit(s, (0, 0))
            self.flash_alpha = max(0, self.flash_alpha - 8)

        # 准星
        self.draw_cursor(surf)

    def draw_cursor(self, surf):
        """鼠标指针自己画。开着系统箭头会出现两个光标。"""
        mx, my = pygame.mouse.get_pos()
        pygame.draw.circle(surf, C.WHITE, (mx, my), 9, 1)
        pygame.draw.line(surf, C.WHITE, (mx - 14, my), (mx - 4, my), 1)
        pygame.draw.line(surf, C.WHITE, (mx + 4, my), (mx + 14, my), 1)
        pygame.draw.line(surf, C.WHITE, (mx, my - 14), (mx, my - 4), 1)
        pygame.draw.line(surf, C.WHITE, (mx, my + 4), (mx, my + 14), 1)

    def panel(self, surf, x, y, w, h):
        """半透明圆角底板。按内容高度现算，词条多一条就长一截，不会溢出。"""
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(s, (9, 13, 19, 205), (0, 0, w, h), border_radius=10)
        pygame.draw.rect(s, (46, 60, 78, 110), (0, 0, w, h), 1, border_radius=10)
        surf.blit(s, (x, y))

    def draw_hud(self, surf):
        p = self.player
        self.panel(surf, 0, 0, 400, 158)
        self.panel(surf, C.WIDTH - 300, 0, 300, 140 + 22 * len(p.upgrades))

        # HP 条 —— 它同时是血条和弹药条，这是本作的核心表达
        x, y, w, h = 28, 24, 360, 20
        pygame.draw.rect(surf, C.DARKGREY, (x, y, w, h), border_radius=4)
        ratio = max(0.0, p.hp / p.max_hp)
        col = C.HP_BAR_LOW if ratio < 0.35 else C.HP_BAR
        pygame.draw.rect(surf, col, (x, y, int(w * ratio), h), border_radius=4)
        pygame.draw.rect(surf, C.PANEL_EDGE, (x, y, w, h), 1, border_radius=4)

        cost = max(0.1, p.shot_cost())
        shots = int(p.hp // cost)
        txt = self.f_txt.render(f"生命 {int(p.hp)} / {int(p.max_hp)}", True, C.WHITE)
        surf.blit(txt, (x + 2, y + h + 6))
        if "burst" in p.upgrades:
            label = f"三连发 · 一次 {cost:g} 点 · 还能打 {shots} 次"
        elif "spread" in p.upgrades:
            label = f"散弹 3 发 · 一次 {cost:g} 点 · 还能打 {shots} 次"
        else:
            label = f"每发消耗 {cost:g} · 还能开 {shots} 枪"
        txt2 = self.f_small.render(label, True, C.GREY)
        surf.blit(txt2, (x + 2, y + h + 32))

        if shots <= 3:
            warn = self.f_mid.render("弹药告急", True, C.HP_BAR_LOW)
            surf.blit(warn, (x + 236, y + h + 28))

        # 经验条：击杀驱动成长，而不是等波次
        xy = y + h + 62
        pygame.draw.rect(surf, C.DARKGREY, (x, xy, w, 6), border_radius=3)
        xr = max(0.0, min(1.0, p.xp / max(1, p.xp_next)))
        pygame.draw.rect(surf, C.SHIELD, (x, xy, int(w * xr), 6), border_radius=3)
        lv = self.f_small.render(f"Lv.{p.level}　{p.xp} / {p.xp_next} EXP", True, C.GREY)
        surf.blit(lv, (x + 2, xy + 10))

        # 波次 / 分数
        wtxt = self.f_num.render(f"第 {self.wave} 波", True, C.WHITE)
        surf.blit(wtxt, (C.WIDTH - wtxt.get_width() - 30, 24))
        stxt = self.f_txt.render(f"得分 {self.score}    最高 {self.highscore}", True, C.GREY)
        surf.blit(stxt, (C.WIDTH - stxt.get_width() - 30, 60))
        ktxt = self.f_small.render(f"击杀 {self.kills}", True, C.GREY)
        surf.blit(ktxt, (C.WIDTH - ktxt.get_width() - 30, 86))

        # 词条列表（按配表顺序稳定显示，叠级的显示 Lv.N）
        if p.upgrades:
            yy = 130
            hdr = self.f_small.render("已获得", True, C.GOLD)
            surf.blit(hdr, (C.WIDTH - 250, yy - 24))
            for u in C.UPGRADES:
                if u["id"] not in p.upgrades:
                    continue
                lvl = p.upgrade_level(u["id"])
                label = u["name"] + (f" Lv.{lvl}" if u.get("max_level", 1) > 1 else "")
                it = self.f_small.render("· " + label, True, C.GREY)
                surf.blit(it, (C.WIDTH - 250, yy))
                yy += 22

        # 护盾
        if p.shield > 0:
            s = self.f_small.render(f"护盾 {p.shield}", True, C.SHIELD)
            surf.blit(s, (x + 190, xy + 10))

        # 波次间隔提示
        if self.waiting_wave and self.wave_timer > 0 and self.state == "playing":
            t = self.f_mid.render(f"下一波 {max(0, self.wave_timer):.1f}", True, C.GREY)
            surf.blit(t, (C.WIDTH // 2 - t.get_width() // 2, 96))

    # ---------------- 界面：标题 ----------------
    def draw_title(self, surf):
        self.draw_grid(surf)
        t1 = self.f_huge.render("血 弹", True, C.HP_BAR)
        surf.blit(t1, (C.WIDTH // 2 - t1.get_width() // 2, 150))
        sub = self.f_big.render("BLOOD BULLET", True, C.WHITE)
        surf.blit(sub, (C.WIDTH // 2 - sub.get_width() // 2, 240))

        lines = [
            ("开枪消耗的是你自己的生命。", C.WHITE),
            ("每发 3 点。杀敌才能回血。", C.WHITE),
            ("", C.WHITE),
            ("WASD 移动　鼠标瞄准　左键 / 空格 开火", C.GREY),
            ("精准 = 生存。打空一发，你就亏了。", C.GOLD),
        ]
        y = 320
        for s, c in lines:
            img = self.f_txt.render(s, True, c)
            surf.blit(img, (C.WIDTH // 2 - img.get_width() // 2, y))
            y += 34

        tip = self.f_mid.render("按 空格 开始", True, C.PLAYER)
        surf.blit(tip, (C.WIDTH // 2 - tip.get_width() // 2, 540))
        if self.highscore:
            h = self.f_txt.render(f"历史最高分　{self.highscore}", True, C.GOLD)
            surf.blit(h, (C.WIDTH // 2 - h.get_width() // 2, 590))

    # ---------------- 界面：升级三选一 ----------------
    def draw_upgrade(self, surf):
        self.draw_play(surf)
        mask = pygame.Surface((C.WIDTH, C.HEIGHT))
        mask.set_alpha(210)
        mask.fill((6, 9, 14))
        surf.blit(mask, (0, 0))

        title = self.f_big.render(f"Lv.{self.player.level}　选择一项进化", True, C.GOLD)
        surf.blit(title, (C.WIDTH // 2 - title.get_width() // 2, 90))

        cw, ch = 300, 300
        gap = 34
        total = len(self.pending_upgrades) * cw + (len(self.pending_upgrades) - 1) * gap
        sx = (C.WIDTH - total) // 2
        mx, my = pygame.mouse.get_pos()
        self.card_rects = []

        for i, u in enumerate(self.pending_upgrades):
            x = sx + i * (cw + gap)
            y = 178
            rect = pygame.Rect(x, y, cw, ch)
            self.card_rects.append(rect)
            hover = rect.collidepoint(mx, my)
            bg = (30, 40, 54) if hover else C.PANEL
            edge = C.GOLD if hover else C.PANEL_EDGE
            pygame.draw.rect(surf, bg, rect, border_radius=10)
            pygame.draw.rect(surf, edge, rect, 2 if hover else 1, border_radius=10)

            ic = self.f_big.render(u["icon"], True, C.GOLD)
            surf.blit(ic, (x + cw // 2 - ic.get_width() // 2, y + 26))

            if u.get("form"):
                tag = self.f_small.render("形态 · 唯一", True, C.BULLET)
                surf.blit(tag, (x + cw - tag.get_width() - 18, y + 16))
            elif u.get("_next_level", 1) > 1:
                tag = self.f_small.render(f"Lv.{u['_current_level']} → Lv.{u['_next_level']}", True, C.GOLD)
                surf.blit(tag, (x + cw - tag.get_width() - 18, y + 16))

            nm = self.f_mid.render(u["name"], True, C.WHITE)
            surf.blit(nm, (x + cw // 2 - nm.get_width() // 2, y + 84))

            # 描述自动换行
            desc = u["desc"]
            yy = y + 132
            line = ""
            for chx in desc:
                test = line + chx
                if self.f_small.size(test)[0] > cw - 44:
                    img = self.f_small.render(line, True, C.GREY)
                    surf.blit(img, (x + 22, yy))
                    yy += 26
                    line = chx
                else:
                    line = test
            if line:
                img = self.f_small.render(line, True, C.GREY)
                surf.blit(img, (x + 22, yy))

            hint = self.f_small.render(f"按 {i + 1} 或点击", True, C.DARKGREY)
            surf.blit(hint, (x + cw // 2 - hint.get_width() // 2, y + ch - 34))

        self.draw_cursor(surf)

    # ---------------- 界面：暂停 ----------------
    def draw_pause(self, surf):
        self.draw_play(surf)
        mask = pygame.Surface((C.WIDTH, C.HEIGHT))
        mask.set_alpha(190)
        mask.fill((6, 9, 14))
        surf.blit(mask, (0, 0))
        t = self.f_big.render("已暂停", True, C.WHITE)
        surf.blit(t, (C.WIDTH // 2 - t.get_width() // 2, C.HEIGHT // 2 - 60))
        h = self.f_txt.render("ESC 或 空格 继续", True, C.GREY)
        surf.blit(h, (C.WIDTH // 2 - h.get_width() // 2, C.HEIGHT // 2 + 4))
        self.draw_cursor(surf)

    # ---------------- 界面：三段式死亡结算 ----------------
    def draw_dead(self, surf):
        self.draw_play(surf)
        mask = pygame.Surface((C.WIDTH, C.HEIGHT))
        mask.set_alpha(238)
        mask.fill((6, 9, 14))
        surf.blit(mask, (0, 0))

        pw, ph = 880, (510 if self.death_stage == 2 else 400)
        px = (C.WIDTH - pw) // 2
        py = (C.HEIGHT - ph) // 2
        panel = pygame.Rect(px, py, pw, ph)
        pygame.draw.rect(surf, C.PANEL, panel, border_radius=12)
        pygame.draw.rect(surf, C.PANEL_EDGE, panel, 2, border_radius=12)

        title, sub_, tip = self.death_texts()
        cx = C.WIDTH // 2

        t = self.f_big.render(title, True, C.HP_BAR if self.death_stage == 0 else C.WHITE)
        surf.blit(t, (cx - t.get_width() // 2, py + 36))

        yy = py + 100
        for line, color, size in sub_:
            f = self.f_mid if size == "big" else self.f_txt
            img = f.render(line, True, color)
            surf.blit(img, (cx - img.get_width() // 2, yy))
            yy += 42 if size == "big" else 32

        if self.death_stage == 2:
            self.draw_run_stats(surf, cx, py + 184)

        hint = self.f_small.render(tip, True, C.GREY)
        surf.blit(hint, (cx - hint.get_width() // 2, py + ph - 34))

        # 决策层：给真正的主按钮，而不是一行小字提示
        if self.death_stage == 2:
            mx, my = pygame.mouse.get_pos()
            bw, bh = 300, 54
            bx = cx - bw // 2
            by = py + 322
            self.btn_restart = pygame.Rect(bx, by, bw, bh)
            hov = self.btn_restart.collidepoint(mx, my)
            pygame.draw.rect(surf, (250, 78, 104) if hov else C.HP_BAR,
                             self.btn_restart, border_radius=10)
            pygame.draw.rect(surf, C.WHITE, self.btn_restart, 2, border_radius=10)
            bt = self.f_mid.render("再来一局", True, C.WHITE)
            surf.blit(bt, (cx - bt.get_width() // 2,
                           by + bh // 2 - bt.get_height() // 2 - 2))

            sb = self.f_txt.render("返回标题", True, C.GREY)
            self.btn_title = pygame.Rect(cx - 70, by + bh + 10, 140, 34)
            hov2 = self.btn_title.collidepoint(mx, my)
            sb = self.f_txt.render("返回标题", True, C.WHITE if hov2 else C.GREY)
            surf.blit(sb, (cx - sb.get_width() // 2, self.btn_title.y + 6))

        # 进度点（最后一屏不再需要，避免与按钮重叠）
        if self.death_stage < 2:
            for i in range(3):
                col = C.GOLD if i == self.death_stage else C.DARKGREY
                pygame.draw.circle(surf, col, (cx - 20 + i * 20, py + ph - 72), 4)

        self.death_rect = panel
        self.draw_cursor(surf)

    def draw_run_stats(self, surf, cx, top):
        """局后统计：左边本局构筑，右边战斗数据，不用翻文档就能复盘这一局。"""
        p = self.player
        left_x = cx - 390
        right_x = cx + 36
        col_w = 300

        # 左：本局词条（两小列，最多展示 8 项）
        items = []
        for u in C.UPGRADES:
            if u["id"] not in p.upgrades:
                continue
            lvl = p.upgrade_level(u["id"])
            label = u["name"] + (f" Lv.{lvl}" if u.get("max_level", 1) > 1 else "")
            items.append(label)
        built = len(items)
        hdr = self.f_small.render(f"本局构筑（{built} 项）", True, C.GOLD)
        surf.blit(hdr, (left_x, top))
        shown = items[:8]
        for i, label in enumerate(shown):
            gx = left_x + (i // 4) * 190
            gy = top + 26 + (i % 4) * 24
            img = self.f_small.render("· " + label, True, C.WHITE)
            surf.blit(img, (gx, gy))
        if built > 8:
            more = self.f_small.render(f"…… 另有 {built - 8} 项", True, C.GREY)
            surf.blit(more, (left_x + 190, top + 26 + 3 * 24))
        if not items:
            none = self.f_small.render("还没拿到词条就倒下了", True, C.GREY)
            surf.blit(none, (left_x, top + 26))

        # 右：战斗数据
        form_name = "默认直射"
        for u in C.UPGRADES:
            if u.get("form") and u["id"] in p.upgrades:
                form_name = u["name"]
                break
        hdr2 = self.f_small.render(f"战斗统计 · 形态 {form_name}", True, C.GOLD)
        surf.blit(hdr2, (right_x, top))
        acc = (p.shots_hit / p.shots_fired * 100) if p.shots_fired else 0.0
        net = int(round(p.hp_spent - p.hp_healed))
        rows = [
            f"命中率 {acc:.0f}%（命中 {p.shots_hit} / 开火 {p.shots_fired}）",
            f"造成伤害 {int(p.damage_dealt)}",
            f"血耗 {int(p.hp_spent)} · 回血 {int(p.hp_healed)}",
            f"净耗血 {net} · 击杀 {self.kills} · 第 {self.wave} 波",
        ]
        for i, line in enumerate(rows):
            img = self.f_small.render(line, True, C.WHITE)
            surf.blit(img, (right_x, top + 26 + i * 24))

    def death_texts(self):
        stage = self.death_stage
        cause_name, cause_why, cause_advice = self.death_cause

        if stage == 0:
            # 情绪层：先告诉他「差在哪」，不给数据墙
            if self.highscore and self.score >= self.highscore and self.score > 0:
                head = "刷新纪录了"
                body = [(f"这一局 {self.score} 分，是你打得最远的一次。", C.GOLD, "big"),
                        (f"撑过 {self.wave} 波，击杀 {self.kills} 只。", C.WHITE, "mid")]
            else:
                gap = max(0, self.highscore - self.score)
                head = "就差一点"
                body = [(f"距离你的最好成绩还差 {gap} 分。", C.WHITE, "big"),
                        (f"这次撑到第 {self.wave} 波，击杀 {self.kills} 只。", C.WHITE, "mid")]
            body.append((f"Lv.{self.player.level} · 存活 {int(self.time)} 秒 · {self.player.shots_fired} 发子弹，"
                         f"烧掉 {int(self.player.hp_spent)} 点血", C.GREY, "mid"))
            return head, body, "空格 / 点击 —— 看看为什么死"

        if stage == 1:
            # 复盘层：一句话归因 + 一句可执行的建议
            head = "你死于：" + cause_name
            body = [(cause_why, C.WHITE, "big"),
                    ("", C.GREY, "mid"),
                    (cause_advice, C.GOLD, "mid")]
            return head, body, "空格 / 点击 —— 下一步"

        # 决策层
        head = "下一步"
        body = [(f"再打一局，试着做到：{cause_advice}", C.WHITE, "mid"),
                (f"累计击杀 {self.kills} · 最高分 {self.highscore}", C.GREY, "mid")]
        return head, body, "按 R 再来一局　按 ESC 回标题"

    # ---------------- 主循环 ----------------
    def run(self):
        running = True
        while running:
            dt = min(0.033, self.clock.tick(C.FPS) / 1000.0)
            keys = pygame.key.get_pressed()
            mx, my = pygame.mouse.get_pos()
            mouse_world = Vector2(mx - self.cam[0], my - self.cam[1])

            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    running = False

                elif ev.type == pygame.KEYDOWN:
                    if self.state == "title" and ev.key == pygame.K_SPACE:
                        self.reset()
                        self.spawn_wave()
                        self.state = "playing"
                    elif self.state == "playing" and ev.key == pygame.K_ESCAPE:
                        self.state = "paused"
                    elif self.state == "paused" and ev.key in (pygame.K_ESCAPE,
                                                               pygame.K_SPACE):
                        self.suppress_fire = True
                        self.state = "playing"
                    elif self.state == "dead":
                        if ev.key == pygame.K_SPACE:
                            self.death_stage = min(2, self.death_stage + 1)
                        elif ev.key == pygame.K_r:
                            self.reset()
                            self.spawn_wave()
                            self.state = "playing"
                        elif ev.key == pygame.K_ESCAPE:
                            self.state = "title"
                    elif self.state == "upgrade":
                        if ev.key in (pygame.K_1, pygame.K_2, pygame.K_3):
                            self.choose_upgrade(ev.key - pygame.K_1)
                        elif ev.key == pygame.K_TAB:
                            pass

                elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                    if self.state == "dead":
                        if self.death_stage < 2:
                            self.death_stage += 1
                        else:
                            if getattr(self, "btn_restart", pygame.Rect(0, 0, 0, 0)).collidepoint(ev.pos):
                                self.reset()
                                self.spawn_wave()
                                self.state = "playing"
                                self.suppress_fire = True
                            elif getattr(self, "btn_title", pygame.Rect(0, 0, 0, 0)).collidepoint(ev.pos):
                                self.state = "title"
                    elif self.state == "upgrade":
                        for i, r in enumerate(getattr(self, "card_rects", [])):
                            if r.collidepoint(ev.pos):
                                self.choose_upgrade(i)
                                break

            if self.state == "playing":
                firing = keys[pygame.K_SPACE] or pygame.mouse.get_pressed()[0]
                if self.suppress_fire:
                    # 上一帧是点卡片 / 点重开，左键还没松，别顺手把这一枪打出去
                    self.suppress_fire = False
                    firing = False
                if firing:
                    new = self.player.try_fire()
                    if new:
                        self.bullets.extend(new)
                        self.burst(self.player.pos + self.player.aim * 16,
                                   C.BULLET, 3, 160, 2, 0.2)
                        if self.snd_shoot:
                            self.snd_shoot.play()
                elif self.player.fire_cd <= 0 and not self.player.can_fire():
                    # 开不出枪：短暂提示，强化「血即弹药」的痛感
                    if random.random() < 0.08:
                        self.float_text(self.player.pos - Vector2(0, 26),
                                        "没血了", C.HP_BAR_LOW, 16)
                self.update(dt, keys, mouse_world)

            # 绘制
            if self.state == "title":
                self.draw_title(self.screen)
            elif self.state == "playing":
                self.draw_play(self.screen)
            elif self.state == "upgrade":
                self.draw_upgrade(self.screen)
            elif self.state == "paused":
                self.draw_pause(self.screen)
            elif self.state == "dead":
                self.draw_dead(self.screen)

            pygame.display.flip()

        pygame.quit()


def main():
    Game().run()


if __name__ == "__main__":
    main()
