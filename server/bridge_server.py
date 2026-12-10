#!/usr/bin/env python3
"""Muse-Godot Bridge server — Python standard library only, zero dependencies.

Why Python: AI agents write and debug Python far more reliably than Node,
and on a phone (Termux) Python is a single `pkg install python` with no
npm install step, no node_modules, and no native builds. The whole server
is this one file.

Endpoints (same port):
  - WebSocket: the Godot editor plugin connects as a client with an
    `Authorization: Bearer <token>` handshake header.
  - POST /rpc : agent JSON-RPC, same Bearer token.
      {"jsonrpc":"2.0","id":1,"method":"get_scene_tree","params":{}}
  - GET /health -> {"ok": true, "pluginConnected": bool}

Security: binds to 127.0.0.1 by default and refuses to start without
BRIDGE_TOKEN. Never expose it to the internet directly; if you need
remote access use a secure tunnel you control, token still required.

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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = os.environ.get("BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
TOKEN = os.environ.get("BRIDGE_TOKEN", "")
TIMEOUT = float(os.environ.get("BRIDGE_TIMEOUT_SEC", "30"))
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

if not TOKEN:
    print("[bridge] BRIDGE_TOKEN is not set. Refusing to start without a token.",
          file=sys.stderr)
    print("[bridge] Example: BRIDGE_TOKEN=$(python3 -c "
          "'import secrets;print(secrets.token_hex(16))') python3 bridge_server.py",
          file=sys.stderr)
    sys.exit(1)


def token_ok(given: str) -> bool:
    return bool(given) and hmac.compare_digest(given, TOKEN)


class PluginLink:
    """The single connected Godot plugin over WebSocket."""

    def __init__(self):
        self.sock = None
        self.send_lock = threading.Lock()
        self.pending = {}          # id -> [Event, result, error]
        self.pending_lock = threading.Lock()
        self.next_id = 1

    @property
    def connected(self) -> bool:
        return self.sock is not None

    def attach(self, sock):
        old, self.sock = self.sock, sock
        if old is not None:
            try:
                old.close()
            except OSError:
                pass
        print("[bridge] Godot plugin connected", flush=True)

    def drop(self, sock):
        if self.sock is sock:
            self.sock = None
            print("[bridge] Godot plugin disconnected", flush=True)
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
            self.sock.sendall(header + payload)

    def call(self, method: str, params: dict):
        if not self.connected:
            raise RuntimeError(
                "Godot plugin not connected. Open Godot, enable the "
                "Muse Bridge plugin, press Connect.")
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
            self._send_json(200, {"ok": True, "pluginConnected": LINK.connected})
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
            result = LINK.call(rpc.get("method", ""), rpc.get("params") or {})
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
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[bridge] stopped")


if __name__ == "__main__":
    main()
