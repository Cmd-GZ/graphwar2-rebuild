#!/usr/bin/env python3
"""Unicorn only. Run a captured job after real player removal, with time frozen.
Closing = retire in Running, remove and close rx, enter shutdown, pause at join.
The synthetic handle has a real guest ThreadId and two packet Arc references.
Stop the closing host at join; do not simulate host unload or post-close Tick.
No host worker or live socket. The board and clock are controls.
"""

from pathlib import Path
from hashlib import sha256
import argparse
import gc
import json

from bot_worker_entropy import (
    Original,
    Player,
    Symbols,
    Case,
    BOT,
    SHA256,
    check,
    HIGH,
    pack,
    DI,
    SI,
    DX,
    SP,
    AX,
)

REG = "::bot_workers::Registry>::"


def verify_clocks(row, completed, closing):
    """Check the timer actually used by this image, including its exit path."""
    calls = [(s, ns) for s, ns, _ in row["clock_returns"]]
    checks = row["closing_checks"]
    if row["phase"] == "Linux":
        check(not calls and checks is None, "unexpected player clock")
    elif checks is not None:
        check(not calls, "mixed clock paths")
        expected = [0] * completed + ([1] if closing else [])
        check(checks == expected, ("closing checks", checks, expected))
    else:
        expected = [(0, 0)] * (1 + completed)
        if closing:
            expected.append((2**64 - 1, 999999999))
        check(
            calls == expected,
            ("clock mismatch", row["phase"], row["remove"], calls, expected),
        )


class Frozen(Case):
    @property
    def schedule(self):
        return (0,) * (self.level + 1)


class AtJoin(Exception):
    pass


class After:
    def spawn(self, u):
        out = super().spawn(u)
        self.channel = self.rq(self.job + 8)
        self.thread = self.rc(64)
        self.wq(self.thread, 2)
        self.wq(self.thread + 16, 7)
        packet = self.rc(64)
        self.wq(packet, 2)
        self.handle = pack("<3Q", self.thread, packet, 31337)
        self.wr(out, self.handle)
        return out

    def current(self, u):
        self.wq(self.thread, self.rq(self.thread) + 1)
        return self.thread

    def join(self, u):
        check(self.rd(u.reg_read(DI), 24) == self.handle)
        self.mark("join", self.rq(u.reg_read(SP)))
        self.joins.append(7)
        if self.phase == "Closing":
            check(
                self.rq(self.registry) == 0 and self.rq(self.registry + 8) == HIGH + 2
            )
            raise AtJoin
        return 0

    def detach(self, u):
        check(u.reg_read(DI) == 31337)
        self.mark("detach", self.rq(u.reg_read(SP)))
        return 0

    def send_result(self, u, pc):
        self.vec = self.rd(u.reg_read(DX), 24)
        super().send_result(u, pc)
        data = self.rq(u.reg_read(DX) + 8)
        if self.removed:
            cap = self.rq(u.reg_read(DX))
            if cap:
                self.release[data] = 48 * cap
            for i in range(len(self.sent)):
                v = data + 48 * i
                if self.rq(v):
                    self.release[self.rq(v + 8)] = 16 * self.rq(v)

    def free(self, u, pc):
        p = u.reg_read(DI)
        if p in self.release:
            size = self.release.pop(p)
            check(
                (u.reg_read(SI), u.reg_read(DX)) == (size, 1 if size == 600000 else 8),
                (size, u.reg_read(SI), u.reg_read(DX)),
            )
            self.freed += 1

    def sent_result(self, u, pc):
        self.mark("SendError" if self.removed else "Ok", pc)
        if self.sym:
            self.send.check_result(self, self.out, self.vec if self.removed else None)
        elif self.removed:
            check(self.rd(self.out, 24) == self.vec)
        else:
            check(self.rq(self.out) == HIGH)
        self.delivered = True  # Trial.execute checks the send boundary was observed

    def channel_state(self, alive):
        p = self.channel
        check(
            (self.rq(p + 0x180), self.rq(p + 0x188), self.rq(p + 0x80) & 1)
            == (1, int(alive), int(not alive))
        )

    def registry_stage(self, start):
        name = self.registry_prefix + ("start" if start else "shutdown")
        if any(n.endswith(name) for _, n in self.sym.symbols):
            self.invoke_sparse(self.sym.pick(name), self.registry)
        else:
            # In optimized players the lifecycle callbacks can contain
            # the entire operation. Use Scene, which skips Core setup.
            method = "init" if start else "deinit"
            callback = self.sym.pick("::ExtensionLibrary>::on_stage_" + method)
            self.invoke_sparse(callback, 2)

    def run_probe(self, phase, remove, mode, level):
        self.phase = phase
        self.removed = remove == 7
        self.release, self.freed = {}, 0
        self.cancelled, self.clock_returns = [], []
        self.closing_checks = None
        if self.sym:
            self.registry_prefix = getattr(self.sym, "registry_prefix", REG)
            clock = getattr(self.sym, "clock_site", None)
            self.registry = r = self.sym.pick("::bot_workers::WORKERS")
            check(self.rq(r + 8) == HIGH)
            if phase != "Inactive":
                self.registry_stage(True)
                check(self.rq(r) == 0 and self.rq(r + 8) == 0 and self.rq(r + 24) == 0)
            self.hook(self.sym.one("std::thread::current::current"), self.current)
            self.trace(self.sym.pick(self.registry_prefix + "retire"), self.retire)
            for pc, name in self.sym.symbols:
                if name.endswith(self.registry_prefix + "is_closing") and pc == getattr(
                    self.sym, "closing_site", pc
                ):
                    check(self.closing_checks is None, "duplicate closing check")
                    self.closing_checks = []
                    for ret in self.sym.returns(self, pc):
                        self.trace(
                            ret,
                            lambda u, p: self.closing_checks.append(
                                u.reg_read(AX) & 255
                            ),
                        )
                if name.endswith(self.registry_prefix + "cancelled"):
                    for ret in self.sym.returns(self, pc):
                        self.trace(
                            ret,
                            lambda u, p: self.cancelled.append(u.reg_read(AX) & 255),
                        )
                if pc == clock or name.endswith(REG + "clock::{closure#0}") or name == (
                    "<&mut <gw2_rebuild::bot_workers::Registry>::clock::{closure#0}"
                    " as core::ops::function::FnMut<()>>::call_mut"
                ):
                    for ret in self.sym.returns(self, pc):
                        self.trace(
                            ret,
                            lambda u, p: self.clock_returns.append(
                                (u.reg_read(AX), u.reg_read(DX) & 0xFFFFFFFF, hex(p))
                            ),
                        )
            [dt] = [
                p
                for p, n in self.imports.items()
                if n.split("@")[0] == "pthread_detach"
            ]
            del self.imports[dt]
            self.hook(dt, self.detach)
        else:
            self.trace(0x90C7F0, lambda u, p: self.mark("detach", p))
        self.trace(
            self.sym.one("__rustc::__rust_dealloc") if self.sym else 0x528070, self.free
        )
        self.setup(Frozen("removal", mode, level, (), 10, 5))
        self.channel_state(True)
        [entry] = self.buckets(self.manager + 24, 120)
        check(self.rd(entry + 8, 40) == pack("<QQ", 1, self.channel) + self.handle)
        self.release[self.rq(self.job + 24)] = 600000
        addr = self.site(0x47A520, BOT + "handle_entity_removed_event")
        ev = self.alloc(72)
        self.wr(ev, pack("<QI", HIGH + 14, remove).ljust(72, b"\0"))
        self.mark("remove", addr)
        self.invoke_sparse(addr, self.manager, ev)
        check(len(list(self.buckets(self.manager + 24, 120))) == int(not self.removed))
        self.channel_state(not self.removed)
        self.mark("rx_closed" if self.removed else "rx_open", addr)
        if phase in ("Running", "Closing"):
            check(self.rq(r + 24) == int(self.removed))
            if self.removed:
                check(self.rd(self.rq(r + 16), 24) == self.handle)
        if phase == "Closing":
            try:
                self.registry_stage(False)
                raise AssertionError("did not reach join")
            except AtJoin:
                self.channel_state(False)
        self.execute()
        check(not self.release, self.release)
        if phase == "Closing":
            posted = None
        elif self.removed:
            ev = self.alloc(72)
            self.wr(ev, pack("<QII", HIGH, 1, 0).ljust(72, b"\0"))
            self.invoke_sparse(
                self.site(0x4785F0, BOT + "handle_tick"), self.manager, ev
            )
            check(not self.drain())
            posted = []
        else:
            posted = self.receive()
            check(len(posted) == 2)
        check(len(self.joins) == int(phase == "Closing" or not self.removed))
        check(all(n == (10 if mode else 50) for n in self.groups))
        return dict(
            phase=phase,
            remove=remove,
            mode=mode,
            level=level,
            scores=len(self.scores),
            coarse=self.groups,
            clock_ns=self.times,
            clock_returns=self.clock_returns,
            closing_checks=self.closing_checks,
            cancelled=self.cancelled,
            sent=len(self.sent),
            result="Err" if self.removed else "Ok",
            words=self.words,
            freed_mask_and_result=self.freed,
            posted=posted,
            timeline=self.timeline,
            detail_sha256=sha256(
                json.dumps([self.scores, self.sent]).encode()
            ).hexdigest(),
        )

    def retire(self, u, p):
        check(
            u.reg_read(DI) == self.registry
            and self.rd(u.reg_read(SI), 24) == self.handle
        )
        self.mark("retire", p)


class Linux(After, Original):
    pass


class Rebuilt(After, Player):
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    libraries = parser.add_mutually_exclusive_group(required=True)
    libraries.add_argument("--player", type=Path, help="Linux x86-64 release player")
    libraries.add_argument(
        "--previous", type=Path, help="control with per-thread cancellation"
    )
    parser.add_argument("--json", type=Path)
    parser.add_argument("--level", type=int, choices=(1, 3), default=1)
    args = parser.parse_args()
    check(__debug__, "assertions must be enabled")
    previous = args.previous is not None
    sym = Symbols(args.previous if previous else args.player)
    check(sym.sha != SHA256, "use a rebuilt player for comparison")
    print("reference", SHA256, "player", sym.sha, flush=True)
    rows = []
    for mode in (0, 1):
        control = None
        for phase, remove in [
            ("Linux", 101),
            ("Linux", 7),
            ("Inactive", 7),
            ("Running", 101),
            ("Running", 7),
            ("Closing", 7),
        ]:
            gc.collect()
            m = Linux() if phase == "Linux" else Rebuilt(sym)
            row = m.run_probe(phase, remove, mode, args.level)
            rows.append(row)
            print(
                {
                    k: v
                    for k, v in row.items()
                    if k not in ("timeline", "detail_sha256")
                },
                flush=True,
            )
            if phase == "Linux" and remove == 101:
                control = row
            check(control is not None)
            cancel = phase == "Closing" or (
                phase == "Running" and remove == 7 and previous
            )
            marks = [name for name, _, _ in row["timeline"]]
            check(
                marks.index("remove")
                < marks.index("worker")
                < marks.index("search")
                < marks.index("send")
            )
            if remove == 7:
                check(marks.index("rx_closed") < marks.index("worker"))
                check(("detach" in marks) == (phase in ("Linux", "Inactive")))
                check(("retire" in marks) == (phase != "Linux"))
            else:
                check(row["posted"] == control["posted"] and "retire" not in marks)
            verify_clocks(row, 0 if cancel else args.level, cancel)
            if cancel:
                check(row["scores"] == 0 and row["sent"] == mode)
                check(row["clock_ns"] == [0])
            else:
                check(len(row["coarse"]) == args.level)
                check(row["detail_sha256"] == control["detail_sha256"])
                check(row["sent"] == [10, 1][mode])
                check(row["clock_ns"] == [0] * (args.level + 1))
                check(row["words"] == control["words"])
                check(row["scores"] == args.level * [53, 11][mode])
    # Verify the historical branch only after the behavioral checks. The
    # swapped-image controls should fail on the retired worker's real clock.
    for row in rows:
        if row["phase"] == "Linux":
            continue
        expected_flags = []
        if previous:
            expected_flags = [1] if not row["scores"] else [0] * args.level
        check(row["cancelled"] == expected_flags, "unexpected cancellation checks")
    if args.json:
        with args.json.open("x", encoding="utf-8") as f:
            json.dump(dict(reference=SHA256, player=sym.sha, cases=rows), f, indent=2)
            f.write("\n")
    print("PASS", len(rows))


if __name__ == "__main__":
    main()
