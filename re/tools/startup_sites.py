#!/usr/bin/env python3
"""Attribute CLI derive code, synchronous GET and trim without connecting to a server."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import struct

from addr_probe import Ctx, SO_DEFAULT
import argument_helpers

# Linux FDE ends (exclusive) and direct call sites in that image.
BOUNDS = {
    0x3aab20: (0x3aac92, [0x3a23b3, 0x3b52b6]),
    0x3b5390: (0x3b56b8, [0x3a239e, 0x3b52a9]),
    0x3bb8b0: (0x3bd633, []),
    0x3bfb50: (0x3bfdc1, [0x3b550e]),
    0x3c0030: (0x3c03a1, [0x3b53bf]),
    0x3c1100: (0x3c12c0, [0x3aab43, 0x3aabfa]),
    0x4581d0: (0x4585d8, [0x437cff]),
    0x461680: (0x461763, [0x4581f5, 0x4c6545]),
    0x4af960: (0x4afc06, [0x4616fe]),
    0x502700: (0x502997, [0x4169d9, 0x4169f6, 0x4583e5, 0x4c60bc, 0x4c6759]),
}
SLOTS = {
    0x9bac98: (0x3c2530, 0x3c30c1),  # positive control
    0x9baae8: (0x9056a0, 0x3b53b1),
    0x9ba8f0: (0x91e260, 0x3b55f1),
    0x9ba9f8: (0x3bb8b0, 0x3aab55, 0x3aac0c),
    0x9baa00: (0x3bd640, 0x3aabda),
    0x9bbe20: (0x599ab0, 0x46169f),
    0x9bbe28: (0x5995a0, 0x4616ad),
    0x9bbe30: (0x5590e0, 0x46170e),
    0x9bbfe8: (0x568980, 0x4af982),
    0x9bbff0: (0x6b7dd0, 0x4af9cd),
    0x9bbff8: (0x558e90, 0x4afbbb),
    0x9bbd50: (0x52f450, 0x4582ea, 0x4c664c),
}
ARGUMENT_DIGESTS = {
    0x3b5390: '779b75d53e92ef463cc41f3922b02b1901ebee7753bf766ffb945113341fa21b',
    0x3c0030: '9f8861cfd9867a7c740844216c32de12eee32f507a47ab68639c66748bd9c7f0',
    0x3bfb50: '62c87db009021af826c39f5c63ac1b219ead53d6b4dd21f44a84e900fd290f27',
}


def entries(ctx):
    calls, refs, _ = ctx.index()
    for slot, (target, *sites) in SLOTS.items():
        if ctx.rel.get(slot) != target or not set(sites) <= set(refs.get(slot, ())):
            raise ValueError(f'bad startup slot {slot:#x}')
    for pc, (end, sites) in BOUNDS.items():
        if ctx.fde_extent(pc) != (pc, end) or sorted(calls.get(pc, ())) != sites:
            raise ValueError(f'bad startup boundary {pc:#x}')
        if pc in ARGUMENT_DIGESTS and sha256(ctx.read(pc, end - pc)).hexdigest() != ARGUMENT_DIGESTS[pc]:
            raise ValueError(f'changed argument collection at {pc:#x}')
    if (ctx.read(0x1bdee0, 11) != b'Graphwar II' or 0x3aab32 not in refs.get(0x1bdee0, ())
            or 0x3aab8c not in calls.get(0x3c0d00, ())):
        raise ValueError('lost command name or match parser')
    return {
        **argument_helpers.entries(ctx),
        0x3aab20: ('third-party', 'clap_builder::derive::Parser::try_parse_from',
                   '帮助预检、Root 初始化分别调用。Windows COFF、Android、Mach-O 同路径'),
        0x3bb8b0: ('macro-derive', '<Args as clap_builder::derive::Args>::augment_args',
                   'GOT 0x9ba9f8，五个字段。四平台具名入口和触发次数'),
        0x3c0030: ('spec-from-iter', 'Vec<String>::from_iter(std::env::Args)',
                   'GraphwarRootNode::user_args 在 0x3b53bf 收集全部参数。五端执行见 tools/root_arg_collectors.py'),
        0x3bfb50: ('spec-from-iter', 'Vec<String>::from_iter(Chain<Once<String>, IntoIter<String>>)',
                   'GraphwarRootNode::user_args 在 0x3b550e 串接程序名和参数副本。五端执行见 tools/root_arg_collectors.py'),
        0x3c1100: ('third-party', 'clap_builder::builder::command::Command::new',
                   '0x3aab43、0x3aabfa 构造 Graphwar II，Android 0x3a1884、0x3a192c'),
        0x461680: ('third-party', 'reqwest::blocking::get',
                   '目录和崩溃报告取址共用，构建、GET、send 顺序同 Android 0x460c1c'),
        0x4af960: ('third-party', 'reqwest::blocking::client::Client::get',
                   '0x4616fe，URL、HeaderMap、RequestBuilder 三槽同 Android 0x40668c'),
        0x502700: ('spec-trim', 'core::str::trim_matches',
                   '五处直接调用。比对 Android 0x3eb428 和 Windows 具名入口的 Unicode 空白裁切'),
    }


def traces(vm, points):
    from unicorn import UC_HOOK_CODE
    events = []
    for pc, name in points.items():
        vm.uc.hook_add(UC_HOOK_CODE, lambda uc, a, n, tag: events.append(tag),
                       name, begin=pc, end=pc)
    return events


def parse(vm, addr, argv, *, allocated=None, mac=False):
    from root_args_oracle import raw_args

    def owned(n, align):
        p = vm.alloc(n)
        if allocated is not None:
            allocated[p] = n if mac else (n, align)
        return p

    vec, out = vm.alloc(24), vm.alloc(56)
    data = owned(24 * len(argv), 8)
    vm.wr(vec, struct.pack('<3Q', len(argv), data, len(argv)))
    for i, arg in enumerate(argv):
        raw = arg.encode()
        n = len(raw)
        p = owned(n, 1) if n else 1
        if n:
            vm.wr(p, raw)
        vm.wr(data + i * 24, struct.pack('<3Q', n, p, n))
    vm.invoke(addr, out, vec)
    return raw_args(vm, out, mac=mac)


def cli():
    from root_args_oracle import Arguments, OUT

    cases = [json.loads(line) for line in OUT.read_text().splitlines()]
    counts = Counter()
    for row in cases:
        vm = Arguments(row['argv'])
        events = traces(vm, {0x3aab20: 'parse', 0x3c1100: 'new', 0x3bb8b0: 'augment',
                             0x3c0d00: 'matches', 0x3bd640: 'extract'})
        assert dict(case=row['case'], **vm.run()) == row
        once = ['parse', 'new', 'augment', 'matches']
        if row['kind'] is None:
            once.append('extract')
        assert events == once * (1 if row['exit'] == 0 else 2), row['case']
        counts.update(events)
    print('Linux both passes', dict(counts))
    check_other_parsers(cases)


def check_other_parsers(cases):
    """Compare argument vectors captured on Linux against the four other original slices."""
    from macos_machine import MachMachine, mac_imports
    from macos_symbols import images
    from module_container_oracle import AndroidOracle
    from windows_machine import WindowsMachine

    def check(vm, label, addresses, **kwargs):
        addr, augment, extract = addresses
        events = traces(vm, {addr: 'parse', augment: 'augment', extract: 'extract'})
        for row in cases:
            events.clear()
            parsed = parse(vm, addr, row['user_args'], **kwargs)
            assert parsed == (row['kind'], row['raw_args']), (label, row['case'], parsed)
            assert events == ['parse', 'augment'] + ['extract'] * (row['kind'] is None)
        print(label, hex(addr), len(cases), 'argument vectors')

    check(AndroidOracle(), 'Android', (0x3a1854, 0x3b0bd8, 0x3b2250))
    win = WindowsMachine()
    addresses = (0x1801cb910, 0x1801de0a0, 0x1801e2350)
    for pc, name in zip(addresses, ('14try_parse_from', '12augment_args', '20from_arg_matches_mut')):
        assert any('clap_builder' in s and name + '17h' in s for s in win.text[pc])
    check(win, 'Windows', addresses, allocated=win.memory_imports())
    for arch, g in images().items():
        prefix = '<graphwarrust::graphwar_root_node::Args as clap_builder::derive::'
        addresses = [g.one(prefix + suffix) for suffix in (
            'Parser>::try_parse_from::<alloc::vec::Vec<alloc::string::String>, alloc::string::String>',
            'Args>::augment_args', 'FromArgMatches>::from_arg_matches_mut')]
        vm = MachMachine(g, lse=True)
        live = mac_imports(vm, random_bytes=bytes(16), mutexes={})
        check(vm, 'macOS ' + arch, addresses, allocated=live, mac=True)


def trim():
    from linux_oracle import LinuxOracle
    from module_container_oracle import AndroidOracle
    from windows_machine import WindowsMachine
    from unicorn.arm64_const import UC_ARM64_REG_X1
    from unicorn.x86_const import UC_X86_REG_RDX

    linux, android, win = LinuxOracle(), AndroidOracle(), WindowsMachine()
    windows_entry = 0x1801a2d50
    assert any('12trim_matches17' in n for n in win.text[windows_entry])
    pc = 0x180185361
    assert win.rd(pc, 1) == b'\xe8'
    assert pc + 5 + struct.unpack('<i', win.rd(pc + 1, 4))[0] == windows_entry

    def cut(vm, addr, register, raw):
        p = vm.alloc(len(raw) + 1)
        vm.wr(p, raw + b'\0')
        value = vm.invoke(addr, p, len(raw))
        if isinstance(value, tuple):
            start, size = value
        else:
            start, size = value, vm.uc.reg_read(register)
        assert p <= start <= start + size <= p + len(raw)
        return start - p, vm.rd(start, size) if size else b''

    # Python str.isspace() also accepts U+001C..U+001F. Rust follows White_Space.
    space = '\t\n\v\f\r \x85\xa0\u1680' + ''.join(map(chr, range(0x2000, 0x200b))) + (
        '\u2028\u2029\u202f\u205f\u3000')
    assert len(space) == 25
    edges = list(space + '\x1c\x1d\x1e\x1f\u180e\u200b\u2060\ufeff\0🪐')
    cases = ['', space, *edges] + [c + ' [::1]:80 ' + c for c in edges]
    for text in cases:
        raw = text.encode()
        left = cut(linux, 0x502700, UC_X86_REG_RDX, raw)
        right = cut(android, 0x3eb428, UC_ARM64_REG_X1, raw)
        windows = cut(win, windows_entry, None, raw)
        assert left == right == windows and left[1] == text.strip(space).encode(), (
            text, left, right, windows)
    print('Linux/Android/Windows trim:', len(cases), 'byte ranges')


def http():
    """Run real request construction with synthetic client creation and send result."""
    from plane_state_oracle import GodotCalls
    from linux_oracle import LinuxOracle
    from module_container_oracle import AndroidOracle
    from broker_output_oracle import URL
    from unicorn import UC_HOOK_CODE

    class Http(GodotCalls):
        def __init__(self, vm):
            super().__init__(vm)
            self.hook(0x599ab0, 0x50a484, self.default)
            self.hook(0x5995a0, 0x50a034, self.build)
            self.hook(0x5590e0, 0x535f50, self.send)
            self.hook(0x597b90, 0x506f48, self.drop)
            for x, a, name in ((0x4af960, 0x40668c, 'get'), (0x568980, 0x516678, 'url'),
                               (0x6b7dd0, 0x632cb8, 'headers'), (0x558e90, 0x535d40, 'new')):
                pc = a if self.arm else x
                vm.uc.hook_add(UC_HOOK_CODE, self.trace, name, begin=pc, end=pc)

        def trace(self, uc, pc, size, name):
            self.events.append(name)
            if name == 'url':
                assert self.e.rd(self.arg(self.offset), self.arg(self.offset + 1)) == self.url
            if name == 'new':
                req = self.arg(self.offset + 1)
                if self.url == URL:
                    cap, ptr, n = struct.unpack('<3Q', self.e.rd(req + 136, 24))
                    assert cap >= n == len(URL) and self.e.rd(ptr, n) == URL
                else:
                    assert self.e.rq(req) == 2  # Err before header construction

        def default(self):
            self.events.append('default')
            self.builder = self.out()

        def build(self):
            self.events.append('build')
            assert self.builder == self.arg(self.offset)
            self.e.wr(self.out(), struct.pack('<2QII', self.rc, 30, 1000000001 if self.fail else 0, 0))

        def send(self):
            self.events.append('send')
            assert self.e.rq(self.rc) == 2
            self.e.wq(self.rc, 1)
            self.e.wr(self.out(), struct.pack('<QQ', 3, 0x1234))

        def drop(self):
            self.events.append('drop')
            assert self.e.rq(self.rc) == 0

        def run(self, url, fail=False):
            vm, self.url, self.fail = self.e, url, fail
            self.offset = 0 if self.arm else 1
            self.events = []
            self.rc = vm.alloc(64)
            vm.wq(self.rc, 1)
            ptr, out = vm.alloc(len(url) + 1), vm.alloc(512)
            vm.wr(ptr, url + b'\0')
            if self.arm:
                vm.call(0x460c1c, [ptr, len(url)], sret=out, max_steps=200000)
            else:
                vm.invoke(0x461680, out, ptr, len(url))
            assert struct.unpack('<QQ', vm.rd(out, 16)) == (3, self.rc if fail else 0x1234)
            expected = ['default', 'build']
            if not fail:
                expected += ['get', 'url'] + ['headers'] * (url == URL) + ['new', 'send', 'drop']
            assert self.events == expected

    for vm in (LinuxOracle(), AndroidOracle()):
        h = Http(vm)
        h.run(URL)
        h.run(b'bad')
        h.run(URL, True)
    print('Linux/Android GET: valid, invalid and build failure')


def android_names():
    import subprocess
    from crossarch_emu import SO_ANDROID
    names = {}
    for line in subprocess.check_output(['nm', '-nSC', SO_ANDROID], text=True).splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) == 4 and parts[2] in ('t', 'T'):
            names[int(parts[0], 16)] = parts[3]
    prefix = '<graphwarrust::graphwar_root_node::Args as clap_builder::derive::'
    expected = {
        0x3a1854: 'clap_builder::derive::Parser::try_parse_from',
        0x3b0bd8: prefix + 'Args>::augment_args',
        0x3b2250: prefix + 'FromArgMatches>::from_arg_matches_mut',
        0x3b5298: 'clap_builder::builder::command::Command::new',
        0x3eb428: 'core::str::<impl str>::trim_matches',
        0x460c1c: 'reqwest::blocking::get',
        0x40668c: 'reqwest::blocking::client::Client::get',
        0x50a484: '<reqwest::blocking::client::ClientBuilder as core::default::Default>::default',
        0x50a034: 'reqwest::blocking::client::ClientBuilder::build',
        0x535f50: 'reqwest::blocking::request::RequestBuilder::send',
    }
    for pc, name in expected.items():
        assert names[pc] == name, hex(pc)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    if not __debug__:
        raise RuntimeError('Enable Python assertions')
    print('Linux ledger entries:', len(entries(Ctx(SO_DEFAULT))))
    android_names()
    cli()
    trim()
    http()
