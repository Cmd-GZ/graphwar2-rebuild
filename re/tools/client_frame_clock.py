#!/usr/bin/env python3
"""Compare Linux client-frame borrows on original and optimized root event paths."""

import argparse
import gc
import hashlib
from dataclasses import dataclass
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from game_client_oracle import HIGH, START
from linux_oracle import SHA256, _require as check
from player_client_machine import PlayerRoom
from player_machine import DI, SI, DX, SP, IP
from state_callbacks_oracle import Probe as CorpusClient

TICK = 16_666_666
U64 = (1 << 64) - 1
SEED = 77


class Original(CorpusClient):
    # game_client_oracle enforces a zero registry borrow at these entries.
    # Here an existing external reader may survive every internal lookup.
    def callsite(self, uc, pc):
        if pc in (0x519450, 0x519840):
            check(self.rq(self.modules + 16) in (0, 1) and self.rq(self.tick - 8) == U64)
            return
        super().callsite(uc, pc)

    def invoke(self, pc, *args, **kwargs):
        if pc == 0x517690:
            # All three accessors share actual guest TLS, including RandomState.
            for get in (0x3E6260, 0x47B5B0, 0x45E360):
                del self.hook_funcs[get]
            tls = self.alloc(65536)

            def resolve(u):
                off = self.rq(u.reg_read(DI) + 8)
                check(off < 65536, "ELF TLS offset")
                return tls + off

            self.hook(0x94ECD0, resolve)
            return self.invoke_sparse(pc, *args)
        return super().invoke(pc, *args, **kwargs)


class Client(PlayerRoom):
    def invoke(self, pc, *args):
        if not hasattr(self, "modules"):
            check(pc == self.pick("::GraphwarGameClient>::with_transport::<std::net::tcp::TcpStream>"))
            # Construct with Some(0.0.0.0:0) like the reference client.
            self.wr(args[1], bytes(32))
        return super().invoke(pc, *args)

    now = START

    def host(self, u, name):
        if name == "clock_gettime":
            self.wr(u.reg_read(SI), struct.pack("<QQ", *divmod(self.now, 10**9)))
            return 0
        return super().host(u, name)


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class Case:
    name: str
    age: int = TICK + 1
    paused: bool = False
    busy: str = ""
    state: int | None = None
    replay: bool = False
    start: int = 0
    worker: bool = False


def pack(*v):
    return struct.pack(f"<{len(v)}Q", *v)


def buckets(m, base, stride):
    ctrl, mask = m.rq(base), m.rq(base + 8)
    check(mask < 128, ("invalid mask", mask))
    return [ctrl - (i + 1) * stride for i, val in enumerate(m.rd(ctrl, mask + 1)) if val < 128]


class Run:
    def __init__(self, path, c, unit=False):
        self.root = False
        self.rebuild = path is not None
        self.c = c
        m = self.m = Client(path, SEED) if path else Original(SEED)
        self.q = m.queue
        self.h = m.tick - 24
        self.b = m.manager("computer_player_manager") - 24 if path else m.managers[18] - 24
        self.reg = m.rq(m.client + 64)
        self.rc = {"clock": self.h, "registry": self.reg, "queue": self.q, "bots": self.b}
        check(m.rq(self.reg + 48) == 22)
        self.base = self.snapshot()
        if path:
            roots = [
                pc
                for pc, n in m.symbols
                if "::GraphwarGameClient>::process_with::<" in n
                and "::process_root_client_frame::" in n
                and n.endswith(">")
            ]
            out = m.alloc(12)
            if roots:
                [self.frame] = roots
                self.root = True
                key = m.alloc(16)
                m.wr(key, pack(0, int(c.replay)))
                self.args = (out, m.client, key, key + 8)
                pump = m.pick("::graphwar_root_node::drain_root_client_events")
            else:
                # A direct process() may still return the 12-byte FrameTicks.
                # Never guess which of the other process_with closures to call.
                check(
                    not any(
                        n.endswith("::graphwar_root_node::drain_root_client_events")
                        for _, n in m.symbols
                    ),
                    "root path present but no process_with symbol",
                )
                direct = [pc for pc, n in m.symbols if n.endswith("::GraphwarGameClient>::process")]
                if not direct:
                    direct = [
                        pc
                        for pc, n in m.symbols
                        if "::GraphwarGameClient>::process_with::<" in n
                        and "GraphwarGameClient>::process_events" in n
                        and n.endswith(">")
                    ]
                check(len(direct) == 1, ("no unique direct process() symbol", direct))
                [self.frame] = direct
                self.args = (m.client,) if unit else (out, m.client)
                pump = m.pump

            def module(name, kind):
                return m.pick(f"::get_module::<gw2_rebuild::graphwar_{name}::{kind}>")

            self.methods = {
                module("tick_handler", "GraphwarTickHandler"): "get",
                m.pick(
                    "::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>"
                ): "get_wk",
                m.pick("::GraphwarTickHandler>::get_time_to_tick"): "poll",
                m.pick("::GraphwarGameClient>::tick"): "client_tick",
                m.pick("::GraphwarTickHandler>::tick"): "tick",
                pump: "pump",
            }
            if self.root:
                self.methods[module("computer_player_manager", "GraphwarComputerPlayerManager")] = "bot"
            self.traps = {
                m.one("core::cell::panic_already_mutably_borrowed"): "shared",
                m.one("core::cell::panic_already_borrowed"): "exclusive",
                m.one("core::option::unwrap_failed"): "unwrap",
            }
            remote = m.remote
            m.now = START + c.age
        else:
            self.frame = 0x518400
            self.args = (m.client,)
            self.methods = {
                0x46AA50: "get",
                0x46B460: "bot",
                0x46D040: "get_wk",
                0x519450: "poll",
                0x518240: "client_tick",
                0x519840: "tick",
                0x3D3630: "pump",
            }
            self.traps = {
                m.rq(0x9BA878): "shared",
                m.rq(0x9BA6D0): "exclusive",
                m.rq(0x9BA870): "unwrap",
            }
            remote = 0x3E2830
            m.timer = START + c.age
        self.callbacks = {}
        for table in buckets(m, m.handler + 8, 56):
            tag = m.rq(table)
            if tag not in (0, 1, 30):
                continue
            for row in buckets(m, table + 8, 24):
                pc = m.rq(m.rq(row + 16) + 32)
                self.callbacks[m.rq(row + 8)] = (m.u32(row), tag, pc)
        check(sum(t == 0 for _, t, _ in self.callbacks.values()) == 6, self.callbacks)
        check(all(t != 30 for _, t, _ in self.callbacks.values()))
        self.worker = None
        if c.worker:
            self.make_worker()
        if c.state is not None:
            r = m.alloc(72)
            m.wr(r, pack(HIGH + 30, c.state).ljust(72, b"\0"))
            (m.invoke if path else m.invoke_sparse)(remote, r, m.client, m.client + 64)
            check(m.rq(self.q + 48) == 1 and m.rq(self.q + 72) == 0, "injected state")
        m.wr(self.h + 88, struct.pack("<I", c.start))
        if c.paused:
            m.wr(self.h + 56, struct.pack("<QI", *divmod(START + c.age, 10**9)))
            if path:
                m.now += 10**9
            else:
                m.timer += 10**9
        if c.busy:
            key, mode = c.busy.split("/")
            m.wr(self.rc[key] + 16, pack(1 if mode == "r" else U64))
        self.actions = []
        self.edges = []
        self.panic = None
        m.delivered.clear()
        for name, rc in self.rc.items():
            for pos, prefix in enumerate(("s", "w", "b")):
                loc = rc + pos * 8
                m.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.write, begin=loc, end=loc, user_data=prefix + name[0]
                )
        for pc in self.methods.keys() | self.traps.keys() | {x[-1] for x in self.callbacks.values()}:
            m.uc.hook_add(UC_HOOK_CODE, self.hook, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def make_worker(self):
        # Run the actual bot registration, TurnInfo consumer and channel setup.
        # Suppress the spawn only, leaving a pending receiver and a live sender.
        m = self.m
        self.starts = []

        def wake(u):
            p = u.reg_read(DX) if self.rebuild else m.rq(u.reg_read(SP) + 8)
            check(struct.unpack("<6I", m.rd(p + 104, 24)) == (7, 101, 55, 40, 5, 15))
            check(m.rq(p + 32) == 600000)
            self.starts.append(p)
            out = u.reg_read(DI)
            m.wr(out, bytes(24) if self.rebuild else pack(7, 0, 0))
            return out

        if self.rebuild:
            invoke = m.invoke
            add = m.pick("::GraphwarComputerPlayerManager>::add_computer_player")
            spawn = m.pick("::GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#0}")
            m.hooks[spawn] = wake
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=spawn, end=spawn)
            queue, pump = m.qadd, m.pump
        else:
            invoke = m.invoke_sparse
            add = 0x478FC0
            m.hook(0x438D20, wake)
            queue, pump = 0x3D3530, 0x3D3630
        invoke(add, self.b + 24, 7, 55, 40, 5, 15)
        invoke(pump, m.handler)
        turn = m.alloc(72)
        m.wr(turn, struct.pack("<QII", HIGH + 43, 7, 101).ljust(72, b"\0"))
        self.turn = turn
        self.follow = (invoke, queue, pump)
        invoke(queue, self.q + 24, turn)
        invoke(pump, m.handler)
        check(len(self.starts) == 1, "pending job")
        [self.worker] = buckets(m, self.b + 48, 120)
        check(m.u32(self.worker) == 7 and m.rq(self.worker + 8) == 1 and m.u32(self.worker + 48) == 101)

    def snapshot(self):
        m = self.m
        return tuple((m.rq(p), m.rq(p + 8), m.rq(p + 16)) for p in self.rc.values())

    def write(self, u, kind, loc, size, value, name):
        check(size == 8, (name, loc, size))
        self.edges.append(name + str(value))

    def hook(self, u, pc, *_):
        m = self.m
        p = u.reg_read(DI)
        if pc in self.traps:
            ptr, n, line, col = struct.unpack("<QQII", m.rd(p, 24))
            check(n < 128)
            self.panic = self.traps[pc], m.rd(ptr, n).decode(), line, col
            self.actions.append(("panic", self.snapshot()))
            raise Stopped()
        if pc in self.methods:
            name = self.methods[pc]
            if name in ("poll", "tick"):
                check(p == self.h + 24)
            if name in ("get", "bot"):
                check(p == self.reg + 24)
                # The player calls get_module inside get_module_wk. The original
                # inlines the inner lookup. Count the weak acquisition once.
                if name == "get" and m.rq(self.reg) > 1:
                    check(self.actions[-1][0] == "get_wk")
                    return
            if name == "client_tick":
                check(p == m.client)
            if name == "pump":
                if self.root:
                    check(u.reg_read(DX) == m.client and u.reg_read(SI) & 255 == self.c.replay)
                else:
                    check(p == m.handler)
        else:
            seq, tag, callback = self.callbacks[p]
            check(m.rq(u.reg_read(SI)) == HIGH + tag and pc == callback)
            name = f"cb.{tag}.{seq}"
        self.actions.append((name, self.snapshot()))
        self.edges.append(name)

    def run(self):
        m = self.m
        try:
            (m.invoke if self.rebuild else m.invoke_sparse)(self.frame, *self.args)
        except Stopped:
            pass
        except Exception:
            print("stopped at", hex(m.uc.reg_read(IP)), self.actions[-3:])
            raise
        events = [
            (
                tag := struct.unpack_from("<Q", row)[0] - HIGH,
                struct.unpack_from("<I", row, 8)[0] if tag == 0 else row[8] if tag == 30 else None,
            )
            for row in self.m.delivered
        ]
        result = dict(
            base=self.base,
            actions=self.actions[:],
            edges=self.edges[:],
            panic=self.panic,
            events=events,
            after=self.snapshot(),
            tick=m.u32(self.h + 88),
            queues=(m.rq(self.q + 48), m.rq(self.q + 72)),
        )
        if self.worker:
            # A second identical TurnInfo distinguishes retained and cancelled work.
            result["thread"] = m.rq(self.worker + 8)
            invoke, queue, pump = self.follow
            invoke(queue, self.q + 24, self.turn)
            invoke(pump, m.handler)
            result["starts"] = len(self.starts)
        return result


PREVIOUS = "f9e617527a28ab9c86d7f9bc659fba16d96fbf26fa6a2336176e6b69be8a2b08"
CASES = (
    Case("idle-queued", age=0, state=1),
    Case("paused-idle", age=0, paused=True),
    Case("paused-due", paused=True),
    Case("due"),
    Case("catchup", age=3 * TICK + 1),
    Case("request", start=59),
    *(
        Case(k, busy=k)
        for k in ("registry/r", "registry/w", "clock/r", "clock/w", "queue/r", "queue/w", "bots/r")
    ),
    Case("setup", state=1),
    Case("setup-reader", state=1, busy="bots/r"),
    Case("replay-reader", state=1, busy="bots/r", replay=True),
    Case("pending", worker=True),
    Case("ending-pending", worker=True, state=6),
    Case("setup-pending", worker=True, state=1),
    Case("replay-pending", worker=True, state=1, replay=True),
)
CHANGED = {"setup", "setup-reader", "setup-pending"}
BASE = ((1, 3, 0), (1, 20, 0), (24, 1, 0), (1, 5, 0))


def validate(c, r, old):
    # Compare actual Rc/RefCell words at method entries on both paths.
    check(r["base"] == BASE, c)
    altered = old and c.name in CHANGED
    names = [name for name, _ in r["actions"]]
    check(names.count("bot") == int(altered), (c, names))
    if c.worker:
        check((r["thread"], r["starts"]) == ((U64, 2) if altered else (1, 1)), c)
    if c.busy and c.busy != "registry/r":
        role = c.busy.split("/")[0]
        module = {
            "registry": "graphwar_game_client",
            "clock": "graphwar_game_client",
            "queue": "graphwar_tick_handler",
            "bots": "graphwar_root_node" if altered else "weak_caller",
        }[role]
        expected = ("shared" if role == "registry" else "exclusive", f"src/{module}.rs")
        check(r["panic"] and r["panic"][:2] == expected, (c, r["panic"]))
        check(r["tick"] == int(role in ("queue", "bots")), c)
        if role == "bots":
            check(r["after"][-1] == (2, 5 if altered else 6, 1), c)
            check(r["queues"] == (int(altered), 0), c)
            check(r["events"] == ([(30, 1)] if c.state else []) + ([] if altered else [(0, 1)]), c)
        return
    check(r["panic"] is None, c)
    steps = {"idle-queued": 0, "paused-idle": 0, "catchup": 3}.get(c.name, 1)
    check(r["tick"] == c.start + steps, c)
    check(r["queues"] == (int(c.name == "idle-queued"), 0), c)
    expected = [(30, c.state)] if c.state and steps else []
    expected.extend((0, c.start + i + 1) for i in range(steps))
    if c.start == 59:
        expected.append((1, None))
    check(r["events"] == expected, (c, r["events"]))
    registry = int(c.busy == "registry/r")
    check(r["after"] == (BASE[0], (1, 20, registry), *BASE[2:]), c)
    for key, count in {
        "get": steps + 1,
        "poll": steps + 1,
        "tick": steps,
        "client_tick": steps,
        "pump": steps,
        "get_wk": steps,
    }.items():
        check(names.count(key) == count, (c, key, names))
    check(sum(name.startswith("cb.") for name in names) == 6 * steps + int(c.start == 59), c)
    for name, (clock, reg, q, b) in r["actions"]:
        if name in ("poll", "tick"):
            check(clock == (2 if name == "poll" else 3, 3, U64), (c, name, clock))
        elif name == "pump" or name.startswith("cb."):
            check(clock == (2, 3, 0) and q == BASE[2] and b == BASE[3], (c, name, clock, q, b))
        check(reg == (1, 20, registry + int(name in ("get", "bot"))), (c, name, reg))
    check(r["edges"].count("sc3") == steps * 2, c)


def normalized(r):
    out = dict(r)
    if out["panic"]:
        out["panic"] = out["panic"][:2]
    # An optimized shared read in EffectManager does not materialize a
    # RefCell counter increment on Linux. Keep the raw trace for inspection.
    out["edges"] = " ".join(out["edges"]).replace("sr1 bc1 bc0 sc2", "sr1 sc2")
    return out


def evaluate(c, path, trace, old=False, unit=False):
    probe = Run(path, c, unit)
    result = probe.run()
    if trace:
        how = "root" if probe.root else "direct" if path else "original"
        print(
            c.name,
            how,
            hex(probe.frame),
            result["events"],
            result["panic"],
            "worker",
            result.get("thread"),
            result.get("starts"),
        )
        print(" ".join(result["edges"]))
        print(result["actions"])
    validate(c, result, old)
    del probe
    gc.collect()
    return normalized(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--previous", type=Path, help="fixed old player, must reproduce all three Setup differences"
    )
    parser.add_argument("--player", type=Path, help="unstripped Linux player, must match the reference")
    parser.add_argument(
        "--unit",
        action="store_true",
        help="for a direct client process() returning () instead of FrameTicks",
    )
    args = parser.parse_args()
    check(__debug__, "assertions required by imported oracles")
    print("Linux original", SHA256)
    if args.previous:
        check(hashlib.sha256(args.previous.read_bytes()).hexdigest() == PREVIOUS, "old player digest")
    for case in CASES:
        reference = evaluate(case, None, args.trace)
        for path, old in ((args.previous, True), (args.player, False)):
            if path is None:
                continue
            new = evaluate(case, path, args.trace, old, args.unit)
            delta = sorted(k for k in reference if reference[k] != new[k])
            check(bool(delta) == (old and case.name in CHANGED), (case.name, delta))
            print(case.name, "previous" if old else "player", ",".join(delta) if delta else "match")
    print(
        "checked",
        len(CASES),
        "reference frames",
        len(CHANGED) if args.previous else 0,
        "expected old differences",
        "new player checked" if args.player else "no new player",
    )


if __name__ == "__main__":
    main()
