"""Check Linux PlanePos and Team removal, including inlined deletion.

Run the constructors, then seed a private map and call the methods directly.
Only runtime panics are intercepted. No Rust unwinding or contention is modeled.
"""

import argparse
from pathlib import Path
from struct import pack, unpack
from typing import NamedTuple

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from unicorn.x86_const import UC_X86_REG_R13 as R13, UC_X86_REG_R14 as R14

from campaign_dispatch import calls, callsite, function_insns
from team_queue_pair import inline_dispatch
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import create_pair, seed_map
from player_machine import Machine, AX, CX, DI, DX, IP, R8, SI, SP

HIGH, BUSY, KEY = 1 << 63, (1 << 64) - 1, 0xDEADBEEF
OWNERS = ("graphwar_plane_pos_manager", "graphwar_team_manager")
POSITIONS = (0x8000000000000000, 0x400921FB54442D18, 0x3FEFFFFFFFFFFEFF)
LOCATIONS = {
    (False, "tag"): (144, 18),
    (False, "poison"): (142, 34),
    (True, "tag"): (139, 18),
    (True, "poison"): (96, 41),
    (True, "borrow"): (98, 30),
}


def q(x):
    return pack("<Q", x)


class InlineErase(NamedTuple):
    group: int
    compare: int
    decrement: int
    miss: int


def inline_erase(m, body, start, team):
    """A remove_entry symbol may survive even if the method no longer calls it."""
    code = list(function_insns(m, body))

    def one(op, operands):
        found = [
            i for i, x in enumerate(code) if (x.mnemonic, x.op_str) == (op, operands)
        ]
        check(len(found) == 1, ("inline erase", op, operands))
        return found[0]

    group = one("movdqu", "xmm2, xmmword ptr [rcx + rax]")
    cmp = one(
        "cmp", "r14d, dword ptr [r10 - 8]" if team else "r13d, dword ptr [r10 - 0x20]"
    )
    test = one("pmovmskb", "edi, xmm2")
    dec = one("dec", "qword ptr [r12 + 0x30]" if team else "qword ptr [r14 + 0x30]")
    check(start < code[group].address and group < cmp < test < dec, "inline order")
    check(
        code[cmp + 1].mnemonic == "je" and code[test + 2].mnemonic == "jne",
        "bucket exits",
    )
    miss = code[test + 2].operands[0].imm
    check(
        code[test + 2].address
        < code[cmp + 1].operands[0].imm
        < code[dec].address
        < miss,
        "bucket branches",
    )
    return InlineErase(code[group].address, code[cmp].address, code[dec].address, miss)


def expected(team, case, previous, inline=False, fused=False):
    direct = case.startswith("direct")
    old = previous and not team
    steps = [] if direct else ["tag"]
    if case == "wrong":
        return steps + ["panic.tag"]
    if not direct and not old:
        steps.append("id")
    if team:
        steps += ["remove_from_team", "save"]
    steps += ["lock", "poison?"]
    if case == "poison":
        return steps + ["panic.poison"]
    if not team and not old:
        steps.append("save")
    src = "event" if old else "stack"
    steps += ["hash", src + ".hash"]
    hit = case not in ("miss", "empty", "direct-miss")
    if fused:
        steps += ["inline_remove", "group"]
        if hit:
            steps.append("register.remove")
    else:
        steps += ["remove", src + ".remove"]
    if hit:
        steps += ["length--"]
    if not (fused and hit):  # No returned row on this path.
        steps += ["removed" if hit else "absent"]
    if team and hit:
        steps.append("available?")
        if case == "busy":
            return steps + ["panic.borrow"]
        push = "inline_add_event" if inline else "add_event"
        steps += ["take", push, "buffering", "publish", "give"]
    return steps + ["unlock"]


def validate(team, case, old, labels, inline=False, fused=False):
    want = expected(team, case, old, inline, fused)
    check(labels == want, ("removal order", OWNERS[team], case, labels, want))


def check_pointer(ptr, stack_range, event, old):
    check(ptr == event + 8 if old else ptr in stack_range, "key origin")


def rejected(fn, phrase):
    try:
        fn()
    except AssertionError as e:
        check(phrase in str(e), e)
        return
    raise AssertionError(("negative control accepted", phrase))


class Trial:
    def __init__(self, linux, vm, team, previous):
        self.linux, self.vm, self.team, self.previous = linux, vm, team, previous
        self.original = vm is linux
        self.width = 8 if team else 32
        self.name = "Team" if team else "PlanePos"
        self.old = previous and not team
        self.hooks, self.locations = [], {}
        self.fused = None
        self.key_reg = R14 if team else R13
        if self.original:
            for slot, target in [
                (0x9BAC98, 0x3C2530),
                (0x9BAC80, 0x3D3530),
                (0x9BA6D0, 0x9252F0),
                (0x9BA678, 0x925430),
                (0x9BA608, 0x925660),
            ]:
                check(vm.rq(slot) == vm.relative_slots[slot] == target, hex(slot))
            self.new = 0x3C1FC0 if team else 0x3C6D30
            self.entry = 0x3C1F40 if team else 0x3C6B40
            self.body = 0x3C1980 if team else self.entry
            hash_one, erase = 0x47DEC0, (0x486890 if team else 0x486610)
            self.hash_ret, self.erase_ret = (
                (0x3C19F0, 0x3C19FE) if team else (0x3C6BC5, 0x3C6BD8)
            )
            push, tag, poison, borrow = (
                vm.rq(x) for x in [0x9BAC80, 0x9BA608, 0x9BA678, 0x9BA6D0]
            )
        else:
            owner = f"::Graphwar{self.name}Manager>::"
            self.new = vm.pick(owner + "new")
            self.entry = vm.pick(owner + "handle_entity_removed_event")
            self.body = vm.pick(owner + "remove_from_team") if team else self.entry
            hash_one = vm.one(
                "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>"
            )
            value = (
                "gw2_rebuild::"
                + OWNERS[team]
                + "::"
                + ("GraphwarTeam" if team else "PosDef")
            )
            signature = (
                f"<hashbrown::raw::RawTable<(u32, {value})>>::remove_entry::"
                f"<hashbrown::map::equivalent_key<u32, u32, {value}>::{{closure#0}}>"
            )
            self.hash_ret = callsite(vm, self.body, hash_one)[1]
            targets = {t for _, _, t in calls(vm, self.body)}
            erasers = {
                p for p, name in vm.symbols if name == signature and p in targets
            }
            if not erasers:
                self.fused = inline_erase(vm, self.body, self.hash_ret, team)
                erase = self.hash_ret
                self.erase_ret = self.fused.miss
            else:
                (erase,) = erasers
                self.erase_ret = callsite(vm, self.body, erase)[1]
            push = vm.pick("::GraphwarEventQueue>::add_event")
            tag, poison, borrow = map(
                vm.one,
                (
                    "core::panicking::panic",
                    "core::result::unwrap_failed",
                    "core::cell::panic_already_borrowed",
                ),
            )
        self.dispatch = (
            inline_dispatch(vm, self.body, push, "remove_from_team")
            if team and not self.original
            else None
        )
        self.active = False
        for pc, label in [
            (hash_one, "hash"),
            (erase, "inline_remove" if self.fused else "remove"),
            (self.erase_ret, "inline_exit" if self.fused else "result"),
            (push, "add_event"),
            (tag, "tag"),
            (poison, "poison"),
            (borrow, "borrow"),
        ]:
            self.hooks.append(
                vm.uc.hook_add(UC_HOOK_CODE, self.code, label, begin=pc, end=pc)
            )
        if team:
            self.hooks.append(
                vm.uc.hook_add(
                    UC_HOOK_CODE,
                    self.code,
                    "remove_from_team",
                    begin=self.body,
                    end=self.body,
                )
            )
        self.hooks.append(
            vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        )
        vm.uc.ctl_flush_tb()
        label = "inline_remove" if self.fused else "remove"
        print(
            f"{self.name} entry={self.entry:#x} body={self.body:#x} hash={hash_one:#x} {label}={erase:#x}"
        )

    def mark(self, name, pc=None):
        self.steps.append((name, self.vm.uc.reg_read(IP) if pc is None else pc))

    def memory(self, u, op, p, size, val, _):
        if not self.active:
            return
        m, read = self.vm, op == UC_MEM_READ
        if self.event <= p < self.event + 72:
            check(
                read and (p - self.event, size) in ((0, 8), (8, 4)),
                ("event", hex(p), size),
            )
            if p == self.event:
                self.mark("tag")
            elif self.phase:
                check(p == self.keyptr, "unexpected second event read")
                self.mark("event." + self.phase)
            else:
                self.mark("id")
        elif self.vm.STACK_BASE <= p < self.vm.STACK_BASE + self.vm.STACK_SIZE:
            if (
                not read
                and size == 4
                and (val & 0xFFFFFFFF) == self.key
                and not self.phase
            ):
                self.mark(p)
            elif read and self.phase and p == self.keyptr:
                check(size == 4 and m.u32(p) == self.key, "bad stack key")
                self.mark("stack." + self.phase)
        elif p == self.lock and not read:
            check(size == 4 and val in (0, 1) and m.u32(p) == 1 - val, "mutex")
            self.mark("lock" if val else "unlock")
        elif p == self.lock + 4:
            check(read and size == 1 and m.u32(self.lock) == 1)
            self.mark("poison?")
        elif (
            self.fused
            and read
            and self.phase == "remove"
            and u.reg_read(IP) == self.fused.group
        ):
            # Unicorn may split a 16-byte vector load into two 8-byte reads.
            start = m.rq(self.table) + (self.digest & 31)
            check(p == start + self.group_bytes and size in (8, 16), "inline group")
            self.group_bytes += size
            if self.group_bytes == 16:
                self.mark("group")
        elif self.fused and read and u.reg_read(IP) == self.fused.compare:
            check(self.phase == "remove" and size == 4 and m.u32(self.lock) == 1)
            check(
                u.reg_read(self.key_reg) & 0xFFFFFFFF == self.key, "inline register key"
            )
            check(p == m.rq(self.table) - (u.reg_read(DI) + 1) * self.width, "bucket")
            check(m.rd(p, self.width) == self.entries[self.key], "row")
            self.mark("register.remove")
        elif p == self.table + 24 and not read:
            check(
                self.phase == "remove" and m.u32(self.lock) == 1 and m.rq(p) == val + 1
            )
            self.mark("length--")
            if self.fused:
                check(
                    u.reg_read(IP) == self.fused.decrement and self.key in self.entries
                )
                self.phase = None
        elif p == self.queue + 16:
            check(m.u32(self.lock) == 1, "queue outside lock")
            if read:
                if m.rq(p) != BUSY:
                    self.mark("available?")
            else:
                check(size == 8 and (val & BUSY) in (BUSY, 0))
                self.mark("take" if val else "give")
        elif p == self.queue + 80:
            check(
                read and size == 1 and m.rd(p, 1) == bytes([self.staged]),
                "buffering flag",
            )
            check(
                m.u32(self.lock) == 1 and m.rq(self.queue + 16) == BUSY,
                "queue dispatch",
            )
            if self.dispatch is not None:
                check(u.reg_read(IP) == self.dispatch.selector, "inline selector")
                check(u.reg_read(self.dispatch.reg) == self.queue, "inline queue")
                check(
                    m.rd(u.reg_read(SP) + self.dispatch.slot, 12) == self.out,
                    "inline RemoveTeam payload",
                )
                self.mark("inline_add_event")
            else:
                self.mark("buffering")
        elif self.dispatch and read and p in (self.queue + 24, self.queue + 72):
            # Observe the first load on the selected arm, even if the event
            # ultimately ends up in the right buffer.
            check(
                p == self.queue + (72 if self.staged else 24)
                and size == 8
                and u.reg_read(IP)
                == (self.dispatch.staged if self.staged else self.dispatch.deque),
                "inline queue branch",
            )
            self.mark("buffering")
        elif p in (self.queue + 48, self.queue + 72) and not read:
            check(p == self.queue + (72 if self.staged else 48) and val == 1)
            check(m.u32(self.lock) == 1 and m.rq(self.queue + 16) == BUSY)
            self.mark("publish")

    def code(self, u, pc, size, action):
        if not self.active:
            return
        m = self.vm
        a, b, c, d = (u.reg_read(reg) for reg in (DI, SI, DX, CX))
        sp = u.reg_read(SP)
        if action == "remove_from_team":
            check(
                (a, b & 0xFFFFFFFF, m.rq(sp)) == (self.obj, self.key, m.RET_SENTINEL),
                "team tail",
            )
        elif action == "hash":
            check(
                m.rq(sp) == self.hash_ret
                and a == self.table + 32
                and m.u32(self.lock) == 1
            )
            check_pointer(b, range(sp + 8, sp + 256), self.event, self.old)
            check(m.u32(b) == self.key)
            self.keyptr = b
            self.phase = action
        elif action == "inline_remove":
            check(self.phase == "hash" and m.u32(self.lock) == 1)
            check(u.reg_read(AX) == self.digest, "inline digest")
            self.group_bytes = 0
            self.phase = "remove"
        elif action == "inline_exit":
            if self.phase is None:
                return
            check(
                self.phase == "remove"
                and self.key not in self.entries
                and m.u32(self.lock) == 1
            )
            self.phase = None
            action = "absent"
        elif action == "remove":
            check(m.rq(sp) == self.erase_ret and m.u32(self.lock) == 1)
            table, h, ptr = (a, b, c) if self.team else (b, c, d)
            check(
                (table, h, ptr) == (self.table, self.digest, self.keyptr),
                "remove arguments",
            )
            self.result_ptr = a
            self.phase = action
        elif action == "result":
            check(self.phase == "remove" and m.u32(self.lock) == 1)
            ax, dx = u.reg_read(AX), u.reg_read(DX)
            row = self.entries.get(self.key)
            if self.team:
                check(dx & 255 == (2 if row is None else row[4]))
                if row is not None:
                    check(ax & 0xFFFFFFFF == self.key)
            else:
                check(ax == self.result_ptr and m.rq(ax) == int(row is not None))
                if row is not None:
                    check(m.rd(ax + 8, 32) == row, "removed position bytes")
            self.phase = None
            action = "absent" if row is None else "removed"
        elif action == "add_event":
            check(a == self.queue + 24 and m.rd(b, 12) == self.out)
            check(m.rq(self.queue + 16) == BUSY and m.u32(self.lock) == 1)
        else:
            loc = {"poison": u.reg_read(R8), "borrow": a, "tag": c}[action]
            if action == "tag":
                check(b == 14 and m.rd(a, b) == b"explicit panic")
            file, n, line, col = unpack("<QQII", m.rd(loc, 24))
            check(m.relative_slots[loc] == file and n < 100)
            check(m.rd(file, n).decode() == "src/" + OWNERS[self.team] + ".rs")
            if self.original:
                check((line, col) == LOCATIONS[self.team, action])
            self.locations[action] = (line, col)
            action = "panic." + action
            u.reg_write(IP, m.RET_SENTINEL)
        self.mark(action, pc)

    def run_case(self, case):
        m = self.vm
        self.obj, self.queue = create_pair(m, self.new)
        self.lock = m.rq(self.obj + (24 if self.team else 16)) + 16
        self.table = self.lock + 8
        self.event = m.alloc(72)
        self.key = {"zero": 0, "max": 0xFFFFFFFF}.get(case, KEY)
        ids = [0x12345, 0x572941, 0x81234567]
        if case != "miss" and case != "direct-miss":
            ids.insert(1, self.key)
        if case == "empty":
            ids = []
        self.entries = {
            k: (
                pack("<IB3x", k, (i + int(case == "zero")) % 2)
                if self.team
                else pack("<I4xQQQ", k, POSITIONS[0], POSITIONS[1] + i, POSITIONS[2])
            )
            for i, k in enumerate(ids)
        }
        seed_map(self.linux, m, self.table, self.width, self.entries)
        self.staged = case == "stage"
        if self.staged:
            m.wr(self.queue + 56, pack("<QQQQ", 4, m.alloc(4 * 72), 0, 1))
        if case == "poison":
            m.wr(self.lock + 4, b"\x01")
        busy = case in ("miss", "busy", "empty")
        m.wr(self.queue + 16, q(int(busy)))
        m.wr(
            self.event,
            pack("<QI", HIGH + (5 if case == "wrong" else 14), self.key) + bytes(60),
        )
        self.out = pack("<QI", HIGH + 25, self.key)
        key, seed = self.linux.alloc(4), self.linux.alloc(16)
        self.linux.wr(key, pack("<I", self.key))
        self.linux.wr(seed, q(11) + q(22))
        self.digest = self.linux.invoke(0x47DEC0, seed, key)
        self.steps, self.phase, self.keyptr = [], None, None
        self.active = True
        try:
            if case.startswith("direct"):
                m.invoke(self.body, self.obj, self.key)
            else:
                m.invoke(self.entry, self.obj, self.event)
        finally:
            self.active = False
        # Match writes to the caller's actual key slot. Poison never reaches
        # hash_one, so compare against the slot seen in a successful entry.
        if case == "hit":
            self.saved_slot = self.keyptr
        slot = self.saved_slot if case == "poison" else self.keyptr
        labels = [
            ("save" if k == slot else k, addr)
            for k, addr in self.steps
            if isinstance(k, str) or k == slot
        ]
        trace = [name for name, addr in labels]
        validate(
            self.team,
            case,
            self.previous,
            trace,
            self.dispatch is not None,
            self.fused is not None,
        )
        if case == "hit":
            self.hit = trace
            print(" ".join(f"{name}@{pc:#x}" for name, pc in labels))
        rows = {
            m.u32(p): m.rd(p, self.width)
            for p in LinuxOracle.buckets(m, self.table, self.width)
        }
        want = self.entries.copy()
        removed = self.key in want and case not in ("wrong", "poison")
        if removed:
            del want[self.key]
        check(rows == want and m.rq(self.table + 24) == len(want), "remaining map")
        sent = self.team and removed and not busy
        qlen = (m.rq(self.queue + 48), m.rq(self.queue + 72))
        check(qlen == (int(sent and not self.staged), int(sent and self.staged)))
        payload = b""
        if sent:
            dest = (
                m.rq(self.queue + 64)
                if self.staged
                else m.rq(self.queue + 32) + 15 * 72
            )
            payload = m.rd(dest, 12)
            check(payload == self.out, "queued RemoveTeam payload")
        check(m.rq(self.queue + 16) == int(busy))
        check(
            m.u32(self.lock) == int(case == "poison" or (self.team and case == "busy"))
        )
        ctrl = m.rq(self.table)
        return (
            self.digest,
            m.rd(ctrl, 48),
            m.rd(self.table + 8, 40),
            tuple(rows.items()),
            qlen,
            payload,
        )

    def run(self, negative):
        cases = ["hit", "miss", "empty", "zero", "max", "busy", "poison", "wrong"]
        if self.team:
            cases += ["stage", "direct", "direct-miss"]
        try:
            rows = [self.run_case(case) for case in cases]
            print(f"{len(cases)} cases", self.locations)
            if negative:
                for i in range(len(self.hit)):
                    bad = self.hit[:i] + self.hit[i + 1 :]
                    rejected(
                        lambda: validate(
                            self.team,
                            "hit",
                            self.previous,
                            bad,
                            self.dispatch is not None,
                            self.fused is not None,
                        ),
                        "removal order",
                    )
                stack = range(
                    self.vm.STACK_BASE, self.vm.STACK_BASE + self.vm.STACK_SIZE
                )
                check(self.saved_slot in stack)
                rejected(
                    lambda: check_pointer(self.event + 8, stack, self.event, False),
                    "key origin",
                )
                if not self.team:
                    old = expected(False, "hit", True)
                    rejected(
                        lambda: validate(False, "hit", False, old), "removal order"
                    )
                if self.fused:

                    def change_key(uc, *_):
                        uc.reg_write(self.key_reg, uc.reg_read(self.key_reg) ^ 1)

                    pc = self.fused.compare
                    uc = self.vm.uc
                    self.hooks.append(
                        uc.hook_add(UC_HOOK_CODE, change_key, begin=pc, end=pc)
                    )
                    uc.ctl_flush_tb()
                    rejected(lambda: self.run_case("hit"), "inline register key")
                print(
                    len(self.hit) + 1 + int(not self.team) + int(bool(self.fused)),
                    "negative controls rejected",
                )
            return rows
        finally:
            for hook in self.hooks:
                self.vm.uc.hook_del(hook)
            self.vm.uc.ctl_flush_tb()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if {p.resolve() for p in args.player} & {p.resolve() for p in args.previous}:
        parser.error("same library in both groups")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    ref = [
        Trial(linux, linux, team, False).run(args.negative) for team in [False, True]
    ]
    for old, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            print("previous" if old else "player", path)
            m = Machine(path)
            for team in [False, True]:
                trial = Trial(linux, m, team, old)
                check(
                    trial.run(
                        args.negative
                        and (trial.dispatch is not None or trial.fused is not None)
                    )
                    == ref[team],
                    "guest field mismatch",
                )
    print(
        "Linux removal traces verified",
        len(args.previous),
        "previous",
        len(args.player),
        "player",
    )


if __name__ == "__main__":
    main()
