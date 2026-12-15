#!/usr/bin/env python3
"""Exercise real team palette constructors and selection with an injected rand thread state."""
import struct
from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from appearance_sync import COLOR, method_name
from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_closures import direct_calls
from macos_history import load, require
from macos_machine import MachMachine, mac_imports
from manager_callbacks import seed_map
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/color_selection_truth.jsonl'
LINUX = (0x465620, 0x464d10, 0x750180, False)
ANDROID = (0x49cbe8, 0x49c244, 0x6c7ff8, True)


def create(vm, new):
    queue, handler, container, ctrl = [vm.alloc(n) for n in (88, 56, 72, 32)]
    vm.wr(ctrl, b'\xff' * 32)
    vm.wr(queue, struct.pack('<11Q', 2, 1, 0, 16, vm.alloc(16 * 72), 15, 0, 0, 8, 0, 0))
    vm.wr(container, struct.pack('<9Q', 1, 2, 0, ctrl, 0, 0, 0, 12, 22))
    vm.wr(handler, struct.pack('<7Q', queue, ctrl, 0, 0, 0, 13, 22))
    rc = vm.invoke(new, handler, queue, container)
    require(vm.rq(rc) == 1 and vm.rq(rc + 32) == queue and vm.rq(handler + 32) == 2, 'constructor')
    return rc + 24, queue


def rng(vm, get_state, aarch64):
    state = vm.alloc(0x180)
    vm.wq(state, 1)

    def supply(uc, *_):
        vm.wq(state, vm.rq(state) + 1)
        if aarch64:
            uc.reg_write(arm.UC_ARM64_REG_X0, state)
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RAX, state)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    vm.uc.hook_add(UC_HOOK_CODE, supply, begin=get_state, end=get_state)
    vm.uc.ctl_flush_tb()
    return state


def mac_entry(image, method):
    return image.one(method_name(('graphwar_color_manager', COLOR, method)))


def mac_spec(image):
    add = mac_entry(image, 'add_team_color')
    _, tls = list(direct_calls(image, add))[1]
    if tls in image.names.get('rand::random::<usize>', ()):
        _, tls = next(iter(direct_calls(image, tls)))
    return mac_entry(image, 'new'), add, tls, image.arch == 'arm64'


def buckets(vm, addr):
    rows = {}
    for p in LinuxOracle.buckets(vm, addr, 32):
        key, cap, ptr, count = struct.unpack('<B7x3Q', vm.rd(p, 32))
        require(count == 6 and cap == 8, 'vec layout')
        rows[key] = [list(vm.rd(ptr + 3*i, 3)) for i in range(count)]
    require(set(rows) == {0, 1}, 'two teams')
    return [rows[0], rows[1]]


def traced_constructor(vm, new, image, aarch64):
    if image:
        entries = image.names.get(method_name(('graphwar_color_manager', COLOR, 'init_team_colors')))
        if not entries:
            # 2.0.53/54 have inlined pushes in new.
            return create(vm, new)
        init, = entries
    else:
        init = 0x49c660 if aarch64 else 0x465070
    sites = []

    def visit(uc, *_):
        if aarch64:
            sites.append(uc.reg_read(arm.UC_ARM64_REG_LR) - 4)
        else:
            sites.append(vm.rq(uc.reg_read(x86.UC_X86_REG_RSP)) - 5)

    hook = vm.uc.hook_add(UC_HOOK_CODE, visit, begin=init, end=init)
    try:
        ret = create(vm, new)
    finally:
        vm.uc.hook_del(hook)
    if image:
        require(len(sites) == 1, f'{image.arch} init {sites}')
    else:
        require(sites == [0x419148 if aarch64 else 0x5241e9], f'init {sites}')
    return ret


def direct_init(vm, image):
    out = vm.alloc(48)
    if image:
        fn = mac_entry(image, 'init_team_colors')
        if vm.arm:
            vm.uc.reg_write(arm.UC_ARM64_REG_X8, out)
            vm.invoke(fn)
        else:
            vm.invoke(fn, out)
    elif isinstance(vm, ArmClient):
        vm.call(0x49c660, sret=out, max_steps=1000000)
    else:
        vm.invoke(0x465070, out)
    return buckets(vm, out)


def empty_vector(vm, manager, queue, state):
    """Linux, synthetic pool. Stop at panic rather than attempting to unwind."""
    bucket = next(vm.buckets(manager + 72, 32))
    team = vm.rd(bucket, 1)[0]
    vm.wq(bucket + 24, 0)
    vm.wq(state + 0x110, 0)
    seed_map(vm, vm, manager + 24, 8, {})
    sites = []

    def stop(uc, *_):
        sites.append(vm.rq(uc.reg_read(x86.UC_X86_REG_RSP)) - 6)
        uc.reg_write(x86.UC_X86_REG_RAX, bucket)
        uc.emu_stop()

    hook = vm.uc.hook_add(UC_HOOK_CODE, stop, begin=0x9264d0, end=0x9264d0)
    try:
        vm.call(LINUX[1], [manager, 0, team])
    finally:
        vm.uc.hook_del(hook)
    require(sites == [0x46502d] and vm.rq(state + 0x110) == 2 and
            vm.rq(queue + 48) == vm.rq(manager + 48) == 0, 'empty Vec panic')
    vm.wq(bucket + 24, 6)


def sample(linux, vm, spec, image=None):
    new, add, tls, aarch64 = spec
    manager, queue = traced_constructor(vm, new, image, aarch64)
    state = rng(vm, tls, aarch64)
    palettes = buckets(vm, manager + 72)
    if not image or method_name(('graphwar_color_manager', COLOR, 'init_team_colors')) in image.names:
        require(direct_init(vm, image) == palettes, 'standalone vs new')
    if image:
        require(any('HashMap<graphwarrust::graphwar_team_manager::GraphwarTeam, '
                    'alloc::vec::Vec<graphwarrust::graphwar_color_manager::GraphwarColor>' in name
                    for name in image.names), 'typed pool map')
    # A full-width start for each residue, including usize::MAX. Each low byte
    # in the tail is paired with nonzero high bytes in its own 32-bit word.
    inputs = [[n & 0xffffffff, n >> 32, 0x112233b3, 0x556677b4, 0x99aabbff]
              for n in (0, 1, 2, 2**64-1, 2**32, 2**32+1)]

    def choose(team, palette, mask, words):
        old = {i: rgb for i, rgb in enumerate(palette) if mask >> i & 1}
        seed_map(linux, vm, manager + 24, 8, {
            k: struct.pack('<IBBBx', k, *rgb) for k, rgb in old.items()})
        vm.wr(state + 16, struct.pack('<5I', *words))
        vm.wq(state + 0x110, 0)
        # Reassign key 0. Its previous color must remain occupied during lookup.
        vm.invoke(add, manager, 0, team)
        require(vm.rq(queue+48) == 1 and vm.rq(queue+40) == 15 and vm.rq(queue+16) == 0, 'queue')
        payload = vm.rq(queue+32) + 15*72
        tag, key, r, g, b = struct.unpack('<QIBBB', vm.rd(payload, 15))
        vm.wq(queue + 48, 0)
        require((tag, key) == ((1 << 63) + 61, 0), 'event')
        old[key] = [r, g, b]
        current = {int.from_bytes(vm.rd(p, 4), 'little'): list(vm.rd(p+4, 3))
                   for p in LinuxOracle.buckets(vm, manager+24, 8)}
        require(old == current and len(old) == vm.rq(manager+48) and vm.rq(state) == 1, 'writeback')
        return [r, g, b, vm.rq(state+0x110)]

    snapshot = vm.rd(manager + 72, 48)
    for team, palette in enumerate(palettes):
        grid = [[choose(team, palette, mask, words) for words in inputs] for mask in range(64)]
        # No pool for a valid team. Do not pass 2 as a GraphwarTeam.
        seed_map(linux, vm, manager + 72, 32, {})
        missing = choose(team, palette, 0, inputs[3])
        vm.wr(manager + 72, snapshot)
        yield dict(team=team, palette=palette, words=inputs, grid=grid, missing=missing)
    if vm is linux:
        empty_vector(vm, manager, queue, state)


def main():
    write = fixture_mode(__doc__)
    linux = LinuxOracle()
    linux.init_event_bus()
    rows = list(sample(linux, linux, LINUX))
    require(rows == list(sample(linux, ArmClient(), ANDROID)), 'Android')
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            mac_imports(vm, random_bytes=struct.pack('<QQ', 11, 22))
            require(rows == list(sample(linux, vm, mac_spec(image), image)), f'{version} {arch}')
    jsonl(OUT, rows, write)
    print('10 constructors, 6 standalone entries, 768 choices + two missing pools per image, Linux empty Vec')


if __name__ == '__main__':
    main()
