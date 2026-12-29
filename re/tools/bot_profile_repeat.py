#!/usr/bin/env python3
"""Measure repeated Linux bot registration with fixed TLS inputs and no sockets.

Run real client constructors, direct add_computer_player calls and one final event
drain. Keep all profile requests pending across duplicate IDs and table growth.
Inject complete results through guest channels to check whether other bots
are affected by a repeated registration. Spawn, detach/retire and join use
synthetic handles. No live server is assumed to reuse IDs this way.
With --mac, also check named usize calls and execute the indexing instructions
after those calls on three supplied Mach-O slices.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

from bot_exit_receiver import Client, rows
from bot_result_pending import Pending
from bot_setup_delivery import unified_tls
from bot_slot_boundaries import TIERS
from bot_worker_entropy import Symbols
from game_client_oracle import HIGH
from linux_oracle import REF_DIR, SHA256, emu
from linux_oracle import _require as check
from player_machine import AX, DI, DX, IP, SI, SP, player_elf_machines, rustc_196
from state_callbacks_oracle import Probe
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE


class Original(Probe):
    seed_calls = 0

    def invoke(self, pc, *args, **kw):
        if pc == 0x517690:
            unified_tls(self)
            return self.invoke_sparse(pc, *args)
        return super().invoke(pc, *args, **kw)

    def entropy(self, u):
        check(u.reg_read(DI) == 318 and u.reg_read(DX) in (0, 32))
        self.seed_calls += int(u.reg_read(DX) == 32)
        return super().entropy(u)


class Player(Client):
    seed_calls = 0

    def host(self, u, name):
        if name == "syscall" and u.reg_read(DI) == 318:
            check(u.reg_read(DX) in (0, 32))
            self.seed_calls += int(u.reg_read(DX) == 32)
        return super().host(u, name)


def profile(m, p):
    tag = m.rq(p) - HIGH
    if tag == 66:
        check(m.u32(p + 8) == 0, "rank must be None")
        return tag, m.u32(p + 16), None
    check(tag in (59, 50, 52, 54), tag)
    cap, ptr, n = unpack("<3Q", m.rd(p + 8, 24))
    check(0 < n <= cap <= 32)
    return tag, m.u32(p + 32), m.rd(ptr, n)


def run(path, names):
    player = path is not None
    m = Player(path, 77) if player else Original(77)
    check(m.seed_calls == 0)
    if player:
        add = m.pick("::GraphwarComputerPlayerManager>::add_computer_player")
        bot = m.manager("computer_player_manager")
        lookup = m.one("rand::rngs::thread::thread_rng")
        returns = Symbols.returns(m, m, lookup)
        key = m.tls + m.pick(
            "::RandomState>::new::KEYS::{K#0}::{closure#1}::__RUST_STD_INTERNAL_VAL"
        )
        push, call = m.qadd, m.invoke
        people, labels = m.manager("player_manager"), m.manager("name_manager")
        idle = 3 if rustc_196(path) else 2**64 - 1
    else:
        push, call = 0x3D3530, m.invoke_sparse
        add, lookup, returns = 0x478FC0, 0x750180, [0x7501A9]
        key = m.tls + m.rq(0x9BA780)
        people, bot, labels = (m.managers[i] for i in (4, 18, 20))
        idle = 3
        names[:] = [m.rd(m.rq(p), m.rq(p + 8)) for p in range(0x959CD8, 0x959D78, 16)]
        check(len(set(names)) == 10)
    m.step(13, pack("<II", 7, 42))
    m.step(60, m.string("hello") + pack("<I", 7))

    def roster():
        [p] = rows(m, people + 24, 8)
        [n] = rows(m, labels + 24, 32)
        check((m.u32(p), m.u32(p + 4)) == (7, 42))
        check(m.u32(n) == 7 and m.rq(n + 24) == 5 and m.rd(m.rq(n + 16), 5) == b"hello")

    def data():
        out = {}
        for b in rows(m, bot + 24, 120):
            check(m.rq(b + 8) == idle)
            check(m.rq(b + 80) == m.rq(b + 72) == m.rq(b + 64) == 0)
            out[m.u32(b)] = unpack("<2Q4I", m.rd(b + 88, 32))
        check(len(out) == m.rq(bot + 48))
        return out

    roster()
    check(m.rq(bot + 56) == 155 and m.rq(bot + 64) == 45678 and not data())
    check(m.rq(key) == 170 and m.rq(key + 8) == 45678)
    calls, expected, events, words, changes = [], {}, [], [], []
    table_sites, rng_sites = set(), set()
    stream = None

    def bump(u, access, p, n, val, _):
        check(n == 8 and not calls and val == 171 + index)
        calls.append("seed+1")
        table_sites.add(u.reg_read(IP))

    def mark(u, pc, n, _):
        nonlocal stream
        if pc == lookup:
            check(data() == expected, "RNG lookup must follow registration")
            rng_sites.add(m.rq(u.reg_read(SP)))
            calls.append("lookup")
        elif pc in returns:
            here = u.reg_read(AX) + 16
            if stream is None:
                stream = here
            check(here == stream and m.rq(here - 16) == 2)
            check(m.rq(here + 0x100) == ((index - 1) % 32 + 1) * 2)
            calls.append("handle")
        else:
            check(pc == push and u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == 2**64 - 1)
            item = profile(m, u.reg_read(SI))
            events.append(item)
            calls.append(item[0])

    watch = [m.uc.hook_add(UC_HOOK_CODE, mark, begin=pc, end=pc) for pc in (lookup, *returns, push)]
    watch.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, bump, begin=key, end=key))
    m.uc.ctl_flush_tb()
    before = 0
    # Duplicates immediately after filling the 3- and 7-element maps.
    ids = [7, 7, 8, 9, 7, 10, 11, 12, 13, 7, 14, 15, 16] + [7] * 52
    observations = []
    for index, pid in enumerate(ids):
        tier = max(0, index - 1) % 6
        _, level, elite, limit = TIERS[tier]
        params = level, elite, 5, limit
        expected[pid] = (170 + index, 45678, *params)
        calls.clear()
        call(add, bot, pid, *params)
        check(calls == ["seed+1", "lookup", "handle", 59, 50, 52, 54, 66], calls)
        roster()
        check(data() == expected and m.rq(key) == 171 + index)
        check(m.seed_calls == 1 and m.rq(stream - 16) == 1)
        k = 2 * (index % 32 + 1)
        check(m.rq(stream + 0x100) == k)
        check(m.rq(stream + 0x130) == 4 * (index // 32 + 1))
        word = m.rq(stream + 4 * (k - 2))
        words.append(word)
        check(
            events[-5:]
            == [
                (59, pid, names[word % 10]),
                (50, pid, f"bot_{tier}".encode()),
                (52, pid, b"no_face"),
                (54, pid, b"no_hat"),
                (66, pid, None),
            ]
        )
        check(m.rq(m.queue + 48) == 5 * (index + 1) and m.rq(m.queue + 72) == 0)
        cap = m.rq(bot + 32) + 1
        if cap != before:
            changes.append((index + 1, pid, len(expected), cap))
            before = cap
        observations.append((cap, tuple(data())))
    for handle in watch:
        m.uc.hook_del(handle)
    check(changes == [(1, 7, 1, 4), (5, 7, 3, 8), (10, 7, 7, 16)])
    check(set(x % 10 for x in words) == set(range(10)))
    check(any((x & 0xFFFFFFFF) % 10 != x % 10 for x in words))
    check(len(table_sites) == len(rng_sites) == 1)
    if not player:
        check((table_sites, rng_sites) == ({0x479014}, {0x4790D9}))
    cap, ptr, head, length = unpack("<4Q", m.rd(m.queue + 24, 32))
    check(cap >= length and head < cap)
    check(events == [profile(m, ptr + 72 * ((head + i) % cap)) for i in range(length)])
    m.delivered.clear()
    call(m.pump if player else 0x3D3630, m.handler)
    check(m.rq(m.queue + 48) == m.rq(m.queue + 72) == 0)
    check([unpack("<Q", b[:8])[0] - HIGH for b in m.delivered] == [e[0] for e in events])
    check(data() == expected)
    check(m.seed_calls == 1 and m.rq(key) == 235)
    digest = sha256(pack("<65Q", *words)).hexdigest()
    check(digest == "a263cab03ca30d037fd5f03d1b5bad8a6371effac5109fc410eb38867a8f4d52", digest)
    roster()
    print("Hash/RNG", *(hex(next(iter(s))) for s in (table_sites, rng_sites)))
    print("growth", changes, "end", observations[-1], "seed requests", m.seed_calls)
    print("draws", "".join(str(n % 10) for n in words), digest)
    print("requests", len(events), "first five names", [e[2].decode() for e in events[:25:5]])
    return observations, events, words


class Group(Pending):
    """Check whether re-registering one ID changes other pending submissions."""

    def join(self, u):
        check(self.m.rd(u.reg_read(DI), 24) in self.handles_by_id.values())
        self.joins.append(self.m.rq(u.reg_read(DI) + 16))
        u.reg_write(DX, 0)
        return 0

    def run_group(self, path, count, duplicate, order):
        m, bot = self.m, self.manager
        add = m.pick("::GraphwarComputerPlayerManager>::add_computer_player") if path else 0x478FC0

        def add_bot(pid):
            self.invoke(add, bot, pid, 3, 10, 5, 5)
            check(m.rq(m.queue + 48) == 5)
            self.invoke(self.pump, m.handler)

        def bots():
            return {m.u32(b): b for b in rows(m, bot + 24, 120)}

        for pid in range(8, 7 + count):
            self.remote(13, pid, 42)
            self.remote(15, pid + 94, pid)
            add_bot(pid)
        check(tuple(bots()) == tuple(range(7, 7 + count)))
        check(m.rq(bot + 32) == 7 and m.rq(bot + 40) == 7 - count)
        self.handles_by_id = {}
        channels = {}
        active = {7: b"3.00", 10: b"4.00", 11: b"5.00"}
        for i, pid in enumerate(active):
            m.wr(self.ev, pack("<QII", HIGH + 43, pid, pid + 94).ljust(72, b"\0"))
            self.invoke(self.queue, m.queue + 24, self.ev)
            self.invoke(self.pump, m.handler)
            check(len(self.jobs) == i + 1 and self.jobs[-1][0] == (pid, pid + 94, 3, 10, 5, 5))
            check(m.rq(bots()[pid] + 16) == self.channel)
            channels[pid] = self.channel
            self.handles_by_id[pid] = self.handle
            self.deliver(3.0 + i)
            if pid == 7:
                self.watch = dict(self.sent)

        self.sites.clear()
        old = bots()
        grown = count == 7 and duplicate is not None
        replaced = duplicate == 7
        if duplicate:
            lookup = m.one("rand::rngs::thread::thread_rng") if path else 0x750180
            before_name = []

            def ready(u, pc, size, _):
                # A discarded result is gone before the name lookup, not at the next tick.
                before_name.append(m.rq(bot + 32))
                check(m.rq(channels[7] + 0x188) == int(not replaced))
                check(self.handles == ([301] if replaced else []))
                check(self.freed == (["tokens0", "tokens1", "population"] if replaced else []))
                check(m.rq(m.queue + 48) == 0)

            hook = m.uc.hook_add(UC_HOOK_CODE, ready, begin=lookup, end=lookup)
            m.uc.ctl_flush_tb()
            add_bot(duplicate)
            m.uc.hook_del(hook)
            check(before_name == [15 if grown else 7])
        current = bots()
        check(tuple(current) == ((7, 8, 9, 11, 12, 13, 10) if grown else tuple(old)))
        check(m.rq(bot + 32) == (15 if grown else 7))
        for pid, p in channels.items():
            check(m.rq(p + 0x188) == int(pid != duplicate))
            if pid != duplicate:
                check((old[pid] != current[pid]) == grown)
                check(m.rd(current[pid] + 8, 40) == pack("<QQ", 1, p) + self.handles_by_id[pid])
        check(self.handles == ([301] if replaced else []))
        check(self.freed == (["tokens0", "tokens1", "population"] if replaced else []))
        if not path and replaced:
            check(self.sites == ["0x4790a0", "0x4790ba", "0x4790c4", "0x404df0", "0x4790ce"])
        m.wr(self.ev, pack("<QQ", HIGH, 1))
        self.invoke(self.tick, bot, self.ev)
        cap, buf, head, n = unpack("<4Q", m.rd(m.queue + 24, 32))
        check(n == len(order) * 2 and n <= cap and m.rq(m.queue + 72) == 0)
        for i, pid in enumerate(order):
            p = buf + 72 * ((head + 2 * i) % cap)
            f = buf + 72 * ((head + 2 * i + 1) % cap)
            check((m.rq(p) - HIGH, m.u32(p + 32), m.rq(p + 24)) == (34, pid, 4))
            check(m.rd(m.rq(p + 16), 4) == active[pid])
            check((m.rq(f) - HIGH, m.u32(f + 8)) == (32, pid))
        check(self.joins == [301 + list(active).index(pid) for pid in order])
        for pid, b in bots().items():
            check(m.rq(b + 8) == self.idle)
            check([m.u32(s) for s in rows(m, b + 56, 88)] == ([pid + 94] if pid in order else []))
        self.invoke(self.pump, m.handler)
        check(self.poll() == [], "worker answer submitted twice")
        print(
            count,
            "bots, replace",
            duplicate,
            "buckets",
            m.rq(bot + 32) + 1,
            "update/fire",
            order,
            "joins",
            self.joins,
            "detach_or_retire",
            self.handles,
        )


def cases(path, names):
    result = run(path, names)
    for count, duplicate, order in (
        (6, 8, (7, 10, 11)),
        (7, None, (7, 10, 11)),
        (7, 8, (7, 11, 10)),
        (7, 7, (11, 10)),
    ):
        gc.collect()
        with patch("bot_result_order.Probe", Original):
            # Reuse the pending-result harness with one TLS area for the reference client.
            group = Group(path)
        group.run_group(path, count, duplicate, order)
    return result


def mac(names):
    from bot_profile_sites import REMOTE
    from macos_closures import direct_calls
    from macos_history import load
    from macos_machine import MachMachine
    from unicorn.arm64_const import UC_ARM64_REG_X22, UC_ARM64_REG_X24
    from unicorn.x86_const import UC_X86_REG_R12, UC_X86_REG_R14

    history = load()[0]
    for version, arch, site, target, stop, table in (
        ("2.0.60", "arm64", 0x93044, 0x7F79C, 0x93070, 0x7090F0),
        ("2.0.57", "arm64", 0xD6CBC, 0xC371C, 0xD6CE8, 0x704DB8),
        ("2.0.57", "x86_64", 0x135CA8, 0x120430, 0x135CDB, 0x769578),
    ):
        image = history[version][arch]
        check((site, target) in direct_calls(image, image.one(REMOTE)))
        check([s for s, vs in image.names.items() if target in vs] == ["rand::random::<usize>"])
        m = MachMachine(image)
        ptr, length = (
            (UC_ARM64_REG_X24, UC_ARM64_REG_X22) if m.arm else (UC_X86_REG_R14, UC_X86_REG_R12)
        )
        # The random function's return is supplied here. Run only the indexing code.
        for word in [*range(10), 10, 2**32, 2**63, 2**64 - 1]:
            m.uc.reg_write(m.result, word)
            m.uc.emu_start(site + (4 if m.arm else 5), stop, count=20)
            check(m.uc.reg_read(m.pc) == stop)
            a, n = m.uc.reg_read(ptr), m.uc.reg_read(length)
            check(0 < n <= 12 and pack("<QQ", a, n) == m.rd(table + 16 * (word % 10), 16))
            check(m.rd(a, n) == names[word % 10])
        print(
            "Mac",
            version,
            arch,
            hex(site),
            "->",
            hex(target),
            "rand::random::<usize>",
            hex(table),
            "14 indices",
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, required=True)
    p.add_argument("--mac", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("the shared guest harness requires assertions, run without -O")
    check(set(player_elf_machines(args.player).values()) == {62})
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux", SHA256)
    names = []
    result = cases(None, names)
    if args.mac:
        mac(names)
    for path in args.player:
        gc.collect()
        check(cases(path, names) == result)
    print("PASS 65 registrations and four pending-worker controls per Linux image")


if __name__ == "__main__":
    main()
