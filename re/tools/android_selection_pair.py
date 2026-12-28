"""Run ARM64 appearance callbacks until the config borrow is returned.

The save and allocator calls are stubbed. The guest executes the callbacks,
setters and copies with imports serviced by A64. Columns per row are:
part, argument, callback, handler, borrow, allocate, memcpy, call setter,
setter, call save, release. Addresses of the calls are for nonempty inputs.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import struct

from gdext_symbols import profile_buttons, profile_saves, profile_setters
from android_grid import ORIGINAL, REF, symbols
from crossarch_emu import A64, STACK, STACK_SZ
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR as LR, UC_ARM64_REG_PC as PC, UC_ARM64_REG_X0 as X0

MASK = (1 << 64) - 1
KINDS = ("skin", "face", "hat")
VALUES = ("pink", "cat_eyes", "crown")


class Released(Exception):
    pass


def check(path=None, borrowed=False):
    original = path is None
    vm = A64(str(REF if original else path))
    digest = sha256(vm.data).hexdigest()
    assert (digest == ORIGINAL) == original, "check reference and player input roles"
    print(digest, "reference" if original else path.name)
    syms = symbols(vm)

    def find(token, suffix=""):
        (entry,) = {a for a, _, name in syms if token in name and name.endswith(suffix)}
        return entry

    memcpy = {pc for pc, name in vm.imports.items() if name == "memcpy"}
    assert memcpy
    alloc = find("__rustc::__rust_alloc", "::__rust_alloc")
    free = find("__rustc::__rust_dealloc", "::__rust_dealloc")
    if original:
        config = "::GraphwarPlayerConfig::"
        save = find(config + "save", "::save")
        setters = [find(config + "set_" + k) for k in KINDS]
        buttons = {k: find("::GraphwarPlayerScreenControl::" + k + "_button_pressed") for k in KINDS}
    else:
        names = [(pc, n) for pc, _, n in syms]
        save, _, _ = profile_saves(names)
        actions, signature = profile_setters(names)
        setters = [actions[k] for k in KINDS]
        buttons = profile_buttons(names, signature)
    ctrl, rc = vm.alloc(32), vm.alloc(24 + 176)
    cfg = rc + 24
    vm.wr(ctrl, struct.pack("<4Q", rc, 0, 6, 1006))

    def string(p):
        n, addr, length = struct.unpack("<3Q", vm.rd(p, 24))
        assert n == length and (live[addr] == n if n else addr == 1)
        return (addr, vm.rd(addr, n) if n else b"")

    def init(p, raw):
        q = vm.alloc(len(raw))
        live[q] = len(raw)
        vm.wr(q, raw)
        vm.wr(p, struct.pack("<3Q", len(raw), q, len(raw)))
        return q

    def borrow(u, _access, addr, size, value, _):
        assert addr == rc + 16 and size == 8
        if not trace:
            assert value & MASK == MASK and vm.rq(addr) == 0
            borrow_at.add(u.reg_read(PC))
            trace.append("borrow")
        else:
            assert value == 0 and vm.rq(addr) == MASK
            release_at.add(u.reg_read(PC))
            trace.append("release")

    def hook(u, pc, *_):
        if trace and trace[-1] == "release":
            assert vm.rq(rc + 16) == 0
            raise Released
        if pc not in (alloc, free, save, *setters) and pc not in memcpy:
            return
        assert vm.rq(rc + 16) == MASK and vm.rd(cfg + 168, 4) == b"\r\0\0\0"
        x, y, z = (u.reg_read(X0 + i) for i in range(3))
        ret = u.reg_read(LR)
        if pc in memcpy:
            assert (x, y, z) == (fresh[-1], src if len(fresh) == 1 else fresh[0], len(data))
            if len(fresh) == 1:
                copy_at.add(ret - 4)
            trace.append("copy")
            return
        if pc in setters:
            assert pc == setters[i] and x == cfg
            setter_at.add(ret - 4)
            if borrowed:
                assert (y, z) == (src, len(data)) and not fresh, "expected borrowed slice"
            else:
                assert STACK <= y < STACK + STACK_SZ, "expected stack String"
                assert string(y) == (fresh[0] if data else 1, data)
            trace.append("setter")
            return
        if pc == alloc:
            assert (x, y) == (len(data), 1) and x
            if not fresh:
                alloc_at.add(ret - 4)
            q = vm.alloc(x)
            fresh.append(q)
            live[q] = x
            u.reg_write(X0, q)
            trace.append("allocate")
        elif pc == free:
            assert (live.pop(x), 1) == (y, z)
            trace.append({before: "drop saved", showing: "drop active"}[x])
        else:
            assert x == cfg and unlocked
            assert string(saved) == (fresh[1] if data else 1, data)
            assert string(active) == (showing, b"old-current")
            save_at.add(ret - 4)
            trace.append("save")
        u.reg_write(PC, ret)

    vm.uc.hook_add(UC_HOOK_MEM_WRITE, borrow, begin=rc + 16, end=rc + 23)
    vm.uc.hook_add(UC_HOOK_CODE, hook)
    count = 0
    for i, kind in enumerate(KINDS):
        pressed = buttons[kind]
        saved, active = cfg + 24 * (1 + i), cfg + 24 * (4 + i)
        borrow_at, alloc_at, copy_at, setter_at, save_at, release_at = (set() for _ in range(6))
        for value in (VALUES[i], "", "蓝🙂"):
            data = value.encode()
            src = vm.alloc(len(data) + 1)
            vm.wr(src, data + b"\0")
            for unlocked in (False, True):
                trace, live, fresh = [], {}, []
                vm.wr(rc, struct.pack("<3Q", 1, 1, 0) + bytes(176))
                vm.wr(cfg + 168, struct.pack("<IBB", 13, unlocked, 0))
                before = init(saved, b"old-saved")
                showing = init(active, b"old-current")
                try:
                    vm.call(pressed, (ctrl, src, len(data)), max_steps=5000)
                except Released:
                    pass
                else:
                    raise AssertionError("no config release")
                a = ["allocate", "copy"] if data else []
                want = ["borrow"] + (["setter"] + a if borrowed else a + ["setter"])
                if unlocked:
                    want += a + ["drop saved", "save"]
                assert trace == want + ["drop active", "release"], trace
                assert vm.rd(src, len(data) + 1) == data + b"\0"
                assert vm.rd(cfg + 168, 4) == b"\x0e\0\0\0"
                assert string(active) == (fresh[0] if data else 1, data)
                assert string(saved) == (
                    (fresh[1] if data else 1, data) if unlocked else (before, b"old-saved")
                )
                assert set(live) == {string(p)[0] for p in (active, saved) if vm.rq(p)}
                count += 1
        (body,) = {
            a
            for a, n, name in syms
            if a <= min(setter_at) < a + n
            and (a == pressed or f"::{kind}_button_pressed::<" in name)
        }

        def site(group, function):
            (pc,) = group
            assert any(a == function and a <= pc < a + n for a, n, _ in syms)
            return pc

        owner = setters[i] if borrowed else body
        sites = [
            pressed,
            body,
            site(borrow_at, body),
            site(alloc_at, owner),
            site(copy_at, owner),
            site(setter_at, body),
            setters[i],
            site(save_at, setters[i]),
            site(release_at, body),
        ]
        print(kind, "borrowed" if borrowed else "owned", *(hex(pc) for pc in sites))
    assert count == 18
    print("18 cases, 9 saves, 9 previews")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for flag in ("player", "previous"):
        parser.add_argument("--" + flag, action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    check()
    for path in args.previous:
        check(path, True)
    for path in args.player:
        check(path)
    if not args.player:
        print("SKIP updated player: no library specified")
