"""Offline p1_mid negative controls. No live device or captured network payloads."""
import unittest
from struct import unpack
from unittest.mock import patch

from id_lifetime_cases import SEED_A
import hashmap_order_runner as runner
import test_hashmap_order_scene as suite
from hashmap_order_analysis import annotate_and_verify, checked_thread, summarize_pair


K0, K1 = unpack("<QQ", bytes.fromhex(SEED_A))
ENTRIES = {"parse": 0x4ed670, "shot": 0x3c2bc0}
GROUP, CACHE, SHOT = 0x783dc6, 0x778605, 0x3c48e1


def capture(tail=True):
    data = dict(map_inits=[], lifecycle=[], wire_frames=[], entropy=[])
    seq, phase = 0, "pre_dlopen"

    def add(key, tid, **attrs):
        nonlocal seq
        role = "main" if tid == 10 else f"server#{tid - 10}"
        data[key].append(dict(seq=seq, tid=tid, role=role, phase=phase, **attrs))
        seq += 1

    def mark(tag):
        nonlocal phase
        phase = tag
        add("lifecycle", 10, kind="phase_mark", tag=tag)

    mark("boot_ready")
    for room in (1, 2):
        tid, prefix = 10 + room, f"m{room}_"
        mark(prefix + "lan_lobby")
        add("lifecycle", tid, kind="server_enter")
        mark(prefix + "create_game_pressed")
        add("entropy", tid, kind="hash16", pinned=True, k0=str(K0), k1=str(K1))
        mark(prefix + "setup_joined")
        mark(prefix + "bot_added")
        mark(prefix + "start_pressed")
        for call, kind in enumerate(("parse", "shot"), 1):
            scope = dict(kind=kind, call=call, entry=ENTRIES[kind], rva=0x400000 + room)
            if tail:
                add("lifecycle", tid, kind="p1_enter", scope=scope.copy())
            for index in (range(3) if kind == "parse" else [3]):
                if index == 1:
                    # A main-thread frame and a phase cut split a single parser call.
                    add("wire_frames", 10, dir="rx", fd=5, raw="PRIVATE")
                    mark(prefix + "play_active")
                if index == 3:
                    mark(prefix + "before_exit")
                add("map_inits", tid, k0=str(K0 + index), delta=1, site=(GROUP, CACHE, CACHE, SHOT)[index],
                    fn=(0x783d10, 0x7785b0, 0x7785b0, 0x3c2bc0)[index], caller=0,
                    ev=None, resub=False, polling_rx=False, **(dict(scope=scope.copy()) if tail else {}))
            if tail:
                add("lifecycle", tid, kind="p1_leave", scope=scope.copy())
        add("lifecycle", tid, kind="server_leave")
        mark(prefix + "exited_to_lobby")
    mark("scenario_done")
    return data


def without(data, predicate):
    # Keep seq contiguous so the structural test cannot pass via a gap check.
    for key, rows in data.items():
        data[key] = [e for e in rows if not predicate(e)]
    ordered = sorted((e for rows in data.values() for e in rows), key=lambda e: e["seq"])
    for n, row in enumerate(ordered):
        row["seq"] = n
    return data


def simulate(data, *, tail=True, final=True, omit=None, stdout=None):
    def emit(cb):
        out = cb["output"]
        for row in (stdout or data)["lifecycle"]:
            if row["kind"] == "phase_mark" and row["tag"] != omit:
                out(27, 1, b"PHASE_M")
                out(27, 2, b"PHASE_MARK scenario_abort\n")
                out(27, 1, f"ARK {row['tag']}\n".encode())
        if final:
            payload = dict(kind="final_trace", done=True, trace=data)
            cb["message"]({"type": "send", "payload": payload}, None)
        cb["detached"]("process-terminated", None)
        out(27, 1, b"")
        out(27, 2, b"")

    with patch.object(runner, "_exec_maps", return_value=[]), patch.object(runner, "_p1_entries", return_value=ENTRIES):
        return suite.HashMapOrderTests()._fake_skip(emit, scenario_name="p1_mid", p1_tail=tail)


class P1Capture(unittest.TestCase):
    def reject(self, data, reason, **options):
        with self.assertRaisesRegex(runner.TraceFailure, reason) as err:
            simulate(data, **options)
        self.assertNotIn("PRIVATE", str(err.exception))

    def test_markers_and_server_exits(self):
        self.assertEqual(simulate(capture()), "verified")
        self.assertEqual(simulate(capture(False), tail=False), "verified")
        self.reject(capture(), "final_trace=False", final=False)
        self.reject(capture(), "stdout markers", omit="scenario_done")
        for tag in ("scenario_done", "m1_play_active", "m2_before_exit"):
            self.reject(without(capture(), lambda e: e.get("tag") == tag), "stdout markers")
        trace = without(capture(), lambda e: e.get("tag") == "scenario_done")
        self.reject(trace, "trace markers", stdout=capture())
        for tid in (11, 12):
            self.reject(without(capture(), lambda e: e.get("kind") == "server_leave" and e["tid"] == tid),
                        "server entry or exit")

    def test_seed_checks_both_words(self):
        for key in ("k0", "k1"):
            data = capture()
            data["entropy"][0][key] = str(int(data["entropy"][0][key]) + 1)
            self.reject(data, "wrong server seed words")

    def test_adjacent_events_and_interleaved_main(self):
        data = capture()
        rows = data["map_inits"]
        rows[1]["seq"], rows[2]["seq"] = rows[2]["seq"], rows[1]["seq"]
        self.reject(data, "reordered")
        for key, value, reason in (
            ("role", "server#2", "lifetime"), ("phase", "m1_start_pressed", "stale phase"),
            ("scope", capture()["map_inits"][4]["scope"], "outside recorded call"),
            ("scope", None, "outside recorded call"), ("delta", 0, "increment"),
        ):
            data = capture()
            data["map_inits"][1][key] = value
            self.reject(data, reason)
        data = capture()
        del data["map_inits"][2]["scope"]
        self.reject(data, "missing map context")
        self.reject(without(capture(), lambda e: e.get("kind") == "p1_leave" and e["scope"]["call"] == 1),
                    "incomplete server lifetime")

    def test_overlapping_callbacks_keep_their_own_stacks(self):
        data = capture()
        end = [e for e in data["lifecycle"] if e["tid"] == 11][-2:]
        anchor = data["map_inits"][4]
        rows = sorted((e for group in data.values() for e in group if e not in end), key=lambda e: e["seq"])
        for item in end:
            item["phase"] = anchor["phase"]
            rows.insert(rows.index(anchor), item)
        for i, row in enumerate(rows):
            row["seq"] = i
        data["lifecycle"].sort(key=lambda e: e["seq"])
        self.assertEqual(simulate(data), "verified")
        end[0]["scope"] = anchor["scope"]
        self.reject(data, "unbalanced server call")

    def test_bare_set_is_not_shot_evidence_in_another_call(self):
        role = "server#1"
        event = dict(suite.reb_ev(0, "HashSet<u32> @ <Other>::new"), role=role)
        def ledger(row):
            return dict(ledgers={role: dict(events=[row])})
        left = ledger(suite.orig_ev(0, "0x3c48e1", "shot"))
        for scope in (None, capture()["map_inits"][0]["scope"]):
            with self.assertRaisesRegex(ValueError, "first diff=0"):
                checked_thread("p1_mid", role, left, ledger(dict(event, scope=scope)))
        event["scope"] = capture()["map_inits"][3]["scope"]
        self.assertEqual(checked_thread("p1_mid", role, left, ledger(event))["count"], 1)

    def test_missing_both_shot_boundaries_cannot_leave_a_matching_summary(self):
        trace = capture()
        left = annotate_and_verify("original", trace, [], [])
        left["ledgers"]["main"] = dict(events=[])
        right = dict(ledgers={"main": dict(events=[])}, conservation_gaps=[])
        for n in (1, 2):
            rows = suite.reb_rx_triple(0, phase=f"m{n}_play_active", polling_rx=False)
            rows.append(suite.reb_ev(3, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"))
            for row, raw in zip(rows, trace["map_inits"][4 * (n-1):4 * n], strict=True):
                row["scope"] = raw["scope"]
            right["ledgers"][f"server#{n}"] = dict(events=rows)
        summarize_pair("p1_mid", left, right, strict_main=False)
        right["ledgers"]["server#1"]["events"][3]["scope"] = None
        with self.assertRaisesRegex(ValueError, "rebuilt server#1 missing shot context at 3"):
            summarize_pair("p1_mid", left, right, strict_main=False)

    def test_extra_parser_triple_is_still_a_difference(self):
        # The real annotation routine consumes the raw arrays, including an
        # intervening main-thread frame and a phase cut. No polling exemption.
        trace = capture()
        original = annotate_and_verify("original", trace, [], [])
        self.assertEqual(original["conservation_gaps"], [])
        role = "server#1"
        right = suite.reb_rx_triple(0, phase="m1_play_active", polling_rx=True)
        right.append(suite.reb_ev(3, "HashSet<u32> @ GraphwarShotCalculator::calculate_function"))
        rebuilt = dict(ledgers={role: dict(events=right)})
        self.assertEqual(checked_thread("p1_mid", role, original, rebuilt)["count"], 4)
        left = original["ledgers"][role]["events"]
        extra = suite.orig_rx_triple(3, phase="m1_before_exit", polling_rx=True)
        for event in extra:
            event["scope"] = dict(left[0]["scope"], call=2)
        left[-1]["ordinal"] = 6
        left[-1]["scope"]["call"] = 3
        left[3:3] = extra
        with self.assertRaisesRegex(ValueError, "first diff=3") as ctx:
            checked_thread("p1_mid", role, original, rebuilt)
        for field in ("scope=parse#2", "scope=shot#3", "end=7", "end=4", "server#1 timeline:"):
            self.assertIn(field, str(ctx.exception))
        self.assertIn("p1_enter.parse#1", str(ctx.exception))
        self.assertIn("leave", str(ctx.exception))
        self.assertNotIn("PRIVATE", str(ctx.exception))

    def test_texture_loader_not_misclassified_by_stale_level_manager_fuzzy_frame(self):
        from hashmap_order_analysis import canonical_reb

        stale = (
            "HashMap<AxisMode, gd::Gd<gd::Texture2D> @ "
            "<GraphwarTextureLoader>::new::table::<AxisMode, [AxisMode; 4]> <- "
            "<GraphwarLevelManager>::new"
        )
        self.assertEqual(canonical_reb(dict(label=stale, phase="pre_dlopen"), []), "GraphwarTextureLoader::new(axis)")
        real_lvl = "HashMap<String, LevelData> @ <GraphwarLevelManager>::new"
        self.assertEqual(canonical_reb(dict(label=real_lvl, phase="pre_dlopen"), []), "GraphwarLevelManager::new")

    def test_overlapping_loader_frames_require_value_type(self):
        from hashmap_order_analysis import canonical_reb, compare_thread_ledgers, simplify_rebuilt_stack

        level = "<gw2_rebuild::graphwar_level_manager::GraphwarLevelManager>::new"
        texture = "<gw2_rebuild::graphwar_texture_loader::GraphwarTextureLoader>::new::table::<String>"
        original = [suite.orig_ev(0, "0x4c9f67", "GraphwarTextureLoader::new")]
        for owners in ([level, texture], [texture, level]):
            def observed(value):
                table = f"<std::collections::hash::map::HashMap<alloc::string::String, {value}>>::new"
                return suite.reb_ev(0, simplify_rebuilt_stack([table, *owners]))

            lvl = observed("gw2_rebuild::graphwar_level_manager::LevelData")
            tex = observed("godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>")
            self.assertEqual(canonical_reb(lvl, []), "GraphwarLevelManager::new")
            self.assertEqual(compare_thread_ledgers(original, [tex])["diffs"], [])
            self.assertTrue(compare_thread_ledgers(original, [lvl])["diffs"])
            self.assertTrue(compare_thread_ledgers(original, [observed("u32")])["diffs"])

    def test_room_timeline_accepts_only_known_tags_and_redacts_payload(self):
        from hashmap_order_analysis import _case1_cut, _p1_cut

        mock = dict(lifecycle=[
            dict(seq=1, kind="phase_mark", tag="m1_PRIVATE_before_exit"),
            dict(seq=2, kind="phase_mark", tag="m1_before_exit"),
            dict(seq=3, kind="phase_mark", tag="m2_before_exit"),
        ], wire_frames=[
            dict(seq=4, role="server#1", dir="rx", phase="m1_exited_to_lobby",
                 raw='{"ConnectionRemoved":{"reason":"PRIVATE"}}'),
            dict(seq=5, role="server#2", dir="tx", phase="m2_before_exit",
                 raw='{"FunctionInfo":{"function":"PRIVATE"}}'),
        ])
        self.assertEqual(_p1_cut(mock, "server#1", []),
                         "server#1 timeline: 2:phase.m1_before_exit 4:server#1.rx.remove")
        self.assertEqual(_p1_cut(mock, "server#2", []),
                         "server#2 timeline: 3:phase.m2_before_exit 5:server#2.tx.func_info")
        self.assertEqual(_case1_cut(mock, []), "case1 observations: 2:exit 4:server#1.rx.remove")


if __name__ == "__main__":
    unittest.main()
