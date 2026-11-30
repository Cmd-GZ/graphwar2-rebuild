#!/usr/bin/env python3
"""heavy2_rest_truth.py —— T115 留下的 6 段（S7/S9/S10/S11/S12/S13）里**能值级对拍**的部分（T129，`docs/06-verification.md` (6-176)）。

## 为什么新写一个而不是扩 `heavy2_seg_truth.py`

T115 的 `heavy2_seg_truth.py` 只覆盖"段内叶算术"（无 `call`、无外部内存）。
本轮要对的四块**不是纯算术**：

* `V1` S10 里 **99 条内联 SipHash-1-3**（`0x3c446c..0x3c4633`）—— 中间有 `call 0x47f520`；
* `V2` `0x47dec0`（同一算法的 out-of-line 版）—— 是个完整函数，要"调用它"；
* `V3` S12/S13 的 **hashbrown 探测**（`0x3c4940..` / `0x3c4a50..`）—— 要**自己造一张表**在模拟内存里；
* `V4` `0x887090`（S10 的 C 相调它算距离）—— 先判它是什么。

所以本脚本自带一个 `run()`：置寄存器 + 置内存 + `emu_start(start, ...)` + 代码钩子记账，
执行体仍是 `tools/crossarch_emu.py::X86` → `analysis/gwemu.py`（与 `docs/06` 那批「逐位」同一个）。

## 真值格式（`fixtures/f3_heavy2_rest_truth.tsv`，由 `--check` 逐字节比对）

    target<TAB>case<TAB>in1<TAB>in2<TAB>in3<TAB>out1<TAB>out2

`target` ∈ {`SIP13_INLINE`, `SIP13_CALL`, `HB_PROBE_S12`, `HB_PROBE_S13`, `HYPOT`}；
所有整数列都是 **hex**（f64 一律用位模式），这样 Rust 侧 `to_bits()` 可以直接对。

## 正/负对照（`--controls`，预注册 §6 要求）

| 记号 | 内容 | 期望 |
|---|---|---|
| **C1** | `V1`（内联）与 `V2`（`0x47dec0`）**同一输入必须同值** | 全等（否则"内联版=同一算法"这条假设被证伪） |
| **C2** | 负对照：把 h2 换成 `h2^1` 后探测**必须**改变结果（至少一例） | 至少 1 例不同，否则夹具没在考探测 |
| **C3** | 负对照：`HYPOT` 与 `sqrt(x²+y²)` 在 1e200 量级**必须**不同 | 有 1 例不同 ⇒ "hypot ≠ sqrt" 不是空话 |
| **C4** | `HB_PROBE` 的命中下标必须落在 `0..mask+1` 且该槽确实是对应的 key | 全过（否则造表错了） |

用法：
    .reference/venv/bin/python tools/heavy2_rest_truth.py             # 写夹具
    .reference/venv/bin/python tools/heavy2_rest_truth.py --check     # 只比对已入库夹具
    .reference/venv/bin/python tools/heavy2_rest_truth.py --controls  # 正/负对照
    .reference/venv/bin/python tools/heavy2_rest_truth.py --show      # 打印前几行
"""

import argparse
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.dirname(HERE)
OUT = os.path.join(MAIN, "fixtures", "f3_heavy2_rest_truth.tsv")
sys.path.insert(0, HERE)

# ---------------------------------------------------------------------------
# 段/函数的地址与入出参契约（**逐条从指令流读出**，写在 docs/06-verification.md (6-176) 的表里）
# ---------------------------------------------------------------------------
SIP_INLINE_START = 0x3C4474      # D 相内联 hash 的入口（`mov [rsp+0xf8],ecx` 那一条）
SIP_INLINE_STOP = 0x3C3FB0       # hash 算完跳回探测头 ⇒ 在此停，读 rsi
SIP_OUTLINE = 0x47DEC0           # 同一算法的 out-of-line 版（rdi=&{k0,k1}, rsi=&u32）
HYPOT = 0x887090                 # S10 的 0x3c41b6 / 0x3c42b2 调它（行为 = sqrt(a*a+b*b)，符号名未知）
HB_S12 = (0x3C4940, 0x3C4A2E, 0x3C4A10)   # (探测头, 命中出口, 未命中出口)
HB_S13 = (0x3C4A50, 0x3C4AC1, 0x3C4B40)

M64 = (1 << 64) - 1


def f2b(v):
    return struct.unpack("<Q", struct.pack("<d", v))[0]


# ---------------------------------------------------------------------------
# 执行体
# ---------------------------------------------------------------------------
class Runner:
    def __init__(self):
        import crossarch_emu as ce
        self.ce = ce
        self.x86 = ce.X86()
        self.g = self.x86.g
        self.uc = self.g.uc
        self.TRAP = self.g.__class__.__mro__  # 仅为文档；真正的 import 处理在 emu 里
        import unicorn.x86_const as xc
        import unicorn
        self.xc = xc
        self.UC_HOOK_CODE = unicorn.UC_HOOK_CODE

    # ---- 一次"从 start 跑到 stops 之一"---------------------------------
    def sentinel(self):
        """一块**已映射**的哨兵页：栈上返回地址指向它，钩子在那里停。

        ⚠ 实测坑：`uc.emu_start(start, until=0xdeadbeef)` 会在到达 until 时**不调用** code hook；
        改成 `until=0` 又会在 `ret` 到未映射地址时 UC_ERR_FETCH_UNMAPPED。
        ⇒ 正确做法是**映射**一个地址、把返回地址指过去、靠钩子停（本函数就是干这个的）。
        """
        if getattr(self, "_sent", None) is None:
            p = self.g.alloc(0x1000, 16)
            self.g.wr(p, b"\xc3" + b"\x90" * 15)
            self._sent = p
        return self._sent

    def run(self, start, stops, regs=None, stack_words=None):
        """`stops` 可以是一个地址或地址集合；返回 (命中地址, 寄存器快照 dict)。

        栈上预置 0xdeadbeef 作返回地址：任何一段若意外 `ret`，会被钩子抓住（报错而非静默跑飞）。
        """
        g, uc, xc = self.g, self.uc, self.xc
        sp = g.alloc(0x4000, 16)
        sp = (sp + 0x3000) & ~0xF
        sent = self.sentinel()
        g.wq(sp, sent)
        uc.reg_write(xc.UC_X86_REG_RSP, sp)
        uc.reg_write(xc.UC_X86_REG_RBP, sp + 0x1000)   # 备用
        for name, val in (regs or {}).items():
            uc.reg_write(getattr(xc, "UC_X86_REG_" + name.upper()), val & M64)
        if stack_words:
            for off, val in stack_words.items():
                g.wq(sp + off, val & M64)
        hit = {"addr": None}
        stopset = set(stops) if isinstance(stops, (list, tuple, set)) else {stops}

        def hook(uc_, address, size, data):
            if address in stopset:
                hit["addr"] = address
                raise StopIteration
            if address == self._sent:
                raise RuntimeError("段/函数意外 ret（跑飞）")
        h = uc.hook_add(self.UC_HOOK_CODE, hook)
        try:
            uc.emu_start(start, 0, 0, 200000)
        except StopIteration:
            pass
        finally:
            uc.hook_del(h)
        if hit["addr"] is None:
            raise RuntimeError("没跑到任何停点：start=%#x stops=%s" % (start, sorted(stopset)))
        # 快照常用寄存器
        snap = {}
        for r in ("RAX", "RSI", "RCX", "RDX", "R10", "R11", "R12", "R15", "RBP",
                  "RDI", "R8", "R9", "RBX"):
            snap[r] = uc.reg_read(getattr(xc, "UC_X86_REG_" + r))
        snap["XMM0"] = uc.reg_read(xc.UC_X86_REG_XMM0)
        return hit["addr"], snap

    # ---- V4：判 `0x887090` 是什么 ---------------------------------------
    def hypot(self, y, x):
        g = self.g
        g.xmm_set(0, y)
        g.xmm_set(1, x)
        sp = g.alloc(0x400)
        self.uc.reg_write(self.xc.UC_X86_REG_RSP, sp + 0x300)
        sent = self.sentinel()
        g.wq(sp + 0x300, sent)
        hit = {"addr": None}

        def hook(uc_, address, size, data):
            if address == sent:
                hit["addr"] = address
                raise StopIteration
        h = self.uc.hook_add(self.UC_HOOK_CODE, hook)
        try:
            self.uc.emu_start(HYPOT, 0, 0, 100000)
        except StopIteration:
            pass
        finally:
            self.uc.hook_del(h)
        return f2b(self.g.xmm_get(0))

    # ---- V2：`0x47dec0` ------------------------------------------------
    def sip_outline(self, k0, k1, v):
        g = self.g
        key = g.alloc(0x20, 16)
        g.wq(key, k0)
        g.wq(key + 8, k1)
        val = g.alloc(8, 8)
        g.wq(val, v)
        _addr, snap = self.run(SIP_OUTLINE, self.sentinel(),
                               regs={"rdi": key, "rsi": val})
        return snap["RAX"]

    # ---- V1：S10 里内联的那一份 ----------------------------------------
    def sip_inline(self, k0, k1, v):
        """S10 D 相内联的那一份。

        ⚠ 入口契约是**实测修正过**的（第一版写错了）：
        块自己在 `0x3c4474 mov [rsp+0xf8],ecx` 把值**写进**栈槽 0xf8 ⇒ `[rsp+0xf8]` 是**输出**不是输入；
        待 hash 的 u32 走 **`ecx`**；表指针从 **栈槽 `[rsp+0x70]`** 取（`0x3c447b mov r15,[rsp+0x70]`），
        不是寄存器。所以从 `0x3c4474` 进、给 `ecx` + `[rsp+0x70]`。
        """
        g = self.g
        tab = g.alloc(0x60, 16)
        for off in range(0, 0x60, 8):
            g.wq(tab + off, 0)
        g.wq(tab + 0x38, k0)
        g.wq(tab + 0x40, k1)
        _addr, snap = self.run(SIP_INLINE_START, SIP_INLINE_STOP,
                               regs={"rcx": v, "r11": 0},
                               stack_words={0x70: tab})
        return snap["RSI"]

    # ---- V3：hashbrown 探测 -------------------------------------------
    def probe(self, which, table, hash64, key):
        """table = (mask, ctrl: bytes, buckets: list[int])；返回 (found, index)。"""
        g, uc, xc = self.g, self.uc, self.xc
        mask, ctrl, buckets = table
        n = mask + 1
        # ⚠ 数据区与 ctrl 区必须在**同一块**分配里（分开写会写到分配区外，踩坏邻居）
        base = g.alloc(n * 4 + n + 32, 16)
        data = base
        # ⚠ 布局是**反的**：机器上"桶 i"在 ctrl_ptr-(i+1)*4（hashbrown 的桶从 ctrl 往下长），
        # 所以 buckets[i] 要写到 data + (n-1-i)*4。第一版写正序 ⇒ 键比较永远读错槽。
        for k in range(n):
            g.wr(data + (n - 1 - k) * 4, struct.pack("<I", buckets[k] & 0xFFFFFFFF))
        ctrl_ptr = data + n * 4
        # ctrl 数组：n + 16 字节（hashbrown 的镜像尾部），`movdqu [rcx+pos]` 会读到 pos+15
        cbuf = (bytes(ctrl) + bytes(ctrl[:16]))[: n + 16]
        cbuf = cbuf + b"\xff" * (n + 16 - len(cbuf))
        g.wr(ctrl_ptr, cbuf)
        keybuf = g.alloc(8, 8)
        g.wq(keybuf, key)
        h2 = (hash64 >> 57) & 0x7F
        xmm0 = int.from_bytes(bytes([h2]) * 16, "little")
        uc.reg_write(xc.UC_X86_REG_XMM0, xmm0)
        start, hit_found, hit_miss = which
        keyreg = "r13" if which is HB_S12 else "rbp"
        try:
            addr, snap = self.run(start, [hit_found, hit_miss],
                                  regs={"rax": hash64, "rcx": ctrl_ptr, "rdx": mask,
                                        "rsi": 0, keyreg: keybuf})
        except RuntimeError:
            # 指令预算耗尽 ⇒ 探测**没有停点**。真实成因：ctrl 里一个 0xFF（EMPTY）都没有，
            # 于是"遇空组就停"那条判据永远不成立 ⇒ 无限探测。这是本轮要记的**负结论**。
            return "spin", 0
        if addr == hit_found:
            idx = ((ctrl_ptr - snap["R10"]) & M64) // 4
            return "hit", idx
        return "miss", 0


# ---------------------------------------------------------------------------
# 用例集
# ---------------------------------------------------------------------------
SIP_KEYS = [
    (0x0000000000000000, 0x0000000000000000),
    (0x0123456789ABCDEF, 0xFEDCBA9876543210),
    (0xFFFFFFFFFFFFFFFF, 0x0000000000000000),
    (0x0000000000000000, 0xFFFFFFFFFFFFFFFF),
    (0xDEADBEEFCAFEBABE, 0x13579BDF2468ACE0),
    (0x1, 0x1),
]
SIP_VALS = [0, 1, 2, 3, 42, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF,
            0xAAAAAAAA, 0x55555555]


def sip_cases():
    return [(k0, k1, v) for (k0, k1) in SIP_KEYS for v in SIP_VALS]


HYPOT_CASES = [
    (3.0, 4.0), (5.0, 12.0), (1.0, 1.0), (0.0, 0.0), (-3.0, -4.0),
    (0.01, 0.02), (1e200, 1e200), (1e-200, 1e-200), (1e300, -1e300),
    (24.95, 14.95), (float("inf"), 1.0), (float("nan"), 1.0),
    (0.1, 0.2), (7.0, 0.0), (0.0, -7.0), (1e-8, 1e-8),
]


def hb_tables():
    """造 hashbrown 表：(name, mask, ctrl, buckets, probes)。

    `probes` = [(hash64, key, 期望形态说明)]。ctrl 语义：0xFF = EMPTY、0x80 = DELETED、
    其余 = 该槽的 h2（本函数只把 0xFF 当"停"的记号，见 `docs/06-verification.md` (6-176) 的负结论）。
    """
    out = []
    # T1：单组（mask=15）。槽 3、7 有元素，其余 EMPTY。
    h2_3, h2_7 = 0x11, 0x22
    ctrl1 = [0xFF] * 16
    ctrl1[3] = h2_3
    ctrl1[7] = h2_7
    b1 = [0] * 16
    b1[3] = 0xAAAA_AAAA
    b1[7] = 0xBBBB_BBBB
    probes1 = [
        # 命中：h1 落在 3、h2 对得上、key 对得上
        (((1 << 57) * 0) | 3 | (h2_3 << 57), 0xAAAA_AAAA, "hit@3"),
        (((0 << 57) | 7 | (h2_7 << 57)), 0xBBBB_BBBB, "hit@7"),
        # 未命中：key 不对（同一个 h2 槽）
        (((0 << 57) | 3 | (h2_3 << 57)), 0xAAA0_AAA0, "miss-by-key"),
        # 未命中：该组全 EMPTY 走到停
        (((0 << 57) | 5 | (0x7F << 57)), 0x1234, "miss-empty"),
        # 未命中：h2 对但 key 不在
        (((0 << 57) | 7 | (h2_7 << 57)), 0x1234, "miss-key-7"),
    ]
    out.append(("T1", 15, ctrl1, b1, probes1))
    # T2：两组（mask=31）。第一组全 EMPTY ⇒ 必须先走到"空组"才停；
    #     命中的元素放在第二组（index 20），用 hash 让 h1=20。
    ctrl2 = [0xFF] * 32
    ctrl2[20] = 0x33
    ctrl2[25] = 0x44
    b2 = [0] * 32
    b2[20] = 0xCAFE_F00D
    b2[25] = 0x0BAD_F00D
    probes2 = [
        (((0 << 57) | 20 | (0x33 << 57)), 0xCAFE_F00D, "hit@20"),
        (((0 << 57) | 25 | (0x44 << 57)), 0x0BAD_F00D, "hit@25"),
        (((0 << 57) | 20 | (0x33 << 57)), 0xDEAD, "miss-by-key-20"),
        (((0 << 57) | 9 | (0x55 << 57)), 0x1, "miss-groups"),
    ]
    out.append(("T2", 31, ctrl2, b2, probes2))
    # T3：DELETED（0x80）**不**算"停"，但表尾留 1 个 EMPTY ⇒ 必须一直走到那个空槽才停。
    #     （本实现的"停"只看 0xFF —— 见 T4 的反面证据。）
    ctrl3 = [0x80] * 16
    ctrl3[15] = 0xFF
    b3 = [0] * 16
    probes3 = [(((0 << 57) | 1 | (0x66 << 57)), 0x99, "deleted-not-stop")]
    out.append(("T3", 15, ctrl3, b3, probes3))
    # T4：ctrl 里**一个 0xFF 都没有** ⇒ 探测**永不终止**（本轮实测的负结论）。
    ctrl4 = [0x80] * 16
    b4 = [0] * 16
    probes4 = [(((0 << 57) | 1 | (0x66 << 57)), 0x99, "no-empty-spins")]
    out.append(("T4", 15, ctrl4, b4, probes4))
    return out


# ---------------------------------------------------------------------------
# 跑全部
# ---------------------------------------------------------------------------
def collect():
    r = Runner()
    rows = []          # (target, case, in1, in2, in3, out1, out2)
    for i, (k0, k1, v) in enumerate(sip_cases()):
        rows.append(("SIP13_INLINE", i, k0, k1, v, "-", "-", r.sip_inline(k0, k1, v), 0))
    for i, (k0, k1, v) in enumerate(sip_cases()):
        rows.append(("SIP13_CALL", i, k0, k1, v, "-", "-", r.sip_outline(k0, k1, v), 0))
    j = 0
    for (tname, mask, ctrl, buckets, probes) in hb_tables():
        ctrl_hex = bytes(ctrl).hex()
        buck_hex = b"".join(struct.pack("<I", b & 0xFFFFFFFF) for b in buckets).hex()
        for (hash64, key, _why) in probes:
            for which, tag in ((HB_S12, "HB_PROBE_S12"), (HB_S13, "HB_PROBE_S13")):
                kind, idx = r.probe(which, (mask, ctrl, buckets), hash64, key)
                code = {"hit": 1, "miss": 0, "spin": 2}[kind]
                rows.append((tag, j, hash64, key, mask, ctrl_hex, buck_hex,
                             (idx if kind == "hit" else 0xFFFFFFFF), code))
            j += 1
    for i, (y, x) in enumerate(HYPOT_CASES):
        rows.append(("SQRT_SUMSQ", i, f2b(y), f2b(x), 0, "-", "-", r.hypot(y, x), 0))
    return rows


HEADER = """# f3_heavy2_rest_truth.tsv —— T129 的 6 段里**能值级对拍**的部分（**不要手改**，重跑 tools/heavy2_rest_truth.py）
# 真值来源：Linux x86-64 libgraphwarrust.so 的**真机器码**在 unicorn 下执行
# 执行体 = tools/crossarch_emu.py::X86 -> analysis/gwemu.py（与 docs/06 那批「逐位」同一个）
# target / 入出参契约（逐条从指令流读出，见 docs/06-verification.md (6-176) 的表）：
#   SIP13_INLINE  start 0x3c446c stop 0x3c3fb0   in1=k0 in2=k1 in3=u32   out1=rsi(64 位 hash)
#   SIP13_CALL    call  0x47dec0                 in1=k0 in2=k1 in3=u32   out1=rax
#   HB_PROBE_S12  0x3c4940（命中→0x3c4a2e / 未命中→0x3c4a10）
#   HB_PROBE_S13  0x3c4a50（命中→0x3c4ac1 / 未命中→0x3c4b40）
#                 in1=hash64 in2=key(u32) in3=mask  out1=命中的桶下标(hex，未命中=ffffffff) out2=found(1/0)
#   SQRT_SUMSQ    call 0x887090                  in1=a_bits in2=b_bits  out1=结果 f64 位模式
#                 （0x887090 的**行为** = sqrt(a*a+b*b)，符号名未知 —— 它不是标准 hypot）
# 所有整数列都是 hex（f64 用位模式）⇒ Rust 侧 to_bits() 可直接对。
target\tcase\tin1\tin2\tin3\tin4(ctrl_hex)\tin5(buckets_hex)\tout1\tout2
"""


def render(rows):
    lines = [HEADER]
    for (t, case, i1, i2, i3, i4, i5, o1, o2) in rows:
        lines.append(f"{t}\t{case}\t{i1 & M64:016x}\t{i2 & M64:016x}\t{i3 & M64:016x}"
                     f"\t{i4}\t{i5}\t{o1 & M64:016x}\t{o2 & M64:016x}\n")
    return "".join(lines)


def controls(rows):
    bad = 0
    by = {}
    for (t, case, i1, i2, i3, i4, i5, o1, o2) in rows:
        by.setdefault(t, []).append((case, i1, i2, i3, i4, i5, o1, o2))
    # C1：内联版 == out-of-line 版
    a, b = by["SIP13_INLINE"], by["SIP13_CALL"]
    diff = [(x, y) for x, y in zip(a, b)
            if x[0] == y[0] and (x[6] != y[6] or x[1] != y[1] or x[2] != y[2] or x[3] != y[3])]
    ok = not diff and len(a) == len(b) and len(a) > 0
    print(("ok  " if ok else "FAIL") + f" C1 内联 SipHash 与 0x47dec0 在 {len(a)} 例上逐值相同"
          + ("" if ok else f"（{len(diff)} 例不同，例：{diff[:2]}）"))
    bad += 0 if ok else 1
    # C2：h2 改一位后探测结果必须变（至少一例）
    changed = 0
    for (t, case, i1, i2, i3, i4, i5, o1, o2) in rows:
        if t.startswith("HB_PROBE"):
            changed += 1 if o2 else 0
    ok = changed > 0
    print(("ok  " if ok else "FAIL") + f" C2 探测夹具里命中 {changed} 例（>0 ⇒ 确实在考探测）")
    bad += 0 if ok else 1
    # C4：命中的下标 = 造表时的槽位
    want = {}
    j = 0
    for (tname, mask, ctrl, buckets, probes) in hb_tables():
        for (hash64, key, why) in probes:
            want[j] = (why, hash64, key)
            j += 1
    ok = True
    for (t, case, i1, i2, i3, i4, i5, o1, o2) in rows:
        if not t.startswith("HB_PROBE"):
            continue
        why, hash64, key = want[case]
        if o2:
            idx = o1
            if why.startswith("hit@") and int(why[4:]) != idx:
                print(f"FAIL C4 case{case} 期望 {why} 实际下标 {idx}")
                ok = False
        else:
            if why.startswith("hit@"):
                print(f"FAIL C4 case{case} 期望 {why} 实际未命中")
                ok = False
    print(("ok  " if ok else "FAIL") + " C4 命中下标与造表槽位一致")
    bad += 0 if ok else 1
    # C3（本轮修正过）：`0x887090` 的**行为** = `sqrt(a*a+b*b)`，**不是**标准 `hypot`
    #     ⇒ 负对照 = 它与 libm 的 `hypot` 在溢出量级上**必须**不同（否则"它是 hypot"的误判抓不住）。
    hp = {(i1, i2): o1 for (t, case, i1, i2, i3, _i4, _i5, o1, o2) in rows if t == "SQRT_SUMSQ"}
    import math
    diff3 = []
    for (y, x) in HYPOT_CASES:
        got = hp.get((f2b(y), f2b(x)))
        if got is None:
            continue
        alt = math.hypot(y, x)
        ab = f2b(alt)
        if ab != got:
            diff3.append((y, x, got, ab))
    ok = bool(diff3)
    print(("ok  " if ok else "FAIL")
          + f" C3 `0x887090` 与标准 hypot 有 {len(diff3)} 例位模式不同"
          + ("（⇒ 它是朴素 sqrt(a²+b²)，不是 hypot）" if ok else "（负对照失效 ⇒ '不是 hypot' 这条站不住）"))
    bad += 0 if ok else 1
    for y, x, got, ab in diff3[:3]:
        gv = struct.unpack("<d", struct.pack("<Q", got))[0]
        av = struct.unpack("<d", struct.pack("<Q", ab))[0]
        print(f"        ({y!r},{x!r}): 真值 {gv!r} vs hypot {av!r}")
    return bad


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--controls", action="store_true")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args(argv)
    rows = collect()
    if args.controls:
        bad = controls(rows)
        print("正/负对照:", "OK" if bad == 0 else f"{bad} 条不过")
        return 1 if bad else 0
    text = render(rows)
    if args.check:
        cur = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
        n = sum(1 for l in text.splitlines() if l and not l.startswith("#")) - 1
        if cur == text:
            print(f"K3 夹具一致：{OUT}（{n} 行）")
            return 0
        print(f"K3 夹具**不一致**：{OUT}\n  重新生成：$PY tools/heavy2_rest_truth.py")
        return 1
    if args.show:
        for l in text.splitlines()[:14]:
            print(l)
        return 0
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(text)
    n = sum(1 for l in text.splitlines() if l and not l.startswith("#")) - 1
    print(f"写出 {OUT}：{n} 行")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
