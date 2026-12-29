"""Check Godot string lifetimes and first-wins caches without installing a host hook.

Only execute Backtracer::install_panic_log_hook, twice per guest. Replace the
Godot interfaces and Rust panic hook registry with in-memory handles. No panic
callback is entered. No access to files owned by a player or network sockets.
"""

import argparse
import gc
from pathlib import Path

from campaign_dispatch import calls
from campaign_guest import CampaignGuest, words
from gdext_layout import linux_player_layout
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle, LinuxOracle
from panic_hook_oracle import MAC, Trace, elf_targets, mac_targets
from player_machine import CX, DI, DX, SI, player_elf_machines
from windows_machine import WindowsMachine


class Order(Trace):
    def __init__(self, vm):
        self.register = (
            mac_targets(vm.image) if isinstance(vm, MachMachine) else elf_targets(vm)
        )[2]
        self.gd = (
            MAC["2.0.60", vm.image.arch]
            if isinstance(vm, MachMachine)
            else vm.rq(0x8AED10 if isinstance(vm, AndroidOracle) else 0x9BA6B0)
        )
        super().__init__(vm)

    def intercept(self, pc, fn):
        if pc == self.e.rq(self.gd + 0x11E0):
            fn = self.drop_string
        if pc == self.register[4]:
            fn = self.singleton
        super().intercept(pc, fn)

    def watch(self, pc, fn):
        if pc != self.register[-1]:
            return super().watch(pc, fn)

        def once(addr):
            self.events.append("init" + str(1 + len(self.locks)))
            fn(addr)

        super().watch(pc, once)

    def stubs(self):
        callbacks = (
            lambda *_: 1,
            lambda *_: 0,
            self.globalize,
            self.display,
            self.singleton,
            lambda *_: 0,
            self.os_name,
            self.take,
            self.set,
        )
        return zip(self.register[:-1], callbacks, strict=True)

    def singleton(self, *_):
        self.events.append("singleton")
        if self.locks:
            assert self.text(self.locks[0]) == self.initial[0]
        return 2

    def display(self, src, out, *_):
        handle = self.e.rq(src)
        self.events.append(f"convert{handle}")
        return super().display(src, out)

    def drop_string(self, src, *_):
        handle = self.e.rq(src)
        if handle == 2:
            assert list(map(self.text, self.locks)) == self.initial
        self.events.append(f"drop{handle}")
        return 0

    def take(self, *_):
        assert list(map(self.text, self.locks)) == self.initial
        return super().take()


def player_sites(m):
    entry = m.pick("::install_panic_log_hook")
    names = dict(m.symbols)
    inside = [(pc, names[t], t) for pc, _, t in calls(m, entry) if t in names]
    return called_sites(entry, inside)


def called_sites(entry, inside):
    def site(*parts):
        targets = {t for _, name, t in inside if all(p in name for p in parts)}
        assert len(targets) == 1, (parts, targets)
        return targets.pop()

    rtti = [t for _, name, t in inside if name.endswith("::check_rtti")]
    assert len(rtti) == 2
    reg = [
        site("::ProjectSettings as ", "::singleton"),
        rtti[0],
        site("::ProjectSettings", "::globalize_path"),
        site("GString as core::fmt::Display>::fmt"),
        site("::Os as ", "::singleton"),
        rtti[1],
        site("::Os", "::get_name"),
        site("std::panicking::take_hook"),
        site("std::panicking::set_hook"),
        site("::OnceLock<", "::initialize"),
    ]
    assert len(set(reg)) == len(reg)
    return entry, reg


class PlayerOrder(Order):
    def __init__(self, path):
        guest = CampaignGuest(path)
        m = self.e = guest.vm
        self.install, self.register = player_sites(m)
        self.events, self.locks = [], []
        self.path, self.os = "abs/测试/crash_log.txt", "Synthetic OS"
        self.args = [DI, SI, DX, CX]
        self.ret2 = DX
        self.mac = False
        layout = linux_player_layout(m, path, m.pick("::storage::BINDING"))
        guest.binding = layout.binding
        m.wr(guest.binding + layout.live, b"\1")
        guest.engine_stub(0x11E0, lambda u: self.drop_string(u.reg_read(DI)))
        self.old = self.current = m.alloc(16), m.alloc(48)
        self.owners = {}
        for pc, name in m.symbols:
            for parent in ("install_panic_log_hook", "install_panic_log_hook_with"):
                if name in (
                    f"<gw2_rebuild::backtracer::Backtracer>::{parent}::{{closure#0}}",
                    f"gw2_rebuild::backtracer::Backtracer::{parent}::" + "{{closure}}",
                ):
                    self.owners.setdefault(pc, set()).add(parent)
        assert self.owners
        for addr, fn in self.stubs():
            guest.hook(
                addr, lambda u, f=fn: f(*(u.reg_read(r) for r in self.args)) or 0
            )
        self.watch(self.register[-1], self.locks.append)
        self.guest = guest

    def set(self, ptr, vt, *_):
        self.body = self.e.rq(vt + 40)
        assert self.body in self.owners
        return super().set(ptr, vt)

    def take(self, *_):
        assert self.locks == [
            self.e.pick("::backtracer::" + k) for k in ("CRASH_LOG_PATH", "OS_NAME")
        ]
        return super().take()

    def string(self, ptr, text):
        raw = text.encode()
        p = self.guest.make(len(raw), 1)
        self.e.wr(p, raw)
        self.e.wr(ptr, words(len(raw), p, len(raw)))


class WindowsOrder(Order):
    def __init__(self):
        m = self.e = WindowsMachine()
        self.install = m.method(
            ("backtracer", "Backtracer"), "install_panic_log_hook", 0x16E530
        )
        self.events, self.locks = [], []
        self.path, self.os = "abs/测试/crash_log.txt", "Synthetic OS"
        self.args, self.ret2 = m.ARGS, DX
        self.mac = False
        self.allocations = m.memory_imports()
        self.old = self.current = m.alloc(16), m.alloc(48)
        self.body = 0x18016E960
        gd = m.rq(0x1814C5128)
        m.wr(gd + 0x14F0, b"\1")
        drop = m.alloc(8)
        m.wq(gd + 0x11E0, drop)
        self.register = [
            0x1809955C0,
            0x1801490C0,
            0x18009D0E0,
            0x1811A5240,
            0x1809A07B0,
            0x180148AF0,
            0x1809579C0,
            0x181312CA0,
            0x181312B60,
            0x1801D8865,
        ]
        for addr, fn in self.stubs():
            m.hook(addr, fn)
        m.hook(drop, self.drop_string)
        self.watch(self.register[-1], self.locks.append)

    def string(self, ptr, text):
        p, n = self.buf(text)
        self.allocations[p] = n, 1
        self.e.wr(ptr, words(n, p, n))


EXPECTED = "path convert1 drop1 init1 singleton os convert2 init2 drop2 take set"
HELD = "path singleton os convert1 convert2 init1 init2 take set drop2 drop1"


def trial(t, name, previous=False):
    t.initial = [t.path, t.os]
    for i in range(2):
        t.events.clear()
        if i:
            t.path, t.os = "ignored path", "ignored system"
        before = t.current
        t.e.invoke(t.install)
        print(name, hex(t.install), i, *t.events)
        expected = (HELD if previous else EXPECTED).split()
        if i:
            expected = [k for k in expected if not k.startswith("init")]
        assert t.events == expected, (name, t.events, expected)
        if isinstance(t, PlayerOrder):
            method = (
                "install_panic_log_hook_with" if previous else "install_panic_log_hook"
            )
            assert method in t.owners[t.body], (t.owners[t.body], method)
        assert t.current[0] != before[0]
        assert list(map(t.text, t.locks)) == t.initial


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--previous", action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    for factory in (LinuxOracle, AndroidOracle):
        trial(Order(factory()), factory.__name__)
        gc.collect()
    mac = images()
    assert {img.arch for img in mac.values()} == {"x86_64", "arm64"}
    for image in mac.values():
        trial(Order(MachMachine(image, lse=True)), image.arch)
        gc.collect()
    trial(WindowsOrder(), "Windows")
    gc.collect()
    if args.player or args.previous:
        assert set(player_elf_machines(args.player, args.previous).values()) == {62}
    for path in args.player + args.previous:
        trial(PlayerOrder(path), path.parent.name, path in args.previous)
        gc.collect()
    print(
        f"PASS 5 originals, {len(args.previous)} previous and {len(args.player)} candidate players, two installations each"
    )


if __name__ == "__main__":
    main()
