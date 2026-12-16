extends SceneTree
# Only the real buttons and the public tree of the supplied 2.0.60 scenes.
var scene
var setup
var edit
var room := TCPServer.new()
var directory := TCPServer.new()
var broker
var peer
var previous := []
var address
var mode := OS.get_environment("GW_JOIN_CASE")
var bytes := PackedByteArray()

func _initialize():
    run.call_deferred()

func screens():
    var visible := []
    for child in setup.get_parent().get_children():
        if child is Control and child.visible:
            visible.append(str(child.name))
    return visible

func observe(step):
    var visible = screens()
    if step != "frame" or visible != previous:
        print("ROW ", JSON.stringify([step, visible, edit.text.replace(address, "<room>")]))
    previous = visible

func press(cmd):
    for button in scene.find_children("*", "GraphwarButton", true, false):
        if button.input_text == cmd and button.is_visible_in_tree():
            if button.disabled:
                push_error("disabled " + cmd)
            button.emit_signal("pressed")
            observe(cmd)
            return
    push_error("missing " + cmd)

func step():
    await process_frame
    observe("frame")
    if room.is_listening() and room.is_connection_available():
        peer = room.take_connection()
        peer.set_no_delay(true)
    if peer:
        peer.poll()
        if peer.get_status() == StreamPeerTCP.STATUS_CONNECTED:
            var n = peer.get_available_bytes()
            if n > 0:
                var part = peer.get_data(n)
                if part[0] != OK:
                    push_error("read failed")
                bytes.append_array(part[1])
        else:
            peer = null

func wait_for(pred):
    for i in 360:
        await step()
        if pred.call():
            return
    push_error("no transition from " + str(screens()))
    quit(3)

func packet(body):
    var data = JSON.stringify(body).to_utf8_buffer()
    var wire = PackedByteArray([data.size() >> 8, data.size() & 255])
    wire.append_array(data)
    return wire

func join_global():
    press("show_global")
    await wait_for(directory.is_connection_available)
    broker = directory.take_connection()
    broker.set_no_delay(true)
    var msg := PackedByteArray()
    for i in 300:
        broker.poll()
        if broker.get_available_bytes():
            msg.append_array(broker.get_data(broker.get_available_bytes())[1])
        if msg.size() >= 2 and msg.size() >= 2 + 256 * msg[0] + msg[1]:
            break
        await step()
    print("BROKER ", msg.hex_encode())
    broker.put_data(packet({"GameInfo":{"game_info":{
        "room_name":"Join", "game_state":"Setup", "current_player_count":1,
        "address":address, "axis_mode":"EveryUnit", "function_mode":"NormalFunction",
        "turn_mode":"SequentialTurns", "time_mode":"Timer1m", "locked":false}}}))
    var list = scene.find_child("GraphwarLanVBox", true, false)
    for i in 300:
        await step()
        for button in list.find_children("JoinButton", "Button", true, false):
            if button.is_visible_in_tree() and not button.disabled:
                button.emit_signal("pressed")
                observe("row")
                return
    push_error("No Global join button")
    quit(4)

func run():
    root.size = Vector2i(1920, 1080)
    root.content_scale_size = root.size
    if room.listen(0, "127.0.0.1") != OK:
        quit(5)
        return
    if mode == "global" and directory.listen(41261, "127.0.0.1") != OK:
        quit(5)
        return
    address = "127.0.0.1:%d" % room.get_local_port()
    scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    setup = scene.find_child("GameSetup", true, false)
    edit = scene.find_child("JoinIpIpLineEdit", true, false)
    for i in 8:
        await step()
    press("multiplayer")
    await wait_for(func(): return screens().has("LanLobby"))
    if mode == "global":
        await join_global()
    else:
        press("join_ip")
        await wait_for(func(): return screens().has("JoinIpPopUp"))
        if mode == "cancel":
            for invalid in ["", "127.0.0.1", " " + address, address + " "]:
                edit.text = invalid
                press("join_join_ip")
                for i in 6:
                    await step()
                if peer:
                    push_error("accepted bad IP")
        if mode == "refused":
            room.stop()
        edit.text = address
        press("join_join_ip")
    if mode == "refused":
        await wait_for(func(): return screens().has("DisconnectedPopUp"))
    else:
        await wait_for(func(): return bytes.size() >= 2 and bytes.size() >= 2 + bytes[0] * 256 + bytes[1])
        print("WIRE ", bytes.slice(0, 2 + bytes[0] * 256 + bytes[1]).hex_encode())
        if mode in ["setup", "global"]:
            var state = packet({"GameStateInfo":{"game_state":"Setup"}})
            peer.put_data(state.slice(0, state.size() - 1))
            for i in 8:
                await step()
            observe("partial")
            peer.put_data(state.slice(state.size() - 1))
            await wait_for(func(): return setup.is_visible_in_tree())
        if mode == "decline":
            peer.put_data(packet({"ConnectionRemoved":{"connection_id":10,"reason":"No entry"}}))
            await wait_for(func(): return screens().has("DisconnectedPopUp"))
        if mode == "eof":
            peer.disconnect_from_host()
            peer = null
            for i in 20:
                await step()
            observe("eof")
    if mode in ["setup", "global"]:
        press("exit_game_setup")
    elif mode in ["decline", "refused"]:
        print("REASON ", JSON.stringify(scene.find_child("DisconnectedLabel", true, false).text))
        press("ok_disconnected")
    else:
        press("cancel_connecting")
    await wait_for(func(): return screens() == ["LanLobby"])
    for i in 5:
        await step()
    if peer:
        peer.disconnect_from_host()
    if broker:
        broker.disconnect_from_host()
    if directory.is_listening():
        directory.stop()
    room.stop()
    scene.queue_free()
    for i in 8:
        await process_frame
    print("DONE")
    quit()
