#!/usr/bin/env python3
"""Check 2.0.60 randomizer call sites and each Linux worker RNG borrow.

Call edges and named reference images are checked independently of the
accounting tables. A Linux player is optional and needs its v0 symbols.
"""

from argparse import ArgumentParser
from collections import Counter
import gc
from pathlib import Path
from subprocess import check_output

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_LITTLE_ENDIAN
from unicorn import UC_HOOK_MEM_WRITE

from bot_score_sites import ANDROID_SHA, elf
from bot_worker_entropy import Case, Original, Player, SI, SP, Symbols, X
from linux_oracle import REF_DIR, SHA256, _require as check
from loc_xrefs import Elf
from macos_symbols import Mach, slices

# Addresses in order: four methods, the index draw, block generation, TLS getter.
METHODS = (
    "adjust_tokens",
    "mutate_function",
    "mutate_fine_tune",
    "create_random_region",
)
RANDOMIZER = "graphwarrust::math_function::FunctionRandomizer"
GEN = (
    "<rand::rngs::adapter::reseeding::ReseedingCore<rand_chacha::chacha::ChaCha12Core, "
    "rand_core::os::OsRng> as rand_core::block::BlockRngCore>::generate"
)
INDEX = "rand::random::<usize>"
THREAD = "rand::rngs::thread::thread_rng"
SITES = {
    "linux": (0x4EE0E0, 0x4EE3A0, 0x4EE720, 0x4EF020, 0x502B20, 0x462550, 0x750180),
    "x86_64": (0x9B650, 0x9B900, 0x9BC80, 0x9C550, 0x86BB0, 0x195DA0, 0x3D1F60),
    "android": (0x447390, 0x4475FC, 0x4478BC, 0x448160, 0x4593B8, 0x480EEC, 0x6C7FF8),
    "arm64": (0xC3158, 0xC33D4, 0xC3680, 0xC3EF0, 0xB2AC0, 0xFAA20, 0x358004),
}
# Read the incoming vector length and mode. Only mutate_function loads a
# byte through a pointer. These register shapes need not be unique Rust types.
PINS = {
    "linux": {
        0x4EE0F1: "mov r13, qword ptr [rdx + 0x10]",
        0x4EE152: "and sil, 1",
        0x4EE3AF: "mov r14, rdx",
        0x4EE3B2: "mov r12, rsi",
        0x4EE45E: "movzx ebp, byte ptr [r12]",
        0x4EE734: "mov rax, qword ptr [rsi + 0x10]",
        0x4EF02E: "mov ebp, esi",
        0x502B49: "lea rcx, [rax + 2]",
        0x502B54: "mov rbx, qword ptr [r15 + rax*4 + 0x10]",
        0x502B5D: "dec qword ptr [rax]",
    },
    "x86_64": {
        0x9B664: "mov r13, qword ptr [rdx + 0x10]",
        0x9B6D1: "and sil, 1",
        0x9B914: "mov r14, rdx",
        0x9B917: "mov r15, rsi",
        0x9B9D0: "movzx r14d, byte ptr [r15]",
        0x9BC98: "mov rax, qword ptr [rsi + 0x10]",
        0x9C561: "mov r14d, esi",
    },
    "arm64": {
        0xC3188: "ldr x8, [x2, #0x10]",
        0xC31E0: "and x24, x1, #1",
        0xC33EC: "mov x20, x1",
        0xC33F0: "mov x22, x0",
        0xC3464: "ldrb w20, [x22]",
        0xC36A4: "ldr x9, [x1, #0x10]",
        0xC3F14: "mov x20, x1",
    },
    "android": {
        0x4473B4: "ldr x8, [x2, #0x10]",
        0x447428: "and x24, x1, #1",
        0x447614: "mov x20, x1",
        0x447618: "mov x22, x0",
        0x447684: "ldrb w20, [x22]",
        0x4478D8: "ldr x9, [x1, #0x10]",
        0x448184: "mov w20, w1",
    },
}


def images():
    linux = REF_DIR / "upstream/libgraphwarrust.so"
    ls = SITES["linux"]
    rel = Elf(linux).relative_relocs()
    check(rel[0x9BAC98] == 0x3C2530 and rel[0x9BB290] == ls[-1], "GOT control")
    check(b"rand-0.8.5/src/rngs/thread.rs" in linux.read_bytes(), "thread RNG version")
    yield (
        "linux",
        rel,
        list(elf(linux, SHA256, ls[:5], (0x2B3, 0x372, 0x900, 0x370, 0x16C))),
    )
    android = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
    table = set()
    for line in check_output(
        ["nm", "-nC", "--defined-only", android], text=True
    ).splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1] in "tT":
            table.add((int(parts[0], 16), parts[2]))
    names = [RANDOMIZER + "::" + method for method in METHODS] + [
        "rand::random",
        "<rand::rngs::adapter::reseeding::ReseedingCore<R,Rsdr> as rand_core::block::BlockRngCore>::generate",
        THREAD,
    ]
    for key in zip(SITES["android"], names, strict=True):
        check(key in table, ("android", key))
    yield (
        "android",
        {},
        list(
            elf(android, ANDROID_SHA, SITES["android"][:5], (620, 704, 2212, 784, 272))
        ),
    )
    for arch, data in slices().items():
        m = Mach(arch, data, extra_crates=(b"rand",))
        names = ["<" + RANDOMIZER + ">::" + method for method in METHODS] + [
            INDEX,
            GEN,
            THREAD,
        ]
        for symbol, pc in zip(names, SITES[arch], strict=True):
            matches = {pc, 0x7F79C} if arch == "arm64" and symbol == INDEX else {pc}
            check(m.names.get(symbol) == matches, (arch, "named methods", symbol))
        yield arch, {}, [m.span(a) for a in SITES[arch][:5]]


def verify(name, rel, code):
    cs = (
        Cs(CS_ARCH_X86, CS_MODE_64)
        if name in {"linux", "x86_64"}
        else Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    )
    calls, instructions = {}, {}
    adjust, mutate, fine, region, index, generator, getter = SITES[name]
    for pc, data in zip(SITES[name][:5], code, strict=True):
        calls[pc] = {}
        for ip, size, op, arg in cs.disasm_lite(data, pc):
            instructions[ip] = f"{op} {arg}"
            if op not in {"call", "bl"}:
                continue
            if arg.lstrip("#").startswith("0x"):
                calls[pc][ip] = int(arg.lstrip("#"), 16)
            elif arg.startswith("qword ptr [rip + "):
                slot = ip + size + int(arg.split(" + ")[1][:-1], 16)
                calls[pc][ip] = rel.get(slot)
    for ip, text in PINS[name].items():
        check(instructions.get(ip) == text, (name, hex(ip), text, instructions.get(ip)))

    def sites(fn, to):
        return [ip for ip, target in calls[fn].items() if target == to]

    if name == "linux":
        # The two loops hoist the TLS getter from the same GOT slot.
        for fn, pc, register, sites_ in (
            (adjust, 0x4EE16E, "rbp", (0x4EE1AB, 0x4EE25A)),
            (region, 0x4EF0D4, "r15", (0x4EF11C, 0x4EF1C7)),
        ):
            disp = 0x9BB290 - pc - 7
            check(
                instructions[pc] == f"mov {register}, qword ptr [rip + {disp:#x}]",
                "TLS slot",
            )
            for ip in sites_:
                check(instructions[ip] == f"call {register}", "loop TLS getter")
                calls[fn][ip] = rel[0x9BB290]
    tls = tuple(len(sites(a, getter)) for a in SITES[name][:5])
    check(tls == (2, 1, 9, 3, 1), (name, "thread_rng", tls))
    for target in (region, fine, adjust):
        check(len(sites(mutate, target)) == 1, (name, "mutate", hex(target)))
    check(
        len(sites(mutate, index)) == 2 and len(sites(fine, index)) == 1, (name, "index")
    )
    n = 3 if name in {"linux", "x86_64"} else 5
    check(len(sites(fine, generator)) == n, (name, "refill", sites(fine, generator)))
    cuts = sites(mutate, index) + sites(fine, index)
    if name == "linux":
        check(cuts == [0x4EE4EE, 0x4EE4F6, 0x4EE7E3], "index PCs")
        check(sites(index, getter) == [0x502B28], "index TLS")
        check(sites(fine, generator) == [0x4EEB53, 0x4EECBB, 0x4EEDB3], "refill PCs")
    return [hex(pc) for pc in cuts], tls


# The only external inputs are the existing bot worker testbed, the caller's
# mode, a previous formula, the clock plan and entropy. Do not stub thread_rng.
CASES = (
    (Case("normal", 0, 2, slots=3, per=5), (178, 239, 22)),
    (Case("fine", 0, 2, slots=1, per=2, parent=X), (5, 7, 1)),
    (Case("splice", 0, 2, slots=1, per=2, parent=X, seed=b"\x04" * 32), (17, 22, 2)),
    (Case("retries", 1, 2, slots=10, seed=b"\x03" * 32), (199, 264, 10)),
)


class Trace:
    def observe(self):
        super().observe()
        self.opens, self.releases, self.holds = [], [], []
        self.methods = []
        if not self.sym:
            for addr in SITES["linux"][:5]:
                self.trace(addr, self.method)

    def method(self, uc, pc):
        ret = self.rq(uc.reg_read(SP))
        mode = uc.reg_read(SI)
        if pc == 0x4EE3A0:
            mode = self.rd(mode, 1)[0]
        if pc in (0x4EE3A0, 0x4EF020, 0x4EE0E0):
            check(mode & 255 == self.case.mode, ("mode", hex(pc), mode))
        self.methods.append((pc, ret))

    def cursor(self):
        return (self.rq(self.worker_rng + 0x140) - 4) * 16 + self.rq(
            self.worker_rng + 0x110
        )

    def rng_enter(self, uc, pc):
        super().rng_enter(uc, pc)
        if self.running and self.worker_rng:
            check(self.rq(self.worker_rng) == 1, "previous handle is live")

    def rng_return(self, uc, pc):
        super().rng_return(uc, pc)
        if self.running:
            ptr = self.worker_rng
            if self.lookups == 1:
                uc.hook_add(UC_HOOK_MEM_WRITE, self.changed, begin=ptr, end=ptr)
            check(
                self.rq(ptr) == 2, "getter did not return the second strong reference"
            )
            self.opens.append((self.cursor(), self.rq(uc.reg_read(SP))))

    def changed(self, uc, kind, addr, size, value, _):
        if self.running:
            self.holds.append((size, value))
            if value == 1:
                self.releases.append(self.cursor())


class Reference(Trace, Original):
    pass


class Current(Trace, Player):
    pass


def verify_trace(guest, case, row, target):
    n, words, indices = target
    check((row["lookups"], row["words"]) == (n, words), (case.name, "draw totals"))
    check(guest.holds == [(8, 1), (8, 2)] * (n - 1) + [(8, 1)], "worker Rc transitions")
    starts = [v for v, _ in guest.opens]
    check(
        starts == [0] + guest.releases[:-1] and guest.releases[-1] == words,
        "cursor boundaries",
    )
    draws = tuple(b - a for a, b in zip(starts, guest.releases, strict=True))
    check(all(w in (1, 2, 4, 6) for w in draws), "unexpected handle width")
    if not guest.sym:
        methods = [pc for pc, _ in guest.methods]
        check(methods.count(0x502B20) == indices, "index count")
        loc = [i for i, (_, ret) in enumerate(guest.opens) if ret == 0x502B2E]
        check(len(loc) == indices and all(draws[i] == 2 for i in loc), "index width")
        if case.name == "fine":
            check(methods == [0x4EE3A0, 0x4EE720, 0x502B20], "fine path")
        if case.name == "splice":
            check(
                methods == [0x4EE3A0, 0x4EF020, 0x502B20, 0x502B20, 0x4EE0E0],
                "splice path",
            )
        if case.name == "retries":
            check(Counter(draws) == {1: 142, 2: 54, 4: 2, 6: 1}, "normal retry")
    return (draws, row["scores"], row["population"], row["posted"])


def trial(symbols=None):
    rows = []
    for case, target in CASES:
        guest = Current(symbols) if symbols else Reference()
        result = guest.run(case)
        rows.append(verify_trace(guest, case, result, target))
        print(case.name, "words per handle", dict(sorted(Counter(rows[-1][0]).items())))
        del guest
        gc.collect()
    return rows


def player_names(symbols, previous):
    prefix = "<gw2_rebuild::math_function::FunctionRandomizer>::"
    names = sorted(
        name[len(prefix) :] for _, name in symbols if name.startswith(prefix)
    )
    typed = "::<gw2_rebuild::graphwar_function_evolutionator::Words>"
    check(names, "missing randomizer symbols")
    if previous:
        check(
            {
                "adjust_tokens" + typed,
                "mutate_fine_tune" + typed,
                "create_random_region" + typed,
            }
            <= set(names),
            "expected previous Words instances",
        )
    else:
        check(not any(typed in n for n in names), ("remaining Words instances", names))
        required = {
            "adjust_tokens",
            "create_random_region",
            "mutate_fine_tune",
            "mutate_function",
        }
        check(
            all(names.count(n) == 1 for n in required), ("incomplete randomizer", names)
        )
    return names


def reject(action, text):
    try:
        action()
    except (AssertionError, ValueError) as error:
        if text not in str(error):
            raise
        print("rejected", text)
        return
    raise AssertionError(("unexpected success", text))


def controls():
    reject(lambda: player_names([], False), "missing randomizer")
    prefix = "<gw2_rebuild::math_function::FunctionRandomizer>::"
    reject(
        lambda: player_names([(1, prefix + "adjust_tokens")], False),
        "incomplete randomizer",
    )
    for arch, rel, code in images():
        verify(arch, rel, code)
        if arch == "linux":
            modified = {**rel, 0x9BB290: 0x750170}
            reject(lambda: verify(arch, modified, code), "thread_rng")
        for i, (ip, label) in enumerate(
            zip(
                (
                    {
                        "linux": 0x4EE4EE,
                        "x86_64": 0x9BA77,
                        "arm64": 0xC34D8,
                        "android": 0x447714,
                    }[arch],
                    {
                        "linux": 0x4EEB53,
                        "x86_64": 0x9BC80,
                        "arm64": 0xC3680,
                        "android": 0x4478BC,
                    }[arch],
                ),
                ("index", "refill" if arch == "linux" else "fine"),
                strict=True,
            ),
            start=1,
        ):
            changed = list(code)
            addr = SITES[arch][i]
            if label == "fine":
                # Alter a load of the vector length for a named architecture.
                ip = {"x86_64": 0x9BC98, "arm64": 0xC36A4, "android": 0x4478D8}[arch]
                label = hex(ip)
            buf = bytearray(changed[i])
            offset = ip - addr + (1 if arch in ("linux", "x86_64") else 0)
            buf[offset] ^= 4
            changed[i] = bytes(buf)
            reject(lambda: verify(arch, rel, changed), label)
    for case, target in CASES:
        vm = Reference()
        row = vm.run(case)
        verify_trace(vm, case, row, target)
        saved = vm.holds[0]
        vm.holds[0] = (8, 2)
        reject(lambda: verify_trace(vm, case, row, target), "worker Rc transitions")
        vm.holds[0] = saved
        vm.releases[0] += 1
        reject(lambda: verify_trace(vm, case, row, target), "cursor boundaries")
        vm.releases[0] -= 1
        ix = next(i for i, (_, pc) in enumerate(vm.opens) if pc == 0x502B2E)
        vm.opens[ix] = (vm.opens[ix][0], 0x502B2F)
        reject(lambda: verify_trace(vm, case, row, target), "index width")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to keep worker assertions enabled")
    if args.negative:
        controls()
    checked = set()
    for name, rel, code in images():
        print(name, *verify(name, rel, code))
        checked.add(name)
    check(checked == SITES.keys(), "missing image")
    reference = trial()
    for previous, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            symbols = Symbols(path)
            print(symbols.sha, player_names(symbols.symbols, previous))
            if args.negative:
                msg = "remaining Words" if previous else "expected previous Words"
                reject(lambda: player_names(symbols.symbols, not previous), msg)
            check(
                trial(symbols) == reference,
                "worker draw widths, scores, population or commands",
            )
    print(
        "Compared",
        len(args.previous),
        "previous and",
        len(args.player),
        "current Linux libraries",
    )


if __name__ == "__main__":
    main()
