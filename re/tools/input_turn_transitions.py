#!/usr/bin/env python3
"""Compare Linux LineEdit turn transitions, including actual replay checkpoint seeks.

The engine boundary and the 22-manager clients come from input_signal_lifetime.
This probe adds passive manager, vector, selection and UI traces. It controls
only the empty turn table's hash keys for the fixed permutations. It neither
runs Godot nor drains deferred callbacks. Inputs are synthetic JSON events.
"""

import argparse
import gc
import hashlib
import itertools
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_MEM_WRITE

from input_signal_lifetime import (
    BIND,
    DEFER,
    PROCESS,
    ROOT,
    Q,
    Input,
    observed,
    registrations,
    state,
    world,
)
from linux_oracle import REF_DIR, SHA256, _require as check
from player_machine import DI, DX, SI, SP
from player_node_misses import calls

GETTERS = (
    ("turn", 0x46B740, "TurnManager"),
    ("soldier", 0x46A770, "SoldierManager"),
    ("local", 0x46C430, "LocalPlayerManager"),
    ("bots", 0x46B460, "ComputerPlayerManager"),
    ("state", 0x46BE70, "GameStateManager"),
    ("fn", 0x46BB90, "FunctionManager"),
)
SEEDS = (1, 2, 3, 5, 7, 9)
PIDS = (7, 11, 22)
TEXT = {107: "x+π", 111: "", 122: "e\u0301π🚀"}
WAIT, EXEC = "WaitingForFunctions", "ExecutingResults"


def instruction(m, address, suffix):
    return address if isinstance(m, Input) else m.pick(suffix)


def trace(m, pc, func):
    if isinstance(m, Input):
        check(pc not in m.hook_funcs, hex(pc))
        m.trace(pc, lambda u, _: func(u))
    else:
        check(pc not in m.hooks, hex(pc))
        m._trace(pc, func)


def selection(m):
    def opt(off):
        tag = m.u32(m.editor + off)
        check(tag in (0, 1), ("invalid Option", off, tag))
        return m.u32(m.editor + off + 4) if tag else None

    return opt(0x30), opt(0x38)


class Frames:
    def __init__(self, m, label):
        self.m, self.label, self.rows = m, label, []
        self.running = False
        self.last = None
        self.editable = None
        original_log = m.log

        def log(*op):
            if self.running:
                self.timeline.append((op, selection(m)))
            original_log(*op)

        m.log = log
        for key, pc, name in GETTERS:
            if not isinstance(m, Input):
                (pc,) = {
                    a
                    for a, n in m.symbols
                    if "::get_module::<" in n and n.endswith("::Graphwar" + name + ">")
                }
            trace(m, pc, lambda _, key=key: self.module(key))
        vector = instruction(m, 0x463460, "::GraphwarTurnManager>::get_current_turn_soldiers")
        if isinstance(m, Input):
            self.after = 0x4FD804
        else:
            (self.after,) = [ops[i + 1][0] for ops, i in calls(m, m.proc, vector)]
        trace(m, vector, self.enter)
        trace(m, self.after, self.leave)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=m.editor + 0x30, end=m.editor + 0x3F)
        m.uc.ctl_flush_tb()

    def module(self, key):
        if self.running:
            self.timeline.append((("module", key), selection(self.m)))

    def enter(self, u):
        if self.running:
            check(self.m.rq(u.reg_read(SP)) == self.after, "vector caller")
            self.vec = u.reg_read(DI)

    def leave(self, _):
        if self.running:
            m, p = self.m, self.vec
            cap, buf, n = struct.unpack("<3Q", m.rd(p, 24))
            check(n <= cap < 128)
            order = tuple(m.u32(buf + i * 4) for i in range(n))
            self.timeline.append((("vector", order), selection(m)))
            self.order = order

    def write(self, u, kind, addr, size, value, _):
        if self.running:
            for off, slot in ((0x34, "candidate"), (0x3C, "last")):
                i = self.m.editor + off - addr
                if 0 <= i <= size - 4:
                    self.writes.append((slot, (value >> (8 * i)) & 0xFFFFFFFF))

    def step(self, label, count, ids, local, texts, waiting=True, orphan=()):
        m = self.m
        prev = selection(m)
        check(prev[1] == self.last)
        gsm = m.refs["state"] + 24
        check(m.u32(gsm + 280) == count and (m.rd(gsm + 288, 1) == b"\2") == waiting, label)
        initial = m.text
        self.timeline, self.writes, self.order = [], [], None
        before = state(m)
        self.running = True
        try:
            actual = observed(m, PROCESS)
        finally:
            self.running = False
        check(state(m) == before and m.grab == 0 and m.rq(m.guard + 16) == 0, "borrow leak")
        check(
            self.order is not None and sorted(self.order) == sorted(ids), (label, self.order, ids)
        )
        # Selection is determined by the actual vector, never by insertion order.
        visited, chosen = [], None
        for sid in self.order:
            if sid not in orphan:
                visited.append(("candidate", sid))
                chosen = sid
                if sid in local:
                    break
        ours = chosen in local
        expected = [(op, prev) for op in ROOT + BIND]
        expected.extend((("module", key), prev) for key, *_ in GETTERS[:-1])
        expected.append((("vector", self.order), (None, self.last)))
        expected.append((("module", "fn"), (chosen, self.last)))
        ui, out = [], initial
        if ours and waiting and self.last != count:
            self.last = count
            visited.append(("last", count))
            refresh = True
        else:
            refresh = chosen is not None and not ours
        if refresh:
            ui.append(("query", chosen))
            out = texts.get(chosen, "")
            if chosen in texts:
                ui.append(("get", initial))
                if initial != out:
                    ui += [("set", out), ("redraw",)]
            else:
                ui.append(("set", ""))
            ui.append(("editable", False))
            if ours:
                ui += [("editable", True), ("grab", False), *DEFER]
            else:
                ui += [("get", out), ("column", len(out)), *DEFER, ("redraw",)]
        elif not ours:
            ui.append(("editable", False))
        final = (chosen, self.last)
        expected.extend((op, final) for op in ui)
        check(self.timeline == expected, (self.label, label, self.timeline, expected))
        check(self.writes == visited, (label, self.writes, visited))
        check(selection(m) == final and m.text == out, (label, selection(m), final, m.text, out))
        check(actual == ROOT + BIND + ui, (label, actual, ui))
        for op in actual:
            if op[0] == "editable":
                self.editable = op[1]
        row = dict(
            case=self.label,
            frame=label,
            turn=count,
            waiting=waiting,
            initial=initial,
            vector=self.order,
            writes=self.writes,
            timeline=self.timeline,
            text=m.text,
            last_editable_request=self.editable,
        )
        self.rows.append(row)
        return self.order


def formula(m, sid, value):
    m.remote_event("FunctionInfo", owner_id=sid, function=value, corrected_function="0")


def actor(m, pid, connection, sid):
    m.remote_event("PlayerInfo", player_id=pid, connection_id=connection)
    m.remote_event("SoldierInfo", player_id=pid, soldier_id=sid)


def change(m, pid, sid):
    m.remote_event("TurnInfo", player_id=pid, soldier_id=sid)


def add_bots(m):
    # Register only after the final TurnInfo. No worker can be started.
    if isinstance(m, Input):

        def entropy(u):
            n = u.reg_read(DX)
            check(u.reg_read(DI) == 318 and n in (0, 32))
            if n:
                m.wr(u.reg_read(SI), bytes(range(n)))
            return n

        for pc, name in m.imports.copy().items():
            if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "syscall"):
                del m.imports[pc]
                m.hook(pc, entropy if name == "syscall" else lambda _: 0)
    for pid in (22, 7):
        m.remote_event("BotAdded", player_id=pid, connection_id=18, level=3)
        yield pid


def simultaneous(m, ours):
    f = Frames(m, "two_locals" if ours else "spectator")
    m.remote_event("TurnModeInfo", turn_mode="SimultaneousTurns")
    actor(m, 11, 27, 111)
    actor(m, 22, 18 if ours else 27, 122)
    change(m, 11, 111)
    change(m, 22, 122)
    for sid, text in TEXT.items():
        formula(m, sid, text)
    a = m.rq(m.refs["turn"] + 48)
    local = {107, 122} if ours else set()
    natural = f.step("unmatched_entropy", 0, TEXT, local, TEXT)
    print(f.label, "unmatched entropy keys", (m.rq(a + 96), m.rq(a + 104)), "order", natural)
    # Keep the unmodified trial out of the paired equality test. The inherited
    # harnesses use different TLS streams. Clear the table via normal events.
    for pid in PIDS:
        change(m, pid, 0)
    f.step("clear_after_unmatched_entropy", 0, (), local, TEXT)
    f.rows.clear()
    orders = set()
    for count, seed in enumerate(SEEDS, 1):
        if count > 1:
            for pid in PIDS:
                change(m, pid, 0)
        check(not m.rq(a + 88) and not m.u32(a + 16), "turn table in use")
        m.wr(a + 96, Q(seed, 78901))
        for pid in PIDS:
            change(m, pid, pid + 100)
        m.remote_event("TurnCountInfo", turn_count=count)
        m.text = "stay"
        orders.add(f.step(f"seed_{seed}", count, TEXT, local, TEXT))
        if ours:
            m.text = "draft"
        f.step(f"repeat_{seed}", count, TEXT, local, TEXT)
    check(orders == set(itertools.permutations(TEXT)), orders)
    if ours:
        for pid in add_bots(m):
            local.remove(100 + pid)
            f.step(f"bot_{pid}", count, TEXT, local, TEXT)
            count += 1
            m.remote_event("TurnCountInfo", turn_count=count)
            f.step(f"after_bot_{pid}", count, TEXT, local, TEXT)
    return f.rows


def sequential(m):
    f = Frames(m, "alternating")
    actor(m, 11, 27, 111)
    actor(m, 22, 18, 122)
    local = {107, 122}
    texts = {107: "x", 122: "π+1"}
    for sid, text in texts.items():
        formula(m, sid, text)
    f.step("local", 0, [107], local, texts)
    m.text = "draft"
    change(m, 22, 122)
    f.step("draft_survives_new_soldier", 0, [122], local, texts)
    m.remote_event("GameStateInfo", game_state="SynchronizingResults")
    m.remote_event("TurnCountInfo", turn_count=9)
    f.step("count_before_wait", 9, [122], local, texts, False)
    m.remote_event("GameStateInfo", game_state=WAIT)
    f.step("next_wait", 9, [122], local, texts)
    change(m, 11, 111)
    f.step("remote_missing", 9, [111], local, texts)
    f.step("remote_missing_again", 9, [111], local, texts)
    for k, val in enumerate(("", TEXT[122], TEXT[122], "")):
        formula(m, 111, val)
        texts[111] = val
        f.step("remote_" + str(k), 9, [111], local, texts)
    change(m, 7, 107)
    f.step("same_turn_return", 9, [107], local, texts)
    check(f.editable is False)
    change(m, 7, 0)
    f.step("clear", 9, [], local, texts)
    change(m, 7, 197)
    formula(m, 197, "x^2")
    texts[197] = "x^2"
    f.step("orphan", 9, [197], local, texts, orphan={197})
    m.remote_event("SoldierInfo", player_id=7, soldier_id=197)
    local.add(197)
    f.step("late_owner", 9, [197], local, texts)
    for n in (0xFFFFFFFF, 0, 9):
        m.remote_event("TurnCountInfo", turn_count=n)
        f.step(f"count_{n}", n, [197], local, texts)
    return f.rows


def replay(m, ours):
    f = Frames(m, "seek_local" if ours else "seek_spectator")
    call = m.invoke_sparse if isinstance(m, Input) else m.invoke
    rows = []
    for n, text in enumerate(("x+π", "", "x-2"), 1):
        rows.extend(
            [
                (2 * n - 1, {"TurnCountInfo": {"turn_count": n}}),
                (
                    2 * n - 1,
                    {
                        "FunctionInfo": {
                            "owner_id": 107,
                            "function": text,
                            "corrected_function": None,
                        }
                    },
                ),
                (2 * n - 1, {"GameStateInfo": {"game_state": WAIT}}),
                (2 * n, {"GameStateInfo": {"game_state": EXEC}}),
            ]
        )
    size = 80 * len(rows)
    vec = m.alloc(24)
    buf = m.alloc(size) if isinstance(m, Input) else m.new(size, 8)
    m.wr(vec, Q(len(rows), buf, len(rows)))
    decode = instruction(m, 0x5041B0, "::GraphwarEvent>::deserialize")
    for index, (tick, event) in enumerate(rows):
        data = json.dumps(event, ensure_ascii=False).encode()
        raw, dst = m.alloc(len(data)), buf + 80 * index
        m.wr(raw, data)
        call(decode, dst, raw, len(data))
        check(0 <= m.rq(dst) - (1 << 63) < 74)
        m.wr(dst + 72, struct.pack("<I", tick))
    # Reuse the same editor and client throughout. The original world has an
    # empty replay slot. The player world has a zeroed synthetic backend.
    player, client = m.backend, m.client
    check(client == player + 0x1E0 and not m.rq(player + 32))
    call(instruction(m, 0x3D6D70, "::GraphwarReplayPlayer>::new"), player, vec)
    check(m.rq(player + 56) == 3 and m.rd(m.rq(player + 48), 12) == struct.pack("<3I", 2, 4, 6))
    gsm = m.refs["state"] + 24
    who = {107} if ours else set()
    for i, (direction, n) in enumerate(zip("+++---+", [1, 2, 3, 2, 1, 1, 2], strict=True)):
        next_ = direction == "+"
        pc = instruction(
            m,
            0x3D68B0 if next_ else 0x3D6BB0,
            "::GraphwarReplayPlayer>::go_to_" + ("next" if next_ else "previous") + "_checkpoint",
        )
        call(pc, player, client)
        check(
            (m.u32(player + 88), m.rq(player + 8), m.u32(gsm + 280), m.rd(gsm + 288, 1))
            == (2 * n, 4 * n - 2, n, b"\2"),
            (i, "before checkpoint"),
        )
        texts = {107: ("x+π", "", "x-2")[n - 1]}
        f.step(f"{i}_{direction}_before", n, [107], who, texts)
        call(instruction(m, 0x3D7380, "::GraphwarReplayPlayer>::process"), player, client)
        call(instruction(m, 0x3D3630, "::GraphwarEventHandler>::process_events"), client + 8)
        check((m.rq(player + 8), m.rd(gsm + 288, 1)) == (4 * n - 1, b"\5"), (i, "at checkpoint"))
        if ours:
            m.text = "draft"
        f.step(f"{i}_{direction}_at", n, [107], who, texts, False)
    return f.rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    check(__debug__, "assertions required")
    check(hashlib.sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest() == SHA256)
    tables = registrations()
    total = []
    for fn, local in (
        (sequential, True),
        (simultaneous, True),
        (simultaneous, False),
        (replay, True),
        (replay, False),
    ):

        def run(path):
            m = world(tables, path, local)
            return fn(m) if fn is sequential else fn(m, local)

        original = run(None)
        gc.collect()
        player = run(args.player)
        gc.collect()
        for left, right in zip(original, player, strict=True):
            check(left == right, (left, right))
            if args.trace:
                print("MATCH", json.dumps(left, ensure_ascii=False))
        print(original[0]["case"], len(original), "paired frames OK")
        total.extend(original)
    print(
        "PASS",
        len(total),
        "paired frames,",
        sum(len(r["timeline"]) for r in total),
        "observations per side, plus two unpaired entropy trials and their reset frames per side",
    )


if __name__ == "__main__":
    main()
