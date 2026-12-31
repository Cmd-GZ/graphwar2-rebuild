"""Compare ARM64 instructions and call bindings for the three roster requests."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack
import capstone as cs
from opening_action_layout import check_bindings, field, symbols
from opening_history import AND, extents
from pending_state_history import check_platform, check_producer
from queue_publication import disassembler
from removed_history import loaded, GS
from roster_history import entries, pins
from itch_reference import require


def captures(path, methods):
    img = loaded(path)
    if path != AND:
        check_platform(img, "arm96", path)
        check_producer("arm96", path.read_bytes())
    names = symbols(path)[1]
    sizes = extents(img, path)
    out = {}
    for method, pc in methods(img).items():
        n = sizes[pc]
        ops = list(disassembler(img).disasm(img.vm.mem_read(pc, n), pc))
        require(n == 4 * len(ops), "ARM body")
        out[method] = img, pc, ops, names
    return out


def project(image, expected):
    expected = [(GS.decode(), *loc) if len(loc) == 2 else loc for loc in expected]
    img, pc, ops, names = image
    words = [int.from_bytes(w.bytes, "little") for w in ops]
    calls = []
    locs = []
    for i, w in enumerate(ops):
        if w.mnemonic == "bl":
            target = w.operands[0].imm
            require(names[target], ("callee", hex(target)))
            words[i] &= 0xFC000000
            calls.append((i, target, names[target]))
        elif w.mnemonic == "adrp":
            nxt = ops[i + 1]
            require(
                nxt.mnemonic == "add"
                and nxt.operands[1].reg == w.operands[0].reg
                and nxt.operands[2].type == cs.CS_OP_IMM
                and not nxt.operands[2].shift.value,
                ("address pair", i),
            )
            addr = w.operands[1].imm + nxt.operands[2].imm
            source, line, col = field(img.vm, addr)
            locs.append((i, (source, line, col)))
            words[i] &= 0x9F00001F
            words[i + 1] &= ~(0xFFF << 10)
    require(
        Counter(item for _, item in locs) == Counter(expected),
        ("locations", locs, expected),
    )
    return words, calls, [(i, expected.index(item)) for i, item in locs]


def compare(before, after):
    old, old_calls, old_locs = before
    new, new_calls, new_locs = after
    require(old == new and old_locs == new_locs, "instructions or location order")
    return check_bindings(old_calls, new_calls)


def check_method(reference, player, old_pins, new_pins):
    old = project(reference, old_pins)
    new = project(player, new_pins)
    targets = compare(old, new)
    same = sum(x.bytes == y.bytes for x, y in zip(reference[2], player[2], strict=True))
    digest = sha256(pack("<" + "I" * len(old[0]), *old[0])).hexdigest()
    return len(old[0]), len(old[1]), len(old[2]), targets, same, digest


SIZES = {
    "baseline": (247, 231, 194),
    "candidate": (247, 234, 200),
    "unit7": (247, 234, 199),
    "only": (247, 234, 194),
    "grouped": (339, 234, 199),
    "alias": (247, 234, 200),
    "single": (247, 234, 193),
    "read": (247, 242, 194),
    "short": (247, 234, 200),
    "full": (247, 234, 200),
}


def run(root):
    reference = captures(AND, entries)
    require(
        tuple(len(v[2]) for v in reference.values()) == (339, 234, 203),
        "original extents",
    )
    for label, expected in SIZES.items():
        path = root / (label + ".so")
        x = captures(path, entries)
        sizes = tuple(len(v[2]) for v in x.values())
        require(sizes == expected, ("ARM sizes", label, sizes))
        print(label, sizes)
        if label in ("candidate", "unit7", "only", "grouped", "alias"):
            stats = check_method(
                reference["change"],
                x["change"],
                pins("change", "original"),
                pins("change", label),
            )
            require(
                stats
                == (
                    234,
                    25,
                    8,
                    16,
                    193,
                    "c2eeea2cf49353d1c6cfbc785bd657b1a9242884620b144a865ba48047e53fdc",
                ),
                ("team switch", stats),
            )
            print(label, *stats)
        if label == "short":
            old = project(reference["change"], pins("change", "original"))
            short = project(x["change"], pins("change", "short"))
            require(old[0] != short[0], "short loan should change the body")
        if label == "grouped":
            a, b = reference["join"][2], x["join"][2]
            diff = [
                i
                for i, (m, n) in enumerate(zip(a, b, strict=True))
                if m.mnemonic != n.mnemonic
            ]
            require(diff == [99, 108, 119, 120], ("join differences", diff))
            print("join mnemonics differ", diff)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--arm96", required=True, type=Path)
    args = parser.parse_args()
    run(args.arm96)
