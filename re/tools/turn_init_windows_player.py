#!/usr/bin/env python3
"""Execute Windows x64 turn constructors with marked stack and return storage.

Use synthetic initialized TLS, heap and subscription boundaries. The marker in
the inactive payload is a storage observation only, never a Rust value.
"""

from argparse import ArgumentParser
from pathlib import Path
import re
from struct import pack, unpack, unpack_from
import subprocess

from capstone import CS_OP_IMM
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.x86_const import UC_X86_REG_RIP as RIP

from linux_history_contracts import normalized
from linux_oracle import _require as check
from turn_timer_init import instructions
from windows_machine import WindowsMachine
from windows_pe_check import ORIGINAL_SHA256, load_dll

U64 = (1 << 64) - 1
KEYS = [(12345, 67890), (U64, 0x1234567890123456)]
MARKERS = [0, 0x12345678, 0x98ABCDEF, 0xFFFFFFFF]
EVENTS = [b"new_connection_event", b"entity_removed_event"]


def calls(m, address):
    ins = list(instructions(m, False, address))
    check(ins[-1].mnemonic == "ret", hex(address))
    out = []
    for i in ins:
        if i.mnemonic == "call":
            check(i.operands[0].type == CS_OP_IMM, hex(i.address))
            out.append(i.operands[0].imm)
    return out


RUST_196 = b"ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"
RUST_199 = b"58cf8f9c35b355199727627d07ae34a4e2846d67"


def methods(m, player, old_tls):
    if not player:
        data = m.method(("graphwar_turn_manager", "GraphwarTurnData"), "new", 0x4A6F0)
        outer = m.method(
            ("graphwar_turn_manager", "GraphwarTurnManager"), "new", 0x4B380
        )
        sub = m.method(
            ("graphwar_event_handler", "GraphwarEventHandler"),
            "subscribe_to_event",
            0x134960,
        )
        check(calls(m, data) == [0x1800E2700], "Storage::get")
        return data, outer, 0x180140380, 0x1801E3190, 0x1801E3150, 0x180062C50, sub

    lines = subprocess.check_output(
        ["nm", "-C", "--defined-only", m.pe.path], text=True
    )
    check(m.pe.path.read_bytes() == m.pe.data, "DLL changed during inspection")
    symbols = []
    for line in lines.splitlines():
        row = line.split(None, 2)
        if len(row) == 3 and row[1] in ("T", "t"):
            symbols.append((int(row[0], 16), row[2]))

    def one(name):
        hits = [pc for pc, symbol in symbols if symbol == name]
        check(len(hits) == 1 and hits[0] in m.text, (name, hits))
        return hits[0]

    owner = "gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager"
    legacy = any(name == owner + "::new" for _, name in symbols)
    if legacy:
        check(
            old_tls and not any(name == f"<{owner}>::new" for _, name in symbols),
            "mixed ABI",
        )

    def method(pair):
        return one(f"{pair}::new" if legacy else f"<{pair}>::new")

    outer = method(owner)
    data = method("gw2_rebuild::graphwar_turn_manager::GraphwarTurnData")
    cyclic = calls(m, outer)[0]
    if legacy:
        check((cyclic, "alloc::rc::Rc<T,A>::new_cyclic_in") in symbols, "cyclic target")
    else:
        check(
            cyclic
            == one(
                f"<alloc::rc::Rc<core::cell::RefCell<{owner}>>>::new_cyclic_in::"
                f"<<{owner}>::new::{{closure#0}}>"
            ),
            "cyclic instance",
        )
    shim = one("__rustc::__rust_no_alloc_shim_is_unstable_v2")
    alloc = one("__rustc::__rust_alloc")
    event = "gw2_rebuild::graphwar_event_handler::GraphwarEventHandler"
    sub = one((event if legacy else f"<{event}>") + "::subscribe_to_event")
    # Several TLS closures share the spelling. Pin the caller and argument source.
    keys = calls(m, cyclic)[2]
    if legacy:
        check(
            (keys, "core::ops::function::FnOnce::call_once") in symbols, "key accessor"
        )
    else:
        check(
            any(
                pc == keys
                and name.startswith("<<std::hash::random::RandomState>::new::KEYS::")
                and name.endswith("::call_once")
                for pc, name in symbols
            ),
            "key accessor",
        )
    if old_tls:
        [getter] = calls(m, data)
        label = (
            "std::sys::thread_local::os::Storage<T,_>::get"
            if legacy
            else (
                "<std::sys::thread_local::os::Storage<core::cell::Cell<(u64, u64)>, 8>>::get::"
                "<<std::hash::random::RandomState>::new::KEYS::__rust_std_internal_init_fn>"
            )
        )
        check((getter, label) in symbols, "TLS lookup")
        jump = instructions(m, False, keys)
        move = next(jump)
        check((move.mnemonic, move.op_str) == ("mov", "rdx, rcx"), "TLS argument")
        load = next(jump)
        check(
            load.mnemonic == "mov" and load.op_str.startswith("rcx, qword ptr [rip"),
            "TLS descriptor",
        )
        last = next(jump)
        check(
            last.mnemonic == "jmp"
            and last.operands[0].type == CS_OP_IMM
            and last.operands[0].imm == getter,
            "TLS tail call",
        )
    else:
        guard = one("std::sys::thread_local::guard::windows::enable")
        tls = one("TlsGetValue")
        check(calls(m, data) == calls(m, keys) == [guard, tls], "TLS calls")
        m.hook(guard, lambda *_: None)
    return data, outer, cyclic, shim, alloc, keys, sub


def storage(m, method):
    load = next(
        i
        for i in instructions(m, False, method)
        if i.mnemonic == "mov" and "[rip" in i.op_str
    )
    return m.rq(load.address + load.size + load.disp)


def run(m, role="current", reference=None):
    player = reference is not None
    previous = role == "zero"
    late = role == "late"
    old_tls = not player
    if player:
        producers = set(re.findall(rb"rustc/([0-9a-f]{40})", m.pe.data))
        check(
            len(producers) == 1 and producers <= {RUST_196, RUST_199}, "rustc producer"
        )
        old_tls = producers == {RUST_196}
        check(not (previous and old_tls), "expected a 1.99.1 explicit-zero control")
    data, outer, cyclic, shim, alloc, keys, sub = methods(m, player, old_tls)
    check(
        calls(m, outer) == [cyclic, shim, alloc, sub, shim, alloc, sub], "manager calls"
    )
    check(calls(m, cyclic) == [shim, alloc, keys, shim, alloc], "cyclic calls")
    print(
        m.pe.sha256, "data, manager, cyclic", *(hex(p) for p in (data, outer, cyclic))
    )
    # Up to and including the first return. Do not mask register choices,
    # non-call branch displacements or immediate data.
    bodies = [normalized(instructions(m, False, pc)) for pc in (data, outer, cyclic)]
    lengths = [len(b) for b in bodies]
    slot = storage(m, data)
    check(slot == storage(m, keys), "different TLS descriptors")
    check(m.rq(slot) != 0 and m.rq(slot + 24) == 0, "unexpected TLS descriptor")
    m.wr(slot + 24, pack("<I", 8))
    [get] = [pc for pc, names in m.text.items() if "TlsGetValue" in names]
    [slot_rva] = [
        rva
        for dll, name, rva in m.pe.imports()
        if dll.lower() == "kernel32.dll" and name == "TlsGetValue"
    ]
    thunk = next(instructions(m, False, get))
    check(
        thunk.mnemonic == "jmp"
        and thunk.address + thunk.size + thunk.disp == m.pe.image_base + slot_rva,
        "TLS import",
    )
    seed, handler, queue, weak = [m.alloc(32) for _ in range(4)]
    rc, arc, box1, box2 = [m.alloc(size) for size in (56, 128, 8, 8)]
    area = m.alloc(128)
    out = area + 16
    log = []

    def tls(index, *_):
        check(index == 7, "TLS index")
        log.append("keys")
        return seed

    def allocate(size, align, *_):
        check(align == 8, align)
        log.append(size)
        return next(allocations)

    def subscribe(obj, name, length, capture):
        check(obj == handler and length == 20 and m.rq(capture) == rc, "subscription")
        check(m.rq(rc + 16) == U64, "turn manager borrow")
        log.append(m.rd(name, length))

    m.hook(get, tls)
    m.hook(shim, lambda *_: None)
    m.hook(alloc, allocate)
    m.hook(sub, subscribe)
    frame = m.SP - 0x60 - (0xD8 if previous else 0xF8)
    temp = frame + (0x78 if previous else 0x70)
    source = temp + 4 if previous else frame + 0xB4
    seen = set()
    allocations = iter(())

    # Within the original and current frames the same scratch value backs
    # data+36. The earlier layout clears the entire pair in the temporary.
    def one(pair, marker, shift):
        nonlocal allocations
        initial = pack("<QQ", *pair)
        advanced = pack("<QQ", (pair[0] + 1) & U64, pair[1])
        accesses = []

        def observe(u, kind, addr, size, *_):
            accesses.append((kind == UC_MEM_READ, addr, size, u.reg_read(RIP)))

        def invoke(entry, *args):
            log.clear()
            accesses.clear()
            m.wr(seed, initial)
            trace = m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe)
            try:
                result = m.invoke(entry, *args)[0]
            finally:
                m.uc.hook_del(trace)
            check(m.rd(seed, 16) == advanced, "hash seed consumption")
            return result

        def touches(field):
            records = []
            for read, addr, width, pc in accesses:
                if addr < field + 4 and field < addr + width:
                    check(addr <= field and field + 4 <= addr + width, "split word")
                    records.append((read, pc))
            return records

        allocations = iter(())
        m.wr(area, b"\xa5" * 128)
        m.wr(out + 36 + shift, pack("<I", marker))
        check(invoke(data, out) == out and log == ["keys"], "direct result")
        writes = []
        for read, addr, width, pc in accesses:
            if addr < area + 128 and area < addr + width:
                check(not read, ("return buffer read", hex(pc)))
                writes.extend(range(addr - out, addr - out + width))
        check(
            sorted(writes) == [*range(40 if previous else 36), *range(40, 89)],
            ("direct coverage", writes),
        )
        # The TLS accessor in 1.96 is out of line. Check the order of the two
        # final stores separately from the contents of the completed value.
        start = 0x51 if old_tls else 0x6C
        zero = data + (0x4C if previous else start if late else start + 4)
        mode = data + (0x74 if previous else start + 7 if late else start)
        check(
            [pc for read, addr, _, pc in accesses if addr == out + 88] == [mode],
            "mode store",
        )
        check(touches(out + 32) == [(False, zero)], "direct tag")
        check(
            touches(out + 36) == ([(False, zero)] if previous else []), "direct payload"
        )
        expected = 0 if previous else 0xA5A5A5A5 if shift else marker
        check(
            unpack("<4QII", m.rd(out, 40)) == (0, 4, 0, 0, 0, expected),
            "rotation and timer",
        )
        ctrl = m.rq(out + 40)
        check(m.rd(ctrl, 16) == b"\xff" * 16, "empty table")
        check(m.rd(out + 48, 41) == bytes(24) + initial + b"\0", "table, keys and mode")
        allocations = iter((rc, arc, box1, box2))
        m.wr(rc, b"\x5c" * 56)
        m.wr(arc, b"\x5c" * 128)
        m.wr(m.SP - 1024, b"\xa5" * 1024)
        m.wr(source + shift, pack("<I", marker))
        check(invoke(outer, handler, queue, weak) == rc, "returned Rc")
        check(log == [56, "keys", 120, 8, EVENTS[0], 8, EVENTS[1]], log)
        check(
            unpack("<7Q", m.rd(rc, 56)) == (1, 4, 0, rc, queue, weak, arc),
            "manager state",
        )
        check(unpack("<QQH", m.rd(arc, 18)) == (1, 1, 0), "Arc and mutex")
        check(m.rd(arc + 24, 89) == m.rd(out, 89), "independent and inline data")
        if previous:
            tag = payload = cyclic + 0x68
            read, write = cyclic + 0x12F, cyclic + 0x134
        else:
            tag, payload = cyclic + 0xB7, cyclic + 0xC7
            read, write = cyclic + 0x153, cyclic + 0x158
            check(touches(source) == [(True, cyclic + 0xBF)], "stack source")
        check(touches(temp) == [(False, tag), (True, read)], "temporary tag")
        check(
            touches(temp + 4) == [(False, payload), (True, read)], "temporary payload"
        )
        for off in (56, 60):
            check(touches(arc + off) == [(False, write)], "Arc copy")
        seen.add((pair, shift, expected))

    for pair in KEYS:
        for marker in MARKERS:
            one(pair, marker, 0)
        for shift in (-4, 4):
            one(pair, MARKERS[1], shift)
    check(len(seen) == (6 if previous else 12), "case coverage")
    if player:
        matches = [a == b for a, b in zip(bodies, reference, strict=True)]
        print("normalized lengths and matches", lengths, matches)
        check(
            matches == [old_tls and not late, True, not previous],
            "wrong normalized body match",
        )
        expected = [130, 241, 370] if previous else [101 if old_tls else 129, 241, 406]
        check(lengths == expected, lengths)
    else:
        check(lengths == [101, 241, 406], lengths)

    state = "explicit zero" if previous else "sret untouched, Arc follows scratch"
    print(
        role if player else "reference",
        state,
        "2 key pairs x (4 markers + 2 neighbors)",
    )
    return bodies


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument(
        "--deadline-first",
        type=Path,
        action="append",
        default=[],
        help="control with the mode store after the deadline tag",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    seen = {ORIGINAL_SHA256}
    reference = run(WindowsMachine())
    if not args.previous:
        print("SKIP explicit-zero control DLL")
    if not args.deadline_first:
        print("SKIP deadline-first control DLL")
    subjects = (
        [(p, "current") for p in args.player]
        + [(p, "zero") for p in args.previous]
        + [(p, "late") for p in args.deadline_first]
    )
    for path, role in subjects:
        pe = load_dll(path, expect_sha=False)
        (header,) = unpack_from("<I", pe.data, 0x3C)
        check(
            unpack_from("<H", pe.data, header + 4) == (0x8664,),
            "expected Windows AMD64",
        )
        check(pe.sha256 not in seen, "duplicate or original Windows DLL")
        seen.add(pe.sha256)

        class Player(WindowsMachine):
            def specimen(self):
                return pe

        run(Player(), role, reference)


if __name__ == "__main__":
    main()
