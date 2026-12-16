#!/usr/bin/env python3
"""Handshake discriminant and latch via the installed client connection callbacks.

Fill the scratch stack beneath new() to distinguish undefined bytes from an
initial id. There is no socket. Only the transport state byte is injected.
"""
import json
import struct

from unicorn import UC_HOOK_CODE, arm64_const as a, x86_const as x

from button_callbacks import mac_tables
from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl
from macos_history import load, require, tsv
from macos_machine import MachMachine, mac_imports
from manager_callbacks import check_wrong_tag, handler_inputs
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/connection_option_truth.jsonl'
OWNER = 'GraphwarClientConnectionHandler'
HIGH = 1 << 63
MAX = 2**32 - 1


def installed(vm, arch, fill, image):
    declarations = [r for r in tsv('manager_callbacks.tsv') if r['owner'] == OWNER]
    key = declarations[0]['module'], OWNER, declarations[0]['method']
    if image:
        spec = [(key, int(r['ordinal']), r['consumer'], 8) for r in declarations]
        records = mac_tables(image, spec, events=True, callers={key: (*key[:2], 'new')})
        new = records[0][0]
        tables = [row[1] for row in records]
    else:
        new = int(declarations[0][arch + '_caller'], 16)
        tables = [int(r[arch + '_vt'], 16) for r in declarations]
    sp = a.UC_ARM64_REG_SP if arch in ('android', 'arm64') else x.UC_X86_REG_RSP

    def fill_stack(uc, *_):
        vm.wr(uc.reg_read(sp) - 0x800, bytes([fill]) * 0x800)

    handler, queue, container = handler_inputs(vm)
    buf = vm.alloc(32)
    vm.wr(buf, bytes(range(32)))  # opaque address bytes, never used for a connection
    hook = vm.uc.hook_add(UC_HOOK_CODE, fill_stack, begin=new, end=new)
    try:
        rc = vm.invoke(new, handler, queue, container, buf)
    finally:
        vm.uc.hook_del(hook)
    require(struct.unpack('<3Q', vm.rd(rc, 24)) == (1, 28, 0), 'reference counts')
    require(vm.rd(rc+32, 32) == bytes(range(32)) and vm.rq(rc+64) == rc and
            vm.rq(rc+80) == queue and vm.rq(rc+88) == container, 'constructor arguments')
    require(not vm.rq(rc+104) and not vm.rd(rc+128, 1)[0], 'initial thread and latch')
    tags = next(r['subscriptions'] for r in map(json.loads, (
        OUT.parent / 'manager_constructor_truth.jsonl').read_text().splitlines()) if r['name'] == OWNER)
    slots = sorted((int.from_bytes(vm.rd(row, 4), 'little'), vm.rq(entry),
                    vm.rq(row+8), vm.rq(row+16))
                   for entry in LinuxOracle.buckets(vm, handler+8, 56)
                   for row in LinuxOracle.buckets(vm, entry+8, 24))
    result = {}
    expected = tables[:2] + [tables[2]]*24
    for i, ((seq, tag, weak, vt), (wire, _), wanted) in enumerate(zip(slots, tags, expected, strict=True)):
        require(seq == i+1 and wire == tag and vt == wanted and vm.rq(weak) == rc, 'subscriptions')
        result[tag] = vm.rq(vt+32), weak
    require(len(result) == 26, 'all tags')
    return rc, queue, result


def sample(vm, arch, fill, image=None, version='2.0.60'):
    locks = {}
    if image:
        mac_imports(vm, random_bytes=struct.pack('<QQ', 11, 22), mutexes=locks)
        name = f'<graphwarrust::graphwar_client_connection_handler::{OWNER}>::disconnect'
        close = image.one(name)
    else:
        close = 0x4592d0 if arch == 'linux' else 0x48a8a0
    rc, queue, callbacks = installed(vm, arch, fill, image)
    state = vm.rq(rc+96) + (25 if image else 21)
    fd = vm.rq(rc+72) + (28 if image else 24)
    unused = 1 if image else fill * 0x01010101
    require(vm.rq(rc+24) == unused << 32 and vm.rd(state, 1) == b'\0', 'initial option')
    event = vm.alloc(72)
    for op, value in [('initial', 0), ('disconnect', 0), ('state', 1), ('tick', 17),
                      ('state', 2), ('tick', 18), ('tick', 19), ('forward', 1),
                      ('ack', 0), ('disconnect', 0), ('tick', 20),
                      ('ack', MAX), ('ack', 92), ('disconnect', 0)]:
        if op == 'state':
            vm.wr(state, bytes([value]))
        elif op == 'disconnect':
            vm.invoke(close, rc+24)
        elif op != 'initial':
            tag = {'tick': 0, 'ack': 7, 'forward': 1}[op]
            vm.wr(event, struct.pack('<QI60x', HIGH + tag, value))
            fn, weak = callbacks[tag]
            vm.invoke(fn, weak, event)
        active, conn = struct.unpack('<II', vm.rd(rc+24, 8))
        require(active == 1 or (active == 0 and conn == unused), 'invalid option')
        require(vm.rd(fd, 4) == bytes([255])*4 and not vm.rq(rc+16) and not vm.rq(queue+16),
                'unexpected transport or borrow')
        require(not any(locks.values()) and vm.rq(rc) == 1 and vm.rq(rc+8) == 28, 'lifetime')
        n = vm.rq(queue+48)
        require(n <= 1 and vm.rq(queue+40) == 15, 'queue')
        if n:
            p = vm.rq(queue+32) + 15*72
            major, minor = version.rsplit('.', 1)
            require(vm.rq(p) == HIGH+4, 'NewConnectionRequest')
            for off, text in ((8, major), (32, minor)):
                cap, ptr, length = struct.unpack('<3Q', vm.rd(p+off, 24))
                require(cap == length == len(text) and vm.rd(ptr, length) == text.encode(), 'version')
            vm.wq(queue+48, 0)
        yield dict(op=op, value=value, connection=conn if active else None, state=vm.rd(state, 1)[0],
                   latch=vm.rd(rc+128, 1)[0], out=[4] if n else [])
    if image:
        require(len(locks) == 2, 'both mutexes')


def main():
    write = fixture_mode(__doc__)
    versions = load()[0]
    truth = None
    for fill in (0xa5, 0x5a):
        linux = LinuxOracle()
        linux.init_event_bus()
        rows = list(sample(linux, 'linux', fill))
        check_wrong_tag(linux, [(0x459950, 0x459980)])
        truth = truth or rows
        require(rows == truth == list(sample(ArmClient(), 'android', fill)), 'ELF trace')
        for version, pair in versions.items():
            for arch, image in pair.items():
                vm = MachMachine(image, lse=True)
                require(truth == list(sample(vm, arch, fill, image, version)), f'{arch} {version}')
    jsonl(OUT, truth, write)
    print('10 images, 2 stack fills, 26 installed slots,', len(truth), 'steps')


if __name__ == '__main__':
    main()
