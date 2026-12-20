#!/usr/bin/env python3
"""Run both Line2D key collectors, set subtraction and removal against native maps."""
import argparse
from hashlib import sha256
from pathlib import Path

START = 0x3bf010
END = 0x3bf222
DIGEST = 'd5596507ef9fc76261527a122d013a37cd5586119680e062896ca32e92d8ebfa'
OWNER = 'FunctionDrawer::get_all_functions'
OUT = Path(__file__).resolve().parents[1] / 'fixtures/line_collector.jsonl'


def verify_site(ctx):
    calls, rips = ctx.index()[:2]
    if (0x3c262f not in calls.get(0x4eb9d0, ()) or ctx.rel.get(0x9bac98) != 0x3c2530
            or 0x3c30c1 not in rips.get(0x9bac98, ())):
        raise ValueError('call index controls failed')
    if (set(calls.get(START, ())) != {0x4b63a2} or 0x4b6418 not in calls.get(0x498b70, ())
            or ctx.fde_extent(0x4b63a2)[0] != 0x4b5df0 or ctx.fde_extent(START) != (START, END)
            or sha256(ctx.read(START, END - START)).hexdigest() != DIGEST):
        raise ValueError('line collector evidence changed')


def signature(crate):
    module = f'{crate}::function_drawer'
    return ('<alloc::vec::Vec<u32> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<u32, '
            f'core::iter::adapters::map::Map<std::collections::hash::map::Keys<u32, {module}::FunctionData>, '
            f'<{module}::FunctionDrawer>::get_all_functions::{{closure#0}}>>>::from_iter')


def check_types(library):
    from crossarch_emu import SO_ANDROID
    from function_collectors import symbols
    from macos_closures import direct_calls
    from macos_symbols import images

    draw = ('<graphwarrust::graphwar_plane::GraphwarPlane as '
            'godot_core::gen::classes::control::re_export::IControl>::draw')
    mac = images()
    for arch, site, collector in [('x86_64', 0x150bc3, 0xe3bd0), ('arm64', 0x12d290, 0xa2ce0)]:
        image = mac[arch]
        assert image.one(signature('graphwarrust')) == collector
        assert (site, collector) in direct_calls(image, image.one(draw))
    android = symbols(SO_ANDROID)
    assert android[0x4bc54c] == draw
    assert android[0x3b3324] == ('<alloc::vec::Vec<T> as alloc::vec::spec_from_iter_nested::'
                                 'SpecFromIterNested<T,I>>::from_iter')
    if library:
        assert signature('gw2_rebuild') in symbols(library).values(), f'{library}: unexpected curve key or value type'


def check_draws():
    from line_collector_oracle import run, EXTRA, ACTIVE
    for count in (0, 17):
        extra = EXTRA + list(range(110, 110 + count))
        active = ACTIVE + list(range(110, 110 + max(0, count - 2)))
        linux = run(False, extra, active)
        android = run(True, extra, active)
        assert linux == android
        yield dict(extra=extra, active=active, frames=linux)


def main():
    from addr_probe import Ctx, SO_DEFAULT
    from linux_oracle import jsonl
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--library', type=Path, help='also verify the unstripped debug build')
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit('enable Python assertions')
    verify_site(Ctx(SO_DEFAULT))
    check_types(args.library)
    jsonl(OUT, list(check_draws()), args.write)


if __name__ == '__main__':
    main()
