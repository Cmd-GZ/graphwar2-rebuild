"""Offline endgame delivery and read-point comparison. No Godot or socket."""

import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct

from endgame_event_prefix import source as checked_source
from eval_oracle import linux_math_symbol
from input_draft_lifetime import prepare, queued
from input_signal_lifetime import FORCE, Input, Player, observed, registrations
from input_turn_transitions import Frames, selection, trace
from linux_oracle import REF_DIR, SHA256, _require as check

SID = 230
WAIT, EXEC, CALC, SYNC, END = 2, 5, 3, 4, 6
RAW = ["x+2sin(20x)", "x+2sin(0x)", "x+2sin(10x)"]


class Reference(Input):
    # Supply the fixture's own connection, player, soldier, turn and first wait.
    def __init__(self, tables, initial):
        self.initial = initial
        super().__init__(tables)

    def prepare(self, mode, players, turns):
        self.run("open")
        for raw in self.initial:
            ((key, fields),) = json.loads(raw).items()
            Input.remote_event(self, key, **fields)

    def remote_event(self, key, **kw):
        check(key in ("SoldierInfo", "GameStateInfo"), key)


class Candidate(Player):
    def start(self, initial):
        for raw in initial:
            ((key, fields),) = json.loads(raw).items()
            self.remote_event(key, **fields)
        self.rounding["sin"] = linux_math_symbol(self.libm, "sin")
        trace(
            self,
            self.pick("::GraphwarShotCalculator>::calculate_function_offset_str"),
            lambda u: self.log("calculate"),
        )


class Trial:
    def __init__(self, tables, path, initial):
        self.path = path
        if path is None:
            m = Reference(tables, initial)
            m.missing = ["FxTextureButton"]
            m.bind_function_math()
            self.call = m.invoke_sparse
            self.decode, self.dispatch, self.pump, self.getter = (
                0x5041B0,
                0x3E2830,
                0x3D3630,
                0x4565F0,
            )
            self.call(self.pump, m.client + 8)
        else:
            m = prepare(tables, path, initial, player_cls=Candidate)
            self.call = m.invoke
            self.decode, self.dispatch, self.pump = m.decode, m.remote, m.pump
            self.getter = m.pick("::GraphwarFunctionManager>::get_function_text")
        self.m = m
        m.text = ""
        self.f = Frames(m, "endgame")
        self.log = []
        self.label = None
        check(self.pending() == (0, 0))

    def pending(self):
        return self.m.rq(self.m.queue + 48), self.m.rq(self.m.queue + 72)

    def inject(self, raw):
        m = self.m
        data, event = m.alloc(len(raw)), m.alloc(72)
        m.wr(data, raw)
        self.call(self.decode, event, data, len(raw))
        check(0 <= m.rq(event) - (1 << 63) < 74)
        self.call(self.dispatch, event, m.client, m.client + 64)

    def drain(self):
        self.call(self.pump, self.m.client + 8)
        check(self.pending() == (0, 0))

    def read(self):
        m = self.m
        # Independent query outside Frames.step. It never counts as an input lookup.
        before = self.pending(), selection(m), m.text
        dst = m.alloc(24)
        self.call(self.getter, dst, m.refs["fn"] + 24, SID)
        cap, ptr, length = struct.unpack("<QQQ", m.rd(dst, 24))
        check(length <= cap < 1000)
        value = m.rd(ptr, length).decode()
        if cap:
            if self.path:
                m.discard(ptr, cap, 1)
            else:
                self.call(0x528070, ptr, cap, 1)
        check(before == (self.pending(), selection(m), m.text))
        gsm = m.refs["state"] + 24
        return m.u32(gsm + 280), m.rd(gsm + 288, 1)[0], value

    def ui(self, n, local=True):
        m = self.m
        check(self.pending() == (0, 0))
        count, status, raw = self.read()
        self.f.step(str(n), count, [SID], {SID} if local else set(), {SID: raw}, status == WAIT)
        row = self.f.rows[-1]
        ops = [op for op, _ in row["timeline"]]
        check(self.pending() == (0, 0))
        requests = []
        refresh = []
        if ("defer", "force_update_cb") in ops:
            refresh = observed(m, FORCE)[:]
            (self.label,) = [v[1] for v in refresh if v[0] == "label"]
            requests = queued(m)
            self.drain()
        check(self.read() == (count, status, raw))
        self.log.append(
            dict(
                n=n,
                turn=count,
                state=status,
                manager=raw,
                last=selection(m)[1],
                text=m.text,
                label=self.label,
                query=ops.count(("query", SID)),
                requests=requests,
                timeline=row["timeline"],
                refresh=refresh,
            )
        )

    def run(self, phases, cut, *, local, batch):
        _, shot, tail = phases
        self.ui("ready", local)
        for raw in shot:
            self.inject(raw)
        self.drain()
        self.ui("play", local)
        trace = []
        for i, raw in enumerate(tail, 1):
            self.inject(raw)
            pre = self.read()
            pending = self.pending()
            check(pending == ((i if batch and i <= cut else 1), 0), (i, pending))
            post = None
            if not batch or i >= cut:
                self.drain()
                post = self.read()
                check(pre == post, (i, pre, post))
            trace.append((i, pre, pending, post))
            if (i == 3 and not batch) or i >= cut:
                self.ui(i, local)
        return trace, self.log


def verify(cut, local, batch, trace, log):
    labels = dict(zip(["", *RAW], [" - 9.890 ", " - 3.694 ", " - 4.734 ", " - 2.808 "]))
    states = [EXEC] * 3 + [WAIT] * 6 + [CALC] * 3 + [SYNC] * 4 + [EXEC] * 3 + [END]
    texts = [RAW[0]] * 5 + [RAW[1]] + [RAW[2]] * 14
    check([t[0] for t in trace] == list(range(1, 21)), "dispatch order")
    schedule = ["ready", "play"] + ([] if batch else [3]) + list(range(cut, 21))
    check([r["n"] for r in log] == schedule, "input schedule")
    for i, before, _, _ in trace:
        check(before == (1 + int(i >= 19), states[i - 1], texts[i - 1]), (i, before))
    # Require exact observed refresh, label, remembered turn, and queued JSON
    # independently of Frames' own spellings and of cross-guest comparison.
    chosen = {4: RAW[0], 6: RAW[1], 7: RAW[2], 9: RAW[2], 10: ""}[cut]
    for r in log:
        i = r["n"]
        if type(i) is int:
            check((r["turn"], r["state"], r["manager"]) == trace[i - 1][1], ("manager", i))
        old = i in ("ready", "play", 3)
        text = ("" if old else chosen) if local else r["manager"]
        query = (i == "ready" or (i == cut and cut < 10)) if local else True
        last = (0 if old or cut >= 10 else 1) if local else None
        check(
            (r["query"], r["last"], r["text"], r["label"]) == (int(query), last, text, labels[text]),
            r,
        )
        ops = [op for op, _ in r["timeline"]]
        check(ops.count(("defer", "force_update_cb")) == int(query), ("deferred update", i))
        check(r["refresh"].count(("calculate",)) == int(query), r)
        expected = {"FunctionUpdateRequest": {"player_id": 229, "function": text}}
        wire = json.dumps(expected, separators=(",", ":"))
        check(r["requests"] == ([[34, wire]] if local and query else []), r)
    check(log[-1]["n"] == 20)
    return [(i, before) for i, before, _, _ in trace]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    check(sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest() == SHA256)
    print("original", SHA256, "player", sha256(args.player.read_bytes()).hexdigest())
    _, fixture = checked_source()
    phases = [events for _, events in fixture]
    tables = registrations()
    baseline = None
    six = None
    total = dispatches = 0
    for cut, local, batch in [(n, True, False) for n in (6, 7, 4, 9, 10)] + [
        (6, True, True),
        (6, False, False),
    ]:
        rows = []
        for path in (None, args.player):
            # Spectator control omits only the synthetic NewConnection.
            initial = phases[0] if local else phases[0][1:]
            t = Trial(tables, path, initial)
            trace, log = t.run(phases, cut, local=local, batch=batch)
            reads = verify(cut, local, batch, trace, log)
            if baseline is None:
                baseline = reads
            check(reads == baseline, "same manager and state at equal prefixes")
            rows.append((trace, log))
            del t
            gc.collect()
        check(rows[0] == rows[1], ("trace mismatch", cut, local, batch))
        if local and cut == 6:
            if batch:
                check(log[2:] == six, "grouped UI suffix")
            else:
                six = log[3:]
        if args.trace:
            print(
                "TRACE",
                json.dumps(
                    dict(cut=cut, local=local, batch=batch, trace=trace, ui=log),
                    separators=(",", ":"),
                ),
            )
        print(
            "MATCH",
            cut,
            "local",
            local,
            "group",
            batch,
            "frames",
            len(log),
            "queries",
            [r["n"] for r in log if r["query"]],
            "final",
            repr(log[-1]["text"]),
            repr(log[-1]["label"]),
        )
        total += len(log)
        dispatches += len(trace)
    check((total, dispatches) == (119, 140), "incomplete input comparison")
    print("PASS", total, "paired input processes,", dispatches, "paired third-phase dispatches")


if __name__ == "__main__":
    main()
