"""Trace get_alive_teams on pinned builds, with controlled module and getter returns.

Only substitute at verified calls. Execute the loop, RefCell operations, branching
and cleanup in the game library, including five paths that stop before panic.
"""

from collections import Counter
from itertools import product
from pathlib import Path
from struct import pack, unpack
import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm, x86_const as x
from desktop_history_vm import (
    BASE,
    LOOKUP,
    MASK,
    WEAK,
    Image,
    registers,
    target,
    local_image,
    images,
)
from ending_limit import query, ALIVE
from pending_state_history import G, SP, END, q, rq
from opening_history import AND
from itch_reference import require

LIFE = ("graphwar_life_manager", "GraphwarLifeManager")
TEAM = ("graphwar_team_manager", "GraphwarTeamManager")
METHODS = (
    LOOKUP,
    LOOKUP,
    LIFE + ("get_all_entities",),
    LIFE + ("get_alive",),
    TEAM + ("get_team",),
)
RC = {"L": BASE + 0x2000, "T": BASE + 0x3000}
ARC = {"L": BASE + 0x4000, "T": BASE + 0x5000}
SEED = BASE + 0x6000
BUFFER = BASE + 0x7000
ERROR_FILE = b"src/graphwar_game_state_manager.rs"
PINS = ((867, 105), (868, 105), (869, 64), (875, 46), (876, 50))


def load(path):
    return local_image(path, path == AND, owners=(ALIVE[:2], LIFE, TEAM))


class Probe:
    def __init__(self, img):
        self.img = img
        self.u = img.vm
        self.entry = query(img)
        self.pc, self.sp, self.ret, self.regs = registers(img)
        self.second = self.regs[1 if img.win or img.arm else 2]
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.sites = self.first(self.entry, 5)
        for expected, (_, _, dst) in zip(METHODS, self.sites, strict=True):
            require(
                img.names is None or dst in img.names[expected], (expected, hex(dst))
            )
        require(len({z[2] for z in self.sites}) == 5, "distinct calls")
        if isinstance(img, Image) and img.tag.startswith("l"):
            self.linux_lookups()
        self.by_pc = {p: (i, dst) for i, (p, _, dst) in enumerate(self.sites)}
        self.calls = {}
        self.marks = {}
        self.notes = {}
        self.kind = None
        self.u.mem_map(BASE, 0x20000)
        self.u.mem_write(G + 224, q(WEAK))
        for k, base in RC.items():
            self.u.hook_add(
                UC_HOOK_MEM_WRITE, self.update, k, begin=base, end=base + 23
            )
        self.u.hook_add(UC_HOOK_CODE, self.code)

    def linux_lookups(self):
        # Even stripped ELF files have full FDE ranges and Rust source locations.
        from addr_probe import Ctx
        from desktop_history import RUST, release_path, releases

        ctx = Ctx(release_path(releases()[self.img.tag], RUST))
        fde = dict(ctx.fde_ranges)
        for (_, _, dst), key, line in zip(
            self.sites, METHODS, (30, 30, 139, 114, 103), strict=True
        ):
            text = self.u.mem_read(dst, fde[dst])
            found = []
            for inst in self.md.disasm(text, dst):
                if (
                    inst.mnemonic != "lea"
                    or inst.operands[1].mem.base != cs.x86.X86_REG_RIP
                ):
                    continue
                slot = inst.address + inst.size + inst.disp
                if slot not in ctx.rel:
                    continue
                addr, n, row, col = unpack("<QQII", self.u.mem_read(slot, 24))
                if 0 < n < 100 and bytes(self.u.mem_read(addr, 4)) == b"src/":
                    found.append((bytes(self.u.mem_read(addr, n)), row, col))
            require(
                found
                == [(f"src/{key[0]}.rs".encode(), line, 28 if key == LOOKUP else 26)],
                ("Linux source", key, found),
            )

    def first(self, pc, count):
        ops = self.md.disasm(self.u.mem_read(pc, 1024), pc)
        calls = []
        for z in ops:
            if z.mnemonic in ("bl", "call"):
                if z.operands[0].type == cs.CS_OP_REG:
                    [dst] = self.img.names[METHODS[len(calls)]]
                else:
                    dst = target(self.u, z)
                calls.append((z.address, z.address + z.size, dst))
                if len(calls) == count:
                    return calls
            require(z.mnemonic != "ret", ("missing calls", hex(pc), count))
        raise ValueError(hex(pc))

    def update(self, u, t, p, n, v, k):
        v &= MASK
        require(n == 8, ("writer width", n))
        if self.fault == 3 and p == RC["L"] + 16 and v == MASK and not self.listed:
            self.listed = True
            self.mark("injected")
            return
        if p == RC[k]:
            require(v == 1 and rq(u, p) == 2, "Rc decrement")
            self.mark("drop" + k)
        else:
            prev = self.before[k]
            require(
                p == RC[k] + 16
                and (rq(u, p), v) in ((prev, prev + 1), (prev + 1, prev)),
                ("flag", k, v, rq(u, p), self.fault, self.trace),
            )
            label = ("+" if v > prev else "-") + k
            if k == "L" and not self.listed:
                label += "0"
            self.mark(label)
            if label == "-L0":
                self.listed = True

    def mark(self, name):
        pc = self.u.reg_read(self.pc)
        require(self.marks.setdefault(name, pc) == pc, ("multiple locations", name))
        self.trace.append(name)

    def code(self, u, p, n, _):
        if p not in self.calls:
            ins = next(self.md.disasm(u.mem_read(p, n), p))
            if ins.mnemonic not in ("call", "bl", "blr"):
                self.calls[p] = None
            elif ins.operands[0].type == cs.CS_OP_REG:
                reg = ins.reg_name(ins.operands[0].reg).upper()
                key = ("UC_ARM64_REG_" if self.img.arm else "UC_X86_REG_") + reg
                self.calls[p] = (0, getattr(arm if self.img.arm else x, key))
            else:
                self.calls[p] = (target(u, ins), None)
        op = self.calls[p]
        if op is None:
            return
        dst = op[0] or u.reg_read(op[1])
        a, b, c = (u.reg_read(r) for r in self.regs)
        if p in self.by_pc:
            i, known = self.by_pc[p]
            require(dst == known, (i, hex(dst), hex(known)))
            if i <= 1:
                self.mark("get" + ("T", "L")[i])
                require(a == G + 224 and rq(u, a) == WEAK, ("weak", hex(a)))
                key = ("T", "L")[i]
                if self.fault == i:
                    u.reg_write(self.ret, 0)
                else:
                    u.mem_write(RC[key], q(2))
                    u.reg_write(self.ret, RC[key])
            elif i == 2:
                self.mark("ids")
                if self.img.arm and a == RC["L"] + 24:
                    ptr = u.reg_read(arm.UC_ARM64_REG_X8)
                    kind = "manager-x8"
                else:
                    ptr = a
                    require(
                        b in (RC["L"] + 24, ARC["L"]), ("ids method", hex(a), hex(b))
                    )
                    kind = "manager" if b == RC["L"] + 24 else "data"
                require(self.kind in (None, kind), "ID argument")
                self.kind = kind
                require(SP - 2048 <= ptr <= SP - 24, "Vec storage")
                u.mem_write(ptr, q(self.cap, BUFFER, len(self.seq)))
                # Force the next loan to see an exclusive borrower on release.
                if self.fault == 3:
                    u.mem_write(RC["L"] + 16, q(0))
                if not self.img.arm:
                    u.reg_write(self.ret, ptr)
            else:
                key = "L" if i == 3 else "T"
                require(a == RC[key] + 24, ("getter receiver", hex(a)))
                idx = self.lookups
                if i == 3:
                    self.lookups += 1
                else:
                    idx -= 1
                require(
                    0 <= idx < len(self.seq) and b & 0xFFFFFFFF == IDS[idx],
                    ("id", idx, b & 0xFFFFFFFF),
                )
                ch = self.seq[idx]
                self.mark("life" if i == 3 else "team")
                if i == 3:
                    value = 2 if ch == "X" else int(ch.isupper())
                else:
                    require(ch in "ABN", "looked up missing or dead")
                    value = "ABN".index(ch)
                u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)
            return
        if (a, b, c) == (BUFFER, self.cap * 4, 4):
            self.mark("free")
            u.reg_write(self.pc, p + n)
            return
        if SP - 2048 <= a <= SP - 8 and rq(u, a) in RC.values():
            return
        require(
            self.fault is not None,
            ("unexpected call", hex(p), hex(dst), hex(a), hex(b), hex(c)),
        )
        base, size, line, col = unpack("<QQII", u.mem_read(a, 24))
        if isinstance(self.img, Image) and self.img.tag.startswith("m"):
            base &= (1 << 36) - 1
        require(
            size == len(ERROR_FILE) and bytes(u.mem_read(base, size)) == ERROR_FILE,
            ("panic Location", hex(a)),
        )
        self.notes[self.fault] = (p, dst, line, col)
        self.mark("fail" + str(self.fault))
        u.emu_stop()

    def run(self, seq, existing=0, fault=None):
        self.seq = seq
        self.cap = len(seq) + 2 if seq else 0
        self.listed = False
        self.lookups = 0
        self.fault = fault
        self.trace = []
        self.before = {"T": existing * 3, "L": existing * 2}
        u = self.u
        for k, base in RC.items():
            val = MASK if fault == {"T": 4, "L": 2}[k] else self.before[k]
            u.mem_write(base, q(1, 1, val))
            u.mem_write(base + 24 + (16 if k == "L" else 24), q(ARC[k]))
        u.mem_write(BUFFER, pack("<" + str(len(IDS)) + "I", *IDS))
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        u.reg_write(self.regs[0], G)
        u.emu_start(self.entry, END, count=30000)
        if fault is not None:
            require(
                fault in self.notes and u.reg_read(self.pc) == self.notes[fault][0],
                "wrong failure",
            )
        else:
            require(
                u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP,
                "did not return",
            )
            got = (u.reg_read(self.ret) & 255, u.reg_read(self.second) & 255)
            require(got == (int("A" in seq), int("B" in seq)), ("teams", seq, got))
            for k, base in RC.items():
                require(
                    bytes(u.mem_read(base, 24)) == q(1, 1, self.before[k]), "restore Rc"
                )
        return tuple(self.trace)


IDS = (0, 0xFFFFFFFF, 257, 65536, 3, 6, 0x80000000, 5, 123, 444)

CASES = tuple("".join(t) for n in range(3) for t in product("ABabNX", repeat=n)) + (
    "ABXNb",
    "BAaBA",
    "AbXNNB",
    "NABABb",
    "NBNNBBN",
    "XabXNAX",
    "ABbaABXNNB",
)
DATA = ("a60", "l53b", "l54", "l56", "w53a", "w53b", "w54", "w56", "w57")
FIELDS = "getT getL +L0 ids -L0 +L life +T team -T -L free dropL dropT".split()
TABLE = Path(__file__).resolve().parents[1] / "fixtures/survival_history.tsv"


def expected(seq):
    r = FIELDS[:5]
    for ch in seq:
        r.extend(("+L", "life"))
        if ch in "ABN":
            r.extend(("+T", "team", "-T"))
        r.append("-L")
    if seq:
        r.append("free")
    return tuple(r + ["dropL", "dropT"])


def expected_failure(index):
    prefix = FIELDS[: (1, 2, 2, 4, 7)[index]]
    if index == 3:
        prefix.append("injected")
    return tuple(prefix + [f"fail{index}"])


def check(probe, locations):
    counts = Counter()
    for scenario in CASES:
        for nonzero in (0, 1):
            seen = probe.run(scenario, nonzero)
            require(seen == expected(scenario), (scenario, seen))
            counts.update(seen)
    require(len(locations) == 5, "five diagnostics")
    for index, where in enumerate(locations):
        seen = probe.run("A", 0, index)
        require(seen == expected_failure(index), ("failure prefix", index, seen))
        require(
            probe.notes[index][2:] == where,
            ("location", probe.img.tag, index, probe.notes[index], where),
        )
    return counts


def pins(img):
    return [
        (line - 8 * int(isinstance(img, Image) and img.early), col)
        for line, col in PINS
    ]


def row(img):
    p = Probe(img)
    counts = check(p, pins(img))
    expected = "data" if img.tag in DATA else ("manager-x8" if img.arm else "manager")
    require(p.kind == expected, (img.tag, img.arch, p.kind))
    return p, counts


def scan():
    from csv import DictReader
    from ending_limit import TABLE as ENDING

    with ENDING.open(encoding="ascii") as f:
        keys = {
            (r["build"], r["arch"]): int(r["query_target"], 16)
            for r in DictReader(f, delimiter="\t")
        }
    cols = [
        "getT",
        "getL",
        "list_borrow",
        "ids",
        "list_release",
        "life_borrow",
        "life",
        "team_borrow",
        "team",
        "team_release",
        "life_release",
        "free",
        "dropL",
        "dropT",
        "lookup_team",
        "lookup_life",
        "list_ids",
        "get_alive",
        "get_team",
        "no_team",
        "no_life",
        "busy_ids",
        "busy_life",
        "busy_team",
    ]
    output = ["\t".join(["build", "arch", "get_alive_teams", "list_args", *cols])]
    totals = Counter()
    for img in all_images():
        p, counts = row(img)
        key = (img.tag, img.arch)
        require(keys.pop(key) == p.entry, ("query entry", key))
        pcs = (
            [p.marks[x] for x in FIELDS]
            + [r[-1] for r in p.sites]
            + [p.notes[i][0] for i in range(5)]
        )
        require(len(cols) == len(pcs), "scan fields")
        output.append("\t".join([*key, hex(p.entry), p.kind, *map(hex, pcs)]))
        totals.update(counts)
    require(
        not keys
        and len(output) == 42
        and totals["ids"] == 4100
        and totals["life"] == 10168
        and totals["team"] == 5822,
        "survival coverage",
    )
    return "\n".join(output) + "\n", totals


def all_images():
    yield from images()
    yield load(AND)


def main():
    from argparse import ArgumentParser

    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    table, totals = scan()
    require(TABLE.read_text(encoding="ascii") == table, "survival_history.tsv differs")
    print(
        "41 images. Snapshots, life checks, team checks:",
        totals["ids"],
        totals["life"],
        totals["team"],
    )
    print("205 forced errors stop at the call. Lookup and getter returns supplied.")


if __name__ == "__main__":
    main()
