"""M6 screened Linux 0x89..0x8b entries, checked against the two pinned x64 images.

The M6 snapshot determines the sample, never the verdict. An independent
macOS method can corroborate a family without proving identical Rust type
arguments, Linux names, or folding. Linux code executes only in Unicorn.
"""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import io
import re
import struct
import sys

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from macos_symbols import Mach
from teamwork_gdext_near import Probe
from teamwork_review import OUT, PROJECTION_SHA
from v2_task_d12_calls import x86c
from v3_task_e_gdext import LinuxElf, REPO_ROOT, VerificationError, check

REF = REPO_ROOT / ".reference"
MAC_SHA = "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6"
GD, STD, OTHER = "na:gdext-glue", "na:std-mono", "na:other"
SPLITS = {0x890228: 0x890220, 0x8a83e0: 0x8a8380, 0x8a85f1: 0x8a85e0, 0x8a8d47: 0x8a8cf0}
CLASS, BUILTIN, UTILITY = 0x887f30, 0x887f90, 0x887fa0
DISPATCH = {
    CLASS: ("class", 0x4eac30, 0x51e2c0, 12),
    BUILTIN: ("builtin", 0x4eac80, 0x51e230, 4),
    UTILITY: ("utility", 0x4eaca0, 0x51e290, 2),
}


def projection(elf):
    data = OUT.read_bytes()
    check(hashlib.sha256(data).hexdigest() == PROJECTION_SHA, "M6 projection")
    screened = {int(r["addr"], 16): (int(r["fde_start"], 16), int(r["fde_end"], 16))
                for r in csv.DictReader(io.StringIO(data.decode()), delimiter="\t")
                if r["audit_set"] == "C" and r["triage_sub"] == "region:gdext"
                and r["audit_depth"] == "automated-screening"}
    sample = {a: span for a, span in screened.items() if 0x890000 <= a < 0x8c0000}
    check(len(screened) == 276 and len(sample) == 267, "M6 screened subset")
    check({a: b for a, (b, _) in sample.items() if a != b} == SPLITS, "interior labels")
    for a, (b, c) in sample.items():
        check(b <= a < c and elf.fdes[b] == (b, c), f"FDE {a:#x}")
        code = elf.disasm_at(b)
        check(code[-1].address + code[-1].size == c, f"decode {b:#x}")
        if a != b:
            check(a not in elf.fdes and b in sample and
                  any(i.address < a < i.address+i.size for i in code), f"split {a:#x}")
    return {b for b, _ in sample.values()}


def fmt(xs):
    return ",".join(map(hex, xs))


def offsets(code):
    return [i.operands[0].mem.disp for i in code if i.mnemonic in ("call", "jmp")
            and i.operands[0].type == X86_OP_MEM and i.operands[0].mem.base != X86_REG_RIP
            and i.operands[0].mem.disp > 0]


def immediate_calls(code):
    return [i.operands[0].imm for i in code if i.mnemonic in ("call", "jmp")
            and i.operands[0].type == X86_OP_IMM
            and not code[0].address <= i.operands[0].imm < code[-1].address + code[-1].size]


def moves(code):
    return [i.op_str for i in code if i.mnemonic == "mov" and i.op_str != "rbp, rsp"]


class Catalog:
    def __init__(self):
        self.elf = e = LinuxElf(REF / "game/libgraphwarrust.so")
        check(e.reloc(0x9bac98) == 0x3c2530 and e.reloc(0x9ba6b0) == 0x9c18f0, "GOT controls")
        check("godot-ffi/src/binding/single_threaded.rs:170" in e.fn_locs(0x8cf4b0), "binding")
        self.sample = projection(e)
        self.features = {a: e.fn_features(a) for a in self.sample}
        blob = (REF / "macos/libgraphwarrust-x86_64.dylib").read_bytes()
        check(hashlib.sha256(blob).hexdigest() == MAC_SHA, "Mac x64")
        self.mac = Mach("x86_64", blob, extra_crates=(b"",))
        self.names = defaultdict(list)
        for name, sites in self.mac.names.items():
            for site in sites:
                self.names[site].append(name)
        self.out = {}

    def ops(self, m):
        return list(self.elf.cs.disasm(self.mac.span(m), m))

    def witness(self, m, text):
        check(text and any(text in s for s in self.names[m]), f"Mac {m:#x}: {text}")

    def unique(self, suffix):
        hits = [(n, a) for n, addrs in self.mac.names.items() if n.lower().endswith(suffix.lower()) and
                n.startswith("<godot_core::gen::classes::") for a in addrs]
        check(len(hits) == 1, suffix)
        return hits[0]

    def calls(self, a):
        return self.features[a]["callees"]

    def put(self, a, role, m, detail, cls=GD, sub="godot-core"):
        check(a in self.sample and a not in self.out, f"unexpected/duplicate entry {a:#x}")
        check(not m or self.names[m], f"missing Mach-O witness {m:#x}")
        self.out[a] = cls, sub, role, m, detail

    def classes(self):
        e = self.elf
        names = set()
        for a in sorted(self.sample):
            if e.fdes[a][1] - a != 43:
                continue
            cold, = self.calls(a)
            base = self.features[a]["rip_addrs"][0]
            check(self.features[a]["rip_addrs"] == [base, base+4]*2 and
                  len([i for i in e.disasm_at(a) if i.mnemonic == "movzx"]) == 2, hex(a))
            vt, _ = e.fn_features(cold)["rip_addrs"]
            init = e.reloc(vt+24)
            check(e.is_rust_vtable_header(vt) and "once.rs" in e.fn_locs(cold), hex(cold))
            code = e.disasm_at(init)
            i, = [j for j, ins in enumerate(code) if ins.op_str.startswith("rdi, [rip")
                  and code[j+1].op_str.startswith("esi, ")]
            ptr = e.rip_target(code[i])
            check(code[i+1].mnemonic == "mov" and code[i+1].op_str.startswith("esi, ") and
                  code[i+1].operands[1].type == X86_OP_IMM and code[i+2].mnemonic == "call"
                  and e.reloc(e.rip_target(code[i+2])) == 0x8bc660, hex(init))
            size = code[i+1].operands[1].imm
            name = e.rd(ptr, size).decode("ascii")
            check(1 <= size <= 64 and name not in names and name.isalnum(), name)
            names.add(name)
            role, m = self.unique(f"::{name} as godot_core::obj::traits::GodotClass>::class_id")
            once, = immediate_calls(self.ops(m))
            self.witness(once, role)
            self.put(a, role, m, f"OnceLock {base:#x}; {cold:#x} vt {vt:#x}+24 -> {init:#x}; "
                     f"{ptr:#x}+{size} '{name}' -> 0x8bc660")
        check(len(names) == 35, "ClassId count")
        for a in (0x8901d0, 0x89ed60, 0x89eda0, 0x8b9ac0, 0x8ba080):
            helper, = self.calls(a)
            refs = e.fn_features(helper)["rip_addrs"]
            check("classes/class_runtime.rs" in e.fn_locs(helper), hex(helper))
            matches = [name for name in names if any(
                e.rd(x, len(name)+1) == name.encode()+b"\0" for x in refs)]
            name, = matches
            role, m = self.unique(f"::{name} as "
                                  "godot_core::obj::traits::Singleton>::singleton")
            dest, = immediate_calls(self.ops(m))
            self.witness(dest, "cached_singleton")
            owner = role[1:role.index(" as ")]
            self.witness(dest, owner)
            check(any(e.rd(x, len(owner)) == owner.encode() for x in refs), hex(a))
            self.put(a, role, m, f"jmp {helper:#x}; class_runtime.rs, {name}\\0, full type; Mac {dest:#x}")

    def ptrcalls(self, emu):
        e = self.elf
        for dispatch, (kind, m, wrapper, n) in DISPATCH.items():
            self.witness(m, "godot_core::meta::signature::dispatch_" + kind + "_ptrcall")
            self.witness(wrapper, "::out_" + kind + "_ptrcall")
            check(immediate_calls(self.ops(wrapper)) == [m], f"Mac {kind}")
            if dispatch == CLASS:
                for code in (e.disasm_at(dispatch), self.ops(m)):
                    check("rax, qword ptr [rax + 0x410]" in moves(code), "class method slot")
            else:
                check(moves(e.disasm_at(dispatch)) == moves(self.ops(m)), kind)
            targets = {a for a in self.sample if self.calls(a) == [dispatch]
                       and e.fdes[a][1]-a in (32, 39)}
            check(len(targets) == n, f"{kind} wrappers")
            for a in sorted(targets):
                check(moves(e.disasm_at(a)) == moves(self.ops(wrapper)), hex(a))
                check(e.disasm_at(a)[-1].mnemonic == "jmp", hex(a))
                emulate_dispatch(emu, a, dispatch)
                self.put(a, f"godot_core::meta::signature out_{kind}_ptrcall [closure family]",
                         wrapper, f"jmp {dispatch:#x}; Mac -> {m:#x}; synthetic arguments forwarded")


    def interface_pair(self, a, m, tag, role=""):
        e = self.elf
        f = self.features[a]
        ops = self.ops(m)
        self.witness(m, tag)
        check(0x9ba6b0 in f["rip_addrs"] and 0x8cf4b0 in f["callees"], f"binding {a:#x}")
        check(0x7c9450 in {e.rip_target(i) for i in ops}, f"Mac binding {m:#x}")
        lo, mo = f["iface_offs"], offsets(ops)
        # Linux may inline the extra Variant clone and destruction on the
        # conversion error arm. Retain the successful type-specific call.
        if a in (0x8bcac0, 0x8bccb0):
            check(lo == mo[:-1] + [0x98, 0xa8, mo[-1]], f"extra clone {a:#x}")
        else:
            check(lo == mo, f"binding slots {a:#x}")
        if not lo:
            def loaded(code):
                return [i.operands[1].mem.disp for i in code if i.mnemonic == "mov"
                        and i.operands[1].type == X86_OP_MEM and i.operands[1].mem.base != X86_REG_RIP
                        and i.operands[1].mem.disp > 0x200]
            lo = loaded(e.disasm_at(a))
            check(lo and lo == loaded(ops), f"indirect slots {a:#x}")
        detail = f"binding GOT 0x9ba6b0 / Mach-O 0x7c9450; slots {fmt(lo)}"
        if lo[:2] == [0x150, 0xad8] and len(lo) >= 6:
            def variant(code):
                return next(i.operands[1].imm for i in code if i.mnemonic == "cmp"
                            and i.op_str.startswith("eax, ") and i.operands[1].type == X86_OP_IMM)
            kind = variant(e.disasm_at(a))
            check(variant(ops) == kind, f"Variant tag {a:#x}")
            detail += f"; tag {kind}"
        if not role:
            role = " | ".join(sorted(self.names[m]))
            if len(self.names[m]) > 1:
                detail += "; two names on Mac, Linux aliasing unknown"
        self.put(a, role, m, detail)

    def interface(self):
        # The last slot discriminates concrete targets even when the
        # argument layouts and all preceding calls are the same.
        for a, m in (
            (0x89b5e0, 0x5193b0), (0x89b7a0, 0x519540), (0x8a04c0, 0x4fcf90),
            (0x8a0650, 0x51cef0), (0x8a07e0, 0x4fd3d0), (0x8a6890, 0x5214f0),
            (0x8a6a10, 0x521650), (0x8a6ba0, 0x4fce30), (0x8a6d30, 0x51b440),
            (0x8a6ec0, 0x51b180), (0x8a7050, 0x4fd710), (0x8a71e0, 0x4fd870),
            (0x8a7370, 0x51af90), (0x8a74f0, 0x51d060), (0x8a7840, 0x51b2e0),
            (0x8b3df0, 0x5025d0), (0x8b3f70, 0x502400), (0x8b4130, 0x502250),
            (0x8bcac0, 0x51d1c0), (0x8bccb0, 0x4fd5a0),
        ):
            self.interface_pair(a, m, "GodotFfiVariant>::ffi_from_variant")
        for a, m in (
            (0x89bc00, 0x51a120), (0x89be50, 0x51a2a0), (0x89bfe0, 0x519e20),
            (0x89c170, 0x519fa0), (0x89c3a0, 0x51a5a0), (0x89c660, 0x519ca0),
            (0x89c7f0, 0x51a420), (0x89c980, 0x51a8a0), (0x89cca0, 0x519b20),
            (0x89f000, 0x4f1d30), (0x8a1bd0, 0x4fccc0), (0x8aa130, 0x5134b0),
        ):
            self.interface_pair(a, m, "as core::fmt::Debug>::fmt")
        for a, m in (
            (0x89bb30, 0x51add0), (0x89bb70, 0x51ae10), (0x89bbb0, 0x51ae70),
            (0x89ee50, 0x525790), (0x89ee90, 0x5257d0), (0x89ef00, 0x525860),
            (0x89ef40, 0x5258a0), (0x8a12a0, 0x51cdb0), (0x8a12e0, 0x51cdf0),
            (0x8a1350, 0x51ce70), (0x8a7d90, 0x5213f0), (0x8a7dd0, 0x521430),
            (0x8a7e40, 0x5214b0),
        ):
            self.interface_pair(a, m, "PackedElement>::ffi_")
        for a, m, tag in (
            (0x8907a0, 0x512760, "FmtInterceptor"), (0x8950e0, 0x50ac70, "pad_if_needed"),
            (0x896310, 0x51ad10, "GString as core::convert::From<&str>"),
            (0x89b1f0, 0x5196d0, "Option<"), (0x89b380, 0x51b750, "FromGodot>::from_variant"),
            (0x89b770, 0x519510, "GString as"), (0x89bb00, 0x51ad90, "From<&alloc::string::String>"),
            (0x89d710, 0x519320, "from_arg_ptr"), (0x89d750, 0x519360, "move_return_ptr"),
            (0x8a0340, 0x4fc3b0, "unchecked_from_variant"), (0x8a18d0, 0x51d510, "i32 as"),
            (0x8a1e20, 0x50ef90, "ExDrawPolygon"), (0x8a2440, 0x520980, "utilities::str"),
            (0x8a47a0, 0x51ad50, "StringName as core::convert::From<&str>"),
            (0x8a47d0, 0x4fcbf0, "global_enums::Error"), (0x8a4e00, 0x51d320, "i32 as"),
            (0x8a6310, 0x50fb90, "can_convert_godot_strict"),
            (0x8a76a0, 0x5196a0, "StringName as"), (0x8a7d10, 0x50d5d0, "get_type"),
            (0x8b32c0, 0x4fd9d0, "AsArg"), (0x8b3390, 0x4fda10, "AsArg"),
            (0x8b40f0, 0x502210, "bool as"), (0x8bb000, 0x508560, "with_kind_value"),
            (0x8bb0d0, 0x508480, "with_kind_value"), (0x8bb1a0, 0x5083a0, "with_kind_value"),
            (0x8bb390, 0x50f8a0, "class_id::cleanup"), (0x8bb4d0, 0x50df80, "script_from_variant"),
        ):
            self.interface_pair(a, m, tag)
        # Multiple generic arguments or neighboring wrappers may give the
        # same slot. Do not choose a Linux type solely from the Mach-O name.
        for addresses, m, tag, role in (
            ((0x8903f0,), 0x4fb290, "StringName", "StringName drop"),
            ((0x895850, 0x89cfb0), 0x51e0b0, "Callable", "Callable drop"),
            ((0x895880,), 0x51ddf0, "GodotElementShape", "shape drop with three GString fields"),
            ((0x89ce90,), 0x514600, "StringName", "optional StringName drop"),
            ((0x89cfe0, 0x8a1780, 0x8a4550, 0x8a8c40, 0x8a9410), 0x50a510, "ConvertError",
             "error drop with Variant field"),
            ((0x8a1210, 0x8a1660), 0x4f1ce0, "Dictionary", "Dictionary drop"),
            ((0x8a1630, 0x8a8cc0), 0x509af0, "Array", "Array drop"),
            ((0x8a1800,), 0x51ba30, "PropertyInfo", "property drop with StringName and GString fields"),
            ((0x8a6800, 0x8a6840, 0x8aa280), 0x513300, "Variant", "Variant copy"),
            ((0x8a7ce0, 0x8b9a30), 0x50d590, "Variant", "Variant nil constructor"),
            ((0x8a88f0, 0x8a8b70, 0x8aa4f0), 0x51ac10, "StringName", "string-like Debug via GString"),
            ((0x8a8da0, 0x8aa2c0), 0x513390, "Variant", "Variant drop"),
            ((0x8a9490,), 0x509290, "Option", "optional Variant drop"),
            ((0x8b0310,), 0x4f2840, "OutParamTuple", "outgoing GString argument conversion"),
            ((0x8bc7a0,), 0x513ae0, "GString", "GString to String conversion"),
        ):
            for a in addresses:
                self.interface_pair(a, m, tag, "godot_core " + role + " [family]")

    def builtins(self):
        e = self.elf
        for a, m, ty, method in (
            (0x89bba0, 0x51ae50, "String", "is_empty"), (0x89bbf0, 0x51aeb0, "String", "size"),
            (0x89eec0, 0x525810, "Byte", "is_empty"), (0x89eed0, 0x525830, "Byte", "push_back"),
            (0x89ef80, 0x5258e0, "Byte", "size"), (0x89ef90, 0x525900, "Byte", "resize"),
            (0x8a1310, 0x51ce30, "Vector2", "push_back"), (0x8a7e00, 0x521470, "Color", "push_back"),
        ):
            callee, = self.calls(a)
            check("table_builtins.rs" in e.fn_locs(callee), hex(callee))
            ops = e.disasm_at(callee)
            args = []
            for i, ins in enumerate(ops[:-2]):
                ptr = e.rip_target(ins)
                size = ops[i+2]
                if (ins.mnemonic == "lea" and ptr and ptr < 0x340000 and size.mnemonic == "mov"
                        and size.operands[1].type == X86_OP_IMM and 0 < size.operands[1].imm < 64):
                    args.append(e.rd(ptr, size.operands[1].imm))
            name = f"Packed{ty}Array"
            check(args[:2] == [name.encode(), method.encode()], f"length-bound literals {callee:#x}")
            self.witness(m, "PackedElement>::op_" + method)
            self.put(a, self.names[m][0], m, f"{callee:#x} {name}/{len(name)} {method}/{len(method)}")


    def formatters(self, h):
        e = self.elf
        buf = h.words(2048, h.alloc(2048), 0)
        formatter = h.words(buf, 0x9b1838, 32, 0)

        def debug(a, ptr, answer, flags=0):
            h.wq(buf+16, 0)
            h.wq(formatter+16, flags | 32)
            check(h.invoke(a, ptr, formatter) & 255 == 0 and h.string(buf) == answer.encode(),
                  f"format {a:#x} {answer}")

        for vt, char, string in ((0x9b1838, 0x890600, 0x890710), (0x9b2b30, 0x8ba410, 0x8ba520)):
            check(e.is_rust_vtable_header(vt) and e.u64(vt+8) == 24 and
                  (e.reloc(vt+24), e.reloc(vt+32)) == (string, char), hex(vt))
            h.wq(buf+16, 0)
            for c in "qβ星🎲":
                check(h.invoke(char, buf, ord(c)) & 255 == 0, "UTF-8")
            check(h.invoke(string, buf, h.block(b" xyz"), 4) & 255 == 0 and
                  h.string(buf) == "qβ星🎲 xyz".encode(), "write_str")
            for a, m, k in ((char, 0x513b80, "char"), (string, 0x513cd0, "str")):
                self.witness(m, f"String as core::fmt::Write>::write_{k}")
                self.put(a, self.names[m][0], m, f"vtable {vt:#x}; UTF-8 1+2+3+4 bytes, append 4",
                         STD, "spec-fmt")

        data = h.block(struct.pack("<16f", *range(1, 17)))
        vector = h.block(struct.pack("<4i", 1, -2, 3, -4))
        neg = h.words((1 << 64) - 1)
        for a, bits, signed, indirect in (
            (0x89efd0, 32, True, False), (0x8a1dc0, 64, True, False), (0x8a1df0, 64, False, False),
            (0x8a4750, 32, True, False), (0x8ba3e0, 32, True, False), (0x8a4340, 64, True, True),
            (0x8a4370, 8, False, True), (0x8a4400, 32, True, True), (0x89c590, 64, False, True),
        ):
            n = (1 << bits) - 1
            obj = h.words(neg) if indirect else neg
            for flags, answer in ((0, "-1" if signed else str(n)), (1 << 25, f"{n:x}"), (1 << 26, f"{n:X}")):
                debug(a, obj, answer, flags)
            kind = ("i" if signed else "u") + str(bits)
            self.put(a, "core::fmt::Debug integer [" + kind + " width]", 0,
                     f"all bits set; signed={int(signed)}; x/X flags; callees {fmt(self.calls(a))}",
                     STD, "spec-fmt")
        for a, ptr, token, answer in (
            (0x8a4330, h.words(h.block(struct.pack("<d", 1.5))), "f64", "1.5"),
            (0x8a43d0, h.words(data), "f32", "1.0"),
            (0x8a4450, h.words(neg), "unsigned 64-bit", "18446744073709551615"),
            (0x8a43c0, h.words(neg), "pointer", "0xffffffffffffffff"),
            (0x89ce30, h.words(h.words(0)), "Option", "None"),
            (0x896030, h.words(4, h.block(b"test"), 4), "byte list", "[116, 101, 115, 116]"),
        ):
            debug(a, ptr, answer)
            self.put(a, "core::fmt::Debug [" + token + " family]", 0,
                     f"output {answer}; callees {fmt(self.calls(a))}", STD, "spec-fmt")

        def vec(n, first):
            return "Vector%d { " % n + ", ".join(f"{c}: {first+i}.0" for i, c in enumerate("xyzw"[:n])) + " }"

        def array(n):
            return "[" + ", ".join(vec(n, 1+i*n) for i in range(n)) + "]"

        zero = h.words(*([0] * 24))
        err = ("ConvertError { kind: FromGodot(BadDictionaryType(DictionaryMismatch { expected_key: Untyped, "
               "expected_value: Untyped, actual_key: Untyped, actual_value: Untyped })), value: None }")
        for a, m, name, ptr, answer in (
            (0x890220, 0x51c9b0, "Rid", h.words(neg), "Valid(18446744073709551615)"),
            (0x89bd90, 0x521240, "Vector3", h.words(data), vec(3, 1)),
            (0x8aa3d0, 0x521ad0, "Vector3", data, vec(3, 1)),
            (0x8a8630, 0x4fc8b0, "Plane", h.words(data), f"Plane {{ normal: {vec(3, 1)}, d: 4.0 }}"),
            (0x8a89c0, 0x4fcb50, "Vector4i", h.words(vector), "Vector4i { x: 1, y: -2, z: 3, w: -4 }"),
            (0x8a8780, 0x51caf0, "Projection", h.words(data), f"Projection {{ cols: {array(4)} }}"),
            (0x8a8a60, 0x521130, "Aabb", h.words(data),
             f"Aabb {{ position: {vec(3, 1)}, size: {vec(3, 4)} }}"),
            (0x8a8ad0, 0x51aa20, "Quaternion", h.words(data), "Quaternion { x: 1.0, y: 2.0, z: 3.0, w: 4.0 }"),
            (0x89c5d0, 0x5210a0, "Vector3", h.words(data), array(3)),
            (0x8a1440, 0x4fc800, "Vector4", h.words(data), array(4)),
            (0x8a1b70, 0x524490, "ConvertError", zero, err), (0x8a4690, 0x524490, "ConvertError", zero, err),
        ):
            debug(a, ptr, answer)
            self.witness(m, name)
            self.put(a, self.names[m][0], m, f"Debug {name}; checked all {len(answer)} output bytes")
        debug(0x890220, h.words(zero), "Invalid")
        debug(0x89d680, neg, "-1")
        debug(0x89d680, h.words(42), "42")
        check(0x9bf218 in e.fn_features(0x8a3bf0)["rip_addrs"] and e.reloc(0x9bf218) == 0x89d680,
              "instance ID Display")
        self.witness(0x51b0f0, "InstanceId")
        self.put(0x89d680, self.names[0x51b0f0][0], 0x51b0f0, "0x8a3bf0 -> 0x9bf218; -1 and 42")
        dispatch = 0x8b34a0
        for tag, answer in enumerate(("null", "false", "0", "0.0")):
            debug(dispatch, h.words(tag, 0), answer)
        self.witness(0x502730, "VariantDispatch")
        self.put(dispatch, self.names[0x502730][0], 0x502730, "tags 0..3; null, false, 0, 0.0")
        seen = []
        for a, dest, tag, name in (
            (0x890210, 0x890460, 26, "Signal"), (0x89c530, 0x89d2d0, 25, "Callable"),
            (0x8a1420, 0x8a1bd0, 28, "Array"), (0x8a1430, 0x89f000, 27, "Dictionary"),
        ):
            check(self.calls(a) == [dest] and a in self.features[dispatch]["rip_addrs"], hex(a))
            h.hook(dest, lambda _, target=dest: seen.append(target) or 0)
            seen.clear()
            debug(dispatch, h.words(tag, *([1] * 10)), "")
            check(seen == [dest], f"VariantDispatch tag {tag}")
            self.put(a, f"godot_core {name} Debug [forwarder]", 0,
                     f"VariantDispatch tag {tag} -> ref -> {dest:#x}")
        check(self.calls(0x8a86a0) == [0x8aa130], "Variant Debug")
        self.put(0x8a86a0, "godot_core Variant Debug [forwarder]", 0, "ref -> 0x8aa130 Variant Debug")
        for a in (0x89be10, 0x89d6c0):
            check(0x89ce80 in self.features[a]["rip_addrs"] and self.calls(a) == [0x924da0], hex(a))
            self.put(a, "godot_core GString Debug [format wrapper]", 0, "Display via 0x89ce80")
        for a in (0x89ce80, 0x89d700):
            check(self.calls(a) == [0x8950e0], hex(a))
            self.put(a, "godot_core GString Display [format wrapper]", 0, "pad_if_needed via 0x8950e0")

    def other(self):
        self.formatters(Probe())
        self.lifecycle()
        self.library(Probe())


    def same_code(self, a, b):
        def body(addr):
            e = self.elf
            out = []
            for ins in e.disasm_at(addr):
                arg = ins.op_str
                if e.rip_target(ins) is not None:
                    arg = (arg.split("[rip")[0], e.rip_target(ins))
                elif ins.mnemonic.startswith("j") and ins.operands[0].type == X86_OP_IMM:
                    target = ins.operands[0].imm
                    if addr <= target < e.fdes[addr][1]:
                        arg = target-addr
                out.append((ins.mnemonic, arg))
            return out
        check(body(a) == body(b), f"distinct bodies {a:#x}/{b:#x}")

    def lifecycle(self):
        e = self.elf
        check("src/meta/class_id.rs:" in e.fn_locs(0x8bb680), "class cache insert")
        for a, flag in ((0x8bc470, "owned"), (0x8bc660, "static")):
            check(self.calls(a)[:4] == [0x8c6200, 0x8bb680, 0x8f5db0, 0x907300], "ClassId cache")
            self.put(a, f"godot_core::meta::class_id::ClassId::new_dynamic [{flag} path]",
                     0x5072c0, "0x8c6200 lock -> 0x8bb680 insert -> unlock; ClassId::new_dynamic family")
        self.witness(0x5072c0, "ClassId>::new_dynamic")
        self.witness(0x50edb0, "ClassIdCache>::new")
        check(0x8c6ad0 in self.calls(0x8bbf90) and 0x8a9ac0 in e.fn_features(0x8c6ad0)["callees"]
              and self.calls(0x8bbf90).count(0x907bc0) == 2 and e.reloc(0x9c1770) == 0x8bbf90,
              "cache map initializers")
        check("edi, 0x28" in moves(e.disasm_at(0x8bbf90)) and
              "qword ptr [rbx + 0x40], rdx" in moves(e.disasm_at(0x8bbf90)), "ClassIdCache layout")
        self.put(0x8bbf90, self.names[0x50edb0][0], 0x50edb0,
                 "0x9c1770; 40 B entry + two map states; 0x8c6ad0 insert empty string")
        for a, target, m, member in ((0x8937d0, 0x8930a0, 0x51ea30, 0x51e2f0),
                                     (0x893820, 0x893870, 0x51ea90, 0x51eaf0)):
            check(self.calls(a) == [target, 0x893540] and "r9d, 6" in moves(e.disasm_at(a)), hex(a))
            self.witness(m, "GodotShape")
            check(immediate_calls(self.ops(m)) == [member, 0x51e780], hex(m))
            self.witness(0x51e780, "GodotShape>::to_property")
            self.put(a, "godot_core::meta::shape::GodotShape [hint -> property]",
                     m, f"hint {target:#x}; usage=6; common 0x893540; exact field role inferred")

        for a, dst, owner, token in ((0x895560, 0x8a7fa0, 0x8b9870, "async runtime"),
                                     (0x8a1600, 0x8a8180, 0x8a0270, "autoloads"),
                                     (0x8b33d0, 0x8a8100, 0x8b42c0, "signal cache")):
            slots = [s for s in e.fn_features(owner)["rip_addrs"] if e.reloc(s) == a]
            check(slots and self.calls(a) == [dst] and self.features[a]["plt_calls"] == ["__tls_get_addr"]
                  and 0x908ba0 in e.fn_features(dst)["callees"], f"TLS {a:#x}")
            self.put(a, "thread_local! accessor [" + token + "]", 0,
                     f"{owner:#x} -> {slots[0]:#x}; __tls_get_addr -> {dst:#x}", STD, "spec-tls")
        check("autoload.rs:" in e.fn_locs(0x8a0270) and
              "signal_connections_registry.rs:" in e.fn_locs(0x8c0cf0), "TLS owners")
        for a, m, label, targets in (
            (0x8a8100, 0x5a5520, "Storage", [0x908ba0]),
            (0x8a8380, 0x5034a0, "lazy::destroy", [0x895b80, 0x8a46f0]),
            (0x8a85e0, 0x503690, "eager::destroy", [0x8a9380, 0x8a46f0]),
        ):
            self.witness(m, "sys::thread_local::native")
            self.witness(m, label)
            check(all(t in self.calls(a) for t in targets), hex(a))
            check(0x8a8380 in self.features[0x8a8100]["rip_addrs"] and
                  "byte ptr [rdi + 0x20], 2" in moves(e.disasm_at(0x8a8380)) and
                  "byte ptr [rdi + 8], 2" in moves(e.disasm_at(0x8a85e0)), "TLS register/destroy")
            self.put(a, "std::sys::thread_local::native::" + label + " [family]", m,
                     f"0x8a8100 registers 0x8a8380; calls {fmt(targets)}", STD, "spec-tls")
        check(self.calls(0x8a46f0) == [0x8a7e80, 0x8a9480, 0x905c80] and
              "library/std/src/io/mod.rs:" in e.fn_locs(0x8a7e80) and
              e.rd(0x29e8f0, 61) == b"fatal runtime error: thread local panicked on drop, aborting\n"
              and 0x29e8f0 in e.fn_features(0x8a7e80)["rip_addrs"] and
              "r14d, 0x3d" in moves(e.disasm_at(0x8a7e80)), "TLS panic")
        self.witness(0x5a57d0, "abort_on_dtor_unwind::DtorUnwindGuard")
        self.put(0x8a46f0, self.names[0x5a57d0][0], 0x5a57d0,
                 "0x8a7e80 std::io write 61 B TLS panic message then 0x905c80", STD, "spec-tls")
        self.same_code(0x8a8cf0, 0x43c3c0)
        check(0x8a8cf0 in e.fn_features(0x8a7e80)["callees"] and
              immediate_calls(e.disasm_at(0x8a9480)) == [] and
              [(i.mnemonic, i.op_str) for i in e.disasm_at(0x8a9480)] ==
              [("cmp", "qword ptr [rdi], 0"), ("jne", "0x8a8cf0"), ("ret", "")], "I/O error")
        self.put(0x8a8cf0, "core::ptr::drop_in_place::<std::io::Error> [by-ref]", 0,
                 "0x8a7e80 std::io; all ops of 0x43c3c0; low tag 1 frees payload + owner", OTHER, "drop-glue")
        self.put(0x8a9480, "std::io::Error drop [nullable result]", 0,
                 "0x8a46f0 drops result of 0x8a7e80; null or tail to 0x8a8cf0", OTHER, "drop-glue")
        for a, m, target, name in (
            (0x8a91f0, 0x50a390, 0x8a9380, "SourceError"),
            (0x8a9380, 0x50a430, 0x8a91f0, "InnerCallError"),
        ):
            check("call_error.rs:" in e.fn_locs(0x8a5140) and
                  0x8a91f0 in e.fn_features(0x8a5140)["callees"] and target in self.calls(a)
                  and 0x8a9290 in self.calls(0x8a91f0), hex(a))
            self.witness(m, name)
            self.put(a, "godot_core call error drop [" + name + " family]", m,
                     f"0x8a5140 call_error.rs; recursive pair {target:#x}; 0x8a9290 conversion error",
                     OTHER, "drop-glue")
        for a in (0x8a1690, 0x8a4460, 0x8a9290):
            self.same_code(a, 0x8a1690)
            check(e.reloc(0x9b1ed0) == 0x8a1690 and e.reloc(0x9b2138) == 0x8a4460 and
                  a in (0x8a9290, *self.features[0x8a1b70]["rip_relocs"], *self.features[0x8a4690]["rip_relocs"]),
                  "ConvertError kind destructor")
            self.witness(0x521e50, "convert_error::ErrorKind")
            self.put(a, self.names[0x521e50][0], 0x521e50,
                     "ConvertError Debug vtables 0x9b1ed0/0x9b2138; 232 B matching 0x8a1690", OTHER, "drop-glue")

    def library(self, h):

        e = self.elf
        # Bind the TLS import to a fresh three-word state. No host storage.
        tls, out = h.words(100, 27, 1), h.alloc(120)
        h.hook(0x94ecd0, lambda _: tls)
        check(self.features[0x8a1d50]["plt_calls"] == ["__tls_get_addr"] and
              self.calls(0x8a1d50) == [0x907bc0], "table seed")
        check(h.invoke(0x8a1d50, out) == out and h.rq(tls) == 101 and
              struct.unpack("<6Q", h.rd(out, 48)) == (0x19c030, 0, 0, 0, 100, 27), "empty table")
        self.put(0x8a1d50, "empty Rust table with RandomState [family]", 0,
                 "TLS counter 100 -> 101; empty CTRL, mask/room/length=0; concrete key type unknown",
                 STD, "hashbrown")
        check(h.invoke(0x8bbf90, out) == out and h.rq(tls) == 103 and
              struct.unpack("<12Q", h.rd(out+24, 96))[1:6] == (0, 0, 0, 102, 27) and
              struct.unpack("<3Q", h.rd(out+96, 24)) == (1, 101, 27) and
              h.rq(out) == h.rq(out+16) == 1, "two map initial states")
        h.invoke(0x8bd090)
        check(h.rq(tls) == 104 and self.features[0x8bd090]["plt_calls"] == ["__tls_get_addr"],
              "guard increments thread-local depth")
        self.witness(0x50ce00, "OutCallGuard>::new")
        check(0x8bd090 in e.fn_features(0x3a0a50)["callees"], "outgoing guard caller")
        self.put(0x8bd090, self.names[0x50ce00][0], 0x50ce00, "0x3a0a50; inc dword TLS+0; 103 -> 104")
        for tag in (0, 1, 2):
            p = h.invoke(0x89b1a0, tag)
            check((h.rq(p), h.rq(p+8), h.rd(p+16, 1)) == (1, 1, bytes([tag])), "InitTracker")
        self.witness(0x50d6d0, "InitTracker>::new")
        check("base.rs:" in e.fn_locs(0x40e860) and 0x89b1a0 in e.fn_features(0x40e860)["callees"],
              "base owner")
        self.put(0x89b1a0, self.names[0x50d6d0][0], 0x50d6d0,
                 "0x40e860 base.rs; count pair 1/1; input byte 0/1/2 preserved at +16")
        self.witness(0x4f84b0, "ExInstantiate>::new")
        for caller in (0x40ca50, 0x40cad0):
            check(e.fn_features(caller)["callees"][:2] == [0x8ba620, 0x890880] and
                  "manual_extensions.rs:70:" in e.fn_locs(caller), "PackedScene caller")
        self.literal_pair(0x890880, b"PackedScene", b"instantiate")
        check(h.invoke(0x8ba620, 0x1234, 0x5678, 0x8765) == 0x1234 and
              h.uc.reg_read(x86c.UC_X86_REG_RDX) == 0, "instantiate defaults")
        self.put(0x8ba620, self.names[0x4f84b0][0], 0x4f84b0,
                 "0x40ca50/0x40cad0 -> (self,0) -> 0x890880 PackedScene/instantiate; sharing unknown")
        for a, callee, role in ((0x89ee10, 0x8a41c0, "Gd upcast"),
                                (0x8a7cd0, 0x89b1f0, "Variant to optional Gd")):
            check(self.calls(a) == [callee] and e.disasm_at(a)[0].mnemonic == "jmp", hex(a))
            check("obj/gd.rs:" in e.fn_locs(0x8a41c0) and 0x89b1f0 in self.out, "Gd targets")
            self.put(a, f"godot_core {role} [tail wrapper]", 0, f"jmp {callee:#x}")
        for a, dispatch, slot, m, label in ((0x89b090, 0x894830, 0x11a8, 0x514790, "lookup_validity"),
                                            (0x8a7c40, 0x8b3dd0, 0x11b0, 0x50d510, "is_object_alive")):
            self.witness(m, label)
            check(dispatch in self.calls(a) and self.calls(dispatch) == [UTILITY], "utility dispatch")
            for code in (e.disasm_at(a), self.ops(m)):
                check(any(i.mnemonic == "mov" and i.operands[1].type == X86_OP_MEM
                          and i.operands[1].mem.disp == slot for i in code), f"utility {a:#x}")
            self.put(a, self.names[m][0], m, f"utility slot {slot:#x}; {dispatch:#x} -> {UTILITY:#x}")
        self.literal_pair(0x8abca0, b"CanvasItem", b"draw_arc")
        check(0x89f960 in e.fn_features(0x8abca0)["callees"] and self.calls(0x89f960) == [CLASS],
              "draw_arc")
        self.witness(0x51bc30, "Vector2, f32, f32, f32, i32")
        self.put(0x89f960, "godot_core parameter tuple [CanvasItem::draw_arc]", 0x51bc30,
                 "0x8abca0 CanvasItem/10 draw_arc/8; 0x887f30 class dispatch")
        self.tables()
        self.disposal()
        self.adapters(h)

    def literal_pair(self, callee, lhs, rhs):
        e = self.elf
        ops = e.disasm_at(callee)
        for j, ins in enumerate(ops[:-5]):
            ptr = e.rip_target(ins)
            if ins.mnemonic != "lea" or not ptr or e.rd(ptr, len(lhs)) != lhs:
                continue
            refs = {e.rip_target(i) for i in ops[j:j+9] if i.mnemonic == "lea"}
            sizes = {i.operands[-1].imm for i in ops[j:j+9] if i.mnemonic == "mov"
                     and i.operands[-1].type == X86_OP_IMM}
            if {len(lhs), len(rhs)} <= sizes and any(x and e.rd(x, len(rhs)) == rhs for x in refs):
                return
        raise VerificationError(f"missing literal lengths {callee:#x} {lhs!r}/{rhs!r}")

    def tables(self):
        e = self.elf
        # Compare standard library identities, not concrete key types unless
        # widths, input loads and write counts discriminate them.
        self.witness(0x51cbd0, "as core::hash::Hasher>::write")
        check(abi_shape(e.disasm_at(0x8a9f50)) == abi_shape(self.ops(0x51cbd0)), "Hasher::write")
        self.put(0x8a9f50, self.names[0x51cbd0][0], 0x51cbd0,
                 "matching operation sequence; common callee of six BuildHasher instances", STD, "spec-hash")
        for a, m, count, key in (
            (0x8a94d0, 0x51c480, 1, "8-byte key"),
            (0x8a9630, 0x51c2c0, 6, "BuiltinMethodKey"),
            (0x8a9800, 0x51be50, 1, "1-byte key"),
            (0x8a9960, 0x51c5d0, 2, "&str"),
            (0x8a9ac0, 0x51bfa0, 2, "&String"),
            (0x8a9c30, 0x51c480, 1, "2-byte key"),
        ):
            self.witness(m, "BuildHasher>::hash_one")
            check(self.calls(a) == [0x8a9f50]*count and immediate_calls(self.ops(m)) == [0x51cbd0]*count,
                  f"hash_one {a:#x}")
            refs = [e.rip_target(i) for i in self.ops(m) if e.rip_target(i)]
            lits = self.features[a]["rip_addrs"]
            check(len(refs) == len(lits) == 2 and
                  [e.rd(x, 16) for x in lits] == [self.mac.data[x:x+16] for x in refs], "table literals")
            left, right = abi_shape(e.disasm_at(a)), abi_shape(self.ops(m))
            if a == 0x8a94d0:
                check("edx, 8" in moves(e.disasm_at(a)) and "edx, 2" in moves(self.ops(m))
                      and left[-50:] == right[-50:], "different key width")
            else:
                check(left == right, f"hash_one shape {a:#x}")
            self.put(a, f"std::hash::RandomState::hash_one [{key} family]", m,
                     f"{count} writes via 0x8a9f50 / 0x51cbd0; literals checked; "
                     + ("Mac has a narrower key" if a == 0x8a94d0 else "matching operation sequence"),
                     STD, "spec-hash")

    def disposal(self, h=None):
        if h is None:
            h = Probe()
        e = self.elf
        freed = []
        regs = (x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX)
        h.hook(0x528070, lambda uc: freed.append(tuple(uc.reg_read(r) for r in regs)))
        payload, table = h.alloc(32), h.words(0, 32, 8)
        owner = h.words(payload, table, 11)
        for a in (0x8a8cf0, 0x8a9480):
            for tag in range(4):
                freed.clear()
                h.invoke(a, h.words(owner + tag))
                check(freed == ([(payload, 32, 8), (owner, 24, 8)] if tag == 1 else []), hex(a))
        for a, step, field in ((0x895a60, 24, 0), (0x895af0, 40, 16)):
            vec = h.block(bytes(step*5))
            first, last = h.block(b"abcd"), h.block(b"efgh")
            h.wr(vec+field, struct.pack("<3Q", 4, first, 4))
            h.wr(vec+step*2+field, struct.pack("<3Q", 4, last, 4))
            if field:
                h.wq(vec+step+field, 1 << 63)
                dst = h.alloc(24)
                h.invoke(0x895e90, dst, vec, 3)
                entries = h.rq(dst+8)
                check(h.rq(dst) == h.rq(dst+16) == 3 and entries != vec and
                      h.string(entries+field) == b"abcd" and h.string(entries+2*step+field) == b"efgh" and
                      h.rq(entries+field+8) != first and h.rq(entries+2*step+field+8) != last and
                      h.rq(entries+step+field) == 1 << 63, "40-byte vector clone")
                check(a in self.calls(0x895e90) and 0x895e90 in e.fn_features(0x893f40)["callees"],
                      "iterator owner")
                self.put(0x895e90, "Rust collection [deep copy, stride 40]", 0,
                         "0x893f40; copy two buffers, preserve niche, cleanup via 0x895af0", STD, "spec-vec")
            freed.clear()
            h.invoke(a, h.words(5, vec, 3))
            check(freed == [(first, 4, 1), (last, 4, 1), (vec, 5*step, 8)], hex(a))
            self.put(a, f"Vec element drop [stride {step}, byte buffer at +{field}]", 0,
                     "len 3 cap 5; free two inner buffers then outer allocation", OTHER, "drop-glue")
        check(0x8961c0 in e.fn_features(0x8a7fa0)["callees"] and 0x8a7fa0 in self.calls(0x895560),
              "async storage")
        ptr, obj = h.block(bytes(96)), h.alloc(16)
        vt = h.words(0, 16, 8)
        h.wr(ptr+32, struct.pack("<3Q", 2, obj, vt))
        freed.clear()
        h.invoke(0x8961c0, h.words(3, ptr, 2))
        check(freed == [(obj, 16, 8)], "future slot drop")
        self.witness(0x521b60, "FutureSlot")
        self.put(0x8961c0, "Vec drop [async runtime FutureSlot family]", 0x521b60,
                 "0x895560 TLS; stride 32, tag 2 dynamic payload only; outer retained", STD, "spec-drop")

        freed.clear()
        names = []
        delete = h.alloc(8)
        h.hook(delete, lambda uc: names.append(uc.reg_read(regs[0])))
        h.wr(0x9c18f0 + 0x14f0, b"\1")
        h.wq(0x9c18f0 + 0x1228, delete)
        chain, label = h.block(bytes(120)), h.block(b"test")
        h.wr(chain, struct.pack("<5Q", 4, label, 4, 1, 7))
        h.wq(chain+40, 1 << 63)
        h.invoke(0x8960b0, h.words(3, chain, 2))
        check(freed == [(label, 4, 1)] and names == [chain+32] and
              0x8960b0 in e.fn_features(0x8c26c0)["callees"] and 0x8c26c0 in self.calls(0x8bbf90),
              "ClassId vector destructor")
        self.witness(0x521c30, "ClassIdEntry")
        self.put(0x8960b0, self.names[0x521c30][0], 0x521c30,
                 "0x8bbf90; stride 40, owned label + iface+0x1228 on field +32, outer retained",
                 STD, "spec-drop")

        vec = h.block(b"".join(bytes([j])*64 for j in range(5)))
        head = h.words(5, vec, 1)
        h.invoke(0x89cf50, h.words(0, 0, head, 3, 2))
        check(h.rq(head+16) == 3 and h.rd(vec+64, 128) == bytes([3])*64 + bytes([4])*64, "Drain tail")
        check(0x89d5a0 in e.fn_features(0x8c0cf0)["callees"] and 0x89cf50 in self.calls(0x89d5a0)
              and 0x895c90 in e.fn_features(0x8c0a10)["callees"] and 0x895b80 in self.calls(0x895c90)
              and 0x895b80 in self.calls(0x8a8380), "signal connections")
        for a, m, role, note in (
            (0x89cf50, 0x51db70, "Drain tail guard", "moves two 64 B entries from 3 to 1; length 3"),
            (0x89d5a0, 0x5212d0, "Drain drop", "0x8c0cf0 signal registry; guard 0x89cf50"),
            (0x895c90, 0x51d7d0, "retain_mut", "0x8c0a10 signal registry; element drop 0x895b80"),
        ):
            self.witness(m, "CachedSignalConnection")
            cls, sub = (STD, "spec-vec") if a != 0x89cf50 else (OTHER, "drop-glue")
            self.put(a, f"alloc::vec {role} [CachedSignalConnection family]", m, note, cls, sub)

        # VariantType collection. The fake engine supplies just the type tag.
        h.hook(0x8cf3e0, lambda _: 0)
        tags = (7, 12, 13)
        items = h.block(b"".join(struct.pack("<3Q", t, 0, 0) for t in tags))
        h.wr(0x9c18f0 + 0x14f0, b"\1")
        stub = h.alloc(8)
        h.hook(stub, lambda u: h.rq(u.reg_read(x86c.UC_X86_REG_RDI)))
        h.wq(0x9c18f0 + 0x150, stub)
        dest = h.alloc(24)
        h.invoke(0x8953e0, dest, items, items+72)
        check(h.rq(dest) == h.rq(dest+16) == 3 and
              struct.unpack("<3I", h.rd(h.rq(dest+8), 12)) == tags, "collect VariantType")
        self.witness(0x5217b0, "VariantType")
        self.put(0x8953e0, "alloc::vec collection [Variant::get_type]", 0x5217b0,
                 "three 24 B inputs -> tags 7,12,13 via iface+0x150 -> three u32", STD, "spec-vec")

    def adapters(self, h):
        e = self.elf
        for a, caller, loc, table in ((0x8b3401, 0x8b8fe0, "table_core_classes.rs", 0x9b2478),
                                      (0x8b3434, 0x8a3bf0, "class_runtime.rs", 0x9b2498),
                                      (0x8b3467, 0x89b130, "base_weak_initialization.rs", 0x9b24b8)):
            check(a in e.fn_features(caller)["callees"] and loc in e.fn_locs(caller), hex(caller))
            check(self.calls(a) == [0x925535] and self.features[a]["rip_addrs"] == [table]
                  and e.is_rust_vtable_header(table) and e.u64(table+8) == 8, hex(a))
            self.witness(0x5aa3c5, "core::panicking::assert_failed")
            check(abi_shape(e.disasm_at(a)) == abi_shape(self.ops(0x5aa3c5)), "assertion adapter")
            self.put(a, "core::panicking::assert_failed [argument adapter]", 0x5aa3c5,
                     f"{caller:#x} {loc}; Debug table {table:#x} -> 0x925535", STD, "spec-panic")
        check(self.calls(0x8b9870)[:6] == [0x8c0cf0, 0x8bda70, 0x8bda70, 0x8c0750, 0x8a0270, 0x8bb390] and
              0x9c3918 in self.features[0x8b9870]["rip_addrs"] and
              0x8b9870 in e.fn_features(0x436240)["callees"], "deinit chain")
        check(immediate_calls(self.ops(0x506660))[:6] ==
              [0x508760, 0x50fcf0, 0x50fcf0, 0x50f9e0, 0x4f1b70, 0x50f8a0], "Mac deinit")
        self.witness(0x506660, "gdext_on_level_deinit")
        self.put(0x8b9870, self.names[0x506660][0], 0x506660,
                 "0x436240; disconnect, unregister twice, cleanup, clear autoloads and class IDs")
        h.wr(0x9c3918, b"\0")
        h.invoke(0x894850)
        check(h.rd(0x9c3918, 1) == b"\1", "exit flag")
        self.witness(0x50f9d0, "mark_engine_exiting")
        self.put(0x894850, self.names[0x50f9d0][0], 0x50f9d0, "0x9c3918 0 -> 1; same flag as 0x8b9870")
        self.witness(0x4faed0, "track_callable_connection")
        check(self.calls(0x8b42c0)[:6] == [0x8d53b0, 0x89f2a0, 0x8d53b0, 0x8cf3e0, 0x8cf3e0, 0x8c0a10]
              and immediate_calls(self.ops(0x4faed0))[:6] ==
              [0x5352b0, 0x4f1780, 0x5352b0, 0x5330b0, 0x5330b0, 0x508c20], "connection sequence")
        self.put(0x8b42c0, self.names[0x4faed0][0], 0x4faed0, "two editor guards, 0x9b2470 TLS, 0x8c0a10")
        check(self.calls(0x8b9920) == [0x892e10, 0x528070] and
              h.invoke(0x8b9920, 0, 0, 0, 0) & 255 == 0, "zero argument conversion")
        self.witness(0x506fc0, "InParamTuple>::from_varcall_args")
        self.witness(0x520e10, "merge_varcall_with_defaults")
        check(0x520e10 in immediate_calls(self.ops(0x506fc0)), "merge helper")
        self.put(0x8b9920, self.names[0x506fc0][0], 0x506fc0, "empty args -> 0; 0x892e10 then free")
        self.witness(0x503750, "out_utility_ptrcall_varargs")
        check(self.calls(0x8b99c0) == [0x887c10, 0x528070] and
              0x8b99c0 in self.calls(0x8a2440) and 0x4ea920 in immediate_calls(self.ops(0x503750)),
              "str varargs")
        self.put(0x8b99c0, "godot_core out_utility_ptrcall_varargs [closure]", 0x503750,
                 "0x8a2440 str -> concat pointers 0x887c10, indirect call, free")
        self.witness(0x508640, "ConvertError>::new")
        out = h.alloc(128)
        h.invoke(0x8bb270, out, h.block(b"test"), 4)
        check(h.rq(out+32) == 12 and h.string(h.rq(out+40)) == b"test" and
              0x8bb270 in e.fn_features(0x8a0270)["callees"], "owned conversion message")
        self.put(0x8bb270, self.names[0x508640][0], 0x508640, "0x8a0270; +32 tag 12, +40 owned message")
        self.witness(0x50f740, "extract_panic_message")
        check(0x1a9314 in self.features[0x8bd7f0]["rip_addrs"] and
              e.rd(0x1a9314, 19) == b"\x12(panic of type ID " and
              0x8bd7f0 in e.fn_features(0x8bd360)["callees"], "panic type ID")
        self.put(0x8bd7f0, self.names[0x50f740][0], 0x50f740, "0x8bd360; two type tests; 0x1a9314 format")
        self.witness(0x50fbd0, "is_class_tool")
        check(self.calls(0x8bd950) == [0x8c01d0, 0x8a9c30, 0x8f5db0, 0x907300] and
              immediate_calls(self.ops(0x50fbd0)) == [0x5122c0, 0x51c480, 0x54aa90, 0x5b0e70] and
              all(0x8bd950 in e.fn_features(c)["callees"] for c in (0x449fa0, 0x44a2d0, 0x44a600, 0x44a930)),
              "class tool lookup")
        self.put(0x8bd950, self.names[0x50fbd0][0], 0x50fbd0, "four ClassId callers; 0x8a9c30 hash; unlock")


def abi_shape(code):
    # Ignore register allocation, frame offsets and branch destinations only.
    out = []
    for i in code:
        mn, arg = i.mnemonic, i.op_str
        if (mn in ("nop", "int3", "push", "pop") or (mn, arg) == ("mov", "rbp, rsp")
                or mn in ("sub", "add") and arg.startswith("rsp,")):
            continue
        if mn.startswith("j") or mn == "call":
            arg = ""
        arg = re.sub(r"\[rip[^\]]*\]", "[rip]", arg)
        arg = re.sub(r"\[r[bs]p[^\]]*\]", "[stack]", arg)
        arg = re.sub(r"\b(r(?:[89]|1[012345])[bwd]?|[er]?[abcd]x|[er]?[sd]il?|[abcd][hl]|[er][bs]p|xmm\d+)\b",
                     "R", arg)
        out.append((mn, arg))
    return out

def emulate_dispatch(h, addr, dispatch):
    # Keep the dispatcher itself live. Only the foreign destination and
    # the binding thread check are replaced.
    obj, args, count, result = (0xa1, 0xb2, 0xc3, 0xd4)
    fake, cells, closure = h.alloc(8), h.alloc(32), h.alloc(32)
    interface = 0x9c18f0
    h.uc.mem_write(interface+0x14f0, b"\x01")
    h.uc.mem_write(interface+0x410, struct.pack("<Q", fake))
    h.hook(0x8cf3e0, lambda _: 0)
    regs = (x86c.UC_X86_REG_RDI, x86c.UC_X86_REG_RSI, x86c.UC_X86_REG_RDX, x86c.UC_X86_REG_RCX)
    seen = []
    h.hook(fake, lambda uc: seen.append(tuple(uc.reg_read(r) for r in regs)))
    h.uc.mem_write(cells, struct.pack("<4Q", fake, obj, args, count))
    h.uc.mem_write(closure, struct.pack("<4Q", *(cells + k*8 for k in range(4))))
    h.invoke(addr, closure, result)
    need = {CLASS: (fake, obj, args, result), BUILTIN: (obj, args, result, count),
            UTILITY: (result, obj, args)}[dispatch]
    check(len(seen) == 1 and seen[0][:len(need)] == need, f"{addr:#x}: {seen}")


def controls(catalog):
    # Reject plausible, same-domain alternatives. Require the expected
    # observation to fail, not just any exception in the emulator.
    def rejects(test, reason):
        try:
            test()
        except VerificationError as err:
            check(str(err).startswith(reason), f"negative failed for an unrelated reason: {err}")
            return
        raise VerificationError(f"accepted {reason}")

    rejects(lambda: catalog.interface_pair(0x8a0650, 0x4fd3d0, "GodotFfiVariant"),
            "binding slots 0x8a0650")
    rejects(lambda: catalog.same_code(0x8a8cf0, 0x8a1690), "distinct bodies")
    rejects(lambda: catalog.literal_pair(0x890880, b"PackedScene", b"instantiateControl"),
            "missing literal lengths")
    rejects(lambda: emulate_dispatch(Probe(), 0x8947e0, UTILITY), "0x8947e0:")
    p = Probe()
    p.hook(0x8961c0, lambda _: 0)
    rejects(lambda: catalog.disposal(p), "future slot drop")
    catalog.out.clear()
    p = Probe()
    p.hook(0x89bd90, lambda _: 0)
    rejects(lambda: catalog.formatters(p), "format 0x89bd90")
    catalog.out.clear()


def verify():
    catalog = Catalog()
    controls(catalog)
    catalog.classes()
    catalog.ptrcalls(Probe())
    catalog.interface()
    catalog.builtins()
    catalog.other()
    check(set(catalog.out) == catalog.sample, "incomplete M6 FDE coverage")
    for a, b in SPLITS.items():
        ins, = [i for i in catalog.elf.disasm_at(b) if i.address < a < i.address+i.size]
        _, _, _, m, _ = catalog.out[b]
        catalog.out[a] = (OTHER, "dup:ghidra-split", f"inside {b:#x} [instruction fragment]", m,
                          f"{b:#x} FDE; {ins.mnemonic} at {ins.address:#x} + {a-ins.address} of {ins.size} B")
    return dict(sorted(catalog.out.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--tsv", action="store_true")
    args = parser.parse_args()
    rows = verify()
    print(f"M6 region:gdext 0x89..0x8b: {len(rows)} starts, {len(rows)-len(SPLITS)} FDEs, "
          f"{len(SPLITS)} interior labels, {sum(bool(v[3]) for a, v in rows.items() if a not in SPLITS)} FDEs with Mac witnesses, "
          f"{dict(Counter(v[0] for v in rows.values()))}; 6 negatives rejected", file=sys.stderr)
    if args.tsv:
        writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
        writer.writerow(("addr", "cls", "sub", "role", "mac_x64", "evidence"))
        for a, (cls, sub, role, m, note) in rows.items():
            writer.writerow((hex(a), cls, sub, role, hex(m) if m else "-", note))


if __name__ == "__main__":
    main()
