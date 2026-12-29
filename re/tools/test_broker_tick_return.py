"""Reject ambiguous network methods and unchecked backend epilogues."""
import unittest
from types import SimpleNamespace

from broker_tick_return import CONNECTION, backend_epilogue, merged_events
from lan_tick_return import LAN, method


def epilogue(size):
    def op(mnemonic, text="", operands=None):
        return SimpleNamespace(mnemonic=mnemonic, op_str=text, operands=operands)

    code = [op("call"), op("add", f"rsp, {size:#x}", [None, SimpleNamespace(imm=size)])]
    code.extend(op("pop", name) for name in ("rbx", "r12", "r13", "r14", "r15", "rbp"))
    code.append(op("ret"))
    code[-1].address = 0x5000
    return code


class BrokerEpilogue(unittest.TestCase):
    def test_observed_player_frames(self):
        for size, delta in ((0x48, 0x80), (0x58, 0x90)):
            code = epilogue(size)
            self.assertEqual(backend_epilogue(code, code[0]), (0x5000, delta))

    def test_no_result_reads_or_other_exits(self):
        code = epilogue(0x48)
        use_result = SimpleNamespace(mnemonic="test", op_str="rax, rax")
        for bad in (code[:1], code[:-1], [*code[:1], use_result, *code[1:]],
                    [*code[:-1], use_result, code[-1]], [*code[:2], code[3], code[2], *code[4:]],
                    epilogue(0x50)):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                backend_epilogue(bad, bad[0])

class PlayerMethods(unittest.TestCase):
    def test_v0_and_legacy_methods(self):
        for symbol in (f"<gw2_rebuild::{LAN}>::process", f"gw2_rebuild::{LAN}::process"):
            vm = SimpleNamespace(symbols=[(1, symbol), (2, symbol + "_events")])
            self.assertEqual(method(vm, LAN, "process"), 1)
            self.assertIsNone(method(vm, CONNECTION, "process", optional=True))
        vm = SimpleNamespace(symbols=[(3, f"gw2_rebuild::{CONNECTION}<S>::process")])
        self.assertEqual(method(vm, CONNECTION, "process", legacy_params="<S>"), 3)

    def test_foreign_or_ambiguous_symbols(self):
        vm = SimpleNamespace(symbols=[(1, f"<another::{LAN}>::process")])
        with self.assertRaises(AssertionError):
            method(vm, LAN, "process")
        vm.symbols += [(2, f"<gw2_rebuild::{LAN}>::process"), (3, f"gw2_rebuild::{LAN}::process")]
        with self.assertRaises(AssertionError):
            method(vm, LAN, "process", optional=True)

class MergedEvents(unittest.TestCase):
    @staticmethod
    def code(connected_call):
        lock = "r15" if connected_call else "rcx"
        unlock = [("xchg", f"dword ptr [{lock}], eax"), ("cmp", "eax, 2"), ("je", "slow")]
        if connected_call:
            read = [
                ("mov", "rax, qword ptr [rsp + 0xf8]"),
                ("movabs", "rcx, 0x8000000000000000"),
                ("cmp", "rax, rcx"), ("jne", "some"),
                ("mov", "rsi, qword ptr [rbp - 0x48]"),
            ]
        else:
            read = [("cmp", "rbx, -1"), ("je", "none"), ("nop", ""),
                    ("mov", "rsi, qword ptr [r13 - 0x48]")]
        return [SimpleNamespace(address=i, mnemonic=op, op_str=text)
                for i, (op, text) in enumerate(unlock + unlock + read)]

    def test_require_unlock_and_one_cursor(self):
        for direct in (True, False):
            code = self.code(direct)
            start, load, registers, _ = merged_events(code, direct)
            self.assertEqual((start, load, len(registers)), (6, len(code) - 1, 0 if direct else 3))
            for wrong in (code[:-1], code[1:], code + [code[-1]], code[:5] + code[6:]):
                with self.assertRaises(AssertionError):
                    merged_events(wrong, direct)
            with self.assertRaises(AssertionError):
                merged_events(code, not direct)

    def test_reject_changed_batch_and_tag(self):
        for direct in (True, False):
            for index in (3, 4, 6, -1):
                code = self.code(direct)
                code[index].op_str = "r11, -2"
                with self.assertRaises(AssertionError):
                    merged_events(code, direct)
