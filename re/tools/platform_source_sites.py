#!/usr/bin/env python3
"""Compare 2.0.60 source locations, printed file:line text and broker symbols separately."""
import argparse
import csv
import hashlib
from pathlib import Path
import re
import struct

from name_bridge import Elf
import win_names
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
LINUX = REPO_ROOT / '.reference/game/libgraphwarrust.so'
ANDROID = REPO_ROOT / '.reference/steam/android-2.0.60/libgraphwarrust.so'


def pinned(image, digest):
    if hashlib.sha256(image.data).hexdigest() != digest:
        raise ValueError('expected the 2.0.60 image with SHA256 ' + digest)
    return image


def sites(table):
    # Restrict PE to the ELF scanner's column window. Keep only project paths.
    return {(path, line, col) for path, line, col in table.values()
            if re.fullmatch(r'src/\w+\.rs', path) and 1 <= col < 2000}


def show(label, linux, android, windows):
    print(label, 'Linux', len(linux), 'Android', len(android), 'Windows', len(windows),
          'shared', len(linux & android & windows))
    for key, diff in [('Linux only vs Android', linux - android),
                      ('Android only vs Linux', android - linux),
                      ('ELF only', (linux | android) - windows),
                      ('PE only', windows - (linux | android))]:
        if diff:
            print(' ', key, len(diff), sorted(diff))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='check the totals in docs/19-android.md')
    args = parser.parse_args()
    linux = pinned(Elf(str(LINUX)), '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187')
    android = pinned(Elf(str(ANDROID)), '8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df')
    pe = pinned(win_names.PE(DEFAULT_DLL), ORIGINAL_SHA256)
    relocs = {slot for kind, slot in pe.relocs() if kind == 10}  # IMAGE_REL_BASED_DIR64
    locations = win_names.find_locations(pe, verbose=False)
    triples = [sites(linux.locations()), sites(android.locations()),
               sites({k: v for k, v in locations.items() if k in relocs})]
    show('Location(file,line,col)', *triples)
    literals = [{m.group().decode() for m in re.finditer(rb'src/\w+\.rs:\d+', image.data)}
                for image in (linux, android, pe)]
    show('file:line text', *literals)
    with (ROOT / 'docs/coverage-matrix.tsv').open(encoding='utf-8') as source:
        rows = csv.DictReader((s for s in source if not s.startswith('#')), delimiter='\t')
        modules = {r['module'].removesuffix('.rs') for r in rows}
    extra = {mod for names in win_names.named_functions(pe, verbose=False).values()
             for mod, _, _ in win_names.logical_names(names)
             if mod.startswith(('room_server_', 'server_broker_')) and mod not in modules}
    print('PE broker modules outside the Android module list', sorted(extra))
    coff = pe.nsym * 18 + struct.unpack_from('<I', pe.data, pe.ptrsym + pe.nsym * 18)[0]
    sizes = pe.nsym, coff, pe.sec('.text')['vsize'], len(pe.pdata_funcs())
    print('COFF entries, COFF with strings (bytes), .text (bytes), unwind entries', sizes)
    if args.check:
        l, a, w = triples
        x, y, z = literals
        if not (l == a and (len(l), len(w), len(l & w)) == (2035, 2051, 2034)
                and x == y and x < z and (len(x), len(z)) == (57, 67)
                and sizes == (147444, 14186685, 21713080, 48853)
                and len(modules) == 82 and extra == {
                    'room_server_room_provider', 'server_broker_http_handler',
                    'server_broker_provider_connection', 'server_broker_room_provider_handler',
                    'server_broker_room_request_handler'}):
            raise SystemExit('source-site comparison changed, review docs/19-android.md')


if __name__ == '__main__':
    main()
