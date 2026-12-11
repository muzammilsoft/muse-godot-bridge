#!/usr/bin/env python3
"""MCP (Model Context Protocol) stdio wrapper for the Muse-Godot Bridge.

Point any MCP client at:  python3 server/mcp_server.py
Forwards tool calls to the bridge server HTTP /rpc endpoint.
Env: BRIDGE_URL (default http://127.0.0.1:8765 — or the temporary tunnel
URL for the session), BRIDGE_TOKEN (required).
Mutating calls go through the agent-side persistent queue (agent_client.py):
if the phone/tunnel is unreachable they are kept, in order, and flushed on
reconnect; the tool result then says {"queued": true, ...}. Read-only
tools fail fast when offline. Standard library only.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_client  # noqa: E402

BASE = agent_client.BASE
TOKEN = agent_client.TOKEN
QUEUE = agent_client.AgentQueue()

TOOLS = [
    {"name": "ping", "description": "Check the Godot plugin connection.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_scene_tree",
     "description": "Read the open scene node tree (name, type, path, children).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "create_scene",
     "description": "Create a new scene with a root node, open it in the "
                    "editor and save it. Use when no scene is open.",
     "inputSchema": {"type": "object", "properties": {
         "root_type": {"type": "string",
                       "description": "Root class, default Node2D (or Control, Node3D)"},
         "root_name": {"type": "string", "description": "Default Main"},
         "path": {"type": "string",
                  "description": "res://....tscn, default res://agent_scene.tscn"},
         "overwrite": {"type": "boolean",
                       "description": "Default false: existing file is opened"}}}},
    {"name": "open_scene",
     "description": "Open an existing scene file in the editor by res:// path.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "create_script",
     "description": "Write a GDScript file (res://....gd) with the given "
                    "content and reload it in the editor.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "res://....gd"},
         "content": {"type": "string", "description": "Full GDScript source"}},
         "required": ["path", "content"]}},
    {"name": "attach_script",
     "description": "Attach an existing GDScript to a node in the open "
                    "scene. Undoable with Ctrl+Z.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string",
                  "description": 'Node path relative to scene root, "." for root'},
         "script_path": {"type": "string", "description": "res://....gd"}},
         "required": ["path", "script_path"]}},
    {"name": "add_node",
     "description": "Add a node to the open scene. Undoable with Ctrl+Z.",
     "inputSchema": {"type": "object", "properties": {
         "parent_path": {"type": "string",
                         "description": 'Path relative to scene root, "." for root'},
         "type": {"type": "string",
                  "description": "Godot class, e.g. Sprite2D, Button, CharacterBody3D"},
         "name": {"type": "string"},
         "properties": {"type": "object",
                        "description": 'Optional initial properties; Vector2/3 and '
                                       'Color as {"$type":"Vector2","x":0,"y":0}'}},
         "required": ["type"]}},
    {"name": "delete_node",
     "description": "Delete a node by path (not the root). Undoable.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}},
                     "required": ["path"]}},
    {"name": "set_property", "description": "Set a node property. Undoable.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "property": {"type": "string"}, "value": {}},
         "required": ["path", "property", "value"]}},
    {"name": "get_property", "description": "Read a node property.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "property": {"type": "string"}},
         "required": ["path", "property"]}},
    {"name": "connect_signal",
     "description": "Connect a signal to a method, persisted in the scene. Undoable.",
     "inputSchema": {"type": "object", "properties": {
         "from_path": {"type": "string"}, "signal": {"type": "string"},
         "to_path": {"type": "string"}, "method": {"type": "string"}},
         "required": ["from_path", "signal", "method"]}},
    {"name": "save_scene",
     "description": "Save the open scene (editor save, or pack to path).",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "run_scene", "description": "Play the current scene in the editor.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "stop_scene", "description": "Stop the playing scene.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "screenshot",
     "description": "Best-effort PNG screenshot of the editor viewport, base64.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "eval_gdscript",
     "description": "FULL POWER: run arbitrary GDScript in the editor "
                    "(variables: core, root, editor; return a value). "
                    "Token holder has full control; never share it.",
     "inputSchema": {"type": "object", "properties": {
         "code": {"type": "string"}}, "required": ["code"]}},
    {"name": "read_file", "description": "Read a text file under res://.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Write a text file under res://.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}},
         "required": ["path", "content"]}},
    {"name": "list_dir", "description": "List a project directory under res://.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}}}},
    {"name": "delete_file", "description": "Delete a file/dir inside res://.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "move_file", "description": "Move/rename inside res://.",
     "inputSchema": {"type": "object", "properties": {
         "from": {"type": "string"}, "to": {"type": "string"}},
         "required": ["from", "to"]}},
    {"name": "download_asset",
     "description": "Download an asset/plugin from a URL into res:// "
                    "(unzip=true extracts a zip into the path directory).",
     "inputSchema": {"type": "object", "properties": {
         "url": {"type": "string"}, "path": {"type": "string"},
         "unzip": {"type": "boolean"}},
         "required": ["url", "path"]}},
    {"name": "get_project_setting", "description": "Read a project setting.",
     "inputSchema": {"type": "object", "properties": {
         "key": {"type": "string"}}, "required": ["key"]}},
    {"name": "set_project_setting",
     "description": "Set and save a project setting.",
     "inputSchema": {"type": "object", "properties": {
         "key": {"type": "string"}, "value": {}},
         "required": ["key", "value"]}},
    {"name": "list_input_actions", "description": "List input actions and events.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "add_input_action",
     "description": "Add an input action, optionally bound to a key name.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string"}, "key": {"type": "string"}},
         "required": ["action"]}},
    {"name": "get_editor_log",
     "description": "Tail the editor/engine log file if present.",
     "inputSchema": {"type": "object", "properties": {
         "lines": {"type": "integer"}}}},
]


def call_bridge(method: str, params: dict):
    # Best-effort flush of anything queued from an earlier disconnection,
    # then the call itself (queued persistently if offline + mutating).
    try:
        agent_client.flush(QUEUE, wait_applied=False)
    except Exception:  # noqa: BLE001 - flush is best effort here
        pass
    return agent_client.call(method, params or {}, QUEUE)


def main():
    out = sys.stdout
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method, msg_id = msg.get("method", ""), msg.get("id")

        def reply(result):
            out.write(json.dumps({"jsonrpc": "2.0", "id": msg_id,
                                  "result": result}) + "\n")
            out.flush()

        def fail(message):
            out.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {
                "code": -32000, "message": message}}) + "\n")
            out.flush()

        try:
            if method == "initialize":
                reply({"protocolVersion": "2024-11-05",
                       "capabilities": {"tools": {}},
                       "serverInfo": {"name": "muse-godot-bridge",
                                      "version": "0.4.0"}})
            elif method == "notifications/initialized":
                pass
            elif method == "tools/list":
                reply({"tools": TOOLS})
            elif method == "tools/call":
                params = msg.get("params") or {}
                result = call_bridge(params.get("name", ""),
                                     params.get("arguments") or {})
                reply({"content": [{"type": "text",
                                     "text": json.dumps(result)}]})
            elif method == "ping":
                reply({})
            elif msg_id is not None:
                fail("unknown method: " + method)
        except Exception as exc:  # noqa: BLE001 - report to MCP client
            if method == "tools/call":
                reply({"content": [{"type": "text",
                                     "text": "Error: " + str(exc)}],
                       "isError": True})
            elif msg_id is not None:
                fail(str(exc))


if __name__ == "__main__":
    main()
