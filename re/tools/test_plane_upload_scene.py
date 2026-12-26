"""Offline test of sample order, geometry sentinels and readback checks. No game or renderer."""
from hashlib import sha256
import gzip
import json
import struct
import unittest

import plane_upload_scene as probe


def checks():
    # Point samples lie inside fully opaque/transparent regions for each disk.
    # This uses only center distances; it is not a renderer or edge oracle.
    trace = []
    bits = [False] * len(probe.POINTS)
    local = None
    side = None
    connection = None
    previous = -1
    for line in gzip.decompress(gzip.compress(probe.replay_bytes(), mtime=0)).splitlines():
        item = json.loads(line)
        tick = item["tick"]
        if tick <= previous:
            raise ValueError("Synthetic recording must be sorted")
        previous = tick
        (event, values), = item["event"].items()
        if event == "NewConnection":
            connection = values["connection_id"]
        elif event == "PlayerInfo" and values["connection_id"] == connection:
            local = values["player_id"]
        elif event == "TeamInfo" and values["entity_id"] == local:
            side = values["team"]
        elif event == "ClearObstacles":
            bits = [False] * len(bits)
        elif event in ("AddObstacle", "DestroyObstacle"):
            for index, (x, y) in enumerate(probe.POINTS):
                dx = x - 500 - 20 * values["pos_x"]
                dy = y - 300 - 20 * values["pos_y"]
                if dx * dx + dy * dy <= (values["radius"] * 20) ** 2:
                    bits[index] = event == "AddObstacle"
        elif event == "GameStateInfo" and values["game_state"] == "ExecutingResults":
            trace.append(("".join(str(int(x)) for x in bits), side))
    return trace


def mock(stride):
    rows, images = {}, {}
    for stage, bits in probe.STAGES.items():
        if stage == "attach":
            words = [0, 0, 0, 0, 1, 1, 1, 0, 0, 1, 0, 0]
        else:
            k = 0.5 if stage in ("open", "add", "carve") else 1
            x, y = 500*k, 300*k
            a = -k if stage == "mirror" else k
            words = [2*x, 2*y, x, y, a, -k, a, 0, 0, -k, x, y]
        raw = bytearray(600000 * stride)
        alpha = [int(b) * 255 for b in bits]
        for (x, y), val in zip(probe.POINTS, alpha):
            raw[stride * (y*1000+x+1)-1] = val
        images[stage] = bytes(raw)
        rows[stage] = dict(stage=stage, texture=["ImageTexture", 1000, 600],
                           image=[1000, 600, 1 if stride == 2 else 5, 0, len(raw)],
                           transform=struct.pack("<12f", *words).hex(),
                           sha256=sha256(raw).hexdigest(), same=[True]*3, alpha=alpha,
                           flags=[True, False, False, True, 0], onscreen=stage != "exit")
    return ["X11", "gl_compatibility", "llvmpipe"], rows, images


class Offline(unittest.TestCase):
    def test_synthetic_replay(self):
        self.assertEqual(checks(), [(probe.STAGES[name], "Team2" if name == "mirror" else "Team1")
                         for name in ("open", "add", "carve", "mirror", "restore", "clear", "refill")])

    def test_raw_buffers(self):
        for stride in (2, 4):
            left = mock(stride)
            right = mock(stride)
            probe.compare(left, right)
            old = right[2]["mirror"]
            right[2]["mirror"] = old[:2001] + bytes([old[2001] ^ 1]) + old[2002:]
            with self.assertRaisesRegex(ValueError, "first different byte.*2001"):
                probe.compare(left, right)

    def test_false_positives(self):
        side = mock(2)
        side[1]["resize"]["transform"] = side[1]["carve"]["transform"]
        with self.assertRaisesRegex(ValueError, "resize did not occur"):
            probe.compare(side, side)
        side = mock(2)
        side[1]["mirror"]["transform"] = side[1]["restore"]["transform"]
        with self.assertRaisesRegex(ValueError, "unexpected transform"):
            probe.compare(side, side)
        side = mock(2)
        side[1]["reenter"]["same"][2] = False
        with self.assertRaisesRegex(ValueError, "identity"):
            probe.compare(side, side)
        side = mock(2)
        del side[1]["add"]
        with self.assertRaises((ValueError, KeyError)):
            probe.compare(side, side)


if __name__ == "__main__":
    unittest.main()
