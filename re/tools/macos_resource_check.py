#!/usr/bin/env python3
"""Check the named Mach-O constructors and ARM getters against resource_truth.jsonl."""
import argparse
from collections import Counter
import json
import re
import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as ac

from macos_closures import direct_calls
from macos_history import TARGET, load
from macos_machine import MachMachine, mac_imports
from macos_symbols import images, ROOT
from resource_oracle import lookups, setup_record, texture_records


def mach_construct(g, setup, seed):
    vm = MachMachine(g)
    mac_imports(vm, random_bytes=struct.pack('<QQ', seed, 45678))
    obj = vm.alloc(0x300)
    vm.wr(obj, b'\xa5' * 0x300)
    base = vm.alloc(24)
    vm.wr(base, struct.pack('<QQQ', 31, 32, 33))
    match = 'GraphwarSetupControl as godot_core::gen::classes::control::re_export::IControl>::init' if setup else 'GraphwarTextureLoader>::new'
    ctor, = [q for k, addr in g.names.items() if k.endswith(match) for q in addr]
    loads = Counter(q for _, q in direct_calls(g, ctor))
    path = 'PackedScene' if setup else 'Texture2D'
    hook, = [q for k, addr in g.names.items() if '::load' in k and ('::'+path+', &str>') in k for q in addr if q in loads]
    assert loads[hook] == (2 if setup else 119)
    paths = []

    def capture(uc, *_):
        pointer, size = [uc.reg_read(r) for r in vm.args[:2]]
        assert 0 < size <= 128
        paths.append(vm.rd(pointer, size).decode())
        uc.reg_write(vm.result, 0x1000 + len(paths))
        uc.reg_write(vm.args[1 if vm.arm else 2], 0x2000 + len(paths))
        if vm.arm:
            ret = uc.reg_read(ac.UC_ARM64_REG_LR)
        else:
            sp = uc.reg_read(vm.sp)
            ret = vm.rq(sp)
            uc.reg_write(vm.sp, sp + 8)
        uc.reg_write(vm.pc, ret)

    vm.uc.hook_add(UC_HOOK_CODE, capture, begin=hook, end=hook)
    args = [base] if setup else []
    if vm.arm:
        vm.uc.reg_write(ac.UC_ARM64_REG_X8, obj)
    else:
        args.insert(0, obj)
    vm.invoke(ctor,*args)
    return vm, obj, paths


def check(image, rows):
    key_types = {
        m.group(1) for name in image.names if (m := re.search(
            r'RawTable<\(([^,]+), godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::',
            name))
    }
    assert key_types == {
        'alloc::string::String', 'bool', 'u32',
        'graphwarrust::graphwar_mode_manager::AxisMode',
        'graphwarrust::graphwar_mode_manager::FunctionMode',
        'graphwarrust::graphwar_mode_manager::TimeMode',
        'graphwarrust::graphwar_turn_manager::TurnMode',
        'graphwarrust::graphwar_play_screen_control::ViewFunctionMode',
        'graphwarrust::graphwar_texture_loader::ChatTextures',
    }, key_types
    seed = 12345
    assert setup_record(*mach_construct(image, True, seed), seed) == rows[0]
    vm, obj, paths = mach_construct(image, False, seed)
    assert texture_records(vm, obj, paths, seed) == rows[1:]
    if not vm.arm:
        return 0
    getters = []
    for kind in ('skin', 'face', 'hat'):
        name = f'<graphwarrust::graphwar_texture_loader::GraphwarTextureLoader>::get_{kind}_texture'
        entry, = image.names[name]
        getters.append(entry)
    destinations = {to for pc in getters for _, to in direct_calls(image, pc)}
    clone, = [q for name, locations in image.names.items()
              if 'RawGd<' in name and '::clone' in name for q in locations if q in destinations]
    return lookups(vm, obj, rows[1:], getters, clone)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('Enable Python assertions')
    rows = list(map(json.loads, (ROOT / 'fixtures/resource_truth.jsonl').read_text().splitlines()))
    builds = load()[0] if args.history else {TARGET: images()}
    for version, parts in builds.items():
        for arch, image in parts.items():
            calls = check(image, rows)
            print(version, arch, 'two constructors, 9 key types,', calls, 'getter calls')


if __name__ == '__main__':
    main()
