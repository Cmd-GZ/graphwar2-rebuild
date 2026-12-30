#!/usr/bin/env python3
"""Read four Linux FDEs previously used as stubs. No game code runs here."""

import argparse
from hashlib import sha256

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs

from macos_symbols import Mach, require, slices
from v3_gap_b6_backend_drop import parse_elf_eh_frame, parse_lsda
from low_fde_groups import verify_subjects
from v3_task_f1_hrest_2hop import LinuxBinary, ROOT

TASK, PACKET, BODY = 0x564860, 0x57DD40, 0x581B40
PROXIES, POLICY, CERTS, ERROR = 0x566C20, 0x565E90, 0x566E70, 0x57C3F0
# End, instruction count, observed call sites.
SUBJECTS = {
    PROXIES: (0x566CE9, 65, {TASK: [0x564DC0]}),
    POLICY: (0x565EF2, 34, {TASK: [0x564DC9]}),
    CERTS: (0x566EEE, 42, {TASK: [0x564DD5]}),
    ERROR: (0x57C49C, 54, {PACKET: [0x57DEA4], BODY: [0x582B20]}),
}
# By-value controls used by teamwork_std_oracle.py. The by-reference
# drop at 0x43c3c0 instead reads the tagged word through its argument.
VALUE = (0x538D30, 0x53B540, 0x59C010, 0x670FF0, 0x6D18B0, 0x6D7310, 0x81BD20)
FREE = 0x9BA5A0
TYPES = (
    "alloc::vec::Vec<reqwest::proxy::Proxy>",
    "reqwest::redirect::Policy",
    "alloc::vec::Vec<reqwest::tls::Certificate>",
)


def normalized(code, expected):
    """Mask only the checked RIP displacements and external calls."""
    chunks, refs = [], []
    for i in code:
        raw = bytearray(i.bytes)
        if "rip" in i.op_str:
            refs.append(i.address + i.size + i.disp)
            require(i.disp_size == 4, "RIP width")
            raw[i.disp_offset : i.disp_offset + 4] = bytes(4)
        if i.mnemonic == "call" and i.op_str.startswith("0x"):
            refs.append(int(i.op_str, 0))
            require(i.imm_size == 4, "call width")
            raw[i.imm_offset : i.imm_offset + 4] = bytes(4)
        chunks.append(raw)
    require(refs == expected, "drop targets")
    return b"".join(chunks)


def evidence(ops, pads):
    # Compare ordinary inlined paths with the calls from exception cleanups.
    anchors = {
        0x57A346: "call 0x564860",
        0x57A708: "call 0x564860",
        0x57AC5C: "call 0x57dd40",
        0x56486E: "movzx eax, byte ptr [rdi + 0x350]",
        0x564875: "test eax, eax",
        0x564D6D: "mov r14, rax",
        0x564D73: "je 0x564d90",
        0x564D90: "mov rax, qword ptr [rbx + 0x30]",
        0x564DB4: "call 0x566f50",
        0x564D32: "call 0x531410",
        0x564D46: "je 0x564dc5",
        0x564C1C: "je 0x564dce",
        0x56486B: "mov rbx, rdi",
        0x564877: "je 0x5648d2",
        0x564949: "call qword ptr [rax + 0x18]",
        0x564D97: "je 0x564db0",
        0x564DB9: "lea rdi, [rbx + 0x208]",
        0x564DC0: "call 0x566c20",
        0x564DC5: "lea rdi, [rbx + 0x60]",
        0x564DC9: "call 0x565e90",
        0x564DCE: "lea rdi, [rbx + 0x220]",
        0x564DD5: "call 0x566e70",
        0x564A16: "mov rdi, qword ptr [rbx + 0x210]",
        0x564A1D: "mov r13, qword ptr [rbx + 0x218]",
        0x564A36: "lea r15, [rdi + 0x88]",
        0x564A40: "call 0x531410",
        0x564A4A: "mov rax, qword ptr [rbx + 0x208]",
        0x566C46: "lea r12, [rdi + 0x88]",
        0x566C50: "call 0x531410",
        0x566C55: "mov rdi, r12",
        0x566CB0: "call 0x531410",
        0x566C65: "shl rcx, 7",
        0x566C69: "lea rsi, [rcx + rax*8]",
        0x564A73: "cmp qword ptr [rbx + 0x60], 0",
        0x564A8E: "call rax",
        0x565E95: "cmp qword ptr [rdi], 0",
        0x565E99: "je 0x565ea1",
        0x565EA9: "mov rax, qword ptr [r15]",
        0x565EB4: "call rax",
        0x564AA6: "mov r14, qword ptr [rbx + 0x230]",
        0x564AD0: "add r15, 0x20",
        0x564AEA: "call r13",
        0x564AEF: "mov rsi, qword ptr [rbx + 0x220]",
        0x566E89: "lea r12, [rbx + 0x10]",
        0x566EA0: "add r12, 0x20",
        0x566EB7: "mov edx, 1",
        0x566EBC: "call r13",
        0x566EC9: "shl rsi, 5",
        0x566ECD: "mov edx, 8",
        0x57DE92: "mov edx, 0x7d",
        0x57DE97: "call 0x537aa0",
        0x57DE9C: "test rax, rax",
        0x57DE9F: "je 0x57dea9",
        0x57DEA1: "mov rdi, rax",
        0x57DEA4: "call 0x57c3f0",
        0x58234A: "call qword ptr [rax + 0x18]",
        0x58234D: "mov rbx, rdx",
        0x582350: "test al, 1",
        0x582352: "je 0x582495",
        0x582368: "cmp al, 3",
        0x58236A: "je 0x5828eb",
        0x582B1D: "mov rdi, rbx",
        0x582B20: "call 0x57c3f0",
        0x57C3F8: "mov eax, edi",
        0x57C3FA: "and eax, 3",
        0x57C42E: "call rax",
        0x57C448: "mov esi, 0x18",
        0x87C42B: "call 0x87d020",
        0x43C3C8: "mov rax, qword ptr [rdi]",
    }
    for p, s in anchors.items():
        require(ops.get(p) == s, (hex(p), s, ops.get(p)))
    require(0x566C52 not in ops, "Ghidra split inside call")
    for start, expected in (
        (TASK, (0x564949, 0x56494C, 0x564D6D, 0)),
        (TASK, (0x564A40, 0x564A45, 0x564D20, 0)),
        (TASK, (0x564A8B, 0x564A90, 0x564C12, 0)),
        (PROXIES, (0x566C50, 0x566C55, 0x566C98, 0)),
        (POLICY, (0x565EB1, 0x565EB6, 0x565ED1, 0)),
        (0x57A7B0, (0x57AB87, 0x57AB97, 0x57AC54, 0)),
        (PACKET, (0x57DD83, 0x57DD88, 0x57DE4A, 5)),
        (BODY, (0x5828EB, 0x582904, 0x582B1A, 0)),
        (ERROR, (0x57C42B, 0x57C430, 0x57C466, 0)),
    ):
        require(expected in pads[start], ("landing", hex(start)))
    require(not pads[CERTS], "unexpected LSDA")


def linux(negative):
    b = LinuxBinary(ROOT / ".reference/game/libgraphwarrust.so")
    calls, refs = b.scan_incoming({*SUBJECTS, TASK, PACKET, 0x3C2530})
    require(calls[0x3C2530] == {0x3C2BC0, 0x3E2830}, "GOT positive")
    require(calls[TASK] == {0x57A150} and calls[PACKET] == {0x57A7B0}, "parents")
    eh = b.elf.sec(".eh_frame")
    ranges = parse_elf_eh_frame(b.elf.data, eh["offset"], eh["size"], eh["addr"])
    code, pads, ins = {}, {}, {}
    for p in (
        *SUBJECTS,
        *VALUE,
        0x43C3C0,
        0x87C370,
        0x87D020,
        TASK,
        PACKET,
        BODY,
        0x57A150,
        0x57A7B0,
    ):
        _, end, lsda = ranges[p]
        code[p] = list(b.md.disasm(b.elf.read(p, end - p), p))
        require(end == b.fde_by_start[p][0] == p + sum(i.size for i in code[p]), hex(p))
        ins.update((i.address, i) for i in code[p])
        pads[p] = parse_lsda(b.elf.read(lsda, 1024), p, lsda) if lsda else []
    for p, (end, count, owners) in SUBJECTS.items():
        require(ranges[p][1] == end and len(code[p]) == count, hex(p))
        require(not refs[p] and not b.target_to_relocs[p], "unexpected reference")
        require(calls[p] == set(owners), "parent")
        for owner, sites in owners.items():
            require(
                [
                    i.address
                    for i in code[owner]
                    if i.mnemonic == "call" and i.op_str == hex(p)
                ]
                == sites,
                "call sites",
            )

    def rip(pc):
        i = ins[pc]
        require("rip" in i.op_str, hex(pc))
        return i.address + i.size + i.disp

    require(
        b.relocs[FREE] == 0x528070
        and all(
            rip(x) == FREE
            for x in (
                0x564ABD,
                0x566E8D,
                0x566EDE,
                0x566C83,
                0x566CD5,
                0x565ECB,
                0x565EE4,
            )
        ),
        "frees",
    )
    for site, path, position in (
        (0x57A32B, "client", (1163, 20)),
        (0x5828F2, "body", (330, 26)),
    ):
        loc = b.read_loc(rip(site))
        require(
            loc
            and loc[0].endswith(f"/reqwest-0.12.5/src/blocking/{path}.rs")
            and loc[1:] == position,
            "reqwest location",
        )
    require(
        b.relocs[rip(0x5828FE)] == 0x9253D0 and b.relocs[rip(0x57DEA9)] == 0x905C80,
        "panic paths",
    )
    require(b.elf.read(rip(0x5828EB), 22) == b"tx only taken on error", "body message")
    fatal = b"fatal runtime error: thread result panicked on drop, aborting\n"
    require(b.elf.read(rip(0x57DE86), len(fatal)) == fatal, "thread message")
    ops = {p: f"{i.mnemonic} {i.op_str}" for p, i in ins.items()}
    evidence(ops, pads)
    require(
        normalized(code[CERTS], [FREE] * 2) == normalized(code[0x87D020], [FREE] * 2),
        "same vector cleanup, different callers",
    )
    targets = [FREE] * 4 + [0x94B340]
    raw = normalized(code[ERROR], targets)
    require(all(normalized(code[p], targets) == raw for p in VALUE), "value controls")
    require(normalized(code[0x43C3C0], targets) != raw, "reference control")
    print(
        "Linux: four FDEs, five direct calls, three callers; by-value Error",
        len(raw),
        "normalized bytes x7",
        sha256(raw).hexdigest(),
    )
    if negative:
        for edits, missing in [
            ({0x564DC5: ops[0x564DCE]}, None),
            ({0x564A40: "call 0x531560"}, None),
            ({0x566C52: "nop"}, None),
            ({0x566EA0: "add r12, 0x18"}, None),
            ({0x57DEA1: "mov rdi, rdx"}, None),
            ({0x582B1D: "mov rdi, rax"}, None),
            ({0x57C3F8: ops[0x43C3C8]}, None),
            ({}, BODY),
            ({}, TASK),
        ]:
            try:
                evidence(ops | edits, pads | ({missing: []} if missing else {}))
            except ValueError:
                continue
            raise AssertionError((edits, missing))
        print("9 rejected instruction, boundary and LSDA controls")


def mac(negative):
    def drop(t):
        return f"core::ptr::drop_glue::<{t}>"

    def compare(rows, arm):
        attrs = [
            (f"add x0, x19, #{x:#x}" if arm else f"lea rdi, [rbx + {x:#x}]")
            for x in (0x208, 0x60, 0x220)
        ]
        require([(s, k) for s, k, _ in rows] == list(zip(attrs, TYPES)), "field roles")

    for arch, buf in slices().items():
        arm = arch == "arm64"
        img = Mach(
            arch,
            buf,
            extra_crates=(
                b"reqwest",
                b"Packet",
                b"Error",
                b"Stderr",
                b"alloc",
                b"__rust_dealloc",
            ),
        )
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        op = "bl" if arm else "call"

        def named(p, names):
            prev = None
            for i in md.disasm(img.span(p), p):
                if i.mnemonic == op and i.op_str.startswith(("#0x", "0x")):
                    target = int(i.op_str.lstrip("#"), 0)
                    for k, label in names.items():
                        if target in img.names.get(label, ()):
                            yield prev, k, target
                prev = f"{i.mnemonic} {i.op_str}"

        closure = img.one(
            drop(
                "<reqwest::blocking::client::ClientHandle>::new::{closure#0}::{closure#0}"
            )
        )
        [(arg, _, builder)] = named(
            closure, {"builder": drop("reqwest::async_impl::client::ClientBuilder")}
        )
        require(arg == ("mov x0, x19" if arm else "mov rdi, rbx"), "builder argument")
        rows = list(named(builder, {k: drop(k) for k in TYPES}))
        compare(rows, arm)
        inner = {"proxy": drop("reqwest::proxy::Proxy")}
        via_vec = [q for _, _, q in named(rows[0][2], inner)]
        inline = [q for _, _, q in named(builder, inner)]
        require(
            len(inline) == 2 and via_vec == inline and len(set(inline)) == 1,
            "proxy calls",
        )

        # Counterexample: two genuinely different names can have identical code.
        def vec_image(p):
            data = bytearray(img.span(p))
            for off, mnemonic in (
                ((0x40, "bl"), (0x68, "b")) if arm else ((0x4C, "call"), (0x6F, "jmp"))
            ):
                i = next(md.disasm(bytes(data[off:]), p + off))
                require(
                    i.mnemonic == mnemonic
                    and int(i.op_str.lstrip("#"), 0)
                    == img.one("__rustc::__rust_dealloc"),
                    "vector free",
                )
                if arm:
                    data[off : off + 4] = (
                        int.from_bytes(i.bytes, "little") & 0xFC000000
                    ).to_bytes(4, "little")
                else:
                    data[off + 1 : off + 5] = bytes(4)
            return data

        other = 0x3EE280 if arm else 0x492C00
        require(
            other in img.names[drop("alloc::vec::Vec<(f64, alloc::string::String)>")]
            and other != rows[2][2]
            and vec_image(other) == vec_image(rows[2][2]),
            "name collision",
        )
        print(
            arch,
            "distinct vector types, same normalized span:",
            hex(rows[2][2]),
            hex(other),
            len(img.span(other)),
        )
        packet = 0x19EA10 if arm else 0x1FFDA0
        require(
            packet
            in img.names[
                drop("alloc::sync::ArcInner<std::thread::lifecycle::Packet<()>>")
            ],
            "packet",
        )
        labels = {
            "write": "<std::sys::stdio::unix::Stderr as std::io::Write>::write_all",
            "result": drop("core::result::Result<(), core::io::error::Error>"),
        }
        [(arg1, k1, writer), (arg2, k2, result)] = named(packet, labels)
        require(
            (k1, k2) == ("write", "result")
            and arg1 == ("mov w2, #0x3e" if arm else "mov edx, 0x3e")
            and arg2 == (f"bl #{writer:#x}" if arm else "mov rdi, rax"),
            "write result",
        )
        print(
            arch,
            "named closure, builder, vectors/policy, element, packet, write, result:",
            *(
                hex(p)
                for p in [
                    closure,
                    builder,
                    *[q for _, _, q in rows],
                    inline[0],
                    packet,
                    writer,
                    result,
                ]
            ),
        )
        if negative:
            swapped = [(s, k, q) for (s, _, q), k in zip(rows, reversed(TYPES))]
            try:
                compare(swapped, arm)
            except ValueError:
                continue
            raise AssertionError("reversed vector names")
    if negative:
        print("2 reversed vector labels rejected")


def main():
    verify_subjects(__file__, SUBJECTS)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument(
        "--mac", action="store_true", help="Also require both original Mach-O slices"
    )
    args = parser.parse_args()
    linux(args.negative)
    if args.mac:
        mac(args.negative)


if __name__ == "__main__":
    main()
