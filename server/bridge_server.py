#!/usr/bin/env python3
"""Muse-Godot Bridge server — Python standard library only, zero dependencies.

Why Python: AI agents write and debug Python far more reliably than Node,
and on a phone (Termux) Python is a single `pkg install python` with no
npm install step, no node_modules, and no native builds. The whole server
is this one file.

Direct connection + offline sync (v0.2.0)
-----------------------------------------
The agent talks to this server directly (localhost, or through a temporary
tunnel the user starts for the session and closes afterwards). Mutating
commands go through a PERSISTENT command queue on disk:

  - Every command carries a unique `command_id` (UUID). The agent-side
    client (agent_client.py) generates it and keeps its own persistent
    queue, so if the tunnel/phone is unreachable the agent keeps working
    in its own environment and flushes later, in order.
  - This server also persists its queue (BRIDGE_QUEUE_FILE). If the Godot
    plugin is disconnected, mutating commands are accepted, queued in
    order, and applied sequentially when the plugin reconnects.
  - Each command is acknowledged by the plugin. A command_id that was
    already applied is never applied twice: the server deduplicates by
    command_id, and the plugin keeps its own applied-id log, so a lost
    ack followed by a resend is safe (exactly-once effect).
  - Conflict rule (documented, deliberately simple): commands apply in
    queue order; for properties the last write wins; add/delete are
    idempotent by unique command_id and node path (adding an existing
    node / deleting a missing node is a no-op success, not an error).
  - Read-only tools (ping, get_scene_tree, get_property, screenshot) are
    never queued: they need the live editor and fail fast when offline.

Endpoints (same port):
  - WebSocket: the Godot editor plugin connects as a client with an
    `Authorization: Bearer <token>` handshake header. It auto-reconnects
    with backoff; on reconnect the server drains the queue in order and
    pushes bridge.status updates (syncing / connected + pending count).
  - POST /rpc : agent JSON-RPC, same Bearer token.
      {"jsonrpc":"2.0","id":1,"method":"add_node","params":{...},
       "command_id":"<uuid>"}        # command_id optional; server mints one
      Connected  -> waits for the plugin ack, returns the tool result.
      Offline    -> mutating: {"queued":true,"command_id":...,"position":n}
                    read-only: JSON-RPC error.
      Duplicate command_id -> returns the stored status/result, no re-apply.
  - GET /commands/<command_id> : status of one command (token required).
  - GET /queue : pending/applied summary (token required).
  - GET /health -> {"ok":true,"pluginConnected":bool,"pending":n}

Security: binds to 127.0.0.1 by default and refuses to start without
BRIDGE_TOKEN. Never expose it to the internet directly and never leave a
tunnel open: start the tunnel for the work session, close it after. The
token is required on every endpoint and on the WebSocket handshake.

Usage:
  BRIDGE_TOKEN=$(python3 -c 'import secrets;print(secrets.token_hex(16))') \
      python3 bridge_server.py
"""
import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get("BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
TOKEN = os.environ.get("BRIDGE_TOKEN", "")
TIMEOUT = float(os.environ.get("BRIDGE_TIMEOUT_SEC", "30"))
QUEUE_FILE = os.environ.get(
    "BRIDGE_QUEUE_FILE",
    os.path.join(os.path.expanduser("~"), ".muse-godot-bridge", "queue.json"))
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

MUTATING = {"create_scene", "open_scene", "create_script", "attach_script", "add_node", "delete_node", "set_property", "connect_signal",
            "save_scene", "run_scene", "stop_scene"}
READONLY = {"ping", "get_scene_tree", "get_property", "screenshot"}

if not TOKEN:
    print("[bridge] BRIDGE_TOKEN is not set. Refusing to start without a token.",
          file=sys.stderr)
    print("[bridge] Example: BRIDGE_TOKEN=$(python3 -c "
          "'import secrets;print(secrets.token_hex(16))') python3 bridge_server.py",
          file=sys.stderr)
    sys.exit(1)


def token_ok(given: str) -> bool:
    return bool(given) and hmac.compare_digest(given, TOKEN)


class CommandQueue:
    """Persistent, ordered, deduplicated command queue.

    Entry: {command_id, seq, method, params, status, result, error, ts}
    status: queued -> sent -> applied | failed. On server restart any
    'sent' entry returns to 'queued' (its ack may have been lost; the
    plugin's applied-id log makes the resend exactly-once).
    """

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.entries = []          # ordered by seq
        self.by_id = {}
        self.next_seq = 1
        self._load()

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return
        for entry in data.get("entries", []):
            if entry.get("status") == "sent":
                entry["status"] = "queued"
            self.entries.append(entry)
            self.by_id[entry["command_id"]] = entry
        self.next_seq = int(data.get("next_seq", len(self.entries) + 1))

    def _save_locked(self):
        # Keep the last 500 finished entries for dedupe; never drop pending.
        pending = [e for e in self.entries if e["status"] in ("queued", "sent")]
        finished = [e for e in self.entries if e["status"] not in ("queued", "sent")]
        keep = sorted(pending + finished[-500:], key=lambda e: e["seq"])
        self.entries = keep
        self.by_id = {e["command_id"]: e for e in keep}
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"next_seq": self.next_seq, "entries": keep}, fh)
        os.replace(tmp, self.path)

    def enqueue(self, command_id, method, params):
        """Returns (entry, is_duplicate)."""
        with self.lock:
            existing = self.by_id.get(command_id)
            if existing is not None:
                return existing, True
            entry = {"command_id": command_id, "seq": self.next_seq,
                     "method": method, "params": params or {},
                     "status": "queued", "result": None, "error": None,
                     "ts": time.time()}
            self.next_seq += 1
            self.entries.append(entry)
            self.by_id[command_id] = entry
            self._save_locked()
            return entry, False

    def next_queued(self):
        with self.lock:
            for entry in self.entries:
                if entry["status"] == "queued":
                    entry["status"] = "sent"
                    self._save_locked()
                    return entry
            return None

    def finish(self, command_id, result=None, error=None):
        with self.lock:
            entry = self.by_id.get(command_id)
            if entry is None:
                return None
            entry["status"] = "failed" if error else "applied"
            entry["result"] = result
            entry["error"] = error
            self._save_locked()
            return entry

    def requeue_sent(self):
        """Plugin dropped mid-flight: unacked 'sent' commands go back."""
        with self.lock:
            changed = False
            for entry in self.entries:
                if entry["status"] == "sent":
                    entry["status"] = "queued"
                    changed = True
            if changed:
                self._save_locked()

    def pending_count(self):
        with self.lock:
            return sum(1 for e in self.entries
                       if e["status"] in ("queued", "sent"))

    def position(self, command_id):
        with self.lock:
            pos = 0
            for entry in self.entries:
                if entry["status"] in ("queued", "sent"):
                    pos += 1
                    if entry["command_id"] == command_id:
                        return pos
            return 0

    def get(self, command_id):
        with self.lock:
            entry = self.by_id.get(command_id)
            return dict(entry) if entry else None

    def summary(self):
        with self.lock:
            return {"pending": self.pending_count_locked(),
                    "entries": [dict(e) for e in self.entries[-50:]]}

    def pending_count_locked(self):
        return sum(1 for e in self.entries if e["status"] in ("queued", "sent"))


QUEUE = CommandQueue(QUEUE_FILE)


class PluginLink:
    """The single connected Godot plugin over WebSocket + queue drainer."""

    def __init__(self):
        self.sock = None
        self.send_lock = threading.Lock()
        self.pending = {}          # req id -> [Event, box] (read-only calls)
        self.pending_lock = threading.Lock()
        self.next_id = 1
        self.drain_lock = threading.Lock()
        self.waiters = {}          # command_id -> [Event, ...]
        self.waiters_lock = threading.Lock()

    @property
    def connected(self) -> bool:
        return self.sock is not None

    def attach(self, sock):
        old, self.sock = self.sock, sock
        if old is not None and old is not sock:
            try:
                old.close()
            except OSError:
                pass
        print("[bridge] Godot plugin connected", flush=True)
        threading.Thread(target=self._drain, daemon=True).start()

    def drop(self, sock):
        if self.sock is sock:
            self.sock = None
            print("[bridge] Godot plugin disconnected; "
                  f"{QUEUE.pending_count()} command(s) pending", flush=True)
            QUEUE.requeue_sent()
            with self.pending_lock:
                pending, self.pending = self.pending, {}
            for event, box in pending.values():
                box["error"] = "plugin disconnected"
                event.set()

    def _send_text(self, text: str):
        payload = text.encode("utf-8")
        if len(payload) < 126:
            header = struct.pack("!BB", 0x81, len(payload))
        elif len(payload) < 65536:
            header = struct.pack("!BBH", 0x81, 126, len(payload))
        else:
            header = struct.pack("!BBQ", 0x81, 127, len(payload))
        with self.send_lock:
            if self.sock is None:
                raise ConnectionError("plugin not connected")
            self.sock.sendall(header + payload)

    def push_status(self):
        if not self.connected:
            return
        pending = QUEUE.pending_count()
        state = "syncing" if pending else "connected"
        try:
            self._send_text(json.dumps(
                {"jsonrpc": "2.0", "method": "bridge.status",
                 "params": {"state": state, "pending": pending}}))
        except OSError:
            pass

    def _drain(self):
        """Apply queued commands in order, one ack at a time."""
        if not self.drain_lock.acquire(blocking=False):
            return
        try:
            while self.connected:
                entry = QUEUE.next_queued()
                if entry is None:
                    break
                self.push_status()
                ack = threading.Event()
                with self.waiters_lock:
                    self.waiters.setdefault(entry["command_id"], []).append(ack)
                try:
                    self._send_text(json.dumps(
                        {"jsonrpc": "2.0", "id": "cmd:" + entry["command_id"],
                         "method": entry["method"], "params": entry["params"],
                         "command_id": entry["command_id"],
                         "seq": entry["seq"]}))
                except OSError:
                    QUEUE.requeue_sent()
                    break
                # Wait for the plugin ack. If the plugin drops, drop()
                # requeues 'sent' entries and this wait times out / the
                # entry is no longer 'sent', so we stop draining.
                deadline = time.time() + TIMEOUT
                while not ack.wait(0.25):
                    current = QUEUE.get(entry["command_id"])
                    if current is None or current["status"] != "sent":
                        break
                    if time.time() > deadline:
                        QUEUE.requeue_sent()
                        print(f"[bridge] ack timeout for {entry['method']} "
                              f"({entry['command_id']}); will resend on "
                              "reconnect", flush=True)
                        break
                current = QUEUE.get(entry["command_id"])
                if current and current["status"] == "sent":
                    break  # still unacked; do not run ahead of order
            self.push_status()
        finally:
            self.drain_lock.release()
            # New commands may have arrived while draining.
            if self.connected and QUEUE.pending_count():
                threading.Thread(target=self._drain, daemon=True).start()

    def submit(self, method, params, command_id=None, wait=True):
        """Agent entry point. Returns a result dict for the RPC reply."""
        command_id = command_id or uuid.uuid4().hex
        if method in READONLY or method not in MUTATING:
            # Read-only and unknown tools need the live editor; never queue.
            return self._call_live(method, params)
        entry, duplicate = QUEUE.enqueue(command_id, method, params)
        if entry["status"] == "applied":
            return {"command_id": command_id, "applied": True,
                    "duplicate": True, "result": entry["result"]}
        if entry["status"] == "failed":
            raise RuntimeError(entry["error"] or "command failed")
        if self.connected:
            threading.Thread(target=self._drain, daemon=True).start()
            self.push_status()
        if not wait:
            return {"command_id": command_id, "queued": True,
                    "duplicate": duplicate,
                    "position": QUEUE.position(command_id)}
        if not self.connected:
            return {"command_id": command_id, "queued": True,
                    "duplicate": duplicate,
                    "position": QUEUE.position(command_id),
                    "note": "plugin offline; will apply in order on reconnect"}
        # Connected: wait for this command's ack (bounded).
        ack = threading.Event()
        with self.waiters_lock:
            self.waiters.setdefault(command_id, []).append(ack)
        deadline = time.time() + TIMEOUT + 5
        while time.time() < deadline:
            current = QUEUE.get(command_id)
            if current["status"] == "applied":
                return current["result"]
            if current["status"] == "failed":
                raise RuntimeError(current["error"] or "command failed")
            if not self.connected:
                return {"command_id": command_id, "queued": True,
                        "position": QUEUE.position(command_id),
                        "note": "connection dropped; command kept in queue"}
            ack.wait(0.25)
        return {"command_id": command_id, "queued": True,
                "position": QUEUE.position(command_id),
                "note": "still applying; poll /commands/<command_id>"}

    def _call_live(self, method, params):
        if not self.connected:
            raise RuntimeError(
                "Godot plugin not connected (read-only tools are not queued). "
                "Open Godot, enable the Muse Bridge plugin, press Connect.")
        with self.pending_lock:
            req_id = self.next_id
            self.next_id += 1
            event, box = threading.Event(), {}
            self.pending[req_id] = (event, box)
        try:
            self._send_text(json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method,
                 "params": params or {}}))
        except OSError as exc:
            with self.pending_lock:
                self.pending.pop(req_id, None)
            raise RuntimeError(f"send to plugin failed: {exc}") from exc
        if not event.wait(TIMEOUT):
            with self.pending_lock:
                self.pending.pop(req_id, None)
            raise RuntimeError(f"plugin call timed out: {method}")
        if "error" in box:
            raise RuntimeError(box["error"])
        return box.get("result")

    def handle_message(self, text: str):
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if msg.get("method") == "bridge.hello":
            print("[bridge] Godot plugin hello:",
                  json.dumps(msg.get("params") or {}), flush=True)
            threading.Thread(target=self._drain, daemon=True).start()
            self.push_status()
            return
        command_id = msg.get("command_id")
        if command_id:
            # Plugin ack for a queued command: exactly-once bookkeeping.
            if msg.get("error"):
                QUEUE.finish(command_id,
                             error=msg["error"].get("message", "plugin error"))
            else:
                QUEUE.finish(command_id, result=msg.get("result"))
            with self.waiters_lock:
                waiters = self.waiters.pop(command_id, [])
            for event in waiters:
                event.set()
            self.push_status()
            return
        req_id = msg.get("id")
        with self.pending_lock:
            entry = self.pending.pop(req_id, None)
        if entry is None:
            return
        event, box = entry
        if msg.get("error"):
            box["error"] = msg["error"].get("message", "plugin error")
        else:
            box["result"] = msg.get("result")
        event.set()


LINK = PluginLink()


def _recv_exact(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("socket closed")
        data += chunk
    return data


def ws_loop(sock):
    """Minimal RFC 6455 reader: text frames, ping/pong, close."""
    fragments = []
    try:
        while True:
            b0, b1 = _recv_exact(sock, 2)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", _recv_exact(sock, 2))[0]
            elif length == 127:
                length = struct.unpack("!Q", _recv_exact(sock, 8))[0]
            mask = _recv_exact(sock, 4) if masked else None
            payload = bytearray(_recv_exact(sock, length)) if length else bytearray()
            if mask:
                for i in range(len(payload)):
                    payload[i] ^= mask[i % 4]
            if opcode == 0x8:                      # close
                break
            if opcode == 0x9:                      # ping -> pong
                with LINK.send_lock:
                    sock.sendall(struct.pack("!BB", 0x8A, len(payload)) + payload)
                continue
            if opcode == 0xA:                      # pong
                continue
            if opcode in (0x1, 0x0):               # text / continuation
                fragments.append(bytes(payload))
                if fin:
                    LINK.handle_message(b"".join(fragments).decode("utf-8", "replace"))
                    fragments = []
    except (ConnectionError, OSError):
        pass
    finally:
        LINK.drop(sock)
        try:
            sock.close()
        except OSError:
            pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):  # keep the Termux console clean
        pass

    def _send_json(self, code: int, obj: dict):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(body)

    def _bearer(self) -> str:
        auth = self.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else ""

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"ok": True,
                                  "pluginConnected": LINK.connected,
                                  "pending": QUEUE.pending_count()})
            return
        if not token_ok(self._bearer()):
            self._send_json(401, {"error": "bad or missing token"})
            return
        if self.path == "/queue":
            self._send_json(200, QUEUE.summary())
        elif self.path.startswith("/commands/"):
            entry = QUEUE.get(self.path[len("/commands/"):])
            if entry is None:
                self._send_json(404, {"error": "unknown command_id"})
            else:
                self._send_json(200, entry)
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/rpc":
            self._send_json(404, {"error": "not found"})
            return
        if not token_ok(self._bearer()):
            self._send_json(401, {"error": "bad or missing token"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > 5_000_000:
            self._send_json(413, {"error": "body too large"})
            return
        try:
            rpc = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._send_json(400, {"error": "invalid JSON"})
            return
        try:
            result = LINK.submit(rpc.get("method", ""), rpc.get("params") or {},
                                 command_id=rpc.get("command_id"),
                                 wait=rpc.get("wait", True))
            self._send_json(200, {"jsonrpc": "2.0", "id": rpc.get("id"),
                                  "result": result})
        except RuntimeError as exc:
            self._send_json(200, {"jsonrpc": "2.0", "id": rpc.get("id"),
                                  "error": {"code": -32000, "message": str(exc)}})

    def handle_one_request(self):
        # Intercept the WebSocket upgrade before normal HTTP handling.
        self.raw_requestline = self.rfile.readline(65537)
        if not self.raw_requestline:
            self.close_connection = True
            return
        if not self.parse_request():
            return
        if (self.headers.get("Upgrade", "").lower() == "websocket"
                and self.headers.get("Sec-WebSocket-Key")):
            self._handle_upgrade()
            self.close_connection = True
            return
        method = getattr(self, "do_" + self.command, None)
        if method is None:
            self.send_error(501)
            return
        method()
        self.wfile.flush()

    def _handle_upgrade(self):
        if not token_ok(self._bearer()):
            body = b"unauthorized"
            self.send_response(401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        accept = base64.b64encode(hashlib.sha1(
            (self.headers["Sec-WebSocket-Key"] + WS_GUID).encode()).digest()
        ).decode()
        self.wfile.write(
            ("HTTP/1.1 101 Switching Protocols\r\n"
             "Upgrade: websocket\r\nConnection: Upgrade\r\n"
             f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        self.wfile.flush()
        sock = self.connection
        LINK.attach(sock)
        ws_loop(sock)  # blocks this handler thread for the plugin's lifetime


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    print(f"[bridge] listening on http://{HOST}:{PORT} (plugin ws + agent /rpc)",
          flush=True)
    print(f"[bridge] token required; bound to {HOST} only.", flush=True)
    print(f"[bridge] persistent queue: {QUEUE_FILE} "
          f"({QUEUE.pending_count()} pending)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[bridge] stopped")


if __name__ == "__main__":
    main()
