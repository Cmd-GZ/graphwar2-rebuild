#!/usr/bin/env python3
"""Check Linux replay navigation to a recorded disconnect and the next clip command.

Run the guest backend, root dispatch and state transition. Intercept the Godot
screen and label, viewport, writer and media calls. No sockets or output media.
A prior clip is completed on the reference only. The optional player comparison
checks the navigation and teardown. The video comparison supplies the same prior
target at the next button press and follows the Image through backend cleanup.
--early-video expects the old split size query and early Image release.
--previous-video checks the earlier writer and clock differences with startup stubbed.
"""

import argparse
import gc
import gzip
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RBX as BX,
    UC_X86_REG_RIP as IP,
)

from unicorn.x86_const import UC_X86_REG_RBP as BP
from video_target_order import Startup
from media_frame_paths import frame_abi
from gdext_layout import linux_player_layout
from screenshot_lifetime import HASH, player_shift
from player_machine import DI, SP, client_process_entry
from replay_injection_scope import Case, Run, Stopped, writeq
from eval_oracle import linux_math_symbol
from gen_test_expectations3 import verify_corpus
from linux_oracle import REF_DIR, emu
from player_client_machine import PlayerRoom
from replay_capture_oracle import Video
from replay_player_oracle import Backend, DX, SI, SNAPSHOT, replay, tables

CASE = "1784121825"
TABLES = dict(checkpoints=[83649, 83873, 86581], clips=[83354, 83913, 86581])
END = (86581, 86581, 204, 6)
FRAMES = [(83649, 83649, 178, 5), (83873, 83873, 181, 5), (86581, 86581, 204, 7)]
MASK = (1 << 64) - 1
DROP = "::drop_glue::<core::option::Option<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>>"


class Original(Video, Backend):
    """Share a guest across the media oracle and the original 22-module backend."""

    def __init__(self):
        super().__init__(0, [], False, False)
        self.root = self.me
        self.back = self.backend - 24
        self.client = self.backend + 0x1E0
        self.player = self.backend
        self.wq(self.root + 0x1668, self.back)
        self.wr(self.root + 0x1705, b"\x08")
        self.instant = divmod(self.timer, 10**9)
        # Remove the media oracle's replay stubs and the backend oracle's button
        # exit hooks. Enter complete commands, including UTF-8 matching.
        for pc in (
            0x3D7270,
            0x516450,
            0x46AA50,
            0x3D61A0,
            0x3D68B0,
            0x3D6A40,
            0x3B425C,
            0x3B21A0,
            0x3A6A16,
        ):
            del self.hook_funcs[pc]
        self.screens = []
        self.trace(0x3A8A10, lambda u, _: u.reg_write(IP, 0xDEADBEEF))
        # Intercept only obtaining and setting the disconnect text in Godot.
        self.trace(0x3A73D2, lambda u, _: u.reg_write(IP, 0x3A7528))
        self.hook(0x3AF850, lambda u: self.screens.append(self.rd(u.reg_read(SI), u.reg_read(DX)).decode()))
        self.framepos = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        self.actions = []
        for pc, tag in [(0x516370, "disconnect"), (0x5215A0, "client"), (0x521930, "player")]:
            self.trace(pc, lambda u, pc, label=tag: self.actions.append(label))

    def button(self, name):
        assert name == "save_clip"
        # The same engine calls run during frame capture. Observe only the button.
        events = []
        target = self.u32(self.root + 0x16FC)
        size, release = self.rq(0x9BAA58), self.rq(0x9BA8B8)
        assert size == 0x8B6FB0
        size_impl, release_impl = self.hook_funcs[size], self.hook_funcs[release]
        slot = self.back + 16

        def observe(u, event, callback):
            assert self.rq(slot) == 0
            handle = self.rq(u.reg_read(DI))
            events.append((event, handle, len(self.ops), self.u32(self.root + 0x16FC)))
            return callback(u)

        def borrow(u, access, addr, width, value, _):
            assert width == 8
            events.append(("backend", value & MASK))

        self.hook_funcs[size] = lambda u: observe(u, "size", size_impl)
        self.hook_funcs[release] = lambda u: observe(u, "release", release_impl)
        watch = self.uc.hook_add(UC_HOOK_MEM_WRITE, borrow, begin=slot, end=slot + 7)
        try:
            state = super().button(name)
        finally:
            self.uc.hook_del(watch)
            self.hook_funcs[size], self.hook_funcs[release] = size_impl, release_impl
        # First pause the replay, then resolve the target in a second borrow.
        assert events == [
            ("release", 2, 3, target),
            ("size", 3, 3, target),
            ("backend", MASK),
            ("backend", 0),
            ("backend", MASK),
            ("backend", 0),
            ("release", 3, len(self.ops), state["target"]),
        ], events
        assert self.ops[:4] == [["viewport"], ["texture"], ["image"], ["new", 33, 31, 0]]
        return state

    def advance(self):
        d = self.step("frame", 0)
        self.uc.reg_write(BX, self.me)
        self.wq(self.framepos + 0xA8, self.me)
        self.invoke_sparse(0x3A6B74, stack=self.framepos)
        assert self.rd(self.me + 0x1705, 1) == bytes([d["state"]])
        assert self.rq(self.backend - 8) == 0
        return d["tick"], d["clock"], d["cursor"], d["state"]

    def valid_clip(self):
        self.ops = []
        start = self.button("save_clip")
        assert start["writer"] and start["target"] == 83913
        for n in range(41):
            self.frame((100, n))
            k = self.state()
            assert ["add", 5] in k["ops"] and k["target"] == 83913
            assert k["writer"] == (n < 40)
            self.snapshot("clip", 0)
            self.advance()
        assert any(o[0] == "save" for o in k["ops"])

    def check(self, data, prior, *, ended=False):
        opened = self.start(data)
        assert all(opened[key] == values for key, values in TABLES.items())
        assert self.advance() == FRAMES[0]
        assert self.state()["target"] == 0
        for i in (1, 2):
            if prior and i == 2:
                self.valid_clip()
            key = "⏭".encode()
            p = self.alloc(len(key))
            self.wr(p, key)
            self.invoke_sparse(0x3B0830, self.me, p, len(key))
            assert self.snapshot("next", 0)["tick"] == FRAMES[i][0]
            assert self.advance() == (END if ended and i == 2 else FRAMES[i])
        if ended:
            self.completed()
            return
        assert self.screens == ["PlayScreen"] * (2 if prior else 1)
        assert self.actions == ["disconnect", "client", "player"]
        assert self.rq(self.client) == 0 and self.rq(self.player) == 2
        old = 83913 if prior else 0
        assert self.state()["target"] == old
        self.ops = []
        k = self.button("save_clip")
        assert k["writer"] and k["target"] == old
        assert ["hidden", 1] in k["ops"] and ["enable"] not in k["ops"]
        frames = []
        for i in range(2):
            self.frame((101, i))
            k = self.state()
            assert k["writer"] == bool(old)
            names = [op[0] for op in k["ops"]]
            expected = ["viewport", "texture", "image", "add"] if old or not i else []
            if not old and not i:
                expected += ["system_dir", "mkdir", "save", "drop", "expire", "debug", "enable", "bus_mute"]
            assert names == expected, (old, i, names)
            frames.append(names)
        print("Linux", CASE, FRAMES, self.actions, "target", old, frames)

    def completed(self):
        # Same cursor but a normal terminal status. A live clock with no later clip.
        assert self.rq(self.client) and self.rq(self.player) == 1 and not self.actions
        baseline = self.rq(self.tick - 24)
        reads = []

        def observe(u, pc):
            reads.append(
                (self.rq(self.tick - 24) - baseline, self.rq(self.tick - 8), self.rq(self.back + 16))
            )

        for pc in (0x3B1CC0, 0x3B42BD, 0x3B42EC, 0x3B431A, 0x3B433E, 0x3B434B):
            self.trace(pc, observe)
        self.ops = []
        state = self.button("save_clip")
        assert state["target"] == 83913 and not state["writer"]
        assert state["ops"][-3:] == [["drop"], ["enable"], ["hidden", 0]]
        assert reads == [(1, 0, MASK)] * 4 + [(0, 0, MASK), (0, 0, 0)], reads
        self.frame((101, 0))
        assert not self.state()["ops"]
        print("Linux EndingGame", END, "clock handle and backend guard retained during cleanup")


def words(*items):
    return struct.pack(f"<{len(items)}Q", *items)


class Clip(Startup):
    """Attach the engine and writer boundaries to the already advanced player."""

    def __init__(self, m, path, root, backend, panel, ops, cleanup):
        self.m, self.root, self.backend, self.panel = m, root, backend, panel
        self.original = self.summary = False
        self.w, self.h, self.none = 33, 31, MASK
        self.hi = root + player_shift(m, m.pick("::GraphwarRootNode>::request_permissions_result"))
        assert self.hi == root + 0x1500
        self.ops, self.cleanup = ops, cleanup
        self.trace, self.strings = self, []
        self.layout = linux_player_layout(m, path)
        m.wr(self.layout.binding + self.layout.live, b"\x01")
        drop = m.alloc(8)
        m.wr(self.layout.binding + 0x11E0, words(drop))
        self.hook(drop, lambda u: 0)
        for pc in {pc for pc, n in m.symbols if n.endswith(">>::check_rtti")}:
            self.hook(pc, lambda u: 0)
        self.screen_map(m.sites(HASH)[0])
        m.wr(self.hi + 0x138, words(self.ctrl, 7, 6, 1))
        self.endpoints()
        for name, callback in (
            ("get_size", self.size),
            ("get_width", self.width),
            ("get_height", self.height),
        ):
            for pc in {p for p, n in m.symbols if n.endswith("::Image>::" + name)}:
                self.hook(pc, callback)
        self.hook(m.pick("::GraphwarVideoWriter>::new"), self.new)
        self.borrows = []
        slot = backend + 16
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.borrow, begin=slot, end=slot + 7)

    def borrow(self, u, access, addr, width, value, _):
        assert width == 8
        self.borrows.append((value & MASK, len(self.ops)))

    def add(self, name, *args):
        if name in ("drop", "enable"):
            self.cleanup(name)
        elif name == "release":
            (handle,) = args
            self.ops.append({2: "release-texture", 3: "release-image"}[handle])
        else:
            assert args == ((0,) if name == "new" else ()), (name, args)
            self.ops.append(name)

    def check(self, ended, early):
        expected = ["viewport", "texture", "image", "release-texture"]
        expected += ["get_width", "get_height"] if early else ["get_size"]
        expected.append("new")
        if early:
            expected.append("release-image")
        expected += ["disable", "redraw", "mute"]
        pause = len(expected)
        if ended:
            expected += ["drop", "enable"]
        target_done = len(expected)
        if not early:
            expected.append("release-image")
        assert self.ops == expected, ("clip lifetime", self.ops, expected)
        assert self.borrows == [
            (MASK, pause), (0, pause), (MASK, pause), (0, target_done)
        ], ("clip borrows", self.borrows)
        assert self.m.rq(self.panel + 16) == 0


def root_offset(machine, video):
    """Check the root layout before placing or reading the backend handle."""
    shift = player_shift(machine, machine.pick("::GraphwarRootNode>::request_permissions_result"))
    if shift != (0x1500 if video else 0):
        raise ValueError("wrong player layout: --player requires no video codecs, --video requires codecs")
    return 0x168 + shift


def player(path, data, *, video=False, previous=False, early=False, ended=False):
    m = PlayerRoom(path, 12345)
    for name in ("sin", "cos", "log", "exp", "tan", "log10"):
        m.rounding[name] = linux_math_symbol(m.libm, name)
    root, backend = m.alloc(0x1800), m.alloc(632)
    p, core = backend + 24, backend + 0x1F8
    buttons = m.pick("::GraphwarRootNode>::process_button_pressed")
    m.wr(backend, words(2, 1, 0, 2))
    m.wr(core, m.rd(m.client, 72))
    m.wr(m.client, bytes(72))
    m.client, m.handler, m.modules = core, core + 8, core + 64
    offset = root_offset(m, video)
    m.wr(root + offset, words(backend))
    m.wr(root + offset + 0x9C, b"\x04\xff")
    if video:
        m.wr(root + 0xC8, words(MASK))
        m.wr(root + 0x15D8, b"\xff" * 4)
    raw, vec = m.new(len(data) * 80, 8), m.alloc(24)
    m.wr(vec, words(len(data), raw, len(data)))
    decode = m.pick("::GraphwarEvent>::deserialize")
    for i, (tick, event) in enumerate(data):
        buf, dst = m.alloc(len(event)), raw + i * 80
        m.wr(buf, event)
        m.invoke(decode, dst, buf, len(event))
        assert m.rq(dst) < (1 << 63) + 74
        m.wr(dst + 72, struct.pack("<I", tick))
    m.invoke(m.pick("::GraphwarReplayPlayer>::new"), p, vec)
    assert tables(m, p) == TABLES

    def press(cmd):
        text = cmd.encode()
        buf = m.alloc(len(text))
        m.wr(buf, text)
        m.invoke(buttons, root, buf, len(text))

    process, receiver = client_process_entry(m)
    args = (core,) if receiver == DI else (m.alloc(12), core)
    m.invoke(m.pick("::GraphwarReplayPlayer>::go_to_next_checkpoint"), p, core)
    for i, expected in enumerate(FRAMES[:2] + [END] if ended else FRAMES):
        if i:
            press("⏭")
        m.invoke(m.pick("::GraphwarReplayPlayer>::process"), p, core)
        m.invoke(process, *args)
        actual = m.u32(p + 88), m.u32(m.tick + 64), m.rq(p + 8), m.rd(m.gsm + 288, 1)[0]
        assert actual == expected, (i, actual, expected)
    if ended:
        assert m.rq(core) and m.rq(p) == 1
    else:
        # The live scene tests automatic dispatch. Here call the individual stop hook.
        m.invoke(m.pick("::GameStateTransitionHost>::on_stop_client"), root)
        assert m.rq(core) == 0 and m.rq(p) == 2
        print("Player", CASE, FRAMES, "client and player released")
    if not video:
        return

    ops = []

    def hook(suffix, fn):
        # The optimized library can retain several copies of the writer destructor.
        sites = {pc for pc, symbol in m.symbols if symbol.endswith(suffix)}
        assert sites and (len(sites) == 1 or "drop_glue" in suffix)
        for pc in sites:
            m.hooks[pc] = fn
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

    def start(u):
        assert u.reg_read(SI) & 255 == 0
        m.wr(root + 0xC8, words(64))
        ops.append("new")
        return 1

    panel = m.alloc(1024)
    m.wr(panel, words(2, 1, 0))
    m.wr(root + 0x16C8, words(panel))
    # No audio controller in this paired path. The reference observes mute.
    hook("::CommandBusHost>::on_disable_replay_buttons", lambda u: ops.append("disable"))
    hook("::CommandBusHost>::on_play_screen_queue_redraw", lambda u: ops.append("redraw"))
    hook("::CommandBusHost>::on_set_hidden_muted", lambda u: ops.append("mute"))
    clock = m.rq(m.tick - 24)
    reads = []

    def cleanup(action):
        ops.append(action)
        if ended:
            reads.append((m.rq(m.tick - 24) - clock, m.rq(m.tick - 8), m.rq(backend + 16)))

    if previous:
        # Historical cleanup and shared-clock variant. Its old video stub provides
        # no evidence on the frame scope.
        hook("::CommandBusHost>::on_start_video", start)
        hook("::GraphwarPlayScreenControl>::enable_replay_buttons", lambda u: cleanup("enable"))
        hook(DROP, lambda u: cleanup("drop"))
    else:
        clip = Clip(m, path, root, backend, panel, ops, cleanup)
        hook(DROP, clip.drop)
    m.uc.ctl_flush_tb()
    for old in [83913] if ended else [0, 83913]:
        ops.clear()
        if not previous:
            clip.borrows.clear()
        m.wr(root + 0xC8, words(MASK))
        m.wr(root + 0x16FC, struct.pack("<I", old))
        press("save_clip")
        print("Video", old, ops, "writer retained", m.rq(root + 0xC8) != MASK)
        assert m.u32(root + 0x16FC) == old
        assert (m.rq(root + 0xC8) == MASK) == (previous or ended)
        assert m.rq(backend + 16) == 0
        if previous:
            assert ops == ["new", "disable", "redraw", "mute", "drop", "enable"], ops
        else:
            clip.check(ended, early)
        if ended:
            assert reads == [(0 if previous else 1, 0, MASK)] * 2, reads
            assert m.rq(m.tick - 24) == clock
            print("Player EndingGame", END, "guards at drop/enable", reads)


def frame_clock(path, summary, held, present, previous=False):
    c = Run(
        path, Case("read", "", op="process", clock=777, paused=True, busy="" if present else "no-client")
    )
    m = c.m
    root = m.alloc(0x1800)
    m.wr(root, bytes(0x1800))
    offset = root_offset(m, True) if path else 0x1668
    writeq(m, root + offset, c.obj - 24)
    writeq(m, c.obj - 8, held)
    got = None
    try:
        if path:
            interface, fields = frame_abi(m, root)
            suffix = interface + "::current_tick"
            addr = m.pick(suffix)
            names = [name for pc, name in m.symbols if pc == addr and name.endswith(suffix)]
            assert len(names) == 1, names
            receiver = root
            if fields is not None:
                assert "::VideoFrame as " in names[0], names[0]
                receiver = m.alloc(len(fields))
                m.wr(receiver, fields)
            elif "::RootCaptureProxy as " in names[0]:
                # Older players stored the root reference after the frame snapshot.
                receiver = m.alloc(0x50)
                writeq(m, receiver + 0x40, root)
            else:
                assert "::GraphwarRootNode as " in names[0], names[0]
            got = m.invoke(addr, receiver) & 0xFFFFFFFF
        else:
            start = 0x3A64F6 if summary else 0x3A6914
            stop = (0x3A658A if present else 0x3A7BFF) if summary else (0x3A69A8 if present else 0x3A6E98)
            m.uc.reg_write(BX, root)
            m.uc.reg_write(SP, emu.STACK + emu.STACK_SZ - 0x7000)
            m.uc.emu_start(start, stop, count=80000)
            assert m.uc.reg_read(IP) == stop
            got = m.uc.reg_read(BP) & 0xFFFFFFFF
    except Stopped:
        pass
    panic = c.panic and c.panic[:4]

    conflict = held == MASK if previous else bool(held)
    assert bool(panic) == conflict, (panic, c.trace)
    if conflict:
        reason = "shared" if previous else "exclusive"
        assert panic[:2] == (reason, "src/graphwar_root_node.rs") and not c.backend_borrows
        if not path:
            assert panic[2:] == ((1004, 74) if summary else (1078, 66))
    else:
        assert got == (777 if present else 0)
        assert c.backend_borrows == [held + 1 if previous else MASK, held]
    return got, tuple(c.trace)


def clocks(videos, old):
    for held in (0, 1, MASK):
        for present in (True, False):
            expected = frame_clock(None, False, held, present)
            assert expected == frame_clock(None, True, held, present)
            for video in videos:
                observed = frame_clock(video, False, held, present)
                assert observed == expected, (held, present, expected, observed)
            if old:
                assert frame_clock(old, False, held, present, True) != expected
            print("Frame clock", held, present, expected)
            gc.collect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, help="ordinary player without video codecs")
    parser.add_argument("--video", type=Path, help="current video player, one size query and late release")
    parser.add_argument(
        "--early-video", type=Path, action="append", default=[],
        help="unstripped player with separate width and height and early Image release",
    )
    parser.add_argument(
        "--previous-video", type=Path, help="older writer cleanup and shared frame clock",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    videos = [*args.early_video, *([args.video] if args.video else [])]
    clocks(videos, args.previous_video)
    files, _ = verify_corpus(SNAPSHOT)
    assert CASE in files
    path = SNAPSHOT / CASE
    ticks = [json.loads(line)["tick"] for line in gzip.decompress(path.read_bytes()).splitlines()]
    data = list(zip(ticks, replay(path), strict=True))
    assert len(data) == 205
    for prior in (False, True):
        Original().check(data, prior)
    assert data[-1] == (86581, b'{"GameStateInfo":{"game_state":"Disconnected"}}')
    control = data[:-1] + [(86581, data[-1][1].replace(b"Disconnected", b"EndingGame"))]
    Original().check(control, True, ended=True)
    if args.player:
        player(args.player, data)
    for lib in args.early_video:
        player(lib, data, video=True, early=True)
        player(lib, control, video=True, early=True, ended=True)
    for lib, previous in [(args.previous_video, True), (args.video, False)]:
        if lib:
            player(lib, data, video=True, previous=previous)
            player(lib, control, video=True, previous=previous, ended=True)


if __name__ == "__main__":
    main()
