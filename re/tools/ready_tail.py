#!/usr/bin/env python3
"""Read the four callable handoffs and run the Linux VersionLabel tail in Unicorn.

No engine, account or business callback is executed. Exercise the weak helper
in isolation, then the tail with synthetic Node, Label and opaque Callables.
Check the String argument at the set_text boundary, not rendered text.
"""

import argparse
from pathlib import Path
import re

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE

from gdext_layout import player_layout
from linux_oracle import REPO_ROOT
from player_machine import Machine, DI, SI, DX, SP, IP, R8, CX
from ready_copies import base_return_slot, REF, ORIG, NODE_NODE, target, eq, pack, cast_location

CS = Cs(CS_ARCH_X86, CS_MODE_64)
NODE, LABEL = (211, 1211), (123, 1123)
FROM = "::GString as core::convert::From<&alloc::string::String>>::from"
ARG = "<&alloc::string::String as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg"
SET = "::Label>::set_text::<&"
WEAK = "::Node>>::from_obj_sys_weak"


class Rejected(Exception):
    pass


class Tail(Machine):
    def __init__(self, path=None, old=False, change=None, source=None, immediate=False):
        super().__init__(path or REF, reference=not path)
        self.old = old
        self.deferred = not (old or immediate)
        self.historical = old or immediate
        self.ref = path is None
        self.gd_file, self.gd_line = cast_location(path)
        if change is not None:
            eq(self.ref, True)
            pc, expected, replacement = change
            if self.rd(pc, len(expected)) != expected or len(expected) != len(replacement):
                raise AssertionError(("unexpected mutation preimage", hex(pc)))
            self.wr(pc, replacement)
        if path:
            layout = player_layout(path, arch="x86_64")
            self.bind, live = layout.binding, layout.live
            ready = self.pick(
                "::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready"
            )
            end = min(pc for pc, _ in self.symbols if pc > ready)
        else:
            ready, end = 0x3A2E10, 0x3A54E0
            self.bind, live = 0x9C18F0, 0x14F0
            eq(self.rq(0x9BA6B0), self.bind)
            eq(self.rq(0x9BAC98), 0x3C2530)
        self.wr(self.bind + live, b"\x01")
        code = list(CS.disasm_lite(self.rd(ready, end - ready), ready))
        seq = [target(self, ins) for ins in code]
        i = seq.index(self.pick("::GraphwarAudioControl>::set_muted") if path else ORIG["mute"])
        j = next(k for k in range(i, len(code)) if code[k][2] == "ret")
        calls = [(k, seq[k]) for k in range(i + 1, j) if code[k][2] == "call"]
        self.end = next(
            code[k][0] for k in range(calls[-1][0] + 1, j) if code[k][3].startswith("rsp, [rbp")
        )

        def find(ref, suffix):
            if not path:
                return ref
            entries = {a for a, n in self.symbols if n.endswith(suffix) and a in seq[i:j]}
            if len(entries) != 1:
                raise ValueError(("expected exactly one ready tail target", suffix, sorted(entries)))
            return entries.pop()

        init = find(0x89B170, "::InitTracker>::assert_constructed")
        # On the legacy images the temporary goes through a user-class cast.
        pre = (
            [find(0x44AD70, WEAK)]
            if not old
            else [
                find(None, "::Node>>::check_rtti"),
                find(
                    None,
                    "::Node>>::owned_cast::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
                ),
            ]
        )
        ctor = find(0x4362F0, ("::Node, &str>" if not old else "::GraphwarRootNode, &str>"))
        if path:
            eq(
                any("::Callable>::from_object_method::<" in n for a, n in self.symbols if a == ctor),
                True,
            )
        cb = []
        for k, (_, addr) in enumerate(calls):
            if addr != init:
                continue
            segment = calls[k + 1 : k + 2 + len(pre)]
            eq([addr for _, addr in segment], [*pre, ctor])
            slot = segment[-1][0]
            (dst,) = [
                int(m[1], 0)
                for _, _, op, arg in code[segment[-2][0] + 1 : slot]
                if op == "lea" and (m := re.fullmatch(r"rdi, \[rsp \+ (0x\w+)\]", arg))
            ]
            cb.append(dst)
        self.cb = cb
        eq(len(cb), 4)
        eq(len(set(cb)), 4)
        eq(sum(a == ctor for _, a in calls), 4)
        self.hook(
            self.pick("::BindingStorage>::ensure_main_thread") if path else 0x8CF3E0, lambda u: None
        )
        self.slot(0x460, self.instance)
        if not old:
            self.ids = []
            eq((self.invoke(pre[0], NODE[0]), self.uc.reg_read(DX)), NODE)
            eq(self.ids, [NODE[0]])

        base = find(0x3A0810, "::GraphwarRootNode as godot_core::obj::traits::WithBaseField>::base_mut")
        guard = self.base_guard_drop(ready) if path else 0x47FB90
        c = next(k for k, (_, a) in enumerate(calls) if a == ctor)
        signature = "::connect_flags::<&str>" if self.deferred else "::connect::<&str>"
        connect = find(0x3A0E20, "::Object>" + signature)
        link_sites = [k for k, site in calls if site == connect]
        eq(len(link_sites), 4)
        self.check_connections(connect, link_sites, code)
        # Record the first static connection path without invoking the callback.
        eq(
            [a for _, a in calls[c + 1 : c + 7]],
            [
                base,
                find(0x4068F0, "::Node>>::check_rtti"),
                find(0x8B0890, "::Node>::get_tree"),
                find(0x405A60, "::SceneTree>>::check_rtti"),
                connect,
                guard,
            ],
        )
        b = max(k for k, a in calls if a == base)
        slot = self.guard_slot = base_return_slot(code, b - 2, self.ref)
        eq(all(c + 16 <= slot or slot + 40 <= c for c in self.cb), True)
        self.start = code[b + 1][0]
        self.hook(guard, self.guard)
        self.hook(self.one("core::option::unwrap_failed") if path else 0x925410, self.missing)
        self.hook(self.one("core::result::unwrap_failed") if path else 0x925430, self.bad_cast)
        self.hook(find(0x4068F0, "::Node>>::check_rtti"), self.clone)
        self.hook(find(0x4061A0, "::Label>>::check_rtti"), self.check_label_rtti)
        self.hook(
            find(
                0x3AC770,
                "::get_node_by_name_rec::<godot_core::gen::classes::label::re_export::Label>",
            ),
            self.lookup,
        )
        self.has_cast = not path or any(n.endswith(NODE_NODE) and a in seq[b:j] for a, n in self.symbols)
        if self.has_cast:
            self.hook(find(0x447D10, NODE_NODE), self.cast)
        if not old:
            eq(self.has_cast, True)
        if self.ref:
            self.missing_label = (1402, 132)
        elif self.historical:
            self.missing_label = (2565, 10) if self.has_cast else (2549, 18)
        else:
            lines = source.read_text().splitlines()
            (at,) = [i for i, line in enumerate(lines) if '"VersionLabel"' in line]
            (self.missing_label,) = [
                (i + 1, lines[i].index("unwrap()") + 1)
                for i in range(at, min(at + 5, len(lines)))
                if "unwrap()" in lines[i]
            ]
        setter = find(
            0x3EC130,
            SET
            + ("godot_core::builtin::strings::gstring::GString>" if old else "alloc::string::String>"),
        )
        self.hook(setter, self.set_label)
        if old:
            self.hook(find(None, FROM), self.convert)
            self.slot(0x11E0, self.gdrop)
        else:
            first = next(ins for ins in CS.disasm_lite(self.rd(setter, 64), setter) if ins[2] == "call")
            eq(target(self, first), self.one(ARG) if path else 0x8C04E0)
        self.slot(0xB10, self.drop)
        self.hook(
            self.pick("__rustc::__rust_no_alloc_shim_is_unstable_v2") if path else ORIG["shim"],
            lambda u: None,
        )
        for name in ("alloc", "dealloc"):
            pc = self.one("__rustc::__rust_" + name)
            fn = self.hooks[pc]
            self.hooks[pc] = lambda u, name=name, fn=fn: self.event(name) or fn(u)
        self.sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        print(
            "callable",
            hex(pre[-1]),
            "x4",
            "constructor",
            hex(ctor),
            "slots",
            list(map(hex, cb)),
            "guard",
            hex(self.guard_slot),
            "tail",
            hex(self.start),
            "setter",
            hex(setter),
        )

    def check_connections(self, wrapper, sites, code):
        """Trace four signal arguments into raw_connect_full. No callback is invoked."""

        class Observed(Exception):
            pass

        signals = (
            b"on_request_permissions_result",
            b"purchase_confirmed",
            b"purchase_pending",
            b"purchase_denied",
        )
        raw = 0x88F440 if self.ref else self.pick("::Object>::raw_connect_full")
        calls = [
            (i[0], target(self, i))
            for i in CS.disasm_lite(self.rd(wrapper, 0x110), wrapper)
            if i[2] == "call"
        ]
        (entry,) = [pc for pc, destination in calls if destination == raw]
        conversion = calls[0][1]
        if self.ref:
            eq((conversion, self.rq(0x9BA730), entry), (0x8B3390, raw, 0x3A0EF0))
        else:
            eq(
                conversion,
                self.one(
                    "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::string_name::StringName>>::into_arg"
                ),
            )

        def as_name(u):
            nonlocal seen
            eq(seen, False)
            eq(self.rd(u.reg_read(SI), u.reg_read(DX)), signal)
            self.wr(u.reg_read(DI), pack(0, token))
            seen = True

        def arrived(u):
            eq(seen, True)
            eq(u.reg_read(DI), receiver)
            eq(self.rq(u.reg_read(SI)), 1)
            eq(self.rq(self.rq(u.reg_read(SI) + 8)), token)
            eq(u.reg_read(DX), cb)
            eq(u.reg_read(CX), int(self.deferred))
            raise Observed

        self.hook(conversion, as_name)
        self.hook(raw, arrived)
        for k, (site, signal) in enumerate(zip(sites, signals, strict=True)):
            # Only take a fifth argument if the optimized body reads it.
            passed = self.deferred and not self.ref
            seq = code[site - (5 if passed else 4) : site]
            args = [(op, arg) for _, _, op, arg in seq]
            eq(("mov", f"edx, {len(signal):#x}") in args, True)
            eq(("lea", f"rcx, [rsp + {self.cb[k]:#x}]") in args, True)
            if passed:
                eq(("mov", "r8d, 1") in args, True)
            ((pc, size, _, _),) = [i for i in seq if i[2] == "lea" and i[3].startswith("rsi, [rip ")]
            ptr = pc + size + int.from_bytes(self.rd(pc + size - 4, 4), "little", signed=True)
            eq(self.rd(ptr, len(signal)), signal)
            receiver, cb = self.alloc(16), self.alloc(16)
            seen, token = False, k + 501
            try:
                self.invoke(wrapper, receiver, ptr, len(signal), cb, 1 if passed else 77)
            except Observed:
                continue
            raise ValueError("did not reach raw_connect_full")
        print(
            "connect",
            [hex(code[k][0]) for k in sites],
            hex(wrapper),
            hex(entry),
            hex(raw),
            "flags",
            [int(self.deferred)] * 4,
        )

    def hook(self, pc, fn):
        eq(pc in self.hooks, False)
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def slot(self, offset, fn):
        pc = self.alloc(16)
        self.wr(pc, b"\xc3")
        self.wr(self.bind + offset, pack(pc))
        self.hook(pc, fn)

    def instance(self, u):
        self.ids.append(u.reg_read(DI))
        return NODE[1]

    def event(self, name):
        self.events.append(name)

    def clone(self, u):
        eq(u.reg_read(DI), self.sp + self.guard_slot + 24)
        eq(self.rd(u.reg_read(DI), 16), pack(*NODE))
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"clone")
        self.event("clone")

    def cast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), NODE)
        self.wr(u.reg_read(DI), pack(int(self.fail == "cast"), *NODE))
        self.event("cast")

    def lookup(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), NODE)
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), b"VersionLabel")
        self.wr(u.reg_read(DI), pack(int(self.fail != "lookup"), *LABEL))
        self.event("lookup")

    def guard(self, u):
        eq(u.reg_read(DI), self.sp + self.guard_slot)
        eq(self.rd(u.reg_read(DI) + 24, 16), pack(*NODE))
        self.event("guard")

    def check_label(self, u):
        eq(self.rd(u.reg_read(DI), 16), pack(*LABEL))

    def check_label_rtti(self, u):
        self.check_label(u)
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"upcast_ref")
        self.event("check_label_rtti")

    def text(self, a):
        eq((self.rq(a), self.rq(a + 16)), (8, 6))
        eq(self.rd(self.rq(a + 8), 6), b"2.0.60")

    def convert(self, u):
        self.text(u.reg_read(DI))
        self.event("convert")
        return 777

    def gdrop(self, u):
        eq(self.rq(u.reg_read(DI)), 777)
        self.event("gdrop")

    def set_label(self, u):
        self.check_label(u)
        if self.old:
            eq(self.rq(u.reg_read(SI)), 777)
        else:
            self.text(u.reg_read(SI))
        self.event("set")

    def drop(self, u):
        slot = u.reg_read(DI) - self.sp
        self.event(f"drop{self.cb.index(slot)}")

    def location(self, p):
        return (
            self.rd(self.rq(p), self.rq(p + 8)).decode().split("/")[-1],
            self.u32(p + 16),
            self.u32(p + 20),
        )

    def missing(self, u):
        where = self.location(u.reg_read(DI))
        eq(where[0], "graphwar_root_node.rs")
        eq(where[1:], self.missing_label)
        raise Rejected("lookup", where)

    def bad_cast(self, u):
        where = self.location(u.reg_read(R8))
        eq(where[0], "gd.rs")
        p = u.reg_read(R8)
        eq(self.rd(self.rq(p), self.rq(p + 8)).endswith(self.gd_file.encode()), True)
        eq(where[1:], (self.gd_line, 14))
        eq(self.rd(u.reg_read(DI), u.reg_read(SI)).startswith(b"Upcast failed."), True)
        raise Rejected("cast", where)

    def run_case(self, fail):
        self.events = []
        self.fail = fail
        self.uc.reg_write(SP, self.sp)
        self.wr(self.sp + self.guard_slot + 24, pack(*NODE))
        try:
            self.uc.emu_start(self.start, self.end, count=3000)
        except Rejected as e:
            eq(e.args[0], fail)
            eq(self.events, ["clone"] + ["cast"] * self.has_cast + ["lookup"] * (fail == "lookup"))
            eq(self.blocks, {})
            print("blocked", *e.args)
            return
        eq(fail, None)
        eq(self.uc.reg_read(IP), self.end)
        eq(self.blocks, {})
        want = ("clone cast " if self.has_cast else "clone ") + "lookup guard "
        want += (
            "alloc check_label_rtti convert set gdrop " if self.old else "check_label_rtti alloc set "
        )
        eq(self.events, (want + "dealloc drop3 drop2 drop1 drop0").split())
        print(" ".join(self.events))

    def check(self):
        if self.has_cast:
            self.run_case("cast")
        self.run_case("lookup")
        self.run_case(None)


def negatives():
    for pc, old, new in (
        (0x44ADA6, "48 89 c2", "48 89 da"),  # replace the synthetic instance ID
        (0x3A0EEB, "b9 01 00 00 00", "b9 00 00 00 00"),  # lost deferred delivery
        (0x3A4693, "18", "20"),  # clone from the instance ID, not the Node
        (0x3A4704, "00", "08"),  # release the wrong guard
        (0x3A471E, "e8 7d 1a 06 00", "90 90 90 90 90"),  # lost receiver check
        (0x3A47D1, "36 30", "36 31"),  # wrong version
        (0x3A48B5, "f0", "c8"),  # drop slot 1 twice instead of slot 0
    ):
        try:
            Tail(change=(pc, bytes.fromhex(old), bytes.fromhex(new))).check()
        except ValueError as exc:
            actual, expected = exc.args[0]
            if pc == 0x44ADA6:
                eq((actual, expected), ((NODE[0], NODE[0]), NODE))
            elif pc == 0x3A0EEB:
                eq((actual, expected), (0, 1))
            elif pc in (0x3A4693, 0x3A4704):
                eq(actual - expected, 8)
            elif pc == 0x3A471E:
                eq(actual, [e for e in expected if e != "check_label_rtti"])
            elif pc == 0x3A47D1:
                eq((actual, expected), (b"2.0.61", b"2.0.60"))
            elif pc == 0x3A48B5:
                eq(actual, expected[:-1] + ["drop1"])
            else:
                raise
            print(f"rejected {pc:#x}", exc)
        else:
            raise AssertionError(hex(pc))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--immediate", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--source", type=Path, default=REPO_ROOT / "src/graphwar_root_node.rs")
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    Tail(None).check()
    for f in args.player:
        Tail(f, source=args.source).check()
    for f in args.immediate:
        Tail(f, immediate=True).check()
    for f in args.previous:
        Tail(f, True).check()
    if args.negative:
        negatives()
