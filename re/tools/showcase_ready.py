#!/usr/bin/env python3
"""Check the two PlayerShowcase name lookups and the LineEdit/Callable boundary.

Run the original and rebuilt Linux ready bodies with synthetic Godot handles.
Also check the two named macOS calls and Android argument loads statically.
Use --previous for the old GString conversion and pre-Callable RTTI order.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE

from campaign_dispatch import calls
from linux_oracle import REF_DIR
from macos_symbols import images
from naming_android import AND_SO_REL, Elf64, HASH_SUFFIX, demangle_all
from player_machine import Machine, DI, SI, DX, CX, R8, rustc_196
from screenshot_lifetime import player_shift

READY = "::player_showcase::PlayerShowcase as godot_core::gen::classes::control::re_export::IControl>::ready"
LOOK = "::GraphwarNodes>::get_node_by_name::<godot_core::gen::classes::line_edit::re_export::LineEdit>"
SET = "::LineEdit>::set_text::<"
ORDER = "lookup1 rtti1 text lookup2 handler rtti2 signal"
OLD = "lookup1 rtti1 convert text drop lookup2 rtti2 handler signal"
PROFILES = ("player", "", "玩家 Ω🎯", "x" * 127, "y" * 128)


def words(*args):
    return pack(f"<{len(args)}Q", *args)


def check(events, previous):
    assert " ".join(events) == (OLD if previous else ORDER), events


def linux(path=None, previous=False):
    original = path is None
    m = Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=original)
    old = original or rustc_196(path)
    frame = 0x4E6480 if original else m.pick(READY)
    if original:
        m.symbols.append((0x4E68F0, "PlayerShowcase::process"))
    callsites = list(calls(m, frame))
    targets = {p for _, _, p in callsites}
    data = (
        0x1500
        if original
        else player_shift(m, m.pick("::GraphwarRootNode>::request_permissions_result"))
    )
    storage = (
        m.rq(0x9BA6B0) if original else m.pick("::BindingStorage>::storage::BINDING")
    )
    assert not previous or not original

    def site(address, name):
        if original:
            assert address in targets
            return address
        hits = {p for p, n in m.symbols if p in targets and name in n}
        assert len(hits) == 1, (hex(frame), name, sorted(hits))
        return hits.pop()

    def hook(address, fn):
        assert address not in m.hooks
        m.hooks[address] = fn
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=address, end=address)

    def drop(slot, fn):
        p = m.alloc(16)
        m.wr(p, b"\xc3")
        m.wr(storage + slot, words(p))
        hook(p, fn)

    def empty(_):
        return 0

    profile = m.alloc(208)
    owner, root, guard = m.alloc(64), m.alloc(0x1720), m.alloc(64)
    m.wr(owner, words(0, 0x7777))
    m.wr(root, bytes(0x1720))
    m.wr(root + 0x1A8 + data, words(profile))
    m.wr(storage + 0x14F0, b"\1")
    hook(site(0x89B170, "::InitTracker>::assert_constructed"), empty)
    hook(site(0x4066C0, "::Control>>::check_rtti"), empty)
    hook(
        site(
            m.rq(0x9BA6A8) if original else None,
            "::BindingStorage>::ensure_main_thread",
        ),
        empty,
    )
    hook(
        site(0x8CAC40, "::BorrowState>::decrement_shared"),
        lambda u: m.wr(u.reg_read(DI), words(3 if old else 0xFFFFFFFF)),
    )

    def base(u):
        assert u.reg_read(DI) == 0x7777
        u.reg_write(DX, 0x3333)
        return 0x2222

    def cast(u):
        assert (u.reg_read(SI), u.reg_read(DX)) == (0x2222, 0x3333)
        m.wr(u.reg_read(DI), words(0, 0x2222, 0x3333))

    def get_root(u):
        if original:
            assert m.rd(u.reg_read(CX), u.reg_read(R8)) == b"GraphwarRootNode"
        else:
            assert u.reg_read(SI) == owner
        m.wr(u.reg_read(DI), words(1, 0x4444, 0x5555, 0x6666))

    def bind(u):
        assert m.rq(u.reg_read(DI)) == 0x4444
        u.reg_write(DX, root)
        return guard

    def lookup(u):
        assert m.rd(u.reg_read(CX), u.reg_read(R8)) == b"PlayerNameLineEdit"
        assert (u.reg_read(SI), u.reg_read(DX)) == (0x2222, 0x3333)
        n = 2 if events else 1
        assert m.rq(profile) == 4 - n and m.rq(profile + 16) == 0
        events.append(f"lookup{n}")
        m.wr(u.reg_read(DI), words(1, n, n + 16))

    def rtti(u):
        assert m.rd(u.reg_read(SI), u.reg_read(DX)) == b"upcast_ref"
        n = m.rq(u.reg_read(DI))
        assert n in (1, 2) and m.rq(profile + 16) == 0 and m.rq(profile) == 4 - n
        events.append(f"rtti{n}")

    def text_source(u, a, b):
        assert u.reg_read(a) == ptr and u.reg_read(b) == len(raw)
        assert m.rd(ptr, len(raw)) == raw
        assert m.rq(profile) == 3 and m.rq(profile + 16) == 1

    def convert(u):
        text_source(u, DI, SI)
        events.append("convert")
        return 0xAABB

    def text(u):
        assert m.rq(u.reg_read(DI)) == 1 and m.rq(profile + 16) == 1
        if previous:
            assert m.rq(u.reg_read(SI)) == 0xAABB
        else:
            text_source(u, SI, DX)
        events.append("text")

    def free(u):
        assert m.rq(u.reg_read(DI)) == 0xAABB and m.rq(profile + 16) == 1
        events.append("drop")

    def handler(u):
        assert m.rq(u.reg_read(SI)) == 0x2222 and m.rq(profile + 16) == 0
        assert m.rd(u.reg_read(DX), u.reg_read(CX)) == b"on_text_change"
        events.append("handler")
        m.wr(u.reg_read(DI), words(0xEEEE, 0xFFFF))

    def connect(u):
        assert m.rq(u.reg_read(DI)) == 2 and m.rq(u.reg_read(CX)) == 0xEEEE
        assert m.rq(profile) == 2 and m.rq(profile + 16) == 0
        assert m.rd(u.reg_read(SI), u.reg_read(DX)) == b"text_changed"
        events.append("signal")
        return result

    hook(site(0x44AC60, ">::from_obj_sys_weak"), base)
    hook(site(0x447E20, ">::owned_cast::<"), cast)
    hook(site(0x3AB590, "::PlayerShowcase>::live_root"), get_root)
    hook(site(0x4095A0, "::GraphwarRootNode>>::bind"), bind)
    if previous:
        hook(site(None, "::GString as core::str::traits::FromStr>::from_str"), convert)
        drop(0x11E0, free)
    drop(0xB10, empty)
    kind = "&godot_core::builtin::strings::gstring::GString" if previous else "&str"
    sites = (
        (site(0x3AB490, LOOK), lookup),
        (site(0x406840, "::LineEdit>>::check_rtti"), rtti),
        (site(0x3ED260, SET + kind + ">"), text),
        (site(0x4362F0, "::Callable>::from_object_method::<"), handler),
        (site(0x3A0FB0, "::Object>::connect::<&str>"), connect),
    )
    for pc, fn in sites:
        hook(pc, fn)
    print(
        hex(frame),
        kind,
        [(hex(p), fn.__name__) for p, _, t in callsites for pc, fn in sites if t == pc],
    )
    for result in (0, 31):
        for value in PROFILES:
            raw = value.encode()
            ptr = m.alloc(len(raw) + 13)
            m.wr(ptr, raw + b"extra")
            m.wr(profile, words(2, 1, 0, len(raw) + 13, ptr, len(raw)))
            events = []
            m.invoke(frame, owner)
            check(events, previous)
            assert m.rd(profile, 48) == words(2, 1, 0, len(raw) + 13, ptr, len(raw))
    print("Linux", 2 * len(PROFILES), "ready calls:", " ".join(events))


def direct(arm, data, entry):
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    return [
        (pc, int(arg.lstrip("#"), 16))
        for pc, _, op, arg in decoder.disasm_lite(data, entry)
        if op in ("call", "bl") and arg.lstrip("#").startswith("0x")
    ]


def ports():
    for arch, image in images().items():
        entry = image.one("<graphwarrust" + READY)
        scan = direct(arch == "arm64", image.span(entry), entry)

        def targets(name, image=image):
            return {p for n, pcs in image.names.items() if name in n for p in pcs}

        find = targets(LOOK)
        rtti = targets("::LineEdit>>::check_rtti")
        setter = targets(SET)
        handler = targets("::Callable>::from_object_method::<")
        signal = targets("::Object>::connect::<")
        calls = [
            (pc, t) for pc, t in scan if t in find | rtti | setter | handler | signal
        ]
        lookup, verify, line, lookup2, callback, verify2, connect = [
            t for _, t in calls
        ]
        assert (
            lookup == lookup2
            and lookup in find
            and verify == verify2
            and verify in rtti
        )
        assert (
            line in targets(SET + "&str>")
            and callback in handler
            and connect in targets("::Object>::connect::<&str>")
        )
        print("macOS", arch, hex(entry), "&str", [(hex(p), hex(t)) for p, t in calls])

    elf = Elf64(AND_SO_REL)
    assert (
        sha256(elf.data).hexdigest()
        == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
    )
    entry = 0x4408D8
    sites = [0x3A1F30, 0x38393C, 0x421278, 0x3A1F30, 0x36DB18, 0x38393C, 0x36DDD8]
    entries = [
        r for r in elf.symtab() if r["type"] == 2 and r["value"] in [entry, *sites]
    ]
    names = {
        r["value"]: HASH_SUFFIX.sub("", name)
        for r, name in zip(
            entries, demangle_all([r["name"] for r in entries]), strict=True
        )
    }
    assert names[entry] == "<graphwarrust" + READY
    assert names[sites[0]].endswith("::GraphwarNodes::get_node_by_name")
    assert names[sites[1]].endswith("::RawGd<T>::check_rtti")
    assert names[sites[2]].endswith("::LineEdit::set_text")
    assert names[sites[4]].endswith("::Callable::from_object_method")
    assert names[sites[6]].endswith("::Object>::connect")
    [size] = [r["size"] for r in entries if r["value"] == entry]
    calls = [
        (pc, t) for pc, t in direct(True, elf.read(entry, size), entry) if t in sites
    ]
    assert [t for _, t in calls] == sites
    pc = calls[2][0]
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    assert [
        (i.mnemonic, i.op_str) for i in decoder.disasm(elf.read(pc - 16, 16), pc - 16)
    ] == [
        ("ldp", "x1, x2, [x22, #0x20]"),
        ("add", "x8, x8, #1"),
        ("str", "x8, [x22, #0x10]"),
        ("add", "x0, sp, #0x30"),
    ]
    print("Android", hex(entry), "ptr,len", [(hex(p), hex(t)) for p, t in calls])


def negatives():
    n = 0
    for previous in (False, True):
        events = (OLD if previous else ORDER).split()
        bad = [events[:i] + events[i + 1 :] for i in range(len(events))]
        bad += [
            events[:i] + events[i : i + 2][::-1] + events[i + 2 :]
            for i in range(len(events) - 1)
        ]
        for row in bad:
            try:
                check(row, previous)
            except AssertionError:
                n += 1
            else:
                raise AssertionError(row)
    print("Rejected", n, "event omissions or swaps")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    ports()
    linux()
    for path in args.player:
        linux(path)
    for path in args.previous:
        linux(path, True)
    if args.negative:
        negatives()
