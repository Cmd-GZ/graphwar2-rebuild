#!/usr/bin/env python3
"""Check the original Linux MP4 path consumption and macOS media call sites.

The Linux writer executes a real 32x32 RGBA encode and mux in Unicorn.
The file adapter is synthetic. The Mach-O checks are static local instruction
checks only. They do not exercise a macOS process or imply a full-path match.
"""

import argparse

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, Cs
from capstone.arm64_const import ARM64_OP_IMM
from capstone.x86_const import X86_OP_IMM, X86_REG_RIP

from macos_symbols import Mach, slices
from player_machine import DI, SI, DX, SP
from video_writer_oracle import Writer

PROCESS = "<graphwarrust::graphwar_root_node::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process"
PANEL = "<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>::"
WRITER = "graphwarrust::graphwar_video_writer::GraphwarVideoWriter"


def writer():
    for kind, message in (
        (None, None),
        ("open", "ERR_FILE_CANT_OPEN"),
        ("write", "ERR_FILE_CANT_WRITE"),
    ):
        w = Writer()
        observed = []

        def path(u, pc):
            slot = u.reg_read(SI)
            p, n = w.rq(slot + 8), w.rq(slot + 16)
            assert w.rq(slot) == n == 9 and w.rd(p, n) == b"/test.mp4"
            observed.append((pc, p))

        def cleanup(u, pc):
            if observed and u.reg_read(DI) == observed[0][1]:
                observed.append(
                    (pc, u.reg_read(DI), u.reg_read(SI), u.reg_read(DX), w.rq(u.reg_read(SP)))
                )

        w.trace(0x4F0610, path)
        w.trace(0x3EAFF0, path)
        assert w.rq(0x9BA5A0) == 0x528070
        w.trace(0x528070, cleanup)
        row = w.run_case("path", 32, 32, [5], error=kind)
        assert row["error"] == message
        p = observed[0][1]
        assert observed == [(0x4F0610, p), (0x3EAFF0, p), (0x528070, p, 9, 1, 0x4F0A93)], observed
        print("Linux", kind or "ok", "writer -> FileAccess -> free(9, 1) at 0x4f0a8d")


def mac(name, buf):
    arm = name == "arm64"
    m = Mach(name, buf, extra_crates=(b"String", b"format", b"Instant", b"RichTextLabel"))
    d = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    d.detail = True
    start = m.one(PROCESS)
    code = list(d.disasm(m.span(start), start))
    sites = {i.address: n for n, i in enumerate(code)}

    def call(pc, symbol):
        j = sites[pc]
        i = code[j]
        assert i.mnemonic == ("bl" if arm else "call")
        assert i.operands[0].type == (ARM64_OP_IMM if arm else X86_OP_IMM)
        assert i.operands[0].imm in m.names[symbol], (name, hex(pc), symbol)
        return j

    # PNG, summary MP4, clip MP4. Check distinct site identities, not a linear trace.
    rows = (
        (
            (0x16F034, 0x16F040, 0, 0x16EFBC, 0x16F00C, 0x16F018, 0x16F0D8, 0x16F100),
            (0x170E6C, 0x170E7C, 0x171140, 0x171168, 0x1711C0, 0x1711CC, 0x171640, 0x171664),
            (0x17025C, 0x17026C, 0x170544, 0x170584, 0x1705DC, 0x1705E8, 0x170670, 0x170694),
        )
        if arm
        else (
            (0x12DDFB, 0x12DE0B, 0, 0x12DD62, 0x12DDC5, 0x12DDD5, 0x12DE6F, 0x12DEA4),
            (0x1302E6, 0x1302F6, 0x1306A7, 0x1306DE, 0x130740, 0x130755, 0x130C4C, 0x130C80),
            (0x12F22D, 0x12F23D, 0x12F5E0, 0x12F62E, 0x12F68C, 0x12F6A1, 0x12F75D, 0x12F78D),
        )
    )
    for label, (clone, consume, drop, clear, fmt, show, add, enable) in zip(
        ("PNG", "summary", "clip"), rows
    ):
        j = call(clone, "<alloc::string::String as core::clone::Clone>::clone")
        k = call(consume, f"<{WRITER}>::write_video" if drop else PANEL + "append_debug_text")
        assert k - j in (3, 4)
        out = "x8, sp, #0x230" if arm else "rdi, [rbp - 0x110]"
        arg = "x1, sp, #0x230" if arm else "rsi, [rbp - 0x110]"
        assert out in [i.op_str for i in code[j - 3 : j]]
        assert arg in [i.op_str for i in code[j + 1 : k]]
        if drop:
            call(drop, f"core::ptr::drop_glue::<core::option::Option<{WRITER}>>")
        call(
            clear,
            "<godot_core::gen::classes::rich_text_label::re_export::RichTextLabel>::clear"
            if label == "clip"
            else PANEL + "clear_state",
        )
        j = call(fmt, "alloc::fmt::format::format_inner")
        k = call(show, PANEL + "append_debug_text")
        assert 0 < k - j <= 5 and arg in [i.op_str for i in code[j + 1 : k]]
        if arm:
            assert code[j - 11].op_str == "x8, #-1" and code[j - 10].op_str == "x8, [x20, #0x10]"
            page, offset = code[j - 4 : j - 2]
            assert page.mnemonic == "adrp" and page.op_str.startswith("x0, #")
            assert offset.mnemonic == "add" and offset.op_str.startswith("x0, x0, #")
            p = page.operands[1].imm + offset.operands[2].imm
        else:
            assert "qword ptr [r14 + 0x10], 0xffffffffffffffff" in [
                i.op_str for i in code[j - 10 : j]
            ]
            ptr = code[j - 3]
            assert (
                ptr.mnemonic == "lea"
                and ptr.op_str.startswith("rsi, ")
                and ptr.operands[1].mem.base == X86_REG_RIP
            )
            p = ptr.address + ptr.size + ptr.operands[1].mem.disp
        prefix = b"\x12Error saving clip " if drop else b"\x13Error saving image "
        assert m.data[p : p + len(prefix)] == prefix
        j = call(add, "<std::time::Instant as core::ops::arith::Add<core::time::Duration>>::add")
        call(code[j - (5 if arm else 6)].address, "<std::time::Instant>::now")
        if arm:
            assert [i.op_str for i in code[j - 2 : j]] == ["w2, #3", "w3, #0"]
        else:
            assert [i.op_str for i in code[j - 3 : j]] == ["edx, 3", "rdi, rax", "ecx, ecx"]
        assert [i.op_str for i in code[j + 1 : j + 3]] == (
            ["x0, [x19, #0x15d0]", "w1, [x19, #0x15d8]"]
            if arm
            else ["qword ptr [rbx + 0x15d0], rax", "dword ptr [rbx + 0x15d8], edx"]
        )
        call(enable, PANEL + "enable_replay_buttons")
        print(name, label, "clone", hex(clone), "error", hex(fmt), "add", hex(add))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    if not __debug__:
        ap.error("run without -O")
    ap.parse_args()
    writer()
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for name, buf in images.items():
        mac(name, buf)


if __name__ == "__main__":
    main()
