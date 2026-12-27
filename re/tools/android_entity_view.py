#!/usr/bin/env python3
"""Check Android EntityDrawer::draw through the first module lookup.

Read local ELF files only. Require both scoped guards on the successful prefix,
or the distinct live_backend/weak-size path in explicitly historical players.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
from struct import unpack_from

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from android_grid import ORIGINAL, REF, eq, symbols
from crossarch_emu import elf_dynsyms, elf_phdrs, elf_sections

CURRENT = (
    "base_mut check_rtti owned_cast get_node_by_name drop bind decrement_shared "
    "base_mut check_rtti check_rtti get_size get_team_overview check_rtti "
    "draw_set_transform_full drop get_module"
)
OLD = (
    "live_backend assert_constructed from_obj_sys_weak check_rtti get_size get_team_overview "
    "base_mut check_rtti draw_set_transform_full drop get_module"
)


def imm(arg):
    return int(arg.rsplit("#", 1)[1], 0)


class View:
    def __init__(self, path=None):
        self.so = path or REF
        self.data = self.so.read_bytes()
        self.original = path is None
        self.digest = sha256(self.data).hexdigest()
        if self.original:
            eq(self.digest, ORIGINAL)
        eq(self.data[:6], b"\x7fELF\x02\x01")
        eq(unpack_from("<HH", self.data, 16), (3, 183))
        secs = {s["name"]: s for s in elf_sections(self.data)}
        eq(".note.android.ident" in secs, True)
        if not self.original:
            exports = {n for n, _, sh, _, _ in elf_dynsyms(self.data, secs) if sh}
            eq("gdext_rust_init" in exports, True)
        self.segs = [s for s in elf_phdrs(self.data) if s["type"] == 1]
        self.names, self.sizes = {}, {}
        for pc, n, name in symbols(self):
            self.names.setdefault(pc, []).append(name)
            self.sizes[pc] = max(self.sizes.get(pc, 0), n)
        (self.entry,) = {
            pc
            for pc, names in self.names.items()
            if any(
                "::entity_drawer::EntityDrawer as " in n and n.endswith("::IControl>::draw")
                for n in names
            )
        }
        self.code = self.body(self.entry)

    def rd(self, va, n):
        (seg,) = [s for s in self.segs if s["va"] <= va and va + n <= s["va"] + s["filesz"]]
        p = va - seg["va"] + seg["off"]
        return self.data[p : p + n]

    def body(self, pc):
        n = self.sizes[pc]
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        return {p: (op, arg) for p, _, op, arg in md.disasm_lite(self.rd(pc, n), pc)}

    def named(self, pc, method, owner=""):
        return any(
            owner in s and re.search(r"::" + method + r"(?=$|::<)", s)
            for s in self.names.get(pc, ())
        )

    def calls(self, body, pattern):
        # Calls are direct BL edges, including the first get_module after the release.
        roles = pattern.split()
        pcs = [pc for pc, (op, _) in body.items() if op == "bl"][: len(roles)]
        for pc, role in zip(pcs, roles, strict=True):
            target = imm(body[pc][1])
            if role == "drop":
                self.guard_drop(target)
            elif not self.named(target, role):
                raise AssertionError((hex(pc), role, self.names.get(target, ())))
        return pcs

    def inside(self, pc, method, owner):
        (callee,) = [
            imm(arg)
            for op, arg in self.body(pc).values()
            if op == "bl" and self.named(imm(arg), method, owner)
        ]
        return callee

    def site(self, pc):
        op, arg = self.code[pc]
        eq(op, "bl")
        return imm(arg)

    def match(self, pc, op, args):
        eq((hex(pc), *self.code[pc]), (hex(pc), op, args))

    def label(self, pc, reg, text):
        op, arg = self.code[pc]
        eq((op, arg.split(",")[0]), ("adrp", reg))
        addr = imm(arg)
        off = imm(self.code[pc + 4][1])
        self.match(pc + 4, "add", f"{reg}, {reg}, #{off:#x}")
        eq(self.rd(addr + off, len(text)), text)

    def rtti(self, pc, text, recv):
        self.label(pc - 16, "x1", text)
        self.match(
            pc - 4, "mov", f"w2, #{len(text):#x}" if len(text) >= 10 else f"w2, #{len(text)}"
        )
        eq(self.code[pc - 8], recv)

    def drop_shape(self, entry):
        # Keep absolute BL / ADRP targets. Only local branches move with the body.
        code = self.body(entry)
        eq(4 * len(code), self.sizes[entry])
        shape = []
        for op, arg in code.values():
            if op.startswith("b.") or op in {"b", "cbz", "cbnz", "tbz", "tbnz"}:
                target = imm(arg)
                eq(target in code, True)
                arg = (arg.rsplit("#", 1)[0], target - entry)
            shape.append((op, arg))
        return shape

    def guard_drop(self, target):
        # Some players fold the guard release into a different class's drop glue.
        # Require an independent, named Drop in this ELF with the same full body.
        direct = re.compile(
            r"<godot_cell::guards::InaccessibleGuard<[^<>]+> as core::ops::drop::Drop>::drop"
        )
        glue = re.compile(r"core::ptr::drop_glue::<godot_cell::guards::InaccessibleGuard<[^<>]+>>")
        names = self.names.get(target, ())
        if not any(direct.fullmatch(n) for n in names):
            eq(any(glue.fullmatch(n) for n in names), True)
            shape = self.drop_shape(target)
            eq(
                any(
                    pc != target
                    and self.sizes[pc] == self.sizes[target]
                    and any(direct.fullmatch(n) for n in aliases)
                    and self.drop_shape(pc) == shape
                    for pc, aliases in self.names.items()
                ),
                True,
            )
        # Check the cell, saved pointer and depth. Restore both fields on success.
        unset = self.inside(target, "unset_inaccessible", "BorrowState")
        code = self.body(target)
        eq(
            list(code.values())[4:19],
            [
                ("ldr", "x19, [x0]"),
                ("ldr", "x8, [x0, #0x10]"),
                ("ldr", "x9, [x19]"),
                ("cmp", "x9, x8"),
                ("b.ne", f"#{target + 0x8C:#x}"),
                ("ldr", "x20, [x0, #8]"),
                ("add", "x8, sp, #0x10"),
                ("add", "x0, x19, #0x10"),
                ("bl", f"#{unset:#x}"),
                ("ldr", "x8, [sp, #0x10]"),
                ("cmp", "x8, #3") if self.original else ("cmn", "x8, #1"),
                ("b.ne", f"#{target + 0x5C:#x}"),
                ("ldr", "x8, [x19]"),
                ("sub", "x8, x8, #1"),
                ("stp", "x8, x20, [x19]"),
            ],
        )

    def guard_source(self, site):
        base = self.site(site)
        eq(self.named(base, "base_mut", "WithBaseField"), True)
        if not self.original:
            eq(self.named(base, "base_mut", "::entity_drawer::EntityDrawer as "), True)
        body = self.body(base)
        ((p, new),) = [
            (pc, imm(arg))
            for pc, (op, arg) in body.items()
            if op == "bl"
            and (
                self.named(imm(arg), "new", "InaccessibleGuard")
                or self.named(imm(arg), "get_inaccessible", "InstanceStorage")
            )
        ]
        self.inside(new, "set_inaccessible", "BorrowState")
        # The first 24 bytes of base_mut's result are the guard, before the Gd.
        legacy = self.named(new, "get_inaccessible", "InstanceStorage")
        owner = "x20" if legacy else "x21"
        eq(body[base + 24], ("mov", "x19, x0"))
        eq(body[base + 32], ("mov", f"{owner}, x1"))
        eq(body[p - 4], ("mov", f"x1, {owner}"))
        if legacy:
            eq(body[p - 8], ("add", "x8, sp, #0x18"))
            eq(body[p + 12], ("ldur", "q0, [sp, #0x18]"))
            eq(body[p + 16], ("ldr", "x8, [sp, #0x28]"))
        else:
            eq(body[p - 8], ("sub", "x8, x29, #0x18"))
            eq(body[p + 12], ("ldur", "q0, [x29, #-0x18]"))
            eq(body[p + 16], ("ldur", "x8, [x29, #-8]"))
            eq(body[p + 20], ("str", "q0, [sp, #0x20]"))
            eq(body[p + 24], ("str", "x8, [sp, #0x30]"))
            eq(body[p + 36], ("ldr", "q0, [sp, #0x20]"))
            eq(body[p + 40], ("ldr", "x8, [sp, #0x30]"))
        weak = p + (8 if legacy else 32)
        eq(body[weak], ("bl", f"#{self.inside(base, 'from_obj_sys_weak', 'gd::Gd'):#x}"))
        eq(body[weak + 12], ("str", "q0, [x19]"))
        eq(body[weak + 16], ("stp", "x8, x0, [x19, #0x10]"))
        eq(body[weak + 20], ("str", "x1, [x19, #0x20]"))

    def dominate(self, pcs, valid):
        # Assume non-null object/instance pairs for the two clone checks.
        # Conditional fallthroughs and targets may merge. Every successful
        # forward path to the module call must visit the same ordered calls.
        trace = {self.entry: set()}
        for pc in range(self.entry, pcs[-1], 4):
            if pc not in trace:
                continue
            op, arg = self.code[pc]
            eq(op in {"blr", "br", "ret"}, False)
            seen = trace[pc] | {pc}
            dst = [] if op == "b" else [pc + 4]
            branch = op == "b" or op.startswith("b.") or op in {"cbz", "cbnz", "tbz", "tbnz"}
            if branch and pc not in valid:
                dst.append(imm(arg))
            for target in dst:
                eq(target > pc, True)
                trace[target] = trace.get(target, seen) & seen
        eq([hex(p) for p in pcs[:-1] if p not in trace[pcs[-1]]], [])

    def lookup_copy(self, lookup, drop, bind, guard):
        # The 24-byte payload begins after the discriminant. Verify both
        # halves reach the receiver of bind before releasing the guard.
        src = lookup - 8
        base = imm(self.code[src][1])
        dst = imm(self.code[bind - 4][1])
        self.match(bind - 4, "add", f"x0, sp, #{dst:#x}")
        pair = ("str", f"q0, [sp, #{dst:#x}]")
        tail = ("str", f"x8, [sp, #{dst + 16:#x}]")
        if self.code[src][0] == "add":
            eq(self.original, False)
            self.match(src, "add", f"x8, sp, #{base:#x}")
            self.match(lookup + 4, "ldr", f"x8, [sp, #{base:#x}]")
            addr = ("add", f"x8, sp, #{base + 8 - 255:#x}")
            lo = ("ldur", "q0, [x8, #0xff]")
            hi = ("ldr", f"x8, [sp, #{base + 24:#x}]")
            seq = (addr, guard, lo, hi, pair, tail)
        else:
            self.match(src, "sub", f"x8, x29, #{base:#x}")
            self.match(lookup + 4, "ldur", f"x8, [x29, #{-base:#x}]")
            hi = ("ldur", f"x8, [x29, #{24 - base:#x}]")
            if self.original:
                lo = ("ldur", f"q0, [x29, #{8 - base:#x}]")
                seq = (lo, hi, guard, pair, tail)
            elif self.code[drop - 16] == guard:
                addr = ("sub", f"x19, x29, #{base:#x}")
                seq = (addr, hi, guard, ("ldur", "q0, [x19, #8]"), tail, pair)
            else:
                addr = ("sub", f"x8, x29, #{base:#x}")
                seq = (addr, guard, ("ldur", "q0, [x8, #8]"), hi, pair, tail)
        start = drop - 4 * len(seq)
        eq(start, lookup + (16 if self.original else 12))
        eq(bind, drop + 8)
        eq(tuple(self.code[p] for p in range(start, drop, 4)), seq)

    def current(self, pcs):
        (
            base,
            first,
            cast,
            lookup,
            drop,
            bind,
            release,
            view,
            second,
            up,
            size,
            team,
            again,
            apply,
            end,
            _,
        ) = pcs
        eq(self.named(self.site(cast), "owned_cast", "gd::Gd"), True)
        eq(self.named(self.site(lookup), "get_node_by_name", "GraphwarNodes"), True)
        eq(self.named(self.site(bind), "bind", "RawGd"), True)
        eq(self.named(self.site(release), "decrement_shared", "BorrowState"), True)
        eq(len({self.site(p) for p in (first, second, up, again)}), 1)
        eq((self.site(base), self.site(drop)), (self.site(view), self.site(end)))
        self.guard_source(base)
        owner = self.code[base - 4][1].split(", ")[1]
        offset = imm(self.code[base - 12][1])
        guard = ("sub", f"x0, x29, #{offset:#x}")
        self.match(base - 16, "mov", f"{owner}, x0")
        self.match(base - 8, "sub", f"x21, x29, #{offset:#x}")
        for b, check, free in ((base, first, drop), (view, second, end)):
            spill = int(b == view and self.original) * 4
            eq(self.code[b - 12 if b == base else b - 8 - spill], guard)
            self.match(b - 4 - spill, "mov", f"x1, {owner}")
            for i, reg in enumerate(("x20", "x19")):
                self.match(b + 4 + 8 * i, "ldur", f"{reg}, [x29, #{24 + 8 * i - offset:#x}]")
                op, test = self.code[b + 8 + 8 * i]
                eq((op, test.split(",")[0]), ("cbz", reg))
            self.rtti(check, b"clone", ("add", "x0, x21, #0x18"))
            self.match(check + 4, "b", f"#{(cast - 12 if b == base else self.copy_start(up)):#x}")
            if free == drop:
                self.lookup_copy(lookup, drop, bind, guard)
            else:
                eq(self.code[free - 4], guard)
        self.match(cast - 8, "mov", "x0, x20")
        self.match(cast - 4, "mov", "x1, x19")
        self.label(lookup - 16, "x2", b"GraphwarRootNode")
        self.match(lookup - 4, "mov", "w3, #0x10")
        eq(self.code[lookup + (12 if self.original else 8)][0], "b.ne" if self.original else "cbz")
        miss = imm(self.code[lookup + (12 if self.original else 8)][1])
        eq(self.named(self.site(miss + 8), "unwrap_failed", "option"), True)
        root_offset = 0x1668 if self.original else 0x168
        for offset in (4, 24):
            self.match(bind + offset, "ldr", f"x8, [x1, #{root_offset:#x}]")
        self.match(bind + 8, "ldr", "x9, [x8]")
        self.match(bind + 12, "adds", "x9, x9, #1")
        self.match(bind + 16, "str", "x9, [x8]")
        self.match(release - 4, "add", "x0, x0, #0x10")
        store, reload = self.code[bind + 28], self.code[release + 16]
        backend = reload[1].split(",")[0]
        eq(store[0], "str")
        eq(store[1].startswith("x8, [sp, #"), True)
        self.match(release + 16, "ldr", store[1].replace("x8,", backend + ",", 1))
        self.match(release + 24, "ldr", f"x8, [{backend}, #0x10]")
        eq(
            self.named(
                self.site(imm(self.code[release + 32][1]) + 8), "panic_already_mutably_borrowed"
            ),
            True,
        )
        self.borrow(release + 36, backend)
        if self.original:
            self.match(view - 4, "str", "x11, [sp, #0x98]")
            self.match(size + 4, "ldr", "x8, [sp, #0x98]")
            self.match(team - 4, "add", "x0, x8, #0x1f8")
        else:
            self.match(size + 4, "add", f"x0, {backend}, #0x1f8")
        recv = self.code[size - 4]
        off = imm(recv[1])
        copy = self.copy_start(up)
        if self.code[copy][0] == "stp":
            eq(recv, ("sub", f"x0, x29, #{off:#x}"))
            self.match(copy, "stp", f"x20, x19, [x29, #{-off:#x}]")
        else:
            eq(recv, ("add", f"x0, sp, #{off:#x}"))
            self.match(copy, "str", f"x20, [sp, #{off:#x}]")
            self.match(copy + 4, "str", f"x19, [sp, #{off + 8:#x}]")
        self.rtti(up, b"upcast_ref", recv)
        self.rtti(again, b"upcast_ref", recv)
        eq(self.code[apply - (4 if self.original else 8)], recv)
        eq(size, up + 8)

    def copy_start(self, up):
        return up - 20 if self.code[up - 20][0] == "stp" else up - 24

    def borrow(self, p, backend):
        self.match(p, "ldr", f"x9, [{backend}, #0x1f8]")
        self.match(p + 4, "add", "x10, x8, #1")
        self.match(p + 8, "str", f"x10, [{backend}, #0x10]")
        empty = imm(self.code[p + 12][1])
        self.match(p + 12, "cbz", f"x9, #{empty:#x}")
        self.match(empty if self.original else empty + 4, "str", f"x8, [{backend}, #0x10]")
        self.match(empty + 12, "str", f"x8, [{backend}]")

    def historical(self, pcs):
        live, init, weak, up, size, team, base, again, apply, end, _ = pcs
        self.calls(self.body(self.site(live)), "scene_root bind decrement_shared")
        self.borrow(init - 20, "x20")
        self.match(weak - 8, "ldr", "x0, [x8, #8]!")
        self.match(weak + 4, "stp", "x0, x1, [x29, #-0xd0]")
        self.rtti(up, b"upcast_ref", ("sub", "x0, x29, #0xd0"))
        self.match(size - 4, "sub", "x0, x29, #0xd0")
        self.match(size + 4, "add", "x0, x20, #0x1f8")
        self.guard_source(base)
        owner = self.code[live - 4][1].split(",")[0]
        self.match(live - 4, "mov", f"{owner}, x0")
        self.match(base - 8, "mov", f"x1, {owner}")
        self.match(base - 12, "sub", "x0, x29, #0xd0")
        self.match(base - 4, "sub", "x19, x29, #0xd0")
        self.rtti(again, b"upcast_ref", ("add", "x0, x19, #0x18"))
        self.match(apply - 8, "add", "x0, x19, #0x18")
        self.match(end - 4, "sub", "x0, x29, #0xd0")

    def check(self, previous=False):
        pcs = self.calls(self.code, OLD if previous else CURRENT)
        team = pcs[5] if previous else pcs[11]
        eq(self.named(self.site(team), "get_team_overview", "GraphwarDrawUtil"), True)
        eq(self.named(self.site(pcs[-3]), "draw_set_transform_full", "CanvasItem"), True)
        eq(self.named(self.site(pcs[-1]), "get_module", "GraphwarModuleContainer"), True)
        self.dominate(
            pcs, set() if previous else {b + x for b in [pcs[0], pcs[7]] for x in (8, 16)}
        )
        if previous:
            self.historical(pcs)
        else:
            self.current(pcs)
        return pcs


def negative(view, pcs):
    # Change only the in-memory decode and retain the unmodified ELF.
    cases = [(pc, ("nop", "")) for pc in pcs[:-1]]
    cases.extend(
        (
            (0x4B94CC, ("add", "x2, x2, #0x661")),  # wrong root name
            (0x4B9508, ("ldr", "x8, [x1, #0x16a0]")),  # another Rc
            (0x4B955C, ("cbnz", "x9, #0x4b9598")),  # inverted client gate
            (0x4B9594, ("b", "#0x4b95dc")),  # skip size
            (0x4B95BC, ("stp", "x19, x20, [x29, #-0x68]")),
            (0x4B95E8, ("add", "x0, x8, #0x1f0")),
            (0x4B9650, ("sub", "x0, x29, #0x90")),  # guard instead of copy
            (0x4B9658, ("sub", "x0, x29, #0x68")),  # drop the copy
        )
    )
    mutate(view, cases)


def negative_copy(view, pcs):
    lookup, drop, bind = pcs[3:6]
    start = lookup + (16 if view.original else 12)
    cases = [(pc, ("nop", "")) for pc in range(start, drop, 4)]
    cases.extend([
        (lookup - 8, ("sub", "x8, x29, #0x48")),
        (bind - 4, ("add", "x0, sp, #0x78")),
        (drop - 4, view.code[drop - 8]),
    ])
    mutate(view, cases)


def mutate(view, cases):
    for pc, replacement in cases:
        old = view.code[pc]
        eq(old == replacement, False)
        view.code[pc] = replacement
        try:
            view.check()
        except AssertionError:
            print(f"rejected {pc:#x}")
        else:
            raise AssertionError(("accepted", hex(pc)))
        finally:
            view.code[pc] = old


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    for mode in ("player", "previous"):
        parser.add_argument("--" + mode, type=Path, action="append", default=[])
    args = parser.parse_args()
    for mode, paths in (("original", [None]), ("player", args.player), ("previous", args.previous)):
        for path in paths:
            v = View(path)
            pcs = v.check(mode == "previous")
            print(mode, v.digest, hex(v.entry))
            print(" ".join(hex(x) for x in pcs))
            if args.negative and mode != "previous":
                if not path:
                    negative(v, pcs)
                negative_copy(v, pcs)


if __name__ == "__main__":
    main()
