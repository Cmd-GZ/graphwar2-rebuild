#!/usr/bin/env python3
"""Verify selected direct calls on the two macOS slices and the Android ELF."""

import argparse
import hashlib
import struct
import subprocess
from collections import defaultdict
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from crossarch_emu import SO_ANDROID
from linux_oracle import _require as check
from macos_closures import direct_calls
from macos_symbols import DYLIB, MAC, Mach, slices
from module_container_oracle import ANDROID

CTRL = "graphwarrust::graphwar_campaign_control::GraphwarCampaignControl"
ROOT = "graphwarrust::graphwar_root_node::GraphwarRootNode"
METHODS = ("get_level_as_int", "get_current_level", "save_current_level", "show_hide_campaign_levels")
GEN = "godot_core::gen::classes::"
CANVAS = GEN + "canvas_item::re_export::CanvasItem"
CONTROL = GEN + "control::re_export::Control"
NODE = GEN + "node::re_export::Node"
GD = "godot_core::obj::gd::Gd"
BUTTON = GEN + "button::re_export::Button"
TEXTURE = GEN + "texture_2d::re_export::Texture2D"
MAP = (
    f"<hashbrown::map::HashMap<alloc::string::String, {GD}<{CANVAS}>, std::hash::random::RandomState>>::"
)
LABEL = "Label>::set_text::<&alloc::string::String>"
EDIT = "TextEdit>::set_text::<&alloc::string::String>"
VIEW = "GString as core::fmt::Display>::fmt"
MACOPEN = "FileAccess>::open::<&str>"
MACSTORE = "FileAccess>::store_string::<&str>"
SPEC = "<alloc::vec::Vec<&str> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<&str, core::str::iter::Split<&str>>>::from_iter"


def android():
    lib = Path(SO_ANDROID)
    data = lib.read_bytes()
    check(hashlib.sha256(data).hexdigest() == ANDROID)
    ph = struct.unpack_from("<Q", data, 32)[0]
    step, n = struct.unpack_from("<HH", data, 54)
    ranges = []
    for i in range(n):
        t, flags, off, va, _, size = struct.unpack_from("<IIQQQQ", data, ph + i * step)
        if t == 1 and flags & 1:
            ranges.append((va, va + size, off - va))
    names = defaultdict(set)
    sizes = {}
    for line in subprocess.check_output(["nm", "-n", "-S", "-C", lib], text=True).splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) != 4 or parts[2] not in ("t", "T"):
            continue
        pc, size = int(parts[0], 16), int(parts[1], 16)
        names[parts[3]].add(pc)
        sizes[pc] = max(size, sizes.get(pc, 0))
    dec = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def calls(pc):
        size = sizes[pc]
        (delta,) = [off for lo, hi, off in ranges if lo <= pc and pc + size <= hi]
        for a, _, op, arg in dec.disasm_lite(data[pc + delta : pc + delta + size], pc):
            if op == "bl":
                yield a, int(arg.lstrip("#"), 16)

    return names, calls


def pick(names, name):
    addresses = names.get(name, ())
    check(len(addresses) == 1, (name, addresses))
    return next(iter(addresses))


def project(names, calls, owner, keys):
    start = pick(names, owner)
    dest = {}
    for name, addrs in names.items():
        for token in keys:
            if name.endswith(token):
                for a in addrs:
                    check(a not in dest or dest[a] == token, (hex(a), token, dest.get(a)))
                    dest[a] = token
    result = [(a, t, dest[t]) for a, t in calls(start) if t in dest]
    print(hex(start), owner)
    for a, t, key in result:
        print(" ", hex(a), "->", hex(t), key)
    return result


def expect(names, calls, owner, sequence):
    edges = project(names, calls, owner, set(sequence))
    got = [k for a, t, k in edges]
    check(got == sequence, (owner, got, sequence))
    return edges


def profile(arch, names, calls):
    print(arch)
    mac = arch != "Android"

    def method(cls, m):
        return f"<{cls}>::{m}" if mac else f"{cls}::{m}"

    parse, get, save, show = [method(CTRL, m) for m in METHODS]
    checker = method(ROOT, "check_save_level")
    expect(
        names,
        calls,
        parse,
        ["StrSearcher>::new", SPEC if mac else "SpecFromIterNested<T,I>>::from_iter"],
    )
    opener, read, close, store, unref = (
        [MACOPEN, "FileAccess>::get_as_text", "FileAccess>::close", MACSTORE, "RefCounted>::unreference"]
        if mac
        else [
            "FileAccess::open",
            "FileAccess::get_as_text",
            "FileAccess::close",
            "FileAccess::store_string",
            "RefCounted::unreference",
        ]
    )
    expect(names, calls, get, [opener, read, VIEW, parse, close, unref])
    expect(
        names,
        calls,
        save,
        [opener, read, close, unref, VIEW, parse, parse, opener, store, close, unref, parse, show],
    )
    expect(
        names,
        calls,
        show,
        [f"GraphwarNodes>::get_node_by_name::<{BUTTON}>", "CanvasItem>::set_visible"]
        if mac
        else ["GraphwarNodes::get_node_by_name", "CanvasItem::set_visible"],
    )
    expect(names, calls, checker, [save])
    if not mac:
        return
    drop = f"<alloc::rc::Rc<core::cell::RefCell<{CTRL}>>>::drop_slow"
    print(hex(pick(names, drop)), drop)
    ready = f"<{ROOT} as {GEN}node::re_export::INode>::ready"
    cast = f"<{GD}<{CANVAS}>>::owned_cast::<{NODE}>"
    wrong = cast.replace(CANVAS, CONTROL)
    check(pick(names, cast) != pick(names, wrong))
    wrong_map = MAP.replace(CANVAS, CONTROL)
    check(pick(names, MAP + "insert") != pick(names, wrong_map + "insert"))
    print("Control comparison targets", hex(pick(names, wrong)), hex(pick(names, wrong_map + "insert")))
    expect(names, calls, ready, [f"<{GD}<{NODE}>>::owned_cast::<{CANVAS}>", MAP + "insert", get, show])
    proc = method(ROOT, "process_button_pressed")
    label = f"GraphwarNodes>::get_node_by_name_rec::<{GEN}label::re_export::Label>"
    edit = f"GraphwarNodes>::get_node_by_name_rec::<{GEN}text_edit::re_export::TextEdit>"
    icon = f"Button>::set_button_icon::<core::option::Option<&{GD}<{TEXTURE}>>>"
    expect(
        names,
        calls,
        proc,
        [cast, label, LABEL, cast, edit]
        + [cast, f"GraphwarNodes>::get_node_by_name_rec::<{BUTTON}>"] * 4,
    )
    expect(names, calls, proc, [icon] * 4)
    expect(
        names, calls, proc, ["Button>::set_text::<&str>", "Button>::set_text::<&alloc::string::String>"]
    )
    expect(names, calls, proc, [MAP + "get_mut::<str>"] * 4)
    if arch == "x86_64":
        expect(names, calls, proc, [EDIT])
    else:
        e = project(
            names,
            calls,
            proc,
            [
                edit,
                "<&alloc::string::String as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg",
            ],
        )
        check(
            any(
                left[2] == edit and right[2].endswith("::into_arg") and 0 < right[0] - left[0] <= 80
                for left, right in zip(e, e[1:])
            )
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    for arch, img in slices(MAC / DYLIB).items():
        m = Mach(arch, img, extra_crates=(b"godot_core", b"godot_ffi", b"core", b"alloc", b"hashbrown"))
        profile(arch, m.names, lambda a: direct_calls(m, a))
    profile("Android", *android())
    print("verified named calls, including separate Control and CanvasItem casts and maps")


if __name__ == "__main__":
    main()
