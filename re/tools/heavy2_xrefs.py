#!/usr/bin/env python3
"""heavy2_xrefs.py —— 全 `.text` 的 **rip 相对数据引用** 索引（T115，`docs/06-verification.md` (6-162) 用）。

为什么自己写：`tools/const_xrefs.py` 依赖上游 `analysis/` 布局（`ROOT/analysis/elf.py` + 三个 pkl），
本机的 checkout 布局是 `.reference/analysis-repo/`，直接跑会 `ModuleNotFoundError`；
而改别人的脚本超出本轮写范围。这里只做**一件事**：把「哪条指令 rip 相对引用了哪个数据地址」
建成索引，落盘缓存，之后按地址查。

正对照（必须过关，否则索引不可信）：
  * `0x19f6d0`（f64 `0.5`）应命中 `0x51d958` / `0x51dcf7` / `0x51e20b`（在 `0x51d080` 里，本轮手读出来的）；
  * `0x9bac98`（采样器槽）应命中 `0x3c30c1`（`docs/06-verification.md` (6-47) 已登记）；
  * `0x9bacb0`（结算函数槽）应命中 `0x51a9a1`（`docs/147` §4.1 已登记）。

⚠️ 线性顺扫全 `.text` 会在内联数据处跑偏，所以索引是**充分不必要**的：命中即可信，
**没命中不能反证"没人引用"**（要反证得用 `addr_probe.py` 的 `callers`/`jt` 那一套）。

用法：
    .reference/venv/bin/python tools/heavy2_xrefs.py --build           # 建索引（约 10 s）
    .reference/venv/bin/python tools/heavy2_xrefs.py --who 0x19fbc8    # 谁引用它
    .reference/venv/bin/python tools/heavy2_xrefs.py --self-test       # 正对照
"""

import argparse
import os
import pickle
import sys

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_REG_RIP

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.dirname(HERE)
REPO_ROOT = os.path.dirname(MAIN)
sys.path.insert(0, HERE)
from loc_xrefs import Elf  # noqa: E402

SO = os.path.join(REPO_ROOT, ".reference", "game", "libgraphwarrust.so")
CACHE = os.path.join(REPO_ROOT, ".agent-work", "t115", "xrefs_index.pkl")


def build(so=SO, cache=CACHE):
    elf = Elf(so)
    text = elf.sec(".text")
    buf = elf.data[text["offset"]:text["offset"] + text["size"]]
    base = text["addr"]
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    idx = {}
    n = 0
    for ins in md.disasm(buf, base):
        n += 1
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                tgt = ins.address + ins.size + op.mem.disp
                idx.setdefault(tgt, []).append((ins.address, ins.mnemonic))
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, "wb") as fh:
        pickle.dump(dict(insns=n, text=[base, text["size"]], idx=idx), fh)
    print(f"# 扫 {n} 条指令，{len(idx)} 个被引用的数据地址 -> {cache}")
    return idx


def load(cache=CACHE):
    if not os.path.exists(cache):
        return None
    with open(cache, "rb") as fh:
        return pickle.load(fh)


SELF_TEST = [
    # (数据地址, 期望命中的指令地址, 说明)
    (0x19f6d0, 0x51d958, "f64 0.5（docs/06-verification.md (6-162) 本轮手读）"),
    (0x19f6d0, 0x51dcf7, "f64 0.5 第二处"),
    (0x19f6d0, 0x51e20b, "f64 0.5 第三处"),
    (0x9bac98, 0x3c30c1, "采样器槽 -> 0x3c2530（docs/06-verification.md (6-47)）"),
    (0x9bacb0, 0x51a9a1, "结算槽 -> 0x3c2bc0（docs/147 §4.1）"),
    (0x19f110, 0x3e2d1e, "f64 0.01 客户端预览步长（docs/05 §1 写 @0x3e2d35，实测 rip 引用在 0x3e2d1e，差 0x17）"),
    (0x19c000, None, "占位：不检查"),
]


def self_test(idx):
    bad = 0
    for addr, want, why in SELF_TEST:
        if want is None:
            continue
        got = [a for a, _m in idx.get(addr, [])]
        ok = want in got
        print(("ok  " if ok else "FAIL") + f" {addr:#x} 期望 {want:#x} {why}"
              + ("" if ok else f"（实测命中 {[hex(x) for x in got[:6]]}）"))
        bad += 0 if ok else 1
    return bad


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--who", nargs="*", default=None)
    ap.add_argument("--self-test", action="store_true")
    arg = ap.parse_args(argv)
    if arg.build:
        build()
    d = load()
    if d is None:
        print("没有索引，先 --build")
        return 2
    if arg.self_test:
        bad = self_test(d["idx"])
        print("正对照:", "OK" if bad == 0 else f"{bad} 条不过")
        return 1 if bad else 0
    for spec in (arg.who or []):
        a = int(spec, 16)
        hits = d["idx"].get(a, [])
        print(f"{a:#x}: {len(hits)} 处引用")
        for ia, m in hits[:40]:
            print(f"   {ia:#08x}  {m}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
