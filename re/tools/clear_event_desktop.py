"""Run tag 39 to return in three desktop releases and unstripped Windows player DLLs.

Substitute the module lookup, memset and Apple mutex imports. Read the real
queue result. Use --previous only for the known extra read after release.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import unpack
from unicorn import UC_HOOK_MEM_WRITE, arm64_const as arm
from desktop_history import releases, release_path, RUST
from desktop_methods import mac_inputs, apple, ordinary
from desktop_history_vm import (
    BASE,
    EVENT,
    WEAK,
    MANAGER,
    MASK,
    LOOKUP,
    HANDLER,
    Image,
    call_resolver,
    mac_stubs,
    local_image,
)
from desktop_effect_history import Trial, q, END, SP, QUEUE, BUFFER, RING, NAMES
from effect_replacement_history import ARG, CALLER
from linux_history_names import command
from macos_machine import load_segments
from parser_boundaries import machine
from pending_state_history import check_platform, check_producer
from remote_dispatch_vm import payload

CLEAR = ("graphwar_obstacle_manager", "GraphwarObstacleManager", "clear_obstacles")
ARC, LOCK, GRID, SIZE = BASE + 0x8600, BASE + 0x8700, BASE + 0x20000, 600_000
PC = {
    ("w60", "x86_64"): (0x18019B180, 0x18019B1B2, 0x180103D52),
    ("m60", "x86_64"): (0x18C970, 0x18C991, 0x19526C),
    ("m60", "arm64"): (0x91BBC, 0x91BE8, 0x98CE8),
}


def windows(path, player):
    crate = "gw2_rebuild" if player else "graphwarrust"
    img = local_image(
        path, owners=[key[:2] for key in (HANDLER, CLEAR, NAMES[0])], player_crate=crate
    )
    assert img.win and img.arch == "x86_64"
    if player:
        check_producer("win96", path.read_bytes())
        check_platform(img, "win96", path)
    img.tag = "player" if player else "w60"
    [img.entry] = img.names[HANDLER]
    names = command("nm", "-C", "--defined-only", path)
    drop = f"core::ptr::drop_in_place<{crate}::graphwar_event::GraphwarEvent>"

    def named(needle):
        return {
            int(row[0], 16)
            for line in names.splitlines()
            if len(row := line.split(None, 2)) == 3
            and row[1] in ("T", "t")
            and row[2] == needle
        }

    [img.fill] = named("memset")
    img.drops = named(drop)
    assert img.drops
    return img


def originals():
    table = releases()
    for tag in ("w60", "m60"):
        row = table[tag]
        path = release_path(row, RUST)
        data = path.read_bytes()
        assert sha256(data).hexdigest() == row["rust_sha256"]
        if tag == "w60":
            yield windows(path, False)
            continue
        for arch, blob in mac_inputs(data, tag).items():
            names = ordinary(apple(blob, False), False)
            vm = machine(arch == "arm64")
            if arch == "arm64":
                vm.ctl_set_cpu_model(arm.UC_CPU_ARM64_MAX)
            load_segments(vm, blob)
            [pc] = names[HANDLER]
            yield Image(tag, arch, vm, names, pc, None, 0, "original")


def word(u, addr):
    return unpack("<Q", u.mem_read(addr, 8))[0]


class Clear(Trial):
    caller = ARG

    def __init__(self, img):
        super().__init__(img)
        self.called = call_resolver(img, self.md)
        self.stubs = mac_stubs(
            img, {"_memset", "_pthread_mutex_lock", "_pthread_mutex_unlock"}
        )
        self.u.mem_map(GRID, (SIZE + 4095) & -4096)
        self.handles.append(
            self.u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=EVENT, end=EVENT + 71)
        )

    def read(self, u, op, addr, n, value, _):
        assert (addr, n) == (EVENT, 8)
        self.mark("read")

    def write(self, u, op, addr, n, value, _):
        assert addr + n <= EVENT or addr >= EVENT + 72
        role = {MANAGER: "strong", MANAGER + 16: "manager", QUEUE + 16: "queue"}.get(
            addr
        )
        if role:
            assert n == 8
            self.mark((role, value & MASK))

    def mark(self, what):
        self.steps.append(what)
        self.pcs.append(self.u.reg_read(self.pc))

    def step(self, u, pc, n, _):
        if self.stubs.get(pc) in ("_pthread_mutex_lock", "_pthread_mutex_unlock"):
            assert u.reg_read(self.args[0]) == LOCK
            assert self.locked == (self.stubs[pc] == "_pthread_mutex_unlock")
            self.locked = not self.locked
            u.reg_write(self.ret, 0)
            if self.img.arm:
                u.reg_write(self.pc, u.reg_read(arm.UC_ARM64_REG_LR))
            else:
                sp = u.reg_read(self.sp)
                u.reg_write(self.sp, sp + 8)
                u.reg_write(self.pc, word(u, sp))
            return
        dst = self.called(pc, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def respond(value):
            u.reg_write(self.ret, value)
            u.reg_write(self.pc, pc + n)

        if a == WEAK:
            assert dst in self.img.names[LOOKUP]
            self.mark("lookup")
            respond(MANAGER)
        elif a == MANAGER + 24:
            assert dst in self.img.names[CLEAR]
            self.mark("clear")
        elif a == LOCK and not self.img.win:
            return  # Run the two Rust wrappers up to the imports.
        elif a == GRID:
            assert (
                dst == self.img.fill if self.img.win else self.stubs[dst] == "_memset"
            )
            assert (b & 255, c) == (255, SIZE)
            self.mark("fill")
            u.mem_write(a, b"\xff" * SIZE)
            respond(a)
        elif a == QUEUE + 24:
            assert dst in self.img.names[NAMES[0]] and SP - 4096 < b < SP
            assert u.mem_read(b, 8) == payload(39)[:8]
            assert word(u, QUEUE + 16) == word(u, MANAGER + 16) == MASK
            held = word(u, ARC + 16) == 1 if self.img.win else self.locked
            assert held, "clear must publish under the obstacle lock"
            self.mark("enqueue")
        else:
            assert a == EVENT and self.img.win and dst in self.img.drops, (
                hex(pc),
                hex(a),
                hex(dst),
            )
            self.mark("drop")

    def check(self, staged, previous):
        # The manager owns a different queue from the immediate caller.
        self.steps, self.pcs, self.writes = [], [], []
        self.queued_read = self.locked = False
        u = self.u
        u.mem_write(EVENT, payload(39))
        u.mem_write(ARG, q(CALLER))
        caller = q(3, 1, 1, 4, ARG + 0x1000, 0, 0, 4, ARG + 0x2000, 0, 0)
        u.mem_write(CALLER, caller)
        u.mem_write(MANAGER, q(2, 1, 0, MANAGER, QUEUE, WEAK, ARC))
        head = q(1, 1, 0) if self.img.win else q(1, 1, LOCK, 0)
        image = head + q(SIZE, GRID, SIZE)
        u.mem_write(ARC, image)
        u.mem_write(GRID, bytes(SIZE))
        u.mem_write(QUEUE, q(3, 1, 0, 4, RING, 0, 0, 4, BUFFER, 0, staged))
        for ptr in (RING, BUFFER):
            u.mem_write(ptr, b"\x88" * 288)
        self.dispatch()
        assert u.reg_read(self.pc) == END and not self.locked
        expected = [
            "read",
            "lookup",
            ("manager", MASK),
            "clear",
            "fill",
            ("queue", MASK),
            "enqueue",
            ("queue", 0),
            ("manager", 0),
            ("strong", 1),
        ]
        assert self.queued_read and u.mem_read(EVENT, 72) == payload(39)
        if previous:
            expected.extend(("drop", "read"))
        assert self.steps == expected, (self.img.tag, self.steps)
        assert (
            u.mem_read(ARC, len(image)) == image
            and u.mem_read(GRID, SIZE) == b"\xff" * SIZE
        )
        assert (
            u.mem_read(MANAGER, 24) == q(1, 1, 0)
            and u.mem_read(CALLER, len(caller)) == caller
        )
        assert u.mem_read(QUEUE, 88) == q(
            3, 1, 0, 4, RING, 0, int(not staged), 4, BUFFER, staged, staged
        )
        active, idle = (BUFFER, RING) if staged else (RING, BUFFER)
        assert u.mem_read(active, 8) == payload(39)[:8]
        assert (
            u.mem_read(active + 72, 216) == b"\x88" * 216
            and u.mem_read(idle, 288) == b"\x88" * 288
        )
        return (self.img.entry, self.pcs[0], self.pcs[6], *self.pcs[10:])


def run(img, previous=False):
    test = Clear(img)
    try:
        first = test.check(0, previous)
        assert test.check(1, previous) == first
        if img.tag != "player":
            assert first == PC[img.tag, img.arch]
        print(img.tag, img.arch, "ring+buffer", *map(hex, first))
    finally:
        test.close()


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__ or not (args.player or args.previous):
        ap.error("assertions and at least one Windows DLL required")
    seen = set()
    for img in originals():
        run(img)
        seen.add((img.tag, img.arch))
    assert seen == set(PC)
    for label, paths in (("previous", args.previous), ("player", args.player)):
        for path in paths:
            print(label, sha256(path.read_bytes()).hexdigest())
            run(windows(path, True), label == "previous")


if __name__ == "__main__":
    main()
