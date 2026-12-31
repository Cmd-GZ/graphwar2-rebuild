"""Guard seed propagation at the replay room constructor, before loading an image."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import replay_injection_scope as replay
from replay_tick_listener import FRAME, ORDERS, Trial


class RoomCreated(Exception):
    pass


class ReplaySeed(TestCase):
    def test_listener_uses_each_requested_room_seed(self):
        binary = Path("synthetic.so")
        for seed in ORDERS:
            with (
                self.subTest(seed=seed),
                patch.object(replay, "ReplayRoom", side_effect=RoomCreated) as room,
            ):
                with self.assertRaises(RoomCreated):
                    Trial(binary, seed, FRAME, (), "")
                room.assert_called_once_with(binary, seed)

    def test_non_listener_default_stays_77(self):
        binary = Path("synthetic.so")
        with patch.object(replay, "ReplayRoom", side_effect=RoomCreated) as room:
            with self.assertRaises(RoomCreated):
                replay.Run(binary, FRAME)
            room.assert_called_once_with(binary, 77)
