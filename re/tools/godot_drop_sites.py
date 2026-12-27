#!/usr/bin/env python3
"""Recover 13 Linux 2.0.60 drop sites from FDEs, typed owners and the named Mac build."""

import argparse
from struct import pack

# (Linux type verification row, storage wrapper, Mac storage, Mac value).
UI = (
    (("graphwar_plane::GraphwarPlane", 0x429650, 0x414ba0, 0x9511c8, 272,
      0x3b9dc0, (0x419ac0, 0x4dad50)), 0x418fa0, 0x3fb80, 0x40920),
    (("graphwar_button::GraphwarButton", 0x427410, 0x415e80, 0x951148, 152,
      0x3ba1a0, (0x419bd0, 0x4db0a0)), 0x419030, 0x3fc10, 0x40a90),
    (("graphwar_function_input::GraphwarFunctionInput", 0x4299f0, 0x412a40, 0x951208, 128,
      0x3bb1d0, (0x41a8c0, 0x4dbe90)), 0x419310, 0x3fe50, 0x416c0),
)
METHOD = "godot_core::registry::method::ClassMethodInfo"
PARAM = "godot_core::registry::method::MethodParamOrReturnInfo"
PROPERTY = "godot_core::registry::info::property_info::PropertyInfo"
VARIANT = "godot_core::builtin::variant::Variant"
CALLBACK = "alloc::boxed::Box<dyn for<'a> core::ops::function::FnMut<(&'a str,), Output = ()>>"
OBSTACLE = "graphwarrust::obstacle_drawer::ObstacleDrawer"
RAW = "<godot_core::obj::raw_gd::RawGd<T> as core::ops::drop::Drop>::drop"
DROP = "core::ptr::drop_in_place::<{}>"
GAME = ("na:other", "drop-glue")
CORE = ("na:gdext-glue", "godot-core")
VEC = ("na:std-mono", "drop-glue")
ROWS = {
    0x419ac0: (*GAME, DROP.format("graphwarrust::" + UI[0][0][0])),
    0x419bd0: (*GAME, DROP.format("graphwarrust::" + UI[1][0][0])),
    0x4db0a0: (*GAME, DROP.format("graphwarrust::" + UI[1][0][0])),
    0x41a8c0: (*GAME, DROP.format("graphwarrust::" + UI[2][0][0])),
    0x419d00: (*GAME, DROP.format(OBSTACLE)),
    0x418b10: (*CORE, RAW),
    0x419430: (*VEC, DROP.format(f"alloc::vec::Vec<{CALLBACK}>")),
    0x3b9f60: (*CORE, DROP.format(METHOD)),
    0x4dae60: (*CORE, DROP.format(METHOD)),
    0x3c9d10: (*CORE, DROP.format(PARAM)),
    0x502400: (*CORE, DROP.format(PROPERTY) + " [family]"),
    0x502520: (*VEC, DROP.format(f"alloc::vec::Vec<{VARIANT}>")),
    0x502640: (*VEC, DROP.format(f"alloc::vec::Vec<{PARAM}>")),
}
PARAM_VECS = (0x3bb550, 0x3ca6a0, 0x4dc0a0, 0x502640)
FRAGMENTS = {0x4dadc3: 0x4dad50, 0x485638: 0x485630}

# (callee, owner FDE, exact direct calls). Include the related non-denominator FDEs.
SITES = (
    (0x419ac0, 0x412510, 0x4129fb),
    (0x419ac0, 0x414ba0, 0x414fdc),
    (0x419ac0, 0x418fa0, 0x418faf),
    (0x419bd0, 0x40f820, 0x40fd62),
    (0x419bd0, 0x415e80, 0x416312),
    (0x419bd0, 0x419030, 0x41903f),
    (0x419d00, 0x419ac0, 0x419b54, 0x419b96),
    (0x41a8c0, 0x410920, 0x410f23),
    (0x41a8c0, 0x412a40, 0x412f6a),
    (0x41a8c0, 0x419310, 0x41931e),
    (0x4db0a0, 0x40f820, 0x40fd32),
    (0x4db0a0, 0x415e80, 0x4162e2),
    (0x418b10, 0x417560, 0x417b81),
    (0x418b10, 0x418170, 0x418390),
    (0x418b10, 0x4183b0, 0x41876e, 0x418791),
    (0x418b10, 0x419d00, 0x419df4),
    (0x418b10, 0x41a5d0, 0x41a867, 0x41a87d),
    (0x419430, 0x419bd0, 0x419c70),
    (0x3b9f60, 0x3b7150, 0x3b71cd, 0x3b723f, 0x3b72b1, 0x3b7323, 0x3b7396,
     0x3b73ae, 0x3b73bd, 0x3b73cc, 0x3b73db, 0x3b73ea),
    (0x4dae60, 0x4d9830, 0x4d98a7, 0x4d98bd),
    (0x4dae60, 0x4d98d0, 0x4d994d, 0x4d99bf, 0x4d9a31, 0x4d9aa4, 0x4d9abc, 0x4d9acb, 0x4d9ada, 0x4d9ae9),
    (0x4dae60, 0x4d9b00, 0x4d9b77, 0x4d9b8d),
    (0x3c9d10, 0x3b9f60, 0x3b9fbd, 0x3ba0cc),
    (0x3c9d10, 0x3bb550, 0x3bb57d, 0x3bb5dd),
    (0x3c9d10, 0x3ca6a0, 0x3ca6cd, 0x3ca72d),
    (0x3c9d10, 0x4dae60, 0x4daebd, 0x4dafcc),
    (0x3c9d10, 0x4dc0a0, 0x4dc0cd, 0x4dc12d),
    (0x3c9d10, 0x502230, 0x50228d, 0x50239c),
    (0x3c9d10, 0x502640, 0x50266d, 0x5026cd),
    (0x3bb550, 0x3b9f60, 0x3ba109),
    (0x3ca6a0, 0x3d04b0, 0x3d0585),
    (0x3ca6a0, 0x3d05a0, 0x3d078d),
    (0x3ca6a0, 0x3d07a0, 0x3d0914),
    (0x4dc0a0, 0x4dae60, 0x4db009),
    (0x418fa0, 0x412510, 0x4129b9),
    (0x418fa0, 0x414ba0, 0x414f97),
    (0x419030, 0x40f820, 0x40fd20),
    (0x419030, 0x415e80, 0x4162cd),
    (0x419310, 0x410920, 0x410e28),
    (0x419310, 0x412a40, 0x412ea1),
    (0x4dad50, 0x412510, 0x4129cb),
    (0x4dad50, 0x414ba0, 0x414fac),
    (0x4dad50, 0x4b7380, 0x4b79c7),
    (0x4dbe90, 0x410920, 0x410ef6),
    (0x4dbe90, 0x412a40, 0x412f37),
    (0x419490, 0x41a8c0, 0x41a963, 0x41a9ae),
    (0x3bb0e0, 0x3b9f60, 0x3ba115),
)
# The same export paths clean up properties, variants and parameter lists.
EXPORTS = (
    (0x4de210, 0x4de369),
    (0x4de450, 0x4de698, 0x4de6a0, 0x4de679),
    (0x4de6e0, 0x4de92d, 0x4de935, 0x4de90e),
    (0x4de970, 0x4debb8, 0x4debc0, 0x4deb99),
    (0x4dec00, 0x4dedc7, 0x4dedcf, 0x4dedb5),
    (0x4dee10, 0x4defd1, 0x4defd9, 0x4defbf),
    (0x4df010, 0x4df258, 0x4df260, 0x4df239),
    (0x4df2a0, 0x4df4e8, 0x4df4f0, 0x4df4c9),
    (0x4df530, 0x4df6f1, 0x4df6f9, 0x4df6df),
    (0x4df730, 0x4df97d, 0x4df985, 0x4df95e),
    (0x4df9c0, 0x4dfb98, 0x4dfba0, 0x4dfb86),
    (0x4dfbe0, 0x4dfda1, 0x4dfda9, 0x4dfd8f),
    (0x4dfde0, 0x4e002d, 0x4e0035, 0x4e000e),
    (0x5005b0, 0x5007ae, 0x5007cc, 0x500782),
    (0x500b60, 0x500f18, 0x500f36, 0x500ed2),
    (0x500b60, 0x500f78, 0x500f96, 0x500eec),
    (0x502230, 0x502268, 0x5023ec, 0x5023e0),
    (0x502230, 0x5023d7),
)


def call_sites():
    sites = {}
    for a, caller, *pcs in SITES:
        sites.setdefault(a, {}).update(dict.fromkeys(pcs, caller))
    for caller, *pcs in EXPORTS:
        for a, pc in zip((0x502400, 0x502520, 0x502640), pcs):
            sites.setdefault(a, {})[pc] = caller
    return sites


def validate(ctx, starts):
    """Fast path for global_triage. No dependency on macOS or Unicorn here."""
    from value_sites import check_sites

    sites = call_sites()
    check_sites(ctx, sites, ())
    if len(ROWS) != 13 or set(sites).intersection(starts) != set(ROWS):
        raise ValueError("Godot drop denominator")
    starts = set(starts)
    for a in (*sites, 0x485630):
        lo, hi = ctx.fde_extent(a)
        if starts.intersection(range(lo + 1, hi)) != {p for p, fde in FRAGMENTS.items() if fde == a}:
            raise ValueError(f"{a:#x} interior starts")
    for (ty, _, _, vt, _, anchor, _), *_ in UI:
        if ctx.rel.get(vt) != anchor:
            raise ValueError(ty)
    return ROWS


def check_linux(elf):
    from teamwork_game_drops import check, signature, verify_type
    from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda

    aliases = {}
    # Only substitute previously verified callees. Keep field offsets, RIP slots and branches.
    for base, *copies in (
        (0x41d2e0, 0x418b10), (0x3ba2d0, 0x419d00, 0x4db1d0), (0x3ba130, 0x485630, 0x4db030),
        (0x3b89a0, 0x419430, 0x4da380), (0x3b8830, 0x419490, 0x4da3e0), (0x3b7460, 0x4d9ba0),
        (0x3c9d10, 0x502400, 0x8a1800), PARAM_VECS, (0x3bb0e0, 0x4dbda0, 0x502520), (0x3b9f60, 0x4dae60),
    ):
        for addr in copies:
            check(signature(elf, addr, aliases) == signature(elf, base, aliases), f"copy {addr:#x}")
            aliases[addr] = base
    for row, wrapper, *_ in UI:
        verify_type(elf, row, aliases)
        try:
            verify_type(elf, (*row[:-1], (wrapper,)), aliases)
        except RuntimeError as error:
            check(str(error) == f"{wrapper:#x}: {row[0]}", "storage must fail specifically on its body")
        else:
            raise RuntimeError("storage accepted as value")
    for p, owner in FRAGMENTS.items():
        check(any(i.address == p - 1 and i.size > 1 for i in elf.disasm_fde(owner)), f"fragment {p:#x}")

    # Button::drop cold copy is entered on allocation failure, before InstanceStorage exists.
    eh = elf.secs[".eh_frame"]
    fdes = parse_elf_eh_frame(elf.data, eh["offset"], eh["size"], eh["addr"])
    for caller, pad, field in ((0x40f820, 0x40fd2d, 0x78), (0x415e80, 0x4162da, 0x80)):
        lsda = fdes[caller][2]
        pads = parse_lsda(elf.rd(lsda, 2048), caller, lsda)
        [(lo, hi)] = [(a, b) for a, b, p, k in pads if p == pad and k == 1]
        code = {i.address: i for i in elf.disasm_fde(caller)}
        check((code[lo].op_str, code[lo + 5].op_str, hi - lo) == ("edi, 8", "esi, 0xc8", 16)
              and elf.rel[elf.rip_target(code[lo + 10])] == 0x91dd79
              and code[pad].op_str == f"rdi, [rsp + {field:#x}]"
              and code[pad + code[pad].size].op_str == "0x4db0a0", f"{pad:#x} allocation cleanup")

    path = elf.rd(elf.rel[0x952708], elf.u64(0x952710))
    check(path.endswith(b"/godot-core/src/meta/signature.rs"), "parameter source")
    for fn in (0x3d04b0, 0x3d05a0, 0x3d07a0):
        check(any(elf.rip_target(i) == 0x952708 for i in elf.disasm_fde(fn)), f"{fn:#x} location")
    for fn, vec, variants in ((0x3b9f60, 0x3bb550, 0x3bb0e0), (0x4dae60, 0x4dc0a0, 0x4dbda0),
                              (0x502230, 0x502640, 0x502520)):
        tail = [(i.mnemonic, i.op_str) for i in elf.disasm_fde(fn)[-8:-3]]
        check(tail == [("lea", "rdi, [rbx + 0x40]"), ("call", hex(vec)), ("add", "rbx, 0x58"),
                       ("mov", "rdi, rbx"), ("call", hex(variants))], f"{fn:#x} vector fields")


def check_mac():
    from macos_closures import direct_calls
    from macos_symbols import Mach, slices
    from teamwork_game_drops import check

    m = Mach("x86_64", slices()["x86_64"], extra_crates=(b"",))

    def named(a, ty):
        check(a in m.names.get(f"core::ptr::drop_glue::<{ty}>", ()), f"{a:#x} {ty}")

    def calls(a, *wanted):
        check(tuple(t for _, t in direct_calls(m, a) if t in wanted) == wanted, f"{a:#x} {wanted}")

    for row, _, storage, value in UI:
        ty = "graphwarrust::" + row[0]
        named(storage, f"godot_core::storage::single_threaded::InstanceStorage<{ty}>")
        named(value, ty)
        calls(storage, value)
        for method in ("create", "recreate"):
            calls(m.one(f"godot_core::registry::callbacks::{method}::<{ty}>"), storage, value)
    named(0x40bc0, OBSTACLE)
    named(0x40a20, "graphwarrust::function_drawer::FunctionDrawer")
    calls(0x40920, 0x40bc0, 0x40a20, 0x40bc0)
    image = "godot_core::gen::classes::image::re_export::Image"
    check(0x6c7e0 in m.names[RAW.replace("<T>", f"<{image}>")], "RawGd<Image>")
    calls(0x40bc0, 0x6c7e0)
    named(0x3f700, f"alloc::vec::Vec<{CALLBACK}>")
    named(0x3f2f0, f"core::option::Option<{CALLBACK}>")
    calls(0x40a90, 0x3f700)
    calls(0x416c0, 0x3f2f0, 0x3f2f0)
    named(0xdd730, PARAM)
    for a, ret, ty, params, variants in (
        (0x119c00, 0x1177e0, f"core::option::Option<{PARAM}>", 0x118620, 0x118550),
        (0x1345e0, 0x134860, PROPERTY, 0x1339f0, 0x133920),
    ):
        named(a, METHOD)
        named(ret, ty)
        named(params, f"alloc::vec::Vec<{PARAM}>")
        named(variants, f"alloc::vec::Vec<{VARIANT}>")
        calls(a, ret, 0xdd730, 0xdd730, ret, params, variants)
        calls(params, 0xdd730, 0xdd730)
    check(any(0xe2650 in a and f"SpecFromIter<{PARAM}," in n and "::param_names::" in n
              for n, a in m.names.items()), "parameter collection")
    named(0xdafa0, f"alloc::vec::Vec<{PARAM}>")
    calls(0xe2650, 0xdafa0)
    calls(0xdafa0, 0xdd730, 0xdd730)


def probe(elf):
    """Observe both occupied elements, free capacity, and separate Godot destructor slots."""
    from teamwork_game_drops import MiniEmu, check, x86c

    vm = MiniEmu(elf)
    obj, buf, stub = vm.alloc(128), vm.alloc(168), vm.alloc(64)
    binding = elf.rel[0x9ba6b0]
    log = []
    regs = (x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX)
    vm.hooks[0x528070] = lambda u: log.append(tuple(u.reg_read(reg) for reg in regs))
    vm.uc.mem_write(binding + 0x14f0, b"\x01")
    vm.hooks[0x8cf3e0] = lambda u: 0  # Godot thread check
    for slot, pc in ((0x1228, stub), (0x11e0, stub + 16), (0xa8, stub + 32)):
        vm.uc.mem_write(binding + slot, pack("<Q", pc))
        vm.hooks[pc] = lambda u, s=slot: log.append((s, u.reg_read(regs[0])))

    def fields(p):
        return [(0x1228, p + 16), (0x1228, p + 24), (0x11e0, p)]

    for addr in (0x3c9d10, 0x502400):
        log.clear()
        vm.call(addr, (buf,))
        check(log == fields(buf), f"metadata fields {addr:#x}")
    for addr in PARAM_VECS:
        for cap, count in ((0, 0), (3, 0), (3, 2)):
            log.clear()
            vm.uc.mem_write(obj, pack("<QQQ", cap, buf, count))
            vm.call(addr, (obj,))
            expected = [item for i in range(count) for item in fields(buf + i * 56)]
            if cap:
                expected.append((buf, cap * 56, 8))
            check(log == expected, f"param vec {addr:#x} {cap}/{count} {log}")

    variants = vm.alloc(72)
    args = pack("<QQQQQQ", 3, buf, 2, 3, variants, 2)
    params = fields(buf) + fields(buf + 56) + [(buf, 168, 8)]
    defaults = [(0xa8, variants), (0xa8, variants + 24), (variants, 72, 8)]
    for addr in (0x3bb0e0, 0x4dbda0, 0x502520):
        vm.uc.mem_write(obj, args[24:])
        log.clear()
        vm.call(addr, (obj,))
        check(log == defaults, f"variant vector {addr:#x}")
    for addr in (0x3b9f60, 0x4dae60, 0x502230):
        for present in (0, 1):
            vm.uc.mem_write(obj, pack("<Q", present) + bytes(56) + args)
            log.clear()
            vm.call(addr, (obj,))
            expected = [(0x1228, obj + 112)] + fields(obj + 8) * present + params + defaults
            check(log == expected, f"class method {addr:#x} return={present} {log}")


def main():
    from addr_probe import Ctx, ghidra_starts
    from teamwork_game_drops import LinuxElf, REPO_ROOT, check

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    path = REPO_ROOT / ".reference/game/libgraphwarrust.so"
    elf = LinuxElf(path)
    ctx = Ctx(path)
    starts = ghidra_starts() or []
    check(len(set(starts)) == len(starts) == 13263, "Linux denominator")
    validate(ctx, starts)
    check_linux(elf)
    check_mac()
    probe(elf)
    for a, row in sorted(ROWS.items()):
        print(hex(a), *row, sep="\t")


if __name__ == "__main__":
    main()
