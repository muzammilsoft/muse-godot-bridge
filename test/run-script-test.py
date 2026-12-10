#!/usr/bin/env python3
"""create_script/attach_script end-to-end test (headless Godot 4.7.2).
Run: GODOT_BIN=/path/to/godot python3 test/run-script-test.py"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJ = os.path.join(ROOT, "test", "test_project")
PORT, TOKEN = 18768, "script-test-token"
BASE = f"http://127.0.0.1:{PORT}"
GODOT = os.environ.get("GODOT_BIN", "godot")
TMP = tempfile.mkdtemp(prefix="bridge-script-test-")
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
PLAYER = """extends CharacterBody3D
## Simple parkour player: move, jump, respawn when falling into the void.
var speed := 6.0
var jump_velocity := 7.0
var gravity := 18.0
var spawn := Vector3(0, 2, 0)

func _physics_process(delta: float) -> void:
\tif not is_on_floor():
\t\tvelocity.y -= gravity * delta
\tif Input.is_action_just_pressed("ui_accept") and is_on_floor():
\t\tvelocity.y = jump_velocity
\tvar dir := Input.get_vector("ui_left", "ui_right", "ui_up", "ui_down")
\tvelocity.x = dir.x * speed
\tvelocity.z = dir.y * speed
\tmove_and_slide()
\tif global_position.y < -10.0:
\t\tglobal_position = spawn
\t\tvelocity = Vector3.ZERO
"""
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
        r = rpc("create_scene", {"root_type": "Node3D", "root_name": "Parkour",
            "path": "res://created/parkour_3d.tscn", "overwrite": True})
        check("create_scene Node3D", r.get("result", {}).get("created") is True, json.dumps(r))
        r = rpc("add_node", {"parent_path": ".", "type": "CharacterBody3D", "name": "Player"})
        check("add Player", r.get("result", {}).get("name") == "Player", json.dumps(r))
        r = rpc("create_script", {"path": "res://created/player.gd", "content": PLAYER})
        check("create_script", r.get("result", {}).get("created") is True, json.dumps(r))
        on_disk = open(os.path.join(PROJ, "created", "player.gd")).read()
        check("script file on disk", on_disk == PLAYER)
        r = rpc("attach_script", {"path": "Player", "script_path": "res://created/player.gd"})
        check("attach_script", r.get("result", {}).get("attached") is True, json.dumps(r))
        r = rpc("attach_script", {"path": "Player", "script_path": "res://created/player.gd"})
        check("attach again idempotent", r.get("result", {}).get("already") is True, json.dumps(r))
        r = rpc("save_scene", {"path": "res://created/parkour_3d.tscn"})
        check("save_scene", r.get("result", {}).get("saved") is True, json.dumps(r))
        tscn = open(os.path.join(PROJ, "created", "parkour_3d.tscn")).read()
        check("tscn references script", "player.gd" in tscn and "script = ExtResource" in tscn, tscn)
        check("tscn has Player", 'name="Player"' in tscn, tscn)
        r = rpc("create_script", {"path": "/tmp/evil.gd", "content": "extends Node\n"})
        check("non-res script rejected", "error" in r, json.dumps(r))
        r = rpc("create_script", {"path": "res://created/evil.txt", "content": "x"})
        check("non-gd rejected", "error" in r, json.dumps(r))
        r = rpc("attach_script", {"path": "Player", "script_path": "res://created/nope.gd"})
        check("attach missing errors cleanly", "error" in r, json.dumps(r))
        r = rpc("attach_script", {"path": "Ghost", "script_path": "res://created/player.gd"})
        check("attach to missing node errors", "error" in r, json.dumps(r))
    finally:
        if godot: godot.terminate()
        server.terminate()
        shutil.rmtree(os.path.join(PROJ, "created"), ignore_errors=True)
    print("SCRIPT TESTS", "OK" if failures == 0 else f"FAILED {failures}")
    return 1 if failures else 0
if __name__ == "__main__": sys.exit(main())
