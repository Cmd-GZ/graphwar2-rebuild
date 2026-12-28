#!/usr/bin/env python3
"""Read ARM64 ELFs, cross-check loaded code and compare two math backends for F1-F7."""

import argparse
import csv
from collections import Counter
from hashlib import sha256
from pathlib import Path
import struct
import subprocess

from unicorn import UC_HOOK_CODE
import crossarch_emu as ce
import crossarch_funcs as cf
import waydroid_libm as wd

TARGETS = ("evaluate_token", "evaluate_recursive", "calculate_function")
MATH = {"sin", "cos", "tan", "exp", "log", "log10", "pow"}
SIZES = [24, 18, 25, 18, 18, 18, 18]
INPUTS_SHA = "34e1ca52f9c25e660017f8c31edf1413a4b912803966e5ece6a0346061d4e21d"


def sha(blob):
    return sha256(blob).hexdigest()


def check(ok, *description):
    if not ok:
        raise ValueError(description)


def image(path, original=False, *, label=None):
    m = ce.A64(path)
    if original:
        check(sha(m.data) == wd.GAME, "reference")
    symbols = subprocess.check_output(["nm", "-nSC", "--defined-only", path], text=True)
    check(Path(path).read_bytes() == m.data, "file changed")
    entry = {}
    m.target_names = {}
    for s in symbols.splitlines():
        row = s.split(maxsplit=3)
        if len(row) != 4 or row[2] not in ("t", "T"):
            continue
        name = row[-1].rsplit("::", 1)[-1]
        if name in TARGETS:
            owner = (
                "GraphwarShotCalculator"
                if name == "calculate_function"
                else "MathFunction"
            )
            if row[-1].endswith((f"::{owner}::{name}", f"::{owner}>::{name}")):
                check(name not in entry, "multiple", name)
                entry[name] = tuple(int(v, 16) for v in row[:2])
                m.target_names[name] = row[-1]
    check(entry.keys() == set(TARGETS), "symbols", entry)
    if original:
        check(
            [entry[k][0] for k in TARGETS] == [0x44520C, 0x4452D4, 0x3B5374],
            "reference sites",
        )
    imports = sorted(set(m.imports.values()) & ce.MATH_IMPORTS)
    check(MATH <= set(imports), "imports", imports)
    (phoff,) = struct.unpack_from("<Q", m.data, 0x20)
    entsize, n = struct.unpack_from("<HH", m.data, 0x36)
    for ph in m.phdrs:
        (ph["align"],) = [
            struct.unpack_from("<Q", m.data, offset + 48)[0]
            for offset in range(phoff, phoff + n * entsize, entsize)
            if struct.unpack_from("<I", m.data, offset)[0] == 1
            and struct.unpack_from("<Q", m.data, offset + 16)[0] == ph["va"]
        ]
    m.label = path if label is None else label
    print(
        m.label,
        sha(m.data),
        "align",
        sorted({p["align"] for p in m.phdrs}),
        "libm",
        imports,
    )
    print(
        "  symbols",
        {k: (hex(v), n, sha(m.rd(v, n))[:12]) for k, (v, n) in entry.items()},
    )
    m.entry = entry
    m.math_trace = []
    m.tracing = False

    def record(u, pc, n, data):
        key = m.imports.get(pc)
        if key not in ce.MATH_IMPORTS or not m.tracing:
            return
        check(key in MATH, "unplanned import", key)
        reg = ce.a64c.UC_ARM64_REG_Q0
        m.math_trace.append(
            (
                key,
                *(
                    u.reg_read(reg + i) & ((1 << 64) - 1)
                    for i in range(2 if key == "pow" else 1)
                ),
            )
        )

    m.uc.hook_add(UC_HOOK_CODE, record, begin=ce.TRAP, end=ce.TRAP + ce.TRAP_SZ - 1)
    return m


def allocated_sections(vm):
    return {h["name"]: h for h in vm.secs if h["flags"] & 2}


def compare_layout(label, a, b):
    def data(m, h):
        return None if h["type"] == 8 else m.data[h["off"] : h["off"] + h["size"]]

    ix, iy = map(allocated_sections, (a, b))
    check(ix == iy and ".text" in ix, "ELF allocated section layout")
    for key in ix:
        check(data(a, ix[key]) == data(b, iy[key]), "different allocated section", key)
    check(a.phdrs == b.phdrs and len(a.phdrs) == 4, "PT_LOAD layout")
    for p in a.phdrs:
        off, n = p["off"], p["filesz"]
        # ELF section table placement in the ELF header can differ when symbols move.
        sa, sb = (vm.data[off : off + n] for vm in (a, b))
        if sa != sb:
            changes = [i for i, (x, y) in enumerate(zip(sa, sb)) if x != y]
            check(
                off == 0 and all(40 <= i < 48 for i in changes),
                "other LOAD differences",
                changes[:8],
            )
            print(label, "e_shoff differs at", changes)
    check(a.entry == b.entry, "symbol addresses")
    changes = sorted(
        k
        for k in set(a.secmap) | set(b.secmap)
        if k not in a.secmap
        or k not in b.secmap
        or data(a, a.secmap[k]) != data(b, b.secmap[k])
    )
    text = data(a, ix[".text"])
    print(
        label,
        "allocated sections",
        len(ix),
        ".text",
        len(text),
        sha(text),
        "other section differences",
        changes,
    )
    return len(text)


def install_sample(vms):
    original = vms[0]
    wd.load_libm(original, wd.SAMPLE if wd.SAMPLE.exists() else wd.SYSTEM)
    pages = [
        (a, b, f)
        for a, b, f in original.uc.mem_regions()
        if wd.BASE <= a and b < wd.BASE + 0x100000
    ]
    check(len(pages) == 4, "libm maps")
    for m in vms[1:]:
        # Transfer the exact verified image, after relocation. No writable state is shared.
        for a, b, f in pages:
            m.uc.mem_map(a, b + 1 - a, f)
            m.wr(a, original.rd(a, b + 1 - a))
            check(m.rd(a, b + 1 - a) == original.rd(a, b + 1 - a), "sample copy")
        m.native_imports = original.native_imports.copy()
        m.uc.reg_write(ce.a64c.UC_ARM64_REG_TPIDR_EL0, m.alloc(256))
        check(
            set(m.imports.values()) & ce.MATH_IMPORTS <= m.native_imports.keys(),
            "math mapping",
        )
    for m in vms:
        m.tracing = False
        wd.check_abi(m)


def run(m, row, path):
    key, tokens, x, y, z, *flags = row
    params = [cf.parse_tokens(tokens), *map(ce.unhexb, (x, y, z))]
    m.tracing = True
    m.math_trace.clear()
    m.call_counts.clear()
    if not path:
        result, used = m.eval_tokens(*params, addr=m.entry["evaluate_recursive"][0])
        out = bytes.fromhex(result)
        check(0 < used <= len(params[0]), key, "token count", used, len(params[0]))
    else:
        vector = m.path(
            *params, *map(int, flags), addr=m.entry["calculate_function"][0]
        )
        out = b"".join(struct.pack("<dd", x, y) for x, y in vector)
        used = len(vector)
        check(used > 0, key, "empty path")
    hits = Counter(r[0] for r in m.math_trace)
    check(
        hits == {k: n for k, n in m.call_counts.items() if k in ce.MATH_IMPORTS},
        "missing math trace",
        key,
    )
    return out, used, tuple(m.math_trace)


def validate(ref, actual):
    check(ref[0] == actual[0], "result bytes")
    check(ref[1] == actual[1], "consumption/point count")
    check(ref[2] == actual[2], "call names/order/operands")


def negatives(row):
    raw, n, taps = row
    first = taps[0]
    for control in [
        (bytes([raw[0] ^ 1]) + raw[1:], n, taps),
        (raw, n - 1, taps),
        (raw, n, taps[1:]),
        (raw, n, (("changed", *first[1:]), *taps[1:])),
        (raw, n, ((first[0], first[1] ^ 1, *first[2:]), *taps[1:])),
    ]:
        try:
            validate(row, control)
        except ValueError:
            continue
        raise ValueError("negative control accepted")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--pair",
        action="append",
        required=True,
        type=Path,
        nargs=2,
        metavar=("OLD", "NEW"),
    )
    p.add_argument(
        "--other-target",
        type=Path,
        help="independently built copy of the final pair's new player, using a different target path",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    paths = [Path(ce.SO_ANDROID), *(path for pair in args.pair for path in pair)]
    if args.other_target is not None:
        paths.append(args.other_target)
    for i, path in enumerate(paths):
        if not path.is_file() or any(path.samefile(other) for other in paths[:i]):
            p.error(f"require distinct input files, got {path}")
    vms = [image(ce.SO_ANDROID, original=True)]
    for old, new in args.pair:
        a, b = image(old), image(new)
        compare_layout(old.parent.name, a, b)
        vms += [a, b]
    if args.other_target is not None:
        other = image(args.other_target)
        fixed = vms[-1]
        check(other.entry == fixed.entry, "independent image symbols")
        for name, (va, n) in other.entry.items():
            check(other.rd(va, n) == fixed.rd(va, n), "independent image code", name)

        sections = allocated_sections(other)
        check(sections == allocated_sections(fixed), "independent section layout")
        diffs = {}
        for name, section in sections.items():
            if section["type"] != 8:
                start, n = section["off"], section["size"]
                count = sum(
                    x != y
                    for x, y in zip(
                        other.data[start : start + n], fixed.data[start : start + n]
                    )
                )
                if count:
                    diffs[name] = count
        print(
            "Independent target, three observed functions identical, allocated section byte differences",
            diffs,
        )
        if args.negative and diffs:
            try:
                compare_layout("negative", fixed, other)
            except ValueError as exc:
                print("Rejected independent image as whole-section candidate", exc)
            else:
                raise ValueError("whole-section control unexpectedly accepted")
        vms.append(other)
    compare_functions(vms, args.negative)


def compare_functions(vms, negative):
    """Compare each candidate to the original within each math backend."""
    check(len(vms) > 1 and sha(vms[0].data) == wd.GAME, "reference and candidate")
    inputs = cf.load_inputs()
    check(sha(Path(cf.PLAN).read_bytes()) == INPUTS_SHA, "input file drift")
    check([len(inputs[f"F{i}"]) for i in range(1, 8)] == SIZES, "input matrix")
    frozen = {
        (row[0], row[2]): (bytes.fromhex(row[6]), int(row[7].split("ntok=")[-1]))
        for row in [line.split("\t") for line in Path(cf.OUT).read_text().splitlines()]
        if len(row) == 9
        and row[1] == "eval"
        and row[0] in ("F1", "F2", "F3", "F4", "F5")
    }
    check(len(frozen) == 103, "scalar fixtures")
    corpus = {}
    with wd.OUT.open() as data:
        for entry in csv.DictReader(
            (line for line in data if not line.startswith("#")), delimiter="\t"
        ):
            if entry["group"] in {f"F{i}" for i in range(1, 8)}:
                key = entry["group"], entry["case"]
                check(key not in corpus, "duplicate fixture", key)
                corpus[key] = entry
    check(len(corpus) == sum(SIZES), "two-libm fixtures")
    reference = {}
    controls = 0
    for backend in ("host", "waydroid"):
        if backend == "waydroid":
            install_sample(vms)
        total = Counter()
        for i in range(1, 8):
            kind = f"F{i}"
            paths = i in (6, 7)
            hits = Counter()
            points, different = 0, []
            rows = []
            for row in inputs[kind]:
                key = kind, row[0]
                want = run(vms[0], row, paths)
                ledger = corpus[key]
                col = "baseline" if backend == "host" else "sample"
                counts = Counter(t[0] for t in want[2])
                count_text = (
                    ",".join(f"{k}={v}" for k, v in sorted(counts.items())) or "-"
                )
                check(count_text == ledger[col + "_calls"], "fixture call counts", key)
                normalized = (
                    cf.points_bytes(struct.iter_unpack("<dd", want[0]))
                    if paths
                    else want[0].hex()
                )
                check(
                    sha(normalized.encode()) == ledger[col + "_sha256"],
                    "fixture bytes",
                    key,
                )
                check(
                    ("n=" if paths else "ntok=") + str(want[1])
                    == ledger[col + "_extra"],
                    "fixture count",
                    key,
                )
                for vm in vms[1:]:
                    got = run(vm, row, paths)
                    if want != got:
                        print("DIFF", vm.label, backend, key)
                    validate(want, got)
                if negative and i in (3, 7) and want[2] and not hits:
                    negatives(want)
                    controls += 5
                hits.update(t[0] for t in want[2])
                if paths:
                    points += want[1]
                if backend == "host":
                    check(key not in reference, "duplicate case", key)
                    if not paths:
                        check(
                            want[:2] == frozen[key],
                            "fixture drift",
                            key,
                            want[:2],
                            frozen[key],
                        )
                    reference[key] = want[:2]
                elif reference[key] != want[:2]:
                    different.append(key[1])
                rows.append(want[0])
            total.update(hits)
            print(
                backend,
                kind,
                len(rows),
                "points",
                points,
                "math",
                dict(hits),
                "output hash",
                sha(b"".join(rows))[:16],
                "changed vs host",
                different,
                flush=True,
            )
        check(set(total) == MATH, "coverage", total)
        print(backend, "total", sum(total.values()), dict(total))
    if negative:
        check(controls == 20, "negative controls")
    print(
        "PASS",
        len(vms),
        "ARM64 images",
        sum(SIZES),
        "rows per backend; rejected",
        controls,
    )


if __name__ == "__main__":
    main()
