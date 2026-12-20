#!/usr/bin/env python3
"""Check the consuming adapters next to the level generator's mutable callbacks.

Only +32 is used by the original generator. --check also executes both paths
in separate Linux guests, selecting +24 through private copies of the tables.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
import gc
from pathlib import Path
import re
import struct

ROOT = Path(__file__).resolve().parents[1] / 'fixtures'
OUT = 'level_shims.tsv'
ROLES = ('terrain', 'layout')
PLATFORMS = ('linux', 'android', 'mac_x86', 'mac_arm', 'windows')
ARCHIVED = {
    0x47ae60, 0x47b4b0, 0x4af550, 0x4af560, 0x4af580, 0x4af590, 0x4af5b0,
    0x4af5d0, 0x4af5e0, 0x4af5f0, 0x4af600, 0x4af620, 0x4af630, 0x4af650,
    0x4af660, 0x4af680, 0x4af690, 0x4af6a0, 0x4af6b0, 0x4af6d0, 0x4af6e0,
    0x4af6f0, 0x4af700, 0x4af710, 0x4af720, 0x4af730, 0x4af740, 0x4af760,
    0x4af780, 0x4af790, 0x4af7b0, 0x4af7c0, 0x4af7d0,
}


def require(condition, why):
    if not condition:
        raise ValueError(why)


def read(path):
    with path.open(encoding='utf-8') as f:
        return list(csv.DictReader(f, delimiter='\t'))


def owner(r):
    if r['level'] == 'default':
        return 'graphwar_level_generator', 'GraphwarLevelGenerator', 'generate_level'
    return 'graphwar_level_manager', 'GraphwarLevelManager', 'setup_level_' + r['symbol_level']


def identities(root=ROOT):
    """Pure ledger checks also run without disassemblers or foreign samples."""
    groups = defaultdict(list)
    rows = read(root / 'campaign_callbacks.tsv')
    pairs = read(root / OUT)
    require(len(pairs) == len(rows) == 44, 'expected 44 level callback slots')
    for i, (r, pair) in enumerate(zip(rows, pairs)):
        key = ('default' if i >= 42 else str(i // 2), ROLES[i % 2])
        require((pair['level'], pair['role']) == (r['level'], r['role']) == key, f'level order {key}')
        require(r['symbol_level'] == r['level'] or r['role'] == 'terrain', f'layout owner {key}')
        groups[int(pair['linux_once'], 16)].append((r, pair))
    require(set(groups) == ARCHIVED, 'level adapter set differs')
    for platform in PLATFORMS:
        require(len({int(p[platform + '_vt'], 16) for p in pairs}) == 44, f'{platform} table count')
        def address(r, p, suffix):
            if suffix == 'body' and platform != 'windows':
                return int(r[platform], 16)
            return int(p[platform + '_' + suffix], 16)

        for suffix in ('once', 'body'):
            column = platform + '_' + suffix
            values = {address(r, p, suffix) for r, p in zip(rows, pairs)}
            require(len(values) == 33, f'{column} count differs')
            for group in groups.values():
                require(len({address(r, p, suffix) for r, p in group}) == 1,
                        f'{column} grouping differs')
        sites = [int(r[platform + '_call'], 16) for r in (pairs if platform == 'windows' else rows)]
        require(sites[::2] == sites[1::2] and len(set(sites)) == 22, f'{platform} call pairs')
    out = {}
    for pc, group in groups.items():
        r, pair = group[0]
        levels = ','.join(a['level'] for a, _ in group)
        require(all(a['role'] == r['role'] and a['symbol_level'] == r['level'] for a, _ in group),
                f'level owner at {pc:#x}')
        module, typ, method = owner(r)
        closure = f"{module}::{typ}::{method}::{{closure#{ROLES.index(r['role'])}}}"
        out[pc] = dict(module='src/' + module + '.rs', attributed='callback', cls='na:other',
                       sub='vtable-shim', layer='L6-level-once',
                       name=closure + '::call_once::{shim:vtable#0}',
                       evid=f"观测 {r['role']} {levels}，首个调用点 {r['linux_call']}，表 {pair['linux_vt']} "
                            f"+24 消费入口，+32 闭包体 {r['linux']}。见 fixtures/{OUT}")
    return out


def check_table(r, arch, vt, get):
    size = 0 if r['captures'] == '-' else len(r['captures'].split(',')) * 8
    drop, n, align, once, body = [get(vt + i) for i in range(0, 40, 8)]
    require((drop, n, align) == (0, size, 8 if size else 1), f'{arch} capture at {vt:#x}')
    require(once and once != body and (arch == 'windows' or body == int(r[arch], 16)),
            f'{arch} callback at {vt:#x}')
    return once, body


def linux_code(ctx, r, once, body):
    """Check the entire adapter FDE, including branch destinations."""
    def check(pc, raw):
        require(ctx.fde_extent(pc) == (pc, pc + len(raw)) and ctx.read(pc, len(raw)) == raw,
                f'level adapter code at {pc:#x}')

    def branch(pc, target):
        return struct.pack('<i', target - (pc + 5))

    if r['min_count'] != '-':
        # Clone a weak pointer, guarding the empty sentinel in ordinary rooms.
        start = '488b07488b38' + ('4883ffff7406' if r['level'] == 'default' else '')
        prefix = bytes.fromhex(start + '48ff4708740abe') + struct.pack('<I', int(r['min_count']))
        for pc in (once, body):
            check(pc, prefix + b'\xe9' + branch(pc + len(prefix), 0x466c40) + b'\x0f\x0b')
    elif r['captures'] == '-':
        for pc in (once, body):
            check(pc, b'\xb0\x01\xc3')
    elif ',' in r['captures']:
        check(once, b'\xe9' + branch(once, body))
    else:
        prefix = bytes.fromhex('50488b07488904244889e7e8')
        end = b'\x59\xc3' if r['level'] == 'default' else b'\x58\xc3'
        check(once, prefix + branch(once + 11, body) + end)


def linux(ctx, rows):
    from campaign_callbacks import call_sites, tables
    calls, refs, _ = ctx.index()
    require(0x3c262f in calls[0x4eb9d0] and ctx.rel[0x9bac98] == 0x3c2530
            and 0x3c30c1 in refs[0x9bac98], 'reference scan controls')
    sites, slots = {}, defaultdict(set)
    for i in range(0, len(rows), 2):
        pc = int(rows[i]['linux_call'], 16)
        first, end = ctx.fde_extent(pc)
        if first not in sites:
            sites[first] = dict(call_sites(False, first, ctx.read(first, end - first), 0x466d20))
        code = sites[first][pc]
        for r, vt in zip(rows[i:i+2], tables(code, False), strict=True):
            require(int(r['linux_call'], 16) == pc and any(code[0].address <= x < pc for x in refs[vt]),
                    f'level argument at {pc:#x}')
            once, body = check_table(r, 'linux', vt, lambda p: ctx.rel[p] if p in ctx.rel
                                     else int.from_bytes(ctx.read(p, 8), 'little'))
            linux_code(ctx, r, once, body)
            slots[once].add(vt + 24)
            r.update(linux_vt=hex(vt), linux_once=hex(once))
    require(set(slots) == ARCHIVED, 'unexpected level adapters')
    actual = defaultdict(set)
    for slot, target in ctx.rel.items():
        if target in slots:
            actual[target].add(slot)
    require(actual == slots and not any(calls.get(pc) or refs.get(pc) for pc in slots),
            'unexpected level adapter reference')


def entries(ctx, root=ROOT):
    rows = read(root / 'campaign_callbacks.tsv')
    linux(ctx, rows)
    for r, p in zip(rows, read(root / OUT), strict=True):
        require((r['linux_vt'], r['linux_once']) == (p['linux_vt'], p['linux_once']),
                f"level table changed at {r['linux_call']}")
    return identities(root)


def mobile(rows):
    from campaign_callbacks import GEN, LEVEL, call_sites, tables
    from crossarch_emu import SO_ANDROID
    from function_collectors import symbols
    from macos_symbols import images
    from module_container_oracle import AndroidOracle

    droid = AndroidOracle()
    names = symbols(SO_ANDROID)
    for i in range(0, len(rows), 2):
        pc = int(rows[i]['android_call'], 16)
        code = dict(call_sites(True, pc - 44, droid.rd(pc - 44, 48), 0x3dc29c))[pc]
        for r, vt in zip(rows[i:i+2], tables(code, True), strict=True):
            once, _ = check_table(r, 'android', vt, droid.rq)
            require(int(r['android_call'], 16) == pc and
                    names[once] == 'core::ops::function::FnOnce::call_once{{vtable.shim}}',
                    f'Android callback at {pc:#x}')
            r.update(android_vt=hex(vt), android_once=hex(once))

    for arch, mach in images().items():
        arm = arch == 'arm64'
        key = 'mac_arm' if arm else 'mac_x86'
        target = mach.one(GEN + 'generate_level_custom')
        sites = {}
        for i in range(0, len(rows), 2):
            pc = int(rows[i][key + '_call'], 16)
            start = mach.starts[bisect_right(mach.starts, pc) - 1]
            if start not in sites:
                sites[start] = dict(call_sites(arm, start, mach.span(start), target))
            vts = tables(sites[start][pc], arm)
            for r, vt in zip(rows[i:i+2], vts, strict=True):
                once, body = check_table(r, key, vt, lambda p: struct.unpack_from('<Q', mach.data, p)[0])
                name = (GEN if r['level'] == 'default' else LEVEL) + owner(r)[2]
                name += '::{closure#%d}' % ROLES.index(r['role'])
                shim = '<' + name + ' as core::ops::function::FnOnce<()>>::call_once::{shim:vtable#0}'
                require(int(r[key + '_call'], 16) == pc and mach.one(name) == body and mach.one(shim) == once,
                        f'{key} closure or adapter at {pc:#x}')
                r[key + '_vt'], r[key + '_once'] = hex(vt), hex(once)


def windows(rows):
    """Win64 passes the terrain table in R8 and the layout table on the stack."""
    from campaign_callbacks import call_sites
    from windows_machine import WindowsMachine
    machine = WindowsMachine()
    generate = machine.method(owner(rows[-1])[:2], 'generate_level_custom', 0xd7840)
    starts = sorted(machine.text)
    source = ('graphwar_level_manager20GraphwarLevelManager', 'graphwar_level_generator22GraphwarLevelGenerator',
              'graphwar_game_state_manager24GraphwarGameStateManager')
    shims = '_ZN4core3ops8function6FnOnce40call_once$u7b$$u7b$vtable.shim$u7d$$u7d$17h'
    pairs = {}
    for start, end in zip(starts, starts[1:]):
        if not any('closure' not in n and any(s in n for s in source) and
                   any(t in n for t in ('setup_level', 'generate_level', 'setup_and_start_game'))
                   for n in machine.text[start]):
            continue
        for pc, code in call_sites(False, start, machine.rd(start, end - start), generate):
            layout, store, terrain = code[-6:-3]
            require(layout.mnemonic == terrain.mnemonic == 'lea' and layout.op_str.startswith('rcx, [rip ')
                    and terrain.op_str.startswith('r8, [rip ') and store.mnemonic == 'mov'
                    and store.op_str == 'qword ptr [rsp + 0x20], rcx'
                    and all(ins.mnemonic in ('mov', 'lea') for ins in code[-3:])
                    and {ins.op_str.split(',')[0].removesuffix('d') for ins in code[-3:]} == {'rcx', 'rdx', 'r9'},
                    f'Win64 arguments at {pc:#x}')
            vts = [a.address + a.size + a.operands[1].mem.disp for a in (terrain, layout)]
            name, = [n for n in machine.text[machine.rq(vts[1] + 32)] if 'closure' in n]
            level, = re.findall(r'(setup_level_\d+|generate_level)28_', name)
            key = 'default' if level == 'generate_level' else level.removeprefix('setup_level_')
            require(key not in pairs, f'duplicate Win64 setup {key}')
            pairs[key] = pc, vts
    require(set(pairs) == {r['level'] for r in rows}, 'Win64 generator callers differ')
    for r in rows:
        pc, vts = pairs[r['level']]
        vt = vts[ROLES.index(r['role'])]
        once, body = check_table(r, 'windows', vt, machine.rq)
        prefix = '_ZN12graphwarrust' + ''.join(f'{len(p)}{p}' for p in owner(r))
        require(any(n.startswith(shims) for n in machine.text[once]) and
                any(n.startswith(prefix + '28_$u7b$$u7b$closure$u7d$$u7d$17h') for n in machine.text[body]),
                f'Win64 level adapter or body at {pc:#x}')
        r.update(windows_call=hex(pc), windows_vt=hex(vt), windows_once=hex(once), windows_body=hex(body))


def execute(pair, skip, redirect):
    from campaign_open_oracle import Campaign, callbacks, DX, R8
    from state_callbacks_oracle import Probe

    level = pair[0]['level']
    ordinary = level == 'default'
    room = Probe() if ordinary else Campaign()
    anchors = (0, 0x474856, 0x466c20, 0x4661a0) if ordinary else callbacks()[int(level)]
    adapters = tuple(int(r['linux_once'], 16) for r in pair)
    calls, hits, bound = [], [], []

    def handoff(u, _):
        for i, reg in enumerate((DX, R8)):
            vt = u.reg_read(reg)
            require(vt == int(pair[i]['linux_vt'], 16) and room.rq(vt + 24) == adapters[i]
                    and room.rq(vt + 32) == anchors[i+2], f'live callback {level}/{i}')
            bound.append(vt)
            if redirect:
                # Change only the guest's argument registers. Keep the image intact.
                private = room.alloc(40)
                room.wr(private, room.rd(vt, 32) + room.rd(vt + 24, 8))
                u.reg_write(reg, private)

    room.trace(anchors[1], handoff)
    for pc in adapters:
        room.trace(pc, lambda _, p: hits.append(p))
    for pc in (0x466dee, 0x46716a):
        room.trace(pc, lambda _, p: calls.append(p))
    if ordinary:
        result = room.vote('start')
        for vote in result['votes']:
            # The consuming adapter inlines the ordinary terrain callback.
            require(vote['calls'].count('0x466c20') ==
                    (0 if redirect else vote['calls'].count('0x466d20')), 'ordinary terrain wrapper')
            vote['calls'] = [p for p in vote['calls'] if p != '0x466c20']
        rng = room.invoke(room.rq(0x9bb290))
        result['next_word'] = room.invoke(0x47f700, rng + 16)
    else:
        actual = (*anchors[:2], *adapters) if redirect else anchors
        result = room.opening(int(level), actual, skip)
        require(result.pop('callbacks') == list(actual[2:]), 'campaign entry differs')
    require(len(bound) == 2 and set(calls) == {0x466dee, 0x46716a}, f'level dispatch {level}')
    expected = [adapters[int(p == 0x46716a)] for p in calls] if redirect else []
    require(hits == expected, f'consuming adapter calls {level}')
    return result, calls


def exercise(rows):
    counts = Counter()
    for i, skip in [(i, 0) for i in range(0, 44, 2)] + [(8, 27)]:
        pair = rows[i:i+2]
        first = execute(pair, skip, False)
        gc.collect()
        require(first == execute(pair, skip, True), f"changed opening {rows[i]['level']}/{skip}")
        gc.collect()
        counts.update(first[1])
    print('23 Linux pairs, terrain and layout calls per path:', counts[0x466dee], counts[0x46716a])


def main():
    from addr_probe import Ctx, SO_DEFAULT
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    rows = read(ROOT / 'campaign_callbacks.tsv')
    linux(Ctx(SO_DEFAULT), rows)
    mobile(rows)
    windows(rows)
    keys = ['level', 'role'] + [k for k in rows[0] if k.endswith(('_vt', '_once'))]
    keys += ['windows_call', 'windows_body']
    data = '\t'.join(keys) + '\n' + ''.join('\t'.join(r[k] for k in keys) + '\n' for r in rows)
    path = ROOT / OUT
    if args.check:
        require(path.read_bytes() == data.encode(), f'{OUT} differs')
    exercise(rows)
    if args.write:
        path.write_bytes(data.encode())
    print(f'{OUT}: {len(rows)} slots, {len(identities())} consuming adapters, {len(PLATFORMS)} images')


if __name__ == '__main__':
    main()
