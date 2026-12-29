#!/usr/bin/env python3
"""Check LAN return use on pinned Linux/Android code and Linux player ELFs.

Unicorn executes the guest polling and serialization code with synthetic clocks
and UDP calls. A previous player is an equivalence control for the LAN path.
This tests observable register use, not a Rust source signature.
"""
import argparse
import gc
from pathlib import Path
import struct
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X0, UC_ARM64_REG_X1 as X1,
    UC_ARM64_REG_X8 as X8, UC_ARM64_REG_X30 as LR,
)
from unicorn.x86_const import UC_X86_REG_R12 as R12, UC_X86_REG_R13 as R13, UC_X86_REG_RBP as BP

from backend_frame_oracle import Frames, OUT
from backend_lan_oracle import Publish
from lan_lifetime_oracle import Lan, NS, PORT, address
from linux_oracle import LinuxOracle, _require as check, jsonl
from module_container_oracle import AndroidOracle
from setup_pair import WRITER
from player_machine import AX, CX, DI, DX, IP, SI, SP, XMM0, Machine, rustc_196
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call


LIFETIME = OUT.with_name("lan_lifetime_truth.jsonl")
PUBLICATION = OUT.with_name("backend_lan_truth.jsonl")
CANARY = b"\xab" * 32
POISON = 0xF6F6F6F6F6F6F6F6


def observe(vm, pc, callback):
    vm.uc.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc)


def watch_returns(vm, slot, start, ret, caller=None):
    """Check receiver and return PC. Replace only the two integer result registers."""
    arm = isinstance(vm, AndroidOracle)
    first, second = (X0, X1) if arm else (AX, DX)
    canary = vm.alloc(len(CANARY))
    vm.wr(canary, CANARY)
    seen = []
    active = False

    def enter(u, *_):
        nonlocal active
        check(not active and u.reg_read(X0 if arm else DI) == slot, "LAN receiver")
        if caller is not None:
            after = u.reg_read(LR) if arm else vm.rq(u.reg_read(SP))
            check(after == caller, ("LAN caller", hex(after), hex(caller)))
        # X8 is the AArch64 indirect result pointer. SysV sret would have
        # displaced the receiver from RDI, so RSI only tests an extra argument.
        u.reg_write(X8 if arm else SI, canary)
        active = True

    def leave(u, *_):
        nonlocal active
        check(active and vm.rd(canary, len(CANARY)) == CANARY, "LAN return buffer")
        active = False
        seen.append((u.reg_read(first), u.reg_read(second)))
        u.reg_write(first, POISON)
        u.reg_write(second, POISON ^ 0xFF)

    observe(vm, start, enter)
    observe(vm, ret, leave)
    return seen


def reference(oracle, scenario):
    vm = oracle()
    obj = scenario(vm)
    if obj.arm:
        start, ret, after = 0x3DE310, 0x3DE910, 0x408228
    else:
        start, ret, after = 0x457790, 0x457DEC, 0x516154
        check((vm.rq(0x9BAC98), vm.rq(0x9BBD40)) == (0x3C2530, start), "Linux GOT")
    seen = watch_returns(vm, obj.slot, start, ret, None if scenario is Lan else after)
    if scenario is Frames:
        rows = obj.matrix()
        path, count = OUT, sum(row["lan"] for row in rows)
        check((len(rows), count, sum(len(r["events"]) for r in rows)) == (128, 64, 340),
              "backend slot matrix")
    elif scenario is Publish:
        rows = list(obj.rows())
        path, count = PUBLICATION, 12
        check(len(rows) == count, "backend publication frames")
    else:
        rows = list(obj.rows())
        path, count = LIFETIME, sum(row["action"] == "process" for row in rows)
        check((len(rows), count) == (38, 20), "LAN lifecycle")
    check(len(seen) == count, (scenario.__name__, len(seen), count))
    print(f"{oracle.__name__} {count} LAN returns poisoned", flush=True)
    jsonl(path, rows, write=False)
    if scenario is Lan:
        return next(s for row in rows for s in row["steps"] if s[0] == "send")


def body(vm, pc):
    end = min(a for a, _ in vm.symbols if a > pc)
    return disasm_x64(vm.rd(pc, end - pc), pc)


def edge(vm, instructions, target, kinds=("call",)):
    """Require one matching direct or relocated edge in this specific caller."""
    hits = []
    for ins in instructions:
        if ins.mnemonic not in kinds:
            continue
        dest = resolve_x64_call(ins, vm.relative_slots)
        if dest and dest[0] == target:
            if dest[1] is not None:
                check(vm.rq(dest[1]) == target, ("GOT", hex(dest[1]), hex(target)))
            hits.append(ins)
    check(len(hits) == 1, ("caller", hex(instructions[0].address), hex(target), len(hits)))
    return hits[0]


ROOT_PROCESS = "::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process"


LAN = "graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6"
BROKER = "graphwar_server_broker_handler::GraphwarServerBrokerHandler"
LEGACY_BACKEND = "gw2_rebuild::graphwar_backend::GraphwarBackend::process"


def method(vm, owner, name, *, generic="", legacy_params="", optional=False):
    """Resolve one inherent method across Rust v0 and legacy symbol mangling."""
    v0 = f"<gw2_rebuild::{owner}>::{name}{generic}"
    legacy = f"gw2_rebuild::{owner}{legacy_params}::{name}"
    pcs = {pc for pc, symbol in vm.symbols if symbol == v0 or symbol == legacy}
    if not pcs and optional:
        return None
    check(len(pcs) == 1, ("ambiguous or missing method", owner, name, sorted(pcs)))
    return pcs.pop()


def inline_guard(code, call, video):
    """Check the receiver, optional broker and drop of the same Rc borrow."""
    idx = code.index(call)
    test, skip, arg, _, release = code[idx - 3:idx + 2]
    carrier, reg = ("rbp", BP) if video else ("r13", R13)
    if not video and test.op_str == "qword ptr [r12 + 0x240], 0":
        carrier, reg = "r12", R12
    check(test.mnemonic == "cmp" and test.op_str == f"qword ptr [{carrier} + 0x240], 0" and
          skip.mnemonic == "je" and skip.operands[0].imm == release.address and
          arg.mnemonic == "lea" and arg.op_str == f"rdi, [{carrier} + 0x240]", "broker guard")
    check(release.address == call.address + call.size and
          release.mnemonic == "inc" and release.op_str == f"qword ptr [{carrier} + 0x10]",
          "backend release after broker")
    owners = []
    if video or reg == R12:
        offset = 0x1668 if video else 0x168
        profiles = [("rbx", 1), ("r13", 2)] if video else [("rax", 1)]
        for base, count in profiles:
            expected = f"{carrier}, qword ptr [{base} + {offset:#x}]"
            loads = [i for i, ins in enumerate(code[:idx])
                     if ins.mnemonic == "mov" and ins.op_str == expected]
            if loads:
                check(len(loads) == count and not owners, "backend owner load")
                owners = loads
        check(owners, "backend owner load")
    return test.address, release, owners, carrier, reg


def reject_wrong_owner(code, call, video, owners, carrier):
    """Substitute another register at each use, without touching guest bytes."""
    idx = code.index(call)
    mutations = [(idx - 3, "broker guard"), (idx - 1, "broker guard"),
                 (idx + 1, "backend release after broker")]
    mutations.extend((owner, "backend owner load") for owner in owners)
    for pos, reason in mutations:
        changed = list(code)
        ins = code[pos]
        changed[pos] = SimpleNamespace(address=ins.address, mnemonic=ins.mnemonic,
                                       op_str=ins.op_str.replace(carrier, "r11"))
        try:
            inline_guard(changed, call, video)
        except AssertionError as exc:
            check(str(exc) == reason, (reason, str(exc)))
        else:
            raise AssertionError(("wrong owner accepted", pos))
    print("Rejected inline owner substitutions", len(mutations))


class InlineBackend:
    """Run the root through the release of its inlined backend borrow."""

    def __init__(self, vm, backend, code, broker_edge):
        self.vm, self.entry = vm, vm.pick(ROOT_PROCESS)
        check(code[0].address == self.entry and broker_edge.mnemonic == "call", "root broker call")
        video = any(symbol == WRITER for _, symbol in vm.symbols)
        bias = 0x1500 if video else 0
        self.guard, release, owners, carrier, self.register = inline_guard(code, broker_edge, video)
        reject_wrong_owner(code, broker_edge, video, owners, carrier)
        self.end = release.address + release.size
        self.owner = backend - 24
        vm.wr(self.owner, struct.pack("<3Q", 1, 1, 0))
        self.root = vm.alloc(0x210 + bias)
        if video:
            vm.wr(self.root + 0xC8, struct.pack("<q", -1))
        # No button/replay receivers or pending capture timer.
        for offset in (0x90, 0xA0):
            vm.wr(self.root + offset, struct.pack("<q", 3 if vm.legacy else -1))
        vm.wr(self.root + bias + 0xD8, struct.pack("<i", NS if vm.legacy else -1))
        self.field = self.root + bias + 0x168
        vm.wr(self.field, struct.pack("<Q", self.owner))
        vm.uc.hook_add(UC_HOOK_MEM_READ, self.owner_load, begin=self.field, end=self.field + 7)
        observe(vm, release.address, self.before_release)

    def owner_load(self, u, op, addr, size, value, _):
        check(addr == self.field and size == 8 and self.vm.rq(addr) == self.owner,
              "root backend field")
        self.loaded = True

    def before_release(self, u, *_):
        check(self.loaded and not self.released and u.reg_read(self.register) == self.owner and
              self.vm.rq(self.owner + 16) == (1 << 64) - 1,
              "exclusive backend borrow")
        self.released = True

    def invoke(self):
        vm = self.vm
        sp = vm.STACK_BASE + vm.STACK_SIZE - 0x2008
        vm.wr(sp, struct.pack("<Q", vm.RET_SENTINEL))
        vm.uc.reg_write(SP, sp)
        vm.uc.reg_write(DI, self.root)
        vm.uc.reg_write(XMM0, 0)
        self.loaded = self.released = False
        vm.uc.emu_start(self.entry, self.end, timeout=30_000_000)
        check(vm.uc.reg_read(IP) == self.end and self.released and
              vm.rd(self.owner, 24) == struct.pack("<3Q", 1, 1, 0), "backend release")


class Player(Machine):
    def __init__(self, path):
        super().__init__(path)
        self.legacy = rustc_196(path)

    @staticmethod
    def direct_broker_call(code, call):
        # The backend can retain its frame but call a unit-returning
        # broker directly. Identify this by the producer of RDI, not its value.
        i = code.index(call)
        guard, skip, add, receiver = code[i - 4:i]
        base = {"rdi, rbx": "rbx", "rdi, r14": "r14", "rdi, r15": "r15"}.get(receiver.op_str)
        if receiver.mnemonic != "mov" or base is None:
            return False
        check(guard.mnemonic == "cmp" and guard.op_str == f"qword ptr [{base} + 0x228], 0"
              and skip.mnemonic == "je" and skip.operands[0].imm == call.address + call.size
              and add.mnemonic == "add" and add.op_str == f"{base}, 0x228", "direct broker guard")
        return True

    def host(self, u, name):
        if name == "clock_gettime":
            self.wr(u.reg_read(SI), struct.pack("<QQ", *divmod(self.now, NS)))
            return 0
        if name == "syscall" and u.reg_read(DI) == 318:  # getrandom
            n = u.reg_read(DX)
            check(n <= 256, ("entropy", n))
            self.wr(u.reg_read(SI), bytes(range(n)))
            return n
        if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "__register_atfork"):
            return 0
        return super().host(u, name)

    def stub(self, pc, fn):
        check(pc not in self.hooks, ("duplicate stub", hex(pc)))
        self.hooks[pc] = fn
        observe(self, pc, self._dispatch)

    def recv(self, u):
        check(self.u32(u.reg_read(SI)) == 37 and u.reg_read(CX) == 1000, "UDP recv")
        self.steps.append("recv")
        # This std build accepts a direct ErrorKind::WouldBlock tag.
        self.wr(u.reg_read(DI), struct.pack("<QH", (13 << 32) | 3, 2))

    def send(self, u):
        check(self.u32(u.reg_read(DI)) == 37, "UDP send")
        self.steps.append("send")
        n = u.reg_read(DX)
        check(n == len(self.packet) and self.rd(u.reg_read(SI), n) == self.packet, "packet")
        check(address(self.rd(u.reg_read(CX), 32)) == self.target, "multicast address")
        u.reg_write(DX, ((101 << 32) | 2) if self.fail else n)
        return int(self.fail)

    def broker(self, u):
        # An older BrokerTickSummary used a hidden output pointer. It belongs
        # to the next call, independently of the LAN return being tested.
        sp = u.reg_read(SP)
        if self.broker_edge.mnemonic == "jmp":
            check(self.rq(sp) == self.RET_SENTINEL and u.reg_read(DI) == self.broker_slot,
                  "broker tail call")
        else:
            check(self.rq(sp) == self.broker_edge.address + self.broker_edge.size, "broker caller")
            if self.inline or self.direct_broker:
                check(sp < self.stack_top - 8 and u.reg_read(DI) == self.broker_slot,
                      "direct broker receiver")
            else:
                check(u.reg_read(SI) == self.broker_slot and sp < u.reg_read(DI) < self.stack_top,
                      "broker receiver and stack output")
        self.steps.append("broker")

    def run(self, first_send):
        self.packet, self.target = first_send[-1].encode(), first_send[2]
        backend = self.alloc(24 + 608) + 24
        slot = backend + 0x110
        self.broker_slot = backend + 0x228
        self.stack_top = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.now = 100 * NS
        frames = {pc for pc, name in self.symbols
                  if name == LEGACY_BACKEND or
                  ("::GraphwarBackend>::process::<" in name and
                   "::GraphwarRootNode>::pump_live_backend_frame::" in name)}
        if frames:
            check(len(frames) == 1, ("live backend", frames))
            [frame_pc] = frames
        else:
            frame_pc = self.pick(ROOT_PROCESS)
        lan = method(self, LAN, "process")
        recv = self.pick("::udp::UdpSocket>::recv_from")
        send = self.pick("::socket::UdpSocket>::send_to")
        broker = method(self, BROKER, "process")
        backend_code, lan_code = body(self, frame_pc), body(self, lan)
        call = edge(self, backend_code, lan)
        self.broker_edge = edge(self, backend_code, broker, ("call", "jmp"))
        self.inline = None if frames else InlineBackend(self, backend, backend_code, self.broker_edge)
        self.direct_broker = (not self.inline and self.broker_edge.mnemonic == "call" and
                              self.direct_broker_call(backend_code, self.broker_edge))
        if self.inline:
            check(call.address + call.size == self.inline.guard, "LAN return to broker guard")
        edge(self, lan_code, recv)
        edge(self, lan_code, send)
        ret, = [i.address for i in lan_code if i.mnemonic == "ret"]
        seen = watch_returns(self, slot, lan, ret, call.address + call.size)
        self.stub(recv, self.recv)
        self.stub(send, self.send)
        self.stub(broker, self.broker)
        caller = "root" if self.inline else "backend"
        print(f"{caller}={frame_pc:#x} LAN call={call.address:#x} entry={lan:#x} ret={ret:#x} "
              f"broker {self.broker_edge.mnemonic}={self.broker_edge.address:#x}")
        trace = []

        def frame(t, steps, last, fail=False, broker_on=False):
            self.now = 100 * NS + t
            self.fail, self.steps = fail, []
            self.wr(self.broker_slot, struct.pack("<Q", int(broker_on)))
            before = len(seen)
            if self.inline:
                self.inline.invoke()
            else:
                self.invoke(frame_pc, backend, 0)
            check(len(seen) - before == int(last is not None), ("LAN returns", t, last))
            expected = steps + (["broker"] if broker_on else [])
            check(self.steps == expected, ("frame", t, self.steps, expected))
            state = None
            if last is not None:
                stamp = self.rq(slot + 0x48) * NS + self.u32(slot + 0x50)
                check(stamp == 100 * NS + last, ("last broadcast", t, stamp, last))
                fd = self.u32(slot + 0xB8)
                check(fd == (37 if "recv" in steps else 0xFFFFFFFF), ("socket", t, fd))
                state = (stamp, fd, self.rq(slot + 0x90))
            trace.append((tuple(self.steps), state))

        absent = struct.pack("<Q", (1 << 63) + 1 if self.legacy else (1 << 64) - 2)
        self.wr(slot, absent)
        frame(0, [], None)
        self.invoke(method(self, LAN, "new"), slot, PORT)
        frame(0, [], 0)
        self.wr(slot + 0xB8, struct.pack("<I", 37))
        frame(0, ["recv"], 0)
        name, text = self.alloc(24), self.new(3, 1)
        self.wr(text, b"LAN")
        self.wr(name, struct.pack("<3Q", 3, text, 3))
        self.wr(self.stack_top, struct.pack("<4Q", 0, 1, 2, 1))
        setter = method(self, LAN, "set_room_info")
        self.invoke(setter, slot, name, 1, 2, 35245, 1)
        frame(NS, ["recv"], 0)
        frame(NS + 1, ["recv", "send"], NS + 1)
        frame(2 * NS + 2, ["recv", "send"], 2 * NS + 2, fail=True)
        frame(3 * NS + 2, ["recv"], 2 * NS + 2)
        check(len(seen) == 6, "seven broker-free cases")
        frame(3 * NS + 3, ["recv", "send"], 3 * NS + 3, broker_on=True)
        self.wr(slot, absent)
        frame(4 * NS, [], None, broker_on=True)
        check(len(seen) == 7, "broker controls")
        print(f"{len(trace)} frames, {len(seen)} LAN returns poisoned, 3 datagrams "
              f"({len(self.packet)} bytes each), 2 broker visits")
        return trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, help="unstripped Linux x86-64 player ELF")
    parser.add_argument("--previous", type=Path, help="also check a previous Linux player ELF")
    args = parser.parse_args()
    if not __debug__:
        parser.error("the reference oracles require Python assertions")
    sends = []
    for oracle in (LinuxOracle, AndroidOracle):
        for scenario in (Lan, Frames, Publish):
            first_send = reference(oracle, scenario)
            if first_send:
                sends.append(first_send)
            gc.collect()
    check(len(sends) == 2 and sends[0] == sends[1], "reference datagram")
    current = Player(args.player).run(sends[0])
    if args.previous:
        gc.collect()
        previous = Player(args.previous).run(sends[0])
        check(current == previous, "player LAN trace mismatch")
        print("Previous and current LAN traces match")


if __name__ == "__main__":
    main()
