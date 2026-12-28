"""Check four out-of-denominator formatter FDEs, three inner blocks and the Variant conversion callers.

Only the CLI compares against the two original Mac slices and Linux 1.96 builds.
Use synthetic layouts per image. A matching formatter body need not imply a
matching payload or nested formatter, notably for rustls::Error.
"""

import argparse
import hashlib
import struct
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE

from linux_oracle import REF_DIR, _require as check
from macos_machine import END, STACK, MachMachine, mac_imports
from macos_symbols import Mach, slices
from player_machine import Machine, DI, SI, DX, SP, IP, rustc_196
from v3_task_f2_hrest_rest import SimpleElf64
from v3_gap_b6_backend_drop import parse_elf_eh_frame

TLS, STATE, MATCH, VAR = T = (0x5E0850, 0x780060, 0x7805E0, 0x8D5670)
CONVERT = 0x8BC9A0
SIZES = dict(zip((*T, CONVERT), (1461, 1395, 369, 129, 278), strict=True))
NAMES = {
    TLS: "<rustls::error::Error as core::fmt::Display>::fmt",
    STATE: "<regex_automata::nfa::thompson::nfa::State as core::fmt::Debug>::fmt",
    MATCH: "<regex_automata::util::search::MatchError as core::fmt::Display>::fmt",
    VAR: "<godot_ffi::gen::central::VariantType as core::fmt::Debug>::fmt",
    CONVERT: "<alloc::string::String as godot_core::meta::godot_convert::FromGodot>::try_from_godot",
}
LEGACY = "godot_core::builtin::strings::<impl godot_core::meta::godot_convert::FromGodot for alloc::string::String>::try_from_godot"
BLOCKS = {0x5E0C95: (TLS, 0x5E0BFD), 0x780277: (STATE, 0x7800B0), 0x780562: (STATE, 0x78044F)}
CONVERSIONS = (
    (0x3ED890, 4, 0x3EDAA3, 0x3EDAD7),
    (0x3EDB00, 1, 0x3EDC86, 0x3EDCBA),
    (0x3EDCE0, 4, 0x3EDE4E, 0x3EDE82),
)
MAC_PC = {
    "x86_64": (0x23C6C0, 0x407A90, 0x426070, 0x529940, 0x513120),
    "arm64": (0x20A398, 0x39E344, 0x3816C8, 0x46E980, 0x4479FC),
}
DIGEST = {
    TLS: "120bcf1041a2dd320c47a389509da279fb3b2e8e48e5bda22b1e1bf3aa286763",
    STATE: "59d32ab137f5e458613b0f6f630aa0625e2a9162a82167a7c9b1254448634fa1",
    MATCH: "1394913e39956d64f7ae45db54f94aa713c1e51dcb374e8935b2b116b116946d",
    VAR: "779b7cb3962bf83b6625a4fb9a872ded44b8d3af30becac402d9bb562ef3e9d5",
}
CS = Cs(CS_ARCH_X86, CS_MODE_64)
CS.detail = True


def q(*xs):
    return struct.pack("<" + "Q" * len(xs), *xs)


def shape(m, p, n):
    # Preserve intra-body targets and aliasing of repeated external targets.
    raw = bytearray(m.rd(p, n))
    marks = []
    seen = {}
    end = p
    for i in CS.disasm(bytes(raw), p):
        check(i.address == end)
        end += i.size
        for op in i.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                dest, off, size, tag = end + op.mem.disp, i.disp_offset, 4, "mem"
            elif op.type == X86_OP_IMM and (i.mnemonic.startswith("j") or i.mnemonic == "call"):
                dest, off, size, tag = op.imm, i.imm_offset, i.imm_size, "branch"
            else:
                continue
            if p <= dest < p + n:
                continue
            start = i.address - p + off
            check(off > 0 and off + size <= i.size and size in (1, 4))
            check(end + int.from_bytes(raw[start : start + size], "little", signed=True) == dest)
            raw[start : start + size] = bytes(size)
            marks.append((start, size, tag, seen.setdefault(dest, len(seen))))
    check(end == p + n)
    return bytes(raw), marks


def linux(path, reference):
    check(rustc_196(path), "need rustc 1.96.0")
    m = Machine(path, reference=reference)
    elf = SimpleElf64(path)
    versions = (
        (b"/rustls-0.23.12/src/", b"/regex-automata-0.4.7/src/")
        if reference
        else (b"/rustls-0.23.49/src/", b"/regex-automata-0.4.19/src/")
    )
    check(all(v in elf.data for v in versions), ("unexpected dependency paths", versions))
    sec = elf.secs[".eh_frame"]
    fde = parse_elf_eh_frame(elf.data, sec["offset"], sec["size"], sec["addr"])
    names = NAMES.copy()
    if not reference and any(n == LEGACY for _, n in m.symbols):
        names[CONVERT] = LEGACY
    pcs = {p: p if reference else m.one(n) for p, n in names.items()}
    for p, pc in pcs.items():
        check(fde[pc][1] == pc + SIZES[p], ("length", hex(pc)))
    if reference:
        for a, b in (
            (0x3ED890, 0x3EDB00),
            (0x3EDB00, 0x3EDCE0),
            (0x3EDCE0, 0x3EDEA8),
            (0x3BDC10, 0x3BDEF4),
        ):
            check(fde[a][1] == b)
        check(set(BLOCKS).isdisjoint(fde))
    return m, pcs, {p: shape(m, pc, SIZES[p]) for p, pc in pcs.items()}


def obj(m, b):
    p = m.alloc(len(b))
    m.wr(p, b)
    return p


def tables(m, pcs, reference):
    # rustls exposes separate Error vtables. +0 is the destructor. Display is
    # at +24 and +32. The latter table also points back to the former.
    fmt = pcs[TLS]
    if isinstance(m, Machine):
        slots = [
            k for k, v in m.relative_slots.items() if v == fmt and m.rq(k - 8) == 8 and m.rq(k + 40) == fmt
        ]
        write = (
            {0x3BDBA0}
            if reference
            else set(m.sites("<alloc::string::String as core::fmt::Write>::write_str"))
        )
        vt = min(
            k - 24
            for k, v in m.relative_slots.items()
            if v in write and (m.rq(k - 16), m.rq(k - 8)) == (24, 8)
        )
    else:
        slots = [m.image.data.index(q(32, 8, fmt)) + 16]
        write = m.image.names["<alloc::string::String as core::fmt::Write>::write_str"]
        vt = min(m.image.data.index(q(24, 8, x)) - 8 for x in write if q(24, 8, x) in m.image.data)
    k = min(slots)
    n = m.rq(k - 16)
    check(n == (32 if reference else 64))
    check(
        m.rq(k - 24) == m.rq(k + 8) != fmt
        and m.rq(k + 40) == fmt
        and m.rq(k + 48) == k - 24
        and m.rq(k + 16) == n
        and m.rq(k + 24) == 8
    )
    if reference and isinstance(m, Machine):
        check(m.rq(k - 24) == 0x549A60 and k == 0x964688)
    return vt, k + 8, n


def run(m, p, code, vt):
    target = obj(m, code)
    rec = obj(m, q(0, 1, 0))
    fmt = obj(m, q(rec, vt, 0x60000020))
    before = m.blocks.copy()
    a = m.invoke(p, target, fmt)
    check((a & 255) == 0, "failed")
    cap, ptr, ln = struct.unpack("<QQQ", m.rd(rec, 24))
    check(0 < ln <= cap)
    s = m.rd(ptr, ln)
    if isinstance(m, Machine):
        m.discard(ptr, cap, 1)
    else:
        check(m.blocks.pop(ptr) == cap)
    check(before == m.blocks)
    return s.decode()


def inputs(m, tab, size):
    # Synthetic discriminants, not valid network events. In particular, the
    # nested certificate and CRL tags need not denote the same source variant.
    for i in range(22):
        raw = q(i, 1, 1, 0)
        if i == 0 or i == 1:
            raw = q(i + (1 << 8), 2, obj(m, q(2 << 16)), 2)
        if i == 8:
            raw = q(i + (3 << 8), 1, 1, 0)
        if i == 13:
            raw = q(i, 3, obj(m, b"abc"), 3)
        if i == 21:
            raw = q(i, obj(m, q(1, 1, 16) + bytes(size - 8)), tab, 0)
        yield TLS, i, raw + bytes(size - 32)
    seq = obj(m, struct.pack("<IBBxxIBBxx", 3, 65, 67, 4, 69, 69))
    vec = obj(m, struct.pack("<III", 3, 2, 8))
    dense = obj(m, struct.pack("<256I", 0, 0, 4, 7, *([0] * 252)))
    for j, code in enumerate(
        [
            q(44 << 32, 98 * 257, 0),
            q(1, seq, 2),
            q(2, dense, 256),
            q(3 + (44 << 32), 2, 0),
            q(4, vec, 3),
            q(5 + (44 << 32), 45, 0),
            q(6 + (44 << 32), 2, 0),
            q(7, 0, 0),
            q(8 + (44 << 32), 0, 0),
            q(44 << 32, 0x6341, 0),
        ]
    ):
        yield STATE, j, code
    for j, k in enumerate((0x6100, 1, 2, 3, 3 + (1 << 32), 3 + (2 << 32))):
        yield MATCH, j, q(obj(m, q(k, 125)))
    for i in [*range(41), 0xFFFFFFFF]:
        yield VAR, i, q(i)


def tap(m, p, fn):
    return m.uc.hook_add(UC_HOOK_CODE, fn, begin=p, end=p)


def proxy(m, fn):
    p = obj(m, b"\xc3")
    m.hooks[p] = fn
    tap(m, p, m._dispatch)
    return p


def callers(m, vt):
    # Use real formatter dispatch, but stop at panic_fmt, not unwinding.
    trace = []
    pcs = []
    capture = []

    def panic(u, *_):
        p = u.reg_read(DI)
        a = u.reg_read(SI)
        d = u.reg_read(DX)
        file, size, line, col = struct.unpack("<QQII", m.rd(d, 24))
        name = m.rd(file, size).decode()
        is_search = p == 0x1B7861
        check(is_search or p == 0x1AD395)
        form = MATCH if is_search else VAR
        args = []
        for i in range(1 if is_search else 2):
            val = m.rq(a + 16 * i)
            check(m.rq(a + 16 * i + 8) == form)
            args += [obj(m, m.rd(val, 8 if is_search else 4)), form]
        capture.append((p, obj(m, q(*args)), name, line, col, m.rq(u.reg_read(SP))))
        u.reg_write(IP, m.RET_SENTINEL)

    def render(location, line, col, ret):
        p, a, name, lineno, c, r = capture.pop()
        check(name.endswith(location) and (lineno, c, r) == (line, col, ret))
        buf = obj(m, q(0, 1, 0))
        check((m.invoke(0x924DA0, buf, vt, p, a) & 255) == 0)
        cap, ptr, n = struct.unpack("<QQQ", m.rd(buf, 24))
        text = m.rd(ptr, n).decode()
        m.discard(ptr, cap, 1)
        return text

    check(m.rq(0x9BA698) == 0x925680)
    tap(m, 0x925680, panic)
    for p in [0x3BDEAD, 0x3EDAA3, 0x3EDC86, 0x3EDE4E, 0x8BC9A0, 0x8950E0, 0x7805E0, 0x8D5670]:
        tap(m, p, lambda u, pc, *_: pcs.append(pc))
    # Simulate the regex strategy's return, not the iterator or panic path.
    iterator = m.alloc(0x70)
    parser = m.alloc(40)
    strat = m.alloc(80)
    engine = m.alloc(40)
    cache = m.alloc(0xB0)
    m.wr(iterator + 0x60, q(obj(m, q(parser))))
    m.wr(parser + 16, q(engine, strat, cache))
    m.wr(cache + 0xA8, q(m.alloc(80)))
    m.wr(strat + 16, q(8))

    def result(u):
        check(u.reg_read(SI) == engine + 16)
        trace.append("search")
        m.wr(u.reg_read(DI), q(2 if fail else 0, obj(m, q(1, 73)), 0, 0))

    m.wr(strat + 0x48, q(proxy(m, result)))
    m.uc.ctl_flush_tb()
    for fail in (False, True):
        trace.clear()
        pcs.clear()
        m.invoke(0x3BDC10, iterator)
        check(trace == ["search"])
        if not fail:
            check(not capture and not pcs)
        else:
            text = render("regex-automata-0.4.7/src/util/iter.rs", 382, 25, 0x3BDED2)
            check(
                text
                == "unexpected regex find error: gave up searching at offset 73\nto handle find errors, use 'try' or 'search' methods",
                text,
            )
            check(pcs == [0x3BDEAD, MATCH], pcs)
            print("0x3bdc10", repr(text))
    check(m.rq(0x9BAE48) == 0x8BC9A0)
    check(m.rq(0x9BA6B0) == 0x9C18F0)
    # The test supplies a strict conversion and optionally omits its constructor.
    # Stub only the binding thread check and engine callbacks.
    gd = m.rq(0x9BA6B0)
    m.wr(gd + 0x14F0, b"\1")
    gate = m.rq(0x9BA6A8)
    m.hooks[gate] = lambda u: None
    tap(m, gate, m._dispatch)
    value = obj(m, bytes(24))
    chars = "Abλ\U0001f94e"
    data = obj(m, chars.encode("utf-32le") + bytes(4))

    def get_type(u):
        check(u.reg_read(DI) == value)
        trace.append("type")
        return 21 if to == 4 else 2

    def strict(u):
        check((u.reg_read(DI), u.reg_read(SI)) == (21 if to == 4 else 2, to))
        trace.append("strict")
        return 1

    def ctor(u):
        check(u.reg_read(SI) == value)
        trace.append("construct")
        m.wr(u.reg_read(DI), q(0x111) if to == 4 else b"\x01")

    constructor = proxy(m, ctor)

    def select(u):
        check(u.reg_read(DI) == to)
        trace.append("select")
        return 0 if fail else constructor

    def string(u, key, out):
        check(m.rq(u.reg_read(DI)) == 0x111)
        trace.append(key)
        return out

    methods = {
        0x150: get_type,
        0x188: strict,
        0x198: select,
        0x290: lambda u: string(u, "len", len(chars)),
        0x2A8: lambda u: string(u, "data", data),
        0x11E0: lambda u: string(u, "drop", 0),
    }
    for k, f in methods.items():
        m.wr(gd + k, q(proxy(m, f)))
    for entry, to, load, ret in CONVERSIONS:
        for fail in (False, True):
            trace.clear()
            pcs.clear()
            out = m.alloc(0xC0)
            m.invoke(entry, out, value)
            expect = ["type", "strict", "select"]
            if fail:
                text = render("godot-core/src/builtin/variant/mod.rs", 654, 37, ret)
                check(
                    text
                    == "missing converter for " + ("STRING_NAME -> STRING" if to == 4 else "INT -> BOOL"),
                    text,
                )
                check(pcs == [load, VAR, VAR], pcs)
                print(hex(entry), text)
            else:
                expect.append("construct")
                check(not capture and m.rq(out) == 2)
                if entry == 0x3ED890:
                    expect.extend(["len", "data", "drop"])
                    check(pcs == [0x8BC9A0, 0x8950E0], pcs)
                    cap, ptr, n = struct.unpack("<QQQ", m.rd(out + 8, 24))
                    check(m.rd(ptr, n) == chars.encode())
                    m.discard(ptr, cap, 1)
                elif to == 4:
                    check(not pcs and m.rq(out + 8) == 0x111)
                else:
                    check(not pcs and m.rd(out + 8, 1) == b"\1")
            check(trace == expect, trace)
    check(not m.blocks)


def sites(m):
    slots = {
        0x9BAC98: 0x3C2530,
        0x9BAC08: MATCH,
        0x9BB1D8: VAR,
        0x9BAE48: CONVERT,
        0x9BA698: 0x925680,
        0x9BADC0: 0x924DA0,
        0x9BE7B8: STATE,
        0x964688: TLS,
        0x9646B0: TLS,
        0x957718: VAR,
        0x9B2DB8: VAR,
        0x957738: 0x47AC80,
        0x9B2DD8: 0x8A15F0,
    }
    for k, v in slots.items():
        check(m.rq(k) == v and m.relative_slots[k] == v, ("GOT/slot", hex(k)))
    for entry, load in ((0x3BDC10, 0x3BDEAD), *((e, addr) for e, _, addr, _ in CONVERSIONS)):
        ins = next(CS.disasm(m.rd(load, 7), load))
        check(ins.mnemonic == "mov" and ins.operands[1].mem.base == X86_REG_RIP)
        check(load + ins.size + ins.operands[1].mem.disp == (0x9BAC08 if entry == 0x3BDC10 else 0x9BB1D8))
    for p, (parent, source) in BLOCKS.items():
        code = {i.address: i for i in CS.disasm(m.rd(parent, SIZES[parent]), parent)}
        branch = code[source]
        check(
            p in code
            and branch.mnemonic == "jmp"
            and branch.operands[0].type == X86_OP_IMM
            and branch.operands[0].imm == p,
            ("jump", hex(p)),
        )
    # The vtables hold VariantType and &VariantType respectively.
    for base in (0x957700, 0x9B2DA0):
        check(m.rd(base, 64) == q(0, 4, 4, VAR, 0, 8, 8, 0x47AC80 if base == 0x957700 else 0x8A15F0))
    for pc in (0x47AC80, 0x8A15F0):
        mov, jmp = list(CS.disasm(m.rd(pc, 9), pc))
        check(mov.mnemonic == "mov" and mov.op_str == "rdi, qword ptr [rdi]")
        check(
            jmp.mnemonic == "jmp"
            and jmp.operands[0].mem.base == X86_REG_RIP
            and pc + 9 + jmp.operands[0].mem.disp == 0x9BB1D8
        )


def outcomes(m, pcs, original=True):
    vt, tab, size = tables(m, pcs, original)
    out = {}
    for p, i, b in inputs(m, tab, size):
        out[p, i] = run(m, pcs[p], b, vt)
    if isinstance(m, Machine) and original:
        for w in (0x47AC80, 0x8A15F0):
            for i in (0, 39, 40, 0xFFFFFFFF):
                check(run(m, w, q(obj(m, q(i))), vt) == out[VAR, i])
    if not isinstance(m, Machine):
        check(m.uc.reg_read(m.pc) == END and m.uc.reg_read(m.sp) == STACK)
    check(not m.blocks and len(out) == 80)
    if original:
        for p in T:
            data = "\n".join(s for (k, i), s in out.items() if k == p).encode()
            check(hashlib.sha256(data).hexdigest() == DIGEST[p], ("result", hex(p)))
    print("80 formatter samples, Error size", size, "PCs", *[hex(z) for z in pcs.values()])
    return vt, out


def records(starts):
    conv = "godot_core::builtin::variant::try_from_variant_relaxed"
    roles = {
        0x3ED890: (conv + "::<alloc::string::String>", "STRING 经 0x8bc9a0 生成 UTF-8"),
        0x3EDB00: (conv + "::<bool>", "BOOL 取最低位"),
        0x3EDCE0: (
            conv + "::<godot_core::builtin::strings::gstring::GString>",
            "STRING 直接交回引擎字符串，泛型按输出推断",
        ),
        CONVERT: (NAMES[CONVERT], "0x3ed948 经槽 0x9bae48 进入，调用 0x8950e0 并析构 GString"),
    }
    rows = {}
    for pc, (name, step) in roles.items():
        note = f"观测 引擎回调替身，{step}。"
        if pc != CONVERT:
            note += "缺构造器时两项格式参数共用 0x8d5670。"
        rows[pc] = ("na:gdext-glue", "godot-core", name, note)
    for pc, (p, src) in BLOCKS.items():
        name = f"block({p:#x}..{p + SIZES[p]:#x}, {src:#x}→{pc:#x})"
        note = f"观测 在 {p:#x} 运行时执行内部跳转。推断父入口为 {NAMES[p]}。"
        rows[pc] = ("na:other", "dup:ghidra-split", name, note)
    check(len(starts) == 13263 and rows.keys() <= set(starts) and set(T).isdisjoint(starts))
    return rows


def reference(starts):
    m, pcs, shapes = linux(REF_DIR / "game/libgraphwarrust.so", True)
    sites(m)
    hits = []
    for p, (_, src) in BLOCKS.items():
        for a in (p, src):
            tap(m, a, lambda u, pc, *_: hits.append(pc))
    vt, outputs = outcomes(m, pcs)
    for p, (_, src) in BLOCKS.items():
        check(any(b == src and a == p for b, a in zip(hits, hits[1:])), ("block", hex(p)))
    callers(m, vt)
    return records(starts), shapes, outputs


def validate(starts):
    """Verify the Linux original and return the seven FDE review rows."""
    return reference(starts)[0]


def compare(player, expected, truth):
    m, pcs, shapes = linux(player, False)
    check(expected == shapes, "different normalized bodies")
    _, out = outcomes(m, pcs, False)
    delta = {k for k, v in out.items() if v != truth[k]}
    check(delta == {(TLS, 11), (TLS, 12)}, ("nested formatter output", delta))
    check(
        hashlib.sha256("\n".join(out[TLS, i] for i in range(22)).encode()).hexdigest()
        == "fe67955aa0297e9cc663c76f3b795d288f181a764303230d095c717f783713fe"
    )
    for k in sorted(delta):
        print("synthetic Error tag", k[1], repr(truth[k]), "vs", repr(out[k]))


def mac(truth):
    pieces = slices()
    check(set(pieces) == set(MAC_PC))
    for arch, raw in pieces.items():
        image = Mach(arch, raw, extra_crates=(b"_R",))
        pcs = {k: image.one(n) for k, n in NAMES.items()}
        check(tuple(pcs.values()) == MAC_PC[arch])
        m = MachMachine(image, lse=True)
        m.blocks = mac_imports(m)
        print(arch)
        check(outcomes(m, pcs)[1] == truth)


def negative(starts):
    m, pc, base = linux(REF_DIR / "game/libgraphwarrust.so", True)
    n = 0

    def reject(fn, *args):
        try:
            fn(*args)
        except AssertionError:
            return
        raise ValueError("negative control accepted")

    for slot in (0x9BAC08, 0x9BB1D8, 0x9BAE48, 0x964688, 0x957738):
        old = m.rd(slot, 8)
        m.wr(slot, q(0x549A60))
        reject(sites, m)
        m.wr(slot, old)
        n += 1
    for p, (parent, src) in BLOCKS.items():
        old = m.rd(src + 1, 1)
        m.wr(src + 1, bytes([old[0] ^ 1]))
        reject(sites, m)
        check(shape(m, parent, SIZES[parent]) != base[parent])
        m.wr(src + 1, old)
        n += 1
    reject(records, (set(starts) - {CONVERT}) | {TLS})
    sites(m)
    vt, out = outcomes(m, pc)
    m.wr(0x2A28A8, q(1))
    check(run(m, VAR, q(0), vt) != out[VAR, 0])
    reject(outcomes, m, pc)
    print(n + 2, "negative controls rejected")


def main():
    from addr_probe import ghidra_starts

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player96", action="append", type=Path, required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    check(__debug__, "run without -O for Mac guest checks")
    starts = ghidra_starts()
    rows, expected, truth = reference(starts)
    mac(truth)
    for player in args.player96:
        compare(player, expected, truth)
    if args.negative:
        negative(starts)
    print("Verified", len(rows), "main rows and", len(T), "out-of-denominator formatter FDEs")


if __name__ == "__main__":
    main()
