#!/usr/bin/env python3
"""Drive all seven installed game-state slots across ten supplied images.

Use the real constructors and event queue. Replace typed module lookup with
an Rc clone from the seeded set and stop at the three large transition calls.
The full Linux pump and downstream transitions are in state_callbacks_oracle.
"""
import struct
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as a, x86_const as x

from button_callbacks import method_name
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import check_wrong_tag, handler_inputs, mac_callback_tables, seed_map
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/state_slot_truth.jsonl'
HIGH = 1 << 63
MAX = (1 << 32) - 1
OWNER = 'GraphwarGameStateManager'
TAGS = (0, 5, 14, 6, 37, 51, 71)
GET = {
    'Player': (0x46d8c0, 0x4a3c50), 'Soldier': (0x46e580, 0x4a2d38),
    'Life': (0x46d6a0, 0x4a48e4), 'Effect': (0x46cc00, 0x4a2328),
    'PlanePos': (0x46c9e0, 0x4a25ac), 'Tick': (0x46d040, 0x4a34c4),
    'EntityEffect': (0x46dae0, 0x4a2830), 'Turn': (0x46ce20, 0x4a2fbc),
}
TRANSITIONS = {
    'fire_functions': (0x470eb0, 0x4a7160),
    'execute_results': (0x472470, 0x4a8558),
    'setup_and_start_game': (0x474490, 0x4aa614),
}
VECS = dict(players=24, pending=72, sync=96, votes=120, removed=144)


def cases():
    for role in (0, 1):
        yield 0, dict(role=role, state=1)
        for t in (1199, 1200, 1201):
            yield 0, dict(role=role, state=2, deadline=1200, value=t)
            yield 0, dict(role=role, state=6, back=1200, value=t)
        for state in (1, 2):
            for lock in (0, 1):
                yield 5, dict(role=role, state=state, lock=lock)
        for count in (0, 9, 10, 11):
            yield 5, dict(role=role, roster=count, players=[7])
        for player in (7, 8, MAX):
            yield 6, dict(role=role, state=4, players=[7, 8, 7], sync=[7, 7], value=player)
        yield 6, dict(role=role, roster=0, state=1)
        yield 6, dict(role=role, roster=0, state=4)
        yield 6, dict(role=role, roster=3, state=4, players=[7, 8], sync=[7, 8])
        for left in ([], [7], [7, 8, 7]):
            yield 14, dict(role=role, state=2, pending=left, removed=[7, 14, 7])
            for state in (2, 3, 4, 5):
                yield 37, dict(role=role, state=state, pending=left)
        yield 14, dict(role=role, state=3, value=99, pending=[7, 99])
        for msg in ('bot', 'bot_', 'bot_2', 'bot_A\0', 'Bot_', '普通'):
            yield 51, dict(role=role, text=msg)
        for msg in ('-skip', '-Skip', '-skip ', '跳过'):
            yield 71, dict(role=role, state=2, players=[7, 8], votes=[8], text=msg)
        for name in ('Lev', 'Level', 'level 1'):
            yield 71, dict(role=role, state=2, votes=[7], players=[], text='-skip', name=name)
        yield 71, dict(role=role, state=1, players=[7], text='-skip')
        yield 71, dict(role=role, state=2, players=[7, 8], text='-skip')


def value32(vm, p):
    return int.from_bytes(vm.rd(p, 4), 'little')


class Probe:
    def __init__(self, linux, vm, arch, image=None):
        self.linux, self.vm, self.image = linux, vm, image
        self.arm = arch in ('android', 'arm64')
        self.locks = {}
        if image:
            mac_imports(vm, random_bytes=struct.pack('<2Q', 11, 22), mutexes=self.locks)
        rows = list(tsv('manager_callbacks.tsv'))
        ours = [r for r in rows if r['owner'] == OWNER]
        key = (ours[0]['module'], OWNER)
        j = int(self.arm)
        self.sites = {}
        for name, pair in TRANSITIONS.items():
            self.sites[image.one(method_name((*key, name))) if image else pair[j]] = name
        if image:
            spec = [((*key, r['method']), int(r['ordinal']), r['consumer'], 8) for r in ours]
            refs = mac_callback_tables(image, spec)
            new = refs[0][0]
            tables = [r[1] for r in refs]
            publish = image.one(method_name(('graphwar_event_queue', 'GraphwarEventQueue', 'add_event')))
        else:
            new = int(ours[0][arch + '_caller'], 16)
            tables = [int(r[arch + '_vt'], 16) for r in ours]
            publish = (0x3d3530, 0x3d7a40)[j]
        self.sites[publish] = 'publish'
        h, q, c = handler_inputs(vm)
        rc = vm.invoke(new, h, q, c, 1)
        self.g, self.q = rc + 24, q
        require(vm.rq(rc+8) == 9 and vm.rq(rc+240) == q and vm.rq(q+48) == 1, 'constructor')
        self.none_string = 2**64-1 if image else HIGH
        require(vm.rq(self.g+168) == self.none_string, 'initial disconnect reason')
        self.unset = vm.rd(self.g+287, 1)[0]
        require(self.unset == (255 if image else 3), 'winner')
        slots = sorted((value32(vm, row), vm.rq(entry), vm.rq(row+8), vm.rq(row+16))
                       for entry in LinuxOracle.buckets(vm, h+8, 56)
                       for row in LinuxOracle.buckets(vm, entry+8, 24))
        self.callbacks = {}
        for i, (slot, tag, table) in enumerate(zip(slots, TAGS, tables, strict=True)):
            seq, actual, weak, vt = slot
            require(seq == i+1 and actual == tag and vt == table and vm.rq(weak) == rc, 'slot')
            self.callbacks[tag] = vm.rq(vt+32), weak
        self.rc = {}
        for kind, pair in GET.items():
            owner = 'Graphwar' + kind + ('Handler' if kind == 'Tick' else 'Manager')
            row = next(r for r in rows if r['owner'] == owner)
            if image:
                name = ('<graphwarrust::graphwar_module_container::GraphwarModuleContainer>'
                        f'::get_module_wk::<graphwarrust::{row["module"]}::{owner}>')
                pc = image.one(name)
            else:
                pc = pair[j]
            self.sites[pc] = kind
            if kind == 'Tick':
                ptr = vm.alloc(96)
                vm.wr(ptr, struct.pack('<3Q64xI4x', 1, 2, 0, 241))
            else:
                new = (image.one(method_name((row['module'], owner, 'new'))) if image else
                       int(row[arch + '_caller'], 16))
                handler, _, _ = handler_inputs(vm)
                vm.wq(handler, q)
                ptr = vm.invoke(new, handler, q, c)
                require(vm.rq(ptr+32) == q and vm.rq(ptr) == 1, owner)
            self.rc[kind] = ptr
        seed_map(linux, vm, self.rc['Soldier']+48, 8,
                 {k: struct.pack('<II', k, 7 if k < 230 else 8) for k in (220, 221, 222, 223, 230)})
        offset = 32 if image else 24
        seed_map(linux, vm, vm.rq(self.rc['Life']+40)+offset, 8,
                 {k: struct.pack('<II', k, int(k != 221)) for k in (220, 221, 222, 230)})
        seed_map(linux, vm, vm.rq(self.rc['PlanePos']+40)+offset, 32,
                 {k: struct.pack('<I4xddd', k, k+0.25, -1.5, 10.) for k in (220, 221, 223, 230)})
        self.turn = vm.rq(self.rc['Turn']+48) + offset
        self.event = vm.alloc(72)
        self.hooks = [vm.uc.hook_add(UC_HOOK_CODE, self.observe, begin=addr, end=addr)
                      for addr in self.sites]
        vm.uc.ctl_flush_tb()

    def ret(self, value):
        vm, u = self.vm, self.vm.uc
        if self.arm:
            u.reg_write(a.UC_ARM64_REG_X0, value)
            u.reg_write(a.UC_ARM64_REG_PC, u.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(x.UC_X86_REG_RSP)
            u.reg_write(x.UC_X86_REG_RAX, value)
            u.reg_write(x.UC_X86_REG_RSP, sp+8)
            u.reg_write(x.UC_X86_REG_RIP, vm.rq(sp))

    def observe(self, uc, pc, *_):
        vm, kind = self.vm, self.sites[pc]
        regs = (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1) if self.arm else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI)
        arg, event = map(uc.reg_read, regs)
        if kind in self.rc:
            require(arg == self.g+224, f'{kind} container')
            self.trace.append(kind)
            ptr = self.rc[kind]
            vm.wq(ptr, vm.rq(ptr)+1)
            self.ret(ptr)
        elif kind == 'publish':
            require(arg == self.q+24 and vm.rq(self.q+16) == 2**64-1, 'queue borrow')
            tag = vm.rq(event) - HIGH
            self.trace.append(tag)
            if tag in (44, 56):
                table = self.rc['Effect' if tag == 44 else 'EntityEffect'] + 48
                self.counts.append(vm.rq(table+24))
        else:
            require(arg == self.g, f'{kind} receiver')
            self.trace.append(kind)
            self.ret(0)

    def string(self, text):
        b = text.encode()
        p = self.vm.alloc(len(b)+1)
        self.vm.wr(p, b+b'\0')
        return struct.pack('<3Q', len(b), p, len(b))

    def step(self, tag, args):
        vm, g = self.vm, self.g
        vm.wr(g, self.string(args.get('name', 'Test')))
        vm.wr(g+284, bytes((args['role'], 0, args.get('lock', 0), self.unset, args.get('state', 1))))
        vm.wr(g+192, struct.pack('<II', int('back' in args), args.get('back', 0)))
        vm.wr(self.turn+32, struct.pack('<II', int('deadline' in args), args.get('deadline', 0)))
        for k, off in VECS.items():
            seq = args.get(k, [])
            p = vm.alloc(128)
            if seq:
                vm.wr(p, struct.pack(f'<{len(seq)}I', *seq))
            vm.wr(g+off, struct.pack('<3Q', 32, p, len(seq)))
        seed_map(self.linux, vm, self.rc['Player']+48, 8, {
            k+80: struct.pack('<II', k+80, 7+k//2) for k in range(args.get('roster', 3))})
        for kind, width in [('Effect', 32), ('EntityEffect', 8)]:
            seed_map(self.linux, vm, self.rc[kind]+48, width, {})
        vm.wq(self.q+48, 0)
        value = args.get('value', 7)
        body = struct.pack('<I', value)
        if tag == 6:
            body = struct.pack('<QQQ', self.none_string, 0, 0) + body
        if tag == 37:
            body = struct.pack('<ddd', 0.25, -1., 0.) + body
        if tag in (51, 71):
            body = self.string(args['text']) + body
        vm.wr(self.event, (struct.pack('<Q', HIGH+tag) + body).ljust(72, b'\0'))
        self.trace, self.counts = [], []
        vm.invoke(*self.callbacks[tag], self.event)
        require(not any(self.locks.values()) and not vm.rq(self.q+16), 'lock')
        require(all(vm.rq(p) == 1 and not vm.rq(p+16)
                    for p in [g-24, *self.rc.values()]), 'references')
        ids = {}
        for k, off in VECS.items():
            n = vm.rq(g+off+16)
            require(n <= 32, 'vector length')
            ids[k] = list(struct.unpack(f'<{n}I', vm.rd(vm.rq(g+off+8), n*4))) if n else []
        after = dict(**ids, state=vm.rd(g+288, 1)[0],
                     back=value32(vm, g+196) if value32(vm, g+192) else None)
        out = []
        for i in range(vm.rq(self.q+48)):
            b = vm.rq(self.q+32) + (vm.rq(self.q+40)+i)%16*72
            t = vm.rq(b)-HIGH
            if t == 44:
                # The process-wide effect id also counts registered callbacks.
                out.append([t, *struct.unpack('<dd', vm.rd(b+8, 16)), value32(vm, b+28), vm.rd(b+32, 1)[0]])
            elif t == 56:
                out.append([t, value32(vm, b+8), vm.rd(b+12, 1)[0]])
            elif t == 29:
                out.append([t, vm.rd(vm.rq(b+16), vm.rq(b+24)).decode()])
            elif t == 6:
                require(vm.rq(b+8) == self.none_string, 'disconnect reason')
                out.append([t, value32(vm, b+32)])
            elif t == 14:
                out.append([t, value32(vm, b+8)])
            elif t == 30:
                out.append([t, vm.rd(b+8, 1)[0]])
            else:
                require(t in (38, 73), f'tag {t}')
                out.append([t])
        require([r[0] for r in out] == [k for k in self.trace if isinstance(k, int)], 'queue')
        return dict(tag=tag, args=args, trace=self.trace, counts=self.counts, out=out, after=after)


def run(linux, vm, arch, image=None):
    p = Probe(linux, vm, arch, image)
    for tag, args in cases():
        try:
            yield p.step(tag, args)
        except Exception as error:
            raise ValueError((arch, tag, args, p.trace)) from error


def linux_pump():
    """Cross-check live TypeId lookups and temporary RefCell scopes with no stubs."""
    from state_callbacks_oracle import Probe as Client, words

    v = Client()
    for sid in (220, 221, 222, 223):
        v.step(15, words(sid, 7))
        v.step(27, words(sid, sid % 2 == 0))
        if sid != 222:
            v.step(26, struct.pack('<dddI', 7.25, 4.5, 10., sid))
    for i in range(3):
        v.step(13, words(80+i, 7+i//2))
    v.wr(v.gsm+288, b'\1')
    v.ids(v.gsm+24, [7, 8])
    v.wr(v.tick+64, words(241))

    trace = []
    names = {p[0]: k for k, p in GET.items()}

    def watch(uc, typ, addr, size, value, kind):
        require(size == 8 and value in (-1, 1, 0), 'borrow flag')
        trace.append(f'{kind}:{value}')

    def enter(uc, pc):
        if pc == 0x3d3530:
            trace.append(v.rq(uc.reg_read(x.UC_X86_REG_RSI))-HIGH)
        else:
            trace.append(names.get(pc, hex(pc)))

    modules = {1:'Tick', 4:'Player', 5:'Soldier', 6:'PlanePos',
               11:'Life', 13:'Turn', 14:'Effect', 17:'EntityEffect'}
    for i, kind in modules.items():
        ptr = v.managers[i]-8
        v.uc.hook_add(UC_HOOK_MEM_WRITE, watch, kind, begin=ptr, end=ptr+7)
    for pc in (*names, 0x3d3530, 0x3bf230, 0x454950, 0x3c62b0, 0x441e30, 0x441fd0):
        v.trace(pc, enter)
    v.uc.ctl_flush_tb()
    rows = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == OWNER]
    env, event = v.alloc(8), v.alloc(72)
    v.wq(env, v.gsm-24)

    def call(tag, payload, expected):
        v.wr(event, (struct.pack('<Q', HIGH+tag)+payload).ljust(72, b'\0'))
        trace.clear()
        v.wq(v.queue+48, 0)
        v.invoke(int(rows[TAGS.index(tag)]['linux_body'], 16), env, event)
        require(trace == expected, f'live {tag}: {trace}')

    call(5, words(9), ['Player', 'Player:1', 'Player:0', 30, 29])
    call(51, v.string('bot')+words(7), [])
    call(51, v.string('bot_')+words(7),
         ['Soldier', 'EntityEffect', 'Soldier:1', '0x3bf230'] +
         ['EntityEffect:-1', 56, '0x441e30', 'EntityEffect:0']*4 + ['Soldier:0'])
    beginning = ['Soldier', 'Life', 'Effect', 'PlanePos', 'Tick', 'Soldier:1', '0x3bf230']
    call(14, words(99), beginning + ['Soldier:0'])
    expected = beginning.copy()
    for row in v.buckets(v.managers[5]+24, 8):
        sid = v.u32(row)
        expected.extend(['Life:1', '0x454950'])
        if sid % 2 == 0:
            expected.extend(['PlanePos:1', '0x3c62b0'])
            if sid != 222:
                expected.extend(['Effect:-1', '0x441fd0', 44, 'Effect:0'])
            expected.append('PlanePos:0')
        expected.append('Life:0')
    call(14, words(7), expected + ['Soldier:0'])
    call(6, struct.pack('<QQQI', HIGH, 0, 0, 7),
         ['Player', 'Player:1', 'Player:0', 'Player', 'Player:1', '0x3bf230', 'Player:0', 14, 14, 73])


def main():
    write = fixture_mode(__doc__)
    linux = LinuxOracle()
    truth = list(run(linux, linux, 'linux'))
    check_wrong_tag(linux, [(0x470840, 0x470a99), (0x476a20, 0x476fd3),
                            (0x477540, 0x477a07), (0x4758b0, 0x4759cd),
                            (0x4741a0, 0x4743cf), (0x473d00, 0x473e3f)])
    check_wrong_tag(linux, [(0x477140, 0x477340)], tag=0)
    linux_pump()
    require(truth == list(run(linux, ArmClient(), 'android')), 'android')
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            require(truth == list(run(linux, vm, arch, image)), f'{version} {arch}')
    jsonl(OUT, truth, write)
    print(len(truth), 'steps', sum(len(r['out']) for r in truth), 'events')


if __name__ == '__main__':
    main()
