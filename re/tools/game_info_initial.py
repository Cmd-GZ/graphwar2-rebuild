#!/usr/bin/env python3
"""Read GameInfo at construction and after a LAN setter, without starting either service.

Check the five supplied 2.0.60 images and optional unstripped optimized players.
Use each guest's own constructor, enum layout and JSON serializer. The clock,
allocator and initial hash seed are supplied by the existing guest harnesses.
"""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_WRITE, arm64_const as arm, x86_const as x86
import crossarch_emu as a64
from history_recording_pair import ArmRoom
from lan_json_scope import SERIALIZE
from lan_lifetime_oracle import Lan, NO_INFO
from lan_tick_return import LAN, Player, method
from linux_oracle import LinuxOracle, REPO_ROOT, _require as check
from macos_history_registration import stub_clock
from macos_machine import MachMachine, STACK, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle
from player_machine import rustc_196
from windows_machine import WindowsMachine


SERVER = "graphwar_game_server::GraphwarGameServer"
MAX_WORD = (1 << 64) - 1
CASES = ((1, 4242, 1), (1, 0, 0), (0, 0, 0), (1, 65535, 1))


@dataclass
class Guest:
    label: str
    vm: object
    ctor: int
    serialize: int
    lan: int
    setter: int
    absent: int
    allocations: dict | None = None

    def construct(self, pc, slot, *args):
        vm = self.vm
        if isinstance(vm, AndroidOracle):
            vm.call(pc, args, sret=slot, max_steps=1000000)
            check(vm.uc.reg_read(arm.UC_ARM64_REG_PC) == a64.MAGIC, "constructor return")
        elif isinstance(vm, MachMachine) and vm.arm:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, slot)
            vm.invoke(pc, *args)
        else:
            vm.invoke(pc, slot, *args)

    def read_info(self, ptr):
        vm = self.vm
        buf = vm.alloc(32)
        vm.wr(buf, pack("<4Q", 256, vm.alloc(256), 0, buf))
        result = vm.invoke(self.serialize, ptr, buf + 24)
        check((result[0] if isinstance(vm, WindowsMachine) else result) == 0, "serialize")
        cap, data, n = unpack("<3Q", vm.rd(buf, 24))
        check(0 < n <= cap <= 256, "room summary length")
        return vm.rd(data, n)

    def verify_server(self, expected):
        vm = self.vm
        offset = 32 if isinstance(vm, MachMachine) else 24
        for present, port, flag in CASES:
            slot = vm.alloc(128)
            vm.wr(slot, b"\xcc" * 128)
            self.construct(self.ctor, slot, present, port, flag)
            info, dirty = unpack("<2Q", vm.rd(slot + 72, 16))
            if self.allocations is not None:
                sizes = [self.allocations[p] for p in (info, dirty)]
                check(sizes == ([104, 32] if offset == 32 else [(96, 8), (24, 8)]), sizes)
            for ptr in (info, dirty):
                check(vm.rd(ptr, 16) == pack("<2Q", 1, 1), "Arc counts")
            check(vm.rd(dirty + (25 if offset == 32 else 21), 1) == b"\0", "initial update")
            tag, value, cached, _, enabled = unpack("<4HB", vm.rd(slot + 112, 9))
            check(
                (tag, cached, enabled) == (present, 0, flag) and (not tag or value == port),
                "requested port",
            )
            payload = self.read_info(info + offset)
            check(payload == expected, (self.label, port, payload))
        return offset

    def set_info(self, slot):
        vm = self.vm
        text = vm.new(4, 1) if isinstance(vm, Player) else vm.alloc(4)
        name = vm.alloc(24)
        vm.wr(text, b"room")
        vm.wr(name, pack("<3Q", 4, text, 4))
        args = (slot, name, 1, 2, 35245, 1, 0, 1, 2, 1)
        if isinstance(vm, WindowsMachine):
            vm.wr(vm.SP + 40, pack("<6Q", *args[4:]))
            vm.invoke(self.setter, *args[:4])
        elif isinstance(vm, AndroidOracle):
            vm.wr((a64.STACK + a64.STACK_SZ - 0x2000) & -16, pack("<2Q", *args[8:]))
            vm.invoke(self.setter, *args[:8])
        elif isinstance(vm, MachMachine) and vm.arm:
            vm.wr(STACK, bytes(args[8:]))
            vm.invoke(self.setter, *args[:8])
        else:
            if isinstance(vm, MachMachine):
                stack = STACK
            elif isinstance(vm, Player):
                stack = vm.STACK_BASE + vm.STACK_SIZE - 0x2000
            else:
                import emu

                stack = ((emu.STACK + emu.STACK_SZ - 0x1000) & -16) + 8
            vm.wr(stack, pack("<4Q", *args[6:]))
            vm.invoke(self.setter, *args[:6])

    def verify_lan(self, expected):
        vm = self.vm
        slot, writes = vm.alloc(208), []
        vm.wr(slot, b"\xcc" * 208)
        pc = (
            arm.UC_ARM64_REG_PC
            if isinstance(vm, AndroidOracle) or getattr(vm, "arm", False)
            else x86.UC_X86_REG_RIP
        )

        def watch(u, _kind, ptr, n, val, _):
            writes.append((ptr - slot, n, val & MAX_WORD, u.reg_read(pc)))

        handle = vm.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=slot, end=slot + 71)
        self.construct(self.lan, slot, 5337)
        vm.uc.hook_del(handle)
        check([w[:3] for w in writes] == [(0, 8, self.absent)], (self.label, writes))
        check(vm.rq(slot) == self.absent and vm.rd(slot + 8, 64) == b"\xcc" * 64, "absent info")
        self.set_info(slot)
        payload = self.read_info(slot)
        check(payload == expected, (self.label, payload))
        return writes[0][3]


def references():
    linux = LinuxOracle()
    Lan(linux)
    yield Guest("Linux", linux, 0x44F560, 0x5060D0, 0x457480, 0x4572C0, NO_INFO)
    android = AndroidOracle()
    Lan(android)
    yield Guest("Android", android, 0x482CC4, 0x46B210, 0x3DE064, 0x3DDEB4, NO_INFO)
    win = WindowsMachine()
    allocations = win.memory_imports()
    seed = win.alloc(24)
    win.wr(seed, pack("<3Q", 12345, 67890, 1))
    win.hook(win.pe.image_base + 0xE2700, lambda *_: seed)
    win.hook(win.pe.image_base + 0x12F2D10, lambda *_: (100, 0))

    def find(fragment):
        [pc] = {pc for pc, names in win.text.items() if any(fragment in name for name in names)}
        return pc

    yield Guest(
        "Windows",
        win,
        find("GraphwarGameServer3new17h"),
        find("graphwar_game_info..GameInfo$GT$9serialize17h"),
        find("GraphwarLanBroadcasterV63new17h"),
        find("GraphwarLanBroadcasterV613set_room_info17h"),
        NO_INFO,
        allocations,
    )
    macs = images()
    check({image.arch for image in macs.values()} == {"x86_64", "arm64"})
    for image in macs.values():
        vm = MachMachine(image, lse=True)
        allocations = mac_imports(vm, mutexes={}, random_bytes=pack("<2Q", 2345, 4567))
        clock = 0x486F04 if vm.arm else 0x54A18D
        used = stub_clock(vm, clock)
        serializer = (
            "<graphwarrust::graphwar_game_info::GameInfo as serde::ser::Serialize>"
            "::serialize::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>"
        )
        yield Guest(
            "macOS " + image.arch,
            vm,
            image.one(f"<graphwarrust::{SERVER}>::new"),
            image.one(serializer),
            image.one(f"<graphwarrust::{LAN}>::new"),
            image.one(f"<graphwarrust::{LAN}>::set_room_info"),
            MAX_WORD,
            allocations,
        )
        check(used == [clock], "LAN time")


def player(path, android):
    if android:
        vm = ArmRoom(path)
        symbols = vm.names
    else:
        vm = Player(path)
        vm.now = 0
        symbols = vm.symbols

    def site(owner, name):
        if not android:
            return method(vm, owner, name)
        [pc] = {p for p, n in symbols if n == f"<gw2_rebuild::{owner}>::{name}"}
        return pc

    [serializer] = {p for p, n in symbols if n in SERIALIZE}
    return Guest(
        str(path),
        vm,
        site(SERVER, "new"),
        serializer,
        site(LAN, "new"),
        site(LAN, "set_room_info"),
        NO_INFO if rustc_196(path) else MAX_WORD,
        None if android else vm.blocks,
    )


def packed(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--android", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("Guest checks require assertions")
    fixture = REPO_ROOT / "re/fixtures/server_lifetime_truth.jsonl"
    [row] = [
        r for r in map(json.loads, fixture.read_text().splitlines()) if r["case"] == "constructor"
    ]
    initial = row["initial"]["info"]
    check(len(initial) == 9 and initial["address"] == "[::]:0")
    room = dict(
        initial,
        room_name="room",
        game_state="Setup",
        current_player_count=2,
        address="[::1]:35245",
        axis_mode="OnlyMain",
        turn_mode="SimultaneousTurns",
        time_mode="Timer2m",
        locked=True,
    )

    def run(guest):
        offset = guest.verify_server(packed(initial))
        store = guest.verify_lan(packed(room))
        base = guest.vm.pe.image_base if isinstance(guest.vm, WindowsMachine) else 0
        print(
            f"{guest.label} new={guest.ctor - base:#x} info=+{offset} serialize={guest.serialize - base:#x} "
            f"LAN={guest.lan - base:#x} None={store - base:#x} set={guest.setter - base:#x} "
            f"4 server summaries, absent and set"
        )

    for guest in references():
        run(guest)
    for android, paths in ((False, args.player), (True, args.android)):
        for path in paths:
            run(player(path, android))


if __name__ == "__main__":
    main()
