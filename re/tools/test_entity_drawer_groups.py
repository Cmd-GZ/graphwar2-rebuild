"""Local controls for operation order and independent v0 observations."""

from unittest import TestCase
from unittest.mock import patch

import entity_drawer_groups as eg


def ordered(keys):
    return {key: (row, 1) for row, key in enumerate(keys, 1)}


class EntityGroups(TestCase):
    def test_same_lines_can_still_change_a_method(self):
        bodies = [
            f"    fn m{i}() {{\n        f({i});\n    }}\n".encode() for i in range(33)
        ]
        old = b"".join(bodies)
        moved = b"".join(reversed(bodies))
        eg.check_method_moves(old, moved)
        for changed in (
            old,
            moved + b"\n",
            moved.replace(b"f(0)", b"f(x)")
            .replace(b"f(1)", b"f(0)")
            .replace(b"f(x)", b"f(1)"),
        ):
            with self.assertRaisesRegex(
                ValueError, "(method edit|line edit|unchanged order)"
            ):
                eg.check_method_moves(old, changed)

    def test_order_constrains_identities_not_only_counts(self):
        k = eg.KEYS
        base = [k[0], *k[7:16], k[6], k[1], *k[16:34], *k[2:6], *k[34:]]
        new = [*k[:2], *k[6:34], *k[2:6], *k[34:]]
        self.assertEqual(eg.check_order("baseline", ordered(base)), (131, 19))
        self.assertEqual(eg.check_order("candidate", ordered(new)), (112, 0))
        # Remove one layout inversion but add a ring inversion instead.
        new[29], new[30] = new[30], new[29]
        new[2], new[3] = new[3], new[2]
        self.assertEqual(len(eg.inversions(ordered(new))), 112)
        with self.assertRaises(ValueError):
            eg.check_order("candidate", ordered(new))

    def test_count_both_columns_and_reject_reused_coordinates(self):
        original = dict(zip(eg.KEYS, eg.LOCATIONS, strict=True))
        self.assertEqual(eg.inversions(original), set())
        a, b = "process-loader", "process-play"
        original[a], original[b] = original[b], original[a]
        self.assertEqual(eg.inversions(original), {(a, b)})
        original[a] = original[b]
        with self.assertRaises(ValueError):
            eg.inversions(original)

    def test_borrow_role_uses_call_site_and_column(self):
        line = "        let positions = positions.borrow();"
        text = ["    fn draw_rings() {", line]
        col = line.index("borrow") + 1
        self.assertEqual(eg.operation(text, 2, col), "ring-positions")
        text[0] = "    fn process() {"
        self.assertEqual(eg.operation(text, 2, col), "layout-positions")
        with self.assertRaises(ValueError):
            eg.operation(text, 2, col + 1)

    def test_layout_helpers_are_checked_at_the_borrow_column(self):
        for owner, spaces in (("update_entities", 4), ("layout_live_entities", 12)):
            header = " " * spaces + f"fn {owner}() {{"
            source = [header, "let clock = client.get_module::<GraphwarTickHandler>();"]
            for text, key in (
                ("let tick = clock.borrow().current_tick();", "tick"),
                ("let positions = positions.borrow();", "positions"),
                ("let life = life.borrow();", "life"),
            ):
                col = text.index("borrow") + 1
                self.assertEqual(eg.operation(source + [text], 3, col), "layout-" + key)
                with self.assertRaises(ValueError):
                    eg.operation(source + [text], 3, col + 1)
            for bad in ("let life = wrong.borrow();", "let play = play.borrow();"):
                with self.assertRaises(ValueError):
                    eg.operation(source + [bad], 3, bad.index("borrow") + 1)

    def test_clock_scope_preserves_the_layout_read(self):
        for line in ("let tick = clock.borrow().current_tick();", "let clock = clock.borrow();"):
            text = [
                "    fn process() {",
                "        let clock = client.get_module::<GraphwarTickHandler>();",
                "        " + line,
            ]
            col = text[2].index("borrow") + 1
            self.assertEqual(eg.operation(text, 3, col), "layout-tick")
            with self.assertRaises(ValueError):
                eg.operation(text, 3, col + 1)
            text[1] = "        let clock = client.get_module::<Other>();"
            if line.startswith("let clock"):
                self.assertEqual(eg.operation(text, 3, col), "layout-clock")
            else:
                with self.assertRaises(ValueError):
                    eg.operation(text, 3, col)

    def test_same_relative_marks_keep_different_absolute_marks(self):
        def rows(role):
            cls, storage, virtual, ready, mark, _ = eg.TAGS[role]
            return dict.fromkeys((*eg.es.MEMBERS, *eg.REMOVALS), mark) | dict(
                zip(eg.CLASS, (cls, storage, virtual, ready), strict=True)
            )

        ref, new = rows("original"), rows("candidate")
        self.assertEqual(
            eg.check_labels("original", ref), eg.check_labels("candidate", new)
        )
        with self.assertRaises(ValueError):
            eg.check_labels("original", new)
        new.pop(eg.REMOVALS[0])
        with self.assertRaises(ValueError):
            eg.check_labels("candidate", new)

    def test_removal_requires_the_retain_closure(self):
        path = "NtCs7_6sample13entity_drawerNtB5_12EntityDrawer"
        virtual = (
            "0 t _RNvNvXsS_"
            + path
            + "22ImplementsGodotVirtual14___virtual_call10virtual_fn\n"
        )
        method = eg.REMOVALS[0]
        tail = "MsH_" + path + eg.ig.field(method)
        direct = "1 t _RNv" + tail + "\n"
        retain = "2 t _RINv9hashbrown3map6retainNCNv" + tail + "0EB3_\n"
        with patch.object(eg, "class_marks", return_value={eg.OWNER: ("Xsw_", "MsJ_")}):
            self.assertNotIn(method, eg.labels(virtual + direct, "sample"))
            self.assertEqual(eg.labels(virtual + retain, "sample")[method], "MsH_")
            self.assertNotIn(
                method,
                eg.labels(virtual + retain.replace("6sample", "5other"), "sample"),
            )
            with self.assertRaises(ValueError):
                eg.labels(virtual + retain + retain.replace("MsH_", "Ms1_"), "sample")


if __name__ == "__main__":
    from unittest import main

    main()
