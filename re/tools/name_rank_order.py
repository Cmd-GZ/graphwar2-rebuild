"""Observe ownership at publication and key reads in name and rank managers.

The frozen manager fixtures are checked separately by name_rank_pair. Here
the queue and table are synthetic, with fixed bucket seeds and no I/O.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import sync_pair, seed_map
from module_container_oracle import AndroidOracle
from macos_symbols import images
from macos_machine import MachMachine, mac_imports
from player_machine import Machine, IP, SP
from v3_gap_b6_backend_drop import EXPECTED_SHA256

TAG = 1 << 63
BUSY = (1 << 64) - 1
KEY = 0x13579BDF
A, B = 0x11223344, 0x99887766
SETTERS = {
    "linux": (0x519350, 0x455090),
    "android": (0x40B190, 0x498EB8),
    "arm64": (0x31DA8, 0x320E8),
    "x86_64": (0x7BEE0, 0x7C220),
}


def words(*xs):
    return pack("<%dQ" % len(xs), *xs)


def word(vm, pc):
    return int.from_bytes(vm.rd(pc, 4), "little")


def check_send(events, n, old):
    reads = ["key", "take"] if old else ["take", "key"]
    check(
        events == ["available", *reads, "publish", "give"] * n, ("send order", events)
    )


def check_remove(access, old):
    ids = [i for i, (name, _) in enumerate(access) if name == "input"]
    check(
        ids == [0] if not old else len(ids) == 2 and ids[0] == 0,
        ("remove reads", access),
    )
    check(
        [s for s, _ in access[:3]] == ["input", "save", "read"]
        and access[1][1] == access[2][1],
        ("stack copy", access),
    )


def reject(fn, marker):
    try:
        fn()
    except AssertionError as exc:
        if marker not in str(exc):
            raise
        return
    raise AssertionError(marker)


class Trial:
    def __init__(self, linux, vm, arch, owner, live, old):
        self.vm, self.arch, self.live, self.old = vm, arch, live, old
        self.pc, self.sp = (
            (UC_ARM64_REG_PC, UC_ARM64_REG_SP)
            if arch in ("android", "arm64")
            else (IP, SP)
        )
        self.names = owner == "Name"
        self.width = 32 if self.names else 8
        self.rc, self.queue, self.buf, self.event, self.env = [
            vm.alloc(n) for n in (96, 88, 72 * 64, 72, 8)
        ]
        self.table = self.rc + 48
        vm.wr(self.rc, words(1, 5, 0, self.rc, self.queue, 0) + bytes(48))
        vm.wr(self.queue, words(2, 1, 0, 64, self.buf, 0, 0, 0, 8, 0, 0))
        vm.wr(self.env, words(self.rc))
        seed_map(linux, vm, self.table, self.width, {})
        self.ctrl = vm.rq(self.table)
        kind = "Graphwar" + owner + "Manager"
        if arch == "player":
            # Start at the subscriber as in the reference. LLVM may fold the
            # manager method into the closure or a shared WeakCaller instance.
            callback = f"::{kind}>::subscribe_to_events_event_handler::"
            self.enter = {
                "send": vm.pick(callback + "{closure#0}"),
                "remove": vm.pick(callback + "{closure#1}"),
                "set": vm.pick(f"::{kind}>::set_{owner.lower()}"),
            }
        else:
            image = vm.image if isinstance(vm, MachMachine) else None
            self.enter = sync_pair(kind, arch, image)
            self.enter["set"] = SETTERS[arch][not self.names]
            if image:
                name = f"<graphwarrust::graphwar_{owner.lower()}_manager::{kind}>::set_{owner.lower()}"
                check(self.enter["set"] == image.one(name))
        self.sites = {}
        self.hook = vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.watch)
        self.rows = []

    def string(self, address):
        cap, p, n = unpack("<3Q", self.vm.rd(address, 24))
        check(p and n <= cap)
        return self.vm.rd(p, n) if n else b"", cap, p

    def stored(self):
        vm = self.vm
        table = {
            word(vm, p): self.string(p + 8) if self.names else word(vm, p + 4)
            for p in LinuxOracle.buckets(vm, self.table, self.width)
        }
        check(len(table) == vm.rq(self.table + 24))
        return table

    def read_event(self, p):
        vm = self.vm
        check(vm.rq(p) == TAG + (60 if self.names else 67))
        if self.names:
            return word(vm, p + 32), self.string(p + 8)
        flag, value, who = unpack("<III", vm.rd(p + 8, 12))
        check(flag in (0, 1))
        return who, value if flag else None

    def watch(self, u, access, address, sz, val, data):
        vm = self.vm
        read = access == UC_MEM_READ
        if self.op == "remove":
            if address == self.event + 8 and read:
                check(sz == 4)
                self.access.append(("input", address))
                self.sites.setdefault("input", []).append(hex(u.reg_read(self.pc)))
            sp = u.reg_read(self.sp)
            if sp <= address < sp + 1024 and sz == 4:
                key = word(vm, address) if read else val & 0xFFFFFFFF
                if key == KEY:
                    if not read:
                        self.sites.setdefault("save", hex(u.reg_read(self.pc)))
                    self.access.append(("read" if read else "save", address))
        if address == self.queue + 16:
            if read:
                if vm.rq(address) == 0:
                    self.calls.append("available")
                    if self.op == "set":
                        self.when_ready = self.stored()
                        self.check_free(self.when_ready)
                else:
                    check(vm.rq(address) == BUSY)
            else:
                if val & BUSY == BUSY:
                    self.sites.setdefault(self.op + " take", hex(u.reg_read(self.pc)))
                    self.calls.append("take")
                else:
                    check(val == 0)
                    self.calls.append("give")
        if (
            self.op == "send"
            and read
            and self.ctrl - 32 * self.width <= address < self.ctrl
            and (self.ctrl - address) % self.width == 0
        ):
            check(sz == (4 if self.names else 8))
            check(vm.rq(self.queue + 16) == (0 if self.old else BUSY), "bucket access")
            self.calls.append("key")
            self.sites.setdefault("key", hex(u.reg_read(self.pc)))
        if address == self.queue + 48 and not read:
            check(vm.rq(self.queue + 16) == BUSY)
            self.calls.append("publish")

    def check_free(self, after):
        if self.names and self.live is not None:
            for k, (_, cap, p) in self.before.items():
                if cap and (k not in after or after[k][2] != p):
                    check(p not in self.live, "old name still live")
            for _, cap, p in after.values():
                if cap:
                    check(p in self.live, "name freed early")

    def step(self, op, k=0, v=None):
        vm = self.vm
        self.calls, self.access, self.when_ready = [], [], None
        self.op = op
        before = self.before = self.stored()
        value = v
        if op == "set":
            if self.names:
                value = v.encode()
                cap = len(value) + 19
                ptr = vm.alloc(cap)
                vm.wr(ptr, value)
                vm.wr(self.event, words(cap, ptr, len(value)))
                args = (self.rc + 24, k, self.event)
            else:
                args = (
                    self.rc + 24,
                    k,
                    int(v is not None),
                    v if v is not None else 0xABCDEF00,
                )
        else:
            vm.wr(
                self.event,
                words(TAG + (14 if op == "remove" else 5)) + pack("<I", k) + bytes(60),
            )
            args = (self.env, self.event)
        vm.invoke(self.enter[op], *args)
        check(vm.rq(self.queue + 16) == 0 and vm.rd(self.rc, 24) == words(1, 5, 0), "borrow or owner leaked")
        after = self.stored()
        self.check_free(after)
        n = vm.rq(self.queue + 48)
        check(vm.rq(self.queue + 40) == 0 and n <= 64)
        out = [self.read_event(self.buf + i * 72) for i in range(n)]
        if op == "set":
            check(self.calls == ["available", "take", "publish", "give"])
            check(self.when_ready == after, "late table write")
            check(
                out == [(k, (value, cap, ptr) if self.names else value)],
                "setter moved wrong buffer",
            )
            if self.names:
                data, size, fresh = after[k]
                check(
                    (data, size) == (value, len(value)) and fresh != ptr, "table clone"
                )
            else:
                check(after.get(k) == v and ((k in after) == (v is not None)))
            check(
                {i: x for i, x in before.items() if i != k}
                == {i: x for i, x in after.items() if i != k}
            )
        elif op == "send":
            check_send(self.calls, len(before), self.old)
            check(before == after and n == len(before))
            for (pid, val), (stored, text) in zip(out, before.items(), strict=True):
                check(pid == stored)
                if self.names:
                    check(
                        val[:2] == text[:2] and (not val[1] or val[2] != text[2]),
                        "rebroadcast must clone",
                    )
                else:
                    check(val == text)
            if n and not hasattr(self, "sent"):
                self.sent = (self.calls, n)
        else:
            check(
                not out
                and not self.calls
                and after == {p: s for p, s in before.items() if p != k}
            )
            check_remove(self.access, self.old)
            self.removed = self.access

        def canon(x):
            return x[:2] if self.names else x

        self.rows.append(
            ([(i, canon(x)) for i, x in after.items()], [(i, canon(x)) for i, x in out])
        )
        vm.wr(self.queue + 48, words(0))

    def run(self):
        self.step("send")
        for k, v, r in [
            (A, "", 0xFFFFFFFF),
            (B, "文字", 0),
            (KEY, "😀\0名", 31),
            (KEY, "中文", 0),
        ]:
            self.step("set", k, v if self.names else r)
        self.step("send")
        self.step("remove", KEY)
        self.step("remove", KEY)
        self.step("send")
        self.step("set", B, "" if self.names else None)
        self.step("set", B, "再来" if self.names else None)
        self.step("send")
        self.vm.uc.hook_del(self.hook)
        print(
            self.arch,
            "Name" if self.names else "Rank",
            "previous" if self.old else "current",
            self.sites,
        )
        return self.rows

    def negative(self):
        log, n = self.sent
        for i in range(5):
            reject(
                lambda i=i: check_send(log[:i] + log[i + 1 :], n, False), "send order"
            )
        reject(lambda: check_send(log, n, True), "send order")
        events = self.removed
        reject(lambda: check_remove(events + events[:1], False), "remove reads")
        reject(lambda: check_remove(events[:1] + events[2:], False), "stack copy")
        reject(
            lambda: check_remove(
                events[:2] + [("read", self.event)] + events[3:], False
            ),
            "stack copy",
        )
        print("9 malformed traces rejected")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", default=[], type=Path)
    p.add_argument("--previous", action="append", default=[], type=Path)
    p.add_argument("--negative", action="store_true")
    a = p.parse_args()
    if set(a.player) & set(a.previous):
        p.error("same player in both groups")
    if not __debug__:
        p.error("upstream machine services need Python assertions")
    ln = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)

    def trial(vm, arch, old=False):
        live = (
            mac_imports(vm)
            if isinstance(vm, MachMachine)
            else getattr(vm, "blocks", None)
        )
        result = []
        for name in ["Name", "Rank"]:
            t = Trial(ln, vm, arch, name, live, old)
            result.append(t.run())
            if arch == "linux" and a.negative:
                t.negative()
        return result

    ref = trial(ln, "linux")
    check(trial(AndroidOracle(), "android") == ref, "Android trace")
    pairs = images()
    check(set(pairs) == {"arm64", "x86_64"})
    for arch, image in pairs.items():
        check(
            sha256(image.data).hexdigest()
            == EXPECTED_SHA256["macos_arm64" if arch == "arm64" else "macos_x64"]
        )
        check(trial(MachMachine(image, lse=True), arch) == ref, arch)
    for paths, old in [(a.previous, True), (a.player, False)]:
        for path in paths:
            check(trial(Machine(path), "player", old) == ref, path)


if __name__ == "__main__":
    main()
