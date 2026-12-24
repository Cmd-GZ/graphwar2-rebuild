#!/usr/bin/env python3
"""Identify Linux clap setters and cleanup paths from five 2.0.60 images."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import struct

# Linux FDE end, SHA-256 over that extent, direct call sites.
BOUNDS = {
    0x3b8b40: (0x3b8cdc, 'c0b9c4c561a0956ac9baf89e199c909188c53baf49ba7d131dfa33ea0616c3ee',
        [0x3a24aa, 0x3a2d03, 0x3aac5f, 0x3b52e4, 0x3b537c]),
    0x3b9320: (0x3b9895, 'bfcc50261ecffacb6a82d904aed42c25b00dd2c39807c567f5f8ccc6a00b05ee',
        [0x3aac2a, 0x3aac52, 0x3bd3a5, 0x3bd4ad, 0x3bd52a, 0x3bd5ac, 0x3bd5fc, 0x3bd60e, 0x3bd620]),
    0x3bac20: (0x3bacb9, '5049ca1df7a6422c54f61fb14a4af8e8c70e671b3e7745566c693102ecfc07b1',
        [0x3aac35, 0x3aac72, 0x3b7422, 0x3bac50]),
    0x3c0a30: (0x3c0af3, '9736374d241603282000581fcbb8d2540aac782db5a1745fa15b8f4b5f0d9fc1',
        [0x3bbc87, 0x3bc0c0, 0x3bc5a2, 0x3bca84, 0x3bce8b]),
    0x3c0b00: (0x3c0bd6, '15ed4062e0b9b9674f9273157e20430b30c05a4f2239b0933088b8af2ecedab3',
        [0x3bbcdb, 0x3bcea3]),
    0x3c0be0: (0x3c0cf3, 'd66f8698e090924c23edc37b4bd34aefd798d48c890759ee7e65000a69fa16e8',
        [0x3bc10e, 0x3bc5e6, 0x3bcaaf]),
    0x3c88c0: (0x3c8e6f, 'c5e8892865aa4cb456c66d2aa2953f1be685137ee10bd46773b557fbf2412aae',
        [0x3b9560, 0x3b9804, 0x3bd316, 0x3bd331, 0x3bd34c, 0x3bd367, 0x3bd382, 0x3c0ae0, 0x3c0bc3, 0x3c0ce0, 0x3c94c0, 0x3c9755]),
    0x3c9280: (0x3c97e6, '72fc0d32741cb9be1274fbc84a6cf7330c7130c3a1146e97a3dcb6cde0b19b47',
        [0x3b95e0, 0x3b97ba, 0x3bb310, 0x3bb370, 0x3bd3bb, 0x3bd3d6, 0x3bd3f1, 0x3bd40c, 0x3bd453, 0x3bd4c2, 0x3bd53a, 0x3bd5be, 0x3c1046, 0x3c10e2, 0x3c9530, 0x3c9707, 0x3ca230, 0x3ca290]),
    0x3cca90: (0x3ccb4b, 'a86a9f99b0021e7cae26fa99bf51e7f6d4013eb1fe3aad91f3f87cbbf116caa7',
        [0x3b92ca, 0x3b9716, 0x3c922a, 0x3c9664]),
}

ARG = 'clap_builder::builder::arg::Arg'
CMD = 'clap_builder::builder::command::Command'
ERR = 'clap_builder::error::Error'
MATCH = 'clap_builder::parser::matches::arg_matches::ArgMatches'
BOXES = '<alloc::vec::Vec<clap_builder::builder::ext::BoxedExtension> as core::ops::drop::Drop>::drop'
PARSER = 'clap_builder::builder::value_parser::'
STR = 'clap_builder::builder::str::Str'
SETTERS = {
    0x3c0a30: f'<{ARG}>::value_names::<{STR}, [{STR}; 1: usize]>',
    0x3c0b00: f'<{ARG}>::value_parser::<{PARSER}ValueParser>',
    0x3c0be0: f'<{ARG}>::value_parser::<{PARSER}RangedI64ValueParser<u16>>',
}
DROPS = {0x3b8b40: ERR, 0x3b9320: CMD, 0x3bac20: MATCH, 0x3c88c0: ARG, 0x3c9280: CMD}
NAMES = {**SETTERS, **{pc: f'core::ptr::drop_in_place<{t}>' for pc, t in DROPS.items()}, 0x3cca90: BOXES}
ARCHIVED = set(NAMES) - {0x3c9280}  # The recursive copy was assigned to sort by L2.
NOTES = {
    0x3b8b40: '预检和 Root 对普通错误各清一次，含 224 B 的 ErrorInner',
    0x3b9320: '清理分支。单独喂入五个解析后的 Command，与 0x3c9280 的释放记录相同',
    0x3bac20: '0x3aac35 清理提取后的 ArgMatches，地址同提取函数的可变借用',
    0x3c0a30: 'augment_args 五处传单元素名称数组，写 Arg+0x158',
    0x3c0b00: '两处地址字段，写 Arg+0x50。Mac 具名 ValueParser',
    0x3c0be0: '三处端口字段，装箱 0..=65535 的解析器。Mac 具名 RangedI64ValueParser<u16>',
    0x3c88c0: 'Command 连续析构五项配置和 help、version，步长 0x228',
    0x3c9280: '0x3c1046 清理传入的 Command。递归步长与参数步长曾命中排序启发式',
    0x3cca90: '两份 Command 均清理扩展项，Mac 双架构具名。只析构元素，调用者回收底层数组',
}
FIELDS = ['broker_address', 'broadcast_port', 'logger_port', 'server_port', 'crash_report_address']
SEQUENCE = [item for key in FIELDS for item in (0x3c0a30, 0x3c0be0 if key.endswith('_port') else 0x3c0b00)]


def subtype(pc):
    return 'third-party' if pc in SETTERS else 'drop-glue'


def entries(ctx):
    calls, refs, _ = ctx.index()
    if (ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in refs.get(0x9bac98, ())
            or 0x3c262f not in calls.get(0x4eb9d0, ()) or ctx.rel.get(0x9ba5a0) != 0x528070):
        raise ValueError('lost call controls or deallocation slot')
    if BOUNDS.keys() != NAMES.keys() or NAMES.keys() != NOTES.keys():
        raise ValueError('incomplete clap attribution')
    slots = set(ctx.rel.values())
    for pc, (end, digest, sites) in BOUNDS.items():
        if (ctx.fde_extent(pc) != (pc, end) or sorted(calls.get(pc, ())) != sites or pc in slots
                or sha256(ctx.read(pc, end - pc)).hexdigest() != digest):
            raise ValueError(f'changed clap specialization at {pc:#x}')
    return {pc: (subtype(pc), name, NOTES[pc] + '。复核 tools/argument_helpers.py')
            for pc, name in NAMES.items()}


def _require(cond, msg=''):
    if not cond:
        raise AssertionError(msg)


def read_str(vm, p):
    n = vm.rq(p + 8)
    _require(0 < n <= 32)
    return vm.rd(vm.rq(p), n).decode()


def check_setters(vm):
    from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX
    pending, seen = [], []

    def enter(uc, pc):
        out, src, value = [uc.reg_read(reg) for reg in (DI, SI, DX)]
        _require(not pending)
        if pc == 0x3c0a30:
            _require(read_str(vm, value) == FIELDS[len(seen) // 2 % len(FIELDS)].upper())
        pending.append((pc, out, vm.rd(src, 0x228), vm.rd(value, {0x3c0a30: 16, 0x3c0b00: 24, 0x3c0be0: 32}[pc])))
        seen.append(pc)

    def leave(uc, ret):
        pc, out, old, arg = pending.pop()
        _require(ret - 5 in BOUNDS[pc][2])
        now = vm.rd(out, len(old))
        off = 0x158 if pc == 0x3c0a30 else 0x50
        _require(old[:off] == now[:off] and old[off + 24:] == now[off + 24:])
        kind, p, last = struct.unpack_from('<3Q', now, off)
        if pc == 0x3c0a30:
            _require((kind, last) == (1, 1) and vm.rd(p, 16) == arg)
        elif pc == 0x3c0b00:
            _require(kind == 1 and now[off:off + 24] == arg)
        else:
            _require((kind, last) == (4, 0x95f990))
            _require(vm.rd(p, 32) == arg == struct.pack('<4Q', 0, 0, 0, 65535))

    for pc in SETTERS:
        vm.trace(pc, enter)
        for site in BOUNDS[pc][2]:
            vm.trace(site + 5, leave)
    return seen, pending


def check_args(args, freed):
    first = args[0][0]
    _require(args == [(first + 0x228 * i, key) for i, key in enumerate([*FIELDS, 'help', 'version'])])
    _require(freed.count((first, 0x228 * 8, 8)) == 1)


def linux(row):
    from root_args_oracle import Arguments, DI, SI, DX
    vm = Arguments(row['argv'])
    events, args, freed, errors = [], [], [], []
    seen, pending = check_setters(vm)
    outputs = []

    def watch(uc, pc):
        a, b, c = [uc.reg_read(reg) for reg in (DI, SI, DX)]
        if pc == 0x3aab20:
            outputs.append(a)
        elif pc == 0x528070:
            freed.append((a, b, c))
        elif pc == 0x3c88c0:
            args.append((a, read_str(vm, a + 0x1e8)))
        else:
            events.append((pc, b if pc in (0x3c0d00, 0x3bd640) else a))
            if pc == 0x3b8b40:
                _require(vm.rq(outputs[-1] + 8) == a)
                _require(vm.rd(a + 0xdd, 1)[0] == row['kind'])
                errors.append(a)

    for pc in (*DROPS, 0x3aab20, 0x3cca90, 0x528070, 0x3bb8b0, 0x3c0d00, 0x3bd640):
        vm.trace(pc, watch)
    _require(dict(case=row['case'], **vm.run()) == row)
    passes = 1 if row['exit'] == 0 else 2
    _require(len(outputs) == passes and seen == SEQUENCE * passes and not pending)
    _require(len(args) == 7 * passes)
    for i in range(passes):
        cmd = events[0][1]
        want = [(0x3bb8b0, cmd), (0x3c0d00, cmd), (0x3c9280, cmd), (0x3cca90, cmd + 0xf8)]
        if row['kind'] is None:
            matches = events[4][1]
            want.extend([(0x3bd640, matches), (0x3bac20, matches)])
        elif row['exit'] != 0:
            want.append((0x3b8b40, errors[i]))
            _require(freed.count((errors[i], 224, 8)) == 1)
        _require(events[:len(want)] == want, (row['case'], events))
        del events[:len(want)]
        check_args(args[i * 7:(i + 1) * 7], freed)
    _require(not events)
    return Counter(parse=passes, matches=passes if row['kind'] is None else 0, errors=len(errors), args=len(args))


def isolated_drop(argv, pc):
    """Transfer one live Command to the selected destructor in a fresh guest."""
    from linux_oracle import LinuxOracle
    from root_args_oracle import DI, SI, DX
    from startup_sites import parse
    vm = LinuxOracle()
    pending, args, freed = [], [], []

    def take(uc):
        pending.append(vm.rd(uc.reg_read(DI), 0x2c8))
        return 0

    vm.hook(0x3c9280, take)
    result = parse(vm, 0x3aab20, ['Graphwar II', *argv])
    vm.hook_funcs.pop(0x3c9280)
    _require(len(pending) == 1)
    vm.trace(0x528070, lambda uc, _: freed.append(tuple(uc.reg_read(r) for r in (DI, SI, DX))))
    vm.trace(0x3c88c0, lambda uc, _: args.append((uc.reg_read(DI), read_str(vm, uc.reg_read(DI) + 0x1e8))))
    obj = vm.alloc(0x2c8)
    vm.wr(obj, pending.pop())
    vm.invoke(pc, obj)
    check_args(args, freed)
    return result, args, freed


def boxes(vm, pc, live=None):
    """Drop only the initialized prefix of a Vec, with distinct size per boxed value."""
    from root_args_oracle import DI, SI, DX
    freed = []
    if live is None:
        vm.trace(0x528070, lambda uc, _: freed.append(tuple(uc.reg_read(r) for r in (DI, SI, DX))))
    for count in (0, 1, 3):
        rows = []
        slots, vec = vm.alloc(4 * 16), vm.alloc(24)
        vm.wr(vec, struct.pack('<3Q', 4, slots, count))
        for i in range(4):
            n = 8 * (i + 1)
            vt, p = vm.alloc(24), vm.alloc(n)
            vm.wr(vt, struct.pack('<3Q', 0, n, 8))
            vm.wr(slots + i * 16, struct.pack('<2Q', p, vt))
            if i < count:
                rows.append((p, n, 8))
                if live is not None:
                    live[p] = n
        freed.clear()
        vm.invoke(pc, vec)
        if live is None:
            _require(freed == rows)
        else:
            _require(not live)


def other_images():
    from crossarch_emu import SO_ANDROID
    from function_collectors import symbols
    from macos_closures import direct_calls
    from macos_machine import MachMachine, mac_imports
    from macos_symbols import images
    from module_container_oracle import AndroidOracle
    from startup_sites import parse, traces
    from windows_machine import WindowsMachine

    def run(vm, entry, setters, **kwargs):
        events = traces(vm, {v: k for k, v in setters.items()})
        _require(parse(vm, entry, ['Graphwar II'], **kwargs)[0] is None)
        _require(events == [key for key in SEQUENCE if key in setters])

    android, windows = symbols(SO_ANDROID), WindowsMachine()
    a = {0x3c0a30: 0x380064, 0x3c0b00: 0x380214, 0x3c0be0: 0x38010c}
    w = {0x3c0a30: 0x18011a000, 0x3c0b00: 0x18011a0d0, 0x3c0be0: 0x18011a1b0}
    for pc in SETTERS:
        method = 'value_names' if pc == 0x3c0a30 else 'value_parser'
        _require(android[a[pc]] == f'{ARG}::{method}')
        prefix = f'_ZN12clap_builder7builder3arg3Arg{len(method)}{method}17h'
        _require(any(name.startswith(prefix) for name in windows.text[w[pc]]))
    run(AndroidOracle(), 0x3a1854, a)
    run(windows, 0x1801cb910, w, allocated=windows.memory_imports())

    for arch, g in images().items():
        prefix = '<graphwarrust::graphwar_root_node::Args as clap_builder::derive::'
        entry = g.one(prefix + 'Parser>::try_parse_from::<alloc::vec::Vec<alloc::string::String>, alloc::string::String>')
        augment = g.one(prefix + 'Args>::augment_args')
        setters = {pc: g.one(name) for pc, name in SETTERS.items() if name in g.names}
        _require(set(SETTERS) - setters.keys() == ({0x3c0a30} if arch == 'arm64' else set()))
        _require([dst for _, dst in direct_calls(g, augment) if dst in setters.values()] == [
            setters[pc] for pc in SEQUENCE if pc in setters])
        vm = MachMachine(g, lse=True)
        live = mac_imports(vm, random_bytes=bytes(16), mutexes={})
        boxes(vm, g.one(BOXES), live)
        run(vm, entry, setters, allocated=live, mac=True)

        def glue(t):
            return g.names[f'core::ptr::drop_glue::<{t}>']

        commands = glue(CMD)
        _require(len(commands) == (3 if arch == 'arm64' else 2))
        for pc in commands:
            edges = Counter(dst for _, dst in direct_calls(g, pc))
            _require(sum(edges[d] for d in commands) == sum(edges[d] for d in glue(ARG)) == 2)
            _require(edges[g.one(BOXES)] == 1)
        edges = Counter(dst for _, dst in direct_calls(g, entry))
        _require(sum(edges[d] for d in glue(MATCH)) == 2)
        if arch == 'x86_64':
            _require(sum(edges[d] for d in glue(ERR)) == 1 and sum(edges[d] for d in commands) == 4)
        print(arch, len(commands), 'Command drops', len(setters), 'setters')


def check():
    from addr_probe import Ctx, SO_DEFAULT
    from linux_oracle import LinuxOracle
    from root_args_oracle import OUT
    print('Linux clap entries', len(entries(Ctx(SO_DEFAULT))))
    counts = Counter()
    for line in OUT.read_text().splitlines():
        counts.update(linux(json.loads(line)))
    print('Linux CLI', dict(counts))
    for argv in ([], ['--help'], ['--version'], ['--nope'], ['--logger-port', '65536']):
        _require(isolated_drop(argv, 0x3b9320) == isolated_drop(argv, 0x3c9280))
    boxes(LinuxOracle(), 0x3cca90)
    other_images()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    check()
