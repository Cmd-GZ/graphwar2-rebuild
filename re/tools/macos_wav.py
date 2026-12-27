"""Static Mach-O audit of the WAV buffer lifetime. No PCK or game execution."""

import argparse
import re
import struct
import subprocess
from zipfile import ZipFile

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from itch_reference import DYLIB, fingerprint, require
from macos_history import HISTORY, TARGET, tsv
from macos_symbols import Mach, fat_slices, slices

NEW = "<graphwarrust::graphwar_audio_control::GraphwarAudioControl>::new"
ELEMENT = (
    "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
)
SYMBOLS = {
    "get": "<godot_core::gen::classes::file_access::re_export::FileAccess>::get_file_as_bytes::<&str>",
    "zero": "godot_core::builtin::to_i64",
    "length": "godot_core::builtin::to_usize",
    "bounds": "<godot_core::builtin::collections::packed_array::PackedArray<u8>>::panic_out_of_bounds",
    "alloc_error": "alloc::raw_vec::handle_error",
    "shim": "__rustc::__rust_no_alloc_shim_is_unstable_v2",
    "alloc": "__rustc::__rust_alloc",
    "free": "__rustc::__rust_dealloc",
    "read": "<hound::read::WavReader<&[u8]>>::new",
    "samples": "<alloc::vec::Vec<i16> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<i16, "
    "core::iter::adapters::map::Map<hound::read::WavSamples<&[u8], i16>, "
    + NEW
    + "::{closure#0}>>>::from_iter",
    "rc": "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::graphwar_audio_control::GraphwarAudioControl>>>::new_cyclic_in::<"
    + NEW
    + "::{closure#1}>",
    "sub": "<graphwarrust::graphwar_backend::GraphwarBackend>::subscribe_to_event",
    "stderr": "std::io::stdio::_eprint",
    "panic": "core::result::unwrap_failed",
}
for key, suffix in zip(
    ("empty", "ptr", "size", "destroy"),
    ("op_is_empty", "ffi_index_const", "op_size", "ffi_destroy"),
):
    SYMBOLS[key] = ELEMENT + suffix


def libraries(history):
    yield TARGET, slices()
    if history:
        for row in tsv("macos_history.tsv"):
            with ZipFile(HISTORY / row["version"] / row["archive"]) as z:
                dylib = z.read(DYLIB)
            require(
                fingerprint(dylib) == (int(row["dylib_bytes"]), row["dylib_sha256"]),
                DYLIB,
            )
            yield row["version"], fat_slices(dylib)


def calls(m):
    stubs = subprocess.check_output(
        ["llvm-objdump", "--macho", "--indirect-symbols", "-"], input=m.data
    ).decode()
    table = stubs.split("(__TEXT,__stubs)")[1].split("Indirect symbols")[0]
    (stub,) = re.findall(r"^(0x\w+)\s+\d+\s+_memcpy$", table, re.M)
    by_address = {m.one(symbol): key for key, symbol in SYMBOLS.items()}
    by_address[int(stub, 0)] = "copy"
    require(len(by_address) == len(SYMBOLS) + 1, "ambiguous callee")
    return by_address


def follow(code, names, pc, choices):
    """Follow fixed conditional edges within new, including jumps into cold blocks."""
    sites, ops, seen, jumps = [], [], set(), []
    for _ in range(512):
        require(pc not in seen, "unexpected loop")
        seen.add(pc)
        size, op, arg = code[pc]
        dst = pc + size
        if op in ("call", "bl"):
            key = names.get(int(arg.lstrip("#"), 16))
            require(key, f"unknown call {pc:#x}")
            sites.append((key, pc))
            ops.append(key)
            if key in {"panic", "bounds", "alloc_error"}:
                break
        elif op == "ret":
            break
        elif op in ("jmp", "b"):
            dst = int(arg.lstrip("#"), 16)
        elif op.startswith(("j", "b.", "tb", "cb")):
            jumps.append(op)
            require(choices, f"extra branch {pc:#x}")
            if choices[0] == "1":
                dst = int(arg.split()[-1].lstrip("#"), 16)
            choices = choices[1:]
        else:
            require(
                op not in ("brk", "ud2", "br", "blr"),
                "unexpected trap or indirect transfer",
            )
            ops.append(op + " " + arg)
        pc = dst
    else:
        raise ValueError("walk did not terminate")
    require(not choices, choices)
    return sites, ops, jumps


def check(version, arch, data, *, negative=False):
    arm = arch == "arm64"
    early = version in ("2.0.53", "2.0.54")
    m = Mach(
        arch, data, extra_crates=(b"godot_core", b"hound", b"alloc", b"core", b"std")
    )
    names = calls(m)
    entry = m.one(NEW)
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    code = {a: (n, o, s) for a, n, o, s in cs.disasm_lite(m.span(entry), entry)}
    (start,) = [
        a
        for a, (_, o, s) in code.items()
        if o in ("bl", "call") and names.get(int(s.lstrip("#"), 16)) == "get"
    ]

    def walk(choices, expected):
        sites, ops, jumps = follow(code, names, start, choices)
        if len(choices) == 21:
            cond = ("b.ne" if early else "b.eq") if arm else ("jne" if early else "je")
            expected_jumps = (
                ["tbz", "cbz", "tbz", "cbz", "cbz", cond, "cbz", "cbnz"]
                + ["b.eq", "b.hs", "cbz"] * 4
                + ["cbz"]
                if arm
                else ["je", "je", "jns", "je", "je", cond, "je", "jne"] + ["je"] * 13
            )
            require(jumps == expected_jumps, "unexpected branch tests")
        labels = " ".join(k for k, _ in sites)
        require(labels == expected, f"{version} {arch}: {labels} != {expected}")
        return dict(sites), ops

    # Select the ordinary allocation, borrow and refcount paths. 1 = branch taken.
    # Before the read: nonempty, pointer valid, length fits, n>0, allocation valid.
    # After the read: Ok, PCM storage and Rc allocated, borrow and callbacks valid.
    base = "get empty"
    ptr = base + " zero ptr"
    size = ptr + " size length"
    alloc = size + " shim alloc"
    walk("11", ptr + " bounds")
    walk("100", size + " alloc_error")
    walk("10101", alloc + " alloc_error")
    ok = ("1" if early else "0") + "00" + "000" * 4
    bad = "00" if early else "1"
    success = " samples shim alloc rc" + " shim alloc sub" * 4
    for pre, labels, copied in [
        ("0", base, False),
        ("1011", size, False),
        ("10100", alloc + " copy", True),
    ]:
        labels += " destroy read"
        failure, _ = walk(pre + bad, labels + " stderr stderr panic")
        sites, ops = walk(
            pre + ok + ("0" if copied else "1"),
            labels + success + (" free" if copied else ""),
        )

        def ordered(*wanted):
            i = 0
            for text in wanted:
                i = ops.index(text, i) + 1

        if arm:
            ln = "x27" if early else "x23"
            read = (
                "mov x0, x24" if early else "ldr x0, [sp, #0x18]",
                "mov x1, " + ln,
                "read",
            )
            if copied:
                if early:
                    ordered(
                        "ptr",
                        "mov x23, x0",
                        "length",
                        "mov x27, x0",
                        "mov x25, x27",
                        "mov x0, x25",
                        "mov w1, #1",
                        "alloc",
                        "mov x24, x0",
                        "mov x1, x23",
                        "mov x2, x27",
                        "copy",
                        "destroy",
                        *read,
                        "str x24, [sp, #0x28]",
                        "rc",
                        "ldr x24, [sp, #0x28]",
                        "mov x0, x24",
                        "mov x1, x27",
                        "mov w2, #1",
                        "free",
                    )
                else:
                    ordered(
                        "ptr",
                        "mov x23, x0",
                        "length",
                        "mov x26, x0",
                        "mov x0, x26",
                        "mov w1, #1",
                        "alloc",
                        "str x0, [sp, #0x18]",
                        "ldr x0, [sp, #0x18]",
                        "mov x1, x23",
                        "mov x23, x26",
                        "mov x2, x26",
                        "copy",
                        "destroy",
                        *read,
                        "stp x24, x23, [sp, #8]",
                        "rc",
                        "ldr x1, [sp, #0x10]",
                        "ldr x0, [sp, #0x18]",
                        "mov w2, #1",
                        "free",
                    )
            elif pre == "0":
                ordered(
                    "mov " + ln + ", #0",
                    "mov w24, #1" if early else "mov w8, #1",
                    "destroy",
                    *read,
                )
        else:
            n = "rbx" if early else "r13"
            word = "qword ptr [rbp - 0x40]"
            read = ("mov rsi, " + word, "mov rdx, r12", "read")
            if copied:
                ordered(
                    "ptr",
                    "mov r12, rax",
                    "length",
                    "mov " + n + ", rax",
                    "mov esi, 1",
                    "mov rdi, " + n,
                    "alloc",
                    "mov " + word + ", rax",
                    "mov rdi, " + word,
                    "mov rsi, r12",
                    "mov r12, " + n,
                    "mov rdx, " + n,
                    "copy",
                    "destroy",
                    *read,
                    "mov qword ptr [rbp - 0x38], r12",
                    "rc",
                    "mov r12, qword ptr [rbp - 0x38]",
                    "mov edx, 1",
                    "mov rdi, " + word,
                    "mov rsi, r12",
                    "free",
                )
            elif pre == "0":
                ordered(
                    "mov ecx, 1",
                    "mov " + word + ", rcx",
                    "xor r12d, r12d",
                    "destroy",
                    *read,
                )
    j = list(code).index(failure["panic"])
    ins = list(code.items())
    if arm:
        (pc, (_, op, a)), (_, (_, op2, b)) = ins[j - 4 : j - 2]
        require(
            (op, op2) == ("adrp", "add")
            and a.startswith("x4, #")
            and b.startswith("x4, x4, #"),
            "location",
        )
        loc = int(a.split("#")[1], 0) + int(b.split("#")[1], 0)
    else:
        pc, (n, op, a) = ins[j - 3]
        require(op == "lea" and a.startswith("r8, [rip + "), "location")
        loc = pc + n + int(a.split(" + ")[1][:-1], 0)
    fp, size, line, col = struct.unpack_from("<QQII", data, loc)
    require(
        data[fp : fp + size] == b"src/graphwar_audio_control.rs"
        and (line, col) == (245, 41),
        "reader unwrap",
    )
    if negative:
        # Alter only decoded Python records. All three faults must break the normal path.
        for kind, replacement in (
            ("copy", "destroy"),
            ("destroy", "read"),
            ("free", "alloc"),
        ):
            pc = sites[kind]
            prior = code[pc]
            code[pc] = prior[:2] + (code[sites[replacement]][2],)
            try:
                walk(pre + ok + "0", labels + success + " free")
            except ValueError:
                pass
            else:
                raise ValueError(f"accepted {kind} changed to {replacement}")
            finally:
                code[pc] = prior
    print(
        version,
        arch,
        f"new={entry:#x}",
        " ".join(
            f"{k}={sites[k]:#x}"
            for k in "get copy destroy read samples rc sub free".split()
        ),
        f"unwrap={failure['panic']:#x}@{line}:{col}",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--negative", action="store_true")
    opts = ap.parse_args()
    for version, machs in libraries(opts.history):
        for arch, data in machs.items():
            check(version, arch, data, negative=opts.negative)
