#!/usr/bin/env python3
"""Execute backend and local game-server lifetimes on both supplied ELFs.

Use the binaries' own Arc allocations, thread-name builder, mpsc channels,
commands and port results. Intercept spawn/join and client wait_for_players.
The Linux worker cases run the captured closure synchronously, including
command dispatch and teardown. Only the listener, clock, TLS, entropy,
thread boundary and log sink are scripted. No host sockets are opened.
"""
import json
import struct

from unicorn.x86_const import UC_X86_REG_RSP as SP, UC_X86_REG_RDX as DX
from unicorn.arm64_const import UC_ARM64_REG_X1

from linux_oracle import LinuxOracle, ROOT, _require as check, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c
from plane_state_oracle import GodotCalls
from server_connection_oracle import Server as SocketOracle, DI, SI, words, LISTENER


EMPTY = 1 << 63


class Server(GodotCalls):
    def __init__(self, e):
        super().__init__(e)
        self.backend = e.alloc(0x270)
        self.slot = self.backend + 0x60
        e.wq(self.slot, 4)
        self.input = e.alloc(64)
        self.result = e.alloc(32)
        self.hook(0x43a460, 0x48f80c, self.spawn)
        self.hook(0x43aa80, 0x49084c, self.join)
        self.hook(0x45fca0, 0x493bec, self.detach)
        self.hook(0x516fd0, 0x4094ec, self.wait)
        self.hook(0x906630, 0x81a7fc, lambda: None)
        for p, name in e.imports.copy().items():
            if name == 'pthread_detach':
                e.imports.pop(p)
                self.hook(p, p, self.on_detach)
            if name == 'clock_gettime':
                e.imports.pop(p)
                self.hook(p, p, self.clock)
        self.steps = []
        self.captured = []

    def on_detach(self):
        self.steps.append(['pthread_detach', self.arg(0)])
        return 0

    def clock(self):
        self.e.wr(self.arg(1), struct.pack('<QQ', 117, 44))
        return 0

    def string(self, p):
        return self.e.rd(self.e.rq(p + 8), self.e.rq(p + 16)).decode()

    def spawn(self):
        e = self.e
        ptr = self.arg(5) if self.arm else e.rq(self.uc.reg_read(SP) + 8)
        name = self.string(self.arg(0 if self.arm else 1))
        self.steps.append(['spawn', name])
        capture = e.alloc(72)
        e.wr(capture, e.rd(ptr, 72))
        self.captured.append(capture)
        arcs = [e.alloc(32), e.alloc(32)]
        for p in arcs:
            e.wq(p, 2)
        e.wr(self.out(), struct.pack('<3Q', *arcs, len(self.captured)))

    def join(self):
        self.steps.append(['join', self.e.rq(self.arg(0) + 16)])
        self.uc.reg_write(UC_ARM64_REG_X1 if self.arm else DX, 0)
        return 0

    def detach(self):
        self.steps.append(['detach', self.e.rq(self.arg(0) + 16)])

    def wait(self):
        check(self.arg(0) == self.backend + 0x1e0, 'backend client slot')
        self.steps.append('wait')

    def start(self, port=None):
        self.e.invoke(0x406c64 if self.arm else 0x5148a0, self.backend, int(port is not None), port or 0)

    def stop(self):
        self.e.invoke(0x406c0c if self.arm else 0x514860, self.backend)

    def port(self):
        ok = self.e.invoke(0x482a5c if self.arm else 0x44f2b0, self.slot)
        n = self.uc.reg_read(UC_ARM64_REG_X1 if self.arm else DX) & 0xffff
        return n if ok & 0xffff else None

    def setup(self, name, live=True):
        e = self.e
        raw = name.encode()
        e.wr(self.input, raw)
        e.wq(self.backend + 0x1e0, int(live))
        e.invoke(0x406b4c if self.arm else 0x5147b0, self.backend, self.input, len(raw))

    def sret(self, linux, android, *args):
        e = self.e
        e.wr(self.result, b'\xfc'*32)
        if self.arm:
            e.call(android, args, sret=self.result, max_steps=1_000_000)
            check(self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC, 'Android sret')
        else:
            e.invoke(linux, self.result, *args)
        return e.rq(self.result)

    def read(self, worker=-1):
        code = self.sret(0x3faf60, 0x42dc7c, self.captured[worker] + 16)
        return code if code >= EMPTY else self.string(self.result)

    def report(self, value):
        e = self.e
        if isinstance(value, int):
            e.wr(self.input, struct.pack('<QH', EMPTY, value))
        else:
            data = value.encode()
            p = e.alloc(len(data))
            e.wr(p, data)
            e.wr(self.input, struct.pack('<3Q', len(data), p, len(data)))
        return self.sret(0x3f6680, 0x428264, self.captured[-1], self.input)

    def game_info(self):
        e = self.e
        value = e.rq(self.slot + 72) + 24
        buf = e.alloc(32)
        e.wr(buf, struct.pack('<4Q', 128, e.alloc(128), 0, buf))
        check(e.invoke(0x46b210 if self.arm else 0x5060d0, value, buf + 24) == 0, 'game info serialization')
        return json.loads(self.string(buf))

    def snapshot(self):
        e, p = self.e, self.slot
        tag, port, cached, result, flag = struct.unpack('<4HB', e.rd(p + 112, 9))
        check(tag in (0, 1) and cached in (0, 1) and flag in (0, 1), 'server tags')
        check(struct.unpack('<3Q', e.rd(p + 48, 24)) == (0, 1, 0), 'room name')
        return dict(channels=[e.rq(p + i) for i in (0, 16, 32)],
                    refs=[e.rq(e.rq(p + i)) for i in (72, 80)],
                    dirty=bool(e.rd(e.rq(p + 80) + 21, 1)[0]), info=self.game_info(),
                    thread=e.rq(p + 88) != 0, requested=port if tag else None,
                    cached=result if cached else None, flag=bool(flag))

    def check_capture(self):
        # The three channel pairs and two Arcs are passed by value to the closure.
        e, p, c = self.e, self.slot, self.captured[-1]
        for slot, capture in ((0, 16), (16, 32), (32, 0)):
            check(e.rd(p + slot, 16) == e.rd(c + capture, 16), 'channel capture')
        check(e.rd(p + 72, 16) == e.rd(c + 48, 16), 'room handles')
        check(e.rd(p + 112, 4) == e.rd(c + 64, 4), 'requested port')
        check(e.rd(p + 120, 1) == e.rd(c + 68, 1), 'connection flag')

    def cases(self):
        e = self.e
        if not self.arm:
            check(e.rq(0x9bac98) == 0x3c2530, 'positive GOT control')
        self.setup('no server')
        self.stop()
        check(not self.steps, 'empty stop')
        if self.arm:
            e.call(0x482cc4, (1, 4242, 1), sret=self.slot, max_steps=100_000)
            check(e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC, 'Android constructor')
        else:
            e.invoke(0x44f560, self.slot, 1, 4242, 1)
        initial = self.snapshot()
        self.setup('no sender')
        self.stop()
        check(e.rq(self.slot) == 4, 'empty server slot')
        yield dict(case='constructor', initial=initial, steps=self.steps[:])
        for port, report in ((None, 65001), (0, '端口冲突'), (65535, None), (107, 0)):
            self.steps.clear()
            self.start(port)
            self.check_capture()
            before = self.snapshot()
            self.setup('no client', live=False)
            check(self.read() == EMPTY and len(self.steps) == 1, 'unexpected command')
            texts = ('level_1', 'raw_中文', '')
            for command in texts:
                self.setup(command)
            # Inspect the actual live list before try_recv moves out the strings.
            block = e.rq(e.rq(self.slot + 8) + 8)
            for i, command in enumerate(texts):
                n = len(command.encode())
                at = block + i * 32
                check((e.rq(at), self.string(at), e.rq(at + 24)) == (n, command, 1), 'queued command')
                if not n:
                    check(e.rq(at + 8) == 1, 'empty command')
            if report is None:
                e.invoke(0x4359b0 if self.arm else 0x402dc0, self.captured[-1])
            else:
                check(self.report(report) == EMPTY + 1, 'port send')
                check(self.report(1337) == EMPTY + 1, 'duplicate port send')  # never replaces the first report
            readings = [self.port(), self.port()]
            after = self.snapshot()
            self.stop()
            self.stop()
            check(e.rq(self.slot) == 4, 'stopped server')
            commands = [self.read() for _ in range(4)]
            check(self.read() == EMPTY, 'worker queue')
            yield dict(case='run', before=before, report=report, readings=readings,
                       after=after, commands=commands, steps=self.steps[:])
        self.steps.clear()
        self.start()
        self.start(11)
        check(self.read(-2) == EMPTY, 'replaced worker')
        e.wq(self.slot, 3)  # remove only the command sender
        self.stop()
        check(self.read() == EMPTY, 'detached worker')
        yield dict(case='replace_then_detach', steps=self.steps[:])


class Worker(SocketOracle):
    def start_thread(self):
        self.binds, self.logs, self.errors = [], [], []
        self.hook(0x3b69a0, lambda u: self.bind(u, False))
        self.hook(self.rq(0x9bbcf8), lambda u: 0)  # sleep
        self.trace(0x452a1c, lambda u, pc: self.errors.append(self.life.string(u.reg_read(DX))))
        self.trace(0x45271a, lambda u, pc: self.logs.append(self.life.string(u.reg_read(SP) + 0x30)))
        for p, name in self.imports.copy().items():
            if name == '__xpg_strerror_r':
                del self.imports[p]
                self.hook(p, self.strerror)
            if name == 'strlen':
                del self.imports[p]
                self.hook(p, lambda u: self.rd(u.reg_read(DI), 128).index(0))
            if name == 'write':
                del self.imports[p]
                self.hook(p, lambda u: u.reg_read(DX))

    def strerror(self, uc):
        check(uc.reg_read(DI) == 98, 'bind errno')
        self.wr(uc.reg_read(SI), b'Address already in use\x00')
        return 0

    def bind(self, uc, owned=True):
        addr = uc.reg_read(SI)
        self.binds.append(self.life.string(addr) if owned else
                          self.rd(addr, uc.reg_read(DX)).decode())
        result = struct.pack('<QQ', 1, (98 << 32) | 2) if self.occupied else words(0, LISTENER)
        self.wr(uc.reg_read(DI), result)
        return uc.reg_read(DI)

    def run(self, port, occupied):
        self.occupied = occupied
        self.life = s = Server(self)
        s.start(port)
        s.check_capture()
        s.setup('name_局域网')
        s.setup('stop')
        self.invoke_sparse(0x438830, s.captured[0], timeout_us=5_000_000)
        # Empty / disconnected after shutdown. The message goes to the log only.
        check(s.sret(0x3faf60, 0, s.slot + 16) == EMPTY, 'worker response')
        readings = [s.port(), s.port()]
        after = s.snapshot()
        s.stop()
        return dict(case='linux_worker', binds=self.binds, occupied=occupied,
                    errors=self.errors, logs=self.logs, readings=readings,
                    after=after, steps=s.steps, outbound=[])


def main():
    write = fixture_mode(__doc__)
    rows = list(Server(LinuxOracle()).cases())
    check(rows == list(Server(AndroidOracle()).cases()), 'Linux/Android lifecycle mismatch')
    for port, occupied in ((None, False), (0, False), (9876, False), (9876, True)):
        rows.append(Worker().run(port, occupied))
    jsonl(ROOT / 'fixtures/server_lifetime_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
