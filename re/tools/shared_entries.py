#!/usr/bin/env python3
"""Account for shared F1 source locations, separately from the historical score.

The source line selects the group. Evidence for the role of each entry comes
from original call sites, method tables or independent machine-code probes.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import function_coverage as fc

ROOT = Path(fc.ROOT)
OUT = ROOT / 'fixtures/shared_entries.tsv'
HEADER = ('pin', 'addr', 'location_module', 'recorded_parent', 'role', 'detail', 'evidence', 'conflict')


def table(path):
    columns, *rows = fc.read_rows('fixtures/' + path)
    return [dict(zip(columns, row, strict=True)) for row in rows]


def jsonl(path):
    return [json.loads(line) for line in (ROOT / 'fixtures' / path).read_text().splitlines()]


def roles():
    """May yield additional addresses outside the shared F1 population."""
    for row in table('weak_specializations.tsv'):
        if row['linux'] != '-':
            yield (row['linux'], 'WeakCaller::' + row['method'], 'generic',
                   row['type'] + ', ' + row['argument'], 'fixtures/weak_specializations.tsv')
    for row in jsonl('graphwar_nodes_truth.jsonl'):
        if row.get('entry'):
            yield (row['entry'], 'GraphwarNodes::get_node_by_name', 'generic',
                   row['target'], 'fixtures/graphwar_nodes_truth.jsonl')
    for row in table('gap_modcontainer.tsv'):
        if row['group'] == 'C:get_module_wk':
            yield (row['linux_addr'], 'GraphwarModuleContainer::get_module_wk', 'generic',
                   row['rtype'], 'fixtures/gap_modcontainer.tsv')
    for addr, kind, target in [('0x516450', 'GraphwarTickHandler', '0x46aa50'),
                               ('0x5164b0', 'GraphwarGameRecorder', '0x46aea0')]:
        yield (addr, 'GraphwarGameClient::get_module', 'generic', f'{kind} -> {target}',
               'tools/module_container_oracle.py')
    for row in table('level_setup_anchors.tsv'):
        if row['kind'] == 'standalone':
            yield (row['vaddr'], row['name'], 'method', row['gen_call'], 'fixtures/level_setup_anchors.tsv')
    for addr, group in fc.campaign_callbacks().items():
        row = group[0]
        if row['symbol_level'] != 'default':
            detail = row['role'] + ' @ ' + ','.join(r['level'] for r in group)
            yield (addr, 'GraphwarLevelManager::setup_level_' + row['symbol_level'], 'closure',
                   detail, 'fixtures/campaign_callbacks.tsv')
    for entries, source in ((fc.button_callbacks(), 'fixtures/button_callbacks.tsv'),
                            (fc.drawer_callbacks(), 'fixtures/drawer_callbacks.tsv')):
        for row in entries:
            parent = row['owner'] + '::' + row['method']
            # ButtonManager::new is inlined in the root ready function.
            if row['ordinal'] == '0' and row['owner'] != 'ButtonManager':
                yield (row['linux_caller'], parent, 'method', row['linux_vt'], source)
            for field, role in (('linux_body', 'fn-mut'), ('linux_once', 'fn-once')):
                yield (row[field], parent, role, row['consumer'] + ' @ ' + row['linux_vt'], source)
    room = 'GraphwarLanVBox::update_game_list'
    for row in jsonl('room_entries.jsonl'):
        if 'vtables' in row:
            pair = (row['slot'], row['consumes'])
            role = {(24, True): 'fn-once', (32, False): 'fn-mut'}[pair]
            yield (row['entry'], room, role, ','.join(row['vtables']), 'fixtures/room_entries.jsonl')
    for addr, detail in fc.room_registration_conflicts().items():
        yield (addr, room, 'registration', detail, 'fixtures/room_entries.jsonl')
    connect = 'GraphwarClientConnectionHandler::connect'
    yield ('0x45a340', connect, 'method', '0x45a41e -> spawn', 'tools/stream_lifetime_oracle.py')
    yield ('0x438880', connect, 'closure', '0x9bb940 -> connect::{closure#0}', 'tools/stream_lifetime_oracle.py')
    manager = 'GraphwarSoldierManager::handle_entity_removed_event'
    yield ('0x4556d0', manager, 'method', 'event 14', 'tools/soldier_manager_oracle.py')
    yield ('0x444fd0', manager, 'retain', '0x4556f4 -> retain', 'tools/soldier_manager_oracle.py')


def shared_groups(rows):
    grouped = defaultdict(list)
    for row in rows:
        if row[6] == 'F1':
            grouped[row[5].partition('(')[0]].append(row)
    return {pin: group for pin, group in grouped.items() if len(group) > 1}


def audit(groups, records):
    # Index only shared rows. Multiple references elsewhere (e.g. two Plane
    # vtables sharing the same machine code) are intentionally not F1 groups.
    addresses = {r[0] for group in groups.values() for r in group}
    if sum(map(len, groups.values())) != len(addresses):
        raise ValueError('共享表内 F1 起点重复')
    evidence = {}
    for addr, parent, role, detail, source in records:
        if addr not in addresses:
            continue
        if addr in evidence or not (ROOT / source).is_file():
            raise ValueError(f'{addr} 重复归属或证据文件缺失')
        evidence[addr] = parent, role, detail, source
    if addresses != evidence.keys():
        raise ValueError(f'未核对的共享入口 {sorted(addresses - evidence.keys())}')
    result = []
    files = {}
    for pin, rows in sorted(groups.items()):
        file, line = pin.split(':')
        if file not in files:
            files[file] = fc.scan_file(file)[0]
        targets = [fn for fn in files[file] if fn.line == int(line) and fn.has_body and not fn.is_test]
        if len(targets) != 1:
            raise ValueError(f'{pin} 无唯一的源码实现')
        fn = targets[0]
        for row in sorted(rows, key=lambda r: int(r[0], 16)):
            addr = row[0]
            parent, role, detail, source = evidence[addr]
            name = row[1].removesuffix('::{{closure}}')
            # For the setup buttons both Rust files occur in the FDE.
            # The Location table chose the inlined request on the client.
            cross = row[3] != Path(file).name
            client_request = (row[3] == 'graphwar_game_client.rs' and fn.impl_type == 'GraphwarSetupControl'
                              and role in ('fn-mut', 'fn-once') and row[8] == 'name-other')
            unnamed = {'0x444fd0': 'retain', '0x438880': 'closure'}
            if (parent != f'{fn.impl_type}::{fn.name}' or cross != client_request
                    or (name != '—' and name.partition('::')[0].removesuffix('.rs') != Path(file).stem)
                    or (name == '—' and unnamed.get(addr) != role)
                    or (name != '—' and name.split('::', 1)[-1] != parent)):
                raise ValueError(f'{addr} {pin} 源码类型、方法或记录归属与 {parent} 不一致')
            conflict = 'C-23' if role == 'registration' else '—'
            result.append((pin, addr, row[3], parent, role, detail, source, conflict))
    return result


def render():
    groups = shared_groups(fc.read_rows('fixtures/function_coverage.tsv'))
    rows = audit(groups, roles())
    return '\n'.join('\t'.join(row) for row in [HEADER, *rows]) + '\n'


def check():
    if OUT.read_bytes() != render().encode():
        raise ValueError('共享入口与台账或源码不符，请复核后运行 tools/shared_entries.py --write')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--write', action='store_true')
    args = parser.parse_args()
    if args.write:
        OUT.write_bytes(render().encode())
    else:
        check()
    data = table(OUT.name)
    print(len({row['pin'] for row in data}), 'groups,', len(data), 'entries,',
          dict(Counter(row['role'] for row in data)))
