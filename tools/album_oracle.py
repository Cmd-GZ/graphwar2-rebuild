#!/usr/bin/env python3
"""Run all six publication branches of the supplied 2.0.60 Linux root.

Keep Rust's OS comparisons, directory and message formatting, node and method
names, and ordering live. Substitute only the usual media test boundaries and
the Godot node search/variant calls. Never publish a real file.
"""
import struct

from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9

from linux_oracle import ROOT, fixture_mode, jsonl
from replay_capture_oracle import Video, CX, DI, SI, DX

OUT = ROOT / "fixtures/album_truth.jsonl"
CLIPS = [100, 105, 180]


class Album(Video):
    def __init__(self, platforms, present, error):
        super().__init__(100, CLIPS, False, error)
        self.systems = iter(platforms)
        self.present = present
        self.sites = []
        # base_mut, base, two upcasts, BaseMut drop, holder/label checks and Variant drop.
        for addr in (0x3a0810, 0x41d110, 0x447d10, 0x3bb810, 0x47fb90,
                     0x4066c0, 0x4079b0, self.rq(0x9ba720)):
            self.hook(addr, lambda u: 1)
        self.hook(0x3acb00, self.lookup)
        self.hook(0x3edeb0, self.variant)
        # The fixture's "call" records queuing, not synchronous script execution.
        assert self.rd(0x1bd8b1, 19) == b'Objectcall_deferred'
        for pc in (0x39fe97, 0x39ff43, 0x3a000c):
            assert self.rd(pc, 2) == b'\x48\x8d'
            assert pc + 7 + struct.unpack('<i', self.rd(pc+3, 4))[0] == 0x1bd8b7
        self.hook(0x39fe10, self.publish)
        self.hook(self.rq(0x9ba8e0), self.os_name)
        for pc in (0x3a824c, 0x3a833d, 0x3a8bdb, 0x3a8d06, 0x3a8e31, 0x3a8f5a):
            self.trace(pc, lambda u, pc: self.sites.append(hex(pc)))

    def os_name(self, _):
        system = next(self.systems)
        self.ops.append(["os", system])
        return self.string(system)

    def lookup(self, u):
        self.ops.append(["lookup", self.bytes_arg(u, CX, R8)])
        self.wr(u.reg_read(DI), struct.pack("<3Q", int(self.present), 77, 78))

    def variant(self, u):
        self.wr(u.reg_read(DI), struct.pack("<3Q", 4, u.reg_read(SI), 0))

    def publish(self, u):
        assert u.reg_read(R9) == 1 and self.rq(u.reg_read(SI)) == 77
        assert self.rq(u.reg_read(R8)) == 4
        path = self.strings[self.rq(u.reg_read(R8) + 8)]
        self.ops.append(["call", self.bytes_arg(u, DX, CX), path])
        self.wr(u.reg_read(DI), bytes(24))


def run(name, platforms, present=True, error=0):
    vm = Album(platforms, present, error)
    button = vm.button(name)
    vm.wq(vm.ticks + 0x58, 180)
    vm.wq(vm.player + 0x58, 180)
    frames = []
    for i in range(3):
        result = vm.frame((100, i))
        frames.append(dict(tick=180, player=180, waiting=False, expires=result['expires'], **vm.state()))
    assert next(vm.systems, None) is None
    assert len(vm.sites) == sum(op[0] == 'lookup' for f in frames for op in f['ops'])
    return dict(name=name, tick=100, clips=CLIPS, muted=False, error=error, platforms=platforms,
                present=present, pictures=vm.pictures, second=vm.second, missing=False,
                button=button, frames=frames, logs=vm.logs(), sites=vm.sites)


def rows():
    for name in ('save_screenshot', 'save_clip', 'save_summary'):
        for system in ('iOS', 'Android'):
            yield run(name, [system]*3)
            yield run(name, [system]*3, present=False)
            yield run(name, [system]*3, error=13)
        yield run(name, ['ios', 'ios', 'android'])
        # Synthetic name changes distinguish two independent ifs from a match.
        yield run(name, ['Linux', 'iOS', 'Android'])


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    results = list(rows())
    assert len({s for r in results for s in r['sites']}) == 6
    jsonl(OUT, results, write)
