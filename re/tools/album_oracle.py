#!/usr/bin/env python3
"""Run all six publication branches of the supplied 2.0.60 Linux root.

Keep Rust's OS comparisons, directory and message formatting, node and method
names, BaseMut acquisition and drop live. Supply a synthetic root binding,
Godot search and media boundaries. Never publish a real file.
"""
import struct

from unicorn.x86_const import UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9

from linux_oracle import ROOT, fixture_mode, jsonl
from replay_capture_oracle import Video, CX, DI, SI, DX

OUT = ROOT / "fixtures/album_truth.jsonl"
CLIPS = [100, 105, 180]
ROOT_NODE = (6, 1006)  # Synthetic object pointer and instance ID.


class Album(Video):
    def __init__(self, platforms, present, error):
        super().__init__(100, CLIPS, False, error)
        self.systems = iter(platforms)
        self.present = present
        self.sites = []
        # One mutable caller. The ELF marks it inaccessible and restores it on drop.
        self.cell, self.binding = self.alloc(48), self.alloc(8)
        self.wq(self.binding, self.cell)
        self.wr(self.cell, struct.pack("<5Q", 0, self.me, 0, 1, 0))
        self.wr(self.me + 0x1628, struct.pack("<2Q", *ROOT_NODE))
        self.steps = []
        self.trace(0x3a0810, self.base_mut)
        self.trace(0x47fb90, self.release)
        self.hook(0x447bc0, self.root_binding)
        self.hook(0x44ad70, self.node)
        self.hook(0x4068f0, self.check_node)
        # Binding liveness, Node class ID and membership, holder/label checks, Variant drop.
        for addr in (self.rq(0x9ba680), self.rq(0x9ba688), 0x409070,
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

    def check_borrow(self, depth):
        state = self.rq(self.cell), self.rq(self.cell + 32)
        assert state == (depth, depth), (state, depth)

    def base_mut(self, u, _pc):
        self.check_borrow(0)
        assert u.reg_read(SI) == self.me
        self.guard = u.reg_read(DI)
        self.steps.append("base_mut")

    def root_binding(self, u):
        assert (u.reg_read(SI), u.reg_read(DX)) == ROOT_NODE
        self.wr(u.reg_read(DI), struct.pack("<4Q", 0, *ROOT_NODE, self.binding))
        return u.reg_read(DI)

    def node(self, u):
        assert u.reg_read(DI) == ROOT_NODE[0]
        u.reg_write(DX, ROOT_NODE[1])
        return ROOT_NODE[0]

    def check_node(self, u):
        ptr = u.reg_read(DI)
        op = self.bytes_arg(u, SI, DX)
        assert self.rd(ptr, 16) == struct.pack("<2Q", *ROOT_NODE)
        if op == "clone":
            if ptr == self.me + 0x1628:
                op = "root_clone"
            else:
                assert ptr == self.guard + 24
                op = "guard_clone"
        self.steps.append(op)

    def release(self, u, _pc):
        assert u.reg_read(DI) == self.guard and self.rq(self.guard) == self.cell
        self.steps.append("drop")

    def lookup(self, u):
        self.check_borrow(1)
        receiver = u.reg_read(SI), u.reg_read(DX)
        assert receiver == ROOT_NODE, receiver
        self.steps.append("lookup")
        self.ops.append(["lookup", self.bytes_arg(u, CX, R8)])
        self.wr(u.reg_read(DI), struct.pack("<3Q", int(self.present), 77, 78))

    def variant(self, u):
        self.wr(u.reg_read(DI), struct.pack("<3Q", 4, u.reg_read(SI), 0))

    def publish(self, u):
        self.check_borrow(0)
        self.steps.append("queue")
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
    vm.check_borrow(0)
    expected = ["base_mut", "root_clone", "guard_clone", "cast", "lookup", "drop"]
    count = int(platforms[1] == "iOS") + int(platforms[2] == "Android")
    assert vm.steps == (expected + (["queue"] if present else [])) * count, vm.steps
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
    if not __debug__:
        raise SystemExit("Run without -O to retain the oracle checks")
    write = fixture_mode(__doc__)
    results = list(rows())
    assert len({s for r in results for s in r['sites']}) == 6
    jsonl(OUT, results, write)
