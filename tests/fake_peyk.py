"""A tiny in-process fake of the Peyk delivery API (contract taken from docs/api-reference.md)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class State:
    def __init__(self):
        self.requests = []   # (method, path, headers, body)
        self.queue = []      # scripted (status, headers, body) responses, consumed first
        self.messages = {}   # idempotency-key -> message id
        self.polls = 0


def start():
    state = State()

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body = json.loads(raw) if raw else None
            state.requests.append((self.command, self.path, dict(self.headers), body))
            if state.queue:
                return self._reply(*state.queue.pop(0))
            auth = self.headers.get("Authorization", "")
            public = auth.startswith("Bearer pk_")
            if not auth.startswith("Bearer "):
                return self._reply(401, {}, {"error": {"code": "unauthorized", "message": "missing key"}})
            server_only = self.path.startswith(("/v1/send", "/v1/messages", "/v1/balance"))
            if public and server_only:
                return self._reply(403, {}, {"error": {"code": "forbidden_key_scope", "message": "public key"}})
            if self.command == "POST" and self.path == "/v1/send":
                key = self.headers.get("Idempotency-Key")
                if key in state.messages:
                    return self._reply(200, {}, {"id": state.messages[key], "status": "queued", "duplicate": True})
                state.messages[key] = "msg_%d" % (len(state.messages) + 1)
                status = "scheduled" if body.get("send_at") else "queued"
                return self._reply(202, {}, {"id": state.messages[key], "status": status})
            if self.command == "GET" and self.path.startswith("/v1/messages/"):
                state.polls += 1
                done = state.polls >= 3
                return self._reply(200, {}, {"id": self.path.rsplit("/", 1)[1], "status": "completed" if done else "sending",
                                            "total": 2, "sent": 2 if done else 0, "failed": 0, "pending": 0 if done else 2})
            if self.command == "GET" and self.path == "/v1/balance":
                return self._reply(200, {}, {"credits": 12840})
            if self.command == "POST" and self.path == "/v1/devices":
                return self._reply(200, {}, {"device_id": body.get("device_id") or "dev_9f2c"})
            if self.path.startswith("/v1/devices/"):
                return self._reply(404 if "missing" in self.path else 204, {}, None)
            self._reply(404, {}, {"error": {"code": "not_found", "message": "no such route"}})

        do_GET = do_POST = do_DELETE = _handle

        def _reply(self, status, headers, data):
            raw = b"" if data is None else json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state, f"http://127.0.0.1:{server.server_port}"
