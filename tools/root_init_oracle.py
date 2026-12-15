#!/usr/bin/env python3
"""Execute the Linux INode::init body with the original nested constructors.

No files, operating system environment, network, or real engine objects are used.
The profile and argv probes share a single emulated ELF via cooperative init.
"""
import struct

from linux_oracle import ROOT, fixture_mode, jsonl
from logger_oracle import Logger
from player_config_oracle import Oracle as Profile
from resource_oracle import texture_records
from root_args_oracle import Arguments, CASES, DI, SI, DX

OUT = ROOT / 'fixtures/root_init_truth.jsonl'
INIT = 0x3a22f0
CTORS = {
    0x416350: 'player_config', 0x4166b0: 'load', 0x3b5390: 'user_args',
    0x44dd60: 'logger', 0x3b6c70: 'set_global_logger', 0x515b30: 'backend',
    0x4ad380: 'levels', 0x4c9190: 'textures',
}


class Root(Arguments, Profile):
    def __init__(self, args, file_text, env, busy=False):
        super().__init__(['Graphwar.x86_64', *args])
        self.file_text = file_text
        self.env = env
        self.logger = Logger(False, self)
        self.logger.addresses, self.logger.busy = [], busy
        self.seed = 12345
        self.tls = self.alloc(24)
        self.wr(self.tls, struct.pack('<3Q', self.seed, 45678, 1))
        self.hook(0x94ecd0, lambda _: self.tls)
        self.log_slot = self.alloc(16)
        self.wr(self.log_slot, bytes(16))
        assert self.rq(0x955d98) == 0x45e320
        self.hook(0x45e320, lambda _: self.log_slot)
        self.paths = []
        self.hook(0x4b1c80, self.load_texture)
        self.calls = []
        for pc in CTORS:
            self.trace(pc, lambda _, addr: self.calls.append(CTORS[addr]))

    def before_logger(self, uc, _):
        self.capture_config(uc)

    def load_texture(self, uc):
        size = uc.reg_read(SI)
        assert 0 < size <= 128
        self.paths.append(self.rd(uc.reg_read(DI), size).decode())
        uc.reg_write(DX, 0x2000 + len(self.paths))
        return 0x1000 + len(self.paths)

    def run(self, fill=0xa5):
        p = self.alloc(0x1720)
        self.wr(p, bytes([fill]) * 0x1720)
        base = self.alloc(24)
        self.wr(base, struct.pack('<3Q', 31, 32, 33))
        assert self.invoke_sparse(INIT, p, base) == p
        assert self.rd(p + 0x1706, 26) == bytes([fill]) * 26
        assert self.rd(p + 0x1620, 24) == self.rd(base, 24)
        assert self.calls == list(CTORS.values()) and self.read_opens == 1
        assert self.closes == int(self.file_text is not None) and self.write_opens == 0

        def shared(ptr, size, refs=1):
            assert self.sizes[ptr] == size + 24
            assert struct.unpack('<3Q', self.rd(ptr, 24)) == (refs, 1, 0)
            return ptr + 24

        def table(obj, count, ordinal):
            assert struct.unpack('<3Q', self.rd(obj + 24, 24)) == (count, self.seed + ordinal, 45678)

        b = shared(self.rq(p + 0x1668), 608)
        self.p = shared(self.rq(p + 0x16a8), 176, 2)
        assert self.rq(b + 0x1d0) == self.p - 24
        assert self.rq(self.log_slot + 8) == self.rq(p + 0x16b0)
        log = shared(self.rq(p + 0x16b0), 160, 2)
        assert struct.unpack('<3Q', self.rd(log, 24)) == (0, 8, 0)
        assert self.rd(p + 0x16b8, 64) == bytes(64)
        table(p + 0x1638, 0, 0)
        table(shared(self.rq(b + 0x1d8), 48), 0, 1)
        table(p + 0x1670, 21, 2)
        textures = shared(self.rq(p + 0x16a0), 672)
        records = texture_records(self, textures, self.paths, self.seed + 3)
        assert self.rq(self.tls) == self.seed + 15
        assert [self.rq(b + i) for i in (0, 0x60, 0x110, 0x1e0, 0x228)] == [
            2, 4, 0x8000000000000001, 0, 0]
        assert self.u16(p + 0x16f8) in (0, 1)
        fields = dict(
            server_port=self.u16(p + 0x16fa) if self.u16(p + 0x16f8) else None,
            broadcast_port=self.u16(p + 0x1700),
            broker_address=self.socket(self.u16(p + 0x15e0), p + 0x15e2),
            crash_report_address=self.socket(self.u16(p + 0x1600), p + 0x1602),
        )
        for key, value in fields.items():
            assert self.row['config'][key] == value
        assert self.logger.addresses[0] == f"0.0.0.0:{self.row['config']['logger_port']}"
        assert self.u32(p + 0x15d8) == 1_000_000_000
        return dict(argv=self.row['argv'], file=self.file_text, env=self.env, calls=self.calls,
                    config=self.row['config'], addresses=self.logger.addresses,
                    profile=self.state(), profile_refs=self.rq(self.p - 24), logger_refs=self.rq(log - 24),
                    text=self.read_string(b + 0xe0), room=self.read_string(b + 0xf8),
                    screens=self.rq(p + 0x1650), levels=self.rq(p + 0x1688), textures=len(records),
                    flags=list(self.rd(p + 0x1702, 4)))


def rows():
    cases = (
        ('defaults', None, {}, False),
        ('both_forms', 'name:  测试名  \nskin: white\nface: one\na: x\nhat: h\nmuted: true\n', {}, False),
        ('reverse', 'name: \nmuted: strange\nskin: purple\n', {'USER': 'linux'}, True),
        ('bad_addresses', None, {'USERNAME': 'name', 'USER': 'other'}, False),
        ('bad_port', 'name: a:b\nmuted: true\n', {}, True),
    )
    for key, text, env, busy in cases:
        r = Root(CASES[key], text, env, busy).run()
        assert r == Root(CASES[key], text, env, busy).run(0x5a)
        yield dict(case=key, **r)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
