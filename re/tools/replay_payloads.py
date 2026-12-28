"""Read synthetic position, enum and signed-zero cases through the supplied Linux replay library."""
import argparse
from collections import Counter
import gzip
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import struct

from linux_oracle import _require as check
from replay_reader_oracle import Reader, SNAPSHOT, require_snapshot

FIX = Path(__file__).resolve().parents[1] / "fixtures"
ENUMS = {
    "TeamInfo": ("team", "GraphwarTeam"),
    "GameStateInfo": ("game_state", "GraphwarGameState"),
    "EffectInfo": ("effect_type", "EffectType"),
    "EntityEffectInfo": ("effect_type", "EffectType"),
    "AxisModeInfo": ("axis_mode", "AxisMode"),
    "FunctionModeInfo": ("function_mode", "FunctionMode"),
    "TimeModeInfo": ("time_mode", "TimeMode"),
    "EndOfTurnInfo": ("time_mode", "TimeMode"),
    "TurnModeInfo": ("turn_mode", "TurnMode"),
}


def fixture(name):
    return [json.loads(s) for s in (FIX / name).read_text(encoding="utf-8").splitlines()]


def packed(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def lines(rows):
    return ("\n".join(rows) + "\n").encode()


def compare(group, rows, count):
    """Compare every output byte, including the order and ticks of surviving lines."""
    incoming = lines([s for s, _ in rows])
    keep = [s for _, s in rows if s is not None]
    check((len(rows), len(keep)) == count, (group, len(rows), len(keep)))
    actual, _ = Reader().through("wire", gzip.compress(incoming, mtime=0))
    check(actual.encode() == lines(keep), (group, len(actual)))
    print(group, count, "bytes", len(actual.encode()), sha256(actual.encode()).hexdigest())


def observed(group, cases, count, *, sequence=False):
    rows = []
    for tick, (tag, body, expected) in enumerate(cases, 100):
        event = {tag: body}
        src = [event, tick] if sequence else {"event": event, "tick": tick}
        dst = None if expected is None else packed({"event": {tag: expected}, "tick": tick})
        rows.append((packed(src), dst))
    compare(group, rows, count)


def shapes():
    tagged = {}
    for row in fixture("event_layout_truth.jsonl"):
        ((name, payload),) = json.loads(row["event"]).items()
        tagged[name] = payload
    check(len(tagged) == 74)
    variants = {r["name"]: r["variants"] for r in fixture("enum_codecs.jsonl") if r["kind"] == "enum"}
    check(set(variants) == {kind for _, kind in ENUMS.values()} | {"GraphwarEvent"})
    arrays = [(k, list(b.values()), b) for k, b in tagged.items()]
    observed("array", arrays, (74, 74))
    observed("array in [event,tick]", arrays, (74, 74), sequence=True)
    observed("map in [event,tick]", [(k, b, b) for k, b in tagged.items()], (74, 74), sequence=True)

    alternate = []
    broken = [("TeamInfo", [1, "Team2"], {"entity_id": 1, "team": "Team2"})]
    for tag, (field, kind) in ENUMS.items():
        for val in variants[kind]:
            normalized = dict(tagged[tag], **{field: val})
            obj = dict(tagged[tag], **{field: {val: None}})
            for body in obj, list(obj.values()):
                alternate.append((tag, body, normalized))
        first, second = variants[kind][:2]
        for bad in ({first: False}, {first: []}, {first: {}}, {first: 0}, {}, {first: None, second: None},
                    {first + "X": None}, ["Team2"], {"Team1" if tag != "TeamInfo" else "Setup": None}):
            obj = dict(tagged[tag], **{field: bad})
            for body in obj, list(obj.values()):
                broken.append((tag, body, None))
    for tag, field in [("Subscribe", "subscribed_event_type"), ("FunctionInfo", "function"), ("NameInfo", "name")]:
        obj = dict(tagged[tag], **{field: {"Team1": None}})
        for body in obj, list(obj.values()):
            broken.append((tag, body, None))
    observed("unit", alternate, (76, 76))
    observed("invalid enum and string controls", broken, (169, 1))

    nested = []
    for tag, field in [("ColorInfo", "color"), ("GameInfo", "game_info")]:
        body = tagged[tag]
        inner = body[field]
        values = [inner, list(inner.values())]
        if tag == "GameInfo":
            keys = ("game_state", "axis_mode", "function_mode", "turn_mode", "time_mode")
            wrapped = {k: {v: None} if k in keys else v for k, v in inner.items()}
            values += [wrapped, list(wrapped.values())]
        for item in values:
            obj = dict(body, **{field: item})
            for payload in obj, list(obj.values()):
                nested.append((tag, payload, body))
    observed("nested", nested, (12, 12))


def repeated_rows():
    """Keep both records through load and writeback, including equal timestamps."""
    body = {"owner_id": 519, "function": "x", "corrected_function": None}
    function = {"FunctionInfo": body}
    active = {"FunctionActive": {"owner_id": 519, "active_tick": 169}}
    start = {"GameStateInfo": {"game_state": "CalculatingResults"}}
    point = {"FunctionPoints": {"owner_id": 519, "start_x": 1.0, "start_y": 2.0, "end_x": 3.0}}
    end = {"GameStateInfo": {"game_state": "ExecutingResults"}}
    rows = []
    for a, b, seq in product((False, True), repeat=3):
        wire = {"FunctionInfo": list(body.values())} if seq else function
        for left, right in [(102, 102), (102, 103), (103, 102), (0, 4294967295), (4294967295, 0)]:
            for event, expected, tick, array in [
                (start, start, 101, False),
                (wire, function, left, a),
                (wire, function, right, b),
                (point, point, 104, False),
                ({"FunctionActive": [519, 169]}, active, 105, False),
                (end, end, 106, False),
            ]:
                incoming = [event, tick] if array else {"event": event, "tick": tick}
                rows.append((packed(incoming), packed({"event": expected, "tick": tick})))
    compare("repeated rows", rows, (240, 240))


def envelopes():
    event = '{"TeamInfo":[519,"Team1"]}'
    keep = '{"event":{"TeamInfo":{"entity_id":519,"team":"Team1"}},"tick":%s}'
    obj = '{"event":' + event + ',"tick":%s}'
    seq = "[" + event + ",%s]"
    cases = []
    for template in (obj, seq):
        for t in (0, 4294967295):
            cases.append((template % t, keep % t))
        for bad in ("-0", "-1", "4294967296", "0e0", "1.0", "null", "true"):
            cases.append((template % bad, None))
    cases.append((obj % '2,"tick":4', None))
    cases.append((obj % '3,"extra":true', keep % 3))
    for bad in (f"[{event}]", f"[{event},10,0]", f"[7,{event}]", "[]"):
        cases.append((bad, None))
    compare("envelope", cases, (24, 5))


def zeros():
    rows, codes = [], []
    obj = '{"owner_id":519,"start_x":NUM,"start_y":NUM,"end_x":NUM}'
    envelope = '{"event":{"FunctionPoints":BODY},"tick":12}'
    for spelling in ("-0", "0", "-0.0", "0.0", "-0e0", "0e0"):
        normal = "-0.0" if spelling.startswith("-") else "0.0"
        expected = envelope.replace("BODY", obj).replace("NUM", normal)
        for body in ("[519,NUM,NUM,NUM]", obj):
            rows.append((envelope.replace("BODY", body).replace("NUM", spelling), expected))
            codes.append(1 << 63 if spelling.startswith("-") else 0)
    compare("zeros", rows, (12, 12))
    reader = Reader()
    dest, n = reader.load("wire", gzip.compress(lines([s for s, _ in rows]), mtime=0))
    check(n == len(codes))
    ptr = reader.rq(dest + 8)
    for i, bits in enumerate(codes):
        record = reader.rd(ptr + 80 * i, 76)
        check(struct.unpack("<QQQQI36xI", record) == ((1 << 63) + 37, bits, bits, bits, 519, 12), i)


def frozen():
    require_snapshot(SNAPSHOT)
    seen = Counter()

    def integer(raw):
        if raw == "-0":
            seen["integer -0"] += 1
        return int(raw)

    for path in SNAPSHOT.iterdir():
        if not path.name.isdigit():
            continue
        seen["files"] += 1
        previous = None
        for line in gzip.decompress(path.read_bytes()).splitlines():
            row = json.loads(line, parse_int=integer)
            # Compare the exact recorded bytes, including key order and signed zero.
            # Only this frozen corpus is known to use this envelope spelling.
            event, stamp = line.rsplit(b',"tick":', 1)
            check(event.startswith(b'{"event":{') and stamp == f"{row['tick']}}}".encode())
            if previous is not None and event == previous[0]:
                seen["same tick" if stamp == previous[1] else "different tick"] += 1
            previous = event, stamp
            ((tag, body),) = row["event"].items()
            check(isinstance(body, dict))
            seen["records"] += 1
            if tag in ENUMS:
                check(isinstance(body[ENUMS[tag][0]], str), tag)
                seen["unit strings"] += 1
    check(
        seen == {"files": 401, "records": 103183, "unit strings": 25840,
                 "same tick": 1774, "different tick": 1497},
        seen,
    )
    print("frozen", dict(seen), "no integer -0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--frozen", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O for the original reader")
    shapes()
    envelopes()
    repeated_rows()
    zeros()
    if args.frozen:
        frozen()
    else:
        print("SKIP frozen replay shapes (requires --frozen)")
