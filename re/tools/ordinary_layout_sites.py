"""Images, method addresses and balance registers for ordinary_layout."""

import subprocess
from hashlib import sha256
from typing import NamedTuple

from android_grid import symbols
from campaign_dispatch import calls, function_insns
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from crossarch_emu import A64
from level_shims import ROOT, read
from linux_oracle import REF_DIR
from linux_oracle import _require as check
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from module_container_oracle import AndroidOracle
from player_machine import AX, Machine, player_elf_machines, rustc_196
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
from windows_machine import WindowsMachine
from windows_pe_check import ORIGINAL_SHA256, load_dll

X0 = arm.UC_ARM64_REG_X0
# (before abs_diff, counter registers, cross-team verdict, register).
# Players can fold the last bit into the return branch. Only the originals
# are independently observed there.
ORIGINALS = {
    "linux": (0x4668F3, (x86.UC_X86_REG_R13, x86.UC_X86_REG_R15), 0x46657A, AX),
    "windows": (
        0x1800D740F,
        (x86.UC_X86_REG_ESI, x86.UC_X86_REG_R14D),
        0x1800D708B,
        x86.UC_X86_REG_ESI,
    ),
    "android": (0x3DBDF0, (X0 + 27, X0 + 28), 0x3DBF7C, X0 + 22),
    "mac_x86": (0x17B883, (x86.UC_X86_REG_R12D, x86.UC_X86_REG_R13D), 0x17B9FF, AX),
    "mac_arm": (0x822E8, (X0 + 27, X0 + 28), 0x82474, X0 + 22),
}


class Methods(NamedTuple):
    outer: int
    custom: int
    terrain: int
    layout: int
    make: int
    calc: int
    soldier: int
    team: int
    get: int
    hasher: int
    alloc: int
    dealloc: int
    start: int | None = None


def original_dispatch(tag, f):
    def rows(file):
        selected = [r for r in read(ROOT / file) if r["level"] == "default"]
        check(len(selected) == 2, ("ordinary callback count", file))
        return {r["role"]: r for r in selected}

    vt = rows("level_shims.tsv")
    refs = vt if tag == "windows" else rows("campaign_callbacks.tsv")
    roles = ("terrain", "layout")
    bodies = [
        int(refs[k]["windows_body" if tag == "windows" else tag], 16) for k in roles
    ]
    check(bodies == [f.terrain, f.layout], (tag, "callback addresses", bodies))
    [call] = {int(refs[k][tag + "_call"], 16) for k in roles}
    return (call, *(int(vt[k][tag + "_vt"], 16) for k in roles))


def players(paths):
    tags, elf = {}, []
    seen = {ORIGINAL_SHA256}
    for path in paths:
        with path.open("rb") as src:
            is_pe = src.read(2) == b"MZ"
        if not is_pe:
            elf.append(path)
            continue
        digest = sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, ("duplicate or original", path))
        seen.add(digest)
        tags[path] = "windows"
    tags.update(
        {
            p: ("linux" if cpu == 62 else "android")
            for p, cpu in player_elf_machines(elf).items()
        }
    )
    return tags


def load(tag, path):
    if tag == "linux":
        return Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=not path)
    if tag == "windows":

        class DLL(WindowsMachine):
            @staticmethod
            def specimen():
                return load_dll(path, expect_sha=False)

        m = DLL() if path else WindowsMachine()
        raw = subprocess.check_output(
            ["nm", "-C", "--defined-only", m.pe.path], text=True
        )
        check(m.pe.path.read_bytes() == m.pe.data, "changed DLL")
        m.symbols = [
            (int(w[0], 16), w[2])
            for ln in raw.splitlines()
            if len(w := ln.split(maxsplit=2)) == 3 and w[1] in ("t", "T")
        ]
        m.relative_slots = {}
        data = m.pe.data
    elif tag == "android":
        m = A64(path) if path else AndroidOracle()
        text = symbols(m)
        m.symbols = [(a, n) for a, _, n in text]
        m.lengths = {a: s for a, s, _ in text}
        data = m.data
    else:
        arch = {"mac_arm": "arm64", "mac_x86": "x86_64"}[tag]
        data = slices()[arch]
        m = MachMachine(Mach(arch, data, extra_crates=(b"rustc",)), lse=True)
        m.symbols = [(p, n) for n, ps in m.image.names.items() for p in ps]
    print(tag, sha256(data).hexdigest())
    return m


def arm_body(m, pc):
    return list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(m.rd(pc, m.lengths[pc]), pc))


def resolve(tag, m, path):
    if tag == "linux" and not path:
        check(m.rq(0x9BAC98) == 0x3C2530, "Linux GOT")
        return Methods(
            0x4747D7,
            0x466D20,
            0x466C20,
            0x4661A0,
            0x466C40,
            0x467530,
            0x46E580,
            0x46E7A0,
            0x3C2120,
            0x47DEC0,
            0x528060,
            0x528070,
        )

    def targets(pc):
        if tag == "android":
            return [int(arg[1:], 0) for _, _, op, arg in arm_body(m, pc) if op == "bl"]
        return [dst for _, _, dst in calls(m, pc)]

    def matching(suffix):
        return {p for p, n in m.symbols if n.endswith(suffix)}

    legacy = bool(matching("::GraphwarTeamManager::get_team"))
    if path and legacy:
        check(tag == "linux" and rustc_196(path), "legacy player")

    def one(suffix):
        found = matching(suffix.replace(">::", "::") if legacy else suffix)
        check(len(found) == 1, (tag, suffix, found))
        return found.pop()

    prefix = "::GraphwarLevelGenerator>::"
    start = None
    if tag.startswith("mac"):
        outer = 0x8B600 if m.arm else 0x18503C
        start = one("::GraphwarGameStateManager>::start_game")
    else:
        outer = one(prefix + "generate_level")
    calc = one("::GraphwarPathCalculator>::calculate_paths")
    get = one("::GraphwarTeamManager>::get_team")
    if legacy:
        # Two closures share their demangled name. Only layout calls calculate_paths.
        entries = {
            pc: targets(pc)
            for pc in matching("::GraphwarLevelGenerator::generate_level::{{closure}}")
        }
        [layout] = [p for p, dst in entries.items() if calc in dst]
        [terrain] = set(entries) - {layout}
        getters = matching("::GraphwarModuleContainer::get_module_wk")
        soldier, team = [p for p in entries[layout] if p in getters]
        [hasher] = matching("::BuildHasher::hash_one") & set(targets(get))
    else:
        terrain, layout = [
            one(prefix + "generate_level::{closure#" + i + "}") for i in "01"
        ]
        crate = "gw2_rebuild" if path else "graphwarrust"
        soldier, team = [
            one(
                f"::GraphwarModuleContainer>::get_module_wk::<{crate}::graphwar_{x.lower()}_manager::Graphwar{x}Manager>"
            )
            for x in ("Soldier", "Team")
        ]
        hasher = one("::hash_one::<&u32>")
    if tag in ("android", "windows"):
        if not path:
            getters = (
                (0x4A2D38, 0x4A43DC) if tag == "android" else (0x180052470, 0x180053910)
            )
            check((soldier, team) == getters, (tag, "original module lookups"))
        selected = [p for p in targets(layout) if p in (calc, soldier, team, get)]
        check(
            selected == [calc, soldier, team, get, get], (tag, "layout calls", selected)
        )
    return Methods(
        outer,
        one(prefix + "generate_level_custom"),
        terrain,
        layout,
        one(prefix + "generate_terrain"),
        calc,
        soldier,
        team,
        get,
        hasher,
        one("__rustc::__rust_alloc"),
        one("__rustc::__rust_dealloc"),
        start,
    )


def counters(tag, m, layout):
    """Recognise counts before abs_diff and max / 100. Fail on unfamiliar codegen."""
    if tag == "android":
        seq = arm_body(m, layout)
        [i] = [
            i
            for i, (_, _, op, _) in enumerate(seq)
            if op == "umull"
            and any(z == "movk" and "#0x51eb" in a for _, _, z, a in seq[i - 4 : i])
        ]
        window = seq[i - 7 : i]
        [(pc, names)] = [
            (a, w.split(", ")[1:])
            for a, _, op, w in window
            if op == "subs" and w.count("w") == 3
        ]
        check(
            any(
                op == "csel" and set(names) == set(w.split(", ")[1:3])
                for _, _, op, w in window
            ),
            ("max", window),
        )
        regs = tuple(X0 + int(z[1:]) for z in names)
        check(
            len(regs) == 2 and all(X0 <= r <= X0 + 28 for r in regs),
            "ARM counter registers",
        )
        return pc, regs
    seq = list(function_insns(m, layout))
    [i] = [
        j
        for j, x in enumerate(seq)
        if x.mnemonic == "imul" and x.op_str.endswith("0x51eb851f")
    ]
    a, b, c, d, e, f = seq[i - 6 : i]
    check(
        [z.mnemonic for z in (a, b, c, d)] == ["mov", "sub", "mov", "sub"]
        and {e.mnemonic, f.mnemonic} == {"cmova", "cmovb"},
        "unsigned abs_diff",
    )
    check(
        a.operands[0].reg == b.operands[0].reg
        and c.operands[0].reg == d.operands[0].reg
        and a.operands[1].reg == d.operands[1].reg
        and c.operands[1].reg == b.operands[1].reg,
        "counter registers",
    )
    regs = tuple(
        getattr(x86, "UC_X86_REG_" + x.reg_name(x.operands[1].reg).upper())
        for x in (a, c)
    )
    return a.address, regs
