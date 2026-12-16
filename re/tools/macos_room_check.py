#!/usr/bin/env python3
"""Run the named JoinButton closure and both get_game_info paths in Mach-O."""
import argparse
import json
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_LR, UC_ARM64_REG_X8

from macos_history import TARGET, load
from macos_machine import MachMachine
from macos_symbols import images, ROOT
from room_lookup_oracle import Lookup

PREFIX = '<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox>::update_game_list::<'
ITER = 'std::collections::hash::map::Iter<core::net::socket_addr::SocketAddr, graphwarrust::'
TYPES = {
    'broker': ITER + 'graphwar_game_info::GameInfo>',
    'lan': ('core::iter::adapters::map::Map<' + ITER + 'graphwar_lan_broadcaster_v6::LanGameInfoInt>, '
            '<graphwarrust::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>::get_all_games::{closure#0}>'),
}


class MacLookup(Lookup):
    def __init__(self, image):
        self.e = MachMachine(image)
        self.arm, self.uc = self.e.arm, self.e.uc
        self.absent = 2**64-2
        self.allocate_tables()

    def arg(self, i):
        return self.uc.reg_read(UC_ARM64_REG_X8 if self.arm and i == 8 else self.e.args[i])

    def install(self):
        e, image = self.e, self.e.image
        dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if self.arm else Cs(CS_ARCH_X86, CS_MODE_64)

        def calls(entry):
            return [int(i.op_str.lstrip('#'), 16) for i in dis.disasm(image.span(entry), entry)
                    if i.mnemonic in ('call', 'bl')]

        self.functions = {}
        for name, cls in [('lan', 'graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6'),
                          ('global', 'graphwar_server_broker_handler::GraphwarServerBrokerHandler')]:
            method = image.one(f'<graphwarrust::{cls}>::get_game_info')
            self.functions[name] = method
            self.uc.hook_add(UC_HOOK_CODE, self.observe, name, begin=method, end=method)
        lan, broker = self.functions.values()
        self.hasher, = calls(lan)
        assert [self.hasher] == calls(broker)
        path, = [n for n in image.names if n.startswith(PREFIX)]
        self.iterator, = [name for name, it in TYPES.items() if path == PREFIX+it+'>::{closure#0}::{closure#0}']
        self.callback = image.one(path)
        targets = calls(self.callback)
        first, second, send = targets[:3]
        assert (first, second) == (lan, broker) and send in image.starts
        start = image.one('<graphwarrust::graphwar_backend::GraphwarBackend>::start_client_to_remote_server')
        self.direct = start in targets
        if self.direct:
            assert targets[3] == start
            self.guard, self.root = e.alloc(64), e.alloc(0x1700)
            e.wq(self.root+0x1638, self.container)
            self.bind(send, self.borrow)
            self.bind(start, self.connect)
            self.bind(targets[4], self.release)
        else:
            self.bind(send, self.send)

    def invoke_callback(self):
        # 53/54 capture { key, backend, root }. Lookup.row writes the
        # query at +16 for use by the independent lookup probes.
        if self.direct:
            self.e.wr(self.env, self.e.rd(self.env+16, 32))
            self.e.wq(self.env+32, self.container)
            self.e.wr(self.env+40, struct.pack('<3Q', 11, 12, 13))

        self.e.invoke(self.callback, self.env)

    def borrow(self):
        assert self.arg(0 if self.arm else 1) == self.env+40
        assert self.e.rq(self.container+16) == 0
        self.e.wr(self.out(), struct.pack('<3Q', self.guard, self.root, 0))

    def connect(self):
        assert self.arg(0) == self.container+24 and self.e.rq(self.container+16) == 2**64-1
        self.sent.append(self.e.rd(self.arg(1), 32).hex())

    def release(self):
        assert self.arg(0 if self.arm else 1) == self.guard+16
        self.e.wq(self.out(), 2**64-1)

    def bind(self, addr, action):
        self.uc.hook_add(UC_HOOK_CODE, self.dispatch, action, begin=addr, end=addr)

    def dispatch(self, uc, pc, size, action):
        action()
        if self.arm:
            uc.reg_write(self.e.pc, uc.reg_read(UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(self.e.sp)
            uc.reg_write(self.e.sp, sp+8)
            uc.reg_write(self.e.pc, self.e.rq(sp))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    versions = load()[0] if parser.parse_args().history else {TARGET: images()}
    truth = list(map(json.loads, (ROOT/'fixtures/room_lookup_truth.jsonl').read_text().splitlines()))
    for version, slices in versions.items():
        for arch, image in slices.items():
            rooms = MacLookup(image)
            assert rooms.direct == (version in ('2.0.53', '2.0.54'))
            assert list(rooms.rows()) == truth, (version, arch)
            print(version, arch, hex(rooms.callback), rooms.iterator, 'direct' if rooms.direct else 'channel', len(truth), 'cases match')
