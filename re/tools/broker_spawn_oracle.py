#!/usr/bin/env python3
"""Check broker launch failure separately from a worker's TCP failure.

Use the supplied Linux and Android images. No system thread or socket is
created. A successful launch runs the captured vtable entry after detach.
Stop failed launches at unwrap_failed, before panic handling or unwinding.
"""
import argparse
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP, UC_X86_REG_RCX, UC_X86_REG_R8

from broker_lifetime_oracle import DIRECT
from linux_oracle import LinuxOracle, _require as check
from module_container_oracle import AndroidOracle, a64c
from plane_state_oracle import GodotCalls


class Panic(Exception):
    """The original reached the expected, checked unwrap site."""


class Spawn(GodotCalls):
    def __init__(self, emu, error):
        super().__init__(emu)
        self.error = error
        self.events = []
        self.output = bytearray()
        self.arc = emu.alloc(128)
        self.handler = emu.alloc(56)
        self.address = emu.alloc(32)
        emu.wr(self.arc, struct.pack('<2Q', 1, 1))
        emu.wq(self.handler, self.arc)
        emu.wr(self.address, DIRECT)
        self.hook(0x8f40a0, 0x80b238, self.connect)
        self.hook(0x925430, 0x836d90, self.panic)
        for linux, android, name in (
            (0x439260, 0x48f2c4, 'spawn'),
            (0x8f6980, 0x80d10c, 'os'),
            (0x8e5ad0, 0x7ff870, 'cancel'),
            (0x43c160, 0x492ec4, 'drop'),
            (0x43c740, 0x4935e8, 'release'),
            (0x45fca0, 0x493bec, 'handle'),
            (0x43b210, 0x491590, 'shim'),
            (0x437ce0, 0x48e130, 'worker'),
            (0x696570, 0x60fd88, 'packet'),
        ):
            if self.arm:
                self.uc.hook_add(UC_HOOK_CODE, lambda u, p, n, tag: self.event(tag),
                                 name, begin=android, end=android)
            else:
                emu.trace(linux, lambda u, p, tag=name: self.event(tag))

        if self.arm:
            default = emu._do_import
            emu._do_import = lambda name: self.import_call(name) if name in self.IMPORTS else default(name)
        else:
            for addr, name in list(emu.imports.items()):
                if name in self.IMPORTS:
                    del emu.imports[addr]
                    emu.hook(addr, lambda u, s=name: self.import_call(s))

    IMPORTS = {'getenv', '__cxa_thread_atexit_impl', 'dlsym', 'pthread_attr_init',
               'pthread_attr_setstacksize', 'pthread_create', 'pthread_attr_destroy',
               'pthread_detach', 'clock_gettime', 'write'}

    def reg(self, index):
        if self.arm or index < 3:
            return self.arg(index)
        return self.uc.reg_read({3: UC_X86_REG_RCX, 4: UC_X86_REG_R8}[index])

    def event(self, name):
        self.events.append((name, self.e.rq(self.arc)))

    def import_call(self, name):
        e = self.e
        if name == 'pthread_create':
            self.event('create')
            check(self.arg(2) == (0x81ccf8 if self.arm else 0x90aa00), 'thread entry')
            owner, self.job, vt = struct.unpack('<3Q', e.rd(self.reg(3), 24))
            check(owner and vt == (0x857588 if self.arm else 0x955970), 'job vtable')
            drop, size, align, self.shim = struct.unpack('<4Q', e.rd(vt, 32))
            check((drop, size, align, self.shim) == (
                0x492ec4 if self.arm else 0x43c160, 80, 8, 0x491590 if self.arm else 0x43b210), 'job layout')
            check(e.rd(self.job + 40, 32) == DIRECT and e.rq(self.job + 72) == self.arc, 'capture')
            if not self.error:
                e.wq(self.arg(0), 0x123)
            return self.error
        if name == 'pthread_detach':
            check(self.arg(0) == 0x123, 'wrong thread detached')
            self.event('detach')
        if name == 'clock_gettime':
            e.wr(self.arg(1), bytes(16))
        if name == 'write':
            check(self.arg(0) == 1, 'unexpected output')
            self.output.extend(e.rd(self.arg(1), self.arg(2)))
            return self.arg(2)
        return 0

    def connect(self):
        self.event('connect')
        first = 0 if self.arm else 1
        check(self.e.rd(self.arg(first), 32) == DIRECT, 'different address')
        check((self.reg(first + 1), self.reg(first + 2)) == (60, 0), 'different timeout')
        # Synthetic Err(io::Error::from_raw_os_error(111)).
        self.e.wr(self.out(), struct.pack('<IIQ', 1, 0, (111 << 32) | 2))

    def panic(self):
        self.event('panic')
        e = self.e
        ret = (self.uc.reg_read(a64c.UC_ARM64_REG_X30) if self.arm
               else e.rq(self.uc.reg_read(UC_X86_REG_RSP)))
        check(ret == (0x48a05c if self.arm else 0x4588a4), 'wrong caller')
        check(e.rq(self.arg(2)) == (self.error << 32) | 2, 'wrong io::Error')
        loc = self.reg(4)
        check(e.rd(e.rq(loc), e.rq(loc + 8)).endswith(b'/library/std/src/thread/functions.rs'), 'source')
        check(struct.unpack('<II', e.rd(loc + 16, 8)) == (131, 29), 'panic location')
        check(e.rd(self.arg(0), self.arg(1)) == b'failed to spawn thread', 'panic text')
        raise Panic()

    def run(self):
        e = self.e
        invoke = e.invoke if self.arm else e.invoke_sparse
        try:
            invoke(0x489fa8 if self.arm else 0x4587f0, self.handler, self.address)
        except Panic:
            check(self.error != 0, 'launch panicked on success')
        else:
            check(not self.error and e.rq(self.arc) == 2, 'failed launch continued')
            invoke(self.shim, self.job)
        check(e.rq(self.arc) == 1, 'connection Arc not released')
        start = [('spawn', 2), ('os', 2), ('create', 2)]
        if self.error:
            end = [('cancel', 2), ('drop', 2), ('release', 1), ('packet', 1), ('panic', 1)]
            check(not self.output, 'unexpected output before panic')
        else:
            end = [('handle', 2), ('detach', 2), ('shim', 2), ('worker', 2), ('connect', 2), ('packet', 1)]
            check(self.output == b'[1970-01-01 00:00:00 UTC] src/graphwar_server_broker_handler.rs:62 - '
                  b'Failed to connect to broker at 192.0.2.44:8081.\n', self.output)
        check(self.events == start + end, self.events)
        return self.events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    for error in (11, 13, 0):
        linux = Spawn(LinuxOracle(), error).run()
        android = Spawn(AndroidOracle(), error).run()
        check(linux == android, 'different launch traces')
        print('Linux and Android', error, *linux)


if __name__ == '__main__':
    main()
