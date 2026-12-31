#!/usr/bin/env python3
"""Check room names and chat messages offline against the shipped Windows DLL.

Use --previous for a build before the title and chat ownership changes.
--variant selects the Rust 1.96 control. direct-chat expects a release
dispatcher that calls the deque method directly, like the original.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import unpack
import subprocess

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import x86_const as x

from chat_delivery_pair import BATCHES, CONTROL, packets
from connection_removed_ingress import Windows
from game_name_pair import NAMES, name_at
from linux_oracle import LinuxOracle
from player_machine import dispatch_names
from room_text_requests import RoomName
from windows_machine import WindowsMachine, win_names
from windows_name_rank import WindowsRoom
from windows_pe_check import IMAGE_BASE as B, ORIGINAL_SHA256, load_dll

HIGH = 1 << 63
MASK = 2 * HIGH - 1
# Keys identify byte offsets in the input event, and w* offsets in the new deque slot.
ORDER = {
    "original": [0, 8, 16, 32, "test", "lock", 24, 8, 16],
    "previous": [0, 8, 16, 24, 32, "test", "lock", 24, 8, 16],
    "player": [0, 32, 24, 8, 16, "test", "lock"],
}
TAIL = ["publish", "size", "w32", "w16", "w24", "w0", "w8", "give"]


def original():
    vm = WindowsRoom()
    vm.decode = vm.method(("graphwar_event", "GraphwarEvent"), "deserialize", 0x1A78C0)
    # The normal original branch calls VecDeque::push_back_mut directly.
    vm.publish = B + 0x1B1990
    assert any("push_back_mut" in name for name in vm.text[vm.publish])
    return vm


def deque_target(start, raw, symbols):
    """Use only actual direct calls inside the request method's .pdata range."""
    names = {p for name, pcs in symbols.items() if name.endswith("::push_back_mut")
             and "vec_deque::VecDeque" in name for p in pcs}
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(raw, start))
    assert code[-1].address + code[-1].size == start + len(raw)
    targets = {
        ins.operands[0].imm for ins in code if ins.mnemonic == "call"
        and ins.operands[0].type == X86_OP_IMM
    }
    (target,) = targets & names
    return target


class Player(WindowsRoom):
    def __init__(self, path, variant):
        self.variant = variant
        self.path = path
        WindowsMachine.__init__(self)
        self.blocks = self.memory_imports()
        symbols = {}
        local_keys = set()
        text = subprocess.check_output(
            ["nm", "-C", "--defined-only", str(path)], text=True
        )
        for row in text.splitlines():
            words = row.split(None, 2)
            if (
                len(words) == 3
                and words[1] in ("d", "D")
                and "RandomState>::new::KEYS::" in words[2]
                and words[2].endswith("::__RUST_STD_INTERNAL_VAL")
            ):
                local_keys.add(int(words[0], 16))
            if len(words) == 3 and words[1] in ("t", "T"):
                pc = int(words[0], 16)
                if pc in self.text:
                    symbols.setdefault(words[2], set()).add(pc)

        def unique(key):
            (pc,) = symbols[key]
            return pc

        def method(module, name, method):
            path = f"gw2_rebuild::{module}::{name}"
            forms = (*dispatch_names(f"<{path}>::{method}"), f"{path}::{method.split('::<', 1)[0]}")
            (key,) = [sym for sym in forms if sym in symbols]
            return unique(key)

        self.ctor = method("graphwar_game_client", "GraphwarGameClient", "new")
        self.pump = method(
            "graphwar_event_handler", "GraphwarEventHandler", "process_events"
        )
        self.up = method(
            "graphwar_remote_event_handler",
            "GraphwarRemoteEventHandler",
            "handle_client_remote_event::<std::net::tcp::TcpStream>",
        )
        self.remote = method(
            "graphwar_remote_event_handler",
            "GraphwarRemoteEventHandler",
            "handle_server_remote_event",
        )
        self.decode = method("graphwar_event", "GraphwarEvent", "deserialize")
        if variant == "direct-chat":
            end = B + dict(win_names.PE(path).pdata_funcs())[self.up-B]
            self.publish = deque_target(self.up, self.rd(self.up, end-self.up), symbols)
        else:
            self.publish = method("graphwar_event_queue", "GraphwarEventQueue", "add_event")

        # Match WindowsRoom's fixed time and deterministic hash key scratch.
        self.hook(unique("<std::time::Instant>::now"), lambda *_: (321, 654321))
        self.hook(
            unique("<std::sys::thread_local::key::windows::LazyKey>::init"),
            lambda *_: 3,
        )
        tls = self.alloc(16)
        for _, name, slot in self.pe.imports():
            if name == "TlsGetValue":
                addr = self.alloc(16)
                self.wq(B + slot, addr)
                self.hook(
                    addr,
                    lambda key, *_: tls
                    if self.variant == "one-cgu" and key == 3
                    else 0,
                )

        # Legacy symbols omit the type parameter. Only intercept a request
        # for the same per-thread state used by the v0 specializations.
        def get_local(storage, *_):
            assert storage in local_keys, hex(storage)
            return tls

        for key, pcs in symbols.items():
            if key == "std::sys::thread_local::os::Storage<T,_>::get":
                for pc in pcs:
                    self.hook(pc, get_local)
            if key == "std::sys::thread_local::guard::windows::enable":
                for pc in pcs:
                    self.hook(pc, lambda *_: None)
            if "RandomState>::new::KEYS::" in key and (
                "FnOnce<" in key or "::thread_local::os::Storage" in key
            ):
                for pc in pcs:
                    self.hook(pc, lambda *_: tls)

    def invoke(self, address, *args):
        if address == self.up:
            sender, event, stream, queue_ref, weak = args
            assert queue_ref == self.client and weak == self.modules
            self.wq(self.SP + 40, weak)
            # R9 carries the raw allocation for the original and one-CGU
            # builds. The remaining variants pass a reference to its handle.
            arg = self.rq(queue_ref) if self.variant == "one-cgu" else queue_ref
            args = sender, event, stream, arg
        return WindowsMachine.invoke(self, address, *args)

    def specimen(self):
        return load_dll(self.path, expect_sha=False)


class TitlePlayer(Player):
    def memory_imports(self):
        # The allocator shim returns directly. Record releases before installing it.
        (free,) = [
            pc
            for pc, names in self.text.items()
            if any(n.endswith("___rust_dealloc") for n in names)
        ]
        self.uc.hook_add(
            UC_HOOK_CODE, lambda u, *_: self.watch(u), begin=free, end=free
        )
        return super().memory_imports()


class Title(RoomName):
    def __init__(self, role, path, variant):
        self.role, self.active = role, False
        self.windows, self.arm, self.android = True, False, False
        self.pc, self.base = x.UC_X86_REG_RIP, B
        self.vm = m = TitlePlayer(path, variant) if path else Windows()
        assert m.pe.image_base == B and (m.pe.sha256 == ORIGINAL_SHA256) == (
            role == "original"
        )
        self.args, self.up, self.down, self.pump = m.ARGS, m.up, m.remote, m.pump
        self.decode = (
            m.decode
            if path
            else m.method(("graphwar_event", "GraphwarEvent"), "deserialize", 0x1A78C0)
        )
        print(
            role,
            m.pe.sha256,
            *(hex(p - B) for p in (m.ctor, self.up, self.down, self.pump, self.decode)),
        )
        m.watch = self.dealloc
        m.open_client()
        self.client, self.q = m.client, m.queue
        (self.g,) = [
            m.rq(m.rq(v + 8))
            for b in LinuxOracle.buckets(m, self.client + 16, 56)
            if m.rq(b) == 6
            for v in LinuxOracle.buckets(m, b + 8, 24)
        ]
        managers = [
            m.rq(p + 16)
            for p in LinuxOracle.buckets(m, m.rq(self.client + 64) + 24, 32)
        ]
        assert len(managers) == len(set(managers)) == 22 and self.g in managers
        assert m.rq(self.g + 240) == self.q
        self.event, self.stream = m.alloc(72), m.alloc(16)
        for p, n, kind, name in (
            (self.g, 320, UC_HOOK_MEM_WRITE, "G"),
            (self.q, 81, UC_HOOK_MEM_WRITE, "Q"),
            (self.g + 16, 8, UC_HOOK_MEM_READ, "G?"),
        ):
            m.uc.hook_add(kind, self.changed, (p, name), begin=p, end=p + n - 1)
        self.prepare()
        self.receipts = []

    def step(self, cid, name):
        super().step(cid, name)
        m, t = self.vm, self.title
        if t.source[0]:
            assert t.source[1] not in m.blocks
        if cid != 10:
            assert name_at(m, t.gsm) == t.old
            return
        if t.old[0]:
            assert t.old[1] not in m.blocks
        current = name_at(m, t.gsm)
        info = t.queued()[-1]
        for cap, ptr, _ in (current, info):
            if cap:
                assert m.blocks[ptr] == (cap, 1)
        assert current[2] == info[2] == name[:12]
        assert not current[0] or m.rd(current[1], current[0]) == name.encode()
        self.receipts.append((current[0], info[0], info[2].encode()))
        if name == NAMES[0]:
            assert (current[0], info[0]) == (34, 32)
            print(
                "  copy at borrow",
                [
                    (hex(pc), [len(data) for _, data in copies])
                    for _, pc, copies in self.seen
                ],
            )

    def drain(self):
        m, t = self.vm, self.title
        queued = t.queued()
        current = name_at(m, t.gsm)
        m.invoke(self.pump, m.handler)
        assert self.queues() == ([], []) and name_at(m, t.gsm) == current
        assert all(ptr not in m.blocks for cap, ptr, _ in queued if cap)
        if current[0]:
            assert m.blocks[current[1]] == (current[0], 1)


def order(role, variant):
    if variant == "no-lto":
        # With the standalone drop path there is another tag read after release.
        reads = (
            [0, 32, 24, 8, 16, 24, 8, 16] if role == "player" else [0, 8, 16, 24, 32]
        )
        return reads + ["test", "lock"] + TAIL + [0]
    if variant == "one-cgu" and role == "player":
        return [0, 32, 8, 16, 24, "test", "lock"] + TAIL
    return ORDER[role] + TAIL


class Trace:
    def __init__(self, vm, role):
        self.vm, self.role, self.active = vm, role, False
        variant = getattr(vm, "variant", "release")
        self.expected_order = order(role, variant)
        self.shorten = role == "original" or (
            role == "previous" and variant != "no-lto"
        )
        self.q, self.msg, self.stream = vm.queue, vm.alloc(72), vm.alloc(16)
        self.cap, self.buf = unpack("<QQ", vm.rd(self.q + 24, 16))
        assert max(len(v) for _, v in BATCHES) <= self.cap <= 128
        for mode, start, n, kind in (
            (UC_HOOK_MEM_READ, self.msg, 72, "msg"),
            (UC_HOOK_MEM_READ, self.q + 16, 8, "test"),
            (UC_HOOK_MEM_WRITE, self.q + 16, 8, "borrow"),
            (UC_HOOK_MEM_WRITE, self.q + 48, 8, "size"),
            (UC_HOOK_MEM_WRITE, self.buf, 72 * self.cap, "slot"),
        ):
            vm.uc.hook_add(mode, self.observe, kind, begin=start, end=start + n - 1)
        vm.uc.hook_add(UC_HOOK_CODE, self.publish, begin=vm.publish, end=vm.publish)
        vm.uc.ctl_flush_tb()

    def publish(self, u, pc, *_):
        if self.active:
            queue, event = (u.reg_read(r) for r in self.vm.ARGS[:2])
            assert queue == self.q + 24 and self.vm.rq(self.q + 16) == MASK
            assert self.event(event, 71) == self.expected and self.queued() == self.prev
            self.ops.append(("publish", pc - B))

    def observe(self, u, op, p, n, v, kind):
        if not self.active:
            return
        pc = u.reg_read(x.UC_X86_REG_RIP) - B
        vm = self.vm
        if kind in ("msg", "slot"):
            if kind == "slot":
                assert self.slot <= p and p + n <= self.slot + 72
                assert (
                    vm.rq(self.q + 16) == MASK
                    and vm.rq(self.q + 48) == len(self.prev) + 1
                )
            base = self.msg if kind == "msg" else self.slot
            for d in (0, 8, 16, 24, 32):
                if p <= base + d < p + n:
                    self.ops.append((d if kind == "msg" else f"w{d}", pc))
            return
        if kind == "test" and vm.rq(p) != 0:
            return
        assert n == 8
        v &= MASK
        if kind == "borrow":
            assert vm.rq(p) == (0 if v else MASK)
            kind = {0: "give", MASK: "lock"}[v]
            if kind == "give":
                assert self.queued() == self.prev + [self.expected]
        if kind == "size":
            assert v == len(self.prev) + 1 and vm.rq(self.q + 16) == MASK
        self.ops.append((kind, pc))
        if self.edit == kind:
            # Artificial marker only. Both lengths are valid for this ASCII string.
            assert vm.rq(self.msg + 24) == 6
            vm.wq(self.msg + 24, 3)
            self.edits += 1

    def event(self, p, tag):
        vm = self.vm
        assert vm.rq(p) == HIGH + tag
        cap, ptr, n, sender = unpack("<QQQI", vm.rd(p + 8, 28))
        assert n <= cap < 1024
        if cap:
            assert vm.blocks[ptr] == (cap, 1)
        return sender, cap, ptr, vm.rd(ptr, n) if n else b""

    def queued(self):
        cap, buf, h, n, _, _, staged = unpack("<7Q", self.vm.rd(self.q + 24, 56))
        assert (cap, buf) == (self.cap, self.buf) and n <= cap and staged == 0
        return [self.event(buf + 72 * ((h + i) % cap), 71) for i in range(n)]

    def run(self):
        vm = self.vm
        records, controls, traces = [], {}, set()
        cases = [(fd, texts, None) for fd, texts in BATCHES]
        cases.extend((*BATCHES[-1], key) for key in ("test", "lock"))
        for fd, texts, edit in cases:
            sender = fd + 81
            self.prev = []
            for value in texts:
                body = packets(sender, [value], request=True)[2:]
                data = vm.alloc(len(body))
                vm.wr(data, body)
                vm.invoke(vm.decode, self.msg, data, len(body))
                who, cap, ptr, raw = self.event(self.msg, 70)
                assert (
                    who == sender
                    and raw == value.encode()
                    and self.queued() == self.prev
                )
                assert not vm.rq(self.q + 16)
                self.ops, self.edits = [], 0
                self.edit = edit if value == CONTROL else None
                final = raw[:3] if self.edit and self.shorten else raw
                self.expected = who, cap, ptr, final
                head = vm.rq(self.q + 40)
                self.slot = self.buf + 72 * ((head + len(self.prev)) % self.cap)
                self.active = True
                try:
                    vm.invoke(
                        vm.up, sender, self.msg, self.stream, vm.client, vm.modules
                    )
                finally:
                    self.active = False
                assert self.edits == int(bool(self.edit))
                assert [kind for kind, pc in self.ops] == self.expected_order, self.ops
                traces.add(tuple(self.ops))
                self.prev.append(self.expected)
                items = self.queued()
                assert items == self.prev and not vm.rq(self.q + 16)
                if edit is None:
                    records.append((items[-1][0], items[-1][-1]))
                elif self.edit:
                    controls[edit] = items[-1][-1]
            vm.invoke(vm.pump, vm.handler)
            assert not self.queued() and not vm.rq(self.q + 16)
            for _, cap, ptr, _ in self.prev:
                if cap:
                    assert ptr not in vm.blocks
        assert len(records) == 12 and len(traces) == 1
        marker = CONTROL.encode()
        assert controls == {
            phase: marker[:3] if self.shorten else marker for phase in ("test", "lock")
        }
        print("  RVA", " ".join(f"{k}@{pc:#x}" for k, pc in traces.pop()))
        print(
            "  regular",
            len(records),
            "controls",
            controls,
            "batches drained",
            len(cases),
        )
        return records


def check(role, path=None, variant="release"):
    title = Title(role, path, variant)
    title.run()
    receipts = title.receipts
    assert len(receipts) == 10
    del title
    gc.collect()
    vm = original() if role == "original" else Player(path, variant)
    assert vm.pe.image_base == B and (vm.pe.sha256 == ORIGINAL_SHA256) == (
        role == "original"
    ), (role, vm.pe.sha256)
    print(role, vm.pe.sha256)
    print(
        "  ctor pump decode up publish",
        *(
            hex(pc - B)
            for pc in (
                vm.ctor,
                vm.pump,
                vm.decode,
                vm.up,
                vm.publish,
            )
        ),
    )
    vm.open_client()
    return receipts, Trace(vm, role).run()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--previous",
        action="append",
        default=[],
        type=Path,
        help="GNU DLL before the chat message was assembled first",
    )
    parser.add_argument(
        "--player",
        action="append",
        required=True,
        type=Path,
        help="GNU DLL that reads the full message before borrowing",
    )
    parser.add_argument(
        "--variant", choices=("release", "one-cgu", "no-lto", "direct-chat"), default="release"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if args.variant == "direct-chat" and args.previous:
        parser.error("--variant direct-chat applies only to players with separate request handlers")
    cases = [("previous", path) for path in args.previous] + [
        ("player", path) for path in args.player
    ]
    digests = {ORIGINAL_SHA256}
    for _, path in cases:
        digest = sha256(path.read_bytes()).hexdigest()
        if digest in digests:
            parser.error("duplicate or original image")
        digests.add(digest)
    baseline = check("original")
    for role, path in cases:
        gc.collect()
        assert check(role, path, args.variant) == baseline
    print(
        "PE 22/70: regular titles and messages match, instrumented timings checked",
        "players",
        len(args.player),
        "previous",
        len(args.previous),
    )


if __name__ == "__main__":
    main()
