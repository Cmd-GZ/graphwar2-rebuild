"""Check source locations and compare the three complete ARM64 action bodies."""

from collections import defaultdict
from hashlib import sha256
from struct import unpack
from subprocess import check_output

import capstone as cs

from desktop_history_vm import local_image
from itch_reference import require
from opening_history import (
    ADD,
    ALIVE,
    AND,
    FIXED,
    GAME,
    PE,
    START,
    TURN,
    UPDATE,
    Elf64,
    body,
)
from revival_history import LIFE, run as revival
from pending_state_history import check_platform, check_producer

ACTION = (ADD, ALIVE, UPDATE)
PROFILES = ("arm96", "arm99", "linux96", "win96")


def sites(path, original=False):
    img = local_image(path, original, owners=(GAME, TURN, LIFE[:2]))
    if img.win:
        pe = PE(path)
        sizes = {a + pe.image_base: b - a for a, b in pe.pdata_funcs()}
    else:
        sizes = {
            s["value"]: s["size"]
            for s in Elf64(path).symtab()
            if s["type"] == 2 and s["size"]
        }
    groups = {}
    ranges = {}
    for name in (*ACTION, START):
        [pc] = img.names[name]
        ranges[name] = (pc, sizes[pc])
        _, locations = body(img, pc, sizes[pc])
        groups[name] = sorted(
            (line, col) for _, file, line, col in locations if file == "G"
        )
    return img, ranges, groups


def relative(group):
    require(group and len(group) == len(set(group)), "empty or duplicate location")
    return tuple((line - group[0][0], column) for line, column in sorted(group))


def shape(groups):
    require(set(groups) == {*ACTION, START}, "set of methods")
    # Within start_game the two lookups and the contiguous clear loop are distinct.
    # Use the last four locations only for the inlined loop.
    fixed = [FIXED[k] for k in ACTION] + [FIXED[START][-4:], FIXED[START][4:6]]
    [loan] = [i for i, (_, column) in enumerate(groups[START]) if column == 22]
    rows = [groups[k] for k in ACTION] + [
        groups[START][-4:],
        groups[START][loan - 1 : loan + 1],
    ]
    return tuple(
        relative(left) == relative(right)
        for left, right in zip(rows, fixed, strict=True)
    )


def symbols(path):
    data = check_output(["nm", "-C", "--defined-only", path], text=True)
    names = defaultdict(set)
    counter = []
    for line in data.splitlines():
        items = line.split(None, 2)
        if len(items) != 3:
            continue
        pc = int(items[0], 16)
        kind, label = items[1:]
        if kind in ("D", "d") and label.replace(">", "").endswith(
            "::graphwar_id_maker::GraphwarIdMaker::get_unique_id::CURRENT_ID"
        ):
            counter.append(pc)
        if kind in ("t", "T") and not label.startswith("$"):
            names[pc].add(label.replace("graphwarrust::", "gw2_rebuild::"))
    [slot] = counter
    if path == AND:
        require(slot == 0x8B4378, "original CURRENT_ID")
    return slot, names


def id_reference(word, img, slot, original):
    # Original: page + offset. The player loads the same local static from a slot.
    p = word[25 if original else 23]
    op = word[26 if original else 25]
    require(
        p.mnemonic == "adrp" and p.reg_name(p.operands[0].reg) == "x8", "counter page"
    )
    base = p.operands[1].imm
    if original:
        require(
            op.mnemonic == "add" and op.op_str.startswith("x8, x8, #"),
            "counter address",
        )
        pc = base + op.operands[2].imm
        register = "x8"
        begin = 23
    else:
        require(
            op.mnemonic == "ldr"
            and op.reg_name(op.operands[0].reg) == "x8"
            and op.reg_name(op.operands[1].mem.base) == "x8",
            "counter load",
        )
        pc = unpack("<Q", img.vm.mem_read(base + op.operands[1].mem.disp, 8))[0]
        register = "x9"
        begin = 24
    move = word[begin]
    store = word[24 if original else 26]
    require(
        pc == slot
        and move.mnemonic == "mov"
        and move.op_str == register + ", #-1"
        and store.mnemonic == "str"
        and store.op_str == register + ", [x23, #0x10]"
        and word[27].mnemonic == "ldxr"
        and word[27].op_str == "w19, [x8]",
        "counter or target loan",
    )


def field(vm, addr):
    ptr, n, line, col = unpack("<QQII", vm.mem_read(addr, 24))
    require(0 < n < 160, "location filename")
    source = bytes(vm.mem_read(ptr, n)).decode()
    return source, line, col


def projection(image, syms, role, original):
    img, spans, _ = image
    pc, size = spans[role]
    decoder = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    decoder.detail = True
    words = list(decoder.disasm(img.vm.mem_read(pc, size), pc))
    require(len(words) * 4 == size, "complete ARM body")
    slot, names = syms
    code = [int.from_bytes(w.bytes, "little") for w in words]
    calls = []
    locations = []
    if role == ADD:
        id_reference(words, img, slot, original)
    for i, op in enumerate(words):
        if op.mnemonic == "bl":
            dest = op.operands[0].imm
            require(names[dest], ("unnamed BL", hex(dest)))
            calls.append((i, dest, names[dest]))
            code[i] &= 0xFC000000
        elif op.mnemonic == "adrp":
            if role == ADD and i == (25 if original else 23):
                # Keep the four instructions at the counter access intact.
                continue
            after = words[i + 1]
            require(
                after.mnemonic == "add"
                and after.operands[1].reg == op.operands[0].reg
                and after.operands[2].type == cs.CS_OP_IMM
                and not after.operands[2].shift.value,
                "expected page/offset pair",
            )
            ptr = op.operands[1].imm + after.operands[2].imm
            locations.append((i, *field(img.vm, ptr)))
            code[i] &= 0x9F00001F
            code[i + 1] &= ~(0xFFF << 10)
    return code, calls, locations


def check_bindings(left, right):
    # Rust legacy names alone can hide several monomorphizations. Also compare
    # which call sites share a destination, including calls from different methods.
    pairs = {}
    for (i, a, n), (j, b, m) in zip(left, right, strict=True):
        require(
            i == j and n == m and n and pairs.setdefault(a, b) == b,
            ("branch identity", i, j),
        )
    require(len(pairs) == len(set(pairs.values())), "merged destinations")
    return len(pairs)


def compare_arm(original, product, variant):
    before = []
    after = []
    deltas = []
    keys = ACTION if variant != "early" else ACTION[:2]
    for key in keys:
        x, cx, lx = original[key]
        y, cy, ly = product[key]
        require(len(x) == len(y), "length changed")
        require(
            [(i, f) for i, f, _, _ in lx] == [(i, f) for i, f, _, _ in ly],
            "location sites or files",
        )
        require(
            (len(cx), len(lx)) == {ADD: (31, 10), ALIVE: (20, 7), UPDATE: (22, 6)}[key],
            "branch and location counts",
        )
        before.extend(cx)
        after.extend(cy)
        differences = [i for i, (a, b) in enumerate(zip(x, y, strict=True)) if a != b]
        expected = []
        if key == ADD:
            expected = [23, 24, 25, 26]
        if key == ALIVE and variant in ("baseline", "copied"):
            expected = [*range(43, 48), *range(93, 99)]
        require(differences == expected, (key, variant, differences))
        deltas.append(len(differences))
    count = check_bindings(before, after)
    if variant == "early":
        require(len(product[UPDATE][0]) == 224, "early return control")
    else:
        require(count == 34, "distinct call targets")
    return count, deltas


def products(folder, profile):
    require(profile in PROFILES, "profile")
    require(
        (folder / "source/Cargo.toml").is_file()
        and not (folder / "source/re").exists(),
        "standalone tree",
    )
    ext = ".dll" if profile == "win96" else ".so"
    roles = ("baseline", "candidate", "copied") + (
        ("early",) if profile.startswith("arm") else ()
    )
    files = {k: folder / (k + ext) for k in roles}
    require(all(p.is_file() for p in files.values()), "missing action library")
    return files


def check_sites(path, profile, variant, reference=None):
    data = path.read_bytes()
    check_producer(profile, data)
    current = sites(path)
    img, spans, groups = current
    check_platform(img, profile, path)
    expected = {
        "baseline": (False,) * 5,
        "candidate": (True,) * 5,
        "copied": (True, False, True, True, True),
        "early": (True, True, False, True, True),
    }
    require(shape(groups) == expected[variant], (profile, variant, groups))
    sizes = tuple(spans[k][1] for k in ACTION)
    revival(img, *spans[ALIVE], held=variant in ("candidate", "early"))
    comparison = ""
    if profile == "arm96":
        require(reference is not None, "missing 2.0.60")
        names = symbols(path)
        extracted = {k: projection(current, names, k, False) for k in ACTION}
        count, deltas = compare_arm(reference, extracted, variant)
        comparison = f" {count} BL targets, unequal words {deltas}"
    print(sha256(data).hexdigest(), profile, variant, sizes, comparison, flush=True)


def reference_body():
    img = sites(AND, True)
    require(shape(img[2]) == (True,) * 5, "Android locations")
    names = symbols(AND)
    return {k: projection(img, names, k, True) for k in ACTION}
