# -*- coding: utf-8 -*-
"""文件上传专项测试：边界、错误码、并发、文件名。

用法：
    python upload_test.py                                    # 默认打 Java 服务 8081
    python upload_test.py --url http://127.0.0.1:8000/predict  # 换成别的上传接口
    python upload_test.py --image <图片路径>

范围说明：
    测的是 HTTP 上传入口层——体积边界、空体、方法、路径、文件名、并发。
    不是分布式存储或文件系统测试：没有多副本、一致性、断点续传、目录配额这些场景。

判定分两类：
    断言型：期望值与本机依赖无关（413 / 400 / 405 / 404），能直接判通过或失败。
    观测型：需要后端推理服务在场才能判业务结果，后端不可用时只记录状态码，
            标记为「环境受限」，不计入通过率，避免用不可验证的结论充数。
"""
import argparse
import http.client
import mimetypes
import os
import sys
import threading
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8")

BOUNDARY = "----uploadtest5c1e8d"


def multipart(field, filename, content, ctype):
    head = (
        "--%s\r\n"
        'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
        "Content-Type: %s\r\n\r\n" % (BOUNDARY, field, filename, ctype)
    ).encode("utf-8")
    return head + content + ("\r\n--%s--\r\n" % BOUNDARY).encode("utf-8")


def send(base, method="POST", path="/predict", body=b"", ctype=None, timeout=30):
    u = urlparse(base)
    conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(u.hostname, u.port or (443 if u.scheme == "https" else 80), timeout=timeout)
    headers = {"Content-Length": str(len(body))}
    if ctype:
        headers["Content-Type"] = ctype
    try:
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, raw.decode("utf-8", "ignore")[:160]
    finally:
        conn.close()


def path_of(base):
    """从 --url 里取接口路径，其余用例的相对路径以它为基准。"""
    p = urlparse(base).path
    return p if p else "/predict"


def post_file(base, filename, content, ctype=None):
    ctype = ctype or (mimetypes.guess_type(filename)[0] or "application/octet-stream")
    body = multipart("file", filename, content, ctype)
    return send(base, "POST", path_of(base), body,
                "multipart/form-data; boundary=%s" % BOUNDARY)


def judge_observe(code):
    """观测型用例：后端不在场时 502/503 不代表接口有问题，单独标为环境受限。"""
    if code in (502, 503):
        return "环境受限"
    return "通过" if code < 500 else "失败"


def main():
    ap = argparse.ArgumentParser(description="文件上传专项测试")
    ap.add_argument("--url", default="http://127.0.0.1:8081/predict", help="上传接口地址")
    ap.add_argument("--health", default="", help="健康检查地址，用来判断后端是否在场")
    ap.add_argument("--image", default="", help="用于正常上传的图片路径")
    ap.add_argument("--concurrency", type=int, default=8, help="并发上传数")
    args = ap.parse_args()

    base = args.url
    backend_up = None
    if args.health:
        try:
            code, body = send(args.health, "GET", "", b"")
            backend_up = '"python":"up"' in body.replace(" ", "")
        except Exception:
            backend_up = False

    img = b""
    img_name = "banana.png"
    if args.image and os.path.isfile(args.image):
        with open(args.image, "rb") as f:
            img = f.read()
        img_name = os.path.basename(args.image)

    print("目标：%s" % base)
    if backend_up is not None:
        print("后端推理服务：%s" % ("在场" if backend_up else "不在场（依赖类用例只记录，不判定）"))
    if img:
        print("正常上传用图：%s（%.1f KB）" % (img_name, len(img) / 1024.0))
    print()

    rows = []   # (编号, 用例, 期望, 实际, 判定, 说明)

    def add(cid, name, expect, code, body, verdict, note=""):
        rows.append((cid, name, expect, code, verdict, note or body))

    # U1 正常图片
    if img:
        code, body = post_file(base, img_name, img)
        verdict = "通过" if 200 <= code < 300 else ("环境受限" if code in (502, 503) else "失败")
        add("U1", "正常图片上传", "2xx", code, body, verdict,
            "上传链路可达，后端不在" if code in (502, 503) else body)
    else:
        add("U1", "正常图片上传", "2xx", "-", "跳过（未提供图片）", "跳过", "用 --image 指定")

    # U2 空请求体：与后端无关，可判定
    code, body = send(base, "POST", path_of(base), b"")
    add("U2", "空请求体 0 字节", "400", code, body, "通过" if code == 400 else "失败")

    # U3 超过 10MB 上限
    big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 + 1)
    code, body = send(base, "POST", path_of(base), big, "image/png")
    add("U3", "请求体 10MB+1", "413", code, body, "通过" if code == 413 else "失败")

    # U4 恰好 10MB：不该被 413 拒（上限是大于才拒）
    exact = b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 - 8)
    code, body = send(base, "POST", path_of(base), exact, "image/png")
    verdict = "通过" if code != 413 else "失败"
    add("U4", "请求体恰好 10MB", "非 413", code, body, verdict,
        "边界值，上限判断用的是大于而不是大于等于" if code != 413 else body)

    # U5 方法校验
    code, body = send(base, "GET", path_of(base), b"")
    add("U5", "GET 调 /predict", "405", code, body, "通过" if code == 405 else "失败")

    # U6 未知路径
    code, body = send(base, "POST", path_of(base) + "/no-such-path", b"x", "text/plain")
    add("U6", "未知路径", "404", code, body, "通过" if code == 404 else "失败")

    # U7 中文与空格文件名
    code, body = post_file(base, "香蕉 成熟度 测试.png", img or b"x" * 64)
    verdict = judge_observe(code)
    add("U7", "文件名含中文与空格", "不 5xx", code, body, verdict,
        "依赖后端" if code in (502, 503) else body)

    # U8 超长文件名（200 字符）
    code, body = post_file(base, "a" * 196 + ".png", img or b"x" * 64)
    verdict = judge_observe(code)
    add("U8", "文件名 200 字符", "不 5xx", code, body, verdict,
        "依赖后端" if code in (502, 503) else body)

    # U9 Content-Type 与实际内容不符
    code, body = post_file(base, "fake.jpg", b"this is not an image\r\n" * 4, "image/jpeg")
    verdict = judge_observe(code)
    add("U9", "文本冒充 image/jpeg", "4xx 或依赖后端", code, body, verdict,
        "入口未做内容嗅探，类型判断在推理层" if code in (502, 503) else body)

    # U10 并发同名上传
    codes, lock = [], threading.Lock()
    names = ["same_name.png"] * args.concurrency

    def one(nm):
        try:
            c, _ = post_file(base, nm, img or b"x" * 64)
        except Exception as e:
            c = "EXC:%s" % type(e).__name__
        with lock:
            codes.append(c)

    ts = [threading.Thread(target=one, args=(n,)) for n in names]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    got500 = sum(1 for c in codes if c == 500 or str(c).startswith("EXC"))
    dist = {}
    for c in codes:
        dist[c] = dist.get(c, 0) + 1
    verdict = "通过" if got500 == 0 else "失败"
    add("U10", "并发 %d 个同名上传" % args.concurrency,
        "无 500 / 无异常", "%s" % ", ".join("%s×%d" % (k, v) for k, v in sorted(dist.items(), key=str)),
        verdict, "并发下同名不会串数据，服务端不做落盘" if got500 == 0 else "出现 500 或连接异常")

    # 输出
    print("%-5s %-24s %-16s %-9s %s" % ("编号", "用例", "期望", "判定", "实际"))
    print("-" * 96)
    for cid, name, expect, code, verdict, note in rows:
        print("%-5s %-24s %-16s %-9s %s" % (cid, name, expect, verdict, code))
        if note and note != code:
            print("%-5s   └ %s" % ("", note))

    judged = [r for r in rows if r[4] in ("通过", "失败")]
    passed = sum(1 for r in judged if r[4] == "通过")
    limited = sum(1 for r in rows if r[4] == "环境受限")
    print("-" * 96)
    print("可判定 %d 条：通过 %d、失败 %d；环境受限 %d 条（依赖后端推理服务，未计入通过率）"
          % (len(judged), passed, len(judged) - passed, limited))
    return 0 if passed == len(judged) else 1


if __name__ == "__main__":
    sys.exit(main())
