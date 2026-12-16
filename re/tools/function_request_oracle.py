#!/usr/bin/env python3
"""Compare request_fire_function on both images and request_update_function on Linux.

Run Linux through automatic calculation in an otherwise empty room. Android
executes the real map, lookup, retain and queue up to the next phase.
"""
import json
import struct

from module_container_oracle import AndroidOracle, a64c
from unicorn import UC_HOOK_CODE
from state_callbacks_oracle import HIGH, Probe, words
from game_client_oracle import DI, SI, DX
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/function_request_truth.jsonl'
ROSTER = [(10, 1), (20, 2), (30, 1), (0, 0), (0xffffffff, 0xffffffff)]


class AndroidFire(AndroidOracle):
    """Supply the real AArch64 retain body with an actual soldier map and queue."""

    def __init__(self):
        super().__init__()
        self.units = self.rc(72)
        self.modules = self.module_container()
        self.add_module(self.modules, 0x49f18c, self.units)
        self.queue = self.rc(64)
        self.wr(self.queue + 24, struct.pack('<8Q', 0, 8, 0, 0, 0, 8, 0, 0))
        self.wq(self.units + 32, self.queue)
        empty = self.alloc(32)
        self.wr(empty, b'\xff' * 32)
        self.wr(self.units + 48, struct.pack('<6Q', empty, 0, 0, 0, 12345, 67890))
        for sid, pid in ROSTER:
            self.invoke(0x49d2fc, self.units + 24, sid, pid)
        assert self.queued_ids(15) == [sid for sid, _ in ROSTER]
        self.gsm = self.alloc(296)
        self.wq(self.gsm + 216, self.queue)
        self.wq(self.gsm + 224, self.modules)
        # Stop at the following phase. Linux executes the calculation too.
        for pc in (0x3bc2cc, 0x3d7a40, 0x4a7160):
            self.uc.hook_add(UC_HOOK_CODE, self.boundary, begin=pc, end=pc)

    def boundary(self, uc, pc, *_):
        if pc == 0x4a7160:
            self.seen.append('calculate')
            uc.reg_write(a64c.UC_ARM64_REG_PC, uc.reg_read(a64c.UC_ARM64_REG_LR))
        elif pc == 0x3bc2cc:
            self.seen.append('retain')
        else:
            assert self.rq(self.units + 16) == 1 and self.rq(self.queue + 16) == 2**64 - 1
            self.seen.append('fire')

    def queued_ids(self, tag):
        q = self.queue + 24
        cap, buf, head, length = struct.unpack('<4Q', self.rd(q, 32))
        result = []
        for i in range(length):
            p = buf + 72 * ((head + i) % cap)
            assert self.rq(p) == HIGH + tag
            result.append(struct.unpack('<I', self.rd(p + 8, 4))[0])
        self.wq(q + 24, 0)
        return result

    def fire(self, state, server, player, pending):
        self.seen = []
        Probe.ids(self, self.gsm + 72, pending)
        self.wr(self.gsm + 284, bytes([server, 0, 0, 3, state]))
        storage = self.rd(self.gsm + 72, 16)
        self.invoke(0x4ab6c8, self.gsm, player)
        assert self.rd(self.gsm + 72, 16) == storage
        assert self.rq(self.units + 16) == self.rq(self.queue + 16) == 0
        length = self.rq(self.gsm + 88)
        kept = list(struct.unpack(f'<{length}I', self.rd(self.rq(self.gsm + 80), length*4))) if length else []
        return kept, self.queued_ids(33), self.seen


class LinuxRequests(Probe):
    def __init__(self):
        super().__init__()
        for sid, owner in ROSTER:
            self.step(15, words(sid, owner))
        assert self.rq(0x9bac80) == 0x3d3530
        self.active = False
        for pc in (0x3caa20, 0x475519, 0x3d3530, 0x470eb0,
                   0x46ce20, 0x46e580, 0x46e9c0, 0x455e30):
            self.trace(pc, self.boundary)

    def boundary(self, uc, pc):
        if not self.active:
            return
        p = self.gsm + 72
        if pc == 0x3caa20:
            assert uc.reg_read(DI) == p
            self.seen.append('retain')
        elif pc == 0x475519:
            assert self.rd(p, 16) == self.storage
            assert self.rq(self.managers[5] - 8) == self.rq(self.queue + 16) == 0
        elif pc == 0x470eb0:
            self.active = False
            assert self.rq(p + 16) == 0
            self.seen.append('calculate')
        elif pc == 0x3d3530:
            if self.rq(uc.reg_read(SI)) == HIGH + 33:
                assert self.rq(self.managers[5] - 8) == 1
                assert self.rq(self.queue + 16) == 2**64 - 1
                assert self.rq(p + 16) == len(self.before)
                self.seen.append('fire')
        elif pc == 0x455e30:
            assert self.rq(self.managers[5] - 8) == self.rq(self.managers[13] - 8) == 1
            assert self.rq(self.managers[8] - 8) == 2**64 - 1
            self.seen.append('update')
        else:
            self.seen.append({0x46ce20: 'turns', 0x46e580: 'soldiers', 0x46e9c0: 'functions'}[pc])

    def prepare(self, state, server, pending):
        self.before = pending
        self.ids(self.gsm + 72, pending)
        self.storage = self.rd(self.gsm + 72, 16)
        self.wr(self.gsm + 284, bytes([server, 0, 0, 3, state]))
        self.seen = []
        self.active = True

    def finish(self):
        self.active = False
        snap = self.snapshot(self.gsm)
        return dict(events=self.step()['stream'], kept=snap['pending'],
                    after=snap['state'], calls=self.seen)

    def fire(self, android, state, server, player, pending):
        self.prepare(state, server, pending)
        self.invoke_sparse(0x4754c0, self.gsm, player)
        out = self.finish()
        kept, fired, seen = android.fire(state, server, player, pending)
        assert kept == out['kept']
        assert fired == [e['FunctionFire']['soldier_id'] for e in out['events'] if 'FunctionFire' in e]
        assert seen == [k for k in out['calls'] if k != 'soldiers']
        return dict(state=state, player=player, server=server, pending=pending, **out)

    def flush(self, pending):
        self.prepare(2, True, pending)
        self.active = False
        self.invoke_sparse(0x470eb0, self.gsm)
        assert self.rd(self.gsm + 72, 16) == self.storage
        return dict(pending=pending, **self.finish())

    def turns(self, mode, players):
        self.invoke_sparse(0x462d20, self.managers[13], mode)
        for pid, sid in players:
            self.invoke_sparse(0x4638f0, self.managers[13], pid, sid)
        self.step()

    def update(self, state, player, text):
        self.prepare(state, True, [99, 20, 42])
        data = text.encode()
        raw = self.alloc(len(data) + 1)
        self.wr(raw, data + b'\0')
        self.invoke_sparse(0x475f50, self.gsm, player, raw, len(data))
        assert self.rd(self.gsm + 72, 16) == self.storage
        out = self.finish()
        # Simultaneous turns iterate per-process RandomState buckets.
        out['events'].sort(key=lambda e: e['FunctionInfo']['owner_id'])
        return dict(state=state, player=player, text=text, **out)


def rows():
    x = LinuxRequests()
    android = AndroidFire()
    fires = []
    for server in (False, True):
        for state in range(8):
            fires.append(x.fire(android, state, server, 1, [20, 10, 30, 42, 10]))
        for player, pending in [
                (1, []), (1, [10, 30, 10]), (2, [20]), (1, [20, 42]),
                (0, [0, 0, 30]), (0xffffffff, [0xffffffff, 0, 0xffffffff]),
                (1, [42, 20, 10, 42, 30, 20, 10, 10]), (1234, [10, 20, 30]),
                (1, [10, 30] * 12), (1, [42, 10] * 16)]:
            fires.append(x.fire(android, 2, server, player, pending))
    flushes = [x.flush(p) for p in [[], [30, 20, 10, 10, 42], [0, 0xffffffff]]]
    yield dict(roster=ROSTER, fire=fires, flush=flushes)
    for mode, turns in [
            (0, []), (0, [(1, 30), (1, 10)]), (1, [(1, 10), (2, 20), (3, 42)]),
            (1, [(4, 30), (1, 10), (2, 20)]), (1, [(1, 10), (4, 10)]),
            (1, [(0, 0), (0xffffffff, 0xffffffff)])]:
        y = LinuxRequests()
        y.turns(mode, turns)
        updates = [y.update(state, 1, '0.25*sin(x') for state in range(8)]
        for player, text in [(2, 'sqrt(2)'), (2, 'sqrt(2)'), (1, 'π+x'), (1, ''),
                             (0, '  x '), (0xffffffff, '0'), (1234, 'x')]:
            updates.append(y.update(2, player, text))
        yield dict(mode=mode, turns=turns, updates=updates)


def timed_rooms():
    from room_cycle_oracle import Room

    class FastRoom(Room):
        def invoke(self, addr, *args, max_steps=None):
            return self.invoke_sparse(addr, *args)

    for name, submit, ack in [('manual', True, 104), ('late_ack', True, 126), ('timeout', False, 105)]:
        g = FastRoom(False, False, 1., 0., 100)
        # Unowned requests timestamp a diagnostic before returning.
        for addr, symbol in g.imports.copy().items():
            if symbol == 'clock_gettime':
                del g.imports[addr]
                g.hook(addr, lambda uc: g.wr(uc.reg_read(SI), struct.pack('<QQ', 1700000000, 0)) or 0)
            elif symbol == 'write':
                del g.imports[addr]
                g.hook(addr, lambda uc: uc.reg_read(DX))
        g.invoke(0x463170, g.managers[13], 1, 105)
        g.step()
        g.client_request(12, 32, words(70))  # wrong connection
        g.client_request(11, 34, g.string('x-x') + words(70))
        g.advance(104)
        if submit:
            g.client_request(11, 32, words(70))
        else:
            g.advance(105)
        if ack > 105:
            g.client_request(11, 38)
            g.advance(105)
            g.advance(ack)
        g.finish_cycle(11)
        assert len(g.configs) == 1
        yield dict(name=name, right=False, ode=False, wall=1., height=0., start=100, both=False,
                   initial=g.initial, steps=g.steps, timeout=105, omit_pos=False)


def untimed_campaign():
    from campaign_cycle_oracle import TargetRoom

    class CampaignTrace(TargetRoom):
        def open(self, level):
            super().open(level)
            self.visits = []
            for pc in (0x3dee00, 0x475f50, 0x4754c0, 0x3caa20, 0x470eb0,
                       0x3c2bc0, 0x472470, 0x4759f0, 0x4780c0):
                self.trace(pc, self.record)

        def record(self, _, pc):
            self.visits.append([self.u32(self.tick + 64), hex(pc), self.rd(self.gsm + 288, 1)[0]])

    room = CampaignTrace()
    sample = room.play(0, ['0', '-0.142*x'])
    with OUT.with_name('campaign_cycle_truth.jsonl').open() as f:
        assert json.loads(json.dumps(sample)) == json.loads(next(f))
    print('TimerInf level 0 [tick, PC, state]', room.visits)
    expected = [0x3dee00, 0x475f50, 0x3dee00, 0x4754c0, 0x3caa20,
                0x470eb0, 0x3c2bc0, 0x4780c0, 0x3dee00, 0x472470, 0x4759f0]
    assert [int(pc, 16) for _, pc, _ in room.visits] == expected + [0x4780c0] + expected


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    untimed_campaign()
    data = list(rows())
    jsonl(OUT, data, write)
    jsonl(OUT.with_name('early_submit_truth.jsonl'), list(timed_rooms()), write)
    print('fire', len(data[0]['fire']), 'update', sum(len(row['updates']) for row in data[1:]))
