#!/usr/bin/env python3
"""Check Linux setup chat records at insertion and redraw, without sockets or a renderer.

Run the original Messages path with its backend proxies and the setup screen hidden.
On v0 players ready supplies the boxed subscriber. --legacy selects the non-video
legacy-mangled build, reads the vtable from ready and supplies a synthetic capture.
Both call the boxed subscriber directly. Other events go through the client.
Run process to return with synthetic Godot objects. Observe each append overload.
The earlier GString route requires --previous-gstrings.
"""

import argparse
import json
import struct
from pathlib import Path
from unittest.mock import patch

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_R8, X86_REG_RIP, X86_REG_RSI
from unicorn.x86_const import UC_X86_REG_XMM0

from campaign_dispatch import calls
from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, emu
from play_text_oracle import Panel
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, R8, SI, Machine
from setup_messages_oracle import HIGH, OUT, Messages
from setup_pair import CONTROL, OBJ, Probe, eq, q
from setup_row_handles import Run


def rows(m, scene, none):
    def string(p, optional=False):
        cap, buf, n = struct.unpack("<3Q", m.rd(p, 24))
        if optional and cap == none:
            return None
        assert n <= cap < 65536
        return m.rd(buf, n).decode() if n else ""

    cap, base, count = struct.unpack("<3Q", m.rd(scene + 0x140, 24))
    assert count <= cap < 1024
    return [
        (m.u32(p), string(p + 8, optional=True), string(p + 32))
        for p in range(base, base + 56 * count, 56)
    ]


def pushed(before, msg):
    return before + [(msg["entity_id"], None, msg["message"])]


RUST_TEXT = ("string", "str", "str")
GODOT_TEXT = ("gstring",) * 3


def check_argument(m, scene, forms, kind, u):
    """A sender prefix is a String. The next slice borrows a row, then comes LF."""
    if kind == "str":
        p, n = u.reg_read(SI), u.reg_read(DX)
        if len(forms) % 3 == 1:
            base = m.rq(scene + 0x148)
            count = m.rq(scene + 0x150)
            assert count <= 1024
            assert q(p, n) in (m.rd(base + i * 56 + 40, 16) for i in range(count))
        else:
            eq((n, m.rd(p, 1)), (1, b"\n"))
    forms.append(kind)


def append_sites(m, entry, legacy):
    """Legacy symbols omit generic arguments. Inspect calls to AsArg::into_arg."""
    forms = {"str": "&str", "string": "&alloc::string::String"}
    rich = "::RichTextLabel>::append_text::<"
    gst = "&godot_core::builtin::strings::gstring::GString"
    targets = {}
    if legacy:
        conversions = {
            m.pick(f"<{ty} as godot_core::meta::args::as_arg::AsArg<{gst[1:]}>>::into_arg"): kind
            for kind, ty in forms.items()
        }
        conversions[m.pick("::BindingStorage::ensure_main_thread")] = "gstring"
        for pc, name in m.symbols:
            if name.endswith("::RichTextLabel::append_text"):
                first = next(calls(m, pc))[2]
                targets[pc] = conversions[first]
    else:
        for kind, ty in {**forms, "gstring": gst}.items():
            for pc, name in m.symbols:
                if name.endswith(f"{rich}{ty}>"):
                    targets[pc] = kind
    sites = [(pc, dst, targets[dst]) for pc, _, dst in calls(m, entry) if dst in targets]
    return sites


class Reference(Messages):
    def __init__(self):
        super().__init__()
        self.forms = []
        for pc, kind in ((0x3EB2F0, "string"), (0x3EB5D0, "str")):
            self.trace(pc, lambda u, _, k=kind: check_argument(self, self.scene, self.forms, k, u))

    def remote_event(self, kind, **fields):
        before = rows(self, self.scene, HIGH)
        super().remote_event(kind, **fields)
        after = pushed(before, fields) if kind == "ChatMessage" else before
        eq(rows(self, self.scene, HIGH), after)


class LegacyRoom(PlayerRoom):
    """The legacy demangler folds all typed get_module_wk specializations."""

    def __init__(self, path):
        Machine.__init__(self, path)
        if any(n.endswith("::GraphwarVideoWriter::new") for _, n in self.symbols):
            raise ValueError("--legacy expects a non-video player")
        self.seed = 77
        self.client, cfg = self.alloc(72), self.alloc(32)
        self.wr(cfg, bytes(32))
        self.invoke(self.pick("::GraphwarGameClient::new"), self.client, cfg, 0, 0, 0)
        self.handler, self.modules = self.client + 8, self.client + 64
        eq(self.rq(self.rq(self.modules) + 48), 22)
        self.remote = self.pick("::GraphwarRemoteEventHandler::handle_server_remote_event")
        self.pump = self.pick("::GraphwarEventHandler::process_events")
        self.invoke(self.pump, self.handler)


def body(m, pc):
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True
    end = min(p for p, _ in m.symbols if p > pc)
    return dis.disasm(m.rd(pc, end - pc), pc)


def legacy_chat(m, ready):
    """Locate the 96-byte boxed chat subscriber from adjacent name and vtable references."""
    defs = []
    for i in body(m, ready):
        if i.mnemonic != "lea":
            continue
        dst, src = i.operands
        if src.type == X86_OP_MEM and src.mem.base == X86_REG_RIP:
            defs.append((dst.reg, i.address + i.size + src.mem.disp))
    (vt,) = [
        v
        for (r, n), (s, v) in zip(defs, defs[1:])
        if (r, s) == (X86_REG_RSI, X86_REG_R8) and m.rd(n, 18) == b"chat_message_event"
    ]
    eq(m.rd(vt + 8, 16), q(96, 8))
    entry = m.rq(vt + 32)
    assert any(
        p == entry and "GraphwarSetupControl as" in n and n.endswith("::ready::{{closure}}")
        for p, n in m.symbols
    )
    return entry


def legacy_bind(m, entry):
    """Mock the two root borrows, leaving the setup subscriber's own borrow intact."""
    hits = {pc for pc, n in m.symbols if n.endswith("::RawGd<T>::bind")}
    calls = [
        i.operands[0].imm
        for i in body(m, entry)
        if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM and i.operands[0].imm in hits
    ]
    assert len(calls) >= 2 and len(set(calls)) == 1, calls
    pc = calls[0]
    return pc


class Chat(Run):
    def legacy_init(self, path):
        m = self.m = LegacyRoom(path)
        self.original = self.missing = False
        # Probe.bind expects the same root lookups during ready and process.
        self.method, self.present = "ready", ()
        self.call = m.invoke
        self.decode = m.pick("::GraphwarEvent::deserialize")
        self.none = HIGH  # Verified on every insertion before drawing.
        self.scene = m.alloc(0x240)
        self.storage = m.alloc(8)
        m.wr(self.storage, q(self.scene))
        self.state = self.scene + 0x200
        self.initial = q(0, self.scene, 0, 1, 0, 0)
        m.wr(self.scene, bytes(0x200) + self.initial)
        m.wr(self.scene + 0x158, q(0, *OBJ))
        self.guard, self.backend, self.loader = m.alloc(96), m.alloc(0x300), m.alloc(0x300)
        self.root = m.alloc(0x200)
        m.wr(self.root + 0x168, q(self.backend))
        m.wr(self.root + 0x1A0, q(self.loader))
        m.wr(self.backend, q(1, 1, 0))
        m.wr(self.loader, q(2, 1, 0))
        m.wr(self.backend + 0x1F8, m.rd(m.client, 72))
        owner = "GraphwarSetupControl as " + CONTROL.replace("::Control", "::IControl") + ">::"
        self.entries = {key: m.pick(owner + key) for key in ("ready", "process")}
        capture = m.alloc(96)
        m.wr(capture, bytes(64) + q(self.loader, *OBJ, self.storage))
        self.subscriber = legacy_chat(m, self.entries["ready"]), capture
        for suffix, callback in (
            ("::RawGd<T>::check_rtti", lambda _: 0),
            ("::assert_constructed", self.init),
            ("::Gd<T>::cast", self.cast),
            ("::Gd<T>::from_obj_sys_weak", self.weak),
            ("::BindingStorage::ensure_main_thread", lambda _: 0),
            ("::Gd<T>::owned_cast", lambda u: Probe.owned(self, u)),
            ("::GraphwarNodes::get_node_by_name", self.lookup),
        ):
            hits = {pc for pc, n in m.symbols if n.endswith(suffix)}
            assert hits, suffix
            for pc in hits:
                self.hook(pc, callback)
        self.hook(m.pick("::BorrowState::decrement_shared"), self.unbind, True)
        self.hook(m.pick("::BorrowState::decrement_mut"), self.release_button, True)
        self.hook(legacy_bind(m, self.entries["process"]), self.bind)
        static = m.pick("::BindingStorage::storage::BINDING")
        layout = linux_player_layout(m, path, static)
        m.wr(static + layout.live, b"\1")

    def subscribe(self, u):
        super().subscribe(u)
        if self.text(u) == "chat_message_event":
            assert self.boxed and not hasattr(self, "subscriber")
            self.subscriber = self.m.rq(u.reg_read(R8) + 32), u.reg_read(CX)

    # Only the setup cell is bound mutably here. No actual buttons are present.
    def release_button(self, u):
        eq(u.reg_read(SI), self.state + 16)

    def unbind(self, u):
        if u.reg_read(SI) != self.state + 16:
            super().unbind(u)

    def __init__(self, path, legacy=False, previous=False):
        if legacy:
            self.legacy_init(path)
        else:
            super().__init__(path)
            self.run("ready")
            self.none = self.m.rq(self.m.gsm + 168)  # Empty disconnect reason.
        m = self.m
        assert self.none in (HIGH, 2**64 - 1)
        self.label = self.scene + 0x118
        m.wr(self.scene + 0x110, q(1, 33, 34))
        m.wr(self.scene + 0x140, q(0, 8, 0))
        self.args, self.runner = (DI, SI, DX, CX, R8), m

        def hook(key, fn):
            self.hook(m.pick(key.replace(">::", "::") if legacy and " as " not in key else key), fn)

        if not legacy:
            self.install(0, "::RichTextLabel>>::check_rtti", lambda u: 0)
            hook("::GraphwarSetupControl>>::check_rtti", lambda u: 0)
        hook("::CanvasItem>::is_visible_in_tree", lambda u: 0)
        hook("::Control>::get_size", self.read_width)
        hook("::RichTextLabel>::clear", self.clear)
        for op, code in (
            ("push_color", "color"),
            ("push_font_size", "font"),
            ("push_outline_size", "outline_size"),
            ("push_outline_color", "outline_color"),
            ("pop", "pop"),
        ):
            hook("::RichTextLabel>::" + op, lambda u, code=code: Panel.record(self, u, code))
        self.forms = []
        sites = append_sites(m, self.entries["process"], legacy)
        self.pattern = GODOT_TEXT if previous else RUST_TEXT
        eq(tuple(k for _, _, k in sites), self.pattern)
        print("append sites", [(hex(p), hex(dst), k) for p, dst, k in sites])
        if previous:
            hook("::GString as core::convert::From<&str>>::from", self.gstring)
        for dst, kind in {(dst, k) for _, dst, k in sites}:
            self.hook(dst, lambda u, k=kind: self.append(u, k))
        drop = m.alloc(8)
        binding = m.pick(("::BindingStorage::storage::BINDING", "::BindingStorage>::storage::BINDING"))
        m.wr(binding + 0x11E0, q(drop))
        self.hook(drop, lambda u: 0)
        m.uc.ctl_flush_tb()

    def read_width(self, u):
        self.ops.append(["size"])
        u.reg_write(UC_X86_REG_XMM0, self.width)

    def clear(self, u):
        eq(u.reg_read(DI), self.label)
        self.ops.append(["clear"])

    def gstring(self, u):
        self.strings.append(self.text(u, DI, SI))
        return len(self.strings)

    def append(self, u, kind):
        check_argument(self.m, self.scene, self.forms, kind, u)
        if kind != "gstring":
            return Panel.record(self, u, kind)
        eq(u.reg_read(DI), self.label)
        token = self.m.rq(u.reg_read(SI))
        assert 0 < token <= len(self.strings)
        self.ops.append(["append", self.strings[token - 1]])

    def frame(self, events, width):
        self.width = struct.unpack("<I", struct.pack("<f", width))[0]
        m = self.m
        self.events, self.ops, self.strings, self.forms = [], [], [], []
        for event in events:
            raw = json.dumps(event, ensure_ascii=False).encode()
            p, ev = m.alloc(len(raw)), m.alloc(72)
            m.wr(p, raw)
            self.call(self.decode, ev, p, len(raw))
            tag = m.rq(ev) - HIGH
            assert 0 <= tag < 74
            before = rows(m, self.scene, self.none)
            if "ChatMessage" in event:
                eq(tag, 71)
                idle = q(0, self.scene, 0, 0, 0, 0)
                m.wr(self.state, idle)
                self.call(*self.subscriber, ev)
                eq(m.rd(self.state, 48), idle)
                m.wr(self.state, self.initial)
                before = pushed(before, event["ChatMessage"])
            else:
                self.call(m.remote, ev, m.client, m.modules)
                self.call(m.pump, m.handler)
            eq(rows(m, self.scene, self.none), before)
        self.events = []
        dirty = m.rd(self.scene + 0x1F3, 1)[0]
        self.call(self.entries["process"], self.scene)
        eq(self.ops.count(["size"]), dirty)
        eq(self.ops.count(["clear"]), dirty)
        eq(tuple(self.forms), self.pattern * (len(self.forms) // 3))
        eq(m.rd(self.state, 48), self.initial)
        eq(m.rd(self.scene + 0x1F3, 1), b"\0")
        return rows(m, self.scene, self.none), self.ops


def inputs():
    data = [json.loads(line) for line in OUT.read_text().splitlines()]
    eq(len(data), 21)
    yield from data

    def chat(msg):
        return {"ChatMessage": dict(entity_id=303, message=msg)}

    yield dict(
        name="same-frame",
        width=1032,
        events=[
            chat(""),
            chat("[b]雪人☃️[/b]\n🌙"),
            {"PlayerInfo": dict(player_id=68, connection_id=303)},
            {"NameInfo": dict(entity_id=68, name="")},
            {"ColorInfo": dict(entity_id=68, color=dict(r=4, g=80, b=70))},
        ],
    )
    yield dict(name="rename-only", width=1032, events=[{"NameInfo": dict(entity_id=68, name="Δ猫")}])
    yield dict(name="empty-redraw", width=1032, events=[chat("")])


def negative(player, width, baseline, operations):
    """Perturb one guest field at a time, then execute another dirty redraw."""
    m = player.m
    count, base = m.rq(player.scene + 0x150), m.rq(player.scene + 0x148)
    p = base + (count - 2) * 56
    eq(baseline[-2], (303, "", "[b]雪人☃️[/b]\n🌙"))
    for field, ptr, value in (
        ("connection", p, struct.pack("<I", 304)),
        ("cached name", p + 8, q(player.none)),
        ("message", m.rq(p + 40), b"!"),
    ):
        saved = m.rd(p + 8, 24) if field == "cached name" else m.rd(ptr, len(value))
        m.wr(ptr, value)
        m.wr(player.scene + 0x1F3, b"\1")
        got, ops = player.frame([], width)
        assert got != baseline and ops != operations, field
        m.wr(ptr, saved)
        eq(rows(m, player.scene, player.none), baseline)
        print("detected mutation", field)
    m.wr(player.scene + 0x1F3, b"\1")
    eq(player.frame([], width), (baseline, operations))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--previous-gstrings", action="store_true", help="expect three &GString calls")
    ap.add_argument("--legacy", action="store_true", help="non-video rustc 1.96 legacy symbols")
    ap.add_argument("--negative", action="store_true", help="mutate the guest records after comparison")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        original = Reference()
    player = Chat(args.player, args.legacy, args.previous_gstrings)
    print(f"player subscriber {player.subscriber[0]:#x}, process {player.entries['process']:#x}")
    messages = redraws = labels = 0
    for i, case in enumerate(inputs(), 1):
        name, events, width = case["name"], case["events"], case["width"]
        original.forms.clear()
        ref = original.frame(name, *events, visible=False, width=width)
        expected = rows(original, original.scene, HIGH)
        eq([r[1] for r in expected], ref["cache"])
        if "cache" in case:
            for key in ("cache", "dirty", "ops"):
                eq(ref[key], case[key])
        messages += sum("ChatMessage" in ev for ev in events)
        eq(len(expected), messages)
        redraws += ref["dirty"]
        labels += sum(op[0] == "append" for op in ref["ops"])
        got, ops = player.frame(events, width)
        eq(got, expected)
        eq(ops, [["size"], ["clear"]] * ref["dirty"] + ref["ops"])
        eq(tuple(original.forms), RUST_TEXT * (len(original.forms) // 3))
        eq(len(original.forms), sum(op[0] == "append" for op in ref["ops"]))
        eq(len(player.forms), len(original.forms))
        if not args.previous_gstrings:
            eq(player.forms, original.forms)
        if args.trace:
            print(name, len(got), ref["dirty"], got[-3:])
    eq(got[-3:], [(303, "", ""), (303, "", "[b]雪人☃️[/b]\n🌙"), (303, "Δ猫", "")])
    eq((i, messages, redraws, labels), (24, 17, 15, 351))
    print(
        f"setup chat {i} frames, {messages} pushes, {redraws} redraws, "
        f"{labels} text appends, player None={player.none:#x}"
    )
    if args.negative:
        negative(player, width, got, ops)


if __name__ == "__main__":
    main()
