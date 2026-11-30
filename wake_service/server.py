"""JSON-over-HTTP front end. Standard library only (http.server), one thread per request.

    GET  /health      liveness check (also /healthz; Cloud Run reserves paths ending in "z")
    POST /v1/select   {"repo", "base", "head", "package"} -> tests the change can reach
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .core import RequestError, Service

MAX_BODY = 16 * 1024
log = logging.getLogger("wake_service")


def make_handler(service: Service):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"wake-service/{__version__}"

        def _send(self, status: int, payload: dict):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _log(self, status: int, t0: float):
            log.info(json.dumps({"method": self.command, "path": self.path, "status": status,
                                 "ms": round((time.perf_counter() - t0) * 1000, 1)}))

        def log_message(self, *args):  # replaced by structured _log
            pass

        def do_GET(self):
            t0 = time.perf_counter()
            if self.path in ("/health", "/healthz"):
                status, payload = 200, {"status": "ok", "version": __version__}
            else:
                status, payload = 404, {"error": "not found"}
            self._send(status, payload)
            self._log(status, t0)

        def do_POST(self):
            t0 = time.perf_counter()
            try:
                if self.path != "/v1/select":
                    raise RequestError("not found", 404)
                if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                    raise RequestError("Content-Type must be application/json", 415)
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    raise RequestError(f"body larger than {MAX_BODY} bytes", 413)
                try:
                    body = json.loads(self.rfile.read(length) or b"null")
                except json.JSONDecodeError as e:
                    raise RequestError(f"invalid JSON: {e.msg}") from e
                status, payload = 200, service.select(body)
            except RequestError as e:
                status, payload = e.status, {"error": str(e)}
            except Exception:  # never leak a traceback to the client
                log.exception("unhandled error")
                status, payload = 500, {"error": "internal error"}
            self._send(status, payload)
            self._log(status, t0)

    return Handler


def build_server(service: Service, host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(service))


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    allowed = {r.strip() for r in os.environ.get("ALLOWED_REPOS", "").split(",") if r.strip()}
    if not allowed:
        print("ALLOWED_REPOS is empty: set it to a comma-separated list of git URLs", file=sys.stderr)
        return 2
    service = Service(allowed, cache_size=int(os.environ.get("CACHE_SIZE", "4")))
    port = int(os.environ.get("PORT", "8080"))  # Cloud Run sets PORT
    server = build_server(service, port=port)
    log.info(json.dumps({"event": "listening", "port": port, "allowed_repos": sorted(allowed)}))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
