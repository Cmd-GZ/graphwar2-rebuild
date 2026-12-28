#!/usr/bin/env python3
"""Offline: two decoded info events through each real client's module registry."""

from pathlib import Path
from collections import Counter
from struct import pack, unpack
import argparse
import gc
from hashlib import sha256

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from history_recording_pair import arm_targets
from linux_oracle import LinuxOracle
from manager_callbacks import sync_pair
from player_machine import player_elf_machines, rustc_196
from crossarch_emu import SO_ANDROID
from player_owner_ingress import (
    Client,
    Conflict,
    Darwin,
    WindowsTrace,
    Room,
    HIGH,
    MASK,
    slices,
    Mach,
)

LABEL = {15: "S", 23: "T"}
OWNER = {"S": "Soldier", "T": "Target"}
FIELDS = {15: (0, 8, 12), 23: (0, 8), 14: (0, 8)}
FIRST = (15, 210, 20)
CHANGE = (15, 210, 21)
TARGET = (23, 17)

ORIGINAL_STOPS = {
    (15, "S"): (544, 25),
    (15, "Q"): (65, 26),
    (23, "T"): (551, 24),
    (23, "Q"): (65, 26),
}


def check_steps(tag, new, busy, double_load, inline, actual):
    """Count the actual manager pointer-slot reads separately from Rc changes."""
    key = LABEL[tag]
    ops = ["@" + str(v) for v in FIELDS[tag]]
    ops += ["R.take", "R.test", "R.share", key + ".lookup", key + ".take"]
    if double_load:
        ops.append(key + ".lookup")
    ops += ["R.test", "R.give", "R.drop", key + ".test", key + ".lock"]
    if new:
        ops.append(key + ".len")
    ops += [key + ".queue", "Q.test", "Q.lock"]
    if not inline:
        ops.append("push")
    ops += ["Q.len", "Q.test", "Q.give", key + ".test", key + ".give", key + ".drop"]
    if busy:
        ops = ops[: ops.index(busy + ".test") + 1]
    assert actual == ops, ("timing", tag, busy, actual, ops)


def check_list(expected, actual):
    assert expected == actual, (expected, actual)


def reject(fn, *args):
    try:
        fn(*args)
    except AssertionError:
        return 1
    raise AssertionError(("accepted altered observation", args))


def machine(platform, path, images):
    if platform.startswith("mac_"):
        arch = platform[4:]
        image = Mach(arch, images[arch], extra_crates=[b"panic_already"])
        print(platform, sha256(images[arch]).hexdigest(), flush=True)
        return Darwin(image)
    if platform == "windows":
        return WindowsTrace()
    return Room(platform == "android", path, "player" if path else "original")


class Trial(Client):
    def callbacks(self, label):
        name = OWNER[label]
        kind = f"Graphwar{name}Manager"
        if self.platform == "windows":
            pieces = (
                f"graphwar_{name.lower()}_manager",
                kind,
                "subscribe_to_events_event_handler",
            )
            prefix = "_ZN12graphwarrust" + "".join(f"{len(v)}{v}" for v in pieces)
            candidates = {
                pc
                for pc, names in self.m.text.items()
                if any(x.startswith(prefix) for x in names)
            }
            assert len(candidates) == 2
            return {5: candidates, 14: candidates}
        if self.path:
            prefix = f"::{kind}>::subscribe_to_events_event_handler::"
            s = arm_targets(self.m.names, prefix + "{closure#0}")
            return {
                5: s,
                14: s
                if len(s) == 2
                else arm_targets(self.m.names, prefix + "{closure#1}"),
            }
        c = sync_pair(kind, self.platform)
        return {5: {c["send"]}, 14: {c["remove"]}}

    def open(self):
        g = self.m
        for h in self.hooks:
            g.uc.hook_del(h)
        self.hooks.clear()
        self.guest.open()
        self.client = self.guest.client if self.apple else g.client
        self.q = self.guest.rc["Queue"]
        self.registry = g.rq(self.client + 64)
        self.rc = {"Q": self.q, "R": self.registry}

        def hook(kind, fn, p, n, *args):
            self.hooks.append(g.uc.hook_add(kind, fn, args, begin=p, end=p + n - 1))

        hook(UC_HOOK_CODE, self.append, self.guest.add, 1)
        hook(UC_HOOK_MEM_READ, self.read, self.event, 72)
        hook(UC_HOOK_MEM_WRITE, self.change_len, self.q + 48, 8, "Q")
        subs = {}
        for b in LinuxOracle.buckets(g, self.client + 16, 56):
            sub = subs[g.rq(b)] = []
            for v in LinuxOracle.buckets(g, b + 8, 24):
                env = g.rq(v + 8)
                sub.append((g.rq(env), env, g.rq(g.rq(v + 16) + 32)))
        assert sum(map(len, subs.values())) == 69
        self.sites = {}
        self.slots = {
            g.rq(v + 16): v + 16 for v in LinuxOracle.buckets(g, self.registry + 24, 32)
        }
        assert len(self.slots) == 22 and g.rq(self.registry + 48) == 22
        for label in OWNER:
            for t, pcs in self.callbacks(label).items():
                [(rc, env, pc)] = [r for r in subs[t] if r[-1] in pcs]
                assert self.rc.setdefault(label, rc) == rc
                self.sites[label, t] = pc - self.base
                hook(UC_HOOK_CODE, self.on_callback, pc, 1, label, t, env)
            assert {k for k, v in subs.items() if any(r[0] == rc for r in v)} == {5, 14}
            assert unpack("<6Q", g.rd(rc, 48)) == (1, 4, 0, rc, self.q, self.registry)
            hook(UC_HOOK_MEM_READ, self.slot_read, self.slots[rc], 8, label + ".lookup")
            hook(UC_HOOK_MEM_READ, self.slot_read, rc + 32, 8, label + ".queue")
            hook(UC_HOOK_MEM_WRITE, self.change_len, rc + 72, 8, label)
        self.order = {
            t: [k for rc, _, _ in subs[t] for k in OWNER if self.rc[k] == rc]
            for t in (5, 14)
        }
        assert all(sorted(v) == ["S", "T"] for v in self.order.values())
        for label, rc in self.rc.items():
            hook(UC_HOOK_MEM_WRITE, self.change, rc, 24, label)
            hook(UC_HOOK_MEM_READ, self.borrow_read, rc + 16, 8, label)
        g.uc.ctl_flush_tb()
        self.released()
        assert self.rows() == [] and self.queued() == []

    def released(self):
        for k in OWNER:
            assert self.header(k) == (1, 4, 0)
        assert self.header("Q")[0::2] == (24, 0) and self.header("R")[2] == 0

    def rows(self):
        result = []
        for k in self.order[5]:
            t = self.rc[k] + 48
            bs = list(LinuxOracle.buckets(self.m, t, 8 if k == "S" else 4))
            assert len(bs) == self.m.rq(t + 24)
            for b in bs:
                result.append(
                    (15, self.u32(b), self.u32(b + 4))
                    if k == "S"
                    else (23, self.u32(b))
                )
        return result

    def payload(self, p):
        t = self.m.rq(p) - HIGH
        if t == 15:
            return t, self.u32(p + 8), self.u32(p + 12)
        if t in (5, 14, 23):
            return t, self.u32(p + 8)
        return (t,)

    def read(self, u, op, p, n, v, _):
        if self.active and self.inbound:
            for i in FIELDS[self.tag]:
                if p <= self.event + i < p + n:
                    self.record(u, "@" + str(i))

    def slot_read(self, u, op, p, n, v, info):
        if self.active and self.inbound:
            self.record(u, info[0])
            if info[0].endswith(".queue"):
                assert sorted(self.rows()) == self.want
                assert self.header(info[0][0]) == (2, 4, MASK)
                assert self.queued() == self.before

    def change_len(self, u, op, p, n, v, info):
        if self.active and self.inbound:
            key = info[0]
            if key == "Q":
                assert (
                    n == 8 and v == len(self.before) + 1 and self.header("Q")[2] == MASK
                )
            else:
                assert self.header(key) == (2, 4, MASK)
            self.record(u, key + ".len")

    def append(self, u, *_):
        if self.active:
            q, p = (u.reg_read(r) for r in self.args[:2])
            assert q == self.q + 24 and self.m.rq(q - 8) == MASK
            t = self.payload(p)[0]
            if self.inbound:
                self.record(u, "push")
                assert self.payload(p) == self.row
            if t in LABEL:
                self.add_calls[self.tag if self.inbound else self.current[0], t] += 1

    def on_callback(self, u, pc, size, info):
        if not self.active:
            return
        label, t, env = info
        assert not self.inbound and t == self.current[0]
        assert (
            u.reg_read(self.args[0]) == env
            and self.payload(u.reg_read(self.args[1])) == self.current
        )
        assert self.m.rq(self.q + 16) == 0
        self.cb_log.append((self.current, label))

    def change(self, u, op, p, n, v, info):
        if not self.active:
            return
        key = info[0]
        off = p - self.rc[key]
        v &= MASK
        assert n == 8
        if self.inbound:
            action = {
                (0, 1): "drop",
                (0, 2): "take",
                (16, MASK): "lock",
                (16, 1): "share",
                (16, 0): "give",
            }[off, v]
            self.record(u, key + "." + action)
            if self.edit and key == "R" and action == "take":
                assert not self.injected
                self.injected = True
                self.m.wr(
                    self.event + 8,
                    pack("<II", 456, 789) if self.tag == 15 else pack("<I", 456),
                )
            if key == "Q" and self.tag in LABEL:
                if action == "give":
                    assert self.queued() == self.before + [self.row]
                assert self.header(LABEL[self.tag]) == (2, 4, MASK)
                assert sorted(self.rows()) == self.want
        elif key == "Q":
            assert off == 16 and v in (0, MASK)
            if v:
                self.pre = self.queued()
            else:
                self.transition()

    def transition(self):
        pre, post = self.pre, self.queued()
        if len(post) > len(pre):
            assert post[:-1] == pre and self.current
            row = post[-1]
            if row[0] in LABEL:
                assert self.current[0] == 5 and self.header(LABEL[row[0]]) == (
                    2,
                    5,
                    MASK,
                )
                assert row in self.rows()
            self.emitted.append(row)
            return
        assert post == pre[1:]
        self.current = pre[0] if pre else None
        if pre:
            self.popped.append(pre[0])
        else:
            self.finished += 1

    def consume(self, final, resent):
        before = self.queued()
        self.active = True
        self.inbound = False
        self.cb_log = []
        self.current = None
        self.emitted = []
        self.popped = []
        self.finished = 0
        try:
            self.m.invoke(self.pump, self.client + 8)
        finally:
            self.active = False
        assert (
            self.finished == 1
            and self.popped == before + self.emitted
            and not self.queued()
        )
        self.released()
        self.count.update(pump=1, pop=len(self.popped))
        projected = [r for r in self.emitted if r[0] in LABEL or r[0] in (14, 5)]
        expected_cb = [
            (row, k)
            for row in before
            if row[0] in self.order
            for k in self.order[row[0]]
        ]
        check_list(expected_cb, self.cb_log)
        check_list(resent, projected)
        check_list(sorted(final), sorted(self.rows()))
        if self.negative and resent:
            altered = [
                resent[::-1],
                resent + [TARGET],
                resent + [FIRST],
                [],
                [FIRST if r == CHANGE else r for r in resent],
            ]
            for alt in altered:
                self.rejected += reject(check_list, resent, alt)
        print(
            "drain",
            before,
            "reissued",
            projected,
            "callbacks",
            self.cb_log,
            "rows",
            self.rows(),
        )

    def dispatch(self, row, busy=None, edit=False):
        g = self.m
        self.row = row
        self.tag = t = row[0]
        data = pack("<QII56x", HIGH + t, row[1], row[2] if t == 15 else 0)
        g.wr(self.event, data)
        old = self.before = self.queued()
        if t == 5:
            g.invoke(self.guest.add, self.q + 24, self.event)
            assert self.queued() == old + [row]
            return
        before = self.rows()
        want = (
            [r for r in before if r[:2] != row[:2]] + [row]
            if t in LABEL and busy != LABEL[t]
            else before
        )
        self.want = sorted(want)
        self.log, self.pcs = [], []
        self.edit, self.injected = edit, False
        self.active = self.inbound = True
        if busy:
            g.wr(self.rc[busy] + 16, pack("<Q", 1))
        try:
            g.invoke(self.remote, self.event, self.client, self.client + 64)
        except Conflict as exc:
            assert busy and self.header(busy)[2] == 1
            src = (
                "remote_event_handler"
                if busy != "Q"
                else OWNER[LABEL[t]].lower() + "_manager"
            )
            assert exc.args[0] == "src/graphwar_" + src + ".rs" and all(
                v > 0 for v in exc.args[1:]
            ), exc.args
            if not self.path:
                assert exc.args[1:] == ORIGINAL_STOPS[t, busy], exc.args
            assert self.header(LABEL[t]) == (2, 4, 1 if busy != "Q" else MASK)
            assert self.header("Q")[2] == int(busy == "Q")
            self.stops[t, busy] = exc.args
        else:
            assert not busy
            self.released()
        finally:
            self.active = False
        assert edit == self.injected
        assert (
            self.queued() == old + ([] if busy else [row])
            and sorted(self.rows()) == self.want
        )
        if t in LABEL:
            first = not any(r[:2] == row[:2] for r in before)
            shape = t, first, busy, self.double_load, t == 23 and self.inline_target
            check_steps(*shape, self.log)
            if self.negative and shape not in self.seen:
                for i in range(len(self.log)):
                    self.rejected += reject(
                        check_steps, *shape, self.log[:i] + self.log[i + 1 :]
                    )
                if not busy:
                    modified = self.log.copy()
                    i = modified.index(LABEL[t] + ".lock")
                    modified.insert(i, modified.pop(1))
                    self.rejected += reject(check_steps, *shape, modified)
                self.seen.add(shape)
            print(
                row,
                busy,
                "edit" if edit else "ordinary",
                *[f"{op}:{pc}" for op, pc in zip(self.log, self.pcs)],
            )
        self.count.update(["stop" if busy else "dispatch"])

    def configure(self, platform, path, negative):
        self.platform = platform
        self.path = path
        self.double_load = not rustc_196(path) if path else self.apple
        self.inline_target = platform == "android" and path is None
        self.negative = negative
        self.rejected = 0
        self.seen = set()

    def go(self, platform, path, negative):
        self.configure(platform, path, negative)
        self.open()
        print(
            "client",
            platform,
            path and path.parent.name,
            "remote",
            hex(self.remote - self.base),
            "add",
            hex(self.guest.add - self.base),
            "sites",
            {k: hex(v) for k, v in self.sites.items()},
        )
        # Receive each broadcast immediately. The last player ID overwrites 20.
        for row in (FIRST, FIRST, CHANGE, TARGET, TARGET):
            self.dispatch(row)
        check_list(sorted([CHANGE, TARGET]), sorted(self.rows()))
        check_list([FIRST, FIRST, CHANGE, TARGET, TARGET], self.queued())
        self.dispatch((5, 77))  # Local sync notification, not inbound NewConnection.
        replay = [CHANGE if k == "S" else TARGET for k in self.order[5]]
        self.consume([CHANGE, TARGET], replay)
        for row in ((14, 210), (14, 17), (5, 78)):
            self.dispatch(row)
        check_list(sorted([CHANGE, TARGET]), sorted(self.rows()))
        self.consume([], [])
        # Edit only the synthetic input when the registry Rc is first retained.
        for row in (FIRST, TARGET):
            self.dispatch(row, edit=True)
        self.consume([FIRST, TARGET], [])
        # Begin each conflict in a fresh client. Two trials also check overwrite
        # of an existing owner and preservation of an existing target.
        for row in (FIRST, TARGET):
            t = row[0]
            for busy, seed in ((LABEL[t], False), ("Q", False), ("Q", True)):
                if self.apple:
                    c = Trial(Darwin(self.guest.image), self.role)
                    c.configure(platform, path, negative)
                    c.seen = self.seen
                else:
                    c = self
                c.open()
                if seed:
                    c.dispatch(CHANGE if t == 15 else TARGET)
                c.dispatch(row, busy=busy)
                if c is not self:
                    self.stops.update(c.stops)
                    self.count.update(c.count)
                    self.add_calls.update(c.add_calls)
                    self.rejected += c.rejected
        assert self.stops.keys() == ORIGINAL_STOPS.keys()
        assert self.count == Counter(dispatch=11, stop=6, pop=23, pump=3), self.count
        expected_calls = {(15, 15): 5, (5, 15): 1}
        if not self.inline_target:
            expected_calls.update({(23, 23): 4, (5, 23): 1})
        check_list(expected_calls, dict(self.add_calls))
        if self.negative:
            for k in ((15, 15), (23, 23), (5, 15), (5, 23)):
                bad = self.add_calls.copy()
                bad[k] ^= 1
                self.rejected += reject(check_list, expected_calls, dict(bad))
        print("stops", self.stops)
        print(
            "checked",
            dict(self.count),
            "independent calls",
            dict(self.add_calls),
            "rejected",
            self.rejected,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    a = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    machines = player_elf_machines(a.player)
    if not machines:
        print("Reference-only check. Player comparison not run.")
    images = slices()
    assert set(images) == {"arm64", "x86_64"}
    print("Android original", sha256(Path(SO_ANDROID).read_bytes()).hexdigest())
    for platform, path in [
        (s, None) for s in ("linux", "android", "windows", "mac_x86_64", "mac_arm64")
    ] + [("android" if machines[v] == 183 else "linux", v) for v in a.player]:
        Trial(machine(platform, path, images), "player" if path else "original").go(
            platform, path, a.negative
        )
        gc.collect()


if __name__ == "__main__":
    main()
