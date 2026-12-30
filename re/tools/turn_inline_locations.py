#!/usr/bin/env python3
"""Trace turn-manager panic locations across the supplied libraries, read-only.

The locations support boundaries but do not identify the original helper names.
"""

import argparse
from struct import pack, unpack_from, iter_unpack
from bisect import bisect_right
from collections import defaultdict
import re
import capstone as cs
import linux_history_names as l
import macos_history as mh
from loc_xrefs import parse_eh_frame
from windows_pe_check import PE
from turn_type_history import mac_names, named

path = b"src/graphwar_turn_manager.rs"


def input_images():
    for p, t in [
        (l.OLD, "Linux2024"),
        (l.MIDDLE, "Linux54"),
        (l.LINUX, "Linux60"),
        (l.ANDROID, "Android60"),
    ]:
        l.pinned(p)
        d = p.read_bytes()
        arm = unpack_from("<H", d, 18)[0] == 183
        sh = unpack_from("<Q", d, 40)[0]
        size, n, ss = unpack_from("<HHH", d, 58)
        secs = [unpack_from("<II4Q", d, sh + size * i) for i in range(n)]
        strs = secs[ss][4]
        sec = {d[strs + x[0] : d.index(0, strs + x[0])].decode(): x for x in secs}

        def unpack(k):
            a, o, n = sec[k][3:]
            return a, d[o : o + n]

        rc = {
            a: x
            for a, r, x in iter_unpack("<QQq", unpack(".rela.dyn")[1])
            if r & 0xFFFFFFFF == (1027 if arm else 8)
        }
        src = [
            (a, d[o : o + n])
            for _, typ, flags, a, o, n in secs
            if flags & 2 and typ != 8 and n
        ]
        eh, frame = unpack(".eh_frame")
        bounds = {pc: pc + n for pc, n in parse_eh_frame(frame, eh)}
        if arm:
            bounds = {
                r.addr: r.addr + r.size for r in l.elf(p) if r.kind == "FUNC" and r.size
            }
        names = named(p, l.SHA[p]) if p in (l.OLD, l.ANDROID) else []
        yield t, arm, src, rc, unpack(".text"), bounds, names
    for p, t in [(l.WIN24, "Windows2024"), (l.WIN60, "Windows60")]:
        l.pinned(p)
        e = PE(p)
        src = [
            (
                e.image_base + s["vaddr"],
                e.data[s["rawptr"] : s["rawptr"] + s["rawsize"]],
            )
            for s in e.sections
        ]
        bounds = {
            e.image_base + a: b + e.image_base
            for a, b, _ in iter_unpack("<III", e.read(*e.data_dirs[3]))
        }
        names = named(p, l.SHA[p])
        yield t, False, src, {}, src[0], bounds, names
    for v, arches in mh.load()[0].items():
        for arch, img in arches.items():
            d = img.data
            arm = arch == "arm64"
            n = unpack_from("<I", d, 16)[0]
            k = 32
            src = []
            for i in range(n):
                cmd, size = unpack_from("<II", d, k)
                if cmd == 0x19:
                    a, _, o, sz = unpack_from("<4Q", d, k + 24)
                    src.append((a, d[o : o + sz]))
                    nsects = unpack_from("<I", d, k + 64)[0]
                    for section in range(nsects):
                        off = k + 72 + 80 * section
                        if d[off : off + 7] == b"__text\0":
                            va, ss, oo = unpack_from("<QQI", d, off + 32)
                            text = (va, d[oo : oo + ss])
                k += size
            bounds = dict(zip(img.starts, img.starts[1:]))
            names = [(p, s) for s, ps in img.names.items() for p in ps]
            names.extend([(0, s) for s in mac_names(img) if s not in img.names])
            yield f"Mac{v[-2:]}_{arch}", arm, src, {}, text, bounds, names


def slotmap(src, rc):
    matches = defaultdict(list)
    for a, d in src:
        for e in re.finditer(re.escape(path), d):
            matches[a + e.start()].append((a, d))
    slots = {}
    for a, d in src:
        for e in re.finditer(re.escape(pack("<Q", len(path))), d):
            s = e.start() - 8
            if s < 0 or s + 24 > len(d) or (s + a) % 8:
                continue
            r, n, x, y = unpack_from("<QQII", d, s)
            f = rc.get(a + s, r)
            if f in matches:
                slots[a + s] = (x, y)
    return slots


def find_refs(arm, text, slots):
    a, code = text
    refs = {}
    if not arm:
        for i in re.finditer(
            b"[\x48-\x4f]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", code
        ):
            pc = a + i.start()
            ref = pc + 7 + unpack_from("<i", code, i.start() + 3)[0]
            if ref in slots:
                refs[pc] = ref
    else:
        pages = {}
        for k, (x,) in enumerate(iter_unpack("<I", code[: len(code) // 4 * 4])):
            pc = a + 4 * k
            if x & 0x1F000000 == 0x10000000:
                imm = ((x >> 5) & 0x7FFFF) * 4 + ((x >> 29) & 3)
                imm = imm - (1 << 21) if imm & (1 << 20) else imm
                if x >> 31:
                    pages[x & 31] = (pc, (pc & ~4095) + imm * 4096)
                elif pc + imm in slots:
                    refs[pc] = pc + imm
            if x & 0xFFC00000 == 0x91000000 and ((x >> 5) & 31) in pages:
                origin, b = pages[(x >> 5) & 31]
                ref = b + ((x >> 10) & 0xFFF)
                if pc - origin == 4 and ref in slots:
                    refs[pc] = ref
    return refs


def dump(t, arm, src, rc, text, bounds, names):
    def hm(s):
        return re.sub("::h[0-9a-f]{16}$", "", s)

    prefix = "graphwarrust::graphwar_turn_manager::"
    direct = {
        p: hm(s).split("::")[-1]
        for p, s in names
        if re.fullmatch(r"<?" + prefix + r"GraphwarTurnManager>?::\w+", hm(s)) and p
    }
    nested = set(
        sum(
            [re.findall(prefix + r"GraphwarTurnManager>?::(\w+)", s) for p, s in names],
            [],
        )
    ) - set(direct.values())
    slots = slotmap(src, rc)
    refs = find_refs(arm, text, slots)
    seen = defaultdict(list)
    starts = sorted(bounds)
    for pc, ref in refs.items():
        entry = starts[bisect_right(starts, pc) - 1]
        if pc >= bounds[entry]:
            entry = 0
        seen[entry].append((slots[ref], ref, pc))
    missing = sorted(set(slots) - set(refs.values()))
    assert len(slots) == 45 and len(refs) == 46 and not missing, (
        t,
        len(slots),
        len(refs),
        missing,
    )
    assert sorted(slots[r] for r in refs.values()) == sorted(
        [*slots.values(), (233, 49)]
    )
    assert 0 not in seen, (t, seen[0])
    return direct, nested, slots, refs, seen


TARGET = [
    (261, 109),
    (262, 45),
    (268, 109),
    (269, 46),
    (283, 78),
    (285, 62),
    (287, 50),
    (294, 46),
    (320, 70),
    (344, 105),
    (345, 41),
    (347, 105),
    (350, 38),
    (351, 41),
    (362, 26),
]


def sites(image):
    t, arm, src, rc, text, bounds, names = image
    direct, nested, slots, refs, seen = dump(*image)
    owner = {x[0]: p for p, rows in seen.items() for x, s, pc in rows}
    n = owner[261]
    assert sorted(x for x, s, pc in seen[n]) == TARGET
    assert (
        len({n, owner[336], owner[340], owner[366]}) == 4 and owner[366] == owner[374]
    )
    assert owner[231] == owner[233] and owner[231] != n
    if names:
        assert direct[n] == "next_turn"
        assert direct[owner[336]] == "get_current_turn_players"
        assert direct[owner[340]] == "get_current_turn_soldiers"
        if not t.startswith(("Mac57", "Mac60")):
            assert direct[owner[366]] == "set_end_of_turn_tick"
    by = {p: s for p, s in names}
    if t.startswith("Mac"):
        remote = next(
            p
            for p, s in names
            if s.endswith("GraphwarRemoteEventHandler>::handle_server_remote_event")
        )
        assert remote != n
        if t.startswith(("Mac57", "Mac60")):
            assert owner[366] == owner[379] == remote
        else:
            assert len({owner[366], owner[379], remote}) == 3
    code = text[1][n - text[0] : bounds[n] - text[0]]
    dec = cs.Cs(cs.CS_ARCH_ARM64, 0) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    dec.detail = True
    calls = []
    for i in dec.disasm(code, n):
        if i.mnemonic not in ("call", "bl"):
            continue
        op = i.operands[0]
        if op.type == cs.CS_OP_IMM:
            tgt = op.imm
        elif not arm and op.type == cs.CS_OP_MEM and op.mem.base == cs.x86.X86_REG_RIP:
            tgt = rc.get(i.address + i.size + op.mem.disp, None)
        else:
            continue
        name = by.get(tgt, "")
        if any(v in name for v in ("::get_module_wk", "::get_alive", "::add_event")):
            calls.append((i.address, tgt, name.split("::")[-1].rstrip(">")))
    if names:
        source = (
            ["GraphwarLifeManager", "GraphwarTickHandler", "GraphwarModeManager"]
            if t.startswith("Mac")
            else ["get_module_wk"] * 3
        )
        assert [c for pc, tgt, c in calls] == [
            source[0],
            "get_alive",
            "add_event",
            "add_event",
            "get_alive",
            "add_event",
            *source[1:],
            "add_event",
        ], (t, calls)
        assert len({tgt for pc, tgt, c in calls}) == 5
    old = t.endswith("2024")
    order = [site[0] for a, site in sorted(slots.items())]
    if old:
        seq = [
            261,
            262,
            269,
            268,
            283,
            294,
            287,
            285,
            320,
            336,
            340,
            344,
            347,
            351,
            362,
            350,
            345,
            366,
            374,
        ]
    else:
        seq = [
            172,
            159,
            161,
            320,
            231,
            233,
            344,
            345,
            347,
            350,
            351,
            362,
            406,
            410,
            411,
            366,
            374,
            336,
            200,
            201,
            204,
            225,
            340,
            241,
            242,
            423,
            428,
            250,
            251,
            255,
            133,
            379,
            402,
            261,
            262,
            268,
            269,
            294,
            283,
            285,
            287,
        ]
    lo = order.index(seq[0])
    assert order[lo : lo + len(seq)] == seq
    print(
        t,
        "entry",
        hex(n),
        direct.get(n, "stripped"),
        "getter",
        hex(owner[336]),
        hex(owner[340]),
        "setter",
        hex(owner[366]),
        direct.get(owner[366], "stripped/merged"),
    )
    if t.startswith("Mac"):
        print(" remote", hex(remote), "setter-in-remote", remote == owner[366])
    print(" calls", " ".join(f"{pc:x}->{tgt:x}({c})" for pc, tgt, c in calls))
    print(
        " direct",
        ",".join(sorted(direct.values())),
        "derived",
        ",".join(sorted(nested)),
    )
    print(
        " refs", " ".join(f"{x[0]}:{x[1]}@{pc:x}#{s:x}" for x, s, pc in sorted(seen[n]))
    )
    print(" slots", " ".join(f"{x[0]}:{x[1]}@{s:x}" for s, x in sorted(slots.items())))
    return t, n, slots, refs, seen


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", required=True, action="store_true")
    cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    results = []
    scoped = set()
    for img in input_images():
        for _, sym in img[-1]:
            assert not re.match(r"graphwarrust::graphwar_turn_manager::[a-z]", sym), sym
            scoped.update(
                re.findall(r"graphwarrust::graphwar_turn_manager::(\w+)>?::(\w+)", sym)
            )
        result = sites(img)
        results.append(result)
        if img[0] == "Linux60":
            # Local copies only. Rows shuffled, column altered, or getter and timer confused.
            inverse = {site[0]: s for s, site in result[2].items()}
            for label, pairs in [
                ("wrong-index", [(320, 283), (283, 320)]),
                ("getter-as-timer", [(336, 344), (344, 336)]),
                ("wrong-column", [(268, None)]),
            ]:
                changed = []
                for base, b in img[2]:
                    for before, after in pairs:
                        off = inverse[before] - base + 16
                        if 0 <= off < len(b):
                            new = (
                                (268, 108)
                                if after is None
                                else result[2][inverse[after]]
                            )
                            b = b[:off] + pack("<II", *new) + b[off + 8 :]
                    changed.append((base, b))
                try:
                    sites((*img[:2], changed, *img[3:]))
                except AssertionError:
                    print(" rejected", label)
                else:
                    raise ValueError(label)
    assert len(results) == 14
    assert len(scoped) == 22, sorted(scoped)
    print("scoped names", " ".join(a + "::" + b for a, b in sorted(scoped)))
    linux = next(r for r in results if r[0] == "Linux60")
    assert linux[1] == 0x463DA0 and linux[2][0x957960] == (320, 70)
    assert linux[3][0x464811] == 0x957960 and linux[3][0x4646FB] == 0x9579A8
    assert (
        len(
            {
                tuple(site for a, site in sorted(slots.items()))
                for _, _, slots, _, _ in results
            }
        )
        == 2
    )
    print(
        "OK 14 images, 45 slots and 46 direct refs each, 15 next_turn locations each."
    )
