#!/usr/bin/env python3
"""Audit the v3 Linux 0x59 and 0x81 network cohort against named Intel Mac witnesses.

The TLS-related entries use existing call edges, vtables and drop boundaries
only. Nine non-protocol helpers also run on synthetic data in Unicorn. The
host does not perform DNS, socket I/O, thread scheduling or real allocation
on behalf of the guests. Mac symbols do not establish exact Linux spelling.
"""
import argparse
from bisect import bisect_right
from copy import copy
from functools import cache
from hashlib import sha256
from pathlib import Path
import struct
import sys

from teamwork_io import DI, SI, DX, Guest, MAC_SHA, Mismatch, expect, put, word
from v2_task_d12_calls import LinuxElf, REPO_ROOT, check
from v3_gap_b5_game_server import MachO64

# Linux FDE -> Intel Mac symbol, subtype, identifying portion, verified context.
THIRD = "third-party"
DROP = "drop-glue"
CASES = {
    0x590f10: (0x20e4b0, "spec-str", "trim_matches::<&[char]>",
               "proxy calls 0x557f41/0x1aa7df, two-sided UTF-8 trims including a 17-character set"),
    0x5928f0: (0x1a6100, THIRD, "GaiResolver as reqwest::dns::resolve::Resolve>::resolve",
               "vt 0x9658c8/0x778c58, hyper-util dns.rs:121, returns boxed 8 B future"),
    0x592c00: (0x1dbe10, THIRD, "exec::Exec>::execute::<hyper_util::client::legacy::pool::IdleTask",
               "calls 0x5530d4/0x1b9ec5, boxes 80 B, dynamic dispatch with idle future vt"),
    0x592ea0: (0x1e4c00, "spec-fmt", "Arc<dyn core::error::Error",
               "OtherError formatter vt 0x968e80/0x778948, forwards Arc payload at align 8 or 32"),
    0x592fa0: (0x1dd770, "spec-drop", "drop_glue::<alloc::sync::Weak<dyn ",
               "unwind calls 0x597927/0x1e35c0, last weak only, multiple Arc aliases"),
    0x596b90: (0x1dcb10, DROP, "Option<rustls::client::ech::EchMode>",
               "TlsBackend tails 0x59549b/0x1df9f1 plus cleanup calls, 32 B child stride"),
    0x597100: (0x1dd7b0, DROP, "ArcInner<rustls::webpki::anchors::RootCertStore>",
               "cleanup calls 0x56ae74/0x1be354, 72 B element stride, nested deallocation"),
    0x597b90: (0x1e43f0, "spec-arc", "InnerClientHandle>>::drop_slow",
               "blocking GET calls 0x461724/0x28ac8, handle at +16 then weak release, 48 B allocation"),
    0x599ab0: (0x1e2450, THIRD, "blocking::client::Client>::builder",
               "blocking GET calls 0x46169f/0x28a3b, async builder then 30 s, Mac default alias"),
    0x59ae90: (0x1fd830, THIRD, "Verbose<hyper_rustls::stream::MaybeHttpsStream",
               "vt 0x96a188/0x77bba8 +88/+208, verbose 1104 B, drop to plain MaybeHttpsStream"),
    0x59af10: (0x1fd7c0, THIRD, "Verbose<reqwest::connect::rustls_tls_conn::RustlsTlsConn",
               "vt 0x96a368/0x77b7e8 +88/+208, verbose 1104 B, different drop and write targets"),
    0x59af70: (0x1f9070, THIRD, "MaybeHttpsStream<hyper_util::rt::tokio::TokioIo",
               "vt 0x96a098/0x77bab8 +88/+208, 1096 B, connection forwards to TcpStream"),
    0x59afe0: (0x1fd1f0, THIRD, "as reqwest::connect::TlsInfoFactory>::tls_info",
               "vt 0x96a098/0x77bab8 +120/+224, same receiver as connected and Write"),
    0x59d0d0: (0x1f62d0, DROP, "Option<rustls::msgs::handshake::CertificateChain>",
               "CommonState calls 0x59cc8d/0x1f706e followed by two ChunkVecBuffer drops, 24 B stride"),
    0x59da90: (0x1fdaf0, THIRD, "as hyper::rt::io::Write>::poll_write_vectored",
               "vt 0x96a098/0x77bab8 +56/+192 behind is_write_vectored, verbose wrapper edges"),
    0x59e940: (0x1fd3d0, THIRD, "reqwest::connect::verbose::Vectored as core::fmt::Debug",
               "refs 0x5a06e3/0x1fc1f2, formats 16 B slices with a shared byte limit, early error"),
    0x818f30: (0x2f7440, "spec-fmt", "&[u8] as core::fmt::Debug",
               "refs 0x81c3c0/0x823398 in neli, DebugList per byte via element vt 0x9ae7d0/0x785f38"),
}
# (Linux source, Intel Mac source, Linux target, Intel Mac target, opcode)
EDGES = (
    (0x557f41, 0x1aa7df, 0x590f10, 0x20e4b0, "call"),
    (0x55e0ce, 0x1f193e, 0x9658c8, 0x778c58, "lea"),
    (0x5928fa, 0x1a610d, 0x6698e0, 0x2dedd0, "call"),
    (0x592926, 0x1a6135, 0x9698b8, 0x775b58, "lea"),
    (0x5530d4, 0x1b9ec5, 0x592c00, 0x1dbe10, "call"),
    (0x592c67, 0x1dbe5f, 0x969a30, 0x7784a0, "lea"),
    (0x57ae5b, 0x1eb8a2, 0x1de0e4, 0x6097bb, "lea"),
    (0x57ae62, 0x1eb8a9, 0x968e80, 0x778948, "lea"),
    (0x597927, 0x1e35c0, 0x592fa0, 0x1dd770, "call"),
    (0x59549b, 0x1df9f1, 0x596b90, 0x1dcb10, "jmp"),
    (0x5955ba, 0x1dfb08, 0x596b90, 0x1dcb10, "call"),
    (0x56adf6, 0x1be2e9, 0x968550, 0x777210, "lea"),
    (0x56ae74, 0x1be354, 0x597100, 0x1dd7b0, "call"),
    (0x461724, 0x28ac8, 0x597b90, 0x1e43f0, "call"),
    (0x46174f, 0x28af0, 0x597b90, 0x1e43f0, "call"),
    (0x46169f, 0x28a3b, 0x599ab0, 0x1e2450, "call"),
    (0x599ab4, 0x1e2459, 0x55d970, 0x1f1230, "call"),
    (0x59cc8d, 0x1f706e, 0x59d0d0, 0x1f62d0, "call"),
    (0x59cc96, 0x1f7077, 0x59c760, 0x1f7490, "call"),
    (0x59cca2, 0x1f7083, 0x59c760, 0x1f7490, "call"),
)

# Both compilers emitted Write, Connection and TlsInfoFactory followed by
# a combined trait object that points back at all three original tables.
TABLES = (
    # Base VA, drop, size, scalar Write, vectored Write, connected, tls_info.
    ((0x96a098, 0x59b480, 1096, 0x5a3460, 0x59da90, 0x59af70, 0x59afe0),
     (0x77bab8, 0x1f6360, 1096, 0x1fc900, 0x1fdaf0, 0x1f9070, 0x1fd1f0)),
    ((0x96a188, 0x59b610, 1104, 0x59ff90, 0x5a0630, 0x59ae90, 0x5a38a0),
     (0x77bba8, 0x1f6cc0, 1104, 0x1fbf40, 0x1fc190, 0x1fd830, 0x1fc7a0)),
    ((0x96a368, 0x59bad0, 1104, 0x5a00b0, 0x5a0410, 0x59af10, 0x5a3740),
     (0x77b7e8, 0x1f6c70, 1104, 0x1fb720, 0x1fb920, 0x1fd7c0, 0x1fc640)),
)


def read(elf, mac, intel, addr, count):
    if intel:
        return struct.unpack_from("<" + "Q"*count, mac.data, mac.v2o(addr))
    return tuple(elf.rel.get(a, elf.u64(a)) for a in range(addr, addr+8*count, 8))


def wrappers(elf, mac):
    for left, right in TABLES:
        for intel, row in enumerate((left, right)):
            base, drop, size, write, vectored, connected, info = row
            vt = read(elf, mac, intel, base, 30)
            header = (drop, size, 8)
            for pos in (0, 8, 12, 16):
                expect(vt[pos:pos+3], header, f"receiver {base:#x}")
            expect((vt[3], vt[7], vt[11], vt[15]), (write, vectored, connected, info),
                   f"methods {base:#x}")
            expect(vt[20:], (*vt[3:8], base, connected, base+64, info, base+96),
                   f"upcast {base:#x}")
        receiver, = mac.by_addr[right[1]]
        check(receiver.startswith("core::ptr::drop_glue::<"), "receiver destructor")
        inner = receiver.removeprefix("core::ptr::drop_glue::<")[:-1]
        for a, method in zip(right[3:], ("poll_write", "poll_write_vectored", "connected", "tls_info")):
            name, = mac.by_addr[a]
            check(name.startswith("<"+inner+" as ") and name.endswith(">::"+method), hex(a))
        expect(elf.callees_of(left[5]), {0x670af0}, "Linux TcpStream target")
        expect({v for _, v in mac.call_targets(mac.disasm_sym(right[5]))}, {0x2dfdc0}, "Mac TcpStream target")
    for addr, target in ((0x59b610, 0x59b480), (0x59bad0, 0x59b9b0)):
        expect(elf.callees_of(addr), {target}, "verbose drop tail")
    expect(elf.callees_of(0x59da90), elf.callees_of(0x5a3460), "vectored vs scalar targets")
    expect(elf.callees_of(0x59da90), {0x53a720, 0x690b90}, "write dispatch")
    expect(elf.rel[0x9bd0a0], 0x59e940, "Vectored formatter")
    for pc in (0x5a037d, 0x5a059d, 0x5a06e3):
        i, = [i for i in elf.disasm_fde(pc) if i.address == pc]
        expect((i.mnemonic, elf.rip_target(i)), ("mov", 0x9bd0a0), hex(pc))
    for pc, a in ((0x1fc1f2, 0x1fc190), (0x1fba42, 0x1fb920), (0x1fbe12, 0x1fbcf0)):
        i, = [i for i in mac.disasm_sym(a) if i.address == pc]
        expect((i.mnemonic, elf.rip_target(i)), ("lea", 0x1fd3d0), hex(pc))
    check((0x1fc1a6, 0x1fdaf0) in mac.call_targets(mac.disasm_sym(0x1fc190)), "verbose forwarding")


def boundaries(elf, mac):
    expect(elf.rel[0x9bac98], 0x3c2530, "GOT control")
    for a, (m, _, marker, _) in CASES.items():
        code = elf.disasm_fde(a)
        expect((code[0].address, code[-1].address+code[-1].size), (a, elf.fde_map[a]), hex(a))
        expect(any(marker in symbol for symbol in mac.by_addr[m]), True, hex(m))

    for a, s in ((0x1aa780, "proxy::Proxy>::intercept"), (0x1f1630, "ClientBuilder>::build"),
                 (0x1b8ac0, "pool::Pooled<"), (0x1eb890, "other_error::OtherError"),
                 (0x1df880, "reqwest::tls::TlsBackend"), (0x1be150, "with_root_certificates"),
                 (0x28a20, "reqwest::blocking::get::<&str>"), (0x1f6cd0, "common_state::CommonState"),
                 (0x1c0cf0, "server_verifier::WebPkiServerVerifier"),
                 (0x1f7490, "rustls::vecbuf::ChunkVecBuffer"), (0x2dfdc0, "TcpStream as hyper_util"),
                 (0x2f74e0, "&u8 as core::fmt::Debug"), (0x1e0820, "drop_glue::<reqwest::blocking::client::InnerClientHandle>"),
                 (0x1e2450, "blocking::client::ClientBuilder as core::default::Default"),
                 (0x1f1230, "async_impl::client::ClientBuilder>::new"), (0x1fcd10, "verbose::Escape"),
                 (0x1e58d0, "GaiFuture"), (0x1a2f00, "GaiFuture"),
                 (0x1dec90, "pool::IdleTask"), (0x1bc100, "pool::IdleTask")):
        check(any(s in name for name in mac.by_addr[a]), hex(a))
    check(len(mac.by_addr[0x1e3540]) == 4 and all("Arc<dyn " in s and s.endswith("::drop_slow")
                                             for s in mac.by_addr[0x1e3540]), "Arc alias set")
    expect(elf.rd(0x1de0e4, 10), b"OtherError", "Linux tuple")
    expect(mac.data[mac.v2o(0x6097bb):mac.v2o(0x6097bb)+10], b"OtherError", "Mac tuple")
    for a, suffix, line in ((0x557ee0, "reqwest-0.12.5/src/proxy.rs", 839),
                            (0x55de70, "reqwest-0.12.5/src/async_impl/client.rs", 306),
                            (0x6698e0, "hyper-util-0.1.6/src/client/legacy/connect/dns.rs", 121),
                            (0x551e70, "hyper-util-0.1.6/src/client/legacy/pool.rs", 349),
                            (0x54d3b0, "hyper-util-0.1.6/src/client/legacy/pool.rs", 470),
                            (0x5a0630, "reqwest-0.12.5/src/connect.rs", 1174),
                            (0x5a00b0, "reqwest-0.12.5/src/connect.rs", 1159),
                            (0x81c0d0, "neli-0.6.4/src/socket.rs", 583), (0x823230, "neli-0.6.4/src/err.rs", 44)):
        check(any(f.endswith(suffix) and n == line for f, n, _ in elf.fn_locations(a)), suffix)
    for left, right, ltarget, rtarget, opcode in EDGES:
        i, = [i for i in elf.disasm_fde(left) if i.address == left]
        ref = elf.rip_target(i)
        dest = ref if opcode == "lea" else elf.rel[ref] if ref else int(i.op_str, 16)
        expect((i.mnemonic, dest), (opcode, ltarget), hex(left))
        parent = mac.sorted_addrs[bisect_right(mac.sorted_addrs, right)-1]
        j, = [j for j in mac.disasm_sym(parent) if j.address == right]
        expect((j.mnemonic, elf.rip_target(j) if opcode == "lea" else int(j.op_str, 16)),
               (opcode, rtarget), hex(right))

    for a, stride in ((0x596b90, 32), (0x597100, 72), (0x59d0d0, 24)):
        expect(elf.callees_of(a), {0x528070}, "only deallocator in Linux targets")
        for ins, dealloc in ((elf.disasm_fde(a), 0x9ba5a0), (mac.disasm_sym(CASES[a][0]), 0x1963d0)):
            check(any(i.mnemonic == "add" and i.op_str.endswith(", "+hex(stride)) for i in ins), "drop stride")
            check(any(i.mnemonic == "jmp" and (i.op_str == hex(dealloc) or elf.rip_target(i) == dealloc)
                      for i in ins), "deallocation tail")
    for pc in (0x81c3c0, 0x823398):
        i, = [i for i in elf.disasm_fde(pc) if i.address == pc]
        expect((i.mnemonic, elf.rip_target(i)), ("lea", 0x818f30), "neli Debug")
    for left, right, size, align, ld, rd, lf, rf in (
            (0x9658c8, 0x778c58, 0, 1, 0, 0, 0x5928f0, 0x1a6100),
            (0x9698b8, 0x775b58, 8, 8, 0x5906d0, 0x1a2f00, 0x59ace0, 0x1e58d0),
            (0x969a30, 0x7784a0, 80, 8, 0x5947d0, 0x1dec90, 0x54d3b0, 0x1bc100),
            (0x968550, 0x777210, 72, 8, 0x567050, 0x1c0cf0, 0x5704f0, 0x1c5ff0),
            (0x968e80, 0x778948, 8, 8, 0, 0, 0x592ea0, 0x1e4c00),
            (0x9ae7d0, 0x785f38, 8, 8, 0, 0, 0x818f00, 0x2f74e0)):
        expect(read(elf, mac, False, left, 4), (ld, size, align, lf), hex(left))
        expect(read(elf, mac, True, right, 4), (rd, size, align, rf), hex(right))
    for instructions, targets in ((elf.disasm_fde(0x818f00), [0x92b2b0, 0x92ec90, 0x92ee50]),
                                  (mac.disasm_sym(0x2f74e0), [0x57dd00, 0x5813b0, 0x5814c0])):
        jumps = [elf.rel[elf.rip_target(i)] if elf.rip_target(i) else int(i.op_str, 16)
                 for i in instructions if i.mnemonic == "jmp"]
        expect(jumps, targets, "Display/LowerHex/UpperHex")
        expect([i.op_str for i in instructions if i.mnemonic == "test"],
               ["eax, 0x2000000", "eax, 0x4000000"], "Debug flags")
    for method, m in zip(("Display", "LowerHex", "UpperHex"), (0x57dd00, 0x5813b0, 0x5814c0)):
        expect(mac.by_addr[m], [f"<u8 as core::fmt::{method}>::fmt"], "u8 formatting")
    for code in (elf.disasm_fde(0x92b2b0), mac.disasm_sym(0x57dd00)):
        check(any(i.mnemonic == "movzx" and i.op_str.endswith("byte ptr [rdi]") for i in code), "u8 load")
    wrappers(elf, mac)

class Probe(Guest):
    def __init__(self, binary, mac):
        super().__init__(binary, mac)
        self.trace = []

    def side(self, linux, intel):
        return intel if self.mac else linux

    def run(self, a, *args):
        pc = self.side(a, CASES[a][0])
        check(pc not in self.hooks, "do not stub the target")
        self.trace.append(a)
        return self.call(pc, args)

    def data(self, b):
        p = self.alloc(len(b))
        self.uc.mem_write(p, b)
        return p


def bytes_at(uc, p, n):
    check(n <= 256, "synthetic input size")
    return bytes(uc.mem_read(p, n))


def trims(h):
    # Include a UTF-8 interior and a match beyond the first 16 pattern entries.
    for s, chars, remaining in (("", "x", ""), ("xxyxx", "x", "y"), ("[]xy]", "[]", "xy"),
                                ("α😀α", "α", "😀"), ("🐍x🐍", "0123456789abcdef🐍", "x"),
                                ("xxx", "x", ""), (" x ", "", " x ")):
        data = s.encode()
        base = h.data(data)
        pattern = h.data(b"".join(struct.pack("<I", ord(c)) for c in chars))
        p, size = h.run(0x590f10, base, len(data), pattern, len(chars))
        check(base <= p <= p+size <= base+len(data), "trim returns borrowed slice")
        expect(bytes_at(h.uc, p, size), remaining.encode(), "trim UTF-8")


def futures(h):
    # Only synthetic future values cross the guest's allocation boundary.
    h.hooks[h.side(0x6698e0, 0x2dedd0)] = lambda _: 0x12345
    f, vt = h.run(0x5928f0, h.alloc(8), h.alloc(24))
    expect((word(h, f), vt), (0x12345, h.side(0x9698b8, 0x775b58)), "resolver box")
    obj, arc, vt, buf = h.alloc(16), h.alloc(96, 32), h.alloc(32), h.data(bytes(range(80)))
    put(h, obj, arc, vt)
    events = []

    def submit(uc):
        p, b, v = map(uc.reg_read, (DI, SI, DX))
        check(b != buf, "idle task must be moved")
        events.append((p, bytes_at(uc, b, 80), v))

    slot = h.RET_SENTINEL+0x200
    h.hooks[slot] = submit
    put(h, vt, 0, 32, 32, slot)
    h.run(0x592c00, obj, buf)
    expect(events, [(arc+32, bytes(range(80)), h.side(0x969a30, 0x7784a0))], "idle task")
    ref, fmt = h.alloc(8), h.alloc(64)
    put(h, ref, obj)
    h.hooks[slot] = lambda u: events.append((u.reg_read(DI), u.reg_read(SI))) or 1
    for align in (8, 32):
        put(h, vt, 0, 32, align, slot)
        result, _ = h.run(0x592ea0, ref, fmt)
        expect((events[-1], result), ((arc+max(16, align), fmt), 1), "Arc Debug dispatch")


def clients(h):
    # Observe the async builder call before the blocking timeout write.
    obj = h.data(b"\x55"*820)
    prefix = h.side(0x318, 0x300)
    events = []

    def builder(uc):
        expect(bytes_at(uc, obj+prefix, 12), b"\x55"*12, "timeout not yet set")
        events.append(("builder", uc.reg_read(DI)))

    h.hooks[h.side(0x55d970, 0x1f1230)] = builder
    ret, _ = h.run(0x599ab0, obj)
    expect((ret, events), (obj, [("builder", obj)]), "async builder first")
    expect(bytes_at(h.uc, obj+prefix-1, 14), b"\x55"+struct.pack("<QI", 30, 0)+b"\x55", "timeout")

    def release(uc):
        events.append(("free", *map(uc.reg_read, (DI, SI, DX))))

    h.hooks[h.side(0x528070, 0x1963d0)] = release
    h.hooks[h.side(0x596560, 0x1e0820)] = lambda u: events.append(("drop", u.reg_read(DI)))
    ptr, heap, vt = h.alloc(8), h.alloc(128, 32), h.alloc(32)
    put(h, ptr, heap)
    for weak in (2, 1):
        events.clear()
        put(h, heap, 0, weak)
        h.run(0x597b90, ptr)
        wanted = [("drop", heap+16)] + ([("free", heap, 48, 8)] if weak == 1 else [])
        expect((events, word(h, heap+8)), (wanted, weak-1), "blocking handle release")
    for align, layout in ((1, 40), (32, 64)):
        events.clear()
        put(h, vt, 0, 21, align, 0)
        put(h, heap, 0, 2)
        h.run(0x592fa0, -1, vt)
        h.run(0x592fa0, heap, vt)
        expect((events, word(h, heap+8)), ([], 1), "weak sentinel or retained")
        h.run(0x592fa0, heap, vt)
        expect(events, [("free", heap, layout, max(align, 8))], "weak layout")


def formats(h):
    obj, spans, fmt = h.alloc(24), h.alloc(48), h.alloc(64)
    data = h.data(b"abCDEFxy")
    put(h, spans, data, 2, data+2, 4, data+6, 2)
    seen = []

    def escape(uc):
        ref = uc.reg_read(DI)
        expect(uc.reg_read(SI), fmt, "verbose formatter")
        seen.append(bytes_at(uc, word(h, ref), word(h, ref+8)))
        return int(fail and len(seen) == 2)

    h.hooks[h.side(0x59e780, 0x1fcd10)] = escape
    for limit, fail, parts in ((0, False, []), (5, False, [b"ab", b"CDE"]),
                               (8, False, [b"ab", b"CDEF", b"xy"]), (8, True, [b"ab", b"CDEF"])):
        seen.clear()
        put(h, obj, spans, 3, limit)
        ret, _ = h.run(0x59e940, obj, fmt)
        expect((ret & 255, seen), (int(fail), parts), "vectored formatting")

    def entry(uc):
        expect(uc.reg_read(DX), h.side(0x9ae7d0, 0x785f38), "byte vt")
        seen.append(word(h, uc.reg_read(SI))-data)

    h.hooks[h.side(0x9229d0, 0x5757f0)] = lambda u: seen.append("start")
    h.hooks[h.side(0x921e40, 0x574c20)] = entry
    h.hooks[h.side(0x921fa0, 0x574d80)] = lambda u: seen.append("finish") or 1
    for count in (0, 3):
        seen.clear()
        put(h, obj, data, count)
        ret, _ = h.run(0x818f30, obj, fmt)
        expect((ret & 255, seen), (1, ["start", *range(count), "finish"]), "DebugList")


def dynamic(elf, mac):
    traces = []
    for binary, intel in ((elf, False), (mac, True)):
        h = Probe(binary, intel)
        trims(h)
        futures(h)
        clients(h)
        formats(h)
        traces.append(h.trace)
    expect(traces[0], traces[1], "same helper calls")
    expect(len(set(traces[0])), 9, "distinct helpers")

def negatives(elf, mac):
    # Deliberate substitutions use copies. Reject on the specified invariant.
    substitutions = (
        (0x9bac98, 0x3c2531, "GOT control"),
        (0x9658e0, 0x592c00, "0x9658c8"),
        (0x9698d0, 0x54d3b0, "0x9698b8"),
        (0x969a48, 0x59ace0, "0x969a30"),
        (0x968e98, 0x818f30, "0x968e80"),
        (0x968550, 0x597100, "0x968550"),
        (0x9bbda8, 0x599ab0, "0x461724"),
        (0x9bbe20, 0x597b90, "0x46169f"),
        (0x96a0d0, 0x59da80, "methods 0x96a098"),
        (0x96a0f0, 0x59ae90, "methods 0x96a098"),
        (0x96a178, 0x59af70, "upcast 0x96a098"),
        (0x96a1e0, 0x59af10, "methods 0x96a188"),
        (0x96a438, 0x59ae90, "upcast 0x96a368"),
        (0x9bd0a0, 0x818f30, "Vectored formatter"),
        (0x9ae7e8, 0x818f30, "0x9ae7d0"),
        (0x9bb9a8, 0x92ee50, "Display/LowerHex/UpperHex"),
    )

    def reject(left, right, label):
        try:
            boundaries(left, right)
        except Mismatch as ex:
            if not str(ex).startswith(label+":"):
                raise
        else:
            raise Mismatch(f"missed reassignment at {label}")

    for slot, target, label in substitutions:
        altered = copy(elf)
        check(elf.rel[slot] != target, "unchanged negative input")
        altered.rel = {**elf.rel, slot: target}
        reject(altered, mac, label)

    # Plausible wrong trim, Arc, and nested drop identities.
    aliases = ((0x20e4b0, 0x20e210), (0x1dd770, 0x1e3540), (0x1dcb10, 0x24a030),
               (0x1dd7b0, 0x23ffb0), (0x1f62d0, 0x26f670))
    for target, alias in aliases:
        altered = copy(mac)
        altered.by_addr = {**mac.by_addr, target: mac.by_addr[alias]}
        reject(elf, altered, hex(target))
    return len(substitutions)+len(aliases)


def verify(elf, sources=None):
    """Return {Linux VA: (class, subtype, estimated role, Mac witness, observations)}."""
    mac = MachO64(REPO_ROOT / ".reference/macos/libgraphwarrust-x86_64.dylib", "x64")
    expect(sha256(mac.data).hexdigest(), MAC_SHA, "Intel Mac sample")
    # Only relocation and symbol tables change in negative controls.
    view, intel = copy(elf), copy(mac)
    view.disasm_fde = cache(elf.disasm_fde)
    intel.disasm_sym = cache(mac.disasm_sym)
    boundaries(view, intel)
    dynamic(elf, mac)
    expect(negatives(view, intel), 21, "negative controls")
    result = {}
    for a, (m, sub, _, detail) in CASES.items():
        role = mac.by_addr[m][0].replace("core::ptr::drop_glue::", "core::ptr::drop_in_place::")
        if a == 0x592fa0:
            role = "core::ptr::drop_in_place::<alloc::sync::Weak<dyn _, &alloc::alloc::Global>>"
        if a == 0x599ab0:
            role = "reqwest::blocking::client::Client::builder / ClientBuilder::default"
        cls = "na:std-mono" if sub.startswith("spec-") else "na:other"
        result[a] = cls, sub, role, m, detail
    expect((len(result), len({v[3] for v in result.values()})), (17, 17), "distinct helpers")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--sources", type=Path, help="unused, accepted for compatibility")
    options = parser.parse_args()
    rows = verify(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"), options.sources)
    for a, (cls, sub, name, witness, note) in rows.items():
        print(hex(a), cls, sub, name, hex(witness), note, sep="\t")
    print("17 Linux + Mac entries, 9 synthetic probes per image, 21 negative controls passed", file=sys.stderr)
