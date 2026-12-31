"""Locate turn initialization and the separate reset loops in desktop and Android releases."""

from argparse import ArgumentParser
from pathlib import Path
from struct import unpack, unpack_from
import capstone as cs
from unicorn import UcError
from addr_probe import Ctx
from desktop_history import RUST, releases, release_path
from desktop_history_vm import (
    Image,
    images,
    mac_inputs,
    source_groups,
    local_image,
    target,
)
from itch_reference import require, REF
from macos_symbols import function_starts
from naming_android import Elf64
from win_names import PE

GAME = ("graphwar_game_state_manager", "GraphwarGameStateManager")
TURN = ("graphwar_turn_manager", "GraphwarTurnManager")
FNAME = {("src/" + x[0] + ".rs").encode(): key for x, key in ((GAME, "G"), (TURN, "T"))}
START = GAME + ("start_game",)
ALIVE = GAME + ("set_all_alive",)
ADD = GAME + ("add_target",)
UPDATE = GAME + ("request_update_function",)
INIT = TURN + ("initialize_turns",)
NEXT = TURN + ("next_turn",)
STATE = GAME + ("set_state",)
FIXED = {
    START: [
        (191, 26),
        (203, 26),
        (572, 26),
        (573, 26),
        (586, 105),
        (587, 22),
        (621, 113),
        (623, 111),
        (624, 43),
        (625, 30),
    ],
    ALIVE: [
        (607, 105),
        (609, 111),
        (610, 43),
        (611, 26),
        (614, 109),
        (615, 41),
        (616, 26),
    ],
    ADD: [
        (593, 109),
        (594, 113),
        (595, 122),
        (597, 44),
        (599, 105),
        (600, 22),
        (602, 26),
        (603, 31),
    ],
    UPDATE: [(635, 105), (636, 111), (638, 48), (639, 60), (641, 125), (642, 38)],
    STATE: [(223, 113), (224, 54), (230, 113), (231, 54), (256, 26)],
}
TURN_LOCATIONS = [
    (200, 109),
    (201, 60),
    (204, 41),
    (225, 50),
    (231, 105),
    (233, 49),
    (233, 49),
    (241, 109),
    (242, 56),
    (250, 111),
    (251, 47),
    (255, 41),
]
NEXT_LOCATIONS = [
    (261, 109),
    (262, 45),
    (268, 109),
    (269, 46),
    (283, 78),
    (285, 62),
    (287, 50),
    (294, 46),
    (320, 70),
    (344, 105),
    (345, 41),
    (347, 105),
    (350, 38),
    (351, 41),
    (362, 26),
]
AND = REF / "steam/android-2.0.60/libgraphwarrust.so"


def collect():
    yield from images()
    yield local_image(AND, True, owners=(GAME, TURN))


def owners(img):
    names = {}
    if img.names is None:
        names = source_groups(img.tag, b"src/graphwar_game_state_manager.rs", FIXED)
        names.update(
            source_groups(
                img.tag, b"src/graphwar_turn_manager.rs", {NEXT: NEXT_LOCATIONS}
            )
        )
    else:
        for k in (*FIXED, NEXT, INIT):
            if k == INIT and k not in img.names:
                continue
            (names[k],) = img.names[k]
    return names, extents(img)


def extents(img, path=AND):
    if not isinstance(img, Image):
        if img.win:
            pe = PE(path)
            ends = {a + pe.image_base: b - a for a, b in pe.pdata_funcs()}
        else:
            ends = {s["value"]: s["size"] for s in Elf64(path).symtab() if s["type"] == 2}
    else:
        f = release_path(releases()[img.tag], RUST)
        if img.tag.startswith("l"):
            ends = dict(Ctx(f).fde_ranges)
        elif img.win:
            ends = {a + img.base: b - a for a, b in PE(f).pdata_funcs()}
        else:
            raw = mac_inputs(f.read_bytes(), img.tag)[img.arch]
            n, sz = unpack_from("<II", raw, 16)
            pos = 32
            starts = None
            for _ in range(n):
                cmd, width = unpack_from("<II", raw, pos)
                if cmd == 0x26:
                    off, size = unpack_from("<II", raw, pos + 8)
                    require(starts is None, "duplicate LC_FUNCTION_STARTS")
                    starts = list(function_starts(raw[off : off + size]))
                pos += width
            require(pos == 32 + sz and starts, "missing LC_FUNCTION_STARTS")
            ends = {a: b - a for a, b in zip(starts, starts[1:])}
    return ends


def anchor(img, ptr):
    try:
        addr, n, line, column = unpack("<QQII", img.vm.mem_read(ptr, 24))
        if n not in {len(k) for k in FNAME}:
            return
        if isinstance(img, Image) and img.tag.startswith("m") and img.early:
            addr &= (1 << 36) - 1
        key = FNAME.get(bytes(img.vm.mem_read(addr, n)))
        if key:
            return key, line, column
    except UcError:
        return


def body(img, a, extent, *, tail=False):
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if img.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    locs = []
    calls = []
    pages = {}
    size = 0
    for op in md.disasm(img.vm.mem_read(a, extent), a):
        size += op.size
        pc = op.address
        ins = op.mnemonic
        ops = op.operands
        ptr = None
        # The non-inlined player initializer jumps into its last child.
        if ins in ("bl", "call") or (
            tail and ins in ("b", "jmp") and pc + op.size == a + extent
        ):
            if ops[0].type == cs.CS_OP_IMM or (
                ops[0].type == cs.CS_OP_MEM and ops[0].mem.base == cs.x86.X86_REG_RIP
            ):
                calls.append((pc, target(img.vm, op)))
        elif (
            ins == "lea"
            and ops[1].type == cs.CS_OP_MEM
            and ops[1].mem.base == cs.x86.X86_REG_RIP
        ):
            ptr = pc + op.size + op.disp
        elif img.arm and ins == "adrp":
            pages[ops[0].reg] = ops[1].imm
        elif img.arm and ins == "adr":
            ptr = ops[1].imm
        elif (
            img.arm
            and ins == "add"
            and ops[2].type == cs.CS_OP_IMM
            and ops[1].reg in pages
        ):
            ptr = pages[ops[1].reg] + ops[2].imm
        if ptr and (loc := anchor(img, ptr)):
            locs.append((pc, *loc))
    require(size == extent, (img.tag, hex(a), size, extent))
    return calls, locs


def expected_locations(method, early):
    if method == INIT:
        return sorted(("T", line, col) for line, col in TURN_LOCATIONS)
    expected = [
        ("G", line + ((1 if line < 300 else -8) if early else 0), col)
        for line, col in FIXED[method]
    ]
    if method == START and not early:
        expected.extend(expected_locations(INIT, True))
    return sorted(expected)


def verify_lines(method, early, locations):
    pairs = sorted((file, line, column) for _, file, line, column in locations)
    require(
        pairs == expected_locations(method, early), ("source locations", method, pairs)
    )
    require(
        len({pc for pc, *_ in locations}) == len(locations), "duplicate instruction"
    )
    return [p for p, *_ in sorted(locations, key=lambda item: (*item[1:], item[0]))]


def edges(early, links):
    shape = [method for _, method in links]
    want = [ALIVE, INIT, NEXT, STATE] if early else [ALIVE, NEXT, STATE]
    require(shape == want, ("opening calls", shape))
    return {method: pc for pc, method in links}


def describe(img):
    names, extent = owners(img)
    early = isinstance(img, Image) and img.early
    require(
        (INIT in names) == early and len(set(names.values())) == len(names),
        "method ownership",
    )
    keys = {address: k for k, address in names.items()}
    found = {}
    refs = {}
    for method in (START, INIT, ADD, ALIVE, UPDATE):
        if method not in names:
            continue
        a = names[method]
        calls, locations = body(img, a, extent[a])
        found[method] = [(pc, keys[dst]) for pc, dst in calls if dst in keys]
        refs[method] = verify_lines(method, early, locations)
    # Only count calls to the named methods. In the early shape the middle
    # edge lives inside initialize_turns, not inside start_game.
    links = found[START].copy()
    if early:
        require([k for _, k in found[INIT]] == [NEXT], "nested turn advance")
        links[2:2] = found[INIT]
    sites = edges(early, links)
    require(all(not found[k] for k in (ADD, ALIVE, UPDATE)), "unexpected sibling link")
    if early:
        require(
            sites[NEXT] in range(names[INIT], names[INIT] + extent[names[INIT]]),
            "advance owner",
        )
    line_sites = refs[START] + refs.get(INIT, [])
    require(len(line_sites) == 22, "opening locations")
    return "\t".join(
        (
            img.tag,
            img.arch,
            *(
                hex(p) if p else "-"
                for p in (
                    names[START],
                    sites[ALIVE],
                    names[ALIVE],
                    sites.get(INIT),
                    names.get(INIT),
                    sites[NEXT],
                    names[NEXT],
                    sites[STATE],
                    names[STATE],
                    names[ADD],
                    names[UPDATE],
                )
            ),
            *(hex(p) for p in line_sites[2:10]),
            ",".join(hex(p) for p in line_sites[10:]),
        )
    )


TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "opening_history.tsv"
HEADER = (
    "build arch start revive_call revive init_call init advance_call next_turn state_call state add_target update "
    "sync_add sync_remove turn_lookup turn_loan function_lookup soldier_lookup soldier_loan function_loan turn_references"
)


def lines():
    yield "\t".join(HEADER.split())
    for img in collect():
        yield describe(img)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    rows = list(lines())
    require(
        len(rows) == 42 and len({tuple(s.split("\t")[:2]) for s in rows}) == 42,
        "builds",
    )
    require(
        "\n".join(rows) + "\n" == TABLE.read_text(encoding="ascii"),
        "opening_history.tsv differs",
    )
    print(
        "41 openings, including 16 independent initializers. 43 source references per slice."
    )


if __name__ == "__main__":
    main()
