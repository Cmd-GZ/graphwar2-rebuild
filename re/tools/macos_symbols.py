#!/usr/bin/env python3
"""Index both Rust v0 symbol tables from the original universal macOS library.

Use --find REGEX to include generic instantiations owned by other crates.
The checked TSV is restricted to graphwarrust paths and impls. Numbers are
Mach-O virtual addresses in each slice, never offsets into the universal file.
"""
import argparse
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import re
import struct
import subprocess

from itch_reference import DYLIB, MAC, ROOT, expected, fingerprint, require

TABLE = ROOT / "fixtures/macos_symbols.tsv"
CPU = {"x86_64": 0x01000007, "arm64": 0x0100000C}


def slices(path=MAC / DYLIB):
    blob = path.read_bytes()
    require(fingerprint(blob) == expected("macos")[DYLIB], "unexpected macOS Rust library")
    return fat_slices(blob)


def fat_slices(blob):
    """Read the two slices of a verified universal dylib."""
    require(struct.unpack_from(">II", blob) == (0xCAFEBABE, 2), "expected universal binary")
    result = {}
    for i in range(2):
        cpu, _, offset, size, align = struct.unpack_from(">5I", blob, 8 + 20 * i)
        data = blob[offset:offset + size]
        require(offset % (1 << align) == 0 and len(data) == size, "invalid fat slice")
        require(struct.unpack_from("<II", data) == (0xFEEDFACF, cpu), "slice CPU differs")
        result[cpu] = data
    require(result.keys() == set(CPU.values()), "unexpected slice list")
    return {name: result[cpu] for name, cpu in CPU.items()}


def demangle(symbols):
    # Mach-O adds one underscore to the Rust symbol. Keep closure indices,
    # type arguments and trait paths. Only remove crate disambiguators.
    raw = "\n".join(symbols) + "\n"
    decoded = subprocess.run(["c++filt", "--format", "rust"], input=raw, text=True,
                             stdout=subprocess.PIPE, check=True).stdout.splitlines()
    # An instantiating crate in the raw suffix can disappear in demangled
    # third-party symbols. Do not count those as project methods.
    require(len(decoded) == len(symbols) and not any(s.startswith("_R") for s in decoded)
            and any("graphwarrust[" in s for s in decoded),
            "need GNU c++filt with Rust v0 demangling")
    return [normalize_path(s) for s in decoded]


def normalize_path(path):
    # Older v0 symbols can print without leading zeroes, e.g. core[318a34b566a36fe].
    # Keep array bounds and any bracketed text outside the path segment.
    return re.sub(r"(?<=\w)\[[0-9a-f]{1,16}\](?=::)", "", path)


class Mach:
    def __init__(self, arch, data, *, extra_crates=()):
        self.arch, self.data = arch, data
        symtab = starts = text = None
        count, size = struct.unpack_from("<II", data, 16)
        pos = 32
        for _ in range(count):
            cmd, width = struct.unpack_from("<II", data, pos)
            if cmd == 0x19 and data[pos + 8:pos + 15] == b"__TEXT\0":  # LC_SEGMENT_64
                vm, _, off, n = struct.unpack_from("<4Q", data, pos + 24)
                require(vm == off == 0, "nonzero __TEXT mapping")
                text = n
            elif cmd == 2:  # LC_SYMTAB
                symtab = struct.unpack_from("<4I", data, pos + 8)
            elif cmd == 0x26:  # LC_FUNCTION_STARTS
                off, n = struct.unpack_from("<II", data, pos + 8)
                starts = data[off:off + n]
            pos += width
        require(pos == 32 + size and text and starts and symtab, "missing Mach-O metadata")
        self.starts = list(function_starts(starts))
        require(self.starts and self.starts[-1] < text, "function outside __TEXT")
        off, count, strings, size = symtab
        raw, addresses = [], []
        for i in range(count):
            index, kind, section, _, address = struct.unpack_from("<IBBHQ", data, off + i * 16)
            # N_SECT in the first (__TEXT,__text) section, both local and external.
            if kind & 0xEE != 0x0E or section != 1:
                continue
            start = strings + index
            name = data[start:data.index(b"\0", start, strings + size)]
            if name.startswith(b"__R") and (b"graphwarrust" in name or any(c in name for c in extra_crates)):
                raw.append(name[1:].decode("ascii"))
                addresses.append(address)
        require(addresses and not set(addresses).difference(self.starts), "symbol without a start")
        self.names = defaultdict(set)
        self.symbol_count = len(raw)
        for symbol, address in zip(demangle(raw), addresses):
            self.names[symbol].add(address)

    def one(self, symbol):
        addresses = self.names.get(symbol, set())
        require(len(addresses) == 1, f"{self.arch}: expected one {symbol}, got {len(addresses)}")
        return next(iter(addresses))

    def span(self, address):
        # Upper bound only. LC_FUNCTION_STARTS doesn't delimit padding.
        return self.data[address:self.starts[bisect_right(self.starts, address)]]


def function_starts(stream):
    address = value = shift = 0
    for i, byte in enumerate(stream):
        value |= (byte & 127) << shift
        if byte & 128:
            shift += 7
            continue
        if not value:
            require(not any(stream[i:]), "nonzero function-start padding")
            return
        address += value
        yield address
        value = shift = 0
    raise ValueError("unterminated LC_FUNCTION_STARTS")


def images(path=MAC / DYLIB):
    return {arch: Mach(arch, buf) for arch, buf in slices(path).items()}


def render(machs, pattern=None):
    def column(addresses):
        return ",".join(hex(x) for x in sorted(addresses)) or "—"

    names = sorted(set().union(*(m.names for m in machs.values())))
    result = ["x86_64\tarm64\tsymbol"]
    for name in names:
        if pattern is None:
            if not name.startswith(("graphwarrust::", "<graphwarrust::")):
                continue
        elif not pattern.search(name):
            continue
        result.append("\t".join([column(m.names.get(name, ())) for m in machs.values()] + [name]))
    return "\n".join(result) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--find", type=re.compile)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    machs = images()
    table = render(machs, args.find)
    if args.find is not None:
        print(table, end="")
        return
    sets = []
    for arch, mach in machs.items():
        own = {s for s in mach.names if s.startswith(("graphwarrust::", "<graphwarrust::"))}
        sets.append(own)
        print(f"{arch}: {len(mach.starts)} starts, {mach.symbol_count} v0 symbols containing "
              f"graphwarrust, {len(own)} distinct graphwarrust paths "
              f"at {len(set.union(*(mach.names[s] for s in own)))} starts")
    print(f"Shared: {len(set.intersection(*sets))}. Union: {len(set.union(*sets))}.")
    if args.write:
        TABLE.write_bytes(table.encode())
    else:
        require(table.encode() == TABLE.read_bytes(), f"{TABLE} differs")


if __name__ == "__main__":
    main()
