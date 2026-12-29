#!/usr/bin/env python3
"""Check the 48-byte bot candidate arrays at first fine scoring and send.

Use --check with one or more --player LIB or --previous OLD_LIB. --copies
also requires the current player to match the observed simplification and
clone order. The previous path must independently reproduce the old defects.
Only --player supports the rustc 1.96 legacy symbol layout.

Supply the same isolated clock, TLS, board, bot inputs and actual scorer as
bot_worker_entropy. Stop at send entry. Track libc allocations, reallocations,
token copies and destruction without replacing the AI or forcing an outcome.
Addresses in diagnostics are return PCs. Report candidate elements as token
tags (payload bits only for constants) plus all 24 bytes returned by the scorer.
"""

import argparse
from dataclasses import dataclass
import gc
import json
from pathlib import Path
from struct import pack, unpack

from bot_search_inputs import REF_CLOCK
from bot_worker_entropy import (
    AX,
    DI,
    DX,
    SI,
    SP,
    Case,
    FOLD,
    Original,
    Player,
    Symbols,
    X,
    check,
)
from legacy_bot_sites import LegacySymbols, resolve_bot
from linux_oracle import SHA256

ZERO = ((17, 0.0),)
NORMAL = 0
ODE = 1
STRIDE = 48
STEP = 0.5
FINE = 0.01


def cases():
    # Level two takes the fixed schedule [0, 25 s, 25 s + 1 ns] for one generation.
    yield Case("normal_empty", NORMAL, 0, slots=1, per=2)
    yield Case("normal_preserve", NORMAL, 1, slots=1, per=2, parent=X)
    yield Case("normal_pair", NORMAL, 2, slots=1, per=2, parent=X)
    yield Case("normal_same_cap", NORMAL, 2, slots=2, per=2, parent=X)
    yield Case("normal_six", NORMAL, 2, slots=3, per=2, parent=X)
    yield Case("normal_ten", NORMAL, 2, slots=10, per=5)
    yield Case("normal_reject", NORMAL, 2, slots=1, per=1, parent=ZERO, thin=True)
    yield Case("ode_zero", ODE, 0, slots=1, initial=X)
    yield Case("ode_timeout", ODE, 1, slots=2, initial=FOLD)
    yield Case("ode_single", ODE, 2, slots=1, initial=X)
    yield Case("ode_pair", ODE, 2, slots=2, initial=X)
    yield Case("ode_fold", ODE, 2, slots=1, initial=FOLD)
    yield Case("ode_six", ODE, 2, slots=6, initial=X)
    yield Case("ode_ten", ODE, 2, slots=10, initial=X)
    yield Case("ode_reject", ODE, 2, slots=1, initial=ZERO, thin=True)
    yield Case(
        "ode_retry", ODE, 2, slots=4, initial=ZERO, thin=True, seed=bytes(range(32))
    )


class AtSend(Exception):
    pass


def f64(word):
    return unpack("<d", pack("<Q", int(word, 16)))[0]


@dataclass(frozen=True)
class Block:
    size: int
    old: int
    completed: int
    index: int
    caller: int


class Observe:
    def observe(self):
        super().observe()
        self.blocks = {}
        self.released = {}
        self.clones = {}
        self.samples = []
        self.roots = []
        self.tick = self.completed = 0
        self.first_fine = None
        self.trace(
            self.site(0x4EBBE0, "::MathFunction>::simplify_recursive"), self.simplify
        )

    def _do_import(self, addr):
        kind = self.imports[addr].split("@")[0]
        if (
            not getattr(self, "in_search", False)
            or self.return_ptr is not None
            or kind not in ("malloc", "realloc", "free", "memcpy")
        ):
            return super()._do_import(addr)
        uc = self.uc
        pc = self.rq(uc.reg_read(SP))
        a, b, n = (uc.reg_read(r) for r in (DI, SI, DX))
        super()._do_import(addr)
        self.tick += 1
        if kind in ("free", "realloc"):
            check(a not in self.released, ("duplicate deallocation", hex(a), hex(pc)))
            self.released[a] = (self.tick, pc)
        if kind in ("malloc", "realloc"):
            dest = uc.reg_read(AX)
            old, size = (a, b) if kind == "realloc" else (0, a)
            check(dest not in self.blocks and size == self.sizes[dest])
            self.blocks[dest] = Block(size, old, self.completed, self.tick, pc)
        if kind == "memcpy" and a in self.blocks and n == self.blocks[a].size and n:
            check(self.rd(a, n) == self.rd(b, n), ("memcpy", hex(pc)))
            self.clones[a] = (b, self.tick, pc)

    def check_tokens(self, p):
        # Decoding by length alone would also accept the absent Option tag.
        cap, ptr, size = unpack("<3Q", self.rd(p, 24))
        if cap and (size or self.case.initial != ()):
            valid = (
                size <= cap
                and ptr not in self.released
                and self.sizes.get(ptr) == 16 * cap
            )
        else:
            valid = (cap, ptr, size) == (0, 8, 0)
        check(valid, "invalid token storage")

    def simplify(self, uc, pc):
        if self.in_search and self.return_ptr is None and self.rq(uc.reg_read(DX)) == 0:
            self.tick += 1
            vec = uc.reg_read(SI)
            self.check_tokens(vec)
            self.roots.append((self.tick, self.rq(vec + 8), self.rq(uc.reg_read(SP))))

    def ranked(self):
        coarse = []
        for step, arg, evaluation in self.scores:
            check(step == STEP)
            if self.case.mode == NORMAL:
                check(len(arg) >= 3 and arg[0] == 3 and isinstance(arg[-1], str), arg)
                arg = arg[1:-1]
            coarse.append([arg, evaluation])
        return sorted(coarse, key=lambda x: f64(x[1][0]), reverse=True)[
            : self.case.slots
        ]

    def candidate_block(self, *, empty_prefix=0):
        """Find a unique heap image of the sorted live prefix at the first fine call.

        The ODE search has begun consuming the array by value at this point.
        Slot zero can be a residual image, not an independent live owner.
        """
        ranked = self.ranked()
        check(0 <= empty_prefix <= len(ranked))
        rows = []
        for p, block in self.blocks.items():
            if (
                p in self.released
                or block.size % STRIDE
                or block.size < STRIDE * len(ranked)
            ):
                continue
            slots = []
            for index, (arg, evaluation) in enumerate(ranked):
                pos = p + index * STRIDE
                cap, ptr, size = unpack("<3Q", self.rd(pos, 24))
                if index < empty_prefix:
                    # A measured zero-capacity Vec<Token> has no heap block.
                    if arg or (cap, ptr, size) != (0, 8, 0):
                        break
                elif (
                    size != len(arg)
                    or not 0 < size <= cap
                    or ptr in self.released
                    or self.sizes.get(ptr) != 16 * cap
                ):
                    break
                if self.individual(pos) != [arg, evaluation]:
                    break
                slots.append(ptr)
            else:
                rows.append((p, slots))
        check(len(rows) == 1, ("sorted image", self.case.name, ranked, rows))
        return rows[0]

    def score(self, uc, pc):
        self.tick += 1
        if self.xmm_get(0) == FINE and self.first_fine is None:
            self.first_fine = self.candidate_block()
        arg = uc.reg_read(DX)
        self.check_tokens(arg)
        self.samples.append([self.tick, self.rq(arg + 8), self.rq(uc.reg_read(SP))])
        super().score(uc, pc)

    def scored(self, uc, pc):
        super().scored(uc, pc)
        self.tick += 1
        self.samples[-1].append(self.tick)
        if self.scores[-1][0] == STEP:
            self.completed += 1

    def send_result(self, uc, pc):
        super().send_result(uc, pc)
        out = uc.reg_read(DX)
        self.capacity = self.rq(out)
        self.ptr = self.rq(out + 8)
        check(self.ptr not in self.released and self.capacity >= len(self.sent))
        if self.capacity:
            check(self.sizes.get(self.ptr) == self.capacity * STRIDE)
        else:
            check(self.ptr == 8)
        for i in range(len(self.sent)):
            self.check_tokens(self.ptr + i * STRIDE)
        raise AtSend

    def growth(self, p):
        path = []
        for p in self._growth_blocks(p):
            block = self.blocks[p]
            check(block.size % STRIDE == 0)
            path.append((block.completed, block.size // STRIDE))
            if block.old:
                check(self.released[block.old][0] == block.index)
        return path

    def chain(self, p):
        parents = [p]
        while p in self.clones:
            p = self.clones[p][0]
            check(p not in parents)
            parents.append(p)
        return parents

    def ownership(self):
        c = self.case
        result = {"simplifications": len(self.roots)}
        if self.first_fine:
            windows = []
            for p in self._growth_blocks(self.first_fine[0]):
                block = self.blocks[p]
                if not block.completed:
                    windows.append("before")
                    continue
                prepared = self.samples[block.completed - 1]
                check(block.index > prepared[3])
                windows.append(
                    "live" if block.index < self.released[prepared[1]][0] else "dropped"
                )
            result["score_args_at_growth"] = windows
        if c.mode == NORMAL:
            if self.roots and c.parent:
                chain = self.chain(self.roots[0][1])
                prior = self.prior
                check(chain[-1] == prior)
                result["parent_clones"] = len(chain) - 1
            return result
        # The fixture set always supplies an initial formula for ODE.
        initial = self.roots[0][1]
        result["initial_clones"] = len(self.chain(initial)) - 1
        if not self.completed:
            return result
        chain = self.chain(self.samples[0][1])
        check(initial in chain, ("incumbent", chain, self.roots))
        result["to_coarse"] = chain.index(initial)
        pos = len(self.scores) - self.completed - 1
        winner = self.first_fine[1][pos]
        final = self.roots[-1][1]
        fine = self.samples[-1]
        if final == initial:
            result["adoption"] = "keep"
            return result
        if final == winner:
            result["adoption"] = "move"
            return result
        check(final in self.clones and self.clones[final][0] == winner)
        result["adoption"] = "clone"
        result["release_order"] = [
            name
            for _, name in sorted(
                [
                    (self.clones[final][1], "copy"),
                    (self.released[initial][0], "previous"),
                    (self.released[fine[1]][0], "fine"),
                    (self.released[winner][0], "candidate"),
                    (self.released[self.first_fine[0]][0], "population"),
                    (self.roots[-1][0], "simplify"),
                ]
            )
        ]
        check(self.clones[final][1] > fine[3])
        return result

    def observed_sites(self):
        return {
            "simplify_returns": sorted({hex(r[2]) for r in self.roots}),
            "score_returns": sorted({hex(s[2]) for s in self.samples}),
            "initial_copy_returns": (
                [hex(self.clones[p][2]) for p in self.chain(self.roots[0][1])[:-1]][
                    ::-1
                ]
                if self.roots and (self.case.mode or self.case.parent)
                else []
            ),
            "growth_returns": (
                [
                    hex(self.blocks[p].caller)
                    for p in self._growth_blocks(self.first_fine[0])
                ]
                if self.first_fine
                else []
            ),
        }

    def _growth_blocks(self, ptr):
        blocks = []
        while ptr:
            blocks.append(ptr)
            ptr = self.blocks[ptr].old
        return blocks[::-1]

    def result(self):
        c = self.case
        growth = []
        if self.first_fine:
            p, _ = self.first_fine
            if c.mode:
                check(p in self.released and p != self.ptr)
            else:
                check(self.ptr == p)
            growth = self.growth(p)
        return {
            "candidate_growth": growth,
            "sites": self.observed_sites(),
            "sent_growth": self.growth(self.ptr) if c.mode else [],
            "capacity": self.capacity,
            "ownership": self.ownership(),
            "scores": self.scores,
            "sent": self.sent,
            "words": self.words,
            "times": self.times,
        }


class Reference(Observe, Original):
    pass


class Current(Observe, Player):
    def site(self, original, suffix):
        if (
            isinstance(self.sym, LegacySymbols)
            and suffix == "::MathFunction>::simplify_recursive"
        ):
            return self.sym.one(
                "gw2_rebuild::math_function::MathFunction::simplify_recursive"
            )
        return super().site(original, suffix)


def run(sym, c):
    vm = Current(sym) if sym else Reference()
    vm.setup(c)
    if c.parent:
        vm.prior = vm.rq(vm.rq(vm.job + 48) + 8)
    try:
        vm.execute()
    except AtSend:
        check(vm.sent is not None and vm.return_ptr is None)
    else:
        raise AssertionError("missed send")
    return vm.result()


def expected_growth(count):
    rows = []
    capacity = 0
    while capacity < count:
        new_cap = max(4, 2 * capacity)
        rows.append((capacity + 1, new_cap))
        capacity = new_cap
    return rows


def validate(c, row, previous=False, baseline=None, copies=False):
    """The old libraries are negative controls, never accepted as current players."""
    role = "old" if previous else "current" if baseline is not None else "original"
    scope = (c.name, role)

    def expect(key, value):
        check(row[key] == value, (*scope, key, row[key], value))

    count = (c.slots * (1 if c.mode else c.per)) if c.level == 2 else 0
    fine_n = (
        0
        if not count
        else ((2 if c.name == "ode_retry" else 1) if c.mode else min(c.slots, 3))
    )
    expect("times", list(c.schedule))
    check(
        [r[0] for r in row["scores"]] == [STEP] * count + [FINE] * fine_n,
        (*scope, "scores"),
    )
    growth = [(0, count)] if previous and count else expected_growth(count)
    expect("candidate_growth", growth)
    if c.mode:
        capacity = 1 if previous else 4
        expect("sent_growth", [(count, capacity)])
        check(len(row["sent"]) == 1, (*scope, "ODE count"))
    else:
        capacity = growth[-1][1] if count else int(bool(c.parent))
        expect("sent_growth", [])
        check(
            len(row["sent"]) == (c.slots if count else capacity),
            (*scope, "Normal count"),
        )
    expect("capacity", capacity)

    if baseline is not None:
        for key in ("scores", "sent", "words"):
            expect(key, baseline[key])

    if count:
        ranked = sorted(row["scores"][:count], key=lambda x: f64(x[2][0]), reverse=True)
        for i, (_, arg, _) in enumerate(row["scores"][count:]):
            check(arg == ranked[i][1], (*scope, "fine input", i))
        if c.mode:
            if c.name == "ode_reject":
                check(
                    row["sent"][0][1] == ["0" * 16, "0" * 16, 0, 0],
                    (*scope, "retained"),
                )
            else:
                check(
                    row["sent"][0][1] == ranked[fine_n - 1][2], (*scope, "coarse copy")
                )
        else:
            check(
                [r[1] for r in row["sent"]] == [r[2] for r in ranked[: c.slots]],
                (*scope, "coarse copies"),
            )

    # Basic mode compares storage and fields, reporting clone-order discrepancies separately.
    if baseline is not None and not previous and not copies:
        return
    own = {}
    if count:
        own["score_args_at_growth"] = ["before" if previous else "live"] * len(growth)
    if c.mode:
        own["simplifications"] = 1 + int(bool(count))
        own["initial_clones"] = 1 if previous else 2
        if count:
            own["to_coarse"] = 2 if previous else 3
            if c.name == "ode_reject":
                own["adoption"] = "keep"
            elif previous:
                own["adoption"] = "move"
            else:
                own["adoption"] = "clone"
                own["release_order"] = [
                    "copy",
                    "previous",
                    "fine",
                    "candidate",
                    "population",
                    "simplify",
                ]
    else:
        own["simplifications"] = c.slots if previous and count else count
        if count and c.parent:
            own["parent_clones"] = 0 if previous else 1
    expect("ownership", own)


def sample(sym, *, previous=False, baseline=None, copies=False):
    results = {}
    for c in cases():
        row = run(sym, c)
        validate(
            c, row, previous, None if baseline is None else baseline[c.name], copies
        )
        results[c.name] = row
        gc.collect()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--copies", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.copies and not args.player:
        parser.error("--copies requires --player")
    baseline = sample(None)
    evidence = [{"role": "original", "sha": SHA256, "rows": baseline}]
    print(
        f"Original {SHA256[:12]} {len(baseline)} cases, "
        f"{sum(len(r['scores']) for r in baseline.values())} scores"
    )
    for kind, paths in (("previous", args.previous), ("player", args.player)):
        for path in paths:
            symbols = resolve_bot(Symbols(path), REF_CLOCK, kind == "previous")
            rows = sample(
                symbols,
                previous=kind == "previous",
                baseline=baseline,
                copies=args.copies,
            )
            evidence.append({"role": kind, "sha": symbols.sha, "rows": rows})
            print(
                f"{kind} {symbols.sha[:12]} {len(rows)} cases, all score and send fields match"
            )
            for key in ("candidate_growth", "capacity", "ownership"):
                differences = [
                    name for name, r in rows.items() if baseline[name][key] != r[key]
                ]
                print(
                    f"  {key} differences {len(differences)}: {', '.join(differences)}"
                )
    if args.json:
        args.json.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
