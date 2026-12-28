#!/usr/bin/env python3
"""Read one synthetic replay row repeatedly before Godot advances to the next frame."""

import argparse
import gzip
import json
import re
import struct
import subprocess
import zlib
from copy import deepcopy
from pathlib import Path

from godot_pair import isolated_home, pair
from replay_control_oracle import event, named, packed
from replay_rows_scene import command
from replay_start_scene import LINUX, REPLAY_READY, screens, trace_selection, write_replay

SCENE = REPLAY_READY + r'''
    var before = snapshot()
    for key in before:
        if key != "master_mute":
            var page = main.find_child(key, true, false)
            page.visibility_changed.connect(note_visibility.bind(page))
    var label = box.get_child(0).find_child("GameName", true, false)
    var labels = [label.text]
    var path = "user://replays/1767225600"
    for name in OS.get_environment("GW2_ACTIONS").split(","):
        if name == "gone":
            if DirAccess.remove_absolute(path) != OK or FileAccess.file_exists(path):
                quit(6)
                return
        elif name != "base":
            var source = OS.get_environment("GW2_SRC")+"/"+name
            if DirAccess.copy_absolute(source, path) != OK:
                quit(7)
                return
            var digest = FileAccess.get_sha256(path)
            if digest.is_empty() or digest != FileAccess.get_sha256(source):
                quit(8)
                return
        button.emit_signal("pressed")
        labels.append(label.text)
    var pages = [snapshot()]
    for i in 9:
        await process_frame
        pages.append(snapshot())
    print("CLICK ", JSON.stringify([labels, before, pages, changes]))
    quit()
'''

# Read the actual Vec<EventInfo> passed to the backend, before its first step.
TRACE = r'''
const base = Process.getModuleByName(library).base;
let calls = null;
Interceptor.attach(base.add(symbols.frame), {
    onEnter() { calls = []; },
    onLeave() {
        if (calls.some(item => Array.isArray(item))) send(calls);
        calls = null;
    }
});
Interceptor.attach(base.add(symbols.start), {
    onEnter(args) {
        if (!calls) throw Error("start outside root frame");
        const v = args[1], n = v.add(16).readU64().toNumber();
        if (n > 2 || n > v.readU64().toNumber()) throw Error("unexpected event count");
        const rows = [];
        for (let i = 0; i < n; ++i) {
            const p = v.add(8).readPointer().add(i * 80);
            const tag = p.readU64().toString(16), tick = p.add(72).readU32();
            if (tag === "800000000000001d") {
                const len = p.add(24).readU64().toNumber();
                if (len > 16) throw Error("unexpected title length");
                rows.push(["name", p.add(16).readPointer().readUtf8String(len), tick]);
            } else if (tag === "800000000000001e") {
                rows.push(["state", p.add(8).readU8(), tick]);
            } else throw Error("unexpected event " + tag);
        }
        calls.push(["start", rows]);
    }
});
for (const op of ["step", "enable", "play"]) {
    Interceptor.attach(base.add(symbols[op]), {
        onEnter() { if (calls) calls.push(op); }
    });
}
'''

# The file displayed as "test" is the only one in the replay directory.
# The second column is the expected visible state after all clicks.
CASES = [
    ("base", 5),
    ("gone", 0),
    ("empty", 0),
    ("title", 0),
    ("base,gone", 0),
    ("gone,play", 5),
    ("lobby,play", 5),
    ("play,lobby", 0),
    ("end,play", 5),
    ("play,end", 6),
    ("play,gone,play", 5),
    ("gone,lobby,end", 6),
]
EVENTS = {
    "base": [["name", "test", 10], ["state", 5, 11]],
    "gone": [],
    "empty": [],
    "title": [["name", "only", 1]],
    "lobby": [["name", "lobby", 20], ["state", 0, 21]],
    "play": [["name", "play", 20], ["state", 5, 21]],
    "end": [["name", "end", 20], ["state", 6, 21]],
}


def assets(work):
    (work / "empty").write_bytes(packed([]))
    (work / "title").write_bytes(packed([named("only")]))
    for name, state in [("lobby", "Connecting"), ("play", "ExecutingResults"), ("end", "EndingGame")]:
        records = [event("GameName", "game_name", name, 20), event("GameState", "game_state", state, 21)]
        (work / name).write_bytes(packed(records))


READ_CAP = 10_000_000


def stored_member(size, tail):
    """Place the last trailer byte exactly at size, with both events in the last block."""
    # A stored deflate block consumes five bytes in addition to its data.
    capacity = 65535
    blocks = (size - 18 + capacity + 4) // (capacity + 5)
    n = size - 18 - blocks * 5
    assert len(tail) + 2 <= n and n - (blocks - 1) * capacity >= len(tail)
    plain = b"!" + b"x" * (n - len(tail) - 2) + b"\n" + tail
    out = bytearray.fromhex("1f8b 0800 00000000 00ff")
    for pos in range(0, n, capacity):
        chunk = plain[pos:pos + capacity]
        out.extend(struct.pack("<BHH", pos + len(chunk) == n, len(chunk), 65535 - len(chunk)))
        out.extend(chunk)
    out.extend(struct.pack("<II", zlib.crc32(plain), n))
    assert len(out) == size and gzip.decompress(out) == plain
    return bytes(out)


def read_limits(work):
    """Vary the source bytes independently from the expected backend vectors."""
    play = (work / "play").read_bytes()
    ending = (work / "end").read_bytes()
    plain = gzip.decompress(play)
    short = stored_member(READ_CAP - 1, plain)
    exact = stored_member(READ_CAP, plain)
    long = stored_member(READ_CAP + 1, plain)
    expanded = b"!" + b"x" * (READ_CAP - 2) + b"\n" + plain
    small = gzip.compress(expanded, mtime=0)
    assert len(small) < READ_CAP and gzip.decompress(small)[READ_CAP:] == plain
    # The decoder may have received both event lines before the damaged trailer.
    corrupt = exact[:-8] + bytes([exact[-8] ^ 1]) + exact[-7:]
    cases = []
    events = {}

    def add(name, data, valid):
        path = work / name
        path.write_bytes(data)
        assert path.stat().st_size == len(data) and name not in events
        cases.append((name, 5 if valid else 0))
        events[name] = EVENTS["play"] if valid else []

    add("short", short, True)
    add("exact", exact, True)
    add("long", long, False)
    add("incomplete", long[:READ_CAP], False)
    add("extra", exact + b"!", True)
    add("second", short + ending, True)
    add("concat", play + ending, True)
    add("first_empty", (work / "empty").read_bytes() + play, False)
    add("expanded", small, True)
    add("crc", corrupt, False)
    add("invalid_text", gzip.compress(plain + b"\xff\n", mtime=0), False)
    add("bad_line", gzip.compress(plain.replace(b"\n", b"\n!\n", 1), mtime=0), True)
    return cases, events

def target(client):
    path = client / "libgw2_rebuild.so"
    with path.open("rb") as stream:
        header = stream.read(20)
    if not (header.startswith(b"\x7fELF\x02\x01") and header[16:20] == b"\x03\x00\x3e\x00"):
        raise ValueError(f"expected a Linux x86-64 player or development library: {path}")
    rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()
    symbols = {}
    for key, suffix in [
        ("frame", r"GraphwarRootNode as .*::INode>::process"),
        ("start", r"GraphwarBackend>?::start_client_to_replay(?:::<<.*::graphwar_root_node::.*>)?"),
        ("step", r"GraphwarReplayPlayer>?::go_to_next_checkpoint"),
        ("enable", r"GraphwarPlayScreenControl>?::enable_replay_buttons"),
        ("play", r"GraphwarPlayScreenControl>?::process"),
    ]:
        pattern = re.compile(r"^[0-9a-f]+ [tT] <?gw2_rebuild::\w+::" + suffix + "$")
        matches = [int(line.split()[0], 16) for line in rows if pattern.match(line)]
        if len(matches) != 1:
            raise ValueError(f"{path}: expected one {key} symbol, got {len(matches)}")
        symbols[key] = matches[0]
    if len(set(symbols.values())) != len(symbols):
        raise ValueError(f"{path}: shared replay symbol addresses")
    return dict(library=path.name, symbols=symbols)


def observe(home, program, script, source, actions):
    go = home / "go"
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_ACTIONS=actions, GW2_SRC=str(home.parent))
    env["GW2_REPLAY"] = str(write_replay(home, ["ExecutingResults"]))
    trace, log, status = trace_selection(home, command(program, script), env, go, source)
    if status or "ERROR:" in log or "panicked at" in log:
        raise RuntimeError(f"{home.name}: {log[-1400:]}")
    (data,) = [json.loads(line[6:]) for line in log.splitlines() if line.startswith("CLICK ")]
    (message,) = trace
    if message["type"] != "send":
        raise RuntimeError(message)
    return data, message["payload"]


def checked(sample, actions, opening, events):
    (labels, *pages), calls = sample
    steps = actions.split(",")
    assert labels == ["test"] * (len(steps) + 1), (actions, labels)
    expected = []
    for step in steps:
        expected.extend([["start", events[step]], "step", "enable"])
    expected.append("play")
    assert calls == expected, (actions, calls)
    return labels, calls, screens(pages, opening)


def rejected_mutations(sample, actions, opening, events):
    """Each check changes a fresh copy of the original recording."""
    def reject(edit):
        changed = deepcopy(sample)
        edit(*changed)
        try:
            checked(changed, actions, opening, events)
        except AssertionError:
            return 1
        raise AssertionError(f"accepted a changed selection for {actions}")

    count = reject(lambda data, _: data[0].pop())
    count += reject(lambda data, _: data[1].update(PlayScreen=True))
    count += reject(lambda data, _: data[2][0].update(ReplayLobby=False))
    count += reject(lambda data, _: data[2][-1].update(EndGamePopUp=True))
    count += reject(lambda data, _: data[3].append(["PlayScreen", True]))
    count += reject(lambda _, calls: calls.pop())
    for i in range(0, len(sample[1]) - 1, 3):
        for index in range(i, i + 3):
            count += reject(lambda _, calls, n=index: calls.pop(n))
        if sample[1][i][1]:
            count += reject(lambda _, calls, n=i: calls[n][1][0].pop())
        else:
            count += reject(lambda _, calls, n=i: calls[n][1].extend(EVENTS["base"]))
    if "," in actions:
        def flip(_, calls):
            calls[:6] = calls[3:6] + calls[:3]

        def skip_first(_, calls):
            del calls[:3]

        count += reject(flip)
        count += reject(skip_first)
    return count


def run(work, program, source, role, cases, events, negative=False):
    script = work / "click.gd"
    script.write_text(SCENE)
    trace = "const {library,symbols} = " + json.dumps(source) + ";\n" + TRACE
    result = {}
    rejected = 0
    for actions, opening in cases:
        sample = observe(work / f"{role}-{actions}", program, script, trace, actions)
        result[actions] = checked(sample, actions, opening, events)
        if negative:
            rejected += rejected_mutations(sample, actions, opening, events)
        print(role, actions, len(sample[1]), "calls, opening state", opening, flush=True)
    if negative:
        print("rejected", rejected, "changed recordings")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", required=True, type=Path, action="append")
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true", help="also reject mutations of the original trace")
    parser.add_argument("--read-limits", action="store_true", help="check the file size and gzip boundaries")
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    clients = [path.resolve(strict=True) for path in args.client]
    if len(set(clients)) != len(clients):
        parser.error("duplicate client directory")
    targets = [target(path) for path in clients]
    expected = None
    for client, spec in zip(clients, targets, strict=True):
        with pair(client) as (work, original, rebuilt):
            assets(work)
            cases, events = read_limits(work) if args.read_limits else (CASES, EVENTS)
            if expected is None:
                expected = run(work, original, LINUX, "original", cases, events, args.negative)
            actual = run(work, rebuilt, spec, "rebuilt", cases, events)
            assert actual == expected, client
            print(client, len(actual), "replay selections matched")
    print("matched", len(clients), "clients")


if __name__ == "__main__":
    main()
