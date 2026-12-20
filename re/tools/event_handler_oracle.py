#!/usr/bin/env python3
"""Run the supplied event routers with the same names and 74 real event bodies.

The Linux, Windows, Android and macOS images do their own registration, table growth, event
decoding, staging, dispatch and drop. Callback bodies, the TLS seed and panic destinations are instrumented.
No sockets or game assets are needed.
"""
import argparse
import json
import struct
from collections import Counter
from pathlib import Path

import event_tags
from linux_oracle import LinuxOracle
from game_client_oracle import DI, SI, DX
from windows_machine import WindowsMachine


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
HANDLER = ('graphwar_event_handler', 'GraphwarEventHandler')
QUEUE = ('graphwar_event_queue', 'GraphwarEventQueue')
EVENT = ('graphwar_event', 'GraphwarEvent')
INVALID = ('', 'tick', 'tick_evenx', 'Tick_event', 'tick_event\0', 'x' * 35,
           'game_heartbeat_event', 'version_info_event', '名字_event')


class StopPanic(Exception):
    pass


def location(vm, ptr):
    addr, size, line, column = struct.unpack('<QQII', vm.rd(ptr, 24))
    assert vm.rd(addr, size) == b'src/graphwar_event_handler.rs'
    return line, column


def expect_panic(action, expected):
    try:
        action()
    except StopPanic as error:
        assert error.args == expected, error.args
    else:
        raise AssertionError(expected)


class Router:
    def __init__(self, platform):
        self.platform = platform
        self.seen = []
        if platform == 'Windows':
            vm = self.vm = WindowsMachine()
            base = vm.pe.image_base
            self.allocations = vm.memory_imports()
            constructor = vm.method(HANDLER, 'new', 0x136090)
            self.register = vm.method(HANDLER, 'subscribe_to_event', 0x134960)
            self.pump = vm.method(HANDLER, 'process_events', 0x134690)
            self.add = vm.method(QUEUE, 'add_event', 0x18c9c0)
            self.send = vm.method(QUEUE, 'send_buffer', 0x18c860)
            self.clear = vm.method(QUEUE, 'clear_buffer', 0x18c980)
            self.pop = vm.method(QUEUE, 'get_event', 0x18cac0)
            self.decode = vm.method(EVENT, 'deserialize', 0x1a78c0)
            self.encode = vm.method(EVENT, 'serialize', 0x1a7c10)
            self.counter = base + 0x14b7a70
            self.queue = vm.alloc(88)
            vm.wr(self.queue, struct.pack('<11Q', 2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
            self.handler = vm.alloc(56)
            # The first call obtains a RandomState seed from TLS.
            seed = vm.alloc(24)
            vm.wr(seed, struct.pack('<3Q', 2345, 4567, 1))
            vm.hook(base + 0xe2700, lambda *_: seed)
            vm.invoke(constructor, self.handler, self.queue)
            assert vm.rq(self.handler) == self.queue and vm.rq(self.queue) == 2
            assert vm.rd(self.handler + 16, 24) == bytes(24)
            assert vm.rd(self.handler + 40, 16) == struct.pack('<QQ', 2345, 4567)
            assert vm.rq(seed) == 2346
            vm.hook(base + 0x135fa20, self.bad_name)
            vm.hook(base + 0x135f430, self.bad_borrow)
            callback = vm.alloc(16)
            vm.hook(callback, self.observe)
        elif platform == 'Android':
            from module_container_oracle import AndroidOracle, a64c
            from unicorn import UC_HOOK_CODE

            vm = self.vm = AndroidOracle()
            self.register, self.pump = 0x486bc8, 0x486970
            self.add, self.send = 0x3d7a40, 0x3d793c
            self.decode, self.encode = 0x4691a4, 0x46947c
            self.counter = 0x8b4378
            self.queue = vm.rc(64)
            vm.wr(self.queue + 24, struct.pack('<8Q', 0, 8, 0, 0, 0, 8, 0, 0))
            self.handler = vm.alloc(56)
            vm.wq(self.handler, self.queue)
            vm.wr(self.handler + 8, vm.rd(vm.module_container() + 24, 48))
            seed = vm.alloc(24)
            vm.wr(seed, struct.pack('<3Q', 2345, 4567, 1))

            def hook(address, fn):
                def handle(uc, *_):
                    args = (uc.reg_read(a64c.UC_ARM64_REG_X0 + n) for n in range(3))
                    result = fn(*args)
                    if result is not None:
                        uc.reg_write(a64c.UC_ARM64_REG_X0, result)
                    uc.reg_write(a64c.UC_ARM64_REG_PC, uc.reg_read(a64c.UC_ARM64_REG_X30))
                vm.uc.hook_add(UC_HOOK_CODE, handle, begin=address, end=address)

            callback = vm.alloc(16)
            hook(0x4d4c10, lambda *_: seed)
            hook(0x836f74, self.bad_name)
            hook(0x836c70, self.bad_borrow)
            hook(callback, self.observe)
        else:
            vm = self.vm = LinuxOracle()
            vm.init_event_bus()
            self.queue, self.handler = vm.queue, vm.handler
            self.register, self.pump = 0x3d38f0, 0x3d3630
            self.add, self.send = 0x3d3530, 0x3d3410
            self.decode, self.encode = 0x5041b0, 0x504500
            self.counter = 0x9c10c0
            vm.hook(0x925660, lambda uc: self.bad_name(
                uc.reg_read(DI), uc.reg_read(SI), uc.reg_read(DX)))
            vm.hook(0x9252f0, lambda uc: self.bad_borrow(uc.reg_read(DI)))
            callback = vm.alloc(16)
            vm.hook(callback, lambda uc: self.observe(uc.reg_read(DI), uc.reg_read(SI)))
            self.placeholders = []
            self.dropped = []
            vm.trace(0x3e6830, lambda u, _: self.dropped.append(
                (self.u32(self.counter), vm.rq(u.reg_read(DI)))))
            vm.trace(0x92eaf0, lambda u, _: self.placeholders.append(
                (self.u32(self.counter), vm.rd(u.reg_read(SI), u.reg_read(DX)))))
        self.name = vm.alloc(64)
        self.vtable = vm.alloc(40)
        vm.wr(self.vtable, struct.pack('<5Q', 0, 8, 8, 0, callback))

    def bad_name(self, addr, size, loc, *_):
        raise StopPanic(self.vm.rd(addr, size), location(self.vm, loc))

    def bad_borrow(self, loc, *_):
        raise StopPanic(location(self.vm, loc))

    def observe(self, env, event, *_):
        vm = self.vm
        # RefCell is free for reentrant producers before the first callback.
        assert vm.rq(self.queue + 16) == 0
        self.seen.append((vm.rq(env), vm.rq(event)))

    def u32(self, ptr):
        return int.from_bytes(self.vm.rd(ptr, 4), 'little')

    def subscribe(self, name):
        vm = self.vm
        raw, env = name.encode(), vm.alloc(8)
        vm.wr(self.name, raw + bytes(64 - len(raw)))
        vm.wq(env, self.u32(self.counter))
        args = (self.handler, self.name, len(raw), env)
        if self.platform == 'Windows':
            vm.wq(vm.SP + 40, self.vtable)
            vm.invoke(self.register, *args)
        else:
            vm.invoke(self.register, *args, self.vtable)
        return env

    def check_eager_creation(self):
        # Record the construction ordinal of a newly stored inner map.
        # A repeat consumes one ordinal while retaining the existing map.
        vm = self.vm
        seen = {}
        first = None
        entries = ("tick_event", "tick_event", "new_connection_event",
                   "tick_event", "new_connection_event", "entity_removed_event")
        for ordinal, name in enumerate(entries):
            self.subscribe(name)
            actual = {vm.rq(b): vm.rq(b + 40) for b in LinuxOracle.buckets(vm, self.handler + 8, 56)}
            if not ordinal:
                first = actual[0]
            tag = {"tick_event": 0, "new_connection_event": 5, "entity_removed_event": 14}[name]
            seen.setdefault(tag, ordinal)
            observed = {k: (n - first) & ((1 << 64) - 1) for k, n in actual.items()}
            assert observed == seen and self.u32(self.counter) == ordinal + 2, (self.platform, observed, seen)
        print(self.platform, "six registrations, table ordinals", list(seen.values()))

    def check_registration(self, names):
        vm = self.vm
        assert self.u32(self.counter) == 1
        for name in INVALID:
            expect_panic(lambda: self.subscribe(name), (b'explicit panic', (454, 17)))
            assert self.u32(self.counter) == 1 and vm.rq(self.handler + 32) == 0
        expected = []
        for tag, name in names + [names[0], names[0]]:
            env = self.subscribe(name)
            expected.append((tag, len(expected) + 1, env, self.vtable))
        if self.platform == 'Linux':
            # Only 17 of the 18 dropped prototypes start with the high-bit tag.
            # GameInfo starts with the capacity of the empty room name.
            tags = [3, 4, 22, 29, 34, 35, 50, 51, 52, 53, 54, 55, 59, 60, 62, 64, 70, 71]
            assert [(names[i - 1][0], head) for i, head in self.dropped] == [
                (tag, 0 if tag == 62 else (1 << 63) | tag) for tag in tags
            ]
            assert self.placeholders == [(63, b'127.0.0.1:8080'), (64, b'127.0.0.1:8080')]
        vm.wr(self.name, bytes(64))
        actual = []
        for bucket in LinuxOracle.buckets(vm, self.handler + 8, 56):
            for entry in LinuxOracle.buckets(vm, bucket + 8, 24):
                actual.append((vm.rq(bucket), self.u32(entry), vm.rq(entry + 8), vm.rq(entry + 16)))
        assert sorted(actual) == sorted(expected)
        assert vm.rq(self.handler + 32) == len(names) and self.u32(self.counter) == 75

    def make(self, row):
        vm = self.vm
        raw = row['event'].encode()
        src, event = vm.alloc(len(raw)), vm.alloc(72)
        vm.wr(src, raw)
        if self.platform == 'Android':
            from module_container_oracle import MAGIC, a64c
            vm.call(self.decode, (src, len(raw)), sret=event, max_steps=1000000)
            assert vm.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            vm.invoke(self.decode, event, src, len(raw))
        assert vm.rq(event) == row['head']
        return event

    def linux_callback_append(self, rows):
        """Run the real queue append from one synthetic callback during the pump."""
        from unicorn.x86_const import UC_X86_REG_RIP
        vm = self.vm
        queue = self.queue + 24
        vm.wq(queue + 56, 0)
        self.seen.clear()
        for row in (rows[1], rows[2]):
            vm.invoke(self.add, queue, self.make(row))
        extra = self.make(rows[0])
        # Give the TickRequest subscription its own probe callback. It receives
        # the original entry and tail-calls the unmodified Linux add_event.
        def append(uc, _):
            self.observe(uc.reg_read(DI), uc.reg_read(SI))
            uc.reg_write(DI, queue)
            uc.reg_write(SI, extra)
            uc.reg_write(UC_X86_REG_RIP, self.add)

        producer = vm.alloc(40)
        probe = vm.alloc(16)
        vm.trace(probe, append)
        vm.wr(producer, struct.pack('<5Q', 0, 8, 8, 0, probe))
        bucket, = [p for p in LinuxOracle.buckets(vm, self.handler + 8, 56) if vm.rq(p) == 1]
        entry, = LinuxOracle.buckets(vm, bucket + 8, 24)
        vm.wq(entry + 16, producer)
        vm.invoke(self.pump, self.handler)
        assert self.seen[:2] == [(2, rows[1]['head']), (3, rows[2]['head'])]
        assert sorted(self.seen[2:]) == [(i, rows[0]['head']) for i in (1, 73, 74)]
        assert vm.rq(queue + 24) == vm.rq(queue + 48) == vm.rq(self.queue + 16) == 0

    def windows_fifo(self, rows):
        vm = self.vm
        queue = self.queue + 24
        out, result = vm.alloc(72), vm.alloc(24)
        vm.wq(queue + 56, 1)
        before = set(self.allocations)
        for row in rows:
            vm.invoke(self.add, queue, self.make(row))
        assert vm.rq(queue + 48) == 74
        vm.invoke(self.pop, out, queue)
        assert vm.rq(out) == 0x800000000000004a
        vm.invoke(self.clear, queue)
        assert vm.rq(queue + 48) == 0 and vm.rq(queue + 56) == 1
        assert set(self.allocations) - before == {vm.rq(queue + 40)}
        vm.wq(queue + 56, 0)
        for row in rows:
            vm.invoke(self.add, queue, self.make(row))
        for row in rows:
            vm.invoke(self.pop, out, queue)
            assert vm.rq(out) == row['head']
            vm.invoke(self.encode, result, out)
            assert vm.rd(vm.rq(result + 8), vm.rq(result + 16)) == row['event'].encode()
        vm.invoke(self.pop, out, queue)
        assert vm.rq(out) == 0x800000000000004a

    def check_pump(self, rows, names):
        vm = self.vm
        for borrow in (1, 2**64 - 1):
            vm.wq(self.queue + 16, borrow)
            expect_panic(lambda: vm.invoke(self.pump, self.handler), ((467, 42),))
        vm.wq(self.queue + 16, 0)
        queue = self.queue + 24
        for staged in (0, 1):
            self.seen.clear()
            vm.wq(queue + 56, staged)
            for row in rows:
                vm.invoke(self.add, queue, self.make(row))
            if staged:
                vm.invoke(self.pump, self.handler)
                assert not self.seen and vm.rq(queue + 48) == 74
                vm.invoke(self.send, queue)
            vm.invoke(self.pump, self.handler)
            expected = [(i, rows[tag]['head']) for i, (tag, _) in enumerate(names, 1)]
            # The three tick callbacks run in hash bucket order.
            assert Counter(self.seen[:3]) == Counter([(i, rows[0]['head']) for i in (1, 73, 74)])
            assert self.seen[3:] == expected[1:]
            assert vm.rq(queue + 24) == vm.rq(queue + 48) == 0
            assert vm.rq(queue + 56) == staged
        print(self.platform,
              '72 names, 2 duplicate subscriptions, 9 unknown names, 2 borrow panics,',
              '2 × 74 events and 2 × 74 callbacks')


class MachRouter(Router):
    """Mach-O uses the same two handler entries, resolved anew for each slice."""

    def __init__(self, version, image):
        from macos_machine import MachMachine, mac_imports, arm, UC_HOOK_CODE
        from macos_closures import direct_calls
        import subprocess

        self.platform = f'macOS {version} {image.arch}'
        self.seen = []
        vm = self.vm = MachMachine(image, lse=True)
        mac_imports(vm, random_bytes=struct.pack('<2Q', 2345, 4567))
        output = subprocess.check_output(['llvm-nm', '--numeric-sort', '-'], input=image.data).decode()
        symbols = {int(row[0], 16): row[2] for line in output.splitlines()
                   if len(row := line.split(maxsplit=2)) == 3 and len(row[0]) == 16}
        self.counter, = [pc for pc, sym in symbols.items()
                         if sym.endswith('15GraphwarIdMaker13get_unique_id10CURRENT_ID')]

        def method(owner, key):
            return image.one(f'<graphwarrust::{owner[0]}::{owner[1]}>::{key}')

        self.register = method(HANDLER, 'subscribe_to_event')
        self.pump = method(HANDLER, 'process_events')
        self.add = method(QUEUE, 'add_event')
        self.send = method(QUEUE, 'send_buffer')
        self.decode = method(EVENT, 'deserialize')
        self.queue = LinuxOracle.rc(vm, 64)
        vm.wr(self.queue + 24, struct.pack('<8Q', 0, 8, 0, 0, 0, 8, 0, 0))
        self.handler = vm.alloc(56)
        ctrl = vm.alloc(32)
        vm.wr(ctrl, bytes([255]) * 32)
        vm.wr(self.handler, struct.pack('<7Q', self.queue, ctrl, 0, 0, 0, 12345, 67890))
        self.name = vm.alloc(64)
        self.vtable = vm.alloc(40)
        callback = vm.alloc(16)
        vm.wr(self.vtable, struct.pack('<5Q', 0, 8, 8, 0, callback))

        def bind(address, fn):
            def handle(uc, *_):
                fn(*(uc.reg_read(reg) for reg in vm.args[:3]))
                if vm.arm:
                    target = uc.reg_read(arm.UC_ARM64_REG_LR)
                else:
                    sp = uc.reg_read(vm.sp)
                    target = vm.rq(sp)
                    uc.reg_write(vm.sp, sp + 8)
                uc.reg_write(vm.pc, target)
            vm.uc.hook_add(UC_HOOK_CODE, handle, begin=address, end=address)

        for entry, suffix, fn in [(self.register, '9panicking5panic', self.bad_name),
                                  (self.pump, '4cell22panic_already_borrowed', self.bad_borrow)]:
            panic, = {p for _, p in direct_calls(image, entry) if symbols.get(p, '').endswith(suffix)}
            bind(panic, fn)
        bind(callback, self.observe)

    def make(self, row):
        if not self.vm.arm:
            return super().make(row)
        from macos_machine import arm
        vm = self.vm
        raw = row['event'].encode()
        src, event = vm.alloc(len(raw)), vm.alloc(72)
        vm.wr(src, raw)
        vm.uc.reg_write(arm.UC_ARM64_REG_X8, event)
        vm.invoke(self.decode, src, len(raw))
        assert vm.rq(event) == row['head']
        return event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--history', action='store_true', help='also run the earlier Steam macOS archives')
    args = parser.parse_args()
    if not __debug__:
        parser.error("This oracle requires Python assertions")
    image = event_tags.Image(REPO_ROOT / '.reference/upstream/libgraphwarrust.so')
    names = sorted((r['disc'], r['name']) for r in event_tags.Decoder(image).decode())
    assert [tag for tag, _ in names] == [i for i in range(74) if i not in (63, 65)]
    rows = [json.loads(line) for line in (ROOT / 'fixtures/event_layout_truth.jsonl').read_text().splitlines()]
    assert [row['tag'] for row in rows] == list(range(74))
    from macos_symbols import images
    if args.history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for platform in ('Linux', 'Windows', 'Android'):
        Router(platform).check_eager_creation()
        router = Router(platform)
        router.check_registration(names)
        if platform == 'Windows':
            router.windows_fifo(rows)
        router.check_pump(rows, names)
        if platform == 'Linux':
            router.linux_callback_append(rows)
            print('Linux callback queued a Tick behind the pending TickReply in the same pump')
    for version, slices in versions.items():
        for image in slices.values():
            MachRouter(version, image).check_eager_creation()
            router = MachRouter(version, image)
            router.check_registration(names)
            router.check_pump(rows, names)


if __name__ == '__main__':
    main()
