extends RefCounted
class_name GwGameRecordingController
## Runtime IO adapter, not original game source. Native code owns the recovered
## subscription filter, state transitions, event JSONL and filename helper.
## The real recorder used gzip at user://replays/<unix seconds>, without a suffix
## (graphwar_game_recorder.rs save_game x86 0x3d5740 / arm64 0x3d8184).

var last_saved_path := ""
var last_error := ""
var save_count := 0
var _native: RefCounted

func _init() -> void:
	# Dynamic lookup keeps the script parseable with an older source-built DLL.
	# Absence is exposed, never converted into a simulated recording.
	if ClassDB.class_exists("GwGameRecording"):
		_native = ClassDB.instantiate("GwGameRecording") as RefCounted
	if _native == null:
		last_error = "GwGameRecording is unavailable in the loaded extension"

## Ingest the exact received JSON, after manager application and before the
## EndingGame listeners can dispose the session. Only native save edges write IO.
func ingest(frame: String) -> Dictionary:
	if _native == null:
		return {"recorded": false, "save_triggered": false, "error": last_error}
	var result: Dictionary = _native.call("capture", frame)
	last_error = String(result.get("error", ""))
	if bool(result.get("save_triggered", false)):
		_persist(String(result["text"]))
		result["saved"] = last_error.is_empty()
		result["path"] = last_saved_path if last_error.is_empty() else ""
		result["error"] = last_error
	return result

func _persist(text: String) -> void:
	var path := String(_native.call("replay_path", int(Time.get_unix_time_from_system())))
	var directory := path.get_base_dir()
	var mkdir_error := DirAccess.make_dir_recursive_absolute(directory)
	if mkdir_error != OK:
		last_error = "Cannot create replay directory %s: %s" % [directory, error_string(mkdir_error)]
		return
	# open_compressed writes Godot's GDPC container, not a raw .gz stream.
	var bytes := text.to_utf8_buffer().compress(FileAccess.COMPRESSION_GZIP)
	if bytes.is_empty():
		last_error = "Cannot gzip the recorded replay"
		return
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file == null:
		last_error = "Cannot open replay %s: %s" % [path, error_string(FileAccess.get_open_error())]
		return
	file.store_buffer(bytes)
	file.flush()
	var write_error := file.get_error()
	file.close()
	if write_error != OK:
		last_error = "Cannot write replay %s: %s" % [path, error_string(write_error)]
		return
	last_saved_path = path
	save_count += 1

## New connection/cancellation discards an incomplete recording without saving.
## A Setup following EndingGame is handled by the native original state machine.
func reset() -> void:
	if _native != null:
		_native.call("reset")
	last_saved_path = ""
	last_error = "" if _native != null else "GwGameRecording is unavailable in the loaded extension"
	save_count = 0

func count() -> int:
	return int(_native.call("count")) if _native != null else 0

func state() -> int:
	return int(_native.call("state")) if _native != null else -1
