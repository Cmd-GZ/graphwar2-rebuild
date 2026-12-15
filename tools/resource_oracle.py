#!/usr/bin/env python3
"""Execute both 2.0.60 constructors with stand-in Godot handles and TLS.

Run all original table inserts, hashes and resizes. No scene or texture bytes
are required here. See resource_scene.py for paired real engine lifetimes.
"""
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, a64c


def construct(arm, setup, seed=12345):
    vm = AndroidOracle() if arm else LinuxOracle()
    obj = vm.alloc(0x300)
    base = vm.alloc(24)
    tls = vm.alloc(24)
    vm.wr(obj, bytes([0xa5]) * 0x300)
    vm.wr(base, struct.pack('<QQQ', 31, 32, 33))
    vm.wr(tls, struct.pack('<QQQ', seed, 45678, 1))
    paths = []

    def record(uc):
        a, b = ((a64c.UC_ARM64_REG_X0, a64c.UC_ARM64_REG_X1) if arm
                else (UC_X86_REG_RDI, UC_X86_REG_RSI))
        ptr, size = uc.reg_read(a), uc.reg_read(b)
        assert 0 < size <= 128
        paths.append(vm.rd(ptr, size).decode())
        uc.reg_write(a64c.UC_ARM64_REG_X1 if arm else UC_X86_REG_RDX, 0x2000 + len(paths))
        return 0x1000 + len(paths)

    if arm:
        def hook(uc, pc, *_):
            result = tls if pc == 0x4d4c10 else record(uc)
            uc.reg_write(a64c.UC_ARM64_REG_X0, result)
            uc.reg_write(a64c.UC_ARM64_REG_PC, uc.reg_read(a64c.UC_ARM64_REG_X30))
        for pc in (0x4d4c10, 0x4b5aa0 if setup else 0x406994):
            vm.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)
        vm.call(0x4cccd8 if setup else 0x40c2f4, [base] if setup else [], sret=obj)
    else:
        vm.hook(0x94ecd0, lambda _: tls)
        vm.hook(0x4b1b60 if setup else 0x4b1c80, record)
        vm.invoke(0x4cf440 if setup else 0x4c9190, obj, *([base] if setup else []))
    count = 2 if setup else 12
    assert vm.rq(tls) == (seed + count) % (1 << 64)
    return vm, obj, paths


def setup_record(vm, obj, paths, seed):
    assert vm.rd(obj + 0x158, 24) == struct.pack('<QQQ', 31, 32, 33)
    for i in range(2):
        table = obj + 0x170 + i * 48
        assert vm.rd(table + 8, 24) == bytes(24)
        assert vm.rq(table + 32) == (seed + i) % (1 << 64)
        assert vm.rq(table + 40) == 45678
    assert vm.rd(obj + 0x1d0, 32) == struct.pack('<4Q', 0x1001, 0x2001, 0x1002, 0x2002)
    assert len(paths) == 2
    return {'scenes': paths, 'tail': vm.rd(obj + 0x1f0, 9).hex()}


def texture_records(vm, obj, paths, seed):
    # Original RawTable buckets end at ctrl - i*stride. Discard uninitialised
    # padding around enum keys. Identify loads by both words, not file order.
    assert len(paths) == 119
    slots = {}

    def add(addr, offset, key):
        tag = vm.rq(addr) - 0x1001
        assert 0 <= tag < len(paths) and tag not in slots
        assert vm.rq(addr + 8) == tag + 0x2001
        slots[tag] = {'offset': offset, 'key': key, 'path': paths[tag]}

    for i in range(12):
        offset = i * 48
        table = obj + offset
        ctrl, mask, _, size, first, second = struct.unpack('<6Q', vm.rd(table, 48))
        assert mask < 128 and first == (seed + i) % (1 << 64) and second == 45678
        strings = i in (7, 8, 9)
        stride = 40 if strings else 24
        before = len(slots)
        for j, byte in enumerate(vm.rd(ctrl, mask + 1)):
            if byte >= 128:
                continue
            bucket = ctrl - (j + 1) * stride
            if strings:
                n = vm.rq(bucket + 16)
                assert 0 < n < 128
                key = vm.rd(vm.rq(bucket + 8), n).decode()
            else:
                key = int.from_bytes(vm.rd(bucket, 4 if i == 10 else 1), 'little')
            add(bucket + stride - 16, offset, key)
        assert len(slots) - before == size
    for offset in range(0x240, 0x2a0, 16):
        add(obj + offset, offset, None)
    return [slots[j] for j in range(len(paths))]


def lookups(vm, obj, rows, getters=(0x40c1cc, 0x40c0a4, 0x40bf7c), clone_pc=0x3980a4):
    # Android and Apple arm64 retain three named methods. Stub the Godot clone in Some.
    def clone(uc, *_):
        ptr = uc.reg_read(a64c.UC_ARM64_REG_X0)
        uc.reg_write(a64c.UC_ARM64_REG_X0, vm.rq(ptr))
        uc.reg_write(a64c.UC_ARM64_REG_X1, vm.rq(ptr + 8))
        uc.reg_write(a64c.UC_ARM64_REG_PC, uc.reg_read(a64c.UC_ARM64_REG_X30))

    vm.uc.hook_add(UC_HOOK_CODE, clone, begin=clone_pc, end=clone_pc)
    name, out = vm.alloc(128), vm.alloc(24)
    probes = {r['key'] for r in rows if isinstance(r['key'], str)}
    probes.update(('', 'no_hat ', 'No_hat', '未登记', 'blue\0'))
    for offset, pc in zip((0x150, 0x180, 0x1b0), getters, strict=True):
        expected = {r['key']: i for i, r in enumerate(rows) if r['offset'] == offset}
        for value in sorted(probes):
            encoded = value.encode()
            vm.wr(name, encoded + b'\xff')
            vm.wr(out, b'\xa5' * 24)
            if isinstance(vm, AndroidOracle):
                vm.call(pc, [obj, name, len(encoded)], sret=out)
            else:
                vm.uc.reg_write(a64c.UC_ARM64_REG_X8, out)
                vm.invoke(pc, obj, name, len(encoded))
            tag = expected.get(value)
            if tag is None:
                assert vm.rq(out) == 0
            else:
                assert vm.rd(out, 24) == struct.pack('<3Q', 1, 0x1001 + tag, 0x2001 + tag)
    return 3 * len(probes)


def records(arm, seed):
    setup = setup_record(*construct(arm, True, seed), seed)
    vm, obj, paths = construct(arm, False, seed)
    rows = texture_records(vm, obj, paths, seed)
    if arm:
        print(f'Android getter lookups: {lookups(vm, obj, rows)} (seed={seed})')
    return [setup, *rows]


def main():
    write = fixture_mode(__doc__)
    rows = records(False, 12345)
    for arm, seed in ((True, 12345), (False, 2**64 - 1), (True, 2**64 - 1)):
        assert rows == records(arm, seed)
    jsonl(ROOT / 'fixtures/resource_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
