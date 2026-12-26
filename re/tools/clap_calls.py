#!/usr/bin/env python3
"""Revisit the three v3 E_clap unknowns using the shipped Linux and Intel Mac code.

Only original machine code, symbol tables and optional local crate sources
are inputs. All heap pointers and the terminal sink live inside Unicorn.
"""
import argparse
import hashlib
import math
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX,
    UC_X86_REG_XMM0 as XMM, UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8,
)

from teamwork_io import Guest, Mismatch, expect, put, word
from v2_task_d12_calls import LinuxElf, REPO_ROOT, check
from v3_gap_b5_game_server import MachO64

MAC = REPO_ROOT / ".reference/macos/libgraphwarrust-x86_64.dylib"
MAC_SHA = "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6"
SOURCES = {
    "clap_builder-4.5.11/src/error/mod.rs": "d79c0e5843d65f84b6127d89dfea6d7df603552dc05e85d2f7bfe816093b107e",
    "clap_builder-4.5.11/src/error/format.rs": "ceeb91bd91f58785e803f871573280bb1539f653292a28976887a91bb1188243",
    "clap_builder-4.5.11/src/output/fmt.rs": "d35009cc66b455fad4ad6edfe22d201187985a7bd68615d37d29873b36666dd4",
    "clap_builder-4.5.11/src/builder/command.rs": "1037932af2abee53aab857d609ca91ae33c3960816ee765ebf23817aa325634a",
    "clap_builder-4.5.11/src/parser/features/suggestions.rs": "832b62f927f9f4ffb95abdcef09c8b675045aab0b5471bae484e5d07f18f7621",
    "strsim-0.11.1/src/lib.rs": "6f0b31f95526ccc0a88ed788b6be9b929bd8ee32fd0c3f38b0399cb7e63954e3",
}
MESSAGE = "<clap_builder::error::Message>::formatted"
CONTENT = "<clap_builder::output::fmt::Colorizer>::with_content"
MAP = ("core::iter::adapters::map::Map<core::slice::iter::Iter<(clap_builder::builder::str::Str, bool)>, "
       "<clap_builder::builder::command::Command>::get_all_aliases::{closure#0}>")
CHAIN = f"core::iter::adapters::chain::Chain<core::iter::sources::once::Once<&str>, {MAP}>"
FOLD = " as core::iter::traits::iterator::Iterator>::try_fold"


def static(elf, mac):
    sites = {}
    for va, size in ((0x860020, 64), (0x860060, 81), (0x884a40, 317)):
        expect(elf.fde_of(va), (va, va + size), f"FDE {va:#x}")
    for addr, name in (
        (0x105880, "<clap_builder::error::Error>::print"),
        (0x105cd0, "<clap_builder::error::Error as core::fmt::Display>::fmt"),
        (0x4e5020, "<clap_builder::error::Message>::format"),  # distinct mutating method
        (0x4e5230, MESSAGE), (0x4e4fc0, CONTENT),
        (0x4e5280, "<clap_builder::output::fmt::Colorizer>::print"),
        (0x4cf1c0, "clap_builder::error::format::format_error_message"),
        (0x4e5dc0, "strsim::jaro"),
        (0x4e5780, "strsim::generic_jaro::<strsim::StringWrapper, strsim::StringWrapper, char, char>"),
    ):
        expect(mac.by_addr[addr], [name], f"Mac name {addr:#x}")
    for addr, ty in ((0x4c0560, MAP), (0x4c8e50, CHAIN)):
        name, = mac.by_addr[addr]
        check(name.startswith(f"<{ty}{FOLD}::<") and
              "clap_builder::parser::features::suggestions::did_you_mean<" in name and
              "<clap_builder::builder::command::Command>::all_subcommand_names::{closure#0}" in name and
              "Iterator::find::check" in name, f"Mac alias iterator {addr:#x}")
    # Pin direct branches, GOT calls, and the Jaro pointer kept in r8.
    for fn in (0x105880, 0x105cd0, 0x4e5230, 0x4e4fc0, 0x4c0560, 0x4c8e50, 0x4e5dc0):
        sites.update({i.address: (i.mnemonic, i.op_str) for i in mac.disasm_sym(fn)})
    for pc, to in ((0x1058aa, 0x4e5230), (0x105d04, 0x4e5230), (0x10592b, 0x4e4fc0),
                   (0x105933, 0x4e5280), (0x4e5265, 0x4cf1c0), (0x4e4fe4, 0x1963d0),
                   (0x4c8f58, 0x4c0560), (0x4c8e9f, 0x4e5dc0), (0x4c05b0, 0x4e5dc0)):
        expect(sites[pc], ("call", hex(to)), f"Mac caller {pc:#x}")
    expect(sites[0x4e5dc5], ("jmp", "0x4e5780"), "Mac Jaro trampoline")
    sites = {}
    for fn in (0x3c30c1, 0x3b5290, 0x436e60, 0x43d760, 0x860020, 0x860060, 0x8656b0, 0x884a40, 0x8852b0):
        sites.update({i.address: i for i in elf.disasm_fde(fn)})
    for pc, to in ((0x3b5336, 0x436e60), (0x860056, 0x872ff0), (0x8657c1, 0x884a40)):
        expect((sites[pc].mnemonic, sites[pc].op_str), ("call", hex(to)), f"Linux caller {pc:#x}")
    for pc, slot, to in (
        (0x3c30c1, 0x9bac98, 0x3c2530),  # positive GOT control
        (0x436e8c, 0x9bb8b8, 0x860020), (0x43d78f, 0x9bb8b8, 0x860020),
        (0x436f17, 0x9bb8c0, 0x860060), (0x436f20, 0x9bb8c8, 0x8600c0),
        (0x86007f, 0x9ba5a0, 0x528070), (0x8656fc, 0x9befd8, 0x8852b0),
    ):
        expect((sites[pc].mnemonic, elf.rip_target(sites[pc]), elf.rel[slot]),
               ("call", slot, to), f"Linux slot {pc:#x}")
    for pc in (0x884a74, 0x884b23):
        expect((sites[pc].mnemonic, sites[pc].op_str.split(",")[0], elf.rip_target(sites[pc])),
               ("mov", "r8", 0x9befd8), "Jaro load")
    expect((sites[0x884a9a].mnemonic, sites[0x884a9a].op_str), ("call", "r8"), "Jaro register call")
    expect((sites[0x8852b0].mnemonic, sites[0x8852b0].op_str), ("jmp", "0x884bf0"), "Linux Jaro trampoline")
    expect({(line, col) for path, line, col in elf.fn_locations(0x884bf0)
            if path.endswith("/strsim-0.11.1/src/lib.rs")}, {(110, 43), (125, 55), (126, 17)}, "Jaro Location")
    for pc in (0x884aef, 0x884b16):
        expect((sites[pc].mnemonic, elf.rip_target(sites[pc])), ("ucomisd", 0x19fbb8), "threshold")
    expect(elf.rd(0x19fbb8, 8), struct.pack("<d", 0.7), "Linux threshold")
    off = mac.v2o(0x6d1fd0)
    expect(mac.data[off:off+8], struct.pack("<d", 0.7), "Mac threshold")


def block(g, data):
    addr = g.alloc(len(data) + 1)
    g.uc.mem_write(addr, data)
    return addr


def text(g, addr):
    return bytes(g.uc.mem_read(word(g, addr+8), word(g, addr+16)))


def niche(g):
    # These two builds use different Option/Result niches and Option<Color> tags.
    return (1 << 64) - 1 if g.mac else 1 << 63


def style(g):
    return (bytes([255 if g.mac else 3, 0, 0, 0]) * 3 + b"\0\0") * 7


def message(g):
    out, msg, styles = g.alloc(24), g.alloc(32), block(g, style(g))
    payload = "β: bad value".encode()
    for tag in (1, 0):
        p = block(g, payload)
        put(g, msg, tag, len(payload), p, len(payload))
        g.call(0x4e5230 if g.mac else 0x860020, (out, msg, styles))
        if tag == 1:
            expect((word(g, out), word(g, out+8)), (niche(g), msg+8), "borrowed message")
        else:
            expect(text(g, out), b"error: " + payload, "owned message")
            check(word(g, out+8) != p, "alias of raw string")
        expect(text(g, msg+8), payload, "input preserved")


def colorizer(g):
    out, old, new = g.alloc(32), g.alloc(32), g.alloc(24)
    release = []
    g.hooks[0x1963d0 if g.mac else 0x528070] = lambda u: release.append(tuple(u.reg_read(r) for r in (DI, SI, DX)))
    p, q = block(g, b"former"), block(g, b"new")
    for cap in (0, 6):
        release.clear()
        put(g, old, cap, p if cap else 1, cap, 0x0201)
        put(g, new, 3, q, 3)
        g.call(0x4e4fc0 if g.mac else 0x860060, (out, old, new))
        expect(struct.unpack("<4Q", g.uc.mem_read(out, 32)), (3, q, 3, 0x0201), "moved content")
        expect(release, [(p, 6, 1)] if cap else [], "old content release")


def printing(g):
    err, inner = g.alloc(8), g.alloc(256)
    put(g, err, inner)
    g.uc.mem_write(inner+0x78, style(g))
    calls = []

    def sink(u):
        obj = u.reg_read(DI)
        calls.append((text(g, obj), bytes(u.mem_read(obj+24, 2))))
        return 0

    g.hooks[0x4e5280 if g.mac else 0x8600c0] = sink
    for tag, kind, flags in ((0, 0, b"\x01\x02"), (1, 0, b"\x01\x02"), (1, 12, b"\x00\x01"),
                             (1, 13, b"\x01\x01"), (1, 14, b"\x00\x02")):
        calls.clear()
        put(g, inner, tag, 5, block(g, b"hello"), 5)
        g.uc.mem_write(inner + 0xdb, bytes([2, 1, kind]))
        ret, _ = g.call(0x105880 if g.mac else 0x436e60, (err,))
        expect((ret, calls), (0, [(b"hello" if tag else b"error: hello", flags)]), "Error::print")


def aliases(g):
    g.hooks[0x1963f0 if g.mac else 0x528090] = lambda u: g.alloc(u.reg_read(DI))
    alias_fn, chain_fn = (0x4c0560, 0x4c8e50) if g.mac else (0x884a40, 0x8656b0)
    out, args, name, items, chain = (g.alloc(n) for n in (32, 16, 16, 72, 40))
    put(g, args, 0, name)
    calls = []
    hook = g.uc.hook_add(UC_HOOK_CODE, lambda u, a, n, _: calls.append(a), begin=alias_fn, end=alias_fn)
    value = (2/3 + 2/3 + 1)/3
    for hidden in (True, False):
        put(g, name, block(g, b"bar"), 3)
        put(g, items, block(g, b"xyz"), 3, hidden,
            block(g, b"baz"), 3, not hidden, block(g, b"bar"), 3, hidden)
        put(g, chain, 1, block(g, b"bar"), 3, items, items+72)
        calls.clear()
        for score, want, cursor, entries in (
                (1., b"bar", 0, 0), (value, b"baz", 48, 1), (1., b"bar", 72, 2), (None, None, 72, 3)):
            g.call(chain_fn, (out, chain, args))
            expect(len(calls), entries, "alias dispatch")
            expect(word(g, chain+24), items+cursor, "alias cursor")
            if want is None:
                expect(word(g, out+8), niche(g), "exhausted Chain")
            else:
                expect((word(g, out), text(g, out+8)), (bits(score), want), "first passing candidate")
                check(word(g, out+16) not in {word(g, items+i) for i in (0, 24, 48)}, "candidate alias")
    g.uc.hook_del(hook)

    # A matching two-byte character on both sides counts as a character, not bytes.
    put(g, name, block(g, "bβr".encode()), 4)
    put(g, items, block(g, "bβz".encode()), 4, 1)
    put(g, chain+24, items, items+24)
    g.call(alias_fn, (out, chain+24, args))
    expect((word(g, out), text(g, out+8)), (bits(value), "bβz".encode()), "Unicode candidate")


def bits(number):
    return struct.unpack("<Q", struct.pack("<d", number))[0]


def threshold(g):
    # Supply artificial scores only at the comparator boundary. aliases() runs the real Jaro.
    name, args, out, it, item = (g.alloc(n) for n in (16, 16, 32, 16, 24))
    put(g, name, block(g, b"a"), 1)
    put(g, args, 0, name)
    for data in (b"x", b""):
        put(g, item, block(g, data), len(data), 1)
        for x, yes in ((0.7, False), (math.nextafter(0.7, math.inf), True), (math.nan, False)):
            put(g, it, item, item + 24)
            g.hooks[0x4e5dc0 if g.mac else 0x8852b0] = lambda u: u.reg_write(XMM, bits(x))
            g.call(0x4c0560 if g.mac else 0x884a40, (out, it, args))
            expect(word(g, out+8), len(data) if yes else niche(g), "strict threshold")
            if yes:
                expect((word(g, out), text(g, out+8)), (bits(x), data), "passing candidate")


def output_streams(g):
    """Run the writer selection and error return with stdio replaced in memory."""
    printer, stdout, lock_fn, strip = ((0x4e5280, 0x55b300, 0x552150, 0x4e6210) if g.mac else
                                       (0x8600c0, 0x906700, 0x9025e0, 0x8856d0))
    builds = (0x4e0cb0, 0x4e0c00) if g.mac else (0x862730, 0x862690)
    raw = (0x565be0, 0x5669b0) if g.mac else (0x9106f0, 0x9112f0)
    lock, obj = g.alloc(32), g.alloc(32)
    counter = lock + (16 if g.mac else 12)
    data = b"\x1b[31m" + "例子".encode()
    put(g, obj, len(data), block(g, data), len(data))
    events = []

    def make(uc, stream):
        events.append(("new", stream, uc.reg_read(DX)))
        expect(uc.reg_read(SI), lock, "lock argument")
        writer = uc.reg_read(DI)
        put(g, writer, lock)
        tag = (255 if g.mac else 8) if direct else 0
        g.uc.mem_write(writer + 12, bytes([tag]))
        return writer

    def write(uc, channel):
        ptr, size = (CX, R8) if channel == "strip" else (SI, DX)
        events.append((channel, bytes(uc.mem_read(uc.reg_read(ptr), uc.reg_read(size)))))
        return status

    g.hooks.pop(printer, None)
    g.hooks[stdout] = lambda uc: 0
    g.hooks[lock_fn] = lambda uc: lock
    g.hooks[strip] = lambda uc: write(uc, "strip")
    for index in (0, 1):
        g.hooks[builds[index]] = lambda uc, i=index: make(uc, i)
        g.hooks[raw[index]] = lambda uc, i=index: write(uc, i)

    for stream in (0, 1):
        for choice, color in enumerate((0, 2, 3)):
            g.uc.mem_write(obj+24, bytes([stream, choice]))
            for direct in (False, True):
                for status in (0, 0x0000000d00000002):
                    events.clear()
                    g.uc.mem_write(counter, struct.pack("<I", 2))
                    result, _ = g.call(printer, (obj,))
                    expect(events, [("new", stream, color), (stream if direct else "strip", data)],
                           "selected writer")
                    expect(result, status, "writer status")
                    expect(bytes(g.uc.mem_read(counter, 4)), struct.pack("<I", 1), "released lock")


def negatives(elf):
    # Mutate only per-test emulator memory. Each control must fail for its intended reason.
    for pc, orig, bad, probe, prefix in (
        (0x860023, 0x75, 0x74, message, "borrowed message"),
        (0x8600a3, 0x18, 0x10, colorizer, "moved content"),
        (0x8600dc, 0x01, 0x00, output_streams, "selected writer"),
        (0x884af7, 0x77, 0x73, threshold, "strict threshold"),
        (0x884b1e, 0x77, 0x73, threshold, "strict threshold"),
    ):
        g = Guest(elf, False)
        expect(g.uc.mem_read(pc, 1)[0], orig, "original opcode or displacement")
        g.uc.mem_write(pc, bytes([bad]))
        try:
            probe(g)
        except Mismatch as exc:
            check(str(exc).startswith(prefix + ":"), str(exc))
        else:
            raise RuntimeError(f"missed control at {pc:#x}")


def verify(elf, sources=None):
    if sources:
        for file, digest in SOURCES.items():
            expect(hashlib.sha256((sources / file).read_bytes()).hexdigest(), digest, file)
    mac = MachO64(MAC, "x64")
    expect(hashlib.sha256(mac.data).hexdigest(), MAC_SHA, "macOS x64 image")
    static(elf, mac)
    for g in (Guest(elf, False), Guest(mac, True)):
        message(g)
        printing(g)
        output_streams(g)
        colorizer(g)
        aliases(g)
        threshold(g)
    negatives(elf)
    return {
        0x860020: ("na:other", "third-party", MESSAGE, 0x4e5230,
                   "0x436e8c/0x43d78f via 0x9bb8b8; tag 1 borrowed +8, raw 0x872ff0 -> owned"),
        0x860060: ("na:other", "third-party", CONTENT, 0x4e4fc0,
                   "0x436f17 via 0x9bb8c0 before 0x8600c0; release old, move 24 B, retain flags"),
        0x884a40: ("na:std-mono", "spec-iter", f"<{MAP}{FOLD} [clap did_you_mean]", 0x4c0560,
                   "0x8657c1; 24 B aliases, 0x9befd8 -> strsim::jaro, first score > 0.7"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--sources", type=Path)
    args = parser.parse_args()
    for addr, (cls, sub, role, witness, detail) in verify(
            LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"), args.sources).items():
        print(hex(addr), cls, sub, role, hex(witness), detail, sep="\t")
