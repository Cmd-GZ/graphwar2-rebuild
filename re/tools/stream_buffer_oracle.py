#!/usr/bin/env python3
"""Run the two stream methods and three event methods without opening sockets.

Only replace the standard library's three socket primitives. The binaries execute
the two peeks, read_exact, both write_all loops, error construction and codecs.
Inputs are the layout corpus and synthetic, deterministic short/error schedules.
"""
import argparse
import json
import struct
import subprocess

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from event_layout_oracle import DIR, HIGH, OUT, DI, SI, DX, LinuxLayout
from linux_oracle import _require, jsonl
from macos_closures import direct_calls
from macos_symbols import images
from remote_platforms import EVENT, Platform

BUFFER = ('graphwar_stream_buffer', 'GraphwarStreamBuffer')
STAMP = bytes.fromhex('1920fd000000000000000000')
HANDSHAKE = 'make_new_connection_request_event'
OPS = ('peek', 'read', 'write')
# Supply inline io::ErrorKind values, not host-specific OS error codes.
KINDS = dict(ConnectionReset=3, WouldBlock=13, Interrupted=35)


def linux_sites():
    import addr_probe

    ctx = addr_probe.Ctx(addr_probe.SO_DEFAULT)
    calls, rips, _ = ctx.index()
    _require(ctx.rel[0x9bac98] == 0x3c2530 and 0x3c30c1 in rips[0x9bac98])
    for pc, length, sites in (
        (0x3d86a0, 0x33c, [0x3e5b38, 0x45a0dc, 0x45b40b]),
        (0x3d89e0, 0x5e9, [0x3deea7, 0x437ef8, 0x459360, 0x4596f7, 0x45a607, 0x45abc4]),
    ):
        _require((pc, length) in ctx.fde_ranges and calls[pc] == sites)
        _require(pc not in ctx.rel.values())
    for pc, length, slot, site in (
        (0x5041b0, 0x27c, 0x9bafb0, 0x3d890e),
        (0x504430, 0xce, 0x9bbd78, 0x459fa8),
        (0x504500, 0x140, 0x9bafb8, 0x3d89f6),
    ):
        _require((pc, length) in ctx.fde_ranges and not calls.get(pc))
        _require([s for s, dst in ctx.rel.items() if dst == pc] == [slot] and rips[slot] == [site])


def mac_io(image, read, write, vm):
    lines = subprocess.check_output(['llvm-nm', '--numeric-sort', '-'], input=image.data).decode()
    names = {int(f[0], 16): f[2] for line in lines.splitlines()
             if len(f := line.split()) == 3 and f[1] in ('t', 'T')}
    targets = {dst for pc in (read, write) for _, dst in direct_calls(image, pc)}
    for pc in list(targets):
        if 'read_exact' in names.get(pc, '') or 'write_all' in names.get(pc, ''):
            targets.update(dst for _, dst in direct_calls(image, pc))
    # Ask the guest's own Debug formatter for the names. Its final write_str
    # tail call keeps RSI/RDX or X1/X2 pointing at the spelling and length.
    debug, = [pc for pc, name in names.items() if '_4core2io5error' in name
              and '9ErrorKind' in name and name.endswith('3fmt5Debug3fmt')]
    fmt = vm.alloc(64)
    vm.wq(fmt, fmt)
    vm.wq(fmt + 8, fmt + 16)
    vm.wq(fmt + 40, fmt + 48)
    vm.wr(fmt + 48, bytes.fromhex('c0035fd6') if vm.arm else b'\xc3')

    def spelling(n):
        vm.wq(fmt + 56, n)
        vm.invoke(debug, fmt + 56, fmt)
        ptr, length = (vm.uc.reg_read(reg) for reg in vm.args[1:3])
        return vm.rd(ptr, length)

    other, = [n for n in (40, 41) if spelling(n) == b'Other']
    _require([spelling(n) for n in (3, 13, 35, 37)] == [
        b'ConnectionReset', b'WouldBlock', b'Interrupted', b'UnexpectedEof'])
    yield other
    for suffix in ('4peek', '4Read4read', '5Write5write'):
        target, = [t for t in targets if names.get(t, '').endswith(suffix)]
        yield target


def error_names(vm):
    # Android <std::io::error::ErrorKind as core::fmt::Debug>::fmt
    # (0x821a6c): length and signed relative string offset indexed by tag.
    for tag, text in ((3, b'ConnectionReset'), (13, b'WouldBlock'), (35, b'Interrupted'),
                      (37, b'UnexpectedEof'), (40, b'Other')):
        off, = struct.unpack('<i', vm.rd(0x276758 + tag * 4, 4))
        _require(vm.rd(0x276758 + off, vm.rq(0x276608 + tag * 8)) == text)


class Buffer:
    def __init__(self, name, image=None):
        self.name = name
        self.platform = None if name == 'Linux' else Platform(name, STAMP, image)
        self.vm = vm = self.platform.vm if self.platform else LinuxLayout()
        self.visits = []
        self.other = 40
        self.pending, self.failure = HIGH + 74, HIGH + 75
        if name == 'Linux':
            self.read, self.write = 0x3d86a0, 0x3d89e0
            self.decode, self.make, self.encode = 0x5041b0, 0x504430, 0x504500
            io = [vm.rq(slot) for slot in (0x9bafa0, 0x9bc400, 0x9bafc0)]
            _require(all(pc in vm.hook_funcs for pc in io))
            for op, pc in zip(OPS, io):
                vm.hook_funcs[pc] = lambda uc, op=op: self.linux_io(uc, op)
        else:
            self.decode = self.platform.decode
            if name == 'Windows':
                self.read = vm.method(BUFFER, 'read_event', 0xe7860)
                self.write = vm.method(BUFFER, 'write_event', 0xe7c40)
                self.make = vm.method(EVENT, HANDSHAKE, 0x1a7b40)
                self.encode = vm.method(EVENT, 'serialize', 0x1a7c10)
                io = [vm.pe.image_base + rva for rva in (0x12f38e0, 0x12f3f30, 0x12f3fa0)]
            elif name == 'Android':
                self.read, self.write = 0x45c51c, 0x45c818
                self.make, self.encode = 0x4693c0, 0x46947c
                io = (0x80b6c8, 0x80b820, 0x80b868)
                error_names(vm)
            else:
                def method(owner, key):
                    return image.one(f'<graphwarrust::{owner[0]}::{owner[1]}>::{key}')
                self.read, self.write = (method(BUFFER, key) for key in ('read_event', 'write_event'))
                self.make, self.encode = method(EVENT, HANDSHAKE), method(EVENT, 'serialize')
                self.other, *io = mac_io(image, self.read, self.write, vm)
                self.pending, self.failure = 2**64 - 1, 2**64 - 2
            for op, pc in zip(OPS, io, strict=True):
                vm.uc.hook_add(UC_HOOK_CODE, self.socket_io, op, begin=pc, end=pc)
        for pc in (self.decode, self.encode):
            vm.uc.hook_add(UC_HOOK_CODE, lambda uc, pc, *_: self.visits.append(pc), begin=pc, end=pc)
        self.fd = vm.alloc(8)
        vm.wq(self.fd, 71)
        self.out = vm.alloc(88) + 8
        self.vec = vm.alloc(24)
        self.begin()

    def begin(self, data=b'', plan=()):
        self.input, self.plan = data, list(plan)
        self.bytes = bytearray()
        self.steps = []
        self.visits.clear()
        self.vm.log_bytes = bytearray()
        if self.platform:
            self.platform.outputs.clear()
            self.platform.clocks = 0

    def linux_io(self, uc, op):
        tag, value = self.operation(op, *(uc.reg_read(r) for r in (DI, SI, DX)))
        uc.reg_write(DX, value)
        return tag

    def socket_io(self, uc, pc, size, op):
        p = self.platform
        if p.arm:
            regs = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2)
            results = regs[:2]
        else:
            regs = p.args[:3]
            results = (x86.UC_X86_REG_RAX, DX)
        pair = self.operation(op, *(uc.reg_read(r) for r in regs))
        for reg, value in zip(results, pair):
            uc.reg_write(reg, value)
        p.ret(uc)

    def operation(self, op, fd, buf, want):
        vm = self.vm
        _require(fd == self.fd and vm.rq(fd) == 71, (op, hex(fd), hex(self.fd)))
        _require(0 < want < 65536 and len(self.steps) < 128)
        limit = self.plan.pop(0) if self.plan else want
        if isinstance(limit, str):
            self.steps.append([op, want, limit])
            return 1, (KINDS[limit] << 32) | 3
        n = min(limit, want)
        if op == 'write':
            self.bytes.extend(vm.rd(buf, n))
        else:
            data = self.input[:n]
            n = len(data)
            if n:
                vm.wr(buf, data)
            if op == 'read':
                self.input = self.input[n:]
        self.steps.append([op, want, n])
        return 0, n

    def aggregate(self, pc, dst, *args):
        if self.platform:
            self.platform.aggregate(pc, dst, *args)
        else:
            self.vm.invoke(pc, dst, *args)

    def read_once(self):
        vm, out = self.vm, self.out
        vm.wr(out - 8, b'\xa5' * 88)
        self.aggregate(self.read, out, self.fd)
        _require(vm.rd(out - 8, 8) == vm.rd(out + 72, 8) == b'\xa5' * 8)
        return vm.rq(out)

    def write_once(self):
        value = self.vm.invoke(self.write, self.fd, self.out)
        return value[0] if self.name == 'Windows' else value

    def serialize(self):
        vm, vec = self.vm, self.vec
        self.aggregate(self.encode, vec, self.out)
        n = vm.rq(vec + 16)
        _require(0 < n <= vm.rq(vec) < 0x40000)
        return vm.rd(vm.rq(vec + 8), n)

    def error(self, value):
        vm = self.vm
        if value & 3 == 3:
            kind, = [name for name, tag in KINDS.items() if tag == value >> 32]
            return kind
        if value & 3 == 0:
            _require(value and vm.rd(value + 16, 1) == b'\x25')
            _require(vm.rd(vm.rq(value), vm.rq(value + 8)) == b'failed to fill whole buffer')
            return 'UnexpectedEof'
        _require(value & 3 == 1)
        ptr = value - 1
        _require(vm.rd(ptr + (32 if self.other == 41 else 16), 1) == bytes([self.other]))
        cap, buf, n = struct.unpack('<3Q', vm.rd(vm.rq(ptr), 24))
        _require(cap == n and 0 < n < 64)
        return 'Other: ' + vm.rd(buf, n).decode()

    def roundtrip(self, row):
        data = row['event'].encode()
        wire = frame(data)
        self.begin(wire + wire)
        head = self.read_once()
        _require(head == row['head'] and self.input == wire, (row['tag'], head))
        _require(self.steps == [['peek', 2, 2], ['peek', len(wire), len(wire)], ['read', len(wire), len(wire)]])
        _require(self.visits == [self.decode])
        self.begin()
        status = self.write_once()
        _require(status == 0, (self.name, row['tag'], 'write failed'))
        _require(self.steps == [['write', 2, 2], ['write', len(data), len(data)]])
        _require(self.visits == [self.encode] and self.bytes == wire, row['tag'])

    def case(self, direction, data, plan):
        vm = self.vm
        if direction == 'read':
            self.begin(data, plan)
            head = self.read_once()
            consumed = len(data) - len(self.input)
            _require(self.visits == [self.decode] * int(len(data) >= 2 and
                                                       consumed == int.from_bytes(data[:2], 'big') + 2))
            if head == self.failure:
                status = self.error(vm.rq(self.out + 8))
            elif head == self.pending:
                status = 'None'
            else:
                payload = self.serialize()
                _require(payload == data[2:consumed], (self.name, 'decoded payload'))
                status = 'Some'
            messages = len(self.platform.outputs) if self.platform else int(bool(vm.log_bytes))
            _require(messages == int(status == 'None' and consumed > 0))
        else:
            src = vm.alloc(len(data))
            vm.wr(src, data)
            self.aggregate(self.decode, self.out, src, len(data))
            _require(vm.rq(self.out) in (HIGH, HIGH + 65))
            self.begin(plan=plan)
            value = self.write_once()
            status = self.error(value) if value else 'Ok'
            consumed = len(self.bytes)
            _require(self.visits == [self.encode])
            _require(self.bytes == (frame(data)[:consumed] if len(data) <= 65535 else b''))
        _require(not self.plan, self.plan)
        return dict(direction=direction, plan=plan, steps=self.steps, bytes=consumed, status=status)


def frame(data):
    return len(data).to_bytes(2, 'big') + data


def payload(n):
    empty = b'{"VersionInfo":{"version":"","system":""}}'
    return empty.replace(b'""', b'"' + b'a' * (n - len(empty)) + b'"', 1)


def cases(tick):
    wire = frame(tick)
    for cut in range(len(wire) + 1):
        yield 'read', wire[:cut], []
    for data in (b'', b'{', b'\xff', b'{"Unknown":{}}'):
        yield 'read', frame(data) + wire, []
    for n in (4095, 4096, 4097, 65535):
        yield 'read', frame(payload(n)), []
    for n in (4096, 4097, 65535, 65536):
        yield 'write', payload(n), []
    for fail in (0, 'ConnectionReset', 'WouldBlock', 'Interrupted'):
        for plan in ([fail], [2, fail], [2, len(wire), fail], [2, len(wire), 3, fail]):
            yield 'read', wire, plan
        for plan in ([fail], [1, fail], [2, fail], [2, 3, fail]):
            yield 'write', tick, plan
    yield 'read', wire, [2, len(wire), 1, 2, 4]
    yield 'write', tick, [1, 1, 3, 5]


def run(driver, corpus, version):
    driver.aggregate(driver.make, driver.out)
    request = driver.serialize()
    _require(json.loads(request) == {'NewConnectionRequest': {'major_version': '2.0', 'minor_version': version}})
    if version == '60':
        packet, = [record for line in (DIR / 'protocol_live_frames.jsonl').read_text().splitlines()
                   if (record := json.loads(line)).get('tag') == 4]
        _require(len(request) == packet['n'] and request == bytes.fromhex(packet['hex']))
    for row in corpus:
        driver.roundtrip(row)
    records = []
    for direction, data, plan in cases(corpus[0]['event'].encode()):
        row = driver.case(direction, data, plan)
        if len(data) > 4096:
            row['payload_len'] = len(data) - 2 if direction == 'read' else len(data)
        else:
            row['hex'] = data.hex()
        records.append(row)
    print(driver.name, f'2.0.{version}', 'Other', driver.other, len(corpus), 'round trips,',
          sum(r['direction'] == 'read' for r in records), 'reads,',
          sum(r['direction'] == 'write' for r in records), 'writes')
    return records


def serializer_failure(driver):
    # Isolate the cold path. No natural to_vec error was observed on these
    # events. Supply a synthetic payload-less ErrorCode at the derive call
    # and follow the real Linux wrapper, drops and stream error conversion.
    vm = driver.vm
    frees = []
    errors = []

    def fail(_):
        ptr = vm.alloc(40)
        vm.wr(ptr, struct.pack('<5Q', 2, 0, 0, 0, 0))
        errors.append(ptr)
        return ptr

    driver.aggregate(driver.make, driver.out)
    driver.begin()
    _require(vm.rq(0x9ba5a0) == 0x528070)
    vm.trace(0x528070, lambda uc, _: frees.append(tuple(uc.reg_read(r) for r in (DI, SI, DX))))
    vm.hook(0x504640, fail)
    vm.wr(driver.vec, b'\xa5' * 24)
    driver.aggregate(driver.encode, driver.vec, driver.out)
    _require(vm.rd(driver.vec, 24) == struct.pack('<Q', HIGH) + b'\xa5' * 16)
    status = driver.error(driver.write_once())
    _require(status == 'Other: Failed to serialize event.', status)
    _require(driver.visits == [driver.encode] * 2 and not driver.steps)
    _require([f[1:] for f in frees] == [(128, 1), (40, 8)] * 2)
    _require(errors == [f[0] for f in frees[1::2]])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true')
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--check', action='store_true')
    group.add_argument('--write', action='store_true')
    args = ap.parse_args()
    linux_sites()
    corpus = [json.loads(line) for line in OUT.read_text().splitlines()]
    _require([r['tag'] for r in corpus] == list(range(74)))
    linux = Buffer('Linux')
    rows = run(linux, corpus, '60')
    serializer_failure(linux)

    def compare(driver, minor):
        result = run(driver, corpus, minor)
        _require(len(result) == len(rows), (driver.name, minor, 'case count'))
        for index, (original, actual) in enumerate(zip(rows, result)):
            _require(original == actual, (driver.name, minor, index, 'frame trace'))

    for name in ('Android', 'Windows'):
        compare(Buffer(name), '60')
    if args.history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for m in slices.values():
            compare(Buffer('macOS ' + m.arch, m), version.split('.')[-1])
    jsonl(DIR / 'stream_buffer_truth.jsonl', rows, args.write)


if __name__ == '__main__':
    main()
