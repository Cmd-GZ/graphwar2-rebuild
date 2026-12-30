#!/usr/bin/env python3
"""Trace ARM64 publication, first read, call edges and enqueue owners at two API levels.

Read the baseline and ctrl/ libraries from pending_build.sh. Inputs are
identified by their headers and symbols before running any synthetic events.
"""

import argparse
import contextlib
import gc
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import unittest
from hashlib import sha256
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from crossarch_emu import elf_sections
from pending_manifest import check_products
from android_grid import REF, ORIGINAL
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    UC_HOOK_MEM_READ,
    UC_MEM_WRITE,
    arm64_const as a,
)


M = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
LABELS = {
    "H": "RemoteEventHandler::handle_server_remote_event",
    "Q": "EventQueue::add_event",
    "T": "TurnManager::get_current_turn_soldiers",
    **{
        k: "GameStateManager::" + n
        for k, n in {
            "R": "report_fired_function",
            "S": "set_state",
            "N": "send_game_state_info",
            "P": "handle_function_points",
            "A": "start_game",
            "F": "fire_functions",
            "E": "queue_end_turn_trigger::{closure#0}",
        }.items()
    },
}
# Expected identities, never inferred from the resulting load order.
SAMPLES = {
    "99c": ("plain.so", "1.99.1", "r27c", "v0"),
    "99b": ("ctrl/v99beta.so", "1.99.1", "r27-beta2", "v0"),
    "96b": ("legacy/plain.so", "1.96.0", "r27-beta2", "legacy"),
    "96c": ("ctrl/legacyc.so", "1.96.0", "r27c", "legacy"),
    "96v": ("ctrl/legacyc-v0.so", "1.96.0", "r27c", "v0"),
    "96api": ("ctrl/legacy29.so", "1.96.0", "r27-beta2", "legacy", 29),
    "99api": ("ctrl/v99beta29.so", "1.99.1", "r27-beta2", "v0", 29),
}


def sha(x):
    return sha256(x).hexdigest()


def image(path):
    d = path.read_bytes()
    assert d[:6] == b"\x7fELF\2\1" and d[18:20] == b"\xb7\0"
    table = {s["name"]: s for s in elf_sections(d)}

    def section(name):
        item = table[name]
        offset, size = item["off"], item["size"]
        data = d[offset : offset + size]
        assert len(data) == size
        return data

    note = section(".note.android.ident")
    assert struct.unpack_from("<III8s", note) == (8, 132, 1, b"Android\0")
    api, ndk, rev = struct.unpack_from("<I64s64s", note, 20)
    (ver,) = re.findall(rb"rustc version ([\d.]+) ", section(".comment"))
    return (
        table[".text"]["va"],
        section(".text"),
        (api, ver.decode(), ndk.rstrip(b"\0").decode(), rev.rstrip(b"\0").decode()),
    )


def methods(path):
    result, styles = {}, set()
    nm = subprocess.check_output(["nm", "-nSC", "--defined-only", path], text=True)
    for line in nm.splitlines():
        m = re.fullmatch(
            r"(\w+) (\w+) [tT] (<)?(?:gw2_rebuild|graphwarrust)::\w+::Graphwar(\w+)(>)?::(\w+(?:::\{\{closure\}\}|::\{closure#0\})?)",
            line,
        )
        if not m:
            continue
        assert bool(m[3]) == bool(m[5])
        k = m[4] + "::" + m[6].replace("{{closure}}", "{closure#0}")
        if k in result:
            if k in LABELS.values():
                raise ValueError(f"duplicate symbol {k}")
            continue
        start, size = int(m[1], 16), int(m[2], 16)
        result[k] = range(start, start + size)
        if k in LABELS.values():
            styles.add("v0" if m[3] else "legacy")
    assert len(styles) == 1
    return result, styles.pop()


def relevant(methods):
    return {k: methods[v] for k, v in LABELS.items() if v in methods}


def entries(path, rust, ndk, style, level=24):
    base, text, ident = image(path)
    syms, kind = methods(path)
    revision = {"r27c": "12479018", "r27-beta2": "11902837"}[ndk]
    assert (*ident, kind) == (level, rust, ndk, revision, style), (ident, kind)
    bounds = relevant(syms)
    assert set(bounds) == set(LABELS) - (set("RN") if rust == "1.99.1" else set())
    for span in bounds.values():
        assert 0 <= span.start - base <= len(text) - len(span) and span
    return base, text, syms


def identify(pc, ranges):
    [owner] = [key for key, s in ranges.items() if pc in s]
    return owner


def install_edges(m, bounds, active, names):
    result = []

    def enter(u, pc, n, name):
        if active():
            call = u.reg_read(a.UC_ARM64_REG_X30) - 4
            (ins,) = M.disasm_lite(m.rd(call, 4), call)
            assert ins[2:] == ("bl", f"#{pc:#x}")
            result.append([identify(call, bounds) + name, call])

    for key in names:
        if key in bounds:
            pc = bounds[key].start
            m.uc.hook_add(UC_HOOK_CODE, enter, key, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    return result


def check_client_trace(key, preload, events):
    trace = "".join(e[0] for e in events)
    assert trace == ("CLXQCU" if preload else "CXLQCU"), events
    owners = {
        "L": "H" if preload else "R",
        "Q": "R" if key.startswith("96") else "Q",
        "C": "H",
        "X": "H",
        "U": "H",
    }
    # Both conflict reads must come from the handler.
    assert all(owners[name] == owner for name, _, owner in events), (
        "event owner",
        events,
    )


def probe_client(key, path, role, preload, syms):
    from pending_visibility import Probe, MUT, FIRE

    bounds = relevant(syms)
    p = Probe(path, role, preload)
    p.setup()
    m = p.m
    assert m.remote == bounds["H"].start
    edges = install_edges(m, bounds, lambda: p.active, "SNQRT")
    events = []

    def memory(u, op, addr, width, value, _):
        if not p.active or width != 8:
            return
        pc = u.reg_read(a.UC_ARM64_REG_PC)
        if addr == p.g - 8:
            mark = "C" if op != UC_MEM_WRITE else "X" if value & MUT == MUT else "U"
        elif addr == p.pending + 16 and op != UC_MEM_WRITE and p.tag == FIRE:
            if any(e[0] == "L" for e in events):
                return
            mark = "L"
        elif addr == m.queue + 48 and op == UC_MEM_WRITE:
            mark = "Q"
        else:
            return
        events.append((mark, pc, identify(pc, bounds)))

    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory)
    m.uc.ctl_flush_tb()
    p.refresh(2, False)
    p.pump()
    trans = edges.copy()
    assert [e[0] for e in trans] == ["HS", "SN" if key.startswith("96") else "SQ", "ST"]
    assert [(e[0], e[2]) for e in events if e[0] == "Q"] == [
        ("Q", "N" if key.startswith("96") else "Q")
    ]
    qfirst = next(e[1] for e in events if e[0] == "Q")
    edges.clear()
    events.clear()
    p.issue(FIRE, 230)
    p.check_queue([(FIRE, 230)])
    p.pump()
    assert [e[0] for e in edges] == (
        ["HR", "RQ"] if path is None else ["HQ"] if preload else ["HR"]
    )
    check_client_trace(key, preload, events)
    print(
        "client",
        key,
        " ".join(f"{edge}@{pc:x}" for edge, pc in trans),
        f"queued@{qfirst:x}",
        " ".join(f"{edge}@{pc:x}" for edge, pc in edges),
        " ".join(f"{name}/{owner}@{pc:x}" for name, pc, owner in events),
        sep="\t",
    )
    return [pc for name, pc in p.sites[0]]


def probe_server(key, path, role, syms, mode, stores):
    from pending_server import Host, LegacyQueue

    bounds = relevant(syms)
    h = Host(path, mode, role)
    if h.legacy:
        expected = set(LegacyQueue.INLINE) | {
            "EventQueue::add_event",
            "EventQueue::send_buffer",
        }
        assert set(syms) >= expected
        recovered = sorted([(syms[k], k) for k in expected], key=lambda r: r[1])
        assert sorted(h.legacy.ranges, key=lambda r: r[1]) == recovered
    assert h.state == bounds["S"].start and h.points == bounds["P"].start
    edges = install_edges(h, bounds, lambda: h.stage is not None, "NQT")
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        result = h.play()
    row = json.loads(output.getvalue())
    assert [identify(int(t["site"], 16), bounds) for t in row["stages"]] == [
        "A",
        "F",
        "E",
    ]
    assert all([int(pc, 16) for pc in t["stores"]] == stores for t in row["stages"])
    assert [e[0] for e in edges] == (["SN" if h.legacy else "SQ", "ST"] * 3)
    assert identify(h.reader, bounds) == "P"
    wire = " ".join(f"{fd}:{len(d)}:{sha(d)}" for fd, d in result[0].items())
    print(
        "host",
        key,
        mode,
        " ".join(
            f"{edge}@{int(s['site'], 16):x}"
            for edge, s in zip(("AS", "FS", "ES"), row["stages"], strict=True)
        ),
        " ".join(f"{edge}@{pc:x}" for edge, pc in edges),
        f"P@{h.reader:x}",
        " ".join(str(t["during"]) for t in row["stages"]),
        f"{row['entries']}/{row['queued']}",
        wire,
        sep="\t",
    )
    return result


def main(root):
    from pending_visibility import run

    check_products(root, SAMPLES)
    assert sha(REF.read_bytes()) == ORIGINAL
    refs = {}
    base, original, ident = image(REF)
    assert ident == (29, "1.96.0", "r27-beta2", "11902837")
    original_span = original[0x4AE4CC - base : 0x4AE4E8 - base]
    seen = set()
    for key in ("original", *SAMPLES):
        preload = key.startswith("99")
        role = "A" if key == "original" else "B" if preload else "legacy-plain"
        if key == "original":
            path = None
            start, text = base, original
            syms, _ = methods(REF)
        else:
            path = root / SAMPLES[key][0]
            start, text, syms = entries(path, *SAMPLES[key][1:])
        digest = sha((path or REF).read_bytes())
        assert digest not in seen
        seen.add(digest)
        print("sample", key, digest, sep="\t", flush=True)
        bound = relevant(syms)["S"]
        whole = text[bound.start - start : bound.stop - start]
        print("set_state", key, len(whole), sha(whole), sep="\t")
        if path and key != "96v":
            assert refs.setdefault(("set_state", preload), whole) == whole
        stores = probe_client(key, path, role, preload, syms)
        span = text[stores[0] - start : stores[-1] + 4 - start]
        assert len(span) == (24 if preload else 28)
        assert (span == original_span) == (not preload)
        assert refs.setdefault(("stores", preload), span) == span
        assert all(pc in relevant(syms)["S"] for pc in stores)
        print("span", key, len(span), sha(span), sep="\t")
        with contextlib.redirect_stdout(io.StringIO()):
            packets = run(path, role, preload)
        assert refs.setdefault("client", packets) == packets
        print("stores", key, " ".join(f"{pc:x}" for pc in stores), sep="\t", flush=True)
        gc.collect()
        for mode in ("simultaneous", "sequential", "timeout"):
            res = probe_server(key, path, role, syms, mode, stores)
            assert refs.setdefault(mode, res) == res, (key, mode)
            gc.collect()

    assert len(seen) == 8
    print("PASS original and 7 players, 3 server modes per library")


def negative(root):
    from pending_visibility import Probe

    test = unittest.TestCase()
    legacy = root / SAMPLES["96v"][0]
    current = root / SAMPLES["99b"][0]
    for sample, other in (
        ("99b", "99c"),
        ("96v", "96c"),
        ("96api", "96b"),
        ("99b", "99api"),
    ):
        with test.assertRaises(AssertionError):
            entries(root / SAMPLES[sample][0], *SAMPLES[other][1:])
    with test.assertRaisesRegex(AssertionError, "first length read"):
        Probe(legacy, "legacy-plain", True).run(False, False)
    with test.assertRaisesRegex(AssertionError, "first length read"):
        Probe(current, "B", False).run(False, False)
    with test.assertRaisesRegex(AssertionError, "store order"):
        Probe(current, "A", True).run(False, False)
    for owners in ("THHQHH", "HHHQTH"):
        events = list(zip("CLXQCU", range(6), owners, strict=True))
        with test.assertRaisesRegex(AssertionError, "event owner"):
            check_client_trace("99c", True, events)
    print(
        "Rejected 4 toolchain swaps, 2 read timings, a wrong store order and both wrong C owners"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    main(args.dir)
    if args.negative:
        negative(args.dir)
