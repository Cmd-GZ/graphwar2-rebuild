#!/usr/bin/env python3
"""Check the play controller's weak and strong references in Linux release builds.

Run root drop glue and a detached last-owner case in guest memory. Use an empty
texture loader, inactive channels and unrelated shared owners. Do not call Godot.
"""

import argparse
import gc
from itertools import product
from pathlib import Path
from struct import pack

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_MEM, X86_REG_RDI, X86_REG_RIP
from unicorn import UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ, UC_MEM_WRITE, UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RIP

from linux_oracle import REF_DIR, _require as check
from media_drop_sites import RC, ROOT_G
from player_machine import DI, Machine, player_elf_machines, rustc_196

PANEL = 0x16C8
LOADER = 0x16A0
ROOT = "<gw2_rebuild::graphwar_root_node::GraphwarRootNode>"


class Playback(Machine):
    def __init__(self, path):
        super().__init__(
            path or REF_DIR / "upstream/libgraphwarrust.so", reference=not path
        )
        if path:
            self.roots = sorted(
                {
                    pc
                    for pc, name in self.symbols
                    if name.startswith("core::ptr::drop_") and name.endswith(ROOT)
                }
            )
            self.old = rustc_196(path)
            self.video = any(
                "::GraphwarVideoWriter" in name and name.endswith("::new")
                for _, name in self.symbols
            )
            check(len(self.roots) == (3 if self.old else 1), "root drop glue")
        else:
            self.roots = ROOT_G
            self.old = self.video = True
            check(self.rq(0x9BA830) == 0x527740 and self.rq(0x9BA880) == 0x526D80)
        self.shift = 0 if self.video else 0x1500
        self.slow, self.texture = self.sites_from_roots()
        if not path:
            check(self.slow == 0x527740 and self.texture == 0x526D80)
        self.calls = []
        for pc, label in [(self.slow, "panel"), (self.texture, "loader")]:
            self.uc.hook_add(UC_HOOK_CODE, self.called, label, begin=pc, end=pc)
        self.events = []
        self.counts = {}

        self.names = {}
        pc = self.one("__rustc::__rust_dealloc")
        deallocate = self.hooks[pc]

        def release(u):
            self.events.append(("free", self.names[u.reg_read(DI)]))
            return deallocate(u)

        self.hooks[pc] = release
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ,
            self.access,
            begin=self.HEAP_BASE,
            end=self.HEAP_BASE + self.HEAP_SIZE - 1,
        )

    def sites_from_roots(self):
        # Legacy symbols erase the type parameters. Identify the two distinct
        # specializations by the Rc field address actually passed to each call.
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        result = set()
        for pc in self.roots:
            ins = list(md.disasm(self.rd(pc, 0x300), pc))
            edges = []
            for x, y in zip(ins, ins[1:]):
                if x.mnemonic == "ret":
                    break
                if (
                    x.mnemonic != "lea"
                    or x.operands[0].reg != X86_REG_RDI
                    or x.operands[1].type != X86_OP_MEM
                    or y.mnemonic != "call"
                ):
                    continue
                off = x.operands[1].mem.disp + self.shift
                if off not in (PANEL, LOADER):
                    continue
                op = y.operands[0]
                check(
                    op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP, "expected GOT"
                )
                addr = y.address + y.size + op.mem.disp
                target = self.relative_slots[addr]
                check(self.rq(addr) == target, "relocation mismatch")
                edges.append((off, target))
            check([off for off, _ in edges] == [PANEL, LOADER], (hex(pc), edges))
            result.add((edges[0][1], edges[1][1]))
        check(len(result) == 1, "root copies disagree")
        play, texture = result.pop()
        check(play != texture, "aliased slow drops")
        return play, texture

    def called(self, u, _pc, _size, label):
        self.calls.append((label, u.reg_read(DI)))

    def access(self, u, kind, addr, size, value, _):
        if self.panel + 48 < addr + size and addr < self.panel + 160:
            raise AssertionError(
                (
                    "play node slot accessed",
                    addr - self.panel,
                    hex(u.reg_read(UC_X86_REG_RIP)),
                )
            )
        if kind == UC_MEM_WRITE and addr in self.counts:
            label, before = self.counts[addr]
            check(size == 8 and value == before - 1, (label, before, value))
            self.events.append((label, value))
            self.counts[addr] = (label, value)

    def owned(self, name, n, refs, weak):
        p = self.new(n, 8)
        self.names[p] = name
        self.counts[p] = (name, refs)
        self.counts[p + 8] = (name + "-weak", weak)
        self.wr(p, pack("<QQ", refs, weak) + bytes(n - 16))
        return p

    def put(self, p, v):
        self.wr(p, pack("<Q", v))

    def trial(self, root_pc, refs, shared_loader, weak):
        detached = root_pc is None
        self.events.clear()
        self.calls.clear()
        self.counts.clear()
        self.names.clear()
        loader_count = 1 + int(refs != 0 and not detached) + shared_loader
        self.panel = (
            self.owned("panel", 168, refs, 2 + weak) if (refs or detached) else 0
        )
        panel = self.panel
        loader = self.owned("loader", 696, loader_count, 1)
        if panel:
            self.put(panel + 32, panel)
            self.put(panel + 40, loader)
            # Seven 16-byte node handles. Do not allow even a guest read.
            self.wr(panel + 48, bytes([0xCD]) * 112)
        root = self.alloc(0x1708)
        self.wr(root, bytes(0x1708))
        skip = self.shift
        self.put(root + 0x90, 3 if self.old else 0xFFFFFFFF)
        self.put(root + 0xA0, 3 if self.old else 0xFFFFFFFF)
        nil = (1 << 63) if self.old else (1 << 64) - 1
        self.put(root + 0xB0, nil)
        if self.video:
            self.put(root + 0xC8, nil)
        for off, _, _ in RC:
            if off == PANEL:
                p = panel if (refs or detached) else 0
            elif off == LOADER:
                p = loader
            else:
                p = self.alloc(32)
                self.put(p, 2)
            self.put(root + off - skip, p)
        slot = root + PANEL - skip
        if detached:
            self.invoke(self.slow, slot)
        else:
            self.invoke(root_pc, root)
        wanted = []
        calls = []
        if refs:
            wanted.append(("panel", refs - 1))
        if refs == 1 or detached:
            calls.append(("panel", slot))
            wanted.extend([("panel-weak", 1 + weak), ("loader", loader_count - 1)])
            loader_count -= 1
            if loader_count == 0:
                calls.append(("loader", panel + 40))
                wanted.extend([("loader-weak", 0), ("free", "loader")])
            wanted.append(("panel-weak", weak))
            if not weak:
                wanted.append(("free", "panel"))
        if not detached:
            wanted.append(("loader", loader_count - 1))
            if loader_count == 1:
                calls.append(("loader", root + LOADER - skip))
                wanted.extend([("loader-weak", 0), ("free", "loader")])
        check(self.calls == calls, ("slow drops", self.calls, calls))
        check(
            self.events == wanted,
            (root_pc, refs, shared_loader, weak, self.events, wanted),
        )


def run(path):
    m = Playback(path)
    n = 0
    for pc in m.roots:
        for refs, shared in product((0, 1, 2), (0, 1)):
            for weak in (0, 2) if refs == 1 else (0,):
                m.trial(pc, refs, shared, weak)
                n += 1
    # Separately run Rc::drop_slow after the root has already gone.
    for shared, weak in product((0, 1), (0, 2)):
        m.trial(None, 0, shared, weak)
    print(
        f"roots {len(m.roots)} play {m.slow:#x} loader {m.texture:#x}: {n} root, 4 detached"
    )
    return n + 4


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    check(
        set(player_elf_machines(args.player).values()) == {62}, "expected Linux x86-64"
    )
    n = 0
    for path in [None, *args.player]:
        n += run(path)
        gc.collect()
    print(f"PASS {n} drops on original and {len(args.player)} player(s)")


if __name__ == "__main__":
    main()
