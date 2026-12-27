#!/usr/bin/env python3
"""Drive batched local PlayerInfo delivery on Linux x86-64.

Run both clients, their real registry, bot table, queue, weak subscriptions,
level reader and string drops. Only engine and host services are synthetic.
No sockets, user data or installed game process. Supply unstripped player ELFs.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from campaign_lifetime import Campaign
from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import handler_inputs
from manager_sync_oracle import words
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom
from player_machine import Machine, DI, SI, DX, SP
from refcounted_checks import RefChecks

HIGH = 1 << 63
MUT = 2 * HIGH - 1
MAX = 0xFFFFFFFF
REQUEST = (59, 50, 52, 54)
PROFILE = ("名\0★🚀", "saved 短", "saved 👀", "saved 帽", "skin", "face", "hat")
ORIGINAL = REF_DIR / "game/libgraphwarrust.so"


class Save(Campaign):
    """Use the existing FileAccess/RefCounted boundary on the client's Machine."""

    def __init__(self, vm, path):
        self.vm, self.orig, self.old = (
            vm,
            False,
            False,
        )  # Machine's dispatcher on both guests
        self.file = None
        self.mode = self.retained = self.tokens = self.text_ptr = 0
        self.last, self.gstrings, self.events = True, {}, []
        self.get = vm.site(0x418170, "::GraphwarCampaignControl>::get_current_level")
        parse = vm.site(0x417EF0, "::GraphwarCampaignControl>::get_level_as_int")
        for linux, name, fn in (
            (0x3EACF0, "::FileAccess>::open::<&str>", self.open),
            (0x8B46B0, "::FileAccess>::get_as_text", self.get_text),
            (0x8B4F10, "::FileAccess>::close", self.close),
            (0x89D700, "::GString as core::fmt::Display>::fmt", self.display),
            (0x88D750, "::RefCounted>::unreference", self.unref),
            (0x8CF3E0, "::BindingStorage>::ensure_main_thread", self.noop),
        ):
            hits = (
                {linux}
                if vm.original
                else {pc for pc, symbol in vm.symbols if symbol.endswith(name)}
            )
            check(hits, name)
            for pc in hits:
                self.hook(pc, fn)
        if vm.original:
            self.binding, live = vm.rq(0x9BA6B0), 0x14F0
            self.hook(0x4076E0, self.noop)
            self.hook(0x407630, self.noop)
            self.hook(0x4068F0, self.noop)
        else:
            layout = linux_player_layout(vm, path)
            self.binding, live = layout.binding, layout.live
            for pc, name in vm.symbols:
                if name.endswith("::FileAccess>>::check_rtti"):
                    self.hook(pc, self.noop)
        vm.wr(self.binding + live, b"\1")
        self.engine_stub(0x11E0, self.drop_string)
        self.engine_stub(0x418, self.destroy)
        self.refs = RefChecks(vm, self.hook, path)
        self.observe(parse, self.trace_parse)

    def make(self, n, align):
        return self.vm.new(n, align)

    def finish(self):
        self.refs.finish()
        check(
            not self.mode and not self.retained and not self.gstrings,
            "unfinished FileAccess",
        )
        check(self.text_ptr not in self.vm.blocks, "save text not dropped")


class Probe(PlayerRoom):
    def site(self, linux, player):
        return linux if self.original else self.pick(player)

    def watch(self, pc, f):
        self.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc)

    def __init__(self, path, seed=77, with_profile=True):
        self.original, self.seed = path is None, seed
        Machine.__init__(self, path or ORIGINAL, reference=self.original)
        self.qadd = self.site(0x3D3530, "::GraphwarEventQueue>::add_event")
        self.pump = self.site(0x3D3630, "::GraphwarEventHandler>::process_events")
        self.remote = self.site(
            0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event"
        )
        self.getbot = self.site(
            0x46C5A0,
            "::get_module_wk::<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>",
        )
        self.info = self.site(
            0x519F40, "::GraphwarLocalPlayerManager>::handle_player_info"
        )
        if self.original:
            check(
                self.rq(0x9BAC98) == 0x3C2530 and self.rq(0x9BAC80) == self.qadd,
                "relocations",
            )
        self.save = Save(self, path)
        self.cfg = self.new(200, 8) if with_profile else 0
        self.strings = {}
        if with_profile:
            self.wr(self.cfg, pack("<3Q", 2, 1, 0))
            self.profile(PROFILE)
        self.client = self.alloc(72)
        self.handler, self.modules = self.client + 8, self.client + 64
        addr = self.alloc(64)
        if not self.original:
            self.wr(addr, words(2))
        self.invoke(
            self.site(0x517690, PLAYER_CLIENT_CTOR), self.client, addr, self.cfg, 0, 0
        )
        self.queue = self.rq(self.client)
        self.invoke(self.pump, self.handler)
        check(
            self.rq(self.queue) == 24 and self.rq(self.rq(self.modules) + 48) == 22,
            "registry",
        )
        subs = {}
        for e in LinuxOracle.buckets(self, self.handler + 8, 56):
            for s in LinuxOracle.buckets(self, e + 8, 24):
                rc = self.rq(self.rq(s + 8))
                table = self.rq(s + 16)
                subs.setdefault(rc, {})[self.rq(e)] = (
                    self.rq(table + 32),
                    self.rq(table + 8),
                )
        [self.local] = [rc for rc, slots in subs.items() if slots.keys() == {7, 13, 14}]
        check(
            self.rd(self.local + 56, 32)
            == pack("<4Q", self.local, self.queue, self.rq(self.modules), self.cfg),
            "local layout",
        )
        self.callback, size = subs[self.local][13]
        check(
            size == 8 and (not self.original or self.callback == 0x51A710),
            "weak-only callback",
        )
        self.bot = self.invoke(self.getbot, self.modules)
        check(self.rq(self.bot) == 2, "bot manager")
        self.wr(self.bot, pack("<Q", 1))
        self.calls = {}
        self.bad = None
        self.trace = []
        self.delivered = []
        self.watch(self.callback, self.enter)
        self.watch(self.info, self.handle)
        self.watch(self.getbot, self.lookup)
        self.watch(self.save.get, self.level)
        self.watch(self.qadd, self.publish)
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.dequeue, begin=self.queue + 48, end=self.queue + 48
        )
        if self.cfg:
            self.uc.hook_add(
                UC_HOOK_MEM_READ,
                self.read_field,
                begin=self.cfg + 24,
                end=self.cfg + 199,
            )
        self.uc.ctl_flush_tb()
        print(
            "sites",
            *(
                hex(p)
                for p in (
                    self.callback,
                    self.info,
                    self.getbot,
                    self.save.get,
                    self.qadd,
                )
            ),
        )

    def override(self, previous):
        if self.original:
            return
        owner = "::GraphwarLocalPlayerManager>::"
        readers = [
            pc
            for pc, name in self.symbols
            if name.endswith(owner + "with_level_override")
        ]
        captures = {
            pc
            for pc, name in self.symbols
            if owner + "subscribe_to_events_event_handler::{closure#" in name
            and name.endswith("}")
            and " as " not in name
        }
        check(
            len(captures) == (4 if previous else 3) and self.callback in captures,
            ("callback bodies", captures),
        )
        if not previous:
            check(not readers, "unexpected level override constructor")
            return
        # Isolate the old fourth closure in a second registry. The nonnull
        # reader is a capture marker. It is never invoked or dropped.
        [ctor] = readers
        h, q, c = handler_inputs(self)
        obj, table = self.alloc(8), self.alloc(48)
        rc = self.invoke(ctor, h, q, c, 0, obj, table)
        [slot] = [
            slot
            for e in LinuxOracle.buckets(self, h + 8, 56)
            if self.rq(e) == 13
            for slot in LinuxOracle.buckets(self, e + 8, 24)
        ]
        env, vt = unpack("<2Q", self.rd(slot + 8, 16))
        target = self.rq(vt + 32)
        check(
            target in captures and target != self.callback and self.rq(vt + 8) == 24,
            "alternate vtable",
        )
        check(
            self.rd(env, 24) == pack("<3Q", rc, obj, table), "alternate reader capture"
        )
        print(
            "previous override",
            hex(ctor),
            "alternate callback",
            hex(target),
            "bytes",
            self.rq(vt + 8),
        )

    def profile(self, fields):
        for p in self.strings:
            self.discard(p, *self.blocks[p])
        self.strings = {}
        for i, text in enumerate(fields):
            b = text.encode()
            cap = len(b) + 19
            p = self.new(cap, 1)
            self.strings[p] = i
            self.wr(p, b)
            self.wr(self.cfg + 24 + i * 24, pack("<3Q", cap, p, len(b)))
        self.wr(self.cfg + 192, words(3, 0))
        self.fields = fields

    def ids(self):
        cap, p, n = unpack("<3Q", self.rd(self.local + 24, 24))
        check(n <= cap and n < 64, "local IDs")
        return list(unpack(f"<{n}I", self.rd(p, n * 4))) if n else []

    def active(self):
        return self.rq(self.local + 16) == MUT

    def enter(self, u, *_):
        check(self.rq(u.reg_read(DI)) == self.local and not self.active(), "callback")
        self.trace.append(("enter", self.ids()))

    def handle(self, u, *_):
        check(u.reg_read(DI) == self.local + 24 and self.active(), "local borrow")
        if self.bad == "duplicate" and self.ids():
            # Deliberately erase the existing id. The true handler must now
            # visit the extra profile branch and fail our original comparison.
            self.wr(self.local + 40, pack("<Q", 0))
        self.trace.append(("info", *unpack("<II", self.rd(u.reg_read(SI) + 8, 8))))

    def lookup(self, u, *_):
        if self.active():
            check(
                u.reg_read(DI) == self.local + 72 and self.rq(self.bot) == 1,
                "get_module_wk",
            )
            self.trace.append(("lookup", self.ids()))

    def level(self, u, *_):
        check(
            self.active() and self.rq(self.bot) == 2 and not self.rq(self.bot + 16),
            "bot scope",
        )
        check(
            not self.rq(self.queue + 16) and not self.rq(self.cfg + 16), "level scope"
        )
        self.trace.append(("level",))

    def read_field(self, u, access, p, n, value, *_):
        if self.active():
            i = (p - self.cfg - 24) // 24
            check(
                self.rq(self.cfg + 16) == 1 and self.rq(self.queue + 16) == MUT,
                "field scope",
            )
            check(i < 4 and (p + n - 1 - self.cfg - 24) // 24 == i, "preview read")
            if self.trace[-1] != ("read", i):
                self.trace.append(("read", i))

    def host(self, u, name):
        if name in ("memcpy", "memmove") and u.reg_read(SI) in self.strings:
            dst, p, n = (u.reg_read(r) for r in (DI, SI, DX))
            check(
                self.active()
                and self.blocks[dst] == (n, 1)
                and dst not in self.strings,
                "clone allocation",
            )
            self.trace.append(("copy", self.strings[p], n))
            self.copies.append(dst)
        return super().host(u, name)

    def publish(self, u, *_):
        event = u.reg_read(SI)
        tag = self.rq(event) - HIGH
        if tag not in (*REQUEST, 66):
            return
        if not self.active():
            check(self.rq(self.bot + 16) == MUT, "unattributed profile")
            self.nonlocal_tags.append(tag)
            return
        check(
            u.reg_read(DI) == self.queue + 24 and self.rq(self.queue + 16) == MUT,
            "queue borrow",
        )
        check(self.cfg and self.rq(self.cfg + 16) == (tag != 66), "config borrow")
        check(self.rq(self.bot) == 2 and not self.rq(self.bot + 16), "bot reference")
        ret = self.rq(u.reg_read(SP))
        if self.original:
            check(
                ret
                == {
                    59: 0x51A176,
                    50: 0x51A24D,
                    52: 0x51A324,
                    54: 0x51A3FB,
                    66: 0x51A457,
                }[tag],
                "publish site",
            )
        check(self.calls.setdefault(tag, ret) == ret, "inconsistent publish site")
        if tag == 66:
            self.save.finish()
            self.trace.extend(self.save.events)
            self.save.events.clear()
            self.trace.append(("rank", *unpack("<III", self.rd(event + 8, 12))))
        else:
            cap, p, n, pid = unpack("<3QI", self.rd(event + 8, 28))
            check(
                cap == n and p and (p == self.copies[-1] if n else p == 1),
                "clone handoff",
            )
            self.trace.append(("request", tag, pid, self.rd(p, n).decode()))
        self.submitted.append(self.rd(event, 20 if tag == 66 else 36))

    def batch(self, events, save=None):
        self.save.file = save
        self.nonlocal_tags = []
        if self.bad == "preview":
            self.wr(self.cfg + 48, self.rd(self.cfg + 120, 24))
        if self.bad == "rank":
            self.save.file = "level_13"
        self.save.events.clear()
        self.trace.clear()
        self.delivered.clear()
        self.copies, self.submitted = [], []
        for tag, *args in events:
            self.invoke(
                self.remote, self.event(tag, words(*args)), self.client, self.modules
            )
        self.invoke(self.pump, self.handler)
        tags = [unpack("<Q", row[:8])[0] - HIGH for row in self.delivered]
        check(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0, "undrained")
        check(
            not self.active() and self.rq(self.local) == self.rq(self.bot) == 1,
            "strong references",
        )
        check(
            all(
                not self.rq(rc + 16)
                for rc in (self.local, self.queue, self.bot, self.cfg)
                if rc
            ),
            "leaked borrow",
        )
        check(not self.save.events, "unpaired save operations")
        check(len(set(self.copies)) == len(self.copies), "reused clone")
        freed = [p for p in self.frees if p in self.copies]
        check(
            freed == self.copies and all(p not in self.blocks for p in freed),
            "copy drops",
        )
        check(all(p in self.blocks for p in self.strings), "source dropped")
        # Compare where each owned String reached dispatch. Trace only active
        # bytes: inactive payloads and padding depend on the compiler.
        sent = [
            row[: len(item)]
            for row in self.delivered
            for item in set(self.submitted)
            if row.startswith(item)
        ]
        check(sent == self.submitted, "ownership or order changed at dequeue")
        return dict(
            inputs=events,
            ids=self.ids(),
            trace=self.trace.copy(),
            tags=tags,
            bots=self.nonlocal_tags,
            drops=len(freed),
        )


def confirm(row, ids, lookups, requests, bots=0):
    trace = row["trace"]
    check(row["ids"] == ids, ("ids", row))
    check(
        [event[1] for event in trace if event[0] == "lookup"] == [[i] for i in lookups],
        ("lookup", row),
    )
    check(
        [event for event in trace if event[0] == "rank"]
        == [("rank", 1, level, pid) for pid, level in requests],
        ("rank", row),
    )
    count = Counter(e[0] for e in trace)
    check(
        count["enter"] == count["info"] == sum(e[0] == 13 for e in row["inputs"]),
        "routing",
    )
    check(count["level"] == count["open"] == len(requests), "save calls")
    check(count["read"] == count["request"] == 4 * len(requests), "profile reads")
    check(count["copy"] == row["drops"], "clone lifetime")
    check(row["bots"] == list((*REQUEST, 66)) * bots, ("bot request origin", row))
    check(
        [tag for tag in row["tags"] if tag in (*REQUEST, 66)]
        == list((*REQUEST, 66)) * (bots + len(requests)),
        "profile tags",
    )


def series(m):
    rows = {}

    def batch(name, events, ids, lookups=(), requests=(), save=None, bots=0):
        row = rows[name] = m.batch(events, save)
        confirm(row, ids, lookups, requests, bots)
        expected = []
        for pid, _ in requests:
            for i, tag in enumerate(REQUEST):
                text = m.fields[i]
                expected.append(("read", i))
                if text:
                    expected.append(("copy", i, len(text.encode())))
                expected.append(("request", tag, pid, text))
            expected.append(("level",))
        check(
            [e for e in row["trace"] if e[0] in ("read", "copy", "request", "level")]
            == expected,
            ("saved fields", row),
        )

    batch("unconnected", [(13, 77, 51)], [])
    batch("connect", [(5, 51)], [])
    batch("foreign", [(13, 77, 52)], [])
    batch(
        "same",
        [(13, 11, 51), (13, 11, 51), (13, 12, 51)],
        [11, 11, 12],
        [11],
        [(11, 12)],
        "level_12",
    )
    check(
        rows["same"]["tags"] == [13, 13, 13, 59, 50, 52, 54, 66],
        "FIFO of duplicate inputs",
    )
    batch("again", [(13, 11, 51), (14, 11), (13, 12, 51)], [12, 12])
    batch("missing", [(14, 12), (13, 1, 51)], [1], [1], [(1, 0)])
    m.profile(("next", "", "other", "", *PROFILE[4:]))
    batch(
        "updated",
        [(14, 1), (13, 0, 51), (13, 0, 51), (14, 0), (13, MAX, 51)],
        [MAX],
        [0, MAX],
        [(0, MAX), (MAX, MAX)],
        "prefix_4294967295",
    )
    m.profile(("",) * 4 + PROFILE[4:])
    batch("empty", [(14, MAX), (13, 2, 51)], [2], [2], [(2, 0)], "level_4294967296")
    m.profile(PROFILE)
    # BotAdded changes the bot table immediately. PlayerInfo takes effect for
    # the local manager only when the pending event reaches process_events.
    batch("same-pump", [(5, 51), (13, 18, 51), (10, 51, 18, 3)], [18], [18], bots=1)
    batch("bot-duplicate", [(13, 18, 51), (13, 19, 51)], [18, 18, 19])
    batch("clear", [(14, 18), (14, 19)], [])
    batch("separate-a", [(5, 51), (13, 18, 51)], [18], [18], [(18, 7)], "level_7")
    batch("separate-b", [(10, 51, 18, 3)], [18], bots=1)
    batch("separate-c", [(13, 18, 51)], [18, 18])
    batch(
        "reconnect",
        [(5, MAX), (13, 11, 51), (13, 11, MAX)],
        [11],
        [11],
        [(11, 3)],
        "level_3",
    )
    return rows


def negative(m, baseline):
    for name in ("duplicate", "preview", "rank"):
        m.batch([(5, 51)])
        m.bad = name
        changed = m.batch(baseline["inputs"], "level_12")
        m.bad = None
        diff = {key for key in baseline if changed[key] != baseline[key]}
        expected = (
            {"ids", "tags", "trace", "drops"} if name == "duplicate" else {"trace"}
        )
        check(diff == expected, ("fault not distinguished", name, diff))
        if name == "preview":
            check(("request", 50, 11, "skin") in changed["trace"], "preview fault")
            m.profile(PROFILE)
        if name == "rank":
            check(("rank", 1, 13, 11) in changed["trace"], "rank fault")


def run(path, faults, previous=False):
    m = Probe(path)
    m.override(previous)
    rows = series(m)
    check(len(m.calls) == 5, "publish sites")
    if faults:
        negative(m, rows["same"])
    n = Probe(path, with_profile=False)
    row = rows["absent"] = n.batch(
        [(5, 51), (13, 11, 51), (13, 11, 51), (14, 11), (13, 12, 51)]
    )
    confirm(row, [12], [11, 12], [])
    counts = Counter(e[0] for r in rows.values() for e in r["trace"])
    print(
        len(rows),
        "batches",
        dict(counts),
        "bot publications",
        sum(len(r["bots"]) for r in rows.values()),
    )
    print(
        "result",
        sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
        "negative",
        3 if faults else 0,
    )
    return rows


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--check", action="store_true", required=True)
    a.add_argument("--player", action="append", type=Path, default=[])
    a.add_argument("--previous", action="append", type=Path, default=[])
    a.add_argument("--negative", action="store_true")
    args = a.parse_args()
    check(not set(args.player).intersection(args.previous), "same path in both groups")
    ref = run(None, args.negative)
    for path in args.player + args.previous:
        rows = run(path, args.negative, path in args.previous)
        for key, expected in ref.items():
            check(rows[key] == expected, (path, key, rows[key], expected))
    print("PASS", len(args.player), "players,", len(args.previous), "previous")
