#!/usr/bin/env python3
"""Measure one stationary target before and after its recorded LifeInfo.

Use an isolated 1920x1160 display. Capture uses Frida on Linux 2.0.60. Reading
PNGs in measure/check uses Pillow. Store only the ROI digests in fixtures.
For another local single-target recording supply --recording and --center X Y
to all three commands and pass its own measured TSV with --reference.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
import time

from curve_raster import fc, playback, region, render_rebuild
from removal_replays import read

REFERENCE = Path(fc.REPO) / 'fixtures/entity_raster_truth.tsv'
FROZEN = Path(fc.SNAPSHOT) / '1782640359'
FIELDS = 'sha256 entity visible tick return_rva x0 y0 x1 y1 rgb_sha256'.split()
TRACE = """
const base = Process.getModuleByName('libgraphwarrust.so').base;
let state = {tick:null, count:0, traces:[]};
const sprites = new Map();
Interceptor.attach(base.add(0x3d7380), {
  onEnter(args) { this.player = args[0]; },
  onLeave() { state.tick = this.player.add(0x58).readU32(); state.count++; }
});
[0x4bb6b0, 0x4bb0a0, 0x4b9e70].forEach((rva, i) => {
  Interceptor.attach(base.add(rva), {
    onEnter(args) { this.out = args[0]; this.eid = args[2].toUInt32(); },
    onLeave() {
      if (this.out.readU32()) {
        sprites.set(this.out.add(8).readPointer().toString(), [this.eid, i]);
      }
    }
  });
});
Interceptor.attach(base.add(0x8ab200), {
  onEnter(args) {
    const key = args[0].readPointer().toString();
    if (sprites.has(key)) {
      const [eid, layer] = sprites.get(key);
      const site = this.returnAddress.sub(base).toString();
      state.traces.push([state.tick, eid, layer, args[1].toUInt32() & 1, site]);
    }
  }
});
rpc.exports = {read() { return state; }};
"""


def subject(recording):
    events = list(read(recording))
    target, = {d['target_id'] for _, k, d in events if k == 'TargetInfo'}
    positions = {(d['pos_x'], d['pos_y']) for _, k, d in events
                 if k == 'PosInfo' and d['entity_id'] == target}
    if len(positions) != 1:
        raise ValueError('expected a stationary target')
    death, = {t for t, k, d in events if k == 'LifeInfo' and d['entity_id'] == target and not d['alive']}
    return target, death, events[-1][0]


def observations(data, target, death, end, visible):
    tick = data['tick']
    hits = [v for v in data['traces'] if v[1] == target]
    expected = '0x4b9798' if visible else '0x4b521b'
    if (not hits or any(layer != 0 for _, _, layer, _, _ in hits)
            or hits[-1][3:] != [int(visible), expected]
            or not (0 < tick < end and (tick < death) == visible)
            or not (0 < hits[-1][0] <= tick and (hits[-1][0] < death) == visible)):
        raise ValueError(f'Unexpected target visibility at tick {tick}: {hits}')
    return expected


def capture(out, recording):
    target, death, end = subject(recording)
    with playback(out, TRACE, recording) as (env, win, sample):
        for visible, goal in ((True, death - 70), (False, death + 58)):
            if sample()['tick'] < goal:
                fc.click(env, (148, 629), 0.2)
                deadline = time.monotonic() + 80
                while sample()['tick'] < goal:
                    if time.monotonic() > deadline:
                        raise ValueError('replay did not advance')
                    time.sleep(0.04)
                fc.click(env, (148, 629), 0.45)
            data = sample()
            time.sleep(0.3)
            again = sample()
            if (data['tick'] != again['tick'] or data['count'] >= again['count']
                    or data['traces'] != again['traces']):
                raise ValueError('replay did not settle')
            observations(data, target, death, end, visible)
            print(data['tick'], [v for v in data['traces'] if v[1] == target])
            fc.snap(env, win, str(out / f"{data['tick']}.png"))
            name = 'before' if visible else 'after'
            (out / f'{name}.json').write_text(json.dumps(data) + '\n')


def measure(out, recording, center):
    target, death, end = subject(recording)
    x, y = center
    region_box = x - 32, y - 32, x + 32, y + 32
    sha = hashlib.sha256(recording.read_bytes()).hexdigest()
    rows = []
    for name in ('before', 'after'):
        visible = name == 'before'
        data = json.loads((out / f'{name}.json').read_text())
        site = observations(data, target, death, end, visible)
        tick = data['tick']
        rgb = region(out / f'{tick}.png', region_box)
        rows.append([sha, target, int(visible), tick, site, *region_box, hashlib.sha256(rgb).hexdigest()])
    if rows[0][-1] == rows[1][-1]:
        raise ValueError('identical crops, verify center')
    writer = csv.writer(sys.stdout, delimiter='\t', lineterminator='\n')
    writer.writerow(FIELDS)
    writer.writerows(rows)


def check(out, recording, center, reference):
    target, death, end = subject(recording)
    x, y = center
    rect = x - 32, y - 32, x + 32, y + 32
    sha = hashlib.sha256(recording.read_bytes()).hexdigest()
    with reference.open(encoding='utf-8') as f:
        before, after = csv.DictReader(f, delimiter='\t')
    if not (int(before['tick']) < death <= int(after['tick']) < end
            and before['rgb_sha256'] != after['rgb_sha256']):
        raise ValueError('expected distinct pre/post target samples')
    cases = []
    for row, shown, site in ((before, True, '0x4b9798'), (after, False, '0x4b521b')):
        if (row['sha256'] != sha or int(row['entity']) != target or row['return_rva'] != site
                or int(row['visible']) != int(shown)
                or tuple(int(row[k]) for k in ('x0', 'y0', 'x1', 'y1')) != rect):
            raise ValueError('reference does not match this replay/region')
        cases.append((row['tick'], ('visible:' if shown else 'hidden:') + str(target)))
    render_rebuild(out, recording, cases)
    for row in (before, after):
        rgb = region(out / (row['tick'] + '.png'), rect)
        if hashlib.sha256(rgb).hexdigest() != row['rgb_sha256']:
            raise ValueError(f"target region differs at {row['tick']}")
        print(row['tick'], rect, 'RGB equal')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('capture', 'measure', 'check'))
    p.add_argument('directory', type=Path)
    p.add_argument('--recording', type=Path, default=FROZEN)
    p.add_argument('--reference', type=Path, default=REFERENCE)
    p.add_argument('--center', type=int, nargs=2, default=(1068, 540))
    args = p.parse_args()
    out = args.directory.resolve()
    out.mkdir(parents=True, exist_ok=True)
    recording = args.recording.resolve()
    x, y = args.center
    if not (32 <= x <= 1920 - 32 and 32 <= y <= 1160 - 32):
        p.error('target region must fit inside 1920x1160')
    if args.mode == 'capture':
        capture(out, recording)
    elif args.mode == 'measure':
        measure(out, recording, args.center)
    else:
        check(out, recording, args.center, args.reference)
