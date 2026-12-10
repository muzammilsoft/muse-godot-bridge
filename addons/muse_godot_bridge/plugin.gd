@tool
extends EditorPlugin
## Muse-Godot Bridge editor plugin.
## Adds a small dock: server URL + token + connect button + status.
## The agent edits the open scene through the local Python bridge server;
## every edit goes through EditorUndoRedoManager, so Ctrl+Z undoes it.

const Core := preload("res://addons/muse_godot_bridge/bridge_core.gd")

var _core: Node
var _dock: VBoxContainer
var _url_edit: LineEdit
var _token_edit: LineEdit
var _status: Label


func _enter_tree() -> void:
	_core = Core.new()
	_core.name = "MuseBridgeCore"
	add_child(_core)
	_core.root_provider = func() -> Node:
		return EditorInterface.get_edited_scene_root()
	_core.undo_manager = get_undo_redo()
	_core.editor_interface = EditorInterface
	_core.status_changed.connect(func(text: String) -> void:
		if is_instance_valid(_status):
			_status.text = "Status: " + text)

	_dock = VBoxContainer.new()
	_dock.name = "Muse Bridge"
	var title := Label.new()
	title.text = "Muse-Godot Bridge"
	_dock.add_child(title)

	_url_edit = LineEdit.new()
	_url_edit.text = "ws://127.0.0.1:8765"
	_url_edit.placeholder_text = "ws://127.0.0.1:8765"
	_dock.add_child(_url_edit)

	_token_edit = LineEdit.new()
	_token_edit.placeholder_text = "Token (same as server BRIDGE_TOKEN)"
	_token_edit.secret = true
	_dock.add_child(_token_edit)

	var btn := Button.new()
	btn.text = "Connect / Disconnect"
	btn.pressed.connect(_on_toggle)
	_dock.add_child(btn)

	_status = Label.new()
	_status.text = "Status: disconnected"
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_dock.add_child(_status)

	var hint := Label.new()
	hint.text = "Start the Python server in Termux first.\nAuto-reconnects; queued commands sync in order.\nLocalhost only; never expose without a token."
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_dock.add_child(hint)

	add_control_to_dock(DOCK_SLOT_RIGHT_UL, _dock)


func _exit_tree() -> void:
	if is_instance_valid(_dock):
		remove_control_from_docks(_dock)
		_dock.queue_free()
	if is_instance_valid(_core):
		_core.disconnect_bridge()
		_core.queue_free()


var _on := false


func _on_toggle() -> void:
	_on = not _on
	if _on:
		_status.text = "Status: connecting..."
		_core.connect_bridge(_url_edit.text.strip_edges(), _token_edit.text.strip_edges())
	else:
		_core.disconnect_bridge()
