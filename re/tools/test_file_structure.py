"""Regression cases for file_structure_plan §3.2 and §9.3."""
from collections import defaultdict
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import file_structure as fs


def skeleton(definitions, annotations=None):
    """Each entry gives one original function's Location lines and its rebuilt start."""
    path = "src/math_function.rs"
    anchors, names, qualified = {}, {}, {}
    refs = defaultdict(set)
    for index, (lines, start) in enumerate(definitions, 1):
        fn = f"f{index}"
        addr = 0x1000 * index
        anchors[addr] = {(path, line) for line in lines}
        for loc in anchors[addr]:
            refs[loc].add(addr)
        if start is not None:
            names[addr] = ("M", "T", fn, "")
            qualified[f"T::{fn}"] = [(path, start, f"T::{fn}")]
    rows, _, stats, *_ = fs.build_skeleton(
        anchors, refs, {path: len(refs)}, names, {}, {"math_function.rs": [path]},
        qualified, {}, {path}, 200, annot=annotations,
    )
    return rows, stats[0]


class FileOrderTest(unittest.TestCase):
    def test_play_screen_methods_resolve_to_the_same_owner_in_both_scanners(self):
        # A same-named offline method used to shadow the live controller.
        import function_coverage as fc

        module = "src/graphwar_play_screen_control.rs"
        owner = "GraphwarPlayScreenControl"
        methods = [name for _, ty, name, _ in fs.load_v2().values() if ty == owner]
        self.assertEqual(len(set(methods)), 9)
        methods += ["clear_state", "append_debug_text", "append_function_entry"]
        structure = fs.parse_rust_fns(Path(fs.REPO_ROOT) / module)
        coverage, _, _ = fc.scan_file(module)
        for method in methods:
            with self.subTest(method=method):
                qualified = f"{owner}::{method}"
                starts = [line for line, _, name in structure if name == qualified]
                self.assertEqual(len(starts), 1)
                self.assertEqual(starts, [
                    f.line for f in coverage if f.impl_type == owner and f.name == method
                    and f.has_body and not f.is_test
                ])

    def test_same_first_anchor_does_not_reward_the_address_tiebreak(self):
        for x, y in ((10, 20), (20, 10), (10, 10)):
            with self.subTest(x=x, y=y):
                _, s = skeleton([([1, 3], x), ([1, 2], y), ([6], 30)])
                self.assertEqual((s["lo_ties"], s["line_ties"]), (1, 0))
                self.assertEqual((s["adj"], s["adj_tot"]), (1, 1))
                self.assertEqual((s["eadj"], s["eadj_tot"]), (1, 1))
                self.assertEqual((s["inv"], s["inv_tot"]), (int(x > y), 3))

    def test_shared_parent_is_a_tie_and_does_not_bridge_neighbors(self):
        rows, s = skeleton([([1], 10), ([2], 10), ([3], 20)])
        self.assertEqual([r["verdict"] for r in rows], ["首个匹配", "复原同行", "顺序一致"])
        self.assertEqual((s["line_ties"], s["adj"], s["adj_tot"]), (1, 1, 1))

    def test_overlap_does_not_hide_reversed_adjacent_pair(self):
        rows, s = skeleton([([1, 12], 30), ([5], 20), ([7], 10)])
        self.assertEqual(rows[1]["verdict"], "交叠(G2)")
        self.assertEqual(s["hi"], 12)
        self.assertEqual((s["adj"], s["adj_tot"]), (0, 2))
        self.assertEqual((s["inv"], s["inv_tot"], s["inv_overlap"]), (3, 3, 2))
        notes = list(fs.order_notes([s]))
        self.assertIn("0x1000 → 0x2000", notes[2])
        self.assertIn("跨度重叠", notes[2])
        self.assertIn("跨度分离", notes[3])

    def test_unmatched_and_shared_anchors_do_not_split_the_comparison(self):
        rows, s = skeleton([([18, 52], 183), ([27], None), ([27], 55), ([29], None),
                            ([31, 33], 157)])
        self.assertEqual(rows[1]["insts"], 2)
        self.assertEqual(rows[1]["orderable"], "否")
        self.assertEqual(rows[-1]["verdict"], "逆序线索")
        self.assertEqual((s["adj"], s["adj_tot"]), (0, 1))
        self.assertIn("0x1000 → 0x5000", list(fs.order_notes([s]))[2])

    def test_no_pairs_for_empty_or_singleton_sequences(self):
        for group in ([], [dict(lo=1, our_line=2)]):
            s = fs.order_stats(group)
            self.assertEqual((s["adj_tot"], s["inv_tot"], s["reversed_pairs"]), (0, 0, []))

    def test_annotation_can_only_add_pairs_to_same_module_extension(self):
        rows, s = skeleton([([1], 10), ([2], None), ([3], None), ([4], 30)], {
            0x2000: ("src/other.rs", 99, "Other::new", "A0"),
            0x3000: ("src/math_function.rs", 20, "T::new", "A0"),
        })
        self.assertEqual(rows[1]["tier"], "A")
        self.assertEqual(rows[1]["verdict"], "他在别文件")
        self.assertEqual((s["adj"], s["adj_tot"]), (1, 1))
        self.assertEqual((s["eadj"], s["eadj_tot"]), (2, 2))


if __name__ == "__main__":
    unittest.main()
