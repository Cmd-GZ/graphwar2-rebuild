"""Trace the Linux extension's advertised minimum level and the Core CLI route.

Call gdext_rust_init, then its actual initialize and deinitialize slots.
The engine callbacks, current thread, panic hook and host I/O are stand-ins.
"""

import gc
import json
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP
from player_machine import Machine, AX, DI, SI, DX, SP
from linux_oracle import REF_DIR
from root_args_oracle import Arguments, CASES, EarlyExit, OUT
from campaign_dispatch import callsite
from legacy_room import comparison_images


def observe_worker(vm, method, event, *, stub=False):
    """Watch the registry entry, or the stage's actual lock acquisition if inlined."""
    sites = {
        pc
        for pc, name in vm.symbols
        if "gw2_rebuild::bot_workers::Registry" in name and name.endswith("::" + method)
    }
    if sites:
        [pc] = sites
        (vm.bind if stub else vm.watch)(pc, event)
        return

    owner = {"start": "init", "shutdown": "deinit"}[method]
    start = vm.pick("::ExtensionLibrary>::on_stage_" + owner)
    end = min(pc for pc, _ in vm.symbols if pc > start)
    registry = vm.one("gw2_rebuild::bot_workers::WORKERS")

    def acquire(u, _access, addr, width, value, _data):
        if value != 1:
            return
        pc = u.reg_read(UC_X86_REG_RIP)
        if not start <= pc < end:
            return
        assert addr == registry and width == 4 and vm.u32(addr) == 0
        assert vm.rd(pc, 3) == bytes.fromhex("f0 0f b1")  # lock cmpxchg
        event(u)

    vm.uc.hook_add(UC_HOOK_MEM_WRITE, acquire, begin=registry, end=registry + 3)


def observe_deinit(vm, event, *, stub=False):
    """Observe the stage directly, or its two distinct inlined restore calls."""
    entries = {
        p for p, n in vm.symbols if n.endswith("::ExtensionLibrary>::on_stage_deinit")
    }
    if entries:
        [stage] = entries
        (vm.bind if stub else vm.watch)(stage, lambda u: event(u.reg_read(DI) & 255))
        return False

    restore = vm.one("gw2_rebuild::linux_signals::restore")
    callers = {}
    for method, level in (("ffi_deinitialize_layer", 2), ("shutdown_func", 4)):
        name = (
            "godot_core::private::handle_panic::<godot_core::init::"
            + method
            + "<gw2_rebuild::GraphwarExtension>::"
        )
        [pc] = {p for p, n in vm.symbols if n.startswith(name)}
        _, ret = callsite(vm, pc, restore)
        assert ret not in callers
        callers[ret] = level

    def stage_effect(u):
        event(callers[vm.rq(u.reg_read(SP))])

    vm.uc.hook_add(
        UC_HOOK_CODE, lambda u, *_: stage_effect(u), begin=restore, end=restore
    )
    return True


class Extension(Machine):
    strlen = Arguments.strlen

    def __init__(self, path=None):
        self.player = bool(path)
        super().__init__(
            path or REF_DIR / "game/libgraphwarrust.so", reference=not path
        )

        def site(pc, name):
            return self.one(name) if path else pc

        self.entry = site(0x4DC6E0, "gdext_rust_init")
        self.argc = site(0x9C39A0, "std::sys::args::unix::imp::ARGC")
        self.argv = site(0x9C39A8, "std::sys::args::unix::imp::ARGV")
        root = "godot_core::init::"
        self.flag = site(0x9C3920, root + "LEVEL_SERVERS_CORE_LOADED")
        self.log = []
        self.errno = self.alloc(4)
        self.wr(self.errno, pack("<I", 32))
        self.thread = self.alloc(48)
        self.wr(self.thread, pack("<3Q", 2, 1, 77))
        self.api = self.alloc(8)
        self.lib = self.alloc(8)
        self.bind(
            site(
                0x8DBCF0, "godot_ffi::linux_reload_workaround::default_set_hot_reload"
            ),
            lambda u: None,
        )
        self.bind(site(0x8D3B90, "godot_ffi::initialize"), self.ffi)
        self.bind(
            site(0x906CB0, "std::thread::current::current"), lambda u: self.thread
        )
        self.bind(site(0x906100, "std::panicking::set_hook"), self.set_hook)
        self.bind(site(0x8B8FE0, root + "gdext_on_level_init"), self.begin)
        self.bind(site(0x8B9870, root + "gdext_on_level_deinit"), self.end)
        self.bind(site(0x925410, "core::option::unwrap_failed"), self.null)
        if path:
            observe_worker(
                self, "start", lambda u: self.log.append("workers"), stub=True
            )
            self.folded = observe_deinit(
                self, lambda level: self.log.append(f"deinit{level}"), stub=True
            )
            core = self.pick("::print_help_and_exit_if_requested")
            [parse] = {
                p
                for p, n in self.symbols
                if "::derive::Parser>::try_parse_from::" in n
                or n.endswith("::derive::Parser::try_parse_from")
            }
        else:
            core, parse = 0x3B5290, 0x3AAB20
            self.trace(0x420F10, self.wrapper)
            assert self.rq(0x9BAC98) == 0x3C2530
            assert self.rq(0x9BB718) == self.flag
            assert self.rq(0x9BB738) == 0x8B8FE0
            assert self.rq(0x9BB878) == 0x8DBC30
        if path:
            [flush] = {
                p
                for p, n in self.symbols
                if n.startswith("<std::io::stdio::Stdout as ")
                and n.endswith("::Write>::flush")
            }
        else:
            flush = 0x90FB50
            self.trace(0x4361C8, self.wrapper_return)
        self.trace(flush, lambda u: self.log.append("rust_flush"))
        self.trace(core, self.core)
        self.trace(parse, self.parse)

    def bind(self, pc, f):
        assert pc not in self.hooks
        self.hooks[pc] = f
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def trace(self, pc, f):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, *_: f(u), begin=pc, end=pc)

    def ffi(self, u):
        assert (u.reg_read(DI), u.reg_read(SI), u.reg_read(DX) & 255) == (
            self.api,
            self.lib,
            1,
        )
        self.log.append("ffi")

    def set_hook(self, u):
        assert self.rq(u.reg_read(DI)) == 77
        self.log.append("hook")

    def null(self, u):
        if not self.player:
            assert self.rq(u.reg_read(SP)) == 0x436212
        raise ValueError("null userdata")

    def wrapper(self, u):
        sp = u.reg_read(SP)
        assert self.rq(sp) == 0x4361C8
        assert u.reg_read(DI) == u.reg_read(SI) == sp + 15
        assert self.rd(sp + 15, 1) == bytes([self.level])
        assert u.reg_read(DX) == self.user
        self.wrapper_calls += 1

    def wrapper_return(self, u):
        assert u.reg_read(AX) == 0
        self.wrapper_returns += 1

    def begin(self, u):
        assert u.reg_read(SI) == self.user
        level = u.reg_read(DI) & 255
        if level == 0:
            assert self.loaded()
        self.log.append(level)

    def end(self, u):
        level = u.reg_read(DI) & 255
        assert (self.user in self.blocks) == (level != 0)
        if level == 0:
            assert not self.loaded()
        self.log.append(f"end{level}")

    def loaded(self):
        value = self.rd(self.flag, 1)[0]
        assert value in (0, 1)
        return value

    def core(self, u):
        assert self.loaded()
        if not self.player:
            assert self.rq(u.reg_read(SP)) == (
                0x420F7A if self.level == 0 else 0x420F43
            )
        self.log.append("help")

    def parse(self, u):
        cap, p, n = unpack("<3Q", self.rd(u.reg_read(SI), 24))
        assert n <= cap < 100
        args = [Arguments.arg_string(self, p + i * 24) for i in range(n)]
        assert args == self.row["user_args"], ("argv", self.row["case"], args)
        self.log.append("args")

    def host(self, u, name):
        if name == "__cxa_thread_atexit_impl":
            return 0
        if name == "strlen":
            return Arguments.strlen(self, u)
        if name == "getenv":
            return Arguments.getenv(self, u)
        if name == "isatty":
            return 0
        if name == "write":
            fd, p, n = (u.reg_read(r) for r in (DI, SI, DX))
            assert fd in (1, 2)
            if self.broken and fd == 1:
                self.failed_writes += 1
                return -1
            self.output[fd].extend(self.rd(p, n))
            return n
        if name == "__errno_location" and self.broken:
            return self.errno
        if name == "fflush":
            assert not u.reg_read(DI)
            self.log.append("flush")
            return 0
        if name == "_exit":
            assert u.reg_read(DI) == 0
            self.log.append("exit")
            raise EarlyExit
        return super().host(u, name)

    def load(self, previous):
        assert not self.loaded()
        self.log.clear()
        self.wr(self.thread, pack("<Q", 2))
        slot = self.alloc(32)
        self.wr(slot, b"\xcc" * 32)
        assert self.invoke(self.entry, self.api, self.lib, slot) & 255 == 1
        assert self.log == ["ffi", "hook"] and self.rq(self.thread) == 1
        self.minimum, self.user, self.init, self.deinit = unpack(
            "<I4xQQQ", self.rd(slot, 32)
        )
        assert self.minimum == (2 if previous else 0), ("minimum level", self.minimum)
        assert self.blocks[self.user] == (32, 8) and self.rq(self.user) == self.lib
        if self.player:
            for pc, name in (
                (self.init, "ffi_initialize_layer"),
                (self.deinit, "ffi_deinitialize_layer"),
            ):
                prefix = "godot_core::init::" + name
                assert {
                    p
                    for p, n in self.symbols
                    if n in (prefix, prefix + "::<gw2_rebuild::GraphwarExtension>")
                } == {pc}
        else:
            assert (self.init, self.deinit) == (0x4361A0, 0x436240)
        return self.minimum

    def install(self, row):
        self.row = row
        argv = row["argv"]
        v = self.alloc(8 * (len(argv) + 1))
        for i, s in enumerate(argv):
            b = s.encode() + b"\0"
            p = self.alloc(len(b))
            self.wr(p, b)
            self.wr(v + i * 8, pack("<Q", p))
        self.wr(self.argc, pack("<Q", len(argv)))
        self.wr(self.argv, pack("<Q", v))

    def run(self, row, level, *, broken=False):
        self.install(row)
        self.log.clear()
        self.wrapper_calls = self.wrapper_returns = 0
        self.failed_writes = 0
        self.broken = broken
        self.output = {1: bytearray(), 2: bytearray()}
        self.level = level if level < 4 else 2
        loaded = self.loaded()
        route = self.level == 0 or (self.level == 2 and not loaded)
        expect = [0, "help", "args"] if route else []
        exits = route and row["exit"] == 0
        if exits:
            expect += ["rust_flush", "flush", "exit"]
        elif self.level == 2:
            expect += [1, 2] if route else [2]
            if self.player:
                expect.append("workers")
        elif not route:
            expect.append(self.level)
        try:
            self.invoke(self.init, self.user, level)
        except EarlyExit:
            assert exits
        else:
            assert not exits
        assert self.log == expect, (row["case"], level, self.log, expect)
        assert self.wrapper_calls == int(not self.player)
        assert self.wrapper_returns == int(not self.player and not exits)
        assert self.loaded() == (loaded or route)
        expected = row["stdout"].encode() if exits and not broken else b""
        assert self.output[1] == expected, (
            row["case"],
            len(self.output[1]),
            len(expected),
        )
        assert (self.failed_writes > 0) == broken
        signed = unpack("<i", pack("<I", level))[0]
        warning = (
            f"WARNING: unknown initialization level {signed}\n".encode()
            if level > 3
            else b""
        )
        assert self.output[2] == warning, (level, self.output[2])
        return (exits, len(expected))

    def unload(self, level):
        loaded = self.loaded()
        self.log.clear()
        self.invoke(self.deinit, self.user, level)
        assert self.loaded() == (loaded if level else 0)
        observed = self.player and (level == 2 or not self.folded)
        assert self.log == ([f"deinit{level}"] if observed else []) + [f"end{level}"]
        assert self.frees.count(self.user) == int(level == 0)


def trial(path, previous, rows):
    m = Extension(path)
    m.load(previous)
    print("registered", m.minimum, hex(m.init), hex(m.deinit))
    # Direct Core and Scene initialization are separate invocations. Reset
    # only the guest flag between unrelated cases, never within a sequence.
    table = []
    for level in (0, 2):
        runs = []
        for row in rows.values():
            m.wr(m.flag, b"\0")
            runs.append(m.run(row, level))
        table.append(runs)
    assert table[0] == table[1] and sum(x for x, _ in table[0]) == 5
    print(
        "Core/Scene",
        len(table[0]),
        "cases each,",
        sum(n for _, n in table[0]),
        "stdout bytes per route",
    )
    for level in (0, 2):
        m.wr(m.flag, b"\0")
        m.run(rows["help"], level, broken=True)

    m.wr(m.flag, b"\0")
    try:
        m.invoke(m.init, 0, 0)
    except ValueError as e:
        assert str(e) == "null userdata" and not m.loaded()
    else:
        raise AssertionError("accepted null userdata")

    # Keep the loaded bit live through ordinary and deliberately
    # out-of-order callbacks. Core teardown drops the userdata.
    default, help_row = rows["defaults"], rows["help"]
    for level in (1, 3, 2, 2, 4, 0, 0):
        m.run(
            help_row if level in (1, 3, 4) or (level == 2 and m.loaded()) else default,
            level,
        )
    m.unload(2)
    m.run(help_row, 2)
    m.unload(0)
    m.load(previous)
    m.run(default, 0xFFFFFFFF)
    m.unload(0)
    m.load(previous)
    m.run(default, 0)
    m.run(help_row, 1)
    m.run(help_row, 2)
    m.run(help_row, 3)
    for level in (3, 2, 1, 0):
        m.unload(level)
    print(
        "PASS forced write failure, null userdata, cold fallback, warm Scene, repeated Core and reload"
    )


def main():
    images = comparison_images(__doc__)
    rows = [json.loads(line) for line in OUT.read_text().splitlines()]
    assert len(rows) == len(CASES) == 23
    assert all(r["argv"] == ["Graphwar.x86_64", *CASES[r["case"]]] for r in rows)
    rows = {r["case"]: r for r in rows}
    assert set(rows) == set(CASES)
    for path, old in [(None, False), *images.items()]:
        trial(path, old, rows)
        gc.collect()


if __name__ == "__main__":
    main()
