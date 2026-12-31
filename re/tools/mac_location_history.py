"""Verify physical desktop Mac Rust location rows against an independent file scan."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from struct import unpack_from
from desktop_history_vm import (
    Image,
    location_rows,
    source_locations,
    read_location,
    machine,
    load_segments,
    RUST,
    releases,
    release_path,
    mac_inputs,
)
from itch_reference import require, REPO_ROOT
from desktop_effect_history import LOC, NAMES
from pending_fire_history import CLIENT_FILE, manager_conflict
from submission_dispatch import expected_locations
from opening_history import FNAME, anchor as opening_anchor
from queue_publication import rebase as apply_rebases


def commands(buf):
    count, total = unpack_from("<II", buf, 16)
    pos = 32
    for _ in range(count):
        cmd, size = unpack_from("<II", buf, pos)
        require(size >= 8 and pos + size <= len(buf), "load command bounds")
        yield cmd, buf[pos : pos + size]
        pos += size
    require(pos == 32 + total, "load command sizes")


def walk(data, payload):
    def read(fmt, position):
        return unpack_from("<" + fmt, data, position)

    table, n = unpack_from("<II", payload, 8)
    require(table + n <= len(data) and read("I", table) == (0,), "invalid fixup header")
    segments = [unpack_from("<4Q", s, 24) for cmd, s in commands(data) if cmd == 0x19]
    starts = table + read("I", table + 4)[0]
    count = read("I", starts)[0]
    require(len(segments) == count, "segment count")
    rows = {}
    for j, (va, size, offset, length) in enumerate(segments):
        rel = read("I", starts + 4 + 4 * j)[0]
        if rel == 0:
            continue
        section = starts + rel
        size, page, fmt, base, _, pages = read("IHHQIH", section)
        require(
            fmt == 6
            and va == base
            and 22 + 2 * pages <= size
            and section + size <= table + n,
            "unsupported chain format",
        )
        for k in range(pages):
            cur = read("H", section + 22 + 2 * k)[0]
            if cur == 65535:
                continue
            while True:
                pos = k * page + cur
                require(cur + 8 <= page and pos + 8 <= length, "unexpected fixup")
                raw = read("Q", offset + pos)[0]
                if raw >> 63 == 0:
                    require(
                        va + pos not in rows and raw >> 44 & 0x7F == 0,
                        ("duplicate or reserved bits", hex(va + pos), hex(raw)),
                    )
                    rows[va + pos] = (
                        raw,
                        (raw & ((1 << 36) - 1)) | (((raw >> 36) & 255) << 56),
                    )
                step = raw >> 51 & 4095
                if not step:
                    break
                cur += 4 * step
    return rows


def direct_calls(img, records):
    slots = {key[:3]: key[3] for key in records}
    anchors = [
        (CLIENT_FILE, r, c) for r, c in expected_locations(610 if img.early else 612)
    ]
    anchors.extend(manager_conflict(kind, img.early) for kind in ("game", "queue"))
    anchors.extend(
        (f"src/{NAMES[k][0]}.rs".encode(), r, c) for k, (_, r, c) in LOC.items()
    )
    require(len(anchors) == 9 and len(set(anchors)) == 8, "direct anchors")
    for anchor in anchors:
        ptr, n, r, c = read_location(img, slots[anchor])
        require(
            (bytes(img.vm.mem_read(ptr, n)), r, c) == anchor, "direct source reference"
        )
    return len(anchors)


def file_scan(img, files):
    ranges = [(lo, hi + 1) for lo, hi, _ in img.vm.mem_regions()]
    for slot, rebase in img.mac_file_slots.items():
        raw, size, row, col = unpack_from("<QQII", img.vm.mem_read(slot, 24))
        if size not in files:
            continue
        target = raw if rebase is None else rebase[1]
        if rebase is not None:
            require(rebase[0] == raw, ("changed raw", img.tag, slot))
        # The target might be any local global. Only matching raw file names are candidates.
        if not any(a <= target and target + size <= b for a, b in ranges):
            continue
        f = bytes(img.vm.mem_read(target, size))
        if f in files[size]:
            yield f, row, col, slot


def main():
    require(__debug__, "run without -O")
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    files = [
        str(f.relative_to(REPO_ROOT)).encode() for f in (REPO_ROOT / "src").glob("*.rs")
    ]
    require(len(files) == 83, "project source count")
    groups = {n: {k for k in files if len(k) == n} for n in {len(k) for k in files}}
    seen = set()
    added = []
    repeated = Counter()
    total, same, classic = 0, 0, 0
    direct = verified_slots = 0
    opening = Counter()
    reread = changed = 0
    for tag, row in releases().items():
        if row["os"] != "macos":
            continue
        blob = release_path(row, RUST).read_bytes()
        require(sha256(blob).hexdigest() == row["rust_sha256"], tag)
        for arch, d in mac_inputs(blob, tag).items():
            require((tag, arch) not in seen, tag)
            seen.add((tag, arch))
            img = Image(tag, arch, machine(arch == "arm64"), {}, 0, None, 0, "")
            load_segments(img.vm, d)
            flat = set(v is None for v in img.mac_file_slots.values())
            require(flat == {not img.early}, (tag, flat))
            classic += int(not img.early)
            # LC_DYLD_CHAINED_FIXUPS is independent of the LLVM listing.
            chained = [payload for kind, payload in commands(d) if kind == 0x80000034]
            require(len(chained) == int(img.early), "chain count")
            for payload in chained:
                raw_rows = walk(d, payload)
                require(
                    all(
                        raw_rows.get(slot) == rec
                        for slot, rec in img.mac_file_slots.items()
                    ),
                    (tag, arch, "chain disagreement"),
                )
                verified_slots += len(img.mac_file_slots)
            records = list(location_rows(img, files))
            full = list(file_scan(img, groups))
            require(
                sorted(records) == sorted(full),
                ("missing records", len(records), len(full)),
            )
            direct += direct_calls(img, records)
            count = Counter(key[:3] for key in records)
            duplicates = {name for (name, r, c), n in count.items() if n > 1}
            require(len(records) == len(set(records)), "repeated slot")
            for key, n in count.items():
                if n > 1:
                    repeated[key] += n - 1
            for name in sorted(duplicates):
                try:
                    source_locations(img, {name: "module"})
                except ValueError as e:
                    require(e.args[0][0] == "duplicate", e.args)
                else:
                    raise ValueError(("accepted duplicate", tag, arch, name))
            grouped = source_locations(img, {k: k for k in set(files) - duplicates})
            require(
                sum(map(len, grouped.values()))
                == sum(k not in duplicates for k, r, c, slot in records),
                "unique groups",
            )
            extra = 0
            for k, r, c, slot in records:
                addr, size, line, column = read_location(img, slot)
                require(
                    (line, column) == (r, c)
                    and size == len(k)
                    and img.vm.mem_read(addr, size) == k,
                    "direct location",
                )
                raw = unpack_from("<Q", img.vm.mem_read(slot, 8))[0]
                old = raw - 0x30000000000000 if raw >> 48 == 0x30 else raw
                if old == addr:
                    same += 1
                else:
                    added.append(
                        (tag, arch, k.decode(), r, c, hex(slot), hex(raw), hex(addr))
                    )
                    extra += 1
            # Some callers resolve opening anchors after the VM applies the fixups.
            slots = {slot: (FNAME[k], r, c) for k, r, c, slot in records if k in FNAME}
            for slot, key in slots.items():
                require(opening_anchor(img, slot) == key, ("opening", tag, slot))
                opening[key[0]] += 1
            if img.early:
                raw = {slot: img.vm.mem_read(slot, 8) for slot in slots}
                require(apply_rebases(img), "missing rebase")
                for slot, key in slots.items():
                    require(
                        opening_anchor(img, slot) == key, ("rebased opening", tag, slot)
                    )
                    reread += 1
                    changed += int(raw[slot] != img.vm.mem_read(slot, 8))
            total += len(records)
            print(tag, arch, len(records), len(count), len(duplicates), extra)
    print(
        "Slices",
        len(seen),
        "classic",
        classic,
        "same",
        same,
        "records",
        total,
        "duplicates",
        sum(repeated.values()),
    )
    print("Opening anchors", opening, "reread", reread, "changed", changed)
    require(opening == {"G": 3891, "T": 855}, "opening references")
    require((reread, changed) == (1722, 1716), "rebased references")
    print("Extra duplicates", repeated)
    print("Direct anchors including repeated cases", direct)
    require(direct == 171, "direct anchor count")
    print("Independently verified chained slots", verified_slots)
    require(verified_slots == 156950, "chained slot count")
    for rec in added:
        print(*rec, sep="\t")
    require(
        (len(seen), classic, same, total, sum(repeated.values()))
        == (19, 12, 38464, 38469, 62),
        "coverage",
    )
    require(
        [r[:5] for r in sorted(added)]
        == [
            (tag, "x86_64", "src/graphwar_audio_control.rs", 253, 99)
            for tag in ("m45", "m47", "m48")
        ]
        + [
            ("m50", "x86_64", "src/button_manager.rs", 29, 26),
            ("m50", "x86_64", "src/graphwar_ad_switch.rs", 45, 1),
        ],
        "added records",
    )


if __name__ == "__main__":
    main()
