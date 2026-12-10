import json, os, re, subprocess, sys, tempfile, urllib.request, urllib.error
tmp=tempfile.mkdtemp()
env=dict(os.environ, BRIDGE_TOKEN="pair-token", BRIDGE_PORT="18766",
 BRIDGE_QUEUE_FILE=tmp+"/q.json", BRIDGE_CHAT_FILE=tmp+"/c.json")
srv=subprocess.Popen([sys.executable, os.path.expanduser("~/workspace/muse-godot-bridge/server/bridge_server.py")],
 env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
code=None; link=None
for _ in range(20):
    line=srv.stdout.readline()
    m=re.search(r"pairing code \(one-time, 10 min\): ([0-9a-f]+)", line)
    if m: code=m.group(1)
    if "deep link:" in line: link=line.split("deep link:")[1].strip(); break
assert code and link and code in link, (code,link)
def post(path,payload,token=None):
    r=urllib.request.Request("http://127.0.0.1:18766"+path,data=json.dumps(payload).encode(),
      headers={"Content-Type":"application/json",**({"Authorization":"Bearer "+token} if token else {})},method="POST")
    with urllib.request.urlopen(r,timeout=10) as res: return json.load(res)
try:
    try:
        post("/chat/pair",{"code":"wrong"}); raise AssertionError("wrong code accepted")
    except urllib.error.HTTPError as e: assert e.code==403
    r=post("/chat/pair",{"code":code})
    assert r["paired"] and r["token"]=="pair-token" and r["server"].endswith(":18766"), r
    try:
        post("/chat/pair",{"code":code}); raise AssertionError("code reused")
    except urllib.error.HTTPError as e: assert e.code==403
    print("PAIRING TEST OK", link)
finally:
    srv.terminate()
