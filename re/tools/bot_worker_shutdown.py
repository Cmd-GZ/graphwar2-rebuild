#!/usr/bin/env python3
"""Pause search at score #2, interpose guest deinit calls, and resume in the same
mapped guest. No real engine, real threads, waiting, dlclose, signals or sockets.
Run from repository root with .reference/venv/bin/python -B.
"""

from argparse import ArgumentParser
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack

from player_machine import player_elf_machines
from bot_worker_during import Original, Player, Symbols, check, emu, verify
from bot_worker_retire import HIGH, SHA256, AtJoin, verify_clocks
from bot_search_inputs import REF_CLOCK
from legacy_bot_sites import resolve_bot
from host_exit import PINS, HOST
from v3_gap_b3_signal_handler import Elf64Image
from unicorn.x86_const import UC_X86_REG_R14

EXIT, STAGE, TID, BIND = 0x9C3918, 0x9C1718, 0x9C3938, 0x9C18F0
STACK = emu.STACK + emu.STACK_SZ - 0x1008
SLIDE = 0x10000000  # Keep the non-PIE host code clear of the zero-based DSO.


def host_text():
    h = Elf64Image(Path(".reference/game") / HOST)
    check(sha256(h.data).hexdigest() == PINS[HOST])
    check(h.read_va(0x4277B39, 29) == b"register_main_loop_callbacks\0")
    check(h.read_va(0x2FEAF26, 5) == b"\xbe" + pack("<I", 0x4277B39))
    check(h.read_va(0x2FEAF35, 5) == b"\xbe" + pack("<I", 0x2FB70A0))
    check(h.read_va(0x4278253, 17) == b"unload_extension\0")
    check(h.read_va(0x301A326, 4) == pack("<I", 0x2FD8950))
    check(h.read_va(0x301A358, 5) == b"\xbe" + pack("<I", 0x4278253))
    return {
        p: h.read_va(p, q - p)
        for p, q in (
            (0x2FB70A0, 0x2FB70C1),  # main loop callbacks setter
            (0x423AF3, 0x423B36),  # shutdown notification loop
            (0x2FF0BE0, 0x2FF0C93),  # deinitialize_extensions(level)
            (0x2FD8AAB, 0x2FD8BAE),  # unload_extension interior
        )
    }


class Guest(Original):
    def __init__(self, route, text):
        super().__init__()
        self.route = route
        self.seen = []
        self.calls = []
        self.flags = []
        for p, data in text.items():
            self.uc.mem_map(SLIDE + (p & ~4095), 4096)
            self.wr(SLIDE + p, data)
        self.uc.mem_map(SLIDE + 0x4A09000, 4096)
        for pc in (0x423B36, 0x2FD8BAE):
            self.hook(SLIDE + pc, lambda _: 0)  # end of the chosen host fragment
        for pc in (0x423B2C, 0x2FF0C78, 0x2FD8AC6, 0x2FD8B4D):
            self.trace(SLIDE + pc, lambda uc, pc: self.calls.append(pc - SLIDE))
        self.trace(0x436240, lambda *_: self.flags.append(self.rd(EXIT, 1)[0]))
        for pc in (
            0x436020,
            0x894850,
            0x436240,
            0x8B9870,
            0x8BDA70,
            0x8D4710,
            0x43AA80,
            0x8F6B80,
            0x94EE50,
            0x90C7F0,
        ):
            self.trace(pc, lambda uc, pc: self.seen.append(pc))

    def mark(self, name, pc):
        super().mark(name, pc)
        if name not in ("rx_closed", "rx_open"):
            return
        check(self.saved and not self.delivered and len(self.scores) == 1)
        # Empty class/extension tables, guest identity stub. No callbacks
        # from registered Godot classes or other real live engine objects.
        check(self.rq(0x9BA6B0) == BIND and self.rq(0x9BF660) == 0x208)
        self.wr(BIND + 0x14F0, b"\1")
        self.wr(STAGE, b"\2")
        main = self.rc(64)
        self.wq(main + 16, 11)
        self.wq(TID, 11)
        self.wq(emu.TLS + 0x208, main + 16)
        self.wq(emu.TLS + 0x210, 11)
        arg = self.alloc(32)
        mgr, ext, node, loader, vt, opened = [
            self.alloc(n) for n in (384, 576, 32, 8, 208, 8)
        ]
        self.wr(arg, pack("<4Q", ext, 0x436010, 0x436020, 0x436000))
        self.wq(SLIDE + 0x4A096A8, mgr)
        self.wq(mgr + 0x118, node)
        self.wq(node + 0x18, ext)
        self.wq(mgr + 0x100, 2)
        self.wq(ext + 0x178, loader)
        self.wq(ext + 0x1B8, arg)
        self.wq(ext + 0x1C8, 0x436240)
        self.wq(ext + 0x1D0, 2)
        self.wq(loader, vt)
        self.wq(vt + 0xC8, opened)
        self.hook(opened, lambda _: 1)  # is_library_open
        self.invoke_sparse(SLIDE + 0x2FB70A0, ext, arg + 8, stack=STACK)
        check(self.rq(ext + 0x1E0) == 0x436020)
        check(self.rd(EXIT, 1) == b"\0")
        if self.route != "dynamic":
            self.invoke_sparse(SLIDE + 0x423AF3, stack=STACK - 0x1F8)
            check(self.rd(EXIT, 1) == b"\1" and self.rd(mgr + 0x159, 1) == b"\1")
            check(self.calls == [0x423B2C])
        expected = ([0x90C7F0] if self.removed else []) + [0x436020, 0x894850]
        if self.route == "normal":
            for level in (2, 1, 0):
                self.invoke_sparse(SLIDE + 0x2FF0BE0, mgr, level, stack=STACK)
                flag = int(level != 0)
                check(self.rd(STAGE, 1) == bytes([(level - 1) & 255]))
                check(self.rd(EXIT, 1) == bytes([flag]))
                check(
                    self.rd(BIND + 0x14F0, 1) == bytes([flag])
                    and self.rq(TID) == flag * 11
                )
            check(self.calls == [0x423B2C] + [0x2FF0C78] * 3)
        elif self.route in ("dynamic", "notified"):
            sp = STACK - 0x1F8
            self.uc.reg_write(UC_X86_REG_R14, mgr)
            self.wq(sp + 0x30, ext)
            self.invoke_sparse(SLIDE + 0x2FD8AAB, stack=sp)
            check(self.rd(ext + 0x1D8, 24) == bytes(24))
            first = 0x2FD8AC6 if self.route == "dynamic" else 0x423B2C
            check(self.calls == [first] + [0x2FD8B4D] * 3)
        if self.route != "main":
            expected += [0x436240, 0x8B9870, 0x8BDA70] * 3 + [0x8D4710]
            check(self.flags == [1, 1, 1] and self.rd(EXIT, 1) == b"\0")
            check(self.rd(BIND + 0x14F0, 1) == b"\0" and self.rq(TID) == 0)
        check(
            self.seen == expected and not self.joins and len(self.scores) == 1,
            self.seen,
        )
        self.channel_state(not self.removed)


class Active(Player):
    def __init__(self, sym, stage):
        super().__init__(sym)
        self.stage = stage
        self.early_return = False

    def deinit(self):
        suffix = "::ExtensionLibrary>::on_stage_deinit"
        if any(n.endswith(suffix) for _, n in self.sym.symbols):
            self.invoke_sparse(self.sym.pick(suffix), self.stage, stack=STACK)
            return
        # When stages are inlined, run the actual two panic wrappers, not a
        # direct shutdown. Only the layer wrapper takes a level pointer.
        method = {2: "ffi_deinitialize_layer", 4: "shutdown_func"}[self.stage]
        prefix = (
            "godot_core::private::handle_panic::<godot_core::init::"
            + method
            + "<gw2_rebuild::GraphwarExtension>::"
        )
        if hasattr(self.sym, "inline_stages"):
            pc = self.sym.inline_stages[method]
        else:
            [pc] = {p for p, n in self.sym.symbols if n.startswith(prefix)}
        calls = []
        for symbol in (
            "gw2_rebuild::linux_signals::restore",
            self.registry_prefix + "shutdown",
        ):
            self.trace(self.sym.pick(symbol), lambda u, p: calls.append(p))
        arg = self.alloc(8)
        self.wq(arg, self.stage)
        self.invoke_sparse(pc, 0, arg if self.stage == 2 else 0, 0, stack=STACK)
        check(
            calls
            == [
                self.sym.one("gw2_rebuild::linux_signals::restore"),
                self.sym.pick(self.registry_prefix + "shutdown"),
            ],
            ("inlined shutdown", self.stage, calls),
        )

    def mark(self, name, pc):
        super().mark(name, pc)
        if name != ("remove" if self.removed else "rx_open"):
            return
        check(self.saved and not self.delivered and len(self.scores) == 1)
        r = self.registry
        check(self.rq(r + 8) == self.rq(r + 24) == 0)
        self.deinit()
        check(self.rq(r) == 0 and self.rq(r + 8) == HIGH + 2)
        check(not self.joins and len(self.scores) == 1)
        self.channel_state(True)
        self.early_return = True
        if self.removed:
            self.phase = "Closing"  # existing join trap checks registry and stops


def main():
    ap = ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    args = ap.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        ap.error("requires assertions and x86-64 Linux players")
    text = host_text()
    players = [resolve_bot(Symbols(path), REF_CLOCK, False) for path in args.player]
    print("original", SHA256, "player", [s.sha for s in players])
    for mode in (0, 1):
        full = Original().run_probe("Linux", 101, mode, 3)
        verify(full, full)
        for route in ("main", "normal", "dynamic", "notified"):
            for remove in (7, 101):
                g = Guest(route, text)
                row = g.run_probe("Linux", remove, mode, 3)
                verify(row, full)
                check(g.seen.count(0x43AA80) == int(remove == 101))
                print(
                    route,
                    mode,
                    remove,
                    row["scores"],
                    row["words"],
                    row["result"],
                    row["detail_sha256"],
                    flush=True,
                )
                del g
                gc.collect()
        single = Original().run_probe("Linux", 101, mode, 1)
        for sym in players:
            print("player", sym.sha, flush=True)
            for stage in (2, 4):
                check_player(sym, mode, stage, single)


def check_player(sym, mode, stage, single):
    g = Active(sym, stage)
    row = g.run_probe("Running", 101, mode, 3)
    check(g.early_return and len(g.joins) == 1)
    check((row["scores"], row["words"]) == ((11, 190) if mode else (53, 794)))
    check(
        row["result"] == "Ok"
        and [a for a, _, _ in row["timeline"]][-3:] == ["send", "Ok", "join"]
    )
    verify_clocks(row, 1, True)
    check(
        row["detail_sha256"] == single["detail_sha256"]
        and row["posted"] == single["posted"]
    )
    print(
        "deinit",
        stage,
        "active",
        mode,
        row["scores"],
        row["words"],
        row["result"],
        row["detail_sha256"],
        flush=True,
    )
    del g
    gc.collect()
    late = Active(sym, stage)
    try:
        late.run_probe("Running", 7, mode, 3)
        raise AssertionError("late retire did not encounter join")
    except AtJoin:
        check(late.early_return and len(late.scores) == 1 and not late.delivered)
        check([a for a, _, _ in late.timeline][-3:] == ["remove", "retire", "join"])
        late.channel_state(True)
        print(
            "deinit",
            stage,
            "late retire",
            mode,
            "join before receiver closes",
            flush=True,
        )
    del late
    gc.collect()


if __name__ == "__main__":
    main()
