extends Logger
## Captures editor/game errors and warnings via OS.add_logger
## (Godot 4.5+). Emits one signal per distinct error; the plugin
## dedupes, shows them in the dock/Output, and forwards them to the
## agent through the chat channel so the user never copies errors.

signal error_captured(text: String, is_error: bool)


func _log_error(function: String, file: String, line: int, code: String,
		rationale: String, _editor_notify: bool, error_type: int,
		_script_backtraces: Array) -> void:
	var kind := "ERROR"
	if error_type == 1:
		kind = "WARNING"
	elif error_type == 2:
		kind = "SCRIPT ERROR"
	elif error_type == 3:
		kind = "SHADER ERROR"
	var msg := rationale if rationale != "" else code
	error_captured.emit("%s at %s:%d (%s): %s"
		% [kind, file, line, function, msg], error_type != 1)


func _log_message(_message: String, _error: bool) -> void:
	pass  # normal prints (incl. our own [Muse Bridge] log) are not errors
