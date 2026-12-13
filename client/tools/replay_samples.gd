extends RefCounted
## Read-only input paths for developer checks. user:// belongs to the rebuilt
## client and can contain freshly recorded sessions unrelated to the fixtures.

static func sample(file_name: String) -> String:
	var directory := OS.get_environment("GW2_SNAPSHOT")
	if directory.is_empty():
		var repo := ProjectSettings.globalize_path("res://").path_join("..")
		directory = repo.path_join(".reference/replays/gw2-replays-snapshot/replays").simplify_path()
		if not FileAccess.file_exists(directory.path_join(file_name)):
			var home := OS.get_environment("HOME")
			if home.is_empty():
				return ""
			directory = home.path_join(".local/share/godot/app_userdata/Graphwar/replays")
	var path := directory.path_join(file_name)
	return path if FileAccess.file_exists(path) else ""
