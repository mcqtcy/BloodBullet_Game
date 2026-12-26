# -*- coding: utf-8 -*-
"""实体层：玩家 / 敌人 / 子弹 / 粒子 / 飘字。只做数据与自身绘制，不含游戏流程。"""
import math
import random
import itertools
import pygame
from pygame.math import Vector2

import config as C

# 敌人个体编号：归因要区分「3 个不同敌人」和「同一种敌人 3 只」，
# 用单调递增的 uid 而不是 id()，避免对象回收后 id 被复用。
_ENEMY_UID = itertools.count(1)


def _alpha_circle(surf, color, center, radius, alpha):
    """半透明圆：先画到临时 Surface 再叠加，用于光晕 / 拖尾。"""
    if radius <= 0:
        return
    s = pygame.Surface((radius * 2, radius * 2), pygame.SRCALPHA)
    pygame.draw.circle(s, (color[0], color[1], color[2], alpha),
                       (radius, radius), radius)
    surf.blit(s, (int(center[0]) - radius, int(center[1]) - radius))


class FloatingText:
    def __init__(self, pos, text, color, size=18, vy=-46, life=0.85):
        self.pos = Vector2(pos)
        self.text = text
        self.color = color
        self.size = size
        self.vy = vy
        self.life = life
        self.max_life = life

    def update(self, dt):
        self.pos.y += self.vy * dt
        self.vy *= 0.94
        self.life -= dt
        return self.life > 0

    def draw(self, surf, get_font, cam):
        a = max(0.0, min(1.0, self.life / self.max_life * 1.6))
        img = get_font(self.size).render(self.text, True, self.color)
        img.set_alpha(int(255 * a))
        surf.blit(img, (self.pos.x + cam[0] - img.get_width() / 2,
                        self.pos.y + cam[1] - img.get_height() / 2))


class Particle:
    def __init__(self, pos, color, speed=220, life=0.45, size=3, angle=None):
        self.pos = Vector2(pos)
        a = angle if angle is not None else random.uniform(0, math.tau)
        sp = random.uniform(speed * 0.35, speed)
        self.vel = Vector2(math.cos(a), math.sin(a)) * sp
        self.color = color
        self.life = life * random.uniform(0.7, 1.2)
        self.max_life = self.life
        self.size = size

    def update(self, dt):
        self.pos += self.vel * dt
        self.vel *= 0.90
        self.life -= dt
        return self.life > 0

    def draw(self, surf, cam):
        a = max(0.0, self.life / self.max_life)
        r = max(1, int(self.size * a))
        pygame.draw.circle(surf, self.color,
                           (int(self.pos.x + cam[0]), int(self.pos.y + cam[1])), r)


class Bullet:
    def __init__(self, pos, vel, dmg, friendly=True, radius=C.P_BULLET_R, pierce=0,
                 color=None, owner=None, cost=0.0, shot_id=0):
        self.pos = Vector2(pos)
        self.vel = Vector2(vel)
        self.dmg = dmg
        self.friendly = friendly
        self.radius = radius
        self.pierce = pierce
        self.owner = owner       # 敌弹来自哪个敌人（uid），用于死因归因去重
        self.cost = cost         # 这一发子弹花了多少血（散弹/三连发要按发计），用于击杀返还
        self.shot_id = shot_id   # 同一次扣扳机打出的子弹共享编号，用于统计「扣扳机命中率」
        self.hit = set()
        self.life = 1.6
        self.color = color or (C.BULLET if friendly else C.EBULLET)
        self.dead = False

    def update(self, dt):
        self.pos += self.vel * dt
        self.life -= dt
        if self.life <= 0:
            self.dead = True
        if not (-80 < self.pos.x < C.WIDTH + 80 and -80 < self.pos.y < C.HEIGHT + 80):
            self.dead = True

    def draw(self, surf, cam):
        pygame.draw.circle(surf, self.color,
                           (int(self.pos.x + cam[0]), int(self.pos.y + cam[1])),
                           self.radius)


class Enemy:
    def __init__(self, kind, pos, elite=False):
        t = dict(C.ENEMY[kind])
        self.uid = next(_ENEMY_UID)
        self.kind = kind
        self.elite = elite
        self.label = t["label"]
        self.pos = Vector2(pos)
        self.radius = t["r"] * (C.ELITE_MULT["r"] if elite else 1.0)
        self.hp = t["hp"] * (C.ELITE_MULT["hp"] if elite else 1.0)
        self.max_hp = self.hp
        self.speed = t["speed"] * (C.ELITE_MULT["speed"] if elite else 1.0)
        self.touch_dmg = t["dmg"] * (C.ELITE_MULT["dmg"] if elite else 1.0)
        self.heal = t["heal"] * (C.ELITE_MULT["heal"] if elite else 1.0)
        self.score = t["score"] * (C.ELITE_MULT["score"] if elite else 1.0)
        self.color = C.ENEMY_COLORS["elite"] if elite else t["color"]
        self.keep_dist = t.get("keep_dist", 0)
        self.shoot_cd_base = t.get("shoot_cd", 0)
        self.shoot_cd = random.uniform(0.3, self.shoot_cd_base or 0.6)
        self.bullet_spd = t.get("bullet_spd", 0)
        self.bullet_dmg = t.get("bullet_dmg", 0) * (C.ELITE_MULT["dmg"] if elite else 1.0)
        self.charge_speed = t.get("charge_speed", 0)
        self.windup = t.get("windup", 0)
        self.charge_cd_base = t.get("charge_cd", 0)
        self.charge_cd = 0.0
        self.charge_time = t.get("charge_time", 0)
        self.state = "approach"
        self.timer = 0.0
        self.charge_dir = Vector2(1, 0)
        self.flash = 0.0
        self.dead = False
        self.hit_cd = 0.0
        self.hits_taken = 0      # 被玩家子弹命中的次数
        self.cost_taken = 0.0    # 在它身上花掉的血（按发累计），击杀返还按这个算

    @property
    def alive(self):
        return not self.dead

    def take_damage(self, dmg):
        self.hp -= dmg
        self.flash = 0.12
        if self.hp <= 0:
            self.dead = True
        return self.dead

    def update(self, dt, player):
        to_p = player.pos - self.pos
        dist = to_p.length()
        if dist < 1e-4:
            to_p = Vector2(1, 0)
            dist = 1.0
        direction = to_p / dist
        self.flash = max(0.0, self.flash - dt)
        self.hit_cd = max(0.0, self.hit_cd - dt)

        if self.kind == "chaser":
            self.pos += direction * self.speed * dt

        elif self.kind == "shooter":
            if dist > self.keep_dist:
                self.pos += direction * self.speed * dt
            elif dist < self.keep_dist * 0.72:
                self.pos -= direction * self.speed * 0.8 * dt
            else:
                # 侧向游走，避免站桩
                side = Vector2(-direction.y, direction.x)
                self.pos += side * self.speed * 0.55 * dt
            self.shoot_cd -= dt
            if self.shoot_cd <= 0 and dist < 620:
                self.shoot_cd = self.shoot_cd_base
                return Bullet(self.pos, direction * self.bullet_spd,
                              self.bullet_dmg, friendly=False, radius=5, owner=self.uid)

        elif self.kind == "charger":
            self.charge_cd = max(0.0, self.charge_cd - dt)
            if self.state == "approach":
                self.pos += direction * self.speed * dt
                if dist < 320 and self.charge_cd <= 0:
                    self.state = "windup"
                    self.timer = self.windup
                    self.charge_dir = direction
            elif self.state == "windup":
                self.timer -= dt
                if self.timer <= 0:
                    self.state = "charge"
                    self.timer = self.charge_time
            elif self.state == "charge":
                self.pos += self.charge_dir * self.charge_speed * dt
                self.timer -= dt
                if self.timer <= 0:
                    self.state = "recover"
                    self.timer = 0.45
            elif self.state == "recover":
                self.timer -= dt
                if self.timer <= 0:
                    self.state = "approach"
                    self.charge_cd = self.charge_cd_base

        # 边界内收
        self.pos.x = max(self.radius, min(C.WIDTH - self.radius, self.pos.x))
        self.pos.y = max(self.radius, min(C.HEIGHT - self.radius, self.pos.y))
        return None

    def draw(self, surf, cam, font=None):
        cx = int(self.pos.x + cam[0])
        cy = int(self.pos.y + cam[1])

        # 外发光：让敌人从深色背景里跳出来
        _alpha_circle(surf, self.color, (cx, cy), int(self.radius) + 10, 34)
        _alpha_circle(surf, self.color, (cx, cy), int(self.radius) + 5, 46)

        col = (255, 255, 255) if self.flash > 0 else self.color
        pygame.draw.circle(surf, col, (cx, cy), int(self.radius))
        pygame.draw.circle(surf, tuple(min(255, c + 60) for c in col),
                           (cx, cy), int(self.radius), 2)
        # 中心高光，强化「有生命的东西」
        pygame.draw.circle(surf, (255, 255, 255), (cx - 3, cy - 3), max(1, int(self.radius * 0.22)))

        # 血条
        if self.hp < self.max_hp:
            w = int(self.radius * 2.2)
            x = cx - w // 2
            y = cy - int(self.radius) - 9
            pygame.draw.rect(surf, C.DARKGREY, (x, y, w, 4))
            pygame.draw.rect(surf, C.HP_BAR, (x, y, int(w * max(0, self.hp / self.max_hp)), 4))

        # 冲锋前摇提示
        if self.state == "windup":
            pygame.draw.circle(surf, C.GOLD, (cx, cy), int(self.radius) + 7, 2)
        if self.elite:
            pygame.draw.circle(surf, C.GOLD, (cx, cy), int(self.radius) + 4, 2)


class Player:
    def __init__(self, pos):
        self.pos = Vector2(pos)
        self.vel = Vector2()
        self.max_hp = C.P_MAX_HP
        self.hp = C.P_MAX_HP
        self.radius = C.P_RADIUS
        self.aim = Vector2(1, 0)
        self.fire_cd = 0.0
        self.invuln = 0.0
        self.upgrades = set()          # 兼容旧逻辑：已拥有的词条 id
        self.upgrade_levels = {}       # 词条 id -> 当前等级（1~3）；旧测试直接 add 进 set 时按 1 级算
        self.form = None         # 已选的子弹形态（散弹 / 三连发 / 重弹，互斥）
        self.shield = 0
        self.shield_timer = 0.0
        self.still_time = 0.0
        self.hit_streak = 0
        self.free_shot = False
        self.predator_timer = 0.0
        self.hurt_flash = 0.0
        self.dead = False
        self.trail = []
        self.burst_queue = []    # 三连发排在后面的两发：[[延迟, 偏角, 伤害, 单发血耗], ...]
        # 统计（供结算归因用）
        self.shots_fired = 0
        self.shots_hit = 0
        self.hit_shots = set()
        self.damage_dealt = 0.0
        self.hp_spent = 0.0
        self.hp_healed = 0.0
        # 等级与经验：击杀驱动成长
        self.level = 1
        self.xp = 0
        self.xp_next = int(C.XP_BASE)

    def add_xp(self, amount):
        """返回本次是否升级（可能一次升多级则返回级数）"""
        self.xp += amount
        gained = 0
        while self.xp >= self.xp_next:
            self.xp -= self.xp_next
            self.level += 1
            self.xp_next = int(C.XP_BASE * (C.XP_GROWTH ** (self.level - 1)))
            gained += 1
        return gained

    def apply_heal(self, heal):
        """回血后只按实际血量增量记入 hp_healed，满血溢出不算回血。

        返回实际回血量；on_kill 仍返回名义 heal 供结算口径使用。
        """
        hp_before = self.hp
        self.hp = min(self.max_hp, self.hp + heal)
        actual = self.hp - hp_before
        self.hp_healed += actual
        return actual

    # ---- 词条与等级 ----
    def upgrade_level(self, uid):
        """当前词条等级；不在 self.upgrades 里为 0。直接 add 进 set 的旧写法按 1 级处理。"""
        if uid in self.upgrade_levels:
            return self.upgrade_levels[uid]
        return 1 if uid in self.upgrades else 0

    def grant_upgrade(self, uid):
        """拿一次词条：每次升级 +1 级，不超过配表 max_level；返回升完后的等级。"""
        max_level = 1
        for u in C.UPGRADES:
            if u["id"] == uid:
                max_level = u.get("max_level", 1)
                break
        cur = self.upgrade_level(uid)
        new = min(max_level, cur + 1)
        self.upgrades.add(uid)
        self.upgrade_levels[uid] = new
        return new

    def _staunch_ratio(self):
        return 0.35 + 0.05 * (self.upgrade_level("staunch") - 1)

    def _staunch_mult(self):
        return 2.0 + 0.25 * (self.upgrade_level("staunch") - 1)

    # ---- 词条派生数值 ----
    def shot_cost(self):
        """一次开火的总血耗。三连发按双倍结算（用户要求），静默/高温在倍数之前加减。"""
        cost = C.P_SHOT_COST
        hot = self.upgrade_level("hot")
        silent = self.upgrade_level("silent")
        if hot:
            cost += hot
        if silent and self.still_time >= 1.0:
            cost -= silent
        cost = max(0.0, cost)
        if "burst" in self.upgrades:
            cost *= C.BURST_COST_MULT
        return cost

    def bullet_damage(self):
        dmg = C.P_BULLET_DMG
        hot = self.upgrade_level("hot")
        if hot:
            dmg += 4 * hot
        if "heavy" in self.upgrades:
            dmg *= 1.6
        berserk = self.upgrade_level("berserk")
        if berserk:
            # 每级每缺 10 点 +3/+6/+9，上限 +12/+16/+20
            cap = 12 + 4 * (berserk - 1)
            dmg += min(cap, int((self.max_hp - self.hp) // 10) * 3 * berserk)
        return dmg

    def fire_interval(self):
        frenzy = self.upgrade_level("frenzy")
        mult = 1.0 + 0.30 + 0.15 * (frenzy - 1) if frenzy else 1.0
        return C.P_FIRE_CD / mult

    def kill_heal(self):
        heal = C.P_KILL_HEAL
        mag = self.upgrade_level("mag")
        if mag:
            heal += 4 * mag
        if "staunch" in self.upgrades and self.hp < self.max_hp * self._staunch_ratio():
            heal *= self._staunch_mult()
        predator = self.upgrade_level("predator")
        if predator and self.predator_timer > 0:
            heal += 6 * predator
        return heal

    def register_hit(self, shot_id):
        """同一次扣扳机（散弹 3 发共享编号）只算一次命中。"""
        if shot_id and shot_id not in self.hit_shots:
            self.hit_shots.add(shot_id)
            self.shots_hit += 1

    # ---- 生命周期 ----
    def update(self, dt, keys, mouse_world):
        self.aim = (Vector2(mouse_world) - self.pos)
        if self.aim.length_squared() > 1e-6:
            self.aim = self.aim.normalize()

        move = Vector2()
        if keys[pygame.K_a] or keys[pygame.K_LEFT]:
            move.x -= 1
        if keys[pygame.K_d] or keys[pygame.K_RIGHT]:
            move.x += 1
        if keys[pygame.K_w] or keys[pygame.K_UP]:
            move.y -= 1
        if keys[pygame.K_s] or keys[pygame.K_DOWN]:
            move.y += 1

        if move.length_squared() > 0:
            move = move.normalize()
            self.still_time = 0.0
        else:
            self.still_time += dt

        self.pos += move * C.P_SPEED * dt
        self.pos.x = max(self.radius, min(C.WIDTH - self.radius, self.pos.x))
        self.pos.y = max(self.radius, min(C.HEIGHT - self.radius, self.pos.y))

        self.trail.append(Vector2(self.pos))
        if len(self.trail) > 12:
            self.trail.pop(0)

        self.fire_cd = max(0.0, self.fire_cd - dt)
        self.invuln = max(0.0, self.invuln - dt)
        self.hurt_flash = max(0.0, self.hurt_flash - dt)
        self.predator_timer = max(0.0, self.predator_timer - dt)

        shield_lv = self.upgrade_level("shield")
        if shield_lv:
            self.shield_timer += dt
            interval = max(6.0, 12.0 - 2.0 * (shield_lv - 1))
            if self.shield_timer >= interval and self.shield < 3:
                self.shield_timer = 0.0
                self.shield += 1

        # 三连发排在后面的两发，到点就放出去
        new_bullets = []
        if self.burst_queue:
            for item in self.burst_queue:
                item[0] -= dt
            ready = [it for it in self.burst_queue if it[0] <= 0]
            self.burst_queue = [it for it in self.burst_queue if it[0] > 0]
            for _, ang, dmg, cost, shot_id in ready:
                new_bullets.append(self._make_bullet(ang, dmg, cost, shot_id))
        return new_bullets

    def _make_bullet(self, ang, dmg, cost, shot_id=0):
        aim = self.aim.rotate(ang) if ang else Vector2(self.aim)
        speed = C.P_BULLET_SPD * (0.75 if "heavy" in self.upgrades else 1.0)
        radius = C.P_BULLET_R * (2 if "heavy" in self.upgrades else 1)
        pierce = self.upgrade_level("pierce")
        return Bullet(self.pos + aim * (self.radius + 4), aim * speed, dmg,
                      friendly=True, radius=radius, pierce=pierce, cost=cost,
                      shot_id=shot_id)

    def can_fire(self):
        if self.fire_cd > 0 or self.dead:
            return False
        if self.free_shot:
            return True
        if self.shield > 0:
            return True
        return self.hp > self.shot_cost()

    def try_fire(self):
        """开火，返回这次打出的子弹列表（三连发只先出第一发，后两发排队）。"""
        if not self.can_fire():
            return []
        cost = self.shot_cost()
        if self.free_shot:
            self.free_shot = False
            spent = 0.0
        elif self.shield > 0:
            self.shield -= 1
            spent = 0.0
        else:
            self.hp -= cost
            spent = cost
        self.hp_spent += spent
        self.shots_fired += 1
        shot_id = self.shots_fired
        self.fire_cd = self.fire_interval()

        dmg = self.bullet_damage()
        if "burst" in self.upgrades:
            each = spent / C.BURST_COUNT
            for i in range(1, C.BURST_COUNT):
                self.burst_queue.append([i * C.BURST_GAP, 0, dmg * C.BURST_DMG, each, shot_id])
            return [self._make_bullet(0, dmg * C.BURST_DMG, each, shot_id)]
        if "spread" in self.upgrades:
            each = spent / C.SPREAD_COUNT
            return [self._make_bullet(a, dmg * C.SPREAD_DMG, each, shot_id)
                    for a in (-C.SPREAD_ANGLE, 0.0, C.SPREAD_ANGLE)]
        return [self._make_bullet(0, dmg, spent, shot_id)]

    def on_hit(self, crit):
        self.hit_streak += 1
        recycle = self.upgrade_level("recycle")
        if crit and recycle:
            self.apply_heal(2 * recycle + 1)
        precision = self.upgrade_level("precision")
        if precision and self.hit_streak >= 6 - precision:
            self.hit_streak = 0
            self.free_shot = True

    def on_miss(self):
        self.hit_streak = 0

    def on_kill(self, enemy, scale=1.0):
        # 核心经济：返还的是「你为这只怪花掉的血」，按固定倍数结算。
        # 所以打得准才有正收益，且收益永远正比于投入，不会随层数滚雪球。
        # 0.9.3 起按「实际打进它身上的血量」累计，散弹/三连发/免费枪都能算准。
        spent = enemy.cost_taken * C.KILL_HEAL_RATIO
        heal = max(spent, C.P_KILL_HEAL * 0.5)
        mag = self.upgrade_level("mag")
        if mag:
            heal += 4 * mag
        if "staunch" in self.upgrades and self.hp < self.max_hp * self._staunch_ratio():
            heal *= self._staunch_mult()
        predator = self.upgrade_level("predator")
        if predator and self.predator_timer > 0:
            heal += 6 * predator
        heal *= scale
        self.apply_heal(heal)
        self.predator_timer = 1.5
        return heal

    def take_damage(self, dmg):
        if self.invuln > 0 or self.dead:
            return False
        self.hp -= dmg
        self.invuln = C.P_INVULN
        self.hurt_flash = 0.25
        if self.hp <= 0:
            self.hp = 0
            self.dead = True
        return True

    def draw(self, surf, cam):
        cx = int(self.pos.x + cam[0])
        cy = int(self.pos.y + cam[1])

        # 拖尾：低成本地给移动加一点动量感
        for i, tp in enumerate(self.trail):
            a = int(46 * (i + 1) / len(self.trail))
            r = max(2, int(self.radius * (0.45 + 0.42 * (i + 1) / len(self.trail))))
            _alpha_circle(surf, C.PLAYER, (tp.x + cam[0], tp.y + cam[1]), r, a)

        # 光晕
        _alpha_circle(surf, C.PLAYER, (cx, cy), self.radius + 13, 30)

        # 护盾
        if self.shield > 0:
            for i in range(self.shield):
                pygame.draw.circle(surf, C.SHIELD, (cx, cy), int(self.radius) + 8 + i * 4, 2)

        col = C.PLAYER_HURT if self.hurt_flash > 0 else C.PLAYER
        pygame.draw.circle(surf, col, (cx, cy), self.radius)
        pygame.draw.circle(surf, (255, 255, 255), (cx, cy), self.radius, 2)

        # 朝向枪口
        tip = self.pos + self.aim * (self.radius + 9)
        pygame.draw.line(surf, C.WHITE, (cx, cy),
                         (int(tip.x + cam[0]), int(tip.y + cam[1])), 3)
