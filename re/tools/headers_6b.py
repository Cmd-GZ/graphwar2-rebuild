#!/usr/bin/env python3
"""Recheck 21 0x6b entries in the supplied Linux / Intel Mac binaries, offline."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, x86_const as reg

from teamwork_std_oracle import original
from v2_task_d12_calls import LinuxElf, MiniEmu, REPO_ROOT, check
from v3_gap_b5_game_server import MachO64


MAC_SHA = 'eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6'
# Linux start -> (Intel Mac symbol, Linux caller PC, Mac caller PC, Mac demangled name).
# The two Bytes entries are addressed through vtables. The Error drop edge on
# Mac belongs to a cleanup arm, not the ordinary ignored-error path on Linux.
SITES = {
    0x6b1fa0: (0x59c140, 0x6b2058, 0x59c10d, "<alloc::raw_vec::RawVecInner>::finish_grow"),
    0x6b2020: (0x59c0d0, 0x6b1d9b, 0x3222ec,
               "<alloc::raw_vec::RawVecInner<_>>::reserve::do_reserve_and_handle::<alloc::alloc::Global>"),
    0x6b2330: (0x3225c0, 0x6b3399, 0x3294af, "<http::uri::Uri>::from_parts"),
    0x6b2f40: (0x323ac0, 0x66c07a, 0x2db09f, "<http::uri::Parts as core::convert::From<http::uri::Uri>>::from"),
    0x6b3320: (0x329450, 0x66c8d7, 0x2db819, "<http::uri::builder::Builder>::build"),
    0x6b4790: (0x3230e0, 0x6b26f9, 0x322a18, "<http::uri::authority::Authority>::from_shared"),
    0x6b4b70: (0x324010, 0x55718e, 0x1ac3ce,
               "<http::uri::authority::Authority as core::str::traits::FromStr>::from_str"),
    0x6b4d10: (0x327f20, 0x53d8c1, 0x1adaf0,
               "<http::header::name::HeaderName as core::convert::From<&http::header::name::HeaderName>>::from"),
    0x6b5120: (0x324d50, 0x6b7c92, 0x327ea2, "<http::header::name::StandardHeader>::from_bytes"),
    0x6b7bb0: (0x327dc0, 0x5753d8, 0x1ab41f, "http::header::name::parse_hdr"),
    0x6b7d70: (0x329590, 0x53de75, 0x1b3ca8, "<http::header::map::Danger>::set_red"),
    0x6b7dd0: (0x329500, 0x55cdd7, 0x1ec5ba, "<http::header::map::HeaderMap>::new"),
    0x6b7e50: (0x328ad0, 0x560d3c, 0x1f0316, "<http::request::Parts>::new"),
    0x6b7f20: (0x328c70, 0x561178, 0x1f069e, "<http::request::Builder>::version"),
    0x6b7ff0: (0x328c00, 0x532f90, 0x1c9012, "<http::response::Parts>::new"),
    0x6b81d0: (0x324400, 0x67cc17, 0x2ed7b0, "<http::header::value::HeaderValue>::from_shared"),
    0x6b8fa0: (0x329e00, None, None, "bytes::bytes::static_to_vec"),
    0x6b9c00: (0x32aed0, None, None, "bytes::bytes_mut::shared_v_to_vec"),
    0x6ba720: (0x3301a0, 0x6bbd0f, 0x32eb55, "<&str as core::str::pattern::Pattern>::is_contained_in"),
    0x6bae40: (0x32fc20, 0x6bc992, 0x32fe75, "core::ptr::drop_glue::<core::io::error::Error>"),
    0x6bc920: (0x32fde0, 0x461936, 0x1612be, "<tiny_http::request::Request>::ignore_client_closing_errors"),
}
STD = {0x6b1fa0: "spec-vec", 0x6b2020: "spec-vec", 0x6ba720: "spec-str"}


def words(*values):
    return struct.pack(f"<{len(values)}Q", *values)


class Run(MiniEmu):
    """No OS access. Both guests get the same memory-only allocator and copy stubs."""
    MASK = (1 << 64) - 1

    def __init__(self, elf, mac=None):
        self.mac = mac is not None
        # Map each contiguous load range once. Mac pointers are unslid.
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        segs = [(a, a + n, o, n) for a, o, n in mac.segs] if self.mac else elf.segs
        top = 0
        for a, b, off, size in segs:
            lo, hi = max(top, a & ~4095), (a + size + 4095) & ~4095
            if hi > lo:
                self.uc.mem_map(lo, hi - lo)
                top = hi
            self.uc.mem_write(a, (mac if self.mac else elf).data[off:off + b - a])
        if not self.mac:
            for slot, value in elf.rel.items():
                self.uc.mem_write(slot, words(value))
        self.uc.mem_map(self.STACK_BASE, self.STACK_SIZE)
        self.STACK_SIZE -= 8  # SysV function entry after a call.
        self.uc.mem_map(self.HEAP_BASE, self.HEAP_SIZE)
        self.uc.mem_map(self.RET_SENTINEL, 4096)
        self.heap_ptr = self.HEAP_BASE + 4096
        self.hooks = {}
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch)
        self.write = self.uc.mem_write
        self.events = []
        self.fail_alloc = False
        self.none = 255 if self.mac else 3
        self.static = 0x7879a0 if self.mac else 0x974420
        self.hooks[0x196400 if self.mac else 0x5280a0] = lambda uc: 0
        self.hooks[0x1963c0 if self.mac else 0x528060] = lambda uc: self.allocate(*self.args(2))
        self.hooks[0x1963d0 if self.mac else 0x528070] = lambda uc: self.events.append(("free", *self.args(3)))
        self.hooks[0x1963e0 if self.mac else 0x528080] = lambda uc: self.resize(*self.args(4))
        if self.mac:
            self.hooks[0x5b2240] = self.copy
            self.hooks[0x5b2246] = self.copy
        else:
            for slot in (0x9ba638, 0x9bac30):
                self.write(slot, words(self.stub(self.copy)))
        self.drops = []
        self.vtable = self.alloc(32)
        self.write(self.vtable, words(self.u(self.static), 0, 0,
                                      self.stub(lambda uc: self.drops.append(self.args(3)))))

    def read(self, addr, n):
        return bytes(self.uc.mem_read(addr, n))

    def args(self, n):
        return tuple(self.uc.reg_read(r) for r in (reg.UC_X86_REG_RDI, reg.UC_X86_REG_RSI,
                                                   reg.UC_X86_REG_RDX, reg.UC_X86_REG_RCX)[:n])

    def stub(self, callback):
        target = self.alloc(16)
        self.write(target, b'\xc3')
        self.hooks[target] = callback
        return target

    def u(self, ptr):
        return struct.unpack("<Q", self.read(ptr, 8))[0]

    def allocate(self, n, align):
        check(0 < n <= 65536 and align in (1, 2, 4, 8, 16), f"unexpected layout {n}/{align}")
        p = 0 if self.fail_alloc else self.alloc(n)
        self.events.append(("alloc", n, align, p))
        return p

    def resize(self, old, n, align, size):
        check(0 < n <= size <= 65536 and align == 1, "non-byte realloc")
        p = 0 if self.fail_alloc else self.alloc(size)
        if p:
            self.write(p, self.read(old, n))
        self.events.append(("realloc", old, n, align, size, p))
        return p

    def copy(self, uc):
        dest, src, n = self.args(3)
        check(n <= 65536, "unexpected copy size")
        self.write(dest, self.read(src, n))
        return dest

    def invoke(self, addr, *args):
        self.events.clear()
        self.drops.clear()
        return self.call(SITES[addr][0] if self.mac else addr, args)[0]


def reserve(g):
    """Run both bodies, including the encoded allocation and capacity errors."""
    vec, result = g.alloc(24), g.alloc(24)
    old = g.alloc(19)
    g.write(old, bytes(range(19)))
    for cap, used, extra, wanted in ((0, 0, 1, 8), (0, 0, 10, 10),
                                    (19, 17, 5, 38), (19, 15, 39, 54)):
        g.write(vec, words(cap, old if cap else 1, used))
        g.invoke(0x6b2020, vec, used, extra)
        out = g.u(vec + 8)
        check(g.read(vec, 24) == words(wanted, out, used) and out != old, "Vec capacity")
        if cap:
            check(g.events == [("realloc", old, cap, 1, wanted, out)] and
                  g.read(out, used) == g.read(old, used), "Vec reallocation")
        else:
            check(g.events == [("alloc", wanted, 1, out)], "Vec allocation")
    for cap in (0, 19):
        g.fail_alloc = True
        g.invoke(0x6b1fa0, result, cap, old if cap else 1, 66)
        check(g.read(result, 24) == words(1, 1, 66), "allocation failure layout")
        g.fail_alloc = False
    g.invoke(0x6b1fa0, result, 0, 1, 1 << 63)
    check(not g.events and g.read(result, 16) == words(1, 0), "capacity overflow")


def uris(g):
    src, dest, parts, text = (g.alloc(88) for _ in range(4))
    g.write(text, b"x/")
    # Bit order: scheme, authority, path. Exercise the independent conversion
    # and its builder wrapper, and turn the four valid URIs back into Parts.
    for bits, error in enumerate((0, 0, 0, 5, 6, 6, 7, 0)):
        scheme = 1 if bits & 4 else g.none
        auth, path = bool(bits & 2), bool(bits & 1)
        a = words(g.vtable, text, 1, 0)
        b = words(g.vtable, text + 1, 1, 0)
        data = words(scheme, 0) + (a if auth else bytes(32)) + (b if path else bytes(32)) + words(65535)
        for target in (0x6b2330, 0x6b3320):
            g.write(src, data)
            g.invoke(target, dest, src)
            if error:
                prefix = [g.none] + ([3] if target == 0x6b3320 else []) + [error]
                check(g.read(dest, len(prefix)) == bytes(prefix), "URI component error")
                dropped = [(text + j, 1) for j, has in enumerate((auth, path)) if has]
                check([arg[1:] for arg in g.drops] == dropped, "URI error drops")
                continue
            empty = words(g.static, 1, 0, 0)
            check(not g.drops and g.read(dest, 1) == bytes([1 if scheme == 1 else 0]) and
                  g.read(dest + 16, 66) == (a if auth else empty) + (b if path else empty) + b"\xff\xff",
                  "URI component move")
            g.invoke(0x6b2f40, parts, dest)
            check(g.read(parts, 1) == bytes([scheme]) and
                  g.read(parts + 16, 32 if auth else 8) == (a if auth else bytes(8)) and
                  g.read(parts + 48, 34 if path else 8) == (b + b"\xff\xff" if path else bytes(8)),
                  "URI round trip")
    # Builder already in the Err state. Its two-byte error must survive.
    g.write(src, bytes([254 if g.mac else 4, 3, 7]))
    g.invoke(0x6b3320, dest, src)
    check(g.read(dest, 3) == bytes([g.none, 3, 7]), "URI builder passthrough")


def authority(g):
    text, share, dest = (g.alloc(48) for _ in range(3))
    for err, names in ((None, (b"node", b"[::1]:80", b"user@node", b"node:", b"u%20v@node")),
                       (0, (b"a/b", b"a?", b"a#", b"a b")),
                       (2, (b"a:b:c", b"x%20", b"[abc", b"@")), (9, (b"",))):
        for raw in names:
            g.write(text, raw)
            data = words(g.vtable, text, len(raw), 0)
            g.write(share, data)
            g.invoke(0x6b4790, dest, share)
            if err is None:
                check(g.read(dest, 32) == data and not g.drops and not g.events, "Authority move")
            else:
                check(g.u(dest) == 0 and g.read(dest + 8, 1) == bytes([err]) and
                      g.drops == [(share + 24, text, len(raw))], "Authority error drop")
            g.invoke(0x6b4b70, dest, text, len(raw))
            if err is None:
                p = g.u(dest + 8)
                check(g.u(dest) != 0 and g.events == [("alloc", len(raw), 1, p)] and p != text and
                      g.u(dest + 16) == len(raw) and g.read(p, len(raw)) == raw, "Authority copy")
            else:
                check(g.u(dest) == 0 and g.read(dest + 8, 1) == bytes([err]) and
                      not g.events and not g.drops, "Authority string error")


def names(g):
    # Compare the 81 lower-case strings recovered from the two name tables.
    # Do not use the parser outputs themselves to construct the test inputs.
    text, buf, out = g.alloc(65536), g.alloc(64), g.alloc(40)
    table = 0x603997 if g.mac else 0x1ddd6f
    missing = 255 if g.mac else 81
    observed = []
    for j in range(81):
        if g.mac:
            p, n = g.call(0x2e3a20, (j,))  # StandardHeader::as_str
        else:
            p, n = g.u(0x9717f8 + j * 8), g.u(0x215450 + j * 8)
        check(2 <= n <= 35, "header name length")
        raw = g.read(p, n)
        check(raw.isascii() and raw.lower() == raw, "lowercase header table")
        observed.append(raw)
        for value, expected in ((raw, j), (raw.upper(), missing)):
            g.write(text, value)
            check((g.invoke(0x6b5120, text, n) & 255) == expected, "standard header lookup")
            g.invoke(0x6b7bb0, out, text, n, buf, table)
            check(g.read(out + 16, 1) == b"\x02" and g.read(out, 1) == bytes([j]) and
                  g.read(buf, n) == raw, "folded standard name")
    check(len(set(observed)) == 81, "duplicate header name")
    for raw, tag in ((b"", g.none), (b"X-Node", 1), (b"X x", g.none), (b"A"*15, 1),
                     (b"A"*16, 1), (b"X"*18 + b" ", g.none), (b"B"*64, 1),
                     (b"B"*65, 0), (b"Y"*65535, 0), (b"Z"*65536, g.none)):
        g.write(text, raw)
        g.invoke(0x6b7bb0, out, text, len(raw), buf, table)
        check(g.read(out + 16, 1) == bytes([tag]), "header length branch")
        if tag < 2:
            check(g.read(out, 16) == words(buf if tag else text, len(raw)) and
                  g.read(g.u(out), len(raw)) == (raw.lower() if tag else raw), "name buffer")
    for kind in (0, 17, 80):
        g.write(text, words(0, kind, 0, 0))
        g.invoke(0x6b4d10, out, text)
        check(g.u(out) == 0 and g.read(out + 8, 1) == bytes([kind]), "standard name clone")
    g.write(text, words(g.vtable, buf, 6, 0))
    g.write(buf, b"x-node")
    g.invoke(0x6b4d10, out, text)
    check(g.read(out, 32) == words(g.static, buf, 6, 0), "custom clone via bytes vtable")
    return observed


def values(g):
    data, src, out = g.alloc(8), g.alloc(32), g.alloc(40)
    for octet in [None] + list(range(256)):
        raw = b"" if octet is None else bytes((65, octet, 90))
        g.write(data, raw)
        value = words(g.vtable, data, len(raw), 0)
        g.write(src, value)
        g.invoke(0x6b81d0, out, src)
        if octet in (None, 9) or (octet > 31 and octet != 127):
            check(g.read(out, 33) == value + b"\x00" and not g.drops, "header value accepted")
        else:
            check(g.read(out + 32, 1) == b"\x02" and g.drops == [(src + 24, data, 3)],
                  "header value rejected")


def init(g):
    src, dest = g.alloc(224), g.alloc(224)
    for target in (0x6b7dd0, 0x6b7ff0, 0x6b7e50):
        g.write(src, b"\xd3"*224)
        check(g.invoke(target, src) == src, "in-place constructor")
        check(g.u(src) == 0 and g.read(src + 24, 66) == words(0, 8, 0, 0, 8, 0, 2, 0) + b"\x00\x00",
              "empty headers")
        if target == 0x6b7ff0:
            check(g.read(src + 96, 11) == bytes(8) + b"\xc8\x00\x02", "response defaults")
    # Only compare initialized fields. Constructors need not fill padding.
    check(g.read(src + 96, 1) == b"\x00" and g.u(src + 128) == 0 and
          g.read(g.u(src + 152), g.u(src + 160)) == b"/" and g.read(src + 176, 2) == b"\xff\xff" and
          g.read(src + 184, 33) == words(1, 0, 0, 0) + b"\x02", "request defaults")
    for tag in (0, g.MASK if g.mac else 3):
        g.write(src, words(tag))
        g.invoke(0x6b7f20, dest, src, 1)
        check(g.read(dest, 224) == g.read(src, 216) + bytes([2 if tag else 1]) + g.read(src + 217, 7),
              "request version update")


def danger(g):
    # Supply a synthetic thread-local slot and incrementally check its consumer.
    tls, slot = g.alloc(24), g.alloc(24)
    draws = []

    def keys(uc):
        draws.append(1)
        uc.reg_write(reg.UC_X86_REG_RDX, 57)
        return g.MASK

    if g.mac:
        g.write(0x7cb4f8, words(g.stub(lambda uc: tls)))
    else:
        g.hooks[0x94ecd0] = lambda uc: tls
    g.hooks[0x55b6f0 if g.mac else 0x907bc0] = keys
    for j in (g.MASK, 0, 1):
        g.invoke(0x6b7d70, slot)
        check(draws == [1] and g.read(slot, 24) == words(2, j, 57) and
              g.read(tls, 17) == words((j + 1) & g.MASK, 57) + b"\x01", "Danger key advance")


def buffers(g, tables):
    """Exercise each static table through its own clone, conversion and drop slots."""
    block, cell, data, dest = g.alloc(40), g.alloc(8), g.alloc(32), g.alloc(32)
    seed = b"abcdefghijklmnopqrst"
    for v in tables:
        clone, convert, unique, drop = struct.unpack("<4Q", g.read(v, 32))
        g.write(cell, words(0))
        g.write(data, seed)
        check(g.call(unique, (cell,))[0] & 255 == 0, "static bytes uniqueness")
        g.call(clone, (dest, cell, data, len(seed)))
        check(g.read(dest, 32) == words(v, data, len(seed), 0), "static clone table")
        g.events.clear()
        g.call(drop, (cell, data, len(seed)))
        check(not g.events, "static drop")
        for count in (0, 6):
            g.events.clear()
            g.call(convert, (dest, cell, data + 4, count))
            ptr = g.u(dest + 8)
            expected = [("alloc", count, 1, ptr)] if count else []
            check(g.events == expected and (count or ptr == 1) and g.read(dest, 24) == words(count, ptr, count)
                  and g.read(ptr, count) == seed[4:4+count], "static copy")
    # Obtain the extra owner from the sibling clone, not a forged refcount.
    table = 0x7881c8 if g.mac else 0x974c10
    clone, convert, unique, drop = struct.unpack("<4Q", g.read(table, 32))
    check(convert == (0x32aed0 if g.mac else 0x6b9c00), "shared table conversion")
    view = g.alloc(32)
    for count in (0, 6):
        g.write(cell, words(block))
        g.write(block, words(24, data, len(seed), 0, 1))
        g.write(data, seed)
        check(g.call(unique, (cell,))[0] & 255 == 1, "initial owner")
        g.call(clone, (view, cell, data + 4, count))
        check(g.read(view, 32) == words(table, data + 4, count, block) and g.u(block + 32) == 2
              and g.call(unique, (cell,))[0] & 255 == 0, "extra owner")
        g.events.clear()
        g.call(convert, (dest, view + 24, data + 4, count))
        ptr = g.u(dest + 8)
        expected = [("alloc", count, 1, ptr)] if count else []
        check(g.u(block + 32) == 1 and g.u(dest) == count and g.u(dest + 16) == count and
              ptr != data and (count or ptr == 1) and g.events == expected and
              g.read(ptr, count) == seed[4:4+count] and g.read(data, len(seed)) == seed, "shared copy")
        g.events.clear()
        g.call(convert, (dest, cell, data + 4, count))
        check(g.read(dest, 24) == words(24, data, count) and g.read(data, count) == seed[4:4+count]
              and g.events == [("free", block, 40, 8)], "shared reuse")
    # Contrast the separate drop slot. It frees both objects on the last owner.
    g.write(block, words(24, data, len(seed), 0, 1))
    g.events.clear()
    g.call(drop, (cell, data, len(seed)))
    check(g.events == [("free", data, 24, 1), ("free", block, 40, 8)], "shared drop")


def pattern(g):
    data = g.alloc(160)
    # Below, at and above the scalar, one-block and unrolled loop boundaries.
    for size in (0, 6, 7, 8, 21, 22, 23, 70, 71, 72, 136):
        for offset in (None, *range(size - 6)):
            raw = bytearray(b"."*size)
            if offset is not None:
                raw[offset:offset + 7] = b"upgrade"
            g.write(data, bytes(raw))
            check(g.invoke(0x6ba720, data, size) & 255 == int(offset is not None), "upgrade pattern")
    for value in (b"Upgrade", b"UPGRADE", b"upgrad!", b"uXgrade",
                  b"upgrXde"*12, b"upgradX"*15):
        g.write(data, value)
        check(g.invoke(0x6ba720, data, len(value)) & 255 == 0, "upgrade near miss")


def io_errors(g):
    # i/o result tags: 0 static, 1 custom, 2 OS, 3 inline error kind.
    obj, vtable, value = g.alloc(40), g.alloc(24), g.alloc(8)
    if g.mac:
        # Test the file's default as well as an explicit in-image std table.
        # Which one was active at application startup is outside this check.
        check(g.u(0x7cb380) == 0x7c7c48 and g.u(0x786ee0) == 0x30ae40, "Mac I/O tables")
        check(all(g.invoke(0x6bc920, (n << 32) | 2) for n in range(128)), "default Mac OS decoder")
        g.write(0x7cb380, words(0x786ed8))
    check(g.invoke(0x6bc920, 0) == 0, "successful I/O")
    for tag, consumed in ((2, {32, 53, 54, 61} if g.mac else {32, 103, 104, 111}),
                          (3, {2, 3, 6, 11})):
        for code in range(128 if tag == 2 else 43):
            raw = code << 32 | tag
            check(g.invoke(0x6bc920, raw) == (0 if code in consumed else raw) and not g.events,
                  "ignored I/O result")
    # Probe the custom allocation's drop edge. The Mac delegates through an
    # owner callback. Linux calls the payload destructor and both frees itself.
    fn = g.stub(lambda uc: g.events.append(("drop", g.args(1)[0])))
    g.write(vtable, words(fn, 8, 8))
    disposed = [("drop", obj)] if g.mac else [
        ("drop", value), ("free", value, 8, 8), ("free", obj, 24, 8)]
    for kind in (2, 5):
        payload = words(value, vtable, kind, fn, kind)
        g.write(obj, payload)
        check(g.invoke(0x6bc920, obj + 1) == (0 if kind == 2 else obj + 1)
              and g.events == (disposed if kind == 2 else []), "custom result drop")
        for tag in range(4):
            g.write(obj, payload)
            g.invoke(0x6bae40, obj + tag)
            check(g.events == (disposed if tag == 1 else []), "error tag drop")


# Selected independent Location anchors on the Linux callers, not on the
# functions being classified. Line numbers refer to the supplied binary.
ANCHORS = {
    0x6b1b20: ("percent-encoding-2.3.1/src/lib.rs", 413),
    0x66bfd0: ("hyper-util-0.1.6/src/client/legacy/client.rs", 943),
    0x66c6a0: ("hyper-util-0.1.6/src/client/legacy/client.rs", 932),
    0x6b2520: ("http-1.1.0/src/uri/mod.rs", 331),
    0x557100: ("reqwest-0.12.5/src/proxy.rs", 698),
    0x53d720: ("http-1.1.0/src/header/map.rs", 1166),
    0x5753b0: ("http-1.1.0/src/header/map.rs", 1471),
    0x55cd70: ("hyper-1.4.1/src/proto/h1/encode.rs", 180),
    0x560200: ("reqwest-0.12.5/src/async_impl/client.rs", 2062),
    0x67c950: ("http-1.1.0/src/header/value.rs", 191),
    0x6bb6b0: ("tiny_http-0.12.0/src/request.rs", 201),
    0x461890: ("tiny_http-0.12.0/src/request.rs", 438),
}
DETAILS = {
    0x6b1fa0: "allocation, reallocation, failed layout and signed capacity limit",
    0x6b2020: "PercentDecode reserve, byte minimum 8, doubled and exact growth",
    0x6b2330: "8 component combinations, error tags 5/6/7 and consumed fields",
    0x6b2f40: "4 inverse conversions with absent authority/path and scheme tags",
    0x6b3320: "8 component combinations, wrapped tag 3 and retained builder error",
    0x6b4790: "14 inputs, shared buffer moved on success and dropped on error",
    0x6b4b70: "14 inputs, fresh byte copy on success, same error classes",
    0x6b4d10: "3 standard indices and clone via custom name's Bytes vtable",
    0x6b5120: "81 table names and uppercase misses, absent Linux 81 vs Mac 255",
    0x6b7bb0: "81 names in two cases, lengths 15/16/64/65/65535/65536",
    0x6b7d70: "synthetic TLS and keys, one draw, tag 2, first key increments and wraps",
    0x6b7dd0: "empty map state repeated in request and response constructors",
    0x6b7e50: "empty headers, slash path, +216 default version 2",
    0x6b7f20: "updates only +216, preserves error state (Linux 3 vs Mac all ones)",
    0x6b7ff0: "empty headers, +104 status 200, +106 version 2",
    0x6b81d0: "all 256 middle bytes and empty input, move vs drop",
    0x6b8fa0: "9 Linux / 10 Mac static vtables, empty and nonempty copies",
    0x6b9c00: "vtable clone then copy, final owner moves overlapping slice in place",
    0x6ba720: "tiny_http new_request, case-sensitive upgrade substring at 11 lengths",
    0x6bae40: "all four tags, Linux normalized 172 bytes equal 0x538d30, Mac cleanup edge",
    0x6bc920: "inline 2/3/6/11 consumed, Linux OS 32/103/104/111, synthetic custom drops",
}


def anchors(elf, mac):
    for a, (p, pc, site, name) in SITES.items():
        code = elf.disasm_fde(a)
        check(code[0].address == a and code[-1].address + code[-1].size == elf.fde_map[a],
              f"FDE {a:#x}")
        check(mac.by_addr[p] == [name], f"Mac name {p:#x}")
        if pc is not None:
            ins, = [i for i in elf.disasm_fde(pc) if i.address == pc]
            check(ins.mnemonic == "call" and (ins.op_str == hex(a) or elf.rel.get(elf.rip_target(ins)) == a),
                  f"Linux caller {pc:#x}")
            index = mac.v2o(site)
            ins = next(mac.md.disasm(mac.data[index:index+5], site))
            check((ins.mnemonic, ins.op_str) == ("call", hex(p)), f"Mac caller {site:#x}")
    for a, (suffix, line) in ANCHORS.items():
        check(any(f.endswith("/" + suffix) and ln == line for f, ln, _ in elf.fn_locations(a)),
              f"caller Location {a:#x}")
    check(elf.callees_of(0x6b2020) == {0x6b1fa0, 0x91dd8c} and
          elf.callees_of(0x6b1fa0) == {0x528060, 0x528080, 0x5280a0}, "percent decode path")
    check(mac.by_addr[0x2e3a20] == ["<http::header::name::StandardHeader>::as_str"] and
          elf.rd(0x1ddd6f, 256) == mac.data[0x603997:0x603a97], "name lookup tables")
    check(mac.by_addr[0x30ae40] == ["std::sys::io::error::unix::decode_error_kind"], "Mac OS decoder")
    check(original(elf, 0x6bae40)[0] == original(elf, 0x538d30)[0] and
          elf.callees_of(0x6bae40) == {0x528070, 0x94b340}, "Error drop body")
    linux = [slot - 8 for slot in elf.rel_by_target[0x6b8fa0]]
    intel = []
    for clone in mac.by_name["bytes::bytes::static_clone"]:
        vt, = [ptr for i in mac.disasm_sym(clone) if (ptr := elf.rip_target(i))]
        check(struct.unpack_from("<2Q", mac.data, mac.v2o(vt)) == (clone, 0x329e00),
              f"static Bytes table {vt:#x}")
        intel.append(vt)
    check(len(linux) == 9 and len(intel) == 10 and elf.rel_by_target[0x6b9c00] == [0x974c18],
          "Bytes tables")
    return linux, intel


def controls(elf, linux):
    """Only in newly initialized guest memory. Require the intended rejection."""
    cases = [
        (0x6b2043, 8, 7, reserve, "Vec capacity"),
        (0x6b23c8, 6, 7, uris, "URI component error"),
        (0x6b5148, 67, 66, names, "standard header lookup"),
        (0x6b81f3, 127, 126, values, "header value accepted"),
        (0x6b8003, 2, 1, init, "response defaults"),
        (0x6b7d9e, 2, 1, danger, "Danger key advance"),
        (0x6b9c24, 1, 0, lambda g: buffers(g, linux), "shared reuse"),
        (0x6ba780, 117, 118, pattern, "upgrade pattern"),
        (0x6bc988, 76, 72, io_errors, "ignored I/O result"),
    ]
    for va, old, new, probe, message in cases:
        g = Run(elf)
        check(g.read(va, 1) == bytes([old]), f"control source {va:#x}")
        g.write(va, bytes([new]))
        try:
            probe(g)
        except RuntimeError as exc:
            check(str(exc) == message, f"unexpected control failure {va:#x} {exc}")
        else:
            raise RuntimeError(f"control escaped {va:#x}")


def verify(elf, sources=None):
    if sources:
        request = Path(sources) / "tiny_http-0.12.0/src/request.rs"
        check(sha256(request.read_bytes()).hexdigest() ==
              "ef8fcf8d36706a0e1a146f3262917b4631ecf8db925408d4b6959a0d7423695a", "tiny_http source")
    mac = MachO64(REPO_ROOT / ".reference/macos/libgraphwarrust-x86_64.dylib", "x64")
    check(sha256(mac.data).hexdigest() == MAC_SHA, "unexpected Intel Mac build")
    linux, intel = anchors(elf, mac)
    controls(elf, linux)
    observed = []
    for guest, tables in ((Run(elf), linux), (Run(elf, mac), intel)):
        reserve(guest)
        uris(guest)
        authority(guest)
        observed.append(names(guest))
        values(guest)
        init(guest)
        danger(guest)
        buffers(guest, tables)
        pattern(guest)
        io_errors(guest)
    check(observed[0] == observed[1], "Linux and Mac header lists")
    check(len(SITES) == 21 and DETAILS.keys() == SITES.keys(), "site coverage")
    result = {}
    for addr, (p, pc, site, name) in SITES.items():
        cls, sub = ("na:std-mono", STD[addr]) if addr in STD else ("na:other", "third-party")
        if addr == 0x6bae40:
            sub, name = "drop-glue", "core::ptr::drop_in_place::<std::io::Error> [by-value]"
        link = f"call Linux {pc:#x}, Mac {site:#x}. " if pc else ""
        result[addr] = (cls, sub, name, p, link + DETAILS[addr])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--sources", type=Path, help="verify the local tiny_http 0.12.0 request source")
    opts = parser.parse_args()
    for addr, row in verify(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"), opts.sources).items():
        print(hex(addr), *row[:3], hex(row[3]), row[4], sep="\t")
