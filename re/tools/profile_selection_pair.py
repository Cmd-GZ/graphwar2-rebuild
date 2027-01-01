#!/usr/bin/env python3
"""Check the three appearance callbacks up to the return of the config borrow."""

import argparse
from pathlib import Path
import struct

from gdext_symbols import profile_buttons, profile_saves, profile_setters
from linux_oracle import REF_DIR, _require as check
from player_grid_methods import matches
from player_machine import Machine, DI, SI, DX, player_elf_machines
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

KINDS = ("skin", "face", "hat")
VALUES = ("pink", "cat_eyes", "crown")
MASK = (1 << 64) - 1


class ReturnedBorrow(Exception):
    pass


def weak_calls(m, pressed, player):
    """Stop at the real handler to observe the controller borrow, even after inlining."""
    if player:
        closures = []
        for kind in KINDS:
            (pc,) = [pc for pc, name in m.symbols
                     if matches(name, f"load_{kind}s", closure=True)]
            closures.append(pc)
        check(len(set(closures)) == len(KINDS), ("merged appearance callbacks", closures))
    else:
        closures = (0x4F7770, 0x4F57A0, 0x4F8C10)
    # The controller contains its own Weak. No nested field is read by the stub.
    weak, block = m.alloc(8), m.alloc(56)
    calls = []

    def hit(u, pc):
        args = (u.reg_read(DI), u.reg_read(SI), u.reg_read(DX))
        check(args == (block + 24, ptr, len(text)), ("button arguments", args))
        check(m.rd(block, 24) == struct.pack("<3Q", strong + 1, count + 1, MASK),
              "controller not exclusively borrowed")
        calls.append(pc)

    for pc in pressed:
        check(pc not in m.hooks, "already hooked")
        m.hooks[pc] = lambda u, pc=pc: hit(u, pc)
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
        # The first pass ran this handler before the stub was installed.
        m.uc.ctl_remove_cache(pc, pc + 1)
    for closure, handler in zip(closures, pressed, strict=True):
        for text in (b"", "蓝🙂".encode()):
            ptr = m.alloc(len(text) + 1)
            m.wr(ptr, text + b"\0")
            for strong in (0, 1, 2):
                calls.clear()
                count = 3 if strong else 1
                state = struct.pack("<3Q", strong, count, 0)
                m.wr(weak, struct.pack("<Q", block))
                m.wr(block, state)
                m.wr(block + 32, struct.pack("<Q", block))
                m.invoke(closure, weak, ptr, len(text))
                check(calls == ([handler] if strong else []), ("wrong handler", calls))
                check(m.rd(block, 24) == state and m.rq(weak) == block, "weak cleanup")
    print("18 weak callbacks: 12 dispatches, 6 expired")


def exercise(path=None, borrowed=False):
    m = Machine(
        path or REF_DIR / "game/libgraphwarrust.so", reference=not path
    )
    if path:
        selection, signature = profile_setters(m.symbols)
        check((signature == "slice") == borrowed, ("selection argument", signature, borrowed))
        entries = profile_buttons(m.symbols, signature)
        pressed = [entries[kind] for kind in KINDS]
        setters = [selection[kind] for kind in KINDS]
        save, _, _ = profile_saves(m.symbols)
    else:
        pressed = (0x4F7940, 0x4F7870, 0x4F77A0)
        setters = (0x417E20, 0x417D50, 0x417C70)
        save = 0x417560
    ctrl, rc = m.alloc(32), m.alloc(24 + 176)
    cfg = rc + 24
    m.wr(ctrl, struct.pack("<4Q", rc, 0, 6, 1006))

    def header(where):
        return struct.unpack("<QQQ", m.rd(where, 24))

    def text(where):
        cap, p, n = header(where)
        check(cap == n and (m.blocks[p] == (n, 1) if n else p == 1), (where, cap, p, n))
        return m.rd(p, n) if n else b""

    def put(where, data):
        size = len(data)
        p = m.new(size, 1)
        m.wr(p, data)
        m.wr(where, struct.pack("<QQQ", size, p, size))
        return p

    def on_borrow(u, access, addr, size, val, _):
        check(addr == rc + 16 and size == 8)
        if not events:
            check(val & MASK == MASK and set(m.blocks) == {old_saved, old_active})
            events.append("borrow")
        else:
            check(val == 0 and m.rq(addr) == MASK)
            events.append("release")
            raise ReturnedBorrow

    def on_set(u, addr, *_):
        check(addr == setters[idx] and u.reg_read(DI) == cfg and m.rq(rc + 16) == MASK)
        check(m.u32(cfg + 168) == 13)
        if borrowed:
            check((u.reg_read(SI), u.reg_read(DX)) == (src, len(data)))
            check(set(m.blocks) == {old_saved, old_active})
        else:
            arg = u.reg_read(SI)
            check(text(arg) == data)
            send.append(header(arg))
            check(send[0][1] != src and send[0][1] not in (old_saved, old_active))
            live = {old_saved, old_active}
            if data:
                live.add(send[0][1])
            check(set(m.blocks) == live)
        events.append("setter")

    def on_save(u):
        check(unlocked and u.reg_read(DI) == cfg and m.rq(rc + 16) == MASK)
        check(m.u32(cfg + 168) == 13 and text(saved) == data)
        check(header(active)[1] == old_active and text(active) == b"old-current")
        if send and data:
            check(header(saved)[1] != send[0][1])
        events.append("save")

    m.uc.hook_add(UC_HOOK_MEM_WRITE, on_borrow, begin=rc + 16, end=rc + 23)
    for setter in setters:
        m.uc.hook_add(UC_HOOK_CODE, on_set, begin=setter, end=setter)
    m.hooks[save] = on_save
    m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=save, end=save)
    n = 0
    for idx, kind in enumerate(KINDS):
        for value in (VALUES[idx], "", "蓝🙂"):
            data = value.encode()
            src = m.alloc(len(data) + 1)
            m.wr(src, data + b"\0")
            for unlocked in (False, True):
                m.wr(rc, struct.pack("<3Q", 1, 1, 0) + bytes(176))
                m.wr(cfg + 168, struct.pack("<IBB", 13, unlocked, 0))
                saved, active = cfg + 24 * (1 + idx), cfg + 24 * (4 + idx)
                old_saved = put(saved, b"old-saved")
                old_active = put(active, b"old-current")
                events, send = [], []
                try:
                    m.invoke(pressed[idx], ctrl, src, len(data))
                except ReturnedBorrow:
                    pass
                else:
                    raise AssertionError(
                        "callback never returned the exclusive config borrow"
                    )
                check(
                    events
                    == ["borrow", "setter"]
                    + (["save"] if unlocked else [])
                    + ["release"],
                    events,
                )
                check(
                    text(active) == data
                    and text(saved) == (data if unlocked else b"old-saved")
                )
                check(m.u32(cfg + 168) == 14)
                if not borrowed:
                    check(header(active) == send[0])
                check(m.rd(src, len(data) + 1) == data + b"\0")
                check(
                    m.frees == ([old_saved] if unlocked else []) + [old_active], m.frees
                )
                check(
                    set(m.blocks)
                    == {header(p)[1] for p in [saved, active] if header(p)[0]}
                )
                m.blocks.clear()
                m.frees.clear()
                n += 1
        print(
            kind,
            hex(pressed[idx]),
            hex(setters[idx]),
            "borrowed" if borrowed else "owned",
        )
    check(n == 18)
    print(n, "callbacks, 9 saves, 9 previews")
    weak_calls(m, pressed, path is not None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for flag in ("player", "previous"):
        parser.add_argument("--" + flag, action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    images = player_elf_machines(args.previous, args.player)
    check(all(cpu == 62 for cpu in images.values()), "expected Linux x86-64")
    exercise()
    for path in args.previous:
        exercise(path, True)
    for path in args.player:
        exercise(path)
    if not args.player:
        print("SKIP updated player: no library specified")
