#!/usr/bin/env python3
"""Run the original Linux remote dispatcher on replay FunctionPoints inputs.

Each projection uses the most recent team, mode and function for the owner.
This isolates the point calculation. It does not execute a whole replay.
--point-bytes writes the concatenated native point vectors only to stdout.
"""
import ctypes as ct
import json
import sys
import zlib
from collections import Counter

from event_codec_oracle import REPLAYS, replay
from linux_oracle import ROOT, fixture_mode, jsonl
from math_function_native import Math

OUT = ROOT / 'fixtures/replay_function_truth.jsonl'
HIGH = 1 << 63
Ptr, Word = ct.c_void_p, ct.c_size_t
Event = Word * 9


def word(addr):
    return Word.from_address(addr).value


class Client:
    def __init__(self, *, libm231=None):
        # Check platform and the pinned ELF digest before using any RVAs.
        if not __debug__:
            raise RuntimeError('oracle requires Python assertions')
        self.image = Math(libm231=libm231)
        base = self.image.base
        assert word(base + 0x9bafb0) == base + 0x5041b0
        assert word(base + 0x9bac98) == base + 0x3c2530
        new = ct.CFUNCTYPE(None, Ptr, Ptr, Ptr)(base + 0x517690)
        self.decode = ct.CFUNCTYPE(None, Ptr, Ptr, Word)(base + 0x5041b0)
        self.dispatch = ct.CFUNCTYPE(None, Ptr, Ptr, Ptr)(base + 0x3e2830)
        self.pump = ct.CFUNCTYPE(None, Ptr)(base + 0x3d3630)
        get = ct.CFUNCTYPE(Ptr, Ptr)(base + 0x46bb90)
        # Keep one offline client and one acquired Rc alive for this process.
        # No socket or worker. Each case overwrites all sampler inputs.
        self.client = (Word * 9)()
        new(self.client, (Word * 8)(), None)
        queue, modules = self.client[0], self.client[8]
        assert queue == self.client[1] and word(queue) == 24 and word(modules) == 1
        functions = get(modules + 24)
        assert functions and word(functions) == 2 and word(functions + 24) == functions
        self.table = word(functions + 48) + 24

    def decode_event(self, data, tag):
        event = Event()
        self.decode(event, data, len(data))
        assert event[0] == HIGH + tag
        return event

    def send(self, event):
        self.dispatch(event, self.client, ct.byref(self.client, 64))
        self.pump(ct.byref(self.client, 8))
        queue = self.client[0]
        assert word(queue + 48) == word(queue + 72) == 0

    def points(self, sid):
        assert ct.c_uint32.from_address(self.table - 8).value == 0
        ctrl, mask = word(self.table), word(self.table + 8)
        assert mask < 65536
        for i, b in enumerate(ct.string_at(ctrl, mask + 1)):
            if b >= 128:
                continue
            item = ctrl - 120 * (i + 1)
            if ct.c_uint32.from_address(item).value == sid:
                cap = word(item + 80)
                if cap == HIGH:
                    return None
                n = word(item + 96)
                assert n <= cap and n <= 20001
                return ct.string_at(word(item + 88), n * 16) if n else b''
        raise AssertionError(sid)

    def sample(self, team, mode, info, data, sid, end):
        for raw, tag in ((team, 24), (mode, 46), (info, 35)):
            self.send(self.decode_event(raw, tag))
        assert self.points(sid) is None
        event = self.decode_event(data, 37)
        assert event[4] & 0xffffffff == sid
        actual_end = ct.c_double.from_address(ct.addressof(event) + 24).value
        self.send(event)
        pts = self.points(sid)
        assert pts is not None
        if actual_end == end:
            return pts, None

        # Control only. Replace just the decoded end_x (+24) with the nearest
        # f64 to the JSON literal. All other inputs and the dispatcher are unchanged.
        control = self.decode_event(data, 37)
        ct.c_double.from_address(ct.addressof(control) + 24).value = end
        self.send(control)
        reference = self.points(sid)
        assert reference is not None
        n = min(len(reference), len(pts))
        assert pts[:n] == reference[:n]
        return pts, len(reference) // 16


def density(image):
    """Direct sampler control for guide section 6.3, without clip or collisions."""
    calc = ct.CFUNCTYPE(None, Ptr, Ptr, ct.c_uint32, ct.c_uint32,
                        ct.c_double, ct.c_double, ct.c_double)(image.base + 0x3c2530)
    vec = Word * 3
    text = image.alloc(1, 1)
    ct.memmove(text, b'0', 1)
    tokens = vec()
    image.new(tokens, vec(1, text, 1))
    assert tokens[0] >= tokens[2] == 1
    try:
        for step in (0.01, 0.5):
            out = vec()
            calc(out, tokens, 0, 0, -25., 0., step)
            cap, data, n = out
            try:
                assert 2 <= n <= cap and n <= 20001
                coords = (ct.c_double * (n * 2)).from_address(data)
                xs = coords[::2]
                assert xs[0] == -25. and not any(coords[1::2])
                print('step', step, 'points', n, 'first unit', sum(x <= -24. for x in xs),
                      'second', xs[1], 'last', xs[-1])
            finally:
                image.dealloc(data, cap * 16, 8)
    finally:
        image.dealloc(tokens[1], tokens[0] * 16, 8)


def projections(path):
    teams, info = {}, {}
    mode = None
    for i, raw in enumerate(replay(path)):
        (name, fields), = json.loads(raw).items()
        if name == 'TeamInfo':
            teams[fields['entity_id']] = (i, raw)
        elif name in ('EntityRemoved', 'RemoveTeam'):
            teams.pop(fields['entity_id'], None)
        elif name == 'FunctionModeInfo':
            mode = i, raw
        elif name == 'FunctionInfo':
            info[fields['owner_id']] = (i, raw)
        elif name == 'FunctionPoints':
            sid = fields['owner_id']
            yield teams[sid], mode, info[sid], (i, raw), sid, fields['end_x']


def main():
    stream = sys.argv[1:] == ['--point-bytes']
    write = False if stream else fixture_mode(__doc__)
    client = Client()
    rows, modes, delta = [], Counter(), Counter()
    total = 0
    for path in sorted(REPLAYS.iterdir()):
        if path.name in ('MANIFEST.tsv', 'SHA256SUMS') or not path.is_file():
            continue
        paths = []
        for team, mode, info, points, sid, end in projections(path):
            raw, ctrl = client.sample(team[1], mode[1], info[1], points[1], sid, end)
            n = len(raw) // 16
            if stream:
                sys.stdout.buffer.write(raw)
            paths.append([team[0], mode[0], info[0], points[0], n, zlib.crc32(raw), ctrl])
            total += n
            modes[json.loads(mode[1])['FunctionModeInfo']['function_mode']] += 1
            if ctrl is not None:
                delta[(json.loads(team[1])['TeamInfo']['team'], n - ctrl)] += 1
        rows.append(dict(replay=path.name, paths=paths))
    if not stream:
        jsonl(OUT, rows, write)
        density(client.image)
        print(sum(modes.values()), 'paths', dict(modes), total, 'points', dict(delta))


if __name__ == '__main__':
    main()
