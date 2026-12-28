#!/usr/bin/env python3
"""Check the two user-supplied 2.0.60 macOS client constructors offline.

No game event is dispatched.
"""

import argparse
import re
import struct
import subprocess

from unicorn import UC_HOOK_CODE

from itch_reference import require
from client_subscriptions import ClientSubscriptions, ORDER, RECORD as REC
from macos_machine import MachMachine, arm, mac_imports
from macos_symbols import images
from player_client_machine import REPLAY_ENDPOINT


MOD = "<graphwarrust::"
HISTORY = MOD + "function_history_recorder::FunctionHistoryRecorder>::"
MASK = (1 << 64) - 1


def direct_target(vm, pc):
    if vm.arm:
        (word,) = struct.unpack("<I", vm.rd(pc, 4))
        require(word >> 26 == 0x25, f"expected BL at {pc:#x}")
        return pc + (((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000) * 4
    require(vm.rd(pc, 1) == b"\xe8", f"expected CALL at {pc:#x}")
    return pc + 5 + struct.unpack("<i", vm.rd(pc + 1, 4))[0]


def stub_clock(vm, clock):
    """Pin one constructor call to the verified monotonic clock stub."""
    stubs = (
        subprocess.check_output(
            ["llvm-objdump", "--macho", "--indirect-symbols", "-"], input=vm.image.data
        )
        .decode()
        .split("(__TEXT,__stubs)")[1]
    )
    clocks = [
        int(x, 16)
        for x in re.findall(
            r"^(0x\w+)\s+\d+\s+_clock_gettime$",
            stubs.split("Indirect symbols")[0],
            re.M,
        )
    ]
    require([direct_target(vm, clock)] == clocks, "clock call target")
    used = []

    def time_stub(cpu, pc, size, _):
        require(cpu.reg_read(vm.args[0]) == 8 and not used, "unexpected clock call")
        vm.wr(cpu.reg_read(vm.args[1]), struct.pack("<QQ", 1234, 5678))
        cpu.reg_write(vm.result, 0)
        cpu.reg_write(vm.pc, pc + size)
        used.append(pc)

    vm.uc.hook_add(UC_HOOK_CODE, time_stub, begin=clock, end=clock)
    return used


def run(image, negative):
    vm = MachMachine(image, lse=True)
    uc, one, rq = vm.uc, image.one, vm.rq
    ctor = one(MOD + "graphwar_game_client::GraphwarGameClient>::new")
    state = one(MOD + "graphwar_game_state_manager::GraphwarGameStateManager>::new")
    history = one(HISTORY + "new")
    callback = one(HISTORY + "subscribe_to_events_event_handler::{closure#0}")
    sub = one(MOD + "graphwar_event_handler::GraphwarEventHandler>::subscribe_to_event")
    loc = 0x70ABB0 if vm.arm else 0x767748
    for i in range(22):
        p, n, line, col = struct.unpack("<QQII", vm.rd(loc + (18 - i) * 24, 24))
        require(
            (vm.rd(p, n), line, col) == (b"src/graphwar_game_client.rs", 53 + i, 17),
            f"wrong source location at slot {i + 1}",
        )
    adds = {}
    for name in image.names:
        match = re.fullmatch(
            r"<graphwarrust::graphwar_module_container::GraphwarModuleContainer>"
            r"::add_module::<graphwarrust::\w+::(\w+)>",
            name,
        )
        if match and match[1] in ORDER:
            adds[one(name)] = match[1]
    require(len(adds) == len(ORDER) == 22 and ORDER[18] == REC, "fixture and symbols")
    clock = 0x486F04 if vm.arm else 0x54A18D
    used = stub_clock(vm, clock)
    table = ClientSubscriptions(vm)
    modules, refs, sites = [], {}, {}
    mac_imports(vm, random_bytes=bytes(range(16)), mutexes={})

    def site(pc, owner):
        ret = uc.reg_read(arm.UC_ARM64_REG_LR) if vm.arm else rq(uc.reg_read(vm.sp))
        call = ret - (4 if vm.arm else 5)
        require(
            owner <= call < owner + len(image.span(owner))
            and direct_target(vm, call) == pc,
            f"wrong caller or callee at {call:#x}",
        )
        return call

    def watch(cpu, pc, size, _):
        a, b, c, d, vtable = (cpu.reg_read(reg) for reg in vm.args[:5])
        if pc in adds:
            name = adds[pc]
            table.add(name, b)
            require(
                rq(a - 8) == MASK and rq(b) == 1, "container borrow or module owner"
            )
            sites[name] = site(pc, ctor)
            if name == REC:
                require(
                    b == refs["recorder"]
                    and a == refs["registry"] + 24
                    and rq(b + 16) == 0,
                    "recorder at insert",
                )
            modules.append((a, b))
        elif pc == state:
            require(
                len(modules) == 6 and "state" not in sites and d & 255 == 0,
                "client role",
            )
            sites["state"] = site(pc, ctor)
        elif pc == history:
            require(
                len(modules) == 18 and not refs and rq(c + 16) == MASK,
                "history constructor",
            )
            sites["new"] = site(pc, ctor)
            refs.update(handler=a, queue=b, registry=c)
        elif pc == sub:
            if table.subscribe(b, c, d, vtable) == 35:
                require(
                    len(modules) == 18
                    and a == refs["handler"]
                    and rq(a) == refs["queue"],
                    "history handler or queue",
                )
                sites["sub"] = site(pc, history)
                rc = refs["recorder"] = rq(d)
                require(
                    vm.rd(rc, 72)
                    == struct.pack(
                        "<9Q", 1, 3, MASK, 0, 8, 0, rc, refs["queue"], refs["registry"]
                    ),
                    "history recorder layout",
                )

    for addr in [*adds, state, history, sub]:
        uc.hook_add(UC_HOOK_CODE, watch, begin=addr, end=addr)
    client, addr = vm.alloc(72), vm.alloc(64)
    vm.wr(addr, REPLAY_ENDPOINT)
    if vm.arm:
        uc.reg_write(arm.UC_ARM64_REG_X8, client)
        vm.invoke(ctor, addr, 0, 0, 0)
    else:
        vm.invoke(ctor, client, addr, 0, 0, 0)
    reg, queue = rq(client + 64), rq(client)
    require(
        used == [clock]
        and "state" in sites
        and len(modules) == rq(reg + 48) == 22
        and len(table.observed) == 69
        and all(a == reg + 24 for a, _ in modules),
        "final counts",
    )
    require(
        reg == refs["registry"]
        and queue == refs["queue"]
        and rq(queue) == 24
        and rq(reg + 8) == 20
        and rq(reg + 16) == 0,
        "final ownership",
    )
    require(
        table.verify(client, refs["recorder"], negative) == callback, "history callback"
    )
    print(
        f"{image.arch} client={ctor:#x} loc={loc:#x} tick={sites[ORDER[0]]:#x} "
        f"state={sites['state']:#x} slot18={sites[ORDER[17]]:#x} "
        f"history={sites['new']:#x}->{history:#x} sub={sites['sub']:#x}->{sub:#x} "
        f"add={sites[REC]:#x}->{next(k for k, v in adds.items() if v == REC):#x} "
        f"slot20={sites[ORDER[19]]:#x} callback={callback:#x} "
        f"slots={len(modules)} subscriptions={len(table.observed)} "
        f"queue_strong={rq(queue)} registry_raw_weak={rq(reg + 8)} negative={6 if negative else 0}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for item in images().values():
        run(item, args.negative)
