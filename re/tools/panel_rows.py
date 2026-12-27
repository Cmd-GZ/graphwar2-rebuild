#!/usr/bin/env python3
"""Run the Linux replay panel through the final RichTextLabel writes.

Use the same synthetic Godot handles, replay client and game event path as
panel_history.py. Run the full row formatter, observing its inputs, borrows,
text overloads and buffer releases. Stop before the play/pause controls.
"""

import argparse
import gc
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE

from entity_ring_oracle import initial
from linux_oracle import _require as check
from panel_history import Panel
from play_screen_process_oracle import LOOKUP
from play_text_oracle import OPS, LINUX
from player_machine import DI, SI, DX, XMM0, module_getter

STRING = "::RichTextLabel>::append_text::<&alloc::string::String>"
SLICE = "::RichTextLabel>::append_text::<&str>"
HISTORY = ("History", "Name")
CURRENT = ("Turn", "Function", "Soldier", "Name")


class Reader(Panel):
    def __init__(self, path):
        super().__init__(path)
        self.cells = {}
        for key, orig in LOOKUP.items():
            if self.ref:
                get, recv = orig, self.registry + 24
            else:
                name = {
                    "Tick": "GraphwarTickHandler",
                    "History": "FunctionHistoryRecorder",
                }.get(key, f"Graphwar{key}Manager")
                [module] = {
                    n.split("::get_module::<")[-1][:-1]
                    for _, n in self.symbols
                    if "::get_module::<gw2_rebuild::" in n and n.endswith(f"::{name}>")
                }
                get, recv = module_getter(self, module, self.registry, self.client)
            cell = self.invoke(get, recv)
            check(
                cell and self.rq(cell) > 1 and self.rq(cell + 16) == 0, ("lookup", key)
            )
            self.wr(cell, struct.pack("<Q", self.rq(cell) - 1))
            self.cells[key] = cell
        check(len(set(self.cells.values())) == len(self.cells))
        if self.ref:
            entry = 0x3D9590
            self.debug = 0x3D93C0
            sites = dict(zip(OPS, LINUX, strict=True))
            del sites["cast"], sites["replace"]
        else:
            entry = self.pick("::GraphwarPlayScreenControl>::append_function_entry")
            self.debug = self.pick("::GraphwarPlayScreenControl>::append_debug_text")
            label = "::RichTextLabel>::"
            sites = {"str": self.pick(SLICE), "size": self.pick("::Control>::get_size")}
            if any(n.endswith(STRING) for _, n in self.symbols):
                sites["string"] = self.pick(STRING)
            for key in ("color", "font", "outline_size", "outline_color", "pop"):
                op = {"font": "push_font_size", "pop": "pop"}.get(key, "push_" + key)
                sites[key] = self.pick(label + op)
        # The parent probe stops at the row formatter. Let this one run.
        check(self.hooks.pop(entry) == self.append_entry)
        self.uc.hook_add(UC_HOOK_CODE, self.enter, begin=entry, end=entry)
        for key, pc in sites.items():
            self.hook(pc, lambda u, op=key: self.draw(u, op))
        casts = (
            [LINUX[0]]
            if self.ref
            else [
                pc
                for pc, n in self.symbols
                if "::RawGd<" in n and n.endswith("::RichTextLabel>>::check_rtti")
            ]
        )
        check(casts)
        for pc in casts:
            check(pc in self.hooks)
            self.hooks[pc] = self.type_check
        self.watched = {}
        dealloc = self.one("__rustc::__rust_dealloc")
        self.free = self.hooks[dealloc]
        self.hooks[dealloc] = self.release
        self.uc.ctl_flush_tb()
        self.reset()

    def reset(self):
        self.log, self.life, self.calls = [], [], []
        self.active = False
        check(not self.watched, "missing String release")

    def held(self):
        result = []
        for key, cell in self.cells.items():
            count = self.rq(cell + 16)
            check(count in (0, 1), ("borrow count", key, count))
            if count:
                result.append(key)
        return tuple(result)

    def track(self, ptr, n, kind):
        if not n:
            return
        check(
            self.blocks[ptr][0] >= n and ptr not in self.watched, ("buffer", kind, ptr)
        )
        self.watched[ptr] = kind

    def release(self, u):
        ptr = u.reg_read(DI)
        if ptr in self.watched:
            self.life.append(
                ("free", self.watched.pop(ptr), self.writes, self.pops, self.held())
            )
        return self.free(u)

    def start(self, what, text):
        check(not self.active and not self.watched, "previous row still live")
        self.active = what
        self.writes = self.pops = 0
        self.guards = self.held()
        self.log.append((what, self.guards))
        self.life.append((what, self.guards))
        self.track(self.rq(text + 8), self.rq(text + 16), "input")

    def enter(self, u, *_):
        super().append_entry(u)
        self.start("entry", u.reg_read(DX))

    def on_clone(self, u, pc, *_):
        if not self.reading:
            return
        if self.active:
            self.life.append(
                (
                    "copy",
                    self.decode(u.reg_read(SI)),
                    self.writes,
                    self.pops,
                    self.held(),
                )
            )
        else:
            super().on_clone(u, pc)
            self.log.append(("clone", self.clones[-1], self.held()))

    def type_check(self, u):
        if self.active:
            check(self.ctrl + 56 == u.reg_read(DI), "label RTTI operand")
            if self.writes == 2 and self.active == "entry":
                self.life.append(("wrap guard", self.held()))

    def draw(self, u, op):
        check(self.active and u.reg_read(DI) == self.ctrl + 56, ("label", op))
        check(self.guards == self.held(), ("changed borrow in row", op))
        p = u.reg_read(SI)
        if op == "size":
            u.reg_write(XMM0, struct.unpack("<I", struct.pack("<f", 674.5))[0])
        if op in ("str", "string"):
            if op == "string":
                value = self.decode(p)
                p, size = self.rq(p + 8), self.rq(p + 16)
            else:
                size = u.reg_read(DX)
                value = self.rd(p, size).decode() if size else ""
            if self.active == "entry" and self.writes in (0, 2):
                self.track(p, size, "name" if self.writes == 0 else "wrapped")
            if self.active == "debug" and not self.writes:
                check(self.watched[p] == "input", "debug argument")
            self.writes += 1
            self.calls.append(op)
            self.log.append(("write", value))
        elif op == "pop":
            self.pops += 1
            if self.pops == (4 if self.active == "entry" else 3):
                self.active = False
            self.log.append((op,))
        elif op in ("color", "outline_color"):
            self.log.append((op, self.rd(p, 16)))
        elif op in ("font", "outline_size"):
            self.log.append((op, p & 0xFFFFFFFF))
        else:
            check(op == "size")
            self.log.append((op,))

    def finish(self, before):
        check(
            not self.active and not self.held() and not self.watched,
            "end of panel refresh",
        )
        check(
            self.blocks == before,
            ("live buffers", set(self.blocks).symmetric_difference(before)),
        )
        return self.log, self.calls, self.life

    def run(self, events=(), **kwargs):
        self.reset()
        if events:
            self.feed(events)
        before = self.blocks.copy()
        frame = self.frame(**kwargs)
        # The panel still owns its timer string at the artificial cutoff.
        [timer] = self.blocks.keys() - before.keys()
        stamp = b"src/graphwar_play_screen_control.rs:561"
        check(
            self.rd(timer, len(stamp)) == stamp
            and self.blocks[timer] == (len(stamp), 1)
        )
        before[timer] = self.blocks[timer]
        return (frame.ops, frame.flags, *self.finish(before))

    def debug_line(self):
        self.reset()
        before = self.blocks.copy()
        text = b"save/123.png"
        tmp = self.alloc(24)
        buf = self.new(len(text), 1)
        self.wr(buf, text)
        self.wr(tmp, struct.pack("<3Q", len(text), buf, len(text)))
        self.start("debug", tmp)
        self.invoke(self.debug, self.ctrl, tmp)
        return [], b"", *self.finish(before)


def sample(path):
    r = Reader(path)
    r.feed(initial())

    def function(soldier, raw, corrected):
        return "FunctionInfo", dict(
            owner_id=soldier, function=raw, corrected_function=corrected
        )

    def name(player, value):
        return "NameInfo", dict(entity_id=player, name=value)

    def remove(entity):
        return "EntityRemoved", dict(entity_id=entity)

    def state(value):
        return "GameStateInfo", dict(game_state=value)

    rows = {"debug": r.debug_line()}
    rows["empty"] = r.run(toggle=True)
    rows["missing"] = r.run([function(107, "raw+7", "cor+7")])
    rows["name-alone"] = r.run([name(7, "Seven")])
    rows["shown"] = r.run(refresh=0)
    rows["second"] = r.run([name(11, "十一"), function(111, "raw+11", "cor+11")])
    rows["dup"] = r.run([function(107, "y", "cor+7")])
    rows["blank"] = r.run([name(7, ""), function(111, "", "")])
    rows["operators"] = r.run(
        [
            ("FunctionModeInfo", dict(function_mode="DiffEqFunction")),
            function(111, "x\u200b+2", "π(x+1)^2*3/4-🦊"),
        ]
    )
    rows["raw-only"] = r.run([function(107, "ignored", None)])
    rows["orphan"] = r.run([name(33, "Thirty"), function(133, "x+33", "cor+33")])
    rows["announce"] = r.run([("TurnInfo", dict(player_id=33, soldier_id=133))])
    rows["bound"] = r.run(
        [
            ("SoldierInfo", dict(player_id=33, soldier_id=133)),
            function(133, "x+34", "cor+34"),
        ]
    )
    rows["remove-soldier"] = r.run([remove(133)])
    rows["remove-player"] = r.run([remove(33)])
    rows["restore-name"] = r.run([name(33, "Again")])
    rows["history-only"] = r.run([state("ExecutingResults")])
    rows["off"] = r.run(toggle=True)
    rows["back"] = r.run(toggle=True)
    return rows


def mac():
    import capstone as cs
    from macos_symbols import images

    for arch, image in images().items():
        dis = (
            cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
            if arch == "x86_64"
            else cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        )
        targets = {}
        for suffix, label in (
            (STRING, "string"),
            (SLICE, "str"),
            ("<str>::replace::<&str>", "replace"),
        ):
            [named] = [n for n in image.names if n.endswith(suffix)]
            targets[image.one(named)] = label
        check(len(targets) == 3)
        for method, sequence in (
            (
                "append_function_entry",
                ["string", "str"] + 7 * ["replace"] + ["string", "str"],
            ),
            ("append_debug_text", ["string", "str"]),
        ):
            pc = image.one(
                "<graphwarrust::graphwar_play_screen_control::GraphwarPlayScreenControl>::"
                + method
            )
            calls = []
            for site, _, op, arg in dis.disasm_lite(image.span(pc), pc):
                if op in {"call", "bl"} and arg.startswith(("0x", "#0x")):
                    to = int(arg.lstrip("#"), 16)
                    if to in targets:
                        calls.append((targets[to], hex(site), hex(to)))
            check([name for name, _, _ in calls] == sequence, (arch, method, calls))
            print(
                arch,
                method,
                hex(pc),
                len(calls),
                "direct calls",
                calls[0][1:],
                calls[-1][1:],
            )


def contracts(ops, previous):
    calls, life = [], []
    if not ops:
        return calls, life
    for kind, text, guards in ops:
        if kind == "debug":
            calls.extend(["str" if previous else "string", "str"])
            life.extend([("debug", ()), ("free", "input", 2, 3, ())])
            continue
        check(kind == "entry" and guards in {CURRENT, HISTORY})
        calls.extend(["str", "str"] * 2 if previous else ["string", "str"] * 2)
        life.append((kind, guards))
        if previous:
            life.append(("wrap guard", guards))
            if text:
                life.extend(
                    [("free", "wrapped", 4, 4, guards), ("free", "input", 4, 4, guards)]
                )
            life.append(("free", "name", 4, 4, guards))
        else:
            life.extend(
                [
                    ("free", "name", 1, 0, guards),
                    ("wrap guard", guards),
                    ("copy", text, 2, 0, guards),
                ]
            )
            if text:
                life.extend(
                    [("free", "input", 2, 0, guards), ("free", "wrapped", 3, 0, guards)]
                )
    return calls, life


def compare(ref, rows, previous=False, verbose=True):
    check(ref.keys() == rows.keys())
    entries = current = overloads = releases = 0
    for label, (ops, flags, log, calls, life) in rows.items():
        check(
            (ops, flags, log) == ref[label][:3],
            (label, "row data, borrows or rich text"),
        )
        writes = [op for op in log if op[0] == "write"]
        if label == "debug":
            arguments = [("debug", None, ())]
        else:
            locks = [x[1] for x in log if x[0] == "entry"]
            arguments = [
                ("entry", row[1], guard)
                for row, guard in zip(ops[1:], locks, strict=True)
            ]
            entries += len(arguments)
            current += locks.count(CURRENT)
            check(len(writes) == 4 * len(arguments), label)
        wanted, freed = contracts(arguments, previous)
        check(calls == wanted, (label, "overloads", calls, wanted))
        check(life == freed, (label, "lifetimes", life, freed))
        overloads += len(calls)
        releases += sum(x[0] == "free" for x in life)
    if verbose:
        print(
            "previous" if previous else "match",
            len(rows) - 1,
            "frames + debug",
            entries,
            "entries",
            current,
            "current",
            entries - current,
            "history",
            overloads,
            "writes",
            releases,
            "releases",
        )


def anchors(rows):
    def text(label):
        return [op[1] for op in rows[label][0][1:]]

    check(rows["missing"][0] == ["clear"])
    check(rows["missing"][2] == [("clone", (1, "raw+7"), CURRENT[:-1])])
    check(rows["name-alone"][0] == [])
    check(text("shown") == ["raw+7", "cor+7"])
    check(text("dup")[-3:] == ["cor+7", "cor+11", "cor+7"])
    check(text("blank").count("") == 2)
    check(text("raw-only") == text("orphan") == text("announce"))
    check(text("bound").count("x+34") == 1)
    check("x+34" not in text("remove-soldier") and "cor+34" in text("remove-soldier"))
    check("cor+34" not in text("remove-player"))
    check(rows["restore-name"][0][3][:2] == ("Again", "cor+34"))
    check(text("history-only") == text("back") == text("restore-name")[2:])
    check(rows["off"][0] == ["clear"])


def reject(ref):
    from copy import deepcopy

    for field, index, mutation in [
        (0, 1, lambda row: row[2]),
        (0, -1, lambda row: row[1]),
        (1, 0, lambda row: bytes(5)),
        (2, 0, lambda row: ("clone", (1, "raw+7"), CURRENT)),
        (2, 3, lambda row: ("entry", HISTORY)),
        (2, 9, lambda row: ("write", "wrong")),
        (3, 0, lambda row: "str"),
        (4, 1, lambda row: ("free", "name", 4, 4, CURRENT)),
        (4, 2, lambda row: row[3]),
        (4, 3, lambda row: ("copy", "cor+7", 2, 0, CURRENT)),
        (4, 4, lambda row: ("free", "input", 3, 0, CURRENT)),
        (4, 5, lambda row: ("free", "wrapped", 4, 0, CURRENT)),
    ]:
        bad = deepcopy(ref)
        r = list(bad["shown"])
        if field == 1:
            r[1] = mutation(r[1])
        else:
            r[field][index] = mutation(r[field])
        bad["shown"] = tuple(r)
        try:
            compare(ref, bad, verbose=False)
        except AssertionError:
            continue
        raise AssertionError(("mutation accepted", field, index))
    print("12 row/order/borrow/lifetime mutations rejected")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--mac", action="store_true")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if args.mac:
        mac()
    ref = sample(None)
    anchors(ref)
    compare(ref, ref)
    if args.negative:
        reject(ref)
    for previous, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            gc.collect()
            compare(ref, sample(path.resolve(strict=True)), previous)


if __name__ == "__main__":
    main()
