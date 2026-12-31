"""Trace the signed PCM interpolator, starting at its empty-wave guard.

Synthetic waves only. Supply the incoming phase, length and preloaded
registers. Execute through the final floating-point add; substitute signed
remainder for an external fmodf, without running the engine or sound device.
The cold bounds exit is inspected separately; no invalid index is used.
"""

import gc
import math
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from itertools import chain
from pathlib import Path
from struct import pack, unpack
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP

import capstone as cs
from desktop_history_vm import (
    BASE,
    MASK,
    Image,
    images,
    local_image,
    registers,
    source_locations,
    source_references,
)
from itch_reference import require
from opening_history import AND
from pending_state_history import check_platform, check_producer
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as arm, x86_const as x


OWNER = ("graphwar_audio_control", "GraphwarAudioControl")
FILE = b"src/graphwar_audio_control.rs"
KEY = (*OWNER, "process")
PROFILES = ("linux99", "linux96v0", "linux96", "win96", "arm99", "arm96")
DATA = BASE + 0x1000
META = BASE + 0x2000
STACK = BASE + 0x6000
ALL = {
    "earliest": (
        (168, 19),
        (173, 45),
        (243, 41),
        (245, 71),
        (253, 99),
        (267, 23),
        (326, 18),
        (349, 18),
        (360, 59),
        (392, 49),
        (395, 41),
        (410, 49),
        (413, 35),
        (425, 58),
        (428, 83),
        (438, 104),
        (472, 41),
    ),
    "later": (
        (170, 19),
        (245, 41),
        (247, 71),
        (255, 90),
        (269, 23),
        (328, 18),
        (351, 18),
        (362, 59),
        (394, 49),
        (397, 41),
        (412, 49),
        (415, 35),
        (427, 58),
        (430, 83),
        (440, 104),
        (474, 41),
    ),
    "baseline": (
        (178, 15),
        (182, 28),
        (275, 74),
        (372, 33),
        (373, 57),
        (384, 18),
        (393, 44),
        (428, 13),
        (459, 13),
        (475, 38),
        (533, 39),
        (535, 31),
        (542, 39),
        (544, 23),
        (551, 44),
        (555, 63),
        (562, 27),
    ),
}
ALL["early"] = tuple((253, 90) if p == (253, 99) else p for p in ALL["earliest"])
ALL["candidate"] = tuple(p for p in ALL["baseline"] if p != (182, 28))


def revision(img):
    return (
        "earliest"
        if isinstance(img, Image) and int(img.tag[1:3]) < 50
        else "early"
        if isinstance(img, Image) and img.early
        else "later"
    )


def locate(img, keys):
    ls = source_locations(img, {FILE: 0})[0]
    require(tuple(sorted(ls)) == keys, (img.tag, "diagnostics", sorted(ls)))
    entry = None
    if isinstance(img, Image) and img.tag.startswith("l"):
        refs, sizes = source_references(img.tag, FILE)
        (entry,) = [p for p, group in refs.items() if keys[0] in group]
        require(entry in sizes and keys[0] in refs[entry], "Linux owner")
    if img.names is not None:
        (named,) = img.names[KEY]
        require(entry in (None, named), "symbol and diagnostic owner")
        entry = named
    require(entry, "no audio owner")
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if img.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    code = list(md.disasm(bytes(img.vm.mem_read(entry, 0x1C00)), entry))
    return entry, code, ls


def fp(z):
    return unpack("<f", pack("<f", z))[0]


def bits(z):
    return unpack("<I", pack("<f", z))[0]


def expected(pcm, phase):
    index = max(0, min(int(phase), MASK)) % len(pcm)
    indices = index, 0 if index == len(pcm) - 1 else index + 1
    a, b = (fp(pcm[j] / 32767.0) for j in indices)
    t = math.fmod(phase, 1.0)
    return indices, bits(fp(fp(1.0 - t) * a) + fp(t * b))


def reg(img, name):
    if img.arm:
        return getattr(arm, "UC_ARM64_REG_" + name.upper())
    return getattr(x, "UC_X86_REG_" + name.upper())


def scalar(img, op, n):
    return reg(img, op.reg_name(op.operands[n].reg))


def index_of(code, a, b):
    return next(i for i, op in enumerate(code) if i >= a and op.mnemonic in b)


def shape(rev, checked, plus, eq, fraction):
    require(checked == (rev in ("earliest", "early", "baseline")), "second-index guard")
    require(plus == (rev != "baseline"), "final positive zero")
    require(eq, "fold condition")
    if rev in ("earliest", "early"):
        require(fraction == 1, "early fraction order")
    if rev == "baseline" and fraction is not None:
        require(fraction == 0, "baseline fraction order")
    if rev == "later" and fraction is not None:
        require(fraction == 1, "release fraction order")


def controls():
    for rev, checked, plus, eq, fraction, detail in [
        ("later", True, True, True, 1, "second-index guard"),
        ("later", False, False, True, 1, "final positive zero"),
        ("later", False, True, False, 1, "fold condition"),
        ("later", False, True, True, 0, "release fraction order"),
        ("baseline", True, False, True, 1, "baseline fraction order"),
        ("early", True, True, True, None, "early fraction order"),
    ]:
        try:
            shape(rev, checked, plus, eq, fraction)
        except ValueError as err:
            require(err.args == (detail,), ("wrong rejection", err.args))
        else:
            raise ValueError(("undetected contrast", detail))
    print("Rejected six altered observations")


def start(img, code):
    div = index_of(code, 0, ("udiv", "div"))
    at = max(
        i
        for i, op in enumerate(code[:div])
        if op.mnemonic == ("cbz" if img.arm else "test")
    )
    require(0 < div - at < 40, "unexpected zero guard")
    term = index_of(code, div, ("addss", "fadd"))
    stop = term + 1
    # ARM may zero the next operand between the two additions.
    if code[stop].mnemonic == "xorps" or (
        img.arm and code[stop].mnemonic == "movi" and code[stop].operands[1].imm == 0
    ):
        stop += 1
    plus = code[stop].mnemonic in ("fadd", "addss")
    return at, div, term, stop if plus else term


class Probe:
    def __init__(self, img, rev):
        self.img, self.u, self.tag = img, img.vm, (img.tag, img.arch)
        self.pc, self.sp, _, self.args = registers(img)
        keys = ALL[rev]
        self.entry, code, ls = locate(img, keys)
        i, d, t, end = start(img, code)
        block = code[i : end + 1]
        self.first = code[i].address
        self.stop = code[end].address + code[end].size
        self.last = code[end].address
        self.output = scalar(img, code[end], 0)
        self.count = scalar(img, code[i], 0)
        self.phase = scalar(img, code[index_of(code, i, ("cvttss2si", "fcvtzu"))], 1)
        self.f0 = reg(img, "s0" if img.arm else "xmm0")
        self.f1 = reg(img, "s1" if img.arm else "xmm1")
        self.plus = end != t
        if self.plus:
            op = code[end]
            rhs = op.operands[1]
            if not img.arm and rhs.type == X86_OP_MEM:
                require(rhs.mem.base == X86_REG_RIP and not rhs.mem.index, self.tag)
                pos = op.address + op.size + rhs.mem.disp
                require(self.u.mem_read(pos, 4) == bytes(4), (self.tag, "zero literal"))
                self.zero_reg = None
            else:
                self.zero_reg = scalar(img, op, 2 if img.arm else 1)
            if img.arm:
                require(scalar(img, code[end], 1) == self.output, "accumulator")
        self.mod_site = ls[keys[0]]
        self.force_negative = False
        eq = [
            op
            for op in block
            if op.mnemonic.startswith(("cmov", "csel", "csinc"))
            and op.address >= code[d].address
        ]
        self.fold = len(eq) == 1 and (
            (img.arm and eq[0].op_str.endswith(", eq"))
            or eq[0].mnemonic in ("cmovne", "cmove")
        )
        self.calls = {
            op.address for op in block if op.mnemonic in ("call", "bl", "blr")
        }
        self.order = []
        self.u.mem_map(BASE, 0x10000)
        self.u.reg_write(self.sp, STACK)
        self.u.mem_write(META + 24, pack("<Q", DATA))
        self.u.mem_write(STACK - 0x1000, pack("<Q", DATA) * 1024)
        self.u.hook_add(UC_HOOK_MEM_READ, self.record, begin=DATA, end=DATA + 511)
        self.u.hook_add(UC_HOOK_CODE, self.watch)
        self.cold = set()
        self.bounds = []
        self.guard = code[i if img.arm else i + 1]
        require(self.guard.mnemonic in ("cbz", "je"), self.tag)
        for op in [self.guard] + [o for o in block if o.mnemonic in ("jae", "b.hs")]:
            dest = op.operands[-1].imm
            a = next(j for j, m in enumerate(code) if m.address == dest)
            cold = code[a : index_of(code, a, ("call", "bl", "blr")) + 1]
            require(len(cold) <= 8, "cold path")
            self.cold.add(cold[-1].address)
            if op is not self.guard:
                self.bounds.append(op.address)
                self.u.emu_start(dest, cold[-1].address, count=8)
                require(
                    self.u.reg_read(self.pc) == cold[-1].address
                    and self.u.reg_read(self.args[2]) == ls[keys[1]],
                    (self.tag, "wrong bounds diagnostic"),
                )
        require(len(self.bounds) <= 1, (self.tag, "bound", self.bounds))
        require(len(self.calls) <= 1, (self.tag, "calls", self.calls))
        self.setup(code, block, t, end)
        self.state = self.u.context_save()

    def setup(self, code, block, t, end):
        img = self.img
        u = self.u
        for j in range(32 if img.arm else 16):
            u.reg_write(reg(img, ("s" if img.arm else "xmm") + str(j)), bits(1))
        for n in (
            ["x" + str(j) for j in range(30)]
            if img.arm
            else ["rax", "rbx", "rcx", "rdx", "rdi", "rsi", "rbp"]
            + ["r" + str(j) for j in range(8, 16)]
        ):
            u.reg_write(reg(img, n), DATA)
        if not img.arm:
            u.reg_write(x.UC_X86_REG_RBP, STACK + 0x800)
        # Some compilers hoist the data pointer, others reload it from the Vec.
        for op in block:
            for o in op.operands:
                if (
                    o.type == cs.CS_OP_MEM
                    and o.mem.disp == 24
                    and op.reg_name(o.mem.base) not in ("rbp", "rsp", "sp", "rip")
                ):
                    u.reg_write(reg(img, op.reg_name(o.mem.base)), META)
        if img.arm:
            divs = [op for op in block if op.mnemonic == "fdiv"]
            require(len(divs) == 2, self.tag)
            if not img.tag.startswith("m") or not img.early:
                u.reg_write(scalar(img, divs[0], 2), bits(32767))
            if self.plus:
                r = code[end].reg_name(code[end].operands[2].reg)[1:]
                zeros = [
                    op
                    for op in code[:end]
                    if op.mnemonic == "movi"
                    and op.op_str.split(",")[0] in ("d" + r, "v" + r + ".2d")
                    and op.operands[1].imm == 0
                ]
                require(zeros, (self.tag, "no zero initializer", r))
                if zeros[-1].address < self.first:
                    u.emu_start(zeros[-1].address, zeros[-1].address + 4, count=1)
        else:
            comp = [op for op in block if op.mnemonic == "ucomiss"]
            require(len(comp) == 2, self.tag)
            for op, z in [
                (comp[0], 0),
                (comp[1], 0x5F7FFFFF),
                (next(op for op in block if op.mnemonic == "subss"), 0x5F000000),
            ]:
                if op.operands[1].type == cs.CS_OP_REG:
                    u.reg_write(scalar(img, op, 1), z)

    def record(self, vm, _, p, n, v, user):
        require(n == 2 and (p - DATA) % 2 == 0, (self.tag, p, n))
        self.order.append((p - DATA) // 2)

    def watch(self, vm, p, n, _):
        if p in self.cold:
            self.panic = (p, vm.reg_read(self.args[0]))
            vm.emu_stop()
        elif p in self.calls:
            require(
                vm.reg_read(self.f0) & 0xFFFFFFFF == bits(self.input)
                and vm.reg_read(self.f1) & 0xFFFFFFFF == bits(1),
                (self.tag, "fmodf args", self.input),
            )
            self.order.append("fraction")
            vm.reg_write(self.f0, bits(math.fmod(self.input, 1.0)))
            vm.reg_write(self.pc, p + n)
        elif p == self.last and self.plus:
            if self.zero_reg is not None:
                require(
                    vm.reg_read(self.zero_reg) & 0xFFFFFFFF == 0, (self.tag, "addend")
                )
            self.zero += 1
            if self.force_negative:
                vm.reg_write(self.output, 0x80000000)

    def run(self, wave, phase):
        vm = self.u
        vm.context_restore(self.state)
        vm.reg_write(self.count, len(wave))
        vm.reg_write(self.phase, bits(phase))
        vm.mem_write(DATA, pack("<" + "h" * len(wave), *wave))
        self.input = phase
        self.order = []
        self.panic = None
        self.zero = 0
        vm.emu_start(self.first, self.stop, count=130)
        if not wave:
            require(
                self.panic and self.panic[1] == self.mod_site and not self.order,
                (self.tag, "empty", self.panic),
            )
            return
        indices, want = expected(wave, phase)
        if self.force_negative:
            want = 0
        reads = [k for k in self.order if isinstance(k, int)]
        got = vm.reg_read(self.output) & 0xFFFFFFFF
        require(
            not self.panic
            and vm.reg_read(self.pc) == self.stop
            and self.zero == self.plus
            and (tuple(reads), got) == (indices, want),
            (
                self.tag,
                wave,
                phase,
                self.panic,
                hex(vm.reg_read(self.pc)),
                self.order,
                hex(got),
                indices,
                hex(want),
            ),
        )
        return self.order.index("fraction") if self.calls else None


PHASES = [
    -1.25,
    -0.25,
    -0.0,
    0.0,
    0.25,
    0.5,
    0.75,
    1.0,
    1.5,
    2.25,
    3.5,
    4.0,
    5.75,
    7.0,
    8.5,
    16777215.0,
    2.0**40,
    2.0**64,
]
WAVES = [
    [-32768],
    [0, 32767],
    [-32768, 32767, 0],
    [123, 0, -231, 1, -32768, 32767, 2727],
]


def check(img, rev):
    m = Probe(img, rev)
    m.run([], 1.0)
    result = {m.run(w, z) for w in WAVES for z in PHASES}
    (frac,) = result
    shape(rev, bool(m.bounds), m.plus, m.fold, frac)
    if m.plus:
        # Artificial accumulator input. This does not assert a reachable negative zero.
        m.force_negative = True
        m.run([1234], fp(0.25))
    print(
        img.tag,
        img.arch,
        rev,
        hex(m.entry),
        hex(m.first),
        hex(m.last),
        [hex(b) for b in m.bounds],
        "inline fraction" if frac is None else f"external fraction after {frac} reads",
        flush=True,
    )
    return rev, frac


def matrix(root, role, rev):
    digests = set()
    for name in PROFILES:
        path = root / name / (role + (".dll" if name == "win96" else ".so"))
        data = path.read_bytes()
        check_producer(name, data)
        img = local_image(path, owners=[OWNER])
        check_platform(img, name, path)
        img.tag = name
        digests.add(sha256(data).hexdigest())
        fraction = check(img, rev)[1]
        del img
        gc.collect()
        yield name, fraction
    require(len(digests) == len(PROFILES), "distinct player images")


def check_order(name, role, count):
    # Only the external call gives the probe a boundary for counting loads.
    if name.startswith("arm"):
        expected = None
    elif name == "linux99" or role in ("baseline", "direct"):
        expected = 0
    else:
        expected = 1
    require(count == expected, (name, role, "reads before fraction", count, expected))


def main():
    args = ArgumentParser(description=__doc__, allow_abbrev=False)
    args.add_argument("--check", required=True, action="store_true")
    args.add_argument("--negative", action="store_true")
    args.add_argument("--players", type=Path)
    args.add_argument("--previous", type=Path)
    args.add_argument(
        "--ordering", type=Path, help="five source variants of the post-wrap player"
    )
    opts = args.parse_args()
    require(__debug__, "no -O")
    if opts.negative:
        controls()
        for name, role, wrong in (
            ("linux96", "candidate", 0),
            ("linux96v0", "direct", 1),
            ("linux99", "candidate", 1),
            ("win96", "swapped", None),
            ("arm96", "candidate", 0),
        ):
            try:
                check_order(name, role, wrong)
            except ValueError:
                continue
            raise ValueError(("accepted wrong load order", name, role))
    seen = set()
    summary = Counter()
    for img in chain(images(), [local_image(AND, True, owners=[OWNER])]):
        require((img.tag, img.arch) not in seen, "duplicate reference")
        seen.add((img.tag, img.arch))
        summary[check(img, revision(img))] += 1
        del img
        gc.collect()
    print("References:", summary)
    require(
        len(seen) == 41
        and summary
        == Counter(
            {
                ("earliest", 1): 12,
                ("early", 1): 4,
                ("later", 1): 12,
                ("later", None): 13,
            }
        ),
        "release coverage",
    )
    require(len(WAVES) == 4 and len({bits(z) for z in PHASES}) == 18, "wave count")
    print(
        "Per image:",
        len(WAVES) * len(PHASES),
        "index and scalar cases, plus empty-wave stop",
    )
    if opts.ordering:
        for role in ("baseline", "swapped", "split", "direct", "candidate"):
            # Even the baseline of this later experiment has wrap and +0.
            results = dict(matrix(opts.ordering, role, "candidate"))
            require(tuple(results) == PROFILES, "PCM comparison matrix")
            for name, count in results.items():
                check_order(name, role, count)
            print(role, "reads before fraction, None for inline", results)
    if not opts.players and not opts.previous and not opts.ordering:
        print("Player probes NOT RUN")
    for rev, role, root in (
        ("baseline", "candidate", opts.previous),
        ("baseline", "baseline", opts.players),
        ("candidate", "candidate", opts.players),
    ):
        if not root:
            continue
        fractions = Counter(x for _, x in matrix(root, role, rev))
        if rev == "baseline":
            require(fractions == Counter({None: 2, 0: 4}), ("baseline", fractions))
        print(rev, "player read counts before fraction, None for inline", fractions)


if __name__ == "__main__":
    main()
