#!/usr/bin/env python3
"""Match all immediate Linux callers of selected retain specializations.

Evidence combines actual Linux runs, closed call-site sets and typed names
on Mac. A Vec::retain predicate called once per element has a different ABI
from the full Vec::retain body. Counts describe the oracle inputs only.
"""
import argparse
from collections import Counter
from pathlib import Path

import addr_probe as ap

OUT = Path(__file__).resolve().parents[1] / 'fixtures/retain_sites.tsv'
# key, caller, qualified parent, container or wrapper
SPECS = {
    0x3cae50: (0x3e2830, 'GraphwarRemoteEventHandler::handle_function_points_event',
               'Vec<Vector2D<f64>>'),
    0x3caef0: (0x4bfe10, 'GraphwarAudioControl::process_effect_audio', 'Vec<EffectAudioData>'),
    0x3cb080: (0x4e2f80, 'EffectDrawer::add_new_effects', 'Vec<u32>'),
    0x444200: (0x4e2f80, 'EffectDrawer::remove_expired_effects', 'HashMap<u32,EffectData>'),
    0x444380: (0x4b4b60, 'EntityDrawer::remove_labels_from_hashmap', 'HashMap<u32,Gd<RichTextLabel>>'),
    0x444570: (0x4b4b60, 'EntityDrawer::remove_sprites_from_hashmap', 'HashMap<u32,Gd<Sprite2D>>'),
    0x4449b0: (0x4bfe10, 'GraphwarAudioControl::create_new_function_audios',
               'HashMap<u32,FunctionAudioData>'),
}
HEADER = 'linux end caller site parent container wrapper linux_visits mac_slices'.split()


def rows(ctx, visits, slices):
    sites = ctx.index()[0]
    for target, (caller, parent, container) in SPECS.items():
        start, end = ctx.fde_extent(target)
        actual = sorted(sites[target])
        if start != target or not actual or len(set(actual)) != len(actual):
            raise ValueError(f'{target:#x}: FDE / direct callers')
        for site in actual:
            if ctx.fde_extent(site)[0] != caller or visits[target, site] < 1:
                raise ValueError(f'{site:#x}: wrong caller or missing trace')
            wrapper = 'predicate' if target == 0x3cb080 else 'retain'
            yield dict(zip(HEADER, map(str, [hex(target), hex(end), hex(caller), hex(site),
                                            parent, container, wrapper, visits[target, site],
                                            slices[parent]]), strict=True))


def validate(ctx, entries):
    seen = {(int(r['linux'], 16), int(r['site'], 16)): int(r['linux_visits']) for r in entries}
    counts = {parent: (4 if target == 0x444200 else 8)
              for target, (_, parent, _) in SPECS.items()}
    if entries != list(rows(ctx, Counter(seen), counts)):
        raise ValueError('retain_sites.tsv: expected all sites, paths, containers and FDEs')


def trace():
    import audio_control_oracle as audio
    import effect_drawer_oracle as fx
    import entity_sprite_oracle as entity
    import remote_dispatch_oracle as remote
    from unicorn.x86_const import UC_X86_REG_RSP
    visits = Counter()

    def observe(emu, *targets):
        def visit(uc, pc):
            site = emu.rq(uc.reg_read(UC_X86_REG_RSP)) - 5
            visits[pc, site] += 1
        for target in targets:
            emu.trace(target, visit)
        return emu

    remote.build_cases(observe(remote.RemoteDispatchOracle(), 0x3cae50))
    list(fx.rows(bytearray(), lambda: observe(fx.Drawer(), 0x3cb080, 0x444200)))
    list(audio.rows(lambda: observe(audio.Audio(), 0x4449b0, 0x3caef0)))
    drawer = observe(entity.Sprites(), 0x444380, 0x444570)
    for args in entity.frames():
        drawer.step(*args)
    return visits


def mac_counts():
    import macos_history
    import macos_retain
    from function_sync_oracle import mac_calls, REMOTE
    counts = Counter()
    for version, pair in macos_history.load()[0].items():
        for image in pair.values():
            mac_calls(image, 'server', REMOTE + 'handle_function_points_event',
                      'vector2d::Vector2D<f64>', 2)
            counts['GraphwarRemoteEventHandler::handle_function_points_event'] += 1
            counts.update({r[3] + '::' + r[7] for r in macos_retain.sites(version, image)})
    return counts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = p.parse_args()
    ctx = ap.Ctx(ap.SO_DEFAULT)
    visits = trace()
    entries = list(rows(ctx, visits, mac_counts()))
    validate(ctx, entries)
    assert len(entries) == len(visits)
    text = '\t'.join(HEADER) + '\n' + ''.join('\t'.join(r.values()) + '\n' for r in entries)
    if args.write:
        OUT.write_text(text, encoding='utf-8')
    elif OUT.read_text(encoding='utf-8') != text:
        raise ValueError('retain_sites.tsv differs')
    print(len(SPECS), 'functions,', len(entries), 'call sites,', visits.total(), 'visits')


if __name__ == '__main__':
    main()
