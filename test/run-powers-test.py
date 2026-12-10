#!/usr/bin/env python3
"""Full-powers test (headless Godot 4.7.2): eval, files, settings,
input map, editor log, screenshot honesty.
Run: GODOT_BIN=/path/to/godot python3 test/run-powers-test.py"""
import json, os, shutil, subprocess, sys, tempfile, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT, TOKEN = 18769, "powers-test-token"
BASE = f"http://127.0.0.1:{PORT}"
GODOT = os.environ.get("GODOT_BIN", "godot")
TMP = tempfile.mkdtemp(prefix="bridge-powers-test-")
PROJ = os.path.join(TMP, "proj")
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
    with urllib.request.urlopen(req, timeout=25) as res: return json.load(res)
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
    shutil.copytree(os.path.join(ROOT, "test", "test_project"), PROJ)
    shutil.copytree(os.path.join(ROOT, "addons"), os.path.join(PROJ, "addons"))
    env = {**os.environ, "BRIDGE_PORT": str(PORT), "BRIDGE_TOKEN": TOKEN,
           "BRIDGE_QUEUE_FILE": os.path.join(TMP, "q.json"),
           "BRIDGE_CHAT_FILE": os.path.join(TMP, "c.json")}
    server = subprocess.Popen([sys.executable, os.path.join(ROOT, "server", "bridge_server.py")],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    godot = None
    try:
        wait_for(lambda: health() is not None, 10)
        genv = {**os.environ, "BRIDGE_URL": f"ws://127.0.0.1:{PORT}", "BRIDGE_TOKEN": TOKEN}
        godot = subprocess.Popen([GODOT, "--headless", "--path", PROJ], env=genv,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        check("plugin connected", bool(wait_for(lambda: (health() or {}).get("pluginConnected"))))
        r = rpc("eval_gdscript", {"code": "return 40 + 2"})
        check("eval returns value", r.get("result", {}).get("result") == 42, json.dumps(r))
        r = rpc("eval_gdscript", {"code": "var n = Node.new()\nn.name = 'EvalMade'\nroot.add_child(n)\nreturn root.get_child_count()"})
        check("eval edits scene", isinstance(r.get("result", {}).get("result"), int), json.dumps(r))
        r = rpc("eval_gdscript", {"code": "return broken syntax here"})
        check("eval compile error reported", "error" in r, json.dumps(r))
        r = rpc("write_file", {"path": "res://notes/hello.txt", "content": "مرحبا"})
        check("write_file", r.get("result", {}).get("written") is True, json.dumps(r))
        r = rpc("read_file", {"path": "res://notes/hello.txt"})
        check("read_file", r.get("result", {}).get("content") == "مرحبا", json.dumps(r))
        r = rpc("list_dir", {"path": "res://notes"})
        check("list_dir", any(e["name"] == "hello.txt" for e in r.get("result", {}).get("entries", [])), json.dumps(r))
        r = rpc("move_file", {"from": "res://notes/hello.txt", "to": "res://notes/moved.txt"})
        check("move_file", r.get("result", {}).get("moved") is True, json.dumps(r))
        r = rpc("delete_file", {"path": "res://notes/moved.txt"})
        check("delete_file", r.get("result", {}).get("deleted") == "res://notes/moved.txt", json.dumps(r))
        r = rpc("write_file", {"path": "res://../escape.txt", "content": "x"})
        check("path escape refused", "error" in r, json.dumps(r))
        r = rpc("delete_file", {"path": "res://project.godot"})
        check("project.godot delete refused", "error" in r, json.dumps(r))
        r = rpc("set_project_setting", {"key": "application/config/name", "value": "PowersTest"})
        check("set_project_setting", r.get("result", {}).get("saved") is True, json.dumps(r))
        r = rpc("get_project_setting", {"key": "application/config/name"})
        check("get_project_setting", r.get("result", {}).get("value") == "PowersTest", json.dumps(r))
        r = rpc("add_input_action", {"action": "jump_test", "key": "Space"})
        check("add_input_action", r.get("result", {}).get("saved") is True, json.dumps(r))
        r = rpc("list_input_actions")
        acts = {a["action"]: a["events"] for a in r.get("result", {}).get("actions", [])}
        check("list_input_actions has jump_test", "jump_test" in acts and len(acts["jump_test"]) > 0, json.dumps(acts.get("jump_test")))
        r = rpc("get_editor_log", {"lines": 20})
        check("get_editor_log honest", ("lines" in r.get("result", {})) or ("error" in r), json.dumps(r)[:200])
        r = rpc("screenshot")
        check("screenshot honest headless", ("base64" in r.get("result", {})) or ("error" in r), json.dumps(r)[:200])
        print("POWERS TESTS " + ("OK" if failures == 0 else f"FAILED {failures}"))
        return 1 if failures else 0
    finally:
        if godot: godot.terminate()
        server.terminate()
if __name__ == "__main__":
    sys.exit(main())
