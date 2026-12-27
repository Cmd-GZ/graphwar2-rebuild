#!/usr/bin/env python3
"""C-27: static call order in the supplied Linux 2.0.60 ELF.

Inspect rel32 and relocated RIP-relative call/jmp sites. Within one FDE,
calls fall through, both conditional edges are possible and unwinding is
excluded. This does not prove roster completeness or callback liveness.
"""
import argparse
from functools import cache
from pathlib import Path


START, SETUP, NEW, CHANGE = 0x46F690, 0x474490, 0x4739C0, 0x473E50
ADD, REMOVE, QUEUE, PROCESS = 0x3C17D0, 0x3C1980, 0x3D3530, 0x3D3630
PLAYER, COLLECT, GENERATE = 0x46A490, 0x3BF230, 0x466D20
BOTS = {5, 9, 11, 14, 15, 18, 19, 20}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def ordered(code, entry, *steps):
    """Every path reaching the last site must first visit the others in order."""
    pending, seen, reached = [(entry, 0)], set(), False
    while pending:
        pc, n = pending.pop()
        if (pc, n) in seen:
            continue
        seen.add((pc, n))
        size, op, arg = code[pc]
        if pc == steps[-1]:
            require(n == len(steps) - 1, f"{entry:#x} -> {pc:#x} bypasses {steps[n]:#x}")
            reached = True
            continue
        if pc == steps[n]:
            n += 1
        if op.startswith("j"):
            require(arg.startswith("0x"), f"indirect jump at {pc:#x}")
            dst = int(arg, 16)
            if dst in code:  # Ignore tail exits to other functions.
                pending.append((dst, n))
        if op not in ("jmp", "ret", "int3", "ud2") and pc + size in code:
            pending.append((pc + size, n))
    require(reached, f"{steps[-1]:#x} unreachable from {entry:#x}")


def verify(elf):
    from campaign_params import ARM, DRIVER_SITE
    from node_query_sites import edges

    text = elf.secs[".text"]
    base = text["addr"]
    targets = {START, SETUP, NEW, CHANGE, ADD, REMOVE, PROCESS, PLAYER, COLLECT,
               GENERATE, 0x499740, 0x3C2530}
    calls = {}
    for e in edges(elf.rd(base, text["size"]), base, elf.fde_lo, targets, elf.rel):
        require(elf.fde_of(e.site)[0] == e.owner, f"caller FDE at {e.site:#x}")
        calls[e.site] = e.target

    @cache
    def body(owner):
        lo, hi = elf.fde_of(owner)
        code = {pc: (sz, op, arg) for pc, sz, op, arg in
                elf.md.disasm_lite(elf.rd(lo, hi - lo), lo)}
        require(sum(i[0] for i in code.values()) == hi - lo, f"partial FDE at {lo:#x}")
        return code

    def order(entry, *steps):
        ordered(body(elf.fde_of(entry)[0]), entry, *steps)

    def instruction(pc, op, arg):
        found = body(elf.fde_of(pc)[0]).get(pc, (0, "missing", ""))[1:]
        require(found == (op, arg), f"{pc:#x}: expected {op} {arg}, got {found}")

    def incoming(target, expected):
        actual = {pc for pc, t in calls.items() if t == target}
        require(actual == expected, f"{target:#x} call/jmp difference: "
                f"{[hex(p) for p in sorted(actual ^ expected)]}")

    def got(pc, slot, target):
        require(elf.rel.get(slot) == target and elf.rd(pc, 6) ==
                b"\xff\x15" + (slot - pc - 6).to_bytes(4, "little", signed=True),
                f"{pc:#x} expected call via {slot:#x} -> {target:#x}")

    incoming(0x3C2530, {0x3C30C1, 0x3E2D35})
    for pc in (0x3C30C1, 0x3E2D35):
        got(pc, 0x9BAC98, 0x3C2530)
    incoming(SETUP, {0x3DFC30, 0x473E22})
    instruction(0x3DFC1B, "cmp", "byte ptr [r15 + 0x138], 1")
    instruction(0x3DFC30, "call", hex(SETUP))
    instruction(0x473E22, "jmp", hex(SETUP))
    instruction(0x474797, "cmp", "qword ptr [rax + 0xa0], 0")
    instruction(0x47479F, "jne", "0x4748bd")
    order(SETUP, 0x474797, 0x4747A5, 0x474856, 0x474881)
    require(calls[0x474856] == GENERATE, "ordinary generator")
    incoming(0x499740, {0x452419})
    incoming(CHANGE, {0x3DF728})
    incoming(REMOVE, {0x3C1F52, 0x3E2D9C})

    # Rejection may return before the player table is touched. From insertion
    # onward the same EBX player ID goes to add_to_team before normal return.
    for fn, ret in ((NEW, 0x473BBA), (ADD, 0x3C18B2)):
        require([p for p, (_, op, _) in body(fn).items() if op == "ret"] == [ret],
                f"{fn:#x} expected one return at {ret:#x}")
    for pc, target in ((0x473A67, 0x442330), (0x473AE0, 0x3C1B40),
                       (0x473B0C, ADD), (0x473B4C, 0x464D10), (0x3C1832, 0x43F9B0),
                       (0x4552A1, 0x486BC0), (0x3C19F9, 0x486890)):
        instruction(pc, "call", hex(target))
    for pc in (0x473A63, 0x473B08):
        instruction(pc, "mov", "esi, ebx")
    instruction(0x473B05, "movzx", "ebp, al")
    instruction(0x473B0A, "mov", "edx, ebp")
    instruction(0x3C17E1, "mov", "r15d, esi")
    instruction(0x3C182F, "mov", "esi, r15d")
    for pc in (0x473A9E, 0x3C1878, 0x3C1A3C):
        got(pc, 0x9BAC80, QUEUE)
    order(NEW, 0x4739CE, 0x473A34, 0x473A63, 0x473A67)
    order(0x473A67, 0x473A9E, 0x473AE0, 0x473B05, 0x473B08, 0x473B0A, 0x473B0C, 0x473B4C, 0x473BBA)
    order(ADD, 0x3C17E1, 0x3C182F, 0x3C1832, 0x3C1878, 0x3C18B2)
    order(REMOVE, 0x3C19F9, 0x3C1A3C)
    require(not any(t == PROCESS and elf.fde_of(pc)[0] in (NEW, ADD, QUEUE)
                    for pc, t in calls.items()), "direct dispatch during registration")

    # The two removal subscriptions share the event key, not a fixed order.
    for key, table, site, vtable, wrapper, handler in (
        (0x4554CD, 0x4554D4, 0x4554E6, 0x9568F8, 0x4553F0, 0x455250),
        (0x3C207D, 0x3C2084, 0x3C2096, 0x9528E8, 0x3C1F80, 0x3C1F40),
    ):
        got(site, 0x9BAC88, 0x3D38F0)
        loads = {i.address: elf.rip_target(i) for i in elf.disasm_fde(site) if i.mnemonic == "lea"}
        require(elf.rd(loads[key], 20) == b"entity_removed_event"
                and loads[table] == vtable and elf.rel[vtable + 32] == wrapper
                and any(i.mnemonic == "lea" and elf.rip_target(i) == handler
                        for i in elf.disasm_fde(wrapper)), f"removal subscription at {site:#x}")
    instruction(0x455277, "mov", "eax, dword ptr [rsi + 8]")
    instruction(0x3C1F4F, "mov", "esi, dword ptr [rsi + 8]")
    instruction(0x3D372D, "call", "qword ptr [rax + 0x20]")
    instruction(0x3D3732, "sub", "r12, 1")
    instruction(0x3D3736, "jb", "0x3d3890")
    instruction(0x3D38A4, "je", "0x3d3770")
    order(0x3D372D, 0x3D3732, 0x3D3736, 0x3D3890, 0x3D38A4, 0x3D37B1)

    starts = {0x474881}
    requests = {0x3DF3E1, 0x3DF824}
    adds = {0x3E343D, 0x46F419, 0x473B0C, 0x473EE8, 0x474002, 0x474BFF}
    require(set(ARM) == set(range(21)), "expected levels 0..20")
    for level, (lo, hi) in sorted(ARM.items()):
        sites = sorted(pc for pc in calls if lo <= pc < hi)
        expected = [PLAYER, COLLECT, PROCESS, ADD, PROCESS, PROCESS]
        if level in BOTS:
            expected += [NEW, PROCESS, ADD, PROCESS, PROCESS]
        expected += [PROCESS, GENERATE, START]
        require([calls[p] for p in sites] == expected and sites[-2] == DRIVER_SITE[level],
                f"level {level} call order at {lo:#x}")
        path = []
        for pc in sites:
            if calls[pc] == ADD:
                if pc == sites[3]:
                    instruction(pc - 2, "xor", "edx, edx")
                    path.append(pc - 2)
                else:
                    instruction(pc - 5, "mov", "edx, 1")
                    path.append(pc - 5)
                adds.add(pc)
            if calls[pc] == NEW:
                requests.add(pc)
            path.append(pc)
        order(lo, *path)
        starts.add(sites[-1])
    require((len(starts), len(requests), len(adds)) == (22, 10, 35), "overlapping campaign sites")
    for pc in starts:
        got(pc, 0x9BBEE0, START)
    incoming(START, starts)
    incoming(NEW, requests)
    incoming(ADD, adds)
    print("Linux 2.0.60 static C-27: GOT control 2, start_game 1 + 21, "
          "new player 2 + 8, team adds 35, removals 2.")
    print("Normal return after insertion visits team assignment. "
          "No guarantee for all rosters or event interleavings.")


def verify_peers():
    """Compare direct call/tail counts only. Keep the path analysis Linux-specific."""
    from collections import Counter
    from hashlib import sha256
    from macos_symbols import Mach, fat_slices, DYLIB, MAC
    from name_bridge import parse_name, demangle
    from naming_android import Elf64, android_names, android_universe
    from node_query_sites import edges
    from v2_task_d12_calls import find_reference_dir
    from v3_gap_b4_crash_reporter import EXPECTED_SHA256
    from windows_pe_check import load_dll, DEFAULT_DLL
    import win_names

    def scan(label, buf, base, starts, symbols, arm=False):
        want = dict(start_game=22, setup_and_start_game=2, request_new_player=10,
                    add_to_team=35, remove_from_team=2)
        methods = {pc: p[2] for pc, name in symbols if (p := parse_name(name)) and not p[3]}
        targets = {pc: n for pc, n in methods.items() if n in want}
        require(Counter(targets.values()) == Counter(want.keys()), f"{label}: symbols {targets}")
        observed, starts_by_caller, requests = Counter(), Counter(), Counter()
        for e in edges(buf, base, starts, targets, arm=arm):
            observed[targets[e.target]] += 1
            caller = methods[e.owner]
            kind = "campaign" if caller.startswith("setup_level") else caller
            if targets[e.target] == "start_game":
                starts_by_caller[kind] += 1
            if targets[e.target] == "request_new_player":
                requests[kind] += 1
        require(observed == want, f"{label}: {observed}")
        require(starts_by_caller == {"campaign": 21, "setup_and_start_game": 1},
              f"{label}: starts {starts_by_caller}")
        require(requests == {"campaign": 8, "handle_client_remote_event": 2},
              f"{label}: requests {requests}")
        print(label, dict(observed), "start_game 1+21, request_new_player 2+8")

    a = Elf64(find_reference_dir() / "steam/android-2.0.60/libgraphwarrust.so")
    require(sha256(a.data).hexdigest() == EXPECTED_SHA256["android_arm64"], "Android SHA-256")
    lengths, sec = android_universe(a), a.by[".text"]
    names = ((k, r["demangled"]) for k, v in android_names(a, lengths).items() for r in v if r["game"])
    scan("Android", a.read(sec["addr"], sec["size"]), sec["addr"], sorted(lengths), names, True)

    pe = win_names.PE(load_dll(DEFAULT_DLL).path)
    sec = pe.sec(".text")
    base = pe.image_base + sec["vaddr"]
    pcs, raw = zip(*((k, n) for k, v in win_names.named_functions(pe, False).items() for n in v))
    scan("Windows", pe.read(base, sec["rawsize"]), base, win_names.function_starts(pe, False),
         zip(pcs, demangle(raw), strict=True))

    slices = fat_slices((MAC / DYLIB).read_bytes())
    require(set(slices) == {"arm64", "x86_64"}, "expected both macOS architectures")
    for arch, data in slices.items():
        arm = arch == "arm64"
        require(sha256(data).hexdigest() == EXPECTED_SHA256["macos_arm64" if arm else "macos_x64"],
              f"macOS {arch} SHA-256")
        mac = Mach(arch, data)
        names = ((k, n) for n, v in mac.names.items() for k in v if n.startswith("<graphwarrust::"))
        scan("macOS " + arch, data[:mac.starts[-1]], 0, mac.starts, names, arm)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--cross", action="store_true", help="also count Android, Windows and both macOS slices")
    parser.add_argument("--so", type=Path, help="override the pinned Linux ELF location")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O or -OO, the edge scanner requires assertions")
    from v2_task_d12_calls import LinuxElf, find_reference_dir
    verify(LinuxElf(args.so or find_reference_dir() / "game/libgraphwarrust.so"))
    if args.cross:
        verify_peers()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"C-27 failed: {type(exc).__name__}: {exc}") from exc
