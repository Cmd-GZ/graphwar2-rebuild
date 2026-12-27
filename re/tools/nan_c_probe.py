#!/usr/bin/env python3
"""Compare six archived correction suffixes at three adjacent starting x values.

Run from the project root with .reference/venv/bin/python re/tools/nan_c_probe.py.
Call the Linux 2.0.60 parser, evaluator and offset formatter. The original
coordinates have no recorded radius here. Pass a full PosDef with radius
zero. Reproducing a suffix does not identify which coordinate was used.
"""

import hashlib
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def find_analysis_repo(start):
    """往上找含 `analysis/emu.py` 的仓库根（含 `.reference/analysis-repo` 或旧嵌套目录）。"""
    d = start
    for _ in range(8):
        for cand in (os.path.join(d, ".reference", "analysis-repo"), d):
            if os.path.exists(os.path.join(cand, "analysis", "emu.py")):
                return cand
        nxt = os.path.dirname(d)
        if nxt == d:
            break
        d = nxt
    return start


WS = find_analysis_repo(os.path.dirname(REPO))
os.environ.setdefault("EMU", WS)
os.environ.setdefault("SO", os.path.join(WS, "libgraphwarrust.so"))
sys.path.insert(0, HERE)

import eval_oracle as EO  # noqa: E402  （它会 import 上游 emu/gwemu）

ADDR_PARSE = 0x4ED670
ADDR_EVAL = 0x4EB9D0
ADDR_OFFSET = 0x3C5F70


def fb(hexbits):
    """hex bits（大端写法，与 `f64::to_bits` 的十六进制）→ f64。"""
    return struct.unpack("<d", struct.pack("<Q", int(hexbits, 16)))[0]


def fbits(v):
    return "%016x" % struct.unpack("<Q", struct.pack("<d", v))[0]


def offset_str(Gw, text, x0, y0, flip=0):
    """调真 `calculate_function_offset_str`：返回 `" + 1.197"` / `" + NaN"` 这种后缀串。"""
    g = EO.G(Gw)
    EO.reset_heap(Gw)
    b = text.encode()
    tp = g.alloc(max(len(b), 1))
    g.wr(tp, b)
    pt = g.alloc(24)
    g.wr(pt, struct.pack("<3d", x0, y0, 0.0))
    out = g.alloc(24)
    for off in (0, 8, 16):
        g.wq(out + off, 0)
    # rdi=out(String) rsi=text.ptr rdx=text.len rcx=&PosDef r8=flip
    g.call(ADDR_OFFSET, [out, tp, len(b), pt, flip], [0.0, 0.0, 0.0])
    _cap, ptr, ln = g.rq(out), g.rq(out + 8), g.rq(out + 16)
    if not ptr or not 0 < ln <= _cap <= 10000:
        raise ValueError(("unexpected offset string", _cap, ptr, ln))
    return g.rd(ptr, ln).decode("utf-8")


def eval_at(Gw, tokens, x):
    EO.reset_heap(Gw)
    return EO.call_eval(Gw, tokens, x)


# 每一行 = (标签, 函数原文, 报文 start_x 的 bits, 报文 start_y, 回放印出来的后缀)
# 前 4 条是 `C` 桶（回放与我们不符）；后 2 条是**同一批语料里我们本来就对**的
# The last two large offsets are controls against moving all x values.
CASES = [
    ("1783267628#15", "sin(x+14.29047676041342374)/(x+14.29047676041342374)",
     "c02c94b95eb47287", 2.196978210960218, " + NaN"),
    ("1783267628#24", "sin(x+14.290476760413424)/(x+14.290476760413424)",
     "c02c94b95eb47287", 2.196978210960218, " + 1.197"),
    ("1783267628#28", "sin(x+14.290476760413421)/(x+14.29047676041341)",
     "c02c94b95eb47287", 2.196978210960218, " + 2.054"),
    ("1783268357#0", "sin(x+23.72311439353351)/(x+23.72311439353351)",
     "c037b91e065f7e49", 0.0324569185983119, " - 0.968"),
    ("1793873040#1", "9999999999999999x",
     "c032bac76b1b8d9d", 9.5360443368328, " + 187296053831356512.000"),
    ("1793029143#0", "-9999999999999999999999999x",
     "c002e88db1d82d82", 7.065419066086733, " - 23635515112015936427655168.000"),
]


# Matches in order (wire, one step toward zero, one step away from zero).
EXPECTED_MATCHES = {
    "1783267628#15": (False, True, False),
    "1783267628#24": (False, True, True),
    "1783267628#28": (False, True, False),
    "1783268357#0": (False, True, True),
    "1793873040#1": (True, False, False),
    "1793029143#0": (True, False, False),
}


def main():
    from linux_oracle import SHA256

    with open(EO.ENV_SO, "rb") as src:
        if hashlib.sha256(src.read()).hexdigest() != SHA256:
            raise ValueError("expected the Linux 2.0.60 reference")
    Gw = EO.load_oracle()
    observations = {}
    for label, text, xb, y0, obs in CASES:
        x0 = fb(xb)
        xs = (x0, f64_shift(x0, 1), f64_shift(x0, -1))
        suffixes = tuple(offset_str(Gw, text, x, y0) for x in xs)
        observations[label] = tuple(value == obs for value in suffixes)
        print(label, "replay", repr(obs), "wire/toward/away", suffixes)
        toks = EO.call_parse(Gw, text)
        print("  f(x)", *(eval_at(Gw, toks, x) for x in xs))
    if observations != EXPECTED_MATCHES or len(CASES) != len(observations):
        raise ValueError(("correction suffix matches changed", observations))
    print("6 controls matched. Two suffixes match both neighbors.")
    return 0


def f64_shift(x, k):
    """Move k representable steps toward zero. Negative k moves away."""
    target = 0.0 if k >= 0 else math.copysign(math.inf, x)
    for _ in range(abs(k)):
        x = math.nextafter(x, target)
    return x


if __name__ == "__main__":
    sys.exit(main())
