"""Pure controls for the Linux profile probe. No process or scene is launched."""
import unittest

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from grid_item_lookups import root_reload
from player_profile_order import expected, validate
from player_profile_order_scene import load_arguments, scene_source, skin_lookup


def code(hexadecimal):
    asm = Cs(CS_ARCH_X86, CS_MODE_64)
    asm.detail = True
    raw = bytes.fromhex(hexadecimal)
    ops = list(asm.disasm(raw, 0))
    if sum(x.size for x in ops) != len(raw):
        raise ValueError("incomplete control")
    return ops


class PlayerProfileBinding(unittest.TestCase):
    def test_ready_may_reload_the_root_without_spilling_the_controller(self):
        before = (0, 5, "mov", "rax, qword ptr [rsp + 0x18]")
        self.assertEqual(root_reload(before, "rax"), 0x18)
        self.assertIsNone(root_reload(before, "r12"))
        self.assertIsNone(root_reload((0, 5, "lea", before[-1]), "rax"))
        self.assertIsNone(root_reload((0, 5, "mov", "rax, qword ptr [r12 + 0x18]"), "rax"))
        with self.assertRaises(ValueError):
            root_reload((0, 5, "mov", "rax, qword ptr [rsp + 0xff9]"), "rax")

    def test_load(self):
        # Both use ctrl + 16/24 and weak_self at +8. A direct skin table is
        # checked on the original second argument, not a pointer stored in it.
        before = code("4889f3 4989fc 498b442410 498b542418")
        old = code("488b13 498b442408")
        new = code("4883bb6801000000 498b442408")
        self.assertEqual(load_arguments(before, new, inlined=True, by_ref=True), (0, 1))
        self.assertEqual(load_arguments(before, old, inlined=True), (0, 1))
        for body, direct in ((old, True), (new, False)):
            with self.assertRaises(ValueError):
                load_arguments(before, body, inlined=True, by_ref=direct)
        for wrong in ("4889d3 4989fc 498b442410 498b542418",
                      "4889f3 4989fc 498b442410 498b542410"):
            with self.assertRaises(ValueError):
                load_arguments(code(wrong), new, inlined=True, by_ref=True)

    def test_refresh(self):
        new = "4883b96801000000 7407 488db970010000"
        old = "4c8b36 4d85f6 7410 4983be6801000000 7406 498dbe70010000 4889d6 4889ca"
        self.assertEqual(skin_lookup(code(new), by_ref=True), (3, None))
        self.assertEqual(skin_lookup(code(old)), (1, [0, 0]))
        for body, direct in ((old, True), (new, False)):
            with self.assertRaises(ValueError):
                skin_lookup(code(body), by_ref=direct)
        # Extra indirection, wrong register, modified name or length, wrong table.
        for wrong in ("488b09 " + new, new.replace("b9", "be"), "4889d6 " + new,
                      "89ca " + new, new.replace("7001", "a001"), new + " 4889cf"):
            with self.assertRaises(ValueError):
                skin_lookup(code(wrong), by_ref=True)

    def test_normal_scene(self):
        script = scene_source(normal_only=True)
        self.assertIn('button("exit_player_settings").emit_signal("pressed")', script)
        self.assertIn("disk() != rows[-1][-1]", script)
        self.assertTrue(all(s not in script for s in ("rename_absolute", "make_dir_absolute",
                                                       "purchase_pending", "unknown_skin")))
        self.assertLess(script.index('button("exit_player_settings")'), script.index('print("TRACE "'))

    def test_exact_trace(self):
        def normal(old=False):
            rows, actions = expected(old)
            return rows[:4], actions[:5]

        validate(normal(), normal(), normal_only=True)
        validate(normal(), normal(True), previous=True, normal_only=True)
        with self.assertRaises(ValueError):
            validate(normal(), normal())
        with self.assertRaises(ValueError):
            validate(normal(), normal(True), normal_only=True)
        for index in (0, 1):
            rows = normal()
            rows[index].pop()
            with self.assertRaises(ValueError):
                validate(normal(), rows, normal_only=True)
            rows = normal()
            rows[index].append(rows[index][-1])
            with self.assertRaises(ValueError):
                validate(normal(), rows, normal_only=True)
        for action, needle in ((0, "refresh"), (2, "node"), (2, "icon"), (4, "redraw")):
            rows = normal()
            event = next(x for x in rows[1][action]["events"] if x[0] == needle)
            event[1][2] += 1
            with self.assertRaises(ValueError):
                validate(normal(), rows, normal_only=True)


if __name__ == "__main__":
    unittest.main()
