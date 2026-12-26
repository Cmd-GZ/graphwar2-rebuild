"""Run Linux player and reference code with guest memory, TLS and libc services."""

import ctypes
import hashlib
import struct
import subprocess

from unicorn.x86_const import (
    UC_X86_REG_RSI as SI,
    UC_X86_REG_R8 as R8,
    UC_X86_REG_R9 as R9,
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RDX as DX,
    UC_X86_REG_RCX as CX,
    UC_X86_REG_RIP as IP,
    UC_X86_REG_RSP as SP,
    UC_X86_REG_XMM0 as XMM0,
)
from eval_oracle import linux_math_symbol
from linux_oracle import SHA256, _require
from owner_drop_oracle import player_image
from v2_task_d12_calls import LinuxElf, MiniEmu
from unicorn import UC_HOOK_CODE


def client_process_entry(image):
    """Locate the direct client loop and its receiver on Linux x86-64."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_OP_MEM, X86_OP_REG, X86_REG_RDI, X86_REG_RSI

    direct = {pc for pc, n in image.symbols if n.endswith("::GraphwarGameClient>::process")}
    if not direct:
        direct = {
            pc
            for pc, n in image.symbols
            if "::GraphwarGameClient>::process_with::<" in n
            and "GraphwarGameClient>::process_events" in n
            and n.endswith(">")
        }
    _require(len(direct) == 1, ("no unique direct process() symbol", direct))
    [pc] = direct
    # Both builds load client.modules (+64) in the entry block. An earlier
    # FrameTicks return shifted the receiver to RSI. Reject unknown layouts.
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    bases = {X86_REG_RDI: DI, X86_REG_RSI: SI}
    for ins in cs.disasm(image.rd(pc, 64), pc):
        if ins.mnemonic.startswith(("j", "call", "ret")):
            break
        alias = None
        if ins.mnemonic == "mov" and len(ins.operands) == 2:
            dst, src = ins.operands
            if dst.type == X86_OP_REG and dst.size == 8:
                if src.type == X86_OP_REG:
                    alias = bases.get(src.reg)
                elif src.type == X86_OP_MEM:
                    mem = src.mem
                    if mem.disp == 64 and not mem.index and mem.base in bases:
                        return pc, bases[mem.base]
        for reg in ins.regs_access()[1]:
            bases.pop(reg, None)
        if alias is not None:
            bases[dst.reg] = alias
    raise ValueError(("unrecognized client process() receiver", hex(pc)))


def worker_entry(image, suffix):
    """Accept the earlier callback or the native-width Words instance, never both."""
    typed = suffix + "::<gw2_rebuild::graphwar_function_evolutionator::Words>"
    matches = {pc for pc, name in image.symbols if name.endswith((suffix, typed))}
    _require(len(matches) == 1, ("worker entry", suffix, matches))
    return next(iter(matches))


BOT_POPULATION = "alloc::vec::Vec<gw2_rebuild::graphwar_function_evolutionator::FunctionResult>"
BOT_SEND = f"<std::sync::mpmc::Sender<{BOT_POPULATION}>>::send"


class BotResultPoll:
    """Find the unbounded bot mailbox call inside handle_tick on Linux x86-64."""

    def __init__(self, image, tick):
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64

        # With Receiver::try_recv inlined, the unbounded arm calls list::Channel
        # directly. Other payloads can share that body, so trace the call site.
        receiver = f"<std::sync::mpmc::Receiver<{BOT_POPULATION}>>::try_recv"
        channel = f"<std::sync::mpmc::list::Channel<{BOT_POPULATION}>>::try_recv"
        targets = {
            (hex(pc), name == channel)
            for pc, name in image.symbols
            if name in (receiver, channel)
        }
        end = min(pc for pc, _ in image.symbols if pc > tick)
        code = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(image.rd(tick, end - tick), tick)
        calls = [
            (pc, pc + size, direct)
            for pc, size, op, arg in code if op == "call"
            for target, direct in targets if arg == target
        ]
        _require(len(calls) == 1, ("bot result try_recv call", hex(tick), targets, calls))
        self.call, self.after, self.direct = calls[0]

    def check_args(self, image, u, slot, channel):
        _require(image.rd(slot, 16) == struct.pack("<QQ", 1, channel), "bot list receiver")
        _require(u.reg_read(SI) == (channel if self.direct else slot), "bot try_recv argument")


class Machine(MiniEmu):
    HEAP_SIZE = 0x2000000
    FILL = 0xAA

    def __init__(self, path, *, reference=False):
        if reference:
            image = LinuxElf(path)
            _require(hashlib.sha256(image.data).hexdigest() == SHA256, "unexpected Linux reference")
            symbols = [
                (0x528060 + 16 * i, "__rustc::__rust_" + name)
                for i, name in enumerate(("alloc", "dealloc", "realloc", "alloc_zeroed"))
            ]
        else:
            image, symbols = player_image(path)
        super().__init__(image, dispatch_all=False)
        print("Linux reference" if reference else "Linux player", hashlib.sha256(image.data).hexdigest())
        self.symbols = symbols
        self.relative_slots = image.rel
        one = self.one
        self.blocks = {}
        self.frees = []

        def new(n, align):
            _require(0 < n <= self.HEAP_SIZE and align > 0 and align & (align - 1) == 0, (n, align))
            ptr = self.alloc(n, max(16, align))
            self.blocks[ptr] = (n, align)
            self.wr(ptr, bytes([self.FILL]) * n)
            return ptr

        def discard(ptr, n, align):
            _require(
                self.blocks.get(ptr) == (n, align),
                (
                    "deallocation layout",
                    hex(ptr),
                    hex(n),
                    align,
                    hex(self.rq(self.uc.reg_read(SP))),
                    self.blocks.get(ptr),
                ),
            )
            del self.blocks[ptr]
            self.frees.append(ptr)
            return 0

        def realloc(a, n, align, size):
            b = new(size, align)
            self.wr(b, self.rd(a, min(n, size)))
            discard(a, n, align)
            return b

        self.hooks[one("__rustc::__rust_alloc")] = lambda u: new(u.reg_read(DI), u.reg_read(SI))
        self.hooks[one("__rustc::__rust_dealloc")] = lambda u: discard(
            u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)
        )
        self.hooks[one("__rustc::__rust_realloc")] = lambda u: realloc(
            *(u.reg_read(r) for r in (DI, SI, DX, CX))
        )

        def zero(u):
            n, align = u.reg_read(DI), u.reg_read(SI)
            p = new(n, align)
            self.wr(p, bytes(n))
            return p

        self.hooks[one("__rustc::__rust_alloc_zeroed")] = zero
        self.new = new
        self.discard = discard
        self.tls = self.alloc(65536)
        self.libm = ctypes.CDLL("libm.so.6")
        self.rounding = {name: linux_math_symbol(self.libm, name) for name in ("floor", "ceil")}
        for line in subprocess.check_output(["readelf", "-rW", path], text=True).splitlines():
            cols = line.split()
            if len(cols) < 5 or cols[2] not in ("R_X86_64_JUMP_SLOT", "R_X86_64_GLOB_DAT"):
                continue
            name = cols[4].split("@")[0]
            addr = self.alloc(16)
            self.wr(addr, b"\xc3")
            self.wr(int(cols[0], 16), struct.pack("<Q", addr))
            self.hooks[addr] = lambda u, name=name: self.host(u, name)

        # Dispatch at the allocator and import stubs only. A global Python
        # instruction hook would also intercept the entire numerical solver.
        for pc in self.hooks:
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def pick(self, suffix):
        pcs = {p for p, n in self.symbols if n.endswith(suffix)}
        _require(len(pcs) == 1, ("ambiguous or missing symbol", suffix, sorted(pcs)))
        return pcs.pop()

    def sites(self, name):
        pcs = sorted({pc for pc, n in self.symbols if n == name})
        _require(pcs, ("missing symbol", name))
        return pcs

    def one(self, name):
        [pc] = self.sites(name)
        return pc

    def base_guard_drop(self, method):
        """Find the actual guard destructor even if several types share one body."""
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64

        end = min(pc for pc, _ in self.symbols if pc > method)
        targets = {
            pc
            for pc, name in self.symbols
            if "godot_cell::guards::InaccessibleGuard<gw2_rebuild::" in name
            and (name.endswith(" as core::ops::drop::Drop>::drop") or name.startswith("core::ptr::drop_glue::<"))
        }
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        hits = {
            int(arg, 16)
            for _, _, op, arg in cs.disasm_lite(self.rd(method, end - method), method)
            if op == "call" and arg.startswith("0x") and int(arg, 16) in targets
        }
        _require(len(hits) == 1, ("guard drop", hex(method), hits))
        return hits.pop()

    def host(self, u, name):
        a, b, n = (u.reg_read(r) for r in (DI, SI, DX))
        if name in ("memcpy", "memmove"):
            self.wr(a, self.rd(b, n))
            return a
        if name in ("bcmp", "memcmp"):
            x, y = self.rd(a, n), self.rd(b, n)
            return (x > y) - (x < y)
        if name == "memset":
            self.wr(a, bytes([b & 255]) * n)
            return a
        if name in self.rounding:
            bits = u.reg_read(XMM0) & ((1 << 64) - 1)
            (value,) = struct.unpack("<d", struct.pack("<Q", bits))
            result = self.rounding[name](value)
            u.reg_write(XMM0, struct.unpack("<Q", struct.pack("<d", result))[0])
            return None
        if name == "__tls_get_addr":
            offset = self.rq(a + 8)
            _require(offset < 65536, ("TLS", offset))
            return self.tls + offset
        if name == "getrandom":
            _require(b <= 256, ("entropy", b))
            self.wr(a, bytes(range(b)))
            return b
        raise ValueError((name, hex(self.rq(u.reg_read(SP)))))

    def wr(self, a, b):
        if b:
            self.uc.mem_write(a, b)

    def rd(self, a, n):
        return bytes(self.uc.mem_read(a, n))

    def rq(self, a):
        return struct.unpack("<Q", self.rd(a, 8))[0]

    def u32(self, a):
        return struct.unpack("<I", self.rd(a, 4))[0]

    def invoke(self, pc, *args):
        # Enter after the SysV call instruction's return address has been pushed.
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
        self.wr(sp, struct.pack("<Q", self.RET_SENTINEL))
        self.uc.reg_write(SP, sp)
        _require(len(args) <= 6, "SysV register arguments only")
        for r, v in zip((DI, SI, DX, CX, R8, R9), args):
            self.uc.reg_write(r, v)
        self.uc.emu_start(pc, self.RET_SENTINEL, timeout=30_000_000)
        _require(self.uc.reg_read(IP) == self.RET_SENTINEL, ("guest did not return", hex(pc)))
        return self.uc.reg_read(AX)
