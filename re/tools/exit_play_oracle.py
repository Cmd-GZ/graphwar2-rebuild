#!/usr/bin/env python3
"""Drive exit_play, including module lookup, backend stop branches and writer drop.
Synthetic slots only. Engine, persistence, worker and codec calls are intercepted.
"""

import argparse
import hashlib
import struct
from collections import Counter
from itertools import product

from check_save_level_oracle import ADDR_SAVE_CURRENT_LEVEL, CHECK, HIGH, Gate
from linux_oracle import SHA256
from linux_oracle import _require as need
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RCX as CX,
)
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI,
)
from unicorn.x86_const import (
    UC_X86_REG_RDX as DX,
)
from unicorn.x86_const import (
    UC_X86_REG_RIP as IP,
)
from unicorn.x86_const import (
    UC_X86_REG_RSI as SI,
)
from unicorn.x86_const import (
    UC_X86_REG_RSP as SP,
)

END = 2 * HIGH - 1
MODES = ("MainMenu", "Campaign", "Multiplayer", "PlayerSettings", "Replay")
SCREENS = ("MainMenu", "Campaign", "LanLobby", "MainMenu", "ReplayLobby")
BROKER = bytes(range(32))
PINS = (
    (0x9BAC98, 0x3C2530),
    (0x9BAA48, 0x514EA0),
    (0x9BAA50, 0x515500),
    (0x9BA990, 0x5147F0),
    (0x9BA998, 0x514860),
    (0x9BA958, 0x516370),
    (0x9BA5A0, 0x528070),
    (0x9BAB70, 0x6E0EC0),
    (0x9BAB78, 0x6E0ED0),
    (0x9BA6D0, 0x9252F0),
    (0x9BA870, 0x925410),
    (0x9BA878, 0x925320),
)
ROOT_SRC = "src/graphwar_root_node.rs"
CLIENT_SRC = "src/graphwar_game_client.rs"


class Trap(Exception):
    pass


def q(*words):
    return struct.pack("<" + "Q" * len(words), *words)


class Exit:
    def __init__(self, recorder=True):
        m = self.m = Gate()
        need(hashlib.sha256(m.data).hexdigest() == SHA256)
        need(all(m.rq(got) == target for got, target in PINS))
        r, b = m.root, m.be
        self.mode = r + 0x1704
        self.key = r + 0xB0
        self.video = r + 0xC8
        self.audio = m.rc(512)
        self.rec = m.rc(56)
        need(m.types[0x469C70] == ("GraphwarGameRecorder", 56, 0x46AEA0))
        if recorder:
            m.wq(m.modules + 16, END)
            m.add_module(m.modules, 0x469C70, self.rec)
            m.wq(m.modules + 16, 0)
        self.rec_count = m.rq(self.rec)
        self.owners = (b, m.modules, m.gsm, m.rc_cell, self.rec, self.audio)
        self.counts = [m.rq(a) for a in self.owners]
        self.cmd = m.alloc(9)
        m.wr(self.cmd, b"exit_play")
        self.s = m.alloc(32)
        m.wr(self.s, b"level_4")
        self.v1 = m.alloc(32)
        self.v2 = m.alloc(32)
        m.wr(self.v1, b"video")
        m.wr(self.v2, b"raw")
        m.wr(r + 0x1700, struct.pack("<I", 0x98761234))
        m.wr(r + 0x15E0, BROKER)
        m.wr(r + 0x60, q(0xA012, 0xB345))
        m.wr(r + 0x16D0, q(m.rc_cell))
        self.watch = {
            b + 16: "BE",
            b + 0x1F8: "client",
            b + 24: "replay",
            b + 0x78: "server",
            self.key: "key",
            self.video: "video",
            self.mode: "mode",
            self.mode + 1: "previous",
        }
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=min(self.watch) - 15, end=max(self.watch))
        m.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=self.mode - 15, end=self.mode)
        for addr, event in (
            (CHECK, "gate"),
            (0x46BE70, "state"),
            (0x3AFD95, "winner"),
            (0x5164B0, "get_rec"),
            (0x46AEA0, "lookup_rec"),
            (0x5147F0, "stop_client"),
            (0x514860, "stop_server"),
            (0x3B7860, "video_drop"),
            (0x3B425C, "end"),
        ):
            m.trace(addr, lambda u, pc, e=event: self.record(u, e))
        for addr, event in (
            (ADDR_SAVE_CURRENT_LEVEL, "progress"),
            (0x514EA0, "lan"),
            (0x515500, "broker"),
            (0x41D1F0, "clone_ad"),
            (0x3AF850, "show"),
            (0x3D5740, "save"),
            (0x4BF000, "unmute"),
            (0x516370, "disconnect"),
            (0x5215A0, "drop_client"),
            (0x521930, "drop_replay"),
            (0x44F750, "server_stop"),
            (0x521700, "drop_server"),
            (0x6E0EC0, "writer_40"),
            (0x6E0ED0, "writer_58"),
            (0x528070, "free"),
            (0x9252F0, "panic_mut"),
            (0x925320, "panic_read"),
            (0x925410, "panic_none"),
        ):
            m.hook_funcs[addr] = lambda u, e=event: self.intercept(u, e)

    def refs(self):
        return tuple(-1 if (x := self.m.rq(a + 16)) == END else x for a in self.owners)

    def record(self, u, event):
        m = self.m
        where = u.reg_read(IP)
        if event == "gate":
            need(u.reg_read(DI) == m.root and m.rq(u.reg_read(SP)) == 0x3B3864)
        if event == "get_rec":
            need(u.reg_read(DI) == m.be + 0x1F8)
        if event == "lookup_rec":
            need(u.reg_read(DI) == m.modules + 24)
        if event in ("stop_client", "stop_server"):
            need(u.reg_read(DI) == m.be + 24)
        if event == "video_drop":
            need(u.reg_read(DI) == self.video)
        self.rows.append(
            (
                event,
                hex(where),
                self.refs(),
                m.rq(self.key),
                m.rq(self.video),
                m.rq(self.rec) - self.rec_count,
            )
        )

    def write(self, u, kind, p, n, v, *args):
        if p not in self.watch and not any(p <= a < p + n for a in self.watch):
            return
        names = [k for a, k in self.watch.items() if p <= a < p + n]
        for name in names:
            if name in ("previous", "mode"):
                raise AssertionError((name, hex(u.reg_read(IP))))
            self.record(u, "write_" + name)
            if name == "BE":
                self.be_changes.append((hex(u.reg_read(IP)), v & END))
            if name in ("video", "key"):
                need(v & END == HIGH)
            if name == "client":
                need(v == 0)
            if name == "replay":
                need(v == 2)
            if name == "server":
                need(v == 4)

    def read(self, u, kind, p, n, v, *args):
        if p <= self.mode < p + n:
            self.mode_reads.append(hex(u.reg_read(IP)))

    def intercept(self, u, event):
        m = self.m
        r, b = m.root, m.be
        di, si, dx, cx = (u.reg_read(a) for a in (DI, SI, DX, CX))
        if event == "free":
            need(dx == 1)
            name, n = {self.s: ("key", 7), self.v1: ("video1", 5), self.v2: ("video2", 3)}[di]
            need(si == n)
            event += "_" + name
        self.record(u, event)
        if event in ("panic_mut", "panic_read", "panic_none"):
            p, n, line, col = struct.unpack("<QQII", m.rd(di, 24))
            raise Trap(event, m.rd(p, n).decode(), line, col)
        if event == "show":
            need(di == r + 0x1638)
            self.screen = m.rd(si, dx).decode()
            need(m.rq(cx) == int(self.ad))
            if self.ad:
                need(m.rd(cx + 8, 16) == m.rd(r + 0x60, 16))
            if self.flip is not None:
                m.wr(self.mode, bytes([self.flip]))
            if self.at_show:
                self.at_show()
        if event == "clone_ad":
            need(di == r + 0x60)
            u.reg_write(DX, m.rq(di + 8))
            return m.rq(di)
        if event == "progress":
            need(di == m.rc_cell + 24 and si == self.key)
            n = m.rq(si + 16)
            need(
                (n == 0 and m.rq(si + 8) == 1)
                or (n == 7 and m.rq(si + 8) == self.s and m.rd(self.s, 7) == b"level_4")
            )
        if event == "lan":
            need(di == b + 24 and si == 0x98761234)
            if self.at_lan:
                self.at_lan()
        if event == "broker":
            need(di == b + 24 and m.rd(si, 32) == BROKER)
        if event in ("disconnect", "drop_client"):
            need(di == b + 0x1F8)
        if event == "drop_replay":
            need(di == b + 24)
        if event in ("server_stop", "drop_server"):
            need(di == b + 0x78)
        if event == "server_stop" and self.stop_clears:
            m.wq(di, 4)
        if event == "writer_40":
            need(di == self.video + 0x40)
        if event == "writer_58":
            need(di == self.video + 0x58)
        if event == "save":
            need(di == self.rec + 24)
        if event == "unmute":
            need(di == self.audio + 24 and si == 0)

    def run(
        self,
        mode,
        client=True,
        writer=True,
        audio=True,
        key=7,
        ad=False,
        server=False,
        replay=False,
        previous=6,
        winner=0,
        flip=None,
        at_show=None,
        at_lan=None,
        stop_clears=False,
    ):
        self.rows = []
        self.be_changes = []
        self.mode_reads = []
        self.screen = None
        self.ad = ad
        self.flip = flip
        self.at_show = at_show
        self.at_lan = at_lan
        self.stop_clears = stop_clears
        m = self.m
        r, b = m.root, m.be
        m.wr(self.mode, bytes([mode, previous]))
        m.wr(r + 0x58, q(int(ad)))
        m.wr(self.key, q(HIGH if key is None else key, self.s if key else 1, key or 0))
        m.wr(self.video, q(5 if writer else HIGH, self.v1, 5, 3, self.v2, 3))
        m.wr(b + 0x1F8, q(m.active if client else 0))
        m.wr(b + 24, q(0 if replay else 2))
        m.wr(b + 0x78, q(0 if server else 4))
        m.wr(r + 0x16F0, q(self.audio if audio else 0))
        m.wr(m.gsm + 0x137, bytes([winner]))
        m.steps.clear()
        m.invoke_sparse(0x3B0830, r, self.cmd, 9)
        need(self.screen == SCREENS[mode], self.screen)
        need(m.rq(self.key) == m.rq(self.video) == HIGH)
        need(m.rq(b + 0x1F8) == 0 and m.u32(b + 24) == 2 and m.rq(b + 0x78) == 4)
        need(self.refs() == (0,) * 6)
        need([m.rq(a) for a in self.owners] == self.counts)
        return [r[0] for r in self.rows]


def validate(
    vm,
    mode,
    client=True,
    writer=True,
    audio=True,
    key=7,
    ad=False,
    server=False,
    replay=False,
    previous=6,
    winner=0,
    flip=None,
    stop_clears=False,
):
    events = vm.run(
        mode,
        client,
        writer,
        audio,
        key,
        ad,
        server,
        replay,
        previous,
        winner,
        flip,
        stop_clears=stop_clears,
    )
    reads = ["0x3b2cc9"]
    if client:
        reads.append("0x3b3f57")
    need(vm.mode_reads == reads, vm.mode_reads)
    expected = []
    borrows = []
    if mode == 1:
        expected.append("gate")
        if key is not None and previous == 6:
            expected.append("write_BE")
            if client:
                expected += ["state", "winner"]
            expected.append("write_BE")
            borrows += [("0x3afd3f", 1), ("0x3afdac" if client else "0x3afde9", 0)]
            if client and winner == 0:
                expected.append("progress")
    if mode == 2:
        expected += ["write_BE", "lan", "write_BE", "write_BE", "broker", "write_BE"]
        borrows += [("0x3b37ba", END), ("0x3b37d2", 0), ("0x3b37e8", END), ("0x3b3824", 0)]
    if ad:
        expected.append("clone_ad")
    expected += ["show", "write_BE"]
    if client and (mode if flip is None else flip) in (1, 2):
        expected += ["get_rec", "lookup_rec", "save"]
    if audio:
        expected.append("unmute")
    if key:
        expected.append("free_key")
    expected += ["write_key", "stop_client"]
    if client:
        expected += ["disconnect", "drop_client"]
    expected.append("write_client")
    if replay:
        expected.append("drop_replay")
    expected += ["write_replay", "stop_server"]
    if server:
        expected.append("server_stop")
        if not stop_clears:
            expected.append("drop_server")
    expected += ["write_server", "video_drop"]
    if writer:
        expected += ["writer_40", "writer_58", "free_video1", "free_video2"]
    expected += ["write_video", "write_BE", "end"]
    borrows += [("0x3b3f43", END), ("0x3b4045", 0)]
    need(vm.be_changes == borrows, vm.be_changes)
    need(events == expected, (events, expected))
    before = HIGH if key is None else key
    for ix, (event, pc, refs, key_tag, writer_tag, rec_delta) in enumerate(vm.rows):
        need(key_tag == (before if ix <= events.index("write_key") else HIGH), (event, key_tag))
        need(
            writer_tag == (5 if writer and ix <= events.index("write_video") else HIGH),
            (event, writer_tag),
        )
        need(rec_delta == int(event == "save"), (event, rec_delta))
        be = 0
        if event in ("state", "winner") or pc in ("0x3afdac", "0x3afde9"):
            be = 1
        if (
            event in ("lan", "broker")
            or pc in ("0x3b37d2", "0x3b3824")
            or events.index("show") + 1 < ix < len(events) - 1
        ):
            be = -1
        need(
            refs
            == (
                be,
                int(event in ("state", "lookup_rec")),
                0,
                -int(event == "progress"),
                -int(event == "save"),
                -int(event == "unmute"),
            ),
            (event, refs),
        )
    return events


def negative():
    conflicts = (
        ("lan", 2, "panic_mut", ROOT_SRC, 274, 38),
        ("broker", 2, "panic_mut", ROOT_SRC, 275, 38),
        ("tail", 1, "panic_mut", ROOT_SRC, 286, 66),
        ("modules", 2, "panic_read", CLIENT_SRC, 152, 22),
        ("missing", 1, "panic_none", CLIENT_SRC, 152, 49),
        ("rec", 2, "panic_mut", ROOT_SRC, 291, 78),
        ("audio", 1, "panic_mut", ROOT_SRC, 300, 35),
    )
    for tag, mode, error, path, line, col in conflicts:
        vm = Exit(recorder=tag != "missing")
        m = vm.m
        opts = {}
        if tag == "lan":
            m.wq(m.be + 16, 1)
        elif tag == "broker":
            opts["at_lan"] = lambda: m.wq(m.be + 16, 0)
        elif tag != "missing":
            rc = {"tail": m.be, "modules": m.modules, "rec": vm.rec, "audio": vm.audio}[tag]
            opts["at_show"] = lambda: m.wq(rc + 16, END if tag == "modules" else 1)
        try:
            vm.run(mode, **opts)
        except Trap as e:
            need(e.args == (error, path, line, col), e.args)
            need(not any(row[0] == "write_key" for row in vm.rows))
            print(tag, *e.args)
        else:
            raise AssertionError(tag)
    vm = Exit(recorder=False)
    for mode, client in product(range(5), [False, True]):
        if client and mode in (1, 2):
            continue
        validate(vm, mode, client=client, replay=True)
    print("no recorder and not selected: 8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    options = parser.parse_args()
    vm = Exit()
    cases = 0
    bits = (False, True)
    print(
        "sequence columns: event, PC, refs(backend, modules, game_state, campaign, recorder, audio), key capacity, writer tag, recorder strong delta"
    )
    digest = hashlib.sha256()
    for mode in range(5):
        counts = Counter()
        for args in product(bits, bits, bits, (None, 0, 7), bits, bits, bits):
            events = validate(vm, mode, *args)
            counts.update(events)
            digest.update(repr((mode, args, vm.rows)).encode())
            cases += 1
            if options.trace and args == (True, True, True, 7, True, True, False):
                print(MODES[mode], vm.screen, vm.mode_reads, vm.be_changes)
                for row in vm.rows:
                    print(*row)
        print("counts", MODES[mode], dict(counts))
    print("exit_play slot matrix", cases, digest.hexdigest())
    for mode, flip, client in product(range(5), range(5), bits):
        validate(vm, mode, client=client, flip=flip)
    print("show-time mode writes: 50")
    for mode in range(5):
        validate(vm, mode, server=True, stop_clears=True)
    print("server slot cleared by stop stub: 5")
    for prev, winner, client, key in product(range(8), range(4), bits, (None, 0, 7)):
        validate(vm, 1, client=client, key=key, previous=prev, winner=winner)
    print("campaign gate previous x winner x client x key: 192")
    negative()
    print("OK")


if __name__ == "__main__":
    main()
