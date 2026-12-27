#!/usr/bin/env python3
"""Account for EntityDrawer's Linux 403..512 Location gap across original images.
Compare unstripped Linux players separately. No runtime, ABI or line-order claim.
"""

import argparse
import hashlib
import re
import struct
import subprocess
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs

from arm64_sym import Elf, find_so, pretty
from linux_oracle import REF_DIR, _require as check
from macos_history import load
from setup_guard_paths import direct
from v2_task_d12_calls import LinuxElf
from win_names import PE

MODULE = b"src/entity_drawer.rs"
EXPECTED = """
38:10 56:1 60:39 63:41 66:41 151:39 192:50 244:39 247:41 250:41 253:57 256:39
259:47 262:43 265:43 268:41 323:49 346:49 369:49 398:47 400:41 402:43 513:1
532:129 536:26 544:26 552:26 560:26 568:26 576:26 587:133 589:58 597:71 597:102
606:133 608:58
""".split()
WINDOWS = {
    "2.0.60": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
    "early2026": "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
}
ANDROID = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
LAYERS = tuple(f"get_entity_{name}_sprite" for name in ("skin", "face", "hat"))
LABEL = "get_entity_name_label"
TRI = "draw_offset_triangle"
MEMBERS = ("update_sprite", "update_name_label", *LAYERS, LABEL, TRI)
LINUX = dict(
    zip(
        (*MEMBERS, "process", "draw"),
        (
            0x4B9530,
            0x4B9810,
            0x4BB6B0,
            0x4BB0A0,
            0x4B9E70,
            0x4BA4A0,
            0x4B9A70,
            0x4B4B60,
            0x4B2890,
        ),
    )
)
METHOD = re.compile(
    r"(?:_?<)?graphwarrust::entity_drawer::EntityDrawer(?: as godot_core::gen::classes::control::re_export::IControl)?>?::(\w+)(?:::h[0-9a-f]*)?"
)


def symbols(rows):
    out = {}
    for name, pc in rows:
        m = METHOD.fullmatch(name.replace("..", "::"))
        if m is not None:
            check(out.setdefault(m[1], pc) == pc, (m[1], hex(pc)))
    check(set(out) == {*LINUX, "ready", "init"}, out)
    return out


def locations(read, relocs):
    out = {}
    for p, q in relocs:
        if read(q, len(MODULE)) == MODULE:
            n, line, col = struct.unpack("<QII", read(p + 8, 16))
            if n == len(MODULE):
                out[p] = (line, col)
    return out


def linux():
    e = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check(
        e.rel[0x9BAC98] == 0x3C2530
        and (0x3C30C1, 0x3C2530) in direct(e.disasm_fde(0x3C2BC0), e)
    )
    # Filter to the file-backed literal in the read-only segment, not the GOT's bss targets.
    lits = {
        lo + m.start()
        for lo, hi, off, _ in e.segs
        for m in re.finditer(re.escape(MODULE), e.data[off : off + hi - lo])
    }
    locs = locations(e.rd, ((p, q) for p, q in e.rel.items() if q in lits))

    def edges(pc):
        return dict(direct(e.disasm_fde(pc), e))

    for pc, expected in zip(
        [LINUX[k] for k in (*LAYERS, LABEL)] + [0x4BC240],
        [[323], [346], [369], [398, 400, 402], [513]],
    ):
        ins = e.disasm_fde(pc)
        refs = [(i.address, locs[p][0]) for i in ins if (p := e.rip_target(i)) in locs]
        check([ln for _, ln in refs] == expected, (hex(pc), refs))
        # These are cold error branches. Location order does not delimit the successful work.
        if pc != 0x4BC240:
            calls = edges(pc)
            check(all(calls[a + 7] == 0x925320 for a, _ in refs))
    proc = edges(LINUX["process"])
    check(
        [
            proc[p]
            for p in (
                0x4B516C,
                0x4B51B1,
                0x4B52DF,
                0x4B5306,
                0x4B5394,
                0x4B53B3,
                0x4B53DA,
            )
        ]
        == [
            LINUX[LABEL],
            0x8AB200,
            LINUX[LABEL],
            0x453A60,
            0x8AAC90,
            0x8AAC90,
            0x8AB200,
        ]
    )
    # Reject swapped or moved branches even if the same panic slots remain.
    jumps = {
        i.address: i.op_str for i in e.disasm_fde(LINUX[LABEL]) if i.mnemonic == "jae"
    }
    check(
        [jumps[p] for p in (0x4BA621, 0x4BA669, 0x4BA6B1)]
        == ["0x4bae4b", "0x4bae81", "0x4baeb7"]
    )
    check(edges(0x4BC240)[0x4BC415] == 0x925430)
    for k in LAYERS:
        calls = list(edges(LINUX[k]).values())
        seq = [0x420940, 0x3ED540, 0x8AD2E0, 0x89E550, 0x8AEFF0, 0x4431F0]
        check([p for p in calls if p in seq] == seq, k)
    lab = edges(LINUX[LABEL])
    check(
        [lab[x] for x in [0x4BAA5F, 0x4BACEE, 0x4BAD42]]
        == [0x40CAD0, 0x8AEFF0, 0x4400D0]
    )
    return locs, LINUX, edges


def decoded(arm, span):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    return lambda pc: dict(direct(decoder.disasm(span(pc), pc)))


def android():
    image = Elf(find_so())
    check(hashlib.sha256(image.data).hexdigest() == ANDROID)
    rel = image.secs[".rela.dyn"]
    data = image.data[rel["off"] : rel["off"] + rel["size"]]
    locs = locations(
        image.read,
        ((p, q) for p, t, q in struct.iter_unpack("<QQq", data) if t == 1027),
    )
    rows = [(pretty(n), p, sz) for n, p, sz in image.symbols() if "entity_drawer" in n]
    sizes = {p: sz for _, p, sz in rows}
    names = symbols((n, p) for n, p, _ in rows)
    edges = decoded(True, lambda p: image.read(p, sizes[p]))
    # Legacy Android still names the texture getter (inlined on Linux).
    by_pc = {
        p: re.sub(r"::h[0-9a-f]*$", "", pretty(n)).split("::")[-1]
        for n, p, _ in image.symbols()
        if n.startswith("_ZN") and ("graphwar_texture_loader" in n or "godot_core" in n)
    }
    for k in LAYERS:
        seq = [
            k.replace("entity_", "").replace("_sprite", "_texture"),
            "construct_engine_object",
            "set_texture",
            "set_texture_filter",
            "set_flip_v",
            "add_child_full",
        ]
        check(
            [by_pc[p] for p in edges(names[k]).values() if by_pc.get(p) in seq] == seq,
            k,
        )
    return locs, names, edges


def windows(ver):
    pe = PE(REF_DIR / "windows" / f"graphwarrust-{ver}.dll")
    check(hashlib.sha256(pe.data).hexdigest() == WINDOWS[ver])
    locs = locations(pe.read, ((p, pe.u64(p)) for t, p in pe.relocs() if t == 10))
    sec = pe.sec(".text")
    names = symbols(
        (pretty(n), p + sec["vaddr"] + pe.image_base)
        for n, p, i, *_ in pe.symbols()
        if i == sec["idx"] and "entity_drawer" in n
    )
    sizes = {pe.image_base + p: q - p for p, q in pe.pdata_funcs()}
    return locs, names, decoded(False, lambda p: pe.read(p, sizes[p]))


def mac(m):
    # In these slices addresses in __TEXT equal file offsets. Match *all*
    # exact pointers; the first copy can be a prefix of the ":585" probe.
    locs = {}
    for s in re.finditer(re.escape(MODULE), m.data):
        for slot in re.finditer(
            re.escape(struct.pack("<QQ", s.start(), len(MODULE))), m.data
        ):
            locs[slot.start()] = struct.unpack_from("<II", m.data, slot.start() + 16)
    names = symbols(
        (n, m.one(n)) for n in m.names if "entity_drawer" in n and METHOD.fullmatch(n)
    )
    return locs, names, decoded(m.arch == "arm64", m.span)


def audit(tag, image, trace):
    locs, names, edges = image
    observed = [f"{line}:{col}" for line, col in sorted(locs.values())]
    check(observed == EXPECTED, (tag, observed))
    line_count = len({n for n, _ in locs.values()})
    selected = {names[k]: k for k in MEMBERS}
    check(len(selected) == len(MEMBERS))
    print(
        tag,
        len(locs),
        line_count,
        "gap",
        sum(403 <= n <= 512 for n, _ in locs.values()),
        " ".join(f"{k}={pc:#x}" for pc, k in sorted(selected.items())),
    )
    for caller in ("process", "draw"):
        sites = [
            (site, selected[target])
            for site, target in edges(names[caller]).items()
            if target in selected
        ]
        if trace:
            print(
                caller,
                hex(names[caller]),
                " ".join(f"{site:x}:{k}" for site, k in sites),
            )
        if caller == "draw":
            check([k for _, k in sites] == [TRI] * 3, (tag, sites))
        else:
            # update_name_label may precede the alive path in address order.
            check(sum(k == "update_name_label" for _, k in sites) == 2, (tag, sites))
            alive = [op for k in LAYERS for op in (k, "update_sprite")]
            check(
                [k for _, k in sites if k != "update_name_label"]
                == [*alive, LABEL, *LAYERS, LABEL],
                (tag, sites),
            )


def player(path, merged):
    members = (*LAYERS, "entity_sprite")
    syms = {}
    for line in subprocess.check_output(
        ["nm", "-n", "-S", "-C", str(path)], text=True
    ).splitlines():
        parts = line.split(None, 3)
        if len(parts) != 4 or "entity_drawer::EntityDrawer" not in parts[3]:
            continue
        k = parts[3].split("::")[-1]
        if k in members:
            check(k not in syms, k)
            syms[k] = (int(parts[0], 16), int(parts[1], 16))
    print(
        path.name,
        hashlib.sha256(path.read_bytes()).hexdigest(),
        " ".join(f"{k}={p:#x}+{size:#x}" for k, (p, size) in syms.items()),
    )
    check(set(syms) == ({"entity_sprite"} if merged else set(LAYERS)), syms)
    check(len({p for p, _ in syms.values()}) == len(syms))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", action="append", type=Path, default=[])
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    audit("linux", linux(), args.trace)
    audit("android", android(), args.trace)
    for ver in WINDOWS:
        audit("windows-" + ver, windows(ver), args.trace)
    for ver, archs in load()[0].items():
        check(set(archs) == {"arm64", "x86_64"}, ver)
        for arch, m in archs.items():
            audit(f"macos-{ver}-{arch}", mac(m), args.trace)
    for merged, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            player(path, merged)


if __name__ == "__main__":
    main()
