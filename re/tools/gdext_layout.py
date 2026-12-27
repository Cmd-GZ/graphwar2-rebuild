#!/usr/bin/env python3
"""Identify the live flag and four class tables in a symbolized player ELF.

Use the project virtual environment. Only the guard and copy
blocks run, in private Unicorn memory. No native library is loaded.
"""

import argparse
import hashlib
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

import capstone as cs
import unicorn as uc
from crossarch_emu import elf_dynsyms, elf_sections
from unicorn import arm64_const as arm
from unicorn import x86_const as x86

BINDING = "<godot_ffi::binding::single_threaded::BindingStorage>::storage::BINDING"
TABLES = ("core", "server", "scene", "editor")
INIT = {k: f"godot_ffi::binding::initialize_class_{k}_method_table" for k in TABLES}
MODES = {0x12F0: ("eager", 0x18), 0x14F8: ("lazy", 0x80)}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


@dataclass(frozen=True)
class Layout:
    sha256: str
    arch: str
    mode: str
    binding: int
    size: int
    got: int
    live: int
    stride: int
    initializers: tuple[int, ...]

    def table(self, name):
        """Return the ELF virtual address of the class table cell."""
        return self.binding + 0x1268 + TABLES.index(name) * self.stride

    def eager_ptr_slot(self, name):
        """Location of the eager Vec's data pointer. Never seed a lazy cache this way."""
        need(self.mode == "eager", "indexed class table requested for a lazy player")
        return self.table(name) + 8


def _symbols(data, sections, sm):
    exports = {n for n, _, sh, _, _ in elf_dynsyms(data, sm) if sh}
    need(
        "gdext_rust_init" in exports and not any(n.startswith("gw2_") for n in exports),
        "expected player-build exports",
    )
    sym, strings = sm[".symtab"], sm[".strtab"]
    need(sym["type"] == 2 and strings["type"] == 3, "invalid local symbol sections")
    names = data[strings["off"] : strings["off"] + strings["size"]]
    player = False
    rows = []
    for off, info, _, sh, va, size in struct.iter_unpack(
        "<IBBHQQ", data[sym["off"] : sym["off"] + sym["size"]]
    ):
        if info not in (1, 2):  # STB_LOCAL and STT_OBJECT or STT_FUNC
            continue
        name = names[off : names.index(b"\0", off)]
        if (
            not player
            and info == 2
            and b"11gw2_rebuild" in name
            and b"GraphwarRootNode" in name
        ):
            player = True
        if b"godot_ffi" in name and (
            b"BINDING" in name or b"initialize_class_" in name
        ):
            rows.append((name, info, sh, va, size))
    need(player, "missing player crate")
    need(rows, "no local gdext symbols")
    pretty = subprocess.check_output(
        ["c++filt", "-s", "rust", "-i"], input=b"\n".join(r[0] for r in rows) + b"\n"
    )
    found = {}
    for name, (_, info, sh, va, size) in zip(
        pretty.decode().splitlines(), rows, strict=True
    ):
        if name == "godot_ffi::binding::single_threaded::BindingStorage::storage::BINDING":
            name = BINDING  # Legacy rustc name, with no brackets around the type.
        if name not in (BINDING, *INIT.values()):
            continue
        need(name not in found, f"duplicate symbol {name}")
        obj = name == BINDING
        s = sections[sh]
        need(
            info == (1 if obj else 2)
            and s["name"] == (".data" if obj else ".text")
            and s["flags"] & 7 == (3 if obj else 6)
            and size > 0
            and s["va"] <= va
            and va + size <= s["va"] + s["size"],
            f"invalid {name}",
        )
        found[name] = va, size
    for name in (BINDING, *INIT.values()):
        need(name in found, f"missing {name}")
    return found


def _verify(block, pc, layout, table):
    """Follow both edges of the last zero test before the first normal return."""
    a64 = layout.arch == "aarch64"
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if a64
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    branches = []
    for ins in md.disasm(block, pc):
        if ins.mnemonic == "ret":
            ret = ins.address
            break
        if ins.group(cs.CS_GRP_JUMP) or ins.group(cs.CS_GRP_CALL):
            branches.append(ins)
    else:
        raise ValueError("missing normal return")
    need(len(branches) >= 2, "missing live guard")
    before, branch = branches[-2:]
    need(branch.mnemonic == ("cbz" if a64 else "je"), "unexpected live guard")
    start, inactive = before.address + before.size, branch.operands[-1].imm
    need(
        start < branch.address < ret < inactive < pc + len(block), "invalid live edges"
    )

    # Only materialize this bounded slice, its single GOT entry and fake data.
    if a64:
        vm = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        arg, sp, ip = arm.UC_ARM64_REG_X19, arm.UC_ARM64_REG_SP, arm.UC_ARM64_REG_PC
    else:
        vm = uc.Uc(uc.UC_ARCH_X86, uc.UC_MODE_64)
        arg, sp, ip = x86.UC_X86_REG_RBX, x86.UC_X86_REG_RSP, x86.UC_X86_REG_RIP
    b, g, src = layout.binding, layout.got, 0x50000000
    pages = set()
    for base, size in [(pc, len(block)), (g, 8), (b, layout.size), (src, 4096)]:
        for page in range(base & ~4095, base + size, 4096):
            if page not in pages:
                vm.mem_map(page, 4096)
                pages.add(page)
    vm.mem_write(start, block[start - pc : ret - pc])
    vm.mem_write(g, struct.pack("<Q", b))
    marker = bytes(range(1, 129))
    vm.mem_write(src, marker)
    reads, writes = [], []
    vm.hook_add(uc.UC_HOOK_MEM_READ, lambda u, op, a, n, v, d: reads.append((a, n)))
    vm.hook_add(
        uc.UC_HOOK_MEM_WRITE, lambda u, op, a, n, v, d: writes.extend(range(a, a + n))
    )
    for live, end in [(0, inactive), (1, ret)]:
        vm.reg_write(arg, src)
        vm.reg_write(sp, src + 2048)
        vm.mem_write(b + layout.live, bytes([live]))
        reads.clear()
        writes.clear()
        vm.emu_start(start, end, count=100)
        need(vm.reg_read(ip) == end, f"wrong branch for live={live}")
        need(
            [(a, n) for a, n in reads if not src <= a < src + 4096]
            == [(g, 8), (b + layout.live, 1)],
            f"unexpected GOT or live read {reads}",
        )
        addr = layout.table(table)
        expected = list(range(addr, addr + layout.stride)) if live else []
        need(sorted(writes) == expected, f"wrong {table} writes for live={live}")
        if live:
            payload = (
                marker[:24]
                if layout.mode == "eager"
                else struct.pack("<Q", 1) + marker[:120]
            )
            need(
                vm.mem_read(addr, len(payload)) == payload,
                f"unexpected {table} contents",
            )


def cast_location(player):
    """Identify the RawGd cast site independently of the class table layout."""
    if player is None:
        return "/477501f/godot-core/src/obj/gd.rs", 449
    image = player if isinstance(player, bytes) else Path(player).read_bytes()
    candidates = (
        ("/477501f/godot-core/src/obj/gd.rs", 449),
        ("/gdext/godot-core/src/obj/gd.rs", 449),
        ("/godot-core-0.5.5/src/obj/gd.rs", 431),
    )
    sites = [loc for loc in candidates if loc[0].encode() in image]
    need(len(sites) == 1, f"expected one gd.rs path, found {sites}")
    return sites[0]


def player_layout(image, *, arch=None, mode=None):
    """Prefer the immutable ELF bytes already used by the probe. All addresses are RVAs."""
    data = image if isinstance(image, bytes) else Path(image).read_bytes()
    need(
        data[:7] == b"\x7fELF\x02\x01\x01" and len(data) >= 64,
        "expected little-endian ELF64",
    )
    kind, machine = struct.unpack_from("<HH", data, 16)
    need(kind == 3 and machine in (62, 183), "expected x86_64 or AArch64 shared object")
    actual = "x86_64" if machine == 62 else "aarch64"
    need(arch is None or arch == actual, f"expected {arch}, found {actual}")
    try:
        sections = elf_sections(data)
        sm = {s["name"]: s for s in sections}
        need(len(sm) == len(sections), "ambiguous ELF section names")
        need(
            all(s["type"] == 8 or s["off"] + s["size"] <= len(data) for s in sections),
            "truncated ELF section",
        )
        need(
            (".note.android.ident" in sm) == (machine == 183),
            "unexpected target platform",
        )
        need(".symtab" in sm, "missing .symtab (stripped player)")
        symbols = _symbols(data, sections, sm)
        rel, text, got = sm[".rela.dyn"], sm[".text"], sm[".got"]
    except (KeyError, IndexError, struct.error) as exc:
        raise ValueError(f"incomplete ELF metadata: {exc}") from exc
    b, size = symbols[BINDING]
    need(size in MODES, f"unknown BINDING size {size:#x}")
    detected, stride = MODES[size]
    need(rel["type"] == 4 and rel["size"] % 24 == 0, "invalid .rela.dyn")
    slots = [
        a
        for a, info, v in struct.iter_unpack(
            "<QQq", data[rel["off"] : rel["off"] + rel["size"]]
        )
        if info == (8 if machine == 62 else 1027)
        and v == b
        and got["va"] <= a <= got["va"] + got["size"] - 8
    ]
    need(len(slots) == 1, f"expected one BINDING GOT relocation, found {len(slots)}")
    layout = Layout(
        hashlib.sha256(data).hexdigest(),
        actual,
        detected,
        b,
        size,
        slots[0],
        size - 8,
        stride,
        tuple(symbols[n][0] for n in INIT.values()),
    )
    for table, name in INIT.items():
        pc, n = symbols[name]
        pos = text["off"] + pc - text["va"]
        need(0 < n <= 4096 and pos + n <= len(data), f"invalid initializer {table}")
        try:
            _verify(data[pos : pos + n], pc, layout, table)
        except (uc.UcError, ValueError) as exc:
            raise ValueError(f"{table} at {pc:#x}: {exc}") from exc
    need(mode is None or mode == detected, f"expected {mode}, found {detected}")
    return layout


def linux_player_layout(vm, image, binding=None):
    """Verify the relocated Linux binding in the VM against the ELF and its initializers."""
    layout = player_layout(image, arch="x86_64")
    if binding is None:
        binding = vm.pick("::BindingStorage>::storage::BINDING")
    need(binding == layout.binding, "wrong Linux BINDING symbol")
    need(vm.rq(layout.got) == layout.binding, "wrong Linux BINDING relocation")
    return layout


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("images", nargs="+", type=Path)
    p.add_argument("--mode", choices=("eager", "lazy"))
    p.add_argument("--arch", choices=("x86_64", "aarch64"))
    args = p.parse_args()
    for image in args.images:
        try:
            r = player_layout(image, mode=args.mode, arch=args.arch)
        except (ValueError, OSError, struct.error, subprocess.CalledProcessError) as e:
            p.error(f"{image}: {e}")
        print(
            image,
            r.sha256,
            r.arch,
            r.mode,
            f"GOT={r.got:#x} BINDING={r.binding:#x}",
            f"size={r.size:#x} live=+{r.live:#x} stride={r.stride:#x}",
            *(
                f"{k}=+{r.table(k) - r.binding:#x}@{a:#x}"
                for k, a in zip(TABLES, r.initializers)
            ),
        )
