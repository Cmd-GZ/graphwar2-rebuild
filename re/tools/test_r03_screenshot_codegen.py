"""Unit tests and negative controls for R03 §879 screenshot codegen audit (-O -B safe)."""

import unittest

import r03_screenshot_codegen as sc


SYNTH_ASM_196 = """
v1_is_some:
\tcmpb\t$0, 5576(%rdi)
\tmovl\t$0, 5576(%rbx)
.Lfunc_end0:
v2_if_let_mut:
\tcmpb\t$0, 5576(%rdi)
\tmovl\t$0, 5576(%rbx)
.Lfunc_end1:
v3_if_let_val:
\tcmpb\t$0, 5576(%rdi)
\tmovl\t$1, 5576(%rdi)
\tmovl\t$0, 5576(%rbx)
.Lfunc_end2:
v4_match_ref_mut = v2_if_let_mut
"""

SYNTH_IR = """
define void @v1_is_some(ptr %h) {
  %3 = load i32, ptr %2, align 4, !range !5
}
define void @v2_if_let_mut(ptr %h) {
  %3 = load i32, ptr %2, align 4, !range !5
}
define void @v3_if_let_val(ptr %h) {
  %3 = load i32, ptr %2, align 4, !range !5
}
"""

SYNTH_LOGGER_ASM = """
trait_path_owner:
\tmovq\t5808(%rbx), %rdi
.Lfunc_end0:
direct_after_escape:
\tmovq\t5808(%rbx), %rcx
\tincq\t(%rcx)
\tmovq\t5808(%rbx), %rdi
.Lfunc_end1:
"""


class TestR03ScreenshotCodegen(unittest.TestCase):
    def test_tag_classifier_positive_and_negative(self):
        res = sc.classify_tag_codegen(SYNTH_ASM_196, SYNTH_IR, "1.96.0")
        self.assertEqual(res["v1_is_some"]["asm_read_bytes"], 1)
        self.assertEqual(res["v4_match_ref_mut"]["symbol"], "v2_if_let_mut")

        # Negative control 1: 1.101.0 expects 4-byte cmpl, so 1-byte cmpb must fail.
        with self.assertRaises(ValueError):
            sc.classify_tag_codegen(SYNTH_ASM_196, SYNTH_IR, "1.101.0")

        # Negative control 2: 1.101.0 with 4-byte cmpl passes.
        asm_101 = SYNTH_ASM_196.replace("cmpb\t$0", "cmpl\t$1")
        res_101 = sc.classify_tag_codegen(asm_101, SYNTH_IR, "1.101.0")
        self.assertEqual(res_101["v2_if_let_mut"]["asm_read_bytes"], 4)

        # Negative control 3: extra tag store on v2_if_let_mut must be rejected.
        bad_store = SYNTH_ASM_196.replace(
            "v2_if_let_mut:\n\tcmpb\t$0, 5576(%rdi)\n",
            "v2_if_let_mut:\n\tcmpb\t$0, 5576(%rdi)\n\tmovl\t$1, 5576(%rdi)\n",
        )
        with self.assertRaises(ValueError):
            sc.classify_tag_codegen(bad_store, SYNTH_IR, "1.96.0")

    def test_logger_classifier_positive_and_negative(self):
        res = sc.classify_logger_codegen(SYNTH_LOGGER_ASM)
        self.assertEqual(res["trait_path_owner"]["logger_loads"], 1)
        self.assertEqual(res["direct_after_escape"]["logger_loads"], 2)

        # Negative control: missing second reload on direct_after_escape rejected.
        missing_reload = SYNTH_LOGGER_ASM.replace("\tmovq\t5808(%rbx), %rdi\n.Lfunc_end1:", ".Lfunc_end1:")
        with self.assertRaises(ValueError):
            sc.classify_logger_codegen(missing_reload)

        # Negative control: extra reload on trait_path_owner rejected.
        extra_reload = SYNTH_LOGGER_ASM.replace(
            "\tmovq\t5808(%rbx), %rdi\n.Lfunc_end0:",
            "\tmovq\t5808(%rbx), %rax\n\tmovq\t5808(%rbx), %rdi\n.Lfunc_end0:",
        )
        with self.assertRaises(ValueError):
            sc.classify_logger_codegen(extra_reload)


if __name__ == "__main__":
    unittest.main()
