#!/usr/bin/env python3
"""Bounded work and stop-flag controls for the supplied Linux engine.

Use only arithmetic and branch slices, with a zero-filled synthetic generator.
Never invoke the executable, thread API or driver. For high steps skip the
middle subtracts by quotient arithmetic. Counts describe control flow, not PCM.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack, unpack_from
import subprocess
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn import x86_const as r
from godot_audio_step import BASE, SHA, UNIT, HIGH, START, bits, check

DRIVER, SERVER, PLAYBACK, GEN = 0x100000, 0x101000, 0x102000, 0x103000
STACK, OUT = 0x106000, 0x107000
RESIDUE = 0x1C2000
SP, IP = r.UC_X86_REG_RSP, r.UC_X86_REG_RIP
AX, BX, DI = r.UC_X86_REG_RAX, r.UC_X86_REG_RBX, r.UC_X86_REG_RDI
R13, R14, R15 = r.UC_X86_REG_R13, r.UC_X86_REG_R14, r.UC_X86_REG_R15


def word(u, addr):
    return unpack("<Q", u.mem_read(addr, 8))[0]


def until(u, start, end, n):
    u.emu_start(start, end, count=n)
    check(u.reg_read(IP) == end, ("bound", hex(start), hex(u.reg_read(IP))))


def machine(image):
    u = Uc(UC_ARCH_X86, UC_MODE_64)
    for page in (
        0x3AF3000,
        0x3AF4000,
        0x3AFB000,
        0x3B05000,
        0x3B19000,
        0x3B23000,
        0x3B85000,
        0x3B93000,
        0x581F000,
        0x5849000,
        0x5966000,
        0x8196000,
        0x819C000,
        0x86D0000,
    ):
        u.mem_map(page, 4096)
        u.mem_write(page, image[page - BASE : page - BASE + 4096])
    u.mem_map(DRIVER, 0x9000)
    u.reg_write(SP, STACK)
    u.reg_write(r.UC_X86_REG_MXCSR, 0x1F80)
    u.mem_write(PLAYBACK, pack("<Q", 0x81962A8))
    check(
        word(u, 0x8196448) == 0x3AF3E50
        and word(u, 0x8196470) == 0x3B93B50
        and word(u, 0x8196478) == 0x3B93CF0,
        "methods",
    )
    u.mem_write(PLAYBACK + 0x5B8, pack("<I4xQ", 0xFFFFFFFF, RESIDUE))
    u.mem_write(PLAYBACK + 0x5D8, pack("<I4xQIII", 2048, 0, 0, 0, 2047))
    u.mem_write(PLAYBACK + 0x608, pack("<Q", GEN))
    u.mem_write(GEN + 0x248, pack("<If", 2, 16000.0))
    return u


def gate(u, stop):
    """Exercise the before/after cancellation gates separately from mixing."""
    for entry in (0x3B0509E, 0x3B051A3):
        u.reg_write(BX, DRIVER)
        until(u, entry, 0x3B051B2 if stop else 0x3B050AD, 4)


def call_edges(path, image):
    """Pin the observed stop-to-join path and two calls on the audio stack."""
    for at, dest in (
        (0x3AFBE7A, 0x4415980),
        (0x44159A9, 0x52E6F10),
        (0x52E6F22, 0x409280),
        (0x3B05152, 0x4D98FB0),
        (0x4D993D0, 0x3B19590),
    ):
        op, rel = unpack_from("<Bi", image, at - BASE)
        check(op == 0xE8 and at + 5 + rel == dest, ("call", hex(at)))
    op, rel = unpack_from("<2si", image, 0x409280 - BASE)
    check(op == bytes.fromhex("ff25") and 0x409286 + rel == 0x8F8A928, "join stub")
    reloc = subprocess.check_output(["readelf", "-Wr", path.resolve()], text=True)
    slots = [
        int(row[0], 16)
        for row in map(str.split, reloc.splitlines())
        if len(row) >= 5
        and row[2] == "R_X86_64_JUMP_SLOT"
        and row[4].split("@")[0] == "pthread_join"
    ]
    check(slots == [0x8F8A928], "join import")


def check_driver(image):
    u = machine(image)
    u.mem_write(DRIVER + 0x40, pack("<Q", 1))
    u.mem_write(DRIVER + 0x92, b"\1")
    u.reg_write(DI, DRIVER)
    gate(u, False)
    until(u, 0x3AFBE30, 0x3AFBE7A, 11)
    check(
        u.reg_read(DI) == DRIVER + 0x40 and u.mem_read(DRIVER + 0x91, 1) == b"\1",
        "stop before join",
    )
    gate(u, True)

    u.reg_write(BX, SERVER)
    until(u, 0x3B8574E, 0x3B85758, 2)
    u.reg_write(R15, SERVER)
    until(u, 0x3B19766, 0x3B1976D, 2)
    check(u.reg_read(r.UC_X86_REG_EDX) == 512, "configured frames")
    print(
        "Stop flag: two loop gates each accepted before stop and exited after. Init/default n=512."
    )


def mix(image, rate, step, active, frames, *, fast, start=RESIDUE):
    check(0 <= start < UNIT, "initial phase")
    u = machine(image)
    u.mem_write(PLAYBACK + 0x5C0, pack("<Q", start))
    u.mem_write(PLAYBACK + 0x5FC, bytes([active]))
    u.reg_write(R15, PLAYBACK)
    u.reg_write(R13, frames)
    u.reg_write(BX, bits(44100))
    u.reg_write(DI, PLAYBACK)
    u.reg_write(r.UC_X86_REG_XMM6, bits(1))
    u.mem_write(GEN + 0x24C, pack("<f", rate))
    u.mem_write(STACK, pack("<Qf4xf", OUT, 1.0, 1.0))
    # A stop signalled during the first output frame cannot change this slice.
    at = [0] * frames
    direct = [0] * frames
    done = []
    sampled = []
    returns = []
    initial = []

    def callback(u, pc, _size, _):
        if pc == START:
            initial.append(u.reg_read(r.UC_X86_REG_XMM0) & 0xFFFFFFFF)
            return
        i = u.reg_read(R14)
        check(
            word(u, STACK + 16) == step
            and (pc in (0x3B93C9D, 0x3B93CA2) or u.reg_read(R15) == PLAYBACK),
            "stable step",
        )
        if pc == 0x3AF3F30:
            check(i == len(done) and word(u, PLAYBACK + 0x5C0) < UNIT, "frame start")
            if i == 0:
                u.mem_write(DRIVER + 0x91, b"\1")
                u.mem_write(GEN + 0x24C, pack("<f", 16000.0))
        elif pc == 0x3AF4038:
            pos = word(u, PLAYBACK + 0x5C0)
            check(pos >= UNIT, "refill guard")
            rounds = pos // UNIT
            if fast and direct[i] == 1 and rounds > 2:
                # Execute first and last two calls. The quotient accounts for
                # untouched middle calls, only for the offset and loop count.
                skip = rounds - 2
                u.mem_write(PLAYBACK + 0x5C0, pack("<Q", pos - skip * UNIT))
                at[i] += skip
            at[i] += 1
            direct[i] += 1
        elif pc == 0x3AF406C:
            check(u.reg_read(AX) == (128 if active else 0), "refill return")
        elif pc == 0x3B93C9D:
            check(u.reg_read(DI) == GEN, "generator rate")
            sampled.append(i)
        elif pc == 0x3B93CA2:
            check(
                u.reg_read(r.UC_X86_REG_XMM0) & 0xFFFFFFFF == bits(16000), "fresh rate"
            )
            returns.append(i)
        elif pc == 0x3AF4097:
            pos = word(u, PLAYBACK + 0x5C0)
            total = start + step * (i + 1)
            check(
                i == len(done) and pos == total % UNIT and sum(at) == total // UNIT,
                ("progress", i, at[i], pos),
            )
            done.append(pos)

    for pc in (START, 0x3AF3F30, 0x3AF4038, 0x3AF406C, 0x3B93C9D, 0x3B93CA2, 0x3AF4097):
        u.hook_add(UC_HOOK_CODE, callback, begin=pc, end=pc)
    until(u, 0x3AF3EB6, 0x3AF40C0, 2000000)
    check(initial == [bits(rate)] and sampled == returns, "rate reads")
    check(len(done) == frames and len(sampled) == active * sum(direct), "fixture")
    check(word(u, STACK + 8) == frames, "N")
    if not fast:
        check(direct == at, "no skipping")
    gate(u, True)
    return sum(at), sum(direct), done[-1]


def residue_controls(image):
    """Pass only phase between synthetic blocks, never a playback identity."""
    for active in (0, 1):
        pos = rounds = 0
        for block in range(1, 17):
            n, calls, pos = mix(image, 16000, 23777, active, 512, fast=False, start=pos)
            rounds += calls
            check(
                n == calls and divmod(block * 512 * 23777, UNIT) == (rounds, pos),
                "16 kHz block phase",
            )
            check((pos == RESIDUE) == (block == 16), "first matching block")
        check(rounds == 23, "16 kHz total")
        for word, expected, end in (
            (0x451767C3, 3599, RESIDUE - 512),
            (0x451767C4, 3600, RESIDUE),
            (0x451767C5, 3600, RESIDUE),
        ):
            rate = unpack("<f", pack("<I", word))[0]
            got = mix(image, rate, expected, active, 512, fast=False, start=0)
            check(got == (0, 0, end), ("different one-block rate", word, got))
        for rate, step, n in ((0, 0, 0), (44100, 65536, 4)):
            got = mix(image, rate, step, active, 512, fast=False, start=pos)
            check(got == (n, n, RESIDUE), "phase-preserving block")
    print(
        "Phase from zero: 16 x 512 at 16000 Hz or one block at either "
        "0x451767c4 or 0x451767c5. Lower neighbor 0x451767c3 differs."
    )


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--godot", required=True, type=Path)
    p.add_argument("--check", action="store_true", required=True)
    a = p.parse_args()
    image = a.godot.read_bytes()
    check(sha256(image).hexdigest() == SHA, "engine SHA")
    call_edges(a.godot, image)
    check_driver(image)
    residue_controls(image)
    direct = 0
    for active in (0, 1):
        for n in (1, 2, 512):
            for f in (1, 2, 3, 7, 19):
                args = (44100 * 128 * f, UNIT * f, active, n)
                b = mix(image, *args, fast=True)
                check(b == (f * n, min(3, f) * n, RESIDUE), "reduced count")
                if n < 512 or f < 4:
                    m = mix(image, *args, fast=False)
                    check(m == (f * n, f * n, RESIDUE), "direct count")
                    direct += 1
        for rate, step in [
            (0, 0),
            (16000, 23777),
            (44100, 65536),
            (44100 * 2**47, HIGH),
            (float("nan"), HIGH),
        ]:
            got = mix(image, rate, step, active, 512, fast=step == HIGH)
            print(active, rate, hex(step), "model/direct/residue", got)
            if step < HIGH:
                expected, residue = divmod(RESIDUE + 512 * step, UNIT)
                check(got == (expected, expected, residue), "finite controls")
            else:
                check(got == (512 * (1 << 40), 512 * 3, RESIDUE), "high")
    check(direct == 26, "controls")
    print("10 step controls, 30 count checks including 26 direct comparisons.")


if __name__ == "__main__":
    main()
