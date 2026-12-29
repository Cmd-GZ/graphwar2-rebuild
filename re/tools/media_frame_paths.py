"""Synthetic media-frame paths in the supplied Linux binary, without button dispatch."""

import argparse
import json
import struct
from pathlib import Path

from screenshot_lifetime import CX, DI, DX, SI, MASK, Probe, words
from replay_capture_oracle import Video


# Synthetic Result<(), io::Error> on the checked Linux builds. ErrorKind::Other
# changed discriminant between 1.96 and 1.99. The inline NotFound value stayed 3.
NOT_FOUND = 3

# Use the real root media prefix. Stubs in replay_capture_oracle.Video implement
# the Godot, encoder, clock, writer, controller and playback boundaries.
def sample(
    label,
    *,
    summary=False,
    delay=None,
    panel=True,
    tick=80,
    waiting=False,
    writer=True,
    deadline=None,
    screen=True,
    error=False,
):
    e = Video(tick, [100, 105, 180], False, error)
    if writer:
        e.wq(e.me + 0xC8, 0)
    if not panel:
        e.wq(e.me + 0x16C8, 0)
    if not screen:
        e.wq(e.me + 0x1650, 0)
    if deadline is not None:
        e.wr(e.me + 0x15D0, struct.pack("<QI", deadline, 0))
    e.wr(e.me + 0x16FC, struct.pack("<I", 105))
    e.wr(e.me + 0x1702, bytes([summary]))
    e.wr(e.me + 0x15C8, struct.pack("<2I", int(delay is not None), delay or 0))

    def control():
        state = e.state()
        return [
            state["countdown"] if state["active"] else None,
            int(state["summary"]),
            int(state["writer"]),
            state["target"],
            None if e.u32(e.me + 0x15D8) == 10**9 else e.rq(e.me + 0x15D0),
        ]

    def mark(_u, pc):
        trace.append([hex(pc), *control()])

    trace = []
    for pc in (
        0x3A5774,
        0x3A6095,
        0x3A60DD,
        0x3A60F0,
        0x3A618F,
        0x3A61AE,
        0x3A648F,
        0x3A658A,
        0x3A65D0,
        0x3A65F1,
        0x3A68AD,
        0x3A69A8,
        0x3A6A06,
        0x3A7748,
        0x3A7ADF,
        0x3A7B33,
        0x3A7E12,
        0x3A7EB7,
        0x3A84FB,
        0x3A88AC,
        0x3A88E9,
        0x3A8AD8,
        0x3A8AE9,
        0x3A8AF3,
    ):
        e.trace(pc, mark)

    before = control()
    e.frame((100, 0), waiting)
    after = control()
    assert after[3] == before[3] == 105
    return dict(
        label=label,
        before=before,
        waiting=waiting,
        tick=tick,
        panel=panel,
        screen=screen,
        error=error,
        ops=e.ops,
        after=after,
        trace=trace,
        logs=e.logs(),
    )


def cases():
    rows = []

    def check(label, ops, state, **kwargs):
        row = sample(label, **kwargs)
        actual = [
            op[0]
            for op in row["ops"]
            if op[0]
            in (
                "add",
                "next",
                "inject",
                "save_png",
                "save",
                "drop",
                "enable",
                "bus_mute",
            )
        ]
        assert (actual, row["after"]) == (ops.split(), state), (label, actual, ops, row)
        rows.append(row)

    check(
        "summary-wait-1", "", [0, 1, 1, 105, None], delay=1, summary=True, waiting=True
    )
    check(
        "summary-wait-0", "", [0, 1, 1, 105, None], delay=0, summary=True, waiting=True
    )
    check("summary-disabled", "", [None, 1, 1, 105, None], summary=True)
    check(
        "summary-no-writer",
        "",
        [1, 1, 0, 105, None],
        summary=True,
        delay=1,
        writer=False,
    )
    check("summary-advance", "add next", [1, 1, 1, 105, None], summary=True, delay=0)
    check(
        "summary-end",
        "add save drop enable",
        [None, 0, 0, 105, 103],
        summary=True,
        delay=0,
        tick=105,
    )
    check(
        "summary-no-panel",
        "add save drop",
        [None, 0, 0, 105, 110],
        summary=True,
        delay=0,
        tick=105,
        panel=False,
        deadline=110,
    )
    check("clip-wait-ignored", "add inject", [None, 0, 1, 105, None], waiting=True)
    check("clip-end", "add save drop enable bus_mute", [None, 0, 0, 105, 103], tick=105)
    check(
        "clip-no-panel",
        "add save drop bus_mute",
        [None, 0, 0, 105, 110],
        tick=105,
        panel=False,
        deadline=110,
    )
    check("clip-plus-pending", "add next add inject", [1, 0, 1, 105, None], delay=1)
    check(
        "clip-plus-pending-end",
        "add save drop enable",
        [None, 0, 0, 105, 103],
        delay=1,
        tick=105,
    )
    check(
        "clip-plus-pending-wait",
        "add save drop enable bus_mute",
        [0, 0, 0, 105, 103],
        delay=1,
        tick=105,
        waiting=True,
    )
    check(
        "clip-plus-screenshot",
        "save_png enable add inject",
        [None, 0, 1, 105, 103],
        delay=0,
    )
    check("clip-double-decrement", "add inject", [0, 0, 1, 105, None], delay=2)
    check(
        "screenshot-no-panel",
        "save_png",
        [None, 0, 0, 105, 103],
        writer=False,
        delay=0,
        panel=False,
    )
    check(
        "summary-after-expiry",
        "add save drop enable",
        [None, 0, 0, 105, 103],
        summary=True,
        delay=0,
        tick=108,
        deadline=99,
        error=True,
    )
    check(
        "summary-no-screen",
        "next",
        [1, 1, 1, 105, None],
        summary=True,
        delay=0,
        screen=False,
    )
    check("clip-no-screen", "inject", [None, 0, 1, 105, None], screen=False)
    return rows


def frame_abi(m, root):
    """The active frame borrows five root fields in these Linux builds."""
    if any(n.endswith("::RecordingFrame>::current_tick") for _, n in m.symbols):
        fields = words(*(root + off for off in (0xC8, 0x1638, 0x1668, 0x16FC, 0x16B0)))
        return "::RecordingFrame>", fields
    return "::VideoCaptureHost>", None


class FrameProbe(Probe):
    """Execute a real optimized player process up to the first button_rx read."""

    def __init__(self, path):
        super().__init__(path)
        m = self.m
        assert self.hi == self.root + 0x1500, "requires the video player"
        self.backend, self.audio = m.alloc(0x500), m.alloc(0x200)

        def hook(suffix, cb):
            self.hook(m.pick(suffix), cb)

        interface, self.frame_fields = frame_abi(m, self.root)

        def clock(u):
            if self.frame_fields is not None:
                assert m.rd(u.reg_read(DI), len(self.frame_fields)) == self.frame_fields
            return self.tick

        hook(interface + "::current_tick", clock)
        hook(interface + "::add_video_frame", self.add)
        # Intercept the outermost surviving call. The host, the former
        # generic writer and the current writer have different ABIs.
        host = (
            "<gw2_rebuild::graphwar_root_node::GraphwarRootNode as "
            "gw2_rebuild::graphwar_root_node::VideoCaptureHost>::write_video"
        )
        writer = "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::write_video"
        callbacks = {
            host: self.save_video,
            f"{writer}::<{host}::{{closure#1}}>": self.save_writer,
            writer: self.save_direct,
        }
        names = {n for _, n in m.symbols if n in callbacks}
        assert names, "missing video writer boundary"
        for name in sorted(names):
            self.hook(m.one(name), callbacks[name])
        hook(
            "::GraphwarReplayPlayer>::go_to_next_checkpoint",
            lambda u: self.note("next"),
        )
        hook(
            "::GraphwarReplayPlayer>::inject_events",
            lambda u: self.note("inject", u.reg_read(SI), u.reg_read(DX)),
        )

        # Keep the live mute calculation and intercept the engine bus methods.
        def server(u):
            u.reg_write(DX, 1002)
            return 2

        def bus(u):
            assert m.rd(u.reg_read(DI), 16) == words(2, 1002)
            assert self.arg(u, SI, DX) == "Master"
            return 17

        def mute(u):
            assert m.rd(u.reg_read(DI), 16) == words(2, 1002)
            assert m.rq(self.audio + 16) == MASK
            assert u.reg_read(SI) == 17
            return self.note("bus_mute", u.reg_read(DX))

        hook("::AudioServer as godot_core::obj::traits::Singleton>::singleton", server)
        hook("::AudioServer>::get_bus_index::<&str>", bus)
        hook("::AudioServer>::set_bus_mute", mute)
        drops = m.sites(
            "core::ptr::drop_glue::<core::option::Option<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>>"
        )
        for site in drops:
            self.hook(site, self.drop_writer)
        m.uc.ctl_flush_tb()

    def add(self, u):
        if self.frame_fields is None:
            assert u.reg_read(DI) == self.root and self.m.rq(u.reg_read(SI)) == 3
        else:
            assert self.m.rd(u.reg_read(DI), len(self.frame_fields)) == self.frame_fields
            assert self.m.rq(u.reg_read(SI)) == 3
        return self.note("add")

    def take_path(self, u, arg, length):
        # Earlier builds passed a str slice from the caller's allocation.
        # Newer builds pass an owned String, dropped by the stubbed writer.
        m = self.m
        slot = u.reg_read(arg)
        if slot in m.blocks:
            assert 0 < u.reg_read(length) <= m.blocks[slot][0]
            return self.arg(u, arg, length)
        cap, ptr, size = struct.unpack("<3Q", m.rd(slot, 24))
        assert 0 < size <= cap and m.blocks.get(ptr) == (cap, 1)
        text = self.rust(slot)
        m.discard(ptr, cap, 1)
        return text

    def save_video(self, u):
        assert u.reg_read(DI) == self.root
        self.note("save", self.take_path(u, SI, DX))
        return NOT_FOUND if self.failed else 0

    def save_direct(self, u):
        # The writer itself takes an owned String and returns io::Result<()>.
        assert u.reg_read(DI) == self.root + 0xC8 and self.m.rq(self.root + 0xC8) != MASK
        assert u.reg_read(SI) not in self.m.blocks, "expected an owned video path"
        self.note("save", self.take_path(u, SI, DX))
        return NOT_FOUND if self.failed else 0

    def save_writer(self, u):
        # Result<(), String> is returned indirectly. Ok has a reserved capacity.
        m, out = self.m, u.reg_read(DI)
        assert u.reg_read(SI) == self.root + 0xC8 and m.rq(self.root + 0xC8) != MASK
        self.note("save", self.take_path(u, DX, CX))
        if self.failed:
            message = b"test error"
            n = len(message)
            ptr = self.writer_error = m.new(n, 1)
            m.wr(ptr, message)
            m.wr(out, words(n, ptr, n))
        else:
            m.wr(out, words(MASK))
        return out

    def drop_writer(self, u):
        assert u.reg_read(DI) == self.root + 0xC8
        return self.note("drop")

    def note(self, *args):
        self.record(*args)
        return 0

    def state(self):
        m = self.m
        ctl = self.control()
        return [
            ctl.countdown,
            m.rd(self.root + 0x1702, 1)[0],
            int(m.rq(self.root + 0xC8) != MASK),
            m.u32(self.root + 0x16FC),
            None if ctl.deadline is None else ctl.deadline[0],
        ]

    def record(self, *args):
        super().record(*args)
        if args[0] in ("add", "save", "drop", "next", "inject", "enable", "bus_mute"):
            self.points.append([args[0], *self.state()])

    def replay(self, row):
        m, r = self.m, self.root
        self.reset(pictures="/tmp/图", screen=row["screen"], panel=row["panel"])
        self.points = []
        self.tick = row["tick"]
        self.failed = row["error"]
        self.writer_error = None
        delay, summary, writer, target, deadline = row["before"]
        m.wr(self.backend, bytes(0x500))
        m.wr(self.audio, bytes(0x200))
        m.wr(self.audio + 0xE9, b"\x01")
        m.wr(self.backend + 24, words(1, 13))
        m.wr(self.backend + 0x70, words(self.tick))
        m.wr(self.backend + 0x1F8, words(1))
        m.wr(r + 0x1668, words(self.backend))
        m.wr(r + 0x16F0, words(self.audio))
        if writer:
            m.wr(r + 0xC8, words(0))
        m.wr(r + 0x15C8, struct.pack("<II", int(delay is not None), delay or 0))
        if deadline is not None:
            m.wr(r + 0x15D0, struct.pack("<QI", deadline, 0))
        m.wr(r + 0x16FC, struct.pack("<I", target))
        m.wr(r + 0x1702, bytes((summary, row["waiting"])))
        assert self.state() == row["before"]
        step = self.step(((100, 0), (100, 0)))
        assert self.state() == row["after"], (row["label"], self.state(), row["after"])
        assert step.after.waiting == row["waiting"]
        assert m.rq(self.backend + 16) == m.rq(self.audio + 16) == 0

        def project(ops):
            results = []
            for op, *args in ops:
                op = {"dir": "system_dir", "png": "save_png", "expire": "clear"}.get(
                    op, op
                )
                if op in ("instant", "release", "os", "system", "refresh"):
                    continue
                if op == "add" or (op == "debug" and self.failed):
                    args = []
                results.append([op, *args])
            return results

        expected = project(row["ops"])
        got = project(op for op, _ in step.calls)
        assert got == expected, (row["label"], got, expected)
        if not self.failed:
            assert list(step.logs) == row["logs"], (
                row["label"],
                step.logs,
                row["logs"],
            )
        else:
            assert any("Error saving clip Err(" in str(op) for op, _ in step.calls)
            assert any(" = Err(" in log for log in step.logs)
            if self.writer_error is not None:
                assert self.writer_error in m.frees and self.writer_error not in m.blocks
                assert any('kind: Other, error: "test error"' in log for log in step.logs)
            else:
                assert any(" = Err(Kind(NotFound))." in log for log in step.logs)
        markers = {
            "0x3a648f": "add",
            "0x3a68ad": "add",
            "0x3a7748": "save",
            "0x3a84fb": "save",
            "0x3a7adf": "drop",
            "0x3a88ac": "drop",
            "0x3a65d0": "next",
            "0x3a6a06": "inject",
            "0x3a60dd": "enable",
            "0x3a7e12": "enable",
            "0x3a8ad8": "enable",
            "0x3a7eb7": "bus_mute",
        }
        want = [[markers[pc], *state] for pc, *state in row["trace"] if pc in markers]
        assert self.points == want, (row["label"], self.points, want)
        return len(want)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    player = FrameProbe(args.player) if args.player else None
    rows = cases()
    n = 0
    for row in rows:
        if args.trace:
            print(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
        if player:
            n += player.replay(row)
    print("Linux frames", len(rows), "paired control observations", n)


if __name__ == "__main__":
    main()
