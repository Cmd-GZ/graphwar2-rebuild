"""Negative controls for room action lifetimes and static comparisons."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from revival_history import compare as compare_loop, expected_trace
from opening_action_layout import (
    check_bindings,
    products,
    shape,
    ADD,
    ALIVE,
    UPDATE,
    START,
    FIXED,
)
from opening_actions import (
    CLEAR,
    REFRESH,
    LIFE,
    check_loads,
    MUT,
    Case,
    Outcome,
    check_request,
    check_target,
)


class OpeningActionsTests(TestCase):
    def test_locations_allow_translation_but_not_reflow(self):
        rows = {
            k: [(line + 7, c) for line, c in FIXED[k]]
            for k in (ADD, ALIVE, UPDATE, START)
        }
        self.assertEqual(shape(rows), (True,) * 5)
        rows[UPDATE][-2] = (648, 114)
        self.assertEqual(shape(rows), (True, True, False, True, True))
        rows[START].pop()
        self.assertFalse(shape(rows)[3])

    def test_preserve_call_aliases_and_sites(self):
        left = [(1, 100, {"get"}), (4, 100, {"get"}), (5, 200, {"get"})]
        right = [(1, 10, {"get"}), (4, 10, {"get"}), (5, 11, {"get"})]
        self.assertEqual(check_bindings(left, right), 2)
        for idx, bad in (
            (1, (4, 20, {"get"})),
            (2, (5, 10, {"get"})),
            (0, (2, 10, {"get"})),
            (2, (5, 11, {"set"})),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check_bindings(left, right[:idx] + [bad] + right[idx + 1 :])

    def test_missing_arm_control_fails_closed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "source").mkdir()
            (root / "source/Cargo.toml").touch()
            for k in ("baseline", "candidate", "copied"):
                (root / f"{k}.so").touch()
            with self.assertRaisesRegex(ValueError, "missing action library"):
                products(root, "arm96")
            (root / "early.so").touch()
            (root / "source/re").mkdir()
            with self.assertRaisesRegex(ValueError, "standalone"):
                products(root, "arm96")

    def test_held_owner_and_table_lock(self):
        t, s, f, k = "TurnManager", "SoldierManager", "FunctionManager", "TickHandler"
        begin = ((t, "rc", 2), (s, "rc", 2), (t, "loan", 1), (REFRESH,))
        end = ((t, "loan", 0), (s, "rc", 1), (t, "rc", 1))
        loan = ((s, "loan", 1),)
        release = ((s, "loan", 0),)
        function = (
            (f, "rc", 2),
            (f, "loan", MUT),
            (CLEAR, 21),
            (k, "rc", 2),
            ("table", 1),
        )
        send = (("queue", MUT), ("enqueue", 35), ("queue", 0))
        unlock = (("table", 0),)
        drop = ((k, "rc", 1), (f, "loan", 0), (f, "rc", 1))
        packet = (
            b'{"FunctionInfo":{"owner_id":21,"function":"x","corrected_function":null}}'
        )
        case = Case(ids=(21, 21), text="x")
        slot = loan + function + send + unlock + drop + release

        def build(seq):
            return Outcome(begin + seq + seq + end, (packet, packet))

        check_request(case, build(slot))
        out = build(loan + release + function + send + unlock + drop)
        check_request(case, out, early=True)
        with self.assertRaises(ValueError):
            check_request(case, out)
        with self.assertRaises(ValueError):
            check_request(case, build(loan + function + unlock + send + drop + release))
        with self.assertRaisesRegex(ValueError, "recipients"):
            check_request(case, Outcome(begin + slot + end, (packet,)))
        with self.assertRaisesRegex(ValueError, "serialized"):
            check_request(
                case,
                Outcome(build(slot).trace, (packet, packet.replace(b'"x"', b'"X"'))),
            )

    def test_zero_depends_on_input_path(self):
        t, s = "TurnManager", "SoldierManager"
        info = Outcome(
            (
                (t, "rc", 2),
                (s, "rc", 2),
                (t, "loan", 1),
                (REFRESH,),
                (t, "loan", 0),
                (s, "rc", 1),
                (t, "rc", 1),
            ),
            (),
        )
        check_request(Case(ids=(0,), owners=((0, 47),), player=47), info)
        with self.assertRaisesRegex(ValueError, "recipients"):
            check_request(
                Case(ids=(0,), owners=((0, 47),), player=47, opening=True), info
            )
        with self.assertRaisesRegex(ValueError, "phase guard"):
            check_request(Case(phase=1), info)

    def test_target_team_before_effect(self):
        packets = (
            b'{"TargetInfo":{"target_id":70}}',
            b'{"TeamInfo":{"entity_id":70,"team":"Team2"}}',
            b'{"SkinGraphicsInfo":{"entity_id":70,"graphics_str":"target"}}',
            b'{"EntityEffectInfo":{"entity_id":70,"effect_type":"SparkEffect"}}',
        )
        with self.assertRaisesRegex(ValueError, "target lifetime"):
            check_target(Case(teams=(2,)), Outcome((), packets))
        with self.assertRaisesRegex(ValueError, "target events"):
            check_target(
                Case(teams=(2,)), Outcome((), packets[:1] + packets[2:] + packets[1:2])
            )

    def test_loan_at_the_load_not_just_the_setter(self):
        trace = ((LIFE, 57), (LIFE, 100))
        reads = ((1, 57, MUT), (2, 100, MUT))
        check_loads(reads, trace, True)
        with self.assertRaisesRegex(ValueError, "loan at id load"):
            check_loads(((1, 57, 0), reads[1]), trace, True)
        with self.assertRaisesRegex(ValueError, "load order"):
            check_loads(tuple(reversed(reads)), trace, True)

    def test_loops_keep_ids_in_the_right_table_scope(self):
        case = (((3, 57),), ((1, 100),), 2)
        held = expected_trace(*case, True, False)

        def locate(items):
            return [(0x100 + i * 4, *e) for i, e in enumerate(items)]

        compare_loop(locate(held), case, True, False)
        for other in (
            expected_trace(*case, False, False),
            expected_trace(*case, True, True),
            held[:-3] + list(reversed(held[-3:])),
        ):
            with self.assertRaisesRegex(ValueError, "revival operations"):
                compare_loop(locate(other), case, True, False)
