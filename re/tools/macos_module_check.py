#!/usr/bin/env python3
"""Identify module specializations by Mach-O symbols and run the actual methods.

Use a preallocated empty table. The target functions perform hashing, probes,
insertion, replacement, type checks, Weak upgrade and Rc operations. No libc
allocator or code from the rebuilt game is needed to obtain the Mac results.
"""
import argparse
import json
import struct

from macos_history import TARGET, load
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import LinuxOracle, OUT, exercise


def _require(cond, msg=''):
    if not cond:
        raise AssertionError(msg)


class Modules(MachMachine):
    rc = LinuxOracle.rc
    add_module = LinuxOracle.add_module
    buckets = LinuxOracle.buckets

    def module_container(self):
        capacity = 64
        ctrl = self.alloc(32 * capacity + capacity + 16) + 32 * capacity
        self.wr(ctrl, b'\xff' * (capacity + 16))
        rc = self.rc(48)
        self.wr(rc + 24, struct.pack('<6Q', ctrl, capacity - 1, 56, 0, 12345, 67890))
        return rc


def specializations(mach, owner, method):
    prefix = f"<graphwarrust::{owner}>::{method}::<graphwarrust::"
    symbols = [name for name in mach.names if name.startswith(prefix)]
    entries = {name.rsplit("::", 1)[1].removesuffix(">"): mach.one(name) for name in symbols}
    _require(len(symbols) == len(entries))
    return entries


def run(version, mach):
    container = "graphwar_module_container::GraphwarModuleContainer"
    client = "graphwar_game_client::GraphwarGameClient"
    add, get, wk = [specializations(mach, container, method)
                    for method in ("add_module", "get_module", "get_module_wk")]
    wrappers = specializations(mach, client, "get_module")
    _require(set(wrappers) == {"GraphwarGameRecorder", "GraphwarTickHandler"})
    _require(set(get) | set(wk) == set(add))
    table = [(k, None, add[k], get.get(k), wk.get(k)) for k in sorted(add)]
    return exercise(version + " " + mach.arch, Modules(mach), table, wrappers)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true')
    versions = load()[0] if ap.parse_args().history else {TARGET: images()}
    reference = sorted(map(json.loads, OUT.read_text().splitlines()), key=lambda row: row["module"])
    for version, slices in versions.items():
        x86, arm = [run(version, slices[arch]) for arch in ("x86_64", "arm64")]
        _require(x86 == arm)
        _require(x86 == reference, version)
        print(version, "both client lookups preserve identity and shared borrows")


if __name__ == "__main__":
    main()
