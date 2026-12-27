#!/usr/bin/env python3
"""Check the computer manager's constructor, callback and spawn boundaries.

Four 2.0.60 constructors run in Unicorn with a fresh handler and no worker.
Their table entries run with a dead weak target. The lookup and spawn chains
are static checks. Optional Linux v0 inputs compare lexical names only.
"""

import argparse
from collections import defaultdict
from pathlib import Path
import struct
import subprocess

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x

from button_callbacks import slots
from crossarch_emu import SO_ANDROID
from linux_oracle import LinuxOracle, _require as check
from macos_history import tsv
from macos_machine import MachMachine, mac_imports
from macos_symbols import Mach, slices
from manager_callbacks import handler_inputs
from manager_constructor_oracle import ArmClient
from module_container_oracle import targets
from player_machine import BOT_SPAWNS
from weak_callbacks import observe_weak

OWNER = "GraphwarComputerPlayerManager"
BOT = f"graphwarrust::graphwar_computer_player_manager::{OWNER}"
SUB = "subscribe_to_events_event_handler"
HANDLERS = ("handle_tick", "handle_turn_info_event", "handle_entity_removed_event")
LABELS = ("tick_event", "turn_info_event", "entity_removed_event")
TAGS = (0, 43, 14)
MODULES = ("Obstacle", "PlanePos", "Life", "Turn", "Function", "Team", "Mode")
CYCLIC = f"<alloc::rc::Rc<core::cell::RefCell<{BOT}>>>::new_cyclic_in::"
SPAWN = BOT_SPAWNS[0]
THREAD = f"<{BOT}>::handle_turn_info_event::{{closure#2}}, ()"
# new, new_cyclic_in, subscribe_to_event, WeakCaller::call, spawn_unchecked, ordered callers.
EDGES = {
    "linux": (0x47A720, 0x522890, 0x3D38F0, 0x3D1850, 0x438D20, (0x47A7A5, 0x47A7FA, 0x47A84B)),
    "android": (0x4B02A4, 0x4181E8, 0x486BC8, 0x3D6600, 0x48FD60, (0x4B0334, 0x4B0388, 0x4B03DC)),
    "mac_x86_64": (0x192450, 0x745B0, 0x33040, 0x6DA10, 0x2B7A0, (0x1924D6, 0x192528, 0x192576)),
    "mac_arm64": (0x967BC, 0x28CD4, 0xEDE7C, 0x20C3C, 0x145354, (0x9684C, 0x968A0, 0x968F4)),
}


def nm(path):
    symbols = defaultdict(set)
    raw = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    for row in raw.splitlines():
        addr, _, name = row.split(maxsplit=2)
        if OWNER in name or name in (
            "alloc::rc::Rc<T,A>::new_cyclic_in",
            "std::thread::lifecycle::spawn_unchecked",
        ):
            symbols[name].add(int(addr, 16))
    return symbols


def original(arch, image=None):
    ctor, cyclic, subscribe, weak, spawn, sites = EDGES[arch]
    a64 = arch in ("android", "mac_arm64")
    if image:
        vm = MachMachine(image, lse=True)
        mac_imports(vm, random_bytes=struct.pack("<QQ", 17, 19))
    else:
        vm = ArmClient() if a64 else LinuxOracle()
    regs = (
        [arm.UC_ARM64_REG_X0 + i for i in range(5)]
        if a64
        else [
            x.UC_X86_REG_RDI,
            x.UC_X86_REG_RSI,
            x.UC_X86_REG_RDX,
            x.UC_X86_REG_RCX,
            x.UC_X86_REG_R8,
        ]
    )
    handler, queue, container = handler_inputs(vm)
    records, calls = [], []

    def enter(u, pc, *_):
        calls.append(pc)
        if pc == cyclic:
            return
        h, label, n, data, table = (u.reg_read(r) for r in regs)
        rc = vm.rq(data)
        i = len(records)
        if a64:
            site = u.reg_read(arm.UC_ARM64_REG_LR) - 4
        else:
            ret = vm.rq(u.reg_read(x.UC_X86_REG_RSP))
            site = ret - (6 if arch == "linux" else 5)
        check(
            i < 3
            and h == handler
            and n == len(LABELS[i])
            and (site, vm.rd(label, n).decode()) == (sites[i], LABELS[i]),
            "subscription",
        )
        check(
            struct.unpack("<2Qq3Q", vm.rd(rc, 48)) == (1, 3 + i, -1, rc, queue, container),
            "weak capture",
        )
        records.append((data, table))

    for pc in (cyclic, subscribe):
        vm.uc.hook_add(UC_HOOK_CODE, enter, begin=pc, end=pc)
    rc = vm.invoke(ctor, handler, queue, container)
    check(calls == [cyclic, subscribe, subscribe, subscribe], "constructor order")
    check(struct.unpack("<6Q", vm.rd(rc, 48)) == (1, 5, 0, rc, queue, container), "owner")
    check(vm.rq(rc + 72) == 0 and vm.rq(handler + 32) == 3, "table lengths")
    actual = {}
    for entry in LinuxOracle.buckets(vm, handler + 8, 56):
        [slot] = LinuxOracle.buckets(vm, entry + 8, 24)
        tag = vm.rq(entry)
        check(tag not in actual, "duplicate subscription")
        actual[tag] = struct.unpack("<I4xQQ", vm.rd(slot, 24))
    check(actual == {t: (i + 1, *records[i]) for i, t in enumerate(TAGS)}, "installed table")
    rows = [r for r in tsv("manager_callbacks.tsv") if r["owner"] == OWNER]
    methods = []
    for i, ((data, table), row) in enumerate(zip(records, rows, strict=True)):
        size, once, body = slots(vm.rd, table)
        check(
            (row["method"], int(row["ordinal"]), row["consumer"], row["target"])
            == (SUB, i, LABELS[i], HANDLERS[i]),
            "event owner",
        )
        check(size == 8 and vm.rq(data) == rc, "capture layout")
        wanted = [int(row[f"{arch}_{field}"], 16) for field in ("caller", "vt", "once", "body")]
        check([ctor, table, once, body] == wanted, "constructor and table slots")
        dispatch, target, forwarded = observe_weak(vm, [weak], once, body, arm=a64)
        check(dispatch == weak and forwarded, "weak call")
        if image:
            check(image.one(f"<{BOT}>::{SUB}::{{closure#{i}}}") == body, "Mac subscriber")
            check(image.one(f"<{BOT}>::{HANDLERS[i]}") == target, "Mac target")
        else:
            check(target == int(row[f"{arch}_target"], 16), "ELF target")
        methods.append(target)

    md = Cs(CS_ARCH_ARM64, 0) if a64 else Cs(CS_ARCH_X86, CS_MODE_64)

    def direct(pc, size, expected):
        found = []
        for site, _, op, arg in md.disasm_lite(vm.rd(pc, size), pc):
            if op == ("bl" if a64 else "call") and arg.startswith(("#0x", "0x")):
                dst = int(arg.lstrip("#"), 0)
                if dst in expected:
                    found.append((site, dst))
        check([dst for _, dst in found] == expected, (arch, hex(pc), found))
        return ",".join(f"{s:#x}" for s, _ in found)

    cyc = direct(ctor, sites[0] - ctor, [cyclic])
    if image:
        check(image.one(f"<{BOT}>::new") == ctor, "Mac constructor")
        check(image.one(CYCLIC + f"<<{BOT}>::new::{{closure#0}}>") == cyclic, "new capture")
        aliases = sum(cyclic in values for values in image.names.values())
        check(aliases == (2 if a64 else 3), "folded cyclic functions")
        check(image.one(SPAWN + f"<{THREAD}>") == spawn, "spawn ownership")
        check(sum(spawn in vs for vs in image.names.values()) == 1, "ambiguous spawn")
        short = image.one("std::sys::backtrace::__rust_begin_short_backtrace::<" + THREAD + ">")
        worker = image.one(f"<{BOT}>::computer_function_thread")
        print(
            arch,
            "cyclic aliases",
            aliases,
            "worker call",
            direct(short, len(image.span(short)), [worker]),
        )
        lookups = []
        for name in MODULES:
            suffix = f"::Graphwar{name}Manager>"
            [pc] = [
                p
                for k, vals in image.names.items()
                if "::get_module_wk::<" in k and k.endswith(suffix)
                for p in vals
            ]
            lookups.append(pc)
        bound = len(image.span(methods[1]))
    else:
        t = {n: wk for n, _, _, _, wk in targets("arm64" if a64 else "x86")}
        lookups = [t[f"Graphwar{n}Manager"] for n in MODULES]
        bound = (0x4AFEF0 if a64 else 0x47A520) - methods[1]
        if a64:
            syms = nm(SO_ANDROID)
            closure = BOT + "::handle_turn_info_event::{{closure}}"
            for name, pc in [
                (BOT + "::new", ctor),
                ("alloc::rc::Rc<T,A>::new_cyclic_in", cyclic),
                (BOT + "::handle_turn_info_event", methods[1]),
                ("std::thread::lifecycle::spawn_unchecked", spawn),
                ("core::ptr::drop_in_place<" + BOT + "::new::{{closure}}>", 0x4168F0),
                ("core::ptr::drop_in_place<" + closure + ">", 0x49286C),
                (
                    "core::ptr::drop_in_place<std::thread::lifecycle::spawn_unchecked<"
                    + closure
                    + ",()>::{{closure}}>",
                    0x493130,
                ),
            ]:
                check(pc in syms[name], ("Android lexical path", name))
            check(
                syms[BOT + "::" + SUB + "::{{closure}}"] == {0x4B0214, 0x4B0244, 0x4B0274},
                "closure names",
            )
    sites = direct(methods[1], bound, lookups + [spawn])
    print(
        arch,
        f"new {ctor:#x} cyclic {cyc} weak 3/4/5 borrow -1, returned 5/0, turn {methods[1]:#x} sites {sites}",
    )


def player(path, previous):
    with path.open("rb") as f:
        header = f.read(20)
    check(
        header[:7] == b"\x7fELF\x02\x01\x01" and header[16:] == struct.pack("<HH", 3, 62),
        "expected a Linux x86-64 library",
    )
    prefix = BOT.replace("graphwarrust::", "gw2_rebuild::")
    names = {k.replace(prefix, BOT) for k in nm(path) if prefix in k}
    cyclic = {s.removeprefix(CYCLIC) for s in names if s.startswith(CYCLIC)}
    launches = [s.removeprefix(prefix) for prefix in BOT_SPAWNS for s in names if s.startswith(prefix)]
    check(len(launches) == 1, ("typed worker launch", launches))
    spawn = set(launches)
    ctor = f"<{BOT}>::new"
    turn = f"<{BOT}>::handle_turn_info_event"
    if previous:
        owner = f"<{BOT}>::register"
        args = (
            ctor + "::{closure#0}",
            f"<{BOT}>::with_worker::{{closure#0}}",
            f"<{BOT}>::with_worker::{{closure#1}}",
        )
        check(cyclic == {f"<{owner}<{a}>::{{closure#0}}>" for a in args}, "previous register")
        check(spawn == {f"<{turn}::{{closure#0}}::{{closure#0}}, ()>"}, "previous spawn")
    else:
        check(cyclic == {f"<{ctor}::{{closure#0}}>"}, ("new_cyclic owner", sorted(cyclic)))
        check(spawn == {f"<{THREAD}>"}, ("thread closure owner", sorted(spawn)))
        subscribers = {k for k in names if k.startswith(f"<{BOT}>::{SUB}::")}
        check(
            subscribers == {f"<{BOT}>::{SUB}::{{closure#{i}}}" for i in range(3)},
            ("subscriber owners", sorted(subscribers)),
        )
    print("previous" if previous else "current", "v0 lexical identities", len(cyclic), len(spawn))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", default=[], type=Path)
    parser.add_argument("--previous", action="append", default=[], type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O for guest checks")
    original("linux")
    original("android")
    for arch, data in slices().items():
        original("mac_" + arch, Mach(arch, data, extra_crates=(b"",)))
    for path in args.previous:
        player(path, True)
    for path in args.player:
        player(path, False)


if __name__ == "__main__":
    main()
