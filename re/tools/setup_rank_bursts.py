#!/usr/bin/env python3
"""Linux setup rank lifetime and the two empty-icon call sites.

Use synthetic reads, actual dispatch, queue, managers, row maps and rank code.
Godot objects and lookup results are stand-ins. Stop at the first leader check.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu, _require as check
from player_machine import CX, DI, DX, R8, SI, SP, player_elf_machines
from server_connection_oracle import frame
from setup_receive_order import Burst, D, L, P, PID, T, U
from setup_rows_oracle import RANK_WRITES, ROW_CALLS


def rank(value):
    return frame("RankInfo", entity_id=PID, rank=value)


def classify(sites, merged):
    check(set(sites) == set(RANK_WRITES.values()), sites)
    a, b, c = (sites[k] for k in ("no_rank", "no_texture", "hit"))
    check((a == b) == merged and c not in (a, b), ("wrong rank branches", sites, merged))


class Ranks(Burst):
    def __init__(self, path):
        self.sites = {}
        self.routes = {}
        self.args = Counter()
        self.events_at_pop = []
        super().__init__(path)
        self.entry = 0x4C2140 if self.original else self.m.pick("::GraphwarSetupControl>::update_rank")
        self.target = 0x3A01A0 if self.original else self.m.pick("::Object>::call::<&str>")
        check(self.empty_icon == "res://hats//no_hat.svg")

    def value(self):
        m = self.m
        table = self.refs[-1] + 48
        entries = [(m.u32(p), m.u32(p + 4)) for p in LinuxOracle.buckets(m, table, 8)]
        check(m.rq(table + 24) == len(entries) <= 1)
        if entries:
            [(pid, rank)] = entries
            check(pid == PID)
            return rank
        return None

    def pop(self, u, access, p, n, v, data):
        old = len(self.seq)
        super().pop(u, access, p, n, v, data)
        if len(self.seq) == old or self.seq[-1] not in ("Q14", "Q67"):
            return
        m = self.m
        base, head, cap = (m.rq(m.queue + i) for i in (32, 40, 24))
        ptr = base + 72 * ((head - 1) % cap)
        tag = self.seq[-1]
        payload = None
        if tag == "Q14":
            check(m.u32(ptr + 8) == PID)
        else:
            check(m.u32(ptr + 16) == PID)
            exists = m.u32(ptr + 8)
            check(exists in (0, 1))
            if exists:
                payload = m.u32(ptr + 12)
        self.events_at_pop.append((tag, payload, self.value()))

    def node(self, u):
        if self.text(u, CX, R8) != "RankIcon":
            return super().node(u)
        check(self.row_name == self.nodes[u.reg_read(SI)])
        check(self.m.rq(self.refs[-1] + 16) == 0 and self.icon is None)
        super().node(u)
        self.icon = self.m.rq(u.reg_read(DI) + 8)

    def caller(self, target):
        m = self.m
        ret = m.rq(m.uc.reg_read(SP))
        at = ret + int.from_bytes(m.rd(ret - 4, 4), "little", signed=True)
        if m.rd(ret - 5, 1) == b"\xe8":
            check(at == target)
            return ret - 5
        check(m.rd(ret - 6, 2) == b"\xff\x15" and m.rq(at) == target)
        return ret - 6

    def log(self, *a):
        m = self.m
        u = m.uc
        if a[0] == "rank":
            check(u.reg_read(DI) & 0xFFFFFFFF == PID and self.row_name is None)
            self.row_name = self.nodes[u.reg_read(SI)]
            self.pc = self.caller(self.entry)
            client = self.backend + 0x1F8
            registry = m.rq(client + 64)
            check(registry == self.refs[2])
            arg = {registry: "registry", client: "client"}[u.reg_read(CX)]
            if self.original:
                check(arg == "registry")
            self.args[arg] += 1
        if a[:2] == ("texture", "RankIcon"):
            check(self.write is None and self.icon == m.rq(u.reg_read(SI)))
            check(m.rq(self.refs[-1] + 16) == 1)
            check(m.rd(u.reg_read(DX), u.reg_read(CX)) == b"set_texture")
            pc = self.caller(self.target)
            value = self.value()
            kind = "no_rank" if value is None else "no_texture" if value >= 22 else "hit"
            expected = self.empty_icon if kind != "hit" else f"res://ranks/rank_{value}.svg"
            check(a[2] == expected and self.sites.setdefault(kind, pc) == pc)
            if self.original:
                check(RANK_WRITES[pc] == kind)
            self.write = (self.row_name, kind, a[2])
        super().log(*a)

    def show(self, label, expected, visible, *bursts):
        self.events_at_pop = []
        self.row_name = self.icon = self.write = None
        record = self.display(label, *bursts)
        check(record["pending"] == 0 and self.value() == expected, (record, self.value()))
        if visible:
            [(team, row)] = record["rows"]
            check(team == visible and self.write and self.write[0] == row)
            route = team - 1, ("new", row, team) in record["events"]
            check(self.routes.setdefault(route, self.pc) == self.pc)
            if self.original:
                check(self.pc == ROW_CALLS[route][2])
        else:
            check(not record["rows"] and self.write is self.row_name is self.icon is None)
        record.update(popped=self.events_at_pop, rank=self.value(), wrote=self.write)
        return record


def run(path, merged, negative):
    r = Ranks(path)
    out = []

    def show(*args):
        out.append(r.show(*args))
        return out[-1]

    show("enter", None, 2, P + T)
    for value in (*range(22), 22, 0xFFFFFFFF, None, None):
        move = {4: U, 6: T}.get(value, b"")
        event = show("set", value, 1 if value in (4, 5) else 2, move + rank(value))
        check(event["popped"] == [("Q67", value, value)])
    event = show("repeat", 6, 2, rank(7) + rank(7) + rank(6))
    check(event["popped"] == [("Q67", n, 6) for n in (7, 7, 6)])
    show("unassigned", 6, 0, L)
    show("switch", 6, 1, U)
    show("gone", None, 0, D)
    show("rank-first", 5, 0, rank(5))
    show("rejoin", 5, 2, P + T)
    show("same-burst", None, 0, D + rank(5) + P + T)
    retained = show("restore", None, 2, P + T)["rows"]
    event = show("two-bursts", 7, 2, D, rank(7) + P + T)
    check(event["rows"] == retained and event["popped"] == [("Q14", None, None), ("Q67", 7, 7)])
    data = D + rank(5)
    check((len(D), len(data)) == (39, 82))
    for cut in range(len(data) + 1):
        # Re-establish a live row at rank 7, then advance twice without
        # refreshing. Restore player and team only after the second pump.
        turn = r.turn(rank(7))
        check(turn in ("Q0 R67 Q67", "Q0 R67 Q1 Q67") and r.value() == 7, (cut, turn, r.value()))
        survives = len(D) <= cut < len(data)
        event = show(cut, 5 if survives else None, 2, data[:cut], data[cut:], P + T)
        event["reset"] = turn
        check(event["rows"] == retained)
        joint = "Q0 R14 R67 Q14 Q67 Q25 Q6"
        expected_dispatch = (
            ["Q0", joint]
            if cut < len(D)
            else ["Q0 R14 Q14 Q25 Q6", "Q0 R67 Q67"]
            if survives
            else [joint, "Q0"]
        )
        check(event["dispatch"] == expected_dispatch + ["Q0 R13 R24 Q13 Q24"], event)
        expected = [("Q14", None, 7 if survives else 5), ("Q67", 5, 5 if survives else None)]
        check(event["popped"] == expected, (cut, event))
    check(len(out) == 119 and Counter(x["rank"] for x in out[-83:]) == {None: 40, 5: 43})
    check(set(r.routes) == set(ROW_CALLS))
    check(sum(r.args.values()) == sum(x["wrote"] is not None for x in out))
    classify(r.sites, merged)
    if negative:
        try:
            classify(r.sites, not merged)
        except AssertionError:
            pass
        else:
            raise AssertionError("opposite role accepted")
    stamp = SHA256 if r.original else sha256(path.read_bytes()).hexdigest()
    result = sha256(json.dumps(out, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    print(
        stamp,
        f"entry={r.entry:#x}",
        dict(r.args),
        *(f"team{t + 1}{'new' if n else 'kept'}={r.routes[t, n]:#x}" for t, n in sorted(r.routes)),
        *(f"{k}={r.sites[k]:#x}" for k in sorted(r.sites)),
        result,
        flush=True,
    )
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", action="append", type=Path, default=[], help="merged empty-icon write")
    ap.add_argument("--player", action="append", type=Path, default=[], help="separate empty-icon writes")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    libs = player_elf_machines(args.previous, args.player)
    check(all(arch == 62 for arch in libs.values()), "Linux x86-64 required")
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        original = run(None, False, args.negative)
    for path in libs:
        gc.collect()
        actual = run(path, path in args.previous, args.negative)
        for x, y in zip(original, actual, strict=True):
            check(x == y, (x, y))
    print(
        f"PASS original=1 previous={len(args.previous)} players={len(args.player)}",
        f"negative={args.negative} 119 refreshes, 83 cuts, 43 ranks survive",
    )


if __name__ == "__main__":
    main()
