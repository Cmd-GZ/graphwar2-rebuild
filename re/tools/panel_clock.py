#!/usr/bin/env python3
"""Compare the Linux play panel clock against an unstripped x86-64 player.

Run with --check --player PATH. Both guests deserialize selected events and
execute their client callbacks. The replay supplies event ticks, not rendered
frames. We compare the timer text, current tick, cached phase, relevant manager
lookups and history clears with the history hidden. Godot calls are intercepted.
The player stops before the pause-icon lookup. No transport or wall clock runs.
"""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE

from game_client_oracle import HIGH
from linux_oracle import REF_DIR, SHA256, _require as check
from play_screen_process_oracle import Panel
from player_client_machine import PlayerRoom
from player_machine import DI, SI, DX, SP, IP
from server_connection_oracle import frame

REPLAY = REF_DIR / "replays/gw2-replays-snapshot/replays/1782642102"
REPLAY_SHA256 = "59305e85810ff5dee6711bf8681eda638b4fc723217fe20daa7ed494806f60f8"
CLOCK_EVENTS = {"GameStateInfo", "TurnCountInfo", "EndOfTurnInfo", "TurnLimitInfo"}


def panel_sites(m):
    """Resolve actual call edges. The player can have multiple RTTI bodies per type."""
    suffixes = {
        "Tick": "::get_module::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>",
        "Turn": "::get_module::<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>",
        "GameState": "::get_module::<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>",
        "deadline": "::GraphwarTurnManager>::get_end_of_turn_tick",
        "format": "::graphwar_play_screen_control::format_timer_label",
        "label_rtti": "::Label>>::check_rtti",
        "rich_rtti": "::RichTextLabel>>::check_rtti",
        "timer": "::Label>::set_text::<&str>",
        "clear": "::RichTextLabel>::clear",
        "release": "::GraphwarTickHandler>>>::drop_slow",
    }
    proc = m.pick("::GraphwarPlayScreenControl>::process")
    end = min(pc for pc, _ in m.symbols if pc > proc)
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True
    calls = []
    for ins in dis.disasm(m.rd(proc, end - proc), proc):
        if ins.mnemonic != "call":
            continue
        op = ins.operands[0]
        target = None
        if op.type == X86_OP_IMM:
            target = op.imm
        elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP and not op.mem.index:
            slot = ins.address + ins.size + op.mem.disp
            target = m.relative_slots.get(slot)
            if target is not None:
                check(m.rq(slot) == target, ("panel GOT", hex(slot)))
        calls.append((ins.address + ins.size, target))

    called = {target for _, target in calls}
    sites = {}
    for key, suffix in suffixes.items():
        hits = {pc for pc, name in m.symbols if pc in called and name.endswith(suffix)}
        check(len(hits) == 1, ("missing or ambiguous panel callee", key, hits))
        sites[key] = hits.pop()
    keys = {pc: key for key, pc in sites.items()}
    check(len(keys) == len(sites), "aliased panel targets")
    ticks = [i for i, (_, t) in enumerate(calls) if t == sites["Tick"]]
    check(len(ticks) == 3, ("Tick call sites", ticks))
    third = ticks[2]
    order = [keys[t] for _, t in calls[:third] if t in keys]
    check(
        order
        == [
            "Tick",
            "Turn",
            "deadline",
            "GameState",
            "format",
            "label_rtti",
            "timer",
            "release",
            "Tick",
            "GameState",
            "Turn",
            "rich_rtti",
            "clear",
            "rich_rtti",
            "clear",
            "release",
        ],
        ("unexpected panel call order", order),
    )
    # Stop at the join after the second Tick Rc release, before the third
    # lookup starts borrowing the registry for the play/pause icon.
    stop, target = calls[third - 1]
    check(target == sites["release"], "unrecognized pause-icon boundary")
    return proc, stop, sites


class PlayerPanel(PlayerRoom):
    def __init__(self, path):
        super().__init__(path, 77)
        self.backend = self.alloc(0x300)
        self.ctrl = self.alloc(144)
        self.wr(self.ctrl + 0x88, bytes([0, 1, 0, 0, 0]))
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.tick_once = self.pick("::GraphwarGameClient>::tick")
        self.proc, self.stop, sites = panel_sites(self)
        self.trace = []
        self.rendering = False
        for key in ("Tick", "Turn", "GameState"):
            pc = sites[key]
            self.uc.hook_add(UC_HOOK_CODE, self.lookup, key, begin=pc, end=pc)
        for key, fn in (
            ("label_rtti", lambda _: 0),
            ("rich_rtti", lambda _: 0),
            ("clear", self.clear),
            ("timer", self.timer),
        ):
            pc = sites[key]
            check(pc not in self.hooks, ("existing hook", key))
            self.hooks[pc] = fn
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        self.uc.ctl_flush_tb()
        # Negative control. An empty backend must return without touching the UI.
        self.rendering = True
        self.invoke(self.proc, self.ctrl, self.backend)
        self.rendering = False
        check(not self.trace, ("no client", self.trace))
        self.wr(self.backend + 0x1E0, self.rd(self.client, 72))
        print(f"panel {self.proc:#x} .. {self.stop:#x} (exclusive)")

    def lookup(self, u, pc, size, key):
        if self.rendering:
            registry = self.rq(self.modules)
            check(u.reg_read(DI) == registry + 24 and self.rq(registry + 16) == 1, key)
            self.trace.append(("get:" + key, ()))

    def clear(self, u):
        check(self.rendering and u.reg_read(DI) == self.ctrl + 56, "history label")
        self.trace.append(("clear", ()))

    def timer(self, u):
        check(self.rendering and u.reg_read(DI) == self.ctrl + 40, "timer label")
        n = u.reg_read(DX)
        check(0 < n < 1024, ("timer size", n))
        self.trace.append(("timer", (self.rd(u.reg_read(SI), n).decode("ascii"),)))

    def feed(self, events):
        for name, fields in events:
            raw = frame(name, **fields)[2:]
            p, msg = self.alloc(len(raw)), self.alloc(72)
            self.wr(p, raw)
            self.invoke(self.decode, msg, p, len(raw))
            check(0 <= self.rq(msg) - HIGH < 74, ("decode", name))
            self.invoke(self.remote, msg, self.client, self.modules)
        self.invoke(self.pump, self.handler)

    def prefix(self):
        self.trace.clear()
        self.rendering = True
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
        self.wr(sp, struct.pack("<Q", self.RET_SENTINEL))
        for reg, value in ((SP, sp), (DI, self.ctrl), (SI, self.backend)):
            self.uc.reg_write(reg, value)
        self.uc.emu_start(self.proc, self.stop, timeout=5_000_000)
        self.rendering = False
        check(self.uc.reg_read(IP) == self.stop, "panel failed to reach pause-icon boundary")
        check(self.rq(self.rq(self.modules) + 16) == 0, "registry borrow leaked")
        for i in (1, 7, 13):
            p = self.managers[i]
            check(self.rq(p - 8) == 0 and self.rq(p - 24) == 1, ("manager borrow or Rc", i))
        return self.trace.copy()


def replay():
    raw = REPLAY.read_bytes()
    check(hashlib.sha256(raw).hexdigest() == REPLAY_SHA256, ("unexpected replay", REPLAY))
    for i, line in enumerate(gzip.decompress(raw).splitlines(), 1):
        rec = json.loads(line)
        [(name, fields)] = rec["event"].items()
        if name in CLOCK_EVENTS:
            yield f"{REPLAY.name}:{i} {name}", [(name, fields)], 0, rec["tick"]


def stress():
    def state(name):
        return "GameStateInfo", dict(game_state=name)

    def reply(n):
        return "TickReply", dict(current_tick=n)

    def deadline(n, mode="Timer1m"):
        return "EndOfTurnInfo", dict(end_of_turn_tick=n, time_mode=mode)

    def limit(n):
        return "TurnLimitInfo", dict(turn_limit=n)

    def count(n):
        return "TurnCountInfo", dict(turn_count=n)

    def step(note, *events, ticks=0):
        return note, events, ticks, None

    yield step("start", state("Setup"), reply(100), limit(4), count(2))
    yield step("finite beats limit", state("WaitingForFunctions"), deadline(3700))
    yield step("one tick", ticks=1)
    yield step("early submission", state("CalculatingResults"), reply(222))
    yield step("sync ignores correction", state("SynchronizingResults"), reply(100))
    yield step("sync local time", ticks=60)
    yield step("execution ignores correction", state("ExecutingResults"), reply(100))
    yield step("execution local time", ticks=60)
    yield step("endgame rewinds", state("EndingGame"), reply(100))
    yield step("endgame local time", ticks=60)
    yield step("new input before deadline update", state("WaitingForFunctions"))
    yield step("deadline update", deadline(220, "Timer30s"))
    yield step("last 59 ticks", ticks=1)
    yield step("at deadline", ticks=59)
    yield step("expired", ticks=1)
    yield step("rewound", reply(159))
    yield step("infinite with stale nonzero value", deadline(123456, "TimerInf"))
    yield step("turn count saturation", count(0xFFFFFFFF))
    yield step("turn limit absent", limit(None))
    yield step("infinite canonical", deadline(0, "TimerInf"))
    yield step("count maximal", limit(0xFFFFFFFF), count(0))
    yield step("finite zero beats limit", deadline(0, "Timer30s"))
    yield step("max tick span", reply(0), deadline(0xFFFFFFFF))
    yield step("wrapped deadline", reply(0xFFFFFFFE), deadline(1798, "Timer30s"))
    yield step("last representable tick", ticks=1)
    yield step("clock wraps", ticks=1)
    yield step("late correction resumes", reply(0xFFFFFFFF))
    yield step("stale correction reversed", reply(1))


def compare(path, cases):
    ref, player = Panel(), PlayerPanel(path)
    ref.wq(ref.owner + 0x1F8, 0)
    check(not ref.run(view=False, dirty=0, last=0), "reference accessed UI without a client")
    ref.wr(ref.owner + 0x1F8, ref.rd(ref.client, 72))
    rows = []
    last = 0
    for note, events, ticks, recorded in cases:
        for m, advance, pump in ((ref, 0x518240, 0x3D3630), (player, player.tick_once, player.pump)):
            if recorded is not None:
                m.wr(m.tick + 64, struct.pack("<I", recorded))
            if events:
                m.feed(events)
            for _ in range(ticks):
                m.invoke(advance, m.client)
                m.invoke(pump, m.handler)
        log = ref.run(view=False, dirty=0, last=last)
        end = next(i for i, (key, _, _) in enumerate(log) if key == "clone") - 1
        check(end > 0 and log[end][0] == "get:Tick", ("reference pause-icon boundary", note))
        expected = [(k, v) for k, v, _ in log[:end]]
        actual = player.prefix()
        check(actual == expected, (note, "panel calls", expected, actual))
        now = ref.u32(ref.tick + 64)
        last = ref.rd(ref.ctrl + 0x8C, 1)[0]
        observed = player.u32(player.tick + 64), player.rd(player.ctrl + 0x8C, 1)[0]
        check(observed == (now, last), (note, "tick and phase", (now, last), observed))
        [text] = [v[0] for k, v in expected if k == "timer"]
        rows.append((now, last, text))
        print(f"{note:34} {now:10} {last} {text!r:14}", " ".join(k for k, _ in actual))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    print("Linux reference", SHA256)
    path = args.player.resolve()
    recorded = compare(path, replay())
    check(len(recorded) == 16, ("replay sample count", len(recorded)))
    check(
        recorded[8:11] == [(48324, 5, "00:39"), (48324, 5, "00:59"), (48324, 2, "00:59")],
        "same-tick event order",
    )
    check(recorded[-1] == (51384, 6, "00:08"), "ending phase")
    synthetic = compare(path, stress())
    check(len(synthetic) == 28, ("synthetic sample count", len(synthetic)))
    print("OK: 16 replay arrivals + 28 synthetic steps = 44 clock samples, no-client guard passed")


if __name__ == "__main__":
    main()
