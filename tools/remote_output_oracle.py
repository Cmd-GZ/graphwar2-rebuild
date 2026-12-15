#!/usr/bin/env python3
"""Execute both default arms and ConnectionRemoved including the original formatters.

Only the clock, stdout, synthetic event drop and game-state access are replaced.
All events are created locally. No sockets, user files or live diagnostics are read.
"""
import csv
import struct

from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl

BASE = 1 << 63
OUT = ROOT / 'fixtures/remote_output_truth.jsonl'


class Output(LinuxOracle):
    def __init__(self, *, synthetic=True):
        super().__init__()
        clock, = [k for k, name in self.imports.items() if name == 'clock_gettime']
        del self.imports[clock]
        self.hook(clock, self.clock)
        self.hook(0x906630, self.capture)
        if synthetic:
            self.hook(0x3e6830, lambda _: None)  # synthetic events only contain the tag
        self.box = self.rc(512)
        self.wq(self.box + 0xc0, BASE)
        self.hook(0x46c7c0, self.get_gsm)
        self.hook(0x4780c0, self.disconnect)
        self.visits = []
        self.lines = []
        for pc in (0x47f4d0, 0x461ca0, 0x3e7880, 0x4dc3f0, 0x3d0c60):
            self.trace(pc, lambda uc, address: self.visits.append(address))

    def clock(self, uc):
        assert uc.reg_read(DI) == 0
        self.wr(uc.reg_read(SI), struct.pack('<QQ', 1767225600, 123000000))
        return 0

    def get_gsm(self, _):
        self.wq(self.box, self.rq(self.box) + 1)
        return self.box

    def disconnect(self, uc):
        assert uc.reg_read(SI) == 7 and uc.reg_read(DI) == self.box + 24
        self.visits.append('disconnect')

    def capture(self, uc):
        # Copy the live stack arguments. Format them after the handler returns, so the
        # outer formatter can run in the same VM without nesting emu_start calls.
        template, args = uc.reg_read(DI), uc.reg_read(SI)
        time, utc, msg, display = struct.unpack('<4Q', self.rd(args, 32))
        assert (utc, display) == (0x4dc3f0, 0x3d0c60)
        cap, buf, size = struct.unpack('<3Q', self.rd(msg, 24))
        assert 0 < size <= cap <= 4096
        data = self.alloc(72 + size)
        self.wr(data, struct.pack('<4Q', data + 32, utc, data + 48, display))
        self.wr(data + 32, self.rd(time, 12))
        self.wr(data + 48, struct.pack('<3Q', cap, data + 72, size))
        self.wr(data + 72, self.rd(buf, size))
        self.lines.append((template, data))

    def run(self, upstream, raw, reason=None):
        removed = raw == BASE + 6
        self.visits.clear()
        event = self.alloc(72)
        self.wr(event, struct.pack('<Q', raw) + bytes(64))
        if removed:
            assert not upstream
            if reason is None:
                self.wq(event + 8, BASE)
            else:
                raw_text = reason.encode()
                data = self.alloc(len(raw_text) + 1)
                self.wr(data, raw_text + b'\0')
                self.wr(event + 8, struct.pack('<3Q', len(raw_text), data, len(raw_text)))
        if upstream:
            self.invoke(0x3dee00, 10, event, 0, 0, 0)
        else:
            self.invoke(0x3e2830, event, 0, 0)
        assert (self.rq(self.box), self.rq(self.box + 16)) == (8, 0)
        (template, args), = self.lines
        self.lines.clear()
        out = self.alloc(24)
        self.invoke(0x91ded0, out, template, args)
        expected = ['disconnect', 0x3e7880] if removed else [0x47f4d0, 0x461ca0]
        assert self.visits == expected + [0x4dc3f0, 0x3d0c60], self.visits
        cap, buf, size = struct.unpack('<3Q', self.rd(out, 24))
        assert 0 < size <= cap <= 4096
        line = self.rd(buf, size).decode()
        assert line.endswith('\n') and line.count('\n') == 1
        return dict(upstream=upstream, tag=(raw ^ BASE) if raw & BASE else 62,
                    raw=f'{raw:016x}', reason=reason, line=line)


def records():
    vm = Output()
    with (ROOT / 'fixtures/remote_dispatch_entries.tsv').open() as src:
        entries = csv.DictReader((s for s in src if not s.startswith('#')), delimiter='\t')
        defaults = [(r['direction'] == 'client_to_server', int(r['tag']))
                    for r in entries if r['route'] == 'diagnostic-default']
    assert len(set(defaults)) == len(defaults) == 82 and sum(up for up, _ in defaults) == 49
    for up, tag in defaults:
        row = vm.run(up, BASE | tag)
        yield row
        if tag == 62:
            for niche in (0, 1, BASE - 1):
                other = vm.run(up, niche)
                assert row['line'] == other['line']
                yield other
    for reason in (None, '', 'Incompatible version.', 'You have been kicked.',
                   '测试 🎲', 'line 1\n"line 2"\\\t\r', 'a\x00b\u200bc'):
        yield vm.run(False, BASE + 6, reason)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(records()), write)
