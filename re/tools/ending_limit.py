"""Follow set_state(EndingGame) through queue release and winner assignment.

Intercept get_alive_teams at the call, after checking its receiver and target.
Drive real notifications with the preallocated FIFO from pending_state_history.
"""

from argparse import ArgumentParser
from csv import DictReader
from itertools import product
from json import loads
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from desktop_history_vm import Image, images, source_groups, target
from itch_reference import require
from opening_history import AND
from pending_state_history import NAME, G, Q, Transition, player, rq, TABLE as STATES

ALIVE = NAME + ("get_alive_teams",)
TABLE = Path(__file__).resolve().parents[1] / "fixtures/ending_limit.tsv"
LIMITS = (None, 0, 6, 0xFFFFFFFF)


def query(img):
    if isinstance(img, Image) and img.tag.startswith("l"):
        points = [
            (line - 8 * img.early, col)
            for line, col in ((867, 105), (868, 105), (869, 64), (875, 46), (876, 50))
        ]
        result = source_groups(
            img.tag, b"src/graphwar_game_state_manager.rs", {ALIVE: points}
        )[ALIVE]
        require(
            img.names is None or set(img.names[ALIVE]) == {result}, "Linux life target"
        )
        return result
    [result] = img.names[ALIVE]
    return result


def examples():
    with TABLE.with_name("state_callbacks_truth.jsonl").open(
        encoding="utf-8"
    ) as source:
        cells = [
            (tuple(x["teams"]), x["limit"], x["states"][6])
            for x in map(loads, source)
            if "alive" in x
        ]
    expected = {(a, b) for a in product(range(2), repeat=2) for b in LIMITS}
    require(
        len(cells) == 16 and {(a, b) for a, b, c in cells if c[0] == 6} == expected,
        "ending matrix",
    )
    return {(a, b): c[1] for a, b, c in cells}


class Ending(Transition):
    def __init__(self, img):
        super().__init__(img)
        self.query = query(img)
        self.second = self.regs[1 if img.arm or img.win else 2]
        self.lookup = {}
        for off, n in ((200, 8), (287, 1)):
            self.u.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.watch,
                begin=G + off,
                end=G + off + n - 1,
            )

    def mark(self, name):
        require(name not in self.events, ("duplicate", name))
        self.events[name] = self.u.reg_read(self.pc)

    def watch(self, u, t, p, n, v, _):
        require(
            self.sent and rq(u, Q + 16) == 0 and "alive" in self.events,
            "access before survival query",
        )
        if t == UC_MEM_READ:
            require(
                p == G + 200 and n == 4 and "write" not in self.events,
                ("limit field", p - G, n),
            )
            self.mark("read")
        else:
            require(
                p == G + 287 and n == 1 and v == self.winner, ("winner", p - G, n, v)
            )
            self.mark("write")

    def code(self, u, p, n, _):
        if self.sent and u.reg_read(self.regs[0]) == G:
            if p not in self.lookup:
                ins = next(self.md.disasm(u.mem_read(p, n), p))
                self.lookup[p] = (
                    target(u, ins) if ins.mnemonic in ("call", "bl") else None
                )
            if self.lookup[p] == self.query:
                require(
                    len(self.signal_trace) == 3 and rq(u, Q + 16) == 0,
                    "queue before life check",
                )
                self.mark("alive")
                u.reg_write(self.ret, self.teams[0])
                u.reg_write(self.second, self.teams[1])
                u.reg_write(self.pc, p + n)
                return
        super().code(u, p, n, _)

    def observe(self, teams, limit, winner):
        self.teams = teams
        self.winner = winner
        self.events = {}
        raw = pack(
            "<II", int(limit is not None), 0x5A5A5A5A if limit is None else limit
        )
        self.u.mem_write(G + 200, raw)
        self.u.mem_write(G + 287, bytes([3]))
        require(not self.run(6, 0), "unexpected turn replacement")
        require(self.u.mem_read(G + 287, 2) == bytes([winner, 6]), "outcome and phase")
        require(self.u.mem_read(G + 200, 8) == raw, "changed limit")
        return self.events


def reads_limit(teams, mode):
    require(mode in ("all", "both", "equal"), ("limit mode", mode))
    return mode == "all" or all(teams) or (mode == "equal" and not any(teams))


def check_events(teams, events, mode):
    expected = (
        ("alive", "read", "write") if reads_limit(teams, mode) else ("alive", "write")
    )
    require(tuple(events) == expected, ("ending accesses", teams, tuple(events), mode))


def all_sites(img, mode="both"):
    run = Ending(img)
    rows = {}
    query_sites = set()
    loads = set()
    emissions = set()
    for (teams, limit), winner in examples().items():
        events = run.observe(teams, limit, winner)
        check_events(teams, events, mode)
        emissions.add(
            (run.entry, run.signal_trace[0], *run.calls[0][1:], run.signal_trace[2])
        )
        query_sites.add(events["alive"])
        if "read" in events:
            loads.add(events["read"])
        rows[teams, limit] = events["write"]
    [phase] = emissions
    [call] = query_sites
    [read] = loads
    return (*phase, call, run.query, read), rows


def measure_ending(img):
    head, rows = all_sites(img)
    by_pair = []
    for key in product(range(2), repeat=2):
        sites = [rows[key, x] for x in LIMITS]
        require(len(sites) == 4 and len(set(sites)) == 1, ("winner branch", key))
        by_pair.append(sites[0])
    return (*head, *by_pair)


COLUMNS = "set_state store emit_call emit_target queue_release query_call query_target limit_read write00 write01 write10 write11".split()


def originals():
    yield from images()
    yield player(AND, True)


def lines():
    with STATES.open(encoding="ascii") as src:
        known = {
            (row["build"], row["arch"]): row for row in DictReader(src, delimiter="\t")
        }
    result = ["\t".join(("build", "arch", *COLUMNS))]
    for img in originals():
        key = (img.tag, img.arch)
        sites = measure_ending(img)
        names = dict(zip(COLUMNS, map(hex, sites), strict=True))
        prior = known.pop(key)
        for k in COLUMNS[:5]:
            require(names[k] == prior[k], ("phase change", key, k))
        require(
            (len(set(sites[-4:])) == 2 if img.arm else len(set(sites[-4:])) == 1),
            ("winner stores", key),
        )
        if img.arm:
            require(
                sites[-4] == sites[-3] == sites[-1] != sites[-2],
                "separate team-one store",
            )
        result.append("\t".join((*key, *names.values())))
    require(len(result) == 42 and not known, "ending coverage")
    return "\n".join(result) + "\n"


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    require(TABLE.read_text(encoding="ascii") == lines(), "ending_limit.tsv differs")
    print(
        "41 slices, 656 state transitions, 164 reads of the turn-limit tag. The survival result is supplied."
    )


if __name__ == "__main__":
    main()
