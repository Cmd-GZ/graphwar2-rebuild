#!/usr/bin/env python3
"""Constructor and split-loader negative controls. Writes only to emulated memory."""

from pathlib import Path
import struct
import argparse

import android_grid as grid

NOP = 0xD503201F


def reject(name, fn, reason):
    try:
        fn()
    except (AssertionError, ValueError) as error:
        if reason not in str(error):
            raise
        print("rejected", name, str(error)[:110])
    else:
        raise AssertionError(("unexpected success", name))


def negative(image):
    class Subject(grid.Grid):
        fault = None

        def observe(self, u, pc, size, user):
            if self.fault and self.fault[0] == pc:
                self.put(self.fault[1], 0)
            return super().observe(u, pc, size, user)

    vm = Subject(image)
    text = grid.symbols(vm)
    (new,) = [a for a in vm.ops if vm.ops[a] == "default"]
    (create,) = [
        a
        for a, _, name in text
        if "::callbacks::create::<" in name and name.endswith("::GraphwarButton>")
    ]
    size = {a: n for a, n, _ in text}[new]
    code = {
        p: (op, args)
        for p, _, op, args in grid.Cs(grid.CS_ARCH_ARM64, grid.CS_MODE_ARM).disasm_lite(
            vm.rd(new, size), new
        )
    }
    (site,) = [p for p, insn in code.items() if insn == ("bl", f"#{create:#x}")]
    (editor,) = [p for p, insn in code.items() if insn == ("b.eq", f"#{site - 8:#x}")]
    tool = min(p for p, insn in code.items() if insn == ("b.ne", f"#{site - 8:#x}"))
    failure = int(code[site + 4][1].split("#")[1], 0)
    print(
        "constructor",
        hex(new),
        "call",
        hex(site),
        "target",
        hex(create),
        "failure",
        hex(failure),
    )
    normal, cold, unwrap = vm.split_buttons
    print("split", hex(normal), hex(cold), hex(unwrap))
    grid.eq(vm.run(None), ("ok",))

    def bl(pc, target):
        return 0x94000000 | (((target - pc) // 4) & 0x3FFFFFF)

    for name, pc, replacement, reason in [
        ("lost create", site, NOP, "expected 1, got 0"),
        ("wrong target", site, bl(site, create + 4), "expected 1, got 0"),
        ("duplicate create", site + 8, bl(site + 8, create), "expected 1, got 2"),
        ("editor branch", editor, NOP, "b.eq"),
        ("tool branch", tool, NOP, "b.ne"),
        ("wrong null pointer", site - 8, NOP, "x0, xzr"),
        ("wrong flag", site - 4, NOP, "w1, #1"),
        ("lost null test", site + 4, NOP, "cbz"),
        ("lost result", site + 8, NOP, "x20, x0"),
        ("wrong failure arm", failure, NOP, "w8, #0xa"),
        ("wrong failure marker", failure + 4, NOP, "expected 1, got 0"),
        ("wrong normal slot", normal - 4, NOP, "x8, sp, #0xb0"),
        ("wrong cold slot", cold - 4, NOP, "x8, sp, #0xb0"),
        ("lost unwrap", unwrap, NOP, "bl"),
    ]:
        original = vm.rd(pc, 4)
        vm.wr(pc, struct.pack("<I", replacement))
        try:
            reject(name, lambda: grid.player_sites(vm, text), reason)
        finally:
            vm.wr(pc, original)
    grid.player_sites(vm, text)
    # Recreate the synthetic callbacks installed by Grid.__init__ after site scans.
    vm = Subject(image)
    grid.eq(vm.run(None), ("ok",))
    for name, case in [
        ("wrong normal return slot", None),
        ("wrong cold return slot", "no_loader"),
    ]:
        vm.fault = (new, 8)
        reject(name, lambda: vm.run(case), "(0, ")
    vm.fault = None
    grid.eq(vm.run(None), ("ok",))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("guest execution requires assertions")
    for path in args.player:
        negative(path)


if __name__ == "__main__":
    main()
