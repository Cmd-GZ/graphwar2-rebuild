#!/usr/bin/env python3
"""Compare Linux x86-64 setup icon callback order and borrow lifetimes in Unicorn.

The client receives synthetic mode and lock events. Texture handles, button
callbacks and visibility are stand-ins. No chat text, users or real signals.
Cache and presence indices 0..6 correspond to BUTTONS; tag7 is the popup.
L, M, T, S and B identify loader, modes, turns, state and backend.
"""

import argparse
import gc
import itertools
import struct
from collections import Counter
from hashlib import sha256
from pathlib import Path

from linux_oracle import REF_DIR, SHA256, emu
from player_machine import DI, IP, SI, SP, player_elf_machines
from setup_mode_oracle import FLAGS, MODES, Options, packets
from setup_options_pair import Setup
from setup_pair import BUTTONS, OBJ, q
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ


class MissingIcon(Exception):
    pass


class Icons(Setup):
    def run(self, method, **kwargs):
        assert method == "ready"
        kwargs["present"] = BUTTONS
        return super().run(method, **kwargs)

    def __init__(self, path):
        super().__init__(path)
        m = self.m
        self.info = []
        self.perturb = None
        self.force = None
        self.popup = False
        if self.original:
            registry = {m.types[k][0]: rc for _, k, _, rc in m.registry}
            self.cells = [
                self.loader,
                registry["GraphwarModeManager"],
                registry["GraphwarTurnManager"],
                registry["GraphwarGameStateManager"],
                self.backend,
            ]
            chat = 0x47EA80
        else:
            self.cells = [
                self.loader,
                *(
                    m.manager(k + "_manager") - 24
                    for k in ("mode", "turn", "game_state")
                ),
                self.backend,
            ]
            chat = m.pick(
                "::hash_one::<&gw2_rebuild::graphwar_texture_loader::ChatTextures>"
            )
        Options.populate(self, 11, chat, range(3))
        m.wr(self.loader + 24 + 0x260, q(142, 2, 141, 2))
        for k in (141, 142, 211, 212, 213):
            self.tnames[k] = "extra" + str(k)
        m.wr(self.scene + 0xF8, q(1, *OBJ))
        m.wr(self.scene + 0x1F6, b"\1")
        self.install(
            m.rq(0x9BAA20) if self.original else 0,
            "::CanvasItem>::is_visible",
            self.read_popup,
        )
        self.keys = []
        for _, pc, _, name, _ in MODES:
            if not self.original:
                module = "turn" if name == "Turn" else "mode"
                pc = m.pick(
                    f"::hash_one::<&gw2_rebuild::graphwar_{module}_manager::{name}Mode>"
                )
            self.keys.append(pc)
        self.keys.append(chat)
        for p in set(self.keys):
            self.hook(p, self.observe, True)
        self.install(
            0x462C10,
            "::GraphwarTurnManager>::get_turn_mode",
            lambda u: self.record(u, "turn"),
            True,
        )
        self.watch = {}
        for name, rc in zip(("L", "M", "T", "S", "B"), self.cells):
            self.watch[rc + 16] = name + "guard"
            self.watch[rc] = name + "rc"
        for i, offset in enumerate(FLAGS + [0x1F6]):
            self.watch[self.scene + offset] = "cache" + str(i)
        for i, offset in ((0, 0x19), (1, 0x1A), (3, 0x18)):
            self.watch[self.cells[1] + 24 + offset] = "value" + str(i)
        self.watch[self.cells[3] + 24 + 286] = "value4"
        for i in range(7):
            self.watch[self.scene + 0x18 + 32 * i] = "tag" + str(i)
        self.watch[self.scene + 0xF8] = "tag7"

        def action(u, acc, addr, size, value, data):
            name = self.watch.get(addr)
            if name is not None:
                v = (
                    int.from_bytes(m.rd(addr, size), "little")
                    if acc == UC_MEM_READ
                    else value
                )
                if name.endswith("rc") and acc == UC_MEM_READ:
                    return
                self.info.append(
                    (
                        name,
                        "R" if acc == UC_MEM_READ else "W",
                        size,
                        v,
                        hex(u.reg_read(IP)),
                    )
                )

        for start, end in [
            (self.scene, self.scene + 0x1FF),
            *((a, a + 0x150) for a in self.cells),
        ]:
            m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, action, begin=start, end=end
            )

        def go(u):
            self.info.clear()

        self.hook(self.entries["process"], go, True)
        m.uc.ctl_flush_tb()
        self.slots = [m.rd(self.scene + 0x18 + 32 * i, 32) for i in range(7)] + [
            m.rd(self.scene + 0xF8, 24)
        ]
        assert all(v[:8] == q(1) for v in self.slots)

    def mask(self, n):
        for i, v in enumerate(self.slots):
            self.m.wr(self.scene + 0x18 + 32 * i, v if n & (1 << i) else bytes(len(v)))

    def fill(self, omit):
        for i, (_, _, _, _, lst) in enumerate(MODES):
            Options.populate(
                self, i, self.keys[i], [k for k in range(len(lst)) if k != omit]
            )
        self.info.clear()

    def cached(self):
        return tuple(self.m.rd(self.scene + i, 1)[0] for i in FLAGS + [0x1F6])

    def unwrap(self, u):
        p = u.reg_read(DI)
        m = self.m
        name = m.rd(m.rq(p), m.rq(p + 8))
        line, column = struct.unpack("<II", m.rd(p + 16, 8))
        assert name == b"src/graphwar_texture_loader.rs", name
        self.record(u, "unwrap", line, column)
        raise MissingIcon()

    def read_popup(self, u):
        self.record(u, "popup", self.popup)
        if self.force is not None:
            self.wr(self.scene + 0x1F6, bytes([self.force]))
        return int(self.popup)

    def guards(self):
        return tuple(self.m.rq(p + 16) for p in self.cells)

    def record(self, u, op, *args):
        self.info.append((op, self.guards(), *args, hex(self.m.rq(u.reg_read(SP)))))

    def icon(self, u):
        super().icon(u)
        self.record(u, "write", *self.writes[-1])
        if self.perturb:
            i = BUTTONS.index(self.writes[-1][0])
            self.wr(
                self.scene + (FLAGS[i] if i < 5 else 0x1F6), bytes([0 if i < 5 else 2])
            )

    def texture_ref(self, u, add):
        self.record(u, "ref" if add else "release", self.m.rq(u.reg_read(DI)))
        return super().texture_ref(u, add)

    def observe(self, u):
        i, off = divmod(u.reg_read(DI) - self.loader - 0x38, 48)
        assert not off and i in (0, 1, 2, 3, 11), (i, off)
        key = self.m.rd(u.reg_read(SI), 1)[0]
        self.record(u, "key", i, key)


def run(path, trace=False):
    u = Icons(path)
    traces = {}

    def sample(name, values, mask=255, state=1, popup=False, visible=True):
        u.mask(mask)
        if state is not None:
            u.wr(u.scene + 0x1F6, bytes([state]))
        u.popup = popup
        before = u.cached()
        missing = False
        try:
            u.refresh(*packets(values, "")[:5], visible=visible)
        except MissingIcon:
            missing = True
        assert missing == (name == "absent-chat")
        traces[name] = [r[:-1] for r in u.info]
        if trace and name in ("rearm", 3, "absent-chat"):
            print("sample", name, before, "to", u.cached())
            for item in u.info:
                print(*item)
        if missing:
            return
        assert u.guards() == (0,) * 5, (name, u.guards())
        after = u.cached()
        if name == "rearm":
            assert after == (0,) * 6 and len(u.writes) == 7
        if name == "second":
            assert before == (0,) * 6 and after == (*on, 0)
            assert [i for i, _ in u.writes] == list(BUTTONS[:5])
        if name == "miss1":
            assert after == (*on, 0)
            assert u.writes == [(BUTTONS[4], 142), (BUTTONS[5], 211), (BUTTONS[6], 211)]
        if name in ("back", "before-open", "external"):
            assert u.writes == [(BUTTONS[5], 211), (BUTTONS[6], 211)], (name, u.writes)
        if name == "external":
            assert after[:5] == before[:5]
        if name == "before-closed":
            assert not u.writes

    on = (1,) * 5
    off = (0,) * 5
    for i, values in enumerate(
        itertools.product(*(range(len(m[-1])) for m in MODES), range(2))
    ):
        sample(i, values, state=i % 3, popup=(i // 3) % 2)
    u.fill(1)
    sample("miss0", off)
    sample("miss1", on)
    u.fill(-1)
    sample("back", on)
    sample("back0", off)
    sample("back1", on)
    sample("external", off, visible=False)
    sample("external-return", off)
    for i in range(256):
        for off0 in FLAGS:
            u.wr(u.scene + off0, b"\0")
        sample("mask" + str(i), on, mask=i)
    sample("reset", off)
    u.perturb = True
    sample("rearm", on)
    u.perturb = False
    sample("second", on, state=None)
    u.force = 0
    sample("before-closed", on)
    u.force = 1
    sample("before-open", on, state=0)
    u.force = None
    Options.populate(u, 11, u.keys[-1], [1, 2])
    sample("absent-chat", on)
    return traces


def project(ref, eager):
    """Express the two fixed codegen differences and choose the popup read policy explicitly."""
    for index, row in enumerate(ref):
        if row[0] == "tag0":
            assert row[1:3] == ("R", 4) and row[3] in (0, 1)
            yield ("tag0", "R", 1, row[3])
        elif row[:2] == ("cache5", "R"):
            assert ref[index - 1][0] == "popup"
            if eager or not ref[index - 1][2]:
                yield row
        elif row[0] == "unwrap":
            assert row[2:] == (145, 47)
            yield (*row[:2], 278, 31)
        else:
            yield row


def compare(ref, actual, eager):
    assert ref.keys() == actual.keys()
    for label, rows in ref.items():
        for pos, (want, got) in enumerate(
            itertools.zip_longest(project(rows, eager), actual[label])
        ):
            assert want == got, (label, pos, want, got)


def reject(ref):
    pristine = {k: list(project(v, False)) for k, v in ref.items()}
    compare(ref, pristine, False)

    def trial(name, rows, eager=False):
        try:
            compare(ref, {**pristine, name: rows}, eager)
        except AssertionError:
            return
        raise AssertionError(f"missed {name} mutation")

    rows = pristine["rearm"]
    i = rows.index(("cache0", "W", 1, 1))
    assert rows[i + 1][0] == "key"
    trial("rearm", rows[:i] + [rows[i + 1], rows[i]] + rows[i + 2 :])
    i = next(j for j, r in enumerate(rows) if r[0] == "write")
    trial(
        "rearm", rows[:i] + [("write", (1, 0, 0, 0, 1), *rows[i][2:])] + rows[i + 1 :]
    )
    trial("rearm", rows[:i] + [rows[i + 1], rows[i]] + rows[i + 2 :])
    trial("miss1", [r for r in pristine["miss1"] if r[:2] != ("cache3", "W")])
    trial("rearm", rows, True)
    print(
        "PASS 5 negative controls: cache timing, guard, release timing, missing texture, visible popup"
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--trace", action="store_true")
    cli.add_argument("--negative", action="store_true")
    cli.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="control that skips chat state while the popup is visible",
    )
    cli.add_argument(
        "--eager",
        type=Path,
        action="append",
        default=[],
        help="candidate expecting a chat state read for visible popups",
    )
    a = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    if not a.player and not a.eager:
        cli.error("provide --player or --eager")
    assert all(m == 62 for m in player_elf_machines(a.player, a.eager).values())
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux original", SHA256)
    ref = run(None, a.trace)
    entries = [r for v in ref.values() for r in v]
    counts = Counter(r[0] for r in entries)
    assert len(ref) == 461 and len(entries) == 29661
    assert (
        counts["tag0"] == 460 and sum(r[0] == "popup" and r[2] for r in entries) == 96
    )
    print("original", len(ref), "frames", len(entries), "steps", dict(counts))
    if a.negative:
        reject(ref)
    for eager, paths in ((False, a.player), (True, a.eager)):
        for path in paths:
            gc.collect()
            actual = run(path, a.trace)
            compare(ref, actual, eager)
            print(
                "PASS",
                len(actual),
                "frames",
                sum(map(len, actual.values())),
                "steps",
                "popup policy",
                "eager" if eager else "short-circuit",
            )


if __name__ == "__main__":
    main()
