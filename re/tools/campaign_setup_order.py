#!/usr/bin/env python3
"""Observe each Linux campaign opener inside an in-memory server.

Use actual connections, manager lookups and dispatch. Stop at the generator
and start_game calls, verifying their receivers. In separate cases install
a shared borrow or take one entry out of the registry. Stop at panic entry.
Use entry into start_game as the witness on both sides. No status byte is required.
"""

import argparse
import contextlib
import gc
import hashlib
import io
import json
import struct
from pathlib import Path

from legacy_room import RequestRoom
from linux_oracle import ROOT, LinuxOracle
from linux_oracle import _require as check
from player_machine import AX, DI, IP, SP
from result_authority_player import OriginalRoom
from server_connection_oracle import V4, frame
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

MANAGERS = {
    7: "game_state",
    4: "player",
    10: "team",
    15: "mode",
    9: "target",
    5: "soldier",
    6: "plane_pos",
    13: "turn",
}
MASK = (1 << 64) - 1
BOTS = (5, 9, 11, 14, 15, 18, 19, 20)
RESET = (6, 8, 10, 13, 17)
SOURCE = b"src/graphwar_level_manager.rs"


def rows():
    lookup = {
        "".join(s.title() for s in slug.split("_")): i for i, slug in MANAGERS.items()
    }
    records = {}
    for row in (ROOT / "fixtures/level_setup_anchors.tsv").read_text().splitlines():
        fields = row.split("\t")
        if fields[0].isdigit():
            i = int(fields[0])
            ids = [lookup[key] for key in fields[8].split(",")]
            check(i not in records and len(set(ids)) == len(ids), i)
            records[i] = ids, int(fields[6].split("-")[0])
    check(sorted(records) == list(range(21)), records)
    return records


def build(path, mode):
    count = 10 if mode == "full" else int(mode != "empty")
    if path:
        # One digest per image is printed by main. Use a fresh room for each case.
        with contextlib.redirect_stdout(io.StringIO()):
            m = RequestRoom(path, 45678, first=77)
        ms = {}
        for i, n in MANAGERS.items():
            slug = n + "_manager"
            owner = "Graphwar" + "".join(a.title() for a in slug.split("_"))
            ms[i] = (
                m.manager(slug)
                if m._legacy
                else m.registered_module("gw2_rebuild::graphwar_" + slug + "::" + owner)
            )
        reg = m.rq(m.modules)

        def symbol(suffix):
            return m.pick(suffix.replace(">::", "::") if m._legacy else suffix)

        function = symbol("::GraphwarLevelManager>::setup_level")
        pc = [
            m.pump,
            symbol("::GraphwarLevelGenerator>::generate_level_custom"),
            symbol("::GraphwarGameStateManager>::start_game"),
        ]
    else:
        m = OriginalRoom(45678, first=77)
        ms = {i: m.managers[i] for i in MANAGERS}
        reg = m.modules
        function = 0x499740
        pc = [0x3D3630, 0x466D20, 0x46F690]
        check(m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BB068) == 0x4739C0, "Linux GOT")
    connect = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
    player = frame("NewPlayerRequest", connection_id=89)
    for t in range(1, count + 2):
        raw = connect if t == 1 else player
        ins = [(8, V4)] if t == 1 else []
        if path:
            m.step_wire(t, ins, {8: raw})
        else:
            m.step(t, accept=ins, receive=[(8, raw)])
    check(m.rq(ms[4] + 48) == count, ("room", m.rq(ms[4] + 48)))
    m.writes.clear()
    m.delivered.clear()
    return m, {i: p - 24 for i, p in ms.items()} | {0: reg}, function, pc


def hide(m, reg, rc):
    # One occupied bucket becomes a tombstone, including its mirrored control.
    # Keep the now unreachable allocation alive until this guest is discarded.
    table = reg + 24
    ctrl = m.rq(table)
    check(m.rq(table + 8) == 31 and m.rq(table + 24) == 20, "manager map")
    [p] = [b for b in LinuxOracle.buckets(m, table, 32) if m.rq(b + 16) == rc]
    i = (ctrl - p) // 32 - 1
    m.wr(ctrl + i, b"\x80")
    if i < 16:
        m.wr(ctrl + i + 32, b"\x80")
    m.wr(table + 24, struct.pack("<Q", 19))
    check(len(list(LinuxOracle.buckets(m, table, 32))) == 19, "absent entry")


class Stopped(Exception):
    pass


def probe(path, level, mode, ids, choice, *, on_generate=None):
    m, refs, function, pcs = build(path, mode)
    init = {i: m.rq(p) for i, p in refs.items()}
    reader = {"registry": 0, "players": 4, "unknown": 0}.get(mode)
    if reader is not None:
        m.wr(refs[reader] + 16, struct.pack("<Q", 1))
    if mode == "missing":
        hide(m, refs[0], refs[choice])
    # R stores the strong-count delta. B stores the signed RefCell flag.
    # Keep the uninterrupted entry sequence and the release order at return.
    table = {p: (i, "R") for i, p in refs.items()} | {
        p + 16: (i, "B") for i, p in refs.items()
    }
    stage = []
    events = []
    first = None

    def count(u, _, a, n, v, ud):
        if a not in table:
            return
        check(n == 8 and a % 8 == 0, ("write size", n))
        i, t = table[a]
        if v > 2**63:
            v -= 2**64
        events.append((t, i, v - (init[i] if t == "R" else 0)))

    m.uc.hook_add(
        UC_HOOK_MEM_WRITE, count, begin=min(refs.values()), end=max(refs.values()) + 24
    )

    def observe(u, a, _, kind):
        nonlocal first
        if first is None:
            first = events.copy()
        counts = {i: m.rq(p) - init[i] for i, p in refs.items() if m.rq(p) != init[i]}
        borrow = {i: m.rq(p + 16) for i, p in refs.items() if m.rq(p + 16)}
        this = u.reg_read(DI)
        if kind == "generate":
            check((m.rq(this), m.rq(this + 8)) == (refs[0], m.queue), "generator")
            if on_generate is not None:
                on_generate(m, refs, u)
        else:
            check(this == (m.handler if kind == "pump" else m.gsm), kind)
        stage.append(
            (kind, counts, borrow, m.rd(m.gsm + 285, 1)[0], m.rq(m.queue + 48))
        )
        if kind in ("generate", "start"):
            sp = u.reg_read(SP)
            u.reg_write(AX, 0)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, m.rq(sp))

    for kind, pc in zip(("pump", "generate", "start"), pcs):
        m.uc.hook_add(UC_HOOK_CODE, observe, kind, begin=pc, end=pc)
    if level in BOTS:
        new = (
            m.pick(
                "::GraphwarGameStateManager::request_new_player"
                if m._legacy
                else "::GraphwarGameStateManager>::request_new_player"
            )
            if path
            else 0x4739C0
        )
        m.uc.hook_add(UC_HOOK_CODE, observe, "request", begin=new, end=new)

    def stop(u, a, n, label):
        src, length, line, col = struct.unpack("<QQII", m.rd(u.reg_read(DI), 24))
        check(
            length == len(SOURCE) and m.rd(src, length) == SOURCE,
            (level, mode, label, "source"),
        )
        raise Stopped(label, line, col)

    for label, pc in [
        ("core::cell::panic_already_borrowed", 0x9252F0),
        ("core::option::unwrap_failed", 0x925410),
    ]:
        if path:
            pc = m.one(label)
        m.uc.hook_add(UC_HOOK_CODE, stop, label, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    key = f"level_{level}".encode()
    buf = m.alloc(len(key) + 1)
    m.wr(buf, key)
    args = (buf, len(key), 89, m.server + 88, m.server + 24, m.handler)
    try:
        if path:
            m.invoke(function, *args)
        else:
            m.invoke_sparse(function, *args, timeout_us=120_000_000)
        check(
            sum(s[0] == "start" for s in stage) == int(mode == "present"),
            (level, mode, "start_game count"),
        )
    except Stopped as panic:
        check(
            not stage and mode in ("registry", "players", "missing"),
            (level, mode, panic),
        )
        return tuple(events), stage, (), {}, panic.args
    check(mode in ("empty", "present", "full", "unknown"), (level, mode, "no failure"))
    for i, p in refs.items():
        check(
            m.rq(p) == init[i] and m.rq(p + 16) == int(i == reader), (i, mode, "leak")
        )
    prefix = first if first is not None else events
    suffix = events[-len(ids) :] if stage else []
    # Serialize after saving the counts, so this readback cannot affect them.
    delivered = [json.loads(m.serialize(e)) if path else m.wire(e) for e in m.delivered]
    wires = {key: bytes(data) for key, data in m.writes.items()}
    return tuple(prefix), stage, tuple(suffix), (delivered, wires), None


UNWRAP_COLUMN = {7: 91, 4: 89, 10: 85, 15: 85, 9: 89, 5: 91, 6: 88, 13: 85}


def validate(level, mode, ids, line, choice, result):
    prefix, stage, suffix, data, err = result
    key = (level, mode, choice)
    names = [x[0] for x in stage]
    before = []
    for i in ids:
        before.append(("B", 0, -1))
        if mode == "missing" and choice == i:
            break
        before.extend([("R", i, 1), ("B", 0, 0)])
    if err is not None:
        if mode == "registry":
            before = []
            expected = ("core::cell::panic_already_borrowed", line, 37)
        elif mode == "players":
            expected = ("core::cell::panic_already_borrowed", line + len(ids) + 1, 40)
        else:
            expected = (
                "core::option::unwrap_failed",
                line + ids.index(choice),
                UNWRAP_COLUMN[choice],
            )
        check(err == expected and prefix == tuple(before), (key, err, expected, prefix))
        return
    if mode == "unknown":
        check(not prefix and not stage and data == ([], {}), key)
        return
    before.extend([("B", 4, -1), ("B", 4, 0)])
    release = [("R", i, 0) for i in reversed(ids)]
    if mode == "empty":
        check(
            prefix == tuple(before + release) and not stage and data == ([], {}),
            (key, prefix),
        )
        return
    check(
        prefix == tuple(before + [("B", 7, -1), ("B", 7, 0)])
        and suffix == tuple(release),
        (key, prefix, suffix),
    )
    expected = ["pump"] * 3
    if level in BOTS:
        expected.append("request")
    expected.append("pump")
    if mode != "full":
        if level in BOTS:
            expected.extend(["pump"] * 3)
        expected.extend(["generate", "start"])
    check(names == expected, (key, names))
    for n, (name, held, busy, reset, _) in enumerate(stage):
        check(
            held == dict.fromkeys(ids, 1)
            and busy == ({7: MASK} if name in ("request", "start") else {}),
            (key, held, busy),
        )
        check(reset == int(level in RESET and n >= 3), (key, n, reset))
    if mode == "full":
        check(stage[-1][-1] == 0, (key, "queue before failed request pump"))
    check(data[0] and set(data[1]) == {8} and data[1][8], (key, "missing packets"))


def previous(level, mode, row, baseline):
    key = (level, mode)
    prefix, stage, _, data, err = row
    check(not err and data == baseline[3], (key, "previous delivery"))
    if mode == "unknown":
        return
    check(
        prefix[0] == ("B", 0, 1) and ("B", 4, 1) in prefix, (key, "old shared lookups")
    )
    reference = baseline[1]
    if mode == "full":
        check(
            [r[0] for r in stage] == [r[0] for r in reference[:-1]], (key, "old exit")
        )
    if mode == "present":
        check([r[0] for r in stage] == [r[0] for r in reference], key)
        check(stage[-2][1] != reference[-2][1], (key, "old lifetime"))
        if level in RESET:
            check(stage[3][3] == 0 and stage[-2][3] == 1, (key, "old reset"))


def cases(levels, older):
    for level, (ids, line) in levels.items():
        for mode in ("empty", "present"):
            yield level, mode, ids, line, None
        if level in BOTS:
            yield level, "full", ids, line, None
        if not older:
            for mode in ("registry", "players"):
                yield level, mode, ids, line, None
            for i in ids:
                yield level, "missing", ids, line, i
    yield 21, "unknown", [], 0, None


def suite(path=None, baseline=None, older=False):
    out = {}
    total = size = 0
    for level, mode, ids, line, choice in cases(rows(), older):
        key = level, mode, choice
        row = probe(path, level, mode, ids, choice)
        if not path:
            validate(level, mode, ids, line, choice, row)
        elif older:
            previous(level, mode, row, baseline[key])
        else:
            want = baseline[key]
            for title, actual, expected in zip(
                ("entry", "calls", "release", "delivery", "failure"), row, want
            ):
                if title == "failure" and expected:
                    # Check each source column and the line distance to this
                    # arm's first registry borrow. File offsets can differ.
                    start = (
                        actual[1]
                        if mode == "registry"
                        else out[(level, "registry", None)][4][1]
                    )
                    actual = (actual[0], actual[1] - start, actual[2])
                    expected = (expected[0], expected[1] - line, expected[2])
                check(
                    actual == expected,
                    (key, title, str(actual)[:220], str(expected)[:220]),
                )
        out[key] = row
        if row[4] is None:
            total += len(row[3][0])
            size += sum(map(len, row[3][1].values()))
        gc.collect()
    print(
        "previous" if older else "player" if path else "Linux",
        len(out),
        "cases",
        total,
        "dispatched events",
        size,
        "wire bytes",
    )
    check(len(out) == (51 if older else 224), len(out))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    for opt in ("previous", "player"):
        parser.add_argument("--" + opt, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    ref = suite()
    seen = set()
    for path in args.player + args.previous:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, ("duplicate image", path))
        seen.add(digest)
        print("checking", digest)
        suite(path, ref, path in args.previous)
        check(
            hashlib.sha256(path.read_bytes()).hexdigest() == digest,
            ("image changed", path),
        )
    print(f"PASS originals=1 players={len(args.player)} previous={len(args.previous)}")


if __name__ == "__main__":
    main()
