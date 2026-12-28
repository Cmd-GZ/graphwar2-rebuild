#!/usr/bin/env python3
"""Validate linked AArch64 OpenH264 and minimp4 against native Cargo objects.

Supply the reference-side C++ API 21/22 build's release/build directory to --objects.
Supply an unstripped ELF and its own release/build after --video or --modern.
The latter expects the C++ API 23+ stderr expansion. This checks static bindings,
not codec output, platform libraries or original build flags.
"""

import argparse
from collections import Counter, defaultdict
from copy import copy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import struct

from android_codec_imports import REFERENCE, native, page, require, rows, target, trace
from naming_android import AND_SO_REL, REPO_ROOT, Elf64, Side

# ELF64 AArch64 relocation types present in these input sections.
ABS64, PREL32 = 257, 261
PAGE, ADD, JUMP, CALL, LD64, LD128, GOTPAGE, GOTLD = (
    275,
    277,
    282,
    283,
    286,
    299,
    311,
    312,
)
GLOB_DAT, RELATIVE = 1025, 1027
HEADER_CHANGE = ("welsCodecTrace.cpp", "_ZL15welsStderrTracePviPKc", 76)
NOP = 0xD503201F


def one(items, label):
    values = list(items)
    require(len(values) == 1, f"expected one {label}, found {len(values)}")
    return values[0]


def contents(elf, section):
    start = section["offset"]
    data = elf.data[start : start + section["size"]]
    require(len(data) == section["size"], "truncated object section")
    return data


def word(data, off):
    return struct.unpack_from("<I", data, off)[0]


@dataclass(frozen=True)
class Block:
    raw: bytes
    # (offset, relocation type, symbol or immutable literal, addend)
    entries: tuple


class Object:
    def __init__(self, path):
        e = self.elf = Elf64(path)
        require(e.em == 183 and e.data[16:18] == b"\x01\0", "expected AArch64 ET_REL")
        self.symbols = e.symtab()
        self.group = one(
            (s["name"] for s in self.symbols if s["type"] == 4), "STT_FILE"
        )
        self.labels = defaultdict(list)
        for s in self.symbols:
            if s["type"] in (1, 2) and s["size"]:
                self.labels[s["shndx"], s["value"]].append(s["name"])
        self.relocs = defaultdict(dict)
        for s in e.secs:
            if s["type"] != 4:
                continue
            require(
                s["link"] == e.by[".symtab"]["i"] and s["entsize"] == 24,
                "object relocation table",
            )
            rel = self.relocs[s["info"]]
            for off, info, add in struct.iter_unpack("<QQq", contents(e, s)):
                require(off not in rel, "duplicate object relocation")
                rel[off] = info & 0xFFFFFFFF, info >> 32, add

    def reference(self, index, add):
        """Keep the target name, or use exact bytes for unnamed local data."""
        s = self.symbols[index]
        if not s["shndx"]:
            require(s["name"], "missing external symbol")
            return s["name"], add
        sec = self.elf.secs[s["shndx"]]
        pos = s["value"] + add
        name = sec["name"]
        if name == ".rodata.str1.1":
            data = contents(self.elf, sec)
            require(0 <= pos < len(data) and sec["entsize"] == 1, "string index")
            return data[pos : data.index(b"\0", pos) + 1], 0
        if s["type"] in (1, 2):
            return s["name"], add
        require(s["type"] == 3, "unexpected object symbol type")
        labels = self.labels[s["shndx"], pos]
        if labels:
            if len(labels) == 1:
                return labels[0], 0
            alias = name.removeprefix(".text.")
            require(alias in labels, "unknown alias")
            return alias, 0
        require(name.startswith(".rodata.") and sec["type"] == 1, "unbound section")
        data = contents(self.elf, sec)
        if name.startswith(".rodata.cst"):
            size = sec["entsize"]
            require(
                size in (8, 16, 32) and 0 <= pos <= len(data) - size and not pos % size,
                "literal bounds",
            )
            return data[pos : pos + size], 0
        require(pos == 0, "unexpected anonymous offset")
        rels = self.relocs[sec["i"]]
        if not rels:
            return data, 0
        # WelsLog uses eight PREL32 string offsets relative to the table base.
        require(
            name.startswith(".rodata..Lreltable.")
            and data == bytes(32)
            and set(rels) == set(range(0, 32, 4)),
            "relative table",
        )
        strings = []
        for off, (kind, i, a) in sorted(rels.items()):
            require(
                kind == PREL32
                and a == off
                and self.elf.secs[self.symbols[i]["shndx"]]["name"] == ".rodata.str1.1",
                "relative string offset",
            )
            strings.append(self.reference(i, a - off)[0])
        return tuple(strings), 0

    def block(self, symbol):
        sec = self.elf.secs[symbol["shndx"]]
        start = symbol["value"]
        end = start + symbol["size"]
        require(0 <= start < end <= sec["size"], "object symbol bounds")
        if sec["type"] == 8:
            raw = b""
        else:
            raw = contents(self.elf, sec)[start:end]
        rels = self.relocs[sec["i"]]
        entries = []
        literals = {}
        for off, (kind, i, a) in sorted(rels.items()):
            if start <= off < end:
                label, delta = self.reference(i, a)
                if not isinstance(label, str):
                    # Use bytes to compare across builds only when they denote
                    # one distinct section offset in this input function.
                    ref = self.symbols[i]
                    at = ref["shndx"], ref["value"] + a
                    require(literals.setdefault(label, at) == at, "ambiguous literal")
                entries.append((off - start, kind, label, delta))
        return Block(raw, tuple(entries))


def objects(root, code, data):
    """Do not guess between two retained builds or two same-name file groups."""
    blocks = {}
    keys = code.keys() | data.keys()
    require(code.keys().isdisjoint(data), "overlap in code and data keys")
    for crate in ("openh264-sys2", "minimp4-sys"):
        files = sorted(root.glob(f"{crate}-*/out/*.o"))
        require(files, f"no {crate} objects under {root}")
        for path in files:
            obj = Object(path)
            for s in obj.symbols:
                if s["type"] not in (1, 2) or not s["size"]:
                    continue
                key = obj.group, s["name"], s["size"]
                if key in keys:
                    require(key not in blocks, f"ambiguous object {key}")
                    require((key in code) == (s["type"] == 2), "object symbol kind")
                    blocks[key] = obj.block(s)
    require(blocks.keys() == keys, f"missing {len(keys - blocks.keys())} objects")
    return blocks


class Linked:
    def __init__(self, path, root, original):
        v = self.side = Side(path, "arm")
        self.digest = sha256(v.elf.data).hexdigest()
        require(
            v.elf.em == 183 and (self.digest == REFERENCE) == original,
            "wrong architecture or reference role",
        )
        self.code = native(v)
        self.data = {}
        self.byname = defaultdict(list)
        group = ""
        for s in v.elf.symtab():
            if s["type"] == 4:
                group = s["name"]
            if s["type"] not in (1, 2) or not s["size"]:
                continue
            self.byname[s["name"]].append((group, s["value"]))
            if s["type"] == 1 and (
                group == "minimp4.c"
                or (group.endswith(".cpp") and group != "libunwind.cpp")
            ):
                key = group, s["name"], s["size"]
                require(key not in self.data, "duplicate linked data key")
                self.data[key] = s["value"]
        require(
            len(self.code) == 855
            and len(self.data) == len(set(self.data.values())) == 189
            and sum(k[2] for k in self.data) == 18794,
            "native symbol inventory",
        )
        self.blocks = objects(root, self.code, self.data)
        self.starts = set(self.code.values())
        self.rel = {}
        self.got = defaultdict(list)
        for off, info, add in rows(v, ".rela.dyn", "<QQq"):
            kind = info & 0xFFFFFFFF
            name = v.dyn[info >> 32]
            require(off not in self.rel, "duplicate dynamic relocation")
            self.rel[off] = kind, name, add
            if v._in(v.elf.by[".got"], off):
                if kind == RELATIVE and not name:
                    self.got[add].append(off)
                if kind == GLOB_DAT and name and add == 0:
                    self.got[name].append(off)
        self.plt = {name: loc for loc, name in v.pltmap.items()}
        require(len(self.plt) == len(v.pltmap), "duplicate PLT name")
        self.stats = Counter()

    def address(self, group, name, add):
        matches = self.byname.get(name)
        if not matches:
            require(name in self.side.dyn and not add, f"unknown target {name}")
            return name
        # Three file-local instances of BsWriteUE have the same mangled name.
        if len(matches) == 1:
            return matches[0][1] + add
        return one((addr for owner, addr in matches if owner == group), name) + add

    def check_data(self):
        for key, base in self.data.items():
            group, _, size = key
            block = self.blocks[key]
            section = one(
                (
                    s
                    for s in self.side.elf.secs
                    if s["flags"] & 2
                    and s["addr"] <= base
                    and base + size <= s["addr"] + s["size"]
                ),
                "data section",
            )
            if not block.raw:
                require(
                    section["type"] == 8
                    and section["name"] == ".bss"
                    and not block.entries,
                    "BSS object",
                )
                self.stats["bss"] += size
            else:
                require(
                    section["name"] in (".rodata", ".data.rel.ro", ".data")
                    and self.side.elf.read(base, size) == block.raw,
                    f"data bytes {key}",
                )
                self.stats["data"] += size
            expected = {}
            for off, kind, name, add in block.entries:
                require(
                    kind == ABS64 and off % 8 == 0 and off + 8 <= size,
                    "expected pointer relocation",
                )
                if name in self.byname:
                    expected[off] = (RELATIVE, "", self.address(group, name, add))
                else:
                    expected[off] = (ABS64, name, add)
                self.stats[expected[off][0]] += 1
            actual = {
                off: self.rel[base + off]
                for off in range(size)
                if base + off in self.rel
            }
            require(expected == actual, f"dynamic pointer target {key}")
        require(
            self.stats[ABS64] == 51
            and self.stats[RELATIVE] == 484
            and self.stats["data"] == 18766
            and self.stats["bss"] == 28,
            "data coverage",
        )

    def literal(self, addr, expected):
        def compare(at, content):
            sec = self.side.rodata
            require(
                self.side._in(sec, at)
                and self.side._in(sec, at + len(content) - 1)
                and self.side.elf.read(at, len(content)) == content,
                "literal bytes",
            )

        if isinstance(expected, bytes):
            compare(addr, expected)
            return
        # Signed PREL32 offsets in the logging table point to complete strings.
        require(
            self.side._in(self.side.rodata, addr)
            and self.side._in(self.side.rodata, addr + 31),
            "relative string table",
        )
        offsets = struct.unpack("<8i", self.side.elf.read(addr, 32))
        for displacement, content in zip(offsets, expected, strict=True):
            compare(addr + displacement, content)
        self.stats["prel32"] += 8

    def effective(self, pc, actual):
        """Check both legs of a linker-generated Cortex-A53 workaround."""
        dst = target(pc, actual)
        thunk = f"__CortexA53843419_{pc:X}"
        require(
            actual >> 26 == 5 and dst == self.address("", thunk, 0),
            "erratum stub target",
        )
        load, back = struct.unpack("<II", self.side.elf.read(dst, 8))
        require(
            back >> 26 == 5 and target(dst + 4, back) == pc + 4, "erratum return target"
        )
        self.stats["stub"] += 1
        return load

    def relax(self, group, pc, sites, off, raw, code, relaxed):
        kind, name, add = sites[off]
        src, actual = word(raw, off), word(code, off)
        # LLD may relax a consecutive ADRP,LDR into ADRP,ADD,
        # or an ADRP pair into NOP,ADR. Validate the pair together.
        second = sites.get(off + 4)
        if actual == NOP or (
            kind == GOTPAGE
            and second == (GOTLD, name, add)
            and word(code, off + 4) >> 24 == 0x91
        ):
            r = src & 31
            op = 0xF9400000 if kind == GOTPAGE else 0x91000000
            low = GOTLD if kind == GOTPAGE else ADD
            require(
                second == (low, name, add)
                and src == 0x90000000 + r
                and word(raw, off + 4) == op + 33 * r,
                "relaxed object pair",
            )
            require(isinstance(name, str), "unexpected anonymous relaxation")
            goal = self.address(group, name, add)
            if actual == NOP:
                delta = goal - (pc + 4)
                require(-(1 << 20) <= delta < (1 << 20), "ADR out of range")
                relaxed[off + 4] = (
                    0x10000000 | r | (delta & 3) << 29 | (delta >> 2 & 0x7FFFF) << 5
                )
                self.stats["adr"] += 1
            else:
                require(page(pc, actual, r) == goal & ~4095, f"relaxed page at {pc:#x}")
                relaxed[off + 4] = 0x91000000 + 33 * r + ((goal & 4095) << 10)
                self.stats["direct"] += 1
            return True
        return False

    def check_code(self, group, base, block, code):
        """Reapply each object relocation, retaining the original registers and opcodes."""
        raw = block.raw
        sites = {off: (kind, name, add) for off, kind, name, add in block.entries}
        require(all(off % 4 == 0 for off in sites), "unaligned relocation")
        pages = defaultdict(set)
        lows = defaultdict(set)
        relaxed = {}
        for off in range(0, len(code), 4):
            src, actual = word(raw, off), word(code, off)
            pc = base + off
            if off not in sites:
                require(src == actual, f"nonrelocated word at {pc:#x}")
                continue
            kind, name, add = sites[off]
            self.stats[kind] += 1
            if kind in (JUMP, CALL):
                goal = self.address(group, name, add)
                if isinstance(goal, str):
                    goal = self.plt[goal]
                    self.stats["plt"] += 1
                elif goal in self.starts:
                    self.stats["internal"] += 1
                else:
                    require(name == "_Unwind_Resume", "other non-codec branch")
                    self.stats["unwind"] += 1
                require(
                    src == (0x14000000 if kind == JUMP else 0x94000000)
                    and actual >> 26 == src >> 26
                    and target(pc, actual) == goal,
                    f"branch target at {pc:#x}",
                )
                continue
            if kind == LD64 and target(pc, actual) is not None:
                actual = self.effective(pc, actual)
            if kind in (PAGE, GOTPAGE):
                if self.relax(group, pc, sites, off, raw, code, relaxed):
                    continue
                require(src == 0x90000000 + (src & 31), "object ADRP")
                part = page(pc, actual, src & 31)
                mask = ~4095
                by_target = pages
            else:
                if off in relaxed:
                    require(actual == relaxed.pop(off), f"relaxed target at {pc:#x}")
                    continue
                shift = {GOTLD: 3, ADD: 0, LD64: 3, LD128: 4}[kind]
                require(actual & ~0x3FFC00 == src, f"load or add opcode at {pc:#x}")
                part = ((actual >> 10) & 4095) << shift
                mask = 4095
                by_target = lows
            if not isinstance(name, str):
                require(
                    kind in (PAGE, ADD, LD64, LD128)
                    and not add
                    and (mask != 4095 or part <= 4095),
                    "anonymous relocation",
                )
                by_target[name].add(part)
                continue
            goal = self.address(group, name, add)
            if kind in (GOTPAGE, GOTLD):
                goal = one(self.got[goal], "GOT slot")
            require(part == goal & mask, f"linked target at {pc:#x}")
        require(not relaxed and pages.keys() == lows.keys(), "incomplete address split")
        # Pair by ET_REL target, not the last instruction that set a register.
        # mp4e_flush_index has four ADRPs and two LDRs for one constant.
        for name, parts in pages.items():
            addr = one(parts, "literal page") + one(lows[name], "literal offset")
            self.literal(addr, name)
            self.stats["literals"] += 1

    def check(self, modern=False):
        self.check_data()
        trace(
            self.side,
            self.code[HEADER_CHANGE],
            modern,
            struct.unpack("<19I", self.side.elf.read(self.code[HEADER_CHANGE], 76)),
        )
        self.aliases = defaultdict(set)
        for key, pc in self.code.items():
            self.aliases[pc].add(key)
        self.bodies = {}
        end = 0
        for pc, aliases in sorted(self.aliases.items()):
            key = min(aliases)
            block = self.blocks[key]
            require(all(self.blocks[k] == block for k in aliases), "alias objects")
            size = len(block.raw)
            require(
                size == key[2]
                and not size % 4
                and pc >= end
                and self.side._in(self.side.text, pc)
                and self.side._in(self.side.text, pc + size - 1),
                "function bounds",
            )
            code = self.side.elf.read(pc, size)
            self.bodies[key] = code
            try:
                self.check_code(key[0], pc, block, code)
            except ValueError as exc:
                raise ValueError(
                    f"{self.side.elf.path.name} {key[0]} {pc:#x} {exc}"
                ) from exc
            end = pc + size
        require(
            len(self.bodies) == 814 and sum(map(len, self.bodies.values())) == 384324,
            "native body coverage",
        )
        kinds = {
            k: n
            for k, n in self.stats.items()
            if isinstance(k, int) and k not in {RELATIVE, ABS64}
        }
        require(
            kinds
            == {
                CALL: 2839,
                JUMP: 125,
                PAGE: 982,
                ADD: 724,
                LD64: 127,
                LD128: 129,
                GOTPAGE: 560,
                GOTLD: 560,
            },
            "code relocation inventory",
        )
        require(
            self.stats["prel32"] == 8
            and self.stats["plt"] == 1218
            and self.stats["internal"] == 1716
            and self.stats["unwind"] == 30,
            "string table or branch coverage",
        )
        if self.digest == REFERENCE:
            require(
                (
                    self.stats["literals"],
                    self.stats["direct"],
                    self.stats["adr"],
                    self.stats["stub"],
                )
                == (818, 54, 36, 1),
                "reference relaxation counts",
            )
        s = self.stats
        print(
            self.side.elf.path.name,
            self.digest[:16],
            len(self.bodies),
            "functions",
            sum(kinds.values()),
            "code relocations",
        )
        print(
            "calls and jumps",
            s["internal"],
            "internal",
            s["plt"],
            "PLT",
            s["unwind"],
            "unwind",
        )
        print(
            "references",
            s["literals"],
            "literal groups",
            s["prel32"],
            "PREL32",
            s["adr"],
            "ADR",
            s["direct"],
            "GOT to ADD",
            s["stub"],
            "erratum stubs",
        )
        print(
            "data",
            len(self.data),
            "objects",
            s["data"],
            "file bytes",
            s["bss"],
            "BSS bytes",
            s[RELATIVE],
            "RELATIVE",
            s[ABS64],
            "ABS64",
        )


def compare(reference, test, modern):
    require(reference.blocks.keys() == test.blocks.keys(), "object key mismatch")

    def groups(image):
        return {frozenset(keys) for keys in image.aliases.values()}

    require(groups(reference) == groups(test), "alias mismatch")
    changed = {k for k in reference.blocks if reference.blocks[k] != test.blocks[k]}
    require(changed == ({HEADER_CHANGE} if modern else set()), "wrong object profile")
    identical = equal = words = outside = 0
    for key, base in reference.bodies.items():
        data = test.bodies[key]
        identical += base == data
        equal += sum(a == b for a, b in zip(base, data, strict=True))
        rels = {entry[0] for entry in reference.blocks[key].entries}
        for i in range(0, len(base), 4):
            if word(base, i) != word(data, i):
                words += 1
                if i not in rels:
                    require(key in changed, "changed word without relocation")
                    outside += 1
    print(
        "reference comparison",
        f"{identical}/814 exact bodies, {equal}/384324 equal bytes,",
        words,
        "changed words,",
        outside,
        "outside reference relocations,",
        len(changed),
        "changed object records",
    )


def negative(linked):
    """Alter only copies used by the static comparisons."""
    linked = copy(linked)
    linked.rel = linked.rel.copy()
    linked.stats = Counter()
    seen = set()

    def reject(name, reason, action):
        try:
            action()
        except ValueError as exc:
            require(
                str(exc).startswith(reason), f"unexpected failure for {name}: {exc}"
            )
            seen.add(name)
        else:
            raise ValueError("accepted incorrect " + name)

    for key, code in linked.bodies.items():
        block = linked.blocks[key]
        pc = linked.code[key]
        for off, kind, name, _ in block.entries:
            inst = word(code, off)
            if kind == CALL:
                # Change the destination, leaving the link bit untouched.
                label = "plt" if name in linked.plt else "internal"
                reason, bit = "branch target", 1
            elif kind == GOTLD and inst & 0xFFC00000 == 0xF9400000:
                label, reason, bit = "GOT", "linked target", 1 << 10
            elif kind == ADD and inst & 0x9F000000 == 0x10000000:
                label, reason, bit = "ADR", "relaxed target", 1 << 5
            elif kind == ADD and name == b"%s\n\0" and key == HEADER_CHANGE:
                label, reason, bit = "literal", "literal bytes", 1 << 10
            elif (
                kind == PAGE
                and key[1] == "mp4e_flush_index"
                and sum(t == PAGE and n == name for _, t, n, _ in block.entries) == 4
            ):
                label, reason, bit = (
                    "repeated page",
                    "expected one literal page",
                    1 << 29,
                )
            elif kind == LD64 and inst >> 26 == 5:
                label, reason, bit = "thunk", "erratum stub target", 1
            else:
                continue
            if label in seen:
                continue
            bad = bytearray(code)
            struct.pack_into("<I", bad, off, inst ^ bit)
            reject(label, reason, lambda: linked.check_code(key[0], pc, block, bad))

    # Keep every linked byte untouched while changing one relocation addend.
    for key, address in linked.data.items():
        if linked.blocks[key].entries:
            off = linked.blocks[key].entries[0][0]
            slot = address + off
            kind, name, add = linked.rel[slot]
            linked.rel[slot] = kind, name, add + 8
            reject("dynamic", "dynamic pointer target", linked.check_data)
            break
    required = {"internal", "plt", "GOT", "ADR", "literal", "dynamic", "repeated page"}
    if linked.digest == REFERENCE:
        required.add("thunk")
    require(required <= seen, "incomplete negative controls")
    print("rejected", len(seen), sorted(seen))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--objects",
        type=Path,
        required=True,
        help="C++ API 21/22 rebuild objects for comparison with the original",
    )
    for role in ("video", "modern"):
        parser.add_argument(
            "--" + role,
            nargs=2,
            metavar=("ELF", "OBJECTS"),
            action="append",
            type=Path,
            default=[],
        )
    args = parser.parse_args()
    ref = Linked(Path(REPO_ROOT) / AND_SO_REL, args.objects, True)
    ref.check()
    if args.negative:
        negative(ref)
    seen = set()
    unique = {}
    for role in ("video", "modern"):
        for path, root in getattr(args, role):
            st = path.stat()
            identity = st.st_dev, st.st_ino
            require(identity not in seen, "repeated player ELF")
            seen.add(identity)
            candidate = Linked(path, root, False)
            candidate.check(role == "modern")
            compare(ref, candidate, role == "modern")
            if args.negative:
                negative(candidate)
            if candidate.digest in unique:
                other = unique[candidate.digest]
                require(
                    other.read_bytes() == candidate.side.elf.data,
                    "image changed during check",
                )
                print(f"same ELF bytes: {path.name} and {other.name}")
            else:
                unique[candidate.digest] = path


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, struct.error, OSError) as error:
        raise SystemExit(f"Android codec check failed: {error}") from error
