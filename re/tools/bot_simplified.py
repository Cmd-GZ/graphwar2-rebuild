#!/usr/bin/env python3
"""Follow both copies of a normal bot candidate through mutation, reset and scoring.

Use --player for candidate libraries. --previous is a *negative* control and must
reproduce the direct move of the simplified vector on every observed path.
"""

import gc
from hashlib import sha256

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from bot_population_storage import AtSend, Case, Current, Reference, Symbols, X, check
from bot_search_inputs import REF_CLOCK
from bot_worker_entropy import AI, DI, DX, SI
from legacy_bot_sites import LegacySymbols, resolve_bot
from legacy_room import comparison_images
from linux_oracle import REF_DIR, SHA256
from replay_clock_disasm import Elf


class Observe:
    def site(self, original, suffix):
        if isinstance(self.sym, LegacySymbols) and suffix.startswith(
            ("::MathFunction>::", "::FunctionRandomizer>::")
        ):
            return self.sym.pick(suffix.replace(">", ""))
        return super().site(original, suffix)

    def observe(self):
        super().observe()
        self.forms = []
        self.call = None
        start = self.site(0x51B440, AI + "calculate_functions")
        names = {
            self.site(0x4EBBE0, "::MathFunction>::simplify_recursive"): "simplify",
            self.site(0x4EE3A0, "::FunctionRandomizer>::mutate_function"): "mutate",
            self.site(0x4ED670, "::MathFunction>::new"): "parse",
        }
        # Only outer calls from the generation loop. Nested simplification
        # and the parser's own calls must not open a new observation.
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        # A level-zero return can precede the generation blocks in address order.
        image = Elf(self.sym.path if self.sym else REF_DIR / "game/libgraphwarrust.so")
        check(sha256(image.data).hexdigest() == (self.sym.sha if self.sym else SHA256))
        entry, limit = image.func_of(start)
        check(entry == start, ("search FDE", hex(start), entry, limit))
        for ins in cs.disasm(self.rd(start, limit - start), start):
            if ins.mnemonic != "call":
                continue
            arg = ins.operands[0]
            end = ins.address + ins.size
            if arg.type == X86_OP_IMM:
                target = arg.imm
            elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
                target = self.rq(end + arg.mem.disp)
            else:
                continue
            if target in names:
                self.trace(
                    ins.address, lambda u, pc, op=names[target]: self.before(u, pc, op)
                )
                self.trace(end, self.after)

    def before(self, u, pc, op):
        self.tick += 1
        check(self.call is None, "nested candidate observation")
        self.output = u.reg_read(DI)
        if op == "simplify":
            self.forms.append({})
        r = self.forms[-1]
        check(op not in r and len(self.forms) == self.completed + 1)
        if op == "parse":
            s = u.reg_read(SI)
            check(self.rq(s + 16) == 1 and self.rd(self.rq(s + 8), 1) == b"0")
        if op == "mutate":
            arg = u.reg_read(DX)
            r["input"] = self.rq(arg + 8)
            check(self.decode(arg) == r["simplify"]["tokens"])
        self.call = r[op] = dict(pc=pc, enter=self.tick)

    def after(self, u, pc):
        self.tick += 1
        check(self.call is not None, "candidate return without entry")
        p = self.output
        owner = self.rq(p + 8)
        check(
            owner in self.blocks
            and owner not in self.released
            and self.sizes[owner] == self.rq(p) * 16
        )
        self.call.update(ptr=owner, tokens=self.decode(p), end=self.tick)
        self.call = None

    def candidate(self, k, n, previous):
        r = self.forms[k]
        simple = r["simplify"]
        p = simple["ptr"]
        count = 2 * n + 1
        check(simple["tokens"] == [3] * n + [0] * (n + 1))
        check(("mutate" in r) == bool(k))
        count += 2 * k
        check(("parse" in r) == (count > 5))
        # The score argument is copied from the candidate. Offset insertion
        # may reallocate the temporary vector before score_function.
        coarse, temp, _, completed = self.samples[k]
        base = self._growth_blocks(temp)[0]
        candidate, prepared, _ = self.clones[base]
        tmp_drop, pc = self.released[temp]
        check(prepared < coarse < completed < tmp_drop)
        if k:
            q = r["input"]
            raw = r["mutate"]["ptr"]
            check(len(r["mutate"]["tokens"]) == count)
            if previous and n == 2:
                # Five tokens already have eight slots in the simplified vector.
                check(raw == q and self.blocks[q].size == 8 * 16)
            else:
                check(self.blocks[raw].old == q)
                check(self.blocks[raw].size == 2 * self.blocks[q].size)
                check(r["mutate"]["enter"] < self.released[q][0] < r["mutate"]["end"])
        elif "parse" in r:
            # Unique allocation discarded between parser return and score copy.
            [q] = [
                a
                for a, (t, _) in self.released.items()
                if r["parse"]["end"] < t < prepared
            ]
            raw = q
        else:
            raw = q = candidate
        if previous:
            check(q == p, "previous library did not move the simplified Vec")
            clone = "-"
        else:
            check(q in self.clones, "candidate directly reuses simplification")
            src, copied, caller = self.clones[q]
            limit = r.get("mutate", r.get("parse"))
            check(
                q != p and src == p and self.blocks[q].size == 16 * (2 * n + 1),
                "missing independent clone",
            )
            check(simple["end"] < copied < (limit["enter"] if limit else prepared))
            clone = hex(caller)
        reset = "-"
        if count > 5:
            f = r["parse"]
            check(f["tokens"] == ["0000000000000000"] and candidate == f["ptr"])
            free, caller = self.released[raw]
            check(
                f["end"] < free < self.blocks[base].index, "not parse/release/prepare"
            )
            if k:
                check(r["mutate"]["end"] < f["enter"])
            reset = f"{f['pc']:#x}/{caller:#x}"
        else:
            check(candidate == raw)
        if not previous:
            limit = self.roots[1][0] if not k else self.released[self.roots[0][1]][0]
            check(
                tmp_drop < self.released[p][0] < limit,
                "simplified not retained through score teardown",
            )
        _, site = self.released.get(p, (None, None))
        drop = hex(site) if site else "retained"
        capacity = f"{self.blocks[q].size // 16}->{self.blocks[raw].size // 16}"
        return (
            f"{count}:copy={clone} slots={capacity} reset/free={reset} "
            f"prepared={pc:#x} simplified={drop}"
        )


class Original(Observe, Reference):
    pass


class Player(Observe, Current):
    pass


def trial(sym, n, previous):
    vm = Player(sym) if sym else Original()
    case = Case("prefix", 0, 2, slots=1, per=2, parent=((3, 0.0),) * n + X * (n + 1))
    vm.setup(case)
    vm.prior = vm.rq(vm.rq(vm.job + 48) + 8)
    try:
        vm.execute()
    except AtSend:
        check(vm.sent is not None and len(vm.sent) == 1 and vm.return_ptr is None)
    else:
        raise AssertionError("missing send")
    check(vm.call is None)
    check(vm.times == list(case.schedule), ("timer", vm.times, case.schedule))
    check(
        len(vm.roots) == len(vm.forms) == 2,
        ("outer candidates", len(vm.roots), len(vm.forms)),
    )
    check([x[0] for x in vm.scores] == [0.5, 0.5, 0.01])
    check(
        vm.roots[0][1] == vm.roots[1][1]
        and vm.chain(vm.roots[0][1]) == [vm.roots[0][1], vm.prior]
    )
    check(vm.words == 7, "unexpected controlled mutation cursor")
    print(" ".join(vm.candidate(k, n, previous) for k in (0, 1)), "words", vm.words)
    return vm.forms[1]["mutate"]["tokens"], vm.words, vm.scores, vm.sent


def suite(sym=None, previous=False):
    print(
        "previous" if previous else "player" if sym else "original",
        sym.sha if sym else SHA256,
    )
    values = []
    for n in (1, 2, 3):
        values.append(trial(sym, n, previous))
        gc.collect()
    return values


def main():
    images = comparison_images(__doc__)
    reference = suite()
    for path, previous in images.items():
        sym = resolve_bot(Symbols(path), REF_CLOCK, False)
        check(
            suite(sym, previous) == reference,
            "mutation, cursor, score or send mismatch",
        )
    controls = sum(images.values())
    print(
        f"PASS 3 original trials, {len(images) - controls} matching players "
        f"and {controls} direct-move controls"
    )


if __name__ == "__main__":
    main()
