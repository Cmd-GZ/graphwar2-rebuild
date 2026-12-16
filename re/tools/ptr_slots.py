#!/usr/bin/env python3
"""查"谁通过函数指针引用了某个函数"。

直接调用图在 Rust 里经常断掉（`dyn Trait`、闭包、回调都经指针槽）。
本脚本走另一条路：

  1. 在 `.rela.dyn` 的 `R_X86_64_RELATIVE` 重定位里找 addend == 目标函数的槽位；
  2. 用 capstone 交叉引用找"谁引用了这个槽"；
  3. 把使用者归到模块。

用法：
    .reference/venv/bin/python tools/ptr_slots.py 0x3c2bc0 0x3c2530

盲区：经寄存器/结构体字段传递的函数指针不在静态槽位里，看不到。
"""

import collections
import sys

from addr_probe import Ctx, SO_DEFAULT, function_owner, module_map


def main(argv):
    if not argv:
        print(__doc__)
        return 1
    targets = {int(a, 0): a for a in argv}
    ctx = Ctx(SO_DEFAULT)
    _, rip, _ = ctx.index()
    modmap = module_map()
    slots_of = collections.defaultdict(list)
    for slot, addend in ctx.rel.items():
        if addend in targets:
            slots_of[addend].append(slot)

    for addr, text in sorted(targets.items()):
        slots = slots_of.get(addr, [])
        users = collections.defaultdict(list)
        for slot in sorted(slots):
            for site in rip.get(slot, ()):
                users[function_owner(ctx, site)].append((slot, site))
        print("%s (0x%x): 指针槽 %d 个, 使用者 %d 个" % (text, addr, len(slots), len(users)))
        for slot in sorted(slots):
            print(f"   槽 {slot:#x}  引用点 {len(rip.get(slot, ()))} 个")
        for u in sorted(users, key=lambda va: va or 0):
            names = ", ".join(sorted(modmap.get(u, ()))) or "（未归属）"
            refs = ", ".join(f"{site:#x}→{slot:#x}" for slot, site in users[u])
            print(f"   {u or 0:#010x}  {names}  {refs}")
    print("\n注：未观测到引用 ≠ 没有引用（寄存器传递的指针不可见）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
