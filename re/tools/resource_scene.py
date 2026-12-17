#!/usr/bin/env python3
"""Check Godot reference counts before ready, with two owners and after free.

Run inside a private loopback-only network namespace. Fixtures give original
load paths. Map these to locally extracted assets on the rebuilt side.
"""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

SCRIPT = r'''extends SceneTree

func snapshot(paths):
    var refs := []
    var ids := {}
    for path in paths:
        if not ResourceLoader.has_cached(path):
            refs.append(0)
            continue
        var value = ResourceLoader.load(path)
        refs.append(value.get_reference_count())
        ids[value.get_instance_id()] = true
    return [refs, ids.size()]

func _initialize():
    run.call_deferred()

func run():
    var groups = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("LIST")))
    for cls in groups:
        var paths = groups[cls]
        var rows = [snapshot(paths)]
        var first = ClassDB.instantiate(cls)
        rows.append(snapshot(paths))
        var second = ClassDB.instantiate(cls)
        rows.append(snapshot(paths))
        first.free()
        rows.append(snapshot(paths))
        second.free()
        rows.append(snapshot(paths))
        await process_frame
        rows.append(snapshot(paths))
        print("OWNERS ", cls, " ", JSON.stringify(rows))
    quit()
'''


def check(work, program, groups, label):
    entries = work / (label + '.json')
    entries.write_text(json.dumps(groups))
    probe = work / 'owners.gd'
    probe.write_text(SCRIPT)
    env = isolated_home(work / label)
    env['LIST'] = str(entries)
    run = subprocess.run([*program, '--headless', '--script', probe], cwd=work, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=40)
    if run.returncode or 'ERROR:' in run.stdout:
        raise RuntimeError(run.stdout[-2400:])
    results = {}
    for line in run.stdout.splitlines():
        if line.startswith('OWNERS '):
            _, cls, data = line.split(' ', 2)
            assert cls not in results
            result = json.loads(data)
            paths = groups[cls]
            n = len(paths)
            normalized = [path.replace('hats//', 'hats/') for path in paths]
            count = len(set(normalized))
            assert [row[1] for row in result] == [0, count, count, count, 0, 0], (label, cls, [row[1] for row in result])
            empty, one, both, again, free, frame = (row[0] for row in result)
            assert empty == free == frame == [0] * n
            assert one == again and len(both) == len(one) == n
            for i, path in enumerate(normalized):
                assert both[i] - one[i] == normalized.count(path), (label, cls, path, one[i], both[i])
            print(label, cls, n, 'references,', count, 'distinct cached resources')
            results[cls] = result
    assert results.keys() == groups.keys(), run.stdout[-600:]
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    setup, *textures = map(json.loads, (ROOT / 'fixtures/resource_truth.jsonl').read_text().splitlines())
    original = {'GraphwarSetupControl': setup['scenes'],
                'GraphwarRootNode': [row['path'] for row in textures]}
    client = dict(original, GraphwarRootNode=[
        'res://assets/' + path.removeprefix('res://').removesuffix('.svg') + '.ctex'
        for path in original['GraphwarRootNode']
    ])
    with pair(args.client) as (work, a, b):
        expected = check(work, a, original, 'original')
        actual = check(work, b, client, 'rebuild')
        assert actual == expected, 'absolute reference counts differ'


if __name__ == '__main__':
    main()
