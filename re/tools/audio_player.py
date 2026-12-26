"""Run the unstripped Linux audio controller against a copied synthetic client."""

import argparse
import ctypes
import hashlib
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_XMM1 as X1

from audio_control_oracle import Audio, DI, SI, DX, X0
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
        self.bind("::AudioStreamPlayer>::set_stream::<", "::AudioStreamGenerator>>", lambda _: 0)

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
