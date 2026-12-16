#!/usr/bin/env python3
"""Run the Linux/Android backend through LAN publication after a client tick.

The supplied binaries perform all four typed module lookups, read the game's
state, port and modes and encode the packet. The client callback is scripted
to change fields on the frame the broadcast is due. No sockets are used.
"""
from unicorn import UC_HOOK_CODE
import struct

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, targets
from lan_lifetime_oracle import Lan, NS, PORT


class Publish(Lan):
    def __init__(self, e):
        super().__init__(e)
        self.hook(0x518400, 0x40ac00, self.process_client)
        e.wq(self.backend, 2)  # no replay
        self.modules = e.module_container()
        e.wq(self.backend + 0x220, self.modules)
        for name, size, add, _, _ in targets('arm64' if self.arm else 'x86'):
            if name in ('GraphwarGameStateManager', 'GraphwarTurnManager',
                        'GraphwarModeManager', 'GraphwarPlayerManager'):
                p = e.rc(size)
                e.add_module(self.modules, add, p)
                setattr(self, name[8:-7].lower(), p)
        self.shared = e.rc(128)
        e.wq(self.turn + 48, self.shared)
        for linux, android, label in ((0x44f2b0, 0x482a5c, 'port'), (0x4572c0, 0x3ddeb4, 'set')):
            pc = android if self.arm else linux
            self.uc.hook_add(UC_HOOK_CODE, self.trace, label, begin=pc, end=pc)
        self.start(PORT)

    def process_client(self):
        assert self.arg(0) == self.backend + 0x1e0
        self.steps.append('client')
        state, name, players, locked, time, axis, function, turn = self.update
        raw = name.encode()
        e = self.e
        p = e.alloc(len(raw)) if raw else 1
        if raw:
            e.wr(p, raw)
        e.wr(self.gamestate + 0x18, struct.pack('<3Q', len(raw), p, len(raw)))
        e.wr(self.gamestate + 0x136, bytes([locked, 0, state]))
        e.wq(self.player + 0x48, players)
        e.wr(self.mode + 0x30, bytes([time, axis, function]))
        e.wr(self.shared + 0x70, bytes([turn]))

    def frame(self, update, port, client=True, server=True):
        e = self.e
        e.wq(self.backend + 0x1e0, int(client))
        e.wq(self.backend + 0x60, 3 if server else 4)
        e.wq(self.backend + 0x80, 3)
        e.wr(self.backend + 0xd4, struct.pack('<HH', int(port is not None), port or 0))
        self.update = update
        self.steps = []
        self.t += 2 * NS
        e.invoke(0x407ef0 if self.arm else 0x515dc0, self.backend)
        sends = [s[-1] for s in self.steps if isinstance(s, list) and s[0] == 'send']
        assert len(sends) <= 1
        return dict(client=client, server=server, update=update, port=port,
                    steps=[s if isinstance(s, str) else s[0] for s in self.steps],
                    packet=sends[0] if sends else None)

    def rows(self):
        room = [1, '局域网', 2, 1, 2, 3, 0, 1]
        running = [2, 'ignored', 1, 0, 0, 0, 0, 0]
        yield self.frame(room, 21000, client=False)
        yield self.frame(room, 21001, server=False)
        yield self.frame(room, None)
        yield self.frame(running, 21002)
        yield self.frame(room, 21003)
        yield self.frame([1, '', 0, 0, 0, 0, 0, 0], 0)
        yield self.frame([1, 'x"y', 3, 0, 5, 2, 1, 1], 65535)
        yield self.frame(running, 21004)
        yield self.frame(room, None)
        yield self.frame(room, 21005, client=False)
        yield self.frame(room, 21006, server=False)
        yield self.frame([1, 'last', 1, 1, 1, 1, 1, 0], 21007)
        self.stop()


def main():
    write = fixture_mode(__doc__)
    rows = list(Publish(LinuxOracle()).rows())
    assert rows == list(Publish(AndroidOracle()).rows())
    jsonl(ROOT / 'fixtures/backend_lan_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
