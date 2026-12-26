"""2.0.60 path grid insertions and co-located vector specializations."""

CALCULATE = 0x467530
V32 = "graphwarrust::graphwar_path_calculator::V32"
OCCUPANTS = 0x43FD40
SEEN = 0x4421A0
RESULT = 0x440280
INSERTIONS = {OCCUPANTS: (V32, "u32"), SEEN: (V32, "()"), RESULT: ("u32", "alloc::vec::Vec<u32>")}
CALLS = {
    OCCUPANTS: (0x4677F3,),
    SEEN: (0x4679B2, 0x467E9A, 0x4680D8, 0x468328),
    RESULT: (0x467B3B,),
}
EXTENTS = {OCCUPANTS: 0x194, SEEN: 0x187, RESULT: 0x20B}
GROW = 0x460D00
GROW_TYPES = ("vector2d::Vector2D<i32>", V32)
GROW_SLOTS = {0x9BBDE0: (0x4678AB, 0x4678E5), 0x9BBE58: (0x4679C8, 0x467EB4, 0x4680EE, 0x46833E)}


def insert(key, value):
    return f"<hashbrown::map::HashMap<{key}, {value}, std::hash::random::RandomState>>::insert"


def grow(element):
    return f"<alloc::raw_vec::RawVec<{element}>>::grow_one"


def check_growth(elf):
    if set(elf.rel_by_target[GROW]) != GROW_SLOTS.keys() or set(elf.caller_fns(GROW)) != {CALCULATE}:
        raise ValueError("grid: grow slots or caller")
    sites = [i for i in elf.disasm_fde(CALCULATE) if i.mnemonic == "call"]
    for slot, addresses in GROW_SLOTS.items():
        if tuple(i.address for i in sites if elf.rip_target(i) == slot) != addresses:
            raise ValueError(f"grid: grow calls via {slot:#x}")


def validate(ctx):
    from value_sites import check_sites

    check_sites(ctx, {a: dict.fromkeys(pcs, CALCULATE) for a, pcs in CALLS.items()}, ())
    for a, size in EXTENTS.items():
        if ctx.fde_extent(a) != (a, a + size):
            raise ValueError(f"{a:#x}: grid insert extent")
    return {a: insert(*pair) for a, pair in INSERTIONS.items()}
