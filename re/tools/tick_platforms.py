#!/usr/bin/env python3
"""Execute both tick getters, including each guest's actual Instant subtraction.

Provide deterministic Instant::now and Windows counter frequency. Stop on a
panic at expect_failed, before the guest starts unwinding. Never compare the
undefined seconds register of an Option<Duration>::None.
"""
import argparse
import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle, ROOT, jsonl
from macos_closures import direct_calls
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

TICK = 16_666_666
SECOND = 1_000_000_000
MAX = (1 << 64) - 1
METHODS = ('get_time_to_tick', 'get_fractional_tick')
OUT = ROOT / 'fixtures/tick_getters.jsonl'


def linux_sites():
    import addr_probe
    ctx = addr_probe.Ctx(addr_probe.SO_DEFAULT)
    calls, rips, _ = ctx.index()
    assert ctx.rel[0x9bac98] == 0x3c2530 and 0x3c30c1 in rips[0x9bac98]
    for pc, size, sites in (
        (0x519450, 0xd9, [0x451ba3, 0x4524da, 0x518484]),
        (0x519530, 0xf5, [0x4b2e10, 0x4b631a]),
    ):
        assert (pc, size) in ctx.fde_ranges and calls[pc] == sites
        assert pc not in ctx.rel.values()


def platforms(history):
    vm = LinuxOracle()
    assert [vm.rq(a) for a in (0x9ba8f8, 0x9baf28, 0x9ba700)] == [0x8f3a10, 0x90cdd0, 0x9253d0]
    yield 'Linux', vm, (0x519450, 0x519530), 0x8f3a10, 0x9253d0
    yield 'Android', AndroidOracle(), (0x40b298, 0x40b3bc), 0x80b0e0, 0x836d44
    vm = WindowsMachine()
    owner = ('graphwar_tick_handler', 'GraphwarTickHandler')
    methods = tuple(vm.method(owner, m, a) for m, a in zip(METHODS, (0x134170, 0x134260)))
    base = vm.pe.image_base
    slot, = [a for _, n, a in vm.pe.imports() if n == 'QueryPerformanceFrequency']
    op, disp = struct.unpack('<2si', vm.rd(base + 0x1374178, 6))
    assert op == b'\xff\x25' and 0x1374178 + 6 + disp == slot

    def frequency(ptr, *_):
        vm.wq(ptr, 10_000_000)
        return 1
    vm.hook(base + 0x1374178, frequency)
    yield 'Windows', vm, methods, base + 0x12f2d10, base + 0x135f670
    if history:
        from macos_history import load
        versions, _ = load()
    else:
        versions = {'2.0.60': images()}
    for version, slices in versions.items():
        for image in slices.values():
            methods = tuple(image.one('<graphwarrust::graphwar_tick_handler::GraphwarTickHandler>::' + m)
                            for m in METHODS)
            now, sub, panic, new = [dst for _, dst in direct_calls(image, methods[0])]
            assert panic == new
            assert [dst for _, dst in direct_calls(image, methods[1])] == [sub, now, sub, panic, panic]
            yield f'macOS {image.arch} {version}', MachMachine(image), methods, now, panic


def cases():
    base = 13 * SECOND - 1
    # Vary tick independently of elapsed, including u32 wrap and a long delay.
    for i, (elapsed, tick) in enumerate(((0, 0), (TICK * 59, 59), (TICK * 60, 60),
                                         (SECOND - TICK, 257), (SECOND - 1, 2**32 - 1),
                                         (6_006_131 * TICK, 6_006_131))):
        for offset in (-1, 0, 1, TICK // 2, TICK - 1, TICK, TICK + 1, SECOND + 37):
            yield f'{i}_{offset}', base, base + elapsed + offset, elapsed, tick
    yield 'seconds_borrow', base, base - SECOND, TICK, 17
    yield 'ns_carry', base, base, MAX, 10
    yield 'long', base, base + 2**63, 0, 123
    yield 'max', base, base + 1, MAX * SECOND + SECOND - 1 - TICK, 1
    yield 'overflow', base, base + 1, MAX * SECOND + SECOND - TICK, 2


def run(name, vm, methods, now, panic, *, empty=None):
    mac = isinstance(vm, MachMachine)
    win = isinstance(vm, WindowsMachine)
    a64 = isinstance(vm, AndroidOracle) or (mac and vm.arm)
    if a64:
        ptr, size = lo, hi = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1
        pc, sp, fp = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP, arm.UC_ARM64_REG_D0
    else:
        ptr, size = vm.ARGS[:2] if win else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI)
        lo, hi = x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX
        pc, sp, fp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP, x86.UC_X86_REG_XMM0
    uc = vm.uc
    stack = (vm.alloc(0x4000) + 0x3000) & -16
    handler = vm.alloc(72)
    end = vm.alloc(16)
    if empty is None:
        empty = 0xffffffff if mac else SECOND
    reads, errors = [], []

    def observe(uc, address, *_):
        if address == panic:
            errors.append(vm.rd(uc.reg_read(ptr), uc.reg_read(size)).decode())
            uc.emu_stop()
            return
        reads.append(address)
        uc.reg_write(lo, seconds)
        uc.reg_write(hi, nanos)
        if a64:
            uc.reg_write(pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            top = uc.reg_read(sp)
            uc.reg_write(pc, vm.rq(top))
            uc.reg_write(sp, top + 8)

    hooks = [uc.hook_add(UC_HOOK_CODE, observe, begin=s, end=s) for s in (now, panic)]

    def call(method, frozen):
        errors.clear()
        reads.clear()
        uc.reg_write(ptr, handler)
        if a64:
            uc.reg_write(sp, stack)
            uc.reg_write(arm.UC_ARM64_REG_LR, end)
        else:
            uc.reg_write(sp, stack - 8)
            vm.wr(stack - 8, struct.pack('<Q', end))
        uc.emu_start(method, end, count=1000)
        assert reads == ([] if frozen else [now]), (name, case, reads)
        assert vm.rd(handler, 72) == data
        if errors:
            assert uc.reg_read(pc) == panic and len(errors) == 1
            return errors[0]
        assert uc.reg_read(pc) == end and uc.reg_read(sp) == stack
        if win and method == due:
            return bool(uc.reg_read(lo) & 0xff)
        if method == methods[1]:
            return f'{uc.reg_read(fp) & MAX:016x}'
        ns = uc.reg_read(hi) & 0xffffffff
        assert ns == empty or ns < SECOND, (name, case, ns)
        return None if ns == empty else [uc.reg_read(lo), ns]

    due = vm.method(('graphwar_tick_handler', 'GraphwarTickHandler'), 'should_tick', 0x1340b0) if win else None
    rows = []
    for case, base, at, elapsed, tick in cases():
        seconds, nanos = divmod(at, SECOND)
        duration = divmod(elapsed, SECOND)
        observed = []
        for frozen in (False, True):
            instant = (seconds, nanos) if frozen else (0xdeadbeef, empty)
            data = struct.pack('<QI4xQI4xQI4xQQI4x', *divmod(base, SECOND), *duration, *instant, 0, 0, tick)
            vm.wr(handler, data)
            observed.append([call(method, frozen) for method in methods])
            if win:
                remaining = observed[-1][0]
                assert call(due, frozen) == (remaining if isinstance(remaining, str) else remaining is None)
        assert observed[0] == observed[1], (name, case, observed)
        wait, fractional = observed[0]
        rows.append(dict(case=case, base=base, now=at, elapsed=duration, tick=tick, wait=wait,
                         fractional=fractional))
    for hook in hooks:
        uc.hook_del(hook)
    if win:
        controls(vm, handler, now)
    print(name, len(rows), 'clock inputs × 2 modes × 2 getters', hex(empty), flush=True)
    return rows


def controls(vm, handler, now):
    """Exercise the named Windows pause/resync entry points, with distinct samples."""
    owner = ('graphwar_tick_handler', 'GraphwarTickHandler')
    pause = vm.method(owner, 'toggle_pause', 0x134110)
    sync = vm.method(owner, 'sync_to_now', 0x1340d0)
    times = []
    vm.hook(now, lambda *_: divmod(times.pop(0), SECOND))
    base, elapsed = 4 * SECOND - 1, SECOND + TICK
    tail = struct.pack('<QQI4x', 0, 0, 0xffffffff)
    vm.wr(handler, struct.pack('<QI4xQI4xQI4x', *divmod(base, SECOND), *divmod(elapsed, SECOND),
                               0, SECOND) + tail)

    def apply(method, samples, new_base, new_frozen):
        times.extend(samples)
        vm.invoke(method, handler)
        assert not times
        assert struct.unpack('<QI', vm.rd(handler, 12)) == divmod(new_base, SECOND)
        assert struct.unpack('<QI', vm.rd(handler + 16, 12)) == divmod(elapsed, SECOND)
        seconds, nanos = struct.unpack('<QI', vm.rd(handler + 32, 12))
        if new_frozen is None:
            assert nanos == SECOND
        else:
            assert (seconds, nanos) == divmod(new_frozen, SECOND)
        assert vm.rd(handler + 48, len(tail)) == tail

    apply(pause, [7 * SECOND], base, 7 * SECOND)
    apply(pause, [7 * SECOND + 2], base + 2, None)
    apply(sync, [10 * SECOND], 10 * SECOND - elapsed, None)
    apply(pause, [11 * SECOND], 10 * SECOND - elapsed, 11 * SECOND)
    apply(sync, [13 * SECOND, 13 * SECOND + 37], 13 * SECOND - elapsed, 13 * SECOND + 37)
    apply(pause, [13 * SECOND + 9], 13 * SECOND - elapsed, None)
    print('Windows should_tick + 6 pause/resync operations')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        parser.error('clock checks require Python assertions')
    linux_sites()
    systems = platforms(args.history)
    rows = run(*next(systems))
    for system in systems:
        for expected, actual in zip(rows, run(*system), strict=True):
            assert expected == actual, (system[0], expected, actual)
    jsonl(OUT, rows, args.write)


if __name__ == '__main__':
    main()
