#!/usr/bin/env python3
"""Trace the original log installation, panic callback and version builder.

Use synthetic files, Godot strings, a thread, type ids and a previous hook.
No host panic hooks, network calls or file operations in the guest.
"""
import struct
from unicorn import UC_HOOK_CODE
from macos_closures import direct_calls, load
from macos_machine import MachMachine, mac_imports, arm, x86
from module_container_oracle import AndroidOracle, LinuxOracle, MAGIC
from linux_oracle import ROOT, fixture_mode, jsonl

VERSION = 'graphwarrust::graphwar_version::graphwar_version_get_full_version'
INSTALL = '<graphwarrust::backtracer::Backtracer>::install_panic_log_hook'
HOOK = INSTALL + '::{closure#0}'
MAC = {
    ('2.0.57', 'x86_64'): 0x7c1080, ('2.0.57', 'arm64'): 0x7612d0,
    ('2.0.60', 'x86_64'): 0x7c9450, ('2.0.60', 'arm64'): 0x7692e8,
}


def mac_targets(g):
    # Direct calls indexed in compiler order, cross-checked by symbol where available.
    reg = [t for _, t in direct_calls(g, g.one(INSTALL))]
    run = [t for _, t in direct_calls(g, g.one(HOOK))]
    assert reg[3] == reg[8] and reg[16] == reg[18] and reg[4] == reg[9] == run[8]
    assert run[6] == g.one(VERSION) and run[3] == run[7] and run[4] != run[12]
    return g.one(INSTALL), g.one(HOOK), [reg[i] for i in (0, 1, 2, 3, 5, 6, 7, 10, 13, 16)], [
        run[i] for i in (0, 1, 2, 4, 6, 12)]


def elf_targets(e):
    if isinstance(e, AndroidOracle):
        return 0x4becec, 0x4bf058, [
            0x7d8c1c, 0x382240, 0x36ae74, 0x7c63f4, 0x7d8d00, 0x382db4,
            0x7d4940, 0x81a3bc, 0x81a278, 0x456bb4], [
            0x81aedc, 0x8133ac, 0x6c30f8, 0x81d4ac, 0x3913e4, 0x81d75c]
    return 0x4b8bd0, 0x4b8fe0, [
        e.rq(0x9baa40), 0x407b20, 0x39f290, e.rq(0x9ba8e8), e.rq(0x9ba748), 0x4072a0,
        e.rq(0x9ba8e0), e.rq(0x9bc040), e.rq(0x9bb870), 0x4ffb72], [
        e.rq(k) for k in (0x9bb868, 0x9bc048, 0x9ba768, 0x9bc050, 0x9bb910, 0x9bc058)]


class Trace:
    def __init__(self, e, version='2.0.60'):
        self.e = e
        self.linux = isinstance(e, LinuxOracle)
        self.mac = isinstance(e, MachMachine)
        self.arm = e.arm if self.mac else not self.linux
        self.platform = e.image.arch if self.mac else 'Linux' if self.linux else 'Android'
        self.allocations = mac_imports(e) if self.mac else {}
        self.version = version
        if self.mac:
            self.install, self.body, reg, run = mac_targets(e.image)
            gd = MAC[version, self.platform]
        else:
            self.install, self.body, reg, run = elf_targets(e)
            gd = e.rq(0x8aed10 if self.arm else 0x9ba6b0)
        self.args = ([arm.UC_ARM64_REG_X0 + i for i in range(4)] if self.arm else [
            x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX, x86.UC_X86_REG_RCX])
        self.result = self.args[0] if self.arm else x86.UC_X86_REG_RAX
        self.ret2 = self.args[1 if self.arm else 2]
        self.indirect = arm.UC_ARM64_REG_X8 if self.arm else self.args[0]
        self.events, self.locks = [], []
        self.path, self.os = 'abs/测试/crash_log.txt', 'Synthetic OS'
        e.wr(gd + 0x14f0, b'\1')
        drop = e.alloc(8)
        e.wq(gd + 0x11e0, drop)
        self.intercept(drop, lambda *_: 0)
        for addr, fn in zip(reg[:-1], [lambda *_: 1, lambda *_: 0, self.globalize, self.display,
                                       lambda *_: 2, lambda *_: 0, self.os_name, self.take, self.set], strict=True):
            self.intercept(addr, fn)
        self.watch(reg[-1], lambda addr: self.locks.append(addr + (8 if self.mac else 0)))
        self.old = e.alloc(16), e.alloc(48)
        self.current = self.old
        e.wq(self.old[1] + 40, e.alloc(8))
        self.intercept(e.rq(self.old[1] + 40), self.previous)
        self.info, self.thread = e.alloc(32), e.alloc(32)
        current, name, utc, read, self.get_version, write = run
        self.intercept(current, self.current_thread)
        self.intercept(name, self.thread_name)
        self.intercept(read, self.read)
        self.intercept(write, self.write)
        self.watch(self.get_version, lambda _: self.events.append('version'))
        if self.linux:
            clock, = [k for k, name in e.imports.items() if name == 'clock_gettime']
            del e.imports[clock]
            self.intercept(clock, self.clock)
        else:
            self.intercept(utc, self.now)

    def watch(self, pc, fn):
        def hook(uc, *_):
            fn(uc.reg_read(self.args[0]))
        self.e.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)

    def intercept(self, pc, fn):
        def hook(uc, *_):
            res = fn(*(uc.reg_read(r) for r in self.args))
            if res is not None:
                uc.reg_write(self.result, res)
            if self.arm:
                uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
            elif self.mac:
                sp = uc.reg_read(self.e.sp)
                uc.reg_write(self.e.sp, sp + 8)
                uc.reg_write(self.e.pc, self.e.rq(sp))
        if self.linux:
            self.e.hook(pc, hook)
        else:
            self.e.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)

    def buf(self, s):
        data = s.encode()
        ptr = self.e.alloc(max(len(data), 1))
        if data:
            self.e.wr(ptr, data)
            self.allocations[ptr] = len(data)
        return ptr, len(data)

    def string(self, ptr, text):
        p, n = self.buf(text)
        self.e.wr(ptr, struct.pack('<3Q', n, p, n))

    def text(self, p):
        return self.e.rd(self.e.rq(p + 8), self.e.rq(p + 16)).decode()

    def globalize(self, _, path, length, *__):
        assert self.e.rd(path, length) == b'user://crash_log.txt'
        self.events.append('path')
        return 1

    def os_name(self, this, *_):
        assert self.e.rq(this) == 2
        self.events.append('os')
        return 2

    def display(self, this, out, *_):
        key = self.e.rq(this)
        self.string(self.e.rq(out), {1: self.path, 2: self.os}[key])
        return 0

    def take(self, *_):
        self.events.append('take')
        self.e.uc.reg_write(self.ret2, self.current[1])
        return self.current[0]

    def set(self, ptr, vt, *_):
        e = self.e
        assert struct.unpack('<2Q', e.rd(ptr, 16)) == self.current
        drop, size, align, once, mut, body = struct.unpack('<6Q', e.rd(vt, 48))
        assert (size, align, mut, body) == (16, 8, self.body, self.body)
        self.current = ptr, vt
        self.events.append('set')

    def previous(self, data, info, *_):
        assert data == self.old[0] and info == self.info
        self.events.append('previous')

    def current_thread(self, *_):
        self.e.wq(self.thread, self.e.rq(self.thread) + 1)
        return self.thread

    def thread_name(self, this, *_):
        assert self.e.rq(this) == self.thread
        if self.name is None:
            return 0
        p, n = self.buf(self.name)
        self.e.uc.reg_write(self.ret2, n)
        return p

    def clock(self, clock, ptr, *_):
        assert clock == 0
        self.e.wr(ptr, struct.pack('<2Q', 1767225600, 123000000))
        return 0

    def now(self, *_):
        self.e.wr(self.e.uc.reg_read(self.indirect), struct.pack('<3I', 0xfd401a, 0, 123000000))

    def read(self, *args):
        addr, n = args[:2] if self.arm else args[1:3]
        out = self.e.uc.reg_read(self.indirect)
        assert self.e.rd(addr, n).decode() == self.text(self.locks[0])
        self.events.append('read')
        if self.existing is None:
            self.e.wq(out, (1 << 64) - 1 if self.mac else 1 << 63)
            self.e.wq(out + 8, 2)
        else:
            self.string(out, self.existing)

    def write(self, addr, n, ptr, length):
        assert self.e.rd(addr, n).decode() == self.text(self.locks[0])
        self.events.append('write')
        self.written = self.e.rd(ptr, length).decode()
        if self.denied:
            return 2  # synthetic I/O error
        self.existing = self.written
        return 0

    def payload(self, text, kind):
        e = self.e
        payload, table, location = e.alloc(24), e.alloc(32), e.alloc(24)
        e.wr(location, struct.pack('<2Q2I', *self.buf('src/demo.rs'), 123, 45))
        e.wr(self.info, struct.pack('<3Q', payload, table, location))
        if kind == 'str':
            e.wr(payload, struct.pack('<2Q', *self.buf(text)))
        elif kind == 'string':
            self.string(payload, text)
        # PanicHookInfo::fmt compares two TypeIds. The order is &str, then String.
        # Take each class of payload through the original formatter and check the
        # printed message. The two targets do not always use the same TypeIds.
        if self.mac:
            borrowed = (0xb9f602dc5fe9f65c, 0x24c161f26c70c1f1)
            owned = ((0x2a21e6e8f6b836e1, 0x27e29f689280caff) if self.arm else
                     (0x9dd6f6f107947535, 0x209e3a4be448b6be))
        else:
            borrowed = (0x63eb502cd6cb5d6d, 0xb98b1b7157a64178)
            owned = ((0x372cb1ce35473985, 0x438b39fb7d36cc40) if self.arm else
                     (0x1c1f6c5fe9f7e439, 0xab76366fc6ee0b6f))
        ident = struct.pack('<2Q', *{'str': borrowed, 'string': owned, 'other': (0, 0)}[kind])

        def type_id(*args):
            assert args[0 if self.arm else 1] == payload
            e.wr(e.uc.reg_read(self.indirect), ident)
        func = e.alloc(8)
        e.wq(table + 24, func)
        self.intercept(func, type_id)

    def fire(self, msg='oops', existing='old\n', name='thread#1', kind='str', offset=40, denied=False):
        self.events.clear()
        self.denied = denied
        self.written = None
        self.existing, self.name = existing, name
        self.payload(msg, kind)
        self.e.wq(self.thread, 1)
        data, vt = self.current
        self.e.invoke(self.e.rq(vt + offset), data, self.info)
        assert self.e.rq(self.thread) == 1
        return list(self.events), self.written


def cases(trace):
    t = trace
    e = t.e
    t.events.clear()
    e.invoke(t.install)
    assert t.events == ['path', 'os', 'take', 'set'] and len(t.locks) == 2
    original = [t.path, t.os]
    assert list(map(t.text, t.locks)) == original
    vt = t.current[1]
    if t.mac:
        g = e.image
        assert g.one('core::ptr::drop_glue::<' + HOOK + '>') == e.rq(vt)
        once = ('<' + HOOK + ' as core::ops::function::FnOnce<(&std::panic::PanicHookInfo,)>>'
                '::call_once::{shim:vtable#0}')
        assert g.one(once) == e.rq(vt + 24)
    else:
        assert (vt, e.rq(vt + 24)) == ((0x95e660, 0x4d8960) if t.linux else (0x85ad38, 0x4d58ac))

    def one(label, *, existing='', name='worker', kind='str', msg='oops', padding=0, **extra):
        old = 'X' * padding + existing if existing is not None else None
        events, output = t.fire(msg=msg, existing=old, name=name, kind=kind, **extra)
        assert events[-1] == 'previous' and events.count('previous') == 1
        if output is not None:
            assert output.startswith('X' * padding) and len(output.encode()) <= 10240
            output = output[padding:]
        return dict(case=label, existing=existing, padding=padding, name=name, kind=kind,
                    msg=msg, events=events, text=output)

    yield one('absent', existing=None)
    yield one('empty', name=None, msg='中😀', kind='string')
    yield one('whitespace', existing=' \n', name='', kind='other')
    yield one('append', existing='先前内容', kind='string', name='线程')
    yield one('write_error', denied=True)
    yield one('full', padding=10240)
    yield one('over', padding=10241)
    yield one('last_byte', padding=10239)
    # Place the cap at, before, and inside a multibyte character.
    prefix = b"[2026-01-01 00:00:00.123 UTC] PANIC in thread '"
    room = 10240 - len(prefix)
    for n in range(5):
        yield one('utf8-' + str(n), padding=room - n, name='😀')
    yield one('mut', offset=32)
    # Cache values once, but actually replace and chain the hook each time.
    t.events.clear()
    t.os, t.path = 'other', 'ignored'
    e.invoke(t.install)
    assert t.events == ['path', 'os', 'take', 'set'] and len(t.locks) == 2
    assert list(map(t.text, t.locks)) == original
    yield one('twice', name=None)
    yield one('once', offset=24, existing='x\n')


def version(e, pc):
    p = e.alloc(24)
    if isinstance(e, AndroidOracle):
        e.call(pc, (), sret=p)
        assert e.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
    elif isinstance(e, MachMachine) and e.arm:
        e.uc.reg_write(arm.UC_ARM64_REG_X8, p)
        e.invoke(pc)
    else:
        e.invoke(pc, p)
    cap, ptr, n = struct.unpack('<3Q', e.rd(p, 24))
    assert (cap, n) == (8, 6)
    return e.rd(ptr, n).decode()


def label(e):
    # The inline sequence after VersionLabel resolution. Stop at set_text.
    result = []
    def capture(uc):
        p = uc.reg_read(x86.UC_X86_REG_RSI)
        result.append(e.rd(e.rq(p + 8), e.rq(p + 16)).decode())
        raise StopIteration

    e.hook(0x3ec130, capture)
    e.call(0x3a4723, max_steps=2000)
    assert e.uc.reg_read(x86.UC_X86_REG_RIP) == 0x3ec130
    return result


def main():
    write = fixture_mode(__doc__)
    reference = None
    corpus = load()[0]
    images = [(LinuxOracle(), '2.0.60'), (AndroidOracle(), '2.0.60')]
    for v, pair in corpus.items():
        for g in pair.values():
            guest = MachMachine(g, lse=True)
            if (v, g.arch) in MAC:
                images.append((guest, v))
            else:
                assert INSTALL not in g.names and HOOK not in g.names
                mac_imports(guest)
                assert version(guest, g.one(VERSION)) == v
                print(v, g.arch, 'version only')
    for e, v in images:
        t = Trace(e, v)
        assert version(e, t.get_version) == v
        if t.linux:
            assert label(e) == [v]
        rows = list(cases(t))
        if t.linux:
            reference = rows
        for row, base in zip(rows, reference, strict=True):
            expected = base['text']
            if expected and expected.startswith('Graphwar version: '):
                expected = expected.replace('2.0.60', v, 1)
            assert row == dict(base, text=expected), (t.platform, row, base)
        print(v, t.platform, hex(t.install), hex(t.current[1]), len(rows), 'cases')
    jsonl(ROOT / 'fixtures/panic_hook_truth.jsonl', reference, write)


if __name__ == '__main__':
    main()
