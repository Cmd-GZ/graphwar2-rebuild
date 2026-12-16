#!/usr/bin/env python3
"""Compare the Linux and two macOS original 2.0.60 serde dispatchers.

Exercise Deserialize, the field seed and (where separate) the name visitor.
Trace the complete event path, including the payload serializer's tail jump.
Outputs contain only wire data, code addresses and logical results.
"""
from collections import defaultdict
import json
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X8

import addr_probe as ap
import enum_codec_sites as sites
from event_layout_oracle import LinuxLayout, encode, INVALID
from linux_oracle import fixture_mode, jsonl
from macos_machine import MachMachine, mac_imports
from macos_symbols import images


def mac_enum(image, enum):
    target = f"graphwarrust::{enum['module']}::{enum['name']}"
    de = f'<{target} as serde::de::Deserialize>::deserialize'
    marker = f'core::marker::PhantomData<{de}::__Field>'
    d = '::<&mut serde_json::de::Deserializer<serde_json::read::StrRead>>'
    visitor = f'<{de}::__FieldVisitor as serde::de::Visitor>::visit_str::<serde_json::error::Error>'
    roles = dict(deserialize=de + d,
                 seed=f'<{marker} as serde::de::DeserializeSeed>::deserialize' + d)
    if visitor in image.names:
        roles['visit_str'] = visitor
    if enum['name'] == 'GraphwarEvent':
        roles['serialize'] = (f'<{target} as serde::ser::Serialize>::serialize'
                              '::<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>>>')
    assert roles.keys() == enum['linux'].keys()
    return {role: hex(image.one(name)) for role, name in roles.items()}


def mac_payload(image, name):
    target = f'graphwarrust::graphwar_event::{name}Event'
    read = ('<&mut serde_json::de::Deserializer<serde_json::read::StrRead> '
            'as serde::de::Deserializer>::deserialize_struct::'
            f'<<{target} as serde::de::Deserialize>::deserialize::__Visitor>')
    write = ('<&mut serde_json::ser::Serializer<&mut alloc::vec::Vec<u8>> '
             f'as serde::ser::Serializer>::serialize_newtype_variant::<{target}>')
    return dict(read=hex(image.one(read)), write=hex(image.one(write)))


def deserialize(vm, pcs, text, role='deserialize'):
    data = text.encode()
    out, stream, p = vm.alloc(88), vm.alloc(64), vm.alloc(max(1, len(data)))
    vm.wr(out, b'\xcc' * 88)
    if data:
        vm.wr(p, data)
    # Empty scratch Vec, StrRead slice and cursor, recursion budget.
    vm.wr(stream, struct.pack('<6QB', 0, 1, 0, p, len(data), 0, 128))
    pc = int(pcs[role], 16)
    args = (p, len(data)) if role == 'visit_str' else (stream,)
    if getattr(vm, 'arm', False) and role != 'seed':
        vm.uc.reg_write(UC_ARM64_REG_X8, out)
        vm.invoke(pc, *args)
    else:
        vm.invoke(pc, out, *args)
    assert vm.rd(out + 72, 16) == b'\xcc' * 16
    return out, vm.rq(stream + 40)


def serialize(vm, pcs, ptr):
    capacity = 1024  # 584 bytes at most in the original field corpus
    buf, vec, ser = vm.alloc(capacity), vm.alloc(24), vm.alloc(16)
    vm.wr(vec, struct.pack('<3Q', capacity, buf, 0))
    vm.wq(ser, vec)
    status = vm.invoke(int(pcs['serialize'], 16), ptr, ser)
    assert status == 0
    size = vm.rq(vec + 16)
    assert 0 < size <= capacity and vm.rq(vec + 8) == buf
    return vm.rd(buf, size).decode()


def escaped(name):
    return '"\\u%04x%s"' % (ord(name[0]), name[1:])


def unit_cases(variants):
    for tag, name in enumerate(variants):
        yield encode(name), tag
        yield escaped(name), tag
        yield encode({name: None}), tag
        yield encode({name: 0}), None
        yield encode(name.lower()), None
    for text in ('{}', 'null', '0', '[]', '"?"', '""'):
        yield text, None


def check_names(enum, machines):
    variants = enum['variants']
    event = enum['name'] == 'GraphwarEvent'
    checks = [] if event else list(unit_cases(variants))
    for arch, vm in machines.items():
        pcs = enum[arch]
        for role in ('seed', 'visit_str'):
            if role not in pcs:
                continue
            for name in variants + ['?', '', variants[-1].lower()]:
                inputs = [name] if role == 'visit_str' else [encode(name), escaped(name) if name else '""']
                for text in inputs:
                    p, consumed = deserialize(vm, pcs, text, role)
                    if name in variants:
                        assert vm.rd(p, 2) == bytes([0, variants.index(name)])
                        assert consumed == (0 if role == 'visit_str' else len(text.encode()))
                    else:
                        assert vm.rd(p, 1) == b'\x01'
        for text, expected in checks:
            p, consumed = deserialize(vm, pcs, text)
            if expected is None:
                assert vm.rd(p, 1) == b'\x01', (arch, text)
            else:
                assert vm.rd(p, 2) == bytes([0, expected]) and consumed == len(text.encode())
    enum['checks'] = checks


def event_cases(name, baseline):
    """Use unambiguous complete documents. A raw Deserialize may accept a prefix."""
    body = json.loads(baseline)[name]
    args = list(body.values())
    yield '{' + escaped(name) + ':' + encode(body) + '}'
    yield encode({name.lower(): body})
    yield encode(name)
    yield encode({name: args + [None]})
    if args:
        yield encode({name: args[:-1]})
    yield baseline[:-1] + ',' + baseline[1:]
    yield encode({name: {'_extra': [{'a': True}], **body}})


class Trace:
    """Watch executable PCs only for the 74 unmodified positive controls."""
    def __init__(self, vm, readers, writers, fragments=()):
        self.readers, self.writers = set(readers), set(writers)
        self.split = {int(item['pc'], 16): item for item in fragments}
        self.tags = defaultdict(set)
        self.vm = vm
        self.handle = vm.uc.hook_add(UC_HOOK_CODE, self.hit)

    def start(self, tag):
        self.tag = tag
        self.read, self.write = [], []
        self.prev = None

    def hit(self, uc, pc, size, _):
        if pc in self.readers:
            self.read.append(pc)
        if pc in self.writers:
            self.write.append(pc)
        if pc in self.split:
            frag = self.split[pc]
            assert size == frag['size']
            if 'from' in frag:
                assert self.prev == int(frag['from'], 16)
            self.tags[pc].add(self.tag)
        self.prev = pc

    def finish(self):
        self.vm.uc.hook_del(self.handle)
        for pc, frag in self.split.items():
            assert self.tags[pc]
            frag['tags'] = sorted(self.tags[pc])


def baseline_events(rows, machines, event, reads, jumps, writes, fragments):
    mac = {arch: [mac_payload(vm.image, name) for name in event['variants']]
           for arch, vm in machines.items() if arch != 'linux'}
    traces = {'linux': Trace(machines['linux'], reads, jumps, fragments)}
    for arch, pairs in mac.items():
        traces[arch] = Trace(machines[arch], [int(row['read'], 16) for row in pairs],
                             [int(row['write'], 16) for row in pairs])
    payloads = []
    for tag, row in enumerate(rows):
        name, text = event['variants'][tag], row['event']
        assert row['tag'] == tag and list(json.loads(text)) == [name]
        trace = traces['linux']
        trace.start(tag)
        raw, encoded = machines['linux'].run(tag, text)
        assert encoded == text and int.from_bytes(raw[:8], 'little') == row['head']
        reader, = trace.read
        assert trace.write == [writes[tag]]
        item = sites.payload(tag, name, reader, reads, jumps, writes)
        for arch, pairs in mac.items():
            trace, vm, pcs = traces[arch], machines[arch], event[arch]
            trace.start(tag)
            p, end = deserialize(vm, pcs, text)
            assert end == len(text.encode()) and vm.rq(p) == row['head']
            assert serialize(vm, pcs, p) == text
            item[arch] = pairs[tag]
            assert trace.read == [int(pairs[tag]['read'], 16)]
            assert trace.write == [int(pairs[tag]['write'], 16)]
        payloads.append(item)
    for trace in traces.values():
        trace.finish()
        assert len(trace.readers) == len(trace.writers) == 74
    assert {int(row['linux']['read'], 16) for row in payloads} == reads.keys()
    return payloads


def verify_forms(rows, machines, event, payloads):
    # Err uses different niches. Measure them with an unknown variant first.
    errors = {}
    for arch, vm in machines.items():
        p, _ = deserialize(vm, event[arch], '{"?":null}')
        errors[arch] = vm.rq(p)
        assert errors[arch] == (INVALID if arch == 'linux' else (1 << 64) - 1)
    event['invalid_head'] = {arch: hex(head) for arch, head in errors.items()}
    for row, payload in zip(rows, payloads, strict=True):
        base, tag = row['event'], row['tag']
        checks = payload['checks'] = []
        more = list(event_cases(payload['name'], base))
        original = {text: text if expected is True else expected for text, expected in row['checks']}
        assert not original.keys() & set(more)
        for text in [*original, *more]:
            _, result = machines['linux'].run(tag, text)
            if text in original:
                assert result == original[text], text
            else:
                assert result is None or result == base, (text, result)
                checks.append((text, None if result is None else True))
            for arch, vm in machines.items():
                if arch == 'linux':
                    continue
                p, end = deserialize(vm, event[arch], text)
                if result is None:
                    assert vm.rq(p) == errors[arch], (arch, text)
                else:
                    assert vm.rq(p) != errors[arch] and end == len(text.encode()), (arch, text)
                    assert serialize(vm, event[arch], p) == result, (arch, text)


def generate():
    ctx = ap.Ctx(ap.SO_DEFAULT)
    machines = {'linux': LinuxLayout()}
    for image in images().values():
        vm = MachMachine(image, lse=True)
        mac_imports(vm, mutexes={}, random_bytes=bytes(range(16)))
        machines['mac_' + image.arch] = vm
    assert set(machines) == {'linux', 'mac_x86_64', 'mac_arm64'}
    enums = list(sites.enum_sites(ctx))
    for enum in enums:
        for arch, vm in machines.items():
            if arch != 'linux':
                enum[arch] = mac_enum(vm.image, enum)
        check_names(enum, machines)
    event, = [enum for enum in enums if enum['name'] == 'GraphwarEvent']
    reads, jumps, writes = sites.dispatch(ctx, event['variants'])
    bodies = {int(pc, 16) for enum in enums for pc in enum['linux'].values()}
    fragments = list(sites.fragments(ctx, bodies | reads.keys() | jumps.keys()))
    rows = [json.loads(line) for line in (sites.DIR / 'event_layout_truth.jsonl').read_text().splitlines()]
    payloads = baseline_events(rows, machines, event, reads, jumps, writes, fragments)
    verify_forms(rows, machines, event, payloads)
    print('enum controls:', sum(len(r['checks']) for r in enums),
          'existing event forms:', sum(len(r['checks']) for r in rows),
          'additional event forms:', sum(len(p['checks']) for p in payloads))
    return enums + payloads + fragments


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(sites.OUT, generate(), write)
    sites.entries(ap.Ctx(ap.SO_DEFAULT))
