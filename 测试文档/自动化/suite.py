# -*- coding: utf-8 -*-
"""统一测试套件：把两个项目的用例收进一个入口，跑完出 HTML 报告和 JUnit XML。

用法：
    python suite.py                                   # 控制台 + 默认报告
    python suite.py --base http://127.0.0.1:8081      # 指定 Java 服务地址
    python suite.py --html reports/report.html --xml reports/junit.xml

两组用例：
  血弹回归    12 条，离线可跑（pygame 无头），直接复用 regression_test.py 里的用例函数，
              没有第二份实现。
  香蕉接口    打 Java 服务 8081。依赖 Python 推理后端的用例在后端不在场时标记为跳过，
              并在报告里写明原因，不用「环境不可用」当通过。

产物：
  reports/report.html   通过率、耗时、失败明细，单个 HTML 文件，无外部依赖
  reports/junit.xml     JUnit 格式，可被 Jenkins / GitLab CI 直接消费
"""
import argparse
import importlib.util
import os
import sys
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
GAME_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))     # BloodBullet_Game
DEFAULT_HTML = os.path.join(HERE, "reports", "report.html")
DEFAULT_XML = os.path.join(HERE, "reports", "junit.xml")


# ---------------------------------------------------------------- 血弹回归

def load_bloodbullet():
    """载入血弹的回归脚本，返回其中的用例函数（按源码顺序）。"""
    # 回归脚本在 tests/ 下；早期版本放在仓库根，后来移动过，这里两个位置都找，
    # 找不到就返回空——但**不能静默丢用例**，main() 会检查这组是否为空并给出提示。
    path = os.path.join(GAME_DIR, "regression_test.py")
    if not os.path.isfile(path):
        path = os.path.join(GAME_DIR, "tests", "regression_test.py")
    if not os.path.isfile(path):
        return []
    sys.path.insert(0, GAME_DIR)
    spec = importlib.util.spec_from_file_location("bloodbullet_regression", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    names = [n for n in dir(mod) if n.startswith("test_")]
    # 按 __main__ 里的调用顺序排，保持与脚本输出一致
    order = ["test_miss_breaks_streak", "test_multi_level_choices", "test_surround_attribution",
             "test_shooter_bullet_owner", "test_burst_form", "test_spread_form",
             "test_kill_return_by_cost", "test_berserk_cap", "test_form_exclusive",
             "test_no_fire_after_choose", "test_xp_curve_harder", "test_highscore_file"]
    names = [n for n in order if n in names] + [n for n in names if n not in order]
    return [(n, getattr(mod, n)) for n in names]


def make_bloodbullet_group(funcs):
    attrs = {}

    def make(fn):
        def case(self):
            fn()
        case.__doc__ = (fn.__doc__ or "").strip().split("\n")[0]
        case.__name__ = fn.__name__
        return case

    for name, fn in funcs:
        attrs[name] = make(fn)
    if not attrs:
        return None
    return type("血弹回归", (unittest.TestCase,), attrs)


# ---------------------------------------------------------------- 香蕉接口

def http(base, path, method="GET", body=b"", ctype=None, timeout=20):
    req = urllib.request.Request(base + path, data=body if method == "POST" else None,
                                 method=method)
    if ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")


BASE = "http://127.0.0.1:8081"
BACKEND_UP = None


def backend_alive():
    global BACKEND_UP
    if BACKEND_UP is None:
        try:
            code, body = http(BASE, "/health")
            BACKEND_UP = '"python":"up"' in body.replace(" ", "")
        except Exception:
            BACKEND_UP = False
    return BACKEND_UP


class 香蕉接口(unittest.TestCase):
    """Java 服务 8081 的接口用例，对应 测试用例表 TC-01 至 TC-12。"""

    def test_TC02_后端离线时健康检查仍可用(self):
        code, body = http(BASE, "/health")
        self.assertEqual(code, 200)
        self.assertIn('"status":"ok"', body.replace(" ", ""))
        if not backend_alive():
            self.assertIn('"python":"down"', body.replace(" ", ""))

    def test_TC03_连续调用健康检查结果一致(self):
        """同一窗口内连续调用，返回的 python 状态与地址必须一致。

        原设想是断言「第二次更快、走缓存」，但后端端口是直接拒绝连接（1ms 内返回），
        缓存省下的时间小到无法与抖动区分，这类断言会随机失败。改为断言幂等性，
        耗时记入报告由人工看，不放进断言。
        """
        bodies = []
        for _ in range(5):
            code, body = http(BASE, "/health")
            self.assertEqual(code, 200)
            bodies.append(body.replace(" ", ""))
        self.assertEqual(len(set(bodies)), 1,
                         "同一窗口内连续调用结果不一致：%s" % set(bodies))

    def test_TC05_空请求体返回400(self):
        code, body = http(BASE, "/predict", "POST", b"")
        self.assertEqual(code, 400)
        self.assertIn("empty body", body)

    def test_TC06_超过上限返回413(self):
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 + 1)
        code, body = http(BASE, "/predict", "POST", big, "image/png")
        self.assertEqual(code, 413)
        self.assertIn("too large", body)

    def test_TC07_GET调predict返回405(self):
        code, body = http(BASE, "/predict", "GET")
        self.assertEqual(code, 405)
        self.assertIn("use POST", body)

    def test_TC08_未知路径返回404JSON(self):
        code, body = http(BASE, "/no-such-path", "POST", b"x", "text/plain")
        self.assertEqual(code, 404)
        self.assertIn("not found", body)

    def test_TC09_后端不可用时返回503(self):
        if backend_alive():
            self.skipTest("后端在场，本条不适用")
        code, body = http(BASE, "/predict", "POST", b"fake-image-bytes", "image/png")
        self.assertEqual(code, 503)
        self.assertIn("not reachable", body)

    def test_TC10_统计数字与实际请求一致(self):
        _, before = http(BASE, "/stats")
        import json
        n0 = json.loads(before)["total"]
        for _ in range(3):
            http(BASE, "/health")
        _, after = http(BASE, "/stats")
        n1 = json.loads(after)["total"]
        self.assertGreaterEqual(n1 - n0, 3, "统计计数没有随请求增长：%d → %d" % (n0, n1))

    def test_TC12_并发4请求全部成功(self):
        import threading
        codes, lock = [], threading.Lock()

        def one():
            try:
                c, _ = http(BASE, "/health")
            except Exception as e:
                c = "EXC:%s" % type(e).__name__
            with lock:
                codes.append(c)

        ts = [threading.Thread(target=one) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(codes.count(200), 4, "并发结果：%s" % codes)

    def test_TC04_正常推理透传后端结果(self):
        if not backend_alive():
            self.skipTest("Python 推理后端不在场（numpy 与当前解释器版本不兼容）")
        img = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
        body = (b"--B\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.png\"\r\n"
                b"Content-Type: image/png\r\n\r\n" + img + b"\r\n--B--\r\n")
        code, _ = http(BASE, "/predict", "POST", body, "multipart/form-data; boundary=B")
        self.assertIn(code, (200, 400))


# ---------------------------------------------------------------- 结果收集

GROUP_OF = {"血弹回归": "血弹回归", "香蕉接口": "香蕉接口", "香蕉接口离线": "香蕉接口"}


class Recorder(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.records = []
        self._t0 = 0.0
        self._cur = None

    def startTest(self, test):
        self._t0 = time.perf_counter()
        self._cur = test
        super().startTest(test)

    def _push(self, status, message=""):
        cls = type(self._cur).__name__
        name = self._cur._testMethodName
        doc = self._cur.shortDescription() or ""
        self.records.append({
            "group": GROUP_OF.get(cls, cls),
            "name": name,
            "doc": doc,
            "status": status,
            "ms": (time.perf_counter() - self._t0) * 1000,
            "message": message.strip(),
        })

    def addSuccess(self, test):
        super().addSuccess(test)
        self._push("通过")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._push("失败", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self._push("错误", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._push("跳过", reason)


def write_xml(records, path, elapsed):
    suites = ET.Element("testsuites")
    groups = {}
    for r in records:
        groups.setdefault(r["group"], []).append(r)
    for gname, items in groups.items():
        fails = sum(1 for r in items if r["status"] in ("失败", "错误"))
        skips = sum(1 for r in items if r["status"] == "跳过")
        ts = ET.SubElement(suites, "testsuite", {
            "name": gname, "tests": str(len(items)), "failures": str(fails),
            "errors": str(sum(1 for r in items if r["status"] == "错误")),
            "skipped": str(skips),
            "time": "%.3f" % (sum(r["ms"] for r in items) / 1000.0),
        })
        for r in items:
            tc = ET.SubElement(ts, "testcase", {
                "classname": gname, "name": r["name"],
                "time": "%.3f" % (r["ms"] / 1000.0)})
            if r["status"] in ("失败", "错误"):
                el = ET.SubElement(tc, "failure", {"message": r["message"][:400]})
                el.text = r["message"]
            elif r["status"] == "跳过":
                ET.SubElement(tc, "skipped", {"message": r["message"]})
    ET.indent(suites, space="  ")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ET.ElementTree(suites).write(path, encoding="utf-8", xml_declaration=True)


HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>测试报告</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif;background:#f5f6f8;color:#1f2329;font-size:14px;line-height:1.6}
.wrap{max-width:960px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:20px;font-weight:600}
.sub{color:#8a9099;font-size:12px;margin:4px 0 20px}
.kpi{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}
.kpi div{flex:1;min-width:110px;background:#fff;border:1px solid #e6e9ef;border-radius:10px;padding:12px 14px}
.kpi b{display:block;font-size:22px}
.kpi span{color:#8a9099;font-size:12px}
.card{background:#fff;border:1px solid #e6e9ef;border-radius:10px;padding:16px 18px;margin-bottom:14px}
.card h2{font-size:13px;font-weight:600;margin-bottom:10px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid #eef0f4;vertical-align:top}
th{color:#8a9099;font-weight:500;background:#fafbfc}
.p{color:#15803d}.f{color:#b91c1c}.s{color:#a16207}
.bar{height:8px;background:#eef0f4;border-radius:4px;overflow:hidden;margin:6px 0 2px}
.bar i{display:block;height:100%;background:#15803d}
pre{background:#fafbfc;border:1px solid #eef0f4;border-radius:6px;padding:10px;font-size:11.5px;overflow:auto;max-height:220px;white-space:pre-wrap}
.muted{color:#8a9099;font-size:12px}
</style></head><body><div class="wrap">
<h1>测试报告</h1>
<div class="sub">@@time@@ ｜ 耗时 @@elapsed@@ s ｜ 目标 @@base@@</div>
<div class="kpi">
  <div><b>@@total@@</b><span>用例总数</span></div>
  <div><b class="p">@@passed@@</b><span>通过</span></div>
  <div><b class="f">@@failed@@</b><span>失败</span></div>
  <div><b class="s">@@skipped@@</b><span>跳过</span></div>
  <div><b>@@rate@@</b><span>通过率</span></div>
</div>
<div class="bar"><i style="width:@@rate_num@@%"></i></div>
<div class="muted">通过率按「通过 / 已执行」，跳过不计入分母。跳过项均写明原因。</div>
@@groups@@
</div></body></html>
"""


def write_html(records, path, elapsed, base):
    groups = {}
    for r in records:
        groups.setdefault(r["group"], []).append(r)
    passed = sum(1 for r in records if r["status"] == "通过")
    failed = sum(1 for r in records if r["status"] in ("失败", "错误"))
    skipped = sum(1 for r in records if r["status"] == "跳过")
    executed = passed + failed
    rate_num = (passed * 100.0 / executed) if executed else 0.0

    blocks = []
    for gname, items in groups.items():
        gp = sum(1 for r in items if r["status"] == "通过")
        gf = sum(1 for r in items if r["status"] in ("失败", "错误"))
        rows = []
        for r in items:
            cls = {"通过": "p", "失败": "f", "错误": "f", "跳过": "s"}.get(r["status"], "")
            rows.append("<tr><td>%s</td><td class='%s'>%s</td><td>%.1f ms</td><td>%s</td></tr>"
                        % (r["name"], cls, r["status"], r["ms"], r["doc"]))
        blocks.append("<div class='card'><h2>%s ｜ %d 条，通过 %d，失败 %d</h2>"
                      "<table><tr><th>用例</th><th>状态</th><th>耗时</th><th>说明</th></tr>%s</table></div>"
                      % (gname, len(items), gp, gf, "".join(rows)))
        for r in items:
            if r["status"] in ("失败", "错误"):
                blocks.append("<div class='card'><h2>%s · %s 的失败信息</h2><pre>%s</pre></div>"
                              % (gname, r["name"], r["message"].replace("<", "&lt;")))
                break
        for r in items:
            if r["status"] == "跳过":
                blocks.append("<div class='card'><h2>%s 的跳过原因</h2><pre>%s · %s\n%s</pre></div>"
                              % (gname, r["name"], r["status"],
                                 r["message"].replace("<", "&lt;")))
                break

    html = HTML
    for k, v in {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"), "elapsed": "%.1f" % elapsed,
        "base": base, "total": str(len(records)), "passed": str(passed),
        "failed": str(failed), "skipped": str(skipped),
        "rate": "%.1f%%" % rate_num, "rate_num": "%.1f" % rate_num,
        "groups": "\n".join(blocks),
    }.items():
        html = html.replace("@@%s@@" % k, v)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)


def main():
    global BASE
    ap = argparse.ArgumentParser(description="统一测试套件")
    ap.add_argument("--base", default=BASE, help="Java 服务地址")
    ap.add_argument("--html", default=DEFAULT_HTML)
    ap.add_argument("--xml", default=DEFAULT_XML)
    ap.add_argument("--quiet", action="store_true", help="只打汇总")
    ap.add_argument("--offline", action="store_true",
                    help="离线模式：只跑不依赖外部服务的用例；需要 8081 Java 服务的整组标记为跳过")
    args = ap.parse_args()

    BASE = args.base.rstrip("/")

    groups = []
    funcs = load_bloodbullet()
    if funcs:
        cls = make_bloodbullet_group(funcs)
        if cls:
            groups.append(cls)
    else:
        print("[警告] 没找到血弹回归脚本（tests/regression_test.py），游戏回归组未执行")

    if args.offline:
        class 香蕉接口离线(香蕉接口):
            """离线模式：Java 服务不在场时，整组显式跳过并写明原因，而不是报错。"""

            def setUp(self):
                self.skipTest("离线模式：需要 8081 Java 服务（本组 %s 条全部跳过）" % BASE)

        groups.append(香蕉接口离线)
    else:
        groups.append(香蕉接口)

    loader = unittest.TestLoader()
    suite = unittest.TestSuite([loader.loadTestsFromTestCase(c) for c in groups])
    rec = Recorder()
    t0 = time.perf_counter()
    suite.run(rec)
    elapsed = time.perf_counter() - t0

    if not args.quiet:
        print("运行 %d 条用例，目标 %s" % (len(rec.records), BASE))
        cur = None
        for r in rec.records:
            if r["group"] != cur:
                print("\n[%s]" % r["group"])
                cur = r["group"]
            mark = {"通过": "PASS", "失败": "FAIL", "错误": "ERROR", "跳过": "SKIP"}[r["status"]]
            print("  [%-5s] %-34s %7.1f ms  %s"
                  % (mark, r["name"], r["ms"], r["doc"] if r["status"] == "通过" else ""))

    write_html(rec.records, args.html, elapsed, BASE)
    write_xml(rec.records, args.xml, elapsed)

    passed = sum(1 for r in rec.records if r["status"] == "通过")
    failed = sum(1 for r in rec.records if r["status"] in ("失败", "错误"))
    skipped = sum(1 for r in rec.records if r["status"] == "跳过")
    executed = passed + failed
    print("\n汇总：%d 条，通过 %d，失败 %d，跳过 %d，耗时 %.1f s，通过率 %.1f%%"
          % (len(rec.records), passed, failed, skipped, elapsed,
             passed * 100.0 / executed if executed else 0))
    if skipped:
        print("跳过原因：")
        for r in rec.records:
            if r["status"] == "跳过":
                print("  · %s：%s" % (r["name"], r["message"]))
    print("报告：%s" % args.html)
    print("JUnit：%s" % args.xml)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
