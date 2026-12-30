#!/usr/bin/env python3
"""Execute Windows x64 turn constructors with marked stack and return storage.

Use synthetic initialized TLS, heap and subscription boundaries. The marker in
the inactive payload is a storage observation only, never a Rust value.
"""

import re
import subprocess
from argparse import ArgumentParser
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from struct import pack, unpack, unpack_from

from capstone import CS_OP_IMM
from linux_history_contracts import normalized
from linux_oracle import _require as check
from turn_timer_init import instructions
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.x86_const import UC_X86_REG_RIP as RIP
from unicorn.x86_const import UC_X86_REG_RSP as RSP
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


@dataclass(frozen=True)
class Frame:
    size: int
    temp: int
    # Tag, source read, payload store, mode, vector read and heap store.
    sites: tuple

    @classmethod
    def select(cls, early, previous):
        if early:
            check(not previous, "explicit-zero control uses the player frame")
            return cls(0xE8, 0x28, (0xAE, 0xB6, 0xBE, 0xE6, 0x143, 0x148))
        if previous:
            return cls(0xD8, 0x40, (0x68, None, 0x68, 0xCB, 0x12F, 0x134))
        return cls(0xF8, 0x38, (0xB7, 0xBF, 0xC7, 0xF2, 0x153, 0x158))


@dataclass(frozen=True)
class Paint:
    fill: int
    marker: int | None
    shift: int

    def byte(self, mask=0):
        return bytes([self.fill ^ mask])

    def gaps(self):
        return bytes(self.fill ^ i for i in range(1, 7)), bytes(
            self.fill ^ i for i in range(7, 14)
        )

    def words(self, explicit_zero):
        if explicit_zero:
            return bytes(4), bytes(4)
        if self.marker is not None and not self.shift:
            return (pack("<I", self.marker),) * 2
        return self.byte() * 4, self.byte(0x33) * 4

    def expected(self, ctrl, keys, explicit_zero):
        """Model assigned bytes and all untouched bytes, including both guards."""
        prefix = pack("<4QI", 0, 4, 0, 0, 0)
        tail = pack("<4Q", ctrl, 0, 0, 0) + keys + b"\0"
        word, stack_word = self.words(explicit_zero)
        sret = self.byte() * 16 + prefix + word + tail + self.byte() * 23
        pad1, pad2 = self.gaps()
        model = pack("<QQH", 1, 1, 0) + pad1 + prefix + stack_word + tail + pad2
        guard = self.byte(0x0F) * 16
        return sret, model, guard + model + guard


def exercise(m, d, u, c, get, alloc, sub, *, early=False, old_tls=True, role="current"):
    """Run the constructor pair with independently marked return, stack and heap."""
    if not __debug__:
        raise RuntimeError("run without -O")
    # d/u/c are the data, outer manager and cyclic constructor entries.
    tag = m.pe.sha256[:12]
    previous = role == "zero"
    late = role == "late"
    assert role in ("current", "zero", "late") and (
        not early or (old_tls and role == "current")
    )
    storage = m.alloc(32)
    seed = storage + (16 if early else 0)
    if early:
        m.wq(storage + 8, 1)
    else:
        m.wr(storage + 16, pack("<I", 7))
    handler, queue, weak = (m.alloc(32) for _ in range(3))
    rc = m.alloc(56)
    arc = m.alloc(152) + 16
    boxes = [m.alloc(8), m.alloc(8)]
    out = m.alloc(128) + 16
    layout = Frame.select(early, previous)
    frame = m.SP - 0x60 - layout.size
    staging = frame + layout.temp
    scratch = staging + (60 if previous else 124)
    log, accesses = [], []

    def get_ready(index, *_):
        assert index == 7
        log.append("tls")
        return storage

    def allocate(size, align, *_):
        assert align == 8 and size == {1: 56, 3: 120, 4: 8, 6: 8}[len(log)]
        log.append(size)
        return next(blocks)

    def subscribe(obj, ptr, length, capture):
        assert obj == handler and length == 20 and m.rq(capture) == rc
        assert capture == {5: boxes[0], 7: boxes[1]}[len(log)] and m.rq(rc + 16) == U64
        log.append(m.rd(ptr, length))

    def note_frame(uc, *_):
        assert uc.reg_read(RSP) == frame
        log.append("frame")

    def watch(uc, op, p, n, *_):
        accesses.append((op == UC_MEM_READ, p, n, uc.reg_read(RIP)))

    def inside(p, n):
        return [
            (r, a - p, w, pc) for r, a, w, pc in accesses if a < p + n and p < a + w
        ]

    def check_bytes(p, n, read, wanted):
        actual = sorted(
            b for r, a, w, _ in inside(p, n) if r == read for b in range(a, a + w)
        )
        assert actual == list(wanted), (tag, hex(p), read, actual)

    def expect(p, n, *wanted):
        seq = inside(p, n)
        assert all(a <= 0 and a + w >= n for r, a, w, pc in seq), seq
        assert [(r, pc) for r, a, w, pc in seq] == list(wanted), (
            tag,
            hex(p),
            seq,
            wanted,
        )

    def invoke(pc, args, ret, events):
        log.clear()
        accesses.clear()
        m.wr(seed, initial)
        check(m.invoke(pc, *args)[0] == ret, ("result", hex(pc)))
        assert m.rd(seed, 16) == advanced
        assert log == events, (tag, log)
        check(next(blocks, None) is None, "unused allocation")

    m.hook(get, get_ready)
    m.hook(alloc, allocate)
    m.hook(sub, subscribe)
    m.uc.hook_add(UC_HOOK_CODE, note_frame, begin=c + 12, end=c + 12)
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, watch)

    # rustc 1.99 inlines the TLS access in the data constructor.
    start = 0x4A if early else 0x51 if old_tls else 0x6C
    mode = d + (0x74 if previous else start + 7 if late else start)
    tag_pc = d + (0x4C if previous else start if late else start + 4)
    cz, read, write, cm, load, copy = sites = tuple(
        c + x if x is not None else None for x in layout.sites
    )
    cases = [(None, 0), *((k, 0) for k in MARKERS), (MARKERS[1], -4), (MARKERS[1], 4)]
    words = []
    seen = set()
    for (k1, k2), fill, (marker, shift) in product(KEYS, (0xA5, 0x5A), cases):
        initial = pack("<QQ", k1, k2)
        advanced = pack("<QQ", (k1 + 1) & U64, k2)
        # Deliberately unrelated backgrounds in sret, stack, and heap.
        paint = Paint(fill, marker, shift)
        heap_fill = paint.byte(0x0F)
        pad1, pad2 = paint.gaps()
        # Distinguish the scratch word from its destination and the 13 gaps.
        temp_word = bytes(fill ^ i for i in range(14, 18))
        assert temp_word != paint.words(previous)[1]
        m.wr(out - 16, paint.byte() * 128)
        if marker is not None:
            m.wr(out + 36 + shift, pack("<I", marker))
        blocks = iter(())
        invoke(d, (out,), out, ["tls"])
        # Include both guards and guarantee no reads of the entire return buffer.
        check_bytes(out - 16, 128, True, [])
        check_bytes(
            out - 16, 128, False, [*range(16, 56 if previous else 52), *range(56, 105)]
        )
        stamps = [(False, 88, 1, mode), (False, 32, 8 if previous else 4, tag_pc)]
        writes = inside(out, 96)
        if previous:
            assert stamps[1] in writes and stamps[0] == writes[-1]
        else:
            assert writes[-2:] == (stamps[::-1] if late else stamps)

        ctrl = m.rq(out + 40)
        assert m.rd(ctrl, 16) == b"\xff" * 16
        sret, model, heap = paint.expected(ctrl, initial, previous)
        check(m.rd(out - 16, 128) == sret, "return storage")

        blocks = iter((rc, arc, *boxes))
        m.wr(rc, heap_fill * 56)
        for box in boxes:
            m.wr(box, heap_fill * 8)
        m.wr(arc - 16, heap_fill * 152)
        m.wr(m.SP - 1024, paint.byte(0x33) * 1024)
        m.wr(staging + 18, pad1)
        m.wr(staging + 60, temp_word)
        m.wr(staging + 113, pad2)
        if marker is not None:
            m.wr(scratch + shift, pack("<I", marker))
        invoke(
            u,
            (handler, queue, weak),
            rc,
            ["frame", 56, "tls", 120, 8, EVENTS[0], 8, EVENTS[1]],
        )
        assert unpack("<7Q", m.rd(rc, 56)) == (1, 4, 0, rc, queue, weak, arc)
        check_bytes(staging, 120, False, [*range(18), *range(24, 113)])
        check_bytes(staging, 120, True, range(120))
        check_bytes(arc - 16, 152, False, range(16, 136))
        check_bytes(arc - 16, 152, True, [])
        if not previous:
            expect(scratch, 4, (True, read))
        expect(staging + 56, 4, (False, cz), (True, load))
        expect(staging + 60, 4, (False, write), (True, load))
        for off in (56, 60):
            expect(arc + off, 4, (False, copy))
        assert inside(staging + 56, 4)[0][1:3] == (0, 8 if previous else 4)
        assert inside(staging + 112, 1)[0] == (False, 0, 1, cm)
        assert [
            pc
            for r, a, w, pc in accesses
            if pc in {cz, read, write, cm, load, copy}
            and (
                a < staging + 64
                and a + w > staging + 56
                or a < scratch + 4
                and a + w > scratch
                or a == staging + 112
                or a < arc + 64
                and a + w > arc + 56
            )
        ] == ([cz, cm, load, copy] if previous else list(sites))
        check(m.rd(arc - 16, 152) == heap, "Arc storage")
        check(m.rd(staging, 120) == model, "temporary storage")
        a, b = m.rd(out + 36, 4), m.rd(arc + 60, 4)
        seen.add((k1, k2, fill, shift, a, b))
        if marker is None:
            words.append(f"{a.hex()}/{b.hex()}")
    assert len(seen) == (12 if previous else 28)
    assert (
        words[:2]
        == words[2:]
        == (
            ["00000000/00000000"] * 2
            if previous
            else ["a5a5a5a5/96969696", "5a5a5a5a/69696969"]
        )
    )
    return (mode, tag_pc), sites, words[:2], len(KEYS) * 2 * len(cases)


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
    m.hook(shim, lambda *_: None)
    exercise(m, data, outer, cyclic, get, alloc, sub, old_tls=old_tls, role=role)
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
        "2 key pairs x 2 fills x (plain + 4 markers + 2 neighbors)",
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
