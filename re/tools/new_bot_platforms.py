#!/usr/bin/env python3
"""Observe the upstream queue argument on each 2.0.60 dispatcher.

Run with isolated registries and streams from connection_removed_ingress. A
fresh pair of queue objects distinguishes the argument from managers' own
outbox. Swapping the slot checks value lifetime in the emulator only.
"""

import argparse
import gc
from struct import pack, unpack

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from color_selection import rng
from connection_removed_ingress import B, CALLER, HIGH, MASK, Dispatch
from empty_request_platforms import STAMP, install
from macos_symbols import Mach, slices
from server_connection_oracle import frame
from windows_machine import WindowsMachine

# Upstream dispatcher, is_leader, thread_rng, load connection & level, load
# queue (Windows: caller-side), call leader, test/take/give final RefMut.
# Addresses are image VAs except for Windows RVAs.
SITES = {
    "linux": (
        (0x3DEE00, 0x3E5910, 0x750180),
        (0x3DF374, 0x3DF377, 0x3DF381, 0x3DF397),
        (0x3E1439, 0x3E1445, 0x3E14E4),
    ),
    "android": (
        (0x3E3AD0, 0x3E995C, 0x6C7FF8),
        (0x3E3F10, 0x3E3F10, 0x3E3F14, 0x3E3F28),
        (0x3E5AAC, 0x3E5ABC, 0x3E5AE0),
    ),
    "windows": (
        (0x197680, 0x19DEF0, 0x4AFC20),
        (0x197B52, 0x197B56, 0x1A01B5, 0x197B6E),
        (0x199D67, 0x199D72, 0x199E09),
    ),
    "x86_64": (
        (0x188E20, 0x190910, 0x3D1F60),
        (0x18935A, 0x189362, 0x18936B, 0x189382),
        (0x18B3EC, 0x18B3F7, 0x18B433),
    ),
    "arm64": (
        (0x8EB50, 0x95008, 0x358004),
        (0x8F0F4, 0x8F0F4, 0x8F0F8, 0x8F10C),
        (0x90A68, 0x90A74, 0x90A9C),
    ),
}
CALLS = {
    "linux": (0x45B480, 0x45B4FD),
    "android": (0x48C9C8, 0x48CA20),
    "windows": (0x1A0299, 0x1A0319),
    "x86_64": (0x53922, 0x53A47),
    "arm64": (0xF600C, 0xF60D0),
}
SPAWN = [13, 24, 61, 15, 24, 56, 15, 24, 56]
EXTRA = [
    b"panic_already",
    b"__rust_dealloc",
    b"3Utc3now",
    b"5stdio6__print",
    b"5alloc3fmt6format12format_inner",
    b"rand",
]


def caller(d):
    """Verify the two paths in the server loop (normal and read error)."""
    base = B if d.windows else 0
    md = Cs(CS_ARCH_ARM64, 0) if d.arm else Cs(CS_ARCH_X86, CS_MODE_64)
    (up, leader, _), (_, _, slot, lead), _ = SITES[d.arch]

    def ins(pc, want):
        op = next(md.disasm(d.vm.rd(pc + base, 16), pc))
        got = f"{op.mnemonic} {op.op_str}"
        assert got == want, (hex(pc), got, want)
        print(f"  {pc:#x} {got}")

    def calls(pc, target):
        ins(pc, ("bl #" if d.arm else "call ") + hex(target))

    calls(lead, leader)
    if d.windows:
        # The inlined tick callback borrows the handler at Rc+24.
        assert any(
            "GraphwarServerConnectionHandler33subscribe_to_events_event_handler" in name
            for name in d.vm.text[base + 0x19FE00]
        ), d.vm.text[base + 0x19FE00]
        ins(0x19FE13, "mov rdx, qword ptr [rcx]")
        ins(0x19FE51, "cmp qword ptr [rdx + 0x10], 0")
        ins(0x19FE61, "mov qword ptr [rdx + 0x10], 0xffffffffffffffff")
        ins(0x19FE56, "mov qword ptr [rsp + 0x28], rdx")
        ins(0x19FE7A, "lea rax, [rdx + 0x90]")
        ins(0x19FE81, "mov qword ptr [rsp + 0x40], rax")
        ins(0x1A01B0, "mov rax, qword ptr [rsp + 0x28]")
        ins(slot, "mov rsi, qword ptr [rax + 0x88]")
        ins(0x1A01C1, "call 0x534f0")
        ins(0x1A021B, "call 0xe7860")
        ins(0x1976CA, "mov r14, r9")
    elif not d.arm:
        mac = d.mac
        ins(0x53434 if mac else 0x45B031, "mov r15, rdi")
        ins(0x537A5 if mac else 0x45B303, "lea rax, [r15 + 0x68]")
        queue = "[rbp - 0x50]" if mac else "[rsp + 0x28]"
        modules = "[rbp - 0x38]" if mac else "[rsp + 0x18]"
        ins(0x537A9 if mac else 0x45B307, f"mov qword ptr {queue}, rax")
        ins(0x5343B if mac else 0x45B038, "lea rax, [rdi + 0x70]")
        ins(0x5343F if mac else 0x45B03C, f"mov qword ptr {modules}, rax")
    else:
        ins(0xF5C78 if d.mac else 0x48C664, "mov x19, x0")
    for pc in CALLS[d.arch]:
        if d.windows:
            ins(
                pc - 27 if pc == 0x1A0299 else pc - 24,
                "mov rax, qword ptr [rsp + 0x40]",
            )
            ins(
                pc - 22 if pc == 0x1A0299 else pc - 19,
                "mov qword ptr [rsp + 0x20], rax",
            )
            ins(pc - 3, "mov r9, rsi")
        elif d.arm:
            ins(pc - 16, "add x3, x19, #0x68")
            ins(pc - 12, "add x4, x19, #0x70")
        else:
            step = 4 if mac else 5
            ins(pc - 2 * step, f"mov rcx, qword ptr {queue}")
            ins(pc - step, f"mov r8, qword ptr {modules}")
        calls(pc, up)


def run(arch, image=None):
    d = Dispatch(arch, STAMP, image=image)
    m = d.vm
    base = B if d.windows else 0
    (up, leader, tls), (cid, level, load, _), (test, take, give) = SITES[arch]
    assert d.up == up + base
    if d.mac:
        assert image.one("rand::rngs::thread::thread_rng") == tls
    caller(d)
    # Thread randomness used by the palette; no validation of color selection.
    if not hasattr(m, "wq"):
        m.wq = lambda p, v: m.wr(p, pack("<Q", v))
    rng(m, tls + base, d.arm)
    writes = []

    def send(fd, p, n, flags, *_):
        assert fd == 42
        writes.append(m.rd(p, n))
        return n

    install(d, send)
    m.wr(d.stream, pack("<Q", 42))
    slot = m.alloc(8)

    def queue():
        p = m.alloc(88)
        m.wr(p, pack("<11Q", 1, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        return p

    dest, other = queue(), queue()
    observed = []
    swap = False
    active = False

    def access(u, op, p, n, value, watch):
        if not active:
            return
        origin, label = watch
        pc = u.reg_read(d.pc) - base
        old = int.from_bytes(m.rd(p, n), "little")
        offset = p - origin
        if label == "event":
            assert op == UC_MEM_READ
            if m.rq(d.event) == HIGH + 9:
                assert n == (8 if offset == 0 else 4)
            name = f"e{offset}"
        elif label == "slot":
            assert op == UC_MEM_READ and old == dest and n == 8
            name = "slot"
        elif label == "internal":
            assert op != UC_MEM_READ and n == 8
            name = "manager"
        else:
            assert label == "external" and offset == 16 and n == 8, (label, offset, n)
            if op == UC_MEM_READ:
                assert old in (0, MASK)
                name = "test" if old == 0 else "release_read"
            else:
                assert old + (value & MASK) == MASK
                name = "take" if old == 0 else "give"
        observed.append((name, pc))

    def is_leader(u, pc, n, _):
        if not active:
            return
        assert (
            u.reg_read(d.args[0]) == d.client + 64
            and u.reg_read(d.args[1]) & 0xFFFFFFFF == CALLER
        )
        observed.append(("leader", pc - base))
        if swap:
            m.wq(slot, other)

    def watch(p, n, label, hooks=UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE):
        m.uc.hook_add(hooks, access, (p, label), begin=p, end=p + n - 1)

    watch(slot, 8, "slot")
    watch(d.event, 72, "event")
    watch(dest, 24, "external")
    watch(other, 24, "unexpected")
    watch(d.q + 48, 8, "internal", UC_HOOK_MEM_WRITE)
    m.uc.hook_add(UC_HOOK_CODE, is_leader, begin=leader + base, end=leader + base)
    m.uc.ctl_flush_tb()

    def rows(p):
        cap, buf, head, n, _, _, k = unpack("<7Q", m.rd(p + 24, 56))
        assert n <= cap and not k and m.rq(p + 16) == 0
        return [buf + ((head + i) % cap) * 72 for i in range(n)]

    def step(tag, *, birth=False, mode=""):
        nonlocal swap, active
        swap = mode == "substitute"
        managers = len(rows(d.q))
        external = len(rows(dest))
        expected = 10 if tag == 9 and birth else {6: 6, 70: 71}.get(tag)
        event = pack("<QII56x", HIGH + tag, CALLER, 7)
        if tag == 6:
            event = pack("<QQ16xI36x", HIGH + tag, d.none, CALLER)
        if tag == 70:
            event = pack("<QQQQI36x", HIGH + tag, 0, 1, 0, CALLER)
        m.wr(d.event, event)
        m.wq(slot, dest)
        observed.clear()
        writes.clear()
        active = True
        # In the DLL only the *value* of the queue slot crosses the call boundary.
        try:
            if d.windows:
                m.wq(m.SP + 40, d.client + 64)
                WindowsMachine.invoke(m, d.up, CALLER, d.event, d.stream, m.rq(slot))
            else:
                m.invoke(d.up, CALLER, d.event, d.stream, slot, d.client + 64)
        finally:
            active = False
        print(f"  tag={tag} {mode}", *(f"{pc:x}:{name}" for name, pc in observed))
        assert m.rq(slot) == (other if swap else dest)
        assert m.rd(dest, 24) == m.rd(other, 24) == pack("<3Q", 1, 1, 0)
        assert rows(other) == [] and m.rq(d.q) == 24
        appended = rows(d.q)[managers:]
        assert [m.rq(p) - HIGH for p in appended] == (SPAWN if birth else [])
        extra = rows(dest)[external:]
        assert [m.rq(p) - HIGH for p in extra] == ([expected] if expected else [])
        assert b"".join(writes) == (
            frame("TickReply", current_tick=0) if tag == 1 else b""
        )
        if tag == 9 and birth:
            assert unpack("<III", m.rd(extra[0] + 8, 12)) == (
                CALLER,
                unpack("<I", m.rd(appended[0] + 8, 4))[0],
                7,
            )
        names = [k for k, _ in observed]
        assert names.count("slot") == int(not d.windows and tag in (9, 6, 70))
        assert names.count("leader") == int(tag in (9, 18))
        assert names.count("manager") == len(appended)
        assert (
            names.count("test")
            == names.count("take")
            == names.count("give")
            == len(extra)
        )
        if tag == 9:
            prefix = (
                [("e8", cid), ("e12", level)]
                + ([] if d.windows else [("slot", load)])
                + [("leader", leader)]
            )
            assert names[0] == "e0" and observed[1 : len(prefix) + 1] == prefix
            assert names == ["e0"] + [k for k, _ in prefix] + (
                ["manager"] * 9 + ["test", "take", "release_read", "give"]
                if birth
                else []
            )
            if birth:
                assert (observed[-4][1], observed[-3][1], observed[-1][1]) == (
                    test,
                    take,
                    give,
                )
        elif tag == 8:
            assert names == ["e0", "e8"] + ["manager"] * len(appended)
        elif tag == 1:
            assert names == ["e0"]
        elif tag == 18:
            assert names == ["e0", "leader"]

    step(9, mode="no-player")
    step(18)
    step(1)
    step(8, mode="connecting")
    m.wr(d.event, pack("<QII56x", HIGH + 13, 76, CALLER))
    m.invoke(d.down, d.event, d.client, d.client + 64)
    assert len(rows(d.q)) == 1
    step(9, mode="leader-connecting")
    m.wr(d.state, b"\x01")
    step(9, birth=True, mode="leader-setup")
    step(9, birth=True, mode="substitute")
    step(8, birth=True, mode="leader-setup")
    step(6)
    step(70)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    if not __debug__:
        p.error("run without -O")
    for arch in ("linux", "android", "windows"):
        run(arch)
        gc.collect()
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        run(arch, Mach(arch, data, extra_crates=EXTRA))
        gc.collect()
    print("PASS 5 reference images, 2 call sites and 10 dispatches each")


if __name__ == "__main__":
    main()
