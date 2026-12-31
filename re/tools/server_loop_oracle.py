#!/usr/bin/env python3
"""Drive the original Linux game_server_thread from construction to final pump.

The clock and the channel and OS boundaries are scripted.  We never call
tick, command handlers, event processing or shutdown on behalf of the server.
"""
import struct

from manager_sync_oracle import Sync
from server_connection_oracle import (
    ALLOCATION, DI, DX, HIGH, MASK, PORT, ROOT, SI, SP, START, V4, Server, frame,
    fixture_mode, jsonl, words,
)

OUT = ROOT / 'fixtures/server_loop_truth.jsonl'
T = 16_666_666


class Thread(Server):
    def __init__(self, samples, counter, edited=False, join=False, *, single=False):
        self.edited = edited
        self.join = join
        self.samples = samples
        self.counter = counter
        self.steps = []
        self.commands = []
        self.pumps = []
        super().__init__(single=single)

    def start_thread(self):
        self.trace(0x451a72, self.at_port)
        self.hook(0x3f6680, self.send_port)
        self.hook(0x3faf60, self.receive)
        self.hook(self.rq(0x9bbcf8), self.sleep)
        self.trace(0x451b49, self.begin)
        self.trace(0x4524da, self.resample)
        self.trace(0x451bd3, self.due)
        self.trace(0x51987d, self.increment)
        self.trace(0x519880, self.written)
        self.trace(0x3d3630, self.pump)
        self.trace(0x45250c, self.check_players)
        self.trace(0x45258a, self.nonempty)
        self.trace(0x45266f, self.stop)
        self.trace(0x4527a1, self.done)
        self.hook(0x4527a1, lambda _: 0)
        for addr, name in self.imports.copy().items():
            if name == 'clock_gettime':
                del self.imports[addr]
                self.hook(addr, lambda u: self.wr(u.reg_read(SI), struct.pack('<QQ', 1700000000, 0)) or 0)
            elif name == 'write':
                del self.imports[addr]
                self.hook(addr, lambda u: u.reg_read(DX))
        self.invoke_sparse(0x4500c0, 0, 0, 0, 0, 0, 0)
        assert len(self.steps) == len(self.samples)
        streams = [self.wire(v) for v in self.delivered]
        for step in reversed(self.steps + [self.end]):
            ix = step.pop('stream_at')
            step['stream'] = streams[ix:]
            del streams[ix:]

    def at_port(self, uc, pc):
        self.server = uc.reg_read(SP) + 0x138
        self.handler = self.server + 32
        self.queue = self.rq(self.handler)
        self.modules = self.rq(self.server + 88)
        self.check_server()
        self.wr(self.tick + 64, words(self.counter))
        assert not self.rq(self.server + 16)
        assert self.name(self.gsm) == 'Graphwar Game'
        if self.edited:
            # Inject non-default, live values before resetting modes.
            self.wr(self.gsm + 192, words(1, 3750, 1, 42))
            self.wr(self.gsm + 285, bytes([1, 1]))
            for offset, ids in ((72, [12, 17]), (96, [21])):
                p = self.alloc(4 * len(ids))
                self.wr(p, words(*ids))
                self.wr(self.gsm + offset, struct.pack('<3Q', len(ids), p, len(ids)))

    def name(self, p):
        n = self.rq(p + 16)
        return self.rd(self.rq(p + 8), n).decode() if n else ''

    def send_port(self, uc):
        ret = uc.reg_read(DI)
        assert self.rq(uc.reg_read(SP)) == 0x451a9e
        assert self.u32(uc.reg_read(DX) + 8) & 65535 == PORT
        self.wq(ret, HIGH)
        return ret

    def begin(self, uc, pc):
        if self.steps:
            self.snapshot()
        # Observe updates independently of the previous iteration.
        self.wr(self.rq(self.server + 104) + 21, b'\0')
        first, batch, second = self.samples[len(self.steps)]
        if self.join and len(self.steps) < 2:
            if not self.steps:
                self.accepted.append((8, V4))
                self.bufs[8] = frame('NewConnectionRequest', major_version='2.0', minor_version='60')
            else:
                self.bufs[8] = frame('NewPlayerRequest', connection_id=89)
        assert self.rq(self.tick - 8) == 0
        self.timer = START + first
        self.commands.extend(batch)
        self.steps.append(dict(first=first, send=batch, second=second, tick=False, read=[],
                               sleep=None, periodic=0, stream_at=len(self.delivered)))

    def receive(self, uc):
        out = uc.reg_read(DI)
        if self.commands:
            command = self.commands.pop(0)
            self.steps[-1]['read'].append(command)
            self.wr(out, Sync.string(self, command))
        else:
            self.wq(out, HIGH)
        return out

    def resample(self, uc, pc):
        assert self.steps[-1]['second'] is not None
        self.timer = START + self.steps[-1]['second']

    def sleep(self, uc):
        assert self.rq(self.tick - 8) == 2**64 - 1
        self.steps[-1]['sleep'] = uc.reg_read(DI) * 10**9 + uc.reg_read(SI)

    def due(self, uc, pc):
        assert self.rq(self.tick - 8) == 2**64 - 1
        self.steps[-1]['tick'] = True

    def increment(self, uc, pc):
        assert uc.reg_read(DI) == self.tick and self.steps[-1]['tick']
        self.next_tick = (self.u32(self.tick + 64) + 1) & MASK

    def written(self, uc, pc):
        assert self.u32(self.tick + 64) == self.next_tick

    def pump(self, uc, pc):
        assert self.rq(self.tick - 8) == 0
        self.pumps.append([len(self.steps), hex(self.rq(uc.reg_read(SP)))])

    def check_players(self, uc, pc):
        assert self.pumps[-1] == [len(self.steps), '0x451be5']
        self.steps[-1]['periodic'] = 1

    def nonempty(self, uc, pc):
        self.steps[-1]['periodic'] = 2

    def snapshot(self):
        step = self.steps[-1]
        if self.edited:
            def ids(offset):
                p, n = self.rq(self.gsm + offset + 8), self.rq(self.gsm + offset + 16)
                return [self.u32(p + i * 4) for i in range(n)]

            step['extra'] = dict(pending=ids(72), sync=ids(96), reset=bool(self.rd(self.gsm + 285, 1)[0]),
                                 times=list(struct.unpack('<4I', self.rd(self.gsm + 192, 16))))
        step.update(dirty=bool(self.rd(self.rq(self.server + 104) + 21, 1)[0]),
                    name=self.name(self.gsm), default=self.name(self.server),
                    locked=bool(self.rd(self.gsm + 286, 1)[0]), running=bool(self.rd(self.server + 112, 1)[0]),
                    counter=self.u32(self.tick + 64),
                    elapsed=self.rq(self.tick + 16) * 10**9 + self.u32(self.tick + 24),
                    queue=self.rq(self.queue + ALLOCATION + 24))

    def stop(self, uc, pc):
        self.snapshot()
        self.end = dict(stream_at=len(self.delivered))

    def done(self, uc, pc):
        self.wq(uc.reg_read(SP), 0xdeadbeef)


def cases():
    yield 'equal', 0, [
        (T, ['name_算术'], T), (T + 1, [], None), (T + 1, ['stop', 'name_尾声'], T + 2)]
    yield 'cross', 58, [
        (T - 1, ['name_'], T + 1), (T + 1, [], None), (2*T + 1, [], None),
        (2*T + 2, ['stop'], 3*T + 4)]
    yield 'catchup', 299, [
        (2*T + 1, ['reset_modes'], None), (2*T + 1, [], None), (2*T + 1, [], 2*T + 1),
        (3*T + 1, [], None), (3*T + 1, ['stop'], 3*T + 1)]
    yield 'periodic', 598, [
        (2*T + 1, [], None), (2*T + 1, [], None), (2*T + 1, ['stop'], 2*T + 4)]
    yield 'wrap', MASK, [(T + 1, [], None), (T + 2, ['stop'], T + 3)]
    yield 'reset', 145, [
        (0, ['name_房间', 'reset_modes', 'level_6', 'ignored', 'stop', 'name_'], 2)]
    yield 'join', 298, [(2*T + 1, [], None), (2*T + 1, [], None), (2*T + 1, ['stop'], 2*T + 4)]
    yield 'exit', 0, [(0, ['stop'], 0)]
    yield 'drain', 0, [
        (0, ['level_', 'stopx', 'name_a', 'reset_modes'], 2),
        (T, ['STOP', 'name_b', 'name_x_y'], T),
        (T + 1, [], None), (T + 1, ['stop'], T + 2)]


def rows():
    for case, counter, samples in cases():
        t = Thread(samples, counter, case == 'reset', case == 'join')
        assert not t.commands
        assert t.pumps == [[i, '0x451be5'] for i, s in enumerate(t.steps, 1) if s['tick']] + [
            [len(samples), '0x4527a1']]
        yield dict(case=case, counter=counter, steps=t.steps, shutdown=t.end['stream'])


def full_run():
    # No tick counter injection, one long interval, no intervening clock advance.
    now = 600 * T + 1
    t = Thread([(now, ['stop'], None)] + [(now, [], None)] * 599 + [(now, [], now)], 0)
    assert [s['counter'] for s in t.steps] == [*range(1, 601), 600]
    assert [s['counter'] for s in t.steps if s['periodic']] == [300, 600]
    asks = [s['counter'] for s in t.steps if {'TickRequest': {}} in s['stream']]
    assert asks == list(range(60, 601, 60))
    assert t.steps[-1]['read'] == ['stop']
    print('600 ticks', t.steps[-1]['elapsed'], 'ns, wait', t.steps[-1]['sleep'], 'requests', asks)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    full_run()
    data = list(rows())
    jsonl(OUT, data, write)
    print('iterations', sum(len(r['steps']) for r in data), 'events',
          sum(len(r['shutdown']) + sum(len(s['stream']) for s in r['steps']) for r in data))
