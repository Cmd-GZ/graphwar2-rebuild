#!/usr/bin/env python3
"""simplify_truth.py —— `0x4ebbe0`（`math_function::MathFunction::simplify_recursive`）的
**值级真值**发生器（T125）。

真值 = **真 Linux x86-64 机器码**在 unicorn 下直跑（`tools/crossarch_emu.py::X86` →
`.reference/analysis-repo/analysis/gwemu.py` + 真 glibc libm）——与 `docs/06` 那 88 条
「逐位」结论、以及 §156（T108）的 S1/S2/S3 是**同一个执行体**。
不是"照伪代码重写一遍"，也不是 `cargo test` 自证。

预注册判据/输入集/预测/对照一律照 [`fixtures/simplify_truth_plan.txt`](../fixtures/simplify_truth_plan.txt)
（该文件**先于本脚本**单独 commit：`90b35b1`）。**跑完 §1–§5 一字未改**；
跑出来的新东西只写在该文件 §7 追加区 + `docs/06-verification.md` (6-169)。

## 用法

    .reference/venv/bin/python tools/simplify_truth.py --write     # 写 fixtures/simplify_truth.tsv
    .reference/venv/bin/python tools/simplify_truth.py --control   # 只跑 P1/P2/N1–N4
    .reference/venv/bin/python tools/simplify_truth.py             # 只打印统计（不写文件）

## 仪器口径（预注册 §1.4）

* `analysis/emu.py::_do_import` 把 import `pow` 映射到 **python `a ** b`**，与真 glibc
  `pow` 在 `pow(-0.0, 负数)` 上不一致（python 兜 `+inf`，libm 给 `-inf`）⇒ 本脚本换成
  真 libm `pow`（ctypes）。其余 libm 由 `crossarch_emu.X86` 用真 glibc 那份。
* `sqrt` 是**硬件 `sqrtsd`**（`0x4ebf5d`），不走 import ⇒ 负数的负 NaN 天然可信。
* ABI（预注册 §1.3）：`rdi`=sret `&mut Vec<Token>`、`rsi`=`&Vec<Token>`(cap@0/ptr@8/len@16)、
  `rdx`=`&mut usize`。`Token` = `{tag:u64@+0, value:f64@+8}`（16 B）。
"""

import argparse
import ctypes
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(ROOT)
sys.path.insert(0, HERE)

import crossarch_emu as ce  # noqa: E402

OUT_TSV = os.path.join(ROOT, "fixtures", "simplify_truth.tsv")
ADDR = 0x4EBBE0          # MathFunction::simplify_recursive（FDE 0x4ebbe0..0x4ec154 = 1396 B）
ADDR_PARSE = 0x4ED670    # 真解析器（`MathFunction::new` 的 parse 侧）
ADDR_EVALTOK = 0x4EB920  # evaluate_token（被 simplify 的二元折叠调用）

# tag 编号 = src/lib.rs 的 Function
VAR_X, VAR_Y, VAR_DY = 0, 1, 2
ADD, SUB, NEG, MUL, DIV, POW = 3, 4, 5, 6, 7, 8
SQRT, LOG, LN, EXP, ABS, SIN, COS, TAN = 9, 10, 11, 12, 13, 14, 15, 16
CONST, LB, RB = 17, 18, 19

TAGNAME = {0: "VAR_X", 1: "VAR_Y", 2: "VAR_DY", 3: "ADD", 4: "SUB", 5: "NEG", 6: "MUL",
           7: "DIV", 8: "POW", 9: "SQRT", 10: "LOG", 11: "LN", 12: "EXP", 13: "ABS",
           14: "SIN", 15: "COS", 16: "TAN", 17: "CONST", 18: "LB", 19: "RB"}

NAN = float("nan")
INF = float("inf")


def bits_of(v):
    return struct.unpack("<Q", struct.pack("<d", v))[0]


def C(v):
    return (CONST, v)


# --------------------------------------------------------------------------- 仪器
class Oracle:
    def __init__(self):
        from eval_oracle import linux_math_symbol
        lib = ctypes.CDLL("libm.so.6", use_errno=True)
        versioned = ce.libm().copy()
        for name in ("sin", "cos", "tan", "exp", "log", "log10", "sqrt"):
            versioned[name] = linux_math_symbol(lib, name)
        self.x = ce.X86(libm_impl=versioned)
        self.g = self.x.g
        self._libm = {"pow": linux_math_symbol(lib, "pow", 2)}
        self.pow_used = 0
        # ⚠ 预注册 §1.4：把 import `pow` 换成真 libm（MATH 分支只传 xmm0，xmm1 自己读）
        g = self.g

        def real_pow(a):
            self.pow_used += 1
            return self._libm["pow"](a, g.xmm_get(1))

        self.x._emu.MATH["pow"] = real_pow

    # --- 入口 1：真 simplify_recursive -------------------------------------
    def simplify(self, toks, idx_in=0, addr=ADDR):
        """toks = [(tag, value)]；返回 (idx_out, [(tag, value)], libm_calls)."""
        g = self.g
        self.x.libm_calls = []
        self.pow_used = 0
        v = g.make_vec(toks)
        idx = g.alloc(8)
        g.wq(idx, idx_in)
        out = g.alloc(24)
        g.wq(out, 0)
        g.wq(out + 8, 0)
        g.wq(out + 16, 0)
        g.call(addr, [out, v, idx])
        ptr, ln = g.rq(out + 8), g.rq(out + 16)
        res = []
        for i in range(ln):
            tag = struct.unpack("<Q", g.rd(ptr + i * 16, 8))[0]
            val = struct.unpack("<d", g.rd(ptr + i * 16 + 8, 8))[0]
            res.append((tag, val))
        libm = sorted(set(self.x.libm_calls)) + (["pow"] * self.pow_used if self.pow_used else [])
        return g.rq(idx), res, libm

    # --- 入口 2：真解析器（P2 对照 / J 家族）-------------------------------
    def parse(self, text):
        return self.x.parse(text)


# --------------------------------------------------------------------------- 输入集
# 与 fixtures/simplify_truth_plan.txt §2 **逐条对应**（id 一致，跑完不许增删）。
CASES = []


def case(cid, family, note, toks, idx_in=0):
    CASES.append(dict(id=cid, family=family, note=note, toks=list(toks), idx_in=idx_in))


# A 家族 —— 空 / 单 token / 尾随（10）
case("A01", "A", "空 token 流", [])
case("A02", "A", "单 VAR_X", [(VAR_X, 0.0)])
case("A03", "A", "单 VAR_Y", [(VAR_Y, 0.0)])
case("A04", "A", "单 VAR_DY", [(VAR_DY, 0.0)])
case("A05", "A", "单 CONST(5)", [C(5.0)])
case("A06", "A", "单 CONST(-0.0)（位型 8000…）", [C(-0.0)])
case("A07", "A", "单 LEFT_BRACKET", [(LB, 0.0)])
case("A08", "A", "单 RIGHT_BRACKET", [(RB, 0.0)])
case("A09", "A", "只有一个 ADD、无操作数", [(ADD, 0.0)])
case("A10", "A", "尾随两个 token：只吃一个表达式", [(VAR_X, 0.0), (VAR_Y, 0.0), C(1.0)])

# B 家族 —— 纯常量二元算子（10）
case("B01", "B", "ADD(2,3)", [(ADD, 0.0), C(2.0), C(3.0)])
case("B02", "B", "SUB(2,3)", [(SUB, 0.0), C(2.0), C(3.0)])
case("B03", "B", "MUL(2,3)  ← T79 P1-a", [(MUL, 0.0), C(2.0), C(3.0)])
case("B04", "B", "DIV(6,3)", [(DIV, 0.0), C(6.0), C(3.0)])
case("B05", "B", "POW(2,10) ← T79 P1-b", [(POW, 0.0), C(2.0), C(10.0)])
case("B06", "B", "ADD(-0.0,+0.0)：addsd 的 -0+0=+0", [(ADD, 0.0), C(-0.0), C(0.0)])
case("B07", "B", "SUB(-0.0,-0.0)", [(SUB, 0.0), C(-0.0), C(-0.0)])
case("B08", "B", "MUL(-1,0) ⇒ -0.0", [(MUL, 0.0), C(-1.0), C(0.0)])
case("B09", "B", "DIV(1,3)", [(DIV, 0.0), C(1.0), C(3.0)])
case("B10", "B", "ADD(1e308,1e308) ⇒ 溢出 +inf", [(ADD, 0.0), C(1e308), C(1e308)])

# C 家族 —— 一元算子纯常量（12，9 个一元 tag 全覆盖）
case("C01", "C", "NEG(3)", [(NEG, 0.0), C(3.0)])
case("C02", "C", "NEG(-0.0) ⇒ +0.0", [(NEG, 0.0), C(-0.0)])
case("C03", "C", "SQRT(2)", [(SQRT, 0.0), C(2.0)])
case("C04", "C", "SQRT(-1) ⇒ sqrtsd 负 NaN", [(SQRT, 0.0), C(-1.0)])
case("C05", "C", "LOG(1000) = log10(1000)", [(LOG, 0.0), C(1000.0)])
case("C06", "C", "LN(e)", [(LN, 0.0), C(2.718281828459045)])
case("C07", "C", "EXP(1)", [(EXP, 0.0), C(1.0)])
case("C08", "C", "ABS(-3.5)", [(ABS, 0.0), C(-3.5)])
case("C09", "C", "SIN(2) ← T79 P1-c", [(SIN, 0.0), C(2.0)])
case("C10", "C", "COS(2)", [(COS, 0.0), C(2.0)])
case("C11", "C", "TAN(1)", [(TAN, 0.0), C(1.0)])
case("C12", "C", "ABS(-inf)", [(ABS, 0.0), C(-INF)])

# D 家族 —— 嵌套常量（12）
case("D01", "D", "1+2*3 ← T79 P1-d、手册那句 2*3+1",
     [(ADD, 0.0), C(1.0), (MUL, 0.0), C(2.0), C(3.0)])
case("D02", "D", "(1+2)*sin(3)", [(MUL, 0.0), (ADD, 0.0), C(1.0), C(2.0), (SIN, 0.0), C(3.0)])
case("D03", "D", "(1+1)^(2*2)", [(POW, 0.0), (ADD, 0.0), C(1.0), C(1.0), (MUL, 0.0), C(2.0), C(2.0)])
case("D04", "D", "---5", [(NEG, 0.0), (NEG, 0.0), (NEG, 0.0), C(5.0)])
case("D05", "D", "sin(0+0)", [(SIN, 0.0), (ADD, 0.0), C(0.0), C(0.0)])
case("D06", "D", "(1+2)+(3+4)", [(ADD, 0.0), (ADD, 0.0), C(1.0), C(2.0), (ADD, 0.0), C(3.0), C(4.0)])
case("D07", "D", "(2*3)/(1+2)", [(DIV, 0.0), (MUL, 0.0), C(2.0), C(3.0), (ADD, 0.0), C(1.0), C(2.0)])
case("D08", "D", "exp(ln 7)", [(EXP, 0.0), (LN, 0.0), C(7.0)])
case("D09", "D", "sqrt(3^2)", [(SQRT, 0.0), (POW, 0.0), C(3.0), C(2.0)])
case("D10", "D", "log(10^2)", [(LOG, 0.0), (POW, 0.0), C(10.0), C(2.0)])
case("D11", "D", "abs(1-1) ⇒ 0", [(ABS, 0.0), (SUB, 0.0), C(1.0), C(1.0)])
case("D12", "D", "tan(1+1)", [(TAN, 0.0), (ADD, 0.0), C(1.0), C(1.0)])

# E 家族 —— 含变量（10）
case("E01", "E", "x+3 ← T79 P1-e（原样）", [(ADD, 0.0), (VAR_X, 0.0), C(3.0)])
case("E02", "E", "2*x ← T79 P1-f（原样）", [(MUL, 0.0), C(2.0), (VAR_X, 0.0)])
case("E03", "E", "sin(x)", [(SIN, 0.0), (VAR_X, 0.0)])
case("E04", "E", "x*y", [(MUL, 0.0), (VAR_X, 0.0), (VAR_Y, 0.0)])
case("E05", "E", "x*2+3", [(ADD, 0.0), (MUL, 0.0), (VAR_X, 0.0), C(2.0), C(3.0)])
case("E06", "E", "2*(x+1)", [(MUL, 0.0), C(2.0), (ADD, 0.0), (VAR_X, 0.0), C(1.0)])
case("E07", "E", "**关键**：x+2*3 ⇒ 外层不折、右子式折成 C(6)",
     [(ADD, 0.0), (VAR_X, 0.0), (MUL, 0.0), C(2.0), C(3.0)])
case("E08", "E", "sin(x+1)", [(SIN, 0.0), (ADD, 0.0), (VAR_X, 0.0), C(1.0)])
case("E09", "E", "dy+1", [(ADD, 0.0), (VAR_DY, 0.0), C(1.0)])
case("E10", "E", "x^2", [(POW, 0.0), (VAR_X, 0.0), C(2.0)])

# F 家族 —— 括号是叶子（6）
case("F01", "F", "(x)", [(LB, 0.0), (VAR_X, 0.0), (RB, 0.0)])
case("F02", "F", "ADD ( 1 ) 2", [(ADD, 0.0), (LB, 0.0), C(1.0), (RB, 0.0), C(2.0)])
case("F03", "F", "MUL ( 2 ) ( 3 )", [(MUL, 0.0), (LB, 0.0), C(2.0), (RB, 0.0), (LB, 0.0), C(3.0), (RB, 0.0)])
case("F04", "F", "ADD ( ( 1 ) )", [(ADD, 0.0), (LB, 0.0), (LB, 0.0), C(1.0), (RB, 0.0), (RB, 0.0)])
case("F05", "F", "ADD 2 ( 3 )", [(ADD, 0.0), C(2.0), (LB, 0.0), C(3.0), (RB, 0.0)])
case("F06", "F", "SIN ( 1 )", [(SIN, 0.0), (LB, 0.0), C(1.0), (RB, 0.0)])

# G 家族 —— POW 的整数/负/分数次幂（10）
case("G01", "G", "2^-1", [(POW, 0.0), C(2.0), C(-1.0)])
case("G02", "G", "2^0.5", [(POW, 0.0), C(2.0), C(0.5)])
case("G03", "G", "(-8)^(1/3) **预测不确定**", [(POW, 0.0), C(-8.0), C(1.0 / 3.0)])
case("G04", "G", "(-2)^2", [(POW, 0.0), C(-2.0), C(2.0)])
case("G05", "G", "(-0.0)^-1 **仪器靶子**（libm 给 -inf、python 给 +inf）", [(POW, 0.0), C(-0.0), C(-1.0)])
case("G06", "G", "0^-1", [(POW, 0.0), C(0.0), C(-1.0)])
case("G07", "G", "(1e200)^2 ⇒ 溢出", [(POW, 0.0), C(1e200), C(2.0)])
case("G08", "G", "(1e-200)^2 **预测不确定**（次正规/0）", [(POW, 0.0), C(1e-200), C(2.0)])
case("G09", "G", "(-1)^0.5", [(POW, 0.0), C(-1.0), C(0.5)])
case("G10", "G", "2^1024 ⇒ 溢出", [(POW, 0.0), C(2.0), C(1024.0)])

# H 家族 —— 边界（15）
case("H01", "H", "NaN+1", [(ADD, 0.0), C(NAN), C(1.0)])
case("H02", "H", "inf*0 ⇒ 负 NaN", [(MUL, 0.0), C(INF), C(0.0)])
case("H03", "H", "0/0 ⇒ 负 NaN", [(DIV, 0.0), C(0.0), C(0.0)])
case("H04", "H", "1/0 ⇒ +inf", [(DIV, 0.0), C(1.0), C(0.0)])
case("H05", "H", "-1/0 ⇒ -inf", [(DIV, 0.0), C(-1.0), C(0.0)])
case("H06", "H", "exp(1000) ⇒ inf", [(EXP, 0.0), C(1000.0)])
case("H07", "H", "exp(-1000) ⇒ +0", [(EXP, 0.0), C(-1000.0)])
case("H08", "H", "ln(0) ⇒ -inf", [(LN, 0.0), C(0.0)])
case("H09", "H", "ln(-1) ⇒ NaN", [(LN, 0.0), C(-1.0)])
case("H10", "H", "log10(0) ⇒ -inf", [(LOG, 0.0), C(0.0)])
case("H11", "H", "inf-inf ⇒ 负 NaN", [(SUB, 0.0), C(INF), C(INF)])
case("H12", "H", "5e-324 + 5e-324 ⇒ 次正规**不许 flush**", [(ADD, 0.0), C(5e-324), C(5e-324)])
case("H13", "H", "1e308*10 ⇒ inf", [(MUL, 0.0), C(1e308), C(10.0)])
case("H14", "H", "sin(1e300)（巨幅参数归约）", [(SIN, 0.0), C(1e300)])
case("H15", "H", "tan(pi/2 的 f64)", [(TAN, 0.0), C(1.5707963267948966)])

# I 家族 —— 不完整流 / 截断（6）
case("I01", "I", "ADD 1（右操作数缺）", [(ADD, 0.0), C(1.0)])
case("I02", "I", "SIN（操作数缺）", [(SIN, 0.0)])
case("I03", "I", "MUL 2（右操作数缺）", [(MUL, 0.0), C(2.0)])
case("I04", "I", "ADD (ADD 1 2) ␀ ⇒ [ADD, C(3)]",
     [(ADD, 0.0), (ADD, 0.0), C(1.0), C(2.0)])
case("I05", "I", "SIN (ADD 1)", [(SIN, 0.0), (ADD, 0.0), C(1.0)])
case("I06", "I", "ADD 1 2 3 ⇒ idx 停 3，尾随 C(3) 不许被吃",
     [(ADD, 0.0), C(1.0), C(2.0), C(3.0)])

# J 家族 —— 真解析器产出（输入不是我手写；§2 表里给的是文本）
J_TEXTS = [
    ("J01", "2*3+1"),
    ("J02", "sin(2)"),
    ("J03", "x+3"),
    ("J04", "2*3"),
    ("J05", "2^10"),
    ("J06", "sqrt(2)"),
    ("J07", "log(1000)"),
    ("J08", "-x^2"),
    ("J09", ""),
    ("J10", "1+2*3-4/5^6"),
]

# K 家族 —— 结构面（3）
case("K01", "K", "非 CONST token 的 value 字段照抄 7.5", [(ADD, 7.5), (VAR_X, 0.0), C(2.0)])
case("K02", "K", "op token 带 7.5 但整条被折掉", [(ADD, 7.5), C(1.0), C(2.0)])
case("K03", "K", "idx_in = 1 生效", [(ADD, 0.0), C(1.0), C(2.0)], 1)

# --------------------------------------------------------------------------- 预注册预测（§2）
# 形状 = tag 序列；值 = None（由真二进制给）或 float（预注册里写死的常量）。
def shape(tags, idx, vals=None):
    return dict(tags=(None if tags is None else list(tags)), idx=idx, vals=vals or {})


PRED = {
    "A01": shape([], 0), "A02": shape([VAR_X], 1), "A03": shape([VAR_Y], 1),
    "A04": shape([VAR_DY], 1), "A05": shape([CONST], 1, {0: 5.0}),
    "A06": shape([CONST], 1, {0: -0.0}), "A07": shape([LB], 1), "A08": shape([RB], 1),
    "A09": shape([ADD], 1), "A10": shape([VAR_X], 1),
    "B01": shape([CONST], 3, {0: 5.0}), "B02": shape([CONST], 3, {0: -1.0}),
    "B03": shape([CONST], 3, {0: 6.0}), "B04": shape([CONST], 3, {0: 2.0}),
    "B05": shape([CONST], 3, {0: 1024.0}), "B06": shape([CONST], 3, {0: 0.0}),
    "B07": shape([CONST], 3, {0: 0.0}), "B08": shape([CONST], 3, {0: -0.0}),
    "B09": shape([CONST], 3), "B10": shape([CONST], 3, {0: INF}),
    "C01": shape([CONST], 2, {0: -3.0}), "C02": shape([CONST], 2, {0: 0.0}),
    "C03": shape([CONST], 2), "C04": shape([CONST], 2), "C05": shape([CONST], 2, {0: 3.0}),
    "C06": shape([CONST], 2), "C07": shape([CONST], 2), "C08": shape([CONST], 2, {0: 3.5}),
    "C09": shape([CONST], 2, {0: 0.9092974268256817}), "C10": shape([CONST], 2),
    "C11": shape([CONST], 2), "C12": shape([CONST], 2, {0: INF}),
    "D01": shape([CONST], 5, {0: 7.0}), "D02": shape([CONST], 6), "D03": shape([CONST], 7, {0: 4.0}),
    "D04": shape([CONST], 4, {0: -5.0}), "D05": shape([CONST], 4, {0: 0.0}),
    "D06": shape([CONST], 7, {0: 10.0}), "D07": shape([CONST], 7, {0: 2.0}),
    "D08": shape([CONST], 3, {0: 7.0}), "D09": shape([CONST], 4, {0: 3.0}),
    "D10": shape([CONST], 4, {0: 2.0}), "D11": shape([CONST], 4, {0: 0.0}),
    "D12": shape([CONST], 4),
    "E01": shape([ADD, VAR_X, CONST], 3, {2: 3.0}),
    "E02": shape([MUL, CONST, VAR_X], 3, {1: 2.0}),
    "E03": shape([SIN, VAR_X], 2), "E04": shape([MUL, VAR_X, VAR_Y], 3),
    "E05": shape([ADD, MUL, VAR_X, CONST, CONST], 5, {3: 2.0, 4: 3.0}),
    "E06": shape([MUL, CONST, ADD, VAR_X, CONST], 5, {1: 2.0, 4: 1.0}),
    "E07": shape([ADD, VAR_X, CONST], 5, {2: 6.0}),
    "E08": shape([SIN, ADD, VAR_X, CONST], 4, {3: 1.0}),
    "E09": shape([ADD, VAR_DY, CONST], 3, {2: 1.0}),
    "E10": shape([POW, VAR_X, CONST], 3, {2: 2.0}),
    "F01": shape([LB], 1), "F02": shape([ADD, LB, CONST], 3, {2: 1.0}),
    "F03": shape([MUL, LB, CONST], 3, {2: 2.0}), "F04": shape([ADD, LB], 2),
    "F05": shape([ADD, CONST, LB, CONST], 5, {1: 2.0, 3: 3.0}),
    "F06": shape([SIN, LB], 2),
    "G01": shape([CONST], 3, {0: 0.5}), "G02": shape([CONST], 3),
    "G03": shape([CONST], 3), "G04": shape([CONST], 3, {0: 4.0}),
    "G05": shape([CONST], 3), "G06": shape([CONST], 3, {0: INF}),
    "G07": shape([CONST], 3, {0: INF}), "G08": shape([CONST], 3),
    "G09": shape([CONST], 3), "G10": shape([CONST], 3, {0: INF}),
    "H01": shape([CONST], 3), "H02": shape([CONST], 3), "H03": shape([CONST], 3),
    "H04": shape([CONST], 3, {0: INF}), "H05": shape([CONST], 3, {0: -INF}),
    "H06": shape([CONST], 2, {0: INF}), "H07": shape([CONST], 2, {0: 0.0}),
    "H08": shape([CONST], 2, {0: -INF}), "H09": shape([CONST], 2),
    "H10": shape([CONST], 2, {0: -INF}), "H11": shape([CONST], 3),
    "H12": shape([CONST], 3), "H13": shape([CONST], 3, {0: INF}),
    "H14": shape([CONST], 2), "H15": shape([CONST], 2),
    "I01": shape([ADD, CONST], 2, {1: 1.0}), "I02": shape([SIN], 1),
    "I03": shape([MUL, CONST], 2, {1: 2.0}), "I04": shape([ADD, CONST], 4, {1: 3.0}),
    "I05": shape([SIN, ADD, CONST], 3, {2: 1.0}),
    "I06": shape([CONST], 3, {0: 3.0}),
    "J01": shape([CONST], None, {0: 7.0}), "J02": shape([CONST], None),
    "J03": shape([ADD, VAR_X, CONST], None), "J04": shape([CONST], None, {0: 6.0}),
    "J05": shape([CONST], None, {0: 1024.0}), "J06": shape([CONST], None),
    "J07": shape([CONST], None, {0: 3.0}),
    # J08 `-x^2`：预注册写的是「原样（形状 = 真解析器的 tag 流）」，而 §125.2 已钉死
    # 真解析器给 `NEG POW VAR_X CONST(2)`（不是 `POW NEG …`）⇒ 这里按「原样」写。
    "J08": shape([NEG, POW, VAR_X, CONST], None),
    "J09": shape([], None), "J10": shape(None, None),   # J10 = 预测「待定」
    "K01": shape([ADD, VAR_X, CONST], 3, {0: 7.5, 2: 2.0}),
    "K02": shape([CONST], 3, {0: 3.0}),
    "K03": shape([CONST], 2, {0: 1.0}),
}
PRED_UNDECIDED = {"G03", "G08", "J10"}   # 预注册 §3 明写「不确定」的三条


# --------------------------------------------------------------------------- 编解码
def enc(toks):
    return ",".join("%d:0x%016x" % (t, bits_of(v)) for (t, v) in toks)


def dec(s):
    out = []
    if not s:
        return out
    for item in s.split(","):
        t, h = item.split(":")
        out.append((int(t), struct.unpack("<d", struct.pack("<Q", int(h, 16)))[0]))
    return out


def tags(toks):
    return [t for (t, _) in toks]


def shape_ok(pred, idx_out, out):
    """按预注册 §1.1 的形状口径判（值只比写死的那些）。"""
    if pred["tags"] is None:
        return None                      # 待定：不算命中/不命中
    if pred["idx"] is not None and pred["idx"] != idx_out:
        return False
    if pred["tags"] != tags(out):
        return False
    for i, v in pred["vals"].items():
        if i >= len(out):
            return False
        if bits_of(out[i][1]) != bits_of(v):
            return False
    return True


# --------------------------------------------------------------------------- 对照
def control_p1(oracle):
    """P1：T79（§125.4c）的 6 条**独立来源**读数必须逐位复现。"""
    rows = [
        ("P1-a", [(MUL, 0.0), C(2.0), C(3.0)], [C(6.0)]),
        ("P1-b", [(POW, 0.0), C(2.0), C(10.0)], [C(1024.0)]),
        ("P1-c", [(SIN, 0.0), C(2.0)], [C(0.9092974268256817)]),
        ("P1-d", [(ADD, 0.0), C(1.0), (MUL, 0.0), C(2.0), C(3.0)], [C(7.0)]),
        ("P1-e", [(ADD, 0.0), (VAR_X, 0.0), C(3.0)], [(ADD, 0.0), (VAR_X, 0.0), C(3.0)]),
        ("P1-f", [(MUL, 0.0), C(2.0), (VAR_X, 0.0)], [(MUL, 0.0), C(2.0), (VAR_X, 0.0)]),
    ]
    out = []
    for cid, toks, want in rows:
        idx, got, _lm = oracle.simplify(toks)
        ok = tags(got) == tags(want) and all(
            bits_of(g[1]) == bits_of(w[1]) for g, w in zip(got, want))
        out.append(dict(id=cid, ok=ok, got=enc(got), want=enc(want)))
    return out


def control_p2(oracle):
    """P2：真解析器产出的输入（第二条独立轴）；形状按预注册 J 表判。"""
    res = []
    for cid, text in J_TEXTS:
        try:
            toks = oracle.parse(text)
        except Exception as e:                     # noqa: BLE001
            res.append(dict(id=cid, ok=False, why="parse BLOCKED %s: %s" % (type(e).__name__, e)))
            continue
        idx, got, _lm = oracle.simplify(toks)
        ok = shape_ok(PRED[cid], idx, got)
        res.append(dict(id=cid, ok=ok, text=text, in_tags=tags(toks),
                        got=enc(got), idx=idx))
    return res


def control_n1(oracle):
    """N1：把 B03 的 C(3) 改 1 ulp，输出必须变（比较器非空）。"""
    three = struct.unpack("<d", struct.pack("<Q", bits_of(3.0) + 1))[0]
    _i0, base, _ = oracle.simplify([(MUL, 0.0), C(2.0), C(3.0)])
    _i1, pert, _ = oracle.simplify([(MUL, 0.0), C(2.0), C(three)])
    return dict(ok=enc(base) != enc(pert), base=enc(base), perturbed=enc(pert),
                pert_bits="0x%016x" % bits_of(pert[0][1]) if pert else "-")


# --- 参考模型（**只用于负对照**，绝不是真值）--------------------------------
def _model_fold(tag, a, b=None, sqrt_impl=None):
    """`evaluate_token` 的 Python 版；b=None ⇒ 一元路径（= 真函数传 b=0.0）。"""
    import math
    if b is None:
        b = 0.0
    if tag == VAR_X or tag == VAR_Y or tag == VAR_DY:
        return 0.0
    if tag == ADD:
        return a + b
    if tag == SUB:
        return a - b
    if tag == NEG:
        return -a
    if tag == MUL:
        return a * b
    if tag == DIV:
        return a / b if b != 0.0 else (math.inf if a > 0 else (-math.inf if a < 0 else math.nan))
    if tag == POW:
        try:
            return math.pow(a, b)
        except ValueError:
            return math.nan
    if tag == SQRT:
        if sqrt_impl is not None:
            return sqrt_impl(a)
        try:
            return math.sqrt(a)
        except ValueError:
            return math.nan
    if tag == LOG:
        try:
            return math.log10(a)
        except ValueError:
            return math.nan
    if tag == LN:
        try:
            return math.log(a)
        except ValueError:
            return math.nan
    if tag == EXP:
        try:
            return math.exp(a)
        except OverflowError:
            return math.inf
    if tag == ABS:
        return abs(a)
    if tag == SIN:
        return math.sin(a)
    if tag == COS:
        return math.cos(a)
    if tag == TAN:
        return math.tan(a)
    raise AssertionError("tag %d" % tag)


UNARY = {NEG, SQRT, LOG, LN, EXP, ABS, SIN, COS, TAN}
LEAF = {VAR_X, VAR_Y, VAR_DY, CONST, LB, RB}


def model_correct(toks, idx, depth_recursion=True, fold_vars=False):
    """**参考模型**（预注册 §6 的语义模型的直译）。只作负对照的基线，不当真值。"""
    out = []
    if idx >= len(toks):
        return idx, out
    tag, val = toks[idx]
    idx += 1
    if tag in UNARY:
        if depth_recursion:
            idx, sub = model_correct(toks, idx, depth_recursion, fold_vars)
        else:
            sub = [toks[idx]] if idx < len(toks) else []
            idx += 1 if idx < len(toks) else 0
        if len(sub) == 1 and sub[0][0] == CONST:
            return idx, [(CONST, _model_fold(tag, sub[0][1]))]
        return idx, [(tag, val)] + sub
    if tag in LEAF:
        return idx, [(tag, val)]
    # 二元
    if depth_recursion:
        idx, left = model_correct(toks, idx, depth_recursion, fold_vars)
        idx, right = model_correct(toks, idx, depth_recursion, fold_vars)
    else:
        left = [toks[idx]] if idx < len(toks) else []
        idx += 1 if idx < len(toks) else 0
        right = [toks[idx]] if idx < len(toks) else []
        idx += 1 if idx < len(toks) else 0
    if fold_vars:
        # W1：把不可折的子树按 x=y=0 求值后折成常数
        def ev(seq, i=0):
            if i >= len(seq):
                return 0.0, i
            t, v = seq[i]
            i += 1
            if t == CONST:
                return v, i
            if t in (VAR_X, VAR_Y, VAR_DY):
                return 0.0, i
            if t in UNARY:
                a, i = ev(seq, i)
                return _model_fold(t, a), i
            a, i = ev(seq, i)
            b, i = ev(seq, i)
            return _model_fold(t, a, b), i
        lv, _ = ev(left)
        rv, _ = ev(right)
        return idx, [(CONST, _model_fold(tag, lv, rv))]
    if (len(left) == 1 and left[0][0] == CONST and len(right) == 1 and right[0][0] == CONST):
        return idx, [(CONST, _model_fold(tag, left[0][1], right[0][1]))]
    return idx, [(tag, val)] + left + right


def control_n2(oracle, rows):
    """N2：三个故意写错的实现必须各自**至少**在指定 case 上红。"""
    def judge(fn):
        bad = []
        for r in rows:
            toks = dec(r["in_"])
            idx_out = int(r["idx_out"])
            want = dec(r["out"])
            try:
                got_idx, got = fn(toks, int(r["idx_in"]))
            except Exception:                       # noqa: BLE001
                bad.append(r["id"])
                continue
            if got_idx != idx_out or tags(got) != tags(want) or any(
                    bits_of(a[1]) != bits_of(b_[1]) for a, b_ in zip(got, want)):
                bad.append(r["id"])
        return bad

    w1 = judge(lambda t, i: model_correct(t, i, True, True))                      # 含变量也折
    w2 = judge(lambda t, i: model_correct(t, i, False, False))                    # 只折一层
    w3 = judge(lambda t, i: _model_sqrt_powf(t, i))                               # sqrt 用 powf
    ident = judge(lambda t, i: (len(t), list(t)))                                  # N3 恒等
    return dict(W1=w1, W2=w2, W3=w3, IDENT=ident)


def _model_sqrt_powf(toks, idx):
    """W3：把 sqrt 换成 `x.powf(0.5)`（**故意写错**：负数的 NaN 位型/语义都不同）。"""
    import math

    def sqrt_powf(a):
        try:
            return math.pow(a, 0.5)
        except ValueError:
            return -math.nan          # powf 路径的 NaN 与 sqrtsd 不同（这里刻意仿一条错的）

    # 复用正确模型，只把 sqrt 换掉：直接内联一份简化版（判据只关心"红不红"）
    def rec(toks, idx):
        out = []
        if idx >= len(toks):
            return idx, out
        tag, val = toks[idx]
        idx += 1
        if tag in UNARY:
            idx, sub = rec(toks, idx)
            if len(sub) == 1 and sub[0][0] == CONST:
                if tag == SQRT:
                    return idx, [(CONST, sqrt_powf(sub[0][1]))]
                return idx, [(CONST, _model_fold(tag, sub[0][1]))]
            return idx, [(tag, val)] + sub
        if tag in LEAF:
            return idx, [(tag, val)]
        idx, left = rec(toks, idx)
        idx, right = rec(toks, idx)
        if len(left) == 1 and left[0][0] == CONST and len(right) == 1 and right[0][0] == CONST:
            return idx, [(CONST, _model_fold(tag, left[0][1], right[0][1]))]
        return idx, [(tag, val)] + left + right

    return rec(toks, idx)


def control_n4():
    """N4：机扫「我方是否已有等价折叠」（预注册 §4 N4）。返回命中行。"""
    import subprocess
    hits = []
    for pat, why in (("simplify", "simplify 相关标识符"),
                     ("fn fold", "名为 fold 的函数"),
                     ("常量折叠", "注释里的常量折叠")):
        p = subprocess.run(["grep", "-rn", "--include=*.rs", pat, os.path.join(REPO_ROOT, "src")],
                           capture_output=True, text=True)
        for ln in p.stdout.splitlines():
            hits.append((pat, why, ln))
    return hits


# --------------------------------------------------------------------------- 主流程
def run_cases(oracle):
    rows, blocked = [], []
    for c in CASES:
        try:
            idx_out, out, libm = oracle.simplify(c["toks"], c["idx_in"])
        except Exception as e:                      # noqa: BLE001
            blocked.append((c["id"], "%s: %s" % (type(e).__name__, e)))
            continue
        rows.append(dict(id=c["id"], family=c["family"], note=c["note"],
                         idx_in=c["idx_in"], in_=enc(c["toks"]),
                         idx_out=idx_out, out=enc(out),
                         pred=shape_ok(PRED[c["id"]], idx_out, out), libm="+".join(libm)))
    return rows, blocked


def run_j(oracle, rows):
    """J 家族：输入来自真解析器；把解析器产出的 token 流也写进同一张表。"""
    by_id = {r["id"]: r for r in rows}
    for cid, text in J_TEXTS:
        try:
            toks = oracle.parse(text)
        except Exception as e:                      # noqa: BLE001
            print("  [J] %s parse BLOCKED: %s" % (cid, e))
            continue
        idx_out, out, libm = oracle.simplify(toks)
        r = dict(id=cid, family="J", note="真解析器产出：%r" % text, idx_in=0,
                 in_=enc(toks), idx_out=idx_out, out=enc(out),
                 pred=shape_ok(PRED[cid], idx_out, out), libm="+".join(libm))
        if cid in by_id:
            rows[rows.index(by_id[cid])] = r
        else:
            rows.append(r)
    return rows


TSV_HEAD = """# fixtures/simplify_truth.tsv —— 由 tools/simplify_truth.py 生成，**不要手改**
# 重算：.reference/venv/bin/python tools/simplify_truth.py --write
# 真值 = 真 Linux x86-64 机器码 `0x4ebbe0`（MathFunction::simplify_recursive，
#        FDE 0x4ebbe0..0x4ec154 = 1396 B）在 unicorn 下直跑（tools/crossarch_emu.py::X86，
#        真 glibc libm @GLIBC_2.2.5，含预注册 §1.4 的 `pow`）
# 预注册：fixtures/simplify_truth_plan.txt（commit 90b35b1，**先于本表**）
# 列：id | 家族 | 说明 | idx_in | in(tag:bits,…) | idx_out | out(tag:bits,…) | 形状与预注册一致 | 摸过的 libm
# bits = f64 的 16 位十六进制（逐位比较用；十进制反推会差 1 ulp，见 docs/06-verification.md (6-156.3)）
# 行数 = %(n)d；二进制 sha256 = %(sha)s
"""


def main():
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="写 fixtures/simplify_truth.tsv")
    mode.add_argument("--check", action="store_true", help="对照入库真值，不改写")
    ap.add_argument("--control", action="store_true", help="只跑 P1/P2/N1–N4")
    args = ap.parse_args()

    so = ce.SO_LINUX
    sha = hashlib.sha256(open(so, "rb").read()).hexdigest()
    print("二进制: %s\nsha256 : %s\n" % (so, sha))
    oracle = Oracle()

    if args.control:
        print("== P1（T79 §125.4c 的 6 条独立读数，逐位复现）==")
        p1 = control_p1(oracle)
        for r in p1:
            print("  %-6s %s  got=%s  want=%s" % (r["id"], "PASS" if r["ok"] else "**FAIL**",
                                                  r["got"], r["want"]))
        print("  P1 = %d/%d" % (sum(1 for r in p1 if r["ok"]), len(p1)))
        print("\n== P2（真解析器产出 → 折叠）==")
        p2 = control_p2(oracle)
        for r in p2:
            if "why" in r:
                print("  %-5s BLOCKED %s" % (r["id"], r["why"]))
            else:
                print("  %-5s %s  text=%-16r in=%s → %s (idx=%d)" % (
                    r["id"], "PASS" if r["ok"] else ("待定" if r["ok"] is None else "**FAIL**"),
                    r["text"], r["in_tags"], r["got"], r["idx"]))
        print("  P2 = %d/%d（待定不计）" % (
            sum(1 for r in p2 if r["ok"]), sum(1 for r in p2 if r["ok"] is not None)))
        print("\n== N1（输入改 1 ulp 必须变）==")
        n1 = control_n1(oracle)
        print("  %s  base=%s  perturbed=%s (%s)" % (
            "PASS" if n1["ok"] else "**FAIL**", n1["base"], n1["perturbed"], n1["pert_bits"]))
        rows, _b = run_cases(oracle)
        print("\n== N2/N3（故意写错的实现必须红）==")
        n2 = control_n2(oracle, rows)
        for k in ("W1", "W2", "W3", "IDENT"):
            print("  %-5s 红 %d 条：%s" % (k, len(n2[k]), ",".join(n2[k][:14]) + ("…" if len(n2[k]) > 14 else "")))
        print("\n== N4（机扫我方是否已有等价折叠）==")
        hits = control_n4()
        # 落码之后本文件自己也会被扫到（`simplify_recursive`/`evaluate_token` 就在里面），
        # 所以按文件拆两半报：**只有「本轮之外」那半才能回答"我方是不是早就有一份"**。
        mine = [h for h in hits if os.path.join(REPO_ROOT, "src", "math_function.rs") in h[2]]
        other = [h for h in hits if h not in mine]
        print("  总命中 %d 行 = 本轮落码的 src/math_function.rs %d 行 + **本轮之外 %d 行**"
              % (len(hits), len(mine), len(other)))
        print("  ⇒ 回答「我方早就有没有一份」只看**本轮之外**那 %d 行：" % len(other))
        for p, why, ln in other[:20]:
            print("    [%s] %s" % (why, ln[:150]))
        if mine:
            print("  （本轮新增 %d 行略 —— 那是 T125 自己的实现，不算「已有的等价实现」）" % len(mine))
        return

    rows, blocked = run_cases(oracle)
    rows = run_j(oracle, rows)
    rows.sort(key=lambda r: r["id"])
    ok = sum(1 for r in rows if r["pred"] is True)
    bad = [r for r in rows if r["pred"] is False]
    undec = [r for r in rows if r["pred"] is None]
    print("== 值级对拍：%d 条（BLOCKED %d）==" % (len(rows), len(blocked)))
    print("  形状与预注册一致: %d / %d；不一致 %d；待定 %d" % (
        ok, len(rows) - len(undec), len(bad), len(undec)))
    for r in blocked:
        print("  BLOCKED %s: %s" % r)
    for r in bad:
        print("  **预测不符** %-4s %-52s → %s (idx=%s)" % (
            r["id"], r["note"], r["out"], r["idx_out"]))
    for r in undec:
        print("  待定 %-4s → %s (idx=%s)" % (r["id"], r["out"], r["idx_out"]))

    if args.write or args.check:
        if blocked:
            raise SystemExit("incomplete simplify oracle")
        from pathlib import Path
        header = TSV_HEAD % dict(n=len(rows), sha=sha)
        lines = ["\t".join([r["id"], r["family"], r["note"], str(r["idx_in"]),
                            r["in_"], str(r["idx_out"]), r["out"],
                            "yes" if r["pred"] else ("no" if r["pred"] is False else "undecided"),
                            r["libm"]]) for r in rows]
        data = (header + "\n".join(lines) + "\n").encode()
        if args.write:
            Path(OUT_TSV).write_bytes(data)
        elif Path(OUT_TSV).read_bytes() != data:
            raise SystemExit("simplify_truth.tsv differs from original ELF")
        print("simplify_truth.tsv %s (%d)" % ("written" if args.write else "verified", len(rows)))


if __name__ == "__main__":
    main()
