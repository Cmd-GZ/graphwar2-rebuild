#!/usr/bin/env python3
"""Follow the remaining 55 F2 event visitors through the Linux replay parser."""

import argparse
from collections import Counter
from dataclasses import dataclass
import gzip
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE

from f2_high_edges import ORIGINAL
from f2_packet import X86, q, rip
from linux_oracle import ROOT, _require as check
from low_fde_sites import F2, table
from player_machine import SI, Machine, player_elf_machines, rustc_196
from replay_expected import (
    DISPATCH,
    DYN,
    INDIRECT,
    LENGTH,
    REF,
    STR,
    TEXT,
    TYPES,
    VISIT,
    WRITE,
    encode,
    expect,
    traces,
)
from replay_reader_oracle import Reader
from replay_result_drop import ERR, NIL, ORIG, player, reject
from v3_task_f1_hrest_2hop import LinuxBinary

OPTIONAL = {
    "ConnectionRemoved": "reason",
    "RankRequest": "rank",
    "RankInfo": "rank",
    "TurnLimitInfo": "turn_limit",
}


def enumerate_slots(list_slots):
    """Use the actual text, not the frozen note, to choose an event tag."""
    image = LinuxBinary(ORIGINAL)
    rows = table(ROOT / "fixtures/v3_task_f2_hrest_rest.tsv", F2)
    prior = {name: (pc, slot) for name, _, _, _, pc, slot, _ in TYPES}
    found = {}
    if list_slots:
        print("type\tpc\tvtable\tslot\tstring\tlength")
    for pc, row in rows.items():
        if row["crate_family"] != "serde_game_derive":
            continue
        check(row["fde_size"] == "21" and image.fde_by_start[pc][1] == 21, hex(pc))
        a, b, c, d = X86.disasm(image.elf.read(pc, 21), pc)
        check((a.mnemonic, a.op_str) == ("mov", "rdi, rsi"), hex(pc))
        check(b.mnemonic == "lea" and b.op_str.startswith("rsi, [rip "), hex(pc))
        check(c.mnemonic == "mov" and c.op_str.startswith("edx, "), hex(pc))
        check(
            d.mnemonic == "jmp"
            and rip(d) == 0x9BA640
            and image.relocs[rip(d)] == WRITE,
            hex(pc),
        )
        ptr, size = rip(b), c.operands[1].imm
        check(image.rodata_va <= ptr < ptr + size <= image.rodata_end, hex(pc))
        text = image.elf.read(ptr, size).decode("ascii")
        check(
            f"'{text}' (rodata {ptr:#x}[{size}] -> jmp {WRITE:#x};"
            in row["evidence_note"],
            text,
        )
        name = text.removeprefix("struct ")
        check(
            name.isidentifier() and text == "struct " + name and name not in found, text
        )
        (slot,) = image.target_to_relocs[pc]
        check(image.inspect_vtable_slots(pc) == [(slot - 24, 24, 0, 1, pc)], name)
        found[name] = pc, slot
        if list_slots:
            print(f"{name}\t{pc:#x}\t{slot - 24:#x}\t{slot:#x}\t{ptr:#x}\t{size}")
    check(len(found) == 60 and prior.items() <= found.items(), "visitor set")
    result = {k.removesuffix("Event"): v for k, v in found.items() if k not in prior}
    check(
        len(result) == 55 and all(k + "Event" in found for k in result),
        "remaining event set",
    )
    return result


@dataclass(frozen=True)
class Case:
    name: str
    value: object
    problem: str = ""
    expected: str = ""
    output: object = None

    def line(self):
        return encode([{self.name: self.value}, 12])


def samples(names):
    layout = [
        json.loads(line)
        for line in (ROOT / "fixtures/event_layout_truth.jsonl")
        .read_text()
        .splitlines()
    ]
    check([r["tag"] for r in layout] == list(range(74)), "layout rows")
    heads = {}
    cases = []
    for row in layout:
        ((name, fields),) = json.loads(row["event"]).items()
        if name not in names:
            continue
        check(name not in heads and row["head"] == NIL + row["tag"], name)
        heads[name] = row["head"]
        prefix = "struct " + name + "Event"
        values = list(fields.values())
        n = len(values)
        expected = f"{prefix} with {n} element" + ("s" if n != 1 else "")
        cases.append(Case(name, False, "type", prefix))
        for i in range(n):
            cases.append(Case(name, values[:i], "short", expected))
        cases.append(Case(name, values + [None], "long"))
        cases.append(Case(name, values, output=fields))
        cases.append(Case(name, dict(fields, extra=True), output=fields))
        for key in fields:
            rest = {k: v for k, v in fields.items() if k != key}
            if OPTIONAL.get(name) != key:
                cases.append(Case(name, rest, "missing", key))
                continue
            check(key == list(fields)[-1], (name, key))
            null = dict(rest, **{key: None})
            for value in (rest, null, values[:-1] + [None]):
                cases.append(Case(name, value, output=null))
    check(heads.keys() == names.keys() and "FunctionPoints" in names, "layout coverage")
    for end in (2.0, 3.0):
        fields = dict(owner_id=519, start_x=0.0, start_y=1.0, end_x=end)
        cases.append(Case("FunctionPoints", list(fields.values()), output=fields))
    check(
        Counter(c.problem for c in cases)
        == {
            "type": 55,
            "short": 87,
            "long": 55,
            "missing": 83,
            "": 124,
        },
        "cohort",
    )
    return cases, heads


def loaded(names, cases):
    m = Reader()
    entered = []
    slots = []
    for pc, slot in names.values():
        check(pc not in m.hook_funcs, hex(pc))
        m.traces.setdefault(pc, []).append(lambda u, p: entered.append(p))
    m.traces.setdefault(DISPATCH, []).append(
        lambda u, p: slots.append(u.reg_read(SI) + 24)
    )
    for case in cases:
        if case.problem != "type":
            continue
        entered.clear()
        slots.clear()
        _, n = m.load("sample", gzip.compress(case.line(), mtime=0))
        pc, slot = names[case.name]
        check(
            n == 0 and entered == [pc] and slots == [slot], (case.name, entered, slots)
        )
    print("load_game: 55 isolated type errors, 55 distinct observed visitor slots")

    # Run the original read and write path over interleaved valid and invalid records.
    lines = b"\n".join(c.line() for c in cases)
    canonical = "".join(
        json.dumps(
            {"event": {c.name: c.output}, "tick": 12},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
        for c in cases
        if not c.problem
    )
    plain, _ = Reader().through("mixed", gzip.compress(lines, mtime=0))
    check(plain == canonical, "unexpected selected records, keys or values")
    print(
        f"load -> record: {len(cases)} lines, {plain.count(chr(10))} kept, {len(plain.encode())} bytes"
    )


def direct(m, names, cases, heads, *, original, negative=False):
    if original:
        parse, _, drop, *_ = ORIG
        targets = [pc for pc, _ in names.values()]
        refs = {"length": LENGTH, "type": INDIRECT}
        adapters, thunk, text, write = list(refs.values()), DISPATCH, TEXT, WRITE
    else:
        parse, _, drop, *_ = player(m)
        targets = []
        for name in names:
            prefix = VISIT.format("gw2_rebuild", "event", name + "Event")
            pc = m.one(prefix + "Visitor>::expecting")
            check(m.one(prefix + "Expected>::fmt") == pc, name)
            targets.append(pc)
        refs = {}
        adapters = m.sites(REF)
        thunk, text, write = (
            m.one(DYN),
            m.one(STR),
            m.one("<core::fmt::Formatter>::write_str"),
        )
    check(len(set(targets)) == 55, "visitor aliases")
    index = {name: i for i, name in enumerate(names)}

    def attach(pc, observe):
        m.uc.hook_add(UC_HOOK_CODE, lambda u, p, *_: observe(u, p), begin=pc, end=pc)

    log = traces(m, attach, targets, thunk, text, write, adapters)
    buf, inp, dest = m.alloc(512), m.alloc(24), m.alloc(80)

    def parse_one(case):
        issue, what = case.problem, case.expected
        data = case.line()
        check(len(data) < 512, "buffer")
        m.wr(buf, data)
        m.wr(inp, q(buf, len(data), 0))
        log.clear()
        m.invoke(parse, dest, inp)
        mode = (
            index[case.name] if issue == "type" else (-1 if issue == "short" else None)
        )
        if issue:
            check(m.rq(dest) == ERR, case)
            kind, ptr, size, line, col = struct.unpack("<5Q", m.rd(m.rq(dest + 8), 40))
            check(kind == (22 if issue == "long" else 0), (case, kind))
            message = None
            if not kind:
                check(0 < size < 128, (case, size))
                message = m.rd(ptr, size)
                check(issue in ("type", "missing", "short"), case)
            record = kind, message, line, col
        else:
            check(m.rq(dest) == heads[case.name] and m.u32(dest + 72) == 12, case)
            record = m.rq(dest), m.u32(dest + 72)
            if case.name == "FunctionPoints":
                owner = m.u32(dest + 32)
                xyz = m.rd(dest + 8, 24)
                out = case.output
                check(
                    owner == out["owner_id"]
                    and xyz
                    == struct.pack("<3d", out["start_x"], out["start_y"], out["end_x"]),
                    case,
                )
                record += (owner, xyz)
        m.invoke(drop, dest)
        check(not m.blocks, "release")
        expect(log, mode, what, targets, text, refs)
        if issue == "type":
            check(
                message == ("invalid type: boolean `false`, expected " + what).encode(),
                case,
            )
        elif issue == "short":
            check(
                message
                == f"invalid length {len(case.value)}, expected {what}".encode(),
                case,
            )
        elif issue == "missing":
            check(message == f"missing field `{what}`".encode(), case)
        return record

    result = [parse_one(case) for case in cases]
    check(
        len(set(refs.values())) == 2 and set(adapters) == set(refs.values()),
        "adapter set",
    )
    print(
        "Parser:",
        len(result),
        "inputs and result drops, 55 type, 87 short, 55 long, 83 missing",
    )
    if negative:
        # Negative controls alter only the emulated guest's local diagnostic table.
        one, two = "NameInfo", "RankInfo"
        check(len(one) == len(two))
        for a, b in ((one, two), (two, one)):
            pc, slot = names[a]
            try:
                m.wr(slot, q(names[b][0]))
                reject(
                    lambda n=a: parse_one(
                        Case(n, False, "type", "struct " + n + "Event")
                    ),
                    "wrong diagnostic",
                )
            finally:
                m.wr(slot, q(pc))
        print("Rejected two same-length substitutions")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--list", action="store_true", help="also print all 60 static F2 slots"
    )
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player96", type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if args.player96:
        check(
            set(player_elf_machines([args.player96]).values()) == {62}
            and rustc_196(args.player96)
        )
    names = enumerate_slots(args.list)
    cases, heads = samples(names)
    loaded(names, cases)
    ref = direct(
        Machine(ORIGINAL, reference=True),
        names,
        cases,
        heads,
        original=True,
        negative=args.negative,
    )
    if args.player96:
        alt = direct(Machine(args.player96), names, cases, heads, original=False)
        check(ref == alt, "player result fields")
        print(
            "Matched 225 error texts and 55 long-sequence codes, all positions and 124 event heads/ticks"
        )
    else:
        print("SKIP no 1.96 v0 player specified")


if __name__ == "__main__":
    main()
