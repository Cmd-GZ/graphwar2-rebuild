#!/usr/bin/env python3
"""Compare packet tick estimates with an original Linux replay and player builds.

Decode the complete replay in each guest and run the backend through the
chosen pair, preserving file order. Time, entropy and the player profile are
test inputs. No real-time pacing or engine scene is implied.
"""

import argparse
import gc
import gzip
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_XMM0 as X0, UC_X86_REG_XMM1 as X1

from eval_oracle import linux_math_symbol
from event_codec_oracle import replay
from game_client_oracle import HIGH
from linux_oracle import _require as check, ROOT
from player_machine import DI, SI, DX, player_elf_machines
from replay_reader_oracle import SNAPSHOT, require_snapshot
from replay_seek_tail import Run, tables

TICK = 16_666_666
DELTAS = (1, 8_000_000, 9_000_000, 16_000_000, TICK, TICK + 1, TICK + 1, 17_000_000)


def captures():
    # Positive offsets only. Round half away from zero, matching Rust on this fixture.
    rows = [
        tuple(map(int, s.split()))
        for s in (ROOT / "fixtures/ticks.tsv").read_text(encoding="utf-8").splitlines()
        if s and not s.startswith("#")
    ]
    check(len(rows) == 113 and rows[0] == (0, 5))
    errors = []
    for ms, t in rows:
        check(ms >= 0)
        e = rows[0][1] + (60 * ms + 500) // 1000 - t
        if e:
            errors.append((ms, t, e))
    check(errors == [(117, 5, 7), (919, 59, 1), (974, 62, 1)])
    body = [
        json.loads(s)["TickReply"]["current_tick"]
        for s in (ROOT / "fixtures/protocol_match.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if s.startswith('{"TickReply"')
    ]
    check(body == [6, 61, 124])
    print(
        "capture fit",
        len(rows) - len(errors),
        "/",
        len(rows),
        "mismatches",
        errors,
        "independent format rows",
        len(body),
    )


def source():
    require_snapshot(SNAPSHOT)
    seen = files = pairs = requests = replies = 0
    rows = []
    for p in sorted(SNAPSHOT.iterdir()):
        if p.name in ("SHA256SUMS", "MANIFEST.tsv"):
            continue
        previous = state = None
        files += 1
        for i, line in enumerate(gzip.decompress(p.read_bytes()).splitlines(), 1):
            item = json.loads(line)
            seen += 1
            [(name, body)] = item["event"].items()
            if name == "GameStateInfo":
                state = body["game_state"]
            replies += name == "TickReply"
            requests += name == "TickRequest"
            if previous and previous[0] + 1 == item["tick"]:
                pairs += 1
                if previous[1] == "FunctionInfo" and name == "FunctionFire":
                    check(previous[2]["owner_id"] == body["soldier_id"])
                    check(previous[2]["corrected_function"] is None)
                    rows.append((p.name, i - 1, previous[0], item["tick"], state))
            previous = item["tick"], name, body
    print(files, seen, pairs, requests, replies, rows)
    check((files, seen, pairs, requests, replies) == (401, 103183, 681, 0, 0))
    [(filename, line, lo, hi, state)] = rows
    check(
        (filename, line, lo, hi, state)
        == ("1793884702", 739, 13116, 13117, "WaitingForFunctions")
    )
    return filename, lo, hi


class Clock(Run):
    def record(self, uc, pc, *args):
        if args[-1] == "I":
            check(uc.reg_read(DI) == self.backend)
            self.commands.append("I")
            self.ranges.append((uc.reg_read(SI), uc.reg_read(DX) & 0xFFFFFFFF))
        else:
            super().record(uc, pc, *args)

    def open_pair(self, pair):
        m, b = self.m, self.backend
        filename, a, z = pair
        if self.rebuilt:
            for name in ("sin", "cos", "tan", "exp", "log", "log10"):
                m.rounding[name] = linux_math_symbol(m.libm, name)
            host = m.host
            power = linux_math_symbol(m.libm, "pow", 2)

            def with_pow(u, name):
                if name != "pow":
                    return host(u, name)

                def read(r):
                    return unpack("<d", pack("<Q", u.reg_read(r) & ((1 << 64) - 1)))[0]

                u.reg_write(X0, unpack("<Q", pack("<d", power(read(X0), read(X1))))[0])

            m.host = with_pow
        else:
            m.bind_function_math()
        f = SNAPSHOT / filename
        data = [
            json.loads(line)["tick"]
            for line in gzip.decompress(f.read_bytes()).splitlines()
        ]
        n = len(data)
        check(n == 903 and data[738:740] == [a, z])
        incoming, buf = m.alloc(24), m.alloc(n * 80)
        m.wr(incoming, pack("<3Q", n, buf, n))
        for i, (t, payload) in enumerate(zip(data, replay(f), strict=True)):
            wire = m.alloc(len(payload))
            m.wr(wire, payload)
            self.call(self.decode, buf + 80 * i, wire, len(payload))
            check(HIGH <= m.rq(buf + 80 * i) < HIGH + 74)
            m.wr(buf + 80 * i + 72, pack("<Q", t))
        # This call builds every checkpoint for 903 records before it returns.
        self.call(self.start, b, incoming, timeout_us=120_000_000)
        check(m.rq(b + 24) == buf and m.rq(b + 32) == n)
        check(tables(m, b)["checkpoints"][0] == 10_808)
        self.queue = m.rq(self.client)
        m.modules = self.client + 64
        check(m.rq(m.rq(m.modules) + 48) == 22)
        if self.rebuilt:
            check(m.u32(m.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")) == 70)
            self.tick, self.gsm = (
                m.manager("tick_handler"),
                m.manager("game_state_manager"),
            )
            step, poll = [
                m.pick("::GraphwarTickHandler>::" + name)
                for name in ("tick", "get_time_to_tick")
            ]
        else:
            check(len(m.registry) == 22 and len(m.subscriptions) == 69)
            self.tick, self.gsm = m.registry[0][-1] + 24, m.registry[6][-1] + 24
            step, poll = 0x519840, 0x519450
        self.trace = []

        def seen(uc, pc, *_):
            check(uc.reg_read(DI) == self.tick)
            self.trace.append(("S" if pc == step else "Q", m.u32(self.tick + 64)))

        for pc in (step, poll):
            m.uc.hook_add(UC_HOOK_CODE, seen, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        print(self.rebuilt, [hex(x) for x in (self.frame, step, poll)])
        self.snapshot("open")
        self.step("toggle")
        check(self.logs[0]["clock"] == self.logs[0]["tick"] == 10808)
        self.step("frame")
        self.step("frame", (a - self.logs[-1]["clock"]) * TICK + 1)
        check(self.logs[-1]["clock"] == a and self.logs[-1]["tick"] == 10808)
        check(
            self.trace.count(("S", 10808)) == 1
            and sum(k == "S" for k, _ in self.trace) == 2308
        )
        # A one-shot catchup uses a synthetic clock. This is not the recorded frame cadence.
        self.logs.clear()
        age = 1
        for d in DELTAS:
            self.trace.clear()
            self.step("frame", d - age)
            self.logs[-1]["trace"] = self.trace[:]
            age = d
        return self.logs


def verify(rows, pair):
    _, a, z = pair
    check(len(rows) == len(DELTAS))
    for i, (row, d) in enumerate(zip(rows, DELTAS, strict=True)):
        check(row["ns"] == 2308 * TICK + d)
        check(row["calls"] == ["P", "C"] and not row["ranges"] and row["state"] == 2)
        check(row["frozen"] is None and row["base"] == -1526 * TICK)
        check(row["elapsed"] == (3834 + int(i >= 5)) * TICK)
        check(row["clock"] == (a if i < 5 else z), "clock tick")
        check(row["tick"] == (a if i < 6 else z), "player tick")
        check(row["cursor"] == (738 if i < 6 else 739), "cursor")
        expected = (
            [("Q", a)]
            if i < 5
            else ([("Q", a), ("S", a), ("Q", z)] if i == 5 else [("Q", z)])
        )
        check(row["trace"] == expected, "poll and tick calls")
        check(row["queues"] == [47 if i < 5 else 0 if i == 5 else 1, 0])
        if i == 0:
            check(row["events"][-1] == (738, 35, 10808))
        elif i == 6:
            check(row["events"] == [(739, 33, a)], "fire")
        else:
            check(not row["events"])


def controls(rows, pair):
    for i, field, val, msg in [
        (2, "clock", pair[2], "clock tick"),
        (4, "clock", pair[2], "clock tick"),
        (5, "cursor", 739, "cursor"),
        (6, "events", [], "fire"),
    ]:
        bad = rows.copy()
        bad[i] = {**bad[i], field: val}
        try:
            verify(bad, pair)
        except AssertionError as exc:
            check(str(exc) == msg, exc)
        else:
            raise AssertionError(("control accepted", i, field))


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--player", type=Path, action="append", required=True)
    args = cli.parse_args()
    if not __debug__:
        cli.error("machine checks require assertions")
    check(set(player_elf_machines(args.player).values()) == {62}, "Linux x86-64 players required")
    captures()
    pair = source()
    expected = None
    for path in [None, *args.player]:
        out = Clock(path).open_pair(pair)
        verify(out, pair)
        controls(out, pair)
        if path is None:
            expected = out
            for d, row in zip(DELTAS, out, strict=True):
                print(
                    d,
                    row["clock"],
                    row["tick"],
                    row["cursor"],
                    row["queues"],
                    row["trace"],
                    row["events"][-1:],
                )
        else:
            check(out == expected, "different full window")
        print("verified 8 frames and 4 controls")
        gc.collect()


if __name__ == "__main__":
    main()
