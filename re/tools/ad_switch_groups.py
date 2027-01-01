"""Check GraphwarAdSwitch macro sites, v0 marks and static Linux registrations."""

import argparse
import csv
from pathlib import Path
import re
from struct import pack, unpack, unpack_from
from subprocess import check_output

import capstone as cs
from desktop_history_vm import file_slots
import godot_registration_order as order
from impl_godot_ordinals import class_marks, ordinal
from impl_groups import ARCHS, field
from itch_reference import ROOT, require
from macos_symbols import images

MODULE, CLS = "graphwar_ad_switch", "GraphwarAdSwitch"
FILE = f"src/{MODULE}.rs".encode()
INITS = ("Struct", "writer", "InherentImpl", "ITraitImpl")
DRIVERS = ("__register_methods", "__register_constants")
SUFFIX = {
    "CLASS_ID": "10GodotClass8class_id8CLASS_ID",
    "default_get_virtual": "9UserClass22___default_virtual_call10virtual_fn",
    "storage": "22___registration_storage7STORAGE",
    "__register_methods": "18ImplementsGodotApi18___register_methods",
    "__register_constants": "18ImplementsGodotApi20___register_constants",
    "get_virtual": "22ImplementsGodotVirtual14___virtual_call10virtual_fn",
}
TARGET = ("X", "Xs4_", "Msb_", "Xsc_", "Xsc_", "Xsk_")
EXPECTED = {
    "original": (7, 14, 45, TARGET),
    "baseline": (47, 86, 75, ("Xs_", "Xs5_", "Msh_", "Xsi_", "Xsi_", "Xsc_")),
    "candidate": (47, 67, 88, TARGET),
    "swap": (47, 75, 91, ("Xs_", "Xs5_", "Msc_", "Xsd_", "Xsd_", "Xsl_")),
    "join": (47, 78, 67, ("X", "Xs4_", "Msg_", "Xsh_", "Xsh_", "Xsb_")),
}


def fixture(name, column, value):
    lines = (ROOT / f"fixtures/gdext_{name}.tsv").read_text().splitlines()
    rows = csv.DictReader([lines[1][2:], *lines[2:]], delimiter="\t")
    return order.one(r for r in rows if r["class"] == CLS and r[column] == value)


def markers(rows):
    result = {}
    for role, suffix in SUFFIX.items():
        hits = [(int(a, 16), mark) for a, mark, name in rows if name.endswith(suffix)]
        require(len(hits) == 1, ("missing or duplicate mark", role, hits))
        result[role] = hits[0]
    return result


def symbols(listing, crate):
    path = r"NtCs[0-9a-zA-Z]+_" + field(crate) + field(MODULE)
    owner = path + r"NtB[0-9a-zA-Z]*_" + field(CLS)
    rows = re.findall(
        r"^([0-9a-f]+) [tTdD] _?_RNv(?:Nv)?([MX](?:s[0-9a-zA-Z]*_)?)"
        + owner
        + r"(\w+)(?:\.llvm\.\d+)?$",
        listing,
        re.M,
    )
    data = markers(rows)
    require(len(rows) == len({a for a, _, _ in rows}) == len(SUFFIX), "extra or aliased symbol")
    anchors = class_marks(listing, crate)[MODULE, CLS]
    require(anchors == (data["CLASS_ID"][1], data["storage"][1]), "class anchors")
    for i, row in enumerate(rows):
        for altered in (rows + [row], rows[:i] + rows[i + 1 :]):
            try:
                markers(altered)
            except ValueError as err:
                require("missing or duplicate mark" in str(err), err)
            else:
                raise ValueError(("accepted missing/duplicate symbol", row))

    head = r"^([0-9a-f]+) [tT] _?_RNv"
    tail = path + r"(s[0-9a-zA-Z]*_)?1__6___init12___inner_init"
    raw = re.findall(head + "NvNv" + tail + "$", listing, re.M)
    wrappers = re.findall(head + "NCNvNvNv" + tail + r"0(s_)?10(ptr|var)call_fn$", listing, re.M)
    init = {int(a, 16): ordinal("M" + n) for a, n in raw}
    require(len(raw) == len(init) == len(set(init.values())) == 4, ("initializers", init))
    require(len(wrappers) == len({r[0] for r in wrappers}) == 4, "wrapper count")
    roles = {(c, t) for c in ("", "s_") for t in ("ptr", "var")}
    require({(c, t) for _, _, c, t in wrappers} == roles, "wrapper roles")
    return data, init, {int(a, 16): ordinal("M" + n) for a, n, _, _ in wrappers}


def location(md, code, pc, slots):
    last, hits = None, []
    for ins in md.disasm(code, pc):
        if ins.mnemonic == "lea" and "[rip" in ins.op_str:
            addr = order.rip(ins)
        elif (
            last
            and last.mnemonic == "adrp"
            and ins.mnemonic == "add"
            and last.operands[0].reg == ins.operands[1].reg
            and ins.operands[2].type == cs.arm64.ARM64_OP_IMM
        ):
            addr = last.operands[1].imm + ins.operands[2].imm
        else:
            addr = None
        if addr in slots:
            hits.append(slots[addr])
        last = ins
    require(len(hits) == 1, ("macro site", hex(pc), hits))
    return hits[0]


def verify(label, case, entries, slots, site, syms=None, array=None):
    struct, api, trait, expected = EXPECTED[case]
    want = [(struct, 10), (api, 1), (api, 1), (trait, 1), (api, 1), (api, 1)]
    require(sorted(slots.values()) == sorted(set(want)), (label, slots))
    actual = [site(entries[role]) for role in INITS + DRIVERS]
    require(actual == want, (label, actual))
    marks, anon, linked = "unavailable", "-", "-"
    require((syms is None) == (label == "linux"), (label, "v0 evidence"))
    if syms is not None:
        data, init, wrappers = syms
        marks = tuple(mark for _, mark in data.values())
        require(marks == expected, (label, marks))
        anon = tuple(init[entries[k]] for k in INITS)
        start = int(case != "original")
        order_ = (0, 1, 2, 3) if api < trait else (0, 2, 3, 1)
        require(anon == tuple(i + start for i in order_), (label, anon))
        require(set(wrappers.values()) == {anon[1]}, (label, "writer mismatch"))
    if array is not None:
        require(all(array.count(entries[k]) == 1 for k in INITS), "init array")
        linked = sorted(INITS, key=lambda k: array.index(entries[k]))
        indices = (
            (2, 1, 0, 3) if case == "original" else (1, 2, 3, 0) if api < trait else (3, 1, 2, 0)
        )
        require(linked == [INITS[i] for i in indices], (label, "link order", linked))
    print(
        label,
        "sites",
        actual[:1] + actual[2:4],
        "marks",
        marks,
        "anonymous",
        anon,
        "init_array",
        linked,
    )


def mac(arch, image):
    label = "macos-" + arch
    row = fixture("registration", "system", label)
    entries = {k: int(row[k], 16) for k in INITS + DRIVERS}
    listing = check_output(["llvm-nm", "--defined-only", "-"], input=image.data).decode()
    syms = symbols(listing, "graphwarrust")
    for role in ("storage", *DRIVERS, "get_virtual", "default_get_virtual"):
        source = (
            row[role]
            if role in ("storage", *DRIVERS)
            else fixture("virtuals", "resolver", role)[label]
        )
        require(syms[0][role][0] == int(source, 16), (label, role))

    rebases = check_output(
        ["llvm-objdump", "--macho", "--dyld-info", "--rebase", "-"],
        input=image.data,
    )
    slots = {}
    for p, pair in file_slots(rebases.decode()).items():
        raw, size, line, col = unpack_from("<QQII", image.data, p)
        if pair:
            require(raw == pair[0], ("Mach-O rebase", hex(p)))
            raw = pair[1]
        if size == len(FILE) and image.data[raw : raw + size] == FILE:
            slots[p] = line, col
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arch == "arm64" else order.md
    md.detail = True
    verify(
        label, "original", entries, slots, lambda pc: location(md, image.span(pc), pc, slots), syms
    )


def linux(profile=None, case="original", path=None, reference=None):
    src = order.original() if not path else order.candidate(path, profile)
    ctx, classes = src[:2]
    seq, rows = order.scan(*src)
    require(seq[CLS, "methods"] == ("are_ads_enabled", "get_ad_unit_id"), "methods")
    if reference is not None:
        require(seq == reference, (profile, case, "registration order"))
    slots = {
        p: unpack("<II", ctx.read(p + 16, 8))
        for p, v in ctx.rel.items()
        if ctx.read(v, len(FILE)) == FILE and ctx.read(p + 8, 8) == pack("<Q", len(FILE))
    }

    def site(pc):
        start, end = ctx.fde_extent(pc)
        require(start == pc, ("function start", hex(pc)))
        return location(order.md, ctx.read(pc, end - pc), pc, slots)

    if path:
        label = profile + "/" + path.stem
        listing = check_output(["llvm-nm", "--defined-only", path], text=True)
        syms = symbols(listing, "gw2_rebuild")
        data, init, wrappers = syms
        writer, storage, driver = classes[CLS][:3]
        require((storage, driver) == (data["storage"][0], data[DRIVERS[0]][0]), "driver")
        require(wrappers.keys() == {a for r in rows if r[0] == CLS for a in r[-2:]}, "callbacks")
        entries = {"writer": writer, **{k: data[k][0] for k in DRIVERS}}
        require(writer in init, (label, "writer missing"))
        api = site(writer)
        for pc in init.keys() - {writer}:
            loc = site(pc)
            role = "Struct" if loc[1] == 10 else "InherentImpl" if loc == api else "ITraitImpl"
            require(role not in entries, (label, role))
            entries[role] = pc
    else:
        label, syms = "linux", None
        row = fixture("registration", "system", label)
        entries = {k: int(row[k], 16) for k in INITS + DRIVERS}
    verify(label, case, entries, slots, site, syms, order.init_array(ctx))
    return seq


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    profiles = ("linux96v0", "linux99")
    for profile in profiles:
        cli.add_argument(
            "--" + profile, type=Path, required=True, help="baseline.so and candidate.so"
        )
    cli.add_argument("--controls", type=Path, help="optional 1.99 swap.so, join.so and both.so")
    args = cli.parse_args()
    jobs = [
        (p, k, getattr(args, p) / (k + ".so")) for p in profiles for k in ("baseline", "candidate")
    ]
    if args.controls:
        jobs += [
            ("linux99", k, args.controls / (n + ".so"))
            for n, k in (("swap", "swap"), ("join", "join"), ("both", "candidate"))
        ]
    require(set(order.player_elf_machines([p for _, _, p in jobs]).values()) == {62}, "x86-64 builds")
    print("marks", *SUFFIX, "| anonymous", *INITS)
    ref = linux()
    slices = images()
    require(slices.keys() == set(ARCHS), "Mac architecture coverage")
    for arch, image in slices.items():
        mac(arch, image)
    for job in jobs:
        linux(*job, ref)
    print(
        "Linux static registration",
        ref[CLS, "methods"],
        "| single-change controls",
        "checked" if args.controls else "not supplied",
    )


if __name__ == "__main__":
    main()
