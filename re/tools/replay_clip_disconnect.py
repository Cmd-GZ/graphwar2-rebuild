#!/usr/bin/env python3
"""Check Linux replay navigation to a recorded disconnect and the next clip command.

Run the guest backend, root dispatch and state transition. Intercept the Godot
screen and label, viewport, writer and media calls. No sockets or output media.
A prior clip is completed on the reference only. The optional player comparison
checks the navigation and teardown. The video comparison supplies the same prior
target at the next button press, and inspects writer presence and control state.
"""

import argparse
import gc
import gzip
import json
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RBX as BX,
    UC_X86_REG_RIP as IP,
)

from unicorn.x86_const import UC_X86_REG_RBP as BP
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


def player(path, data, *, video=False, previous=False, ended=False):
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
    offset = 0x1668 if video else 0x168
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
        assert (m.u32(p + 88), m.u32(m.tick + 64), m.rq(p + 8), m.rd(m.gsm + 288, 1)[0]) == expected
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
    hook("::CommandBusHost>::on_start_video", start)
    hook("::CommandBusHost>::on_disable_replay_buttons", lambda u: ops.append("disable"))
    hook("::CommandBusHost>::on_play_screen_queue_redraw", lambda u: ops.append("redraw"))
    hook("::CommandBusHost>::on_set_hidden_muted", lambda u: ops.append("mute"))
    clock = m.rq(m.tick - 24)
    reads = []

    def cleanup(action):
        ops.append(action)
        if ended:
            reads.append((m.rq(m.tick - 24) - clock, m.rq(m.tick - 8), m.rq(backend + 16)))

    hook("::GraphwarPlayScreenControl>::enable_replay_buttons", lambda u: cleanup("enable"))
    hook(
        "::drop_glue::<core::option::Option<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>>",
        lambda u: cleanup("drop"),
    )
    m.uc.ctl_flush_tb()
    for old in [83913] if ended else [0, 83913]:
        ops.clear()
        m.wr(root + 0xC8, words(MASK))
        m.wr(root + 0x16FC, struct.pack("<I", old))
        press("save_clip")
        print("Video", old, ops, "writer retained", m.rq(root + 0xC8) != MASK)
        assert m.u32(root + 0x16FC) == old
        assert (m.rq(root + 0xC8) == MASK) == (previous or ended)
        assert m.rq(backend + 16) == 0
        if ended:
            assert ops == ["new", "disable", "redraw", "mute", "drop", "enable"], ops
            assert reads == [(0 if previous else 1, 0, MASK)] * 2, reads
            assert m.rq(m.tick - 24) == clock
            print("Player EndingGame", END, "guards at drop/enable", reads)
        else:
            assert ops == ["new", "disable", "redraw", "mute"] + (["drop", "enable"] if previous else [])


def frame_clock(path, summary, held, present, previous=False):
    c = Run(
        path, Case("read", "", op="process", clock=777, paused=True, busy="" if present else "no-client")
    )
    m = c.m
    root = m.alloc(0x1800)
    m.wr(root, bytes(0x1800))
    writeq(m, root + 0x1668, c.obj - 24)
    writeq(m, c.obj - 8, held)
    got = None
    try:
        if path:
            addr = m.pick("::VideoCaptureHost>::current_tick")
            names = [name for pc, name in m.symbols if pc == addr and name.endswith("::VideoCaptureHost>::current_tick")]
            assert len(names) == 1, names
            receiver = root
            if "::RootCaptureProxy as " in names[0]:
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


def clocks(video, old):
    for held in (0, 1, MASK):
        for present in (True, False):
            expected = frame_clock(None, False, held, present)
            assert expected == frame_clock(None, True, held, present)
            if video:
                observed = frame_clock(video, False, held, present)
                assert observed == expected, (held, present, expected, observed)
            if old:
                assert frame_clock(old, False, held, present, True) != expected
            print("Frame clock", held, present, expected)
            gc.collect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    parser.add_argument("--video", type=Path)
    parser.add_argument("--previous-video", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    clocks(args.video, args.previous_video)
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
    for lib, previous in [(args.previous_video, True), (args.video, False)]:
        if lib:
            player(lib, data, video=True, previous=previous)
            player(lib, control, video=True, previous=previous, ended=True)


if __name__ == "__main__":
    main()
