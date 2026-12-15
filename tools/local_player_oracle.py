#!/usr/bin/env python3
"""Observe all three local-player callbacks in ten original images.

The weak environment and Rc inputs are synthetic. Redirect get_module_wk to a
seeded computer manager and the disk reader to an explicit Option, leaving the
actual bot lookup, String cloning, retain and queue operations in the image.
"""
import struct
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as a, x86_const as x

from button_callbacks import mac_tables, method_name
from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl
from macos_closures import direct_calls
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import check_wrong_tag, seed_map
from manager_constructor_oracle import ArmClient, Constructors, X86Client

OUT = ROOT / 'fixtures/local_player_truth.jsonl'
HIGH = 1 << 63
MAX = (1 << 32) - 1
FILL = 0xa5a5a5a5
TAGS = (7, 13, 14)
PROFILE = ['名★\0字', 'skin', '', '🎩']
BOTS = (71, MAX)
GET = ('<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::get_module_wk::'
       '<graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager>')
READ = '<graphwarrust::graphwar_campaign_control::GraphwarCampaignControl>::get_current_level'


def addresses(arch, image):
    owner = 'GraphwarLocalPlayerManager'
    rows = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == owner]
    require([r['consumer'] for r in rows] ==
            ['connected_to_server_event', 'player_info_event', 'entity_removed_event'], owner)
    if not image:
        bodies = [int(r[arch + '_body'], 16) for r in rows]
        deps = (0x46c5a0, 0x418170) if arch == 'linux' else (0x4a4660, 0x392f18)
    else:
        key = rows[0]['module'], owner, rows[0]['method']
        caller = (*key[:2], 'new')
        spec = [(key, int(r['ordinal']), r['consumer'], 8) for r in rows]
        bodies = [v[-1] for v in mac_tables(image, spec, events=True, callers={key: caller})]
        deps = image.one(GET), image.one(READ)
        handler = image.one(method_name((*key[:2], 'handle_player_info')))
        require(tuple(t for _, t in direct_calls(image, handler) if t in deps) == deps, 'Mac calls')
    return dict(zip(TAGS, bodies, strict=True)), deps


def constructor(vm, arch, image=None):
    # Fill the two words directly after Vec<u32> before the first store to
    # them. Check the untouched word separately from the live trace below.
    arm = arch in ('arm64', 'android')
    if image:
        mac_imports(vm, random_bytes=struct.pack('<QQ', 11, 22))
        new = image.one(method_name(('graphwar_local_player_manager', 'GraphwarLocalPlayerManager', 'new')))
        pc = new + (0x50 if arm else 0x61)
    else:
        pc = 0x409ebc if arm else 0x517946
    touched = []

    def fill(u, *_):
        ptr = u.reg_read(a.UC_ARM64_REG_X0 if arm else x.UC_X86_REG_RAX)
        touched.append(ptr)
        vm.wq(ptr + 48, FILL << 32 | FILL)

    hook = vm.uc.hook_add(UC_HOOK_CODE, fill, begin=pc, end=pc)
    try:
        if image:
            q, h, container, cfg, ctrl = [vm.alloc(n) for n in (88, 56, 72, 160, 32)]
            vm.wr(ctrl, b'\xff' * 32)
            vm.wr(q, struct.pack('<11Q', 2, 1, 0, 16, vm.alloc(16*72), 15, 0, 0, 8, 0, 0))
            vm.wr(h, struct.pack('<7Q', q, ctrl, 0, 0, 0, 13, 22))
            vm.wr(container, struct.pack('<9Q', 1, 2, 0, ctrl, 0, 0, 0, 12, 22))
            vm.wr(cfg, struct.pack('<3Q', 2, 1, 0))
            rc = vm.invoke(new, h, q, container, cfg)
            require(vm.rq(h + 32) == 3, 'Mac callbacks')
        else:
            Constructors(vm)
            q, container, cfg = vm.queue, vm.modules, 0
            rc = vm.registry[2][-1]
    finally:
        vm.uc.hook_del(hook)
    expected = (1, 5, 0, 0, 4, 0, FILL << 32, rc, q, container, cfg)
    require(touched == [rc] and struct.unpack('<11Q', vm.rd(rc, 88)) == expected, 'local layout')


def scenarios():
    yield 'mixed', PROFILE, [
        (13, 81, 7), (14, 81), (7, 7), (13, 80, 8), (13, 81, 7, 3), (13, 81, 7),
        (13, 71, 7), (13, 91, 7), (14, 81), (14, 81), (13, 81, 7),
        (7, 7), (13, 71, 7), (13, 81, 7), (14, 71), (13, 82, 7), (14, 81),
        (14, 82), (13, 83, 7, None), (7, MAX), (13, 84, 7), (13, 0, MAX, MAX)]
    yield 'no-config', None, [
        (7, 0), (13, 1, 0), (13, 1, 0), (14, 1), (13, MAX, 0), (7, 8), (13, 72, 8)]
    yield 'empty', [''] * 4, [
        (7, 0), (13, 0, 0, 0), (14, 0), (13, MAX, 0), (14, MAX), (13, 31, 0, 20)]
    yield 'growth', PROFILE, [
        (7, 1), (13, 71, 1), *((13, i % 3, 1) for i in range(24)), (14, 0), (14, 2),
        (14, 1), (14, 71), (13, 72, 1, 7)]


class Probe:
    def __init__(self, linux, vm, arch, image=None):
        self.vm, self.arm = vm, arch in ('android', 'arm64')
        if image:
            mac_imports(vm)
        self.entries, (get, read) = addresses(arch, image)
        self.bots, self.q, self.cfg = vm.alloc(256), vm.alloc(88), vm.alloc(160)
        self.event, self.env, self.obj = vm.alloc(72), vm.alloc(8), vm.alloc(88) + 24
        self.buf = vm.alloc(16 * 72)
        vm.wr(self.bots, struct.pack('<3Q', 1, 1, 0))
        seed_map(linux, vm, self.bots + 48, 120,
                 {k: struct.pack('<I116x', k) for k in BOTS})
        vm.wr(self.q, struct.pack('<11Q', 2, 1, 0, 16, self.buf, 15, 0, 0, 8, 0, 0))
        vm.wq(self.env, self.obj-24)
        self.hooks = []
        for pc, fn in ((get, self.get_bots), (read, self.read_level)):
            self.hooks.append(vm.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc))
        for addr in (self.cfg, self.q):
            self.hooks.append(vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.observe,
                                             begin=addr+16, end=addr+23))
        vm.uc.ctl_flush_tb()

    def close(self):
        for hook in self.hooks:
            self.vm.uc.hook_del(hook)
        self.vm.uc.ctl_flush_tb()

    def ret(self, first, second=0):
        vm, u = self.vm, self.vm.uc
        if self.arm:
            u.reg_write(a.UC_ARM64_REG_X0, first)
            u.reg_write(a.UC_ARM64_REG_X1, second)
            u.reg_write(a.UC_ARM64_REG_PC, u.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(x.UC_X86_REG_RSP)
            u.reg_write(x.UC_X86_REG_RAX, first)
            u.reg_write(x.UC_X86_REG_RDX, second)
            u.reg_write(x.UC_X86_REG_RSP, sp + 8)
            u.reg_write(x.UC_X86_REG_RIP, vm.rq(sp))

    def get_bots(self, u, *_):
        vm = self.vm
        require(u.reg_read(a.UC_ARM64_REG_X0 if self.arm else x.UC_X86_REG_RDI) ==
                self.obj + 48, 'container argument')
        require(vm.rq(self.bots) == 1 and vm.rq(self.obj + 16) == 1, 'first player')
        self.trace.append('lookup')
        vm.wq(self.bots, 2)
        self.ret(self.bots)

    def read_level(self, *_):
        vm = self.vm
        require(vm.rq(self.q + 48) == 4 and not vm.rq(self.cfg+16) and
                not vm.rq(self.q+16) and vm.rq(self.bots) == 2 and not vm.rq(self.bots+16),
                'level reader scope')
        self.trace.append('read')
        self.ret(int(self.level is not None), MAX if self.level is None else self.level)

    def observe(self, u, access, address, size, value, *_):
        key = 'q' if address == self.q+16 else 'c'
        require(size == 8 and value in (-1, 0, 1, 2**64-1), 'borrow flag')
        self.trace.append(key + ('+' if value else '-'))

    def start(self, profile):
        vm = self.vm
        vm.wr(self.obj-24, struct.pack('<11Q', 1, 5, 0, 0, 4, 0, FILL << 32, self.obj-24, self.q,
                                       HIGH*2-1, self.cfg if profile else 0))
        vm.wr(self.cfg, struct.pack('<3Q', 2, 1, 0))
        self.original = []
        for i, text in enumerate(profile or ()):
            b = text.encode()
            p = vm.alloc(len(b)+17)
            self.original.append(p)
            vm.wr(p, b+b'\xa5'*17)
            vm.wr(self.cfg+24+24*i, struct.pack('<3Q', len(b)+17, p, len(b)))

    def emitted(self):
        vm = self.vm
        n = vm.rq(self.q+48)
        require(n <= 5 and vm.rq(self.q+40) == 15, 'queue')
        vm.wq(self.q+48, 0)
        for i in range(n):
            p = self.buf + (15+i) % 16 * 72
            tag = vm.rq(p) - HIGH
            if tag == 8:
                yield [tag, struct.unpack('<I', vm.rd(p+8, 4))[0]]
            elif tag == 66:
                flag, level, pid = struct.unpack('<III', vm.rd(p+8, 12))
                require(flag == 1, 'Some rank')
                yield [tag, pid, level]
            else:
                require(tag in (50, 52, 54, 59), f'unexpected {tag}')
                cap, ptr, length, pid = struct.unpack('<3QI', vm.rd(p+8, 28))
                require(ptr not in self.original and cap == length and ptr, 'clone')
                yield [tag, pid, vm.rd(ptr, length).decode() if length else '']

    def step(self, action):
        vm = self.vm
        tag, key = action[:2]
        other = action[2] if tag == 13 else 0
        self.level = action[3] if len(action) > 3 else None
        vm.wr(self.event, struct.pack('<QII56x', HIGH+tag, key, other))
        self.trace = []
        vm.invoke(self.entries[tag], self.env, self.event)
        require(vm.rq(self.bots) == vm.rq(self.obj-24) == 1 and not vm.rq(self.obj-8)
                and not vm.rq(self.bots+16) and not vm.rq(self.cfg+16) and not vm.rq(self.q+16),
                'balanced references')
        _, ptr, count, active, conn = struct.unpack('<QQQII', vm.rd(self.obj, 32))
        require(count <= 32, 'vector length')
        ids = list(struct.unpack(f'<{count}I', vm.rd(ptr, count*4))) if count else []
        out = list(self.emitted())
        require(('read' in self.trace) == (len(action) > 3), 'reader visit')
        require(active == 1 or (active == 0 and conn == FILL), 'inactive payload')
        return dict(action=action, connection=conn if active else None, ids=ids, out=out, trace=self.trace)


def sample(*args):
    probe = Probe(*args)
    rows = []
    try:
        for name, profile, actions in scenarios():
            probe.start(profile)
            rows.append(dict(name=name, profile=profile, steps=[probe.step(a) for a in actions]))
    finally:
        probe.close()
    return rows


def main():
    write = fixture_mode(__doc__)
    constructor(X86Client(), 'linux')
    constructor(ArmClient(), 'android')
    linux = LinuxOracle()
    linux.init_event_bus()
    rows = sample(linux, linux, 'linux')
    check_wrong_tag(linux, [(0x51a570, 0x51a5e8), (0x519f40, 0x51a47d), (0x51a610, 0x51a6e0)])
    require(rows == sample(linux, ArmClient(), 'android'), 'Android')
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            constructor(MachMachine(image, lse=True), arch, image)
            vm = MachMachine(image, lse=True)
            require(rows == sample(linux, vm, arch, image), f'{version} {arch}')
    jsonl(OUT, rows, write)
    steps = [s for r in rows for s in r['steps']]
    print(len(steps), 'steps', sum(len(s['out']) for s in steps), 'events',
          sum('lookup' in s['trace'] for s in steps), 'lookups',
          sum('read' in s['trace'] for s in steps), 'reads')


if __name__ == '__main__':
    main()
