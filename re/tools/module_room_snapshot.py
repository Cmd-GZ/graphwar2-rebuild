"""Linux room update probe for 2.0.60, an unrepaired and/or a repaired player.
Exercise only the callback, not threads or networking. A fresh guest is
created for every test. Panic cases stop at the panic entry.
"""

from pathlib import Path
import argparse
import gc
import struct
from linux_oracle import emu, REF_DIR
from server_connection_oracle import Server
from module_registration import Player
from player_machine import DI, SI, DX, R8, IP, SP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
PANIC = b"called `Result::unwrap()` on an `Err` value"
LOC = {"poison_flag": (283, 66), "poison_info": (286, 50), "invalid_ip": (290, 63)}
CASES = ("normal", "poison_flag", "poison_info", "invalid_ip", "overflow")


class Halt(Exception):
    pass


def env(path):
    if path is None:
        m = Server()
        fn, panic, parse = 0x44E8F0, m.rq(0x9BA678), m.rq(0x9BB0C8)
        assert panic == 0x925430 and m.rq(0x9BAC98) == 0x3C2530
        # Use an actual callback environment and its Arc pair.
        callbacks = [
            m.rq(s + 8)
            for e in m.buckets(m.handler + 8, 56)
            for s in m.buckets(e + 8, 24)
            if m.rq(m.rq(s + 16) + 32) == fn
        ]
        assert len(callbacks) == 9
        owner = callbacks[0]
        c, flag, info = struct.unpack("<3Q", m.rd(owner, 24))
        assert (
            c == m.modules
            and flag == m.rq(m.server + 104)
            and info == m.rq(m.server + 96)
        )
        roots = [m.managers[k] - 24 for k in (7, 4, 3, 15, 13)]
    else:
        m = Player(path, True)
        m.watch.finish("player server")
        fn = m.pick("::RoomInfoUpdate>::call_for::<std::net::tcp::TcpListener>")
        panic = m.one("core::result::unwrap_failed")
        parse = m.one(
            "<core::net::ip_addr::IpAddr as core::str::traits::FromStr>::from_str"
        )
        c = m.watch.insertions[0][0]
        roots = [m.watch.insertions[k - 1][1] for k in (7, 4, 3, 15, 13)]
        # Mirrors module_server_lookup.py. Real registry and manager Rcs.
        flag, info, owner = m.alloc(256), m.alloc(256), m.alloc(24)
        for p in (flag, info):
            m.wr(p, struct.pack("<QQ", 2, 1) + bytes(240))
        m.wr(owner, struct.pack("<3Q", c, flag, info))
    return m, fn, owner, c, flag, info, roots, panic, parse


def probe(path, mode, old=False):
    m, fn, owner, c, flag, info, roots, panic, parse = env(path)
    assert (
        m.rq(c + 48) == 20
        and m.u32(roots[1] + 72) == 0
        and m.u32(flag + 16) == m.u32(info + 16) == 0
    )
    m.wr(flag + 21, b"\0")
    if mode == "poison_flag":
        m.wr(flag + 20, b"\1")
    if mode == "poison_info":
        m.wr(info + 20, b"\1")
    if mode == "overflow":
        m.wr(roots[1] + 72, struct.pack("<Q", 2**32 + 7))
    names = {
        flag + 16: "flag.mutex",
        info + 16: "info.mutex",
        flag + 21: "flag",
        info + 89: "state",
        info + 80: "count",
        info + 76: "port",
        info + 86: "locked",
        c + 16: "registry.borrow",
    }
    for k, r in enumerate(roots):
        names[r] = ["gsm", "player", "connection", "mode", "turn"][k]
    log = []

    def write(u, op, p, n, v, _):
        if p in names:
            log.append((hex(u.reg_read(IP)), names[p], v))

    def observe(u, pc, *_):
        ret = hex(m.rq(u.reg_read(SP)))
        if pc == parse:
            assert m.rd(u.reg_read(SI), u.reg_read(DX)) == b"::1"
            log.append((ret, "parse", (m.u32(flag + 16), m.u32(info + 16))))
            if mode == "invalid_ip":
                # Substitute an invalid three-byte argument at the real parser entry.
                # Keep the parser, return variant and error branch intact.
                bad = m.alloc(3)
                m.wr(bad, b"bad")
                u.reg_write(SI, bad)
        else:
            f, n, line, col = struct.unpack("<QQII", m.rd(u.reg_read(R8), 24))
            assert m.rd(f, n) == b"src/graphwar_game_server.rs"
            log.append((ret, "panic", m.rd(u.reg_read(DI), u.reg_read(SI)), line, col))
            raise Halt()

    for pc in (panic, parse):
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write)
    m.uc.ctl_flush_tb()
    try:
        m.invoke(fn, owner)
    except Halt:
        pass
    print(
        "previous" if old else "original" if path is None else "player",
        hex(fn),
        mode,
        *log,
        flush=True,
    )

    def pick(k):
        return [e[2] for e in log if e[1] == k]

    assert pick("registry.borrow") == [1, 0] * 5
    assert pick("flag") == ([] if mode == "poison_flag" else [1])
    ok = mode in ("normal", "overflow")
    assert pick("flag.mutex") == ([1, 0] if ok else [1])
    assert pick("info.mutex") == (
        [1, 0]
        if ok
        else []
        if mode == "poison_flag" or (old and mode == "invalid_ip")
        else [1]
    )
    if mode == "poison_flag" or (mode == "poison_info" and not old):
        assert not pick("parse")
    else:
        assert pick("parse") == [(1, 0) if old else (1, 1)]
    if ok:
        labels = [e[1] for e in log]
        assert (labels.index("parse") < labels.index("info.mutex")) == old
        if not old:
            assert labels.index("count") < labels.index("parse") < labels.index("port")
        assert not pick("panic")
        if mode == "normal":
            assert pick("count") == [0]
        else:
            assert pick("count") == [0xFFFFFFFF if old else 7]
        assert pick("port") == [9876]
        assert [e[1] for e in log[-5:]] == [
            "turn",
            "mode",
            "connection",
            "player",
            "gsm",
        ]
    else:
        msg = (
            {
                "poison_flag": b"room update mutex poisoned",
                "poison_info": b"GameInfo mutex poisoned",
                "invalid_ip": b'"::1" is a valid IpAddr',
            }[mode]
            if old
            else PANIC
        )
        assert pick("panic") == [msg] and log[-1][1] == "panic"
        if path is None and mode in LOC:
            assert log[-1][3:] == LOC[mode]
        if mode == "invalid_ip":
            assert pick("count") == ([] if old else [0]) and not pick("port")
    return [e[1:3] for e in log]


def suite(path, old=False):
    out = {}
    for mode in CASES:
        out[mode] = probe(path, mode, old)
        gc.collect()
    return out


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--previous", type=Path)
    ap.add_argument("--player", type=Path)
    args = ap.parse_args()
    original = suite(None)
    if args.previous:
        previous = suite(args.previous, True)
        assert all(original[k] != previous[k] for k in CASES)
    if args.player:
        current = suite(args.player)
        for k in CASES:
            assert original[k] == current[k], (k, original[k], current[k])
    print("PASS", *CASES)
