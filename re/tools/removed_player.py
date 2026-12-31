"""Run removed_history on independently exported players and compare the ARM64 body."""

from argparse import ArgumentParser
from pathlib import Path
from struct import unpack

import capstone as cs
from ending_player import PROFILES
from opening_action_layout import symbols, check_bindings, field
from opening_history import AND, Elf64
from pending_state_history import check_platform, check_producer
from naming_android import plt_imports
from itch_reference import require
from queue_publication import disassembler
from removed_history import (
    Removed,
    loaded,
    REMOVE,
    GS,
    FX,
    pins,
    run_trials,
    check_locations,
)
from removed_room import observe, reference, check_room

OLD = [
    (1255, 93),
    (1256, 97),
    (1259, 18),
    (1262, 18),
    (1264, 90),
    (1266, 37),
    (1268, 33),
    (1272, 43),
    (1274, 38),
    (1275, 47),
    (1251, 13),
    (151, 14),
]
NEW = [(line + 189, col) for line, col in pins(False)] + [(150, 26)]
LOC = [
    (252, 0),
    (263, 6),
    (283, 7),
    (287, 8),
    (291, 9),
    (295, 11),
    (301, 10),
    (305, 1),
    (309, 2),
    (313, 3),
    (317, 4),
    (321, 5),
]


def products(profile, root):
    require(profile in PROFILES + ("arm96c", "arm99b"), "unexpected target")
    suffix = ".dll" if profile == "win96" else ".so"
    names = ["baseline", "candidate"]
    if profile == "arm96":
        names += ["borrowed", "only"]
    files = {key: root / (key + suffix) for key in names}
    require(all(path.is_file() for path in files.values()), "missing removal control")
    return files


def id_address(ops, img, slot, indirect):
    # The regular build uses a load through a relocated slot. The reference
    # and the cdylib-only control form the address without that extra read.
    page = ops[84 if indirect else 85]
    offset = ops[86]
    mov = ops[85 if indirect else 84]
    require(
        page.mnemonic == "adrp" and page.op_str.startswith("x20, #"), "counter page"
    )
    base = page.operands[1].imm
    if indirect:
        require(
            offset.mnemonic == "ldr" and offset.op_str.startswith("x20, [x20, #"),
            "counter load",
        )
        pc = unpack("<Q", img.vm.mem_read(base + offset.operands[1].mem.disp, 8))[0]
    else:
        require(
            offset.mnemonic == "add"
            and offset.op_str.startswith("x20, x20, #")
            and not offset.operands[2].shift.value,
            "counter offset",
        )
        pc = base + offset.operands[2].imm
    require(
        pc == slot
        and mov.mnemonic == "mov"
        and mov.op_str == "x28, #0x7fffffffffffffff"
        and ops[141].mnemonic == "ldxr"
        and ops[141].op_str == "w21, [x20]",
        "counter use",
    )


def inspect(path, p, variant):
    img = p.img
    slot, names = symbols(path)
    elf = Elf64(path)
    for a, name in plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")]).items():
        names[a].add(name)
    (pc,) = img.names[REMOVE]
    require(pc == p.remove and p.counter == slot, "observed counter")
    (size,) = {
        r["size"]
        for r in elf.symtab()
        if r["type"] == 2 and r["value"] == pc and r["size"]
    }
    ops = list(disassembler(img).disasm(img.vm.mem_read(pc, size), pc))
    require(
        len(ops) * 4 == size
        and len(ops) == dict(baseline=413, borrowed=414).get(variant, 412),
        "method length",
    )
    if variant == "baseline":
        require(
            ops[116].mnemonic == "cmp"
            and ops[116].op_str == "w8, #1"
            and ops[117].mnemonic == "b.ne"
            and ops[117].operands[0].imm == ops[100].address,
            "old life test",
        )
        return
    if variant == "borrowed":
        return
    require(
        ops[116].mnemonic == "tbz"
        and ops[116].op_str.startswith("w8, #0, #")
        and ops[116].operands[2].imm == ops[100].address,
        "life bit",
    )
    indirect = variant == "candidate"
    id_address(ops, img, slot, indirect)
    pages = []
    calls = []
    code = [int.from_bytes(w.bytes, "little") for w in ops]
    for i, w in enumerate(ops):
        if w.mnemonic == "bl":
            addr = w.operands[0].imm
            require(names[addr], "unnamed target")
            calls.append((i, addr, names[addr]))
            code[i] &= 0xFC000000
        elif w.mnemonic == "adrp":
            if i == (84 if indirect else 85):
                if indirect:
                    continue
            after = ops[i + 1]
            require(
                after.mnemonic == "add"
                and after.operands[1].reg == w.operands[0].reg
                and after.operands[2].type == cs.CS_OP_IMM
                and not after.operands[2].shift.value,
                "offset pair",
            )
            dest = w.operands[1].imm + after.operands[2].imm
            if i == 299:
                require(img.vm.mem_read(dest, 14) == b"explicit panic", "panic bytes")
            elif i != 85:
                pages.append((i, *field(img.vm, dest)))
            code[i] &= 0x9F00001F
            code[i + 1] &= ~(0xFFF << 10)
    require(
        pages
        == [(i, (FX if k == 11 else GS).decode(), *p.notes[k][2:]) for i, k in LOC],
        "source slots",
    )
    require(len(calls) == 38, "call count")
    return code, calls


def compare(ref, other, indirect):
    words, calls = ref
    actual, targets = other
    diff = [i for i, (a, b) in enumerate(zip(words, actual, strict=True)) if a != b]
    require(diff == ([84, 85, 86] if indirect else []), ("code", diff))
    require(check_bindings(calls, targets) == 23, "call targets")


def validate(profile, root):
    files = products(profile, root)
    ref = None
    if profile == "arm96":
        p = Removed(loaded(AND))
        run_trials(p)
        check_locations(p, pins(False) + [(87, 26)])
        ref = inspect(AND, p, "original")
    rooms = reference() if profile.startswith("arm") else None
    for label, path in files.items():
        check_producer(profile, path.read_bytes())
        p = Removed(loaded(path))
        check_platform(p.img, profile, path)
        mode = (
            "eager"
            if profile.startswith("arm99")
            else ("borrowed" if label == "borrowed" else "")
        )
        totals = run_trials(p, mode)
        check_locations(p, OLD if label == "baseline" else NEW)
        if ref:
            body = inspect(path, p, label)
            if body:
                compare(ref, body, label == "candidate")
        if rooms is not None:
            check_room(rooms, observe(path), profile, label)
        print(
            profile,
            label,
            *(f"{k}={totals[k]}" for k in ("owner", "server", "phase", "id", "fire")),
            flush=True,
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--players", required=True, nargs=2, metavar=("PROFILE", "FOLDER"))
    profile, folder = cli.parse_args().players
    validate(profile, Path(folder))
