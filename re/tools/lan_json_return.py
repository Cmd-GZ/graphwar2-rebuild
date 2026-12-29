#!/usr/bin/env python3
"""Check the actual JSON error release callers in the supplied Linux and Android libraries.

Keep the guest drop glue. For the forced serializer failure only, make a
pointer-free copy of the image's own truncated-input error before destruction.
"""

import argparse
from struct import unpack

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X30
from unicorn.x86_const import UC_X86_REG_RSP

from lan_json_scope import EXAMPLES, FILE, PREFIX
from lan_lifetime_oracle import AndroidOracle, Lan, LinuxOracle, NO_INFO, NS, PORT
from linux_oracle import _require as check


def reference(machine):
    e = machine()
    m = Lan(e)
    if m.arm:
        drop, read, write = 0x3EA804, 0x3DE4E4, 0x3DE8EC
    else:
        drop, read, write = 0x45EB10, 0x457A11, 0x457DCE
    saved = e.alloc(40)
    errors = []

    def observe(u, *_):
        link = (
            u.reg_read(UC_ARM64_REG_X30) if m.arm else e.rq(u.reg_read(UC_X86_REG_RSP))
        )
        check(m.arg(0) == NO_INFO and link in (read, write))
        p = m.arg(1)
        check((p == saved) == (link == write))
        if not errors:
            b = e.rd(p, 40)
            tag, _, _, line, col = unpack("<5Q", b)
            check((tag, line, col) == (3, 1, 1))
            e.wr(saved, b)
        errors.append(link)
        m.steps.append(("release", link, m.time(m.slot + 72)))

    def fail():
        m.steps.append("serialize")
        return saved

    m.uc.hook_add(UC_HOOK_CODE, observe, begin=drop, end=drop)
    m.hook(0x5060D0, 0x46B210, fail)
    m.run("start", PORT)
    recv = ["recv", 37, 1000]
    for data, _ in (*EXAMPLES, (b"\xff", None)):
        row = m.run("process", packets=[(("fe80::1", 42968, 17, 7), data)])
        expected = [recv]
        if data != b"\xff":
            message = (
                PREFIX + b"40" + FILE + b"97 - Failed to deserialize " + data + b".\n"
            )
            expected += [["stdout", message.decode()], ("release", read, 0)]
        check(row["steps"] == expected and row["after"]["last"] == 0, row)
    m.run("set", "LAN")
    row = m.run("process", at=NS + 1)
    message = (
        PREFIX + b"41.000000001" + FILE + b"126 - Failed to serialize game info.\n"
    )
    expected = [
        recv,
        "serialize",
        ["stdout", message.decode()],
        ("release", write, NS + 1),
    ]
    check(row["steps"] == expected and row["after"]["last"] == NS + 1, row)
    check(errors == [read, read, read, write])
    print(machine.__name__, "read", hex(read), "write", hex(write), "5 frames")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for machine in (LinuxOracle, AndroidOracle):
        reference(machine)
