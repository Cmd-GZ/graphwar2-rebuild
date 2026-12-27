"""Check Windows normal samples in the supplied DLLs, without executing game code natively.

Use .reference/venv/bin/python -B with PYTHONPATH=re/tools. Exercise only
the first (fast) path of the sample function. At the pre-affine boundary
inspect a natural +0 and optionally inject a specified synthetic z-score.
"""

import argparse
from collections import Counter
import re
import struct

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const as x

from windows_machine import WindowsMachine, _require as check
from windows_pe_check import DEFAULT_DLL, load_dll
from win_names import PE


BASE = 0x180000000
MASK = (1 << 64) - 1
SIGN = 1 << 63
CWORD = SIGN + 1
SITES = ("adjust", "X", "Y", "scale", "replace", "length", "const", "count", "radius")
PAIRS = dict(
    zip(
        SITES,
        (
            (0.0, 10.2),
            (0.0, 10.2),
            (0.0, 10.2),
            (0.0, 1.0),
            (0.0, 10.2),
            (10.0, 5.0),
            (0.0, 10.2),
            (15.0, 7.0),
            (2.6, 1.6),
        ),
        strict=True,
    )
)
# Each old caller multiplies by sd then adds mean. The scale case has sd=1.
OLD_AFFINE = (
    (0x96790, 0x967C0),
    (0x97406, 0x97412),
    (0x976C9, 0x976D5),
    (None, 0x97642),
    (0x978D6, 0x978E2),
    (0x962D4, 0x962DC),
    (0x9645D, 0x96490),
    (0x1A3089, 0x1A3091),
    (0x1A319A, 0x1A319F),
)
AI = ("math_function", "FunctionRandomizer")
OBSTACLES = ("graphwar_obstacle_manager", "GraphwarObstacleManager")
INPUTS = {
    "2.0.60": dict(
        sha="ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
        methods=(0x2F580, 0x2FBA0, 0x30490, 0x104170),
        sites=(
            0x2F70A,
            0x2FD0C,
            0x2FFAA,
            0x2FF39,
            0x301A3,
            0x304F0,
            0x30647,
            0x1041F3,
            0x1042D1,
        ),
        releases=(
            0x2F717,
            0x2FD70,
            0x30008,
            0x2FF6F,
            0x301CD,
            0x304FE,
            0x30655,
            0x1041FD,
            0x1042DF,
        ),
        stores=(0x2F63F, 0x2FD5D, 0x2FFF5, 0x2FF63, 0x301C1, None, 0x30580, None, None),
        sample=0x49BA0,
        split=0x49E3B,
        getter=0x4AFC20,
        grow=0x1A3A80,
        clear=0x103CC0,
        add=0x103AC0,
        index=0x48180,
        wrappers=(),
    ),
    "early2026": dict(
        sha="05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
        methods=(0x965E0, 0x971C0, 0x96270, 0x1A3000),
        sites=(
            0x96787,
            0x973E3,
            0x976A6,
            0x9762C,
            0x978C4,
            0x962CA,
            0x96454,
            0x1A3084,
            0x1A3191,
        ),
        releases=(
            0x96799,
            0x97458,
            0x97715,
            0x9766A,
            0x19A0B3,
            0x962E9,
            0x96466,
            0x1A309E,
            0x1A31A9,
        ),
        stores=(0x966AF, 0x97445, 0x97702, 0x9765E, 0x978F2, None, 0x96380, None, None),
        sample=0x137710,
        split=0x1379AC,
        getter=0x484AA0,
        grow=0x77A20,
        clear=0x1A3340,
        add=0x1A34E0,
        index=None,
        wrappers=(0xACFFC, 0x137008),
    ),
}


def bits(v):
    return struct.unpack("<Q", struct.pack("<d", v))[0]


class Guest(WindowsMachine):
    def specimen(self):
        pe = load_dll(DEFAULT_DLL.with_name(f"graphwarrust-{self.version}.dll"), expect_sha=False)
        check(
            pe.sha256 == self.cfg["sha"] and pe.image_base == BASE,
            ("DLL", self.version),
        )
        return pe

    def __init__(self, version):
        self.version = version
        self.cfg = c = INPUTS[version]
        self.old = version == "early2026"
        super().__init__()
        self.calls = dict(zip(SITES, c["sites"], strict=True))
        a, f, r, o = c["methods"]
        self.adjust = self.method(AI, "adjust_tokens", a)
        self.fine = self.method(AI, "mutate_fine_tune", f)
        self.region = self.method(AI, "create_random_region", r)
        self.obstacles = self.method(OBSTACLES, "generate_obstacles", o)
        self.clear = self.method(OBSTACLES, "clear_obstacles", c["clear"])
        self.add = self.method(OBSTACLES, "add_obstacle", c["add"])
        self.skip_zero = False
        self.rng = self.alloc(512)
        self.wr(self.rng, struct.pack("<QQ", 1, 1))
        self.obj = self.alloc(1024)
        self.vec = self.alloc(24)
        self.out = self.alloc(24)
        self.buf = self.alloc(128)
        self.hook(BASE + c["getter"], self.open_rng)
        self.hook(BASE + c["grow"], self.grow)
        self.hook(self.clear, self.clear_circles)
        self.hook(self.add, self.add_circle)
        for label, pc in [("sample", c["sample"]), ("split", c["split"])]:
            self.uc.hook_add(UC_HOOK_CODE, self.observe, label, begin=BASE + pc, end=BASE + pc)
        self.static_check()
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.written,
            begin=self.HEAP,
            end=self.END + self.ARENA - 1,
        )
        (slot,) = [s for _, name, s in self.pe.imports() if name == "memmove"]
        pc = self.alloc(8)
        self.wq(BASE + slot, pc)
        self.hook(pc, self.move_tokens)

    def static_check(self):
        c = self.cfg
        for prefix, pc in [
            ("_ZN4rand4rngs6thread10thread_rng17h", c["getter"]),
            (
                "_ZN72_$LT$rand..rngs..thread..ThreadRng$u20$as$u20$core..default..Default$GT$7default17h",
                c["getter"],
            ),
            ("_ZN5alloc7raw_vec19RawVec$LT$T$C$A$GT$8grow_one17h", c["grow"]),
            (
                "_ZN113_$LT$rand_distr..normal..StandardNormal$u20$as"
                if self.old
                else "_ZN112_$LT$rand_distr..normal..Normal$LT$F$GT$$u20$as",
                c["sample"],
            ),
        ]:
            check(any(n.startswith(prefix) for n in self.text[BASE + pc]), (prefix, pc))
        sample_symbols = {
            (pc - BASE, n)
            for pc, names in self.text.items()
            for n in names
            if "rand_distr..normal.." in n and "6sample17h" in n
        }
        check(
            {pc for pc, n in sample_symbols} == ({0x137000, 0x137710} if self.old else {0x49BA0}),
            "sample symbols",
        )
        if not self.old:
            check(
                any(n.startswith("_ZN4rand6random17h") for n in self.text[BASE + c["index"]]),
                "leaf index",
            )
        if self.old:
            check(
                any("normal..Normal$LT$F$GT$" in n for n in self.text[BASE + 0x137000]),
                "Normal wrapper",
            )
            check(
                any(n.startswith("_ZN4rand3rng3Rng6sample") for n in self.text[BASE + 0xACFF0]),
                "Rng::sample wrapper",
            )
        m = PE(self.pe.path)
        sec = m.sec(".text")
        raw = self.pe.read(sec["vaddr"], sec["rawsize"])
        dest = c["sample"]
        refs = set()
        wrapper_refs = []
        for h in re.finditer(rb"[\xe8\xe9]", raw[:-4]):
            i = h.start()
            start = sec["vaddr"] + i
            target = start + 5 + struct.unpack_from("<i", raw, i + 1)[0]
            if self.old and target in (0xACFF0, 0x137000):
                wrapper_refs.append((start, target))
            if target == dest:
                refs.add(start)
        check(not wrapper_refs, ("early wrapper direct edges", wrapper_refs))
        check(refs == set(c["sites"] + c["wrappers"]), ("direct edges", refs))
        frames = dict(m.pdata_funcs())
        md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        md.detail = True
        owners = list(c["methods"]) + [c["sample"]] + ([0xACFF0, 0x137000] if self.old else [])
        code = {i.address: i for a in owners for i in md.disasm(self.pe.read(a, frames[a] - a), a)}
        for call in refs:
            check(
                call in code and (code[call].mnemonic, code[call].op_str) == ("call", hex(dest)),
                ("opcode", call),
            )
        if self.old:
            check(
                any(n.startswith("_ZN68_$LT$alloc..rc..Rc") for n in self.text[BASE + 0x19A0B0]),
                "Rc::drop",
            )
            check(code[0x978FE].op_str == "0x19a0b0", "Rc::drop edge")
            check(
                code[0x13700D].mnemonic == "mulsd" and code[0x137012].mnemonic == "addsd",
                "wrapper",
            )
        self.affine = dict(
            zip(
                SITES,
                OLD_AFFINE if self.old else [(0x49E3B, 0x49E40)] * len(SITES),
                strict=True,
            )
        )
        for mul, add in sorted(set(self.affine.values()), key=lambda pair: pair[1]):
            check(
                code[add].mnemonic == "addsd" and (not mul or code[mul].mnemonic == "mulsd"),
                ("affine", mul, add),
            )
            # Register after the z hook. Inspect actual runtime operands and sign of zero.
            for pc in [mul, add]:
                if pc:
                    self.uc.hook_add(UC_HOOK_CODE, self.op, code[pc], begin=BASE + pc, end=BASE + pc)
            pc = add + code[add].size
            self.uc.hook_add(UC_HOOK_CODE, self.after, code[add], begin=BASE + pc, end=BASE + pc)
        print(
            self.version,
            "COFF",
            hex(dest),
            len(c["sites"]),
            "game sites",
            len(c["wrappers"]),
            "other direct calls",
        )

    def op(self, u, pc, size, ins):
        name = self.seen[-1]
        mul, add = self.affine[name]
        mean, sd = PAIRS[name]

        def operand(o):
            if o.type == cs.x86.X86_OP_REG:
                return u.reg_read(getattr(x, "UC_X86_REG_" + ins.reg_name(o.reg).upper())) & MASK
            check(o.type == cs.x86.X86_OP_MEM and not o.mem.index, "operand")
            base = (
                pc + size
                if o.mem.base == cs.x86.X86_REG_RIP
                else u.reg_read(getattr(x, "UC_X86_REG_" + ins.reg_name(o.mem.base).upper()))
            )
            return self.rq(base + o.mem.disp)

        vals = [operand(o) for o in ins.operands]
        if pc - BASE == mul:
            check(
                sorted(vals) == sorted((bits(sd), bits(self.score))),
                ("mul", name, vals),
            )
        else:
            check(
                pc - BASE == add and sorted(vals) == sorted((bits(mean), bits(self.score * sd))),
                ("add", name, vals),
            )
        # Two old additions land after the release. All other affines finish before it.
        after_drop = self.old and pc - BASE == add and name in ("adjust", "const")
        check(self.rq(self.rng) == (1 if after_drop else 2), ("affine RC", name, pc))
        self.trail.append((ins.mnemonic, pc - BASE))

    def after(self, u, pc, size, ins):
        name = self.seen[-1]
        mean, sd = PAIRS[name]
        reg = getattr(x, "UC_X86_REG_" + ins.reg_name(ins.operands[0].reg).upper())
        check(u.reg_read(reg) & MASK == bits(self.score * sd + mean), ("sum", name))
        self.sums.append(name)
        if self.skip_zero:
            check(name == "replace" and mean == 0, "control")
            # Control only. Feed the caller the signed product, with no +0.
            u.reg_write(reg, (u.reg_read(reg) & ~MASK) | bits(self.score * sd))

    def pc(self):
        return self.uc.reg_read(x.UC_X86_REG_RIP) - BASE

    def callsite(self):
        return self.rq(self.uc.reg_read(x.UC_X86_REG_RSP)) - BASE - 5

    def open_rng(self, *_):
        check(self.rq(self.rng) == 1, ("not released", self.trail))
        self.wq(self.rng, 2)
        self.wq(self.rng + 0x110, 0)
        self.wr(self.rng + 0x10, struct.pack("<Q", self.words.pop(0)) + bytes(248))
        self.trail.append(("open", self.callsite()))
        return self.rng

    def move_tokens(self, dst, src, size, _):
        check(
            dst == self.buf + 16 and src == self.buf and size in (16, 32),
            ("move", dst, src, size),
        )
        check(self.rq(self.rng) == (2 if size == 16 else 1), ("move rc", size))
        self.trail.append(("move", self.callsite()))
        self.wr(dst, self.rd(src, size))
        return dst

    def grow(self, ptr, *_):
        if self.mode == "region":
            check(self.rq(ptr) == 0 and self.rq(self.rng) == 1, "region grow")
        else:
            check(
                self.tight and self.mode in ("X", "Y") and self.rq(ptr) == 1 and self.rq(self.rng) == 2,
                "insert grow",
            )
        self.trail.append(("grow", self.callsite()))
        self.wq(ptr, 8)
        self.wq(ptr + 8, self.buf)

    def clear_circles(self, ptr, *_):
        check(ptr == self.obj and not self.trail, "clear")
        self.trail.append(("clear", self.callsite()))

    def add_circle(self, ptr, pos, *_):
        check(ptr == self.obj and self.rq(self.rng) == 1, "circle")
        self.circles.append((self.rd(pos, 16), self.uc.reg_read(x.UC_X86_REG_XMM2) & MASK))
        self.trail.append(("circle", self.callsite()))

    def observe(self, u, pc, size, label):
        if label == "sample":
            name = self.ids[len(self.seen)]
            site = self.callsite()
            check(site == self.calls[name], (name, hex(site), hex(self.calls[name])))
            check(
                self.rq(u.reg_read(x.UC_X86_REG_RDX)) == self.rng and self.rq(self.rng) == 2,
                "handle",
            )
            if not self.old:
                check(
                    self.rd(u.reg_read(x.UC_X86_REG_RCX), 16) == struct.pack("<dd", *PAIRS[name]),
                    ("pair", name),
                )
            self.seen.append(name)
            self.trail.append((name, site))
            return
        actual = u.reg_read(x.UC_X86_REG_XMM6) & MASK
        if self.z is None:
            self.z = struct.unpack("<d", struct.pack("<Q", actual))[0]
            check(-1 < self.z < 0, "expected natural negative score")
        else:
            check(actual == 0, "expected +0")
        check(
            self.rq(self.rng + 0x110) == 2 and self.rq(self.rng) == 2,
            "expected one 64-bit sample word",
        )
        name = self.seen[-1]
        if not self.old:
            check(
                self.rd(u.reg_read(x.UC_X86_REG_RAX), 16) == struct.pack("<dd", *PAIRS[name]),
                ("affine", name),
            )
        z = {"length": -1.75, "count": -2.0}.get(name, self.z)
        self.score = z
        self.trail.append(("z", pc - BASE))
        if actual != bits(z):
            u.reg_write(x.UC_X86_REG_XMM6, (u.reg_read(x.UC_X86_REG_XMM6) & ~MASK) | bits(z))

    def written(self, u, access, ptr, size, value, _):
        if ptr == self.rng:
            check(value == 1 and size == 8 and self.rq(ptr) == 2, ("release", value))
            self.trail.append(("release", self.pc()))
        if ptr == self.buf + 8:
            self.trail.append(("payload", self.pc()))
            self.stores.append((size, value & MASK, self.rq(self.rng)))

    def execute(self, mode, z, ids, plan, tok, tight=False):
        self.mode = mode
        self.tight = tight
        self.sums = []
        self.ids = ids
        self.words = list(plan)
        self.z = z
        self.trail = []
        self.stores = []
        self.seen = []
        self.circles = []
        self.wr(
            self.vec,
            struct.pack("<QQQ", 1 if tight else 8, self.buf, int(tok is not None)),
        )
        self.wr(self.buf, struct.pack("<QQ", tok or 0, bits(3.0)) + bytes(112))
        self.wr(self.out, bytes(24))
        if mode == "adjust":
            fn, args = self.adjust, (self.out, 0, self.vec)
        elif mode == "region":
            fn, args = self.region, (self.out, 0)
        elif mode == "obstacles":
            fn, args = self.obstacles, (self.obj, 0)
        else:
            fn, args = self.fine, (self.out, self.vec)
        try:
            self.invoke(fn, *args)
        except BaseException:
            print("error", self.version, mode, hex(self.pc()), self.trail, self.stores)
            raise
        check(not self.words and self.seen == ids, (self.words, self.seen, self.trail))
        events = Counter(x for x, _ in self.trail)
        if mode in ("X", "Y"):
            check(
                events["move"] == 2 and events["grow"] == int(tight),
                ("two insertions", self.trail),
            )
        check(self.sums == ids, ("affine missing", self.sums, ids))
        for name in ids:
            i = SITES.index(name)
            start = self.trail.index((name, self.calls[name]))
            end = next(k for k in range(start + 1, len(self.trail)) if self.trail[k][0] == "release")
            check(
                self.trail[start - 1][0] == "open" and self.trail[end][1] == self.cfg["releases"][i],
                ("order", name, self.trail),
            )
            store = self.cfg["stores"][i]
            if store is not None:
                at = self.trail.index(("payload", store))
                check(
                    start < at and (at < end) == (mode not in ("adjust", "region")),
                    ("lifetime", self.trail),
                )
                if mode in ("X", "Y"):
                    check(
                        [k for k, pc in self.trail[start:at] if k in ("grow", "move")]
                        == (["grow", "move"] if tight else ["move"]),
                        "insert",
                    )
            if mode == "obstacles":
                check(
                    self.trail[-1][0] == "circle" and end < len(self.trail) - 1,
                    "obstacle order",
                )
        check(events["z"] == len(ids) and self.rq(self.rng) == 1, ("end", self.trail))
        check(events["open"] == events["release"] == len(plan), ("RC", self.trail))
        if mode == "obstacles":
            (got,) = self.circles
            expected = (bytes(16), bits(max(0.8, 2.6 + 1.6 * z)))
            check(got == expected, ("obstacle", got, expected, self.trail))
            return got[1]
        cap, p, n = struct.unpack("<QQQ", self.rd(self.out, 24))
        check(cap == 8 and p == self.buf and n in (1, 3), ("header", cap, p, n))
        items = list(struct.iter_unpack("<QQ", self.rd(p, 16 * n)))
        tags = [t for t, v in items]
        check(tags == ([3, 17, tok] if tok in (0, 1) else [17]), ("tags", mode, tags))
        (val,) = [v for t, v in items if t == 17]
        expected = bits(3.0 * (1.0 + self.z)) if mode == "scale" else bits(0.0 + 10.2 * self.z)
        check(val == expected, ("result", mode, hex(val), hex(expected)))
        check(
            self.stores == [(8, expected, 1 if mode in ("adjust", "region") else 2)],
            ("payload", mode, self.stores, self.trail),
        )
        return val


def run(version):
    g = Guest(version)
    prefix = [0]
    stream = [
        ("adjust", ["adjust"], [0, CWORD], None),
        ("X", ["X"], prefix + [CWORD, 0], 0),
        ("Y", ["Y"], prefix + [CWORD, 0], 1),
        ("scale", ["scale"], prefix + [0, CWORD], 17),
        ("replace", ["replace"], prefix + [1 << 31, CWORD], 17),
        ("region", ["length", "const"], [CWORD, 0, CWORD], None),
        ("obstacles", ["count", "radius"], [CWORD, CWORD, SIGN, SIGN], None),
    ]
    out = []
    for z in [0.0, -0.0, -0.25]:
        for label, ids, plan, tok in stream:
            val = g.execute(label, z, ids, plan, tok)
            out.append(val)
            if bits(z) == SIGN:
                print(
                    version,
                    label,
                    f"{val:016x}",
                    " ".join(f"{k}@{pc:x}" for k, pc in g.trail),
                )
    for label, ids, plan, tok in stream[1:3]:
        out.append(g.execute(label, -0.0, ids, plan, tok, tight=True))
        print(version, "tight", label, " ".join(f"{k}@{pc:x}" for k, pc in g.trail))
    label, ids, plan, tok = stream[4]
    natural = g.execute(label, None, ids, plan[:-1] + [0x6000000000000001], tok)
    check(
        (bits(g.score), natural) == (0xBFED3BB48209AD33, 0xC022A2DCAC7FC4D0),
        "natural sample",
    )
    out.append((bits(g.score), natural))
    print(
        version,
        "natural replace z",
        f"{bits(g.score):016x}",
        "value",
        f"{natural:016x}",
    )
    print(version, len(out), "calls OK")
    g.skip_zero = True
    for z in (0.0, -0.25):
        g.execute(label, z, ids, plan, tok)
    try:
        g.execute(label, -0.0, ids, plan, tok)
    except AssertionError as exc:
        check(
            exc.args == (("result", "replace", hex(SIGN), "0x0"),),
            ("unexpected control", exc),
        )
        print(version, "omitted +0 detected by -0 only")
    else:
        raise AssertionError("control survived")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("the upstream Windows probes require assertions")
    check(run("2.0.60") == run("early2026"), "different return fields")
