#!/usr/bin/env python3
"""Pause the Linux search on a real score call, then run removal on a second guest stack.

The two contexts share heap, clock and guest image, not TLS or registers. The
launch and OS join remain substitutes. This checks deterministic interleaving,
not preemption by a host scheduler or an actual engine unload.
"""

import argparse
import gc
from itertools import product
from pathlib import Path

from bot_worker_entropy import SP, check, emu
from bot_worker_retire import Linux, Rebuilt, Symbols, SHA256


class Midpoint(Exception):
    pass


class During:
    # Pause before entering the second score in generation one.
    pause = 1
    saved = None
    restoring = False
    worker_sp = emu.STACK + emu.STACK_SZ // 2 - 8

    def mark(self, name, pc):
        if name == "remove":
            check(self.saved is None)
            main_tls = self.rd(emu.TLS, 0x4000)
            try:
                super().execute()
                raise AssertionError("did not reach a pause")
            except Midpoint:
                check(self.rd(emu.TLS, 0x4000) == main_tls)
                check(len(self.groups) == 1 and len(self.scores) == self.pause)
                check(self.return_ptr is None and not self.delivered)
                self.channel_state(True)
        super().mark(name, pc)

    def score(self, uc, pc):
        if self.saved is None and len(self.scores) == self.pause:
            sp = uc.reg_read(SP)
            check(emu.STACK < sp < self.worker_sp)
            self.saved = (uc.context_save(), self.rd(emu.TLS, 0x4000), self.lookups, pc, sp, self.rq(sp))
            self.mark("pause", pc)
            raise Midpoint
        if self.restoring:
            _, tls, calls, entry, sp, ret = self.saved
            check(self.rd(emu.TLS, 0x4000) == tls and self.lookups == calls)
            check(pc == entry and uc.reg_read(SP) == sp and self.rq(sp) == 0xDEADBEEF)
            # invoke_sparse places a sentinel on its entry stack. Restore the
            # interrupted score's real return PC before it executes a byte.
            self.wq(sp, ret)
            self.restoring = False
            self.mark("resume", pc)
        super().score(uc, pc)

    def invoke_sparse(self, addr, *args, stack=None, timeout_us=30_000_000):
        if getattr(self, "running", False) and addr == self.worker:
            if not self.saved:
                stack = self.worker_sp
            else:
                context, tls, self.lookups, addr, stack, ret = self.saved
                self.uc.context_restore(context)
                check(self.rq(stack) == ret and self.uc.reg_read(SP) == stack)
                self.wr(emu.TLS, tls)
                args = ()
                self.restoring = True
        return super().invoke_sparse(addr, *args, stack=stack, timeout_us=timeout_us)


class Original(During, Linux):
    pass


class Player(During, Rebuilt):
    pass


def verify(row, control):
    mode, phase, subject = row["mode"], row["phase"], row["remove"]
    closing, removed = phase == "Closing", subject == 7
    n = 1 if closing else 3
    check((mode, phase, subject) in product((0, 1), ("Linux", "Running", "Closing"), (7, 101)))
    check(not closing or removed)
    check(row["coarse"] == [10 if mode else 50] * n and row["scores"] == n * (11 if mode else 53))
    check(row["clock_ns"] == [0] * (n + 1))
    check(row["words"] == ((794, 190) if closing else (1832, 601))[mode])
    check(row["sent"] == (1 if mode else 10))
    check(row["detail_sha256"] == control["detail_sha256"])
    check(row["result"] == ("Err" if removed else "Ok"))
    check(row["posted"] == (None if closing else [] if removed else control["posted"]))
    check(row["freed_mask_and_result"] == ((2 if mode else 12) if removed else 1))
    check(not row["cancelled"])
    clocks = [(s, ns) for s, ns, _ in row["clock_returns"]]
    expected = [(0, 0)] * (n + 1)
    if closing:
        expected.append((2**64 - 1, 999999999))
    check(clocks == ([] if phase == "Linux" else expected))
    # Normal mode draws entropy first. DiffEq scores once before the draw.
    sequence = ["worker", "new", "search", "clock0", "clock1"]
    draws = ["rng", "init", "seed"]
    sequence += (["first_coarse"] + draws) if mode else (draws + ["first_coarse"])
    sequence += ["pause", "remove"]
    if removed:
        sequence += ["detach" if phase == "Linux" else "retire", "rx_closed"]
    else:
        sequence += ["rx_open"]
    if closing:
        sequence += ["join"]
    sequence += ["resume"]
    if not closing:
        sequence += ["clock2", "first_coarse", "clock3", "first_coarse"]
    sequence += ["send", "SendError"] if removed else ["send", "Ok", "join"]
    check([k for k, _, _ in row["timeline"]] == sequence, row["timeline"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--check", action="store_true", required=True)
    args = ap.parse_args()
    sym = Symbols(args.player)
    check(__debug__ and sym.sha != SHA256)
    print("reference", SHA256, "player", sym.sha, flush=True)
    for mode in (0, 1):
        full = None
        for phase, remove in [("Linux", 101), ("Linux", 7), ("Running", 101), ("Running", 7), ("Closing", 7)]:
            gc.collect()
            guest = Original() if phase == "Linux" else Player(sym)
            row = guest.run_probe(phase, remove, mode, 3)
            if phase == "Linux" and remove == 101:
                full = row
                check([message[0] for message in full["posted"]] == [34, 32])
            if phase == "Closing":
                # Unloading is a player precaution. Compare only the completed
                # generation against an independent original one-generation job.
                control = Linux().run_probe("Linux", 7, mode, 1)
            else:
                control = full
            verify(row, control)
            print(phase, mode, remove, row["scores"], row["words"], row["sent"],
                  row["result"], row["detail_sha256"], flush=True)
    print("PASS 10 interleavings and 2 single-generation controls")


if __name__ == "__main__":
    main()
