#!/usr/bin/env python3
"""Probe the two virtual-method resolvers on 2.0.60 and a rebuilt Linux player.

The input hashes come from the pinned Godot API. Substitute only StringName
formatting and let both resolvers validate the spelling and hash themselves.
Returned addresses are wrapper entries, not proofs of which body Godot ran.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import tomllib

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from arm64_sym import Elf, find_so
import classdb_sites
from gdext_probe_build import API, git
from gdext_registration import OUT as REGISTRATIONS, initialize, player, targets
from linux_oracle import _require, ROOT, REPO_ROOT

OUT = ROOT / 'fixtures/gdext_virtuals.tsv'
FORMAT = {'linux': 0x8aa5c0, 'android': 0x7c65b4, 'windows': 0x18099f040,
          'macos-x86_64': 0x519820, 'macos-arm64': 0x45a670}
LOOKUP = ('default_get_virtual', 'get_virtual')


def api_bytes(cargo, lock):
    """Use only the locked source. A stale registry cache must not hide a missing Git checkout."""
    packages = [p for p in tomllib.loads(lock)['package'] if p['name'] == 'gdextension-api']
    _require(len(packages) == 1 and packages[0]['version'] == '0.5.1', packages)
    source = packages[0].get('source')
    registry = 'registry+https://github.com/rust-lang/crates.io-index'
    pinned = 'git+https://github.com/godot-rust/godot4-prebuilt?branch=release-v0.5#' + API[0]
    _require(source in (registry, pinned), ('unexpected API source', source))
    if source == registry:
        _require(packages[0].get('checksum') == '3489a9e7463353467db3cfe3eb12de31c9b6200e4f928bde4959bf5db5b31d2f',
                 'unexpected registry API checksum')
    pattern = ('registry/src/*/gdextension-api-0.5.1' if source == registry
               else 'git/checkouts/godot4-prebuilt-*/' + API[0][:7] + '*')
    dirs = list(cargo.glob(pattern))
    _require(len(dirs) == 1, ('expected one API source', cargo / pattern, dirs))
    root = dirs[0]
    if source == pinned:
        _require((root / '.git').exists() and git(root, 'rev-parse', 'HEAD').decode().strip() == API[0],
                 ('unexpected API checkout', root))
    path = root / 'src/4.7/extension_api.json'
    data = path.read_bytes()
    _require(hashlib.sha256(data).hexdigest() == '047588df86a0fd7ecf1bdab2d0eb770278247ed6343f35685bf2c83efe71d0c9',
             ('unexpected 4.7 virtual method input', path))
    return data


def inputs():
    # Query the union on *each* class, including names with the right hash
    # but the wrong spelling or owner. _ready, _draw and _enter_tree share one.
    cargo = Path(os.environ.get('CARGO_HOME', REPO_ROOT / '.reference/cargo-home'))
    data = api_bytes(cargo, (REPO_ROOT / 'Cargo.lock').read_text())
    classes = {c['name']: c for c in json.loads(data)['classes']}
    methods = {}
    for row in classdb_sites.api_table().values():
        base = row['base']
        while base:
            entry = classes[base]
            for m in entry.get('methods', []):
                if m.get('is_virtual'):
                    signature = methods.setdefault(m['name'], m['hash'])
                    _require(signature == m['hash'], (base, m['name'], signature, m['hash']))
            base = entry.get('inherits')
    _require(len(methods) == 31 and methods['_enter_tree'] == methods['_draw'] == methods['_ready'])
    return methods


def lookup(t, pc):
    v = t.vm
    key = v.alloc(128)
    is_arm = t.system in ('android', 'macos-arm64')
    if is_arm:
        arg, dest = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1
    elif t.system == 'windows':
        arg, dest = x86.UC_X86_REG_RCX, x86.UC_X86_REG_RDX
    else:
        arg, dest = x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI
    calls = 0

    def fmt(uc, address, size, data):
        nonlocal calls
        calls += 1
        _require(uc.reg_read(arg) == key)
        out = v.rq(uc.reg_read(dest))
        _require(not v.rq(out) and not v.rq(out + 16))
        # Tail-call the actual String writer in the formatter's vtable.
        # It allocates the buffer the caller will drop after the comparison.
        writer = v.rq(v.rq(uc.reg_read(dest) + 8) + 24)
        uc.reg_write(arg, out)
        uc.reg_write(dest, key)
        if is_arm:
            uc.reg_write(arm.UC_ARM64_REG_X2, length)
            uc.reg_write(arm.UC_ARM64_REG_PC, writer)
        else:
            uc.reg_write(x86.UC_X86_REG_R8 if t.system == 'windows' else x86.UC_X86_REG_RDX, length)
            uc.reg_write(x86.UC_X86_REG_RIP, writer)

    v.uc.hook_add(UC_HOOK_CODE, fmt, begin=pc, end=pc)
    length = 0

    def resolve(entry, method, signature):
        nonlocal length
        before = calls
        length = len(method)
        _require(method.isascii() and length < 128)
        v.wr(key, method.encode())
        result = v.invoke(entry, 0, key, signature)
        _require(calls == before + 1)
        return result[0] if t.system == 'windows' else result

    return resolve


def probe(t, methods):
    rows, _ = initialize(t, t.initializers())
    if t.system == 'player':
        pc, = t.symbols['<godot_core::builtin::strings::string_name::StringName as core::fmt::Display>::fmt']
    else:
        pc = FORMAT[t.system]
        expected = {r[2]: (int(r[14], 16), int(r[19], 16))
                    for r in (s.split('\t') for s in REGISTRATIONS.read_text().splitlines())
                    if r[0] == t.system}
        _require({c: tuple(r[k] for k in LOOKUP) for c, r in rows.items()} == expected)
    resolve = lookup(t, pc)
    hits = {}
    for cls, row in rows.items():
        for role in LOOKUP:
            for name, signature in methods.items():
                match = resolve(row[role], name, signature)
                wrong = resolve(row[role], name, signature ^ 1)
                _require(not wrong, (t.system, cls, role, name))
                if match:
                    hits[cls, role, name] = match
    print(f'{t.system}: {len(rows)*len(LOOKUP)*len(methods)} lookups and as many wrong hashes, '
          f'{Counter(key[2] for key in hits)}')
    return hits


def render(client):
    methods = inputs()
    results = {t.system: probe(t, methods) for t in targets(Elf(find_so()), [])}
    linux = results['linux']
    for system, hits in results.items():
        _require(hits.keys() == linux.keys(), (system, hits.keys() ^ linux.keys()))
    if client:
        delta = probe(player(client), methods).keys() ^ linux.keys()
        if delta:
            raise ValueError(f'virtual resolver mismatch in {client.name}: {sorted(delta)}')
    # Two ready wrappers per class. Match every direct call target collected
    # independently by classdb_sites, and require complete coverage in both directions.
    sites = [s.split('\t') for s in (OUT.parent / 'classdb_bindings.tsv').read_text().splitlines()]
    calls = {int(a, 16): (cls, '_' + name, handler)
             for a, cls, role, name, handler, _ in sites if role == 'virtual'}
    _require(set(linux.values()) == set(calls) and len(linux) == len(calls) == 42)
    lines = ['# tools/gdext_virtuals.py 2.0.60, ELF vaddr / PE VA / Mach-O vmaddr',
             '# class\tresolver\tmethod\thash\tlinux_dispatch\t' + '\t'.join(results)]
    for key, addr in sorted(linux.items()):
        owner, _, method = key
        cls, name, handler = calls[addr]
        _require((owner, method) == (cls, name))
        lines.append('\t'.join([*key, hex(methods[method]), handler, *[hex(h[key]) for h in results.values()]]))
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    p.add_argument('--player', type=Path)
    args = p.parse_args()
    result = render(args.player)
    if args.write:
        OUT.write_text(result)
    elif OUT.read_text() != result:
        raise SystemExit(f'stale {OUT.name}')
