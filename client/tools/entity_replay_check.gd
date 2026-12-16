extends SceneTree
## Exercise the scene wiring with synthetic replay events. The independent
## render traces live in fixtures/entity_{ring,layout,label,sprite}_truth.jsonl.

var main: Node
var drawer: Control
var failures := 0
var checks := 0


func _initialize() -> void:
	_run.call_deferred()


func check(value: bool, note: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(note)


func replay_text() -> String:
	var lines := PackedStringArray()
	var send := func(tick: int, event: Dictionary):
		lines.append(JSON.stringify({"tick": tick, "event": event}))
	send.call(1, {"GameStateInfo": {"game_state": "Connecting"}})
	send.call(2, {"GameStateInfo": {"game_state": "Setup"}})
	send.call(3, {"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}})
	for id in [107, 111, 119]:
		if id == 119:
			send.call(4, {"TargetInfo": {"target_id": id}})
		else:
			send.call(4, {"NameInfo": {"entity_id": id - 100, "name": "P%d" % id}})
			send.call(4, {"SoldierInfo": {"soldier_id": id, "player_id": id - 100}})
			send.call(4, {"TurnInfo": {"soldier_id": id, "player_id": id - 100}})
		send.call(4, {"TeamInfo": {"entity_id": id, "team": "Team1" if id == 107 else "Team2"}})
		send.call(4, {"LifeInfo": {"entity_id": id, "alive": true}})
		send.call(4, {"PosInfo": {"entity_id": id, "pos_x": float(id - 110), "pos_y": 0.0, "radius": 0.5716666}})
		if id == 119:
			send.call(4, {"SkinGraphicsInfo": {"entity_id": id, "graphics_str": "target"}})
		else:
			send.call(4, {"SkinGraphicsInfo": {"entity_id": id, "graphics_str": "yellow" if id == 107 else "green"}})
			send.call(4, {"FaceGraphicsInfo": {"entity_id": id, "graphics_str": "regular_eyes"}})
			send.call(4, {"HatGraphicsInfo": {"entity_id": id, "graphics_str": "soldier_helmet"}})
	send.call(4, {"GameStateInfo": {"game_state": "WaitingForFunctions"}})
	# A position alone can own layers, with no SoldierInfo, TargetInfo or LifeInfo.
	send.call(24, {"PosInfo": {"entity_id": 421, "pos_x": 9.0, "pos_y": 0.0, "radius": 0.5}})
	send.call(25, {"SkinGraphicsInfo": {"entity_id": 421, "graphics_str": "unknown"}})
	send.call(26, {"SkinGraphicsInfo": {"entity_id": 421, "graphics_str": "yellow"}})
	send.call(27, {"SkinGraphicsInfo": {"entity_id": 421, "graphics_str": "green"}})
	send.call(28, {"EntityRemoved": {"entity_id": 421}})
	send.call(29, {"PosInfo": {"entity_id": 421, "pos_x": 9.0, "pos_y": 0.0, "radius": 0.5}})
	send.call(29, {"SkinGraphicsInfo": {"entity_id": 421, "graphics_str": "green"}})
	send.call(30, {"EntityRemoved": {"entity_id": 421}})
	send.call(100, {"FunctionFire": {"soldier_id": 111}})
	send.call(160, {"LifeInfo": {"entity_id": 119, "alive": false}})
	send.call(170, {"LifeInfo": {"entity_id": 107, "alive": false}})
	send.call(240, {"LifeInfo": {"entity_id": 107, "alive": true}})
	send.call(250, {"EntityRemoved": {"entity_id": 119}})
	send.call(300, {"GameStateInfo": {"game_state": "EndingGame"}})
	return "\n".join(lines) + "\n"


func seek(tick: int) -> void:
	var result := int(main.call("live_replay_seek", tick))
	await process_frame
	await process_frame
	check(result == tick, "seek %d -> %d" % [tick, result])


func check_rings(one_closed: bool) -> void:
	var count := int(drawer.call("last_arc_count"))
	check(count == 6, "two active soldiers should have six arcs, got %d" % count)
	for i in range(count):
		var a: PackedFloat64Array = drawer.call("last_arc", i)
		var width := a[4] - a[3]
		var closed := one_closed and a[0] == 1.0
		check(width >= 2.094 if closed else absf(width - PI / 3.0) < 0.0001,
			"wrong arc width %f at x=%f" % [width, a[0]])


func sprites_by_id() -> Dictionary:
	var found := {}
	for node in drawer.get_children():
		if node is Sprite2D and not node.is_queued_for_deletion():
			found[node.get_instance_id()] = node
	return found


func check_partial_layers() -> void:
	var original := sprites_by_id()
	for tick in [24, 25]:
		await seek(tick)
		check(sprites_by_id() == original, "no layer with absent or unknown graphics at %d" % tick)
	await seek(26)
	var yellow := String(drawer.call("sprite_texture_path", 421, 0))
	check("yellow" in yellow, "new sprite uses the entity's own skin")
	var addition := sprites_by_id()
	for key in original:
		addition.erase(key)
	check(addition.size() == 1, "one layer for position 421")
	if addition.size() != 1:
		return
	var first: int = addition.keys()[0]
	check(addition[first].visible, "absent life record is drawable")
	await seek(27)
	check(sprites_by_id().has(first), "dirty pass reuses the cached Sprite2D")
	check(String(drawer.call("sprite_texture_path", 421, 0)) == yellow, "cache hit skips texture lookup")
	await seek(28)
	check(sprites_by_id() == original and not is_instance_id_valid(first), "position removal frees only the stale sprite")
	await seek(29)
	check("green" in String(drawer.call("sprite_texture_path", 421, 0)), "ID reuse reads the new skin")
	await seek(30)
	check(sprites_by_id() == original, "clean up reused ID")


func check_entities(alive: Array, fade: float) -> void:
	var sprites := 0
	var labels := 0
	for child in drawer.get_children():
		if child is Sprite2D:
			# Hash bucket order may differ between instances. Identify each layer by
			# its projected x; all three layers at the same position must agree.
			var x: float = child.position.x / drawer.size.x
			var i := 2 if x > 0.6 else (0 if x < 0.5 else 1)
			check(i < alive.size() and child.visible == alive[i], "sprite %d visibility at x=%f" % [sprites, x])
			sprites += 1
		elif child is RichTextLabel:
			var text := (child as RichTextLabel).get_parsed_text()
			check(text in [" P107 ", " P111 "], "unexpected name %s" % text)
			var expected := fade if text == " P107 " else 1.0
			check(child.visible == (expected > 0.0), "label visibility %s" % text)
			if expected > 0.0:
				check(is_equal_approx(child.modulate.a, expected), "label alpha %s = %f" % [text, child.modulate.a])
			labels += 1
	check(sprites == (7 if alive.size() == 3 else 6), "two full soldiers and optional target, got %d" % sprites)
	check(labels == 2, "only the two named soldiers have labels, got %d" % labels)


func _run() -> void:
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	var started := bool(main.call("live_start_replay_text", replay_text()))
	check(started, "load replay")
	main.call("live_replay_set_paused", true)
	drawer = main.get_node("VBoxContainer/ScreensControl/PlayScreen").find_child("GraphwarPlane", true, false).call("entity_drawer") as Control
	check(drawer != null, "mount EntityDrawer")
	if started and drawer != null:
		await seek(10)
		check_entities([true, true, true], 1.0)
		check_rings(false)
		check(int(drawer.call("kernel_subscriptions")) == 6, "six backend subscriptions in ready")
		check(String(drawer.call("sprite_texture_path", 119, 1)).is_empty(), "target has no implicit face")
		check(String(drawer.call("sprite_texture_path", 119, 2)).is_empty(), "target has no implicit hat")
		await check_partial_layers()
		await seek(95)
		check_rings(false)
		await seek(101)
		await seek(135)
		check_rings(true)
		await seek(160)
		check_entities([true, true, false], 1.0)
		await seek(170)
		check_entities([false, true, false], 1.0)
		await seek(200)
		check_entities([false, true, false], 0.5)
		await seek(230)
		check_entities([false, true, false], 0.0)
		await seek(240)
		check_entities([true, true, false], 1.0)
		await seek(250)
		check_entities([true, true], 1.0)
		await seek(10)
		check_entities([true, true, true], 1.0)
		check_rings(false)
	main.call("live_disconnect")
	main.queue_free()
	await create_timer(0.25).timeout
	print("ENTITY_REPLAY %d passed, %d failed" % [checks - failures, failures])
	quit(1 if failures else 0)
