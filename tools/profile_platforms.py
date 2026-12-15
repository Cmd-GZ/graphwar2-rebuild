#!/usr/bin/env python3
"""Check 2.0.60 profile constructors and mutations on five images.

Execute through the load/save boundaries. Do not call a real file or engine.
Compare the mutation argument, state at every save and final fields with the
existing Linux file-I/O corpus. Skip methods inlined away on a given image.
"""
import argparse
import json
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from module_container_oracle import AndroidOracle, MAGIC
from plane_state_oracle import GodotCalls
from player_config_oracle import DEFAULTS, METHODS
from windows_machine import WindowsMachine

NAMES = ('new', 'load', 'lock', 'save', 'unlock', 'hat', 'face', 'skin')
ANDROID = (0x3914f4, 0x3917d4, 0x392248, 0x392388, 0x392964, 0x392a38, 0x392b10, 0x392be8)


def method(name):
    return {'on_text_change': 'set_name', 'toggle_mute': 'set_muted'}.get(
        name, 'set_' + name if name in ('skin', 'face', 'hat') else name)


def machines():
    yield 'linux', LinuxOracle(), {n: METHODS[n] for n in NAMES}, None
    yield 'android', AndroidOracle(), dict(zip(NAMES, ANDROID)), None
    w = WindowsMachine()
    addrs = {}
    for name in (*NAMES, 'on_text_change', 'toggle_mute'):
        label = method(name)
        marker = 'GraphwarPlayerConfig' + str(len(label)) + label + '17h'
        addrs[name], = [p for p, paths in w.text.items() if any(marker in s for s in paths)]
    yield 'windows', w, addrs, w.memory_imports()
    for arch, image in images().items():
        vm = MachMachine(image, lse=True)
        prefix = '<graphwarrust::graphwar_player_config::GraphwarPlayerConfig>::'
        yield 'macos/' + arch, vm, {n: image.one(prefix + method(n)) for n in NAMES}, mac_imports(vm)


def state(vm, p):
    def text(offset):
        cap, ptr, n = struct.unpack('<3Q', vm.rd(p + offset, 24))
        assert n <= cap < 4096
        return vm.rd(ptr, n).decode() if n else ''

    counter, unlocked, muted = struct.unpack('<IBB', vm.rd(p + 168, 6))
    assert unlocked in (0, 1) and muted in (0, 1)
    return dict(name=text(0), saved=[text(i) for i in (24, 48, 72)],
                active=[text(i) for i in (96, 120, 144)], counter=counter,
                unlocked=bool(unlocked), muted=bool(muted))


def observe(label, vm, addrs, allocated, rows):
    loads, saves = [], []
    win = label == 'windows'
    is_arm = label in ('macos/arm64', 'android')
    first = arm.UC_ARM64_REG_X0 if is_arm else (x86.UC_X86_REG_RCX if win else x86.UC_X86_REG_RDI)

    def io(uc, pc, _, dest):
        dest.append(state(vm, uc.reg_read(first)))
        if is_arm:
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)

    for name, dest in (('load', loads), ('save', saves)):
        pc = addrs[name]
        vm.uc.hook_add(UC_HOOK_CODE, io, dest, begin=pc, end=pc)
    obj = vm.alloc(176)
    vm.wr(obj, bytes([0xa5]) * 176)
    if label == 'android':
        vm.call(addrs['new'], sret=obj, max_steps=1_000_000)
        assert vm.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
    elif is_arm:
        vm.uc.reg_write(arm.UC_ARM64_REG_X8, obj)
        vm.invoke(addrs['new'])
    else:
        vm.invoke(addrs['new'], obj)
    initial = state(vm, obj)
    assert loads == [initial] and not saves
    assert initial == dict(name='', counter=0, muted=False, unlocked=label != 'android',
                           active=['yellow', 'regular_eyes', 'soldier_helmet'],
                           saved=['yellow', 'regular_eyes', 'soldier_helmet']), (label, initial)

    def store(ptr, value):
        raw = value.encode()
        n = len(raw)
        data = vm.alloc(n) if n else 1
        if n:
            vm.wr(data, raw)
            if allocated is not None:
                allocated[data] = (n, 1) if win else n
        vm.wr(ptr, struct.pack('<3Q', n, data, n))

    count = writes = 0
    for row in rows:
        s = row['initial']
        if not s:
            continue
        for i, value in enumerate([s['name'], *s['saved'], *s['active']]):
            store(obj + 24 * i, value)
        vm.wr(obj + 168, struct.pack('<IBB', s['counter'], s['unlocked'], s['muted']))
        assert state(vm, obj) == s
        for step in row['steps']:
            op = step['method']
            if op not in addrs or op in ('new', 'load', 'save'):
                break
            saves.clear()
            args = [obj]
            if op in ('skin', 'face', 'hat', 'on_text_change'):
                args.append(vm.alloc(24))
                store(args[-1], step['value'])
            elif op == 'toggle_mute':
                args.append(int(not s['muted']))
            vm.invoke(addrs[op], *args)
            assert saves == step['at_save'] and state(vm, obj) == step['state'], (
                label, op, saves, state(vm, obj), step)
            s = step['state']
            count += 1
            writes += len(saves)
    print(label, 'before load', initial['unlocked'], count, 'mutations', writes, 'save calls')
    assert (count, writes) == ((69, 39) if win else (49, 19))


class AndroidRead(GodotCalls):
    """Run new -> load including the in-image line parser and OS fallback."""

    def __init__(self):
        super().__init__(AndroidOracle())
        binding = self.e.rq(0x8aed10)
        self.e.wr(binding + 0x14f0, b'\1')
        drop = self.e.alloc(16)
        self.e.wq(binding + 0x11e0, drop)
        self.live = {}
        self.token = 0
        for pc, fn in (
            (0x41ee98, self.open), (0x7b2b70, lambda: self.gstring(self.file)),
            (0x7c63f4, self.fmt), (0x7b3300, self.close), (drop, self.drop),
            (0x7d8d00, self.os), (0x36b48c, self.has), (0x36b180, self.get),
            (0x7d3aa4, lambda: 0),  # synthetic FileAccess retains another reference
            *((rtti, lambda: None) for rtti in (0x382798, 0x3835d8, 0x382db4)),
        ):
            self.hook(None, pc, fn)

    def open(self):
        assert self.e.rd(self.arg(0), self.arg(1)) == b'user://player.config'
        assert self.arg(2) == 1
        self.opens += 1
        self.e.wr(self.out(), struct.pack('<3Q', int(self.file is not None), 1, 2))

    def close(self):
        assert self.file is not None
        self.closes += 1

    def os(self):
        self.uc.reg_write(arm.UC_ARM64_REG_X1, 3)
        return 4

    def key(self, op):
        name = self.e.rd(self.arg(1), self.arg(2)).decode()
        self.env_calls.append([op, name])
        return name

    def has(self):
        return int(self.key('has') in self.env)

    def get(self):
        return self.gstring(self.env[self.key('get')])

    def gstring(self, text):
        self.token += 1
        self.live[self.token] = text.encode()
        return self.token

    def drop(self):
        del self.live[self.e.rq(self.arg(0))]

    def fmt(self):
        data = self.live[self.e.rq(self.arg(0))]
        p = self.e.rq(self.arg(1))
        assert self.e.rq(p + 16) == 0
        if data:
            buf = self.e.alloc(len(data))
            self.e.wr(buf, data)
            self.e.wr(p, struct.pack('<3Q', len(data), buf, len(data)))
        return 0

    def run(self, rows):
        checks = changed = 0
        for row in rows:
            step = row['steps'][0]
            if step['method'] != 'new':
                continue
            self.file, self.env = row['file_text'], row['env']
            self.opens = self.closes = 0
            self.env_calls = []
            obj = self.e.alloc(176)
            self.e.call(ANDROID[0], sret=obj, max_steps=1_000_000)
            assert self.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
            actual = state(self.e, obj)
            assert not self.live and self.env_calls == step['env_calls']
            assert (self.opens, self.closes) == (step['read_opens'], step['closes'])
            expected = dict(step['state'], unlocked=False, saved=DEFAULTS)
            assert actual == expected, (actual, expected)
            checks += 1
            changed += int(step['state']['saved'] != actual['saved'])
        print('Android new -> load', checks, 'profiles,', changed, 'distinct saved triples vs Linux')
        assert (checks, changed) == (28, 10)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    if not __debug__:
        raise SystemExit('This check requires assertions.')
    rows = [json.loads(r) for r in (ROOT / 'fixtures/player_config_truth.jsonl').read_text().splitlines()]
    AndroidRead().run(rows)
    for machine in machines():
        observe(*machine, rows)
