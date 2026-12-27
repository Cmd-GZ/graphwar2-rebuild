"""Exercise the Linux outer RefCounted checks before engine reference calls.

Run the compiled RawGd::check_rtti. Supply a class name, observe the call to
ensure_object_alive and check its arguments against the next engine boundary.
The liveness test and the body of init_ref/unreference are not executed.
"""

import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from linux_oracle import _require as check
from player_machine import DI, SI, DX


def cow_tag(m, pc):
    # The release compilers use different tags for a borrowed class name.
    # Use the producer, as in grid_rows_pair, rather than assuming a tag.
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    ops = [(op, arg) for _, _, op, arg in md.disasm_lite(m.rd(pc, 0xA0), pc)]
    check(("mov", "r14, rdi") in ops, "class name receiver")
    (store,) = [
        arg for op, arg in ops if op == "mov" and arg.startswith("qword ptr [r14], ")
    ]
    if store == "qword ptr [r14], rbx":
        check(("movabs", "rbx, 0x8000000000000000") in ops, "borrowed class name")
        return 1 << 63
    check(store == "qword ptr [r14], 0xffffffffffffffff", "unknown class name tag")
    return (1 << 64) - 1


class RefChecks:
    def __init__(self, m, hook, player):
        self.m = m
        self.stage = None
        self.pending = None
        self.count = 0
        self.enabled = True
        if player is None:
            class_id, cow, alive = 0x8901A0, 0x8BC210, 0x8A3BF0
        else:
            data = player.read_bytes()
            self.enabled = b"/godot-core/src/obj/gd.rs" in data
            check(
                self.enabled != (b"/godot-core-0.5.5/src/obj/gd.rs" in data),
                "unknown gdext",
            )
            sites = {
                pc for pc, n in m.symbols if n.endswith("::RefCounted>>::check_rtti")
            }
            check(bool(sites) == self.enabled, "RefCounted RTTI symbols")
            if not self.enabled:
                return
            class_id = m.pick(
                "::RefCounted as godot_core::obj::traits::GodotClass>::class_id"
            )
            cow = m.pick("::ClassId>::to_cow_str")
            alive = m.pick("::class_runtime::ensure_object_alive")
        p = m.alloc(10)
        m.wr(p, b"RefCounted")
        self.name = struct.pack("<QQQ", cow_tag(m, cow), p, 10)
        hook(class_id, self.class_id)
        hook(cow, self.class_name)
        hook(alive, self.alive)

    def class_id(self, _):
        self.finish()
        self.stage = "id"
        return 42

    def class_name(self, u):
        check(self.stage == "id", "missing RefCounted class id")
        self.stage = "name"
        check(self.m.rd(u.reg_read(SI), 2) == b"\x2a\x00", "RefCounted class id")
        self.m.wr(u.reg_read(DI), self.name)

    def alive(self, u):
        m = self.m
        ctx = u.reg_read(DX)
        check(m.rd(ctx, 24) == self.name, "RefCounted name")
        check(
            m.rq(ctx + 32) == 10 and m.rd(m.rq(ctx + 24), 10) == b"upcast_ref",
            "RefCounted context",
        )
        check(self.stage == "name", "missing RefCounted name")
        self.stage = "alive"
        self.pending = (u.reg_read(SI), u.reg_read(DI))

    def consume(self, u):
        p = u.reg_read(DI)
        if self.enabled:
            check(
                self.pending == (self.m.rq(p), self.m.rq(p + 8)),
                "RefCounted pointer or ID",
            )
            self.stage = None
            self.count += 1
            self.pending = None

    def finish(self):
        check(self.stage is None and self.pending is None, "unpaired RefCounted check")
