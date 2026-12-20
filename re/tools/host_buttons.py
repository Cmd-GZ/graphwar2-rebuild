#!/usr/bin/env python3
"""Exercise Linux local-room commands through the original root and client.

Stub server creation, connecting, the final Godot screen switch and the fire
callee. Keep the backend button match, module lookups and queue operations.
"""
import argparse
import struct

from add_bot_oracle import CONNECTION, SITES, levels
from linux_oracle import LinuxOracle, UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI
from linux_oracle import UC_X86_REG_RDX as DX, UC_X86_REG_RSP as SP
from module_container_oracle import targets


class Buttons(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.root = self.alloc(0x1800)
        self.backend = self.rc(0x550)
        self.client = self.backend + 0x1f8
        self.wq(self.root + 0x1668, self.backend)
        self.modules = self.module_container()
        self.conn = self.rc(128)
        add, = [entry for name, _, entry, *_ in targets('x86') if name == CONNECTION]
        self.add_module(self.modules, add, self.conn)
        self.queue = self.rc(64)
        self.events = self.alloc(72 * 8)
        self.wq(self.client + 64, self.modules)
        self.text = 'sin(x) + 2'.encode()
        ptr = self.alloc(len(self.text))
        self.wr(ptr, self.text)
        self.wr(self.backend + 24 + 0xe0, struct.pack('<3Q', len(self.text), ptr, len(self.text)))
        self.actions = []
        self.hook(0x5148a0, self.server)
        self.hook(0x515590, self.local)
        self.hook(0x3af850, self.screen)
        self.hook(0x516510, self.fire)
        for pc in (0x514a10, 0x516970, 0x3d3530, 0x515dc0):
            self.trace(pc, self.visit)

    def server(self, uc):
        assert uc.reg_read(DI) == self.backend + 24 and self.rq(self.backend + 16) == 2**64 - 1
        self.actions.append(('server', uc.reg_read(SI) & 0xffff, uc.reg_read(DX) & 0xffff))

    def local(self, uc):
        assert uc.reg_read(DI) == self.backend + 24 and self.rq(self.backend + 16) == 2**64 - 1
        self.actions.append('connect')

    def screen(self, uc):
        assert uc.reg_read(DI) == self.root + 0x1638 and self.rq(self.backend + 16) == 0
        self.actions.append(self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode())

    def fire(self, uc):
        assert uc.reg_read(DI) == self.client and self.rq(self.backend + 16) == 2**64 - 1
        assert self.rd(uc.reg_read(SI), uc.reg_read(DX)) == self.text
        assert uc.reg_read(SI) != self.rq(self.backend + 24 + 0xe8)
        self.actions.append('fire')

    def visit(self, uc, pc):
        assert self.rq(self.backend + 16) == 2**64 - 1
        if pc == 0x3d3530:
            assert uc.reg_read(DI) == self.queue + 24 and self.rq(self.queue + 16) == 2**64 - 1
            self.actions.append('queue')
        elif pc == 0x516970:
            assert uc.reg_read(DI) == self.client
            self.actions.append(('bot', self.rq(uc.reg_read(SP)) - 6, uc.reg_read(SI)))
        elif pc == 0x514a10:
            assert uc.reg_read(DI) == self.backend + 24
            self.actions.append('backend')
        else:
            raise AssertionError('backend processed inside a command')

    def press(self, cmd, expected, payload=None):
        self.wr(self.queue + 24, struct.pack('<8Q', 8, self.events, 0, 0, 0, 8, 0, 0))
        refs = (self.backend, self.queue, self.conn, self.modules)
        before = [self.rd(rc, 24) for rc in refs]
        self.actions.clear()
        ptr = self.alloc(len(cmd))
        self.wr(ptr, cmd.encode())
        self.invoke(0x3b0830, self.root, ptr, len(cmd))
        assert self.actions == expected, (cmd, self.actions, expected)
        assert before == [self.rd(rc, 24) for rc in refs]
        assert self.rq(self.queue + 48) == int(payload is not None)
        if payload:
            output = self.alloc(24)
            self.invoke(0x504500, output, self.events)
            assert self.rd(self.rq(output + 8), self.rq(output + 16)) == payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    e = Buttons()
    for present, port in ((0, 0), (1, 0), (1, 35245), (1, 65535)):
        e.wr(e.root + 0x16f8, struct.pack('<HH', present, port))
        e.press('create_game', [('server', present, port), 'connect'])
    for installed, connected in ((False, False), (True, False), (True, True)):
        e.wq(e.client, e.queue if installed else 0)
        e.wr(e.conn + 24, struct.pack('<II', connected, 74))
        for tier, (site, level) in enumerate(zip(SITES, levels(e), strict=True)):
            calls = [('bot', site, level)] if installed else []
            payload = None
            if connected:
                calls.append('queue')
                payload = b'{"NewBotRequest":{"connection_id":74,"level":%d}}' % level
            e.press(f'add_bot_{tier}', [*calls, 'GameSetup'], payload)
        for other in ('add_bot_6', 'show_local', 'show_global', 'lock_game',
                      'toggle_chat', 'play_replay', 'unmatched', ''):
            e.press(other, ['backend'])
        e.press('start_game', ['backend', 'queue'] if installed else ['backend'],
                b'{"GameStartRequest":{}}' if installed else None)
        e.press('fire', ['backend', 'fire'] if installed else ['backend'])
    print('4 create commands, 18 bot tiers, 24 backend fallbacks, 3 starts, 3 fires and 8 serialized requests')


if __name__ == '__main__':
    main()
