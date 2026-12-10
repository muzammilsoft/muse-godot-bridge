#!/usr/bin/env python3
"""create_scene/open_scene end-to-end test (headless Godot 4.7.2).
Run: GODOT_BIN=/path/to/godot python3 test/run-create-scene-test.py"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJ = os.path.join(ROOT, "test", "test_project")
PORT, TOKEN = 18767, "create-scene-test-token"
BASE = f"http://127.0.0.1:{PORT}"
GODOT = os.environ.get("GODOT_BIN", "godot")
TMP = tempfile.mkdtemp(prefix="bridge-create-test-")
failures = 0
def check(name, cond, extra=""):
    global failures
    print(("PASS " if cond else "FAIL ") + name + (f" :: {extra}" if extra else ""))
    if not cond: failures += 1
def rpc(method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    req = urllib.request.Request(BASE + "/rpc", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + TOKEN}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as res: return json.load(res)
def health():
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=3) as res:
            return json.load(res)
    except Exception: return None
def wait_for(fn, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.3)
    return None
def main():
    addons = os.path.join(PROJ, "addons")
    shutil.rmtree(addons, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "addons"), addons)
    shutil.rmtree(os.path.join(PROJ, "created"), ignore_errors=True)
    env = {**os.environ, "BRIDGE_PORT": str(PORT), "BRIDGE_TOKEN": TOKEN,
           "BRIDGE_QUEUE_FILE": os.path.join(TMP, "q.json")}
    server = subprocess.Popen([sys.executable, os.path.join(ROOT, "server", "bridge_server.py")],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    godot = None
    try:
        wait_for(lambda: health() is not None, 10)
        genv = {**os.environ, "BRIDGE_URL": f"ws://127.0.0.1:{PORT}", "BRIDGE_TOKEN": TOKEN}
        godot = subprocess.Popen([GODOT, "--headless", "--path", PROJ], env=genv,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        check("plugin connected", bool(wait_for(lambda: (health() or {}).get("pluginConnected"))))
        r = rpc("create_scene", {"root_type": "Control", "root_name": "AgentMain",
            "path": "res://created/agent_main.tscn", "overwrite": True})
        check("create_scene Control root", r.get("result", {}).get("created") is True, json.dumps(r))
        r = rpc("add_node", {"parent_path": ".", "type": "Button", "name": "PlayButton",
                             "properties": {"text": "Play"}})
        check("add PlayButton", r.get("result", {}).get("name") == "PlayButton", json.dumps(r))
        tree = rpc("get_scene_tree")["result"]["tree"]
        check("tree root AgentMain/Control", tree["name"] == "AgentMain" and tree["type"] == "Control", json.dumps(tree))
        check("tree has PlayButton", [c["name"] for c in tree["children"]] == ["PlayButton"])
        r = rpc("save_scene", {"path": "res://created/agent_main.tscn"})
        check("save_scene", r.get("result", {}).get("saved") is True, json.dumps(r))
        tscn = open(os.path.join(PROJ, "created", "agent_main.tscn")).read()
        check("tscn has root+button+text", "AgentMain" in tscn and "PlayButton" in tscn and 'text = "Play"' in tscn, tscn)
        r = rpc("open_scene", {"path": "res://created/agent_main.tscn"})
        check("open_scene", r.get("result", {}).get("opened") is True, json.dumps(r))
        r = rpc("create_scene", {"path": "res://created/agent_main.tscn"})
        check("create existing opens instead (already)", r.get("result", {}).get("already") is True, json.dumps(r))
        r = rpc("open_scene", {"path": "res://nope.tscn"})
        check("open missing errors cleanly", "error" in r, json.dumps(r))
        r = rpc("create_scene", {"path": "/tmp/evil.tscn"})
        check("non-res path rejected", "error" in r, json.dumps(r))
    finally:
        if godot: godot.terminate()
        server.terminate()
        shutil.rmtree(os.path.join(PROJ, "created"), ignore_errors=True)
    print("CREATE SCENE TESTS", "OK" if failures == 0 else f"FAILED {failures}")
    return 1 if failures else 0
if __name__ == "__main__": sys.exit(main())
