#!/usr/bin/env python3
"""Check original Linux/Android 2.0.60 GSM module accesses."""

from pathlib import Path
from collections import defaultdict
import struct
import argparse
import csv
import sys
import capstone
from capstone.x86_const import X86_OP_IMM
from unicorn import UC_HOOK_CODE, x86_const as x, arm64_const as a
from arm64_sym import Elf, pretty, find_so
from linux_oracle import LinuxOracle, REF_DIR
from module_container_oracle import AndroidOracle, targets
from v2_task_d12_calls import LinuxElf
from state_slot_oracle import Probe, ArmClient, HIGH, cases
from manager_callbacks import handler_inputs

HERE = Path(__file__).resolve().parent
SRC = "src/graphwar_game_state_manager.rs"
TURN = "src/graphwar_turn_manager.rs"
if not __debug__:
    raise RuntimeError("requires assertions")


class Halt(Exception):
    pass


def exercise(vm, arm):
    names = {w: name for name, _, _, _, w in targets("arm64" if arm else "x86") if w}
    di = a.UC_ARM64_REG_X0 if arm else x.UC_X86_REG_RDI
    stop = 0x836D74 if arm else 0x925410
    seen = []

    def fail(uc, pc, *_):
        p = uc.reg_read(di)
        ptr, n, line, col = struct.unpack("<QQII", vm.rd(p, 24))
        seen.append((vm.rd(ptr, n).decode(), line, col))
        raise Halt()

    vm.uc.hook_add(UC_HOOK_CODE, fail, begin=stop, end=stop)
    if arm:
        elf = Elf(find_so())
        assert elf.data == vm.data
        assert [v for n, v, s in elf.symbols() if "6option13unwrap_failed" in n] == [
            stop
        ]
        dis = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
        dis.detail = True
        prefix = "graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager::"
        fns = [
            (v, pretty(n)[len(prefix) :].split("::")[0], dis.disasm(elf.read(v, s), v))
            for n, v, s in sorted(elf.symbols(), key=lambda r: r[1])
            if s and pretty(n).startswith(prefix)
        ]
    else:
        elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
        assert vm.rq(0x9BA870) == stop and vm.rq(0x9BAC98) == 0x3C2530
        fn = {
            int(r[0], 0): r[1].split("GraphwarGameStateManager::")[1].split("::")[0]
            for line in (HERE.parent / "fixtures" / "function_coverage.tsv")
            .read_text()
            .splitlines()
            if line.startswith("0x")
            for r in [line.split("\t")]
            if "GraphwarGameStateManager::" in r[1]
        }
        fns = [
            (lo, fn.get(lo, ""), elf.disasm_fde(lo))
            for lo, end in elf.fdes
            if 0x46F310 <= lo <= 0x4780C0
        ]
    weak = vm.alloc(8)
    c = vm.module_container()
    vm.wq(c + 8, 2)
    dead = vm.alloc(72)
    vm.wr(dead, struct.pack("<QQ", 0, 1) + bytes(56))
    initial = vm.rd(c, 72)
    found = defaultdict(list)
    stack = vm.alloc(16384) + 8192
    for entry, method, ins in fns:
        for i in ins:
            if arm:
                if i.mnemonic not in ("bl", "b"):
                    continue
                dest = i.operands[0].imm
            else:
                if i.mnemonic not in ("call", "jmp"):
                    continue
                dest = (
                    i.operands[0].imm
                    if i.operands[0].type == X86_OP_IMM
                    else elf.rel.get(elf.rip_target(i))
                )
            if dest not in names:
                continue
            assert method and i.mnemonic == ("bl" if arm else "call")
            seen.clear()
            for handle in (c, dead, 2**64 - 1):
                vm.wq(weak, handle)
                try:
                    if arm:
                        vm.uc.reg_write(a.UC_ARM64_REG_X29, stack + 1024)
                        vm.uc.reg_write(a.UC_ARM64_REG_SP, stack)
                        vm.uc.reg_write(a.UC_ARM64_REG_X0, weak)
                        vm.uc.emu_start(i.address, 0, count=200)
                    else:
                        vm.invoke(i.address, weak, max_steps=200)
                except Halt:
                    pass
                else:
                    raise AssertionError(hex(i.address))
                assert (
                    vm.rd(c, 72) == initial
                    and vm.rq(dead) == 0
                    and vm.rq(dead + 8) == 1
                )
            assert len(seen) == 3 and len(set(seen)) == 1, (i, seen)
            file, line, col = seen[0]
            assert file in (SRC, TURN)
            found[(file, line, col, names[dest], method)].append(
                (entry, i.address, dest)
            )
    return found


def compare(trace):
    linux = exercise(LinuxOracle(), False)
    android = exercise(AndroidOracle(), True)
    assert set(linux) == set(android), set(linux) ^ set(android)
    assert (
        len({(file, line, col) for file, line, col, *_ in linux if file == SRC}) == 78
    )
    assert sum(map(len, linux.values())) == 83 and sum(map(len, android.values())) == 85
    print(
        "GSM caller range, including inlined turn initialization",
        len(linux),
        "keys",
        sum(map(len, linux.values())),
        "Linux calls",
        sum(map(len, android.values())),
        "Android calls",
    )

    def fmt(v):
        return ",".join(f"{x:#x}" for x in v)

    rows = []
    for key in sorted(linux):
        file, line, col, name, method = key
        assert len({r[0] for r in linux[key]}) == len({r[0] for r in android[key]}) == 1
        rows.append(
            [
                method,
                file,
                f"{line}:{col}",
                name,
                *(
                    fmt(dict.fromkeys(r[i] for r in u[key]))
                    for u in (linux, android)
                    for i in (0, 1, 2)
                ),
            ]
        )
    if trace:
        out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
        out.writerow(
            (
                "method",
                "file",
                "unwrap",
                "module",
                "x86_entry",
                "x86_call",
                "x86_wk",
                "arm_entry",
                "arm_bl",
                "arm_wk",
            )
        )
        out.writerows(rows)
    print(
        "GSM only",
        len({k[-1] for k in linux if k[0] == SRC}),
        "owners",
        len({k[-2] for k in linux if k[0] == SRC}),
        "types",
    )
    for key in linux:
        if len(linux[key]) > 1 or len(android[key]) > 1 or key[0] == TURN:
            print("inline or duplicate", key, len(linux[key]), len(android[key]))


class Scope(Probe):
    def observe(self, uc, pc, *args):
        vm = self.vm
        kind = self.sites[pc]
        if kind == "publish":
            ev = uc.reg_read(a.UC_ARM64_REG_X1 if self.arm else x.UC_X86_REG_RSI)
            kind = vm.rq(ev) - HIGH
        held = {
            name: (vm.rq(p), vm.rq(p + 16))
            for name, p in self.rc.items()
            if vm.rq(p) != 1 or vm.rq(p + 16)
        }
        self.events.append((kind, held))
        super().observe(uc, pc, *args)

    def step(self, tag, args):
        self.events = []
        return super().step(tag, args), self.events


def scopes(linux, vm, arch):
    # Monitor the real constructor used by Probe before any replacement lookup is installed.
    j = int(arch == "android")
    picked = []

    def ctor(uc, pc, sz, kind):
        if picked and len(picked) >= 9:
            return
        arg = uc.reg_read(a.UC_ARM64_REG_X0 if j else x.UC_X86_REG_RDI)
        if kind == "state":
            assert vm.rq(arg - 8) == 2**64 - 1 and vm.rq(arg - 16) == 2
        if kind == "push":
            assert (
                vm.rq(uc.reg_read(a.UC_ARM64_REG_X1 if j else x.UC_X86_REG_RSI))
                == HIGH + 30
            )
        picked.append(kind)

    hooks = [
        vm.uc.hook_add(UC_HOOK_CODE, ctor, kind, begin=pc, end=pc)
        for pc, kind in [
            ((0x4780C0, 0x4AE398)[j], "state"),
            ((0x3D3530, 0x3D7A40)[j], "push"),
            ((0x3D38F0, 0x486BC8)[j], "subscribe"),
        ]
    ]
    p = Scope(linux, vm, arch)
    for hook in hooks:
        vm.uc.hook_del(hook)
    assert picked == ["state", "push"] + ["subscribe"] * 7, picked
    print(arch, "constructor", picked)
    records = []
    for tag, args in cases():
        row, events = p.step(tag, args)
        records.append((row, events))
        if tag == 0 and args.get("state") == 2:
            assert events == [("Turn", {})] + (
                [("fire_functions", {"Turn": (2, 0)})]
                if args["role"] and args["value"] >= 1200
                else []
            )
        if tag == 6:
            assert events[:2] == [("Player", {}), ("Player", {"Player": (2, 0)})]
            for kind, held in events[2:]:
                assert kind in (14, "execute_results", 73)
                assert held == {"Player": (3 if kind == 14 else 2, 0)}, events
        if (
            tag == 0
            and args.get("value") == 1200
            and args["role"]
            and args["state"] == 2
            or tag == 6
            and args.get("sync") == [7, 7]
            and args.get("value") == 7
            and args["role"]
        ):
            print(arch, tag, args, events)
    print(arch, len(records), "cases", sum(len(e) for _, e in records), "observations")
    return records


def ctor_error(vm, arm, role):
    j = int(arm)
    h, q, c = handler_inputs(vm)
    vm.wq(q + 16, 1)
    entries = []

    def observe(uc, pc, sz, kind):
        entries.append(kind)
        if kind == "borrow_mut":
            loc = uc.reg_read(a.UC_ARM64_REG_X0 if arm else x.UC_X86_REG_RDI)
            ptr, n, line, col = struct.unpack("<QQII", vm.rd(loc, 24))
            assert vm.rd(ptr, n).decode() == SRC and (line, col) == (256, 26)
            raise Halt()

    for pc, k in [
        ((0x3D38F0, 0x486BC8)[j], "subscribe"),
        ((0x9252F0, 0x836C70)[j], "borrow_mut"),
    ]:
        vm.uc.hook_add(UC_HOOK_CODE, observe, k, begin=pc, end=pc)
    try:
        vm.invoke((0x477BC0, 0x4ADE6C)[j], h, q, c, role)
    except Halt:
        pass
    else:
        raise AssertionError("no borrow panic")
    assert entries == ["borrow_mut"] and vm.rq(h + 32) == vm.rq(q + 48) == 0
    print(
        ["linux", "android"][j],
        "role",
        role,
        "held queue reader: no registrations, panic at 256:26",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    compare(parser.parse_args().trace)
    linux = LinuxOracle()
    assert scopes(linux, linux, "linux") == scopes(linux, ArmClient(), "android")
    for role in (0, 1):
        ctor_error(LinuxOracle(), False, role)
        ctor_error(ArmClient(), True, role)
