#!/usr/bin/env python3
"""Execute the Linux and Android 2.0.60 logger offline.

Replace address resolution, HTTP listener creation, try_recv and delivery.
Keep the original address formatting, Vec growth, loop, URL comparisons,
response creation (including tiny_http::Response::from_string) and bodies.
"""
from collections import deque
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle
from replay_capture_oracle import Video

OUT = ROOT / 'fixtures/logger_truth.jsonl'


class Logger:
    def __init__(self, android, vm=None):
        self.vm = v = vm if vm is not None else (AndroidOracle() if android else LinuxOracle())
        self.android = android
        self.out = arm.UC_ARM64_REG_X8 if android else DI
        self.arg = arm.UC_ARM64_REG_X0 if android else SI
        self.reply = arm.UC_ARM64_REG_X1 if android else SI
        self.obj = v.alloc(160)
        self.dummy = v.alloc(24)
        v.wr(self.dummy, bytes(24))
        self.requests = deque()
        self.responses = []
        self.errors = 0
        self.polls = 0
        targets = [
            (0x90e360, 0x8204a8, self.resolve),
            (0x3c6e90, 0x3b8b28, self.collect),
            (0x6de750, 0x65130c, self.listen),
            (0x6df1b0, 0x651b00, self.receive),
            (0x461890, 0x468660, self.text),
            (0x461aa0, 0x468820, self.empty),
            (0x45f160, 0x45da24, self.error),
        ]
        for x, a, callback in targets:
            if android:
                v.uc.hook_add(UC_HOOK_CODE, self.intercept, callback, begin=a, end=a)
            else:
                v.hook(x, callback)

    @staticmethod
    def intercept(cpu, pc, size, callback):
        value = callback(cpu)
        if value is not None:
            cpu.reg_write(arm.UC_ARM64_REG_X0, value)
        cpu.reg_write(arm.UC_ARM64_REG_PC, cpu.reg_read(arm.UC_ARM64_REG_X30))

    def string(self, p):
        return self.vm.rd(self.vm.rq(p + 8), self.vm.rq(p + 16)).decode()

    def store(self, p, value):
        raw = value.encode()
        ptr = self.vm.alloc(len(raw) + 1)
        self.vm.wr(ptr, raw)
        self.vm.wr(p, struct.pack('<3Q', len(raw), ptr, len(raw)))

    def resolve(self, u):
        self.addresses.append(self.string(u.reg_read(self.arg)))
        p = u.reg_read(self.out)
        self.vm.wr(p, struct.pack('<4Q', 1, 8, 0, 0))
        return p

    def collect(self, u):
        p = u.reg_read(self.out)
        self.vm.wr(p, struct.pack('<3Q', 0, 8, 0))
        return p

    def listen(self, u):
        p = u.reg_read(self.out)
        self.vm.wr(p, bytes(136))
        if self.busy and len(self.addresses) == 1:
            self.vm.wr(p, struct.pack('<3Q', 2, 1, self.dummy))
        return p

    def new(self, port, busy):
        self.addresses, self.busy = [], busy
        if self.android:
            self.vm.call(0x45bce0, [port], sret=self.obj)
        else:
            self.vm.invoke(0x44dd60, self.obj, port)
        assert self.vm.rd(self.obj, 24) == struct.pack('<3Q', 0, 8, 0)
        return dict(kind='new', port=port, busy=busy, addresses=self.addresses)

    def receive(self, u):
        assert u.reg_read(self.arg) == self.obj + 24
        self.polls += 1
        p = u.reg_read(self.out)
        self.vm.wr(p, bytes(176))
        if not self.requests:
            self.vm.wq(p, 2)
        else:
            path = self.requests.popleft()
            if path is None:
                self.vm.wq(p, 3)
                self.vm.wq(p + 8, 1)
            else:
                self.store(p + 32, path)
        return p

    def text(self, u):
        v = self.vm
        p = u.reg_read(self.reply)
        assert v.rq(p + 80) == 1
        h = v.rq(p + 72)
        assert self.string(h).lower() == 'content-type'
        assert v.rq(p + 8) == v.rq(p + 48)
        self.responses.append([int.from_bytes(v.rd(p + 88, 2), "little"), self.string(h + 24), self.string(p + 32)])
        return int(len(self.responses) == self.send_error)

    def empty(self, u):
        v = self.vm
        p = u.reg_read(self.reply)
        assert v.rq(p + 8) == v.rq(p + 48) == 0
        self.responses.append([int.from_bytes(v.rd(p + 56, 2), "little"), None, ''])
        return int(len(self.responses) == self.send_error)

    def error(self, u):
        self.errors += 1

    def run(self, lines, paths, send_error=0):
        v = self.vm
        for line in lines:
            arg = v.alloc(24)
            self.store(arg, line)
            v.invoke(0x45bc5c if self.android else 0x44dcf0, self.obj, arg)
        self.requests.extend(paths)
        self.send_error = send_error
        self.responses, self.errors, self.polls = [], 0, 0
        before = v.rd(self.obj, 24)
        v.invoke(0x45c208 if self.android else 0x44e390, self.obj)
        assert before == v.rd(self.obj, 24)
        kept = [self.string(v.rq(self.obj + 8) + i*24) for i in range(v.rq(self.obj + 16))]
        return dict(kind='process', append=lines, paths=paths, send_error=send_error,
                    responses=self.responses, polls=self.polls, errors=self.errors,
                    queued=len(self.requests), kept=kept)


def exercise(android):
    log = Logger(android)
    for port in (0, 46868, 65535):
        for busy in (False, True):
            yield log.new(port, busy)
    yield log.run([], ['/log', '/'])
    yield log.run(['first', '中文', 'a\nb', '', 'tail\n'], [])
    yield log.run([], ['/log', '/LOG', '/log/', '/log?x', '/log'])
    yield log.run(['last'], ['/log', '/bad', '/log'], send_error=1)
    yield log.run([], ['/bad', '/log'], send_error=1)
    yield log.run([], [None, '/log'])
    yield log.run([], [])


def global_calls():
    """Linux LocalKey::with specializations. Stub the TLS accessor and clock only."""
    log = Logger(False)
    v = log.vm
    key = 0x955d98
    assert v.rq(key) == 0x45e320
    slot = v.alloc(16)
    v.wr(slot, bytes(16))
    v.hook(v.rq(key), lambda u: slot)
    v.hook(v.rq(0x9ba8c0), lambda u: u.reg_write(DX, 456_000_000) or 1735689600)
    arg = v.alloc(24)
    log.store(arg, '中文\nA')
    v.invoke(0x3b6b20, key, arg)
    assert v.rd(slot, 16) == bytes(16)

    def install():
        p = v.rc(160)
        v.wq(p, 2)
        v.wr(p + 24, struct.pack('<3Q', 0, 8, 0))
        v.invoke(0x3b6c70, key, p)
        assert v.rq(slot + 8) == p
        return p

    def snapshot(p):
        return [log.string(v.rq(p + 32) + i * 24) for i in range(v.rq(p + 40))]

    old = install()
    for outer, inner in [(0, 0), (-1, 0), (0, 1), (0, -1), (1, 0)]:
        v.wr(slot, struct.pack('<q', outer))
        v.wr(old + 16, struct.pack('<q', inner))
        v.invoke(0x3b6b20, key, arg)
        assert v.rd(slot, 8) == struct.pack('<q', outer)
        assert v.rd(old + 16, 8) == struct.pack('<q', inner)
        yield dict(kind='global', outer=outer, inner=inner, kept=snapshot(old))
    v.wq(slot, 0)
    new = install()
    v.invoke(0x3b6b20, key, arg)
    yield dict(kind='replace', references=[v.rq(old), v.rq(new)],
               previous=snapshot(old), current=snapshot(new))


def rows():
    linux = list(exercise(False))
    android = list(exercise(True))
    assert linux == android
    yield from linux
    yield from global_calls()
    for name in ('save_screenshot', 'save_summary', 'save_clip', 'unlock_skins'):
        for permitted in (True, False):
            v = Video(10, [10, 12], False, False)
            v.hook(v.rq(0x9baa70), lambda u: int(permitted))
            v.button(name)
            yield dict(kind='button', command=name, permitted=permitted, logs=v.logs(),
                       waiting=bool(v.rd(v.me + 0x1703, 1)[0]))


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
