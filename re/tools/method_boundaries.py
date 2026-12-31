#!/usr/bin/env python3
"""Cross-check Linux panic-line inversions against named sibling functions.

Linux bodies use .eh_frame and Location references. Sibling boundaries use
Android symbol sizes, Windows .pdata and macOS LC_FUNCTION_STARTS. List direct and resolved
RIP-relative transfers. Check Linux slots and require that the
Windows and Intel Mac samples still have none. A dash is inconclusive
for inlining or indirect calls and no row determines declaration order.
"""
import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations, groupby
from pathlib import Path
from struct import iter_unpack, unpack_from
import re
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from capstone.arm64 import ARM64_OP_IMM
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from addr_probe import Ctx
from file_structure import GAME_SRC, order_min_slots
from linux_oracle import REPO_ROOT, ROOT, SHA256, fixture_mode
from loc_xrefs import LocXrefs
from macos_grid_check import references
from macos_history import tsv
from macos_symbols import images
from module_container_oracle import ANDROID, AndroidOracle
from windows_machine import DEFAULT_DLL, WindowsMachine, win_names

LINUX = REPO_ROOT / '.reference/game/libgraphwarrust.so'
DROID = REPO_ROOT / '.reference/steam/android-2.0.60/libgraphwarrust.so'
FIX = ROOT / 'fixtures'
OUT = FIX / 'method_boundaries.tsv'
ORDER = FIX / 'remote_handler_order.tsv'
LEADER, REQUEST, DELIVERY = 0x3e5910, 0x3dee00, 0x3e2830
LOGS = {
    LEADER: set(),
    REQUEST: {77, 155, 175, 193, 216, 233, 326, 349, 372, 395, 417, 437},
    DELIVERY: {129, 465},
}
# Three tied first lines in the all-pairs projection. Each request also has
# two unique locations beyond the inlined get_module checks.
LOCK = 0x517490
CLIENT_REQUESTS = {
    LOCK: ('request_lock_change', {(227, 40), (228, 26)}),
    0x516970: ('request_add_bot', {(234, 57), (235, 30)}),
    0x5172d0: ('send_chat_message', {(241, 57), (242, 30)}),
}
END_TURN = 0x4759f0
CONNECTION = {
    0x45a7b0: ('handle_connection_removed_event', {224, 225, 316}),
    0x45ad30: ('handle_ban_connection_request_event', {233, 234, 238, 242}),
    0x45a6b0: ('handle_clear_bans_request_event', {247, 248}),
}


@dataclass(frozen=True)
class Entry:
    module: str
    method: str
    va: int
    lines: frozenset[int]
    rebuilt: int
    tier: str


def connection_method(va, method, path, lines, tier):
    # The generic impl gets a short W label in file_structure. Keep that
    # grade while checking the owning type in all four named siblings.
    if va not in CONNECTION:
        return method
    assert path == 'src/graphwar_server_connection_handler.rs'
    assert tier == 'W' and (method, lines) == CONNECTION[va]
    return 'GraphwarServerConnectionHandler::' + method


def full_order_rows(lines):
    """The pinned 176-group check only applies to the full §5.2 sample."""
    lines = list(lines)
    controls = [line for line in lines if line.startswith('# 自对照 control-b 结果')]
    if len(controls) != 1:
        raise ValueError('Missing or ambiguous file_structure calibration')
    counts = re.search(r'相邻对一致率 ([0-9]+[.][0-9]{2})%（([0-9]+)/([0-9]+)）', controls[0])
    if not counts:
        raise ValueError('Invalid file_structure calibration')
    adj, tot = int(counts[2]), int(counts[3])
    if order_min_slots(adj, tot) or counts[1] != f'{100.0 * adj / tot:.2f}':
        raise ValueError('method_boundaries requires full file_structure calibration (>=95%)')
    records = list(csv.reader((line for line in lines if line.startswith('src/')), delimiter='\t'))
    if not records or any(len(r) < 14 for r in records):
        raise ValueError('Missing or short file_structure rows')
    for r in records:
        if r[11] != ('是' if int(r[10]) == 1 else '否') or '证据强度中' in r[6]:
            raise ValueError('Unexpected order eligibility in full file_structure sample')
    return records


def project_lines(locations, path):
    """Re-select the main source file from distinct lines, even for cross-file inlining."""
    modules = defaultdict(set)
    for file, line, _ in locations:
        if GAME_SRC.fullmatch(file):
            modules[file].add(line)
    if not modules:
        raise ValueError(f'No project lines for {path}')
    ordered = sorted(modules, key=lambda module: (-len(modules[module]), module))
    if ordered[0] != path:
        raise ValueError(f'Expected main file {path}, got {ordered[0]}')
    lines = frozenset(modules[path])
    tied = len(ordered) > 1 and len(lines) == len(modules[ordered[1]])
    return lines, len(ordered), tied


def overlapping_lines(left, right):
    """Account for the shared state notification and client module lookups."""
    if right == LOCK and left != LOCK and left in CLIENT_REQUESTS:
        return {152}
    if left in (0x477140, END_TURN) and right in (0x4780c0, 0x470eb0, 0x472470, 0x470840):
        return {256}
    return set()


def client_requests(entries, ix):
    """Check the tied group without treating its address order as source order."""
    positions = []
    for pc, (method, own) in CLIENT_REQUESTS.items():
        entry, = [e for e in entries if e.va == pc]
        assert entry.method == 'GraphwarGameClient::' + method and entry.tier == 'S'
        points = {(r, c) for file, r, c in ix.locs_of_func(pc)
                  if file == 'src/graphwar_game_client.rs'}
        assert points == own | {(152, 22), (152, 49)}, (entry, points)
        assert entry.lines == {r for r, _ in points}
        positions.append((min(own), max(own), entry.rebuilt))
    assert all(end < start and a < b for (_, end, a), (start, _, b)
               in zip(positions, positions[1:])), positions


def disjoint_pairs(rows):
    """The first panic of each dispatcher is in a branch after both log defaults."""
    assert [(a.va, b.va, adj) for a, b, adj in rows] == [
        (LEADER, REQUEST, True), (LEADER, DELIVERY, False)]
    (leader, up, _), (again, down, _) = rows
    assert leader == again
    assert leader.lines == {135, 136}
    assert (min(up.lines), max(up.lines), min(down.lines), max(down.lines)) == (143, 435, 444, 871)
    assert up.rebuilt < min(LOGS[REQUEST]) < down.rebuilt < min(LOGS[DELIVERY]) < leader.rebuilt
    return leader, up, down


def pairs(ix):
    """Reproduce the S/W sequence and verify each source-line range at the instruction level."""
    assert any(f == 'src/math_function.rs' for f, _, _ in ix.locs_of_func(0x4ed670))
    records = full_order_rows((FIX / 'file_structure.tsv').read_text(encoding='utf-8').splitlines())
    stats = Counter()
    files = Counter()
    selected = set()
    ties = set()
    out, disjoint = [], []
    for path, group in groupby(records, key=lambda r: r[0]):
        entries = []
        for r in group:
            if r[11] != '是' or r[13] not in ('S', 'W'):
                continue
            va = int(r[12], 16)
            assert va not in selected, hex(va)
            selected.add(va)
            lines, modules, tied = project_lines(ix.locs_of_func(va), path)
            files[modules] += 1
            if tied:
                ties.add(va)
            assert min(lines) == int(r[1]), r
            assert (min(lines), max(lines), len(lines)) == (*map(int, r[9].split('..')), int(r[8])), r
            file, rebuilt = r[3].rsplit(':', 1)
            assert file == path and int(r[10]) == 1
            method = connection_method(va, r[2], path, lines, r[13])
            entries.append(Entry(Path(path).stem, method, va, lines, int(rebuilt), r[13]))
        if path == 'src/graphwar_game_client.rs':
            client_requests(entries, ix)
        stats['groups'] += len(entries)
        for (i, a), (j, b) in combinations(enumerate(entries), 2):
            assert min(a.lines) <= min(b.lines)
            adjacent = j == i + 1
            if adjacent:
                key = ('original_tie' if min(a.lines) == min(b.lines) else
                       'rebuilt_tie' if a.rebuilt == b.rebuilt else
                       'forward' if a.rebuilt < b.rebuilt else 'inverted')
                stats[key] += 1
            stats['all'] += 1
            if a.rebuilt > b.rebuilt:
                if max(a.lines) < min(b.lines):
                    disjoint.append((a, b, adjacent))
                    continue
                common_lines = overlapping_lines(a.va, b.va)
                assert a.lines & b.lines == common_lines, (a, b)
                if common_lines == {256}:
                    for va in (a.va, b.va):
                        assert {c for file, line, c in ix.locs_of_func(va)
                                if file == path and line == 256} == {26}, hex(va)
                out.append((a, b, adjacent))
    expected = dict(groups=176, all=1285, original_tie=6, rebuilt_tie=13, forward=126, inverted=10)
    assert files == {1: 122, 2: 33, 3: 19, 5: 1, 9: 1}, files
    assert ties == {0x4bb6b0, 0x4bb0a0, 0x4b9e70}, ties
    print(f'S/W entries by number of project files: {dict(sorted(files.items()))}, {len(ties)} ties')
    assert stats == expected, stats
    assert len(out) == 84 and sum(adj for _, _, adj in out) == 10
    assert [(a.va, b.va, adj) for a, b, adj in out
            if a.va in CLIENT_REQUESTS or b.va in CLIENT_REQUESTS] == [
        (0x516970, LOCK, False), (0x5172d0, LOCK, True),
    ]
    assert [(a.va, b.va, adj) for a, b, adj in out if a.va in CONNECTION or b.va in CONNECTION] == [
        (0x45a7b0, 0x45ad30, True), (0x45a7b0, 0x45a6b0, False),
    ]
    # Check the three callbacks separately from the original 31 pairs.
    common = (0x474a10, 0x476830, 0x46f310, 0x470b70, 0x475f50, 0x4754c0, 0x473520)
    admission = (
        0x4780c0, 0x470eb0, 0x472470, 0x470840, 0x4739c0, 0x473e50, 0x475590,
        0x476320, 0x4764b0, 0x477410, 0x476730, 0x4765f0, 0x474490, 0x4737a0,
        *common,
    )
    callbacks = {
        END_TURN: admission[:-1],
        0x477140: admission,
        0x477540: (*common, 0x476a20),
    }
    assert [(a.va, b.va, adj) for a, b, adj in out
            if a.module == 'graphwar_game_state_manager'] == [
        (caller, va, i == 0 and caller != END_TURN) for caller, others in callbacks.items()
        for i, va in enumerate(others)
    ]
    return out, disjoint_pairs(disjoint)


def elf_and_pe(owners, win):
    """Read the function names independently, without choosing a match from the bridge."""
    lengths = dict(win_names.PE(DEFAULT_DLL).pdata_funcs())
    base = win.pe.image_base
    elf, coff = [], []
    for line in subprocess.check_output(['readelf', '-sW', DROID], text=True).splitlines():
        t = line.split()
        if len(t) == 8 and t[3] == 'FUNC' and t[6] != 'UND' and 'graphwarrust' in t[7]:
            if any(owner in t[7] for owner in owners):
                elf.append((int(t[1], 16), int(t[2]), t[7]))
    for va, names in win.text.items():
        if va - base in lengths:
            for name in names:
                if 'graphwarrust' in name and any(owner in name for owner in owners):
                    coff.append((va, lengths[va - base] + base - va, name))
    return symbols(elf), symbols(coff)


def symbols(rows):
    raw = ''.join(s + '\n' for _, _, s in rows)
    names = subprocess.check_output(['c++filt', '-s', 'rust'], input=raw, text=True).splitlines()
    table = defaultdict(set)
    for (va, size, _), name in zip(rows, names, strict=True):
        name = re.sub(r'::h[0-9a-f]{16}(?:\.llvm\.\d+)?$', '', name)
        table[name].add((va, size))
    return table


def select(table, entry):
    owner, method = entry.method.split('::')
    kind = r'(?: as godot_core::gen::classes::\w+::re_export::I(?:Node|Control))?'
    name = rf'<?graphwarrust::{entry.module}::{owner}{kind}>?::{method}'
    if entry.va == END_TURN:
        assert entry.method == 'GraphwarGameStateManager::queue_end_turn_trigger'
        name += r'::(?:\{\{closure\}\}|\{closure#0\})'
    matches = [k for k in table if re.fullmatch(name, k)]
    assert len(matches) == 1, (entry, matches)
    return matches[0]


def decode(arm, raw, start):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(raw, start))
    assert code and code[-1].address + code[-1].size == start + len(raw), hex(start)
    return code


def transfers(arm, code, rel, *, slots=None):
    for ins in code:
        if ins.mnemonic not in ('call', 'jmp', 'bl', 'b'):
            continue
        arg = ins.operands[0]
        if arg.type == (ARM64_OP_IMM if arm else X86_OP_IMM):
            yield ins.address, ins.mnemonic, arg.imm, None
        elif not arm and arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            addr = ins.address + ins.size + arg.mem.disp
            if slots is not None:
                slots[addr] += 1
            if addr in rel:
                yield ins.address, ins.mnemonic, rel[addr], addr


def check_slots(slots, rel, starts):
    """Account for every RIP-relative call or jump in the sampled bodies."""
    for machine in ('windows', 'mac_x86_64'):
        if slots[machine]:
            raise ValueError(f'{machine}: unresolved RIP-relative transfers {slots[machine]}')
    counts = slots['linux']
    imports = {}
    for line in subprocess.check_output(['readelf', '-Wr', LINUX], text=True).splitlines():
        row = line.split()
        if len(row) >= 5 and row[2] == 'R_X86_64_GLOB_DAT':
            if (slot := int(row[0], 16)) in counts:
                imports[slot] = row[4].split('@')[0]
    assert imports == {0x9ba638: 'memcpy', 0x9ba980: 'close', 0x9baa10: 'bcmp', 0x9bad08: 'memset'}, imports
    assert counts.keys() - rel.keys() == imports.keys()
    internal = [slot for slot in counts if slot in rel]
    targets = set(starts['linux'].values())
    assert {slot: rel[slot] for slot in internal if rel[slot] in targets} == {
        0x9bb0b8: 0x4780c0, 0x9bc128: 0x5172d0,
    }
    resolved = sum(counts[slot] for slot in internal)
    assert (len(counts), sum(counts.values()), resolved) == (161, 1989, 1964), (len(counts), sum(counts.values()), resolved)
    print(f'Linux RIP-relative sites: {resolved} relative, {sum(counts.values()) - resolved} imported')


def mac_tables(image):
    """Exclude embedded jump tables. LC_FUNCTION_STARTS can span inline data."""
    count, = unpack_from('<I', image.data, 16)
    pos = 32
    for _ in range(count):
        cmd, size = unpack_from('<II', image.data, pos)
        if cmd == 0x29:  # LC_DATA_IN_CODE
            start, length = unpack_from('<II', image.data, pos + 8)
            return list(iter_unpack('<IHH', image.data[start:start + length]))
        pos += size
    raise ValueError('LC_DATA_IN_CODE missing')


def mac_code(image, start, tables):
    raw = image.span(start)
    chunks = [(loc, size, kind) for loc, size, kind in tables if start <= loc < start + len(raw)]
    if chunks:
        # Intel methods may end with a jump table and optional alignment.
        (loc, size, kind), = chunks
        assert image.arch == 'x86_64' and kind == 4
        assert (start, loc, size) in (
            (0x12d510, 0x13298c, 32), (0x182d50, 0x183d98, 20),
            (0x188e20, 0x18c628, 840), (0x18c970, 0x1905c0, 840),
        )
        padding = raw[loc + size - start:]
        if start == 0x188e20:
            assert not padding
        else:
            assert padding and all(i.mnemonic == 'nop' for i in decode(False, padding, loc + size))
        return raw[:loc - start]
    return raw


def bodies(entries, ctx, arm, win, apple):
    """Yield address and code for each endpoint. Use callback slots for the W match."""
    owners = {entry.method.split('::')[0] for entry in entries}
    elf, coff = elf_and_pe(owners, win)
    command, = [r for r in tsv('button_callbacks.tsv') if r['consumer'] == 'command_sender']
    closure = int(command['linux_body'], 16)
    tables = {arch: mac_tables(m) for arch, m in apple.items()}
    for entry in entries:
        va = entry.va
        assert entry.tier == ('W' if va in (closure, END_TURN) or va in CONNECTION else 'S')
        start, end = ctx.fde_extent(va)
        assert start == va
        yield 'linux', entry, va, ctx.read(va, end - va)
        name = select(elf, entry)
        assert name == select(coff, entry), entry
        for machine, image, table in [('android', arm, elf), ('windows', win, coff)]:
            if va == closure:
                addr = (int(command['android_body'], 16) if machine == 'android'
                        else win.rq(0x1814ead10 + 32))
                (pc, size), = [(p, n) for p, n in table[name + '::{{closure}}'] if p == addr]
            else:
                (pc, size), = table[name]
            yield machine, entry, pc, image.rd(pc, size)
        for arch, m in apple.items():
            mac = select(m.names, entry)
            spelling = re.sub(r'^<([^<>]+)>', r'\1', mac)
            if va == END_TURN:
                assert spelling.endswith('::{closure#0}')
                spelling = spelling.removesuffix('::{closure#0}') + '::{{closure}}'
            assert spelling == re.sub(r'^<([^<>]+)>', r'\1', name)
            if va == closure:
                mac += '::{closure#2}'
                assert m.one(mac) == int(command['mac_' + arch + '_body'], 16)
            pc = m.one(mac)
            yield 'mac_' + arch, entry, pc, mac_code(m, pc, tables[arch])

def callbacks(machine, read, pointer, refset, starts, jumps):
    """Validate FnOnce and FnMut slots independently of method-name matching."""
    windows = machine == 'windows'
    is_arm = machine in ('android', 'mac_arm64')
    tables = {'command_sender': 0x1814ead10, 'add_obstacle_event': 0x1814d5668,
              'destroy_obstacle_event': 0x1814d56a8, 'clear_obstacles_event': 0x1814d56e8}
    plane = [r for r in tsv('drawer_callbacks.tsv')
             if r['owner'] == 'GraphwarPlane' and r['method'] == 'ready']
    command, = [r for r in tsv('button_callbacks.tsv') if r['consumer'] == 'command_sender']
    assert {r['consumer'] for r in plane + [command]} == tables.keys()
    for row in plane + [command]:
        key = row['consumer']
        parent = starts[int(row['linux_caller'], 16)]
        vt = tables[key] if windows else int(row[machine + '_vt'], 16)
        assert vt in refset[parent], (machine, key, hex(vt))
        assert unpack_from('<QQ', read(vt + 8, 16)) == (int(row['capture_bytes']), 8)
        once, body = pointer(vt + 24), pointer(vt + 32)
        assert once != body
        if not windows:
            assert (once, body) == tuple(int(row[machine + col], 16) for col in ('_once', '_body'))
        if key == 'command_sender':
            assert body == starts[0x3a5660] and parent != body
            continue
        if windows:
            assert read(vt + 40, len(key)) == key.encode()
        if key == 'clear_obstacles_event':
            assert once not in jumps and body not in jumps
            continue
        for addr in (once, body):
            # One specific instruction in each callback, independently of the scan of draw.
            pc = jumps[addr]
            code = decode(is_arm, read(pc, 4 if is_arm else 5), pc)
            assert list(transfers(is_arm, code, {})) == [
                (pc, 'bl' if is_arm else 'call', starts[0x4be3e0], None)
            ]


def showcase(ctx):
    """Resolve the typed and variant call paths into the Linux name-change method."""
    def instruction(va):
        start, end = ctx.fde_extent(va)
        code = decode(False, ctx.read(start, end - start), start)
        return next(i for i in code if i.address == va)

    for pc, dest in ((0x4f0087, 0x4223f0), (0x42246b, 0x4efd70),
                     (0x4f0168, 0x42af80), (0x42afe4, 0x41d5c0), (0x4352ad, 0x4efd70)):
        assert list(transfers(False, [instruction(pc)], {})) == [(pc, 'call', dest, None)]
    load = instruction(0x42afd6)
    assert load.op_str.startswith('rsi,') and list(references([load], False)) == [0x435250]
    spill = instruction(0x42afdd)
    assert (spill.mnemonic, spill.op_str) == ('mov', 'qword ptr [rsp], rsi')
    prologue = decode(False, ctx.read(0x41d5c0, 17), 0x41d5c0)
    assert [ins.mnemonic for ins in prologue] == ['push'] * 6 + ['sub']
    assert prologue[-1].op_str == 'rsp, 0xe8'
    call = instruction(0x41d69b)
    assert call.mnemonic == 'call' and call.op_str == f'qword ptr [rsp + {0xe8 + 6 * 8 + 8:#x}]'


# FnOnce and FnMut slots of the partial obstacle update callback, with one callsite each.
PARTIAL = {
    'linux': {0x4d8e30: 0x4d8ebe, 0x4b8210: 0x4b829b},
    'android': {0x4d56a0: 0x4d5728, 0x4be1ec: 0x4be270},
    'windows': {0x1800e3780: 0x1800e3810, 0x1800c6800: 0x1800c688a},
    'mac_x86_64': {0x13a260: 0x13a2f8, 0x137ca0: 0x137d39},
    'mac_arm64': {0x117c24: 0x117cac, 0x1151a0: 0x115224},
}

def log_references(read, addresses, owner):
    """Only count a format referenced by the body. A global string match is insufficient."""
    found = {}
    for addr in addresses:
        data = read(addr, 56)
        match = re.match(rb'.{4}\] src/graphwar_remote_event_handler\.rs:(\d+)(?: - |\n)', data)
        if match:
            line = int(match[1])
            assert found.setdefault(line, addr) == addr, (owner, line, addr)
    assert found.keys() == LOGS[owner], (owner, found)
    return found


def dispatch_evidence(entries, ctx, arm, win, apple):
    """Keep the two disjoint pairs separate from the overlapping-range ledger."""
    result = ['image\tmethod\tentry\tlog_line_at_format\tcalls_is_leader']
    starts, logs, edges = defaultdict(dict), {}, {}
    slots = defaultdict(Counter)
    for machine, entry, va, raw in bodies(entries, ctx, arm, win, apple):
        is_arm = machine in ('android', 'mac_arm64')
        code = decode(is_arm, raw, va)
        if machine == 'linux':
            read = ctx.read
        elif machine in ('android', 'windows'):
            read = (arm if machine == 'android' else win).rd
        else:
            data = apple[machine[4:]].data

            def read(addr, n):
                return data[addr:addr+n]

        starts[machine][entry.va] = va
        key = machine, entry.va
        logs[key] = log_references(read, references(code, is_arm), entry.va)
        rel = ctx.rel if machine == 'linux' else {}
        edges[key] = list(transfers(is_arm, code, rel, slots=slots[machine]))
    assert starts.keys() == PARTIAL.keys()
    assert not slots['windows'] and not slots['mac_x86_64']
    linux = slots['linux']
    assert len(linux) == 49 and sum(linux.values()) == 492
    assert {p: n for p, n in linux.items() if p not in ctx.rel} == {0x9ba638: 1}
    for machine, pcs in starts.items():
        assert len(set(pcs.values())) == 3
        for entry in entries:
            key = machine, entry.va
            local = [(p, op, dest, slot) for p, op, dest, slot in edges[key]
                     if dest in pcs.values() and dest != pcs[entry.va]]
            assert len(local) == (12 if entry.va == REQUEST else 0), (key, local)
            assert all(op in ('call', 'bl') and dest == pcs[LEADER] and slot is None
                       for _, op, dest, slot in local)
            formats = ','.join(f'{n}@{p:#x}' for n, p in sorted(logs[key].items()))
            sites = ','.join(hex(p) for p, *_ in local)
            result.append('\t'.join((machine, entry.method, hex(pcs[entry.va]), formats or '-', sites or '-')))
    print('Disjoint ranges: five images, each with 14 referenced log lines and 12 leader calls')
    return '\n'.join(result) + '\n'


def render(rows, disjoint):
    ctx = Ctx(str(LINUX))
    control = decode(False, ctx.read(0x3c30c1, 6), 0x3c30c1)
    assert list(transfers(False, control, ctx.rel)) == [(0x3c30c1, 'call', 0x3c2530, 0x9bac98)]
    arm, win, apple = AndroidOracle(), WindowsMachine(), images()
    entries = {entry.va: entry for a, b, _ in rows for entry in (a, b)}
    starts, refs, calls = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    slots = defaultdict(Counter)
    for machine, entry, va, raw in bodies(entries.values(), ctx, arm, win, apple):
        a64 = machine in ('android', 'mac_arm64')
        code = decode(a64, raw, va)
        starts[machine][entry.va] = va
        refs[machine][va] = set(references(code, a64))
        rel = ctx.rel if machine == 'linux' else {}
        calls[machine][va] = list(transfers(a64, code, rel, slots=slots[machine]))
    check_slots(slots, ctx.rel, starts)
    # The fire path and end-turn callback share a state setter slot.
    # Only the latter call contributes to an inverted pair. The chat call
    # crosses from SetupControl to GameClient and is also outside the pairs.
    assert sorted((src, edge) for src, found in calls['linux'].items() for edge in found
                  if edge[3] is not None and edge[2] in starts['linux']) == [
        (0x470eb0, (0x471c7e, 'call', 0x4780c0, 0x9bb0b8)),
        (END_TURN, (0x475dc6, 'call', 0x4780c0, 0x9bb0b8)),
        (0x4c44b0, (0x4c4649, 'call', 0x5172d0, 0x9bc128)),
    ]

    assert starts.keys() == PARTIAL.keys()
    showcase(ctx)
    result = ['module\tleft\tright\trole\tadjacent\timage\tleft_va\tright_va\tleft_calls_right']
    baseline = None
    for machine, by_va in starts.items():
        assert len(set(by_va.values())) == len(entries) == 63
        if machine == 'linux':
            read, pointer = ctx.read, ctx.rel.__getitem__
        elif machine in ('android', 'windows'):
            image = arm if machine == 'android' else win
            read, pointer = image.rd, image.rq
        else:
            data = apple[machine[4:]].data

            def read(p, n):
                return data[p:p + n]

            def pointer(p):
                return unpack_from('<Q', data, p)[0]

        callbacks(machine, read, pointer, refs[machine], by_va, PARTIAL[machine])
        # Both survival scans point outside the 20 new pairs.
        assert [dest for _, _, dest, _ in calls[machine][by_va[END_TURN]]
                if dest in by_va.values()] == [by_va[0x473520], by_va[0x473520], by_va[0x4780c0]]
        counts = []
        for a, b, adj in rows:
            x, y = by_va[a.va], by_va[b.va]
            hits = [(p, op, slot) for p, op, dest, slot in calls[machine][x] if dest == y]
            turn_setter = a.va == END_TURN and b.va == 0x4780c0
            expected_slot = 0x9bb0b8 if turn_setter and machine == 'linux' else None
            assert all(op in ('call', 'bl') and slot == expected_slot for _, op, slot in hits)
            if a.va in CONNECTION or a.va in CLIENT_REQUESTS:
                assert not hits, (machine, a, b, hits)
            if a.module == 'graphwar_game_state_manager':
                assert len(hits) == int(turn_setter), (machine, a, b, hits)
            assert not any(dest == x for _, _, dest, _ in calls[machine][y])
            counts.append(len(hits))
            role = 'command_sender' if b.va == 0x3a5660 else 'method'
            if a.va in CLIENT_REQUESTS:
                role = 'shared_client_lookup'
            if a.va == END_TURN:
                role = 'turn_closure'
            sites = ','.join(hex(pc) for pc, _, _ in hits) or '-'
            result.append('\t'.join((a.module, a.method, b.method, role, str(int(adj)),
                                     machine, hex(x), hex(y), sites)))
        if baseline is None:
            assert (sum(counts), counts.count(0)) == (32, 71)
            baseline = counts
        else:
            assert counts == baseline, (machine, counts, baseline)
        print(f'{machine}: {len(entries)} entries, {len(counts)} pairs, {sum(counts)} resolved calls')
    return '\n'.join(result) + '\n', dispatch_evidence(disjoint, ctx, arm, win, apple)


def main():
    if not __debug__:
        raise SystemExit('Run with Python assertions enabled')
    write = fixture_mode(__doc__)
    assert sha256(LINUX.read_bytes()).hexdigest() == SHA256
    assert sha256(DROID.read_bytes()).hexdigest() == ANDROID
    outputs = render(*pairs(LocXrefs(str(LINUX), verbose=False)))
    for path, text in zip((OUT, ORDER), outputs, strict=True):
        data = text.encode()
        if write:
            path.write_bytes(data)
        elif path.read_bytes() != data:
            raise SystemExit(f'{path.name} differs from the supplied binaries')
        print(path.name, sha256(data).hexdigest())


if __name__ == '__main__':
    main()
