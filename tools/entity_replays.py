#!/usr/bin/env python3
"""Count first positions, graphics and missing life entries in the frozen stream.

Sample at the end of each contiguous run of one recorded tick. EntityRemoved
resets a key, including any partial graphics. A row is neither a Godot frame
nor a guarantee that a given event was visible to a player.
"""
import argparse
from collections import Counter
from itertools import groupby
import json
from pathlib import Path

from removal_replays import ROOT, attrib, read

LAYERS = {'SkinGraphicsInfo': 'S', 'FaceGraphicsInfo': 'F', 'HatGraphicsInfo': 'H'}
EXPECTED = {('soldier', 'SFH'): 1579, ('soldier', 'SF'): 31, ('soldier', 'S'): 10,
            ('soldier', '-'): 442, ('target', 'S'): 127, ('unmarked', 'SFH'): 81,
            ('unmarked', '-'): 4}


def life_gaps(events):
    """Follow the recorded event order, never assuming that positions imply life."""
    positions, known, roles = set(), set(), {}
    pending, closed = {}, []
    state = None
    life_count = 0
    for tick, group in groupby(events, key=lambda row: row[0]):
        for _, kind, data in group:
            if kind == 'GameStateInfo':
                state = data['game_state']
            elif kind == 'EntityRemoved':
                eid = data['entity_id']
                if eid in pending:
                    raise ValueError(f'Unresolved at removal: {eid} at {tick}')
                positions.discard(eid)
                known.discard(eid)
                roles.pop(eid, None)
            elif kind == 'SoldierInfo':
                roles[data['soldier_id']] = 'soldier'
            elif kind == 'TargetInfo':
                roles[data['target_id']] = 'target'
            elif kind == 'PosInfo':
                positions.add(data['entity_id'])
            elif kind == 'LifeInfo':
                life_count += 1
                eid = data['entity_id']
                if not isinstance(data.get('alive'), bool):
                    raise ValueError(f'Invalid LifeInfo: {eid} at {tick}')
                known.add(eid)
                if eid in pending:
                    start = pending.pop(eid)
                    closed.append((tick - start, data['alive']))
        for eid in positions - known:
            if state != 'Setup' or roles.get(eid) != 'soldier':
                raise ValueError(f'Unexpected missing life: {eid} at {tick} in {state}')
            pending.setdefault(eid, tick)
    if pending:
        raise ValueError(f'Position without life at end: {pending}')
    return life_count, closed


def first_positions(events):
    positions, roles, graphics = set(), {}, {}
    for tick, group in groupby(events, key=lambda record: record[0]):
        added = set()
        for _, kind, data in group:
            if kind == 'EntityRemoved':
                eid = data['entity_id']
                positions.discard(eid)
                roles.pop(eid, None)
                graphics.pop(eid, None)
            elif kind == 'SoldierInfo':
                roles[data['soldier_id']] = 'soldier'
            elif kind == 'TargetInfo':
                roles[data['target_id']] = 'target'
            elif kind == 'PosInfo' and data['entity_id'] not in positions:
                positions.add(data['entity_id'])
                added.add(data['entity_id'])
            elif kind in LAYERS:
                graphics.setdefault(data['entity_id'], set()).add(LAYERS[kind])
        for eid in sorted(added & positions):
            layers = ''.join(k for k in 'SFH' if k in graphics.get(eid, ()))
            yield tick, eid, roles.get(eid, 'unmarked'), layers or '-'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot', required=True, type=Path)
    args = p.parse_args()
    guard = json.loads((ROOT / 'fixtures/guardrails.json').read_text())
    if attrib.check_corpus(guard, args.snapshot):
        raise SystemExit('Unexpected snapshot')
    counts, first = Counter(), {}
    paths = [f for f in sorted(args.snapshot.iterdir()) if f.name.isdecimal()]
    lives, files, gaps = 0, 0, Counter()
    for path in paths:
        events = list(read(path))
        count, closed = life_gaps(events)
        lives += count
        files += bool(closed)
        gaps.update(closed)
        for tick, eid, role, layers in first_positions(events):
            counts[role, layers] += 1
            first.setdefault((role, layers), (path.name, tick, eid))
    print(f'{len(paths)} replays, {sum(counts.values())} first positions')
    print('role layers count first_file tick id')
    for key in sorted(counts):
        print(*key, counts[key], *first[key])
    if counts != EXPECTED:
        raise SystemExit(f'Stream differs from {EXPECTED}')
    print(f'{lives} LifeInfo, {sum(gaps.values())} delayed soldiers in Setup across {files} files')
    print('delay in ticks, first alive, count:', sorted(gaps.items()))
    if (lives, files, gaps) != (6588, 7, {(1, True): 2, (2, True): 2, (3, True): 2,
                                       (4, True): 3, (4, False): 1, (11, True): 2,
                                       (18, True): 1, (18, False): 9}):
        raise SystemExit('LifeInfo observations changed')


if __name__ == '__main__':
    main()
