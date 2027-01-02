"""Run the supplied Linux 2.0.60 library and the rebuild in one Godot version."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ref_paths import resolve_reference_dir  # noqa: E402

ROOT = HERE.parent
REPO_ROOT = ROOT.parent
REF_DIR = resolve_reference_dir(REPO_ROOT)
GAME = REF_DIR / 'game'
GODOT = REF_DIR / 'godot/Godot_v4.7.2-stable_linux.x86_64'
FILES = {
    'Graphwar.pck': '24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a',
    'libgraphwarrust.so': '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187',
}


def isolated_home(directory):
    directory.mkdir()
    env = dict(os.environ, HOME=str(directory), GODOT_SILENCE_ROOT_WARNING='1',
               GW2_BROKER_ADDR='off')
    for key in ('DATA', 'CONFIG', 'CACHE'):
        env[f'XDG_{key}_HOME'] = str(directory / key)
    return env


@contextmanager
def pair(client=REPO_ROOT / 'client', *, snapshot_client=False):
    if not __debug__ or {n for _, n in socket.if_nameindex()} != {'lo'}:
        raise SystemExit('Use a private loopback-only network namespace and enable assertions.')
    staging = REPO_ROOT / '.agent-work'
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix='godot-pair-') as location:
        work = Path(location)
        engine = work / 'Graphwar.x86_64'
        shutil.copy(GODOT, engine)
        for filename, digest in FILES.items():
            local = Path(shutil.copy(GAME / filename, work / filename))
            assert sha256(local.read_bytes()).hexdigest() == digest, filename
        if snapshot_client:
            # Read symbols and launch every probe against one deployment.
            if not (client / "project.godot").is_file() or client.resolve() in work.parents:
                raise ValueError(f"Expected a Godot client directory, got {client}")
            client = shutil.copytree(client, work / 'client')
        yield work, [engine, '--main-pack', work / 'Graphwar.pck'], [GODOT, '--path', client.resolve()]


# The UI checks end before the last audio frame has necessarily mixed.
AUDIO_CLEANUP = r'''
func active_generators(container):
    var ids := []
    for player in container.find_children("*", "AudioStreamPlayer", true, false):
        if player.playing and player.stream is AudioStreamGenerator:
            ids.append(player.get_stream_playback().get_instance_id())
    return ids

func finish_audio(container, playing):
    # All UI observations are complete. At high FPS the last pop can still be
    # referenced by AudioStreamPlaybackMP3 after the scene has left the tree.
    var sounds: Array[String] = []
    for path in ["res://sounds/", "res://assets/sounds/"]:
        for name in ["pop", "unpop", "squash", "spark", "explosion"]:
            var file_name = path + name + ".mp3"
            if ResourceLoader.has_cached(file_name):
                sounds.append(file_name)
    if sounds.size() != 5:
        push_error("Expected the five in-game effect streams, got " + str(sounds))
        quit(4)
        return
    container.queue_free()
    var deadline := Time.get_ticks_msec() + 1500
    while not sounds.is_empty() or not playing.is_empty():
        await process_frame
        for i in range(sounds.size() - 1, -1, -1):
            if not ResourceLoader.has_cached(sounds[i]):
                sounds.remove_at(i)
        for i in range(playing.size() - 1, -1, -1):
            if not is_instance_id_valid(playing[i]):
                playing.remove_at(i)
        if (not sounds.is_empty() or not playing.is_empty()) and Time.get_ticks_msec() >= deadline:
            push_error("Live audio after teardown: " + str([sounds, playing.size()]))
            quit(5)
            return
    print("DONE")
    quit()
'''


# Send real input to the topmost control and report both the hit and the signal.
MOUSE_CLICK = r'''func mouse(node):
    var row = {"visible":node.is_visible_in_tree(), "disabled":node.disabled,
        "inside":false, "center_hit":false, "input":[], "pressed":0}
    if not row.visible or row.disabled:
        return row
    var point = (node.get_global_transform_with_canvas() * (node.size * 0.5)).floor() + Vector2(0.5, 0.5)
    row.point = [point.x, point.y]
    row.icon = node.icon != null
    row.inside = node.size.x > 0 and node.size.y > 0 and root.get_visible_rect().has_point(point)
    if not row.inside:
        return row
    var motion = InputEventMouseMotion.new()
    motion.position = point
    motion.global_position = point
    root.push_input(motion, true)
    row.center_hit = root.gui_get_hovered_control() == node
    if not row.center_hit:
        return row
    var seen = func(event):
        if event is InputEventMouseButton:
            row.input.append(event.pressed)
    var count = func(): row.pressed += 1
    node.connect("gui_input", seen)
    node.connect("pressed", count)
    for down in [true, false]:
        var event = InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.button_index = MOUSE_BUTTON_LEFT
        event.pressed = down
        event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
        root.push_input(event, true)
    node.disconnect("gui_input", seen)
    node.disconnect("pressed", count)
    return row

'''
