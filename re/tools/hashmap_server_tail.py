"""Vary only the first-room handoff and disconnect cuts on Linux.

Run real server callbacks and socket framing against in-memory streams. Use
the case-1 bot submission as input. Neither the bot nor Godot runs here.
"""

import argparse
from functools import cache
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const

from addr_probe import Ctx
from bot_setup_delivery import install, Room
from contact_player import player_sites
from hashmap_echo_stack import ECHO, RX
from hashmap_order_analysis import canonical_orig
from hashmap_order_static import (
    ORIG_FN_NAMES,
    ORIG_SO,
    extract_orig_k0_sites,
    find_orig_fde,
    parse_elf_sections,
    parse_fdes,
)
from id_lifetime_cases import CHACHA_PIN, SEED_B
from id_maker_oracle import LINUX, StateOracle, words
from legacy_room import RequestRoom
from linux_oracle import ROOT, _require as check
from player_machine import DI, DX, IP, SI, SP, player_elf_machines
from result_authority import frames
from result_authority_player import OriginalRoom
from server_connection_oracle import HIGH, frame

SEED = struct.unpack("<QQ", bytes.fromhex(SEED_B))
REMOVE = frame("ConnectionRemoved", connection_id=228, reason=None)
EMPTY = frame("FunctionUpdateRequest", player_id=229, function="")
SEEN = "ShotCalculator::seen"
# Events become readable before the listed server Tick. None is a read of zero bytes.
CASES = {
    "early": {507: REMOVE},
    "early_eof": {507: None},
    "early_both": {507: EMPTY + REMOVE},
    "early_reverse": {507: REMOVE + EMPTY},
    "early_split": {507: EMPTY, 508: REMOVE},
    "early_gap": {507: EMPTY, 509: REMOVE},
    "boundary": {508: REMOVE},
    "on_handoff": {508: EMPTY + REMOVE},
    "on_handoff_reverse": {508: REMOVE + EMPTY},
    "on_handoff_split": {508: EMPTY, 509: REMOVE},
    "retry": {507: EMPTY, 508: EMPTY + REMOVE},
    "no_update": {509: REMOVE},
    "coalesced": {509: EMPTY + REMOVE},
    "reverse": {509: REMOVE + EMPTY},
    "split": {509: EMPTY, 510: REMOVE},
    "split_eof": {509: EMPTY, 510: None},
}
# Labels, method names, original entries and the live return PCs for these paths.
CALLS = {
    "request": ("GraphwarGameStateManager::request_update_function", 0x475F50, 0x3E09DF),
    "set": ("GraphwarFunctionManager::set_function", 0x455E30, 0x47610B),
    "parse": ("MathFunction::new", 0x4ED670, 0x455EDE),
    "remove": ("GraphwarGameStateManager::handle_entity_removed_event", 0x476A20, 0x3D1A75),
    "fire": ("GraphwarGameStateManager::fire_functions", 0x470EB0, 0x476DD7),
    "solve": ("GraphwarShotCalculator::calculate_shot_results", 0x3C2BC0, 0x47182B),
}
ORIGINAL_MAPS = {0x783DC6: RX[0], 0x778605: RX[1], 0x3C48E1: SEEN}


@cache
def sites():
    increments, spans = extract_orig_k0_sites(ORIG_SO)
    return {s["addr"]: s for s in increments}, spans


def entropy(m, u):
    check(u.reg_read(DI) == 318)
    n = u.reg_read(DX)
    check(n in (0, 32))
    if n:
        m.draw_count += 1
        m.wr(u.reg_read(SI), bytes.fromhex(CHACHA_PIN))
    return n


class Original(OriginalRoom):
    def start_thread(self):
        self.tags = []
        self.trace(0x522890, self.shared)
        for pc in sites()[0]:
            self.trace(pc, self.creation)
        slots = [
            pc
            for pc, f in self.hook_funcs.items()
            if getattr(f, "__func__", None) is StateOracle.entropy
        ]
        check(len(slots) == 2)
        for slot in slots:
            self.hook_funcs[slot] = lambda u: entropy(self, u)
        super().start_thread()

    def shared(self, u, _):
        self.caller = find_orig_fde(sites()[1], self.rq(u.reg_read(SP)) - 1)

    def creation(self, u, pc):
        row = sites()[0][pc]
        ptr = u.reg_read(getattr(x86_const, "UC_X86_REG_" + row["reg"].upper()))
        if pc == 0x450233:
            self.key = ptr
        check(ptr == self.key and self.rq(ptr) == SEED[0] + len(self.tags))
        event = dict(site=hex(pc), label=ORIG_FN_NAMES.get(row["fn"], ""))
        if pc == 0x3D4D3A:
            event["ev"] = self.subscriptions[-1][1]
        if pc == 0x522906:
            event["label"] += " <- " + ORIG_FN_NAMES[self.caller]
        self.tags.extend(canonical_orig(event, i) for i in range(row["delta"]))

    def process_events(self):
        self.invoke(0x3D3630, self.handler)

    def advance(self, tick, accept, wire):
        row = self.step(tick, accept=accept, receive=wire.items())
        return row["stream"]


class Player(RequestRoom):
    eof = False

    def host(self, u, name):
        if name == "syscall" and u.reg_read(DI) == 318:
            return entropy(self, u)
        if name == "recv" and self.eof:
            check(u.reg_read(DI) == 8)
            return 0
        return super().host(u, name)

    def advance(self, tick, accept, wire):
        self.eof = wire.get(8, b"") is None
        return self.step_wire(tick, accept, {} if self.eof else wire)


def profile(entity):
    bot = entity == 232
    return (
        frame("NameRequest", entity_id=entity, name="bot" if bot else "human")
        + b"".join(
            frame(
                kind + "GraphicsRequest", entity_id=entity, graphics_str="bot_a" if bot else "dummy"
            )
            for kind in ("Skin", "Face", "Hat")
        )
        + frame("RankRequest", entity_id=entity, rank=None if bot else 0)
    )


def prefix():
    return {
        1: frame("GameNameRequest", game_name="test")
        + frame("NewConnectionRequest", major_version="2.0", minor_version="60"),
        6: frame("NewPlayerRequest", connection_id=228) + frame("TickRequest"),
        9: profile(229),
        15: frame("TimeModeChangeRequest") * 2,
        20: frame("NewBotRequest", connection_id=228, level=100),
        25: profile(232),
        58: frame("GameStartRequest"),
        156: frame("FunctionUpdateRequest", player_id=232, function="((abs(x)+x)-(sin(x)*3.40))")
        + frame("FunctionFireRequest", player_id=232),
        157: frame("FunctionsCalculated"),
        405: b"",
        448: b"",
    }


@cache
def functions(path):
    data = path.read_bytes()
    return parse_fdes(data, parse_elf_sections(data)[".eh_frame"])


@cache
def inline_seen(path, solve):
    # Bound the inlined retain pass by its Vec transfers and both sort paths.
    start, end, ordered, _ = player_sites(path, None, solve)
    check(solve <= start < ordered < end)
    data = Ctx(path).elf.read(ordered, end - ordered)
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    code = list(dis.disasm(data, ordered, count=9))
    check([i.mnemonic for i in code] == [
        "lea", "call", "mov", "cmp", "jne", "mov", "mov", "lea", "mov",
    ])
    base = code[2].op_str.split(", ")[0]
    check(code[2].op_str == f"{base}, rax")
    check(code[3].op_str == "byte ptr [rax + 0x10], 1")
    check([i.op_str for i in code[5:]] == [
        f"rax, qword ptr [{base}]",
        f"rdx, qword ptr [{base} + 8]",
        "rcx, [rax + 1]",
        f"qword ptr [{base}], rcx",
    ])
    return code[-1].address


def check_seen(path, solve, owner, origin, pc):
    if owner.endswith("::remove_duplicate_hits"):
        return
    check(owner.endswith("::calculate_shot_results") and origin == solve)
    check(pc == inline_seen(path, solve), (owner, hex(pc)))


class Tail:
    def __init__(self, path):
        opts = {"second": SEED[1], "first": SEED[0]}
        self.m = m = Player(path, **opts) if path else Original(**opts)
        m.draw_count = 0
        self.path = path
        # The script has no other threads to consume the 139 intervening IDs.
        check(m.u32(m.ident if path else LINUX) == 89)
        m.wr(m.ident if path else LINUX, words(228))
        if path:
            m.key = m.tls + m.pick(
                "::RandomState>::new::KEYS::{K#0}::{closure#1}::__RUST_STD_INTERNAL_VAL"
            )
            self.symbols = dict(m.symbols)
        else:
            install(m)
        check(self.count() == 115)
        self.ops, self.stack, self.outputs = [], {}, []
        self.ordinal = 146

    def count(self):
        m = self.m
        check(m.rq(m.key + 8) == SEED[1])
        return m.rq(m.key) - SEED[0]

    def attach(self):
        m = self.m
        for label, (method, entry, _) in CALLS.items():
            if self.path:
                entry = m.pick("::" + (method if m._legacy else method.replace("::", ">::")))
            if label == "solve":
                self.solve = entry
            m.uc.hook_add(UC_HOOK_CODE, self.call, user_data=label, begin=entry, end=entry)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.created, begin=m.key, end=m.key + 7)
        m.uc.ctl_flush_tb()

    def call(self, u, pc, size, label):
        m = self.m
        sp = u.reg_read(SP)
        ret = m.rq(sp)
        if not self.path:
            check(ret == CALLS[label][2], (label, hex(ret)))
        self.stack[label] = sp, ret
        event = 0
        if label == "remove":
            packet = u.reg_read(SI)
            check(m.rq(packet) == HIGH + 14)
            event = m.u32(packet + 8)
        if label == "request":
            check(u.reg_read(SI) & 0xFFFFFFFF == 229)
        if label in ("remove", "fire", "request"):
            check(u.reg_read(DI) == m.gsm)
        self.ops.append((label, event, m.rd(m.gsm + 288, 1)[0], Room.pending(m)))

    def created(self, u, kind, address, size, value, _):
        m, pc = self.m, u.reg_read(IP)
        check((address, size, self.count()) == (m.key, 8, self.ordinal))
        self.ordinal += 1
        check(value == SEED[0] + self.ordinal)
        if self.path:
            origin = find_orig_fde(functions(self.path), pc)
            owner = self.symbols[origin]
            [label] = [
                tag
                for key, tag in (
                    ("regex_automata::util::captures::GroupInfoInner", RX[0]),
                    ("regex_automata::hybrid::dfa::Cache", RX[1]),
                    ("GraphwarShotCalculator", SEEN),
                )
                if key in owner
            ]
            if label == SEEN:
                check_seen(self.path, self.solve, owner, origin, pc)
        else:
            label = ORIGINAL_MAPS[pc]
        names = ("remove", "fire", "solve") if label == SEEN else ("request", "set", "parse")
        prev = 1 << 64
        for name in names:
            sp, ret = self.stack[name]
            check(u.reg_read(SP) <= sp < prev and m.rq(sp) == ret, (label, name))
            prev = sp
        self.ops.append((label, 0, m.rd(m.gsm + 288, 1)[0], Room.pending(m)))

    def step(self, tick, wire):
        accept = [(8, "127.0.0.1")] if tick == 1 else []
        events = self.m.advance(tick, accept, {} if wire == b"" else {8: wire})
        outgoing = self.m.writes.get(8, b"")
        self.outputs.append((tick, events, outgoing))
        return events


def run(path, order):
    t = Tail(path)
    for tick, data in prefix().items():
        t.step(tick, data)
    check(t.count() == 146 and t.m.draw_count == 1)
    t.attach()
    stop = max(order)
    for tick in range(507, stop + 2):
        t.step(tick, order.get(tick, b""))
    return t


def validate(name, outputs, ops, ordinal):
    """Check observed states and order, including paths with no solver call."""
    end = max(CASES[name])
    wait = end >= 508
    # Check both internal delivery and actual output. Removing first may suppress
    # a reply even when the queued update is applied and parsed in full.
    apply_at = {
        "on_handoff": 508,
        "on_handoff_reverse": 508,
        "on_handoff_split": 508,
        "retry": 508,
        "coalesced": 509,
        "reverse": 509,
        "split": 509,
        "split_eof": 509,
    }.get(name)
    update = apply_at is not None
    reversed_order = name in ("on_handoff_reverse", "reverse")
    rejected = name in ("early_both", "early_reverse", "early_split", "early_gap", "retry")
    actors = (229, 232, 230, 231, 233, 234)
    expected = []
    if rejected:
        expected.append(("request", 0, 5, []))
    if update:
        expected.extend((key, 0, 2, [231]) for key in ("request", "set", "parse", *RX))
    for actor in actors:
        active = wait and actor <= 232
        expected.append(("remove", actor, 2 if active else 5, [231] if active else []))
        if wait and actor == 231:
            expected.extend((("fire", 0, 2, []), ("solve", 0, 3, []), (SEEN, 0, 3, [])))
    check(ops == expected, (name, ops))
    check(ordinal == 146 + 3 * update + wait)
    check([t for t, _, _ in outputs] == [*prefix(), *range(507, max(CASES[name]) + 2)])
    events = {t: stream for t, stream, _ in outputs}
    wire = {t: raw for t, _, raw in outputs}
    first = json.loads((ROOT / "fixtures/bot_opening_truth.jsonl").read_text().splitlines()[0])
    check(first["case"] == 1)
    shot = first["first"]
    for tick, msg in [
        (58, {"TurnInfo": {"player_id": 232, "soldier_id": 234}}),
        (156, {"FunctionPoints": shot["endpoints"]}),
        (
            156,
            {
                "FunctionInfo": dict(
                    owner_id=234, function=shot["function"], corrected_function=shot["corrected"]
                )
            },
        ),
        (157, {"FunctionActive": dict(owner_id=234, active_tick=217)}),
        (157, {"LifeQueuedDeath": dict(entity_id=230, tick=405)}),
        (405, {"LifeInfo": dict(entity_id=230, alive=False)}),
    ]:
        check(msg in frames(wire[tick]), (name, tick, msg))
    check(
        [e["EntityRemoved"]["entity_id"] for e in events[end] if "EntityRemoved" in e]
        == list(actors)
    )
    check(
        [
            e["GameStateInfo"]["game_state"]
            for t, rows in events.items()
            if t >= 507
            for e in rows
            if "GameStateInfo" in e
        ]
        == (["WaitingForFunctions", "CalculatingResults", "ExecutingResults"] if wait else [])
        + ["EndingGame"]
    )
    check(events[end + 1][-1] == {"GameStateInfo": {"game_state": "EndingGame"}})
    notice = b""
    if wait:
        notice = (
            frame("TurnCountInfo", turn_count=1)
            + frame("TurnInfo", player_id=229, soldier_id=231)
            + frame("EndOfTurnInfo", end_of_turn_tick=11308, time_mode="Timer3m")
            + frame("GameStateInfo", game_state="WaitingForFunctions")
        )
    echo = frame("FunctionInfo", owner_id=231, function="", corrected_function=None)
    check(echo == b"\x00I" + ECHO.encode())
    for tick in range(507, end + 1):
        prefix_bytes = notice if tick == 508 else b""
        issue = tick == apply_at
        closing = tick == end
        expect = [{"Tick": {"current_tick": tick}}, *frames(prefix_bytes)]
        if issue and not reversed_order:
            expect.extend(frames(echo))
            prefix_bytes += echo
        if closing:
            expect.extend(frames(REMOVE))
            prefix_bytes += REMOVE
        if issue and reversed_order:
            expect.extend(frames(echo))
        if closing:
            expect.append({"EntityRemoved": {"entity_id": 229}})
            check(events[tick][: len(expect)] == expect, (name, tick, expect))
        else:
            check(events[tick] == expect, (name, tick, expect))
        check(wire[tick] == prefix_bytes, (name, tick, wire[tick]))
        check(sum("FunctionInfo" in e for e in events[tick]) == int(issue), (name, tick))
    check(not wire[end + 1])


def trial(path, name):
    t = run(path, CASES[name])
    check(t.count() == t.ordinal)
    validate(name, t.outputs, t.ops, t.ordinal)
    if not path:
        tags = t.m.tags
        check(len(tags) == t.ordinal)

        def digest(n):
            return sha256("\n".join(tags[:n]).encode()).hexdigest()[:16]

        check(digest(146) == "815f9d5af2886a6d")
        if t.ordinal == 147:
            check(digest(147) == "c954bca27f921130")
        if t.ordinal == 150:
            [row] = [
                r
                for r in map(
                    json.loads,
                    (ROOT / "fixtures/hashmap_order_truth.jsonl").read_text().splitlines(),
                )
                if r["scenario"] == "p3_bot_case1"
            ]
            check(row["servers"]["server#1"] == {"count": 150, "sha": digest(150)})
        print(
            name,
            len(tags),
            digest(len(tags)),
            len(t.outputs),
            "steps",
            sum(len(events) for _, events, _ in t.outputs),
            "events",
            sum(len(b) for _, _, b in t.outputs),
            "downlink bytes",
        )
    return t.outputs, t.ops, t.ordinal


def negatives(results):
    outputs, ops, count = results["split"]
    cases = [
        ("early", outputs, ops, count),
        ("split", outputs, ops, 146),
        ("split", outputs[:-1], ops, count),
        ("split", outputs, [e for e in ops if e[0] != SEEN], count),
        ("split", outputs, [e for e in ops if e[0] != "parse"], count),
        ("split", outputs, ops[:9] + [ops[10], ops[9]] + ops[11:], count),
        ("split", outputs, ops[:10] + [("fire", 0, 2, [231])] + ops[11:], count),
        ("split", [(t, ev, b if t != 509 else b[:-1]) for t, ev, b in outputs], ops, count),
    ]
    early = results["early_split"]
    cases.append(("early_split", early[0], early[1][1:], early[2]))
    for a, b in (("coalesced", "reverse"), ("on_handoff", "on_handoff_reverse")):
        for left, right in ((a, b), (b, a)):
            lhs, rhs = results[left], results[right]
            check(lhs[1:] == rhs[1:])
            # Swap just the event sequence or just the downlink for one step.
            for column in (1, 2):
                changed = []
                for row, other in zip(lhs[0], rhs[0], strict=True):
                    changed.append((*row[:column], other[column], *row[column + 1 :]))
                cases.append((left, changed, *lhs[1:]))
    for inputs in cases:
        try:
            validate(*inputs)
        except AssertionError:
            continue
        raise AssertionError("accepted invalid exit observation")
    print(len(cases), "corrupted observations rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--player", type=Path, action="append", default=[])
    group.add_argument("--original-only", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    players = player_elf_machines(args.player)
    if any(arch != 62 for arch in players.values()):
        parser.error("supply Linux x86-64 players")
    reference = {}
    for path in (None, *players):
        for name in CASES:
            actual = trial(path, name)
            if path:
                check(actual == reference[name], (path.name, name))
            else:
                reference[name] = actual
            gc.collect()
        if not path:
            negatives(reference)
    print("PASS Linux original and", len(players), "player(s),", len(CASES), "exit cuts each")


if __name__ == "__main__":
    main()
