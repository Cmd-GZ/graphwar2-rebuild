"""Pair two C-41 builds. Inspect code and four resolved log templates in H.

Only the address fields of these four proven template loads may differ.
This does not compare the rest of .text, whole-program semantics or stdout.
The CLI needs the same ELF tools as pending_boundaries. Decoder tests do not.
"""

import argparse
from collections import Counter
from pathlib import Path
from struct import unpack_from
import subprocess

from pending_manifest import check_base, check_group, check_series


FORMAT = "alloc::fmt::format::format_inner"
PRINT = "std::io::stdio::_print"
SITES = (("display", FORMAT), ("465", PRINT), ("body", FORMAT), ("129", PRINT))
TEMPLATES = {
    "display": b"\xc0\x00",
    "body": b')Server event handler can\'t handle event "\xc0\x02".\x00',
    **{
        line: b"\x01[\xc0-] src/graphwar_remote_event_handler.rs:"
        + line.encode()
        + b" - \xc0\x01\n\x00"
        for line in ("465", "129")
    },
}


def products(root):
    from pending_boundaries import SAMPLES

    check_base(root)
    ctrl = {Path(row[0]).name for row in SAMPLES.values() if row[0].startswith("ctrl/")}
    files = {}
    for prefix in ("", "legacy/", "ctrl/"):
        group = root / prefix
        inventory = (
            check_group(group, ctrl) if prefix == "ctrl/" else check_series(group)
        )
        files.update({prefix + name: digest for name, digest in inventory.items()})
    assert len(files) == 57
    outputs = {k: v for k, v in files.items() if k.endswith(".so")}
    assert len(outputs) == 35 and len(set(outputs.values())) == 25
    assert len({v[:12] for v in outputs.values()}) == 25, "prefix collision"
    return outputs, set(files.items()) - set(outputs.items())


def fields(data):
    from crossarch_emu import elf_sections

    [section] = [s for s in elf_sections(data) if s["name"] == ".rodata"]
    start, size = section["off"], section["size"]
    assert section["type"] == 1 and section["flags"] & 7 == 2
    assert 0 < start < start + size <= len(data)
    return section["va"], data[start : start + size]


def sinks(path):
    symbols = subprocess.check_output(["nm", "-nSC", "--defined-only", path], text=True)
    result = {}
    for row in symbols.splitlines():
        parts = row.split(maxsplit=3)
        if len(parts) == 4 and parts[2] in ("t", "T") and parts[3] in (FORMAT, PRINT):
            address = int(parts[0], 16)
            assert address not in result and parts[3] not in result.values()
            result[address] = parts[3]
    assert set(result.values()) == {FORMAT, PRINT}, path
    return result


def signed(field, bits):
    sign = 1 << (bits - 1)
    return (field ^ sign) - sign


def operand(pc, raw, index, ro, key):
    """Decode adjacent ADRP x0, page and unshifted ADD x0, x0, #lo12."""
    page, add = unpack_from("<II", raw, index)
    assert (page & 0x9F00001F) == 0x90000000, hex(pc)
    assert (add & 0xFFC003FF) == 0x91000000, hex(pc + 4)
    delta = ((page >> 29) & 3) | (((page >> 5) & 0x7FFFF) << 2)
    target = (pc & ~4095) + signed(delta, 21) * 4096 + ((add >> 10) & 4095)
    base, data = ro
    assert 0 <= target - base < len(data) and data.startswith(
        TEMPLATES[key], target - base
    ), (hex(pc), key, hex(target))
    return target


def log_sites(start, raw, targets):
    """Find the four BLs first. A string prefix alone does not identify a log."""
    calls = []
    entries = set()
    for pos in range(0, len(raw), 4):
        (word,) = unpack_from("<I", raw, pos)
        if word & 0x7C000000 == 0x14000000:  # B, BL
            dest = pos + 4 * signed(word & 0x03FFFFFF, 26)
            if word >> 31 and start + dest in targets:
                calls.append((pos, targets[start + dest]))
        elif word & 0xFF000000 == 0x54000000 or word & 0x7E000000 == 0x34000000:
            dest = pos + 4 * signed((word >> 5) & 0x7FFFF, 19)  # B.cond, CBZ/NZ
        elif word & 0x7E000000 == 0x36000000:  # TBZ/NZ
            dest = pos + 4 * signed((word >> 5) & 0x3FFF, 14)
        else:
            continue
        entries.add(dest)
    assert [name for _, name in calls] == [name for _, name in SITES], calls
    sites = {}
    for (call, _), (key, name) in zip(calls, SITES, strict=True):
        index = call - (20 if name == FORMAT else 12)
        # A direct branch may not bypass any part of the setup before the call.
        assert index >= 0 and entries.isdisjoint(range(index + 4, call + 1, 4)), hex(
            start + index
        )
        # Only frame/stack address formation may intervene before the BL.
        regs = set()
        for pos in range(index + 8, call, 4):
            (word,) = unpack_from("<I", raw, pos)
            assert word & 0xFFC003E0 in (0x910003E0, 0xD10003A0), hex(start + pos)
            if word & 31 == 1:
                # Odd X1 selects the direct-length path and skips template decoding.
                assert not word & (1 << 10), hex(start + pos)
            regs.add(word & 31)
        if name == FORMAT:
            assert regs in ({1, 8, 19}, {1, 8, 20})
        else:
            assert regs == {1}
        sites[index] = key
    assert len(sites) == 4
    return sites


def handler(start, a, b, ro, targets):
    assert len(a) == len(b) and not len(a) % 4
    changed = [i for i in range(0, len(a), 4) if a[i : i + 4] != b[i : i + 4]]
    sites = log_sites(start, a, targets)
    assert sites == log_sites(start, b, targets)
    pairs = {}
    for j, key in sites.items():
        vp = operand(start + j, a, j, ro[0], key)
        vq = operand(start + j, b, j, ro[1], key)
        if vp != vq:
            if key == "body":
                # Some single-CGU and four-CGU builds also move the inner format.
                # Require the entire terminated body at one unambiguous address.
                for base, data in ro:
                    assert data.find(TEMPLATES[key]) == data.rfind(TEMPLATES[key]), (
                        "ambiguous event format",
                        hex(start + j),
                        hex(base),
                    )
            pairs[j] = f"{key}@{start + j:x}:{vp:x}>{vq:x}"
    for i in changed:
        assert i in pairs or i - 4 in pairs, hex(start + i)
    return changed, pairs


def first_offset(a, b):
    if a == b:
        return "-"
    return next(
        (i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b))
    )


def compare(x, y, name):
    from pending_boundaries import SAMPLES, image, methods, relevant

    m, n = image(x), image(y)
    default = "96b" if name.startswith("legacy/") else "99c"
    [profile] = [r for r in SAMPLES.values() if r[0] == name] or [SAMPLES[default]]
    _, rust, ndk, style, *level = profile
    revision = {"r27c": "12479018", "r27-beta2": "11902837"}[ndk]
    assert m[2] == (level[0] if level else 24, rust, ndk, revision), name
    left, right = methods(x), methods(y)
    assert m[0] == n[0] and len(m[1]) == len(n[1]) and m[2] == n[2], name
    assert left[1] == right[1] == style, name
    bounds = relevant(left[0])
    assert set("HQTSAPFE") <= bounds.keys() and bounds == relevant(right[0]), name
    raw = [p.read_bytes() for p in (x, y)]
    result = Counter(elf=1, bounds=len(bounds))
    whole = first_offset(*raw)
    word = first_offset(m[1], n[1])
    if whole != "-":
        result["elf_different"] += 1
    if word != "-":
        result["text_different"] += 1
        word = hex(m[0] + (word // 4) * 4)
    changed, pairs, span = [], {}, []
    for k, r in bounds.items():
        i, j = r.start - m[0], r.stop - m[0]
        assert 0 <= i < j <= len(m[1]) and i % 4 == j % 4 == 0
        a, b = m[1][i:j], n[1][i:j]
        span.append(k + f"@{r.start:x}+{j - i}")
        if k == "H":
            targets = sinks(x)
            assert targets == sinks(y), name
            changed, pairs = handler(r.start, a, b, tuple(map(fields, raw)), targets)
        if a == b:
            result["raw_methods"] += 1
            continue
        assert k == "H", (name, k, hex(r.start + first_offset(a, b)))
        result["H_different"] += 1
        result["pairs"] += len(pairs)
        result["words"] += len(changed)
        for pair in pairs.values():
            result[pair.split("@")[0]] += 1
    print(
        "pair",
        name,
        whole,
        word,
        " ".join(span),
        " ".join(f"{bounds['H'].start + i:x}" for i in changed),
        " ".join(pairs.values()),
        sep="\t",
    )
    return result


def summarize(first, second):
    if not __debug__:
        raise RuntimeError("assertions required")
    assert not first.samefile(second)
    a, log_a = products(first)
    b, log_b = products(second)
    assert a.keys() == b.keys()

    def physical(root, paths):
        stats = ((root / name).stat() for name in paths)
        return {(s.st_dev, s.st_ino) for s in stats}

    assert physical(first, a).isdisjoint(physical(second, b)), (
        "same physical library in both runs"
    )
    print(f"inventory outputs=35 logs=22 logs_byte_equal={len(log_a & log_b)}")
    pairs = {}
    all_files = Counter()
    unique = Counter()
    for name in sorted(a):
        pair = a[name], b[name]
        if pair not in pairs:
            result = compare(first / name, second / name, name)
            pairs[pair] = result
            unique += result
        all_files += pairs[pair]
    assert len(pairs) == 25, "aliased files changed groups"
    assert unique["bounds"] == 222 and all_files["bounds"] == 312
    print("unique", dict(unique))
    print("including_aliases", dict(all_files))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--first", type=Path, required=True)
    parser.add_argument("--second", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    summarize(args.first, args.second)
