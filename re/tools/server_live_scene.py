#!/usr/bin/env python3
"""Check the input path to zero soldiers and player removal in an actual local room.

Use a private loopback-only namespace. Drive the setup UI and then replay
the offline directory messages in separate processes. No public connections.
"""

import argparse
import json
from pathlib import Path
import subprocess

from broker_scene import VERSION, ADDRESS, SCRIPT as BROKER_SCRIPT
from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair
from host_scene import SCRIPT as HOST
from root_ready_scene import SCENE as READY

SETUP = HOST[: HOST.index("    for cmd in [")]
CLICK = READY[READY.index("func click(") : READY.index("func note_click(")]
SCRIPT = (
    SETUP
    + r"""
    for cmd in ["multiplayer", "create_game", "add_bot", "add_bot_2"]:
        var before = snapshot()
        press(cmd)
        await create_timer(0.2).timeout
        for frame in 360:
            if settled(cmd, before, snapshot()):
                break
            await process_frame
        print("NAV ", JSON.stringify([cmd, snapshot()]))
    for target in [1, 0, -1]:
        var name = "RemoveSoldierButton" if target >= 0 else "RemovePlayerButton"
        var b = teams[1].find_child(name, true, false)
        if not b or not b.is_visible_in_tree() or b.disabled:
            push_error("unavailable " + name)
            quit(2)
            return
        var before = status()
        await click(b)
        for frame in 360:
            if status()[1] == target:
                break
            await process_frame
        await process_frame
        print("REMOVE ", JSON.stringify([name, before, status(), actions.back()]))
    press("exit_game_setup")
    await create_timer(0.25).timeout
    await finish_audio(node, active_generators(node))

var actions = []

func status():
    var slots = teams[1].find_children("SkinIcon", "TextureRect", true, false)
    var visible = 0
    for item in slots:
        if item.is_visible_in_tree():
            visible += 1
    return [snapshot(), -1 if slots.is_empty() else visible, slots.size()]

"""
    + CLICK
    + AUDIO_CLEANUP
)


def expect():
    lobby = [["LanLobby"], [[], []]]
    host = [["GameSetup"], [[True], []]]
    bot = [["GameSetup"], [[True], [True]]]
    return [
        ["multiplayer", lobby],
        ["create_game", host],
        ["add_bot", [["GameSetup", "AddBotPopUp"], host[1]]],
        ["add_bot_2", bot],
        ["RemoveSoldierButton", [bot, 2, 5], [bot, 1, 5], "GraphwarButton"],
        ["RemoveSoldierButton", [bot, 1, 5], [bot, 0, 5], "GraphwarButton"],
        ["RemovePlayerButton", [bot, 0, 5], [host, -1, 0], "GraphwarButton"],
    ]


def observe(work, program, name):
    script = work / "remove.gd"
    script.write_text(SCRIPT)
    run = subprocess.run(
        [
            *program,
            "--headless",
            "--resolution",
            "1920x1080",
            "--max-fps",
            "100",
            "--quit-after",
            "2200",
            "--script",
            script,
            "--",
            "--broker-address=127.0.0.1:9",
            "--crash-report-address=127.0.0.1:9",
        ],
        env=isolated_home(work / name),
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=36,
    )
    lines = run.stdout.splitlines()
    if (
        run.returncode
        or lines.count("DONE") != 1
        or any(s in run.stdout for s in ("ERROR:", "panicked at"))
    ):
        raise ValueError(
            f"{name}: incomplete scene or engine failure\n{run.stdout[-1200:]}"
        )
    trace = [
        json.loads(s.split(" ", 1)[1])
        for s in lines
        if s.startswith(("NAV ", "REMOVE "))
    ]
    if trace != expect():
        raise ValueError((name, trace))
    print(name, "local host and bot: 2 -> 1 -> 0 soldiers, then no bot row")


BROKER = BROKER_SCRIPT.read_text()
VIEW = (
    BROKER[: BROKER.index("func directory(")]
    + BROKER[BROKER.index("func room(") : BROKER.index("func observe(")]
    + r"""
func rows():
    var list = main.find_child("GraphwarLanVBox", true, false)
    var snapshot = {}
    for child in list.get_children():
        if not child is HBoxContainer or child.is_queued_for_deletion() or not child.is_visible_in_tree():
            continue
        var label = child.find_child("RoomName", true, false)
        if label == null:
            continue
        var count = child.find_child("PlayerCount", true, false)
        if snapshot.has(label.text):
            push_error("duplicate " + label.text)
        snapshot[label.text] = count.text
    return snapshot

func run():
    var broker = TCPServer.new()
    if broker.listen(41261, "127.0.0.1") != OK:
        quit(5)
        return
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    await create_timer(0.15).timeout
    press("multiplayer")
    await create_timer(0.1).timeout
    press("show_global")
    var peer = await accept(broker)
    var version = await read_until(peer, "}}")
    print("HELLO ", version.hex_encode())
    var series = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("GW2_LABEL_INPUTS")))
    for i in series.size():
        var marker = "Sample " + str(i)
        var bytes = (series[i] as String).hex_decode()
        bytes.append_array(room(marker, "192.0.2.1:9878", 0, false))
        if peer.put_data(bytes) != OK:
            quit(3)
            return
        # Count an unchanged label only once the trailing marker is visible.
        for j in 300:
            await process_frame
            var result = rows()
            if result.has(marker):
                result.erase(marker)
                print("LABEL ", JSON.stringify([i, result]))
                break
            if j == 299:
                quit(4)
                return
    peer.disconnect_from_host()
    broker.stop()
    await create_timer(0.1).timeout
    await finish_audio(main, active_generators(main))

"""
    + AUDIO_CLEANUP
)


def label_inputs():
    packets = []
    expected = []
    path = (
        Path(__file__).resolve().parents[1] / "fixtures/server_live_publication.jsonl"
    )
    cases = path.read_text().splitlines()
    if len(cases) != 16:
        raise ValueError("missing cases")
    for line in cases:
        for step in json.loads(line)["frames"]:
            # Each sequence begins with its own first room. Clear the prior
            # spare before a new sequence. No frame leaves this namespace.
            bodies = []
            if step["tick"] == 1:
                bodies = [
                    '{"GameRemoved":{"game_address":"192.0.2.1:9876"}}',
                    '{"GameRemoved":{"game_address":"192.0.2.1:9877"}}',
                ]
            bodies.extend(
                x.replace("[::1]:", "192.0.2.1:")
                for x in step["wire"]
                if not x.startswith('{"GameHeartbeat"')
            )
            payload = [body.encode() for body in bodies]
            packets.append(
                b"".join(len(b).to_bytes(2, "big") + b for b in payload).hex()
            )
            expected.append([len(expected), step["labels"]])
    if len(expected) != 180:
        raise ValueError("incomplete label sequence")
    return packets, expected


def view(work, program, name):
    inputs, expected = label_inputs()
    script = work / "browse.gd"
    script.write_text(VIEW)
    path = work / "frames.json"
    path.write_text(json.dumps(inputs))
    env = isolated_home(work / (name + "-viewer"))
    env["GW2_LABEL_INPUTS"] = str(path)
    env.pop("GW2_BROKER_ADDR", None)
    run = subprocess.run(
        [
            *program,
            "--headless",
            "--resolution",
            "1920x1080",
            "--max-fps",
            "100",
            "--quit-after",
            "4500",
            "--script",
            script,
            "--",
            "--broker-address=" + ADDRESS,
            "--crash-report-address=127.0.0.1:9",
        ],
        env=env,
        cwd=work,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    lines = run.stdout.splitlines()
    if (
        run.returncode
        or lines.count("DONE") != 1
        or any(s in run.stdout for s in ("ERROR:", "panicked at"))
    ):
        raise ValueError(
            f"{name}: lobby trace incomplete or engine failure\n{run.stdout[-1300:]}"
        )
    hello = [bytes.fromhex(s[6:]) for s in lines if s.startswith("HELLO ")]
    if hello != [VERSION]:
        raise ValueError("version handshake")
    actual = [json.loads(s[6:]) for s in lines if s.startswith("LABEL ")]
    for a, b in zip(actual, expected, strict=True):
        if a != b:
            raise ValueError((name, a, b))
    print(name, len(actual), "Global label sets including unchanged frames")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = cli.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuild):
        observe(work, original, "original")
        observe(work, rebuild, "rebuild")
        view(work, original, "original")
        view(work, rebuild, "rebuild")
