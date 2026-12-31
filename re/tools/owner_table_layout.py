"""Verify all six player source positions and the two ARM64 callback bodies."""

from struct import pack, unpack
from argparse import ArgumentParser
from itertools import chain
from pathlib import Path
from itch_reference import require
from naming_android import plt_imports
from opening_action_layout import symbols, field, check_bindings
from opening_history import AND, Elf64
from queue_publication import disassembler
from owner_table_history import SRC, Trace, load, HIGH

SITES = {
    "sender": {53: (91, 30)},
    "handler": {46: "event", 68: None, 70: (124, 18), 74: (120, 42)},
}
SHAPES = {"sender": (60, 3), "handler": (93, 9)}
LOCATIONS = [(36, 24), (66, 26), (74, 39), (91, 30), (120, 42), (124, 18)]
OLD = [(45, 17), (77, 14), (88, 18), (99, 13), (107, 18), (124, 39)]


def locations(elf, u, source=SRC):
    section = elf.sec(".data.rel.ro")
    raw = u.mem_read(section["addr"], section["size"])
    result = []
    for pos in range(0, len(raw) - 23, 8):
        if raw[pos + 8 : pos + 16] != pack("<Q", len(source)):
            continue
        a, _, line, col = unpack("<QQII", raw[pos : pos + 24])
        if (
            any(lo <= a <= hi - len(source) + 1 for lo, hi, _ in u.mem_regions())
            and bytes(u.mem_read(a, len(source))) == source
        ):
            result.append((line, col))
    return sorted(result)


def event_constant(u, code):
    page, load = code[46], code[49]
    mem = load.operands[1].mem
    require(
        page.mnemonic == "adrp"
        and load.mnemonic == "ldr"
        and load.reg_name(load.operands[0].reg) == "q0"
        and mem.base == page.operands[0].reg
        and not mem.index,
        "literal registers",
    )
    require(
        bytes(u.mem_read(page.operands[1].imm + mem.disp, 16))
        == pack("<QQ", HIGH + 6, HIGH),
        "disconnect event tag and reason",
    )


def linked(u, code, i, site):
    page, offset = code[i : i + 2]
    reg = page.operands[0].reg
    x, y, z = offset.operands
    require(
        page.mnemonic == "adrp"
        and offset.mnemonic == "add"
        and reg == x.reg == y.reg
        and not z.shift.value,
        "page/offset",
    )
    pc = page.operands[1].imm + z.imm
    if site is None:
        n = code[i + 4]
        require(
            (n.mnemonic, n.op_str) == ("mov", "w1, #0xe")
            and bytes(u.mem_read(pc, 14)) == b"explicit panic",
            "panic text",
        )
    else:
        line, column = site
        require(field(u, pc) == (SRC.decode(), line, column), "source location")


def projection(img, addr, n, symbols_by_pc, role, inline):
    code = list(disassembler(img).disasm(img.vm.mem_read(addr, n), addr))
    require(len(code) * 4 == n, "truncated method")
    raw = [int.from_bytes(op.bytes, "little") for op in code]
    words = raw.copy()
    calls = []
    sites = SITES[role].copy()
    if inline and role == "handler":
        sites[74] = (118, 42)
    require(
        [i for i, op in enumerate(code) if op.mnemonic == "adrp"] == list(sites),
        (role, "references"),
    )
    for i, op in enumerate(code):
        if i in sites:
            if sites[i] == "event":
                event_constant(img.vm, code)
                words[49] &= ~(0xFFF << 10)
            else:
                linked(img.vm, code, i, sites[i])
                words[i + 1] &= ~(0xFFF << 10)
            words[i] &= 0x9F00001F
        elif op.mnemonic == "bl":
            target = op.operands[0].imm
            names = symbols_by_pc[target]
            require(names, "missing call name")
            calls.append((i, target, names))
            words[i] &= 0xFC000000
    require((len(code), len(calls)) == SHAPES[role], (role, "length or calls"))
    return raw, words, calls


def collect(path):
    img = load(path)
    trace = Trace(img, path)
    elf = Elf64(path)
    inline = path.name == "inline.so"
    expected = LOCATIONS.copy()
    if inline:
        expected[4] = (118, 42)
    require(locations(elf, img.vm) == expected, "player source positions")
    _, names = symbols(path)
    for pc, name in plt_imports(
        elf, [d["name"] for d in elf.symtab(".dynsym")]
    ).items():
        names[pc].add(name)
    methods = {"sender": trace.sender, "handler": trace.handler}
    result = {
        role: projection(img, p, trace.sizes[p], names, role, inline)
        for role, p in methods.items()
    }
    require(
        result["sender"][2][0][1] == result["handler"][2][3][1] == trace.add,
        "queue target",
    )
    return result


def compare(a, b):
    def targets(s):
        return chain.from_iterable(s[k][2] for k in SHAPES)

    require(check_bindings(targets(a), targets(b)) == 8, "call targets")
    stats = {}
    for role in SHAPES:
        old, left, _ = a[role]
        new, right, _ = b[role]
        raw = sum(x == y for x, y in zip(old, new, strict=True))
        diff = [i for i, (x, y) in enumerate(zip(left, right, strict=True)) if x != y]
        stats[role] = (raw, diff)
    return stats


def players(folder):
    reference = collect(AND)
    for mode in ("baseline", "candidate", "units"):
        path = folder / (mode + ".so")
        require(
            locations(Elf64(path), load(path).vm)
            == (OLD if mode == "baseline" else LOCATIONS),
            mode,
        )
    for mode in ("lower", "both", "inline", "alias"):
        stats = compare(reference, collect(folder / (mode + ".so")))
        print(mode, stats, flush=True)
        require(not any(diff for _, diff in stats.values()), "ARM64 layout")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--players", required=True, type=Path)
    players(cli.parse_args().players)
