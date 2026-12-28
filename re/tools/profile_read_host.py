#!/usr/bin/env python3
"""Compare local profile reads with builds that pass a live file to new().

Run with --previous for the external-file ABI or --player for local files.
FileAccess, OS and string operations are simulated at Godot boundaries.
Supply at least one library. The local-file check requires standalone new
and load symbols. Neither reference calls the user's OS or filesystem.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as a

from android_profile_pair import Session
from gdext_symbols import nm_functions
from linux_oracle import ROOT, _require as check
from player_machine import SI, DX, IP, DI, SP, player_elf_machines
from player_config_lifetime import CONFIG, Profile
from player_config_oracle import DEFAULTS, METHODS


class FileSites:
    """Observe arguments at the same FileAccess boundary as Profile and Session."""

    def file_call(self, kind):
        u = self.image.uc
        sp = u.reg_read(self.sp)
        ret = u.reg_read(a.UC_ARM64_REG_LR) if self.arm else self.image.rq(sp)
        reg = (a.UC_ARM64_REG_X8 if kind == "open" else a.UC_ARM64_REG_X0) if self.arm else DI
        p = u.reg_read(reg)
        width = 24 if kind == "open" else 16
        if sp <= p and p + width <= self.top:
            loc = ("stack", p - self.top)
        else:
            check(p == self.active[0] + 8, (kind, "unknown receiver"))
            loc = ("host", 8)
        self.sites.append((kind, ret, *loc))
        if kind == "open":
            # Positive control for the memory observer. The guest inspects
            # the FileAccess return slot even if open failed.
            self.open_hook = u.hook_add(UC_HOOK_MEM_READ, self.open_read, begin=p, end=p + 7)

    def open_read(self, u, kind, addr, size, value, data):
        self.slot_seen = True

    def open(self, *args):
        self.file_call("open")
        return super().open(*args)

    def read(self, *args):
        self.file_call("read")
        return super().read(*args)

    def close(self, *args):
        self.file_call("close")
        return super().close(*args)

    def unref(self, *args):
        self.file_call("unref")
        return super().unref(*args)

    def os(self, *args):
        if not self.arm:  # Session already records Os::singleton.
            self.event("os")
        return super().os(*args)

    def entry(self, u, pc, size, data):
        loading = pc != self.start
        check(len(self.seen) == int(loading), "unexpected reentry")
        self.seen.append(pc)
        if loading:
            sp = u.reg_read(self.sp)
            addr = u.reg_read(a.UC_ARM64_REG_X0 if self.arm else DI)
            check(sp <= addr <= self.top - 176, "load receiver outside stack")
            ret = u.reg_read(a.UC_ARM64_REG_LR) if self.arm else self.image.rq(sp)
            if self.reference:
                check(ret == (0x391684 if self.arm else 0x416578), "new to load")
        else:
            self.top = u.reg_read(self.sp)
            result = u.reg_read(a.UC_ARM64_REG_X8 if self.arm else DI)
            check(result == (self.obj if self.arm else self.config), "profile result")
        regs = (SI, DX)
        if self.arm:
            regs = (
                (a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
                if loading
                else (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1)
            )
        # Probe spare registers at both entries. Preserve a live file passed
        # from an older constructor to its generic loader, if any.
        if not loading or self.local_new:
            for i, r in enumerate(regs):
                u.reg_write(r, self.active[i + 2 * loading])

    def touch(self, u, kind, addr, size, value, base):
        check(base == self.active[0], ("unexpected address", hex(base), hex(addr)))
        check(base <= addr and addr + size <= base + 24, "outside file")
        self.taps.append(
            (u.reg_read(self.pc), "r" if kind == UC_MEM_READ else "w", addr - base, size)
        )

    def install(self, path, arm):
        self.reference, self.arm = path is None, arm
        self.image = self.e if arm else self.vm
        self.sp, self.pc = (a.UC_ARM64_REG_SP, a.UC_ARM64_REG_PC) if arm else (SP, IP)
        if not arm:
            check(not self.root_init, "need a standalone constructor")
        self.start = self.entries["new"] if arm else self.new
        if self.reference:
            self.local_new = True
            loads = [self.entries["load"] if arm else METHODS["load"]]
        else:
            if arm:
                data = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
                symbols = set(nm_functions(data.splitlines()))
            else:
                symbols = self.image.symbols
            self.local_new = (self.start, CONFIG + "new") in symbols
            loads = [pc for pc, n in symbols if n == CONFIG + "load"]
        check(len(loads) <= 1 and self.start not in loads, "ambiguous load")
        self.entries_to_watch = [self.start, *loads]
        u = self.image.uc
        for pc in self.entries_to_watch:
            u.hook_add(UC_HOOK_CODE, self.entry, begin=pc, end=pc)
        self.blocks_to_watch = [[self.image.alloc(128) for _ in range(4)] for _ in range(2)]
        for group in self.blocks_to_watch:
            for addr in group:
                u.hook_add(
                    UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                    self.touch,
                    addr,
                    begin=addr,
                    end=addr + 127,
                )

    def once(self, row, group):
        self.active = group
        self.open_hook, self.slot_seen = None, False
        self.seen, self.taps, self.sites = [], [], []
        for p in group:
            self.image.wr(p, bytes(128))
        if self.arm:
            result, events = self.run("new", file=row["file_text"], env=row["env"])
        else:
            events = self.run(file=row["file_text"], env=row["env"])
            result = events[-1][1]
        check(self.slot_seen and self.open_hook is not None, "open result not inspected")
        self.image.uc.hook_del(self.open_hook)
        step = row["steps"][0]
        expected = step["state"]
        if self.arm:
            expected = dict(expected, saved=DEFAULTS, unlocked=False)
        check(result == expected and self.seen == self.entries_to_watch, "state or call count")
        check_events(events, row["file_text"], step["env_calls"], self.arm)
        return result, events, self.taps, self.sites


class Linux(FileSites, Profile):
    pass


class Android(FileSites, Session):
    pass


def check_events(events, text, env_calls, arm):
    expected = [("open", 1, text is not None)]
    if text is not None:
        expected.extend([("read",), ("close", 1) if arm else ("close",)])
        if text:
            expected.append(("drop_text", len(text.encode())))
        expected.append(("unref",))
        if not arm:  # The Linux stub simulates the last reference.
            expected.append(("destroy",))
    for call in env_calls:
        expected.extend([("os",), tuple(call)])
    names = {"open", "read", "close", "drop_text", "unref", "destroy", "os", "has", "get"}
    check([e for e in events if e[0] in names] == expected, "file, text or environment order")


def policy(taps, sites, opened, external):
    check(bool(taps) == external, "external file access")
    names = ["open", "read", "close", "unref"] if opened else ["open"]
    check([s[0] for s in sites] == names, "file calls")
    for name, _, kind, offset in sites:
        host = external and name == "read"
        check((kind, offset) == ("host", 8) if host else kind == "stack", "file receiver")
    if opened and not external:
        check(sites[1][2:] == sites[2][2:], "read and close receivers")
    if external:
        check(taps[0][1:] == ("r", 0, 8), "first file access")
        written = {i for _, op, offset, n in taps if op == "w" for i in range(offset, offset + n)}
        check(written == set(range(24)), "incomplete file slot")


def exercise(rows, arm, path=None, external=False):
    vm = (Android if arm else Linux)(path)
    vm.install(path, arm)
    results = []
    calls = Counter()
    addresses, observations, env = set(), set(), Counter()
    for row in rows:
        first, second = [vm.once(row, g) for g in vm.blocks_to_watch]
        check(first == second, "address-dependent observation")
        result, events, taps, sites = first
        policy(taps, sites, row["file_text"] is not None, external)
        check(vm.local_new != external, "constructor symbol role")
        calls[(row["file_text"] is not None, len(taps))] += 1
        if taps:
            addresses.add(hex(taps[0][0]))
        if len(sites) > 1:
            observations.add(tuple((n, hex(r), k, d) for n, r, k, d in sites))
        env.update(e for e in events if e[0] in ("has", "get"))
        results.append((result, events))
    check(
        env
        == {
            ("has", "USERNAME"): 12,
            ("get", "USERNAME"): 5,
            ("has", "USER"): 7,
            ("get", "USER"): 6,
        },
        "environment coverage",
    )
    check(len(observations) == 1, "inconsistent file arguments")
    if len(vm.entries_to_watch) == 1:
        print("SKIP standalone load (no independent symbol)", path)
        check(external, "standalone load required for local-file comparisons")
    print(
        "Android" if arm else "Linux",
        "original" if path is None else "previous" if external else "player",
        list(map(hex, vm.entries_to_watch)),
        "28 x 2",
        dict(calls),
        "first",
        sorted(addresses),
        "success",
        observations.pop(),
        "OS",
        dict(env),
    )
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    for name in ("previous", "player"):
        p.add_argument("--" + name, type=Path, nargs="+", action="extend", default=[])
    opts = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if not (opts.previous or opts.player):
        p.error("supply at least one --player or --previous library")
    images = player_elf_machines(opts.previous, opts.player)
    path = ROOT / "fixtures/player_config_truth.jsonl"
    rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r["steps"][0]["method"] == "new"]
    check(
        len(rows) == len({(r["file_text"], tuple(sorted(r["env"].items()))) for r in rows}) == 28,
        "constructor inputs",
    )
    check(Counter(bool(r["file_text"]) for r in rows) == {False: 9, True: 19}, "text coverage")
    check(sum(r["file_text"] is None for r in rows) == 8, "open failures")
    for arm in (False, True):
        reference = exercise(rows, arm)
        for role in ("previous", "player"):
            chosen = [path for path in getattr(opts, role) if (images[path] == 183) == arm]
            if not chosen:
                print("SKIP no", "Android" if arm else "Linux", role)
            for path in chosen:
                check(reference == exercise(rows, arm, path, role == "previous"), "events or state")
                print("Matched", role, path)


if __name__ == "__main__":
    main()
