#!/usr/bin/env python3
"""Check the seven M6 B std -> third-party suggestions on Linux and named macOS x64 bodies.

Called by teamwork_followup.py. Neither guest can access host I/O or the host
allocator. The M6 ledger only selects the input cohort.
"""
import csv
import hashlib
import struct

from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI,
    UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX,
)

from v2_task_d12_calls import MiniEmu, REPO_ROOT, check
from v3_gap_b5_game_server import MachO64


REF = REPO_ROOT / ".reference"
MAC_SHA = "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6"
THIRD = ("na:other", "third-party")
# Linux entry -> (macOS x64 VA, proposed class and subtype, external symbol fragments).
CASES = {
    0x6d1340: (0x34faf0, ("na:std-mono", "spec-io"), "chunked_transfer::encoder::Encoder", "SequentialWriter", "Write>::write_all"),
    0x6d1690: (0x34e9b0, ("na:other", "drop-glue"), "core::ptr::drop_glue", "SequentialReader", "BufReader"),
    0x6d23a0: (0x34f9d0, THIRD, "tiny_http::util::fused_reader::FusedReader", "Decoder", "Read>::read_vectored"),
    0x6d2450: (0x34f830, THIRD, "tiny_http::util::fused_reader::FusedReader", "EqualReader", "Read>::read_vectored"),
    0x6d2540: (0x34f920, THIRD, "tiny_http::util::fused_reader::FusedReader", "EqualReader", "Read>::read"),
    0x6d2600: (0x34fa80, THIRD, "tiny_http::util::fused_reader::FusedReader", "Decoder", "Read>::read"),
    0x862d20: (0x4cc110, THIRD, "clap_builder::builder::arg::Arg", "name_no_brackets"),
}
SOURCES = {
    "tiny_http-0.12.0/src/util/fused_reader.rs": "2c92bf51a069ec7d6aa647fb44709bbb013131c43cd1667a4a0d1784a57eab6b",
    "tiny_http-0.12.0/src/util/equal_reader.rs": "7d7916b42316d745c12185509fa5719dd9a032fef1c19fe8057b154f48e8db55",
    "tiny_http-0.12.0/src/util/sequential.rs": "5ad84c87bd412edec8b289639d6d21486201e84f25a7edc1be4284be59c5570c",
    "clap_builder-4.5.11/src/builder/arg.rs": "4d66672889fe5e7aaedae26cccdbe118f091628b09c54edd1dce9793866a5891",
    "chunked_transfer-1.5.0/src/decoder.rs": "e6df82dca0f409e866898464cb83d65cefb8d99b08109b77501444ff0c5ca5ec",
    "chunked_transfer-1.5.0/src/encoder.rs": "1f645db6731b69d0394cb2e06250ea1de7a07c348aacc50df07b593421846953",
}


class Mismatch(RuntimeError):
    pass


def expect(got, wanted, label):
    if got != wanted:
        raise Mismatch(f"{label}: {got!r} != {wanted!r}")


def static(elf, mac):
    with (REPO_ROOT / "re/fixtures/teamwork_coverage.tsv").open(encoding="utf-8") as f:
        selected = [(int(r["addr"], 16), int(r["fde_start"], 16), int(r["fde_end"], 16))
                    for r in csv.DictReader(f, delimiter="\t") if r["audit_set"] == "B"
                    and r["cross_module"] == "yes" and r["triage_cls"] == "na:std-mono"
                    and r["reclassified_domain"] == "third-party-verified"]
    expect(selected, [(pc, pc, elf.fde_map[pc]) for pc in CASES], "M6 cohort and live FDEs")
    expect(elf.rel[0x9bac98], 0x3c2530, "positive GOT control")
    for table, size, scalar, vectored in (
        (0x974d48, 96, 0x6d2540, 0x6d2450), (0x974da0, 88, 0x6d2600, 0x6d23a0)
    ):
        expect((elf.u64(table+8), elf.u64(table+16), elf.rel[table+24], elf.rel[table+32]),
               (size, 8, scalar, vectored), "Read vtable")
    seq = "tiny_http-0.12.0/src/util/sequential.rs"
    for addr, suffix, lines in (
        (0x6d0330, seq, {117, 118}), (0x6d0970, seq, {159}),
        (0x6d0730, seq, {130, 134}), (0x6d0580, seq, {139, 143}),
        (0x6d0c20, "chunked_transfer-1.5.0/src/encoder.rs", {114, 122, 127}),
    ):
        expect({ln for p, ln, _ in elf.fn_locations(addr) if p.endswith("/"+suffix)}, lines, hex(addr))
    for pc, (addr, _, *labels) in CASES.items():
        name, = mac.by_addr[addr]
        check(all(term in name for term in labels), f"mac symbol drift at {addr:#x}")
        if pc in (0x6d2540, 0x6d2600):
            check(name.endswith("::read"), name)
    # Distinguish compiler-generated glue from Drop::drop, and the receiver from the sender.
    for caller, target, kind in ((0x6d1697, 0x6d0970, "call"), (0x6d16eb, 0x6d3f60, "call"),
                                 (0x6d16fa, 0x6d3da0, "jmp"), (0x6d143d, 0x6d1340, "call"),
                                 (0x862d94, 0x83b3c0, "call"), (0x862dbb, 0x865e10, "call")):
        ins = next(x for x in elf.disasm_fde(caller) if x.address == caller)
        expect((ins.mnemonic, ins.op_str), (kind, hex(target)), "direct edge")
    for callee, marker in ((0x34a610, "SequentialReader"), (0x3489a0, "mpmc::Receiver"),
                           (0x3485a0, "mpmc::Sender"), (0x498970, "name_no_brackets::{closure"),
                           (0x4bb350, "join_generic_copy")):
        check(marker in mac.by_addr[callee][0], f"symbol drift {callee:#x}")
    for caller, children in ((0x34e9b0, {0x34a610, 0x3489a0, 0x3485a0}),
                             (0x34faf0, {0x34ee20, 0x34faf0}), (0x4cc110, {0x498970, 0x4bb350})):
        check(children <= {t for _, t in mac.call_targets(mac.disasm_sym(caller))}, f"mac edges {caller:#x}")


def put(h, ptr, *words):
    h.uc.mem_write(ptr, struct.pack("<" + "Q"*len(words), *words))


def word(h, ptr):
    return struct.unpack("<Q", h.uc.mem_read(ptr, 8))[0]


class Guest(MiniEmu):
    """Reuse MiniEmu's call ABI with a contiguous, memory-only test image."""
    def __init__(self, binary, mac):
        self.mac = mac
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        image = bytearray(0xd00000)
        if mac:
            for addr, off, size in binary.segs:
                image[addr:addr+size] = binary.data[off:off+size]
        else:
            for addr, end, off, _ in binary.segs:
                image[addr:end] = binary.data[off:off+end-addr]
            for slot, target in binary.rel.items():
                struct.pack_into("<Q", image, slot, target)
        for ptr, size in ((0, len(image)), (self.STACK_BASE, self.STACK_SIZE),
                          (self.HEAP_BASE, self.HEAP_SIZE), (self.RET_SENTINEL, 0x1000)):
            self.uc.mem_map(ptr, size)
        self.uc.mem_write(0, bytes(image))
        self.heap_ptr = self.HEAP_BASE
        self.hooks = {}
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch)

        def realloc(uc):
            src, old, new = map(uc.reg_read, (DI, SI, CX))
            p = self.alloc(new)
            uc.mem_write(p, bytes(uc.mem_read(src, min(old, new))))
            return p

        def copy(uc):
            dst, src, count = map(uc.reg_read, (DI, SI, DX))
            check(count <= 256, "unexpected copy length")
            if count:
                uc.mem_write(dst, bytes(uc.mem_read(src, count)))
            return dst

        if not mac:
            put(self, 0x9ba638, self.RET_SENTINEL+0x100)
        self.hooks[0x5b2240 if mac else self.RET_SENTINEL+0x100] = copy
        self.hooks[0x196400 if mac else 0x5280a0] = lambda uc: 0
        self.hooks[0x1963c0 if mac else 0x528060] = lambda uc: self.alloc(uc.reg_read(DI))
        self.hooks[0x1963d0 if mac else 0x528070] = lambda uc: 0
        self.hooks[0x1963e0 if mac else 0x528080] = realloc

    def entry(self, pc):
        return CASES[pc][0] if self.mac else pc


def arg_names(h):
    out, arg, names = h.alloc(24), h.alloc(512), h.alloc(32)
    for i, buf in enumerate((b"test-id", b"foo", b"second")):
        p = h.alloc(len(buf))
        h.uc.mem_write(p, buf)
        put(h, arg+0x1e8 if not i else names+(i-1)*16, p, len(buf))
    for k, expected in enumerate((b"test-id", b"foo", b"<foo> <second>")):
        put(h, arg+0x160, names, k)
        h.call(h.entry(0x862d20), (out, arg))
        expect(bytes(h.uc.mem_read(word(h, out+8), word(h, out+16))), expected, "clap name")


def encoder(h):
    fn = h.entry(0x6d1340)
    obj, p, b = h.alloc(80), h.alloc(64), h.alloc(32)
    h.uc.mem_write(b, b"abcdef")
    put(h, obj+0x28, 64, p, 6, 3, 1)
    writes = []

    def sink(uc):
        src, buf, n = map(uc.reg_read, (DI, SI, DX))
        expect(src, obj, "writer")
        writes.append(bytes(uc.mem_read(buf, n)))
        return 0  # Linux write leaves rdx=n; the macOS write_all sink returns unit.

    h.hooks[0x34ac50 if h.mac else 0x6d0730] = sink
    expect((h.call(fn, (obj, b, 0))[0], writes), (0, []), "empty input")
    expect(h.call(fn, (obj, b, 5))[0], 0, "write_all")
    expect((writes, word(h, obj+0x38)), ([b"3\r\nabc\r\n", b"2\r\nde\r\n"], 6), "chunking")
    if not h.mac:
        # Force the outer write_all to handle an interrupted send and a different I/O error.
        for code, count, result in ((4, 2, 0), (5, 1, (5 << 32) | 2)):
            def inject(uc):
                writes.append(bytes(uc.mem_read(p+6, word(h, obj+0x38)-6)))
                put(h, obj+0x38, 6)
                return ((code << 32) | 2) if len(writes) == 1 else 0
            writes.clear()
            h.hooks[0x6d0c20] = inject
            expect((h.call(fn, (obj, b, 2))[0], writes), (result, [b"ab"]*count), "retry")


def reader(h, addr):
    equal = addr in (0x6d2450, 0x6d2540)
    vectored = addr in (0x6d2450, 0x6d23a0)
    obj, buf, iov = h.alloc(96), h.alloc(32), h.alloc(48)
    packet = bytearray(b"abcDEF" if equal else b"3\r\nabc\r\n0\r\n\r\nDEF")
    seq = obj if equal else obj+16
    put(h, seq+0x38, 3)  # Empty for the real SequentialReader drop path.
    put(h, iov, buf, 0, buf+2, 6, buf+16, 5)
    if equal:
        put(h, obj+0x58, 3)
    reads, drops, visited = [], [], []

    def source(uc):
        src, p, n = map(uc.reg_read, (DI, SI, DX))
        expect(src, seq, "inner reader")
        data = packet[:n]
        del packet[:len(data)]
        if data:
            uc.mem_write(p, bytes(data))
        uc.reg_write(DX, len(data))
        reads.append(n)
        return 0

    def visit(uc, pc, size, unused):
        visited.append((pc, uc.reg_read(DI) - obj))

    h.hooks[0x349f90 if h.mac else 0x6d0330] = source
    h.hooks[0x3485a0 if h.mac else 0x6d3da0] = lambda uc: drops.append(("sender", uc.reg_read(DI)-obj))
    h.hooks[0x348450 if h.mac else 0x6d3920] = lambda uc: drops.append(("signal", uc.reg_read(DI)-obj))
    glue = h.entry(0x6d1690)
    body = 0x34a610 if h.mac else 0x6d0970
    hooks = [h.uc.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc) for pc in (glue, body)]
    args = (obj, iov, 3) if vectored else (obj, buf+2, 6)
    for i, expected in enumerate((3, 0, 0)):
        expect(h.call(h.entry(addr), args), (0, expected), "read")
        expect(bytes(h.uc.mem_read(buf, 32)), b"\0\0abc" + bytes(27), "read bytes")
        expect(visited, [(glue, seq-obj), (body, seq-obj)] if i else [], "destructor path")
        if i:
            expected_tag = (2**64-1 if h.mac else 3) if equal else 2
            expect(word(h, obj), expected_tag, "fused EOF")
    for hook in hooks:
        h.uc.hook_del(hook)
    expect(packet, b"DEF", "trailing input")
    expect(reads, [3] if equal else [1]*3 + [3] + [1]*7, "read sizes")
    expect(drops, [("sender", 0), ("signal", 72)] if equal else [("sender", 16)], "field drops")


def dynamic(h):
    arg_names(h)
    encoder(h)
    for addr in (0x6d23a0, 0x6d2450, 0x6d2540, 0x6d2600):
        reader(h, addr)


def negatives(elf, mac):
    def rejected(action, label):
        try:
            action()
        except Mismatch as e:
            if not str(e).startswith(label + ":"):
                raise
        else:
            raise RuntimeError(f"missed negative control: {label}")

    a, b = 0x974d60, 0x974d68
    elf.rel[a], elf.rel[b] = elf.rel[b], elf.rel[a]
    try:
        rejected(lambda: static(elf, mac), "Read vtable")
    finally:
        elf.rel[a], elf.rel[b] = elf.rel[b], elf.rel[a]
    # Change only private guest memory, never either file. Each target has its own control.
    tests = [
        (0x6d1486, b"\x04", b"\x05", encoder, "retry"),
        (0x6d1697, bytes.fromhex("e8d4f2ffff"), b"\x90"*5, lambda h: reader(h, 0x6d2540), "destructor path"),
        (0x6d23ab, b"\x02", b"\x00", lambda h: reader(h, 0x6d23a0), "read"),
        (0x6d24c0, bytes.fromhex("48295358"), b"\x90"*4, lambda h: reader(h, 0x6d2450), "read"),
        (0x6d257c, bytes.fromhex("48295358"), b"\x90"*4, lambda h: reader(h, 0x6d2540), "read"),
        (0x6d2608, b"\x02", b"\x00", lambda h: reader(h, 0x6d2600), "read"),
        (0x29a9c4, b" ", b"|", arg_names, "clap name"),
    ]
    for pc, before, after, run, label in tests:
        h = Guest(elf, False)
        expect(bytes(h.uc.mem_read(pc, len(before))), before, "control precondition")
        h.uc.mem_write(pc, after)
        rejected(lambda: run(h), label)
    return len(tests) + 1


def verify(elf, sources=None):
    if sources:
        for path, sha in SOURCES.items():
            expect(hashlib.sha256((sources / path).read_bytes()).hexdigest(), sha, path)
    path = REF / "macos/libgraphwarrust-x86_64.dylib"
    expect(hashlib.sha256(path.read_bytes()).hexdigest(), MAC_SHA, "macOS x86_64")
    mac = MachO64(path, "x64")
    static(elf, mac)
    dynamic(Guest(elf, False))
    dynamic(Guest(mac, True))
    negatives(elf, mac)
    return {pc: (cls, sub, mac.by_addr[va][0], va) for pc, (va, (cls, sub), *_) in CASES.items()}
