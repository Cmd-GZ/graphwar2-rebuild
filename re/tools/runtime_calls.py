#!/usr/bin/env python3
"""Recheck 31 Linux runtime entries using the original x86-64 images and synthetic objects.

No network, OS timers, real certificates or protocol engine. Verify Rust
ownership, iteration and formatting boundaries only. All guest pointers
are private to Unicorn. Mac names are witnesses, not Linux symbol proofs.
"""
import argparse
from bisect import bisect_right
from hashlib import sha256
import gc
from pathlib import Path
import struct
import sys

from teamwork_io import DI, SI, DX, MAC_SHA, Guest, Mismatch, expect, put, word
from v2_task_d12_calls import LinuxElf, REPO_ROOT, check
from v3_gap_b5_game_server import MachO64

OTHER, STD = "na:other", "na:std-mono"
HANDSHAKE = "rustls::msgs::handshake::"
# Linux -> Intel Mac witness, Linux call, Mac call, identifying part of Mac name.
SITES = {
    0x5287c0: (0x1d4530, 0x5704b8, 0x1c6312, "Connected>::extra::<reqwest::tls::TlsInfo>"),
    0x5291d0: (0x1dc360, 0x52b276, 0x1e05d5, "Option<core::pin::Pin<alloc::boxed::Box<tokio::time::sleep::Sleep>"),
    0x5294e0: (0x1d4f20, 0x52eba8, 0x1d871a, "Result<http::response::Response<hyper::body::incoming::Incoming>, hyper::error::Error>"),
    0x52b920: (0x1d6320, 0x52d89a, 0x1daabc, "dispatch::OptGuard<reqwest::async_impl::body::Body>"),
    0x5327e0: (0x19d9a0, 0x54cd6c, 0x1bb29b, "VecDeque<futures_channel::oneshot::Sender<hyper_util::client::legacy::client::PoolClient"),
    0x533350: (0x21f8b0, 0x5338c2, 0x21f63c, "EchConfigExtension> as core::clone::Clone>"),
    0x533570: (0x21f320, 0x59da54, 0x268667, "EchConfigPayload> as core::clone::Clone>"),
    0x533b00: (0x21e970, 0x56e796, 0x21f12e, "ResponderId> as core::clone::Clone>"),
    0x5340e0: (0x2118d0, 0x55b0e7, 0x1c074b, "ServerExtension>"),
    0x534120: (0x211ba0, 0x55af9d, 0x1c0603, "NewSessionTicketExtension>"),
    0x534240: (0x2117c0, 0x55b0bf, 0x1c0723, "CertificateDer>"),
    0x534290: (0x211950, 0x55b17f, 0x1c081f, "CertificateEntry>"),
    0x5343e0: (0x211910, 0x55b09e, 0x1c06ff, "CertReqExtension>"),
    0x534420: (0x211a80, 0x55affe, 0x1c0662, "DistinguishedName>"),
    0x534470: (0x211890, 0x55b05b, 0x1c06bd, "ClientExtension>"),
    0x534570: (0x211ad0, 0x55b121, 0x1c0785, "HelloRetryExtension>"),
    0x534790: (0x1a0c00, 0x57d94f, 0x1ffaa4, "VecDeque<bytes::bytes::Bytes>"),
    0x539460: (0x1e6470, 0x53930d, 0x1e789e, "Option<rustls::msgs::handshake::CertificateChain>"),
    0x53b310: (0x1aeed0, 0x53fec4, 0x1b18f1, "drop_glue::<http::uri::Uri>"),
    0x53b5f0: (0x1af020, 0x5404f0, 0x1b1f3e, "drop_glue::<hyper::proto::RequestLine>"),
    0x53bcd0: (0x1dc7e0, 0x53b98f, 0x1e0bc4, "Option<http::method::Method>"),
}
# Linux, Mac, stride, argument by ref, element type, outer and nested vtable evidence.
DEBUG = {
    0x530430: (0x217a10, 32, True, HANDSHAKE+"EchConfigExtension", 0x54f565, 0x9634f8, 0x54f770, "Unknown"),
    0x5304c0: (0x217990, 112, True, HANDSHAKE+"EchConfigPayload", 0x57aeae, 0x9634b8, 0x54f6d0, "V18"),
    0x530550: (0x217a90, 8, True, HANDSHAKE+"HpkeSymmetricCipherSuite", 0x5511d5, 0x963518, 0x54f610, "HpkeSymmetricCipherSuite"),
    0x533140: (0x211d70, 1, False, "u8", 0x554745, 0x963558, 0x54f8b0, ""),
    0x5331c0: (0x211cf0, 152, False, "webpki::crl::types::CertRevocationList", 0x570526, 0x963498, 0x554ae0, "Borrowed"),
    0x533250: (0x211bf0, 2, False, "rustls::enums::ContentType", 0x54b1dc, 0x963538, 0x5542d0, "ChangeCipherSpec"),
    0x5332d0: (0x211c70, 2, False, "rustls::enums::HandshakeType", 0x54b30f, 0x9634d8, 0x5548f0, "HelloRequest"),
}
METHODS = {0x528910: 0x1db910, 0x528a00: 0x1db9e0, 0x528b40: 0x1dac70}
MIRROR = {**{a: row[0] for a, row in {**SITES, **DEBUG}.items()}, **METHODS}
DROP_LOOP = {0x5340e0: (40, 0x531f00, 0x20f570), 0x5343e0: (32, 0x532030, 0x20f6c0),
             0x534470: (64, 0x531b70, 0x20f1c0)}
# In both images a message owns the same ordered group of eight distinct Vec<T> destructors.
MESSAGE = (0x534120, 0x534420, 0x534470, 0x5343e0, 0x534240,
           0x5340e0, 0x5340e0, 0x534570, 0x534290)
ENV = (0x962f48, 0x778230)
CHAIN = (0x962f20, 0x778208)


def calls(elf, mac):
    # Pin Linux direct and indirect calls and their named Mac counterparts.
    def linux(pc, target, branch="call"):
        i, = [x for x in elf.disasm_fde(pc) if x.address == pc]
        ref = elf.rip_target(i)
        dest = elf.rel.get(ref) if ref else int(i.op_str, 16)
        expect((i.mnemonic, dest), (branch, target), f"Linux site {pc:#x}")

    def intel(pc, target, branch="call"):
        off = mac.v2o(pc)
        i = next(mac.md.disasm(mac.data[off:off+15], pc))
        expect((i.mnemonic, i.op_str), (branch, hex(target)), f"Mac site {pc:#x}")

    linux(0x3c30c1, 0x3c2530)
    expect(elf.rel[0x9bac98], 0x3c2530, "GOT control")
    for a in MIRROR:
        lo, hi = elf.fde_of(a)
        code = elf.disasm_fde(a)
        expect((lo, code[-1].address+code[-1].size), (a, hi), f"Linux FDE {a:#x}")
    for a, (m, left, right, marker) in SITES.items():
        linux(left, a)
        intel(right, m)
        check(any(marker in name for name in mac.by_addr[m]), hex(m))
    for a, path, line in ((0x696fc0, "tokio-1.39.2/src/runtime/time/entry.rs", 583),
                          (0x52eb70, "tokio-1.39.2/src/sync/oneshot.rs", 596),
                          (0x52bf40, "hyper-1.4.1/src/client/dispatch.rs", 281),
                          (0x54be40, "hyper-util-0.1.6/src/client/legacy/pool.rs", 307),
                          (0x53f8a0, "http-1.1.0/src/header/map.rs", 1230)):
        check(any(f.endswith(path) and n == line for f, n, _ in elf.fn_locations(a)), path)
    linux(0x52954c, 0x52b780, "jmp")
    intel(0x1d4f38, 0x1d53b0, "jmp")
    linux(0x52ec97, 0x5294e0)
    intel(0x1d8800, 0x1d4f20)
    check(mac.by_addr[0x1d86e0][0].startswith("<tokio::sync::oneshot::Sender<core::result::Result<")
          and mac.by_addr[0x1d86e0][0].endswith(">::send"), "oneshot context")
    linux(0x53b621, 0x53b310, "jmp")
    intel(0x1af05a, 0x1aeed0, "jmp")
    check(mac.by_addr[0x1b12b0][0].endswith("::write_head"), "request line")
    check("::legacy::pool::Checkout<" in mac.by_addr[0x1ba3e0][0], "pool waiter")
    expect(mac.by_addr[0x1c0510], ["core::ptr::drop_glue::<rustls::msgs::message::Message>"], "message")
    # A second Linux copy calls exactly the same sequence.
    def sequence(code, wanted):
        return tuple(int(i.op_str, 16) for i in code if i.mnemonic == "call" and i.op_str.startswith("0x")
                     and int(i.op_str, 16) in wanted)
    for caller in (0x55aea0, 0x59c2b0):
        expect(sequence(elf.disasm_fde(caller), MESSAGE), MESSAGE, hex(caller))
    image = tuple(MIRROR[a] for a in MESSAGE)
    expect(sequence(mac.disasm_sym(0x1c0510), image), image, "Mac message calls")
    expect(mac.by_addr[0x1d1310], ["<http::extensions::Extensions>::insert::<reqwest::tls::TlsInfo>"],
           "extension insert")
    for a in (0x528910, 0x528b40):
        check(0x555ee0 in elf.callees_of(a), "two set paths")
    for pc, ma, marker in (
        (0x570420, 0x1c6280, "reqwest::connect::Conn as hyper_util::client::legacy::connect::Connection"),
        (0x52b120, 0x1e0480, "reqwest::async_impl::client::Pending"),
        (0x52eb70, 0x1d86e0, "oneshot::Sender<core::result::Result"),
        (0x52bf40, 0x1d8c40, "UpgradeableConnection<reqwest::connect::Conn, reqwest::async_impl::body::Body>"),
        (0x54be40, 0x1ba3e0, "legacy::pool::Checkout<"),
        (0x533570, 0x21f320, "EchConfigPayload> as core::clone::Clone"),
        (0x59d730, 0x2685e0, "rustls::error::Error as core::clone::Clone"),
        (0x56e5f0, 0x21ecc0, "ServerExtension> as core::clone::Clone"),
        (0x55aea0, 0x1c0510, "rustls::msgs::message::Message"),
        (0x57d940, 0x1ffa90, "http_body_util::collected::Collected<bytes::bytes::Bytes>"),
        (0x538f20, 0x1e7500, "rustls::common_state::CommonState"),
        (0x53f8a0, 0x1b12b0, ">::write_head"),
        (0x53b7f0, 0x1e0a10, "hyper::proto::h1::conn::State"),
    ):
        owners = [mac.sorted_addrs[bisect_right(mac.sorted_addrs, right)-1] for _, left, right, _ in SITES.values()
                  if elf.fde_of(left)[0] == pc]
        expect(set(owners), {ma}, f"callers {pc:#x}")
        check(marker in mac.by_addr[ma][0], marker)
    for left, target, right, witness, marker in (
        (0x5327eb, 0x5a4570, 0x19d9b0, 0x597270, "::grow_one"),
        (0x5291dc, 0x696fc0, 0x1dc36f, 0x3044c0, "TimerEntry as core::ops::drop::Drop"),
        (0x5291f0, 0x695d80, 0x1dc382, 0x304120, "Handle>>::drop_slow"),
    ):
        linux(left, target)
        intel(right, witness)
        check(marker in mac.by_addr[witness][0], marker)
    for a, (_stride, _linux_drop, mac_drop) in DROP_LOOP.items():
        ty = mac.by_addr[MIRROR[a]][0].split("Vec<")[1].split(">")[0]
        expect(mac.by_addr[mac_drop], [f"core::ptr::drop_glue::<{ty}>"], "element drop")
    expect(mac.by_addr[0x1963d0], ["__rustc::__rust_dealloc"], "deallocator")
    expect(mac.by_addr[0x1d53b0], ["core::ptr::drop_glue::<http::response::Response<hyper::body::incoming::Incoming>>"],
           "response arm")
    prefix = "hyper_util::client::legacy::connect::"
    for ma, wrapper, method in ((0x1db910, "ExtraChain", "set"), (0x1db9e0, "ExtraChain", "clone_box"),
                                (0x1dac70, "ExtraEnvelope", "set"), (0x1dad30, "ExtraEnvelope", "clone_box")):
        expect(mac.by_addr[ma], [f"<{prefix}{wrapper}<reqwest::tls::TlsInfo> as {prefix}ExtraInner>::{method}"],
               "vtable method")
    for pc, label in ((0x54f58d, b"EchConfigContents"), (0x54f571, b"extensions"),
                      (0x5511fd, b"HpkeKeyConfig"), (0x5511e1, b"symmetric_cipher_suites"),
                      (0x55470d, b"OwnedRevokedCert"), (0x570583, b"WebPkiServerVerifier")):
        ins, = [x for x in elf.disasm_fde(pc) if x.address == pc]
        expect((ins.mnemonic, elf.rd(elf.rip_target(ins), len(label))), ("lea", label), "outer formatter")
    expect(elf.rel[0x9bc478], 0x5327e0, "grow pointer")
    aliases = {f"<alloc::vec::Vec<{HANDSHAKE}{t}> as core::clone::Clone>::clone"
               for t in ("ResponderId", "ProtocolName", "PresharedKeyBinder")}
    expect(set(mac.by_addr[0x21e970]), aliases, "three aliases")


class TraceGuest(Guest):
    """Count executed entries, including vtable dispatch and tail calls."""
    def __init__(self, image, mac):
        self.entries = {m if mac else a: a for a, m in MIRROR.items()}
        self.visits = {a: 0 for a in MIRROR}
        super().__init__(image, mac)

    def _dispatch(self, uc, addr, size, user):
        if addr in self.entries:
            check(addr not in self.hooks, "entry must execute")
            self.visits[self.entries[addr]] += 1
        super()._dispatch(uc, addr, size, user)


def words(h, p, n):
    return struct.unpack("<" + "Q"*n, h.uc.mem_read(p, n*8))


def regs(u):
    return tuple(map(u.reg_read, (DI, SI, DX)))


def niche(h, index=0):
    return (2**64-1-index) if h.mac else (2**63+index)


def site(h, addr):
    return MIRROR[addr] if h.mac else addr


def block(h, data):
    p = h.alloc(len(data))
    h.uc.mem_write(p, data)
    return p


def tracker(h):
    events = []
    h.hooks[0x1963d0 if h.mac else 0x528070] = lambda u: events.append(("free", *regs(u)))
    return events


def debug(h, elf, mac):
    # The element vtable is a second witness for distinguishing the two
    # otherwise identical two-byte vector loops.
    def literal(code, value):
        for i, ins in enumerate(code):
            p = elf.rip_target(ins)
            if p and ins.mnemonic == "lea" and ins.op_str.startswith("rsi, [rip"):
                if bytes(h.uc.mem_read(p, len(value))) == value.encode():
                    return any(j.mnemonic == "mov" and j.op_str == f"edx, {hex(len(value)) if len(value)>=10 else len(value)}"
                               for j in code[i+1:i+10])
        return False

    start, item, finish = (0x5757f0, 0x574c20, 0x574d80) if h.mac else (0x9229d0, 0x921e40, 0x921fa0)
    expect(mac.by_addr[0x5757f0], ["<core::fmt::Formatter>::debug_list"], "list")
    check("<core::fmt::builders::DebugList>::entry" in mac.by_addr[0x574c20], "entry alias")
    expect(mac.by_addr[0x574d80], ["<core::fmt::builders::DebugList>::finish"], "finish")
    events = []
    h.hooks[start] = lambda u: events.append(("start", u.reg_read(SI)))
    h.hooks[item] = lambda u: events.append(("entry", word(h, u.reg_read(SI)), u.reg_read(DX)))
    h.hooks[finish] = lambda u: events.append(("finish",)) or 1
    buf, vec, ref, fmt = h.alloc(512), h.alloc(24), h.alloc(8), h.alloc(24)
    put(h, ref, vec)
    for a, (m, stride, byref, ty, caller, table, nested, label) in DEBUG.items():
        name = f"<{'&' if byref else ''}alloc::vec::Vec<{ty}> as core::fmt::Debug>::fmt"
        expect(mac.by_addr[m], [name], f"vec name {a:#x}")
        if h.mac:
            table, = (p for i in mac.disasm_sym(m) if i.mnemonic == "lea" and (p := elf.rip_target(i)))
            nested = word(h, table+24)
            check(f"<&{ty} as core::fmt::Debug>::fmt" in mac.by_addr[nested], "element type")
            code = mac.disasm_sym(nested)
        else:
            ins, = [i for i in elf.disasm_fde(caller) if i.address == caller]
            outer = elf.rip_target(ins)
            expect((ins.mnemonic, word(h, outer+8), word(h, outer+16), word(h, outer+24)),
                   ("lea", 8 if byref else 24, 8, a), "outer debug table")
            code = elf.disasm_fde(nested)
        expect(words(h, table, 4), (0, 8, 8, nested), "element table")
        if label:
            check(literal(code, label), f"element label {a:#x} {label}")
        else:
            # The u8 element has no label. Compare all three integer styles.
            for flags, linux, intel, style in ((0, 0x92b2b0, 0x57dd00, "Display"),
                                               (1 << 25, 0x92ec90, 0x5813b0, "LowerHex"),
                                               (1 << 26, 0x92ee50, 0x5814c0, "UpperHex")):
                expect(mac.by_addr[intel], [f"<u8 as core::fmt::{style}>::fmt"], "byte style")
                target = intel if h.mac else linux
                h.hooks[target] = lambda u, p=target: events.append((p, u.reg_read(DI), u.reg_read(SI)))
                events.clear()
                put(h, fmt+16, flags)
                h.call(nested, (ref, fmt))
                expect(events, [(target, vec, fmt)], "scalar format")
            put(h, fmt+16, 0)
        for count in (0, 3):
            put(h, vec, 3, buf, count)
            events.clear()
            answer = h.call(site(h, a), (ref if byref else vec, fmt))[0]
            want = [("start", fmt)] + [("entry", buf+i*stride, table) for i in range(count)] + [("finish",)]
            expect((answer & 255, events), (1, want), f"debug loop {a:#x}")


def extras(h):
    # Use real nested vtable calls. Intercept only the final Extensions::insert.
    env, chain = ENV[h.mac], CHAIN[h.mac]
    expect(words(h, env, 5), (0x1d6090 if h.mac else 0x528dd0, 24, 8,
                              0x1dad30 if h.mac else 0x528c20, site(h, 0x528b40)), "envelope")
    expect(words(h, chain, 5), (0x1d5fe0 if h.mac else 0x52b9d0, 40, 8,
                                site(h, 0x528a00), site(h, 0x528910)), "chain")
    events = tracker(h)
    insertions, copies = [], []
    out, old, token, dest = h.alloc(24), h.alloc(24), h.alloc(24), h.alloc(16)
    dropped = []

    def insert(u):
        ret, to, src = regs(u)
        cap, p, n = words(h, src, 3)
        insertions.append((to, None if cap == niche(h) else bytes(h.uc.mem_read(p, n))))
        copies.append(p)
        if len(insertions) == 1:
            put(h, ret, niche(h, 1))
        else:
            dropped.append(h.alloc(16))
            put(h, ret, 11, dropped[-1], 5)
        return ret

    h.hooks[0x1d1310 if h.mac else 0x555ee0] = insert
    put(h, old, 0, 0, 71)
    original = []
    for i, data in enumerate((b"one", b"two!", b"", None)):
        prev = words(h, old, 2)
        p = block(h, data or b"x")
        original.append(p)
        put(h, token, niche(h) if data is None else 7, p, len(data or b""))
        h.call(site(h, 0x5287c0), (out, old, token))
        obj, vt, rest = words(h, out, 3)
        expect((vt, rest), (chain if i else env, 71), "extra dispatch")
        expect(words(h, obj, 3), words(h, token, 3), "moved token")
        if i:
            expect(words(h, obj+24, 2), prev, "nested link")
        put(h, old, obj, vt, rest)
    cloned, ctable = h.call(site(h, 0x528a00), (obj,))
    for i, value in enumerate((None, b"", b"two!", b"one")):
        expect((ctable, cloned != obj), (chain if i != 3 else env, True), "clone link")
        cap, ptr, size = words(h, cloned, 3)
        if value is None:
            expect(cap, niche(h), "missing token")
        else:
            expect((cap, size, bytes(h.uc.mem_read(ptr, size)), ptr not in original),
                   (len(value), len(value), value, True), "deep clone")
        if i == 0:
            h.call(site(h, 0x528910), (cloned, dest))
        if i != 3:
            cloned, ctable = words(h, cloned+24, 2)
            obj = word(h, obj+24)
    expect(insertions, [(dest, v) for v in (b"one", b"two!", b"", None)], "set order")
    expect(events, [("free", p, 11, 1) for p in dropped], "replaced entries")
    check(not set(original).intersection(copies[:2]), "insertion unexpectedly reused source bytes")


def release(h, events):
    vt = h.alloc(32)
    put(h, vt + 24, h.RET_SENTINEL+0x180)
    h.hooks[h.RET_SENTINEL+0x180] = lambda u: events.append(("bytes", *regs(u)))
    return vt


def deque(h):
    # Both grow_one implementations execute. Only allocator and move primitives
    # are stubs. Distinguish the two ways to repair wrapped storage on growth.
    moves = []

    def copier(move):
        def copy(u):
            dst, src, size = regs(u)
            check(0 < size <= 64, "move size")
            moves.append((move, size))
            u.mem_write(dst, bytes(u.mem_read(src, size)))
            return dst
        return copy

    if not h.mac:
        put(h, 0x9bac30, h.RET_SENTINEL+0x110)
    h.hooks[0x5b2240 if h.mac else h.RET_SENTINEL+0x100] = copier("copy")
    h.hooks[0x5b2246 if h.mac else h.RET_SENTINEL+0x110] = copier("move")
    for head in (0, 1, 4, 7):
        obj, buf = h.alloc(32), h.alloc(64)
        put(h, buf, *range(11, 19))
        put(h, obj, 8, buf, head, 8)
        moves.clear()
        h.call(site(h, 0x5327e0), (obj,))
        cap, p, start, n = words(h, obj, 4)
        expect((cap, start, n), (16, head if head < 4 else 8+head, 8), "deque grow")
        logical = [word(h, p+8*((start+i) % 16)) for i in range(n)]
        expect(logical, [11+(head+i) % 8 for i in range(8)], "logical order")
        expected = [("move", (8-head)*8)] if head >= 4 else ([("copy", head*8)] if head else [])
        expect(moves, expected, "move smaller half")

    events = tracker(h)
    vt, ring = release(h, events), h.alloc(128)
    for i in range(4):
        put(h, ring+32*i, vt, 20+i, 40+i, 60+i)
    for start, n in ((0, 0), (1, 2), (3, 4), (3, 2)):
        put(h, obj, 4, ring, start, n)
        events.clear()
        h.call(site(h, 0x534790), (obj,))
        order = [(start+i) % 4 for i in range(n)]
        expect(events, [("bytes", ring+32*i+24, 20+i, 40+i) for i in order], "deque release")


def message(h):
    obj, buf, ptr = h.alloc(24), h.alloc(256), h.alloc(128)
    events = tracker(h)
    for a, (stride, lt, mt) in DROP_LOOP.items():
        events.clear()
        put(h, obj, 4, buf, 3)
        h.hooks[mt if h.mac else lt] = lambda u: events.append(u.reg_read(DI))
        h.call(site(h, a), (obj,))
        expect(events, [buf+stride*i for i in range(3)], f"element loop {a:#x}")

    for a, stride, tags in ((0x534120, 32, (niche(h), niche(h, 1))),
                            (0x534240, 24, (niche(h),)), (0x534420, 24, ())):
        caps = (13, 0, *tags, 17)
        put(h, obj, 7, buf, len(caps))
        for i, cap in enumerate(caps):
            put(h, buf+i*stride, cap, ptr+16*i, 3)
        events.clear()
        h.call(site(h, a), (obj,))
        expect(events, [("free", ptr, 13, 1), ("free", ptr+16*(len(caps)-1), 17, 1)],
               f"vector contents {a:#x}")

    # Four variant tags and the ordinary byte vector differ in cleanup.
    for i in range(4):
        put(h, buf+i*32, 2**63+(0 if h.mac else 1)+i, 5+i, ptr+16*i, 1)
    put(h, buf+128, 21, ptr+64, 2)
    put(h, obj, 5, buf, 5)
    events.clear()
    h.call(site(h, 0x534570), (obj,))
    expect(events, [("free", ptr+16, 6, 1), ("free", ptr+48, 8, 1),
                    ("free", ptr+64, 21, 1)], "retry variants")

    items = h.alloc(128)
    put(h, items, 7, ptr, 3)
    put(h, items+32, niche(h), ptr+16, 2)
    put(h, items+64, niche(h, 1), 15, ptr+32, 4)
    put(h, buf, 4, items, 3, 9, ptr+48, 2)
    put(h, buf+48, 0, 8, 0, niche(h), ptr+64, 3)
    put(h, obj, 2, buf, 2)
    events.clear()
    h.call(site(h, 0x534290), (obj,))
    expect(events, [("free", ptr+48, 9, 1), ("free", ptr, 7, 1),
                    ("free", ptr+32, 15, 1), ("free", items, 128, 8)], "entry fields")

    # The optional outer owner, unlike Vec::drop, releases the backing allocation.
    for cap in (niche(h), 5):
        put(h, obj, cap, buf, 3)
        put(h, buf, 6, ptr, 2, niche(h), ptr+16, 2, 9, ptr+32, 3)
        events.clear()
        h.call(site(h, 0x539460), (obj,))
        expected = [("free", ptr, 6, 1), ("free", ptr+32, 9, 1), ("free", buf, 120, 8)]
        expect(events, expected if cap == 5 else [], "outer option")


def request(h):
    events = tracker(h)
    vt, obj, ptr, other = release(h, events), h.alloc(120), h.alloc(16), h.alloc(32)
    for kind in (0, 1, 2):
        put(h, other, vt, 10, 11, 12)
        put(h, obj, kind, other, vt, 20, 21, 22, vt, 30, 31, 32)
        events.clear()
        h.call(site(h, 0x53b310), (obj,))
        expected = [] if kind < 2 else [("bytes", other+24, 10, 11), ("free", other, 32, 8)]
        expected += [("bytes", obj+40, 20, 21), ("bytes", obj+72, 30, 31)]
        expect(events, expected, "URI fields")
        for method in (9, 10):
            put(h, obj+88, method, ptr, 7)
            events.clear()
            h.call(site(h, 0x53b5f0), (obj,))
            before = [("free", ptr, 7, 1)] if method == 10 else []
            expect(events, before+expected, "method before URI")
    for tag, size in ((9, 7), (10, 0), (10, 7), (255 if h.mac else 11, 7)):
        put(h, obj, tag, ptr, size)
        events.clear()
        h.call(site(h, 0x53bcd0), (obj,))
        expect(events, [("free", ptr, size, 1)] if tag == 10 and size else [], "optional method")


def pending(h):
    events = tracker(h)
    vt, inner, obj, child = h.alloc(32), h.alloc(24), h.alloc(144), h.alloc(24)
    dtor = h.RET_SENTINEL+0x200
    h.hooks[dtor] = lambda u: events.append(("drop", u.reg_read(DI)))
    # The tag for the error arm is not the same in both builds.
    h.hooks[0x1d53b0 if h.mac else 0x52b780] = lambda u: events.append(("response", u.reg_read(DI)))
    for tag in (0, 0xffffffff if h.mac else 3):
        for size in (0, 17):
            put(h, obj, tag, inner)
            put(h, inner, child, vt)
            put(h, vt, dtor, size, 1)
            events.clear()
            h.call(site(h, 0x5294e0), (obj,))
            error = [("drop", child)] + ([("free", child, size, 1)] if size else []) + [("free", inner, 24, 8)]
            expect(events, error if tag else [("response", obj)], "oneshot result")

    refs = h.alloc(16)
    h.hooks[0x3044c0 if h.mac else 0x696fc0] = lambda u: events.append(("timer", u.reg_read(DI)))
    h.hooks[0x304120 if h.mac else 0x695d80] = lambda u: events.append(("last", u.reg_read(DI)))
    put(h, vt+24, dtor)
    events.clear()
    h.call(site(h, 0x5291d0), (0,))
    expect(events, [], "absent timer")
    for count, armed, present in ((2, 0, True), (1, 1, True), (1, 1, False)):
        put(h, refs, count)
        put(h, obj+16, refs, armed)
        put(h, obj+64, vt if present else 0, child)
        events.clear()
        h.call(site(h, 0x5291d0), (obj,))
        expected = [("timer", obj)]
        if count == 1:
            expected.append(("last", obj+16))
        if armed and present:
            expected.append(("drop", child))
        expect((word(h, refs), events), (count-1, expected+[("free", obj, 112, 8)]), "timer ownership")

    data = release(h, events)
    put(h, vt, dtor, 11, 1)
    for active, some, bytes_body in ((0, 1, 1), (1, 0, 1), (1, 1, 1), (1, 1, 0)):
        put(h, obj, some, data if bytes_body else 0, child, vt, 47)
        events.clear()
        h.call(site(h, 0x52b920), (obj, active))
        expected = [("bytes", obj+32, child, vt)] if bytes_body else [("drop", child), ("free", child, 11, 1)]
        expect((word(h, obj), events), (0 if active else some, expected if active and some else []),
               "guard clears only when armed")


def clones(h):
    # Deliberately reserve more space than len and use unstructured bytes.
    # No protocol parsing or cryptographic routines are called.
    src, out = h.alloc(24), h.alloc(24)
    for a, stride in ((0x533b00, 24), (0x533350, 32), (0x533570, 112)):
        put(h, src, 0, 8, 0)
        h.call(site(h, a), (out, src))
        expect(words(h, out, 3), (0, 8, 0), "empty vector")
        raw = h.alloc(stride*4)
        put(h, src, 4, raw, 2)
        leaf = block(h, b"A\0B")
        put(h, raw, 9, leaf, 3)
        put(h, raw+stride, 0, 1, 0)
        if stride == 32:
            put(h, raw+24, 0x11223344)
            put(h, raw+stride, niche(h), leaf, 3, 0x778899aa)
        if stride == 112:
            branch, arr = h.alloc(32), block(h, b"12345678")
            put(h, branch, 7, leaf, 3, 0x2132)
            put(h, raw+24, 2, arr, 1, 0x345)
            put(h, raw+56, 1, branch, 1, niche(h), 1, 0, 0x4a)
            put(h, raw+stride, niche(h), 7, leaf, 3, 0x7123)
        h.call(site(h, a), (out, src))
        cap, dst, n = words(h, out, 3)
        expect((cap, n, dst != raw), (2, 2, True), f"outer clone {a:#x}")

        def copied(v, item, p, data):
            cap, addr, length = words(h, v, 3)
            expect((cap, length, addr != p), (len(data)//item, len(data)//item, True), "length vs capacity")
            expect(bytes(h.uc.mem_read(addr, len(data))), data, "cloned bytes")

        copied(dst, 1, leaf, b"A\0B")
        if stride == 24:
            expect(words(h, dst+24, 3), (0, 1, 0), "empty element")
        if stride == 32:
            expect(word(h, dst+24) & 0xffffffff, 0x11223344, "inline field")
            expect(words(h, dst+stride, 3), (niche(h), leaf, 3), "borrowed range")
        if stride == 112:
            copied(dst+24, 8, arr, b"12345678")
            cap2, inner, n2 = words(h, dst+56, 3)
            expect((cap2, inner != branch, n2), (1, True, 1), "nested clone")
            copied(inner, 1, leaf, b"A\0B")
            expect((word(h, dst+80), word(h, dst+104)&255), (niche(h), 0x4a), "payload tail")
            expect(word(h, dst+stride), niche(h), "alternate payload")
            copied(dst+stride+8, 1, leaf, b"A\0B")


def controls(elf, mac):
    # Change just one field or instruction in a fresh private Linux image.
    # A fault, timeout or a different failure is never a successful control.
    cases = (
        (extras, 0x962f38, 0x528a00, 0x528c20, 8, "chain"),
        (pending, 0x52920e, 0x70, 0x68, 1, "timer ownership"),
        (pending, 0x5294ea, 3, 2, 1, "oneshot result"),
        (pending, 0x52b92b, 1, 2, 1, "guard clears only when armed"),
        (debug, 0x963550, 0x5542d0, 0x5548f0, 8, "element table"),
        (debug, 0x533297, 2, 1, 1, "debug loop 0x533250"),
        (deque, 0x532815, 0x96, 0x92, 1, "deque grow"),  # Equal wrapped lengths.
        (deque, 0x534831, 0xf8, 0xf0, 1, "deque release"),
        (clones, 0x533ba8, 0x10, 0, 1, "length vs capacity"),
        (message, 0x53449b, 64, 40, 1, "element loop 0x534470"),
        (message, 0x5394cc, 3, 2, 1, "outer option"),
        (request, 0x53bcd4, 11, 12, 1, "optional method"),
    )
    for run, addr, old, new, size, label in cases:
        h = Guest(elf, False)
        expect(bytes(h.uc.mem_read(addr, size)), old.to_bytes(size, "little"), f"control bytes {addr:#x}")
        h.uc.mem_write(addr, new.to_bytes(size, "little"))
        try:
            if run is debug:
                run(h, elf, mac)
            else:
                run(h)
        except Mismatch as exc:
            if not str(exc).startswith(label+":"):
                raise
        else:
            raise Mismatch(f"missed control {addr:#x} {label}")
        # Guest/Unicorn hook cycles otherwise retain a full image per control.
        del h
        gc.collect(0)
    return len(cases)


# Keep names observational. An Intel symbol identifies a witness, not a
# guarantee that all Linux uses have the same generic parameter.
DETAIL = {
    0x5287c0: "24 B envelope then 40 B chain, preserves trailing field",
    0x528910: "chain slot +32, old first then new, 0x5289bb calls 0x555ee0",
    0x528a00: "chain slot +24, clones nested links and owned bytes",
    0x528b40: "envelope slot +32, 0x528bdc calls 0x555ee0, drops displaced bytes",
    0x5291d0: "null or timer drop, decrement refs, last owner, 112 B box",
    0x5294e0: "oneshot send x2, tag 3 vs 0xffffffff, response tail vs 24 B error box",
    0x52b920: "clear only when armed, byte buffer or dynamic body release",
    0x5327e0: "GOT 0x9bc478, 8 B elements, 8 to 16, both moves and tie",
    0x533350: "32 B, copies owned bytes, preserves borrowed pointer and tag",
    0x533570: "112 B, two branches, 8 B array and nested clone to 0x533350",
    0x533b00: "24 B, empty or deep byte copy, three names for one Mac body",
    0x5340e0: "40 B stride to 0x531f00, twice per Message call sequence",
    0x534120: "32 B, skip zero and two niche tags",
    0x534240: "24 B, skip zero and borrowed tag",
    0x534290: "48 B, release data then 32 B child elements and child allocation",
    0x5343e0: "32 B stride to 0x532030",
    0x534420: "24 B owned bytes, skip zero, Message context",
    0x534470: "64 B stride to 0x531b70",
    0x534570: "32 B, four synthetic tags plus owned bytes, nested frees for indices 1 and 3",
    0x534790: "32 B elements, wrapped and contiguous drop via slot +24",
    0x539460: "absent or 24 B elements, skip borrowed, free backing allocation",
    0x53b310: "scheme tag 2 releases box then two byte fields",
    0x53b5f0: "method tag 10 first then tail call 0x53b310",
    0x53bcd0: "skip tag 11 vs 255, free nonempty tag 10",
}
TABLES = {0x528910: (CHAIN, 32), 0x528a00: (CHAIN, 24), 0x528b40: (ENV, 32)}


def evidence(mac):
    out = {}
    for a, m in sorted(MIRROR.items()):
        role = mac.by_addr[m][0].replace("core::ptr::drop_glue::", "core::ptr::drop_in_place::")
        if a in DEBUG:
            _, stride, _, _, pc, vt, nested, label = DEBUG[a]
            detail = (f"outer ref {pc:#x}, entries 0/3 stride {stride}, vtable {vt:#x} to {nested:#x} "
                      + (label or "Display/LowerHex/UpperHex"))
            cls, sub = STD, "spec-fmt"
        else:
            if a in TABLES:
                (lt, mt), slot = TABLES[a]
                origin = f"vt {lt:#x}/{mt:#x} +{slot}"
            else:
                _, left, right, _ = SITES[a]
                origin = f"calls {left:#x}/{right:#x}"
            detail = f"{origin}, {DETAIL[a]}"
            if a in METHODS or a == 0x5287c0:
                cls, sub = OTHER, "third-party"
            elif a in MESSAGE or a == 0x534790:
                cls, sub = STD, "spec-drop"
            elif a == 0x5327e0:
                role = "alloc::collections::vec_deque::VecDeque<T>::grow [8 B pool waiter path]"
                cls, sub = STD, "std-alloc"
            elif a in (0x533350, 0x533570, 0x533b00):
                cls, sub = STD, "spec-vec"
                if a == 0x533b00:
                    role = "alloc::vec::Vec<T>::clone [24 B byte-vector wrappers, three Mac aliases]"
            else:
                check(role.startswith("core::ptr::drop_in_place::"), "unassigned role")
                cls, sub = OTHER, "drop-glue"
        out[a] = cls, sub, role, m, detail
    return out


def verify(elf, sources=None):
    """Return Linux VA -> (class, subtype, role, Mac witness VA, detail).

    The common sources argument is accepted for callers. Only the two
    original images are used here, avoiding dependence on newer crates.
    """
    mac = MachO64(REPO_ROOT / ".reference/macos/libgraphwarrust-x86_64.dylib", "x64")
    check(sha256(mac.data).hexdigest() == MAC_SHA, "unexpected Intel Mac sample")
    calls(elf, mac)
    visits = []
    for image, intel in ((elf, False), (mac, True)):
        h = TraceGuest(image, intel)
        debug(h, elf, mac)
        extras(h)
        message(h)
        request(h)
        pending(h)
        clones(h)
        deque(h)
        check(all(h.visits.values()), "unexecuted witness")
        expect(tuple(h.visits[a] for a in (0x528910, 0x528a00, 0x528b40, 0x533350, 0x53b310)),
               (3, 3, 1, 3, 9), "nested dispatch, clone and tail calls")
        visits.append(h.visits)
    expect(visits[0], visits[1], "same entry counts")
    expect(controls(elf, mac), 12, "negative controls")
    expect((len(MIRROR), len(set(MIRROR.values()))), (31, 31), "distinct entries")
    return evidence(mac)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--sources", type=Path, help="optional for compatibility, unused")
    args = parser.parse_args()
    result = verify(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"), args.sources)
    for a, (cls, sub, role, ma, detail) in result.items():
        print(hex(a), cls, sub, role, hex(ma), detail, sep="\t")
    print(f"{len(result)} entries, Linux + Intel Mac, 12 negative controls passed", file=sys.stderr)


if __name__ == "__main__":
    main()
