"""Observe ten weak lookups, lifetime boundaries and failures in the supplied Linux libraries.

Run from the repository root with .reference/venv/bin/python -B re/tools/bot_module_lookups.py
[--baseline OLD_SYMBOLIZED_PLAYER.so | --player NEW_SYMBOLIZED_PLAYER.so].
Only replace spawn and the usual LinuxOracle/PlayerRoom system boundaries.
"""

import argparse
import struct
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from linux_oracle import LinuxOracle, SHA256, _require as check, emu
from manager_sync_oracle import HIGH, words
from module_container_oracle import targets
from module_registration import start_recorder
from player_client_machine import PlayerRoom
from player_machine import BotLaunch, DI, SI, DX, SP, IP, R8, rustc_196
from state_callbacks_oracle import Probe

ALL = HIGH * 2 - 1
BOT = ("Obstacle", "PlanePos", "Life", "Turn", "Function", "Team", "Mode")
SITES = {
    "game": (0x3D500E, 107, 105, 108, 41),
    "history": (0x3F0E83, 66, 123, 67, 62),
    "set": (0x455E5E, 152, 105, 153, 41),
    "Obstacle": (0x47971F, 276, 126, 276, 135),
    "PlanePos": (0x47989A, 278, 121, 278, 130),
    "Life": (0x47990B, 279, 118, 279, 127),
    "Turn": (0x47997C, 280, 118, 280, 127),
    "Function": (0x4799ED, 281, 126, 281, 135),
    "Team": (0x479A5A, 282, 118, 282, 127),
    "Mode": (0x479AC6, 283, 122, 283, 131),
}
FILE = dict(
    game="graphwar_game_recorder",
    history="function_history_recorder",
    set="graphwar_function_manager",
)


def pack(*vs):
    return struct.pack("<" + "Q" * len(vs), *vs)


class Stop(Exception):
    pass


class Case:
    def __init__(self, path, old):
        self.old = old
        self.player = bool(path)
        self.m = m = PlayerRoom(path, 77) if path else Probe(77)
        if not path:
            print("Linux reference", SHA256)
        self.call = m.invoke if path else m.invoke_sparse
        m.step(15, words(101, 7))
        if path:
            start_recorder(m)
        else:
            stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
            m.wr(stack + 0x48, m.rd(m.client, 72))
            m.hook(0x515661, lambda _: 0)
            self.call(0x515611, stack=stack)
            m.wr(m.client, m.rd(stack + 0x48, 72))
        self.c = c = m.rq(m.client + 64)
        check(m.rq(c + 48) == 23 and m.rq(c + 16) == 0, "registry")
        self.slots = {m.rq(p + 16): p + 24 for p in LinuxOracle.buckets(m, c + 24, 32)}

        def dep(i, name):
            return m.manager(name) - 24 if path else m.managers[i] - 24

        self.r = {
            "Tick": m.tick - 24,
            "Soldier": dep(5, "soldier_manager"),
            "PlanePos": m.managers[6] - 24,
            "Function": m.managers[8] - 24,
            "Team": m.managers[10] - 24,
            "Life": m.managers[11] - 24,
            "Obstacle": m.managers[12] - 24,
            "Turn": m.managers[13] - 24,
            "Mode": m.managers[15] - 24,
        }
        self.bot = dep(18, "computer_player_manager")
        self.rc = {**self.r, "Bot": self.bot}
        self.arcs = {
            n: m.rq(self.r[n] + (40 if n in ("PlanePos", "Life") else 48))
            for n in BOT[:-1]
        }
        check(all(m.rq(p) == 1 for p in self.arcs.values()), "Arc")

        def callback(tag, is_rec):
            rows = []
            for p in LinuxOracle.buckets(m, m.handler + 8, 56):
                if m.rq(p) != tag:
                    continue
                for s in LinuxOracle.buckets(m, p + 8, 24):
                    obj = m.rq(s + 8)
                    rc = m.rq(obj)
                    if (m.rq(rc + 8) == 34) == is_rec:
                        rows.append((m.rq(m.rq(s + 16) + 32), obj, rc))
            [row] = rows
            return row

        self.rec, self.rec_obj, self.receiver = callback(43, True)
        self.hist, self.hist_obj, self.history = callback(35, False)
        check(m.rq(self.receiver + 64) == c == m.rq(self.history + 64), "recorders")
        self.rc.update(game=self.receiver, history=self.history)
        check(all(m.rq(p) == 1 and m.rq(p + 16) == 0 for p in self.rc.values()), "Rc")

        def sym(name, orig):
            return m.pick(name) if path else orig

        self.fn = sym("::GraphwarFunctionManager>::set_function", 0x455E30)
        self.turn = sym(
            "::GraphwarComputerPlayerManager>::handle_turn_info_event", 0x479520
        )
        self.launcher = BotLaunch(m) if path else None
        self.spawn = self.launcher.entry if path else 0x438D20
        self.qadd = sym("::GraphwarEventQueue>::add_event", 0x3D3530)
        self.allocator = sym("__rustc::__rust_alloc", 0x528060)
        self.add = sym(
            "::GraphwarComputerPlayerManager>::add_computer_player", 0x478FC0
        )
        self.wk = {}
        for n in self.r:
            name = "Graphwar" + n + ("Handler" if n == "Tick" else "Manager")
            if path:
                [pc] = [
                    p
                    for p, k in m.symbols
                    if "::get_module_wk::" in k and k.endswith("::" + name + ">")
                ]
            else:
                [pc] = [w for k, _, _, _, w in targets("x86") if name == k]
            self.wk[pc] = n
        self.panics = {
            sym("core::option::unwrap_failed", 0x925410): ("unwrap", DI),
            sym("core::cell::panic_already_mutably_borrowed", 0x925320): ("borrow", DI),
            sym("core::result::unwrap_failed", 0x925430): ("result", R8),
            sym("core::panicking::panic_fmt", 0x925660): ("panic", DX),
        }
        if path:
            self.panics[m.one("core::panicking::panic")] = ("panic", DX)
            self.panics[m.one("core::option::expect_failed")] = ("expect", DX)
        self.data_lock = self.arcs["Function"] + 16
        self.obstacle_lock = self.arcs["Obstacle"] + 16
        self.timeline = []
        self.calls = []
        self.trap = None
        self.active = False
        self.channel = None
        self.counts = {p: n + ".rc" for n, p in self.r.items()}
        self.counts.update({p + 16: n + ".ref" for n, p in self.r.items()})
        self.counts.update({p: n + ".arc" for n, p in self.arcs.items()})
        self.counts.update(
            {
                self.receiver + 40: "game.len",
                self.history + 40: "history.len",
                self.data_lock: "data.lock",
                self.obstacle_lock: "obstacle.lock",
                m.queue + 16: "queue.ref",
                c: "registry.rc",
                c + 16: "registry.ref",
            }
        )
        for pc in [*self.wk, *self.panics, self.qadd]:
            m.uc.hook_add(UC_HOOK_CODE, self.hit, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.watch)
        if path:
            m.hooks[self.spawn] = self.launch
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=self.spawn, end=self.spawn)
            old_alloc = m.hooks[self.allocator]

            def alloc(u):
                self.observe_alloc(u)
                return old_alloc(u)

            m.hooks[self.allocator] = alloc
        else:
            m.hook(self.spawn, self.launch)
            m.trace(self.allocator, lambda u, _: self.observe_alloc(u))
        m.uc.ctl_flush_tb()
        self.event = self.ev(43, words(7, 101))
        self.no_bot = self.ev(43, words(88, 102))
        self.info = self.ev(35, m.string("x") + m.string("y") + words(101))
        none = HIGH if not path or rustc_196(path) else ALL
        self.no_text = self.ev(
            35, m.string("x") + pack(none, 0, 0) + words(101)
        )
        self.no_soldier = self.ev(35, m.string("x") + m.string("y") + words(999))
        self.arg = m.alloc(1)
        m.wr(self.arg, b"x")
        m.wr(m.tick + 64, words(427))
        self.call(self.add, self.bot + 24, 7, 55, 40, 5, 15)
        self.call(m.pump if path else 0x3D3630, m.handler)
        check(m.rq(m.queue + 48) == 0, "add drained")
        (self.slot,) = LinuxOracle.buckets(m, self.bot + 48, 120)
        self.idle = m.u32(self.slot + 8)
        print("idle discriminant", hex(self.idle))
        check(
            m.u32(self.slot) == 7 and self.idle == (3 if none == HIGH else 0xFFFFFFFF),
            "idle bot",
        )

    def ev(self, tag, body):
        m = self.m
        p = m.alloc(72)
        m.wr(p, (pack(HIGH + tag) + body).ljust(72, b"\0"))
        return p

    def note(self, label, value):
        self.timeline.append((label, value, hex(self.m.uc.reg_read(IP))))

    def observe_alloc(self, u):
        if self.active and (u.reg_read(DI), u.reg_read(SI)) == (512, 128):
            ret = self.m.rq(u.reg_read(SP))
            check(self.m.rd(ret - 6, 2) == b"\xff\x15", "channel allocator call")
            if not self.player:
                check(ret - 6 == 0x4796BD, "allocation site")
            self.timeline.append(("mpsc", 1, hex(ret - 6)))

    def watch(self, u, op, p, n, v, _):
        if self.active and self.saving:
            # Length is committed before all 72 bytes are initialized. Inspect
            # the actual event as the exclusive queue borrow is released.
            m = self.m
            if p == m.queue + 48:
                check(n == 8 and v == 1 and m.rq(m.queue + 16) == ALL, "queue length write")
                self.note("queue.len", v)
            if p == m.queue + 16 and v == 0:
                capacity, items, head, length = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
                check(length == 1 and head < capacity, "single queued function")
                row = items + 72 * head
                self.note("queued", m.rq(row) - HIGH)
                check(m.u32(row + 56) == 101, "queued owner")
                for field in (row + 8, row + 32):
                    check(m.rq(field + 16) == 1 and m.rd(m.rq(field + 8), 1) == b"x", "queued text")
        if self.active and p in self.counts:
            self.note(self.counts[p], v if v < 2**63 else v - 2**64)

    def hit(self, u, pc, *_):
        if not self.active:
            return
        m = self.m
        if pc in self.wk:
            ret = m.rq(u.reg_read(SP))
            site = ret - (5 if m.rd(ret - 5, 1) == b"\xe8" else 6)
            check(m.rd(site, 1) == b"\xe8" or m.rd(site, 2) == b"\xff\x15", hex(site))
            self.calls.append((self.wk[pc], site, pc))
            self.note("wk", self.wk[pc])
        elif pc in self.panics:
            kind, reg = self.panics[pc]
            p, n, line, col = struct.unpack("<QQII", m.rd(u.reg_read(reg), 24))
            check(0 < n < 220, ("unexpected Location", kind, n))
            size = u.reg_read(SI)
            if kind == "panic" and self.player and size & 1:
                size >>= 1
            txt = (
                m.rd(u.reg_read(DI), size).decode()
                if kind in ("result", "panic", "expect")
                else ""
            )
            self.trap = kind, m.rd(p, n).decode(), line, col, txt
            raise Stop
        elif pc == self.qadd:
            self.note("publish", m.rq(u.reg_read(SI)) - HIGH)

    def launch(self, u):
        m = self.m
        job = self.launcher.job(m, u) if self.player else m.rq(u.reg_read(SP) + 8)
        check(m.rq(job) == 1 and m.rq(job + 32) == 600000, "capture")
        self.channel = m.rq(job + 8)
        check(
            m.rq(self.channel + 0x180) == 1 and m.rq(self.channel + 0x188) == 1,
            "mpsc layout",
        )
        check(
            [m.rq(job + 64 + 8 * i) for i in range(5)]
            == [self.arcs[n] for n in BOT[1:-1]],
            "Arc capture",
        )
        check(
            all(m.rq(p) == 2 for p in self.arcs.values()), "Arc retained during launch"
        )
        check(
            all(m.rq(p) == 1 and not m.rq(p + 16) for p in self.r.values()),
            "temporary references released",
        )
        self.note("spawn", 1)
        dummy = m.alloc(32)
        m.wr(dummy, pack(2, 1, 2, 1))
        m.wr(u.reg_read(DI), pack(dummy, dummy + 16, 31337))
        return u.reg_read(DI)

    def once(self, case, failed=False):
        self.trap = self.channel = None
        self.calls.clear()
        self.timeline.clear()
        self.saving = case == "set" and not failed
        if self.saving:
            check(not self.m.rq(self.m.queue + 48), "empty queue before saving")
        self.active = True
        try:
            if case in ("game", "dead_rec"):
                self.call(self.rec, self.rec_obj, self.event)
            elif case in ("history", "no_soldier", "no_text", "wrong_event"):
                arg = {
                    "no_text": self.no_text,
                    "no_soldier": self.no_soldier,
                    "wrong_event": self.event,
                }.get(case, self.info)
                self.call(self.hist, self.hist_obj, arg)
            elif case == "set":
                self.call(
                    self.fn, self.r["Function"] + 24, 101, self.arg, 1, self.arg, 1
                )
            else:
                self.call(
                    self.turn,
                    self.bot + 24,
                    {"no_bot": self.no_bot, "wrong_turn": self.info}.get(
                        case, self.event
                    ),
                )
        except Stop:
            check(failed, (case, self.trap))
        finally:
            self.active = False
        check(bool(self.trap) == failed, (case, self.trap))
        return [
            (key, value)
            for key, value, _ in self.timeline
            if not key.startswith("registry.")
        ]

    def negative(self):
        m = self.m
        # Each failing entry aborts at panic, before unwinding. Restore only
        # synthetic guest headers and the poison/lock bytes for the next input.
        pointers = [self.c, *self.rc.values(), *self.arcs.values()]
        snap = [(p, m.rd(p, 24)) for p in pointers]

        def restore():
            for p, data in snap:
                m.wr(p, data)

        misses = set()
        for key in SITES:
            n = {"game": "Tick", "set": "Tick", "history": "Soldier"}.get(key, key)
            dep = self.r[n]
            field = self.slots[dep]
            original = m.rq(field)
            wrong = m.rq(self.slots[self.bot])
            check(original != wrong, "vtable")
            for mode in ("miss", "conflict"):
                if mode == "miss":
                    m.wr(field, pack(wrong))
                else:
                    m.wr(dep + 16, pack(ALL))
                self.once(key, True)
                kind, file, line, col, txt = self.trap
                check(
                    file
                    == "src/"
                    + FILE.get(key, "graphwar_computer_player_manager")
                    + ".rs",
                    self.trap,
                )
                check(
                    kind
                    == (
                        "borrow"
                        if mode == "conflict"
                        else "expect"
                        if self.old
                        else "unwrap"
                    ),
                    self.trap,
                )
                mod, pc, target = self.calls[-1]
                check(n == mod, (key, n, mod))
                check(
                    m.rq(self.c) == 1 and m.rq(self.c + 16) == 0,
                    "registry restored before panic",
                )
                check(
                    m.rq(dep) == (1 if mode == "miss" else 2),
                    ("Rc at panic", key, mode),
                )
                if mode == "miss":
                    misses.add((file, line, col))
                if not self.player:
                    a, b, c, d, e = SITES[key]
                    check(
                        pc == a
                        and (line, col) == ((b, c) if mode == "miss" else (d, e)),
                        (key, pc, line, col),
                    )
                if key in BOT:
                    check(
                        [name for name, _, _ in self.calls]
                        == list(BOT[: BOT.index(key) + 1]),
                        self.calls,
                    )
                    check(
                        m.u32(self.slot + 8) == self.idle, "bot idle until the launch"
                    )
                    check(
                        sum(k == "mpsc" for k, _, _ in self.timeline)
                        == int(not self.old),
                        "channel before lookup",
                    )
                print(key, mode, hex(pc), "->", hex(target), *self.trap)
                m.wr(field, pack(original))
                restore()
        check(len(misses) == (4 if self.old else 10), "distinct unwrap locations")
        self.once("wrong_event", True)
        print("wrong event", *self.trap)
        check(
            self.trap[0] == "panic"
            and self.trap[4]
            == (
                "FunctionHistoryRecorder expected FunctionInfo"
                if self.old
                else "explicit panic"
            ),
            self.trap,
        )
        check(not self.calls, "wrong event does not look up Soldier")
        restore()
        self.once("wrong_turn", True)
        print("wrong turn", *self.trap)
        check(
            self.trap[0] == "panic"
            and self.trap[4] == "explicit panic"
            and not self.calls,
            self.trap,
        )
        restore()
        for case, p in [("set", self.data_lock), ("Obstacle", self.obstacle_lock)]:
            m.wr(p + 4, b"\1")
            self.once(case, True)
            print("poison", case, *self.trap)
            check(
                self.trap[0] == "result"
                and self.trap[4]
                == (
                    "function data mutex poisoned"
                    if self.old and case == "set"
                    else "called `Result::unwrap()` on an `Err` value"
                ),
                self.trap,
            )
            restore()

    def positive(self):
        m = self.m
        for case in ("no_text", "no_bot"):
            check(not self.once(case) and not self.calls, case)
        weak = m.rq(self.rec_obj)
        m.wr(self.rec_obj, pack(ALL))
        check(not self.once("dead_rec") and not self.calls, "dead_rec")
        m.wr(self.rec_obj, pack(weak))
        print("unresolved text, unknown bot, absent recorder Weak all bypass lookup")
        for case in ("no_soldier", "history", "game", "set", "bot", "busy"):
            steps = self.once(case)
            print(case, self.timeline)
            if case == "busy":
                check(steps == [] and not self.calls, "busy bot")
                continue
            check(m.rq(self.c) == 1 and not m.rq(self.c + 16), "registry released")
            check(
                all(m.rq(p) == 1 and not m.rq(p + 16) for p in self.rc.values()),
                "manager released",
            )
            if case in ("history", "no_soldier"):
                expected = [("wk", "Soldier"), ("Soldier.rc", 2)]
                expected.append(("Soldier.ref", 1))
                if self.old:
                    expected.append(("Soldier.ref", 0))
                if case == "history":
                    expected.append(("history.len", 1))
                    check(
                        m.rd(m.rq(self.history + 32) + 24, 8) == words(7, 101),
                        "history entry",
                    )
                if not self.old:
                    expected.append(("Soldier.ref", 0))
                expected.append(("Soldier.rc", 1))
                check(steps == expected, (case, steps, expected))
            elif case == "game":
                a = [k for k, v in steps if k != "game.len"]
                check(
                    a == ["wk", "Tick.rc", "Tick.rc"] and steps[2][0] == "game.len",
                    steps,
                )
                length = m.rq(self.receiver + 40)
                check(
                    m.u32(m.rq(self.receiver + 32) + (length - 1) * 80 + 72) == 427,
                    "saved tick",
                )
            elif case == "set":
                publish = [("publish", 35)]
                if self.player and not any(k == "publish" for k, v in steps):
                    publish = []  # Inlined add_event. Require the same FIFO contents below.
                check(
                    steps
                    == [
                        ("wk", "Tick"),
                        ("Tick.rc", 2),
                        ("data.lock", 1),
                        ("queue.ref", -1),
                        *publish,
                        ("queue.len", 1),
                        ("queued", 35),
                        ("queue.ref", 0),
                        ("data.lock", 0),
                        ("Tick.rc", 1),
                    ],
                    steps,
                )
            else:
                check([name for name, _, _ in self.calls] == list(BOT), self.calls)
                expected = [] if self.old else [("mpsc", 1)]
                for name in BOT:
                    expected.extend([("wk", name), (name + ".rc", 2)])
                    if name != "Mode":
                        expected.extend(
                            [(name + ".ref", 1), (name + ".arc", 2), (name + ".ref", 0)]
                        )
                    expected.append((name + ".rc", 1))
                    if name == "Obstacle":
                        expected.extend([("obstacle.lock", 1), ("obstacle.lock", 0)])
                if self.old:
                    expected.append(("mpsc", 1))
                expected.extend([("spawn", 1), ("Obstacle.arc", 1)])
                check(steps == expected, ("turn", steps, expected))
                check(
                    self.channel == m.rq(self.slot + 16) and m.u32(self.slot + 8) == 1,
                    "channel published",
                )

    def run(self):
        self.negative()
        self.positive()
        print(
            "PASS", "baseline" if self.old else "player" if self.player else "reference"
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--player", type=Path)
    args = ap.parse_args()
    Case(None, False).run()
    if path := args.baseline or args.player:
        Case(path, bool(args.baseline)).run()
