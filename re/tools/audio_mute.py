#!/usr/bin/env python3
"""Run the Linux toggle_mute command and the three Windows mute entries.

Only the Godot calls, in-memory textures and Linux profile save are stand-ins.
The save hook observes the state before the caller increments its counter.
"""
import struct
from itertools import product

from audio_control_oracle import Audio, DI, DX, SI, install_icons, seed_icons


def check_button():
    a = Audio()
    # The constructor starts with an empty texture map. Master is still updated.
    assert a.volume(False, True)['calls'] == [['mute', 1]]
    assert a.volume(False, False)['calls'] == [['mute', 0]]
    install_icons(a)
    root = a.alloc(0x1720)
    profile = a.rc(0xb0)
    a.wq(root + 0x16a8, profile)
    command = b'toggle_mute'
    arg = a.alloc(len(command))
    a.wr(arg, command)

    def save(uc):
        assert uc.reg_read(DI) == profile + 24
        assert a.rq(profile + 16) == (1 << 64) - 1 and not a.rq(a.scene - 8)
        assert a.u32(profile + 0xc0) == 97
        a.actions.append(['save', a.rd(profile + 0xc5, 1)[0]])

    a.hook(0x417560, save)
    for present, user, hidden, disk in product((0, 1), repeat=4):
        a.wq(root + 0x16f0, a.scene - 24 if present else 0)
        a.wr(a.scene + 0xd0, bytes([user, hidden]))
        a.wr(profile + 0xc0, struct.pack('<IBB', 97, 1, disk))
        a.actions.clear()
        a.invoke(0x3b0830, root, arg, len(command))
        value = 1 - user
        assert a.actions == ([['icon', value], ['mute', value | hidden], ['save', value]]
                             if present else []), a.actions
        assert a.rd(a.scene + 0xd0, 2) == bytes([value if present else user, hidden])
        assert a.u32(profile + 0xc0) == 97 + present
        assert a.rd(profile + 0xc5, 1)[0] == (value if present else disk)
        assert not any(a.rq(p) for p in (profile + 16, a.scene - 8, a.loader + 16))
    print('16 Linux button paths including missing control and mismatched preferences')


def check_bus_index():
    a = Audio()
    calls = []

    def index(uc):
        a.master(uc)
        return 0xffffffff

    a.hook(0x4dd070, index)
    a.hook(a.rq(0x9ba9a8), lambda uc: calls.append((uc.reg_read(SI), uc.reg_read(DX))))
    for hidden in (False, True):
        a.volume(hidden, True)
        a.volume(hidden, False)
    assert calls == [(0xffffffff, 1), (0xffffffff, 0)] * 2
    print('4 Linux mute paths with a missing Master index')


def check_windows():
    from windows_machine import WindowsMachine

    vm = WindowsMachine()
    base = vm.pe.image_base
    owner = ('graphwar_audio_control', 'GraphwarAudioControl')
    update = vm.method(owner, 'update_muted', 0xce7d0)
    user_set = vm.method(owner, 'set_muted', 0xd0e10)
    hidden_set = vm.method(owner, 'set_hidden_muted', 0xce940)
    loader = vm.alloc(0x200)
    ctrl = vm.alloc(0xd8)
    vm.wq(ctrl + 0x20, loader)
    vm.wr(ctrl + 0x70, struct.pack('<2Q', 941, 942))
    seed_icons(vm, loader, lambda k, p: vm.invoke(base + 0x66ca0, k, p)[0])
    calls = []

    def icon(button, texture, *_):
        assert vm.rq(loader + 16) == 1 and vm.rq(button) == 941
        key = vm.rq(texture) - 300
        assert key in (0, 1) and vm.rq(texture + 8) == key + 600
        calls.append(['icon', key])

    def index(server, ptr, size, _):
        assert vm.rq(server) == 44 and vm.rd(ptr, size) == b'Master'
        calls.append(['index'])
        return bus_id

    def mute(server, bus, value, _):
        assert not vm.rq(loader + 16) and vm.rq(server + 8) == 55 and bus == bus_id
        calls.append(['mute', value])

    vm.hook(base + 0x160e10, lambda p, *_: (vm.rq(p), vm.rq(p + 8)))
    vm.hook(base + 0xfeb00, icon)
    for check in (0x148a40, 0x147a60, 0x149010, 0x8e47b0):
        vm.hook(base + check, lambda *_: 0)
    vm.hook(base + 0xb0e610, lambda *_: (44, 55))
    vm.hook(base + 0x145540, index)
    vm.hook(base + 0x9bb400, mute)

    for bus_id, user, hidden in product((17, 0xffffffff), (0, 1), (0, 1)):
        calls.clear()
        vm.invoke(update, user, hidden)
        assert calls == [['index'], ['mute', user | hidden]], calls
        for setter, value in product((user_set, hidden_set), (0, 1)):
            calls.clear()
            vm.wr(ctrl + 0xd0, bytes([user, hidden]))
            vm.invoke(setter, ctrl, value)
            target = (value, hidden) if setter == user_set else (user, value)
            assert vm.rd(ctrl + 0xd0, 2) == bytes(target)
            expected = [['icon', value]] if setter == user_set else []
            assert calls == expected + [['index'], ['mute', target[0] | target[1]]], calls
    print('8 Windows update_muted cases and 32 setter paths including a missing Master index')


if __name__ == '__main__':
    check_button()
    check_bus_index()
    check_windows()
