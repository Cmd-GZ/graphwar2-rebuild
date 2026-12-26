#!/usr/bin/env python3
"""Recheck the 17 Linux I/O candidates at 0x6d.... against the supplied 2.0.60 libraries.

All dynamic calls run inside isolated Unicorn memory, including imported
functions, allocator and thread callbacks. No threads or sockets are started.
Optional --rustc builds inert comparison objects. No object is loaded.
"""
import argparse
import gc
import hashlib
from pathlib import Path
import struct
import subprocess
import tempfile

from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

from teamwork_io import Guest, MAC_SHA, Mismatch, REF, SOURCES, expect, put, word
from teamwork_std_oracle import image, original
from v2_task_d12_calls import LinuxElf, check
from v3_gap_b5_game_server import MachO64

STD, OTHER = "na:std-mono", "na:other"
# VA -> (class, subtype, role, named Intel Mac witness or 0, scope of observations).
# Names describe roles at these call sites. They are not unique demanglings of Linux code.
ROWS = {
    0x6d0bb0: (OTHER, "third-party", "chunked_transfer::encoder::Encoder::with_chunks_size",
               0x34efb0, "raw_print calls constructor. Six zero bytes, u32 maximum, no flush after write."),
    0x6d11d0: (STD, "spec-io", "std::io::Read::read_to_string [FusedReader<Decoder<SequentialReader<_>>>]",
               0x34ffc0, "Read vtable +56. Valid chunk appends three bytes, invalid UTF-8 restores length."),
    0x6d3f60: (STD, "spec-drop", "<std::sync::mpmc::Receiver<BufReader<RefinedTcpStream>> as Drop>::drop",
               0x3489a0, "SequentialReader and builder. Receiver counts +520/+392/+120 on Linux, +520/+392/+8 on Mac."),
    0x6d5e20: (STD, "spec-vec", "alloc::raw_vec::RawVecInner::try_allocate_in",
               0x34c800, "ClientConnection::next. Zero-sized, normal, zeroed, overflow and allocation failure."),
    0x6d6140: (OTHER, "third-party", "tiny_http::util::task_pool::TaskPool::new",
               0x3499f0, "from_listener worker. Four add_thread calls with no initial task. Allocations 80/96 B."),
    0x6d72a0: (OTHER, "drop-glue", "core::ptr::drop_in_place::<tiny_http::util::sequential::SequentialReaderBuilder<_>>",
               0x33ef10, "ClientConnection::new. At +40 tag 2 drops receiver, else drops buffer and stream."),
    0x6d76f0: (OTHER, "drop-glue", "core::ptr::drop_in_place::<tiny_http::util::refined_tcp_stream::RefinedTcpStream>",
               0x349150, "Both directional flags exercised before close. Distinct from inner Drop::drop. Duplicate Mac body."),
    0x6da570: (STD, "spec-rc", "alloc::sync::Arc<T>::drop_slow [tiny_http Server flag path]",
               0x34c1f0, "Strong count released by caller. Weak +8, sentinel, free 24/8. AtomicBool inferred at Server."),
    0x6dae20: (STD, "spec-str", "str::trim_start_matches::<char::is_whitespace>",
               0, "parse_header_value at util/mod.rs:37. All 25 White_Space code points. Trailing spaces survive."),
    0x6db480: (OTHER, "third-party", "<tiny_http::common::Method as FromStr>::from_str",
               0x345830, "ClientConnection::next via rbp. Nine names, custom ASCII, non-ASCII error. Error tags differ."),
    0x6dbde0: (STD, "spec-io", "std::os::unix::net::UnixListener::bind::<&PathBuf>",
               0x34af40, "Server::new. Synthetic socket, path, bind and listen failures. Close exactly on owned errors."),
    0x6dcbc0: (OTHER, "vtable-shim", "std::thread::lifecycle::spawn_unchecked [tiny_http TaskPool::add_thread] FnOnce shim",
               0x343860, "64-byte closure. Three capture words reach task_pool.rs worker, then Packet<()> release."),
    0x6dcd60: (OTHER, "vtable-shim", "std::thread::lifecycle::spawn_unchecked [tiny_http Server::from_listener] FnOnce shim",
               0x343670, "72-byte closure. Four capture words reach lib.rs worker, then Packet<()> release."),
    0x6dd800: (OTHER, "drop-glue", "core::ptr::drop_in_place::<Box<dyn FnMut() + Send>> [TaskPool path]",
               0x3503e0, "TaskPool::spawn. Optional slot 0 drop precedes nonzero release using vtable size and alignment."),
    0x6dd920: (STD, "spec-drop", "std::sync::MutexGuard<T> drop [by value, MessagesQueue::push]",
               0x3504e0, "Poison only on new panic. Linux unlock xchg, wake for state 2. Mac has a separate unlock call."),
    0x6de260: (STD, "spec-vec", "alloc::collections::vec_deque::VecDeque<Box<dyn FnMut() + Send>>::grow",
               0x351630, "TaskPool::spawn. Stride 16. Heads 0/1/2/3 become 0/1/6/7 after capacity doubles."),
    0x6de300: (STD, "spec-vec", "alloc::collections::vec_deque::VecDeque<tiny_http::util::messages_queue::Control<Message>>::grow",
               0x3516e0, "MessagesQueue::push. Stride 176. Heads 0/1/2/3 become 0/1/6/7 after capacity doubles."),
}

TINY = "tiny_http-0.12.0/src/"
FILES = {
    "lib.rs": "5545e94107ab9b4474ad8253d6367f0a20a696ad3f647c97136e21c2824b4a90",
    "client.rs": "8fcc6344c2259e91677c267cd9e022a316463a1b03bb805c0a2ec692ef94c898",
    "common.rs": "5cae33d9517acdf3f559488acbd4fd727b565ac5e10234b060d37f6398ef2c7b",
    "response.rs": "946c4aa551b7a16cc2ea5f86f8ae2ce9b9bda3faecb2f9d1057d5bc17cb2dbdc",
    "util/mod.rs": "107ceae83c9a10672be797a1805e13772f9c25e68b74e02bef6f45af85018293",
    "util/task_pool.rs": "08e3cc8139d1512bb751f828e9838579d8848607e7172ae41b4033d8ecc46fdb",
    "util/refined_tcp_stream.rs": "f1ee3a06ded63843209120d2d9bf94ae113bc781be91daedce7f5ce9e537a6a1",
    "util/messages_queue.rs": "ac283569e0e24d4f5ff7515a4c74ea08a2cc8439152a17dd1121030429ebcb4f",
    "util/sequential.rs": SOURCES[TINY + "util/sequential.rs"],
    "util/fused_reader.rs": SOURCES[TINY + "util/fused_reader.rs"],
}


def check_sources(sources):
    wanted = {TINY + k: v for k, v in FILES.items()}
    enc = "chunked_transfer-1.5.0/src/encoder.rs"
    wanted[enc] = SOURCES[enc]
    for f, sha in wanted.items():
        expect(hashlib.sha256((Path(sources) / f).read_bytes()).hexdigest(), sha, f)


def static(elf, mac):
    expect([elf.fde_map[p] - p for p in ROWS],
           [109, 37, 318, 162, 270, 100, 49, 33, 382, 366, 422, 409, 409, 90, 65, 152, 159], "Linux FDEs")
    for va, file, line in [
        (0x6c3bf0, "response.rs", 360), (0x6d7a30, "client.rs", 140),
        (0x6d9530, "client.rs", 59), (0x6d9b20, "util/mod.rs", 37),
        (0x6de750, "lib.rs", 253), (0x6d4b80, "lib.rs", 292), (0x6d4690, "util/task_pool.rs", 93),
        (0x6de580, "util/messages_queue.rs", 31), (0x6d6250, "util/task_pool.rs", 70),
    ]:
        check(any(s.endswith(TINY + file) and n == line for s, n, _ in elf.fn_locations(va)),
              f"{va:#x} missing {file}:{line}")
    for body, peers in [(0x6d5e20, (0x461050, 0x816230, 0x8589a0)), (0x6d76f0, (0x6cfde0, 0x6da000)),
                        (0x6dd920, (0x3c7590,)), (0x6da570, (0x43d1c0,))]:
        for p in peers:
            expect(original(elf, p)[0], original(elf, body)[0], f"normalized peer {p:#x}")

    def ins(at):
        return next(i for i in elf.disasm_fde(at) if i.address == at)

    for at, dst in [
        (0x6c45d3, 0x6d0bb0), (0x6d11eb, 0x6c75a0), (0x6d1697, 0x6d0970), (0x6d16eb, 0x6d3f60),
        (0x6d8c28, 0x6d5e20), (0x6d4b94, 0x6d6140), (0x6d993e, 0x6d72a0), (0x6d98c2, 0x6d76f0),
        (0x45f00b, 0x6da570), (0x6de9f3, 0x6da570), (0x6d9e24, 0x6dae20), (0x6de77c, 0x6dbde0),
        (0x6d604a, 0x6dc620), (0x6ded40, 0x6dc080), (0x6dcc4d, 0x6d4690), (0x6dcded, 0x6d4b80),
        (0x6d63e7, 0x6dd800), (0x6de716, 0x6dd920), (0x6d62c5, 0x6de260), (0x6de5ec, 0x6de300),
    ]:
        i = ins(at)
        rip = elf.rip_target(i)
        expect((i.mnemonic, elf.rel.get(rip) if rip is not None else int(i.op_str, 16)),
               ("call", dst), f"Linux edge at {at:#x}")
    expect((ins(0x6d72b7).mnemonic, ins(0x6d72b7).op_str), ("jmp", "0x6d3f60"), "builder receiver tail")
    check(any(s.endswith("sync/mpmc/zero.rs") and n == 287 for s, n, _ in elf.fn_locations(0x6c9950)),
          "zero channel disconnect")
    for at, slot in [(0x6dc997, 0x975c28), (0x6dc3fe, 0x975c08)]:
        i = ins(at)
        expect((i.mnemonic, elf.rip_target(i)), ("lea", slot), "thread table")
    # ClientConnection::next loads Method::from_str into rbp before calling the register.
    method = [i for i in elf.disasm_fde(0x6d7a30) if 0x6d7ac2 <= i.address <= 0x6d7b5f]
    expect((method[0].op_str.split(",")[0], elf.rip_target(method[0]), elf.rel[0x9be120],
            method[-1].mnemonic, method[-1].op_str), ("rbp", 0x9be120, 0x6db480, "call", "rbp"), "Method load")
    check(not any("rbp" in [i.reg_name(r) for r in i.regs_access()[1]] for i in method[1:-1]), "rbp clobber")
    expect(ins(0x6d7b66).operands[1].imm & ((1 << 64)-1), (1 << 63)+9, "caller error tag")
    for at in (0x3b7cc9, 0x45f00b, 0x525229, 0x6d5195, 0x6dcf15, 0x6de9f3):
        b = [i for i in elf.disasm_fde(at) if i.address <= at][-5:]
        expect((b[-1].mnemonic, elf.rip_target(b[-1]), elf.rel[0x9bab88]), ("call", 0x9bab88, 0x6da570), "Arc GOT")
        check(any(i.mnemonic == "lock dec" and i.op_str == "qword ptr [rax]" for i in b), "Arc strong")
    for va, offsets in [(0x6d3da0, [384, 512, 112]), (0x6d3f60, [392, 520, 120])]:
        expect([i.operands[0].mem.disp for i in elf.disasm_fde(va) if i.mnemonic == "lock dec"], offsets,
               "sender vs receiver")
    # Linux GLOB_DAT imports used by the tests. No guest pointers are host addresses.
    imports = {0x9ba638: "memcpy", 0x9bac30: "memmove", 0x9bad08: "memset", 0x9ba980: "close",
               0x9bde50: "bind", 0x9bde58: "listen", 0x9bdd70: "__errno_location"}
    names = {}
    for line in subprocess.check_output(["readelf", "-Wr", elf.path], text=True).splitlines():
        row = line.split()
        if len(row) >= 5 and row[2] == "R_X86_64_GLOB_DAT":
            off = int(row[0], 16)
            if off in imports:
                names[off] = row[4].split("@")[0]
    expect(names, imports, "imports")

    markers = {
        0x34efb0: ("Encoder<&mut", "with_chunks_size"),
        0x34ffc0: ("FusedReader<chunked_transfer::decoder::Decoder", "Read>::read_to_string"),
        0x3489a0: ("mpmc::Receiver", "BufReader", "RefinedTcpStream", "Drop>::drop"),
        0x34c800: ("RawVecInner>::try_allocate_in",),
        0x3499f0: ("task_pool::TaskPool>::new",),
        0x33ef10: ("drop_glue", "SequentialReaderBuilder", "RefinedTcpStream"),
        0x349150: ("drop_glue::<tiny_http::util::refined_tcp_stream::RefinedTcpStream>",),
        0x34c1f0: ("Arc<core::sync::atomic::Atomic<bool>>>::drop_slow",),
        0x345830: ("tiny_http::common::Method", "FromStr>::from_str"),
        0x34af40: ("UnixListener>::bind::<&std::path::PathBuf>",),
        0x343860: ("spawn_unchecked", "TaskPool>::add_thread", "FnOnce", "shim:vtable"),
        0x343670: ("spawn_unchecked", "Server>::from_listener", "FnOnce", "shim:vtable"),
        0x3503e0: ("drop_glue", "Box<dyn", "FnMut", "Send"),
        0x3504e0: ("MutexGuard", "messages_queue::Control<tiny_http::Message>"),
        0x351630: ("VecDeque", "FnMut", ">::grow"),
        0x3516e0: ("VecDeque", "messages_queue::Control<tiny_http::Message>", ">::grow"),
    }
    expect(set(markers), {r[3] for r in ROWS.values()} - {0}, "Mac witnesses")
    for va, words in markers.items():
        check(any(all(w in name for w in words) for name in mac.by_addr[va]), f"Mac name {va:#x}")
    for src, term, dests in [
        (0x335350, "raw_print", {0x34efb0}), (0x34ffc0, "read_to_string", {0x337dd0}),
        (0x34e9b0, "SequentialReader", {0x3489a0, 0x3485a0}), (0x3489a0, "Receiver", {0x32c460, 0x331870}),
        (0x33fb30, "ClientConnection", {0x34c800, 0x345830}), (0x33f4f0, "ClientConnection", {0x33ef10, 0x343be0}),
        (0x349150, "RefinedTcpStream", {0x343be0}), (0x350b80, "Server>::new", {0x34c1f0, 0x34af40}),
        (0x3498d0, "add_thread", {0x342ad0}), (0x350b80, "Server>::new", {0x342530}),
        (0x343860, "TaskPool", {0x347850, 0x34c0e0}), (0x343670, "Server", {0x3473a0, 0x34c0e0}),
        (0x3473a0, "from_listener", {0x3499f0}), (0x3499f0, "TaskPool", {0x3498d0}),
        (0x349af0, "TaskPool>::spawn", {0x3503e0, 0x351630}), (0x3509d0, "MessagesQueue", {0x3504e0, 0x3516e0}),
    ]:
        check(term in mac.by_addr[src][0] and dests <= {v for _, v in mac.call_targets(mac.disasm_sym(src))},
              f"Mac calls {src:#x}")
    for parent, slot in [(0x342ad0, 0x788d68), (0x342530, 0x788d48)]:
        check(any(i.mnemonic == "lea" and elf.rip_target(i) == slot for i in mac.disasm_sym(parent)),
              f"Mac thread table {parent:#x}")
    check(any(i.mnemonic == "jmp" and i.op_str == "0x3489a0" for i in mac.disasm_sym(0x33ef10)),
          "Mac builder receiver tail")
    expect(mac.by_addr[0x349150], mac.by_addr[0x34bcd0], "stream name duplicates")

    def stream_body(p):
        off = mac.v2o(p)
        return image(elf, p, mac.data[off:off + mac.span(p)])[0]

    expect(stream_body(0x349150), stream_body(0x34bcd0), "stream body duplicates")
    for va, term in [(0x337dd0, "default_read_to_string"), (0x32c460, "list::Channel"),
                     (0x331870, "array::Channel"), (0x33c930, "zero::Channel"),
                     (0x347850, "add_thread"), (0x34c0e0, "Packet<()>"), (0x54aa90, "Mutex>::unlock")]:
        check(term in mac.by_addr[va][0], f"Mac target {va:#x}")


def words(h, addr, n=3):
    return struct.unpack("<" + "Q" * n, h.uc.mem_read(addr, 8 * n))


def entry(h, va):
    return ROWS[va][3] if h.mac else va


def bind_stub(h, slot, mac, callback):
    # Pseudo-addresses live entirely in the pre-mapped Unicorn sentinel page.
    target = mac if h.mac else h.RET_SENTINEL + 0x800 + (slot & 0x7ff)
    if not h.mac:
        put(h, slot, target)
    h.hooks[target] = callback


def watch_free(h, events):
    h.hooks[0x1963d0 if h.mac else 0x528070] = lambda u: events.append(
        ("free", u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)))


def allocations(h):
    out, writer = h.alloc(48), h.alloc(24)
    allocations = []

    def alloc(u, zero):
        n, align = u.reg_read(DI), u.reg_read(SI)
        check(n <= 128 and align <= 16, "unexpected allocation")
        ptr = 0 if fail else h.alloc(n, align)
        allocations.append((zero, n, align, ptr))
        return ptr

    h.hooks[0x1963f0 if h.mac else 0x528090] = lambda u: alloc(u, True)
    h.hooks[0x1963c0 if h.mac else 0x528060] = lambda u: alloc(u, False)
    fail = False
    for size in (1, 8192, 0xffffffff, 1 << 32):
        h.uc.mem_write(out, b"\xff"*48)
        h.call(entry(h, 0x6d0bb0), (out, writer, size))
        ptr = word(h, out + 8)
        expect(allocations, [(True, 6, 1, ptr)], "encoder allocation")
        expect((words(h, out, 5), h.uc.mem_read(out + 40, 1)[0]),
               ((6, ptr, 6, writer, min(size, 0xffffffff)), 0), "chunk cap")
        allocations.clear()
    raw = entry(h, 0x6d5e20)
    for zero in (0, 1):
        h.call(raw, (out, 3, zero, 8, 16))
        ptr = word(h, out + 16)
        expect((allocations, words(h, out)), ([(bool(zero), 48, 8, ptr)], (0, 3, ptr)), "RawVec mode")
        allocations.clear()
    for count, stride in [(0, 16), (7, 0)]:
        h.call(raw, (out, count, 0, 8, stride))
        expect((allocations, words(h, out)), ([], (0, 0, 8)), "empty vector")
    for count in (1 << 59, 1 << 61):
        h.call(raw, (out, count, 0, 8, 16))
        expect((allocations, words(h, out, 2)), ([], (1, 0)), "capacity overflow")
    fail = True
    h.call(raw, (out, 3, 1, 8, 16))
    expect((allocations, words(h, out)), ([(True, 48, 8, 0)], (1, 8, 48)), "alloc error")


def read_string(h):
    vtab = 0x788418 if h.mac else 0x974da0
    expect(words(h, vtab + 8, 4), (88, 8, 0x34fa80, 0x34f9d0) if h.mac else
           (88, 8, 0x6d2600, 0x6d23a0), "decoder Read slots")
    pc = word(h, vtab + 56)
    expect(pc, entry(h, 0x6d11d0), "read_to_string slot")
    for data in (b"abc", "☃".encode(), b"\xffab"):
        obj, st, buf = h.alloc(96), h.alloc(24), h.alloc(128)
        h.uc.mem_write(buf, b"A:")
        put(h, st, 128, buf, 2)
        put(h, obj + 16 + 56, 3)  # SequentialReaderInner::Empty at the drop boundary.
        packet = bytearray(b"3\r\n" + data + b"\r\n0\r\n\r\nrest")

        def source(u):
            expect(u.reg_read(DI), obj + 16, "SequentialReader")
            p, n = u.reg_read(SI), u.reg_read(DX)
            part = packet[:n]
            del packet[:len(part)]
            if part:
                u.mem_write(p, bytes(part))
            u.reg_write(DX, len(part))
            return 0

        def zero(u):
            p, n = u.reg_read(DI), u.reg_read(SI if h.mac else DX)
            check(buf <= p <= p + n <= buf + 128, "read buffer")
            u.mem_write(p, bytes(n))
            return p

        h.hooks[0x349f90 if h.mac else 0x6d0330] = source
        h.hooks[0x3485a0 if h.mac else 0x6d3da0] = lambda u: 0
        bind_stub(h, 0x9bad08, 0x5b20de, zero)
        result = h.call(pc, (obj, st))
        valid = data != b"\xffab"
        expect(result if valid else result[:1], (0, 3) if valid else (1,), "read result")
        expected = b"A:" + (data if valid else b"")
        expect((word(h, st+16), bytes(h.uc.mem_read(buf, len(expected))), bytes(packet)),
               (len(expected), expected, b"rest"), "append or restore")


def receiver(h):
    # Each case enters through the sequential builder, not a stand-alone counter.
    # Intercept channel-specific child calls after the real count and flag decisions.
    obj, counter = h.alloc(64), h.alloc(640, 128)
    events = []
    watch_free(h, events)
    pc = entry(h, 0x6d72a0)
    if h.mac:
        counts, flags = (520, 392, 8), (528, 400, 136)
        detach = (0x331870, 0x32c460, 0x33c930)
        drops = {0x34b920: "array", 0x34b580: "list", 0x34bc20: "zero"}
        endings = [[("array", 0)], [("list", 0)], [("zero", 16), ("free", counter, 144, 8)]]
    else:
        counts, flags = (520, 392, 120), (528, 400, 128)
        detach = (0x6c0780, 0x6bd310, 0x6c9950)
        drops = {0x6d2f30: "array", 0x6bfd30: "list", 0x6d2fc0: "fields"}
        endings = [[("array", 0)], [("list", 0), ("fields", 264), ("free", counter, 512, 128)],
                   [("fields", 8), ("fields", 56), ("free", counter, 136, 8)]]
    for address, label in drops.items():
        h.hooks[address] = lambda u, name=label: events.append((name, u.reg_read(DI) - counter))
    for i, address in enumerate(detach):
        h.hooks[address] = lambda u, k=i: events.append(("disconnect", k, u.reg_read(DI)-counter))
    for tag, (count, flag) in enumerate(zip(counts, flags)):
        for refs, released in ((2, 0), (1, 0), (1, 1)):
            events.clear()
            put(h, obj, tag, counter)
            put(h, obj + 40, 2)
            put(h, counter + count - 8, 0 if released else 1, refs)
            put(h, counter + flag, released)
            h.call(pc, (obj,))
            expect(words(h, counter + count - 8, 2), (0 if released else 1, refs - 1), "receiver count")
            expect(word(h, counter + flag), int(refs == 1), "release flag")
            expected = [] if refs > 1 else [("disconnect", tag, 16 if h.mac and tag == 2 else 0)]
            if released:
                expected += endings[tag]
            expect(events, expected, "receiver release")


def streams(h):
    events = []
    watch_free(h, events)
    bind_stub(h, 0x9ba980, 0x5b2150, lambda u: events.append(("close", u.reg_read(DI))))

    def shutdown(u):
        events.append(("shutdown", word(h, u.reg_read(DI)) & 0xffffffff, u.reg_read(SI)))
        return 0

    h.hooks[0x549c60 if h.mac else 0x8f4570] = shutdown
    obj, buffer = h.alloc(64), h.alloc(64)
    for builder, size in [(False, 0), (True, 0), (True, 64)]:
        pc = entry(h, 0x6d72a0 if builder else 0x6d76f0)
        for kind in (0, 1):
            for flags in (0, 1, 0x100, 0x101):
                events.clear()
                put(h, obj, buffer, size)
                put(h, obj + (40 if builder else 0), kind + (37 << 32), flags)
                h.call(pc, (obj,))
                expected = [("free", buffer, size, 1)] if size else []
                expected += [("shutdown", 37, k) for k in range(2) if flags & (1 << (8*k))]
                expect(events, expected + [("close", 37)], "stream order")


def arc(h):
    obj, inner = h.alloc(8), h.alloc(24)
    events = []
    watch_free(h, events)
    for weak in (None, 2, 1):
        events.clear()
        put(h, obj, inner if weak else (1 << 64)-1)
        put(h, inner, 0, weak or 0)
        h.call(entry(h, 0x6da570), (obj,))
        expect((words(h, inner, 2), events), ((0, weak-1 if weak else 0),
               [("free", inner, 24, 8)] if weak == 1 else []), "weak release")


def trim(h):
    # No Mac trim_start entry is assumed. Probe the Linux body and compare
    # with the distinct, two-sided trim invoked by the same header parser.
    p = h.alloc(64)
    whites = [*range(9, 14), 32, 0x85, 0xa0, 0x1680, *range(0x2000, 0x200b),
              0x2028, 0x2029, 0x202f, 0x205f, 0x3000]
    for cp in whites + [0x1c, 0x200b, 0x3001, 0x1f382]:
        x = chr(cp).encode()
        s = x + b"A "
        h.uc.mem_write(p, s)
        skip = len(x) if cp in whites else 0
        expect(h.call(0x6dae20, (p, len(s))), (p+skip, len(s)-skip), "trim start")
        expect(h.call(0x6dab80, (p, len(s))), (p+skip, len(s)-skip-1), "trim both")
    h.uc.mem_write(p, b"\t  ")
    for n in (0, 3):
        expect(h.call(0x6dae20, (p, n)), (p+n, 0), "empty suffix")


def methods(h):
    out, b = h.alloc(24), h.alloc(64)
    standard = b"GET HEAD POST PUT DELETE CONNECT OPTIONS TRACE PATCH".split()
    for token in standard + [b"get", b"CUSTOM", "☃".encode()]:
        h.uc.mem_write(b, token)
        h.call(entry(h, 0x6db480), (out, b, len(token)))
        tag = word(h, out)
        if token in standard:
            expect(tag, (1 << 63) + standard.index(token), "method kind")
        elif token.isascii():
            cap, ptr, n = words(h, out)
            expect((cap, n), (len(token), len(token)), "custom length")
            expect(bytes(h.uc.mem_read(ptr, n)), token, "custom method")
            check(ptr != b, "custom method borrowed")
        else:
            expect(tag, (1 << 64)-1 if h.mac else (1 << 63)+9, "method error")


def listener(h):
    # Stub both OS interfaces. The real std short-path to sockaddr conversion
    # executes inside the guest. No file, socket, service or network is accessed.
    path, p, out, err = h.alloc(32), h.alloc(32), h.alloc(24), h.alloc(8)
    put(h, err, 17)
    for phase in ("socket", "path", "bind", "listen", "ok"):
        events = []
        data = b"a\0b" if phase == "path" else b"inert"
        h.uc.mem_write(p, data)
        put(h, path, 32, p, len(data))

        def socket(u):
            events.append(("socket", u.reg_read(SI), u.reg_read(DX)))
            dst = u.reg_read(DI)
            put(h, dst, 1 if phase == "socket" else 37 << 32, (17 << 32) | 2)
            return dst

        def bind(u):
            n = u.reg_read(DX)
            check(n <= 128, "sockaddr length")
            events.append(("bind", u.reg_read(DI), bytes(u.mem_read(u.reg_read(SI), n))))
            return -1 if phase == "bind" else 0

        def listen(u):
            events.append(("listen", u.reg_read(DI), u.reg_read(SI)))
            return -1 if phase == "listen" else 0

        h.hooks[0x54a5f0 if h.mac else 0x8f65b0] = socket
        if h.mac:
            h.hooks[0x5b2050] = lambda u: 0
        bind_stub(h, 0x9bde50, 0x5b213e, bind)
        bind_stub(h, 0x9bde58, 0x5b2216, listen)
        bind_stub(h, 0x9ba980, 0x5b2150, lambda u: events.append(("close", u.reg_read(DI))))
        bind_stub(h, 0x9bdd70, 0x5b20fc, lambda u: err)
        h.call(entry(h, 0x6dbde0), (out, path))
        expected = [("socket", 1, 1)]
        if phase not in ("socket", "path"):
            expected.append(("bind", 37, (b"\0\1" if h.mac else b"\1\0") + data + b"\0"))
        if phase in ("ok", "listen"):
            expected.append(("listen", 37, 0xffffffff))
        if phase not in ("ok", "socket"):
            expected.append(("close", 37))
        expect(events, expected, "listener order")
        expect(word(h, out), 37 << 32 if phase == "ok" else 1, "listener status")
        if phase not in ("ok", "path"):
            expect(word(h, out + 8), (17 << 32) | 2, "listener errno")


def pool(h):
    allocations, jobs = [], []

    def allocator(u):
        n = u.reg_read(DI)
        expect((n, u.reg_read(SI)), (96 if h.mac else 80, 8), "TaskPool size")
        p = h.alloc(n)
        allocations.append(p)
        return p

    h.hooks[0x1963c0 if h.mac else 0x528060] = allocator
    h.hooks[0x3498d0 if h.mac else 0x6d6000] = lambda u: jobs.append((u.reg_read(DI), u.reg_read(SI)))
    p, _ = h.call(entry(h, 0x6d6140))
    expect((allocations, jobs, words(h, p, 2)), ([p], [(p, 0)]*4, (1, 1)), "TaskPool workers")


def threads(h):
    # Two distinct FnOnce vtable slots. The captures and Packet pointer have
    # different offsets in the two targets. The worker bodies are intercepted.
    for server in (False, True):
        vtab = (0x788d68 if h.mac else 0x975c28) - 32*server
        drop = (0x342200 if server else 0x342270) if h.mac else (0x6dd190 if server else 0x6dd0a0)
        pc = entry(h, 0x6dcd60 if server else 0x6dcbc0)
        expect(words(h, vtab, 4), (drop, 72 if server else 64, 8, pc), "FnOnce table")
        obj, packet = h.alloc(72), h.alloc(48)
        for refs in (2, 1):
            events = []
            header, captures = (11, 12, 13, 14), (41, 42, 43, 44)[:3+server]
            put(h, obj, *header, *((*captures, packet) if h.mac else (packet, *captures)))
            put(h, packet, refs, 1, 0, 0, 0, 0)
            for va, name, count in [(0x347810 if h.mac else 0x6d4b50, "setup", 4),
                                    (0x3473a0 if h.mac else 0x6d4b80, "server", 4),
                                    (0x347850 if h.mac else 0x6d4690, "task", 3),
                                    (0x34c0e0 if h.mac else 0x6da5a0, "drop", 1)]:
                h.hooks[va] = lambda u, key=name, n=count: events.append((key, words(h, u.reg_read(DI), n)))
            h.call(word(h, vtab+24), (obj,))
            expected = [("setup", header), ("server" if server else "task", captures)]
            if refs == 1:
                expected.append(("drop", (packet,)))
            expect(events, expected, "thread capture")
            expect(words(h, packet, 5), (refs-1, 1, 0, 1, 0), "thread completion")


def boxed(h):
    obj, vtab = h.alloc(24), h.alloc(32)
    events = []
    watch_free(h, events)
    fn = h.RET_SENTINEL + 0x220
    h.hooks[fn] = lambda u: events.append(("drop", u.reg_read(DI)))
    for size in (0, 24):
        for slot in (0, fn):
            events.clear()
            put(h, vtab, slot, size, 8)
            h.call(entry(h, 0x6dd800), (obj, vtab))
            expected = [("drop", obj)] if slot else []
            if size:
                expected.append(("free", obj, size, 8))
            expect(events, expected, "boxed task")


def guard(h):
    global_count = 0x7cb860 if h.mac else 0x9c3988
    obj, mutex = h.alloc(24), h.alloc(24)
    for active, entered_panicking, zero in [(0, 0, 1), (1, 0, 1), (1, 1, 0), (1, 0, 0)]:
        for locked in (1, 2):
            events = []
            put(h, global_count, active)
            put(h, obj, mutex if h.mac else locked, 0)
            h.hooks[0x5b0e70 if h.mac else 0x907300] = lambda u: events.append("check") or zero
            h.hooks[0x54aa90 if h.mac else 0x8f5db0] = lambda u: events.append(("unlock", u.reg_read(DI)))
            h.call(entry(h, 0x6dd920), (obj, entered_panicking))
            slow = active and not entered_panicking
            expected = ["check"] if slow else []
            if h.mac or locked == 2:
                expected.append(("unlock", mutex if h.mac else obj))
            expect(events, expected, "guard unlock")
            expect(word(h, obj + 8) if h.mac else word(h, obj), int(slow and not zero) << (0 if h.mac else 32),
                   "guard poison")


def deques(h):
    for a, stride in [(0x6de260, 16), (0x6de300, 176)]:
        for head in range(4):
            obj, buf = h.alloc(32), h.alloc(4*stride)
            put(h, obj, 4, buf, head, 4)
            data = b"".join(bytes([j+1])*stride for j in range(4))
            h.uc.mem_write(buf, data)
            ops = []

            def copy(u):
                dst, src, n = (u.reg_read(r) for r in (DI, SI, DX))
                check(n <= 4*stride, "move size")
                ops.append((dst-src, n))
                u.mem_write(dst, bytes(u.mem_read(src, n)))
                return dst

            bind_stub(h, 0x9bac30, 0x5b2246, copy)
            bind_stub(h, 0x9ba638, 0x5b2240, copy)
            h.call(entry(h, a), (obj,))
            cap, ptr, start, n = words(h, obj, 4)
            expected = [(4*stride, min(head, 4-head)*stride)] if head else []
            expect((cap, start, n, ops), (8, (0, 1, 6, 7)[head], 4, expected), "deque grow")
            logical = b"".join(bytes(h.uc.mem_read(ptr + (start+j) % cap * stride, stride)) for j in range(n))
            expect(logical, data[head*stride:] + data[:head*stride], "deque contents")


DYNAMIC = (allocations, read_string, receiver, streams, arc, methods, listener, pool, threads, boxed, guard, deques)


def negatives(elf):
    """One change per candidate in a fresh guest. Ensure the specific check rejects it."""
    controls = [
        (allocations, 0x6d0bda, 0xff, 0xfe, "chunk cap"),
        (read_string, 0x974dd8, 0x6d11d0, 0x6d11a0, "read_to_string slot"),
        (receiver, 0x6d3f79, 0x88, 0x80, "receiver count"),
        (allocations, 0x6d5e79, 0x74, 0x75, "RawVec mode"),
        (pool, 0x6d61de, 5, 4, "TaskPool workers"),
        (streams, 0x6d72cd, 1, 2, "stream order"),
        (streams, 0x6d76ff, 4, 0, "stream order"),
        (arc, 0x6da581, 24, 32, "weak release"),
        (trim, 0x6daf23, 32, 33, "trim start"),
        (methods, 0x6db570, ord("H"), ord("X"), "method kind"),
        (listener, 0x6dbf28, 0xff, 0xfe, "listener order"),
        (threads, 0x9be0b0, 0x6d4690, 0x6d4b80, "thread capture"),
        (threads, 0x9be0c8, 0x6d4b80, 0x6d4690, "thread capture"),
        (boxed, 0x6dd81f, 0x74, 0x75, "boxed task"),
        (guard, 0x6dd93f, 2, 1, "guard unlock"),
        (deques, 0x6de294, 0x96, 0x92, "deque grow"),
        (deques, 0x6de335, 0x96, 0x92, "deque grow"),
    ]
    expect(len(controls), len(ROWS), "controls")
    for probe, at, before, after, label in controls:
        h = Guest(elf, False)
        n = 1 if before <= 255 else 8
        expect(int.from_bytes(h.uc.mem_read(at, n), "little"), before, "mutation precondition")
        h.uc.mem_write(at, after.to_bytes(n, "little"))
        try:
            probe(h)
        except Mismatch as e:
            if not str(e).startswith(label + ":"):
                raise
        else:
            raise RuntimeError(f"missed negative control at {at:#x}: {label}")
        del h
        gc.collect(0)


def verify(elf, sources=None):
    if sources is not None:
        check_sources(sources)
    path = REF / "macos/libgraphwarrust-x86_64.dylib"
    expect(hashlib.sha256(path.read_bytes()).hexdigest(), MAC_SHA, "Intel Mac SHA-256")
    mac = MachO64(path, "x64")
    static(elf, mac)
    trim(Guest(elf, False))
    for binary in (elf, mac):
        for probe in DYNAMIC:
            probe(Guest(binary, binary is mac))
            # Unicorn hooks create reference cycles around each guest mapping.
            gc.collect(0)
    negatives(elf)
    return dict(ROWS)

# Synthetic types exercise shape and drop strategy. They do not establish the
# original generic parameters. Link only to resolve relative displacements.
SAMPLE = r"""
use std::sync::{Arc, Mutex, atomic::AtomicBool, mpsc::Receiver};
use std::collections::VecDeque;
use std::io::BufReader;
use std::net::TcpStream;
use std::os::unix::net::{UnixListener, UnixStream};
pub enum Endpoint { A(TcpStream), B(UnixStream) }
pub struct Stream(Endpoint, bool, bool);
impl Drop for Stream {
    #[inline(never)]
    fn drop(&mut self) { std::hint::black_box((&self.0, self.1, self.2)); }
}
pub enum Builder { Open(BufReader<Stream>), Queue(Receiver<BufReader<Stream>>) }
type Job = Box<dyn FnMut() + Send>;
#[unsafe(no_mangle)]
pub fn trim_start(s: &str) -> &str { s.trim_start() }
#[unsafe(no_mangle)]
pub fn trim(s: &str) -> &str { s.trim() }
#[unsafe(no_mangle)]
pub fn release(b: Job) { drop(b) }
#[unsafe(no_mangle)]
pub fn lock(g: &Mutex<Vec<u8>>, v: u8) { g.lock().unwrap().push(v) }
#[unsafe(no_mangle)]
pub fn release_arc(a: Arc<AtomicBool>) { drop(a) }
#[unsafe(no_mangle)]
pub fn push_16(d: &mut VecDeque<Job>, v: Job) { d.push_back(v) }
#[unsafe(no_mangle)]
pub fn push_176(d: &mut VecDeque<[usize; 22]>, v: [usize; 22]) { d.push_back(v) }
#[unsafe(no_mangle)]
pub fn listener(p: &std::path::PathBuf) -> std::io::Result<UnixListener> { UnixListener::bind(p) }
#[unsafe(no_mangle)]
pub fn streams(v: Vec<Stream>) { drop(v) }
#[unsafe(no_mangle)]
pub fn builders(v: Vec<Builder>) { drop(v) }
#[unsafe(no_mangle)]
pub fn builder(b: Builder) { drop(b) }
#[unsafe(no_mangle)]
pub fn rx(r: Receiver<BufReader<Stream>>) { drop(r) }
"""
SYMBOLS = {
    0x6d72a0: "core::ptr::drop_in_place::<sample::Builder>",
    0x6d76f0: "core::ptr::drop_in_place::<sample::Stream>",
    0x6da570: "<alloc::sync::Arc<core::sync::atomic::Atomic<bool>>>::drop_slow",
    0x6dae20: "<str>::trim_start_matches::<<char>::is_whitespace>",
    0x6dd800: "release",
    0x6dd920: "core::ptr::drop_in_place::<std::sync::poison::mutex::MutexGuard<alloc::vec::Vec<u8>>>",
    0x6de260: ("<alloc::collections::vec_deque::VecDeque<alloc::boxed::Box<dyn core::ops::function::"
               "FnMut<(), Output = ()> + core::marker::Send>>>::grow"),
    0x6de300: "<alloc::collections::vec_deque::VecDeque<[usize; 22]>>::grow",
}


def compare_compile(elf, rustc):
    from campaign_params import Elf

    cmd = str(Path(rustc).absolute())
    version = subprocess.check_output([cmd, "-vV"], text=True).splitlines()
    check("commit-hash: ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96" in version and
          "host: x86_64-unknown-linux-gnu" in version, "expected rustc 1.96.0 x86_64-unknown-linux-gnu")
    matches = {}
    for units, cases in [(4, SYMBOLS), (1, {0x6dbde0: "listener"})]:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "sample.rs").write_text(SAMPLE, encoding="utf-8")
            subprocess.run([cmd, "--crate-type=lib", "-Copt-level=3", f"-Ccodegen-units={units}", "-Clto=off",
                            "-Csymbol-mangling-version=v0", "--emit=obj", "sample.rs"], cwd=tmp, check=True)
            so = out / "sample.so"
            subprocess.run(["ld", "-shared", "-o", so, *sorted(out.glob("*.o"))], check=True)
            obj = Elf(so.read_bytes())
            wanted = set(cases.values())
            if units == 4:
                wanted.add("<str>::trim_matches::<<char>::is_whitespace>")
            symbols = {}
            for line in subprocess.check_output(["nm", "-S", "-C", "--defined-only", so], text=True).splitlines():
                row = line.split(None, 3)
                if len(row) == 4 and row[3] in wanted and row[2] in ("T", "t"):
                    name, start, size = row[3], int(row[0], 16), int(row[1], 16)
                    off = obj.va2off(start)
                    check(off is not None and name not in symbols, f"ambiguous comparison: {name}")
                    symbols[name] = image(elf, start, obj.d[off:off+size])
            expect(set(symbols), wanted, "comparison symbols")
            for va, name in cases.items():
                sample, refs = symbols[name]
                binary, sites = original(elf, va)
                check(sample == binary and len(refs) == len(sites), f"{va:#x} != {name}")
                matches[va] = len(binary)
            if units == 4:
                both = symbols["<str>::trim_matches::<<char>::is_whitespace>"][0]
                check(both == original(elf, 0x6dab80)[0] and both != original(elf, 0x6dae20)[0], "trim control")
    return matches


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--sources", type=Path, help="optional Cargo registry source tree")
    ap.add_argument("--rustc", type=Path, help="optional rustc 1.96.0 for normalized object comparisons")
    args = ap.parse_args()
    elf = LinuxElf(REF / "game/libgraphwarrust.so")
    rows = verify(elf, args.sources)
    print(f"{len(rows)} Linux entries, {sum(bool(r[3]) for r in rows.values())} named Mac witnesses, "
          "17 rejected controls")
    if args.rustc:
        matches = compare_compile(elf, args.rustc)
        print("rustc 1.96.0 normalized x86_64:", " ".join(f"{a:#x}={n}B" for a, n in sorted(matches.items())))
    for va, (cls, sub, role, mac, detail) in rows.items():
        print(f"{va:#x}", cls, sub, role, hex(mac) if mac else "-", detail, sep="\t")


if __name__ == "__main__":
    main()
