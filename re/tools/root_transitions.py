#!/usr/bin/env python3
"""Compare Linux root process from the backend poll to the logger boundary.

Use real client registries and the real campaign gate. Mock persistent storage,
engine calls and shutdown. Popup requests miss a map containing only MainMenu. The disconnect
case covers the outer dispatch only, not the individual teardown borrows.
"""

import argparse
from collections import Counter
from itertools import product
from pathlib import Path

from campaign_join import screen_hash
from campaign_root import HIGH, MAX, Trial, check, field, function_insns, single, words
from capstone.x86_const import X86_OP_IMM, X86_REG_RAX
from linux_oracle import SHA256
from player_machine import DI, DX, IP, SI, SP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import x86_const as regs


class Transition(Trial):
    def __init__(self, path):
        super().__init__(path)
        m = self.m
        self.client_word = m.rq(self.be + 0x1F8)
        self.panel, self.guard, self.plane = (m.alloc(64) for _ in range(3))
        m.wr(self.guard, bytes(64))
        m.wr(self.panel, words(1, 1, 0))
        m.wr(self.root + self.mode - 0x3C, words(self.panel))
        self.route = "setup"
        self.key = b"level_4"
        self.buf = m.alloc(len(self.key))
        m.wr(self.buf, self.key)
        self.initial = words(len(self.key), self.buf, len(self.key))
        m.wr(self.slot, self.initial)
        self.trace(self.after_gate["setup"], "return", self.returned)
        if self.orig:
            self.poll = 0x3A6B74
            self.registers = {
                regs.UC_X86_REG_RBX: self.root,
                regs.UC_X86_REG_RBP: self.frame + 0x1000,
            }
            self.root_spill = 0xA8
            self.absent = 8
            self.setup_store = 0x3A8A09
            # Gate.lookup only admits shared backend reads. The independent
            # disconnect reason lookup also enters this getter under a writer.
            m.traces[0x46BE70].remove(m.lookup)
            self.hook(0x409C50, "bind", self.bind)
            self.hook(0x4BDED0, "clear", self.clear)
            self.hook(m.rq(0x9BA7E8), "release", self.release)
            self.hook(0x3DA130, "update", self.update)
            for pc in (0x516370, 0x5215A0, 0x521930, 0x5151B0):
                m.hook_funcs[pc] = lambda u: None
            self.trace(0x3A73D2, "label", self.label)
        else:
            self.player_sites()
            m.wr(self.be + 0x128, words(MAX - 1))
        self.screen_map()
        self.polling = False
        for addr, label in (
            (self.be + 16, "backend"),
            (self.mods + 16, "modules"),
            (self.gsm + 16, "guard"),
            (self.gsm, "rc"),
            (self.gsm + 0x138, "state"),
        ):
            read = label == "state"
            m.uc.hook_add(
                UC_HOOK_MEM_READ if read else UC_HOOK_MEM_WRITE,
                self.poll_access,
                label,
                begin=addr,
                end=addr if read else addr + 7,
            )
        m.uc.ctl_flush_tb()

    def poll_access(self, u, kind, addr, n, value, label):
        if not self.polling:
            return
        if label == "state":
            check(n == 1)
            value = self.m.rq(self.gsm + 16)
        else:
            check(n == 8)
            if label == "rc":
                value -= self.old_count
        self.poll_events.append((label, value))

    def check_poll(self, cur, before=False):
        # End the scope on the first previous-state read. A later disconnect
        # can acquire the same manager again to collect the reason.
        check(not self.polling)
        expected = [("backend", 1)]
        if cur != 8:
            expected += [("modules", 1), ("rc", 1), ("modules", 0)]
            if before:
                expected += [("guard", 1), ("state", 1), ("backend", 0), ("guard", 0)]
            else:
                expected.append(("state", 0))
            expected.append(("rc", 0))
        if cur == 8 or not before:
            expected.append(("backend", 0))
        check(self.poll_events == expected, ("poll", self.poll_events, expected))

    def screen_map(self):
        # A single unrelated entry forces each guest to hash its actual
        # popup name without requiring a live CanvasItem.
        m = self.m
        table = self.root + self.mode - 0xCC
        pc = 0x47DAA0 if self.orig else screen_hash(m, self.process)
        p = m.alloc(8)
        m.wr(p, b"MainMenu")
        m.wr(table + 32, words(12345, 45678))
        code = m.invoke(pc, table + 32, p, 8)
        ctrl = m.alloc(40 * 8 + 24) + 40 * 8
        m.wr(ctrl, bytes([255]) * 24)
        i = code & 7
        for offset in (0, 16):
            m.wr(ctrl + i + offset, bytes([code >> 57]))
        m.wr(ctrl - 40 * (i + 1), words(8, p, 8, 1, 1))
        m.wr(table, words(ctrl, 7, 6, 1))

        def popup(u, *_):
            if u.reg_read(DI) == table + 32:
                self.snap(m.rd(u.reg_read(SI), u.reg_read(DX)).decode())

        if self.orig:
            m.trace(pc, popup)
        else:
            popup_pc = m.pick("::GameStateTransitionHost>::on_show_pop_up")
            for addr in {pc, screen_hash(m, popup_pc)}:
                m.uc.hook_add(UC_HOOK_CODE, popup, begin=addr, end=addr)

    def player_sites(self):
        m = self.m
        proc = list(function_insns(m, self.process))

        # Start with the borrow of the backend immediately preceding the
        # client presence test. Reconstruct only the live input registers.
        none = single(
            (
                i
                for i in proc
                if i.mnemonic == "cmp"
                and field(i, self.mode + 1)
                and i.operands[1].type == X86_OP_IMM
                and i.operands[1].imm == 255
            ),
            "None comparison",
        )
        self.absent = none.operands[1].imm
        j = max(
            k
            for k, i in enumerate(proc)
            if i.address < none.address and i.mnemonic == "cmp" and field(i, 0x1F8)
        )
        load, limit, branch, inc, store, test = proc[j - 5 : j + 1]
        base = test.operands[0].mem.base
        check(
            load.mnemonic == "mov"
            and load.operands[0].reg == X86_REG_RAX
            and field(load, 16, base)
        )
        check(
            limit.mnemonic == "cmp"
            and limit.operands[0].reg == X86_REG_RAX
            and branch.mnemonic == "jae"
        )
        check(
            inc.mnemonic == "lea"
            and field(inc, 1, X86_REG_RAX)
            and store.mnemonic == "mov"
            and field(store, 16, base)
            and proc[j + 1].mnemonic == "je"
        )
        check(
            any(
                i.mnemonic == "movzx" and field(i, 0x138, X86_REG_RAX)
                for i in proc[j : proc.index(none)]
            )
        )
        self.poll = load.address

        def reg(n):
            return getattr(regs, "UC_X86_REG_" + load.reg_name(n).upper())

        self.registers = {
            reg(none.operands[0].mem.base): self.root,
            reg(base): self.be,
            reg(limit.operands[1].reg): HIGH - 1,
        }
        check(len(self.registers) == 3)

        # Different guard types can share the same drop code. Follow the
        # actual call after clear_state, not the first matching demangled name.
        calls = [
            i
            for i in proc
            if self.after_gate["setup"] <= i.address < self.setup_tail
            and i.mnemonic == "call"
        ]
        drop = calls[-1]
        check(drop.operands[0].type == X86_OP_IMM)
        release = drop.operands[0].imm
        check(
            any(
                pc == release and "MutGuard<" in name and name.endswith(">::drop")
                for pc, name in m.symbols
            )
        )
        self.hook(m.pick("::GraphwarPlane>>::bind_mut"), "bind", self.bind)
        self.replace(
            m.pick("::GraphwarPlane> as core::ops::deref::DerefMut>::deref_mut"),
            self.deref,
        )
        self.hook(m.pick("::GraphwarPlane>::clear_state"), "clear", self.clear)
        self.hook(release, "release", self.release)
        self.hook(
            m.pick("::GraphwarPlayScreenControl>::update_end_game_pop_up"),
            "update",
            self.update,
        )
        self.hook(
            m.pick("::GameStateTransitionHost>::on_set_disconnected_label"),
            "label",
            self.label,
        )
        # Earlier players obtain the reason separately and allocate a
        # fallback message. Supply an empty string on this ABI only.
        reason = "::GameStateTransitionHost>::on_disconnect_reason"
        if any(sym.endswith(reason) for _, sym in m.symbols):
            self.replace(m.pick(reason), lambda u: m.wr(u.reg_read(DI), words(0, 1, 0)))

    def bind(self, u):
        check(u.reg_read(SI) == self.root + 0x28)
        self.guard_slot = u.reg_read(DI)
        self.m.wr(self.guard_slot, words(self.guard, self.plane, 0))

    def deref(self, u):
        check(u.reg_read(DI) == self.guard_slot)
        return self.plane

    def clear(self, u):
        check(u.reg_read(DI) == self.plane)

    def release(self, u):
        if self.orig:
            check(u.reg_read(SI) == self.guard + 16)
            self.m.wr(u.reg_read(DI), words(3))
        else:
            check(u.reg_read(DI) == self.guard_slot)

    def update(self, u):
        check(self.m.rq(self.panel + 16) == self.m.rq(self.be + 16) == MAX)
        check(u.reg_read(DI) == self.panel + 24 and u.reg_read(SI) == self.be + 0x1F8)

    def label(self, u):
        check(self.m.rq(self.be + 16) == 0)
        if self.orig:
            u.reg_write(IP, 0x3A7528)
        else:
            check(u.reg_read(DI) == self.root)
        if self.late_mode is not None:
            self.m.wr(self.prev - 1, bytes([self.late_mode]))

    def show(self, u):
        check(u.reg_read(DI) == self.root + (0x1638 if self.orig else 0))
        check(self.screen is None)
        self.screen = self.m.rd(u.reg_read(SI), u.reg_read(DX)).decode()

    def returned(self, u):
        # This hook runs before the first instruction following the real
        # call. Host mem_write does not trigger the guest write watcher.
        check(self.m.rd(self.prev, 1) == bytes([self.previous]))
        if self.late_prev is not None:
            self.m.wr(self.prev, bytes([self.late_prev]))

    def reads(self, u, kind, addr, n, value, *_):
        if addr <= self.prev < addr + n:
            self.polling = False
            self.snap("read")
        if addr <= self.prev - 1 < addr + n:
            self.snap("mode." + str(self.m.rd(self.prev - 1, 1)[0]))

    def sample(self, mode, old, cur, plane=True, late_prev=None, late_mode=None):
        m = self.m
        self.previous = old if old != 8 else self.absent
        self.late_prev, self.late_mode = late_prev, late_mode
        self.log, self.where, self.borrows, self.mod_borrows = [], [], [], []
        self.screen = None
        self.disconnected = self.dropped = False
        m.wr(self.prev - 1, bytes([mode, self.previous]))
        m.wr(self.root + 0x20, words(int(plane)))
        m.wr(self.be + 0x1F8, words(self.client_word if cur != 8 else 0))
        m.wr(self.gsm + 0x137, bytes([0, cur if cur != 8 else 0]))
        if self.root_spill is not None:
            m.wr(self.frame + self.root_spill, words(self.root))
        for reg, v in self.registers.items():
            m.uc.reg_write(reg, v)
        self.polling, self.poll_events = True, []
        if self.orig:
            m.invoke_sparse(self.poll, stack=self.frame)
        else:
            m.uc.reg_write(SP, self.frame)
            m.uc.emu_start(self.poll, m.RET_SENTINEL, timeout=5_000_000)
            check(m.uc.reg_read(IP) == m.RET_SENTINEL, hex(m.uc.reg_read(IP)))
        check(m.rd(self.prev, 1) == bytes([cur if cur != 8 else self.absent]))
        check(m.rd(self.slot, 24) == self.initial and self.pending is None)
        check(m.rq(self.gsm) == self.old_count and m.rq(self.rec) == self.rec_count)
        check(
            all(
                m.rq(k + 16) == 0
                for k in (
                    self.be,
                    self.mods,
                    self.gsm,
                    self.panel,
                    self.campaign,
                    self.rec,
                )
            )
        )
        check([v for _, v in self.borrows[:2]] == [1, 0], self.borrows)
        writes = [
            pc
            for pc, (event, *_) in zip(self.where, self.log)
            if event.startswith("prev.")
        ]
        check(writes == ([] if old == cur else [hex(self.setup_store)]), writes)
        if old != cur:
            check(self.log[-2][0].startswith("prev."))
        check(self.log[-1][0] == "end")
        return self.normalized(cur)

    def normalized(self, cur):
        events = []
        for event, _, prev, _ in self.log:
            if event == "show":
                event = self.screen
            if event.startswith("prev."):
                event = "write"
            # Exclude the disconnect implementation. Keep its mode reads,
            # label boundary, popup request and the final state byte.
            if cur == 7 and event in ("recorder", "replay", "client", "server"):
                continue
            if cur == 7 and event == "lookup" and events:
                continue
            events.append((event, 8 if prev == self.absent else prev))
        return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--before-scope",
        action="append",
        type=Path,
        default=[],
        help="negative control: the backend is released before the manager",
    )
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    check(__debug__, "assertions required by imported oracles")
    print("Linux original", SHA256)
    orig, player = Transition(None), Transition(args.player)
    before = [Transition(path) for path in args.before_scope]
    cases = list(product(range(5), range(9), range(9)))
    cases += [(mode, old, 1, False) for mode, old in product(range(5), range(9))]
    cases += [
        (1, 6, 1, True, 5),
        (1, 5, 1, True, 6),
        (2, 5, 7, True, None, 4),
        (4, 5, 7, True, None, 2),
    ]
    mismatch = Counter()
    counts, polls = Counter(), Counter()
    for case in cases:
        try:
            a, b = orig.sample(*case), player.sample(*case)
            orig.check_poll(case[2])
            player.check_poll(case[2])
            for vm in before:
                check(vm.sample(*case) == a, ("prior dispatch", case))
                vm.check_poll(case[2], before=True)
        except Exception:
            print("case", case, "original", orig.log, "player", player.log)
            raise
        if args.trace and (
            len(case) > 4 or case in ((1, 6, 1), (1, 8, 8), (2, 5, 6), (1, 7, 8))
        ):
            print("case", case)
            for vm in (orig, player, *before):
                print("poll", vm.poll_events)
                print(
                    " ".join(
                        f"{p} {e}({v})" for p, (e, _, v, _) in zip(vm.where, vm.log)
                    )
                )
        if len(case) == 3:
            counts.update(e for e, _ in a)
            polls["manager" if ("state", 0) in player.poll_events else "absent"] += 1
        if a != b:
            key = "normal" if len(case) < 5 else "injected"
            if mismatch[key] < 4:
                print("difference", case, "original", a, "player", b)
            mismatch[key] += 1
    print("original 405", dict(counts))
    check(polls == {"manager": 360, "absent": 45}, polls)
    print("poll 405", dict(polls), "negative controls", len(before))
    print(
        "405 transitions, 45 detached Setup, 2 previous + 2 mode injections",
        dict(mismatch),
    )
    check(not mismatch, mismatch)


if __name__ == "__main__":
    main()
