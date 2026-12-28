#!/usr/bin/env python3
"""Check ARM64 mode writes in a single build before and after LLVM scheduling.

Use an unmodified Android player, a byte-identical player built with LLVM's
--print-before=postmisched and --print-after=postmisched flags on the dispatcher,
a build disabling this pass on gw2-rebuild, and one with outlined setters.
Covers the register layout observed with LLVM 22.1.2 and 23.1.1.
"""

from argparse import ArgumentParser
from pathlib import Path
from struct import unpack
import hashlib
import re
import subprocess

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from mode_delivery import FIELDS, arm_setters, check_image, player_elf_machines

FUNC = "26GraphwarRemoteEventHandler26handle_server_remote_event"
OWNER = "11gw2_rebuild29graphwar_remote_event_handler"
# Match the full dispatcher path in the two observed toolchains.
DISPATCH = re.compile(
    r"_ZN"
    + OWNER
    + FUNC
    + r"17h[0-9a-f]{16}E"
    + r"|_RNvMNtCs[A-Za-z0-9]+_"
    + OWNER
    + r"NtB[A-Za-z0-9]*_"
    + FUNC
)
PHASE = "PostRA Machine Instruction Scheduler (postmisched)"
METHODS = {45: "axis", 46: "function", 48: "time"}
LINES = {45: 79, 46: 97, 48: 113}
MD = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
MD.detail = True


def parse_dump(src, symbol):
    marker = re.compile(
        r"^# \*\*\* IR Dump (Before|After) " + re.escape(PHASE) + r" \*\*\*:$", re.M
    )
    _, first, before, second, after = marker.split(src)
    assert (first, second) == ("Before", "After"), "phase order"
    tables = []
    for body in (before, after):
        assert body.count("# Machine code for function ") == 1 and body.startswith(
            "\n# Machine code for function " + symbol + ":"
        ), "function"
        assert body.count("# End machine code for function " + symbol) == 1, (
            "missing end"
        )
        blocks = {}
        for chunk in body.split("\n\n"):
            match = re.search(r"^bb\.(\d+) \(%ir-block\.(\d+)\):", chunk, re.M)
            if not match:
                continue
            for tag, (off, _) in FIELDS.items():
                if not re.search(r"\bSTRBBui .*?, " + str(48 + off) + " ::", chunk):
                    continue
                assert tag not in blocks, "duplicate field"
                ins = [
                    x.split(" ::")[0].strip().replace("renamable ", "")
                    for x in chunk.splitlines()
                    if x.startswith("  ")
                    and not x.startswith(("  successors:", "  liveins:"))
                ]
                lock = "STRXui $x8, $x21, 2"
                write = f"STRBBui $w20, $x21, {48 + off}"
                stores = [lock, write] if not tables else [write, lock]
                assert ins[:5] == [
                    "$x8 = MOVNXi 0, 0",
                    "$x22 = LDRXui $x21, 4",
                    *stores,
                    "$x9 = LDRXui $x22, 2",
                ], ("scheduler order", tag, ins)
                assert len(ins) == 6 and ins[5].startswith("CBNZX killed $x9,"), (
                    "queue check"
                )
                blocks[tag] = (*match.groups(), ins[5])
        assert set(blocks) == set(FIELDS), "missing field"
        tables.append(blocks)
    assert tables[0] == tables[1], "block identity"
    return {tag: row[:2] for tag, row in tables[0].items()}


def symbols(path):
    table = {}
    for line in subprocess.check_output(
        ["nm", "-S", "-C", "--defined-only", path], text=True
    ).splitlines():
        cols = line.split(None, 3)
        if len(cols) == 4 and cols[2].lower() == "t":
            pc, size, _, name = cols
            if not name.startswith("$"):
                table[int(pc, 16)] = (int(size, 16), name.replace(">::", "::"))
    return table


def setter(g, table, entry, tag, reference):
    size, name = table[entry]
    assert size == 124 and name.endswith(
        f"::GraphwarModeManager::set_{METHODS[tag]}_mode"
    ), name
    code = g.rd(entry, size)
    seq = list(MD.disasm(code, entry))
    assert len(seq) == 31
    for off, suffix in [
        (64, "::GraphwarEventQueue::add_event"),
        (104, "core::cell::panic_already_borrowed"),
        (120, "_Unwind_Resume"),
    ]:
        bl = seq[off // 4]
        assert bl.mnemonic == "bl" and table[bl.operands[0].imm][1].endswith(suffix), (
            "call target",
            off,
        )
    page, add = seq[24:26]
    assert page.mnemonic == "adrp" and page.op_str.startswith("x0, #")
    assert add.mnemonic == "add" and add.op_str.startswith("x0, x0, #")
    addr = page.operands[1].imm + add.operands[2].imm
    p, n, line, col = unpack("<QQII", g.rd(addr, 24))
    assert n < 128 and g.rd(p, n) == b"src/graphwar_mode_manager.rs"
    if reference:
        assert (line, col) == (LINES[tag], 26)
    print("setter", name.rsplit("::", 1)[-1], hex(entry), "location", line, col)
    return code


def compare(original, outlined):
    assert len(original) == len(outlined) == 124, "function extent"
    diffs = [p for p in range(0, 124, 4) if original[p : p + 4] != outlined[p : p + 4]]
    assert diffs == [64, 96, 100, 104, 120], ("instruction deltas", diffs)
    return sum(a == b for a, b in zip(original, outlined))


def study(path, inline, lock_first=False):
    table = None
    results = {}

    def capture(g, tag, sites, calls):
        nonlocal table
        if table is None:
            table = symbols(g.so)
        start = int(sites[1], 16)
        end = int(sites[2], 16)
        off = FIELDS[tag][0]
        shift = 20 if inline else 16
        seq = list(MD.disasm(g.rd(start - shift, shift + 16), start - shift))
        assert seq[0].mnemonic == "ldr" and seq[0].op_str == "x8, [x21, #0x10]"
        assert seq[2].mnemonic == "cbnz" and seq[2].op_str.startswith("x8, #")
        assert seq[3].mnemonic == "mov" and seq[3].op_str == "x8, #-1"
        if inline:
            assert (
                not calls
                and end == start + 4
                and seq[4].mnemonic == "ldr"
                and seq[4].op_str == "x22, [x21, #0x20]"
            )
            lock, wr = (seq[5], seq[6]) if lock_first else (seq[6], seq[5])
            assert wr.mnemonic == "strb" and wr.op_str == f"w20, [x21, #{48 + off:#x}]"
            assert seq[7].mnemonic == "ldr" and seq[7].op_str == "x9, [x22, #0x10]"
            assert seq[8].mnemonic == "cbnz" and seq[8].op_str.startswith("x9, #")
            results[tag] = None
        else:
            lock = seq[4]
            [(seen, call, entry)] = calls
            assert seen == tag and call == start + 12 and end == entry + 20
            assert seq[7].mnemonic == "bl" and seq[7].operands[0].imm == entry
            results[tag] = setter(g, table, entry, tag, path is None)
        assert lock.mnemonic == "str" and lock.op_str == "x8, [x21, #0x10]"

    check_image(True, path, inline, lock_first, observe=capture)
    assert set(results) == set(FIELDS)
    return results


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for key in ("base", "traced", "dump", "unscheduled", "outlined"):
        p.add_argument("--" + key, type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    players = [args.base, args.unscheduled, args.outlined]
    assert all(m == 183 for m in player_elf_machines(players).values()), "need ARM64"
    assert not args.base.samefile(args.traced), "need separate diagnostic build"
    base = args.base.read_bytes()
    assert base == args.traced.read_bytes(), "changed binary"
    print("baseline and diagnostic build", hashlib.sha256(base).hexdigest())
    [symbol] = [
        line.split()[-1]
        for line in subprocess.check_output(
            ["nm", "--defined-only", args.base], text=True
        ).splitlines()
        if DISPATCH.fullmatch(line.split()[-1])
    ]
    dump = args.dump.read_text()
    blocks = parse_dump(dump, symbol)
    print("postmisched blocks", blocks)
    orig = study(None, False)
    study(args.base, True)
    study(args.unscheduled, True, True)
    out = study(args.outlined, False)
    for tag in FIELDS:
        print(tag, "identical bytes", compare(orig[tag], out[tag]), "/ 124")
    if args.negative:

        def reject(label, why, fn):
            try:
                fn()
            except AssertionError as e:
                assert why in str(e), (label, e)
                print("rejected", label)
                return
            raise AssertionError(("accepted", label))

        assert not DISPATCH.fullmatch(symbol.replace("gw2_rebuild", "other_crate"))
        assert not DISPATCH.fullmatch(symbol + "x")
        setter_owner = "gw2_rebuild::graphwar_mode_manager::GraphwarModeManager"
        old = setter_owner + "::set_axis_mode"
        new = f"<{setter_owner}>::set_axis_mode"
        noise = [(1, old.replace("gw2_rebuild", "other_crate")), (2, "prefix" + new)]
        assert not arm_setters(noise, "axis")
        assert arm_setters(noise + [(3, old)], "axis") == {3}
        assert arm_setters(noise + [(4, new)], "axis") == {4}
        reject(
            "two legacy setters",
            "ambiguous ARM64 setter",
            lambda: arm_setters([(1, old), (2, old)], "axis"),
        )
        reject(
            "mixed setter spellings",
            "ambiguous ARM64 setter",
            lambda: arm_setters([(1, old), (1, new)], "axis"),
        )
        reject("wrong symbol", "function", lambda: parse_dump(dump, symbol + "x"))
        reject(
            "duplicate phase",
            "phase order",
            lambda: parse_dump(dump.replace("IR Dump After", "IR Dump Before"), symbol),
        )
        for tag, (bb, ir) in blocks.items():
            start = f"bb.{bb} (%ir-block.{ir}):"
            left, first, second = dump.split(start)
            pre = first.split("\n\n", 1)[0]
            post = second.split("\n\n", 1)[0]
            unchanged = left + start + first + start + pre + second[len(post) :]
            reject(
                f"no swap {tag}",
                "scheduler order",
                lambda: parse_dump(unchanged, symbol),
            )
            altered = bytearray(out[tag])
            altered[20] ^= 1
            reject(
                f"changed store {tag}",
                "instruction deltas",
                lambda: compare(orig[tag], altered),
            )


if __name__ == "__main__":
    main()
