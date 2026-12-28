"""Separate five replay visitor diagnostics from length and missing-field errors."""

import argparse
import gzip
import hashlib
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from arm64_sym import Elf, find_so, pretty
from f2_high_edges import ORIGINAL
from f2_packet import ARM, X86, q, rip
from linux_oracle import ROOT, _require as check
from low_fde_sites import F2, table
from macos_symbols import Mach, slices
from module_container_oracle import ANDROID
from player_machine import DI, DX, SI, SP, Machine, player_elf_machines, rustc_196
from replay_reader_oracle import Reader
from replay_result_drop import ORIG, ERR, NIL, player, reject
from v3_task_f1_hrest_2hop import LinuxBinary

# Type, module suffix, expected sequence length, first required key, Linux visitor, vtable slot, Android visitor.
TYPES = (
    ("EventInfo", "game_recorder", 2, "event", 0x3E5DB0, 0x950E38, 0x3EA37C),
    ("GraphwarColor", "color_manager", 3, "r", 0x47A910, 0x950C38, 0x4B0A14),
    ("GameInfo", "game_info", 9, "room_name", 0x506AE0, 0x9509D8, 0x46B908),
    ("FunctionFireEvent", "event", 1, "soldier_id", 0x506B20, 0x950BB8, 0x46B930),
    ("FunctionInfoEvent", "event", 3, "owner_id", 0x506B40, 0x950D58, 0x46B944),
)
INDIRECT, LENGTH, DISPATCH, TEXT, WRITE = 0x74E8F0, 0x4FFDB0, 0x74FAC0, 0x74F660, 0x9245A0
DYN = "<dyn serde::de::Expected as core::fmt::Display>::fmt"
REF = DYN.replace("<dyn", "<&dyn")
STR = "<&str as serde::de::Expected>::fmt"
VISIT = "<<{}::graphwar_{}::{} as serde::de::Deserialize>::deserialize::__Visitor as serde::de::"


def projection(starts):
    frozen = table(ROOT / "fixtures/v3_task_f2_hrest_rest.tsv", F2)
    selected = {p: r for p, r in frozen.items() if r["crate_family"] == "serde_game_derive"}
    check(len(starts) == len(set(starts)) == 13263 and not set(starts).intersection(selected), "denominator")
    check(
        len(selected) == 60
        and all(r["verdict"] == "resolved" and r["fde_size"] == "21" for r in selected.values()),
        "historical visitor rows",
    )
    for name, _, _, _, pc, *_ in TYPES:
        check(f"'struct {name}'" in selected[pc]["evidence_note"], "historical type name")
    check({INDIRECT, DISPATCH, LENGTH, WRITE} <= set(starts) and not set(starts).intersection(SLOT), "formatter coverage")
    return {
        INDIRECT: (
            "na:other",
            "third-party",
            REF,
            "观测 0x74c55c、0x74c5bc 用本入口读出双字指针，分别对应类型与值错误。长度错误另走 0x4ffdb0。对照两份 macOS 具名调用者推断。",
        ),
        DISPATCH: (
            "na:other",
            "third-party",
            DYN,
            "观测 0x74e8f0 和 0x4ffdb0 经 GOT 0x9bc3c0 尾跳，在此读虚表 +24。目标由期望值决定，不唯一标识错误种类。对照 macOS 推断。",
        ),
    }


CALLER = "<serde_json::error::Error as serde::de::Error>::invalid_"
TYPE, VALUE, SHORT = 0x74C520, 0x74C580, 0x3E72B0
STRUCT, NUMBER = TYPES[0][4], 0x4FFD40
SLOT = {STRUCT: 0x950E38, TEXT: 0x950168, NUMBER: 0x950118}
XREF = ((TYPE, 0x74C55C, INDIRECT, b"invalid type: "), (VALUE, 0x74C5BC, INDIRECT, b"invalid value: "),
        (SHORT, 0x3E72E0, LENGTH, b"invalid length "))


def mac_edges(m):
    """Assign adapters by references in named function bodies, never by address order."""
    arm = m.arch == "arm64"
    adapters = m.names[REF]
    thunk = m.one(DYN)
    check(len(adapters) == 2, "two reference adapters")
    found = []
    for suffix in ("type", "value", "length"):
        start = m.one(CALLER + suffix)
        ins = list((ARM if arm else X86).disasm(m.span(start), start))
        refs = []
        for a, b in zip(ins, ins[1:]):
            if not arm and a.mnemonic == "lea" and "rip" in a.op_str:
                target = rip(a)
            elif (arm and a.mnemonic == "adrp" and a.op_str.startswith("x9, ")
                  and b.mnemonic == "add" and b.op_str.startswith("x9, x9, ")):
                check(not b.operands[2].shift.value, "unshifted immediate")
                target = a.operands[1].imm + b.operands[2].imm
            else:
                continue
            if target in adapters:
                refs.append((a.address, target))
        ((at, target),) = refs
        found.append(target)
        print(m.arch, suffix, f"{start:#x}@{at:#x} -> {target:#x} -> {thunk:#x}")
    check(found[0] == found[1] and found[0] != found[2], "unexpected adapter partition")
    for pc in adapters:
        tail = "b" if arm else "jmp"
        jumps = [i for i in (ARM if arm else X86).disasm(m.span(pc), pc) if i.mnemonic == tail]
        check(len(jumps) == 1 and jumps[0].operands[0].imm == thunk, "mac dispatch edge")
    body = [i.mnemonic + " " + i.op_str for i in (ARM if arm else X86).disasm(m.span(thunk), thunk)
            if i.mnemonic not in ("push", "pop", "int3", "nop") and i.op_str != "rbp, rsp"]
    check(body == (["ldr x3, [x1, #0x18]", "mov x1, x2", "br x3"] if arm else
                   ["mov rax, qword ptr [rsi + 0x18]", "mov rsi, rdx", "jmp rax"]), body)


def linux_edges(b):
    check(not b.target_to_relocs.get(INDIRECT) and not b.target_to_relocs.get(LENGTH))
    calls, refs = b.scan_incoming({0x3C2530, INDIRECT, LENGTH, DISPATCH})
    check(calls == {0x3C2530: {0x3C2BC0, 0x3E2830}, DISPATCH: {INDIRECT, LENGTH}, INDIRECT: set(), LENGTH: set()})
    check(refs == {0x3C2530: set(), DISPATCH: set(), INDIRECT: {TYPE, VALUE}, LENGTH: {SHORT}})
    for parent, pc, target, prefix in XREF:
        code = list(X86.disasm(b.elf.read(parent, b.fde_by_start[parent][1]), parent))
        (k,) = [k for k, i in enumerate(code) if i.address == pc]
        check(code[k].mnemonic == "lea" and rip(code[k]) == target)
        check(code[k+2].mnemonic == "lea" and code[k+2].op_str.startswith("rdi, [rip"))
        msg = rip(code[k+2])
        fmt = bytes([len(prefix)]) + prefix + b"\xc0\x0b, expected \xc0\0"
        check(b.elf.read(msg, len(fmt)) == fmt)
        print("Linux", prefix.decode().rstrip(), f"{parent:#x}@{pc:#x} -> {target:#x}, format {msg:#x}")


# The same visitor type occurs on both type and value errors. A string
# expectation occurs on both a short sequence and an invalid variant.
SAMPLES = (
    (b"false", TYPE, INDIRECT, STRUCT, b"invalid type: boolean `false`, expected struct EventInfo", 5),
    (b"[]", SHORT, LENGTH, TEXT, b"invalid length 0, expected struct EventInfo with 2 elements", 2),
    (b"{}", 0, 0, 0, b"missing field `event`", 2),
    (b'{"tick":-1}', VALUE, INDIRECT, NUMBER, b"invalid value: integer `-1`, expected u32", 10),
    (b'{"tick":4294967296}', VALUE, INDIRECT, NUMBER, b"invalid value: integer `4294967296`, expected u32", 18),
    (b'{"tick":false}', TYPE, INDIRECT, NUMBER, b"invalid type: boolean `false`, expected u32", 13),
    (b'["TickRequest",-1]', TYPE, INDIRECT, TEXT, b"invalid type: unit variant, expected newtype variant", 15),
)


def other_errors(samples=SAMPLES):
    m = Machine(ORIGINAL, reference=True)
    events = []
    data = table = formatter = None

    def observe(u, pc, *_):
        nonlocal data, table, formatter
        di, si, dx = (u.reg_read(reg) for reg in (DI, SI, DX))
        if pc in (INDIRECT, LENGTH):
            data, table = m.rq(di), m.rq(di + 8)
            formatter = si
        elif pc == DISPATCH:
            check((di, si, dx) == (data, table, formatter))
        elif pc in SLOT:
            check((di, si) == (data, formatter) and SLOT[pc] == table + 24 and m.rq(table + 24) == pc)
        if pc in (INDIRECT, LENGTH, DISPATCH, *SLOT):
            check(m.rq(u.reg_read(SP)) == 0x924F0A)
        events.append(pc)

    for pc in (TYPE, VALUE, SHORT, INDIRECT, LENGTH, DISPATCH, *SLOT):
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    buf, inp, dest = m.alloc(128), m.alloc(24), m.alloc(80)
    for raw, branch, adapter, visitor, text, column in samples:
        events.clear()
        m.wr(buf, raw)
        m.wr(inp, q(buf, len(raw), 0))
        m.invoke(ORIG[0], dest, inp)
        check(m.rq(dest) == ERR)
        kind, ptr, n, y, x = struct.unpack("<5Q", m.rd(m.rq(dest + 8), 40))
        check((kind, n, y, x) == (0, len(text), 1, column) and m.rd(ptr, n) == text)
        m.invoke(ORIG[2], dest)
        check(not m.blocks)
        expected = [branch, adapter, DISPATCH, visitor] if branch else []
        check(events == expected, (raw, events, expected))
        print("Linux", raw, *(hex(pc) for pc in events), (y, x), text)


def negative_edges():
    for arch, blob in slices().items():
        m = Mach(arch, blob, extra_crates=(b"",))
        first, second = CALLER + "value", CALLER + "length"
        m.names[first], m.names[second] = m.names[second], m.names[first]
        reject(lambda: mac_edges(m), "unexpected adapter partition")
    for i, slot, replacement in ((3, 1, TYPE), (6, 2, LENGTH)):
        wrong = list(SAMPLES[i])
        wrong[slot] = replacement
        reject(lambda: other_errors([tuple(wrong)]), str(wrong[0]))
    print("Rejected two named caller swaps and two wrong adapter paths")


def visitors(one, crate):
    result = []
    for name, module, *_ in TYPES:
        prefix = VISIT.format(crate, module, name)
        pc = one(prefix + "Visitor>::expecting")
        check(pc == one(prefix + "Expected>::fmt"), "visitor aliases")
        result.append(pc)
    return result


def evidence():
    b = LinuxBinary(ORIGINAL)
    linux_edges(b)
    check(b.relocs[0x9BAC98] == 0x3C2530 and b.relocs[0x9BC3C0] == DISPATCH and b.relocs[0x9BA640] == WRITE)
    check(b.elf.read(INDIRECT, 15) == b.elf.read(LENGTH, 15), "formatter prefixes")
    for pc in (INDIRECT, LENGTH):
        check(b.fde_by_start[pc][1] == 19)
        (tail,) = X86.disasm(b.elf.read(pc + 13, 6), pc + 13)
        check(tail.mnemonic == "jmp" and rip(tail) == 0x9BC3C0)
    check(b.fde_by_start[DISPATCH][1] == 9)
    check(
        [(op, arg) for _, _, op, arg in X86.disasm_lite(b.elf.read(DISPATCH, 9), DISPATCH)]
        == [("mov", "rax, qword ptr [rsi + 0x18]"), ("mov", "rsi, rdx"), ("jmp", "rax")]
    )
    for _, _, _, _, pc, slot, _ in TYPES:
        check(b.fde_by_start[pc][1] == 21 and b.target_to_relocs[pc] == [slot])
        check(b.inspect_vtable_slots(pc) == [(slot - 24, 24, 0, 1, pc)])
    elf = Elf(find_so())
    check(hashlib.sha256(elf.data).hexdigest() == ANDROID)
    syms = {(pc, pretty(s).split("::h")[0].replace("..", "::")) for s, pc, n in elf.symbols() if n == 20}
    for name, module, *_, pc in TYPES:
        path = f"graphwarrust::graphwar_{module}::{name}"
        signature = f"_<graphwarrust::graphwar_{module}::_::<impl serde::de::Deserialize for {path}>"
        check(
            (pc, signature + "::deserialize::__Visitor as serde::de::Visitor>::expecting") in syms,
            ("Android", name),
        )
    for arch, blob in slices().items():
        m = Mach(arch, blob, extra_crates=(b"",))
        mac_edges(m)
        print(
            arch,
            "visitors",
            *(hex(pc) for pc in visitors(m.one, "graphwarrust")),
            "references",
            *(hex(pc) for pc in sorted(m.names[REF])),
            "dispatch",
            hex(m.one(DYN)),
            "length text",
            hex(m.one(STR)),
        )


def wrap(i, value):
    if i == 0:
        return value
    if i == 1:
        event = {"ColorInfo": {"entity_id": 2, "color": value}}
    elif i == 2:
        event = {"GameInfo": {"game_info": value}}
    else:
        event = {("FunctionFire" if i == 3 else "FunctionInfo"): value}
    return [event, 12]


def cases():
    """A nonnegative mode selects a visitor. -1 selects length text, and None uses neither."""
    for i, (name, _, n, key, *_) in enumerate(TYPES):
        typ = "struct " + name
        yield wrap(i, False), i, "invalid type: boolean `false`, expected " + typ, typ
        expected = f"{typ} with {n} element" + ("s" if n > 1 else "")
        yield wrap(i, []), -1, "invalid length 0, expected " + expected, expected
        yield wrap(i, {}), None, "missing field `" + key + "`", ""
    expected = "struct FunctionInfoEvent with 3 elements"
    yield wrap(4, [2, "ok"]), -1, "invalid length 2, expected " + expected, expected
    for value in (
        [2, "ok", None],
        {"owner_id": 2, "function": "ok"},
        {"owner_id": 2, "function": "ok", "corrected_function": None},
    ):
        yield wrap(4, value), None, "", ""


def encode(obj):
    return json.dumps(obj, separators=(",", ":")).encode()


def traces(m, attach, targets, thunk, text, write, adapters):
    log = []
    data = vtable = formatter = None

    def observe(u, pc):
        nonlocal data, vtable, formatter
        if thunk == DISPATCH:
            check(m.rq(u.reg_read(SP)) == 0x924F0A, "wrong return address")
        if pc in adapters:
            data, vtable = struct.unpack("<2Q", m.rd(u.reg_read(DI), 16))
            formatter = u.reg_read(SI)
            log.append(("via", pc))
        elif pc == thunk:
            check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (data, vtable, formatter))
            log.append(("table", m.rq(vtable + 24)))
        elif pc in targets or pc == text:
            check((u.reg_read(DI), u.reg_read(SI)) == (data, formatter))
            log.append(("call", pc))
        else:
            check(pc == write and u.reg_read(DI) == formatter and u.reg_read(DX) < 256)
            log.append(("str", m.rd(u.reg_read(SI), u.reg_read(DX)).decode()))

    for pc in [*targets, text, thunk, write, *adapters]:
        attach(pc, observe)
    return log


def expect(log, mode, expected, targets, text, refs):
    if mode is None:
        check(not log, ("unexpected formatter", log))
        return
    key = "length" if mode < 0 else "type"
    pc = text if mode < 0 else targets[mode]
    check(len(log) == 4 and log[0][0] == "via", ("missing adapter", log))
    check(refs.setdefault(key, log[0][1]) == log[0][1], "wrong adapter")
    check(log[1:] == [("table", pc), ("call", pc), ("str", expected)], ("wrong diagnostic", log))


def reader():
    m = Reader()
    targets = [r[4] for r in TYPES]
    refs = {"length": LENGTH, "type": INDIRECT}

    def attach(pc, callback):
        check(pc not in m.hook_funcs)
        m.traces.setdefault(pc, []).append(callback)

    log = traces(m, attach, targets, DISPATCH, TEXT, WRITE, refs.values())
    for obj, mode, error, msg in cases():
        log.clear()
        dest, n = m.load("synthetic", gzip.compress(encode(obj), mtime=0))
        check(n == int(not error), ("load_game", obj))
        expect(log, mode, msg, targets, TEXT, refs)
        if not error:
            verify_value(m, m.rq(dest + 8))
    print("load_game: 19 single-line gzip inputs, 16 discarded and 3 retained")


def verify_value(m, dest):
    check(m.rq(dest) == NIL + 35 and m.rq(dest + 32) == NIL and m.rq(dest + 72) & 0xFFFFFFFF == 12)
    check(m.rq(dest + 24) == 2 and m.rd(m.rq(dest + 16), 2) == b"ok")
    check(m.rq(dest + 56) & 0xFFFFFFFF == 2, "owner_id")


def direct(m, original, *, negative=False):
    if original:
        parse, _, drop, *_ = ORIG
        targets = [r[4] for r in TYPES]
        thunk, text, write = DISPATCH, TEXT, WRITE
        adapters = [INDIRECT, LENGTH]
        refs = {"length": LENGTH, "type": INDIRECT}
    else:
        parse, _, drop, *_ = player(m)
        targets = visitors(m.one, "gw2_rebuild")
        thunk, text, write = m.one(DYN), m.one(STR), m.one("<core::fmt::Formatter>::write_str")
        adapters = m.sites(REF)
        refs = {}

    def attach(pc, observe):
        m.uc.hook_add(UC_HOOK_CODE, lambda u, p, *_: observe(u, p), begin=pc, end=pc)

    log = traces(m, attach, targets, thunk, text, write, adapters)
    buf, inp, dest = m.alloc(256), m.alloc(24), m.alloc(80)

    def run(obj, mode, error, msg):
        data = encode(obj)
        m.wr(buf, data)
        m.wr(inp, q(buf, len(data), 0))
        log.clear()
        m.invoke(parse, dest, inp)
        if error:
            check(m.rq(dest) == ERR)
            kind, p, n, row, column = struct.unpack("<5Q", m.rd(m.rq(dest + 8), 40))
            check(not kind and n == len(error))
            result = m.rd(p, n), row, column
        else:
            verify_value(m, dest)
            result = None
        m.invoke(drop, dest)
        check(not m.blocks, "release")
        expect(log, mode, msg, targets, text, refs)
        if error:
            check(result[0] == error.encode(), "wrong text")
        return result

    observed = [run(*case) for case in cases()]
    check(len(observed) == 19 and observed.count(None) == 3, "input cohort")
    check(len(set(refs.values())) == 2 and set(refs.values()) == set(adapters), "adapter aliases")
    print("Direct parser: 16 errors and 3 successes", {k: hex(v) for k, v in refs.items()})
    if negative:
        # Exchange two slots in the emulated guest only, preserving spelling length.
        a, b = TYPES[3][5], TYPES[4][5]
        m.wr(a, q(targets[4]))
        m.wr(b, q(targets[3]))
        try:
            for i in (3, 4):
                reject(lambda index=i: run(*list(cases())[index * 3]), "wrong diagnostic")
        finally:
            m.wr(a, q(targets[3]))
            m.wr(b, q(targets[4]))
        print("Rejected two swapped equal-length visitor slots")
    return observed


def validate(starts):
    result = projection(starts)
    evidence()
    other_errors()
    direct(Machine(ORIGINAL, reference=True), True)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player96", type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if args.player96:
        check(set(player_elf_machines([args.player96]).values()) == {62} and rustc_196(args.player96))
    from addr_probe import ghidra_starts

    projection(ghidra_starts() or [])
    evidence()
    other_errors()
    if args.negative:
        negative_edges()
    reader()
    expected = direct(Machine(ORIGINAL, reference=True), True, negative=args.negative)
    if args.player96:
        check(direct(Machine(args.player96), False) == expected, "error text, line or column")
        print("Matched 16 complete error texts and positions, 3 optional fields and both adapter paths")
    else:
        print("SKIP no 1.96 v0 player specified")


if __name__ == "__main__":
    main()
