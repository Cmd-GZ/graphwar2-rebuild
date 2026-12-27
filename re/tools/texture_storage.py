"""Compare the texture constructor, failed loads, map contents and last-owner drop.

Supply the current unstripped Linux player with --player. The optional --previous
control uses the earlier constructor with nullable slots and one-byte hashes.
"""

import argparse
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
import json
import struct
from pathlib import Path
from unicorn import UC_HOOK_CODE
from player_machine import Machine, DI, SI, DX, CX, R8, SP
from gdext_layout import linux_player_layout
from linux_oracle import LinuxOracle, ROOT, _require
from resource_oracle import texture_records

SEEDS = [12345, 0xFFFFFFFFFFFFFFFF, 0x3210FEDCBA987654]
FIVE = {0, 48, 144, 192, 528}
TABLES = {48 * i for i in range(12)}
FIELDS = [*range(0, 528, 48), *range(576, 672, 16), 528]
MASK = (1 << 64) - 1
ENTRIES = list(map(json.loads, (ROOT / "fixtures/resource_truth.jsonl").read_text().splitlines()))[1:]


def pack(*args):
    return struct.pack("<%dQ" % len(args), *args)


def eq(actual, expected):
    _require(actual == expected, (actual, expected))


def hook(vm, pc, f):
    if isinstance(vm, Machine):
        if pc not in vm.hooks:
            vm.uc.hook_add(UC_HOOK_CODE, vm._dispatch, begin=pc, end=pc)
        vm.hooks[pc] = f
    else:
        vm.hook(pc, f)


def paths(vm, ptr, size):
    _require(0 < size < 128, size)
    return vm.rd(ptr, size).decode()


class KeyBytes:
    def __init__(self, v, calls, adjust=False):
        self.adjust = adjust
        self.rows = []
        self.used = []
        self.calls = calls
        self.vm = v
        self.tmp = v.alloc(8)
        if isinstance(v, Machine):
            for write in v.sites(
                "<core::hash::sip::Hasher<core::hash::sip::Sip13Rounds> as core::hash::Hasher>::write"
            ):
                v.uc.hook_add(UC_HOOK_CODE, self.trace, begin=write, end=write)
        else:
            v.trace(0x47F520, self.trace)

    def trace(self, u, pc, *_):
        i = len(self.calls)
        offset = ENTRIES[i - 1]["offset"]
        p, n = u.reg_read(SI), u.reg_read(DX)
        value = self.vm.rd(p, n)
        self.rows.append((i, value))
        if self.adjust and offset in FIVE:
            eq(n, 1)
            u.reg_write(SI, self.tmp)
            self.vm.wr(self.tmp, value.ljust(8, b"\0"))
            u.reg_write(DX, 8)
            value = self.vm.rd(self.tmp, 8)
        self.used.append((i, value))


class FailedLoad(Exception):
    pass


class Original:
    def __init__(self):
        v = self.vm = LinuxOracle()
        self.tls, self.name = v.alloc(24), v.alloc(8)
        self.ctor = 0x4C9190
        self.n = None
        self.wrong = False
        self.calls = []
        self.keys = KeyBytes(v, self.calls)
        v.hook(0x94ECD0, lambda _: self.tls)
        bind = v.rq(0x9BA6B0)
        eq(bind, 0x9C18F0)
        v.wq(bind + 0x14F0, 1)
        drop = v.alloc(8)
        v.wq(bind + 0x11E0, drop)
        v.hook(drop, lambda u: 0)
        for pc in [0x407A60, 0x896310, 0x8C5580, 0x89D700, 0x405D20]:
            v.hook(pc, lambda u: 0)
        # Probe the nested guard so the counter runs without invoking the real Engine.
        v.wr(0x9C391C, struct.pack("<I", 1))
        eq(v.rq(0x9BB3D8), 0x890140)
        eq(v.rd(0x29F338, 14), b"ResourceLoader")
        eq(v.rd(0x1B9904, 4), b"load")

        def register(u):
            eq(v.rq(u.reg_read(SP)), 0x88A805)
            eq(v.rd(u.reg_read(DI), u.reg_read(SI)), b"Texture2D")
            return 91

        v.hook(v.rq(0x9BC380), register)
        eq(v.invoke(0x890140), 91)

        def hint(u):
            eq(v.rd(u.reg_read(DI), 2), b"\x5b\x00")
            return 0xB00E

        v.hook(0x8BC360, hint)
        self.discarded = []

        def discard(u):
            self.discarded.append(v.rq(u.reg_read(DI)) - 0x1000)
            return 0

        self.discard = discard

        def singleton(u):
            u.reg_write(DX, 13)
            return 12

        v.hook(0x8B9AC0, singleton)

        def from_str(u):
            out, p, n = (u.reg_read(r) for r in (DI, SI, DX))
            eq(v.rq(u.reg_read(SP)), 0x4B1C9B)
            self.calls.append(paths(v, p, n))
            i = len(self.calls)
            v.wq(self.name, i)
            v.wr(out, pack(1, self.name))
            return out

        v.hook(0x8B32C0, from_str)

        def do_load(u):
            out, p = u.reg_read(DI), u.reg_read(DX)
            eq(v.rq(u.reg_read(SP)), 0x40BF94)
            eq(v.rd(p, 16), pack(1, self.name))
            eq(u.reg_read(R8), 1)
            eq(v.u32(0x9C391C), 2)
            a = u.reg_read(CX)
            eq((v.rq(a), v.rq(v.rq(a + 8))), (1, 0xB00E))
            i = len(self.calls)
            ok = i != self.n or self.wrong
            v.wr(out, pack(int(ok), 0x1000 + i, 0x2000 + i))
            return out

        v.hook(0x8B5810, do_load)

        def cast(u):
            out, first, second = (u.reg_read(r) for r in (DI, SI, DX))
            i = len(self.calls)
            eq((first, second), (0x1000 + i, 0x2000 + i))
            err = i == self.n and self.wrong
            v.wr(out, pack(int(err), first, second))
            return out

        v.hook(0x449880, cast)

        def panic(u):
            template, fmt, loc = (u.reg_read(r) for r in (DI, SI, DX))
            eq(v.rq(u.reg_read(SP)), 0x4B1F05)
            eq(v.rd(template + 1, 28), b"failed to load resource at '")
            eq(
                v.rd(v.rq(loc), v.rq(loc + 8)).split(b"/")[-4:],
                [b"godot-core", b"src", b"tools", b"save_load.rs"],
            )
            eq((v.u32(loc + 16), v.u32(loc + 20)), (35, 42))
            eq(v.rq(v.rq(fmt)), self.name)
            err = v.rq(fmt + 16)
            eq(v.rq(err), 0)
            eq(v.rd(err + 56, 1), bytes([self.wrong]))
            raise FailedLoad

        v.hook(0x925680, panic)

    def run(self, seed, n=None, wrong=False):
        self.n, self.wrong = n, wrong
        self.calls.clear()
        self.keys.rows.clear()
        self.keys.used.clear()
        vm = self.vm
        self.discarded.clear()
        vm.hook(0x88D750, self.discard)
        raw = vm.alloc(0x2B8)
        vm.wr(raw, pack(0, 1, 0) + b"\xaa" * 672)
        obj = raw + 24
        vm.wr(self.tls, pack(seed, 45678, 1))
        try:
            vm.invoke_sparse(self.ctor, obj)
        except FailedLoad:
            eq(vm.u32(0x9C391C), 1)
            eq(self.discarded, [n] if wrong else [])
            eq(len(self.calls), n)
            eq(self.calls, [e["path"] for e in ENTRIES[:n]])
            eq(vm.rd(obj, 672), b"\xaa" * 672)
            return
        eq(n, None)
        eq(vm.u32(0x9C391C), 1)
        eq(self.discarded, [])
        eq(vm.rq(self.tls), (seed + 12) & MASK)
        eq(texture_records(vm, obj, self.calls, seed), ENTRIES)
        return raw


def ref_guard(v):
    """Check each outer RefCounted::check_rtti against the following release."""
    pending = []
    if isinstance(v, Machine):
        sites = {pc for pc, name in v.symbols if name.endswith("::RefCounted>>::check_rtti")}
    else:
        sites = {0x405D20}

    def before(u):
        eq(pending, [])
        pending.append((u.reg_read(DI), u.reg_read(SI)))

    def release(u):
        slot = u.reg_read(DI)
        pair = (v.rq(slot), v.rq(slot + 8))
        eq(pending, [pair] if sites else [])
        pending.clear()
        return pair[0] - 0x1000

    for pc in sites:
        hook(v, pc, before)
    return release, pending


def teardown(v, raw, last):
    built = isinstance(v, Machine)
    if built:
        [slow] = [
            p
            for p, k in v.symbols
            if "Rc<core::cell::RefCell<gw2_rebuild::graphwar_texture_loader::GraphwarTextureLoader" in k
            and k.endswith(">::drop_slow")
        ]
        unref = v.pick("ref_counted::re_export::RefCounted>::unreference")
        bind = v.pick("single_threaded::BindingStorage>::storage::BINDING")
        tid = v.pick("single_threaded::BindingStorage>::ensure_main_thread")
        eq(v.layout.binding, bind)
        ready = v.layout.live
    else:
        slow, unref, bind, tid, ready = 0x526D80, 0x88D750, 0x9C18F0, 0x8CF3E0, 0x14F0
    guard, pending = v.ref_guard if built else ref_guard(v)
    order = []

    def release(u):
        addr = u.reg_read(DI)
        tag = guard(u)
        eq(v.rq(addr + 8), 0x2000 + tag)
        order.append(tag)
        return int(last)

    destroys = []
    hook(v, unref, release)
    hook(v, tid, lambda u: 0)
    destroy = v.alloc(8)
    v.wr(bind + 0x418, pack(destroy))
    v.wr(bind + ready, b"\1")
    hook(v, destroy, lambda u: destroys.append(u.reg_read(DI) - 0x1000))
    rc = v.alloc(8)
    v.wr(rc, pack(raw))
    if built:
        v.invoke(slow, rc)
        eq(v.blocks, {})
        eq(v.frees[-1], raw)
    else:
        v.invoke_sparse(slow, rc)
    eq(pending, [])
    eq(destroys, order if last else [])
    return order


class Player:
    """Run Rust loading and table operations with controlled engine replies."""

    def __init__(self, path, *, previous=False):
        vm = self.vm = Machine(path)
        self.previous = previous
        if previous:
            [self.ctor] = [
                pc
                for pc, name in vm.symbols
                if "GraphwarTextureLoader" in name and "load_with_slot" in name
            ]
        else:
            self.ctor = vm.pick("::GraphwarTextureLoader>::new")
        self.calls = []
        self.keys = KeyBytes(vm, self.calls)
        self.fallback = []
        self.casts = []
        self.loads = []
        self.discarded = []
        self.files = {}
        loader = vm.pick(
            ("godot_loader" if previous else "graphwar_texture_loader") + "::load_texture_resource"
        )

        def enter(uc, *_):
            if previous:
                root, n, ptr, size = (uc.reg_read(reg) for reg in (SI, DX, CX, R8))
                eq(paths(vm, root, n), "res://assets")
            else:
                ptr, size = uc.reg_read(DI), uc.reg_read(SI)
            self.calls.append(paths(vm, ptr, size))

        vm.uc.hook_add(UC_HOOK_CODE, enter, begin=loader, end=loader)

        def intercept(suffix, fn):
            pcs = {p for p, n in vm.symbols if n.endswith(suffix)}
            _require(pcs, suffix)
            for pc in pcs:
                hook(vm, pc, fn)

        bind = vm.pick("single_threaded::BindingStorage>::storage::BINDING")
        vm.layout = linux_player_layout(vm, path, bind)
        if previous:
            # Only the historical constructor inlines ResourceLoader.has_cached.
            vm.wr(vm.layout.eager_ptr_slot("scene"), pack(vm.alloc(0x11410)))
        vm.wr(bind + vm.layout.live, b"\1")
        string_drop = vm.alloc(8)
        vm.wr(bind + 0x11E0, pack(string_drop))
        hook(vm, string_drop, lambda u: 0)

        def singleton(u):
            u.reg_write(DX, 13)
            return 12

        for ty in ["Engine", "ResourceLoader"]:
            intercept(f"::{ty} as godot_core::obj::traits::Singleton>::singleton", singleton)
            intercept(f"::{ty}>>::check_rtti", lambda u: 0)
        if previous:
            intercept("ResourceLoader>::__validated_obj", lambda u: 0)
        for suffix in (
            "single_threaded::BindingStorage>::ensure_main_thread",
            "Engine>::is_editor_hint",
        ):
            intercept(suffix, lambda u: 0)
        if previous:
            # ResourceLoader.has_cached, an inlined ptrcall.
            end = min(p for p, n in vm.symbols if p > loader)
            instructions = Cs(CS_ARCH_X86, CS_MODE_64).disasm(vm.rd(loader, end - loader), loader)
            destinations = {
                int(ins.op_str, 16)
                for ins in instructions
                if ins.mnemonic == "call" and ins.op_str.startswith("0x")
            }
            [cached] = {
                p
                for p, n in vm.symbols
                if p in destinations and "CowArg" in n and "GString>,), bool" in n
            }
            hook(vm, cached, lambda u: 0)

        else:
            intercept(
                "ResourceLoader>::has_cached::<&godot_core::builtin::strings::gstring::GString>",
                lambda u: 0,
            )

        def token(a, n):
            item = vm.rd(a, n).decode() if n else ""
            token = len(self.files) + 1
            self.files[token] = item
            return token

        intercept(
            "GString as core::convert::From<&str>>::from",
            lambda u: token(u.reg_read(DI), u.reg_read(SI)),
        )

        def is_candidate(path):
            self.fallback.append(path)
            return int(bool(self.substitute) and path.endswith("." + self.substitute))

        if previous:
            intercept(
                "FileAccess>::file_exists::<&godot_core::builtin::strings::gstring::GString>",
                lambda u: is_candidate(self.files[vm.rq(u.reg_read(DI))]),
            )
        else:
            intercept(
                "FileAccess>::file_exists::<&str>",
                lambda u: is_candidate(paths(vm, u.reg_read(DI), u.reg_read(SI))),
            )
            # String construction inside <&str as AsArg<GString>>::into_arg.
            make = vm.alloc(8)
            vm.wr(bind + 0x250, pack(make))

            def utf8(u):
                vm.wr(u.reg_read(DI), pack(token(u.reg_read(SI), u.reg_read(DX))))

            hook(vm, make, utf8)

            def hint(u):
                name = int.from_bytes(vm.rd(u.reg_read(DI), 2), "little")
                _require(name in (91, 92), name)
                return 0xB00E + name - 91

            intercept("::Texture2D as godot_core::obj::traits::GodotClass>::class_id", lambda u: 91)
            intercept(
                "::CompressedTexture2D as godot_core::obj::traits::GodotClass>::class_id", lambda u: 92
            )
            intercept("::ClassId>::to_gstring", hint)
            for suffix in (
                "global::print::suppress_godot_errors",
                "SuppressGuard as core::ops::drop::Drop>::drop",
                "ClassId as core::fmt::Display>::fmt",
                "GString as core::fmt::Display>::fmt",
            ):
                intercept(suffix, lambda u: 0)

            def panic(u):
                template, fmt, loc = (u.reg_read(r) for r in (DI, SI, DX))
                eq(vm.rd(template + 1, 28), b"failed to load resource at '")
                eq(vm.rd(vm.rq(loc), vm.rq(loc + 8)), b"src/graphwar_texture_loader.rs")
                path = vm.rq(fmt)
                eq(paths(vm, vm.rq(path), vm.rq(path + 8)), self.calls[-1])
                raise FailedLoad

            hook(vm, vm.one("core::panicking::panic_fmt"), panic)

        def exists(u):
            return int(not (len(self.calls) == self.skip and self.error == "absent"))

        intercept("ResourceLoader>::exists_full", exists)

        def load(u):
            out, p = u.reg_read(DI), u.reg_read(DX)
            title = self.files[vm.rq(vm.rq(p + 8))]
            hint = u.reg_read(CX)
            eq(u.reg_read(R8), 1)
            if previous:
                eq((vm.rq(hint), self.files[vm.rq(hint + 8)]), (0, ""))
            else:
                eq(
                    (vm.rq(hint), vm.rq(vm.rq(hint + 8))),
                    (1, 0xB00F if title.endswith(".ctex") else 0xB00E),
                )
            self.loads.append(title)
            i = len(self.calls)
            failed = title == self.calls[-1] and i == self.skip and self.error == "none"
            vm.wr(out, pack(int(not failed), 0x1000 + i, 0x2000 + i))
            return out

        intercept("ResourceLoader>::load_full", load)

        def cast(u):
            out, x, y = u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)
            i = len(self.calls)
            eq((x, y), (0x1000 + i, 0x2000 + i))
            self.casts.append(i)
            wrong = self.loads[-1] == self.calls[-1] and i == self.skip and self.error == "wrong"
            vm.wr(out, pack(int(wrong), x, y))
            return out

        intercept(
            "Resource>>::owned_cast::<godot_core::gen::classes::texture_2d::re_export::Texture2D>", cast
        )
        if not previous:
            intercept(
                "Resource>>::owned_cast::<godot_core::gen::classes::compressed_texture_2d::re_export::CompressedTexture2D>",
                cast,
            )

            def upcast(u):
                out, x, y = u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)
                eq((x, y), (0x1000 + len(self.calls), 0x2000 + len(self.calls)))
                eq(self.loads[-1].endswith(".ctex"), True)
                vm.wr(out, pack(0, x, y))
                return out

            intercept(
                "CompressedTexture2D>>::owned_cast::<godot_core::gen::classes::texture_2d::re_export::Texture2D>",
                upcast,
            )
        self.unref = vm.pick("ref_counted::re_export::RefCounted>::unreference")
        vm.ref_guard = ref_guard(vm)
        hook(vm, self.unref, lambda u: 0)
        old = vm.host
        vm.host = lambda u, name: vm.tls if name == "__tls_get_addr" else old(u, name)

    def run(self, seed, skip=None, adjust=False, error="none", substitute=""):
        self.calls.clear()
        self.keys.rows.clear()
        self.keys.used.clear()
        self.casts.clear()
        self.loads.clear()
        self.fallback.clear()
        self.discarded.clear()
        self.files.clear()
        self.keys.adjust = adjust
        self.skip, self.error, self.substitute = skip, error, substitute
        vm = self.vm

        def unref(u):
            tag = guard(u)
            eq(vm.rq(u.reg_read(DI) + 8), 0x2000 + tag)
            self.discarded.append(tag)
            return 0

        vm.hooks[self.unref] = unref
        guard, pending = vm.ref_guard
        raw = vm.new(0x2B8, 8)
        vm.wr(raw, pack(0, 1, 0))
        obj = raw + 24
        vm.wr(vm.tls, pack(seed, 45678, 1))
        failed = not self.previous and skip is not None and not substitute
        try:
            eq(vm.invoke(self.ctor, obj), obj)
        except FailedLoad:
            _require(failed, (skip, error, substitute))
            eq(len(self.calls), skip)
        else:
            eq(failed, False)
            eq(vm.rq(vm.tls), (seed + 12) & MASK)
        eq(self.calls, [row["path"] for row in (ENTRIES[:skip] if failed else ENTRIES)])
        expected_loads = self.calls.copy()
        expected_casts = list(range(1, len(self.calls) + 1))
        expected_fallback = []
        if skip:
            stem = self.calls[skip - 1].removeprefix("res://").removesuffix(".svg")
            expected_fallback = [f"res://assets/{stem}.{ext}" for ext in ("ctex", "png", "webp", "svg")]
            if error == "absent":
                del expected_loads[skip - 1]
            if error != "wrong":
                del expected_casts[skip - 1]
            if substitute:
                expected_fallback = expected_fallback[
                    : ("ctex", "png", "webp", "svg").index(substitute) + 1
                ]
                expected_loads.insert(skip - (error == "absent"), expected_fallback[-1])
                expected_casts.insert(skip - (error != "wrong"), skip)
        eq(self.loads, expected_loads)
        eq(self.casts, expected_casts)
        eq(self.fallback, expected_fallback)
        eq(pending, [])
        eq(self.discarded, [skip] if skip and error == "wrong" else [])
        if failed:
            # Execution stops before unwinding. Never use this VM for a drop test.
            return None
        if not skip or substitute:
            eq(texture_records(vm, obj, self.calls, seed), ENTRIES)
        return raw


def snapshot(vm, raw, skip=None):
    """Read all occupied bucket positions, control bytes and handle values."""
    obj = raw + 24
    fields = {}
    order = []
    for off in FIELDS:
        h = obj + off
        if off in TABLES:
            ctr, mask, left, n, k0, k1 = struct.unpack("<6Q", vm.rd(h, 48))
            _require(mask < 128, mask)
            control = vm.rd(ctr, mask + 1)
            stride = 40 if off in (336, 384, 432) else 24
            rows = [ctr - j * stride - 16 for j, b in enumerate(control) if b < 128]
            eq(len(rows), n)
            header = (mask, left, n, k0, k1, control)
        else:
            if skip and off == ENTRIES[skip - 1]["offset"]:
                eq(vm.rd(h, 16), bytes(16))
                continue
            header = ()
            rows = [h]
        tags = []
        for p in rows:
            i = vm.rq(p) - 0x1000
            _require(1 <= i <= 119, i)
            eq(vm.rq(p + 8), 0x2000 + i)
            eq(ENTRIES[i - 1]["offset"], off)
            tags.append(i)
        order.extend(tags)
        fields[off] = header, tuple(tags)
    eq(sorted(order), [i for i in range(1, 120) if i != skip])
    return fields, order


def checked_drop(subject, raw, last, skip=None):
    fields, order = snapshot(subject.vm, raw, skip)
    actual = teardown(subject.vm, raw, last)
    eq(actual, order)
    return fields, order


def check():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", type=Path)
    p.add_argument("--player", type=Path)
    args = p.parse_args()
    ori = Original()
    for n in range(1, 120):
        for wrong in (False, True):
            ori.run(SEEDS[0], n, wrong)
    print("Linux 2.0.60 119 missing + 119 wrong-type loads stopped at save_load.rs:35:42")
    prev = Player(args.previous, previous=True) if args.previous else None
    if prev:
        for error in ("absent", "none", "wrong"):
            for i in range(1, 120):
                raw = prev.run(SEEDS[0], skip=i, error=error)
                checked_drop(prev, raw, False, i)
            print(
                f"Previous {error}: 119 missing handles, each completed with 118 filled slots and 118 unrefs"
            )
            for i in (1, 21, 111, 115, 119):
                raw = prev.run(SEEDS[0], skip=i, error=error, substitute="png")
                checked_drop(prev, raw, False)
            print(f"Previous {error}: 5 positive fallback controls filled all 119 slots")

    if args.player:
        errors = Player(args.player)
        for error in ("absent", "none", "wrong"):
            for i in range(1, 120):
                eq(errors.run(SEEDS[0], skip=i, error=error), None)
            print(f"Player {error}: 119 exhausted fallbacks stopped on the requested path")
        del errors
    current = Player(args.player) if args.player else None
    if current:
        for error in ("absent", "none", "wrong"):
            for i in (1, 21, 111, 115, 119):
                for ext in ("ctex", "png", "webp", "svg"):
                    raw = current.run(SEEDS[0], skip=i, error=error, substitute=ext)
                    checked_drop(current, raw, False)
            print(f"Player {error}: 20 positive fallback controls filled all 119 slots")
    for seed in SEEDS:
        for last in (False, True):
            raw = ori.run(seed)
            fields, order = checked_drop(ori, raw, last)
            expected = ori.keys.rows.copy()
            eq(len(expected), 355)
            print(f"Linux {seed:#x} unref={int(last)} {len(expected)} writes, {len(order)} unrefs")
            if current:
                raw = current.run(seed)
                actual = checked_drop(current, raw, last)
                eq(current.keys.rows, expected)
                eq(actual, (fields, order))
                print("Player: matching keys, controls, bucket positions and release order")
            if not prev:
                continue
            raw = prev.run(seed)
            before, before_order = checked_drop(prev, raw, last)
            _require(before_order != order)
            changes = {off for off in FIELDS if fields[off] != before[off]}
            eq(changes, FIVE)
            count = 0
            for (idx, v), (j, w) in zip(expected, prev.keys.used, strict=True):
                eq(idx, j)
                if ENTRIES[idx - 1]["offset"] in FIVE:
                    eq((len(v), len(w)), (8, 1))
                    count += 1
                else:
                    eq(v, w)
            eq(count, 23)
            unref_count = sum(a != b for a, b in zip(before_order, order, strict=True))
            eq(unref_count, [15, 12, 9][SEEDS.index(seed)])
            raw = prev.run(seed, adjust=True)
            corrected, after_order = checked_drop(prev, raw, last)
            eq(prev.keys.used, expected)
            eq(corrected, fields)
            eq(after_order, order)
            print(
                "changed control bytes or positions",
                sorted(changes),
                "unref slots changed",
                unref_count,
                "adjusted full trace matched",
            )
    print("OK")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("resource_oracle requires Python assertions")
    check()
