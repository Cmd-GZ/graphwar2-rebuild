#!/usr/bin/env python3
"""Read all six EntityDrawer ready slots and run their cold, repeated and cached callbacks."""

import argparse
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from gdext_layout import player_layout
from linux_oracle import REF_DIR
from player_machine import Machine, DI, SI, DX, IP
from ready_copies import eq, pack, target


EVENTS = (
    (b"pos_info_event", 26),
    (b"life_info_event", 27),
    (b"entity_removed_event", 14),
    (b"skin_graphics_info_event", 51),
    (b"face_graphics_info_event", 53),
    (b"hat_graphics_info_event", 55),
)
CLASS = "::entity_drawer::EntityDrawer"
READY = CLASS + " as godot_core::gen::classes::control::re_export::IControl>::ready"


def slots(m, path):
    """Check each subscription's name, layout, consuming shim and reusable callback."""
    ready = m.pick(READY) if path else 0x4B4130
    sub = m.pick("::GraphwarBackend>::subscribe_to_event") if path else 0x514B40
    body = m.pick(READY + "::{closure#0}") if path else 0x4B4990
    if path:
        (once,) = {
            p
            for p, n in m.symbols
            if READY + "::{closure#0}" in n and n.endswith("::call_once::{shim:vtable#0}")
        }
    else:
        once = 0x4D8B00
    print(f"ready={ready:#x} body={body:#x} once={once:#x}")
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    code = list(cs.disasm_lite(m.rd(ready, 0x900), ready))
    found = []
    for j, ins in enumerate(code):
        if target(m, ins) != sub:
            continue
        seq = code[j - 7 : j]

        def lea(reg):
            ((pc, size),) = [
                (p, n) for p, n, op, a in seq if op == "lea" and a.startswith(f"{reg}, [rip ")
            ]
            return pc + size + int.from_bytes(m.rd(pc + size - 4, 4), "little", signed=True)

        (size,) = [int(a[5:], 0) for _, _, op, a in seq if op == "mov" and a.startswith("edx, ")]
        name, table = m.rd(lea("rsi"), size), lea("r8")
        eq(m.rd(table + 8, 32), pack(24, 8, once, body))
        found.append((name, table))
    eq([n for n, _ in found], [n for n, _ in EVENTS])
    return [vt for _, vt in found]


def probe(path=None, previous=False, mutation=None):
    m = Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=not path)
    if mutation:
        pc, old, new = mutation
        eq(m.rd(pc, len(old)), old)
        eq(len(old), len(new))
        m.wr(pc, new)
    tables = slots(m, path)
    if path:
        layout = player_layout(path, arch="x86_64")
        api = m.pick("::BindingStorage>::storage::BINDING")
        eq((api, m.rq(layout.got)), (layout.binding, layout.binding))
        live = layout.live
        rtti = m.pick(CLASS + ">>::check_rtti")
        thread = m.pick("::BindingStorage>::ensure_main_thread")
    else:
        api, live, rtti, thread = m.rq(0x9BA6B0), 0x14F0, 0x407030, m.rq(0x9BA6A8)
    scene, state, storage, site, event = [m.alloc(n) for n in (0x110, 48, 16, 16, 72)]
    idle = pack(0, scene, 0, 0, 0, 0)
    m.wr(state, idle)
    m.wr(storage, pack(state))
    m.wr(api + live, b"\1")
    m.wr(api + 0x1260, pack(0x713))
    m.wr(api + 0x428, pack(site))
    tags = []
    stores = set()
    cache_addr = None

    def check(u):
        nonlocal cache_addr
        label = m.rd(u.reg_read(SI), u.reg_read(DX))
        obj = u.reg_read(DI)
        eq(m.rd(obj, 24), m.rd(env, 24))
        if label == b"clone" or previous:
            eq(obj, env)
        else:
            eq(m.STACK_BASE <= obj < m.STACK_BASE + m.STACK_SIZE, True)
        if label == b"bind_mut":
            cache_addr = obj + 16
        tags.append(label)

    def get(u):
        eq((u.reg_read(DI), u.reg_read(SI)), (0xC001, 0x713))
        tags.append(b"storage")
        return storage

    def write(u, access, p, n, x, _):
        if p == cache_addr:
            eq((n, x), (8, storage))
            tags.append(b"capture" if p == env + 16 else b"local")
            stores.add(u.reg_read(IP))

    for pc, hook in ((rtti, check), (thread, lambda _: 0), (site, get)):
        m.hooks[pc] = hook
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write)
    count = 0
    for table, (_, tag) in zip(tables, EVENTS, strict=True):
        m.wr(event, pack((1 << 63) + tag) + bytes(64))
        for off in (32, 24):
            for warm in (False, True):
                env = m.alloc(24)
                m.wr(env, pack(0xC001, 0xC002, storage if warm else 0))
                for _ in range(2 if off == 32 else 1):
                    tags.clear()
                    cache_addr = None
                    m.wr(scene, bytes(0x110))
                    need = not m.rq(env + 16)
                    m.invoke(m.rq(table + off), env, event)
                    want = [b"bind_mut"] if previous else [b"clone", b"bind_mut"]
                    if need:
                        want += [b"storage", b"capture" if previous else b"local"]
                    eq(tags, want)
                    eq(m.rd(state, 48), idle)
                    eq(m.rd(scene, 0x110), bytes(0x108) + pack(1))
                    eq(m.rd(env, 24), pack(0xC001, 0xC002, storage if previous or warm else 0))
                    count += 1
    eq(count, 36)
    eq(len(stores), 1)
    print(
        "callbacks",
        count,
        "captured cache" if previous else "local cache",
        sorted(map(hex, stores)),
    )


def negatives():
    for pc, old in (
        (0x4B49BC, "e8 6f 26 f5 ff"),
        (0x4D8B24, "e8 07 e5 f2 ff"),
        (0x409ABF, "49 89 46 10"),
        (0x4B4A19, "01"),
    ):
        src = bytes.fromhex(old)
        try:
            probe(mutation=(pc, src, b"\0" if pc == 0x4B4A19 else b"\x90" * len(src)))
        except ValueError as exc:
            actual, expected = exc.args[0]
            if pc == 0x4B4A19:
                eq((actual, expected), (bytes(0x110), bytes(0x108) + pack(1)))
            else:
                eq(expected, [b"clone", b"bind_mut", b"storage", b"local"])
                eq(actual, expected[:-1] if pc == 0x409ABF else expected[1:])
            print("rejected", hex(pc))
        else:
            raise AssertionError(hex(pc))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player", action="append", default=[], type=Path)
    ap.add_argument("--previous", action="append", default=[], type=Path)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    probe()
    for p in args.player:
        probe(p)
    for p in args.previous:
        probe(p, True)
    if args.negative:
        negatives()
