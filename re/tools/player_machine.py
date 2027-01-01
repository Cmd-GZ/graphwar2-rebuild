"""Run Linux player and reference code with guest memory, TLS and libc services."""

import ctypes
import hashlib
from pathlib import Path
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
from player_transport_names import HANDLER, ROOM_CALLBACKS, TCP_HANDLER, unique_symbol, v0_names
from v2_task_d12_calls import LinuxElf, MiniEmu
from unicorn import UC_HOOK_CODE, UC_QUERY_TIMEOUT


def player_elf_machines(*groups):
    """Check each rebuilt Linux/Android library once, across all comparison roles."""
    from module_container_oracle import ANDROID

    seen = {SHA256, ANDROID}
    machines = {}
    for group in groups:
        for path in group:
            with path.open("rb") as src:
                header = src.read(20)
                _require(
                    header[:7] == b"\x7fELF\x02\x01\x01"
                    and header[16:20] in (b"\x03\0\x3e\0", b"\x03\0\xb7\0"),
                    f"expected an x86-64 or ARM64 ELF shared object: {path}",
                )
                digest = hashlib.sha256(header)
                for block in iter(lambda: src.read(1024 * 1024), b""):
                    digest.update(block)
            key = digest.hexdigest()
            _require(key not in seen, f"duplicate or original image in player arguments: {path}")
            seen.add(key)
            machines[path] = int.from_bytes(header[18:20], "little")
    return machines


def rustc_196(path):
    """Select the older ABI by producer, independently of the payload under test."""
    comments = subprocess.check_output(["readelf", "-p", ".comment", path], text=True)
    versions = {line.split("rustc version ", 1)[1] for line in comments.splitlines()
                if "rustc version " in line}
    _require(len(versions) == 1, ("missing or ambiguous rustc producer", versions))
    return versions == {"1.96.0 (ac68faa20 2026-05-25)"}


def module_getter(table, module, registry, client=None):
    """Identify the surviving get_module instance and its actual receiver."""
    types = (TCP_HANDLER, HANDLER) if module == TCP_HANDLER else (module,)
    suffixes = tuple(f"::get_module::<{path}>" for path in types)
    matches = {(pc, n) for pc, n in table.symbols if n.endswith(suffixes)}
    _require(len(matches) == 1, ("module getter", module, matches))
    pc, name = matches.pop()
    owner = name.rsplit("::get_module::", 1)[0]
    receivers = {
        "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>": registry + 24,
        "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>": client,
    }
    receiver = receivers.get(owner)
    _require(receiver, ("unexpected module getter", module, owner))
    return pc, receiver


def backend_process_entry(image):
    """Resolve the player frame, including the former two-callback instance."""
    direct = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::process"
    legacy = "gw2_rebuild::graphwar_backend::GraphwarBackend::process"
    previous = (
        direct + "::<<gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer>::process, "
        "<gw2_rebuild::graphwar_root_node::GraphwarRootNode>::pump_live_backend_frame::{closure#0}>"
    )
    entries = set()
    for pc, name in image.symbols:
        if name == legacy or name == direct or name.startswith(direct + "::<"):
            _require(name in (legacy, direct, previous), ("unknown backend callback", name))
            entries.add(pc)
    _require(len(entries) <= 1, ("ambiguous backend", entries))
    return next(iter(entries), None)


def client_process_entry(image):
    """Locate the direct client loop and its receiver on Linux x86-64."""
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
    return pc, client_process_receiver(image, pc)


def client_process_receiver(image, pc):
    """Identify the receiver of a resolved Linux client loop."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_OP_MEM, X86_OP_REG, X86_REG_RDI, X86_REG_RSI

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
                        return bases[mem.base]
        for reg in ins.regs_access()[1]:
            bases.pop(reg, None)
        if alias is not None:
            bases[dst.reg] = alias
    raise ValueError(("unrecognized client process() receiver", hex(pc)))


_TURN = "<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event"
_OLD_LAUNCH = _TURN + "::{closure#0}"
_WORKERS = (_TURN + "::{closure#2}", _OLD_LAUNCH + "::{closure#0}")
_THREADS = tuple(f"std::sys::backtrace::__rust_begin_short_backtrace::<{job}, ()>" for job in _WORKERS)


BOT_SPAWNS = ("std::thread::lifecycle::spawn_unchecked::", "<std::thread::builder::Builder>::spawn_unchecked::")


def bot_thread(table):
    sites = [(pc, name) for pc, name in table.symbols if name in _THREADS]
    _require(len(sites) == 1, ("worker backtrace entry", sites))
    return sites[0][0]


class BotLaunch:
    """Intercept the typed worker launch before the guest can create a thread.

    The lifecycle boundary passes a job on the stack. A non-inlined Builder
    and the earlier injectable launcher take the job in RDX.
    """

    def __init__(self, table):
        self.thread = bot_thread(table)
        self.direct = (self.thread, _THREADS[0]) in table.symbols
        if self.direct:
            self.turn = table.one(_TURN)
            self.end = min(pc for pc, _ in table.symbols if pc > self.turn)
            names = [f"{prefix}<{_WORKERS[0]}, ()>" for prefix in BOT_SPAWNS]
            launches = {(pc, name) for pc, name in table.symbols if name in names}
            _require(len(launches) == 1, ("typed worker launch", launches))
            self.entry, symbol = launches.pop()
            self.builder = symbol == names[1]
            if self.builder:
                path = getattr(table, "binary_file", None) or table.path
                self.no_name = (1 << 63) if rustc_196(path) else (1 << 64) - 1
        else:
            self.entry = table.one(_OLD_LAUNCH)
            self.turn = table.pick("::GraphwarComputerPlayerManager>::turn_with_worker")

    def job(self, vm, u):
        if not self.direct:
            return u.reg_read(DX)
        sp = u.reg_read(SP)
        ret = vm.rq(sp)
        _require(self.turn < ret < self.end, ("unexpected turn return", hex(ret)))
        op, displacement = struct.unpack("<Bi", vm.rd(ret - 5, 5))
        _require(op == 0xE8 and ret + displacement == self.entry, "worker call target")
        if self.builder:
            base, job = u.reg_read(SI), u.reg_read(DX)
            _require(base and job and not (base & 7 or job & 7) and
                     (job + 128 <= base or base + 48 <= job), "worker builder pointers")
            _require(vm.rq(base) == 0 and vm.rq(base + 16) == self.no_name and
                     vm.rd(base + 40, 1) == b"\0", "worker builder defaults")
            return job
        _require(u.reg_read(DX) == u.reg_read(R8) == u.reg_read(R9) == 0, "worker builder arguments")
        return vm.rq(sp + 8)


_BOT_BODY = "::GraphwarComputerPlayerManager>::computer_function_thread"


def worker_entry(image, suffix):
    """Locate a method or its Words instance. The worker may share the thread entry."""
    typed = suffix + "::<gw2_rebuild::graphwar_function_evolutionator::Words>"
    matches = {pc for pc, name in image.symbols if name.endswith((suffix, typed))}
    if not matches and suffix == _BOT_BODY:
        # BotResultSend verifies both search calls inside this exact closure.
        return bot_thread(image)
    _require(len(matches) == 1, ("worker entry", suffix, matches))
    return next(iter(matches))


BOT_POPULATION = "alloc::vec::Vec<gw2_rebuild::graphwar_function_evolutionator::FunctionResult>"


def _bot_mailbox_call(image, symbols, caller, wrapper, method):
    """Resolve the worker or Tick call, even if another payload shares its body."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64

    outer = f"<std::sync::mpmc::{wrapper}<{BOT_POPULATION}>>::{method}"
    channel = f"<std::sync::mpmc::list::Channel<{BOT_POPULATION}>>::{method}"
    targets = {
        (hex(pc), name == channel)
        for pc, name in symbols
        if name in (outer, channel)
    }
    end = min(pc for pc, _ in symbols if pc > caller)
    code = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(image.rd(caller, end - caller), caller)
    calls = [
        (pc, pc + size, int(arg, 16), direct)
        for pc, size, op, arg in code if op == "call"
        for target, direct in targets if arg == target
    ]
    _require(len(calls) == 1, (f"bot result {method} call", hex(caller), targets, calls))
    return calls[0]


def _verify_inline_worker(image, table, worker, send):
    """The inlined worker must still call new and both mode implementations before send."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

    ai = "::GraphwarFunctionEvolutionator>::"
    ctor = table.pick(ai + "new")
    searches = {worker_entry(table, ai + name) for name in ("calculate_functions", "calculate_functions_old")}
    calls = []
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    for ins in cs.disasm(image.rd(worker, send - worker), worker):
        if ins.mnemonic != "call":
            continue
        arg = ins.operands[0]
        if arg.type == X86_OP_IMM:
            calls.append(arg.imm)
        elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP and not arg.mem.index:
            calls.append(image.rq(ins.address + ins.size + arg.mem.disp))
        else:
            raise ValueError(("unexpected worker call", hex(ins.address)))
    _require(len(calls) == 3 and calls[0] == ctor and len(searches) == 2 and set(calls[1:]) == searches,
             ("inlined bot worker", hex(worker), calls, ctor, searches))


class BotResultSend:
    """Check the Linux worker's Sender::send or its inlined unbounded arm."""

    def __init__(self, image, symbols=None):
        table = image if symbols is None else symbols
        worker = worker_entry(table, _BOT_BODY)
        # The 1.96.0 and 1.99.1 guests choose different niches for the
        # returned Vec, the inactive receiver and the absent deadline.
        old = rustc_196(image.binary_file if symbols is None else symbols.path)
        self.deadline = 1_000_000_000 if old else 0xFFFFFFFF
        self.vec_niche = (1 << 63) if old else (1 << 64) - 1
        self.idle = 3 if old else (1 << 64) - 1
        self.call, self.after, self.entry, self.direct = _bot_mailbox_call(
            image, table.symbols, worker, "Sender", "send"
        )
        if any((worker, thread) in table.symbols for thread in _THREADS):
            _verify_inline_worker(image, table, worker, self.call)

    def check_args(self, image, u, channel):
        _require(image.rq(u.reg_read(SP)) == self.after, "bot send caller")
        if self.direct:
            _require(u.reg_read(SI) == channel, "bot list channel")
            _require(u.reg_read(R8) == self.deadline, "bot send deadline")
        else:
            _require(image.rd(u.reg_read(SI), 16) == struct.pack("<QQ", 1, channel), "bot list sender")

    def check_result(self, image, out, failed_vec=None):
        _require(image.uc.reg_read(AX) == out, "bot send result buffer")
        # Channel::send returns a tagged SendTimeoutError. Sender::send
        # narrows this to SendError, using the Vec capacity niche for Ok.
        if self.direct:
            _require(image.rq(out) == (2 if failed_vec is None else 1), "bot list send result")
            out += 8
        elif failed_vec is None:
            _require(image.rq(out) == self.vec_niche, "bot sender result")
        if failed_vec is not None:
            _require(image.rd(out, 24) == failed_vec, "SendError did not return the original Vec")

    def inject(self, image, sender, channel, arg, *, failed_vec=None):
        """Send a synthetic population using the worker's actual callee and ABI."""
        _require(image.rd(sender, 16) == struct.pack("<QQ", 1, channel), "bot list sender")
        out = image.alloc(32 if self.direct else 24)
        args = (channel, arg, 0, self.deadline) if self.direct else (sender, arg)
        image.invoke(self.entry, out, *args)
        self.check_result(image, out, failed_vec)


class BotResultPoll:
    """Find the unbounded bot mailbox call inside handle_tick on Linux x86-64."""

    def __init__(self, image, tick):
        self.call, self.after, _, self.direct = _bot_mailbox_call(
            image, image.symbols, tick, "Receiver", "try_recv"
        )

    def check_args(self, image, u, slot, channel):
        _require(image.rd(slot, 16) == struct.pack("<QQ", 1, channel), "bot list receiver")
        _require(u.reg_read(SI) == (channel if self.direct else slot), "bot try_recv argument")


def dispatch_names(symbol):
    """The old v0 request handler specialized its stream, the current player uses TcpStream directly."""
    if isinstance(symbol, tuple):
        return tuple(name for part in symbol for name in dispatch_names(part))
    arg = "::<std::net::tcp::TcpStream>"
    if symbol.endswith("::GraphwarRemoteEventHandler>::handle_client_remote_event" + arg):
        return (symbol, symbol.removesuffix(arg))
    return (symbol,)


class Machine(MiniEmu):
    HEAP_SIZE = 0x2000000
    FILL = 0xAA

    def __init__(self, path, *, reference=False, label="Linux player"):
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
        print("Linux reference" if reference else label, hashlib.sha256(image.data).hexdigest())
        self.symbols = symbols
        self.binary_file = path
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
        exact = v0_names(suffix)
        if exact:
            return unique_symbol(self.symbols, exact)[0]
        forms = dispatch_names(suffix)
        matches = {(p, n) for p, n in self.symbols if n.endswith(forms)}
        if len(forms) > (len(suffix) if isinstance(suffix, tuple) else 1):
            _require(len(matches) == 1, ("missing or mixed request symbols", sorted(matches)))
        pcs = {p for p, _ in matches}
        _require(len(pcs) == 1, ("ambiguous or missing symbol", suffix, sorted(pcs)))
        return pcs.pop()

    def room_update(self):
        """Resolve the native closure, or the out-of-line body in older rebuilds."""
        historical = (
            "::RoomInfoUpdate>::call_for::<std::net::tcp::TcpListener>",
            "::RoomInfoUpdate::call_for",
        )
        matches = {
            (p, n) for p, n in self.symbols if n in ROOM_CALLBACKS or n.endswith(historical)
        }
        _require(len(matches) == 1, ("room callback", matches))
        return matches.pop()[0]

    def sites(self, name):
        pcs = sorted({pc for pc, n in self.symbols if n == name})
        _require(pcs, ("missing symbol", name))
        return pcs

    def one(self, name):
        [pc] = self.sites(name)
        return pc

    def registered_module(self, module, client=None):
        """Borrow an existing module and release the probe's temporary Rc."""
        registry = self.rq(self.modules)
        get, receiver = module_getter(self, module, registry, client)
        _require(self.rq(registry + 16) == 0, "lookup borrow")
        rc = self.invoke(get, receiver)
        _require(self.rq(registry + 16) == 0, "lookup borrow leaked")
        _require(rc and self.rq(rc) == 2, ("lookup", module))
        self.wr(rc, struct.pack("<Q", 1))
        return rc + 24

    def base_guard_drop(self, method):
        """Find the actual guard destructor even if several types share one body."""
        from re import fullmatch

        from capstone import Cs, CS_ARCH_X86, CS_MODE_64

        end = min(pc for pc, _ in self.symbols if pc > method)
        targets = {
            pc
            for pc, name in self.symbols
            if "godot_cell::guards::InaccessibleGuard<gw2_rebuild::" in name
            and (
                name.endswith(" as core::ops::drop::Drop>::drop")
                or name.startswith("core::ptr::drop_glue::<")
                or fullmatch(r"core::ptr::drop_in_place::<godot_cell::guards::InaccessibleGuard<gw2_rebuild::\w+::\w+>>", name)
            )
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

    def invoke(self, pc, *args, timeout_us=30_000_000):
        # Enter after the SysV call instruction's return address has been pushed.
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
        self.wr(sp, struct.pack("<Q", self.RET_SENTINEL))
        self.uc.reg_write(SP, sp)
        _require(len(args) <= 6, "SysV register arguments only")
        for r, v in zip((DI, SI, DX, CX, R8, R9), args):
            self.uc.reg_write(r, v)
        self.uc.emu_start(pc, self.RET_SENTINEL, timeout=timeout_us)
        ip = self.uc.reg_read(IP)
        if ip != self.RET_SENTINEL:
            reason = "guest timed out" if self.uc.query(UC_QUERY_TIMEOUT) else "guest did not return"
            raise AssertionError((reason, hex(pc), hex(ip), timeout_us))
        return self.uc.reg_read(AX)

# Unstripped x86-64 releases built with rustc 1.80. Both use the older
# allocator symbol names. Keep these images separate from the .60 oracle.
LEGACY_LINUX = {
    48: ("4861825474275283641", "a15e0cdb4780c029c604216369beeedee619278fa8e7118b2322835bf5568d52"),
    50: ("4723880696326450501", "6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29"),
}


class ReleaseMachine(Machine):
    """Run a named Linux reference or an explicitly supplied player build."""

    def __init__(self, version, path=None):
        ref = Path(__file__).resolve().parents[2] / ".reference"
        self.legacy = version in LEGACY_LINUX
        self.original = version is not None
        _require(self.original == (path is None), "ambiguous or missing binary")
        if self.legacy:
            manifest, digest = LEGACY_LINUX[version]
            binary = ref / "steam/history/3066841" / manifest / "libgraphwarrust.so"
            _require(hashlib.sha256(binary.read_bytes()).hexdigest() == digest, ("wrong release", version))
            super().__init__(binary, label=f"Linux 2.0.{version}")
        elif version == 60:
            super().__init__(ref / "game/libgraphwarrust.so", reference=True)
        else:
            _require(version is None, ("unsupported release", version))
            super().__init__(path)

    def sites(self, name):
        return super().sites(name.removeprefix("__rustc::") if self.legacy else name)
