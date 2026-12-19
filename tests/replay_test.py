# -*- coding: utf-8 -*-
"""随机过程回放测试：固定 seed + 逐帧输入序列可以让同一局逐帧复现。

运行：python -m pytest tests/replay_test.py -q
"""
import os
import sys
import copy
import unittest
import json
import tempfile

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import replay  # noqa: E402

SECONDS = 4.0


class TestReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rec = replay.record(seed=7, seconds=SECONDS, jitter=16)

    def test_record_has_frames_and_fingerprint(self):
        self.assertGreater(len(self.rec["frames"]), 30)
        self.assertEqual(self.rec["header"]["seed"], 7)
        self.assertTrue(self.rec["fingerprint"].startswith("playing|"))

    def test_replay_matches_recording(self):
        fp, n = replay.replay(self.rec)
        self.assertEqual(n, len(self.rec["frames"]))
        self.assertEqual(fp, self.rec["fingerprint"])

    def test_replay_is_deterministic(self):
        fp1, _ = replay.replay(self.rec)
        fp2, _ = replay.replay(self.rec)
        self.assertEqual(fp1, fp2)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "replay_test.jsonl")
            replay.write_replay(self.rec, path)
            loaded = replay.load_replay(path)
            self.assertEqual(loaded["header"]["seed"], 7)
            self.assertEqual(len(loaded["frames"]), len(self.rec["frames"]))
            self.assertEqual(loaded["fingerprint"], self.rec["fingerprint"])
            fp, _ = replay.replay(loaded)
            self.assertEqual(fp, self.rec["fingerprint"])

    def test_tampered_fire_flag_changes_result(self):
        tampered = copy.deepcopy(self.rec)
        # 只抹掉一帧开火会被下一次连射补回来（冷却结束后照常开火）；抹掉前 60 帧整段开火才改变结果
        for f in tampered["frames"][:60]:
            f[3] = 0
        fp, _ = replay.replay(tampered)
        self.assertNotEqual(fp, self.rec["fingerprint"])

    def test_tampered_keys_changes_result(self):
        tampered = copy.deepcopy(self.rec)
        for f in tampered["frames"][:20]:
            if "d" in f[0]:
                f[0] = f[0].replace("d", "")
            else:
                f[0] = f[0] + "d"
        fp, _ = replay.replay(tampered)
        self.assertNotEqual(fp, self.rec["fingerprint"])

    def test_different_seed_differs(self):
        other = replay.record(seed=8, seconds=SECONDS, jitter=16)
        self.assertNotEqual(other["fingerprint"], self.rec["fingerprint"])

    def test_partial_replay_frame_count(self):
        fp, n = replay.replay(self.rec, stop_at=30)
        self.assertEqual(n, 30)
        self.assertTrue(fp)

    def test_unsupported_version_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bad.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps({"version": 99, "seed": 1}) + "\n")
            with self.assertRaises(ValueError):
                replay.load_replay(path)
