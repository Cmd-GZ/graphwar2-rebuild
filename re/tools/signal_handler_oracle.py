#!/usr/bin/env python3
"""Run the Linux 2.0.60 ready prefix and signal handler in Unicorn.

No host handlers, signals, real unwinder frames or filesystem calls. The
cursor inputs and symbol lookup failures are scripted. The game, Rust stdout,
force_capture, frame collection, Display and normal drop paths execute in
the supplied ELF. Stop before blocking, panicking or calling the reporter.
"""
import struct
from pathlib import Path

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8, UC_X86_REG_RSP as SP,
)

from linux_oracle import LinuxOracle, _require as check, emu, fixture_mode, jsonl

OUT = Path(__file__).resolve().parents[1] / 'fixtures/signal_handler_truth.jsonl'
READY, HANDLER = 0x3a2e10, 0x4b9490
CAPTURE, LOCK = 0x8f8bc0, 0x9c3a10
STACK = emu.STACK + emu.STACK_SZ - 0x1008
# Synthetic (IP, enclosing function) pairs. The first is skipped by Display.
FRAMES = ((0x8f8bd5, CAPTURE), (0x4b94cf, HANDLER), (0x3a2e44, READY))


class Boundary(Exception):
    """Stop immediately before an external effect or unbounded wait."""


def replace(e, name, callback):
    addr = next(p for p, symbol in e.imports.items() if symbol == name)
    del e.imports[addr]
    e.hook(addr, callback)
    return addr


def registrations():
    e = LinuxOracle()
    calls = []
    replies = iter((0, 1, HANDLER, HANDLER, -1, -1))

    def install(u):
        n, handler = u.reg_read(DI), u.reg_read(SI)
        check(handler == HANDLER, handler)
        reply = next(replies)
        calls.append([n, hex(handler), reply])
        return reply

    def pending(u, _pc):
        check(e.rd(u.reg_read(DI), 32) == settings, 'wrong reporter input')
        calls.append('send_pending_report')
        raise Boundary

    check(replace(e, 'signal', install) == e.rq(0x9ba7c0), 'signal GOT')
    e.hook(0x4b8bd0, lambda _: calls.append('install_panic_log_hook'))
    e.trace(0x4c5fa0, pending)
    for i in range(3):
        root = e.alloc(0x1700)
        settings = bytes([i + 1]) * 32
        e.wr(root + 0x1600, settings)
        calls.clear()
        try:
            e.invoke_sparse(READY, root, stack=STACK, timeout_us=2_000_000)
        except Boundary:
            pass
        check(len(calls) == 4 and [c[0] for c in calls[:2]] == [10, 12], calls)
        check(calls[2:] == ['install_panic_log_hook', 'send_pending_report'], calls)
        yield dict(case='ready', attempt=i + 1, calls=list(calls))


def run(sig, mode):
    e = LinuxOracle()
    events, writes = [], []
    errno = e.alloc(8)
    e.wq(errno, 2)
    frames = iter(FRAMES if mode == 'frames' else ())
    current = None

    def step(u):
        nonlocal current
        current = next(frames, None)
        return int(current is not None)

    def write(u):
        fd, p, n = (u.reg_read(reg) for reg in (DI, SI, DX))
        check(fd == 1, f'not stdout: {fd}')
        if mode == f'fail_write_{len(writes) + 1}':
            e.wq(errno, 32)  # EPIPE
            events.append('write_error')
            return -1
        writes.append(e.rd(p, n).decode('utf-8'))
        events.append('stdout')
        return n

    def futex(u):
        args = [u.reg_read(r) for r in (DI, SI, DX, CX, R8)]
        check(args == [202, LOCK, 137, 2, 0] and e.u32(LOCK) == 2, args)
        check(e.rq(u.reg_read(SP)) == 0x8f5d76, 'unexpected syscall site')
        events.append('futex_wait')
        raise Boundary

    def panic(u, _pc):
        check(e.rq(u.reg_read(SP)) == 0x9066e1, 'unexpected panic site')
        events.append('print_panic')
        raise Boundary

    def capture(u, _pc):
        nonlocal backtrace
        backtrace = u.reg_read(DI)
        events.append('force_capture')

    def unwind(u, _pc):
        check(e.u32(LOCK) == 1, 'unwind without capture lock')
        events.append('unwind')

    def drop(u, _pc):
        check(u.reg_read(DI) == backtrace + 8, 'wrong BacktraceInner')
        events.append('drop_inner')

    backtrace = None
    e.trace(CAPTURE, capture)
    e.trace(0x94e9e0, unwind)
    e.trace(0x90cf00, lambda *_: events.append('display'))
    e.trace(0x50bcc0, drop)
    e.trace(0x925680, panic)
    e.trace(0x4b9508, lambda *_: events.append('return'))
    e.hook(0x94b580, lambda _: 0)  # cursor initialization
    e.hook(0x94b6c0, step)
    e.hook(0x94b540, lambda _: current[0])  # IP
    e.hook(0x94ea50, lambda _: STACK)  # CFA
    e.hook(0x94e970, lambda _: current[1])  # enclosing function
    replace(e, 'write', write)
    replace(e, 'syscall', futex)
    replace(e, '__errno_location', lambda _: errno)
    replace(e, 'open64', lambda _: -1)
    for name in ('dl_iterate_phdr', 'dladdr', 'getcwd'):
        replace(e, name, lambda _: 0)
    if mode == 'busy':
        e.wr(LOCK, struct.pack('<I', 1))

    try:
        e.invoke_sparse(HANDLER, sig, stack=STACK, timeout_us=2_000_000)
    except Boundary:
        pass

    expected = f'Signal {sig}\n'
    if mode == 'busy':
        check(events == ['stdout', 'force_capture', 'futex_wait'], events)
    elif mode.startswith('fail_write_'):
        check(events[-2:] == ['write_error', 'print_panic'], events)
        if mode == 'fail_write_1':
            expected = ''
    else:
        check(events[:4] == ['stdout', 'force_capture', 'unwind', 'display'], events)
        check(events[-1] == 'return' and e.u32(LOCK) == 0, events)
        check(('drop_inner' in events) == (mode == 'frames'), events)
        expected += ('Backtrace:    0: <unknown>\n   1: <unknown>\n\n'
                     if mode == 'frames' else 'Backtrace: unsupported backtrace\n')
    check(''.join(writes) == expected, writes)
    return dict(case=mode, sig=sig, events=events, stdout=writes)


def rows():
    yield from registrations()
    for mode in ('empty', 'frames'):
        for sig in (10, 12):
            yield run(sig, mode)
    yield run(-1, 'empty')
    for mode in ('busy', 'fail_write_1', 'fail_write_2'):
        yield run(10, mode)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
