extends Control
class_name GwEffectLayer

signal started(kind: String, position: Vector2)
## Presentation metadata only. Rust receives typed EffectInfo IDs, looks up the
## original manager record, constructs full groups and owns tick/retain/draw.
## Evidence: fixtures/windows_effect_construction.json and windows_effect_step_truth.json.
## The name order is the original wire EffectType discriminant, not particle phase.
const KINDS := ["ExplosionEffect", "DeathEffect", "SparkEffect", "AshEffect"]

var drawer: Control = null
var _spawned := 0
var _spawned_by_kind := {}
# Preserve repeated wire notifications; the original pending ID Vec does not dedup.
var _received := {}

func _ready() -> void:
	name = "EffectLayer"
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	set_anchors_preset(Control.PRESET_FULL_RECT)

func bind(d: Control) -> void:
	if drawer != null and drawer.is_connected("effect_started", _on_native_started):
		drawer.disconnect("effect_started", _on_native_started)
	drawer = d
	if drawer != null:
		drawer.connect("effect_started", _on_native_started)

func use_shared_clock(enabled: bool) -> void:
	if drawer != null:
		drawer.call("use_shared_clock", enabled)

## The native remote-event handler has already stored the exact f64 center,
## EffectType and source start_tick and queued the ID. Do not construct a second
## group from this view's float32 position or choose a lifetime/particle phase.
func receive_at(kind: String, pos: Vector2, effect_id: int, _start_tick: int) -> void:
	if drawer == null or not KINDS.has(kind):
		return
	var records: Array = _received.get(effect_id, [])
	records.append({"kind": kind, "position": pos})
	_received[effect_id] = records

func _on_native_started(effect_id: int) -> void:
	if not _received.has(effect_id):
		return
	var records: Array = _received[effect_id]
	var record: Dictionary = records.pop_front()
	if records.is_empty():
		_received.erase(effect_id)
	_note_started(String(record.kind), record.position)

func _note_started(kind: String, pos: Vector2) -> void:
	_spawned += 1
	_spawned_by_kind[kind] = int(_spawned_by_kind.get(kind, 0)) + 1
	started.emit(kind, pos)

## Explicit local preview uses the same four constructors. Network and replay
## creation comes through the native EffectManager, independent of this method.
func spawn(kind: String, pos: Vector2, _opts: Dictionary = {}) -> Dictionary:
	if drawer == null or not KINDS.has(kind):
		return {}
	var id := int(drawer.call("spawn_group", float(pos.x), float(pos.y), KINDS.find(kind)))
	if id < 0:
		return {}
	_note_started(kind, pos)
	return {"kind": kind, "effect_id": id,
		"particles": int(drawer.call("group_particle_count", id))}

func clear() -> void:
	if drawer != null:
		drawer.call("clear_effects")
	_spawned = 0
	_spawned_by_kind.clear()
	_received.clear()

func snapshot() -> Array:
	var out: Array = []
	if drawer == null:
		return out
	for id in drawer.call("group_ids"):
		var kind := int(drawer.call("group_kind", id))
		out.append({"effect_id": id, "kind": KINDS[kind],
			"particles": int(drawer.call("group_particle_count", id))})
	return out

func count() -> int:
	return int(drawer.call("effect_count")) if drawer != null else 0

func spawned() -> Dictionary:
	var result := {"total": _spawned}
	for kind in KINDS:
		result[kind] = int(_spawned_by_kind.get(kind, 0))
	return result

func alive_of(kind: String) -> int:
	if drawer == null or not KINDS.has(kind):
		return 0
	var total := 0
	for id in drawer.call("group_ids"):
		if int(drawer.call("group_kind", id)) == KINDS.find(kind):
			total += 1
	return total
