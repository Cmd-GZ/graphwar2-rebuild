#!/usr/bin/env python3
"""Run Linux GraphwarButton::ready, including the three connect wrappers and normal drops.

Use synthetic handle IDs, callables, names, guards and parent/label services.
No engine, user callback or purchase service is run.
"""

import argparse
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE

from gdext_layout import linux_player_layout
from player_machine import Machine, CX, DI, DX, SI, R8
from ready_copies import REF, eq, pack, target

NAMES = (b"pressed", b"button_up", b"button_down")
BUTTON = 123, 456
PARENT = 234, 567
RECT = 345, 678
CS = Cs(CS_ARCH_X86, CS_MODE_64)


def calls(m, start):
    for ins in CS.disasm_lite(m.rd(start, 0x540), start):
        if ins[2] == "call":
            yield ins[0], target(m, ins)
        if ins[2] == "ret":
            return
    raise ValueError("unterminated body")


class Ready(Machine):
    def __init__(self, path=None, previous=False, mutation=None):
        super().__init__(path or REF, reference=not path)
        self.previous = previous
        if path:
            layout = linux_player_layout(self, path)
            self.table, live = layout.binding, layout.live
            self.ready = self.pick("::IButton>::ready")
        else:
            self.table, live, self.ready = 0x9C18F0, 0x14F0, 0x4E3F20
            eq((self.rq(0x9BAC98), self.rq(0x9BA6B0)), (0x3C2530, self.table))
            eq(self.rq(0x9BA730), 0x88F440)
        self.wr(self.table + live, b"\1")
        if mutation:
            pc, old, new = mutation
            eq(self.rd(pc, len(old)), old)
            eq(len(old), len(new))
            self.wr(pc, new)
        seq = list(calls(self, self.ready))
        used = {a for _, a in seq}
        if path:
            legacy = any(
                pc in used
                and (
                    n.endswith("::WithBaseField>::to_gd")
                    or ("cast::<" in n and n.endswith("::GraphwarButton>"))
                )
                for pc, n in self.symbols
            )
            eq(("user-class path", legacy), ("user-class path", previous))
        if previous:
            # to_gd may be inlined or out of line.
            for pc, n in self.symbols:
                if pc in used and n.endswith("::WithBaseField>::to_gd"):
                    used.update(a for _, a in calls(self, pc))

        def site(original, suffix, key=""):
            if not path:
                return original
            (pc,) = {a for a, n in self.symbols if a in used and n.endswith(suffix) and key in n}
            return pc

        connect = site(0x3A0FB0, "::Object>::connect::<&str>")
        used.update(a for _, a in calls(self, connect))
        where = [hex(pc) for pc, a in seq if a == connect]
        eq(len(where), 3)
        raw = site(0x88F440, "::Object>::raw_connect_full")
        print(f"ready={self.ready:#x} connects={where} wrapper={connect:#x} raw={raw:#x}")
        self.hook(site(0x89B170, "::InitTracker>::assert_constructed"), self.init)
        self.hook(site(0x8CF3E0, "::BindingStorage>::ensure_main_thread"), lambda _: None)
        self.slot(0x460, self.ident)
        self.hook(site(0x4362F0, ", &str>", "::Callable>::from_object_method::<"), self.ctor)
        self.hook(site(0x4DD630, "::WithBaseField>::base_mut"), self.base_mut)
        self.hook(site(0x407630, "::Button>>::check_rtti"), self.rtti)
        self.hook(site(0x8B3390, "::StringName>>::into_arg", "<&str as "), self.as_name)
        self.hook(raw, self.raw_connect)
        self.hook(site(0x8B42C0, "::track_callable_connection"), self.track)
        self.slot(0x1228, self.release_name)
        self.hook(site(0x47FB90, ("::drop", ">>"), "InaccessibleGuard<"), self.release)
        self.hook(site(0x8AE770, "::Node>::get_parent"), self.parent)
        self.hook(site(0x447D10, "::Node>", "::owned_cast::<"), self.node_cast)
        rect = site(0x3AED10, "::ColorRect>", "::get_node_by_name_rec::<")
        (at,) = [pc for pc, callee in seq if callee == rect]
        # Some builds fold the sole AnimationRect comparison into the callee.
        self.fixed = self.rd(at - 13, 13) == bytes.fromhex("48 8b 74 24 08 48 8b 54 24 10 48 89 e7")
        if self.fixed:
            pattern = (
                bytes.fromhex("75 26 48 8b 07 48 b9")
                + b"Animatio"
                + bytes.fromhex("48 31 c8 48 8b 4f 05 48 ba")
                + b"tionRect"
                + bytes.fromhex("48 31 d1 48 09 c1 74")
            )
            end = min(a for a, _ in self.symbols if a > rect)
            body = self.rd(rect, end - rect)
            lengths = ("48 83 7c 24 20 0d", "48 83 7c 24 28 0d", "48 83 bc 24 80 00 00 00 0d")
            eq(sum(body.count(bytes.fromhex(n) + pattern) for n in lengths), 1)
        self.hook(rect, self.lookup)
        self.slot(0xB10, self.drop)
        if previous:
            self.hook(site(None, "::GraphwarButton>>::check_rtti"), self.user_rtti)
            pc = site(None, "::GraphwarButton>", "cast::<")
            self.owned = any(a == pc and "::owned_cast::<" in n for a, n in self.symbols)
            self.hook(pc, self.user_cast)

    def hook(self, pc, fn):
        eq(pc in self.hooks, False)
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def slot(self, offset, fn):
        pc = self.alloc(16)
        self.wr(pc, b"\xc3")
        self.wr(self.table + offset, pack(pc))
        self.hook(pc, fn)

    def init(self, u):
        eq(u.reg_read(DI), self.obj + 0x70)
        self.events.append("init")

    def ident(self, u):
        eq(u.reg_read(DI), BUTTON[0])
        self.events.append("weak")
        # Distinguish the returned ID from the cached field, including get_parent.
        self.handle = BUTTON[0], 612 + len(self.created)
        return self.handle[1]

    def rtti(self, u):
        op = self.rd(u.reg_read(SI), u.reg_read(DX))
        if op == b"clone":
            eq(u.reg_read(DI), self.obj + 0x78)
            eq(self.rd(u.reg_read(DI), 16), pack(*BUTTON))
            self.events.append("clone")
        else:
            eq(op, b"upcast_ref")
            if self.guard is not None:
                eq(u.reg_read(DI), self.guard + 24)
                eq(self.rd(u.reg_read(DI), 16), pack(*BUTTON))
            else:
                eq(self.rd(u.reg_read(DI), 16), pack(*self.handle))
            self.events.append("upcast")

    def user_cast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), BUTTON)
        self.wr(u.reg_read(DI), (pack(0) if self.owned else b"") + pack(*BUTTON, 0))
        self.events.append("user")

    def user_rtti(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"upcast_ref")
        eq(self.rd(u.reg_read(DI), 24), pack(*BUTTON, 0))
        self.events.append("user_upcast")

    def ctor(self, u):
        i = len(self.created)
        eq(self.rd(u.reg_read(DX), u.reg_read(CX)), NAMES[i])
        eq(self.rd(u.reg_read(SI), 16), pack(*self.handle))
        if self.previous:
            eq(self.rq(u.reg_read(SI) + 16), 0)
        slot = u.reg_read(DI)
        eq(slot in self.created, False)
        self.created.append(slot)
        self.wr(slot, pack(100 + i, 200 + i))
        self.events.append(f"new{i}")

    def base_mut(self, u):
        eq(u.reg_read(SI), self.obj)
        eq(self.guard, None)
        self.guard = u.reg_read(DI)
        self.wr(self.guard, pack(1, 2, 3, *BUTTON))
        self.events.append("borrow")

    def as_name(self, u):
        i = len(self.created) - 1
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), NAMES[i])
        self.wr(u.reg_read(DI), pack(0, 700 + i))
        self.events.append("name")

    def raw_connect(self, u):
        i = len(self.created) - 1
        eq(u.reg_read(DI), self.guard + 24)
        eq(self.rq(u.reg_read(SI)), 1)
        eq(self.rq(self.rq(u.reg_read(SI) + 8)), 700 + i)
        eq(u.reg_read(DX), self.created[i])
        eq(u.reg_read(CX), 0)
        eq(self.rd(u.reg_read(DX), 16), pack(100 + i, 200 + i))
        self.events.append(f"link{i}")
        return self.error

    def track(self, u):
        i = len(self.created) - 1
        eq(u.reg_read(DI), self.guard + 24)
        eq(self.rq(u.reg_read(SI)), 700 + i)
        eq(u.reg_read(DX), self.created[i])
        self.events.append("track")

    def release_name(self, u):
        eq(self.rq(u.reg_read(DI)), 699 + len(self.created))
        self.events.append("release_name")

    def release(self, u):
        eq(u.reg_read(DI), self.guard)
        self.guard = None
        self.events.append("release")

    def parent(self, u):
        eq(self.rd(u.reg_read(SI), 16), pack(*self.handle))
        self.wr(u.reg_read(DI), pack(int(self.found is not None), *PARENT))
        self.events.append("parent")

    def node_cast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), PARENT)
        self.wr(u.reg_read(DI), pack(0, *PARENT))
        self.events.append("node_cast")

    def lookup(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), PARENT)
        if not self.fixed:
            eq(u.reg_read(R8), 13)
            eq(self.rd(u.reg_read(CX), 13), b"AnimationRect")
        self.wr(u.reg_read(DI), pack(int(self.found), *RECT))
        self.events.append("lookup")

    def drop(self, u):
        i = self.created.index(u.reg_read(DI))
        eq(self.rd(u.reg_read(DI), 16), pack(100 + i, 200 + i))
        self.events.append(f"drop{i}")

    def run(self, found=True, error=0):
        self.found, self.error = found, error
        self.events, self.created, self.guard = [], [], None
        self.handle = BUTTON
        self.obj = self.alloc(0x98)
        self.wr(self.obj + 0x78, pack(*BUTTON))
        self.wr(self.obj, pack(1, 333, 444))
        self.invoke(self.ready, self.obj)
        expected = []
        handle = "init clone user" if self.previous else "init weak"
        for i in range(3):
            expected.extend(
                (handle + f" new{i} borrow upcast name link{i} track release_name release").split()
            )
        expected.extend(handle.split())
        expected.extend(["user_upcast" if self.previous else "upcast", "parent"])
        if found is not None:
            expected.extend(["node_cast", "lookup"])
        expected.extend(["drop2", "drop1", "drop0"])
        eq(self.events, expected)
        eq(self.rd(self.obj, 24), pack(1, 333, 444) if found is None else pack(int(found), *RECT))
        eq(self.guard, None)
        return self.events

    def check(self):
        print(" ".join(self.run()))
        self.run(False)
        self.run(None)
        self.run(error=31)


def negative():
    for pc, old, new, reason in (
        (0x44B0E6, "48 89 c2", "48 89 da", "wrong weak ID"),
        (0x4E3F5D, "b9 07", "b9 06", "short method"),
        (0x4E3F97, "ba 07", "ba 06", "short signal"),
        (0x3A107C, "31 c9", "89 d1", "wrong flags"),
        (0x4E3FA7, "e8 e4 bb f9 ff", "90 90 90 90 90", "guard not released"),
        (0x4E4088, "48", "38", "wrong callable"),
        (0x4E4119, "0d", "0c", "short label"),
        (0x4E414E, "48", "38", "wrong drop order"),
    ):
        vm = Ready(mutation=(pc, bytes.fromhex(old), bytes.fromhex(new)))
        try:
            vm.run()
        except ValueError as error:
            got, want = error.args[0]
            if reason == "wrong weak ID":
                eq((got, want), (pack(BUTTON[0], BUTTON[0]), pack(BUTTON[0], 612)))
            elif reason == "short label":
                eq((got, want), (12, 13))
            elif reason.startswith("short"):
                eq((got, want), (b"presse", b"pressed"))
                eq(vm.events[-1], "weak" if reason == "short method" else "upcast")
            elif reason == "wrong flags":
                eq((got, want), (vm.created[0] & 0xFFFFFFFF, 0))
            elif reason == "guard not released":
                eq((got, want), (vm.guard, None))
                eq(vm.guard is not None, True)
            elif reason == "wrong callable":
                eq((got, want), (vm.created[1], vm.created[2]))
            elif reason == "wrong drop order":
                eq(got, want[:-3] + ["drop1", "drop1", "drop0"])
            else:
                raise
            print(f"rejected {pc:#x} {reason}")
        else:
            raise AssertionError(("accepted", reason))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument("--previous", action="append", type=Path, default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    Ready().check()
    for p in args.player:
        Ready(p).check()
    for p in args.previous:
        Ready(p, True).check()
    if args.negative:
        negative()


if __name__ == "__main__":
    main()
