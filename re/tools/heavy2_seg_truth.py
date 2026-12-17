#!/usr/bin/env python3
"""heavy2_seg_truth.py —— `0x3c2bc0` 里**叶算术段**的值级真值（T115，`docs/06-verification.md` (6-162)）。

## 做什么

`0x3c2bc0`（`calculate_shot_results`，12 429 B / 2624 指令）整体跑不起来（缺 hashbrown 士兵表、
4 张 `Lazy` 全局表的初值 —— 见预注册 §3 的 L-C），但**段内有一段是纯算术、无调用、无外部写**：
棋盘坐标 → 掩膜像素坐标的那 6 条指令块（`docs/08` §11 登记的三对）。

本脚本把这三对的**真机器码**装进 unicorn，**段内单步执行**，导出参，得到**逐位**真值。
真值落 `fixtures/f3_heavy2_segtruth.tsv`，由 `src/graphwar_shot_calculator.rs::heavy2_seg_tests`
逐行回放比对（`include_str!`，不是我方实现自证）。

## 三段（地址 = ELF vaddr；入参/出参寄存器逐条从指令流读出）

| 段 | 指令范围 | 入参 | 出参 | 备注 |
|---|---|---|---|---|
| `PX_A` | `0x3c37ee..0x3c3863` | `xmm0` = (x,y) 打包、`[rsp+0x70]` = 同 | `eax`=col, `ecx`=row | 第一对（+500 / +300） |
| `PX_B` | `0x3c39b6..0x3c3a29` | `[rsi+rax]`=x、`[rsi+rax+8]`=y | `edi`=col, `r8d`=row | 第二对；`rax` 置 0 |
| `PX_C` | `0x3c4eab..0x3c4f1e` | `xmm0`=x、`[r9+8]`=y | `edi`=col, `r10d`=row | 第三对 |

## 正/负对照（`--controls`）

* **正**：`(0,0) -> (500,300)`（`addsd 500.0` / `addsd 300.0` 的直接后果）；
  三段在**同一输入**上必须给出**同一结果**（`docs/08` §11 说这是同一套换算抄了三遍）。
* **负**：把 `(x,y)` 换成 `(25,15)` 必须**出界**（1000/600，正好撞 `cmp 0x3e7`/`cmp 0x257`）；
  把运算顺序换成 `20*x+500`（单次舍入）在某些输入上必须与真值**不同**
  —— 这条是"为什么不能写成 `20.0*x`"的实测依据。

用法：
    .reference/venv/bin/python tools/heavy2_seg_truth.py            # 写夹具
    .reference/venv/bin/python tools/heavy2_seg_truth.py --check    # 只比对已入库夹具
    .reference/venv/bin/python tools/heavy2_seg_truth.py --controls # 正/负对照
"""

import argparse
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(MAIN)
OUT = os.path.join(MAIN, "fixtures", "f3_heavy2_segtruth.tsv")
CACHE = os.path.join(REPO_ROOT, ".agent-work", "t115", "segtruth_cache.tsv")
sys.path.insert(0, HERE)

SEGS = {
    # name: (start, end_exclusive, out_regs)
    "PX_A": (0x3C37EE, 0x3C3863, ("eax", "ecx")),
    "PX_B": (0x3C39B6, 0x3C3A29, ("edi", "r8d")),
    "PX_C": (0x3C4EAB, 0x3C4F1E, ("edi", "r10d")),
}

# 输入集（预注册 §3 要求：±0 / ±inf / NaN / 次正规 / 1 ulp 邻域 / 大数）
def f2b(v):
    return struct.unpack("<Q", struct.pack("<d", v))[0]


def b2f(b):
    return struct.unpack("<d", struct.pack("<Q", b))[0]


def ulp(v, k=1):
    b = f2b(v)
    return b2f(b + k if v >= 0 else b - k)


CASES = []
for x in (0.0, -0.0, 1.0, -1.0, 24.95, -24.95, 25.0, 15.0, 0.5, 3.14159265358979):
    for y in (0.0, -0.0, 1.0, -1.0, 14.95, -14.95, 15.0, 25.0):
        CASES.append((x, y))
CASES += [
    (float("inf"), 0.0), (float("-inf"), 0.0), (0.0, float("inf")), (0.0, float("-inf")),
    (float("nan"), 0.0), (0.0, float("nan")), (float("nan"), float("nan")),
    (5e-324, 0.0), (-5e-324, 0.0), (1e300, 0.0), (-1e300, 0.0), (0.0, 1e300),
    (ulp(24.95, 1), 0.0), (ulp(24.95, -1), 0.0),
    (ulp(14.95, 1), 0.0), (ulp(14.95, -1), 0.0),
    (12.3456789, -6.7890123), (-17.5, 9.25), (0.1, 0.2), (1e-8, -1e-8),
]

UNICORN_REGS = {
    "eax": "UC_X86_REG_RAX", "ecx": "UC_X86_REG_RCX",
    "edi": "UC_X86_REG_RDI", "r8d": "UC_X86_REG_R8",
    "r10d": "UC_X86_REG_R10",
}


def emu_segments(cases=None):
    """跑三段真机器码。返回 {seg: [(xb, yb, col, row)]}。"""
    import crossarch_emu as ce
    import unicorn.x86_const as xc

    x86 = ce.X86()
    g = x86.g
    sp = g.alloc(0x400)
    buf = g.alloc(0x40)

    def reg(name):
        return getattr(xc, UNICORN_REGS[name])

    def one(seg, xb, yb):
        start, end, outs = SEGS[seg]
        uc = g.uc
        g.wr(buf, struct.pack("<QQ", xb, yb))
        g.wr(sp + 0x70, struct.pack("<QQ", xb, yb))
        uc.reg_write(xc.UC_X86_REG_RSP, sp)
        uc.reg_write(xc.UC_X86_REG_XMM0, xb | (yb << 64))
        uc.reg_write(xc.UC_X86_REG_RSI, buf)
        uc.reg_write(xc.UC_X86_REG_RAX, 0)
        uc.reg_write(xc.UC_X86_REG_R9, buf)
        uc.emu_start(start, end, 0, 2000)
        return tuple(uc.reg_read(reg(o)) & 0xFFFFFFFF for o in outs)

    out = {}
    for seg in SEGS:
        rows = []
        for x, y in (cases or CASES):
            xb, yb = f2b(x), f2b(y)
            col, row = one(seg, xb, yb)
            rows.append((xb, yb, col, row))
        out[seg] = rows
    return out


def controls(data):
    """正/负对照：全部必须通过，否则真值不可信。"""
    bad = 0
    z = f2b(0.0)

    def val(seg, x, y):
        for xb, yb, col, row in data[seg]:
            if xb == f2b(x) and yb == f2b(y):
                return (col, row)
        return None

    # 正 1：(0,0) -> (500,300)
    for seg in SEGS:
        got = val(seg, 0.0, 0.0)
        ok = got == (500, 300)
        print(("ok  " if ok else "FAIL") + f" 正1 {seg} (0,0) -> {got}  期望 (500,300)")
        bad += 0 if ok else 1
    # 正 2：三段同输入同输出
    for i in range(len(CASES)):
        a = tuple(data["PX_A"][i])
        b = tuple(data["PX_B"][i])
        c = tuple(data["PX_C"][i])
        if not (a == b == c):
            print(f"FAIL 正2 第 {i} 例三段不一致 A={a} B={b} C={c}")
            bad += 1
    print(f"ok   正2 三段 {len(CASES)} 例逐例一致（同一套换算抄了三遍）" if bad == 0 else "")
    # 负 1：(25,15) 出界
    got = val("PX_A", 25.0, 15.0)
    ok = got == (1000, 600)
    print(("ok  " if ok else "FAIL") + f" 负1 PX_A (25,15) -> {got}  期望 (1000,600)（撞 0x3e7/0x257 上界）")
    bad += 0 if ok else 1
    # 负 2：`20*x+500` 与 `1000*x/50+500` 必须**能**不同（否则"运算顺序"这条担心是空的）
    diff = []
    for xb, yb, col, row in data["PX_A"]:
        x = b2f(xb)
        alt = 20.0 * x + 500.0
        if alt != alt:
            continue
        try:
            alt_i = int(alt) if abs(alt) < 2**31 else (2**31 - 1 if alt > 0 else -2**31)
        except (OverflowError, ValueError):
            continue
        if abs(alt) < 2**31 and alt_i != col:
            diff.append((xb, col, alt_i))
    print((f"ok   负2 `20*x+500` 与真值有 {len(diff)} 例不同" if diff
           else "FAIL 负2 两式在所有用例上都相同 —— 负对照失效") + "")
    bad += 0 if diff else 1
    for xb, got, alt in diff[:3]:
        print(f"       x={b2f(xb)!r}: 真值 {got} vs 20x+500 -> {alt}")
    return bad


HEADER = """# f3_heavy2_segtruth.tsv —— T115 段级值级真值（**不要手改**，重跑 tools/heavy2_seg_truth.py）
# 真值来源：Linux x86-64 libgraphwarrust.so 的**真机器码**，在 unicorn 下**段内单步执行**
# 执行体 = tools/crossarch_emu.py::X86（与 docs/06 的 88 条「逐位」结论同一个执行体）
# seg   = PX_A(0x3c37ee..0x3c3863) / PX_B(0x3c39b6..0x3c3a29) / PX_C(0x3c4eab..0x3c4f1e)
# x_bits/y_bits = f64 位模式（hex）；col/row = 出参寄存器值（十进制，已取低 32 位）
# 回放方：src/graphwar_shot_calculator.rs::heavy2_seg_tests（include_str! 逐行比对）
seg\tcase\tx_bits\ty_bits\tcol\trow
"""


def render(data):
    lines = [HEADER]
    for seg, rows in data.items():
        for i, (xb, yb, col, row) in enumerate(rows):
            lines.append(f"{seg}\t{i}\t{xb:016x}\t{yb:016x}\t{col}\t{row}\n")
    return "".join(lines)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--controls", action="store_true")
    args = ap.parse_args(argv)
    data = emu_segments()
    if args.controls:
        bad = controls(data)
        print("正/负对照:", "OK" if bad == 0 else f"{bad} 条不过")
        return 1 if bad else 0
    text = render(data)
    if args.check:
        cur = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
        if cur == text:
            n = sum(1 for l in text.splitlines() if l and not l.startswith("#")) - 1
            print(f"J4 夹具一致：{OUT}（{n} 行）")
            return 0
        print(f"J4 夹具**不一致**：{OUT}\n  重新生成：$PY tools/heavy2_seg_truth.py")
        return 1
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(text)
    n = sum(len(v) for v in data.values())
    print(f"写出 {OUT}：{n} 行（{len(SEGS)} 段 × {len(CASES)} 例）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
