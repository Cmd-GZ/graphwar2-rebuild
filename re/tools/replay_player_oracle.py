#!/usr/bin/env python3
"""Run the supplied Linux backend, replay player, tick handler and event queue.

The client has its real 22 modules. No server, LAN, broker or scene is
attached. Time, TLS and the player profile are the controlled inputs.
For the frozen corpus, pass the original loader's Vec to the constructor.
Compare both backend binaries' clip queries, including the empty slot.
"""
import gzip
import json
import struct

from unicorn.x86_const import UC_X86_REG_RBX as BX, UC_X86_REG_RDX as DX

from bit_exact_attrib import require_snapshot
from event_codec_oracle import replay
from game_client_oracle import ClientRuntime, DI, SI, HIGH, START
from linux_oracle import ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c
from replay_reader_oracle import Reader, SNAPSHOT

OUT = ROOT / 'fixtures/replay_player_truth.jsonl'


def tables(elf, player):
    def vec(offset):
        cap, ptr, n = struct.unpack('<3Q', elf.rd(player + offset, 24))
        assert n <= cap < 100000
        return list(struct.unpack(f'<{n}I', elf.rd(ptr, n * 4))) if n else []
    return dict(checkpoints=vec(40), clips=vec(64))


# The root commands here have no scene or play-screen controller. Begin
# after matching the button and return immediately after releasing the
# backend borrow, before audio, UI updates or the next frame.
BUTTONS = {
    'next': (0x3b0bdf, 0x3b425c),
    'previous': (0x3b0b05, 0x3b21a0),
    'first': (0x3b3c4d, 0x3b3c9f),
    'step': (0x3a69b4, 0x3a6a16),
    'toggle': (0x3b1542, 0x3b158c),
}


class Backend(ClientRuntime):
    def __init__(self):
        super().__init__(12345, None, True)
        self.root = self.alloc(0x1800)
        self.wr(self.root, bytes(0x1800))
        self.backend = b = self.rc(768) + 24
        self.wr(self.root + 0x1704, b'\4')
        self.wq(self.root + 0x1668, b - 24)
        self.wr(b, bytes(768))
        self.invoke_sparse(0x515b30, b, self.profile)
        assert self.rq(b) == 2 and self.rq(b + 0x60) == 4
        assert self.rq(b + 0x1d0) == self.profile
        self.client = b + 0x1e0
        self.trace(0x514d80, self.ready)
        self.trace(0x3e2830, self.dispatch)
        self.trace(0x4758b0, self.points)
        self.points_at = []
        for _, end in BUTTONS.values():
            self.hook(end, lambda uc: 0)
        self.calls = []
        self.events = []
        self.callsites = {0x515dc0: 'B', 0x3d7380: 'P', 0x518400: 'C',
                          0x519450: '?', 0x518240: 'T', 0x3d6484: 'I',
                          0x3d3630: 'Q', 0x3d61a0: 'J'}
        for pc in self.callsites:
            assert pc not in self.hook_funcs
            self.trace(pc, self.observe)

    def ready(self, uc, _):
        assert uc.reg_read(DI) == self.backend
        assert len(self.registry) == 22 and len(self.subscriptions) == 69
        assert self.rq(self.backend) == self.u32(self.backend + 88) == 0
        self.queue = self.rq(self.client)
        self.tick = self.registry[0][-1] + 24
        self.gsm = self.registry[6][-1] + 24

    def dispatch(self, uc, _):
        self.calls.append('E')
        tag = self.rq(uc.reg_read(DI)) - HIGH
        self.events.append([self.rq(self.backend + 8), tag,
                            self.u32(self.tick + 64), self.u32(self.backend + 88)])

    def pending_fire(self):
        p, n = self.rq(self.gsm + 80), self.rq(self.gsm + 88)
        return [self.u32(p + 4 * i) for i in range(n)]

    def points(self, uc, pc):
        assert uc.reg_read(DI) == self.gsm
        self.points_at.append((self.rd(self.gsm + 288, 1)[0], self.pending_fire()))

    def observe(self, uc, pc):
        if pc == 0x3d3630:
            assert uc.reg_read(DI) == self.client + 8
        if pc == 0x3d7380:
            assert (uc.reg_read(DI), uc.reg_read(SI)) == (self.backend, self.client)
        if pc in (0x518240, 0x518400):
            assert uc.reg_read(DI) == self.client
        self.calls.append(self.callsites[pc])

    def start(self, rows):
        data = self.alloc(80 * len(rows) + 16)
        vec = self.alloc(24)
        self.wr(vec, struct.pack('<3Q', len(rows), data, len(rows)))
        for i, (tick, text) in enumerate(rows):
            src = self.alloc(len(text))
            self.wr(src, text)
            dest = data + 80 * i
            self.invoke_sparse(0x5041b0, dest, src, len(text))
            assert self.rq(dest) < HIGH + 74, text
            self.wr(dest + 72, struct.pack('<I', tick))
        self.invoke_sparse(0x514f20, self.backend, vec)
        assert self.rq(self.backend + 24) == data
        return dict(self.snapshot('open', 0), **tables(self, self.backend))

    def step(self, op, delta):
        self.timer += delta
        if op == 'frame':
            self.invoke_sparse(0x515dc0, self.backend)
            assert self.calls[0:2] == ['B', 'P'] and self.calls.count('P') == 1
            assert self.calls.count('C') == 1 and self.calls[-1] == '?'
        elif op == 'pause':
            self.invoke_sparse(0x3d7270, self.backend, self.client)
        else:
            self.uc.reg_write(BX, self.root)
            self.invoke_sparse(BUTTONS[op][0])
            assert self.rq(self.backend - 8) == 0
        return self.snapshot(op, delta)

    def snapshot(self, op, delta):
        def nanos(offset):
            sec, sub = struct.unpack('<QI', self.rd(self.tick + offset, 12))
            return sec * 10**9 + sub if sub != 10**9 else None
        b = self.backend
        assert self.rq(b) in (0, 1)
        assert self.rq(self.tick - 8) == self.rq(self.queue + 16) == 0
        frozen = nanos(32)
        paused = self.invoke_sparse(0x3d7630, b, self.client) & 0xff
        assert paused == int(frozen is not None)
        result = dict(op=op, dt=delta, calls=''.join(self.calls), events=self.events,
                      cursor=self.rq(b + 8) if self.rq(b) else None,
                      tick=self.u32(b + 88), clock=self.u32(self.tick + 64),
                      state=self.rd(self.gsm + 288, 1)[0],
                      pending_fire=self.pending_fire(),
                      queued=self.rq(self.queue + 48), staged=self.rq(self.queue + 72),
                      names=self.rq(self.registry[19][-1] + 72),
                      effects=self.rq(self.registry[13][-1] + 72),
                      base=nanos(0) - START, elapsed=nanos(16),
                      frozen=None if frozen is None else frozen - START)
        self.calls = []
        self.events = []
        return result


def cases():
    def effect(start, kind='ExplosionEffect'):
        return {'EffectInfo': dict(effect_id=start, effect_type=kind, start_tick=start,
                                   pos_x=-2.5, pos_y=4.0)}

    setup = 'Setup'
    waiting = 'WaitingForFunctions'
    execute = 'ExecutingResults'
    end = 'EndingGame'
    frame = ('frame', 0)
    late = ('frame', 300_000_000)
    toggle = ('toggle', 7_000_000)
    step = ('step', 11_000_000)
    prev = ('previous', 13_000_000)
    first = ('first', 17_000_000)
    forward = ('next', 19_000_000)
    pause = ('pause', 23_000_000)
    yield 'catchup', [(0, setup), (1, waiting), (3, execute), (4, waiting),
                      (7, execute), (100, end)], [
        frame, toggle, late, frame, late, pause, step, prev, first, forward, frame]
    yield 'equal', [(0, setup), (1, execute), (2, waiting), (2, waiting), (4, end)], [
        frame, toggle, ('frame', 16_666_666), ('frame', 1), frame, frame,
        ('toggle', 49_999_998), frame, frame, pause, pause, step, forward, prev]
    yield 'empty', [], [frame, prev, first, forward, step, toggle, late, frame, pause]
    yield 'zero', [(0, setup), (0, execute), (3, waiting), (4, execute), (7, setup)], [
        frame, prev, prev, frame, first, step, frame, forward, step, forward, frame]
    yield 'decreasing', [(6, setup), (1, setup), (7, waiting), (8, execute),
                          (20, waiting), (20, execute), (11, execute), (9, end)], [
        frame, forward, frame, forward, frame, forward, frame, prev, frame, first]
    yield 'effects', [(0, setup), (2, waiting), (2, effect(3)), (2, effect(4, 'AshEffect')),
                      (6, execute), (6, effect(0xfffffff9)), (10, waiting), (16, end)], [
        frame, forward, frame, forward, frame, step, forward, frame, prev, prev, first]
    yield 'retain', [(0, setup), (1, execute), (2, {'NameInfo': dict(entity_id=59, name='雪')}),
                     (3, execute), (4, {'EntityRemoved': dict(entity_id=59)}), (8, end)], [
        frame, forward, prev, frame, first, forward, forward, frame, prev]
    yield 'reply', [(0, setup), (2, waiting), (3, execute),
                    (3, {'TickReply': dict(current_tick=20)}), (9, end)], [
        frame, frame, toggle, late, frame, prev, frame, step]
    # Same events, three drain points for the tag-37 subscriber.
    phase = [
        (0, setup), (1, execute),
        (2, {'TurnModeInfo': {'turn_mode': 'SequentialTurns'}}),
        (2, {'PlayerInfo': dict(player_id=101, connection_id=15)}),
        (2, {'TeamInfo': dict(entity_id=101, team='Team1')}),
        (2, {'SoldierInfo': dict(soldier_id=107, player_id=101)}),
        (2, {'TeamInfo': dict(entity_id=107, team='Team1')}),
        (2, {'TurnInfo': dict(player_id=101, soldier_id=107)}),
        (2, waiting),
        (4, {'FunctionInfo': dict(owner_id=107, function='0', corrected_function=None)}),
        (4, {'FunctionFire': dict(soldier_id=107)}),
        (4, 'CalculatingResults'),
        (4, {'FunctionPoints': dict(owner_id=107, start_x=0., start_y=0., end_x=.1)}),
        (4, 'SynchronizingResults'),
        (10, {'FunctionActive': dict(owner_id=107, active_tick=67)}),
        (10, execute),
        (120, end),
    ]
    yield 'sync_seek', phase, [frame, forward, frame]
    yield 'sync_play', phase, [frame, toggle, ('frame', 50_000_000), frame,
                               ('frame', 100_000_000), frame]
    yield 'sync_skip', phase, [frame, toggle, ('frame', 150_000_000), frame, ('frame', 20_000_000)]
    for name in ('1782763999', '1793897298', '1783255495'):
        yield name, None, [frame, toggle, late, frame, forward, prev, frame, first,
                           frame, forward, forward, frame, step, frame]


def scripts():
    for name, spec, ops in cases():
        elf = Backend()
        if spec is None:
            path = SNAPSHOT / name
            ticks = [json.loads(line)['tick'] for line in gzip.decompress(path.read_bytes()).splitlines()]
            data = list(zip(ticks, replay(path), strict=True))
            rows = None
        else:
            rows = [
                dict(event={'GameStateInfo': {'game_state': value}} if isinstance(value, str)
                     else value, tick=t) for t, value in spec
            ]
            data = [(row['tick'], json.dumps(row['event'], separators=(',', ':')).encode())
                    for row in rows]
        steps = [elf.start(data)]
        steps.extend(elf.step(op, dt) for op, dt in ops)
        if name.startswith('sync_'):
            expected = {'sync_seek': (3, []), 'sync_play': (4, [107]), 'sync_skip': (5, [107])}
            assert elf.points_at == [expected[name]], (name, elf.points_at)
            print(name, '0x4758b0 entry', elf.points_at, 'final', steps[-1]['pending_fire'])
        yield dict(case=name, rows=rows, steps=steps)


def projected_events(elf, vec, n):
    """80-byte records with only the discriminant, queried fields and tick."""
    assert n <= 2048
    projected = bytearray(n * 80)
    if n:
        event_data = elf.rd(elf.rq(vec + 8), n * 80)
        for i in range(0, len(projected), 80):
            head = struct.unpack_from('<Q', event_data, i)[0]
            assert HIGH <= head < HIGH + 74
            projected[i:i+8] = event_data[i:i+8]
            if head == HIGH + 30:
                projected[i+8] = event_data[i+8]       # game state
            elif head == HIGH + 44:
                projected[i+28:i+33] = event_data[i+28:i+33]  # start tick and kind
            projected[i+72:i+76] = event_data[i+72:i+76]
    return bytes(projected)


class AndroidTables(AndroidOracle):
    """Project the fields read by the Android constructor. No heap pointers cross ABIs."""
    def __init__(self):
        super().__init__()
        self.player = self.alloc(96)
        self.vec = self.alloc(24)
        self.data_ptr = self.alloc(2048 * 80)
        self.wq(self.player, 2)
        assert self.invoke(0x40745c, self.player, 0) == 0

    def check(self, elf, vec, n, expected):
        if n:
            self.wr(self.data_ptr, projected_events(elf, vec, n))
        self.wr(self.vec, struct.pack('<3Q', n, self.data_ptr, n))
        player = self.player
        self.wr(player, b'\x55' * 96)
        self.call(0x3d9878, (self.vec,), sret=player, max_steps=1_000_000)
        assert self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        assert self.rq(player) == 0 and self.rq(player + 8) == 0x5555555555555555
        assert self.rd(player + 16, 24) == self.rd(self.vec, 24)
        assert self.rd(player + 88, 4) == bytes(4)
        assert tables(self, player) == expected
        keys = {0, 0xffffffff}
        for tick in expected['clips']:
            keys.update((tick + d) & 0xffffffff for d in (-1, 0, 1))
        results = []
        for current in sorted(keys):
            some = self.invoke(0x40745c, player, current)
            assert some in (0, 1)
            tick = self.uc.reg_read(a64c.UC_ARM64_REG_X1) if some else None
            results.append([current, tick])
        return results

def check_file_order():
    # With no state or effect events, the only checkpoint is the file tail.
    elf = Reader()
    android = AndroidTables()
    player = elf.alloc(96)
    elf.base = elf.heap_ptr
    for ticks in ((50, 3), (3, 50), (50, 0), (10, 70, 2)):
        lines = (dict(event={'GameNameInfo': {'game_name': 'a'}}, tick=t) for t in ticks)
        data = ''.join(json.dumps(entry) + '\n' for entry in lines).encode()
        vec, count = elf.load('1', gzip.compress(data, mtime=0))
        assert count == len(ticks)
        pointer = elf.rq(vec + 8)
        assert tuple(elf.u32(pointer + 80 * i + 72) for i in range(count)) == ticks
        elf.wr(player, b'\x55' * 96)
        elf.invoke_sparse(0x3d6d70, player, vec)
        expected = tables(elf, player)
        assert expected == {'checkpoints': [ticks[-1]], 'clips': [ticks[-1]]}, (ticks, expected)
        android.check(elf, vec, count, expected)
        print('File order', ticks, 'Linux and Android final checkpoint', ticks[-1])


def corpus():
    elf = Reader()
    android = AndroidTables()
    player = elf.alloc(96)
    elf.wq(player, 2)
    assert elf.invoke(0x515140, player, 0) & 0xffffffff == 0
    elf.base = elf.heap_ptr
    assert 0x3d6d70 not in elf.hook_funcs
    files = sorted(p for p in SNAPSHOT.iterdir() if p.name.isdigit())
    assert len(files) == 401
    for path in files:
        vec, count = elf.load(path.name, path.read_bytes())
        elf.wr(player, b'\x55' * 96)
        elf.invoke_sparse(0x3d6d70, player, vec)
        assert elf.rq(player) == elf.u32(player + 88) == 0
        assert elf.rd(player + 16, 24) == elf.rd(vec, 24)
        assert elf.rq(player + 8) == 0x5555555555555555
        expected = tables(elf, player)
        lookups = android.check(elf, vec, count, expected)
        for current, tick in lookups:
            some = elf.invoke(0x515140, player, current) & 0xffffffff
            assert some in (0, 1)
            found = (elf.uc.reg_read(DX) & 0xffffffff) if some else None
            assert found == tick, (path.name, current, found, tick)
        yield dict(replay=path.name, count=count, **expected, lookups=lookups)


def main():
    if not __debug__:
        raise SystemExit("Replay verification requires assertions, run without -O")
    write = fixture_mode(__doc__)
    require_snapshot(SNAPSHOT)
    check_file_order()
    rows = list(scripts())
    steps = [step for row in rows for step in row['steps']]
    calls = ''.join(step['calls'] for step in steps)
    print(len(rows), 'sessions,', len(steps), 'steps,',
          {c: calls.count(c) for c in sorted(set(calls))})
    frozen = list(corpus())
    print(len(frozen), 'replays,', sum(r['count'] for r in frozen), 'events,',
          sum(len(r['checkpoints']) for r in frozen), 'checkpoints,',
          sum(len(r['clips']) for r in frozen), 'clips,',
          sum(len(r['lookups']) for r in frozen), 'Linux/Android queries')
    jsonl(OUT, rows + frozen, write)


if __name__ == '__main__':
    main()
