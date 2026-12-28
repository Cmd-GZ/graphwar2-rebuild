#!/usr/bin/env python3
"""2.0.60 root teardown with a pending bot. Offline, no native worker.

Use the published client/oracle fixtures. The host thread ID, the root's
peripheral fields and the optional extra owners are synthetic. An explicit
last-owner release models the final decrement and enters real drop_slow.
"""

import argparse
import gc
from itertools import product
from struct import pack as encode

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP, UC_X86_REG_RSI, UC_X86_REG_RDI
from bot_exit_receiver import Run, pack, TOKEN
from client_frame_android import VM, DROP
from crossarch_emu import MAGIC, a64c
from media_drop_sites import ROOT_G, RC

ARM_ROOTS = (0x395550, 0x3AF898, 0x4D7F34)


class Android(VM):
    def _do_import(self, name):
        if name == "pthread_join":
            assert self.x(0) == TOKEN and self.x(1) == 0
            assert self.uc.reg_read(a64c.UC_ARM64_REG_X30) == 0x80D300
            self.actions.append("join")
            return 0
        return super()._do_import(name)


def setup_root(m, r, backend, retained):
    # Root fields from media_drop_sites, no active video. Other root
    # dependencies and the backend's two Rc fields each have another owner.
    m.wr(r, bytes(0x1708))
    ancillary = []
    for off, _, _ in RC:
        if off == 0x1668:
            continue
        p = m.alloc(48)
        m.wr(p, pack(2, 1, 0))
        m.wr(r + off, pack(p))
        ancillary.append(p)
    for off, val in (
        (0x90, 3),
        (0xA0, 3),
        (0xB0, 1 << 63),
        (0xC8, 1 << 63),
        (0x1668, backend),
    ):
        m.wr(r + off, pack(val))
    fields = []
    for off in (0x1E8, 0x1F0):
        p = m.alloc(24)
        m.wr(p, pack(2, 1, 0))
        m.wr(backend + off, pack(p))
        fields.append(p)
    # Empty LAN, no replay or server. Keep one weak reference so we can
    # inspect the backend Rc header without relying on deallocated storage.
    m.wr(backend + 0x128, pack((1 << 63) + 1))
    m.wr(backend, pack(1 + retained, 2, 0))
    assert m.rq(backend + 24) == 2 and m.rq(backend + 0x78) == 4
    clone = m.alloc(8)
    m.wr(clone, pack(backend))
    return ancillary, fields, clone


def check_edge(m, arm, root, target):
    if arm:
        sites = dict(zip(ARM_ROOTS, (0x395618, 0x3AF960, 0x4D7FFC), strict=True))
        pc = sites[root]
        expected = encode("<I", 0x94000000 | (((target - pc) // 4) & 0x3FFFFFF))
    else:
        sites = dict(zip(ROOT_G, (0x3BA65C, 0x41A12B, 0x4DB54B), strict=True))
        pc = sites[root]
        assert m.rq(0x9BA7A0) == target
        expected = encode("<BBi", 0xFF, 0x15, 0x9BA7A0 - pc - 6)
    assert m.rd(pc, len(expected)) == expected
    return pc


def exercise(arm, root, stop, retained, held):
    if arm:
        m = Android()
        m.worker()
        b, r, rc = m.b, m.root, m.rc

        def call(pc, arg):
            m.go(pc, arg)
            assert m.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC

        def events():
            return m.actions

        alive = m.alive
        dead_client = ["disconnect", "transport", "dropClient", "dropRegistry"]
        dead_manager = ["dropManager", *DROP]
        stop_fn, backend_drop, any_drop = 0x406BA4, 0x41ACAC, 0x41C930
        assert m.imports[m.rq(0x8AFE40)] == "pthread_join"
        m.reset()
        call(0x80D2E8, TOKEN)
        assert events() == ["join"]
        if held:
            assert m.go(0x4A0E14, m.r + 24) == m.b and m.rq(b) == 2
            clone = m.alloc(16)
            m.wr(clone, pack(b, m.vt))
        m.reset()
        explicit = ["stop", *dead_client]
        clear = "clearClient"
    else:
        t = Run(None, 0, 0, "held" if held else "sole")
        m, b, r, rc = t.m, t.b, t.root, t.rc
        if held:
            clone = t.clone
        call = t.call
        alive = t.channel_state

        def events():
            return [e for e, _ in t.events]

        dead_client = [
            "disconnect",
            "connection",
            "drop",
            "registry=0",
            f"strong={int(held)}",
        ]
        dead_manager = ["manager", "bot", "detach", "handle", "rx=0"]
        stop_fn, backend_drop, any_drop = 0x5147F0, 0x525F60, t.slow
        assert m.rq(0x9BAC98) == 0x3C2530 and any_drop == 0x526CF0

        def substitute(u):
            assert (u.reg_read(UC_X86_REG_RDI), u.reg_read(UC_X86_REG_RSI)) == (
                TOKEN,
                0,
            )
            t.event("join")
            return 0

        targets = {p for p, n in m.imports.items() if n.split("@")[0] == "pthread_join"}
        assert targets == {m.rq(0x9BE1E0), m.rq(0x9BFC48)} and len(targets) == 2
        for target in targets:
            del m.imports[target]
            t.hook(target, substitute)
        for pc in (0x8F6B80, 0x94EE50):
            call(pc, TOKEN, 0)
        assert events() == ["join", "join"]
        t.events.clear()
        explicit = ["backend", *dead_client]
        clear = "client=0"

    assert m.rq(b) == 1 + held
    ancillary, fields, external = setup_root(m, r, rc, retained)
    edge = check_edge(m, arm, root, backend_drop)
    from_root = None

    def release(uc, pc, *_):
        assert m.rq(rc) == 0
        if arm:
            ptr, ret = m.x(0), uc.reg_read(a64c.UC_ARM64_REG_X30)
            m.actions.append("release")
        else:
            ptr, ret = uc.reg_read(UC_X86_REG_RDI), m.rq(uc.reg_read(UC_X86_REG_RSP))
            t.event("release")
        assert ptr == (external if retained else r + 0x1668)
        nonlocal from_root
        if not retained:
            from_root = ret - (4 if arm else 6)
            assert from_root == edge

    m.uc.hook_add(UC_HOOK_CODE, release, begin=backend_drop, end=backend_drop)
    m.uc.ctl_flush_tb()

    expected = []
    tail = [] if held else dead_manager
    if stop:
        call(stop_fn, rc + 24)
        expected += explicit + tail + [clear]
        assert events() == expected, events()
        alive(held)

    call(root, r)
    assert (from_root is None) == retained
    assert all(m.rq(p) == 1 for p in ancillary)
    if retained:
        assert m.rq(rc) == 1 and m.rq(rc + 8) == 2 and all(m.rq(p) == 2 for p in fields)
        assert events() == expected, events()
        alive(not stop or held)
        m.wr(rc, pack(0))
        call(backend_drop, external)
    expected += ["release"]
    if not stop:
        expected += dead_client + tail
    assert events() == expected, events()
    assert m.rq(rc) == 0 and m.rq(rc + 8) == 1 and all(m.rq(p) == 1 for p in fields)
    alive(held)
    if held:
        assert m.rq(b) == 1 and m.rq(b + 16) == 0
        m.wr(b, pack(0))
        call(any_drop, clone)
        expected += dead_manager
        assert events() == expected, events()
        alive(False)
    print(
        "Android" if arm else "Linux",
        hex(root),
        int(stop),
        int(retained),
        int(held),
        "external" if retained else hex(from_root),
        *events(),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    for arm, roots in ((False, ROOT_G), (True, ARM_ROOTS)):
        assert len(set(roots)) == len(roots) == 3
        count = 0
        for args in product(roots, (False, True), (False, True), (False, True)):
            exercise(arm, *args)
            count += 1
            gc.collect()
        assert count == 24
        print("Android" if arm else "Linux", count, "cases")


if __name__ == "__main__":
    main()
