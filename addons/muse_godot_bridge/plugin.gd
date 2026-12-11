@tool
extends EditorPlugin
## Muse-Godot Bridge editor plugin.
## Adds a small dock: server URL + token + connect button + status.
## The agent edits the open scene through the local Python bridge server;
## every edit goes through EditorUndoRedoManager, so Ctrl+Z undoes it.

const Core := preload("res://addons/muse_godot_bridge/bridge_core.gd")
const ErrorLogger := preload("res://addons/muse_godot_bridge/error_logger.gd")

var _core: Node
var _dock: VBoxContainer
var _url_edit: LineEdit
var _token_edit: LineEdit
var _status: Label
# In-editor chat (replaces the floating app): same /chat/* endpoints
# and token as the bridge server.
var _chat_box: VBoxContainer
var _chat_scroll: ScrollContainer
var _chat_input: LineEdit
var _chat_status: Label
var _chat_last_seq := 0
var _chat_seen := {}
var _http: HTTPRequest
var _activity: Label
var _activity_working := false
var _pulse := 0.0
var _error_logger: Logger
var _errors_seen := {}
var _errors_sent := 0
var _errors_window_start := 0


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
	var tabs := TabContainer.new()
	tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_dock.add_child(tabs)
	var conn_tab := VBoxContainer.new()
	conn_tab.name = "الاتصال"
	tabs.add_child(conn_tab)
	var chat_tab := VBoxContainer.new()
	chat_tab.name = "الدردشة"
	tabs.add_child(chat_tab)
	var title := Label.new()
	title.text = "Muse-Godot Bridge"
	conn_tab.add_child(title)

	_url_edit = LineEdit.new()
	_url_edit.text = "ws://127.0.0.1:8765"
	_url_edit.placeholder_text = "ws://127.0.0.1:8765"
	conn_tab.add_child(_url_edit)

	_token_edit = LineEdit.new()
	_token_edit.placeholder_text = "Token (same as server BRIDGE_TOKEN)"
	_token_edit.secret = true
	conn_tab.add_child(_token_edit)

	var btn := Button.new()
	btn.text = "Connect / Disconnect"
	btn.pressed.connect(_on_toggle)
	conn_tab.add_child(btn)

	_status = Label.new()
	_status.text = "Status: disconnected"
	_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	conn_tab.add_child(_status)

	var hint := Label.new()
	hint.text = "Start the Python server in Termux first.\nAuto-reconnects; queued commands sync in order.\nLocalhost only; never expose without a token."
	hint.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	conn_tab.add_child(hint)

	_error_logger = ErrorLogger.new()
	_error_logger.error_captured.connect(_on_error_captured)
	OS.add_logger(_error_logger)
	_build_chat_ui(chat_tab)
	add_control_to_dock(DOCK_SLOT_RIGHT_UL, _dock)
	_http = HTTPRequest.new()
	add_child(_http)
	# Restore last connection and auto-connect, so reopening the
	# project needs no manual Connect press.
	var es := EditorInterface.get_editor_settings()
	if es.has_setting("muse_bridge/url"):
		_url_edit.text = str(es.get_setting("muse_bridge/url"))
	if es.has_setting("muse_bridge/token"):
		_token_edit.text = str(es.get_setting("muse_bridge/token"))
	if _token_edit.text.strip_edges() != "":
		_on_toggle.call_deferred()
	print("[Muse Bridge] addon v0.6.0 loaded")
	var timer := Timer.new()
	timer.wait_time = 0.5
	timer.autostart = true
	timer.timeout.connect(_chat_poll)
	add_child(timer)


func _process(delta: float) -> void:
	if _activity_working and is_instance_valid(_activity):
		_pulse += delta * 4.0
		var dots := ".".repeat(1 + int(_pulse) % 3)
		_activity.modulate.a = 0.55 + 0.45 * absf(sin(_pulse))


func _exit_tree() -> void:
	if _error_logger != null:
		OS.remove_logger(_error_logger)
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
		var es := EditorInterface.get_editor_settings()
		es.set_setting("muse_bridge/url", _url_edit.text.strip_edges())
		es.set_setting("muse_bridge/token", _token_edit.text.strip_edges())
		_core.connect_bridge(_url_edit.text.strip_edges(), _token_edit.text.strip_edges())
	else:
		_core.disconnect_bridge()


# ------------------------------------------------------------- chat dock

func _http_base() -> String:
	var u := _url_edit.text.strip_edges()
	u = u.replace("wss://", "https://").replace("ws://", "http://")
	return u.trim_suffix("/")


func _chat_headers() -> PackedStringArray:
	var h := PackedStringArray(["Content-Type: application/json"])
	var tok := _token_edit.text.strip_edges()
	if tok != "":
		h.append("Authorization: Bearer " + tok)
	return h


func _build_chat_ui(parent: VBoxContainer) -> void:
	var chat_title := Label.new()
	chat_title.text = "Chat with Muse"
	parent.add_child(chat_title)
	_activity = Label.new()
	_activity.text = "○ خامل"
	_activity.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	parent.add_child(_activity)
	_chat_status = Label.new()
	_chat_status.text = "Chat: not connected"
	_chat_status.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	parent.add_child(_chat_status)
	_chat_scroll = ScrollContainer.new()
	_chat_scroll.custom_minimum_size = Vector2(0, 160)
	_chat_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_chat_box = VBoxContainer.new()
	_chat_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_chat_scroll.add_child(_chat_box)
	parent.add_child(_chat_scroll)
	var row := HBoxContainer.new()
	_chat_input = LineEdit.new()
	_chat_input.placeholder_text = "اكتب توجيهك هنا…"
	_chat_input.custom_minimum_size = Vector2(0, 44)
	_chat_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_chat_input.text_submitted.connect(func(_t: String) -> void: _chat_send())
	row.add_child(_chat_input)
	var send_btn := Button.new()
	send_btn.text = "➤"
	send_btn.tooltip_text = "Send"
	send_btn.pressed.connect(_chat_send)
	row.add_child(send_btn)
	var img_btn := Button.new()
	img_btn.text = "🖼"
	img_btn.tooltip_text = "Send image"
	img_btn.pressed.connect(_chat_pick_image)
	row.add_child(img_btn)
	var stop_btn := Button.new()
	stop_btn.text = "■"
	stop_btn.tooltip_text = "Stop pending reply"
	stop_btn.pressed.connect(_chat_stop)
	row.add_child(stop_btn)
	parent.add_child(row)


func _chat_append(role: String, text: String) -> void:
	var label := Label.new()
	label.text = ("أنت: " if role == "user" else ("⚠ " if role == "error" else "Muse: ")) + text
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_chat_box.add_child(label)
	await get_tree().process_frame
	_chat_scroll.scroll_vertical = int(_chat_scroll.get_v_scroll_bar().max_value)


func _chat_request(method: HTTPClient.Method, path: String,
		body: Dictionary, callback: Callable) -> void:
	if _http.get_http_client_status() != HTTPClient.STATUS_DISCONNECTED:
		return  # one request at a time; the poll timer retries
	var payload := "" if body.is_empty() else JSON.stringify(body)
	var err := _http.request(_http_base() + path, _chat_headers(),
		method, payload)
	if err != OK:
		_chat_status.text = "Chat: request failed (%d)" % err
		return
	var on_done := func(_result: int, code: int, _headers: PackedStringArray,
			data: PackedByteArray) -> void:
		callback.call(code, data)
	_http.request_completed.connect(on_done, CONNECT_ONE_SHOT)


func _chat_poll() -> void:
	if not _on:
		return
	_chat_request(HTTPClient.METHOD_GET,
		"/chat/messages?since=%d" % _chat_last_seq, {},
		func(code: int, data: PackedByteArray) -> void:
			if code != 200:
				_chat_status.text = "Chat: server error %d" % code
				return
			var parsed: Variant = JSON.parse_string(data.get_string_from_utf8())
			if typeof(parsed) != TYPE_DICTIONARY:
				return
			for m in parsed.get("messages", []):
				_chat_last_seq = maxi(_chat_last_seq, int(m.get("seq", 0)))
				var mid := str(m.get("id", ""))
				if _chat_seen.has(mid):
					continue
				_chat_seen[mid] = true
				_chat_append(str(m.get("role", "")), str(m.get("text", "")))
			var st: Dictionary = parsed.get("status", {})
			_chat_status.text = "Chat: " + (
				"Muse is watching ●" if st.get("watching", false)
				else "connected (no watch session)")
			_update_activity(st))


func _chat_send() -> void:
	var text := _chat_input.text.strip_edges()
	if text == "":
		return
	_chat_input.text = ""  # send several in a row; never wait for a reply
	_chat_request(HTTPClient.METHOD_POST, "/chat/messages",
		{"role": "user", "text": text},
		func(code: int, _data: PackedByteArray) -> void:
			if code != 200:
				_chat_status.text = "Chat: send failed (%d)" % code
			_chat_poll())


func _chat_stop() -> void:
	_chat_request(HTTPClient.METHOD_POST, "/chat/stop", {},
		func(code: int, _data: PackedByteArray) -> void:
			_chat_status.text = "Chat: stop sent" if code == 200 \
				else "Chat: stop failed (%d)" % code)


func _update_activity(st: Dictionary) -> void:
	var act: Dictionary = st.get("activity", {})
	var tool := str(act.get("tool", ""))
	var pending := int(st.get("pending", 0))
	var queued := int(st.get("queue_pending", 0))
	if tool != "" and tool != "<null>":
		_activity_working = true
		_activity.text = "● يعمل الآن: ينفذ " + tool
	elif queued > 0:
		_activity_working = true
		_activity.text = "● يعمل الآن: %d أمر في الانتظار" % queued
	elif pending > 0:
		_activity_working = true
		_activity.text = "◐ بانتظار رد Muse (%d رسالة)" % pending
	elif st.get("watching", false):
		_activity_working = false
		_activity.modulate.a = 1.0
		_activity.text = "◉ يترقب رسائلك"
	else:
		_activity_working = false
		_activity.modulate.a = 1.0
		_activity.text = "○ خامل (لا جلسة مراقبة)"


func _chat_pick_image() -> void:
	var dialog := EditorFileDialog.new()
	dialog.file_mode = EditorFileDialog.FILE_MODE_OPEN_FILE
	dialog.access = EditorFileDialog.ACCESS_FILESYSTEM
	dialog.filters = PackedStringArray(
		["*.png, *.jpg, *.jpeg, *.webp ; Images"])
	dialog.file_selected.connect(_chat_send_image)
	EditorInterface.get_base_control().add_child(dialog)
	dialog.popup_centered_ratio(0.8)


func _chat_send_image(path: String) -> void:
	var bytes := FileAccess.get_file_as_bytes(path)
	if bytes.is_empty():
		_chat_status.text = "Chat: cannot read image"
		return
	var ext := path.get_extension().to_lower()
	var mime := "image/png"
	if ext in ["jpg", "jpeg"]:
		mime = "image/jpeg"
	elif ext == "webp":
		mime = "image/webp"
	var text := _chat_input.text.strip_edges()
	_chat_input.text = ""
	_chat_request(HTTPClient.METHOD_POST, "/chat/messages",
		{"role": "user", "text": text,
		 "image_base64": Marshalls.raw_to_base64(bytes),
		 "image_mime": mime},
		func(code: int, _data: PackedByteArray) -> void:
			_chat_status.text = "Chat: image sent" if code == 200 \
				else "Chat: image failed (%d)" % code
			_chat_poll())


# ------------------------------------------------- automatic error capture

func _on_error_captured(text: String, _is_error: bool) -> void:
	# Driver/editor noise never reaches the agent or the chat.
	if "vulkan" in text.to_lower() or "fence_wait" in text or "window_placement" in text:
		return
	# Dedupe identical errors and cap forwarding at 10 per minute so a
	# broken scene cannot flood the chat; every error still shows here.
	var now := int(Time.get_unix_time_from_system())
	if now - _errors_window_start >= 60:
		_errors_window_start = now
		_errors_sent = 0
		_errors_seen.clear()
	var count := int(_errors_seen.get(text, 0)) + 1
	_errors_seen[text] = count
	print("[Muse Bridge] ⚠ captured: " + text)
	if count > 1:
		return  # already forwarded once this minute
	_chat_append("error", text)
	if not _on or _errors_sent >= 10:
		return
	_errors_sent += 1
	_chat_request(HTTPClient.METHOD_POST, "/chat/messages",
		{"role": "user",
		 "text": "[خطأ تلقائي من Godot] " + text},
		func(_code: int, _data: PackedByteArray) -> void: pass)
