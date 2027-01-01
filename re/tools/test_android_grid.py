"""Check player-grid lookup boundaries without an Android library."""

import unittest
from unittest.mock import Mock

from android_grid import (
    Grid,
    MASK,
    check_skin_arguments,
    grid_callback,
    grid_site,
    host_control_site,
    insert_target,
    load_target,
    loader_setup,
    pack,
    release_tag,
)


SCREEN = "gw2_rebuild::graphwar_player_screen_control"
CTRL = f"<{SCREEN}::GraphwarPlayerScreenControl>::"
HOST = f"{SCREEN}::live::GodotPlayerScreenHost"
CONTROL = (
    "godot_core::obj::gd::Gd<godot_core::gen::classes::control::re_export::Control>"
)
BOX = "godot_core::obj::gd::Gd<godot_core::gen::classes::v_box_container::re_export::VBoxContainer>"


class GridSites(unittest.TestCase):
    def test_distinct_update_and_paint(self):
        update = "update_buttons_background"
        paint = update + "_in_vbox"
        for suffix in ("", f"::<{HOST}>"):
            text = [(4, 4, CTRL + update + suffix), (8, 4, CTRL + paint + suffix)]
            self.assertEqual(grid_site(text, update), 4)
            self.assertEqual(grid_site(text, paint), 8)
            for wrong in (
                "elsewhere::" + CTRL + update,
                CTRL + update + "::<TestHost>",
            ):
                with self.assertRaises(ValueError):
                    grid_site([text[1], (12, 4, wrong)], update)
        with self.assertRaises(ValueError):
            grid_site(text + [(12, 4, CTRL + update)], update)

    def test_load_must_be_called_to_suppress_inline_checks(self):
        for suffix in ("", f"::<{HOST}>"):
            text = [(4, 4, CTRL + "load_items" + suffix)]
            self.assertEqual(load_target(text, {8: ("bl", "#0x4")}, True), 4)
            self.assertIsNone(load_target(text, {8: ("bl", "#0xc")}, True))
            self.assertIsNone(load_target(text, {8: ("b", "#0x4")}, True))
        with self.assertRaises(ValueError):
            load_target([], {}, False)

    def test_load_items_direct_argument(self):
        for reg in (19, 21):
            code = {
                4: ("str", f"x8, [x{reg}, #0x10]"),
                8: ("add", f"x1, x{reg}, #0x18"),
                12: ("mov", "x0, x23"),
                20: ("ldr", f"x8, [x{reg}, #0x10]"),
            }
            self.assertEqual(loader_setup(code, 16), (24, True))
            shared = code | {8: ("add", "x1, sp, #0x180")}
            self.assertEqual(loader_setup(shared, 16), (16, False))
            for pc in (4, 12, 20):
                with self.subTest(reg=reg, pc=pc), self.assertRaises(AssertionError):
                    loader_setup(code | {pc: ("nop", "")}, 16)

    def test_click_passes_the_loader_after_the_skin_text(self):
        code = {
            0: ("ldr", "x8, [x22, #0x10]"),
            16: ("add", "x8, x8, #1"),
            20: ("str", "x8, [x22, #0x10]"),
            24: ("add", "x3, x22, #0x18"),
            28: ("mov", "x0, x20"),
            32: ("mov", "x1, x21"),
            36: ("mov", "x2, x19"),
            44: ("ldr", "x8, [x22, #0x10]"),
            52: ("sub", "x8, x8, #1"),
            56: ("str", "x8, [x22, #0x10]"),
        }
        check_skin_arguments(code, 40)
        for pc, wrong in (
            (24, ("add", "x1, x22, #0x18")),
            (24, ("add", "x3, sp, #0x18")),
            (24, ("add", "x3, x22, #0x10")),
            (32, ("mov", "x1, x19")),
            (36, ("mov", "x2, x21")),
            (56, ("str", "x8, [x22, #0x18]")),
        ):
            with self.subTest(pc=pc, wrong=wrong), self.assertRaises(AssertionError):
                check_skin_arguments(code | {pc: wrong}, 40)

    def test_saved_skin_argument_order_depends_on_the_loader_entry(self):
        vm = Mock(inline_load=False, rc=16, config=64, loader=128, host=192, copy=256, update=32)
        vm.word.return_value = "yellow"
        vm.rq.side_effect = {80: 0, 192: 152}.__getitem__
        direct = (256, 6, 152)
        shared = (192, 256, 6)

        def observe(regs):
            vm.get.side_effect = {0: 40, 1: regs[0], 2: regs[1], 3: regs[2], 8: 0}.__getitem__
            Grid.observe(vm, Mock(), vm.update, 4, None)

        for is_direct, args, other in ((True, direct, shared), (False, shared, direct)):
            vm.direct_loader = is_direct
            observe(args)
            vm.word.assert_called_with(1 if vm.direct_loader else 2)
            for wrong in (other, (args[0], args[1], 0), (args[0], args[2], args[1])):
                with self.subTest(wrong=wrong), self.assertRaises(AssertionError):
                    observe(wrong)

    def test_missing_loader_only_for_optional_host(self):
        vm = Grid.__new__(Grid)
        vm.inline_load = vm.direct_loader = False
        vm.split_buttons, vm.texture_maps = (1, 2, 3), set()
        self.assertTrue(vm.optional_loader)
        vm.split_buttons = None
        self.assertFalse(vm.optional_loader)
        vm.texture_maps = {16}
        self.assertTrue(vm.optional_loader)
        vm.direct_loader = True
        self.assertFalse(vm.optional_loader)
        with self.assertRaisesRegex(ValueError, "no optional loader"):
            vm.run("no_loader")

    def test_select_only_the_called_insert_abi(self):
        direct = CTRL + "insert_button_in_vbox"
        wrapper = f"<{HOST} as {SCREEN}::PlayerScreenHost>::insert"
        for suffix in ("", f"::<{CONTROL}, {BOX}>"):
            text = [(4, 4, direct + suffix), (8, 4, wrapper)]
            self.assertEqual(insert_target(text, {4}), (4, False))
            self.assertEqual(insert_target(text, {8}), (8, True))
            with self.assertRaises(ValueError):
                insert_target(text, {4, 8})
        for wrong in (direct + f"::<{BOX}, {CONTROL}>", wrapper.replace(HOST, "Fake")):
            with self.assertRaises(ValueError):
                insert_target([(4, 4, wrong)], {4})

    def test_callback_is_the_exact_vtable_target(self):
        legacy = "graphwarrust::graphwar_player_screen_control::GraphwarPlayerScreenControl::"
        for category in ("faces", "hats", "skins"):
            method = "load_" + category
            original = legacy + method + "::{{closure}}"
            self.assertTrue(grid_callback(original, category, False))
            self.assertFalse(grid_callback(original, category, True))
            for suffix in ("", f"::<{HOST}>"):
                name = CTRL + method + suffix + "::{closure#0}"
                self.assertTrue(grid_callback(name, category, True))
                self.assertFalse(grid_callback(name, category, False))
                for wrong in (
                    name.replace("#0", "#1"),
                    name.replace(method, "load_items"),
                    f"core::ptr::drop_in_place<{name}>",
                ):
                    self.assertFalse(grid_callback(wrong, category, True))

    def test_button_address_and_checked_type(self):
        body = {
            0x10: ("ldr", "q0, [x0]"),
            0x14: ("ldr", "x8, [x0, #0x10]"),
            0x18: ("sub", "x19, x29, #0x70"),
            0x1C: ("stur", "q0, [x29, #-0x70]"),
            0x20: ("ldur", "x9, [x29, #-0x70]"),
            0x24: ("stur", "x8, [x29, #-0x60]"),
            0x28: ("cbz", "x9, #0x178"),
            0x2C: ("ldur", "x8, [x29, #-0x68]"),
            0x30: ("cbz", "x8, #0x178"),
            0x3C: ("mov", "w2, #4"),
            0x40: ("bl", "#0x200"),
            0x48: ("mov", "w1, w0"),
            0x4C: ("sub", "x0, x29, #0x70"),
            0x54: ("mov", "w8, w0"),
            0x58: ("ldp", "x0, x1, [x29, #-0x70]"),
            0x5C: ("tbz", "w8, #0, #0x180"),
        }
        self.assertEqual(host_control_site(body, 0x100, {0x200}), 0x144)
        with self.assertRaises(AssertionError):
            host_control_site(body, 0x100, {0x204})
        for pc in (0x28, 0x30, 0x40, 0x48, 0x4C, 0x58, 0x5C):
            with self.subTest(pc=pc), self.assertRaises(AssertionError):
                host_control_site(body | {pc: ("nop", "")}, 0x100, {0x200})

    def test_release_tag_requires_a_completed_decrement(self):
        def probe(tag, count=0, payload=0):
            vm = Mock()
            vm.alloc.side_effect = [16, 48]
            vm.rd.return_value = pack(0, count, 0, 0)
            vm.rq.side_effect = [tag, payload]
            value = release_tag(vm, 0x100)
            vm.call.assert_called_once_with(0x100, [16], sret=48, max_steps=128)
            return value

        for tag in (3, MASK):
            self.assertEqual(probe(tag), tag)
        for args in ((1,), (3, 1), (MASK, 0, 1)):
            with self.subTest(args=args), self.assertRaises(AssertionError):
                probe(*args)


if __name__ == "__main__":
    unittest.main()
