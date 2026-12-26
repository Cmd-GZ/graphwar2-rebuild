#!/usr/bin/env python3
"""Recheck standard-library instances implicated by the M6 review.

--check executes the original Linux code with in-memory operands. Optional
--rustc PATH also compares compiler-emitted bodies from a small local crate.
It never loads the resulting shared objects into the host.
"""
import argparse
from pathlib import Path
import struct
import subprocess
import tempfile

from unicorn import x86_const as reg

from campaign_params import Elf
from v2_task_d12_calls import LinuxElf, MiniEmu, REPO_ROOT, check

ASCII = (0x6b4480, 0x6b8700, 0x6db1a0)
# Wrapper start, count test and tail transfer in the same order as ASCII.
WRAPPERS = ((0x6b4af0, 0x6b4b02, 0x6b4b0b),
            (0x6b8b00, 0x6b8b33, 0x6b8b3d),
            (0x6dbc00, 0x6dbc0d, 0x6dbc19))
DROP_REF = (0x509340, 0x5908b0, 0x6ddcf0)
REF_CONTROLS = (0x43c3c0, 0x45f160, 0x4da5d0)
KIND = (0x3d0930, 0x535100, 0x81bbb0)
DROP = (0x538d30, 0x53b540, 0x59c010, 0x670ff0, 0x6d18b0, 0x6d7310, 0x81bd20)
TRIM = (0x590c70, 0x67e9c0, 0x6dab80)
SORT, FLOOR = 0x6ab3b0, 0x9302b0
# Keep wrappers distinct to elicit an out-of-line chunks::<16> instance.
SAMPLE = r"""
macro_rules! variants {
    ($($name:ident $n:literal),+) => {$(
        #[unsafe(no_mangle)]
        pub fn $name(a: &[u8], b: &[u8]) -> usize {
            if a.eq_ignore_ascii_case(b) { $n } else { 0 }
        }
    )+};
}
variants!(t1 1, t2 2, t3 3, t4 4);
use std::io::{Error, ErrorKind};
use std::collections::hash_map::RandomState;
use std::hash::BuildHasher;
#[unsafe(no_mangle)] pub fn kind_ref(e: &Error) -> ErrorKind { e.kind() }
#[unsafe(no_mangle)] pub fn consume(_: Error) {}
#[unsafe(no_mangle)] pub fn trim(a: &str) -> &str { a.trim() }
#[unsafe(no_mangle)] pub fn ref_str(s: &RandomState, t: &str) -> u64 { s.hash_one(t) }
#[unsafe(no_mangle)] pub fn ref_string(s: &RandomState, t: &String) -> u64 { s.hash_one(t) }
#[unsafe(no_mangle)] pub fn sort(a: &mut [(u8, char)]) { a.sort_by_key(|e| e.0) }
#[unsafe(no_mangle)] pub fn kind_move(e: Error) -> ErrorKind { e.kind() }
"""
# Compile separately. Mixing both ABIs changes which helper is outlined.
REF_SAMPLE = r"""
use std::io::Error;
#[unsafe(no_mangle)] pub unsafe fn drop_ref(e: &mut Error) {
    unsafe { std::ptr::drop_in_place(e) }
}
#[unsafe(no_mangle)] pub unsafe fn drop_callback(e: &mut Option<Box<dyn FnOnce() + Send>>) {
    unsafe { std::ptr::drop_in_place(e) }
}
"""
SYMBOLS = {
    "<[u8]>::eq_ignore_ascii_case_chunks::<16>": ASCII,
    "<std::io::error::Error>::kind": KIND,
    "core::ptr::drop_in_place::<std::io::error::Error>": DROP,
    "floor": (FLOOR,),
    "trim": TRIM,
    "ref_str": (0x53c350,),
    "ref_string": (0x53c1e0,),
}
INSERT = "core::slice::sort::shared::smallsort::insertion_sort_shift_left::<(u8, char),"


def image(elf, start, raw):
    """Keep all bytes except rel32 external calls/jumps and RIP displacements."""
    data = bytearray(raw)
    refs = []
    consumed = 0
    for i in elf.md.disasm(raw, start):
        consumed += i.size
        dst = elf.rip_target(i)
        if dst is not None:
            # A 0x66 prefix can make Capstone report a *two*-byte disp_size.
            # Check all four bytes against the decoded target before masking.
            pos = i.disp_offset
            refs.append(dst)
        elif i.mnemonic in ("call", "jmp") and i.op_str.startswith("0x"):
            dst = int(i.op_str, 16)
            if start <= dst < start + len(raw):
                continue
            check(i.imm_size == 4, f"unexpected external branch at {i.address:#x}")
            pos = i.imm_offset
        else:
            continue
        off = i.address - start + pos
        delta, = struct.unpack_from("<i", raw, off)
        check(i.address + i.size + delta == dst and pos > 0 and pos + 4 <= i.size,
              f"bad rel32 at {i.address:#x}")
        data[off:off+4] = bytes(4)
    check(consumed == len(raw), f"incomplete decode {start:#x}")
    return bytes(data), refs


def original(elf, addr):
    return image(elf, addr, elf.rd(addr, elf.fde_map[addr] - addr))


def compare_compile(elf, rustc):
    def output(*args):
        return subprocess.check_output(args, text=True)

    version = output(rustc, "-vV").splitlines()
    check("commit-hash: ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96" in version and
          "host: x86_64-unknown-linux-gnu" in version, "expected rustc 1.96.0 Linux x86_64")
    lib, = Path(output(rustc, "--print", "target-libdir").strip()).glob("libcompiler_builtins-*.rlib")
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, so = (Path(tmp) / ("sample." + ext) for ext in ("rs", "o", "so"))
        for opt, source, cases in ((3, SAMPLE, SYMBOLS), (1, SAMPLE, {INSERT: (SORT,)}),
                                   (3, REF_SAMPLE, {"drop_ref": DROP_REF + REF_CONTROLS})):
            src.write_text(source)
            subprocess.run([rustc, "--crate-type=lib", f"-Copt-level={opt}", "-Csymbol-mangling-version=v0",
                            "--emit=obj", src, "-o", obj], check=True)
            subprocess.run(["ld", "-shared", "-o", so, obj, "-u", "floor", "-u", "trunc", lib], check=True)
            objelf = Elf(so.read_bytes())
            symbols = {}
            for line in output("nm", "-S", "-C", "--defined-only", so).splitlines():
                fields = line.split(None, 3)
                if len(fields) != 4 or fields[2] not in ("t", "T", "W", "w"):
                    continue
                a, n, _, name = fields
                if name.startswith(INSERT):
                    name = INSERT
                if name in cases or name in ("trunc", "drop_callback"):
                    at, length = int(a, 16), int(n, 16)
                    index = objelf.va2off(at)
                    check(name not in symbols and index is not None, f"ambiguous symbol: {name}")
                    symbols[name] = image(elf, at, objelf.d[index:index+length])
            for name, group in cases.items():
                ref, sites = symbols[name]
                for va in group:
                    raw, refs = original(elf, va)
                    check(raw == ref and len(sites) == len(refs), f"{va:#x} != {name}")
                    if va in ASCII or va == FLOOR:
                        width = 16 if va in ASCII else 8
                        for p, q in zip(refs, sites):
                            off = objelf.va2off(q)
                            check(elf.rd(p, width) == objelf.d[off:off+width], f"{va:#x}: literal")
                print(f"rustc -Copt-level={opt}: {len(group)} x {len(ref)} B {name.rstrip(',')}")
            check(symbols["trunc"][0] != original(elf, FLOOR)[0], "trunc negative control")
            if "drop_ref" in cases:
                other = symbols["drop_callback"][0]
                check(len(other) == 96 and other != symbols["drop_ref"][0], "callback control")


def ascii_cases(emu):
    uc = emu.uc
    p, q = emu.alloc(80) + 1, emu.alloc(80) + 3
    v, w, scheme = emu.alloc(24), emu.alloc(24), emu.alloc(32)
    uc.mem_write(scheme, struct.pack("<4Q", 2, v, 2, w))
    for a, b in ((b"", b""), (b"X", b"Y"), (b"A"*15, b"a"*15), (b"A"*16, b"A"*17),
                 (b"x"*17, b"X"*17), (b"x"*17, b"X"*16+b"!")):
        uc.mem_write(p, a)
        uc.mem_write(q, b)
        uc.mem_write(v, struct.pack("<3Q", len(a), p, len(a)))
        uc.mem_write(w, struct.pack("<3Q", len(b), q, len(b)))
        for addr, args in ((0x6b4af0, (v, w)), (0x6b8b00, (scheme, scheme+16)), (0x6dbc00, (v, q, len(b)))):
            check(emu.call(addr, args)[0] & 255 == (a.lower() == b.lower()), f"{addr:#x} wrapper")
    for addr in ASCII:
        for n in (16, 17, 31, 32, 33, 47, 63, 64):
            uc.mem_write(p, b"A" * n)
            for pos in range(n + 1):
                uc.mem_write(q, b"a" * pos + (b"!" + b"a" * (n-pos-1) if pos < n else b""))
                check(emu.call(addr, (p, n, q, n))[0] & 255 == (pos == n), f"{addr:#x}: {n}/{pos}")
        for k in range(256):
            lhs, rhs = bytes([k])*16, bytes([k ^ 32])*16
            uc.mem_write(p, lhs)
            uc.mem_write(q, rhs)
            check(emu.call(addr, (p, 16, q, 16))[0] & 255 == (lhs.lower() == rhs.lower()),
                  f"{addr:#x}: byte {k}")
        # Outside the helper's contract. Only the three callers handle short input.
        uc.mem_write(p, b"X")
        uc.mem_write(q, b"Y")
        check(emu.call(addr, (p, 1, q, 1))[0] & 255 == 1, "short-input control")


def io_cases(emu):
    uc = emu.uc
    cell = emu.alloc(24)
    uc.mem_write(cell+16, b"\x0b")
    for addr in KIND:
        for x, y in ((cell, 11), (cell+1, 11), ((2<<32)|2, 0), ((11<<32)|2, 13), ((98<<32)|2, 8),
                     ((4<<32)|2, 35), ((150<<32)|2, 41), ((6<<32)|3, 6), ((100<<32)|3, 42)):
            check(emu.call(addr, (x,))[0] & 255 == y, f"{addr:#x} kind {x}")
    payload, vt = emu.alloc(32), emu.alloc(24)
    uc.mem_write(vt, struct.pack("<3Q", 0, 32, 8))
    uc.mem_write(cell, struct.pack("<3Q", payload, vt, 11))
    released = []
    regs = reg.UC_X86_REG_RDI, reg.UC_X86_REG_RSI, reg.UC_X86_REG_RDX
    emu.hooks[0x528070] = lambda u: released.append(tuple(u.reg_read(r) for r in regs))
    for addr in DROP:
        for tag in (0, 2, 3, 1):
            released.clear()
            emu.call(addr, (cell+tag,))
            expected = [(payload, 32, 8), (cell, 24, 8)] if tag == 1 else []
            check(released == expected, f"{addr:#x}: tag={tag}")
    del emu.hooks[0x528070]


def run(elf):
    for a, (caller, guard, tail) in zip(ASCII, WRAPPERS, strict=True):
        ops = {i.address: (i.mnemonic, i.op_str) for i in elf.disasm_fde(caller)}
        check(ops[guard] == ("cmp", "rcx, 0xf") and ops[guard+4][0] == "jbe"
              and tail < int(ops[guard+4][1], 16) < elf.fde_map[caller]
              and ops[tail] == ("jmp", hex(a)), f"{caller:#x}: short input branch and tail call")
    for a in DROP_REF + REF_CONTROLS:
        check(original(elf, a) == original(elf, REF_CONTROLS[0])
              and elf.callees_of(a) == {0x528070, 0x94b340}, f"{a:#x}: Error drop by reference")
    emu = MiniEmu(elf)
    ascii_cases(emu)
    io_cases(emu)
    ptr = emu.alloc(128)
    for addr in TRIM:
        for text in ("", " \r\n", "\u2003\r alpha β\t\u00a0", "\u200b X \u200b", "\x1c"):
            value = text.encode()
            emu.uc.mem_write(ptr, value)
            index, length = emu.call(addr, (ptr, len(value)))
            # U+001C is not whitespace under Rust's char::is_whitespace.
            stripped = text.strip() if text != "\x1c" else text
            out = stripped.encode()
            check((index-ptr, length) == (value.index(out), len(out)), f"{addr:#x} trim")
    pairs = [(1, 65), (4, 66), (4, 67), (0, 68), (1, 69), (3, 70)]
    def pack(ps):
        return b"".join(struct.pack("<B3xI", *x) for x in ps)

    emu.uc.mem_write(ptr, pack(pairs))
    emu.call(SORT, (ptr, len(pairs), 2))
    check(emu.uc.mem_read(ptr, len(pairs)*8) == pack(sorted(pairs, key=lambda x: x[0])), "stable sort")
    for x, y in ((-1.25, -2.), (-0.25, -1.), (2.7, 2.), (0., 0.), (-0., -0.), (2.**53, 2.**53),
                 (-5e-324, -1.), (float("inf"), float("inf"))):
        emu.uc.reg_write(reg.UC_X86_REG_XMM0, int.from_bytes(struct.pack("<d", x), "little"))
        emu.call(FLOOR)
        check(emu.uc.reg_read(reg.UC_X86_REG_XMM0) & ((1<<64)-1) ==
              int.from_bytes(struct.pack("<d", y), "little"), f"floor {x}")
    check(elf.rel[0x9bb280] == FLOOR and FLOOR in elf.callees_of(0x3f11e0), "draw_circle -> floor")
    for group in SYMBOLS.values():
        check(len({original(elf, a)[0] for a in group}) == 1, f"body mismatch {group}")
    for addr in ASCII:
        _, refs = original(elf, addr)
        check([elf.rd(p, 16) for p in refs] == [bytes([x])*16 for x in (191, 25, 32)]*2,
              f"{addr:#x}: expected six vector loads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rustc", type=Path, help="optional Linux x86-64 rustc 1.96.0")
    parser.add_argument("--check", required=True, action="store_true")
    args = parser.parse_args()
    elf = LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so")
    run(elf)
    if args.rustc:
        compare_compile(elf, args.rustc)
    print("OK: Linux byte comparisons, error tags, trimming, insertion and rounding")
