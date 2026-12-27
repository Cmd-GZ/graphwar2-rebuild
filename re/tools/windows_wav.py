"""Read-only Windows 2.0.60 COFF and call-dataflow check. No image is loaded as code."""

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_REG_RIP

import win_names
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE, load_dll


def require(ok, what):
    if not ok:
        raise ValueError(what)


def decode():
    pe = load_dll(DEFAULT_DLL)
    coff = win_names.PE(DEFAULT_DLL)
    require(
        pe.image_base == IMAGE_BASE and coff.data == pe.data and coff.machine == 0x8664,
        "DLL",
    )
    section = coff.sec(".text")
    funcs = {}
    for symbol, offset, index, *_ in coff.symbols():
        if index == section["idx"]:
            funcs.setdefault(section["vaddr"] + offset, set()).add(symbol)
    ctor = "graphwar_audio_control20GraphwarAudioControl3new17h"
    require(
        [p for p, ss in funcs.items() if any(ctor in s for s in ss)] == [0xCEEC0],
        "owner",
    )
    start, end = next((a, b) for a, b in coff.pdata_funcs() if a == 0xCEEC0)
    require(end == 0xCF7C3, ".pdata")
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    code = {
        i.address - IMAGE_BASE: i
        for i in cs.disasm(pe.read(start, end - start), IMAGE_BASE + start)
    }
    require(sum(i.size for i in code.values()) == end - start, "decode")
    # The literal is in .rdata. Never open the resource.
    s = code[0xCEFDE]
    operand = s.operands[1].mem
    require(
        s.mnemonic == "lea"
        and s.reg_name(s.operands[0].reg) == "rdx"
        and operand.base == X86_REG_RIP
        and not operand.index
        and pe.read(0xCEFDE + s.size + operand.disp, 21) == b"res://sounds/humm.wav",
        "filename",
    )
    t = code[0xCF603].operands[0].imm - IMAGE_BASE
    jmp = next(cs.disasm(pe.read(t, 6), t + IMAGE_BASE))
    mem = jmp.operands[0].mem
    slot = t + jmp.size + mem.disp
    require(
        jmp.mnemonic == "jmp"
        and mem.base == X86_REG_RIP
        and not mem.index
        and ("msvcrt.dll", "memcpy", slot) in pe.imports(),
        "import",
    )
    print(f"{pe.sha256} .pdata=[{start:#x},{end:#x}) memcpy via {slot:#x}")

    # Normalize only named calls and direct branches. Keep operands for dataflow checks.
    labels = {
        "get": ("FileAccess", "get_file_as_bytes"),
        "empty": ("u8$u20$as", "PackedElement", "op_is_empty"),
        "index": ("u8$u20$as", "PackedElement", "ffi_index_const"),
        "size": ("u8$u20$as", "PackedElement", "op_size"),
        "destroy": ("u8$u20$as", "PackedElement", "ffi_destroy"),
        "reader": ("hound4read", "WavReader", "3new17h"),
        "signed": ("godot_core", "builtin", "to_i64"),
        "unsigned": ("godot_core", "builtin", "to_usize"),
        "oob": ("PackedArray", "panic_out_of_bounds"),
        "error": ("raw_vec", "handle_error"),
        "shim": ("___rust_no_alloc_shim",),
        "alloc": ("___rust_alloc",),
        "memcpy": ("memcpy",),
        "free": ("___rust_dealloc",),
        "collect": ("SpecFromIterNested", "from_iter"),
        "cyclic": ("Rc$LT$", "new_cyclic_in"),
        "subscribe": ("GraphwarBackend", "subscribe_to_event"),
        "unwrap": ("result13unwrap_failed",),
    }
    ops = {}
    for addr, i in code.items():
        if i.mnemonic == "call":
            names = funcs.get(i.operands[0].imm - IMAGE_BASE, set())
            hits = [
                name
                for name, tokens in labels.items()
                if any(all(k in s for k in tokens) for s in names)
            ]
            require(len(hits) <= 1, (addr, hits))
            ops[addr] = "@" + (hits[0] if hits else "?")
        elif i.mnemonic.startswith("j"):
            ops[addr] = f"{i.mnemonic} {i.operands[0].imm - IMAGE_BASE:x}"
        else:
            ops[addr] = (i.mnemonic + " " + i.op_str).strip()
    return code, ops


def check(code, ops):
    def block(a, end, expected):
        actual = [x for p, x in ops.items() if a <= p < end]
        require(
            a in ops and end in ops and actual == expected.split(";"), (hex(a), actual)
        )

    slot = "lea rcx, [rsp + 0x90]"
    length = "qword ptr [rsp + 0x30]"
    block(
        0xCEFE5,
        0xCF01B,
        f"{slot};mov r8d, 0x15;@get;{slot};@empty;mov ebp, 1;test al, al;je cf1a6;mov {length}, 0",
    )
    block(
        0xCF1A6,
        0xCF1EC,
        f"xor ecx, ecx;@signed;{slot};mov rdx, rax;@index;mov r13, rax;test rax, rax;je cf5c0;"
        f"{slot};@size;mov rcx, rax;@unsigned;mov {length}, rax;test rax, rax;jns cf5d1",
    )
    block(0xCF1EC, 0xCF1FD, f"xor ecx, ecx;mov rdx, {length};@error;jmp cf5cf")
    block(0xCF5C0, 0xCF5D1, f"{slot};xor edx, edx;@oob;ud2")
    block(
        0xCF5D1,
        0xCF60D,
        f"je cf60d;@shim;mov edx, 1;mov rcx, {length};@alloc;mov ecx, 1;test rax, rax;je cf1ee;"
        f"mov rbp, rax;mov rcx, rax;mov rdx, r13;mov r8, {length};@memcpy;jmp cf01b",
    )
    block(0xCF60D, 0xCF620, f"mov {length}, 0;mov ebp, 1;jmp cf01b")
    block(
        0xCF01B,
        0xCF03D,
        f"{slot};@destroy;lea r13, [rsp + 0x68];mov rcx, r13;mov rdx, rbp;mov r8, {length};@reader",
    )

    # Check pointer retention across the reader's success path (x64 nonvolatile registers).
    check_sites = {
        0xCF04D: "cmp al, 2",
        0xCF057: "jne cf1fd",
        0xCF19C: "@unwrap",
        0xCF22D: "mov rdi, rbp",
        0xCF280: "@collect",
        0xCF388: "@cyclic",
        0xCF39A: "mov rbp, rdi",
        0xCF39D: f"mov r15, {length}",
    }
    for addr, expected in check_sites.items():
        require(ops[addr] == expected, (hex(addr), ops[addr]))
    for addr, instr in code.items():
        if not (0xCF03D <= addr <= 0xCF057 or 0xCF1FD <= addr < 0xCF530):
            continue
        watched = (
            {"rbp", "ebp", "bp", "bpl"} if addr < 0xCF22D or addr > 0xCF39A else set()
        )
        if 0xCF22D < addr <= 0xCF39A:
            watched.update(["rdi", "edi", "di", "dil"])
        if addr > 0xCF39D:
            watched.update(["r15", "r15d", "r15w", "r15b"])
        if addr < 0xCF39D:
            require("[rsp + 0x30]" not in instr.op_str, "size clobber")
        writes = {instr.reg_name(r) for r in instr.regs_access()[1]}
        require(not writes.intersection(watched), (hex(addr), writes, watched))
    require(
        [a for a, name in ops.items() if name == "@subscribe"]
        == [0xCF413, 0xCF46F, 0xCF4CB, 0xCF527],
        "subscriptions",
    )
    block(
        0xCF530,
        0xCF549,
        "test r15, r15;je cf546;mov r8d, 1;mov rcx, rbp;mov rdx, r15;@free;mov rax, rsi",
    )
    require(ops[0xCF55C] == "ret", "normal return")


def main():
    code, ops = decode()
    check(code, ops)
    print(
        "nonempty: get -> index(0) -> n -> alloc(n,1) -> memcpy -> destroy -> reader(copy,n)"
    )
    print("empty or size zero: no allocation or copy -> destroy -> reader(1,0)")
    print(
        "success: collect -> Rc::new_cyclic_in -> 4 subscriptions -> if n != 0 free(copy,n,1)"
    )
    faults = {
        0xCF00C: "jne cf1a6",
        0xCF012: "mov qword ptr [rsp + 0x30], 1",
        0xCF5D1: "je cf01b",
        0xCF5D8: "mov edx, 2",
        0xCF5FB: "mov rdx, rbp",
        0xCF603: "@?",
        0xCF608: "jmp cf028",
        0xCF023: "@size",
        0xCF030: "mov rdx, r13",
        0xCF39A: "mov rbp, rax",
        0xCF541: "@?",
    }
    for pc, bad in faults.items():
        try:
            check(code, ops | {pc: bad})
        except ValueError:
            continue
        raise SystemExit(f"accepted bad control at {pc:#x}")
    print(f"{len(faults)} synthetic decoded-record controls rejected. Static only.")


if __name__ == "__main__":
    main()
