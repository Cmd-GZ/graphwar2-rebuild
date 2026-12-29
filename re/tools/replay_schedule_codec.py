"""Attach ordered room f64 bits to selected slots without mutating the replay model."""

import json

import ballistic_residuals as br
import replay_hole_census as hc
from replay_queue_trace import unique_object


HOLES = {"QueueDestroyObstacle", "DestroyObstacle"}


def typed(event):
    # Python's dict equality accepts 8.0 == 8 and False == 0.0.
    ((name, fields),) = event.items()
    if name in ("LifeQueuedDeath", "LifeInfo") and type(fields["entity_id"]) is not int:
        return False
    if (
        name in ("LifeQueuedDeath", "QueueDestroyObstacle")
        and type(fields["tick"]) is not int
    ):
        return False
    if name in HOLES:
        return all(type(fields[k]) in (float, int) for k in ("pos_x", "pos_y"))
    return True


def matches(a, b):
    if a != b or not typed(a) or not typed(b):
        return False
    if "LifeInfo" in a and a["LifeInfo"]["alive"] is not b["LifeInfo"]["alive"]:
        return False
    for tag in a.keys() & HOLES:
        if hc.xy(a[tag]) != hc.xy(b[tag]):
            return False
    return True


def request(s, raw):
    if s.kind == "L":
        assert raw is None
        return {"L": [s.key, s.due]}
    assert s.kind == "O" and len(raw) == 2
    return {"O": [*raw, s.due]}


def validate(event, s, key, queued):
    assert typed(event)
    if s.kind == "L":
        if queued:
            assert event == {"LifeQueuedDeath": {"entity_id": key, "tick": s.due}}
        else:
            assert event == {"LifeInfo": {"entity_id": key, "alive": False}}
            assert event["LifeInfo"]["alive"] is False
        return
    name = "QueueDestroyObstacle" if queued else "DestroyObstacle"
    assert set(event) == {name}
    fields = event[name].copy()
    assert hc.xy(fields) == tuple(key)
    fields.pop("pos_x")
    fields.pop("pos_y")
    assert fields == ({"radius": 0.5, "tick": s.due} if queued else {"radius": 0.5})


class WireCodec:
    """Initialize once with all (slot, raw_xy_or_None) pairs, including cut slots."""

    def __init__(self, exe, pairs):
        pairs = list(pairs)
        requests = [request(s, raw) for s, raw in pairs]
        rows = br.call(exe, "--frames", requests, None)
        self.frames, self.decoded = {}, {}
        for (s, raw), row in zip(pairs, rows, strict=True):
            for queued, (data, event) in zip((True, False), row, strict=True):
                blob = bytes(data)
                assert len(blob) - 2 == int.from_bytes(blob[:2], "big")
                sender = json.loads(
                    blob[2:],
                    object_pairs_hook=unique_object,
                    parse_int=lambda t: -0.0 if t == "-0" else int(t),
                )
                validate(sender, s, s.key if raw is None else raw, queued)
                validate(event, s, s.key, queued)
                assert matches(self.decoded.setdefault(blob, event), event)
                # Slot equality can cross windows. Retain the object for its lifetime.
                assert (id(s), queued) not in self.frames
                self.frames[id(s), queued] = s, blob

    def packet(self, s, queued):
        slot, blob = self.frames[id(s), queued]
        assert slot is s
        return blob

    def check_remote(self, payload, remote):
        for event in remote:
            n = 2 + int.from_bytes(payload[:2], "big")
            assert 2 < n <= len(payload)
            blob, payload = payload[:n], payload[n:]
            if blob in self.decoded:
                expected = self.decoded[blob]
            else:
                expected = json.loads(blob[2:])
                assert not expected.keys() & (HOLES | {"LifeQueuedDeath"})
                if "LifeInfo" in expected:
                    assert expected["LifeInfo"]["alive"] is True
            assert matches(event, expected)
        assert not payload
