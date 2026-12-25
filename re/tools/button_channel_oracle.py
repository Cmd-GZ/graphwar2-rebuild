#!/usr/bin/env python3
"""Ordinary ready() button callback, with and without a live local receiver.

Execute the original Linux 2.0.60 channel setup, last receiver drop and send
in Unicorn. Stop at unwrap_failed, before Rust unwinding or process abort.
Compile the corresponding rebuild closure in a minimal local Rust harness.
"""
import argparse
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_R12, UC_X86_REG_R8, UC_X86_REG_RDI, UC_X86_REG_RDX,
    UC_X86_REG_RIP, UC_X86_REG_RSI, UC_X86_REG_RSP,
)

from v2_task_d12_calls import LinuxElf, MiniEmu, REPO_ROOT, check

UNWRAP = 0x925430
LOCATION = ("src/graphwar_root_node.rs", 1338, 35)
COMMANDS = ("fire", "发射", "")


def original(elf: LinuxElf) -> None:
    m = MiniEmu(elf)
    u = m.uc
    reg = u.reg_read
    sp = m.STACK_BASE + 0x10000
    check(elf.rel[0x9BA678] == UNWRAP, "unexpected unwrap_failed GOT target")
    check(0x403550 in elf.callees_of(0x3A2E10), "ready receiver drop missing")

    def word(p):
        return struct.unpack("<Q", u.mem_read(p, 8))[0]

    def put(p, value):
        u.mem_write(p, struct.pack("<Q", value))

    def string(p):
        length = word(p + 16)
        check(length <= word(p) and length < 128, "unexpected channel payload")
        return bytes(u.mem_read(word(p + 8), length)) if length else b""

    def alloc(_):
        return m.alloc(reg(UC_X86_REG_RDI), reg(UC_X86_REG_RSI))

    def memcpy(_):
        dst, length = reg(UC_X86_REG_RDI), reg(UC_X86_REG_RDX)
        if length:
            u.mem_write(dst, bytes(u.mem_read(reg(UC_X86_REG_RSI), length)))
        return dst

    # Only allocation (fresh zeroed bump heap), the allocator shim and
    # memcpy are substituted. No channel calls or Result branches are mocked.
    m.hooks[0x5280A0] = lambda _: None
    m.hooks[0x528060] = m.hooks[elf.rel[0x9BACD0]] = alloc
    put(0x9BA638, m.RET_SENTINEL + 8)
    m.hooks[m.RET_SENTINEL + 8] = memcpy
    trace = []

    def observe(uc, pc, *_):
        trace.append(pc)
        if pc == UNWRAP:
            uc.emu_stop()

    for pc in (0x3B6E9F, 0x3A56DE, 0x3F3890, 0x3A572A, UNWRAP):
        u.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)

    def run(once, closed, msg):
        # Start at mpsc::channel(), with no previous button_rx and no
        # preceding Godot object to release. Stop once the box is installed.
        root = m.alloc(0x300)
        u.reg_write(UC_X86_REG_RSP, sp)
        u.reg_write(UC_X86_REG_R12, root)
        rx = root + 0x90
        put(rx, 3)
        u.mem_write(sp + 0x1F, b"\1")
        u.emu_start(0x3A3584, 0x3A3745, count=10_000)
        check(reg(UC_X86_REG_RIP) == 0x3A3745, "ready setup did not finish")
        tx, vt = word(sp + 0x130), word(sp + 0x138)
        data = word(tx + 8)
        check(word(rx + 8) == data and word(data + 0x188) == 1, "channel pair")
        check((vt, word(vt + 24), word(vt + 32)) == (0x951360, 0x3B6E90, 0x3A5660),
              "button callback vtable")
        if closed:
            m.call(0x403550, (rx,))
        check(word(data + 0x188) == 1 - closed and word(data + 0x80) == closed,
              "receiver count / closed bit")

        buf = m.alloc(max(1, len(msg)))
        u.mem_write(buf, msg)
        put(sp - 8, m.RET_SENTINEL)
        u.reg_write(UC_X86_REG_RSP, sp - 8)
        u.reg_write(UC_X86_REG_RDI, tx)
        u.reg_write(UC_X86_REG_RSI, buf)
        u.reg_write(UC_X86_REG_RDX, len(msg))
        trace.clear()
        u.emu_start(word(vt + (24 if once else 32)), m.RET_SENTINEL, count=100_000)
        expected = ([0x3B6E9F] if once else []) + [0x3A56DE, 0x3F3890]
        if closed:
            expected += [0x3A572A, UNWRAP]
            check(reg(UC_X86_REG_RIP) == UNWRAP, "Err did not reach unwrap_failed")
            error = bytes(u.mem_read(reg(UC_X86_REG_RDI), reg(UC_X86_REG_RSI)))
            check(error == b"called `Result::unwrap()` on an `Err` value", "wrong panic")
            check(elf.location_at(reg(UC_X86_REG_R8)) == LOCATION, "wrong panic location")
            check(string(reg(UC_X86_REG_RDX)) == msg, "SendError lost command")
            check(not word(data + 0x88), "unexpected queue block after receiver drop")
        else:
            check(reg(UC_X86_REG_RIP) == m.RET_SENTINEL, "send did not return")
            block = word(data + 0x88)
            check(block and word(block + 24) == 1, "first slot not published")
            check(string(block) == msg, "wrong command bytes")
        check(trace == expected, f"unexpected callback path {trace}")

    for command in COMMANDS:
        for once in (False, True):
            for closed in (False, True):
                run(once, closed, command.encode())


def rebuilt() -> None:
    source = (REPO_ROOT / LOCATION[0]).read_text()
    start = source.index("self.button_manager = Some(ButtonManager::new(")
    # Keep the production expression verbatim, including its Result handling.
    end = source.index("let play", start)
    matches = re.findall(r"Box::new\(move \|command\| \{[^{}]*\}\)", source[start:end])
    check(len(matches) == 1, "could not isolate the ordinary ButtonManager closure")
    code = """
use std::{panic, sync::mpsc};
fn main() {
    for command in [COMMANDS] {
        let (tx, rx) = mpsc::channel::<String>();
        let mut send: Box<dyn FnMut(&str)> = CALLBACK;
        send(command);
        assert_eq!(rx.try_recv().unwrap(), command);
        assert!(matches!(rx.try_recv(), Err(mpsc::TryRecvError::Empty)));
        drop(rx);
        panic::set_hook(Box::new(|_| {}));
        let err = panic::catch_unwind(panic::AssertUnwindSafe(|| send(command))).unwrap_err();
        drop(panic::take_hook());
        let msg = err.downcast_ref::<String>().unwrap();
        assert!(msg.contains("Result::unwrap()") && msg.contains("SendError"), "{msg}");
    }
}
"""
    code = code.replace("COMMANDS", ", ".join(f'"{cmd}"' for cmd in COMMANDS))
    with tempfile.TemporaryDirectory() as td:
        exe = Path(td) / "callback"
        subprocess.run(["rustc", "--edition=2021", "-o", exe, "-"], check=True,
                       input=code.replace("CALLBACK", matches[0]), text=True)
        subprocess.run([exe], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="run both checks (default)")
    parser.parse_args()
    original(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"))
    rebuilt()
    print(f"OK button channel: {len(COMMANDS)} commands, open + last receiver dropped, "
          "Linux FnMut/FnOnce and rebuilt FnMut. Err at src/graphwar_root_node.rs:1338:35.")
