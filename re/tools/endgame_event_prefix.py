"""Offline source check for the endgame delivery experiment in 16-client §121.

Run from the repository root with PYTHONPATH=re/tools. No sockets, playback
or log files. Report only indices, event counts and prefix digests.
"""

import argparse
from collections import defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

import match_serve as ms


FIX = Path("re/fixtures")
FILE = "1793897298"
REPLAY = Path(".reference/replays/gw2-replays-snapshot/replays") / FILE
PIN = "f5bc8713c4080dd3e520238111bfd5ba29c11a93c221bddc297ee06112f280f0"
NEW = b'{"NewConnection":{"connection_id":228}}'
PHASES = ("match_ready", "match_play", "endgame_popup")
# One order-preserving choice for equal bytes, except for the initial handshake.
# Number the replay from one. Zero is reserved for the local connection.
ORIGIN = (
    (0, 7, 5, 6, 2, 3, 4, *range(8, 27), *range(29, 35), *range(36, 39), *range(57, 64)),
    tuple(range(77, 85)),
    tuple(range(85, 105)),
)
SKIP = (1, 27, 28, 35, *range(39, 57), *range(64, 77))
ABSENT = (1, 27, 28, *range(65, 75))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unpack(blob):
    # The frozen envelope in replay_payloads.frozen. Never dump a parsed object
    # back to JSON: ordering, whitespace and numeric spellings are observable.
    events, ticks = [], []
    for line in gzip.decompress(blob).splitlines():
        start = b'{"event":'
        body, sep, end = line.rpartition(b',"tick":')
        require(body.startswith(start) and sep and end.endswith(b"}"), "replay envelope")
        tick = int(end[:-1])
        require(tick >= 0 and end == b"%d}" % tick, "replay tick")
        event = body[len(start) :]
        require(event.startswith(b"{") and event.endswith(b"}"), "event envelope")
        require(len(json.loads(event)) == 1, "event shape")
        events.append(event)
        ticks.append(tick)
    require(len(events) == 104, "replay length")
    return events, ticks


def compare(events, phases):
    require(len(events) == 104, "replay length")
    require(tuple(name for name, _ in phases) == PHASES, "phase order")
    for k, ((_, seq), indices) in enumerate(zip(phases, ORIGIN), 1):
        require(len(seq) == len(indices), f"phase {k} length")
        for j, (raw, origin) in enumerate(zip(seq, indices), 1):
            expected = events[origin - 1] if origin else NEW
            require(raw == expected, f"phase {k} event {j} bytes")
    require(not any(x.startswith(b'{"NewConnection":') for x in events), "unexpected connection")
    used = [i for phase in ORIGIN for i in phase if i]
    require(sorted(used + list(SKIP)) == list(range(1, 105)), "origin multiplicity")


def groups(seq):
    same = defaultdict(list)
    for i, raw in enumerate(seq, 1):
        same[raw].append(i)
    return [v for v in same.values() if len(v) > 1]


def inspect_ready(seq):
    # Separate from the raw comparison. Both offline remote_event helpers
    # reencode with ensure_ascii=False and Python's default separators.
    for j, raw in enumerate(seq, 1):
        obj = json.loads(raw)
        probe = json.dumps(obj, ensure_ascii=False).encode()
        compact = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
        require(raw != probe and raw == compact, f"first phase reencoding {j}")


def check_prefix(events, n, digest):
    require(type(n) is int and n in ms.TURN_PREFIXES, "prefix count")
    require(len(events) == 104, "replay length")
    # Compare the marker against replay events #85..#(84+n), independently
    # of ms.enc. Its frame length is two bytes, not the phase ledger's four.
    h = sha256()
    for raw in events[84 : 84 + n]:
        h.update(len(raw).to_bytes(2, "big"))
        h.update(raw)
    require(h.hexdigest() == digest, "prefix bytes")


def source(replay=REPLAY, fixture=FIX / "frame_endgame_events.txt"):
    files = json.loads((FIX / "guardrails.json").read_bytes())["corpus"]["files"]
    require(files.count(f"{PIN}  {FILE}") == 1, "guardrail pin")
    data = replay.read_bytes()
    require(sha256(data).hexdigest() == PIN, "replay digest")
    # Reject unpinned text before passing it to the fixture parser.
    require(sha256(fixture.read_bytes()).hexdigest() == ms.ENDGAME_SHA, "fixture digest")
    meta, phases, digest = ms.load_fixture(fixture)
    require(digest == ms.ENDGAME_SHA, "fixture digest")
    events, ticks = unpack(data)
    compare(events, phases)
    inspect_ready(phases[0][1])
    require([ms.phase_tick_base(meta, i) for i in range(3)] == [6, 550, 1485], "bases")
    require(ticks[84:95] == [1341] * 4 + [1348, 1397, 1432] + [1485] * 4, "turn stamps")
    require(all(x.startswith(b'{"FunctionInfo":') for x in events[63:76]), "first edits")
    require(events[62].startswith(b'{"HatGraphicsInfo":'), "row 63")
    for i in (26, 27):
        a, b = (json.loads(events[j])["PosInfo"] for j in (i, i + 2))
        require(
            a.keys() == b.keys() and {k for k in a if a[k] != b[k]} == {"pos_x", "pos_y"},
            "earlier position",
        )
    require(
        events[32] == events[63]
        and events[74] == events[75] == events[88]
        and events[90] == events[91],
        "equal edits",
    )
    flat = [raw for _, seq in phases for raw in seq]
    kept = set(flat)
    missing = tuple(i for i in SKIP if events[i - 1] not in kept)
    require(missing == ABSENT, "omitted instances")
    require(
        (len(set(events)), len(kept), len(set(events) & kept)) == (73, 61, 60),
        "distinct event counts",
    )
    return events, phases


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--replay", type=Path, default=REPLAY)
    ap.add_argument("--fixture", type=Path, default=FIX / "frame_endgame_events.txt")
    ap.add_argument("--prefix", type=int, help="check an additional marker with --sha256")
    ap.add_argument("--sha256", help="expected turn_prefix digest from the room log")
    args = ap.parse_args()
    if (args.prefix is None) != (args.sha256 is None):
        ap.error("a marker requires both --prefix and --sha256")
    events, phases = source(args.replay, args.fixture)
    if args.prefix is not None:
        check_prefix(events, args.prefix, args.sha256)
    for n in ms.TURN_PREFIXES:
        batch = b"".join(ms.enc(x) for x in phases[2][1][:n])
        digest = sha256(batch).hexdigest()
        check_prefix(events, n, digest)
        print("prefix", n, "last replay row", 84 + n, "framed bytes", len(batch), digest)
    print("one-based origins, 0=added", ORIGIN)
    print("omitted occurrences", SKIP)
    print("omitted with no equal kept event", ABSENT)
    print("equal replay event groups", groups(events))
    print("equal fixture event groups", groups(x for _, p in phases for x in p))
    print("offline first phase: 42 changes in separator whitespace only")
    print("PASS 104 replay rows, 69 exact event objects, 1 insertion, 35 omissions")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, EOFError, KeyError, TypeError) as error:
        print(
            "FAIL", str(error) if type(error) is ValueError else type(error).__name__, file=sys.stderr
        )
        sys.exit(2)
