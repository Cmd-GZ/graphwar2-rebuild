#!/usr/bin/env python3
"""Separate live recorder subscriptions, historical events and injected replay events.

All code runs in Unicorn. Only generated messages enter the replay experiment.
Stop at the worker launcher, before any thread runs. Godot file I/O is mocked.
"""

import argparse
from collections import Counter
from contextlib import redirect_stderr
from io import StringIO
import gc
import gzip
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

from event_layout_oracle import encode
from game_client_oracle import HIGH
from game_recorder_oracle import OUT
from id_maker_oracle import StateOracle
from linux_oracle import LinuxOracle, _require as check
from player_machine import BotLaunch, DI, DX, SI, SP
from replay_corpus_pair import select
from replay_reader_oracle import Reader, SNAPSHOT, require_snapshot
from replay_seek_tail import Run
import replay_profile_chain as chain

PLAYER = {"PlayerInfo": {"player_id": 7, "connection_id": 5}}
SKIN = {"SkinGraphicsInfo": {"entity_id": 7, "graphics_str": "bot_3"}}
TURN = {"TurnInfo": {"player_id": 7, "soldier_id": 101}}
REMOVED = {"EntityRemoved": {"entity_id": 7}}
END = {"PlayerInfo": {"player_id": 8, "connection_id": 5}}
BOT = {"BotAdded": {"connection_id": 5, "player_id": 7, "level": 55}}
OTHER = {"BotAdded": {"connection_id": 5, "player_id": 8, "level": 55}}
CASES = (
    ("appearance", [], 0, False),
    ("other-owner", [OTHER], 1, False),
    ("removed", [BOT, REMOVED], 0, False),
    ("same-owner", [BOT], 1, True),
)


def names():
    rows = [
        json.loads(line)
        for line in (OUT.parent / "event_layout_truth.jsonl").read_text().splitlines()
    ]
    check([r["tag"] for r in rows] == list(range(74)), "event tags")
    return {
        next(iter(event)) if isinstance(event, dict) else event: r["tag"]
        for r in rows
        for event in [json.loads(r["event"])]
    }


def recorder(reader, tags):
    # Reader initializes both Linux and Android recorder probes.
    expected = json.loads(OUT.read_text().splitlines()[0])["subscriptions"]
    check([list(row) for row in reader.subs] == expected, "recorder registration order")
    accepted = {tag for tag, _, _ in reader.subs}
    check(len(accepted) == 32 and 43 in accepted and not ({9, 10} & accepted))
    counts = [reader.record("event", 1, encode(e))["length"] for e in [PLAYER, BOT, TURN]]
    check(counts == [2, 2, 3], "BotAdded queue delivery")
    data = reader.record("root_a")["plain"]
    saved = [tags[next(iter(json.loads(line)["event"]))] for line in data.splitlines()]
    check(saved == [30, 13, 43], "saved event tags")
    print("Linux + Android 32 subscriptions; Linux saved", saved)
    return accepted


def inventory(reader, tags, accepted):
    with redirect_stderr(StringIO()):
        require_snapshot(SNAPSHOT)
    files, rows = Counter(), Counter()
    pool = {
        reader.rd(reader.rq(p), reader.rq(p + 8)).decode()
        for p in range(0x959CD8, 0x959D78, 16)
    }
    check(len(pool) == 10, "Linux name table")
    totals = Counter()
    tested = False
    for ref, blob in select(True):
        events = []
        for line in gzip.decompress(blob).splitlines():
            (item,) = json.loads(line)["event"].items()
            events.append(item)
        check(len(events) == ref["count"], "replay length")
        kinds = [tags[kind] for kind, _ in events]
        rows.update(kinds)
        files.update(set(kinds))
        files["all"] += 1
        files["empty"] += int(not events)
        skins = sum(
            kind == "SkinGraphicsInfo" and data["graphics_str"] in chain.STYLES
            for kind, data in events
        )
        files["styles"] += int(bool(skins))
        files["style_rows"] += skins
        result = chain.inspect(events, pool)
        if not tested and result["FIPA", True]:
            chain.controls(events, pool)
            tested = True
        totals.update(result)
    check(
        set(rows) == accepted and (files["all"], files["empty"], rows.total()) == (401, 2, 103183)
    )
    check((files[43], rows[43], rows[10], rows[9]) == (381, 1494, 0, 0))
    check((files["styles"], files["style_rows"]) == (185, 1453))
    check(tested, "no complete profile match for controls")
    chain.verify(totals)
    print(
        "401 files (2 empty), 103183 events; 381 with 1494 turns; 185 with 1453 bot-style skins; no BotAdded/NewBotRequest"
    )


def read_events(reader, msgs, tags):
    plain = "".join(encode({"event": e, "tick": i}) + "\n" for i, e in enumerate(msgs, 1))
    dest, n = reader.load("synthetic", gzip.compress(plain.encode(), mtime=0))
    check(n == len(msgs))
    for i, msg in enumerate(msgs):
        p = reader.rq(dest + 8) + 80 * i
        tag = tags[next(iter(msg))]
        check((reader.rq(p) - HIGH, reader.u32(p + 72)) == (tag, i + 1))
        # Serialize at the VM boundary so no string pointers cross guests.
        reader.encode(p)
        data = reader.rd(reader.rq(reader.result + 8), reader.rq(reader.result + 16))
        check(json.loads(data) == msg, "reader changed payload")
        yield tag, data


class StopAtLaunch(Exception):
    pass


class Synthetic(Run):
    def record(self, u, pc, *args):
        if args[-1] == "I":
            self.ranges.append((u.reg_read(SI), u.reg_read(DX) & 0xFFFFFFFF))
        else:
            super().record(u, pc, *args)


def play(rows, expected_bots, should_launch, path, previous):
    run = Synthetic(path)
    m = run.m
    if path is None:
        for addr, name in m.imports.copy().items():
            if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "syscall"):
                del m.imports[addr]
                m.hook(addr, StateOracle.entropy.__get__(m) if name == "syscall" else lambda _: 0)
    n = len(rows)
    incoming, buf = m.alloc(24), m.alloc(80 * n)
    m.wr(incoming, pack("<3Q", n, buf, n))
    for i, (tag, data) in enumerate(rows):
        src = m.alloc(len(data))
        m.wr(src, data)
        run.call(run.decode, buf + 80 * i, src, len(data))
        check(m.rq(buf + 80 * i) == HIGH + tag, "event decode")
        m.wr(buf + 80 * i + 72, pack("<II", i + 1, 0))
    evidence = []
    add, turn, spawn = 0x478FC0, 0x479520, 0x438D20
    if path:
        owner = "::GraphwarComputerPlayerManager>::"
        add = m.pick(owner + "add_computer_player")
        turn = m.pick(owner + "handle_turn_info_event")
        launcher = BotLaunch(m)
        spawn = launcher.entry

    # Check ownership and count independently of whether the registered
    # callback actually reaches handle_turn_info_event.
    (last_turn,) = (i for i, (tag, _) in enumerate(rows) if tag == 43)
    remote = (
        m.pick("::GraphwarRemoteEventHandler>::handle_server_remote_event") if path else 0x3E2830
    )
    owners = []

    def hit(u, pc, *_):
        if pc == remote:
            if m.rq(u.reg_read(DI)) == HIGH + 43:
                check(m.rq(run.backend + 8) == last_turn)
                [key] = [p for p in LinuxOracle.buckets(m, run.client + 16, 56) if m.rq(p) == 43]
                [entry] = LinuxOracle.buckets(m, key + 8, 24)
                owner = m.rq(m.rq(entry + 8)) + 24
                owners.append(owner)
                check(m.rq(owner + 48) == expected_bots, "bot count before turn")
            return
        if pc == spawn:
            if not path:
                check(m.rq(u.reg_read(SP)) == 0x479DA9, "spawn return")
            job = launcher.job(m, u) if path else m.rq(u.reg_read(SP) + 8)
            check(unpack("<6I", m.rd(job + 104, 24)) == (7, 101, 55, 40, 5, 15), "job")
            evidence.append("launch")
            raise StopAtLaunch
        ptr = u.reg_read(DI)
        check(m.rq(ptr - 8) == 2**64 - 1, "bot manager borrow")
        if pc == add:
            check(m.rq(ptr + 48) == 0, "initial bot count")
            evidence.append("add")
        else:
            check(owners == [ptr], "callback receiver")
            check(unpack("<QII", m.rd(u.reg_read(SI), 16)) == (HIGH + 43, 7, 101))
            check(m.rq(ptr + 48) == expected_bots, "bot count at turn")
            evidence.append("turn")

    for pc in (remote, add, turn, spawn):
        m.uc.hook_add(UC_HOOK_CODE, hit, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    try:
        run.call(run.start, run.backend, incoming)
    except StopAtLaunch:
        pass
    check(len(owners) == 1, "single TurnInfo")
    check(run.ranges == [(0, n)], ("checkpoint range", run.ranges))
    check(
        [(i, tag) for i, tag, _ in run.injected] == [(i, t) for i, (t, _) in enumerate(rows[:-1])]
    )
    expected = ["add" for tag, _ in rows if tag == 10]
    if not previous:
        expected += ["turn"] + ["launch"] * should_launch
    check(evidence == expected, ("bot delivery", evidence, expected))
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    check(__debug__, "run without -O for the upstream probes")
    for path in args.previous + args.player:
        check(path.is_file(), "missing player binary")
    check(
        not any(p.samefile(old) for p in args.player for old in args.previous), "duplicate players"
    )
    tags, reader = names(), Reader()
    check((len(tags), tags["NewBotRequest"], tags["BotAdded"], tags["TurnInfo"]) == (74, 9, 10, 43))
    inventory(reader, tags, recorder(reader, tags))
    for label, middle, bots, launch in CASES:
        rows = list(read_events(reader, [PLAYER, SKIN, *middle, TURN, END], tags))
        for role, paths in (
            ("original", [None]),
            ("player", args.player),
            ("previous", args.previous),
        ):
            for path in paths:
                gc.collect()
                evidence = play(rows, bots, launch, path, role == "previous")
                print(role, label, evidence)


if __name__ == "__main__":
    main()
