extends Node2D
## Headless test harness: hosts the bridge core against this scene and
## connects to the Node server using env BRIDGE_URL / BRIDGE_TOKEN.

const Core := preload("res://addons/muse_godot_bridge/bridge_core.gd")

var pressed_count := 0


func _ready() -> void:
	var core = Core.new()
	add_child(core)
	core.root_provider = func() -> Node: return self
	var url := OS.get_environment("BRIDGE_URL")
	if url == "":
		url = "ws://127.0.0.1:8765"
	core.connect_bridge(url, OS.get_environment("BRIDGE_TOKEN"))
	print("BRIDGE TEST HARNESS READY")


func _on_button_pressed() -> void:
	pressed_count += 1
