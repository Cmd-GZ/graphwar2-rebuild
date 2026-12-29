#!/usr/bin/env python3
"""Trace the start_level branch of original 2.0.60 button dispatchers and Linux players.

Run the real key comparisons and RefCell operations in private Unicorn guests.
The three backend operations are stubbed at available boundaries. Replacing a selection or backend at a
call boundary tests data flow, not the reachability of reentrant UI changes.
"""

import argparse
from pathlib import Path
from struct import pack

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from android_grid import symbols
from linux_history_contracts import CS, relative
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from windows_machine import WindowsMachine

MASK = (1 << 64) - 1
HIGH = 1 << 63
BUTTON = b"start_level"
ACTIONS = ("start_server", "start_client_to_local_server", "setup_level")
ROOT = ("graphwar_root_node", "GraphwarRootNode")
BACKEND = ("graphwar_backend", "GraphwarBackend")
FIELDS = (0xB0, 0xB8, 0xC0)
# Method entries, key read PCs, and actual call sites. Mach PCs are slice VAs.
SITES = {
    "android": (
        (0x3A6D48, 0x406C64, 0x407848, 0x406B4C),
        (0x3A8D9C, 0x3A8E18, 0x3A8E18),
        (0x3A8DCC, 0x3A8DF4, 0x3A8E20),
    ),
    "x86_64": (
        (0x11C570, 0x30760, 0x311C0, 0x305C0),
        (0x11E7EA, 0x11E873, 0x11E87A),
        (0x11E825, 0x11E84C, 0x11E881),
    ),
    "arm64": (
        (0x160970, 0x148BD4, 0x149628, 0x148A34),
        (0x162BBC, 0x162C34, 0x162C34),
        (0x162BE8, 0x162C10, 0x162C3C),
    ),
    "windows": (
        (0x1801D1F90, 0x18012E530, 0x18012F7B0, 0x18012E3F0),
        (0x1801D41B6, 0x1801D423E, 0x1801D4245),
        (0x1801D41F0, 0x1801D4217, 0x1801D424C),
    ),
}


def eq(got, want):
    if got != want:
        raise AssertionError((got, want))


def instances():
    # These constructors also verify the exact original file fingerprints.
    yield "android", AndroidOracle()
    yield "windows", WindowsMachine()
    for arch, image in images().items():
        yield arch, MachMachine(image)


class Probe:
    rc_offset = 0x1668
    owners = (0, 1, 2)
    inline = False
    guard = None
    reads = None

    def __init__(self, arch, m):
        self.m = m
        self.arm = arch in ("android", "arm64")
        self.pc = arm.UC_ARM64_REG_PC if self.arm else x86.UC_X86_REG_RIP
        self.none = MASK if isinstance(m, MachMachine) else HIGH
        entries, self.reads, self.calls = SITES[arch]
        self.button = entries[0]
        self.methods = entries[1:]
        if arch == "android":
            self.regs = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
            names = {addr: name for addr, _, name in symbols(m)}
        elif arch == "windows":
            self.regs = m.ARGS[:3]
        else:
            self.regs = m.args[:3]
        for pc, name in zip(entries, ("process_button_pressed", *ACTIONS)):
            owner = ROOT if pc == self.button else BACKEND
            path = "::".join(("graphwarrust", *owner))
            if arch == "android":
                eq(names[pc], f"{path}::{name}")
            elif arch == "windows":
                eq(m.method(owner, name, pc - m.pe.image_base), pc)
            else:
                eq(m.image.one(f"<{path}>::{name}"), pc)
        self.attach()

    def attach(self):
        m = self.m
        self.root, self.command = m.alloc(0x1800), m.alloc(32)
        self.backends = [m.alloc(0x500) for _ in ACTIONS]
        m.wr(self.command, BUTTON)
        m.wr(self.root + self.rc_offset + 0x90, pack("<HH", 1, 35245))
        for pc in self.methods:
            m.uc.hook_add(UC_HOOK_CODE, self.stub, begin=pc, end=pc)
        for addr, n in [(self.root + 0xB0, 24), (self.root + self.rc_offset, 8)]:
            m.uc.hook_add(UC_HOOK_MEM_READ, self.access, begin=addr, end=addr + n - 1)
        for rc in self.backends:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.access, begin=rc + 16, end=rc + 23)

    def access(self, u, kind, addr, size, value, _):
        eq(size, 8)
        if kind != UC_MEM_READ:
            index = self.backends.index(addr - 16)
            self.trace.append(("borrow", index, value & MASK))
        elif addr == self.root + self.rc_offset:
            self.trace.append("backend")
        else:
            offset = addr - self.root
            if self.reads is not None:
                eq(u.reg_read(self.pc), self.reads[FIELDS.index(offset)])
            self.trace.append(("key", offset))

    def stub(self, u, addr, size, _):
        m = self.m
        i = self.methods.index(addr)
        rc = self.backends[i if self.rotate else 0]
        obj, a, b = [u.reg_read(reg) for reg in self.regs]
        eq((obj, m.rq(rc + 16)), (rc + 24, MASK))
        self.trace.append(ACTIONS[i])
        self.capture(i, a, b)
        if self.arm:
            ret = u.reg_read(arm.UC_ARM64_REG_LR)
            eq(ret, self.calls[i] + 4)
        else:
            sp = u.reg_read(x86.UC_X86_REG_RSP)
            ret = m.rq(sp)
            eq(ret, self.calls[i] + 5)
            u.reg_write(x86.UC_X86_REG_RSP, sp + 8)
        u.reg_write(self.pc, ret)

    def capture(self, i, a, b):
        m = self.m
        if i == 0:
            eq((a & 65535, b & 65535), (1, 35245))
        if i == 2:
            eq((a, b), self.expected)
            eq(m.rd(a, b), self.text)
        if i in self.changes:
            field = self.root + 0xB0 + self.stale
            saved = m.rq(field) if self.stale else None
            self.put(self.changes[i])
            if self.stale:
                m.wq(field, saved)
        if self.rotate and i < 2:
            m.wq(self.root + self.rc_offset, self.backends[i + 1])

    def put(self, data):
        # Keep every tested string alive. Host writes are outside the guest hooks.
        cap = len(data) + 8
        ptr = self.m.alloc(cap)
        self.m.wr(ptr, data + b"!" * 8)
        self.m.wr(self.root + 0xB0, pack("<3Q", cap, ptr, len(data)))
        self.expected, self.text = (ptr, len(data)), data

    def trial(self, init, changes, rotate=False, stale=0):
        self.stale = stale
        self.trace, self.rotate, self.changes = [], rotate, changes
        m = self.m
        for rc in self.backends:
            m.wr(rc, pack("<3Q", 3, 1, 0))
        m.wq(self.root + self.rc_offset, self.backends[0])
        want = [("key", 0xB0)]
        if init is None:
            m.wr(self.root + 0xB0, pack("<3Q", self.none, 0, 0))
        else:
            self.put(init)
            for i, name in enumerate(ACTIONS):
                index = self.owners[i] if rotate else 0
                if self.owners[i] == i:
                    want.append("backend")
                want.append(("borrow", index, MASK))
                if i == 2:
                    if self.guard:
                        want.append(("borrow", index, 0))
                        continue
                    want.extend([("key", 0xB8), ("key", 0xC0)])
                    if self.inline:
                        want.append("wait")
                want.append(name)
                if self.inline and i == 0:
                    want.append("start")
                want.append(("borrow", index, 0))
        m.invoke(self.button, self.root, self.command, len(BUTTON))
        eq(self.trace, want)
        eq([m.rq(rc + 16) for rc in self.backends], [0, 0, 0])
        if init is not None:
            eq(self.text, changes.get(1, changes.get(0, init)))
        return want

    def run(self, negative):
        first, second = b"level_2", b"level_19"
        self.trial(None, {})
        self.trial(b"", {})
        self.trial(first, {})
        self.trial(first, {0: second})
        self.trial(first, {1: second})
        self.trial(second, {1: first})
        self.trial(first, {0: second, 1: "关卡🎯".encode()}, rotate=True)
        # Isolate a change of Rc from the word changes in the last key case.
        self.trial(first, {}, rotate=True)
        if negative:
            self.reject(first, second)

    def reject(self, first, second):
        # Change only the client-call stub. Simulate a stale length and
        # a stale pointer with both allocations still valid.
        for offset in (8, 16):
            try:
                self.trial(first, {1: second}, stale=offset)
            except AssertionError as err:
                wanted = self.expected
                actual = self.m.rq(self.root + 0xB8), self.m.rq(self.root + 0xC0)
                eq(err.args, ((actual, wanted),))
                eq(
                    (actual[0] != wanted[0], actual[1] != wanted[1]),
                    (offset == 8, offset == 16),
                )
            else:
                raise AssertionError("stale level word accepted")


def linux_machine(path, reference):
    from player_machine import Machine

    class Linux(Machine):
        def wq(self, addr, val):
            self.wr(addr, pack("<Q", val))

    return Linux(path, reference=reference)


def method(m, owner, name, *, optional=False):
    """Match legacy or v0 inherent methods. Reject colliding entry points."""
    module = {
        "GraphwarBackend": "graphwar_backend",
        "GraphwarRootNode": "graphwar_root_node",
        "GraphwarGameServer": "graphwar_game_server",
        "GraphwarGameClient": "graphwar_game_client",
    }[owner]
    ty = f"gw2_rebuild::{module}::{owner}"
    forms = {f"{ty}::{name}", f"<{ty}>::{name}"}
    matches = {addr for addr, n in m.symbols if n in forms}
    if optional and not matches:
        return None
    eq(len(matches), 1)
    return matches.pop()


def callee(m, i):
    if i.mnemonic not in ("bl", "call"):
        return None
    if i.operands[0].type == cs.CS_OP_IMM:
        return i.operands[0].imm
    slot = relative(i)
    return m.rq(slot) if slot is not None else None


def dispatch_edges(m, button, end):
    """Map both real branches by callee. Code layout may reorder the blocks."""
    if any(n.endswith("::CommandBusHost>::on_start_level") for _, n in m.symbols):
        raise AssertionError("separate level handler in dispatch build")
    targets = [method(m, "GraphwarBackend", name) for name in ACTIONS]
    eq(len(set(targets)), 3)
    edges = [{} for _ in targets]
    for ins in CS.disasm(m.rd(button, end - button), button):
        target = callee(m, ins)
        if target in targets:
            edges[targets.index(target)][ins.address] = ins.address + ins.size
    counts = [len(group) for group in edges]
    if counts != [2, 2, 1]:
        raise AssertionError(("backend calls inside dispatcher", counts))
    return targets, edges


class LinuxProbe(Probe):
    """Trace Linux with the same trials, retaining codegen differences."""

    def __init__(self, variant, m):
        self.m = m
        self.pc = x86.UC_X86_REG_RIP
        self.variant = variant
        self.rc_offset = 0x168 if variant.endswith("player") else 0x1668
        self.original = variant == "original"
        self.dispatch = variant.startswith("dispatch/")
        self.inline = variant.startswith("inline/")
        from player_machine import rustc_196

        self.old_abi = self.original or rustc_196(m.binary_file)
        self.none = HIGH if self.old_abi else MASK
        self.no_server = 4 if self.old_abi else MASK - 1
        self.calls, self.pcs = {}, {}
        self.methods = []
        self.guard = None
        # Video changes the root layout. It does not determine which client
        # boundary survives optimization. Every expected borrow is checked below.
        self.client_inlined = (
            self.inline
            and method(
                m, "GraphwarBackend", "start_client_to_local_server", optional=True
            )
            is None
        )
        if not self.original and not self.dispatch:
            self.owners = (0, 1, 1) if self.client_inlined else (0, 0, 0)
        self.attach()
        if self.original:
            self.button = 0x3B0830
            for slot, pc, i in zip(
                (0x9BAA88, 0x9BAA90, 0x9BAA98),
                (0x5148A0, 0x515590, 0x5147B0),
                range(3),
            ):
                eq(m.rq(slot), pc)
                self.hook(pc, i)
            return
        self.button = method(m, "GraphwarRootNode", "process_button_pressed")
        if self.dispatch:
            self.end = min(addr for addr, _ in m.symbols if addr > self.button)
            self.targets, self.edges = dispatch_edges(m, self.button, self.end)
        else:
            self.handler = m.pick("::CommandBusHost>::on_start_level")
            m.uc.hook_add(
                UC_HOOK_CODE, self.handler_entry, begin=self.handler, end=self.handler
            )
        if not self.inline:
            for i, name in enumerate(ACTIONS):
                self.hook(method(m, "GraphwarBackend", name), i)
            return
        self.hook(method(m, "GraphwarGameServer", "new"), 0)
        self.hook(method(m, "GraphwarGameServer", "start"), "start")
        if self.client_inlined:
            self.inline_client()
        else:
            self.hook(method(m, "GraphwarBackend", "start_client_to_local_server"), 1)
        self.hook(method(m, "GraphwarGameClient", "wait_for_players"), "wait")
        self.hook(method(m, "GraphwarGameServer", "setup_level"), 2)

    def handler_entry(self, u, *_):
        eq(u.reg_read(x86.UC_X86_REG_RDI), self.root)
        self.handler_count += 1

    def hook(self, pc, name):
        # Demand actual call operands and callee addresses, including GOT calls.
        def entry(u, addr, *_):
            sp = u.reg_read(x86.UC_X86_REG_RSP)
            ret = self.m.rq(sp)
            op = self.m.rd(ret - 6, 6)
            operand = ret + int.from_bytes(op[2:], "little", signed=True)
            if op[:2] == b"\xff\x15":
                call, target = ret - 6, self.m.rq(operand)
            elif op[1] == 0xE8:
                call, target = ret - 5, operand
            else:
                raise AssertionError((hex(ret), op.hex()))
            eq(target, addr)
            eq(self.calls.setdefault(name, call), call)
            self.action(u, name)
            u.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            u.reg_write(self.pc, ret)

        self.m.uc.hook_add(UC_HOOK_CODE, entry, begin=pc, end=pc)

    def inline_client(self):
        # Emulate the inlined client body only, from its first server test
        # through to the shared borrow release. Check the adjacent port call.
        m = self.m
        start = method(m, "GraphwarRootNode", "start_local_client")
        body = m.rd(start, 64)
        test = bytes.fromhex(
            "83 7f 78 04 0f 84" if self.old_abi else "83 7f 78 fe 0f 84"
        )
        eq(body.count(test), 1)
        pc = start + body.index(test)
        eq(m.rd(pc - 8, 8), bytes.fromhex("48 c7 47 10 ff ff ff ff"))
        release = pc + 10 + int.from_bytes(m.rd(pc + 6, 4), "little", signed=True)
        eq(m.rd(release, 4), bytes.fromhex("48 ff 43 10"))
        eq(m.rd(pc + 10, 6), bytes.fromhex("48 8d 7b 78 ff 15"))
        slot = pc + 20 + int.from_bytes(m.rd(pc + 16, 4), "little", signed=True)
        eq(m.rq(slot), method(m, "GraphwarGameServer", "get_server_port"))

        def connect(u, addr, *_):
            eq(self.calls.setdefault("client-test", addr), addr)
            self.action(u, 1)
            u.reg_write(self.pc, release)

        m.uc.hook_add(UC_HOOK_CODE, connect, begin=pc, end=pc)

    def action(self, u, name):
        m = self.m
        i = {"start": 0, "wait": 2}.get(name, name)
        rc = self.backends[self.owners[i] if self.rotate else 0]
        eq(m.rq(rc + 16), MASK)
        obj = u.reg_read(x86.UC_X86_REG_RDI)
        a, b = u.reg_read(x86.UC_X86_REG_RSI), u.reg_read(x86.UC_X86_REG_RDX)
        if name == "start":
            eq(obj, self.server)
            self.trace.append("start")
            return
        if name == "wait":
            eq(obj, rc + 0x1F8)
            self.trace.append("wait")
            return
        self.trace.append(ACTIONS[i])
        if self.inline and i == 0:
            sp = u.reg_read(x86.UC_X86_REG_RSP)
            eq(sp < obj < sp + 0x100, True)
            self.server = obj
            m.wr(obj, bytes(128))
            u.reg_write(x86.UC_X86_REG_RAX, obj)
        elif self.inline and i == 1:
            eq(obj, rc if self.client_inlined else rc + 24)
            eq(m.u32(rc + 0x78), 0)
            m.wq(rc + 0x1F8, 0 if self.guard == "client" else 1)
            if self.guard == "server":
                m.wq(rc + 0x78, self.no_server)
        elif self.inline and i == 2:
            eq(obj, rc + 0x78)
        else:
            eq(obj, rc + 24)
        self.capture(i, a, b)

    def access(self, u, kind, addr, size, value, arg):
        pc = u.reg_read(self.pc)
        events = self.trace
        if kind == UC_MEM_READ:
            key = (
                "rc"
                if addr == self.root + self.rc_offset
                else f"+{addr - self.root:#x}"
            )
            if key == "rc":
                key += str(events.count("backend") + 1)
            elif self.original:
                eq(pc, (0x3B2B24, 0x3B2BAC, 0x3B2BB3)[FIELDS.index(addr - self.root)])
        elif value & MASK == MASK:
            key = "take" + str(
                1
                + sum(
                    isinstance(t, tuple) and t[0] == "borrow" and t[-1] == MASK
                    for t in events
                )
            )
        else:
            key = None
        if key:
            eq(self.pcs.setdefault(key, pc), pc)
        super().access(u, kind, addr, size, value, arg)

    def trial(self, *args, **kwargs):
        self.handler_count = 0
        self.server = None
        # A reloaded backend must already host a server in either rotation trial.
        for i, rc in enumerate(self.backends):
            self.m.wq(rc + 0x78, 0 if i else self.no_server)
            self.m.wq(rc + 0x1F8, 0)
        result = super().trial(*args, **kwargs)
        eq(self.handler_count, 0 if self.original or self.dispatch else 1)
        if self.dispatch and result != [("key", 0xB0)]:
            self.check_dispatch(3)
        return result

    def check_dispatch(self, count):
        """The Linux player must call the backend directly in the button branch."""
        eq(sorted(self.calls), list(range(count)))
        sites = []
        for i in range(count):
            eq(self.calls[i] in self.edges[i], True)
            sites.extend(
                (self.pcs[f"rc{i + 1}"], self.pcs[f"take{i + 1}"], self.calls[i])
            )
        eq(all(self.button <= pc < self.end for pc in sites), True)
        eq(len(set(sites)), 3 * count)

    def reject_wrong_backend(self):
        # Keep the level constant. Test the observed RefCell borrow, with
        # only the predicted receiver sequence inverted.
        owners = self.owners
        self.owners = (0, 0, 0) if owners == (0, 1, 2) else (0, 1, 2)
        try:
            self.trial(b"level_2", {}, rotate=True)
        except AssertionError as err:
            eq(err.args, ((0, MASK),))
        else:
            raise AssertionError("wrong backend accepted")
        finally:
            self.owners = owners

    def run(self, negative):
        super().run(negative)
        if self.original:
            eq(tuple(self.calls[i] for i in range(3)), (0x3B2B5C, 0x3B2B84, 0x3B2BBA))
            eq(self.pcs["take3"], 0x3B2BA0)
        if self.inline:
            for self.guard in ("server", "client"):
                self.trial(b"level_2", {})
            self.guard = None
        if negative:
            self.reject_wrong_backend()
        print(
            self.variant,
            "7 key cases, 1 Rc-only rotation",
            "2 stale keys and 1 wrong backend rejected" if negative else "",
            "2 early exits" if self.inline else "",
        )
        print("  fields", " ".join(f"{k}={v:#x}" for k, v in self.pcs.items()))
        labels = dict(enumerate(ACTIONS))
        if self.inline:
            labels.update(
                {
                    0: "server-new",
                    2: "server-setup",
                    "start": "server-start",
                    "wait": "wait-for-players",
                }
            )
        print(
            "  sites",
            " ".join(f"{labels.get(k, k)}={v:#x}" for k, v in self.calls.items()),
        )
        print("  Rc owners during rotation", *self.owners)


def linux_checks(cfg):
    from linux_oracle import REF_DIR

    original = REF_DIR / "game/libgraphwarrust.so"
    LinuxProbe("original", linux_machine(original, True)).run(cfg.negative)
    for kind, libraries in (("player", cfg.player), ("video", cfg.video)):
        for path in libraries:
            m = linux_machine(path, False)
            direct = (
                method(m, "GraphwarBackend", "setup_level", optional=True) is not None
            )
            label = kind if direct else "inline/" + kind
            if not any(
                n.endswith("::CommandBusHost>::on_start_level") for _, n in m.symbols
            ):
                eq(direct, True)
                label = "dispatch/" + kind
            if cfg.dispatch:
                eq(label, "dispatch/" + kind)
            p = LinuxProbe(label, m)
            p.run(cfg.negative)
            if p.owners != (0, 1, 2):
                print("  DIFFERENT backend reuse under synthetic replacement")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--check", required=True, action="store_true")
    args.add_argument("--negative", action="store_true")
    args.add_argument(
        "--dispatch",
        action="store_true",
        help="require direct backend calls inside the player button dispatcher",
    )
    args.add_argument("--player", type=Path, action="append", default=[])
    args.add_argument("--video", type=Path, action="append", default=[])
    cfg = args.parse_args()
    if cfg.dispatch and not (cfg.player or cfg.video):
        args.error("--dispatch needs a player or video build")
    if not __debug__:
        args.error("run without -O, imported machines use assertions")
    linux_checks(cfg)
    for arch, vm in instances():
        p = Probe(arch, vm)
        p.run(cfg.negative)
        print(
            arch,
            "key",
            *(hex(x) for x in p.reads),
            "calls",
            *(hex(x) for x in p.calls),
            "7 key cases, 1 Rc-only rotation",
            "2 rejected" if cfg.negative else "",
        )


if __name__ == "__main__":
    main()
