#!/usr/bin/env python3
"""按浮点常量反查"谁在用它"。

思路：坐标变换、缩放、网格都会引用 50.0 / 30.0 / 25.0 / 15.0 这类常量。
与其在 960 行的函数里翻，不如从常量出发找引用点，再归到函数。

三类引用都要看：
  1. 指令里直接 rip-relative 引用该常量地址；
  2. `.data.rel.ro` 里指向它的指针槽，以及引用该槽的指令；
  3. 常量被搬进寄存器时的 `movabs` 立即数（此时常量不落在 .rodata）。

函数边界用 Ghidra 的表（`analysis/funcstarts_ghidra_va.pkl`，虚地址空间）。

用法：
    .reference/venv/bin/python tools/const_xrefs.py 50.0 30.0 25.0 15.0
"""

import collections
import struct
import sys

from addr_probe import Ctx, SO_DEFAULT, dis_list, function_owner


def main(argv):
    values = [float(a) for a in argv] or [50.0, 30.0, 25.0, 15.0]
    ctx = Ctx(SO_DEFAULT)
    _, rip, imm = ctx.index()
    slots_of = collections.defaultdict(list)
    for slot, addend in ctx.rel.items():
        slots_of[addend].append(slot)

    for value in values:
        pat = struct.pack("<d", value)
        refs = collections.defaultdict(set)
        found = 0
        for section in ctx.elf.data_sections():
            blob = ctx.read(section["addr"], section["size"])
            pos = blob.find(pat)
            while pos >= 0:
                address = section["addr"] + pos
                found += 1
                for target in [address, *slots_of.get(address, ())]:
                    for site in rip.get(target, ()):
                        refs[function_owner(ctx, site)].add(site)
                pos = blob.find(pat, pos + 1)
        bits, = struct.unpack("<Q", pat)
        for site in imm.get(bits, ()):
            insns = dis_list(ctx, site, site + 10)
            if insns and insns[0].mnemonic == "movabs":
                refs[function_owner(ctx, site)].add(site)
        print(f"\n=== {value} (数据节 {found} 处出现) ===")
        for owner in sorted(refs, key=lambda va: va or 0):
            sites = ", ".join(hex(site) for site in sorted(refs[owner]))
            print(f"  {owner or 0:#010x} ({len(refs[owner])} 次)  {sites}")
        print("  引用合计 %d 次，覆盖 %d 个函数" % (sum(map(len, refs.values())), len(refs)))


if __name__ == "__main__":
    main(sys.argv[1:])
