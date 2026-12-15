#!/usr/bin/env python3
"""Probe FunctionPoints vector compaction and the adjacent C2S acknowledgment.

Run the Vec::retain specializations, not a simulation. Linux and Android S2C
tag 37 call them twice with opposite endpoint references (one call per team).
The Mach-O names bind the predicates to their enclosing Rust methods. The
acknowledgment retain shares code with unrelated Vec<u32> predicates. Exercise
the full Linux state/connection guard separately with client_remote_dispatch_oracle.
"""
import math
import struct

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_closures import direct_calls
from macos_history import load, TARGET
from macos_machine import MachMachine
from module_container_oracle import AndroidOracle

OUT = ROOT / 'fixtures/function_sync_truth.jsonl'
REMOTE = '<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::'
GSM = '<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::'


def retain(vm, func, fmt, rows, *args):
    width = struct.calcsize(fmt)
    vec, buf = vm.alloc(24), vm.alloc(width * (len(rows) + 1))
    sentinel = b'\xaa' * width
    vm.wr(buf, b''.join(struct.pack(fmt, *r) for r in rows) + sentinel)
    vm.wr(vec, struct.pack('<QQQ', len(rows) + 1, buf, len(rows)))
    refs = [vm.alloc(len(arg)) for arg in args]
    for ref, data in zip(refs, args):
        vm.wr(ref, data)
    vm.invoke(func, vec, *refs)
    cap, ptr, n = struct.unpack('<QQQ', vm.rd(vec, 24))
    assert (cap, ptr) == (len(rows) + 1, buf) and n <= len(rows)
    assert vm.rd(buf + width * len(rows), width) == sentinel
    return list(struct.iter_unpack(fmt, vm.rd(buf, n * width))) if n else []


def f64(x):
    return struct.pack('<d', x)


def bits(x):
    return struct.unpack('<Q', f64(x))[0]


def clip(vm, func):
    edge = math.nextafter(1., math.inf)
    xs = [math.nan, -math.inf, -edge, -1., -0., 0., 1., edge, math.inf, 1., math.nan]
    points = [(bits(x), bits(-i * .5)) for i, x in enumerate(xs)]
    # A NaN payload in Y must survive even when a previous point was removed.
    points[6] = (points[6][0], 0x7ff8_0000_0000_0112)
    for lo, hi, data in [
        (-1., 1., []), (-1., 1., points), (-0., 0., points), (1., -1., points),
        (1., 1., points), (-math.inf, math.inf, points), (math.nan, 1., points),
        (-1., math.nan, points), (-edge, edge, points), (0., 1., points[4:7]),
    ]:
        saved = retain(vm, func, '<QQ', data, f64(lo), f64(hi))
        yield dict(lo=bits(lo), hi=bits(hi), points=data, saved=saved)


def mac_calls(image, caller, method, typ, count):
    prefix = '<alloc::vec::Vec<' + typ + '>>::retain::<' + method
    target, = {image.one(prefix + '::{closure#' + str(i) + '}>') for i in range(count)}
    name = REMOTE + 'handle_' + caller + '_remote_event'
    calls = [pc for pc, t in direct_calls(image, image.one(name)) if t == target]
    assert len(calls) == count
    return target, ','.join(map(hex, calls))


def checks():
    # Linux 0x3e2d5a / 0x3e44aa and Android 0x3e7234 / 0x3e8754.
    expected = list(clip(LinuxOracle(), 0x3cae50))
    assert list(clip(AndroidOracle(), 0x3bc244)) == expected
    for version, slices in load()[0].items():
        for arch, image in slices.items():
            vm = MachMachine(image)
            target, sites = mac_calls(image, 'server', REMOTE + 'handle_function_points_event',
                                      'vector2d::Vector2D<f64>', 2)
            assert list(clip(vm, target)) == expected
            print(version, arch, 'points', sites, '->', hex(target), end='')
            if version in ('2.0.57', TARGET):
                ack, site = mac_calls(image, 'client', GSM + 'set_function_calculated', 'u32', 1)
                for ids in ([], [10], [20, 20], [10, 20, 10, 30, 10], [0, 10, 0xffffffff]):
                    result = retain(vm, ack, '<I', [(c,) for c in ids], struct.pack('<I', 10))
                    assert result == [(c,) for c in ids if c != 10]
                print(' acknowledgment', site, '->', hex(ack), end='')
            print()
    return expected


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, checks(), write)
