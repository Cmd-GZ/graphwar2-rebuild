#!/usr/bin/env python3
"""Bind the installed Linux replay click to its named parent in all Mac images."""
import argparse

from button_callbacks import REPLAY, mac_tables, refs, render_rows, slots
from macos_closures import direct_calls
from macos_history import FIX, TARGET, load, require
from macos_symbols import images
from module_container_oracle import AndroidOracle
from replay_control_oracle import Screen, named, packed

OUT = FIX / 'replay_callback.tsv'


def installed():
    screen = Screen()
    name = '1782640000'
    screen.storage = {name: packed([named('probe')])}
    screen.update([name])
    screen.process()
    require(list(screen.buttons) == [name], 'missing button')
    # Screen.release asserts these slots on the table received by the button.
    table = 0x95f150
    size, once, body = slots(screen.rd, table)
    require((size, once, body) == (40, 0x4d9140, 0x4c69a0), 'Linux FnOnce/FnMut')
    require(table in refs(False, 0x4c6f40, screen.rd(0x4c6f40, 8779)), 'Linux installation')
    android = AndroidOracle()
    addresses = refs(True, 0x4cb138, android.rd(0x4cb138, 6760))
    peer, = [a for a in addresses if 0x800000 <= a < 0x900000 and not a % 8
             and android.rq(a + 32) == 0x4cac88]
    arm_size, arm_once, arm_body = slots(android.rd, peer)
    require(arm_size == size, 'Android capture size')
    return (REPLAY, 0, 'PlayReplayButton', size, (0x4c6f40, table, once, body),
            (0x4cb138, peer, arm_once, arm_body))


def check_delivery(row, history):
    reader = '<graphwarrust::graphwar_replay_reader::GraphwarReplayReader>::'
    root = 'graphwarrust::graphwar_root_node::GraphwarRootNode'
    direct = [f'<godot_core::obj::raw_gd::RawGd<{root}>>::bind_mut',
              f'<{root}>::process_replay_button_pressed']
    channel = ['<std::sync::mpmc::Sender<alloc::vec::Vec<graphwarrust::graphwar_game_recorder::EventInfo>>>::send']
    variants = load()[0] if history else {TARGET: images()}
    for version, slices in variants.items():
        old = version in ('2.0.53', '2.0.54')
        size = 48 if old else 40
        expected = [reader + 'load_games', reader + 'load_game', *(direct if old else channel)]
        for image in slices.values():
            peer = (*row[:3], size, *row[4:])
            (_, table, once, body), = mac_tables(image, [peer])
            labels = {a: name for name in set(expected + direct + channel) for a in image.names.get(name, ())}
            calls = [labels[t] for _, t in direct_calls(image, body) if t in labels]
            require(calls == expected, f'{version}/{image.arch}: unexpected clicks {calls}')
            require(any(t == body for _, t in direct_calls(image, once)), 'wrong consuming shim')
            print(version, image.arch, f'{table:#x}', size, 'direct' if old else 'channel')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    p.add_argument('--history', action='store_true')
    args = p.parse_args()
    row = installed()
    check_delivery(row, args.history)
    text = render_rows([row], False)
    if args.write:
        OUT.write_text(text, encoding='utf-8')
    else:
        require(OUT.read_text(encoding='utf-8') == text, 'replay_callback.tsv differs')
