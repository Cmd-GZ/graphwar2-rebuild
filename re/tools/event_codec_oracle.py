#!/usr/bin/env python3
"""Run GraphwarEvent::deserialize then ::serialize on the pinned Linux ELF.

Inputs are the original JSON slices, never a parsed and re-serialized copy.
Each record is an exact sparse edit list against the corresponding capture.
The unmodified frames are part of the comparison as well.
"""
import functools
import gzip
import hashlib
import json
import re
from collections import Counter

from linux_oracle import LinuxOracle, ROOT, REPO_ROOT, fixture_mode, jsonl

DIR = ROOT / 'fixtures'
REPLAYS = REPO_ROOT / '.reference/replays/gw2-replays-snapshot/replays'
OUT = DIR / 'event_codec_truth.jsonl'
FLOAT = re.compile(rb'"(pos_x|pos_y|radius|start_x|start_y|end_x)":(-?[0-9.eE+-]+)')


class Codec(LinuxOracle):
    def __init__(self):
        super().__init__()
        assert self.rq(0x9bafb0) == 0x5041b0 and self.rq(0x9bafb8) == 0x504500
        self.input = self.alloc(65536)
        self.event_ptr = self.alloc(72)
        self.result = self.alloc(24)

    @functools.lru_cache(maxsize=None)
    def decode_encode(self, original):
        assert 0 < len(original) < 65536
        self.wr(self.input, original)
        self.invoke(0x5041b0, self.event_ptr, self.input, len(original))
        # GameInfo uses its String capacity at +0. Err is the extra niche.
        assert self.rq(self.event_ptr) < (1 << 63) + 74, original[:80]
        self.invoke(0x504500, self.result, self.event_ptr)
        n = self.rq(self.result + 16)
        assert 0 < n <= self.rq(self.result) < 65536
        return self.rd(self.rq(self.result + 8), n)


def capture(name):
    for line in (DIR / name).read_text().splitlines():
        row = json.loads(line)
        if 'hex' in row:
            yield bytes.fromhex(row['hex'])


def replay(path):
    with gzip.open(path, 'rb') as f:
        for line in f:
            if line.strip():
                assert line.startswith(b'{"event":') and b',"tick":' in line
                yield line[9:].rsplit(b',"tick":', 1)[0]


def edits(before, after):
    # Check actual bytes including field order, signs, and every untouched byte.
    old = list(FLOAT.finditer(before))
    new = list(FLOAT.finditer(after))
    assert old and len(old) == len(new), (before, after)
    patches = []
    check = bytearray(before)
    for a, b in reversed(list(zip(old, new))):
        assert a[1] == b[1]
        if a[2] != b[2]:
            patches.append([a.start(2), len(a[2]), b[2].decode()])
            check[a.start(2):a.end(2)] = b[2]
    assert check == after, (before, after)
    return patches


def run(codec, name, source):
    src = hashlib.sha256()
    dst = hashlib.sha256()
    count = 0
    diff = []
    kinds = Counter()
    for i, raw in enumerate(source):
        out = codec.decode_encode(raw)
        src.update(raw + b'\n')
        dst.update(out + b'\n')
        count += 1
        if raw != out:
            diff.append([i, edits(raw, out)])
            kinds[next(iter(json.loads(raw)))] += 1
    return dict(source=name, count=count, input=src.hexdigest(), output=dst.hexdigest(),
                kinds=dict(sorted(kinds.items())), changed=diff)


def main():
    write = fixture_mode(__doc__)
    codec = Codec()
    rows = []
    for name in ('protocol_live_frames.jsonl', 'replay_event_frames.jsonl'):
        rows.append(run(codec, name, capture(name)))
        print(name, rows[-1]['count'], rows[-1]['kinds'], flush=True)
    for path in sorted(REPLAYS.iterdir()):
        if path.name not in ('SHA256SUMS', 'MANIFEST.tsv') and path.is_file():
            rows.append(run(codec, path.name, replay(path)))
    assert len(rows) == 403 and sum(r['count'] for r in rows[2:]) == 103183
    print('replays', sum(r['count'] for r in rows[2:]), 'changed',
          sum(len(r['changed']) for r in rows[2:]), 'distinct slices',
          codec.decode_encode.cache_info().currsize)
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
