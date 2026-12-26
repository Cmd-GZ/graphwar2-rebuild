#!/usr/bin/env python3
"""Offline Rust support evidence, Linux 0x67..0x6a and Intel macOS 2.0.60.

No triage ledger, symbol-score, network, application state, or host I/O oracle.
Calls use synthetic objects and the isolated teamwork_io memory guests.
"""
import argparse
from hashlib import sha256
import struct

from unicorn import x86_const as reg
from teamwork_io import Guest, MAC_SHA, REF, Mismatch, expect, put, word
from v2_task_d12_calls import LinuxElf, LINUX_SO_SHA256, check
from v3_gap_b5_game_server import MachO64

THIRD = ("na:other", "third-party")
DROP = ("na:other", "drop-glue")
THREAD_LOCAL = ("na:std-mono", "spec-tls")
SLICE = ("na:std-mono", "spec-str")
SORT = ("na:std-mono", "spec-sort")
PANIC = ("na:std-mono", "spec-panic")
VEC = ("na:std-mono", "spec-vec")
IO = ("na:std-mono", "spec-io")
STD = ("na:std-mono", "spec-std")
REGS = (reg.UC_X86_REG_RDI, reg.UC_X86_REG_RSI, reg.UC_X86_REG_RDX,
        reg.UC_X86_REG_RCX, reg.UC_X86_REG_R8, reg.UC_X86_REG_R9)


def args(uc, n):
    return tuple(uc.reg_read(r) for r in REGS[:n])


def words(h, p, n):
    return struct.unpack("<" + "Q"*n, h.uc.mem_read(p, n*8))


def trace(h, pc, seen, label, count, result=0):
    def log(uc):
        seen.append((label, *args(uc, count)))
        return result
    h.hooks[pc] = log


def negative(label, action):
    try:
        action()
    except Mismatch as e:
        if str(e).startswith(label + ":"):
            return
        raise
    raise Mismatch("negative control escaped: " + label)


def symbol(m, pc, *parts):
    check(parts, f"empty symbol predicate {pc:#x}")
    check(any(all(p in name for p in parts) for name in m.by_addr[pc]),
          f"missing macOS symbol {pc:#x} {parts}")


def mac_calls(m, fn, *targets):
    calls = [t for _, t in m.call_targets(m.disasm_sym(fn))]
    check(set(targets) <= set(calls), f"macOS edges {fn:#x}")


def edge(e, site, target, mnemonic="call"):
    ins = next(i for i in e.disasm_fde(site) if i.address == site)
    rip = e.rip_target(ins)
    if rip:
        got = rip if mnemonic == "lea" else e.rel[rip]
    else:
        got = int(ins.op_str, 16)
    expect((ins.mnemonic, got), (mnemonic, target), f"Linux edge {site:#x}")


def location(e, fn, suffix, *lines):
    actual = {n for file, n, _ in e.fn_locations(fn) if file.endswith("/" + suffix)}
    check(set(lines) <= actual, f"Location {fn:#x} {suffix} {lines}")


def add(rows, e, m, pc, size, mac, cls, role, detail, *labels):
    check(pc not in rows, f"duplicate {pc:#x}")
    expect(e.fde_of(pc), (pc, pc + size), f"FDE {pc:#x}")
    body = e.disasm_fde(pc)
    expect(sum(i.size for i in body), size, f"complete decode {pc:#x}")
    if mac:
        symbol(m, mac, *labels)
    rows[pc] = (*cls, role, mac, detail)


def connected_static(rows, e, m):
    location(e, 0x6693c0, "hyper-util-0.1.6/src/client/legacy/connect/dns.rs", 149)
    edge(e, 0x669427, 0x670c30)
    edge(e, 0x670b9f, 0x670120)
    for fn in (0x690ac0, 0x690a20):
        location(e, fn, "tokio-1.39.2/src/io/poll_evented.rs", 287)
    mac_calls(m, 0x2dfdc0, 0x2fc2b0, 0x2fc200, 0x2dd380)
    symbol(m, 0x2fc2b0, "TcpStream>::peer_addr")
    symbol(m, 0x2fc200, "TcpStream>::local_addr")
    edge(e, 0x67036c, 0x669d20)
    symbol(m, 0x2dec30, "ExtraEnvelope", "HttpInfo", "ExtraInner>::set")
    symbol(m, 0x2ded10, "ExtraChain", "HttpInfo", "ExtraInner>::clone_box")
    symbol(m, 0x2e1d70, "HttpInfo", "AnyClone>::clone_box")
    mac_calls(m, 0x2dec30, 0x2d9e80)
    mac_calls(m, 0x2decd0, 0x2d9e80)
    symbol(m, 0x2d9e80, "Extensions>::insert", "HttpInfo")
    mac_calls(m, 0x2dd2f0, 0x570d40)
    symbol(m, 0x570d40, "custom_owner_from_box")
    check(any(b"JoinError::Panic" in e.rd(e.rip_target(i), 24)
              for i in e.disasm_fde(0x68ac10) if i.mnemonic == "lea" and e.rip_target(i)),
          "JoinError Debug vtable literal")
    add(rows, e, m, 0x670120, 0x14a, 0x2dd380, THIRD, "hyper_util::Connected::extra<HttpInfo>",
        "0x670b9f → extra，双端空/已有 extra 分别装箱 64B/4 与 80B/8，保留前项及标志。",
        "hyper_util", "Connected>::extra", "HttpInfo")
    add(rows, e, m, 0x670270, 0x30, 0x2decd0, THIRD, "hyper_util::ExtraChain<HttpInfo>::set",
        "0x971138+32，先调用前项 vtable+32，再把本项和同一 Extensions 传给 0x669d20。",
        "ExtraChain", "HttpInfo", "ExtraInner>::set")
    add(rows, e, m, 0x670380, 0x56, 0x2dec50, THIRD, "hyper_util::ExtraEnvelope<HttpInfo>::clone_box",
        "0x971160+24，双端新分配、复制 64B 并返回原表，表内 set 与链式 set 共用插入点。",
        "ExtraEnvelope", "HttpInfo", "ExtraInner>::clone_box")
    add(rows, e, m, 0x670af0, 0x13e, 0x2dfdc0, THIRD, "hyper_util::Connection::connected<TcpStream>",
        "两次 tokio poll_evented.rs:287 地址获取替身，四种结果仅双成功装入按序 2×32B 的 HttpInfo。",
        "tokio", "TcpStream", "hyper_util", "Connection>::connected")
    add(rows, e, m, 0x670c30, 0x75, 0x2dd2f0, IO, "io::Error::new<tokio::task::JoinError>",
        "dns.rs:149 所在调用者，双端 24B/8、kind 低字节及 custom_owner 参数，0x96ffd0 的 Debug 指向 JoinError 字串。",
        "io::error::Error>::new", "JoinError")


def connected(h):
    mac = h.mac
    chain, single, err = ((0x783fb8, 0x783fe0, 0x783f40) if mac else
                          (0x971138, 0x971160, 0x96ffd0))
    expect(words(h, chain, 5), (0x2dd7c0, 80, 8, 0x2ded10, 0x2decd0) if mac else
           (0x670620, 80, 8, 0x6702a0, 0x670270), "ExtraChain vtable")
    expect(words(h, single, 5), (0, 64, 4, 0x2dec50, 0x2dec30) if mac else
           (0, 64, 4, 0x670380, 0x670360), "ExtraEnvelope vtable")
    expect(words(h, err, 5), (0x2dcbe0, 24, 8, 0x2fb7d0, 0x2fbaa0) if mac else
           (0x669ba0, 24, 8, 0x68ac10, 0x68ac80), "JoinError vtable")
    out, inp, info, ext = (h.alloc(n) for n in (24, 24, 64, 24))
    data = bytes(range(64))
    h.uc.mem_write(info, data)
    put(h, inp, 0, 0, 0x101)
    extra = 0x2dd380 if mac else 0x670120
    h.call(extra, (out, inp, info))
    first = word(h, out)
    expect(words(h, out+8, 2), (single, 0x101), "ExtraEnvelope")
    expect(h.uc.mem_read(first, 64), data, "envelope payload")
    dup, vt = h.call(word(h, single+24), (first,))
    expect((dup != first, vt, h.uc.mem_read(dup, 64)), (True, single, data), "clone_box")
    if mac:
        other, other_vt = h.call(0x2e1d70, (first,))
        expect(h.uc.mem_read(other, 64), data, "AnyClone same payload")
        negative("clone trait", lambda: expect(other_vt, single, "clone trait"))
    h.uc.mem_write(info, data[::-1])
    h.call(extra, (inp, out, info))
    second = word(h, inp)
    expect(words(h, inp+8, 2), (chain, 0x101), "ExtraChain")
    expect(h.uc.mem_read(second, 64), data[::-1], "chain payload")
    expect(words(h, second+64, 2), (first, single), "chain previous")
    inserts = []
    h.hooks[0x2d9e80 if mac else 0x669d20] = lambda uc: inserts.append(args(uc, 3)[1:])
    h.call(word(h, chain+32), (second, ext))
    expect(inserts, [(ext, first), (ext, second)], "insert order")

    peer, local = (0x2fc2b0, 0x2fc200) if mac else (0x690ac0, 0x690a20)
    stream = h.alloc(64)
    for mask in range(4):
        got = []
        def result(uc, idx):
            p, src = args(uc, 2)
            got.append((idx, src))
            put(h, p, 2 if mask & (1 << idx) else idx, 42 + 4*idx, idx+10, idx+20)
        h.hooks[peer] = lambda uc: result(uc, 0)
        h.hooks[local] = lambda uc: result(uc, 1)
        put(h, out, 999, 999, 999)
        h.call(0x2dfdc0 if mac else 0x670af0, (out, stream))
        expect(got, [(0, stream), (1, stream)], "address order")
        expect((bool(word(h, out)), word(h, out+16) & 0xffff), (not mask, 1), "connected")
        if not mask:
            expect(word(h, out+8), single, "connected vtable")
            expect(words(h, word(h, out), 8), (0, 42, 10, 20, 1, 46, 11, 21), "address payload")
    records = []
    trace(h, 0x570d40 if mac else 0x8fc480, records, "custom", 3, 42)
    if mac:
        trace(h, 0x5740e0, records, "finish", 1)
    h.call(0x2dd2f0 if mac else 0x670c30, (0x104, info))
    _, kind, p, vt = records[0]
    expect((kind, vt, p != info, h.uc.mem_read(p, 24)), (4, err, True, data[::-1][:24]), "JoinError")


def drops_static(rows, e, m):
    location(e, 0x6703e0, "futures-channel-0.3.30/src/mpsc/queue.rs", 121, 122)
    location(e, 0x671390, "futures-channel-0.3.30/src/mpsc/mod.rs", 984, 1048, 1114)
    location(e, 0x66e300, "tokio-1.39.2/src/sync/watch.rs", 1090)
    for pc, sites in ((0x670730, (0x670459, 0x6704e7)),
                      (0x6710a0, (0x67152f, 0x6716e0, 0x6717d3, 0x6717f9)),
                      (0x671170, (0x67178f, 0x6717a7)), (0x671840, (0x66e476,))):
        for site in sites:
            edge(e, site, pc)
    mac_calls(m, 0x2de3e0, 0x2dd650)
    mac_calls(m, 0x2e0090, 0x2df1e0, 0x2df550, 0x2de3e0)
    mac_calls(m, 0x2dce90, 0x2dff70)
    symbol(m, 0x2de3e0, "Queue", "Result<bytes::bytes::Bytes, hyper::error::Error>", "pop_spin")
    symbol(m, 0x2e0090, "Receiver", "Result<bytes::bytes::Bytes, hyper::error::Error>", "Drop>::drop")
    symbol(m, 0x2dce90, "tokio::sync::watch::Sender", "Option", "Connected", "send_replace")
    symbol(m, 0x54aa90, "Mutex>::unlock")
    symbol(m, 0x5b0e70, "panic_count::is_zero_slow_path")
    symbol(m, 0x5b03b0, "RwLock>::unlock_contended")
    for pc, mac, src in ((0x670730, 0x2dd650, "0x6703e0 Queue::pop_spin"),
                         (0x6710a0, 0x2df1e0, "0x671390 Receiver::drop")):
        add(rows, e, m, pc, 0xba, mac, DROP, "drop_glue<Result<bytes::Bytes,hyper::Error>>",
            f"{src}，futures-channel mpsc 调用。双端判别 Bytes 槽+24 与 Error 析构/24B 释放。",
            "drop_glue", "Result<bytes::bytes::Bytes, hyper::error::Error>")
    add(rows, e, m, 0x671170, 0x41, 0x2df550, DROP, "drop_glue<MutexGuard<mpsc::SenderTask>>",
        "0x671390 的两处清理，双端测试中毒条件和解锁，Linux 原值 2 才唤醒。内层名依同调用者推断。",
        "drop_glue", "MutexGuard", "futures_channel::mpsc::SenderTask")
    add(rows, e, m, 0x671840, 0x55, 0x2dff70, STD, "RwLockWriteGuard::drop [tokio watch]",
        "watch.rs:1090，双端 send_replace 清理点调用写锁析构。Linux 减 0x3fffffff，Mac 以 CAS 解锁。",
        "RwLockWriteGuard", "Connected", "Drop>::drop")


def drop_result(h):
    pc1, pc2 = (0x2dd650, 0x2df1e0) if h.mac else (0x670730, 0x6710a0)
    obj, table, cause, payload = (h.alloc(48) for _ in range(4))
    f = h.RET_SENTINEL+0x200
    seen = []
    trace(h, f, seen, "bytes", 3)
    trace(h, f+8, seen, "cause", 1)
    trace(h, 0x1963d0 if h.mac else 0x528070, seen, "free", 3)
    for pc in (pc1, pc2):
        put(h, table, f+8, 32, 16, f)
        put(h, obj, table, payload, 9, 7)
        seen.clear()
        h.call(pc, (obj,))
        expect(seen, [("bytes", obj+24, payload, 9)], "Bytes drop")
        put(h, obj, 0, cause)
        for exists, size, dtor in ((False, 32, f+8), (True, 32, f+8), (True, 0, 0)):
            put(h, cause, payload if exists else 0, table)
            put(h, table, dtor, size, 16)
            seen.clear()
            h.call(pc, (obj,))
            inner = [("cause", payload), ("free", payload, 32, 16)] if exists and size else []
            expect(seen, inner+[("free", cause, 24, 8)], "Error drop")


def guards(h):
    mac = h.mac
    mutex, write, rebuild = ((0x2df550, 0x2dff70, 0x2e23f0) if mac else
                             (0x671170, 0x671840, 0x672590))
    lock, guard, handle = (h.alloc(32) for _ in range(3))
    counter, slow = (0x7cb860, 0x5b0e70) if mac else (0x9c3988, 0x907300)
    seen = []
    trace(h, 0x54aa90 if mac else 0x8f5db0, seen, "mutex", 1)
    trace(h, 0x5b03b0 if mac else 0x8f60d0, seen, "rw", 1)
    for at_entry, active, zero in ((1, 1, 0), (0, 0, 0), (0, 1, 1), (0, 1, 0)):
        put(h, counter, active)
        trace(h, slow, seen, "slow", 0, zero)
        query = [("slow",)] if not at_entry and active else []
        poison = int(bool(query) and not zero)
        for waiting in (0, 1):
            seen.clear()
            put(h, lock, handle if mac else 1+waiting, 0)
            h.call(mutex, (lock, at_entry))
            expect(seen, query+([("mutex", handle if mac else lock)] if mac or waiting else []),
                   "mutex wake")
            expect(words(h, lock, 2), (handle, poison) if mac else (poison << 32, 0), "mutex poison")
            for pc in (write, rebuild):
                seen.clear()
                state = (1+waiting if mac else 0x3fffffff+(waiting << 30))
                put(h, lock, state, 0)
                put(h, guard, *((lock, at_entry) if pc == write else (2, lock, at_entry)))
                h.call(pc, (guard,))
                expect(seen, query+([("rw", lock)] if waiting else []), "write wake")
                after = (state if waiting else 0) if mac else waiting << 30
                expect(words(h, lock, 2), (after, poison), "write poison")
    put(h, counter, 0)


def tracing_static(rows, e, m):
    src = "tracing-core-0.1.32/src/callsite.rs"
    location(e, 0x6720a0, src, 549)
    location(e, 0x6723d0, src, 445)
    location(e, 0x671f70, "once_cell-1.19.0/src/lib.rs", 1311)
    location(e, 0x6a2f60, "url-2.5.2/src/parser.rs", 1399)
    edge(e, 0x6719eb, 0x671a10, "lea")
    edge(e, 0x6719f8, 0x908ba0)
    edge(e, 0x672116, 0x671f20)
    edge(e, 0x672542, 0x672590)
    mac_calls(m, 0x5992c0, 0x2e24a0, 0x599748, 0x2e23f0)
    symbol(m, 0x5992c0, "DefaultCallsite>::register")
    mac_calls(m, 0x2e24a0, 0x5996d0)
    symbol(m, 0x2e24a0, "Dispatchers>::rebuilder")
    symbol(m, 0x2e30a0, "once_cell::imp::initialize_or_wait")
    symbol(m, 0x2e2a60, "Mutex", "Callsite", "Default>::default")
    symbol(m, 0x2e29a0, "Arc", "tracing_core", "drop_slow")
    mac_calls(m, 0x312d30, 0x5af87f)
    symbol(m, 0x312d30, "url::parser::Parser", "with_query_and_fragment")
    symbol(m, 0x5b1d33, "panicking::assert_failed_inner")
    for pc, site, tail, loc, line in ((0x67260d, 0x67251e, 0x67263e, 0x971390, 445),
                                      (0x6a7bd6, 0x6a33b7, 0x6a7c03, 0x973d18, 1399)):
        edge(e, site, pc)
        edge(e, tail, 0x925535)
        expect(e.fde_of(pc-1)[1], pc, "adjacent FDE end")
        body = e.disasm_fde(pc)
        expect(body[-1].address, tail, "noreturn terminal call")
        expect(e.u64(loc+16), line+(13 << 32), "panic location line and column")
        seq = e.disasm_fde(site)
        idx = next(j for j, ins in enumerate(seq) if ins.address == site)
        check(any(i.op_str.startswith("r9,") and e.rip_target(i) == loc for i in seq[idx-6:idx]),
              "panic location argument")
    symbol(m, 0x5b1ae4, "assert_failed::<usize, usize>")
    for fn, trait in ((0x57dd00, "Display"), (0x5813b0, "LowerHex"), (0x5814c0, "UpperHex")):
        symbol(m, fn, f"<u8 as core::fmt::{trait}>")
    for func in (0x92b2b0, 0x92ec90, 0x92ee50):
        check(any(i.mnemonic == "movzx" and "byte ptr [rdi]" in i.op_str
                  for i in e.disasm_fde(func)[:5]), "u8 formatter width")
    expect(e.rd(0x217d8b, 1), b"/", "parser comparison literal")
    add(rows, e, m, 0x671a10, 0x3f, 0x2e26b0, THREAD_LOCAL, "std::sys::thread_local::native::lazy::destroy<tracing_core::dispatcher::State>",
        "0x6719eb 取析构地址并注册。双端槽+40 置 2，旧值 1 且持有 Arc 时减强计数，最后一份进慢路径。",
        "thread_local", "lazy::destroy", "tracing_core::dispatcher::State")
    add(rows, e, m, 0x671f20, 0x47, 0x5996d0, THIRD, "once_cell::OnceCell<RwLock<Vec<Registrar>>>::initialize",
        "callsite.rs:549 → initialize_or_wait → once_cell lib.rs:1311 所在回调 → default，双端仅首次调用。",
        "once_cell::imp::OnceCell", "RwLock", "tracing_core::dispatcher::Registrar", "initialize")
    add(rows, e, m, 0x672590, 0x7d, 0x2e23f0, DROP, "drop_glue<tracing_core::callsite::dispatchers::Rebuilder>",
        "callsite.rs:445 同调用者，双端测空、释放真实初始化所得读锁、合成写锁及中毒路径。",
        "drop_glue", "tracing_core::callsite::dispatchers::Rebuilder")
    add(rows, e, m, 0x67260d, 0x37, 0x599748, PANIC, "core::panicking::assert_failed<*const DefaultCallsite,*mut DefaultCallsite>",
        "独立 FDE 至 0x672644，callsite.rs:445:13，双端两张指针 Debug 表，核对末条 call 的参数栈。",
        "panicking::assert_failed", "*const tracing_core::callsite::DefaultCallsite", "*mut")
    add(rows, e, m, 0x672670, 0x27, 0x2e2a60, STD, "RwLock<Vec<Registrar>>::default [tracing lazy initializer]",
        "0x9c1470+56 的回调，双端初始化后实际取得读锁。Mac 另有同址 Mutex 别名，此处限该调用路径。",
        "RwLock", "tracing_core::dispatcher::Registrar", "Default>::default")
    add(rows, e, m, 0x6a7bd6, 0x33, 0x5af87f, PANIC, "core::panicking::assert_failed<u8,u8>",
        "独立 FDE 至 0x6a7c09，url parser.rs:1399:13，两端各自复用 u8 Debug 表，三种格式均单字节读取。",
        "panicking::assert_failed::<u8, u8>")


def thread_local(h):
    state, arc = h.alloc(48), h.alloc(32)
    pc = 0x2e26b0 if h.mac else 0x671a10
    calls = []
    trace(h, 0x2e29a0 if h.mac else 0x671e60, calls, "slow", 1)
    if not h.mac:
        trace(h, 0x908ba0, calls, "register", 2)
        for _ in range(2):
            expect(h.call(0x6719c0, (state,))[0], state, "thread_local access")
        expect(calls, [("register", state, pc)], "register once")
        expect(words(h, state, 6), (0, 2, 0, 0, 1, 1), "thread_local empty state")
    for prev, kind, strong in ((0, 1, 1), (2, 1, 1), (1, 0, 1), (1, 2, 1), (1, 1, 2), (1, 1, 1)):
        calls.clear()
        put(h, state, 0, kind, arc, 0, 1, prev)
        put(h, arc, strong)
        h.call(pc, (state,))
        count = strong - int(prev == 1 and kind == 1)
        expect((word(h, state+40), word(h, arc)), (2, count), "destroyed slot and strong count")
        expect(calls, [] if count else [("slow", state+16)], "last strong")


def lazy(h):
    from unicorn import UC_HOOK_CODE
    mac = h.mac
    chain = ((0x5996d0, 0x2e30a0, 0x2e26f0, 0x2e2a60) if mac else
             (0x671f20, 0x672ec0, 0x671f70, 0x672670))
    base, get, drop = ((0x7c8e78, 0x2e24a0, 0x2e23f0) if mac else
                       (0x9c1470, 0x6720a0, 0x672590))
    guard, flag = h.alloc(24), h.alloc(1)
    if mac:
        flag = 0x7c8e68
    # Select both modes in guest memory. Run the real uncontended OnceCell path.
    h.uc.mem_write(flag, b"\x01")
    h.call(get, (guard, flag))
    expect(word(h, guard), 0, "empty rebuilder")
    h.call(drop, (guard,))
    h.uc.mem_write(flag, b"\0")
    expect(word(h, base+56), chain[-1], "lazy callback")
    observed = []
    hook = h.uc.hook_add(UC_HOOK_CODE, lambda u, pc, n, d: observed.append(pc) if pc in chain else None)
    for _ in range(2):
        h.call(get, (guard, flag))
        expect(tuple(observed), chain, "initialize exactly once")
        expect(words(h, guard, 3), (1, base+24, base+8), "read guard")
        expect(word(h, base+8), 17 if mac else 1, "reader held")
        h.call(drop, (guard,))
        expect(words(h, base, 8), (1, 0, 0, 0, 8, 0, 2, 0), "initialized and released")
    h.uc.hook_del(hook)


def assertions(h):
    mac = h.mac
    pcs = (0x599748, 0x5af87f) if mac else (0x67260d, 0x6a7bd6)
    vt0, vt1, vt2 = (0x784a78, 0x784a98, 0x7c5d50) if mac else (0x9713a8, 0x9713c8, 0x974088)
    for vt in (vt0, vt1, vt2):
        fmt = (0x562f90 if mac else 0x6a7bb0) if vt == vt2 else (0x2e25c0 if mac else 0x672560)
        expect(words(h, vt, 4), (0, 8, 8, fmt), "Debug table")
    def wrapper(pc, left, right):
        seen = []
        def inner(uc):
            kind, p, v1, q, v2, msg = args(uc, 6)
            sp = uc.reg_read(reg.UC_X86_REG_RSP)
            seen.append((kind, word(h, p), v1, word(h, q), v2, msg, *words(h, sp+8, 2)))
            put(h, sp, h.RET_SENTINEL)
        h.hooks[0x5b1d33 if mac else 0x925535] = inner
        h.call(pc, (1, 22, 33, 44, 55, 66))
        expect(seen, [(1, 22, left, 33, right, 44, 55, 66)], "assert argument tables")
    wrapper(pcs[0], vt0, vt1)
    wrapper(pcs[1], vt2, vt2)
    negative("assert argument tables", lambda: wrapper(pcs[0], vt2, vt2))
    if mac:
        # The same apparent wrapper shape also exists for usize.
        negative("assert argument tables", lambda: wrapper(0x5b1ae4, vt2, vt2))
    p, val, formatter = h.alloc(8), h.alloc(8), h.alloc(48)
    put(h, p, val)
    put(h, val, 0x41424344ff)
    targets = (0x57dd00, 0x5813b0, 0x5814c0) if mac else (0x92b2b0, 0x92ec90, 0x92ee50)
    seen = []
    for idx, addr in enumerate(targets):
        trace(h, addr, seen, idx, 2)
    for idx, flag in enumerate((0, 0x2000000, 0x4000000)):
        put(h, formatter+16, flag)
        h.call(word(h, vt2+24), (p, formatter))
    expect(seen, [(i, val, formatter) for i in range(3)], "u8 format dispatch")


def headers_static(rows, e, m):
    location(e, 0x677870, "hyper-1.4.1/src/proto/h1/role.rs", 1168, 1388)
    for site in (0x678562, 0x678577, 0x67858c):
        edge(e, site, 0x673660)
    symbol(m, 0x2e6f20, "Http1Transaction>::encode")
    expect([t for _, t in m.call_targets(m.disasm_sym(0x2e6f20))].count(0x2e3940), 3,
           "Encoder cleanup edges")
    edge(e, 0x67c322, 0x67ba90)
    edge(e, 0x680989, 0x67df60)
    edge(e, 0x680997, 0x67e1f0)
    symbol(m, 0x2f5b80, "HeaderCaseMap", "AnyClone>::clone_box")
    mac_calls(m, 0x2f5b80, 0x2ebef0, 0x2ebd60)
    add(rows, e, m, 0x673660, 0xd9, 0x2e3940, DROP, "drop_glue<hyper::proto::h1::encode::Encoder>",
        "h1/role.rs:1168、1388 所在 encode 三处清理，双端两种空变体及 40B 步长的 Bytes 释放。空标签值不同。",
        "drop_glue", "hyper::proto::h1::encode::Encoder>")
    add(rows, e, m, 0x67ba90, 0xb6, 0x2eb200, DROP, "drop_glue<hashbrown::ScopeGuard<&mut RawTableInner,...>>",
        "0x67c322 清理边，双端带析构回调时清 0x80 控制字及镜像、逆址析构、重算余量。空回调路径有差异。",
        "drop_glue", "ScopeGuard<&mut hashbrown::raw::RawTableInner", "rehash_in_place")
    add(rows, e, m, 0x67df60, 0x286, 0x2ebef0, VEC, "Vec<http::header::map::Bucket<Bytes>>::clone",
        "0x680989，双端从 HeaderCaseMap::clone_box 经 +24 进入，96B 步长，区分短名和动态名的克隆。",
        "Vec<http::header::map::Bucket<bytes::bytes::Bytes>>", "Clone>::clone")
    add(rows, e, m, 0x67e1f0, 0x167, 0x2ebd60, VEC, "Vec<http::header::map::ExtraValue<Bytes>>::clone",
        "0x680997，双端从 HeaderCaseMap::clone_box 经 +48 进入，64B 步长，保留前 32B 后克隆 Bytes。",
        "Vec<http::header::map::ExtraValue<bytes::bytes::Bytes>>", "Clone>::clone")


def encoder(h):
    mac = h.mac
    pc = 0x2e3940 if mac else 0x673660
    seen = []
    f = h.RET_SENTINEL+0x220
    trace(h, f, seen, "bytes", 3)
    trace(h, 0x1963d0 if mac else 0x528070, seen, "free", 3)
    obj, vec, table = h.alloc(32), h.alloc(120), h.alloc(32)
    put(h, table+24, f)
    for i in range(2):
        put(h, vec+40*i, table, 12+i, 19+i)
    tags = ((1 << 64)-2, (1 << 64)-1) if mac else (1 << 63, (1 << 63)+1)
    for tag in tags:
        put(h, obj, tag, vec, 2)
        h.call(pc, (obj,))
        expect(seen, [], "Encoder empty variants")
    put(h, obj, 3, vec, 2)
    h.call(pc, (obj,))
    expect(seen, [("bytes", vec+24, 12, 19), ("bytes", vec+64, 13, 20),
                  ("free", vec, 120, 8)], "Encoder trailer drop")


def table_guard(h):
    pc = 0x2eb200 if h.mac else 0x67ba90
    obj, table, ctrl = h.alloc(24), h.alloc(32), h.alloc(16*24+32)+16*24
    f = h.RET_SENTINEL+0x260
    seen = []
    trace(h, f, seen, "drop", 1)
    for n in (4, 8, 16):
        for cb in (f, 0):
            seen.clear()
            put(h, obj, table, cb, 24)
            put(h, table, ctrl, n-1, 0, 3)
            before = bytearray([255]*32)
            after = before.copy()
            before[1] = before[17] = after[1] = after[17] = 7
            for i in (2, n-1):
                before[i] = before[i+16] = 128
            h.uc.mem_write(ctrl, bytes(before))
            h.call(pc, (obj,))
            clean = cb != 0 or h.mac
            expect(h.uc.mem_read(ctrl, 32), after if clean else before, "mirrored controls")
            expect(seen, [("drop", ctrl-72), ("drop", ctrl-n*24)] if cb else [], "drop order")
            count = 1 if clean else 3
            expect(words(h, table+16, 2), (n*7//8-count, count), "table growth and count")


def map_clone(h):
    # Exercise the two helpers inside the real caller, with only Bytes::clone replaced.
    src, buckets, extras, table = (h.alloc(size) for size in (96, 192, 128, 32))
    pc, vt = (0x2f5b80, 0x785d60) if h.mac else (0x6808e0, 0x971f80)
    expect(word(h, vt+32), pc, "HeaderCaseMap vtable")
    f = h.RET_SENTINEL+0x240
    put(h, table, f)
    seen = []
    def clone(uc):
        out, obj, data, length = args(uc, 4)
        seen.append((obj, data, length))
        put(h, out, table, data+100, length, word(h, obj))
    h.hooks[f] = clone
    for n in (0, 2):
        seen.clear()
        put(h, src, 0, 0, 0, 2, buckets, n, 2, extras, n, 2, 0, 0)
        for i in range(n):
            b, x = buckets+96*i, extras+64*i
            put(h, b, i, 3, 5, table, 11+i, 20+i, 30+i, table if i else 0,
                40+i, 50+i, 60+i, 70+i)
            put(h, x, 0, 9, 1, 10, table, 80+i, 90+i, 100+i)
        dst, got = h.call(pc, (src,))
        expect(got, vt, "clone_box result table")
        expect(seen, [(buckets+48, 11, 20), (buckets+176, 41, 51), (buckets+144, 12, 21),
                      (extras+56, 80, 90), (extras+120, 81, 91)] if n else [], "clone order")
        for ofs, stride in ((24, 96), (48, 64)):
            cap, p, length = words(h, dst+ofs, 3)
            expect((cap, length), (n, n), "Vec clone length")
            for i in range(n):
                base = p+i*stride
                if ofs == 24:
                    expect(words(h, base+24, 4), (table, 111+i, 20+i, 30+i), "Bucket value")
                    expect(word(h, base+88) & 0xffff, 70+i, "Bucket index")
                    if i:
                        expect(words(h, base+56, 4), (table, 141, 51, 61), "dynamic name")
                    else:
                        expect((word(h, base+56), word(h, base+64)&255), (0, 40), "short name")
                else:
                    expect(words(h, base, 8), (0, 9, 1, 10, table, 180+i, 90+i, 100+i), "ExtraValue")


def upgrade_static(rows, e, m):
    location(e, 0x52bf40, "hyper-1.4.1/src/client/dispatch.rs", 281)
    edge(e, 0x52c5b3, 0x67ede0)
    for site in (0x540598, 0x5418dd, 0x54193a):
        edge(e, site, 0x67eeb0)
    for site in (0x5405e3, 0x541f8f):
        edge(e, site, 0x67eeb0, "jmp")
    for site in (0x68039f, 0x6803df):
        edge(e, site, 0x67fcc0)
    check({0x683690, 0x697380, 0x680370} <= set(e.callees_of(0x67ede0)), "prepare edges")
    mac_calls(m, 0x1d8c40, 0x2f2a70)
    mac_calls(m, 0x1b3120, 0x2f2b40)
    mac_calls(m, 0x2f2a70, 0x2ee110, 0x301940, 0x2f46b0)
    mac_calls(m, 0x2f2b40, 0x32b110)
    mac_calls(m, 0x2f46b0, 0x2f3c20)
    symbol(m, 0x1d8c40, "UpgradeableConnection", "Future>::poll")
    symbol(m, 0x1b3120, "hyper::proto::h1::conn::Conn", "poll_read_keep_alive")
    symbol(m, 0x2ee110, "hyper::upgrade::pending")
    symbol(m, 0x301940, "tokio::sync::oneshot::State>::set_complete")
    symbol(m, 0x2f46b0, "Arc", "oneshot::Inner", "Upgraded", "drop_slow")
    symbol(m, 0x32b110, "BytesMut", "Drop>::drop")
    add(rows, e, m, 0x67ede0, 0xd0, 0x2f2a70, THIRD, "hyper::proto::h1::conn::State::prepare_upgrade",
        "0x52c5b3，双端构造并替换 pending 对，测新旧 Arc 强计数、完成位和唤醒条件。接收端偏移不同。",
        "hyper::proto::h1::conn::State>::prepare_upgrade")
    add(rows, e, m, 0x67eeb0, 0x15b, 0x2f2b40, THIRD, "hyper::proto::h1::conn::State::close",
        "0x9bc858 三调两跳，双端测读写状态、缓冲清理和重复关闭。+0xe8 空标签随目标变化。",
        "hyper::proto::h1::conn::State>::close")
    add(rows, e, m, 0x67fcc0, 0x122, 0x2f3c20, DROP, "drop_glue<UnsafeCell<Option<Result<hyper::upgrade::Upgraded,Error>>>>",
        "由 prepare_upgrade 对应的 0x680370 进入 +56 清理，双端测 None、成功和错误时的释放顺序及 112B 外壳。",
        "drop_glue", "UnsafeCell", "Option", "Result<hyper::upgrade::Upgraded, hyper::error::Error>")


def upgrades(h):
    mac = h.mac
    prep, close, slow = ((0x2f2a70, 0x2f2b40, 0x2f46b0) if mac else
                         (0x67ede0, 0x67eeb0, 0x680370))
    seen = []
    state, vt, payload = h.alloc(320), h.alloc(32), h.alloc(32)
    f = h.RET_SENTINEL+0x280
    trace(h, f, seen, "drop", 1)
    trace(h, f+8, seen, "wake", 1)
    trace(h, f+16, seen, "bytes", 3)
    trace(h, 0x1963d0 if mac else 0x528070, seen, "free", 3)
    trace(h, 0x32b110 if mac else 0x6ba390, seen, "buffer", 1)
    put(h, vt, f, 32, f+8, f+16)
    for bits in (0, 1, 5):
        seen.clear()
        put(h, state+16, 0, 0)
        rx = h.call(prep, (state,))[0]
        pending = word(h, state+24)
        expect(words(h, state+16, 2), (1, word(h, rx+(32 if mac else 24))), "pending pair")
        expect(words(h, pending, 2), (2, 1), "new Arc")
        put(h, pending+32, vt, payload, bits)
        new_rx = h.call(prep, (state,))[0]
        expect(word(h, new_rx+(32 if mac else 24)) != pending, True, "fresh pair")
        expect((word(h, pending), word(h, pending+48)), (1, bits if bits&4 else bits|2), "replacement")
        expect(seen, [("wake", payload)] if bits == 1 else [], "waker condition")

    buf = h.alloc(80)
    put(h, buf, vt, payload, 13)
    for tag, subtag, drop in ((0, 0, False), (1, 0, True), (1, 3, False), (2, 1, True), (2, 2, False)):
        seen.clear()
        put(h, state+128, tag, subtag)
        put(h, state+184, buf)
        put(h, state+232, 2, buf, 1)
        for _ in range(2):
            h.call(close, (state,))
        expected = [("buffer", state+184)] if drop else []
        expect(seen, expected+[("bytes", buf+24, payload, 13), ("free", buf, 80, 8)], "close once")
        expect((word(h, state+128), word(h, state+232), word(h, state+309)&255),
               (4, (1 << 63)+(3 if mac else 5), 2), "closed state")

    # Invoke the real Arc destructor on synthetic None, Ok and Err payloads.
    obj, ptr, err = h.alloc(112), h.alloc(8), h.alloc(24)
    put(h, ptr, obj)
    put(h, vt, f, 32, 8, f+16)
    put(h, err, payload, vt)
    for mode in range(3):
        seen.clear()
        put(h, obj, 0, 1)
        put(h, obj+56, int(mode != 0), payload if mode == 1 else 0, vt if mode == 1 else err,
            vt, buf, 13, 0)
        h.call(slow, (ptr,))
        result = [("bytes", obj+104, buf, 13)] if mode == 1 else []
        if mode:
            result += [("drop", payload), ("free", payload, 32, 8)]
        if mode == 2:
            result += [("free", err, 24, 8)]
        expect(seen, result+[("free", obj, 112, 8)], "oneshot cleanup")


# RawVec<T>::grow_one is not identifiable from a stride alone.
GROW = (
    (0x67f690, 0x59a820, 8, 72, "ExtraValue<HeaderValue>", "ExtraValue<http::header::value::HeaderValue>",
     (0x67647f, 0x67689a), "h1/role.rs 解析器两处 72B"),
    (0x67f700, 0x59a890, 8, 64, "ExtraValue<Bytes>", "ExtraValue<bytes::bytes::Bytes>",
     (0x6760eb, 0x676997), "同一 h1/role.rs 解析器另两处 64B"),
    (0x6a7e70, 0x59bc00, 4, 4, "u32", "RawVec<u32>", (0x6a6cd6,),
     "host.rs 的 parse_ipv4number 后追加 u32，解析返回 0xffffffff，排除同宽 char"),
    (0x6abe80, 0x59bf40, 8, 16, "(usize, char)", "RawVec<(usize, char)>", (0x6b0818,),
     "punycode.rs 的 decode，与 0x6ab430 共享调用者"),
)


def url_static(rows, e, m):
    location(e, 0x675120, "hyper-1.4.1/src/proto/h1/role.rs", 998, 1001)
    location(e, 0x6a6880, "url-2.5.2/src/host.rs", 82, 262, 333)
    location(e, 0x6a6150, "url-2.5.2/src/host.rs", 288, 291)
    location(e, 0x6a3e90, "url-2.5.2/src/parser.rs", 440)
    location(e, 0x6b03c0, "idna-0.5.0/src/punycode.rs", 33, 75, 110)
    edge(e, 0x6a3eba, 0x6a78d0)
    edge(e, 0x6a6cb6, 0x6a6150)
    edge(e, 0x6b09cd, 0x6ab430)
    symbol(m, 0x2e49a0, "Http1Transaction>::parse")
    symbol(m, 0x3162f0, "url::host::Host>::parse")
    symbol(m, 0x317b40, "url::host::parse_ipv4number")
    symbol(m, 0x320cd0, "idna::punycode::Decoder>::decode")
    symbol(m, 0x313bc0, "url::parser::Parser>::parse_url")
    mac_calls(m, 0x2e49a0, 0x59a820, 0x59a890)
    mac_calls(m, 0x3162f0, 0x317b40, 0x59bc00)
    mac_calls(m, 0x320cd0, 0x59bf40, 0x31b620)
    mac_calls(m, 0x313bc0, 0x314fb0)
    calls = dict(m.call_targets(m.disasm_sym(0x3162f0)))
    expect((calls[0x316716], calls[0x316734]), (0x317b40, 0x59bc00), "number before Vec growth")
    symbol(m, 0x59bfb0, "RawVec<char>", "grow_one")
    negative("typed grow edge", lambda: expect(calls[0x316734], 0x59bfb0, "typed grow edge"))
    # Linux host.rs immediately records the low 32 bits of the parsed component.
    body = {i.address: i.op_str for i in e.disasm_fde(0x6a6880)}
    expect(body[0x6a6c8e], "dword ptr [rax + rbx*4], ebp", "component store width")
    for pc, mac, align, width, name, marker, sites, context in GROW:
        for site in sites:
            edge(e, site, pc)
        add(rows, e, m, pc, 0x64, mac, VEC, f"RawVec<{name}>::grow_one",
            f"{context}，双端验证最小容量 4、翻倍、分配与重分配 {width}B/{align}。",
            "raw_vec::RawVec", marker, "grow_one")
    add(rows, e, m, 0x6a78d0, 0x145, 0x314fb0, SLICE, "str::trim_matches<url::parser::c0_control_or_space>",
        "parser.rs:440 调用，双端遍历 ASCII 边界及多字节字符，0..32 仅从两端移除，核对原切片起点和长度。",
        "trim_matches", "url::parser::c0_control_or_space")
    add(rows, e, m, 0x6ab430, 0x76, 0x31b620, SORT, "smallsort::insertion_sort_shift_left<(usize,char)>",
        "0x6b09cd，双端 punycode::Decoder::decode 调用，16B 步长、无符号键、稳定次序及已排序前缀。",
        "insertion_sort_shift_left", "(usize, char)", "idna::punycode::Decoder")


def growth(h):
    alloc, realloc = (0x1963c0, 0x1963e0) if h.mac else (0x528060, 0x528080)
    seen = []
    def record(pc, n):
        old = h.hooks[pc]
        def fn(uc):
            seen.append(args(uc, n))
            return old(uc)
        h.hooks[pc] = fn
    record(alloc, 2)
    record(realloc, 4)

    def probe(pc, align, width):
        v = h.alloc(24)
        for cap in (0, 1, 3, 8):
            seen.clear()
            old = h.alloc(max(8, cap*width))
            data = bytes(i % 251 for i in range(cap*width))
            h.uc.mem_write(old, data)
            put(h, v, cap, old, 0x1212)
            h.call(pc, (v,))
            new = max(4, 2*cap)
            layout = (old, cap*width, align, new*width) if cap else (new*width, align)
            expect(seen, [layout], "grow layout")
            p = word(h, v+8)
            expect((word(h, v), p != old, word(h, v+16)), (new, True, 0x1212), "grow capacity")
            expect(h.uc.mem_read(p, len(data)), data, "reallocation copy")
    for pc, mac, align, width, *_ in GROW:
        probe(mac if h.mac else pc, align, width)
    negative("grow layout", lambda: probe(0x59a890 if h.mac else 0x67f700, 8, 72))


def url_helpers(h):
    # No DNS, sockets or host data. These inputs are parser fragments in memory.
    num, trim, insert = ((0x317b40, 0x314fb0, 0x31b620) if h.mac else
                         (0x6a6150, 0x6a78d0, 0x6ab430))
    p = h.alloc(128)
    for data, value in ((b"017", 15), (b"4294967295", 0xffffffff), (b"0x7f", 127)):
        h.uc.mem_write(p, data)
        expect(h.call(num, (p, len(data))), (1, value), "number before u32 push")
    controls = bytes(range(33))
    samples = [b"", controls, b"\0a \0b\0", "\t\u00a0λ字🍎\u3000\r".encode()]
    for i in range(128):
        samples.append(bytes((i, 65, i)))
    for data in samples:
        h.uc.mem_write(p, data)
        result = data.strip(controls)
        expect(h.call(trim, (p, len(data))), (p+data.index(result), len(result)), "trim slice")
    for prefix, items in (
        (1, [(4, 97)]),
        (1, [(2**64-1, 65), (1, 98), (1, 85), (0, 123), (2**63, 65)]),
        (3, [(1, 88), (2, 89), (3, 90), (0, 0x1f34e), (2, 65)]),
    ):
        for j, pair in enumerate(items):
            put(h, p+16*j, *pair)
        h.call(insert, (p, len(items), prefix))
        got = [struct.unpack("<QI", h.uc.mem_read(p+16*i, 12)) for i in range(len(items))]
        expect(got, sorted(items, key=lambda item: item[0]), "stable unsigned key")


def verify(elf, sources=None):
    """Return domain, subtype, proposed role, Mac VA and evidence by Linux VA.

    The common sources argument is unused. The two original images are sufficient.
    """
    expect(sha256(elf.data).hexdigest(), LINUX_SO_SHA256, "Linux fingerprint")
    expect(elf.rel[0x9bac98], 0x3c2530, "positive GOT control")
    m = MachO64(REF/"macos/libgraphwarrust-x86_64.dylib", "x64")
    expect(sha256(m.data).hexdigest(), MAC_SHA, "macOS fingerprint")
    rows = {}
    connected_static(rows, elf, m)
    drops_static(rows, elf, m)
    tracing_static(rows, elf, m)
    headers_static(rows, elf, m)
    upgrade_static(rows, elf, m)
    url_static(rows, elf, m)
    for mac, binary in ((False, elf), (True, m)):
        h = Guest(binary, mac)
        connected(h)
        drop_result(h)
        guards(h)
        thread_local(h)
        lazy(h)
        assertions(h)
        encoder(h)
        table_guard(h)
        map_clone(h)
        upgrades(h)
        growth(h)
        url_helpers(h)
    expect(len(rows), 28, "covered entries")
    return dict(sorted(rows.items()))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ns = ap.parse_args()
    out = verify(LinuxElf(REF/"game/libgraphwarrust.so"))
    for pc, (cls, sub, name, mac, detail) in out.items():
        print(hex(pc), cls, sub, name, hex(mac) if mac else "-", detail, sep="\t")
    print(f"OK {len(out)} FDEs")
