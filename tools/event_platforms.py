#!/usr/bin/env python3
"""Run the 74-event layout probe and the live dispatch tests' enum cases on supplied binaries.

Use the same clock as event_layout_oracle. On PE/Mach-O, capture the original
stdout arguments and replay the platform formatter after returning to the host.
No Rust sources, sockets, installations, or actual player logs are used.
"""
import argparse
import json

from enum_codec_sites import OUT as CODECS
from event_layout_oracle import AndroidLayout, ENUM, Layout, LinuxLayout, OUT, SI, encode, samples
from macos_symbols import images
from remote_platforms import EVENT, Platform


class DesktopLayout(Layout):
    def __init__(self, name, stamp, image=None):
        self.platform = p = Platform(name, stamp, image)
        vm = p.vm
        if image is not None:
            self.invalid_head = self.absent_string = (1 << 64) - 1
        self.alloc, self.wr, self.rd, self.rq = vm.alloc, vm.wr, vm.rd, vm.rq
        self.serialize = (vm.method(EVENT, 'serialize', 0x1a7c10) if p.windows else
                          image.one('<graphwarrust::graphwar_event::GraphwarEvent>::serialize'))
        super().__init__()

    def decode(self, event, n):
        p = self.platform
        p.clocks = 0
        p.aggregate(p.decode, event, self.buf, n)
        assert p.clocks == len(p.outputs) <= 1
        if p.outputs:
            p.aggregate(p.format, self.result, *p.outputs.pop())
            size = self.rq(self.result + 16)
            assert 0 < size <= self.rq(self.result) < 4096
            self.log_bytes.extend(self.rd(self.rq(self.result + 8), size))

    def encode(self, event):
        self.platform.aggregate(self.serialize, self.result, event)


def check(driver, name, rows):
    cases = list(samples())
    assert len(cases) == len(rows) == 74
    for (tag, variant, data), expected in zip(cases, rows):
        actual = driver.inspect(tag, variant, data)
        assert encode(actual) == encode(expected), (
            name, variant, [k for k in actual if encode(actual[k]) != encode(expected[k])])

    for data in (b'', b'{"NoSuchEvent":{}}', bytes([255, 254, 128])):
        assert driver.run(None, data) == (None, None)
    assert driver.stats == {'ok': 616, 'error': 841}

    # In addition to "other" in the shared corpus, test each tempting alias
    # from remote_dispatch_truth with every valid spelling as a control.
    fields = {
        'AxisModeInfo': ('axis_mode', 'Every5Units'),
        'FunctionModeInfo': ('function_mode', 'ODE'),
        'TurnModeInfo': ('turn_mode', 'Simultaneous'),
        'TimeModeInfo': ('time_mode', 'Infinite'),
        'TeamInfo': ('team', 'Team3'),
        'EntityEffectInfo': ('effect_type', 'SmokeEffect'),
        'GameStateInfo': ('game_state', 'Playing'),
    }
    assert {field for field, _ in fields.values()} == ENUM.keys()
    tags = {variant: tag for tag, variant, _ in cases}
    for variant, (field, invalid) in fields.items():
        body = {'entity_id': 42} if variant in ('TeamInfo', 'EntityEffectInfo') else {}
        for value in [*ENUM[field].split(), invalid]:
            body[field] = value
            _, encoded = driver.run(tags[variant], encode({variant: dict(sorted(body.items()))}))
            assert encoded == (None if value == invalid else encode({variant: body})), (name, variant, value)
    assert driver.stats == {'ok': 644, 'error': 848}
    # Run the new forms through each public decoder too, including Android and PE.
    # Success of a raw Visitor alone does not prove an enclosing frame accepts it.
    by_variants = {tuple(ENUM[field].split()): (variant, field)
                   for variant, (field, _) in fields.items()}
    counts = {'enum': 0, 'payload': 0}
    for line in CODECS.read_text().splitlines():
        item = json.loads(line)
        if item['kind'] == 'payload':
            tag = item['tag']
            assert item['name'] == cases[tag][1]
            for text, expected in item['checks']:
                assert expected is None or expected is True
                _, got = driver.run(tag, text)
                assert got == (rows[tag]['event'] if expected else None), (name, text)
                counts['payload'] += 1
        elif item['kind'] == 'enum' and item['name'] != 'GraphwarEvent':
            variant, field = by_variants[tuple(item['variants'])]
            body = {'entity_id': 42} if variant in ('TeamInfo', 'EntityEffectInfo') else {}
            for text, ordinal in item['checks']:
                body[field] = None
                frame = encode({variant: body}).replace('null', text)
                _, got = driver.run(tags[variant], frame)
                body[field] = None if ordinal is None else item['variants'][ordinal]
                assert got == (None if ordinal is None else encode({variant: body})), (name, frame)
                counts['enum'] += 1
    assert counts == {'enum': 182, 'payload': 508}
    assert driver.stats == {'ok': 876, 'error': 1306}
    print(name, '74 events, 124 leaf offsets, 1380 variations, 3 bad frames, '
          '28 enum controls + 7 rejections, 182 embedded enum forms, 508 event forms')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true')
    ap.add_argument('--check', action='store_true', help='Read-only, the default.')
    args = ap.parse_args()
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    assert sum(len(row['offsets']) for row in rows) == 124
    assert sum(len(row['checks']) for row in rows) == 1380
    linux = LinuxLayout()
    times = set()
    linux.trace(0x906630, lambda uc, pc: times.add(linux.rd(linux.rq(uc.reg_read(SI)), 12)))
    check(linux, 'Linux', rows)
    stamp, = times
    check(AndroidLayout(), 'Android', rows)
    check(DesktopLayout('Windows', stamp), 'Windows', rows)
    if args.history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            name = f'macOS {version} {image.arch}'
            check(DesktopLayout(name, stamp, image), name, rows)


if __name__ == '__main__':
    main()
