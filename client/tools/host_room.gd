extends RefCounted
## Test tools only. Local multiplayer uses the ordinary client/server round trip.

static func wait_for_roster(root: Node, count: int) -> bool:
	if root == null:
		return false
	var setup := root.find_child("GameSetup", true, false) as Control
	var deadline := Time.get_ticks_msec() + 5000
	while Time.get_ticks_msec() < deadline:
		var room: Dictionary = root.call("setup_state_snapshot")
		if setup.is_visible_in_tree() and _complete(room, count):
			return true
		await root.get_tree().process_frame
	push_error("Timed out waiting for %d local room entries" % count)
	return false


static func _complete(room: Dictionary, count: int) -> bool:
	var players: Array = room.get("players", [])
	if players.size() != count or int(room.get("local_rank", -1)) < 0:
		return false
	for player in players:
		if not player.has_name or player.team < 0 or player.soldiers == 0:
			return false
	return room.team1_row_count + room.team2_row_count == count
