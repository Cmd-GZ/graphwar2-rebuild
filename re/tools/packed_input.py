"""Check uncompressed main and play scenes without loading Godot."""

from io import BytesIO


def _scene(data, legacy, albums):
    """Follow the resource table, _bundled arrays and property references."""
    f = BytesIO(data)
    if albums:
        # 4.2.2 contains iOS alone through 2.0.50. 2.0.51 adds Android.
        label = "main"
        keys_n, ext_n, local = 4, 19 + albums, ("PackedScene",)
        names_n, values_n = 39 + albums, 31 + albums
        nodes_n, words_n = 23 + albums, 283 + 19 * albums
    else:
        label = "play_screen"
        keys_n, ext_n, local = 7, 38, ("Theme", "PackedScene")
        names_n, values_n = (109 if legacy else 110), 115
        nodes_n, words_n = 106, 1794 if legacy else 1796

    def expect(ok, what):
        if not ok:
            raise ValueError(f"unexpected {label}.scn {what}")

    def take(size):
        b = f.read(size)
        expect(len(b) == size, "truncation")
        return b

    def word():
        return int.from_bytes(take(4), "little")

    def string():
        raw = take(word())
        expect(raw.endswith(b"\0") and b"\0" not in raw[:-1], "string")
        return raw[:-1].decode()

    def field(key, kind, count):
        expect(word() == 5 and string() == key and word() == kind and word() == count, key)

    header = [0, 0, 4, 2, 5] if legacy else [0, 0, 4, 7, 6]
    expect(take(4) == b"RSRC" and [word() for _ in range(5)] == header, "header")
    expect(string() == "PackedScene", "type")
    # No import metadata or script class, external entries have UIDs.
    expect(word() == word() == 0 and word() == 3, "format flags")
    take(8 + 44)
    expect(word() == keys_n, "string table")
    keys = [string() for _ in range(keys_n)]
    bundled, script = (2, 3) if albums else (6, 5)
    expect(keys[bundled] == "_bundled" and word() == ext_n, "external resources")
    externals = []
    for _ in range(ext_n):
        externals.append((string(), string()))
        take(8)
    expect(word() == len(local), "local resource count")
    for kind in local:
        expect(string().startswith("local://" + kind + "_"), "resource path")
        offset = int.from_bytes(take(8), "little")
    expect(f.tell() <= offset < len(data), "PackedScene offset")
    f.seek(offset)
    expect(
        string() == "PackedScene" and word() == 2 and word() == bundled,
        "_bundled property",
    )
    expect(word() == 26 and word() == (9 if legacy else 11), "_bundled dictionary")
    field("names", 34, names_n)
    names = [string() for _ in range(names_n)]
    expect(len(set(names)) == len(names), "duplicate names")
    field("variants", 30, values_n)
    objects = {}
    booleans = {}
    sizes = {3: 4, 4: 4, 10: 8, 20: 16}
    for i in range(values_n):
        tag = word()
        if tag == 2:
            booleans[i] = word()
        elif tag == 5:
            string()
        elif tag == 24:
            scope, idx = word(), word()
            expect(
                (scope == 2 and idx < len(local)) or (scope == 3 and idx < ext_n),
                "object",
            )
            if scope == 3:
                objects[i] = idx
        else:
            expect(tag in sizes, "variant tag")
            take(sizes[tag])
    expect(booleans == ({7: 0} if albums else {11: 1, 41: 0}), "boolean variants")
    field("node_count", 3, nodes_n)
    field("nodes", 32, words_n)
    end = f.tell() + 4 * words_n
    paths = []
    nodes = []
    for n in range(nodes_n):
        parent, owner, kind, name, instance, count = (word() for _ in range(6))
        expect(parent < n or n == 0 and parent == 0xFFFFFFFF, "parent")
        expect(owner == (0 if n else 0xFFFFFFFF), "owner")
        if albums and 3 <= n <= 17:
            expect(kind == 0x7FFFFFFF and instance in objects, "scene instance")
        else:
            expect(kind < len(names) and instance == 0xFFFFFFFF, "node type")
        expect(name < len(names) and count <= len(names), "node")
        paths.append((paths[parent] + "/" if n else "") + names[name])
        props = {}
        for _ in range(count):
            k, v = word(), word()
            expect(k < len(names) and v < values_n and names[k] not in props, "property")
            props[names[k]] = v
        expect(word() == 0, "groups")
        nodes.append((kind, name, paths[n], props, instance))
    expect(f.tell() == end, "node array")
    if not legacy:
        field("node_ids", 32, nodes_n)
        take(nodes_n * 4)
    field("conn_count", 3, 0)
    field("conns", 32, 0)
    field("node_paths", 30, 0)
    if not legacy:
        field("id_paths", 30, 0)
    field("editable_instances", 30, 0)
    field("version", 3, 3)
    expect(
        word() == script
        and keys[script] == "script"
        and word() == 1
        and f.read() == b"RSRC",
        "tail",
    )
    return expect, names, nodes, booleans, objects, externals


def check_input_scene(data, *, legacy=False):
    expect, names, nodes, booleans, _, _ = _scene(data, legacy, 0)
    target = "GraphwarFunctionInput"
    index = 101 if legacy else 102
    expect(
        [i for i, (k, n, *_) in enumerate(nodes) if target in (names[k], names[n])]
        == [103],
        "input type/name",
    )
    kind, name, path, props, _ = nodes[103]
    expect(kind == name == index, "input type/name")
    expect(len(props) == 8, "input property count")
    expect(
        path == "PlayScreen/MarginContainer/VBoxContainer/HBoxContainer2/" + target,
        "path",
    )
    refs = {
        "context_menu_enabled": 41,
        "virtual_keyboard_enabled": 41,
        "caret_blink": 11,
        "caret_force_displayed": 11,
    }
    expect(all(props.get(k) == v for k, v in refs.items()), "input references")
    return {k: bool(booleans[props[k]]) for k in refs}


def check_main_scene(data, *, legacy, android):
    """Resolve the play scene and script references through their actual owners."""
    albums = ("IOS_album_holder", "Android_mediastore_holder")
    count = 2 if android else 1
    expect, names, nodes, _, objects, externals = _scene(data, legacy, count)
    _, _, path, _, instance = nodes[4]
    expect(
        path == "GraphwarRootNode/VBoxContainer/ScreensControl/PlayScreen"
        and externals[objects[instance]] == ("PackedScene", "res://play_screen.tscn"),
        "play instance",
    )
    expect(
        [names[n] for _, n, *_ in nodes if names[n] in albums] == list(albums[:count]),
        "album nodes",
    )
    for i, album in enumerate(albums[:count]):
        kind, _, path, props, _ = nodes[23 + i]
        expect(
            path == "GraphwarRootNode/" + album and names[kind] == "Control",
            "album owner",
        )
        expect(
            props.get("script") == 31 + i
            and objects.get(31 + i) == 19 + i
            and externals[19 + i] == ("Script", "res://" + album + ".gd"),
            "album script",
        )
    return albums[:count]


def check_input_negatives(data):
    """Change links or types, keeping every original string in the scene."""
    trials = [
        (2192, 2222, 2200, "_bundled property"),
        (2242, 6, 5, "_bundled property"),
        (4813, 2, 3, "boolean variants"),
        (4817, 0, 1, "boolean variants"),
        (5932, 1796, 1795, "nodes"),
        (12940, 94, 2, "path"),
        (12948, 102, 9, "input type/name"),
        (12952, 102, 9, "input type/name"),
        (12996, 103, 104, "property"),
        (13000, 41, 11, "input references"),
        (13008, 41, 11, "input references"),
        (13008, 41, 9, "input references"),
        (13016, 11, 41, "input references"),
        (13725, 3, 2, "version"),
    ]
    for offset, initial, value, reason in trials:
        if data[offset : offset + 4] != initial.to_bytes(4, "little"):
            raise ValueError(f"missing control at {offset}")
        changed = data[:offset] + value.to_bytes(4, "little") + data[offset + 4 :]
        try:
            check_input_scene(changed)
        except ValueError as exc:
            if str(exc) != f"unexpected play_screen.scn {reason}":
                raise
        else:
            raise ValueError(f"accepted invalid control at {offset}")
    return len(trials)
