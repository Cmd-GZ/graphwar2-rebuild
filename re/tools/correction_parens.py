#!/usr/bin/env python3
"""Compare corrected ordinary shots with the Linux and ARM64 originals.

The ARM64 emulator uses the Linux image's libm versions as a control.
No replay data or original point arrays are written to disk.
"""

import argparse
from collections import Counter
import ctypes as ct
import gc
from io import BytesIO
import json
from pathlib import Path
import struct
import subprocess

from eval_oracle import linux_math_symbol
from event_codec_oracle import replay
from math_function_native import Math
from module_container_oracle import AndroidOracle, MAGIC, a64c
from recording_corpus import checked_files
from recording_endpoint_oracle import Source, Destination, digest, frame, team
from replay_function_oracle import Client, projections


def need(test, why):
    if not test:
        raise ValueError(why)


def bits(x):
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def balance(text):
    depth = 0
    stripped = []
    stray = False
    for ch in text:
        if ch == "(":
            depth += 1
        if ch == ")":
            if not depth:
                stray = True
                continue
            depth -= 1
        stripped.append(ch)
    return stray, depth, "".join(stripped) + ")" * depth


def tokens(data):
    # Only numbers have an initialized payload.
    return [[tag, v if tag == 17 else 0] for tag, v in struct.iter_unpack("<QQ", data)]


W = ct.c_size_t
P = ct.c_void_p
F = ct.c_double
V = W * 3


class Linux:
    def __init__(self):
        self.m = Math()
        self.correct = ct.CFUNCTYPE(None, P, P, W, P, ct.c_uint32)(
            self.m.base + 0x3C5C50
        )
        self.path = ct.CFUNCTYPE(None, P, P, ct.c_uint32, ct.c_uint32, F, F, F)(
            self.m.base + 0x3C2530
        )

    def corrected(self, text, x, y, flip):
        r = V()
        data = text.encode()
        self.correct(r, data, len(data), (F * 3)(x, y, 0.0), flip)
        cap, ptr, n = r
        need(0 < n <= cap < 4096, "Linux string")
        result = ct.string_at(ptr, n).decode()
        self.m.dealloc(ptr, cap, 1)
        return result

    def sample(self, text, x, y, flip):
        b = text.encode()
        p = self.m.alloc(len(b), 1)
        ct.memmove(p, b, len(b))
        tok = V()
        self.m.new(tok, V(len(b), p, len(b)))
        c, ptr, n = tok
        need(0 < n <= c < 4096, "Linux tokens")
        t = tokens(ct.string_at(ptr, 16 * n))
        out = V()
        self.path(out, tok, flip, 0, x, y, 0.01)
        cap, points, k = out
        need(0 < k <= cap <= 1 << 16, "Linux vector")
        raw = ct.string_at(points, 16 * k)
        self.m.dealloc(points, cap * 16, 8)
        self.m.dealloc(ptr, c * 16, 8)
        return t, raw


class Arm(AndroidOracle):
    """Use Linux ELF's symbol versions for ALL imports, including pow."""

    def __init__(self):
        super().__init__()
        self.lib = ct.CDLL("libm.so.6")
        self.libm_impl = dict(self.libm_impl)
        for name in ("exp", "log", "log10", "sin", "cos", "tan"):
            self.libm_impl[name] = linux_math_symbol(self.lib, name, 1)
        self.fp = linux_math_symbol(self.lib, "pow", 2)

    def _do_import(self, name):
        if name == "pow":
            self.dset(0, self.fp(self.dget(0), self.dget(1)))
            return None
        return super()._do_import(name)

    def result(self, pc, args, flt=()):
        r = self.alloc(24)
        self.call(pc, args, flt, sret=r, max_steps=4000000000)
        need(self.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC, "ARM return")
        cap, ptr, n = struct.unpack("<QQQ", self.rd(r, 24))
        need(0 < n <= cap <= 65536, "ARM vector")
        return r, ptr, n

    def corrected(self, text, x, y, flip):
        data = text.encode()
        p, s = self.alloc(len(data) + 1), self.alloc(24)
        self.wr(p, data)
        self.wr(s, struct.pack("<3d", x, y, 0.0))
        _, ptr, n = self.result(0x3B79A8, [p, len(data), s, int(flip)])
        return self.rd(ptr, n).decode()

    def sample(self, text, x, y, flip):
        data = text.encode()
        p, s = self.alloc(len(data) + 1), self.alloc(24)
        self.wr(p, data)
        self.wr(s, struct.pack("<QQQ", len(data), p, len(data)))
        v, ptr, n = self.result(0x446C4C, [s])
        tok = tokens(self.rd(ptr, 16 * n))
        _, ptr, n = self.result(0x3B5374, [v, int(flip), 0], [x, y, 0.01])
        return tok, self.rd(ptr, 16 * n)


def samples():
    for i, text in enumerate(
        ["x+1)*2", "1+2)*3", "x+2)3"] * 2 + ["x+2)3", "((x+1", "x+1)*(2", "x+1)2"]
    ):
        yield "synthetic", (text, float(i >= 3), 0.0, 6 <= i < 9), None

    counts = Counter()
    for path in checked_files():
        counts["files"] += 1
        latest = {}
        originals = {}
        for i, raw in enumerate(replay(path)):
            ((name, evt),) = json.loads(raw).items()
            if name == "FunctionInfo":
                sid = evt["owner_id"]
                if evt["corrected_function"] is None:
                    latest[sid] = evt["function"]
                else:
                    originals[i] = latest.get(sid)
        for t, m, f, p, sid, end in projections(path):
            mode = json.loads(m[1])["FunctionModeInfo"]["function_mode"]
            counts[mode] += 1
            if mode != "NormalFunction":
                continue
            info = json.loads(f[1])["FunctionInfo"]
            text = info["function"]
            stray, left, _ = balance(text)
            if stray or left:
                need(text == originals[f[0]], "unmatched original input")
                point = json.loads(p[1])["FunctionPoints"]
                flip = json.loads(t[1])["TeamInfo"]["team"] == "Team2"
                yield (
                    ("stray" if stray else "unclosed"),
                    (text, point["start_x"], point["start_y"], flip),
                    (t[1], m[1], f[1], p[1], sid, end),
                )
    need(counts == {"files": 401, "NormalFunction": 741, "DiffEqFunction": 550}, counts)


def check_room(text, x, full, points):
    # Retain Team 1 even for positive x. These cases specifically test non-flipped input.
    gc.collect()
    room = Source(False, False, 0.0, 5.0, 100)
    path = room.submit(11, 71, x, 0.0, text)
    need(
        tuple(path[:2]) == (len(points) // 16, digest(points)),
        "sender did not use the sampled path",
    )
    setup = [
        frame("GameStateInfo", game_state="Setup"),
        frame("SoldierInfo", soldier_id=71, player_id=70),
        team(1, 71),
        frame("FunctionModeInfo", function_mode="NormalFunction"),
    ]
    decoded, plain, _ = Destination().receive(
        setup + [len(body).to_bytes(2, "big") + body for body in room.packets]
    )
    records = [json.loads(line)["event"] for line in plain.splitlines()][-3:]
    need(
        records == decoded[-3:] and records[0] == json.loads(room.packets[0]),
        "recorded payload",
    )
    info = records[0]["FunctionInfo"]
    need(
        (info["function"], info["corrected_function"]) == (text, full),
        "sender correction",
    )
    need(
        bits(records[1]["FunctionPoints"]["end_x"])
        == bits(struct.unpack_from("<d", points, len(points) - 16)[0]),
        "room endpoint",
    )


def check(candidate):
    cases = list(samples())
    need(
        Counter(tag for tag, _, _ in cases)
        == {"synthetic": 10, "stray": 8, "unclosed": 9},
        "case coverage",
    )
    stream = b"".join(
        (json.dumps(dict(text=s, x=bits(x), y=bits(y), flip=flip)) + "\n").encode()
        for _, (s, x, y, flip), _ in cases
    )
    result = BytesIO(
        subprocess.check_output([candidate.resolve()], input=stream, timeout=120)
    )
    linux, arm, receiver = Linux(), Arm(), Client()
    totals = Counter()
    changed = Counter()
    for i, (tag, (text, x, y, flip), recorded) in enumerate(cases):
        full = linux.corrected(text, x, y, flip)
        need(full == arm.corrected(text, x, y, flip), (i, "correction"))
        tok, points = linux.sample(full, x, y, flip)
        need((tok, points) == arm.sample(full, x, y, flip), (i, "ARM sampler"))
        need(
            json.loads(result.readline()) == [full, tok, len(points) // 16],
            (i, "candidate header"),
        )
        need(result.read(len(points)) == points, (i, "candidate points"))
        totals[tag] += len(points) // 16
        old = linux.corrected(balance(text)[2], x, y, flip)
        old_tokens, old_points = linux.sample(old, x, y, flip)
        if old_tokens != tok:
            changed[tag + " tokens"] += 1
        if old_points != points:
            changed[tag + " vectors"] += 1
        if recorded:
            clip, _ = receiver.sample(*recorded)
            need(
                clip
                and points.startswith(clip)
                and recorded[-1] in {x for x, _ in struct.iter_unpack("<dd", points)},
                (i, "receiver prefix"),
            )
            need(
                json.loads(recorded[2])["FunctionInfo"]["corrected_function"] == full,
                (i, "recorded text"),
            )
        if 3 <= i <= 5:
            check_room(text, x, full, points)
    need(not result.read(1), "unexpected trailing data")
    need(totals == {"synthetic": 18891, "stray": 61695, "unclosed": 60231}, totals)
    print(
        "ordinary correction: Linux, Android (Linux libm), candidate;",
        dict(totals),
        "points",
    )
    print("three sender/receiver cases; old stripping rule changes", dict(changed))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run with Python assertions enabled for the native oracles")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate", required=True, type=Path, help="built correction_paths example"
    )
    check(parser.parse_args().candidate)
