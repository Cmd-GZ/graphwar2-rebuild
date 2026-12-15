#!/usr/bin/env python3
"""Cross-check original Linux callbacks, Android and all named Mach-O WeakCaller entries.

Use v0 paths for method arguments. Infer Linux types from actual registrations,
never from the allocation size. Android legacy symbols lack the argument list.
"""
import argparse
from collections import defaultdict
import json
import re
import struct
import subprocess

from unicorn import UC_HOOK_CODE

from macos_history import TARGET, load
from macos_machine import MachMachine
from macos_symbols import images
from weak_caller_oracle import BorrowConflict, MASK, PAYLOAD, Oracle
from module_container_oracle import AndroidOracle
from crossarch_emu import MAGIC, a64c
from linux_oracle import ROOT, LinuxOracle, jsonl

OWNER = '<graphwarrust::weak_caller::WeakCaller>'
EVENT = '&graphwarrust::graphwar_event::GraphwarEvent'


class Lifecycle:
    scenario = Oracle.scenario

    def setup(self):
        self.panic_at, self.free_at = set(), set()
        self.target = self.alloc(512)
        self.callback = self.alloc(16)
        ret = bytes.fromhex("c0035fd6" if self.arm else "c3")
        for offset in (0, 8):
            self.wr(self.callback + offset, ret)
        self.uc.hook_add(UC_HOOK_CODE, self.visit)

    def visit(self, uc, pc, _, _data):
        if self.start <= pc < self.stop or pc in (self.callback + 8, MAGIC):
            return
        p, a, b = (uc.reg_read(reg) for reg in self.args[:3])
        if pc == self.callback:
            assert p == self.target + 24 and self.rq(self.target+16) == MASK
            args = []
            for word, expected in zip((a, b), PAYLOAD):
                if word != expected:
                    break
                args.append(word)
            self.calls.append([self.rq(self.target), self.rq(self.target+8), *args])
            return
        if p == self.target:
            assert self.rq(p) == self.rq(p+8) == 0
            assert 24 <= a <= 512 and b == 8, (a, b)
            self.releases.append([a, b])
            self.free_at.add(pc)
            # Return immediately from the deallocator.
            uc.reg_write(self.pc, self.callback + 8)
            return
        file, n, line, col = struct.unpack('<QQII', self.rd(p, 24))
        assert n == 18 and self.rd(file, n) == b'src/weak_caller.rs', (hex(pc), hex(p), hex(file), n)
        self.panic_at.add(pc)
        raise BorrowConflict(line, col)

    def execute(self, start, length):
        self.start, self.stop = start, start + length
        return dict(rva=hex(start), **Oracle.lifecycle(self, start))


class MacWeak(MachMachine, Lifecycle):
    def __init__(self, image):
        super().__init__(image)
        self.setup()

    def probe(self, start):
        return self.execute(start, len(self.image.span(start)))


class ArmWeak(AndroidOracle, Lifecycle):
    def __init__(self):
        super().__init__()
        self.arm = True
        self.pc = a64c.UC_ARM64_REG_PC
        self.args = [a64c.UC_ARM64_REG_X0 + i for i in range(3)]
        self.setup()


def android():
    g = ArmWeak()
    sym = subprocess.check_output(['nm', '-S', g.so], text=True)
    rows = []
    for addr, size, method, suffix in re.findall(
            r'^(\w+) (\w+) t _ZN12graphwarrust11weak_caller10WeakCaller[46](call(?:_0)?)17h(\w{16})E$',
            sym, re.M):
        row = g.execute(int(addr, 16), int(size, 16))
        assert row['location'][0] == (11 if method == 'call_0' else 17)
        rows.append(dict(method=method, symbol_hash=suffix, size=int(size, 16), **row))
    assert len(rows) == 35
    assert len(g.free_at) == len(g.panic_at) == 1
    return rows


def observe(image):
    machine = MacWeak(image)
    observed = {}
    for name in image.names:
        if 'graphwarrust::weak_caller::WeakCaller' not in name:
            continue
        method, ty, payload = re.fullmatch(
            re.escape(OWNER) + r'::(call(?:_0)?)::<graphwarrust::\w+::(\w+)(?:, (.+))?>', name).groups()
        assert payload == (None if method == 'call_0' else '&str' if ty == 'GraphwarPlayerScreenControl' else EVENT)
        key = (method, ty)
        assert key not in observed
        observed[key] = machine.probe(image.one(name))
    assert len(machine.free_at) == len(machine.panic_at) == 1
    assert (machine.free_at | machine.panic_at) <= set(image.starts)
    return observed


def fixture(name):
    return list(map(json.loads, (ROOT/'fixtures'/f'{name}.jsonl').read_text().splitlines()))


def registrations():
    for row in fixture('manager_constructor_truth'):
        for closure, weak, _target, _takes_event in row['linux']['callbacks']:
            yield row['name'], closure, weak
    for row in fixture('server_connection_truth'):
        if row.get('name') == 'GraphwarServerConnectionHandler':
            for _, _, closure in row['subs']:
                yield row['name'], closure, None
    for _name, _vt, closure in fixture('audio_control_truth')[0]['callbacks']:
        yield 'GraphwarAudioControl', int(closure, 16), None
    for row in fixture('player_grid_truth'):
        for group in row.get('subscribers', []):
            for closure in group:
                yield 'GraphwarPlayerScreenControl', int(closure, 16), None
    for _token, _name, _vt, closure in fixture('play_subscriptions')[0]['subscriptions']:
        yield 'GraphwarPlayScreenControl', int(closure, 16), None
    for row in fixture('weak_caller_truth'):
        for sub in row.get('lobby', []):
            yield 'GraphwarLobbyControl', int(sub['closure'], 16), int(row['rva'], 16)


def trace_linux():
    g = LinuxOracle()
    visits = []
    entries = {int(row['rva'], 16): row for row in fixture('weak_caller_truth')}
    for pc in entries:
        g.trace(pc, lambda uc, addr: visits.append(addr))
    env, target, payload = g.alloc(16), g.alloc(1024), g.alloc(72)
    g.wq(env, target)
    g.wr(payload, bytes(72))
    reached = defaultdict(set)
    for name, closure, expected in sorted(set(registrations())):
        g.wr(target, struct.pack('<QQQ', 0, 2, 0))
        visits.clear()
        g.invoke(closure, env, payload, 0)
        assert g.rq(target+8) == 2, (name, hex(closure), g.rq(target+8))
        assert len(visits) == 1, (name, hex(closure), visits)
        pc = visits[0]
        assert expected is None or pc == expected
        method = {11: 'call_0', 17: 'call'}[entries[pc]['location'][0]]
        reached[method, name].add(pc)
    assert len(entries) == len(reached) == 39
    assert {pc for group in reached.values() for pc in group} == set(entries)
    return {k: entries[pc] for k, (pc,) in reached.items()}


def signature(row):
    return tuple(row[k] for k in ('location', 'dealloc', 'callback', 'writes', 'after'))


def report(versions, linux):
    columns = {'linux': linux}
    reference = dict(linux)
    for v, slices in versions.items():
        for arch, image in slices.items():
            entries = observe(image)
            print(v, arch, len(entries), 'external methods,', len(entries.keys() & linux.keys()), 'also in Linux')
            columns[v+'_'+arch] = entries
            for k, row in entries.items():
                assert signature(reference.setdefault(k, row)) == signature(row), (v, arch, k)
                method, ty = k
                assert row['location'] == ([11, 28] if method == 'call_0' else [17, 28])
                if ty == 'GraphwarPlayScreenControl':
                    assert row['writes'] == [[139, 1]] and row['callback'] is None
                else:
                    words = 0 if method == 'call_0' else 2 if ty == 'GraphwarPlayerScreenControl' else 1
                    assert row['callback'] == [2, 3, *PAYLOAD[:words]] and not row['writes']
            if v == '2.0.53':
                assert entries.keys() == linux.keys()
    assert reference.keys() - linux.keys() == {('call', 'GraphwarGameRecorder')}
    out = ['\t'.join(('method', 'type', 'argument', 'rc_bytes', *columns))]
    for k, row in sorted(reference.items()):
        method, ty = k
        arg = '-' if method == 'call_0' else '&str' if ty == 'GraphwarPlayerScreenControl' else '&GraphwarEvent'
        rvas = [rows[k]['rva'] if k in rows else '-' for rows in columns.values()]
        out.append('\t'.join([method, ty, arg, str(row['dealloc'][0]), *rvas]))
    return '\n'.join(out) + '\n'


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true', help='also run the six older slices and verify the TSV')
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = ap.parse_args()
    if args.write and not args.history:
        ap.error('--write requires --history')
    linux = trace_linux()
    print(len(set(registrations())), 'distinct Linux callbacks,', len(linux), 'WeakCaller entries')
    text = report(load()[0] if args.history else {TARGET: images()}, linux)
    path = ROOT / 'fixtures/weak_specializations.tsv'
    if args.write:
        path.write_text(text)
    else:
        expected = path.read_text()
        if not args.history:
            # Compare all fields that were actually remeasured, including both target columns.
            lines = expected.splitlines()
            header = lines[0].split('\t')
            keep = [header.index(k) for k in text.splitlines()[0].split('\t')]
            expected = ''.join('\t'.join(row[i] for i in keep) + '\n'
                               for row in (line.split('\t') for line in lines))
        if expected != text:
            raise SystemExit(f'{path.name} differs from original images')
    jsonl(path.with_name('android_weak_truth.jsonl'), android(), args.write)


if __name__ == '__main__':
    main()
