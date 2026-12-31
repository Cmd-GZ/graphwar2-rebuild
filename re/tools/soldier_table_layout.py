"""Compare the three AArch64 soldier table bodies for the 2.0.60 toolchain.

Check the instruction registers, local branches, source locations, panic text
and call identities before dropping any linked address bits.
"""

from argparse import ArgumentParser
from pathlib import Path
from itertools import chain

from itch_reference import require
from naming_android import plt_imports
from opening_action_layout import symbols, field, check_bindings
from opening_history import AND, body, Elf64
from queue_publication import disassembler
from soldier_table_history import SRC, Trace, load

SITES = {
    "sender": {52: (87, 30)},
    "handler": {18: None, 20: (105, 18)},
    "retain": {103: (99, 42)},
}
SHAPES = {"sender": (59, 3), "handler": (24, 2), "retain": (110, 3)}


def linked(u, code, i, site, shift):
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
        require(field(u, pc) == (SRC.decode(), line + shift, column), "source location")


def projection(img, addr, n, symbols_by_pc, role, shift):
    code = list(disassembler(img).disasm(img.vm.mem_read(addr, n), addr))
    require(len(code) * 4 == n, "truncated method")
    raw = [int.from_bytes(op.bytes, "little") for op in code]
    words = raw.copy()
    calls = []
    sites = SITES[role]
    require(
        [i for i, op in enumerate(code) if op.mnemonic == "adrp"] == list(sites),
        (role, "references"),
    )
    for i, op in enumerate(code):
        if i in sites:
            linked(img.vm, code, i, sites[i], shift)
            words[i] &= 0x9F00001F
            words[i + 1] &= ~(0xFFF << 10)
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
    t = Trace(img, path)
    callee = body(img, t.handler, t.sizes[t.handler])[0][0][1]
    paths = {"sender": t.sender, "handler": t.handler, "retain": callee}
    elf = Elf64(path)
    _, names = symbols(path)
    for pc, name in plt_imports(
        elf, [d["name"] for d in elf.symtab(".dynsym")]
    ).items():
        names[pc].add(name)
    records = {
        k: projection(img, pc, t.sizes[pc], names, k, 0 if path == AND else 10)
        for k, pc in paths.items()
    }
    require(
        records["handler"][2][0][:2] == (14, callee)
        and names[callee] == {"hashbrown::map::HashMap<K,V,S,A>::retain"},
        "retain call",
    )
    require(
        records["sender"][2][0][1] == records["retain"][2][0][1] == t.add,
        "queue target",
    )
    return records


def compare(a, b):
    def targets(s):
        return chain.from_iterable(s[k][2] for k in SHAPES)

    require(check_bindings(targets(a), targets(b)) == 5, "call targets")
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
    for name in ("units", "both", "aliases", "operands", "copy"):
        stats = compare(reference, collect(folder / (name + ".so")))
        expected = {k: [] for k in SHAPES}
        if name == "operands":
            expected["retain"] = [50, 70, 71]
        if name == "copy":
            expected["sender"] = [28, 29, 30, 31, 32]
        require({k: v[1] for k, v in stats.items()} == expected, (name, stats))
        print(name, stats, flush=True)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--players", required=True, type=Path)
    players(cli.parse_args().players)
