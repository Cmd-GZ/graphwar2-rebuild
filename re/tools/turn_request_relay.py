#!/usr/bin/env python3
"""Run two first rooms up to the second simultaneous turn.

Relay the server's own five turn frames into the synthetic 22-module
client. Use the client's actual three request frames for the normal and
delayed cases. The BAC control reorders frames by hand. No real sockets.
"""

import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
from unittest.mock import patch

from turn_callback_order import FRAME, inspect
from turn_read_phase import DuringTick
from turn_registration_scene import load_profiles
from first_room_tail import (
    FIRST,
    SECOND,
    HELLO,
    HOST,
    V4,
    frame,
    frames,
    profile,
    entropy,
    Reference,
    Rebuild,
    subscriber_maps,
    StateOracle,
)
from linux_oracle import REF_DIR, ROOT, SHA256
from player_machine import player_elf_machines
from paired_turn_scene import relative, notifications, digest
import turn_input_cut as cut

HOOK = frame("TickRequest")
BOT = frame("FunctionFireRequest", player_id=232)
HUMAN = frame("FunctionFireRequest", player_id=229)
SHOT = frame("FunctionUpdateRequest", player_id=229, function="0")
SCHEDULE = {
    "ABC": ("ABC",),
    "A/BC": ("A", "BC"),
    "AB/C": ("AB", "C"),
    "A/B/C": ("A", "B", "C"),
    "BCA": ("BCA",),
    "B/CA": ("B", "CA"),
    "BC/A": ("BC", "A"),
    "B/C/A": ("B", "C", "A"),
    "manual": ("BAC",),
}


def ledger():
    raw = (ROOT / "fixtures/paired_turn_truth.jsonl").read_text().splitlines()
    expected = [json.loads(line)["rooms"][0] for line in raw]
    wrong = json.loads((ROOT / "fixtures/room_order_cases.json").read_bytes())
    assert [r["notifications"] for r in expected] == [168, 170]
    return list(
        zip(expected, [wrong["turn_case1_rebuilt"], wrong["turn"]], strict=True)
    )


def prefix(expression):
    return {
        2: frame("GameNameRequest", game_name="Test") + HELLO,
        6: frame("NewPlayerRequest", connection_id=228) + HOOK,
        12: profile(229, "yellow", "regular_eyes", "soldier_helmet", 0),
        28: frame("TurnModeChangeRequest"),
        39: frame("NewBotRequest", connection_id=228, level=3),
        45: profile(232, "bot_0", "no_face", "no_hat", None),
        59: frame("GameStartRequest"),
        66: FRAME["A"]
        + HOOK
        + frame("FunctionUpdateRequest", player_id=232, function=expression)
        + BOT,
        91: SHOT + SHOT + HUMAN + SHOT,
        95: frame("FunctionsCalculated"),
        126: HOOK,
        186: HOOK,
        246: HOOK,
        306: HOOK,
    }


def pieces(data):
    while data:
        end = int.from_bytes(data[:2], "big") + 2
        assert 2 < end <= len(data)
        yield data[:end]
        data = data[end:]


class Trial(DuringTick):
    def result(self):
        if self.text == b"cos(x)":
            return super().result()
        assert self.text == b"sin(abs(x))"
        m = self.m
        take = (lambda n: m.new(n, 8)) if self.player else m.alloc
        tokens = take(48)
        m.wr(tokens, cut.Q(14, 0, 13, 0, 0, 0))  # SIN ABS VAR_X
        pop = take(48)
        m.wr(pop, cut.Q(3, tokens, 3) + pack("<ddII", 12.5, 10.0, 1, 0))
        arg = m.alloc(24)
        m.wr(arg, cut.Q(1, pop, 1))
        if self.player:
            self.send.inject(m, self.sender, self.channel, arg)
        else:
            out = m.alloc(24)
            self.invoke(self.send, out, self.sender, arg)
            assert m.rq(out) == 1 << 63


def client(path, reg, turn, expr, fast, seed, profile):
    parts = list(pieces(turn))
    tags = [next(iter(e)) for e in frames(turn)]
    assert tags == [
        "TurnCountInfo",
        "TurnInfo",
        "TurnInfo",
        "EndOfTurnInfo",
        "GameStateInfo",
    ]
    assert parts[-1] == cut.WAIT
    exp = dict(FRAME, B=frame("FunctionUpdateRequest", player_id=232, function=expr))
    trial = Trial(reg, path, seed, frames=exp, text=expr.encode(), profile=profile)
    # Only adjust the expected function bytes and the server's deadline field.
    with (
        patch.object(cut, "FIRST", b"".join(parts[:-1])),
        patch.object(cut, "BC", exp["B"] + exp["C"]),
    ):
        if fast is None:
            # Deliver the last byte at the worker poll in Tick 3.
            # Determine the order from actual client writes.
            _, turns, observed, *_ = trial.run("P", len(cut.WAIT) - 1)
        else:
            turns, observed, _ = trial.inspect(
                cut.CASES["split_group" if fast else "split_slow"]
            )
    inspect(observed, turns, exp)
    by_frame = {v: k for k, v in exp.items()}
    groups = tuple(
        "".join(by_frame[p] for p in pieces(block)) for block in turns if block
    )
    order = "".join(groups)
    assert order in ("ABC", "BCA")
    raw = dict(zip(order, pieces(b"".join(turns)), strict=True))
    assert raw == exp
    return raw, groups, turns


def room(path, profile):
    if path is None:
        with patch.object(StateOracle, "entropy", entropy):
            m = Reference(SECOND, first=FIRST)
    else:
        m = Rebuild(path, SECOND, first=FIRST)
    ids = sorted(i for _, r in subscriber_maps(m).values() for i in r)
    assert ids == profile["ids"]["server"]
    assert m.u32(m.ident) == profile["ids"]["client_new"][0]
    # This guest has no client thread. Reserve its recorded 120 numbers
    # in the host counter. The client guest independently allocates those IDs.
    (accept,) = profile["ids"]["accept"]
    m.wr(m.ident, pack("<I", accept))
    return m


def one(host, guest, reg, case, passed, failed, name, profile):
    m = room(host, profile)
    first, second = passed["functions"]
    late = 155 + passed["next_turn"]
    packets = prefix(first)
    if late < 306:
        del packets[306]
    commands = []
    notices = []
    output = []

    def step(t, data=b""):
        commands.extend(
            [k, v]
            for o in frames(data)
            for k, v in o.items()
            if k.startswith("Function")
        )
        m.drive(t, [(HOST, V4)] if t == 1 else [], data)
        assert not any(m.bufs.values()) and not set(m.writes) - {HOST}
        raw = m.writes.get(HOST, b"")
        output.append((t, raw))
        notices.extend(
            dict(dir="tx", role="server#1", raw=p[2:].decode()) for p in pieces(raw)
        )
        return raw

    # Advance sparse server ticks, including both effect deadlines.
    for t in sorted({1, 155, 209, late - 60, late - 1, *packets}):
        step(t, packets.get(t, b""))
    turn = step(late)
    assert frames(turn)[3]["EndOfTurnInfo"]["end_of_turn_tick"] == late + 3600
    if name in ("poll1", "poll3"):
        seed = {"poll1": 1, "poll3": 3}[name]
        requests, groups, turns = client(guest, reg, turn, second, None, seed, profile)
        fast = "".join(groups) == "BCA"
        assert fast == (seed == 3)
        assert groups == (("BC", "A") if fast else ("ABC",))
    else:
        fast = name.startswith("B")
        groups = SCHEDULE[name]
        requests, _, turns = client(
            guest, reg, turn, second, fast, 1 if len(groups) == 1 else 3, profile
        )
    if name != "manual":
        # Only the negative control permutes complete requests after the write.
        assert "".join(requests) == "".join(groups)
    step(late + 1)
    for t, codes in enumerate(groups, late + 5):
        raw = step(t, b"".join(requests[k] for k in codes))
        got = []
        for event in frames(raw):
            if "FunctionFire" in event:
                assert event == {"FunctionFire": {"soldier_id": 234}}
                got.append("C")
            else:
                data = event["FunctionInfo"]
                got.append(
                    {(230, ""): "A", (234, second): "B"}[
                        data["owner_id"], data["function"]
                    ]
                )
                assert data["corrected_function"] is None
        assert "".join(got) == codes
    assert not step(late + 8)
    entries = notifications(notices, 1)
    (active,) = {v["active_tick"] for k, v in entries if k == "FunctionActive"}
    assert (
        active == 155
        and len(entries) == passed["notifications"]
        and len(commands) == 11
    )
    sig = dict(commands=digest(commands), sha256=digest(relative(entries, active)))
    if name == "manual":
        assert all(sig[key] not in (passed[key], failed[key]) for key in sig)
    else:
        expected = failed if fast else passed
        assert all(sig[key] == expected[key] for key in sig), (case, name, sig)
    print(
        "checked",
        case,
        name,
        sig["commands"][:12],
        sig["sha256"][:12],
        len(entries),
        flush=True,
    )
    # The two sides can have different machine-code layouts. Compare both
    # directions byte for byte before any normalization of the history digest.
    return turns, list(requests.items()), output


def run(host, guest, reg, profiles):
    for case, (passed, failed) in enumerate(ledger(), 1):
        for name in (*SCHEDULE, "poll1", "poll3"):
            profile = profiles[(case - 1) * 2]
            assert (profile["case"], profile["target"]) == (case, "original")
            yield one(host, guest, reg, case, passed, failed, name, profile)
            gc.collect()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument(
        "--observed",
        type=Path,
        required=True,
        help="local output of turn_registration_scene.py",
    )
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", nargs="+", type=Path, required=True)
    p.add_argument(
        "--mixed",
        action="store_true",
        help="also pair original and rebuilt code in both directions",
    )
    args = p.parse_args()
    if set(player_elf_machines(args.player).values()) != {62}:
        p.error("expected Linux x86-64 player libraries")
    if not __debug__:
        p.error("requires assertions")
    assert (
        sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest() == SHA256
    )
    reg = cut.registrations()
    profiles = load_profiles(args.observed)
    result = list(run(None, None, reg, profiles))
    assert len(result) == 22
    print("PASS", len(result), "host original client original", flush=True)
    for path in args.player:
        for host, guest in (
            [(path, path), (path, None), (None, path)] if args.mixed else [(path, path)]
        ):
            assert list(run(host, guest, reg, profiles)) == result
            print(
                "PASS",
                len(result),
                "host",
                "player" if host else "original",
                "client",
                "player" if guest else "original",
                sha256(path.read_bytes()).hexdigest(),
                flush=True,
            )
