"""Controls for the player comparison, independent of any locally built library."""

from pathlib import Path
import re
from struct import pack
from types import SimpleNamespace
from unittest import TestCase

from client_request_diagnostics import arm_tables
from desktop_string_history import A, B, KEY
from history_recording_pair import arm_owner, arm_targets, check_late_slot
from bot_added_platforms import player_getters
from method_boundaries import (
    LEADER,
    REQUEST,
    DELIVERY,
    Entry,
    disjoint_pairs,
    log_references,
)
from windows_room_text import deque_target
from player_machine import Machine, dispatch_names
from remote_handler_history import group
from remote_handler_players import (
    COLLISIONS,
    LOG_LINES,
    FILE,
    compare_sites,
    compare_stops,
    check_string,
    log_lines,
)


class PlayerDispatch(TestCase):
    def test_zero_sized_payloads_still_move(self):
        # A wildcard can leave the enclosing event to be dropped at the end.
        # This checks the source convention. The instruction probes count actual reads.
        src = Path(__file__).resolve().parents[2] / "src"
        dispatch = (src / "graphwar_remote_event_handler.rs").read_text(
            encoding="utf-8"
        )
        for name in (
            "TickRequest",
            "AxisModeChangeRequest",
            "FunctionModeChangeRequest",
            "TurnModeChangeRequest",
            "TimeModeChangeRequest",
            "GameStartRequest",
            "FunctionsCalculated",
            "ClearObstacles",
        ):
            with self.subTest(name=name):
                pattern = (
                    rf"(?m)^\s*GraphwarEvent::{name}\s*\(\s*([a-zA-Z_]\w*)\s*\)\s*=>"
                )
                bindings = re.findall(pattern, dispatch)
                self.assertEqual(len(bindings), 1)
                self.assertNotEqual(bindings[0], "_")

    def test_two_coordinates_do_not_identify_their_old_events(self):
        wanted = group(False)
        stops, rest = wanted
        sites = set(stops.values()) | set(rest)
        collision = {key[2]: site for key, site in stops.items() if site in COLLISIONS}
        self.assertEqual(
            collision, {"GameStartRequest": (201, 27), "RemoveTeam": (566, 22)}
        )
        compare_sites(sites, wanted, False)
        with self.assertRaises(ValueError):
            compare_sites(sites - {(305, 23)}, wanted, False)
        before = COLLISIONS | {(i + 1, 1) for i in range(162)}
        compare_sites(before, wanted, True)
        with self.assertRaises(ValueError):
            compare_sites(before, wanted, False)
        wrong = stops.copy()
        a, b = [key for key, pos in stops.items() if pos in COLLISIONS]
        wrong[a], wrong[b] = wrong[b], wrong[a]
        self.assertEqual(set(wrong.values()), set(stops.values()))
        compare_stops(stops, rest, wanted)
        for got, extra in (
            (wrong, rest),
            (stops, []),
            ({k: v for k, v in stops.items() if k != a}, rest),
        ):
            with self.assertRaises(ValueError):
                compare_stops(got, extra, wanted)

    def test_embedded_logs_need_the_exact_filename_and_line(self):
        def text(sites):
            return b"\0".join(FILE + b":" + str(n).encode() for n in sorted(sites))

        log_lines(text(LOG_LINES))
        for bad in (
            text((LOG_LINES - {77}) | {177}),
            text(LOG_LINES).replace(FILE, b"other.rs"),
            text(LOG_LINES | {77_000}),
        ):
            with self.assertRaises(ValueError):
                log_lines(bad)

    def test_preload_order_and_transfer_are_separate(self):
        arm = SimpleNamespace(arm=True, early=False, producer="arm96")
        linux = SimpleNamespace(arm=False, early=False, producer="linux99")
        old = [0, "case", 8, 16, 24, 32, "get", "lock", "set"]
        split = [0, "case", 32, 8, 16, "get", "lock", 24, 8, 16, "set"]
        before = [0, "case", 8, 32, 16, "get"]
        cap = before + ["lock", 8, 16, 24, "set"]
        check_string(arm, True, "lock", False, old, (KEY, A))
        check_string(linux, False, "lock", False, split, (KEY, B))
        check_string(arm, False, "lock", False, cap, (KEY, B))
        check_string(arm, False, "lookup", True, before + ["busy"], None)
        for img, prefix, value in (
            (arm, old, A),
            (arm, cap, A),
            (arm, split, B),
            (arm, [0, "case", 32, 8, 16] + cap[5:], B),
            (linux, cap, B),
        ):
            with self.assertRaises(ValueError):
                check_string(img, False, "lock", False, prefix, (KEY, value))

    def test_request_names_are_disjoint(self):
        owner = "GraphwarRemoteEventHandler"
        base = arm_owner(owner)
        method = "handle_client_remote_event"
        old = "::<std::net::tcp::TcpStream>"
        request = f"::{owner}>::{method}{old}"
        bare = f"<{base}>::{method}"
        legacy = f"{base}::{method}"

        def pick(names):
            return Machine.pick(SimpleNamespace(symbols=names), request)

        for name in (bare, bare + old):
            self.assertEqual(pick([(9, name)]), 9)
            self.assertEqual(arm_targets([(9, name)], request), {9})
        self.assertEqual(arm_targets([(9, legacy)], request), {9})
        for names in (
            [],
            [(9, bare), (10, bare + old)],
            [(9, bare), (9, bare + old)],
            [(9, bare + "::<String>")],
        ):
            with self.assertRaises(AssertionError):
                pick(names)
            with self.assertRaises(AssertionError):
                arm_targets(names, request)
        other = "::SomeManager>::" + method + old
        self.assertEqual(dispatch_names(other), (other,))
        self.assertEqual(
            dispatch_names((request, other)),
            (request, request.removesuffix(old), other),
        )

    def test_arm_registry_requires_x3_before_the_call(self):
        # adrp x3, page; add x3,x3,#0x20. No file bytes needed.
        def tables(*insns):
            return list(arm_tables(0x4034, pack("<" + "I" * len(insns), *insns)))

        page, add, call = 0x90000003, 0x91008063, 0x94000000
        self.assertEqual(tables(page, add, call), [0x4020])
        for instructions in (
            (page - 1, add),
            (page, add - 1),
            (page, add - 32),
            (page, add | (1 << 22)),
            (page, call, add),
            (call, page, add),
        ):
            self.assertEqual(tables(*instructions), [])

    def test_only_the_two_documented_disjoint_inversions(self):
        def row(addr, sites, rebuilt):
            return Entry(
                "graphwar_remote_event_handler",
                "",
                addr,
                frozenset(sites),
                rebuilt,
                "S",
            )

        a = row(LEADER, [135, 136], 134)
        u = row(REQUEST, [143, 435], 43)
        d = row(DELIVERY, [444, 871], 82)
        pairs = [(a, u, True), (a, d, False)]
        self.assertEqual(disjoint_pairs(pairs), (a, u, d))
        fake = row(REQUEST, [143, 435], 88)
        for bad in (
            pairs[:1],
            pairs + [(u, d, True)],
            [(a, fake, True), (a, d, False)],
            [(a, d, False), (a, u, True)],
        ):
            with self.assertRaises(AssertionError):
                disjoint_pairs(bad)

    def test_format_must_be_referenced_by_the_right_method(self):
        def read(p, size):
            return b"....] " + FILE + b":" + str(p).encode() + b" - "

        self.assertEqual(
            log_references(read, [129, 465], DELIVERY), {129: 129, 465: 465}
        )
        self.assertEqual(log_references(read, [], LEADER), {})
        for owner, refs in (
            (DELIVERY, [129]),
            (DELIVERY, [1129, 465]),
            (LEADER, [77]),
            (REQUEST, [129, 465]),
        ):
            with self.assertRaises(AssertionError):
                log_references(read, refs, owner)

    def test_legacy_getters_need_a_dynamic_caller(self):
        container = "<g::Container>"
        name = "g::Container::get_module_wk"
        typed = container + "::get_module_wk::<g::Computer>"

        def get(syms):
            return player_getters(syms, container, "g::Computer")

        self.assertEqual(get([(1, name), (12, name)]), {1, 12})
        self.assertEqual(get([(4, typed)]), {4})
        for bad in ([], [(2, typed), (4, typed)], [(2, name), (4, typed)]):
            with self.assertRaises(AssertionError):
                get(bad)

    def test_length_first_is_not_complete_on_the_first_write(self):
        writes = [(8, 0, 8), (8, 8, 8), (12, 16, 8), (16, 24, 4), (16, 28, 4)]
        check_late_slot(writes)
        for bad in (
            [],
            writes[:-1],
            writes[::-1],
            [(0, 0, 8)] + writes[1:],
            writes + [(20, 24, 4)],
        ):
            with self.assertRaises(AssertionError):
                check_late_slot(bad)

    def test_call_must_target_a_named_deque_specialization(self):
        base = 0x1000
        name = "alloc::collections::vec_deque::VecDeque<T,A>::push_back_mut"
        data = b"\xe8" + pack("<i", 0x100 - 5) + b"\xe8" + pack("<i", 0x200 - 10)
        self.assertEqual(deque_target(base, data, {name: {0x1100, 0x1300}}), 0x1100)
        for bad in (
            {name: {0x1200, 0x1100}},
            {name: {0x1400}},
            {"other::push_back_mut": {0x1100}},
        ):
            with self.assertRaises(ValueError):
                deque_target(base, data, bad)
