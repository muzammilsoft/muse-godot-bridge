class_name MuseBridgeCore
extends Node
## Core logic of the Muse-Godot Bridge.
## Connects as a WebSocket client to the local Python bridge server and
## executes JSON-RPC style tool calls against the edited scene.
## Kept separate from the EditorPlugin so it can be tested headlessly.
##
## Offline sync (v0.2.0): auto-reconnects with backoff while the user
## wants the connection. Queued commands arrive in order after reconnect;
## each carries a unique command_id. Applied ids are persisted in
## user://muse_bridge_applied.json, so a command whose ack was lost is
## acknowledged again WITHOUT being applied twice (exactly-once effect).
## Status text reports: connected / syncing (n pending) /
## disconnected (n pending, last known) / reconnecting.
##
## Full powers (v0.5.0): eval_gdscript runs arbitrary GDScript in the
## editor, plus project file/settings/input tools, so new capabilities
## need no plugin update. SECURITY: whoever holds the token has FULL
## control of the editor and project. Never share the token or the
## pairing link; the server binds locally / via the user's own tunnel
## or tailnet only.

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
var _pending_known := 0          # last pending count reported by server
var _reconnect_delay := 1.0      # backoff: 1, 2, 4, 8, capped at 10s
var _reconnect_wait := 0.0
var _applied_ids: Dictionary = {}   # command_id -> true (persisted)
var _created_root: Node = null      # scene root created/opened by tools (headless fallback)
const APPLIED_PATH := "user://muse_bridge_applied.json"


func _ready() -> void:
	_load_applied()


func connect_bridge(p_url: String, p_token: String) -> void:
	url = p_url
	token = p_token
	_want_connect = true
	_reconnect_delay = 1.0
	_reconnect_wait = 0.0
	_start_connect()


func _start_connect() -> void:
	_peer = WebSocketPeer.new()
	if token != "":
		_peer.handshake_headers = PackedStringArray(["Authorization: Bearer " + token])
	var err := _peer.connect_to_url(url)
	if err != OK:
		_schedule_reconnect("connect error: %s" % err)


func disconnect_bridge() -> void:
	_want_connect = false
	_peer.close()
	_connected = false
	status_changed.emit("disconnected (%d pending)" % _pending_known)


func _schedule_reconnect(reason: String) -> void:
	_connected = false
	_reconnect_wait = _reconnect_delay
	_reconnect_delay = minf(_reconnect_delay * 2.0, 10.0)
	status_changed.emit("disconnected (%d pending) - %s; reconnecting in %ds"
		% [_pending_known, reason, int(_reconnect_wait)])


func _process(delta: float) -> void:
	if not _want_connect:
		return
	if _reconnect_wait > 0.0:
		_reconnect_wait -= delta
		if _reconnect_wait <= 0.0:
			_start_connect()
		return
	_peer.poll()
	var state := _peer.get_ready_state()
	if state == WebSocketPeer.STATE_OPEN:
		if not _connected:
			_connected = true
			_reconnect_delay = 1.0
			status_changed.emit("connected (%d pending)" % _pending_known)
			_send({"jsonrpc": "2.0", "method": "bridge.hello",
				"params": {"role": "godot-plugin",
					"engine": Engine.get_version_info().get("string", ""),
					"applied_count": _applied_ids.size()}})
		while _peer.get_available_packet_count() > 0:
			var pkt := _peer.get_packet()
			_handle_packet(pkt.get_string_from_utf8())
	elif state == WebSocketPeer.STATE_CLOSED:
		_schedule_reconnect("connection closed (code %d)" % _peer.get_close_code())


func _load_applied() -> void:
	if FileAccess.file_exists(APPLIED_PATH):
		var parsed: Variant = JSON.parse_string(
			FileAccess.get_file_as_string(APPLIED_PATH))
		if typeof(parsed) == TYPE_ARRAY:
			for cid in parsed:
				_applied_ids[str(cid)] = true


func _save_applied() -> void:
	# Keep the most recent 1000 ids; older duplicates are then only
	# guarded by the server-side dedupe and idempotent tools.
	var ids := _applied_ids.keys()
	if ids.size() > 1000:
		ids = ids.slice(ids.size() - 1000)
		_applied_ids.clear()
		for cid in ids:
			_applied_ids[cid] = true
	var fh := FileAccess.open(APPLIED_PATH, FileAccess.WRITE)
	if fh != null:
		fh.store_string(JSON.stringify(ids))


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
	if method == "bridge.status":
		_pending_known = int(params.get("pending", 0))
		if str(params.get("state", "")) == "syncing" or _pending_known > 0:
			status_changed.emit("syncing (%d pending)" % _pending_known)
		else:
			status_changed.emit("connected")
		return
	var command_id := str(req.get("command_id", ""))
	if command_id != "" and _applied_ids.has(command_id):
		# Ack was lost and the server resent: acknowledge again,
		# do NOT apply twice.
		_send({"jsonrpc": "2.0", "id": id, "command_id": command_id,
			"result": {"duplicate": true, "applied": true}})
		return
	print("[Muse Bridge] ▶ %s %s" % [method, _log_params(params)])
	var result := handle_tool(method, params)
	if result.has("error"):
		print("[Muse Bridge] ✗ %s: %s" % [method, str(result["error"])])
	else:
		print("[Muse Bridge] ✓ %s done" % method)
	if command_id != "" and not result.has("error"):
		_applied_ids[command_id] = true
		_save_applied()
		_pending_known = maxi(_pending_known - 1, 0)
	if id != null:
		if result.has("error"):
			var err_msg := {"jsonrpc": "2.0", "id": id,
				"error": {"code": -32000, "message": str(result["error"])}}
			if command_id != "":
				err_msg["command_id"] = command_id
			_send(err_msg)
		else:
			var ok_msg := {"jsonrpc": "2.0", "id": id, "result": result}
			if command_id != "":
				ok_msg["command_id"] = command_id
			_send(ok_msg)


func _log_params(params: Dictionary) -> String:
	# One-line, truncated param summary for the Output panel; never log
	# secrets or whole file contents.
	var parts: Array = []
	for k in params:
		if str(k).to_lower() in ["token", "content", "code", "image_base64"]:
			parts.append("%s=<%d chars>" % [k, str(params[k]).length()])
		else:
			var v := str(params[k])
			if v.length() > 80:
				v = v.substr(0, 80) + "…"
			parts.append("%s=%s" % [k, v])
	return " ".join(parts)


# ---------------------------------------------------------------- tools

func handle_tool(method: String, params: Dictionary) -> Dictionary:
	match method:
		"ping":
			return {"pong": true, "engine": Engine.get_version_info().get("string", "")}
		"get_scene_tree":
			return _tool_get_scene_tree()
		"create_scene":
			return _tool_create_scene(params)
		"open_scene":
			return _tool_open_scene(params)
		"create_script":
			return _tool_create_script(params)
		"attach_script":
			return _tool_attach_script(params)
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
		"eval_gdscript":
			return _tool_eval_gdscript(params)
		"read_file":
			return _tool_read_file(params)
		"write_file":
			return _tool_write_file(params)
		"list_dir":
			return _tool_list_dir(params)
		"delete_file":
			return _tool_delete_file(params)
		"move_file":
			return _tool_move_file(params)
		"get_project_setting":
			return _tool_get_project_setting(params)
		"set_project_setting":
			return _tool_set_project_setting(params)
		"list_input_actions":
			return _tool_list_input_actions()
		"add_input_action":
			return _tool_add_input_action(params)
		"get_editor_log":
			return _tool_get_editor_log(params)
		"download_asset":
			return _tool_download_asset(params)
		_:
			return {"error": "unknown tool: " + method}


func _root() -> Node:
	# A scene created/opened by the tools wins (headless); in the editor
	# _created_root stays null and the edited scene root is used.
	if _created_root != null:
		return _created_root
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


func _valid_scene_path(path: String) -> bool:
	return path.begins_with("res://") and path.ends_with(".tscn") \
		and not path.contains("..")


func _ensure_parent_dir(path: String) -> void:
	var dir := path.get_base_dir()
	if dir != "" and dir != "res://":
		DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir))


func _tool_create_scene(params: Dictionary) -> Dictionary:
	# Create a brand-new scene, open it in the editor, and save it.
	# Params: root_type (default "Node2D"), root_name (default "Main"),
	# path (default "res://agent_scene.tscn"), overwrite (default false:
	# an existing file is opened instead of clobbered).
	var root_type := str(params.get("root_type", "Node2D"))
	var root_name := str(params.get("root_name", "Main"))
	var path := str(params.get("path", "res://agent_scene.tscn"))
	var overwrite := bool(params.get("overwrite", false))
	if not _valid_scene_path(path):
		return {"error": "path must be res://....tscn: " + path}
	if not ClassDB.class_exists(root_type) or not ClassDB.can_instantiate(root_type):
		return {"error": "cannot instantiate type: " + root_type}
	if FileAccess.file_exists(path) and not overwrite:
		var opened := _tool_open_scene({"path": path})
		if not opened.has("error"):
			opened["already"] = true
		return opened
	var node: Object = ClassDB.instantiate(root_type)
	if not (node is Node):
		return {"error": "type is not a Node: " + root_type}
	node.name = root_name
	_ensure_parent_dir(path)
	var packed := PackedScene.new()
	var err := packed.pack(node)
	if err != OK:
		node.free()
		return {"error": "pack failed: %d" % err}
	err = ResourceSaver.save(packed, path)
	if err != OK:
		node.free()
		return {"error": "save failed: %d" % err}
	if editor_interface != null:
		editor_interface.open_scene_from_path(path)
		_created_root = null
		node.free()
	else:
		# Headless: keep the created root so following tools edit it.
		node.scene_file_path = path
		_created_root = node
	return {"created": true, "path": path, "root_name": root_name,
		"root_type": root_type, "opened": editor_interface != null}


func _tool_open_scene(params: Dictionary) -> Dictionary:
	var path := str(params.get("path", ""))
	if not _valid_scene_path(path):
		return {"error": "path must be res://....tscn: " + path}
	if not FileAccess.file_exists(path):
		return {"error": "scene file not found: " + path}
	if editor_interface != null:
		editor_interface.open_scene_from_path(path)
		_created_root = null
		return {"opened": true, "path": path}
	var packed := load(path) as PackedScene
	if packed == null:
		return {"error": "cannot load scene: " + path}
	_created_root = packed.instantiate()
	return {"opened": true, "path": path,
		"root_name": _created_root.name, "root_type": _created_root.get_class()}


func _valid_script_path(path: String) -> bool:
	return path.begins_with("res://") and path.ends_with(".gd") \
		and not path.contains("..")


func _tool_create_script(params: Dictionary) -> Dictionary:
	# Write a GDScript file inside the project and reload it.
	# Params: path (res://....gd, required), content (required string).
	# Overwrites an existing file with the same content idempotently,
	# so a resent sync command is harmless.
	var path := str(params.get("path", ""))
	if not _valid_script_path(path):
		return {"error": "path must be res://....gd: " + path}
	if not params.has("content"):
		return {"error": "content is required"}
	var content := str(params.get("content", ""))
	_ensure_parent_dir(path)
	var fh := FileAccess.open(path, FileAccess.WRITE)
	if fh == null:
		return {"error": "cannot write script: %s (error %d)"
			% [path, FileAccess.get_open_error()]}
	fh.store_string(content)
	fh.close()
	# Reload in the editor / resource cache so attach_script and the
	# script editor see the new content immediately.
	if editor_interface != null:
		var fs: Object = editor_interface.get_resource_filesystem()
		if fs != null:
			fs.scan()
	var loaded: Resource = ResourceLoader.load(path, "GDScript",
		ResourceLoader.CACHE_MODE_REPLACE)
	return {"created": true, "path": path,
		"bytes": content.to_utf8_buffer().size(),
		"reloaded": loaded != null}


func _tool_attach_script(params: Dictionary) -> Dictionary:
	# Attach an existing GDScript to a node in the open scene.
	# Params: path (node path, "." for root), script_path (res://....gd).
	var script_path := str(params.get("script_path", ""))
	if not _valid_script_path(script_path):
		return {"error": "script_path must be res://....gd: " + script_path}
	if not FileAccess.file_exists(script_path):
		return {"error": "script file not found: " + script_path}
	var node := _find(str(params.get("path", ".")))
	if node == null:
		return {"error": "node not found: " + str(params.get("path", "."))}
	var script: Resource = ResourceLoader.load(script_path, "GDScript",
		ResourceLoader.CACHE_MODE_REPLACE)
	if script == null:
		return {"error": "cannot load script: " + script_path}
	var old_script: Variant = node.get_script()
	if old_script == script:
		return {"attached": true, "already": true,
			"path": str(params.get("path", ".")), "script_path": script_path}
	if undo_manager != null:
		undo_manager.create_action("Muse: attach script " + script_path.get_file())
		undo_manager.add_do_property(node, "script", script)
		undo_manager.add_undo_property(node, "script", old_script)
		undo_manager.commit_action()
	else:
		node.set_script(script)
	return {"attached": true, "path": str(params.get("path", ".")),
		"script_path": script_path}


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
	# Idempotent add: same parent + same name + same type = already applied.
	var existing := parent.get_node_or_null(NodePath(node.name))
	if existing != null and existing.get_class() == type:
		node.free()
		var props0: Dictionary = params.get("properties", {})
		for key0 in props0:
			existing.set(key0, _from_json(props0[key0]))
		return {"path": str(root.get_path_to(existing)), "name": existing.name,
			"type": type, "already": true}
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
		# Idempotent delete: already gone is success, not an error.
		return {"deleted": str(params.get("path", "")), "already": true}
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
	var img: Image = null
	if editor_interface != null:
		var base: Control = editor_interface.get_base_control()
		if base != null:
			img = base.get_viewport().get_texture().get_image()
	if img == null or img.is_empty():
		# Fallback: this node's viewport (running scene / headless may
		# still be empty; reported honestly below).
		img = get_viewport().get_texture().get_image()
	if img == null or img.is_empty():
		return {"error": "viewport image empty"}
	if img.get_width() > 960:
		img.resize(960, int(960.0 * img.get_height() / img.get_width()))
	var png := img.save_png_to_buffer()
	return {"format": "png", "width": img.get_width(),
		"height": img.get_height(),
		"base64": Marshalls.raw_to_base64(png)}


# ------------------------------------------------------- full powers v0.5.0
# SECURITY: eval_gdscript is arbitrary code execution in the editor by
# design, so future capabilities need no plugin update. The token is
# therefore full control: never share it or the pairing link.

const TEXT_EXTS := [".gd", ".tscn", ".tres", ".txt", ".md", ".json",
	".cfg", ".ini", ".csv", ".xml", ".shader", ".gdshader", ".godot",
	".import", ".uid", ".svg"]
const MAX_FILE_BYTES := 1000000


func _tool_eval_gdscript(params: Dictionary) -> Dictionary:
	# Params: code (GDScript statements; use `return value` to send a
	# result back; variables available: core, root, editor).
	var code := str(params.get("code", ""))
	if code.strip_edges() == "":
		return {"error": "code is required"}
	var indented := ""
	for line in code.split("\n"):
		indented += "\t" + line + "\n"
	var source := "extends RefCounted\n\nfunc run(core, root, editor):\n" + indented
	var script := GDScript.new()
	script.source_code = source
	var err := script.reload()
	if err != OK:
		return {"error": "eval compile failed: %d" % err}
	var obj: Object = script.new()
	var result: Variant = obj.call("run", self, _root(), editor_interface)
	return {"result": _to_json(result)}


func _valid_project_path(path: String, need_text_ext := false) -> bool:
	if not path.begins_with("res://") or path.contains("..") \
			or path.contains("\\"):
		return false
	if need_text_ext:
		var ok := false
		for ext in TEXT_EXTS:
			if path.to_lower().ends_with(ext):
				ok = true
				break
		if not ok:
			return false
	return true


func _tool_read_file(params: Dictionary) -> Dictionary:
	var path := str(params.get("path", ""))
	if not _valid_project_path(path, true):
		return {"error": "path must be a text file under res://: " + path}
	if not FileAccess.file_exists(path):
		return {"error": "file not found: " + path}
	var content := FileAccess.get_file_as_string(path)
	if content.to_utf8_buffer().size() > MAX_FILE_BYTES:
		return {"error": "file too large"}
	return {"path": path, "content": content,
		"bytes": content.to_utf8_buffer().size()}


func _tool_write_file(params: Dictionary) -> Dictionary:
	var path := str(params.get("path", ""))
	if not _valid_project_path(path, true):
		return {"error": "path must be a text file under res://: " + path}
	if path == "res://project.godot":
		return {"error": "use set_project_setting for project.godot"}
	if not params.has("content"):
		return {"error": "content is required"}
	var content := str(params.get("content", ""))
	if content.to_utf8_buffer().size() > MAX_FILE_BYTES:
		return {"error": "content too large"}
	_ensure_parent_dir(path)
	var fh := FileAccess.open(path, FileAccess.WRITE)
	if fh == null:
		return {"error": "cannot write: %s (error %d)"
			% [path, FileAccess.get_open_error()]}
	fh.store_string(content)
	fh.close()
	if editor_interface != null:
		var fs: Object = editor_interface.get_resource_filesystem()
		if fs != null:
			fs.scan()
	return {"written": true, "path": path,
		"bytes": content.to_utf8_buffer().size()}


func _tool_list_dir(params: Dictionary) -> Dictionary:
	var path := str(params.get("path", "res://"))
	if not _valid_project_path(path):
		return {"error": "path must be under res://: " + path}
	var dir := DirAccess.open(path)
	if dir == null:
		return {"error": "cannot open dir: " + path}
	var entries: Array = []
	dir.list_dir_begin()
	var name := dir.get_next()
	while name != "":
		if name != "." and name != "..":
			entries.append({"name": name, "dir": dir.current_is_dir()})
		name = dir.get_next()
	dir.list_dir_end()
	entries.sort_custom(func(a, b): return str(a["name"]) < str(b["name"]))
	return {"path": path, "entries": entries}


func _tool_delete_file(params: Dictionary) -> Dictionary:
	var path := str(params.get("path", ""))
	if not _valid_project_path(path) or path == "res://" \
			or path == "res://project.godot":
		return {"error": "refusing to delete: " + path}
	if not FileAccess.file_exists(path) \
			and not DirAccess.dir_exists_absolute(
				ProjectSettings.globalize_path(path)):
		return {"deleted": path, "already": true}
	var err := DirAccess.remove_absolute(ProjectSettings.globalize_path(path))
	if err != OK:
		return {"error": "delete failed: %d" % err}
	return {"deleted": path}


func _tool_move_file(params: Dictionary) -> Dictionary:
	var from_path := str(params.get("from", ""))
	var to_path := str(params.get("to", ""))
	if not _valid_project_path(from_path) or not _valid_project_path(to_path) \
			or from_path == "res://project.godot" \
			or to_path == "res://project.godot":
		return {"error": "paths must be inside res:// and not project.godot"}
	_ensure_parent_dir(to_path)
	var err := DirAccess.rename_absolute(
		ProjectSettings.globalize_path(from_path),
		ProjectSettings.globalize_path(to_path))
	if err != OK:
		return {"error": "move failed: %d" % err}
	return {"moved": true, "from": from_path, "to": to_path}


func _tool_get_project_setting(params: Dictionary) -> Dictionary:
	var key := str(params.get("key", ""))
	if key == "" or not ProjectSettings.has_setting(key):
		return {"error": "setting not found: " + key}
	return {"key": key, "value": _to_json(ProjectSettings.get_setting(key))}


func _tool_set_project_setting(params: Dictionary) -> Dictionary:
	var key := str(params.get("key", ""))
	if key == "" or not params.has("value"):
		return {"error": "key and value are required"}
	ProjectSettings.set_setting(key, _from_json(params.get("value")))
	var err := ProjectSettings.save()
	if err != OK:
		return {"error": "settings save failed: %d" % err}
	return {"key": key, "value": _to_json(ProjectSettings.get_setting(key)),
		"saved": true}


func _tool_list_input_actions() -> Dictionary:
	var actions: Array = []
	for action in InputMap.get_actions():
		var events: Array = []
		for event in InputMap.action_get_events(action):
			events.append(event.as_text())
		actions.append({"action": str(action), "events": events})
	return {"actions": actions}


func _tool_add_input_action(params: Dictionary) -> Dictionary:
	# Params: action, key (e.g. "Space", "W", "Left" via OS keycode name).
	var action := str(params.get("action", ""))
	var key_name := str(params.get("key", ""))
	if action == "":
		return {"error": "action is required"}
	if not InputMap.has_action(action):
		InputMap.add_action(action)
	if key_name != "":
		var keycode := OS.find_keycode_from_string(key_name)
		if keycode == KEY_NONE:
			return {"error": "unknown key name: " + key_name}
		var event := InputEventKey.new()
		event.physical_keycode = keycode
		if not InputMap.action_has_event(action, event):
			InputMap.action_add_event(action, event)
		# Persist into project settings like the editor does.
		var setting_key := "input/" + action
		var events: Array = []
		for ev in InputMap.action_get_events(action):
			events.append(ev)
		ProjectSettings.set_setting(setting_key,
			{"deadzone": 0.5, "events": events})
		ProjectSettings.save()
	return {"action": action, "key": key_name, "saved": true}


func _tool_get_editor_log(params: Dictionary) -> Dictionary:
	# Best effort: tail the engine log file (user://logs/godot.log).
	var max_lines := int(params.get("lines", 100))
	var candidates := ["user://logs/godot.log"]
	var log_path := str(ProjectSettings.get_setting(
		"debug/file_logging/log_path", ""))
	if log_path != "":
		candidates.push_front(log_path)
	for candidate in candidates:
		if FileAccess.file_exists(candidate):
			var lines := FileAccess.get_file_as_string(candidate).split("\n")
			var tail := lines.slice(maxi(lines.size() - max_lines, 0))
			return {"path": candidate, "lines": tail}
	return {"error": "no editor log file found (file logging may be off)",
		"tried": candidates}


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


# ---------------------------------------------------------- download_asset
# Fetch an asset or plugin from the web straight into the project, so
# the agent can add ready-made models/textures/addons without the user
# downloading and importing by hand. Params: url, path (res://...),
# unzip (bool: extract a .zip into path as a directory), timeout_sec.
# Synchronous HTTPClient poll loop: _handle_packet is sync, so this
# blocks the editor briefly; capped at MAX_DOWNLOAD_BYTES.

const MAX_DOWNLOAD_BYTES := 67108864  # 64 MB

func _tool_download_asset(params: Dictionary) -> Dictionary:
	var url := str(params.get("url", ""))
	var path := str(params.get("path", ""))
	var unzip := bool(params.get("unzip", false))
	var timeout_sec := clampf(float(params.get("timeout_sec", 60.0)), 5.0, 300.0)
	if not (url.begins_with("https://") or url.begins_with("http://")):
		return {"error": "url must start with https:// or http://"}
	if not _valid_project_path(path) or path == "res://" \
			or path == "res://project.godot":
		return {"error": "path must be a file/dir under res://: " + path}
	var fetched := _http_get_bytes(url, timeout_sec, 5)
	if fetched.has("error"):
		return fetched
	var bytes: PackedByteArray = fetched["bytes"]
	if unzip:
		return _extract_zip_bytes(bytes, path, url)
	_ensure_parent_dir(path)
	var fh := FileAccess.open(path, FileAccess.WRITE)
	if fh == null:
		return {"error": "cannot write: %s (error %d)"
			% [path, FileAccess.get_open_error()]}
	fh.store_buffer(bytes)
	fh.close()
	_scan_filesystem()
	return {"downloaded": true, "url": url, "path": path,
		"bytes": bytes.size(), "status": fetched["status"]}


func _scan_filesystem() -> void:
	if editor_interface != null:
		var fs: Object = editor_interface.get_resource_filesystem()
		if fs != null:
			fs.scan()


func _http_get_bytes(url: String, timeout_sec: float,
		redirects_left: int) -> Dictionary:
	# Parse scheme://host[:port]/path?query by hand (no URL class in GDScript).
	var scheme_end := url.find("://")
	var rest := url.substr(scheme_end + 3)
	var slash := rest.find("/")
	var authority := rest if slash == -1 else rest.substr(0, slash)
	var req_path := "/" if slash == -1 else rest.substr(slash)
	var use_tls := url.begins_with("https://")
	var host := authority
	var port := 443 if use_tls else 80
	var colon := authority.rfind(":")
	if colon != -1:
		host = authority.substr(0, colon)
		port = int(authority.substr(colon + 1))
	if host == "":
		return {"error": "cannot parse host from url: " + url}
	var client := HTTPClient.new()
	# Honor a proxy from the environment when present (desktop/CI);
	# on the phone these are unset and the connection is direct.
	var proxy_url := OS.get_environment(
		"https_proxy" if use_tls else "http_proxy")
	if proxy_url == "":
		proxy_url = OS.get_environment(
			"HTTPS_PROXY" if use_tls else "HTTP_PROXY")
	if proxy_url != "" and host not in ["localhost", "127.0.0.1", "::1"]:
		var p_rest := proxy_url.substr(proxy_url.find("://") + 3)
		var at := p_rest.rfind("@")
		if at != -1:
			p_rest = p_rest.substr(at + 1)
		var p_colon := p_rest.rfind(":")
		if p_colon != -1:
			var p_host := p_rest.substr(0, p_colon)
			var p_port := int(p_rest.substr(p_colon + 1))
			if use_tls:
				client.set_https_proxy(p_host, p_port)
			else:
				client.set_http_proxy(p_host, p_port)
	var err := client.connect_to_host(host, port,
		TLSOptions.client() if use_tls else null)
	if err != OK:
		return {"error": "connect failed: %d" % err}
	var deadline := Time.get_ticks_msec() + int(timeout_sec * 1000.0)
	while client.get_status() in [HTTPClient.STATUS_CONNECTING,
			HTTPClient.STATUS_RESOLVING]:
		client.poll()
		if Time.get_ticks_msec() > deadline:
			return {"error": "connect timeout: " + url}
		OS.delay_msec(10)
	if client.get_status() != HTTPClient.STATUS_CONNECTED:
		return {"error": "connect failed, status %d" % client.get_status()}
	err = client.request(HTTPClient.METHOD_GET, req_path,
		["User-Agent: muse-godot-bridge", "Accept: */*"])
	if err != OK:
		return {"error": "request failed: %d" % err}
	while client.get_status() == HTTPClient.STATUS_REQUESTING:
		client.poll()
		if Time.get_ticks_msec() > deadline:
			return {"error": "request timeout: " + url}
		OS.delay_msec(10)
	if not client.has_response():
		return {"error": "no response from: " + url}
	var status := client.get_response_code()
	if status in [301, 302, 303, 307, 308]:
		var headers := client.get_response_headers_as_dictionary()
		var location := ""
		for k in headers:
			if str(k).to_lower() == "location":
				location = str(headers[k])
		client.close()
		if location == "" or redirects_left <= 0:
			return {"error": "redirect without location or too many: %d" % status}
		if location.begins_with("/"):
			location = ("https://" if use_tls else "http://") \
				+ authority + location
		return _http_get_bytes(location, timeout_sec, redirects_left - 1)
	if status < 200 or status >= 300:
		return {"error": "http status %d for %s" % [status, url]}
	var total := 0
	var resp_headers := client.get_response_headers_as_dictionary()
	for k in resp_headers:
		if str(k).to_lower() == "content-length":
			total = int(resp_headers[k])
	print("[Muse Bridge] ⬇ downloading %s%s" % [url,
		" (%d bytes)" % total if total > 0 else ""])
	var body := PackedByteArray()
	var last_report := 0
	while client.get_status() == HTTPClient.STATUS_BODY:
		client.poll()
		var chunk := client.read_response_body_chunk()
		if chunk.size() > 0:
			body.append_array(chunk)
			# Progress from the plugin itself, in the Output panel:
			# every 10% when the size is known, else every 512 KB.
			var step := maxi(total / 10, 1) if total > 0 else 524288
			if body.size() - last_report >= step:
				last_report = body.size()
				if total > 0:
					print("[Muse Bridge] ⬇ %d%% (%d / %d bytes)"
						% [body.size() * 100 / total, body.size(), total])
				else:
					print("[Muse Bridge] ⬇ %d bytes…" % body.size())
			if body.size() > MAX_DOWNLOAD_BYTES:
				client.close()
				return {"error": "download exceeds 64 MB cap"}
		else:
			if Time.get_ticks_msec() > deadline:
				return {"error": "download timeout: " + url}
			OS.delay_msec(5)
	client.close()
	return {"bytes": body, "status": status}


func _extract_zip_bytes(bytes: PackedByteArray, dest_dir: String,
		url: String) -> Dictionary:
	# ZIPReader needs a file; stage under user:// then extract safely.
	var tmp := "user://bridge_download_tmp.zip"
	var fh := FileAccess.open(tmp, FileAccess.WRITE)
	if fh == null:
		return {"error": "cannot stage zip in user://"}
	fh.store_buffer(bytes)
	fh.close()
	var reader := ZIPReader.new()
	if reader.open(tmp) != OK:
		DirAccess.remove_absolute(ProjectSettings.globalize_path(tmp))
		return {"error": "downloaded file is not a readable zip"}
	if not dest_dir.ends_with("/"):
		dest_dir += "/"
	var extracted: Array = []
	var skipped: Array = []
	for entry in reader.get_files():
		var clean := entry.replace("\\", "/")
		# Zip-slip guard: no absolute paths, no .. segments, stay in res://.
		if clean.begins_with("/") or clean.split("/").has("..") \
				or clean.contains(":"):
			skipped.append(entry)
			continue
		if clean.ends_with("/"):
			continue
		var target := dest_dir + clean
		if not _valid_project_path(target) \
				or target == "res://project.godot":
			skipped.append(entry)
			continue
		_ensure_parent_dir(target)
		var out := FileAccess.open(target, FileAccess.WRITE)
		if out == null:
			skipped.append(entry)
			continue
		out.store_buffer(reader.read_file(entry))
		out.close()
		extracted.append(target)
	reader.close()
	DirAccess.remove_absolute(ProjectSettings.globalize_path(tmp))
	_scan_filesystem()
	print("[Muse Bridge] ⬇ unzipped %d files into %s (%d skipped)"
		% [extracted.size(), dest_dir, skipped.size()])
	return {"downloaded": true, "url": url, "path": dest_dir,
		"bytes": bytes.size(), "unzipped": true,
		"extracted": extracted, "skipped": skipped}
