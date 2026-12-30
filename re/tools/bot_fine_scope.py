"""Verify normal-mode ranking, token replacement and teardown in the Linux worker.

The first five jobs use the actual unmodified scores. The last job changes
only each fine return value, after the actual scorer has returned. Every
case stops at the real send entry. RNG indices count worker u32s.
"""

import argparse
import gc
import math
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_WRITE

from bot_population_storage import (
    AtSend,
    Case,
    Current,
    DI,
    FINE,
    Reference,
    STEP,
    STRIDE,
    Symbols,
    X,
    check,
    f64,
)
from bot_search_inputs import REF_CLOCK
from legacy_bot_sites import LegacySymbols, resolve_bot
from linux_oracle import SHA256
from player_machine import player_elf_machines


class Observe:
    def site(self, original, suffix):
        if isinstance(self.sym, LegacySymbols) and suffix.startswith(
            "::MathFunction>::"
        ):
            return self.sym.pick(suffix.replace(">", ""))
        return super().site(original, suffix)

    def cursor(self):
        p = self.worker_rng
        return (self.rq(p + 0x140) - 4) * 16 + self.rq(p + 0x110) if p else 0

    def observe(self):
        super().observe()
        self.before, self.after, self.freed = [], [], {}
        self.real = []
        self.writes = []

    def candidate_row(self, i):
        return self.first_fine[0] + i * STRIDE

    def candidate_slot(self, i):
        return self.rq(self.candidate_row(i) + 8)

    def observe_write(self, uc, op, addr, size, value, data):
        self.tick += 1
        index, offset = divmod(addr - self.first_fine[0], STRIDE)
        self.writes.append((self.tick, index, offset, size))

    def score(self, uc, pc):
        begin = self.first_fine is None and self.xmm_get(0) == FINE
        super().score(uc, pc)
        if begin:
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE,
                self.observe_write,
                begin=self.candidate_row(0),
                end=self.candidate_row(self.case.slots) - 1,
            )
        self.before.append(self.cursor())

    def scored(self, uc, pc):
        p = self.return_ptr
        super().scored(uc, pc)
        self.after.append(self.cursor())
        self.real.append(self.scores[-1][2])
        if self.case.name != "control" or self.scores[-1][0] != FINE:
            return
        i = len(self.scores) - self.completed - 1
        _, dist, hits, _ = self.individual(self.candidate_row(i))[1]
        edge = f64(dist) + 0.5
        new = (edge, math.nextafter(edge, math.inf), math.nan)[i]
        self.wr(p, pack("<ddII", -22.0, new, hits, 42))
        self.scores[-1][2] = self.evaluation(p)

    def _do_import(self, addr):
        free = (
            getattr(self, "in_search", False)
            and self.return_ptr is None
            and self.imports[addr].split("@")[0] == "free"
        )
        if free:
            self.freed[self.uc.reg_read(DI)] = self.cursor()
        super()._do_import(addr)

    def check_scope(self):
        c = self.case
        n, k = c.slots, self.completed
        v = min(n, 3)
        check(self.times == list(c.schedule) and self.return_ptr is None)
        check(k == n * c.per and self.before == self.after)
        check([item[0] for item in self.scores] == [STEP] * k + [FINE] * v)
        check(self.ptr == self.candidate_row(0) and len(self.sent) == n)
        check(self.ptr not in self.released and self.capacity >= k)
        # Recover the distinct owners from score copy sources, even on ties.
        owners = [self.clones[self._growth_blocks(a[1])[0]][0] for a in self.samples]
        check(len(set(owners[:k])) == k)
        order = sorted(range(k), key=lambda i: f64(self.scores[i][2][0]), reverse=True)
        ranked = [owners[i] for i in order]
        check(self.first_fine[1] == ranked[:n] and owners[k:] == ranked[:v])
        check(self.before[k] == self.after[k - 1])
        last = self.released[self.samples[k - 1][1]][0]
        for p in ranked[n:]:
            check(last < self.released[p][0] and self.freed[p] == self.before[k])
            last = self.released[p][0]
        mask = ""
        for i, pos in enumerate(order[:n]):
            p = owners[pos]
            coarse = self.scores[pos][2]
            check(self.sent[i][1] == coarse)
            if i >= v:
                check(p == self.candidate_slot(i) and p not in self.released)
                continue
            j = i + k
            check(self.scores[pos][1] == self.scores[j][1])
            fine = self.scores[j][2]
            replace = coarse[2] != fine[2] or abs(f64(coarse[1]) - f64(fine[1])) > 0.5
            mask += str(int(replace))
            start, temp, _, done = self.samples[j]
            first = self.blocks[self._growth_blocks(temp)[0]].index
            check(last < first < start < done)
            end = self.released[temp][0]
            words = self.freed[temp]
            check(
                done < end
                and words == (self.before[j + 1] if i + 1 < v else self.words)
            )
            writes = [(t, a, b) for t, slot, a, b in self.writes if slot == i]
            q = self.candidate_slot(i)
            check(q not in self.released)
            if replace:
                dropped = self.released[p][0]
                check(done < self.blocks[q].index < dropped < end)
                check(self.freed[p] == words > self.after[j])
                check(all(dropped < t < end for t, _, _ in writes))
                check(
                    {x for _, a, b in writes for x in range(a, a + b)} == set(range(24))
                )
            else:
                check(p == q and not writes and words == self.after[j])
            last = end
        check(all(0 <= slot < v for _, slot, _, _ in self.writes))
        for p in [*self.old, self.prior]:
            check(last < self.released[p][0] and self.freed[p] == self.words)
            last = self.released[p][0]
        if c.name == "ties":
            check(order == list(range(k)) and mask == "111")
            check(len({r[2][0] for r in self.scores[:k]}) == 1)
        if c.name.startswith("mixed"):
            check(
                order != list(range(k)) and len({r[2][0] for r in self.scores[:k]}) > 1
            )
        if c.name == "control":
            check(mask == "010")
        print(
            c.name,
            k,
            "order",
            order,
            "replace",
            mask,
            "cursor",
            self.before[k:] + [self.words],
        )
        return self.real, self.scores, self.sent, self.before, self.words


class Original(Observe, Reference):
    pass


class Candidate(Observe, Current):
    pass


def trial(sym, case):
    return run_case(Candidate(sym) if sym else Original(), case)


def run_case(vm, case):
    vm.setup(case)
    rows = []
    for i in range(case.slots):
        tokens = X if case.name.startswith("mixed") and i % 2 else ((17, float(i)),)
        rows.append(vm.tokens(tokens) + pack("<ddII", 0.0, 1.0, 2, 3))
    vm.wr(vm.job + 40, vm.vector(len(rows), b"".join(rows)))
    vm.prior = vm.rq(vm.job + 48)
    vm.old = [vm.rq(vm.prior + i * STRIDE + 8) for i in range(case.slots)]
    try:
        vm.execute()
    except AtSend:
        return vm.check_scope()
    raise AssertionError("missed send")


def suite(sym=None):
    results = []
    print(sym.sha if sym else SHA256)
    for name, n, per, thin in (
        ("one", 1, 1, False),
        ("two", 2, 1, True),
        ("ties", 4, 2, True),
        ("mixed20", 10, 2, True),
        ("mixed21", 7, 3, True),
        ("control", 4, 2, True),
    ):
        results.append(trial(sym, Case(name, 0, 2, slots=n, per=per, thin=thin)))
        gc.collect()
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", action="append", type=Path, required=True)
    args = ap.parse_args()
    check(__debug__, "requires assertions")
    check(
        set(player_elf_machines(args.player).values()) == {62}, "requires Linux x86-64"
    )
    baseline = suite()
    for path in args.player:
        sym = resolve_bot(Symbols(path), REF_CLOCK, False)
        check(suite(sym) == baseline, "score, population, or cursor mismatch")
    print(
        f"PASS 5 actual cases and 1 controlled case on original and {len(args.player)} player(s)"
    )


if __name__ == "__main__":
    main()
