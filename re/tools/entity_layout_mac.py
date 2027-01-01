"""Mac 2.0.60 EntityDrawer::process. Inspect symbols, Location references
and normal cleanup branches without running Godot or any guest code.
"""

from argparse import ArgumentParser
from hashlib import sha256

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs

from entity_source_gap import mac
from itch_reference import require
from macos_symbols import Mach, images
from media_drop_sites import slow

TYPES = {
    "positions": "graphwar_plane_pos_manager::GraphwarPlanePosManager",
    "life": "graphwar_life_manager::GraphwarLifeManager",
    "clock": "graphwar_tick_handler::GraphwarTickHandler",
    "play": "graphwar_play_screen_control::GraphwarPlayScreenControl",
    "loader": "graphwar_texture_loader::GraphwarTextureLoader",
    "backend": "graphwar_backend::GraphwarBackend",
}
GET = "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::get_module"
SITES = [(589, 58), (597, 71), (597, 102), (60, 39), (63, 41), (66, 41), (151, 39)]


def slots_for_drops(ops, index, checks, changes, arm):
    """Match the compiler's spills to the typed conditional drop sites."""

    def slot(ins, store=False):
        if arm:
            names = ("str", "stur") if store else ("ldr", "ldur")
            reg, mem = ins.operands
        else:
            names = ("mov",)
            reg, mem = ins.operands[::-1] if store else ins.operands
        base = ins.reg_name(mem.mem.base)
        require(
            ins.mnemonic in names and base in ("rbp", "sp", "fp", "x29") and not mem.mem.index,
            ("spill", ins.op_str),
        )
        return (base, mem.mem.disp), ins.reg_name(reg.reg)

    def reload(change):
        i = index[change]
        inst = ops[i - (2 if arm else 1)]
        mem, reg = slot(inst)
        load = ops[i - 1] if arm else ops[i]
        rc = load.operands[1 if arm else 0].mem
        require(load.reg_name(rc.base) == reg and rc.disp == 0, ("strong count", load.op_str))
        return mem

    # The play handle is already in a register when the loader handle is
    # reloaded. Both checks read the object's RefCell word at +16.
    i = index[checks[1]] - (3 if arm else 2)
    loader_slot, loader = slot(ops[i - 1])
    play_slot, play = slot(ops[i - 2], True)
    for op, reg in ((ops[i], loader), (ops[index[checks[2]] - 2], play)):
        mem = op.operands[1].mem
        require(op.reg_name(mem.base) == reg and mem.disp == 16, ("597", op.op_str))
    tick_slot, reg = slot(ops[index[checks[5]] - (4 if arm else 2)], True)
    require(reg == ("x0" if arm else "rax"), ("clock return", reg))
    tick = ops[index[checks[5]] + (1 if arm else 3)]
    require(
        tick.mnemonic == ("ldr" if arm else "mov")
        and tick.reg_name(tick.operands[1].mem.base) == reg
        and tick.operands[1].mem.disp == 88,
        ("clock read", tick.op_str),
    )
    slots = loader_slot, play_slot, tick_slot
    require(
        len(set(slots)) == 3 and slots == tuple(reload(changes[n]) for n in (5, 4, 1)),
        ("cleanup slots", slots),
    )
    return slots


def inspect(image, tag, *, sites=SITES, drop_types=TYPES):
    slots, names, edges = mac(image)
    entry = names["process"]
    arm = image.arch == "arm64"
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    ops = list(cs.disasm(image.span(entry), entry))
    index = {op.address: i for i, op in enumerate(ops)}
    calls = edges(entry)
    read = {}
    for i, op in enumerate(ops):
        if op.mnemonic != ("b.hs" if arm else "jae"):
            continue
        target = op.operands[0].imm
        if target not in index:
            continue
        j = index[target]
        if not arm and (ops[j].mnemonic, ops[j].op_str) == (
            "mov",
            "r14, rax",
        ):  # m56 Intel, first position
            j += 1
        ref = ops[j]
        if arm:
            if ref.mnemonic != "adrp" or ops[j + 1].mnemonic != "add":
                continue
            ptr = ref.operands[1].imm + ops[j + 1].operands[2].imm
            j += 2
        else:
            if ref.mnemonic != "lea" or "rip" not in ref.op_str:
                continue
            ptr = ref.address + ref.size + ref.operands[1].mem.disp
            j += 1
        if ptr not in slots:
            continue
        if ops[j].mnemonic == ("b" if arm else "jmp"):
            j = index[ops[j].operands[0].imm]
        require(ops[i - 1].mnemonic == "cmp" and slots[ptr] not in read, ("check", hex(op.address)))
        read[slots[ptr]] = (op.address, target, calls[ops[j].address])
    require(list(read) == sites and len({x[2] for x in read.values()}) == 1, ("locations", read))
    drop = {image.one(slow(t)): key for key, t in drop_types.items()}
    get = {
        image.one(f"{GET}::<graphwarrust::{TYPES[key]}>"): key
        for key in ("positions", "life", "clock")
    }
    seen = [(pc, get[dest]) for pc, dest in calls.items() if dest in get]
    require([k for _, k in seen] == ["positions", "life", "clock", "positions"], seen)
    checks = [x[0] for x in read.values()]
    for j, (pc, _) in enumerate(seen):
        require(checks[2 + j] < pc < checks[3 + j], ("module and borrow", pc))
    roles = {
        p: role
        for n, addrs in image.names.items()
        for role in ("sprites", "labels")
        if n.endswith(f"::remove_{role}_from_hashmap::{{closure#0}}>")
        and "EntityDrawer" in n
        and "::retain::" in n
        for p in addrs
    }
    cleaned = [(pc, roles[dest]) for pc, dest in calls.items() if dest in roles]
    require(
        [k for _, k in cleaned] == ["sprites"] * 3 + ["labels"] and cleaned[0][0] > checks[-1],
        ("retain calls", cleaned),
    )
    # Each drop call is conditional. Follow its nonzero-count edge to
    # distinguish the normal exit from a second copy in cleanup code.
    tail = [(pc, drop[dest]) for pc, dest in calls.items() if pc > cleaned[-1][0] and dest in drop][
        :7
    ]
    require(
        [k for _, k in tail]
        == ["positions", "clock", "life", "positions", "play", "loader", "backend"],
        ("drop order", tail),
    )
    changes = []
    for pc, _ in tail:
        j = index[pc]
        branch = ops[j - 2]
        require(
            branch.mnemonic == ("b.ne" if arm else "jne")
            and branch.operands[0].imm == ops[j + 1].address,
            ("skip drop", hex(pc)),
        )
        k = next(i for i in range(j - 3, j - 6, -1) if ops[i].mnemonic == ("subs" if arm else "dec"))
        if arm:
            require(
                ops[k + 1].mnemonic == "str"
                and ops[k].operands[2].imm == 1
                and ops[k + 1].operands[1].mem.disp == 0,
                ("count delta", hex(pc)),
            )
        else:
            require(ops[k].operands[0].mem.disp == 0, ("count offset", hex(pc)))
        if len(changes) == 1:
            require(
                k == index[tail[0][0]] + (3 if arm else 2), "expected clock after second position"
            )
        changes.append(ops[k].address)
    window = ops[index[cleaned[-1][0]] + 1 : index[tail[-1][0]] + 1]
    branches = (
        [
            op.address
            for op in window
            if (op.mnemonic.startswith(("b.", "cb", "tb")) or op.mnemonic == "b")
        ]
        if arm
        else [op.address for op in window if op.mnemonic.startswith("j")]
    )
    require(branches == [ops[index[pc] - 2].address for pc, _ in tail], ("exit branches", branches))
    proof = slots_for_drops(ops, index, checks, changes, arm)
    print(
        tag,
        image.arch,
        hex(entry),
        "loader/play/tick",
        proof,
        "checks",
        " ".join(f"{pc:x}/{dst:x}" for pc, dst, _ in read.values()),
        "lookups",
        " ".join(f"{pc:x}" for pc, _ in seen),
        "retain",
        " ".join(f"{pc:x}" for pc, _ in cleaned),
        "decrement/conditional drop",
        " ".join(f"{change:x}/{pc:x}" for change, (pc, k) in zip(changes, tail, strict=True)),
    )


def controls(image):
    def reject(reason, **kwargs):
        try:
            inspect(image, "m60", **kwargs)
        except ValueError as exc:
            if exc.args[0][0] != reason:
                raise
        else:
            raise ValueError(("control accepted", reason))

    for left, right in (("loader", "play"), ("positions", "clock")):
        names = TYPES.copy()
        names[left], names[right] = names[right], names[left]
        reject("drop order", drop_types=names)
    sites = SITES.copy()
    sites[1], sites[2] = sites[2], sites[1]
    reject("locations", sites=sites)
    print(image.arch, "rejected two drop swaps and the swapped columns of line 597")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for image in images().values():
        inspect(image, "m60")
        if args.negative:
            controls(image)
    if args.history:
        import impl_groups as ig

        table = ig.releases()
        for tag in ig.TAGS:
            if tag == "m60":
                continue
            row = table[tag]
            data = ig.release_path(row, ig.RUST).read_bytes()
            require(sha256(data).hexdigest() == row["rust_sha256"], ("digest", tag))
            pieces = ig.mac_inputs(data, tag)
            require(set(pieces) == set(ig.ARCHS), (tag, "slices"))
            for arch, blob in pieces.items():
                inspect(Mach(arch, blob), tag)


if __name__ == "__main__":
    main()
