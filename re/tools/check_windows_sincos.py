#!/usr/bin/env python3
"""Read-only x64 PE checks for windows_sincos_probe.rs and unstripped player DLLs.

Run with the repository Python environment (Capstone). Addresses are RVAs.
The original has six calls. The rebuild can share or split loop bodies, so
require a real call in each named player method without fixing its call count.
This checks code generation, not the caller's arithmetic or runtime coverage.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from win_names import PE
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

ENTRY = 0x13753D0
PLACE = (0xD67E1,)
EFFECT = (0xC75B1, 0xC774A, 0xC793E, 0xC7ADE, 0xC7C31)
CORE_RVA, CORE_SIZE = 0x13753E0, 39


def require(condition, message):
    if not condition:
        raise ValueError(message)


def addresses(values):
    return ','.join(f'{addr:#x}' for addr in sorted(values)) or '-'


class Image:
    def __init__(self, path, kind):
        self.pe = pe = PE(path)
        digest = hashlib.sha256(pe.data).hexdigest()
        print(f'{kind} {path} sha256={digest}')
        if kind == 'original':
            require(digest == ORIGINAL_SHA256, 'wrong 2.0.60 DLL fingerprint')
        require(pe.machine == 0x8664, 'expected AMD64')
        require(bool(pe.chars & 0x2000) == (kind != 'probe'), 'wrong PE kind (EXE/DLL)')
        text = pe.sec('.text')
        require(text and pe.nsym and pe.ptrsym, 'need unstripped COFF symbols and .text')
        self.names = [(name, text['vaddr'] + offset) for name, offset, index, *_ in pe.symbols()
                      if index == text['idx']]
        self.ends = dict(pe.pdata_funcs())
        self.kernel = self.one('sincos')

    def one(self, name):
        found = {addr for sym, addr in self.names if sym == name}
        require(len(found) == 1, f'expected one {name} symbol, found {addresses(found)}')
        return found.pop()

    def body(self, start):
        end = self.ends.get(start)
        require(end, f'missing .pdata function at {start:#x}')
        data = self.pe.read(self.pe.image_base + start, end - start)
        require(data and len(data) == end - start, f'incomplete function at {start:#x}')
        insns = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(data, start))
        require(insns and insns[-1][0] + insns[-1][1] == end, f'incomplete decode at {start:#x}')
        return insns

    def core(self):
        # Find the first instruction of the comparison span, allowing different
        # compiler stack frames. Check the preceding XMM0 spill and x87 load.
        body = self.body(self.kernel)
        first = next((i for i, (_, _, op, _) in enumerate(body) if op == 'fsincos'), -1)
        require(first >= 2, 'missing FSINCOS in sincos')
        _, _, store, src = body[first - 2]
        _, _, load, dst = body[first - 1]
        require(store == 'movsd' and load == 'fld' and src == dst + ', xmm0',
                'unexpected sincos input ABI')
        rva = body[first][0]
        require(rva + CORE_SIZE <= self.ends[self.kernel], 'sincos core exceeds .pdata extent')
        core = self.pe.read(self.pe.image_base + rva, CORE_SIZE)
        print(f'  sincos={self.kernel:#x} core={rva:#x} length={len(core)} '
              f'sha256={hashlib.sha256(core).hexdigest()}')
        return rva, core

    def calls(self, label, start, targets):
        body = self.body(start)
        # Only decoded direct CALL rel32 addresses qualify. A matching copy of
        # the CRT routine elsewhere in the binary by itself is insufficient.
        calls = [(pc, int(dst, 16)) for pc, size, op, dst in body
                 if op == 'call' and size == 5 and dst.startswith('0x')]
        hits = [(pc, dest) for pc, dest in calls if dest in targets]
        inline = [pc for pc, _, op, _ in body if op in ('fsin', 'fcos', 'fsincos')]
        print(f'  {label}={start:#x} calls=' +
              (','.join(f'{pc:#x}->{dest:#x}' for pc, dest in hits) or '-') +
              f' inline_trig={addresses(inline)}')
        return hits, inline


def original(path):
    image = Image(path, 'original')
    require(image.kernel == ENTRY, 'wrong original sincos RVA')
    for label, start, expected in [('place_entity', 0xD63D0, PLACE), ('EffectData::new', 0xC7400, EFFECT)]:
        hits, _ = image.calls(label, start, {ENTRY})
        require(tuple(pc for pc, _ in hits) == expected, f'wrong original {label} call sites')
    rva, core = image.core()
    require(rva == CORE_RVA and len(core) == CORE_SIZE, 'unexpected original core span')
    return core


def probe(image):
    # At opt-level=0 Rust may keep the std::f64::sin_cos shim.
    std = {pc for name, pc in image.names if '3f64d7sin_cos' in name or '3f647sin_cos' in name}
    hits, inline = image.calls('candidate_plain', image.one('candidate_plain'), std | {image.kernel})
    require(len(hits) == 1 and not inline, 'unexpected plain probe call path')
    dest = hits[0][1]
    if dest != image.kernel:
        hits, inline = image.calls('f64::sin_cos', dest, {image.kernel})
        require(len(hits) == 1 and not inline, 'unexpected std sin_cos call path')


def player(image):
    image.one('gdext_rust_init')
    wrappers = {pc for name, pc in image.names if '12windows_math12sin_cos_turn' in name}
    failures = []
    for label, module, method in [
            ('place_entity', '24graphwar_level_generator', '22GraphwarLevelGenerator12place_entity'),
            ('EffectData::new', '13effect_drawer', '10EffectData3new')]:
        methods = {pc for name, pc in image.names
                   if '11gw2_rebuild' + module in name and method in name}
        if not methods:
            failures.append(f'no named {label} body')
        for start in sorted(methods):
            hits, inline = image.calls(label, start, {image.kernel})
            if not hits:
                failures.append(f'{label}@{start:#x} missing direct sincos call')
            if inline:
                failures.append(f'{label}@{start:#x} still has inline trig')
    if wrappers:
        failures.append(f'legacy sin_cos_turn at {addresses(wrappers)}')
    require(not failures, ' / '.join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, default=DEFAULT_DLL)
    parser.add_argument('--probe', type=Path, action='append', default=[], help='probe EXE (repeatable)')
    parser.add_argument('--player', type=Path, action='append', default=[], help='release player DLL (repeatable)')
    args = parser.parse_args()
    if not args.probe and not args.player:
        parser.error('supply --probe and/or --player')
    reference = original(args.original)
    for kind, paths, check in [('probe', args.probe, probe), ('player', args.player, player)]:
        for path in paths:
            candidate = Image(path, kind)
            require(candidate.core()[1] == reference, f'{path}: sincos core differs')
            check(candidate)
            print(f'  PASS {kind} call sites and {CORE_SIZE}/{CORE_SIZE} core bytes')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, IndexError, struct.error) as error:
        sys.exit(f'FAIL: {error}')
