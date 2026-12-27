#!/usr/bin/env python3
"""Check the Linux 2.0.60 replay path, save cleanup and unbound engine branch.

Use replay_storage_pair's synthetic events, allocator and Godot I/O boundaries.
On the last call leave the binding storage empty and run the real directory
entry up to the panic hook. No filesystem operation or actual unwind runs.
"""

import argparse
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_CODE

import replay_storage_pair as rec
from linux_oracle import _require as check
from player_machine import DI, SI, SP

SECONDS = (0, 1735689600, 10**14, 10**15, 2**63 - 1)
FAULTS = (None, "mkdir", "open", "store", "write", "finish")
STATE = [("len", 2), ("state", 6)]


class Paths(rec.Recorder):
    def __init__(self, path, previous):
        super().__init__(path)
        check(self.s.string_path == (not previous), "wrong FileAccess::open ABI")
        self.allocs = None
        new = self.one("__rustc::__rust_alloc")
        grow = self.one("__rustc::__rust_realloc")
        allocate, resize = self.hooks[new], self.hooks[grow]

        def allocated(u):
            ptr = allocate(u)
            if self.allocs is not None:
                self.allocs.append(ptr)
            return ptr

        def resized(u):
            if self.allocs is not None:
                ptr = u.reg_read(DI)
                check(self.allocs.pop() == ptr and self.grown is None, "prefix allocation")
                check(
                    self.blocks[ptr] == (15, 1) and self.rd(ptr, 15) == b"user://replays/", "prefix"
                )
                self.grown = resize(u)
                return self.grown
            return resize(u)

        self.hooks[new], self.hooks[grow] = allocated, resized
        if previous:
            self.hooks[self.s.initialized] = self.initialized

    def initialized(self, *_):
        self.log.append("init")
        return 1

    def mkdir(self, u):
        super().mkdir(u)
        self.allocs, self.grown = [], None
        return 22 if self.fault == "mkdir" else 0

    def open(self, u):
        result = super().open(u)  # checks bytes, length and mode
        ptr = u.reg_read(SI)
        cap = max(30, len(rec.PATH))
        if self.s.string_path:
            check((self.rq(ptr), self.rq(ptr + 16)) == (cap, len(rec.PATH)), "String")
            ptr = self.rq(ptr + 8)
            name = self.allocs.pop()
            n, align = self.blocks[name]
            check(align == 1 and self.rd(name, n) == str(rec.SECOND).encode(), "seconds")
            self.tracked[name] = "seconds"
        check(not self.allocs and self.grown == ptr, "path allocations")
        check(self.blocks[ptr] == (cap, 1), "path buffer")
        self.tracked[ptr] = "path"
        self.allocs = None
        return result

    def unbound(self):
        self.reset()
        self.step("甲", 44)
        del self.hooks[self.s.mkdir]
        if self.s.string_path:
            panic = "godot_ffi::binding::single_threaded::not_live_panic"
            pc = 0x8CF4B0 if self.ref else self.one(panic)

            def stop(u, addr, *_):
                caller = self.rq(u.reg_read(SP))
                check(not self.ref or caller == 0x8B32F2, "panic caller")
                print(f"not_live_panic {addr:#x} return site {caller:#x}")
                self.log.append("not_live_panic")
                raise rec.PanicEntry()

            self.uc.hook_add(UC_HOOK_CODE, stop, begin=pc, end=pc)
            wanted = ("panic entry", rec.PENDING, [*STATE, "not_live_panic"])
        else:
            pc = self.s.initialized
            del self.hooks[pc]
            self.uc.hook_add(UC_HOOK_CODE, self.initialized, begin=pc, end=pc)
            wanted = ("return", [], [*STATE, "init", "now", "init", *rec.CLEAR])
        self.uc.ctl_flush_tb()
        row = self.step(6, 45)
        check(row == expected(*wanted), row)
        print("unbound", row["outcome"], row["log"])


def expected(outcome, entries, log, payload=None):
    return dict(state=6, capacity=4, entries=entries, log=log, outcome=outcome, payload=payload)


def probe(path=None, previous=False):
    vm = Paths(path, previous)
    start = ["init", "mkdir", "now", "init", "open"] if previous else rec.OPEN
    tail = ["drop_path"] if previous else ["drop_path", "drop_seconds"]
    outputs = {}
    for sec in SECONDS:
        with patch.multiple(rec, SECOND=sec, PATH=f"user://replays/{sec}"):
            for fault in FAULTS if sec == 1735689600 else ["open"]:
                vm.reset()
                vm.step("甲", 44)
                row = vm.step(6, 45, fault)
                if fault in ("write", "finish"):
                    body = rec.failure(fault, False)["log"][len(rec.FAILURE) :]
                elif fault == "open":
                    body = rec.CLEAR
                else:
                    body = [*rec.ENCODER, *rec.scope(False, False), *rec.CLEAR]
                log = [*STATE, *start, *body, *tail]
                payload = row["payload"]
                absent = fault in ("open", "write", "finish")
                check((payload is None) == absent, (sec, fault))
                check(row == expected("return", [], log, payload), (sec, fault, row))
                outputs[sec, fault] = payload
    check(len(outputs) == 10 and len(set(outputs.values())) == 2, "save outcomes")
    vm.unbound()
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, action="append")
    parser.add_argument(
        "--previous", type=Path, help="Require &str and the two early binding checks"
    )
    args = parser.parse_args()
    reference = probe()
    for path in args.player:
        check(probe(path) == reference, "gzip payloads")
        print("PASS 10 path and close cases, unbound panic entry")
    if args.previous:
        check(probe(args.previous, True) == reference, "previous gzip payloads")
        print("PASS previous: &str, no separate seconds, two checks, unbound clear")


if __name__ == "__main__":
    main()
