"""Resolve indirect destructor calls in two dependency futures, with no I/O.

The two cleanup runs transfer to the LSDA landing pads in the guest. They do
not unwind the host or mutate the ELF. Use the original bytes shared table with
synthetic payloads and stub object/waker targets. No live traffic is needed.
"""

import argparse
from pathlib import Path
from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE
from linux_oracle import REF_DIR, _require as check
from macos_symbols import Mach, slices
from macos_machine import MachMachine, STACK, END
from player_machine import AX, DI, SI, DX, IP, SP, Machine, rustc_196
from f2_packet import code, fdes, pads, q
from v3_task_f1_hrest_2hop import LinuxBinary

TASK, MAP, VTABLE = 0x564860, 0x5940E0, 0x969A50
COMPLETE, WAKE = 0x697380, 0x69BB00
SHARED, SHARED_DROP = 0x974AD8, 0x6B8E80
MPSC = {0x5293D0, 0x5934C0, 0x593880}
OPTION = {0x529E90: 0xC0, 0x52A200: 0x30, 0x52B450: 0x30}
CLOSURE = "<reqwest::blocking::client::ClientHandle>::new::{closure#0}::{closure#0}"
OWNER = "<hyper_util::client::legacy::client::Client<reqwest::connect::Connector, reqwest::async_impl::body::Body>>"
LAZY = "futures_util::future::future::Map<futures_util::future::try_future::MapErr<hyper_util::common::lazy::Lazy<"
SET = "<tokio::sync::oneshot::State>::set_complete"
WAKER = "<futures_core::task::__internal::atomic_waker::AtomicWaker>::wake"
BOUNDED = "futures_channel::mpsc::Sender<"
ONESHOT = "core::option::Option<tokio::sync::oneshot::Sender<"
INDIRECT = {
    0x564949: 24,
    0x564D88: 24,
    0x564A8E: 0,
    0x564BB2: 16,
    0x594162: 24,
    0x594194: 24,
    0x594670: 24,
    0x59420D: 0,
    0x5942C0: 0,
    0x59433D: 0,
    0x59438B: 0,
    0x5943B5: 0,
    0x59443F: 0,
}
CLEANUPS = {0x564949: 0x564D6D, 0x594162: 0x59463E}
ORIGINAL = REF_DIR / "game/libgraphwarrust.so"


def rip(i):
    [op] = [o for o in i.operands if o.type == X86_OP_MEM and o.mem.base == X86_REG_RIP]
    return i.address + i.size + op.mem.disp


def body(m, fde, pc):
    return {i.address: i for i in code(m, fde, pc)}


def scan():
    b = LinuxBinary(ORIGINAL)
    expected = {
        TASK: {0x57A150},
        MAP: {0x583490},
        0x5293D0: {0x52AA00},
        0x5934C0: {0x596CC0},
        0x593880: {0x595EA0},
        0x529E90: {0x529900},
        0x52A200: {0x529900},
        0x52B450: {0x52AB30},
    }
    calls, leas = b.scan_incoming(set(expected) | {0x3C2530, VTABLE})
    check(
        b.relocs[0x9BAC98] == 0x3C2530 and calls[0x3C2530] == {0x3C2BC0, 0x3E2830},
        "GOT control",
    )
    check(len(b.text_fdes) == 13426 and leas[VTABLE] == {0x583490})
    for pc, parents in expected.items():
        check(calls[pc] == parents and not leas[pc], ("caller", hex(pc)))
        check(set(b.target_to_relocs.get(pc, ())) == ({VTABLE} if pc == MAP else set()))
    check(
        b.inspect_vtable_slots(MAP) == [(VTABLE, 0, 352, 8, 0x59ACD0)], "future table"
    )
    print("13426 .text FDEs: eight caller sets and one future table")


def source(m, fde, pc, site, path, line, col):
    i = body(m, fde, pc)[site]
    ptr = rip(i)
    size = m.rq(ptr + 8)
    check(
        i.mnemonic == "lea"
        and 0 < size < 256
        and m.rd(m.rq(ptr), size).endswith(path)
        and m.rq(ptr + 16) == line + (col << 32),
        ("source location", hex(site)),
    )


def static(m, fde):
    source(m, fde, 0x4ED670, 0x4EDF1F, b"src/math_function.rs", 75, 10)
    source(
        m, fde, 0x57A150, 0x57A32B, b"/reqwest-0.12.5/src/blocking/client.rs", 1163, 20
    )
    source(
        m,
        fde,
        0x583490,
        0x5836A2,
        b"/hyper-util-0.1.6/src/client/legacy/client.rs",
        400,
        75,
    )
    poll = body(m, fde, 0x59ACD0)[0x59ACD0]
    check(poll.mnemonic == "jmp" and poll.op_str == "0x5712d0", "map poll")
    source(
        m,
        fde,
        0x5712D0,
        0x57137C,
        b"/futures-util-0.3.30/src/future/future/map.rs",
        58,
        49,
    )
    check(
        m.rd(SHARED, 32) == q(0x6B8F30, 0x6B8F80, 0x6B9030, SHARED_DROP),
        "shared bytes table",
    )
    source(m, fde, SHARED_DROP, 0x6B8EDC, b"/bytes-1.6.1/src/bytes.rs", 1081, 73)
    check(fde[TASK][1] == 0x564E7E and fde[MAP][1] == 0x5946C8)
    for parent, pc, sites in (
        (0x57A150, TASK, [0x57A346, 0x57A708]),
        (0x583490, MAP, [0x587090]),
    ):
        edges = body(m, fde, parent)
        check(
            [
                ip
                for ip, i in edges.items()
                if i.mnemonic == "call" and i.op_str == hex(pc)
            ]
            == sites,
            "direct callers",
        )
    check(
        rip(edges[0x5845AA]) == VTABLE and m.rd(VTABLE, 32) == q(MAP, 352, 8, 0x59ACD0),
        "map vtable",
    )
    indirect = {}
    for pc in (TASK, MAP):
        for i in code(m, fde, pc):
            if i.mnemonic != "call":
                continue
            op = i.operands[0]
            if op.type == X86_OP_IMM or (
                op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP
            ):
                continue
            if i.address in (0x5649F0, 0x564AEA):
                src = {0x5649F0: 0x5649BF, 0x564AEA: 0x564ABD}[i.address]
                load = body(m, fde, pc)[src]
                check(
                    load.mnemonic == "mov"
                    and load.operands[0].reg == op.reg
                    and rip(load) == 0x9BA5A0
                    and m.rq(0x9BA5A0) == 0x528070
                )
                continue
            check(
                i.op_str in ("rax", "qword ptr [rax + 0x18]", "qword ptr [rax + 0x10]"),
                ("operand", hex(i.address)),
            )
            indirect[i.address] = op.mem.disp if op.type == X86_OP_MEM else 0
    check(indirect == INDIRECT, "indirect call set")
    for site, pc in ((0x564949, TASK), (0x594162, MAP)):
        check(
            [
                (landing, action)
                for lo, hi, landing, action in pads(m, fde, pc)
                if lo <= site < hi
            ]
            == [(CLEANUPS[site], 0)],
            "landing",
        )
    for slot, target in (
        (0x9BC4C8, COMPLETE),
        (0x9BC4E8, WAKE),
        (0x9BCD08, 0x597940),
        (0x9BC550, 0x597C80),
    ):
        check(m.rq(slot) == target, ("GOT target", hex(slot)))
    check(m.rq(rip(body(m, fde, TASK)[0x564B9C])) == COMPLETE, "task set_complete")
    return {
        i.address + i.size: i.address
        for p in (TASK, MAP)
        for i in code(m, fde, p)
        if i.address in INDIRECT
    }


def hook(m, pc, fn):
    m.hooks[pc] = fn
    m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)


def run_futures(m, returns):
    # Stop only at external dependencies. Keep the guest's table loads,
    # inline reference counts, state changes, branches and frees.
    for pc in (
        0x534180,
        0x5A4E30,
        0x52F800,
        0x566F50,
        0x566C20,
        0x565E90,
        0x566E70,
        0x564770,
        0x5656C0,
        0x595650,
        0x5950B0,
        0x594930,
    ):
        hook(m, pc, lambda u: 0)
    callbacks, trace, covered = {}, [], set()
    resume = 0x94B340
    token = 0x87654321

    def pad(uc, pc, size, ctx):
        check(uc.reg_read(DI) == token, "exception token")
        trace.append("resume")
        uc.reg_write(IP, m.RET_SENTINEL)

    m.uc.hook_add(UC_HOOK_CODE, pad, begin=resume, end=resume)

    def reached(uc, pc, size, ctx):
        sp = uc.reg_read(SP)
        site = returns[m.rq(sp)]
        covered.add(site)
        check(callbacks[pc] == INDIRECT[site], "wrong dynamic slot")
        trace.append(
            (
                site,
                uc.reg_read(DI),
                *((uc.reg_read(SI), uc.reg_read(DX)) if callbacks[pc] == 24 else ()),
            )
        )
        if pc == SHARED_DROP and site != fail:
            return  # Keep the real shared_drop and its atomic decrement.
        uc.reg_write(SP, sp + 8)
        if site == fail:
            uc.reg_write(AX, token)
            uc.reg_write(IP, CLEANUPS[site])
        else:
            uc.reg_write(IP, m.rq(sp))

    for offset in (0, 16):
        pc = m.alloc(16)
        callbacks[pc] = offset
        m.wr(pc, b"\xc3")
        m.uc.hook_add(UC_HOOK_CODE, reached, begin=pc, end=pc)
    drop, wake = callbacks
    callbacks[SHARED_DROP] = 24
    m.uc.hook_add(UC_HOOK_CODE, reached, begin=SHARED_DROP, end=SHARED_DROP)
    refs = []
    vt = m.alloc(32)
    m.wr(vt, q(drop, 48, 8, 0))
    wake_vt = m.alloc(32)
    m.wr(wake_vt, q(0, 0, wake, 0))

    def arc():
        ptr = m.alloc(96)
        m.wr(ptr, q(2, 1))
        return ptr

    def payload(addr, n):
        ptr = m.alloc(n)
        data = m.alloc(24)
        m.wr(data, q(ptr, n, 2))
        m.wr(addr, q(SHARED, ptr, n, data))
        refs.append(data + 16)
        return (addr + 24, ptr, n)

    def boxed(addr):
        ptr = m.new(48, 8)
        m.wr(addr, q(ptr, vt))
        return ptr

    for fail in (None, 0x564949):
        trace.clear()
        task = m.alloc(0x358)
        entries = m.new(2 * 72, 8)
        m.wr(task + 0x30, q(2, entries, 2))
        first = payload(entries + 32, 7)
        second = payload(entries + 104, 13)
        m.wr(task + 0x78, q(3))
        m.wr(task + 0xB0, q(2))
        receiver = arc()
        m.wr(task + 0x318, q(receiver))
        if not fail:
            dyn = boxed(task + 0x68)
            sender = arc()
            m.wr(task + 0x320, q(sender))
            m.wr(sender + 48, q(wake_vt, sender + 72, 1))
        m.invoke(TASK, task)
        expect = [(0x564949, *first), (0x564D88 if fail else 0x564949, *second)]
        if fail:
            expect += ["resume"]
        else:
            expect += [(0x564A8E, dyn), (0x564BB2, sender + 72)]
            check(m.rq(sender + 64) == 3 and m.rq(sender) == m.rq(receiver) == 1)
        check(trace == expect and not m.blocks, ("task trace", trace, expect))
    for fail in (None, 0x594162):
        trace.clear()
        root = m.alloc(352)
        m.wr(root, q(6))
        m.wr(root + 0x140, q(arc()))
        name = m.new(32, 8)
        m.wr(root + 0xB8, q(2, name))
        first = payload(name, 11)
        second = payload(root + 0xC8, 19)
        m.invoke(MAP, root)
        expect = [(0x594162, *first), (0x594670 if fail else 0x594194, *second)]
        if fail:
            expect += ["resume"]
        check(trace == expect and not m.blocks, ("map bytes", trace, expect))

    fail = None
    for tag, site in ((5, 0x59420D), (3, 0x59438B)):
        trace.clear()
        root = m.alloc(352)
        m.wr(root, q(tag))
        m.wr(root + 0x70, q(2))
        ptr = boxed(root + 8)
        m.invoke(MAP, root)
        check(trace == [(site, ptr)] and not m.blocks, "dynamic object")
    for stage, first, second in ((0, 0x5942C0, 0x59433D), (3, 0x5943B5, 0x59443F)):
        trace.clear()
        root = m.alloc(352)
        boxed_map = m.new(0x120, 8)
        m.wr(boxed_map, bytes(0x120))
        m.wr(root, q(3, boxed_map))
        m.wr(root + 0x70, q(4))
        m.wr(boxed_map + 0xC1, bytes([stage]))
        m.wr(boxed_map + 0xA8, q(arc()))
        ptr = boxed(boxed_map + (0x40 if stage == 0 else 0xF8))
        extra = boxed(boxed_map + 0x58)
        m.invoke(MAP, root)
        check(trace == [(first, ptr), (second, extra)] and not m.blocks, "inner branch")
    check(covered == INDIRECT.keys(), "missing site")
    check([m.rq(p) for p in refs] == [1, 1, 2, 1, 1, 1, 2, 1], "shared bytes count")
    print("bytes 1.6.1 shared_drop: 6 decrements, two injected exceptions")
    print(
        "8 synthetic runs: 13 distinct indirect sites, including 2 simulated landing pads"
    )


def channels(m, senders, oneshots, waker, state):
    # Keep strong counts above zero. Only the channel state and wake slots
    # are under test, not the allocator behind Arc::drop_slow.
    mac = isinstance(m, MachMachine)
    address, ref = m.alloc(16), m.alloc(16)
    hits = []
    for name, pc in (("wake", address), ("by_ref", ref)):
        m.wr(pc, bytes.fromhex("c0035fd6") if mac and m.arm else b"\xc3")

        def record(uc, pc, size, ctx, name=name):
            hits.append((name, uc.reg_read(m.args[0] if mac else DI)))

        m.uc.hook_add(UC_HOOK_CODE, record, begin=pc, end=pc)
    table = m.alloc(32)
    m.wr(table, q(0, address, ref, 0))
    counter = []
    for site in (waker, state):
        m.uc.hook_add(
            UC_HOOK_CODE,
            lambda u, ip, sz, ctx: counter.append(ip),
            begin=site,
            end=site,
        )

    def enter(pc, p):
        hits.clear()
        counter.clear()
        if mac:
            check(pc in m.image.starts and m.free < STACK - 0x10000, "Mach bounds")
        value = m.invoke(pc, p)
        if mac:
            check(
                m.uc.reg_read(m.pc) == END and m.uc.reg_read(m.sp) == STACK,
                "Mach return",
            )
        return value

    for before in range(16):
        ptr = m.alloc(16)
        m.wr(ptr, q(before))
        check(
            enter(state, ptr) == before
            and m.rq(ptr) == (before if before & 4 else before | 2),
            "completion bits",
        )

    n = 0
    for pc in senders:
        for tag, count, guard in (
            (2, 1, 0),
            (1, 2, 0),
            (0, 1, 0),
            (1, 1, 0),
            (1, 1, 1),
            (1, 1, 2),
        ):
            head = m.alloc(24)
            arc = m.alloc(112)
            shared = m.alloc(24)
            m.wr(head, q(arc, shared, tag))
            m.wr(shared, q(2))
            m.wr(arc, q(2))
            m.wr(arc + 56, q((1 << 63) + 17, count, table, arc + 104, guard))
            enter(pc, head)
            last = tag != 2 and count == 1
            check(counter == ([waker] if last else []), "not AtomicWaker")
            check(
                hits == ([("wake", arc + 104)] if last and not guard else []),
                "wake slot",
            )
            check(m.rq(arc) == m.rq(shared) == 2 - (tag != 2), "two counters")
            check(
                m.rq(arc + 56) == (17 if last else (1 << 63) + 17)
                and m.rq(arc + 64) == count - (tag != 2),
                "bounded state",
            )
            check(
                m.rq(arc + 72) == (0 if last and not guard else table), "waker consumed"
            )
            check(
                m.rq(arc + 88) == (guard | 2 if last and guard else guard),
                "waker flags",
            )
            n += 1
    for pc, offset in oneshots.items():
        # Exercise the TX flag (mask 8). A registered TX task with no RX task
        # distinguishes completing a send from closing the receiver.
        for tag, present, before in [(0, True, 1), (1, False, 1)] + [
            (1, True, i) for i in range(16)
        ]:
            head = m.alloc(16)
            arc = m.alloc(224)
            m.wr(head, q(tag, arc if present else 0))
            m.wr(arc, q(2))
            m.wr(arc + offset - 16, q(table, arc + 208, before))
            enter(pc, head)
            live = tag and present
            check(counter == ([state] if live else []), "not set_complete")
            check(
                hits == ([("by_ref", arc + 208)] if live and before & 5 == 1 else []),
                "by_ref slot",
            )
            check(
                m.rq(arc + offset)
                == (before | 2 if live and not before & 4 else before)
                and m.rq(arc) == 2 - live,
                "oneshot state",
            )
            check(m.rq(arc + offset - 16) == table, "waker borrowed")
            n += 1
    print(
        len(senders),
        "bounded,",
        len(oneshots),
        "optional senders,",
        n,
        "drop cases, 16 completion states",
    )


def shape(m, fde, pc):
    # Retain instructions and local branches. Only mask external transfer
    # displacements, preserving equality of targets and call forms.
    raw = bytearray(m.rd(pc, fde[pc][1] - pc))
    ids = {}
    edges = []
    for i in code(m, fde, pc):
        if i.mnemonic not in ("call", "jmp"):
            continue
        op = i.operands[0]
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            offset = i.disp_offset
            dst = m.rq(rip(i))
        elif op.type == X86_OP_IMM and not pc <= op.imm < fde[pc][1]:
            offset = i.imm_offset
            dst = op.imm
        else:
            continue
        j = i.address - pc + offset
        check(len(raw[j : j + 4]) == 4)
        raw[j : j + 4] = bytes(4)
        edges.append(ids.setdefault(dst, len(ids)))
    return (bytes(raw), edges), list(ids)


def group(m, fde, senders, oneshots, waker, state):
    shapes = {}
    for pc in sorted(set(senders) | set(oneshots)):
        result, targets = shape(m, fde, pc)
        check(targets[0] == (waker if pc in senders else state), "sender helper")
        key = 0 if pc in senders else oneshots[pc]
        check(shapes.setdefault(key, result) == result, "shared shape")
    return shapes


def mach():
    parts = slices()
    check(set(parts) == {"arm64", "x86_64"}, "two Mac slices")
    for arch, data in parts.items():
        img = Mach(arch, data, extra_crates=(b"",))
        machine = MachMachine(img, lse=True)
        arm = machine.arm
        cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        names = {a: n for n, ps in img.names.items() for a in ps}
        glue = "core::ptr::drop_glue::<"
        senders = {p for p, n in names.items() if n.startswith(glue + BOUNDED)}
        oneshots = {
            p: 0x30 if "TrySendError" in n else 0xC0
            for p, n in names.items()
            if n.startswith(glue + ONESHOT)
        }
        check((len(senders), len(oneshots)) == (7, 6))
        waker, state = img.one(WAKER), img.one(SET)
        task = img.one(glue + CLOSURE + ">")
        [mapping] = [
            p
            for p, n in names.items()
            if n.startswith(glue + LAZY + OWNER)
            and n.endswith("one_connection_for::{closure#0}::{closure#1}>>")
        ]
        check(
            (task, mapping) == ((0x19F358, 0x1CEB34) if arm else (0x200590, 0x1DDE80))
        )

        def calls(pc):
            return [
                i.operands[0].imm
                for i in cs.disasm(img.span(pc), pc)
                if i.mnemonic in ("call", "bl") and i.operands[0].type == X86_OP_IMM
            ]

        check(
            state in calls(task)
            and any("UnboundedReceiver" in names.get(p, "") for p in calls(task)),
            "blocking task",
        )
        for atom in ("MapOkFn", "Connecting", "http::uri::Uri"):
            check(
                any(atom in names.get(p, "") for p in calls(mapping)),
                ("Map dependencies", atom),
            )
        for pc in senders | set(oneshots):
            check(calls(pc)[0] == (waker if pc in senders else state), "Mach caller")
        print(arch, "names:", hex(task), hex(mapping), hex(waker), hex(state))
        channels(machine, senders, oneshots, waker, state)


def player(path, shapes, complete, wake):
    check(rustc_196(path), "need 1.96")
    m = Machine(path)
    fde = fdes(path)

    def target(s):
        [pc] = [
            p
            for p, name in m.symbols
            if name == s or name == s.replace("<", "").replace(">", "")
        ]
        return pc

    def matches(prefix):
        start = tuple(
            head + prefix
            for head in ("core::ptr::drop_in_place::<", "core::ptr::drop_in_place<")
        )
        return {p for p, name in m.symbols if name.startswith(start)}

    senders = matches(BOUNDED)
    oneshots = {p: 0x30 for p in matches(ONESHOT) if fde[p][1] - p == 113}
    waker, state = target(WAKER), target(SET)
    check(len(senders) == len(oneshots) == 2, (senders, oneshots))
    check(
        m.rd(state, len(complete)) == complete
        and fde[state][1] - state == len(complete),
        "set_complete code",
    )
    check(
        fde[waker][1] - waker == len(wake)
        and m.rd(waker, len(wake))
        == wake[:51] + bytes.fromhex("31d248875710") + wake[57:],
        "atomic reset variant",
    )
    got = group(m, fde, senders, oneshots, waker, state)
    check(got == {k: shapes[k] for k in (0, 0x30)}, "normalized 1.96 drops")
    channels(m, senders, oneshots, waker, state)


def reference():
    m = Machine(ORIGINAL, reference=True)
    fde = fdes(ORIGINAL)
    shapes = group(m, fde, MPSC, OPTION, WAKE, COMPLETE)
    check(
        {k: len(v[0]) for k, v in shapes.items()} == {0: 176, 0x30: 113, 0xC0: 122},
        "drop body lengths",
    )
    check(
        fde[COMPLETE][1] - COMPLETE == 45
        and fde[WAKE][1] - WAKE == 68
        and m.rd(WAKE + 51, 6) == bytes.fromhex("f048836710fd"),
        "state helper bodies",
    )
    channels(m, MPSC, OPTION, WAKE, COMPLETE)
    run_futures(m, static(m, fde))
    return shapes, m.rd(COMPLETE, 45), m.rd(WAKE, 68)


def validate(starts):
    """Check the two state helpers and the six drops that call them on Linux."""
    rows = {
        COMPLETE: (
            "na:other",
            "tokio-sync",
            SET,
            "观测 0x564b9c 经槽 0x9bc4c8 回传旧状态，未关闭时置位 2。旧值与 5 按位与为 1 时经 +16 借用唤醒。",
        ),
        WAKE: (
            "na:other",
            "third-party",
            WAKER,
            "观测 0x529403 经槽 0x9bc4e8 消费已注册的 Waker 并经 +8 唤醒。具体 crate 按 macOS 具名调用与 1.96 发送端对照推断，原版清位指令不同。",
        ),
    }
    for pc in MPSC:
        rows[pc] = (
            "na:other",
            "drop-glue",
            f"core::ptr::drop_in_place::<{BOUNDED}T>>",
            f"观测 最后一个发送端使 +0x40 归零，清 +0x38 最高位并调 {WAKE:#x}。"
            "空闲时经 +8 消费唤醒，两个 Arc 各减一。推断为有界发送端，T 未定。",
        )
    for pc, offset in OPTION.items():
        rows[pc] = (
            "na:other",
            "tokio-sync",
            f"core::ptr::drop_in_place::<{ONESHOT}T>>>",
            f"观测 外层标记和内部指针非空时，对 +{offset:#x} 调 {COMPLETE:#x}。"
            "旧值与 5 按位与为 1 时经 +16 借用唤醒，一个 Arc 减一。推断为可选发送端，T 未定。",
        )
    check(
        len(starts) == 13263
        and len(rows) == 8
        and rows.keys() <= set(starts)
        and {TASK, MAP}.isdisjoint(starts),
        "start sets",
    )
    reference()
    return rows


def negatives():
    # Introduce one discrepancy per test only inside the emulator. The original
    # ELF, saved evidence and other invocations remain unchanged.
    def reject(ip, msg, fn):
        try:
            fn()
        except AssertionError as e:
            check(msg in str(e), (ip, msg, e))
            print("rejected", hex(ip), msg)
            return
        raise AssertionError(("accepted", hex(ip), msg))

    fde = fdes(ORIGINAL)
    m = Machine(ORIGINAL, reference=True)
    for pc, old, new, msg in (
        (
            0x564949,
            bytes.fromhex("ff5018"),
            bytes.fromhex("ff5010"),
            "indirect call set",
        ),
        (
            0x564D88,
            bytes.fromhex("ff5018"),
            bytes.fromhex("ff5010"),
            "indirect call set",
        ),
        (
            0x564BB2,
            bytes.fromhex("ff5010"),
            bytes.fromhex("ff5018"),
            "indirect call set",
        ),
        (
            0x594670,
            bytes.fromhex("ff5018"),
            bytes.fromhex("ff5010"),
            "indirect call set",
        ),
        (0x59443F, bytes.fromhex("ffd0"), bytes.fromhex("ffd1"), "operand"),
        (VTABLE + 8, q(352), q(351), "map vtable"),
        (SHARED + 24, q(SHARED_DROP), q(0x6B9030), "shared bytes table"),
        (0x968FE0 + 16, q(1163 + (20 << 32)), q(1162 + (20 << 32)), "source location"),
        (0x9BC4C8, q(COMPLETE), q(WAKE), "GOT target"),
        (0x9BC4E8, q(WAKE), q(COMPLETE), "GOT target"),
    ):
        check(m.rd(pc, len(old)) == old, hex(pc))
        m.wr(pc, new)
        try:
            reject(pc, msg, lambda: static(m, fde))
        finally:
            m.wr(pc, old)
    for pc, old, new, msg in (
        (0x69739E, 2, 1, "completion bits"),
        (0x69BB43, 8, 16, "wake slot"),
        # Adding the TX flag to the RX mask suppresses wakes for 9 and 11.
        (0x52A226, 5, 13, "by_ref slot"),
        (0x52A236, 16, 8, "by_ref slot"),
        (0x5293D7, 2, 1, "not AtomicWaker"),
    ):
        m = Machine(ORIGINAL, reference=True)
        check(m.rd(pc, 1) == bytes([old]), hex(pc))
        m.wr(pc, bytes([new]))
        reject(
            pc, msg, lambda: channels(m, (0x5293D0,), {0x52A200: 0x30}, WAKE, COMPLETE)
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--player",
        action="append",
        type=Path,
        required=True,
        help="Unstripped official-style Rust 1.96 Linux player build",
    )
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    check(__debug__, "run without -O for Mac guest checks")
    scan()
    group_data = reference()
    mach()
    for path in args.player:
        player(path, *group_data)
    if args.negative:
        negatives()
    print("OK, two future drops and six channel drops checked")


if __name__ == "__main__":
    main()
