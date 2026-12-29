"""Read-only image, edge and isolated-call checks shared by fde_dependencies."""

from bisect import bisect_right
from collections import Counter, defaultdict
from functools import cache
from hashlib import sha256
import re
import struct
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RIP as IP,
    UC_X86_REG_RSP as SP,
)

from acceptance import need, originals
from fde_interiors import method, run_task
from loc_xrefs import Elf
from macos_symbols import Mach, slices
from v3_gap_b6_backend_drop import EXPECTED_SHA256, parse_elf_eh_frame, parse_lsda

MD = Cs(CS_ARCH_X86, CS_MODE_64)
DETAIL = Cs(CS_ARCH_X86, CS_MODE_64)
DETAIL.detail = True
RIP = re.compile(r"\[rip ([+-]) (0x[0-9a-f]+|\d+)\]")
MEMCPY, COPY = 0x9BA638, 0xA00100


def slot(i):
    if m := RIP.search(i[3]):
        return i[0] + i[1] + int(m[1] + m[2], 0)


def direct(i):
    if (i[2] == "call" or i[2].startswith("j")) and i[3].startswith("0x"):
        return int(i[3], 16)


def reachable(code, pc):
    """Explicit branches with call fall-through. No path proof through indirect jumps."""
    seen, stack = set(), [pc]
    while stack:
        pc = stack.pop()
        if pc in seen or pc not in code:
            continue
        seen.add(pc)
        i = code[pc]
        if i[2].startswith("j") and direct(i) is not None:
            stack.append(direct(i))
        if i[2] not in ("ret", "jmp", "int3", "ud2"):
            stack.append(pc + i[1])
    return seen


class Audit:
    def __init__(self, root, linux, sizes, rows, chosen):
        ref = root / ".reference"
        originals(ref, linux, sizes)
        path = ref / "game/libgraphwarrust.so"
        self.elf = Elf(path)
        self.read = self.elf.read
        self.rel = self.elf.relative_relocs()
        s = self.elf.sec(".eh_frame")
        self.fdes = parse_elf_eh_frame(self.elf.data, s["offset"], s["size"], s["addr"])
        self.starts = sorted(self.fdes)
        need(
            len(self.fdes) == 13430
            and all(
                self.fdes[int(a, 16)][1] == int(a, 16) + n for a, n in sizes.items()
            ),
            "independent FDE parser",
        )
        reloc = subprocess.check_output(["readelf", "-Wr", str(path)], text=True)
        need(
            re.search(r"(?m)^0*9ba638\s+.*R_X86_64_GLOB_DAT.*memcpy@GLIBC_2.14", reloc),
            "copy slot",
        )
        self.edge(0x3C2BC0, 0x3C30C1, 0x3C2530, via=0x9BAC98)
        self.location(0x4ED670, 0x4EDF1F, "src/math_function.rs", 75, 10)
        self.negatives = 0
        self.reject(
            "edge", lambda: self.edge(0x3C2BC0, 0x3C30C1, 0x3C2530, via=0x9BAC90)
        )
        self.scan(rows, chosen)
        self.mac = Mach("x86_64", slices()["x86_64"], extra_crates=(b"_R",))
        need(
            sha256(self.mac.data).hexdigest() == EXPECTED_SHA256["macos_x64"],
            "Mac x86_64 digest",
        )
        # Mac table addresses are slice VAs. Verify the identity mapping before indexing __DATA.
        pos = 32
        for _ in range(struct.unpack_from("<I", self.mac.data, 16)[0]):
            cmd, width = struct.unpack_from("<II", self.mac.data, pos)
            if cmd == 0x19:
                va, size, off, n = struct.unpack_from("<4Q", self.mac.data, pos + 24)
                need(va == off and n <= size, "Mach segment mapping")
            pos += width
        self.names = defaultdict(set)
        for name, addrs in self.mac.names.items():
            for a in addrs:
                self.names[a].add(name)
        self.examples = {
            a: tuple(int(p, 16) for p in r["anchor"].split("/mac-x64:")[1].split("/"))
            for a, r in rows.items()
        }
        entries = {examples[0] for examples in self.examples.values()}
        uses = sum(len(examples) == 2 for examples in self.examples.values())
        need((len(entries), uses) == (106, 72), "Mac example counts")
        for m, *extra in self.examples.values():
            need(
                self.names[m] and not any("graphwarrust::" in n for n in self.names[m]),
                f"Mac {m:#x}",
            )
            for pc in extra:
                owner = self.mac.starts[bisect_right(self.mac.starts, pc) - 1]
                need(pc in self.body(owner, True), f"Mac use {pc:#x}")
        print(
            f"{len(entries)} distinct named Mac x86_64 entries, {uses} rows with an extra use site."
        )
        # The +24 method runs the closure. Only the table head is its destructor.
        method(self, {int(a, 16) for a in linux})
        run_task(path)

    def reject(self, prefix, test):
        try:
            test()
        except ValueError as exc:
            need(str(exc).startswith(prefix), f"wrong rejection for {prefix}: {exc}")
            self.negatives += 1
            return
        raise ValueError(f"negative control accepted: {prefix}")

    def fde_extent(self, pc):
        a, b, _ = self.fdes[self.starts[bisect_right(self.starts, pc) - 1]]
        if a <= pc < b:
            return a, b

    def raw(self, a, mac=False):
        return self.mac.span(a) if mac else self.read(a, self.fdes[a][1] - a)

    @cache
    def body(self, a, mac=False):
        data = self.raw(a, mac)
        seq = list(MD.disasm_lite(data, a))
        # LC_FUNCTION_STARTS only gives an upper bound, possibly including data.
        need(
            seq and (mac or seq[-1][0] + seq[-1][1] == a + len(data)), f"decode {a:#x}"
        )
        return {i[0]: i for i in seq}

    def target(self, i):
        if i[2] in ("call", "jmp"):
            return direct(i) or self.rel.get(slot(i))

    def edge(self, owner, pc, dst, op="call", via=None, *, mac=False):
        i = self.body(owner, mac)[pc]
        dest = slot(i) if op in ("lea", "movups") else direct(i)
        if via is not None:
            need(not mac and slot(i) == via, f"edge {pc:#x}: slot")
            dest = self.rel[via]
        need(i[2] == op and dest == dst, f"edge {pc:#x} -> {dst:#x}")

    def named(self, a, *parts):
        need(
            any(all(p in name for p in parts) for name in self.names[a]),
            f"symbol {a:#x} {parts}",
        )

    def vtable(self, a, *words, mac=False):
        if mac:
            got = struct.unpack_from(f"<{len(words)}Q", self.mac.data, a)
        else:
            got = tuple(
                self.rel.get(p, self.elf.u64(p))
                for p in range(a, a + 8 * len(words), 8)
            )
            need(
                all(
                    self.rel.get(a + n * 8) == x
                    for n, x in enumerate(words)
                    if x in self.fdes
                ),
                f"vtable relocation {a:#x}",
            )
        need(got == words, f"vtable {a:#x}")

    def location(self, owner, pc, suffix, line, col=None, *, at=None, mac=False):
        i = self.body(owner, mac)[pc]
        v = slot(i)
        need(
            i[2] == "lea" and v is not None and at in (None, v),
            f"Location slot {pc:#x}",
        )
        if mac:
            ref, n, ln, c = struct.unpack_from("<QQII", self.mac.data, v)
            path = self.mac.data[ref : ref + n]
        else:
            n, ln, c = struct.unpack("<QII", self.read(v + 8, 16))
            path = self.read(self.rel[v], n)
        need(
            0 < n < 256
            and path.endswith(suffix.encode())
            and ln == line
            and col in (None, c),
            f"Location {pc:#x}",
        )

    def literal(self, a, text):
        needle = text.encode()
        need(
            any(
                (p := slot(i)) and self.read(p, len(needle)) == needle
                for i in self.body(a).values()
            ),
            f"literal {a:#x} {text}",
        )

    def sequence(self, a, *instructions, mac=False):
        code = iter(f"{i[2]} {i[3]}".rstrip() for i in self.body(a, mac).values())
        for s in instructions:
            need(s in code, f"instruction {a:#x} {s}")

    def normalized(self, a):
        data = bytearray(self.raw(a))
        for i in DETAIL.disasm(bytes(data), a):
            if "rip " in i.op_str:
                offset, n = i.disp_offset, i.disp_size
            elif (
                i.mnemonic in ("call", "jmp")
                and i.op_str.startswith("0x")
                and not a <= int(i.op_str, 16) < a + len(data)
            ):
                offset, n = i.imm_offset, i.imm_size
            else:
                continue
            need(n == 4, f"non-rel32 at {a:#x}")
            pos = i.address - a + offset
            data[pos : pos + n] = bytes(n)
        return bytes(data)

    @cache
    def regions(self, a):
        lsda = self.fdes[a][2]
        return parse_lsda(self.read(lsda, 4096), a, lsda) if lsda else []

    def pad(self, a, call, dst):
        need(
            any(
                lo <= call < hi and target == dst
                for lo, hi, target, _ in self.regions(a)
            ),
            f"LSDA {call:#x}",
        )

    def reference(self, owner, pc, op):
        result = f"{op}:{pc:#x}"
        if op == "call":
            code = self.body(owner)
            if pc not in reachable(code, owner):
                pads = {p for _, _, p, _ in self.regions(owner) if p}
                via = [p for p in pads if pc in reachable(code, p)]
                if via:
                    result += f"@{max(via):#x}"
        return result

    def witnesses(self, x, expected):
        """Resolve auxiliary PCs as calls, data references, raw literals or exact instructions."""
        for pc, want in zip(self.pins[x], expected, strict=True):
            if pc in self.rel:
                got = f"slot {self.rel[pc]:#x}"
            elif pc in self.fdes:
                got = f"entry {pc:#x}"
            else:
                i = self.body(self.fde_extent(pc)[0])[pc]
                p = slot(i)
                if isinstance(want, bytes):
                    need(i[2] == "lea" and p, f"literal witness {pc:#x}")
                    got = self.read(p, len(want))
                else:
                    dst = self.target(i) or p
                    got = f"{i[2]} {dst:#x}" if dst is not None else " ".join(i[2:])
            need(got == want, f"witness {x:#x}/{pc:#x}: {got!r} vs {want!r}")

    def scan(self, rows, chosen):
        """Pin actual call/jmp sites, RIP-relative references and RELATIVE slots separately."""
        refs, slots = defaultdict(list), defaultdict(list)
        positive = False
        for p, x in self.rel.items():
            if x in rows:
                slots[x].append(p)
        for a, end, _ in self.fdes.values():
            cursor = a
            for i in MD.disasm_lite(self.read(a, end - a), a):
                pc, n, op, _ = i
                cursor += n
                p = slot(i)
                x = self.rel.get(p, p) if p is not None else direct(i)
                if pc == 0x3C30C1:
                    positive = (op, p, x) == ("call", 0x9BAC98, 0x3C2530)
                if x in rows:
                    need(op in ("call", "jmp", "lea"), f"new reference {pc:#x}")
                    refs[x].append((pc, a, op, p))
            need(cursor == end, f"FDE scan gap {a:#x}")
        need(positive, "GOT control")
        counts = Counter()
        self.pins = {}
        for x, row in rows.items():
            old = chosen[x]
            need(
                (self.fdes[x][0], self.fdes[x][1]) == (x, int(row["end"], 16))
                and bool(self.fdes[x][2]) == (old["has_lsda"] == "true"),
                f"extent/LSDA {x:#x}",
            )
            callers = {
                a for _, a, op, p in refs[x] if op in ("call", "jmp") and p is None
            }
            need(
                len(callers) == int(old["direct_caller_cnt"])
                and len(slots[x]) == int(old["reloc_slot_cnt"]),
                f"old references {x:#x}",
            )
            hits = [self.reference(a, pc, op) for pc, a, op, _ in sorted(refs[x])]
            hits.extend(f"rel:{p:#x}" for p in sorted(slots[x]))
            pins = row["anchor"].split("/mac-x64:")[0].split("/")
            need(
                hits and hits == [p for p in pins if ":" in p],
                f"reference drift {x:#x}",
            )
            counts.update(p.split(":")[0] for p in hits)
            counts["pad"] += sum("@" in p for p in hits)
            self.pins[x] = [int(p, 16) for p in pins[len(hits) :]]
            for addr in self.pins[x]:
                span = self.fde_extent(addr)
                need(
                    addr in self.rel or span and addr in self.body(span[0]),
                    f"pin {addr:#x}",
                )
        self.reject(
            "landing",
            lambda: need(
                self.reference(0x684B20, 0x684C1E, "call") == "call:0x684c1e@0x684c11",
                "landing pad",
            ),
        )
        need(
            counts == {"call": 85, "jmp": 4, "lea": 82, "rel": 62, "pad": 82},
            "reference counts",
        )
        print(
            "13,430 Linux FDEs. 85 calls (82 reached from landing pads), 4 jumps, 82 LEAs, 62 RELATIVE slots."
        )


# Synthetic guest addresses. The original images are never patched.
OBJ, STACK, STOP = 0xB00000, 0xB1FFF8, 0xA00900


class Probe:
    """Run only the chosen x64 bodies. Record and stub all other transfers."""

    def __init__(self, audit, a, *helpers, mac=False):
        u = self.u = Uc(UC_ARCH_X86, UC_MODE_64)
        u.mem_map(0x100000, 0xA20000)
        self.start = a
        self.ranges = []
        self.returns = {}
        for f in (a, *helpers):
            blob = audit.raw(f, mac)
            self.ranges.append(range(f, f + len(blob)))
            u.mem_write(f, blob)
            if not mac:
                for i in audit.body(f).values():
                    p = slot(i)
                    if p == MEMCPY:
                        self.put(p, COPY)
                    elif p in audit.rel:
                        self.put(p, audit.rel[p])
                    elif p == 0x19D230:
                        u.mem_write(p, audit.read(p, 16))

    def put(self, p, n, size=8):
        self.u.mem_write(p, n.to_bytes(size, "little"))

    def get(self, p, size=8):
        return int.from_bytes(self.u.mem_read(p, size), "little")

    def run(self, expected, *, obj=OBJ, limit=400):
        seen = []

        def hook(u, pc, size, data):
            if any(pc in r for r in self.ranges):
                return
            arg, sp = u.reg_read(DI), u.reg_read(SP)
            seen.append((pc, arg))
            ret = self.returns.get(pc, 0)
            u.reg_write(AX, ret(arg) if callable(ret) else ret)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, self.get(sp))

        self.put(STACK, STOP)
        u = self.u
        u.reg_write(SP, STACK)
        u.reg_write(DI, obj)
        h = u.hook_add(UC_HOOK_CODE, hook)
        u.emu_start(self.start, STOP, count=limit)
        u.hook_del(h)
        need(
            u.reg_read(IP) == STOP and u.reg_read(SP) == STACK + 8,
            f"return {self.start:#x}",
        )
        need(seen == expected, f"trace {self.start:#x} {seen} expected {expected}")
        return seen
