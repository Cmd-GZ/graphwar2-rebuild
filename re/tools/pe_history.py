"""Check Windows scan windows against GNU objdump and the pinned desktop DLLs."""

from collections import Counter, defaultdict
from hashlib import sha256
import os
import re
import subprocess

from desktop_history import RUST, release_path, releases
from three_way_match import Pe, owner_of, pe_universe


def objdump(path, flag):
    return subprocess.check_output(
        ["objdump", flag, str(path)], env={**os.environ, "LC_ALL": "C"}
    ).decode("ascii", "replace")


def tables(path):
    text = re.search(
        r"^\s*(\d+) \.text\s+([0-9a-f]+)\s+([0-9a-f]+)", objdump(path, "-h"), re.M
    )
    if not text:
        raise ValueError("missing .text")
    index, size, base = int(text[1]) + 1, int(text[2], 16), int(text[3], 16)
    pdata = objdump(path, "-p").partition(
        "The Function Table (interpreted .pdata section contents)"
    )[2]
    entries = re.findall(
        r"^ [0-9a-f]+:\s+([0-9a-f]+) ([0-9a-f]+) ([0-9a-f]+)$",
        pdata.partition("Dump of .xdata")[0],
        re.M,
    )
    ranges = sorted(tuple(int(x, 16) for x in row) for row in entries)
    symbols = defaultdict(list)
    for offset, name in re.findall(
        rf"^\[ *\d+\]\(sec +{index}\)\(fl 0x[0-9a-f]+\)\(ty +20\)"
        r"\(scl +\d+\) \(nx \d+\) 0x([0-9a-f]+) (.*)$",
        objdump(path, "-t"),
        re.M,
    ):
        symbols[base + int(offset, 16)].append(name)
    if not ranges or not symbols:
        raise ValueError("missing objdump function table or COFF symbols")
    return base, base + size, ranges, symbols


def verify(tag, row):
    path = release_path(row, RUST)
    if sha256(path.read_bytes()).hexdigest() != row["rust_sha256"]:
        raise ValueError((tag, "Rust library digest"))
    lo, hi, ranges, symbols = tables(path)
    pe = Pe(str(path))
    text = pe.sec[".text"]
    if (lo, hi - lo) != (text["addr"], text["vsize"]) or ranges != pe.pdata():
        raise ValueError((tag, "section or runtime function table"))
    ordered = pe.coff_symbols()
    raw = Counter((a, name) for name, a, func in ordered if func)
    if raw != Counter((a, name) for a, names in symbols.items() for name in names):
        raise ValueError((tag, "COFF addresses or aliases"))

    # Independent interval walk. Only recorded ranges can own interior symbols.
    ends = {a: b for a, b, _ in ranges}
    by_start = defaultdict(list)
    i = 0
    for va in sorted(symbols):
        while i < len(ranges) and ranges[i][1] <= va:
            i += 1
        owner = ranges[i][0] if i < len(ranges) and ranges[i][0] <= va else va
        by_start[owner].extend(symbols[va])
    starts = sorted(ends.keys() | by_start.keys())
    u = pe_universe(pe)
    if list(u) != starts:
        raise ValueError((tag, "missing or extra function starts"))
    for a, following in zip(starts, starts[1:] + [hi]):
        end = ends.get(a, following)
        if u[a] != dict(va=a, end=end, name=sorted(by_start[a])):
            raise ValueError((tag, hex(a), "names or end"))
        if not lo <= a < end <= following or owner_of(starts, u, end) == a:
            raise ValueError((tag, hex(a), "non-exclusive or overlapping end"))
        if any(owner_of(starts, u, va) != a for va in (a, end - 1)):
            raise ValueError((tag, hex(a), "owner"))
    pe.coff_symbols = lambda: reversed(ordered)
    if pe_universe(pe) != u:
        raise ValueError((tag, "depends on COFF order"))
    return len(ends), len(symbols), len(starts) - len(ends), len(starts)


def main():
    print("build\tpdata\tcoff_starts\tcoff_only\tuniverse")
    for tag, row in releases().items():
        if row["os"] == "windows":
            print(tag, *verify(tag, row), sep="\t")


if __name__ == "__main__":
    main()
