"""Check team re-publication from the table load through the queue borrow."""

from argparse import ArgumentParser
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as arm, x86_const as x
from desktop_history_vm import images, source_groups
from removed_history import BASE, G, MAIN, STAGE, END, MASK, HIGH, q, rq
from roster_history import DATA, LOCK, Q, TeamTrace, init, contents
from team_balance_history import TYPES, FILE, CTRL, load, variants
from pending_state_history import check_platform, check_producer
from pending_fire_history import lookup
from opening_history import AND
from ending_player import PROFILES
from desktop_history import releases
from itch_reference import require

SEND = TYPES + ("send_all_info_events",)
TEAMS = {2: 0, 0xFFFE0102: 1, 135: 1, 14: 0, 0x8030303: 1, 0xFFFFFFFF: 0, 19: 0, 80: 1}


class Resend(TeamTrace):
    def __init__(self, img):
        super().__init__(img)
        self.entry = (
            lookup(img, SEND)
            if img.names is not None
            else source_groups(img.tag, FILE, {"send": [(127, 37), (129, 30)]})["send"]
        )
        self.loan = {"Q": 0}
        self.u.hook_add(UC_HOOK_CODE, self.step)
        self.u.hook_add(UC_HOOK_MEM_READ, self.inspect, begin=Q + 16, end=Q + 23)
        self.u.hook_add(UC_HOOK_MEM_READ, self.watch, begin=CTRL - 256, end=CTRL - 1)

    def held(self):
        return self.locked if self.mac else self.u.mem_read(DATA + 16, 1)[0] == 1

    def inspect(self, u, t, p, n, v, _):
        require(self.held() and p == Q + 16 and n == 8, "queue access")
        if self.fault or rq(u, p) == 0:
            self.mark("check")

    def watch(self, u, t, p, n, v, _):
        i, off = divmod(CTRL - p - 1, 8)
        require(self.held() and i == self.slots[len(self.out)], ("table", i, off, n))
        self.mark({(7, 4): "key", (3, 1): "team"}[off, n])

    def mod(self, u, t, p, n, v, k):
        require(p == Q + 16 and self.held(), "queue update")
        if v & MASK == 0:
            i = len(self.out)
            require(rq(u, Q + (72 if self.stage else 48)) == i + 1, "length")
            ptr = STAGE + 72 * i if self.stage else MAIN + 72 * ((7 + i) % 8)
            require(rq(u, ptr) == HIGH + 24, "TeamInfo")
            self.out.append(bytes(u.mem_read(ptr + 8, 5)))
        super().mod(u, t, p, n, v, k)

    def step(self, u, p, n, _):
        if self.step_mutex(u, p):
            return
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)
        if self.fault and self.held():
            # The queue failure takes a Location as its first argument. unwrap
            # passes it fifth. Other registers may still point to an older call.
            if self.fault == "poison" and b == 43:
                require(
                    bytes(u.mem_read(a, b))
                    == b"called `Result::unwrap()` on an `Err` value",
                    "unwrap",
                )
                loc = (
                    u.reg_read(arm.UC_ARM64_REG_X4)
                    if self.img.arm
                    else rq(u, u.reg_read(self.sp) + 32)
                    if self.img.win
                    else u.reg_read(x.UC_X86_REG_R8)
                )
                self.stop_at_panic(p, dst, FILE, loc)
            elif self.trace == ["check"]:
                self.stop_at_panic(p, dst, FILE, a)
            if self.trace[-1:] == ["fail"]:
                return
        if dst in self.copies:
            self.move(p, dst, a, b, c)
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, p + n)

    def run(self, stage, teams, fault=False):
        self.locked = False
        self.fault = fault
        busy = {"exclusive": MASK, "shared": 1}.get(fault, 0)
        self.stage = stage
        self.trace = []
        self.out = []
        u = self.u
        u.mem_write(BASE, bytes(0x12000))
        u.mem_write(G, q(0, Q, 0, DATA))
        u.mem_write(Q, q(6, 1, busy, 8, MAIN, 7, 0, 8, STAGE, 0, int(stage)))
        u.mem_write(DATA, q(2, 1, LOCK if self.mac else 0, 0))
        if fault == "poison":
            u.mem_write(
                DATA + (24 if self.mac else 17 if self.img.win else 20), b"\x01"
            )
        init(u, self.team, CTRL, teams)
        self.slots = [i for i, b in enumerate(u.mem_read(CTRL, 32)) if b < 128]
        expect = contents(u, CTRL, 1)
        require(expect == teams, "initial table")
        self.invoke(self.entry)
        if fault:
            require(
                self.trace[-1:] == ["fail"] and self.held() and not self.out,
                ("conflict", self.img.tag, self.img.arch, fault, self.trace),
            )
        else:
            require(u.reg_read(self.pc) == END and not self.held(), "return")
            require(
                self.out == [pack("<IB", k, v) for k, v in expect.items()],
                "table order",
            )
        require(
            contents(u, CTRL, 1) == teams
            and rq(u, Q + 16) == busy
            and rq(u, Q + (48 if stage else 72)) == 0,
            "side effects",
        )
        return tuple(i for i in self.trace if i != "move")


def sequence(early=False, reverse=False):
    fields = ("team", "key") if reverse else ("key", "team")
    return ("check", *fields, "+Q", "-Q") if early else ("check", "+Q", *fields, "-Q")


def measure(img, variant="candidate", profile=None):
    r = Resend(img)
    early = variant == "early"
    old = variant in ("baseline", "oldgrouped")
    step = sequence(early, early and profile in ("linux96", "linux99"))
    for stage in (False, True):
        for n in (0, 1, 8):
            steps = r.run(stage, dict(list(TEAMS.items())[:n]))
            require(steps == step * n, (img.tag, n, steps))
        for fault in ("poison", "exclusive", "shared"):
            steps = r.run(stage, TEAMS, fault)
            if fault == "poison":
                expected = ("fail",)
                loc = (163, 37) if old else (127, 37)
            else:
                expected = ("check", "fail")
                loc = (166, 18) if old else (129, 30)
            require(
                steps == expected and r.notes[fault][-2:] == loc,
                (img.tag, fault, steps, r.notes[fault]),
            )
    print(
        img.tag, img.arch, hex(r.entry), *step, *(hex(min(r.events[k])) for k in step)
    )
    return img.tag, img.arch


def check():
    expected = (
        {(k, "x86_64") for k in releases()}
        | {(k, "arm64") for k in releases() if k.startswith("m") and k != "m45"}
        | {("a60", "arm64")}
    )
    rows = [measure(load(AND))]
    rows.extend(measure(img) for img in images(apple_atomics=True))
    require(
        len(rows) == len(expected) == 41 and set(rows) == expected, "release matrix"
    )


def player(profile, path, variant="candidate"):
    require(profile in (*PROFILES, "linux99"), "profile")
    img = load(path)
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    measure(img, variant, profile)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--player", nargs=2, metavar=("PROFILE", "PATH"))
    group.add_argument("--players", nargs=2, metavar=("PROFILE", "DIRECTORY"))
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    if args.check:
        check()
    elif args.player:
        profile, file = args.player
        player(profile, Path(file))
    else:
        profile, root = args.players
        require(profile in PROFILES, "profile")
        ext = ".dll" if profile == "win96" else ".so"
        for name in variants(profile):
            player(profile, Path(root) / (name + ext), name)
