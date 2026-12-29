#!/usr/bin/env python3
"""Run Linux broker process through the real frame decoder and map mutations.

The worker uses the stubs in broker_lifetime_oracle.py. Fake only the underlying
TCP reads, clock and logging in process. Stop before any non-returning event
assertion. All input is local and synthetic, passed directly to the emulator.
"""
import json
import struct

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX, UC_X86_REG_RSI as SI, UC_X86_REG_RSP as SP,
)

from broker_lifetime_oracle import ABSENT, DIRECT, Lifetime
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from server_connection_oracle import Server


class UnexpectedEvent(Exception):
    pass


def frame(text):
    body = text.encode()
    return struct.pack('>H', len(body)) + body


def info(room='a', addr='192.0.2.1:36412', state='Setup'):
    return json.dumps(dict(GameInfo=dict(game_info=dict(
        room_name=room, game_state=state, current_player_count=2, address=addr,
        axis_mode='EveryUnit', function_mode='NormalFunction', turn_mode='SequentialTurns',
        time_mode='Timer1m', locked=False))), separators=(',', ':'))


class Feed(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.bufs = {}
        for addr, name in self.imports.copy().items():
            if name == 'clock_gettime':
                self.imports.pop(addr)
                self.hook(addr, self.clock)
        self.life = Lifetime(self)
        self.tail = b''
        self.life.run('start', DIRECT)
        self.life.run('worker')
        self.slot = self.life.slot
        self.hook(self.rq(0x9bafa0), lambda u: self.read(u, True))
        self.hook(self.rq(0x9bc400), lambda u: self.read(u, False))
        for slot in [0x9ba768, 0x9ba770]:
            self.hook(self.rq(slot), lambda _: None)
        self.hook(self.rq(0x9ba718), lambda u: self.wr(u.reg_read(DI), struct.pack('<3Q', 0, 1, 0)))
        self.trace(0x4589e6, self.drain)
        self.trace(0x458fd8, self.unexpected)

    def clock(self, uc):
        self.wr(uc.reg_read(SI), struct.pack('<QQ', 98765, 451))
        return 0

    def read(self, uc, peek):
        assert uc.reg_read(DI) == self.life.arc + 72
        assert self.u32(self.life.arc + 16) == 1
        if peek and uc.reg_read(DX) == 2:
            self.count += 1
        if self.eof and not self.bufs.get(37):
            self.bufs[37] = None
        return Server.read(self, uc, peek)

    def drain(self, uc, _):
        result = uc.reg_read(SP) + 0x60
        self.drained = None if self.rq(result) == 1 << 63 else self.rq(result + 16)

    def unexpected(self, uc, _):
        location = uc.reg_read(DX)
        assert self.rd(self.rq(location), self.rq(location + 8)) == b'src/graphwar_server_broker_handler.rs'
        assert self.u32(location + 16) == 129 and self.u32(location + 20) == 22
        raise UnexpectedEvent

    def rooms(self):
        result = []
        for key in self.buckets(self.slot + 8, 104):
            value = key + 32
            name = self.rd(self.rq(value + 8), self.rq(value + 16)).decode()
            assert self.invoke(0x458030, self.slot, key) == value
            result.append(name)
        assert len(result) == self.rq(self.slot + 32)
        return sorted(result)

    def tick(self, case, *frames, repeat=1, cut=0, eof=False):
        wire = self.tail + b''.join(map(frame, frames)) * repeat
        self.tail = wire[len(wire) - cut:]
        self.bufs[37] = (self.bufs.get(37) or b'') + wire[:len(wire) - cut]
        self.count = 0
        self.eof = eof
        self.life.steps.clear()
        self.drained = 'skipped'
        unexpected = False
        try:
            self.invoke(0x4588d0, self.slot, max_steps=8000000)
        except UnexpectedEvent:
            unexpected = True
        return dict(case=case, frames=frames, repeat=repeat, cut=cut, eof=eof,
                    remaining=len(self.bufs[37] or b''), peeks=self.count,
                    drained=self.drained, unexpected=unexpected, rooms=self.rooms(),
                    closed='close' in self.life.steps, connected=self.life.nanos() != ABSENT)


def rows():
    f = Feed()
    yield f.tick('idle')
    yield f.tick('header', info(), cut=len(frame(info())) - 1)
    yield f.tick('body', cut=17)
    yield f.tick('complete')
    yield f.tick('replace', info('b'), info('c', '[2001:db8::2]:3000'))
    yield f.tick('removed', '{"GameRemoved":{"game_address":"[2001:db8::2]:3000"}}')
    yield f.tick('absent', '{"GameRemoved":{"game_address":"[2001:db8::2]:3000"}}')
    for state in ('Connecting', 'WaitingForFunctions', 'CalculatingResults',
                  'SynchronizingResults', 'ExecutingResults', 'EndingGame', 'Disconnected'):
        yield f.tick(state, info('before'), info('state', state=state))
    yield f.tick('invalid', info('before'), '{}', info('after'))
    yield f.tick('resume')
    yield f.tick('invalid-address', info('bad', 'not-a-room'), info('valid'))
    yield f.tick('resume-valid')
    yield f.tick('burst', info('many'), repeat=132)
    yield f.tick('final-data', info('last'), eof=True)
    yield f.tick('disconnected')
    f = Feed()
    yield f.tick('fresh', info('again'))
    yield f.tick('eof', eof=True)
    f = Feed()
    yield f.tick('other', '{"GameHeartbeat":{}}')


def verified_rows():
    """Recreate all inputs and expected observations before using any subset."""
    if not __debug__:
        raise SystemExit("run the broker oracle with Python assertions enabled")
    cases = list(rows())
    jsonl(ROOT / "fixtures/broker_events_truth.jsonl", cases, False)
    if len(cases) != 24 or [c["case"] for c in cases if c["unexpected"]] != ["other"]:
        raise AssertionError("unexpected broker coverage")
    return cases


def main():
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/broker_events_truth.jsonl', list(rows()), write)


if __name__ == '__main__':
    main()
