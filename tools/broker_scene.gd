extends SceneTree
## Only for broker_scene.py's loopback-only, disposable Godot project.
const ADDRESS := "127.0.0.1:41261"
const ROOM := "127.0.0.1:41263"
const OTHER := "[::1]:41264"
var main: Node
var first_id := 0

func _initialize():
    run.call_deferred()

func press(command):
    for node in main.find_children("*", "GraphwarButton", true, false):
        if node.input_text == command and node.is_visible_in_tree():
            node.emit_signal("pressed")
            return
    push_error("missing visible button " + command)
    quit(1)

func frame(event):
    var body = JSON.stringify(event).to_utf8_buffer()
    var data = PackedByteArray([body.size() >> 8, body.size() & 255])
    data.append_array(body)
    return data

func read_until(peer, end: String):
    var data = PackedByteArray()
    while data.size() < end.length() or data.slice(data.size() - end.length()) != end.to_ascii_buffer():
        peer.poll()
        if peer.get_available_bytes() > 0:
            var part = peer.get_partial_data(peer.get_available_bytes())
            if part[0] != OK:
                quit(2)
                return data
            data.append_array(part[1])
        await process_frame
    return data

func accept(server: TCPServer):
    while not server.is_connection_available():
        await process_frame
    var peer = server.take_connection()
    peer.set_no_delay(true)
    return peer

func directory(server, test):
    var http = await accept(server)
    var raw = await read_until(http, "\r\n\r\n")
    print("DIR ", raw.get_string_from_ascii().get_slice("\r\n", 0))
    if test != "proxy":
        var body = (" \t" + ADDRESS + "\r\n") if test != "bad" else "bad host:80"
        var n = 120 if test == "short" else body.length()
        var header = "HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % n
        if http.put_data((header + body).to_ascii_buffer()) != OK:
            quit(3)
        await create_timer(0.04).timeout
    http.disconnect_from_host()

func room(label, address, count, locked, state="Setup"):
    return frame({"GameInfo":{"game_info":{
        "room_name":label, "game_state":state, "current_player_count":count,
        "address":address, "axis_mode":"EveryUnit", "function_mode":"NormalFunction",
        "turn_mode":"SequentialTurns", "time_mode":"Timer1m", "locked":locked}}})

func observe(label, expected):
    var list = main.find_child("GraphwarLanVBox", true, false)
    var rows := []
    var names := []
    var same := false
    for i in 300:
        await process_frame
        rows.clear()
        names.clear()
        for child in list.get_children():
            if not child is HBoxContainer or child.is_queued_for_deletion() or not child.is_visible_in_tree():
                continue
            var name_label = child.find_child("RoomName", true, false)
            if name_label == null:
                continue
            var title = name_label.text
            var count = child.find_child("PlayerCount", true, false).text
            var disabled = child.find_child("JoinButton", true, false).disabled
            rows.append([title, count, disabled])
            names.append(title)
            if label == "start" and title == "Alpha":
                first_id = child.get_instance_id()
            if title == "Renamed":
                same = child.get_instance_id() == first_id
        names.sort()
        if i >= 2 and names == expected:
            break
    rows.sort_custom(func(a, b): return a[0] < b[0])
    print("ROOMS ", JSON.stringify([label, rows, same]))
    if names != expected:
        quit(4)

func exercise(server):
    var peer = await accept(server)
    var version = await read_until(peer, "}}")
    print("HELLO ", version.hex_encode())
    var packet = room("Alpha", ROOM, 1, false)
    peer.put_data(packet.slice(0, 1))
    await observe("header", [])
    peer.put_data(packet.slice(1))
    await observe("start", ["Alpha"])
    var both = room("Renamed", ROOM, 8, true)
    both.append_array(room("Beta", OTHER, 4, false))
    peer.put_data(both)
    await observe("update", ["Beta", "Renamed"])
    press("show_global")
    await observe("same", ["Beta", "Renamed"])
    press("show_local")
    await observe("local", [])
    press("show_global")
    await observe("restored", ["Beta", "Renamed"])
    peer.put_data(frame({"GameRemoved":{"game_address":OTHER}}))
    await observe("removed", ["Renamed"])
    peer.put_data(room("Renamed", ROOM, 8, false, "WaitingForFunctions"))
    await observe("playing", [])
    peer.put_data(room("Again", ROOM, 2, false))
    await observe("returned", ["Again"])
    peer.disconnect_from_host()
    await observe("closed", [])

func run():
    var test = OS.get_environment("GW2_BROKER_TEST")
    var broker = TCPServer.new()
    var web = TCPServer.new()
    if test != "closed" and broker.listen(41261, "127.0.0.1") != OK:
        quit(5)
        return
    if web.listen(41262, "127.0.0.1") != OK:
        quit(6)
        return
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    await create_timer(0.15).timeout
    press("multiplayer")
    await create_timer(0.1).timeout
    press("show_global")
    if test not in ["direct", "closed"]:
        await directory(web, test)
    if test in ["direct", "success"]:
        await exercise(broker)
    else:
        await create_timer(0.25).timeout
        await observe(test, [])
    if web.is_connection_available() or broker.is_connection_available():
        quit(7)
        return
    main.call("log", "broker test completed")
    print("BROKER_DONE")
    while not FileAccess.file_exists(OS.get_environment("GW2_LOG_FINISH")):
        await process_frame
    broker.stop()
    web.stop()
    quit()
