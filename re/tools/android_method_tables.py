#!/usr/bin/env python3
"""Read-only Android ARM64 binding evidence. Requires GNU nm and Capstone 5."""

import argparse
import collections
import hashlib
import json
import re
import struct
import subprocess
from pathlib import Path

import capstone
import tomllib
from check_player_build_isolation import REPO_ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--sources",
        required=True,
        type=Path,
        help="directory prepared with gdext_probe_build.py",
    )
    src = parser.parse_args().sources
    if not __debug__:
        parser.error("run without -O")
    so = REPO_ROOT / ".reference/steam/android-2.0.60/libgraphwarrust.so"
    s = so.read_bytes()
    digest = hashlib.sha256(s).hexdigest()
    print("ARM64 ELF", len(s), digest)
    assert digest == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
    assert s[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H", s, 18)[0] == 183
    shoff = struct.unpack_from("<Q", s, 40)[0]
    entsize, nsec, shstr = struct.unpack_from("<HHH", s, 58)
    headers = [
        struct.unpack_from("<IIQQQQIIQQ", s, shoff + i * entsize) for i in range(nsec)
    ]
    names = headers[shstr][4]
    secs = {}
    for h in headers:
        pos = names + h[0]
        secs[s[pos : s.index(b"\0", pos)].decode()] = (h[3], h[4], h[5])

    def section(name):
        _, off, n = secs[name]
        return s[off : off + n]

    def mem(addr, n):
        for name in (".text", ".rodata", ".data.rel.ro", ".got"):
            va, off, size = secs[name]
            if va <= addr <= va + size - n:
                i = addr - va + off
                return s[i : i + n]
        raise ValueError(hex(addr))

    rel = {
        slot: add
        for slot, kind, add in struct.iter_unpack("<QQq", section(".rela.dyn"))
        if kind == 1027
    }  # R_AARCH64_RELATIVE
    symbols = collections.defaultdict(set)
    sizes = {}
    for line in subprocess.check_output(
        ["nm", "-S", "-C", "--defined-only", str(so)], text=True
    ).splitlines():
        cols = line.split(maxsplit=3)
        if len(cols) == 4 and cols[2] in ("t", "T", "d", "D"):
            key = int(cols[0], 16)
            symbols[key].add(cols[3])
            sizes[key] = int(cols[1], 16)
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)

    def symbol(a, fragment):
        assert any(fragment in n for n in symbols[a]), (hex(a), fragment, symbols[a])

    def ins(a, expected):
        pc, n, op, args = next(md.disasm_lite(mem(a, 4), a))
        actual = f"{op} {args}".rstrip()
        assert pc == a and n == 4 and actual == expected, (hex(a), actual, expected)

    def call(a, target):
        ins(a, f"bl #{target:#x}")

    def location(a, suffix, line, col):
        n, actual_line, actual_col = struct.unpack("<QII", mem(a + 8, 16))
        path = mem(rel[a], n).decode()
        assert path.endswith(suffix) and (actual_line, actual_col) == (line, col), (
            path,
            actual_line,
            actual_col,
        )
        print(
            f"  Location {a:#x} -> {rel[a]:#x} .../{suffix}:{actual_line}:{actual_col}"
        )

    def src_has(path, *parts):
        text = (src / "gdext" / path).read_text()
        assert all(part in text for part in parts), path

    print("Toolchain", section(".comment").decode().strip("\0").replace("\0", " | "))
    ro = section(".rodata")
    paths = re.findall(
        rb"gdext-[0-9a-f]+/([0-9a-f]{7,40})/(godot-[a-z]+/src/[a-z_/0-9]+\.rs)", ro
    )
    assert len(paths) == ro.count(b"/gdext-") == 45 and {p for p, _ in paths} == {
        b"477501f"
    }
    print("gdext 477501f paths:", len(paths), "matches,", len(set(paths)), "distinct")
    for a, path in [
        (0x17C397, "godot-ffi/src/lib.rs"),
        (0x18966E, "godot-ffi/src/binding/single_threaded.rs"),
        (0x17A18A, "godot-core/src/registry/method.rs"),
    ]:
        assert b"/477501f/" + path.encode() in mem(a, 140).split(b"\0")[0]
        print(f"  {a:#x} .../477501f/{path}")
    for crate in (
        "godot",
        "godot-core",
        "godot-ffi",
        "godot-bindings",
        "godot-codegen",
        "godot-macros",
    ):
        assert (
            tomllib.loads((src / "gdext" / crate / "Cargo.toml").read_text())[
                "package"
            ]["version"]
            == "0.5.4"
        )
    src_has(
        "godot/Cargo.toml", 'lazy-function-tables = ["godot-core/codegen-lazy-fptrs"]'
    )
    src_has(
        "godot-core/Cargo.toml",
        '"godot-ffi/codegen-lazy-fptrs"',
        '"godot-codegen/codegen-lazy-fptrs"',
    )
    src_has(
        "godot-ffi/src/lib.rs",
        'feature = "codegen-lazy-fptrs", feature = "experimental-threads"',
        "BuiltinMethodTable::load()",
        "BuiltinMethodTable::load(&interface, &mut string_names)",
    )
    src_has(
        "godot-ffi/src/binding/mod.rs",
        '#[cfg(not(feature = "experimental-threads"))]\nmod single_threaded;',
    )
    src_has("godot-ffi/src/string_cache.rs", "instances_by_str: HashMap::new()")
    src_has(
        "godot-codegen/src/generator/method_tables.rs",
        "HashMap<#lazy_key_type, #fptr_type>",
        "inner.function_pointers.entry(key.clone()).or_insert_with",
        "Vec::with_capacity(#method_count)",
        "pub fn fptr_by_index",
        "pub fn fptr_by_key",
    )
    imports = (src / "gdext/godot-bindings/src/import.rs").read_text()
    assert imports.count("pub use gdextension_api::version_4_6 as prebuilt;") == 2
    print("Local reference 0.5.4, explicit and default 4.6 both available")
    symbol(0x7EDD34, "godot_ffi::initialize")
    symbol(0x7EB39C, "ensure_static_runtime_compatibility")
    call(0x7EDDB4, 0x7EB39C)
    for a, b, length in [
        (0x7EB3B0, 0x270A40, 20),
        (0x7EE508, 0x272849, 20),
        (0x7EE518, 0x1792F0, 8),
    ]:
        ins(a, f"adrp x8, #{b & ~0xFFF:#x}")
        ins(a + 4, f"add x8, x8, #{b & 0xFFF:#x}")
        ins(a + 8, "mov w9, #8" if length == 8 else "mov w9, #0x14")
        val = mem(b, length).decode()
        assert val == ("balanced" if length == 8 else "v4.6.stable.official")
        print(f"  {a:#x} -> {b:#x} {val}")
    ins(0x7EB414, "cmp w8, #4")
    ins(0x7EB420, "cmp w8, #6")
    ins(0x7EB424, "b.lo #0x7eb480")
    ins(0x7EB4C8, "adr x2, #0x8aa9a0")
    location(0x8AA9A0, "477501f/godot-ffi/src/interface_init.rs", 114, 9)
    api = {}
    for ver in ("4.6", "4.7"):
        data = json.loads((src / f"prebuilt/src/{ver}/extension_api.json").read_bytes())
        assert (
            data["header"]["version_full_name"].removeprefix("Godot Engine ")
            == f"v{ver}.stable.official"
        )
        api[ver] = {}
        for table, cls, meth in [
            ("classes", "Control", "accept_event"),
            ("builtin_classes", "Array", "size"),
        ]:
            c = next(c for c in data[table] if c["name"] == cls)
            api[ver][cls] = next(m["hash"] for m in c["methods"] if m["name"] == meth)
        print(f"  prebuilt {ver}", data["header"]["version_full_name"], api[ver])
    assert api["4.6"] == api["4.7"]  # the two hashes cannot distinguish the API
    common = 0x7F2B3C
    loads = {n.split("::")[-2] for n in symbols[common] if n.endswith("::load")}
    assert loads == {
        "BuiltinMethodTable",
        "ClassCoreMethodTable",
        "ClassServersMethodTable",
        "ClassSceneMethodTable",
        "ClassEditorMethodTable",
    }
    print(f"Load aliases {common:#x} size={sizes[common]:#x}:", sorted(loads))
    symbol(0x7D7BD0, "godot_core::init::gdext_on_level_init")
    ins(0x7EE1B8, "mov w19, #0x14f0")
    ins(0x7EE1C0, "add x8, x20, x19")
    ins(0x7EE1C4, "mov w9, #1")
    ins(0x7EE1CC, "stlrb w9, [x8]")
    call(0x7EE27C, common)
    ins(0x7EE2C0, "str q1, [x20, #0x1470]")
    print("  Builtin init 0x7ee27c -> inline store BINDING+0x1470")
    for level, pc, init, off in [
        ("core", 0x7D7DFC, 0x7F7648, 0x1270),
        ("server", 0x7D7C14, 0x7F7804, 0x12F0),
        ("scene", 0x7D7C48, 0x7F76DC, 0x1370),
        ("editor", 0x7D80BC, 0x7F7770, 0x13F0),
    ]:
        call(pc, common)
        call(pc + 8, init)
        symbol(init, f"initialize_class_{level}_method_table")
        ins(init + 0x54, f"str q1, [x8, #{off:#x}]")
        print(f"  {level} init {pc:#x}, {pc + 8:#x} -> {init:#x} BINDING+{off:#x}")
    assert rel[0x8AED10] == 0x8B4D20 and rel[0x8AEEA0] == 0x8B6250
    symbol(0x8B4D20, "binding::single_threaded::BindingStorage::storage::BINDING")
    symbol(0x8B6250, "RandomState>::new::KEYS")
    symbol(0x7EFEC0, "thread_local::os::Storage")
    ins(0x7F005C, "adrp x8, #0x8ae000")
    ins(0x7F0064, "ldr x8, [x8, #0xea0]")
    ins(0x7F006C, "b #0x7efec0")
    ins(0x7F2BBC, "adrp x0, #0x8ae000")
    ins(0x7F2BC4, "ldr x0, [x0, #0xea0]")
    print("RandomState::new::KEYS R_AARCH64_RELATIVE 0x8aeea0 -> 0x8b6250")
    for pc, dst, read, add, store in [
        (0x7EDE70, 0x7F005C, 0x7EDE80, 0x7EDE8C, 0x7EDE90),
        (0x7F2B84, 0x7F005C, 0x7F2B90, 0x7F2BA4, 0x7F2BAC),
        (0x7F2BC8, 0x7EFEC0, 0x7F2BD0, 0x7F2BDC, 0x7F2BE0),
    ]:
        call(pc, dst)
        ins(read, "ldr x8, [x0]")
        ins(add, "add x8, x8, #1")
        ins(store, "str x8, [x0]")
        print(f"  TLS {pc:#x}, k0 read/add/store {read:#x}/{add:#x}/{store:#x}")
    for a in (0x8ABBB8, 0x8ABE10):
        assert rel[a] == 0x1797A0 and mem(a + 8, 24) == bytes(24)
    assert mem(0x1797A0, 8) == b"\xff" * 8
    ins(0x7F2B98, "adr x9, #0x8abbb8")
    ins(0x7F2BE8, "adr x8, #0x8abe10")
    ins(0x7F2BD8, "str xzr, [x19]")
    ins(0x7F2C14, "stur q1, [x19, #8]")
    ins(0x7F2C0C, "stur q5, [x19, #0x48]")
    ins(0x7F2C1C, "stur q0, [x19, #0x68]")
    symbol(0x836C70, "core::cell::panic_already_borrowed")
    symbol(0x7F0918, "StringCache::fetch")
    for pc, expected in {
        0x7D6238: "ldr x8, [x21, #0x1370]",
        0x7D623C: "cbnz x8, #0x7d63c8",
        0x7D6240: "mov x8, #-1",
        0x7D6250: "str x8, [x21, #0x1370]",
        0x7D6244: "adrp x10, #0x197000",
        0x7D6258: "ldr q0, [x10, #0x3c0]",
        0x7D6268: "mov w9, #0x13b8",
        0x7D62B8: "mov w9, #0x1378",
        0x7D62B4: "mov w8, #0x6d64",
        0x7D62C4: "movk w8, #0xbfdd, lsl #16",
        0x7C27D0: "ldr x8, [x20, #0x1470]",
        0x7C27D4: "cbnz x8, #0x7c2984",
        0x7C27D8: "mov x8, #-1",
        0x7C27E4: "str x8, [x20, #0x1470]",
        0x7C27EC: "adrp x10, #0x197000",
        0x7C27F4: "ldr q0, [x10, #0xd60]",
        0x7C2800: "mov w9, #0x14b8",
        0x7C285C: "mov w8, #0x1478",
        0x7C2860: "mov w7, #0x9528",
        0x7C2884: "movk w7, #0xbd22, lsl #16",
    }.items():
        ins(pc, expected)
    for (
        cls,
        meth,
        clsaddr,
        nameaddr,
        pair,
        start,
        enter,
        entry,
        hit,
        jump,
        miss,
        loader,
        store,
        fetch,
        dispatch,
        ptrcall,
        panic,
        loc,
        filename,
    ) in [
        (
            "Control",
            "accept_event",
            0x26FB08,
            0x26FB0F,
            0x1973C0,
            0x7D61FC,
            0x7D6280,
            0x7E29EC,
            0x7D6288,
            "x22, #0x7d6370",
            0x7D62E4,
            0x7F1E04,
            0x7D6368,
            0x7D6374,
            0x7D63A4,
            0x7AD324,
            0x7D63CC,
            0x8AA268,
            "table_scene_classes.rs",
        ),
        (
            "Array",
            "size",
            0x26EBE8,
            0x195A70,
            0x197D60,
            0x7C2794,
            0x7C2820,
            0x7E2B90,
            0x7C2828,
            "x23, #0x7c2918",
            0x7C2888,
            0x7F25A4,
            0x7C2908,
            0x7C291C,
            0x7C295C,
            0x7D8444,
            0x7C2988,
            0x8A99C0,
            "table_builtins.rs",
        ),
    ]:
        symbol(start, "::" + meth)
        symbol(entry, "hashbrown::rustc_entry")
        symbol(
            loader, "load_class_method" if cls == "Control" else "load_builtin_method"
        )
        symbol(
            ptrcall,
            "dispatch_class_ptrcall" if cls == "Control" else "out_builtin_ptrcall",
        )
        assert (
            mem(clsaddr, len(cls)).decode() == cls
            and mem(nameaddr, len(meth)).decode() == meth
        )
        assert struct.unpack("<QQ", mem(pair, 16)) == (len(meth), api["4.6"][cls])
        call(enter, entry)
        ins(hit, "cbz " + jump)
        call(miss, loader)
        ins(
            store,
            "stur x0, [x8, #-8]" if cls == "Control" else "stp x9, x0, [x8, #-0x10]",
        )
        ins(
            fetch, "ldur x20, [x20, #-8]" if cls == "Control" else "ldur x8, [x21, #-8]"
        )
        call(dispatch, ptrcall)
        ins(panic, f"adr x0, #{loc:#x}")
        call(panic + 4, 0x836C70)
        print(
            f"{cls}::{meth} {start:#x}, hash={api['4.6'][cls]:#x}, entry {enter:#x}, hit {hit:#x} cbz {jump}, miss {miss:#x} -> {loader:#x}, store/read {store:#x}/{fetch:#x}, dispatch {dispatch:#x}"
        )
        location(loc, filename, 28, 36)
    ins(0x7D62B0, "ldr x0, [x21, #0x4e8]")
    ins(0x7C2858, "ldr x0, [x20, #0x1b0]")
    ins(0x7F1E7C, "blr x19")
    ins(0x7F25EC, "blr x21")
    for pc in (0x7F1E50, 0x7F1E68, 0x7F25DC):
        call(pc, 0x7F0918)
    print(
        "Control: count static BLR sites and BL StringCache::fetch, not runtime executions"
    )
    for pc, addr, name, expected in [
        (0x7EDE58, 0x7EB5E0, "GDExtensionInterface::load", (176, 0)),
        (0x7EDE68, 0x7F47C8, "BuiltinLifecycleTable::load", (277, 0)),
        (0x7EDEB0, 0x7F2C68, "UtilityFunctionTable::load", (113, 113)),
        (0x7EE27C, common, "BuiltinMethodTable::load", (0, 0)),
    ]:
        call(pc, addr)
        symbol(addr, name)
        ops = list(md.disasm_lite(mem(addr, sizes[addr]), addr))
        assert len(ops) * 4 == sizes[addr]
        counts = (
            sum(op == "blr" for _, _, op, _ in ops),
            sum((op, args) == ("bl", "#0x7f0918") for _, _, op, args in ops),
        )
        assert counts == expected, (name, counts)
        print(f"  {pc:#x} -> {addr:#x} {name} {counts}")
    print("OK: static checks on this ARM64 image only")


if __name__ == "__main__":
    main()
