#!/usr/bin/env python3
"""Unit and negative-control tests for g05_obstacle_replay_rootcause.py (python -O safe)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g05_obstacle_replay_rootcause as mod


def synthetic_reference_and_frames() -> tuple[dict, np.ndarray, np.ndarray]:
    """Build two clean 1920x1160 frames matching a synthetic reference fixture."""
    base = np.full((mod.EXPECT_H, mod.EXPECT_W, 3), 240, dtype=np.uint8)
    # Paint formula background + linear caret background
    base[1066:1156, 310:1734] = (17, 33, 27)
    base[1066:1156, 667:1200] = (120, 120, 120)

    # Distinct crater patterns at both impact centers
    for idx, (cx, cy) in enumerate(mod.CRATER_CENTERS):
        base[cy - 24 : cy + 24, cx - 24 : cx + 24] = (200 + idx * 10, 210, 220)

    text_digest = hashlib.sha256(base[1066:1156, 310:1734].tobytes()).hexdigest()
    loaded_digest = hashlib.sha256(base.tobytes()).hexdigest()
    samples = {}
    for cx, cy in mod.CRATER_CENTERS:
        patch = base[cy - 24 : cy + 24, cx - 24 : cx + 24]
        samples[f"{cx},{cy}"] = {"changed": 362, "loaded": "0" * 64, "played": hashlib.sha256(patch.tobytes()).hexdigest()}

    cosine = base.copy()
    cosine[1066:1156, 667:1380] = (150, 150, 150)
    cos_text = hashlib.sha256(cosine[1066:1156, 310:1734].tobytes()).hexdigest()
    cos_loaded = hashlib.sha256(cosine.tobytes()).hexdigest()

    ref = {
        "renderer": "Synthetic - Using Device #0",
        "msaa_2d_unsupported": False,
        "game_args": [],
        "settle_boot_s": 4.0,
        "obstacle": {
            "samples": samples,
            "linear": {"text": text_digest, "loaded": loaded_digest},
            "cosine": {"text": cos_text, "loaded": cos_loaded},
        },
    }
    return ref, base.copy(), base.copy()


class TestObstacleReplayRootCause(unittest.TestCase):
    def test_live_9s_passes_when_only_particles_ring_and_caret_differ(self) -> None:
        ref, a, b = synthetic_reference_and_frames()
        # Inject synthetic particle cloud diffs inside all 3 effect boxes + small ring diff + caret diff
        for x0, y0, _, _ in mod.PARTICLE_REGIONS.values():
            b[y0 + 10 : y0 + 20, x0 + 10 : x0 + 20] = (180, 10, 10)
        rx0, ry0, _, _ = mod.RING_REGION
        b[ry0 + 5 : ry0 + 10, rx0 + 5 : rx0 + 10] = (20, 20, 220)
        b[1066:1156, 1202:1205] = 255

        res = mod.decompose_pair(a, b, reference=ref, mode="live_9s", require_same_text=True)
        self.assertTrue(res["ok"], res["violations"])
        self.assertEqual(res["unaccounted_px"], 0)
        self.assertEqual(res["particle_total_px"], 300)
        self.assertEqual(res["regions"]["soldier_180469_ring"], 25)
        self.assertEqual(res["regions"]["caret"], 270)
        self.assertEqual(res["regions"]["formula_text_non_caret"], 0)

    def test_negative_single_unaccounted_pixel_fails(self) -> None:
        ref, a, b = synthetic_reference_and_frames()
        for x0, y0, _, _ in mod.PARTICLE_REGIONS.values():
            b[y0 + 10 : y0 + 15, x0 + 10 : x0 + 15] = (180, 10, 10)
        # Corrupt 1 pixel on the static battlefield outside every dynamic box
        b[200, 600] = (1, 2, 3)

        res = mod.decompose_pair(a, b, reference=ref, mode="live_9s", require_same_text=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["unaccounted_px"], 1)
        self.assertTrue(any("unaccounted pixels" in v for v in res["violations"]))

    def test_negative_crater_mismatch_fails(self) -> None:
        ref, a, b = synthetic_reference_and_frames()
        for x0, y0, _, _ in mod.PARTICLE_REGIONS.values():
            b[y0 + 10 : y0 + 15, x0 + 10 : x0 + 15] = (180, 10, 10)
        # Break crater at (363, 527) on both sides (simulates uncarved obstacle!)
        a[527, 363] = (0, 0, 0)
        b[527, 363] = (0, 0, 0)

        res = mod.decompose_pair(a, b, reference=ref, mode="live_9s")
        self.assertFalse(res["ok"])
        self.assertFalse(res["craters_ok"])
        self.assertTrue(any("crater digests mismatch" in v for v in res["violations"]))

    def test_checkpoint_paused_requires_zero_ring_and_zero_timer(self) -> None:
        ref, a, b = synthetic_reference_and_frames()
        for x0, y0, _, _ in mod.PARTICLE_REGIONS.values():
            b[y0 + 10 : y0 + 15, x0 + 10 : x0 + 15] = (180, 10, 10)

        ok_res = mod.decompose_pair(a, b, reference=ref, mode="checkpoint_paused", require_same_text=True)
        self.assertTrue(ok_res["ok"], ok_res["violations"])

        # Negative control: 1 px ring drift at exact paused checkpoint must fail!
        b_ring = b.copy()
        rx0, ry0, _, _ = mod.RING_REGION
        b_ring[ry0 + 5, rx0 + 5] = (10, 10, 200)
        bad_ring = mod.decompose_pair(a, b_ring, reference=ref, mode="checkpoint_paused")
        self.assertFalse(bad_ring["ok"])
        self.assertTrue(any("ring diff" in v for v in bad_ring["violations"]))

        # Negative control: 1 px timer drift at exact paused checkpoint must fail!
        b_timer = b.copy()
        b_timer[1100, 120] = (255, 255, 255)
        bad_timer = mod.decompose_pair(a, b_timer, reference=ref, mode="checkpoint_paused")
        self.assertFalse(bad_timer["ok"])
        self.assertTrue(any("timer diff" in v for v in bad_timer["violations"]))

    def test_live_post_expiry_requires_zero_particles(self) -> None:
        ref, a, b = synthetic_reference_and_frames()
        rx0, ry0, _, _ = mod.RING_REGION
        b[ry0 + 5 : ry0 + 8, rx0 + 5 : rx0 + 8] = (20, 20, 220)

        ok_res = mod.decompose_pair(a, b, reference=ref, mode="live_post_expiry", require_same_text=True)
        self.assertTrue(ok_res["ok"], ok_res["violations"])
        self.assertEqual(ok_res["particle_total_px"], 0)

        # Negative control: 1 lingering particle pixel after expiry must fail!
        b_part = b.copy()
        px0, py0, _, _ = mod.PARTICLE_REGIONS["effect_180491_ash"]
        b_part[py0 + 12, px0 + 12] = (30, 30, 30)
        bad_part = mod.decompose_pair(a, b_part, reference=ref, mode="live_post_expiry")
        self.assertFalse(bad_part["ok"])
        self.assertTrue(any("particle clouds expired" in v for v in bad_part["violations"]))

    def test_negative_same_text_formula_corruption_outside_caret_fails(self) -> None:
        ref, a, b = synthetic_reference_and_frames()
        # Corrupt 1 pixel inside formula box outside the caret column -> unrecognized formula raises ValueError
        b[1100, 700] = (255, 0, 0)
        with self.assertRaises(ValueError):
            mod.decompose_pair(a, b, reference=ref, mode="live_post_expiry", require_same_text=True)

    def test_negative_wrong_dimensions_rejected(self) -> None:
        ref, a, _ = synthetic_reference_and_frames()
        small = np.zeros((100, 100, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            mod.decompose_pair(a, small, reference=ref, mode="live_9s")


if __name__ == "__main__":
    unittest.main()
