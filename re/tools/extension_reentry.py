"""Replay Linux 2.0.60 host load and unload fragments in a retained mapping.

The host manager, loader, binding setup, class tables, current thread, panic
hook and help decision are synthetic. No UI, signals, sockets or real loader.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.x86_const import (
    UC_X86_REG_RBX as BX,
    UC_X86_REG_R13 as MGR,
    UC_X86_REG_R14 as OWNER,
)
from extension_init import observe_deinit, observe_worker
from host_exit import PINS, HOST
from player_machine import Machine, DI, SI, DX, CX, R8, SP, IP, player_elf_machines
from linux_oracle import REF_DIR
from v3_gap_b3_signal_handler import Elf64Image

SLIDE = 0x10000000
HOT = "godot_ffi::linux_reload_workaround::"


def host_text():
    h = Elf64Image(REF_DIR / "game" / HOST)
    assert sha256(h.data).hexdigest() == PINS[HOST]
    for pc, label, target, method in (
        (0x301A181, 0x301A1B7, 0x2FE3AF0, b"load_extension"),
        (0x301A297, 0x301A2CD, 0x2FC2F50, b"reload_extension"),
        (0x301A322, 0x301A358, 0x2FD8950, b"unload_extension"),
    ):
        assert h.read_va(pc, 8) == b"\x48\xc7\x43\x48" + pack("<I", target)
        assert h.read_va(label, 1) == b"\xbe"
        at = int.from_bytes(h.read_va(label + 1, 4), "little")
        assert h.read_va(at, len(method) + 1) == method + b"\0"
    for pc in (0x2FE3B84, 0x2FE3BC4, 0x2FE3C04):
        assert h.read_va(pc, 5) == b"\xe8" + pack("<i", 0x2FE3550 - pc - 5)
    assert (
        h.read_va(0x4274C80, 55).split(b"\0")[0]
        == b"GDExtensions can only be reloaded in an editor build."
    )
    assert h.read_va(0x427829D, 19) == b"LOAD_STATUS_FAILED\0"
    assert h.read_va(0x301A6F3, 5) == b"\xbe" + pack("<I", 0x427829D)
    assert h.read_va(0x301A847, 5) == b"\xb9\1\0\0\0"
    return {
        p: h.read_va(p, q - p)
        for p, q in (
            (0x2FB70A0, 0x2FB70C1),  # register callbacks
            (0x2FBFC20, 0x2FBFC45),  # query advertised minimum
            (0x2FC2F50, 0x2FC2F80),  # reload_extension
            (0x2FE3705, 0x2FE3796),  # dynamic load after successful setup
            (0x2FE3270, 0x2FE32D1),  # initialize one level
            (0x2FD8AAB, 0x2FD8BAE),  # dynamic unload, found extension
        )
    }


class SecondEntry(Exception):
    """Stop at the debug expect() failure, before panic handling."""


class Guest(Machine):
    def __init__(self, path, code, debug=False):
        self.hot_value = bytes(4) + bytes([debug])
        super().__init__(
            path or REF_DIR / "game/libgraphwarrust.so", reference=not path
        )
        self.events = []
        self.levels = []
        self.player = path is not None
        for page in {a & ~4095 for a in code} | {0x35C5000}:
            self.uc.mem_map(SLIDE + page, 4096)
        for a, data in code.items():
            self.wr(SLIDE + a, data)
        self.bind(SLIDE + 0x35C5D20, self.error)
        self.mgr = self.alloc(384)
        self.ext = self.alloc(576)
        self.minimum_reads = []
        self.uc.hook_add(
            UC_HOOK_MEM_READ,
            lambda u, _a, _p, _n, _v, _d: self.minimum_reads.append(u.reg_read(IP)),
            begin=self.ext + 0x1B0,
            end=self.ext + 0x1B3,
        )
        self.api = self.alloc(8)
        loader, vt, opened = self.alloc(8), self.alloc(208), self.alloc(16)
        self.wr(self.ext + 0x178, pack("<Q", loader))
        self.wr(loader, pack("<Q", vt))
        self.wr(vt + 0xC8, pack("<Q", opened))
        self.bind(opened, lambda u: 1)
        self.thread = self.alloc(48)
        self.wr(self.thread, pack("<3Q", 1024, 1, 77))

        def site(addr, suffix):
            return self.pick(suffix) if path else addr

        self.entry = site(0x4DC6E0, "gdext_rust_init")
        self.hot = site(0x9C2E60, HOT + "HOT_RELOADING_ENABLED")
        self.current = site(0x9C1718, "godot_core::init::CURRENT_INIT_LEVEL")
        self.generation = site(0x9C3928, "godot_core::init::SINGLETON_CACHE_GENERATION")
        self.exiting = site(0x9C3918, "godot_core::task::async_runtime::ENGINE_EXITING")
        self.loaded = site(0x9C3920, "godot_core::init::LEVEL_SERVERS_CORE_LOADED")
        self.tid = site(0x9C3938, "godot_ffi::MAIN_THREAD_ID")
        self.binding = site(0x9C18F0, "::storage::BINDING")
        self.bind(site(0x8D3B90, "godot_ffi::initialize"), self.setup)
        self.bind(
            site(0x906CB0, "std::thread::current::current"), lambda u: self.thread
        )
        self.bind(site(0x906100, "std::panicking::set_hook"), lambda u: None)
        self.bind(site(0x8B8FE0, "godot_core::init::gdext_on_level_init"), self.begin)
        self.bind(
            site(0x3B5290, "::print_help_and_exit_if_requested"),
            lambda u: self.events.append("cli"),
        )
        self.trace(site(0x8DBCF0, HOT + "default_set_hot_reload"), "hot")
        self.trace(site(0x8D4710, "godot_ffi::deinitialize"), "drop")
        self.watch(
            site(0x8B9870, "godot_core::init::gdext_on_level_deinit"), self.finish
        )
        if self.player:
            self.registry = self.one("gw2_rebuild::bot_workers::WORKERS")
            observe_worker(self, "start", lambda u: self.events.append("start"))
            observe_worker(self, "shutdown", self.shutdown)
            self.pending = self.one("gw2_rebuild::linux_signals::PENDING")
            observe_deinit(self, self.retire)
        self.trace(SLIDE + 0x2FE3794, "startup")
        self.trace(SLIDE + 0x2FD8AC6, "shutdown-slot")
        assert self.rd(self.hot, 5) == bytes([3, 0, 0, 0, 0])
        assert self.rq(self.generation) == 0

    def retire(self, level):
        if level == 2:
            assert self.rq(self.pending) == 1
            self.events.append("scene")
            self.wr(self.pending, pack("<Q", 5))

    def shutdown(self, u):
        assert self.rq(self.pending) == 1
        assert self.rd(self.exiting, 1) == b"\1"
        self.events.append("shutdown")

    def host(self, u, name):
        if name == "__cxa_thread_atexit_impl":
            return 0
        return super().host(u, name)

    def bind(self, addr, function):
        assert addr not in self.hooks
        self.hooks[addr] = function
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=addr, end=addr)

    def watch(self, addr, function):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, *_: function(u), begin=addr, end=addr)

    def trace(self, addr, event):
        self.watch(addr, lambda u: self.events.append(event))

    def error(self, u):
        assert [u.reg_read(r) for r in (DI, SI, DX, CX, R8)] == [
            0x4277043,
            0x4274CF0,
            0xA0,
            0x4274CB8,
            0x4274C80,
        ]
        self.events.append("editor-only")
        return 99

    def setup(self, u):
        assert (u.reg_read(DI), u.reg_read(SI), u.reg_read(DX) & 255) == (
            self.api,
            self.ext,
            1,
        )
        assert self.rd(self.hot, 5) == self.hot_value
        assert not self.rq(self.tid) and self.rd(self.binding + 0x14F0, 1) == b"\0"
        self.wr(self.tid, pack("<Q", 77))
        self.wr(self.binding, bytes(0x14F0))
        self.wr(self.binding + 0x14F0, b"\1")
        self.events.append("setup")

    def begin(self, u):
        level = u.reg_read(DI) & 255
        assert u.reg_read(SI) == self.user and self.rd(self.loaded, 1) == b"\1"
        assert self.u32(self.ext + 0x1D0) == level
        self.wr(self.current, bytes([level]))
        self.levels.append(level)
        self.events.append(f"+{level}")

    def finish(self, u):
        level = u.reg_read(DI) & 255
        assert self.rd(self.current, 1) == bytes([level])
        assert self.u32(self.ext + 0x1D0) == (level - 1) & 0xFFFFFFFF
        assert self.rd(self.exiting, 1) == b"\1"
        assert self.rd(self.loaded, 1) == bytes([int(level != 0)])
        assert (self.user in self.blocks) == (level != 0)
        self.events.append(f"-{level}")

    def chunk(self, begin, end):
        self.uc.emu_start(SLIDE + begin, SLIDE + end, count=200000)
        assert self.uc.reg_read(IP) == SLIDE + end

    def cycle(self, minimum, epoch, running=True):
        self.events.clear()
        self.levels.clear()
        self.minimum_reads.clear()
        slot = self.ext + 0x1B0
        self.wr(slot, b"\xcc" * 32)
        assert self.invoke(self.entry, self.api, self.ext, slot) & 255 == 1
        assert self.events == ["hot", "setup"]
        min_level, self.user, init, deinit = unpack("<I4xQQQ", self.rd(slot, 32))
        assert min_level == minimum
        assert self.invoke(SLIDE + 0x2FBFC20, self.ext) & 0xFFFFFFFF == minimum
        assert self.minimum_reads == [SLIDE + 0x2FBFC3D]
        assert self.rq(self.user) == self.ext and self.blocks[self.user] == (32, 8)
        startup, stop, frame = unpack("<QQQ", self.rd(self.user + 8, 24))
        if self.player:
            for pc, method in zip(
                (init, deinit, startup, stop, frame),
                (
                    "ffi_initialize_layer",
                    "ffi_deinitialize_layer",
                    "startup_func",
                    "shutdown_func",
                    "frame_func",
                ),
            ):
                name = "godot_core::init::" + method
                assert {
                    p
                    for p, n in self.symbols
                    if n in (name, name + "::<gw2_rebuild::GraphwarExtension>")
                } == {pc}
        else:
            assert (init, deinit, startup, stop, frame) == (
                0x4361A0,
                0x436240,
                0x436010,
                0x436020,
                0x436000,
            )
        # Install the returned table separately: gdext_on_level_init is a stub.
        self.invoke(SLIDE + 0x2FB70A0, self.ext, self.user + 8)
        assert self.rd(self.ext + 0x1D8, 24) == self.rd(self.user + 8, 24)
        self.wr(self.mgr + 0x100, pack("<I", 2))
        self.wr(self.mgr + 0x158, bytes([running, 0]))
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.uc.reg_write(BX, self.ext)
        self.uc.reg_write(MGR, self.mgr)
        self.uc.reg_write(SP, sp)
        self.chunk(0x2FE3705, 0x2FE3796)
        assert self.levels == [0, 1, 2] and self.rd(self.exiting, 1) == b"\0"
        expected = ["hot", "setup", "+0", "cli", "+1", "+2"] + ["start"] * self.player
        if running:
            expected += ["startup"] + ["start"] * self.player
            self.invoke(frame)
        assert self.events == expected, self.events
        assert self.invoke(SLIDE + 0x2FC2F50, self.mgr, 0) == 1
        expected += ["editor-only", "shutdown-slot"]
        self.uc.reg_write(OWNER, self.mgr)
        self.uc.reg_write(SP, sp)
        self.wr(sp + 0x30, pack("<Q", self.ext))
        if self.player:
            assert self.rq(self.pending) == 1 and self.rq(self.registry + 8) == 0
            # Two synthetic queue entries. No installed handlers or OS calls.
            self.wr(self.pending, pack("<Q", 5))
        self.chunk(0x2FD8AAB, 0x2FD8BAE)
        expected += ["shutdown", "scene", "shutdown"] * self.player + [
            "-2",
            "-1",
            "-0",
            "drop",
        ]
        assert self.events == expected, self.events
        if self.player:
            assert (
                self.rq(self.registry + 8) == (1 << 63) + 2
                and self.rq(self.pending) == 1
            )
        assert self.minimum_reads == [SLIDE + 0x2FBFC3D]
        assert self.frees.count(self.user) == 1
        assert self.rd(self.ext + 0x1D8, 24) == bytes(24)
        assert self.rd(self.binding + 0x14F0, 1) == b"\0" and self.rq(self.tid) == 0
        assert self.rd(self.loaded, 1) == self.rd(self.exiting, 1) == b"\0"
        assert self.rd(self.current, 1) == b"\xff" and self.rq(self.generation) == epoch
        assert self.rd(self.hot, 5) == self.hot_value
        print("min", minimum, "generation", epoch, *self.events)

    def debug_again(self):
        def failure(u):
            assert (
                self.rd(u.reg_read(DI), u.reg_read(SI))
                == b"hot reloading should only be set once"
            )
            raise SecondEntry

        self.bind(self.one("core::result::unwrap_failed"), failure)
        self.events.clear()
        slot = self.alloc(32)
        try:
            self.invoke(self.entry, self.api, self.ext, slot)
        except SecondEntry:
            assert self.events == ["hot"] and self.rd(slot, 32) == bytes(32)
            assert self.rd(self.hot, 5) == self.hot_value
            assert self.rq(self.generation) == 1
        else:
            raise AssertionError("debug reentry did not reach OnceLock::set failure")
        print("debug same mapping: expect failure before second FFI initialization")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    for role in ("player", "previous", "debug-player", "debug-previous"):
        p.add_argument("--" + role, action="append", type=Path, default=[])
    a = p.parse_args()
    groups = (a.previous, a.player, a.debug_previous, a.debug_player)
    if not __debug__ or set(player_elf_machines(*groups).values()) != {62}:
        p.error("supply Linux x86-64 libraries and run without -O")
    code = host_text()
    for path in [None, *a.previous, *a.player, *a.debug_previous, *a.debug_player]:
        debug = path in a.debug_previous + a.debug_player
        minimum = 2 if path in a.previous + a.debug_previous else 0
        g = Guest(path, code, debug)
        g.cycle(minimum, 1, debug)
        if debug:
            g.debug_again()
        else:
            g.cycle(minimum, 2, True)
        del g
        gc.collect()
    print(
        "PASS original,",
        len(a.player) + len(a.previous),
        "release and",
        len(a.debug_player) + len(a.debug_previous),
        "debug comparisons",
    )


if __name__ == "__main__":
    main()
