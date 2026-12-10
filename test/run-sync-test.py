#!/usr/bin/env python3
"""Offline-sync end-to-end test (headless Godot 4.7.2).

Simulates the two real disconnections and proves ordered, exactly-once
sync after reconnect:

  A. Plugin offline, server up: 4 mutating commands accumulate in the
     server queue (add, set text=A, set text=B [last write wins], add 2nd).
     Godot starts -> plugin connects -> queue drains in order, once.
  B. Duplicate resend of an applied command_id: no second node.
  C. Server down (tunnel/phone unreachable), agent keeps working:
     command accumulates in the AGENT queue. Server restarts, plugin
     auto-reconnects by itself, agent flushes, command applies once.

Run: GODOT_BIN=/path/to/godot python3 test/run-sync-test.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJ = os.path.join(ROOT, "test", "test_project")
PORT = 18766
TOKEN = "sync-test-token"
BASE = f"http://127.0.0.1:{PORT}"
GODOT = os.environ.get("GODOT_BIN", "godot")
TMP = tempfile.mkdtemp(prefix="bridge-sync-test-")
SERVER_QUEUE = os.path.join(TMP, "server-queue.json")
AGENT_QUEUE = os.path.join(TMP, "agent-queue.json")

sys.path.insert(0, os.path.join(ROOT, "server"))
os.environ.update({"BRIDGE_URL": BASE, "BRIDGE_TOKEN": TOKEN,
                   "BRIDGE_AGENT_QUEUE": AGENT_QUEUE})
import agent_client  # noqa: E402

failures = 0


def check(name, cond, extra=""):
    global failures
    print(("PASS " if cond else "FAIL ") + name + (f" :: {extra}" if extra else ""))
    if not cond:
        failures += 1


def rpc(method, params=None, command_id=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    if command_id:
        body["command_id"] = command_id
    req = urllib.request.Request(
        BASE + "/rpc", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + TOKEN}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as res:
        return json.load(res)


def health():
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=3) as res:
            return json.load(res)
    except Exception:
        return None


def wait_for(fn, timeout=25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.3)
    return None


def start_server():
    env = {**os.environ, "BRIDGE_PORT": str(PORT), "BRIDGE_TOKEN": TOKEN,
           "BRIDGE_QUEUE_FILE": SERVER_QUEUE}
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "server", "bridge_server.py")],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    wait_for(lambda: health() is not None, 10)
    return proc


def start_godot():
    env = {**os.environ, "BRIDGE_URL": f"ws://127.0.0.1:{PORT}",
           "BRIDGE_TOKEN": TOKEN}
    return subprocess.Popen([GODOT, "--headless", "--path", PROJ], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)


def tree_names():
    result = rpc("get_scene_tree")["result"]["tree"]
    return [c["name"] for c in result["children"]]


def main():
    # Fresh addon copy into the test project.
    addons = os.path.join(PROJ, "addons")
    shutil.rmtree(addons, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "addons"), addons)

    server = start_server()
    godot = None
    try:
        check("server up, plugin offline, queue empty",
              health() == {"ok": True, "pluginConnected": False, "pending": 0},
              str(health()))

        # --- A: accumulate while plugin is offline -------------------
        queue = agent_client.AgentQueue(AGENT_QUEUE)
        cmds = [
            ("add_node", {"parent_path": ".", "type": "Button",
                          "name": "SyncButton",
                          "properties": {"text": "first"}}),
            ("set_property", {"path": "SyncButton", "property": "text",
                              "value": "A"}),
            ("set_property", {"path": "SyncButton", "property": "text",
                              "value": "B"}),
            ("add_node", {"parent_path": ".", "type": "Label",
                          "name": "SyncLabel",
                          "properties": {"text": "queued"}}),
        ]
        ids = []
        for method, params in cmds:
            result = agent_client.call(method, params, queue)
            ids.append(result["command_id"])
            check(f"queued while offline: {method}",
                  result.get("queued") is True, json.dumps(result))
        check("server queue holds 4 pending", health()["pending"] == 4,
              str(health()))
        check("agent queue holds 4 unacked", len(queue) == 4)

        # Read-only tools are not queued and fail fast offline.
        ro = rpc("get_scene_tree")
        check("read-only fails fast offline", "error" in ro, json.dumps(ro))

        # --- Godot starts: plugin connects, queue drains in order ----
        godot = start_godot()
        connected = wait_for(lambda: (health() or {}).get("pluginConnected"))
        check("plugin connected", bool(connected))
        drained = wait_for(lambda: health()["pending"] == 0)
        check("queue drained after reconnect", bool(drained), str(health()))

        names = tree_names()
        check("SyncButton applied exactly once", names.count("SyncButton") == 1,
              str(names))
        check("SyncLabel applied exactly once", names.count("SyncLabel") == 1,
              str(names))
        check("order preserved (button before label)",
              names.index("SyncButton") < names.index("SyncLabel"), str(names))
        text = rpc("get_property", {"path": "SyncButton",
                                    "property": "text"})["result"]["value"]
        check("last write wins (text=B)", text == "B", text)

        applied, remaining = agent_client.flush(queue)
        check("agent queue empties after acks", remaining == 0,
              f"applied={applied} remaining={remaining}")

        # --- B: duplicate resend of an applied command_id ------------
        dup = rpc("add_node", cmds[0][1], command_id=ids[0])
        check("duplicate command_id acknowledged, not re-applied",
              dup["result"].get("duplicate") is True, json.dumps(dup))
        check("still exactly one SyncButton",
              tree_names().count("SyncButton") == 1, str(tree_names()))

        # --- C: server down; agent keeps working; auto-reconnect -----
        server.terminate()
        server.wait(timeout=10)
        check("server down", health() is None)
        result = agent_client.call(
            "add_node", {"parent_path": ".", "type": "Button",
                         "name": "OfflineButton",
                         "properties": {"text": "from agent queue"}}, queue)
        check("queued in AGENT queue while server unreachable",
              result.get("queued") is True and result.get("where") == "agent",
              json.dumps(result))
        check("agent queue holds the offline command", len(queue) == 1)

        server = start_server()
        # Plugin must auto-reconnect by itself (no restart of Godot).
        reconnected = wait_for(lambda: (health() or {}).get("pluginConnected"),
                               timeout=30)
        check("plugin auto-reconnected after server restart",
              bool(reconnected), str(health()))

        applied, remaining = agent_client.flush(queue)
        check("agent flush applied offline command",
              applied == 1 and remaining == 0,
              f"applied={applied} remaining={remaining}")
        names = tree_names()
        check("OfflineButton applied exactly once",
              names.count("OfflineButton") == 1, str(names))
        check("server queue empty at end", health()["pending"] == 0,
              str(health()))
    finally:
        if godot:
            godot.terminate()
        server.terminate()
        shutil.rmtree(TMP, ignore_errors=True)

    print("ALL SYNC TESTS OK" if failures == 0 else f"{failures} FAILURES")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
