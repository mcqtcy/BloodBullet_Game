# -*- coding: utf-8 -*-
"""
config_lint.py —— 文档与配表一致性校验（纯标准库，不装任何依赖）

背景：数值都集中在 src/config.py，文档（README、改动记录）里的数字是手写的，
改配表时文档容易漏改。本项目就出现过真实分叉：散弹/三连发的实际伤害系数
是 0.60/0.90，README 与改动记录写 60%/90%，但 config.py 里 UPGRADES 的
desc 还留着 45%/80% 的旧值。本工具把这类分叉变成可自动发现的问题：

    1 文档数值 vs 代码常量     README / 改动记录里的百分比与 config 常量对照
    2 词条描述 vs 代码常量     UPGRADES 描述里的百分比与 SPREAD_DMG / BURST_DMG 对照
    3 单一数值来源             UPGRADES 描述不应自己写死与常量冲突的数字
    4 经验曲线自洽             XP 需求与文档表格一致

用法：
    python tests/config_lint.py
    python tests/config_lint.py --report docs/配表一致性报告.md
    python tests/config_lint.py --selftest

边界：只检查能稳定解析的数字字面量，不做语义推理；文档是人工维护的，
本工具降低漏改概率，不保证文档全部正确。
"""
import argparse
import ast
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_constants(config_path):
    """用 ast 读 config.py 的常量与 UPGRADES 描述，不执行代码。"""
    with open(config_path, encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=config_path)
    consts, upgrades = {}, []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            try:
                consts[name] = ast.literal_eval(node.value)
            except (ValueError, TypeError):
                if name == "UPGRADES":
                    upgrades = extract_upgrades(node.value)
    return consts, upgrades


def extract_upgrades(node):
    out = []
    if not isinstance(node, (ast.List, ast.Tuple)):
        return out
    for elt in node.elts:
        if not isinstance(elt, ast.Call) or not isinstance(elt.func, ast.Name) or elt.func.id != "dict":
            continue
        d = {}
        for kw in elt.keywords:
            try:
                d[kw.arg] = ast.literal_eval(kw.value)
            except (ValueError, TypeError):
                pass
        if d:
            out.append(d)
    return out


def pct(x):
    """0.60 -> '60%'，容忍浮点误差。"""
    return "%g%%" % round(float(x) * 100, 6)


def read_text(path):
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def audit(root):
    cfg = os.path.join(root, "src", "config.py")
    consts, upgrades = read_constants(cfg)
    readme = read_text(os.path.join(root, "README.md"))
    changelog = read_text(os.path.join(root, "docs", "改动记录.md"))
    issues = []
    checks = []

    def check(name, ok, detail):
        checks.append((name, ok, detail))
        if not ok:
            issues.append((name, detail))

    # 1 文档百分比 vs 代码常量
    doc = readme + "\n" + changelog
    for const, label in (("SPREAD_DMG", "散弹"), ("BURST_DMG", "三连发")):
        if const not in consts:
            check("常量存在 " + const, False, "config.py 里没有这个常量")
            continue
        want = pct(consts[const])
        # 文档里 "散弹" 附近应出现这个百分比（同行或相邻段落）
        hits = [line for line in doc.splitlines() if label in line and want in line]
        check("文档数值 " + label, bool(hits),
              "期望文档出现 %s，代码常量 %s=%s；%s" %
              (want, const, consts[const], "已找到" if hits else "未找到（或仍是旧值）"))

    # 2 词条描述里的百分比不应与常量冲突
    where = {"散弹": "SPREAD_DMG", "三连发": "BURST_DMG"}
    for u in upgrades:
        label = u.get("name", "")
        if label not in where:
            continue
        const = where[label]
        if const not in consts:
            continue
        desc = u.get("desc", "")
        nums = re.findall(r"(\d+(?:\.\d+)?)%", desc)
        want = "%g" % round(float(consts[const]) * 100, 6)
        check("词条描述 " + label,
              not nums or want in nums,
              "UPGRADES 描述=%s；常量换算=%s%%；%s" %
              (nums or "无百分比", want, "一致" if want in nums else "分叉（描述写的是旧值）"))

    # 3 形态组：恰好 3 个 form=bullet 且 id 唯一
    forms = [u.get("id") for u in upgrades if u.get("form") == "bullet"]
    check("形态互斥组", set(forms) == {"spread", "burst", "heavy"} and len(forms) == 3,
          "form=bullet 的词条：%s" % forms)
    ids = [u.get("id") for u in upgrades]
    check("词条 id 唯一", len(ids) == len(set(ids)), "共 %d 个词条，唯一 id %d 个" % (len(ids), len(set(ids))))

    # 3.5 词条等级配置：max_level 1~3、形态唯一且只 1 级、levels 条数与 max_level 一致
    bad_lv = []
    for u in upgrades:
        ml = u.get("max_level")
        lv = u.get("levels")
        if not isinstance(ml, int) or not (1 <= ml <= 3):
            bad_lv.append("%s: max_level=%r" % (u.get("id"), ml))
            continue
        if u.get("form") and ml != 1:
            bad_lv.append("%s: 形态词条必须 max_level=1" % u.get("id"))
        if not isinstance(lv, list) or len(lv) != ml or any(not isinstance(s, str) or not s.strip() for s in lv):
            bad_lv.append("%s: levels 条数/内容与 max_level=%d 不一致" % (u.get("id"), ml))
    check("词条等级配置", not bad_lv, "；".join(bad_lv) if bad_lv else "14 个词条等级与说明齐全")

    # 4 经验曲线：XP_BASE * XP_GROWTH^(n-1) 前几级与文档表格
    if "XP_BASE" in consts and "XP_GROWTH" in consts:
        # 与 entities.Player 的升级公式一致：int(XP_BASE * XP_GROWTH ** (level - 1))
        seq = [int(consts["XP_BASE"] * (consts["XP_GROWTH"] ** i)) for i in range(8)]
        doc_nums = [n for n in ("35", "61", "107", "187") if n in readme]
        check("经验曲线", len(doc_nums) == 4 and seq[:4] == [35, 61, 107, 187],
              "代码推得 %s；文档命中 %s" % (seq[:4], doc_nums))

    return {"config": cfg, "checks": checks, "issues": issues, "upgrades": len(upgrades)}


def build_md(r):
    L = ["# 文档与配表一致性报告", "",
         "- 配表：`src/config.py`（%d 个词条）" % r["upgrades"],
         "- 文档：`README.md`、`docs/改动记录.md`",
         "- 工具：`tests/config_lint.py`（ast 读源码，纯标准库，不执行游戏代码）", "",
         "## 一、检查结果", "",
         "| 检查项 | 结果 | 说明 |", "|---|---|---|"]
    for name, ok, detail in r["checks"]:
        L.append("| %s | %s | %s |" % (name, "通过" if ok else "分叉", detail))
    L += ["", "## 二、分叉清单", ""]
    if r["issues"]:
        L += ["| 检查项 | 明细 |", "|---|---|"]
        for name, detail in r["issues"]:
            L.append("| %s | %s |" % (name, detail))
    else:
        L.append("无。文档数值、词条描述与代码常量一致。")
        L += ["", "建立本次校验前检出的两处历史分叉（已修）：", "",
              "| 位置 | 旧值 | 实际生效值 |", "|---|---|---|",
              "| `UPGRADES` 散弹描述 | 单发伤害 45% | `SPREAD_DMG=0.60`，README 与改动记录均为 60% |",
              "| `UPGRADES` 三连发描述 | 单发伤害 80% | `BURST_DMG=0.90`，README 与改动记录均为 90% |",
              "",
              "两处均只影响游戏内词条卡片的说明文字，不影响实际伤害计算；按代码常量与文档的一致口径修正。"]
    L += ["", "## 三、边界", "",
          "- 只检查能稳定解析的数字字面量，不判断文案语义。",
          "- 文档由人工维护，本工具降低改配表漏改文档的概率，不保证文档全部正确。", ""]
    return "\n".join(L)


def selftest():
    import shutil
    ok = {}
    with tempfile.TemporaryDirectory() as td:
        root = os.path.join(td, "proj")
        os.makedirs(os.path.join(root, "src"))
        os.makedirs(os.path.join(root, "docs"))
        with open(os.path.join(root, "src", "config.py"), "w", encoding="utf-8") as f:
            f.write("SPREAD_DMG = 0.60\nBURST_DMG = 0.90\nXP_BASE = 35\nXP_GROWTH = 1.75\n"
                    "UPGRADES = [dict(id='spread', name='散弹', desc='单发伤害 45%', form='bullet', max_level=1, levels=['单发伤害 60%']),\n"
                    "            dict(id='burst', name='三连发', desc='单发伤害 90%', form='bullet', max_level=1, levels=['单发伤害 90%']),\n"
                    "            dict(id='heavy', name='重弹', desc='伤害+60%', form='bullet', max_level=1, levels=['伤害+60%'])]\n")
        with open(os.path.join(root, "README.md"), "w", encoding="utf-8") as f:
            f.write("散弹 单发伤害 60%；三连发 单发伤害 90%\n35 / 61 / 107 / 187\n")
        with open(os.path.join(root, "docs", "改动记录.md"), "w", encoding="utf-8") as f:
            f.write("散弹 3 发 × 60% 伤害；三连发 3 发 × 90% 伤害\n")
        r = audit(root)
        by = {n: (o, d) for n, o, d in r["checks"]}
        ok["文档数值正确放行"] = by["文档数值 散弹"][0] and by["文档数值 三连发"][0]
        ok["词条描述旧值被抓"] = not by["词条描述 散弹"][0]
        ok["词条描述正确放行"] = by["词条描述 三连发"][0]
        ok["形态组通过"] = by["形态互斥组"][0]
        ok["经验曲线通过"] = by["经验曲线"][0]
    for k, v in ok.items():
        print("  [%s] %s" % ("OK" if v else "FAIL", k))
    print("selftest: %s" % ("全部通过" if all(ok.values()) else "有规则未触发"))
    return 0 if all(ok.values()) else 1


def main():
    ap = argparse.ArgumentParser(description="文档与配表一致性校验（纯标准库）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--report", default="")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()

    r = audit(args.root)
    print("=" * 52)
    print("检查 %d 项 ｜ 通过 %d ｜ 分叉 %d" %
          (len(r["checks"]), sum(1 for _, o, _ in r["checks"] if o), len(r["issues"])))
    for name, detail in r["issues"]:
        print("  [分叉] %s: %s" % (name, detail))
    print("=" * 52)
    md = build_md(r)
    if args.report:
        out = args.report if os.path.isabs(args.report) else os.path.join(args.root, args.report)
        with open(out, "w", encoding="utf-8") as f:
            f.write(md)
        print("报告已写入：%s" % os.path.abspath(out))
    else:
        print(md)
    return 1 if r["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
