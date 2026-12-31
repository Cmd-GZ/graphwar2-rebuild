"""Keep the two joins distinct and bind retries to the right client tick."""

from unittest import TestCase

from client_connection_history import (
    BASE,
    CURRENT,
    ENTRY,
    ROLES,
    callbacks,
    check_callbacks,
    check_groups,
)
from stream_lifetime_oracle import frame, verify_retry


def groups():
    return {ENTRY[role]: [CURRENT[k] for k in keys] for role, keys in ROLES.items()}


class ClientConnection(TestCase):
    def test_join_occurs_twice_with_one_location(self):
        hits = groups()
        self.assertEqual(check_groups(CURRENT, hits), ENTRY)
        hits[ENTRY["tick"]].pop()
        with self.assertRaises(ValueError):
            check_groups(CURRENT, hits)

    def test_join_cannot_move_to_worker(self):
        hits = groups()
        hits[ENTRY["worker"]].append(hits[ENTRY["tick"]].pop())
        with self.assertRaises(ValueError):
            check_groups(CURRENT, hits)

    def test_previous_location_is_not_current(self):
        hits = groups()
        hits[ENTRY["connect"]] = [BASE["start"]]
        with self.assertRaises(ValueError):
            check_groups(CURRENT, hits)

    def test_subscriptions_check_order_and_reused_target(self):
        rows = callbacks()
        check_callbacks(rows, True)
        with self.assertRaises(ValueError):
            check_callbacks(rows[:2] + rows[2:][::-1], False)
        with self.assertRaises(ValueError):
            check_callbacks(rows[:-1] + [(rows[-1][0], rows[0][1])], False)
        with self.assertRaises(ValueError):
            check_callbacks(rows[:-1], False)
        moved = [(k, p + 1) for k, p in rows]
        check_callbacks(moved, False)
        with self.assertRaises(ValueError):
            check_callbacks(moved, True)

    def test_reconnect_needs_both_wire_and_delivery_boundaries(self):
        body = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
        ticks = [[frame("Tick", current_tick=t)[2:]] for t in range(1, 5)]
        history = [[frame("GameStateInfo", game_state="Connecting")[2:]], *ticks]
        history[1].append(frame("GameStateInfo", game_state="Disconnected")[2:])
        history[3].append(body[2:])
        rows = [("first", [], b""), ("first", [], body)]
        verify_retry(rows, history)
        for wrong in (rows[::-1], rows + [("second", [], body)]):
            with self.assertRaises(AssertionError):
                verify_retry(wrong, history)
        history[2].append(history[3].pop())
        with self.assertRaises(AssertionError):
            verify_retry(rows, history)
