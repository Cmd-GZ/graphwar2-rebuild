#!/usr/bin/env python3
"""Compare the Linux play panel clock against an unstripped x86-64 player.

Repeat --player PATH for v0 builds. Use --legacy-player for rustc 1.96 with
legacy symbols or --previous for the old single-string timer. Both guests deserialize selected events and
execute their client callbacks. The replay supplies event ticks, not rendered
frames. We compare the timer text, current tick, cached phase, relevant manager
lookups and history clears with the history hidden. Godot calls are intercepted.
The first two Tick lookups bracket the setter, manager references and String
lifetimes. The player stops before the pause-icon lookup. No transport or wall clock runs.
"""

import argparse
import gc
from collections import Counter
from copy import copy
import gzip
import hashlib
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from game_client_oracle import HIGH
from history_recording_pair import LinuxRoom
from linux_oracle import REF_DIR, SHA256, _require as check
from play_screen_process_oracle import Panel
from player_client_machine import PlayerRoom
from player_machine import DI, SI, DX, SP, IP, rustc_196, player_elf_machines
from server_connection_oracle import frame

REPLAY = REF_DIR / "replays/gw2-replays-snapshot/replays/1782642102"
REPLAY_SHA256 = "59305e85810ff5dee6711bf8681eda638b4fc723217fe20daa7ed494806f60f8"
CLOCK_EVENTS = {"GameStateInfo", "TurnCountInfo", "EndOfTurnInfo", "TurnLimitInfo"}


def legacy_panel_sites(m, calls):
    """Resolve erased 1.96 generics by the returned Rc and the actual UI call pairs."""
    owners = m.legacy_module_types()
    targets = {t for _, t in calls}
    sites = {}
    classes = {
        "GraphwarTickHandler": (1, "Tick"),
        "GraphwarTurnManager": (13, "Turn"),
        "GraphwarGameStateManager": (7, "GameState"),
    }
    m.managers = {}
    getters = m.sites("gw2_rebuild::graphwar_module_container::GraphwarModuleContainer::get_module")
    for pc in sorted(targets.intersection(getters)):
        rc = m.invoke(pc, m.rq(m.modules) + 24)
        check(rc in owners and m.rq(rc) == 2, "panel lookup must return a live Rc clone")
        m.wr(rc, struct.pack("<Q", 1))  # release exactly the probe's clone
        if owners[rc] in classes:
            slot, key = classes[owners[rc]]
            check(slot not in m.managers, ("duplicate panel getter", key))
            m.managers[slot] = rc + 24
            sites[key] = pc
    check(set(m.managers) == {1, 7, 13}, "missing legacy panel module")
    m.tick = m.managers[1]
    sites["deadline"] = m.pick("::GraphwarTurnManager>::get_end_of_turn_tick")
    ticks = [i for i, (_, t) in enumerate(calls) if t == sites["Tick"]]
    check(len(ticks) == 3, "missing legacy panel Tick calls")
    release = calls[ticks[-1] - 1][1]
    check(release in m.sites("alloc::rc::Rc<T,A>::drop_slow"), "legacy panel release")
    sites["release"] = release

    label = set(m.sites("godot_core::gen::classes::label::re_export::Label::set_text"))
    clear = set(m.sites("godot_core::gen::classes::rich_text_label::re_export::RichTextLabel::clear"))
    rtti = set(m.sites("godot_core::obj::raw_gd::RawGd<T>::check_rtti"))
    for i, (_, pc) in enumerate(calls[:ticks[-1]]):
        if pc not in (label | clear):
            continue
        check(i, "missing preceding call")
        end, before = calls[i - 1]
        check(before in rtti, "missing legacy panel RTTI")
        if pc in label:
            # A static five-space slice sets edx. The other branches pass a
            # stack String. TimerSpan checks the live receiver, bytes and frees.
            seq = m.rd(end, 15)
            if seq.startswith(b"\x48\x8d\x35"):
                ptr = end + 7 + int.from_bytes(seq[3:7], "little", signed=True)
                check(m.rd(ptr, 5) == b"     " and seq[7:12] == b"\xba\x05\0\0\0", "timer blank")
                key = "&str"
            else:
                check(seq.startswith((b"\x48\x89\xe6", b"\x48\x8d\x74\x24")), "stack timer String")
                key = "&String"
            guard = "label_rtti"
        else:
            key, guard = "clear", "rich_rtti"
        check(sites.setdefault(guard, before) == before, "inconsistent legacy RTTI")
        check(sites.setdefault(key, pc) == pc, "inconsistent legacy setter")
    check(set(sites) >= {"&str", "&String", "clear"}, "missing legacy panel setters")
    return sites


def panel_sites(m, *, legacy=False):
    """Resolve actual call edges. The player can have multiple RTTI bodies per type."""
    suffixes = {
        "Tick": "::get_module::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>",
        "Turn": "::get_module::<gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager>",
        "GameState": "::get_module::<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>",
        "deadline": (
            "::GraphwarTurnManager>::get_end_of_turn_tick",
            "::GraphwarTurnManager>::deadline_words",
        ),
        "label_rtti": "::Label>>::check_rtti",
        "rich_rtti": "::RichTextLabel>>::check_rtti",
        "&str": "::Label>::set_text::<&str>",
        "&String": "::Label>::set_text::<&alloc::string::String>",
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

    if legacy:
        sites = legacy_panel_sites(m, calls)
    else:
        called = {target for _, target in calls}
        sites = {}
        for key, suffix in suffixes.items():
            hits = {pc for pc, name in m.symbols if pc in called and name.endswith(suffix)}
            if key == "&String" and not hits:
                continue
            check(len(hits) == 1, ("missing or ambiguous panel callee", key, hits))
            sites[key] = hits.pop()
    keys = {pc: key for key, pc in sites.items()}
    check(len(keys) == len(sites), "aliased panel targets")
    ticks = [i for i, (_, t) in enumerate(calls) if t == sites["Tick"]]
    check(len(ticks) == 3, ("Tick call sites", ticks))
    third = ticks[2]
    # The compiler may duplicate the RTTI/setter pair for the different arms.
    # Check the branch actually taken in TimerSpan.
    order = [
        keys[t]
        for _, t in calls[:third]
        if t in keys and keys[t] not in ("label_rtti", "&String", "&str")
    ]
    check(
        order
        == [
            "Tick",
            "Turn",
            "deadline",
            "GameState",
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


class TimerSpan:
    """Observe from the first Tick lookup to the second, excluding TimeProbe."""

    def __init__(self, vm, sites=None):
        self.vm = vm
        self.original = sites is None
        self.n = None
        if sites is None:
            cells = {k: vm.cells[k] for k in ("Tick", "Turn", "GameState")}
            check(vm.rq(0x9BA5A0) == 0x528070 and vm.rq(0x9BA718) == 0x91DED0, "reference GOT")
            hooks = {
                0x46AA50: "tick",
                0x91DED0: "format",
                0x528070: "free",
                0x4061A0: "rtti",
                0x3EC130: "&String",
                0x3EC410: "&str",
            }
            for pc, op in hooks.items():
                vm.trace(pc, lambda u, _, op=op: self.observe(u, op))
        else:
            cells = {
                name: vm.managers[i] - 24
                for name, i in (("Tick", 1), ("Turn", 13), ("GameState", 7))
            }
            for pc, op in (
                (sites["Tick"], "tick"),
                (vm.one("alloc::fmt::format::format_inner"), "format"),
            ):
                vm.uc.hook_add(
                    UC_HOOK_CODE, lambda u, _, __, key: self.observe(u, key), op, begin=pc, end=pc
                )
            pc = vm.one("__rustc::__rust_dealloc")
            discard = vm.hooks[pc]
            vm.hooks[pc] = lambda u: self.observe(u, "free") or discard(u)
        self.cells = cells
        for name, base in cells.items():
            vm.uc.hook_add(UC_HOOK_MEM_WRITE, self.rc, name, begin=base, end=base)
        gs = cells["GameState"]
        vm.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.borrow, begin=gs + 16, end=gs + 16
        )
        for a, b in ((0xE0, 0xE7), (0x130, 0x133)):
            vm.uc.hook_add(UC_HOOK_MEM_READ, self.read, gs, begin=gs + a, end=gs + b)

    def begin(self):
        self.n = 0
        self.ops = []
        self.label = None
        self.seconds = None

    def rc(self, u, access, addr, size, value, name):
        if self.n == 1:
            check(size == 8 and value in (1, 2), ("Rc", name, value))
            self.ops.append(("+" if value == 2 else "-") + name)

    def borrow(self, u, access, addr, size, value, _):
        if self.n == 1:
            check(access == UC_MEM_READ and size == 8, "unexpected GameState borrow update")
            self.ops.append("borrow?")

    def read(self, u, access, addr, size, value, gs):
        if self.n == 1:
            check(size == 4, ("game state load width", addr - gs, size))
            self.ops.append({0xE0: "limit?", 0xE4: "limit", 0x130: "count"}[addr - gs])

    def observe(self, u, op):
        if self.n is None:
            return
        if op == "tick":
            self.n += 1
            return
        if self.n != 1:
            return
        m = self.vm
        a, b, n = (u.reg_read(r) for r in (DI, SI, DX))
        if op in ("&String", "&str", "rtti"):
            check(a == m.ctrl + 40 and all(m.rq(p + 16) == 0 for p in self.cells.values()), op)
        if op in ("&String", "&str"):
            check(self.label is None, "timer set twice")
            if op == "&String":
                cap, b, n = struct.unpack("<3Q", m.rd(b, 24))
                check(n <= cap < 1024, ("timer capacity", cap, n))
            else:
                cap = None
            check(0 < n < 1024, ("timer size", n))
            self.label = b, cap, m.rd(b, n).decode("ascii")
        if op == "free":
            check(n == 1 and 2 <= b < 1024, ("String dealloc", b, n))
            if self.label is None:
                self.seconds = a, m.rd(a, 2).decode("ascii")
                op = "drop seconds"
            else:
                addr, cap, text = self.label
                check(a == addr and (cap is None or b == cap), "timer String allocation")
                check(m.rd(a, len(text)) == text.encode("ascii"), "timer bytes at drop")
                op = "drop timer"
        self.ops.append(op)

    def end(self, text, previous):
        check(self.n >= 2 and self.label and self.label[2] == text, "timer lookup bracket")
        self.n = None
        blank, clock = text == "     ", ":" in text
        want = ["+Tick", "+Turn"]
        if not clock:
            want += ["+GameState", "borrow?", "limit?"]
            if previous or not blank:
                want += ["limit", "count"]
        if not blank:
            want += ["format"]
        if clock and not previous:
            want += ["format", "drop seconds"]
            check(self.seconds and self.seconds[1] == text[-2:], ("seconds", self.seconds, text))
            check(self.seconds[0] != self.label[0], "aliased seconds buffer")
        want += ["rtti", "&str" if blank or previous else "&String"]
        if previous or not blank:
            want += ["drop timer"]
        else:
            addr = self.label[0]
            check(addr == 0x1BF8BB if self.original else addr < self.vm.HEAP_BASE, "blank literal")
        if not clock:
            want += ["-GameState"]
        want += ["-Turn", "-Tick"]
        check(self.ops == want, ("timer lifetime", text, self.ops, want))
        return " ".join(self.ops)


class TimerPanel:
    def attach(self, *, legacy=False):
        self.backend = self.alloc(0x300)
        self.ctrl = self.alloc(144)
        self.wr(self.ctrl + 0x88, bytes([0, 1, 0, 0, 0]))
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.tick_once = self.pick("::GraphwarGameClient>::tick")
        self.proc, self.stop, sites = panel_sites(self, legacy=legacy)
        self.span = TimerSpan(self, sites)
        self.trace = []
        self.rendering = False
        for key in ("Tick", "Turn", "GameState"):
            pc = sites[key]
            self.uc.hook_add(UC_HOOK_CODE, self.lookup, key, begin=pc, end=pc)
        for key, fn in (
            ("label_rtti", lambda u: self.span.observe(u, "rtti")),
            ("rich_rtti", lambda _: 0),
            ("clear", self.clear),
            ("&str", lambda u: self.timer(u, "&str")),
            ("&String", lambda u: self.timer(u, "&String")),
        ):
            if key not in sites:
                continue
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

    def timer(self, u, form):
        check(self.rendering and self.span.n == 1, "timer outside first Tick pass")
        self.span.observe(u, form)
        self.trace.append(("timer", (self.span.label[2],)))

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


class PlayerPanel(TimerPanel, PlayerRoom):
    def __init__(self, path):
        super().__init__(path, 77)
        self.attach()


class LegacyPanel(TimerPanel, LinuxRoom):
    def __init__(self, path):
        check(rustc_196(path), "expected a Rust 1.96 legacy panel")
        super().__init__(path)
        check(
            self.sites("gw2_rebuild::graphwar_game_client::GraphwarGameClient::tick"),
            "missing legacy client tick",
        )
        self.open_client()
        self.attach(legacy=True)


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


def check_mutations(span, text, rejected):
    """Perturb a copy of the captured trace, leaving both guests intact."""
    def reject(kind, **updates):
        trial = copy(span)
        vars(trial).update(updates)
        try:
            trial.end(text, False)
        except AssertionError:
            rejected[kind] += 1
            return
        raise AssertionError(("missed timer change", text, kind))

    ops = span.ops
    for i in range(len(ops)):
        reject("omit", ops=ops[:i] + ops[i + 1 :])
    swap = {"&String": "&str", "&str": "&String"}
    reject("argument", ops=[swap.get(op, op) for op in ops])
    if ":" in text:
        reject("seconds", seconds=(span.seconds[0], "xx"))
    if text == "     ":
        reject("blank", label=(span.cells["GameState"], None, text))
    else:
        order = ops.copy()
        i = order.index("drop timer")
        order[i - 1], order[i] = order[i], order[i - 1]
        reject("early drop", ops=order)


class BackendAccess:
    """Trace the two client words read before the first module lookup."""

    def __init__(self, m):
        self.m, self.log = m, []
        self.slot = m.owner + 24 + 0x1E0
        check(m.rq(m.client) == m.rq(m.handler) == m.queue, "client and handler queue")
        check(m.rq(m.client + 64) == m.modules, "client module container")
        m.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=self.slot, end=self.slot + 71)
        m.uc.hook_add(UC_HOOK_CODE, self.lookup, begin=0x3DCC92, end=0x3DCC92)
        m.uc.ctl_flush_tb()

    def read(self, u, access, addr, size, value, _):
        self.log.append((u.reg_read(IP), addr - self.slot, size, self.m.rq(addr)))

    def lookup(self, u, pc, size, _):
        self.log.append((pc, u.reg_read(DI), self.m.rq(self.m.modules + 16)))

    def verify(self, present):
        m = self.m
        want = [(0x3DCC4B, 0, 8, m.queue if present else 0)]
        if present:
            want.extend(((0x3DCC68, 64, 8, m.modules), (0x3DCC92, m.modules + 24, 1)))
        check(self.log == want, ("play panel client access", self.log, want))
        self.log.clear()


def compare(path, cases, previous, rejected=None, panel=PlayerPanel):
    ref, player = Panel(), panel(path)
    span = TimerSpan(ref)
    access = BackendAccess(ref)
    ref.wq(access.slot, 0)
    check(not ref.run(view=False, dirty=0, last=0), "reference accessed UI without a client")
    access.verify(False)
    ref.wr(access.slot, ref.rd(ref.client, 72))
    rows = []
    last = 0
    for note, events, ticks, recorded in cases:
        for m, advance, pump in (
            (ref, 0x518240, 0x3D3630),
            (player, player.tick_once, player.pump),
        ):
            if recorded is not None:
                m.wr(m.tick + 64, struct.pack("<I", recorded))
            if events:
                m.feed(events)
            for _ in range(ticks):
                m.invoke(advance, m.client)
                m.invoke(pump, m.handler)
        span.begin()
        player.span.begin()
        log = ref.run(view=False, dirty=0, last=last)
        access.verify(True)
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
        if rejected is not None:
            check_mutations(span, text, rejected)
        before = span.end(text, False)
        after = player.span.end(text, previous)
        check((before != after) == previous, (note, before, after))
        rows.append((now, last, text))
        print(f"{note:34} {now:10} {last} {text!r:14}", " ".join(k for k, _ in actual))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true", help="perturb the original timer trace")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--player", type=Path, action="append")
    inputs.add_argument("--legacy-player", type=Path, action="append", help="Linux rustc 1.96 with legacy symbols")
    inputs.add_argument("--previous", type=Path, action="append", help="require the old &str and eager limit reads")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    print("Linux reference", SHA256)
    paths = args.player or args.previous or args.legacy_player
    if set(player_elf_machines(paths).values()) != {62}:
        parser.error("expected Linux x86-64 players")
    panel = LegacyPanel if args.legacy_player else PlayerPanel
    for path in paths:
        run(path, panel, args.previous is not None, args.negative)
        gc.collect()
    print("matched", len(paths), "players")


def run(path, panel, previous, negative):
    rejected = Counter() if negative else None
    recorded = compare(path, replay(), previous, rejected, panel)
    check(len(recorded) == 16, ("replay sample count", len(recorded)))
    check(
        recorded[8:11] == [(48324, 5, "00:39"), (48324, 5, "00:59"), (48324, 2, "00:59")],
        "same-tick event order",
    )
    check(recorded[-1] == (51384, 6, "00:08"), "ending phase")
    synthetic = compare(path, stress(), previous, rejected, panel)
    if rejected is not None:
        print("rejected timer mutations", dict(rejected))
    check(len(synthetic) == 28, ("synthetic sample count", len(synthetic)))
    clocks = [text for _, _, text in recorded + synthetic]
    blank = clocks.count("     ")
    timed = sum(":" in value for value in clocks)
    print(
        "timer lifetime",
        "expected prior differences" if previous else "matched",
        "timed",
        timed,
        "blank",
        blank,
        "limited",
        len(clocks) - timed - blank,
    )
    print("OK: 16 replay arrivals + 28 synthetic steps = 44 clock samples, no-client guard passed")


if __name__ == "__main__":
    main()
