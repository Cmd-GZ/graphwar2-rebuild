#!/usr/bin/env python3
"""Compare synthetic campaign popups in the Linux original and optimized player.

Use the real level manager, Rust map lookups and popup control flow. Substitute
Godot at casts, child lookups, texture retention, UI calls and Variant lifetimes.
The original enters command dispatch and stops before showing the popup.
The player enters the named population method. Compare the common events only,
excluding allocation details of key selection and the differing panic line numbers.
"""

import argparse
import hashlib
import json
import struct
import zlib
from collections import Counter
from pathlib import Path

from campaign_guest import BEFORE, CampaignGuest, values, words
from gdext_layout import linux_player_layout
from refcounted_checks import RefChecks
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from linux_oracle import ROOT, SHA256
from linux_oracle import _require as check
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP
from setup_pair import WRITER

NAMES = (
    "LevelTitleLabel",
    "LevelDescriptionEdit",
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TimeModeButton",
)
LOCS = ((824, 137), (827, 151), (830, 140), (835, 148), (840, 140), (845, 140))
TRUTH = [
    json.loads(line) for line in (ROOT / "fixtures/level_manager_truth.jsonl").read_text().splitlines()
]
POPUP = b"JoinLevelPopUp"


class Done(Exception):
    pass


def function_insns(m, start):
    end = min(pc for pc, _ in m.symbols if pc > start)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    return cs.disasm(m.rd(start, end - start), start)


def screen_hash(m, entry):
    # Several crates instantiate hash_one::<&str>. Resolve this call site.
    symbols = set(
        m.sites("<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str>")
    )
    targets = set()
    for ins in function_insns(m, entry):
        if ins.mnemonic != "call":
            continue
        operand = ins.operands[0]
        if operand.type == X86_OP_IMM:
            pc = operand.imm
        elif operand.type == X86_OP_MEM and operand.mem.base == X86_REG_RIP:
            pc = m.rq(ins.address + ins.size + operand.mem.disp)
        else:
            continue
        if pc in symbols:
            targets.add(pc)
    check(len(targets) == 1, ("screen hash", hex(entry), targets))
    return targets.pop()


def specialized_description(m, addr):
    # Some players specialize away the name. Check both chunks when present,
    # otherwise require the full &str at every TextEdit call below.
    chunks = []
    length_ok = False
    for ins in function_insns(m, addr):
        if ins.mnemonic == "cmp" and ins.operands[1].type == X86_OP_IMM:
            if ins.operands[1].imm == len(NAMES[1]):
                length_ok = True
        if ins.mnemonic != "pcmpeqb":
            continue
        arg = ins.operands[1]
        if arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            chunks.append(m.rd(ins.address + ins.size + arg.mem.disp, 16))
    if not chunks and not length_ok:
        return False
    check(
        length_ok and len(chunks) == 2 and chunks[0] + chunks[1][:4] == NAMES[1].encode(),
        ("description lookup", hex(addr), chunks),
    )
    return True


class Popup(CampaignGuest):
    def __init__(self, path=None, *, previous=False):
        check(not previous or path is not None, "missing previous image")
        super().__init__(path, previous=previous)
        m = self.vm
        self.root = m.alloc(6200)
        video = self.orig or any(name == WRITER for _, name in m.symbols)
        self.screen = self.root + (0x1638 if video else 0x138)
        self.textures = m.alloc(512)
        self.manager = self.screen + 0x38
        m.wr(self.root, bytes(6200))
        m.wr(self.textures, words(1, 1, 0) + bytes(488))
        m.wr(self.root + (0x16A0 if video else 0x1A0), words(self.textures))
        m.wr(self.root + 0xB0, words(1 << 63))
        self.cmd = m.alloc(8)
        self.active = Counter()
        self.variants = []
        self.locations = {}
        init = self.install_original() if self.orig else self.install_player(path)
        self.refs = RefChecks(m, self.hook, path)
        check(m.invoke(init, self.manager) == self.manager)
        check(m.rq(self.manager + 24) == len(TRUTH) == 21)
        self.put(self.screen, self.hasher[0], self.s(POPUP.decode()) + words(123, 456), string_key=True)

    def install_original(self):
        m = self.vm
        # Seed the already initialized Rust TLS for the level manager.
        tls = m.alloc(24)
        m.wr(tls, words(0x1234, 0x5678, 1))
        self.hook(0x94ECD0, lambda _: tls)
        self.entry = 0x3B0830
        self.hasher = (0x47DAA0, 0x47DC00, 0x47E020, 0x47E020, 0x47DD60)
        check(m.rd(0x19E830, 16) + m.rd(0x19D3D0, 4) == NAMES[1].encode())
        check(m.rq(0x9BAA78) == 0x8A7CE0 and m.rq(0x9BA720) == 0x8AA2C0)
        check(m.rq(0x9BB2F8) == 0x88DCC0)
        for a in (0x406250, 0x4061A0, 0x406BB0, 0x407580, 0x407630):
            self.hook(a, self.noop)
        self.observe(0x3B34CC, self.done)
        for a, fn in [
            (0x3EC9C0, self.empty_text),
            (0x3ECCA0, self.count_text),
            (0x925410, self.panic),
            (0x449BD0, self.cast),
            (0x3AC770, self.named),
            (0x3AE9E0, self.description),
            (0x3AF0A0, self.named),
            (0x3EC130, self.label_text),
            (0x4DD350, self.label_text),
            (0x3EC6F0, self.set_icon),
            (0x8A7CE0, self.nil),
            (0x3A01A0, self.clear_icon),
            (0x8AA2C0, self.drop_variant),
            (0x88D750, self.unref_texture),
            (m.rq(0x9BB2F8), self.ref_texture),
            (0x8AB200, self.visible),
        ]:
            self.hook(a, fn)
        return 0x4AD380

    def install_player(self, path):
        m = self.vm
        self.entry = m.pick("::CommandBusHost>::on_populate_join_level_popup")
        hash_suffix = "::hash_one::<&gw2_rebuild::graphwar_"
        self.hasher = (
            screen_hash(m, self.entry),
            m.pick(hash_suffix + "mode_manager::AxisMode>"),
            m.pick(hash_suffix + "mode_manager::FunctionMode>"),
            m.pick(hash_suffix + "turn_manager::TurnMode>"),
            m.pick(hash_suffix + "mode_manager::TimeMode>"),
        )
        group = "control::re_export::Control" if self.old else "canvas_item::re_export::CanvasItem"
        gen = "godot_core::gen::classes::"
        gd = "godot_core::obj::gd::Gd<" + gen
        node = gen + "node::re_export::Node"
        lookup = "::GraphwarNodes>::get_node_by_name_rec::<" + gen
        desc = m.pick(lookup + "text_edit::re_export::TextEdit>")
        self.specialized = specialized_description(m, desc)
        self.hook(desc, self.description)
        for item in (
            group,
            "texture_2d::re_export::Texture2D",
            "node::re_export::Node",
            "label::re_export::Label",
            "text_edit::re_export::TextEdit",
            "button::re_export::Button",
        ):
            name = "<godot_core::obj::raw_gd::RawGd<" + gen + item + ">>::check_rtti"
            for pc in m.sites(name):
                self.hook(pc, self.noop)
        text = (
            "&godot_core::builtin::strings::gstring::GString" if self.old else "&alloc::string::String"
        )
        tex = "&" + gd + "texture_2d::re_export::Texture2D>"
        icon = tex if self.old else "core::option::Option<" + tex + ">"
        for suffix, fn in (
            (gd + group + ">>::owned_cast::<" + node + ">", self.cast),
            (lookup + "label::re_export::Label>", self.named),
            (lookup + "button::re_export::Button>", self.named),
            ("::Label>::set_text::<" + text + ">", self.label_text),
            ("::TextEdit>::set_text::<" + text + ">", self.label_text),
            ("::Button>::set_text::<" + text + ">", self.count_text),
            ("::Button>::set_button_icon::<" + icon + ">", self.set_icon),
            ("::Variant>::nil", self.nil),
            ("::Object>::call::<&str>", self.clear_icon),
            ("::Variant as core::ops::drop::Drop>::drop", self.drop_variant),
            ("::RefCounted>::init_ref", self.ref_texture),
            ("::RefCounted>::unreference", self.unref_texture),
            ("::BindingStorage>::ensure_main_thread", self.noop),
            ("::CanvasItem>::set_visible", self.visible),
            ("core::option::unwrap_failed", self.panic),
        ):
            self.hook(m.pick(suffix), fn)
        if self.old:
            self.hook(m.pick("::GString>::new"), lambda _: self.token("arg", ""))
            self.hook(m.pick("::GString as core::convert::From<&str>>::from"), self.new_gstring)
            layout = linux_player_layout(m, path)
            self.binding = layout.binding
            m.wr(self.binding + layout.live, b"\1")
            self.engine_stub(0x11E0, self.drop_string)
        else:
            self.hook(m.pick("::Button>::set_text::<&str>"), self.empty_text)
        return m.pick("::GraphwarLevelManager>::new")

    def visible(self, u):
        raise AssertionError("unexpected visibility write before popup handover")

    def s(self, text):
        val = text.encode()
        p = self.vm.alloc(len(val))
        self.vm.wr(p, val)
        return words(len(val), p, len(val))

    def put(self, a, hasher, row, string_key=False):
        m = self.vm
        m.wr(a, bytes(48))
        if string_key:
            args = struct.unpack("<QQ", row[8:24])
        else:
            m.wr(a, row[:1])
            args = (a,)
        h = m.invoke(hasher, a + 0x20, *args)
        i = h & 15
        slot = m.alloc(len(row) * 16 + 32, 16) + len(row) * 16
        ctrl = bytearray([0xFF] * 16)
        ctrl[i] = h >> 57
        m.wr(slot, bytes(ctrl) * 2)
        m.wr(slot - len(row) * (i + 1), row)
        m.wr(a, words(slot, 15, 13, 1, 0, 0))

    def done(self, u):
        check(self.orig)
        m = self.vm
        p = self.root + 0xB0
        check(m.rd(m.rq(p + 8), m.rq(p + 16)) == self.key)
        raise Done

    def panic(self, u):
        p = u.reg_read(DI)
        m = self.vm
        check(m.rd(m.rq(p), m.rq(p + 8)) == b"src/graphwar_root_node.rs")
        line = struct.unpack("<II", m.rd(p + 16, 8))
        check(self.missing is not None)
        if self.orig:
            check(line == LOCS[self.missing], (line, self.missing))
        else:
            check(not self.old and line[0] > 0 and line[1] > 0)
            self.locations[self.missing] = line
        self.event("panic", *line)
        raise Done

    def cast(self, u):
        p, obj, idx = values(u, DI, SI, DX)
        check((obj, idx) == (123, 456))
        self.vm.wr(p, words(0, 123, 456))
        self.event("cast")

    def named(self, u):
        self.lookup(u, NAMES.index(self.plain(u, CX, R8)))

    def description(self, u):
        if not self.orig and not self.specialized:
            check(u.reg_read(R8) == len(NAMES[1]))
            check(self.plain(u, CX, R8) == NAMES[1])
        self.lookup(u, 1)

    def lookup(self, u, i):
        p, obj, idx = values(u, DI, SI, DX)
        check((obj, idx) == (123, 456))
        self.event("lookup", i)
        self.vm.wr(p, words(0, 0, 0) if self.missing == i else words(1, 600 + i, 700 + i))

    def field(self, u):
        obj = self.vm.rq(u.reg_read(DI))
        check(600 <= obj <= 605, obj)
        return obj - 600

    def text_value(self, u):
        m = self.vm
        p = u.reg_read(SI)
        if not self.old:
            return m.rd(m.rq(p + 8), m.rq(p + 16)).decode()
        return self.gstrings[m.rq(p)][1]

    def label_text(self, u):
        i = self.field(u)
        v = self.text_value(u)
        if i == 0:
            check(v == self.row["title"])
        else:
            check(i == 1)
            check(
                len(v.encode()) == self.row["description_len"]
                and zlib.crc32(v.encode()) == self.row["description_crc32"]
            )
        self.event("text", i, v if i == 0 else (len(v.encode()), zlib.crc32(v.encode())))

    def count_text(self, u):
        check(self.field(u) == 5)
        self.event("text", 5, self.text_value(u))

    def empty_text(self, u):
        check(self.field(u) == 5 and self.plain(u, SI, DX) == "")
        self.event("text", 5, "")

    def texture(self, u, r):
        p = u.reg_read(r)
        m = self.vm
        i = m.rq(p) - 800
        check(2 <= i <= 5 and m.rq(p + 8) == 900 + i, (p, i))
        return i

    def ref_texture(self, u):
        self.refs.consume(u)
        i = self.texture(u, DI)
        self.active[i] += 1
        self.event("ref", i, self.vm.rq(self.textures + 16))
        return 1

    def unref_texture(self, u):
        self.refs.consume(u)
        i = self.texture(u, DI)
        self.active[i] -= 1
        check(self.active[i] == 0)
        self.event("unref", i, self.vm.rq(self.textures + 16))
        return 0

    def set_icon(self, u):
        i = self.field(u)
        check(u.reg_read(SI), ("expected dynamic nil clear, got typed None", i))
        check(self.texture(u, SI) == i and self.active[i] == 1)
        self.event("icon", i, self.vm.rq(self.textures + 16))

    def nil(self, u):
        check(not self.variants)
        self.variants.append(("arg", u.reg_read(DI)))
        self.vm.wr(u.reg_read(DI), bytes(24))
        self.event("nil")

    def clear_icon(self, u):
        out, button, p, n, v, k = values(u, DI, SI, DX, CX, R8, R9)
        m = self.vm
        check(
            m.rq(button) == 605
            and m.rd(p, n) == b"set_button_icon"
            and k == 1
            and m.rd(v, 24) == bytes(24)
        )
        if self.old:
            # The old optimized build moves the nil Variant to the slice and
            # reuses its original slot for the result. Check both final owners.
            check(self.variants == [("arg", out)])
            self.variants = [("arg", v)]
        check(self.variants == [("arg", v)] and out != v, "Variant clear arguments")
        self.variants.append(("result", out))
        m.wr(out, bytes(24))
        self.event("clear_icon", 5)

    def drop_variant(self, u):
        check(self.variants, "unexpected Variant drop")
        which, p = self.variants.pop()
        check(u.reg_read(DI) == p and self.vm.rd(p, 24) == bytes(24), which)
        self.event("drop", which)

    def run_popup(self, level_id=0, no_tex=(), missing=None, decoy=False):
        self.events = []
        self.missing = missing
        m = self.vm
        self.row = TRUTH[level_id]
        self.key = self.row["key"].encode()
        m.wr(self.cmd, self.key)
        modes = struct.pack("<I", self.row["mode_word"])
        for i in range(2, 6):
            a = self.textures + 24 + 48 * (i - 2)
            if i not in no_tex or decoy:
                mode = modes[(2, 0, 1, 3)[i - 2]]
                if i in no_tex:
                    mode = 0 if mode else 1
                self.put(a, self.hasher[i - 1], words(mode, 800 + i, 900 + i))
            else:
                m.wr(a, bytes(48))
        try:
            m.invoke(self.entry, self.root, self.cmd, len(self.key))
            check(not self.orig, ("did not reach popup tail", self.events))
        except Done:
            pass
        except Exception:
            print(
                "guest interrupted",
                hex(m.uc.reg_read(IP)),
                hex(m.rq(m.uc.reg_read(SP))),
                self.events[-10:],
            )
            raise
        self.refs.finish()
        check(not any(self.active.values()) and m.rq(self.textures + 16) == 0, self.active)
        check(not self.gstrings and not self.variants)
        return self.events


def projected(trace):
    return [
        e[:2] if e[0] == "icon" else e
        for e in trace
        if e[0] in ("lookup", "text", "icon", "clear_icon", "panic")
    ]


def lifecycle(trace):
    return [e for e in trace if e[0] in ("ref", "unref", "lookup", "icon", "cast")]


def commanded(trace):
    return [e[2] for e in trace if e[:2] == ("text", 5)]


def popup_trace(events):
    return [e for e in events if e[0] not in {"alloc", "free", "realloc"}]


def verify(vm, trace=False, records=None):
    if records is None:
        records = {}
    answers = {}
    for n, r in enumerate(TRUTH):
        for absent in (None, 2, 3, 4, 5):
            events = vm.run_popup(n, () if absent is None else (absent,))
            records[n, absent, False] = popup_trace(events)
            limit = r["turn_limit"]
            variants = [e for e in events if e[0] in ("nil", "clear_icon", "drop")]
            check(
                variants
                == (
                    [("nil",), ("clear_icon", 5), ("drop", "result"), ("drop", "arg")]
                    if limit is not None
                    else []
                ),
                (n, variants),
            )
            order = [2, 3, 4] + ([5] if limit is None else [])
            icons = [i for i in order if i != absent]
            check([e[1] for e in events if e[0] == "lookup"] == list(range(6)))
            check([e[1] for e in events if e[0] == "icon"] == icons, (n, absent, events))
            check((("clear_icon", 5) in events) == (limit is not None))
            if limit is not None:
                check(commanded(events) == [str(limit)])
            elif absent != 5:
                check(commanded(events) == [""])
            else:
                check(commanded(events) == ([] if not vm.old else [""]))
            if not vm.old:
                expected = []
                for i in range(6):
                    expected.extend([("cast",), ("lookup", i)])
                    if i in icons:
                        expected.extend([(op, i, 1) for op in ("ref", "icon", "unref")])
            else:
                expected = [("cast",), ("lookup", 0), ("lookup", 1)] + [("ref", i, 1) for i in icons]
                for i in range(2, 6):
                    expected.append(("lookup", i))
                    if i in icons:
                        expected.append(("icon", i, 0))
                expected.extend([("unref", i, 0) for i in reversed(icons)])
            check(lifecycle(events) == expected, (n, absent, lifecycle(events), expected))
            answers[n, absent] = projected(events)
            if absent is not None:
                decoy = vm.run_popup(n, (absent,), decoy=True)
                check(projected(decoy) == answers[n, absent] and lifecycle(decoy) == expected)
                records[n, absent, True] = popup_trace(decoy)
                check(records[n, absent, False] == records[n, absent, True], (n, absent, "decoy"))
    # The real metadata for both levels has time mode 5. Hold the same
    # missing mode constant across the two commands.
    check(TRUTH[1]["mode_word"] == TRUTH[0]["mode_word"] == 0x05030000)
    paths = []
    for n, absent in ((1, (5,)), (0, (5,)), (0, ())):
        t = vm.run_popup(n, absent)
        paths.append(commanded(t))
        if trace:
            print(n, absent, t)
    check(paths == [["5"], [] if not vm.old else [""], [""]])
    print("time text writes by level 1, 0, 0 with restored icon", paths)
    # After trapping, inspect only the pre-unwind effects. No re-entry into
    # the trapped frame. New invocations reset the guest stack.
    for i in range(6):
        events = vm.run_popup(0, missing=i)
        if not vm.old:
            line = LOCS[i] if vm.orig else vm.locations[i]
            check(events[-2:] == [("lookup", i), ("panic", *line)])
            records["missing", i] = popup_trace(events[:-1]) + [("panic", i)]
            check([e[1] for e in events if e[0] == "lookup"] == list(range(i + 1)))
        else:
            check([e[1] for e in events if e[0] == "lookup"] == list(range(6)))
            check(not any(e[0] == "panic" or (e[0] in ("text", "icon") and e[1] == i) for e in events))
    if not vm.orig and not vm.old:
        check(len(set(vm.locations.values())) == 6)
        if trace:
            print("player unwrap locations", vm.locations)
    print("missing nodes", "unwrap_failed" if not vm.old else "continue", len(NAMES))
    vm.refs.finish()
    print("popup outer RefCounted checks", vm.refs.count)
    return answers


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--previous", type=Path)
    p.add_argument("--player", type=Path)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    print("original Linux", SHA256)
    expected = {}
    ref = verify(Popup(), args.trace, expected)
    print(
        "original popup matrix",
        len(ref),
        "plus",
        len(TRUTH) * 4,
        "same results with nonempty wrong-key texture tables",
    )
    if args.player:
        matched = {}
        actual = verify(Popup(args.player), args.trace, matched)
        check(actual == ref)
        check(len(matched) == len(expected) == 105 + 84 + 6)
        for key in expected:
            check(expected[key] == matched[key], (key, expected[key], matched[key]))
        print("player: 105 popup traces, 84 wrong-key texture traces, 6 pre-unwind traces match")
    if args.previous:
        check(
            hashlib.sha256(args.previous.read_bytes()).hexdigest() == BEFORE,
            "unexpected previous player",
        )
        old = verify(Popup(args.previous, previous=True), args.trace)
        mismatch = []
        for k in ref:
            if old[k] != ref[k]:
                check(old[k] == ref[k] + [("text", 5, "")])
                mismatch.append(k)
        check(mismatch == [(n, 5) for n, r in enumerate(TRUTH) if r["turn_limit"] is None])
        print("previous popup matrix", len(old), "matching UI events", len(old) - len(mismatch))
        print(
            "extra time-text clear only when missing selected time texture",
            [TRUTH[n]["key"] for n, _ in mismatch],
        )


if __name__ == "__main__":
    main()
