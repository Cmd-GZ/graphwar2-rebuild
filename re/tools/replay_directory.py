#!/usr/bin/env python3
"""Check replay directory refreshes, GString ownership, and the missing-directory case."""
import argparse
import json
from pathlib import Path
import struct
import subprocess

from godot_pair import isolated_home, pair
from remote_output_scene import COMMON
from replay_control_oracle import named, packed
from replay_reader_oracle import Directory, DI, SI, DX


def signature(crate):
    return ('<alloc::vec::Vec<alloc::string::String> as alloc::vec::spec_from_iter_nested::'
            'SpecFromIterNested<alloc::string::String, core::iter::adapters::map::Map<'
            'alloc::vec::into_iter::IntoIter<godot_core::builtin::strings::gstring::GString>, '
            f'<{crate}::graphwar_replay_reader::GraphwarReplayReader>::load_games'
            '::{closure#0}>>>::from_iter')


def check_types(library):
    from crossarch_emu import A64, SO_ANDROID
    from function_collectors import symbols
    from macos_closures import direct_calls
    from macos_symbols import images
    from windows_machine import WindowsMachine

    android = symbols(SO_ANDROID)
    vm = A64()
    assert android[0x3da190] == 'graphwarrust::graphwar_replay_reader::GraphwarReplayReader::load_games'
    for site, to, name in ((0x3da1c0, 0x438550, 'DirAccess::get_files_at'),
                           (0x3da294, 0x3b3f30, 'SpecFromIterNested<T,I>>::from_iter')):
        assert android[to].endswith(name)
        assert int.from_bytes(vm.rd(site, 4), 'little') == 0x94000000 | (((to - site) // 4) & 0x3ffffff)
    win = WindowsMachine()
    win.method(('graphwar_replay_reader', 'GraphwarReplayReader'), 'load_games', 0x18f460)
    for site, to, fragment in ((0x18f48b, 0xfbfe0, 'DirAccess12get_files_at'),
                               (0x18f5a2, 0x118e80, 'spec_from_iter_nested..SpecFromIterNested')):
        opcode, rel = struct.unpack('<Bi', win.rd(win.pe.image_base + site, 5))
        assert opcode == 0xe8 and site + 5 + rel == to
        assert any(fragment in name for name in win.text[win.pe.image_base + to])
    for arch, image in images().items():
        method = image.one('<graphwarrust::graphwar_replay_reader::GraphwarReplayReader>::load_games')
        pc = image.one(signature('graphwarrust'))
        site, to = (0x91f4c, 0xe84e0) if arch == 'x86_64' else (0xbabfc, 0xa6f00)
        assert pc == to and (site, to) in direct_calls(image, method)
    if library and signature('gw2_rebuild') not in symbols(library).values():
        raise ValueError(f'{library}: missing replay GString collector')


def native():
    vm = Directory()
    log = []

    def see(uc, pc):
        d, s, x = [uc.reg_read(reg) for reg in (DI, SI, DX)]
        if pc == 0x3d7813:
            log.append(('clone', vm.rq(vm.rq(s))))
        elif pc == 0x3bf8a0:
            data, start, cap, stop = struct.unpack('<4Q', vm.rd(s, 32))
            assert data == start and stop == start + 8 * cap and cap == len(vm.names)
            log.append(('take', cap))
        elif pc == 0x3bf9da:
            log.append(('display', vm.rq(d)))
        elif pc == 0x3bfa0d:
            log.append(('drop', vm.rq(d)))
        elif pc == 0x3bfa57:
            log.append(('temp', s, x))
        elif pc == 0x3d78aa:
            log.append(('old', vm.rd(d, s), x))
        elif pc == 0x3d78c8:
            log.append(('vec', s, x))
        elif pc == 0x3d78e5:
            log.append(('packed', vm.rq(vm.reader + 16)))

    for pc in (0x3d7813, 0x3bf8a0, 0x3bf9da, 0x3bfa0d, 0x3bfa57, 0x3d78aa, 0x3d78c8, 0x3d78e5):
        vm.trace(pc, see)
    previous = []
    for row in vm.probe():
        names = row['names']
        assert row['result'] == names
        order = range(1, len(names) + 1)
        expected = [('clone', i) for i in order] + [('take', len(names))]
        for i in order:
            expected.extend([('display', i), ('drop', i)])
        if names:
            expected.append(('temp', 8 * len(names), 8))
        if previous:
            expected.extend(('old', s.encode(), 1) for s in previous if s)
            expected.append(('vec', 24 * len(previous), 8))
        expected.append(('packed', len(names)))
        assert log == expected, log
        previous = names
        log.clear()
    print('Directory clone, conversion, drop and replacement order matched')


SCENE = COMMON + r'''
func run():
    root.size = Vector2i(1600, 900)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    var box = main.find_child("ReplaysContainer", true, false)
    var dir = "user://replays/"
    var inputs = OS.get_environment("GW2_NAMES")
    for i in 8: await process_frame
    for visit in 4:
        if visit == 1:
            if DirAccess.make_dir_recursive_absolute(dir) != OK:
                quit(3)
                return
        elif visit == 2:
            for filename in DirAccess.get_files_at(inputs):
                if DirAccess.copy_absolute(inputs.path_join(filename), dir + filename) != OK:
                    quit(4)
                    return
        elif visit == 3:
            if DirAccess.remove_absolute(dir + "中文") != OK:
                quit(5)
                return
        print("LIST begin ", visit)
        press("replay")
        for i in 15: await process_frame
        var names = []
        for row in box.get_children():
            names.append(row.find_child("GameName", true, false).text)
        print("LIST result ", JSON.stringify([DirAccess.dir_exists_absolute(dir), box.is_visible_in_tree(), names]))
        press("exit_replay_lobby")
        for i in 6: await process_frame
    quit()
'''


def scene(client):
    with pair(client) as (work, original, player):
        script = work / 'list.gd'
        script.write_text(SCENE)
        inputs = work / 'names'
        inputs.mkdir()
        for name in ['01', '2', '10', '中文', '🐾', 'a test']:
            # Two files can have the same title. The last update wins.
            title = 'same' if name in ('01', 'a test') else name
            (inputs / name).write_bytes(packed([named('old'), named(title)]))
        (inputs / 'cleared').write_bytes(packed([named('old'), named('')]))
        (inputs / 'empty').write_bytes(packed([]))
        for i, program in enumerate((original, player)):
            env = isolated_home(work / str(i))
            env['GW2_NAMES'] = str(inputs)
            result = subprocess.run([*program, '--headless', '--script', script, '--fixed-fps', '60'],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=work,
                                    env=env, timeout=45, text=True)
            log = result.stdout
            if result.returncode or 'panicked at' in log or 'SCRIPT ERROR' in log:
                raise RuntimeError(log[-1500:])
            errors = [s for s in log.splitlines() if 'ERROR:' in s]
            rows = [json.loads(s.removeprefix('LIST result ')) for s in log.splitlines() if s.startswith('LIST result ')]
            missing = 'ERROR: Couldn\'t open directory at path "user://replays/".'
            assert errors == [missing] and 'at: get_files_at ' in log, (i, errors)
            assert log.index('LIST begin 0') < log.index(missing) < log.index('LIST result ')
            assert rows[0:2] == [[False, True, []], [True, True, []]]
            assert rows[2] == [True, True, ['🐾', '中文', 'same', '2', '10', 'same']]
            assert rows[3] == [True, True, ['🐾', 'same', '2', '10', 'same']]
            assert len(rows) == 4
            print('rebuild' if i else 'original', 'one missing-directory diagnostic,', rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, help='Also run live isolated Godot sessions')
    parser.add_argument('--library', type=Path, help='Also check an unstripped build')
    args = parser.parse_args()
    if not __debug__:
        parser.error('verification requires Python assertions')
    check_types(args.library)
    native()
    if args.client:
        scene(args.client.resolve())


if __name__ == '__main__':
    main()
