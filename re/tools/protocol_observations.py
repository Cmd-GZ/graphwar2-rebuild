#!/usr/bin/env python3
"""Verify the observation source of every tag in the protocol catalogue.

A saved replay provides an occurrence, not a packet capture. The older match
sample also contains two discovery announcements outside the event enum.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from removal_replays import ROOT, attrib, read

FIX = ROOT / "fixtures"
DOC = ROOT / "docs/07-protocol.md"
OBSERVED = "逐位 + 观测"
MATCH = OBSERVED + "（旧抓包）"
SAVED = OBSERVED + "（仅回放）"
ABSENT = "逐位（样本未见）"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def rows(name):
    with (FIX / (name + ".jsonl")).open(encoding="utf8") as f:
        for line in f:
            yield json.loads(line)


def observations(snapshot):
    guard = json.loads((FIX / "guardrails.json").read_text())
    require(not attrib.check_corpus(guard, snapshot), "Unexpected replay corpus")
    names = {}
    for row in rows("event_layout_truth"):
        (name,) = json.loads(row["event"])
        require(row["tag"] not in names and name not in names.values(), "duplicate event")
        names[row["tag"]] = name
    require(names.keys() == set(range(74)), "bad layout tag range")
    live = Counter()
    frames = rows("protocol_live_frames")
    meta = next(frames)
    for r in frames:
        (name,) = json.loads(bytes.fromhex(r["hex"]))
        require(name == r["event"] == names[r["tag"]], f"wrong live tag for {name}")
        live[name] += 1
    require(len(live) == 56 and live.total() == meta["frames_deduped"] == 1717, "live corpus")
    replays = Counter(
        name for path in snapshot.iterdir() if path.name.isdigit() for _, name, _ in read(path)
    )
    require(len(replays) == 32 and replays.total() == 103183, "replay corpus")
    old = Counter()
    additions = {}
    lan = []
    for i, row in enumerate(rows("protocol_match"), 1):
        if "room_name" in row:
            lan.append(i)
            continue
        (name,) = row
        old[name] += 1
        if name not in live and name not in replays:
            additions[i] = name
    require(lan == [81, 82] and old.total() == 84, "match event and announcement counts")
    require(
        additions == {16: "TimeModeChangeRequest", 17: "TurnModeChangeRequest", 83: "VersionInfo"},
        additions,
    )
    only_saved = {name: n for name, n in replays.items() if name not in live and name not in old}
    require(only_saved == {"TargetInfo": 254, "TurnLimitInfo": 21}, only_saved)
    require(not ((live.keys() | replays.keys() | old.keys()) - set(names.values())), "unknown event")
    labels = {}
    for tag, name in names.items():
        source = (
            OBSERVED if name in live else MATCH if name in old else SAVED if name in replays else ABSENT
        )
        labels[tag] = (name, source)
    return labels


def verify(doc, expected):
    table = doc.split("\n## 2. ", 1)[1].split("\n## 3. ", 1)[0]
    actual = {}
    for line in table.splitlines():
        if m := re.match(r"^\| (\d+) \| `(\w+)` \|", line):
            tag, name = int(m[1]), m[2]
            require(tag not in actual, f"duplicate tag {tag}")
            actual[tag] = (name, line.rstrip("| ").rsplit("|", 1)[1].strip())
    require(actual.keys() == expected.keys(), "catalogue tag range")
    for tag, pair in expected.items():
        require(actual[tag] == pair, (tag, actual[tag], pair))
    missing = [(name, str(tag)) for tag, (name, source) in sorted(actual.items()) if source == ABSENT]
    (line,) = [s for s in doc.splitlines() if s.startswith("- **三份样本均未见的 ")]
    require(line.startswith(f"- **三份样本均未见的 {len(missing)} 种事件**"), "missing event count")
    require(re.findall(r"`(\w+)`\((\d+)\)", line) == missing, "missing events in §7")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--snapshot", type=Path, required=True)
    expected = observations(p.parse_args().snapshot)
    verify(DOC.read_text(), expected)
    print("74 tags", dict(Counter(v for _, v in expected.values())))


if __name__ == "__main__":
    main()
