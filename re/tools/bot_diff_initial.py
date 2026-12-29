#!/usr/bin/env python3
"""Trace Linux DiffEq incumbents from the function lookup through the first clock.

--previous is a negative control. It must move a newly generated vector but
still copy a supplied formula. --player must copy in both nonempty cases.
"""

import gc

from bot_population_storage import AtSend, Current, Reference, f64
from bot_search_inputs import REF_CLOCK
from bot_slot_boundaries import Edge
from bot_worker_entropy import DX, FOLD, SI, SP, Case, Symbols, check
from legacy_bot_sites import LegacySymbols, resolve_bot
from legacy_room import comparison_images
from linux_oracle import SHA256


def cases():
    yield Case("generated", 1, 0)
    yield Case("trim", 1, 0, seed=bytes(range(32)))
    yield Case("equal_capacity", 1, 0, seed=b":" * 32)
    yield Case("expired", 1, 1, seed=b"\x03" * 32)
    yield Case("random_search", 1, 2, slots=50)
    yield Edge("two_rounds", 1, 3, slots=2)
    yield Case("empty", 1, 0, initial=())
    yield Case("empty_search", 1, 2, initial=(), slots=50)
    yield Edge("empty_pair", 1, 3, initial=(), slots=40)
    yield Case("stored", 1, 2, initial=FOLD, slots=50)


class Observe:
    def site(self, original, suffix):
        if isinstance(self.sym, LegacySymbols) and suffix.startswith(
            ("::MathFunction>::", "::FunctionRandomizer>::")
        ):
            return self.sym.pick(suffix.replace(">", ""))
        return super().site(original, suffix)

    def observe(self):
        super().observe()
        self.first_clock = None
        self.seeds = []
        self.changes = []
        self.trace(
            self.site(0x4EE3A0, "::FunctionRandomizer>::mutate_function"), self.change
        )

    def clock(self, uc):
        if self.in_search and self.first_clock is None:
            self.tick += 1
            self.first_clock = self.tick
        return super().clock(uc)

    def simplify(self, uc, pc):
        n = len(self.roots)
        super().simplify(uc, pc)
        if len(self.roots) > n:
            self.seeds.append(self.decode(uc.reg_read(SI)))

    def change(self, uc, pc):
        self.tick += 1
        p = uc.reg_read(DX)
        self.changes.append(
            (
                self.completed,
                self.tick,
                self.rq(p + 8),
                self.decode(p),
                self.rq(uc.reg_read(SP)),
            )
        )

    def candidate_block(self):
        prefix = {"empty_search": 16, "empty_pair": 11}.get(self.case.name, 0)
        return super().candidate_block(empty_prefix=prefix)

    def check_empty(self):
        # The first clock precedes all random draws, even with an empty incumbent.
        words, lookups, counts = {
            "empty": (0, [0], []),
            "empty_search": (755, [0, 0, 594], [16]),
            "empty_pair": (1373, [0, 0, 491, 1080], [11, 9]),
        }[self.case.name]
        check((self.words, self.lookups_at_clock) == (words, lookups))
        check(all(not tokens for tokens in self.seeds))
        check(all(p == 8 for _, p, _ in self.roots))
        check(8 not in self.released and 8 not in self.sizes)
        n = self.case.slots
        check(self.groups == [n] * len(counts))
        check(len(self.scores) == (n + 1) * len(counts))
        evaluation = ["bff0000000000000", "3ff0000000000000", 0, 0]
        for i, count in enumerate(counts):
            start = i * (n + 1)
            coarse = self.scores[start : start + n]
            check(all(step == 0.5 for step, _, _ in coarse))
            check(sum(not tokens for _, tokens, _ in coarse) == count)
            check(self.scores[start + n] == [0.01, [], evaluation])
        check(self.sent[0][0] == [])
        if counts:
            check(self.sent[0][1] == evaluation)

    def initial(self, previous):
        first, incumbent, _ = self.roots[0]
        n = len(self.seeds[0])
        check(self.first_clock < first)
        if self.case.initial == ():
            self.check_empty()
            return 0
        check(n > 0 and self.blocks[incumbent].index < self.first_clock)
        if previous and self.case.initial is None:
            check(incumbent not in self.clones, "negative control made a copy")
            source = incumbent
        else:
            check(incumbent in self.clones, "incumbent reused the random vector")
            source, copied, pc = self.clones[incumbent]
            dropped, drop_pc = self.released[source]
            dest = self.blocks[incumbent]
            check(source != incumbent and dest.size == n * 16)
            check(
                self.blocks[source].index
                < dest.index
                < copied
                < dropped
                < self.first_clock
            )
            if not self.sym:
                check((dest.caller, pc, drop_pc) == (0x51D28D, 0x51D2AC, 0x51D2F7))
        if self.case.initial is None:
            check(source not in self.clones)
        else:
            check(self.clones[source][0] not in self.blocks)
        check(self.released[incumbent][0] > first)
        capacity = self.blocks[source].size // 16
        check(capacity >= n)
        return capacity

    def stored(self):
        start, incumbent, _ = self.roots[0]
        pop, ranked = self.first_fine
        check(len(self.samples) == 51 and self.completed == 50)
        owners = [self.clones[temp][0] for _, temp, _, _ in self.samples]
        order = sorted(range(50), key=lambda k: f64(self.scores[k][2][0]), reverse=True)
        check(ranked == [owners[k] for k in order] and len(set(ranked)) == 50)
        check(ranked[0] == owners[-1] == owners[36])
        check(self.clones[self.roots[-1][1]][0] == ranked[0])
        raw = self.clones[owners[0]][0]
        check(self.clones[raw][0] == incumbent)
        check([row[0] for row in self.changes] == list(range(21, 50)))
        folded = self.clones[self.changes[15][2]][0]
        check(start < self.blocks[folded].index < self.blocks[raw].index)
        for k, tick, p, tokens, site in self.changes:
            parent, copied, ret = self.clones[p]
            check(parent == (raw if k <= 35 else folded))
            check(tokens == (self.seeds[0] if k <= 35 else ["4018000000000000"]))
            check(
                self.released[self.samples[k - 1][1]][0]
                < copied
                < tick
                < self.samples[k][0]
            )
            check(self._growth_blocks(owners[k])[0] == p)
            if not self.sym:
                check(
                    (ret, site)
                    == ((0x51DFC0, 0x51E02F) if k <= 35 else (0x51E05F, 0x51E089))
                )
        for k, (enter, temp, _, leave) in enumerate(self.samples):
            source, copied, _ = self.clones[temp]
            check(source != temp and copied < enter < leave < self.released[temp][0])
            check(self.released[temp][0] < self.released[source][0])
            if k + 1 < len(self.samples):
                check(self.released[temp][0] < self.samples[k + 1][0])
        drops = [
            self.released[p][0]
            for p in [incumbent, self.samples[-1][1], *ranked, pop, raw, folded]
        ]
        check(self.samples[-1][-1] < drops[0] and drops[-1] < self.roots[-1][0])
        check(all(a < b for a, b in zip(drops, drops[1:])))


class Original(Observe, Reference):
    pass


class Player(Observe, Current):
    pass


def trial(sym, case, previous):
    vm = Player(sym) if sym else Original()
    vm.setup(case)
    try:
        vm.execute()
    except AtSend:
        check(vm.sent is not None and len(vm.sent) == 1 and vm.return_ptr is None)
    else:
        raise AssertionError("missed send")
    check(vm.times == list(case.schedule))
    check(vm.completed == case.slots * max(0, len(vm.times) - 2))
    check(len(vm.roots) == 1 + max(0, len(vm.times) - 2))
    cap = vm.initial(previous)
    if case.name == "stored":
        vm.stored()
    print(
        case.name,
        "source-cap",
        cap,
        "len",
        len(vm.seeds[0]),
        "words",
        vm.words,
        "scores",
        len(vm.scores),
    )
    return cap, vm.seeds, vm.words, vm.lookups, vm.scores, vm.sent


def suite(sym=None, previous=False):
    print(
        "previous" if previous else "player" if sym else "original",
        sym.sha if sym else SHA256,
    )
    results = []
    for case in cases():
        results.append(trial(sym, case, previous))
        gc.collect()
    return results


def main():
    images = comparison_images(__doc__)
    baseline = suite()
    for path, previous in images.items():
        sym = resolve_bot(Symbols(path), REF_CLOCK, False)
        check(suite(sym, previous) == baseline, ("differing results", path))
    controls = sum(images.values())
    print(
        f"PASS {len(baseline)} trials per library, {controls} direct moves, "
        f"{len(images) - controls} matching players"
    )


if __name__ == "__main__":
    main()
