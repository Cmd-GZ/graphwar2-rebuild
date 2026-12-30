"""Compare direct Android target and function requests with an actual client registry.

The registry and serializers run in the library. The server flag, initial clock,
entropy, callers, and rosters are synthetic. There is no transport or Godot.
"""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from struct import pack
from opening_action_layout import symbols, products, check_sites, reference_body

from crossarch_emu import MAGIC
from itch_reference import require
from opening_history import AND
from opening_player import (
    CLEAR,
    LIFE,
    G,
    REFRESH,
    Opening,
    Roster,
    original as openings,
    compare as compare_opening,
    CASES as ROSTERS,
    TABLE as OPENING_TABLE,
    lines as opening_lines,
)
from pending_boundaries import methods
from pending_visibility import MUT
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, arm64_const as a

UPDATE = G + "request_update_function"
ADD = G + "add_target"
U32 = (1 << 32) - 1
SOLDIERS = ((21, 7), (22, 8), (24, 7))
PHASES = (
    "Connecting",
    "Setup",
    "WaitingForFunctions",
    "CalculatingResults",
    "SynchronizingResults",
    "ExecutingResults",
    "EndingGame",
    "Disconnected",
)


@dataclass(frozen=True)
class Case:
    ids: tuple = (21, 22, 23, 24)
    owners: tuple = SOLDIERS
    phase: int = 2
    player: int = 7
    text: str = "π+x"
    shared: int = 0
    dead: bool = False
    opening: bool = False
    simultaneous: bool = True
    teams: tuple = ()
    counter: int | None = None

    def messages(self):
        if self.opening:
            yield from Roster((1,), (), simultaneous=self.simultaneous).messages()
        else:
            yield 30, "GameStateInfo", dict(game_state="Setup")
            yield 47, "TurnModeInfo", dict(turn_mode="SimultaneousTurns")
        for sid, pid in self.owners:
            yield 15, "SoldierInfo", dict(soldier_id=sid, player_id=pid)
            if self.dead:
                yield 27, "LifeInfo", dict(entity_id=sid, alive=False)
        if not self.opening:
            for pid, sid in enumerate(self.ids, 31):
                yield 43, "TurnInfo", dict(player_id=pid, soldier_id=sid)
            if self.phase != 1:
                yield 30, "GameStateInfo", dict(game_state=PHASES[self.phase])


CASES = {
    **{name: Case(phase=idx) for idx, name in enumerate(PHASES)},
    "empty": Case(ids=()),
    "unowned": Case(owners=()),
    "other": Case(player=9),
    "second": Case(player=8),
    "repeat": Case(ids=(21, 23, 22, 21, 24, 24)),
    "shared": Case(shared=2),
    "dead": Case(dead=True),
    "empty-text": Case(ids=(21,), text=""),
    "max": Case(ids=(U32, 0, 23), owners=((U32, U32), (0, 7)), player=U32),
    "received-zero": Case(ids=(0,), owners=((0, 47),), player=47),
    "open-zero-seq": Case(
        ids=(0,), owners=((0, 47),), player=47, opening=True, simultaneous=False
    ),
    "open-zero-sim": Case(ids=(0,), owners=((0, 47),), player=47, opening=True),
    "targets": Case(ids=(), owners=(), phase=1, teams=(1, 2)),
    "wrap": Case(ids=(), owners=(), teams=(2, 1), counter=U32),
}


@dataclass(frozen=True)
class Outcome:
    trace: tuple
    events: tuple


class Action(Opening):
    def run_case(self, case, counter):
        m = self.m
        g = self.game
        roles = {v: k for k, v in self.roles.items()}
        fn_lock = m.rq(roles["FunctionManager"] + 24) + 16
        if case.opening:
            before = super().run()
            require(before.pending == (0,), "zero in the initial turn")
            require(
                sum(
                    loads(e) == {"TurnInfo": {"player_id": 47, "soldier_id": 0}}
                    for e in before.packets
                )
                == 1,
                "zero announcement",
            )
            prefix = before.packets
            require(
                loads(prefix[0]) == {"NewConnection": {"connection_id": 70}}
                and loads(prefix[1])
                == {"ConnectionRemoved": {"connection_id": 70, "reason": None}},
                "opening connection",
            )
        else:
            prefix = ()
        require(m.rd(g + 288, 1) == bytes([case.phase]), ("phase", case.phase))
        if case.counter is not None:
            m.wr(counter, pack("<I", case.counter))
        else:
            require(
                m.rd(counter, 4) == pack("<I", 71 if case.opening else 70),
                "unexpected initial id",
            )
        for role in ("TurnManager", "SoldierManager"):
            require(m.rq(roles[role] - 8) == 0, role)
            if case.shared:
                m.wq(roles[role] - 8, case.shared)
        self.trace.clear()
        require(
            m.rq(m.queue + 16) == 0 and m.rd(fn_lock, 4) == bytes(4), "initial locks"
        )
        for ptr, key, width in (
            (counter, "id", 4),
            (fn_lock, "table", 4),
            (m.queue + 16, "queue", 8),
        ):
            m.uc.hook_add(
                UC_HOOK_MEM_WRITE,
                self.word,
                (ptr, key, width),
                begin=ptr,
                end=ptr + width - 1,
            )
        m.uc.ctl_flush_tb()
        if case.teams:
            calls = [(ADD, (g, t - 1)) for t in case.teams]
        else:
            text = case.text.encode()
            ptr = m.alloc(max(len(text), 1))
            if text:
                m.wr(ptr, text)
            calls = [(UPDATE, (g, case.player, ptr, len(text)))]
        for key, params in calls:
            m.call(self.syms[key].start, params, max_steps=2000000)
            require(
                m.uc.reg_read(a.UC_ARM64_REG_PC) == MAGIC
                and m.rq(g - 8) == MUT
                and m.rq(g - 24) == 2
                and m.rd(g + 288, 1) == bytes([case.phase]),
                "return",
            )
        trace = tuple(self.trace)
        require(m.rq(m.queue + 16) == 0 and m.rd(fn_lock, 4) == bytes(4), "final locks")
        for role in ("TurnManager", "SoldierManager"):
            require(m.rq(roles[role] - 8) == case.shared, (role, "retained loan"))
        events = (
            tuple(m.packets(self.syms["Event::serialize"].start))
            if m.rq(m.queue + 48)
            else ()
        )
        require(events[: len(prefix)] == prefix, "old messages changed")
        return Outcome(trace, events[len(prefix) :])

    def word(self, u, ty, p, n, value, slot):
        ptr, key, width = slot
        require(p == ptr and n == width, (key, "word size"))
        self.trace.append((key, value & (MUT if width == 8 else U32)))


def run(path=None):
    syms = methods(path or AND)[0]
    c, _ = symbols(path or AND)
    results = {}
    for k, case in CASES.items():
        r = Action(path, syms, case).run_case(case, c)
        results[k] = r
    return results


class Revival(Opening):
    """Observe the actual 32-bit loads in the loop, independent of message order."""

    def run(self):
        self.reads = []
        (life,) = (p for p, k in self.roles.items() if k == "LifeManager")
        scope = self.syms[G + "set_all_alive"]

        def read_word(u, op, ptr, width, value, data):
            if width != 4:
                return
            pc = u.reg_read(a.UC_ARM64_REG_PC)
            if pc in scope:
                ident = int.from_bytes(self.m.rd(ptr, 4), "little")
                self.reads.append((pc, ident, self.m.rq(life - 8)))

        self.m.uc.hook_add(UC_HOOK_MEM_READ, read_word)
        self.m.uc.ctl_flush_tb()
        return super().run()


def check_loads(reads, trace, held):
    revived = [s[1] for s in trace if s[0] == LIFE]
    require([n for _, n, _ in reads] == revived, "revival load order")
    require(
        all(v == (MUT if held else 0) for _, _, v in reads), "revival loan at id load"
    )


def check_openings(path, expected, held):
    syms = methods(path or AND)[0]
    count = 0
    addresses = set()
    for key, roster in ROSTERS.items():
        room = Revival(path, syms, roster)
        actual = room.run()
        check_loads(room.reads, actual.trace, held)
        count += len(room.reads)
        addresses.update(pc for pc, _, _ in room.reads)
        if path is None:
            require(actual == expected[key], ("added read watch", key))
        else:
            # Each player keeps the same pair of public roster helpers as the §916 candidate.
            compare_opening("candidate", expected[key], actual)
    require(count == 21 and len(addresses) == 2, "two loops")
    if path is None:
        require(addresses == {0x4A6EA0, 0x4A6F6C}, "original ID loads")
    print(
        "Revival ID loads",
        count,
        sorted(map(hex, addresses)),
        "held" if held else "before loan",
        flush=True,
    )


def deliveries(trace, tag):
    trace.extend((("queue", MUT), ("enqueue", tag), ("queue", 0)))


def check_target(spec, result):
    roles = ("TargetManager", "GraphicsManager", "EntityEffectManager", "TeamManager")
    trace = []
    events = []
    sid = 70 if spec.counter is None else spec.counter
    for team in spec.teams:
        trace.extend((name, "rc", 2) for name in roles[:3])
        events.extend(
            (
                {"TargetInfo": {"target_id": sid}},
                {"TeamInfo": {"entity_id": sid, "team": f"Team{team}"}},
                {"SkinGraphicsInfo": {"entity_id": sid, "graphics_str": "target"}},
                {"EntityEffectInfo": {"entity_id": sid, "effect_type": "SparkEffect"}},
            )
        )
        for role, tag in zip(
            (roles[0], roles[3], roles[1], roles[2]), (23, 24, 51, 56), strict=True
        ):
            if tag == 24:
                trace.append((role, "rc", 2))
            trace.append((role, "loan", MUT))
            if tag == 23:
                sid = (sid + 1) & U32
                trace.append(("id", sid))
            deliveries(trace, tag)
            trace.append((role, "loan", 0))
        trace.extend((name, "rc", 1) for name in reversed(roles))
    require(list(map(loads, result.events)) == events, "target events")
    require(result.trace == tuple(trace), "target lifetime")


def check_request(spec, result, *, early=False):
    if spec.phase != 2:
        require(result == Outcome((), ()), "phase guard")
        return
    shared = spec.shared
    opening = spec.opening
    roster = [s for s in spec.ids if opening or s != 0]
    owners = dict(spec.owners)
    wanted = sorted(s for s in roster if owners.get(s) == spec.player)
    require(
        sorted(loads(e)["FunctionInfo"]["owner_id"] for e in result.events) == wanted,
        "recipients",
    )
    expected = [s[1] for s in result.trace if s[0] == CLEAR]
    require(sorted(expected) == wanted, "setter arguments")
    require(
        [loads(e) for e in result.events]
        == [
            {
                "FunctionInfo": {
                    "owner_id": s,
                    "function": spec.text,
                    "corrected_function": None,
                }
            }
            for s in expected
        ],
        "serialized functions",
    )
    t, s, f, k = "TurnManager", "SoldierManager", "FunctionManager", "TickHandler"
    begin = ((t, "rc", 2), (s, "rc", 2), (t, "loan", shared + 1), (REFRESH,))
    end = ((t, "loan", shared), (s, "rc", 1), (t, "rc", 1))
    require(result.trace[:4] == begin and result.trace[-3:] == end, "turn scope")
    # The active list is a HashMap projection. Check all matched and skipped
    # slots without deriving a fixed order from insertion order.
    entries = result.trace[4:-3]
    offset = 0
    calls = iter(expected)
    for _ in roster:
        expected_slot = [(s, "loan", shared + 1)]
        release = (s, "loan", shared)
        if early:
            expected_slot.append(release)
        if entries[offset + len(expected_slot) : offset + len(expected_slot) + 1] == (
            (f, "rc", 2),
        ):
            sid = next(calls, None)
            require(sid is not None, "unexpected function borrow")
            expected_slot.extend(
                (
                    (f, "rc", 2),
                    (f, "loan", MUT),
                    (CLEAR, sid),
                    (k, "rc", 2),
                    ("table", 1),
                )
            )
            deliveries(expected_slot, 35)
            expected_slot.extend(
                (("table", 0), (k, "rc", 1), (f, "loan", 0), (f, "rc", 1))
            )
        if not early:
            expected_slot.append(release)
        stop = offset + len(expected_slot)
        require(entries[offset:stop] == tuple(expected_slot), ("soldier scope", offset))
        offset = stop
    require(offset == len(entries) and next(calls, None) is None, "extra changes")


def validate(key, outcome, *, early=False):
    spec = CASES[key]
    if spec.teams:
        check_target(spec, outcome)
    else:
        check_request(spec, outcome, early=early)


def summary(results):
    require(list(results) == list(CASES), "case set")
    rows = [
        "case\towners_or_targets\tpackets\tpacket_sha256\tchanges_and_calls\ttrace_sha256"
    ]
    for key, r in results.items():
        validate(key, r)
        ids = [e[1] for e in r.trace if e[0] == CLEAR]
        if CASES[key].teams:
            ids = [loads(e)["TargetInfo"]["target_id"] for e in r.events[::4]]
        rows.append(
            "\t".join(
                (
                    key,
                    ",".join(map(str, ids)) or "-",
                    str(len(r.events)),
                    sha256(b"\n".join(r.events)).hexdigest(),
                    str(len(r.trace)),
                    sha256(dumps(r.trace, separators=(",", ":")).encode()).hexdigest(),
                )
            )
        )
    return "\n".join(rows) + "\n"


def compare_cases(reference, actual, early):
    require(list(reference) == list(actual) == list(CASES), "case set")
    for key, control in reference.items():
        result = actual[key]
        validate(key, result, early=early)
        require(control.events == result.events, ("packet contents", key))
        if early and any(e[0] == CLEAR for e in control.trace):
            require(control.trace != result.trace, ("short loan not detected", key))
        else:
            require(control.trace == result.trace, ("trace", key))


TABLE = Path(__file__).resolve().parents[1] / "fixtures/opening_actions.tsv"


def main():
    p = ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Execute the Android 2.0.60 actions and compare the recorded traces.",
    )
    mode.add_argument(
        "--players",
        nargs=2,
        metavar=("PROFILE", "DIRECTORY"),
        help="Check the output of opening_actions_build.sh.",
    )
    args = p.parse_args()
    if args.players:
        profile, directory = args.players
        files = products(Path(directory), profile)
        original_code = reference_body() if profile == "arm96" else None
        for kind, path in files.items():
            check_sites(path, profile, kind, original_code)
        if not profile.startswith("arm"):
            print(
                "Desktop players checked for source locations and the isolated revival loop only."
            )
            return
    else:
        reference_body()
    expected = run()
    require(
        summary(expected) == TABLE.read_text(encoding="ascii"),
        "opening_actions.tsv differs",
    )
    print(
        "Android 2.0.60",
        len(expected),
        "cases",
        sum(len(v.events) for v in expected.values()),
        "notifications",
        flush=True,
    )
    opened = openings()
    require(
        opening_lines(opened) == OPENING_TABLE.read_text(encoding="ascii"),
        "opening_sequence.tsv differs",
    )
    if not args.players:
        check_openings(None, opened, True)
        return
    for kind, path in files.items():
        compare_cases(expected, run(path), kind == "early")
        check_openings(path, opened, kind in ("candidate", "early"))
        print(profile, kind, "actions, openings and lifetimes checked", flush=True)


if __name__ == "__main__":
    main()
