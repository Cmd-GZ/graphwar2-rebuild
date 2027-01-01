#!/usr/bin/env python3
"""Trace connection handler destruction on Linux x86-64.

Both an actual Any drop slot and the last typed Rc consume guest-owned fields.
The synthetic handles never leave guest memory. --previous must close the
listener last; --player must match the original listener-first order.
"""

import gc
from struct import pack

from unicorn import UC_HOOK_MEM_WRITE

from campaign_dispatch import calls
from legacy_room import comparison_images
from linux_oracle import REF_DIR, _require as check
from player_machine import DI, TCP_HANDLER, Machine, rustc_196
from player_transport_names import client_type

SERVER = (
    "gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler"
)
LISTENER = 43
STREAM = 53
THREAD = 474
CLIENT_SITES = (TCP_HANDLER, 0x958478, 0x47AC50, 0x47D180, 0x9BAE78, 0x524520, 120)
SERVER_SITES = (SERVER, 0x9583F8, 0x47AC10, 0x47D290, 0x9BAEB0, 0x527930, 136)


def words(*args):
    return pack(f"<{len(args)}Q", *args)


def sites(vm, owner, table, type_id, body, got, slow, size):
    if vm.original:
        check(vm.rq(got) == slow and vm.rq(table + 24) == type_id, "Rc dispatch")
    else:
        if owner == TCP_HANDLER:
            owner = client_type(vm.symbols)
        cell = f"core::cell::RefCell<{owner}>"
        names = {
            f"core::ptr::{v}<{cell}>"
            for v in ("drop_glue::", "drop_in_place::", "drop_in_place")
        }
        (body,) = {pc for pc, name in vm.symbols if name in names}
        suffix = f"::rc::Rc<{cell}>>::drop_slow"
        if any(n.endswith(suffix) for _, n in vm.symbols):
            slow = vm.pick(suffix)
        else:
            # Older symbols erase the type arguments. Require a direct edge to the typed drop.
            check(rustc_196(vm.binary_file), "unexpected legacy symbols")
            (slow,) = [
                pc
                for pc in vm.sites("alloc::rc::Rc<T,A>::drop_slow")
                for _, _, target in calls(vm, pc)
                if target == body
            ]
    (slot,) = [
        s
        for s, target in vm.relative_slots.items()
        if target == body and vm.rd(s + 8, 16) == words(size, 8)
    ]
    check((not vm.original or slot == table) and vm.rq(slot) == body, "Any dispatch")
    print(owner.split("::")[1], f"vtable={slot:#x} body={body:#x} slow={slow:#x}")
    return vm.rq(slot), slow


class Probe(Machine):
    def __init__(self, path):
        self.original = path is None
        super().__init__(
            path or REF_DIR / "game/libgraphwarrust.so", reference=self.original
        )
        self.entries = [sites(self, *s) for s in (SERVER_SITES, CLIENT_SITES)]
        self.names, self.counts = {}, {}
        free = self.one("__rustc::__rust_dealloc")
        release = self.hooks[free]

        def dealloc(u):
            self.trace.append(self.names[u.reg_read(DI)])
            return release(u)

        def count(u, op, p, width, value, _):
            if p in self.counts:
                check(
                    width == 8 and value == self.rq(p) - 1,
                    ("count write", hex(p), value),
                )
                self.trace.append(self.counts[p])

        self.hooks[free] = dealloc
        self.uc.hook_add(UC_HOOK_MEM_WRITE, count)

    def host(self, u, name):
        if name in ("close", "pthread_detach"):
            arg = u.reg_read(DI)
            self.trace.append((name, arg))
            return 22 if name == "pthread_detach" and self.error else self.error
        return super().host(u, name)

    def owned(self, name, size, align=8):
        p = self.new(size, align)
        self.names[p] = name
        self.wr(p, bytes(size))
        return p

    def table(self, p, stride, n, buckets):
        if not n:
            ctrl = self.alloc(16, 16)
            self.wr(ctrl, b"\xff" * 16)
            self.wr(p, words(ctrl, 0, 0, 0, 101, 102))
            return []
        name = "connections" if stride == 40 else "last_received"
        base = self.owned(name, n * stride + n + 16, 16)
        ctrl = base + n * stride
        self.wr(ctrl, b"\xff" * (n + 16))
        for i in buckets:
            self.wr(ctrl + i, b"\x01")
            if i < 16:
                self.wr(ctrl + max(n, 16) + i, b"\x01")
            row = ctrl - (i + 1) * stride
            self.wr(row, pack("<I", i + 301))
            self.wr(row + stride - 4, pack("<I", i + (500 if stride == 40 else 700)))
        count = len(buckets)
        limit = n - 1 if n < 8 else n - n // 8
        self.wr(p, words(ctrl, n - 1, limit - count, count, 101, 102))
        return [name]

    def server(self, data, queue, modules, previous, form, refs):
        # No allocation, retained empty allocation, single peer, two control groups.
        n, buckets = [(0, []), (4, []), (4, [2]), (32, [0, 15, 16, 29])][form]
        conns = self.table(data + 8, 40, n, buckets)
        ticks = self.table(data + 56, 8, n, buckets)
        self.wr(data + 104, words(queue, modules) + pack("<IHB", LISTENER, 3000, 0))
        peer = [("close", i + 500) for i in buckets]
        listen = [("close", LISTENER)]
        tail = peer + conns + ticks + refs
        return tail + listen if previous else listen + tail

    def client(self, data, queue, modules, shared, form, refs):
        connected, joining = form & 1, form & 2
        stream = self.owned("stream", 32)
        state = self.owned("state", 24)
        for p, name in ((stream, "stream"), (state, "state")):
            self.wr(p, words(1 + shared, 1))
            self.counts[p] = name + "-"
            self.counts[p + 8] = name + ".weak-"
        self.wr(data + 48, words(stream, queue, modules, state))
        self.wr(stream + 24, pack("<I", STREAM if connected else 0xFFFFFFFF))
        self.wr(state + 21, bytes([2 if connected else 0]))
        expected = ["stream-"]
        if not shared:
            if connected:
                expected.append(("close", STREAM))
            expected.extend(["stream.weak-", "stream"])
        expected.extend(refs + ["state-"])
        if not shared:
            expected.extend(["state.weak-", "state"])
        if joining:
            # Two non-final references, no host thread or packet payload.
            thread, packet = self.alloc(32), self.alloc(64)
            self.wr(data + 80, words(thread, packet, THREAD))
            self.wr(thread, words(2, 1))
            self.wr(packet, words(2, 1))
            self.counts[thread] = "thread-"
            self.counts[packet] = "packet-"
            expected.extend([("pthread_detach", THREAD), "thread-", "packet-"])
        return expected

    def run(self, previous, client, slow, shared, form, error):
        self.names.clear()
        self.counts.clear()
        self.blocks.clear()
        self.trace = []
        self.error = error
        owner = self.owned("owner", 136 if client else 152)
        queue, modules = self.owned("queue", 88), self.owned("modules", 72)
        # The strong count has reached zero. One explicit and one implicit weak remain.
        self.wr(owner, words(0, 2))
        self.wr(queue, words(1 + shared, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        self.wr(modules, words(shared, 1 + shared))
        self.counts.update(
            {
                owner + 8: "weak-",
                queue: "queue-",
                queue + 8: "queue.weak-",
                modules + 8: "modules-",
            }
        )
        data = owner + 24
        self.wr(data + (40 if client else 0), words(owner))
        refs = (
            ["queue-", "modules-"]
            if shared
            else ["queue-", "queue.weak-", "queue", "modules-", "modules"]
        )
        if client:
            order = self.client(data, queue, modules, shared, form, refs)
        else:
            order = self.server(data, queue, modules, previous, form, refs)
        handle = self.alloc(8)
        self.wr(handle, words(owner))
        pc = self.entries[client][slow]
        self.invoke(pc, handle if slow else owner + 16)
        expected = ["weak-"] + order + (["weak-", "owner"] if slow else [])
        case = (hex(pc), shared, form, error)
        check(self.trace == expected, (case, self.trace, expected))
        remaining = {self.names[p] for p in self.blocks}
        want = set() if slow else {"owner"}
        if shared:
            want.update({"queue", "modules"})
            if client:
                want.update({"stream", "state"})
        check(remaining == want, (case, remaining, want))


def sample(path=None, previous=False):
    vm = Probe(path)
    count = 0
    for client in (False, True):
        for slow in (False, True):
            for shared in (False, True):
                for form in range(4):
                    for error in (0, -1):
                        vm.run(previous, client, slow, shared, form, error)
                        count += 1
    print("PASS", count, "listener", "last" if previous else "first")


def main():
    images = comparison_images(__doc__)
    sample()
    for path, previous in images.items():
        gc.collect()
        sample(path, previous)


if __name__ == "__main__":
    main()
