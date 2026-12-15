#!/usr/bin/env python3
"""Run appearance, rank and color table mutations through the original ELFs and Mach-O slices.

Use an empty, preallocated map layout and a wrapped queue. Addresses and
string capacities are compared locally, never serialized as input data.
"""
import struct

from button_callbacks import mac_tables, method_name
from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import check_wrong_tag, seed_map
from module_container_oracle import AndroidOracle

OUT = ROOT / 'fixtures/appearance_sync_truth.jsonl'
MAX = 0xffff_ffff
KINDS = ('skin', 'face', 'hat')
GRAPHICS = 'GraphwarGraphicsManager'
RANK = 'GraphwarRankManager'
COLOR = 'GraphwarColorManager'
RGB = {0: (0, 255, 1), 17: (1, 2, 127), MAX: (255, 1, 0)}
SCRIPTS = {
    GRAPHICS: [
        ('send',), ('hat', 17, ''), ('face', 0, '蓝眼睛'), ('skin', 17, 'blue'),
        ('skin', MAX, '✨\0green'), ('face', 17, 'face'), ('hat', MAX, 'cap'),
        ('send',), ('skin', 17, 'pink'), ('hat', 17, '角'), ('remove', 19),
        ('send',), ('remove', 17), ('remove', 17), ('send',), ('remove', MAX),
        ('send',), ('remove', 0), ('send',),
    ],
    RANK: [
        ('send',), ('rank', 0, 0), ('rank', MAX, MAX), ('rank', 17, 55), ('send',),
        ('rank', 17, 1), ('rank', MAX, None), ('rank', 3, None), ('send',),
        ('remove', 3), ('remove', 17), ('remove', 17), ('send',), ('remove', 0), ('send',),
    ],
    COLOR: [('send',), ('remove', 9), ('send',), ('remove', 17), ('remove', 17),
            ('send',), ('remove', MAX), ('send',), ('remove', 0), ('send',)],
}
SETTERS = {
    'set_skin_graphics': 0x468c70, 'set_face_graphics': 0x468b60,
    'set_hat_graphics': 0x468a50, 'set_rank': 0x455090,
}


class Probe:
    def __init__(self, linux, vm, owner, pairs, setters, allocated=None):
        self.vm, self.owner = vm, owner
        self.rc, self.q, self.buf, self.event, self.env = (vm.alloc(n) for n in (192, 88, 64 * 72, 72, 8))
        self.pairs, self.setters, self.allocated = pairs, setters, allocated
        self.graphics = {}
        self.head = 62
        vm.wq(self.env, self.rc)
        vm.wr(self.rc, struct.pack('<6Q', 1, 5, 0, self.rc, self.q, 0) + bytes(144))
        vm.wr(self.q, struct.pack('<11Q', 2, 1, 0, 64, self.buf, self.head, 0, 0, 8, 0, 0))
        self.tables = [self.rc + 48 + 48 * i for i in range(3 if owner == GRAPHICS else 1)]
        for table in self.tables:
            data = {k: struct.pack('<IBBBx', k, *rgb) for k, rgb in RGB.items()} if owner == COLOR else {}
            seed_map(linux, vm, table, 32 if owner == GRAPHICS else 8, data)
        if owner == COLOR and 'set_color' in setters:
            self.overwrite_color()

    def overwrite_color(self):
        # Android and Mac 2.0.53/54 have standalone setters. Restore all
        # fields before the shared send/remove steps on all ten images.
        vm = self.vm
        for key, rgb in [(17, (254, 0, 128)), (17, RGB[17]), (0, RGB[0])]:
            vm.invoke(self.setters['set_color'], self.rc + 24, key, int.from_bytes(bytes(rgb), 'little'))
            require(self.emissions() == [[61, key, *rgb]], 'set_color payload')
            stored = {int.from_bytes(vm.rd(p, 4), 'little'): tuple(vm.rd(p + 4, 3))
                      for p in LinuxOracle.buckets(vm, self.tables[0], 8)}
            require(stored == {**RGB, key: rgb}, 'set_color writeback')

    def check_strings(self):
        """The table owns the input allocation. Superseded data must be freed on Mac."""
        got = {}
        for i, base in enumerate(self.tables):
            ctrl = self.vm.rq(base)
            for j, c in enumerate(self.vm.rd(ctrl, 32)):
                if c >= 128:
                    continue
                k, cap, ptr, length = struct.unpack('<I4x3Q', self.vm.rd(ctrl - (j + 1) * 32, 32))
                got[i, k] = (cap, ptr, self.vm.rd(ptr, length) if length else b'')
        require(got == self.graphics, 'string ownership')

    def emissions(self):
        vm = self.vm
        count = vm.rq(self.q + 48)
        require(count <= 64 and vm.rq(self.q + 40) == self.head, 'queue changed')
        result = []
        for i in range(count):
            p = self.buf + ((self.head + i) % 64) * 72
            tag = vm.rq(p) - (1 << 63)
            if tag in (51, 53, 55):
                cap, ptr, n, k = struct.unpack('<QQQI', vm.rd(p + 8, 28))
                text = vm.rd(ptr, n) if n else b''
                source = self.graphics[(tag - 51) // 2, k]
                require(cap == n and text == source[2] and (not n or ptr != source[1]), 'queued string clone')
                result.append([tag, k, text.decode()])
            elif tag == 67:
                flag, value, k = struct.unpack('<III', vm.rd(p + 8, 12))
                require(flag in (0, 1), 'rank option')
                result.append([tag, k, value if flag else None])
            elif tag == 61:
                k, r, g, b = struct.unpack('<IBBB', vm.rd(p + 8, 7))
                result.append([tag, k, r, g, b])
            else:
                raise ValueError(f'unexpected {tag}')
        vm.wq(self.q + 48, 0)
        return result

    def step(self, op, key=0, value=None):
        vm = self.vm
        old = {ptr for _, ptr, _ in self.graphics.values()}
        if op in KINDS:
            text = value.encode()
            cap = len(text) + 19  # distinguish the input buffer from a fresh clone
            ptr = vm.alloc(cap)
            vm.wr(ptr, text.ljust(cap, b'!'))
            if self.allocated is not None:
                self.allocated[ptr] = cap
            vm.wr(self.event, struct.pack('<3Q', cap, ptr, len(text)))
            vm.invoke(self.setters[f'set_{op}_graphics'], self.rc + 24, key, self.event)
            self.graphics[KINDS.index(op), key] = (cap, ptr, text)
        elif op == 'rank':
            vm.invoke(self.setters['set_rank'], self.rc + 24, key, int(value is not None),
                      value if value is not None else 0x12345678)
        else:
            tag = 5 if op == 'send' else 14
            vm.wr(self.event, struct.pack('<QI', (1 << 63) + tag, key).ljust(72, b'\0'))
            vm.invoke(self.pairs[op], self.env, self.event)
            if op == 'remove':
                for i in range(3):
                    self.graphics.pop((i, key), None)
        if self.owner == GRAPHICS:
            self.check_strings()
            if self.allocated is not None:
                current = {ptr for _, ptr, _ in self.graphics.values()}
                require(current <= self.allocated.keys() and not ((old - current) & self.allocated.keys()),
                        'string lifetime')
        require(vm.rq(self.q + 16) == 0 and vm.rd(self.rc, 24) == struct.pack('<3Q', 1, 5, 0), 'borrow leak')
        return dict(op=op, key=key, value=value, emitted=self.emissions(),
                    sizes=[vm.rq(base + 24) for base in self.tables])


def bindings(owner, arch, image=None):
    rows = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == owner]
    require([r['consumer'] for r in rows] == ['new_connection_event', 'entity_removed_event'], owner)
    module = rows[0]['module']
    if image is not None:
        key = module, owner, rows[0]['method']
        spec = [(key, int(r['ordinal']), r['consumer'], 8) for r in rows]
        records = mac_tables(image, spec, events=True, callers={key: (module, owner, 'new')})
        entries = [loc[-1] for loc in records]
        setters = {method: image.one(method_name((module, owner, method))) for method in SETTERS
                   if (owner == GRAPHICS and method.endswith('_graphics')) or (owner == RANK and method == 'set_rank')}
    else:
        entries = [int(r[arch + '_body'], 16) for r in rows]
        setters = SETTERS if arch == 'linux' else {
            r['method']: int(r['android_addr'], 16) for r in tsv('denom_outside.tsv')
            if r['owner'] == owner and r['form'] == 'business' and r['method'] in SETTERS}
    if owner == COLOR:
        if arch == 'android':
            setters['set_color'] = 0x49cd74
        elif image and method_name((module, owner, 'set_color')) in image.names:
            setters['set_color'] = image.one(method_name((module, owner, 'set_color')))
    return dict(zip(('send', 'remove'), entries, strict=True)), setters


def sample(linux, vm, arch, image=None):
    allocated = mac_imports(vm) if image else None
    for owner, ops in SCRIPTS.items():
        probe = Probe(linux, vm, owner, *bindings(owner, arch, image), allocated)
        yield dict(owner=owner, initial=[[k, *rgb] for k, rgb in RGB.items()] if owner == COLOR else [],
                   steps=[probe.step(*op) for op in ops])


def busy_queue():
    """Stop at Linux borrow failure and inspect mutations before unwinding."""
    from unicorn import UC_HOOK_CODE, x86_const as x86
    vm = LinuxOracle()
    failures = []

    def stop(uc, *_):
        failures.append(vm.rq(uc.reg_read(x86.UC_X86_REG_RSP)) - 6)
        uc.reg_write(x86.UC_X86_REG_RAX, probe.rc)
        uc.emu_stop()

    vm.uc.hook_add(UC_HOOK_CODE, stop, begin=0x9252f0, end=0x9252f0)
    for owner in [GRAPHICS, RANK]:
        probe = Probe(vm, vm, owner, *bindings(owner, 'linux'))
        vm.wq(probe.q + 16, 1)
        if owner == GRAPHICS:
            ptr = vm.alloc(8)
            vm.wr(ptr, b'occupied')
            vm.wr(probe.event, struct.pack('<3Q', 8, ptr, 8))
            vm.call(0x468c70, [probe.rc + 24, MAX, probe.event])
            require(vm.rq(probe.tables[0] + 24) == 0, 'skin already inserted')
        else:
            vm.call(0x455090, [probe.rc + 24, MAX, 1, 0])
            p, = vm.buckets(probe.tables[0], 8)
            require(vm.rd(p, 8) == struct.pack('<II', MAX, 0), 'rank not inserted')
        require(vm.rq(probe.q + 48) == 0, 'queue already changed')
    require(failures == [0x468d44, 0x45513f], str(failures))


def main():
    write = fixture_mode(__doc__)
    busy_queue()
    linux = LinuxOracle()
    truth = list(sample(linux, linux, 'linux'))
    check_wrong_tag(linux, [(0x469220, 0x469347), (0x454e80, 0x454ee0), (0x465570, 0x4655d0)])
    require(truth == list(sample(linux, AndroidOracle(), 'android')), 'Android')
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            require(truth == list(sample(linux, vm, arch, image)), f'{version} {arch}')
    jsonl(OUT, truth, write)
    steps = [s for r in truth for s in r['steps']]
    print(f'{len(steps)} steps, {sum(len(s["emitted"]) for s in steps)} payloads on each of 10 images')


if __name__ == '__main__':
    main()
