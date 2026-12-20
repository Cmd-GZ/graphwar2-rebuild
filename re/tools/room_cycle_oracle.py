#!/usr/bin/env python3
"""Exercise the original server receive loop, shot calculator, subscriptions and timers.

Use a fresh 22-module 0x517690 table for each case with the server flag on #7.
Keep 0x3dee00, 0x3d3630 and the actual game callbacks intact. Supply no
socket traffic or art. Store only public events, scalar fields and digests.
"""
import functools
import gc
import struct

from game_client_oracle import SI
from id_maker_oracle import LINUX
from level_generator_oracle import Oracle
from linux_oracle import ROOT, fixture_mode, jsonl
from manager_sync_oracle import HIGH, words
from state_callbacks_oracle import Probe

OUT = ROOT / 'fixtures/room_cycle_truth.jsonl'


@functools.lru_cache(maxsize=16)
def digest(data):
    h = 0xcbf29ce484222325
    for byte in data:
        h = (h ^ byte) * 0x100000001b3 & ((1 << 64) - 1)
    return f'{h:016x}'


class RoomSnapshot:
    """Read #7, #12 and the copied shot vectors in either module container."""

    triggers = Probe.triggers

    def grid(self, arc):
        assert self.rq(arc+40) == 600_000
        return self.rd(self.rq(arc+32), 600_000)

    def results(self):
        length, base = self.rq(self.gsm+64), self.rq(self.gsm+56)
        assert length < 20
        out = []
        for i in range(length):
            p = base+32*i
            tag = self.rq(p)
            if tag < HIGH:
                n = self.rq(p+16)
                assert n <= tag and n < 100_000
                out.append(['path', self.u32(p+24), n, digest(self.rd(self.rq(p+8), 16*n))])
            elif tag == HIGH:
                out.append(['obstacle', self.u32(p+24), self.u32(p+28), self.rq(p+8), self.rq(p+16)])
            elif tag == HIGH+1:
                out.append(['hit', self.u32(p+8), self.u32(p+12)])
            else:
                assert tag == HIGH+2
                out.append(['miss', self.u32(p+16), self.u32(p+20), self.rq(p+8)])
        return out

    def snapshot_room(self):
        def ids(off):
            length = self.rq(self.gsm+off+16)
            assert length <= 8
            return [self.u32(self.rq(self.gsm+off+8)+4*i) for i in range(length)]

        return dict(ids=self.u32(LINUX), phase=self.rd(self.gsm+288, 1)[0],
                    turn=self.u32(self.gsm+280), winner=self.rd(self.gsm+287, 1)[0],
                    back=self.u32(self.gsm+196) if self.u32(self.gsm+192) else None,
                    pending=ids(72), sync=ids(96), triggers=self.triggers(self.gsm+232),
                    grid=digest(self.grid(self.mask)), shots=self.results())


class Room(RoomSnapshot, Probe):
    def __init__(self, right, ode, wall, height, start, omit_pos=False, *, both=False, seed=77):
        super().__init__(seed)
        self.bind_function_math()
        self.invoke = functools.partial(self.invoke, max_steps=60_000_000)
        self.imports.pop(self.rq(0x9bbed0))
        self.hook(self.rq(0x9bbed0), Oracle.sincos.__get__(self))
        self.trace(0x3c2bc0, self.capture_config)
        self.configs = []
        self.steps = []
        self.ode = ode
        self.mask = self.rq(self.managers[12]+24)
        self.wr(self.gsm+284, b'\1')
        self.step(30, words(1))
        assert self.u32(LINUX) == 70
        for conn in (11, 12):
            self.step(5, words(conn))
            self.client_request(conn, 8, words(conn))
        assert self.u32(LINUX) == 76
        if ode:
            self.step(46, words(1))
        if wall:
            self.step(40, struct.pack('<ddd', 0., 0., float(wall)))
        if both:
            self.invoke(0x462d20, self.managers[13], 1)
        for sid in ([71, 74] if right else [74, 71]):
            x, y = (-4., 0.) if sid == 71 else (4., height)
            if not omit_pos or sid == 74:
                self.step(26, struct.pack('<dddI', x, y, .4, sid))
            self.invoke(0x454b40, self.managers[11], sid, 1, 0)
            self.invoke(0x4638f0, self.managers[13], sid-1, sid)
        self.wr(self.tick+64, words(start))
        self.invoke(0x4780c0, self.gsm, 2)
        self.step()
        self.steps = []
        self.initial = self.snapshot_room()

    def capture_config(self, uc, _):
        addr = uc.reg_read(SI)
        step, copy, *tables = struct.unpack('<d6Q', self.rd(addr, 56))
        assert step == 0.01
        assert tables == [self.rq(self.managers[i]+off)
                          for i, off in [(6, 16), (11, 16), (13, 24), (8, 24), (10, 24)]]
        assert self.mask != copy and self.rq(self.mask+32) != self.rq(copy+32)
        assert self.grid(self.mask) == self.grid(copy)
        flags = self.rd(addr+56, 4)
        assert flags == bytes((1, self.ode, 1, 0)), flags
        self.configs.append(flags.hex())

    def record(self, event, stream, conn=None):
        self.steps.append(dict(conn=conn, event=event, stream=stream, after=self.snapshot_room()))

    def client_request(self, conn, tag, body=b''):
        data = (struct.pack('<Q', HIGH+tag) + body).ljust(72, b'\0')
        raw = self.alloc(72)
        self.wr(raw, data)
        event = self.wire(data)
        # None of these events sends a direct tick reply on the unused stream.
        self.invoke(0x3dee00, conn, raw, self.alloc(128), self.gsm+216, self.gsm+224)
        self.record(event, self.step()['stream'], conn)

    def advance(self, now):
        row = self.step(0, words(now), tick=now)
        self.record(row['event'], row['stream'])

    def turn_cycle(self, right, text, timeout=None):
        cid, pid = (12, 73) if right else (11, 70)
        if text is not None:
            self.client_request(cid, 34, self.string(text)+words(pid))
        if timeout is None:
            self.client_request(cid, 32, words(pid))
        else:
            self.invoke(0x463170, self.managers[13], 1, timeout)
            self.step()
            self.advance(timeout-1)
            self.advance(timeout)
        self.finish_cycle(cid)

    def finish_cycle(self, cid):
        if self.steps[-1]['after']['sync']:
            for c in (cid, cid, 23-cid):
                self.client_request(c, 38)
        step = self.steps[-1]
        end, = step['after']['triggers']
        ticks = {end[0]}
        for event in step['stream']:
            payload, = event.values()
            for field in ('tick', 'start_tick', 'active_tick', 'death_tick'):
                if field in payload:
                    ticks.add(payload[field])
        # Compare the boundary and its predecessor. The empty result is due next tick.
        for now in sorted(ticks | {t-1 for t in ticks}):
            if now > self.u32(self.tick+64):
                self.advance(now)
        back = self.steps[-1]['after']['back']
        if back is not None:
            self.advance(back)
            self.advance(back+1)


def cases():
    for name, text, right, ode, wall, height, start in [
        ('straight', '0', False, False, False, 0., 0),
        ('wall', '0', False, False, True, 0., 0),
        ('high', '0', False, False, False, 4., 74),
        ('right', 'x-x', True, False, False, 0., 1200),
        ('ode', '1', False, True, False, 0., 100),
        ('ode_right', '0', True, True, False, 0., 950),
        ('invalid', 'x/', False, False, False, 0., 11),
        ('empty', None, False, False, False, 0., 25),
        ('timeout', None, False, False, False, 0., 100),
        ('timeout_ode', None, True, True, False, 0., 100),
        ('timeout_wall', 'x-x', False, False, True, 0., 100),
        ('no_position', '0', False, False, False, 0., 78),
    ]:
        gc.collect()
        timeout = start+5 if name.startswith('timeout') else None
        omit_pos = name == 'no_position'
        g = Room(right, ode, wall, height, start, omit_pos)
        g.turn_cycle(right, text, timeout)
        assert len(g.configs) == 1
        yield dict(name=name, right=right, ode=ode, wall=float(wall), height=height, start=start, both=False,
                   initial=g.initial, steps=g.steps, timeout=timeout, omit_pos=omit_pos)


    # Two Linux hash seeds give opposite bucket orders in the turn manager.
    for name, radius in [('draw', 0.), ('through', .2), ('blocked', 1.)]:
        orders = set()
        for seed in (1, 77):
            gc.collect()
            g = Room(False, False, radius, 0., 0, both=True, seed=seed)
            orders.add(tuple(g.initial['pending']))
            for cid, pid in [(11, 70), (12, 73)]:
                g.client_request(cid, 34, g.string('0')+words(pid))
                g.client_request(cid, 32, words(pid))
            g.finish_cycle(12)
            assert len(g.configs) == 1
            yield dict(name=name, right=False, ode=False, wall=radius, height=0., start=0,
                       initial=g.initial, steps=g.steps, both=True, seed=seed)
        assert orders == {(71, 74), (74, 71)}


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
