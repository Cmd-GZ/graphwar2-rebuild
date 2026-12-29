"""Run the unstripped Linux audio controller against a copied synthetic client."""

import argparse
import ctypes
import hashlib
import struct
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_XMM1 as X1

from audio_control_oracle import Audio, DI, SI, DX, RUN, X0
from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, _require
from player_machine import Machine

ORIGINAL = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
PREVIOUS = "186ddb093d88be0fa1ac870a6c3e26f2223ec3ac45ef459ccedfdef4eac9d870"  # b835bbe0, no codecs.


def options(doc, *, trace=False):
    if not __debug__:
        raise SystemExit("run without -O, upstream checks use assert")
    parser = argparse.ArgumentParser(description=doc)
    parser.add_argument("--check", action="store_true", required=True)
    builds = parser.add_mutually_exclusive_group()
    builds.add_argument("--player", type=Path, help="unstripped release player")
    builds.add_argument(
        "--previous", type=Path, help="require the known differences in the pre-change player"
    )
    if trace:
        parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    eq(hashlib.sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest(), ORIGINAL)
    if args.previous:
        eq(hashlib.sha256(args.previous.read_bytes()).hexdigest(), PREVIOUS)
    return args


def eq(got, want):
    _require(got == want, (got, want))


def word(m, p, x):
    m.wr(p, struct.pack("<Q", x))


def node_arg(machine, uc, *, builder=False):
    # Gd<Node> converted to an owned argument: tag, pointer, instance ID.
    out = uc.reg_read(DI)
    handle = machine.rd(uc.reg_read(DX if builder else SI), 16)
    machine.wr(out, bytes(8) + handle)
    if builder:
        machine.wr(out + 24, struct.pack("<QIB", uc.reg_read(SI), 0, 0))
    return out


class AudioMachine(Machine):
    def __init__(self, original, library):
        super().__init__(library)
        # Only the synthetic game state crosses over. Both images run their own
        # process, active-function query and collection code.
        base = 0x50000000
        n = (original.heap_ptr - base + 4095) & ~4095
        self.uc.mem_map(base, n)
        self.wr(base, original.rd(base, n))
        for name in ("owner", "scene", "pcm", "loader", "client", "queue", "fm", "tick", "next_player"):
            setattr(self, name, getattr(original, name))
        # The empty map must not point to the original's read-only sentinel.
        sentinel = self.alloc(16)
        self.wr(sentinel, b"\xff" * 16)
        word(self, self.scene + 40, sentinel)
        self.bind_audio()

    def bind_audio(self):
        for pc in {
            p for p, name in self.symbols if "::RawGd<" in name and name.endswith(">>::check_rtti")
        }:
            self.hook(pc, lambda _: 0)
        self.bind("::get_module::<", "::GraphwarFunctionManager>", lambda _: self.clone(self.fm - 24))
        self.bind("::get_module::<", "::GraphwarTickHandler>", lambda _: self.clone(self.tick - 24))
        # Some optimized builds inline the player-to-node upcast.
        cast = "::AudioStreamPlayer> as godot_core::meta::args::as_arg::AsArg<"
        if any(cast in name and name.endswith(">::into_arg") for _, name in self.symbols):
            self.bind(cast, ">::into_arg", lambda u: node_arg(self, u))
        else:
            self.bind(
                "::ExAddChild>::new::<",
                "::AudioStreamPlayer>>",
                lambda u: node_arg(self, u, builder=True),
            )
        self.bind("::AudioStreamGenerator as ", "::__godot_default", lambda u: Audio.handle(self, u))
        self.on_mp3 = lambda player, stream: None
        self.bind_streams()

    def running_clock(self, process):
        # At RcInner<RefCell<GraphwarTickHandler>> + 0x40, rustc 1.96 and
        # 1.99 test different nanosecond sentinels for an unfrozen clock.
        end = min(pc for pc, _ in self.symbols if pc > process)
        code = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(self.rd(process, end - process), process)
        # The old player also compares a stack-local tag at rsp+0x40.
        # Require the RefCell borrow guard on the same owner as the clock.
        seq = [(op, arg) for _, _, op, arg in code if op != "mov"]
        matches = []
        for (cmp, owner), (branch, _), (op, tag) in zip(seq, seq[1:], seq[2:]):
            if cmp != "cmp" or branch != "jae" or op != "cmp":
                continue
            if not tag.startswith("dword ptr [") or " + 0x40], " not in tag:
                continue
            reg = tag.split("[", 1)[1].split(" ", 1)[0]
            if reg != "rsp" and owner.startswith(f"qword ptr [{reg} + 0x10], "):
                matches.append(int(tag.rsplit(", ", 1)[1], 0) & 0xFFFFFFFF)
        (value,) = matches
        eq(value in (RUN, 0xFFFFFFFF), True)
        return value

    def bind_streams(self):
        """Observe set_stream either at its wrapper or at its typed ptrcall."""

        def emit(kind, player, handle):
            if kind == "AudioStreamMp3":
                self.on_mp3(player, handle)
            else:
                eq((kind, handle), ("AudioStreamGenerator", 44))

        setters = "::AudioStreamPlayer>::set_stream::<"
        inlined = []
        for kind in ("AudioStreamGenerator", "AudioStreamMp3"):
            suffix = f"::{kind}>>"
            if any(setters in n and n.endswith(suffix) for _, n in self.symbols):
                self.bind(
                    setters,
                    suffix,
                    lambda u, k=kind: emit(k, self.rq(u.reg_read(DI)), self.rq(u.reg_read(SI))),
                )
            else:
                inlined.append(kind)
        if not inlined:
            return

        # Preserve the wrapper's player and stream arguments through CowArg.
        pending = []
        layout = linux_player_layout(self, self.binary_file)
        self.wr(layout.binding + layout.live, b"\1")
        scene = layout.table("scene")
        if layout.mode == "lazy":
            # Serve an occupied cache entry for AudioStreamPlayer.set_stream only.
            word(self, scene, 1)
            word(self, scene + 8, 0)
            method = self.alloc(8)
            word(self, method, 0)

            def hit(u):
                out, cache, key = (u.reg_read(reg) for reg in (DI, SI, DX))
                eq(len(pending), 1)
                eq(self.rq(method), 0)
                eq(cache, scene + 0x50)
                eq(self.rq(scene + 8), (1 << 64) - 1)
                cls, nc, fn, nf, signature = struct.unpack("<5Q", self.rd(key, 40))
                eq((nc, nf, signature), (17, 10, 0x83C5A37D))
                eq((self.rd(cls, nc), self.rd(fn, nf)), (b"AudioStreamPlayer", b"set_stream"))
                word(self, method, 0x5E75)
                self.wr(out, struct.pack("<QQ", 0, method + 8))
                return out

            sites = {
                pc for pc, name in self.symbols
                if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
            }
            _require(sites, "scene method lookup")
            for pc in sites:
                self.hook(pc, hit)
        else:
            table = self.alloc(0x11410)
            word(self, layout.eager_ptr_slot("scene"), table)
            word(self, table + 0x8F70, 0x5E75)
        self.hook(self.pick("single_threaded::BindingStorage>::ensure_main_thread"), lambda _: 0)
        self.bind("::AudioStreamPlayer>", "::__validated_obj", lambda u: self.rq(u.reg_read(DI)))

        def convert(u, kind):
            out = u.reg_read(DI)
            handle = self.rd(u.reg_read(SI), 16)
            eq(pending, [])
            pending.append((kind, handle))
            self.wr(out, struct.pack("<Q", 1) + handle)
            return out

        def send(u):
            arg, ctx = u.reg_read(DI), u.reg_read(SI)
            call, slot, receiver = struct.unpack("<3Q", self.rd(ctx, 24))
            if layout.mode == "lazy":
                eq(self.rq(scene + 8), 0)
                eq(self.rq(method), 0x5E75)
                word(self, method, 0)
            eq(self.rq(slot), 0x5E75)
            for offset, label in ((8, b"AudioStreamPlayer"), (24, b"set_stream")):
                address, n = struct.unpack("<2Q", self.rd(call + offset, 16))
                eq(n, len(label))
                eq(self.rd(address, n), label)
            kind, handle = pending.pop()
            eq(self.rd(arg, 24), struct.pack("<Q", 1) + handle)
            emit(kind, self.rq(receiver), self.rq(arg + 8))

        for kind in inlined:
            self.bind(
                f"::{kind}> as godot_core::meta::args::as_arg::AsArg<",
                ">::into_arg",
                lambda u, k=kind: convert(u, k),
            )
        self.bind(
            "::AudioStream>>>,) as godot_core::meta::param_tuple::OutParamTuple>::with_type_pointers",
            ", ()>",
            send,
        )

    def one_audio(self, fragment, suffix):
        hits = {pc for pc, name in self.symbols if fragment in name and name.endswith(suffix)}
        _require(len(hits) == 1, (fragment, suffix, sorted(hits)))
        return hits.pop()

    def hook(self, pc, fn):
        _require(pc not in self.hooks, hex(pc))
        self.hooks[pc] = fn
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def bind(self, fragment, suffix, fn):
        self.hook(self.one_audio(fragment, suffix), fn)

    def clone(self, p):
        word(self, p, self.rq(p) + 1)
        return p

    def host(self, u, name):
        if name not in ("expf", "truncf", "fmodf"):
            return super().host(u, name)
        f = getattr(self.libm, name)
        regs = (X0, X1) if name == "fmodf" else (X0,)
        f.argtypes = [ctypes.c_float] * len(regs)
        f.restype = ctypes.c_float
        args = [struct.unpack("<f", struct.pack("<I", u.reg_read(reg) & 0xFFFFFFFF))[0] for reg in regs]
        u.reg_write(X0, struct.unpack("<I", struct.pack("<f", f(*args)))[0])
        return None
