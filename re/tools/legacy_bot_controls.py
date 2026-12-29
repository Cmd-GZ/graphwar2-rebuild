"""Require a unique launch and registry mapping in the Linux 1.96 search probe."""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import legacy_bot_sites as b
from bot_search_inputs import REF_CLOCK
from player_machine import player_elf_machines


@contextmanager
def reject(label, expected):
    try:
        yield
    except AssertionError as e:
        if expected not in str(e):
            raise
        print("rejected", label)
        return
    raise AssertionError(("unexpected acceptance", label))


def check(path):
    syms = b.Symbols(path)
    m = b.RequestRoom(path, 78901, first=77)
    turn = m.one(b.TURN)
    body = m.one(b.BOT_OLD + "computer_function_thread")
    direct = b.links(m, turn, body)
    managers = b.module_sites(m, turn)
    with patch.object(m, "symbols", list(reversed(m.symbols))):
        assert b.links(m, turn, body) == direct and b.module_sites(m, turn) == managers
    print("PASS reversed symbols", *map(hex, direct), len(managers), "getters")
    with reject("packed ABI", "unsupported legacy bot ABI"):
        b.resolve_bot(syms, REF_CLOCK, True)
    with patch.object(b, "rustc_196", return_value=False):
        with reject("wrong compiler", "unsupported legacy bot ABI"):
            b.resolve_bot(syms, REF_CLOCK, False)
    mixed = (turn, "<" + b.BOT_OLD[:-2] + ">::handle_turn_info_event")
    with patch.object(syms, "symbols", [*syms.symbols, mixed]):
        with reject("mixed worker names", "mixed bot symbols"):
            b.resolve_bot(syms, REF_CLOCK, False)
    slot = m.one(b.DROP)
    [vtable] = [v for v, p in m.relative_slots.items() if p == slot]
    with patch.dict(m.relative_slots, {vtable: 0}):
        with reject("missing drop", "spawn vtable"):
            b.links(m, turn, body)
    with patch.dict(m.relative_slots, {vtable + 24: body}):
        with reject("wrong vtable slot", "spawn shim"):
            b.links(m, turn, body)
    shim = m.rq(vtable + 24)
    traces = set(m.sites(b.BACKTRACE))
    [other] = [pc for _, _, pc in b.calls(m, shim) if pc in traces and pc != direct[1]]
    calls = b.calls

    def extra(vm, caller):
        yield from calls(vm, caller)
        if caller == other:
            yield None, None, body

    with patch.object(b, "calls", extra):
        with reject("ambiguous worker", "bot worker wrapper"):
            b.links(m, turn, body)
    types = b.RoomSymbols.legacy_module_types(m, count=20)
    swapped = {
        pc: ("GraphwarTeamManager" if n == "GraphwarLifeManager" else n)
        for pc, n in types.items()
    }
    with patch.object(b.RoomSymbols, "legacy_module_types", return_value=swapped):
        with reject("duplicate getter role", "bot managers"):
            b.module_sites(m, turn)
    print("PASS 7 rejected controls")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True)
    path = p.parse_args().player
    if not __debug__:
        p.error("run without -O")
    assert player_elf_machines([path]) == {path: 62} and b.rustc_196(path)
    check(path)
