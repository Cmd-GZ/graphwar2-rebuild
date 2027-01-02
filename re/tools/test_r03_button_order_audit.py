"""Unit tests and negative controls for R03 §874 button field-order audit (-O -B safe)."""

import unittest

import r03_button_order_audit as bo


class TestR03ButtonOrderAudit(unittest.TestCase):
    def test_drop_preserving_order_count_and_invariants(self):
        orders = bo.drop_preserving_orders()
        self.assertEqual(len(orders), 1680)
        self.assertEqual(len(set(orders)), 1680)
        for ord_t in orders:
            pos = [ord_t.index(f) for f in bo.DROP_ORDER]
            self.assertEqual(pos, sorted(pos))
        # Layout pins rect < anim -> exactly half (840).
        layout_orders = [o for o in orders if o.index("rect") < o.index("anim")]
        self.assertEqual(len(layout_orders), 840)
        self.assertIn(bo.CANONICAL_DECL, layout_orders)

    def test_field_write_sequence_and_negative_controls(self):
        # Canonical Linux x86_64 original 0x4e3e00 store offsets:
        linux_orig = "80 70 78 38 40 48 88 90 68 50 58 00 18".split()
        self.assertEqual(bo.field_write_sequence(linux_orig), bo.CANONICAL_DECL)

        # Negative control 1: swapped animation_rect / long_press_animation (18 before 00).
        swapped_anim = "80 70 78 38 40 48 88 90 68 50 58 18 00".split()
        self.assertNotEqual(bo.field_write_sequence(swapped_anim), bo.CANONICAL_DECL)

        # Negative control 2: swapped pressed_at / long_press_duration (50 58 before 68).
        swapped_time = "80 70 78 38 40 48 88 90 50 58 68 00 18".split()
        self.assertNotEqual(bo.field_write_sequence(swapped_time), bo.CANONICAL_DECL)

        # Negative control 3: old declaration order from §874 (00 18 before 38..).
        old_decl = "80 70 78 00 18 38 40 48 50 58 68 88 90".split()
        self.assertNotEqual(bo.field_write_sequence(old_decl), bo.CANONICAL_DECL)

        # Negative control 4: unknown offset (e.g., unused +0x60 seconds payload) must be rejected.
        with self.assertRaises(ValueError):
            bo.field_write_sequence(["80", "60", "68"])

    def test_legacy_136b_windows_stores_and_negative_controls(self):
        # Windows 2.0.45..2.0.50 legacy 136B struct (shifted -8 on base..lpinp):
        legacy = bo.EXPECTED_SLICE_STORES["win_legacy"].split()
        self.assertEqual(bo.field_write_sequence(legacy, legacy_136b=True), bo.CANONICAL_DECL)
        # Negative control: legacy offsets rejected under modern 152B map (0x30 is unknown).
        with self.assertRaises(ValueError):
            bo.field_write_sequence(legacy, legacy_136b=False)
        # Negative control: swapped legacy rect/anim (18 before 0) fails canonical order.
        swapped = "68 70 30+38 40 78 80 60 48 50 18 0".split()
        self.assertNotEqual(bo.field_write_sequence(swapped, legacy_136b=True), bo.CANONICAL_DECL)

    def test_normalize_asm_body_detects_non_store_mutations(self):
        body_a = """
\t.cfi_startproc
\tpushq\t%rbx # comment
\tmovq\t%rdi, %rbx
\tcallq\tmk_str@PLT
\tmovq\t%rax, 136(%rbx)
\tretq
"""
        body_b = """
\tpushq\t%rbx
\tmovq\t%rdi,   %rbx
\tcallq\tmk_str@PLT
\tmovq\t%rax, 136(%rbx)
\tretq
"""
        body_mut = body_b.replace("callq\tmk_str@PLT", "callq\tother_fn@PLT")
        self.assertEqual(bo.normalize_asm_body(body_a), bo.normalize_asm_body(body_b))
        self.assertNotEqual(bo.normalize_asm_body(body_a), bo.normalize_asm_body(body_mut))
        with self.assertRaises(ValueError):
            bo.normalize_asm_body(".cfi_startproc\n.LBB0:\n")


if __name__ == "__main__":
    unittest.main()
