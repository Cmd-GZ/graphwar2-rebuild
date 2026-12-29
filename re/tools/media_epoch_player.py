"""Probe Android ARM64 and Windows GNU PNG clocks, after now().
The original stops at the success branch or unwrap_failed. Players perform
real string formatting until save_png or stop on entry to unwrap_failed.
Use unstripped player builds matching the selected source. Stack layouts
are specific to the two observed ordinary player profiles.
"""

import argparse
import hashlib
import subprocess
from pathlib import Path
from struct import pack, unpack

import media_epoch_cross as orig
from capstone import CS_OP_IMM
from crossarch_emu import A64, TRAP, TRAP_SZ
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as a
from unicorn import x86_const as x
from windows_machine import WindowsMachine
from windows_pe_check import load_dll


def image(path, arm):
    if arm:
        vm = A64(path)
    else:

        class Player(WindowsMachine):
            def specimen(self):
                return load_dll(path, expect_sha=False)

        vm = Player()
    symbols = {}
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", path], text=True
    ).splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1].lower() == "t":
            symbols[int(parts[0], 16)] = parts[2]
    (proc,) = [
        pc
        for pc, name in symbols.items()
        if name.endswith("INode>::process") and "::GraphwarRootNode " in name
    ]
    length = min(pc for pc in symbols if pc > proc) - proc
    code = orig.sites.instructions(arm, vm.rd(proc, length), proc)
    return vm, symbols, code


N = 1_000_000_000


def original(arm, times):
    if arm:
        tag, vm = "android", orig.AndroidOracle()
        now, dur, branch, panic, loc = 0x39CAE8, 0x39CB04, 0x39CB10, 0x836D90, 0x84B0A0
        clock, delta = 0x81194C, 0x8118FC
    else:
        tag, vm = "windows", WindowsMachine()
        now, dur, branch, panic, loc = (
            0x1801C5F46,
            0x1801C5F72,
            0x1801C5F7C,
            0x18135F6D0,
            0x1814EB508,
        )
        clock, delta = 0x1812FECB0, 0x1812FEB30
    code = {i.address: i for i in orig.sites.instructions(arm, vm.rd(now, 80), now)}
    assert orig.target(code[now], vm) == clock and orig.target(code[dur], vm) == delta
    assert code[branch].mnemonic == ("b.eq" if arm else "je")
    obs = {}
    for ns in times:
        result = orig.run(
            tag, vm, now + code[now].size, branch + code[branch].size, panic, ns
        )
        if result:
            assert result[1:] == (loc, (934, 104))
        obs[ns] = "unwrap" if result else ns // N
    print("original", tag, obs)
    return obs


def imports(vm, arm):
    if not arm:
        vm.memory_imports()
        return

    def invoke(uc, pc, *_):
        name = vm.imports[pc]
        assert name in {
            "malloc",
            "free",
            "realloc",
            "memcpy",
            "memset",
            "memmove",
            "posix_memalign",
        }, name
        val = vm._do_import(name)
        if val is not None:
            uc.reg_write(a.UC_ARM64_REG_X0, val)
        uc.reg_write(a.UC_ARM64_REG_PC, uc.reg_read(a.UC_ARM64_REG_LR))

    vm.uc.hook_add(UC_HOOK_CODE, invoke, begin=TRAP, end=TRAP + TRAP_SZ - 1)


def player(arm, path, expected, source, old):
    vm, syms, c = image(path, arm)
    data = vm.data if arm else vm.pe.data
    assert data == path.read_bytes()
    print("previous" if old else "candidate", hashlib.sha256(data).hexdigest())
    imports(vm, arm)
    calls = [i for i in c if i.mnemonic in ("bl", "call")]

    def name(i):
        return (
            syms.get(i.operands[0].imm, "") if i.operands[0].type == CS_OP_IMM else ""
        )

    (j,) = [
        j
        for j, i in enumerate(calls)
        if name(i) == "<std::time::SystemTime>::duration_since"
    ]
    mkdir, now, dur, fmt, save = calls[j - 2 : j + 3]
    assert name(mkdir).endswith("DirAccess>::make_dir_recursive_absolute::<&str>")
    assert name(now) == "<std::time::SystemTime>::now"
    assert name(fmt) == "alloc::fmt::format::format_inner"
    assert name(save).endswith("MediaCaptureHost>::save_png")
    (panic,) = [pc for pc, n in syms.items() if n == "core::result::unwrap_failed"]
    u = vm.uc
    pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP

    def observe(uc, addr, *_):
        if addr == dur.address + dur.size:
            returns.append(unpack("<QQI", vm.rd(result, 20)))
        elif addr == fmt.operands[0].imm:
            formats.append(addr)
        else:
            uc.emu_stop()

    for end in (
        panic,
        save.operands[0].imm,
        dur.address + dur.size,
        fmt.operands[0].imm,
    ):
        u.hook_add(UC_HOOK_CODE, observe, begin=end, end=end)
    # Derive the stack layout from mkdir's String arguments, independently
    # of the expected error behavior. Verify the saved return slot too.
    i = c.index(now)
    assert c[i - 1].address == mkdir.address
    if arm:
        args = c[i - 2]
        assert args.mnemonic == "ldp" and args.op_str.startswith("x0, x1, [sp, #")
        directory = args.operands[2].mem.disp - 8
        fp_off = {0x28: 0xC0, 0x30: 0xD0}[directory]
        assert c[6].op_str == f"x29, sp, #{fp_off:#x}"
        assert c[i + 3].op_str == "x8, x29, #0x38"
    else:
        pointer, length = c[i - 3 : i - 1]
        directory = pointer.operands[1].mem.disp - 8
        assert directory in (0xA0, 0xA8)
        for ins, reg, offset in ((pointer, "rcx", 8), (length, "rdx", 16)):
            assert ins.mnemonic == "mov"
            assert ins.op_str == f"{reg}, qword ptr [rsp + {directory + offset:#x}]"
        assert c[i + 3].op_str == "rcx, [rsp + 0x40]"
        if directory == 0xA0:
            assert any(
                j.mnemonic == "lea" and j.op_str == "rdi, [rsp + 0x60]" for j in c[:i]
            )
    print(
        "android" if arm else "windows",
        "process/mkdir/now/duration/format/save",
        *[hex(i.address) for i in (c[0], mkdir, now, dur, fmt, save)],
    )
    for ns, want in expected.items():
        sp = vm.alloc(0x8000) + 0x6000
        base = b"test"
        d = vm.alloc(len(base))
        vm.wr(d, base)
        vm.wr(sp + directory, pack("<3Q", len(base), d, len(base)))
        if arm:
            sec, frac = divmod(ns, N)
            u.reg_write(a.UC_ARM64_REG_SP, sp)
            u.reg_write(a.UC_ARM64_REG_X29, sp + fp_off)
            u.reg_write(a.UC_ARM64_REG_X0, sec % (1 << 64))
            u.reg_write(a.UC_ARM64_REG_X1, frac)
            result = sp + fp_off - 0x38
        else:
            assert ns % 100 == 0
            t = 116444736000000000 + ns // 100
            u.reg_write(x.UC_X86_REG_RSP, sp)
            u.reg_write(x.UC_X86_REG_RAX, t & 0xFFFFFFFF)
            u.reg_write(x.UC_X86_REG_RDX, t >> 32)
            if directory == 0xA0:
                u.reg_write(x.UC_X86_REG_RDI, sp + 0x60)
            result = sp + 0x40
        returns, formats = [], []
        u.emu_start(now.address + now.size, 0, count=20000)
        assert returns == [(int(ns < 0), *divmod(abs(ns), N))]
        failed = want == "unwrap" and not old
        assert (u.reg_read(pc) == panic) == failed, (
            "unexpected timestamp result",
            ns,
            formats,
        )
        if failed:
            assert not formats
            if arm:
                msg, n, err, _, loc = [
                    u.reg_read(a.UC_ARM64_REG_X0 + k) for k in range(5)
                ]
                ret = u.reg_read(a.UC_ARM64_REG_LR)
            else:
                msg, n, err = map(
                    u.reg_read, (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
                )
                loc, ret = vm.rq(sp + 0x20), vm.rq(sp - 8)
            assert len(orig.MSG) == n and vm.rd(msg, n) == orig.MSG
            assert unpack("<QI", vm.rd(err, 12)) == divmod(-ns, N)
            ptr, n, line, col = unpack("<QQII", vm.rd(loc, 24))
            assert vm.rd(ptr, n) == orig.sites.PATH
            assert (
                line > 0
                and col > 0
                and source[line - 1][col - 1 :].startswith("unwrap()")
            )
            assert "capture_time()" in source[line - 1]
            (site,) = [i for i in calls if i.address + i.size == ret]
            assert orig.target(site, vm) == panic
            print(" ", ns, "unwrap", hex(site.address), "loc", hex(loc), line, col)
        else:
            assert u.reg_read(pc) == save.operands[0].imm and formats == [
                fmt.operands[0].imm
            ]
            if arm:
                ptr, n = map(u.reg_read, (a.UC_ARM64_REG_X2, a.UC_ARM64_REG_X3))
                ret = u.reg_read(a.UC_ARM64_REG_LR)
            else:
                ptr, n = map(u.reg_read, (x.UC_X86_REG_R8, x.UC_X86_REG_R9))
                ret = vm.rq(sp - 8)
            assert ret == save.address + save.size
            assert n < 128
            got = vm.rd(ptr, n)
            sec = 0 if want == "unwrap" else want
            assert got == base + f"/graphwar_{sec}.png".encode(), got
            print(" ", ns, "save_png", got)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--android", type=Path, required=True)
    parser.add_argument("--windows", type=Path, required=True)
    parser.add_argument("--previous-android", type=Path)
    parser.add_argument("--previous-windows", type=Path)
    parser.add_argument(
        "--source", type=Path, default=Path("src/graphwar_root_node.rs")
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    source = args.source.read_text(encoding="utf8").splitlines()
    for arm, current, previous in (
        (True, args.android, args.previous_android),
        (False, args.windows, args.previous_windows),
    ):
        step = 1 if arm else 100
        expected = original(arm, (-step, -N - step, 0, step, N - step, N))
        if previous:
            player(arm, previous, expected, source, True)
        player(arm, current, expected, source, False)
    print("PASS Android and Windows PNG clocks, six inputs per image")


if __name__ == "__main__":
    main()
