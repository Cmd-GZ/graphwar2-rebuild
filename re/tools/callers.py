#!/usr/bin/env python3
"""算某个函数被谁调用（纯本地，不消耗 MCP 载荷）。

比 MCP 的 procedure_callers 快得多，也不受响应体积限制：
用 capstone 索引里的 `call 0x...` 立即数目标，配合 Ghidra 的函数边界
（`analysis/funcstarts_ghidra_va.pkl`，虚地址空间），再查模块归属表。

用法：
    .reference/venv/bin/python tools/callers.py 0x453a60 0x453c60
    .reference/venv/bin/python tools/callers.py --module graphwar_life_manager.rs

注意：只统计**直接调用**；间接调用（函数指针、虚表）不在内。
"""

import collections
import sys

from addr_probe import Ctx, SO_DEFAULT, function_owner, module_map


def main(argv):
    if not argv or (argv[0] == "--module" and len(argv) != 2):
        print(__doc__)
        return 1
    modmap = module_map()

    if argv[0] == "--module":
        module = argv[1]
        targets = {a for a, m in modmap.items() if module in m}
        if not targets:
            print("没有该模块的函数记录:", module)
            return 1
    else:
        targets = {int(a, 0) for a in argv}

    ctx = Ctx(SO_DEFAULT)
    calls, _, _ = ctx.index()
    callers = collections.defaultdict(set)
    for target in sorted(targets):
        for site in calls.get(target, ()):
            caller = function_owner(ctx, site)
            if caller is not None and caller != target:
                callers[target].add(caller)

    tally = collections.Counter()
    for tgt, cs in callers.items():
        for c in cs:
            tally[c] += 1

    print("目标函数 %d 个，外部调用者 %d 个：" % (len(targets), len(tally)))
    for c, n in sorted(tally.items(), key=lambda item: (-item[1], item[0])):
        print("  0x%08x  %2d 个目标  %s" % (c, n, ", ".join(sorted(modmap.get(c, ()))) or "（未归属）"))
    print("\n注：仅统计直调到指定入口的不同目标数。间接调用另查 ptr_slots.py。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
