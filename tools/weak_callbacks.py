#!/usr/bin/env python3
"""Exercise the installed callback and consuming shim for weak event captures.

A dead target with three outstanding weak references lets us check both calls,
the callback argument and the extra decrement on the owning slot without
substituting the original weak dispatch. The separate Linux audio fixture
drives live registrations through the real event bus.
"""
import argparse
import struct
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RCX
from unicorn.arm64_const import UC_ARM64_REG_X0

from addr_probe import Ctx, SO_DEFAULT
from audio_control_oracle import Audio
from button_callbacks import mac_tables, method_name, refs, render_rows, slots
from macos_history import TARGET, load, require, tsv
from macos_machine import MachMachine
from macos_symbols import images, ROOT
from module_container_oracle import AndroidOracle

OUT = ROOT / 'fixtures/weak_callbacks.tsv'
AUDIO = ('graphwar_audio_control', 'GraphwarAudioControl', 'subscribe_to_events')
METHODS = ('effect_info_event', 'soldier_info_event', 'entity_removed_event', 'game_state_event')


def observe_weak(vm, weak_entries, once, body, *, arm=False, text=False):
    """Exercise a weak capture with no strong owners. Do not replace the dispatcher.

    Return (dispatcher, method, forwarded_event) or None if no entry was
    observed. A sentinel occupies the argument register after the event
    so unrelated leftovers need not be interpreted as a forwarded value.
    """
    env, ptr, event = vm.alloc(8), vm.alloc(24), vm.alloc(72)
    vm.wr(env, struct.pack('<Q', ptr))
    vm.wr(event, b'example'.ljust(72, b'\0') if text else bytes(72))
    args = [UC_ARM64_REG_X0 + i for i in range(3)] if arm else [
        UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX]
    seen = []

    def observe(u, pc, _length, _):
        owner, method, arg = (u.reg_read(r) for r in args)
        require(owner == ptr and vm.rq(ptr + 8) == 4, f'{pc:#x} missing weak clone')
        if text:
            length = u.reg_read(UC_ARM64_REG_X0 + 3 if arm else UC_X86_REG_RCX)
            require(arg == event and length == 7, f'{pc:#x} string argument')
        seen.append((pc, method, arg == event))

    # A live call between probes may have translated this dispatcher with
    # no hook installed. Invalidate that block before observing it again.
    sites = tuple(weak_entries)
    for entry in sites:
        vm.uc.ctl_remove_cache(entry, entry + 1)
    hooks = [vm.uc.hook_add(UC_HOOK_CODE, observe, begin=p, end=p) for p in sites]
    try:
        outcomes = []
        for pc, count in [(body, 3), (once, 2)]:
            seen.clear()
            vm.wr(ptr, struct.pack('<3Q', 0, 3, 0))
            vm.invoke(pc, env, event, 7 if text else 0x12345)
            require(len(seen) <= 1, f'{pc:#x} unexpected dispatches {seen}')
            require(vm.rd(ptr, 24) == struct.pack('<3Q', 0, count, 0), f'{pc:#x} weak count')
            outcomes.append(seen[0] if seen else None)
        require(outcomes[0] == outcomes[1], f'{body:#x} call/once disagree: {outcomes}')
        return outcomes[0]
    finally:
        for hook in hooks:
            vm.uc.hook_del(hook)


def execute(vm, weak, once, body, callback, *, arm=False):
    observed = observe_weak(vm, [weak], once, body, arm=arm)
    require(observed == (weak, callback, True), f'{body:#x} unexpected WeakCaller args {observed}')


def elf_tables():
    ctx, linux, arm = Ctx(SO_DEFAULT), Audio(), AndroidOracle()
    symbols = [r for r in tsv('denom_outside.tsv') if r['owner'] == AUDIO[1]]
    methods = {r['method']: int(r['android_addr'], 16) for r in symbols if r['form'] == 'business'}
    children = {int(r['android_addr'], 16) for r in symbols if r['form'] == 'closure'}
    pc = 0x4bf550
    start, end = ctx.fde_extent(pc)
    local = refs(False, start, linux.rd(start, end - start))
    peer = methods['new']
    size, = [int(r['st_size']) for r in symbols if r['method'] == 'new' and r['form'] == 'business']
    vts = [p for p in refs(True, peer, arm.rd(peer, size))
           if p % 8 == 0 and 0 < p < len(arm.data) - 40 and arm.rq(p + 32) in children]
    for n, (item, vt, expected) in enumerate(zip(
            linux.callbacks, vts, (0x4bf090, 0x4bf340, 0x4bf480, 0x4bef20), strict=True)):
        label, table, mutable = item
        table = int(table, 16)
        length, once, body = slots(linux.rd, table)
        require(table in local and length == 8 and body == int(mutable, 16), 'Linux table')
        require(all(ctx.fde_extent(v)[0] == v for v in (once, body)), 'Linux FDE')
        size, consume, call = slots(arm.rd, vt)
        require(size == length and call in children, 'Android capture')
        execute(linux, 0x3d1df0, once, body, expected)
        execute(arm, 0x3d5ba0, consume, call, methods[METHODS[n]], arm=True)
        yield AUDIO, n, label, size, (pc, table, once, body), (peer, vt, consume, call)


def check(rows, history):
    weak, = [r for r in tsv('weak_specializations.tsv') if r['type'] == AUDIO[1]]
    for version, pair in (load()[0] if history else {TARGET: images()}).items():
        for arch, image in pair.items():
            vm = MachMachine(image)
            local = mac_tables(image, rows, events=True)
            for (_, _, once, body), name in zip(local, METHODS, strict=True):
                method = image.one(method_name((*AUDIO[:2], name)))
                execute(vm, int(weak[f'{version}_{arch}'], 16), once, body, method, arm=vm.arm)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--history', action='store_true')
    args = parser.parse_args()
    records = list(elf_tables())
    check(records, args.history)
    text = render_rows(records, args.history, events=True)
    if args.write:
        OUT.write_text(text, encoding='utf-8')
    else:
        require(OUT.read_text(encoding='utf-8') == text, 'weak_callbacks.tsv differs')
