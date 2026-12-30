"""Compare long-press scaling and six TimeProbe constructors per library.

Run at the repository root. With --check the pinned original libraries are
mandatory. Each optional candidate reports its own order and arithmetic.
The strict switches also require the corresponding original code shape.
S, N and F denote seconds, nanoseconds and the always-print flag.
"""

from pathlib import Path
from hashlib import sha256
import argparse
import math
import re
import struct
from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.x86 import X86_REG_RIP, X86_OP_MEM, X86_OP_IMM
from replay_clock_operators import normalized, Elf, LINUX, STD
from win_names import PE
from time_probe_sites import (
    PROCESSES,
    CALLERS,
    INLINE,
    ELAPSED_SLOT,
    THRESHOLD_BYTES,
    NOW_SLOT,
)

STD_PATH = Path(
    ".reference/rust-1.96-comparison/rustup/toolchains/1.96.0-x86_64-unknown-linux-gnu/lib/rustlib/x86_64-unknown-linux-gnu/lib/libstd-46ee58edabb6fcaa.so"
)
MODULES = {
    entry: label.split("/")[1].split(".")[0]
    for entry, (_, _, label) in PROCESSES.items()
}
API = [
    "get_parent",
    "get_position",
    "get_size",
    "window_get_size_full",
    "get_global_position",
    "draw_arc_full",
]
ORIG = {
    0x4D8100: "draw",
    **MODULES,
    **dict.fromkeys(CALLERS, "glue"),
    **dict(zip([0x8AE770, 0x890E40, 0x8925F0, 0x89DA80, 0x8920E0, 0x8ABCA0], API)),
    0x8F3A20: "elapsed",
    0x8F39D0: "duration_since",
    0x90CDD0: "sub",
    0x8F3A10: "now",
}


def label(s):
    if not s.startswith(("_R", "_ZN")):
        return
    s = re.sub(r"17h[0-9a-f]{16}E$", "", s)
    if re.fullmatch(
        r"_RNvMNtCs\w+_3std4timeNtB2_7Instant(7elapsed|3now|14duration_since)", s
    ):
        return s.split("Instant")[1].lstrip("0123456789")
    if "_3std4time" in s and "7Instant" in s and s.endswith("3Sub3sub"):
        return "sub"
    if "godot_core" in s:
        for name in API:
            if s.endswith(str(len(name)) + name):
                return name
    if not ("graphwarrust" in s or "gw2_rebuild" in s):
        return
    if "GraphwarLongPressAnimation" in s and s.endswith("4draw"):
        return "draw"
    if "time_probe" in s and "TimeProbe" in s:
        if "drop_in_place" in s or "drop_glue" in s:
            return "glue"
        if s.endswith("4drop"):
            return "drop"
    if s.endswith("7process"):
        for m in MODULES.values():
            if m in s:
                return m


def raw_symbols(im):
    """Stream ELF64/COFF names in process. PE addresses are RVAs throughout."""
    buf = im.data
    if isinstance(im, PE):
        text = im.sec(".text")
        pos = im.ptrsym
        strings = pos + 18 * im.nsym
        while pos < strings:
            zero, off, value, section, _, _, aux = struct.unpack_from(
                "<IIIhHBB", buf, pos
            )
            pos += 18 * (1 + aux)
            if section == text["idx"] and not zero:
                yield text["vaddr"] + value, im.cstring(strings + off)
        return
    start = struct.unpack_from("<Q", buf, 40)[0]
    size, count = struct.unpack_from("<HH", buf, 58)
    for i in range(count):
        _, kind, _, _, begin, length, link = struct.unpack_from(
            "<IIQQQQI", buf, start + i * size
        )
        if kind not in (2, 11):
            continue
        strings = struct.unpack_from("<Q", buf, start + link * size + 24)[0]
        for pos in range(begin, begin + length, 24):
            off, info, _, section, va = struct.unpack_from("<IBBHQ", buf, pos)
            if section and info & 15 == 2:
                s = strings + off
                yield va, buf[s : buf.index(b"\0", s)].decode("ascii", "replace")


INPUTS = (
    ("linux", ".reference/game/libgraphwarrust.so", LINUX),
    (
        "arm",
        ".reference/steam/android-2.0.60/libgraphwarrust.so",
        "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    ),
    (
        "win",
        ".reference/windows/graphwarrust-2.0.60.dll",
        "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
    ),
)


def symbols(im):
    return {a: name for a, raw in raw_symbols(im) if (name := label(raw))}


def unique(names, tag):
    matches = [a for a, n in names.items() if n == tag]
    assert len(matches) == 1, (tag, matches)
    return matches[0]


def std_signature(im, names):
    """Mask only two rel32 call operands in elapsed. Verify both destinations separately."""

    def edges(name):
        entry = unique(names, name)
        return [
            i.operands[0].imm
            for i in im.dis(entry, im.func_of(entry)[1] - entry)
            if i.mnemonic in ("call", "jmp")
        ]

    elapsed = normalized(im, unique(names, "elapsed"))
    assert len(elapsed[0]) == 83 and elapsed[1] == [18, 55]
    assert edges("elapsed") == edges("now") + edges("duration_since")
    assert edges("duration_since") == edges("sub") and len(set(edges("elapsed"))) == 2
    alternatives = [
        normalized(im, unique(names, alt)) for alt in ("duration_since", "sub")
    ]
    assert elapsed not in alternatives and alternatives[0] != alternatives[1]
    print(
        f"  elapsed={unique(names, 'elapsed'):#x} 83 B rel32=[18,55]",
        "targets=" + ",".join(map(hex, edges("elapsed"))),
    )
    return elapsed, alternatives


def target(i, im):
    if i.mnemonic == "bl":
        return i.operands[0].imm
    if i.mnemonic == "call":
        op = i.operands[0]
        if op.type == X86_OP_IMM:
            return op.imm
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            slot = i.address + i.size + i.disp
            if isinstance(im, PE):
                return (im.u64(slot + im.image_base) or 0) - im.image_base
            return im.deref(slot)


def linux_controls(im):
    assert target(next(im.dis(0x3C262F, 5)), im) == 0x4EB9D0
    got = next(im.dis(0x3C30C1, 6))
    assert got.address + got.size + got.disp == 0x9BAC98 and target(got, im) == 0x3C2530
    # Change just the call operand in a six-byte scratch buffer, leaving the ELF intact.
    for pc in (0x4D83A5, 0x501D5E):
        raw = im.read(pc, 6)
        assert raw[:2] == b"\xff\x15"
        for slot, alternative in ((0x9BC6B8, "duration_since"), (0x9BAF28, "sub")):
            sample = raw[:2] + struct.pack("<i", slot - pc - 6)
            changed = next(im.md.disasm(sample, pc))
            assert ORIG[target(changed, im)] == alternative != "elapsed"


def init(code, j, arm, length):
    """Return stack offset of the probe, field store order and PCs just after now()."""
    stores = {}
    window = code[j + 1 : j + 16]
    for i in window:
        if i.mnemonic in ("call", "bl", "jmp", "b") or i.mnemonic.startswith("b."):
            break
        if arm:
            if "[sp" not in i.op_str or not i.mnemonic.startswith("st"):
                continue
            dst = i.operands[-1].mem.disp
            if i.mnemonic == "stp" and i.op_str.startswith(("x8, x0,", "x9, x0,")):
                length_reg = "w" + i.op_str[1]
                stores["S"] = (dst + 8, i.address)
            elif i.mnemonic == "str" and i.op_str.startswith("w1,"):
                stores["N"] = (dst, i.address)
            elif i.mnemonic == "strb" and i.op_str.startswith("wzr,"):
                stores["F"] = (dst, i.address)
        elif i.mnemonic == "mov" and "[rsp" in i.op_str:
            op, src = i.operands
            if op.type != X86_OP_MEM:
                continue
            value = (op.mem.disp, i.address)
            if op.size == 8 and i.op_str.endswith(", rax"):
                stores["S"] = value
            if op.size == 4 and i.op_str.endswith(", edx"):
                stores["N"] = value
            if op.size == 1 and src.type == X86_OP_IMM and src.imm == 0:
                stores["F"] = value
        if len(stores) == 3:
            break
    assert len(stores) == 3, (hex(code[j].address), stores)
    stack = stores["S"][0] - 24
    assert stack >= 0 and stores["N"][0] == stack + 32 and stores["F"][0] == stack + 40
    if arm:
        writers = [
            i
            for i in window
            if i.address < stores["S"][1]
            and length_reg
            in {
                i.reg_name(r).replace("x", "w")
                for r in i.regs_access()[1]
                if i.reg_name(r)
            }
        ]
        assert writers and writers[-1].mnemonic == "mov"
        assert writers[-1].op_str == f"{length_reg}, #{length:#x}"
    else:
        assert {
            i.operands[0].mem.disp
            for i in window
            if i.mnemonic == "mov"
            and i.op_str.startswith("qword ptr [rsp")
            and i.operands[1].type == X86_OP_IMM
            and i.operands[1].imm == length
        } >= {stack, stack + 16}
    return stack, "".join(stores), [pc for _, pc in stores.values()]


def report(code, j, arm, pe, stack, im):
    """Tie elapsed to the flag and the 5 ms threshold, even with multiple exits."""
    after = code[j + 1 : j + 16]
    flag = (stack or 0) + 40
    if arm:
        load, page, literal = after[4], after[10], after[11]
        assert load.mnemonic == "ldrb" and load.operands[1].mem.disp == flag
        assert ("[sp" in load.op_str) == (stack is not None)
        assert page.mnemonic == "adrp" and literal.mnemonic == "ldr"
        assert page.operands[0].reg == literal.operands[1].mem.base
        assert [i.mnemonic for i in after[12:14]] == ["fcmp", "b.le"]
        addr = page.operands[1].imm + literal.operands[1].mem.disp
        if stack is None:
            assert code[j - 1].op_str == "x0, x0, #0x18"
    else:
        test, compare = after[11], after[13]
        assert test.mnemonic == "cmp" and test.operands[0].size == 1
        assert test.operands[0].mem.disp == flag and ("[rsp" in test.op_str) == (
            stack is not None
        )
        assert (
            compare.mnemonic == "ucomisd"
            and compare.operands[1].mem.base == X86_REG_RIP
        )
        assert after[14].mnemonic in ("jbe", "ja")
        addr = (
            compare.address + compare.size + compare.disp + (im.image_base if pe else 0)
        )
        if stack is None:
            assert code[j - 1].op_str == ("rcx, 0x18" if pe else "rdi, 0x18")
    assert im.read(addr, 8) == THRESHOLD_BYTES, hex(addr)


def angle(code, arm, im):
    """Observe only the two scale forms seen next to the clock read."""
    if arm:
        ops = [
            i
            for i in code
            if i.mnemonic in ("fadd", "fmul") and i.op_str.startswith("d")
        ]
        scale = [i for i in ops if i.mnemonic == "fadd" and i.op_str == "d0, d0, d0"]
        if scale:
            assert len(scale) == 2
        else:
            assert any(
                i.mnemonic == "fmov" and i.op_str.endswith("#4.00000000") for i in code
            )
            scale = [
                i for i in ops if i.mnemonic == "fmul" and i.op_str.startswith("d0,")
            ]
            assert len(scale) == 1
        last = ops[-1]
        assert last.mnemonic == "fmul"
        reg = last.operands[2].reg
        literal = next(
            i
            for i in reversed(code)
            if i.address < last.address
            and i.mnemonic == "ldr"
            and i.operands[0].reg == reg
        )
        page = next(
            i
            for i in reversed(code)
            if i.address < literal.address
            and i.mnemonic == "adrp"
            and i.operands[0].reg == literal.operands[1].mem.base
        )
        pi = im.read(page.operands[1].imm + literal.operands[1].mem.disp, 8)
    else:
        ops = [i for i in code if i.mnemonic in ("addsd", "mulsd")]
        scale = [
            i
            for i in ops
            if i.mnemonic == "addsd" and i.operands[0].reg == i.operands[1].reg
        ]

        def literal(i):
            assert i.mnemonic == "mulsd" and i.operands[1].mem.base == X86_REG_RIP
            return im.read(
                i.address + i.size + i.disp + getattr(im, "image_base", 0), 8
            )

        if scale:
            assert len(scale) == 2 and scale == ops[-3:-1]
        else:
            assert literal(ops[-2]) == struct.pack("<d", 4.0)
            scale = [ops[-2]]
        pi = literal(ops[-1])
    assert pi == struct.pack("<d", math.pi)
    assert len(scale) in (1, 2)
    print(
        "  scale",
        *(f"{i.mnemonic}@{i.address:#x}" for i in scale),
        f"pi@{ops[-1].address:#x}",
    )
    return len(scale) == 2


def pcs(items):
    return ",".join(map(hex, items)) or "-"


def inspect(key, path, pin, std):
    arm, pe = key.startswith("arm"), key.startswith("win")
    im = PE(path) if pe else Elf(path)
    digest = sha256(im.data).hexdigest()
    print(key, path, digest)
    assert pin is None or digest == pin, key
    if pe:
        assert im.machine == 0x8664
    else:
        assert struct.unpack_from("<H", im.data, 18)[0] == (183 if arm else 62)
    base = im.image_base if pe else 0
    end = dict(im.pdata_funcs() if pe else im.fde_table())
    names = ORIG if key == "linux" else symbols(im)
    if key == "linux":
        linux_controls(im)
        assert im.deref(ELAPSED_SLOT) == 0x8F3A20
        assert im.deref(NOW_SLOT) == 0x8F3A10 and std_signature(im, names) == std
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    elapsed = unique(names, "elapsed")
    now = unique(names, "now")
    print(f"  Instant::elapsed={elapsed:#x} now={now:#x}")

    def scan(a):
        code = list(md.disasm(im.read(base + a, end[a] - a), a))
        assert code and code[-1].address + code[-1].size == end[a], hex(a)
        calls = {j: t for j, i in enumerate(code) if (t := target(i, im)) in names}
        if key == "linux":
            for j, t in calls.items():
                if t in (elapsed, now):
                    i = code[j]
                    assert i.size == 6 and i.address + i.size + i.disp == (
                        ELAPSED_SLOT if t == elapsed else NOW_SLOT
                    )
        return code, calls

    draw = unique(names, "draw")
    code, calls = scan(draw)
    order = [names[t] for t in calls.values()]
    assert order == [API[0], API[1], API[0], *API[2:5], "elapsed", API[5], API[5]], (
        order
    )
    j, arc, _ = [j for j, t in calls.items() if names[t] in ("elapsed", API[5])]
    print(f"  draw={draw:#x} elapsed@{code[j].address:#x}")
    if key == "linux":
        assert code[j].address == 0x4D83A5
    doubles = angle(code[j + 1 : arc], arm, im)
    direct, inline, matches = {}, {}, 0
    for a, role in sorted(names.items()):
        if role not in ("glue", "drop"):
            continue
        code, calls = scan(a)
        [j] = [j for j, t in calls.items() if t == elapsed]
        report(code, j, arm, pe, None, im)
        print(f"  {role}={a:#x} elapsed@{code[j].address:#x}")
        if role == "glue":
            direct[a] = {}
        if key == "linux":
            assert code[j].address == a + 14
    assert direct
    for orig, module in MODULES.items():
        a = unique(names, module)
        code, calls = scan(a)
        j = next(j for j, t in calls.items() if t == now)
        ready, off, text = PROCESSES[orig]
        stack, order, stores = init(code, j, arm, len(text))
        if key == "linux":
            assert (
                stack == off
                and next(i for i in code if i.address == stores[-1]).size + stores[-1]
                == ready
            )
        target_order = "SFN" if arm and orig == 0x4588D0 else "FSN"
        matches += order == target_order
        if pin:
            assert order == target_order, (key, module, order, target_order)
        rows, outs = [], []
        for k, t in calls.items():
            if t == elapsed:
                report(code, k, arm, pe, stack, im)
                rows.append(code[k].address)
            elif t in direct:
                direct[t][code[k].address] = a
                outs.append(f"{code[k].address:#x}->{t:#x}")
        assert rows or outs, module
        if rows:
            inline[a] = rows
        print(
            f"  {module}@{a:#x} now@{code[j].address:#x} stack={stack:#x} {order}={pcs(stores)}",
            f"inline={pcs(rows)} glue={','.join(outs) or '-'}",
        )
    if key == "linux":
        assert direct == CALLERS and inline == {a: [site] for a, site in INLINE.items()}
    if pin:
        assert doubles, key
    print(
        f"  matches original field order {matches}/6, standalone glue {len(direct)},",
        f"glue calls {sum(map(len, direct.values()))}, inline sites {sum(map(len, inline.values()))}",
    )
    return matches, doubles


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--candidate", nargs=2, action="append", metavar=("linux|arm|win", "PATH")
    )
    p.add_argument("--require-order", action="store_true")
    p.add_argument("--require-doubles", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("Python assertions required")
    if (args.require_order or args.require_doubles) and not args.candidate:
        p.error("strict gates require --candidate")
    lib = Elf(STD_PATH)
    assert sha256(lib.data).hexdigest() == STD
    print("std 1.96.0", STD)
    std = std_signature(lib, symbols(lib))
    del lib
    for row in INPUTS:
        inspect(*row, std)
    for key, path in args.candidate or ():
        if key not in ("linux", "arm", "win"):
            p.error("candidate target must be linux, arm or win")
        matches, doubles = inspect(key + "-candidate", path, None, std)
        if args.require_order and matches != 6:
            raise SystemExit("candidate field order differs")
        if args.require_doubles and not doubles:
            raise SystemExit("candidate scale differs")
    print("Static fixture checks complete.")


if __name__ == "__main__":
    main()
