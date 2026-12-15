#!/usr/bin/env python3
"""Index explicit inherent-method parents in the four supplied Mac builds.

Only accept the complete <graphwarrust::module::Type>::method::{closure#i}
form. Read every position, including type arguments to external generics. A
listed address belongs to the *enclosing symbol*, never necessarily the parent.
Trait impls, free functions and methods with generic path components are outside
this deliberately narrow index. No F1/denom or source judgments are written.
"""
import argparse
from collections import defaultdict
import re

from macos_history import CPU, FIX, load, method_key, require

OUT = FIX / 'macos_closure_parents.tsv'
CAPTURE = re.compile(r'<graphwarrust::(\w+)::(\w+)>::(\w+)::\{closure#([0-9]+)\}')


def direct_calls(image, address):
    """Only immediate calls in an LC_FUNCTION_STARTS range, not pointers or tail jumps."""
    from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
    arm = image.arch == 'arm64'
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    for pc, _, insn, operand in decoder.disasm_lite(image.span(address), address):
        if insn == ('bl' if arm else 'call') and re.fullmatch(r'#?0x[0-9a-f]+', operand):
            yield pc, int(operand.lstrip('#'), 16)


def references(image):
    """Keep every ordinal even when several names alias the same code."""
    refs = defaultdict(lambda: defaultdict(set))
    methods, top_level = set(), set()
    for name, addresses in image.names.items():
        own = name.startswith(('graphwarrust::', '<graphwarrust::'))
        if own and (key := method_key(name)):
            methods.add(key)
        for m in CAPTURE.finditer(name):
            key = '::'.join(m.groups()[:3])
            if m.start() == 0:
                top_level.add(key)
            refs[key][int(m[4])].update(addresses)
    return refs, methods, top_level


def cell(groups):
    return ';'.join(f"{ordinal}:" + ','.join(f'0x{pc:x}' for pc in sorted(locations))
                    for ordinal, locations in sorted(groups.items()))


def report(versions):
    instances = {f'{v}/{arch}': references(images[arch])
                 for v, images in versions.items() for arch in CPU}
    parents = set().union(*(set(refs) for refs, _, _ in instances.values()))
    direct = set().union(*(names for _, names, _ in instances.values()))
    closures = set().union(*(names for _, _, names in instances.values()))
    rows = ['\t'.join(['module', 'owner', 'method', 'best_witness', *instances])]
    for key in sorted(parents):
        witness = 'method' if key in direct else ('closure' if key in closures else 'nested')
        values = [cell(refs.get(key, {})) or "—" for refs, _, _ in instances.values()]
        rows.append('\t'.join([*key.split('::'), witness, *values]))
    print(f'{len(parents)} parents in {len(instances)} images, '
          f'{len(parents & direct)} also have a method path, '
          f'{len((parents - direct) & closures)} have a top-level closure only, '
          f'{len(parents - direct - closures)} only in other symbols')
    return '\n'.join(rows) + '\n'


def source_summary(text):
    import function_coverage as fc
    index = fc.SrcIndex()
    counts = defaultdict(int)
    for line in text.splitlines()[1:]:
        module, owner, method, witness, *_ = line.split('\t')
        hits = [fn for fn in index.fns_by_file.get(f'src/{module}.rs', [])
                if fn.name == method and fn.has_body and not fn.is_test and not fn.is_local]
        if any(fn.impl_type == owner for fn in hits):
            counts['same-owner'] += 1
        elif hits:
            counts['other-owner'] += 1
            print('review', owner, method, sorted({fn.impl_type or '-' for fn in hits}))
        else:
            counts['no-name'] += 1
            print('no-name', owner, method, witness)
    print('Lexical matches only:', dict(sorted(counts.items())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--source', action='store_true', help='also list same-file Rust name gaps')
    args = parser.parse_args()
    versions, _ = load()
    text = report(versions)
    if args.write:
        OUT.write_text(text, encoding='utf-8')
    else:
        require(OUT.read_bytes() == text.encode('utf-8'), f'{OUT.name} differs')
    if args.source:
        source_summary(text)


if __name__ == '__main__':
    main()
