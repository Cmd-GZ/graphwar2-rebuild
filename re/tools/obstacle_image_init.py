#!/usr/bin/env python3
"""Check the initial LA8 image at GraphwarPlane construction.

Run the Linux and Android init entries with engine stubs. In the other
originals and Linux players, run the call and both return branches in
isolation. Stop before panic.
"""

from struct import pack, unpack

from unicorn import UC_HOOK_CODE

from campaign_dispatch import calls, function_insns
from legacy_room import comparison_images
from linux_oracle import LinuxOracle, _require as check
from macos_machine import MachMachine, STACK, x86
from macos_symbols import Mach, slices
from module_container_oracle import AndroidOracle, a64c
from plane_init_oracle import Init
from player_machine import AX, CX, DI, DX, IP, R8, SI, SP, Machine
from windows_machine import WindowsMachine

ARGS = [1000, 600, 0, 1]
OWNER = b"src/obstacle_drawer.rs"
OLD_TEXT = b"ObstacleDrawer: create initial LA8 image"
INIT = "::GraphwarPlane as godot_core::gen::classes::control::re_export::IControl>::init"


def location(m, addr):
    name, n, line, column = unpack("<QQII", m.rd(addr, 24))
    check(n == len(OWNER) and m.rd(name, n) == OWNER, "wrong creator")
    check(line and column, "missing source location")
    return line, column


class MissingImage(Init):
    def image(self):
        super().image()
        self.e.wr(self.out(), bytes(8))


def original(m):
    class Stop(Exception):
        pass

    v = MissingImage(m)
    target = 0x836D74 if v.arm else 0x925410
    expected = (0x4BDBA0, 0x8535F8) if v.arm else (0x4B79A0, 0x954EA0)

    def stop(u, *_):
        ret = u.reg_read(a64c.UC_ARM64_REG_LR) if v.arm else m.rq(u.reg_read(SP))
        site = v.arg(0)
        check((ret, site) == expected, "initial image unwrap")
        check(location(m, site) == (37, 97), "wrong original source line")
        raise Stop

    v.uc.hook_add(UC_HOOK_CODE, stop, begin=target, end=target)
    try:
        v.run(-1)
    except Stop:
        check(v.row["image"] == ARGS and v.row["children"] == [[10, 21], [10, 22], [10, 23]])
        print("Android" if v.arm else "Linux", hex(target), "obstacle_drawer.rs:37:97")
        return v.row
    raise AssertionError("missing image accepted")


def fragment(m, start, create, after, ok, error, *, previous=False):
    win = isinstance(m, WindowsMachine)
    arm = isinstance(m, MachMachine) and m.arm
    ip, sp = (m.pc, m.sp) if arm else (IP, SP)
    if win:
        stack, location_reg = m.SP - 8, CX
    elif isinstance(m, MachMachine):
        stack, location_reg = STACK, m.args[0]
    else:
        stack = m.STACK_BASE + m.STACK_SIZE - 0x2000
        location_reg = DX if previous else DI
    u = m.uc
    reg = u.reg_read

    def return_pc():
        return reg(a64c.UC_ARM64_REG_LR) if arm else m.rq(reg(SP))

    for present in (True, False):
        u.reg_write(sp, stack)
        if not arm:
            u.reg_write(x86.UC_X86_REG_RBP, stack + 0x400)
        u.emu_start(start, create, count=10)
        check(reg(ip) == create and return_pc() == after, "wrong image call")
        if arm:
            out = reg(a64c.UC_ARM64_REG_X8)
            args = [reg(r) for r in m.args[:4]]
        elif win:
            out = reg(CX)
            args = [reg(r) for r in m.ARGS[1:]] + [unpack("<I", m.rd(stack + 32, 4))[0]]
        else:
            out = reg(DI)
            args = [reg(r) for r in (SI, DX, CX, R8)]
        check(reg(sp) == stack - (0 if arm else 8) and stack <= out < stack + 0x400)
        check(args == ARGS, args)
        m.wr(out, pack("<QQQ", present, 777, 888))
        if not arm:
            u.reg_write(AX, out)
        u.reg_write(sp, stack)
        u.emu_start(after, ok, count=16)
        stop = ok if present else error
        check(reg(ip) == stop, ("image branch", present, hex(reg(ip)), hex(stop)))
        if present:
            check(reg(sp) == stack)
    if previous:
        check(reg(SI) == len(OLD_TEXT) and m.rd(reg(DI), reg(SI)) == OLD_TEXT)
    return reg(location_reg), return_pc()


def desktop():
    # The desktop references have independent symbols for both target functions.
    w = WindowsMachine()
    base = w.pe.image_base
    init = base + 0xC5B40
    check(any("GraphwarPlane" in n and "4init17h" in n for n in w.text[init]))
    check(base + 0xC6187 < min(pc for pc in w.text if pc > init))
    for offset, name in [(0x1072EE0, "5Image6create17h"), (0x135F6B0, "4core6option13unwrap_failed")]:
        check(any(name in n for n in w.text[base + offset]), (name, offset))
    w.uc.hook_add(UC_HOOK_CODE, halt, begin=base + 0x135F6B0, end=base + 0x135F6B0)
    site, ret = fragment(w, *(base + rva for rva in
                             (0xC5F94, 0x1072EE0, 0xC5FB7, 0xC5FC5, 0x135F6B0)))
    check((site - base, ret - base) == (0x14D9390, 0xC6187))
    check(location(w, site) == (37, 97))
    print("Windows", hex(site - base), "obstacle_drawer.rs:37:97")

    layouts = {
        "arm64": (0x12E338, 0x12E350, 0x12E358, 0x70BDA0, 0x12E440),
        "x86_64": (0x152000, 0x15201E, 0x15202B, 0x768978, 0x1521DC),
    }
    images = slices()
    for arch, (start, end, ok, loc, caller) in layouts.items():
        image = Mach(arch, images[arch], extra_crates=(b"godot_core", b"unwrap_failed"))
        init = image.one("<graphwarrust::graphwar_plane" + INIT)
        check(init < start < end < ok < caller < init + len(image.span(init)))
        create = image.one("<godot_core::gen::classes::image::re_export::Image>::create")
        error = image.one("core::option::unwrap_failed")
        m = MachMachine(image)
        m.uc.hook_add(UC_HOOK_CODE, halt, begin=error, end=error)
        site, ret = fragment(m, start, create, end, ok, error)
        check((site, ret) == (loc, caller) and location(m, site) == (37, 97))
        print("macOS", arch, hex(site), "obstacle_drawer.rs:37:97")


def halt(uc, *_):
    uc.emu_stop()


def player(m, previous):
    entry = m.pick(INIT)
    create = m.pick(("::image::re_export::Image>::create", "::image::re_export::Image::create"))
    errors = [m.one("core::option::" + name) for name in ("unwrap_failed", "expect_failed")]
    error = errors[int(previous)]
    callees = list(calls(m, entry))
    [(call, after)] = [(pc, end) for pc, end, addr in callees if addr == create]
    code = list(function_insns(m, entry))
    [i] = [i for i, ins in enumerate(code) if ins.address == call]
    check(i >= 5 and code[i - 5].mnemonic == "lea" and code[i - 5].op_str.startswith("rdi, [rsp"))
    check([s.mnemonic for s in code[i + 1:i + 3]] == ["cmp", "je"], "image tag check")
    ok = code[i + 3].address
    # Stop a deliberately mismatched control at the helper boundary too.
    for target in errors:
        m.uc.hook_add(UC_HOOK_CODE, halt, begin=target, end=target)
    site, ret = fragment(m, code[i - 5].address, create, after, ok, error, previous=previous)
    check((ret, error) in [(end, t) for _, end, t in callees])
    check(m.relative_slots.get(site) == m.rq(site), "wrong location relocation")
    print("expect" if previous else "unwrap", hex(error), location(m, site))


if __name__ == "__main__":
    images = comparison_images(__doc__)
    check(original(LinuxOracle()) == original(AndroidOracle()), "initialization order")
    desktop()
    for path, old in images.items():
        player(Machine(path), old)
