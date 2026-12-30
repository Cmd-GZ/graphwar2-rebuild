"""Watch both RNG handles in the complete Android room opening and verify player builds."""

from argparse import ArgumentParser
from pathlib import Path
from struct import unpack
from subprocess import check_output

import capstone as cs
from unicorn import (
    UC_HOOK_MEM_READ,
    UC_MEM_READ,
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    arm64_const as a,
)
from itch_reference import require
from opening_history import AND, Elf64
from opening_player import Opening, CASES, compare, original, lines, TABLE
from pending_boundaries import methods
from pending_fire_history import loaded, Report, verify
from pending_state_history import variant_signature, measure
from rotation_layout import (
    KINDS,
    PROFILES,
    EXPANDED,
    check_product,
    compare_code,
    projection,
)


def getter_site(path):
    nm = check_output(["nm", "-SC", "--defined-only", path], text=True)
    [r] = [
        row.split(None, 3)
        for row in nm.splitlines()
        if row.endswith("rand::rngs::thread::thread_rng")
    ]
    pc, n = [int(z, 16) for z in r[:2]]
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    [site] = [
        op.address
        for op in md.disasm(Elf64(path).read(pc, n), pc)
        if op.mnemonic == "str" and op.op_str == "x8, [x0]"
    ]
    return site


class Sample(Opening):
    def __init__(self, path, syms, roster, site):
        super().__init__(path, syms, roster)
        self.events = []
        self.before = None
        self.after = None
        [tm] = [ptr for ptr, key in self.roles.items() if key == "TurnManager"]
        self.arc = self.m.rq(tm + 24)
        self.state = 0
        u = self.m.uc
        u.hook_add(UC_HOOK_CODE, self.entry, begin=site, end=site)
        u.hook_add(UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, self.visit)
        u.ctl_flush_tb()

    def rotation(self):
        capacity, data, n = unpack("<3Q", self.m.rd(self.arc + 24, 24))
        require(n <= capacity and n <= 32, "rotation length")
        return unpack("<" + "I" * n, self.m.rd(data, n * 4)) if n else ()

    def entry(self, u, pc, n, _):
        p = u.reg_read(a.UC_ARM64_REG_X0)
        require(
            self.state in (0, p)
            and self.m.rq(p) == 1
            and u.reg_read(a.UC_ARM64_REG_X8) == 2,
            "ThreadRng increment",
        )
        if self.state:
            require(self.before is None, "extra handle")
            self.before = self.rotation()
        self.state = p
        self.events.append(("get", self.m.rq(p + 272)))

    def visit(self, u, ty, p, n, v, _):
        state = self.state
        if not state or self.after is not None:
            return
        arc = self.arc
        if ty == UC_MEM_READ:
            if p == arc + 40:
                require(n == 8, "length width")
                self.events.append(("len", self.m.rq(p)))
            if state + 16 <= p < state + 272:
                require(n in (4, 8) and (p - state) % 4 == 0, "draw lanes")
                self.events.append(
                    (
                        "word",
                        (p - state - 16) // 4,
                        n,
                        int.from_bytes(self.m.rd(p, n), "little"),
                    )
                )
        elif p in (state, state + 272, arc + 16, arc + 40):
            label = {
                state: "rc",
                state + 272: "cursor",
                arc + 16: "lock",
                arc + 40: "size",
            }[p]
            require(n == (4 if label == "lock" else 8), "state width")
            self.events.append((label, v))
            if label == "lock" and not v:
                self.after = self.rotation()


# Words are from the original start_game at the entropy input in opening_player.
WORDS = (0x5E58BDD6, 0x243B48AD, 0x730FD5B7, 0xBE90F285, 0xE91692A8, 0x22E74991)


def sequence(n, kind):
    consumed = {0: 0, 1: 0, 2: 2, 4: 4}[n]
    raw = WORDS[consumed] | WORDS[consumed + 1] << 32
    shift = int((raw >> 11) * 2**-53 * n)
    seq = [("get", 64), ("rc", 2)]
    for i in range(consumed):
        seq.extend((("word", i, 4, WORDS[i]), ("cursor", i + 1)))
    seq.extend((("rc", 1), ("lock", 1), ("size", 0)))
    for i in range(n):
        seq.extend((("len", i), ("size", i + 1)))
    seq.extend((("get", consumed or 64), ("rc", 2)))
    draw = ("word", consumed, 8, raw)
    advance = ("cursor", consumed + 2)
    seq.extend((advance, draw) if consumed else (draw, advance))
    end = ("rc", 1)
    count = ("len", n)
    if kind in ("joined", "together"):
        seq.append(count)
    elif kind == "baseline":
        seq.extend((count, end))
        if shift:
            seq.append(count)
    else:
        seq.extend((end, count))
    for _ in range(shift):
        seq.extend((("size", n - 1), ("size", n)))
    if kind in ("joined", "together"):
        seq.append(end)
    seq.append(("lock", 0))
    return consumed + 2, shift, seq


def check_events(n, kind, active, before, after):
    consumed, shift, seq = sequence(n, kind)
    require(active == seq, ("handle, lock or draw", kind, n, active))
    require(
        before is not None
        and len(before) == n
        and sorted(before) == list(range(47, 47 + n)),
        "registrants",
    )
    require(after == before[shift:] + before[:shift], "shift direction or count")
    return consumed


def run(path, kind, reference):
    syms = methods(path or AND)[0]
    site = getter_site(path or AND)
    result = {}
    for case, roster in CASES.items():
        sample = Sample(path, syms, roster, site)
        current = sample.run()
        n = len(roster.teams)
        consumed = check_events(n, kind, sample.events, sample.before, sample.after)
        require(
            sample.m.rq(sample.state) == 1
            and sample.m.rq(sample.state + 272) == consumed,
            "final RNG state",
        )
        expected = reference[case]
        if path is None:
            require(expected == current, "watch changed opening")
        else:
            compare(
                "restricted" if kind in EXPANDED else "candidate", expected, current
            )
        result[case] = (sample.before, sample.after)
    print(kind, result, flush=True)
    return result


def libraries(profile, folder):
    require(profile in PROFILES, "unsupported profile")
    ext = ".dll" if profile == "win96" else ".so"
    files = {key: folder / (key + ext) for key in KINDS}
    require(all(p.is_file() for p in files.values()), "missing rotation build")
    return files


def state_signature(profile, kind):
    require(kind in KINDS and profile in PROFILES, "build role")
    normal = variant_signature(profile, "argument")
    if profile.startswith("arm") and kind in ("outline", "joined"):
        return (*normal[:4], "CPLRD", *normal[5:])
    return normal


def other_paths(path, profile, kind):
    # A call boundary that improves one body can move other memory accesses.
    fire = "preload" if profile.startswith("arm") else "inline"
    verify(Report(loaded(path)), fire, False)
    signature, _ = measure(loaded(path))
    require(signature == state_signature(profile, kind), ("set_state", kind, signature))
    print(profile, kind, fire, signature[4], flush=True)


def main():
    p = ArgumentParser(description=__doc__)
    cmd = p.add_mutually_exclusive_group(required=True)
    cmd.add_argument(
        "--check",
        action="store_true",
        help="Run the original Android openings with and without memory watches.",
    )
    cmd.add_argument(
        "--players",
        nargs=2,
        metavar=("PROFILE", "FOLDER"),
        help="Validate the libraries produced by rotation_build.sh.",
    )
    args = p.parse_args()
    if args.players:
        profile, d = args.players
        paths = libraries(profile, Path(d))
        for k, path in paths.items():
            check_product(path, profile, k)
            other_paths(path, profile, k)
        if profile == "arm96":
            compare_code(projection(AND), projection(paths["outline"]))
        if not profile.startswith("arm"):
            print(
                "Desktop products: offset slice, source references and pending experiments. No full opening."
            )
            return
    orig = original()
    require(
        lines(orig) == TABLE.read_text(encoding="ascii"), "opening_sequence.tsv differs"
    )
    results = run(None, "original", orig)
    if args.players:
        for k, path in paths.items():
            require(run(path, k, orig) == results, "player rotation")


if __name__ == "__main__":
    main()
