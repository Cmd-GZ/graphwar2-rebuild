#!/usr/bin/env python3
"""Which server calls can produce the five surviving p1_mid differences?

Run the real Linux server in a single Unicorn guest per case. Supply the
observed subscription and connection ID intervals and pin both RNGs. Recreate
the first opening, then vary only in-memory request delivery, time and EOF.
The script does not reproduce the original client, worker or OS schedule.
"""

import argparse
import gc
import json
from bisect import bisect_right
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

from hashmap_order_static import LEDGER, extract_orig_k0_sites
from id_lifetime_cases import CHACHA_PIN, SEED_A
from id_maker_oracle import LINUX, StateOracle
from legacy_room import RequestRoom
from linux_oracle import ROOT, SHA256
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP, player_elf_machines
from result_authority_player import OriginalRoom, subscriber_maps
from ring_join_timing import HELLO, HOST, V4, frame, frames
from room_opening_scene import opening
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const

if not __debug__:
    raise SystemExit("first_room_tail requires assertions")

FIRST, SECOND = unpack("<QQ", bytes.fromhex(SEED_A))
RNG = bytes.fromhex(CHACHA_PIN)
# G = GroupInfo, D = DFA cache, S = seen. The old observation stops at D.
THREE = "GDD"
SITES = {0x783DC6: "G", 0x778605: "D", 0x3C48E1: "S"}
FIRE_CALLERS = {0x476DD7: "removed", 0x475531: "request", 0x4709F1: "timer"}
PLAYER_CALLERS = {
    "handle_entity_removed_event": "removed",
    "request_fire_function": "request",
    "handle_tick": "timer",
}
PARSERS = {0x455EDE: "raw", 0x3C6003: "offset", 0x455F54: "corrected"}
UPDATE = frame("FunctionUpdateRequest", player_id=232, function="cos(x)")
FIRE = frame("FunctionFireRequest", player_id=232)
OTHER = frame("FunctionUpdateRequest", player_id=229, function="")
# A tuple element is one server tick. EOF is visible on the last step,
# including when there are still complete frames before it in the stream.
CASES = {
    "disconnect": ((b"",), "removed", 0, False),
    "inactive_update": ((OTHER,), "removed", 0, False),
    "update": ((UPDATE,), "removed", 1, False),
    "two_updates": ((UPDATE * 2,), "removed", 2, True),
    "fire": ((FIRE,), "request", 0, True),
    "both": ((UPDATE + FIRE,), "request", 1, True),
    "split": ((UPDATE, FIRE, b""), "request", 1, True),
    "deadline": ((b"", b"", b""), "timer", 0, True),
}


def profile(pid, skin, face, hat, rank):
    return b"".join(
        [
            frame("NameRequest", entity_id=pid, name="Test"),
            *(
                frame(k + "GraphicsRequest", entity_id=pid, graphics_str=v)
                for k, v in zip(("Skin", "Face", "Hat"), (skin, face, hat))
            ),
            frame("RankRequest", entity_id=pid, rank=rank),
        ]
    )


OPEN = (
    frame("GameNameRequest", game_name="Test") + HELLO,
    frame("NewPlayerRequest", connection_id=228),
    profile(229, "yellow", "regular_eyes", "soldier_helmet", 0),
    frame("TimeModeChangeRequest"),
    frame("TimeModeChangeRequest"),
    frame("NewBotRequest", connection_id=228, level=100),
    profile(232, "bot_3", "no_face", "no_hat", None),
    frame("GameStartRequest"),
)


def entropy(m, u):
    assert u.reg_read(DI) == 318
    n = u.reg_read(DX)
    assert n in (0, 32)
    if n:
        m.wr(u.reg_read(SI), RNG)
        m.seeded += 1
    return n


@lru_cache(None)
def sites():
    rows, _ = extract_orig_k0_sites()
    assert len(rows) == 75
    return {site["addr"]: site for site in rows}


def baseline():
    ledger = [
        s.split("\t")
        for s in LEDGER.read_text().splitlines()
        if s.startswith("server_p1\t")
    ]
    assert [int(v[1]) for v in ledger] == list(range(137))
    assert (
        sha256("\n".join(v[4] for v in ledger).encode())
        .hexdigest()
        .startswith("ad0d81f83fcffbf7")
    )
    return ledger


def setting(m, u):
    pid, base, n, ptr, size = (u.reg_read(r) for r in (SI, DX, CX, R8, R9))
    assert n < 1024 and (not ptr or size < 1024)
    raw = m.rd(base, n) if n else b""
    corrected = (m.rd(ptr, size) if size else b"") if ptr else None
    m.set_calls.append((m.count(), pid & 0xFFFFFFFF, raw, corrected))


def parse_arg(m, u, label):
    cap, p, n = unpack("<3Q", m.rd(u.reg_read(SI), 24))
    assert n <= cap < 1024
    text = m.rd(p, n) if n else b""
    num, _, _, corrected = m.set_calls[-1]
    if label == "offset":
        assert m.count() >= 136
    else:
        assert num == m.count() and (corrected is not None) == (label == "corrected")
        assert text == (corrected or b"")
    return text


class Reference(OriginalRoom):
    first_subscription = 20
    ident = LINUX
    eof = False
    seeded = 0

    def start_thread(self):
        self.log = []
        self.calls_seen = []
        self.set_calls = []
        self.inputs = []
        self.trace(0x455E30, lambda u, pc: setting(self, u))
        for pc in sites():
            self.trace(pc, self.write_key)
        for pc in (0x470EB0, 0x4ED670, 0x3C2BC0):
            self.trace(pc, self.entry)
        super().start_thread()
        assert self.count() == 115

    def count(self):
        assert self.rq(self.ptr + 8) == SECOND
        assert self.rq(self.ptr) == FIRST + len(self.log)
        return len(self.log)

    def write_key(self, u, pc):
        site = sites()[pc]
        p = u.reg_read(getattr(x86_const, "UC_X86_REG_" + site["reg"].upper()))
        if not self.log:
            self.ptr = p
        assert self.ptr == p
        self.count()
        for _ in range(site["delta"]):
            sub = self.subscriptions[-1][1] if pc == 0x3D4D3A else "-"
            self.log.append((pc, site["delta"], sub))

    def entry(self, u, pc):
        ret = self.rq(u.reg_read(SP))
        if pc == 0x470EB0:
            label = FIRE_CALLERS[ret]
        elif pc == 0x4ED670:
            label = PARSERS[ret]
            self.inputs.append(parse_arg(self, u, label))
        else:
            assert ret == 0x47182B
            label = "shot"
        self.calls_seen.append((self.count(), label))

    def read(self, u, peek):
        if self.eof and not self.bufs.get(HOST):
            assert peek
            u.reg_write(DX, 0)
            return 0
        return super().read(u, peek)

    def drive(self, t, accepted, data):
        row = self.step(t, accept=accepted, receive=[(HOST, data)])
        assert row["closed"] == ([HOST] if self.eof else [])
        return row["stream"]

    def tail(self):
        expected = [(int(v[2], 16), int(v[3]), v[5]) for v in baseline()]
        assert self.log[:136] == expected[:136]
        return "".join(SITES[p] for p, d, _ in self.log[136:])


class Rebuild(RequestRoom):
    first_subscription = 20
    eof = False
    seeded = 0

    def host(self, u, name):
        if name == "syscall":
            return entropy(self, u)
        if name == "recv" and self.eof and not self.bufs.get(HOST):
            return 0
        if name in ("shutdown", "close"):
            self.closed.append(name)
        return super().host(u, name)

    def count(self):
        assert self.rq(self.ptr + 8) == SECOND
        assert self.rq(self.ptr) == FIRST + 115 + len(self.log)
        return 115 + len(self.log)

    def monitor(self):
        self.log = []
        self.calls_seen = []
        self.set_calls = []
        self.inputs = []
        self.ptr = self.tls + self.pick(
            "::RandomState>::new::KEYS::{K#0}::{closure#1}::__RUST_STD_INTERNAL_VAL"
        )
        assert self.count() == 115
        self.names = sorted(self.symbols)
        self.addresses = [a for a, _ in self.names]
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.key, begin=self.ptr, end=self.ptr + 15)
        for owner, method in [
            ("GraphwarGameStateManager", "fire_functions"),
            ("GraphwarFunctionManager", "set_function"),
            ("MathFunction", "new"),
            ("GraphwarShotCalculator", "calculate_shot_results"),
        ]:
            pc = self.pick("::" + owner + ("::" if self._legacy else ">::") + method)
            self.uc.hook_add(UC_HOOK_CODE, self.entry, method, begin=pc, end=pc)
        self.uc.ctl_flush_tb()

    def name(self, pc):
        i = bisect_right(self.addresses, pc) - 1
        assert i >= 0
        return self.names[i][1].replace(">::", "::")

    def key(self, u, access, p, n, v, _):
        assert (p, n, v) == (self.ptr, 8, FIRST + self.count() + 1)
        owner = self.name(u.reg_read(IP))
        tags = {
            "GraphwarPathCalculator::calculate_paths": "P",
            "captures::GroupInfoInner::add_first_group": "G",
            "hybrid::dfa::Cache::new": "D",
            "GraphwarShotCalculator::remove_duplicate_hits": "S",
            "GraphwarShotCalculator::calculate_shot_results": "S",
        }
        (tag,) = [v for k, v in tags.items() if owner.endswith("::" + k)]
        self.log.append(tag)

    def entry(self, u, pc, size, method):
        if method == "set_function":
            return setting(self, u)
        src = self.name(self.rq(u.reg_read(SP)) - 1)
        if method == "fire_functions":
            assert "::GraphwarGameStateManager::" in src
            label = PLAYER_CALLERS[src.rsplit("::", 1)[1]]
        elif method == "new":
            if src.endswith("::GraphwarShotCalculator::calculate_function_offset_str"):
                label = "offset"
            else:
                assert src.endswith("::GraphwarFunctionManager::set_function")
                label = "corrected" if self.set_calls[-1][3] is not None else "raw"
            self.inputs.append(parse_arg(self, u, label))
        else:
            assert src.endswith("::GraphwarGameStateManager::fire_functions")
            label = "shot"
        self.calls_seen.append((self.count(), label))

    def drive(self, t, accepted, data):
        self.closed = []
        row = self.step_wire(t, accepted, {HOST: data})
        assert self.closed == (["shutdown", "close"] if self.eof else [])
        return row

    def tail(self):
        assert self.log[:21] == list("P" * 9 + THREE * 4)
        return "".join(self.log[21:])


def run(path, case):
    if path is None:
        with patch.object(StateOracle, "entropy", entropy):
            m = Reference(SECOND, first=FIRST)
    else:
        m = Rebuild(path, SECOND, first=FIRST)
        m.monitor()
    # Leave 19 backend and 120 client, recorder and re-subscription IDs
    # outside this isolated guest. Check all 88 server subscription keys.
    layout = subscriber_maps(m)
    assert sorted(i for _, values in layout.values() for i in values) == list(
        range(20, 108)
    )
    assert m.u32(m.ident) == 108
    m.wr(m.ident, pack("<I", 228))
    records = []

    def step(t, packet, eof=False):
        m.eof = eof
        incoming = m.drive(t, [(HOST, V4)] if t == 1 else [], packet)
        assert not any(m.bufs.values())
        assert set(m.writes) <= {HOST}
        down = m.writes.get(HOST, b"")
        records.append((t, m.count(), m.u32(m.ident), incoming, down))
        return frames(down)

    tags = []
    for i, data in enumerate(OPEN, 1):
        notifications = step(i, data)
        tags.extend(
            dict(dir="tx", role="server#1", raw=json.dumps(x)) for x in notifications
        )
    fixture = json.loads(
        (ROOT / "fixtures/room_opening_truth.jsonl").read_text().splitlines()[0]
    )
    assert (
        fixture.pop("case") == "A"
        and fixture["notifications"] == 141
        and fixture["turns"] == [[232, 233]]
    )
    assert opening(tags, 1, 2) == fixture
    (due,) = [
        x["EndOfTurnInfo"]["end_of_turn_tick"]
        for x in notifications
        if "EndOfTurnInfo" in x
    ]
    assert due == 10808 and m.count() == 136 and m.seeded == 1
    packets, cause, updates, compatible = CASES[case]
    start = due - 2 if cause == "timer" else len(OPEN)
    for j, data in enumerate(packets, 1):
        step(start + j, data, j == len(packets))
    tail = m.tail()
    assert m.count() == 136 + len(tail)
    assert tail == THREE * (updates + 2 * (cause != "removed")) + "S"
    assert tail.startswith("GDDGD") == compatible
    base = 136 + 3 * updates
    calls = [(i, "raw") for i in range(124, base, 3)] + [(base, cause)]
    if cause != "removed":
        calls.extend([(base, "offset"), (base + 3, "corrected")])
    calls.append((m.count() - 1, "shot"))
    assert m.calls_seen == calls, (m.calls_seen, calls)
    assert len(m.set_calls) == 4 + updates + (cause != "removed")
    assert sorted(row[1] for row in m.set_calls[:4]) == [230, 231, 233, 234]
    assert all(row[1] == 233 for row in m.set_calls[4:])
    assert m.inputs[: 4 + updates] == [b""] * (4 + updates)
    if cause != "removed":
        assert m.inputs[-2] == (b"cos(x)" if updates else b"")
    if cause == "timer":
        assert [r[1] for r in records[-3:]] == [136, 143, 143]
    print(case, cause, m.count(), tail, sum(len(row[4]) for row in records))
    return layout, records, m.calls_seen, tail, m.set_calls, m.inputs


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    args = ap.parse_args()
    if any(v != 62 for v in player_elf_machines(args.player).values()):
        ap.error("require Linux x86-64")
    print("Linux original", SHA256)
    expected = {}
    for path in [None, *args.player]:
        for case in CASES:
            result = run(path, case)
            if path is None:
                expected[case] = result
            else:
                assert result == expected[case], (case, path)
            gc.collect()
    print("PASS", len(CASES), "server paths, original and", len(args.player), "players")


if __name__ == "__main__":
    main()
