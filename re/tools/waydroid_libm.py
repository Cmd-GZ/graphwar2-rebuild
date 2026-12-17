#!/usr/bin/env python3
"""Run the pinned Waydroid ARM64 libm and the Android game in the same Unicorn CPU.

Reads one local sample, no network or Waydroid session. A positive result says
nothing about Android's dynamic linker choices or the user's phone. Controls
remain in crossarch_funcs.py. This experiment only changes the math imports.
"""
import argparse
import itertools
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
import struct

from unicorn import UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE

import crossarch_emu as ce
import crossarch_funcs as cf

ROOT = Path(ce.MAIN)
OUT = ROOT / 'fixtures/waydroid_libm.tsv'
SAMPLE = Path(ce.REPO_ROOT) / '.reference/waydroid/arm64/libm.so'
SYSTEM = Path('/var/lib/waydroid/overlay/system/lib64/arm64/libm.so')
SHA = 'd5348e97648de62112f1625a70e87a93771ba641d1ee0c3f61f47e0858dec1e8'
GAME = '8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df'
BASE = 0x31000000
MATH = frozenset('sin cos tan log log10 exp pow sincos expf logf'.split())


def fingerprint(b):
    return sha256(b).hexdigest()


def load_libm(a, path):
    """Load the one fingerprinted DSO, including its packed and RELR relocations.

    All external PLT slots point into an unmapped guard page. An attempted
    call to libc aborts the case, including ldexp and memset. No host fallback.
    """
    data = path.read_bytes()
    if fingerprint(data) != SHA:
        raise ValueError(f'unexpected libm SHA-256: {fingerprint(data)}')
    if fingerprint(a.data) != GAME:
        raise ValueError('unexpected Android game library')
    sections = {s['name']: s for s in ce.elf_sections(data)}
    symbols = ce.elf_dynsyms(data, sections)
    exported = {name: BASE + va for name, _, shn, va, _ in symbols if shn}

    def section(name):
        s = sections[name]
        return data[s['off']:s['off'] + s['size']]

    for p in ce.elf_phdrs(data):
        if p['type'] != 1:
            continue
        flags = p['flags']
        perms = ((UC_PROT_READ if flags & 4 else 0) | (UC_PROT_WRITE if flags & 2 else 0)
                 | (UC_PROT_EXEC if flags & 1 else 0))
        start = BASE + p['va']
        lo, hi = start & ~4095, (start + p['memsz'] + 4095) & ~4095
        a.uc.mem_map(lo, hi - lo, perms)
        a.wr(start, data[p['off']:p['off'] + p['filesz']])

    # llvm-readelf -r: single APS2 GLOB_DAT entry for signgam@@LIBC.
    assert section('.rela.dyn').hex() == '4150533201000108c8c30d81888080900400'
    a.wq(BASE + 0x361c8, exported['signgam'])
    relr = []
    for (entry,) in struct.iter_unpack('<Q', section('.relr.dyn')):
        if entry & 1:
            relr.extend(cursor + i * 8 for i in range(63) if entry & (2 << i))
            cursor += 63 * 8
        else:
            relr.append(entry)
            cursor = entry + 8
    assert len(set(relr)) == len(relr) == 27
    for addr in relr:
        a.wq(BASE + addr, BASE + a.rq(BASE + addr))
    blocked = {}
    for offset, info, addend in struct.iter_unpack('<QQq', section('.rela.plt')):
        assert (info & 0xffffffff, addend) == (1026, 0)
        stub = BASE + 0x100000 + (info >> 32) * 8
        blocked[stub] = symbols[info >> 32][0]
        a.wq(BASE + offset, stub)
    assert set(blocked.values()) == {'ldexp', 'isnanf', '__stack_chk_fail', '__cxa_finalize', 'memset'}
    assert MATH == set(a.imports.values()) & ce.MATH_IMPORTS
    a.native_imports = {name: exported[name] for name in sorted(MATH)}
    # Canary slot for stack-protected functions. Avoid reading the game's
    # ELF header through Unicorn's default TPIDR_EL0 = 0.
    a.uc.reg_write(ce.a64c.UC_ARM64_REG_TPIDR_EL0, a.alloc(256))
    return blocked


def check_abi(a):
    """Use the game import traps, including both FP and pointer arguments."""
    slots = {name: addr for addr, name in a.imports.items()}
    for name, args, expected in [('sin', [-0.0], -0.0), ('cos', [0.0], 1.0),
                                 ('exp', [0.0], 1.0), ('log', [1.0], 0.0),
                                 ('log10', [100.0], 2.0), ('tan', [-0.0], -0.0),
                                 ('pow', [-2.0, 3.0], -8.0)]:
        a.call(slots[name], dregs=args)
        assert ce.bits(a.dget(0)) == ce.bits(expected), name
    buf = a.alloc(24)
    a.wr(buf, b'\xaa' * 24)
    a.call(slots['sincos'], [buf, buf + 8, buf + 16], [-0.0])
    assert a.rd(buf, 24) == struct.pack('<dd', -0.0, 1.0) + b'\xaa' * 8


def compare(control, sample, kind, row):
    outputs = []
    hits = []
    for a in (control, sample):
        a.call_counts.clear()
        result = cf.run_case_a64(a, kind, row)
        if not result.get('plausible', True):
            raise RuntimeError(f'invalid sret: {row[0]}')
        calls = {k: n for k, n in a.call_counts.items() if k in MATH}
        hits.append(calls)
        outputs.append(result)
    diff = cf.compare_outputs(*outputs)
    return outputs, hits, diff


def render(path):
    control, sample = ce.A64(), ce.A64()
    blocked = load_libm(sample, path)
    for a in (control, sample):
        check_abi(a)
    inputs = cf.load_inputs()
    lines = ['# tools/waydroid_libm.py --check | ARM64, game + libm executed under Unicorn',
             '# game sha256=' + GAME, '# libm sha256=' + SHA,
             '# plan sha256=' + fingerprint(Path(cf.PLAN).read_bytes()),
             '# baseline: crossarch_emu defaults (host glibc, gwemu pow convention)',
             '# Output digests cover full normalized out strings, comparisons also include extra.',
             'group\tcase\tbaseline_calls\tsample_calls\tbaseline_extra\tsample_extra\tbaseline_sha256\tsample_sha256\tdifference']
    totals = Counter()
    for f in cf.ct.parse_plan()[2]:
        group, kind = f['id'], f['kind']
        changed = 0
        for row in inputs[group]:
            try:
                results, hits, diff = compare(control, sample, kind, row)
            except Exception as e:
                pc = sample.uc.reg_read(ce.a64c.UC_ARM64_REG_PC)
                raise RuntimeError(f"{group}/{row[0]} sample PC={pc:#x} {blocked.get(pc, '')}") from e
            counts = [','.join(f'{k}={v}' for k, v in sorted(d.items())) or '-' for d in hits]
            totals.update(hits[1])
            if diff != 'identical':
                changed += 1
            lines.append('\t'.join([group, row[0], *counts, *(r['extra'] for r in results),
                                    *(fingerprint(r['out'].encode()) for r in results), diff]))
        print(f'{group}: {changed}/{len(inputs[group])} differ', flush=True)
    print('sample calls:', dict(sorted(totals.items())))
    return ('\n'.join(lines) + '\n').encode()


def replay_comparison(path):
    """Replay the five fixed cases from recording_math, without changing the score.

    Reconstruct candidates before considering impact/endpoint. The Android
    parser and sampler run to the boundary. The observed effect does not
    choose a candidate, a truncation point, or a math library.
    """
    from recording_corpus import Native, checked_files
    from recording_math import CASES, shot_inputs

    checked_files()
    host = Native()
    control, sample = ce.A64(), ce.A64()
    load_libm(sample, path)
    records = []
    for file, batch in CASES:
        args, setup, far, text, explosion, end = shot_inputs(file, batch)
        sid = args[-1]
        candidates = itertools.product(host.candidates(setup[0], False), host.candidates(setup[1], True))
        for x, y in candidates:
            # Independent control: Linux's native client and host libm.
            host.clip(*args, x, y, far)
            linux = host.client.points(sid)
            result = dict(file=file, batch=batch, start=[x.hex(), y.hex()],
                          linux_sha256=fingerprint(linux))
            vectors = []
            for name, a in [('control', control), ('waydroid', sample)]:
                a.call_counts.clear()
                pts = a.path(a.parse(text), x, y, 0.01, int(far < 0), 1)
                vectors.append(pts)
                raw = b''.join(struct.pack('<dd', *pt) for pt in pts)
                assert name != 'control' or raw == linux
                delivered = list(map(host.receive, pts[-1]))
                size, last = host.clip(*args, *setup, delivered[0])
                result[name] = dict(
                    calls={k: n for k, n in a.call_counts.items() if k in MATH},
                    count=len(pts), sha256=fingerprint(raw), endpoint=[v.hex() for v in pts[-1]],
                    decoded=[v.hex() for v in delivered],
                    impact_xy=[ce.bits(v) == ce.bits(explosion[k])
                               for v, k in zip(delivered, ('pos_x', 'pos_y'))],
                    receiver_count=size, receiver_x=last.hex(), end_match=ce.bits(last) == ce.bits(end))
            result['difference'] = cf.describe_divergence(*(cf.points_bytes(v) for v in vectors))
            if len(vectors[0]) == len(vectors[1]):
                result['max_abs_xy'] = [max(abs(p[i] - q[i]) for p, q in zip(*vectors))
                                        for i in range(2)]
            print(file, batch, result['difference'], result['waydroid']['impact_xy'], flush=True)
            records.append(result)
    return (json.dumps(dict(game=GAME, libm=SHA, trials=records), indent=2,
                       ensure_ascii=False, sort_keys=True) + '\n').encode()


def main():
    if not __debug__:
        raise RuntimeError('requires Python assertions')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--libm', type=Path, default=SAMPLE if SAMPLE.is_file() else SYSTEM)
    ap.add_argument('--replays', action='store_true', help='independent five-replay experiment')
    actions = ap.add_mutually_exclusive_group(required=True)
    actions.add_argument('--check', action='store_true')
    actions.add_argument('--write', action='store_true')
    args = ap.parse_args()
    out = ROOT / 'fixtures/waydroid_replays.json' if args.replays else OUT
    result = replay_comparison(args.libm) if args.replays else render(args.libm)
    if args.write:
        out.write_bytes(result)
    elif out.read_bytes() != result:
        raise SystemExit('stale: ' + str(out))
    print(f'{out.name} sha256={fingerprint(result)}')


if __name__ == '__main__':
    main()
