"""Deliver synthetic EndingGame messages to the Android client module registry.

Keep the real remote dispatch, lifetime queries and outgoing event serializer.
No live server, operating-system entropy, renderer or human input is involved.
"""

from argparse import ArgumentParser
from ending_limit import reads_limit, examples
from dataclasses import dataclass
from itertools import product
from json import dumps
from struct import unpack
from pathlib import Path
from crossarch_emu import MAGIC
from itch_reference import require
from opening_player import AND, Room, registry, methods, G, STATE, HIGH, MUT
from unicorn import (
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_HOOK_CODE,
    UC_MEM_READ,
    arm64_const as arm,
)


@dataclass(frozen=True)
class Setup:
    life: tuple
    teams: tuple
    limit: int | None

    def messages(self):
        yield 30, "GameStateInfo", dict(game_state="Setup")
        for i, team in self.teams:
            yield 24, "TeamInfo", dict(entity_id=i, team="Team" + str(team))
        for i, alive in self.life:
            yield 27, "LifeInfo", dict(entity_id=i, alive=bool(alive))
        yield 57, "TurnLimitInfo", dict(turn_limit=self.limit)

    def active(self):
        teams = dict(self.teams)
        present = {teams.get(i) for i, alive in dict(self.life).items() if alive}
        return int(1 in present), int(2 in present)


def scenarios():
    for first, second, limit in product((0, 1), (0, 1), (None, 0, 6, 0xFFFFFFFF)):
        yield Setup(((57, first), (58, second)), ((57, 1), (58, 2)), limit)
    yield Setup((), (), 6)
    yield Setup(((57, 1),), ((58, 2),), 6)
    yield Setup(((57, 1), (58, 0), (59, 1)), ((57, 1), (59, 1)), 0)
    yield Setup(
        ((57, 1), (58, 0), (59, 1), (60, 0)), ((57, 2), (58, 1), (59, 1), (60, 2)), None
    )


def deliver(m, tag, kind, data):
    raw = dumps({kind: data}, separators=(",", ":")).encode("ascii")
    buf = m.alloc(len(raw))
    m.wr(buf, raw)
    event = m.alloc(72)
    m.decode_event(event, buf, len(raw))
    require(m.rq(event) == HIGH + tag, "event decode")
    m.invoke(m.remote, event, m.client, m.modules)
    require(m.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC, "dispatcher return")


def execute(path, syms, s, *, encode=None):
    m = Room(path)
    m.open_client()
    modules = registry(m, path)
    roles = {key: p for p, key in modules.items()}
    require(len(roles) == 22, "registry size")
    g = roles["GameStateManager"]
    for entry in s.messages():
        deliver(m, *entry)
        m.invoke(m.pump, m.handler)
    require(
        m.rq(g - 24) == 1
        and m.rq(g - 8) == 0
        and m.rq(m.queue + 48) == 0
        and m.rq(m.queue + 16) == 0,
        "preparation",
    )
    flag, value = unpack("<II", m.rd(g + 200, 8))
    require(
        flag == int(s.limit is not None) and (not flag or value == s.limit),
        "limit setup",
    )
    trace = []

    def hit(u, p, n, key):
        require(
            u.reg_read(arm.UC_ARM64_REG_X0) == g and m.rq(g - 8) == MUT,
            "state receiver",
        )
        trace.append((key,))

    for key in (STATE, G + "get_alive_teams"):
        pc = syms[key].start
        m.uc.hook_add(UC_HOOK_CODE, hit, key, begin=pc, end=pc)

    def watch(u, t, p, n, v, kind):
        read = t == UC_MEM_READ
        if kind == "limit":
            require(read and p == g + 200 and n == 4, "limit access")
        else:
            require(n == (1 if kind in ("winner", "state") else 8), "field width")
        value = (
            int.from_bytes(m.rd(p, n), "little") if read else v & ((1 << (8 * n)) - 1)
        )
        trace.append((kind, value))

    for p, n, key in (
        (g + 200, 8, "limit"),
        (g + 287, 1, "winner"),
        (g + 288, 1, "state"),
        (m.queue + 16, 8, "queue"),
        *(
            (roles[role + "Manager"] - 8, 8, role)
            for role in ("GameState", "Life", "Team")
        ),
    ):
        flags = UC_HOOK_MEM_WRITE
        if key == "limit":
            flags |= UC_HOOK_MEM_READ
        m.uc.hook_add(flags, watch, key, begin=p, end=p + n - 1)
    m.uc.ctl_flush_tb()
    deliver(m, 30, "GameStateInfo", dict(game_state="EndingGame"))
    require(
        m.rq(g - 8) == 0 and m.rq(g - 24) == 1 and m.rq(m.queue + 16) == 0, "return"
    )
    result = m.rd(g + 287, 1)[0]
    packets = (
        tuple(m.packets(syms["Event::serialize"].start))
        if encode is None
        else encode(m)
    )
    return Result(tuple(trace), result, packets)


TABLE = Path(__file__).resolve().parents[1] / "fixtures/ending_room.tsv"
PACKET = b'{"GameStateInfo":{"game_state":"EndingGame"}}'


@dataclass(frozen=True)
class Result:
    trace: tuple
    winner: int
    packets: tuple


def inspect(s, r, mode, winner):
    trace = r.trace
    require(r.packets == (PACKET,), "ending packet")
    require(r.winner == winner, "outcome")
    require(
        trace[:8]
        == (
            ("GameState", MUT),
            (STATE,),
            ("state", 6),
            ("queue", MUT),
            ("queue", 0),
            (G + "get_alive_teams",),
            ("Life", 1),
            ("Life", 0),
        ),
        "entry sequence",
    )
    order = ""
    i = 8
    for _ in s.life:
        require(trace[i : i + 1] == (("Life", 1),), "life borrow")
        i += 1
        if trace[i : i + 2] == (("Team", 1), ("Team", 0)):
            order += "A"
            i += 2
        else:
            order += "D"
        require(trace[i : i + 1] == (("Life", 0),), "life release")
        i += 1
    require(order.count("A") == sum(v for _, v in s.life), "number of team queries")
    limit = reads_limit(s.active(), mode)
    tail = (("winner", winner), ("GameState", 0))
    if limit:
        tail = (("limit", int(s.limit is not None)), *tail)
    require(trace[i:] == tail, "post-query order")
    return order or "-"


def run(path=None):
    syms = methods(path or AND)[0]
    return tuple(execute(path, syms, s) for s in scenarios())


def audit(results, mode):
    winners = examples()
    rows = ["case\tlife\tteams\tlimit\tpair\tqueries\tread_tag\twinner\tsteps"]
    require(len(results) == 20, "ending room count")
    for i, (s, r) in enumerate(zip(scenarios(), results, strict=True)):
        a, b = s.active()
        order = inspect(s, r, mode, winners[((a, b), s.limit)])
        life = ",".join(f"{k}={v}" for k, v in s.life) or "-"
        teams = ",".join(f"{k}={v}" for k, v in s.teams) or "-"
        flag = sum(x[0] == "limit" for x in r.trace)
        rows.append(
            f"{i}\t{life}\t{teams}\t{s.limit}\t{a}{b}\t{order}\t{flag}\t{r.winner}\t{len(r.trace)}"
        )
    return "\n".join(rows) + "\n"


def original():
    rooms = run()
    require(
        TABLE.read_text(encoding="ascii") == audit(rooms, "both"),
        "ending_room.tsv differs",
    )
    return rooms


def compare(reference, actual, mode):
    audit(actual, mode)
    extra = 0
    for s, a, b in zip(scenarios(), reference, actual, strict=True):
        require((a.winner, a.packets) == (b.winner, b.packets), "different result")
        if reads_limit(s.active(), mode) and not all(s.active()):
            require(a.trace == b.trace[:-3] + b.trace[-2:], "other changes around tag")
            extra += 1
        else:
            require(a.trace == b.trace, "borrow order")
    require(
        extra == {"both": 0, "all": 15, "equal": 6}[mode],
        "different number of eager reads",
    )
    return extra


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    rooms = original()
    print(
        len(rooms),
        "Android client registries,",
        sum(map(lambda r: len(r.trace), rooms)),
        "steps, one EndingGame packet each.",
    )


if __name__ == "__main__":
    main()
