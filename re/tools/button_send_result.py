#!/usr/bin/env python3
"""Read the real ready closure's successful result. Exercise the isolated probe separately."""

from hashlib import sha256
from pathlib import Path
import subprocess
import argparse
import gc

import keypad_dispatch as k
import button_subscription as b
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from player_machine import AX, DI, SI, SP, R8
from linux_oracle import REF_DIR, _require as check
from player_machine import player_elf_machines
from button_subscription import q, eq, MUT
from keypad_dispatch import HIGH

SENDER = "::mpmc::Sender<alloc::string::String>>::send"


class Incorrect(Exception):
    pass


def closure(path):
    # Unlike the calibration call, execute the ready() FnMut that wraps send.
    original = path is None
    vm = b.Original(k.ALL) if original else b.Player(path)
    msg = b"fire"
    data = vm.alloc(4)
    vm.wr(data, msg)
    if original:
        vm.traces.clear()
        body, tx = vm.rq(vm.rq(vm.general + 56) + 32), vm.rq(vm.general + 48)
        channel = vm.channel
        eq(vm.rd(tx, 16), q(1, channel))
        eq(body, 0x3A5660)
        send, unwrap = 0x3F3890, 0x925430
    else:
        body = vm.pick(k.READY + "2}")
        tx, channel = vm.alloc(16), vm.alloc(0x200, 128)
        vm.wr(channel + 0x180, q(1, 1))
        vm.wr(tx, q(1, channel))
        send = vm.pick(SENDER)
        unwrap = vm.pick("core::result::unwrap_failed")
    from unicorn import UC_HOOK_CODE

    calls, results = [], []

    def start(u, *_):
        eq(u.reg_read(SI), tx)
        calls.append(u.reg_read(DI))
        eq(vm.rq(u.reg_read(SP)), after)

    def end(u, *_):
        eq(u.reg_read(AX), calls[-1])
        results.append(vm.rq(calls[-1]))
        if len(results) == 2:
            vm.wq(calls[-1], MUT if results[-1] == HIGH else HIGH)

    def reject(u):
        eq(
            vm.rd(u.reg_read(DI), u.reg_read(SI)),
            b"called `Result::unwrap()` on an `Err` value",
        )
        loc = u.reg_read(R8)
        raise Incorrect(
            vm.rd(vm.rq(loc), vm.rq(loc + 8)).decode(),
            vm.u32(loc + 16),
            vm.u32(loc + 20),
        )

    ops = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(vm.rd(body, 240), body)
    (after,) = [pc + n for pc, n, op, arg in ops if op == "call" and arg == hex(send)]
    vm.uc.hook_add(UC_HOOK_CODE, start, begin=send, end=send)
    vm.uc.hook_add(UC_HOOK_CODE, end, begin=after, end=after)
    vm.hook(unwrap, reject)
    vm.uc.ctl_flush_tb()
    vm.invoke(body, tx, data, 4)
    eq((len(calls), len(results)), (1, 1))
    slot = vm.rq(channel + 8)
    check(slot and slot == vm.rq(channel + 0x88))
    copy = vm.rq(slot + 8)
    check(copy != data and vm.rd(copy, 4) == msg)
    eq(vm.rd(slot, 32), q(4, copy, 4, 1))
    ok = results[0]
    try:
        vm.invoke(body, tx, data, 4)
    except Incorrect as ex:
        eq(len(calls), 2)
        eq(results, [ok, ok])
        eq(ex.args[0], "src/graphwar_root_node.rs")
        if original:
            eq(ex.args[1:], (1338, 35))
        print(
            "actual",
            hex(body),
            hex(send),
            "ret",
            hex(after),
            hex(ok),
            "wrong rejected",
            *ex.args,
        )
    else:
        raise AssertionError("wrong tag accepted")
    return send, ok


class Calibrated(k.Dispatch):
    def sender_tag(self, entry):
        self.entry = entry
        vm = self.vm
        saved = vm.invoke

        def inject(pc, out, tx, arg, **kw):
            eq(pc, entry)
            eq(
                kw,
                {"max_steps": 100_000} if self.original else {"timeout_us": 1_000_000},
            )
            ret = saved(pc, out, tx, arg, **kw)
            ch = vm.rq(tx + 8)
            slot = vm.rq(ch + 8)
            if fault == "no block":
                vm.wq(ch + 8, 0)
            if fault == "unpublished":
                vm.wq(slot + 24, 0)
            if fault == "changed bytes":
                vm.wr(vm.rq(slot + 8), b"fIre")
            if fault == "tag":
                vm.wq(out, 0xA5)
            if fault == "sret":
                ret = out + 8
            return ret

        failed = []
        vm.invoke = inject
        try:
            for fault in ("no block", "unpublished", "changed bytes", "tag", "sret"):
                try:
                    super().sender_tag(entry)
                except AssertionError as e:
                    text = str(e)
                    token = {
                        "no block": "send did not publish a block",
                        "tag": "unknown send result",
                        "unpublished": "expected",
                        "changed bytes": "fIre",
                        "sret": "expected",
                    }[fault]
                    check(token in text, (fault, e))
                    failed.append(fault)
                else:
                    raise AssertionError(("accepted", fault))
        finally:
            vm.invoke = saved
        eq(len(failed), 5)
        print("rejected", *failed, sep=" | ")
        return super().sender_tag(entry)


def check_one(path):
    image = path or REF_DIR / "game/libgraphwarrust.so"
    digest = sha256(image.read_bytes()).hexdigest()
    info = subprocess.check_output(["readelf", "-p", ".comment", image], text=True)
    (version,) = [
        ln.split("rustc version ")[1]
        for ln in info.splitlines()
        if "rustc version" in ln
    ]
    print("image", path or "linux", digest, version)
    entry, expected = closure(path)
    dev = Calibrated(path)
    eq((dev.entry, dev.sender_ok), (entry, expected))
    events, aux = dev.run("fire")
    eq(sum(e[0] == "send" for e in events), 1)
    eq(sha256(image.read_bytes()).hexdigest(), digest)
    print("MATCH", path or "linux", hex(expected))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run with oracle assertions enabled")
    machines = player_elf_machines(args.player)
    check(
        all(target == 62 for target in machines.values()),
        "expected Linux x86-64 players",
    )
    for image in [None, *machines]:
        check_one(image)
        gc.collect()
