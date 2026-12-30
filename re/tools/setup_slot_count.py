#!/usr/bin/env python3
"""Probe update_soldiers and its actual caller with simulated Godot children.

Use the real team table, owner filter, icon loop and guard releases. Only the
direct-call stress cases override the loaded count or the engine's length.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
import re
from unittest.mock import patch

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_MEM, X86_OP_REG, X86_REG_RSP, X86_REG_RDI
from unicorn import x86_const
from linux_oracle import REPO_ROOT, REF_DIR, SHA256, _require as check, emu
from player_machine import DI, SP, player_elf_machines
from setup_row_handles import Run
from setup_pair import q

PID = 7
ICON = ("SkinIcon", "FaceIcon", "HatIcon", "EmptyIcon")
CONTAINER = "SoldierIconContainer"
SKINS = ("yellow", "regular_eyes", "soldier_helmet")
I32 = 1 << 31
EDGE = (I32 - 1, I32, I32 + 1, I32 + 3, I32 + 4, (1 << 32) - 1, (1 << 32) + 2)


def scene():
    for team in (1, 2):
        name = f"team{team}_entry.tscn"
        raw = (REPO_ROOT / "re/recovered-src" / name).read_bytes()
        check(raw == (REPO_ROOT / "client/scenes/screens" / name).read_bytes(), name)
        nodes = []
        for line in raw.decode().splitlines():
            if line.startswith("[node "):
                attrs = dict(re.findall(r'(\w+)="([^"]+)"', line))
                nodes.append((attrs["name"], attrs.get("type"), attrs.get("parent")))
        check(nodes.count((CONTAINER, "HBoxContainer", ".")) == 1)
        slots = [(n, ty) for n, ty, p in nodes if p == CONTAINER]
        check(slots == [("MarginContainer" + i, "MarginContainer") for i in ("", "2", "3", "4", "5")], slots)
        for child, _ in slots:
            icons = [(n, ty) for n, ty, p in nodes if p == CONTAINER + "/" + child]
            check(icons == [(name, "TextureRect") for name in ICON], icons)


def find_len(m, pc):
    # Find the first vector collection after the team lookup and hash group
    # extraction. Validate the sret pointer and actual lengths on every call.
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    body = iter(cs.disasm(bytes(m.rd(pc, 0x500)), pc))
    next(i for i in body if i.mnemonic == "pmovmskb")
    init = next(i for i in body if i.mnemonic == "lea" and i.operands[0].reg == X86_REG_RDI)
    src = init.operands[1]
    check(src.type == X86_OP_MEM and src.mem.base == X86_REG_RSP and src.mem.index == 0)
    off = src.mem.disp
    collect = next(i for i in body if i.mnemonic == "call")
    for i in body:
        if i.mnemonic != "mov" or i.operands[0].type != X86_OP_REG:
            continue
        dst, src = i.operands
        if src.type != X86_OP_MEM or src.mem.base != X86_REG_RSP or src.mem.disp != off + 16:
            continue
        check(not src.mem.index and src.size in (4, 8) and dst.size == src.size)
        reg = getattr(x86_const, "UC_X86_REG_" + i.reg_name(dst.reg).upper())
        return collect.address, off, i.address, i.address + i.size, src.size, reg
    raise AssertionError("no count read")


def bits(team, count, steps):
    # Independent closed form. Truncate once before a mathematical progression.
    value = (count - 4 * (team == 1) + I32) % (I32 * 2) - I32
    return "".join("1" if value + i * (1 if team == 1 else -1) > 0 else "0" for i in range(steps))


def expect(out, team, count, lens):
    n = len(lens) - 1
    check(all(j < k for j, k in enumerate(lens[:-1])) and lens[-1] <= n)
    expected = [("find", CONTAINER), ("children",)]
    for j, bit in enumerate(bits(team, count, n)):
        expected.extend([("len", lens[j]), ("slot", j)])
        for k, key in enumerate(ICON):
            expected.extend([("find", key), ("visible", key, int(bit) ^ (k == 3))])
            if k < 3:
                expected.append(("texture", key, SKINS[k]))
    expected.extend([("len", lens[-1]), ("drop.children",)])
    check(out == expected, (out[:5], team, count, lens))


class Slots(Run):
    def __init__(self, path, mode):
        super().__init__(path)
        m = self.m
        self.mode = mode
        self.row_ptr = m.alloc(16)
        self.nodes[self.row_ptr] = "row123"
        self.entry = 0x4C2EF0 if self.original else m.pick("::GraphwarSetupControl>::update_soldiers")
        collect, self.off, self.read_pc, after, self.width, self.reg = find_len(m, self.entry)
        self.hook(collect, self.collect, True)
        self.hook(self.read_pc, self.read, True)
        self.hook(after, self.loaded, True)
        self.install(0x8AF300, "::Node>::get_children_full", self.children)
        self.install(0x8BC750, "::AnyArray>::len", self.length)
        m.uc.ctl_flush_tb()
        self.totals = [0, 0, 0, 0]

    def collect(self, u):
        self.vec = u.reg_read(DI)
        check(self.vec == u.reg_read(SP) + self.off)
        self.order.append("vec")

    def read(self, u):
        check(self.vec == u.reg_read(SP) + self.off and self.m.rq(self.vec + 16) == self.effective)
        check(self.m.rq(self.vec) >= self.n)
        data = self.m.rq(self.vec + 8)
        check(sorted(self.m.u32(data + 4 * i) for i in range(self.n)) == list(range(101, 101 + self.n)))
        self.order.append("read")

    def loaded(self, u):
        check(u.reg_read(self.reg) == self.effective)
        if self.override is not None:
            u.reg_write(self.reg, self.override % (1 << (8 * self.width)))

    def edit(self, cut):
        if self.cut == cut:
            check(self.m.rq(self.vec) >= 7 and self.m.rq(self.vec + 16) == self.n == 7)
            self.effective = 2
            self.m.wr(self.vec + 16, q(self.effective))

    def children(self, u):
        self.edit("children")
        self.order.append("children")
        self.log("children")
        return 0

    def length(self, u):
        if self.cut:
            # Undo the local count change before the actual traversal and drop.
            check(self.order[-1] in ("children", "read") and self.m.rq(self.vec + 16) == 2)
            self.m.wr(self.vec + 16, q(self.n))
            check(self.m.rq(self.vec + 16) == self.n)
            self.cut = None
        self.slots = next(self.lens)
        self.log("len", self.slots)
        return self.slots

    def log(self, *args):
        if args == ("find", CONTAINER):
            self.edit("find")
            self.order.append("find")
        super().log(*args)

    def run(self, team, count, events=None, lens=(5,) * 6, override=None, cut=None):
        self.lens, self.n, self.override, self.order = iter(lens), count, override, []
        self.cut, self.effective = cut, count
        self.events = []
        if events is None:
            self.call(self.entry, PID, self.row_ptr, 2, self.refs[2], self.loader + 24)
        else:
            self.step(events)
        check([self.m.rq(p + 16) for p in self.refs] == [0] * len(self.refs))
        tags = [(e[2], e[3]) for e in self.events if e[0] == "trace"]
        if events is not None and team == 0:
            check(("query.team", PID) in [t for t, _ in tags])
            check(not self.order and not any(t[0] in ("soldiers", "slot", "new", "visible") for t, _ in tags))
            return []
        order = {
            "early": ["vec", "read", "find", "children"],
            "middle": ["vec", "find", "read", "children"],
            "late": ["vec", "find", "children", "read"],
        }
        check(self.order == order[self.mode], (self.mode, self.order))
        check(next(self.lens, None) is None and self.slot is None and not self.converting)
        (start,) = [i for i, (t, _) in enumerate(tags) if t == ("find", CONTAINER)]
        (end,) = [i for i, (t, _) in enumerate(tags) if t == ("drop.children",)]
        check(
            tags[start - 3][0] == ("query.team", PID)
            and [t[0] for t, _ in tags[start - 2 : start]] == ["clone", "cast"]
        )
        guards = (0, 0, 0, 0, 1, 1, 1, 0, 0) if events is None else (1, 1, 0, 1, 2, 1, 1, 0, 0)
        check(all(b == guards for _, b in tags[start - 3 : end + 1]))
        drops = [i for i, (t, _) in enumerate(tags) if t[0] == "drop.soldiers"]
        check(drops == ([end + 1] if count else []), (count, drops, end))
        out = [
            t
            for t, _ in tags[start : end + 1]
            if t[0] in ("find", "children", "len", "slot", "visible", "texture", "drop.children")
        ]
        number = count if override is None else override
        if cut:
            check(self.cut is None and self.effective == 2)
            if self.order.index(cut) < self.order.index("read"):
                number = 2
        expect(out, team, number, lens)
        for i, tag in enumerate(("len", "slot", "visible", "texture")):
            self.totals[i] += sum(t[0] == tag for t in out)
        return out


def run(path, mode, negative):
    r = Slots(path, mode)
    rows = []
    states = [
        {"PlayerInfo": {"player_id": PID, "connection_id": 21}},
        {"SoldierInfo": {"player_id": 99, "soldier_id": 288}},
        *[
            {key + "GraphicsInfo": {"entity_id": PID, "graphics_str": texture}}
            for key, texture in zip(("Skin", "Face", "Hat"), SKINS, strict=True)
        ],
    ]
    lens = [(0,), (1, 1), (3,) * 4, (7,) * 8, (4, 1), (1, 3, 2)]
    samples = {}
    for n in range(8):
        if n:
            states = [
                {"RemoveTeam": {"entity_id": PID}},
                {"SoldierInfo": {"player_id": PID, "soldier_id": 100 + n}},
            ]
        for team in (0, 1, 2):
            events = states if not team else [{"TeamInfo": {"entity_id": PID, "team": f"Team{team}"}}]
            rows.append(r.run(team, n, events))
            direct = r.run(team, n)
            if team:
                check(rows[-1] == direct)
            rows.append(direct)
            if n == 2:
                samples[team, "ordinary"] = direct
                for sizes in lens:
                    rows.append(r.run(team, n, lens=sizes))
                    samples[team, sizes] = rows[-1]
            if n == 3:
                for value in EDGE:
                    rows.append(r.run(team, n, override=value))
                    samples[team, value] = rows[-1]
    check(len(rows) == 87)
    check(r.totals == [426, 347, 1388, 1041], r.totals)
    totals = list(r.totals)
    if r.original:
        check(r.read_pc == 0x4C308B and r.width == 8)
    # Hold the same player in each team for one extra pass.
    for team in (1, 2):
        fresh = r.run(team, 7, [{"TeamInfo": {"entity_id": PID, "team": f"Team{team}"}}])
        check(sum(e[0] == "trace" and e[2][0] == "new" for e in r.events) == 1)
        check(r.run(team, 7, []) == fresh)
        check(not any(e[0] == "trace" and e[2][0] in ("new", "queue_free") for e in r.events))
    cuts = []
    for cut in ("find", "children"):
        out = r.run(2, 7, cut=cut)
        cuts.append("".join(str(t[2]) for t in out if t[:2] == ("visible", "SkinIcon")))
    check(
        cuts == {"early": ["11111", "11111"], "middle": ["11000", "11111"], "late": ["11000", "11000"]}[mode],
        cuts,
    )
    if negative:

        def reject(out, team, count, lens=(5,) * 6):
            try:
                expect(out, team, count, lens)
            except AssertionError:
                return
            raise AssertionError("undetected mutation")

        # Actual 3 soldiers. Feeding extreme register values never mutates
        # the real vector or destructor. A wrapped step reverses the last 4 slots.
        def wrap(out):
            return [
                (*t[:2], t[2] ^ 1) if i >= out.index(("slot", 1)) and t[0] == "visible" else t
                for i, t in enumerate(out)
            ]

        a = samples[1, I32 + 3]
        b = samples[2, I32]
        reject(a, 1, 0)
        reject(wrap(a), 1, I32 + 3)
        reject(wrap(b), 2, I32)
        c = samples[0, "ordinary"]
        reject(c, 1, 2)
        missing = c.copy()
        missing.pop(missing.index(("texture", "SkinIcon", SKINS[0]), c.index(("slot", 2))))
        reject(missing, 0, 2)
        d = samples[1, (1, 3, 2)]
        reject(d, 1, 2, (1, 1))
    stamp = SHA256 if path is None else sha256(path.read_bytes()).hexdigest()
    print(
        stamp,
        f"update={r.entry:#x} len={r.read_pc:#x}/{r.width} {mode}",
        cuts,
        len(rows),
        totals,
        sha256(repr(rows).encode()).hexdigest(),
        flush=True,
    )
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for mode in ("early", "middle", "late"):
        p.add_argument("--" + mode, type=Path, action="append", default=[])
    a = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    libs = player_elf_machines(a.early, a.middle, a.late)
    check(all(arch == 62 for arch in libs.values()))
    scene()
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        base = run(None, "early", a.negative)
    for path in libs:
        gc.collect()
        mode = "early" if path in a.early else "middle" if path in a.middle else "late"
        check(run(path, mode, a.negative) == base)
    print(
        "PASS",
        len(libs),
        "players",
        "87 base + 4 fresh/retained + 2 artificial cuts",
        "negative=6" if a.negative else "negative=off",
    )


if __name__ == "__main__":
    main()
