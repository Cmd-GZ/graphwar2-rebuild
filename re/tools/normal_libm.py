#!/usr/bin/env python3
"""Exercise versioned libm calls at the original x86-64 sampler boundary.

The host libm and the Steam Runtime library below are fixed controls.
Uses the supplied words, never seeds or a host random generator.
"""

import argparse
from collections import Counter
import json
import hashlib
import ctypes as ct
from pathlib import Path
import struct

from linux_math_probe import dl_info
from math_function_native import STEAM_LIBM_SHA
from normal_oracle import OUT, NormalOracle
from unicorn.x86_const import UC_X86_REG_RSP

HOST_SHA = "3f8e6b51b408826f4c48e537e5fd5fe955bfc3a78905516994de0d8ff14f9ff9"


def dbl(raw):
    return struct.unpack("<d", struct.pack("<Q", raw))[0]


def hx(value):
    return struct.pack(">d", value).hex()


def bindings(libm):
    host = ct.CDLL("libm.so.6")
    system, _ = dl_info(ct.cast(host.exp, ct.c_void_p).value)
    if hashlib.sha256(system.read_bytes()).hexdigest() != HOST_SHA:
        raise ValueError(
            "expected the archived x86-64 glibc 2.44 host for this comparison"
        )
    libm = libm.resolve(strict=True)
    if hashlib.sha256(libm.read_bytes()).hexdigest() != STEAM_LIBM_SHA:
        raise ValueError("expected the archived x86-64 sniper libm")
    dl = ct.CDLL(None)
    dl.dlmopen.restype = ct.c_void_p
    dl.dlmopen.argtypes = [ct.c_long, ct.c_char_p, ct.c_int]
    dl.dlvsym.restype = ct.c_void_p
    dl.dlvsym.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_char_p]
    handle = dl.dlmopen(-1, bytes(libm), 2)
    if not handle:
        raise RuntimeError("cannot open isolated Steam Runtime libm")
    result = {}
    for runtime, image, path in (
        ("host", host._handle, system),
        ("sniper", handle, libm),
    ):
        for version in ("2.2.5", "2.29"):
            funcs = result[f"{runtime}-{version}"] = {}
            for name in ("log", "exp"):
                addr = dl.dlvsym(image, name.encode(), ("GLIBC_" + version).encode())
                if not addr or dl_info(addr)[0] != path:
                    raise ValueError(
                        (runtime, name, version, "wrong library or missing symbol")
                    )
                funcs[name] = ct.CFUNCTYPE(ct.c_double, ct.c_double)(addr)
                if runtime == "host" and version == "2.29":
                    assert ct.cast(getattr(host, name), ct.c_void_p).value == addr
    return result


HIGH = (1 << 64) - 1
HALF = 1 << 63
tail = (HIGH & ~255, 0x0447070100000000, 0)
wedge = (0xFF6F272461063002, 0xE6D0E640D2EF8000, HALF)
retry = tail[:2] + (0x88C2B81C39DB2000, HALF, HALF)
words = {"tail": tail, "wedge": wedge, "retry": retry}


def check(path):
    fns = bindings(path)
    assert (
        hashlib.sha256(OUT.read_bytes()).hexdigest()
        == "347010427cec109cbc6e3bc71ba218f9e3520a9fb42fc8de87bc54aac898bfd0"
    )
    rows = [json.loads(text) for text in OUT.read_text().splitlines()]
    assert len(rows) == 1035
    machine = NormalOracle()
    machine.check_tables()
    sites = {"exp": (0x9BBEB8, [0x462691]), "log": (0x9BBEC0, [0x46272F, 0x46274D])}
    calls = []
    for name, (slot, returns) in sites.items():
        target = machine.rq(slot)
        assert machine.imports[target].split("@")[0] == name

        def log_input(uc, pc, key=name, expected=returns):
            ret = machine.rq(uc.reg_read(UC_X86_REG_RSP))
            assert ret in expected
            arg = machine.xmm_get(0)
            if key == "log":
                assert 0 < arg < 1
            else:
                assert -7 <= arg <= 0
            calls.append((hex(ret), key, hx(arg)))

        machine.trace(target, log_input)

        def log_output(uc, pc):
            assert calls[-1][0] == hex(pc) and len(calls[-1]) == 3
            calls[-1] += (hx(machine.xmm_get(0)),)

        for addr in returns:
            machine.trace(addr, log_output)

    def compare(uc, pc):
        pair.append(tuple(hx(machine.xmm_get(index)) for index in (0, 1)))

    machine.trace(0x4626AB, compare)
    machine.trace(0x462762, compare)
    pair = []

    def apply(ws):
        pair.clear()
        calls.clear()
        r = machine.sample(*ws)
        return (
            r["path"],
            f"{r['bits']:016x}",
            hx(dbl(r["bits"]) * 10.2),
            tuple(calls),
            tuple(pair),
        )

    baselines = {}
    for group in ("emu", *fns):
        if group != "emu":
            for name, (slot, _) in sites.items():
                target = machine.rq(slot)
                if target in machine.imports:
                    del machine.imports[target]

                def import_call(uc, fn=fns[group][name]):
                    machine.xmm_set(0, fn(machine.xmm_get(0)))

                machine.hook(target, import_call)
        measurements = [apply(w) for w in words.values()]
        for k, r in zip(words, measurements, strict=True):
            print(group, k, *r)
            if group == "emu":
                baselines[k] = r
            if group.startswith("host"):
                assert r == baselines[k]
            if group.startswith("sniper"):
                if group.endswith("2.2.5"):
                    baselines["sniper" + k] = r
                assert r == baselines["sniper" + k]
            if k == "tail":
                assert (
                    r[:3] == ("xab", "4013187febdb4230", "404858d64cb78dfd")
                    if group.startswith("sniper")
                    else r[:3] == ("xab", "4013187febdb4231", "404858d64cb78dfe")
                )
                assert r[3][0][2:] == (
                    "3f911c1c04000020",
                    "c0105e0621732641"
                    if group.startswith("sniper")
                    else "c0105e0621732642",
                )
            if k == "wedge":
                assert r[4] == (
                    (
                        "3f66866a1b63b04c"
                        if group.startswith("sniper")
                        else "3f66866a1b63b04d",
                        "3f66866a1b63b04c",
                    ),
                )
                assert (
                    r[:2] == ("xfx", "0000000000000000")
                    if group.startswith("sniper")
                    else r[:2] == ("xf", "400b78e5554c3724")
                )
            if k == "retry":
                assert r[0] == ("xab" if group.startswith("sniper") else "xabab")
                assert r[4][0] == (
                    "3ff40fefa8bd65ac",
                    "3ff40fefa8bd65ac"
                    if group.startswith("sniper")
                    else "3ff40fefa8bd65b1",
                )
                assert apply(tail[:2] + (retry[2] - 0x2000, HALF, HALF))[0] == "xab"
                assert apply(tail[:2] + (retry[2] + 0x1000, HALF, HALF))[0] == "xabab"
            if k == "wedge":
                assert apply((wedge[0], wedge[1] - 0x100000, HALF))[0] == "xfx"
                assert apply((wedge[0], wedge[1] + 0x100000, HALF))[0] == "xf"
        stats = Counter()
        fixtures = []
        for row in rows:
            z = apply(row["words"])
            assert z[:2] == (row["path"], f"{row['bits']:016x}")
            stats.update(k[1] for k in z[3])
            fixtures.append(z)
        if group == "emu":
            unbound = fixtures
        assert (stats["exp"], stats["log"]) == (769, 40)
        differing = [
            i for i, (a, b) in enumerate(zip(unbound, fixtures, strict=True)) if a != b
        ]
        assert differing == (
            [655, 656, 657, 928, 929, 930] if group.startswith("sniper") else []
        )
        if group == "sniper-2.2.5":
            changes = [
                (
                    i,
                    [
                        t[1]
                        for t, o in zip(unbound[i][3], fixtures[i][3], strict=True)
                        if t != o
                    ],
                )
                for i in differing
            ]
            assert changes == [(i, ["exp"]) for i in differing]
            print("differing fixture intermediates (zero-based)", changes)
            sniperrows = fixtures
        if group == "sniper-2.29":
            assert fixtures == sniperrows
        print(
            group,
            "fixture samples",
            len(fixtures),
            "exp,log",
            stats["exp"],
            stats["log"],
            "paths + bits matched, different calls/comparisons",
            len(differing),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--libm231", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    check(args.libm231)
