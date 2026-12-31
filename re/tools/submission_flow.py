"""Follow request_fire_function into real shot calculation in the Android library.

Set or clear the server flag for the same synthetic two-player room. The roster,
positions, clock and entropy are synthetic. No transport or engine is present.
"""

from argparse import ArgumentParser
from dataclasses import dataclass, replace
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from struct import unpack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ, arm64_const as a
from itch_reference import require
from opening_history import AND
from opening_player import Opening, G, Roster, methods, MUT, MAGIC, PUSH

REQ = G + "request_fire_function"
FIRE = G + "fire_functions"
UPDATE = G + "request_update_function"
TABLE = Path(__file__).resolve().parents[1] / "fixtures/submission_flow.tsv"


@dataclass(frozen=True)
class Room:
    simultaneous: bool = True
    ode: bool = False
    positions: bool = True
    server: bool = True
    flush: bool = False
    first: int = 47
    text: str = "0"

    def messages(self):
        yield from Roster((1, 2), (47, 48), (), self.simultaneous).messages()
        if self.ode:
            yield 46, "FunctionModeInfo", dict(function_mode="DiffEqFunction")
        for i in range(2):
            yield 24, "TeamInfo", dict(entity_id=57 + i, team="Team" + str(1 + i))
            if self.positions:
                yield (
                    26,
                    "PosInfo",
                    dict(
                        entity_id=57 + i,
                        pos_x=float(4 * i - 2),
                        pos_y=float(i),
                        radius=0.5,
                    ),
                )


CASES = {
    "both": Room(),
    "reverse": Room(first=48),
    "ode": Room(ode=True),
    "flush": Room(flush=True),
    "missing": Room(positions=False),
    "single": Room(simultaneous=False),
    "client": Room(server=False),
    "slope": Room(text="x"),
}


@dataclass(frozen=True)
class Step:
    call: str
    arg: int
    phase: int
    pending: tuple
    packets: tuple
    events: tuple


class Submit(Opening):
    def __init__(self, path, syms, spec):
        super().__init__(path, syms, spec)
        self.spec = spec
        self.check_pc = path is None
        [self.units] = [ptr for ptr, r in self.roles.items() if r == "SoldierManager"]
        m = self.m
        p = syms[FIRE].start
        m.uc.hook_add(UC_HOOK_CODE, self.solve, begin=p, end=p)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.release, begin=m.queue + 16, end=m.queue + 23
        )
        m.uc.ctl_flush_tb()

    def enter(self, u, p, n, key):
        super().enter(u, p, n, key)
        if key == PUSH and self.trace[-1] == ("enqueue", 33):
            m = self.m
            require(m.rq(m.queue + 16) == MUT, "queue not exclusive")
            y = u.reg_read(a.UC_ARM64_REG_X1)
            self.trace.append(
                (
                    "notify",
                    m.rq(y + 8) & 0xFFFFFFFF,
                    m.rq(self.units - 8),
                    m.rq(self.game + 88),
                )
            )

    def release(self, u, t, p, n, v, _):
        if not v:
            require(n == 8 and p == self.m.queue + 16, "queue release")
            self.trace.append(("released", self.m.rq(self.units - 8)))

    def solve(self, u, p, n, _):
        require(u.reg_read(a.UC_ARM64_REG_X0) == self.game, "solve receiver")
        self.trace.append(
            (
                "solve",
                self.m.rq(self.units - 24),
                self.m.rq(self.units - 8),
                self.m.rq(self.game + 88),
            )
        )

    def remaining(self, u, t, p, n, v, first):
        m = self.m
        require(
            n == 4
            and p == first
            and m.rq(self.game + 88) == 1
            and m.rq(m.queue + 16) == MUT,
            "remaining ID scope",
        )
        if self.check_pc:
            require(
                u.reg_read(a.UC_ARM64_REG_PC) == 0x4A71E8, "Android remaining ID PC"
            )
        self.trace.append(("remaining", int.from_bytes(m.rd(p, n), "little")))

    def run_steps(self):
        m, g = self.m, self.game
        s = self.spec
        start = self.run()
        result = [
            Step(
                "start",
                0,
                m.rd(g + 288, 1)[0],
                start.pending,
                start.packets,
                start.trace,
            )
        ]
        prior = start.packets
        m.wr(g + 284, bytes([s.server]))
        todo = [(UPDATE, 47), (UPDATE, 48), (REQ, s.first), (REQ, s.first)]
        todo.append((FIRE, 0) if s.flush else (REQ, 95 - s.first))
        text = s.text.encode()
        ptr = m.alloc(len(text))
        m.wr(ptr, text)
        for key, pid in todo:
            self.trace.clear()
            args = (
                (g, pid, ptr, len(text))
                if key == UPDATE
                else (g,)
                if key == FIRE
                else (g, pid)
            )
            if key == FIRE:
                require(m.rq(g + 88) == 1, "expected one remaining ID")
                base = m.rq(g + 80)
                m.uc.hook_add(
                    UC_HOOK_MEM_READ, self.remaining, base, begin=base, end=base + 3
                )
                m.uc.ctl_flush_tb()
            m.call(self.syms[key].start, args, max_steps=12000000)
            require(
                m.uc.reg_read(a.UC_ARM64_REG_PC) == MAGIC
                and m.rq(g - 8) == MUT
                and m.rq(g - 24) == 2
                and m.rq(self.units - 24) == 1
                and m.rq(self.units - 8) == 0
                and m.rq(m.queue + 16) == 0,
                "caller state",
            )
            phase = m.rd(g + 288, 1)[0]
            capacity, data, n = unpack("<3Q", m.rd(g + 72, 24))
            require(n <= capacity and n <= 2, "pending length")
            ids = unpack("<" + "I" * n, m.rd(data, n * 4)) if n else ()
            events = tuple(self.trace)
            now = tuple(m.packets(self.syms["Event::serialize"].start))
            require(now[: len(prior)] == prior, "replaced notification")
            result.append(Step(key, pid, phase, ids, now[len(prior) :], events))
            prior = now
        return tuple(result)


def expectation(spec):
    n = 2 if spec.simultaneous else 1
    current = (58, 57) if n == 2 else (57,)
    first = spec.first + 10
    other = 115 - first
    plans = [(2, current, (), ())]
    plans.append((2, current, ("FunctionInfo",), ()))
    plans.append((2, current, ("FunctionInfo",) if n == 2 else (), ()))
    last_phase = 4 if spec.positions else 5
    final = current if spec.positions else ()
    if spec.positions:
        solved = (
            ("GameStateInfo",)
            + ("FunctionInfo",) * n
            + ("FunctionPoints",) * n
            + ("GameStateInfo",)
        )
    else:
        solved = ("GameStateInfo", "GameStateInfo")
    announce = ("FunctionFire",)
    if n == 1:
        plans.extend(
            (
                (
                    last_phase,
                    final,
                    announce + solved,
                    (("notify", first, 1, 1), ("solve", 2, 0, 0)),
                ),
                (last_phase, final, (), ()),
                (last_phase, final, (), ()),
            )
        )
    else:
        plans.extend(
            ((2, (other,), announce, (("notify", first, 1, 2),)), (2, (other,), (), ()))
        )
        if not spec.server:
            plans.append((2, (), announce, (("notify", other, 1, 1),)))
        else:
            order = (
                (("solve", 1, 0, 1), ("notify", other, 0, 1))
                if spec.flush
                else (("notify", other, 1, 1), ("solve", 2, 0, 0))
            )
            notices = (
                solved[:1] + announce + solved[1:] if spec.flush else announce + solved
            )
            plans.append((last_phase, final, notices, order))
    return plans


def verify_flow(spec, steps, *, early=False):
    for i, (step, (phase, roster, kinds, events)) in enumerate(
        zip(steps, expectation(spec), strict=True)
    ):
        require(
            (step.phase, step.pending) == (phase, roster),
            ("pending after", i, step.phase, step.pending),
        )
        if not i:
            continue
        decoded = tuple(map(loads, step.packets))
        require(tuple(next(iter(d)) for d in decoded) == kinds, ("notices", i, decoded))
        expected_reads = (
            (("remaining", 115 - spec.first - 10),) if step.call == FIRE else ()
        )
        require(
            tuple(e for e in step.events if e[0] == "remaining") == expected_reads,
            "read pending ID",
        )
        relevant = []
        for j, v in enumerate(step.events):
            if v[0] == "notify":
                expected_loan = int(not early and step.call == REQ)
                if step.call == FIRE:
                    require(
                        j >= 2 and step.events[j - 2] == ("remaining", v[1]),
                        "remaining notice",
                    )
                require(
                    0 < j < len(step.events) - 1
                    and step.events[j - 1] == ("enqueue", 33)
                    and step.events[j + 1] == ("released", expected_loan)
                    and v[2] == expected_loan,
                    "notification scope",
                )
                relevant.append((*v[:2], int(step.call == REQ), v[3]))
            elif v[0] == "solve":
                relevant.append(v)
        require(tuple(relevant) == events, ("handoff", i, relevant, events))
        require(
            [d["FunctionFire"]["soldier_id"] for d in decoded if "FunctionFire" in d]
            == [v[1] for v in relevant if v[0] == "notify"],
            "released different ID",
        )
        if "GameStateInfo" in kinds:
            names = [
                d["GameStateInfo"]["game_state"]
                for d in decoded
                if "GameStateInfo" in d
            ]
            require(
                names
                == [
                    "CalculatingResults",
                    "SynchronizingResults" if phase == 4 else "ExecutingResults",
                ],
                "solver states",
            )
    return sum(len(s.packets) for s in steps)


def run(path=None, *, early=False):
    syms = methods(path or AND)[0]
    rows = {}
    for name, case in CASES.items():
        trial = Submit(path, syms, case)
        steps = trial.run_steps()
        verify_flow(case, steps, early=early)
        rows[name] = steps
    return rows


def lines(rows):
    header = "case step method player phase pending notices packets_sha256 changes changes_sha256".split()
    out = ["\t".join(header)]
    for name, steps in rows.items():
        for i, s in enumerate(steps):
            digest = sha256(b"\n".join(s.packets)).hexdigest()
            history = sha256(
                dumps(s.events, separators=(",", ":")).encode("ascii")
            ).hexdigest()
            pending = ",".join(map(str, s.pending)) or "-"
            out.append(
                "\t".join(
                    map(
                        str,
                        (
                            name,
                            i,
                            s.call,
                            s.arg,
                            s.phase,
                            pending,
                            len(s.packets),
                            digest,
                            len(s.events),
                            history,
                        ),
                    )
                )
            )
    return "\n".join(out) + "\n"


def original():
    result = run()
    require(
        TABLE.read_text(encoding="ascii") == lines(result),
        "Android submission flows changed",
    )
    return result


def release_early(step):
    if step.call != REQ or ("enqueue", 33) not in step.events:
        return step
    i = step.events.index(("enqueue", 33))
    event = step.events[i + 1]
    loan = ("SoldierManager", "loan", 0)
    require(
        event[0] == "notify"
        and event[2] == 1
        and step.events[i + 2 : i + 4] == (("released", 1), loan),
        "loan pattern",
    )
    replacement = (
        loan,
        ("enqueue", 33),
        ("notify", event[1], 0, event[3]),
        ("released", 0),
    )
    return replace(step, events=step.events[:i] + replacement + step.events[i + 4 :])


def compare_flow(reference, actual, early=False):
    require(reference.keys() == actual.keys(), "room keys")
    changed = 0
    for name, expected in reference.items():
        for i, (step, other) in enumerate(zip(expected, actual[name], strict=True)):
            projected = release_early(step) if early else step
            require(projected == other, (name, i, "different request outcome or scope"))
            changed += step != other
    return changed


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    rooms = original()
    steps = [item for seq in rooms.values() for item in seq]
    require(
        len(steps) == 48 and sum(len(s.packets) for s in steps) == 161,
        "Android sample size",
    )
    print(
        f"{len(rooms)} Android rooms, {len(steps)} steps, 161 serialized events, {sum(len(s.events) for s in steps)} observations"
    )


if __name__ == "__main__":
    main()
