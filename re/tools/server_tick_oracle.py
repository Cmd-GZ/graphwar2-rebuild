#!/usr/bin/env python3
"""Trace the original Linux server's clock handles, peer records and uplink calls.

No host sockets. Advance the simulated server clock on each two-byte peek to
separate the timestamp held across a connection from fresh TickReply reads.
"""

import ipaddress
import re
import struct

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8

from id_maker_oracle import LINUX
from linux_oracle import ROOT, fixture_mode, jsonl
from macos_closures import load
from module_container_oracle import AndroidOracle
from server_connection_oracle import AX, DI, DX, HIGH, SI, LISTENER, Server, V4, V6, frame, words
from server_table_sites import check_android, check_mac

OUT = ROOT / 'fixtures/server_tick.jsonl'


class Tick(Server):
    def __init__(self, **kwargs):
        self.peers, self.waiting = {}, {}
        super().__init__(**kwargs)
        for pc in (0x45b1a0, 0x45b1e6, 0x45b39c, 0x45b3a6, 0x45b40b,
                   0x45b480, 0x45b48f, 0x45b4fd, 0x45b53c, 0x45b546):
            self.trace(pc, self.observe)

    def accept(self, uc):
        if not self.accepted:
            return super().accept(uc)
        fd, ip = self.accepted[0]
        out = super().accept(uc)
        # Give the two otherwise-zero IPv6 u32 fields distinct bytes.
        if ip == V6:
            self.wr(out + 8 + 20, words(0x12345, 7))
        self.waiting[fd] = (self.u32(LINUX), ip, self.rd(out + 8, 32))
        return out

    def nonblocking(self, uc):
        fd = self.u32(uc.reg_read(DI))
        if fd != LISTENER:
            key, ip, raw = self.waiting.pop(fd)
            assert self.u32(LINUX) == key + 1
            self.peers[key] = (fd, ip, raw)
        return super().nonblocking(uc)

    def read(self, uc, peek):
        if peek and uc.reg_read(DX) == 2:
            self.wr(self.tick + 64, words(self.u32(self.tick + 64) + next(self.advances)))
        return super().read(uc, peek)

    def observe(self, uc, pc):
        r = uc.reg_read
        assert self.rq(self.base - 8) == 2**64 - 1
        assert self.rq(self.queue) == 21 and self.rq(self.modules + 8) == 17
        assert self.rq(self.tick - 8) == 0
        now = self.u32(self.tick + 64)
        if pc in (0x45b1a0, 0x45b1e6):
            key = r(DX)
            fd, ip, raw = self.peers[key]
            assert self.rq(self.ban - 24) == 2
            if pc == 0x45b1a0:
                assert self.rq(self.ban - 8) == 2**64 - 1 and r(SI) == self.ban + 48
                packed = ipaddress.ip_address(ip).packed
                assert self.rd(r(CX) + 1, len(packed)) == packed
            else:
                assert self.rq(self.ban - 8) == 0 and r(SI) == self.base + 8
                assert self.rd(r(CX), 32) == raw and self.u32(r(CX) + 32) == fd
            return
        assert self.rq(self.ban - 24) == 1
        if pc in (0x45b39c, 0x45b53c):
            assert self.rq(self.tick - 24) == 1
            return
        assert self.rq(self.tick - 24) == 2
        if pc in (0x45b3a6, 0x45b546):
            assert r(AX) == self.tick - 24
            self.times.append(now)
            if pc == 0x45b3a6:
                self.frames.append([])
        elif pc == 0x45b40b:
            k = r(SI) - 36
            self.key = self.u32(k)
            fd, ip, raw = self.peers[self.key]
            assert k in self.buckets(self.base + 8, 40)
            assert self.rd(k+4, 32) == raw and self.u32(k+36) == fd
            self.stream_ptr = k+36
            if len(self.order) < len(self.frames):
                self.order.append(self.key)
            assert self.order[-1] == self.key
        elif pc in (0x45b480, 0x45b4fd):
            assert r(DI) == self.key and r(DX) == self.stream_ptr
            assert r(CX) == self.base + 104 and r(R8) == self.base + 112
            tag = self.rq(r(SI)) - HIGH
            if pc == 0x45b4fd:
                assert tag == 6 and self.u32(r(SI)+32) == self.key
            self.frames[-1].append([tag, now])
        else:
            assert pc == 0x45b48f and r(DI) == self.base + 56
            assert r(SI) == self.key and r(DX) == self.times[-1]
            self.refreshes.append([len(self.frames)-1, r(DX)])

    def sample(self, case, tick, advances, **kwargs):
        self.times, self.order, self.frames, self.refreshes = [], [], [], []
        self.advances = iter(advances)
        result = self.step(tick, **kwargs)
        assert not self.waiting and next(self.advances, None) is None
        assert len(self.times) == len(self.order)+1 and self.rq(self.tick - 24) == 1
        last = dict(result['last'])
        replies = [[event['TickReply']['current_tick']
                    for event in result['attempts'].get(self.peers[key][0], []) if 'TickReply' in event]
                   for key in self.order]
        return dict(case=case, tick=tick, advances=advances, clocks=self.times, frames=self.frames,
                    refresh=self.refreshes, replies=replies, last=[last.get(k) for k in self.order],
                    closed=sorted(i for i, k in enumerate(self.order) if self.peers[k][0] in result['closed']))


def diagnostics():
    """Keep the ELF's actual formatted messages. Replace only the UTC clock and stdout."""
    server = Server()
    lines = []

    def capture(uc):
        template = server.rd(uc.reg_read(DI), 64).split(b'\0')[0]
        suffix = template[template.index(b'] src/graphwar_remote_event_handler.rs:'):]
        if b':155\n' in suffix:
            assert suffix.endswith(b':155\n')
            line = suffix.decode()
        else:
            head, tail = suffix.split(b'\xc0')
            assert tail == b'\x01\n'
            q = server.rq(uc.reg_read(SI)+16)
            line = head.decode() + server.rd(server.rq(q+8), server.rq(q+16)).decode() + '\n'
        lines.append(line)

    server.hook(0x74b510, lambda uc: server.wr(uc.reg_read(DI), bytes(12)))
    server.hook(0x906630, capture)
    hello = frame('NewConnectionRequest', major_version='2.0', minor_version='60')
    server.step(10, accept=[(23, V6), (24, V4)], receive=[(23, hello), (24, hello)])
    server.step(11, receive=[(23, frame('NewPlayerRequest', connection_id=89))])
    invalid = (frame('NameRequest', entity_id=91, name='test') +
               frame('ChatMessageRequest', entity_id=89, message='hi') +
               frame('Tick', current_tick=0) + frame('GameStateInfo', game_state='Setup') +
               frame('NewConnectionRequest', major_version='0', minor_version='0'))
    result = server.step(12, receive=[(24, invalid)])
    assert result['dispatch'] == [[90, tag] for tag in (59, 70, 0, 30, 4)]
    assert [int(re.search(r'\.rs:(\d+)', s)[1]) for s in lines] == [326, 437, 77, 77, 155]
    return dict(case='logs', lines=lines)


def cases(seed):
    vm = Tick(seed=seed)
    yield vm.sample('empty', 1, [])
    payload = frame('TickRequest')*2
    yield vm.sample('race', 5, [1]*6, accept=[(23, V6), (24, V4)],
                    receive=[(23, payload), (24, payload)])
    yield vm.sample('timeout', 17, [1]*5 + [596], receive=[(23, payload), (24, payload)])
    fd, = [vm.peers[vm.u32(k)][0] for k in vm.buckets(vm.base + 8, 40)]
    yield vm.sample('partial', 1000, [1], receive=[(fd, payload[:1])])
    yield vm.sample('eof', 1001, [1], receive=[(fd, None)])


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    check_android(AndroidOracle())
    versions, _ = load()
    for images in versions.values():
        for g in images.values():
            check_mac(g)
    rows = list(cases(77))
    assert rows == list(cases(97))
    jsonl(OUT, [*rows, diagnostics()], write)
