"""Only accept a standalone call followed by the verified stack cleanup."""
import unittest
from types import SimpleNamespace

from broker_tick_return import backend_epilogue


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
