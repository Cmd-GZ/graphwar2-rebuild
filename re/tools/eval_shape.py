"""Compare x86-64 and AArch64 evaluator instructions and targets in local player libraries.

Run --check --player A.dll [B.dll ...] or --linux --check --player A.so.
For Android arm64 pass --android --check --player A.so. Windows uses GNU
DLLs and Linux uses cdylib-only builds. The original is pinned
by SHA-256. A nonmatching player returns 1, unavailable evidence returns 2.
Pass --windows-paths only for players built with the native Windows path
separator. This does not change the check on the original.
Only compare the callers and identify their targets. Math providers, results,
simplification, and the rest of the image need independent checks.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re
import struct

import capstone as cs
from capstone import x86_const as x

from win_names import LINE_MAX, PE
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256


METHODS = {"evaluate_token": (0x2CAB0, 288), "evaluate_recursive": (0x2CBD0, 683)}
MATH = {8: "pow", 10: "log10", 11: "log", 12: "exp", 14: "sin", 15: "cos", 16: "tan"}
TAGS = (
    "VAR_X VAR_Y VAR_DY ADD SUBTRACT UNARY_MINUS MULTIPLY DIVIDE POW SQRT "
    "LOG LN EXP ABS SIN COS TAN CONST LEFT_BRACKET RIGHT_BRACKET"
).split()
DEBUG = re.escape("_ZN42_$LT$$RF$T$u20$as$u20$core..fmt..Debug$GT$3fmt")
SUFFIX = r"17h[0-9a-f]{16}E(?:\.llvm\.\d+)?"
PANIC = r"_RNvNtC[0-9a-zA-Z]+_4core9panicking9panic_fmt"
TEMPLATE = b"\x0eInvalid token \xc0\x00"
MD = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
MD.detail = True


def check(ok, message):
    if not ok:
        raise ValueError(message)


def method_pattern(crate, method):
    name = f"{len(method)}{method}"
    pattern = f"_ZN{crate}13math_function12MathFunction{name}" + SUFFIX
    if crate == "11gw2_rebuild":
        pattern += rf"|_RNvMNtC[0-9a-zA-Z]+_{crate}13math_functionNtB2_12MathFunction{name}(?:\.llvm\.\d+)?"
    return pattern


def formatter_pattern(crate):
    debug_pattern = DEBUG + SUFFIX
    if crate == "11gw2_rebuild":
        debug_pattern += (
            r"|_RNvX[0-9a-zA-Z]+_NtC[0-9a-zA-Z]+_4core3fmtRNtNtC[0-9a-zA-Z]+_11gw2_rebuild"
            r"14function_token13FunctionTokenNtB[0-9a-zA-Z]+_5Debug3fmtB[0-9a-zA-Z]+_(?:\.llvm\.\d+)?"
        )
    return debug_pattern


class Image:
    def __init__(self, path, original):
        pe = self.pe = PE(path)
        self.sha = sha256(pe.data).hexdigest()
        if original:
            check(self.sha == ORIGINAL_SHA256, "unexpected original SHA-256 " + self.sha)
        header = struct.unpack_from("<I", pe.data, 0x3C)[0]
        check(
            pe.machine == 0x8664 and pe.chars & 0x2000 and pe.data[header + 24 : header + 26] == b"\x0b\x02",
            "expected AMD64 PE32+ DLL",
        )
        for section in (".text", ".pdata", ".rdata"):
            check(sum(s["name"] == section for s in pe.sections) == 1, "missing or duplicate " + section)
        text = pe.sec(".text")
        self.names = defaultdict(list)
        for name, off, section, *_ in pe.symbols():
            if section == text["idx"]:
                self.names[name].append(text["vaddr"] + off)
        self.ranges = defaultdict(list)
        for start, end in pe.pdata_funcs():
            self.ranges[start].append(end)
        self.crate = "12graphwarrust" if original else "11gw2_rebuild"
        # Some math targets are import stubs with COFF type 0.
        self.math = {self.unique(name): name for name in MATH.values()}
        check(len(self.math) == 7, "aliased math entries")
        self.panic = self.unique(PANIC)
        check(self.panic not in self.math, "panic_fmt aliases a math entry")

    def unique(self, pattern):
        match = re.compile(pattern).fullmatch
        addresses = [a for name, rows in self.names.items() if match(name) for a in rows]
        check(len(addresses) == 1, f"expected one COFF .text symbol {pattern}, got {len(addresses)}")
        self.read(addresses[0], 1, ".text")
        return addresses[0]

    def read(self, rva, size, section=".rdata"):
        s = self.pe.sec(section)
        off = rva - s["vaddr"]
        check(0 <= off and off + size <= min(s["rawsize"], s["vsize"]), f"outside {section} at {rva:#x}")
        data = self.pe.read(self.pe.image_base + rva, size)
        check(data is not None and len(data) == size, f"truncated read at {rva:#x}")
        return data

    def body(self, start, size=None):
        ends = self.ranges[start]
        check(len(ends) == 1, f"missing or duplicate .pdata entry at {start:#x}")
        if size is None:
            size = ends[0] - start
            check(0 < size <= 4096, "unexpected Debug formatter size")
        check(ends[0] == start + size, f".pdata size {ends[0] - start}, expected {size}")
        data = self.read(start, size, ".text")
        code = list(MD.disasm(data, start))
        check(sum(i.size for i in code) == size, "partial disassembly")
        return code, {i.address: k for k, i in enumerate(code)}

    def table(self, rva, count, positions):
        jumps = struct.unpack(f"<{count}i", self.read(rva, 4 * count))
        destinations = [rva + disp for disp in jumps]
        for tag, pc in enumerate(destinations):
            check(pc in positions, f"table[{tag}] not an instruction boundary at {pc:#x}")
        return destinations


def rip_target(i):
    # Capstone 5 can report disp_size=2 for 66-prefixed SSE. Verify the
    # x64 ModRM, four signed displacement bytes and operand independently.
    mem = [o.mem for o in i.operands if o.type == x.X86_OP_MEM and o.mem.base == x.X86_REG_RIP]
    off = i.disp_offset
    check(
        len(mem) == 1
        and i.addr_size == 8
        and 0 < i.modrm_offset == off - 1
        and i.bytes[off - 1] & 0xC7 == 5
        and off + 4 == i.size
        and struct.unpack_from("<i", i.bytes, off)[0] == mem[0].disp == i.disp,
        f"bad RIP disp32 at {i.address:#x}",
    )
    return i.address + i.size + i.disp


def check_debug(image, rva):
    # The same generic &T Debug name matches hundreds of other wrappers.
    check(
        any(rva in rows and re.fullmatch(formatter_pattern(image.crate), name) for name, rows in image.names.items()),
        "expected &T Debug formatter",
    )
    code, positions = image.body(rva)
    check(
        code[4].mnemonic == "lea"
        and code[4].operands[0].reg == x.X86_REG_R8
        and code[5].mnemonic == "movsxd"
        and code[7].id == x.X86_INS_JMP
        and code[7].operands[0].reg == x.X86_REG_RDX,
        "token Debug dispatch",
    )
    table = image.table(rip_target(code[4]), len(TAGS), positions)
    for tag, pc in enumerate(table):
        k = positions[pc]
        # The payload-bearing CONST arm also passes the f64 field.
        label, length = (code[k + 4], code[k + 6]) if tag == 17 else (code[k], code[k + 1])
        name = TAGS[tag].encode()
        check(
            label.mnemonic == "lea"
            and label.operands[0].reg == x.X86_REG_RDX
            and length.mnemonic == "mov"
            and length.operands[0].reg == x.X86_REG_R8D
            and length.operands[1].type == x.X86_OP_IMM
            and length.operands[1].imm == len(name)
            and image.read(rip_target(label), len(name)) == name,
            f"Debug label for tag {tag}",
        )


def inspect_body(image, method, original, *, windows_paths=False):
    rva, size = METHODS[method]
    start = image.unique(method_pattern(image.crate, method))
    check(not original or start == rva, f"wrong original entry {start:#x}")
    code, positions = image.body(start, size)
    normalized = bytearray()
    displacements = []
    rip, external, recursive, indirect = [], {}, [], []
    for k, i in enumerate(code):
        data = bytearray(i.bytes)
        if any(o.type == x.X86_OP_MEM and o.mem.base == x.X86_REG_RIP for o in i.operands):
            rip.append((k, rip_target(i)))
            displacements.append((i.address - start + i.disp_offset, "RIP"))
            data[i.disp_offset : i.disp_offset + 4] = bytes(4)
        if i.group(cs.CS_GRP_JUMP) or i.group(cs.CS_GRP_CALL):
            operand = i.operands[0]
            if operand.type != x.X86_OP_IMM:
                check(
                    i.id == x.X86_INS_JMP and operand.type == x.X86_OP_REG and operand.reg == x.X86_REG_RAX,
                    f"unknown indirect transfer {i.address:#x}",
                )
                indirect.append(k)
            elif start <= operand.imm < start + size:
                check(operand.imm in positions, f"internal edge into instruction {i.address:#x}")
                if i.id == x.X86_INS_CALL:
                    check(operand.imm == start, f"unexpected internal call {i.address:#x}")
                    recursive.append(k)
            else:
                target = operand.imm
                check(
                    i.id in (x.X86_INS_CALL, x.X86_INS_JMP)
                    and i.size == 5
                    and data[0] in (0xE8, 0xE9)
                    and i.imm_offset == 1
                    and i.imm_size == 4
                    and i.address + 5 + struct.unpack_from("<i", data, 1)[0] == target,
                    f"unexpected external transfer {i.address:#x}",
                )
                external[k] = target
                displacements.append((i.address - start + 1, i.mnemonic))
                data[1:5] = bytes(4)
        normalized.extend(data)

    rec = method == "evaluate_recursive"
    check(len(recursive) == (3 if rec else 0), "recursive call count")
    check(len(rip) == 6, f"expected 6 RIP references, got {len(rip)}")
    (k, base), (_, sign), (_, mask), (dbg, debug), (fmt, template), (loc, location) = rip
    check(
        [code[n].mnemonic for n, _ in rip]
        == ["lea", "xorpd" if rec else "xorps", "andpd" if rec else "andps", "lea", "lea", "lea"],
        "unexpected RIP reference roles",
    )
    check(
        [code[n].operands[0].reg for n in (dbg, fmt, loc)] == [x.X86_REG_RAX, x.X86_REG_RCX, x.X86_REG_R8],
        "panic Debug, template or location register",
    )
    check(image.read(sign, 16) == struct.pack("<Q", 1 << 63) * 2, "negation mask")
    check(image.read(mask, 16) == struct.pack("<Q", (1 << 63) - 1) * 2, "absolute value mask")
    check(
        k >= 2
        and dbg >= 3
        and code[k - 2].mnemonic == "cmp"
        and code[k - 2].operands[1].type == x.X86_OP_IMM
        and code[k - 2].operands[1].imm == 17
        and code[k - 1].mnemonic == "ja"
        and code[k - 1].operands[0].imm == code[dbg - 3].address
        and code[k + 1].mnemonic == "movsxd"
        and indirect == [k + (4 if rec else 3)],
        "expected tag > 17 to branch to panic",
    )
    table = image.table(base, 18, positions)
    for tag, name in MATH.items():
        # Every math case is straight-line up to its external E9.
        j = positions[table[tag]]
        while j < len(code) and not any(
            code[j].group(g) for g in (cs.CS_GRP_JUMP, cs.CS_GRP_CALL, cs.CS_GRP_RET)
        ):
            j += 1
        check(
            j in external and code[j].id == x.X86_INS_JMP and image.math.get(external[j]) == name,
            f"tag {tag} must tail-jump to {name}, got {image.math.get(external.get(j), 'unknown')}",
        )
        del external[j]
    check(
        external == {len(code) - 2: image.panic}
        and code[-2].id == x.X86_INS_CALL
        and code[-1].id == x.X86_INS_UD2,
        "unexpected external target or panic_fmt call",
    )
    check(image.read(template, len(TEMPLATE)) == TEMPLATE, "Invalid token template")
    src, n, line, col = struct.unpack("<QQII", image.read(location, 24))
    filename = rb"src\math_function.rs" if windows_paths and not original else b"src/math_function.rs"
    check(n == len(filename) and image.read(src - image.pe.image_base, n) == filename, "panic file")
    check(0 < line < LINE_MAX and col == 24 and (not original or line == 184), f"panic at {line}:{col}")
    offsets = tuple(pc - start for pc in table)
    print(
        f"  {method} {start:#x}+{size} normalized={sha256(normalized).hexdigest()} "
        f"disp32={len(displacements)} table=18 tails=7 self={len(recursive)} panic={line}:{col} "
        f"source={filename.decode()}"
    )
    return (bytes(normalized), offsets, tuple(displacements)), (debug, template, location)


def inspect_pe(path, expected=None, *, windows_paths=False):
    original = expected is None
    image = Image(path, original)
    print(f"{'ORIGINAL' if original else 'PLAYER'} {path.name} sha256={image.sha}")
    shapes = {}
    shared = set()
    for method in METHODS:
        try:
            shape, panic = inspect_body(image, method, original, windows_paths=windows_paths)
            if expected is not None:
                check(shape[2] == expected[method][2], "displacement mask sites differ")
                check(shape[0] == expected[method][0], "normalized instruction mismatch")
                check(shape[1] == expected[method][1], "jump table offset mismatch")
            shapes[method] = shape
            shared.add(panic)
        except ValueError as exc:
            raise ValueError(f"{method}: {exc}") from exc
    check(len(shared) == 1, "panic references differ between evaluators")
    debug, template, location = shared.pop()
    check_debug(image, debug)
    print(f"  Debug={debug:#x} template={template:#x} location={location:#x} panic_fmt={image.panic:#x}")
    return shapes


def elf_reader(path, original, *, android=False):
    from linux_oracle import SHA256
    from naming_android import Side

    pinned = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df" if android else SHA256
    side = Side(path, path.name)
    elf = side.elf
    digest = sha256(elf.data).hexdigest()
    print(f"{'ORIGINAL' if original else 'PLAYER'} {path.name} sha256={digest}")
    check(not original or digest == pinned, "original SHA-256")
    check(elf.em == (183 if android else 62) and elf.data[16:18] == b"\x03\x00", "wrong ELF architecture or type")

    def read(addr, size, section=".rodata"):
        s = elf.sec(section)
        check(s and 0 <= addr - s["addr"] <= s["size"] - size, f"outside {section} at {addr:#x}")
        buf = elf.read(addr, size)
        check(buf and len(buf) == size, f"truncated read at {addr:#x}")
        return buf

    def relative(addr):
        typ, value = side.rel.get(addr, (None, None))
        check(typ == side.relk, f"missing relative relocation at {addr:#x}")
        return value

    symbols = [s for s in elf.symtab() if s["type"] == 2]

    def symbol(pattern):
        match = re.compile(pattern).fullmatch
        rows = [(s["value"], s["size"]) for s in symbols if match(s["name"])]
        check(len(rows) == 1, f"expected one ELF symbol {pattern}, got {len(rows)}")
        return rows[0]

    return side, read, relative, symbols, symbol


def check_elf_panic(read, relative, template, location, original):
    check(read(template, len(TEMPLATE)) == TEMPLATE, "Invalid token template")
    n, line, col = struct.unpack("<QII", read(location + 8, 16, ".data.rel.ro"))
    check(n == 20 and read(relative(location), n) == b"src/math_function.rs", "panic file")
    check(0 < line < LINE_MAX and col == 24 and (not original or line == 184), f"panic at {line}:{col}")
    return line, col


def inspect_elf(path, expected=None):
    original = expected is None
    side, read, relative, symbols, symbol = elf_reader(path, original)
    panic = 0x925680 if original else symbol(PANIC)[0]
    shared = set()
    shapes = {}
    for method, (start, size) in (
        ("evaluate_token", (0x4EB920, 171)),
        ("evaluate_recursive", (0x4EB9D0, 528)),
    ):
        if not original:
            start, actual = symbol(method_pattern("11gw2_rebuild", method))
            check(actual == size, f"{method} size {actual}, expected {size}")
        data = bytearray(read(start, size, ".text"))
        code = list(MD.disasm(bytes(data), start))
        check(sum(i.size for i in code) == size, "partial disassembly")
        positions = {i.address for i in code}
        rips, sites = [], {}
        for i in code:
            if not any(o.type == x.X86_OP_MEM and o.mem.base == x.X86_REG_RIP for o in i.operands):
                continue
            addr = rip_target(i)
            off = i.address - start + i.disp_offset
            data[off : off + 4] = bytes(4)
            if i.id == x.X86_INS_JMP:
                sites[off] = side.gotmap.get(addr)
            elif i.id == x.X86_INS_CALL:
                check(relative(addr) == panic, "panic_fmt call")
                sites[off] = "panic_fmt"
            else:
                rips.append(addr)
                sites[off] = i.mnemonic

        check(len(sites) == 14 and len(rips) == 6, "unexpected RIP site count")
        check(set(MATH.values()) <= set(sites.values()) and "panic_fmt" in sites.values(), "GOT targets")
        table, sign, mask, debug, template, location = rips
        check(read(sign, 16) == struct.pack("<Q", 1 << 63) * 2, "negation mask")
        check(read(mask, 16) == struct.pack("<Q", (1 << 63) - 1) * 2, "absolute value mask")
        line, col = check_elf_panic(read, relative, template, location, original)
        shared.add((debug, template, location))
        offsets = tuple(table + disp - start for disp in struct.unpack("<18i", read(table, 72)))
        check(all(start + off in positions for off in offsets), "jump table landing")
        shapes[method] = bytes(data), offsets, sites
        if expected is not None:
            check(sites == expected[method][2], f"{method} RIP sites or targets differ")
            check(data == expected[method][0], f"{method} normalized instruction mismatch")
            check(offsets == expected[method][1], f"{method} jump table offsets differ")
        print(
            f"  {method} {start:#x}+{size} normalized={sha256(data).hexdigest()} "
            f"disp32={len(sites)} table=18 panic={line}:{col}"
        )

    check(len(shared) == 1, "panic references differ between evaluators")
    debug, template, location = shared.pop()
    if not original:
        check(
            any(
                s["value"] == debug and s["size"] == 466
                and re.fullmatch(formatter_pattern("11gw2_rebuild"), s["name"])
                for s in symbols
            ),
            "expected &T Debug formatter",
        )
    check_debug_labels(read, debug)
    print(f"  Debug={debug:#x} template={template:#x} location={location:#x} panic_fmt={panic:#x}")
    return shapes


def check_debug_labels(read, start):
    code = list(MD.disasm(read(start, 466, ".text"), start))
    positions = {i.address: k for k, i in enumerate(code)}
    check(sum(i.size for i in code) == 466, "partial Debug disassembly")
    check(
        [i.mnemonic for i in code[:7]] == ["mov", "mov", "mov", "lea", "movsxd", "add", "jmp"]
        and code[6].operands[0].reg == x.X86_REG_RDX,
        "token Debug dispatch",
    )
    table = rip_target(code[3])
    for tag, delta in enumerate(struct.unpack("<20i", read(table, 80))):
        check(table + delta in positions, f"Debug table[{tag}] landing")
        k = positions[table + delta]
        label, length = (code[k + 3], code[k + 6]) if tag == 17 else (code[k], code[k + 1])
        name = TAGS[tag].encode()
        check(
            label.mnemonic == "lea"
            and label.operands[0].reg == x.X86_REG_RSI
            and length.mnemonic == "mov"
            and length.operands[0].reg == x.X86_REG_EDX
            and length.operands[1].type == x.X86_OP_IMM
            and length.operands[1].imm == len(name)
            and read(rip_target(label), len(name)) == name,
            f"Debug label for tag {tag}",
        )


def arm_code(read, start, size):
    dis = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    dis.detail = True
    code = list(dis.disasm(read(start, size, ".text"), start))
    check(len(code) * 4 == size, "partial AArch64 disassembly")
    return code


def page_address(code, index):
    from capstone.arm64 import ARM64_OP_IMM

    page, offset = code[index:index + 2]
    reg = page.operands[0].reg
    check(
        page.mnemonic == "adrp" and offset.mnemonic == "add"
        and reg == offset.operands[0].reg == offset.operands[1].reg
        and offset.operands[2].type == ARM64_OP_IMM and not offset.operands[2].shift.value,
        f"expected ADRP + ADD at {page.address:#x}",
    )
    return page.operands[1].imm + offset.operands[2].imm


def check_android_labels(read, debug):
    code = arm_code(read, debug, 396)
    check([i.mnemonic for i in code[:9]] == [
        "ldr", "adrp", "add", "mov", "ldr", "adr", "ldrb", "add", "br"
    ] and code[5].operands[1].imm == debug + 36, "Android Debug dispatch")
    table = read(page_address(code, 1), 20)
    for tag, delta in enumerate(table):
        k = 9 + delta
        label, length = (k + 3, k + 8) if tag == 17 else (k, k + 2)
        name = TAGS[tag].encode()
        check(
            code[label].reg_name(code[label].operands[0].reg) == "x1"
            and code[length].mnemonic == "mov"
            and code[length].reg_name(code[length].operands[0].reg) == "w2"
            and code[length].operands[1].imm == len(name)
            and read(page_address(code, label), len(name)) == name,
            f"Android Debug label {tag}",
        )
    return table


def inspect_android(path, expected=None):
    original = expected is None
    side, read, relative, symbols, symbol = elf_reader(path, original, android=True)
    crate = "12graphwarrust" if original else "11gw2_rebuild"
    shapes, shared = {}, set()
    panic, panic_size = symbol(PANIC)
    check(panic_size == 40, "Android panic_fmt size")
    for method, addr, size in (("evaluate_token", 0x44520C, 200), ("evaluate_recursive", 0x4452D4, 600)):
        start, actual = symbol(method_pattern(crate, method))
        check(not original or start == addr, f"unexpected original {method} address")
        check(size == actual, f"{method} size {actual}, expected {size}")
        code = arm_code(read, start, size)
        data = bytearray(read(start, size, ".text"))
        masks, pages, sites = {}, [], {}
        dispatch, debug = [], []
        for k, i in enumerate(code):
            if i.mnemonic == "adrp":
                pages.append(page_address(code, k))
                masks[k], masks[k + 1] = 0x60FFFFE0, 0x3FFC00
            elif i.mnemonic == "adr":
                target = i.operands[1].imm
                if start <= target < start + size:
                    dispatch.append(target - start)
                else:
                    debug.append(target)
                    masks[k] = 0x60FFFFE0
            elif i.mnemonic in ("b", "bl"):
                target = i.operands[0].imm
                if not start <= target < start + size:
                    if i.mnemonic == "bl":
                        check(target == panic, "unexpected external call")
                        name = "panic_fmt"
                    else:
                        name = side.pltmap.get(target)
                        check(name in MATH.values(), f"unknown tail target {target:#x}")
                    sites[k] = name
                    masks[k] = 0x3FFFFFF
        check(len(pages) == 3 and len(debug) == len(dispatch) == 1 and len(masks) == 15, "address sites")
        check(set(sites.values()) == {"panic_fmt", *MATH.values()}, "Android tail imports")
        for k, mask in masks.items():
            w = struct.unpack_from("<I", data, 4 * k)[0]
            struct.pack_into("<I", data, 4 * k, w & ~mask)
        table, template, location = pages
        offsets = tuple(dispatch[0] + b * 4 for b in read(table, 18))
        check(all(0 <= off < size for off in offsets), "Android table landing")
        for tag, name in MATH.items():
            k = offsets[tag] // 4
            while k < len(code) and code[k].mnemonic not in {"b", "bl", "br", "ret"}:
                k += 1
            check(sites.get(k) == name, f"Android math case {tag} to {name}")
        line, col = check_elf_panic(read, relative, template, location, original)
        shared.add((debug[0], template, location))
        shapes[method] = bytes(data), offsets, sites
        if expected is not None:
            check(sites == expected[method][2], f"{method} external branch sites or targets differ")
            check(data == expected[method][0], f"{method} normalized instruction mismatch")
            check(offsets == expected[method][1], f"{method} jump table offsets differ")
        print(f"  {method} {start:#x}+{size} normalized={sha256(data).hexdigest()} "
              f"immediates={len(masks)} table=18 panic={line}:{col}")

    check(len(shared) == 1, "Android panic references differ between evaluators")
    debug, template, location = shared.pop()
    debug_pattern = formatter_pattern(crate)
    check(
        any(s["value"] == debug and s["size"] == 396 and re.fullmatch(debug_pattern, s["name"])
            for s in symbols), "expected Android &T Debug formatter",
    )
    shapes["Debug"] = check_android_labels(read, debug)
    if expected is not None:
        check(shapes["Debug"] == expected["Debug"], "Android Debug table offsets differ")
    print(f"  Debug={debug:#x} template={template:#x} location={location:#x} panic_fmt={panic:#x}")
    return shapes
ERRORS = (ValueError, IndexError, struct.error, cs.CsError, SystemExit)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--original", type=Path)
    platform = cli.add_mutually_exclusive_group()
    platform.add_argument("--windows-paths", action="store_true", help="require backslash in the player source path")
    platform.add_argument("--android", action="store_true", help="compare Android arm64 ELF files")
    platform.add_argument("--linux", action="store_true", help="compare Linux ELF files instead of Windows DLLs")
    cli.add_argument("--player", type=Path, nargs="+", action="extend", required=True)
    args = cli.parse_args()
    if args.android:
        from itch_reference import REF

        args.original = args.original or REF / "steam/android-2.0.60/libgraphwarrust.so"
        inspect = inspect_android
    elif args.linux:
        from itch_reference import REF

        args.original = args.original or REF / "game/libgraphwarrust.so"
        inspect = inspect_elf
    else:
        args.original = args.original or DEFAULT_DLL
        inspect = inspect_pe
    try:
        expected = inspect(args.original)
    except OSError as exc:
        print(f"ORIGINAL UNAVAILABLE {args.original.name} {exc.strerror}")
        return 2
    except ERRORS as exc:
        print(f"ORIGINAL INVALID {args.original.name} {exc}")
        return 2
    status = 0
    for index, path in enumerate(args.player, 1):
        try:
            if args.windows_paths:
                inspect_pe(path, expected, windows_paths=True)
            else:
                inspect(path, expected)
        except OSError as exc:
            print(f"PLAYER {index} UNAVAILABLE {path.name} {exc.strerror}")
            status = 2
        except ERRORS as exc:
            print(f"PLAYER {index} MISMATCH {path.name} {exc}")
            status = max(status, 1)
        else:
            print(f"PLAYER {index} MATCH {path.name} (static evaluator shape only)")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
