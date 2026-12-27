#!/usr/bin/env python3
"""Statically compare the 2.0.60 PE/Mach-O interface loaders to one generated Rust file.

Use the reference venv, c++filt and llvm-objdump. No native library is loaded.
Addresses are PE RVAs or Mach-O addresses within each universal slice.
"""

from hashlib import sha256
import re
import struct
import subprocess
from types import SimpleNamespace

from desktop_method_tables import DEFAULT_DLL, INIT, ORIGINAL_SHA256, Image, one
from itch_reference import MAC, DYLIB
from macos_symbols import slices
from win_names import PE

LOAD = r"GDExtensionInterface(?:4load17h|>::load$)"
# Entry, callback absent, failed lookup, path length.
ANCHORS = {
    "windows": (0x12D7EE0, 0x135F670, 0x135FA40, 135),
    "x86_64": (0x526440, 0x5B1BC0, 0x5B1E70, 128),
    "arm64": (0x46A650, 0x4E2A8C, 0x4E2CC8, 129),
}


def eq(left, right, site=""):
    if left != right:
        raise ValueError((site, left, right))


def images():
    pe = PE(DEFAULT_DLL)
    eq(sha256(pe.data).hexdigest(), ORIGINAL_SHA256)
    eq((pe.image_base, pe.machine), (0x180000000, 0x8664))
    relocated = {a - pe.image_base for t, a in pe.relocs() if t == 10}
    yield "windows", Image(DEFAULT_DLL, True), pe.image_base, relocated
    for arch, data in slices().items():
        # slices() verifies the pinned universal binary before LLVM decodes rebases.
        listing = subprocess.check_output(
            ["llvm-objdump", "--macho", "--rebase", "--arch=" + arch, MAC / DYLIB],
            text=True,
        )
        rebased = {
            int(r[2], 16)
            for line in listing.splitlines()
            if len(r := line.split()) == 4 and r[1] == "__const" and r[3] == "pointer"
        }
        yield arch, Image(SimpleNamespace(arch=arch, data=data)), 0, rebased


def locations(m, base, relocated, path_length):
    tail = b"/out/gdextension_interface.rs"
    eq(m.data.count(tail), 1, "file literal")
    pos = m.data.index(tail) + len(tail) - path_length
    ptr = m.rva(pos) + base
    path = m.data[pos : pos + path_length]
    eq(
        bool(
            re.search(
                rb"/release/build/godot-ffi-[0-9a-f]{16}/out/gdextension_interface\.rs$",
                path,
            )
        ),
        True,
    )
    needle = re.escape(struct.pack("<QQ", ptr, path_length))
    rows = {
        m.rva(mt.start()): struct.unpack_from("<II", m.data, mt.end())
        for mt in re.finditer(needle, m.data)
    }
    eq(len(rows), 177, "Location count")
    eq(set(rows) - relocated, set(), "unrelocated paths")
    return rows


def loader(arch, m, base, relocated):
    entry, missing, failed, width = ANCHORS[arch]
    eq(one(m.find(LOAD)), entry)
    init_pc, target = one(m.calls(m.ins(one(m.find(INIT))), LOAD))
    eq(target, entry, "initialize to load")
    locs = locations(m, base, relocated, width)
    block = m.ins(entry)
    regs = {
        "windows": ("rcx", "edx", "r8", "rdx", "rbp"),
        "x86_64": ("rdi", "esi", "rdx", "rsi", "r14"),
        "arm64": ("x0", "w1", "x2", "x0", "x24"),
    }
    arg, length, loc, callback, saved = regs[arch]
    ids = {ins.address: j for j, ins in enumerate(block)}
    refs = dict(m.refs(block))
    arm = m.arm
    step = 2 if arm else 1

    def address(i, reg):
        ins = block[i]
        eq(ins.op_str.split(",")[0], reg, hex(ins.address))
        if arm:
            eq(block[i + 1].op_str.split(", ")[:2], [reg, reg], hex(ins.address))
        return refs[ins.address]

    ret = one(i for i, ins in enumerate(block) if ins.mnemonic == "ret")
    branches = [
        i
        for i, ins in enumerate(block[:ret])
        if ins.mnemonic == ("cbz" if arm else "je")
    ]
    calls = [
        i
        for i, ins in enumerate(block[:ret])
        if ins.mnemonic == ("blr" if arm else "call")
    ]
    eq((len(branches), len(calls), len(refs)), (177, 176, 176 + 2 * 177))
    eq(
        sum(
            ins.mnemonic == "mov" and ins.op_str == f"{saved}, {callback}"
            for ins in block[branches[0] : calls[0]]
        ),
        1,
    )
    rows, touched = [], set()
    for n, index in enumerate(branches):
        branch = block[index]
        checked = "x0" if arm else "rax" if n else callback
        if arm:
            eq(branch.op_str.split(",")[0], checked)
        else:
            eq(
                (block[index - 1].mnemonic, block[index - 1].op_str),
                ("test", f"{checked}, {checked}"),
            )
        if n:
            j = calls[n - 1]
            eq(branches[n - 1] < j < index, True)
            eq(block[j].op_str, saved if arm or n > 1 else callback)
            ptr = address(j - step, arg)
            raw, sep, _ = m.read(ptr, 128).partition(b"\0")
            eq(sep, b"\0", "C string")
            name = raw.decode()
            message = f"failed to load `{name}`".encode()
        else:
            name, message = None, b"invalid get_proc_address function pointer"
        # Follow each null branch, rather than relying on address order in .rdata.
        k = ids[branch.operands[-1].imm]
        eq(k > ret, True)
        msg, ref = address(k, arg), address(k + step, loc)
        size, panic = block[k + 2 * step : k + 2 * step + 2]
        eq((size.mnemonic, size.op_str.split(",")[0]), ("mov", length))
        # panic_fmt uses a tagged short literal, while expect_failed takes a raw length.
        eq(size.operands[1].imm, 2 * len(message) + 1 if n else len(message))
        eq(m.read(msg, len(message)), message, name)
        eq(
            (panic.mnemonic, panic.operands[0].imm),
            ("bl" if arm else "call", failed if n else missing),
        )
        touched.add(ref)
        rows.append((name, *locs[ref]))
    eq(touched, set(locs), "referenced locations")
    print(
        f"{arch} {init_pc:#x} -> {entry:#x}, Location range {min(touched):#x}..{max(touched):#x}"
    )
    return rows


def compare(rows, expected):
    for i, (actual, wanted) in enumerate(zip(rows, expected, strict=True)):
        eq(actual, wanted, i)


def controls(rows, expected):
    names = [key for key, _, _ in rows]
    names[1], names[2] = names[2], names[1]
    for name, altered in (
        (
            "lookup permutation",
            [(key, r, c) for key, (_, r, c) in zip(names, rows, strict=True)],
        ),
        ("missing cfg gap", [(n, i - 7 if i >= 1141 else i, c) for n, i, c in rows]),
        ("wrong column", [(n, i, c + (i == 1868)) for n, i, c in rows]),
        ("missing null callback", rows[1:]),
    ):
        try:
            compare(altered, expected)
        except ValueError:
            continue
        raise ValueError("accepted " + name)


def check_desktop(locations):
    """Use the same ordered requests and failure sites as both ELF probes."""
    expected = [
        (None if key == "no_callback" else key, *value)
        for key, value in locations.items()
    ]
    eq(len(expected), 177)
    for sample in images():
        rows = loader(*sample)
        compare(rows, expected)
        controls(rows, expected)
        print(
            "  static: 176 ordered names, 177 null branches and messages, 177 relocated Locations, 4 rejected mutations"
        )
