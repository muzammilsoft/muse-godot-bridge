class_name MuseBridgeCore
extends Node
## Core logic of the Muse-Godot Bridge.
## Connects as a WebSocket client to the local Node.js bridge server and
## executes JSON-RPC style tool calls against the edited scene.
## Kept separate from the EditorPlugin so it can be tested headlessly.

signal status_changed(text: String)

var url := "ws://127.0.0.1:8765"
var token := ""
## Callable returning the current scene root Node (or null).
var root_provider: Callable
## EditorUndoRedoManager when running inside the editor, else null.
var undo_manager: Object = null
## EditorInterface when running inside the editor, else null.
var editor_interface: Object = null

var _peer := WebSocketPeer.new()
var _connected := false
var _want_connect := false


func connect_bridge(p_url: String, p_token: String) -> void:
	url = p_url
	token = p_token
	_want_connect = true
	if token != "":
		_peer.handshake_headers = PackedStringArray(["Authorization: Bearer " + token])
	var err := _peer.connect_to_url(url)
	if err != OK:
		status_changed.emit("connect error: %s" % err)


func disconnect_bridge() -> void:
	_want_connect = false
	_peer.close()
	_connected = false
	status_changed.emit("disconnected")


func _process(_delta: float) -> void:
	if not _want_connect:
		return
	_peer.poll()
	var state := _peer.get_ready_state()
	if state == WebSocketPeer.STATE_OPEN:
		if not _connected:
			_connected = true
			status_changed.emit("connected")
			_send({"jsonrpc": "2.0", "method": "bridge.hello",
				"params": {"role": "godot-plugin", "engine": Engine.get_version_info().get("string", "")}})
		while _peer.get_available_packet_count() > 0:
			var pkt := _peer.get_packet()
			_handle_packet(pkt.get_string_from_utf8())
	elif state == WebSocketPeer.STATE_CLOSED:
		if _connected:
			_connected = false
			status_changed.emit("connection closed (code %d)" % _peer.get_close_code())


func _send(obj: Dictionary) -> void:
	if _peer.get_ready_state() == WebSocketPeer.STATE_OPEN:
		_peer.send_text(JSON.stringify(obj))


func _handle_packet(text: String) -> void:
	var parsed: Variant = JSON.parse_string(text)
	if typeof(parsed) != TYPE_DICTIONARY:
		return
	var req: Dictionary = parsed
	var id: Variant = req.get("id", null)
	var method := str(req.get("method", ""))
	var params: Dictionary = req.get("params", {})
	var result := handle_tool(method, params)
	if id != null:
		if result.has("error"):
			_send({"jsonrpc": "2.0", "id": id,
				"error": {"code": -32000, "message": str(result["error"])}})
		else:
			_send({"jsonrpc": "2.0", "id": id, "result": result})


# ---------------------------------------------------------------- tools

func handle_tool(method: String, params: Dictionary) -> Dictionary:
	match method:
		"ping":
			return {"pong": true, "engine": Engine.get_version_info().get("string", "")}
		"get_scene_tree":
			return _tool_get_scene_tree()
		"add_node":
			return _tool_add_node(params)
		"delete_node":
			return _tool_delete_node(params)
		"set_property":
			return _tool_set_property(params)
		"get_property":
			return _tool_get_property(params)
		"connect_signal":
			return _tool_connect_signal(params)
		"save_scene":
			return _tool_save_scene(params)
		"run_scene":
			return _tool_run_scene()
		"stop_scene":
			return _tool_stop_scene()
		"screenshot":
			return _tool_screenshot()
		_:
			return {"error": "unknown tool: " + method}


func _root() -> Node:
	if root_provider.is_valid():
		return root_provider.call()
	return null


func _find(path: String) -> Node:
	var root := _root()
	if root == null:
		return null
	if path == "" or path == "." or path == "/":
		return root
	return root.get_node_or_null(NodePath(path))


func _node_info(node: Node, root: Node) -> Dictionary:
	var info := {
		"name": node.name,
		"type": node.get_class(),
		"path": str(root.get_path_to(node)),
		"children": [],
	}
	for child in node.get_children():
		info["children"].append(_node_info(child, root))
	return info


func _tool_get_scene_tree() -> Dictionary:
	var root := _root()
	if root == null:
		return {"error": "no scene open"}
	return {"tree": _node_info(root, root)}


func _tool_add_node(params: Dictionary) -> Dictionary:
	var parent := _find(str(params.get("parent_path", ".")))
	if parent == null:
		return {"error": "parent not found: " + str(params.get("parent_path", "."))}
	var type := str(params.get("type", "Node"))
	if not ClassDB.class_exists(type) or not ClassDB.can_instantiate(type):
		return {"error": "cannot instantiate type: " + type}
	var node: Object = ClassDB.instantiate(type)
	if not (node is Node):
		return {"error": "type is not a Node: " + type}
	var root := _root()
	node.name = str(params.get("name", type))
	if undo_manager != null:
		undo_manager.create_action("Muse: add " + node.name)
		undo_manager.add_do_method(parent, "add_child", node)
		undo_manager.add_do_method(node, "set_owner", root)
		undo_manager.add_undo_method(parent, "remove_child", node)
		undo_manager.add_do_reference(node)
		undo_manager.commit_action()
	else:
		parent.add_child(node)
		node.owner = root
	var props: Dictionary = params.get("properties", {})
	for key in props:
		node.set(key, _from_json(props[key]))
	return {"path": str(root.get_path_to(node)), "name": node.name, "type": type}


func _tool_delete_node(params: Dictionary) -> Dictionary:
	var node := _find(str(params.get("path", "")))
	if node == null:
		return {"error": "node not found: " + str(params.get("path", ""))}
	if node == _root():
		return {"error": "refusing to delete scene root"}
	var parent := node.get_parent()
	if undo_manager != null:
		undo_manager.create_action("Muse: delete " + node.name)
		undo_manager.add_do_method(parent, "remove_child", node)
		undo_manager.add_undo_method(parent, "add_child", node)
		undo_manager.add_undo_method(node, "set_owner", _root())
		undo_manager.add_undo_reference(node)
		undo_manager.commit_action()
	else:
		parent.remove_child(node)
		node.queue_free()
	return {"deleted": str(params.get("path", ""))}


func _tool_set_property(params: Dictionary) -> Dictionary:
	var node := _find(str(params.get("path", "")))
	if node == null:
		return {"error": "node not found: " + str(params.get("path", ""))}
	var prop := str(params.get("property", ""))
	if prop == "" or not (prop in node):
		return {"error": "property not found: " + prop}
	var value: Variant = _from_json(params.get("value"))
	if undo_manager != null:
		undo_manager.create_action("Muse: set " + prop)
		undo_manager.add_do_property(node, prop, value)
		undo_manager.add_undo_property(node, prop, node.get(prop))
		undo_manager.commit_action()
	else:
		node.set(prop, value)
	return {"path": str(params.get("path", "")), "property": prop, "value": _to_json(node.get(prop))}


func _tool_get_property(params: Dictionary) -> Dictionary:
	var node := _find(str(params.get("path", "")))
	if node == null:
		return {"error": "node not found: " + str(params.get("path", ""))}
	var prop := str(params.get("property", ""))
	if prop == "" or not (prop in node):
		return {"error": "property not found: " + prop}
	return {"path": str(params.get("path", "")), "property": prop, "value": _to_json(node.get(prop))}


func _tool_connect_signal(params: Dictionary) -> Dictionary:
	var from_node := _find(str(params.get("from_path", "")))
	var to_node := _find(str(params.get("to_path", ".")))
	if from_node == null or to_node == null:
		return {"error": "from/to node not found"}
	var sig := str(params.get("signal", ""))
	var method := str(params.get("method", ""))
	if not from_node.has_signal(sig):
		return {"error": "signal not found: " + sig}
	if not to_node.has_method(method):
		return {"error": "method not found on target: " + method}
	var callable := Callable(to_node, method)
	if from_node.is_connected(sig, callable):
		return {"connected": true, "already": true}
	if undo_manager != null:
		undo_manager.create_action("Muse: connect " + sig)
		undo_manager.add_do_method(from_node, "connect", sig, callable, CONNECT_PERSIST)
		undo_manager.add_undo_method(from_node, "disconnect", sig, callable)
		undo_manager.commit_action()
	else:
		var err := from_node.connect(sig, callable, CONNECT_PERSIST)
		if err != OK:
			return {"error": "connect failed: %d" % err}
	return {"connected": true, "signal": sig, "method": method}


func _tool_save_scene(params: Dictionary) -> Dictionary:
	var path := str(params.get("path", ""))
	if editor_interface != null and path == "":
		editor_interface.save_scene()
		return {"saved": true, "via": "editor"}
	var root := _root()
	if root == null:
		return {"error": "no scene open"}
	if path == "":
		path = root.scene_file_path
	if path == "":
		return {"error": "no path given and scene has no file path"}
	var packed := PackedScene.new()
	var err := packed.pack(root)
	if err != OK:
		return {"error": "pack failed: %d" % err}
	err = ResourceSaver.save(packed, path)
	if err != OK:
		return {"error": "save failed: %d" % err}
	return {"saved": true, "path": path}


func _tool_run_scene() -> Dictionary:
	if editor_interface == null:
		return {"error": "run_scene needs the editor"}
	editor_interface.play_current_scene()
	return {"running": true}


func _tool_stop_scene() -> Dictionary:
	if editor_interface == null:
		return {"error": "stop_scene needs the editor"}
	editor_interface.stop_playing_scene()
	return {"stopped": true}


func _tool_screenshot() -> Dictionary:
	# Best effort: capture the editor base viewport. May be unavailable
	# headlessly or on some Android builds; report honestly then.
	if editor_interface == null:
		return {"error": "screenshot needs the editor"}
	var base: Control = editor_interface.get_base_control()
	if base == null:
		return {"error": "no editor base control"}
	var img := base.get_viewport().get_texture().get_image()
	if img == null or img.is_empty():
		return {"error": "viewport image empty"}
	if img.get_width() > 960:
		img.resize(960, int(960.0 * img.get_height() / img.get_width()))
	var png := img.save_png_to_buffer()
	return {"format": "png", "base64": Marshalls.raw_to_base64(png)}


# ------------------------------------------------------------ JSON values

func _from_json(v: Variant) -> Variant:
	if typeof(v) == TYPE_DICTIONARY:
		var d: Dictionary = v
		match str(d.get("$type", "")):
			"Vector2":
				return Vector2(float(d.get("x", 0)), float(d.get("y", 0)))
			"Vector3":
				return Vector3(float(d.get("x", 0)), float(d.get("y", 0)), float(d.get("z", 0)))
			"Color":
				return Color(float(d.get("r", 1)), float(d.get("g", 1)),
					float(d.get("b", 1)), float(d.get("a", 1)))
		var out := {}
		for k in d:
			out[k] = _from_json(d[k])
		return out
	if typeof(v) == TYPE_ARRAY:
		var arr: Array = []
		for item in v:
			arr.append(_from_json(item))
		return arr
	return v


func _to_json(v: Variant) -> Variant:
	match typeof(v):
		TYPE_VECTOR2:
			return {"$type": "Vector2", "x": v.x, "y": v.y}
		TYPE_VECTOR3:
			return {"$type": "Vector3", "x": v.x, "y": v.y, "z": v.z}
		TYPE_COLOR:
			return {"$type": "Color", "r": v.r, "g": v.g, "b": v.b, "a": v.a}
		TYPE_ARRAY:
			var arr: Array = []
			for item in v:
				arr.append(_to_json(item))
			return arr
		TYPE_DICTIONARY:
			var out := {}
			for k in v:
				out[str(k)] = _to_json(v[k])
			return out
		TYPE_NIL, TYPE_BOOL, TYPE_INT, TYPE_FLOAT, TYPE_STRING:
			return v
		_:
			return str(v)
