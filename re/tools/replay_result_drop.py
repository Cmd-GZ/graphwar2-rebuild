"""Check the two Result<EventInfo, Error> drops reached by the Linux replay reader."""

import argparse
import gzip
import json
import struct
from collections import Counter
from pathlib import Path

from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_LR, UC_ARM64_REG_PC

from arm64_sym import Elf, find_so, pretty
from f2_packet import ARM, X86, code, fdes, pads, q, rip
from f2_high_edges import ORIGINAL, shape
from f2_state_tables import entries
from v3_task_f1_hrest_2hop import LinuxBinary
from linux_oracle import ROOT, _require as check
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from module_container_oracle import AndroidOracle
from player_machine import AX, DI, SI, DX, SP, IP, Machine, player_elf_machines, rustc_196
from replay_reader_oracle import Reader

INFO = "graphwarrust::graphwar_game_recorder::EventInfo"
EVENT = "graphwarrust::graphwar_event::GraphwarEvent"
RESULT = "core::result::Result<{}, serde_json::error::Error>"
PARSE = f"serde_json::de::from_trait::<serde_json::read::StrRead, {INFO}>"
VISIT = (
    "<&mut serde_json::de::Deserializer<serde_json::read::StrRead> as serde::de::Deserializer>"
    f"::deserialize_struct::<<{INFO} as serde::de::Deserialize>::deserialize::__Visitor>"
)
LOAD = "<graphwarrust::graphwar_replay_reader::GraphwarReplayReader>::load_game"
ORIG = 0x37BC10, 0x396DE0, 0x37CFF0, 0x37D0F0, 0x37D1D0
OUTER, FREE = 0x3E62A0, 0x528070
NIL = 1 << 63
ERR = NIL + 74
# Sequence and map closing operations, their LSDA targets and Result calls.
CLOSING = ((0x3972D3, 0x397981, 0x397989), (0x3973DF, 0x397972, 0x39797A))
FORMULA = b'{"FunctionInfo":{"owner_id":7,"function":"abc","corrected_function":"test"}}'
INPUTS = (
    (b"[" + FORMULA + b",12]", b'{"tick":11,"event":' + FORMULA + b"}"),
    (b'["TickRequest",12]', b'{"tick":11,"event":"TickRequest"}'),
)


def scan():
    b = LinuxBinary(ORIGINAL)
    parse, visitor, result, _, _ = ORIG
    expected = {
        0x3C2530: {0x3C2BC0, 0x3E2830},
        parse: {0x3D7950},
        visitor: {parse},
        result: {visitor},
        OUTER: {0x3D7950},
    }
    check(len(b.text_fdes) == 13426, "unexpected Linux text FDE count")
    calls, refs = b.scan_incoming(set(expected))
    check(b.relocs[0x9BAC98] == 0x3C2530 and calls == expected, ("incoming", calls))
    for pc in [parse, visitor, result, OUTER]:
        check(not refs[pc] and not b.target_to_relocs.get(pc), ("other references", hex(pc)))
    print(len(b.text_fdes), ".text FDEs, positive GOT and four caller sets")


def normalized(m, f, pc):
    """Canonicalize external rel32 references, retaining repeated targets and all local branches."""
    data = bytearray(m.rd(pc, f[pc][1] - pc))
    ids = {}
    for i in code(m, f, pc):
        for op in i.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                off, n, target = i.disp_offset, i.disp_size, rip(i)
            elif op.type == X86_OP_IMM and i.mnemonic in ("call", "jmp") and not pc <= op.imm < f[pc][1]:
                off, n, target = i.imm_offset, i.imm_size, op.imm
            else:
                continue
            j = i.address - pc + off
            check(n == 4 and j + n <= len(data), hex(i.address))
            data[j : j + n] = ids.setdefault(target, len(ids)).to_bytes(n, "little")
    cleanup = (
        [(a - pc, b - pc, t - pc if t else None, act) for a, b, t, act in pads(m, f, pc)] if f[pc][2] else []
    )
    return bytes(data), cleanup


def validate_sites(m, sites):
    f = fdes(m.binary_file)
    parse, visitor, result, error, event = sites
    free = m.one("__rustc::__rust_dealloc")
    check([f[pc][1] - pc for pc in sites] == [352, 3004, 99, 209, 213], "FDE sizes")
    delta = visitor - ORIG[1]

    def direct(pc):
        return [
            (i.address, i.operands[0].imm)
            for i in code(m, f, pc)
            if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM
        ]

    check((parse + 64, visitor) in direct(parse), "from_trait visitor")
    calls = direct(visitor)
    table = pads(m, f, visitor)
    for close, pad, site in CLOSING:
        check((site + delta, result) in calls, "wrong Result destructor")
        check([dst for a, b, dst, k in table if a <= close + delta < b and not k] == [pad + delta], "landing pad")
        check(
            [dst for a, b, dst, k in table if a <= site + delta < b and k] == [0x397996 + delta], "second unwind"
        )
    _, targets = shape(m, f, result)
    check(targets[:3] == [error, free, event], "Result arms")
    resume = targets[3]
    check(shape(m, f, error)[1] == [free, resume] and shape(m, f, event)[1] == [free], "drop callees")
    if sites == ORIG:
        check(m.rq(0x9BA5A0) == FREE and resume == 0x94B340)
        check(
            [(at, to) for at, to in direct(0x3D7950) if to in (parse, OUTER)]
            == [(0x3D8229, parse), (0x3D823B, OUTER)]
        )
        check(shape(m, f, OUTER)[1] == [FREE, 0x3E6830, 0x3E6430, resume], "load_game drop")
    (jump,) = [rip(i) for i in code(m, f, event) if i.mnemonic == "lea" and "rip" in i.op_str]
    branch = tuple(jump + d - event for d in struct.unpack("<69i", m.rd(jump, 69 * 4)))
    check(set(branch) == {59, 93, 137, 144, 193, 211})
    return [normalized(m, f, p) for p in sites], branch, resume


def fixtures():
    rows = [json.loads(r) for r in (ROOT / "fixtures/event_layout_truth.jsonl").read_text().splitlines()]
    check([r["tag"] for r in rows] == list(range(74)))
    for row in rows:
        event = row["event"].encode()
        yield b"[" + event + b",12]", row["head"], 12
        yield b'{"tick":11,"event":' + event + b"}", row["head"], 11


def reader():
    """Only the outer drop is expected on malformed lines without unwinding."""
    r = Reader()
    log = []

    def log_site(u, pc):
        log.append((pc, r.rq(u.reg_read(DI)) if pc in (ORIG[2], OUTER) else None))

    for p in [*ORIG[:3], OUTER]:
        check(p not in r.hook_funcs)
        r.traces.setdefault(p, []).append(log_site)
    rows = [s for s, _, _ in fixtures()] + [*INPUTS[1], b"{}", INPUTS[0][0] + b"x"]
    data = gzip.compress(b"\n".join(rows), mtime=0)
    dest, n = r.load("synthetic", data)
    check(
        n == 148 and Counter(log) == {(ORIG[0], None): 152, (ORIG[1], None): 152, (OUTER, ERR): 4}, Counter(log)
    )
    buffer = r.rq(dest + 8)
    for k, (_, head, tick) in enumerate(fixtures()):
        check(r.rq(buffer + 80 * k) == head and r.rq(buffer + 80 * k + 72) & 0xFFFFFFFF == tick, ("reader", k))
    print("load_game: 152 parses, 148 stored, four rejected by outer cleanup, zero inner")


def run_linux(m, sites, resume):
    parse, visitor, result, error, event = sites
    s, r = m.alloc(24), m.alloc(80)
    free = m.one("__rustc::__rust_dealloc")
    discard = m.hooks[free]
    out, releases = [], []

    def release(u):
        releases.append((u.reg_read(SI), u.reg_read(DX)))
        return discard(u)

    m.hooks[free] = release

    def prepare(body):
        buf = m.alloc(len(body))
        m.wr(buf, body)
        m.wr(s, q(buf, len(body), 0))
        m.wr(r, b"\xa5" * 80)
        releases.clear()

    for body, head, tick in fixtures():
        prepare(body)
        m.invoke(parse, r, s)
        check(m.rq(r) == head and m.rq(r + 72) & 0xFFFFFFFF == tick, "result payload")
        check(not releases, "unexpected parse release")
        m.invoke(result, r)
        check(not m.blocks, "unreleased payload")
        out.append(tuple(releases))

    # Take only the LSDA landing edge in place of the parser's ordinary call.
    # The reader itself does not unwind for bad JSON.
    for bad, forms in enumerate(INPUTS):
        for body, (close, pad, site) in zip(forms, CLOSING, strict=True):
            expected = ERR if bad else NIL + 35
            delta = visitor - ORIG[1]
            trace = []
            token = 0x15700

            def steer(u, pc, *_):
                sp = u.reg_read(SP)
                if pc == close + delta:
                    check(m.rq(sp + 16) == expected, "visitor stack payload")
                    trace.append("pad")
                    releases.clear()
                    u.reg_write(AX, token)
                    u.reg_write(IP, pad + delta)
                elif pc == result:
                    check(m.rq(sp) == site + delta + 5 and u.reg_read(DI) == sp + 24, "result argument")
                    trace.append("result")
                elif pc in (event, error):
                    trace.append("event" if pc == event else "error")

            prepare(body)
            hooks = [
                m.uc.hook_add(UC_HOOK_CODE, steer, begin=a, end=a) for a in [close + delta, result, event, error]
            ]
            try:
                sp = m.STACK_BASE + m.STACK_SIZE - 0x2008
                for reg, val in ((DI, r), (SI, s), (SP, sp)):
                    m.uc.reg_write(reg, val)
                m.uc.ctl_flush_tb()
                m.uc.emu_start(parse, resume, count=100_000)
                check(
                    m.uc.reg_read(IP) == resume and m.uc.reg_read(DI) == token,
                    ("unwind token", hex(m.uc.reg_read(IP)), hex(m.uc.reg_read(DI)), trace, releases),
                )
                check(trace == ["pad", "result", "error" if bad else "event"], trace)
                check(releases == ([(52, 1), (40, 8)] if bad else [(3, 1), (4, 1)]), releases)
                check(not m.blocks, "unexpected live allocations")
            finally:
                for h in hooks:
                    m.uc.hook_del(h)
            out.append(tuple(releases))
    print("Linux: 148 direct parsed values and four guest-only LSDA transfers")
    return out


def direct_refs(cs, p, buf, target):
    return [
        pc for pc, _, op, arg in cs.disasm_lite(buf, p) if op in ("bl", "call") and arg.lstrip("#") == hex(target)
    ]


def synthetic(m, tag, free, targets, *, arm):
    """The release vectors alone cannot discriminate EventInfo from GraphwarEvent."""
    u = m.uc
    trace = []

    def record(cpu):
        args = (UC_ARM64_REG_X0 + i for i in range(3)) if arm else (DI, SI, DX)
        trace.append(tuple(cpu.reg_read(r) for r in args))

    def release(cpu, *_):
        record(cpu)
        if arm:
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_LR))
        else:
            sp = cpu.reg_read(SP)
            cpu.reg_write(IP, m.rq(sp))
            cpu.reg_write(SP, sp + 8)

    linux = isinstance(m, Machine)
    if linux:
        old = m.hooks[free]
        m.hooks[free] = record
    else:
        handle = u.hook_add(UC_HOOK_CODE, release, begin=free, end=free)
    value, x, y, box = [m.alloc(n) for n in (80, 11, 15, 40)]
    cases = []
    for t in range(74):
        raw = q(7 if t == 62 else NIL + t, x if t == 62 else 11, x, 2, 15, y, 4, 0, 0, 810)
        expected = [(x, 7, 1)] if t == 62 else []
        if t in (3, 4, 6, 22, 29, 34, 35, *range(50, 56), 59, 60, 65, 70, 71):
            expected.append((x, 11, 1))
        if t in (4, 35, 65):
            expected.append((y, 15, 1))
        cases.append((raw, None, expected))
    for kind in (0, 1, 22):
        cases.append(
            (
                q(tag, box) + bytes(64),
                q(kind, x if not kind else 3, 11, 1, 1),
                ([(x, 11, 1)] if kind == 0 else []) + [(box, 40, 8)],
            )
        )
    try:
        for pc in targets:
            for idx, (raw, payload, expected) in enumerate(cases):
                m.wr(value, raw)
                if payload:
                    m.wr(box, payload)
                trace.clear()
                m.invoke(pc, value)
                check(trace == expected, ("release", hex(pc), idx, trace, expected))
    finally:
        if linux:
            m.hooks[free] = old
        else:
            u.hook_del(handle)
    print("Synthetic projections:", len(targets), "drops x", len(cases), "cases, error tag", hex(tag))


def matches(actual, typ):
    check(actual == typ, ("wrong monomorphization", actual, typ))


def android():
    m = AndroidOracle()
    elf = Elf(find_so())
    check(elf.data == m.data, "symbol source")
    syms = {p: (pretty(s).split("::h")[0].replace("..", "::"), n) for s, p, n in elf.symbols() if n}

    def edges(start, target, refs):
        check(direct_refs(ARM, start, m.rd(start, syms[start][1]), target) == refs, (hex(start), hex(target)))

    def name(p, t):
        matches(syms[p][0], "core::ptr::drop_in_place<" + t.replace(", ", ",") + ">")

    check(
        "GraphwarReplayReader::load_game" in syms[0x3DA370][0]
        and syms[0x349958][0] == "serde_json::de::from_trait"
        and syms[0x34F688][0].endswith("::deserialize_struct")
    )
    edges(0x3DA370, 0x349958, [0x3DA714])
    edges(0x3DA370, 0x3EA8C0, [0x3DA684])
    edges(0x349958, 0x34F688, [0x349998])
    edges(0x34F688, 0x34AEA0, [0x3500B8, 0x3500C8])
    edges(0x34AEA0, 0x34AF9C, [0x34AEC8])
    edges(0x4691A4, 0x46D874, [0x46931C, 0x46938C])
    name(0x34AEA0, RESULT.format(INFO))
    name(0x3EA8C0, RESULT.format(INFO))
    name(0x46D874, RESULT.format(EVENT))
    name(0x34AF9C, "serde_json::error::ErrorCode")
    name(0x34B080, EVENT)
    check(syms[0x4D93F4][0].endswith("__rust_dealloc"))
    print("Android visitor", hex(0x34F688), "inner/outer", hex(0x34AEA0), hex(0x3EA8C0))
    synthetic(m, ERR, 0x4D93F4, (0x34AEA0, 0x3EA8C0, 0x46D874), arm=True)


def mac():
    for arch, part in slices().items():
        img = Mach(arch, part, extra_crates=(b"",))
        machine = MachMachine(img, lse=True)
        cs = ARM if machine.arm else X86

        def refs(start, target):
            return direct_refs(cs, start, img.span(start), target)

        visitor, parse, load = map(img.one, (VISIT, PARSE, LOAD))
        check(len(refs(load, parse)) == len(refs(parse, visitor)) == 1)
        glue = "core::ptr::drop_glue::<" + RESULT + ">"
        (inner,) = [pc for pc in img.names[glue.format(INFO)] if len(refs(visitor, pc)) == 2]
        (outer,) = [pc for pc in img.names[glue.format(INFO)] if len(refs(load, pc)) == 1]
        plain = img.one(glue.format(EVENT))
        check(inner != outer and not refs(visitor, plain) and not refs(load, plain))
        check(len(refs(img.one("<" + EVENT + ">::deserialize"), plain)) == 1)
        print("macOS", arch, "visitor", hex(visitor), "inner/outer", hex(inner), hex(outer))
        synthetic(
            machine, (1 << 64) - 1, img.one("__rustc::__rust_dealloc"), (inner, outer, plain), arm=machine.arm
        )


def player(m):
    def own(s):
        return s.replace("graphwarrust::", "gw2_rebuild::")

    def glue(s):
        return "core::ptr::drop_in_place::<" + own(s) + ">"

    d = m.one(glue(RESULT.format(INFO)))
    err, _, event, _ = shape(m, fdes(m.binary_file), d)[1]
    check(err in m.sites(glue("serde_json::error::ErrorCode")))
    check(event in m.sites(glue(EVENT)))
    return m.one(own(PARSE)), m.one(own(VISIT)), d, err, event


def projection(starts):
    """Do not promote the two off-denominator cleanups to project functions."""
    parse, visitor, inner, error, _ = ORIG
    main = set(starts)
    check(len(starts) == len(main) == 13263, "Linux denominator")
    check({parse, visitor, error} <= main and main.isdisjoint({inner, OUTER}), "reader coverage")
    return {
        parse: (
            "na:other", "serde-json", PARSE,
            "观测 0x3d8229 从 load_game 调入，+64 调 EventInfo 访问器。对照 macOS 具名实例推断 Linux 类型。",
        ),
        visitor: (
            "na:other", "derive:serde", VISIT,
            "观测 0x397989 与 0x39797a 从序列和映射的异常清理块调用 0x37cff0。"
            "Linux 实例名由 Android 与 macOS 的调用链推断。",
        ),
        error: (
            "na:other", "drop-glue", "core::ptr::drop_in_place::<serde_json::error::ErrorCode>",
            "观测 0x37cff0 的 Err 分支调用。错误消息释放后，外层再释放 40 B 对象。依具名实例推断为 ErrorCode。",
        ),
    }


def history():
    """The v2 C4 and v3 F2 populations stay frozen."""
    h = entries("v2_task_h_missing_fdes.tsv", "fde_start")
    f2 = entries("v3_task_f2_hrest_rest.tsv", "fde_start")
    c4 = entries("v2_task_c48_offdenom.tsv", "addr")
    inner = ORIG[2]
    check(
        {inner, OUTER} & h.keys() == {inner}
        and {inner, OUTER} & f2.keys() == {inner}
        and {inner, OUTER} & c4.keys() == {OUTER},
        "historical FDE groups",
    )
    for old in (h, f2):
        row = old[inner]
        check(
            int(row["fde_end"], 16) == inner + 99 and row["fde_size"] == "99"
            and row["verdict"] == "preclass",
            "historical inner cleanup",
        )
    check(f2[inner]["risk_tier"] == "high", "historical inner tier")
    row = c4[OUTER]
    check(
        row["subtask"] == "C4" and int(row["fde_end"], 16) == OUTER + 140
        and row["concrete_symbol"] == "core::ptr::drop_in_place<" + RESULT.format(INFO) + ">",
        "historical outer cleanup",
    )


def reference():
    history()
    scan()
    m = Machine(ORIGINAL, reference=True)
    bodies, jump, resume = validate_sites(m, ORIG)
    parsed = run_linux(m, ORIG, resume)
    synthetic(m, ERR, FREE, (ORIG[2], OUTER), arm=False)
    android()
    mac()
    return m, bodies, jump, parsed


def validate(starts):
    """Regenerate the three labels independently of the live classification."""
    rows = projection(starts)
    reference()
    return rows


def reject(operation, reason):
    try:
        operation()
    except AssertionError as ex:
        check(reason in str(ex), ("unrelated rejection", str(ex)))
        return
    raise AssertionError(("negative accepted", reason))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player96", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if args.player96:
        player_elf_machines([args.player96])
        check(rustc_196(args.player96), "need Rust 1.96.0")
    from addr_probe import ghidra_starts

    starts = set(ghidra_starts() or [])
    projection(starts)
    reader()
    m, bodies, jump, parsed = reference()
    if args.negative:
        for rogue in (ORIG[2], OUTER):
            reject(lambda: projection(starts - {ORIG[1]} | {rogue}), "reader coverage")
        print("Rejected: replacing the visitor with either off-denominator cleanup")
        reject(lambda: validate_sites(m, (*ORIG[:2], OUTER, *ORIG[3:])), "FDE sizes")
        reject(lambda: synthetic(m, (1 << 64) - 1, FREE, (ORIG[2],), arm=False), "release")
        off = CLOSING[0][2] + 1
        saved = m.rd(off, 4)
        try:
            m.wr(off, struct.pack("<i", OUTER - off - 4))
            reject(lambda: validate_sites(m, ORIG), "wrong Result destructor")
        finally:
            m.wr(off, saved)
        print("Rejected: wrong FDE, foreign Err marker, redirected cleanup call")
    if not args.player96:
        print("SKIP no independent 1.96 v0 player")
        return
    m = Machine(args.player96)
    pcs = player(m)
    compiled, table, unwind = validate_sites(m, pcs)
    check(bodies == compiled and table == jump, "normalized code, landing pads or jump table")
    check(run_linux(m, pcs, unwind) == parsed, "parser release argument projection")
    print(
        "Linux 1.96 named comparison",
        *[hex(i) for i in pcs],
        "lengths",
        *[len(raw) for raw, _ in bodies],
        "69 table slots",
    )
    plain = m.one(
        "core::ptr::drop_in_place::<" + RESULT.format(EVENT.replace("graphwarrust", "gw2_rebuild")) + ">"
    )
    if args.negative:
        reject(lambda: validate_sites(m, (*pcs[:2], plain, *pcs[3:])), "FDE sizes")
        print("Rejected: GraphwarEvent instead of EventInfo")
    synthetic(m, ERR, m.one("__rustc::__rust_dealloc"), (pcs[2], plain), arm=False)


if __name__ == "__main__":
    main()
