#!/usr/bin/env python3
"""Check EntityDrawer root and subscription failure sites in Android ARM64 code.

Follow the return-tag and borrow branches to a panic call, resolve its Location
via .rela.dyn and read the event arguments at each subscription. No guest runs.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
from struct import iter_unpack, unpack

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from android_grid import ORIGINAL, REF, ROOT, symbols
from crossarch_emu import elf_phdrs, elf_sections

EVENTS = (
    b"pos_info_event",
    b"life_info_event",
    b"entity_removed_event",
    b"skin_graphics_info_event",
    b"face_graphics_info_event",
    b"hat_graphics_info_event",
)
READY = "::entity_drawer::EntityDrawer as godot_core::gen::classes::control::re_export::IControl>::"
NAME = b"GraphwarRootNode"
MISSING = "core::option::unwrap_failed"
EXCLUSIVE = "core::cell::panic_already_borrowed"
SHARED = "core::cell::panic_already_mutably_borrowed"
# Linux 2.0.60, re/tools/entity_root.py. Entries are (missing, busy).
LINUX = {
    "ready": ((532, 129), tuple((536 + i * 8, 26) for i in range(6))),
    "process": ((587, 133), ((589, 58),)),
    "draw": ((606, 133), ((608, 58),)),
}
OLD_BUSY = {"ready": (1042, 35), "process": (1068, 31), "draw": (1124, 35)}


def eq(got, expected, label):
    if got != expected:
        raise ValueError(f"{label}: got {got!r}, expected {expected!r}")


def imm(s):
    return int(s.rsplit("#", 1)[1], 0)


def address(code, p, reg):
    (op, base), (op2, off) = code[p], code[p + 4]
    eq((op, base.split(", ")[0]), ("adrp", reg), f"page {p:#x}")
    eq((op2, off.split(", ")[:2]), ("add", [reg, reg]), f"page offset {p:#x}")
    return imm(base) + imm(off)


class Static:
    def __init__(self, path, original):
        self.so = path
        self.data = path.read_bytes()
        self.digest = sha256(self.data).hexdigest()
        if original:
            eq(self.digest, ORIGINAL, "Android 2.0.60 SHA-256")
        eq(self.data[:6], b"\x7fELF\x02\x01", "ELF64 LE")
        eq(unpack("<HH", self.data[16:20]), (3, 183), "AArch64 shared object")
        sections = {s["name"]: s for s in elf_sections(self.data)}
        eq(".note.android.ident" in sections, True, "Android note")
        self.loads = [p for p in elf_phdrs(self.data) if p["type"] == 1]
        rela = sections[".rela.dyn"]
        self.rel = {
            p: dest
            for p, kind, dest in iter_unpack("<QQq", self.rd(rela["va"], rela["size"]))
            if kind == 1027  # R_AARCH64_RELATIVE
        }
        self.text = symbols(self)
        self.names = {a: s for a, _, s in self.text}
        self.cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def offset(self, p, n):
        for seg in self.loads:
            delta = p - seg["va"]
            if 0 <= delta and delta + n <= seg["filesz"]:
                return delta + seg["off"]
        raise ValueError(f"unmapped read at {p:#x}, size {n}")

    def rd(self, p, n):
        i = self.offset(p, n)
        return self.data[i : i + n]

    def body(self, suffix):
        entries = [(a, n) for a, n, s in self.text if s.endswith(suffix)]
        eq(len(entries), 1, f"symbol {suffix}")
        a, size = entries[0]
        code = {p: (k, v) for p, _, k, v in self.cs.disasm_lite(self.rd(a, size), a)}
        eq(len(code) * 4, size, f"decode {suffix}")
        return code

    def calls(self, code, token):
        return [
            p
            for p, (op, arg) in code.items()
            if op == "bl" and token in self.names.get(imm(arg), "")
        ]

    def call(self, code, token):
        hits = self.calls(code, token)
        eq(len(hits), 1, f"calls to {token} in {min(code):#x}")
        return hits[0]

    def failure(self, code, branch, target):
        p = imm(code[branch][1])
        desc = address(code, p, "x0")
        op, arg = code[p + 8]
        eq(op, "bl", "panic call")
        eq(self.names[imm(arg)], target, f"failure from {branch:#x}")
        _, n, line, col = unpack("<QQII", self.rd(desc, 24))
        eq(self.rd(self.rel[desc], n), b"src/entity_drawer.rs", "Location file")
        self.sites.append(f"{branch:#x} -> {p + 8:#x} {target} via {desc:#x} at {line}:{col}")
        return line, col

    def missing(self, code):
        p = self.call(code, "::get_node_by_name")
        target = self.names[imm(code[p][1])]
        eq("::graphwar_nodes::GraphwarNodes" in target, True, "root lookup")
        eq(code[p - 4], ("mov", "w3, #0x10"), "root length")
        eq(self.rd(address(code, p - 16, "x2"), 16), NAME, "root name")
        # The tag read must use the pointer passed in x8 to the node lookup.
        op, out = code[p - 8]
        if op == "mov":
            eq(out, "x8, x19", "root output")
            arg = "[x19]"
        else:
            eq(op in ("add", "sub"), True, "root output offset")
            dst, base, amount = out.split(", ")
            eq(dst, "x8", "root output register")
            if op == "sub":
                amount = amount.replace("#", "#-")
            arg = f"[{base}, {amount}]"
        load, tag = code[p + 4]
        eq(load in ("ldr", "ldur"), True, "root tag load")
        tag_reg, src = tag.split(", ", 1)
        eq(src, arg, "root tag source")
        branch = p + 8
        op, test = code[branch]
        if op == "cmp":
            eq((tag_reg, test, code[p + 12][0]), ("x8", "x8, #1", "b.ne"), "root tag")
            branch += 4
        elif op == "tbz":
            eq((tag_reg, test.split(", ")[:2]), ("w8", ["w8", "#0"]), "root tag")
        else:
            eq((tag_reg, op, test.split(", ")[0]), ("x8", "cbz", "x8"), "root tag")
        self.sites.append(f"{min(code):#x} root call {p:#x} -> {imm(code[p][1]):#x}")
        return p, self.failure(code, branch, MISSING)

    def shared(self, code, after):
        limit = ("mov", "x9, #0x7fffffffffffffff")
        hits = [p for p, row in code.items() if p > after and row == limit]
        if not hits:
            raise ValueError(f"no backend borrow limit after {after:#x}")
        p = hits[0]
        if code[p + 4] == ("mov", "x20, x0"):  # Previous draw held the Rc returned by live_backend.
            eq(code[p - 4], ("ldr", "x8, [x0, #0x10]"), "shared load")
            p += 4
        else:
            op, arg = code[p + 4]
            eq((op, bool(re.fullmatch(r"x8, \[x\d+, #0x10\]", arg))), ("ldr", True), "shared load")
        eq(code[p + 8], ("cmp", "x8, x9"), "shared check")
        eq(code[p + 12][0], "b.hs", "shared branch")
        return self.failure(code, p + 12, SHARED)

    def subscriptions(self, code, previous):
        calls = self.calls(code, "::subscribe_to_event")
        eq(len(calls), len(EVENTS), "subscription count")
        tables, slots, busy = [], [], []
        for p, event in zip(calls, EVENTS, strict=True):
            dest = self.names[imm(code[p][1])]
            eq("::graphwar_backend::GraphwarBackend" in dest, True, "backend")
            eq(code[p - 4], ("mov", f"w2, #{len(event):#x}"), "event length")
            eq(self.rd(address(code, p - 24, "x1"), len(event)), event, "event name")
            table = address(code, p - 16, "x4")
            eq(unpack("<QQ", self.rd(table + 8, 16)), (24, 8), "capture layout")
            drop, once, repeat = (self.rel[table + i] for i in (0, 24, 32))
            eq("::drop_" in self.names[drop], True, "drop glue")
            eq("::call_once" in self.names[once], True, "vtable shim")
            eq(READY + "ready::" in self.names[repeat], True, "callback")
            tables.append(table)
            slots.append((drop, once, repeat))
            op, add = code[p - 8]
            receiver = add.split(", ")[1]
            eq((op, add), ("add", f"x0, {receiver}, #0x18"), "backend receiver")
            cell = f"x8, [{receiver}, #0x10]"
            if not previous:
                b = p - 0x4C
                eq(code[b - 4], ("ldr", cell), "exclusive load")
            elif p == calls[0]:
                (b,) = [
                    site
                    for site, (k, a) in code.items()
                    if site < p
                    and k == "cbnz"
                    and a.startswith("x8, ")
                    and code.get(site - 8) == ("ldr", cell)
                ]
            else:
                continue
            eq((code[b][0], code[b][1].split(", ")[0]), ("cbnz", "x8"), "exclusive branch")
            eq(code[b + 4], ("mov", "x8, #-1"), "exclusive flag")
            eq(code[b + 8], ("str", cell), "exclusive store")
            busy.append(self.failure(code, b, EXCLUSIVE))
        eq(len(self.calls(code, EXCLUSIVE)), len(busy), "distinct exclusive stops")
        eq(len(set(tables)), 1 if previous else 6, "distinct vtables")
        eq(len(set(slots)), 1, "callback aliases")
        return calls, tables, slots[0], tuple(busy)

    def collect(self, previous=False):
        if previous:
            bridge = self.body("::EntityDrawer>::live_backend")
            self.call(bridge, "::EntityDrawer>::scene_root")
            _, missing = self.missing(self.body("::EntityDrawer>::scene_root"))
        rows = {}
        for method in LINUX:
            code = self.body(READY + method)
            if previous:
                helper = "scene_root" if method == "process" else "live_backend"
                lookup = self.call(code, "::EntityDrawer>::" + helper)
                eq(self.calls(code, "::get_node_by_name"), [], "old lookup")
            else:
                lookup, missing = self.missing(code)
            if method == "ready":
                calls, tables, slots, busy = self.subscriptions(code, previous)
                eq(lookup < calls[0], True, "lookup before subscriptions")
            else:
                busy = (self.shared(code, lookup),)
            rows[method] = (missing, busy)
        return rows, calls, tables, slots

    def audit(self, role, source, trace=False):
        self.sites = []
        rows, calls, tables, slots = self.collect(role == "previous")
        if role == "reference":
            eq(rows, LINUX, "Linux sites")
        elif role == "previous":
            for method, site in OLD_BUSY.items():
                eq(rows[method], ((476, 30), (site,)), "old " + method)
        else:
            lines = source.read_text(encoding="utf-8").splitlines()
            for method, (missing, busy) in rows.items():
                start = next(
                    i
                    for i, line in enumerate(lines, 1)
                    if line.startswith("    fn " + method + "(")
                )
                end = next(i for i, line in enumerate(lines, 1) if i > start and line == "    }")
                token = "borrow_mut(" if method == "ready" else "borrow("
                for (line, col), expected in [(missing, "unwrap("), *((b, token) for b in busy)]:
                    eq(start <= line < end and col > 0, True, f"{method} bounds {line}:{col}")
                    eq(
                        lines[line - 1][col - 1 :].startswith(expected),
                        True,
                        f"{method} {expected} {line}:{col}",
                    )
                eq(missing < busy[0], True, f"{method} lookup order")
            ready = rows["ready"][1]
            eq(ready, tuple((ready[0][0] + 8 * i, 26) for i in range(6)), "ready spacing")
        print(role, self.digest)
        if trace:
            for site in self.sites:
                print("site", site)
        for method, (missing, busy) in rows.items():
            print(method, "missing", missing, "busy", busy)
        for p, event, vt in zip(calls, EVENTS, tables, strict=True):
            print(f"subscribe {p:#x} {event.decode()} table={vt:#x}")
        print("drop, once, repeat", *(hex(a) for a in slots))


def negative(ref):
    # Modify a private memory copy only. Keep file pointers resolved by .rela.dyn.
    for p, old, new, label in (
        (0x4BAC50, 0x36002AE8, 0x37002AE8, "root tag"),
        (0x4BB600, 0x54004501, 0x54004500, "root tag"),
        (0x4B954C, 0x54006E82, 0x54006E83, "shared branch"),
        (0x4BAD2C, 0x910E4421, 0x910E7C21, "event name"),
        (0x4BAD3C, 0x528001C2, 0x528001E2, "event length"),
        (0x4BAD34, 0x9127C084, 0x91286084, "distinct vtables"),
        (0x4BACF4, 0xB50027C8, 0xB5002848, "Linux sites"),
        (0x85A99C, 133, 132, "Linux sites"),
    ):
        eq(ref.rd(p, 4), old.to_bytes(4, "little"), f"mutation site {p:#x}")
        offset = ref.offset(p, 4)
        clean = ref.data
        ref.data = bytearray(clean)
        ref.data[offset : offset + 4] = new.to_bytes(4, "little")
        try:
            ref.audit("reference", None)
        except ValueError as e:
            eq(str(e).split(":")[0], label, f"negative {p:#x}")
            print(f"rejected {p:#x} {label}")
        else:
            raise ValueError(f"accepted mutation at {p:#x}")
        finally:
            ref.data = clean


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--source", type=Path, default=ROOT / "src/entity_drawer.rs")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="historical build with a shared scene_root and one backend borrow",
    )
    args = parser.parse_args()
    ref = Static(REF, True)
    ref.audit("reference", None, args.trace)
    if args.negative:
        negative(ref)
    for role in ("player", "previous"):
        for path in getattr(args, role):
            Static(path, False).audit(role, args.source, args.trace)


if __name__ == "__main__":
    main()
