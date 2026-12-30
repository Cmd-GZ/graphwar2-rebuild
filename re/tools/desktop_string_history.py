#!/usr/bin/env python3
"""Exercise the game event dispatcher up to a string setter in each desktop image.

Only the lookup returns a synthetic Rc. No parsing, real network, or unwind.
"""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from desktop_history_vm import (
    BASE,
    EVENT,
    HIGH,
    LOOKUP,
    MANAGER,
    MASK,
    WEAK,
    images,
    registers,
    target,
)
from itch_reference import require
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

KEY = 0x8271AC55
A = (13, BASE + 0x600, 6)
B = (19, BASE + 0x800, 3)
FIELDS = {
    51: ("set_skin_graphics", 799),
    53: ("set_face_graphics", 807),
    55: ("set_hat_graphics", 815),
    60: ("set_name", 845),
}
TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_string_history.tsv"


class Dispatch:
    def __init__(self, image):
        self.image = image
        self.pc, self.sp, self.result, self.args = registers(image)
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if image.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.ops = {}
        m = image.vm
        m.mem_map(BASE, 0x20000)
        m.mem_write(A[1], b"ABCDEF")
        # Both buffers are initialized up to the longer length for the mixed-input case.
        m.mem_write(B[1], b"xyz123")
        self.hooks = [
            m.hook_add(UC_HOOK_CODE, self.step),
            m.hook_add(UC_HOOK_MEM_READ, self.read, begin=EVENT, end=EVENT + 71),
            m.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=MANAGER, end=MANAGER + 31),
        ]

    def swap(self, when):
        if self.when == when:
            require(not self.changed, "second change")
            self.image.vm.mem_write(EVENT + 8, pack("<4Q", *B, KEY ^ 1))
            self.changed = True

    def read(self, m, kind, p, n, value, _):
        off = p - EVENT
        require(n == (4 if off == 32 else 8), ("width", off, n))
        self.trace.append((off, m.reg_read(self.pc)))

    def write(self, m, kind, p, n, value, _):
        require(
            (p, n, value & MASK) == (MANAGER + 16, 8, MASK), ("borrow", p, n, value)
        )
        self.trace.append(("lock", m.reg_read(self.pc)))
        self.locked = True
        self.swap("lock")

    def step(self, m, pc, n, _):
        if self.case_pending:
            self.case_pending = False
            self.trace.append(("case", pc))
            self.swap("entry")
        # Change only between instructions. A paired load may produce two hooks.
        if self.when == "between" and not self.changed and self.trace:
            after = 16 if self.image.early or self.image.arm else 24
            field, source = self.trace[-1]
            if field == after and source != pc and (self.image.early or self.locked):
                self.swap("between")
        if pc not in self.ops:
            self.ops[pc] = next(self.md.disasm(bytes(m.mem_read(pc, n)), pc))
        ins = self.ops[pc]
        if ins.mnemonic in ("br", "jmp") and ins.operands[0].type == cs.CS_OP_REG:
            self.case_pending = True
        if ins.mnemonic not in ("call", "bl"):
            return
        dest = target(m, ins)
        a, b, c = map(m.reg_read, self.args)
        if not self.lookup:
            require(a == WEAK and dest, ("lookup", hex(a), hex(dest)))
            self.lookup = dest
            self.trace.append(("get", pc))
            self.swap("lookup")
            m.reg_write(self.result, MANAGER)
            m.reg_write(self.pc, pc + n)
            return
        self.target = dest
        self.trace.append(("busy" if self.busy else "set", pc))
        if self.busy:
            _, length, line, col = unpack("<QQII", m.mem_read(a, 24))
            require(
                length == len(b"src/graphwar_remote_event_handler.rs")
                and line == FIELDS[self.tag][1] - 2 * self.image.early
                and col == (22 if self.tag == 60 else 26),
                ("location", self.tag, length, line, col),
            )
            if self.tag == 60 and self.image.location is not None:
                require(a == self.image.location, "ELF location")
            self.passed = None
        else:
            require(
                a == MANAGER + 24
                and unpack("<Q", m.mem_read(MANAGER + 16, 8)) == (MASK,),
                "manager",
            )
            self.passed = (b & 0xFFFFFFFF, unpack("<3Q", m.mem_read(c, 24)))
        m.emu_stop()

    def run(self, tag, when=None, busy=False):
        m = self.image.vm
        self.lookup = self.target = 0
        self.busy = busy
        self.trace = []
        self.changed = self.case_pending = self.locked = False
        self.tag = tag
        self.when = when
        m.mem_write(EVENT, pack("<5Q", HIGH + tag, *A, KEY) + bytes(32))
        m.mem_write(MANAGER, pack("<4Q", 2, 1, int(busy), 0))
        m.reg_write(self.sp, BASE + 0x1F000 - (0 if self.image.arm else 8))
        for reg, value in zip(self.args, (EVENT, 0, WEAK), strict=True):
            m.reg_write(reg, value)
        m.emu_start(self.image.entry, 0, count=120)
        require(
            self.target and self.changed == (when is not None),
            ("incomplete", self.trace),
        )
        return self.trace, self.lookup, self.target, self.passed

    def close(self):
        for h in self.hooks:
            self.image.vm.hook_del(h)


def expected(image, when, busy):
    if image.early:
        fields = [8, 16, 24, 32, "get"]
    else:
        fields = [32, 8, 16, "get"]
    events = [0, "case", *fields]
    if busy:
        return [*events, "busy"], None
    events.append("lock")
    if not image.early:
        events.extend([8, 16, 24] if image.arm else [24, 8, 16])
    events.append("set")
    if when == "between":
        first, second = (A, B) if image.early or image.arm else (B, A)
        value = (*first[:2], second[2])
    else:
        value = B if when == "entry" or (when and not image.early) else A
    return events, (
        KEY ^ int(when == "entry" or when == "between" and image.early),
        value,
    )


def check_trace(image, when, busy, trace, passed):
    events, wanted = expected(image, when, busy)
    require([k for k, p in trace] == events, (image.tag, "reads", trace))
    require(passed == wanted, (image.tag, when, passed, wanted))


def route(d, tag):
    img = d.image
    canonical = None
    for when in (None, "entry", "lookup", "lock", "between"):
        trace, get, target, passed = d.run(tag, when)
        check_trace(img, when, False, trace, passed)
        if when == "between":
            # Either unmodified string would contradict the observed word order.
            for words in (A, B):
                try:
                    check_trace(img, when, False, trace, (passed[0], words))
                except ValueError:
                    continue
                raise ValueError((img.tag, tag, "accepted whole string"))
        if canonical is None:
            canonical = trace, get, target
        require(canonical == (trace, get, target), "unstable path")
    fail, other, panic, none = d.run(tag, "lookup", True)
    check_trace(img, "lookup", True, fail, none)
    require(
        other == get and fail[:-1] == trace[: len(fail) - 1] and target != panic,
        "conflict path",
    )
    if img.names:
        owner = (
            ("graphwar_name_manager", "GraphwarNameManager")
            if tag == 60
            else ("graphwar_graphics_manager", "GraphwarGraphicsManager")
        )
        require(
            get in img.names[LOOKUP]
            and {target} == set(img.names[(*owner, FIELDS[tag][0])]),
            (img.tag, tag, "symbol"),
        )
    return trace, get, target, fail[-1][1], panic


def lines():
    population = Counter()
    yield "build\tarch\trustc_path\tentry\tevent\tcase\tbefore8_16_24_32\tget_call\tlookup\tlock\tafter8_16_24\tset_call\tsetter\tbusy_call\tpanic"
    for img in images():
        pop = (img.early, img.arm)
        population[pop] += 1
        d = Dispatch(img)
        cases = set()
        setters = set()
        try:
            for tag in FIELDS:
                trace, get, setter, busy, panic = route(d, tag)
                keys = dict(trace)

                def addr(pc):
                    return f"{pc - img.base:x}"

                def offsets(part, fields):
                    loc = dict(part)
                    return "/".join(addr(loc[k]) if k in loc else "-" for k in fields)

                before = trace[: trace.index(("get", keys["get"]))]
                after = trace[trace.index(("lock", keys["lock"])) + 1 :]
                cases.add(keys["case"])
                setters.add(setter)
                yield "\t".join(
                    (
                        img.tag,
                        img.arch,
                        img.producer[:9],
                        addr(img.entry),
                        str(tag),
                        addr(keys["case"]),
                        offsets(before, (8, 16, 24, 32)),
                        addr(keys["get"]),
                        addr(get),
                        addr(keys["lock"]),
                        offsets(after, (8, 16, 24)),
                        addr(keys["set"]),
                        addr(setter),
                        addr(busy),
                        addr(panic),
                    )
                )
            require(len(cases) == len(setters) == 4, img.tag)
        finally:
            d.close()
    require(
        population
        == {(True, False): 13, (True, True): 3, (False, False): 18, (False, True): 6},
        population,
    )


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        p.error("run without -O")
    require(
        "\n".join(lines()) + "\n" == TABLE.read_text(encoding="ascii"),
        "string handoff observations differ",
    )
    print(
        "40 desktop slices, 160 string routes, 800 setter entries, 160 conflicts, 320 whole-string controls rejected"
    )


if __name__ == "__main__":
    main()
