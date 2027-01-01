"""Reject ambiguous network methods and unchecked backend epilogues."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import broker_events_oracle as events
from broker_tick_return import CONNECTION, backend_epilogue, merged_events
from lan_tick_return import LAN, method
from player_machine import backend_process_entry


def epilogue(size):
    def op(mnemonic, text="", operands=None):
        return SimpleNamespace(mnemonic=mnemonic, op_str=text, operands=operands)

    code = [op("call"), op("add", f"rsp, {size:#x}", [None, SimpleNamespace(imm=size)])]
    code.extend(op("pop", name) for name in ("rbx", "r12", "r13", "r14", "r15", "rbp"))
    code.append(op("ret"))
    code[-1].address = 0x5000
    return code


class BrokerCases(unittest.TestCase):
    def test_inputs_checked_before_filtering_or_slicing(self):
        # Identically shaped results cannot distinguish these seven states.
        name = "fixtures/broker_events_truth.jsonl"
        raw = (events.ROOT / name).read_bytes()
        cases = [json.loads(line) for line in raw.splitlines()]
        names = [case["case"] for case in cases]
        first, last = names.index("Connecting"), names.index("Disconnected")
        self.assertEqual(last - first, 6)
        wrong = [row.copy() for row in cases]
        for row in wrong[first + 1:last + 1]:
            row["frames"] = wrong[first]["frames"]
        with TemporaryDirectory() as tmp, patch.object(events, "ROOT", Path(tmp)), \
                patch.object(events, "rows", return_value=cases):
            path = Path(tmp) / name
            path.parent.mkdir()
            path.write_bytes(raw)
            self.assertEqual(events.verified_rows(), cases)
            for changed in (wrong, [cases[1], cases[0], *cases[2:]], cases[:-1]):
                data = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                               for row in changed).encode()
                self.assertNotEqual(data, raw)
                path.write_bytes(data)
                with self.assertRaisesRegex(SystemExit, "differs from Linux ELF"):
                    events.verified_rows()
                self.assertEqual(path.read_bytes(), data)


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
    def test_backend_frame_requires_a_known_owner_and_callback_pair(self):
        direct = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::process"
        legacy = "gw2_rebuild::graphwar_backend::GraphwarBackend::process"
        old = (
            direct + "::<<gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer>::process, "
            "<gw2_rebuild::graphwar_root_node::GraphwarRootNode>::pump_live_backend_frame::{closure#0}>"
        )

        def find(*names):
            return backend_process_entry(SimpleNamespace(symbols=list(enumerate(names, 1))))

        for name in (legacy, direct, old):
            self.assertEqual(find(name), 1)
        self.assertIsNone(find(direct.replace("gw2_rebuild", "other"), legacy + "_events"))
        for names in ((old, direct), (legacy, direct), (old.replace("closure#0", "closure#1"),),
                      (old.replace("GraphwarReplayPlayer", "AnotherPlayer"),)):
            with self.subTest(names=names), self.assertRaises(AssertionError):
                find(*names)

    def test_v0_and_legacy_methods(self):
        for symbol in (f"<gw2_rebuild::{LAN}>::process", f"gw2_rebuild::{LAN}::process"):
            vm = SimpleNamespace(symbols=[(1, symbol), (2, symbol + "_events")])
            self.assertEqual(method(vm, LAN, "process"), 1)
            self.assertIsNone(method(vm, CONNECTION, "process", optional=True))
        vm = SimpleNamespace(symbols=[(3, f"gw2_rebuild::{CONNECTION}<S>::process")])
        self.assertEqual(method(vm, CONNECTION, "process", legacy_params="<S>"), 3)

    def test_old_and_specialized_transport_methods(self):
        client = "gw2_rebuild::" + CONNECTION
        buffer = "graphwar_stream_buffer::GraphwarStreamBuffer"
        read = f"<gw2_rebuild::{buffer}>::read_event"
        arg = "::<std::net::tcp::TcpStream>"
        for owner, operation, flags, names in (
            (CONNECTION, "process", dict(legacy_params=("<S>", "")),
             [f"{client}<S>::process", f"{client}::process", f"<{client}>::process"]),
            (buffer, "read_event", dict(generic=(arg, "")),
             [read + arg, read, f"gw2_rebuild::{buffer}::read_event"]),
        ):
            for name in names:
                vm = SimpleNamespace(symbols=[(2, name)])
                self.assertEqual(method(vm, owner, operation, **flags), 2)
            vm = SimpleNamespace(symbols=[(2, name) for name in names[:2]])
            with self.assertRaises(AssertionError):
                method(vm, owner, operation, optional=True, **flags)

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

    def test_owned_cursor_headers_and_two_increments(self):
        for slot, reg, limit in ((0xD8, "r12", "r14"), (0xF0, "r12", "r14"), (0xF8, "r14", "rbx")):
            first = reg == "r12"
            unlock = [
                ("xchg", "dword ptr [r14], eax" if first else "dword ptr [r15], eax"),
                ("cmp", "eax, 2"), ("je", "slow"),
            ]
            start = [("mov", f"rax, qword ptr [rsp + {slot:#x}]")]
            if first:
                start += [("cmp", "rax, -1"), ("je", "none"), ("mov", "rsi, r12")]
            else:
                start += [("movabs", "rcx, 0x8000000000000000"), ("cmp", "rax, rcx"),
                          ("jne", "0xb"), ("nop", "")]
            ops = (unlock if first else unlock * 2) + start
            ptr = len(ops)
            ops += [
                ("mov", f"{reg}, qword ptr [rsp + {slot + 8:#x}]"),
                ("mov", f"rcx, qword ptr [rsp + {slot + 16:#x}]"),
                ("lea", "rdx, [rcx + rcx*8]"), ("lea", f"rbp, [{reg} + rdx*8]"),
                ("add", f"{reg}, 0x48"), ("jmp", hex(ptr + 10)),
                ("add", f"{reg}, 0x48"), ("add", f"{limit}, 0x48"),
                ("cmp", f"{limit}, rbp"), ("je", "end"),
                ("mov", f"rsi, qword ptr [{reg} - 0x48]"),
            ]
            if first:
                ops += unlock + [("lea", "rdi, [rsp + 0x20]")]
            code = [SimpleNamespace(address=i, mnemonic=m, op_str=s) for i, (m, s) in enumerate(ops)]
            start, load, regs, _, offset = merged_events(code, True)
            self.assertEqual((start, load, regs, offset), (3 if first else 6, ptr + 10, (), slot))
            for i in [ptr - (1 if first else 2), *range(ptr, ptr + 11)]:
                wrong = code.copy()
                wrong[i] = SimpleNamespace(address=i, mnemonic="changed", op_str="changed")
                with self.subTest(slot=slot, index=i), self.assertRaises(AssertionError):
                    merged_events(wrong, True)

    def test_computed_sentinel_and_spilled_cursor_limit(self):
        unlock = [("xchg", "dword ptr [r15], eax"), ("cmp", "eax, 2"), ("je", "slow")]
        ops = [("movabs", "r13, 0x7fffffffffffffff")] + unlock + [
            ("lea", "rsi, [rbx + 0x18]"), ("lea", "rdi, [rsp + 0x108]"), ("call", "drain"),
        ] + [("nop", "")] * 6 + unlock + [
            ("mov", "rax, qword ptr [rsp + 0x108]"), ("lea", "rbp, [r13 + 1]"),
            ("cmp", "rax, rbp"), ("jne", "0x15"), ("nop", ""),
            ("mov", "r14, qword ptr [rsp + 0x110]"), ("mov", "rcx, qword ptr [rsp + 0x118]"),
            ("lea", "rdx, [rcx + rcx*8]"), ("lea", "rdx, [r14 + rdx*8]"),
            ("mov", "qword ptr [rsp + 0x48], rdx"), ("add", "r14, 0x48"), ("jmp", "0x20"),
            ("add", "r14, 0x48"), ("add", "r15, 0x48"),
            ("cmp", "r15, qword ptr [rsp + 0x48]"), ("je", "end"),
            ("mov", "rsi, qword ptr [r14 - 0x48]"),
        ]
        code = [SimpleNamespace(address=i, mnemonic=m, op_str=s) for i, (m, s) in enumerate(ops)]
        start, tag, regs, _, slot = merged_events(code, True, drain_call=code[6])
        self.assertEqual((start, tag, regs, slot), (18, 32, (), 0x108))
        for i in (*range(7), *range(13, 20), *range(21, 33)):
            bad = code.copy()
            bad[i] = SimpleNamespace(address=i, mnemonic="nop", op_str="")
            with self.subTest(index=i), self.assertRaises(AssertionError):
                merged_events(bad, True, drain_call=bad[6])
        for i in (4, 5, 7):
            with self.subTest(call=i), self.assertRaises(AssertionError):
                merged_events(code, True, drain_call=code[i])
        for i, operand in ((0, "r13, 0x8000000000000000"), (5, "rdi, [rsp + 0xf8]"),
                           (17, "rbp, [r12 + 1]"), (19, "0x16"),
                           (25, "qword ptr [rsp + 0x50], rdx"), (30, "r15, rbp")):
            bad = code.copy()
            bad[i] = SimpleNamespace(address=i, mnemonic=ops[i][0], op_str=operand)
            with self.subTest(operand=operand), self.assertRaises(AssertionError):
                merged_events(bad, True, drain_call=bad[6])

    def test_require_unlock_and_one_cursor(self):
        for direct in (True, False):
            code = self.code(direct)
            start, load, registers, _, offset = merged_events(code, direct)
            self.assertEqual(offset, 0xF8 if direct else None)
            self.assertEqual((start, load, len(registers)), (6, len(code) - 1, 0 if direct else 3))
            for wrong in (code[:-1], code[1:], code + [code[-1]], code[:5] + code[6:]):
                with self.assertRaises(AssertionError):
                    merged_events(wrong, direct)
            with self.assertRaises(AssertionError):
                merged_events(code, not direct)

    def test_connected_arm_unlocks_first_and_uses_minus_one(self):
        unlock = [("xchg", "dword ptr [r14], eax"), ("cmp", "eax, 2"), ("je", "slow")]
        batch = [
            ("mov", "rax, qword ptr [rsp + 0xd8]"), ("cmp", "rax, -1"), ("je", "none"),
            ("mov", "rbp, qword ptr [rsp + 0xe0]"), ("mov", "rcx, qword ptr [rsp + 0xe8]"),
            ("mov", "rsi, qword ptr [rbp - 0x48]"),
        ]
        code = [SimpleNamespace(address=i, mnemonic=op, op_str=text)
                for i, (op, text) in enumerate(unlock + batch + unlock + [("lea", "next")])]
        start, tag, regs, _, offset = merged_events(code, True)
        self.assertEqual((start, tag, regs, offset), (3, 8, (), 0xD8))
        for index, op, text in (
            (0, "xchg", "dword ptr [r15], eax"), (3, "mov", "rax, qword ptr [rsp + 0xc8]"),
            (4, "cmp", "rax, 0"), (5, "jne", "none"), (6, "mov", "rbp, qword ptr [rsp + 0xe8]"),
            (7, "mov", "rcx, qword ptr [rsp + 0xe0]"), (9, "xchg", "dword ptr [r15], eax"),
            (10, "cmp", "eax, 0"), (11, "jne", "slow"), (12, "mov", "next"),
        ):
            wrong = code.copy()
            wrong[index] = SimpleNamespace(address=index, mnemonic=op, op_str=text)
            with self.subTest(index=index), self.assertRaises(AssertionError):
                merged_events(wrong, True)
        for wrong in (code[:-1], code[1:], code[:8] + code[9:] + [code[8]], code + [code[8]]):
            with self.assertRaises(AssertionError):
                merged_events(wrong, True)
        with self.assertRaises(AssertionError):
            merged_events(code, False)

    def test_r14_can_bypass_drain_on_the_first_unlock(self):
        ops = [
            ("xchg", "dword ptr [r14], eax"), ("cmp", "eax, 2"), ("jne", "0x12"),
            ("mov", "rdi, r14"), ("call", "wake"), ("jmp", "0x12"),
            ("lea", "rsi, [r15 + 0x18]"), ("lea", "rdi, [rsp + 0x90]"), ("call", "read"),
            ("nop", ""), ("xchg", "dword ptr [r14], eax"), ("cmp", "eax, 2"), ("je", "slow"),
            ("mov", "rax, qword ptr [rsp + 0x90]"), ("movabs", "rcx, 0x8000000000000000"),
            ("cmp", "rax, rcx"), ("jne", "some"), ("mov", "rsi, qword ptr [rbp - 0x48]"),
            ("ret", ""),
        ]
        code = [SimpleNamespace(address=i, mnemonic=m, op_str=s) for i, (m, s) in enumerate(ops)]
        start, tag, _, _, offset = merged_events(code, True, drain_call=code[8])
        self.assertEqual((start, tag, offset), (13, 17, 0x90))
        for i in (0, 1, 2, 3, 5, 6, 7, 10, 11, 13, 14, 15, 17):
            with self.subTest(i=i), self.assertRaises(AssertionError):
                bad = code.copy()
                bad[i] = SimpleNamespace(address=i, mnemonic=ops[i][0], op_str="changed")
                merged_events(bad, True, drain_call=code[8])
        with self.assertRaises(AssertionError):
            merged_events(code, True, drain_call=code[4])
        code[2].op_str = code[5].op_str = "0x11"
        with self.assertRaises(AssertionError):
            merged_events(code, True, drain_call=code[8])

    def test_preloaded_sentinel_belongs_to_the_shorter_spill(self):
        code = self.code(True)
        code[6].op_str = "rax, qword ptr [rsp + 0xc8]"
        code[8].op_str = "rax, r14"
        saved = code.pop(7)
        saved.op_str = "r14, 0x8000000000000000"
        code.insert(0, saved)
        self.assertEqual(merged_events(code, True)[-1], 0xC8)
        for bad in (code[1:], [saved] + code, code[1:] + [saved]):
            with self.assertRaises(AssertionError):
                merged_events(bad, True)
        for index, key, text in ((0, "op_str", "r14, -1"), (7, "op_str", "rax, qword ptr [rsp + 0xf8]"),
                                 (8, "op_str", "rax, rcx"), (9, "mnemonic", "je")):
            old = getattr(code[index], key)
            setattr(code[index], key, text)
            with self.subTest(index=index), self.assertRaises(AssertionError):
                merged_events(code, True)
            setattr(code[index], key, old)

    def test_reject_changed_batch_and_tag(self):
        for direct in (True, False):
            for index in (3, 4, 6, -1):
                code = self.code(direct)
                code[index].op_str = "r11, -2"
                with self.assertRaises(AssertionError):
                    merged_events(code, direct)
