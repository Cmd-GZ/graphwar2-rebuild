#!/usr/bin/env python3
"""Run both Linux 2.0.60 backend drop paths with real client and server slots.

The Rc/RefCell header, empty ancillary slots and two externally held Rc counts
are synthetic. The game initializes the client, processes the handshake, starts
the server, allocates its channels and drops both fields. The existing probes
substitute OS sockets and thread scheduling, so join records an invocation,
not elapsed time or a worker's successful exit. The initialization-unwind helper
takes constructed inputs here. A live game need not reach it with both slots set.
"""
from pathlib import Path
import struct

from client_connection_oracle import Connection, FD, frame
from game_client_oracle import DI, DX, SI
from linux_oracle import _require as check, fixture_mode, jsonl
from server_lifetime_oracle import EMPTY, Server

OUT = Path(__file__).resolve().parents[1] / 'fixtures/backend_drop_truth.jsonl'
INNER, SLOW = 0x3b7dd0, 0x525f60
DISCONNECT, STOP = 0x516370, 0x44f750
# Start of each field's cleanup, including Option tests on absent fields.
FIELD_SITES = {
    INNER: (0x3b7e0e, 0x3b7e2c, 0x3b7e4d, 0x3b7e55, 0x3b7e5d, 0x3b7e69,
            0x3b7e6e, 0x3b7f73, 0x3b7f8c),
    SLOW: (0x525f9e, 0x525fbc, 0x525fda, 0x525fe8, 0x525ff7, 0x526005,
           0x526024, 0x526123, 0x52612f),
}


def slots(client, server):
    e = Connection()
    if client in ('connected', 'handshake'):
        e.step()
        e.step('start')
        e.step('success')
        e.step()
        if client == 'handshake':
            row = e.step(data=frame('NewConnection', connection_id=92))
            check(row['id'] == 92 and row['socket'], row)
    e.writes.clear()
    e.closed.clear()

    # Server and Connection use the same join address. Switch to server
    # scheduling after the connect thread has joined.
    s = Server(e)
    rc = e.alloc(0x278)
    e.wr(rc, bytes(0x278))
    e.wq(rc + 8, 2)  # one external Weak
    s.backend, s.slot = rc + 0x18, rc + 0x78
    e.wq(s.backend, 2)  # no replay
    e.wq(rc + 0x128, (1 << 63) + 1)  # no LAN
    e.wq(s.slot, 4)  # no server
    for off in (0x1e8, 0x1f0):
        p = e.alloc(24)
        e.wq(p, 2)
        e.wq(rc + off, p)
    if client:
        e.wr(rc + 0x1f8, e.rd(e.client, 72))
        e.client = rc + 0x1f8
        e.handler = e.client + 8
    if server == 'idle':
        e.invoke(0x44f560, s.slot, 1, 4242, 1)
    elif server:
        s.start()
        s.check_capture()
        if server == 'closed':
            e.invoke(0x403550, s.captured[0] + 16)  # worker dropped its receiver
    return e, s, rc


class BorrowPanic(Exception):
    pass


def run(entry, case, client=None, server=None):
    e, s, rc = slots(client, server)
    calls, fields, payloads = [], [], []
    check(e.rq(0x9ba958) == DISCONNECT, 'disconnect GOT')
    phase = []
    e.trace(FIELD_SITES[entry][0], lambda *_: phase.append(len(calls)))
    for pc in FIELD_SITES[entry]:
        e.trace(pc, lambda _, site: fields.append(site))

    def disconnect(uc, _):
        check(uc.reg_read(DI) == rc + 0x1f8, 'wrong client slot')
        calls.append('disconnect')

    def stop(uc, _):
        check(uc.reg_read(DI) == s.slot, 'wrong server slot')
        calls.append('stop')

    def send(uc, _):
        check(uc.reg_read(SI) == s.slot and not e.rq(s.slot + 88), 'stop sender or handle')
        payloads.append(s.string(uc.reg_read(DX)))
        calls.append('send')

    def panic(uc, _):
        loc = uc.reg_read(DI)
        path = e.rd(e.rq(loc), e.rq(loc + 8))
        check((path, *struct.unpack('<II', e.rd(loc + 16, 8))) ==
              (b'src/graphwar_game_client.rs', 118, 57), 'borrow panic location')
        raise BorrowPanic

    e.trace(DISCONNECT, disconnect)
    e.trace(0x4592d0, lambda *_: calls.append('handler'))
    e.trace(e.rq(0x9ba980), lambda *_: calls.append('close'))
    e.trace(STOP, stop)
    e.trace(0x3f3890, send)
    e.trace(0x43aa80, lambda *_: calls.append('join'))
    e.trace(0x9252f0, panic)
    if case == 'borrow':
        e.wq(e.conn - 8, 1)  # held shared borrow at client disconnect
    if case == 'omit':
        # Negative control: preserve automatic field cleanup but suppress
        # the two explicit calls' effects.
        e.hook(DISCONNECT, lambda _: None)
        e.hook(STOP, lambda _: None)
    if case == 'manual':
        e.invoke(0x5147f0, s.backend)
        s.stop()
        check(not e.rq(rc + 0x1f8) and e.u32(s.slot) == 4, 'manual clear')
    before = len(calls)
    ptr = e.alloc(8)
    e.wq(ptr, rc)
    try:
        e.invoke(entry, rc if entry == INNER else ptr, max_steps=5_000_000)
    except BorrowPanic:
        check(case == 'borrow' and calls == ['disconnect'] and not fields, calls)
        return dict(entry=hex(entry), case=case, calls=calls, trap='graphwar_game_client.rs:118:57')

    check(case != 'borrow', 'missing borrow panic')
    check(tuple(fields) == FIELD_SITES[entry], fields)
    check(e.rq(rc + 8) == (2 if entry == INNER else 1), 'outer weak count')
    for off in (0x1e8, 0x1f0):
        check(e.rq(e.rq(rc + off)) == 1, 'config/subscription count')
    connected = client in ('connected', 'handshake')
    active = server in ('live', 'closed')
    omitted = case == 'omit'
    expected = ['disconnect', 'handler'] if client else []
    if connected:
        expected.append('close')
    if server:
        expected.append('stop')
    if active:
        expected.extend(['send', 'join'])
    if omitted:
        expected = ['disconnect', 'stop', 'close']
    check(calls == expected and (case != 'manual' or len(calls) == before), calls)
    check(phase == [2 if omitted else len(calls)], 'cleanup began before shutdown finished')
    check(e.closed == ([FD] if connected else []), e.closed)
    removed = frame('ConnectionRemoved', connection_id=92, reason=None)
    check(e.writes == ({FD: removed} if client == 'handshake' and not omitted else {}), e.writes)
    check(payloads == (['stop'] if active and not omitted else []), payloads)
    worker = []
    if active:
        check(s.steps == [['spawn', 'room-auto'], ['pthread_detach' if omitted else 'join', 1]], s.steps)
        if server != 'closed':
            if not omitted:
                worker.append(s.read())
            check(s.read() == EMPTY, 'unexpected queued command')
    else:
        check(not s.steps, s.steps)
    check(worker == (['stop'] if server == 'live' and not omitted else []), worker)
    return dict(entry=hex(entry), case=case, client=client, server=server,
                manual=calls[:before], calls=calls[before:], fields=[hex(pc) for pc in fields],
                wire=e.writes.get(FD, b'').hex(), sent=payloads, received=worker, thread=s.steps)


def cases():
    for entry in (INNER, SLOW):
        yield run(entry, 'empty')
        yield run(entry, 'offline', 'offline')
        yield run(entry, 'before_ack', 'connected')
        yield run(entry, 'client', 'handshake')
        yield run(entry, 'unstarted', None, 'idle')
        yield run(entry, 'server', None, 'live')
        yield run(entry, 'both', 'handshake', 'live')
        yield run(entry, 'closed', 'handshake', 'closed')
        yield run(entry, 'manual', 'handshake', 'live')
        yield run(entry, 'borrow', 'offline', 'live')
        run(entry, 'omit', 'handshake', 'live')  # control is not a golden observation


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
