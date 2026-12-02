"""A LOCAL stand-in for RunPod's queue endpoint (`POST /v2/<endpoint>/run`), for tests only. It listens on 127.0.0.1 and records every request; RunPod is never contacted.
The URL shape and the answer {"id": ..., "status": "IN_QUEUE"} follow RunPod's public docs as read second-hand (UNVERIFIED)."""
import http.server
import json
import threading
import time


class FakeRunPodHttp(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, status=200, body=None, delay_s=0.0, headers=None):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests = []                       # (method, path, headers dict, body bytes)
        self.status, self.body, self.delay_s, self.extra_headers = status, body, delay_s, headers or {}
        self.counter = 0
        self._th = threading.Thread(target=self.serve_forever, daemon=True)
        self._th.start()

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:%d/v2" % self.server_address[1]

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        self._th.join(5)


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        srv = self.server
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n) if n else b""
        srv.requests.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, data))
        if srv.delay_s:
            time.sleep(srv.delay_s)
        srv.counter += 1
        body = srv.body if srv.body is not None else json.dumps({"id": "req-%04d" % srv.counter, "status": "IN_QUEUE"}).encode()
        if isinstance(body, str):
            body = body.encode()
        self.send_response(srv.status)
        for k, v in srv.extra_headers.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass
