"""Validate the turn source sites and the matched Android start_game layout."""

from hashlib import sha256
from struct import unpack
from subprocess import check_output


from itch_reference import require
from opening_history import (
    GAME,
    TURN,
    PE,
    Elf64,
    body,
    local_image,
    START,
    AND,
    TURN_LOCATIONS,
)
from opening_action_layout import symbols, field
from naming_android import plt_imports
from pending_state_history import check_platform, check_producer
from rotation_order import decoder, calls, execute, ANDROID, NORMAL

PLAYERS = TURN + ("initialize_players_turns",)
SOLDIERS = TURN + ("initialize_soldiers_turns",)
PROFILES = ("arm96", "arm99", "linux96", "win96")
KINDS = ("baseline", "candidate", "private", "outline", "joined", "together")
EXPANDED = ("private", "outline", "joined")


def sites(path, original=False):
    im = local_image(path, original, owners=(GAME, TURN))
    if im.win:
        pe = PE(path)
        sizes = {a + pe.image_base: b - a for a, b in pe.pdata_funcs()}
    else:
        sizes = {
            s["value"]: s["size"]
            for s in Elf64(path).symtab()
            if s["type"] == 2 and s["size"]
        }
    return im, sizes


def check_owner(kind, spans, turns):
    require(kind in KINDS, "variant")
    if kind in EXPANDED:
        require(set(turns) == {START}, ("inlined owners", kind))
    else:
        require(
            set(turns) == {START, PLAYERS, SOLDIERS} and not turns[START],
            "separate owners",
        )
        require(
            (len(turns[PLAYERS]), len(turns[SOLDIERS]))
            == ((6, 5) if kind == "baseline" else (7, 5)),
            "split location counts",
        )
    group = sorted(x for g in turns.values() for x in g)
    if kind == "baseline":
        require(len(set(group)) == len(group), "unexpected shared baseline site")
    else:
        # The two long-lived controls fold the cfg-specific draw into the loop.
        # The source line delta changes by four after the first lock.
        flat = [
            (i - 4 if i >= 225 and kind in ("joined", "together") else i, j)
            for i, j in TURN_LOCATIONS
        ]
        require(
            group == [(line + 222, col) for line, col in flat],
            ("turn locations", kind, group),
        )
    if kind not in EXPANDED and kind != "baseline":
        require(
            sorted(turns[PLAYERS]) == group[:7]
            and sorted(turns[SOLDIERS]) == group[7:],
            "crossed player and soldier locations",
        )
    return spans[START if kind in EXPANDED else PLAYERS]


def check_product(path, profile, kind):
    data = path.read_bytes()
    check_producer(profile, data)
    im, sizes = sites(path)
    check_platform(im, profile, path)
    turns = {}
    spans = {}
    for name in (START, PLAYERS, SOLDIERS):
        if name not in im.names:
            continue
        [p] = im.names[name]
        spans[name] = (p, sizes[p])
        _, found = body(im, p, sizes[p])
        turns[name] = [
            (line, column) for _, owner, line, column in found if owner == "T"
        ]
    pc, size = check_owner(kind, spans, turns)
    nm = check_output(["nm", "--defined-only", "-C", path], text=True)
    [getter] = {
        int(row.split()[0], 16)
        for row in nm.splitlines()
        if row.endswith("rand::rngs::thread::thread_rng")
    }
    first, entry, _, trace = execute(im, pc, size, getter=getter)
    names = tuple(k for k, _ in trace)
    expected = ANDROID if im.arm else NORMAL
    if kind in ("baseline", "joined", "together"):
        # Some controls still own the handle when the multiplication finishes.
        expected = (
            ("getter", "read", "length", "scale", "mul")
            if im.arm
            else ("getter", "read", "scale", "length", "mul")
        )
        if im.arm and kind == "baseline":
            expected = ("getter", "read", "length", "drop", "scale", "mul")
    require(names == expected, (profile, kind, names))
    nested = im.win and kind in ("candidate", "private", "outline")
    require((entry != trace[0][1]) == nested, "offset helper")
    if nested:
        dst = calls(im, decoder(im).disasm(im.vm.mem_read(entry, 16), entry))[entry]
        require(
            any(
                int(r.split()[0], 16) == dst
                for r in nm.splitlines()
                if r.endswith(" rand::random")
            ),
            "Windows random",
        )
    print(
        sha256(data).hexdigest(),
        profile,
        kind,
        hex(first),
        hex(entry),
        size,
        " ".join(names),
        flush=True,
    )


def counter_access(words, img, original, id_slot):
    # The first three non-prologue instructions have a different order
    # and access the same static either directly or through a GOT slot.
    address = words[9 if original else 8]
    save = words[8 if original else 9]
    link = words[10]
    require(
        address.mnemonic == "adrp"
        and address.reg_name(address.operands[0].reg) == "x8"
        and (save.mnemonic, save.op_str) == ("mov", "x22, x0"),
        "counter operands",
    )
    base = address.operands[1].imm
    if original:
        require(
            link.mnemonic == "add" and link.op_str.startswith("x8, x8, #"),
            "direct counter",
        )
        value = base + link.operands[2].imm
    else:
        require(
            link.mnemonic == "ldr" and link.op_str.startswith("x8, [x8, #"),
            "GOT counter",
        )
        value = unpack("<Q", img.vm.mem_read(base + link.operands[1].mem.disp, 8))[0]
    require(
        value == id_slot
        and (words[11].mnemonic, words[11].op_str) == ("ldxr", "w21, [x8]"),
        "id target",
    )


def projection(path):
    original = path == AND
    img, sizes = sites(path, original)
    [pc] = img.names[START]
    size = sizes[pc]
    require(img.arm and size == 3996, "expected matched arm96 start_game")
    vm = img.vm
    elf = Elf64(path)
    id_slot, names = symbols(path)
    [panic_slot] = {
        s["value"]
        for s in elf.symtab()
        if s["type"] == 1 and s["name"].endswith("18GLOBAL_PANIC_COUNT")
    }
    imports = plt_imports(elf, [x["name"] for x in elf.symtab(".dynsym")])
    words = list(decoder(img).disasm(vm.mem_read(pc, size), pc))
    counter_access(words, img, original, id_slot)
    code = [int.from_bytes(op.bytes, "little") for op in words]
    refs = {}
    branches = {}
    for i, op in enumerate(words):
        if op.mnemonic == "bl":
            dest = op.operands[0].imm
            syms = names[dest] or (
                {"PLT:" + imports[dest]} if dest in imports else set()
            )
            require(bool(syms), "unknown call target")
            branches[i] = (dest, syms)
            code[i] &= 0xFC000000
        if op.mnemonic != "adrp" or i in (8, 9):
            continue
        half = i + (2 if i == 31 else 1)
        after = words[half]
        if i == 31:
            require(
                after.mnemonic == "ldr" and after.op_str.startswith("q0, [x9, #"),
                "event tags",
            )
            addr = op.operands[1].imm + after.operands[1].mem.disp
        else:
            require(
                after.mnemonic == "add"
                and after.operands[1].reg == op.operands[0].reg
                and not after.operands[2].shift.value,
                "address pair",
            )
            addr = op.operands[1].imm + after.operands[2].imm
        code[i] &= 0x9F00001F
        code[half] &= ~(0xFFF << 10)
        if i == 31:
            require(
                unpack("<QQ", vm.mem_read(addr, 16)) == (2**63 + 6, 2**63),
                "constant pair",
            )
        elif i in (219, 446, 548, 573, 954):
            require(addr == panic_slot, "panic counter")
        elif i in (677, 730):
            msg = b"called `Result::unwrap()` on an `Err` value"
            require(vm.mem_read(addr, len(msg)) == msg, "unwrap failure text")
        elif i in (679, 732):
            drop, n, align, fmt = unpack("<4Q", vm.mem_read(addr, 32))
            require(
                (n, align) == (16, 8)
                and any(
                    "PoisonError<" in label and "::GraphwarTurnData" in label
                    for label in names[drop]
                )
                and names[fmt]
                == {"<std::sync::poison::PoisonError<T> as core::fmt::Debug>::fmt"},
                "poison vtable",
            )
        else:
            refs[i] = field(vm, addr)
    require(
        sum(w.mnemonic == "adrp" for w in words) == 33 and len(refs) == 22,
        "address counts",
    )
    require(
        {i for i, (_, s) in branches.items() if "PLT:memmove" in s} == {301, 366, 436},
        "list removals",
    )
    return code, branches, refs


def compare_calls(left, right):
    require(set(left) == set(right), "moved branch")
    targets = {}
    for i, (a, labels) in left.items():
        b, other = right[i]
        require(
            labels & other and targets.setdefault(a, b) == b, ("branch identity", i)
        )
        if labels != other:
            require(
                i in (822, 860, 875)
                and any("::GraphwarTurnData" in s for s in labels & other),
                ("shared guard drop", i),
            )
    require(len(set(targets.values())) == len(targets), "merged call targets")
    return len(targets)


GAME_REFS = {
    # Original line, column, pinned build line, column.
    663: (625, 30, 1186, 30),
    687: (572, 26, 437, 14),
    690: (573, 26, 442, 14),
    693: (621, 113, 1182, 113),
    696: (623, 111, 1184, 111),
    700: (624, 43, 1185, 43),
    704: (191, 26, 793, 14),
    707: (203, 26, 470, 14),
    710: (586, 105, 457, 105),
    713: (587, 22, 458, 22),
}


def compare_sites(left, right):
    require(set(left) == set(right), "moved source references")
    turn = []
    game = {}
    for i, (f, line, col) in left.items():
        file, x, y = right[i]
        require(f == file, "source path")
        if f == "src/graphwar_turn_manager.rs":
            require((line + 222, col) == (x, y), "turn location")
            turn.append((line, col))
        else:
            require(f == "src/graphwar_game_state_manager.rs", "unexpected module")
            game[i] = (line, col, x, y)
    require(game == GAME_REFS, "game source locations")
    require(sorted(turn) == TURN_LOCATIONS, "turn source locations")


def compare_code(reference, build):
    before, calls_a, refs_a = reference
    after, calls_b, refs_b = build
    differing = [
        i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b
    ]
    require(
        differing == [8, 9, 10] and len(before) == 999,
        "offset code or local control flow",
    )
    count = compare_calls(calls_a, calls_b)
    require(len(calls_a) == 109 and count == 38, "branch sharing")
    compare_sites(refs_a, refs_b)
    print(
        "start_game: 999 words, 3 counter access differences, 109 calls to 38 destinations",
        flush=True,
    )
