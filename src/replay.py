# -*- coding: utf-8 -*-
"""固定种子 + 输入序列录制/回放：把一局随机过程变成可复现的录像。

用法：
    python replay.py record --seed 7 --seconds 15 --out replay_7.jsonl
    python replay.py verify replay_7.jsonl
    python replay.py show replay_7.jsonl

原理：游戏内所有随机都走全局 `random`，录制时 `random.seed(seed)` 后只跑这一局；
机器人瞄准抖动单独用 `random.Random(bot_seed)`，不污染游戏随机流。
逐帧记下「按了哪些键 / 鼠标世界坐标 / 是否开火」，回放时用同一个 seed 重跑同一批输入，
游戏内部的刷怪、暴击、掉落、词条抽取会走到完全相同的随机序列。
"""
import os
import sys
import json
import math
import random
import argparse

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import pygame  # noqa: E402
from pygame.math import Vector2  # noqa: E402
import config as C  # noqa: E402
from game import Game  # noqa: E402

VERSION = 1
FIRE_CONE = 7.0


_KEYMAP = {"w": pygame.K_w, "a": pygame.K_a, "s": pygame.K_s, "d": pygame.K_d}


class FrameKeys:
    def __init__(self, pressed=()):
        self.pressed = {_KEYMAP[c] for c in pressed if c in _KEYMAP}

    def __getitem__(self, k):
        return k in self.pressed


def fingerprint(g):
    """一帧结束时的状态指纹：任何随机结果不同都会让它变。"""
    p = g.player
    return "%s|%d|%d|%d|%.3f|%.3f|%.3f|%d|%d" % (
        g.state, g.wave, g.kills, g.score, p.hp, p.pos.x, p.pos.y,
        len(g.enemies), len(g.bullets))


def _new_game(seed):
    random.seed(seed)
    g = Game()
    g.reset()
    g.spawn_wave()
    g.state = "playing"
    return g


def _bot_inputs(g, bot_rng, jitter):
    target, best = None, 1e18
    for e in g.enemies:
        d2 = (e.pos - g.player.pos).length_squared()
        if d2 < best:
            best, target = d2, e
    if target is not None:
        mouse = (target.pos.x + bot_rng.uniform(-jitter, jitter),
                 target.pos.y + bot_rng.uniform(-jitter, jitter))
    else:
        mouse = (g.player.pos.x + 240, g.player.pos.y)
    pressed = []
    if target is not None and best < 210 ** 2:
        away = g.player.pos - target.pos
        if away.length_squared() > 1:
            away = away.normalize()
        if away.x > 0.3:
            pressed.append("d")
        if away.x < -0.3:
            pressed.append("a")
        if away.y > 0.3:
            pressed.append("s")
        if away.y < -0.3:
            pressed.append("w")
    return target, mouse, "".join(pressed)


def _wants_fire(g, target):
    if g.state != "playing" or target is None:
        return False
    to_t = target.pos - g.player.pos
    if not (1 < to_t.length() < 620):
        return False
    cos = max(-1.0, min(1.0, g.player.aim.dot(to_t.normalize())))
    return math.degrees(math.acos(cos)) <= FIRE_CONE


def record(seed, seconds=10.0, jitter=16, bot_seed=None, out_path=None):
    """跑一局并录制输入序列；返回 dict（header + frames + fingerprint）。"""
    dt = 1.0 / C.FPS
    g = _new_game(seed)
    bot_rng = random.Random(seed if bot_seed is None else bot_seed)
    header = {"version": VERSION, "seed": seed, "fps": C.FPS, "dt": dt,
              "jitter": jitter, "bot_seed": seed if bot_seed is None else bot_seed,
              "seconds": seconds}
    frames = []
    ticks = 0
    limit = int(seconds * C.FPS)
    while g.state != "dead" and ticks < limit:
        ticks += 1
        target, mouse, keys_s = _bot_inputs(g, bot_rng, jitter)
        keys = FrameKeys(keys_s)
        m = (round(mouse[0], 1), round(mouse[1], 1))
        g.update(dt, keys, Vector2(*m))
        fired = 0
        if _wants_fire(g, target):
            new = g.player.try_fire()
            if new:
                g.bullets.extend(new)
                fired = 1
        if g.state == "upgrade":
            g.choose_upgrade(0)
        frames.append([keys_s, m[0], m[1], fired])
    rec = {"header": header, "frames": frames, "fingerprint": fingerprint(g),
           "final": {"state": g.state, "wave": g.wave, "kills": g.kills,
                     "score": g.score, "seconds": ticks / C.FPS}}
    if out_path:
        write_replay(rec, out_path)
    return rec


def write_replay(rec, path):
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(rec["header"], ensure_ascii=False) + "\n")
        for fr in rec["frames"]:
            f.write(json.dumps(fr, separators=(",", ":")) + "\n")
        f.write(json.dumps({"fingerprint": rec["fingerprint"],
                            "final": rec.get("final", {})}, ensure_ascii=False) + "\n")


def load_replay(path):
    header, frames, tail = None, [], None
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if i == 0:
                if obj.get("version") != VERSION:
                    raise ValueError("不支持的录像版本: %r" % obj.get("version"))
                header = obj
            elif "fingerprint" in obj:
                tail = obj
            else:
                frames.append(obj)
    return {"header": header, "frames": frames, "fingerprint": (tail or {}).get("fingerprint"),
            "final": (tail or {}).get("final", {})}


def replay(rec, stop_at=None):
    """按录像里的 seed 与逐帧输入重跑，返回 (最终指纹, 帧数)。"""
    h = rec["header"]
    dt = h.get("dt", 1.0 / h.get("fps", C.FPS))
    g = _new_game(h["seed"])
    frames = rec["frames"] if stop_at is None else rec["frames"][:stop_at]
    for keys_s, mx, my, fire in frames:
        g.update(dt, FrameKeys(keys_s), Vector2(mx, my))
        if fire and g.state == "playing":
            new = g.player.try_fire()
            if new:
                g.bullets.extend(new)
        if g.state == "upgrade":
            g.choose_upgrade(0)
    return fingerprint(g), len(frames)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("record", help="录制一局")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--seconds", type=float, default=15.0)
    p.add_argument("--jitter", type=int, default=16)
    p.add_argument("--out", default="replay.jsonl")
    v = sub.add_parser("verify", help="回放并校验是否逐帧复现")
    v.add_argument("path")
    s = sub.add_parser("show", help="查看录像头部与结果")
    s.add_argument("path")
    args = ap.parse_args()

    if args.cmd == "record":
        rec = record(args.seed, args.seconds, args.jitter, out_path=args.out)
        print("已录制 %d 帧 -> %s" % (len(rec["frames"]), args.out))
        print("结果:", rec["final"])
        print("指纹:", rec["fingerprint"])
        return
    rec = load_replay(args.path)
    if args.cmd == "show":
        print("头部:", rec["header"])
        print("帧数: %d" % len(rec["frames"]))
        print("录像指纹:", rec["fingerprint"])
        return
    fp, n = replay(rec)
    ok = (fp == rec["fingerprint"])
    print("回放 %d 帧  指纹: %s" % (n, fp))
    print("录像指纹: %s" % rec["fingerprint"])
    print("RESULT:", "一致，可复现" if ok else "不一致")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
