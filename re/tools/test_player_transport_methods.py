"""C-46 controls requiring no player or proprietary references."""

import unittest

import player_transport_methods as tm


class TransportNames(unittest.TestCase):
    def test_default_spelling_keeps_the_raw_distinction(self):
        key = "graphwar_server_connection_handler", tm.SERVER, "new", ""
        raw = (
            "_RNvMNtCs1_11gw2_rebuild34graphwar_server_connection_handler"
            "NtB2_31GraphwarServerConnectionHandler3new"
        )
        self.assertEqual(tm.check_tail(key, raw + "B4_", "client"), "B4_")
        self.assertEqual(tm.check_tail(key, raw, "candidate"), "")
        for name, stage in (
            (raw, "baseline"),
            (raw + "B4_", "candidate"),
            (raw + ".llvm.1", "candidate"),
            (raw.replace("MNt", "Ms_Nt") + "B4_", "client"),
        ):
            with self.subTest(name=name, stage=stage), self.assertRaises(ValueError):
                tm.check_tail(key, name, stage)

    def test_subscription_and_direct_names_are_distinct(self):
        key = (*tm.DATA, "subscribe_to_room_info_updates", "::{closure#0}")
        raw = "_RNCNvMs_...30subscribe_to_room_info_updates0B8_"
        tm.check_tail(key, raw, "candidate")
        for wrong in ("", "B4_", "0B6_", "0B9_"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                tm.check_tail(key, raw[:-4] + wrong, "candidate")

    def test_tracked_grid_or_effect_cannot_disappear(self):
        keys = tm.pa.observed_arguments()
        good = {k: [(None, None, False, 1)] for k in keys}
        self.assertEqual(len(keys), 24)
        tm.retained(good, keys)
        for key in keys.keys() - tm.TYPED.keys():
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    tm.retained({k: v for k, v in good.items() if k != key}, keys)
                with self.assertRaises(ValueError):
                    tm.retained({**good, key: [(None, None, False, 2)]}, keys)

    def test_unhinted_requires_both_helpers_and_missing_client_constructor(self):
        worker = "gw2_rebuild" + tm.WORKER
        raw = {
            worker: [(1, "18game_server_thread", 1)],
            tm.SERVER_NEW: [(2, "3new", 1)],
            (*tm.CLIENT_NEW[:2], "with_transport", ""): [(3, "14with_transport", 1)],
            (*tm.DATA, "assemble", ""): [(4, "8assemble", 1)],
        }
        tm.outlined_anchors(raw)
        for key in raw:
            with self.subTest(key=key), self.assertRaises(ValueError):
                tm.outlined_anchors({k: v for k, v in raw.items() if k != key})
        with self.assertRaises(ValueError):
            tm.outlined_anchors({**raw, tm.CLIENT_NEW: [(5, "3new", 1)]})

    def test_named_entries_must_survive_without_aliases_or_helpers(self):
        worker = "gw2_rebuild" + tm.WORKER
        raw = {
            tm.CLIENT_NEW: [(1, "3new", 1)],
            tm.SERVER_NEW: [(2, "3new", 1)],
            worker: [(3, "18game_server_thread", 1)],
        }
        tm.anchors(raw, "gw2_rebuild")
        for key in raw:
            addr, name, _ = raw[key][0]
            for hits in ([], raw[key] * 2, [(addr, name, 2)]):
                with self.subTest(key=key, hits=hits), self.assertRaises(ValueError):
                    tm.anchors({**raw, key: hits}, "gw2_rebuild")
        for key in (
            (*tm.CLIENT_NEW[:2], "with_transport", ""),
            (*tm.DATA, "assemble", ""),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                tm.anchors({**raw, key: [(4, "helper", 1)]}, "gw2_rebuild")


if __name__ == "__main__":
    unittest.main()
