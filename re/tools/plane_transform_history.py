#!/usr/bin/env python3
"""Compare the old named plane helper with its observable operation in later draws.

Run synthetic Control sizes and overview words in isolated x86-64 / AArch64 guest memory.
Stop at the canvas API. Only the helper is entered at its start. For larger
draw callbacks, enter at the first size call, after the caller selected a client.
This does not test Godot, team lookup, rasterization or source spelling.
"""

import argparse
import hashlib
import re
import struct
from itertools import product
from pathlib import Path

from capstone import CS_GRP_CALL, CS_ARCH_ARM64, CS_MODE_ARM, Cs
from linux_history_contracts import CS, relative
from linux_history_names import (
    ANDROID,
    LINUX,
    MIDDLE,
    OLD,
    WIN24,
    WIN60,
    SHA,
    check,
    command,
    pinned,
)
from loc_xrefs import Elf
from pe_dis import PE
from v3_gap_b3_signal_handler import Elf64Image
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn import x86_const as x86, arm64_const as arm

# In this order: effect, entity, plane, size, overview, RTTI, canvas.
ROLES = ("EffectDrawer", "EntityDrawer", "GraphwarPlane")
SHIPPING = {
    MIDDLE: (0x3C3480, 0x3C5A30, 0x3C8F80, 0x884CF0, 0x3D2E10, 0x4EEB20, 0x8A0040),
    LINUX: (0x4E1520, 0x4B2890, 0x4B5DF0, 0x8925F0, 0x4BE6E0, 0x4066C0, 0x8AD940),
}
HISTORICAL = {
    OLD: (0x195210, 0x1246B2, 0x14E917, 0x126DFE),
    WIN24: (0x18004AB50, 0x18011767A, 0x18011438B, 0x180172CC9),
}
A64 = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
A64.detail = True
SP, IP, X0 = x86.UC_X86_REG_RSP, x86.UC_X86_REG_RIP, x86.UC_X86_REG_XMM0
STACK, DATA, STOP = 0x4040000, 0x4020000, 0x4000000


def f32(value):
    return int.from_bytes(struct.pack("<f", value), "little")


def expected(w, h, flags):
    a, b, c, d = flags
    k = w / 50.0
    return tuple(
        f32(v) for v in (w * 0.5, h * 0.5, 0.0, -k if (b and not a) or (d and not c) else k, -k)
    )


def elf_ranges(path):
    text = command("readelf", "--debug-dump=frames", "--wide", path)
    return {
        int(a, 16): int(b, 16) - int(a, 16)
        for a, b in re.findall(r"\bFDE\s+cie=\w+ pc=(\w+)\.\.(\w+)", text)
    }


class Image:
    def __init__(self, path):
        self.path = path
        with path.open("rb") as f:
            header = f.read(20)
        self.win = header.startswith(b"MZ")
        self.arm = header.startswith(b"\x7fELF") and header[18:20] == b"\xb7\0"
        self.u = u = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if self.arm else Uc(UC_ARCH_X86, UC_MODE_64)
        u.mem_map(STOP, 0x60000)
        if self.win:
            p = PE(path)
            base = p.image_base
            check(base == 0x180000000 and p.machine == 0x8664, "expected PE x64")
            end = max(s["vaddr"] + max(s["rawsize"], s["vsize"]) for s in p.secs)
            u.mem_map(base, (end + 4095) & ~4095)
            for s in p.secs:
                i, n = s["rawptr"], s["rawsize"]
                if n:
                    u.mem_write(base + s["vaddr"], p.data[i : i + n])
            sec = next(s for s in p.secs if s["name"] == ".pdata")
            self.ranges = {
                base + a: b - a
                for a, b, _ in struct.iter_unpack("<III", p.read(sec["vaddr"], sec["vsize"]))
                if b
            }
            self.text = (base + p.text["vaddr"], p.text["vsize"])
        elif self.arm:
            e = Elf64Image(path)
            code = e.secs[".text"]
            a, n = code["addr"], code["size"]
            u.mem_map(0, (a + n + 4095) & ~4095)
            u.mem_write(a, e.read_va(a, n))
            raw = command("nm", "-nS", "--defined-only", path)
            self.ranges = {
                int(a, 16): int(n, 16)
                for a, n in re.findall(r"^([0-9a-f]+) ([0-9a-f]+) [tT] ", raw, re.M)
            }
            self.text = (a, n)
        else:
            e = Elf(path)
            end = max(s["addr"] + s["size"] for s in e.mapped)
            u.mem_map(0, (end + 4095) & ~4095)
            for s in e.mapped:
                u.mem_write(s["addr"], e.read(s["addr"], s["size"]))
            for k, v in e.relative_relocs().items():
                u.mem_write(k, struct.pack("<Q", v))
            self.ranges = elf_ranges(path)
            self.text = (e.sec(".text")["addr"], e.sec(".text")["size"])
            if path == LINUX:
                check(self.rq(0x9BAC98) == 0x3C2530, "positive relocation")
        if path in SHIPPING:
            *self.draw, self.size, self.team, rtti, self.canvas = SHIPPING[path]
            self.trivial = {rtti}
        else:
            names = command("nm", "-n", "-C", "--defined-only", path)
            entries = [
                (int(a, 16), n) for a, n in re.findall(r"^([0-9a-f]+) [tT] (.+)$", names, re.M)
            ]
            if path not in SHA:
                check(any("gw2_rebuild::" in n for _, n in entries), "expected a player library")

            def one(*parts):
                hits = {
                    a for a, n in entries if all(p in n for p in parts) and n.endswith(parts[-1])
                }
                check(len(hits) == 1, (parts, hits))
                return hits.pop()

            self.draw = [one("::" + n + " as ", "::IControl>::draw") for n in ROLES]
            self.size = one("::re_export::Control", "::get_size")
            self.team = one("::GraphwarDrawUtil", "::get_team_overview")
            self.canvas = one("::CanvasItem", "::draw_set_transform_full")
            if path in HISTORICAL:
                check(
                    one("::GraphwarDrawUtil", "::set_plane_transform") == HISTORICAL[path][0],
                    "helper",
                )
                self.trivial = {
                    one("::re_export::Control as ", "::class_name"),
                    one("::ClassName", "::as_str"),
                    one("::class_runtime::ensure_object_alive"),
                }
                if self.win:
                    self.reversed = one("::GraphwarDrawUtil", "::is_reversed")
            else:
                check(
                    not any(
                        "::GraphwarDrawUtil" in n
                        and n.endswith(("::is_reversed", "::set_plane_transform"))
                        for _, n in entries
                    ),
                    "unexpected independent helper",
                )
                self.trivial = {
                    a
                    for a, n in entries
                    if ("::re_export::Control" in n or "::RawGd<T>" in n)
                    and n.endswith("::check_rtti")
                }
                check(bool(self.trivial), "missing Control RTTI")
        u.hook_add(UC_HOOK_CODE, self.observe)

    def rq(self, a):
        return int.from_bytes(self.u.mem_read(a, 8), "little")

    def code(self, a):
        n = self.ranges[a]
        body = list((A64 if self.arm else CS).disasm(bytes(self.u.mem_read(a, n)), a))
        check(sum(i.size for i in body) == n, hex(a))
        return body

    def calls(self, a):
        for i in self.code(a):
            if self.arm:
                if i.mnemonic == "bl":
                    yield i.address, i.operands[0].imm
            elif i.group(CS_GRP_CALL):
                p = relative(i)
                yield i.address, self.rq(p) if p and i.disp_offset else p

    def observe(self, u, a, n, _):
        if a == self.size:
            self.order.append("size")
            start = arm.UC_ARM64_REG_S0 if self.arm else X0
            u.reg_write(start, f32(self.width))
            u.reg_write(start + 1, f32(self.height))
        elif a == self.team:
            self.order.append("team")
            u.reg_write(arm.UC_ARM64_REG_X0 if self.arm else x86.UC_X86_REG_RAX, self.flags)
        elif a == self.canvas:
            self.order.append("canvas")
            self.site = u.reg_read(arm.UC_ARM64_REG_LR) if self.arm else self.rq(u.reg_read(SP))
            if self.arm:
                self.args = tuple(u.reg_read(arm.UC_ARM64_REG_S0 + i) for i in range(5))
            elif self.win:
                self.args = tuple(
                    u.reg_read(X0 + i) & 0xFFFFFFFF for i in range(1, 4)
                ) + struct.unpack("<I4xI", u.mem_read(u.reg_read(SP) + 0x28, 12))
            else:
                self.args = tuple(u.reg_read(X0 + i) & 0xFFFFFFFF for i in range(5))
            u.emu_stop()
            return
        elif a in self.trivial:
            self.order.append("check")
        else:
            return
        if self.arm:
            u.reg_write(arm.UC_ARM64_REG_PC, u.reg_read(arm.UC_ARM64_REG_LR))
            return
        sp = u.reg_read(SP)
        check(sp % 16 == 8, ("caller alignment", hex(a), hex(sp)))
        u.reg_write(IP, self.rq(sp))
        u.reg_write(SP, sp + 8)

    def trial(self, entry, w, h, bits, reverse=False):
        u = self.u
        self.width, self.height, self.flags = w, h, int.from_bytes(bytes(bits), "little")
        self.order = []
        self.args = None
        if self.arm:
            for i in range(30):
                u.reg_write(getattr(arm, "UC_ARM64_REG_X" + str(i)), DATA)
            u.reg_write(arm.UC_ARM64_REG_SP, STACK)
        else:
            for reg in "RAX RBX RCX RDX RSI RDI RBP R8 R9 R10 R11 R12 R13 R14 R15".split():
                u.reg_write(getattr(x86, "UC_X86_REG_" + reg), DATA)
            u.reg_write(SP, STACK - 8 if self.path in HISTORICAL else STACK)
        u.mem_write(DATA, struct.pack("<Q", DATA) * 512)
        u.mem_write(STACK - 4096, struct.pack("<Q", DATA) * 1024)
        u.mem_write(STACK - 8, struct.pack("<Q", STOP))
        u.emu_start(entry, STOP, count=512)
        if reverse:
            check(self.order == ["team"] and u.reg_read(IP) == STOP, "unexpected reverse path")
            check(u.reg_read(x86.UC_X86_REG_AL) == expected(50.0, 50.0, bits)[3] >> 31, bits)
            return
        order = ["check"] * 3 if self.path in HISTORICAL else []
        check(
            self.order == order + ["size", "team"] + (order or ["check"]) + ["canvas"],
            (hex(entry), self.order),
        )
        check(
            self.args == expected(w, h, bits),
            (hex(entry), w, h, bits, self.args, expected(w, h, bits)),
        )
        return self.site

    def old_pe(self, start, sites):
        check(
            self.reversed == 0x18004AB10 and self.ranges[start] == 388 and self.team == 0x18004A550,
            "Windows helpers",
        )
        check(list(self.calls(self.reversed)) == [(0x18004AB14, self.team)], "reverse lookup")
        nontrivial = [(a, t) for a, t in self.calls(start) if t not in self.trivial]
        check(
            nontrivial
            == [(0x18004ABDB, self.size), (0x18004AC02, self.team), (0x18004ACA6, self.canvas)],
            "transform call chain",
        )
        for bits in product((0, 1), repeat=4):
            self.trial(self.reversed, 0.0, 0.0, bits, True)
        # Positive control: the three independently decoded direct calls to the plane helper.
        # No claim about address-taking, indirect calls, transitive calls or pre-optimization source.
        base, n = self.text
        text = bytes(self.u.mem_read(base, n))
        refs = []
        for m in re.finditer(b"[\xe8\xe9]", text):
            i = m.start()
            if i + 5 > n:
                continue
            dest = base + i + 5 + struct.unpack_from("<i", text, i + 1)[0]
            if dest in (start, self.reversed):
                refs.append((base + i, dest))
        check(refs == sorted((a, start) for a in sites), refs)
        print("historical PE: 16 predicates and 3 transform callers. No E8/E9 to is_reversed.")

    def verify(self):
        if self.path in HISTORICAL:
            start, *sites = HISTORICAL[self.path]
            for draw, site in zip(self.draw, sites, strict=True):
                check(
                    [(a, t) for a, t in self.calls(draw) if t == start] == [(site, start)],
                    hex(draw),
                )
            if self.win:
                self.old_pe(start, sites)
            entries = [start]
        else:
            entries = []
            for draw in self.draw:
                calls = list(self.calls(draw))
                size = next(a for a, t in calls if t == self.size)
                team = next(a for a, t in calls if t == self.team)
                check(size < team, "size before overview")
                entries.append(size)
        sizes = [
            (750.0, 600.0),
            (300.0, 90.0),
            (0.0, 300.0),
            (-0.0, 0.0),
            (1.0, -0.0),
            (712.25, 500.25),
            (-50.0, -30.0),
            (1131.0, 128.0),
        ]
        if self.arm and self.path == ANDROID:
            check(entries == [0x43C744, 0x4B95D8, 0x4BC704], "Android Control size entries")
        for start in entries:
            sites = {
                self.trial(start, w, h, bits)
                for w, h in sizes
                for bits in product((0, 1), repeat=4)
            }
            check(len(sites) == 1, sites)
            print(hex(start), "128 transforms OK, canvas return address", hex(sites.pop()))


def negative_controls():
    """Mutate decoded call targets or expected values, never the original image."""
    from unittest.mock import patch

    def reject(run, reason):
        try:
            run()
        except ValueError as error:
            check(reason in str(error), error)
            return
        raise ValueError(f"accepted negative control: {reason}")

    win = Image(WIN24)
    start, *sites = HISTORICAL[WIN24]
    real_calls = win.calls

    def changed(address):
        for site, target in real_calls(address):
            yield site, win.reversed if site == 0x18004AC02 else target

    with patch.object(win, "calls", changed):
        reject(lambda: win.old_pe(start, sites), "transform call chain")
    for size, index in [((750.0, 600.0), 3), ((0.0, 0.0), 4)]:
        bits = (0, 1, 0, 0)
        altered = list(expected(*size, bits))
        altered[index] ^= 1 << 31
        with patch.dict(globals(), expected=lambda *_: tuple(altered)):
            reject(lambda: win.trial(start, *size, bits), hex(start))
    print("Rejected the false call edge, reversed X scale and wrong signed zero")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    seen = set(SHA.values())
    samples = {}
    for path in args.player:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, "duplicate or original as candidate")
        seen.add(digest)
        samples[path] = digest
    for path in OLD, WIN24, MIDDLE, LINUX, WIN60, ANDROID:
        pinned(path)
        print(path.name, SHA[path])
        Image(path).verify()
    if args.negative:
        negative_controls()
    for path, digest in samples.items():
        print(path.name, digest)
        Image(path).verify()


if __name__ == "__main__":
    main()
