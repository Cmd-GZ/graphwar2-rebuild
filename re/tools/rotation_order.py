"""Replay the second handle and the multiplication used to choose a starting player.

Run only the offset slice. Provide one cached ThreadRng handle at the call
site, leave its release intact and look for the first load of the vector
length. A single word pair suffices. TLS, refill, shuffle and the actual
rotation lie outside this experiment.
"""

from argparse import ArgumentParser
from pathlib import Path
from struct import pack

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from desktop_history_vm import BASE, Image, registers, x, arm
from itch_reference import require
from opening_history import START, INIT, collect, owners, target
from macos_symbols import Mach
from desktop_history import releases, release_path, RUST
from desktop_methods import mac_inputs

Q = BASE + 0x1000
R = BASE + 0x2000
FP = BASE + 0x14000
SP = BASE + 0x12000
MASK = (1 << 64) - 1
CASES = (
    (0, 0xD7FFFFFFFFFFFFFF),
    (5, 0xD7FFFFFFFFFFFFFF),
    (4, 0x7FFFFFFFFFFFFFFF),
    (7, 0),
    (1, MASK),
    (4, 0x8000000000000000),
)


def q(v):
    return pack("<Q", v)


def decoder(img):
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if img.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    return md


def calls(img, code):
    out = {}
    for i in code:
        if i.mnemonic in ("bl", "call") and i.operands[0].type != cs.CS_OP_REG:
            addr = target(img.vm, i)
            if addr:
                out[i.address] = addr
    return out


def offsets(img, root, size, getter=None):
    md = decoder(img)
    u = img.vm
    code = list(md.disasm(u.mem_read(root, size), root))
    links = calls(img, code)
    # There is an additional cold fmul in m50 arm64. Only the first is
    # on the offset path. On x86 a preceding mulsd may scale the raw word.
    products = [op for op in code if op.mnemonic in ("fmul", "mulsd")]
    require(1 <= len(products) <= 2, ("multiply sites", root, len(products)))
    end = products[0 if img.arm else -1]
    earlier = {k: v for k, v in links.items() if k < end.address}
    if getter is None:
        # Ordinals only select candidates. Check both edges, including the
        # nested call in two releases, then exercise the connected path.
        standalone = isinstance(img, Image) and img.early
        getter = list(earlier.values())[2 if standalone else 14]
    places = [site for site, t in earlier.items() if t == getter]
    require(len(places) in (1, 2), "expected one or two getter calls")
    first = places[0]
    if len(places) == 2:
        second = site = places[1]
    else:
        second, helper = list(earlier.items())[-1]
        ops = []
        for op in md.disasm(u.mem_read(helper, 128), helper):
            ops.append(op)
            if op.mnemonic in ("bl", "call", "ret"):
                break
        [site] = [k for k, v in calls(img, ops).items() if v == getter]
    require(
        root <= first < second < end.address < root + size and getter,
        "wrong offset path",
    )
    if img.tag == "m56" and img.arm:
        blob = release_path(releases()[img.tag], RUST).read_bytes()
        obj = Mach(
            img.arch, mac_inputs(blob, img.tag)[img.arch], extra_crates=(b"rand",)
        )
        require(
            first == 0x50E1C
            and second == 0x51098
            and earlier[second] == obj.one("rand::random::<f64>") == 0x4AB6C,
            "m56 helper",
        )
    return first, second, site, getter, end


def prepare(img, frame_is_queue):
    u = img.vm
    _, sp, _, _ = registers(img)
    u.mem_map(BASE, 0x20000)
    if img.arm:
        regs = [arm.UC_ARM64_REG_X0 + i for i in range(29)]
        frame = arm.UC_ARM64_REG_X29
    else:
        regs = [
            getattr(x, "UC_X86_REG_R" + k)
            for k in (
                "AX",
                "BX",
                "CX",
                "DX",
                "SI",
                "DI",
                "8",
                "9",
                "10",
                "11",
                "12",
                "13",
                "14",
                "15",
            )
        ]
        frame = x.UC_X86_REG_RBP

    def install(n, word):
        # Supply the Arc address whichever saved register or spill carries it.
        # This deliberately does not test how the caller found that Arc.
        for r in regs:
            u.reg_write(r, Q)
        u.reg_write(frame, Q if frame_is_queue else FP)
        u.reg_write(sp, SP)
        u.mem_write(SP - 0x1000, q(Q) * 0x800)
        u.mem_write(R, q(1) + q(1) + bytes(0x180))
        u.mem_write(R + 16 + 4 * 6, q(word))
        u.mem_write(R + 0x110, q(6))
        u.mem_write(Q + 16, q(1))
        u.mem_write(Q + (48 if img.tag.startswith("m") else 40), q(n))

    return install


def execute(img, root, size, *, getter=None):
    first, entry, get, handle, mul = offsets(img, root, size, getter)
    pc, _, ret, _ = registers(img)
    u = img.vm
    md = decoder(img)
    if img.arm:
        reg = getattr(arm, "UC_ARM64_REG_" + mul.op_str.split(",")[0].upper())
    else:
        reg = getattr(x, "UC_X86_REG_" + mul.op_str.split(",")[0].upper())
    stop = mul.address + mul.size
    length = Q + (48 if img.tag.startswith("m") else 40)
    frame = not img.arm and any(
        "[rbp + 0x28]" in ins.op_str
        for ins in md.disasm(u.mem_read(entry, stop - entry), entry)
    )
    install = prepare(img, frame)
    trace = []

    def watch(u, t, p, n, v, _):
        tag = u.reg_read(pc)
        if t == UC_MEM_READ:
            if R + 16 <= p < R + 272:
                require(p == R + 40 and n == 8, "rng slot")
                trace.append(("read", tag))
            if p == length:
                require(n == 8, "length load")
                trace.append(("length", tag))
        elif p == R:
            require(n == 8 and v == 1 and u.mem_read(R, 8) == q(2), "handle release")
            trace.append(("drop", tag))

    def instruction(u, p, n, _):
        if p == get:
            trace.append(("getter", p))
            u.mem_write(R, q(2))
            u.reg_write(ret, R)
            u.reg_write(pc, p + n)
        elif p == mul.address:
            trace.append(("mul", p))
        else:
            op = next(md.disasm(u.mem_read(p, n), p))
            if op.mnemonic in ("mulsd", "fmul") or (
                op.mnemonic == "ucvtf" and op.op_str.endswith("#0x35")
            ):
                trace.append(("scale", p))

    hooks = [
        u.hook_add(UC_HOOK_CODE, instruction),
        u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, watch),
    ]
    first_run = None
    try:
        for count, raw in CASES:
            trace.clear()
            install(count, raw)
            u.emu_start(entry, stop, count=300)
            require(u.reg_read(pc) == stop, "multiplication not reached")
            expect = pack("<d", ((raw >> 11) * 2**-53) * count)
            val = q(u.reg_read(reg) & MASK)
            require(
                val == expect and u.mem_read(R + 272, 8) == q(8),
                (val.hex(), expect.hex(), trace),
            )
            if first_run is None:
                first_run = tuple(trace)
            require(first_run == tuple(trace), "variable fast path")
    finally:
        for hook in hooks:
            u.hook_del(hook)
    return first, entry, handle, first_run


TABLE = Path(__file__).resolve().parents[1] / "fixtures/rotation_order.tsv"
HEADER = (
    "build arch outer first entry getter_call getter word release scale length product"
)
NORMAL = ("getter", "read", "drop", "scale", "length", "mul")
EARLY = ("getter", "read", "scale", "drop", "length", "mul")
ANDROID = ("getter", "read", "drop", "length", "scale", "mul")


def expected(tag, arch):
    if tag == "a60":
        return ANDROID
    if tag in ("w56", "w57", "w60", "m50") or (tag == "m57" and arch == "x86_64"):
        return EARLY
    return NORMAL


def evidence(img):
    names, extent = owners(img)
    pc = names.get(INIT, names[START])
    first, entry, getter, seq = execute(img, pc, extent[pc])
    require(
        tuple(k for k, _ in seq) == expected(img.tag, img.arch),
        (img.tag, img.arch, seq),
    )
    addr = dict(seq)
    nested = (img.tag, img.arch) in (("l57", "x86_64"), ("m56", "arm64"))
    require((entry != addr["getter"]) == nested, "nested getter")
    values = (pc, first, entry, addr["getter"], getter, *(addr[k] for k in NORMAL[1:]))
    return (img.tag, img.arch, *map(hex, values))


def lines():
    rows = [evidence(img) for img in collect()]
    require(len(rows) == len({(r[0], r[1]) for r in rows}) == 41, "original slices")
    return "".join("\t".join(row) + "\n" for row in [HEADER.split(), *rows])


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    require(lines() == TABLE.read_text(encoding="ascii"), "rotation_order.tsv differs")
    print(
        "41 slices,",
        len(CASES),
        "inputs each. Cached RNG supplied at second acquisition.",
    )
