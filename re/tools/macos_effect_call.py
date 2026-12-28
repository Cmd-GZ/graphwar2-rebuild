#!/usr/bin/env python3
"""Observe caller registers, table insertion and tag 44 at four pinned Mach-O revisions.

Run client construction and actual downstream dispatch in Unicorn. Supplying an
in-memory event isolates this from networking and serialization. Never transfer
an older add_effect address or calling convention to a newer binary.
"""

import argparse
from hashlib import sha256
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from linux_oracle import LinuxOracle
from macos_history import load, tsv
from macos_history_registration import direct_target, stub_clock
from macos_machine import MachMachine, arm, x86, mac_imports, STACK
from macos_name_dispatch import CLIENT, HANDLER, REMOTE, PATH
from macos_symbols import Mach
from player_client_machine import REPLAY_ENDPOINT

MASK = (1 << 64) - 1
ADD = PATH + "effect_manager::GraphwarEffectManager>::add_effect"
REGISTER = (
    PATH
    + "module_container::GraphwarModuleContainer>::add_module::<graphwarrust::graphwar_effect_manager::GraphwarEffectManager>"
)
APPEND = PATH + "event_queue::GraphwarEventQueue>::add_event"
DOWN = REMOTE + "handle_server_remote_event"
# Clock call, effect call, coordinate read, insertion call, event queue call.
SITES = {
    "2.0.53/x86_64": (0x5663DD, 0x8ABFB, 0x16A42D, 0x16A451, 0x16A496),
    "2.0.53/arm64": (0x48620C, 0x9F08C, 0x6EF74, 0x6EF90, 0x6EFC8),
    "2.0.54/x86_64": (0x5662ED, 0xE0E4B, 0xC8F1D, 0xC8F41, 0xC8F86),
    "2.0.54/arm64": (0x486174, 0xBC178, 0x15E84C, 0x15E868, 0x15E8A0),
    "2.0.57/x86_64": (0x54524D, None, None, 0x134F3A, 0x134FA0),
    "2.0.57/arm64": (0x48243C, None, None, 0xD6A0C, 0xD6A40),
    "2.0.60/x86_64": (0x54A18D, None, None, 0x18DFBA, 0x18E020),
    "2.0.60/arm64": (0x486F04, None, None, 0x92D94, 0x92DC8),
}
MARKER = pack("<dd", -98.625, 0.125)
ROWS = [
    (0xA4372B91, -0.0, 1.0000000000000002, 2, 0x95332111),
    (0xA4372B91, 1.5, -3.25, 0, 701),
    (42, 2.875, 3.5, 1, 702),
    (43, -5.5, 0.0, 3, 703),
    (42, -6.75, 2.25, 3, 704),
]


class Busy(Exception):
    """Stop before stack unwinding."""


def boot(vm, clock):
    uc, image = vm.uc, vm.image
    used = stub_clock(vm, clock)
    mac_imports(vm, random_bytes=bytes(range(16)), mutexes={})
    c, a = vm.alloc(72), vm.alloc(64)
    vm.wr(a, REPLAY_ENDPOINT)
    regs = []
    register = image.one(REGISTER)
    uc.hook_add(
        UC_HOOK_CODE,
        lambda u, *_: regs.append(u.reg_read(vm.args[1])),
        begin=register,
        end=register,
    )
    if vm.arm:
        uc.reg_write(arm.UC_ARM64_REG_X8, c)
        vm.invoke(image.one(CLIENT), a, 0, 0, 0)
    else:
        vm.invoke(image.one(CLIENT), c, a, 0, 0, 0)
    [m] = regs
    q = vm.rq(c)
    assert used == [clock] and vm.rq(m + 32) == q and vm.rq(q + 48) == 1
    vm.invoke(image.one(HANDLER + "process_events"), c + 8)
    assert vm.rq(q + 48) == vm.rq(m + 72) == 0 and vm.rq(q + 24) == 4
    return c, m, q


def probe(key, image, delta, negative):
    clock, call, xy, put, send = SITES[key]
    vm = MachMachine(image, lse=True)
    uc = vm.uc
    down, append = image.one(DOWN), image.one(APPEND)
    add = image.one(ADD) if call else None
    assert image.names.get(ADD, set()) == ({add} if call else set())
    assert delta[key] == (hex(add) if add else "—")
    if call:
        assert direct_target(vm, call) == add and down <= call < down + len(
            image.span(down)
        )
        assert add <= xy < put
    owner = add or down
    assert owner <= put < send < owner + len(image.span(owner))
    assert direct_target(vm, send) == append
    insert = direct_target(vm, put)
    assert insert in image.starts
    panic = image.one("core::cell::panic_already_borrowed")
    c, m, q = boot(vm, clock)
    event = vm.alloc(72)

    def state():
        records = {
            unpack("<I", vm.rd(s, 4))[0]: vm.rd(s + 8, 21)
            for s in LinuxOracle.buckets(vm, m + 48, 32)
        }
        assert len(records) == vm.rq(m + 72)
        return records

    def ring():
        cap, p, head, n = unpack("<4Q", vm.rd(q + 24, 32))
        assert cap == 4 and head < cap and n <= cap
        return [vm.rd(p + 72 * ((head + j) % cap), 33) for j in range(n)]

    def frame():
        ret = uc.reg_read(arm.UC_ARM64_REG_LR) if vm.arm else vm.rq(uc.reg_read(vm.sp))
        return ret - (4 if vm.arm else 5)

    position = 0

    def entered(u, pc, n, _):
        nonlocal position
        a, b, p, d, e = (u.reg_read(r) for r in vm.args[:5])
        assert vm.rq(m + 16) == MASK
        if pc == add:
            assert frame() == call and a == m + 24
            assert (b & 0xFFFFFFFF, d & 0xFF, e & 0xFFFFFFFF) == (ident, kind, tick)
            assert p % 8 == 0 and uc.reg_read(vm.sp) <= p <= STACK - 16 and vm.rd(p, 16) == raw[8:24]
            position = p
            if mode == "float":
                # Overwrite only the conventional first two FP registers.
                reg = arm.UC_ARM64_REG_D0 if vm.arm else x86.UC_X86_REG_XMM0
                for i, word in enumerate(unpack("<QQ", MARKER)):
                    u.reg_write(reg + i, word)
                    assert u.reg_read(reg + i) == word
            if mode == "pointer":
                vm.wr(p, MARKER)
            order.append("call")
        elif pc == insert:
            assert frame() == put and state() == before
            table, k, s = (a, b, p) if vm.arm else (b, p, d)
            assert (
                table == m + 48
                and k & 0xFFFFFFFF == ident
                and vm.rd(s, 21) == after[ident]
            )
            order.append("insert")
        elif pc == append:
            assert frame() == send and a == q + 24 and vm.rq(q + 16) == MASK
            assert vm.rd(b, 33) == want and state() == after and ring() == pending
            order.append("enqueue")
        elif pc == panic:
            assert mode == "busy" and vm.rq(q + 16) == 1
            start, size, line, col = unpack("<QQII", vm.rd(a, 24))
            assert (
                size < 256 and vm.rd(start, size) == b"src/graphwar_effect_manager.rs"
            )
            raise Busy(line, col)
        else:
            assert pc == xy
            assert vm.rd(position, 16) == want[8:24]
            order.append("xy")

    def read(u, op, p, n, v, _):
        if p >= event and p < event + 72:
            incoming.append((p - event, n))
        elif u.reg_read(vm.pc) == xy:
            assert position
            reads.append((p - position, n))

    def write(u, op, p, n, v, _):
        pc = u.reg_read(vm.pc)
        assert n == 8
        if p == m + 16:
            if v:
                assert state() == before
                assert [i for i, _ in incoming] == (
                    [0, 24, 28, 32, 8, 16] if call else [0, 8, 16, 24, 28, 32]
                )
                if mode == "source":
                    vm.wr(event + 8, MARKER)
            else:
                assert state() == after and ring() == pending + [want]
        if p == q + 16:
            assert state() == after and vm.rq(m + 16) == MASK
            assert ring() == (pending if v else pending + [want])
        if p == q + 48:
            assert vm.rq(q + 16) == MASK and v == len(pending) + 1
            phase = "length"
        else:
            assert v & MASK in (MASK, 0)
            phase = ("effect" if p == m + 16 else "queue") + ("+" if v else "-")
        order.append(phase)
        sites[phase] = pc

    for p in (add, xy, insert, append, panic):
        if p:
            uc.hook_add(UC_HOOK_CODE, entered, begin=p, end=p)
    for p in (m + 16, q + 16, q + 48):
        uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=p, end=p)
    uc.hook_add(UC_HOOK_MEM_READ, read, begin=event, end=event + 71)
    if call:
        uc.hook_add(UC_HOOK_MEM_READ, read, begin=STACK - 8192, end=STACK - 1)
    uc.ctl_flush_tb()
    sites = {}
    modes = ["normal", "replace"]
    if negative:
        modes += ["float", "pointer"] if call else ["source"]
        modes.append("busy")
    cases = dict(
        zip(("normal", "replace", "float", "pointer", "busy"), ROWS, strict=True)
    )
    cases["source"] = cases["float"]
    for mode in modes:
        ident, x, y, kind, tick = cases[mode]
        incoming, reads, order = [], [], []
        raw = pack("<QddIIB", 2**63 + 44, x, y, ident, tick, kind)
        vm.wr(event, raw)
        pending, before = ring(), state()
        if mode == "busy":
            vm.wq(q + 16, 1)
        want = raw[:8] + MARKER + raw[24:] if mode == "pointer" else raw
        after = before | {ident: want[8:24] + want[28:33]}
        seq = ["effect+"] + (["call", "xy"] if add else []) + ["insert"]
        try:
            vm.invoke(down, event, c, c + 64)
        except Busy as ex:
            assert mode == "busy" and state() == after and ring() == pending
            assert vm.rq(q + 16) == 1 and vm.rq(m + 16) == MASK
            assert ex.args == (87, 26), ex.args
            print("stopped before unwind", ex.args)
        else:
            assert mode != "busy" and state() == after and ring() == pending + [want]
            assert vm.rq(m + 16) == vm.rq(q + 16) == 0
            seq += ["queue+", "enqueue", "length", "queue-", "effect-"]
        assert order == seq, (order, seq)
        assert reads == ([(0, 8), (8, 8)] if call else [])
        assert sorted(incoming) == [
            (0, 8),
            (8, 8),
            (16, 8),
            (24, 4),
            (28, 4),
            (32, 1),
        ], incoming
        if mode in ("source", "pointer"):
            assert vm.rd(event + 8, 16) == (MARKER if mode == "source" else raw[8:24])
    print(
        key,
        sha256(image.data).hexdigest()[:16],
        "down",
        hex(down),
        "fields",
        *[o for o, _ in incoming],
        "add_effect",
        delta[key],
        "caller",
        hex(call) if call else "—",
        "xy",
        hex(xy) if xy else "—",
        "put",
        hex(put),
        "queue",
        hex(send),
        "to",
        hex(append),
        "modes",
        *modes,
    )
    print(" ".join(f"{k}={v:#x}" for k, v in sites.items()))


def main():
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    [delta] = [r for r in tsv("macos_history_delta.tsv") if r["symbol"] == ADD]
    versions, _ = load()
    keys = []
    for ver, images in versions.items():
        for arch, image in images.items():
            key = f"{ver}/{arch}"
            print("probe", key)
            keys.append(key)
            probe(
                key,
                Mach(arch, image.data, extra_crates=[b"panic_already"]),
                delta,
                args.negative,
            )
    assert keys == list(SITES)
    print("OK", len(keys), "slices")


if __name__ == "__main__":
    main()
