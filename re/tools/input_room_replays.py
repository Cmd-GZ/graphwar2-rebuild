#!/usr/bin/env python3
"""Match FunctionFire to the last waiting text and the next calculation in frozen replays.

Compare the raw 'function' field. Never infer typing from repeated identical
payloads or attribute a CalculatingResults fire to a manual submission.
Store zero-based event offsets and ticks only, with no names or expressions.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from removal_replays import ROOT, attrib, read

OUT = ROOT / 'fixtures/input_room_replays.tsv'
WAIT = 'WaitingForFunctions'
CALC = 'CalculatingResults'


def turns(path):
    mode = state = None
    latest, fired = {}, {}
    for n, (tick, kind, data) in enumerate(read(path)):
        if kind == 'TurnModeInfo':
            mode = data['turn_mode']
        elif kind == 'GameStateInfo':
            state = data['game_state']
            if state not in (CALC, 'SynchronizingResults', 'ExecutingResults'):
                yield from fired.values()
                latest, fired = {}, {}
        elif kind == 'FunctionFire':
            sid = data['soldier_id']
            if sid in fired or sid not in latest or state not in (WAIT, CALC):
                raise ValueError(f'{path.name}:{n}: ambiguous fire for {sid}')
            fired[sid] = dict(file=path.name, mode=mode, state=state, soldier=sid, fire=n, tick=tick,
                              before=latest[sid], edits=[])
        elif kind == 'FunctionInfo':
            sid = data['owner_id']
            row = n, tick, data['function']
            if state == WAIT:
                latest[sid] = row
                if sid in fired:
                    fired[sid]['edits'].append(row)
            elif state == CALC and sid in fired:
                if 'final' in fired[sid]:
                    raise ValueError(f'{path.name}:{n}: multiple calculation texts for {sid}')
                fired[sid]['final'] = row
    yield from fired.values()


def scan(snapshot):
    stats = Counter()
    changes = []
    changed_files = set()
    for path in sorted(snapshot.iterdir()):
        if not path.name.isdecimal():
            continue
        stats['replays'] += 1
        for row in turns(path):
            stats['all_fires'] += 1
            if row['mode'] != 'SimultaneousTurns':
                continue
            stats['sim_fires'] += 1
            if 'final' not in row:
                stats['no_calculation_text'] += 1
                continue
            last = (row['edits'] or [row['before']])[-1]
            if row['final'][2] != last[2]:
                raise ValueError(f'{path.name}:{row["fire"]}: calculation differs from last waiting update')
            if row['state'] == CALC:
                stats['fire_during_calculation'] += 1
                continue
            stats['waiting_pairs'] += 1
            if not row['edits']:
                continue
            stats['post_fire_updates'] += 1
            if all(e[2] == row['before'][2] for e in row['edits']):
                continue
            stats['changed_at_least_once'] += 1
            if last[2] == row['before'][2]:
                result = 'restored'
            else:
                stats['changed_at_calculation'] += 1
                changed_files.add(path.name)
                result = 'changed' if last[2] else 'cleared'
            stats[result] += 1
            changes.append((path.name, row['soldier'], row['before'][0], row['fire'], row['tick'],
                            len(row['edits']), last[0], last[1], row['final'][0], result))
    stats['changed_at_calculation_files'] = len(changed_files)
    text = '# ' + json.dumps(stats, sort_keys=True) + '\n'
    text += 'file\tsoldier\tbefore\tfire\tfire_tick\tupdates\tlast\tlast_tick\tcalculated\tresult\n'
    return text + ''.join('\t'.join(map(str, row)) + '\n' for row in changes)


def check_notifications(snapshot):
    """Compare the CLI's chronological records with the separate per-turn audit."""
    from parse_replay import fired_functions, load

    stats = Counter()
    for path in sorted(snapshot.iterdir()):
        if not path.name.isdecimal():
            continue
        expected = sorted(turns(path), key=lambda row: row['fire'])
        report = fired_functions(load(path))
        for row, record in zip(expected, report, strict=True):
            _, info_tick, text = row['before']
            if record != dict(tick=row['tick'], info_tick=info_tick, soldier_id=row['soldier'],
                              owner_id=row['soldier'], function=text):
                raise ValueError(f'{path.name}:{row["fire"]}: notification or input mismatch')
            stats['notifications'] += 1
            stats['empty'] += text == ''
            stats['different_ticks'] += info_tick != row['tick']
            stats['during_calculation'] += row['state'] == CALC
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    guard = json.loads((ROOT / 'fixtures/guardrails.json').read_text())
    if attrib.check_corpus(guard, args.snapshot):
        raise SystemExit('Unexpected snapshot')
    text = scan(args.snapshot)
    print(text.splitlines()[0])
    if args.write:
        OUT.write_text(text)
    elif OUT.read_text() != text:
        raise SystemExit(f'{OUT.name}: unexpected change in post-submit edits')
    else:
        print('FunctionFire', dict(check_notifications(args.snapshot)))


if __name__ == '__main__':
    main()
