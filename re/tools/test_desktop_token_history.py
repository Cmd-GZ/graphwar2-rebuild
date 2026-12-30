"""Synthetic controls for desktop token entry and call classification."""

from struct import pack
import unittest

import desktop_token_history as history


class TokenHistory(unittest.TestCase):
    def test_symbols_must_contain_the_whole_method_and_owner(self):
        names = [f"_ZN{history.LEGACY}{len(k)}{k}17h0123456789abcdefE.llvm.111" for k in history.KEYS]
        rows = [(name, pc) for pc, name in enumerate(names)]
        self.assertEqual(history.named(rows), dict(zip(history.KEYS, range(3))))
        for fake in (names[0].replace("MathFunction", "MeshFunction"), names[0] + "extra"):
            with self.assertRaises(ValueError):
                history.named([(fake, 0), *rows[1:]])
        with self.assertRaises(ValueError):
            history.named(rows + [rows[0]])

    def test_stripped_roles_require_a_single_binary_fold_edge(self):
        valid = {1: [], 2: [2, 2, 2], 3: [3, 3, 3, 1]}
        self.assertEqual(history.infer_roles(valid), dict(zip(history.KEYS, range(1, 4))))
        for broken in ({**valid, 2: [2, 2, 2, 1]}, {**valid, 3: [3, 3, 3, 1, 1]}, {**valid, 4: [4]}):
            with self.assertRaises(ValueError):
                history.infer_roles(broken)

    def test_table_bytes_are_not_code(self):
        # LEA loads the table, followed by a return. The signed entries all target the return.
        prefix = bytes.fromhex("48 8d 05 01 00 00 00 c3")
        for n in (12, 18):
            good = prefix + pack("<i", -1) * n + b"\x90"
            code = history.mac_intel(good, 0, len(good))
            self.assertEqual([op.mnemonic for op in code], ["lea", "ret"])
            for bad in (good[:8] + pack("<i", -2) + good[12:], good[:-1] + b"\xcc"):
                with self.assertRaises(ValueError):
                    history.mac_intel(bad, 0, len(bad))

    def test_tail_jump_returns_to_the_outer_caller(self):
        t, r, s = history.KEYS
        points = {t: 64, r: 0, s: 32}

        def ins(pc, target, opcode=0xe8):
            return pack("<Bi", opcode, target - (pc + 5))

        for win, op in ((True, 0xe8), (False, 0xe9)):
            calls = b"".join(ins(pc, 0) for pc in (0, 5, 10))
            bodies = {r: history.decode(calls + ins(15, 64, op), 0), s: history.decode(ins(32, 64), 32)}
            _, returns, _ = history.transfers(points, bodies, True, win, False)
            self.assertEqual(returns, (20,) * 5 if win else (5, 10, 5, 10, history.td.END))
            with self.assertRaises(ValueError):
                history.transfers(points, bodies, True, not win, False)
            with self.assertRaises(ValueError):
                history.transfers(points, bodies, False, win, False)


if __name__ == "__main__":
    unittest.main()
