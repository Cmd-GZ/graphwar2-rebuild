"""Distinguish the Linux level opener's effects from a diagnostic return byte.

For each original, also run the unknown-key path with different inputs.
Unused return registers cannot establish the author's Rust source signature.
"""

import argparse
import gc
import hashlib
import json
from pathlib import Path

import capstone as cs
from campaign_layout_edges import originals
from campaign_setup_order import build
from linux_oracle import SHA256, _require as check, emu
from player_machine import AX, player_elf_machines
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

# Call in game_server_thread, setup_level, first instruction after return.
SITES = {
    "linux": (0x452419, 0x499740, "mov rax, qword ptr [rsp + 0x58]"),
    "windows": (0x18017266A, 0x18006A600, "mov rax, qword ptr [rsp + 0x70]"),
    "android": (0x48544C, 0x3F0644, "ldur x0, [x29, #-0x78]"),
    "mac_x86": (0x3B22C, 0x16A010, "dec qword ptr [rbx]"),
    "mac_arm": (0x151188, 0x64620, "ldr x8, [x25]"),
}
CASES = ((0, "present"), (15, "present"), (0, "empty"), (5, "full"), (21, "present"))
SEED = 0xAABBCCDD
LINUX_SP = ((emu.STACK + emu.STACK_SZ - 0x1000) & -16) - 8


def check_return_use(tag, vm, md, start, arm):
    """Follow all observed paths to the next call or full register overwrite."""
    names = {"x0", "w0"} if arm else {"rax", "eax", "ax", "al", "ah"}
    full = {"x0", "w0"} if arm else {"rax", "eax"}
    expected = {
        "mac_x86": {0x3AA26, 0x3B259, 0x3B275},
        "mac_arm": {0x150AD4, 0x1511BC, 0x1511C8},
    }.get(tag, {start})
    pending = [start]
    seen, ends = set(), set()
    md.detail = True
    while pending:
        pc = pending.pop()
        check(pc not in seen and len(seen) < 50, (tag, "unexpected path", hex(pc)))
        seen.add(pc)
        insn = next(md.disasm(vm.rd(pc, 16), pc, count=1))
        reads, writes = [{md.reg_name(r) for r in regs} for regs in insn.regs_access()]
        check(not reads & names, (tag, hex(pc), "uses result", reads))
        call = insn.group(cs.CS_GRP_CALL)
        if call or writes & full:
            check(bool(call) == (tag == "mac_x86"), (tag, hex(pc), "stop kind"))
            ends.add(pc)
            continue
        check(not writes & names and not insn.group(cs.CS_GRP_RET), (tag, hex(pc)))
        if insn.group(cs.CS_GRP_JUMP):
            check(insn.operands[-1].type == cs.CS_OP_IMM, (tag, "indirect branch"))
            pending.append(insn.operands[-1].imm)
            if insn.mnemonic in {"jmp", "b"}:
                continue
        pending.append(pc + insn.size)
    check(ends == expected, (tag, "continuations", ends))


def invalid(tag, vm):
    site, entry, following = SITES[tag]
    arm = tag in ("android", "mac_arm")
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    first, second = md.disasm(vm.rd(site, 18), site, count=2)
    check(
        first.mnemonic == ("bl" if arm else "call")
        and int(first.op_str.lstrip("#"), 16) == entry,
        (tag, "call"),
    )
    check(second.mnemonic + " " + second.op_str == following, (tag, "caller"))
    check_return_use(tag, vm, md, second.address, arm)
    words = []
    for raw in (b"level_21", b"level_99", b"level_"):
        p = vm.alloc(32) + 3
        vm.wr(p, raw)
        # Unused manager, queue and handler arguments. Catch even an attempted read.
        lo = vm.alloc(1024)
        args = (p, len(raw), 89, lo, lo + 0x88, lo + 0x200)

        def touched(*a):
            raise AssertionError((tag, raw, "unknown key touched game data"))

        cb = vm.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, touched, begin=lo, end=lo + 1023
        )
        if not arm:
            vm.uc.reg_write(AX, SEED)
        vm.uc.ctl_flush_tb()
        if tag == "windows":
            vm.wq(vm.SP + 0x28, args[4])
            vm.wq(vm.SP + 0x30, args[5])
            result, _ = vm.invoke(entry, *args[:4])
            expected = args[4]
        elif arm:
            result = vm.invoke(entry, *args)
            expected = p
        else:
            result = (
                vm.invoke_sparse(entry, *args, stack=LINUX_SP)
                if tag == "linux"
                else vm.invoke(entry, *args)
            )
            expected = int.from_bytes(b"level_20", "little") if len(raw) == 8 else SEED
        vm.uc.hook_del(cb)
        check(
            result == expected and (result & 255) not in (0, 1),
            (tag, raw, hex(result), hex(expected)),
        )
        words.append(hex(result))
    print(tag, hex(site), hex(entry), following, words)


def live(path, level, mode):
    vm, refs, pc, probes = build(path, mode)
    entered = []
    for name, probe in zip(("pump", "generate", "start"), probes, strict=True):
        vm.uc.hook_add(
            UC_HOOK_CODE,
            lambda u, a, n, t: entered.append(t),
            name,
            begin=probe,
            end=probe,
        )
    vm.uc.ctl_flush_tb()
    raw = f"level_{level}".encode()
    p = vm.alloc(len(raw) + 1)
    vm.wr(p, raw)
    check(vm.gsm == refs[7] + 24 and vm.rd(vm.gsm + 288, 1) == b"\x01", "Setup")
    invoke = vm.invoke if path else vm.invoke_sparse
    r = invoke(
        pc,
        p,
        len(raw),
        89,
        vm.server + 88,
        vm.server + 24,
        vm.handler,
        timeout_us=120_000_000,
        **({} if path else {"stack": LINUX_SP}),
    )
    ok = mode == "present" and level != 21
    pumps = 7 if level == 15 else 4 if (level == 0 and ok) or level == 5 else 0
    check(
        entered == ["pump"] * pumps + ["generate", "start"] * ok, (level, mode, entered)
    )
    check(vm.rd(vm.gsm + 288, 1) == bytes([1 + ok]), "state after setup")
    wires = {fd: bytes(b) for fd, b in vm.writes.items()}
    events = [
        json.loads(vm.serialize(ev)) if path else vm.wire(ev) for ev in vm.delivered
    ]
    check(
        len(events)
        == {(0, "present"): 8, (15, "present"): 31, (5, "full"): 2}.get(
            (level, mode), 0
        ),
        "events",
    )
    check(set(wires) == ({8} if events else set()), "writes")
    return (r & 255, (entered, events, wires))


def trial(path=None, baseline=None, previous=False):
    out = []
    for i, (level, mode) in enumerate(CASES):
        low, observed = live(path, level, mode)
        if baseline is not None:
            check(observed == baseline[i][1], (path, level, mode, "changed opening"))
        out.append((low, observed))
        gc.collect()
    values = [x[0] for x in out]
    flags = [int("start" in o[0]) for _, o in out]
    check(flags == [1, 1, 0, 0, 0], flags)
    # A discriminating witness for these images only. Do not require a
    # particular value from a rebuilt unit-returning function.
    check(
        values == flags if previous else any(v not in (0, 1) for v in values),
        ("indistinguishable return", path, values, flags),
    )
    print(
        "linux",
        hashlib.sha256(path.read_bytes()).hexdigest() if path else SHA256,
        "AL",
        values,
        "start",
        flags,
    )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    for opt in ("previous", "player"):
        parser.add_argument("--" + opt, action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("keep guest assertions enabled")
    machines = player_elf_machines(args.previous, args.player)
    check(all(v == 62 for v in machines.values()), "expected Linux x86_64")
    seen = []
    for tag, vm, *_ in originals():
        invalid(tag, vm)
        seen.append(tag)
    check(sorted(seen) == sorted(SITES), "missing target")
    ref = trial()
    for path in args.previous + args.player:
        trial(path, ref, path in args.previous)
    print(
        "PASS",
        len(seen),
        "originals,",
        len(CASES),
        "Linux setups per image,",
        len(machines),
        "players",
    )


if __name__ == "__main__":
    main()
