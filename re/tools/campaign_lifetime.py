#!/usr/bin/env python3
"""Observe the campaign save and button boundaries, using only synthetic save data.

Run against Linux 2.0.60, with an optional optimized player before or after
the change. Supply engine results at FileAccess, Display, node and UI boundaries.
No real files are opened by guest code. The allocator is instrumented.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from campaign_guest import BEFORE, CampaignGuest, values, words
from gdext_layout import linux_player_layout
from gdext_legacy_calls import LegacyCalls
from refcounted_checks import RefChecks
from linux_oracle import ROOT, SHA256
from linux_oracle import _require as check
from player_machine import CX, DI, DX, IP, R8, SI, SP, Machine

PATH = "user://campaign.save"
MASK = (1 << 64) - 1


class AbsentButton(Exception):
    pass


class LegacyCampaign:
    """Offer the existing hooks a local name view, without changing the ELF symbols."""

    def __init__(self, m):
        graph = LegacyCalls(m)
        self.vm = m
        self.symbols = list(m.symbols)

        def add(name, pc):
            check(not graph.matching(name), ("mixed campaign symbols", name))
            self.symbols.append((pc, name))
            return pc

        owner = "gw2_rebuild::graphwar_campaign_control::GraphwarCampaignControl"
        classes = "godot_core::gen::classes::"
        rtti = "godot_core::obj::raw_gd::RawGd<T>::check_rtti"
        file = classes + "file_access::re_export::FileAccess"
        ref = classes + "ref_counted::re_export::RefCounted"
        canvas = classes + "canvas_item::re_export::CanvasItem"
        binding = "godot_ffi::binding::single_threaded::BindingStorage"

        def method(name):
            return add(f"<{owner}>::{name}", m.one(f"{owner}::{name}"))

        parse = method("get_level_as_int")
        get = method("get_current_level")
        save = method("save_current_level")
        show = method("show_hide_campaign_levels")
        check(
            graph.targets(get).count(parse) == 1 and graph.targets(save).count(parse) == 3,
            "campaign parse",
        )
        check(graph.targets(save).count(show) == 1, "campaign show")

        # Both &str and &String survive under the same method name.
        arg = "AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg"
        plain = m.one("<&str as godot_core::meta::args::as_arg::" + arg)
        for op, count in (("open", 2), ("store_string", 1)):
            pc = graph.called(save, f"{file}::{op}", count)
            if op == "open":
                check(pc == graph.called(get, f"{file}::open"), "campaign open")
            check(graph.called(pc, arg) == plain, ("campaign argument", op))
            add(f"<{file}>::{op}::<&str>", pc)

        # Distinguish the button specialization by its recursive cast.
        nodes = "gw2_rebuild::graphwar_nodes::GraphwarNodes"
        lookup = graph.called(show, nodes + "::get_node_by_name")
        rec = graph.called(lookup, nodes + "::get_node_by_name_rec")
        check(graph.targets(rec).count(rec) == 1, "campaign node recursion")
        button = classes + "button::re_export::Button"
        cast = graph.called(rec, "godot_core::obj::gd::Gd<T>::owned_cast")
        check(graph.class_id(cast) == "Button", "campaign lookup cast")
        add(f"<{nodes}>::get_node_by_name::<{button}>", lookup)

        # Keep RefCounted checks live. Only the other typed checks are stubbed.
        def checked(pc, target, cls, count=1):
            calls = graph.targets(pc)
            checks = [calls[i - 1] if i else None for i, t in enumerate(calls) if t == target]
            check(len(checks) == count and len(set(checks)) == 1, ("campaign RTTI count", cls))
            site = checks[0]
            check(site in graph.matching(rtti), ("missing campaign RTTI", cls))
            check(graph.class_id(site) == cls.split("::")[-1], ("campaign RTTI type", cls))
            return site

        def direct(cls, op):
            return add(f"<{cls}>::{op}", m.one(f"{cls}::{op}"))

        read = direct(file, "get_as_text")
        close = direct(file, "close")
        unref = direct(ref, "unreference")
        store = graph.called(save, f"{file}::store_string")
        file_check = checked(save, store, file)
        for pc, count in ((get, 1), (save, 2)):
            check(checked(pc, read, file) == checked(pc, close, file, count) == file_check, "file RTTI")
        ref_check = checked(get, unref, ref)
        check(checked(save, unref, ref, 2) == ref_check, "release RTTI")
        node = classes + "node::re_export::Node"
        node_check = checked(show, lookup, node)
        check(graph.called(rec, rtti, 3) == node_check, "lookup RTTI")
        button_check = checked(show, direct(canvas, "set_visible"), button)
        for cls, pc in (
            (file, file_check),
            (ref, ref_check),
            (node, node_check),
            (button, button_check),
        ):
            add(f"<godot_core::obj::raw_gd::RawGd<{cls}>>::check_rtti", pc)
        direct(binding, "ensure_main_thread")
        direct(binding, "storage::BINDING")
        direct("godot_core::meta::class_id::ClassId", "to_cow_str")

    pick = Machine.pick

    def __getattr__(self, name):
        return getattr(self.vm, name)


class Campaign(CampaignGuest):
    def __init__(self, path=None, *, previous=False):
        super().__init__(path, previous=previous)
        m = self.vm
        self.ctrl = m.alloc(16)
        m.wr(self.ctrl, words(0x1111, 0x2222))
        self.fs = m.alloc(48)
        m.wr(self.fs, words(0, 0, 0, MASK, 0, 0))
        self.mode = 0
        self.retained = 0
        self.last = True
        self.buttons = []
        if self.orig:
            self.parse, self.get, self.save, self.show = (0x417EF0, 0x418170, 0x4183B0, 0x418820)
            for pc, fn in (
                (0x3EACF0, self.open),
                (0x8B46B0, self.get_text),
                (0x3EA720, self.store),
                (0x8B4F10, self.close),
                (0x89D700, self.display),
                (0x3AB390, self.node),
                (0x8AB200, self.visible),
                (0x88D750, self.unref),
                (0x8CF3E0, self.noop),
                (0x925410, self.unwrap),
            ):
                m.hook(pc, fn)
            for pc in (0x4076E0, 0x407630, 0x4068F0):
                m.hook(pc, self.noop)
            self.binding = m.rq(0x9BA6B0)
            m.wr(self.binding + 0x14F0, b"\1")
            self.engine_stub(0x11E0, self.drop_string)
            self.engine_stub(0x418, self.destroy)
        else:
            if any(n.endswith("::GraphwarCampaignControl::get_level_as_int") for _, n in m.symbols):
                check(not previous, "unexpected legacy historical ABI")
                m = LegacyCampaign(m)
            self.install_player(path, m)
        self.refs = RefChecks(m, self.hook, path)
        self.observe(self.parse, self.trace_parse)
        self.observe(self.show, self.trace_show)

    def install_player(self, path, m):
        def locate(owner, method):
            hits = {
                a
                for a, n in m.symbols
                if owner in n and ">::" + method in n and "::{closure" not in n and "drop_glue" not in n
            }
            check(len(hits) == 1, (owner, method, hits))
            return hits.pop()

        def bind(suffix, fn):
            hits = {a for a, n in m.symbols if n.endswith(suffix)}
            check(hits, ("missing", suffix))
            for pc in hits:
                self.hook(pc, fn)

        self.parse = locate("::GraphwarCampaignControl", "get_level_as_int")
        self.get = locate("::GraphwarCampaignControl", "get_current_level")
        self.save = locate("::GraphwarCampaignControl", "save_current_level")
        self.show = locate("::GraphwarCampaignControl", "show_hide_campaign_levels")
        for name, fn in (("alloc", self.alloc), ("realloc", self.realloc), ("dealloc", self.dealloc)):
            self.hook(m.one("__rustc::__rust_" + name), fn)
        for name in (
            "file_access::re_export::FileAccess",
            "node::re_export::Node",
            "button::re_export::Button",
        ):
            bind("::" + name + ">>::check_rtti", self.noop)
        obj = "&godot_core::builtin::strings::gstring::GString" if self.old else "&str"
        bind("::FileAccess>::open::<" + obj + ">", self.open)
        bind("::FileAccess>::get_as_text", self.get_text)
        bind("::FileAccess>::store_string::<" + obj + ">", self.store)
        bind("::FileAccess>::close", self.close)
        bind("::GString as core::fmt::Display>::fmt", self.display)
        bind("::RefCounted>::unreference", self.unref)
        bind("::BindingStorage>::ensure_main_thread", self.noop)
        bind(
            "::GraphwarNodes>::get_node_by_name::<godot_core::gen::classes::button::re_export::Button>",
            self.node,
        )
        bind("::CanvasItem>::set_visible", self.visible)
        bind("core::option::unwrap_failed", self.unwrap)
        if self.old:
            bind("::GString as core::convert::From<&str>>::from", self.new_gstring)
        layout = linux_player_layout(m, path)
        self.binding = layout.binding
        m.wr(self.binding + layout.live, b"\1")
        self.engine_stub(0x11E0, self.drop_string)
        self.engine_stub(0x418, self.destroy)

    def file_arg(self, u):
        if self.old:
            kind, text = self.gstrings[self.vm.rq(u.reg_read(SI))]
            check(kind == "arg")
            return text
        return self.plain(u, SI, DX)

    def open(self, u):
        mode = u.reg_read(DX if self.old else CX)
        check(not self.mode and not self.retained and mode in (1, 2))
        check(self.file_arg(u) == PATH)
        ok = self.file is not None if mode == 1 else self.write_ok
        self.event("open", mode, ok)
        if ok:
            self.mode = self.retained = mode
        self.vm.wr(u.reg_read(DI), words(1, 0x3333 + mode, 0x4444) if ok else words(0, 0, 0))

    def handle(self, u, mode):
        check(self.vm.rq(u.reg_read(DI)) == 0x3333 + mode and self.retained == mode)

    def get_text(self, u):
        self.handle(u, 1)
        self.event("get")
        return self.token("read", self.file)

    def display(self, u):
        kind, text = self.gstrings[self.vm.rq(u.reg_read(DI))]
        check(kind == "read")
        self.event("display")
        data = text.encode()
        n = len(data)
        p = self.make(n, 1) if data else 1
        if data:
            self.vm.wr(p, data)
            self.text_ptr = p
        self.vm.wr(self.vm.rq(u.reg_read(SI)), words(n, p, n))
        return 0

    def close(self, u):
        self.handle(u, self.mode)
        self.event("close", self.mode)
        self.mode = 0

    def unref(self, u):
        check(not self.mode)
        self.refs.consume(u)
        self.handle(u, self.retained)
        self.event("unref", self.retained)
        if not self.last:
            self.retained = 0
        return int(self.last)

    def destroy(self, u):
        check(self.last and self.retained and u.reg_read(DI) == 0x3333 + self.retained)
        self.event("destroy", self.retained)
        self.retained = 0

    def store(self, u):
        self.handle(u, 2)
        self.file = self.file_arg(u)
        self.event("store", self.file)
        return 1

    def trace_parse(self, u):
        self.event("parse", self.plain(u))

    def trace_show(self, u):
        check(u.reg_read(DI) == self.ctrl)
        self.event("show", u.reg_read(SI) & 0xFFFFFFFF)

    def node(self, u):
        i = len(self.buttons)
        p, q = values(u, SI, DX)
        check((p, q) == (0x1111, 0x2222), (hex(p), hex(q)))
        text = self.plain(u, CX, R8)
        check(text == f"level_{i}", text)
        self.event("button", i)
        target = words(0, 0, 0) if self.missing == i else words(1, 0x5555 + i, 0x6666)
        self.vm.wr(u.reg_read(DI), target)

    def visible(self, u):
        i = len(self.buttons)
        check(self.vm.rq(u.reg_read(DI)) == 0x5555 + i)
        visible = bool(u.reg_read(SI) & 255)
        self.event("visible", i, visible)
        self.buttons.append(visible)

    def unwrap(self, u):
        loc = u.reg_read(DI)
        m = self.vm
        name = m.rd(m.rq(loc), m.rq(loc + 8)).decode()
        check(name == "src/graphwar_campaign_control.rs", name)
        raise AbsentButton(int.from_bytes(m.rd(loc + 16, 4), "little"))

    def run(self, op, text=None, file=None, write_ok=True, last=True):
        m = self.vm
        self.file, self.write_ok, self.last = file, write_ok, last
        self.events = []
        self.buttons = []
        if op in ("parse", "save"):
            raw = text.encode()
            p = m.alloc(len(raw) or 1)
            if raw:
                m.wr(p, raw)
            n = len(raw)
            sp = m.alloc(24)
            m.wr(sp, words(n, p, n))
        if op == "save":
            args = (self.ctrl, p, n, self.fs) if self.old else (self.ctrl, sp)
        elif op == "get":
            args = (self.fs,) if self.old else ()
        elif op == "parse":
            args = (p, n)
        elif op == "show":
            args = (self.ctrl, text)
        else:
            raise ValueError(op)
        try:
            ret = m.invoke(getattr(self, op), *args)
        except AbsentButton:
            raise
        except Exception:
            print(
                "guest interrupted",
                hex(m.uc.reg_read(IP)),
                hex(m.rq(m.uc.reg_read(SP))),
                self.events[-8:],
            )
            raise
        self.refs.finish()
        check(
            not self.mode
            and not self.retained
            and not self.gstrings
            and not self.blocks
            and not self.text_ptr,
            (self.mode, self.retained, self.gstrings, self.blocks, self.text_ptr),
        )
        if op in ("get", "parse"):
            check((ret & 0xFFFFFFFF) in (0, 1))
            self.event("result", m.uc.reg_read(DX) & 0xFFFFFFFF if ret & 1 else None)
        return self.events


def fixture_cases():
    rows = [
        json.loads(line)
        for line in (ROOT / "fixtures/campaign_control_truth.jsonl").read_text().splitlines()
    ]
    for r in rows:
        op = r["op"]
        if op == "get_level_as_int":
            yield ("parse", r["input"]), r
        elif op == "get_current_level":
            yield ("get", None, r["file_text"]), r
        elif op == "save_current_level":
            yield ("save", r["new_text"], r["existing"], r["write_ok"]), r
        elif op == "show_hide_campaign_levels":
            yield ("show", r["limit"]), r


def visible_result(events):
    return [
        e
        for e in events
        if e[0] in ("result", "open", "get", "close", "store", "show", "button", "visible", "panic")
    ]


def projection(vm, r):
    buf = {
        "closes": 0,
        "result": None,
        "opens": [],
        "visibility": [],
        "final_file": vm.file,
        "writes": [],
        "show_hide_limits": [],
    }
    for k, *args in vm.events:
        if k == "result":
            buf["result"] = args[0]
        elif k == "open":
            buf["opens"].append(args)
        elif k == "close":
            buf["closes"] += 1
        elif k == "store":
            buf["writes"].append(args[0])
        elif k == "visible":
            buf["visibility"].append([f"level_{args[0]}", args[1]])
        elif k == "show":
            buf["show_hide_limits"].append(args[0])
    for k, v in buf.items():
        if k in r:
            check(v == r[k], (k, v, r))


def equal_trace(a, b):
    if a == b:
        return
    for j, (x, y) in enumerate(zip(a, b)):
        check(x == y, ("trace mismatch", j, x, y))
    raise AssertionError(("trace length", len(a), len(b)))


def negatives(reference):
    cases = []
    for key, tag1, tag2 in (
        ("read", "parse", "drop_gstring"),
        ("write", "close", "display"),
        ("write", "unref", "destroy"),
    ):
        t = reference[key].copy()
        i, j = [next(i for i, e in enumerate(t) if e[0] == tag) for tag in (tag1, tag2)]
        t[i], t[j] = t[j], t[i]
        cases.append((key, t))
    cases.append(("many", [e for e in reference["many"] if e[0] != "realloc"]))
    cases.append(("write", [e for e in reference["write"] if e != ("free", 1, 1)]))
    for key, t in cases:
        try:
            equal_trace(reference[key], t)
        except AssertionError:
            continue
        raise AssertionError(("survived negative", key))
    return len(cases)


def benchmark(current, trace=False):
    cases = list(fixture_cases())
    check(len(cases) == 80, len(cases))
    by_op = Counter()
    events = {}
    for i, (params, row) in enumerate(cases):
        events[f"fixture_{i}"] = current.run(*params)
        projection(current, row)
        by_op[params[0]] += 1
    for label, params in [
        ("read", ("get", None, "level_3")),
        ("write", ("save", "level_4", "level_3")),
        ("retain", ("save", "level_4", "level_3", True, False)),
        ("fail", ("save", "level_4", "level_3", False, False)),
        ("many", ("parse", "甲_乙_丙__丁_戊_己_庚_+23")),
        ("empty", ("save", "", "")),
        ("wrap", ("save", "level_4294967295", "level_3")),
    ]:
        t = events[label] = current.run(*params)
        if trace:
            upto = next((i for i, e in enumerate(t) if e[0] == "visible"), len(t))
            print(label, t[: upto + 2])
    check(("show", 0) in events["wrap"])
    check(("show", 5) in events["fail"] and ("open", 2, False) in events["fail"])
    check(not any(e[0] == "destroy" for e in events["retain"]))
    check(events["many"][-1] == ("result", 23))
    current.missing = 5
    try:
        current.run("show", 10)
    except AbsentButton as panic:
        check(not current.orig or panic.args == (94,), panic.args)
        check(current.buttons == [True] * 5)
        check(current.events[-1] == ("button", 5))
        check(list(current.blocks.values()) == [(12, 1)], current.blocks)
        current.event("panic", "option_unwrap")
        events["missing"] = current.events
        print("trap before unwinding", "line", panic.args[0], "button", current.missing)
    else:
        raise AssertionError("missing button did not panic")
    current.refs.finish()
    print("FileAccess outer RefCounted checks", current.refs.count)
    print("fixture cases", dict(by_op), "extra cases", len(events) - len(cases))
    return events


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, help="fixed older reference player, expected to disagree")
    ap.add_argument(
        "--player", type=Path, help="newer player with direct FileAccess<&str> calls and &String save"
    )
    ap.add_argument("--trace", action="store_true", help="print representative ordered event lists")
    args = ap.parse_args()
    print("original Linux", SHA256)
    ref = benchmark(Campaign(), args.trace)

    def io(events):
        return [e[0] for e in events if e[0] not in ("alloc", "free", "realloc")][:14]

    check(
        io(ref["read"])
        == "open get display parse drop_text drop_gstring close unref destroy result".split()
    )
    check(
        io(ref["write"])
        == "open get close unref destroy display parse parse drop_text drop_gstring open store close unref".split()
    )
    check(
        ref["many"][1:5]
        == [("alloc", 64, 8), ("realloc", 64, 8, 128), ("realloc", 128, 8, 256), ("free", 256, 8)]
    )
    check(
        ref["missing"][1:8]
        == [
            ("alloc", 6, 1),
            ("alloc", 1, 1),
            ("realloc", 6, 1, 12),
            ("free", 1, 1),
            ("button", 0),
            ("visible", 0, True),
            ("free", 12, 1),
        ]
    )
    print("swapped or omitted events rejected", negatives(ref))
    if args.previous:
        check(
            hashlib.sha256(args.previous.read_bytes()).hexdigest() == BEFORE,
            "unexpected previous player",
        )
        old = benchmark(Campaign(args.previous, previous=True), args.trace)
        for k, t in ref.items():
            equal_trace(visible_result(t), visible_result(old[k]))
        failures = [k for k, t in ref.items() if old[k] != t]
        check([ref[k] for k in ref if k not in failures] == [[("open", 1, False), ("result", None)]])
        check(
            io(old["read"])
            == "open get display drop_gstring parse close unref destroy drop_text result".split()
        )
        check(
            io(old["write"])
            == "open get display drop_gstring close unref destroy parse parse drop_text open store close unref".split()
        )
        print(
            "previous visible/file calls and values match", len(old), "full traces differ", len(failures)
        )
    if args.player:
        new = benchmark(Campaign(args.player), args.trace)
        for k, t in ref.items():
            equal_trace(t, new[k])
        print("new player all traces match", len(new))


if __name__ == "__main__":
    main()
