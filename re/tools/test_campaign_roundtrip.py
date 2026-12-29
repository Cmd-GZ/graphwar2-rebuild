"""Mutation checks for the independent campaign room/client comparisons."""

import json
from types import SimpleNamespace
import unittest

import campaign_contacts as contacts
import campaign_readback as readback
from campaign_clipping import compare as compare_clip, d64, shift
from campaign_crater import TRIPLE, verify_remote
from campaign_roundtrip import Case, DEAD, Game, HIT, Step, client_state, compare
from campaign_transport import FD, Stage, check_start
from result_authority_player import BuiltPeer, BuiltRoom


def opening():
    request = {"NewConnectionRequest": {"major_version": "2.0", "minor_version": "60"}}
    body = json.dumps(request).encode()
    packet = len(body).to_bytes(2, "big") + body
    initial = Stage("ready", 0, 0xFFFFFFFF, 1, 1, 0, False, 0, 0, 0, b"", (), [])
    return [
        initial,
        initial._replace(
            step="spawn",
            state=1,
            stream_refs=2,
            state_refs=2,
            handle=True,
            operations=("spawn",),
        ),
        initial._replace(
            step="worker",
            state=2,
            fd=FD,
            handle=True,
            operations=("connect", "nonblocking"),
        ),
        initial._replace(
            step="done",
            state=2,
            fd=FD,
            latch=1,
            clock=1,
            count=1,
            packet=packet,
            operations=("join", "peek"),
            events=[
                {"GameStateInfo": {"game_state": "Connecting"}},
                {"Tick": {"current_tick": 1}},
                request,
            ],
        ),
    ]


class CampaignRoundtripTests(unittest.TestCase):
    def test_decimal_conversion_and_frame_order(self):
        old = {"EffectInfo": {"effect_id": 96, "pos_y": 2.9343937983001602}}
        new = {"EffectInfo": {"effect_id": 96, "pos_y": 2.93439379830016}}
        tx, rx = bytearray(72), bytearray(72)
        tx[16:24] = bytes.fromhex("7846aa74a3790740")
        rx[16:24] = bytes.fromhex("7746aa74a3790740")

        def trial(index=2, raw=rx, decoded=new):
            filler = bytes(72)
            room = SimpleNamespace(
                attempts=[(8, filler)] * 5,
                wire=lambda packet: old if packet is tx else "TickRequest",
            )
            received, values = [filler] * 5, ["TickRequest"] * 5
            room.attempts[index - 1] = (8, tx)
            received[index - 1], values[index - 1] = raw, decoded
            data = bytearray()
            for _, packet in room.attempts:
                body = json.dumps(room.wire(packet)).encode()
                data += len(body).to_bytes(2, "big") + body
            verify_remote(175, room, received, data, values)

        trial()
        for kwargs in (
            dict(index=3),
            dict(raw=tx),
            dict(decoded=old),
            dict(decoded={"EffectInfo": {"effect_id": 97, "pos_y": 2.93439379830016}}),
        ):
            with self.subTest(fields=list(kwargs)), self.assertRaises(AssertionError):
                trial(**kwargs)

    def test_third_drill_compares_wire_and_memory(self):
        sent, received = 0xC00FF420C99B103C, 0xC00FF420C99B103D
        self.assertEqual(shift(received, 1), sent)
        self.assertEqual(shift(sent, -1), received)

        def trial(index=4, owner=92, raw=received, decoded=received):
            def event(q):
                return {"FunctionPoints": {"owner_id": owner, "end_x": d64(q)}}

            def payload(q):
                return bytes(24) + q.to_bytes(8, "little") + bytes(40)

            tx = payload(sent)
            room = SimpleNamespace(
                attempts=[(8, bytes(72))] * 6,
                wire=lambda packet: event(sent) if packet is tx else "TickRequest",
            )
            rx, values = [bytes(72)] * 6, ["TickRequest"] * 6
            room.attempts[index] = (8, tx)
            rx[index], values[index] = payload(raw), event(decoded)
            data = bytearray()
            for _, packet in room.attempts:
                body = json.dumps(room.wire(packet)).encode()
                data += len(body).to_bytes(2, "big") + body
            verify_remote(347, room, rx, data, values, TRIPLE)

        trial()
        for kwargs in (
            dict(index=3),
            dict(owner=93),
            dict(raw=sent),
            dict(decoded=sent),
        ):
            with self.subTest(**kwargs), self.assertRaises(AssertionError):
                trial(**kwargs)

    def test_counterfactual_is_confined_to_the_third_endpoint(self):
        old = b'{"tick":347,"end_x":-4.002953162235889}'
        new = b'{"tick":347,"end_x":-3.9942031622358893}'
        natural = SimpleNamespace(
            wire=[1],
            full=[2],
            room=[3],
            masks=[4],
            grids=[5],
            circles=[6],
            holes=2,
            deaths=2,
            vectors=[1, 2, 3, 4],
            lines=[b"{}"] * 90 + [old, old],
            blob=b"a",
        )
        changed = dict(
            vars(natural),
            vectors=[1, 2, 5, 4],
            lines=[b"{}"] * 90 + [new, old],
            blob=b"b",
        )
        compare_clip(natural, natural, -1)
        compare_clip(natural, SimpleNamespace(**changed), 1)
        for diff in (
            dict(lines=[b"{}"] * 90 + [old, new]),
            dict(lines=[b"{}"] * 90 + [new, new]),
            dict(vectors=[1, 5, 3, 4]),
            dict(wire=[0]),
            dict(masks=[0]),
        ):
            with self.subTest(fields=list(diff)), self.assertRaises(AssertionError):
                compare_clip(natural, SimpleNamespace(**(changed | diff)), 1)

    def test_remote_requires_complete_frames_and_payloads(self):
        payload = bytes(72)
        room = SimpleNamespace(attempts=[(8, payload)], serialize=lambda _: b"1")
        data = b"\x00\x011"
        verify_remote(4, room, [payload], data, [1])
        for raw, sent, remote in (
            ([], data, [1]),
            ([payload], data, []),
            ([payload], data[:-1], [1]),
            ([payload], data, [2]),
            ([payload], b"\x00\x012", [2]),
        ):
            with self.assertRaises((AssertionError, ValueError)):
                verify_remote(4, room, raw, sent, remote)

    def test_worker_state_and_packet(self):
        trace = opening()
        check_start(trace, 0, 0, True)
        for index, fields in [
            (1, {"stream_refs": 1}),
            (2, {"state_refs": 2}),
            (2, {"latch": 1}),
            (2, {"handle": False}),
            (3, {"packet": trace[-1].packet[:-1]}),
            (3, {"events": trace[-1].events[::-1]}),
        ]:
            with (
                self.subTest(index=index, fields=fields),
                self.assertRaises(AssertionError),
            ):
                changed = list(trace)
                changed[index] = changed[index]._replace(**fields)
                check_start(changed, 0, 0, True)

    def test_io_before_pump_belongs_to_current_step(self):
        class StopAtPump(Exception):
            pass

        for cls in (BuiltPeer, BuiltRoom):
            guest = object.__new__(cls)
            guest.bufs, guest.writes = {}, {FD: b"old"}
            guest.incoming, guest.delivered = ["old"], ["old"]
            guest.client = guest.handler = guest.queue = guest.tick = 0
            guest.wr = lambda *_: None
            guest.event = lambda *_: 0
            guest.next_tick = guest.qadd = 1
            guest.pump = 2

            def invoke(pc, *args):
                if pc == 1:
                    self.assertEqual(guest.bufs, {FD: b"in"})
                    self.assertEqual(
                        (guest.writes, guest.incoming, guest.delivered), ({}, [], [])
                    )
                    guest.writes[FD] = b"out"
                    guest.incoming.append("wire")
                    guest.delivered.append("local")
                else:
                    self.assertEqual(pc, 2)
                    self.assertEqual(
                        (guest.writes, guest.incoming, guest.delivered),
                        ({FD: b"out"}, ["wire"], ["local"]),
                    )
                    raise StopAtPump

            guest.invoke = invoke
            with self.subTest(role=cls.__name__), self.assertRaises(StopAtPump):
                if cls is BuiltPeer:
                    guest.step_wire(b"in", None)
                else:
                    guest.step_wire(1, [], {FD: b"in"})

    def test_after_submit_rechecks_both_fields(self):
        row = {"tick": 270, "game": 2}
        c = SimpleNamespace(
            tick=64,
            gsm=512,
            u32={128: 270}.__getitem__,
            rd=lambda address, count: {(800, 1): b"\x02"}[address, count],
        )
        self.assertEqual(client_state(c, row), (270, 2))
        for field, value in (("tick", 271), ("game", 3)):
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(AssertionError, "after dispatch"),
            ):
                client_state(c, {**row, field: value})

    def test_raw_fields_and_lengths(self):
        case = Case(75, (HIT,))
        step = Step(b"a", b"b", [DEAD], [DEAD, DEAD], 141, 5, 66)
        game = Game(opening(), (), [step], b"gzip", [bytes(16)])
        compare(case, game, game)
        for fields in (
            {"clock": 142},
            {"client": [DEAD]},
            {"down": b"c"},
            {"room": []},
        ):
            with self.subTest(fields=fields), self.assertRaises(AssertionError):
                compare(case, game._replace(steps=[step._replace(**fields)]), game)
        with self.assertRaises(ValueError):
            compare(case, game._replace(steps=[]), game)
        with self.assertRaisesRegex(AssertionError, "points"):
            compare(case, game._replace(points=[b"\1" + bytes(15)]), game)
        with self.assertRaisesRegex(AssertionError, "save"):
            compare(case, game._replace(save=b"gZip"), game)

    def test_death_before_or_after_receive(self):
        for due in (141, 409):
            pending = {92: 1, 93: 1}, {}, {due: [93]}
            settled = {92: 1, 93: 0}, {93: due}, {}
            self.assertEqual(
                contacts.expected(due - 138, due), ({92: 1, 93: 1}, {}, {})
            )
            self.assertEqual(contacts.expected(due - 137, due), pending)
            self.assertEqual(contacts.expected(due - 1, due), pending)
            self.assertEqual(contacts.expected(due, due), settled)
            self.assertEqual(contacts.expected(due + 1, due), settled)
            self.assertEqual(contacts.expected(due, None), ({92: 1, 93: 1}, {}, {}))

    def test_nonmonotone_opening(self):
        ticks = [1] + [3] * 6 + [2] * 47 + [3] * 6 + [4] * 4 + [141] * 2 + [270] * 2
        run = SimpleNamespace(
            shots=1,
            lines=[{"tick": t} for t in ticks],
            rebuilt=False,
            opening_clocks=[0, *ticks[:59]],
            clock_writes=list(enumerate(ticks[:35], 1)),
        )
        self.assertEqual(readback.verify_ticks(run, 270, 141, True, 2), ticks)
        with self.assertRaises(AssertionError):
            readback.verify_ticks(run, 270, 141, True, 1)
        run.lines.sort(key=lambda row: row["tick"])
        run.opening_clocks = [0, *sorted(ticks)[:59]]
        run.clock_writes = list(enumerate(sorted(ticks)[:35], 1))
        with self.assertRaises(AssertionError):
            readback.verify_ticks(run, 270, 141, True, 2)

    def test_jump_schedule_is_not_linear(self):
        points = [4, 219, 272, 487, 538]
        linear = list(readback.schedule(points, False))
        jumps = list(readback.schedule(points, True))
        self.assertEqual((len(linear), len(jumps)), (539, 11))
        self.assertEqual([t for op, t, _ in jumps if op == "next"], points[1:])
        self.assertIn(("frame", 408, 409), linear)
        self.assertNotIn(("frame", 408, 409), jumps)


if __name__ == "__main__":
    unittest.main()
