"""Recheck AI normal distribution calls and signed-zero behavior in the supplied libraries.
Use .reference/venv/bin/python with PYTHONPATH=re/tools. Only execute offline guest code.
"""

from pathlib import Path
import argparse
import struct
import hashlib
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a, x86_const as x
from linux_oracle import LinuxOracle, _require as check
from macos_symbols import Mach
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_history import load
from module_container_oracle import AndroidOracle
from randomizer_rng import SITES

M = (1 << 64) - 1
N = 1 << 63
PAIR = [
    (0.0, 10.2),
    (0.0, 10.2),
    (0.0, 10.2),
    (0.0, 1.0),
    (0.0, 10.2),
    (10.0, 5.0),
    (0.0, 10.2),
]
EXPECTED = {
    "linux": (0x4EE269, 0x4EE87C, 0x4EEBFA, 0x4EEB97, 0x4EED3B, 0x4EF063, 0x4EF1D7),
    "android": (0x4474E8, 0x4479AC, 0x447CCC, 0x447C60, 0x447E04, 0x4481B0, 0x4482AC),
}
ARGS = ("adjust_tokens", "mutate_function", "mutate_fine_tune", "create_random_region")
TS = "rand::rngs::thread::thread_rng"
AI = "<graphwarrust::math_function::FunctionRandomizer>::"
ARM64 = a.UC_ARM64_REG_D0
INTEL = x.UC_X86_REG_XMM0
X11 = a.UC_ARM64_REG_D11
# Guest boundaries after z has been computed but prior to applying sigma.
PIN = {
    "linux": (0x4625B0, 0x4627B5, INTEL, False),
    "android": (0x43B9D4, 0x43BC98, X11, True),
    "53x": (0x943D0, 0x945AA, INTEL, False),
    "53a": (0x67180, 0x67478, X11, True),
    "54x": (0xBFD10, 0xBFEEA, INTEL, False),
    "54a": (0x156904, 0x156C04, ARM64, False),
    "57x": (0x13F810, 0x13FE46, INTEL, True),
    "57a": (0xC53DC, 0xC56EC, ARM64, False),
    "60x": (0x8C2D0, 0x8C5D3, INTEL, True),
    "60a": (0x8172C, 0x81A3C, ARM64, False),
}


def bits(v):
    return struct.unpack("<Q", struct.pack("<d", v))[0]


def mirrors():
    for key, vm in [("linux", LinuxOracle()), ("android", AndroidOracle())]:
        yield key, vm, SITES[key]
    for ver, slices in load()[0].items():
        for arch, im in slices.items():
            ident = ver[-2:] + arch[0]
            m = Mach(arch, im.data, extra_crates=(b"rand",))
            sample, split, reg, scaled = PIN[ident]
            name = "Normal<f64>" if scaled else "StandardNormal"
            check(
                m.one(
                    "<rand_distr::normal::"
                    + name
                    + " as rand::distributions::distribution::Distribution<f64>>::sample::<rand::rngs::thread::ThreadRng>"
                )
                == sample
            )
            methods = [m.one(AI + t) for t in ARGS]
            obstacle = (
                "<graphwarrust::graphwar_obstacle_manager::GraphwarObstacleManager>::generate_obstacles"
                if ver in ("2.0.53", "2.0.54")
                else "<graphwarrust::graphwar_level_generator::GraphwarLevelGenerator>::generate_terrain"
            )
            obs = m.one(obstacle)
            thread = m.one(TS)
            order = [*methods, obs]
            names = []
            for function in order:
                edges = list(direct_calls(m, function))
                target = [pc for pc, dest in edges if dest == sample]
                for i, (pc, dest) in enumerate(edges):
                    if dest == sample:
                        check(
                            i > 0 and edges[i - 1][1] == thread,
                            (ident, "getter", hex(pc), edges[i - 1]),
                        )
                names.append(target)
            check(list(map(len, names)) == [1, 0, 4, 2, 2], (ident, names))
            EXPECTED[ident] = tuple(names[0] + [names[2][i] for i in (0, 2, 1, 3)] + names[3])
            print(
                ident,
                "static",
                name,
                hex(sample),
                "obstacle",
                *[hex(pc) for pc in names[4]],
                flush=True,
            )
            vm = MachMachine(m)
            mac_imports(vm)
            (integer,) = m.names["rand::random::<usize>"] & {
                target for pc, target in direct_calls(m, methods[2])
            }
            yield ident, vm, (*methods, integer, 0, thread)


def guest(key, vm, methods):
    sample, split, reg, scaled = PIN[key]
    getter = methods[-1]
    index = methods[4]
    arm = key == "android" or key[-1] == "a"
    arg0, arg1, out, pc = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X0, a.UC_ARM64_REG_PC)
        if arm
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RAX, x.UC_X86_REG_RIP)
    )
    rng = vm.alloc(512)
    vm.wr(rng, struct.pack("<QQ", 1, 1))

    def addr(u):
        return u.reg_read(a.UC_ARM64_REG_LR) if arm else vm.rq(u.reg_read(x.UC_X86_REG_RSP))

    def leave(u):
        r = addr(u)
        if not arm:
            u.reg_write(x.UC_X86_REG_RSP, u.reg_read(x.UC_X86_REG_RSP) + 8)
        u.reg_write(pc, r)

    def observe(u, p, *_):
        nonlocal mode, words, zlist, trail
        if p == getter:
            check(vm.rq(rng) == 1, (key, "missing release", trail))
            vm.wq(rng, 2)
            vm.wq(rng + 0x110, 0)
            vm.wr(rng + 0x10, struct.pack("<Q", words.pop(0)) + bytes(248))
            trail.append(("open", addr(u)))
            u.reg_write(out, rng)
            leave(u)
        elif p == index:
            u.reg_write(out, 0)
            leave(u)
        elif p == sample:
            if key == "old":
                arg = (u.reg_read(INTEL) & M, u.reg_read(x.UC_X86_REG_XMM1) & M)
                check(
                    arg == tuple(map(bits, PAIR[ids[len(seen)]])),
                    (key, mode, "arguments", arg),
                )
            else:
                check(
                    vm.rq(u.reg_read(arg1)) == rng and vm.rq(rng) == 2,
                    (key, "rng", trail),
                )
            site = addr(u) - (4 if arm else 5)
            expected = EXPECTED[key][ids[len(seen)]]
            if expected is None and key == "player":
                found = list(EXPECTED[key])
                found[ids[len(seen)]] = expected = site
                EXPECTED[key] = tuple(found)
            check(expected == site, (key, "site", hex(site), hex(expected)))
            if scaled:
                args = struct.unpack("<QQ", vm.rd(u.reg_read(arg0), 16))
                check(
                    args == tuple(map(bits, PAIR[ids[len(seen)]])),
                    (key, hex(site), "parameters", args),
                )
            trail.append(("sample", site))
            seen.append(site)
        elif p == split:
            if key == "old":
                zslot = u.reg_read(x.UC_X86_REG_RSP) + 0x20
                check(vm.rq(zslot) == 0, "want previous +0")
                vm.wq(zslot, zlist.pop(0))
                trail.append(("z", p))
                return
            check(
                u.reg_read(reg) & M == 0,
                (key, "want natural +0", hex(p), hex(u.reg_read(reg) & M)),
            )
            trail.append(("z", p))
            u.reg_write(reg, zlist.pop(0))

    def count(u, access, p, size, value, *_):
        if p == rng and size == 8:
            trail.append(("release", u.reg_read(pc)))
            check(value == 1, (key, "rc", value))

    def write(u, access, p, size, value, *_):
        if size == 8:
            trail.append((p, u.reg_read(pc)))

    for p in (getter, index, sample, split):
        vm.uc.hook_add(UC_HOOK_CODE, observe, begin=p, end=p)
    vm.uc.hook_add(UC_HOOK_MEM_WRITE, count, begin=rng, end=rng)
    vec, rv, data = vm.alloc(24), vm.alloc(24), vm.alloc(128)
    vm.uc.hook_add(UC_HOOK_MEM_WRITE, write)
    cword = N + 1
    summary = []
    for label, raw in [("zero", 0), ("negative", N), ("finite", bits(-0.25))]:
        for mode, tok, ids, plan in [
            ("adjust", None, [0], [0, cword]),
            ("x", 0, [1], [cword, 0]),
            ("y", 1, [2], [cword, 0]),
            ("scale", 17, [3], [0, cword]),
            ("replace", 17, [4], [1 << 31, cword]),
            ("region", None, [5, 6], [cword, 0, cword]),
        ]:
            words, trail, seen = plan[:], [], []
            zlist = ([bits(-1.75)] if mode == "region" else []) + [raw]
            vm.wr(data, struct.pack("<QQ", tok or 0, bits(3.0)) + bytes(112))
            vm.wr(vec, struct.pack("<QQQ", 8, data, int(tok is not None)))
            vm.wr(rv, bytes(24))
            if mode == "adjust":
                fn = methods[0]
                args = [rv, 0, vec]
            elif mode == "region":
                fn = methods[3]
                args = [rv, 0]
            else:
                fn = methods[2]
                args = [rv, vec]
            try:
                vm.invoke(fn, *args)
            except BaseException:
                print(key, mode, "exception pc", hex(vm.uc.reg_read(pc)), "history", trail)
                raise
            cap, ptr, n = struct.unpack("<QQQ", vm.rd(rv, 24))
            check(n in (1, 3) and cap >= n, (key, mode, "vector", cap, n))
            # The first constant inserted before X/Y stays in slot 0 until
            # the operator is inserted later. Region uses a newly allocated slot.
            trail = [
                ("payload" if k == ptr + 8 else k, v) for k, v in trail if isinstance(k, str) or k == ptr + 8
            ]
            vals = [struct.unpack("<QQ", vm.rd(ptr + i * 16, 16)) for i in range(n)]
            tags = [t for t, _ in vals]
            const = [v for t, v in vals if t == 17]
            check(tags == ([3, 17, tok] if tok in [0, 1] else [17]), (key, mode, tags))
            arg = struct.unpack("<d", struct.pack("<Q", raw))[0]
            expected = bits(3.0 * (1.0 + arg)) if mode == "scale" else bits(0.0 + 10.2 * arg)
            if key == "old" and label == "negative" and mode != "scale":
                expected = N
            check(const == [expected], (key, mode, label, "got", const, "want", expected))
            check(
                not words and not zlist and len(seen) == len(ids) and vm.rq(rng) == 1,
                (key, mode, seen, trail),
            )
            events = [tag for tag, addr in trail]
            check(
                events.count("open") == len(plan) == events.count("release"),
                (key, mode, "open/close", events),
            )
            check(
                events.count("sample") == len(ids) == events.count("z"),
                (key, mode, "normal", events),
            )
            stamp = len(events) - 1 - events[::-1].index("z")
            first = events.index("payload", stamp)
            if key == "old":
                check(events[stamp - 1] == "release", (key, mode, "release last", events))
                check(stamp < first, (key, mode, events))
            else:
                last = events.index("release", stamp)
                check(
                    (last < first) == (mode in ("adjust", "region")),
                    (key, mode, "write order", events),
                )
            if label == "negative":
                summary.append((mode, seen, const[0], trail))
                print(
                    key,
                    mode,
                    " ".join(k + "@" + hex(v) for k, v in trail),
                    f"const={const[0]:016x}",
                    flush=True,
                )
    check(len(summary) == 6, key)
    return 18


def previous(path):
    from player_machine import Machine

    vm = Machine(path)
    check(
        hashlib.sha256(path.read_bytes()).hexdigest()
        == "75fc51b26c3d4cbcad21bbb3959a1223521a74ddbb4362d39f25d46e18eaad06",
        "unrecognized previous player",
    )
    vm.wq = lambda p, v: vm.wr(p, struct.pack("<Q", v))
    PIN["old"] = (0x4512A0, 0x4514B0, 0, False)
    EXPECTED["old"] = (
        0x44F3D5,
        0x44F9B5,
        0x44F9B5,
        0x44FC18,
        0x44FC41,
        0x44FE25,
        0x44FF66,
    )
    return guest("old", vm, (0x44F260, 0, 0x44F800, 0x44FE00, 0x43E3D0, 0, 0x870FD0))


def player(path):
    """Optional new candidate. Refuse unverified call shapes or merged branches."""
    from capstone import CS_ARCH_X86, CS_MODE_64, Cs
    from player_machine import Machine

    vm = Machine(path)
    vm.wq = lambda p, v: vm.wr(p, struct.pack("<Q", v))
    md = Cs(CS_ARCH_X86, CS_MODE_64)

    def body(pc):
        end = min(address for address, name in vm.symbols if address > pc)
        return list(md.disasm(vm.rd(pc, end - pc), pc))

    def unique(fn):
        (v,) = {pc for pc, name in vm.symbols if fn(name)}
        return v

    methods = [
        unique(
            lambda n, s=s: n
            in (
                "gw2_rebuild::math_function::FunctionRandomizer::" + s,
                "<gw2_rebuild::math_function::FunctionRandomizer>::" + s,
            )
        )
        for s in ARGS
    ]
    # Legacy name mangling can give random::<u32> and random::<usize>
    # the same name. The index draw is the first call in fine tuning.
    calls = [u for u in body(methods[2]) if u.mnemonic == "call"]
    index = int(calls[0].op_str, 16)
    check(
        any(pc == index and name in ("rand::random", "rand::random::<usize>") for pc, name in vm.symbols),
        ("index draw", hex(index)),
    )
    thread = vm.one(TS)
    check(
        not any(n == "gw2_rebuild::math_function::normal" for _, n in vm.symbols),
        "previous normal helper",
    )
    # The same player source can leave either the distribution or only
    # its standard normal helper out of line. Probe z before the affine.
    ((sample, name),) = {
        (pc, n)
        for pc, n in vm.symbols
        if n.startswith(("<rand_distr::normal::Normal<", "<rand_distr::normal::StandardNormal "))
        and "Distribution<f64>" in n
        and ">::sample" in n
    }
    code = body(sample)
    scaled = name.startswith("<rand_distr::normal::Normal<")
    if scaled:
        (split,) = [
            u.address
            for u, v in zip(code, code[1:])
            if (u.mnemonic, u.op_str, v.mnemonic, v.op_str)
            == ("mulsd", "xmm0, qword ptr [rax + 8]", "addsd", "xmm0, qword ptr [rax]")
        ]
    else:
        (split,) = [u.address for u in code if u.mnemonic == "ret"]
    print(path, name, hex(sample), "z", hex(split))
    sites = []
    for method in methods:
        cs = [i.address for i in body(method) if i.mnemonic == "call" and i.op_str == hex(sample)]
        sites.append(cs)
    check(list(map(len, sites)) == [1, 0, 4, 2], ("player calls", sites))
    # Assign the four fine-tuning edges by the controlled input paths.
    EXPECTED["player"] = tuple(sites[0] + [None] * 4 + sites[3])
    PIN["player"] = (sample, split, INTEL, scaled)
    total = guest("player", vm, (*methods, index, 0, thread))
    check(
        set(EXPECTED["player"][1:5]) == set(sites[2]),
        ("fine sites", EXPECTED["player"], sites),
    )
    return total


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("run with Python assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    n = 0
    for k, v, s in mirrors():
        n += guest(k, v, s)
    check(n == 180, n)
    print("passed", n)
    if args.previous:
        print("previous control", previous(args.previous))
    for path in args.player:
        print("player", player(path))
