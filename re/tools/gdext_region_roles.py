#!/usr/bin/env python3
"""Four Linux wrappers carrying game checks in M6's historical gdext region.

Read pinned binaries, never load them. Mac names identify closure parents
on Mac. The stripped Linux monomorph names remain inferences.
"""

import argparse
from collections import defaultdict
from pathlib import Path
import subprocess
import struct

from addr_probe import Ctx
from linux_history_contracts import CS, relative
from linux_history_names import check, LINUX
from macos_symbols import MAC, DYLIB, Mach, slices
from replay_clock_operators import SUB, NOW
from player_machine import player_elf_machines
from teamwork_gdext_near import projection
from v3_task_e_gdext import LinuxElf

INIT = "godot_core::init::ffi_initialize_layer"
EXT = "graphwarrust::GraphwarExtension"
HOOK = f"{INIT}<{EXT}>"
HANDLER = f"godot_core::private::handle_panic::<{HOOK}::{{closure#0}}, {HOOK}::{{closure#1}}, ()>"
HELP = "<graphwarrust::graphwar_root_node::GraphwarRootNode>::print_help_and_exit_if_requested"
TEAM = "<graphwarrust::graphwar_team_manager::GraphwarTeamManager>::get_team"
HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>"
CTRL = "godot_core::gen::classes::control::re_export::"
SETUP = "graphwarrust::graphwar_setup_control::GraphwarSetupControl"
LAN = "graphwarrust::graphwar_lan_broadcaster_v6::"
STATE = "std::hash::random::RandomState"
PRODUCERS = (
    f"{INIT}::<{EXT}>",
    f"<{SETUP} as {CTRL}IControl>::process",
    f"<{LAN}GraphwarLanBroadcasterV6>::process",
)
# Order matters: init, the first then second team, and LAN.
PARENTS = (0x4361A0, 0x4D3180, 0x457790)
MAC_PARENTS = (0x41AD0, 0x155750, 0x510E0)
SITES = (0x4361C3, 0x4D3686, 0x4D3886, 0x457C29)
MAC_SITES = (0x41AF7, 0x155C44, 0x155E45, 0x5170A)
SUBJECTS = (0x420F10, 0x444760, 0x443DE0, 0x4451C0)
MAC_SUBJECTS = (0xEF090, 0x1067C0, 0x106A00, 0x106410)
LAN_ROLES = {
    "process": "process",
    "clock": "process",
    "expire": "expire<&<std::time::Instant>::now>",
}


def labels(lan):
    entries = f"<hashbrown::map::HashMap<u32, godot_core::obj::gd::Gd<{CTRL}Control>, {STATE}>>"
    rooms = f"<hashbrown::map::HashMap<core::net::socket_addr::SocketAddr, {LAN}LanGameInfoInt, {STATE}>>"
    return (
        HANDLER,
        *(
            f"{entries}::retain::<<{SETUP}>::remove_old_players::{{closure#{i}}}>"
            for i in range(2)
        ),
        f"{rooms}::retain::<<{LAN}GraphwarLanBroadcasterV6>::{LAN_ROLES[lan]}::{{closure#0}}>",
    )


def disasm(buf, pc):
    ins = list(CS.disasm(buf, pc))
    check(sum(i.size for i in ins) == len(buf), "incomplete disassembly")
    return ins


def elf(c, pc):
    a, b = c.fde_extent(pc)
    check(a == pc, "not a function start")
    return disasm(c.read(a, b - a), pc)


def byname(names, token):
    hits = [p for p, ns in names.items() if token in ns]
    check(len(hits) == 1 and names[hits[0]] == {token}, f"symbol or alias: {token}")
    return hits[0]


def calls(ops, rel):
    return [
        (j, rel.get(r, r))
        for j, i in enumerate(ops)
        if i.mnemonic == "call" and (r := relative(i)) is not None
    ]


def links(read, parents, subjects, rel):
    out = []
    for owner, targets in zip(
        parents, (subjects[:1], subjects[1:3], subjects[3:]), strict=True
    ):
        ops = read(owner)
        direct = [(j, t) for j, t in calls(ops, rel) if t in subjects]
        check(tuple(t for _, t in direct) == targets, "caller or order")
        for j, t in direct:
            if t == subjects[3]:
                check(
                    any(
                        i.mnemonic == "lea"
                        and i.op_str.startswith("rdi, [")
                        and i.op_str.endswith(" + 0x78]")
                        for i in ops[j - 3 : j]
                    ),
                    "room map",
                )
            out.append(ops[j].address)
    return tuple(out)


def init(ops, rel, core, help_fn):
    sites = calls(ops, rel)
    check(
        [v for _, v in sites[:6]] == [core, help_fn, core, core, core, help_fn],
        "help paths",
    )
    first = ops[sites[0][0]].address
    common = ops[sites[3][0]].address
    last = ops[sites[4][0]].address
    branches = [
        (i.mnemonic, i.operands[0].imm)
        for i in ops[: sites[0][0]]
        if i.mnemonic in ("je", "jne")
    ]
    check(
        [m for m, _ in branches] == ["je", "jne", "jne"]
        and branches[1] == branches[2]
        and first < branches[1][1] < common < branches[0][1] < last,
        "core or scene",
    )
    check(
        any(
            i.mnemonic == "cmp" and i.op_str.endswith(", 2") for i in ops[: sites[0][0]]
        ),
        "scene tag",
    )


def team(ops, rel, h, get, side, *, player=False):
    edges = calls(ops, rel)
    check([v for _, v in edges] == [h, get], "player hash and team query")
    j = edges[1][0] + 1
    test = ops[j].mnemonic + " " + ops[j].op_str
    jump = ops[j + 1 + (ops[j + 1].mnemonic == "mov")]
    variants = [(("test al, al", "je"),), (("test al, 1", "jne"),)]
    if player:
        variants[1] += (("cmp al, 1", "je"),)
    check(
        (test, jump.mnemonic) in variants[side]
        and ops[0].address < jump.operands[0].imm < ops[edges[0][0]].address,
        "team predicate",
    )
    return test + " " + jump.mnemonic


def expiry(ops, rel, expected):
    edges = calls(ops, rel)
    check([v for _, v in edges] == expected, "clock, duration and release")
    now, dur, free = [j for j, _ in edges]
    check(
        ops[now - 3].mnemonic == "imul"
        and ops[now - 3].op_str.endswith(", 0x78")
        and ops[now - 2].op_str.endswith(" - 0x10]")
        and ops[now - 1].op_str.endswith(" - 8]"),
        "seen_at",
    )
    cmp, jump = ops[dur + 1 : dur + 3]
    check(
        (cmp.mnemonic, cmp.op_str, jump.mnemonic) == ("cmp", "rax, 0xa", "jb")
        and ops[0].address < jump.operands[0].imm < ops[now - 3].address,
        "TTL",
    )
    writes = [i.op_str for i in ops[dur + 3 : free] if i.mnemonic == "mov"]
    check(
        all(
            t in writes
            for t in (
                "byte ptr [rdi + rax], dl",
                "byte ptr [rdi + rcx + 0x10], dl",
                "qword ptr [rsi + 0x18], rax",
            )
        ),
        "control bytes and count",
    )
    check(
        ops[free - 1].op_str == "edx, 1" and ops[free - 2].op_str.endswith(" - 0x50]"),
        "expired string",
    )


def broadcast(ops, rel, retain, now, delta, *, borrowed=False):
    """Check the clock after retain, its arguments and both ways to exceed one second."""
    calls_here = calls(ops, rel)
    [k] = [j for j, (_, target) in enumerate(calls_here) if target == retain]
    items = calls_here[k : k + 4]
    check(
        len(items) == 4 and [v for _, v in items[:3]] == [retain, now, delta],
        "broadcast calls",
    )
    start, wake, calc, enter = (j for j, _ in items)
    guard = ops[wake - 1]
    check(guard.mnemonic in ("je", "jo") and start < wake - 1, "room present")
    skip = guard.operands[0].imm
    go = ops[enter].address
    check(go < skip, "broadcast exit")
    abi = [i.mnemonic + " " + i.op_str for i in ops[wake + 1 : calc]]
    obj = ops[wake - 2].op_str.split("[")[-1].split("]")[0]
    if borrowed:
        check(
            [i.mnemonic for i in ops[wake + 1 : calc]] == ["mov"] * 4 + ["lea", "mov"]
            and abi[2:4]
            == [
                f"mov rsi, qword ptr [{obj} + 0x48]",
                f"mov edx, dword ptr [{obj} + 0x50]",
            ],
            "borrowed clock",
        )
    else:
        check(
            abi
            == [
                f"mov r8, qword ptr [{obj} + 0x48]",
                f"mov ecx, dword ptr [{obj} + 0x50]",
                "mov rdi, rax",
                "mov esi, edx",
                "mov rdx, r8",
            ],
            "value clock",
        )
    gate = [i.mnemonic + " " + i.op_str for i in ops[calc + 1 : enter]]
    check(
        gate
        in (
            [
                "test rax, rax",
                f"je {skip:#x}",
                "cmp rax, 1",
                f"jne {go:#x}",
                "test edx, edx",
                f"je {skip:#x}",
            ],
            [
                "cmp rax, 1",
                f"jne {ops[enter - 2].address:#x}",
                "test edx, edx",
                f"jne {go:#x}",
                f"jmp {skip:#x}",
                "test rax, rax",
                f"je {skip:#x}",
            ],
        ),
        "broadcast cutoff",
    )
    return ops[wake].address, ops[calc].address


def mutation(ops, index, change):
    item = ops[index]
    buf = bytes(item.bytes)
    altered = change(buf)
    check(len(buf) == len(altered) and buf != altered, "bad control")
    return ops[:index] + disasm(altered, item.address) + ops[index + 1 :]


def reject(message, fn, *args):
    try:
        fn(*args)
    except ValueError as err:
        if str(err) == message:
            return
        raise
    raise AssertionError("accepted " + message)


def linux(negative):
    e = LinuxElf(LINUX)
    c = Ctx(LINUX)

    def read(pc):
        return elf(c, pc)

    bounds = projection()
    check(all(c.fde_extent(p) == bounds[p] for p in SUBJECTS), "M6 extents")
    check(links(read, PARENTS, SUBJECTS, c.rel) == SITES, "Linux sites")
    init(read(SUBJECTS[0]), c.rel, 0x8B8FE0, 0x3B5290)
    for side, p in enumerate(SUBJECTS[1:3]):
        team(read(p), c.rel, 0x47DEC0, 0x3C2120, side)
    room = read(SUBJECTS[3])
    times = [0x8F3A10, 0x90CDD0, 0x528070]
    expiry(room, c.rel, times)
    poll = read(PARENTS[-1])
    check(
        broadcast(poll, c.rel, SUBJECTS[-1], *times[:2]) == (0x457C39, 0x457C4E),
        "Linux broadcast sites",
    )
    check(
        [(room[j].address, relative(room[j])) for j, t in calls(room, c.rel)]
        == [(0x445276, 0x9BA8F8), (0x445286, 0x9BAF28), (0x445348, 0x9BA5A0)],
        "LAN slots",
    )
    if negative:
        j = next(k for k, i in enumerate(poll) if i.address == 0x457C5D)
        reject(
            "broadcast cutoff",
            broadcast,
            mutation(poll, j, lambda b: b[:-1] + bytes([2])),
            c.rel,
            SUBJECTS[-1],
            *times[:2],
        )
        reject(
            "broadcast calls",
            broadcast,
            poll,
            c.rel | {0x9BAF28: 0x8F3A10},
            SUBJECTS[-1],
            *times[:2],
        )
        reject("help paths", init, read(SUBJECTS[0]), c.rel, 0x8B8FE0, 0x3C2120)
        reject(
            "caller or order",
            links,
            read,
            PARENTS,
            (SUBJECTS[0], SUBJECTS[2], SUBJECTS[1], SUBJECTS[3]),
            c.rel,
        )
        for side, p in enumerate(SUBJECTS[1:3]):
            reject("team predicate", team, read(p), c.rel, 0x47DEC0, 0x3C2120, 1 - side)
        for addr in (0x44528C, 0x445290):
            idx = next(k for k, i in enumerate(room) if i.address == addr)

            def alter(b):
                return (
                    b[:-1] + bytes([b[-1] + 1])
                    if addr == 0x44528C
                    else bytes([0x76]) + b[1:]
                )

            reject("TTL", expiry, mutation(room, idx, alter), c.rel, times)
        reject(
            "clock, duration and release",
            expiry,
            room,
            c.rel | {0x9BA8F8: 0x90CDD0},
            times,
        )
    e.scan_refs(set(SUBJECTS) | {0x3C2530}, set())
    check(e.reloc(0x9BAC98) == 0x3C2530 and e.callers_of(0x3C2530), "GOT control")
    for p, caller in zip(
        SUBJECTS, (PARENTS[0], PARENTS[1], PARENTS[1], PARENTS[2]), strict=True
    ):
        check(
            e.callers_of(p) == [caller] and e.call_sites_of(p) == 1,
            "Linux caller count",
        )
    print("Linux: 4 direct sites in 3 callers, predicates checked")


def mac():
    m = Mach(
        "x86_64",
        slices(MAC / DYLIB)["x86_64"],
        extra_crates=(b"3std", b"__rust_dealloc"),
    )
    names = defaultdict(set)
    for name, pcs in m.names.items():
        for pc in pcs:
            names[pc].add(name)

    def read(p):
        buf = m.span(p)
        if p != 0x510E0:
            return disasm(buf, p)
        # There is a four-way jump table before the next LC_FUNCTION_STARTS entry.
        tab = 0x51C64
        ops = disasm(buf[: tab - p], p)
        bypc = {i.address: i for i in ops}
        offsets = struct.unpack_from("<4i", buf, tab - p)
        check(
            relative(bypc[0x511F1]) == tab
            and bypc[0x511ED].op_str == "r12d, 3"
            and [tab + x for x in offsets] == [0x51201, 0x5162C, 0x5142C, 0x51472]
            and all(tab + x in bypc for x in offsets),
            "LAN inline table",
        )
        return ops

    check(tuple(byname(names, n) for n in PRODUCERS) == MAC_PARENTS, "Mac producers")
    check(
        tuple(byname(names, n) for n in labels("process")) == MAC_SUBJECTS,
        "Mac closure parents",
    )
    check(links(read, MAC_PARENTS, MAC_SUBJECTS, {}) == MAC_SITES, "Mac sites")
    init(read(MAC_SUBJECTS[0]), {}, 0x506170, byname(names, HELP))
    for side, p in enumerate(MAC_SUBJECTS[1:3]):
        team(read(p), {}, byname(names, HASH), byname(names, TEAM), side)
    times = [byname(names, k) for k in (NOW, SUB, "__rustc::__rust_dealloc")]
    check(times == [0x548BF0, 0x563310, 0x1963D0], "Mac operators")
    expiry(read(MAC_SUBJECTS[3]), {}, times)
    check(
        broadcast(read(MAC_PARENTS[-1]), {}, MAC_SUBJECTS[-1], *times[:2])
        == (0x51719, 0x5172E),
        "Mac broadcast sites",
    )
    print("Mac Intel: handle_panic, remove_old_players #0/#1 and Lan V6 process #0")


def history():
    from macos_history import load
    from macos_closures import direct_calls

    sites = [
        (0x6A340, 0x6A8E4, 0xAD4F0),
        (0x70040, 0x705E4, 0x23030),
        (0x1827C0, 0x182DEA, 0x18ACB0),
        (0x510E0, 0x5170A, 0x106410),
    ]
    symbol = labels("process")[3]
    for (version, arches), (owner, site, target) in zip(
        load()[0].items(), sites, strict=True
    ):
        m = arches["x86_64"]
        check(
            m.names.get(PRODUCERS[2]) == {owner} and m.names.get(symbol) == {target},
            "Mac Intel LAN owner or closure",
        )
        check(
            [pc for pc, t in direct_calls(m, owner) if t == target] == [site],
            "Mac Intel LAN site",
        )
        check(symbol not in arches["arm64"].names, "review ARM LAN symbol")
        print(
            f"{version} Mac Intel {owner:#x} at {site:#x} -> {target:#x}, no exact ARM symbol"
        )


def player(path, lan):
    c = Ctx(path)
    names = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-nC", "--defined-only", path], text=True
    ).splitlines():
        cols = line.split(None, 2)
        if len(cols) == 3 and cols[1] in ("t", "T"):
            names[int(cols[0], 16)].add(cols[2])

    def find(token):
        return byname(names, token.replace("graphwarrust", "gw2_rebuild"))

    def read(p):
        return elf(c, p)

    parents = tuple(find(n) for n in PRODUCERS)
    init_fn = find(f"{INIT}::try_load::<{EXT}>")
    subs = (init_fn, *(find(n) for n in labels(lan)[1:]))
    sites = links(read, parents, subs, c.rel)
    help_fn = find(HELP)
    check(
        [i.mnemonic for i in read(init_fn) if c.rel.get(relative(i)) == help_fn]
        == ["call", "jmp"],
        "player help",
    )
    preds = [
        team(read(p), c.rel, find(HASH), find(TEAM), side, player=True)
        for side, p in enumerate(subs[1:3])
    ]
    now = find("<std::time::Instant>::now")
    release = find("__rustc::__rust_dealloc")
    # The compiled symbol may have both names at the same address.
    aliases = {
        "<std::time::Instant>::" + n
        for n in ("duration_since", "saturating_duration_since")
    }
    hits = [a for a, ns in names.items() if ns & aliases]
    check(len(hits) == 1 and names[hits[0]] == aliases, "clock aliases")
    borrowed = lan != "process"
    delta = hits[0] if borrowed else find(SUB)
    expiry(read(subs[3]), c.rel, [now, delta, release])
    wake, calc = broadcast(
        read(parents[-1]), c.rel, subs[-1], now, delta, borrowed=borrowed
    )
    print(f"broadcast {wake:#x} {calc:#x} {'duration aliases' if borrowed else 'Sub'}")
    print(
        "Player",
        path.parent.name,
        path.name,
        [(hex(a), hex(b)) for a, b in zip(sites, subs)],
        preds,
        lan,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--history",
        action="store_true",
        help="also check Mac V6 symbols across four releases",
    )
    for key in LAN_ROLES:
        parser.add_argument("--" + key, action="append", type=Path, default=[])
    args = parser.parse_args()
    check(__debug__, "run without -O")
    linux(args.negative)
    if args.negative:
        print("Linux: nine wrong links, predicates or timing checks rejected")
    mac()
    if args.history:
        history()
    paths = {key: getattr(args, key) for key in LAN_ROLES}
    machines = player_elf_machines(*paths.values())
    if not machines:
        print("Player comparison NOT RUN")
    for key, group in paths.items():
        for path in group:
            check(machines[path] == 62, "expected x86_64")
            player(path, key)


if __name__ == "__main__":
    main()
