extends SceneTree
## Negative controls and a separate debug-only sequence of local campaign starts.

class CampaignStub extends Node:
	var level := -1
	var calls := 0

	func live_start_campaign(value: int) -> bool:
		level = value
		calls = 0
		return level != 1

	func live_state_snapshot() -> Dictionary:
		calls += 1
		if level == 2 or calls == 1:
			return {"game_state": "Setup", "entities": [1], "tick": calls}
		if level == 3 or calls == 2:
			return {"game_state": "WaitingForFunctions", "entities": [], "tick": calls}
		return {"game_state": "WaitingForFunctions", "entities": [1], "tick": calls}

func _initialize() -> void:
	match Array(OS.get_cmdline_user_args()):
		["--controls"]:
			_controls.call_deferred()
		["--selftest"]:
			_live.call_deferred()
		_:
			printerr("Pass --controls or --selftest after --")
			quit(2)

func _controls() -> void:
	var suite := preload("res://tools/selftest.gd").new()
	var stub := CampaignStub.new()
	root.add_child(suite)
	root.add_child(stub)
	for level in 5:
		var before := Time.get_ticks_msec()
		var ready := await suite._start_campaign_and_wait(null if level == 0 else stub, level)
		var elapsed := Time.get_ticks_msec() - before
		if ready != (level == 4) or (level != 0 and stub.level != level):
			quit(1)
			return
		if (level < 2 and stub.calls != 0) or (level == 4 and stub.calls != 3):
			quit(1)
			return
		if level in [2, 3] and (elapsed < 3000 or stub.calls == 0):
			quit(1)
			return
		print("CAMPAIGN_RESULT level=%d polls=%d" % [level, stub.calls])
	quit(0)

func _live() -> void:
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	var main := preload("res://scenes/main.tscn").instantiate()
	if not main.has_method("live_start_campaign"):
		printerr("The local campaign test requires a debug library")
		quit(2)
		return
	root.add_child(main)
	var suite := preload("res://tools/selftest.gd").new()
	root.add_child(suite)
	await suite._frames(3)
	var plane := main.find_child("PlayScreen", true, false).find_child("GraphwarPlane", true, false)
	var ok := true
	for turn in 20:
		var level := 0 if turn % 2 == 0 else 10
		var start := Time.get_ticks_msec()
		var ready := await suite._start_campaign_and_wait(main, level)
		var elapsed := Time.get_ticks_msec() - start
		await suite._frames(3)
		var occupied := int(plane.call("occupied_pixels"))
		print("CAMPAIGN_START level=%d ready=%d ms=%d occupied=%d" % [level, int(ready), elapsed, occupied])
		if not ready or (occupied > 0) != (level == 10):
			ok = false
			break
	main.call("live_disconnect")
	main.call("lan_stop")
	main.call("stop_broker")
	main.call("audio_stop_all")
	suite.queue_free()
	main.queue_free()
	# Let the mixer release the last batch of campaign sounds.
	await create_timer(0.2).timeout
	await process_frame
	await process_frame
	quit(0 if ok else 1)
