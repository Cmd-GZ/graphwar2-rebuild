#!/usr/bin/env python3
"""Run wait_for_players with controlled connection snapshots and no networking.

The four targets execute the module lookup, Rc and RefCell operations, owner
filter, Vec collection and loop. Replace the frame and sleep with deterministic
steps. A separate full Linux run also executes process and the event loop.
"""
import argparse
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from unicorn import UC_HOOK_CODE, x86_const as x, arm64_const as a

from client_connection_oracle import Connection, FD, assigned_id, frame
from game_client_oracle import DI, SI, DX
from linux_oracle import LinuxOracle, ROOT, jsonl
from macos_history import TARGET, load
from macos_module_check import Modules, specializations
from macos_symbols import images
from module_container_oracle import AndroidOracle, targets

OUT = ROOT / 'fixtures/client_wait_truth.jsonl'
INTERRUPTED = ROOT / 'fixtures/client_wait_disconnect.jsonl'
HANDLER, PLAYERS = 'GraphwarClientConnectionHandler', 'GraphwarPlayerManager'
U32 = 2**32 - 1
MUT = 2**64 - 1


def cases():
    # (connected, current connection ID, player-to-connection entries)
    yes = (1, 7, [(70, 7)])
    other = (1, 7, [(10, 1), (11, 31)])
    many = [(11, 8), (12, 9), (13, 8), (14, 7), (15, 8), (16, 8)]
    yield 'present', [yes]
    yield 'zero', [(1, 0, [(0, 0)])]
    yield 'max', [(1, U32, [(U32, U32)])]
    yield 'before-handshake', [(0, 7, [(70, 7)]), yes]
    yield 'empty', [(1, 7, []), yes]
    yield 'others', [other, other, yes]
    yield 'key-is-not-owner', [(1, 7, [(7, 70)]), yes]
    yield 'replace-owner', [(1, 7, [(70, 1)]), yes]
    yield 'multiple', [(1, 8, many)]
    yield 'change-connection', [(1, 2, many), (1, 8, many)]
    yield 'lost-then-restored', [other, (0, 7, [(70, 7)]), yes]
    yield 'late', [(0, 0, [])] * 3 + [other] * 3 + [(1, 8, many)]


def mach_targets(image):
    arm = image.arch == 'arm64'
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    container = 'graphwar_module_container::GraphwarModuleContainer'
    add, get = [specializations(image, container, method) for method in ('add_module', 'get_module')]
    wait, process = [image.one('<graphwarrust::graphwar_game_client::GraphwarGameClient>::' + name)
                     for name in ('wait_for_players', 'process')]

    def calls(pc):
        return [int(i.op_str.lstrip('#'), 16) for i in md.disasm(image.span(pc), pc)
                if i.mnemonic in ('bl', 'call')]

    handler, players, collect, free, _, frame, sleep = calls(wait)[:7]
    assert (handler, players, frame) == (get[HANDLER], get[PLAYERS], process)
    aliases = [name for name, pcs in image.names.items() if collect in pcs]
    assert len(aliases) == 2
    for method in ('get_players_from_connection', 'get_soldiers_from_owner'):
        assert any('Filter<std::collections::hash::map::Iter<u32, u32>' in s
                   and all(method + '::{closure#%d}' % n in s for n in (0, 1))
                   and s.endswith('::from_iter') for s in aliases)
    alloc = calls(collect)[1]
    return Modules(image), arm, (wait, process, sleep, collect), add, get, (alloc, free)


def elf_targets(arm):
    e = AndroidOracle() if arm else LinuxOracle()
    addresses = ((0x4094ec, 0x40ac00, 0x81b220, 0x3b478c) if arm else
                 (0x516fd0, 0x518400, 0x906f70, 0x3bf230))
    table = list(targets('arm64' if arm else 'x86'))
    return e, arm, addresses, {t[0]: t[2] for t in table}, {t[0]: t[3] for t in table}, None


class Wait:
    def __init__(self, e, arm, addresses, add, get, allocators):
        self.e, self.arm = e, arm
        self.wait, process, sleep, collect = addresses
        self.modules = e.module_container()
        self.client = e.alloc(72)
        e.wq(self.client + 64, self.modules)
        self.handler, self.players = e.rc(112), e.rc(72)
        e.add_module(self.modules, add[HANDLER], self.handler)
        e.add_module(self.modules, add[PLAYERS], self.players)
        self.ctrl = e.alloc(16 * 8 + 32) + 16 * 8
        self.regs = (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1) if arm else (DI, SI)
        self.sites = {get[HANDLER]: 'connection', get[PLAYERS]: 'players', collect: 'collect',
                      process: 'process', sleep: 'sleep'}
        if allocators:
            alloc, free = allocators
            self.sites.update({alloc: 'allocate', free: 'free'})
        for address in self.sites:
            e.uc.hook_add(UC_HOOK_CODE, self.observe, begin=address, end=address)

    def state(self, connected, owner, pairs):
        e = self.e
        e.wr(self.handler + 24, struct.pack('<II', connected, owner))
        # A valid occupied-bucket iterator. No key lookups or hash seed
        # assumptions are needed for the map visited by the native filter.
        n = len(pairs)
        assert n <= 14 and len({k for k, v in pairs}) == n
        e.wr(self.players + 48, struct.pack('<4Q', self.ctrl, 15, 14 - n, n))
        e.wr(self.ctrl, (b'\x00' * n + b'\xff' * (16 - n)) * 2)
        for i, pair in enumerate(pairs):
            e.wr(self.ctrl - (i + 1) * 8, struct.pack('<II', *pair))

    def ret(self, result=0):
        e, u = self.e, self.e.uc
        if self.arm:
            u.reg_write(a.UC_ARM64_REG_X0, result)
            u.reg_write(a.UC_ARM64_REG_PC, u.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(x.UC_X86_REG_RSP)
            u.reg_write(x.UC_X86_REG_RAX, result)
            u.reg_write(x.UC_X86_REG_RSP, sp + 8)
            u.reg_write(x.UC_X86_REG_RIP, e.rq(sp))

    def observe(self, u, pc, size, data):
        e, role = self.e, self.sites[pc]
        arg0, arg1 = map(u.reg_read, self.regs)
        if role == 'allocate':
            assert (arg0, arg1) == (16, 4)
            self.ret(e.alloc(arg0))
            return
        if role == 'free':
            assert arg1 == 16
            self.ret()
            return
        assert (e.rq(self.handler), e.rq(self.players)) == (
            9 + int(role != 'connection'), 9 + int(role == 'collect'))
        assert (e.rq(self.modules + 16), e.rq(self.handler + 16), e.rq(self.players + 16)) == (
            int(role in ('connection', 'players')), MUT if role in ('players', 'collect') else 0,
            MUT if role == 'collect' else 0)
        self.events.append(role)
        if role == 'process':
            assert arg0 == self.client
            # The next snapshot becomes visible before sleep.
            self.i += 1
            self.state(*self.states[self.i])
            self.ret()
        elif role == 'sleep':
            assert (arg0, arg1) == (0, 1_000_000)
            self.ret()

    def run(self, name, states):
        self.i, self.events, self.states = 0, [], states
        self.state(*states[0])
        self.e.invoke(self.wait, self.client)
        expected = []
        for i, (connected, owner, pairs) in enumerate(states):
            expected.append('connection')
            if connected:
                expected.extend(['players', 'collect'])
            success = connected and any(v == owner for k, v in pairs)
            assert bool(success) == (i == len(states) - 1)
            if not success:
                expected.extend(['process', 'sleep'])
        assert self.events == expected
        for obj, count in [(self.handler, 9), (self.players, 9), (self.modules, 8)]:
            assert (self.e.rq(obj), self.e.rq(obj + 16)) == (count, 0)
        return dict(name=name, states=states, events=self.events)


def stream_cases():
    hello = frame('NewConnection', connection_id=92)
    setup = frame('GameStateInfo', game_state='Setup')
    other = frame('PlayerInfo', player_id=92, connection_id=100)
    own = frame('PlayerInfo', player_id=100, connection_id=92)
    yield 'single-tick', {0: hello + setup + own}, 0
    yield 'delayed-owner', {1: hello + setup + other, 20: own}, 0
    yield 'fragment', {0: hello[:1], 18: hello[1:] + setup + own[:3], 36: own[3:]}, 0
    yield 'player-before-ack', {0: own, 18: hello}, 0
    yield 'catch-up', {0: hello + setup + other + own}, 75_000_000


class StopObservation(Exception):
    pass


def disconnect_cases():
    hello = frame('NewConnection', connection_id=92)
    setup = frame('GameStateInfo', game_state='Setup')
    own = frame('PlayerInfo', player_id=100, connection_id=92)
    other = frame('PlayerInfo', player_id=101, connection_id=77)
    removed = frame('ConnectionRemoved', connection_id=92, reason='leave')
    denied = frame('ConnectionRemoved', connection_id=92, reason='拒绝')
    zero = frame('ConnectionRemoved', connection_id=92, reason='')
    # The observation bound only stops the emulator. Never return a synthetic
    # success from the game or substitute a connection after losing one.
    for name, chunks, failure, limit in [
        ('failed-worker', {}, True, 100),
        ('eof-before-id', {0: None}, False, 100),
        ('eof-after-id', {0: hello + setup, 19: None}, False, 100),
        ('removed-empty', {0: hello + setup, 19: removed}, False, 100),
        ('removed-other', {0: hello + setup, 19: removed, 44: other}, False, 100),
        ('before-removal', {0: hello + setup + own + removed}, False, 100),
        ('after-removal', {0: hello + setup + removed + own}, False, 100),
        ('later-player', {0: hello + setup, 19: denied, 44: other + own}, False, 100),
        ('later-empty-reason', {0: hello + setup, 19: zero, 69: own}, False, 100),
    ]:
        yield network(name, chunks, 0, failure=failure, limit=limit)


def network(name, chunks, start_ns, observe=None, *, failure=False, limit=None):
    c = Connection()
    if observe:
        observe(c)
    # The backend stores a 72-byte client inline. Use the real no-sender
    # (unstarted server) variant to observe the final setup call.
    backend = c.alloc(0x300)
    c.wq(backend + 0x60, 3)
    c.wr(backend + 0x1e0, c.rd(c.client, 72))
    c.client = backend + 0x1e0
    c.handler = c.client + 8
    c.invoke(0x518320, c.client)
    c.success = not failure
    c.invoke(0x438880, c.worker)
    c.timer += start_ns
    c.bufs[FD] = chunks.get(0, b'')
    label = b'level_1'
    arg = c.alloc(len(label))
    c.wr(arg, label)
    rounds, order, samples = [], [], []
    player, = [rc for _, add, _, rc in c.registry if c.types[add][0] == PLAYERS]
    assert c.rq(c.conn - 24) == c.rq(player) == 1

    def stage(u, pc):
        if pc == 0x44f1f0:
            assert u.reg_read(DI) == backend + 0x60 and c.rd(u.reg_read(SI), u.reg_read(DX)) == label
            assert c.rq(c.conn - 24) == 1 and c.rq(c.conn - 8) == 0
            order.append('level')
        elif pc == 0x518400:
            assert u.reg_read(DI) == c.client and c.rq(c.conn - 8) == 0
            assert c.rq(c.conn - 24) == 2 and c.rq(player) == 1
            order.append('process')
        else:
            order.append('check')

    def sleep(u):
        assert (u.reg_read(DI), u.reg_read(SI)) == (0, 1_000_000)
        assert c.rq(c.conn - 24) == 2 and c.rq(c.conn - 8) == 0
        assert c.rq(c.modules + 16) == c.rq(player + 16) == 0
        assert c.rq(c.queue + 48) == c.rq(c.queue + 72) == 0 or not c.u32(c.tick + 64)
        order.append('sleep')
        connected, ident = assigned_id(c)
        rounds.append([c.u32(c.tick + 64), connected, ident if connected else 0, c.rq(player + 72)])
        i = len(rounds)
        if limit:
            reason = None
            if c.rq(c.gsm + 168) != 1 << 63:
                reason = c.rd(c.rq(c.gsm + 176), c.rq(c.gsm + 184)).decode()
            snapshot = rounds[-1] + [c.rd(c.state + 21, 1)[0], c.rd(c.gsm + 288, 1)[0], reason]
            if not samples or samples[-1][1:] != snapshot:
                samples.append([i, *snapshot])
            if i == limit:
                raise StopObservation
        else:
            assert i <= 65
        if i in chunks:
            c.bufs[FD] = None if chunks[i] is None else c.bufs[FD] + chunks[i]
        c.timer += 1_000_000

    c.hook(0x906f70, sleep)
    for pc in (0x517040, 0x518400, 0x44f1f0):
        c.trace(pc, stage)
    if limit:
        try:
            c.invoke(0x5147b0, backend, arg, len(label), max_steps=10_000_000)
            submitted = True
        except StopObservation:
            submitted = False
        expected = ['check', 'process', 'sleep'] * len(rounds)
        assert order == expected + (['check', 'level'] if submitted else [])
        return dict(name=name, failure=failure,
                    chunks=[[i, b.hex() if b is not None else None] for i, b in chunks.items()],
                    submitted=submitted, sleeps=len(rounds), samples=samples)
    c.invoke(0x5147b0, backend, arg, len(label), max_steps=5_000_000)
    assert order == ['check', 'process', 'sleep'] * len(rounds) + ['check', 'level']
    assert not c.bufs[FD] and c.rq(c.queue + 48) == c.rq(c.queue + 72) == 0
    assert rounds[-1][1:3] == [1, 92]
    local = [c.u32(c.rq(c.local + 8) + i * 4) for i in range(c.rq(c.local + 16))]
    assert {struct.unpack('<II', c.rd(p, 8)) for p in c.buckets(player + 48, 8)} >= {(100, 92)}
    # HashMap subscribers can swap the order of TickRequest and NewPlayerRequest.
    data, writes = c.writes[FD], []
    while data:
        n = 2 + int.from_bytes(data[:2], 'big')
        assert 2 < n <= len(data)
        writes.append(data[:n].hex())
        data = data[n:]
    return dict(name=name, start_ns=start_ns, chunks=[[i, b.hex()] for i, b in chunks.items()],
                rounds=rounds, local=local, writes=writes, label=label.decode())


def run(target):
    w = Wait(*target)
    return [w.run(*case) for case in cases()]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    reference = run(elf_targets(False))
    assert run(elf_targets(True)) == reference
    for version, slices in (load()[0] if args.history else {TARGET: images()}).items():
        for arch, mach in slices.items():
            assert run(mach_targets(mach)) == reference
        print(version, len(reference), 'controlled waits per architecture match both ELFs')
    flows = [network(*case) for case in stream_cases()]
    for row in flows:
        print(row['name'], len(row['rounds']), 'sleeps, final tick', row['rounds'][-1][0],
              'local IDs', row['local'])
    jsonl(OUT, reference + flows, args.write)
    disconnects = list(disconnect_cases())
    for row in disconnects:
        status = 'level' if row['submitted'] else 'observation stopped'
        print(row['name'], row['sleeps'], 'sleeps,', status)
    jsonl(INTERRUPTED, disconnects, args.write)
