#!/usr/bin/env python3
"""Check x64 GNU Windows turn rotations in the pinned DLLs and two builds.

Compare rlib ownership, standalone and enclosing cleanup, and the complete
runtime-function ranges. The cleanup bodies alone cannot identify a type.
Use paired release builds with the same compiler and compilation options.
"""

import re
import subprocess
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from itertools import product
from pathlib import Path
from struct import iter_unpack, pack

import turn_init_windows_player as init
from capstone import CS_ARCH_X86, CS_MODE_64, CS_OP_IMM, Cs
from entity_setup_platforms import buckets
from linux_history_contracts import CS, normalized
from linux_history_names import WIN24, WIN60, pinned
from linux_oracle import LinuxOracle
from manager_callbacks import seed_map
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

M = "gw2_rebuild::graphwar_turn_manager::"
HOLDER = f"core::ptr::drop_in_place<{M}TurnHolder>"
PAIR = "core::ptr::drop_in_place<(alloc::vec::Vec<u32>,usize)>"
ARC = f"core::ptr::drop_in_place<alloc::sync::ArcInner<std::sync::poison::mutex::Mutex<{M}GraphwarTurnData>>>"
LEAVES = (PAIR, HOLDER)


def nm(path, archive=False):
    mode = "-A" if archive else "-a"
    out = subprocess.run(
        ["nm", mode, "-C", "--defined-only", path],
        check=True,
        text=True,
        capture_output=True,
    )
    if out.stderr:
        assert archive and all("lib.rmeta" in s for s in out.stderr.splitlines())
    for line in out.stdout.splitlines():
        line = line.replace("graphwarrust::", "gw2_rebuild::").replace(
            "drop_in_place::", "drop_in_place"
        )
        p = (
            re.fullmatch(r".*cgu\.(\d+)\.rcgu\.o:([0-9a-f]+) ([tT]) (.*)", line)
            if archive
            else re.fullmatch(r"()([0-9a-f]+) ([tT]) (.*)", line)
        )
        if p:
            yield (int(p[1] or "0"), int(p[2], 16), p[3], p[4].replace(" ", ""))


def leaf(syms, expected):
    [row] = [r for r in syms if r[3] in LEAVES]
    assert row[3] == expected and row[2] == "T", row
    return row


def negative(f, *args):
    try:
        f(*args)
    except (AssertionError, ValueError):
        return
    raise AssertionError("bad leaf assignment accepted")


def artifact(path, expected):
    symbols = list(nm(path, True))
    chosen = leaf(symbols, expected)
    [outer] = [x for x in symbols if x[0] == chosen[0] and x[3] == ARC]
    assert outer[2] == "t"
    negative(leaf, symbols, PAIR if expected == HOLDER else HOLDER)
    negative(leaf, symbols + [chosen], expected)
    negative(leaf, [s for s in symbols if s != chosen], expected)
    delta = chosen[1] - outer[1]
    assert delta > 0
    local = sorted(x for x in symbols if x[0] == chosen[0])
    j = local.index(chosen)
    assert 4 <= j < len(local) - 4
    group = [
        (x[1] - chosen[1], x[2], x[3]) for x in local[j - 4 : j + 5] if x != chosen
    ]
    assert len(group) == 8
    print(
        "archive",
        path.name,
        "cgu",
        chosen[0],
        hex(chosen[1]),
        "delta to local ArcInner",
        hex(chosen[1] - outer[1]),
        "neighbors",
        sha256(str(group).encode()).hexdigest()[:24],
    )
    return delta, group


def exercise(m, entry, independent, linux, refs, stop):
    # lock layout and word writes belong only to these x64 images.
    hits = set()
    cases = 0
    for cap, count, mode, tag in product((0, 4, 8), (0, 1, 3), (0, 1), (0, 1)):
        arc = m.alloc(120)
        body = arc + 24
        values = list(range(7, 7 + count)) if cap else []
        order = m.alloc(cap * 4) if cap else 4
        m.wr(arc, pack("<QQQ", 1, 1, 0))
        m.wr(
            body,
            pack("<4QII", cap, order, len(values), max(0, len(values) - 1), tag, 123),
        )
        if values:
            m.wr(order, pack("<" + "I" * len(values), *values))
        soldiers = {}
        slots = {}
        for key in range(count):
            pid = key + 7
            size = (key + 1) * 4
            ptr = m.alloc(size)
            m.wr(ptr, pack("<" + "I" * (key + 1), *range(100, 101 + key)))
            soldiers[pid] = ptr, size, 4
            slots[pid] = pack("<II4Q", pid, 0, key + 1, ptr, key + 1, key)
        seed_map(linux, m, body + 40, 40, slots)
        control = m.rq(body + 40)
        ids = list(buckets(m, body + 40, 40))
        assert set(ids) == set(slots)
        m.wr(body + 88, bytes([mode]))
        expected = [(order, cap * 4, 4)] if cap else []
        if entry != independent:
            expected.extend(
                [*(soldiers[pid] for pid in ids), (control - 32 * 40, 32 * 40 + 48, 16)]
            )
        refs.clear()
        stop.clear()
        m.invoke(entry, body if entry == independent else arc)
        assert refs == ([entry] if entry == independent else []), refs
        assert [row[:3] for row in stop] == expected, (hex(entry), expected, stop)
        if cap:
            hits.add(stop[0][3])
        cases += 1
    assert cases == 36 and len(hits) == 1
    return hex(entry), cases, tuple(map(hex, hits))


def prove(path, expected, linux):
    if path in (WIN24, WIN60):
        pinned(path)
    pe = load_dll(path, expect_sha=path == WIN60)

    class Machine(WindowsMachine):
        def specimen(self):
            return pe

    m = Machine()
    sym = list(nm(path))
    chosen = leaf(sym, expected)
    addr = chosen[1]
    negative(leaf, sym, HOLDER if expected == PAIR else PAIR)
    negative(leaf, sym + [chosen], expected)
    negative(leaf, [s for s in sym if s != chosen], expected)
    [dealloc] = [x[1] for x in sym if x[3].endswith("__rust_dealloc")]
    outers = [
        x[1]
        for x in sym
        if x[3].startswith("core::ptr::drop_in_place<alloc::sync::ArcInner<std::sync::")
        and x[3].endswith("mutex::Mutex<" + M + "GraphwarTurnData>>>")
    ]
    assert outers, path
    tables = {p for _, p, _, s in sym if "RawTable<(u32," + M + "TurnHolder)>" in s}
    other = [(hex(p), s) for _, p, _, s in sym if M + "Deadline" in s]
    assert not other, other
    assert len(outers) == (1 if path in (WIN24, WIN60) else 2)
    assert len(tables) == 1
    print(
        path.name,
        pe.sha256,
        "leaf",
        hex(addr),
        expected,
        "table instances",
        len(tables),
        "named deadlines",
        other,
    )
    raw = m.rd(addr, 28)
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    ins = list(decoder.disasm(raw, addr))
    assert [i.mnemonic for i in ins] == [
        "mov",
        "test",
        "je",
        "mov",
        "shl",
        "mov",
        "jmp",
        "ret",
    ]
    assert sum(i.size for i in ins) == 28
    assert (
        ins[-2].operands[0].imm == dealloc
        and ins[-2].address - addr + ins[-2].imm_offset == 23
    )
    refs = []
    stop = []
    m.uc.hook_add(UC_HOOK_CODE, lambda uc, p, *_: refs.append(p), begin=addr, end=addr)
    m.hook(
        dealloc,
        lambda ptr, size, align, _: stop.append(
            (ptr, size, align, m.rq(m.uc.reg_read(UC_X86_REG_RSP)))
        ),
    )
    seen = [exercise(m, entry, addr, linux, refs, stop) for entry in (addr, *outers)]
    print("dropped", seen)
    return raw[:23] + raw[27:], pe, sym


SELECT = (
    M + "GraphwarTurnData::new",
    M + "GraphwarTurnManager::new",
    "cyclic",
    M + "GraphwarTurnManager::get_end_of_turn_tick",
    M + "GraphwarTurnManager::set_end_of_turn_tick",
    M + "GraphwarTurnManager::next_turn",
    M + "GraphwarTurnManager::send_all_info_events",
    M + "GraphwarTurnManager::set_turn",
    "gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager::handle_tick",
)


def inspect(pe, symbols):
    """Include every return and the cleanup paths covered by .pdata."""
    runtime = {}
    for a, b, _ in iter_unpack("<III", pe.read(*pe.data_dirs[3])):
        assert a < b and pe.image_base + a not in runtime
        runtime[pe.image_base + a] = b - a
    index = defaultdict(list)
    for _, p, _, s in symbols:
        index[s].append(p)
    result = {}
    for s in SELECT:
        if s != "cyclic":
            [pc] = index[s]
        else:
            pc = result[SELECT[1]][2][0]
            assert pc in index["alloc::rc::Rc<T,A>::new_cyclic_in"]
        assert pc in runtime, (pc, s)
        n = runtime[pc]
        body = pe.read(pc - pe.image_base, n)
        ins = list(CS.disasm(body, pc))
        assert sum(i.size for i in ins) == n
        norm = normalized(ins)
        refs = tuple(
            i.operands[0].imm
            for i in ins
            if i.mnemonic == "call" and i.operands[0].type == CS_OP_IMM
        )
        result[s] = (norm, pc, refs)
    assert result[SELECT[3]][1] in result[SELECT[-1]][2], "timer read"
    return result


def player(files, role, linux, ctor, reference):
    dll, archive = files
    assert dll.resolve() not in {p.resolve() for p in (WIN24, WIN60)}
    context = artifact(archive, role)
    pattern, pe, symbols = prove(dll, role, linux)
    assert pattern == reference

    class Player(WindowsMachine):
        def specimen(self):
            return pe

    init.run(Player(), "current", ctor)
    return context, inspect(pe, symbols)


def main():
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    for name in ("previous", "player"):
        cli.add_argument(
            "--" + name, nargs=2, type=Path, metavar=("DLL", "RLIB"), required=True
        )
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    linux = LinuxOracle()
    old, _, _ = prove(WIN24, HOLDER, linux)
    reference, pe, syms = prove(WIN60, HOLDER, linux)
    assert reference == old
    current = inspect(pe, syms)
    ctor = init.run(WindowsMachine())
    before, pair = player(args.previous, PAIR, linux, ctor, reference)
    after, holder = player(args.player, HOLDER, linux, ctor, reference)
    assert before == after, (
        "different COFF neighborhoods or offsets relative to ArcInner"
    )
    original_sizes = (115, 350, 558, 261, 447, 2937, 395, 1189, 780)
    player_sizes = (115, 350, 558, 261, 447, 2985, 395, 1146, 758)
    for i, key in enumerate(SELECT):
        a, b, c = (ranges[key][0] for ranges in (current, pair, holder))
        assert len(a) == original_sizes[i] and len(b) == player_sizes[i], key
        assert b == c and (a == c) == (i in (0, 1, 2, 3, 4, 6)), key
        print(
            key,
            len(a),
            len(b),
            len(c),
            "matches original" if a == c else "differs from original",
        )
    print("The two builds agree on all nine normalized ranges. Six agree with 2.0.60.")


if __name__ == "__main__":
    main()
