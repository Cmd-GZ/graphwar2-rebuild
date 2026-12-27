"""Match fine-tune bounds sites and test synthetic words on 2.0.60 samples."""

import argparse
import struct
from collections import Counter
from pathlib import Path

from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from addr_probe import Ctx, SO_DEFAULT, dis_list
from bot_worker_entropy import Symbols
from function_creation import (
    AndroidOracle,
    MachMachine,
    OWNER,
    SEEDS,
    Stream,
    WindowsMachine,
    attach,
    images,
    mac_imports,
)
from linux_oracle import LinuxOracle, _require as check
from normal_oracle import NormalOracle
from randomizer_rng import SITES


SLOTS = (
    ("X-C", 0x4EE88E, 458, 41),
    ("X-+", 0x4EE9A9, 466, 45),
    ("X-/", 0x4EEA80, 463, 49),
    ("X-*", 0x4EEABF, 461, 49),
    ("Y-C", 0x4EEC0C, 470, 41),
    ("Y-+", 0x4EECF4, 478, 45),
    ("Y-/", 0x4EEDEE, 475, 49),
    ("Y-*", 0x4EEE26, 473, 49),
    ("scale", 0x4EEBA3, 454, 44),
    ("replace", 0x4EED47, 452, 44),
)


def source(ctx, pc):
    result = []
    for ins in dis_list(ctx, *ctx.fde_extent(pc)):
        if ins.mnemonic != "lea" or ins.operands[1].mem.base != X86_REG_RIP:
            continue
        slot = ins.address + ins.size + ins.operands[1].mem.disp
        if slot not in ctx.rel:
            continue
        n, line, col = struct.unpack("<QII", ctx.read(slot + 8, 16))
        if n == 20 and ctx.read(ctx.rel[slot], n) == b"src/math_function.rs":
            result.append((ins.address, slot, line, col))
    return result


def locations(arm):
    ctx = Ctx(SO_DEFAULT)
    check(ctx.rel[0x9BAC98] == 0x3C2530 and ctx.rel[0x9BB290] == 0x750180)
    pc = 0x4EE720
    check(ctx.fde_extent(pc) == (pc, pc + 0x900))
    body = {ins.address: ins for ins in dis_list(ctx, pc, pc + 0x900)}
    found = source(ctx, pc)
    check(len(found) == len(SLOTS), found)
    for i, ((name, branch, line, col), (lea, slot, ln, c)) in enumerate(zip(SLOTS, found, strict=True)):
        check((ln, c) == (line, col) and slot == 0x95FED8 + 24 * i)
        j = body[branch]
        check(j.mnemonic == ("jb" if i < 8 else "jae") and j.operands[0].imm == lea)
        a = 0x8540F0 + 24 * i
        p, n, l2, c2 = struct.unpack("<QQII", arm.rd(a, 24))
        check(arm.rd(p, n) == b"src/math_function.rs" and (l2, c2) == (line, col))
        print(name, hex(branch), j.mnemonic, hex(lea), hex(slot), hex(a), f"{ln}:{c}")


def f64(bits):
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def u64(x):
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def cases():
    for vec in ([], [(3, 0), (4, 0), (5, 0)]):
        yield "empty", vec, b"", vec
    before = [(3, 0), (17, u64(3.0)), (0, 0), (1, 0)]
    normal = NormalOracle()
    for raw in (0x4000000000000001, 0x8000000000000001, 0xC000000000000001):
        ret = normal.sample(raw)
        check(ret["path"] == "x")
        z = f64(ret["bits"])
        c = (17, u64(0.0 + 10.2 * z))
        for coin in (0x7FFFFFFF, 0x80000000):
            # 2**64 - 1 is divisible by the three leaves.
            bs = struct.pack("<QIQ", (1 << 64) - 1, coin, raw)
            edit = (17, u64(3.0 * (1.0 + z))) if coin < 2**31 else c
            yield (
                "scale" if coin < 2**31 else "replace",
                before,
                bs,
                [before[0], edit, *before[2:]],
            )
        for leaf, name in enumerate(("X", "Y")):
            # 2**32 % 3 == 1, 2**32 + 1 selects the third leaf.
            i = 2 + leaf
            for op, coins in (
                (3, [0x7FFFFFFF]),
                (7, [0x80000000, 0x7FFFFFFF]),
                (6, [0x80000000, 0x80000000]),
            ):
                bs = struct.pack("<QQ" + "I" * len(coins), (1 << 32) + leaf, raw, *coins)
                yield name + str(op), before, bs, before[:i] + [(op, 0), c] + before[i:]


def run(key, vm, method, rng, rows):
    data, src, ret = vm.alloc(128), vm.alloc(24), vm.alloc(24)
    count = Counter()
    for name, before, words, want in rows:
        vm.wr(rng + 16, words.ljust(256, b"\x5a"))
        vm.wq(rng + 0x110, 0)
        vm.wr(
            data,
            b"".join(struct.pack("<QQ", *pair) for pair in before).ljust(128, b"\x99"),
        )
        vm.wr(src, struct.pack("<3Q", 8, data, len(before)))
        vm.wr(ret, bytes(24))
        vm.invoke(method, ret, src)
        check(
            (vm.rq(rng), vm.rq(rng + 0x110)) == (2, len(words) // 4),
            (key, name, "cursor"),
        )
        check(
            struct.unpack("<3Q", vm.rd(ret, 24)) == (8, data, len(want)),
            (key, name, "vector"),
        )
        out = list(struct.iter_unpack("<QQ", vm.rd(data, 16 * len(want)))) if want else []
        got = [(tag, bits if tag == 17 else 0) for tag, bits in out]
        check(got == want, (key, name, got, want))
        count[name] += 1
    check(
        count
        == {
            "empty": 2,
            **{k: 3 for k in ("scale", "replace", "X3", "X7", "X6", "Y3", "Y7", "Y6")},
        },
        count,
    )
    print(key, "OK", sum(count.values()), dict(count))


def fallback(vm, method, rng, pc, reset, arm):
    # Alter the vector only after the initial count. This is a synthetic
    # control-flow probe, not an admissible Rust input.
    from unicorn import UC_HOOK_CODE

    data, src, dst = vm.alloc(128), vm.alloc(24), vm.alloc(24)
    vm.wr(src, struct.pack("<3Q", 8, data, 1))
    vm.wr(data, bytes(128))
    words = struct.pack("<QQI", 0, 0x8000000000000001, 0)
    vm.wr(rng + 16, words.ljust(256, b"\x5a"))
    vm.wq(rng + 0x110, 0)
    seen = []

    def intervene(uc, address, *_):
        seen.append(address)
        if address == pc:
            vm.wq(data, 3)

    probes = [pc, reset] if reset is not None else [pc]
    for address in probes:
        vm.uc.hook_add(UC_HOOK_CODE, intervene, begin=address, end=address)
    vm.invoke(method, dst, src)
    check(seen == probes, seen)
    check((vm.rq(rng), vm.rq(rng + 0x110)) == (2, 5))
    check(struct.unpack("<3Q", vm.rd(dst, 24)) == (8, data, 3))
    tags = [vm.rq(data + 16 * i) for i in range(3)]
    check(tags == [3, 17, 3] and vm.rq(data + 24) == 0, tags)
    print(
        "synthetic fallback",
        "android" if arm else "linux",
        list(map(hex, probes)),
        tags,
    )


def player_locations(symbols, ctx, fine, previous, reduced):
    # Compare the relative line and column offsets. This check is
    # independent of the number of lines before the first assignment.
    coords = [(line, col) for _, _, line, col in source(ctx, fine)]
    print(symbols.sha, hex(fine), "locations", coords)
    if previous:
        check(sorted(coords) == [(382, 43), (384, 19), (390, 20), (398, 20)], coords)
        return None

    def relative(positions):
        first, *rest = sorted(positions)
        return [(row - first[0], col - first[1]) for row, col in rest]

    # Some builds elide bounds checks on second insertions. Never count
    # such a control as matching the ten locations of the original.
    keep = {"scale", "replace", "X-C", "Y-C"}
    expected = [(ln, col) for name, _, ln, col in SLOTS if not reduced or name in keep]
    check(
        len(coords) == len(expected) and relative(coords) == relative(expected),
        ("fine-tune locations", coords, "reduced", reduced),
    )
    calls = [i for i in dis_list(ctx, *ctx.fde_extent(fine)) if i.mnemonic == "call"]
    index = calls[0]
    check(
        any(
            index.op_str == hex(a) and n in ("rand::random", "rand::random::<usize>")
            for a, n in symbols.symbols
        ),
        ("index call", hex(index.address)),
    )
    return index.address + index.size


def profile(table, folded):
    allguards = set()
    for axis in "XY":
        rows = [table[axis + op] for op in "+/*"]
        check(len({a[0] for a, _, _ in rows}) == 1, "first check")
        check(len({b[0] for _, _, b in rows}) == 1, "first move")
        check(len({b[1] for _, _, b in rows}) == 3, "second move")
        for guards, grow, moves in rows:
            check(len(guards) == (1 if folded else 2), "guard per branch")
            allguards.update(guards)
    check(len(allguards) == (2 if folded else 8), "check sites")
    check(len({g for _, g, _ in table.values()}) == 6, "second growth")
    for op in "+/*":
        shared = table["X" + op][2][1] == table["Y" + op][2][1]
        check(shared == (not folded or op == "+"), "tail merge")


def reject(table, folded, expected):
    try:
        profile(table, folded)
    except AssertionError as e:
        check(expected in str(e), str(e))
    else:
        raise AssertionError("accepted bad trace: " + expected)


def growth(path, *, original=False, folded=False):
    """Trace both insertions at capacities one, two and three."""
    from normal_lifetime import Library, reference
    from unicorn import UC_HOOK_CODE
    from unicorn.x86_const import (
        UC_X86_REG_RDX as DX,
        UC_X86_REG_RSI as SI,
        UC_X86_REG_RDI as DI,
    )

    m = reference() if original else Library(path)
    start = m.methods[2]
    ctx = Ctx(path)
    lo, hi = ctx.fde_extent(start)
    check(start == lo, hex(start))
    if original:
        check(ctx.rel[0x9BAC98] == 0x3C2530, "GOT positive")
    code = {i.address: i for i in dis_list(ctx, lo, hi)}
    bounds = {}
    for lea, slot, line, col in source(ctx, start):
        (branch,) = [
            i for i in code.values() if i.mnemonic in ("jb", "jae", "ja", "jbe") and i.operands[0].imm == lea
        ]
        bounds[branch.address] = (line, col, slot)
    print(path, hex(start), hi - lo, m.sha)
    print("bounds", " ".join(f"{a:x}={line}:{c}" for a, (line, c, _) in bounds.items()))
    calls = {}
    for i in code.values():
        if i.mnemonic != "call":
            continue
        arg = i.operands[0]
        if arg.type == X86_OP_IMM:
            calls[i.address] = arg.imm
        elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            slot = i.address + i.size + arg.mem.disp
            target = m.rq(slot)
            if slot in ctx.rel:
                check(target == ctx.rel[slot], "slot")
            calls[i.address] = target
        else:
            calls[i.address] = None

    events = []
    pcs = []

    def flow(u, pc, *_):
        if pc in code:
            pcs.append(pc)

    m.uc.hook_add(UC_HOOK_CODE, flow, begin=lo, end=hi - 1)
    real = m._do_import

    def imported(pc):
        op = m.imports[pc].split("@")[0]
        if op in ("memmove", "malloc", "realloc"):
            site = pcs[-1]
            check(site in calls, (op, hex(pc), hex(site)))
            target = calls[site]
            a, b, c = map(m.uc.reg_read, (DI, SI, DX))
            if op == "memmove":
                check(a == b + 16 and c in (16, 32), ("move", a, b, c))
                check(target == pc, ("import", hex(site), target, pc))
                events.append(("move", site, c))
            else:
                check(op == "realloc" and b == 64, ("growth", op, b))
                events.append(("grow", site, b))
        return real(pc)

    m._do_import = imported
    byrole = {}
    global_moves = set()
    global_grows = set()
    for v, tag in (("X", 0), ("Y", 1)):
        for work, coins, op in [
            ("+", [0], 3),
            ("/", [1 << 31, 0], 7),
            ("*", [1 << 31, 1 << 31], 6),
        ]:
            words = struct.pack("<QQ" + "I" * len(coins), 0, 0x8000000000000001, *coins)
            result = {}
            for cap in (2, 3, 1):
                m.wr(m.ptr + 16, words.ljust(256, b"\x5a"))
                m.wq(m.ptr + 0x110, 0)
                data, src, dst = m.alloc(cap * 16), m.alloc(24), m.alloc(24)
                m.wr(data, struct.pack("<QQ", tag, 0))
                m.wr(src, struct.pack("<QQQ", cap, data, 1))
                events.clear()
                pcs.clear()
                m.invoke(start, dst, src)
                check(
                    (m.rq(dst), m.rq(dst + 16), m.rq(m.ptr), m.rq(m.ptr + 0x110))
                    == ((3 if cap == 3 else 4), 3, 2, len(words) // 4),
                    "vector or cursor",
                )
                p = m.rq(dst + 8)
                check(
                    (m.rq(p), m.rq(p + 16), m.rq(p + 24), m.rq(p + 32)) == (op, 17, 0, tag),
                    "bad tokens",
                )
                plan = (
                    ([("grow", 64)] if cap == 1 else [])
                    + [("move", 16)]
                    + ([("grow", 64)] if cap == 2 else [])
                    + [("move", 32)]
                )
                check([(k, n) for k, _, n in events] == plan, events)
                guards = [p for p in pcs if p in bounds]
                moves = [p for k, p, _ in events if k == "move"]
                grows = [p for k, p, _ in events if k == "grow"]
                global_moves.update(moves)
                global_grows.update(grows)
                result[cap] = (moves, guards, grows, pcs.copy())
            moves, guards, (grow,), trace = result[2]
            check(result[1][0:2] == result[2][0:2] == result[3][0:2], "unstable paths")
            check(
                trace.index(moves[0]) < trace.index(grow) < trace.index(moves[1]),
                "growth placement",
            )
            j = trace.index(grow)
            br = next(pc for pc in reversed(trace[:j]) if code[pc].mnemonic.startswith("j"))
            check(br in result[3][3] and grow not in result[3][3], "no bypass")
            # Check the actual path into the capacity branch, including loads of
            # the Vec length and the previously established index bound.
            branch = trace.index(br)
            second = [code[addr] for addr in trace[trace.index(moves[0]) + 1 : branch + 1]]
            check(
                code[br].mnemonic == "jne"
                and second[-2].mnemonic == "cmp"
                and second[-2].op_str.endswith(", qword ptr [rbx]"),
                "capacity test",
            )
            loads = [
                ins
                for ins in second
                if ins.mnemonic == "mov" and ins.op_str.endswith(", qword ptr [rbx + 0x10]")
            ]
            if len(guards) == 1:
                check(not loads and second[-2].op_str.startswith("r13,"), "length reuse")
                (q,) = [
                    i
                    for i, ins in enumerate(second)
                    if ins.mnemonic == "lea" and ins.op_str == "r13, [r15 + 1]"
                ]
                check(
                    second[q + 1].op_str == "qword ptr [rbx + 0x10], r13",
                    "length write",
                )
                check(
                    all("r13" not in ins.op_str for ins in second[q + 2 : -2]),
                    "clobber",
                )
                (pre,) = guards
                check(
                    code[trace[trace.index(pre) - 1]].op_str == "r15, r12" and code[pre].mnemonic == "jb",
                    "precondition",
                )
            else:
                check(
                    len(loads) == 1 and second[-3].address == guards[1],
                    (
                        "reload",
                        [(x.mnemonic, x.op_str) for x in second[-8:]],
                        len(loads),
                    ),
                )
                check(
                    second[-4].mnemonic == "cmp" and second[-3].mnemonic == "jb",
                    "second guard",
                )
            byrole[v + work] = (guards, grow, moves)
            print(
                v + work,
                "checks",
                ",".join(f"{j:x}" for j in guards),
                "grow1,move1",
                f"{result[1][2][0]:x},{moves[0]:x}",
                "cap2",
                f"{br:x}",
                code[br].mnemonic,
                "grow2,move2",
                f"{grow:x},{moves[1]:x}",
            )
    profile(byrole, folded)
    check(
        (len(bounds), len(global_grows), len(global_moves)) == ((4, 8, 7) if folded else (10, 8, 5)),
        "counts",
    )
    reject(byrole, not folded, "guard per branch")
    xg, xr, xm = byrole["X+"]
    reject({**byrole, "X+": (xg, byrole["Y+"][1], xm)}, folded, "second growth")
    reject({**byrole, "X+": (xg, xr, [xm[0], byrole["X/"][2][1]])}, folded, "second move")
    print("three altered controls rejected")
    check(len({calls[g] for g in global_grows}) == 1, "multiple growth bodies")
    print(
        "grow",
        hex(calls[next(iter(global_grows))]),
        "counts",
        len(global_grows),
        len(global_moves),
        len(bounds),
    )
    return byrole


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--reduced",
        type=Path,
        action="append",
        default=[],
        help="expect only the two assignments and first X/Y insertions",
    )
    ap.add_argument("--growth", action="store_true", help="trace Linux reallocations and memmoves")
    args = ap.parse_args()
    paths = args.player + args.previous + args.reduced
    check(
        len(set(p.resolve(strict=True) for p in paths)) == len(paths),
        "repeated library",
    )
    if args.growth:
        import gc

        growth(SO_DEFAULT, original=True)
        for path in args.player + args.reduced:
            gc.collect()
            growth(path, folded=path in args.reduced)
    rows = list(cases())
    vm = Stream()
    run("linux", vm, 0x4EE720, vm.rc, rows)
    fallback(vm, 0x4EE720, vm.rc, 0x4EE7E8, 0x4EE867, False)
    vm = AndroidOracle()
    locations(vm)
    fine, thread = SITES["android"][2], SITES["android"][-1]
    rng = attach(vm, thread, True, SEEDS[0])[0]
    run("android", vm, fine, rng, rows)
    fallback(vm, fine, rng, 0x447928, 0x44798C, True)
    for arch, m in images().items():
        vm = MachMachine(m)
        mac_imports(vm)
        fine, thread = SITES[arch][2], SITES[arch][-1]
        run(arch, vm, fine, attach(vm, thread, arch == "arm64", SEEDS[0])[0], rows)
    vm = WindowsMachine()
    vm.memory_imports()
    fine = vm.method(OWNER, "mutate_fine_tune", 0x2FBA0)
    run(
        "windows",
        vm,
        fine,
        attach(vm, vm.pe.image_base + 0x4AFC20, False, SEEDS[0])[0],
        rows,
    )
    for path in paths:
        from unittest.mock import patch
        from linux_oracle import emu

        symbols = Symbols(path)
        (fine,) = {
            p
            for p, n in symbols.symbols
            if "math_function::FunctionRandomizer" in n and n.endswith("::mutate_fine_tune")
        }
        with patch.object(emu, "SO", str(path)):
            vm = LinuxOracle.__new__(LinuxOracle)
            emu.Emu.__init__(vm)
        thread = symbols.one("rand::rngs::thread::thread_rng")
        pc = player_locations(symbols, Ctx(path), fine, path in args.previous, path in args.reduced)
        rng = attach(vm, thread, False, SEEDS[0])[0]
        run(str(path), vm, fine, rng, rows)
        if pc is not None:
            fallback(vm, fine, rng, pc, None, False)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Dependencies require assertions")
    main()
