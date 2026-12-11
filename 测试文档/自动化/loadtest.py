# -*- coding: utf-8 -*-
"""性能压测：并发请求一个 HTTP 接口，统计 QPS 与延迟分位。

用法：
    python loadtest.py --url http://127.0.0.1:8000/health --requests 500 --concurrency 10
    python loadtest.py --url http://127.0.0.1:8000/predict --file test_001.png \\
                       --requests 200 --concurrency 8 --keepalive
    python loadtest.py --url http://127.0.0.1:8000/predict --file test_001.png \\
                       --requests 100 --concurrency 5 --compare

输出：成功数、错误数、错误率、QPS、延迟 min/P50/P90/P95/P99/max、状态码分布。
--compare 会对同一目标跑「每次新建连接」和「连接复用」两轮，给出对比。

指标口径：
  QPS    = 成功请求数 / 实际耗时（墙钟），含排队等待
  延迟   = 单个请求从发出到读完响应体的毫秒数，客户端视角
  分位   = 线性插值取第 p 百分位，不四舍五入成整数

只用标准库（http.client + threading），未引入 locust / JMeter。
不带 keepalive 时每个请求都新建 TCP 连接，测的是「含建连」的端到端；
带 keepalive 时线程内复用连接，更接近真实长连接客户端。
"""
import argparse
import http.client
import json
import mimetypes
import os
import statistics
import sys
import threading
import time
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8")


def build_multipart(field, filename, content, ctype):
    boundary = "----loadtest7d3f9a1b"
    head = (
        "--%s\r\n"
        'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
        "Content-Type: %s\r\n\r\n" % (boundary, field, filename, ctype)
    ).encode("utf-8")
    tail = ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    body = head + content + tail
    return body, "multipart/form-data; boundary=%s" % boundary


def percentile(values, p):
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    pos = (len(values) - 1) * p / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


class Target:
    """被测目标：固定 URL，可选 JSON 请求体或一个文件做 multipart 上传。"""

    def __init__(self, url, method="GET", field="file", filename="", payload=b"",
                 ctype=None, data=""):
        u = urlparse(url)
        self.scheme = u.scheme or "http"
        self.host = u.hostname
        self.port = u.port or (443 if self.scheme == "https" else 80)
        self.path = u.path or "/"
        self.method = method
        self.body = None
        self.headers = {}
        if payload:
            fname = filename or "upload.bin"
            ctype = ctype or (mimetypes.guess_type(fname)[0] or "application/octet-stream")
            body, ctype_h = build_multipart(field, fname, payload, ctype)
            self.body = body
            self.headers = {"Content-Type": ctype_h,
                            "Content-Length": str(len(body))}
        elif data:
            self.body = data.encode("utf-8")
            self.headers = {"Content-Type": "application/json",
                            "Content-Length": str(len(self.body))}

    def connect(self):
        cls = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=60)

    def request(self, conn):
        conn.request(self.method, self.path, body=self.body, headers=self.headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, raw


def worker(target, count, results, keepalive, start_evt, errors):
    conn = target.connect() if keepalive else None
    start_evt.wait()
    for _ in range(count):
        t0 = time.perf_counter()
        try:
            if keepalive:
                try:
                    status, raw = target.request(conn)
                except (http.client.HTTPException, OSError):
                    conn.close()
                    conn = target.connect()
                    status, raw = target.request(conn)
            else:
                c = target.connect()
                try:
                    status, raw = target.request(c)
                finally:
                    c.close()
            ms = (time.perf_counter() - t0) * 1000
            server_ms = None
            try:
                payload = json.loads(raw.decode("utf-8"))
                if isinstance(payload, dict):
                    server_ms = payload.get("inference_ms")
            except Exception:
                pass
            results.append((ms, status, server_ms))
        except Exception as e:
            errors.append("%s: %s" % (type(e).__name__, e))
    if keepalive and conn:
        conn.close()


def run_round(target, total, concurrency, keepalive, warmup):
    total = max(total, concurrency)
    per = [total // concurrency + (1 if i < total % concurrency else 0)
           for i in range(concurrency)]
    results, errors = [], []
    start_evt = threading.Event()
    threads = [threading.Thread(target=worker,
                               args=(target, n, results, keepalive, start_evt, errors))
               for n in per if n > 0]

    # 预热：先单发几个，避开首次建连与模型懒加载的干扰
    for _ in range(warmup):
        try:
            c = target.connect()
            try:
                target.request(c)
            finally:
                c.close()
        except Exception:
            pass

    t0 = time.perf_counter()
    for t in threads:
        t.start()
    start_evt.set()
    for t in threads:
        t.join()
    wall = time.perf_counter() - t0

    lat = sorted(r[0] for r in results)
    ok = [r for r in results if 200 <= r[1] < 400]
    # 连接异常没有放进 results，必须计入失败，否则「失败 0」是假象
    attempted = total if not errors else len(results) + len(errors)
    codes = {}
    for _, status, _ in results:
        codes[status] = codes.get(status, 0) + 1
    server = sorted(r[2] for r in results if r[2] is not None)
    return {
        "total": max(attempted, len(results) + len(errors)),
        "ok": len(ok), "fail": max(attempted, len(results) + len(errors)) - len(ok),
        "errors": errors, "wall_s": wall,
        "qps": len(ok) / wall if wall else 0,
        "lat": lat, "codes": codes, "server_ms": server,
        "keepalive": keepalive, "concurrency": concurrency,
    }


def show(r, label=""):
    lat = r["lat"]
    print("  %s并发 %-2d ｜ %s" % (label, r["concurrency"],
                                 "连接复用" if r["keepalive"] else "每次新建连接"))
    print("    请求 %d ｜ 成功 %d ｜ 失败 %d ｜ 错误率 %.2f%% ｜ 墙钟 %.2f s"
          % (r["total"], r["ok"], r["fail"],
             r["fail"] * 100.0 / max(1, r["total"]), r["wall_s"]))
    print("    QPS %.1f" % r["qps"])
    if r["errors"]:
        print("    连接异常 %d 次（已计入失败），首个：%s"
              % (len(r["errors"]), r["errors"][0]))
    if lat:
        print("    客户端延迟 ms：min %.1f ｜ P50 %.1f ｜ P90 %.1f ｜ P95 %.1f ｜ P99 %.1f ｜ max %.1f"
              % (lat[0], percentile(lat, 50), percentile(lat, 90),
                 percentile(lat, 95), percentile(lat, 99), lat[-1]))
    if r["server_ms"]:
        s = r["server_ms"]
        print("    服务端自报耗时 ms：P50 %.1f ｜ P95 %.1f"
              % (percentile(s, 50), percentile(s, 95)))
    print("    状态码：%s" % ", ".join("%d×%d" % (k, v) for k, v in sorted(r["codes"].items())))
    if r["errors"]:
        kinds = {}
        for e in r["errors"]:
            kinds[e] = kinds.get(e, 0) + 1
        for e, n in list(kinds.items())[:3]:
            print("    异常 %d 次：%s" % (n, e))


def main():
    ap = argparse.ArgumentParser(description="HTTP 接口压测")
    ap.add_argument("--url", required=True, help="目标地址，如 http://127.0.0.1:8000/health")
    ap.add_argument("--method", default=None, help="默认 GET；带 --file 时默认 POST")
    ap.add_argument("--file", default="", help="上传的文件路径，给了就走 multipart POST")
    ap.add_argument("--field", default="file", help="multipart 字段名，默认 file")
    ap.add_argument("--data", default="", help="JSON 请求体，给了就按 POST 发")
    ap.add_argument("--requests", type=int, default=200, help="总请求数")
    ap.add_argument("--concurrency", type=int, default=8, help="并发线程数")
    ap.add_argument("--warmup", type=int, default=3, help="预热请求数，不计入统计")
    ap.add_argument("--keepalive", action="store_true", help="连接复用")
    ap.add_argument("--compare", action="store_true", help="新建连接与连接复用各跑一轮对比")
    args = ap.parse_args()

    payload, fname = b"", ""
    if args.file:
        if not os.path.isfile(args.file):
            print("文件不存在：%s" % args.file)
            return 2
        with open(args.file, "rb") as f:
            payload = f.read()
        fname = os.path.basename(args.file)
    method = args.method or ("POST" if (payload or args.data) else "GET")
    target = Target(args.url, method, field=args.field,
                    filename=fname, payload=payload, data=args.data)

    print("目标：%s %s" % (method, args.url))
    if payload:
        print("上传：%s（%.1f KB，字段 %s）" % (fname, len(payload) / 1024.0, args.field))
    print("计划：%d 次请求，并发 %d，预热 %d" % (args.requests, args.concurrency, args.warmup))
    print()

    if args.compare:
        print("第一轮：每次新建连接")
        a = run_round(target, args.requests, args.concurrency, False, args.warmup)
        show(a, "[新建] ")
        print()
        print("第二轮：连接复用")
        b = run_round(target, args.requests, args.concurrency, True, args.warmup)
        show(b, "[复用] ")
        if a["qps"] and b["qps"]:
            print()
            print("  复用比新建：QPS %.1f → %.1f（%+.1f%%），P95 %.1f → %.1f ms"
                  % (a["qps"], b["qps"], (b["qps"] / a["qps"] - 1) * 100,
                     percentile(a["lat"], 95), percentile(b["lat"], 95)))
        print("\n结论：同一目标、同一并发下，连接复用省掉的是 TCP 建连与握手的开销，"
              "接口自身的处理时间不变。")
    else:
        r = run_round(target, args.requests, args.concurrency, args.keepalive, args.warmup)
        show(r)
        if r["server_ms"] and r["lat"]:
            gap = percentile(r["lat"], 50) - percentile(r["server_ms"], 50)
            print("\n  客户端 P50 %.1f ms － 服务端自报 P50 %.1f ms ≈ %.1f ms，"
                  "这部分是排队、传输与序列化开销。"
                  % (percentile(r["lat"], 50), percentile(r["server_ms"], 50), gap))
    return 0


if __name__ == "__main__":
    sys.exit(main())
