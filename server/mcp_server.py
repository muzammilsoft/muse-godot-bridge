#!/usr/bin/env python3
"""MCP (Model Context Protocol) stdio wrapper for the Muse-Godot Bridge.

Point any MCP client at:  python3 server/mcp_server.py
Forwards tool calls to the bridge server HTTP /rpc endpoint.
Env: BRIDGE_URL (default http://127.0.0.1:8765), BRIDGE_TOKEN (required).
Standard library only.
"""
import json
import os
import sys
import urllib.request

BASE = os.environ.get("BRIDGE_URL", "http://127.0.0.1:8765")
TOKEN = os.environ.get("BRIDGE_TOKEN", "")

TOOLS = [
    {"name": "ping", "description": "Check the Godot plugin connection.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_scene_tree",
     "description": "Read the open scene node tree (name, type, path, children).",
     "inputSchema": {"type": "object", "properties": {}}},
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
]


def call_bridge(method: str, params: dict):
    req = urllib.request.Request(
        BASE + "/rpc",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                         "params": params or {}}).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + TOKEN},
        method="POST")
    with urllib.request.urlopen(req, timeout=60) as res:
        data = json.load(res)
    if data.get("error"):
        raise RuntimeError(data["error"].get("message", "bridge error"))
    return data.get("result")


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
                                      "version": "0.1.0"}})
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
