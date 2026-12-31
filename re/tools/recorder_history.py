"""Check two early recorder error sites on the supplied desktop releases.

Run from the repository root. No installed game, replay or network is used.
Early guests start at a synthetic return point inside save_game. They never
call the encoder destructor or the panic formatter. The 2.0.60 control uses
the existing local Recorder and its synthetic frame sequence.
"""

import gc
import re
import subprocess
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from desktop_history import RUST, release_path, releases
from desktop_history_vm import (
    BASE,
    file_address,
    images,
    local_image,
    location_rows,
    mac_slice,
    read_location,
    registers,
    source_locations,
    source_references,
    target,
)
from desktop_methods import apple
from effect_replacement_history import AND
from impl_groups import ARCHS, TAGS, field
from linux_history_names import demangle
from pending_state_history import check_platform, check_producer
from replay_storage_pair import ERROR, UNWRAP, Recorder, failure
from unicorn import arm64_const as arm
from unicorn import x86_const as x

REC = ("graphwar_game_recorder", "GraphwarGameRecorder", "save_game")
FILE = b"src/graphwar_game_recorder.rs"


def symbols(img):
    release = releases()[img.tag]
    if img.tag.startswith("m"):
        ls = subprocess.check_output(
            ["llvm-nm", "-nC", "--defined-only", "-"], input=mac_slice(img)
        ).decode()
    else:
        ls = subprocess.check_output(["nm", "-nC", release_path(release, RUST)], text=True)
    return {
        int(m[1], 16): re.sub("::h[0-9a-f]{16}$", "", m[2])
        for r in ls.splitlines()
        if (m := re.match(r"^([0-9a-f]+) [a-zA-Z] (.*)$", r))
    }


def code(img):
    u = img.vm
    labels = symbols(img)
    [entry] = img.names[REC]
    locs = {s: (r, c) for _, r, c, s in location_rows(img, {FILE, FILE.replace(b"/", b"\\")})}
    end = min(p for p in labels if p > entry)
    assert 0 < end - entry < 0x4000, (img.tag, entry, end)
    s0 = u.mem_read(entry, end - entry)
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if img.arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    ss = list(md.disasm(s0, entry))
    fx = {}
    calls = {}
    reg = {}
    for i in ss:
        p = -1
        if img.arm:
            if i.mnemonic == "adrp":
                reg[i.operands[0].reg] = i.operands[1].imm
            elif (
                i.mnemonic == "add" and len(i.operands) == 3 and i.operands[2].type == cs.CS_OP_IMM
            ):
                p = reg.get(i.operands[1].reg, -20000) + i.operands[2].imm
            elif i.mnemonic == "adr":
                p = i.operands[1].imm
        elif i.mnemonic == "lea":
            p = i.address + i.size + i.disp
        if p in locs:
            fx[i.address] = locs[p]
        if i.mnemonic in ("bl", "call") and (
            i.operands[0].type == cs.CS_OP_IMM
            or (
                not img.arm
                and i.operands[0].type == cs.CS_OP_MEM
                and i.operands[0].mem.base == cs.x86.X86_REG_RIP
            )
        ):
            t = target(u, i)
            calls[i.address] = (t, labels.get(t, ""))
    return ss, fx, calls, locs


HIGH = 1 << 63
EARLY = {
    "l45",
    "l46",
    "l47",
    "l48",
    "l50",
    "w45",
    "w47",
    "w48",
    "w50",
    "m45",
    "m47",
    "m48",
    "m50",
}
DIRECT = {"l46", "l47", "l48", "m45", "m47", "m48"}
SITES = [(107, 105), (108, 41), (150, 81), (156, 74)]
END = [(162, 61), (163, 47)]
SP0 = BASE + 0x5000
BP0 = SP0 + 0x2800


def lookup(calls, regex, lo, hi):
    k = [a for a, (target, name) in calls.items() if lo <= a < hi and re.search(regex, name)]
    assert len(k) == 1, (regex, k)
    return k[0]


def run(img, trace):
    u = img.vm
    ss, fx, calls, locs = code(img)
    assert sorted(locs.values()) == SITES + END
    assert sorted(fx.values()) == SITES[2:] + END
    inst = {i.address: i for i in ss}
    pro = {a: b for a, b in zip(inst, list(inst)[1:])}
    first = ss[0].address
    top = min(fx)
    z = lookup(calls, r"flate2::gz::GzBuilder::into_header$", first, top)
    fi = lookup(calls, r"GzEncoder.*::try_finish$", z, top)
    dr = lookup(calls, r"drop_in_place.*GzEncoder", fi, top)
    st = lookup(calls, r"FileAccess::store_buffer$", dr, top)
    close = lookup(calls, r"FileAccess::close$", st, top)
    direct = img.tag in DIRECT
    w = lookup(
        calls,
        r"std::io::Write::write_all$" if direct else r"flate2::crc::Crc::update$",
        z,
        fi,
    )
    assert first < z < w < fi < dr < st < close < top
    pcs = {
        line: lookup(calls, r"^core::result::unwrap_failed$", p, p + 50)
        for p, (line, c) in fx.items()
        if line in (162, 163)
    }
    assert len({t for a, (t, n) in calls.items() if a in pcs.values()}) == 1
    assert len(pcs) == 2
    pc, sp, rv, args = registers(img)
    u.mem_map(BASE, 0x10000)
    init = u.context_save()

    def word(ptr):
        return unpack("<Q", u.mem_read(ptr, 8))[0]

    def store(ptr, v):
        u.mem_write(ptr, pack("<Q", v))

    def at(r):
        return u.reg_read(r)

    def setw(r, v):
        u.reg_write(r, v)

    def reset(progress):
        u.context_restore(init)
        u.mem_write(BASE, bytes(0x10000))
        setw(sp, SP0)
        if img.arm:
            setw(arm.UC_ARM64_REG_X29, BP0)
            if not direct:
                setw(arm.UC_ARM64_REG_X28, progress)
                setw(arm.UC_ARM64_REG_X27, progress)
        elif img.win:
            if img.tag != "w50":
                setw(x.UC_X86_REG_R15, HIGH)
                setw(x.UC_X86_REG_R12, progress)
            else:
                setw(x.UC_X86_REG_R12, HIGH)
                setw(x.UC_X86_REG_R13, progress)
            setw(x.UC_X86_REG_RBX, progress)
        else:
            setw(x.UC_X86_REG_RBP, BP0)
            if not direct:
                setw(x.UC_X86_REG_R13, HIGH)
                setw(x.UC_X86_REG_R14, progress)
                if img.tag == "m50":
                    setw(x.UC_X86_REG_R12, progress)
                elif img.tag == "l45":
                    setw(x.UC_X86_REG_R15, progress)
        if direct:
            setw(rv, 0 if progress else ERROR)

    def advance(lo, hi):
        u.emu_start(lo, hi, count=175)
        assert at(pc) == hi, (img.tag, hex(lo), hex(at(pc)), hex(hi))

    def failed(line):
        assert at(pc) == pcs[line]
        message, size, err = map(at, args)
        assert size == 43 and bytes(u.mem_read(message, size)) == UNWRAP.encode()
        errval = word(err)
        slot = (
            word(at(sp) + 32)
            if img.win
            else at(arm.UC_ARM64_REG_X4 if img.arm else x.UC_X86_REG_R8)
        )
        name, size, r, c = read_location(img, slot)
        assert bytes(u.mem_read(name, size)).replace(b"\\", b"/") == FILE
        assert locs[slot] == (line, 61 if line == 162 else 47) == (r, c)
        if line == 163 or direct:
            assert errval == ERROR
        else:
            assert errval
        return slot, errval

    # Write Err, or an inlined write that consumed zero bytes.
    reset(0)
    advance(pro[w], pcs[162])
    slot1, e = failed(162)
    if not direct:
        # Nonempty input and zero progress. This is the WriteZero static io::Error.
        reason = file_address(img, e, word(e))
        assert reason is not None, (img.tag, hex(e), hex(word(e)))
        n = word(e + 8)
        assert 0 < n < 120, (img.tag, n)
        raw = bytes(u.mem_read(reason, n))
        assert b"failed to write whole buffer" in raw, raw
    if not direct:
        reset(1)
        if img.win:
            setw(x.UC_X86_REG_RDI if img.tag == "w50" else x.UC_X86_REG_RBP, 1)
        elif img.arm:
            setw(arm.UC_ARM64_REG_X25, 1)
        elif img.tag == "m50":
            store(BP0 - 0x118, 1)
        elif img.tag == "l45":
            store(SP0 + 0x1A0, 1)
        else:
            assert img.tag == "l50"
            setw(x.UC_X86_REG_RBX, 1)
        repeat = next(i for i in ss if w < i.address < fi and i.mnemonic in ("jne", "cbnz"))
        back = repeat.operands[-1].imm
        assert z < back < w
        advance(pro[w], back)
    if img.tag == "l50":
        # This version also retains a named low-level Writer::write.
        io = lookup(calls, r"flate2::zio::Writer.*std::io::Write>::write$", z, w)
        assert io == 0x1049F1 and calls[io][0] == 0x1940F0
        reset(0)
        setw(x.UC_X86_REG_RAX, 1)
        setw(x.UC_X86_REG_RDX, ERROR)
        advance(pro[io], pcs[162])
        assert failed(162) == (slot1, ERROR)
    # Full progress reaches the real transfer of the encoder. Its fields
    # are synthetic. The finish and destructor calls are both stubbed.
    reset(1)
    advance(pro[w], fi)
    owner = at(args[0])
    assert SP0 <= owner < BP0 and owner + 0x80 < BP0 + 0x400
    ctx = u.context_save()
    frame = bytes(u.mem_read(BASE, 0x10000))
    for error in (True, False):
        u.context_restore(ctx)
        u.mem_write(BASE, frame)
        setw(rv, ERROR if error else 0)
        u.mem_write(owner + 24, pack("<QQQ", 32, SP0 + 0x3500, 7))
        advance(pro[fi], dr)
        assert at(args[0]) == owner
        assert word(owner + 24) == (32 if error else HIGH)
        if error:
            advance(pro[dr], pcs[163])
            slot2, _ = failed(163)
        else:
            q = next(a for a in inst if dr < a < st and inst[a].mnemonic in ("je", "b.eq"))
            advance(pro[dr], pro[q])
            assert at(pc) != pcs[163]
    trace.append(
        (
            img.tag,
            img.arch,
            hex(first),
            "write_all" if direct else "crc",
            hex(w),
            hex(calls[w][0]),
            hex(pcs[162]),
            hex(slot1),
            hex(fi),
            hex(calls[fi][0]),
            hex(dr),
            hex(pcs[163]),
            hex(slot2),
        )
    )
    print("\t".join(trace[-1]), flush=True)


MODULE = "graphwar_game_recorder"
OWNER = "GraphwarGameRecorder"


def marker(raw, crate, ty, method):
    re_head = r"Nv(M(?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
    re_rest = (
        field(crate)
        + field(MODULE)
        + r"NtB[0-9a-zA-Z]*_"
        + field(ty)
        + field(method)
        + r"(?![a-z_])"
    )
    (x,) = re.findall(re_head + re_rest, raw)
    return x


def roles(items, *, player=False, has_save_event=True, helpers=False):
    ordinal = "M"
    crate = "gw2_rebuild" if player else "graphwarrust"
    owner = f"<{crate}::{MODULE}::{OWNER}>::"
    helper = f"<{crate}::{MODULE}::EventInfo>::"
    drop = "drop_in_place" if player else "drop_glue"
    closure = "subscribe_to_events::{closure#0}"
    fn = (
        "<R."
        + closure
        + " as core::ops::function::FnOnce<(&"
        + crate
        + "::graphwar_event::GraphwarEvent,)>>::call_once::{shim:vtable#0}"
    )
    expect = {
        "R.new": "new",
        "R.save_game": "save_game",
        "R." + closure: "subscribe_to_events",
        fn: "subscribe_to_events",
        f"core::ptr::{drop}::<R." + closure + ">": "subscribe_to_events",
        f"core::ptr::{drop}::<R.new::" + "{closure#0}>": "new",
    }
    if has_save_event:
        expect["R.save_event"] = "save_event"
    if helpers:
        expect.update({"R.save_game_text": "save_game_text", "E.to_json_line": "to_json_line"})
    seen = {}
    for item, s in zip(items, demangle(items), strict=True):
        if not (owner in s.name or helper in s.name):
            continue
        label = s.name.replace(owner, "R.").replace(helper, "E.")
        assert label not in seen
        typ = "EventInfo" if label.startswith("E.") else OWNER
        m = marker(item[-1], crate, typ, expect[label])
        assert m == ("Ms_" if typ == "EventInfo" else ordinal), (label, m)
        if label == "R." + closure:
            # Negative control. Direct method names stay unchanged.
            changed = item[-1].replace("Nv" + m + "NtCs", "NvMs1_NtCs")
            assert marker(changed, crate, typ, expect[label]) != ordinal
        seen[label] = (hex(s.addr), m)
    assert set(seen) == set(expect)
    return seen


def android():
    # local_image pins this original independently from the desktop releases.
    img = local_image(AND, True, owners=[REC[:2]])
    assert sorted(source_locations(img, {FILE: 0})[0]) == SITES
    (entry,) = img.names[REC]
    print("Android 2.0.60", hex(entry), SITES)


def players(root):
    seen = set()
    for profile in ("linux96v0", "linux96", "linux99", "arm96", "arm99", "win96"):
        for name in ("baseline", "candidate"):
            so = root / profile / (name + (".dll" if profile == "win96" else ".so"))
            sha = sha256(so.read_bytes()).hexdigest()
            assert sha not in seen
            seen.add(sha)
            baseline = name == "baseline"
            coords = sorted([(120, 18), (121, 26), (173, 18), (205, 37)]) if baseline else SITES
            check_producer(profile, so.read_bytes())
            img = local_image(so, owners=[REC[:2]])
            check_platform(img, profile, so)
            locs = source_locations(img, {FILE: 0})[0]
            if profile == "win96":
                # Both Windows images retain a constructor slot. The later
                # image also retains the old EventInfo formatter out of line.
                coords = [(103, 14), *coords] if baseline else [(91, 14), *coords, (212, 37)]
            assert sorted(locs) == coords, (profile, name, sorted(locs))
            assert len(img.names[REC]) == 1
            print(profile, name, {hex(a): k for k, a in locs.items()})
            del img
            gc.collect()
            if profile == "linux96v0":
                text = subprocess.check_output(["nm", "-n", "--defined-only", so], text=True)
                raw = [
                    (int(a, 16), 0, "FUNC", sym)
                    for a, sym in re.findall(
                        r"^([0-9a-fA-F]+) [tT] (\S*graphwar_game_recorder\S*)$", text, re.M
                    )
                    if "gw2_rebuild" in sym
                ]

                sym = roles(raw, player=True, helpers=baseline)
                print(profile, name, "v0", sym)


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--write-pair", type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    seen = set()
    rows = []
    named = records = 0
    macs = set()
    print(
        "tag\tarch\tsave_game\twrite_anchor\twrite_site\twrite_target\tpanic162\tloc162\tfinish_site\ttry_finish\tdrop_site\tpanic163\tloc163",
        flush=True,
    )
    for img in images():
        locs = sorted(
            (r, c) for _, r, c, _ in location_rows(img, {FILE, FILE.replace(b"/", b"\\")})
        )
        assert (img.tag, img.arch) not in seen
        seen.add((img.tag, img.arch))
        assert locs == SITES + (END if img.early else [])
        has = img.tag not in {"m53a", "m53b", "m54", "w56", "w57", "w60"}
        if img.names is not None:
            names = {k[1:] for k in img.names if k[0] == MODULE}
            expect = {(OWNER, "new"), (OWNER, "save_game")}
            if has:
                expect.add((OWNER, "save_event"))
            assert names == expect, (img.tag, names)
            named += 1
        if img.tag in TAGS:
            macs.add((img.tag, img.arch))
            raw = [i for i in apple(mac_slice(img), False) if MODULE in i[-1]]
            records += len(roles(raw, has_save_event=has))
        if img.early:
            assert img.tag in EARLY
            run(img, rows)
        del img
        gc.collect()
    assert len(seen) == 40 and len(rows) == 16 and sum(r[3] == "write_all" for r in rows) == 8
    assert {r[0] for r in rows} == EARLY and len({r[0] for r in seen}) == 31
    assert macs == {(t, a) for t in TAGS for a in ARCHS} and (named, records) == (34, 78)
    assert source_references("l60", FILE)[0] == {0x3D4FA0: SITES[:2], 0x3D5740: SITES[2:]}
    assert {k: sorted(v) for k, v in source_references("l50", FILE)[0].items()} == {
        0x104260: SITES[:2],
        0x104410: SITES[2:] + END,
    }
    print(named, "named slices", len(macs), "v0 slices", records, "recorder symbols")
    for fault in ("write", "finish", "serde"):
        v = Recorder(None)
        v.step("甲", 44)
        seq = v.step(6, 45, fault)
        expected = failure(fault, False)
        for k in expected:
            assert seq[k] == expected[k], (k, seq[k], expected[k])
        print("l60", fault, seq["outcome"], seq["log"], flush=True)
        del v
        gc.collect()
    print("PASS 40 desktop locations, 16 early write/finish arms, 3 injected l60 errors")

    android()
    if args.write_pair:
        players(args.write_pair)
    else:
        print("Player pairs NOT RUN")


if __name__ == "__main__":
    main()
