"""Pinned offline setup pair. Actual process, client, managers, guards and row callbacks.
Inject fake Godot objects, intercept engine calls, stop at the first leader lookup.
Separately exercise the player list below the leader lookup.
"""

from pathlib import Path
from unittest.mock import patch
from hashlib import sha256
import argparse
import json
from collections import Counter
from replay_ash_order import SharedKeys as Client
from player_client_machine import PlayerRoom
from setup_pair import Probe, OBJ, Boundary, q, emu
from setup_rows_oracle import Rows
from player_machine import DI, SI, DX, CX, R8, IP
from linux_oracle import SHA256, REF_DIR, REPO_ROOT, _require as check

LEGACY = "b81a8fdd6026f10fb3c947fce666b3185b43fd9f4eb9b82ec833cd981e31d619"


class Player(PlayerRoom):
    def invoke(self, addr, *args):
        if not hasattr(self, "modules"):
            self.wr(args[1], bytes(32))
        return super().invoke(addr, *args)


class Run(Probe):
    def __init__(self, path=None):
        original = path is None
        m = Client(77, 0, False, False) if original else Player(path, 77)
        with patch("setup_pair.LinuxOracle" if original else "setup_pair.Machine", lambda *args: m):
            super().__init__(path)
        self.call = m.invoke_sparse if original else m.invoke
        self.decode = 0x5041B0 if original else m.pick("::GraphwarEvent>::deserialize")
        if original:
            self.call(0x3D3630, m.handler)
        self.missing = False
        self.method = "ready"
        self.events = []
        self.buttons = {}
        self.actions = []
        self.initial = q(0, self.scene, 0, 1, 0, 0)
        m.wr(self.scene, bytes(0x200) + self.initial)
        m.wr(self.scene + 0x158, q(0, *OBJ))
        for rc in (self.backend, self.loader):
            m.wr(rc, q(1, 1, 0))
        m.wr(self.backend + 0x1F8, m.rd(m.client, 72))
        self.refs = [self.backend, self.loader, m.rq(m.client + 64)]
        for kind in ["player", "team", "soldier", "graphics", "name", "rank"]:
            if original:
                (rc,) = [
                    p for _, a, _, p in m.registry if m.types[a][0] == "Graphwar" + kind.title() + "Manager"
                ]
            else:
                rc = m.manager(kind + "_manager") - 24
            self.refs.append(rc)
        check(m.rd(self.refs[3] + 80, 16) == q(109, 45678), "player keys")
        check(m.rd(self.refs[5] + 80, 16) == q(112, 45678), "soldier keys")
        self.alloc = m.alloc
        self.wr = lambda p, b: m.wr(p, bytes(b))
        self.tnames = {}
        hashed = (
            {}
            if original
            else {
                0x47DAA0: min(p for p, n in m.symbols if n.endswith("::hash_one::<&str>")),
                0x47DEC0: m.pick("::hash_one::<&u32>"),
            }
        )
        self.invoke_sparse = lambda pc, *a: self.call(hashed.get(pc, pc), *a)
        for off, names in (
            (0x150, ["yellow", "green", "bot_0"]),
            (0x180, ["regular_eyes", "no_face"]),
            (0x1B0, ["soldier_helmet", "no_hat"]),
        ):
            Rows.texture_table(self, off, names)
        Rows.setup_ranks(self)
        self.nodes = {OBJ[0]: "setup"}
        for off in [0x170, 0x1A0]:
            ctrl = m.alloc(16 * 24 + 32) + 16 * 24
            m.wr(ctrl, b"\xff" * 32)
            m.wr(self.scene + off, q(ctrl, 15, 14, 0, 12345, 67890))
        self.slot = None
        self.row = 0
        self.slots = 5
        self.variant = m.alloc(24)
        self.converting = False
        table = m.rq(0x9BA6B0) if original else m.pick("::BindingStorage>::storage::BINDING")
        for off, fn in [(0x3D8, self.element), (0xC10, lambda u: self.log("drop.children"))]:
            pc = m.alloc(8)
            m.wr(table + off, q(pc))
            self.hook(pc, fn)

        def h(a, key, f, trace=False):
            parts = key.split("|")
            targets = (
                [a]
                if original
                else {p for p, n in m.symbols if n.endswith(parts[-1]) and all(x in n for x in parts[:-1])}
            )
            if not original and trace and not targets and key in getattr(self, "inline_observers", ()):
                self.missing_observers.append(key)
                return
            check(targets, key)
            for p in targets:
                self.hook(p, f, trace)

        self.install = h
        for pc, kind in [
            (0x3AAFA0, "VBoxContainer"),
            (0x3AD570, "GraphwarButton"),
            (0x3AC770, "Label"),
            (0x3ACB00, "Control"),
            (0x3ADC50, "HBoxContainer"),
        ]:
            method = "get_node_by_name" if kind == "VBoxContainer" else "get_node_by_name_rec"
            h(pc, method + "::<|::" + kind + ">", self.node)
        for pc, kind in [
            (0x406DF0, "PackedScene"),
            (0x406B00, "VBoxContainer"),
            (0x405C70, "HBoxContainer"),
            (0x4061A0, "Label"),
            (0x407580, "Texture2D"),
        ]:
            h(pc, "::" + kind + ">>::check_rtti", lambda u: 0)
        h(0x8AF300, "::Node>::get_children_full", lambda u: 0)
        h(0x8AA2C0, "::variant::Variant as core::ops::drop::Drop>::drop", lambda u: 0)
        h(0x8AD040, "::CanvasItem>::is_visible_in_tree", lambda u: 1)
        h(
            0x8AEA80,
            "::Node>::queue_free",
            lambda u: self.log("queue_free", self.nodes[m.rq(u.reg_read(DI))]),
        )
        h(0x40CA50, "::PackedScene>::instantiate_as::<|::Control>", self.new)
        h(0x8AEFF0, "::Node>::add_child_full", lambda u: self.log("add_child"))
        h(0x8BC750, "::AnyArray>::len", lambda u: self.slots)
        h(0x89B5B0, "godot_core::builtin::to_i64", self.at)
        if original or any(
            "::Node> as " in n and n.endswith("::FromGodot>::from_variant") for _, n in m.symbols
        ):
            h(0x44CCC0, "::Node> as |::FromGodot>::from_variant", self.from_variant)
        else:
            # When ArrayIter::next inlines from_variant, it receives a tagged
            # RawGd through the caller-provided return slot instead.
            h(0, "::Node> as |::GodotFfiVariant>::ffi_from_variant", self.raw_variant)
        self.nodes[3456] = "slot"
        h(0x4068F0, "::Node>>::check_rtti", self.rtti)
        h(0x8AA900, "::Node as godot_core::obj::traits::GodotClass>::class_id", lambda u: 1)
        h(0x409070, "::Node>>::is_dynamic_class", lambda u: 1)
        h(
            0x8AB200,
            "::CanvasItem>::set_visible",
            lambda u: self.log("visible", self.nodes[m.rq(u.reg_read(DI))], u.reg_read(SI) & 1),
        )
        h(
            0x3EC130,
            "::Label>::set_text::<&alloc::string::String>",
            lambda u: self.log("write", m.rd(m.rq(u.reg_read(SI) + 8), m.rq(u.reg_read(SI) + 16)).decode()),
        )
        h(
            0x8AA960,
            "::ObjectArg as |::GodotFfiVariant>::ffi_to_variant",
            lambda u: setattr(self, "tex", self.tnames[m.rq(u.reg_read(SI))]),
        )
        h(
            0x3A01A0,
            "::Object>::call::<&str>",
            lambda u: self.log("texture", self.nodes[m.rq(u.reg_read(SI))], self.tex),
        )
        h(0x88D750, "::RefCounted>::unreference", lambda u: self.texture_ref(u, False))
        h(0x88DCC0, "::RefCounted>::init_ref", lambda u: self.texture_ref(u, True))
        # The older binding checks both Texture2D and RefCounted. Keep
        # the second check separate from the controller's trace.
        self.check_refs = original or any(n.endswith("::RefCounted>>::check_rtti") for _, n in m.symbols)
        self.pending_ref = None
        if self.check_refs:
            h(0x405D20, "::RefCounted>>::check_rtti", self.ref_check)
        for pc, key in [(0x4C2EF0, "soldiers"), (0x4C1E40, "name"), (0x4C2140, "rank")]:
            h(pc, "::GraphwarSetupControl>::update_" + key, lambda u, key=key: self.log(key), True)
        for pc, key in [(0x46BA20, "name"), (0x46BFE0, "rank"), (0x46A770, "soldiers")]:
            h(
                pc,
                "::get_module::<|::Graphwar" + key.title().rstrip("s") + "Manager>",
                lambda u, key=key: self.log("get." + key),
                True,
            )
        h(
            0x4C4C20,
            "::GraphwarSetupControl>::connect_entry_buttons",
            lambda u: self.log("buttons", u.reg_read(SI) & 0xFFFFFFFF),
            True,
        )
        h(
            0x3C2120,
            "::GraphwarTeamManager>::get_team",
            lambda u: self.log("query.team", u.reg_read(SI) & 0xFFFFFFFF),
            True,
        )
        if original:
            self.hook(0x4C3F7B, self.dealloc, True)
        else:
            pc = m.pick("__rustc::__rust_dealloc")
            discard = m.hooks[pc]
            m.hooks[pc] = lambda u: self.dealloc(u) or discard(u)
        h(0x4C2B90, "::GraphwarSetupControl>::is_leader_local", self.stop)
        m.uc.ctl_flush_tb()

    def log(self, *args):
        self.event("trace", args, tuple(self.m.rq(p + 16) for p in self.refs))
        if args == ("write", "nested"):
            raise Boundary("reenter")

    def dealloc(self, u):
        if u.reg_read(DX) == 4 and self.m.rq(self.refs[5] + 16) == 1:
            self.log("drop.soldiers", u.reg_read(SI), u.reg_read(DX))

    def rtti(self, u):
        self.log(self.text(u), self.nodes[self.m.rq(u.reg_read(DI))])

    def owned(self, u):
        self.log("cast", self.nodes[u.reg_read(SI)])
        self.m.wr(u.reg_read(DI), q(0, u.reg_read(SI), u.reg_read(DX)))

    def ref_check(self, u):
        check(self.pending_ref is None)
        self.pending_ref = (u.reg_read(DI), u.reg_read(SI))

    def texture_ref(self, u, add):
        p = u.reg_read(DI)
        handle = self.m.rq(p), self.m.rq(p + 8)
        check(handle[0] in self.tnames and handle[1] == 2, handle)
        if self.check_refs:
            check(self.pending_ref == handle, (self.pending_ref, handle))
            self.pending_ref = None
        self.log("texture.ref" if add else "texture.unref")
        return int(add)

    def element(self, u):
        check(u.reg_read(SI) == self.slot < self.slots and not self.converting)
        self.slot = None
        self.converting = True
        return self.variant

    def from_variant(self, u):
        check(self.converting and u.reg_read(DI) == self.variant)
        self.converting = False
        u.reg_write(DX, 2)
        return 3456

    def raw_variant(self, u):
        check(self.converting and u.reg_read(SI) == self.variant)
        self.converting = False
        self.m.wr(u.reg_read(DI), q(2, 3456, 2))

    def at(self, u):
        check(self.slot is None and not self.converting)
        self.slot = u.reg_read(DI)
        self.log("slot", self.slot)
        return self.slot

    def new(self, u):
        self.row += 1
        p = self.m.alloc(16)
        self.nodes[p] = "row" + str(self.row)
        self.log("new", self.nodes[p], (u.reg_read(DI) - self.scene - 0x1D0) // 16 + 1)
        u.reg_write(DX, 2)
        return p

    def node(self, u):
        key = self.text(u, CX, R8)
        self.log("find", key)
        p = self.m.alloc(0xA0)
        self.nodes[p] = key
        if key.endswith("Button"):
            self.buttons[p] = key
            self.m.wr(p + 0x38, q(4, self.m.alloc(64), 0))
            data = q(1, p, p + 16, p + 32)
        else:
            data = q(1, p, 2)
        self.m.wr(u.reg_read(DI), data)

    def stop(self, u):
        self.log("leader")
        raise Boundary("end")

    def step(self, events):
        m = self.m
        self.events = []
        for ev in events:
            data = json.dumps(ev, ensure_ascii=False).encode()
            p = m.alloc(len(data))
            out = m.alloc(72)
            m.wr(p, data)
            self.call(self.decode, out, p, len(data))
            check(0 <= m.rq(out) - (1 << 63) < 74, ev)
            self.call(0x3E2830 if self.original else m.remote, out, m.client, m.client + 64)
            self.call(0x3D3630 if self.original else m.pump, m.client + 8)
        self.events = []
        try:
            self.call(self.entries["process"], self.scene)
        except Boundary as e:
            if e.args == ("reenter",):
                return self.reenter()
            if e.args == ("list.unwrap",):
                return self.events
            check(e.args == ("end",))
        except Exception:
            print("Failed", self.original, hex(m.uc.reg_read(IP)), self.events[-8:])
            raise
        else:
            raise RuntimeError("no leader")
        check(self.slot is self.pending_ref is None and not self.converting)
        check(m.rd(self.state, 48) == self.initial)
        check([m.rq(x + 16) for x in self.refs] == [1] + [0] * 8)
        for p in [self.backend, self.backend + 16, self.loader]:
            m.wr(p, q(m.rq(p) - 1))
        return self.events

    def reenter(self):
        # Stop at the synthetic Label setter, keep the exact live memory and
        # invoke the registered FnMut slots separately. No unwind or scene signals.
        m = self.m
        check(self.events[-1][3] == (1, 1, 0, 1, 1, 0, 0, 1, 0))

        def panic(u):
            loc = u.reg_read(DI)
            check(m.rd(m.rq(loc), m.rq(loc + 8)) == b"src/graphwar_setup_control.rs")
            raise Boundary(m.u32(loc + 16))

        self.hook(m.rq(0x9BA6D0) if self.original else m.pick("core::cell::panic_already_borrowed"), panic)
        lines = []
        for p in list(self.buttons)[-4:]:
            ptr = m.rq(p + 64)
            box, vt = m.rq(ptr), m.rq(ptr + 8)
            check(m.rq(box) == self.backend and m.u32(box + 8) == 7 and m.rq(p + 72) == 1)
            try:
                self.call(m.rq(vt + 32), box, 1, 0)
            except Boundary as e:
                lines.append(e.args[0])
        check(len(set(lines)) == 4 and m.rq(self.backend + 16) == 1, lines)
        return lines


def traces(path):
    r = Run(path)
    cases = [
        json.loads(line)["events"]
        for line in (REPO_ROOT / "re/fixtures/setup_rows_truth.jsonl").read_text().splitlines()
    ]
    rows = [r.step(events) for events in cases]
    b = 72314

    def player(i):
        return {"PlayerInfo": {"player_id": i, "connection_id": 90 + i}}

    def team(i, t):
        return {"TeamInfo": {"entity_id": i, "team": "Team" + str(t)}}

    def name(i, text):
        return {"NameInfo": {"entity_id": i, "name": text}}

    def gone(i):
        return {"EntityRemoved": {"entity_id": i}}

    def leave(i):
        return {"RemoveTeam": {"entity_id": i}}

    more = [
        [gone(b), player(b), team(b, 1)],
        [name(b, "late")],
        [name(b, "")],
        [leave(b)],
        [team(b, 2), player(7)],
        [team(7, 1)],
        [team(7, 2), team(b, 1)],
        [{"SoldierInfo": {"player_id": 7, "soldier_id": 8}}],
        [gone(7), leave(b)],
        [player(7)],
        [name(7, "first")],
        [team(7, 1)],
    ]
    for i, events in enumerate(more):
        r.slots = 0 if i == 7 else 5
        rows.append(r.step(events))

    def keys(i):
        return [e[2] for e in rows[i] if e[0] == "trace"]

    check(not any(t[0] in ("queue_free", "new", "write") for t in keys(60)))
    check(("write", "late") in keys(61) and ("write", "") in keys(62))
    check([t[0] for t in keys(66) if t[0] in ("queue_free", "new")] == ["queue_free"] * 2 + ["new"] * 2)
    check(("soldiers",) in keys(67) and not any(t[0] == "slot" for t in keys(67)))
    check(all(("soldiers",) not in keys(i) for i in (68, 69, 70)))
    check(("write", "first") in keys(71))
    print(
        "Linux original" if path is None else "Linux player",
        "reentrant panic lines",
        r.step([name(7, "nested")]),
    )
    return rows


def legacy(frame, c):
    # Explain the old build by these five exact edits only, keeping every guard.
    result = []
    tags = [e[2] if e[0] == "trace" else (e[0],) for e in frame] + [("",), ("",)]
    for i, e in enumerate(frame):
        t, n, n2 = tags[i : i + 3]
        if t[0] == "clone" and t[1].startswith("row") and n[0] in ("soldiers", "name", "rank"):
            c["row arg"] += 1
            continue
        if t == ("cast", "slot"):
            c["slot upcast"] += 1
            continue
        if t == ("clone", "slot") and n2 == ("find", "EmptyIcon"):
            check(n == ("cast", "slot"))
            c["empty clone"] += 1
            continue
        if t == ("upcast_ref", "RankIcon") and n == ("texture.ref",):
            c["fallback"] += 1
            result.extend((frame[i + 1], e))
            continue
        if t == ("texture.ref",) and tags[i - 1] == ("upcast_ref", "RankIcon"):
            continue
        if t[0] == "drop.soldiers":
            check(tags[i - 1] == ("drop.children",))
            j = max(k for k, v in enumerate(result) if v[0] == "trace" and v[2][0] == "query.team")
            c["vector"] += 1
            result.insert(j + 1, e)
            continue
        result.append(e)
    return result


class Control(Run):
    def __init__(self, path=None):
        super().__init__(path)
        m, h = self.m, self.install
        if self.original:
            del m.hook_funcs[0x4C2B90]
        else:
            del m.hooks[m.pick("::GraphwarSetupControl>::is_leader_local")]
        h(0x4C2B90, "::GraphwarSetupControl>::is_leader_local", lambda u: self.log("leader"), True)
        h(0x46ABC0, "::get_module::<|::GraphwarModeManager>", self.done)
        h(0x405A60, "::SceneTree>>::check_rtti", lambda u: 0)
        h(0x407630, "::Button>>::check_rtti", lambda u: 0)
        h(0x448170, "::Window>>::owned_cast::<|::Node>", self.owned)
        h(0x4477F0, "::HBoxContainer>>::owned_cast::<|::Node>", self.owned)
        h(m.rq(0x9BA7D0) if self.original else 0, "::Node>::get_tree", lambda u: u.reg_write(DX, 2) or 30)
        h(
            m.rq(0x9BA7D8) if self.original else 0,
            "::SceneTree>::get_root",
            lambda u: m.wr(u.reg_read(DI), q(1, 40, 2)),
        )
        self.nodes[40] = "window"
        h(0x3AF430, "::get_node_by_type_rec::<|::Button>", self.children)
        h(
            m.rq(0x9BB050) if self.original else 0,
            "::BaseButton>::set_disabled",
            lambda u: self.log("disabled", m.rq(u.reg_read(DI)), u.reg_read(SI) & 1),
        )
        self.outcome = None
        m.uc.ctl_flush_tb()

    def children(self, u):
        m = self.m
        p = m.alloc(32) if self.original else m.new(32, 8)
        m.wr(p, q(50, 2, 51, 2))
        m.wr(u.reg_read(DI), q(2, p, 2))

    def node(self, u):
        if self.text(u, CX, R8) == "PlayerListContainer":
            self.log("list")
            check(self.m.rq(self.state + 32) == 1)
            check(self.m.rd(self.scene + 0x1F5, 1) == b"\x00")
            if self.absent:
                return self.m.wr(u.reg_read(DI), bytes(24))
        super().node(u)

    def unwrap(self, u):
        m = self.m
        p = u.reg_read(DI)
        check(m.rd(m.rq(p), m.rq(p + 8)) == b"src/graphwar_setup_control.rs")
        self.outcome = ("unwrap", m.u32(p + 16), m.u32(p + 20), m.rq(self.state + 32))
        raise Boundary("list.unwrap")

    def done(self, u):
        m = self.m
        self.outcome = ("mode", m.rq(self.state + 32))
        for rc in self.refs[1:3]:
            check(m.rq(rc + 16) == 1)
            m.wr(rc + 16, q(0))
        raise Boundary("end")

    def test(self):
        player = {"PlayerInfo": dict(player_id=7, connection_id=33)}
        a = {"TeamInfo": dict(entity_id=7, team="Team1")}
        b = {"TeamInfo": dict(entity_id=7, team="Team2")}
        remove = {"RemoveTeam": dict(entity_id=7)}
        self.m.wr(self.scene + 0x1F5, b"\x00")  # carry a stable, nonlocal leader
        for missing, events, want in [
            (True, [player], 0),
            (False, [a], 1),
            (True, [], 0),
            (False, [b], 1),
            (True, [remove], 0),
            (True, [a], 1),
        ]:
            self.absent = missing
            self.outcome = None
            self.step(events)
            seen = [e[2] for e in self.events if e[0] == "trace"]
            check(seen.count(("list",)) == want)
            check(
                [v for v in seen if v[0] == "disabled"]
                == ([("disabled", 50, 1), ("disabled", 51, 1)] if want and not missing else [])
            )
            if not (missing and want):
                check(self.outcome == ("mode", 0))
            print("absent" if missing else "present", events, self.outcome)
        return self.outcome


def compare(ref, player, old, trace):
    b = traces(player)
    a = ref
    for first, last in [(0, 60), (60, 72)]:
        c = Counter()
        for i in range(first, last):
            expected = legacy(a[i], c) if old else a[i]
            if expected != b[i]:
                j = next(
                    (j for j, (x, y) in enumerate(zip(expected, b[i])) if x != y),
                    min(map(len, [expected, b[i]])),
                )
                raise AssertionError((i, j, expected[j : j + 3], b[i][j : j + 3]))
            if trace:
                print(i, json.dumps([a[i], b[i]], ensure_ascii=False))
        print(
            first,
            last,
            "original/player",
            *[sum(map(len, t[first:last])) for t in [a, b]],
            "differences",
            dict(c),
        )
        if old and not first:
            check(
                c == {"slot upcast": 1260, "empty clone": 315, "row arg": 189, "fallback": 37, "vector": 25}
            )

    p = Control(player).test()
    check(p == ("mode", 0) if old else p[0] == "unwrap" and p[-1] == 1)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--player", type=Path, required=True)
    cli.add_argument("--previous", type=Path, help="Also reproduce the b81a8fdd negative control")
    cli.add_argument("--trace", action="store_true")
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    check(sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256)
    check(Control().test() == ("unwrap", 298, 149, 1))
    ref = traces(None)
    compare(ref, args.player, False, args.trace)
    if args.previous:
        check(sha256(args.previous.read_bytes()).hexdigest() == LEGACY)
        compare(ref, args.previous, True, args.trace)


if __name__ == "__main__":
    main()
