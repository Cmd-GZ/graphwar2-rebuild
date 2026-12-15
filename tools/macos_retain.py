#!/usr/bin/env python3
"""Identify direct process -> retain instantiations with Rust v0 closure parents.

Call sites are in address order. This is a static check; seeing a call on both
branches does not mean that one frame executes both. Never pick one alias out of
a set of different retain specializations at the same address.
"""
import argparse
from collections import defaultdict

from macos_closures import CAPTURE, direct_calls
from macos_history import CPU, FIX, load, require


OUT = FIX / 'macos_retain.tsv'
CTRL = ' as godot_core::gen::classes::control::re_export::IControl'
GODOT = 'godot_core::gen::classes::'
TYPES = {
    'remove_old_players': GODOT + 'control::re_export::Control',
    'remove_sprites_from_hashmap': GODOT + 'sprite_2d::re_export::Sprite2D',
    'remove_labels_from_hashmap': GODOT + 'rich_text_label::re_export::RichTextLabel',
    'add_new_effects': 'Vec<u32>',
    'remove_expired_effects': 'graphwarrust::effect_drawer::EffectData',
    'create_new_function_audios': 'graphwarrust::graphwar_audio_control::FunctionAudioData',
    'process_effect_audio': 'Vec<graphwarrust::graphwar_audio_control::EffectAudioData>',
}


def expect(arch):
    return {
        ('graphwar_setup_control', 'GraphwarSetupControl', CTRL): [
            ('remove_old_players', 0), ('remove_old_players', 1)],
        ('entity_drawer', 'EntityDrawer', CTRL):
            [('remove_sprites_from_hashmap', 0)] * 3 + [('remove_labels_from_hashmap', 0)],
        ('effect_drawer', 'EffectDrawer', CTRL):
            [('add_new_effects', 0)] + ([('remove_expired_effects', 0)] if arch == 'x86_64' else [])
            + [('add_new_effects', 0)],
        ('graphwar_audio_control', 'GraphwarAudioControl', ''): [
            ('create_new_function_audios', 0), ('process_effect_audio', 0)],
    }


def container(method):
    name = TYPES[method]
    if name.startswith('Vec<'):
        return f'<alloc::vec::{name}>'
    if name.startswith(GODOT):
        name = f'godot_core::obj::gd::Gd<{name}>'
    return f'<hashbrown::map::HashMap<u32, {name}, std::hash::random::RandomState>>'


def sites(version, image):
    targets = defaultdict(set)
    for symbol, addresses in image.names.items():
        typ, sep, fn = symbol.partition('>::retain::<')
        if sep and (match := CAPTURE.match(fn)):
            module, owner, method, ordinal = match.groups()
            if method in TYPES:
                # add_new_effects has a wrapper invoked once per element.
                suffix = '>::{closure#0}' if method == 'add_new_effects' else '>'
                require(fn[match.end():] == suffix, f'{method}: unexpected suffix in {symbol}')
            for a in addresses:
                targets[a].add((module, owner, method, int(ordinal), typ + '>'))
    for (module, owner, trait), expected in expect(image.arch).items():
        path = f'<graphwarrust::{module}::{owner}{trait}>::process'
        parent, = image.names[path]
        calls = [(p, t) for p, t in direct_calls(image, parent) if t in targets]
        tag = f'{version}/{image.arch} {owner}'
        require(len(calls) == len(expected), f'{tag}: {len(calls)} retain calls')
        for (pc, addr), (method, ordinal) in zip(calls, expected):
            want = (module, owner, method, ordinal, container(method))
            require(targets[addr] == {want}, f'{tag} {pc:#x}: expected {want}, got {targets[addr]}')
            yield (version, image.arch, module, owner, hex(parent), hex(pc), hex(addr), method, str(ordinal))


def render(versions):
    rows = [r for v, images in versions.items() for arch in CPU for r in sites(v, images[arch])]
    print(f'{len(rows)} direct retain calls from {len(set(r[:4] for r in rows))} process entries')
    head = 'version\tarch\tmodule\towner\tprocess\tsite\ttarget\tmethod\tordinal\n'
    return head + ''.join('\t'.join(r) + '\n' for r in rows)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = p.parse_args()
    text = render(load()[0])
    if args.write:
        OUT.write_text(text, encoding='utf-8')
    else:
        require(OUT.read_text(encoding='utf-8') == text, 'macos_retain.tsv differs')
