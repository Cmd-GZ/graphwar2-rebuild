#!/usr/bin/env python3
"""Test math library sensitivity of recorded endpoints with two original Linux clients.

Each original 0x3e2830 calls 0x3c2530. Feed the first a boundary far enough
for its full vector, and the second the first one's last point after wire
encoding/decoding. The five cases isolate DiffEq sampling, without collisions,
room timing or any assumption about which platform recorded a particular game.
The two Rust aggregate files supplied here are from uniform libm 2.31 runs.
"""
import argparse
import itertools
import json
from pathlib import Path
import struct

from linux_oracle import ROOT
from math_function_native import STEAM_LIBM_SHA
from recording_corpus import Native, REPLAYS, analyze, bits, projections, read, windows

OUT = ROOT / "fixtures/recording_math.json"
# All five placement predictions that changed when switching math libraries.
CASES = [("1783255136", 0), ("1783264425", 4), ("1783266262", 0),
         ("1783428287", 2), ("1783428358", 0)]


def shot_inputs(file, batch):
    events = list(read(REPLAYS / file))
    start, stop, _ = list(windows(events))[batch]
    (projection,) = (r for r in projections(REPLAYS / file) if start <= r[3][0] < stop)
    team, mode, info, points, sid, end = projection
    assert json.loads(mode[1])["FunctionModeInfo"]["function_mode"] == "DiffEqFunction"
    (explosion,) = (d for _, k, d in events[start:stop]
                    if k == "EffectInfo" and d["effect_type"] == "ExplosionEffect")
    owner = lambda d: d["owner_id"] == sid
    submission = next(d for _, k, d in reversed(events[:start]) if k == "FunctionInfo" and owner(d))
    assert submission["corrected_function"] is None
    # In DiffEq the submitted text passes through. Construct the input without
    # reading a corrected string, a FunctionPoints endpoint or an impact.
    shot = {**submission, "corrected_function": submission["function"]}
    assert shot == events[info[0]][2]
    args = (team[1], mode[1], json.dumps({"FunctionInfo": shot}).encode(), sid)
    pos = next(d for _, k, d in reversed(events[:start]) if k == "PosInfo" and d["entity_id"] == sid)
    setup = pos["pos_x"], pos["pos_y"]
    assert setup == tuple(events[points[0]][2][k] for k in ("start_x", "start_y"))
    far = -25. if json.loads(team[1])["TeamInfo"]["team"] == "Team2" else 25.
    return args, setup, far, submission["function"], explosion, end


def probe(images, file, batch):
    args, setup, far, _, explosion, end = shot_inputs(file, batch)
    sid = args[-1]
    host = images["host"]
    cases = []
    for x, y in itertools.product(host.candidates(setup[0], False), host.candidates(setup[1], True)):
        for name, image in images.items():
            size, last = image.clip(*args, x, y, far)
            last_y = struct.unpack_from("<d", image.client.points(sid), size * 16 - 8)[0]
            decoded = [host.receive(v) for v in (x, y, last, last_y)]
            assert tuple(decoded[:2]) == setup
            rows = {}
            for receiver, other in images.items():
                n, kept = other.clip(*args, *decoded[:3])
                rows[receiver] = dict(count=n, last=kept.hex(), end_match=bits(kept) == bits(end))
            match = all(bits(a) == bits(explosion[k]) for a, k in zip(decoded[2:], ("pos_x", "pos_y")))
            cases.append(dict(start=[x.hex(), y.hex()], sampler=name, count=size,
                              endpoint=[last.hex(), last_y.hex()],
                              delivered=[v.hex() for v in decoded[2:]], impact_match=match, receivers=rows))
    assert cases and any(c["impact_match"] and c["receivers"]["host"]["end_match"] for c in cases)
    return dict(file=file, batch=batch, trials=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--libm231", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--envelope", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    images = {"host": Native(), "steam": Native(libm231=args.libm231)}
    assert images["host"].client.image.base != images["steam"].client.image.base
    legacy = analyze(args.json, args.envelope)
    host = json.loads((ROOT / "fixtures/recording_corpus.json").read_text())
    # analyze runs its independent native control under Python's host libm.
    assert legacy.pop("native_linux") == host["native_linux"]
    assert legacy.pop("shooter_preimages") == host["shooter_preimages"]
    pairs = [probe(images, *case) for case in CASES]
    result = dict(steam_libm_sha256=STEAM_LIBM_SHA, uniform_steam=legacy, original_probes=pairs)
    content = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.write:
        OUT.write_text(content)
    elif content != OUT.read_text():
        raise SystemExit(f"mismatch in {OUT.name}")
    print(OUT.name, len(pairs), "original pairs", legacy["compatibility"]["compatible_batches"],
          "batches compatible with uniform Steam libm")


if __name__ == "__main__":
    main()
