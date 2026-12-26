#!/usr/bin/env python3
"""Review the nine screened M6 region:gdext entries in Linux 0x440000..0x44ffff.

Original Linux instructions, relocations and synthetic Unicorn inputs are primary.
macOS x86_64 symbols are witnesses, not declarations of the stripped Linux binary.
The M6 projection is a frozen selector. No current triage verdicts are consumed.
"""
import csv
import hashlib
import struct

from capstone.x86 import X86_OP_IMM
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX

from linux_oracle import LinuxOracle, REF_DIR
from v3_task_e_gdext import (
    CrossPlatformSymbols, LinuxElf, REPO_ROOT, VerificationError, check,
)

M6 = REPO_ROOT / "re/fixtures/teamwork_coverage.tsv"
MAC_SHA = "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6"

# Linux FDE -> macOS witness, proposed domain, semantic anchor.
TARGETS = {
    0x442e10: (0x10b890, "na:std-mono", "hashbrown::map::HashMap<godot_core::meta::class_id::ClassId, ()"),
    0x442f90: (0x10c730, "na:std-mono", "hashbrown::map::HashMap<u32, graphwarrust::effect_drawer::EffectData,"),
    0x446e30: (0xee0c0, "na:other", "tiny_http::response::write_message_header"),
    0x447580: (0xd99f0, "na:std-mono", "NulError as core::fmt::Debug"),
    0x4475d0: (0xe5560, "na:std-mono", "String as core::fmt::Write>::write_char"),
    0x4476e0: (0xe5670, "na:std-mono", "String as core::fmt::Write>::write_str"),
    0x447750: (0xd9a40, "na:std-mono", "<usize as core::fmt::Debug>"),
    0x447780: (0x57de0, "na:std-mono", "AddrParseError as core::fmt::Debug"),
    0x44c830: (0x105030, "na:gdext-glue", "godot_core::meta::param_tuple::impls::varcall_arg::<bool>"),
}
CONTROLS = (0x420f10, 0x443de0, 0x444760, 0x4451c0)

# Linux vtable start, method index and RIP-relative vtable references in .text FDEs.
VT = {
    0x447580: (0x957510, 0, [0x461470]),
    0x4475d0: (0x957148, 1, [0x4500c0]),
    0x4476e0: (0x957148, 0, [0x4500c0]),
    0x447750: (0x955ca8, 0, [0x447580]),
    0x447780: (0x957430, 0, [0x44e8f0, 0x4572c0, 0x457480, 0x457600]),
}
DIRECT = {
    0x442e10: [0x449fa0, 0x44a2d0, 0x44a600, 0x44a930],
    0x442f90: [0x3cb080],
    0x446e30: [0x4455f0, 0x446130],
    0x44c830: [0x4287f0],
    0x420f10: [0x4361a0], 0x443de0: [0x4d3180], 0x444760: [0x4d3180], 0x4451c0: [0x457790],
}


def projection():
    with M6.open(encoding="utf-8", newline="") as f:
        sample = [r for r in csv.DictReader(f, delimiter="\t")
                  if r["audit_set"] == "C" and r["triage_sub"] == "region:gdext"]
    screened = [int(r["addr"], 16) for r in sample if r["audit_depth"] == "automated-screening"]
    positives = [int(r["addr"], 16) for r in sample if r["audit_verdict"] == "confirmed-game-covered"]
    check(len(sample) == 337 and len(screened) == 276 and sorted(positives) == list(CONTROLS), "M6 domain")
    check(sorted(a for a in screened if a >> 16 == 0x44) == sorted(TARGETS), "screened subset")
    return {int(r["addr"], 16): (int(r["fde_start"], 16), int(r["fde_end"], 16)) for r in sample}


def check_linux(e):
    bounds = projection()
    watched = set(TARGETS).union(CONTROLS)
    for a in watched:
        check(e.fdes[a] == bounds[a] and bounds[a][0] == a, f"FDE {a:#x}")
        ops = e.disasm_at(a)
        check(ops[-1].address + ops[-1].size == bounds[a][1], f"decode {a:#x}")
    e.scan_refs(watched | {0x3c2530}, {t[0] for t in VT.values()})
    check(e.reloc(0x9bac98) == 0x3c2530 and e.callers_of(0x3c2530), "positive GOT control")
    for a in watched:
        check(e.callers_of(a) == DIRECT.get(a, []), f"callers {a:#x}")
    for a, (base, index, users) in VT.items():
        slot = base + 24 + index * 8
        check(e.is_rust_vtable_header(base) and e.reloc(slot) == a, f"vtable {a:#x}")
        check(e.slot_users_of(base) == users, f"vtable references {base:#x}")
    for a in DIRECT[0x442e10]:
        check("godot-core/src/obj/raw_gd.rs:60:" in e.fn_locs(a), "ClassId owner")
    for a in DIRECT[0x446e30]:
        check("tiny_http-0.12.0/src/response.rs:368:" in e.fn_locs(a), "HTTP owner")
    check("godot-core/src/builtin/variant/mod.rs:654:" in e.fn_locs(0x3edb00), "Variant conversion")
    check(e.fn_features(0x446e30)["iface_offs"] == [72, 56, 72, 56, 72, 72], "HTTP Writer calls")
    expected = {
        0x442e10: [0x47ede0, 0x48d030],
        0x442f90: [0x47dec0, 0x48e920, 0x528070, 0x94b340],
        0x446e30: [0x6db8d0], 0x447580: [0x923570], 0x4475d0: [0x461100],
        0x4476e0: [0x461100], 0x447750: [0x92eb80, 0x92da50, 0x92de90], 0x447780: [0x923430],
        0x44c830: [0x3edb00, 0x8d63f0, 0x91ded0, 0x44d670, 0x528070, 0x528070, 0x45fc40, 0x94b340, 0x9254ab],
        0x443de0: [0x47dec0, 0x3c2120], 0x444760: [0x47dec0, 0x3c2120],
        0x4451c0: [0x8f3a10, 0x90cdd0, 0x528070],
    }
    for a, calls in expected.items():
        check(e.fn_features(a)["callees"] == calls, f"resolved outgoing calls {a:#x}")
    check(e.fn_features(0x4476e0)["plt_calls"] == ["memcpy"], "string copy")
    check(e.fn_features(0x3cb080)["callees"][1:4] == [0x4ea690, 0x4eb450, 0x442f90], "effect predicate")
    check(e.fn_features(0x420f10)["callees"].count(0x3b5290) == 2, "help path")
    for a, pc, signature in ((0x443de0, 0x443f9c, "test al, 1"), (0x444760, 0x44491c, "test al, al"),
                             (0x4451c0, 0x44528c, "cmp rax, 0xa")):
        ins = next(i for i in e.disasm_at(a) if i.address == pc)
        check(f"{ins.mnemonic} {ins.op_str}" == signature, f"predicate {a:#x}")


def check_mac(e):
    path = REF_DIR / "macos/libgraphwarrust-x86_64.dylib"
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == MAC_SHA, "macOS image")
    syms = CrossPlatformSymbols._macho_syms(path)
    names = {}
    for a, (m, _, token) in TARGETS.items():
        matches = [s for s, sites in syms.items() if m in sites and token in s]
        check(len(matches) == 1, f"macOS counterpart {a:#x}")
        names[a] = matches[0]
    # In this pinned Mach-O the __TEXT segment has vmaddr=fileoff=0.
    for pc, target, token in (
        (0x10b8ae, 0x137010, "hash_one::<&godot_core::meta::class_id::ClassId>"),
        (0x10b9d9, 0x58ae10, "ClassId, ())>>::reserve_rehash"),
        (0x10c758, 0x137410, "hash_one::<&u32>"),
        (0x10c98d, 0x58cb00, "EffectData)>>::reserve_rehash"),
        (0xde452, 0x10c730, "EffectData, std::hash::random::RandomState>>::insert"),
        (0xee0e3, 0x344830, "StatusCode>::default_reason_phrase"),
        (0x1052a4, 0x59ac0, "CallError>::failed_param_conversion::<bool>"),
        (0x59aed, 0x52e720, "godot_ffi::toolbox::strip_module_paths"),
        (0xef0c4, 0x120f10, "GraphwarRootNode>::print_help_and_exit_if_requested"),
        (0x106967, 0x383c0, "GraphwarTeamManager>::get_team"),
        (0x106ba7, 0x383c0, "GraphwarTeamManager>::get_team"),
        (0x1064d3, 0x548bf0, "Instant>::now"),
    ):
        op = next(e.cs.disasm(data[pc:pc + 5], pc, 1))
        check(op.mnemonic == "call" and op.operands[0].type == X86_OP_IMM and op.operands[0].imm == target,
              f"macOS call {pc:#x}")
        check(any(target in sites and token in name for name, sites in syms.items()), f"macOS callee {target:#x}")
    return names


class Probe(LinuxOracle):
    """Exercise the nine FDEs with synthetic objects. No sockets, files or engine."""

    def block(self, b):
        p = self.alloc(len(b))
        self.wr(p, b)
        return p

    def words(self, *xs):
        return self.block(struct.pack("<" + "Q" * len(xs), *xs))

    def string(self, p):
        return self.rd(self.rq(p + 8), self.rq(p + 16))

    def hash_tables(self):
        def table(width):
            ctrl = self.block(bytes(16 * width) + b"\xff" * 32) + 16 * width
            return self.words(ctrl, 15, 14, 0, 0x321, 0x654)

        t = table(2)
        flags = [self.invoke(0x442e10, t, k) & 255 for k in (1, 1, 65, 1)]
        check(flags == [0, 1, 0, 1] and self.rq(t + 24) == 2, "ClassId duplicates")
        t, out = table(64), self.alloc(56)
        a, b = self.words(*range(1, 8)), self.words(*range(4, 11))
        for val, old in ((a, None), (b, a), (a, b)):
            self.invoke(0x442f90, out, t, 77, val)
            check(self.rq(t + 24) == 1, "EffectData count")
            if old is None:
                check(self.rq(out) == 1 << 63, "empty Option")
            else:
                check(self.rd(out, 56) == self.rd(old, 56), "EffectData old value")

    def formatters(self):
        s = self.words(512, self.alloc(512), 0)
        for ch in "Aπ語💡":
            check(self.invoke(0x4475d0, s, ord(ch)) & 255 == 0, "write_char")
        check(self.string(s) == "Aπ語💡".encode(), "1/2/3/4-byte UTF-8")
        suffix = " zΩ".encode()
        check(self.invoke(0x4476e0, s, self.block(suffix), len(suffix)) & 255 == 0, "write_str")
        check(self.string(s) == "Aπ語💡 zΩ".encode(), "appended text")
        fmt = self.words(s, 0x957148, 32, 0)

        def debug(a, obj, expected, flag=0):
            self.wq(s + 16, 0)
            self.wq(fmt + 16, flag | 32)
            check(self.invoke(a, obj, fmt) & 255 == 0 and self.string(s) == expected, f"Debug {a:#x}")

        for flag, text in ((0, b"255"), (1 << 25, b"ff"), (1 << 26, b"FF")):
            debug(0x447750, self.words(255), text, flag)
        debug(0x447580, self.words(3, self.block(b"A\0B"), 3, 1), b"NulError(1, [65, 0, 66])")
        for i, kind in enumerate(("Ip", "Ipv4", "Ipv6", "Socket", "SocketV4", "SocketV6")):
            debug(0x447780, self.words(i), f"AddrParseError({kind})".encode())

    def headers(self):
        # Intercept just Write::write_all and Write::write_fmt at synthetic vtable targets.
        calls = []
        code_all, code_fmt = self.alloc(16), self.alloc(16)
        writer = self.words(self.alloc(16), self.words(0, 0, 0, 0, 0, 0, 0, code_all, 0, code_fmt))
        header = self.words(3, self.block(b"Foo"), 3, 3, self.block(b"Bar"), 3)
        version, status = self.words(257), self.words(451)

        def capture(u, is_fmt):
            p, n = u.reg_read(UC_X86_REG_RSI), u.reg_read(UC_X86_REG_RDX)
            check(is_fmt == (n != 3), "Write method")
            if n == 5:  # encoded length of a two-byte literal
                calls.append(self.rd(p, 2))
            elif n == 3:
                calls.append(self.rd(p, n))
            else:
                check(self.rd(p, 20) == b"\x05HTTP/\xc0\x01.\xc0\x01 \xc0\x01 \xc0\x02\r\n\x00", "status format")
                check([self.rq(n + off) for off in (0, 16, 32)] == [version, version + 1, status], "args")
                phrase = self.rq(n + 48)
                calls.append(self.rd(self.rq(phrase), self.rq(phrase + 8)))
            return 0x55 if len(calls) == fail_at else 0

        self.hook(code_all, lambda u: capture(u, False))
        self.hook(code_fmt, lambda u: capture(u, True))
        expected = [b"Unavailable For Legal Reasons", b"Foo", b": ", b"Bar", b"\r\n", b"\r\n"]
        for fail_at in range(7):
            calls.clear()
            ret = self.invoke(0x446e30, writer, version, status, header, 1)
            check(calls == expected[:fail_at or 6] and ret == (0x55 if fail_at else 0), "HTTP early return")

    def variant(self):
        # Exercise the real type-name helper. Its adjacent diagnostic string is not an input.
        name, short = b"alloc::vec::Vec<foo::Bar>", self.alloc(24)
        self.invoke(0x8d63f0, short, self.block(name), len(name))
        check(self.string(short) == b"Vec<Bar>", "type name")
        messages = []

        def convert(u):
            out, value = u.reg_read(UC_X86_REG_RDI), u.reg_read(UC_X86_REG_RSI)
            self.wr(out, bytes(96))
            self.wq(out, 2 if value != 2 else 0)
            self.wq(out + 8, value)
            return out

        def error(u):
            messages.append((u.reg_read(UC_X86_REG_RDI), self.string(u.reg_read(UC_X86_REG_RSI))))
            return 0x1234

        self.hook(0x3edb00, convert)
        self.hook(0x44d670, error)
        for value in (0, 1, 2):
            out = self.words(0, 0)
            self.invoke(0x44c830, out, value, 0x4567, 3)
            if value < 2:
                check(self.rd(out, 2) == bytes([0, value]) and not messages, "successful bool")
            else:
                check(self.rd(out, 1) == b"\x01" and self.rq(out + 8) == 0x1234, "error return")
        check(messages == [(0x4567, b"parameter #3 (bool) conversion")], "conversion message")


    def neighbors(self):
        for code, text in ((99, b"Unknown"), (100, b"Continue"), (200, b"OK"), (404, b"Not Found"),
                           (418, b"Unknown"), (451, b"Unavailable For Legal Reasons"),
                           (511, b"Network Authentication Required"), (599, b"Unknown")):
            p = self.invoke(0x6db8d0, self.words(code))
            check(self.rd(p, self.uc.reg_read(UC_X86_REG_RDX)) == text, f"HTTP reason {code}")
        for src, want in (("plain", "plain"), ("alloc::vec::Vec<foo::Bar>", "Vec<Bar>"),
                          ("alpha::Map<beta::Key, gamma::Value>", "Map<Key, Value>"),
                          ("core::option::Option<&mut a::B>", "Option<&mut B>"), ("a::b::ω", "ω")):
            b = src.encode()
            out = self.words(0, 0, 0)
            self.invoke(0x8d63f0, out, self.block(b), len(b))
            check(self.string(out) == want.encode(), f"module stripping {src}")


def records(names):
    observations = {
        0x442e10: "u16 keys 1/1/65/1 => occupied 0/1/0/1; len=2; raw_gd.rs:60",
        0x442f90: "0x3cb184 new; 0x3cb19d step; 0x3cb1dd insert; key=77 old None/A/B (56 B)",
        0x446e30: "tiny_http-0.12.0 response.rs:368; status 451 via 0x6db8d0; six writes + six error exits",
        0x447580: "NulError(1, [65, 0, 66])",
        0x4475d0: "1+2+3+4 UTF-8 bytes",
        0x4476e0: "append 4 UTF-8 bytes to 10",
        0x447750: "255/ff/FF via NulError field 0",
        0x447780: "AddrParseError(Ip/Ipv4/Ipv6/Socket/SocketV4/SocketV6)",
        0x44c830: "0x428a01+0x428ab5; false/true/error; parameter #3 (bool) conversion via 0x8d63f0",
    }
    rows = {}
    for a, (m, cls, _) in TARGETS.items():
        users = DIRECT.get(a)
        via = "direct"
        if a in VT:
            base, idx, users = VT[a]
            via = f"vtable@{base:#x}+{24 + 8 * idx:#x}"
        sub = {0x442e10: "spec-hash", 0x442f90: "spec-hash", 0x446e30: "third-party",
               0x44c830: "godot-core"}.get(a, "spec-fmt")
        details = f"{observations[a]}; {via} from {','.join(map(hex, users))}"
        rows[a] = (cls, sub, names[a], m, details)
    rows[0x6db8d0] = ("na:other", "third-party", "tiny_http::common::StatusCode::default_reason_phrase",
                      0x344830, "0x446e4f via 0x9bbbf8; 8 codes; 418 Unknown; 451 Unavailable For Legal Reasons")
    return rows


def negative_execution():
    # Replace individual helper calls with a no-op in isolated emulators.
    cases = ((0x447750, Probe.formatters, "Debug 0x447750"),
             (0x442f90, Probe.hash_tables, "EffectData count"),
             (0x44c830, Probe.variant, "successful bool"),
             (0x446e30, Probe.headers, "HTTP early return"))
    for pc, method, expected in cases:
        probe = Probe()
        probe.hook(pc, lambda _: 0)
        try:
            method(probe)
        except VerificationError as err:
            check(str(err) == expected, f"unexpected failure {pc:#x}: {err}")
            continue
        raise VerificationError(f"missing effect at {pc:#x} went unnoticed")


def verify():
    e = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    check_linux(e)
    names = check_mac(e)
    p = Probe()
    p.hash_tables()
    p.formatters()
    p.headers()
    p.variant()
    check(e.reloc(0x9bbbf8) == 0x6db8d0 and e.reloc(0x9bbc90) == 0x8d63f0, "neighbor slots")
    p.neighbors()
    negative_execution()
    return records(names)
