#!/usr/bin/env python3
"""Observe normal-path field destruction in two originals and an optional player ELF.

Use synthetic resources. Record calls at the Godot, allocator, map, last-reference
and channel boundaries. Nothing is loaded into the host process as native code.
"""
import argparse
import hashlib
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_MEM_WRITE

from gdext_layout import player_layout
from loc_xrefs import Elf, SHF_ALLOC, SHT_NOBITS
from teamwork_io import DI, DX, SI, MAC_SHA, REF, Guest, Mismatch, expect, put, word
from v2_task_d12_calls import LinuxElf, MiniEmu
from v3_gap_b5_game_server import MachO64


@dataclass(frozen=True)
class Sites:
    effect: int
    button: int
    loader: int
    loader_slow: int
    ai: int
    sender: int
    base: int
    obstacles: int
    clock: int
    free: int
    binding: int
    ready: int
    unref: int
    texture_maps: tuple[int, ...]
    check_id: int | None = None
    ensure_thread: int | None = None


LINUX = Sites(
    0x3b9900, 0x3ba1a0, 0x3b8300, 0x526d80, 0x43bbc0, 0x402c20,
    0x525030, 0x525830, 0x525cb0, 0x528070, 0x9c18f0, 0x14f0,
    0x88d750, (0x4846d0, 0x4854c0, 0x485bb0), 0x405d20, 0x8cf3e0,
)
MAC = Sites(
    0x40300, 0x40a90, 0x117da0, 0x84890, 0x27670, 0xc32a0,
    0x834e0, 0x84f30, 0x83dc0, 0x1963d0, 0x7c9450, 0x14f0,
    0x503db0, (0xaad30, 0xab210, 0xabde0), 0x689e0, 0x5330b0,
)


def player_image(path):
    """Map an unstripped Linux player ELF and index its demangled symbols."""
    elf = Elf(path)
    # MiniEmu needs file-backed bytes and zeroed binding storage.
    segments = []
    for section in elf.secs:
        size = section["size"]
        if section["flags"] & SHF_ALLOC and size:
            addr = section["addr"]
            stored = 0 if section["type"] == SHT_NOBITS else size
            segments.append((addr, addr + stored, section["offset"], size))
    image = SimpleNamespace(data=elf.data, rel=elf.relative_relocs(), segs=segments)
    nm = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    symbols = [(int(a, 16), name) for a, _, name in
               (line.split(" ", 2) for line in nm.splitlines())]

    return image, symbols


def player(path, *, previous=False):
    """Locate the actual monomorphizations. No hard-coded rebuild code addresses."""
    image, symbols = player_image(path)
    def find(prefix, suffix=""):
        hits = {pc for pc, name in symbols if name.startswith(prefix) and name.endswith(suffix)}
        expect(len(hits), 1, (prefix, suffix, sorted(hits)))
        return hits.pop()

    h = MiniEmu(image)
    layout = player_layout(image.data, arch="x86_64")
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    def direct_calls(start, *, entry=False):
        end = min(addr for addr, _ in symbols if addr > start)
        for _, _, op, arg in md.disasm_lite(bytes(h.uc.mem_read(start, end - start)), start):
            if op == "ret" or (entry and op.startswith("j")):
                break
            if op == "call":
                if arg.startswith("0x"):
                    yield int(arg, 16)
                if entry:
                    break

    drop = "core::ptr::drop_glue::<"
    loader = "core::cell::RefCell<gw2_rebuild::graphwar_texture_loader::GraphwarTextureLoader"
    rc = "<alloc::rc::Rc<core::cell::RefCell<gw2_rebuild::"
    maps = {pc for pc, name in symbols if name.startswith("<hashbrown::raw::RawTable<(")
            and "::texture_2d::re_export::Texture2D>" in name and name.endswith("Drop>::drop")}
    if not maps:
        raise ValueError("Missing texture map drops")
    binding = "<godot_ffi::binding::single_threaded::BindingStorage>::"
    sender = "<std::sync::mpmc::Sender<alloc::vec::Vec<gw2_rebuild::graphwar_function_evolutionator::"
    # Older comparison libraries use the provisional name Individual.
    workers = (sender + "FunctionResult>> ", sender + "Individual>> ")
    # An optimized spawn may name the drop after its sole captured job or the closure itself.
    manager = "gw2_rebuild::graphwar_computer_player_manager::"
    turn = f"<{manager}GraphwarComputerPlayerManager>::handle_turn_info_event"
    jobs = (turn + "::{closure#2}", turn + "::{closure#0}::{closure#0}")
    drops = {drop + "std::thread::lifecycle::spawn_unchecked<" + job + ", ()>::{closure#1}>": job
             for job in jobs}
    hits = [(pc, drops[name]) for pc, name in symbols if name in drops]
    expect(len(hits), 1, ("search worker drop", hits))
    [(spawn, job)] = hits
    names = {drop + manager + "ComputerFunctionThread>", drop + job + ">"}
    ai = next(direct_calls(spawn, entry=True), None)
    expect(any(addr == ai and name in names for addr, name in symbols), True, "spawn drop -> captured job")
    sender_drop = find(workers, "Drop>::drop")
    expect(next(direct_calls(ai, entry=True), None), sender_drop, "job drop -> sender")

    # Multiple RawGd<RefCounted> instances can share a name. Use the one
    # called by the loader for all six icons. 0.5.5 lacks this outer check.
    inner = find(drop + "alloc::rc::RcInner<" + loader)
    rtti = {pc for pc, name in symbols if name.endswith("::RefCounted>>::check_rtti")}
    git_core = b"/godot-core/src/obj/gd.rs" in image.data
    expect(b"/godot-core-0.5.5/src/obj/gd.rs" in image.data, not git_core, "gdext source")
    expect(bool(rtti), git_core, "RefCounted RTTI symbols")
    checks = [pc for pc in direct_calls(inner) if pc in rtti]
    expect(len(checks), 6 if git_core else 0, "loader RTTI calls")
    check_id = checks[0] if git_core else None
    expect(checks, [check_id] * len(checks), "loader RTTI target")

    expect(find(binding + "storage::BINDING"), layout.binding, "BINDING symbol")
    expect(word(h, layout.got), layout.binding, "BINDING relocation")
    sites = Sites(
        find(drop + "gw2_rebuild::effect_drawer::" + ("node_class::" if previous else "") + "EffectDrawer>"),
        find(drop + "gw2_rebuild::graphwar_button::GraphwarButton>"),
        inner,
        find("<alloc::rc::Rc<" + loader, ">::drop_slow"),
        ai, sender_drop,
        find("<alloc::rc::Rc<core::cell::Cell<godot_core::obj::base_init::InitState>", ">::drop_slow"),
        find(rc + "graphwar_obstacle_manager::GraphwarObstacleManager>", ">::drop_slow"),
        find(rc + "graphwar_tick_handler::GraphwarTickHandler>", ">::drop_slow"),
        find("__rustc::__rust_dealloc"), layout.binding, layout.live,
        find("<godot_core::gen::classes::ref_counted::re_export::RefCounted>::unreference"),
        tuple(maps), check_id=check_id, ensure_thread=find(binding + "ensure_main_thread"),
    )
    print("player", layout.sha256, layout.mode, f"live=+{layout.live:#x}", f"job={ai:#x}",
          f"outer RefCounted check={check_id:#x}" if git_core else "no outer RefCounted check")
    return h, sites


def watch_ref(h, trace, field, count, label, slow=None):
    ptr = h.alloc(32)
    put(h, ptr, count, 1)
    put(h, field, ptr)

    def decrement(uc, op, addr, width, value, data):
        expect((addr, width, value), (ptr, 8, count-1), label)
        trace.append(label)

    h.uc.hook_add(UC_HOOK_MEM_WRITE, decrement, begin=ptr, end=ptr+7)
    if slow is not None:
        h.hooks[slow] = lambda u: trace.append(("last", u.reg_read(DI)))
    return [label] + ([("last", field)] if count == 1 else [])


def frees(h, sites):
    trace = []
    h.hooks[sites.free] = lambda u: trace.append(tuple(map(u.reg_read, (DI, SI, DX))))
    return trace


class OrderMismatch(Mismatch):
    """Only whole-trace differences count as rejections of the pre-fix build."""


def order(trace, wanted, case):
    if trace != wanted:
        raise OrderMismatch(f"{case}: {trace!r} != {wanted!r}")


def effects(h, sites):
    for count in (1, 2):
        for flags in range(8):
            trace = frees(h, sites)
            obj = h.alloc(112)
            want = watch_ref(h, trace, obj+24, count, "base", sites.base)
            raw = h.alloc(276)
            # Four 64-byte buckets and 20 control bytes. One occupied entry at most.
            n = flags & 1
            put(h, obj+48, raw+256, 3, 3-n, n)
            h.uc.mem_write(raw+256, (b"\x02" if n else b"\xff") + b"\xff"*15)
            if n:
                particles = h.alloc(96)
                put(h, raw+256-56, 2, particles, 1)
                want.append((particles, 96, 8))
            want.append((raw, 276, 16))
            # Nonzero capacity with zero length must still deallocate.
            pending = h.alloc(12) if flags & 2 else 4
            put(h, obj, 3 if flags & 2 else 0, pending, 0)
            if flags & 2:
                want.append((pending, 12, 4))
            if flags & 4:
                want += watch_ref(h, trace, obj+96, count, "obstacles", sites.obstacles)
                want += watch_ref(h, trace, obj+104, count, "clock", sites.clock)
            h.call(sites.effect, (obj,))
            order(trace, want, ("EffectDrawer", count, flags))
            yield


def setup(h, sites, offset, action):
    h.uc.mem_write(sites.binding + sites.ready, b"\x01")
    address = h.alloc(8)
    put(h, sites.binding + offset, address)
    h.hooks[address] = action


def buttons(h, sites):
    trace = frees(h, sites)
    setup(h, sites, 0x11e0, lambda u: trace.append(("string", u.reg_read(DI))))
    vt, drop, invoke = h.alloc(40), h.alloc(8), h.alloc(8)
    put(h, vt, drop, 24, 8, invoke, invoke)
    h.hooks[drop] = lambda u: trace.append(("callback", u.reg_read(DI)))
    h.hooks[invoke] = lambda u: trace.append("unexpected invocation")
    for count in (1, 2):
        trace.clear()
        b, vec = h.alloc(152), h.alloc(48)
        expected = watch_ref(h, trace, b+112, count, "base", sites.base)
        first, second = h.alloc(24), h.alloc(24)
        put(h, vec, first, vt, second, vt)
        put(h, b+56, 3, vec, 2)
        h.call(sites.button, (b,))
        expected += [("callback", first), (first, 24, 8), ("callback", second),
                     (second, 24, 8), (vec, 48, 8), ("string", b+136), ("string", b+144)]
        order(trace, expected, ("GraphwarButton", count))
        yield


def loaders(h, sites):
    trace = frees(h, sites)
    setup(h, sites, 0x418, lambda u: trace.append(("destroy", u.reg_read(DI))))
    if sites.check_id is not None:
        h.hooks[sites.check_id] = lambda u: trace.append(("check", u.reg_read(DI), u.reg_read(SI)))
    if sites.ensure_thread is not None:
        h.hooks[sites.ensure_thread] = lambda u: 0
    for pc in sites.texture_maps:
        h.hooks[pc] = lambda u: trace.append(("map", u.reg_read(DI)))
    for last in (True, False):
        def unref(u):
            ptr = u.reg_read(DI)
            trace.append(("unref", word(h, ptr), word(h, ptr+8)))
            return int(last)
        h.hooks[sites.unref] = unref
        for outer in (False, True):
            trace.clear()
            p = h.alloc(0x2b8)
            put(h, p, 0, 1, 0)
            want = [("map", p+24+i*48) for i in range(11)]
            for i in range(6):
                put(h, p+0x258+i*16, 40+i, 80+i)
                if sites.check_id is not None:
                    want.append(("check", 40+i, 80+i))
                want.append(("unref", 40+i, 80+i))
                if last:
                    want.append(("destroy", 40+i))
            want.append(("map", p+0x228))
            if outer:
                rc = h.alloc(8)
                put(h, rc, p)
                h.call(sites.loader_slow, (rc,))
                want.append((p, 0x2b8, 8))
            else:
                h.call(sites.loader, (p,))
            order(trace, want, ("GraphwarTextureLoader", last, outer))
            yield


def jobs(h, sites):
    """Release a packed AI job before the worker has run. No live channels."""
    for n in (0, 2):
        trace = frees(h, sites)
        h.hooks[sites.sender] = lambda u: trace.append(("sender", u.reg_read(DI)))
        obj, vec = h.alloc(136), h.alloc(96)
        mask = h.alloc(9)
        put(h, obj+16, 9, mask, 7, 2, vec, n)
        want = [("sender", obj), (mask, 9, 1)]
        for i in range(64, 104, 8):
            want += watch_ref(h, trace, obj+i, 2, i)
        for i in range(n):
            tokens = h.alloc((3+i)*16)
            put(h, vec+48*i, 3+i, tokens, 2)
            want.append((tokens, (3+i)*16, 8))
        want.append((vec, 96, 8))
        h.call(sites.ai, (obj,))
        order(trace, want, ("ComputerFunctionThread", n))
        yield


def originals():
    elf = LinuxElf(REF / "game/libgraphwarrust.so")
    expect(elf.rel[0x9bac98], 0x3c2530, "GOT control")
    for slot, pc, size in ((0x951148, LINUX.button, 152), (0x951168, LINUX.effect, 112)):
        expect((elf.rel[slot], elf.u64(slot+8), elf.u64(slot+16)), (pc, size, 8), hex(slot))
    yield "Linux", Guest(elf, False), LINUX
    mac = MachO64(REF / "macos/libgraphwarrust-x86_64.dylib", "x64")
    expect(hashlib.sha256(mac.data).hexdigest(), MAC_SHA, "Mac SHA-256")
    for addr, label in ((MAC.ai, "GraphwarComputerPlayerManager>::handle_turn_info_event::{closure#2}"),
                        (MAC.sender, "Sender<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>>"),
                        (MAC.effect, "EffectDrawer>"), (MAC.button, "GraphwarButton>"),
                        (MAC.loader, "RcInner<core::cell::RefCell<graphwarrust::graphwar_texture_loader::GraphwarTextureLoader")):
        expect(any(label in name for name in mac.by_addr[addr]), True, f"Mac {addr:#x}")
    yield "macOS x64", Guest(mac, True), MAC


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, help="Unstripped Linux x64 player ELF")
    parser.add_argument("--previous", type=Path, help="Optional pre-fix Linux player (171cb212)")
    args = parser.parse_args()
    if args.previous and not args.player:
        parser.error("--previous also requires the current --player to pass")
    cases = [
        (effects, "EffectDrawer", 16), (buttons, "GraphwarButton", 2),
        (loaders, "GraphwarTextureLoader", 4), (jobs, "ComputerFunctionThread", 2),
    ]

    def exercise(label, h, sites):
        for test, name, expected in cases:
            count = sum(1 for _ in test(h, sites))
            expect(count, expected, name)
            print(label, name, count, "OK")

    for target in originals():
        exercise(*target)
    if args.player:
        exercise("player", *player(args.player))
    if args.previous:
        h, sites = player(args.previous, previous=True)
        for test, name, _ in cases:
            try:
                list(test(h, sites))
            except OrderMismatch:
                print("pre-fix", name, "order rejected")
            else:
                raise Mismatch(f"{name} unexpectedly passed on the pre-fix build")


if __name__ == "__main__":
    main()
