#!/usr/bin/env python3
"""Exercise every external WeakCaller entry in the supplied Linux ELF.

FDEs supply boundaries, not the Rust table. Calls enter the real wrapper with
an emulated Rc allocation. Only the destination callback, deallocator and
borrow-panic endpoint are intercepted. The inlined callback runs unmodified.
For the two lobby button closures we also run both actual handlers, stopping
at the Godot binding, button setter and row-clearing boundaries.
No conclusions about the source-level type names follow from size alone.

.reference/venv/bin/python tools/weak_caller_oracle.py --check
"""
import struct

from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX

from addr_probe import Ctx
from linux_oracle import LinuxOracle, ROOT, emu, fixture_mode, jsonl

OUT = ROOT / 'fixtures/weak_caller_truth.jsonl'
END = 0x3d3410
MASK = (1 << 64) - 1
PAYLOAD = (0x0102030405060708, 0x1122334455667788)


class BorrowConflict(Exception):
    pass


class Oracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.target = self.alloc(512)
        self.callback = self.alloc(16)
        self.hook(self.callback, self.enter)
        self.hook(self.rq(0x9ba5a0), self.release)
        self.hook(self.rq(0x9ba6d0), self.panic)

    def enter(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == self.target + 24
        assert self.rq(self.target + 16) == MASK
        words = []
        for reg, word in zip((UC_X86_REG_RSI, UC_X86_REG_RDX), PAYLOAD):
            if uc.reg_read(reg) != word:
                break
            words.append(word)
        self.calls.append([self.rq(self.target), self.rq(self.target + 8), *words])

    def release(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == self.target
        assert self.rq(self.target) == self.rq(self.target + 8) == 0
        self.releases.append([uc.reg_read(UC_X86_REG_RSI), uc.reg_read(UC_X86_REG_RDX)])

    def panic(self, uc):
        loc = uc.reg_read(UC_X86_REG_RDI)
        assert self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/weak_caller.rs'
        raise BorrowConflict(self.u32(loc + 16), self.u32(loc + 20))

    def scenario(self, addr, strong, weak, borrow, dangling=False):
        self.calls, self.releases = [], []
        self.wr(self.target, struct.pack('<QQQ', strong, weak, borrow) + bytes(488))
        self.invoke(addr, MASK if dangling else self.target, self.callback, *PAYLOAD)
        return list(struct.unpack('<QQQ', self.rd(self.target, 24)))

    def lobby(self):
        """Run the two WeakCaller::call_0 destinations with a synthetic LanVBox."""
        rc, slot, guard, lan = self.target, self.alloc(8), self.alloc(32), self.alloc(128)
        self.wr(rc, struct.pack('<QQQ', 1, 2, 0))
        self.wq(slot, rc)
        self.wq(guard + 24, 7)

        def check(uc):
            assert self.rd(uc.reg_read(UC_X86_REG_RSI), uc.reg_read(UC_X86_REG_RDX)) == b'upcast_ref'

        def pressed(uc):
            assert self.rq(rc) == 2 and self.rq(rc + 16) == MASK
            buttons.append([uc.reg_read(UC_X86_REG_RDI) - (rc + 24), uc.reg_read(UC_X86_REG_RSI)])

        def borrow(uc):
            assert uc.reg_read(UC_X86_REG_RSI) == rc + 24 + 0x48
            self.wr(uc.reg_read(UC_X86_REG_RDI), struct.pack('<QQQ', guard, lan, 7))

        def drop_guard(uc):
            assert uc.reg_read(UC_X86_REG_RSI) == guard + 16
            self.wq(uc.reg_read(UC_X86_REG_RDI), 3)

        def clear(uc):
            assert uc.reg_read(UC_X86_REG_RDI) == lan + 0x38
            clears.append(self.rd(lan + 0x68, 1)[0])

        self.hook(0x4071d0, check)
        self.hook(self.rq(0x9bb270), pressed)
        self.hook(0x409e90, borrow)
        self.hook(self.rq(0x9ba7e8), drop_guard)
        self.hook(0x444030, clear)
        for entry in (0x3ef5f0, 0x3ef7c0):
            self.trace(entry, lambda _, dest: targets.append(hex(dest)))
        rows = []
        for closure in (0x3f0090, 0x3f0070, 0x3f0070, 0x3f0090):
            targets, buttons, clears = [], [], []
            self.invoke(closure, slot)
            assert self.rd(rc, 24) == struct.pack('<QQQ', 1, 2, 0)
            dest, = targets
            rows.append(dict(closure=hex(closure), dest=dest, buttons=buttons,
                             global_flag=self.rd(lan + 0x68, 1)[0], clears=clears))
        return rows

    def probe(self, addr, length, span):
        assert self.rd(addr + length, span - length) == b'\xcc' * (span - length)
        return dict(rva=hex(addr), fde=length, span=span, **self.lifecycle(addr))

    def lifecycle(self, addr):
        # No access to the sentinel. An expired weak handle is always consumed.
        assert self.scenario(addr, 0, 2, 0, dangling=True) == [0, 2, 0]
        assert not self.calls and not self.releases
        assert self.scenario(addr, 0, 2, 0) == [0, 1, 0]
        assert not self.calls and not self.releases
        assert self.scenario(addr, 0, 1, 0) == [0, 0, 0]
        assert not self.calls
        layout, = self.releases
        assert layout[1] == 8 and 24 <= layout[0] <= 512

        # Both shared and exclusive borrows must lead to the same panic site.
        locations = []
        for borrow in (1, MASK):
            try:
                self.scenario(addr, 1, 2, borrow)
            except BorrowConflict as error:
                locations.append(list(error.args))
            assert not self.calls and not self.releases
        assert len(locations) == 2 and locations[0] == locations[1]
        after = self.scenario(addr, 1, 3, 0)
        assert not self.releases and after == [1, 2, 0]
        writes = [[i, v] for i, v in enumerate(self.rd(self.target + 24, 488)) if v]
        if self.calls:
            call, = self.calls
            assert call[:2] == [2, 3] and not writes
        else:
            call = None
            assert writes == [[139, 1]]
        return dict(location=locations[0],
                    dealloc=layout, callback=call, writes=writes, after=after)


def main():
    write = fixture_mode(__doc__)
    oracle = Oracle()
    bounds = [(a, size) for a, size in Ctx(emu.SO).fde_ranges if 0x3d10e0 <= a < END]
    assert len(bounds) == 39 and bounds[0][0] == 0x3d10e0
    rows = [oracle.probe(a, size, end - a)
            for (a, size), (end, _) in zip(bounds, bounds[1:] + [(END, 0)])]
    next(row for row in rows if row['rva'] == '0x3d2b50')['lobby'] = oracle.lobby()
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
