#!/usr/bin/env python3
"""Agent-side client for the Muse-Godot Bridge, with its own persistent queue.

This is the agent half of offline sync. The agent keeps working in its own
environment even when the phone/tunnel is unreachable:

  - Every mutating command gets a unique command_id (UUID) and is written
    to a persistent local queue file BEFORE any network attempt.
  - flush() sends queued commands in order. A command leaves the local
    queue only after the bridge server confirms it was APPLIED by the
    Godot plugin (ack), not merely received.
  - If the connection drops mid-flush, remaining commands stay queued;
    the next flush resumes in order. Resending is safe: the server and
    the plugin both deduplicate by command_id (exactly-once effect).
  - Read-only tools are never queued; they need the live editor.

Env: BRIDGE_URL (default http://127.0.0.1:8765 — or the temporary tunnel
URL for the session), BRIDGE_TOKEN (required),
BRIDGE_AGENT_QUEUE (default ~/.muse-godot-bridge/agent-queue.json).

CLI:
  agent_client.py call add_node '{"type":"Button","name":"PlayButton"}'
  agent_client.py enqueue set_property '{"path":"PlayButton","property":"text","value":"Start"}'
  agent_client.py flush            # send everything queued, in order
  agent_client.py flush --watch    # keep retrying until the queue is empty
  agent_client.py status           # local queue + server health
Standard library only.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("BRIDGE_URL", "http://127.0.0.1:8765").rstrip("/")
TOKEN = os.environ.get("BRIDGE_TOKEN", "")
QUEUE_FILE = os.environ.get(
    "BRIDGE_AGENT_QUEUE",
    os.path.join(os.path.expanduser("~"), ".muse-godot-bridge",
                 "agent-queue.json"))
MUTATING = {"create_scene", "open_scene", "create_script", "attach_script", "add_node", "delete_node", "set_property", "connect_signal",
            "save_scene", "run_scene", "stop_scene", "eval_gdscript",
            "write_file", "delete_file", "move_file",
            "set_project_setting", "add_input_action"}


class AgentQueue:
    """Persistent ordered queue on the agent side."""

    def __init__(self, path=QUEUE_FILE):
        self.path = path
        self.entries = []
        try:
            with open(path, "r", encoding="utf-8") as fh:
                self.entries = json.load(fh).get("entries", [])
        except (OSError, ValueError):
            self.entries = []

    def _save(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"entries": self.entries}, fh)
        os.replace(tmp, self.path)

    def enqueue(self, method, params, command_id=None):
        command_id = command_id or uuid.uuid4().hex
        for entry in self.entries:
            if entry["command_id"] == command_id:
                return entry
        entry = {"command_id": command_id, "method": method,
                 "params": params or {}, "ts": time.time()}
        self.entries.append(entry)
        self._save()
        return entry

    def remove(self, command_id):
        self.entries = [e for e in self.entries
                        if e["command_id"] != command_id]
        self._save()

    def __len__(self):
        return len(self.entries)


def _request(path, payload=None, timeout=10):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + TOKEN},
        method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.load(res)


def _send(entry, wait=True):
    data = _request("/rpc", {"jsonrpc": "2.0", "id": 1,
                             "method": entry["method"],
                             "params": entry["params"],
                             "command_id": entry["command_id"],
                             "wait": wait}, timeout=45)
    if data.get("error"):
        raise RuntimeError(data["error"].get("message", "bridge error"))
    return data.get("result")


def _poll_applied(command_id, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        entry = _request("/commands/" + command_id)
        if entry["status"] == "applied":
            return entry["result"]
        if entry["status"] == "failed":
            raise RuntimeError(entry["error"] or "command failed")
        time.sleep(0.4)
    return None  # still queued on the server (plugin offline)


def call(method, params, queue=None):
    """Call a tool now; mutating commands survive disconnection.

    Returns the tool result when applied, or
    {"queued": True, "command_id": ..., "where": "agent"|"server"}
    when it will be applied later, in order.
    """
    queue = queue if queue is not None else AgentQueue()
    if method not in MUTATING:
        entry = {"command_id": uuid.uuid4().hex, "method": method,
                 "params": params or {}}
        return _send(entry)
    # Flush older queued commands first, to preserve global order.
    flush(queue, wait_applied=False)
    entry = queue.enqueue(method, params)
    try:
        result = _send(entry)
    except (urllib.error.URLError, OSError, RuntimeError) as exc:
        if isinstance(exc, RuntimeError):
            queue.remove(entry["command_id"])
            raise
        return {"queued": True, "where": "agent",
                "command_id": entry["command_id"],
                "note": "bridge unreachable; kept in agent queue, "
                        "will flush in order on reconnect"}
    if isinstance(result, dict) and result.get("queued"):
        return {"queued": True, "where": "server",
                "command_id": entry["command_id"],
                "position": result.get("position"),
                "note": "plugin offline; server will apply in order "
                        "on reconnect"}
    queue.remove(entry["command_id"])
    return result


def flush(queue=None, wait_applied=True, poll_timeout=30):
    """Send queued commands in order. Returns (applied, remaining)."""
    queue = queue if queue is not None else AgentQueue()
    applied = 0
    for entry in list(queue.entries):
        try:
            result = _send(entry, wait=wait_applied)
        except (urllib.error.URLError, OSError):
            break  # still offline; keep order, retry later
        except RuntimeError:
            queue.remove(entry["command_id"])  # definitive failure
            raise
        if isinstance(result, dict) and result.get("queued"):
            if not wait_applied:
                break
            applied_result = _poll_applied(entry["command_id"], poll_timeout)
            if applied_result is None:
                break  # plugin still offline; stays queued both sides
        queue.remove(entry["command_id"])
        applied += 1
    return applied, len(queue)


def main(argv):
    if not TOKEN:
        print("BRIDGE_TOKEN is not set", file=sys.stderr)
        return 2
    queue = AgentQueue()
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd in ("call", "enqueue"):
        method = argv[2]
        params = json.loads(argv[3]) if len(argv) > 3 else {}
        if cmd == "enqueue":
            entry = queue.enqueue(method, params)
            print(json.dumps({"queued": True, "where": "agent",
                              "command_id": entry["command_id"],
                              "pending": len(queue)}))
        else:
            print(json.dumps(call(method, params, queue)))
    elif cmd == "flush":
        watch = "--watch" in argv
        while True:
            applied, remaining = flush(queue)
            print(json.dumps({"applied": applied, "remaining": remaining}))
            if not watch or remaining == 0:
                break
            time.sleep(5)
    elif cmd == "status":
        health = None
        try:
            health = _request("/health", timeout=5)
        except (urllib.error.URLError, OSError):
            pass
        print(json.dumps({"agent_queue_pending": len(queue),
                          "entries": queue.entries, "server": health}))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
