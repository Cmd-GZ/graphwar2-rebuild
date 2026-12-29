"""Synthetic checks for the Linux worker capture ABIs."""
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from player_machine import BotLaunch, BotResultSend, DX, Machine, R8, R9, SI, SP

TURN = "<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>::handle_turn_info_event"
DIRECT = TURN + "::{closure#2}"
NESTED = TURN + "::{closure#0}::{closure#0}"


def thread(name):
    return f"std::sys::backtrace::__rust_begin_short_backtrace::<{name}, ()>"


class Table:
    one, pick, sites = Machine.one, Machine.pick, Machine.sites

    def __init__(self, worker):
        self.symbols = [(0x800, thread(worker))]
        if worker == DIRECT:
            self.symbols.extend([
                (0x200, TURN), (0x280, "after"),
                (0x100, f"std::thread::lifecycle::spawn_unchecked::<{worker}, ()>"),
            ])
        else:
            self.symbols.extend([
                (0x200, TURN.replace("handle_turn_info_event", "turn_with_worker")),
                (0x300, TURN + "::{closure#0}"),
            ])


class LaunchTest(unittest.TestCase):
    def test_direct_and_nested(self):
        old = BotLaunch(Table(NESTED))
        self.assertEqual((old.turn, old.entry, old.thread), (0x200, 0x300, 0x800))
        self.assertEqual(old.job(None, SimpleNamespace(reg_read={DX: 123}.__getitem__)), 123)
        direct = BotLaunch(Table(DIRECT))
        self.assertEqual((direct.turn, direct.entry, direct.thread), (0x200, 0x100, 0x800))
        self.assertEqual(self.intercept(direct), 456)

    @staticmethod
    def intercept(launch, *, ret=0x245, op=0xE8, target=0x100, changed=None):
        regs = {SP: 0x500, DX: 0, R8: 0, R9: 0}
        if changed is not None:
            regs[changed] = 1
        call = struct.pack("<Bi", op, target - ret)
        vm = SimpleNamespace(rq={0x500: ret, 0x508: 456}.__getitem__,
                             rd=lambda addr, n: {(ret - 5, 5): call}[addr, n])
        return launch.job(vm, SimpleNamespace(reg_read=regs.__getitem__))

    def test_wrong_caller_target_or_builder(self):
        direct = BotLaunch(Table(DIRECT))
        for case in (dict(ret=0x200), dict(ret=0x280), dict(op=0xE9), dict(target=0x101),
                     dict(changed=DX), dict(changed=R8), dict(changed=R9)):
            with self.subTest(case=case), self.assertRaises(AssertionError):
                self.intercept(direct, **case)

    def test_outlined_builder(self):
        table = Table(DIRECT)
        builder = f"<std::thread::builder::Builder>::spawn_unchecked::<{DIRECT}, ()>"
        table.symbols.append((0x110, builder))
        with self.assertRaisesRegex(AssertionError, "typed worker launch"):
            BotLaunch(table)
        table.symbols.pop(-2)
        table.binary_file = "fixture.so"
        with patch("player_machine.rustc_196", return_value=False):
            launch = BotLaunch(table)
        with patch("player_machine.rustc_196", return_value=True):
            older = BotLaunch(table)
        ret = 0x245
        regs = {SP: 0x500, SI: 0x600, DX: 0x700}
        header = {0x500: ret, 0x600: 0, 0x610: (1 << 64) - 1}
        data = {(ret - 5, 5): struct.pack("<Bi", 0xE8, 0x110 - ret), (0x628, 1): b"\0"}
        vm = SimpleNamespace(rq=header.__getitem__, rd=lambda a, n: data[a, n])
        cpu = SimpleNamespace(reg_read=regs.__getitem__)
        self.assertEqual(launch.job(vm, cpu), 0x700)
        with self.assertRaisesRegex(AssertionError, "builder defaults"):
            older.job(vm, cpu)
        header[0x610] = 1 << 63
        self.assertEqual(older.job(vm, cpu), 0x700)
        with self.assertRaisesRegex(AssertionError, "builder defaults"):
            launch.job(vm, cpu)
        header[0x610] = (1 << 64) - 1
        for obj, key, value in (
            (regs, DX, 0), (regs, SI, 0), (regs, DX, 0x610), (regs, DX, 0x703),
            (header, 0x600, 1), (header, 0x610, 0), (data, (0x628, 1), b"\x01"),
            (data, (ret - 5, 5), struct.pack("<Bi", 0xE8, 0x100 - ret)),
        ):
            with self.subTest(key=key, value=value):
                old, obj[key] = obj[key], value
                with self.assertRaises(AssertionError):
                    launch.job(vm, cpu)
                obj[key] = old

    def test_missing_duplicate_or_mixed_workers(self):
        for extra in (None, DIRECT, NESTED):
            table = Table(DIRECT)
            if extra:
                table.symbols.append((0x900, thread(extra)))
            else:
                table.symbols[0] = (0x800, thread(TURN + "::{closure#1}"))
            with self.subTest(extra=extra), self.assertRaisesRegex(AssertionError, "backtrace entry"):
                BotLaunch(table)


if __name__ == "__main__":
    unittest.main()


class WorkerResultTest(unittest.TestCase):
    @staticmethod
    def sender(legacy, direct):
        image = SimpleNamespace(symbols=[], binary_file="test")
        with patch("player_machine.worker_entry", return_value=0x123), \
             patch("player_machine.rustc_196", return_value=legacy), \
             patch("player_machine._bot_mailbox_call", return_value=(7, 12, 23, direct)):
            return BotResultSend(image)

    def test_list_deadline_depends_on_compiler(self):
        image = SimpleNamespace(rq={17: 12}.__getitem__)
        for legacy, expected, wrong in ((True, 1_000_000_000, 0xffffffff), (False, 0xffffffff, 1_000_000_000)):
            with self.subTest(legacy=legacy):
                send = self.sender(legacy, True)
                regs = {SP: 17, SI: 51, R8: expected}
                uc = SimpleNamespace(reg_read=regs.__getitem__)
                send.check_args(image, uc, 51)
                regs[R8] = wrong
                with self.assertRaisesRegex(AssertionError, "bot send deadline"):
                    send.check_args(image, uc, 51)

    def test_direct_and_wrapped_injection(self):
        buf = struct.pack("<QQ", 1, 51)
        for legacy, expected in ((True, 1_000_000_000), (False, 0xffffffff)):
            for direct in (True, False):
                with self.subTest(legacy=legacy, direct=direct):
                    calls = []
                    send = self.sender(legacy, direct)
                    image = SimpleNamespace(
                        rd=lambda p, n: {(30, 16): buf}[p, n], alloc={32: 80, 24: 70}.__getitem__,
                        invoke=lambda *args: calls.append(args),
                    )
                    with patch.object(send, "check_result") as check:
                        send.inject(image, 30, 51, 64)
                        check.assert_called_once_with(image, 80 if direct else 70, None)
                    self.assertEqual(calls, [(23, 80, 51, 64, 0, expected) if direct else (23, 70, 30, 64)])
