"""Probe the original Windows 2.0.60 shop grid with synthetic objects. No OS or assets.

Run with .reference/venv/bin/python -B re/tools/windows_grid.py
COFF + direct calls identify the types at the hooked Godot boundaries. Run
load_items, both insertion paths and the two background helpers in Unicorn.
Godot, casts, memory allocation, strings, scene lookup and button guards are
simulated. Stop on Option failures without unwinding. The ten shared cases
use the Linux fixture for packing, counts, names and panic locations.
"""

import gc
import json
from itertools import zip_longest
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP
from windows_machine import WindowsMachine
from windows_pe_check import ROOT, IMAGE_BASE as B

VBOX = ("SkinsVbox", "FacesVbox", "HatsVbox")
LOAD, INSERT, UPDATE, REFRESH = (0x39BD0, 0x3C080, 0x3C540, 0x3C820)
OWNER = ("graphwar_player_screen_control", "GraphwarPlayerScreenControl")
CASES = [
    r
    for r in map(json.loads, (ROOT / "fixtures/player_grid_truth.jsonl").read_text().splitlines())
    if r["case"] == "load"
]
(FULL,) = [r for r in CASES if r.get("items")]


def check(ok, what):
    if not ok:
        raise ValueError(what)


def pair(x):
    return x, x + 1000


class Panic(Exception):
    pass


class Grid(WindowsMachine):
    def words(self, p, *nums):
        self.wr(p, struct.pack("<" + "Q" * len(nums), *nums))

    def setup(self, missing, saved):
        self.missing = missing
        self.ctrl = self.alloc(56) + 24
        config, self.loader, self.guard = self.alloc(200), self.alloc(608), self.alloc(32)
        self.words(self.ctrl - 24, 1, 2, 0, config, self.ctrl - 24, *pair(1))
        for offset, name in [(48, saved), (120, "red")]:
            key = self.alloc(len(name))
            self.wr(key, name.encode())
            self.words(config + offset, len(name), key, len(name))
        self.nodes, self.texture, self.tree = {}, {}, {v: [] for v in range(2, 5)}
        self.active = 0
        self.rows = 500
        self.events = []
        self.memory_imports()
        # Synthetic hashbrown tables, original hash_one and DLL string tables.
        # The bucket data is addressed backward from the control bytes.
        for group, table in enumerate([0x14C9CF8, 0x14C9AD8, 0x14CA0C8]):
            base = self.loader + 0x150 + 48 * group
            ctrl = self.alloc(32 * 40 + 48) + 32 * 40
            self.wr(ctrl, b"\xff" * 48)
            count = 0
            for j, name in enumerate(FULL["items"][group]):
                key, n = struct.unpack("<QQ", self.rd(B + table + 16 * j, 16))
                check(self.rd(key, n) == name.encode(), name)
                if name == missing:
                    continue
                h, _ = self.invoke(B + 0x670E0, base + 32, key, n)
                i = h & 31
                while self.rd(ctrl + i, 1) != b"\xff":
                    i = (i + 1) & 31
                self.wr(ctrl + i, bytes([h >> 57]))
                if i < 16:
                    self.wr(ctrl + i + 32, bytes([h >> 57]))
                ident = 600 + j + group * 40
                self.texture[ident] = name
                self.words(ctrl - (i + 1) * 40, n, key, n, *pair(ident))
                count += 1
            self.words(base, ctrl, 31, 28 - count, count)

    def event(self, op, *args):
        self.events.append((op, *args))

    def find(self, dst, root, ident, text):
        n = self.rq(self.uc.reg_read(UC_X86_REG_RSP) + 40)
        name = self.rd(text, n).decode()
        self.event("find", root, name)
        if name in VBOX:
            check(root == 1, root)
            obj = 2 + VBOX.index(name)
        elif name == "Button":
            obj = root + 100
        else:
            check(name == "SkinBackgroundButton", name)
            obj = root + 200
        if name == self.missing or (
            name == "Button" and (root, self.missing) in [(35, "face_button"), (50, "hat_button")]
        ):
            self.wq(dst, 0)
        else:
            self.words(dst, 1, *pair(obj))
            if name not in VBOX:
                self.wq(dst + 24, obj + 2000)
        return dst

    def fresh(self, dst, *_):
        n = 20 + self.active
        self.event("new", n)
        self.words(dst, *pair(n), n + 2000)
        return dst

    def scene(self, path, n, *_):
        check(self.rd(path, n) == b"res://shop_button_entry.tscn", "scene path")
        self.event("load")
        return pair(90)

    def instance(self, *_):
        n = 20 + self.active
        self.event("instance", n)
        return pair(n)

    def new_row(self, *_):
        self.rows += 1
        self.tree[self.rows] = []
        return pair(self.rows)

    def add(self, p, c, a, b):
        parent, child = self.rq(p), self.rq(c + 8)
        self.event("add", parent, child)
        self.tree[parent].append(child)
        check(a == b == 0, (a, b))
        if parent >= 500:
            self.active += 1

    def bind(self, out, obj, *_):
        n = self.rq(obj)
        check(self.rq(obj + 16) == n + 2000, ("binding", n))
        if n not in self.nodes:
            self.nodes[n] = self.alloc(144)
            self.words(self.nodes[n] + 56, 0, 8, 0)
        self.words(out, self.guard, self.nodes[n], 0)
        return out

    def typed(self, kind, ptr, s, n):
        op = self.rd(s, n).decode()
        ident = self.rq(ptr)
        self.event(op, kind, ident)
        if op == "clone" and kind == "VBoxContainer":
            i = self.active
            button = 20 + i + (100 if i >= 15 else 0)
            obj = self.nodes[button]
            vec = self.rq(obj + 64)
            check(self.rq(obj + 72) == 1 and self.rq(obj + 136) == i + 1, ("registration", i))
            check(self.rq(self.rq(vec)) == self.ctrl - 24 and self.rq(self.ctrl - 16) == 3 + i, ("weak", i))
            vt = self.rq(vec + 8)
            closure = self.rq(vt + 32)
            fn = ("load_skins", "load_faces", "load_hats")[ident - 2]
            check(
                self.rq(vt + 8) == 8
                and any(
                    "GraphwarPlayerScreenControl" in s and fn in s and "closure" in s
                    for s in self.text[closure]
                ),
                (i, fn),
            )

    def cast(self, kind, out, lo, hi, _):
        if kind == "GraphwarButton":
            check(self.rq(lo + 16) == self.rq(lo) + 2000, "button source")
            lo, hi = self.rq(lo), self.rq(lo + 8)
        check(hi == lo + 1000, ("handle", kind, lo, hi))
        self.event("cast", kind, lo)  # Log the source. identities() checks the destination.
        self.words(out, 0, lo, hi)
        return out

    def panic(self, loc, *_):
        s = self.rd(self.rq(loc), self.rq(loc + 8))
        check(s == b"src/graphwar_player_screen_control.rs", s)
        raise Panic(*struct.unpack("<II", self.rd(loc + 16, 8)))

    def texture_copy(self, obj, *_):
        key = self.rq(obj)
        self.event("texture", self.texture[key])
        return key, self.rq(obj + 8)

    def label(self, p, n, *_):
        self.event("text", self.rd(p, n).decode())
        return self.active + 1

    def install(self):
        def noop(*_):
            return 0

        for p, f in {
            0x1CCB10: self.find,
            0x1CD280: self.find,
            0x16B260: self.fresh,
            0x273E0: self.scene,
            0x150AE0: self.instance,
            0x160E10: self.texture_copy,
            0x14E8F0: self.bind,
            0x108FD20: self.label,
            0x12C0530: lambda d, *_: self.wq(d, 3),
            0x8E47B0: noop,
            0x149010: noop,
            0x12D4190: noop,
            0x135F6B0: self.panic,
            0x7A0F50: lambda dst, obj, *_: self.words(dst, 0, 0, self.rq(obj)),
            0xCC15B0: lambda a, *_: len(self.tree[self.rq(a + 16)]),
            0x16DDD0: lambda n, *_: pair(n),
            0xBCFF0: self.new_row,
            0x79E0F0: self.add,
            0xFEB00: lambda p, q, *_: self.event("icon", self.rq(p), self.texture[self.rq(q)]),
            0x1451D0: lambda out, n, *_: self.words(out, 2, *pair(n)),
            0x6F7640: lambda *_: 2,
            0xCC0580: lambda out, *_: self.wq(out, 1 << 63),
            0xEC8CB0: lambda _, n, *args: self.event("alive", n),
        }.items():
            self.hook(B + p, f)
        for p, kind in [
            (0x148560, "Node"),
            (0x148990, "VBoxContainer"),
            (0x147470, "HBoxContainer"),
            (0x1478E0, "Control"),
            (0x148C50, "GraphwarButton"),
            (0x1486C0, "PackedScene"),
        ]:
            self.hook(B + p, lambda a, b, c, _, k=kind: self.typed(k, a, b, c))
        for p, kind in [(0x167AD0, "GraphwarButton"), (0x1663F0, "Control"), (0x1695B0, "HBoxContainer")]:
            self.hook(B + p, lambda *a, k=kind: self.cast(k, *a))
        for p, kind in [(0xD38170, "expand"), (0x872910, "mouse"), (0x880C00, "pass")]:
            self.hook(
                B + p,
                lambda obj, v, *_, k=kind: self.event(
                    k, self.rq(obj), v & (0xFFFFFFFF if k == "mouse" else 255)
                ),
            )
        binding = self.rq(B + 0x14C5128)
        self.wq(binding + 0x14F0, 1)
        for offset, fn in [(0x11E0, noop), (0xC10, noop), (0x3D8, lambda a, i, *_: self.tree[self.rq(a)][i])]:
            stub = self.alloc(16)
            self.wq(binding + offset, stub)
            self.hook(stub, fn)
        # Mark the GraphwarButton class id as initialized. Its vtable is checked separately.
        self.wq(B + 0x14B7000, 1 << 32)
        for method, pc in [
            ("insert_button_in_vbox", INSERT),
            ("update_buttons_background", UPDATE),
            ("update_buttons_background_in_vbox", REFRESH),
        ]:
            target = self.method(OWNER, method, pc)
            self.uc.hook_add(
                UC_HOOK_CODE, lambda uc, a, sz, data: self.event("enter", a - B), begin=target, end=target
            )


def identities(m):
    """Resolve cast source/destination types independently of hook arguments."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True

    def instruction(p):
        return next(cs.disasm(m.rd(B + p, 15), B + p, count=1))

    def rip(p):
        i = instruction(p)
        op = i.operands[-1]
        check(op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP and not op.mem.index, hex(p))
        return i.address + i.size + op.mem.disp

    def direct(p, token, rva=None):
        i = instruction(p)
        check(i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM, hex(p))
        target = i.operands[0].imm
        check(any(token in n for n in m.text[target]), (hex(p), token))
        check(rva is None or target == B + rva, (hex(p), hex(target)))
        return target

    for p, rva, name in [
        (0x14857E, 0x6F7640, "Node"),
        (0x1489AE, 0xF0A880, "VBoxContainer"),
        (0x14748E, 0x119F460, "HBoxContainer"),
        (0x1478FE, 0x802E90, "Control"),
        (0x1486DE, 0x119ECB0, "PackedScene"),
        (0x150B2F, 0x802E90, "Control"),
        (0xBCFF8, 0x119F460, "HBoxContainer"),
        (0x167B1D, 0x802E90, "Control"),
        (0x166433, 0x6F7640, "Node"),
        (0x14B019, 0x6F7640, "Node"),
    ]:
        target = direct(p, "GodotClass$GT$8class_id", rva)
        check(any(f"re_export..{name}$" in s for s in m.text[target]), (hex(p), name))
    for p, rva in [(0x167B18, 0x148C50), (0x16642E, 0x1478E0), (0x14B014, 0x147470)]:
        direct(p, "check_rtti", rva)
    direct(0x1695C4, "owned_cast", 0x14AFD0)
    for p in (0x148C64, 0x148CDB, 0x3CA94, 0x3CB10):
        check(rip(p) == B + 0x14B7000, hex(p))
    for p in (0x148C78, 0x3CA9E):
        check(rip(p) == B + 0x14B7004, hex(p))
    for p in (0x148CE2, 0x3CB17):
        direct(p, "initialize", 0x1D8729)
    vt = rip(0x1D8761)
    for off in (24, 32):
        ptr = m.rq(vt + off) - B
        check(
            m.rd(rip(ptr + 23), 14) == b"GraphwarButton" and instruction(ptr + 30).op_str == "edx, 0xe",
            hex(ptr),
        )
        direct(ptr + 35, "__alloc_next_unicode")
    check(m.rd(rip(0x3CAB7), 10) == b"upcast_ref", "refresh borrow")
    for p, name, rva in [
        (0x39D68, "default_instance", 0x16B260),
        (0x3A414, "instantiate", 0x150AE0),
        (0x3A0E5, "owned_cast", 0x167AD0),
        (0x3A473, "owned_cast", 0x1663F0),
        (0x3C434, "owned_cast", 0x1695B0),
        (0x3C294, "add_child_full", 0x79E0F0),
        (0x39EA4, "set_button_icon", 0xFEB00),
        (0x39EC3, "set_expand_icon", 0xD38170),
        (0x39EE5, "set_mouse_filter", 0x872910),
        (0x39F04, "set_force_pass_scroll_events", 0x880C00),
        (0x3CA62, "get_node_by_name_rec", 0x1CD280),
        (0x3CADF, "ensure_object_alive", 0xEC8CB0),
        (0x3C96B, "set_button_icon", 0xFEB00),
    ]:
        direct(p, name, rva)


def expected(missing, saved):
    """Generate the trace contract from the Linux item names and the observed Windows call order."""
    for group, names in enumerate(FULL["items"]):
        box = group + 2
        yield "clone", "Node", 1
        yield "find", 1, VBOX[group]
        if missing == VBOX[group]:
            return
        for j, key in enumerate(names):
            n = 20 + 15 * group + j
            obj = n + 100 if group else n
            if not group:
                yield "new", n
            if missing == key:
                return
            yield "texture", key
            if group:
                yield ("load",)
                yield "upcast_ref", "PackedScene", 90
                yield "instance", n
                yield "clone", "Control", n
                yield "cast", "Control", n
                yield "find", n, "Button"
                if j == 0 and missing == ("face_button" if group == 1 else "hat_button"):
                    return
            for kind, value in [("icon", key), ("expand", 1), ("mouse", 1), ("pass", 1)]:
                yield "upcast_ref", "GraphwarButton", obj
                yield kind, obj, value
            yield "text", key
            yield "clone", "VBoxContainer", box
            if not group:
                yield "cast", "GraphwarButton", n
            yield "enter", INSERT
            yield "upcast_ref", "VBoxContainer", box
            start = 501 + 5 * group
            row = start + j // 3
            for prev in range(start, row + int(bool(j % 3))):
                yield "upcast_ref", "Node", prev
            yield "upcast_ref", ("Node" if j % 3 else "HBoxContainer"), row
            yield "clone", "Control", n
            yield "cast", "Control", n
            yield "add", row, n
            if j % 3 == 0:
                yield "upcast_ref", "VBoxContainer", box
                yield "clone", "HBoxContainer", row
                yield "cast", "HBoxContainer", row
                yield "add", box, row
    yield "enter", UPDATE
    if saved == "unknown":
        return
    yield "texture", saved
    for group in (1, 2):
        yield "clone", "Node", 1
        yield "find", 1, VBOX[group]
        yield "texture", saved
        yield "enter", REFRESH
        yield "upcast_ref", "VBoxContainer", group + 2
        for j in range(len(FULL["items"][group])):
            if not j % 3:
                yield "upcast_ref", "Node", 501 + 5 * group + j // 3
            n = 20 + group * 15 + j
            yield "alive", n
            yield "find", n, "SkinBackgroundButton"
            if missing != "SkinBackgroundButton":
                yield "alive", n + 200
                yield "icon", n + 200, saved


def compare(trace, missing, saved):
    for i, (got, want) in enumerate(zip_longest(trace, expected(missing, saved))):
        check(got == want, (missing, saved, i, got, want))


def run(case):
    m = Grid()
    missing, saved = case["missing"], case["saved"]
    m.setup(missing, saved)
    m.install()
    panic = None
    try:
        m.invoke(m.method(OWNER, "load_items", LOAD), m.ctrl, m.loader)
    except Panic as e:
        panic = list(e.args)
    check(panic == case["panic"], (missing, saved, panic))
    compare(m.events, missing, saved)
    rows = [[len(m.tree[r]) for r in m.tree[g]] for g in range(2, 5)]
    outputs = {
        "rows": rows,
        "raw": sum(e[0] == "new" for e in m.events),
        "scenes": sum(e[0] == "load" for e in m.events),
        "backgrounds": sum(e[0] == "icon" and e[1] >= 200 for e in m.events),
    }
    for key, value in outputs.items():
        if key in case:
            check(value == case[key], (missing, key, value))
    print(
        missing,
        saved,
        panic,
        "inserted",
        m.active,
        "rows",
        m.rows - 500,
        "casts",
        sum(e[0] == "cast" for e in m.events),
        "backgrounds",
        outputs["backgrounds"],
    )
    return m.events


def negative(trace):
    """Perturb copies of a successful trace only. No patching of code or data."""
    for event, swap in [
        (("cast", "GraphwarButton", 20), ("texture", "blue")),
        (("clone", "Control", 35), ("cast", "Control", 35)),
        (("clone", "VBoxContainer", 2), ("text", "blue")),
        (("cast", "Control", 21), ("cast", "GraphwarButton", 21)),
        (("clone", "HBoxContainer", 501), ("clone", "Node", 501)),
        (("alive", 235), ("cast", "GraphwarButton", 235)),
    ]:
        wrong = list(trace)
        n = wrong.index(event)
        if swap in trace:
            wrong[wrong.index(swap)] = event
        wrong[n] = swap
        try:
            compare(wrong, None, "yellow")
        except ValueError:
            continue
        raise ValueError(("accepted bad trace", event))


def main():
    identities(Grid())
    gc.collect()
    check(len(CASES) == 10 and list(map(len, FULL["items"])) == [15, 15, 27], "Linux fixture")
    for case in CASES + [
        dict(missing=k, saved="yellow", panic=loc)
        for k, loc in [
            ("blue", [139, 74]),
            ("regular_eyes", [159, 74]),
            ("no_hat", [186, 73]),
            ("SkinBackgroundButton", None),
        ]
    ]:
        trace = run(case)
        if case is FULL:
            check(len(trace) == 1733, "complete trace length")
            negative(trace)
        gc.collect()
    print("Windows shop grid: 10 Linux fixture rows, 4 more paths, 6 rejected trace mutations")


if __name__ == "__main__":
    main()
