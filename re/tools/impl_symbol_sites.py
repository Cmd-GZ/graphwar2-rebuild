#!/usr/bin/env python3
"""Audit T136 method families from the supplied 2.0.60 images, independently of impl_audit.

This checks family names, not type arguments or Linux method identity. The
button paths have a second test: follow direct calls and x86 RIP slots in
each image, with the local port lookup as a positive control.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re
import subprocess

import capstone as cs

from crossarch_emu import SO_ANDROID
from linux_oracle import LinuxOracle
from macos_symbols import images, render, TABLE
from module_container_oracle import AndroidOracle, ANDROID
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
BUTTON = "graphwar_root_node::GraphwarRootNode::process_button_pressed"
PORT = "graphwar_game_server::GraphwarGameServer::get_server_port"
START = "graphwar_backend::GraphwarBackend::start_server"
CONFLICTS = ("0x515590", "0x4c1ae0", "0x5159a0")
# Windows uses the preferred image base here.
PORT_SITES = {
    "Linux": 0x5155AD, "Android": 0x40786C, "Windows": 0x18012F7CB,
    "x86_64": 0x311E1, "arm64": 0x14964C,
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def rows(name):
    for row in (FIXTURES / f"{name}.tsv").read_text(encoding="utf-8").splitlines():
        if row and not row.startswith("#"):
            yield row.split("\t")


def names(path, expected):
    require(sha256(Path(path).read_bytes()).hexdigest() == expected, path)
    out = defaultdict(set)
    text = subprocess.check_output(["nm", "-C", "-n", "--defined-only", str(path)], text=True)
    for line in text.splitlines():
        m = re.fullmatch(r"([0-9a-f]+) [tT] graphwarrust::(\w+::\w+::\w+)", line)
        if m:
            out[m[2]].add(int(m[1], 16))
    return out


def apple_methods(image):
    out = defaultdict(set)
    for name, addresses in image.names.items():
        m = re.fullmatch(r"<graphwarrust::(\w+::\w+)>::(\w+)(?:::<.+>)?", name)
        if m:
            out[f"{m[1]}::{m[2]}"].update(addresses)
    return out


def check_pins(arm, methods):
    pin_rows = list(rows("impl_mismatch"))
    pins = {r[0]: r for r in pin_rows}
    require(len(pins) == len(pin_rows), "duplicate Linux pin")
    cov = {r[0]: r for r in rows("function_coverage") if r[6] == "F1" and r[8] == "addr"}
    c08 = {r[1]: r for r in rows("c08_adjudications") if r[1] in pins}
    require(pins.keys() == cov.keys() and len(pins) == 58, "S-A scope")
    require(pins.keys() - c08.keys() == {"0x438880", "0x444fd0"}, "unnamed sites")
    require({k for k, r in c08.items() if r[7] == "fp"} == {"0x4ebbe0", "0x519840"}, "C-08 corrections")
    require("get_server_port(0x5155ad->0x44f2b0)" in c08["0x515590"][16], "C-08 local call")
    require("no direct get_server_port call" in c08["0x5159a0"][16], "C-08 remote path")
    families = Counter()
    hits = set()
    for pc, row in pins.items():
        key = cov[pc][1]
        if pc not in c08:
            require(key == row[1] == row[9] == row[10] == row[21] == row[22] == row[23] == "—", pc)
            continue
        require(key == c08[pc][8].split("::<", 1)[0] and cov[pc][2].startswith("hyb:"), pc)
        require(f"{row[21]}::{row[1]}" == key and row[9:11] == ["ok", "弱(推断名)"], pc)
        require(arm[key] and row[22] == ",".join(map(hex, sorted(arm[key]))), pc)
        hits.update(arm[key])
        families[key] += 1
        loc = Path(row[11]).stem
        conflict = pc in CONFLICTS
        require(loc == row[4] and (loc != row[21]) == (row[13] == "CONFLICT") == conflict, pc)
        require(bool(arm.get(f"{loc}::{row[1]}")) != conflict, pc)
        require(row[23] == ("type-other-module" if conflict else "ok"), pc)
    require(len(families) == 15 and len(hits) == 59, "unexpected Android symbol count")
    joins = [(r[5], r[0], r[4], r[6]) for r in rows("windows_name_to_addr") if r[5] in pins]
    require(joins == [("0x515590", "0x18012f7b0", "集合锚", "2/2")], joins)
    print("Windows Location joins:", joins)
    print("method family, Linux pins, Android, Windows, macOS Intel, macOS ARM")
    for key, n in sorted(families.items()):
        print(key, n, *(len(m.get(key, ())) for m in methods))
    counts = [(sum(bool(m.get(k)) for k in families), sum(n for k, n in families.items() if m.get(k))) for m in methods]
    require(counts == [(15, 56), (15, 56), (13, 54), (14, 55)], counts)
    print("families and Linux rows with a matching name:", counts)
    return [BUTTON, *(cov[pc][1] for pc in CONFLICTS), PORT, START]


def calls(start, code, arm, vm, targets):
    if start == 0x11C570:
        # Intel Mach-O has a jump table before the next LC_FUNCTION_STARTS entry.
        offset = 0x11C780 - start
        require(code[offset:offset + 16].hex() == "488d0d85430000486304814801c8ffe0", "dispatch")
        stop = offset + 7 + int.from_bytes(code[offset + 3:offset + 7], "little", signed=True)
        require(start + stop == 0x120B0C and len(code) >= stop + 19 * 4, "switch table")
        for pos in range(stop, stop + 19 * 4, 4):
            require(0 <= stop + int.from_bytes(code[pos:pos + 4], "little", signed=True) < stop, pos)
        code = code[:stop]
    decoder = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    decoder.detail = True
    found = []
    end = start
    for ins in decoder.disasm(code, start):
        end = ins.address + ins.size
        if ins.mnemonic not in ("call", "bl"):
            continue
        op = ins.operands[0]
        slot = 0
        if op.type == cs.CS_OP_IMM:
            dst = op.imm
        elif vm and not arm and op.type == cs.CS_OP_MEM and op.mem.base == cs.x86.X86_REG_RIP:
            slot = end + op.mem.disp
            dst = vm.rq(slot)
        else:
            continue
        if dst in targets:
            found.append((ins.address, slot, dst))
    require(code and end == start + len(code), hex(end))
    return found


def one(sites):
    require(len(sites) == 1, sites)
    return next(iter(sites))


def review(label, sites, arm, reader, vm=None):
    root, local, clear, remote, port, start = sites
    require(len(set(sites)) == len(sites), sites)
    chain = calls(root, reader(root), arm, vm, (local, clear, remote))
    require([dst for pc, slot, dst in chain] == [local, clear, remote, local], (label, chain))
    if label == "Linux":
        require([slot for pc, slot, dst in chain] == [0x9BAA90, 0, 0x9BAAB0, 0x9BAA90], chain)
    edge = calls(local, reader(local), arm, vm, (port, start))
    require(edge == [(PORT_SITES[label], 0, port)], (label, edge))
    require(not calls(remote, reader(remote), arm, vm, (port, start)), label)
    print(label, "button:", *(hex(pc) for pc, _, _ in chain),
          f"local lookup {edge[0][0]:#x} -> {port:#x}, start_server {start:#x}")


def check():
    mac = images()
    require(render(mac) == TABLE.read_text(encoding="utf-8"), "macOS symbol ledger")
    arm = names(SO_ANDROID, ANDROID)
    win = names(DEFAULT_DLL, ORIGINAL_SHA256)
    apples = {k: apple_methods(mac[k]) for k in ("x86_64", "arm64")}
    keys = check_pins(arm, [arm, win, *apples.values()])

    def sites(methods):
        return [one(methods[k]) for k in keys]

    linux = LinuxOracle()
    linux_sizes = {0x3B0830: 0x4688, 0x515590: 0x406, 0x5159A0: 0x184}
    review("Linux", [0x3B0830, 0x515590, 0x4C1AE0, 0x5159A0, 0x44F2B0, 0x5148A0],
           False, lambda pc: linux.rd(pc, linux_sizes[pc]), linux)
    android = AndroidOracle()
    android_sizes = {0x3A6D48: 0x4134, 0x407848: 0x354, 0x407B9C: 0x16C}
    review("Android", sites(arm), True, lambda pc: android.rd(pc, android_sizes[pc]), android)
    pe = WindowsMachine()
    review("Windows", sites(win), False, lambda pc: pe.rd(pc, min(a for a in pe.text if a > pc) - pc), pe)
    for arch, methods in apples.items():
        review(arch, sites(methods), arch == "arm64", mac[arch].span)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    check()
