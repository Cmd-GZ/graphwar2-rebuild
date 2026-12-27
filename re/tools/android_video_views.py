#!/usr/bin/env python3
"""Check Android 2.0.60 ARM64 video setup and image lifetime in the root dispatcher.

Follow both PlayScreen paths, getter RTTI and unwrap Locations to the
writer constructor, redraw and shared release. No game or device is run.
The reference requires symbols and a pinned SHA-256. A player without video
codecs does not have these two paths and cannot serve as a comparison.
"""

import argparse
from pathlib import Path
from struct import unpack

from android_entity_sites import Static, address, eq, imm
from android_grid import REF

# Linux 2.0.60 stops from video_view_failures.py, independent of Android RVAs.
LINES = {"save_clip": 573, "save_summary": 537}
COLUMNS = (60, 83, 104)
SOURCE = b"src/graphwar_root_node.rs"
ROOT = "::GraphwarRootNode::process_button_pressed"
LOOKUP = "::HashMap<K,V,S,A>::get_mut"
DROP = "::RawGd<T> as core::ops::drop::Drop>::drop"
WRITER = "::GraphwarVideoWriter::new"
SIZE = "::Image::get_size"
REDRAW = "::CanvasItem::queue_redraw"
# (upcast_ref argument, check_rtti call, getter call, receiver, method)
GETTERS = (
    (0x1C, 0x2C, 0x3C, "CanvasItem", "::Node::get_viewport"),
    (0x54, 0x68, 0x78, "Viewport", "::Viewport::get_texture"),
    (0x90, 0xA0, 0xB0, "ViewportTexture", "::Texture2D::get_image"),
    (0xD4, 0xE4, 0xEC, "Image", SIZE),
)


class VideoViews(Static):
    def expect(self, pc, *instructions):
        for text in instructions:
            eq(" ".join(self.code[pc]).strip(), text, f"instruction {pc:#x}")
            pc += 4

    def target(self, pc, suffix):
        op, arg = self.code[pc]
        eq(op, "bl", f"call {pc:#x}")
        dest = imm(arg)
        name = self.names.get(dest, "")
        if not name.endswith(suffix):
            raise ValueError(f"callee {pc:#x}: expected {suffix}, got {name}")
        return dest

    def command(self, key, pc):
        # The comparison uses four half-words for the first eight bytes.
        # The tail is one byte (clip) or a 32-bit word (summary).
        clip = key == "save_clip"
        b = key.encode("ascii")
        words = unpack("<6H", b.ljust(12, b"\0"))
        self.expect(
            pc,
            f"mov x10, #{words[0]:#x}",
            "ldr x8, [x21]",
            "ldrb w9, [x21, #8]" if clip else "ldr w9, [x21, #8]",
            *(f"movk x10, #{words[i]:#x}, lsl #{16 * i}" for i in range(1, 4)),
            "cmp x8, x10",
            f"mov w8, #{words[4]:#x}",
        )
        if not clip:
            self.expect(pc + 32, f"movk w8, #{words[5]:#x}, lsl #16")
        self.expect(
            pc + (32 if clip else 36),
            "ccmp w9, w8, #0, eq",
            "b.ne #0x3a82ec" if clip else "b.eq #0x3a9a08",
        )

    def screen(self, pc, offset_reg):
        eq(self.rd(address(self.code, pc, "x1"), 10), b"PlayScreen", "map key")
        self.expect(pc + 8, f"add x0, x19, x{offset_reg}", "mov w2, #0xa")
        return self.target(pc + 16, LOOKUP)

    def receiver(self, literal, call, name):
        eq(self.rd(address(self.code, literal, "x1"), 10), b"upcast_ref", "cast")
        check = self.target(call, "::RawGd<T>::check_rtti")
        # nm gives every specialization the same name. Disambiguate by
        # following its own class_id call, not the base getter's class.
        (size,) = [n for p, n, _ in self.text if p == check]
        body = {
            p: (op, arg)
            for p, _, op, arg in self.cs.disasm_lite(self.rd(check, size), check)
        }
        eq(len(body) * 4, size, "RTTI body length")
        (site,) = self.calls(body, "GodotClass>::class_id")
        ident = imm(body[site][1])
        suffix = f"::{name} as godot_core::obj::traits::GodotClass>::class_id"
        eq(self.names[ident].endswith(suffix), True, f"receiver {call:#x}")
        return f"{name} {check:#x}->{ident:#x}"

    def unwrap(self, pc, key, index):
        texture = index == 1
        branch = pc + (8 if texture else 12)
        fail = imm(self.code[branch][1])
        if texture:
            self.expect(pc + 4, "ldr w8, [sp, #0x1590]", f"tbz w8, #0, #{fail:#x}")
        else:
            self.expect(
                pc + 4, "ldr x8, [sp, #0x1590]", "cmp x8, #1", f"b.ne #{fail:#x}"
            )
        self.expect(branch + 4, "ldr x8, [sp, #0x1598]", "ldr x9, [sp, #0x15a0]")
        self.target(fail + 8, "core::option::unwrap_failed")
        loc = address(self.code, fail, "x0")
        _, n, line, col = unpack("<QQII", self.rd(loc, 24))
        eq(self.rd(self.rel[loc], n), SOURCE, "Location file")
        eq((line, col), (LINES[key], COLUMNS[index]), "Linux site")
        return f"{branch:#x}->{fail:#x} via {loc:#x} at {line}:{col}"

    def setup(self, key, base):
        clip = key == "save_clip"
        reg = 8 if clip else 21
        self.expect(base, f"mov w{reg}, #0x1638")
        lookup = self.screen(base + 4, reg)
        self.expect(base + 0x18, "cbz x0, #0x3a973c")
        self.sites.append(f"{key} PlayScreen {base + 20:#x}->{lookup:#x}")

        # Follow the returned map entry, viewport, texture and image slots.
        self.expect(base + 0x24, "mov w2, #0xa", "mov x20, x0")
        self.expect(base + 0x34, "mov x0, x20")
        self.expect(
            base + 0x5C, "add x0, sp, #0x90", "mov w2, #0xa", "stp x8, x9, [sp, #0x90]"
        )
        self.expect(base + 0x70, "add x0, sp, #0x90")
        self.expect(base + 0x8C, "stp x8, x9, [x29, #-0x70]")
        self.expect(base + 0x98, "sub x0, x29, #0x70", "mov w2, #0xa")
        self.expect(base + 0xA8, "sub x0, x29, #0x70")
        self.expect(base + 0xC8, "stp x8, x9, [x29, #-0x10]", "sub x0, x29, #0x70")
        self.target(base + 0xD0, DROP)
        self.expect(base + 0xDC, "sub x0, x29, #0x10", "mov w2, #0xa")
        self.expect(base + 0xE8, "sub x0, x29, #0x10")
        for i, (literal, cast, getter, name, method) in enumerate(GETTERS):
            receiver = self.receiver(base + literal, base + cast, name)
            pc = base + getter
            dest = self.target(pc, method)
            stop = ""
            if i < 3:
                self.expect(pc - 12, "add x8, sp, #1, lsl #12")
                self.expect(pc - 4, "add x8, x8, #0x590")
                stop = " unwrap " + self.unwrap(pc, key, i)
            self.sites.append(f"{receiver} {method} {pc:#x}->{dest:#x}{stop}")
        # No other getter between Image::get_size and the constructor.
        self.expect(
            base + 0xF0,
            "add x8, sp, #1, lsl #12",
            "mov w2, wzr" if clip else "mov w2, #1",
            "add x8, x8, #0x590",
        )
        writer = self.target(base + 0xFC, WRITER)
        self.sites.append(
            f"texture drop {base + 0xD0:#x} writer {base + 0xFC:#x}->{writer:#x} w2={int(not clip)}"
        )

    def preserved(self, reg, start, end):
        # Calls preserve x19-x28 under AAPCS64. Check caller instructions too.
        decoder = self.cs
        decoder.detail = True
        try:
            for ins in decoder.disasm(self.rd(start, end - start), start):
                _, written = ins.regs_access()
                names = {ins.reg_name(i) for i in written}
                eq(names.isdisjoint({f"x{reg}", f"w{reg}"}), True, f"preserve x{reg}")
        finally:
            decoder.detail = False

    def redraw(self):
        # The clip path keeps the first screen in x20. Summary looks it up
        # again after disabling the replay buttons, reusing the offset in x21.
        self.preserved(20, 0x3A7B4C, 0x3A7C90)
        self.preserved(21, 0x3A9B1C, 0x3A9CF0)
        self.screen(0x3A9CE8, 21)
        self.sites.append("save_summary PlayScreen again 0x3a9cf8")
        self.expect(0x3A9CFC, "mov x20, x0", "cbz x0, #0x3a9d20")
        for base, stop, lookups in (
            (0x3A7B20, 0x3A7C90, [0x3A7B34]),
            (0x3A9B18, 0x3A9D1C, [0x3A9B2C, 0x3A9CF8]),
        ):
            window = {p: row for p, row in self.code.items() if base <= p <= stop}
            eq(self.calls(window, LOOKUP), lookups, "screen lookups")
            disable = self.call(
                window, "::GraphwarPlayScreenControl::disable_replay_buttons"
            )
            eq(
                base + 0xFC < disable < (lookups[1] if len(lookups) > 1 else stop),
                True,
                "disable before redraw",
            )
            self.expect(stop - 16, "mov x0, x20", "mov w2, #0xa")
            self.receiver(stop - 24, stop - 8, "CanvasItem")
            self.expect(stop - 4, "mov x0, x20")
            self.target(stop, REDRAW)
            self.sites.append(f"redraw {stop:#x} lookups {len(lookups)}")

    def release(self):
        # The only direct RawGd drops on these paths are the two temporaries
        # and the common image drop. A failed unwrap does not reach this tail.
        for lo, hi, expected in (
            (0x3A7BE8, 0x3A7D78, [0x3A7BF0]),
            (0x3A9BE0, 0x3A9D7C, [0x3A9BE8]),
            (0x3AA1B4, 0x3AA240, []),
            (0x3A9FC0, 0x3AA014, [0x3AA010]),
        ):
            window = {p: row for p, row in self.code.items() if lo <= p <= hi}
            eq(self.calls(window, DROP), expected, "direct drops")
        for base in (0x3A7D2C, 0x3A9D44):
            self.expect(base, "ldr x21, [x19, #0x1668]", "ldr x8, [x21, #0x10]")
            self.expect(base + 16, "mov x9, #-1", "str x9, [x21, #0x10]")
        # Successful target selection, no checkpoint, and disconnected clip.
        self.expect(0x3A7D38, "ldr x8, [x21, #0x1f8]")
        self.expect(
            0x3A7D44,
            "cbz x8, #0x3aa008",
        )
        self.target(0x3A7D6C, "::GraphwarBackend::get_next_clip_checkpoint")
        self.expect(
            0x3A7D70, "tbz w0, #0, #0x3aa1b4", "str w1, [x19, #0x16fc]", "b #0x3aa220"
        )
        self.expect(0x3AA1F4, "cbz x19, #0x3aa220")
        self.target(0x3AA210, "::GraphwarAudioControl::set_hidden_muted")
        self.expect(0x3AA230, "b.ne #0x3aa000")
        self.target(0x3AA23C, "::drop_slow")
        self.expect(0x3AA240, "b #0x3aa000")
        self.expect(
            0x3A9D60, "b.eq #0x3a9fc0", "ldr x8, [x21, #0x68]", "cbz x8, #0x3a9fc0"
        )
        self.expect(0x3A9D78, "str w8, [x19, #0x16fc]", "b #0x3aa000")
        for site in (0x3A9FC4, 0x3AA1B8):
            self.target(site, "::GraphwarVideoWriter>>")
        self.expect(0x3A9FD4, "cbz x22, #0x3aa000")
        self.expect(0x3A9FFC, "strb wzr, [x25, #0x702]")
        self.expect(
            0x3AA000,
            "ldr x8, [x21, #0x10]",
            "add x8, x8, #1",
            "sub x0, x29, #0x10",
            "str x8, [x21, #0x10]",
        )
        drop = self.target(0x3AA010, DROP)
        self.expect(0x3AA014, "b #0x3a973c")
        self.expect(0x3A975C, "ret")
        self.sites.append(f"backend release 0x3aa00c image drop 0x3aa010->{drop:#x}")

    def audit(self):
        self.sites = []
        self.code = self.body(ROOT)
        eq(min(self.code), 0x3A6D48, "dispatcher")
        self.expect(0x3A6D7C, "mov x21, x1", "mov x19, x0")
        self.expect(0x3A6D88, "add x25, x0, #1, lsl #12")
        self.command("save_clip", 0x3A7AF8)
        self.command("save_summary", 0x3A7E00)
        self.expect(
            0x3A9A08,
            "movi v0.2s, #1",
            "mov w8, #1",
            "strb w8, [x25, #0x702]",
            "str d0, [x19, #0x15c8]",
        )
        self.target(0x3A9A44, "::Os::request_permissions")
        self.expect(0x3A9A48, "tbnz w0, #0, #0x3a9b18")
        self.target(0x3A9AEC, "::GraphwarLogger::log")
        self.expect(0x3A9B10, "mov w8, #1", "strb w8, [x25, #0x703]")
        self.setup("save_clip", 0x3A7B20)
        self.setup("save_summary", 0x3A9B18)
        eq(self.calls(self.code, SIZE), [0x3A7C0C, 0x3A9C04], "size reads")
        self.redraw()
        self.release()


def negative(ref):
    # Re-decode a private byte buffer on each run. No file is modified.
    original = ref.data
    ref.data = bytearray(original)
    try:
        for pc, old, new, label in (
            (0x3A7B14, 0x52800E08, 0x52800E28, "instruction 0x3a7b14"),
            (0x3A9A48, 0x37000680, 0x36000680, "instruction 0x3a9a48"),
            (0x3A7B20, 0x5282C708, 0x5282C728, "instruction 0x3a7b20"),
            (0x3A7B68, 0x54015721, 0x54015720, "instruction 0x3a7b68"),
            (0x3A9B98, 0x360050E8, 0x370050E8, "instruction 0x3a9b98"),
            (0x3A7BC0, 0x97FF700A, 0x97FF6ACD, "receiver 0x3a7bc0"),
            (0x3AA65C, 0x910C4000, 0x910CA000, "Linux site"),
            (0x17CEEA, 0x2F637273, 0x2F637274, "Location file"),
            (0x84B308, 573, 537, "Linux site"),
            (0x84B414, 83, 82, "Linux site"),
            (0x3A7BEC, 0xD101C3A0, 0xD10043A0, "instruction 0x3a7bec"),
            (0x3A9C04, 0x941047CC, 0x941047CB, "callee 0x3a9c04"),
            (0x3A9C0C, 0x52800022, 0x2A1F03E2, "instruction 0x3a9c0c"),
            (0x3A7C94, 0xF9401268, 0x94104FA8, "size reads"),
            (0x3A7C94, 0xF9401268, 0x97FFC1A6, "direct drops"),
            (0x3A7C4C, 0xF94B6675, 0xF94B6674, "preserve x20"),
            (0x3A9CF8, 0x9402F9B9, 0x97FF658B, "callee 0x3a9cf8"),
            (0x3A7D44, 0xB4011628, 0xB40115E8, "instruction 0x3a7d44"),
            (0x3AA010, 0x97FFB8C7, 0x97FF64C5, "direct drops"),
        ):
            eq(ref.rd(pc, 4), old.to_bytes(4, "little"), f"mutation site {pc:#x}")
            start = ref.offset(pc, 4)
            ref.data[start : start + 4] = new.to_bytes(4, "little")
            try:
                ref.audit()
            except ValueError as e:
                eq(str(e).split(":")[0], label, f"negative {pc:#x}")
                print(f"rejected {pc:#x} {label}")
            else:
                raise ValueError(f"accepted mutation at {pc:#x}")
            finally:
                ref.data[start : start + 4] = original[start : start + 4]
    finally:
        ref.data = original


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--reference", type=Path, default=REF)
    args = parser.parse_args()
    ref = VideoViews(args.reference.resolve(), True)
    ref.audit()
    print("reference", ref.digest)
    if args.trace:
        for site in ref.sites:
            print(site)
    for key, line in LINES.items():
        print(key, "unwrap", line, COLUMNS, "Image::get_size", 1)
    if args.negative:
        negative(ref)


if __name__ == "__main__":
    main()
