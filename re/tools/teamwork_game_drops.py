"""Ten M6 B entries. Use with the pinned LinuxElf and a fresh MiniEmu."""
from struct import pack

from v2_task_d12_calls import LinuxElf, MiniEmu, REPO_ROOT, check, x86c

# Fully qualified type suffix, borrow guard, ClassId caller, Any, bytes, slot 0, same-shape copies.
UI = (
    ("graphwar_lan_vbox::GraphwarLanVBox", 0x430860, 0x415020, 0x9511e8, 112, 0x3ba3e0, (0x419e10, 0x4db2e0)),
    ("graphwar_setup_control::GraphwarSetupControl", 0x42b440, 0x415560, 0x951248, 512, 0x3badf0, (0x41a5d0, 0x4dbab0)),
    ("effect_drawer::EffectDrawer", 0x42a1d0, 0x4138e0, 0x951168, 112, 0x3b9900, (0x419660, 0x4da8f0)),
    ("entity_drawer::EntityDrawer", 0x4218e0, 0x413450, 0x951188, 272, 0x3b9af0, (0x419850,)),
)
EVENT = 0x37d1d0
FREE = 0x528070
NIL = 1 << 63


def signature(elf, a, aliases):
    """Preserve slots, immediate operands, field offsets and all branch targets."""
    seq = []
    for i in elf.disasm_fde(a):
        target, operand = elf.rip_target(i), i.op_str
        if target is not None:
            operand = (operand.split("[rip")[0], target, elf.rel.get(target))
        elif (i.mnemonic.startswith("j") or i.mnemonic == "call") and operand.startswith("0x"):
            target = int(operand, 16)
            operand = target - a if a <= target < elf.fde_map[a] else aliases.get(target, target)
        seq.append((i.mnemonic, operand))
    return seq


def verify_type(elf, row, aliases):
    ty, guard, caller, vt, size, anchor, copies = row
    full = "graphwarrust::" + ty
    refs = [elf.rip_target(i) for i in elf.disasm_fde(guard)]
    check(elf.rel[vt] == anchor and (elf.u64(vt+8), elf.u64(vt+16)) == (size, 8), full)
    check(vt in refs and elf.decode_class_id_name(caller) == ty.split("::")[1], full)
    code = elf.disasm_fde(guard)
    check(any(x and x < 0x340000 and elf.rd(x, len(full)) == full.encode()
              and code[n+2].op_str == f"qword ptr [rsp + 0x38], {len(full):#x}"
              for n, x in enumerate(refs[:-2])), full)
    check(set(copies) <= elf.callees_of(caller), f"{caller:#x} missing {ty} drop")
    for va in copies:
        check(signature(elf, va, aliases) == signature(elf, anchor, aliases), f"{va:#x}: {ty}")
    # The slot-zero entries of both drawers were already outside M6 B.
    targets = (anchor,) + copies if anchor in (0x3ba3e0, 0x3badf0) else copies
    return {va: full for va in targets}


def widget(emu, addr, idx, last):
    # Replace only boundary calls. Run the decrements, map walks, vector loops
    # and both decisions on the refcounted Godot objects in the actual ELF.
    _, _, _, _, size, _, _ = UI[idx]
    root = emu.alloc(size)
    trace, expected = [], []
    def write(p, *words):
        emu.uc.mem_write(p, pack("<" + "Q"*len(words), *words))
    def out(u):
        return tuple(u.reg_read(reg) for reg in (x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX))
    emu.hooks[FREE] = lambda u: trace.append(out(u))

    def rc(offset, target):
        p = emu.alloc(24)
        write(root + offset, p)
        write(p, 1 if last else 2)
        emu.hooks[target] = lambda u: trace.append((target, out(u)[0]))
        if last:
            expected.append((target, root + offset))

    def table(offset, width):
        raw = emu.alloc(4*width + 20)
        ctrl = raw + 4*width
        write(root + offset, ctrl, 3, 2, 1)
        emu.uc.mem_write(ctrl, b"\0" + b"\xff"*15)
        if width == 64:
            particles = emu.alloc(96)
            write(ctrl-56, 2, particles, 1)
            expected.append((particles, 96, 8))
        expected.append((raw, 4*width+20, 16))

    rc((0x20, 0x158, 0x18, 0)[idx], 0x525030)
    if idx == 0:
        table(0x38, 48)
        for target, offset in ((0x403400, 0), (0x4041d0, 16)):
            emu.hooks[target] = lambda u, t=target: trace.append((t, out(u)[0]))
            expected.append((target, root + offset))
    elif idx == 1:
        stub = emu.alloc(8)
        write(0x9c18f0 + 0x418, stub)
        write(0x9c18f0 + 0x14f0, 1)
        emu.hooks[stub] = lambda u: trace.append(("destroy", out(u)[0]))
        emu.hooks[0x405d20] = lambda u: trace.append(("upcast", out(u)[0]))
        emu.hooks[0x88d750] = lambda u: trace.append(("unref",)) or int(last)
        emu.hooks[0x8cf3e0] = lambda _: 0
        for ident in (1, 2):
            write(root + 0x1c0 + 16*ident, ident, 100 + ident)
            expected.extend([("upcast", ident), ("unref",)])
            if last:
                expected.append(("destroy", ident))
        table(0x170, 24)
        table(0x1a0, 24)
        chat = emu.alloc(112)
        write(root+0x140, 2, chat, 2)
        write(chat, 0, 4, 19, 2, 5, 20, 2, 0, NIL, 21, 0, 7, 22, 3)
        expected.extend([(19, 4, 1), (20, 5, 1), (22, 7, 1), (chat, 112, 8)])
    elif idx == 2:
        table(0x30, 64)
        write(root, 4, 23, 3)
        expected.append((23, 16, 4))
        rc(0x60, 0x525830)
        rc(0x68, 0x525cb0)
    else:
        for n in range(5):
            table(0x18 + 48*n, 24 if n else 16)

    emu.call(addr, (root,))
    check(trace == expected, f"{addr:#x}/{last}: {trace} != {expected}")


def events(elf, emu):
    check(EVENT in elf.callees_of(0x37b940) and 0x37b940 in elf.callees_of(0x5041b0)
          and elf.callees_of(EVENT) == {FREE}, "GraphwarEvent deserialize chain")
    check(elf.fde_map[EVENT] - EVENT == 213 and elf.fde_map[0x3c9950]-0x3c9950 == 212, "FDE lengths")
    seen, buf = [], emu.alloc(72)
    emu.hooks[FREE] = lambda u: seen.append((u.reg_read(x86c.UC_X86_REG_RDI),
                                            u.reg_read(x86c.UC_X86_REG_RSI), u.reg_read(x86c.UC_X86_REG_RDX)))
    for tag, cap, opt in [(t, 11, 15) for t in range(74)] + [(6, NIL, 15), (35, 11, NIL)]:
        raw = 7 if tag == 62 else NIL + tag
        emu.uc.mem_write(buf, pack("<9Q", raw, cap, 27, 2, opt, 29, 4, 0, 0))
        expected = [(11, 7, 1)] if tag == 62 else []
        if tag in {3, 4, 6, 22, 29, 34, 35, *range(50, 56), 59, 60, 65, 70, 71} and cap != NIL:
            expected.append((27, cap, 1))
        if tag in (4, 35, 65) and opt != NIL:
            expected.append((29, opt, 1))
        for va in (EVENT, 0x3c9950):
            seen.clear()
            emu.call(va, (buf,))
            check(seen == expected, f"{va:#x}/tag {tag}: {seen} != {expected}")


def check_mac(elf):
    from capstone.x86 import X86_OP_MEM, X86_REG_RIP, X86_REG_RSP
    from macos_symbols import Mach, slices

    def displacements(seq):
        return {o.mem.disp for i in seq for o in i.operands if o.type == X86_OP_MEM
                and o.mem.base not in (X86_REG_RSP, X86_REG_RIP) and 0 <= o.mem.disp <= 512}

    m = Mach("x86_64", slices()["x86_64"])
    for row, va in zip(UI, (0x40cc0, 0x413f0, 0x40300, 0x404d0), strict=True):
        check(m.one(f"core::ptr::drop_glue::<graphwarrust::{row[0]}>") == va, row[0])
        check(displacements(elf.disasm_fde(row[5])) == displacements(elf.md.disasm(m.span(va), va)), row[0])
    check(len(m.names["core::ptr::drop_glue::<graphwarrust::graphwar_event::GraphwarEvent>"]) == 8,
          "macOS event witnesses")


def verify_game_drops(elf):
    emu = MiniEmu(elf)
    check_mac(elf)
    events(elf, emu)
    out = {EVENT: "graphwarrust::graphwar_event::GraphwarEvent"}
    # Distinct copies of Vec<ChatMessageEntry> cleanup and RawGd::drop in landing pads.
    aliases = {0x4191e0: 0x3b8740, 0x4da290: 0x3b8740, 0x418b10: 0x41d2e0}
    for a, b in aliases.items():
        check(signature(elf, a, {}) == signature(elf, b, {}), f"{a:#x} vs {b:#x}")
    for idx, row in enumerate(UI):
        entries = verify_type(elf, row, aliases)
        for addr in entries:
            for last in (False, True):
                widget(emu, addr, idx, last)
        out.update(entries)
    check(len(out) == 10, "M6 B drop count")
    # Reject a different class, swapped same-size tables, and the wrong Event dispatch.
    bad = [("obstacle_drawer::ObstacleDrawer", *UI[2][1:]), (*UI[2][:3], *UI[0][3:])]
    for row in bad:
        try:
            verify_type(elf, row, aliases)
        except RuntimeError:
            continue
        raise RuntimeError(f"wrong class accepted: {row}")
    emu.uc.mem_write(0x19fe9c, elf.rd(0x19fea0, 4))  # tag 3 uses tag 4's two-string arm
    try:
        events(elf, emu)
    except RuntimeError as error:
        check(str(error).startswith("0x37d1d0/tag 3:"), str(error))
        return out
    raise RuntimeError("wrong Event jump target accepted")


if __name__ == "__main__":
    result = verify_game_drops(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"))
    for addr, ty in sorted(result.items()):
        print(f"{addr:#x}\t{ty}")
