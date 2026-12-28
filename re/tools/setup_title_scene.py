#!/usr/bin/env python3
"""Compare the setup title field, focus and outbound names on private loopback."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair
from remote_output_scene import COMMON, ROOM_SETUP


SCENE = (
    COMMON
    + r"""
var room: LineEdit
var ctrl: Node
var marker: Label
var wire: StreamPeerTCP
var incoming := PackedByteArray()
var timeline := []
var signals := []
var edits := []

func drain():
    wire.poll()
    if wire.get_available_bytes():
        incoming.append_array(wire.get_data(wire.get_available_bytes())[1])
    while incoming.size() >= 2:
        var n = incoming[0] * 256 + incoming[1]
        if incoming.size() < n + 2:
            return
        var raw = incoming.slice(2, 2 + n)
        var event = JSON.parse_string(raw.get_string_from_utf8())
        if "GameNameRequest" in event:
            edits.append(incoming.slice(0, n + 2).hex_encode())
        incoming = incoming.slice(2 + n)

func note(tag):
    drain()
    timeline.append([tag, room.text, room.editable, room.has_focus(), room.is_editing(),
        room.is_visible_in_tree(), edits.size(), signals.size()])

func flush():
    for i in 6:
        await process_frame

func reflect(name, tag, events=[]):
    # A second visible field marks receipt even when the owner keeps a draft.
    send(wire, events + [{"GameNameInfo":{"game_name":name}},
        {"NameInfo":{"entity_id":701,"name":tag}}])
    while marker.text != tag:
        await process_frame
    await flush()
    note(tag)

func key(tag, code, u):
    for down in [true, false]:
        var event := InputEventKey.new()
        event.physical_keycode = code
        event.keycode = code
        event.key_label = code
        event.unicode = u
        event.pressed = down
        root.push_input(event, true)
    await flush()
    note(tag)

func focus():
    room.grab_focus()
    if room.editable and not room.is_editing():
        room.edit()
    room.caret_column = room.text.length()

"""
    + ROOM_SETUP
    + r"""
    room = setup.find_child("RoomNameLineEdit", true, false)
    ctrl = setup.find_child("GraphwarSetupControl", true, false)
    wire = peer
    room.text_changed.connect(func(s): signals.append(["changed",s]))
    room.text_submitted.connect(func(s): signals.append(["submit",s]))
    room.focus_entered.connect(func(): signals.append(["enter",room.text]))
    room.focus_exited.connect(func(): signals.append(["leave",room.text]))
    room.editing_toggled.connect(func(s): signals.append(["toggle",s,room.text]))
    ctrl.visibility_changed.connect(func(): signals.append(["visible",ctrl.visible,room.text]))
    await flush()
    note("start")
    send(peer,[{"NewConnection":{"connection_id":77}},
        {"PlayerInfo":{"player_id":701,"connection_id":77}},
        {"TeamInfo":{"entity_id":701,"team":"Team1"}},
        {"NameInfo":{"entity_id":701,"name":"alpha"}}])
    while not room.editable or setup.find_child("PlayerNameLabel", true, false) == null:
        await process_frame
    marker = setup.find_child("PlayerNameLabel", true, false)
    note("owner")
    focus()
    room.text = "12345678901"
    room.caret_column = 11
    await flush()
    note("assigned")
    await key("twelfth",KEY_UNKNOWN,0x03a9)
    await key("over",KEY_Z,122)
    await reflect("12345678901Ω","echo")
    await key("submit",KEY_ENTER,0)
    room.release_focus()
    await flush()
    note("release")
    focus()
    await key("again", KEY_A,97)
    room.release_focus()
    await flush()
    note("blur")
    ctrl.hide()
    note("hide-now")
    await flush()
    note("hide-later")
    room.text = "held"
    ctrl.show()
    note("show-now")
    await flush()
    note("show-later")
    focus()
    await key("while-owner",KEY_B,98)
    await reflect("visitor", "demoted",[{"PlayerInfo":{"player_id":102,"connection_id":2}}])
    focus()
    await key("blocked",KEY_C,99)
    await reflect("guest", "visitor")
    room.release_focus()
    await reflect("new", "promoted",[{"EntityRemoved":{"entity_id":102}}])
    ctrl.call("force_title_update")
    await flush()
    note("forced")
    print("RESULT ", JSON.stringify([timeline,signals,edits,room.max_length,incoming.size()]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
"""
    + AUDIO_CLEANUP
)


def run(home, program, script):
    env = isolated_home(home)
    cmd = [
        *program,
        "--headless",
        "--disable-crash-handler",
        "--script",
        script,
        "--max-fps",
        "60",
        "--quit-after",
        "600",
        "--",
        "--broker-address=127.0.0.1:9",
        "--logger-port=0",
        "--crash-report-address=127.0.0.1:9",
    ]
    p = subprocess.run(
        cmd,
        env=env,
        cwd=home,
        timeout=24,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    s = p.stdout
    if p.returncode or "ERROR:" in s or "panicked at" in s or "DONE" not in s:
        raise RuntimeError(f"{home.name} status={p.returncode} {s[-2000:]}")
    (obs,) = [
        json.loads(line[7:]) for line in s.splitlines() if line.startswith("RESULT ")
    ]
    return obs


def frame(name):
    event = {"GameNameRequest": {"game_name": name}}
    body = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
    return (len(body).to_bytes(2, "big") + body).hex()


def check(result):
    rows, signals, wire, limit, trailing = result
    assert limit == trailing == 0
    prefix = "12345678901"
    twelfth = prefix + "Ω"
    long = twelfth + "z"
    blurred = long + "a"
    owner = twelfth + "b"
    assert wire == [frame(name) for name in (twelfth, long, blurred, owner)], wire
    assert signals == [
        ["enter", "test"],
        ["toggle", True, "test"],
        ["changed", twelfth],
        ["changed", long],
        ["submit", long],
        ["toggle", False, long],
        ["leave", long],
        ["enter", long],
        ["toggle", True, long],
        ["changed", blurred],
        ["toggle", False, blurred],
        ["leave", blurred],
        ["visible", False, blurred],
        ["visible", True, "held"],
        ["enter", twelfth],
        ["toggle", True, twelfth],
        ["changed", owner],
        ["toggle", False, owner],
        ["leave", "guest"],
    ], signals
    # State flags in scene order: editable, focused, editing, visible.
    visitor = [False, False, False, True]
    passive = [True, False, False, True]
    editing = [True, True, True, True]
    hidden = [True, False, False, False]
    readonly = [False, True, False, True]
    expected = [
        ["start", "test", *visitor, 0, 0],
        ["owner", "test", *passive, 0, 0],
        ["assigned", prefix, *editing, 0, 2],
        ["twelfth", twelfth, *editing, 1, 3],
        ["over", long, *editing, 2, 4],
        ["echo", long, *editing, 2, 4],
        ["submit", long, True, True, False, True, 2, 6],
        ["release", long, *passive, 2, 7],
        ["again", blurred, *editing, 3, 10],
        ["blur", blurred, *passive, 3, 12],
        ["hide-now", blurred, *hidden, 3, 13],
        ["hide-later", twelfth, *hidden, 3, 13],
        ["show-now", "held", *passive, 3, 14],
        ["show-later", twelfth, *passive, 3, 14],
        ["while-owner", owner, *editing, 4, 17],
        ["demoted", "visitor", *readonly, 4, 18],
        ["blocked", "visitor", *readonly, 4, 18],
        ["visitor", "guest", *readonly, 4, 18],
        ["promoted", "guest", *passive, 4, 19],
        ["forced", "new", *passive, 4, 19],
    ]
    for actual, want in zip(rows, expected, strict=True):
        assert actual == want, (actual, want)


def mutations(data):
    """Break one observation at a time in an otherwise intact capture."""
    for section in (0, 1, 2):
        for i, row in enumerate(data[section]):
            changed = deepcopy(data)
            del changed[section][i]
            yield changed
            if section == 2:
                raw = bytes.fromhex(row)
                for j in range(len(raw)):
                    changed = deepcopy(data)
                    copy = bytearray(raw)
                    copy[j] ^= 1
                    changed[section][i] = copy.hex()
                    yield changed
            else:
                for j, value in enumerate(row):
                    changed = deepcopy(data)
                    if isinstance(value, bool):
                        value = not value
                    elif isinstance(value, int):
                        value += 1
                    else:
                        value += "!"
                    changed[section][i][j] = value
                    yield changed
    for i in (3, 4):
        changed = deepcopy(data)
        changed[i] = 1
        yield changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument(
        "--negative",
        action="store_true",
        help="check mutations of the reference capture",
    )
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "titles.gd"
        script.write_text(SCENE)
        reference = run(work / "reference", original, script)
        check(reference)
        player = run(work / "rebuilt", rebuilt, script)
        check(player)
        assert player == reference
    if args.negative:
        rejected = 0
        for changed in mutations(reference):
            try:
                check(changed)
            except (AssertionError, ValueError):
                rejected += 1
            else:
                raise AssertionError(f"accepted mutation {rejected + 1}")
        assert rejected == 459, rejected
        print(f"Rejected {rejected} altered captures")
    print(
        f"Matched {len(player[0])} states, {len(player[1])} signals and "
        f"{len(player[2])} complete GameNameRequest frames"
    )


if __name__ == "__main__":
    main()
