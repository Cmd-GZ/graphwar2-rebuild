#!/usr/bin/env python3
"""Run the backend up to its network checks on the supplied game images.

As in backend_frame_oracle, use returning stubs at replay and client entry.
Replay slot values 0, 1 and 2 and the client word 0/1 are synthetic.
Stop before the LAN check. Optional Linux players must have an independent
backend frame. These observations cannot rule out unused source arguments.
"""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import dataclass, replace
from itertools import product
from pathlib import Path
from struct import pack

import capstone as cs
from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_MODE_64,
    UC_MODE_ARM,
    Uc,
    arm64_const as arm,
    x86_const as x86,
)

from backend_network_history import OBJ, STACK, POISON, Frame, frames
from itch_reference import require
from lan_tick_return import method
from linux_oracle import LinuxOracle, REF_DIR
from macos_history import load
from module_container_oracle import ANDROID
from player_machine import Machine, backend_process_entry, player_elf_machines, rustc_196
from turn_type_history import OLD, named
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

# The indirect Linux client call uses this relocated slot.
CLIENT_SLOT = 0x9BC468
METHODS = (
    "graphwar_replay_player::GraphwarReplayPlayer",
    "graphwar_game_client::GraphwarGameClient",
)


def entries():
    """Identify callees independently of the two call sites."""
    # Stripped ELF anchors from backend_frame_oracle plus one known positive control.
    vm = LinuxOracle()
    for slot, address in ((0x9BAC98, 0x3C2530), (0x9BA938, 0x515DC0), (CLIENT_SLOT, 0x518400)):
        require(vm.rq(slot) == address, hex(slot))
    pairs = {"Linux": (0x3D7380, 0x518400)}

    def pair(names, mac):
        out = []
        for ty in METHODS:
            owner = "graphwarrust::" + ty
            key = ("<" + owner + ">" if mac else owner) + "::process"
            [addr] = [pc for pc, name in names if name == key]
            out.append(addr)
        return tuple(out)

    for label, path, sha in (
        ("Android", REF_DIR / "steam/android-2.0.60/libgraphwarrust.so", ANDROID),
        ("Win-old", DEFAULT_DLL.with_name("graphwarrust-early2026.dll"), OLD),
        ("Win-60", DEFAULT_DLL, ORIGINAL_SHA256),
    ):
        pairs[label] = pair(named(path, sha), False)
    versions, _ = load()
    for version, images in versions.items():
        for arch, m in images.items():
            names = [(pc, name) for name, pcs in m.names.items() for pc in pcs]
            pairs[version + "." + arch] = pair(names, True)
    require(len(pairs) == 12, "original images")
    return pairs


def layout(f):
    """Client offset and stack depth at either callee entry."""
    if f.win:
        return (0x1B8 if f.name == "Win-old" else 0x1E8), 0xF0
    if f.mac:
        return 0x1E0, ((0xA0 if f.arm else 0xB0) if f.ordinary else (0xB0 if f.arm else 0xD0))
    return 0x1E0, 0xB0


@dataclass(frozen=True)
class Prefix:
    frame: Frame
    targets: tuple
    sites: tuple
    client: int
    depth: int
    absent: int
    slots: tuple


def original(f, pair):
    """Account for every instruction before network polling, including both skips."""
    start = f.methods["B"]
    csd = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
        if f.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    code = list(csd.disasm(f.read(start), start, count=24))
    i, j = [n for n, ins in enumerate(code) if ins.mnemonic == ("bl" if f.arm else "call")]
    require(i >= 8 and j == i + 2, "call positions")
    stop = code[j].address + code[j].size
    client_setup = code[j - 1].address
    ops = [ins.mnemonic + " " + ins.op_str for ins in code[: j + 1]]
    pre, body = ops[:-11], ops[-11:]
    slot, depth = layout(f)
    replay, client = pair
    if f.arm:
        # The Darwin and ELF builds order the receiver copy and first load differently.
        root = "x19" if f.ordinary else "x22"
        saved = [29, 28, 26, 24, 22, 20]
        if f.mac:
            saved = saved[1:] + saved[:1]
        prologue = (
            [f"sub sp, sp, #{depth:#x}"]
            + [
                f"stp x{a}, x{30 if a == 29 else a - 1}, [sp, #{b:#x}]"
                for a, b in zip(saved, range(depth - 96, depth, 16))
            ]
            + [f"add x29, sp, #{(depth - 16 if f.mac else depth - 96):#x}"]
        )
        first = [f"mov {root}, x0", f"ldr x8, [x0, #{slot:#x}]"]
        expected = (first if f.mac else first[::-1]) + [
            f"cbz x8, #{stop:#x}",
            f"ldr x8, [{root}]",
            "cmp x8, #2",
            f"b.eq #{client_setup:#x}",
            f"add x1, {root}, #{slot:#x}",
            f"mov x0, {root}",
            f"bl #{replay:#x}",
            f"add x0, {root}, #{slot:#x}",
            f"bl #{client:#x}",
        ]
    else:
        recv, arg = ("rcx", "rdx") if f.win else ("rdi", "rsi")
        if f.win:
            root, ptr = ("rsi", "rdi") if f.name == "Win-old" else ("r14", "rsi")
            saves = "r15 r14 r13 r12 rsi rdi rbp rbx"
        else:
            root, ptr = ("rbx", "r14") if f.ordinary else ("r12", "rbx")
            saves = "rbp r15 r14 r13 r12 rbx"
        prologue = ["push " + r for r in saves.split()]
        prologue.append(f"sub rsp, {depth - (len(prologue) + 1) * 8:#x}")
        if f.mac:
            prologue.insert(1, "mov rbp, rsp")
        dest = f"{client:#x}"
        if f.name == "Linux":
            dest = f"qword ptr [rip + {CLIENT_SLOT - stop:#x}]"
        expected = [
            f"mov {root}, {recv}",
            f"cmp qword ptr [{recv} + {slot:#x}], 0",
            f"je {stop:#x}",
            f"lea {ptr}, [{root} + {slot:#x}]",
            f"cmp dword ptr [{root}], 2",
            f"je {client_setup:#x}",
            f"mov {recv}, {root}",
            f"mov {arg}, {ptr}",
            f"call {replay:#x}",
            f"mov {recv}, {ptr}",
            "call " + dest,
        ]
    require(pre == prologue, (f.name, "prologue", pre, prologue))
    require(body == expected, (f.name, "inputs", body, expected))
    slots = (None, CLIENT_SLOT if f.name == "Linux" else None)
    return Prefix(f, pair, (code[i], code[j]), slot, depth, stop, slots)


def player(path):
    """Require both GOT slots to resolve to the two named player methods."""
    image = Machine(path)
    start = backend_process_entry(image)
    require(start is not None, "expected a standalone backend frame")
    targets = tuple(method(image, owner, "process") for owner in METHODS)
    end = min(pc for pc, _ in image.symbols if pc > start)
    data = image.rd(start, end - start)
    f = Frame("Player", False, {"B": start}, lambda pc: data[pc - start:])
    csd = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    csd.detail = True
    code = list(csd.disasm(data, start))
    ops = [(i.mnemonic, i.op_str) for i in code]
    saved = "rbp r15 r14 r13 r12 rbx".split()
    old = rustc_196(path)
    size = 0x68 if old else 0x48
    prologue = [("push", reg) for reg in saved] + [("sub", f"rsp, {size:#x}")]
    if old:
        root, ptr, lan = "r15", "rbx", "r12"
    elif ops[len(prologue)] == ("mov", "rbx, rdi"):
        root, ptr, lan = "rbx", "r14", "r14"
    else:
        root, ptr, lan = "r14", "rbx", "r15"
    prologue.append(("mov", f"{root}, rdi"))
    if old:
        prologue.append(("movabs", "r14, 0x7fffffffffffffff"))
    n = len(prologue)
    require(ops[:n] == prologue and len(code) > n + 10, "player prologue")
    branch = code[n + 1]
    require(branch.mnemonic == "je" and len(branch.operands) == 1
            and branch.operands[0].type == cs.x86.X86_OP_IMM, "missing no-client branch")
    absent = branch.operands[0].imm
    require(ops[n:n + 7] == [
        ("cmp", "qword ptr [rdi + 0x1e0], 0"),
        ("je", hex(absent)),
        ("lea", f"{ptr}, [{root} + 0x1e0]"),
        ("cmp", f"dword ptr [{root}], 2"),
        ("je", hex(code[n + 8].address)),
        ("mov", f"rdi, {root}"),
        ("mov", f"rsi, {ptr}"),
    ], "player inputs")
    require(ops[n + 8] == ("mov", f"rdi, {ptr}"), "player client")
    [skip] = [i for i, ins in enumerate(code) if ins.address == absent]
    require(skip > n + 9 and ops[skip:skip + 2] == [
        ("lea", f"{lan}, [{root} + 0x110]"), ("mov", f"rax, qword ptr [{root} + 0x110]"),
    ], "no-client path to LAN")
    sites = code[n + 7], code[n + 9]
    slots = []
    for call, target in zip(sites, targets):
        [operand] = call.operands
        require(call.mnemonic == "call" and operand.type == cs.x86.X86_OP_MEM
                and operand.mem.base == cs.x86.X86_REG_RIP and not operand.mem.index,
                "player call target")
        address = call.address + call.size + operand.mem.disp
        require(image.relative_slots.get(address) == target, "player call relocation")
        slots.append(address)
    return Prefix(f, targets, sites, 0x1E0, size + (len(saved) + 1) * 8, absent, tuple(slots))


@dataclass(frozen=True)
class Call:
    name: str
    receiver: int
    client: int | None
    after: int
    depth: int


def run(p, present, tag, perturb):
    """Execute only the backend. Treat the two called methods as opaque."""
    f, pair, calls = p.frame, p.targets, p.sites
    if f.arm:
        u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        sp, pc = arm.UC_ARM64_REG_SP, arm.UC_ARM64_REG_PC
        args = [getattr(arm, f"UC_ARM64_REG_X{n}") for n in range(18)]
        ret = b"\xc0\x03\x5f\xd6"
    else:
        u = Uc(UC_ARCH_X86, UC_MODE_64)
        sp, pc = x86.UC_X86_REG_RSP, x86.UC_X86_REG_RIP
        regs = ("CX DX" if f.win else "DI SI DX CX") + " 8 9 10 11 AX"
        args = [getattr(x86, "UC_X86_REG_R" + r) for r in regs.split()]
        ret = b"\xc3"

    start = f.methods["B"]
    end = calls[1].address + calls[1].size
    stop = end if present else p.absent
    entry_sp = STACK + 0x3000 - (0 if f.arm else 8)
    pages = set()

    def put(addr, data):
        for p in range(addr & ~4095, addr + len(data), 4096):
            if p not in pages:
                u.mem_map(p, 4096)
                pages.add(p)
        u.mem_write(addr, data)

    def poison():
        if perturb:
            for n, r in enumerate(args):
                u.reg_write(r, POISON ^ (n << 12))

    put(start, f.read(start)[:end - start])
    put(stop, bytes(4))
    for target, indirect in zip(pair, p.slots):
        put(target, ret)
        if indirect is not None:
            put(indirect, pack("<Q", target))
    put(STACK, bytes(0x4000))
    put(OBJ, pack("<Q", tag))
    put(OBJ + p.client, pack("<Q", int(present)))
    u.reg_write(sp, entry_sp)
    poison()
    u.reg_write(args[0], OBJ)
    reads, seen = [], []

    def visit(u, addr, size, data):
        if addr not in pair:
            require(start <= addr < end, (f.name, "unexpected transfer", hex(addr)))
            return
        here = u.reg_read(sp)
        after = (
            u.reg_read(arm.UC_ARM64_REG_LR)
            if f.arm
            else int.from_bytes(u.mem_read(here, 8), "little")
        )
        replay = addr == pair[0]
        seen.append(
            Call(
                "P" if replay else "C",
                u.reg_read(args[0]),
                u.reg_read(args[1]) if replay else None,
                after,
                entry_sp - here,
            )
        )
        poison()

    def read(u, access, addr, size, value, data):
        if u.reg_read(pc) not in pair:
            reads.append((addr, size))

    u.hook_add(UC_HOOK_CODE, visit)
    u.hook_add(UC_HOOK_MEM_READ, read)
    u.emu_start(start, stop, count=64)
    require(u.reg_read(pc) == stop, "failed to reach network checks")
    require(entry_sp - u.reg_read(sp) == p.depth - (0 if f.arm else 8), "unbalanced calls")
    return reads, seen


def verify(p, present, tag, reads, seen):
    client = OBJ + p.client
    expected_reads = [(client, 8)]
    if present:
        expected_reads.append((OBJ, 8 if p.frame.arm else 4))
        for indirect in p.slots[int(tag == 2):]:
            if indirect is not None:
                expected_reads.append((indirect, 8))
    require(reads == expected_reads, "reads")
    keys = []
    if present:
        keys = ["C"] if tag == 2 else ["P", "C"]
    require([c.name for c in seen] == keys, "order")
    for c in seen:
        replay = c.name == "P"
        call = p.sites[0 if replay else 1]
        require(c.receiver == (OBJ if replay else client), "receiver")
        require(c.client == (client if replay else None), "client argument")
        require(c.after == call.address + call.size, "return")
        require(c.depth == p.depth, "depth")


def check(p, negative):
    f = p.frame
    runs = {}
    profile = Counter()
    for present, tag in product((False, True), range(3)):
        a = run(p, present, tag, False)
        b = run(p, present, tag, True)
        for outputs in (a, b):
            verify(p, present, tag, *outputs)
        require(a == b, "different after register perturbation")
        runs[present, tag] = a
        profile.update(c.name for c in a[1])

    bad = 0
    if negative:

        def reject(present, tag, reads, seen, label):
            try:
                verify(p, present, tag, reads, seen)
            except ValueError as exc:
                require(str(exc) == label, (label, str(exc)))
                return 1
            raise AssertionError((f.name, "accepted", label))

        reads, seen = runs[True, 0]
        bad += reject(False, 0, runs[False, 0][0], seen, "order")
        bad += reject(True, 2, runs[True, 2][0], seen, "order")
        bad += reject(True, 0, reads[::-1], seen, "reads")
        bad += reject(True, 0, reads, seen[::-1], "order")
        bad += reject(True, 0, reads, seen[1:], "order")
        for j, call in enumerate(seen):
            for field, label in (
                ("receiver", "receiver"),
                ("after", "return"),
                ("depth", "depth"),
                ("client", "client argument"),
            ):
                if getattr(call, field) is None:
                    continue
                broken = seen.copy()
                broken[j] = replace(call, **{field: getattr(call, field) ^ 8})
                bad += reject(True, 0, reads, broken, label)

    print(
        f.name,
        f"backend={f.methods['B']:#x}",
        f"client=+{p.client:#x}",
        *(f"{name}={ins.address:#x}->{target:#x}" for name, ins, target in zip("PC", p.sites, p.targets)),
        "depth",
        hex(p.depth),
        "rejected",
        bad,
    )
    return profile, bad


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    for arch in player_elf_machines(args.player).values():
        require(arch == 62, "expected a Linux x86-64 player")
    pairs = entries()
    results = [check(original(f, pairs.pop(f.name)), args.negative) for f in frames()]
    require(
        not pairs and results == [(Counter(P=2, C=3), 12 if args.negative else 0)] * 12, results
    )
    profile = sum((r for r, _ in results), Counter())
    print(
        f"12 images; 144 backend prefixes; {profile['P']} replay and {profile['C']} client "
        f"calls per register profile; {sum(n for _, n in results)} rejected"
    )
    for library in args.player:
        require(check(player(library), args.negative) == results[0], "player prefix counts")
    if args.player:
        print(len(args.player), "standalone Linux player images, 12 frame prefixes each")


if __name__ == "__main__":
    main()
