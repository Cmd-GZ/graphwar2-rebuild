"""Small counterexamples for the soldier creation controls."""

from struct import pack
from unittest import TestCase
from unittest.mock import Mock
from desktop_history_vm import Image, LocalImage
from opening_history import anchor
from soldier_spawn_history import (
    anchors,
    clone_function,
    compare,
    expect,
    trials,
    OWNER,
)


class TestSpawn(TestCase):
    def test_optional_graphics(self):
        self.assertEqual(len(list(trials())), 50)
        _, packets = expect("candidate", side=None, style=(None, b"", None))
        self.assertEqual(packets, [(15, OWNER), (53, b""), (56, 1)])
        for skin, code in [
            (b"bot_", 3),
            (b"bot", 1),
            (b"bot_\0", 3),
            (b"BOT_", 1),
            (b"robot_", 1),
        ]:
            _, packets = expect("candidate", style=(skin, None, None))
            self.assertEqual(packets[-2:], [(51, skin), (56, code)])

    def test_skin_lifetimes(self):
        normal, events = expect("candidate")
        self.assertIn("copy0.1 -G copy0.2 >G", normal)
        late, same = expect("late")
        self.assertIn("copy0.1 -G >G copy0.2", late)
        self.assertEqual(same, events)
        self.assertEqual(expect("candidate", change=0)[1], events)
        first = expect("candidate", change=1)[1]
        second = expect("candidate", change=2)[1]
        self.assertEqual(first[:-1], events[:-1])
        self.assertEqual(first[-1], (56, 1))
        self.assertEqual(second[2], (51, b"new_gold"))
        self.assertEqual(second[-1], (56, 3))

    def test_full_roster_still_resolves_all_managers(self):
        trace, events = expect("candidate", have=5)
        self.assertEqual(
            trace, "getS getT getG getE +S alloc grow free -S dropE dropG dropT dropS"
        )
        self.assertFalse(events)
        self.assertTrue(expect("loose", have=5)[1])
        self.assertFalse(expect("loose", have=6)[1])

    def test_three_effect_sites_share_one_method(self):
        self.assertEqual(anchors("original")[-3:], [(533, 43), (535, 43), (538, 39)])
        self.assertEqual(len(set(anchors("candidate"))), 17)
        self.assertEqual(len(set(anchors("merged"))), 15)
        self.assertEqual(
            [(line + 8, c) for line, c in anchors("old")], anchors("original")
        )

    def test_clone_calls_must_be_unambiguous(self):
        calls = [*range(6), 7, 7, 1, 7, 2, 7]
        self.assertEqual(clone_function(calls), 7)
        for bad in (calls[:-1], calls + [8, 8, 3, 8, 4, 8]):
            with self.assertRaises(ValueError):
                clone_function(bad)

    def test_matching_queue_cannot_hide_trace_changes(self):
        ref = {"trace_sha256": "t", "stop_sha256": "s"}
        compare("candidate", (1, 2, 3, 17, 494, "t", "s"), ref)
        for fields in [
            (15, 494, "t", "s"),
            (17, 528, "t", "s"),
            (17, 494, "wrong", "s"),
            (17, 494, "t", "wrong"),
        ]:
            with self.assertRaises(ValueError):
                compare("candidate", (1, 2, 3, *fields), ref)

    def test_local_filename_is_not_a_macos_release_tag(self):
        name = b"src/graphwar_game_state_manager.rs"
        ptr = (0x50 << 48) + 99
        for local in (True, False):
            vm = Mock()
            vm.mem_read.side_effect = [pack("<QQII", ptr, len(name), 503, 111), name]
            img = (
                LocalImage("merged.so", "arm64", vm, {}, False)
                if local
                else Image("m47", "arm64", vm, {}, 0, None, 0, "")
            )
            if not local:
                img.mac_file_slots = {1: (ptr, 99)}
            self.assertEqual(anchor(img, 1), ("G", 503, 111))
            vm.mem_read.assert_called_with(ptr if local else 99, len(name))

    def test_opening_uses_the_exact_mac_slot(self):
        name = b"src/graphwar_turn_manager.rs"
        for tag, prefix in (("m47", 0x30), ("m47", 0x50), ("m60", 0)):
            with self.subTest(tag=tag, prefix=prefix):
                raw = (prefix << 48) | 99
                vm = Mock()
                img = Image(tag, "x86_64", vm, {}, 0, None, 0, "")
                img.mac_file_slots = {256: (raw, 99) if prefix else None}
                record = pack("<QQII", raw, len(name), 200, 109)
                vm.mem_read.side_effect = lambda addr, n: name if addr == 99 else record
                self.assertIsNone(anchor(img, 512))
                vm.mem_read.assert_called_once_with(512, 24)
                self.assertEqual(anchor(img, 256), ("T", 200, 109))
                vm.mem_read.assert_called_with(99, len(name))

    def test_opening_checks_the_current_mac_rebase_state(self):
        name = b"src/graphwar_game_state_manager.rs"
        vm = Mock()
        img = Image("m47", "arm64", vm, {}, 0, None, 0, "")
        raw = (0x30 << 48) | 99
        img.mac_file_slots = {256: (raw, 99)}
        record = pack("<QQII", 99, len(name), 503, 111)
        vm.mem_read.side_effect = [
            record, record, name, pack("<QQII", raw, len(name), 503, 111)
        ]
        with self.assertRaisesRegex(ValueError, "changed Mach-O slot"):
            anchor(img, 256)
        img.mac_rebased = True
        self.assertEqual(anchor(img, 256), ("G", 503, 111))
        with self.assertRaisesRegex(ValueError, "changed Mach-O slot"):
            anchor(img, 256)
