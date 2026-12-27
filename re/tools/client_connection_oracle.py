#!/usr/bin/env python3
"""Run the Linux client's real connect, worker, tick, receive and disconnect.

Only thread scheduling and the OS socket operations are scripted. The worker
runs on the 48 bytes captured at spawn. The full event pump retains all 69
subscriptions. Each remote dispatch must run inside the stream mutex.
"""
import gc
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX

from game_client_oracle import ALLOCATION, Client, DI, DX, MASK, SI, SP
from linux_oracle import _require, ROOT, fixture_mode, jsonl
from manager_sync_oracle import Sync
from server_connection_oracle import AGAIN, Server, frame

OUT = ROOT / 'fixtures/client_connection_truth.jsonl'
FD = 42
JOIN = struct.pack('<QQQ', 1, 2, 3)


def assigned_id(m):
    # Linux 2.0.60 disconnect checks the tag at 0x4592eb before reading the ID.
    tag = m.u32(m.conn)
    _require(tag in (0, 1), ("connection id tag", tag))
    return tag, m.u32(m.conn + 4) if tag else None


class Connection(Client):
    wire = Sync.wire
    enqueue = Server.enqueue
    process_events = Server.process_events
    close = Server.close
    write = Server.write

    def __init__(self, seed=77):
        super().__init__(seed, None, False, trace_queue=False)
        self.gsm = self.registry[6][3] + ALLOCATION
        self.functions = self.rq(self.registry[7][3] + ALLOCATION + 24)
        self.stream = self.rq(self.conn + 48)
        self.state = self.rq(self.conn + 72)
        self.worker = self.alloc(48)
        self.bufs, self.fail = {FD: b''}, set()
        self.delivered, self.closed, self.writes, self.remote = [], [], {}, []
        self.ops = []
        # The original logger timestamps malformed data and disconnect reasons.
        for addr, name in self.imports.copy().items():
            if name in ('clock_gettime', 'write'):
                del self.imports[addr]
                self.hook(addr, self.log_time if name == 'clock_gettime' else self.log)
        self.trace(0x3d3841, Sync.dequeue.__get__(self))
        self.trace(0x3e2830, self.dispatch)
        _require(self.rq(0x9bafb0) == 0x5041b0)
        self.decoded, self.results = [], []
        self.trace(0x3d8914, lambda u, _: self.decoded.append(self.rd(u.reg_read(SP), 72)))
        self.trace(0x45a0e1, self.read_result)
        for addr, action in [(0x439e80, self.spawn), (0x43aa80, self.join)]:
            self.hook(addr, action)
        for slot, action in [
            (0x9bafd0, self.connect), (0x9bafd8, self.nonblocking),
            (0x9bafa0, lambda u: self.read(u, True)),
            (0x9bc400, lambda u: self.read(u, False)),
            (0x9bafc0, self.write), (0x9ba980, self.close),
        ]:
            self.imports.pop(self.rq(slot), None)
            self.hook(self.rq(slot), action)

    def log_time(self, uc):
        self.wr(uc.reg_read(SI), struct.pack('<QQ', 1700000000, 0))
        return 0

    @staticmethod
    def log(uc):
        _require(uc.reg_read(DI) == 1)
        return uc.reg_read(DX)

    def spawn(self, uc):
        _require(self.rd(self.state + 21, 1) == b'\1' and self.rd(self.conn + 104, 1) == b'\0')
        env = self.rq(uc.reg_read(SP) + 8)
        _require(self.rd(env, 32) == self.rd(self.conn + 8, 32))
        _require((self.rq(env + 32), self.rq(env + 40)) == (self.stream, self.state))
        _require(self.rq(self.stream) == self.rq(self.state) == 2)
        self.wr(self.worker, self.rd(env, 48))
        self.wr(uc.reg_read(DI), JOIN)
        self.ops.append('spawn')
        return uc.reg_read(DI)

    def join(self, uc):
        _require(self.rd(uc.reg_read(DI), 24) == JOIN)
        _require(self.rq(self.conn + 80) == 0 and self.rd(self.conn + 104, 1) == b'\1')
        _require(self.rq(self.stream) == self.rq(self.state) == 1)
        self.ops.append('join')
        return 0

    def connect(self, uc):
        _require(uc.reg_read(SI) == self.worker and (uc.reg_read(DX), uc.reg_read(CX)) == (30, 0))
        out = uc.reg_read(DI)
        self.wr(out, struct.pack('<IIQ', 0, FD, 0) if self.success else struct.pack('<QQ', 1, AGAIN))
        self.ops.append('connect')
        return out

    def nonblocking(self, uc):
        _require(self.u32(uc.reg_read(DI)) == FD and uc.reg_read(SI) == 1)
        self.ops.append('nonblocking')
        return 0

    def read(self, uc, peek):
        _require(self.u32(self.stream + 16) == 1 and self.u32(uc.reg_read(DI)) == FD)
        if peek and uc.reg_read(DX) == 2:
            self.ops.append('peek')
        return Server.read(self, uc, peek)

    def read_result(self, uc, _):
        result = uc.reg_read(SP) + 0xb0
        tag = self.rq(result) - (1 << 63)
        if self.decoded:
            expected = self.decoded.pop()
            _require(self.rd(result, 72) == expected, "decoded event")
            _require(0 <= tag <= 74)
        else:
            _require(tag in (74, 75))
        self.results.append(tag)

    def dispatch(self, uc, _):
        _require(self.u32(self.stream + 16) == 1)
        _require(uc.reg_read(SI) == self.conn + 56 and uc.reg_read(DX) == self.conn + 64)
        _require(self.rq(self.conn - 8) == 2**64 - 1)
        site = self.rq(uc.reg_read(SP))
        _require(site in (0x45a144, 0x45a1a1, 0x45973a), hex(site))
        self.ops.append('event' if site == 0x45a144 else 'removed')
        self.remote.append(self.rd(uc.reg_read(DI), 72))

    def step(self, op='tick', data=b'', *, fail=False, busy=False, local=None):
        self.delivered.clear()
        self.remote.clear()
        self.ops.clear()
        self.results.clear()
        self.writes.clear()
        self.closed.clear()
        self.fail = {FD} if fail else set()
        if data is None or data:
            self.bufs[FD] = None if data is None else (self.bufs[FD] or b'') + data
        if op == 'start':
            self.invoke(0x518320, self.client)
        elif op in ('success', 'failure'):
            _require(self.rq(self.conn + 80) and self.rq(self.state) == 2)
            self.success = op == 'success'
            self.invoke(0x438880, self.worker)
        elif op == 'disconnect':
            self.invoke(0x516370, self.client)
        else:
            _require(op == 'tick')
            if busy:
                self.wr(self.stream + 16, b'\1')
            self.invoke(0x518240, self.client)
            if local is not None:
                self.enqueue(local)
            self.process_events()
            _require(self.u32(self.stream + 16) == int(busy))
            if busy:
                self.wr(self.stream + 16, b'\0')
        _require(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0)
        _require(self.rq(self.conn - 8) == self.rq(self.gsm - 8) == 0)
        _require(self.u32(self.stream + 16) == self.u32(self.state + 16) == 0)
        _require(self.u32(self.stream + 24) in (MASK, FD))
        _require(not self.decoded and self.rq(self.tick) * 10**9 + self.u32(self.tick + 8) == self.timer)
        reason = None
        if self.rq(self.gsm + 168) != 1 << 63:
            reason = self.rd(self.rq(self.gsm + 176), self.rq(self.gsm + 184)).decode()
        connected, ident = assigned_id(self)
        return dict(op=op, data=None if data is None else data.hex(), fail=fail, busy=busy, local=local,
                    elapsed=self.rq(self.tick + 16) * 10**9 + self.u32(self.tick + 24),
                    results=self.results.copy(),
                    ops=self.ops.copy(), remote=[self.wire(d) for d in self.remote],
                    events=[self.wire(d) for d in self.delivered],
                    writes=self.writes.get(FD, b'').hex(), closed=self.closed.copy(),
                    pending=len(self.bufs[FD] or b''), socket=self.u32(self.stream + 24) == FD,
                    connected=connected, id=ident,
                    state=self.rd(self.state + 21, 1)[0], latch=bool(self.rd(self.conn + 104, 1)[0]),
                    handle=bool(self.rq(self.conn + 80)), game=self.rd(self.gsm + 288, 1)[0],
                    reason=reason, tick=self.u32(self.tick + 64), functions=self.rq(self.functions + 48))

def cases():
    hello = frame('NewConnection', connection_id=92)
    setup = frame('GameStateInfo', game_state='Setup')
    removed = frame('ConnectionRemoved', connection_id=92, reason='请离开')
    request = {'TickRequest': {}}

    def reply(n):
        return frame('TickReply', current_tick=n)

    def trace(seed, script):
        gc.collect()
        c = Connection(seed)
        rows = [c.step(), c.step('start'), c.step()]
        for item in script:
            if isinstance(item, dict):
                rows.append(c.step(**item))
            elif item is None or isinstance(item, bytes):
                rows.append(c.step(data=item))
            else:
                rows.append(c.step(item))
        # The archived integer pair encodes None as (0, 0).
        for row in rows:
            if not row['connected']:
                row['id'] = 0
        return rows

    def run(case, *script):
        # TickRequest and NewPlayerRequest come from two different subscribers
        # of ConnectedToServer. Store each observed delivery AND wire sequence.
        rows = trace(77, script)
        for row, other in zip(rows, trace(12345, script), strict=True):
            if row == other:
                continue
            _require(all(row[k] == other[k] for k in row.keys() - {'events', 'writes'}))
            row['alternate'] = dict(events=other['events'], writes=other['writes'])
        return dict(case=case, steps=rows)

    yield run('failure-retry', 'failure', 'tick', 'tick', 'start', 'success', 'tick',
              hello + setup, 'disconnect', 'tick')
    yield run('reuse', 'success', 'tick', hello, 'disconnect', 'start', 'success',
              'tick', frame('NewConnection', connection_id=98), 'disconnect')
    yield run('fragment', 'success', 'tick', hello[:1], hello[1:2], hello[2:-1],
              hello[-1:] + setup + reply(59), dict(data=reply(125)), 'tick',
              dict(data=reply(500), busy=True), 'tick', 'disconnect', 'disconnect')
    yield run('latch-order', 'success', hello + setup, 'tick', 'disconnect')
    yield run('eof-before-ack', 'success', None, None, 'disconnect')
    yield run('eof-after-ack', 'success', 'tick', hello, None, 'tick', 'disconnect')
    yield run('remote-reason', 'success', 'tick', hello + setup, removed + reply(17),
              'tick', None, 'disconnect')
    yield run('failed-writes', 'success', dict(fail=True), dict(data=hello, fail=True),
              dict(local=request, fail=True), dict(op='disconnect', fail=True))
    yield run('invalid', 'success', 'tick', hello, b'\0\2{}' + reply(87),
              b'\0\1\xff' + reply(99), b'\0\0' + reply(123), 'tick', b'\x10\x01', 'tick')
    yield run('state-gate', 'success', 'tick', hello + setup + reply(888),
              frame('GameStateInfo', game_state='SynchronizingResults') + reply(4444),
              frame('GameStateInfo', game_state='ExecutingResults') + reply(5555),
              setup + reply(59), reply(0xffffffff), 'tick', 'disconnect')
    yield run('function-retention', 'success', 'tick', hello + setup,
              frame('FunctionInfo', owner_id=77, function='x', corrected_function='x'),
              setup, setup + frame('FunctionInfo', owner_id=78, function='0', corrected_function=None),
              setup, 'disconnect')
    yield run('entities', 'success', 'tick', hello + setup,
              frame('PlayerInfo', player_id=1, connection_id=92)
              + frame('SoldierInfo', soldier_id=210, player_id=1)
              + frame('LifeInfo', entity_id=210, alive=True)
              + frame('LifeQueuedDeath', entity_id=210, tick=8)
              + frame('LifeInfo', entity_id=210, alive=False),
              'tick', 'tick', 'tick', 'tick', 'disconnect')


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
