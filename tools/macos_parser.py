#!/usr/bin/env python3
"""Run the unmodified Mac MathFunction::new and read three intermediate stages.

Inputs and reference vectors come from math_function_oracle.py (two ELFs).
Only memory operations, the per-thread storage thunk and hash entropy are
provided outside the image. Do not compare payloads of non-constant tokens.
"""
import argparse
import addr_probe
import parser_sites as sites

from unicorn import UC_HOOK_CODE

from macos_closures import direct_calls
from macos_history import TARGET, load
from module_container_oracle import AndroidOracle, LinuxOracle
from macos_machine import MachMachine, HEAP, arm, x86, mac_imports
from macos_symbols import images
from math_function_oracle import Parser

MATH = '<graphwarrust::math_function::MathFunction>::'
TOKEN = '<graphwarrust::function_token::FunctionToken>::new'
CONVERT = '<graphwarrust::polish_notation_converter::PolishNotationConverter>::reorder_recursive'
DROP = 'core::ptr::drop_glue::<regex::regex::string::Regex>'


def methods(g):
    entry = g.one(MATH + 'new')
    capture = MATH + 'create_regular_notation_tokens::{closure#0}'
    symbols = [name for name in g.names if capture in name and 'regex::regex::string::Matches' in name]
    assert len(symbols) == 3
    collect, = [g.one(n) for n in symbols if n.endswith('>>::from_iter') and 'Vec<&str>' in n]
    next_match, = [g.one(n) for n in symbols if n.endswith('>::next')]
    drop, = [g.one(n) for n in symbols if n.startswith('core::ptr::drop_glue::<')]
    outer = list(direct_calls(g, entry))
    inner = list(direct_calls(g, collect))
    assert {next_match, drop} <= {dest for _, dest in inner}
    sites = []
    for addr in (collect, g.one(TOKEN), g.one(DROP), g.one(CONVERT)):
        found = [pc for pc, target in outer if target == addr]
        if addr == g.one(DROP):
            # Normal release before conversion and the later unwind cleanup.
            site, cleanup = found
        else:
            site, = found
        sites.append(site)
    assert sites == sorted(sites) and sites[-1] < cleanup
    return entry, sites, (collect, next_match, drop)


class MacParser(Parser):
    def __init__(self, image):
        e = self.e = MachMachine(image, lse=True)
        self.allocated = mac_imports(e, random_bytes=bytes(range(16)))
        self.arm = e.arm
        self.args = e.args[:3]
        self.result = e.result, arm.UC_ARM64_REG_D0 if e.arm else x86.UC_X86_REG_XMM0
        self.entry, sites, self.inner = methods(image)
        collect, before, drop, convert = sites
        after = before + (4 if e.arm else 5)
        for site, hook in ((collect, self.collect), (before, self.before_token),
                           (after, self.after_token), (drop, self.dropped), (convert, self.converter)):
            e.uc.hook_add(UC_HOOK_CODE, hook, begin=site, end=site)

    def collect(self, uc, *_):
        assert not self.collected and not self.raw and not self.drops
        self.collected = True

    def dropped(self, uc, *_):
        assert self.collected and self.infix is None
        self.drops.append(len(self.raw))

    def parse(self, text):
        e = self.e
        assert not self.allocated
        src, dst = e.alloc(24), e.alloc(24)
        raw = text.encode()
        self.length = len(raw)
        p = 1
        if raw:
            p = e.alloc(self.length)
            self.allocated[p] = self.length
            e.wr(p, raw)
        e.wq(src, self.length)
        e.wq(src + 8, p)
        e.wq(src + 16, self.length)
        self.infix, self.matched, self.raw = None, [], []
        self.collected, self.drops = False, []
        if self.arm:
            e.uc.reg_write(arm.UC_ARM64_REG_X8, dst)
            e.invoke(self.entry, src, max_steps=5_000_000)
        else:
            e.invoke(self.entry, dst, src, max_steps=5_000_000)
        assert self.drops == [len(self.matched)] == [len(self.raw)]
        assert bool(self.raw) == (self.infix is not None)
        result = dict(text=text, matched=self.matched, raw=' '.join(self.raw),
                      infix=self.infix or '', prefix=self.vector(dst))
        # Only the returned Vec can outlive the call. Reuse the scratch
        # region after checking ownership, keeping the original TLS image.
        if e.rq(dst):
            assert self.allocated.pop(e.rq(dst + 8)) == e.rq(dst) * 16
        assert not self.allocated, self.allocated
        e.wr(HEAP, bytes(e.free - HEAP))
        e.free = HEAP
        return result


def exercise(vm, points, examples, linux=False):
    visits, calls = [], []
    uc = vm.e.uc
    for pc in points:
        uc.hook_add(UC_HOOK_CODE, lambda uc, pc, *_: visits.append(pc), begin=pc, end=pc)
    if linux:
        for group in sites.SITES.values():
            for pc in group:
                uc.hook_add(UC_HOOK_CODE, lambda uc, pc, *_: calls.append(pc), begin=pc, end=pc)
    collect, step, release, regex = points
    for case in examples:
        visits.clear()
        calls.clear()
        actual = vm.parse(case['text'])
        assert case == actual, (case, actual)
        size = len(case['matched'])
        assert visits == [collect, *([step] * (size + 1)), release, regex], (case['text'], visits)
        if linux:
            assert calls == sites.expected_sites(size), (case['text'], calls)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true', required=True)
    ap.add_argument('--history', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        raise RuntimeError('parser checks require Python assertions')
    examples = sites.examples()
    sites.validate(addr_probe.Ctx(addr_probe.SO_DEFAULT))
    assert examples and any(not r['text'] for r in examples)
    for image, points in ((LinuxOracle(), tuple(sites.NAMES)), (AndroidOracle(), sites.ANDROID)):
        exercise(Parser(image), points, examples, linux=isinstance(image, LinuxOracle))
        print(type(image).__name__, len(examples), 'expressions', flush=True)
    versions = load()[0] if args.history else {TARGET: images()}
    for version, pair in versions.items():
        for arch, g in pair.items():
            vm = MacParser(g)
            exercise(vm, (*vm.inner, g.one(DROP)), examples)
            print(version, arch, hex(vm.entry), 'inner', *map(hex, vm.inner),
                  len(examples), 'expressions,', sum(len(r['matched']) for r in examples),
                  'matches', flush=True)


if __name__ == '__main__':
    main()
