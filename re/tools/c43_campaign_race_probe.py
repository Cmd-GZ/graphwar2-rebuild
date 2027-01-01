#!/usr/bin/env python3
"""Check C-43 source landmarks and reproduce one controlled selftest timeout.

--live requires a staged Linux dev client and a loopback-only network namespace.
Run seeded 0 -> 10 transitions, then stall the main thread for one frame.
This does not profile ObstacleDrawer, prove a historical cause or test the
original game. occupied_pixels reads the client mask, not the uploaded texture.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
from statistics import median
import subprocess
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
GODOT_DEFAULT = REPO_ROOT / ".reference/godot/Godot_v4.7.2-stable_linux.x86_64"
TIMEOUT_MS = 3000
STALL_MS = 3050
MASK_PIXELS = 51855  # Observed level 10 with the dev client's --selftest seed.

FAIL_RE = re.compile(
    r"@@SELFTEST_CAMPAIGN_FAILURE level=(\d+) reason=(\w+) "
    r"request_ms=(\d+) wait_ms=(\d+) polls=(\d+) state=(\w+) entities=(-?\d+) tick=(-?\d+)",
    re.ASCII,
)


def _require(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _ordered(body, *parts):
    start = 0
    for part in parts:
        pos = body.find(part, start)
        _require(pos >= 0, f"missing or out of order: {part}")
        start = pos + len(part)
    return body[start:]


def audit_source_pipeline(repo_root=REPO_ROOT):
    """Check scoped source landmarks. These are not execution or timing evidence."""
    def read(rel):
        return (repo_root / rel).read_text(encoding="utf-8")

    def rust(source, name):
        # These methods all have an indented header and a matching closing brace.
        src = re.sub(r"//[^\n]*|/\*.*?\*/", "", source, flags=re.S)
        found = re.findall(rf"^    (?:pub(?:\(crate\))? )?fn {name}\b.*?^    \}}$", src, re.M | re.S)
        _require(len(found) == 1, f"expected one method: {name}")
        return " ".join(found[0].split())

    diag = read("re/scaffold/graphwar_root_node_diagnostics.rs")
    root = read("src/graphwar_root_node.rs")
    server = read("src/graphwar_game_server.rs")
    level = read("src/graphwar_level_manager.rs")
    _ordered(rust(diag, "live_start_campaign"), 'Some(format!("level_{clamped}"))',
             'self.dispatch_command_collecting_actions("start_level");', "self.backend.borrow().has_client()")
    _ordered(rust(diag, "dispatch_command_collecting_actions"), "self.process_button_pressed(cmd);")
    _ordered(rust(root, "start_local_server"), "GraphwarRootNode::start_campaign_server(")
    _ordered(rust(diag, "start_campaign_server"), "Self::diagnostic_campaign_seed(level_idx)",
             "seed: Some(seed)", "backend.start_server_with_config(port, config);")
    _ordered(rust(diag, "diagnostic_campaign_seed"), 's == "--selftest"', "deterministic.then(")
    _ordered(rust(root, "start_selected_level"), "self.start_local_server(", "self.start_local_client();",
             "self.backend.borrow_mut().setup_level(", "self.selected_level.as_deref().unwrap()")
    _ordered(rust(read("src/graphwar_backend.rs"), "setup_level"),
             "client.wait_for_players::<std::net::TcpStream>(process, std::thread::sleep);",
             "server.setup_level(level);")
    _ordered(rust(server, "setup_level"), "if let Some(tx) = &self.to_server", "tx.send(name.into());")
    next_poll = _ordered(rust(server, "run"), "if tick_handler.borrow_mut().should_tick() {",
             "tick_handler.borrow_mut().tick();", "self.dispatch_tick::<L>(", "} else {",
             "self.process_commands::<L>(&inbound,")
    before_shutdown, shutdown, _ = next_poll.partition("room_log!(SERVER_STOP_LOG_MSG")
    _require(shutdown, "server shutdown boundary changed")
    commands = rust(server, "process_commands")
    _ordered(commands, "inbound.try_recv()", "starts_with(SERVER_LEVEL_PREFIX)",
             "GraphwarLevelManager::setup_level(&command, id,")
    _ordered(rust(server, "dispatch_tick"), "self.event_handler.process_events();", "if !periodic")
    _ordered(rust(level, "setup_level"), '"level_10" => Self::setup_level_10(')
    tail = _ordered(rust(level, "setup_level_10"), "event_handler.process_events();",
                    "GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);",
                    "generator.generate_level_custom(terrain, accept);")
    _ordered(tail, "state_manager.borrow_mut().start_game();", "STARTED")
    _require(not re.search(r"process_events\s*\(", tail + commands + before_shutdown),
             "unexpected direct level flush")
    _ordered(rust(read("src/graphwar_game_state_manager.rs"), "start_game"),
             "self.set_state(GameState::WaitingForFunctions);")
    _ordered(rust(read("src/graphwar_plane.rs"), "process"), "for rect in &self.partial_updates",
             "self.obstacle_drawer.update(parent.clone(), client, rect, flip);")
    _ordered(rust(read("src/obstacle_drawer.rs"), "update"), "if self.texture.is_some()",
             "update_alpha(&mask.cells, &mut self.pixels, rect);", "texture.update(&image);",
             "} else {", "for cell in mask {", "self.pixels.push(alpha_of(cell));")

    _ordered(rust(read("re/scaffold/plane_probes.rs"), "occupied_pixels"), "self.obstacle_manager()",
             ".cells", ".filter(|&&c| c != EMPTY)", ".count()")

    script = read("client/tools/selftest.gd")

    def gd(name, *, preserve_indent=False):
        bodies = re.findall(rf"^func {name}\([^\n]*\n((?:\t[^\n]*\n|\n)*)", script, re.M)
        _require(len(bodies) == 1, f"expected one function: {name}")
        code = re.sub(r"#[^\n]*", "", bodies[0]).rstrip()
        return code if preserve_indent else " ".join(code.split())

    _require(gd("_frames", preserve_indent=True) == "\tfor i in n:\n\t\tawait get_tree().process_frame",
             "frame helper changed")
    _require(gd("_wait_until_ms", preserve_indent=True) == (
        "\tvar deadline := Time.get_ticks_msec() + timeout_ms\n"
        "\twhile Time.get_ticks_msec() < deadline:\n"
        "\t\tif bool(pred.call()):\n\t\t\treturn true\n\t\tawait _frames(1)\n\treturn bool(pred.call())"
    ), "wait loop or final poll changed")
    _ordered(gd("_start_campaign_and_wait"), 'native_root.call("live_start_campaign", level)',
             "var requested := Time.get_ticks_msec()", "if accepted: var ready := await _wait_until_ms(func():",
             'native_root.call("live_state_snapshot")', "last.polls += 1",
             'last.state = state.get("game_state", "inactive")',
             'last.entities = Array(state.get("entities", [])).size()', 'last.tick = state.get("tick", -1)',
             f'return last.state == "WaitingForFunctions" and last.entities > 0, {TIMEOUT_MS}) if ready: return true',
             'print("@@SELFTEST_CAMPAIGN_FAILURE', "requested - started, Time.get_ticks_msec() - requested,",
             "last.polls, last.state, last.entities, last.tick]) return false")
    _require(re.search(r'_expect\(await _start_campaign_and_wait\(native_root, 10\), "[^"]*"\) '
                       r'await _frames\(3\) _expect\(plane.call\("occupied_pixels"\) > 0,',
                       gd("_test_fire_fx")), "level-10 post-check changed")
    return {"selftest_timeout_ms": TIMEOUT_MS, "post_wait_frames": 3, "final_poll": True}


def _markers(stdout):
    _require(type(stdout) is str, "expected Godot output")
    _require(not re.search(r"ERROR:|panicked at|SIGSEGV", stdout), "engine or script error in log")
    return [line for line in stdout.splitlines() if "C43_" in line or "@@SELFTEST_CAMPAIGN" in line]


def _unique_dict(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate sample field")
    return result


def _sample(line, run, index, level, *, stalled=False):
    prefix = "C43_AFTER3 " if stalled else "C43_SAMPLE "
    _require(line.startswith(prefix), f"expected {prefix}at transition {index}, level {level}")
    try:
        row = json.loads(line[len(prefix):], object_pairs_hook=_unique_dict)
    except ValueError as exc:
        raise AssertionError("malformed sample") from exc
    _check_sample(row, run, index, level, stalled=stalled)
    return row


def _check_sample(row, run, index, level, *, stalled=False):
    _require(type(row) is dict, "expected a sample object")
    _require(type(run) is str and bool(run), "missing run identifier")
    ints = {"index", "level", "request_ms", "wait_ms", "polls", "entities", "tick", "occ", "ents",
            "after_tick", "frames3_ms", "frames", "wait_frames", "stall_ms", "elapsed_ms"}
    _require(row.keys() == ints | {"run", "ok", "state", "after_state"}, "missing or extra sample fields")
    _require(all(type(row[k]) is int and row[k] >= 0 for k in ints), f"invalid counter: {row}")
    _require(row["run"] == run and row["index"] == index and row["level"] == level, "wrong run or order")
    _require(row["elapsed_ms"] >= row["request_ms"] + row["wait_ms"], "inconsistent elapsed time")
    _require(row["ok"] is (not stalled) and row["frames"] == 3, f"readiness or frame count changed: {row}")
    _require(row["polls"] == row["wait_frames"] + 1, f"unexpected polling cadence: {row}")
    _require(row["occ"] == (MASK_PIXELS if level else 0) and row["after_state"] == "WaitingForFunctions"
             and row["ents"] == (3 if level else 2), f"wrong post-check: {row}")
    if not stalled:
        _require(row["state"] == "WaitingForFunctions" and row["entities"] > 0 and row["stall_ms"] == 0,
                 f"unexpected baseline result: {row}")


def parse_failure_and_after3(stdout, run):
    """Require a complete level-0 control and exactly one ordered failure/snapshot pair."""
    markers = _markers(stdout)
    _require(len(markers) == 3, "expected exactly three stall-run markers")
    _sample(markers[0], run, 0, 0)
    fm = FAIL_RE.fullmatch(markers[1])
    _require(fm is not None, "expected one complete campaign failure")
    fail = {
        "level": int(fm.group(1)), "reason": fm.group(2),
        "request_ms": int(fm.group(3)), "wait_ms": int(fm.group(4)),
        "polls": int(fm.group(5)), "state": fm.group(6),
        "entities": int(fm.group(7)), "tick": int(fm.group(8)),
    }
    after3 = _sample(markers[2], run, 0, 10, stalled=True)
    return fail, after3


def verify_reproduced_c43(fail, after3):
    """Compare the selftest's failure print with the observer of those same calls."""
    _check_sample(after3, after3.get("run"), 0, 10, stalled=True)
    for field in ("level", "request_ms", "wait_ms", "polls", "entities", "tick"):
        _require(type(fail[field]) is int and fail[field] >= 0, f"bad failure counter: {field}")
    _require(fail["level"] == 10 and fail["reason"] == "timeout", f"wrong failure header: {fail}")
    _require(fail["state"] == "Setup" and fail["entities"] == 0 and fail["polls"] == 2,
             f"unexpected timeout snapshot: {fail}")
    _require(all(fail[k] == after3[k] for k in ("level", "state", "entities", "tick", "polls")),
             "failure does not match last actual poll")
    # The observer times the nested native request and stops waiting after the failure print.
    _require(fail["request_ms"] + fail["wait_ms"] <= after3["elapsed_ms"] and
             fail["request_ms"] >= after3["request_ms"] and fail["wait_ms"] >= TIMEOUT_MS and
             STALL_MS <= after3["stall_ms"] <= fail["wait_ms"] <= after3["wait_ms"],
             f"stall not measured inside the wait: {fail}, {after3}")
    _require(after3["after_tick"] > fail["tick"], "no tick advance during recovery")
    return True


def verify_baseline(stdout, expected_n, run):
    _require(type(expected_n) is int and expected_n > 0, "baseline count must be positive")
    markers = _markers(stdout)
    _require(len(markers) == 2 * expected_n, "incomplete, mixed or duplicate baseline")
    rows = [_sample(line, run, i // 2, 10 * (i % 2)) for i, line in enumerate(markers)]
    tens = rows[1::2]
    waits = [row["wait_ms"] for row in tens]
    return {
        "elapsed_max_ms": max(row["elapsed_ms"] for row in tens),
        "n": len(tens), "request_max_ms": max(row["request_ms"] for row in tens),
        "wait_p50_ms": median(waits), "wait_max_ms": max(waits), "occ": tens[-1]["occ"],
        # A successful final poll at or beyond the deadline is legal in _wait_until_ms.
        "wait_ge_deadline": sum(ms >= TIMEOUT_MS for ms in waits),
    }


LIVE_GD = r'''extends SceneTree

# Forward the suite's requests and polls, retaining the exact last result.
# This child processes after the scene, once the initiating call has yielded.
class Observer extends Node:
	var main: Node
	var request_ms: int = 0
	var requested: int = 0
	var last: Dictionary = {}
	var polls: int = 0
	var delay_ms: int = 0
	var stall_ms: int = 0

	func live_start_campaign(level: int) -> bool:
		polls = 0
		last = {}
		stall_ms = 0
		var started: int = Time.get_ticks_msec()
		var accepted: bool = bool(main.call("live_start_campaign", level))
		requested = Time.get_ticks_msec()
		request_ms = requested - started
		return accepted

	func live_state_snapshot() -> Dictionary:
		last = main.call("live_state_snapshot")
		polls += 1
		return last

	func _process(_delta: float) -> void:
		if delay_ms > 0:
			var started: int = Time.get_ticks_msec()
			OS.delay_msec(delay_ms)
			stall_ms = Time.get_ticks_msec() - started
			delay_ms = 0

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	var main := preload("res://scenes/main.tscn").instantiate()
	if not main.has_method("live_start_campaign") or not main.has_method("live_state_snapshot"):
		printerr("C-43 requires the development client")
		quit(2)
		return
	root.add_child(main)
	var observer := Observer.new()
	observer.main = main
	root.add_child(observer)
	var suite := preload("res://tools/selftest.gd").new()
	root.add_child(suite)
	await suite._frames(3)
	var plane: Node = main.find_child("PlayScreen", true, false).find_child("GraphwarPlane", true, false)
	var n: int = int(OS.get_environment("GW2_C43_N"))
	var delay: int = int(OS.get_environment("GW2_C43_DELAY"))
	for i in n:
		for level: int in [0, 10]:
			var stall: bool = delay > 0 and level == 10
			observer.delay_ms = delay if stall else 0
			var start_frame: int = Engine.get_process_frames()
			var start_ms: int = Time.get_ticks_msec()
			var ok: bool = await suite._start_campaign_and_wait(observer, level)
			var end_ms: int = Time.get_ticks_msec()
			var end_frame: int = Engine.get_process_frames()
			await suite._frames(3)
			var frames3_ms: int = Time.get_ticks_msec() - end_ms
			var frames: int = Engine.get_process_frames() - end_frame
			var occ: int = int(plane.call("occupied_pixels"))
			var snap: Dictionary = main.call("live_state_snapshot")
			var row: Dictionary = {
				"run": OS.get_environment("GW2_C43_RUN"), "index": i, "level": level, "ok": ok,
				"elapsed_ms": end_ms - start_ms,
				"request_ms": observer.request_ms, "wait_ms": end_ms - observer.requested,
				"polls": observer.polls, "wait_frames": end_frame - start_frame,
				"state": observer.last.game_state, "entities": observer.last.entities.size(),
				"tick": observer.last.tick, "stall_ms": observer.stall_ms,
				"frames": frames, "frames3_ms": frames3_ms, "occ": occ,
				"after_state": snap.game_state, "ents": snap.entities.size(), "after_tick": snap.tick,
			}
			print(("C43_AFTER3 " if stall else "C43_SAMPLE ") + JSON.stringify(row))
	main.call("live_disconnect")
	main.call("lan_stop")
	main.call("stop_broker")
	main.call("audio_stop_all")
	suite.queue_free()
	observer.queue_free()
	main.queue_free()
	await create_timer(0.2).timeout
	await process_frame
	await process_frame
	quit(0)
'''


def run_live(client, godot, baseline_n):
    _require(type(baseline_n) is int and baseline_n > 0, "baseline count must be positive")
    _require({name for _, name in socket.if_nameindex()} == {"lo"},
             "run in a private network namespace with only loopback enabled")
    with tempfile.TemporaryDirectory(prefix="gw2-c43-probe-") as tmp:
        tmp = Path(tmp).resolve()
        client = client.resolve()
        _require((client / "project.godot").is_file() and not tmp.is_relative_to(client),
                 "expected a staged Godot project")
        staged = shutil.copytree(client, tmp / "client")
        suite = "tools/selftest.gd"
        _require((staged / suite).read_bytes() == (REPO_ROOT / "client" / suite).read_bytes(),
                 "staged selftest differs from audited source")
        script = tmp / "c43_live.gd"
        script.write_text(LIVE_GD, encoding="utf-8")

        def launch(name, count, delay, timeout):
            home = tmp / name
            home.mkdir(mode=0o700)
            run = os.urandom(12).hex()
            env = dict(
                os.environ,
                HOME=str(home), XDG_RUNTIME_DIR=str(home), TMPDIR=str(home),
                XDG_DATA_HOME=str(home / "data"), XDG_STATE_HOME=str(home / "state"),
                XDG_CONFIG_HOME=str(home / "config"),
                XDG_CACHE_HOME=str(home / "cache"),
                GW2_BROKER_ADDR="off", GW2_CRASH_REPORTS="off",
                GW2_C43_RUN=run, GW2_C43_N=str(count), GW2_C43_DELAY=str(delay),
            )
            proc = subprocess.run(
                [str(godot), "--headless", "--path", str(staged), "--script", str(script), "--", "--selftest"],
                env=env, cwd=home, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
            )
            _require(proc.returncode == 0, f"{name} exited with {proc.returncode}:\n{proc.stdout[-800:]}")
            for line in _markers(proc.stdout):
                print(line, flush=True)
            return proc.stdout, run

        base_out, base_run = launch("baseline", baseline_n, 0, max(120, 8 * baseline_n))
        base = verify_baseline(base_out, baseline_n, base_run)
        print("C43_BASELINE_OK", json.dumps(base, sort_keys=True), flush=True)
        stall_out, stall_run = launch("stall", 1, STALL_MS, 45)
        fail, after3 = parse_failure_and_after3(stall_out, stall_run)
        verify_reproduced_c43(fail, after3)
        print("C43_STALL_REPRO_OK", json.dumps({"fail": fail, "after3": after3}, sort_keys=True), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--godot", type=Path, default=GODOT_DEFAULT)
    p.add_argument("--client", type=Path)
    p.add_argument("--live", action="store_true")
    p.add_argument("--baseline-n", type=int, default=20)
    args = p.parse_args()
    if args.baseline_n <= 0:
        p.error("--baseline-n must be positive")
    if args.live and not args.client:
        p.error("--client is required for --live")
    summary = audit_source_pipeline(REPO_ROOT)
    print("STATIC_C43_OK", json.dumps(summary, sort_keys=True))
    if args.live:
        run_live(args.client, args.godot.resolve(), args.baseline_n)


if __name__ == "__main__":
    main()
