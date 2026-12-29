"""Static Location checks for level_place_order.

Use only references embedded in place_entity. Other methods in the same
file can change size and line numbers without changing this comparison.
The set of sites alone does not associate a borrow with its receiver.
"""

from hashlib import sha256
from struct import unpack

import capstone as cs

from android_grid import symbols
from campaign_layout_edges import open_player
from linux_oracle import LinuxOracle, _require as check
from macos_history import load
from macos_machine import MachMachine
from module_container_oracle import AndroidOracle
from player_machine import player_elf_machines
from turn_type_history import Historical, OLD
from windows_machine import WindowsMachine
from windows_pe_check import ORIGINAL_SHA256

FILE = b"src/graphwar_level_generator.rs"
OWNER = "graphwarrust::graphwar_level_generator::GraphwarLevelGenerator"
NAME = "place_entity"

# Ordered by source line. Bind each name at the Linux panic entry.
ORIGINAL = {
    "team": (208, 105),
    "write": (209, 108),
    "team.borrow": (211, 42),
    "write.borrow_mut": (229, 33),
    "read": (244, 108),
    "read.borrow": (246, 38),
    "read.again": (247, 48),
    "grid": (260, 113),
    "grid.borrow": (261, 49),
}
# Previous layout, with both extra lookups inside the outer loop.
PREVIOUS = {
    "team": (165, 90),
    "write": (168, 11),
    "team.borrow": (169, 27),
    "write.borrow_mut": (199, 23),
    "read": (184, 19),
    "read.borrow": (226, 28),
    "read.again": (227, 36),
    "grid": (192, 19),
    "grid.borrow": (193, 43),
}


def verify(sites, role):
    """Require all columns and within-group spacing, reporting each shift."""
    ref = PREVIOUS if role == "previous" else ORIGINAL
    check(set(sites) == set(ref), ("missing or extra site", sites))
    check(sorted(sites, key=sites.get) == sorted(ref, key=ref.get), ("order", sites))
    if role == "original":
        check(sites == ORIGINAL, ("original sites", sites))
    shifts = []
    groups = ((0, 9),) if role == "previous" else ((0, 4), (4, 7), (7, 9))
    for start, end in groups:
        entries = list(ref)[start:end]
        delta = sites[entries[0]][0] - ref[entries[0]][0]
        for name in entries:
            line, col = ref[name]
            check(
                sites[name] == (line + delta, col),
                ("line or column", role, name, sites[name], (line + delta, col)),
            )
        shifts.append(delta)
    return tuple(shifts)


def players(paths):
    """Reject duplicates across roles, including renamed inputs."""
    seen = {ORIGINAL_SHA256, OLD}
    elf = []
    result = {}
    for p in paths:
        with p.open("rb") as f:
            if f.read(2) != b"MZ":
                elf.append(p)
                continue
        stamp = sha256(p.read_bytes()).hexdigest()
        check(stamp not in seen, ("duplicate or original", p))
        seen.add(stamp)
        result[p] = "windows"
    for p, cpu in player_elf_machines(elf).items():
        result[p] = "linux" if cpu == 62 else "android"
    return result


def originals():
    """Pinned release and historical images, all containing this method."""
    yield "2.0.60", "linux", LinuxOracle(), 0x465A70, 0x72C
    m = AndroidOracle()
    [(p, n)] = [(a, n) for a, n, s in symbols(m) if s == OWNER + "::" + NAME]
    yield "2.0.60", "android", m, p, n
    for ver, cls, digest, rva in [
        ("2.0.60", WindowsMachine, ORIGINAL_SHA256, 0xD63D0),
        ("early", Historical, OLD, 0xF36B0),
    ]:
        m = cls()
        check(sha256(m.pe.data).hexdigest() == digest, ("Windows image", ver))
        p = m.method(OWNER.split("::")[1:], NAME, rva)
        yield ver, "windows", m, p, min(z for z in m.text if z > p) - p
    for ver, images in load()[0].items():
        for arch, img in images.items():
            p = img.one(f"<{OWNER}>::{NAME}")
            yield ver, arch, MachMachine(img), p, len(img.span(p))


def rebuilt(path, expected):
    tag, m, table = open_player(path)
    check(tag == expected, ("wrong platform", tag, expected))
    suffix = ("::GraphwarLevelGenerator::" + NAME, "::GraphwarLevelGenerator>::" + NAME)
    [p] = {pc for pc, name in table if name.endswith(suffix)}
    return m, p, min(z for z, name in table if z > p) - p


def refs(code, arm):
    for j, ins in enumerate(code):
        if not arm and ins.mnemonic == "lea":
            op = ins.operands[1].mem
            if ins.reg_name(op.base) == "rip":
                yield ins.address, ins.address + ins.size + op.disp
        elif arm and ins.mnemonic == "adr":
            yield ins.address, ins.operands[1].imm
        elif arm and ins.mnemonic == "adrp":
            reg = ins.operands[0].reg
            for t in code[j + 1 : j + 7]:
                if (
                    t.mnemonic == "add"
                    and t.operands[1].reg == reg
                    and t.operands[2].type == cs.CS_OP_IMM
                ):
                    off = t.operands[2]
                    yield (
                        ins.address,
                        ins.operands[1].imm + (off.imm << off.shift.value),
                    )
                    break
                if reg in t.regs_access()[1]:
                    break


def generator_refs(arch, m, entry, size):
    """Resolve candidate references after image loading and relocations."""
    arm = arch in ("arm64", "android")
    md = cs.Cs(cs.CS_ARCH_ARM64, 0) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    code = list(md.disasm(m.rd(entry, size), entry))
    regions = list(m.uc.mem_regions())

    def mapped(p, n):
        return any(lo <= p and p + n - 1 <= hi for lo, hi, _ in regions)

    used = {}
    for pc, slot in refs(code, arm):
        if not mapped(slot, 24):
            continue
        p, n, line, col = unpack("<QQII", m.rd(slot, 24))
        if n == len(FILE) and mapped(p, n) and m.rd(p, n) == FILE:
            used[pc] = (line, col)

    return used


def inspect(arch, m, entry, size, role):
    used = generator_refs(arch, m, entry, size)
    ref = PREVIOUS if role == "previous" else ORIGINAL
    check(
        len(used) == len(set(used.values())) == len(ref), ("place_entity sites", used)
    )
    sites = dict(zip(sorted(ref, key=ref.get), sorted(used.values()), strict=True))
    shifts = verify(sites, role)
    print(
        "place_entity",
        hex(entry),
        "line shifts",
        shifts,
        "references",
        " ".join(f"{pc:#x}->{row}:{col}" for pc, (row, col) in used.items()),
    )
    return sites
