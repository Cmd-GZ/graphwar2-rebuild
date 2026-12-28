#!/usr/bin/env python3
"""Compare Android profile operations in the original and ARM64 players.

Use no OS service, assets, accounts or device. GString conversions, FileAccess,
OS, RTTI and the retained file's refcount are simulated at Godot boundaries.
Both guests execute the Android load parser, assignments, save serialization and
all changes to the two appearance triples. The Rust ABIs differ between images.
If store_string is inlined, retain finish_write and its wrappers and emulate a
hit for that exact Scene method, the UTF-8 constructor and the engine ptrcall.
"""

import argparse
import hashlib
import json
import struct
import subprocess
from collections import Counter
from pathlib import Path

from crossarch_emu import A64, MAGIC
from gdext_layout import cast_location, player_layout
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from player_config_oracle import DEFAULTS, ROOT
from profile_platforms import ANDROID, NAMES, AndroidRead, state
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm

OWNER = "<gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig>::"
GSTRING = "&godot_core::builtin::strings::gstring::GString"
FILE = "user://player.config"
PREVIOUS = "2d9f5857e8247b219dd5bf77b725534b3a0c88b45627be5b82669dc9799461e7"


def words(*args):
    return struct.pack(f"<{len(args)}Q", *args)


class Session(AndroidRead):
    def __init__(self, path=None, *, old_lazy=None):
        self.original = path is None
        self.owned_selection = self.original
        self.old_lazy = False if self.original else old_lazy
        self.ref_return = None
        self.ref_calls = Counter()
        self.old = False
        self.dealloc = 0x4D93F4
        GodotCalls.__init__(self, AndroidOracle() if self.original else A64(str(path)))
        self.arm = True  # The candidate isn't the hash-pinned AndroidOracle.
        self.obj, self.host, self.env_obj = (self.e.alloc(n) for n in (176, 128, 8))
        self.live, self.token = {}, 0
        self.opened = None
        self.inline_phase = None
        self.inline_writes = 0
        if self.original:
            self.entries = dict(zip(NAMES, ANDROID, strict=True))
            self.saves = [self.entries["save"]]
            self.attach(
                self.e.rq(0x8AED10),
                0x14F0,
                {
                    0x3835D8: self.ref_check,
                    0x41EE98: self.open,
                    0x41E28C: self.store,
                    0x7B2B70: self.read,
                    0x7B3300: self.close,
                    0x7D3AA4: self.unref,
                    0x7C63F4: self.fmt,
                    0x7D8D00: self.os,
                    0x36B48C: self.has,
                    0x36B180: self.get,
                },
                [0x382798, 0x382DB4],
            )
        else:
            self.player_hooks(path)
        self.uc.hook_add(UC_HOOK_CODE, self.released, begin=self.dealloc, end=self.dealloc)
        for pc in self.saves:
            self.uc.hook_add(UC_HOOK_CODE, self.begin_save, begin=pc, end=pc)
        print(
            "Reference" if self.original else "Player",
            hashlib.sha256(self.e.data).hexdigest(),
            {key: hex(pc) for key, pc in self.entries.items()},
            [hex(p) for p in self.saves],
        )

    def attach(self, table, active, hooks, rtti):
        drop = self.e.alloc(16)
        self.e.wr(table + active, b"\1")
        self.e.wq(table + 0x11E0, drop)
        self.hook(None, drop, self.drop)
        for pc, fn in hooks.items():
            self.hook(None, pc, fn)
        for pc in rtti:
            self.hook(None, pc, lambda: None)

    def player_hooks(self, path):
        header = self.e.data[:20]
        assert header.startswith(b"\x7fELF\x02\x01\x01") and header[16:] == struct.pack(
            "<HH", 3, 183
        )
        output = subprocess.check_output(["nm", "-C", "--defined-only", str(path)], text=True)
        names = [
            (int(pc, 16), n) for pc, _, n in (row.split(maxsplit=2) for row in output.splitlines())
        ]

        def many(suffix):
            return sorted({a for a, n in names if n.endswith(suffix)})

        def one(suffix):
            found = many(suffix)
            assert len(found) == 1, (suffix, found)
            return found[0]

        assert hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(self.e.data).digest()
        self.entries = {key: one(OWNER + key) for key in ("lock", "unlock")}
        (self.entries["new"],) = {a for a, n in names if n.startswith(OWNER + "new::<")}
        # The original and newer players take a String by address. Earlier
        # players take a slice. Only the players have a trailing file host.
        signatures = set()
        for action in ("hat", "face", "skin"):
            (pc, name), = [(a, n) for a, n in names if n.startswith(OWNER + "set_" + action + "::<")]
            self.entries[action] = pc
            signatures.add(name.rsplit("::GodotPlayerConfigFile", 1)[-1])
        (suffix,) = signatures
        assert suffix in (">", ", &str>"), suffix
        self.owned_selection = suffix == ">"
        self.saves = sorted({a for a, n in names if n.startswith(OWNER + "save::<")})
        (self.entries["save"],) = {
            a for a, n in names if n.startswith(OWNER + "save::<") and "GodotPlayerConfigFile>" in n
        }
        assert self.saves
        self.dealloc = one("__rustc::__rust_dealloc")
        self.old = hashlib.sha256(self.e.data).hexdigest() == PREVIOUS
        string, text = (GSTRING, GSTRING) if self.old else ("&str", "&alloc::string::String")
        hooks = {
            one(f"::FileAccess>::open::<{string}>"): self.open,
            one("::FileAccess>::get_as_text"): self.read,
            one("::FileAccess>::close"): self.close,
            one("::RefCounted>::unreference"): self.unref,
            one(
                "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt"
            ): self.fmt,
            one("::Os as godot_core::obj::traits::Singleton>::singleton"): self.os,
            one(f"::Os>::has_environment::<{string}>"): self.has,
            one(f"::Os>::get_environment::<{string}>"): self.get,
        }
        if self.old:
            hooks[one("::GString as core::str::traits::FromStr>::from_str")] = self.from_str
        layout = player_layout(self.e.data, arch="aarch64", mode="lazy" if self.old_lazy else None)
        if self.old_lazy is None:
            self.old_lazy = cast_location(self.e.data)[1] == 449
            assert layout.mode == ("lazy" if self.old_lazy else "eager"), (
                "unexpected binding layout"
            )
        store = f"::FileAccess>::store_string::<{text}>"
        if many(store):
            hooks[one(store)] = self.store
        else:
            # Use the observed table here. Negative controls intentionally set
            # the opposite expectation for RefCounted at the call site.
            assert (
                not self.old and layout.mode == "lazy" and cast_location(self.e.data)[1] == 449
            ), store
            self.inline_store(layout, hooks, one, many)
        # There can be multiple codegen units with the same demangled name.
        sites = many("::RefCounted>>::check_rtti")
        if self.old_lazy:
            assert sites and not self.old
        for pc in sites:
            assert pc not in hooks
            hooks[pc] = self.ref_check
        assert layout.binding == one("::BindingStorage>::storage::BINDING")
        assert self.e.rq(layout.got) == layout.binding
        self.attach(
            layout.binding,
            layout.live,
            hooks,
            many(("::FileAccess>>::check_rtti", "::Os>>::check_rtti")),
        )

    def inline_store(self, layout, hooks, one, many):
        # Keep the adapter running. Only the actual ptrcall may emit a store.
        start = one(
            "::GodotPlayerConfigFile as gw2_rebuild::graphwar_player_config::"
            "PlayerConfigFile>::finish_write"
        )
        scene = layout.table("scene")
        method, slot = self.e.alloc(8), self.e.alloc(8)
        self.e.wr(scene, words(1, 0))
        self.e.wq(slot, method)

        def enter(uc, pc, size, _):
            assert self.inline_phase is None and self.opened == 2 and self.text_ptr is None
            assert self.e.rd(self.arg(0), 24) == words(1, 1, 2), "inline store handle"
            self.inline_cap, self.text_ptr, self.inline_len = self.string_parts()
            self.inline_phase = "convert"

        def convert():
            assert self.inline_phase == "convert", "unexpected UTF-8 constructor"
            assert (self.arg(1), self.arg(2)) == (self.text_ptr, self.inline_len), (
                "inline text source"
            )
            token = self.gstring(self.e.rd(self.text_ptr, self.inline_len).decode())
            self.e.wq(self.arg(0), token)
            self.inline_phase = "lookup"

        def hit():
            assert self.inline_phase == "lookup", "unexpected Scene lookup"
            assert self.arg(0) == scene + 0x50 and self.e.rq(scene + 8) == (1 << 64) - 1, (
                "Scene borrow"
            )
            cls, nc, name, n, signature = struct.unpack("<5Q", self.e.rd(self.arg(1), 40))
            assert (nc, n, signature) == (10, 12, 0x8A854628), "store_string key"
            assert self.e.rd(cls, nc) == b"FileAccess" and self.e.rd(name, n) == b"store_string", (
                "store_string name"
            )
            self.e.wr(self.out(), words(0, slot + 8))
            self.inline_phase = "dispatch"

        def dispatch():
            assert self.inline_phase == "dispatch" and self.opened == 2, "unexpected ptrcall"
            assert self.e.rq(scene + 8) == 0 and (self.arg(0), self.arg(1)) == (method, 1), (
                "ptrcall target"
            )
            token = self.e.rq(self.e.rq(self.arg(2)))
            assert token == self.token and token in self.live, "ptrcall argument"
            self.events.append(("store", self.live[token].decode(), self.inline_cap))
            self.e.wr(self.arg(3), bytes([self.store_ok]))
            self.inline_writes += 1
            self.inline_phase = None

        self.uc.hook_add(UC_HOOK_CODE, enter, begin=start, end=start)
        # Main-thread identity is simulated, as are the occupied cache bucket
        # and the Godot UTF-8 and object_method_bind_ptrcall function pointers.
        hooks[one("::BindingStorage>::ensure_main_thread")] = lambda: None
        sites = many(
            "::ClassMethodKey, godot_ffi::toolbox::ClassMethodBind, "
            "std::hash::random::RandomState>>::rustc_entry"
        )
        assert sites, "missing ClassMethodKey lookup"
        for pc in sites:
            hooks[pc] = hit
        for offset, callback in ((0x250, convert), (0x410, dispatch)):
            addr = self.e.alloc(8)
            self.e.wq(layout.binding + offset, addr)
            hooks[addr] = callback
        print("Tracing store_string via ptrcalls from finish_write", hex(start))

    def from_str(self):
        self.last_str = self.arg(0), self.arg(1)
        return self.gstring(self.e.rd(self.arg(0), self.arg(1)).decode())

    def text(self, i):
        return self.live[self.e.rq(self.arg(i))].decode()

    def key(self, op):
        assert self.e.rd(self.arg(0), 16) == words(4, 3)
        name = self.e.rd(self.arg(1), self.arg(2)).decode() if not self.old else self.text(1)
        self.events.append((op, name))
        return name

    def os(self):
        self.events.append(("os",))
        return super().os()

    def open(self):
        assert self.opened is None
        if not self.old:
            name = self.e.rd(self.arg(0), self.arg(1)).decode()
            mode = self.arg(2)
        else:
            name, mode = self.text(0), self.arg(1)
        assert name == FILE and mode in (1, 2), (name, mode)
        ok = self.file is not None if mode == 1 else self.write_ok
        self.events.append(("open", mode, ok))
        self.opened = mode if ok else None
        self.e.wr(self.out(), words(int(ok), 1, 2))

    def begin_save(self, uc, pc, size, _):
        assert self.obj == self.arg(0)
        self.events.append(("save", state(self.e, self.obj)))

    def read(self):
        assert self.e.rd(self.arg(0), 16) == words(1, 2), ("read handle", hex(self.arg(0)))
        assert self.opened == 1
        self.events.append(("read",))
        return self.gstring(self.file)

    def string_parts(self):
        cap, p, n = struct.unpack("<3Q", self.e.rd(self.arg(1), 24))
        assert n <= cap < 4096
        return cap, p, n

    def store(self):
        assert self.e.rd(self.arg(0), 16) == words(1, 2), ("store handle", hex(self.arg(0)))
        assert self.opened == 2
        if not self.old:
            cap, p, n = self.string_parts()
            text = self.e.rd(p, n).decode()
        else:
            text = self.text(1)
            p, n = self.last_str
            cap = None
        self.text_ptr = p
        self.events.append(("store", text, cap))
        return int(self.store_ok)

    def fmt(self):
        read = self.opened == 1
        out = self.e.rq(self.arg(1))
        result = super().fmt()
        if read and self.e.rq(out + 16):
            self.text_ptr = self.e.rq(out + 8)
        return result

    def released(self, uc, pc, size, _):
        if self.text_ptr == self.arg(0):
            assert self.arg(2) == 1, "text allocation alignment"
            self.events.append(("drop_text", self.arg(1)))
            self.text_ptr = None

    def close(self):
        assert self.e.rd(self.arg(0), 16) == words(1, 2), ("close handle", hex(self.arg(0)))
        assert self.opened in (1, 2)
        if self.opened == 2:
            assert self.inline_phase is None and not self.live, "incomplete store at close"
        self.events.append(("close", self.opened))
        self.opened = 0

    def ref_check(self):
        assert self.original or self.old_lazy, "unexpected RefCounted check"
        assert self.ref_return is None and self.opened == 0 and self.text_ptr is None
        assert (self.arg(0), self.arg(1)) == (1, 2)
        self.ref_return = self.uc.reg_read(arm.UC_ARM64_REG_LR)
        self.ref_calls[self.ref_return - 4] += 1

    def unref(self):
        if self.original or self.old_lazy:
            # One stack address calculation between check_rtti and unreference.
            assert self.ref_return is not None, "missing RefCounted check"
            assert self.uc.reg_read(arm.UC_ARM64_REG_LR) == self.ref_return + 8
            self.ref_return = None
        assert self.e.rd(self.arg(0), 16) == words(1, 2), ("unref handle", hex(self.arg(0)))
        assert self.opened == 0
        self.events.append(("unref",))
        self.opened = None
        return 0

    def run(self, op, value="", *, file=None, env=None, write_ok=True, store_ok=True):
        self.text_ptr = None
        self.events = []
        self.file, self.env = file, env or {}
        self.write_ok, self.store_ok = write_ok, store_ok
        self.e.wr(self.host, bytes(128))
        # AArch64 returns a new profile indirectly in x8. The image takes an
        # owned String for a cosmetic change. The player takes a slice and host.
        params, output = [self.obj], None
        if op == "new":
            self.e.wr(self.obj, b"\xa5" * 176)
            params = [] if self.original else [self.host, self.env_obj]
            output = self.obj
        elif op in ("skin", "face", "hat"):
            raw = value.encode()
            n = len(raw)
            buf = self.e.alloc(n) if raw else 1
            if n:
                self.e.wr(buf, raw)
            if self.owned_selection:
                string = self.e.alloc(24)
                self.e.wr(string, words(n, buf, n))
                params.append(string)
            else:
                params += [buf, n]
            if not self.original:
                params.append(self.host)
        elif op == "save":
            if not self.original:
                params.append(self.host)
        else:
            assert op in ("lock", "unlock")
        self.e.call(self.entries[op], params, sret=output, max_steps=1_000_000)
        assert self.uc.reg_read(arm.UC_ARM64_REG_PC) == MAGIC
        assert self.text_ptr is None and not self.live and self.opened is None, (
            self.live,
            self.events,
        )
        return state(self.e, self.obj), self.events

    def seed(self, initial):
        for i, text in enumerate([initial["name"], *initial["saved"], *initial["active"]]):
            data = text.encode()
            n = len(data)
            p = self.e.alloc(n) if n else 1
            if n:
                self.e.wr(p, data)
            self.e.wr(self.obj + i * 24, words(n, p, n))
        self.e.wr(
            self.obj + 168,
            struct.pack("<IBB", initial["counter"], initial["unlocked"], initial["muted"]),
        )
        assert state(self.e, self.obj) == initial


def fields(events, name):
    return [e[1] for e in events if e[0] == name]


def fixtures(vm, rows):
    results, seen = {}, set()
    changes = saves = distinct = 0
    for number, row in enumerate(rows, 1):
        initial = row["initial"]
        first = row["steps"][0]["method"]
        if first not in ("new", "skin", "face", "hat", "save", "lock", "unlock"):
            continue
        key = (
            (first, row["file_text"], json.dumps(row["env"], sort_keys=True))
            if first == "new"
            else (
                first,
                row["opened"],
                json.dumps(initial, sort_keys=True),
                row["steps"][0]["value"],
            )
        )
        assert key not in seen, (number, key)
        seen.add(key)
        assert (initial is None) == (first == "new")
        if initial is not None:
            vm.seed(initial)
        history = []
        for index, step in enumerate(row["steps"]):
            op = step["method"]
            if index and (first == "new" or op == "save"):
                break  # Do not interpret a desktop unlock state as an Android one.
            if op not in ("skin", "face", "hat"):
                assert step["value"] == ""
            result, events = vm.run(
                op, step["value"], file=row["file_text"], env=row["env"], write_ok=row["opened"]
            )
            history.extend(events)
            expected = step["state"]
            if op == "new":
                distinct += int(expected["saved"] != DEFAULTS)
                expected = dict(expected, unlocked=False, saved=DEFAULTS)
            elif op != "save":
                changes += 1
                saves += len(fields(events, "save"))
            assert result == expected, (number, index, expected, result)
            assert fields(history, "save") == step["at_save"], (number, index, history, step)
            assert fields(history, "store") == step["writes"], (number, index, history, step)
            assert fields(history, "open") == [1] * step["read_opens"] + [2] * step["write_opens"]
            assert len(fields(history, "close")) == step["closes"]
            assert [list(e) for e in history if e[0] in ("get", "has")] == step["env_calls"]
            results[(op, number, index)] = result, events
    assert sum(k[0] == "new" for k in results) == 28 and distinct == 10
    assert sum(k[0] == "save" for k in results) == 10 and (changes, saves) == (49, 19)
    assert len(results) == 87
    return results


def transitions(vm):
    file = "name: Alice\nskin: red\nface: cat_eyes\nhat: crown\nmuted: true\n"
    sequence = [
        ("new", "", {"file": file}),
        ("skin", "green", {}),
        ("unlock", "", {}),
        ("face", "blue_eyes", {}),
        ("hat", "mohawk", {"write_ok": False}),
        ("skin", "pink", {"store_ok": False}),
        ("lock", "", {}),
        ("hat", "preview", {}),
        ("save", "", {}),
    ]
    results = {}
    for i, (action, key, opts) in enumerate(sequence):
        result, events = vm.run(action, key, **opts)
        assert result["counter"] == min(i, 7)
        assert result["unlocked"] == (2 <= i < 6)
        if i == 1:
            assert result["saved"] == DEFAULTS and result["active"] == [
                "green",
                "cat_eyes",
                "crown",
            ]
        if i == 2:
            assert result["saved"] == result["active"] == ["green", "cat_eyes", "crown"]
        if i == 3:
            [at_save] = fields(events, "save")
            assert at_save["saved"] == ["green", "blue_eyes", "crown"]
            assert at_save["active"] == ["green", "cat_eyes", "crown"] and at_save["counter"] == 2
            assert result["active"] == at_save["saved"]
        if i == 4:
            assert events[1:] == [("open", 2, False)] and events[0][0] == "save"
            assert result["active"] == result["saved"] == ["green", "blue_eyes", "mohawk"]
        if i == 5:
            assert result["saved"] == ["pink", "blue_eyes", "mohawk"]
            assert fields(events, "close") == [2]
        if i == 8:
            assert (
                result["active"] == ["pink", "blue_eyes", "preview"] and result["saved"] == DEFAULTS
            )
            assert fields(events, "store") == [
                "name: Alice\nskin: yellow\nface: regular_eyes\nhat: soldier_helmet\nmuted: true\n"
            ]
        if i in (1, 2, 6, 7):
            assert events == []
        results[("chain", i, action)] = result, events
    return results


def check(vm, rows, trace):
    results = fixtures(vm, rows)
    chain = transitions(vm)
    if trace:
        for key, result in chain.items():
            print(*key, *result)
    results.update(chain)
    reads = stores = 0
    for key, (_, events) in results.items():
        if fields(events, "drop_text"):
            events = [e for e in events if e[0] in ("store", "close", "drop_text", "unref")]
            close, drop = (-3, -1) if vm.old else (-3, -2)
            assert events[close][0] == "close" and events[drop][0] == "drop_text"
            assert events[-2 if vm.old else -1] == ("unref",)
            if fields(events, "store"):
                stores += 1
                if not vm.old:
                    assert events[-4][2] == events[drop][1]
            else:
                reads += 1
        elif fields(events, "store"):
            raise AssertionError(("write not released", key, events))
    assert (reads, stores) == (20, 21)
    events = [e for _, steps in results.values() for e in steps]
    assert Counter(e for e in events if e[0] == "open") == {
        ("open", 1, True): 21,
        ("open", 1, False): 8,
        ("open", 2, True): 21,
        ("open", 2, False): 12,
    }
    assert len(fields(events, "save")) == 33
    assert events.count(("unref",)) == len(fields(events, "close")) == 42
    assert vm.ref_return is None and sum(vm.ref_calls.values()) == (
        42 if vm.original or vm.old_lazy else 0
    )
    if vm.original:
        assert vm.ref_calls == {0x391DC4: 21, 0x39274C: 21}
    print("RefCounted checks before unreference", {hex(pc): n for pc, n in vm.ref_calls.items()})
    assert len(fields(events, "store")) == stores
    assert sum(len(text.encode()) for text in fields(events, "store")) == 2091
    print(
        "33 save entries, 21 store calls with 2091 UTF-8 bytes, 12 failed write opens, 42 closes and unrefs"
    )
    print(
        len(results),
        "samples =",
        "28 new (10 saved triples distinct from Linux), 10 save,",
        "49 mutations (19 saves), 9 transitions. Text drops:",
        reads,
        "reads",
        stores,
        "writes",
    )
    return results


def prior(result):
    state, events = result
    return state, [
        event[:2] if event[0] == "store" else event for event in events if event[0] != "drop_text"
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--player",
        type=Path,
        required=True,
        action="append",
        help="Android player, detect 477501f lazy or 0.5.5 eager from the library",
    )
    parser.add_argument("--previous", type=Path)
    parser.add_argument(
        "--old-lazy",
        type=Path,
        action="append",
        default=[],
        help="compare 477501f lazy with a 0.5.5 eager --player",
    )
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O or -OO to retain assertions")
    rows = [
        json.loads(line)
        for line in (ROOT / "fixtures/player_config_truth.jsonl").read_text().splitlines()
    ]
    reference = check(Session(), rows, args.trace)
    if args.previous:
        vm = Session(args.previous)
        assert vm.old, "expected the pinned earlier Android library"
        old = check(vm, rows, args.trace)
        assert old.keys() == reference.keys()
        changed = 0
        for k, result in reference.items():
            assert prior(old[k]) == prior(result), (k, old[k], result)
            changed += int(old[k] != result)
        assert changed == 41
        print("Previous library state and file calls match,", changed, "traces differ.")
    mode = False if args.old_lazy else None
    jobs = [(path, mode) for path in args.player] + [(path, True) for path in args.old_lazy]
    for path, old_lazy in jobs:
        vm = Session(path.resolve(strict=True), old_lazy=old_lazy)
        got = check(vm, rows, args.trace)
        assert got.keys() == reference.keys()
        for k, result in reference.items():
            assert got[k] == result, (k, result, got[k])
        assert not vm.old, "a previous library cannot be a matching candidate"
        print(
            "Matched Android fields, save entries, text bytes, file and environment calls, and text releases."
        )


if __name__ == "__main__":
    main()
