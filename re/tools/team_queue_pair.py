"""Compare team selection, repeated actions, queue scopes, and callback failures in two Linux ELFs."""

import argparse
import hashlib
import json
import struct
from pathlib import Path
from typing import NamedTuple

from campaign_dispatch import calls, function_insns
from linux_oracle import _require as check
from player_machine import Machine, DI, SI, R8, IP, SP
from unicorn.x86_const import UC_X86_REG_R12, UC_X86_REG_R13, UC_X86_REG_R15
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ

REF = Path(".reference/game/libgraphwarrust.so")
HIGH, MAX, U64 = 1 << 63, (1 << 32) - 1, (1 << 64) - 1


def words(*v):
    return struct.pack("<" + "Q" * len(v), *v)


class InlinePush(NamedTuple):
    selector: int
    deque: int
    staged: int
    reg: int
    slot: int


def inline_dispatch(m, body, push, method):
    """Resolve a single call or identify the borrow, payload and both queue arms."""
    sites = [pc for pc, _, target in calls(m, body) if target == push]
    if sites:
        check(len(sites) == 1, "multiple Team pushes")
        return None
    # In optimized 1.96 builds the three callers may each inline add_event.
    reg, slot, deque, staged, payload = {
        "remove_from_team": (
            "r15",
            16,
            "rcx",
            "r14",
            [
                ("mov", "dword ptr [rsp + 0x18], r14d"),
                ("lea", "rax, [r12 + 0x1a]"),
                ("mov", "qword ptr [rsp + 0x10], rax"),
            ],
        ),
        "add_to_team": (
            "r12",
            0,
            "rcx",
            "r14",
            [
                ("mov", "dword ptr [rsp + 8], r15d"),
                ("mov", "r15, rax"),
                ("mov", "byte ptr [rsp + 0xc], r14b"),
                ("add", "rax, 0x19"),
                ("mov", "qword ptr [rsp], rax"),
            ],
        ),
        "send_all_info_events": (
            "r13",
            24,
            "rax",
            "r15",
            [
                ("mov", "eax, dword ptr [rcx - 8]"),
                ("movzx", "ecx, byte ptr [rcx - 4]"),
                ("mov", "dword ptr [rsp + 0x20], eax"),
                ("mov", "byte ptr [rsp + 0x24], cl"),
                ("mov", "qword ptr [rsp + 0x18], r15"),
            ],
        ),
    }[method]
    code = list(function_insns(m, body))
    ops = [(x.mnemonic, x.op_str) for x in code]
    block = [
        ("mov", f"qword ptr [{reg} + 0x10], 0xffffffffffffffff"),
        *payload,
        ("cmp", f"byte ptr [{reg} + 0x50], 0"),
    ]
    hits = [i for i in range(len(ops)) if ops[i : i + len(block)] == block]
    check(len(hits) == 1, ("inline Team dispatch", method))
    i = hits[0] + len(block)
    check(i + 1 < len(code) and code[i].mnemonic == "je", "inline buffering branch")
    check(ops[i + 1] == ("mov", f"{staged}, qword ptr [{reg} + 0x48]"), "staged length")
    target = code[i].operands[0].imm
    check(
        [op for ins, op in zip(code, ops) if ins.address == target]
        == [("mov", f"{deque}, qword ptr [{reg} + 0x18]")],
        "deque capacity",
    )
    base = {"r12": UC_X86_REG_R12, "r13": UC_X86_REG_R13, "r15": UC_X86_REG_R15}[reg]
    return InlinePush(code[i - 1].address, target, code[i + 1].address, base, slot)


class Test(Machine):
    def host(self, u, name):
        if name in ("__cxa_thread_atexit_impl", "pthread_atfork", "__register_atfork"):
            return 0
        return super().host(u, name)

    def __init__(self, path, reference):
        super().__init__(path, reference=reference)
        self.ref = reference
        self.entry = {}
        for name, pc in zip(
            (
                "new",
                "add_to_team",
                "remove_from_team",
                "get_team",
                "get_most_empty_team",
                "send_all_info_events",
                "handle_entity_removed_event",
            ),
            (0x3C1FC0, 0x3C17D0, 0x3C1980, 0x3C2120, 0x3C1B40, 0x3C1CF0, 0x3C1F40),
        ):
            self.entry[name] = (
                pc if reference else self.pick("::GraphwarTeamManager>::" + name)
            )
        self.push = (
            0x3D3530 if reference else self.pick("::GraphwarEventQueue>::add_event")
        )
        self.pump = (
            0x3D3630
            if reference
            else self.pick("::GraphwarEventHandler>::process_events")
        )
        self.queue = self.alloc(88)
        self.handler = self.alloc(56)
        self.container = self.alloc(72)
        ff = self.alloc(16)
        self.wr(ff, bytes([255]) * 16)
        empty = words(ff, 0, 0, 0, 12345, 67890)
        self.wr(self.queue, words(2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        self.wr(self.handler, words(self.queue) + empty)
        self.wr(self.container, words(1, 2, 0) + empty)
        self.rc = self.invoke(
            self.entry["new"], self.handler, self.queue, self.container
        )
        self.obj = self.rc + 24
        assert self.rd(self.rc, 48) == words(
            1, 4, 0, self.rc, self.queue, self.container
        )
        self.table = self.rq(self.obj + 24) + 24
        print("team seeds", self.rd(self.table + 32, 16).hex())
        self.cb = {}
        for b in self.buckets(self.handler + 8, 56):
            tag = self.rq(b)
            (env,) = self.buckets(b + 8, 24)
            self.cb[tag] = (self.rq(self.rq(env + 16) + 32), self.rq(env + 8))
        assert sorted(self.cb) == [5, 14], self.cb
        print("callbacks", {k: hex(pc) for k, (pc, _) in self.cb.items()})

    def buckets(self, table, stride):
        ctrl, mask = struct.unpack("<QQ", self.rd(table, 16))
        assert mask < 1024
        for i, v in enumerate(self.rd(ctrl, mask + 1)):
            if v < 128:
                yield ctrl - (i + 1) * stride

    def start(self):
        self.path = []
        self.events = []
        self.reads = []
        self.resend = []
        self.panic = []
        self.read_sites = set()
        self.names = {
            self.rc: "S",
            self.rc + 8: "W",
            self.rc + 16: "B",
            self.queue + 16: "Q",
            self.table - 8: "L",
            self.table + 24: "N",
        }
        for p in self.names:
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=p, end=p)
        self.uc.hook_add(UC_HOOK_CODE, self.publish, begin=self.push, end=self.push)
        if not self.ref:
            for method in ("add_to_team", "remove_from_team", "send_all_info_events"):
                site = inline_dispatch(self, self.entry[method], self.push, method)
                if site:
                    pc = site.selector
                    print("inline", method, hex(pc))
                    self.uc.hook_add(UC_HOOK_CODE, self.publish, site, begin=pc, end=pc)
        busy = (
            self.rq(0x9BA6D0)
            if self.ref
            else self.one("core::cell::panic_already_borrowed")
        )
        poison = (
            self.rq(0x9BA678) if self.ref else self.one("core::result::unwrap_failed")
        )
        for pc, reg in ((busy, DI), (poison, R8)):
            self.uc.hook_add(UC_HOOK_CODE, self.trap, reg, begin=pc, end=pc)

    def write(self, u, access, p, n, val, _):
        name = self.names[p]
        self.path.append((name, -1 if val == U64 else val))
        if name == "Q" and self.tracing and self.u32(self.table - 8) == 1:
            self.reads.append("Q+" if val else "Q-")

    def scan(self):
        rows = [
            (self.u32(p), self.rd(p + 4, 1)[0]) for p in self.buckets(self.table, 8)
        ]
        assert len(rows) == self.rq(self.table + 24) == len(dict(rows))
        assert all(t in (0, 1) for _, t in rows)
        return rows

    def publish(self, u, pc, _, site):
        if site:
            assert u.reg_read(site.reg) == self.queue
            event = u.reg_read(SP) + site.slot
        else:
            assert pc == self.push and u.reg_read(DI) == self.queue + 24
            event = u.reg_read(SI)
        tag = self.rq(event) - HIGH
        if tag in (5, 14):
            assert site is None
            return
        assert tag in (24, 25)
        assert self.rq(self.queue + 16) == U64
        assert self.u32(self.table - 8) == 1, "must publish while holding mutex"
        key = self.u32(event + 8)
        rows = dict(self.scan())
        if tag == 24:
            team = self.rd(event + 12, 1)[0]
            assert rows[key] == team
            self.events.append((tag, key, team))
        else:
            assert key not in rows
            self.events.append((tag, key))
        self.path.append(("E", tag))
        if self.tracing:
            self.reads.append("E")

    def read(self, u, access, p, n, val, _):
        assert self.u32(self.table - 8) == 1
        reg = "key" if n == 4 else "team"
        assert n in (1, 4)
        self.reads.append(reg)
        self.read_sites.add((reg, hex(u.reg_read(IP))))

    def trap(self, u, pc, _, reg):
        loc = u.reg_read(reg)
        ptr, length, row, col = struct.unpack("<QQII", self.rd(loc, 24))
        assert 0 < length < 128
        self.panic.append((self.rd(ptr, length).decode(), row, col))
        u.reg_write(IP, self.RET_SENTINEL)

    def event(self, tag, key):
        p = self.alloc(72)
        self.wr(p, struct.pack("<QI", HIGH + tag, key))
        return p

    def dispatch(self, op, key=0, team=None):
        self.events.clear()
        self.path.clear()
        self.reads.clear()
        self.tracing = op in ("resend", "pick")
        self.panic.clear()
        hook = None
        if self.tracing and self.rq(self.table + 24):
            ctrl = self.rq(self.table)
            hook = self.uc.hook_add(
                UC_HOOK_MEM_READ,
                self.read,
                begin=ctrl - 8 * (self.rq(self.table + 8) + 1),
                end=ctrl - 1,
            )
        ret = None
        if op in ("resend", "removed"):
            tag = 5 if op == "resend" else 14
            self.invoke(self.push, self.queue + 24, self.event(tag, key))
            self.invoke(self.pump, self.handler)
        else:
            method = {
                "add": "add_to_team",
                "leave": "remove_from_team",
                "pick": "get_most_empty_team",
                "get": "get_team",
            }[op]
            args = () if op == "pick" else (key, team) if op == "add" else (key,)
            ret = self.invoke(self.entry[method], self.obj, *args) & 255
            if op in ("add", "leave"):
                self.invoke(self.pump, self.handler)
                ret = None
        if hook is not None:
            self.uc.hook_del(hook)
        self.tracing = False
        assert not self.panic
        assert self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0
        assert self.rd(self.rc, 24) == words(1, 4, 0)
        assert self.rq(self.queue + 16) == 0 and self.u32(self.table - 8) == 0
        assert [n for var, n in self.path if var == "L"] == [1, 0]
        if op in ("resend", "removed"):
            assert [(var, n) for var, n in self.path if var in "SWB"] == [
                ("W", 5),
                ("S", 2),
                ("B", -1),
                ("B", 0),
                ("S", 1),
                ("W", 4),
            ], self.path
        if op == "resend" and self.events:
            assert len(self.reads) == 5 * len(self.events), self.reads
            row = self.reads[:5]
            assert self.reads == row * len(self.events)
            self.resend.append(tuple(row))
        if op == "pick":
            assert self.reads == ["team"] * self.rq(self.table + 24)
        return dict(
            op=op,
            id=key,
            team=team,
            ret=ret,
            events=self.events[:],
            path=self.path[:],
            state=self.scan(),
        )

    def sequence(self):
        out = []
        state = {}

        def step(op, key=0, team=None):
            prev = self.scan()
            want = []
            if op == "add":
                state[key] = team
                want = [(24, key, team)]
            elif op in ("removed", "leave") and key in state:
                del state[key]
                want = [(25, key)]
            elif op == "resend":
                want = [(24, k, v) for k, v in prev]
            row = self.dispatch(op, key, team)
            assert row["events"] == want and dict(row["state"]) == state
            if op == "get":
                assert row["ret"] == state.get(key, 2)
            if op == "pick":
                assert row["ret"] == int(sum(state.values()) * 2 < len(state))
            out.append(row)

        step("pick")
        step("resend", 1)
        step("removed", MAX)
        ids = [0, MAX, 0x80000000, 127] + [23 * i + 1 for i in range(32)]
        for i, k in enumerate(ids):
            step("add", k, (i // 2) & 1)
            if i in (2, 6, 13, 27, 35):
                step("add", k, (i // 2) & 1)
                step("add", k, 1 - ((i // 2) & 1))
                step("resend", i)
            step("pick")
            step("get", k)
        for i, k in enumerate(ids[::2] + ids[1::2]):
            step("removed" if i % 3 else "leave", k)
            step("removed", k)
            step("get", k)
            step("pick")
            if i % 5 == 0:
                step("resend", i)
        step("resend", MAX)
        assert not state
        return out

    def failure_tests(self):
        """Stop at panic entry and reset only synthetic object headers before the next test."""
        cases = []

        def boundary(which, tag=5, busy="queue", fatal=True):
            key = 23
            self.path.clear()
            self.events.clear()
            self.panic.clear()
            self.tracing = False
            if busy == "queue":
                self.wr(self.queue + 16, words(1))
            if busy == "owner":
                self.wr(self.rc + 16, words(1))
            if busy == "poison":
                self.wr(self.table - 4, b"\1")
            if which == "cb":
                pc, env = self.cb[tag]
                self.invoke(pc, env, self.event(tag, key))
            elif which == "add":
                self.invoke(self.entry["add_to_team"], self.obj, key, 1)
            elif which == "pick":
                self.invoke(self.entry["get_most_empty_team"], self.obj)
            elif which == "get":
                self.invoke(self.entry["get_team"], self.obj, key)
            else:
                raise ValueError(which)
            assert len(self.panic) == int(fatal) and not self.events, (
                which,
                busy,
                self.panic,
            )
            assert self.u32(self.table - 8) == int(fatal and busy != "owner")
            cases.append(
                dict(
                    boundary=[which, tag, busy],
                    panic=self.panic[:],
                    path=self.path[:],
                    state=self.scan(),
                )
            )
            self.wr(self.queue + 16, words(0))
            self.wr(self.rc, words(1, 4, 0))
            self.wr(self.table - 8, bytes(8))

        boundary("cb", fatal=False)
        boundary("cb", 14, fatal=False)
        boundary("add")
        boundary("add")
        boundary("cb")
        boundary("cb", 14)
        assert [x["state"] for x in cases] == [
            [],
            [],
            [(23, 1)],
            [(23, 1)],
            [(23, 1)],
            [],
        ]
        for tag in (5, 14):
            boundary("cb", tag, "owner")
        for op, tag in (("cb", 5), ("cb", 14), ("pick", 0), ("get", 0), ("add", 0)):
            boundary(op, tag, "poison")
        return cases

    def expired(self):
        # Synthesize the last Rc decrement as it would happen just before drop_slow.
        self.dispatch("add", 23, 0)
        address = (
            self.rq(0x9BAC90)
            if self.ref
            else self.pick("::graphwar_team_manager::GraphwarTeamManager>>>::drop_slow")
        )
        holder = self.alloc(8)
        self.wr(holder, words(self.rc))
        self.wr(self.rc, words(0))
        self.invoke(address, holder)
        assert self.rd(self.rc, 24) == words(0, 2, 0)
        assert self.rq(self.queue) == self.rq(self.container + 8) == 1
        assert self.table - 24 in self.frees
        self.events.clear()
        self.path.clear()
        for tag in (5, 14):
            self.invoke(self.push, self.queue + 24, self.event(tag, 23))
        self.invoke(self.pump, self.handler)
        assert not self.events and not self.panic
        assert [p for p in self.path if p[0] != "Q"] == [("W", 3), ("W", 2)] * 2
        assert self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0
        return self.path[:]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    compare = parser.add_mutually_exclusive_group(required=True)
    compare.add_argument("--player", type=Path)
    compare.add_argument(
        "--previous",
        type=Path,
        help="Expect the former shared queue borrow and early field reads",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    records = []
    anchors = []
    for path, reference in [(REF, True), (args.player or args.previous, False)]:
        t = Test(path, reference)
        t.start()
        out = t.sequence()
        failures = t.failure_tests()
        cases = [r["panic"][0][1:] for r in failures[2:6]]
        anchors.append(cases)
        if reference:
            assert cases == [(91, 26), (91, 26), (129, 30), (98, 30)]
        expected = (
            ("Q+", "key", "team", "E", "Q-")
            if reference or args.player
            else ("team", "key", "Q+", "E", "Q-")
        )
        assert set(t.resend) == {expected}, set(t.resend)
        print(
            "read sites", sorted(t.read_sites), "resend per row", sorted(set(t.resend))
        )
        print("queue conflict add/add-same/resend/remove", cases)
        assert all(
            x["panic"][0][0].endswith("graphwar_team_manager.rs") for x in failures[2:6]
        )
        assert all(x["panic"][0][0].endswith("weak_caller.rs") for x in failures[6:8])
        print(
            "poison resend/remove/pick/get/add",
            [x["panic"][0][1:] for x in failures[8:]],
        )
        for row in failures:
            row["panic"] = [p[0] for p in row["panic"]]
        records.append((out, failures, t.expired()))
    assert records[0] == records[1]
    print(
        "exact common fields SHA256",
        hashlib.sha256(
            json.dumps(records[0], separators=(",", ":")).encode()
        ).hexdigest(),
    )
    print(
        "operations",
        len(out),
        "failure controls",
        len(failures),
        "events",
        sum(len(r["events"]) for r in out),
        "retransmitted",
        sum(len(r["events"]) for r in out if r["op"] == "resend"),
    )
    print("expired callbacks via pump: tags 5 and 14 only clone then release weak")
    print("separate panic sites by image", [a[0] != a[2] for a in anchors])
    a, repeated, resend, erase = anchors[1]
    assert a == repeated and erase not in (a, resend)
    assert (a == resend) == bool(args.previous)


if __name__ == "__main__":
    main()
