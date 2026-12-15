#!/usr/bin/env python3
"""Verify the independent Turn and Mode replays, queue borrows and turn mutex."""
import itertools
import struct
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as a, x86_const as x

from button_callbacks import method_name
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import handler_inputs, mac_callback_tables
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/mode_publish.jsonl'
HIGH = 1 << 63


def sample(vm, arch, image=None):
    locks = {}
    if image:
        mac_imports(vm, random_bytes=struct.pack('<2Q', 11, 22), mutexes=locks)
    arm = arch in ('arm64', 'android')
    h, q, c = handler_inputs(vm)
    rows = list(tsv('manager_callbacks.tsv'))
    managers = {}
    setters = {}
    for kind in ('Mode', 'Turn'):
        owner = 'Graphwar' + kind + 'Manager'
        r = next(r for r in rows if r['owner'] == owner and r['consumer'] == 'new_connection_event')
        key = (r['module'], owner, r['method'])
        if image:
            item = (key, int(r['ordinal']), r['consumer'], 8)
            (new, vt, _, _), = mac_callback_tables(image, [item])
            for field in (('axis', 'function', 'time') if kind == 'Mode' else ('turn',)):
                name = method_name((*key[:2], f'set_{field}_mode'))
                if name in image.names:
                    setters[field] = image.one(name)
        else:
            new, vt = (int(r[arch + suffix], 16) for suffix in ('_caller', '_vt'))
            setters.update(dict(axis=0x497dc8, function=0x497ec0, time=0x497e44, turn=0x49a1f4)
                           if arm else dict(time=0x518530, turn=0x462d20))
        rc = vm.invoke(new, h, q, c)
        entry, = [p for p in LinuxOracle.buckets(vm, h+8, 56) if vm.rq(p) == 5]
        env, = [vm.rq(p+8) for p in LinuxOracle.buckets(vm, entry+8, 24) if vm.rq(p+16) == vt]
        require(vm.rq(env) == rc and vm.rq(rc+32) == q, kind)
        managers[kind] = (rc+24, vm.rq(vt+32), env)

    mode = managers['Mode'][0]
    box = vm.rq(managers['Turn'][0]+24)
    turn = box + (32 if image else 24) + 88
    require(vm.rd(mode+24, 3) == bytes((1, 3, 0)) and vm.rd(turn, 1) == b'\0', 'defaults')
    add = (image.one(method_name(('graphwar_event_queue', 'GraphwarEventQueue', 'add_event')))
           if image else (0x3d7a40 if arm else 0x3d3530))
    operations, writes = [], []

    def publish(uc, *_):
        p = uc.reg_read(a.UC_ARM64_REG_X1 if arm else x.UC_X86_REG_RSI)
        tag = vm.rq(p)-HIGH
        value = vm.rd(p+8, 1)[0]
        addr = {45:mode+25, 46:mode+26, 48:mode+24, 47:turn}[tag]
        require(vm.rd(addr, 1)[0] == value and vm.rq(q+16) == 2**64-1, 'publish')
        locked = locks.get(vm.rq(box+16), False) if image else vm.rd(box+16, 4) != bytes(4)
        require(locked == (tag == 47), 'turn lock')
        operations.append([tag, value])

    def borrow(uc, access, addr, size, value, data):
        require(size == 8 and value in (-1, 0), 'borrow')
        writes.append(value)

    hooks = [vm.uc.hook_add(UC_HOOK_CODE, publish, begin=add, end=add),
             vm.uc.hook_add(UC_HOOK_MEM_WRITE, borrow, begin=q+16, end=q+23)]
    vm.uc.ctl_flush_tb()
    event = vm.alloc(72)
    vm.wr(event, struct.pack('<QI60x', HIGH+5, 42))

    def drive(fn, arg, value, count):
        operations.clear()
        writes.clear()
        vm.wq(q+48, 0)
        vm.invoke(fn, arg, value)
        require(writes == [-1, 0]*count and len(operations) == vm.rq(q+48) == count,
                f'{arch} {fn:#x} {operations} {writes}')
        require(not any(locks.values()) and not vm.rq(q+16), 'release')
        return operations.copy()

    try:
        for axis, function, turn_mode, time in itertools.product(range(4), range(2), range(2), range(6)):
            for field, value, tag, address in [('axis',axis,45,mode+25), ('function',function,46,mode+26),
                                               ('time',time,48,mode+24), ('turn',turn_mode,47,turn)]:
                if field in setters:
                    obj = managers['Turn'][0] if field == 'turn' else mode
                    require(drive(setters[field], obj, value, 1) == [[tag, value]], field)
                else:
                    require(field != 'turn', 'missing turn setter')
                    vm.wr(address, bytes([value]))
            replay = {}
            for kind, count in [('Mode', 3), ('Turn', 1)]:
                obj, fn, env = managers[kind]
                replay[kind] = drive(fn, env, event, count)
                require(vm.rq(obj-24) == 1 and not vm.rq(obj-8), kind)
            yield dict(values=[axis, function, turn_mode, time], **replay)
    finally:
        for h in hooks:
            vm.uc.hook_del(h)


def main():
    write = fixture_mode(__doc__)
    truth = list(sample(LinuxOracle(), 'linux'))
    require(truth == list(sample(ArmClient(), 'android')), 'Android')
    for version, pair in load()[0].items():
        for arch, img in pair.items():
            require(truth == list(sample(MachMachine(img, lse=True), arch, img)), f'{version} {arch}')
    jsonl(OUT, truth, write)
    print(len(truth), 'mode combinations', 4*len(truth), 'replayed events per image')


if __name__ == '__main__':
    main()
