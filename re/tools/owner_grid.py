"""Trace Linux release avatar handles through creation, page use and cleanup.

The 12 sites count static named lookups in six method bodies and any outlined
skin refresh. Report the constructor's direct or inlined unlock separately.
This does not run an engine or construct a synthetic null Godot handle.
"""

import argparse
from pathlib import Path
import re
import struct
import subprocess

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from coverage_matrix import Elf
from linux_oracle import REPO_ROOT, SHA256

REFERENCE = REPO_ROOT / ".reference/game/libgraphwarrust.so"
GRID = "gw2_rebuild::graphwar_player_screen_control::GraphwarPlayerScreenControl"
ROOT = "gw2_rebuild::graphwar_root_node::GraphwarRootNode"
BLOCKS = ("SkinBlock", "PendingBlock")
BOXES = ("SkinsVbox", "FacesVbox", "HatsVbox")
METHODS = {
    "load_items": (0x4F57D0, BOXES),
    "skin_button_pressed": (0x4F7940, ("GraphwarRootNode",)),
    "update_buttons_background": (0x4F8050, BOXES[1:]),
    "lock": (0x4F8850, BLOCKS),
    "unlock": (0x4F8990, BLOCKS),
    "pending": (0x4F8AD0, BLOCKS),
}


def check(ok, *detail):
    if not ok:
        raise ValueError(detail)


def one(items, label="unique site"):
    values = list(items)
    check(len(values) == 1, label, len(values))
    return values[0]


def sites(ins, mnemonic, operands):
    return [i for i in ins if i.mnemonic == mnemonic and i.op_str == operands]


def symbol_table(path):
    if path == REFERENCE:
        for row in (REPO_ROOT / "re/fixtures/global_triage.tsv").read_text().splitlines():
            if row.startswith("0x"):
                addr, name, size, *_ = row.split("\t")
                yield int(addr, 16), int(size, 16), name
    else:
        data = subprocess.check_output(["nm", "-SC", "--defined-only", path], text=True)
        for row in data.splitlines():
            entry = row.split(None, 3)
            if len(entry) == 4 and entry[2] in ("t", "T"):
                yield int(entry[0], 16), int(entry[1], 16), entry[3]


class Image:
    def __init__(self, path):
        self.reference = path == REFERENCE
        self.file = Elf(path)
        check((self.file.sha256 == SHA256) == self.reference, "wrong reference or player", path)
        check(
            self.file.data[:6] == b"\x7fELF\x02\x01" and self.file.data[18:20] == b"\x3e\x00",
            "not Linux x86_64",
        )
        self.symbols = {a: (s, n) for a, s, n in symbol_table(path)}
        section = self.file.sec(".rela.dyn")
        start = section["offset"]
        self.rel = {
            a: b
            for a, kind, b in struct.iter_unpack(
                "<QQq", self.file.data[start : start + section["size"]]
            )
            if kind == 8
        }
        if self.reference:
            check(self.rel.get(0x9BAC98) == 0x3C2530, "GOT control")
        self.cs = Cs(CS_ARCH_X86, CS_MODE_64)
        self.cs.detail = True

    def method(self, role, addr):
        return addr if self.reference else self.find(f"<{GRID}>::{role}")

    def find(self, name):
        return one(a for a, (_, sym) in self.symbols.items() if sym == name)

    def search(self, pattern):
        return [a for a, (_, sym) in self.symbols.items() if re.fullmatch(pattern, sym)]

    def body(self, addr):
        data = self.read(addr, self.symbols[addr][0])
        body = list(self.cs.disasm(data, addr))
        check(
            body[-1].address + body[-1].size == addr + len(data),
            hex(addr),
            "incomplete disassembly",
        )
        return body

    def read(self, addr, n):
        offset = self.file.off(addr)
        check(offset is not None, "no section", hex(addr))
        return self.file.data[offset : offset + n]

    def target(self, i):
        if i.mnemonic not in ("call", "jmp"):
            return None
        arg = i.operands[0]
        if arg.type == X86_OP_IMM:
            return arg.imm
        if arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            return self.rel.get(i.address + i.size + arg.mem.disp)
        return None

    def direct(self, body, target):
        return [j for j, i in enumerate(body) if i.mnemonic == "call" and self.target(i) == target]

    def name(self, i):
        return self.symbols.get(self.target(i), (0, ""))[1]

    def literal(self, body, k, ptr, lenreg, expected):
        prefix = body[max(0, k - 10) : k]
        load = next(
            i
            for i in reversed(prefix)
            if i.mnemonic == "lea" and i.op_str.startswith(ptr + ", [rip ")
        )
        length = next(
            i
            for i in reversed(prefix)
            if i.mnemonic == "mov" and i.op_str.startswith(lenreg + ", ")
        )
        check(
            length.operands[1].type == X86_OP_IMM and length.operands[1].imm == len(expected),
            hex(length.address),
            expected,
        )
        check(
            self.read(load.address + load.size + load.disp, len(expected)) == expected.encode(),
            hex(load.address),
            expected,
        )


def query_calls(lib, addr, names, wrapped):
    """Only calls between each checked clone and its named lookup are counted."""
    body = lib.body(addr)
    check_node, classes = (
        (0x4068F0, {"Control": 0x3AB190, "VBoxContainer": 0x3AAFA0, "GraphwarRootNode": 0x3AB590})
        if lib.reference
        else (
            one(
                t
                for t in lib.search(
                    r"<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::node::re_export::Node>>::check_rtti"
                )
                if lib.direct(body, t)
            ),
            {
                n: one(
                    lib.search(
                        r"<gw2_rebuild::graphwar_nodes::GraphwarNodes>::get_node_by_name::<.*::"
                        + n
                        + ">"
                    )
                )
                for n in ("Control", "VBoxContainer", "GraphwarRootNode")
            },
        )
    )
    checks = lib.direct(body, check_node)
    calls = [
        k for k, i in enumerate(body) if i.mnemonic == "call" and lib.target(i) in classes.values()
    ]
    result = []
    for before, k, name in zip(checks, calls, names, strict=True):
        ty = (
            "Control"
            if name in BLOCKS
            else "VBoxContainer"
            if name in BOXES
            else "GraphwarRootNode"
        )
        check(
            0 < k - before <= 20 and lib.target(body[k]) == classes[ty],
            "query",
            hex(body[k].address),
            name,
        )
        lib.literal(body, before, "rsi", "edx", "clone")
        lib.literal(body, k, "rcx", "r8d", name)
        between = [i for i in body[before + 1 : k] if i.mnemonic == "call"]
        check(
            len(between) == int(wrapped),
            "conversion count",
            hex(body[k].address),
            name,
            [hex(i.address) for i in between],
        )
        if wrapped:
            check(
                lib.name(between[0])
                == "<godot_core::obj::gd::Gd<godot_core::gen::classes::node::re_export::Node> as godot_core::meta::traits::GodotType>::from_ffi",
                name,
            )
        result.append(
            (
                name,
                hex(body[before].address),
                hex(between[0].address) if wrapped else "-",
                hex(body[k].address),
            )
        )
    return result


def shape(lib, body):
    """Track the three inputs into the allocation before the first unlock."""
    k = one(j for j, i in enumerate(body) if lib.name(i) == "__rustc::__rust_alloc")
    check(
        sites(body[k - 2 : k], "mov", "edi, 0x38") and sites(body[k - 2 : k], "mov", "esi, 8"),
        "controller size/alignment",
    )
    j = next(n for n in range(k + 1, len(body)) if body[n].mnemonic == "call")
    init = body[k + 1 : j]
    for disp, source in ((0x18, "rdx"), (0x20, "rax"), (0x28, "rdi"), (0x30, "rsi")):
        prefix = f"qword ptr [rax + {disp:#x}], "
        store = one(i for i in init if i.mnemonic == "mov" and i.op_str.startswith(prefix))
        actual = store.op_str[len(prefix) :]
        if source == "rax":
            check(actual == source, "weak self")
        else:
            check(
                sites(body[:k], "mov", actual + ", " + source),
                hex(store.address),
                "wrong field",
                source,
            )
    for place in (
        "qword ptr [rax + 8], 2",
        "qword ptr [rax], 1",
        "qword ptr [rax + 0x10], 0xffffffffffffffff",
    ):
        one(sites(init, "mov", place))
    print("constructor", hex(body[k].address), "size=56 align=8 config@24 weak@32 object@40 id@48")


def inspect_grid(lib, wrapped):
    ctrl = {k: lib.method(k, a) for k, (a, _) in METHODS.items()}
    locations = []
    for role, (_, names) in METHODS.items():
        addr = ctrl[role]
        if role == "skin_button_pressed" and not lib.reference:
            outline = lib.search(
                r"<gw2_rebuild::graphwar_player_screen_control::live::GodotPlayerScreenHost as gw2_rebuild::graphwar_player_screen_control::SkinSelection>::refresh"
            )
            if outline and lib.direct(lib.body(addr), one(outline)):
                one(lib.direct(lib.body(addr), one(outline)))
                addr = one(outline)
        rows = query_calls(lib, addr, names, wrapped)
        locations += rows
        print(role, *rows)
    check(len(locations) == 12, "query count")
    ctrl["new"] = lib.method("new", 0x4F8770)
    new = lib.body(ctrl["new"])
    shape(lib, new)
    unlock = lib.direct(new, ctrl["unlock"])
    if unlock:
        print("unlock call", hex(new[one(unlock)].address))
    else:
        print("unlock inline", *query_calls(lib, ctrl["new"], BLOCKS, wrapped))
    return ctrl


def ready(lib, ctrl, slot, drop):
    addr = (
        0x3A2E10
        if lib.reference
        else one(lib.search(f"<{ROOT} as godot_core::gen::classes::node::re_export::INode>::ready"))
    )
    body = lib.body(addr)
    create, release, load = (
        one(lib.direct(body, pc)) for pc in (ctrl["new"], drop, ctrl["load_items"])
    )
    check(create < release < load, "install order")
    clone = max(k for k in range(create) if body[k].mnemonic == "call")
    check(lib.name(body[clone]).endswith("::Node>>::check_rtti"), "root clone")
    lib.literal(body, clone, "rsi", "edx", "clone")
    frame = body[create - 9 : load]

    def field(idx):
        return [i for i in frame if i.mnemonic == "mov" and i.op_str.endswith(f" + {idx:#x}]")]

    config = field(slot - 56)
    loader = one(field(slot - 64), "ready loader slot")
    owner = one(field(slot), "ready screen slot")
    check(
        len(config) == 2
        and config[1].op_str.startswith("rdx, ")
        and config[1].address
        < body[create].address
        < owner.address
        < body[release].address
        < loader.address,
        "root fields",
        hex(addr),
    )
    check(owner.op_str.startswith("rax, ") and config[0].op_str.startswith("rax, "), "count source")
    check(
        body[create + 1].op_str == "rbx, rax" and body[create + 1].mnemonic == "mov",
        "controller return",
    )
    check(
        sites(body[create - 9 : create], "inc", "qword ptr [rax]")
        and sites(body[create:release], "dec", "qword ptr [rax]"),
        "root reference counts",
    )
    check(
        body[release + 1].mnemonic == "mov" and body[release + 1].op_str == "qword ptr [r15], rbx",
        "write",
    )
    check(
        any(
            i.mnemonic == "lea" and i.op_str.startswith("r15, [") and i.disp == slot for i in frame
        ),
        "wrong slot",
    )
    check(len(sites(frame, "mov", "qword ptr [rbx + 0x10], 0xffffffffffffffff")) == 1, "exclusive")
    check(
        body[load + 1].mnemonic == "dec"
        and body[load + 1].disp == 16
        and body[load + 2].mnemonic == "inc"
        and body[load + 2].op_str == "qword ptr [rbx + 0x10]",
        "return both",
    )
    print(
        "ready",
        hex(body[create].address),
        hex(body[release + 1].address),
        hex(body[load].address),
        f"slot {slot:#x}",
        body[load - 1].op_str,
    )


def switches(lib, ctrl, slot, drop):
    page = 0x3AF850 if lib.reference else lib.find(f"<{ROOT}>::switch_to")
    visible = (
        0x8AB200
        if lib.reference
        else one(
            lib.search(
                r"<godot_core::gen::classes::canvas_item::re_export::CanvasItem>::set_visible"
            )
        )
    )
    body = lib.body(page)
    setter = body[one(lib.direct(body, visible))]
    check(
        not any(i.disp == slot or lib.target(i) in [drop, *ctrl.values()] for i in body),
        hex(page),
        "unexpected page operand",
    )
    print("page set_visible", hex(setter.address))
    for role, method, targets in (
        ("denied", "lock", [0x3AFB00]),
        ("confirmed", "unlock", [0x3AFE90]),
        ("pending", "pending", [0x426430, 0x433C00]),
    ):
        for caller in targets if lib.reference else [lib.find(f"<{ROOT}>::purchase_{role}")]:
            code = lib.body(caller)
            k = one(lib.direct(code, ctrl[method]), "control method")
            value = one(i for i in code[k - 11 : k] if i.mnemonic == "mov" and i.disp == slot)
            reg = value.op_str.split(",")[0]
            require = sites(code[k - 5 : k], "mov", f"qword ptr [{reg} + 0x10], 0xffffffffffffffff")
            check(
                require and sites(code[k + 1 : k + 2], "inc", f"qword ptr [{reg} + 0x10]"),
                hex(code[k].address),
                "control borrow",
            )
            print(role, hex(value.address), hex(code[k].address), method)


def destructor(lib, slot, drop):
    roots = (
        [0x3BA4C0, 0x419FA0]
        if lib.reference
        else lib.search(r"core::ptr::drop_(?:glue|in_place)::<" + ROOT + ">")
    )
    check(roots, "no root drop")
    for addr in roots:
        body = lib.body(addr)
        indices = lib.direct(body, drop)
        check(len(indices) == 2, hex(addr), "cleanup paths", indices)
        for k in indices:
            check(
                body[k - 1].mnemonic == "lea"
                and body[k - 1].disp == slot
                and body[k - 1].op_str.startswith("rdi, "),
                "root slot",
            )
            check(body[k - 3].mnemonic == "dec" and body[k - 2].mnemonic == "jne", "last owner")
        print("root drop", hex(addr), *[hex(body[k].address) for k in indices])
    code = lib.body(drop)
    while code and code[-1].mnemonic == "int3":
        code.pop()
    size = code[-1].address + code[-1].size - drop
    check(size == 97, "drop length", hex(drop), size)
    external = [
        i for i in code if i.mnemonic in ("call", "jmp") and i.operands[0].type == X86_OP_MEM
    ]
    config = (
        0x525BD0
        if lib.reference
        else one(
            lib.search(
                r"<alloc::rc::Rc<core::cell::RefCell<gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig>>>::drop_slow"
            )
        )
    )
    dealloc = 0x528070 if lib.reference else one(lib.search(r"__rustc::__rust_dealloc"))
    check([lib.target(i) for i in external] == [config, dealloc, dealloc], "drop callees")
    raw = lib.read(drop, size)
    omit = set()
    for i in external:
        start = i.address - drop + i.disp_offset
        check(i.disp_size == 4, "GOT width")
        omit.update(range(start, start + 4))
    check(len(omit) == 12, "GOT count")
    return bytes(v for k, v in enumerate(raw) if k not in omit)


def run(path, wrapped, video):
    lib = Image(path)
    print(path, lib.file.sha256)
    slot = 0x16E0 if video else 0x1E0
    drop = (
        0x5278C0
        if lib.reference
        else lib.find(f"<alloc::rc::Rc<core::cell::RefCell<{GRID}>>>::drop_slow")
    )
    ctrl = inspect_grid(lib, wrapped)
    ready(lib, ctrl, slot, drop)
    switches(lib, ctrl, slot, drop)
    return destructor(lib, slot, drop)


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--baseline", type=Path, action="append", default=[], help="player with FFI conversion"
    )
    ap.add_argument(
        "--player", type=Path, action="append", default=[], help="player with direct clone"
    )
    ap.add_argument("--video", action="store_true", help="all players include video")
    args = ap.parse_args()
    if not __debug__ or not (args.baseline or args.player):
        ap.error("enable assertions and supply at least one release player")
    ref = run(REFERENCE, False, True)
    checked = set()
    for wrapped, paths in [(True, args.baseline), (False, args.player)]:
        for p in paths:
            check(
                not p.samefile(REFERENCE) and p.resolve() not in checked,
                "duplicate or reference",
                p,
            )
            checked.add(p.resolve())
            check(run(p, wrapped, args.video) == ref, "controller drop differs", p)
            print("drop 85/97 bytes and three callees matched")


if __name__ == "__main__":
    main()
