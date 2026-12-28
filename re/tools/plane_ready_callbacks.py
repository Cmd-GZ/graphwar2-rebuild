#!/usr/bin/env python3
"""Run the three GraphwarPlane subscriptions on Linux and Android.

Read the event names and vtables from ready's subscription calls. Supply
cold and warm Gd captures, stubbing the engine lookup, RTTI and main-thread
check. Execute the real borrow, cache writes and rectangle updates.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm

from android_grid import REF, ORIGINAL, symbols
from crossarch_emu import A64, STACK, STACK_SZ
from gdext_layout import player_layout
from linux_oracle import REF_DIR
from player_machine import Machine, DI, SI, DX, IP, R8, SP
from ready_copies import eq, pack, target

CLASS = "::graphwar_plane::GraphwarPlane"
READY = CLASS + " as godot_core::gen::classes::control::re_export::IControl>::ready"
EVENTS = (
    (b"add_obstacle_event", 40, (500, 320, 540, 360)),
    (b"destroy_obstacle_event", 41, (460, 240, 500, 280)),
    (b"clear_obstacles_event", 39, (0, 0, 1000, 600)),
)
X0, X1, X2, X4, PC = (
    getattr(arm, f"UC_ARM64_REG_{r}") for r in ("X0", "X1", "X2", "X4", "PC")
)


def locate(m, path, android):
    """Execute the final argument setup for each subscribe_to_event."""
    if android:
        digest = sha256(m.data).hexdigest()
        if path is None:
            eq(digest, ORIGINAL)
        eq(".note.android.ident" in m.secmap, True)
        print("Android", digest)
        sym = symbols(m)
        names = {p: s for p, _, s in sym}

        def site(owner, end):
            (addr,) = {p for p, _, s in sym if owner in s and s.endswith(end)}
            return addr

        ready = site(CLASS, READY)
        subscribe = site("::GraphwarBackend", "::subscribe_to_event")
        thread = site("::BindingStorage", "::ensure_main_thread")
        rtti = site(CLASS, ">::check_rtti") if path else 0x383070

        (size,) = (n for p, n, s in sym if p == ready)
        code = Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(m.rd(ready, size), ready)
        spans = [
            (p - 24, p)
            for p, _, op, a in code
            if op == "bl" and int(a[1:], 0) == subscribe
        ]
        address, length, table, ip = X1, X2, X4, PC
    else:
        names = dict(m.symbols)
        ready = m.pick(READY) if path else 0x4B7A70
        subscribe = (
            m.pick("::GraphwarBackend>::subscribe_to_event") if path else 0x514B40
        )
        thread = (
            m.pick("::BindingStorage>::ensure_main_thread") if path else m.rq(0x9BA6A8)
        )
        rtti = m.pick(CLASS + ">>::check_rtti") if path else 0x406F60

        code = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(ready, 0x800), ready))
        spans = [
            (code[i - 4][0], op[0])
            for i, op in enumerate(code)
            if target(m, op) == subscribe
        ]
        address, length, table, ip = SI, DX, R8, IP
    if path:
        layout = player_layout(path, arch="aarch64" if android else "x86_64")
        api, live = layout.binding, layout.live
        eq(m.rq(layout.got), api)
    else:
        api, live = m.rq(0x8AED10 if android else 0x9BA6B0), 0x14F0
        if android:
            eq(api, 0x8B4D20)

    print(f"ready={ready:#x} rtti={rtti:#x} subscribe={subscribe:#x}")
    entries = []
    for i, ((start, end), (name, _, _)) in enumerate(zip(spans, EVENTS, strict=True)):
        u = m.uc
        for r in (address, length, table):
            u.reg_write(r, 0)
        u.emu_start(start, end, count=8)
        eq(u.reg_read(ip), end)
        eq(u.reg_read(length), len(name))
        eq(m.rd(u.reg_read(address), len(name)), name)
        vt = u.reg_read(table)
        eq(m.rd(vt + 8, 16), pack(24, 8))
        once, body = m.rq(vt + 24), m.rq(vt + 32)
        if path:
            eq(names[body].startswith(names[ready] + "::{"), True)
            eq(
                names[body] in names[once]
                and names[once].endswith("::call_once::{shim:vtable#0}"),
                True,
            )
        elif android:
            eq(
                (end, vt, once, body),
                (
                    0x4BDE70 + 0xB0 * i,
                    0x85AC30 + i * 40,
                    0x4D56A0 if i < 2 else 0x4D5FEC,
                    0x4BE1EC if i < 2 else 0x4BE380,
                ),
            )
        else:
            eq(
                (end, vt, once, body),
                (
                    (0x4B7CB1, 0x4B7D67, 0x4B7E19)[i],
                    0x95E558 + i * 40,
                    0x4D8E30 if i < 2 else 0x4D94F0,
                    0x4B8210 if i < 2 else 0x4B8010,
                ),
            )
        entries.append((body, once))
        print(f"{name.decode()} {end:#x} table={vt:#x} body={body:#x} once={once:#x}")
    return api, live, rtti, thread, entries


def probe(path=None, *, android=False, previous=False, mutation=None):
    m = (
        A64(path or REF)
        if android
        else Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=not path)
    )
    api, live, rtti, thread, entries = locate(m, path, android)
    if mutation:
        pc, expected, new = mutation
        eq(m.rd(pc, len(expected)), expected)
        eq(len(new), len(expected))
        m.wr(pc, new)
    scene, state, storage, lookup, event, queue = [
        m.alloc(n) for n in (0x110, 48, 16, 16, 72, 80)
    ]
    idle = pack(0, scene, 0, 0, 0, 0)
    m.wr(state, idle)
    m.wr(storage, pack(state))
    m.wr(api + live, b"\1")
    m.wr(api + 0x1260, pack(0x713))
    m.wr(api + 0x428, pack(lookup))
    arg, next_arg, size, pc, sp, limit = (
        (X0, X1, X2, PC, arm.UC_ARM64_REG_SP, STACK + STACK_SZ)
        if android
        else (DI, SI, DX, IP, SP, m.STACK_BASE + m.STACK_SIZE)
    )
    log = []
    stores = set()

    def check(u):
        nonlocal borrowed
        label = m.rd(u.reg_read(next_arg), u.reg_read(size))
        obj = u.reg_read(arg)
        eq(m.rd(obj, 24), m.rd(env, 24))
        if label == b"clone" or previous:
            eq(obj, env)
        else:
            eq(u.reg_read(sp) <= obj <= limit - 24, True)
        if label == b"bind_mut":
            borrowed = obj
        log.append(label)

    def get(u):
        eq((u.reg_read(arg), u.reg_read(next_arg)), (0xC001, 0x713))
        log.append(b"lookup")
        return storage

    def write(u, access, p, n, x, _):
        if p == env + 16 or borrowed and p == borrowed + 16:
            eq((n, x), (8, storage))
            log.append(b"capture" if p == env + 16 else b"stack")
            stores.add(u.reg_read(pc))

    handlers = {rtti: check, thread: lambda _: 0, lookup: get}

    def skip(u, addr, *_):
        u.reg_write(X0, handlers[addr](u) or 0)
        u.reg_write(PC, u.reg_read(arm.UC_ARM64_REG_X30))

    for addr, fn in handlers.items():
        if not android:
            m.hooks[addr] = fn
        m.uc.hook_add(
            UC_HOOK_CODE, skip if android else m._dispatch, begin=addr, end=addr
        )
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write)

    runs = lookups = 0
    for (body, once), (_, tag, rect) in zip(entries, EVENTS, strict=True):
        x = 1.0 if tag == 40 else -1.0
        payload = struct.pack("<Q3d", (1 << 63) + tag, x, x * 2, 0.875) + bytes(40)
        m.wr(event, payload)
        for fn, reps in ((body, 2), (once, 1)):
            for warm in (False, True):
                env = m.alloc(24)
                m.wr(env, pack(0xC001, 0xC002, storage if warm else 0))
                before = struct.pack("<4i", 1, 2, 3, 4)
                m.wr(queue, before + bytes(64))
                m.wr(scene, bytes(80) + pack(5, queue, 1) + bytes(168))
                for _ in range(reps):
                    log.clear()
                    borrowed = None
                    need = not m.rq(env + 16)
                    if android:
                        m.call(fn, (env, event), max_steps=2400)
                    else:
                        m.invoke(fn, env, event)
                    want = [b"bind_mut"] if previous else [b"clone", b"bind_mut"]
                    if need:
                        want.extend([b"lookup", b"capture" if previous else b"stack"])
                    eq(log, want)
                    eq(
                        m.rd(env, 24),
                        pack(0xC001, 0xC002, storage if previous or warm else 0),
                    )
                    eq(m.rd(event, 72), payload)
                    eq(m.rd(state, 48), idle)
                    before = (b"" if tag == 39 else before) + struct.pack("<4i", *rect)
                    eq(
                        m.rd(scene, 0x110),
                        bytes(80) + pack(5, queue, len(before) // 16) + bytes(168),
                    )
                    eq(m.rd(queue, len(before)), before)
                    lookups += log.count(b"lookup")
                    runs += 1
    eq((runs, lookups), (18, 6 if previous else 9))
    eq(len(stores), 1)
    if not path:
        eq(stores, {0x386120 if android else 0x409CFF})
    print(
        runs,
        "callbacks",
        lookups,
        "queries",
        "capture" if previous else "stack",
        *map(hex, stores),
    )


def captures():
    """Run Linux ready with its actual Control cast, retaining all three captures."""
    from plane_oracle import PlaneOracle, cases, CX

    vm = PlaneOracle()
    del vm.hook_funcs[0x44B7F0]
    vm.wr(vm.scene + 0x70, pack(0xC001, 0xC002))
    vm.wq(0x9C0EF8, 0x357 << 32)
    seen, result = [], []

    def dynamic(u):
        eq(u.reg_read(SI) & 0xFFFF, 0x357)
        seen.append(vm.rd(u.reg_read(DI), 16))
        return 1

    def subscribe(u, _):
        result.append((u.reg_read(R8), vm.rd(u.reg_read(CX), 24)))

    vm.hook(0x409120, dynamic)
    vm.trace(0x514B40, subscribe)
    vm.frame(*next(cases()))
    eq(seen, [pack(0xC001, 0xC002)] * 3)
    eq(result, [(0x95E558 + i * 40, obj + pack(0)) for i, obj in enumerate(seen)])
    print("Linux: three cold captures from ready")


def negatives():
    # Disable clone or suppress the cache write, one instruction at a time.
    trace = [b"clone", b"bind_mut", b"lookup", b"stack"]
    for android, pc, old in (
        (False, 0x4B8241, "e8 1a ed f4 ff"),
        (False, 0x4B803C, "e8 1f ef f4 ff"),
        (False, 0x4D8E59, "e8 02 e1 f2 ff"),
        (False, 0x409CFF, "49 89 46 10"),
        (True, 0x4BE224, "93 13 fb 97"),
        (True, 0x4BE3B4, "2f 13 fb 97"),
        (True, 0x4D56D8, "66 b6 fa 97"),
        (True, 0x386120, "80 0a 00 f9"),
    ):
        ins = bytes.fromhex(old)
        nop = bytes.fromhex("1f 20 03 d5") if android else b"\x90" * len(ins)
        try:
            probe(android=android, mutation=(pc, ins, nop))
        except ValueError as exc:
            want = trace[:-1] if pc in (0x409CFF, 0x386120) else trace[1:]
            eq(exc.args, ((want, trace),))
            print("rejected", hex(pc))
        else:
            raise AssertionError(hex(pc))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    for flag in ("player", "previous", "android", "previous-android"):
        parser.add_argument("--" + flag, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    captures()
    probe()
    probe(android=True)
    for path in args.player:
        probe(path)
    for path in args.previous:
        probe(path, previous=True)
    for path in args.android:
        probe(path, android=True)
    for path in args.previous_android:
        probe(path, android=True, previous=True)
    if args.negative:
        negatives()
    for platform, paths in (("Linux", args.player), ("Android", args.android)):
        if not paths:
            print(f"SKIP {platform} player comparison: no current build supplied")
