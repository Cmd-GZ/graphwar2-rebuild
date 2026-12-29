#!/usr/bin/env python3
"""Follow the initial FunctionDrawer Z and its use by new and existing lines.

Run original Linux/Android GraphwarPlane::init and update_function using the
existing Godot and hash-seed stubs. Check static Z calls in the five images.
No assumption about unobserved indirect call targets or source-level inlining.
"""

import argparse
import re
from struct import iter_unpack, pack, unpack_from
import subprocess

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X1
from unicorn.x86_const import UC_X86_REG_RDX, UC_X86_REG_RIP

from linux_oracle import LinuxOracle, _require as check
from macos_symbols import Mach, slices
from module_container_oracle import AndroidOracle
from plane_init_oracle import Init, signed
from windows_machine import WindowsMachine

# Temporary Z field stores within GraphwarPlane::init.
STORES = ((0x4B7461, 0x4B75FA), (0x4BD80C, 0x4BD934))
DIRECT = {
    "draw",
    "remove_function",
    "update_function",
    "update_transform",
    "update_function_fade",
}


class Levels(Init):
    def __init__(self, image):
        super().__init__(image)
        self.reg = UC_ARM64_REG_PC if self.arm else UC_X86_REG_RIP
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.record)

    def record(self, uc, _access, address, size, value, _data):
        pc = uc.reg_read(self.reg)
        if pc in STORES[self.arm]:
            check(size == 4 and self.e.rq(address - 0x28) == 0, hex(pc))
            self.stores.append((pc, address, signed(value)))

    def get_z(self):
        self.row["reads"].append(self.e.rq(self.arg(0)))
        return next(self.levels) & 0xFFFFFFFF

    def create_line(self):
        self.handle += 1
        self.uc.reg_write(
            UC_ARM64_REG_X1 if self.arm else UC_X86_REG_RDX, 100 + self.handle
        )
        return self.handle

    def exercise(self, levels, replace=None):
        self.stores, self.levels, self.handle = [], iter(levels), 23
        # Initiate the drawer. The inherited driver also creates curve 210
        # with no revealed points and updates the same ID with one point.
        row = self.run(levels[0])
        check(row["reads"] == [10] * 4 and row["line_stages"] == [[4, 0], [4, 1]])
        z = levels[1] + 1
        check(
            [(pc, v) for pc, _, v in self.stores] == list(zip(STORES[self.arm], (1, z)))
        )
        check(self.stores[0][1] == self.stores[1][1])
        check(row["line_z"] == z and self.e.rq(self.scene + 0x98) == 1)
        expected = [
            [21, levels[0] - 1],
            [22, levels[2] + 2],
            [23, levels[3] + 3],
            [24, z],
        ]
        check(row["z"] == expected, row["z"])
        # Intervention: write just the scalar, without calling a setter.
        # The old curve must not be reconfigured by an ordinary update.
        if replace is not None:
            self.e.wr(self.scene + 0xC0, pack("<i", replace))
        p = self.e.alloc(32)
        self.e.wr(p, pack("<4d", 1, -3, 2, 4))
        for owner, points in ((210, 2), (211, 1), (210, 2), (211, 2)):
            self.e.invoke(
                0x390B40 if self.arm else 0x498C70,
                self.scene + 0x80,
                owner,
                p,
                2,
                points,
                0xFF00FF,
            )
        check(row["reads"] == [10] * 4 and self.handle == 25)
        check(self.e.rq(self.scene + 0x98) == 2 and row["points"] == [24, 24, 25, 25])
        check(row["children"] == [[10, k] for k in range(21, 26)])
        check(
            row["z"] == [*expected, [25, z if replace is None else replace]], row["z"]
        )
        return row


def xrefs(code, base, targets, indirect=False):
    # Candidate direct E8/E9 branches or FF /2,/4 using RIP-relative slots.
    # Confirm live sites separately by execution or caller disassembly.
    refs = {t: [] for t in targets}
    pat, size = (rb"\xff[\x15\x25]", 6) if indirect else (rb"[\xe8\xe9]", 5)
    for match in re.finditer(pat, code):
        i = match.start()
        if i + size <= len(code):
            target = base + i + size + unpack_from("<i", code, i + size - 4)[0]
            if target in refs:
                refs[target].append(base + i)
    return refs


def load_and_arg(name, code, start, arm):
    # Load of the stored Z, target argument move and CanvasItem call.
    points = {
        "Linux": (
            0x498DEE,
            0x498E4C,
            "mov r14d, dword ptr [r12 + 0x40]",
            "mov esi, r14d",
        ),
        "Android": (0x390CB4, 0x390D04, "ldr w25, [x22, #0x40]", "mov w1, w25"),
        "Windows": (
            0x18015B989,
            0x18015B9E7,
            "mov r13d, dword ptr [r14 + 0x40]",
            "mov edx, r13d",
        ),
        "macOS x86_64": (
            0x1692A9,
            0x169300,
            "mov r14d, dword ptr [r12 + 0x40]",
            "mov esi, r14d",
        ),
        "macOS arm64": (0x15EDA8, 0x15EDF4, "ldr w25, [x22, #0x40]", "mov x1, x25"),
    }
    load, call, expected, argument = points[name]
    seq, _ = calls(code, start, arm, ())
    index = next(i for i, ins in enumerate(seq) if ins.address == call)
    op = next(ins for ins in seq[:index] if ins.address == load)
    check(op.mnemonic + " " + op.op_str == expected, name)
    check(seq[index - 1].mnemonic + " " + seq[index - 1].op_str == argument, name)


def linux(v):
    base, code = 0x37B940, v.sec_data(".text")
    check(len(code) == 0x5D3244 and v.rd(base, len(code)) == code)
    slots = {0x9BAC98: 0x3C2530, 0x9BC038: 0x8AAF30, 0x9BB028: 0x8AB4B0}
    actual = {
        s: a
        for s, info, a in iter_unpack("<QQq", v.sec_data(".rela.dyn"))
        if info == 8 and a in slots.values()
    }
    check(all(v.rq(s) == a for s, a in slots.items()))
    refs = xrefs(code, base, slots, True)
    check(0x3C30C1 in refs[0x9BAC98])
    direct = xrefs(code, base, (0x498C70, 0x8AB4B0, 0x8AAF30))
    check(0x4B69EC in direct[0x498C70])
    check(actual == slots and not (direct[0x8AB4B0] or direct[0x8AAF30]), actual)
    check(refs[0x9BC038] == [0x4B75C6, 0x4B75F2, 0x4B762E, 0x4B7671], refs)
    check(
        refs[0x9BB028] == [0x3DC890, 0x42DB0A, 0x498E4C, 0x4B75D5, 0x4B763E, 0x4B7681],
        refs,
    )
    load_and_arg("Linux", v.rd(0x498C70, 0x3E0), 0x498C70, False)
    print("Linux slot calls", 4, 6, "update_function at 0x498e4c")


def android(v):
    prefix = "graphwarrust::function_drawer::FunctionDrawer::"
    canvas = "godot_core::gen::classes::canvas_item::re_export::CanvasItem::"
    table = subprocess.check_output(["nm", "-nC", v.so], text=True)
    names = {
        p[2]: int(p[0], 16)
        for line in table.splitlines()
        if len(p := line.split(None, 2)) == 3 and p[1] in ("t", "T")
    }
    check(names[prefix + "update_function"] == 0x390B40)
    check({n.removeprefix(prefix) for n in names if n.startswith(prefix)} == DIRECT)
    get, put = (names[canvas + f"{s}et_z_index"] for s in "gs")
    check((get, put) == (0x7E6664, 0x7E6B40))
    seg = v.secmap[".text"]
    refs = {get: [], put: []}
    for i, (ins,) in enumerate(iter_unpack("<I", v.rd(seg["va"], seg["size"]))):
        if ins & 0x7C000000 == 0x14000000:  # B and BL
            pc = seg["va"] + i * 4
            dst = pc + 4 * ((ins & 0x1FFFFFF) - (ins & 0x2000000))
            if dst in refs:
                refs[dst].append(pc)
    check(refs[get] == [0x4BD904, 0x4BD92C, 0x4BD964, 0x4BD9A4], refs)
    check(
        refs[put] == [0x378338, 0x390D04, 0x3E1B28, 0x4BD910, 0x4BD974, 0x4BD9B4], refs
    )
    load_and_arg("Android", v.rd(0x390B40, 0x350), 0x390B40, True)
    print("Android direct branches", 4, 6, "CanvasItem::set_z_index at 0x390d04")


def calls(code, base, arm, targets):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    seq = list(md.disasm(code, base))
    indexes = []
    for i, ins in enumerate(seq):
        if ins.mnemonic == ("bl" if arm else "call"):
            addr = ins.op_str.lstrip("#")
            if addr.startswith("0x") and int(addr, 16) in targets:
                indexes.append((i, int(addr, 16)))
    return seq, indexes


def inlined(name, init, body, update, update_body, get, put, arm, literal, field):
    seq, sites = calls(body, init, arm, (get, put))
    check([pc for _, pc in sites] == [get, put, get, get, put, get, put], name)
    j = sites[2][0]

    def asm(pc):
        return pc.mnemonic + " " + pc.op_str

    if arm:
        k = next(i for i, x in enumerate(seq) if x.address == literal)
        check(asm(seq[k]) == "str w8, " + field)
        check(
            asm(next(p for p in reversed(seq[:k]) if p.op_str.startswith("w8,")))
            == "mov w8, #1"
        )
        check(
            [asm(x) for x in seq[j + 1 : j + 3]]
            == ["add w8, w0, #1", "str w8, " + field]
        )
    else:
        check(
            asm(next(x for x in seq if x.address == literal))
            == "mov dword ptr " + field + ", 1"
        )
        check(
            [asm(x) for x in seq[j + 1 : j + 3]]
            == ["inc eax", "mov dword ptr " + field + ", eax"]
        )
    load_and_arg(name, update_body, update, arm)
    lines, linecalls = calls(update_body, update, arm, (get, put))
    check([pc for _, pc in linecalls] == [put])
    print(
        name,
        "stores",
        hex(literal),
        hex(seq[j + 2].address),
        "get[1]",
        hex(seq[j].address),
        "update_function put",
        hex(lines[linecalls[0][0]].address),
    )


def windows():
    v = WindowsMachine()
    pe = v.pe
    owner = ("function_drawer", "FunctionDrawer")
    new = v.method(owner, "new", 0x15BFC0)
    setter = v.method(owner, "set_z_index", 0x15B4E0)
    update = v.method(owner, "update_function", 0x15B800)
    v.method(owner, "clear_functions", 0x15B5A0)
    v.method(owner, "get_all_functions", 0x15BE50)
    init, get, put = 0x1800C5B40, 0x180709980, 0x180709F70
    for addr, k, n in (
        (init, "GraphwarPlane", "4init17h"),
        (0x1800C43D0, "GraphwarPlane", "4draw17h"),
        (get, "CanvasItem", "11get_z_index17h"),
        (put, "CanvasItem", "11set_z_index17h"),
    ):
        check(any(k in s and n in s for s in v.text[addr]), hex(addr))
    text = next(s for s in pe.sections if s["name"] == ".text")
    code = pe.data[text["rawptr"] : text["rawptr"] + text["vsize"]]
    refs = xrefs(code, pe.image_base + text["vaddr"], (get, put, new, setter))
    check(
        0x1800C5DCE in refs[get]
        and 0x18015B552 in refs[put]
        and 0x18015B9E7 in refs[put]
    )
    check(len(refs[get]) == 4 and len(refs[put]) == 8, refs)
    for a in (new, setter):
        check(not refs[a] and pack("<Q", a) not in pe.data, hex(a))

    def body(start):
        return v.rd(start, min(x for x in v.text if x > start) - start)

    inlined(
        "Windows",
        init,
        body(init),
        update,
        body(update),
        get,
        put,
        False,
        0x1800C5C27,
        "[rsp + 0xe0]",
    )


def macos():
    fun = "<graphwarrust::function_drawer::FunctionDrawer>::"
    canvas = "<godot_core::gen::classes::canvas_item::re_export::CanvasItem>::"
    for arch, data in slices().items():
        m = Mach(arch, data, extra_crates=(b"godot_core",))
        arm = arch == "arm64"
        init = m.one(
            "<graphwarrust::graphwar_plane::GraphwarPlane as godot_core::gen::classes::control::re_export::IControl>::init"
        )
        update = m.one(fun + "update_function")
        check({n.removeprefix(fun) for n in m.names if n.startswith(fun)} == DIRECT)
        get, put = (m.one(canvas + f"{s}et_z_index") for s in "gs")
        literal, slot = (
            (0x12E088, "[sp, #0xb0]") if arm else (0x151C8E, "[rbp - 0x108]")
        )
        inlined(
            "macOS " + arch,
            init,
            m.span(init),
            update,
            m.span(update),
            get,
            put,
            arm,
            literal,
            slot,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        p.error("the imported plane checks require assertions")
    x, a = LinuxOracle(), AndroidOracle()
    linux(x)
    android(a)
    windows()
    macos()
    left, right = Levels(x), Levels(a)
    for z in ((0,) * 4, (-7,) * 4, (3, -7, 9, 14)):
        for intervention in (None, 15):
            row = left.exercise(z, intervention)
            check(row == right.exercise(z, intervention))
            print("Linux and Android", z, "replace", intervention, "sets", row["z"])


if __name__ == "__main__":
    main()
