"""Compare soldier creation with the original ARM64 body and its symbol bindings."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import unpack
import capstone as cs
from opening_action_layout import symbols, check_bindings, field
from roster_arm import captures
from soldier_spawn_history import AND, GS, PINS, variants
from soldier_count_history import sites
from itch_reference import require

SIZES = {
    "baseline": 662,
    "candidate": 712,
    "borrow": 714,
    "ref": 720,
    "late": 711,
    "shared": 716,
    "merged": 637,
    "loose": 712,
    "only": 640,
    "unit7": 714,
    "grouped": 714,
}
SOLDIER = "src/graphwar_soldier_manager.rs"
EFFECT = "src/graphwar_entity_effect_manager.rs"


def entry(img):
    return {"spawn": sites(img)[1]}


def expected(loc):
    source, line, col = loc
    if source == GS.decode():
        require((line, col) in PINS, "state manager")
        return source, line + 489, col
    if source == SOLDIER:
        require((line, col) == (65, 26), "soldier")
        return source, 76, 14
    require(loc == (EFFECT, 57, 26), "effect")
    return source, 73, 26


def verify_id(img, ops, slot, direct):
    move, store, page, offset = (
        ops[i] for i in ((63, 64, 65, 66) if direct else (64, 66, 63, 65))
    )
    reg = "x8" if direct else "x9"
    require(move.mnemonic == "mov" and move.op_str == reg + ", #-1", "exclusive marker")
    require(
        store.mnemonic == "str" and store.op_str == reg + ", [x22, #0x10]",
        "exclusive store",
    )
    require(
        page.mnemonic == "adrp" and page.reg_name(page.operands[0].reg) == "x8",
        "counter page",
    )
    base = page.operands[1].imm
    if direct:
        require(
            offset.mnemonic == "add"
            and offset.op_str.startswith("x8, x8, #")
            and not offset.operands[2].shift.value,
            "local static",
        )
        address = base + offset.operands[2].imm
    else:
        require(
            offset.mnemonic == "ldr" and offset.op_str.startswith("x8, [x8,"),
            "indirection",
        )
        address = unpack("<Q", img.vm.mem_read(base + offset.operands[1].mem.disp, 8))[
            0
        ]
    require(
        address == slot
        and ops[67].mnemonic == "ldxr"
        and ops[67].op_str == "w19, [x8]",
        "CURRENT_ID",
    )


def bind(path, rec, direct):
    img, _, ops, names = rec
    slot, _ = symbols(path)
    verify_id(img, ops, slot, direct)
    code = [int.from_bytes(w.bytes, "little") for w in ops]
    calls = []
    positions = []
    for i, w in enumerate(ops):
        if w.mnemonic == "bl":
            dest = w.operands[0].imm
            require(names[dest], "call name")
            calls.append((i, dest, names[dest]))
            code[i] &= 0xFC000000
        elif w.mnemonic == "adrp":
            if i == 63 and not direct:
                continue
            nxt = ops[i + 1]
            require(
                nxt.mnemonic == "add"
                and nxt.operands[1].reg == w.operands[0].reg
                and nxt.operands[2].type == cs.CS_OP_IMM
                and not nxt.operands[2].shift.value,
                "address",
            )
            ptr = w.operands[1].imm + nxt.operands[2].imm
            if i != 65:
                positions.append((i, field(img.vm, ptr)))
            code[i] &= 0x9F00001F
            code[i + 1] &= ~(0xFFF << 10)
    require(len(calls) == 57 and len(positions) == 21, "sites")
    return code, calls, positions, ops


def temporary(ops, reg):
    move, mask = ops[40:42]
    require((move.mnemonic, move.op_str) == ("fmov", reg + ", d0"), "SIMD move")
    require(
        mask.mnemonic == "and"
        and mask.op_str == "x8, " + reg + ", #0x8080808080808080",
        "bucket mask",
    )


def compare(ref, player, mode):
    before, calls, positions, a = ref
    code, links, pins, b = player
    require(pins == [(i, expected(loc)) for i, loc in positions], "source locations")
    require(
        Counter(row[1:] for _, row in positions if row[0] == GS.decode())
        == Counter(PINS),
        "position set",
    )
    temporary(a, "x11")
    temporary(b, "x11" if mode == "unit7" else "x8")
    if mode == "candidate":
        # The stock player build tests a signed capacity in two instructions.
        # Keep this separate from the equal-length comparisons.
        require(
            [w.mnemonic for w in a[663:667]] == ["mov", "cmp", "b.eq", "cbz"]
            and a[663].operands[1].imm & ((1 << 64) - 1) == 1 << 63
            and a[664].op_str == "x1, x8"
            and a[666].op_str.startswith("x1,"),
            "old guard",
        )
        require(
            (b[663].mnemonic, b[663].op_str, b[664].mnemonic)
            == ("cmp", "x1, #0", "b.le"),
            "new guard",
        )
        require(
            a[665].operands[-1].imm == a[666].operands[-1].imm
            and a[665].operands[-1].imm - a[0].address
            == b[664].operands[-1].imm - b[0].address + 8,
            "guard destinations",
        )
        # Pair the instructions around the shorter guard. Check each crossing branch
        # before attributing its changed displacement to the shorter cleanup.
        for i, dest in ((619, 683), (624, 672), (629, 683), (651, 683), (654, 668)):
            for branch, target in ((a[i], a[dest]), (b[i], b[dest - 2])):
                require(
                    branch.mnemonic == ("cbz" if i == 651 else "b")
                    and branch.operands[-1].imm == target.address,
                    "cleanup branch",
                )
                if i == 651:
                    require(branch.op_str.startswith("x20,"), "capacity register")
        require(
            a[665].operands[-1].imm == a[683].address
            and a[663].op_str.startswith("x8,"),
            "cleanup skip",
        )
        pairs = [
            (i, i + 2 * int(i >= 665)) for i in range(len(code)) if i not in (663, 664)
        ]
        differences = [j for i, j in pairs if code[i] != before[j]]
        require(
            differences == [40, 41, 63, 64, 65, 66, 619, 624, 629, 651, 654],
            ("aligned residuals", differences),
        )
        same = sum(b[i].bytes == a[j].bytes for i, j in pairs)
        print(mode, "aligned", len(pairs), "raw", same, "residuals", differences)
        links = [(i + 2 * int(i >= 665), t, names) for i, t, names in links]
    else:
        differences = [
            i for i, (x, y) in enumerate(zip(before, code, strict=True)) if x != y
        ]
        require(
            differences == ([63, 64, 65, 66] if mode == "unit7" else [40, 41]),
            ("residuals", differences),
        )
        same = sum(w.bytes == v.bytes for w, v in zip(a, b, strict=True))
        print(mode, "raw", same, "residuals", differences)
    require(check_bindings(calls, links) == 25, "callee bindings")
    print(mode, "57 calls to 25 targets and 21 location sites")


def run(root):
    original = captures(AND, entry)["spawn"]
    require(len(original[2]) == 714, "original length")
    ref = bind(AND, original, True)
    for mode in variants("arm96"):
        path = root / (mode + ".so")
        current = captures(path, entry)["spawn"]
        require(len(current[2]) == SIZES[mode], (mode, "length", len(current[2])))
        if mode in ("unit7", "grouped", "candidate"):
            compare(ref, bind(path, current, mode == "grouped"), mode)
        else:
            print(mode, len(current[2]), "words")
            if mode == "borrow":
                require(
                    sum(op.mnemonic == "bl" for op in current[2]) == 56,
                    "borrow control",
                )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--arm96", type=Path, required=True)
    run(cli.parse_args().arm96)
