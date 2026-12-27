"""Identify two Linux ArcInner<Packet<()>> allocation cleanups and exercise their payload and scope paths."""

import argparse
import struct
from collections import Counter
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_R13

from linux_oracle import REF_DIR, _require as check
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from player_machine import AX, DI, DX, IP, SI, SP, Machine, rustc_196
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda
from v3_task_f2_hrest_rest import SimpleElf64
from v3_task_f1_hrest_2hop import LinuxBinary

SPAWN = "std::thread::lifecycle::spawn_unchecked"
HTTP = SPAWN + "::<<reqwest::blocking::client::ClientHandle>::new::{closure#0}, ()>"
ARC = "alloc::sync::ArcInner<std::thread::lifecycle::Packet<()>>"
SCOPE = "<std::thread::scoped::ScopeData>::decrement_num_running_threads"
FATAL = b"fatal runtime error: thread result panicked on drop, aborting\n"
NET, GAME = 0x57DD40, 0x43CF50
SPAWNS = (0x57A7B0, 0x438D20, 0x439260, 0x439850, 0x439E80, 0x43A460)
X86, ARM = Cs(CS_ARCH_X86, CS_MODE_64), Cs(CS_ARCH_ARM64, CS_MODE_ARM)
X86.detail = ARM.detail = True


def q(*v):
    return struct.pack(f"<{len(v)}Q", *v)


def rip(i):
    [op] = [o for o in i.operands if o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP]
    return i.address + i.size + op.mem.disp


def call(m, i):
    check(i.mnemonic == "call", ("expected call", hex(i.address)))
    if i.operands[0].type == X86_OP_IMM:
        return i.operands[0].imm
    return m.rq(rip(i))


def fdes(path):
    elf = SimpleElf64(path)
    sec = elf.secs[".eh_frame"]
    return parse_elf_eh_frame(elf.data, sec["offset"], sec["size"], sec["addr"])


def code(m, fde, pc):
    _, end, _ = fde[pc]
    rows = list(X86.disasm(m.rd(pc, end - pc), pc))
    check(rows[-1].address + rows[-1].size == end, hex(pc))
    return rows


def pads(m, fde, pc):
    lsda = fde[pc][2]
    check(lsda > 0, ("missing LSDA", hex(pc)))
    return parse_lsda(m.rd(lsda, 1024), pc, lsda)


def fail_pad(m, start, slot, allocator, alloc_error, pad, at):
    """Force null allocation and resume at the corresponding LSDA cleanup, without unwinding the host."""
    sp = m.STACK_BASE + m.STACK_SIZE - 0x4000
    m.wr(sp, bytes([0xAA]) * 512)
    u = m.uc
    u.reg_write(SP, sp)
    u.reg_write(UC_X86_REG_R13, 0)
    log = []

    def no_memory(cpu):
        check(cpu.reg_read(DI) == 48 and cpu.reg_read(SI) == 8)
        check(m.rd(sp + slot, 32) == q(1, 1, 0, 0))
        log.append("alloc")
        return 0

    def landing(*_):
        check(u.reg_read(DI) == 8 and u.reg_read(SI) == 48 and u.reg_read(SP) == sp - 8)
        log.append("pad")
        u.reg_write(SP, sp)
        u.reg_write(IP, pad)

    def drop(*_):
        check(u.reg_read(DI) == sp + slot and m.rd(sp + slot, 32) == q(1, 1, 0, 0))
        log.append("drop")

    old = m.hooks[allocator]
    m.hooks[allocator] = no_memory
    target = call(m, at)
    h1 = u.hook_add(UC_HOOK_CODE, landing, begin=alloc_error, end=alloc_error)
    h2 = u.hook_add(UC_HOOK_CODE, drop, begin=target, end=target)
    stop = at.address + at.size
    try:
        u.emu_start(start, stop, count=400)
        check(u.reg_read(IP) == stop and u.reg_read(SP) == sp)
        check(log == ["alloc", "pad", "drop"] and not m.frees, log)
    finally:
        m.hooks[allocator] = old
        u.hook_del(h1)
        u.hook_del(h2)


def owner(m, fde, pc, alloc_error, *, exercise=False):
    ins = code(m, fde, pc)
    [j] = [
        i
        for i, row in enumerate(ins)
        if row.mnemonic == "mov" and row.op_str == "edi, 0x30"
    ]
    [head, *tail] = ins[j - 5 : j - 1]
    slot = head.operands[0].mem.disp
    for k, (row, val) in enumerate(
        zip([head, *tail], ("1", "1", "r13", "0"), strict=True)
    ):
        check(
            row.mnemonic == "mov"
            and row.op_str == f"qword ptr [rsp + {slot + k * 8:#x}], {val}",
            "Arc fields",
        )
    check(
        ins[j + 1].op_str == "esi, 8"
        and call(m, ins[j + 2]) == m.one("__rustc::__rust_alloc"),
        "layout",
    )
    check(ins[j + 3].op_str == "rax, rax" and ins[j + 4].mnemonic == "je")
    fail = ins[j + 4].operands[0].imm
    checks = {row.address: row for row in ins}
    check(
        checks[fail].op_str == "edi, 8" and checks[fail + 5].op_str == "esi, 0x30",
        "error layout",
    )
    [(end, pad, action)] = [
        (hi, p, a) for lo, hi, p, a in pads(m, fde, pc) if lo == fail
    ]
    check(end - fail in (16, 24) and call(m, checks[end - 6]) == alloc_error)
    if end - fail == 24:
        check(checks[fail + 10].op_str.startswith("r13, qword ptr [rsp + "))
    check(action == 0 and checks[pad + 3].mnemonic == "lea")
    check(checks[pad + 3].op_str == f"rdi, [rsp + {slot:#x}]", "drop receiver")
    at = checks[pad + 3 + checks[pad + 3].size]
    if exercise:
        fail_pad(m, head.address, slot, call(m, ins[j + 2]), alloc_error, pad, at)
    return call(m, at)


def packet(m, fde, pc, decrement):
    rows = pads(m, fde, pc)
    check(len(rows) == 10 and rows[0] == (pc + 67, pc + 72, pc + 266, 5), "catch index")
    # Filter 1 (null catch type) chains backwards to cleanup. Action 5
    # denotes a one-based byte offset in the LSDA action table.
    data = m.rd(fde[pc][2], 72)
    check(
        data[:5] == bytes.fromhex("ff9b450138") and data[63:67] == b"\0\0\x01\x7d",
        "catch chain",
    )
    check(data[68:72] == bytes(4), "catch type")
    check(m.rd(pc + 70, 2) == b"\xff\xd0", "indirect payload drop")
    ins = code(m, fde, pc)
    check(call(m, ins[30]) == m.one("__rustc::__rust_dealloc"), "dealloc")
    check(call(m, ins[39]) == decrement, "ScopeData")
    return rows[0][2]


def incoming(path):
    binary = LinuxBinary(path)
    expected = {NET: {SPAWNS[0]}, GAME: set(SPAWNS[1:]), SPAWNS[0]: {0x5995A0}}
    calls, loads = binary.scan_incoming(set(expected) | {0x3C2530})
    check(calls.pop(0x3C2530), "no positive GOT calls")
    check(calls == expected, ("incoming split", calls))
    check(not any(loads[p] or binary.target_to_relocs.get(p) for p in expected))
    print(
        f"{len(binary.text_fdes)} .text FDEs: one reqwest spawn, one and five packet callers"
    )


def original(m, fde):
    check(m.rq(0x9BAC98) == 0x3C2530, "GOT control")
    check(m.rq(0x9BBE28) == 0x5995A0)
    ins = {i.address: i for i in code(m, fde, 0x5995A0)}
    src = rip(ins[0x5996EA])
    check(
        src + 13 == rip(ins[0x5996DF])
        and m.rd(src, 29) == b"reqwest-internal-sync-runtime",
        "thread name",
    )
    check(
        ins[0x5996E6].op_str == "xmmword ptr [rax + 0xd], xmm0"
        and ins[0x5996F1].op_str == "xmmword ptr [rax], xmm0"
    )
    check(ins[0x59978E].op_str == "r9d, r9d" and ins[0x59978E].mnemonic == "xor")
    check(call(m, ins[0x599791]) == SPAWNS[0])
    check(m.rd(0x57A7C1, 3) == bytes.fromhex("4d89cd"))
    check(
        [owner(m, fde, p, 0x91DD79) for p in SPAWNS] == [NET] + [GAME] * 5,
        "caller split",
    )
    check(
        not {NET, GAME}.intersection(m.relative_slots.values()), "unexpected relocation"
    )
    check([fde[p][1] - p for p in (NET, GAME)] == [457, 464])
    return NET, GAME, 0x8F4750


def players(m, fde):
    spawns = {
        p: n
        for p, n in m.symbols
        if p in fde and (n == SPAWN or n.startswith(SPAWN + "::<"))
    }
    check(len(spawns) == 7, "expected five game, one reqwest and one tokio owner")
    edges = {
        p: owner(m, fde, p, m.one("alloc::alloc::handle_alloc_error")) for p in spawns
    }
    packet_names = (
        "core::ptr::drop_in_place<" + ARC + ">",
        "core::ptr::drop_in_place::<" + ARC + ">",
    )
    known = {
        p
        for p, n in m.symbols
        if n in packet_names and p in fde and fde[p][1] - p == 464
    }
    [game] = [p for p, k in Counter(edges.values()).items() if k == 5]
    [net] = known - {game}
    check(game in known and list(edges.values()).count(net) == 1)
    [http] = [p for p, d in edges.items() if d == net]
    check(spawns[http] in (SPAWN, HTTP) and fde[http][1] - http == 1344)
    # Legacy mangling erases the arguments to spawn_unchecked itself.
    if spawns[http] == SPAWN:
        labels = {
            p
            for p, n in m.symbols
            if "spawn_unchecked<reqwest::blocking::client::ClientHandle::new" in n
        }
        calls = {
            call(m, i)
            for i in code(m, fde, http)
            if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM
        }
        check(labels & calls, "legacy reqwest closure")
    print(f"named control {http:#x} -> {net:#x}, five owners -> {game:#x}")
    for p, d in edges.items():
        if d in known:
            check(
                owner(
                    m, fde, p, m.one("alloc::alloc::handle_alloc_error"), exercise=True
                )
                == d
            )
    return net, game, m.one(SCOPE)


def runs(m, sites, dec, free, mach=False):
    """Use an inert destructor. Never reach a system wake or a final Arc free."""
    u = m.uc
    arm = mach and m.arm
    arg = m.args if mach else (DI, SI, DX)
    hooks = []
    events = []
    destructor = m.alloc(16)
    m.wr(destructor, bytes.fromhex("c0035fd6" if arm else "c3"))
    address = m.alloc(48)
    scope = m.alloc(48)
    vtable = m.alloc(24)

    def watch(pc, fn):
        hooks.append(u.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc))

    def capture(*_):
        check(m.rq(address + 24) == 1)
        events.append(("drop", u.reg_read(arg[0])))

    def counting(*_):
        check(m.rq(address + 24) == 0)
        events.append(("count", u.reg_read(arg[0]), u.reg_read(arg[1])))

    def discard(*_):
        events.append(("free", *(u.reg_read(r) for r in arg[:3])))

    watch(destructor, capture)
    watch(dec, counting)
    if mach:
        # Replace the allocator only, in this instance of the emulated image.
        m.wr(free, bytes.fromhex("c0035fd6" if arm else "c3"))
        watch(free, discard)
    trials = 0
    for pc in sites:
        for scoped in (False, True):
            for case in ("none", "ok", "err", "zst", "trivial"):
                events.clear()
                some = case != "none"
                error = case not in ("ok", "none")
                size = 0 if case == "zst" else 24
                data = m.new(size, 8) if not mach and size and error else m.alloc(24)
                drop = 0 if case == "trivial" else destructor
                m.wr(vtable, q(drop, size, 8))
                header = q(1, 1, scope if scoped else 0)
                m.wr(address, header + q(some, 0 if case == "ok" else data, vtable))
                m.wr(scope, q(3, 1, 0, 4, 0, 0))
                want = []
                if error and drop:
                    want.append(("drop", data))
                if mach and error and size:
                    want.append(("free", data, 24, 8))
                if scoped:
                    want.append(("count", scope + 16, int(error)))
                m.invoke(pc, address)
                if not mach:
                    check(
                        m.frees == ([data] if error and size else []),
                        ("frees", m.frees),
                    )
                    m.frees.clear()
                    check(not m.blocks)
                check(events == want, (hex(pc), case, events, want))
                check(m.rd(address, 32) == header + q(0))
                check(
                    m.rd(scope, 40)
                    == q(3 - scoped, 1, 0, 4 - scoped, scoped and error),
                    ("scope", case),
                )
                trials += 1
    for hook in hooks:
        u.hook_del(hook)
    print(f"two Packet sites: {trials} scope/result cases")


def mac():
    images = slices()
    check(set(images) == {"x86_64", "arm64"})
    for arch, data in images.items():
        image = Mach(arch, data, extra_crates=(b"_R",))
        arm = arch == "arm64"
        ca = ARM if arm else X86
        drops = image.names["core::ptr::drop_glue::<" + ARC + ">"]
        names = [s for s in image.names if s.startswith(SPAWN + "::<<graphwarrust::")]
        check(len(names) == 5)
        targets = []
        for name in [HTTP] + names:
            start = image.one(name)
            [dest] = [
                i.operands[0].imm
                for i in ca.disasm(image.span(start), start)
                if i.mnemonic in ("bl", "call") and i.operands[0].imm in drops
            ]
            targets.append(dest)
        check(
            targets
            == ([0x19EA10] + [0x140F40] * 5 if arm else [0x1FFDA0] + [0x26B30] * 5)
        )
        print(arch, [hex(x) for x in targets])
        m = MachMachine(image, lse=True)
        runs(
            m, targets[:2], image.one(SCOPE), image.one("__rustc::__rust_dealloc"), True
        )


def panic(m, fde, start, output_error):
    """Redirect the guest's failing payload drop to its LSDA pad. Stop **before** abort."""
    u = m.uc
    data = m.new(24, 8)
    header = m.alloc(48)
    token = m.alloc(8)
    table = m.alloc(24)
    fake = m.alloc(8)
    m.wr(table, q(fake, 24, 8))
    m.wr(header, q(1, 1, 0, 1, data, table))
    pad = packet(m, fde, start, 0x8F4750)
    log = []
    hooks = []

    def watch(pc, fn):
        hooks.append(u.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc))

    def synthetic_drop(*_):
        log.append("drop")
        check(u.reg_read(DI) == data and m.rq(u.reg_read(SP)) == start + 72)
        u.reg_write(SP, u.reg_read(SP) + 8)
        u.reg_write(AX, token)
        u.reg_write(IP, pad)

    def return_to_guest(val):
        sp = u.reg_read(SP)
        u.reg_write(AX, val)
        u.reg_write(SP, sp + 8)
        u.reg_write(IP, m.rq(sp))

    def cleanup(*_):
        check(u.reg_read(DI) == token and m.frees == [data] and m.rq(header + 24) == 0)
        log.append("cleanup")
        u.reg_write(DX, table)
        return_to_guest(token)

    def writer(*_):
        check(u.reg_read(DX) == (125 if start == NET else len(FATAL)))
        check(m.rd(u.reg_read(SI), len(FATAL)) == FATAL)
        log.append("write")
        return_to_guest(2 if output_error else 0)

    def error_drop(*_):
        p = u.reg_read(DI)
        check((p if start == NET else m.rq(p)) == 2)
        log.append("ioerr")

    def abort(*_):
        log.append("abort")
        u.reg_write(IP, m.RET_SENTINEL)

    watch(fake, synthetic_drop)
    watch(0x90B601, cleanup)
    watch(0x537AA0 if start == NET else 0x508CE0, writer)
    watch(0x57C3F0 if start == NET else 0x43C3C0, error_drop)
    watch(0x905C80, abort)
    try:
        m.invoke(start, header)
    finally:
        for hook in hooks:
            u.hook_del(hook)
    check(
        log == ["drop", "cleanup", "write"] + ["ioerr"] * output_error + ["abort"], log
    )
    check(not m.blocks and m.frees == [data])
    m.frees.clear()
    print(f"{start:#x} simulated payload panic:", log)


def negatives(m, fde):
    cases = [
        (0x1DE8D5, "reqwest name"),
        (0x57A9B3, "Arc strong count"),
        (0x57A9CA, "initial result"),
        (0x57AC5B, "drop receiver"),
        (0x57AC5D, "packet call target"),
        (0x9BBA18, "scope decrement"),
        (0xBC79C + 9, "LSDA action"),
        (0xBC79C + 66, "action chain"),
        (0xBC79C + 68, "null type"),
        (0x57DD86, "payload dispatch"),
    ]
    for pc, label in cases:
        v = m.rd(pc, 1)
        m.wr(pc, bytes([v[0] ^ 1]))
        try:
            a, b, dec = original(m, fde)
            packet(m, fde, a, dec)
            packet(m, fde, b, dec)
        except AssertionError:
            print("rejected", label)
        else:
            raise AssertionError(("negative accepted", label))
        finally:
            m.wr(pc, v)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, required=True, action="append")
    args = p.parse_args()
    for ref, path in [(True, REF_DIR / "game/libgraphwarrust.so")] + [
        (False, v) for v in args.player
    ]:
        check(rustc_196(path), "need a 1.96.0 Linux library")
        m = Machine(path, reference=ref)
        fde = fdes(path)
        if ref:
            incoming(path)
        a, b, dec = (original if ref else players)(m, fde)
        for site in (a, b):
            packet(m, fde, site, dec)
        if ref:
            check(
                [owner(m, fde, p, 0x91DD79, exercise=True) for p in SPAWNS]
                == [NET] + [GAME] * 5
            )
        print("6 simulated allocation cleanups with empty result")
        runs(m, (a, b), dec, None)
        if ref:
            for site in (a, b):
                for fails in (False, True):
                    panic(m, fde, site, fails)
            if args.negative:
                negatives(m, fde)
    mac()


if __name__ == "__main__":
    main()
