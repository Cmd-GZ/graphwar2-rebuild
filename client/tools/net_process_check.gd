extends SceneTree
## Actual server lifecycle, including Windows children created by Python rather than Godot.
## godot --headless --path client --script res://tools/net_process_check.gd

var _checks := 0
var _failures := 0
var _helper: Node

func _initialize() -> void:
	call_deferred("_run")

func expect(condition: bool, message: String) -> void:
	_checks += 1
	if not condition:
		_failures += 1
	print("%s %s" % ["PASS" if condition else "FAIL", message])

func _run() -> void:
	_helper = load("res://tools/selftest.gd").new()
	root.add_child(_helper)
	# Match the full selftest entry's required log-directory preparation.
	_helper.call("_prune_server_logs")
	var binary: String = _helper.call("_find_server_binary")
	expect(not binary.is_empty(), "compiled serve_match is available")
	if binary.is_empty():
		await finish()
		return
	var server: Dictionary = await _helper.call("_spawn_server", binary, 8)
	var pid := int(server.get("pid", 0))
	expect(bool(server.get("ok", false)), "real server bound and wrote its complete LISTEN address")
	expect(pid > 0, "launcher returned the actual server PID")
	if pid > 0:
		print("ENGINE_PROCESS_QUERY ", OS.is_process_running(pid))
		expect(bool(_helper.call("_pid_alive", pid)), "system query detects the running server independently of engine tracking")
		expect(int(server.get("port", 0)) > 0, "OS assigned a real listening port")
		await _helper.call("_kill_server", pid)
		expect(not bool(_helper.call("_pid_alive", pid)), "kill waits for the actual server to exit")
	expect(not bool(_helper.call("_pid_alive", 0)), "invalid PID is not alive")
	await finish()

func finish() -> void:
	_helper.queue_free()
	await process_frame
	print("NET_PROCESS_CHECK %d passed, %d failed" % [_checks - _failures, _failures])
	quit(0 if _failures == 0 else 1)
