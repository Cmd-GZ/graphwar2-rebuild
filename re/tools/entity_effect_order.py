"""Observe Linux EntityEffectInfo publication, removal keys and table edits.

Use the real tag 56 remote dispatch, replacing only the module lookup. Execute
the two manager methods directly. Both the map and the queue have spare space.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_OP_IMM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import seed_map
from player_machine import DI, SI, DX, IP, SP, Machine, rustc_196

TAG, BUSY = 1 << 63, (1 << 64) - 1
A, B = 0x7312ACBA, 0x7312ACFF  # Same H2 and start index 31 with seeds 11, 22.
DENSE = [
    0x7312AB00 + i
    for i in (
        0xDE,
        0xE7,
        0xD7,
        0xD4,
        0xDA,
        0xDF,
        0xD2,
        0x133,
        0xCE,
        0xD3,
        0xF8,
        0xD1,
        0xCF,
        0xD6,
        0xFC,
        0x122,
        0xE8,
    )
]  # Occupy slots 0..16 for the DELETED rather than EMPTY branch.
OWNER = "::GraphwarEntityEffectManager>::"
TYPE = "gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager"


def words(*values):
    return pack(f"<{len(values)}Q", *values)


def publication(log, n, old):
    expected = ["ready", "key", "value", "take", "add", "publish", "give"]
    if not old:
        expected[1:4] = ["take", "key", "value"]
    # LLVM versions differ on which of the two bucket fields is loaded first.
    data = list(log)
    for i in range(1, len(data)):
        if data[i - 1 : i + 1] == ["value", "key"]:
            data[i - 1 : i + 1] = ["key", "value"]
    check(data == expected * n, ("broadcast", log, n, old))


def removal(log, ptr, event, stack, helper, old):
    if old:
        check(ptr == event and log == ["hash", "input", "input"], ("event alias", log))
    else:
        check(ptr != event and log == ["input", "hash"], ("input reads", log))
        check(stack[:2] == [("store", ptr), ("load", ptr)], ("key copy", stack, ptr))
    if helper is not None:
        check(helper == ptr, "remove_entry pointer")


def setter(log):
    check(
        log == ["lookup", "ready", "take", "add", "publish", "give", "hash", "edit"],
        ("setter", log),
    )


def setter_sites(vm):
    """Follow six known Linux straight-line queue-borrow-to-insert blocks."""
    blocks = (
        (0x3E2E07, 0x3E2E2C, 0x3E2E44),
        (0x46F4B8, 0x46F4DD, 0x46F4F3),
        (0x4742F3, 0x474312, 0x474328),
        (0x475051, 0x475074, 0x475089),
        (0x4750FE, 0x47512B, 0x475143),
        (0x4751EA, 0x475217, 0x47522F),
    )
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    for start, add, insert in blocks:
        ins = list(cs.disasm(vm.rd(start, insert + 5 - start), start))
        check(ins[0].mnemonic == "mov" and ins[0].operands[1].imm == -1, "take queue")
        calls = [i for i, x in enumerate(ins) if x.mnemonic == "call"]
        check(
            len(calls) == 2
            and all(not x.mnemonic.startswith(("j", "ret")) for x in ins),
            "setter edge",
        )
        pub, release, put = ins[calls[0]], ins[calls[0] + 1], ins[calls[1]]
        check(
            pub.address == add
            and add + pub.size + pub.operands[0].mem.disp == 0x9BAC80,
            "add target",
        )
        check(
            release.mnemonic == "inc" and release.op_str == ins[0].op_str.split(",")[0],
            "release queue",
        )
        check(
            put.address == insert and put.operands[0].imm == 0x441E30, "insert target"
        )
    print(len(blocks), "Linux setter call sites")


def legacy_calls(vm, remove):
    # Rust 1.96 omits the type parameters from legacy symbol names. Resolve
    # the actual hash and remove_entry targets from the named method.
    end = min(pc for pc, n in vm.symbols if pc > remove)
    check(end - remove < 1024, "unexpected method span")
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    direct = {
        i.operands[0].imm
        for i in md.disasm(vm.rd(remove, end - remove), remove)
        if i.mnemonic in ("call", "jmp") and i.operands[0].type == CS_OP_IMM
    }
    [key] = {
        pc
        for pc, n in vm.symbols
        if pc in direct and n == "core::hash::BuildHasher::hash_one"
    }
    [helper] = {
        pc
        for pc, n in vm.symbols
        if pc in direct and n == "hashbrown::raw::RawTable<T,A>::remove_entry"
    }
    return key, helper


class Probe:
    def __init__(self, linux, vm, old, hashes):
        self.vm, self.old, self.ref = vm, old, vm is linux
        self.hashes = hashes

        def site(pc, suffix):
            return pc if self.ref else vm.pick(suffix)

        # The optimized player can inline both methods. Enter its two
        # subscribers with a real Weak and verify the owner counts on return.
        callback = OWNER + "subscribe_to_events_event_handler::"
        legacy = not self.ref and rustc_196(vm.binary_file)
        self.methods = legacy or self.ref
        if legacy:
            self.send = vm.pick(TYPE + "::send_all_info_events")
            self.remove = vm.pick(TYPE + "::handle_entity_removed_event")
        else:
            self.send = site(0x4782F0, callback + "{closure#0}")
            self.remove = site(0x4783F0, callback + "{closure#1}")
        # In the 1.99 inline subscriber the payload load can precede both
        # the RefCell borrow and the tag check. Pin the two consecutive loads.
        self.prefetch = None
        if not self.methods:
            entry = vm.rd(self.remove, 112)
            loads = bytes.fromhex("48 8b 0e 8b 46 08")
            if loads in entry:
                check(entry.count(loads) == 1 and not old, "ambiguous removal prefetch")
                self.prefetch = self.remove + entry.index(loads) + 3
        if legacy:
            self.remote = vm.pick(
                "::GraphwarRemoteEventHandler::handle_server_remote_event"
            )
            self.add = vm.pick("::GraphwarEventQueue::add_event")
            self.hash, remove_entry = legacy_calls(vm, self.remove)
            self.helpers = {remove_entry}
            self.lookups = {
                pc
                for pc, n in vm.symbols
                if n.endswith("::GraphwarModuleContainer::get_module_wk")
            }
            check(self.lookups, "missing registry lookups")
        else:
            self.remote = site(
                0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event"
            )
            self.lookups = {site(0x46DAE0, "::get_module_wk::<" + TYPE + ">")}
            self.hash = site(0x47DEC0, "BuildHasher>::hash_one::<&u32>")
            self.add = site(0x3D3530, "::GraphwarEventQueue>::add_event")
            self.helpers = (
                {0x486AC0}
                if self.ref
                else {
                    p
                    for p, n in vm.symbols
                    if "RawTable<(u32, gw2_rebuild::graphwar_effect_manager::EffectType)>>::remove_entry"
                    in n
                }
            )
        self.busy = site(0x9252F0, "core::cell::panic_already_borrowed")
        self.panic = site(0x925660, "core::panicking::panic")
        self.visited = set()
        self.rc, self.q, self.e, self.mod, self.qp, self.buf, self.tmp = [
            vm.alloc(sz) for sz in (96, 88, 72, 8, 8, 64 * 72, 64 * 72)
        ]
        self.env = vm.alloc(8)
        vm.wr(self.env, words(self.rc))
        self.table = self.rc + 48
        vm.wr(self.rc, words(1, 5, 0, self.rc, self.q, 0))
        vm.wr(self.qp, words(self.q))
        vm.wr(self.q, words(2, 1, 0, 64, self.buf, 63, 0, 64, self.tmp, 0, 0))
        seed_map(linux, vm, self.table, 8, {})
        self.ctrl = vm.rq(self.table)
        self.rows, self.sites, self.samples = [], {}, {}
        self.hooks = []
        for pc in {self.hash, self.add, self.busy, self.panic, *self.helpers}:
            self.hooks.append(vm.uc.hook_add(UC_HOOK_CODE, self.code, begin=pc, end=pc))
        for lookup in self.lookups:
            check(lookup not in vm.hooks, "lookup already intercepted")
            vm.hooks[lookup] = self.get_module
            self.hooks.append(
                vm.uc.hook_add(UC_HOOK_CODE, vm._dispatch, begin=lookup, end=lookup)
            )
        self.hooks.append(
            vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        )

    def note(self, name, pc):
        self.sites.setdefault(self.op + "." + name, []).append(hex(pc))

    def get_module(self, u):
        check(self.op == "set" and u.reg_read(DI) == self.mod, "module lookup")
        self.visited.add(u.reg_read(IP))
        self.log.append("lookup")
        self.vm.wr(self.rc, words(2))
        return self.rc

    def code(self, u, pc, size, _):
        vm = self.vm
        a, b, c = (u.reg_read(r) for r in (DI, SI, DX))
        if pc in (self.panic, self.busy):
            if pc == self.panic:
                check(b == 14 and vm.rd(a, b) == b"explicit panic", "wrong tag panic")
            self.log.append("panic" if pc == self.panic else "busy")
            u.reg_write(IP, vm.RET_SENTINEL)  # Stop before unwinding.
        elif pc == self.hash:
            check(a == self.table + 32 and vm.u32(b) == self.k, "hash arguments")
            self.ptr = b
            self.log.append("hash")
            self.note("hash-return", vm.rq(u.reg_read(SP)))
        elif pc == self.add:
            check(a == self.q + 24 and vm.rq(self.q + 16) == BUSY, "queue not held")
            check(vm.rq(b) == TAG + 56, "wrong event")
            self.log.append("add")
            self.note("add-return", vm.rq(u.reg_read(SP)))
        else:
            check(
                self.op == "remove" and a == self.table and self.helper is None,
                "remove_entry",
            )
            check(b == self.hashes[self.k], "remove_entry hash")
            self.helper = c
            self.note("remove_entry", pc)

    def memory(self, u, access, addr, size, val, _):
        vm, pc = self.vm, u.reg_read(IP)
        read = access == UC_MEM_READ
        if self.op == "remove":
            if read and addr <= self.e + 11 and addr + size > self.e + 8:
                check((addr, size) == (self.e + 8, 4), "input width")
                self.log.append("input")
                self.note("input", pc)
            if read and self.ctrl <= addr < self.ctrl + 48 and self.first_probe is None:
                self.first_probe = addr - self.ctrl
            if vm.STACK_BASE <= addr < vm.STACK_BASE + vm.STACK_SIZE and size == 4:
                self.stack.append(("load" if read else "store", addr, pc))
        if addr == self.q + 16:
            if read:
                if vm.rq(addr) != BUSY:
                    self.log.append("ready" if vm.rq(addr) == 0 else "blocked")
            else:
                check(val & BUSY in (0, BUSY), "queue borrow")
                self.log.append("take" if val & BUSY else "give")
                self.note(self.log[-1], pc)
        if addr in (self.q + 48, self.q + 72) and not read:
            check(vm.rq(self.q + 16) == BUSY, "publish outside borrow")
            self.log.append("publish")
        if self.ctrl - 256 <= addr < self.ctrl and self.op == "send" and read:
            fields = {(0, 4): ["key"], (4, 1): ["value"], (0, 8): ["key", "value"]}
            for name in fields[((addr - self.ctrl) % 8, size)]:
                self.note(name, pc)
                self.log.append(name)
        if (
            self.op == "set"
            and not read
            and (
                self.ctrl - 256 <= addr < self.ctrl + 48
                or self.table <= addr < self.table + 48
            )
        ):
            if "edit" not in self.log:
                self.log.append("edit")
                self.note("edit", pc)

    def state(self):
        vm = self.vm
        check(
            vm.rq(self.table) == self.ctrl and vm.rq(self.table + 8) == 31,
            "unexpected resize",
        )
        ctrl = vm.rd(self.ctrl, 48)
        check(ctrl[32:] == ctrl[:16], "control mirror")
        slots = [
            unpack("<IB", vm.rd(p, 5)) for p in LinuxOracle.buckets(vm, self.table, 8)
        ]
        check(len(dict(slots)) == len(slots) == vm.rq(self.table + 24), "map count")
        return slots, ctrl, vm.rq(self.table + 16)

    def step(self, op, k=0, value=0, *, staged=False, failure=None):
        vm = self.vm
        self.op, self.k, self.log, self.stack, self.ptr, self.helper = (
            op,
            k,
            [],
            [],
            None,
            None,
        )
        self.first_probe = None
        before = self.state()
        entries = dict(before[0])
        vm.wr(self.q + 80, bytes([int(staged)]))
        vm.wr(self.q + 16, words(int(failure == "busy")))
        tag = 5 if failure == "panic" or op == "send" else 56 if op == "set" else 14
        vm.wr(self.e, (words(TAG + tag) + pack("<IB", k, value)).ljust(72, b"\0"))
        if op == "set":
            vm.invoke(self.remote, self.e, self.qp, self.mod)
        elif not self.methods:
            vm.invoke(self.send if op == "send" else self.remove, self.env, self.e)
        elif op == "send":
            vm.invoke(self.send, self.rc + 24)
        else:
            vm.invoke(self.remove, self.rc + 24, self.e)
        after = self.state()
        n, m = vm.rq(self.q + 48), vm.rq(self.q + 72)
        check(
            vm.rq(self.q + 40) == 63 and n + m <= 64 and (n if staged else m) == 0,
            "queue",
        )
        out = [
            vm.rd(self.tmp + i * 72 if staged else self.buf + ((63 + i) % 64) * 72, 13)
            for i in range(n + m)
        ]
        check(vm.rq(self.q + 16) == int(failure == "busy"), "queue borrow leak")
        if failure:
            prefix = ["lookup"] if op == "set" else []
            if failure == "panic" and self.prefetch is not None:
                check(
                    self.sites["remove.input"][-1] == hex(self.prefetch),
                    "payload prefetch",
                )
                print("wrong-tag input read before panic", hex(self.prefetch))
                prefix.append("input")
            expected = ["panic"] if failure == "panic" else ["blocked", "busy"]
            check(
                self.log == prefix + expected and not out and after == before,
                ("failure", self.log),
            )
            # The active call's owning frame is still live at the artificial stop.
            vm.wr(self.rc, words(1, 5, 0))
            vm.wr(self.q + 16, words(0))
            return
        check(vm.rd(self.rc, 24) == words(1, 5, 0), "manager borrow or Rc leak")
        if op == "set":
            setter(self.log)
            entries[k] = value
            expected = [(k, value)]
            self.samples[op] = (self.log,)
        elif op == "send":
            publication(self.log, len(entries), self.old)
            check(before == after, "broadcast edited table")
            expected = before[0]
            if expected:
                self.samples[op] = (self.log, len(entries), self.old)
        else:
            stack = [(kind, p) for kind, p, pc in self.stack if p == self.ptr]
            for kind, p, pc in self.stack:
                if p == self.ptr:
                    self.note(kind, pc)
            sample = (self.log, self.ptr, self.e + 8, stack, self.helper, self.old)
            removal(*sample)
            check(self.first_probe == self.hashes[k] & 31, "initial bucket")
            if self.ref:
                check(
                    self.helper is not None
                    and stack[-1] == ("load", self.ptr)
                    and len(stack) == 3,
                    "Linux key reuse",
                )
            self.samples[op] = sample
            if k not in entries:
                check(before == after, "missing key changed state")
            entries.pop(k, None)
            expected = []
        check(dict(after[0]) == entries, ("table", op, k, value))
        check(
            out == [words(TAG + 56) + pack("<IB", *item) for item in expected],
            ("payload", op),
        )
        self.rows.append((op, after, out))
        vm.wr(self.q + 48, words(0))
        vm.wr(self.q + 72, words(0))

    def run(self):
        step = self.step
        step("send")
        step("remove", A)
        for k, v in [(A, 1), (B, 2), (B, 3), (B, 3)]:
            step("set", k, v, staged=v == 3)
        check(
            self.vm.rd(self.ctrl, 1) == self.vm.rd(self.ctrl + 31, 1) == b"\x0c",
            "collision",
        )
        step("send")
        step("remove", B)
        step("remove", B)
        step("send", staged=True)
        step("remove", A)
        for i, k in enumerate(DENSE):
            step("set", k, i % 4)
        step("send")
        step("remove", DENSE[8])
        check(self.vm.rd(self.ctrl + 8, 1) == b"\x80", "tombstone")
        step("send", staged=True)
        step("remove", DENSE[8])
        step("set", DENSE[8], 3)
        step("send")
        for k in (0, 0xFFFFFFFF):
            step("set", k, 0)
            step("remove", k)
        step("remove", A, failure="panic")
        step("send", failure="busy")
        step("set", B, 0, failure="busy")
        for hook in self.hooks:
            self.vm.uc.hook_del(hook)
        for lookup in self.lookups:
            del self.vm.hooks[lookup]
        check(
            len(self.visited) == 1 and self.visited <= self.lookups,
            ("lookup", self.visited),
        )
        print(
            "previous" if self.old else "strict",
            {name: list(dict.fromkeys(vals)) for name, vals in self.sites.items()},
        )
        print(
            "steps",
            {
                op: sum(r[0] == op for r in self.rows)
                for op in ("set", "send", "remove")
            },
            "events",
            sum(len(r[2]) for r in self.rows),
            "stopped before panics",
            3,
        )
        return self.rows

    def negative(self):
        pub, n, old = self.samples["send"]
        rem, ptr, e, stack, helper, _ = self.samples["remove"]
        (ins,) = self.samples["set"]
        tests = [
            (publication, (pub, n, True)),
            (publication, (pub[1:], n, False)),
            (publication, (pub[:-1], n, False)),
            (publication, (pub[:3] + pub[4:], n, False)),
            (removal, (rem + ["input"], ptr, e, stack, helper, False)),
            (removal, (rem, e, e, stack, helper, False)),
            (removal, (rem, ptr, e, stack[1:], helper, False)),
            (removal, (rem, ptr, e, stack, e, False)),
            (setter, (ins[:-2] + ins[-2:][::-1],)),
            (setter, (ins[:5] + ins[6:],)),
        ]
        for f, args in tests:
            try:
                f(*args)
            except AssertionError:
                continue
            raise AssertionError(("accepted malformed trace", f.__name__, args))
        print(len(tests), "malformed traces rejected")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for opt in ("--player", "--previous"):
        p.add_argument(opt, action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__ or {x.resolve() for x in args.player} & {
        x.resolve() for x in args.previous
    }:
        p.error("need Python assertions and separate current/previous inputs")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    check(
        linux.rq(0x9BAC98) == 0x3C2530 and linux.rq(0x9BAC80) == 0x3D3530,
        "GOT controls",
    )
    setter_sites(linux)
    seed, key = linux.alloc(16), linux.alloc(4)
    linux.wr(seed, words(11, 22))
    hashes = {}
    for k in (A, B, DENSE[8], 0, 0xFFFFFFFF):
        linux.wr(key, pack("<I", k))
        hashes[k] = linux.invoke(0x47DEC0, seed, key)
    # Discard the uninstrumented translation before installing the hash entry hook.
    linux.uc.ctl_remove_cache(0x47DEC0, 0x47DF80)
    ref = Probe(linux, linux, False, hashes)
    rows = ref.run()
    if args.negative:
        ref.negative()
    for group, old in [(args.previous, True), (args.player, False)]:
        for path in group:
            check(
                Probe(linux, Machine(path), old, hashes).run() == rows,
                ("reference mismatch", path),
            )


if __name__ == "__main__":
    main()
