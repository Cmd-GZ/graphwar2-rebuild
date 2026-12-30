"""Static comparison of Windows position clears with the 2.0.60 retry loop.

Run from the repository root. Only the six specified Windows DLLs and the
2.0.60 Linux ELF are opened. No image is executed. All addresses are image VAs.
"""

import argparse
import re
import struct
from hashlib import sha256

import capstone as cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from desktop_history import releases, release_path, RUST
from loc_xrefs import Elf, parse_eh_frame
from win_names import PE

WINDOWS = ("w53a", "w53b", "w54", "w56", "w57", "w60")
GEN = "_ZN12graphwarrust24graphwar_level_generator22GraphwarLevelGenerator"
POS = "_ZN12graphwarrust26graphwar_plane_pos_manager23GraphwarPlanePosManager"
PFILE = b"src/graphwar_plane_pos_manager.rs"
GFILE = b"src/graphwar_level_generator.rs"
UNWRAP = b"called `Result::unwrap()` on an `Err` value"
EXPECTED = {
    "manager": (
        350,
        98,
        13,
        "56c1e8257ab3ae25d109dbdcd96563f1ff732acbf6ca3373451fdf6fa1c34f75",
    ),
    "generator": (
        1949,
        484,
        55,
        "708ebc32565e7d1273523f8ef25fd53e54b589acabc7bb5bd5bd24eed17ea550",
    ),
}


def check(condition, label):
    if not condition:
        raise AssertionError(label)


def coff(pe):
    """Stream .text COFF records, including static function names."""
    sym = pe.ptrsym
    string_table = sym + 18 * pe.nsym
    sec = pe.sec(".text")
    while sym < string_table:
        name, value, scn, _, _, aux = struct.unpack_from("<8sIhHBB", pe.data, sym)
        sym += (aux + 1) * 18
        if scn != sec["idx"]:
            continue
        if name.startswith(bytes(4)):
            name = pe.cstring(string_table + int.from_bytes(name[4:], "little"))
        else:
            name = name.rstrip(b"\0").decode("latin1")
        if (
            "graphwarrust" in name
            or "result13unwrap_failed" in name
            or name == "memset"
        ):
            yield pe.image_base + sec["vaddr"] + value, name


def decode(data, a):
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    ins = {i.address - a: i for i in md.disasm(data, a)}
    check(sum(i.size for i in ins.values()) == len(data), "incomplete decode")
    return ins


def normalized(data, a, ins):
    """Keep local branches, constants, register encodings and stack offsets."""
    buf = bytearray(data)
    masks = 0
    for off, i in ins.items():
        for op in i.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                pos, size = off + i.disp_offset, i.disp_size
            elif (
                op.type == X86_OP_IMM
                and (i.mnemonic == "call" or i.mnemonic.startswith("j"))
                and not a <= op.imm < a + len(data)
            ):
                pos, size = off + i.imm_offset, i.imm_size
            else:
                continue
            check(size == 4, "unexpected relative field")
            buf[pos : pos + size] = bytes(size)
            masks += 1
    return len(buf), len(ins), masks, sha256(buf).hexdigest()


def rip(i):
    [op] = [o for o in i.operands if o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP]
    return i.address + i.size + op.mem.disp


def direct(i):
    check(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM, "direct call")
    return i.operands[0].imm


def location(img, rel, slot):
    length, line, col = struct.unpack("<QII", img.read(slot + 8, 16))
    check(0 < length < 128, "path length")
    return img.read(rel[slot], length), line, col


def table_ops(ins, role):
    """Compare the actual reset from the empty test through both metadata stores.

    Use instruction indices for branch destinations and register roles for the
    mutex/Arc and bucket mask. Linux uses the SysV memset argument registers.
    The caller independently checks the real memset destination in each image.
    """
    lo, hi, arc, mask = {
        "manager": (0x46, 0x8F, "rbx", "r15"),
        "generator": (0x148, 0x19E, "rsi", "rbx"),
        "linux": (0x466E92, 0x466EEE, "rbp", "r14"),
    }[role]
    body = [i for off, i in ins.items() if lo <= off <= hi and i.mnemonic != "nop"]
    labels = {i.address: j for j, i in enumerate(body)}
    rows = []
    for i in body[:-1]:
        operands = i.op_str.replace(arc, "ARC").replace(mask, "MASK")
        if i.mnemonic.startswith("j"):
            operands = str(labels[i.operands[0].imm])
        elif i.mnemonic == "call":
            operands = "memset"
        elif role == "linux":
            operands = (
                operands.replace("rdi,", "rcx,")
                .replace("rdx,", "r8,")
                .replace("esi,", "dl,")
            )
        rows.append((i.mnemonic, operands))
    check(len(rows) == 20, "table instruction count")
    return rows


def validate(pe, rel, names, role, data, a):
    ins = decode(data, a)
    check(normalized(data, a, ins) == EXPECTED[role], "instruction fingerprint")
    manager = role == "manager"
    # Compare actual targets as well as masked machine code.
    fill, site, panic = (0x60, 0xEC, 0x110) if manager else (0x162, 0x4F4, 0x518)
    src_offset = 0xB if manager else 0x106
    source = "rbx, qword ptr [rcx + 0x10]" if manager else "rsi, qword ptr [r13 + 0x28]"
    check(ins[src_offset].op_str == source, "position Arc field")
    check(names[direct(ins[fill])] == "memset", "memset target")
    slot = rip(ins[site])
    check(location(pe, rel, slot) == (PFILE, 124, 26), "position Location")
    check(pe.read(rip(ins[site + 12]), len(UNWRAP)) == UNWRAP, "unwrap message")
    check(
        names[direct(ins[panic])].endswith("4core6result13unwrap_failed"),
        "unwrap_failed",
    )
    if not manager:
        for offset in (0xDD, 0x1E9, 0x2D9):
            check(
                "GraphwarModuleContainer13get_module_wk" in names[direct(ins[offset])],
                "module lookup",
            )
        for offset in (0x27C, 0x36C):
            check(
                names[direct(ins[offset])].startswith(GEN + "12place_entity17h"),
                "place entity",
            )
        check(
            "GraphwarEventQueue11send_buffer" in names[direct(ins[0x446])],
            "buffer send",
        )
        for off, line, col in (
            (0x4D0, 174, 108),
            (0x4D9, 175, 21),
            (0x51F, 184, 111),
            (0x528, 185, 47),
            (0x536, 196, 109),
            (0x544, 197, 45),
            (0x552, 54, 30),
            (0x55B, 49, 26),
            (0x564, 86, 26),
            (0x56D, 87, 26),
        ):
            check(
                location(pe, rel, rip(ins[off])) == (GFILE, line, col),
                ("generator Location", off),
            )
    return slot, direct(ins[fill]), table_ops(ins, role)


def references(pe, rel, place, g, m, slot):
    """Exhaustive candidate bytes for E8/E9 rel32 and RIP LEA, plus DIR64 values."""
    text = pe.sec(".text")
    start = text["rawptr"]
    bias = pe.image_base + text["vaddr"] - start
    end = start + text["vsize"]
    calls, loc_refs = set(), set()
    for hit in re.compile(rb"[\xe8\xe9\x8d]").finditer(pe.data, start, end):
        pos = hit.start()
        lea = pe.data[pos] == 0x8D
        if lea and pe.data[pos + 1] & 0xC7 != 5:
            continue
        after = pos + 5 + int(lea)
        target = bias + after + struct.unpack_from("<i", pe.data, after - 4)[0]
        if target == place and pe.data[pos] == 0xE8:
            calls.add(bias + pos)
        if target == slot and lea:
            loc_refs.add(bias + pos - 1)  # REX prefix at confirmed locations
        if target == m:
            raise AssertionError(
                ("candidate xref to standalone method", hex(bias + pos))
            )
    check(calls == {g + 0x27C, g + 0x36C}, "positive E8 controls")
    check(loc_refs == {g + 0x4F4} | ({m + 0xEC} if m else set()), "Location LEAs")
    check(slot in rel and m not in rel.values(), "DIR64 controls")


def negative(pe, rel, names, data, g, place):
    """Show why comparing normalized bytes alone cannot establish equivalence."""
    ins = decode(data, g)
    for kind, off, target in (
        ("memset target", 0x162, place),
        ("position Location", 0x4F4, rip(ins[0x4D9])),
        ("instruction fingerprint", 0x15C, None),
    ):
        trial = bytearray(data)
        if target:
            i = ins[off]
            struct.pack_into("<i", trial, off + i.size - 4, target - i.address - i.size)
        else:
            # mask + 17 would become mask + 16, leaving one control byte intact.
            check(trial[off + 3] == 17, "negative placement")
            trial[off + 3] = 16
        try:
            validate(pe, rel, names, "generator", bytes(trial), g)
        except AssertionError as exc:
            check(str(exc) == kind, (kind, exc))
            continue
        raise AssertionError(("negative control accepted", kind))


def position_reader(data, a):
    """Corroborate the shared table offsets in the named ID iterator."""
    ins = decode(data, a)
    [reg] = [
        i.op_str.split(",")[0]
        for off, i in ins.items()
        if off < 0x20
        and i.mnemonic == "mov"
        and i.op_str.endswith("qword ptr [rdx + 0x10]")
    ]
    check(
        any(
            i.mnemonic == "lock cmpxchg" and i.op_str == f"byte ptr [{reg} + 0x10], cl"
            for i in ins.values()
        ),
        "position lock",
    )
    for dist in (0x18, 0x30):
        check(
            any(
                i.mnemonic == "mov"
                and i.op_str.endswith(f"qword ptr [{reg} + {dist:#x}]")
                for i in ins.values()
            ),
            ("position table field", dist),
        )


def windows(row, run_negative, linux_table):
    ver, manifest = row["build"][1:], row["manifest"]
    pe = PE(release_path(row, RUST))
    check(
        sha256(pe.data).hexdigest() == row["rust_sha256"]
        and pe.image_base == 0x180000000,
        "PE identity",
    )
    names = dict(coff(pe))
    rel = {s: pe.u64(s) for t, s in pe.relocs() if t == 10}
    ends = {pe.image_base + b: pe.image_base + e for b, e in pe.pdata_funcs()}

    def method(prefix):
        return [
            a
            for a, name in names.items()
            if re.fullmatch(prefix + "17h[0-9a-f]{16}E", name)
        ]

    [g] = method(GEN + "21generate_level_custom")
    [place] = method(GEN + "12place_entity")
    [reader] = method(POS + "17get_all_positions")
    position_reader(pe.read(reader, ends[reader] - reader), reader)
    matches = method(POS + "19clear_all_positions")
    check(
        len(matches) == pe.data.count(b"clear_all_positions") == int(ver != "60"),
        "old COFF name",
    )
    m = matches[0] if matches else None
    data = pe.read(g, ends[g] - g)
    pair = validate(pe, rel, names, "generator", data, g)
    check(pair[2] == linux_table, "same table operations as Linux")
    if m:
        check(
            validate(pe, rel, names, "manager", pe.read(m, ends[m] - m), m) == pair,
            "shared Location, memset and table operations",
        )
    references(pe, rel, place, g, m, pair[0])
    if ver == "60" and run_negative:
        negative(pe, rel, names, data, g, place)
    print(
        "win/" + ver,
        manifest,
        hex(m) if m else "-",
        hex(g),
        hex(g + 0x162),
        hex(pair[0]),
        sep="\t",
    )


def linux(row):
    elf = Elf(release_path(row, RUST))
    check(sha256(elf.data).hexdigest() == row["rust_sha256"], "Linux identity")
    rel = elf.relative_relocs()
    positive = decode(elf.read(0x3C30C1, 6), 0x3C30C1)[0]
    check(
        positive.mnemonic == "call"
        and rip(positive) == 0x9BAC98
        and rel[0x9BAC98] == 0x3C2530,
        "known Linux GOT call",
    )
    eh = elf.sec(".eh_frame")
    sizes = dict(parse_eh_frame(elf.read(eh["addr"], eh["size"]), eh["addr"]))
    g = 0x466D20
    check(g + sizes[g] == 0x467526, "generator FDE")
    ins = {g + off: i for off, i in decode(elf.read(g, sizes[g]), g).items()}
    for at, target in (
        (0x466E20, 0x46C9E0),
        (0x466F3C, 0x46E580),
        (0x467059, 0x46EE00),
        (0x466FE1, 0x465A70),
        (0x4670F1, 0x465A70),
    ):
        check(direct(ins[at]) == target, ("Linux call", hex(at)))
    for at, expected in (
        (0x466E10, "cmp dword ptr [rsp + 0x44], 5"),
        (0x466E15, "je 0x466d90"),
        (0x466E42, "mov qword ptr [r12 + 0x10], 0xffffffffffffffff"),
        (0x466E4B, "mov rbp, qword ptr [r12 + 0x28]"),
        (0x466E5B, "lock cmpxchg dword ptr [rbp + 0x10], ecx"),
        (0x466E86, "movzx eax, byte ptr [rbp + 0x14]"),
        (0x466E8C, "jne 0x467278"),
        (0x466E92, "cmp qword ptr [rbp + 0x30], 0"),
        (0x466E97, "je 0x466eee"),
        (0x466E99, "mov r14, qword ptr [rbp + 0x20]"),
        (0x466EA0, "je 0x466ee0"),
        (0x466EA2, "mov rdi, qword ptr [rbp + 0x18]"),
        (0x466EA6, "lea rdx, [r14 + 0x11]"),
        (0x466EAA, "mov esi, 0xff"),
        (0x466EB5, "lea rax, [r14 + 1]"),
        (0x466EB9, "mov rcx, rax"),
        (0x466EBC, "shr rcx, 3"),
        (0x466EC0, "and rax, 0xfffffffffffffff8"),
        (0x466EC4, "sub rax, rcx"),
        (0x466EC7, "cmp r14, 8"),
        (0x466ECB, "cmovb rax, r14"),
        (0x466EE0, "xor eax, eax"),
        (0x466EE2, "mov qword ptr [rbp + 0x30], 0"),
        (0x466EEA, "mov qword ptr [rbp + 0x28], rax"),
        (0x466F12, "xchg dword ptr [rbx], eax"),
        (0x466F1D, "inc qword ptr [r12 + 0x10]"),
        (0x466F27, "dec qword ptr [rax]"),
        (0x467170, "je 0x466e10"),
    ):
        check(
            ins[at].mnemonic + " " + ins[at].op_str == expected, ("Linux op", hex(at))
        )
    slot = rip(ins[0x467290])
    check(
        slot == 0x952B10 and location(elf, rel, slot) == (PFILE, 124, 26),
        "Linux position Location",
    )
    check(elf.read(rip(ins[0x467282]), len(UNWRAP)) == UNWRAP, "Linux unwrap text")
    check(rel[rip(ins[0x4672A1])] == 0x925430, "Linux unwrap target")
    fill = rip(ins[0x466EAF])
    reloc = elf.sec(".rela.dyn")
    sym, strings = elf.sec(".dynsym"), elf.sec(".dynstr")
    [(info, addend)] = [
        (info, addend)
        for addr, info, addend in struct.iter_unpack(
            "<QQq", elf.read(reloc["addr"], reloc["size"])
        )
        if addr == fill
    ]
    delta = elf.u32(sym["addr"] + (info >> 32) * sym["entsize"])
    check(
        (fill, info & 0xFFFFFFFF, addend, elf.read(strings["addr"] + delta, 7))
        == (0x9BAD08, 6, 0, b"memset\0"),
        "Linux memset import",
    )
    print("linux/60", row["manifest"], "-", hex(g), "0x466eaf", hex(slot), sep="\t")
    return table_ops(ins, "linux")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--negative", action="store_true", help="mutate copies of PE code in memory"
    )
    args = parser.parse_args()
    print(
        "build\tmanifest\tclear_symbol\tgenerator\tinline_memset_call\tlocation_124_26"
    )
    catalog = releases()
    linux_table = linux(catalog["l60"])
    for row in WINDOWS:
        windows(catalog[row], args.negative, linux_table)
    print(
        "PASS: six generators, five named methods, one Linux loop"
        + (", three controls rejected" if args.negative else "")
    )


if __name__ == "__main__":
    main()
