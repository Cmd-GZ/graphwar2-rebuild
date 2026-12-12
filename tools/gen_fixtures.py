#!/usr/bin/env python3
"""从原版 0x4ed670 / 0x4eb9d0 / 0x3c2530 生成 parse / eval / path 夹具。

.reference/venv/bin/python tools/gen_fixtures.py --check
.reference/venv/bin/python tools/gen_fixtures.py --write
"""

import argparse
import os
import struct
import sys

import eval_oracle as oracle
from unicorn.x86_const import UC_X86_REG_XMM0

HERE = os.path.dirname(os.path.abspath(__file__))
SUB = os.path.dirname(HERE)
sys.path.insert(0, oracle.ENV_EMU)
import graphwar_curve as pc  # noqa: E402  只取 token 编号，真值直接调用原版


def call_eval(g, toks, x, y, dy):
    """gwemu.call_eval 把 XMM0 当无符号 64 位解包，高位置 1 时会抛 struct.error。
    这里按 128 位读回后截低 64 位，语义与'读回 double'等价。"""
    v = g.make_vec(toks)
    idx = g.alloc(8)
    g.wq(idx, 0)
    g.call(0x4EB9D0, [v, idx, None, None], [x, y, dy])
    raw = g.uc.reg_read(UC_X86_REG_XMM0) & ((1 << 128) - 1)
    return struct.unpack('<d', struct.pack('<Q', raw & ((1 << 64) - 1)))[0]

OUT = os.path.join(SUB, "fixtures")


def bits(v: float) -> str:
    return "%016x" % struct.unpack("<Q", struct.pack("<d", v))[0]


def toks_str(tokens) -> str:
    parts = []
    for t in tokens:
        if isinstance(t, int):
            parts.append("%d:%s" % (t, bits(0.0)))
        else:
            parts.append("%d:%s" % (t[0], bits(t[1])))
    return ";".join(parts) if parts else "-"


def output(name, lines, write):
    path = os.path.join(OUT, name)
    data = ("\n".join(lines) + "\n").encode()
    if write:
        with open(path, "wb") as fh:
            fh.write(data)
    else:
        with open(path, "rb") as fh:
            if fh.read() != data:
                raise SystemExit(f"{name} differs from the original ELF")
    print("%s %-12s %4d cases" % ("wrote" if write else "checked", name, len(lines)))


# ---------------------------------------------------------------------------
# 1. 解析器：文本 -> 前缀 token 列表
# ---------------------------------------------------------------------------
PARSE_CASES = [
    "2*x+1", "sin(x)", "x^2", "2^3^2", "-x^2", "sqrt x", "2sin(x)",
    "(x+1)(x-1)", "xy", "log(x)", "ln(x)", "exp(x)", "abs(x)", "tan(x)",
    "PI", "pi", "x/2", ".5x", "1.-x", "y", "y'", "e", "n",
    "sin", "sin^2(x)", "+", "+x", "x+", "-", "--x", "(((x)))",
    "2.5e", "X", "SIN(X)", "3.", "0", "1+2+3",
]


def gen_parse(Gw, write):
    lines = []
    for text in PARSE_CASES:
        oracle.reset_heap(Gw)
        toks = [(t, v if t == 17 else 0.0) for t, v in oracle.call_parse(Gw, text)]
        lines.append("%s\t%d\t%s" % (text, len(toks), toks_str(toks)))
    output("parse.tsv", lines, write)


# ---------------------------------------------------------------------------
# 2. 求值：token 列表 -> f64（真二进制）
# ---------------------------------------------------------------------------
EVAL_TOKS = {
    "x": [pc.VAR_X],
    "sin": [pc.SIN, pc.VAR_X],
    "x^2": [pc.POW, pc.VAR_X, (pc.CONST, 2.0)],
    "sqrt": [pc.SQRT, pc.VAR_X],
    "log": [pc.LOG, pc.VAR_X],
    "ln": [pc.LN, pc.VAR_X],
    "exp": [pc.EXP, pc.VAR_X],
    "neg": [pc.UNARY_MINUS, pc.VAR_X],
    "div": [pc.DIVIDE, (pc.CONST, 1.0), pc.VAR_X],
    "tan": [pc.TAN, pc.VAR_X],
    "y": [pc.VAR_Y],
    "dy": [pc.VAR_DY],
    "short": [pc.ADD],
    "empty": [],
}

EVAL_POINTS = [(0.0, 0.0, 0.0), (0.5, 1.0, 2.0), (-2.0, 3.0, 0.0),
               (1e-9, 0.0, 0.0), (25.0, -15.0, 0.0)]


def gen_eval(g, write):
    lines = []
    for name, toks in EVAL_TOKS.items():
        for (x, y, dy) in EVAL_POINTS:
            r = call_eval(g, toks, x, y, dy)
            lines.append("%s\t%s\t%s\t%s\t%s\t%s"
                         % (name, toks_str(toks), bits(x), bits(y), bits(dy), bits(r)))
    output("eval.tsv", lines, write)


# ---------------------------------------------------------------------------
# 3. 采点：token 列表 -> 点序列（真二进制）
# ---------------------------------------------------------------------------
PATH_TOKS = {
    "const0": [(pc.CONST, 0.0)],
    "const3": [(pc.CONST, 3.0)],
    "x": [pc.VAR_X],
    "negx": [(pc.UNARY_MINUS, 0), pc.VAR_X],
    "sin": [pc.SIN, pc.VAR_X],
    "x^2": [pc.POW, pc.VAR_X, (pc.CONST, 2.0)],
    "sqrt": [pc.SQRT, pc.VAR_X],
    "log": [pc.LOG, pc.VAR_X],
    "ln": [pc.LN, pc.VAR_X],
    "exp": [pc.EXP, pc.VAR_X],
    "abs": [pc.ABS, pc.VAR_X],
    "div2": [pc.DIVIDE, pc.VAR_X, (pc.CONST, 2.0)],
    "divx": [pc.DIVIDE, (pc.CONST, 1.0), pc.VAR_X],
    "tan": [pc.TAN, pc.VAR_X],
}

PATH_PARAMS = [((0.0, 0.0), 0.25), ((-3.0, 1.0), 0.1), ((4.0, -2.0), 0.5),
               ((10.0, 5.0), 0.25)]


def gen_path(g, write):
    lines = []
    for name, toks in PATH_TOKS.items():
        for (x0, y0), step in PATH_PARAMS:
            for flip in (0, 1):
                for ode in (0, 1):
                    pts = g.call_path(toks, x0, y0, step, flip, ode)
                    encoded = ";".join("%s,%s" % (bits(px), bits(py)) for px, py in pts)
                    lines.append("%s\t%d\t%d\t%s\t%s\t%s\t%s\t%d\t%s"
                                 % (name, flip, ode, bits(x0), bits(y0), bits(step),
                                    toks_str(toks), len(pts), encoded if encoded else "-"))
    output("path.tsv", lines, write)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    # Legacy invocation with no arguments also regenerates all three files.
    args.write = not args.check
    Gw = oracle.load_oracle()
    gen_parse(Gw, args.write)
    oracle.reset_heap(Gw)
    g = oracle.G(Gw)
    gen_eval(g, args.write)
    gen_path(g, args.write)


if __name__ == "__main__":
    main()
