"""C-13. Separate end_x sensitivity from fixed-game sender compatibility.

Never infer the actual room trajectory. Every point vector below is a Linux
2.0.60 *receiver* running 0x3e2830 under specified inputs. No replay content,
identifiers or event bodies are written. Requires a local frozen snapshot.
"""

import argparse
from collections import Counter, defaultdict
import ctypes as ct
from functools import lru_cache
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from struct import pack, pack_into, unpack_from

import ballistic_residuals as br
import prefire_corpus as pc
import prefire_history as ph
import replay_hole_census as hc
from recording_corpus import Native, bits
from replay_function_oracle import Event, HIGH, Word, projections
from replay_hole_routes import packets


def records(files):
    raw, shots = {}, {}
    remaining = 0
    for path in files:
        events = list(pc.read(path))
        context = {
            point[0]: ((team[1], mode[1], info[1], sid), point[1])
            for team, mode, info, point, sid, _ in projections(path)
        }
        for j, (a, b, _) in enumerate(pc.windows(events)):
            points = [
                (i, d)
                for i, (_, k, d) in enumerate(events[a:b], a)
                if k == "FunctionPoints"
            ]
            owners = [d["owner_id"] for _, d in points]
            hc.explosions(events[a:b], owners, [])
            if not points:
                continue
            effects = [
                d
                for _, k, d in events[a:b]
                if k == "EffectInfo" and d["effect_type"] == "ExplosionEffect"
            ]
            raw[path.name, j] = {"owners": owners}
            for slot, ((n, row), impact) in enumerate(
                zip(points, effects, strict=True)
            ):
                args, original = context.pop(n)
                assert args[-1] == row["owner_id"]
                shots[path.name, j, slot] = args, row, impact, original
        remaining += len(context)
    assert (len(raw), len(shots), remaining) == (1080, 1290, 1)
    return raw, shots


def encode(native, event):
    out = (Word * 3)()
    native.serialize(out, event)
    cap, ptr, n = out
    assert 0 < n <= cap <= 4096
    try:
        return ct.string_at(ptr, n)
    finally:
        native.client.image.dealloc(ptr, cap, 1)


def points_event(sid, x, y, end):
    ev = Event()
    ev[0], ev[4] = HIGH + 37, sid
    pack_into("<ddd", ev, 8, x, y, end)
    return ev


def vector(native, args, x, y, end):
    """Dispatch already-decoded inputs. Tightening a one-point shot can return zero points."""
    team, mode, info, sid = args
    client = native.client
    for msg, tag in zip((team, mode, info), (24, 46, 35), strict=True):
        client.send(client.decode_event(msg, tag))
    assert client.points(sid) is None
    client.send(points_event(sid, x, y, end))
    raw = client.points(sid)
    assert raw is not None
    return raw


def kind(last, end, direction):
    if bits(last) == bits(end):
        return "same"
    assert (last - end) * direction < 0
    if last == math.nextafter(end, -direction * math.inf):
        return "inner_ulp"
    if abs(last - end) <= 1e-9:
        return "other_small"
    return "over_1e-9"


def adjacent(native, args, wire, direction, x, y, end, impact, sample, proof):
    inner, outer = (
        math.nextafter(impact, s * math.inf) for s in (-direction, direction)
    )
    shorter, current, longer = (
        sample(0, x, y, value) for value in (inner, impact, outer)
    )
    assert current.startswith(shorter) and longer.startswith(current)
    assert len(current) >= 16 and current[-16:-8] == bits(end)
    assert encode(native, points_event(args[-1], x, y, end)) == wire
    n = len(current) // 16
    minus = (len(current) - len(shorter)) // 16
    plus = (len(longer) - len(current)) // 16
    assert minus == int(bits(impact) == bits(end)) and plus in (0, 1)
    if plus:
        assert not minus and longer[-16:-8] == bits(outer)
    # Round-trip only the proposed outer end. No claim about its start.
    trial = encode(native, points_event(args[-1], x, y, outer))
    decoded = native.client.decode_event(trial, 37)
    back = bytes(decoded)[24:32] == bits(impact)
    proof.update(pack("<dddQ?", inner, impact, outer, n, back))
    for v in (shorter, current, longer):
        proof.update(sha256(v).digest())
    return n, plus, back


def audit(book, host, selections=None, steam=None):
    images = (host, steam)
    stats = defaultdict(Counter)
    proof, frames = sha256(), sha256()
    batches = set()
    for key, (args, obs, hit, wire) in book.items():
        sign = -1 if json.loads(args[0])["TeamInfo"]["team"] == "Team2" else 1
        direction = "left" if sign == -1 else "right"
        x, y, end = (float(obs[a]) for a in ("start_x", "start_y", "end_x"))
        impact = float(hit["pos_x"])
        where = kind(end, impact, sign)
        group = "different" if where != "same" else "same"
        if group == "different":
            batches.add(key[:2])

        @lru_cache(maxsize=32)
        def sample(lib, i, j, k):
            sx, sy, ex = unpack_from("<ddd", i + j + k)
            return vector(images[lib], args, sx, sy, ex)

        def points(lib, i, j, k):
            return sample(lib, bits(i), bits(j), bits(k))

        proof.update(pc.compact([*key, args[-1]]).encode())
        n, plus, back = adjacent(
            host, args, wire, sign, x, y, end, impact, points, proof
        )
        stats["category"][f"{where}.{direction}"] += 1
        stats["rows"][group] += 1
        stats["sample"]["retained"] += n
        if n == 1:
            stats["single_point"][group] += 1
        if group == "different":
            if plus:
                stats["one_extra"][f"{where}.{direction}"] += 1
            stats["outward_ulp"][f"adds_{plus}.back_{int(back)}"] += 1
        if selections is not None:
            cond = group == "different" and plus and back
            analyze_selected(
                selections[key],
                points,
                x,
                y,
                end,
                impact,
                sign,
                direction,
                group,
                cond,
                frames,
                stats,
            )
        sample.cache_clear()
    assert len(batches) == 226 and stats["sample"]["retained"] == 8065413
    result = {"observations": dict(stats), "clip_sha256": proof.hexdigest()}
    if selections is not None:
        result["selected_sha256"] = frames.hexdigest()
    return result


def classify(values):
    return "all" if all(values) else "some" if any(values) else "none"


def analyze_selected(
    proposals, sample, x, y, end, ex, sign, direction, group, cond, digest, stats
):
    """Hold the receiver library and decoded start fixed for the end-only intervention."""
    labels = set()
    size_diff = set()
    same_x, same_xy, middle, full = [], [], [], []
    assert any(tag < 2 for tag, *_ in proposals)
    fields = {p[1:] for p in proposals}
    varied = ",".join(
        k
        for k, col in zip(
            ("x", "y", "end", "ey"), zip(*fields, strict=True), strict=True
        )
        if len(set(col)) > 1
    )
    stats["varied"][varied or "fixed"] += 1
    for (route, *coords), weight in sorted(proposals.items()):
        host, peer = route % 2, route // 2
        sx, sy, tx, ty = map(float.fromhex, coords)
        at_source = sample(host, sx, sy, tx)
        # This is a receiver with room inputs, not the unobserved historical room.
        assert at_source[-16:] == pack("<dd", tx, ty)
        switched = sample(peer, sx, sy, tx)
        prior = sample(peer, x, y, tx)
        final = sample(peer, x, y, ex)
        assert final[-16:-8] == bits(end)
        if bits(tx) == bits(ex):
            move = "fixed"
        elif ex == math.nextafter(tx, -sign * math.inf):
            move = "in"
        else:
            assert ex == math.nextafter(tx, sign * math.inf)
            move = "out"
        delta = (len(final) - len(prior)) // 16
        assert abs(delta) <= 1 and (prior.startswith(final) or final.startswith(prior))
        assert delta == 0 or (move, delta) in (("in", -1), ("out", 1))
        labels.add(f"{move}.{delta:+d}")
        size_diff.add((len(final) - len(at_source)) // 16)
        same_x.append(bits(tx) == bits(end))
        same_xy.append(at_source[-16:] == final[-16:])
        full.append(at_source == final)
        middle.append(
            same_xy[-1]
            and len(at_source) == len(final)
            and at_source[16:-16] != final[16:-16]
        )
        stats["sample"]["slot_conditions"] += weight
        stats["sample"]["distinct_tuples"] += 1
        digest.update(pack("<QQ", route, weight))
        for v in (at_source, switched, prior, final):
            digest.update(sha256(v).digest())
    assert len(size_diff) == 1
    if group == "different":
        assert len(labels) == 1 and cond == ("in.-1" in labels)
    stats[f"end_only.{group}"][f"{direction}.{','.join(sorted(labels))}"] += 1
    stats[f"count_diff.{group}"][str(next(iter(size_diff)))] += 1
    for name, flags in (
        ("equal_x", same_x),
        ("equal_xy", same_xy),
        ("equal_all", full),
        ("equal_xy_changed_interior", middle),
    ):
        stats[name][f"{group}.{classify(flags)}"] += 1


def original_roundtrip(native, wire, tag, coordinates):
    """Check original 0x5041b0 decoded fields, then restore sender bits and reserialize."""
    event = native.client.decode_event(wire.encode(), tag)
    fmt = "<" + "d" * len(coordinates)
    received = unpack_from(fmt, event, 8)
    pack_into(fmt, event, 8, *coordinates)
    assert encode(native, event) == wire.encode()
    return received


def gather(file, j, row, book, native, opening, assignment):
    messages = list(packets(row["wires"]))
    hc.explosions(
        [(0, k, v) for k, v, _ in messages], [sid for sid, _ in row["teams"]], []
    )
    points = [(v, wire) for k, v, wire in messages if k == "FunctionPoints"]
    effects = [
        (v, wire)
        for k, v, wire in messages
        if k == "EffectInfo" and v["effect_type"] == "ExplosionEffect"
    ]
    infos = [v for k, v, _ in messages if k == "FunctionInfo"]
    for i, ((sid, flip), (point, pwire), (effect, ewire), info) in enumerate(
        zip(row["teams"], points, effects, infos, strict=True)
    ):
        key = file, j, i
        (team, mode, fn, owner), obs, hit, _ = book[key]
        assert owner == sid == point["owner_id"] == info["owner_id"]
        assert flip == (json.loads(team)["TeamInfo"]["team"] == "Team2")
        assert row["mode"] == json.loads(mode)["FunctionModeInfo"]["function_mode"]
        assert info == json.loads(fn)["FunctionInfo"]
        xyz = tuple(float(point[a]) for a in ("start_x", "start_y", "end_x"))
        xy = tuple(float(effect[a]) for a in ("pos_x", "pos_y"))
        # Even a swap of equal-weight openings can leave all per-shot totals intact.
        offset = opening.offset[sid]
        assert (
            tuple(map(pc.as_u64, xyz[:2]))
            == opening.positions[assignment][offset : offset + 2]
        )
        assert bits(xyz[2]) == bits(xy[0])
        start_x, start_y, ex = original_roundtrip(native, pwire, 37, xyz)
        dx, dy = original_roundtrip(native, ewire, 44, xy)
        assert pack("<ddd", start_x, start_y, ex) == pack(
            "<ddd", obs["start_x"], obs["start_y"], hit["pos_x"]
        )
        assert pack("<dd", dx, dy) == pack("<dd", ex, hit["pos_y"])
        yield key, tuple(x.hex() for x in (*xyz, xy[1]))


def choices(raw, variants, reference):
    entries = list(map(json.loads, variants.read_bytes().splitlines()))
    hc.forecasts(raw, entries, reference)
    keep = {}
    for (file, j), (matrix, _, n) in entries:
        rows = {
            (i, c) for i, votes in enumerate(matrix) for c, y in enumerate(votes) if y
        }
        keep.setdefault(file, rows.copy()).intersection_update(rows)
    assert len(keep) == 282 and all(keep.values())
    assert sum(map(len, keep.values())) == 8569
    return keep


def collect(files, raw, book, native, binary, steam, variants, reference):
    keep = choices(raw, variants, reference)
    result = defaultdict(Counter)
    for path in files:
        if path.name not in keep:
            continue
        plan, *turns = [x for _, x in pc.project(pc.read(path))]
        opening = None
        for code, lib in enumerate((None, steam)):
            openings = defaultdict(list)
            for assignment, c in sorted(keep[path.name]):
                if c % 2 == code:
                    openings[assignment].append(c)
            if not openings:
                continue
            req = []
            for n in openings:
                req.append({"trial": [plan["open"], n]})
                req.extend(turns)
            replies = iter(br.call(binary, "--send-trial", req, lib))
            for n, routes in openings.items():
                profile = next(replies)
                if opening is None:
                    pc.verify_profile(native, plan["open"], profile, Counter())
                    opening = ph.Opening(profile)
                assert profile == opening.raw
                for j, turn in enumerate(turns):
                    row = next(replies)
                    if (path.name, j) not in raw:
                        continue
                    assert [sid for sid, flip in row["teams"]] == raw[path.name, j][
                        "owners"
                    ]
                    for key, coords in gather(
                        path.name, j, row, book, native, opening, n
                    ):
                        for c in routes:
                            result[key][(c, *coords)] += 1
            assert next(replies, None) is None
    assert list(result) == list(book)
    assert all(sum(d.values()) == len(keep[k[0]]) for k, d in result.items())
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--snapshot", type=Path, required=True)
    ap.add_argument("--variants", type=Path)
    ap.add_argument("--libm231", type=Path)
    ap.add_argument("--prefire", type=Path)
    ap.add_argument(
        "--check", type=Path, help="compare against a summary of the same scope"
    )
    args = ap.parse_args()
    if (
        not __debug__
        or os.environ.get("LD_PRELOAD")
        or os.environ.get("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        ap.error("requires assertions, default settlement and no preload")
    extra = (args.variants, args.libm231, args.prefire)
    if any(extra) and not all(extra):
        ap.error("supply all three sender options or none")
    reference = json.loads(br.OUT.read_bytes())
    assert (
        sha256(Path("/usr/lib/libm.so.6").read_bytes()).hexdigest()
        == reference["libm_sha256"]["host"]
    )
    files = hc.snapshot(args.snapshot)
    raw, book = records(files)
    native = Native()
    selected, steam = None, None
    if all(extra):
        assert (
            sha256(args.libm231.read_bytes()).hexdigest()
            == reference["libm_sha256"]["steam"]
        )
        selected = collect(
            files,
            raw,
            book,
            native,
            args.prefire,
            args.libm231,
            args.variants,
            reference,
        )
        steam = Native(libm231=args.libm231)
    summary = audit(book, native, selected, steam)
    result = json.dumps(summary, indent=2, sort_keys=True)
    if args.check:
        assert result == json.dumps(
            json.loads(args.check.read_bytes()), indent=2, sort_keys=True
        )
    print(result)


if __name__ == "__main__":
    main()
