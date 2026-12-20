#!/usr/bin/env python3
"""Run the Linux audio constructor, subscriptions, queue and PCM generator.

The engine supplies an in-memory WAV with a short ramp and stand-in stream
handles. No original sound or derivative audio is read or emitted. The game
registers its own weak callbacks, decodes the synthetic server frames and
plays to a recording Godot boundary. Generator state and stereo samples are
reported as IEEE-754 bits.
"""
import ctypes
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8, UC_X86_REG_XMM0 as X0

from client_function_oracle import Functions, DI, SI, DX, SID, active, frame, info, points, team
from linux_oracle import ROOT, fixture_mode, jsonl

PCM = [-32768, 32767, 0, -257, 1971, 28168, -7531]
RUN = 1_000_000_000
OUT = ROOT / 'fixtures/audio_control_truth.jsonl'


def bits(uc):
    return uc.reg_read(X0) & 0xffffffff


class Audio(Functions):
    def __init__(self):
        super().__init__(None)
        self.owner = self.alloc(0x300)
        self.wr(self.owner + 0x1e0, self.rd(self.client, 72))
        self.client = self.owner + 0x1e0
        self.handler = self.client + 8
        self.table = self.rc(48)
        self.wq(self.table, 1)
        self.wr(self.table + 24, self.rd(0x953228, 32) + struct.pack('<2Q', 112, 211))
        self.wq(self.owner + 0x1d8, self.table)
        self.actions = []
        self.playing = set()
        self.failed = False
        self.frames = []
        self.avail = 0
        self.next_player = 1000
        self.files, self.callbacks, self.visits = [], [], []
        # RawGd downcasts, RTTI checks, parent insertion, ref-count release.
        for addr in (0x4060f0, 0x4068f0, 0x4063b0, 0x405d20, 0x407790, 0x406a50, 0x3ebb80,
                     self.rq(0x9ba8b8), self.rq(0x9bb260), self.rq(0x9bc098), self.rq(0x9bb208)):
            self.hook(addr, lambda _: 0)
        self.hook(self.rq(0x9bad68), lambda _: 1)
        self.hook(0x420840, self.player)
        self.hook(0x45c630, self.upcast)
        self.hook(0x41d060, self.clone_stream)
        self.hook(0x3eb8b0, self.set_stream)
        self.hook(0x44b580, self.cast)
        self.hook(0x4dd070, self.master)
        for slot, func in [
            (0x9bad70, self.free), (0x9bc0f0, self.play), (0x9bad98, self.is_playing),
            (0x9bc0d0, self.set_volume), (0x9ba9a0, self.handle), (0x9ba9a8, self.mute),
            (0x9bc0d8, self.handle), (0x9bc0f8, self.playback), (0x9bc100, lambda _: self.avail),
            (0x9bc0a0, self.push), (0x9bc118, self.flush),
            (0x9bc0e0, lambda uc: self.actions.append(['rate', bits(uc)])),
            (0x9bc0e8, lambda uc: self.actions.append(['seconds', bits(uc)])),
        ]:
            self.hook(self.rq(slot), func)
        self.expf = ctypes.CDLL('libm.so.6').expf
        self.expf.argtypes = [ctypes.c_float]
        self.expf.restype = ctypes.c_float
        target = self.rq(0x9bc108)
        assert self.imports.pop(target) == 'expf'
        self.hook(target, self.exp)
        for pc in (0x4bf400, 0x4bf420, 0x4bf440, 0x4bf460, 0x3d1df0, 0x4bed70,
                   0x4bf090, 0x4bf340, 0x4bf480, 0x4bef20, 0x456f80, 0x4c0427, 0x4c0457, 0x3caef0):
            self.trace(pc, lambda _, pc: self.visits.append(pc))
        self.scene = self.constructor()
        self.processing = None
        for pc in (0x46bb90, 0x46aa50, 0x4449b0, 0x4c0427, 0x4c0457, 0x3caef0):
            self.trace(pc, self.phase)

    def phase(self, uc, pc):
        if self.processing is None:
            return
        self.processing.append((pc, self.rq(self.fm - 24), self.rq(self.fm - 8),
                                self.rq(self.tick - 24), self.rq(self.tick - 8)))
        if pc == 0x4449b0:
            assert uc.reg_read(DI) == self.scene + 0x28
        elif pc == 0x3caef0:
            assert uc.reg_read(DI) == self.scene
            assert self.u32(uc.reg_read(SI)) == self.u32(self.tick + 64)

    def constructor(self):
        # FileAccess.get_file_as_bytes, then original WAV reader and collect::<Vec<i16>>.
        raw = struct.pack('<%dh' % len(PCM), *PCM)
        n = len(raw)
        wav = struct.pack('<4sI8sIHHIIHH4sI', b'RIFF', 36+n, b'WAVEfmt ', 16, 1, 1,
                          16000, 32000, 2, 16, b'data', n) + raw
        a = self.build_audio(wav)
        assert struct.unpack('<8Q', self.rd(a, 64)) == (1, 6, 0, 0, 8, 0, a, self.loader)
        assert self.rq(self.table + 48) == 4 and self.rq(self.table) == 5
        ctrl = a + 24
        self.pcm = self.rq(ctrl + 0x58)
        assert self.rq(self.pcm + 32) == len(PCM)
        assert self.rd(self.rq(self.pcm + 24), len(raw)) == raw
        assert struct.unpack('<4Q', self.rd(ctrl + 0x60, 32)) == (222, 333, 941, 942)
        for off in range(0x80, 0xd0, 16):
            assert self.rq(ctrl + off) == off
        assert self.rd(ctrl + 0xd0, 2) == bytes(2)
        return ctrl

    def build_audio(self, wav):
        ptr = self.alloc(max(1, len(wav)))
        if wav:
            self.wr(ptr, wav)
        self.loader = self.rc(0x200)
        self.hook(0x3ab390, self.mute_button)
        tls = self.alloc(24)
        self.wr(tls, struct.pack('<3Q', 2634, 2712, 1))
        self.hook(0x94ecd0, lambda _: tls)
        self.hook(0x4b1da0, self.load)
        self.hook(0x3eaa00, self.read_wav)
        for slot, result in [(0x9ba918, int(not wav)), (0x9ba818, 0), (0x9ba960, ptr),
                             (0x9ba968, ptr), (0x9ba970, len(wav)), (0x9ba920, 0)]:
            self.hook(self.rq(slot), lambda _, r=result: r)
        # Real Backend registry and handler proxies. Capture FnMut, not the
        # consuming FnOnce entry one slot earlier.
        self.trace(0x514b40, self.registration)
        self.trace(0x5238e4, self.allocation)
        return self.invoke(0x4bf550, 222, 333, self.owner, self.loader)

    def allocation(self, uc, _):
        self.layout = [uc.reg_read(DI), uc.reg_read(SI)]

    def registration(self, uc, _):
        name = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        env, vt = uc.reg_read(CX), uc.reg_read(R8)
        assert self.rq(vt + 8) == 8 and self.rq(self.rq(env) + 16) == (1 << 64) - 1
        self.callbacks.append([name, hex(vt), hex(self.rq(vt + 32))])

    def load(self, uc):
        off = 0x80 + len(self.files) * 16
        self.files.append(self.rd(uc.reg_read(DI), uc.reg_read(SI)).decode())
        uc.reg_write(DX, off + 1)
        return off

    def read_wav(self, uc):
        self.files.append(self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode())

    def mute_button(self, uc):
        assert self.rd(uc.reg_read(CX), uc.reg_read(R8)) == b'MuteButton'
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 941, 942))

    def clone_stream(self, uc):
        p = uc.reg_read(DI)
        uc.reg_write(DX, self.rq(p + 8))
        return self.rq(p)

    def set_stream(self, uc):
        self.actions.append(['stream', self.rq(uc.reg_read(DI)), self.rq(uc.reg_read(SI))])

    def set_volume(self, uc):
        self.actions.append(['volume', self.rq(uc.reg_read(DI)), bits(uc)])

    def master(self, uc):
        assert not self.rq(self.loader + 16)
        assert self.rd(uc.reg_read(SI), uc.reg_read(DX)) == b'Master'
        return 17

    def mute(self, uc):
        assert uc.reg_read(SI) == 17
        self.actions.append(['mute', uc.reg_read(DX)])

    def exp(self, uc):
        v = struct.unpack('<f', struct.pack('<I', bits(uc)))[0]
        uc.reg_write(X0, struct.unpack('<I', struct.pack('<f', self.expf(v)))[0])

    def cast(self, uc):
        uc.reg_write(DX, uc.reg_read(SI))
        return uc.reg_read(DI)

    def push(self, uc):
        self.frames.append(list(struct.unpack('<2I', self.rd(uc.reg_read(SI) + 4, 8))))

    def flush(self, uc):
        self.actions.append(['buffer', self.frames.copy()])
        self.frames.clear()
        return 1

    def player(self, uc):
        i = self.next_player
        self.next_player += 1
        uc.reg_write(DX, i + 100)
        self.actions.append(['new', i])
        return i

    def handle(self, uc):
        uc.reg_write(DX, 55)
        return 44

    def upcast(self, uc):
        self.wr(uc.reg_read(DI), self.rd(uc.reg_read(SI), 16))

    def playback(self, uc):
        self.actions.append(['pump', self.rq(uc.reg_read(SI))])
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 405, 495))

    def free(self, uc):
        self.actions.append(['free', self.rq(uc.reg_read(DI))])

    def is_playing(self, uc):
        i = self.rq(uc.reg_read(DI))
        self.actions.append(['playing', i])
        return int(i in self.playing)

    def play(self, uc):
        i = self.rq(uc.reg_read(DI))
        self.actions.append(['play', i])
        assert bits(uc) == 0
        if not self.failed:
            self.playing.add(i)

    def snapshot(self):
        cap, p, n = struct.unpack('<3Q', self.rd(self.scene, 24))
        assert n <= cap
        queue = [[self.rq(i), self.u32(i + 16), self.rd(i + 20, 1)[0]]
                 for i in range(p, p + 24*n, 24)]
        humm = []
        for i in self.buckets(self.scene + 40, 48):
            assert self.rq(i + 8) == self.pcm
            humm.append([self.u32(i), self.rq(i + 24), self.u32(i + 16),
                         self.u32(i + 40), self.u32(i + 44)])
        assert self.rq(self.pcm) == len(humm) + 1
        assert self.rq(self.scene - 8) == 0
        return dict(queue=queue, capacity=cap, humm=sorted(humm),
                    mute=list(self.rd(self.scene + 0xd0, 2)), calls=self.actions.copy())

    def run_frame(self, tick, *, frozen=RUN, avail=6, stop=(), failed=False, connected=True):
        self.actions.clear()
        self.visits.clear()
        self.failed, self.avail = failed, avail
        self.playing.difference_update(stop)
        self.wr(self.tick + 64, struct.pack('<I', tick))
        self.wr(self.tick + 40, struct.pack('<I', frozen))
        self.processing = []
        self.wq(self.client, self.queue if connected else 0)
        self.invoke(0x4bfe10, self.scene, self.owner)
        self.wq(self.client, self.queue)
        branch = 0x4c0427 if frozen == RUN else 0x4c0457
        assert self.visits == ([0x456f80, branch, 0x3caef0] if connected else [])
        # (pc, function Rc, function borrows, clock Rc, clock borrows)
        lookups = [(0x46bb90, 1, 0, 1, 0), (0x46aa50, 2, 1, 1, 0)]
        expected = [*lookups, (0x4449b0, 2, 1, 2, 1), *lookups, (branch, 2, 1, 2, 0),
                    (0x46aa50, 1, 0, 1, 0), (0x3caef0, 1, 0, 2, 1)]
        assert self.processing == (expected if connected else []), self.processing
        self.processing = None
        return dict(frozen=frozen, avail=avail, stop=list(stop), failed=failed,
                    connected=connected, **self.sample(tick), **self.snapshot())

    def send(self, packets):
        self.actions.clear()
        self.visits.clear()
        result = self.run('audio', packets, [])
        assert len(packets) == len(result['remote'])
        assert self.visits.count(0x4bed70) == sum(ev[0] == 'new' for ev in self.actions)
        return dict(frames=result['remote'], visits=list(map(hex, self.visits)), **self.snapshot())

    def volume(self, hidden, value):
        self.actions.clear()
        self.invoke(0x4bf000 if hidden else 0x4c11d0, self.scene, int(value))
        return dict(hidden=hidden, value=value, **self.snapshot())


def soldier(sid):
    return frame('SoldierInfo', soldier_id=sid, player_id=20)


def effect(kind, tick):
    return frame('EffectInfo', effect_id=400+kind, pos_x=2., pos_y=-3., start_tick=tick,
                 effect_type=['ExplosionEffect', 'DeathEffect', 'SparkEffect', 'AshEffect'][kind])


def path(sid, tick, text='0', end=1.):
    return [soldier(sid), team(1, sid), info(text, sid=sid), active(tick, sid), points(x=-1. if text == '0' else 0., end=end, sid=sid)]


def seed_icons(vm, loader, hash_bool):
    """HashMap<bool, Gd<Texture2D>> under TextureLoader. Use real hash and lookup."""
    ctrl = vm.alloc(16 * 24 + 32) + 16 * 24
    vm.wr(loader + 0x138, struct.pack('<4Q', ctrl, 15, 12, 2))
    flags = bytearray([255] * 16)
    for key in (0, 1):
        addr = vm.alloc(1)
        vm.wr(addr, bytes([key]))
        h = hash_bool(loader + 0x158, addr)
        i = h & 15
        while flags[i] != 255:
            i = (i + 1) & 15
        flags[i] = h >> 57
        vm.wr(ctrl - (i + 1) * 24, struct.pack('<3Q', key, 300 + key, 600 + key))
    vm.wr(ctrl, bytes(flags * 2))


def install_icons(a):
    def icon(uc):
        assert a.rq(a.loader + 16) == 1
        assert a.rq(uc.reg_read(DI)) == 941
        key = a.rq(uc.reg_read(SI)) - 300
        assert key in (0, 1) and a.rq(uc.reg_read(SI) + 8) == key + 600
        a.actions.append(['icon', key])

    seed_icons(a, a.loader, lambda k, p: a.invoke(0x47ef40, k, p))
    a.hook(0x41ce80, a.clone_stream)
    a.hook(0x407630, lambda _: None)
    a.hook(0x3ec6f0, icon)


def check_callbacks():
    """Follow the registered callables through WeakCaller and inject a mismatched event."""
    a = Audio()
    handlers = {
        0x4bf400: (0x4bf090, 44),
        0x4bf420: (0x4bf340, 15),
        0x4bf460: (0x4bf480, 14),
        0x4bf440: (0x4bef20, 30),
    }
    assert [int(r[2], 16) for r in a.callbacks] == list(handlers)
    events, seen = [], []
    obj = a.scene - 24

    def visit(uc, pc):
        target, arg = uc.reg_read(DI), uc.reg_read(SI)
        if pc in handlers:
            callback, tag = handlers[pc]
            assert a.rq(target) == obj
            assert a.rq(arg) == (1 << 63) + tag
            assert a.rq(obj) == 1 and a.rq(obj+8) == 6 and a.rq(obj+16) == 0
            assert not events
            events.append((callback, arg))
        elif pc == 0x3d1df0:
            assert target == obj and events == [(arg, uc.reg_read(DX))]
            assert a.rq(obj) == 1 and a.rq(obj+8) == 7 and a.rq(obj+16) == 0
            events.append((arg, uc.reg_read(DX)))
        else:
            assert target == a.scene and events == [(pc, arg)] * 2
            assert a.rq(obj) == 2 and a.rq(obj+8) == 7 and a.rq(obj+16) == (1 << 64) - 1
            events.clear()
            seen.append(pc)

    for entry, (callback, _) in handlers.items():
        a.trace(entry, visit)
        a.trace(callback, visit)
    a.trace(0x3d1df0, visit)
    a.send([frame('GameStateInfo', game_state='Setup'), soldier(SID), effect(0, 90),
            frame('EntityRemoved', entity_id=SID)])
    assert seen == [0x4bef20, 0x4bf340, 0x4bf090, 0x4bf480] and not events, seen
    assert a.rq(obj) == 1 and a.rq(obj+8) == 6 and a.rq(obj+16) == 0

    class Reject(Exception):
        pass

    for _, (callback, tag) in handlers.items():
        b = Audio()
        arg = b.alloc(256)
        b.wr(arg, bytes(256))
        b.wq(arg, (1 << 63) + (30 if tag != 30 else 44))

        def fail(uc):
            assert b.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'explicit panic'
            raise Reject(hex(uc.reg_read(DX)))

        b.hook(b.rq(0x9ba608), fail)
        if tag in (44, 30):
            try:
                b.invoke(callback, b.scene, arg)
            except Reject as err:
                assert str(err) == {44: '0x95ea08', 30: '0x95e9f0'}[tag], err
            else:
                raise AssertionError(hex(callback))
        else:
            b.invoke(callback, b.scene, arg)
            assert b.snapshot()['queue'] == [[1000, 0, 0]]
            assert ['stream', 1000, {15: 0xb0, 14: 0xc0}[tag]] in b.actions
    print('4 callback addresses and event identities, 4 mismatched dispatches verified')


def check_tick_source():
    # In frida_audio_map.js the clock is cached on entry to TickHandler.tick.
    # Replay those four activation times with synthetic paths. Read both the
    # tick before its increment and the live clock at the return from play.
    for at in (615, 1550, 87, 3525):
        a = Audio()
        a.send([frame('GameStateInfo', game_state='Setup')] + path(SID, at))
        assert not a.run_frame(at)['humm']
        clocks = []
        a.trace(0x519878, lambda uc, _: clocks.append(a.u32(uc.reg_read(DI) + 64)))
        a.trace(0x4c01de, lambda uc, _: clocks.append(a.u32(a.tick + 64)))
        a.invoke(0x518240, a.client)
        a.invoke(0x3d3630, a.client + 8)
        a.invoke(0x4bfe10, a.scene, a.owner)
        assert clocks == [at, at + 1] and a.snapshot()['humm'][0][0] == SID, clocks
    print('4 tick-entry / live-play clock pairs verified')


def check_buffer_access():
    """Inspect the Arc, mutex and sample loop at the actual player boundary."""
    class NegativeCapacity(Exception):
        pass

    class Probe(Audio):
        def panic(self, uc):
            loc = uc.reg_read(R8)
            assert self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/graphwar_audio_control.rs'
            assert (self.u32(loc + 16), self.u32(loc + 20)) == (430, 83)
            assert self.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'called `Result::unwrap()` on an `Err` value'
            raise NegativeCapacity

        def playback(self, uc):
            super().playback(uc)
            if self.case == 'missing':
                self.wq(uc.reg_read(DI), 0)
            elif self.case == 'empty':
                # Force the empty-map branch after the no-fade query, in this VM only.
                self.wq(self.functions + 0x30, 0)

        def note(self, _, pc):
            self.states.append((pc, self.rq(self.functions), self.u32(self.functions + 16)))

    start = [(0x4c0505, 1, 0)]
    available = start + [(0x4c0520, 1, 0), (0x4c05d3, 2, 1)]
    lookup = [(0x4c09e6, 2, 1), (0x4c06c8, 2, 1)]
    end = [(0x4c0a5d, 2, 1), (0x4c0aaf, 2, 0), (0x4c0ac0, 1, 0)]
    for case, n in [('missing', 4), ('empty', 4), ('full', 0), ('partial', 4), ('negative', -1)]:
        a = Probe()
        a.case = case
        a.states = []
        a.send([frame('GameStateInfo', game_state='Setup')] + path(SID, 100))
        a.hook(a.rq(0x9ba678), a.panic)
        for pc, _, _ in available + lookup + end:
            a.trace(pc, a.note)
        try:
            result = a.run_frame(101, avail=n)
        except NegativeCapacity:
            assert n == -1 and a.states == available
            continue
        assert n >= 0
        count = n if case == 'partial' else 0
        assert a.states == (start if case == 'missing' else available + lookup * count + end), a.states
        lengths = [len(c[1]) for c in a.actions if c[0] == 'buffer']
        assert lengths == ([] if case == 'missing' else [count])
        _, _, phase, _, offset = result['humm'][0]
        assert phase == (0x40800000 if count else 0)
        assert offset == (0x3c75c28f if case in ('empty', 'partial') else 0)

    for text, x, points_count, stop in [('0', 1., 214, 108), ('sin(x)+x/2', 7., 952, 132)]:
        a = Audio()
        a.send([frame('GameStateInfo', game_state='Setup')] + path(SID, 100, text, x))
        assert a.stores == [[SID, points_count]]
        assert a.sample(stop - 1)['revealing'] == [SID]
        assert a.sample(stop)['revealing'] == [] and a.sample(stop)['visible'] == [SID]
    print('5 playback, buffer and lock controls, 2 moving windows verified')


def rows(factory=Audio):
    a = factory()
    yield dict(case='new', files=a.files, pcm=PCM, callbacks=a.callbacks, layout=a.layout, **a.snapshot())
    install_icons(a)
    yield dict(case='master', steps=[a.volume(hidden, value) for hidden, value in
                                    [(True, True), (False, True), (True, False), (False, False),
                                     (False, True), (True, True), (False, False), (True, False),
                                     (False, False), (True, False)]])
    setup = frame('GameStateInfo', game_state='Setup')
    wait = frame('GameStateInfo', game_state='WaitingForFunctions')
    remove = frame('EntityRemoved', entity_id=SID)
    yield dict(case='load', steps=[
        a.send([setup] + [soldier(SID+i) for i in range(14)]),
        a.run_frame(3, connected=False),
        a.run_frame(3), a.run_frame(3),
        a.send([remove, soldier(SID)]),
        a.run_frame(5), a.run_frame(6, stop=[1000, 1014]),
    ])
    a = factory()
    yield dict(case='one-shot', steps=[
        a.send([setup, effect(1, 150), soldier(SID), effect(0, 100),
                effect(2, 135), effect(3, 150)]),
        a.run_frame(100), a.run_frame(110), a.run_frame(120, stop=[1001]),
        a.run_frame(135, frozen=0), a.run_frame(150), a.run_frame(151, stop=[1003]),
        a.send([wait]), a.send([setup]),
    ])
    a = factory()
    yield dict(case='failed-start', steps=[
        a.send([setup, soldier(SID), soldier(SID+1), effect(2, 60)]),
        a.run_frame(50, failed=True), a.run_frame(51), a.run_frame(60),
        # The player is silent, but its entry is still in the future after a rewind.
        a.run_frame(20, stop=[1002]), a.run_frame(60),
    ])
    a = factory()
    yield dict(case='horizontal', steps=[
        a.send([setup] + path(SID, 100) + [effect(0, 101), effect(3, 101)]),
        a.run_frame(100), a.run_frame(101, stop=[1000]), a.run_frame(102, frozen=0),
        a.run_frame(103, frozen=999999999), a.run_frame(104, avail=0),
        a.run_frame(107, avail=14, stop=[1001]), a.run_frame(108), a.run_frame(167),
        a.run_frame(168), a.run_frame(101, frozen=7), a.run_frame(108, frozen=7),
    ])
    a = factory()
    yield dict(case='slope', steps=[
        a.send([setup] + path(SID, 6_010_015, 'sin(x)+x/2', 7.)),
        a.run_frame(6_010_016, avail=11), a.run_frame(6_010_017, avail=133),
        a.run_frame(6_010_018, avail=81, stop=[1000]), a.run_frame(6_010_190),
    ])
    a = factory()
    yield dict(case='overlap', steps=[
        a.send([setup] + path(SID, 100, 'x/3') + path(SID+1, 102, '-x/2', 4.)),
        a.run_frame(101), a.run_frame(103, stop=[1000]), a.run_frame(106),
        a.run_frame(109), a.run_frame(140),
    ])


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    check_callbacks()
    check_tick_source()
    check_buffer_access()
    samples = list(rows())
    jsonl(OUT, samples, write)
    print(len(samples), 'cases,', sum(len(s.get('steps', [])) for s in samples), 'steps')
