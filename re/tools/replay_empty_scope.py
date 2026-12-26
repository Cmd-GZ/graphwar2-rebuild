#!/usr/bin/env python3
"""Run the empty interval and replay navigation on five 2.0.60 release images.

Supply the two manager lookups and reads of Instant::now. Native guest code
retains and releases both handles, chooses its checkpoint, syncs clock base and
freezes on seek. See replay_injection_scope.py for real registry and event paths.
"""

import argparse
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import REF_DIR, _require as check
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine
from macos_symbols import images
from macos_machine import MachMachine
from player_machine import Machine
from v2_task_d12_calls import LinuxElf

MASK = (1 << 64) - 1
METHODS = (
    "inject_events",
    "go_to_first_checkpoint",
    "go_to_previous_checkpoint",
    "go_to_next_checkpoint",
    "process",
    "pause",
    "is_paused",
)
# Address tuples: lookup clock, lookup state, now, methods in the order above.
LINUX = (
    0x46AA50,
    0x46BE70,
    0x8F3A10,
    0x3D61A0,
    0x3D6A40,
    0x3D6BB0,
    0x3D68B0,
    0x3D7380,
    0x3D7270,
    0x3D7630,
)
ANDROID = (
    0x4A0AB4,
    0x4A0094,
    0x80B0E0,
    0x3D8D9C,
    0x3D94A0,
    0x3D9658,
    0x3D929C,
    0x3D9E1C,
    0x3D9CBC,
    0x3DA094,
)
WINDOWS = (
    0x51460,
    0x4FBF0,
    0x12F2D10,
    0x18DE90,
    0x18E730,
    0x18E920,
    0x18E5A0,
    0x18F0F0,
    0x18EFE0,
    0x18F3A0,
)


def check_inline_tick():
    # Both sets of panic::Location point back to GraphwarGameClient::tick.
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    client = "src/graphwar_game_client.rs"
    locs = {(client, 139, 41), (client, 139, 86), (client, 140, 22)}
    check(set(elf.fn_locations(0x518240)) == locs)
    check(locs.issubset(elf.fn_locations(0x3D61A0)))

    def sites(pc):
        return {i.address: elf.rip_target(i) for i in elf.disasm_fde(pc)}

    original = sites(0x518240)
    injected = sites(0x3D61A0)
    for a, b in ((0x5182BA, 0x3D66FB), (0x5182C7, 0x3D670D), (0x5182D6, 0x3D671F)):
        check(elf.location_at(original[a]) == elf.location_at(injected[b]) in locs)
    check(elf.rel[injected[0x3D6622]] == 0x518240)


def guests():
    yield "Linux", Machine(REF_DIR / "game/libgraphwarrust.so", reference=True), False, LINUX
    yield "Android", AndroidOracle(), True, ANDROID
    w = WindowsMachine()
    for name, rva in zip(METHODS, WINDOWS[3:], strict=True):
        w.method(("graphwar_replay_player", "GraphwarReplayPlayer"), name, rva)
    yield "Windows", w, False, tuple(w.pe.image_base + v for v in WINDOWS)
    for arch, im in images().items():
        a64 = arch == "arm64"

        def manager(tp):
            return im.one(
                "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::get_module::<graphwarrust::graphwar_"
                + tp
                + ">"
            )

        entries = [
            im.one("<graphwarrust::graphwar_replay_player::GraphwarReplayPlayer>::" + name)
            for name in METHODS
        ]
        yield (
            "macOS-" + arch,
            MachMachine(im, lse=True),
            a64,
            (
                manager("tick_handler::GraphwarTickHandler"),
                manager("game_state_manager::GraphwarGameStateManager"),
                0x4861F0 if a64 else 0x548BF0,
                *entries,
            ),
        )


class Replay:
    def __init__(self, platform, vm, a64, sites):
        self.vm = vm
        self.platform = platform
        self.arm = a64
        self.unset = 0xFFFFFFFF if platform.startswith("macOS") else 10**9
        self.t, self.s, self.now, *entries = sites
        self.entry = dict(zip(METHODS, entries, strict=True))
        self.regs = (
            [arm.UC_ARM64_REG_X0 + i for i in range(4)]
            if a64
            else WindowsMachine.ARGS
            if platform == "Windows"
            else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX, x86.UC_X86_REG_RCX)
        )
        self.tick, self.state, self.modules, self.client, self.player, self.table = [
            vm.alloc(n) for n in (128, 352, 72, 72, 96, 16)
        ]
        for pc in (self.t, self.s, self.now):
            vm.uc.hook_add(UC_HOOK_CODE, self.supply, begin=pc, end=pc)
        for p in (self.tick, self.state):
            vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.release, begin=p, end=p)
        inj = self.entry["inject_events"]
        vm.uc.hook_add(UC_HOOK_CODE, self.interval, begin=inj, end=inj)
        print(platform, "lookups, clock and injection", *[hex(pc) for pc in sites[:4]])

    def interval(self, uc, *_):
        args = tuple(uc.reg_read(r) for r in self.regs)
        p, start, end, c = args
        check((p, start, end & 0xFFFFFFFF, c) == (self.player, 0, 5, self.client), (self.platform, args))
        check(self.vm.rq(self.tick + 16) == self.vm.rq(self.modules + 16) == 0)
        check(self.vm.rq(self.tick) == (2 if self.log == "T" else 1))
        self.log += "I"

    def release(self, uc, kind, loc, width, new, _):
        check(width == 8 and self.vm.rq(loc) == new + 1 and new > 0)
        self.log += "t" if loc == self.tick else "s"

    def supply(self, uc, pc, *_):
        vm = self.vm
        if pc == self.now:
            check(vm.rq(self.tick + 16) == MASK, ("missing clock borrow", self.log))
            check(vm.rq(self.modules + 16) == vm.rq(self.state + 16) == 0)
            self.log += "N"
            first = 100
            second = 200000000 + self.log.count("N")
            uc.reg_write(arm.UC_ARM64_REG_X1 if self.arm else x86.UC_X86_REG_RDX, second)
        else:
            check(
                uc.reg_read(self.regs[0]) == self.modules + 24 and vm.rq(self.modules + 16) == 1,
                self.log,
            )
            self.log += "T" if pc == self.t else "S"
            first = self.tick if pc == self.t else self.state
            vm.wr(first, struct.pack("<Q", vm.rq(first) + 1))
        if self.arm:
            uc.reg_write(arm.UC_ARM64_REG_X0, first)
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RAX, first)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    def classify(self):
        # A raw discriminant experiment. Only is_paused reads the non-native
        # word, never a duration, subtraction or clock update.
        result = []
        for sentinel in (10**9, 0xFFFFFFFF):
            self.vm.wr(self.tick + 64, struct.pack("<I", sentinel))
            self.log = ""
            out = self.vm.invoke(self.entry["is_paused"], self.player, self.client)
            returned = out[0] if isinstance(out, tuple) else out
            check(self.log == "Tt")
            result.append(returned & 255)
        check(result == [int(n != self.unset) for n in (10**9, 0xFFFFFFFF)])
        return result

    def run(self, name, paused, expected):
        m = self.vm
        for a in (self.tick, self.state, self.modules):
            m.wr(a, struct.pack("<QQQ", 1, 1, 0))
        m.wr(self.client, struct.pack("<64xQ", self.modules))
        m.wr(
            self.tick + 24,
            struct.pack("<QI4xQI4xQI20xI", 0, 0, 0, 30000000, 50, 0 if paused else self.unset, 5),
        )
        m.wr(self.table, struct.pack("<I", 5))
        initial = 7 if name == "go_to_previous_checkpoint" else 0
        m.wr(self.player, struct.pack("<12Q", 0, 0, 0, 8, 0, 1, self.table, 1, 0, 4, 0, initial))
        self.log = ""
        args = (
            (self.player, 0, 5, self.client) if name == "inject_events" else (self.player, self.client)
        )
        out = m.invoke(self.entry[name], *args)
        check(self.log == expected, (self.platform, name, paused, self.log, expected))
        for a in (self.tick, self.state, self.modules):
            check(m.rq(a) == 1 and m.rq(a + 16) == 0)
        if name == "is_paused":
            value = out[0] if isinstance(out, tuple) else out
            check(value & 255 == paused)
        if "I" in expected:
            check(m.rd(self.tick + 24, 12) == struct.pack("<QI", 100, 170000001))
        if "I" in expected or name == "process":
            check(m.rd(self.player + 88, 4) == struct.pack("<I", 5))
        if name.startswith("go_to") or name == "pause" or (name == "inject_events" and paused):
            expect = (100, 200000000 + expected.count("N")) if "N" in expected else (50, 0)
            check(m.rd(self.tick + 56, 12) == struct.pack("<QI", *expect))
        return self.log


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream machine checks")
    count = 0
    for guest in guests():
        replay = Replay(*guest)
        paths = []
        for method, a, b in zip(
            METHODS,
            ("ITSNst", "TITSNstNt", "TITSNstNt", "ITSNstTNt", "Tt", "TNt", "Tt"),
            ("ITSNNst", "TITSNNstt", "TITSNNstt", "ITSNNstTt", "Tt", "Tt", "Tt"),
            strict=True,
        ):
            paths.append(replay.run(method, False, a))
            paths.append(replay.run(method, True, b))
        print(*paths, "paused words", replay.classify())
        count += len(paths)
    check(count == 70)
    check_inline_tick()
    print(
        count, "clock and manager lifetime traces + 10 raw pause queries + Linux inline tick locations"
    )


if __name__ == "__main__":
    main()
