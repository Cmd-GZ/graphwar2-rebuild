#!/usr/bin/env python3
"""Desktop backend dispatch. Emulate only game code around stubbed LAN, Global and panel entries."""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack

from backend_network_history import PATHS, Frame, check_frame
from backend_root_history import PANEL, PROC, check_root
from desktop_history import RUST, release_path, releases
from desktop_methods import TEXT, apple, mac_inputs
from itch_reference import require
from linux_history_names import command, demangle
from loc_xrefs import Elf
from replay_row_history import MD, elf_ranges, rip
from windows_pe_check import PE


def method_addresses(symbols, modern):
    def method(owner):
        return ("<" + owner + ">" if modern else owner) + "::process"

    labels = {PROC: "R", method(PANEL): "P"}
    labels.update(
        {method("graphwarrust::" + owner): k for k, owner in zip("BLG", PATHS)}
    )
    out = {}
    for s in demangle(symbols):
        k = labels.get(s.name)
        if k:
            require(k not in out, ("duplicate process", s.name))
            out[k] = s.addr
    return out


def named_images(tag, row):
    path = release_path(row, RUST)
    data = path.read_bytes()
    require(sha256(data).hexdigest() == row["rust_sha256"], tag)
    if row["os"] == "windows":
        pe = PE(path)
        raw = TEXT.findall(command("nm", "-n", "--defined-only", path))
        methods = method_addresses(
            [(int(p, 16), 0, "FUNC", name) for p, name in raw], False
        )
        yield "x86_64", methods, lambda p: pe.read(p - pe.image_base, 0x1200)
    elif row["os"] == "macos":
        modern = int(row["project_version"].split(".")[-1]) >= 53
        for arch, blob in mac_inputs(data, tag).items():
            methods = method_addresses(apple(blob, not modern), modern)
            yield arch, methods, lambda p, b=blob: b[p : p + 0x1200]


def linux_frame(tag, row, version):
    """Identify five functions from the call chain, verified against names when present."""
    path = release_path(row, RUST)
    e = Elf(path)
    early = version < 53
    require(
        sha256(e.data).hexdigest() == row["rust_sha256"]
        and (".symtab" in e.by) == early,
        tag,
    )
    ends = dict(elf_ranges(e))
    rel = e.relative_relocs()
    if tag == "l60":
        require(
            all(
                rel.get(p) == v
                for p, v in {
                    0x9BAC98: 0x3C2530,
                    0x9BA938: 0x515DC0,
                    0x9BBD40: 0x457790,
                    0x9BBD70: 0x4588D0,
                }.items()
            ),
            "GOT positive controls",
        )
    # Map only the three GOT operands traversed in these slices.
    slots = {}

    def target(op, direct=False):
        if direct:
            require(op[3].startswith("0x"), op)
            return int(op[3], 16)
        p = rip(op)
        require(p is not None and p in rel, (tag, op))
        slots[p] = rel[p]
        return rel[p]

    def ops(pc, owner):
        code = list(MD.disasm_lite(e.read(pc, ends[pc] - pc), pc))
        require(code[-1][0] + code[-1][1] == ends[pc], (tag, pc, "FDE"))
        module = ("src/" + owner + ".rs").encode()
        require(
            any(
                (q := rip(ins)) in rel
                and e.u64(q + 8) == len(module)
                and e.read(rel[q], len(module)) == module
                and 0 < e.u32(q + 16) < 10000
                for ins in code
            ),
            (tag, owner, "Location"),
        )
        return code

    bfield, pfield = (
        (0x15E8, 0x1658)
        if early
        else (0x1638, 0x1698)
        if version < 56
        else (0x1668, 0x16C8)
    )
    gfield = 0x1F8 if early else 0x228
    if early:
        raw = TEXT.findall(command("nm", "-n", "--defined-only", path))
        named = method_addresses(
            [(int(p, 16), 0, "FUNC", name) for p, name in raw], False
        )
        root = named["R"]
    else:
        # Only a candidate until the Location records and nested calls agree.
        [root] = [
            a
            for a, z in ends.items()
            if z - a > 0x4000 and e.read(a, z - a).count(pack("<I", bfield)) in (12, 13)
        ]
    ro = ops(root, "graphwar_root_node")

    def load(o, off):
        return o[2] == "mov" and o[3].endswith(f" + {off:#x}]")

    [i] = [
        j
        for j, o in enumerate(ro[5:-4], 5)
        if o[2] == "call"
        and load(ro[j - 5], bfield)
        and ro[j + 1][2] == "inc"
        and any(load(w, pfield) for w in ro[j + 2 : j + 4])
    ]
    back = target(ro[i])
    bo = ops(back, "graphwar_backend")
    [g] = [
        j
        for j, o in enumerate(bo)
        if o[2] == "cmp" and o[3].endswith(f" + {gfield:#x}], 0")
    ]
    require(bo[g - 1][2] == "call", (tag, "LAN"))
    local = target(bo[g - 1])
    [transfer] = [o for o in bo[g + 1 : g + 20] if o[2] == "jmp" and rip(o) is not None]
    glob = target(transfer)
    ops(local, "graphwar_lan_broadcaster_v6")
    ops(glob, "graphwar_server_broker_handler")
    methods = dict(R=root, B=back, L=local, G=glob)
    if tag != "l45":
        [join] = [int(o[3], 16) for o in ro[i + 2 : i + 8] if o[2] == "je"]
        [to] = [o for o in ro[i + 1 : i + 32] if o[0] < join and o[2] == "call"]
        methods["P"] = target(to, True)
        ops(methods["P"], "graphwar_play_screen_control")
    if early:
        require(methods == named, (tag, methods, named))
    return Frame(tag, False, methods, lambda p: e.read(p, 0x1200), version, slots)


TABLE = Path(__file__).resolve().parents[1] / "fixtures/desktop_backend_history.tsv"


def frames(tag, row):
    version = int(row["project_version"].split(".")[-1])
    if row["os"] == "linux":
        yield "x86_64", linux_frame(tag, row, version)
    else:
        for arch, methods, read in named_images(tag, row):
            label = tag + "-" + arch
            yield arch, Frame(label, arch == "arm64", methods, read, version)


def panel_missing(tag, arch):
    if arch == "arm64":
        return tag == "m50"
    return tag in {"w45", "w47", "w48", "l45", "m45", "m47", "m48"}


def exercise(tag, arch, f):
    partial = panel_missing(tag, arch)
    require(
        set(f.methods) == set("RBLG" if partial else "RBLGP"), (tag, arch, f.methods)
    )
    nb = check_frame(f, True)
    window, edge, nr = check_root(f, f.methods["R"], f.methods.get("P"), True)
    require(
        nb == (9 if f.arm else 7) and nr == (24 if partial else 30), (tag, "controls")
    )
    after = edge.address + edge.size if f.ordinary else window.back
    cells = [
        tag,
        arch,
        *(hex(f.methods[k]) for k in "RBLG"),
        hex(edge.address),
        edge.mnemonic,
        hex(after),
        hex(window.start),
        hex(window.back),
        hex(window.reload_pc),
        hex(f.methods["P"]) if not partial else "-",
        hex(window.panel_return) if not partial else "-",
        hex(window.prefix_end) if partial else "-",
        hex(window.start + len(window.code)),
    ]
    return cells, nb, nr


def check():
    lines = [
        "\t".join(
            "build arch root backend LAN Global site transfer global_return first back reload panel panel_return prefix_end join".split()
        )
    ]
    population = Counter()
    b = r = 0
    for tag, row in releases().items():
        for arch, f in frames(tag, row):
            record, n, m = exercise(tag, arch, f)
            population[row["os"], arch, f.ordinary, panel_missing(tag, arch)] += 1
            lines.append("\t".join(record))
            b += n
            r += m
    require(
        population
        == {
            ("windows", "x86_64", False, False): 7,
            ("windows", "x86_64", False, True): 3,
            ("linux", "x86_64", False, False): 10,
            ("linux", "x86_64", False, True): 1,
            ("macos", "x86_64", False, False): 3,
            ("macos", "x86_64", False, True): 3,
            ("macos", "x86_64", True, False): 4,
            ("macos", "arm64", False, False): 4,
            ("macos", "arm64", False, True): 1,
            ("macos", "arm64", True, False): 4,
        },
        population,
    )
    require((b, r) == (298, 1152), (b, r))
    return "\n".join(lines) + "\n"


def main():
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    require(
        check() == TABLE.read_text(encoding="ascii"),
        "desktop backend inventory differs",
    )
    print(
        "31 desktop builds, 40 slices, 320 backend calls, 288 root joins, 32 prefixes, 298 backend and 1152 root controls rejected"
    )


if __name__ == "__main__":
    main()
