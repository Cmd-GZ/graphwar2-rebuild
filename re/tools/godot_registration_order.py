"""Static x86-64 method registration order, Linux release vs. two unstripped player builds."""

from pathlib import Path
from collections import defaultdict, Counter
import argparse
import csv
import hashlib
import subprocess
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_OP_REG, X86_REG_RIP

import addr_probe
import classdb_sites as sites
import gdext_symbols as sym
from gdext_method_order import BEFORE, ORIGINAL
from pending_state_history import check_producer
from player_machine import player_elf_machines

ROOT = sites.ROOT.parent
ORIG = ROOT / ".reference/game/libgraphwarrust.so"
SETUP = "GraphwarSetupControl"
BUTTON = "GraphwarButton"
ORIG_SHA = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
SETUP_SEQ = ORIGINAL[SETUP]
md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True


def check(ok, desc):
    if not ok:
        raise ValueError(desc)


def one(rows):
    (value,) = rows
    return value


def rip(i):
    op = i.operands[-1]
    check(op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP, hex(i.address))
    return i.address + i.size + i.disp


def normal(ctx, pc):
    # Scan only to the first normal return. The few conditional branches in
    # original inlined registrars all target blocks past that return.
    buf = []
    if ctx.read(pc, 1) == b"\xc3":
        return []
    a, b = ctx.fde_extent(pc)
    check(a == pc, ("not a function start", hex(pc)))
    for i in md.disasm(ctx.read(a, b - a), a):
        if i.mnemonic == "ret":
            return buf
        buf.append(i)
    raise ValueError(("no return", hex(pc)))


def init_array(ctx):
    s = ctx.elf.sec(".init_array")
    return [ctx.rel.get(s["addr"] + off) for off in range(0, s["size"], 8)]


def access(i, idx, storage, player):
    op = i.operands[idx]
    if op.type != X86_OP_MEM:
        return None
    if player and i.reg_name(op.mem.base) == "r14":
        return i.disp
    if not player and op.mem.base == X86_REG_RIP:
        return i.address + i.size + i.disp - storage


def writer(ctx, pc, storage, driver, player):
    body = normal(ctx, pc)
    if player:
        check(
            any(
                i.mnemonic == "mov"
                and i.op_str.startswith("r14, qword ptr [rip")
                and ctx.rel.get(rip(i)) == storage
                for i in body
            ),
            ("storage", hex(pc)),
        )
    # First vector is methods, second is constants. Observe the actual indexed
    # writes, not the number or order of distinct closure addresses.
    got, refs = [], {}
    for k, i in enumerate(body):
        if i.mnemonic == "lea" and "[rip" in i.op_str:
            refs[i.operands[0].reg] = (i.address, rip(i))
        if i.mnemonic != "mov" or i.operands[0].type != X86_OP_MEM or i.operands[0].mem.scale != 8:
            continue
        off = len(got) * 24
        base = k - 2 if body[k - 1].mnemonic == "lea" else k - 1
        load, inc, store = body[base], body[k + 1], body[k + 2]
        mem = i.operands[0].mem
        check(
            load.mnemonic == "mov"
            and access(load, 1, storage, player) == off + 16
            and load.operands[0].reg == mem.base
            and inc.mnemonic == "inc"
            and inc.operands[0].reg == mem.index
            and store.mnemonic == "mov"
            and store.operands[1].reg == mem.index
            and access(store, 0, storage, player) == off + 24,
            ("callback vector", hex(i.address)),
        )
        got.append(refs[i.operands[1].reg])
    check(len(got) == 2 and ctx.read(got[1][1], 1) == b"\xc3", ("constants", hex(pc)))
    drive = normal(ctx, driver)
    if player:
        check(
            any(
                i.mnemonic == "mov"
                and i.op_str.startswith("r14, qword ptr [rip")
                and ctx.rel.get(rip(i)) == storage
                for i in drive
            ),
            ("driver storage", hex(driver)),
        )
    reads = [
        (k, access(i, 1, storage, player))
        for k, i in enumerate(drive)
        if i.mnemonic == "mov" and access(i, 1, storage, player) in (16, 24)
    ]
    check([r[1] for r in reads] == [24, 16], ("driver reads", hex(driver)))
    index = one(k for k, i in enumerate(drive) if i.mnemonic == "call" and i.operands[0].mem.index)
    call, inc, cmp_, jne = drive[index : index + 4]
    check(
        call.operands[0].mem.base == drive[reads[1][0]].operands[0].reg
        and inc.mnemonic == "add"
        and inc.operands[1].imm == 8
        and inc.operands[0].reg == call.operands[0].mem.index
        and cmp_.mnemonic == "cmp"
        and jne.mnemonic == "jne"
        and jne.operands[0].imm == call.address,
        ("driver loop", hex(driver)),
    )
    return got[0]


def pair(chunk):
    regs = {
        i.reg_name(i.operands[0].reg): rip(i)
        for i in chunk
        if i.mnemonic == "lea" and "[rip" in i.op_str
    }
    if "rdx" in regs and "rcx" in regs:
        return regs["rdx"], regs["rcx"]
    base = chunk[-1]
    check(
        base.mnemonic == "lea"
        and base.op_str.startswith("rdi, [rsp + ")
        and base.disp in (0x20, 0x60),
        "inline register info",
    )
    return tuple(
        one(
            rip(a)
            for a, b in zip(chunk, chunk[1:])
            if a.mnemonic == "lea"
            and a.op_str.startswith("rax, [rip")
            and b.mnemonic == "mov"
            and b.op_str == f"qword ptr [rsp + {off:#x}], rax"
        )
        for off in (base.disp + 0x78, base.disp + 0x80)
    )


def verify_pair(ctx, cls, name, addrs, evidence, profile=None):
    # In 1.99 the literal pair moves together, six bytes earlier.
    offsets = (0x29, 0x1C) if profile == "linux99" else (0x2F, 0x22)
    for role, addr, off in zip(("varcall", "ptrcall"), addrs, offsets, strict=True):
        got = (sites.literal(ctx, addr + off), sites.literal(ctx, addr + off + 21))
        check(
            got == (cls, name) and evidence[addr] == (cls, role),
            ("wrapper", role, hex(addr), got, cls, name),
        )


def strings(ctx, chunk, regs):
    args = {}
    for i in chunk:
        if i.mnemonic == "lea" and "[rip" in i.op_str:
            args[i.reg_name(i.operands[0].reg)] = rip(i)
        if (
            i.mnemonic == "mov"
            and i.operands[0].type == X86_OP_REG
            and i.operands[1].type == X86_OP_IMM
        ):
            args[i.reg_name(i.operands[0].reg)] = i.operands[1].imm
    return tuple(ctx.read(args[r], args[n]).decode() for r, n in regs)


def check_branch(ctx, cls, entry, branch, stop, init):
    # The slow leg initializes the class ID and rejoins before the next load.
    check(
        branch.mnemonic == "jne" and branch.operands[0].type == X86_OP_IMM,
        "conditional initializer",
    )
    target = branch.operands[0].imm
    _, end = ctx.fde_extent(entry)
    storage, expected = init[cls]
    check(stop < target < end, ("unexpected branch", hex(branch.address)))
    cold = iter(md.disasm(ctx.read(target, min(32, end - target)), target))
    if storage is not None:
        arg = next(cold)
        check(
            arg.mnemonic == "lea" and arg.op_str.startswith("rdi, [rip") and rip(arg) == storage,
            "ClassId pointer",
        )
    call, back = next(cold), next(cold)
    check(
        call.mnemonic == "call"
        and call.operands[0].type == X86_OP_IMM
        and call.operands[0].imm == expected,
        "initializer",
    )
    check(
        back.mnemonic == "jmp"
        and back.operands[0].type == X86_OP_IMM
        and back.operands[0].imm == branch.address + branch.size,
        "initializer return",
    )


def scan(ctx, classes, evidence, sinks, player, init):
    intern, register, export = sinks
    check(len(classes) == 12 and set(classes) == set(sites.api_table()), "class inventory")
    rows, seq, properties = [], {}, {}
    # The setup writer and four method calls are checked first as a positive control.
    for cls in [SETUP] + [c for c in classes if c != SETUP]:
        pc, storage, driver, thunk, orig_cb = classes[cls]
        ref, cb = writer(ctx, pc, storage, driver, player)
        if not player:
            check(cb == orig_cb, ("fixture callback", cls))
        if cls == SETUP and not player:
            check((pc, ref, cb) == (0x4BCE80, 0x4BCEE9, 0x4D98D0), "setup writer")
        blocks = [("methods", pc, ref, cb)]
        if ctx.read(thunk, 1) != b"\xc3":
            jmp = one(md.disasm(ctx.read(thunk, 6), thunk))
            check(jmp.mnemonic == "jmp" and cls == BUTTON, "export thunk")
            blocks.append(("exports", thunk, rip(jmp), ctx.rel[rip(jmp)]))
        for kind, origin, edge, entry in blocks:
            body = normal(ctx, entry)
            names, props, chunk, active = [], [], [], None
            if not player and body:
                check(sites.REGISTRARS[entry] == cls, ("classdb_sites", cls))
            for i in body:
                if i.mnemonic.startswith("j"):
                    check_branch(ctx, cls, entry, i, body[-1].address, init)
                if i.mnemonic != "call":
                    chunk.append(i)
                    continue
                target = i.operands[0].imm if i.operands[0].type == X86_OP_IMM else ctx.rel[rip(i)]
                if target == intern:
                    check(active is None, "second intern")
                    active = one(strings(ctx, chunk, [("rdi", "esi")]))
                    intern_pc = i.address
                    chunk = []
                elif target == register:
                    check(active is not None, "unexpected register")
                    vp = pair(chunk)
                    verify_pair(ctx, cls, active, vp, evidence, player)
                    names.append(active)
                    rows.append(
                        (
                            cls,
                            kind,
                            len(names),
                            active,
                            origin,
                            edge,
                            entry,
                            intern_pc,
                            i.address,
                            *vp,
                        )
                    )
                    active = None
                    chunk = []
                elif target == export:
                    prop, get, set_ = strings(
                        ctx, chunk, [("rdi", "esi"), ("rdx", "ecx"), ("r8", "r9d")]
                    )
                    check(
                        kind == "exports"
                        and [get, set_] == names[-2:] == ["get_" + prop, "set_" + prop],
                        prop,
                    )
                    props.append(prop)
                    rows.append(
                        (
                            cls,
                            "property",
                            len(props),
                            prop,
                            origin,
                            edge,
                            entry,
                            None,
                            i.address,
                            None,
                            None,
                        )
                    )
                    chunk = []
                else:
                    chunk.append(i)
            check(
                active is None and bool(body) == bool(names),
                ("incomplete callback", cls, kind),
            )
            seq[cls, kind] = tuple(names)
            if not body:
                rows.append((cls, kind, 0, "-", origin, edge, entry, None, None, None, None))
            if props:
                properties[cls] = tuple(props)
            if cls == SETUP and not player:
                check(
                    tuple(names) == SETUP_SEQ
                    and [r[8] for r in rows] == [0x4D9942, 0x4D99B4, 0x4D9A26, 0x4D9A99],
                    "setup positive control",
                )
    check(properties == {BUTTON: ("input_text", "long_press_input_text")}, properties)
    for cls, api in sites.api_table().items():
        check(
            Counter(seq[cls, "methods"] + seq.get((cls, "exports"), ()))
            == Counter(api["methods"].keys()),
            ("method inventory", cls),
        )
    wrapped = [a for r in rows for a in r[-2:] if a is not None]
    check(len(wrapped) == len(set(wrapped)) == len(evidence) == 50, "wrapper inventory")
    return seq, rows


def original():
    ctx = addr_probe.Ctx(str(ORIG))
    check(hashlib.sha256(ctx.elf.data).hexdigest() == ORIG_SHA, "original digest")
    check(
        [ctx.rel[s] for s in (0x9BAC98, 0x9BAB28, 0x9BAB30)] == [0x3C2530, 0x8A47A0, 0x8A0B80],
        "original GOT",
    )
    bindings = list(sites.sites(ctx))
    check(sites.render(bindings) == sites.OUT.read_text(), "stale classdb_bindings")
    evidence = {a: (cls, role) for a, cls, role, _, _, reg in bindings if reg}
    table = (ROOT / "re/fixtures/gdext_registration.tsv").read_text().splitlines()
    refs = list(csv.DictReader([table[1][2:], *table[2:]], delimiter="\t"))
    classes = {
        r["class"]: tuple(
            int(r[k], 16)
            for k in (
                "writer",
                "storage",
                "__register_methods",
                "properties_thunk",
                "methods_cb",
            )
        )
        for r in refs
        if r["system"] == "linux"
    }
    check(
        all(init_array(ctx).count(r[0]) == 1 for r in classes.values()),
        "original .init_array",
    )
    return (
        ctx,
        classes,
        evidence,
        (0x8A47A0, 0x8A0B80, 0x4DE210),
        None,
        {"GraphwarAdSwitch": (None, 0x4FFA53), "PlayerShowcase": (None, 0x4FF919)},
    )


def candidate(path, profile):
    ctx = addr_probe.Ctx(str(path))
    check_producer(profile, ctx.elf.data)
    names = defaultdict(set)
    for line in subprocess.check_output(
        ["nm", "-C", "--defined-only", str(path)], text=True
    ).splitlines():
        addr, _, name = line.split(" ", 2)
        names[name].add(int(addr, 16))
    inits = sym.player_initializers(names, init_array(ctx))
    classes, evidence, init = {}, {}, {}
    for name, pcs in names.items():
        if not name.startswith("<gw2_rebuild::") or not name.endswith(
            ">::__registration_storage::STORAGE"
        ):
            continue
        owner = name[1 : name.index(">")]
        crate, mod, cls = owner.split("::")
        if profile == "linux99" and cls in ("EntityDrawer", "GraphwarPlane"):
            ty = "<std::sync::once_lock::OnceLock<godot_core::meta::class_id::ClassId>>"
            ident = f"<{owner} as godot_core::obj::traits::GodotClass>::class_id"
            method = (
                f"{ty}::initialize::<{ty}::get_or_init<{ident}::{{closure#0}}>::{{closure#0}}, !>"
            )
            init[cls] = (one(names[ident + "::CLASS_ID"]), one(names[method]))
        storage = one(pcs)
        prefix = f"{crate}::{mod}" + sym.INIT
        group = names[prefix]
        check(len(group) == 4 and group <= set(inits), "player initializers")
        pc = one(
            a
            for a in group
            if any(
                i.mnemonic == "mov"
                and i.op_str.startswith("r14, qword ptr [rip")
                and ctx.rel.get(rip(i)) == storage
                for i in normal(ctx, a)
            )
        )
        driver = one(
            names[
                f"<{owner} as godot_core::obj::traits::cap::ImplementsGodotApi>::__register_methods"
            ]
        )
        thunk = one(names[f"godot_core::registry::callbacks::register_user_properties::<{owner}>"])
        classes[cls] = (pc, storage, driver, thunk, None)
        for role in ("ptrcall", "varcall"):
            for scope in (
                prefix + "::{closure#0}",
                f"<{owner} as godot_core::obj::traits::cap::ImplementsGodotExports>::__register_exports",
            ):
                for a in names.get(scope + "::" + role + "_fn", ()):
                    check(a not in evidence, "aliased wrapper")
                    evidence[a] = (cls, role)
    intern = one(
        names[
            "<godot_core::builtin::strings::string_name::StringName as core::str::traits::FromStr>::from_str"
        ]
    )
    register = one(
        names["<godot_core::registry::method::ClassMethodInfo>::register_extension_class_method"]
    )
    export = one(
        a
        for name, pcs in names.items()
        if name.startswith(
            "godot_core::registry::godot_register_wrappers::register_export::<gw2_rebuild::graphwar_button::"
        )
        for a in pcs
    )
    return ctx, classes, evidence, (intern, register, export), profile, init


def differences(orig, player):
    check(orig.keys() == player.keys(), "callback roster")
    ret = {}
    for key, names in orig.items():
        other = player[key]
        check(Counter(names) == Counter(other), ("inventory", key))
        if names != other:
            ret[key] = next(i for i, (a, b) in enumerate(zip(names, other, strict=True), 1) if a != b)
    return ret


def negative(src, orig):
    ctx, _, evidence, _, _, _ = src

    def rejects(fn, reason):
        try:
            fn()
        except ValueError as err:
            check(reason in str(err), err)
            return
        raise ValueError(("accepted negative", reason))

    key = (SETUP, "methods")
    first, second, *tail = orig[key]
    check(
        differences(orig, orig | {key: (second, first, *tail)}) == {key: 1},
        "order-insensitive comparison",
    )
    rejects(lambda: differences(orig, orig | {key: (first, first, *tail)}), "inventory")
    rejects(
        lambda: verify_pair(ctx, SETUP, first, (0x4C1900, 0x4C14E0), evidence),
        "wrapper",
    )
    rejects(lambda: writer(ctx, 0x4BCE80, 0x9C0E80 + 24, 0x4B88D0, False), "callback vector")
    print(
        "controls OK: same-set swap detected, duplicate/missing, mismatched wrapper and wrong vector rejected"
    )


REFERENCE_GAPS = {
    (SETUP, "methods"): 1,
    ("GraphwarRootNode", "methods"): 2,
    (BUTTON, "methods"): 1,
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--profile", choices=("linux96v0", "linux99"), required=True)
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--details", action="store_true")
    args = ap.parse_args()
    check(
        set(player_elf_machines((args.baseline, args.player)).values()) == {62},
        "Linux x86_64 players",
    )
    src = original()
    orig, rows = scan(*src)
    check(
        all(orig[cls, "methods"] == order for cls, order in ORIGINAL.items()),
        "original callback order",
    )
    negative(src, orig)
    if args.details:
        print(
            "image class role index name writer_or_thunk lea_or_jmp_slot callback intern register varcall ptrcall"
        )
        show("original", rows)
    for image, path, want in (
        ("baseline", args.baseline, REFERENCE_GAPS),
        ("candidate", args.player, {}),
    ):
        built = candidate(path, args.profile)
        seq, records = scan(*built)
        diff = differences(orig, seq)
        if args.details:
            show(image, records)
        print(
            args.profile,
            image,
            hashlib.sha256(built[0].elf.data).hexdigest(),
            "first difference by class (one-based)",
            diff,
        )
        check(diff == want, (image, "order", diff, want))
        target = BEFORE if image == "baseline" else ORIGINAL
        check(
            all(seq[cls, "methods"] == order for cls, order in target.items()),
            (image, "method permutation"),
        )
    print(
        "Per image: 12 classes, 21 regular methods, 4 accessors, 2 properties, 50 distinct wrappers"
    )


def show(label, records):
    for row in records:
        print(label, *row[:4], *(hex(n) if n is not None else "-" for n in row[4:]))


if __name__ == "__main__":
    main()
