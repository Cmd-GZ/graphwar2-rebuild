#!/usr/bin/env python3
"""Compare rebuilt method order with disjoint source locations on the supplied 2.0.60 builds.

This is independent of the top 20 files plus the parser in file_structure.tsv. Only named outer
entries with a local Linux and Android line/column set are eligible. Windows
is a third observation. Panic locations can come from inlined code. Inversions
are review leads, never automatic instructions to move code.
"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / 're/fixtures'


@dataclass(frozen=True)
class Method:
    module: str
    owner: str
    name: str
    linux: int
    android: int
    windows: int | None
    locations: tuple[tuple[int, int], ...]
    win_locations: tuple[tuple[int, int], ...]
    rebuilt: int

    @property
    def first(self):
        return self.locations[0][0]

    @property
    def last(self):
        return self.locations[-1][0]

    @property
    def windows_agrees(self):
        return self.windows is not None and self.locations == self.win_locations


def require(valid, message):
    if not valid:
        raise ValueError(message)


def rows(name):
    with (FIX / name).open(encoding='utf-8') as f:
        yield from csv.DictReader((r for r in f if not r.startswith('#')), delimiter='\t')


def named_symbols(pairs):
    """Keep all candidates, including duplicate symbols at one address."""
    import three_way_match as tm

    game = [(n, addr) for n, addr in pairs if tm.rust_sym.is_game_name(n)]
    demangled = tm.SM.demangle([n for n, _ in game])
    names = defaultdict(list)
    for (_, addr), name in zip(game, demangled, strict=True):
        key = tm.SM.name_key(name)
        if key:
            names[key].append(addr)
    return dict(names)


def references(image, sizes, locations, scan):
    bounds = {addr: dict(end=addr + size) for addr, size in sizes.items()}
    features = scan(image, bounds, locations)
    return {addr: {locations[t] for t in row['locrefs']} for addr, row in features.items()}


def binaries():
    import three_way_match as tm
    from linux_oracle import SHA256
    from loc_xrefs import LocXrefs
    from module_container_oracle import ANDROID
    from windows_pe_check import ORIGINAL_SHA256

    lib = ROOT / '.reference/game/libgraphwarrust.so'
    for path, digest in ((lib, SHA256), (tm.DEFAULT_ANDROID, ANDROID), (tm.DEFAULT_WIN, ORIGINAL_SHA256)):
        require(sha256(Path(path).read_bytes()).hexdigest() == digest, f'Wrong 2.0.60 specimen: {path}')

    linux = LocXrefs(str(lib), verbose=False)
    fdes = dict(linux.fde_ranges)
    require(any(f == 'src/math_function.rs' for f, _, _ in linux.locs_of_func(0x4ed670)),
            'Linux Location control failed')
    xrefs = defaultdict(set)
    for target, refs in linux.refs.items():
        if target not in linux.loc_hit:
            continue
        for pc, *_ in refs:
            addr = linux.func_of(pc)
            if addr in fdes and pc < addr + fdes[addr]:
                xrefs[addr].add(linux.locs[linux.loc_hit[target]])

    elf = tm.SM.Elf(tm.DEFAULT_ANDROID)
    symbols = list(elf.func_symbols())
    arm = named_symbols((name, addr) for name, addr, _ in symbols)
    sizes = {addr: size for _, addr, size in symbols if size}
    arefs = references(elf, sizes, tm.elf_locations(elf), tm.scan_arm64)

    pe = tm.Pe(tm.DEFAULT_WIN)
    win = named_symbols((name, addr) for name, addr, function in pe.coff_symbols() if function)
    sizes = {begin: end - begin for begin, end, _ in pe.pdata()}
    wrefs = references(pe, sizes, pe.locations(), tm.scan_x86)

    control = ('graphwar_backend', 'GraphwarBackend', 'process')
    for table, refs, address in ((arm, arefs, 0x407ef0), (win, wrefs, 0x180130000)):
        require(table.get(control) == [address] and
                ('src/graphwar_backend.rs', 79, 51) in refs[address], 'Named Location control failed')
    return fdes, xrefs, arm, arefs, win, wrefs


def implementations():
    from function_coverage import scan_file

    files = sorted(p for p in (ROOT / 'src').glob('*.rs') if p.name != 'lib.rs')
    require(len(files) == 82, f'Expected the 82 project modules, got {len(files)}')
    found = defaultdict(list)
    for path in files:
        for fn in scan_file(f'src/{path.name}')[0]:
            if fn.impl_type and fn.has_body and not fn.is_test and not fn.is_local:
                found[path.stem, fn.impl_type, fn.name].append(fn.line)
    return dict(found)


def local_points(refs, addr, path):
    return tuple(sorted((line, col) for f, line, col in refs.get(addr, ()) if f == path))


def collect(outer, coverage, ours, evidence):
    fdes, xrefs, arm, arefs, win, wrefs = evidence
    methods, excluded = [], []
    used = set()
    for row in outer:
        key = module, owner, name = row['module'], row['type'], row['method']
        path = f'src/{module}.rs'
        x = int(row['x86_addr'], 16)
        require(x not in used, f'Duplicate outer entry at {x:#x}')
        used.add(x)
        if not owner or '::' in name:
            reason = 'nested-or-no-owner'
        elif row['src_file'] != path:
            reason = 'foreign-anchor'
        elif x not in fdes:
            reason = 'no-linux-fde'
        elif len(arm.get(key, ())) != 1:
            reason = 'android-name-not-unique-or-absent'
        else:
            a, = arm[key]
            lx = local_points(xrefs, x, path)
            la = local_points(arefs, a, path)
            anchor = int(row['src_line']), int(row['src_col'])
            require(anchor in lx and lx == la, f'{key}: {anchor} Linux {lx} Android {la}')
            # The coverage module list can name an inlined callee. Check the
            # actual source file, owner, method and line in the landing column.
            source = ours.get(key, ())
            require(len(source) == 1, f'{key}: source bodies at {source}')
            c = coverage.get(x)
            require(c and c[1] == f'{module}.rs::{owner}::{name}' and c[6] == 'F1' and c[9] == 'ok'
                    and c[5].split('(', 1)[0] == f'{path}:{source[0]}', f'{key}: stale landing at {x:#x}')
            windows = win.get(key, ())
            w = windows[0] if len(windows) == 1 and windows[0] in wrefs else None
            methods.append(Method(*key, x, a, w, lx, local_points(wrefs, w, path), source[0]))
            continue
        excluded.append(dict(key=key, linux=x, reason=reason))
    return methods, excluded


def compare(methods):
    by_type = defaultdict(list)
    for method in methods:
        by_type[method.module, method.owner].append(method)
    counts = Counter()
    inversions = []
    for group in by_type.values():
        for a, b in combinations(sorted(group, key=lambda m: (m.first, m.name)), 2):
            if a.first == b.first:
                counts['tied'] += 1
            elif a.last >= b.first:
                counts['overlap'] += 1
            else:
                counts['disjoint'] += 1
                counts['also_windows'] += int(a.windows_agrees and b.windows_agrees)
                if a.rebuilt > b.rebuilt:
                    inversions.append((a, b))
    return counts, inversions


def main():
    from function_coverage import read_rows

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='Include every admitted method and exclusion')
    args = parser.parse_args()
    outer = [row for row in rows('name_to_addr_v2.tsv') if row['role'] == 'outer']
    landings = read_rows('fixtures/function_coverage.tsv')
    coverage = {int(row[0], 16): row for row in landings}
    require(len(outer) == 312 and len(coverage) == len(landings) == 527,
            'Unexpected outer or Linux coverage denominator')
    methods, excluded = collect(outer, coverage, implementations(), binaries())
    counts, inversions = compare(methods)
    summary = dict(outer=len(outer), methods=len(methods), windows=sum(m.windows_agrees for m in methods),
                   modules=len({m.module for m in methods}), owners=len({(m.module, m.owner) for m in methods}),
                   pairs=counts, inversions=len(inversions), excluded=Counter(r['reason'] for r in excluded))
    if args.json:
        print(json.dumps(dict(summary=summary, methods=[asdict(m) for m in methods], excluded=excluded,
                              inversions=[[a.linux, b.linux] for a, b in inversions]), sort_keys=True))
    else:
        print(json.dumps(summary, sort_keys=True))
        for a, b in inversions:
            windows = a.windows_agrees and b.windows_agrees
            print(f'{a.module}::{a.owner} {a.name} {a.first}..{a.last} before {b.name} {b.first}..{b.last}'
                  f' | rebuilt {a.rebuilt} > {b.rebuilt} | Windows agrees: {windows}')


if __name__ == '__main__':
    main()
