#!/usr/bin/env python3
"""Run the original room with one extra positioned soldier and timed removals.

Use the same two clients and command. Vary the skin, the ID being removed,
the point of removal, the targeted circle and the target's life entry. Published
effects and queued deaths are outputs, never input to replay prediction.
"""
import gc
import struct

from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import Room, words

OUT = ROOT / 'fixtures/removal_truth.jsonl'


class RemovalRoom(Room):
    def step(self, *args, **kwargs):
        row = super().step(*args, **kwargs)
        if row['event'] and 'PosInfo' in row['event']:
            self.positions.append(row['event'])
        return row

    def __init__(self):
        self.positions = []
        super().__init__(False, False, 0, 5.0, 100)


def exercise(skin, remove, count, when, *, reset=False, y=0., radius=.5, alive=True,
             leave_team=False):
    room = RemovalRoom()
    roster = sorted((room.u32(p), room.u32(p+4))
                    for p in room.buckets(room.managers[5] + 24, 8))
    assert roster == [(71, 70), (72, 70), (74, 73), (75, 73)]
    # #71 and #74 already have locations. Record all inputs in wire form.
    room.step(26, struct.pack('<dddI', 0., y, radius, 75))
    positions = room.positions
    assert sorted(e['PosInfo']['entity_id'] for e in positions) == [71, 74, 75]
    if alive is not None:
        room.invoke(0x454b40, room.managers[11], 75, int(alive), 0)
    room.step()
    # Only actual entries become LifeInfo inputs. Byte 2 means no entry.
    life = []
    for sid, expected in [(71, True), (74, True), (75, alive)]:
        value = room.invoke(0x454950, room.managers[11], sid) & 255
        assert value == (2 if expected is None else int(expected)), (sid, value)
        if value != 2:
            life.append({'LifeInfo': {'entity_id': sid, 'alive': bool(value)}})
    inputs, registrations, removed = [], [], []

    def apply(tag, payload):
        row = room.step(tag, payload)
        inputs.append(row['event'])
        if tag == 14:
            assert len(row['removal_order']) == 15
        for event in row['stream']:
            if 'EntityEffectInfo' in event:
                registrations.append(event['EntityEffectInfo'])
            if 'EntityRemoved' in event:
                removed.append(event['EntityRemoved']['entity_id'])

    if leave_team:
        assert room.invoke(0x3c2120, room.managers[10], 75) & 255 == 1
        apply(25, words(75))
        assert inputs == [{'RemoveTeam': {'entity_id': 75}}]
        assert room.invoke(0x3c2120, room.managers[10], 75) & 255 == 2
        assert room.invoke(0x454950, room.managers[11], 75) & 255 == 1
    if skin is not None:
        apply(51, room.string('bot_0') + words(skin))
        if reset:
            apply(51, room.string('red') + words(skin))
    if when == 'before':
        for _ in range(count):
            apply(14, words(remove))
    room.client_request(11, 34, room.string('0') + words(70))
    room.client_request(11, 32, words(70))
    hits = [r[1:] for r in room.results() if r[0] == 'hit']
    for conn in (11, 11, 12):
        room.client_request(conn, 38)
    events = room.steps[-1]['stream']
    assert events[-1] == {'GameStateInfo': {'game_state': 'ExecutingResults'}}
    if when == 'after':
        for _ in range(count):
            apply(14, words(remove))
    # Use the death tick measured with #75 present. Deliver the same ticks
    # in every case. Even duplicate removals go through all subscriptions.
    deaths = []
    for t in range(101, 174):
        row = room.step(0, words(t), tick=t)
        deaths += [[t, event['LifeInfo']] for event in row['stream'] if 'LifeInfo' in event]
    return dict(when=when, roster=roster, positions=positions, life=life,
                inputs=inputs, registered=registrations, removed=removed,
                hits=hits, events=events, deaths=deaths)


def cases():
    for skin in (None, 73, 75):
        yield exercise(skin, None, 0, 'before')
        gc.collect()
    for skin, remove, count in ((None, 75, 1), (None, 75, 2), (73, 75, 2),
                                (73, 72, 1), (None, 0xffffffff, 2)):
        yield exercise(skin, remove, count, 'before')
        gc.collect()
    yield exercise(73, 75, 2, 'after')
    gc.collect()
    yield exercise(73, None, 0, 'before', reset=True)
    for radius in (.25, .5):
        gc.collect()
        yield exercise(None, None, 0, 'before', y=.35, radius=radius)
    for alive in (False, None):
        gc.collect()
        yield exercise(None, None, 0, 'before', alive=alive)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    rows = list(cases())
    # Same published hits and deaths as the first room, with exactly one extra input.
    without_team = exercise(None, None, 0, 'before', leave_team=True)
    assert without_team == dict(rows[0], inputs=[{'RemoveTeam': {'entity_id': 75}}])
    print('RemoveTeam control:', without_team['hits'], without_team['deaths'])
    jsonl(OUT, rows, write)
