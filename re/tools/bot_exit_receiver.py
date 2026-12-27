#!/usr/bin/env python3
"""Compare pending bot lifetimes at Linux stop_client sites and player root hooks.

Guest clients, registrations, TurnInfo, channels and teardown are real. No worker
runs. A synthetic handle reaches pthread_detach or the player host's retire().
"""

import argparse
import gc
import hashlib
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RBX as BX
from game_client_oracle import HIGH
from linux_oracle import SHA256, _require as check, emu
from module_registration import start_recorder
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom
from player_machine import BotLaunch, DI, SI, SP, IP, module_getter, rustc_196
from state_callbacks_oracle import Probe

OLD = "f9e617527a28ab9c86d7f9bc659fba16d96fbf26fa6a2336176e6b69be8a2b08"
BOT = "::get_module::<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>"
RECORDER = "gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder"
SAVE = f"<{RECORDER}>::save_game"
SAVE_FILES = (
    SAVE + "::<gw2_rebuild::graphwar_game_recorder::GameFiles>",
    SAVE + "::<gw2_rebuild::_scaffold::replay_store::GameFiles>",
)
VIDEO_DROP = "core::ptr::drop_glue::<core::option::Option<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>>"
TOKEN = 31337
# Enter at the load of root.backend and leave at the next independent action.
SITES = {
    0x3A7D03: (0x3A7CE5, 0x3A7D0D),
    0x3B1861: (0x3B1843, 0x3B186B),
    0x3B2E8F: (0x3B2E71, 0x3B2E99),
    0x3B335C: (0x3B333E, 0x3B3366),
    0x3B4024: (0x3B3F30, 0x3B402A),
    0x3B4197: (0x3B4114, 0x3B419D),
}
BUTTONS = ("exit_game_setup", "ok_disconnected", "cancel_connecting")
PLAYER = (
    "GameStateTransitionHost>::on_stop_client",
    "CommandBusHost>::on_stop_client",
    "CommandBusHost>::on_finish_play",
)


def pack(*items):
    return struct.pack(f"<{len(items)}Q", *items)


def rows(m, table, stride):
    ctrl, mask = m.rq(table), m.rq(table + 8)
    check(mask < 128, ("bad mask", mask))
    return [ctrl - stride * (i + 1) for i, t in enumerate(m.rd(ctrl, mask + 1)) if t < 128]


class Client(PlayerRoom):
    def invoke(self, pc, *args):
        if not hasattr(self, "modules"):
            # Both clients receive Some(0.0.0.0:0). No connection is opened.
            check(pc == self.pick(PLAYER_CLIENT_CTOR))
            self.wr(args[1], bytes(32))
        return super().invoke(pc, *args)


class End(Exception):
    pass


class Run:
    def __init__(self, path, site, mode, owner):
        self.site, self.owner, self.mode = site, owner, mode
        self.player = bool(path)
        m = self.m = Client(path, 77) if path else Probe(77)
        self.call = m.invoke if path else m.invoke_sparse
        self.b = m.manager("computer_player_manager") - 24 if path else m.managers[18] - 24
        self.reg = m.rq(m.client + 64)
        check(m.rq(self.reg + 48) == 22 and m.rq(self.b) == 1)
        [slot] = [p for p in rows(m, self.reg + 24, 32) if m.rq(p + 16) == self.b]
        self.vtable = m.rq(slot + 24)
        if mode in (1, 2):
            # The live setup paths optionally install a 23rd module.
            before = {m.rq(p + 16) for p in rows(m, self.reg + 24, 32)}
            if path:
                start_recorder(m)
            else:
                stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
                m.wr(stack + 0x48, m.rd(m.client, 72))
                m.hook(0x515661, lambda _: 0)
                self.call(0x515611, stack=stack)
                m.wr(m.client, m.rd(stack + 0x48, 72))
            check(m.rq(self.reg + 48) == 23)
            [self.recorder] = {m.rq(p + 16) for p in rows(m, self.reg + 24, 32)} - before
            check(m.rq(self.recorder + 48) == self.recorder)
        self.worker()
        # Move the client into an otherwise empty backend. The mock root owns it.
        self.rc, self.root = m.alloc(632), m.alloc(0x1800)
        self.client = self.rc + 0x1F8
        m.wr(self.rc, bytes(632))
        m.wr(self.rc, pack(1, 1, 0, 2))
        self.legacy = not path or rustc_196(path)
        m.wr(self.rc + 0x78, pack(4 if self.legacy else HIGH * 2 - 2))
        m.wr(self.client, m.rd(m.client, 72))
        m.wr(m.client, bytes(72))
        m.wr(self.root, bytes(0x1800))
        offset = 0x1668
        if path:
            if any(name == VIDEO_DROP for _, name in m.symbols):
                # on_finish_play drops Option<GraphwarVideoWriter>. Model None.
                m.wr(self.root + 0xC8, pack(2**64 - 1))
            else:
                offset = 0x168
            if site not in BUTTONS:
                check(struct.pack("<I", offset) in m.rd(m.pick("::" + site), 32), "root backend offset")
        m.wr(self.root + offset, pack(self.rc))
        m.wr(self.root + offset + 0x9C, bytes([mode]))
        self.get = m.pick(BOT) if path else 0x46B460
        if owner != "sole":
            check(self.call(self.get, self.reg + 24) == self.b and m.rq(self.b) == 2)
            self.clone = m.alloc(16)
            m.wr(self.clone, pack(self.b, self.vtable))
            if owner == "reader":
                m.wr(self.b + 16, pack(1))
        self.events = []
        self.observe()

    def hook(self, addr, fn):
        m = self.m
        if self.player:
            m.hooks[addr] = fn
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=addr, end=addr)
        else:
            m.hook(addr, fn)

    def worker(self):
        m = self.m
        # Two Arc headers keep the dummy join handle's allocation alive.
        self.refs = m.alloc(32)
        m.wr(self.refs, pack(2, 1, 2, 1))
        self.handle = pack(self.refs, self.refs + 16, TOKEN)
        starts = []

        def spawn(u):
            p = launcher.job(m, u) if self.player else m.rq(u.reg_read(SP) + 8)
            check(struct.unpack("<6I", m.rd(p + 104, 24)) == (7, 101, 55, 40, 5, 15))
            check(m.rq(p + 32) == 600000 and m.rq(p) == 1)
            starts.append(m.rq(p + 8))
            m.wr(u.reg_read(DI), self.handle)
            return u.reg_read(DI)

        if self.player:
            add = m.pick("::GraphwarComputerPlayerManager>::add_computer_player")
            launcher = BotLaunch(m)
            self.hook(launcher.entry, spawn)
            queue, pump = m.qadd, m.pump
        else:
            add, queue, pump = 0x478FC0, 0x3D3530, 0x3D3630
            self.hook(0x438D20, spawn)
        self.call(add, self.b + 24, 7, 55, 40, 5, 15)
        self.call(pump, m.handler)
        turn = m.alloc(72)
        m.wr(turn, struct.pack("<QII", HIGH + 43, 7, 101).ljust(72, b"\0"))
        self.call(queue, m.queue + 24, turn)
        self.call(pump, m.handler)
        [self.channel] = starts
        [bot] = rows(m, self.b + 48, 120)
        self.tag = bot + 8
        check(m.u32(bot) == 7 and m.u32(bot + 48) == 101)
        check(m.rd(bot + 8, 40) == pack(1, self.channel) + self.handle)
        self.channel_state(True)

    def channel_state(self, alive):
        m, p = self.m, self.channel
        check((m.rq(p + 0x180), m.rq(p + 0x188), m.rq(p + 0x80) & 1) == (1, int(alive), int(not alive)))
        if not self.player:
            n = 2 if alive else 1
            check(m.rd(self.refs, 32) == pack(n, 1, n, 1))

    def event(self, name):
        self.events.append((name, self.m.uc.reg_read(IP)))

    def observe(self):
        m = self.m
        receiver = self.reg + 24
        generic = False

        def save(u):
            check(u.reg_read(DI) == self.recorder + 24, "wrong save_game receiver")
            check(m.rq(self.reg + 16) == 0 and m.rq(self.recorder) == 2)
            check(m.rq(self.recorder + 16) == 2**64 - 1, "save without RefMut")
            if generic:
                check(u.reg_read(SI) == 1, "expected &GameFiles")
            self.event("save")

        def handle(u):
            if self.player:
                check(m.rd(u.reg_read(SI), 24) == self.handle)
            else:
                check(u.reg_read(DI) == TOKEN)
            self.event("handle")
            return 0

        def visit(u, pc, size, name):
            if name == "end":
                raise End
            if name == "recorder":
                check(u.reg_read(DI) == receiver, "wrong recorder lookup receiver")
                check(m.rq(self.reg + 16) == int(receiver == self.reg + 24))
                check(m.rq(self.recorder) == 1 and m.rq(self.recorder + 16) == 0)
            if name == "disconnect":
                check(u.reg_read(DI) == self.client)
                check(m.rq(self.rc + 16) == (2**64 - 1 if self.site else 0))
                if self.mode in (1, 2):
                    check(m.rq(self.recorder) == 1 and m.rq(self.recorder + 16) == 0)
            if name == "manager":
                check(u.reg_read(DI) == self.b + 16)
            if name == "backend" and self.site:
                check(m.rq(u.reg_read(SP)) == self.site + 6)
            self.event(name)
            if name == "panic":
                raise End

        if self.player:
            drop = "drop_in_place" if self.legacy else "drop_glue"
            watch = {
                m.pick("::GraphwarGameClient>::disconnect"): "disconnect",
                m.pick(f"::{drop}::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>"): "drop",
                m.one("core::cell::panic_already_borrowed"): "panic",
            }
            self.hook(m.pick("::bot_workers::Registry>::retire"), handle)
            self.slow = m.pick("::rc::Rc<dyn core::any::Any>>::drop_slow")
            if self.mode in (1, 2):
                getter, receiver = module_getter(m, RECORDER, self.reg, self.client)
                watch[getter] = "recorder"
                [(entry, generic)] = [(p, n != SAVE) for p, n in m.symbols if n in (SAVE, *SAVE_FILES)]
                self.hook(entry, save)
        else:
            check(m.rq(0x9BA990) == 0x5147F0 and m.rq(0x9BA958) == 0x516370)
            check(m.rq(self.vtable) == 0x47CFC0 and m.rq(0x9BBBB8) == 0x526CF0)
            self.slow = 0x526CF0
            watch = {
                0x5147F0: "backend",
                0x516370: "disconnect",
                0x4592D0: "connection",
                0x5215A0: "drop",
                0x46AEA0: "recorder",
                0x480820: "bot",
                0x90C7F0: "detach",
                m.rq(0x9BA6D0): "panic",
            }
            if self.site:
                rel = 0x9BA990 - self.site - 6
                check(m.rd(self.site, 6) == struct.pack("<BBi", 0xFF, 0x15, rel))
                watch[SITES[self.site][1]] = "end"
            [detach] = [p for p, n in m.imports.items() if n.split("@")[0] == "pthread_detach"]
            check(m.rq(0x9BAB48) == 0x90C7F0 and m.rq(0x9BF8E0) == detach)
            del m.imports[detach]
            self.hook(detach, handle)
            self.hook(0x3D5740, save)
        watch.update({self.get: "lookup", m.rq(self.vtable): "manager"})
        for pc, label in watch.items():
            m.uc.hook_add(UC_HOOK_CODE, visit, begin=pc, end=pc, user_data=label)

        def store(u, access, addr, size, value, label):
            check(size == 8, (label, size))
            self.event(f"{label}={value}")

        for addr, label in (
            (self.b, "strong"),
            (self.b + 16, "borrow"),
            (self.reg, "registry"),
            (self.channel + 0x188, "rx"),
            (self.tag, "tag"),
            (self.client, "client"),
        ):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, store, begin=addr, end=addr, user_data=label)
        m.uc.ctl_flush_tb()

    def stop_from_button(self):
        """Enter the real dispatcher and stop after the first backend guard drops."""
        m = self.m
        changes = []
        self.released = False

        def borrow(u, _, addr, size, value, data):
            check(size == 8 and value == (0 if changes else -1), ("button borrow", value, changes))
            changes.append(value)
            if value == 0:
                check(m.rq(self.client) == 0)
                self.released = True

        def after(u, *_):
            if self.released:
                raise End

        m.uc.hook_add(UC_HOOK_MEM_WRITE, borrow, begin=self.rc + 16, end=self.rc + 16)
        token = self.site.encode()
        arg = m.alloc(len(token))
        m.wr(arg, token)
        h = m.uc.hook_add(UC_HOOK_CODE, after)
        try:
            self.call(m.pick("::GraphwarRootNode>::process_button_pressed"), self.root, arg, len(token))
            raise AssertionError("command did not release the client")
        finally:
            m.uc.hook_del(h)

    def run(self, previous):
        m = self.m
        try:
            if self.site in BUTTONS:
                self.stop_from_button()
            elif self.player:
                # The new finish helper also takes save_if_playing. Older builds ignore it.
                self.call(m.pick("::" + self.site), self.root, m.alloc(64), 1)
            elif self.site:
                m.uc.reg_write(BX, self.root)
                self.call(SITES[self.site][0])
                raise AssertionError("root fragment overran stop point")
            else:
                self.call(0x5147F0, self.rc + 24)
        except End:
            if self.events and self.events[-1][0] == "panic":
                check(previous and self.owner == "reader", self.events)
                check(m.rq(self.client) == m.queue and m.rq(self.b + 16) == 1)
                self.channel_state(True)
                return
            if self.site in BUTTONS:
                check(self.released)
            else:
                check(not self.player and self.site and m.uc.reg_read(IP) == SITES[self.site][1])
        self.event("returned")
        check(m.rq(self.client) == 0 and m.u32(self.rc + 24) == 2)
        # The final two Linux calls still hold the backend until stop_server.
        busy = self.site in (0x3B4024, 0x3B4197)
        check(m.rq(self.rc + 16) == (2**64 - 1 if busy else 0))
        if self.owner != "sole":
            check(m.rq(self.b) == 1 and m.rq(self.b + 8) == 2)
            check(m.rq(self.b + 16) == int(self.owner == "reader"))
            check(m.u32(self.tag) == (0xFFFFFFFF if previous else 1), self.events)
            self.channel_state(not previous)
            # Simulate the external owner releasing its Ref and final Rc.
            # Use the registry's original dyn Any vtable for the slow path.
            if self.owner == "reader":
                m.wr(self.b + 16, pack(0))
            m.wr(self.b, pack(0))
            self.call(self.slow, self.clone)
        self.channel_state(False)

    def expected(self, previous):
        held = int(self.owner != "sole")
        names = ["recorder", "save"] if self.mode in (1, 2) else []
        close = ["handle", "rx=0"]
        if previous:
            names += ["lookup", f"strong={held + 2}"]
            if self.owner == "reader":
                return names + ["panic"]
            names += ["borrow=-1", *close, "tag=-1", "borrow=0", f"strong={held + 1}"]
        if self.player:
            names += ["disconnect"]
            destroy = ["manager"] if previous else ["manager", *close]
        else:
            names += ["backend", "disconnect", "connection"]
            destroy = ["manager", "bot", "detach", *close]
        names += ["drop", "registry=0", f"strong={held}"]
        returned = ["client=0", "returned"]
        return names + (returned + destroy if held else destroy + returned)

    def test(self, previous):
        self.run(previous)
        label = hex(self.site) if isinstance(self.site, int) else self.site
        trace = " ".join(f"{n}@{pc:x}" for n, pc in self.events)
        print(label, self.owner, self.mode, trace)
        expected = self.expected(previous)
        check([name for name, _ in self.events] == expected, (trace, expected))


def suite(path=None, previous=False):
    sha = hashlib.sha256(path.read_bytes()).hexdigest() if path else SHA256
    if previous:
        check(sha == OLD, ("unexpected negative control", sha))
    label = "previous" if previous else "player" if path else "Linux"
    print(label, sha)
    count = 0
    sites = PLAYER if previous else (PLAYER[0], *BUTTONS, PLAYER[-1])
    for site in sites if path else (0, *SITES):
        modes = (0, 1, 2) if site in (0x3B4024, PLAYER[-1]) else (0,)
        for mode in modes:
            for owner in ("sole", "held", "reader"):
                Run(path, site, mode, owner).test(previous)
                count += 1
                gc.collect()
    print(label, count, "cases passed")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", type=Path, help="also require the pinned pre-fix behavior")
    p.add_argument("--player", type=Path, help="verify the fixed Linux player with or without video")
    opts = p.parse_args()
    check(__debug__, "assertions required by imported oracles")
    suite()
    if opts.previous:
        suite(opts.previous, previous=True)
    if opts.player:
        suite(opts.player)


if __name__ == "__main__":
    main()
