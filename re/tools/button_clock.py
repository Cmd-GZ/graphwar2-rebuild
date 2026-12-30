"""Compare local GraphwarButton clock and dispatch lifetimes. Run from repository root."""

import argparse
from pathlib import Path
from struct import pack, unpack
from collections import Counter

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from gdext_button_initial import BUTTON, init_entry
from graphwar_button_oracle import METHODS
from linux_oracle import REF_DIR
from button_subscription import q, eq, MUT
from player_machine import Machine, DI, SI, DX, IP, XMM0, player_elf_machines, rustc_196

if not __debug__:
    raise RuntimeError("Run without -O")


# The two 16-byte stores are split by Unicorn. These are memory events, not instruction counts.
HEAD = (0x80, 0x70, 0x78)
VECTOR = (0x38, 0x40, 0x48)
TEXT = (0x88, 0x90)
DURATION = (0x50, 0x58)
ANIMATION = (0, 0x18)
ORIGINAL = HEAD + VECTOR + TEXT + (0x68,) + DURATION + ANIMATION
EARLIER = HEAD + ANIMATION + VECTOR + DURATION + (0x68,) + TEXT


def payload(vm, pc, button, base, props, log, subs, absent, order):
    """Observe the complete button object, independently of the simulated property and subscriber."""
    sites = {}

    def event(u, kind, addr, width, value, mode):
        offset = addr - button
        log.append((mode, offset, width))
        sites.setdefault((mode, offset), set()).add(u.reg_read(IP))

    hooks = [vm.uc.hook_add(kind, event, mode, begin=button, end=button + 151)
             for kind, mode in ((UC_HOOK_MEM_READ, "R"), (UC_HOOK_MEM_WRITE, "W"))]
    check = ("R", 0x68, 4)
    reset = ("W", 0x68, 4)
    scan = [("R", 0x48, 8), ("R", 0x40, 8)]
    text = ("empty?", False)
    fmt = [("format", 0x90), ("subscriber", 1, "hold", None),
           ("format", 0x90), ("subscriber", 2, "hold", None)]
    tap = [("format", 0x88), ("subscriber", 1, "tap", None),
           ("format", 0x88), ("subscriber", 2, "tap", None)]

    def visit(name, expected):
        log.clear()
        vm.invoke(pc[name], button)
        eq(log, expected)
        assert not vm.blocks

    for fill in (0, 0x55, 0xAA, 0xFF):
        before = bytes([fill]) * 152
        vm.wr(button, before)
        log.clear()
        vm.invoke(pc["init"], button, base)
        eq(log, [("W", offset, 4 if offset in (0x58, 0x68) else 8) for offset in order])
        eq(vm.rd(button + 0x50, 12), pack("<QI", 0, 500_000_000))
        eq(vm.u32(button + 0x68), absent)
        vm.wr(button + 0x38, q(2, subs, 2))
        props[0x90] = ""
        visit("process", [("empty?", True)])
        props[0x90] = "hold"
        visit("process", [text, check])
        visit("pressed", scan + tap)
        visit("up", [reset, ("R", 0x18, 4)])
        eq(vm.u32(button + 0x68), absent)
        eq(vm.rd(button + 0x60, 8), before[0x60:0x68])
        # Positive control: retain the first word and padding, change only the tag.
        vm.wr(button + 0x68, pack("<I", 0))
        props[0x90] = ""
        visit("process", [("empty?", True)])
        eq(vm.u32(button + 0x68), 0)
        props[0x90] = "hold"
        visit("process", [text, check, reset] + scan + fmt)
        visit("process", [text, check])
        eq(vm.u32(button + 0x68), absent)
        eq(vm.rd(button + 0x60, 8), before[0x60:0x68])
    for handle in hooks:
        vm.uc.hook_del(handle)
    log.clear()
    print("4 fills, init offsets", " ".join(f"{x:02x}" for x in order))
    print("timestamps", {mode + hex(k): sorted(map(hex, v)) for (mode, k), v in sites.items()
                        if 0x50 <= k < 0x70})


def run(path=None, *, order=None):
    ref = path is None
    vm = Machine(REF_DIR / "game/libgraphwarrust.so" if ref else path, reference=ref)
    defs = {
        "down": "::GraphwarButton>::button_down",
        "up": "::GraphwarButton>::button_up",
        "pressed": "::GraphwarButton>::pressed",
        "process": "::IButton>::process",
    }
    pc = {k: METHODS[k] if ref else vm.pick(v) for k, v in defs.items()}
    pc["init"] = METHODS["init"] if ref else init_entry(vm.symbols, BUTTON, "IButton")
    old = ref or rustc_196(path)
    print("methods", {k: hex(v) for k, v in pc.items()})
    button, base = vm.alloc(152), vm.alloc(24)
    anim, guard = vm.alloc(40), vm.alloc(32)
    vm.wr(guard + 24, q(31))
    vt, sink, subs = vm.alloc(40), vm.alloc(8), vm.alloc(32)
    vm.wr(vt + 32, q(sink))
    vm.wr(subs, q(1, vt, 2, vt))
    trace, log, reads, writes = [], [], Counter(), Counter()
    props = {0x88: "tap", 0x90: "hold"}

    def hook(orig, suffix, fn):
        addr = orig if ref else (suffix if isinstance(suffix, int) else vm.pick(suffix))
        assert addr not in vm.hooks
        vm.uc.hook_add(UC_HOOK_CODE, vm._dispatch, begin=addr, end=addr)
        vm.hooks[addr] = fn

    def stamp(p):
        ns = vm.u32(p + 8)
        if ns == absent:
            return None
        assert ns < 10**9
        return vm.rq(p) * 10**9 + ns

    def now(u):
        nonlocal current
        result = current
        current += 1
        log.append(("clock", result))
        u.reg_write(DX, result % 10**9)
        return result // 10**9

    def is_empty(u):
        eq(u.reg_read(DI), button + 0x90)
        log.append(("empty?", bool(not props[0x90])))
        return int(not props[0x90])

    def fmt(u):
        offset = u.reg_read(DI) - button
        value = props[offset].encode()
        ptr = vm.new(len(value), 1)
        vm.wr(ptr, value)
        vm.wr(vm.rq(u.reg_read(SI)), q(len(value), ptr, len(value)))
        log.append(("format", offset))
        return 0

    def callback(u):
        raw = vm.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        log.append(("subscriber", u.reg_read(DI), raw, stamp(button + 0x60)))

    def bind(u):
        eq(u.reg_read(SI), button + 32)
        vm.wr(u.reg_read(DI), q(guard, anim, 31))
        log.append(("bind", stamp(button + 0x60)))

    def release(u):
        eq(u.reg_read(SI), guard + 16)
        vm.wr(u.reg_read(DI), q(3 if old else MUT))
        log.append(("unbind",))

    def redraw(u):
        log.append(("redraw", stamp(button + 0x60), stamp(anim + 24)))

    vm.uc.hook_add(UC_HOOK_CODE, vm._dispatch, begin=sink, end=sink)
    vm.hooks[sink] = callback
    # Property creation, clock, Godot ABI and subscriber targets are substitutes.
    hook(0x896310, "::GString as core::convert::From<&str>>::from", lambda u: 1)
    hook(0x8F3A10, "<std::time::Instant>::now", now)
    hook(0x8999F0, "::GString>::is_empty", is_empty)
    hook(0x89D700, "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt", fmt)
    hook(0x409D70, "::GraphwarLongPressAnimation>>::bind_mut", bind)
    hook(
        0x4B19B0,
        "::GraphwarLongPressAnimation as godot_core::obj::traits::WithBaseField>::base_mut",
        lambda u: 0,
    )
    if ref:
        hook(0x4066C0, None, lambda u: 0)
    else:
        for pc_rtti in vm.sites(
            "<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::control::re_export::Control>>::check_rtti"
        ):
            hook(None, pc_rtti, lambda u: 0)
    hook(0x8AB760, "::CanvasItem>::queue_redraw", redraw)
    hook(
        0x47FB90,
        None if ref else vm.base_guard_drop(pc["down"]),
        lambda u: 0,
    )
    hook(0x8CA920, "::BorrowState>::decrement_mut", release)

    absent = 1_000_000_000 if old else 0xFFFFFFFF
    if order:
        payload(vm, pc, button, base, props, log, subs, absent, order)
    vm.invoke(pc["init"], button, base)
    eq(vm.rd(button + 0x50, 12), pack("<QI", 0, 500_000_000))
    eq(vm.u32(button + 0x68), absent)
    print("None", hex(absent), "duration", unpack("<QI", vm.rd(button + 0x50, 12)))

    def memory(u, kind, addr, n, value, mode):
        (reads if mode == "R" else writes)[hex(u.reg_read(IP)), hex(addr - button), n] += 1
        if mode == "W" and addr == button + 0x68:
            log.append(("stored", None if value == absent else value))

    for kind, mode in [(UC_HOOK_MEM_READ, "R"), (UC_HOOK_MEM_WRITE, "W")]:
        vm.uc.hook_add(kind, memory, mode, begin=button + 0x50, end=button + 0x6B)
    current = 12 * 10**9

    def step(name, delta=0):
        nonlocal current
        log.clear()
        current += delta
        vm.uc.reg_write(XMM0, unpack("<Q", pack("<d", delta / 10**9))[0])
        vm.invoke(pc[name], button)
        assert not vm.blocks
        trace.append(
            (
                name,
                delta,
                stamp(button + 0x60),
                stamp(anim + 24) if vm.rq(button + 24) else None,
                tuple(log),
            )
        )
        return [x for x in log if x[0] == "subscriber"]

    for animation in (False, True):
        vm.wr(button + 24, q(int(animation)))
        vm.wr(anim + 32, q(absent))
        vm.wr(button + 0x38, q(2, subs, 0))
        step("down")
        eq(step("process"), [])
        eq(stamp(button + 0x60), None)
        vm.wr(button + 0x48, q(2))
        eq(step("process"), [])
        step("up")
        held = [("subscriber", i, "hold", None) for i in [1, 2]]
        for delta in [0, 1, 499_999_999, 500_000_000, 500_000_001, 2_000_000_000]:
            step("down")
            eq(step("process", delta), held)
            eq(step("process", 2_000_000_000), [])
            step("up")
        step("down")
        step("up")
        eq(step("process", 600_000_000), [])
        props[0x90] = ""
        step("down")
        t = stamp(button + 0x60)
        eq(step("process", 600_000_000), [])
        eq(stamp(button + 0x60), t)
        props[0x90] = "hold"
        eq(step("process"), held)
        step("down")
        t = stamp(button + 0x60)
        step("down", 10_000_000)
        assert stamp(button + 0x60) > t
        for _ in range(2):
            eq(step("pressed"), [("subscriber", i, "tap", stamp(button + 0x60)) for i in [1, 2]])
        eq(step("process"), held)
        eq(step("pressed"), [("subscriber", i, "tap", None) for i in [1, 2]])
        step("down")
        eq(step("process"), held)
        step("up")
        step("up")
        eq(stamp(button + 0x60), None)
        eq(stamp(anim + 24), None)
    assert reads and writes and all(off == "0x68" for _, off, _ in reads)
    print("reads", dict(reads), "writes", dict(writes))
    for name, _, _, _, ops in trace:
        eq(
            sum(o[0] == "clock" for o in ops),
            (1 + int(any(o[0] == "bind" for o in ops))) if name == "down" else 0,
        )
    print(len(trace), "steps", dict(Counter(o[0] for *_, ops in trace for o in ops)))
    return trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[],
                        help="compare clock and dispatch only, without checking the store sequence")
    parser.add_argument("--earlier-init", type=Path, action="append", default=[],
                        help="also check the button with the earlier store sequence")
    parser.add_argument("--same-init", type=Path, action="append", default=[],
                        help="also check the button with the original store sequence")
    args = parser.parse_args()
    assert all(m == 62 for m in player_elf_machines(args.player, args.earlier_init, args.same_init).values())
    original = run(order=ORIGINAL)
    eq(len(original), 88)
    cases = [(p, None) for p in args.player]
    cases += [(p, EARLIER) for p in args.earlier_init]
    cases += [(p, ORIGINAL) for p in args.same_init]
    for path, order in cases:
        actual = run(path, order=order)
        for a, b in zip(original, actual, strict=True):
            eq(a, b)
        print("Matched button clocks and callbacks after normalizing the inactive timestamp.")


if __name__ == "__main__":
    main()
