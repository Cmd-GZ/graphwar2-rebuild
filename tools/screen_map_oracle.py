#!/usr/bin/env python3
"""Execute the screen-table traversal and direct popup lookup on Linux, Android and Windows.

Use the guest's &str hasher. Only replace the engine's RTTI, visibility, deferred
method and Variant drop calls. No project, network or real ad holder is needed.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_RSP

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from windows_machine import WindowsMachine

OUT = ROOT / 'fixtures/screen_map_truth.jsonl'
NAMES = ('MainMenu', 'PlayScreen', 'background', 'GameSetup', 'DisconnectedPopUp',
         'ConnectingPopUp', 'playScreen', 'Background', 'é', 'é\0', '空')


class Screens(GodotCalls):
    def __init__(self, vm):
        super().__init__(vm)
        self.hash_one, self.popup, self.screen = (
            (0x3ec230, 0x3a5d60, 0x3a5ea8) if self.arm else (0x47daa0, 0x3af700, 0x3af850))
        self.install(vm)
        self.table_ptr = vm.alloc(48)
        self.holder = vm.alloc(24)

    def install(self, vm):
        self.hook(0x406250, 0x383324, self.check_node)
        self.hook(0x4066c0, 0x383138, self.check_holder)
        self.hook(0x8ab200, 0x7e68e0, self.write)
        self.hook(0x8aac90, 0x7e640c, self.read)
        self.hook(0x39fe10, 0x36ba98, self.defer)
        self.hook(0x8aa2c0, 0x7d2980, self.drop)

    def check_node(self):
        assert self.arg(0) in self.slots
        assert self.e.rd(self.arg(1), self.arg(2)) == b'upcast_ref'

    def check_holder(self):
        assert self.ads and self.arg(0) == self.holder + 8
        assert self.e.rd(self.arg(1), self.arg(2)) == b'upcast_ref'

    def read(self):
        name = self.slots[self.arg(0)]
        self.events.append(['get', name])
        return int(self.play_visible)

    def write(self):
        name = self.slots[self.arg(0)]
        # The Windows popup tail-call writes DL only at 0x1801d0e4b.
        visible = self.arg(1) & 0xff
        assert visible in (0, 1)
        self.events.append(['set', name, bool(visible)])

    def defer(self):
        if self.arm:
            holder, p, size, empty, count = [self.arg(i) for i in range(5)]
        else:
            holder, p = self.arg(1), self.arg(2)
            size, empty, count = (self.uc.reg_read(r) for r in (
                UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_R9))
        self.capture(holder, p, size, empty, count)

    def capture(self, holder, p, size, empty, count):
        assert holder == self.holder + 8 and (empty, count) == (8, 0)
        self.variant = self.out()
        self.events.append(['defer', self.e.rd(p, size).decode()])

    def drop(self):
        assert self.variant == self.arg(0)
        self.variant = None

    def string(self, text):
        raw = text.encode()
        p = self.e.alloc(len(raw) + 1)
        self.e.wr(p, raw + b'\0')
        return p, len(raw)

    def prepare(self, names, seed):
        vm = self.e
        width = 32
        base = vm.alloc(width * 42) + width * 40
        vm.wr(self.table_ptr, struct.pack('<6Q', base, width - 1, 28 - len(names), len(names),
                                          seed, 123))
        controls = bytearray([255] * width)
        self.slots = {}
        collisions = 0
        for name in names:
            p, n = self.string(name)
            hashed = vm.invoke(self.hash_one, self.table_ptr + 32, p, n)
            if isinstance(hashed, tuple):
                hashed = hashed[0]
            i = hashed % width
            while controls[i] != 255:
                collisions += 1
                i = (i + 1) % width
            controls[i] = hashed >> 57
            slot = base - 40 * (i + 1)
            vm.wr(slot, struct.pack('<5Q', n, p, n, i + 1, 0))
            self.slots[slot + 24] = name
        vm.wr(base, bytes(controls) * 2)
        return [self.slots[p] for p in sorted(self.slots, reverse=True)], collisions

    def run(self, popup, query, visible=False, ads=False):
        self.events = []
        self.variant = None
        self.play_visible, self.ads = visible, ads
        self.e.wq(self.holder, int(ads))
        entry = self.popup if popup else self.screen
        args = [self.table_ptr, *self.string(query)]
        if not popup:
            args.append(self.holder)
        self.e.invoke(entry, *args)
        assert self.variant is None
        return self.events


class WindowsScreens(Screens):
    def install(self, vm):
        vm.memory_imports()
        self.hash_one, self.popup, self.screen = 0x1800670e0, 0x1801d0d20, 0x1801d0e80
        for pc, suffix in ((self.popup, 'show_pop_up'), (self.screen, 'show_screen')):
            assert any('GraphwarRootNode11' + suffix + '17h' in s for s in vm.text[pc])
        for pc, func in ((0x180148770, self.check_node), (0x1801478e0, self.check_holder),
                         (0x180709c80, self.write), (0x1807096b0, self.read),
                         (0x18009df10, self.defer), (0x18099c4b0, self.drop)):
            vm.hook(pc, lambda *args, method=func: method())
        self.table_ptr = vm.alloc(48)
        self.holder = vm.alloc(24)

    def arg(self, i):
        if i < 4:
            return self.uc.reg_read(self.e.ARGS[i])
        return self.e.rq(self.uc.reg_read(UC_X86_REG_RSP) + 8 * (i + 1))

    def defer(self):
        self.capture(*(self.arg(i) for i in range(1, 6)))


def records():
    win = WindowsScreens(WindowsMachine())
    left, right = Screens(LinuxOracle()), Screens(AndroidOracle())
    orders = set()
    collisions = 0
    for seed, names in [(0, ()), (3, NAMES), (23, NAMES)]:
        order, n = left.prepare(names, seed)
        assert (order, n) == right.prepare(names, seed)
        assert (order, n) == win.prepare(names, seed)
        collisions += n
        orders.add(tuple(order))
        for target in (*names, 'missing', 'PlayScreen\0'):
            for popup, visible, ads in [(True, False, False)] + [
                    (False, v, a) for v in (False, True) for a in (False, True)]:
                args = popup, target, visible, ads
                events = left.run(*args)
                assert events == right.run(*args) == win.run(*args), (seed, args)
                if popup:
                    assert events == ([['set', target, True]] if target in names else [])
                else:
                    assert [e[1] for e in events if e[0] == 'set'] == [
                        k for k in order if k != 'background' or k == target]
                yield dict(order=order, query=target, popup=popup, visible=visible,
                           ads=ads, events=events)
    assert len(orders) == 3 and collisions > 0


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(records()), write)
