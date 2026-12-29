#!/usr/bin/env python3
"""C-37. Follow one actual root loan through the directory poll to the play panel.

Linux guest code only, no host networking. Start at the root's backend field
load. Stop after the panel branch rejoins. Poll supplies the connection, LAN
return, scripted frames, clock and logging. The panel has no game client.
"""

import argparse
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, x86_const

from broker_events_oracle import verified_rows
from broker_tick_return import Poll, U64, check, q
from lan_tick_return import POISON, ROOT_PROCESS, WRITER, body, edge, method
from linux_oracle import LinuxOracle
from player_machine import AX, DI, DX, IP, SI, SP, player_elf_machines
from v3_gap_b6_backend_drop import disasm_x64


PANEL = "graphwar_play_screen_control::GraphwarPlayScreenControl"
BASES = {name: getattr(x86_const, "UC_X86_REG_" + name.upper()) for name in ("rbx", "r12", "r13")}


def no_result_reads(code):
    # Follow the straight-line return through the panel-present path.
    # The only normal early exit is the null-panel test.
    aliases = ({"rax", "eax", "ax", "al", "ah"}, {"rdx", "edx", "dx", "dl", "dh"})
    overwrites = ({"rax", "eax"}, {"rdx", "edx"})
    live = [True, True]
    for op in code:
        reads, writes = (set(map(op.reg_name, regs)) for regs in op.regs_access())
        for i in range(2):
            check(not (live[i] and aliases[i] & reads), ("result read", hex(op.address)))
            if overwrites[i] & writes:
                live[i] = False


@dataclass(frozen=True)
class Frame:
    order: tuple
    table: tuple
    sp: int


def verify(row, reread, panel, rotate, calls, locks, drained, applied, names):
    before = ("root", "B-1", "pump", *calls)
    after = ("back", "B0")
    selected = "A" if rotate and reread else "B"
    if panel:
        after += ("P-1",) + ("root",) * reread + (selected + "1", "panel", selected + "0", "P0")
    events = ("lock",) + ("drain",) * drained + ("unlock",) if locks else ()
    events += ("apply",) * applied + ("lock", "unlock") * (len(locks) == 4)
    check(row.order == before + events + after, ("root event order", row.order))
    exposed = ((),) if selected == "A" else (tuple(names),)
    check(row.table == (tuple(names),) + exposed * panel, "room snapshot at handoff")
    check(row.sp == 0, "unrestored root stack")


class RootPoll(Poll):
    running = False

    def __init__(self, path, call, panel, perturb, reread, rotate):
        super().__init__(path, backend_call=call, inline_events=path is not None)
        check(not self.inline, "requires a standalone backend")
        self.panel_on = panel
        self.perturb = perturb
        self.reread = reread
        bias = 0x1500 if self.ref or any(s == WRITER for _, s in self.symbols) else 0
        self.owner = self.backend - 24
        self.rotate = rotate
        self.alternate = self.alloc(24 + 0x270)
        self.wr(self.alternate + 24, q(2))  # no client or replay
        self.panel = self.alloc(0x1000)
        self.root = self.alloc(0x210 + bias)
        self.field = self.root + bias + 0x168
        self.wr(self.field, q(self.owner))
        if panel:
            self.wr(self.root + bias + 0x1C8, q(self.panel))
        for rc in (self.owner, self.alternate, self.panel):
            self.wr(rc, q(1, 1, 0))
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.loan, begin=rc, end=rc + 23)
        self.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.load,
                         begin=self.field, end=self.field + 7)
        self.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.arc_counts,
                         begin=self.arc, end=self.arc + 15)
        if self.ref:
            ops = disasm_x64(self.rd(0x3A6A30, 0x8C), 0x3A6A30)
            panel_fn = 0x3DCBB0
        else:
            ops = body(self, self.pick(ROOT_PROCESS))
            panel_fn = method(self, PANEL, "process")
        cb = edge(self, ops, self.entry)
        cp = edge(self, ops, panel_fn)
        self.backend_caller = cb.address + cb.size
        self.panel_caller = cp.address + cp.size
        i, j = ops.index(cb), ops.index(cp)
        check(i >= 5 and i < j and j + 2 < len(ops), "root bounds")
        starts = [
            (reg, load.address)
            for load in ops[max(0, i-6):i]
            for base, reg in BASES.items()
            if load.mnemonic == "mov" and load.op_str.endswith(f", qword ptr [{base} + {bias + 0x168:#x}]")
        ]
        check(len(starts) == 1, "backend field base")
        self.base, self.start = starts[0]
        self.end = ops[j + 2].address + ops[j + 2].size
        check(sum(ins.mnemonic == "call" for ins in ops[i + 1:j + 3]) == 1,
              "unexpected intermediate call")
        check(sum(ins.mnemonic == "je" and ins.operands[0].imm == self.end
                  for ins in ops[i + 1:j]) == 1, "panel join")
        no_result_reads(ops[i + 1:j])
        self.trace(self.backend_caller, self.pump_return)
        self.trace(panel_fn, self.panel_enter)
        self.frames = []
        self.witness = None
        print(f"root {self.start:#x} call {cb.address:#x} release {self.backend_caller:#x}"
              f" panel {cp.address:#x} target {panel_fn:#x} join {self.end:#x}")

    def arc_counts(self, *args):
        check(not self.running, "frame accessed shared connection reference counts")

    def load(self, u, op, addr, size, value, _):
        check(self.running and op == UC_MEM_READ and addr == self.field and size == 8
              and self.rq(addr) == self.expected, "root backend field access")
        self.order.append("root")

    def loan(self, u, op, addr, size, value, _):
        name = {self.owner + 16: "B", self.alternate + 16: "A", self.panel + 16: "P"}.get(addr)
        check(self.running and name and size == 8, "Rc count or loan width")
        self.order.append(name + str({0: 0, 1: 1, U64: -1}[value & U64]))

    def exclusive(self, name):
        check(self.running and self.rq(self.owner + 16) == U64
              and self.rq(self.panel + 16) == 0, ("exclusive backend", name))
        self.order.append(name)

    def backend_enter(self, u):
        super().backend_enter(u)
        check(u.reg_read(DI) == self.backend and self.entry_sp + 8 == self.sp, "backend entry")
        self.exclusive("pump")

    def lan_call(self, u):
        self.exclusive("lan")
        super().lan_call(u)

    def broker_call(self, u):
        self.exclusive("broker")
        super().broker_call(u)

    def lock_change(self, u, op, addr, size, value, _):
        if self.running:
            self.exclusive("lock" if value else "unlock")
        super().lock_change(u, op, addr, size, value, _)

    def drain(self, u):
        self.exclusive("drain")
        super().drain(u)

    def apply(self, u):
        self.exclusive("apply")
        super().apply(u)

    def table_change(self, *args):
        super().table_change(*args)
        check(self.running and self.rq(self.owner + 16) == U64, "unowned room write")

    def snapshot(self, slot):
        check(not self.locked(), "directory lock reached root")
        keys = LinuxOracle.buckets(self, slot + 8, 104) if self.rq(slot) else ()
        names = [self.rd(self.rq(p + 40), self.rq(p + 48)).decode() for p in keys]
        self.table.append(tuple(sorted(names)))

    def after_call(self, u):
        # Poll normally perturbs both integer registers at the broker
        # return. Retain an unperturbed control as well.
        ax, dx = u.reg_read(AX), u.reg_read(DX)
        super().after_call(u)
        if not self.perturb:
            u.reg_write(AX, ax)
            u.reg_write(DX, dx)

    def pump_return(self, u):
        self.exclusive("back")
        check(u.reg_read(SP) == self.sp, "backend to root stack")
        self.snapshot(self.slot)
        if self.rotate:
            # Only in the emulator, change the root field before it releases
            # the old borrow. Keep both allocations alive throughout the frame.
            self.expected = self.alternate
            self.wr(self.field, q(self.expected))
        if self.perturb:
            u.reg_write(AX, POISON)
            u.reg_write(DX, POISON ^ 0xFF)

    def panel_enter(self, u):
        selected = self.expected if self.reread else self.owner
        other = self.owner if selected == self.alternate else self.alternate
        check(self.running and self.panel_on and u.reg_read(DI) == self.panel + 24
              and u.reg_read(SI) == selected + 24, "play receiver and argument")
        check(u.reg_read(SP) + 8 == self.sp and self.rq(self.sp - 8) == self.panel_caller,
              "panel caller")
        check(self.rq(selected + 16) == 1 and self.rq(other + 16) == 0
              and self.rq(self.panel + 16) == U64, "panel loans")
        self.order.append("panel")
        self.snapshot(selected + 24 + (self.slot - self.backend))

    def invoke(self, pc, *args, **kwargs):
        if pc != self.entry:
            return super().invoke(pc, *args, **kwargs)
        check(args == (self.backend,) and not kwargs and not self.running, "root launch")
        self.order, self.table = [], []
        self.expected = self.owner
        self.wr(self.field, q(self.expected))
        self.sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        if self.ref:
            self.wr(self.sp + 0xA8, q(self.root))
        self.uc.reg_write(self.base, self.root)
        self.uc.reg_write(SP, self.sp)
        self.running = True
        try:
            self.uc.emu_start(self.start, self.end, timeout=10_000_000)
            check(self.uc.reg_read(IP) == self.end, "panel branch incomplete")
        finally:
            self.running = False
        for rc in (self.owner, self.alternate, self.panel):
            check(self.rd(rc, 24) == q(1, 1, 0), "Rc header not restored")
        check(self.rq(self.field) == self.expected, "backend field not preserved")
        self.frames.append(Frame(tuple(self.order), tuple(self.table), self.uc.reg_read(SP) - self.sp))

    def run(self, case, lan=False):
        result = super().run(case, lan)
        args = self.reread, self.panel_on, self.rotate, self.calls, self.locks, self.batch is not None, self.applied, case["rooms"]
        verify(self.frames[-1], *args)
        if case["case"] == "replace":
            self.witness = self.frames[-1], args
        return result


def negatives(witness):
    row, args = witness
    damaged = []
    for index in range(len(row.order)):
        order = row.order[:index] + row.order[index + 1:]
        damaged.append(replace(row, order=order))
    for key in ("pump", "lan", "drain", "unlock", "back", "panel"):
        i = row.order.index(key)
        changed = list(row.order)
        changed[i:i + 2] = changed[i:i + 2][::-1]
        damaged.append(replace(row, order=tuple(changed)))
    damaged += [
        replace(row, table=(row.table[0], ("stale",))),
        replace(row, sp=-8),
    ]
    for bad in damaged:
        try:
            verify(bad, *args)
        except AssertionError:
            continue
        raise AssertionError(("altered frame accepted", bad))
    return len(damaged)


def suite(path, call, negative, reread, cases):
    answer = None
    count = 0
    for panel, rotate in ((False, False), (True, False), (False, True), (True, True)):
        for perturb in (False, True):
            vm = RootPoll(path, call, panel, perturb, reread, rotate)
            results = vm.suite(cases)
            check(len(results) == len(vm.frames) == 28, "missing frame")
            totals = Counter(tag for row in vm.frames for tag in row.order)
            check((totals["pump"], totals["root"], totals["panel"], totals["lan"], totals["broker"],
                   totals["lock"], totals["unlock"], totals["drain"], totals["apply"])
                  == (28, 28 + 28 * (reread and panel), 28 * panel, 3, 26, 28, 28, 22, 155),
                  ("unexpected frame totals", totals))
            if answer is None:
                answer = results
            check(answer == results, "different poll with panel or changed register values")
            if panel and perturb and negative:
                count += negatives(vm.witness)
    print("PASS 8x28 frames; panel absent/present, stable/replaced owner, unmodified/perturbed return;"
          f" backend field reads on panel frames {1 + reread}; rejected {count} altered records")
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--call", action="append", default=[], type=Path)
    parser.add_argument("--tail", action="append", default=[], type=Path)
    parser.add_argument("--previous-call", action="append", default=[], type=Path,
                        help="control expecting only one root field read and an ordinary call")
    parser.add_argument("--previous-tail", action="append", default=[], type=Path,
                        help="control expecting only one root field read and a tail jump")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with Python assertions enabled")
    current = args.call + args.tail
    players = current + args.previous_call + args.previous_tail
    if not current:
        parser.error("supply at least one Linux player with --call or --tail")
    machines = player_elf_machines(players)
    check(all(kind == 62 for kind in machines.values()), "Linux x86-64 players only")
    cases = [r for r in verified_rows() if not r["unexpected"]]
    original = suite(None, False, args.negative, True, cases)
    for path in players:
        call = path in args.call + args.previous_call
        check(suite(path, call, args.negative, path in current, cases) == original,
              "Linux room results differ")
    print(f"PASS Linux reference and {len(players)} player(s), excluding the unexpected event")


if __name__ == "__main__":
    main()
