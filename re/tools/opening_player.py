"""Run the Android opening through the actual client registry and event serializers.

The client registry is synthetic as a host. No socket, map generation or Godot
process is involved. Only trace the interval from start_game to its return.
"""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
import re
from struct import unpack
from subprocess import check_output

from crossarch_emu import MAGIC
from history_recording_pair import ArmRoom, arm_owner, module_type
from itch_reference import require
from opening_history import AND
from pending_boundaries import methods
from opening_player_layout import EXTRA, VARIANTS, inspect, products
from pending_visibility import MUT, HIGH
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as a

G = "GameStateManager::"
T = "TurnManager::"
LIFE = "LifeManager::set_alive"
CLEAR = "FunctionManager::set_function"
PUSH = "EventQueue::add_event"
START = G + "start_game"
ADVANCE = T + "next_turn"
STATE = G + "set_state"
REFRESH = T + "get_current_turn_soldiers"
INIT = T + "initialize_turns"
RESET = G + "clear_functions"
PLAYERS = T + "initialize_players_turns"
SOLDIERS = T + "initialize_soldiers_turns"
OPTIONAL = (INIT, RESET, PLAYERS, SOLDIERS)
MANDATORY = (START, G + "set_all_alive", LIFE, CLEAR, ADVANCE, STATE, REFRESH, PUSH)


@dataclass(frozen=True)
class Roster:
    teams: tuple
    soldiers: tuple
    targets: tuple = ()
    simultaneous: bool = False
    stale: bool = False

    def messages(self):
        yield 30, "GameStateInfo", dict(game_state="Setup")
        if self.simultaneous:
            yield 47, "TurnModeInfo", dict(turn_mode="SimultaneousTurns")
        for pid, team in enumerate(self.teams, 47):
            yield 13, "PlayerInfo", dict(player_id=pid, connection_id=pid + 100)
            yield 24, "TeamInfo", dict(entity_id=pid, team=f"Team{team}")
        for sid, pid in enumerate(self.soldiers, 57):
            yield 15, "SoldierInfo", dict(soldier_id=sid, player_id=pid)
        for target in self.targets:
            yield 23, "TargetInfo", dict(target_id=target)
        if self.stale:
            for entity in (57, 59, 100):
                yield 27, "LifeInfo", dict(entity_id=entity, alive=False)
            yield (
                35,
                "FunctionInfo",
                dict(owner_id=57, function="2*x", corrected_function="2*x"),
            )


CASES = {
    "empty": Roster((), ()),
    "both": Roster((1, 2), (47, 48, 47), (100,)),
    "sim": Roster((1, 2, 1, 2), (47, 48, 47, 49, 49), (100, 101), True),
    "one": Roster((2,), (47, 47, 47), (), True),
    "stale": Roster((1, 2, 1, 2), (47, 48, 47, 49, 49), (100, 101), True, True),
}


def alias(s):
    s = s.replace("graphwarrust::", "gw2_rebuild::")
    for prefix in ("core::ptr::drop_glue::<", "core::ptr::drop_in_place::<"):
        if s.startswith(prefix):
            return "core::ptr::drop_in_place<" + s[len(prefix) :]
    m = re.fullmatch(
        r"<(gw2_rebuild::\w+::\w+)>::subscribe_to_events_event_handler::\{closure#\d+\}",
        s,
    )
    if m:
        return m[1] + "::subscribe_to_events_event_handler::{{closure}}"
    return s


def registry(m, path):
    if path is None:
        table = check_output(["nm", "-C", "--defined-only", AND], text=True)
        names = [
            (int(z[0], 16), z[2])
            for line in table.splitlines()
            if len(z := line.split(None, 2)) == 3 and z[1] in ("t", "T")
        ]
    else:
        names = m.names
    symbols = [
        (pc, alias(s))
        for pc, s in names
        if "drop_in_place" in s
        or "drop_glue" in s
        or "subscribe_to_events_event_handler" in s
    ]
    # The reduced table omits tick. Resolve player types from the full list.
    def type_name(owner):
        return arm_owner(owner) if path is None else module_type(owner, names)

    types = m.legacy_module_types(symbols=symbols, type_name=type_name)
    return {p + 24: k.removeprefix("Graphwar") for p, k in types.items()}


class Room(ArmRoom):
    def _do_import(self, name):
        if name == "syscall" and self.uc.reg_read(a.UC_ARM64_REG_X0) == 278:
            n = self.uc.reg_read(a.UC_ARM64_REG_X2)
            require(n <= 128, "entropy length")
            if n:
                self.wr(
                    self.uc.reg_read(a.UC_ARM64_REG_X1),
                    bytes((37 * i + 11) & 255 for i in range(n)),
                )
            return n
        return super()._do_import(name)

    def prepare(self, roster, game):
        # Simulate a server-capable caller in Setup with no queued work.
        self.wr(game + 284, b"\1")
        e = self.alloc(72)
        for expected, kind, data in roster.messages():
            msg = dumps({kind: data}, separators=(",", ":")).encode()
            p = self.alloc(len(msg))
            self.wr(p, msg)
            self.decode_event(e, p, len(msg))
            require(self.rq(e) == HIGH + expected, ("decode", kind))
            self.invoke(self.remote, e, self.client, self.modules)
            self.invoke(self.pump, self.handler)
            require(self.rq(self.queue + 48) == 0, ("input", kind))
        require(
            self.rq(game - 24) == 1 and not self.rq(game - 8), "unborrowed game manager"
        )
        self.wq(game - 24, 2)
        self.wq(game - 8, MUT)

    def packets(self, serializer):
        dest = self.alloc(24)
        cap, base, head, count = unpack("<4Q", self.rd(self.queue + 24, 32))
        require(0 < count <= cap and head < cap, "opening queue")
        for i in range(count):
            origin = base + 72 * ((head + i) % cap)
            self.call(serializer, (origin,), sret=dest, max_steps=200000)
            capacity, data, n = unpack("<3Q", self.rd(dest, 24))
            require(0 < n <= capacity <= 4096, "serialized event")
            yield bytes(self.rd(data, n))


@dataclass(frozen=True)
class Result:
    pending: tuple
    packets: tuple
    trace: tuple
    helpers: tuple


class Opening:
    def __init__(self, path, syms, roster):
        self.syms = syms
        m = self.m = Room(path)
        m.open_client()
        self.roles = registry(m, path)
        [game] = [p for p, k in self.roles.items() if k == "GameStateManager"]
        self.game = game
        m.prepare(roster, game)
        self.trace = []
        self.helpers = []
        for f in (*MANDATORY, *OPTIONAL):
            if f in OPTIONAL and f not in syms:
                continue
            pc = syms[f].start
            m.uc.hook_add(UC_HOOK_CODE, self.enter, f, begin=pc, end=pc)
        for p, owner in self.roles.items():
            for slot, n in ((p - 24, "rc"), (p - 8, "loan")):
                m.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.change, (owner, n), begin=slot, end=slot + 7
                )
        m.uc.ctl_flush_tb()

    def enter(self, u, p, n, key):
        x = u.reg_read(a.UC_ARM64_REG_X0)
        y = u.reg_read(a.UC_ARM64_REG_X1)
        caller = u.reg_read(a.UC_ARM64_REG_LR) - 4
        if key == PUSH:
            require(x == self.m.queue + 24, "queue receiver")
            self.trace.append(("enqueue", self.m.rq(y) - HIGH))
            return
        require(self.roles[x] == key.split("::")[0], ("receiver", key))
        if key in OPTIONAL:
            self.helpers.append((key, caller, len(self.trace)))
            return
        if key in (LIFE, CLEAR, STATE):
            self.trace.append((key, y & 0xFFFFFFFF))
        else:
            self.trace.append((key,))
        if key == ADVANCE:
            self.helpers.append((key, caller, len(self.trace) - 1))

    def change(self, u, ty, p, n, v, meta):
        require(n == 8, "counter width")
        v &= MUT
        if self.m.rq(p) != v:
            self.trace.append((*meta, v))

    def run(self):
        m = self.m
        g = self.game
        m.call(self.syms[START].start, (g,), max_steps=7_000_000)
        require(
            m.uc.reg_read(a.UC_ARM64_REG_PC) == MAGIC
            and m.rq(g - 8) == MUT
            and m.rq(g - 24) == 2
            and m.rd(g + 288, 1) == b"\2",
            "start return",
        )
        cap, base, n = unpack("<3Q", m.rd(g + 72, 24))
        require(n <= cap and n <= 32, "pending vector")
        pending = unpack("<" + "I" * n, m.rd(base, n * 4)) if n else ()
        packets = tuple(m.packets(self.syms["Event::serialize"].start))
        return Result(pending, packets, tuple(self.trace), tuple(self.helpers))


TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "opening_sequence.tsv"
HEADER = "case\tpending\tturns\tpackets\tpacket_sha256\tchanges_and_calls\ttrace_sha256"


def validate(key, result):
    spec = CASES[key]
    soldiers = range(57, 57 + len(spec.soldiers))
    messages = [loads(w) for w in result.packets]
    require(all(len(m) == 1 for m in messages), "one variant per event")
    turns = [
        (v["player_id"], v["soldier_id"])
        for m in messages
        if (v := m.get("TurnInfo")) is not None
    ]
    order = (
        ["NewConnection", "ConnectionRemoved"]
        + ["LifeInfo"] * (len(soldiers) + len(spec.targets))
        + ["FunctionInfo"] * len(soldiers)
        + ["TurnCountInfo", "GameNameInfo"]
        + ["TurnInfo"] * len(turns)
        + ["EndOfTurnInfo", "GameStateInfo"]
    )
    require([next(iter(m)) for m in messages] == order, "opening order")
    require(
        messages[0]["NewConnection"]["connection_id"]
        == messages[1]["ConnectionRemoved"]["connection_id"],
        "sync connection",
    )
    lives = [m["LifeInfo"] for m in messages if "LifeInfo" in m]
    require(
        sorted(v["entity_id"] for v in lives) == sorted((*soldiers, *spec.targets))
        and all(v["alive"] is True for v in lives),
        "revived entities",
    )
    funcs = [m["FunctionInfo"] for m in messages if "FunctionInfo" in m]
    require(
        sorted(v["owner_id"] for v in funcs) == list(soldiers)
        and all(v["function"] == "" and v["corrected_function"] is None for v in funcs),
        "cleared functions",
    )
    require(
        messages[-1]["GameStateInfo"]["game_state"] == "WaitingForFunctions",
        "last state",
    )
    require(any(s for _, s in turns) or not soldiers, "missing turn")
    require(
        result.pending == tuple(s for _, s in turns if s),
        "zero soldier must not enter pending",
    )
    require(
        [v[1] for v in result.trace if v[0] == LIFE] == [v["entity_id"] for v in lives],
        "life call order",
    )
    require(
        [v[1] for v in result.trace if v[0] == CLEAR] == [v["owner_id"] for v in funcs],
        "function call order",
    )
    require(
        len([v for v in result.trace if v[0] == "enqueue"]) == len(messages),
        "enqueue count",
    )
    return turns


def summary(key, result):
    turns = validate(key, result)
    return "\t".join(
        (
            key,
            ",".join(map(str, result.pending)) or "-",
            ",".join(f"{p}/{s}" for p, s in turns) or "-",
            str(len(result.packets)),
            sha256(b"\n".join(result.packets)).hexdigest(),
            str(len(result.trace)),
            sha256(dumps(result.trace, separators=(",", ":")).encode()).hexdigest(),
        )
    )


def compare(variant, expected, actual):
    require(variant in VARIANTS + EXTRA, "variant")
    require(actual.packets == expected.packets, "serialized events")
    require(actual.pending == expected.pending, "pending soldiers")
    # The reference has no calls to the two initialization children. Check
    # actual child calls separately, including the deliberately outlined builds.
    helpers = (PLAYERS, SOLDIERS, ADVANCE)
    if variant == "baseline-outlined":
        helpers = (INIT, *helpers)
    elif variant == "candidate-outlined":
        helpers = (RESET, INIT, *helpers)
    elif variant == "private":
        helpers = (INIT, ADVANCE)
    elif variant == "restricted":
        helpers = (ADVANCE,)
    require(tuple(v[0] for v in actual.helpers) == helpers, "helper entries")
    trace = expected.trace
    if variant == "split":
        i = trace.index((ADVANCE,))
        trace = (
            trace[:i]
            + (("TurnManager", "loan", 0), ("TurnManager", "loan", MUT))
            + trace[i:]
        )
    require(actual.trace == trace, "loan, reference count or call order")


def original():
    syms = methods(AND)[0]
    results = {}
    for key, spec in CASES.items():
        result = Opening(None, syms, spec).run()
        require(
            result.helpers == ((ADVANCE, 0x4A64F4, result.trace.index((ADVANCE,))),),
            "original advance",
        )
        turn = [
            v for v in result.trace if v[0] in ("TurnManager", ADVANCE, STATE, REFRESH)
        ]
        require(
            turn
            == [
                ("TurnManager", "rc", 2),
                ("TurnManager", "loan", MUT),
                (ADVANCE,),
                ("TurnManager", "loan", 0),
                (STATE, 2),
                ("TurnManager", "rc", 3),
                ("TurnManager", "loan", 1),
                (REFRESH,),
                ("TurnManager", "loan", 0),
                ("TurnManager", "rc", 2),
                ("TurnManager", "rc", 1),
            ],
            "original turn scope",
        )
        results[key] = result
    require(results["sim"] == results["stale"], "reset after old function and deaths")
    return results


def lines(results):
    return "\n".join([HEADER, *[summary(k, v) for k, v in results.items()]]) + "\n"


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Run five openings in the original Android library.",
    )
    mode.add_argument(
        "--players",
        nargs=2,
        metavar=("PROFILE", "DIRECTORY"),
        help="Verify one opening_build.sh directory. Android also runs the queue comparison.",
    )
    args = parser.parse_args()
    if args.players:
        profile, folder = args.players
        files = products(Path(folder), profile)
        for k, path in files.items():
            inspect(path, profile, k)
        if not profile.startswith("arm"):
            print("Only the static player check ran on this desktop build.")
            return
    results = original()
    require(
        lines(results) == TABLE.read_text(encoding="ascii"),
        "opening_sequence.tsv differs",
    )
    print(
        "Original: five Android openings,",
        sum(len(r.packets) for r in results.values()),
        "packets.",
        flush=True,
    )
    if args.players:
        for variant, path in files.items():
            syms = methods(path)[0]
            for key, spec in CASES.items():
                observed = Opening(path, syms, spec).run()
                compare(variant, results[key], observed)
            print(
                profile,
                variant,
                "packets, pending, loans and calls checked",
                flush=True,
            )


if __name__ == "__main__":
    main()
