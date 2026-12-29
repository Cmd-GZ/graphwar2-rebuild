#!/usr/bin/env python3
"""Exercise real team palette constructors and selection with a fixed random stream.

Pass --check to reproduce the original rows. --player adds a symbolized Linux
library to the comparison. Only the reference run may write the fixture.
"""
import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from appearance_sync import COLOR, method_name
from linux_oracle import LinuxOracle, ROOT, jsonl
from lan_tick_return import method as player_method
from player_machine import Machine, player_elf_machines
from macos_closures import direct_calls
from macos_history import load, require
from macos_machine import MachMachine, mac_imports
from manager_callbacks import create_pair, seed_map
from manager_constructor_oracle import ArmClient

OUT = ROOT / 'fixtures/color_selection_truth.jsonl'
LINUX = (0x465620, 0x464d10, 0x750180, False)
ANDROID = (0x49cbe8, 0x49c244, 0x6c7ff8, True)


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
            return create_pair(vm, new)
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
        ret = create_pair(vm, new)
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
    yield from choices(linux, vm, add, manager, queue, state, palettes)


def choices(linux, vm, add, manager, queue, state, palettes):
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


BYTE = "rand::random::<u8>"
INDEX = "rand::random::<usize>"
RANDOM_CALLS = {
    ("2.0.54", "x86_64"): (0xC0850, [
        (0xC0A57, 0xB35A0, BYTE), (0xC0A69, 0xB35A0, BYTE), (0xC0A7B, 0xB35A0, BYTE),
    ]),
    ("2.0.57", "x86_64"): (0x124D00, [
        (0x124DC0, 0x120430, INDEX), (0x124ED4, 0x120360, BYTE),
        (0x124EE6, 0x120360, BYTE), (0x124EF6, 0x120360, BYTE),
    ]),
    ("2.0.57", "arm64"): (0xC7F6C, [(0xC8038, 0xC371C, INDEX)]),
    ("2.0.60", "x86_64"): (0x17D700, [
        (0x17D904, 0x179730, BYTE), (0x17D916, 0x179730, BYTE), (0x17D926, 0x179730, BYTE),
    ]),
    ("2.0.60", "arm64"): (0x842F4, [(0x843C0, 0x7F79C, INDEX)]),
}


def random_types(images):
    """Resolve direct calls only. Some targets inline the random draw."""
    observed = {}
    for version, pair in images.items():
        for arch, image in pair.items():
            entry = mac_entry(image, 'add_team_color')
            random = {address for name, addresses in image.names.items()
                      if name.startswith('rand::random::<') for address in addresses}
            hits = []
            for site, target in direct_calls(image, entry):
                if target in random:
                    # A second name at the same address would make the type ambiguous.
                    name, = [n for n, addresses in image.names.items() if target in addresses]
                    hits.append((site, target, name))
            if hits:
                observed[version, arch] = entry, hits
    require(observed == RANDOM_CALLS, ('palette direct calls', observed))
    print('macOS direct palette draws:', sum(len(row[1]) for row in observed.values()),
          'across', len(observed), 'slices with named calls')


class Player(Machine):
    def wq(self, ptr, value):
        self.wr(ptr, struct.pack('<Q', value))


def player_rows(linux, path):
    vm = Player(path)
    owner = 'graphwar_color_manager::GraphwarColorManager'
    manager, queue = create_pair(vm, player_method(vm, owner, 'new'))
    add = player_method(vm, owner, 'add_team_color')
    state = rng(vm, vm.one('rand::rngs::thread::thread_rng'), False)
    palettes = buckets(vm, manager + 72)
    return list(choices(linux, vm, add, manager, queue, state, palettes))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--player', type=Path, action='append', default=[],
                        help='also check a symbolized Linux x86-64 player')
    args = parser.parse_args()
    if args.player and args.write:
        parser.error('use --player with --check')
    players = player_elf_machines(args.player)
    require(all(abi == 62 for abi in players.values()), 'expected Linux x86-64 players')
    linux = LinuxOracle()
    linux.init_event_bus()
    rows = list(sample(linux, linux, LINUX))
    require(rows == list(sample(linux, ArmClient(), ANDROID)), 'Android')
    images = load()[0]
    random_types(images)
    for version, pair in images.items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            mac_imports(vm, random_bytes=struct.pack('<QQ', 11, 22))
            require(rows == list(sample(linux, vm, mac_spec(image), image)), f'{version} {arch}')
    jsonl(OUT, rows, args.write)
    print('10 original constructors, 6 standalone entries, 768 choices + two missing pools per image, Linux empty Vec')
    for path in players:
        require(player_rows(linux, path) == rows, ('player palette', path))
        print('Linux player matched both palettes, 768 choices and two missing pools')


if __name__ == '__main__':
    main()
