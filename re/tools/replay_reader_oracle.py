#!/usr/bin/env python3
"""Run the original directory refresh, load_game, and save_game on its Vec.

Supply only the Godot directory/files, GString and packed array boundary
and a fixed clock. Retain the original decompressor, UTF-8 check, serde
visitor, line loop, event serialization and gzip compressor.
"""
import argparse
import gzip
import json
import struct
import sys
import zlib

from bit_exact_attrib import require_snapshot
from game_recorder_oracle import Recorder, DI, DX, SI
from linux_oracle import LinuxOracle, ROOT, REPO_ROOT, jsonl

OUT = ROOT / 'fixtures/replay_reader_truth.jsonl'
SNAPSHOT = REPO_ROOT / '.reference/replays/gw2-replays-snapshot/replays'


class Directory(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.reader = self.alloc(24)
        self.wr(self.reader, struct.pack('<3Q', 0, 8, 0))
        self.buf = self.alloc(256)
        gd = self.rq(0x9ba6b0)
        self.wr(gd + 0x14f0, b'\1')
        clone, free = self.alloc(8), self.alloc(8)
        self.wq(gd + 0x11d8, clone)
        self.wq(gd + 0x11e0, free)
        self.hook(clone, self.clone)
        self.hook(free, lambda u: 0)
        self.hook(0x3e9e80, self.listing)
        for slot, action in {
                0x9baf58: lambda u: int(not self.names), 0x9ba818: lambda u: 0,
                0x9baf60: lambda u: self.buf, 0x9baf68: lambda u: self.buf,
                0x9ba970: lambda u: len(self.names), 0x9baf70: lambda u: 0,
                0x9ba8e8: self.display}.items():
            self.hook(self.rq(slot), action)

    def listing(self, uc):
        assert self.rd(uc.reg_read(SI), uc.reg_read(DX)) == b'user://replays/'
        return uc.reg_read(DI)

    def clone(self, uc):
        self.wq(uc.reg_read(DI), self.rq(self.rq(uc.reg_read(SI))))
        return 0

    def display(self, uc):
        dest, i = self.rq(uc.reg_read(SI)), self.rq(uc.reg_read(DI))
        raw = self.names[i - 1].encode()
        if raw:
            text = self.alloc(len(raw))
            self.wr(text, raw)
            self.wr(dest, struct.pack('<3Q', len(raw), text, len(raw)))
        return 0

    def probe(self):
        for names in [[], ['b', '', '01', '中', 'a', 'b'], ['1799999999'], []]:
            self.names = names
            for i in range(len(names)):
                self.wq(self.buf + i * 8, i + 1)
            self.invoke_sparse(0x3d76f0, self.reader)
            cap, p, n = struct.unpack('<3Q', self.rd(self.reader, 24))
            assert n == cap == len(names)
            result = []
            for i in range(n):
                _, ptr, size = struct.unpack('<3Q', self.rd(p + 24 * i, 24))
                result.append(self.rd(ptr, size).decode() if size else '')
            yield dict(names=names, result=result)


class Reader(Recorder):
    def __init__(self):
        super().__init__()
        self.buf = self.alloc(256 * 1024)
        self.dest = self.alloc(24)
        self.reader = self.alloc(24)
        self.wr(self.reader, struct.pack('<3Q', 0, 8, 0))
        self.file_name = self.alloc(24)
        self.chars = self.alloc(64)
        for slot, action in {
                0x9baf78: self.get_buffer, 0x9ba918: lambda u: int(not self.data_len),
                0x9ba818: lambda u: 0, 0x9ba960: lambda u: self.buf,
                0x9ba968: lambda u: self.buf, 0x9ba970: lambda u: self.data_len}.items():
            self.hook(self.rq(slot), action)
        self.base = self.heap_ptr
        for addr in (0x3d7950, 0x507f90, 0x37bc10, 0x3d0c80, 0x3d5740):
            assert addr not in self.hook_funcs

    def open(self, uc):
        if uc.reg_read(DX) == 2:
            return super().open(uc)
        p = uc.reg_read(SI)
        assert uc.reg_read(DX) == 1
        assert self.rd(self.rq(p + 8), self.rq(p + 16)) == b'user://replays/' + self.name
        out = uc.reg_read(DI)
        self.wr(out, struct.pack('<3Q', int(self.open_ok), 0, 0))
        return out

    def get_buffer(self, uc):
        assert self.open_ok and uc.reg_read(DX) == 10000000
        out = uc.reg_read(DI)
        self.wr(out, bytes(16))
        self.read_count += 1
        return out

    def load(self, name, data, open_ok=True):
        # Each read moves its Vec to the writer. Clear the now-empty Vec
        # before reclaiming scratch allocations in this monotonic test heap.
        self.heap_ptr = self.base
        self.wr(self.me + 24, struct.pack('<3Q', 0, 8, 0))
        self.name = name.encode()
        self.open_ok = open_ok
        self.data_len = len(data)
        self.read_count = 0
        assert 0 < len(self.name) <= 64 and self.data_len <= 256 * 1024
        self.wr(self.chars, self.name)
        self.wr(self.file_name, struct.pack('<3Q', len(self.name), self.chars, len(self.name)))
        if data:
            self.wr(self.buf, data)
        self.invoke_sparse(0x3d7950, self.dest, self.reader, self.file_name)
        assert self.read_count == int(open_ok)
        cap, _, n = struct.unpack('<3Q', self.rd(self.dest, 24))
        assert n <= cap < 100000
        return self.dest, n

    def through(self, name, data, open_ok=True):
        dest, n = self.load(name, data, open_ok)
        self.wr(self.me + 24, self.rd(dest, 24))
        result = self.record('root_a')
        assert result['plain'].count('\n') == n
        return result['plain'], self.files.pop()


def samples():
    a = '{"event":{"Tick":{"current_tick":5}},"tick":99}'
    b = '{"event":{"GameStateInfo":{"game_state":"Setup"}},"tick":3}'
    c = '{"event":{"NameInfo":{"entity_id":4,"name":"雪\\n人"}},"tick":0}'
    for tag, text in [
            ('mixed', '\n'.join([a, '', '[', b, '{}', '{"event":{"NoSuchEvent":{}},"tick":4}', c])),
            ('crlf', '\r\n'.join([b, a, a, '  ' + c + '  ', ''])),
            ('utf8', a + '\n\x00\n' + b),
            ('reverse', '{"tick":1,"event":{"TickRequest":{}}}'),
            ('nested', '{"event":{"Tick":{"tick":1,"current_tick":9}},"tick":123}'),
            ('boundary', '\n'.join(a.replace('99', t) for t in
                                   ('-1', '1.0', 'true', '"4"', 'null', '4294967295',
                                    '4294967296', '18446744073709551616', '0'))),
            ('shape', '\n'.join(['[{"TickRequest":[]},5]', a[:-1] + ',"extra":5}',
                                 a[:-1] + ',"tick":3}', a.replace(',"tick":99', ''),
                                 a + b, a + 'garbage', 'null', b])),
            ('all', '\n'.join('{"event":' + json.loads(row)['event'] + ',"tick":17}'
                              for row in (OUT.parent / 'event_layout_truth.jsonl').read_text().splitlines())),
            ('empty', '')]:
        yield tag, text, 'gzip'
    for mode in ('plain', 'bad_utf8', 'missing', 'truncated', 'crc', 'multi', 'garbage', 'zero'):
        yield mode, a, mode


def fixture_data(text, mode):
    raw = text.encode()
    data = gzip.compress(raw, mtime=0)
    if mode == 'plain':
        return raw
    if mode == 'bad_utf8':
        return gzip.compress(raw + b'\n\xff\n' + raw, mtime=0)
    if mode == 'truncated':
        return data[:-4]
    if mode == 'crc':
        return data[:-8] + bytes([data[-8] ^ 1]) + data[-7:]
    if mode == 'multi':
        return data + data
    if mode == 'garbage':
        return data + b'unused'
    if mode == 'zero':
        return b''
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group(required=True)
    for flag in ('--write', '--check', '--gzip-bytes'):
        args.add_argument(flag, action='store_true')
    opts = parser.parse_args()
    if not __debug__:
        parser.error("Replay verification requires assertions, run without -O")
    require_snapshot(SNAPSHOT)
    rows = list(Directory().probe())
    driver = Reader()
    if not opts.gzip_bytes:
        for tag, text, mode in samples():
            plain, _ = driver.through(tag, fixture_data(text, mode), mode != 'missing')
            rows.append(dict(case=tag, text=text, mode=mode, plain=plain))
    files = sorted(p for p in SNAPSHOT.iterdir() if p.name.isdigit())
    assert len(files) == 401
    input_bytes = plain_bytes = nonempty = opening = ending = 0
    for path in files:
        data = path.read_bytes()
        plain, packed = driver.through(path.name, data)
        if opts.gzip_bytes:
            sys.stdout.buffer.write(packed)
            continue
        raw = gzip.decompress(data)
        input_bytes += len(data)
        plain_bytes += len(raw)
        old = raw.decode().splitlines()
        if old:
            nonempty += 1
            first, last = json.loads(old[0]), json.loads(old[-1])
            opening += first == dict(tick=1, event={'GameStateInfo': {'game_state': 'Connecting'}})
            ending += last['event'] == {'GameStateInfo': {'game_state': 'EndingGame'}}
        new = plain.splitlines()
        assert len(old) == len(new)
        rows.append(dict(replay=path.name, count=len(new),
                         changed=sum(x != y for x, y in zip(old, new, strict=True)),
                         size=len(packed), crc=zlib.crc32(packed), exact=data == packed))
    if opts.gzip_bytes:
        return
    jsonl(OUT, rows, opts.write)
    print(input_bytes, 'compressed input bytes,', plain_bytes, 'plain bytes,',
          nonempty, 'nonempty,', opening, 'start with Connecting at tick 1,',
          ending, 'end with EndingGame')
    print(len(files), 'replays,', sum(r.get('count', 0) for r in rows), 'events,',
          sum(r.get('changed', 0) for r in rows), 'changed lines,',
          sum(r.get('exact', False) for r in rows), 'identical gzip files,',
          sum(r.get('size', 0) for r in rows), 'output bytes')


if __name__ == '__main__':
    main()
