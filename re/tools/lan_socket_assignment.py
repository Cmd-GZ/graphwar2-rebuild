"""Inspect UDP descriptor assignment and a synthetic IPv4 parser input offline.

Run the real Linux parser and start method. The normal input must be "::".
A changed parser argument is a branch probe, not a supported startup option.
Reuse lan_retention's UDP/clock substitutes. No sockets are created.
"""

import gc
from struct import pack

from unicorn import UC_HOOK_MEM_WRITE

from lan_retention import CLOSED, Guest
from lan_lifetime_oracle import Lan, PORT, address
from lan_tick_return import LAN, body, method, observe
from legacy_room import comparison_images
from linux_oracle import _require as check
from player_machine import DI, DX, IP, SI


class Writes(Guest):
    def __init__(self, path):
        super().__init__(path, False)
        self.forced = False
        self.original = None
        self.token = self.alloc(7)
        self.wr(self.token, b"0.0.0.0")
        if path:
            self.pc = method(self, LAN, "start")
            self.site = next(
                i.address for i in body(self, self.pc) if i.mnemonic == "call"
            )
        else:
            self.pc, self.site = 0x457600, 0x45761E
            check(self.rq(0x9BB0C8) == 0x92B680, "IP parser")
        self.fdptr = self.slot + 184
        observe(self, self.site, self.parse)
        self.running = False
        self.start("")
        self.running = True
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.store, begin=self.fdptr, end=self.fdptr + 3
        )

    def parse(self, u, *_):
        check(u.reg_read(DX) == 2 and self.rd(u.reg_read(SI), 2) == b"::", "bind input")
        if self.running:
            self.steps.append("parse")
        if self.forced:
            u.reg_write(SI, self.token)
            u.reg_write(DX, 7)

    def store(self, u, _access, p, n, value, _):
        check(p == self.fdptr and n == 4, ("descriptor store", p, n))
        self.steps.append(("store", value & CLOSED))
        self.writers.add(hex(u.reg_read(IP)))

    def host(self, u, name):
        if name == "close":
            check(u.reg_read(DI) == self.original, "close owner")
            self.steps.append("close")
            return 0
        return super().host(u, name)

    def bind(self, u):
        ip = "0.0.0.0" if self.forced else "::"
        check(address(self.rd(u.reg_read(SI), 32)) == [ip, PORT, 0, 0], "bound family")
        self.steps.append("bind")
        self.wr(
            u.reg_read(DI),
            pack("<QQ", 1, Lan.error(98))
            if self.failure == "bind"
            else pack("<II", 0, self.fd),
        )

    def trial(self, old, forced, failure, before):
        self.original = 29 if old else CLOSED
        self.wr(self.fdptr, pack("<I", self.original))
        self.steps = []
        self.forced, self.failure = forced, failure
        self.writers = set()
        self.invoke(self.pc, self.slot)
        failed = failure == "bind"
        required = ["parse", "bind"] + (["close"] if old else [])
        if failed or before:
            required.append(("store", CLOSED))
        if not failed:
            required.append(("store", self.fd))
            if not (before and forced):
                required.append("join")
            required.append("nonblock")
        check(self.steps == required, (old, forced, failure, self.steps, required))
        check(self.u32(self.fdptr) == (CLOSED if failed else self.fd))
        return self.writers


def audit(path=None, before=False):
    m = Writes(path)
    pcs = set()
    n = 0
    for old in (False, True):
        for forced in (False, True):
            for failure in ("", "bind", "join", "nonblock"):
                pcs |= m.trial(old, forced, failure, before)
                n += 1
                if old and not failure:
                    print(
                        hex(m.pc), "V4 substituted" if forced else "V6 literal", m.steps
                    )
    print(
        n,
        "cases,",
        "previous" if before else "reference" if not path else "candidate",
        "store sites",
        sorted(pcs),
        flush=True,
    )


def main():
    paths = comparison_images(__doc__)
    audit()
    for path, before in paths.items():
        gc.collect()
        audit(path, before)


if __name__ == "__main__":
    main()
