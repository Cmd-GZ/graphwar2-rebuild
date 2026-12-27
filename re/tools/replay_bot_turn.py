#!/usr/bin/env python3
"""Compare slot 18 in replay and live clients using the registered TurnInfo callback.

Reuses replay_seek_tail's private 77-event snapshot and stops after the first
checkpoint. No sockets, engine, RNG workers or player-specific payload output.
A second TurnInfo goes straight through the actual FnMut slot on an empty bot
table. The live control constructs Some(addr), without connecting to a server.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from bot_exit_receiver import Client
from game_client_oracle import HIGH
from linux_oracle import LinuxOracle, _require as check
from player_machine import DI, SI
from replay_seek_tail import FILE, SAMPLE_HASH, Run
from state_callbacks_oracle import Probe

MASK = 2**64 - 1
METHODS = {
    "handle_entity_removed_event": (14, 0x47A520),
    "handle_turn_info_event": (43, 0x479520),
    "handle_tick": (0, 0x4785F0),
}

# Offsets from RcBox. +16 is the RefCell borrow word; +72 is bots.len().
EXPECTED = (
    ("r", 8, 5), ("w", 8, 6),
    ("r", 0, 1), ("w", 0, 2),
    ("r", 16, 0), ("w", 16, MASK),
    ("call", 24, 43), ("r", 72, 0),
    ("r", 16, MASK), ("w", 16, 0),
    ("r", 0, 2), ("w", 0, 1),
    ("r", 8, 6), ("w", 8, 5),
)


def target(m, path, method):
    return m.pick("::GraphwarComputerPlayerManager>::" + method) if path else METHODS[method][1]


def slot(m, client, rebuilt):
    manager = m.manager("computer_player_manager") - 24 if rebuilt else m.registry[17][-1]
    check(unpack("<4Q", m.rd(manager, 32)) == (1, 5, 0, manager), "slot 18 owner")
    check(m.rq(manager + 72) == 0, "expected an empty bot table")
    # GraphwarGameClient.event_handler.subscribers, then its nested ID map.
    [bucket] = [p for p in LinuxOracle.buckets(m, client + 16, 56) if m.rq(p) == 43]
    [entry] = list(LinuxOracle.buckets(m, bucket + 8, 24))
    env, table = unpack("<2Q", m.rd(entry + 8, 16))
    check(m.rq(env) == manager and m.rq(table + 8) == 8, "weak capture")
    body = m.rq(table + 32)
    if not rebuilt:
        check((table, body) == (0x959FC8, 0x47A6C0), "original TurnInfo vtable")
    return manager, env, body


def callback(m, client, path, old_noop):
    manager, env, body = slot(m, client, path)
    event = m.alloc(72)
    m.wr(event, pack("<QII", HIGH + 43, 7, 101) + bytes(56))
    trace = []

    def watch(uc, op, addr, width, value, _):
        check(width == 8, ("manager access width", addr - manager, width))
        if op == UC_MEM_READ:
            trace.append(("r", addr - manager, m.rq(addr)))
        else:
            trace.append(("w", addr - manager, value & MASK))

    def turn(uc, pc, size, _):
        check(uc.reg_read(SI) == event, "TurnInfo argument")
        trace.append(("call", uc.reg_read(DI) - manager, m.rq(event) - HIGH))

    fn = target(m, path, "handle_turn_info_event")
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, watch, begin=manager, end=manager + 95)
    m.uc.hook_add(UC_HOOK_CODE, turn, begin=fn, end=fn)
    m.uc.ctl_flush_tb()
    (m.invoke if path else m.invoke_sparse)(body, env, event)
    check(tuple(trace) == (EXPECTED[:1] if old_noop else EXPECTED), ("slot 18 TurnInfo trace", trace))
    check(unpack("<3Q", m.rd(manager, 24)) == (1, 5, 0), "handle or borrow leaked")
    return body


def trial(path, previous=False):
    live = Client(path, 77) if path else Probe(77)
    live_body = callback(live, live.client, path, False)
    del live
    gc.collect()

    run = Run(path)
    m = run.m
    records = []

    def enter(uc, pc, size, tag):
        receiver = uc.reg_read(DI)
        check(m.rq(receiver - 8) == MASK, "manager not exclusively borrowed")
        if tag:
            check(m.rq(uc.reg_read(SI)) == HIGH + tag, "unexpected event")
        records.append((tag, receiver))

    hooks = []
    for method, (tag, _) in METHODS.items():
        pc = target(m, path, method)
        hooks.append(m.uc.hook_add(UC_HOOK_CODE, enter, begin=pc, end=pc, user_data=tag))
    m.uc.ctl_flush_tb()
    run.open()
    for hook in hooks:
        m.uc.hook_del(hook)
    [row] = run.logs
    events = row["events"]
    check([i for i, _, _ in events] == list(range(70)), "first checkpoint injection")
    tags = Counter(t for _, t, _ in events)
    check((tags[43], tags[14], tags[10]) == (1, 1, 0), "TurnInfo/EntityRemoved/BotAdded input")
    manager, _, _ = slot(m, run.client, path)
    check({p for _, p in records} == {manager + 24}, "distinct receivers")
    observed = [t for t, _ in records]
    expected = [14] + ([] if previous else [43]) + [0] * 120
    check(observed == expected, ("replay callback order", Counter(observed)))
    body = callback(m, run.client, path, previous)
    check((live_body != body) == previous, "unexpected live/replay callback identity")
    label = "previous" if previous else ("player" if path else "original")
    print(f"{label} live={live_body:#x} replay={body:#x} first=70 remove=1 turn={observed.count(43)} tick=120")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", action="append", type=Path, default=[])
    parser.add_argument("--previous", action="append", type=Path, default=[])
    args = parser.parse_args()
    check(__debug__, "assertions required by replay_seek_tail")
    check(sha256(FILE.read_bytes()).hexdigest() == SAMPLE_HASH, "replay snapshot")
    trial(None)
    for paths, previous in ((args.player, False), (args.previous, True)):
        for path in paths:
            gc.collect()
            trial(path.resolve(strict=True), previous)


if __name__ == "__main__":
    main()
