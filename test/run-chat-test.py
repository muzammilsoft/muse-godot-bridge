#!/usr/bin/env python3
"""Chat channel test: concurrent messages, image, stop, watch, auth."""
import base64, concurrent.futures, json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error
PORT = 18765
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = "chat-test-token"
tmp = tempfile.mkdtemp()
env = dict(os.environ, BRIDGE_TOKEN=TOKEN, BRIDGE_PORT=str(PORT),
           BRIDGE_QUEUE_FILE=os.path.join(tmp, "queue.json"),
           BRIDGE_CHAT_FILE=os.path.join(tmp, "chat.json"))
server = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "..", "server", "bridge_server.py")],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def req(path, payload=None, token=TOKEN):
    r = urllib.request.Request(BASE + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(r, timeout=10) as res:
        return json.load(res)
try:
    for _ in range(50):
        try:
            if req("/health", token="")["ok"]: break
        except Exception: time.sleep(0.2)
    # two messages at the same time, neither waits for a reply
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        a, b = list(ex.map(lambda t: req("/chat/messages", {"role": "user", "text": t}),
                           ["ابنِ منصة", "وغيّر لون اللاعب"]))
    assert a["message"]["seq"] != b["message"]["seq"]
    assert req("/chat/status")["pending"] == 2
    # image message (1x1 png)
    png = base64.b64encode(bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")).decode()
    img = req("/chat/messages", {"role": "user", "text": "شوف الصورة",
                                 "image_base64": png, "image_mime": "image/png"})
    mid = img["message"]["id"]
    r = urllib.request.Request(BASE + "/chat/images/" + mid,
                               headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(r, timeout=10) as res:
        assert res.headers["Content-Type"] == "image/png"
        assert base64.b64encode(res.read()).decode() == png
    # oversize image rejected
    try:
        req("/chat/messages", {"role": "user", "image_base64": base64.b64encode(b"x" * (3*1024*1024+1)).decode(),
                               "image_mime": "image/png"})
        raise AssertionError("oversize accepted")
    except urllib.error.HTTPError as e:
        assert e.code == 400
    # bad token rejected
    try:
        req("/chat/status", token="wrong"); raise AssertionError("bad token accepted")
    except urllib.error.HTTPError as e:
        assert e.code == 401
    # watch session + agent reply answers one, stop cancels the rest
    assert req("/chat/watch", {"watching": True})["status"]["watching"] is True
    first = a["message"]["id"]
    req("/chat/messages", {"role": "agent", "text": "تم بناء المنصة", "reply_to": first})
    stopped = req("/chat/stop", {})
    assert stopped["stopped"]["cancelled"] == 2, stopped
    msgs = req("/chat/messages?since=0")["messages"]
    by_id = {m["id"]: m for m in msgs}
    assert by_id[first]["status"] == "answered"
    assert by_id[b["message"]["id"]]["status"] == "cancelled"
    assert by_id[mid]["status"] == "cancelled"
    assert req("/chat/status")["pending"] == 0
    # persistence across restart
    server.terminate(); server.wait(timeout=10)
    server = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "..", "server", "bridge_server.py")],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(50):
        try:
            if req("/health", token="")["ok"]: break
        except Exception: time.sleep(0.2)
    assert len(req("/chat/messages?since=0")["messages"]) == 4
    print("CHAT TESTS OK")
finally:
    server.terminate()
