#!/usr/bin/env python3
"""Check three dependency vtables without executing any library code.

The 2.0.60 Mach-O symbols identify the slots. Linux type names are inferred
from the full table shapes, return pointers and references to other tables.
The optional Rust 1.96 player is a different dependency version.
"""

import argparse
import csv
import re
import struct
from collections import defaultdict
from pathlib import Path

from campaign_params import Elf, load_relative_relocs
from itch_reference import REF, ROOT, require
from macos_symbols import Mach, slices
from std_fde_edges import RUST, symbols
from v2_task_d12_calls import LinuxElf

TYPES = ("ExpectCcs", "ExpectFinished", "ExpectTraffic")
PREFIX = "rustls::client::tls12::"
TRAIT = "rustls::common_state::State<rustls::client::client_conn::ClientConnectionData>"
LIN = (0x96ADF0, 0x96AE38, 0x96AE80)
MAC = {
    "x86_64": (0x77EE10, 0x77F140, 0x77F188),
    "arm64": (0x71D140, 0x71D470, 0x71D4B8),
}
ROWS = (
    (0x5CC740, 440, 8, 0x5C5F70, 0x5CE010, 0x5CDFF0, 0x5CE020, 0x5CE000, 0x5C5F60),
    (0x5CC870, 440, 8, 0x5C6780, 0x5CE010, 0x5CDFF0, 0x5CE020, 0x5C6730, 0x5C6720),
    (0x5CC860, 120, 8, 0x5C6530, 0x5C64F0, 0x5C64E0, 0x5CE020, 0x5CE000, 0x5C64D0),
)
# FDEs with no Linux Ghidra entry, retained as separate evidence.
OUTSIDE = {0x5C5F70, 0x5C6530, 0x5C64D0, 0x5C64F0}
SLOTS = (0, 3, 4, 5, 6, 7, 8)
# Shared method bodies can have a name from a different State instantiation.
METHODS = (
    "handle",
    "export_keying_material",
    "extract_secrets",
    "send_key_update_request",
    "handle_decrypt_error",
    "into_owned",
)


def version(blob, number):
    versions = set(re.findall(rb"/rustls-([0-9.]+)/src/", blob))
    require(versions == {number.encode()}, f"rustls path mismatch: {versions!r}")


def method(name, slot):
    return f"<{PREFIX}{name} as {TRAIT}>::{slot}"


def table(elf, rel, base, width):
    fields = []
    for index in range(width):
        addr = base + 8 * index
        pointer = index not in (1, 2)
        require((addr in rel) == pointer, f"relocation at {addr:#x}")
        fields.append(
            rel[addr]
            if pointer
            else struct.unpack_from("<Q", elf.d, elf.va2off(addr))[0]
        )
    return tuple(fields)


def shape(rows):
    # Preserve *all* sharing and non-sharing across the three tables.
    refs = {}
    return [
        tuple(
            v if i in (1, 2) else refs.setdefault(v, len(refs))
            for i, v in enumerate(row)
        )
        for row in rows
    ]


def owned(base, addr, raw, arm=False, darwin=False):
    # Return the argument with the pointer to this very table.
    if arm:
        page = (base & ~4095) - (addr & ~4095)
        require(0 <= page and page < 1 << 32, "ADRP range")
        imm = page >> 12
        target = struct.pack(
            "<III",
            0x90000001 | ((imm & 3) << 29) | ((imm >> 2) << 5),
            0x91000021 | ((base & 4095) << 10),
            0xD65F03C0,
        )
    else:
        prefix = bytes.fromhex("55 48 89 e5") if darwin else b""
        body = prefix + bytes.fromhex("48 89 f8 48 8d 15")
        disp = base - (addr + len(body) + 4)
        target = body + struct.pack("<i", disp) + (b"\x5d" if darwin else b"") + b"\xc3"
    require(raw[: len(target)] == target, f"into_owned pointer at {addr:#x}")


def linux_rows(e, rel):
    elf = Elf(e.data)
    rows = tuple(table(elf, rel, base, 9) for base in LIN)
    require(rows == ROWS, "original Linux slots")
    return rows


def linux(report=print):
    path = REF / "game/libgraphwarrust.so"
    e = LinuxElf(path)  # verifies the original digest and a known GOT entry
    version(e.data, "0.23.12")
    rows = linux_rows(e, e.rel)
    for i, (base, row) in enumerate(zip(LIN, rows, strict=True)):
        for j in (0, 3, 8):
            require(
                e.rel_by_target[row[j]] == [base + j * 8],
                f"unique relocation {row[j]:#x}",
            )
        require(e.fde_map[row[8]] == row[8] + 11, "owned FDE")
        owned(base, row[8], e.rd(row[8], 11))
        refs = [
            (op.address, e.rip_target(op))
            for op in e.disasm_fde(row[3])
            if op.mnemonic == "lea" and e.rip_target(op) in LIN
        ]
        require(
            refs == [((0x5C614C, 0x5C706F, 0x5C656D)[i], LIN[min(i + 1, 2)])],
            "table edge",
        )
        report(
            f"Linux {base:#x} {TYPES[i]}? {row[1]}/{row[2]} "
            f"drop={row[0]:#x} handle={row[3]:#x} into_owned={row[8]:#x} ref={refs[0][1]:#x}"
        )
    # Addresses inside the interval are not separate method starts.
    require(e.fde_of(0x5C6507) == (0x5C64F0, 0x5C6529), "internal FDE")
    inst = [
        (i.address, i.size, i.mnemonic)
        for i in e.disasm_fde(0x5C64F0)
        if i.address <= 0x5C6507 < i.address + i.size
    ]
    require(inst == [(0x5C6505, 4, "mov")], "mid-instruction location")
    return e


def macs(report=print):
    for arch, data in slices().items():
        version(data, "0.23.12")
        m = Mach(arch, data, extra_crates=(b"rustls",))
        rows = [struct.unpack_from("<9Q", data, base) for base in MAC[arch]]
        require(shape(rows) == shape(ROWS), "Mac table topology")
        for i, (base, row, name) in enumerate(zip(MAC[arch], rows, TYPES, strict=True)):
            require(
                row[0] in m.names[f"core::ptr::drop_glue::<{PREFIX}{name}>"],
                f"{name} drop",
            )
            owners = ((0, 1, 1, 2, 2, 0), (1, 1, 1, 2, 1, 1), (2, 2, 2, 2, 2, 2))[i]
            for k, (slot, owner) in enumerate(
                zip(METHODS, owners, strict=True), start=3
            ):
                label = method(TYPES[owner], slot)
                require(row[k] in m.names[label], f"Mac {base:#x} {label}")
            owned(base, row[8], m.span(row[8]), arm=arch == "arm64", darwin=True)
            report(
                f"{arch} {base:#x} {name} drop={row[0]:#x} handle={row[3]:#x} into_owned={row[8]:#x}"
            )


def player(path):
    elf = Elf(path.read_bytes())
    require(RUST in elf.d and elf.d[18:20] == b"\x3e\0", "need Rust 1.96 x86_64 Linux")
    version(elf.d, "0.23.49")
    rel = load_relative_relocs(elf)
    names, _ = symbols(path)
    for i, name in enumerate(TYPES):
        bodies = names[method(name, "handle")]
        require(len(bodies) == 1, f"unique method {name}")
        tables = sorted(p - 24 for p, v in rel.items() if v in bodies)
        require(tables, f"missing {name}")
        for base in tables:
            row = table(elf, rel, base, 10)
            require(row[1:3] == ((424 if i < 2 else 120), 8), f"player size {base:#x}")
            require(
                any(
                    row[0] in names[f"core::ptr::drop_in_place{s}<{PREFIX}{name}>"]
                    for s in ("", "::")
                ),
                f"player destructor {name}",
            )
            require(
                row[8]
                in names[method(name, "into_external_state")]
                | names["rustls::common_state::State::into_external_state"],
                "player slot 8",
            )
            require(row[9] in names[method(name, "into_owned")], "player slot 9")
            off = elf.va2off(row[9])
            owned(base, row[9], elf.d[off : off + 11])
            print(
                f"player {base:#x} {name} {row[1]}/{row[2]} drop={row[0]:#x} "
                f"handle={row[3]:#x} into_owned={row[9]:#x}"
            )


def entries(filename, key):
    with (ROOT / "fixtures" / filename).open(encoding="utf-8") as file:
        rows = list(
            csv.DictReader((s for s in file if not s.startswith("#")), delimiter="\t")
        )
    result = {int(r[key], 16): r for r in rows}
    require(len(rows) == len(result), f"duplicate {filename}")
    return result


def project(starts, e):
    """Map table slots to FDE starts without consulting existing name guesses."""
    addresses = list(starts)
    main = set(addresses)
    require(len(main) == len(addresses) == 13263, "Linux denominator")
    uses = defaultdict(list)
    for i, row in enumerate(ROWS):
        for slot in SLOTS:
            addr = row[slot]
            require(e.fde_of(addr)[0] == addr, f"not an FDE start {addr:#x}")
            uses[addr].append((i, slot))
    require(len(uses) == 16 and uses.keys() - main == OUTSIDE, "main/F2 boundary")
    result = {}
    for addr in sorted(uses.keys() & main):
        refs = uses[addr]
        i, slot = refs[0]
        require(all(k == slot for _, k in refs), f"mixed slots at {addr:#x}")
        tables = "、".join(hex(LIN[j]) for j, _ in refs)
        note = f"观测 Linux 表 {tables} 的 +{slot * 8}。Mac 双架构同槽具名。"
        if slot == 0:
            role = f"core::ptr::drop_glue::<{PREFIX}{TYPES[i]}>"
            sub = "drop-glue"
        else:
            name = METHODS[slot - 3]
            sub = "dep:rustls"
            if len(refs) == 1:
                role = method(TYPES[i], name)
            else:
                role = f"<_ as {TRAIT}>::{name} [shared]"
                note += "共享入口不能唯一确定接收者。"
        result[addr] = ("na:other", sub, role, note)
    require(len(result) == 12, "main slot count")
    return result


def validate(starts):
    """Recheck all three original images. Only project the 12 main entries."""
    e = linux(report=lambda _: None)
    macs(report=lambda _: None)
    return project(starts, e)


def ledger(e):
    main = entries("global_triage.tsv", "addr")
    old = entries("v3_task_f2_hrest_rest.tsv", "fde_start")
    projected = project(main, e)
    starts = projected.keys() | OUTSIDE
    require(starts & old.keys() == OUTSIDE, "legacy F2 membership")
    for addr in starts:
        require(addr in e.fde_map, f"missing FDE {addr:#x}")
        if addr in main:
            require(main[addr]["cls"] == "na:other", f"class {addr:#x}")
            require(
                int(main[addr]["size_fde"], 16) == e.fde_map[addr] - addr,
                f"size {addr:#x}",
            )
        else:
            require(
                int(old[addr]["fde_end"], 16) == e.fde_map[addr],
                f"legacy FDE {addr:#x}",
            )
    require(
        {p for p in OUTSIDE if old[p]["crate_family"] == "net_tls_crate_drop_glue"}
        == {ROWS[0][3], ROWS[2][3]},
        "historical drop labels",
    )
    require(main[0x5C6507]["size_fde"] == "—", "interior address is not an FDE")
    for pc in sorted(OUTSIDE):
        [(i, slot)] = [
            (i, j) for i, row in enumerate(ROWS) for j in SLOTS if row[j] == pc
        ]
        print(
            f"F2 {pc:#x}..{e.fde_map[pc]:#x} {LIN[i]:#x}+{slot * 8} {method(TYPES[i], METHODS[slot - 3])}"
        )
    print(
        "16 distinct entries = 12 main + 4 F2 (2 historical drop labels on method slots)"
    )
    print(
        "0x5c6507 is separately counted inside 0x5c64f0, offset +2 of mov at 0x5c6505"
    )


def negative(e):
    def reject(fn, reason):
        try:
            fn()
        except ValueError as exc:
            require(reason in str(exc), f"unexpected rejection {exc}")
        else:
            raise ValueError(f"missed negative control {reason}")

    for i, (base, row) in enumerate(zip(LIN, ROWS, strict=True)):
        wrong = e.rel.copy()
        wrong[base], wrong[base + 24] = wrong[base + 24], wrong[base]
        reject(lambda: linux_rows(e, wrong), "Linux slots")
        del wrong[base]
        reject(lambda: linux_rows(e, wrong), "relocation")
        raw = e.rd(row[8], 11)
        reject(lambda: owned(LIN[(i + 1) % 3], row[8], raw), "into_owned pointer")
    reject(lambda: version(e.data, "0.23.49"), "path mismatch")
    print("10 negative controls rejected")
    # Keep a constant denominator when substituting an outside FDE.
    starts = entries("global_triage.tsv", "addr").keys()
    reject(lambda: project(starts - {ROWS[0][0]}, e), "Linux denominator")
    for wrong in (0x5C5F70, 0x5C64D0, 0x5C64F0, 0x5C6530):
        reject(lambda: project(starts - {ROWS[0][0]} | {wrong}, e), "main/F2 boundary")
    print("5 projection controls rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    e = linux()
    macs()
    ledger(e)
    if not args.player:
        print("SKIP optional Linux player comparison (no --player)")
    for path in args.player:
        player(path)
    if args.negative:
        negative(e)


if __name__ == "__main__":
    main()
