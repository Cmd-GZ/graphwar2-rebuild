"""Exercise the original Linux evolutionator's Result and Option sites in isolated VMs.

Each trial changes one guest observation and stops before unwinding. No
production reachability, OS mutex, or runtime cleanup is inferred here.
"""

import argparse
import struct
from unicorn.x86_const import (
    UC_X86_REG_RBX as BX,
    UC_X86_REG_R12 as R12,
    UC_X86_REG_R14 as R14,
    UC_X86_REG_R15 as R15,
    UC_X86_REG_RBP as BP,
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RSP as SP,
)
import bot_fine_scope as scope
from bot_evolution_sites import FILE, ORIGINAL
from evolution_search_oracle import Search
from evolutionator_oracle import Evolutionator, cases
from linux_oracle import _require as check

# Role, receiver, read, register holding Arc allocation, error Location load.
LOCKS = (
    ("new-fn", "fn", 0x51EC4E, R15, 0x51F62A),
    ("new-pos", "pos", 0x51EDA4, R15, 0x51F6A8),
    ("new-life", "life", 0x51EEF0, R15, 0x51F726),
    ("new-turn", "turn", 0x51F10B, BP, 0x51F79E),
    ("new-team", "team", 0x51F32F, R15, 0x51F870),
    ("normal-pos", "pos", 0x51B4B2, R12, 0x51CCB9),
    ("normal-team", "team", 0x51B604, R12, 0x51CD23),
    ("diff-fn", "fn", 0x51D0EF, R14, 0x51E78A),
    ("diff-pos", "pos", 0x51D4A0, R12, 0x51E80A),
    ("diff-team", "team", 0x51D5ED, R12, 0x51E83B),
    ("clear", "fn", 0x51A7AA, R14, 0x51B179),
    ("install", "fn", 0x51A823, R15, 0x51B1F4),
    ("shooter", "team", 0x51A9D7, R14, 0x51B2E9),
    ("hit", "team", 0x51ABF6, BX, 0x51B267),
    ("miss", "team", 0x51AD18, BX, 0x51B22F),
)


class Reached(Exception):
    pass


def relative(vm, pc, opcode):
    check(vm.rd(pc, len(opcode)) == opcode, hex(pc))
    pc += len(opcode)
    return pc + 4 + struct.unpack("<i", vm.rd(pc, 4))[0]


def trial(vm, key, site, run, *, option=False):
    def on_error(uc, pc):
        slot = relative(vm, pc, b"\x48\x8d\x3d" if option else b"\x4c\x8d\x05")
        name, n, line, col = struct.unpack("<QQII", vm.rd(slot, 24))
        check(n == len(FILE) and vm.rd(name, n) == FILE, key)
        check((line, col) == ORIGINAL[key], (key, line, col))
        if option:
            call, got, target = pc + 7, 0x9BA870, 0x925410
            check(
                vm.rd(0x2A8EAD, 43) == b"called `Option::unwrap()` on a `None` value",
                key,
            )
        else:
            check(
                vm.rd(pc + 7, 3) == b"\x48\x8d\x54"
                or vm.rd(pc + 7, 3) == b"\x48\x8d\x94",
                hex(pc),
            )
            size = 5 if vm.rd(pc + 9, 1) == b"\x54" else 8
            call, got, target = pc + 7 + size + 5, 0x9BA678, 0x925430
            check(vm.rd(call - 5, 5) == b"\xbe\x2b\0\0\0", key)
        check(relative(vm, call, b"\xff\x15") == got and vm.rq(got) == target, key)
        print(key, hex(pc), hex(slot), f"{line}:{col}", hex(target))
        raise Reached

    vm.trace(site, on_error)
    try:
        run()
    except Reached:
        return
    raise AssertionError(("site not reached", key))


class Captured(Evolutionator):
    def construct(self, plane, pos, life, turn, functions, teams, mode, limit, through):
        self.inputs = {
            "fn": functions,
            "pos": pos,
            "life": life,
            "turn": turn,
            "team": teams,
        }
        super().construct(
            plane, pos, life, turn, functions, teams, mode, limit, through
        )


def lock_trial(key, table, read, reg, site):
    mode = int(key.startswith("diff-"))
    search = key.startswith(("normal-", "diff-"))
    vm = Search() if search else Captured()
    if search:
        vm.trace(
            0x51D080 if mode else 0x51B440,
            lambda uc, pc: setattr(vm, "obj", uc.reg_read(SI)),
        )
    hits = []

    def poison(uc, pc):
        p = uc.reg_read(reg)
        if key.startswith("new-"):
            check(p == vm.inputs[table], key)
        else:
            check(p == vm.rq(vm.obj + {"fn": 0, "team": 8, "pos": 16}[table]), key)
        if key in ("hit", "miss"):
            check(any(e[0] == key for e in vm.events), "missing event")
        check(
            vm.u32(p + 16) == 1 and vm.rd(p + 20, 1) == b"\0", "not a clean held lock"
        )
        vm.wr(p + 20, b"\x01")
        hits.append(pc)

    def run():
        if search:
            vm.search("input", mode=mode, slots=2, per=2, air=True, initial=[(0, 0.0)])
        else:
            case = "friendly_miss" if key == "miss" else "direct"
            vm.run(case, **dict(cases())[case])

    vm.trace(read, poison)
    trial(vm, key, site, run)
    check(hits == [read], key)


class ScoreNaN(Search):
    def end_score(self, uc, pc):
        super().end_score(uc, pc)
        if len(self.scores) == 1:
            self.wr(self.ret, struct.pack("<Q", 0x7FF8000000000000))


def rank_trial(mode, key, site):
    vm = ScoreNaN()
    trial(
        vm,
        key,
        site,
        lambda: vm.search(
            "rank", mode=mode, slots=2, per=1, generations=1, initial=[(0, 0.0)]
        ),
        option=True,
    )
    check(len(vm.scores) == 2, key)


def initial_trial():
    vm = Search()
    hits = []

    def clear(uc, pc):
        sp = uc.reg_read(SP)
        none, cap = vm.rq(sp + 0x1B0), vm.rq(sp + 0x170)
        check(none == 1 << 63 and 0 < cap < none, ("initial", cap, none))
        vm.wr(sp + 0x170, struct.pack("<Q", none))
        hits.append(pc)

    vm.trace(0x51D1F9, clear)
    trial(
        vm,
        "initial",
        0x51E7B4,
        lambda: vm.search("missing", mode=1, slots=2, generations=0, initial=None),
        option=True,
    )
    check(hits == [0x51D1F9], "missing")


def replacement_trial(rank, address):
    vm = scope.Original()
    hits = []

    def shorten(uc, pc):
        sp = uc.reg_read(SP)
        check(vm.rq(sp + 0xB0) == 4, "survivor count")
        check(vm.rq(sp + 0xA8) == vm.first_fine[0], "survivor array")
        vm.wr(sp + 0xB0, struct.pack("<Q", rank))
        hits.append(pc)

    vm.trace(address, shorten)
    trial(
        vm,
        "replace",
        0x51CD7C,
        lambda: scope.run_case(vm, scope.Case("ties", 0, 2, slots=4, per=2, thin=True)),
        option=True,
    )
    check(hits == [address], rank)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    check(__debug__, "assertions disabled")
    for row in LOCKS:
        lock_trial(*row)
    rank_trial(0, "normal-sort", 0x41B61A)
    rank_trial(1, "diff-sort", 0x41B83A)
    initial_trial()
    for rank, address in enumerate((0x51C451, 0x51C78C, 0x51CA46)):
        replacement_trial(rank, address)
    print("PASS 15 lock positions and 4 Option positions (three replacement ranks)")


if __name__ == "__main__":
    main()
